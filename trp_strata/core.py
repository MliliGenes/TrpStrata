"""Everything trpStrata changes, in one place: the wallpaper, the colours, and the way back.

State lives in ~/.config/trpstrata:
    config.json      your choices (light/dark/auto, folder, rotation, transparency)
    state.json       the wallpaper in use and its palette; the desktop helper watches this file
    originals.json   every setting as it was before the first change, for "Restore"
    theme.css        the generated GTK colours, imported by ~/.config/gtk-{3,4}.0/gtk.css
"""
import contextlib
import copy
import fcntl
import hashlib
import json
import logging
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time

from .native_wallpaper import NativeWallpaper, prepare_environment

prepare_environment()

from gi.repository import Gio, GLib

from . import palette, session, system_theme

# Re-export the existing core API while preferences and storage stay usable without GTK.
from .storage import (HOME, CONFIG_DIR, CACHE_DIR, CONFIG, STATE, ORIGINALS, THEME_CSS,
                      APPLY_JOURNAL, APP_CSS, WIDGETS_CSS, HOOKS, LOCK, HELPER_LOCK, AWAKE, BUILT_IN,
                      read_json as _read_json, write as _write, locked)
from .settings import DEFAULT_CONFIG, load_config, save_config, is_light_hour
from .media import IMAGE_EXT, VIDEO_EXT, is_video, is_wallpaper, wallpapers

FOREVER = -1

# settings we touch, saved once before the first change so Restore can put them back
TOUCHED = [
    ("org.gnome.desktop.interface", "gtk-theme"),
    ("org.gnome.desktop.interface", "icon-theme"),
    (system_theme.SHELL_SCHEMA, "name"),
    (system_theme.DOCK_SCHEMA, "custom-background-color"),
    (system_theme.DOCK_SCHEMA, "background-color"),
    (system_theme.DOCK_SCHEMA, "background-opacity"),
    (system_theme.DOCK_SCHEMA, "transparency-mode"),
    ("org.gnome.desktop.interface", "color-scheme"),
    ("org.gnome.desktop.background", "primary-color"),
    ("org.gnome.desktop.background", "picture-uri"),
    ("org.gnome.desktop.background", "picture-uri-dark"),
    ("org.gnome.desktop.background", "picture-options"),
    ("org.gnome.desktop.screensaver", "picture-uri"),
]
TERMINAL = "/org/gnome/terminal/legacy/profiles:"
CSS_IMPORT = '@import url("file://{}"); /* trpstrata */\n'


# --- files ------------------------------------------------------------------------

def load_state():
    return _read_json(STATE, {})


def _save_state(state):
    _write(STATE, json.dumps(state, indent=2) + "\n")


def _remove_apply_journal():
    with contextlib.suppress(FileNotFoundError):
        os.remove(APPLY_JOURNAL)


def _write_apply_journal(previous):
    _write(APPLY_JOURNAL, json.dumps({"previous": previous, "started": time.time()}, indent=2) + "\n")


def helper_running():
    """True if the desktop helper (which draws the wallpaper) is running in this session."""
    try:
        with open(HELPER_LOCK, "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


def awake_until():
    """When "keep screen awake" ends: a timestamp, FOREVER, or None when it's off."""
    until = _read_json(AWAKE, {}).get("until")
    if until is None or until == FOREVER or until > time.time():
        return until
    return None


def awake_minutes():
    """The length chosen for the current "keep awake", or None when it's off."""
    return _read_json(AWAKE, {}).get("minutes") if awake_until() is not None else None


def keep_awake(minutes):
    """Stop the screen locking from idleness for this many minutes (FOREVER: until turned off, None: off now).

    The helper holds GNOME's inhibitor and optionally moves the pointer to (0, 0) and back through XTEST; it ends at logout."""
    if minutes is not None and (type(minutes) is not int or (minutes <= 0 and minutes != FOREVER)):
        raise ValueError("keep-awake duration must be a positive number of minutes")
    until = None if minutes is None else FOREVER if minutes == FOREVER else time.time() + minutes * 60
    _write(AWAKE, json.dumps({"until": until, "minutes": minutes}) + "\n")
    start_helper()


def start_helper():
    if not session.supports_desktop_layer():
        return
    if not helper_running():
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # by its full path, so install.sh can tell this install's helper from any other
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(os.path.join(CACHE_DIR, "helper.log"), "a") as log:
            subprocess.Popen([sys.executable, os.path.join(root, "trpstrata"), "desktop"], cwd=root,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)


# --- settings ---------------------------------------------------------------------

def _settings(schema):
    source = Gio.SettingsSchemaSource.get_default()
    found = source.lookup(schema, True) if source else None
    # User Themes often ships its schema inside the extension, not system-wide.
    extensions = {
        system_theme.SHELL_SCHEMA: (system_theme.USER_THEMES,),
        system_theme.DOCK_SCHEMA: ("ubuntu-dock@ubuntu.com", "dash-to-dock@micxgx.gmail.com"),
    }
    if found is None:
        for root in (GLib.get_user_data_dir(), *GLib.get_system_data_dirs()):
            for extension in extensions.get(schema, ()):
                directory = os.path.join(root, "gnome-shell", "extensions", extension, "schemas")
                if not os.path.isfile(os.path.join(directory, "gschemas.compiled")):
                    continue
                try:
                    local = Gio.SettingsSchemaSource.new_from_directory(directory, source, False)
                    found = local.lookup(schema, True)
                except GLib.Error:
                    continue
                if found:
                    break
            if found:
                break
    return Gio.Settings.new_full(found, None, None) if found else None


def _set(schema, key, value):
    """Set a GNOME setting if it exists and isn't locked by the administrator."""
    s = _settings(schema)
    if s is None or key not in s.list_keys() or not s.is_writable(key):
        return False
    s.set_value(key, value)
    return True


def _dconf(*args):
    try:
        return subprocess.run(["dconf", *args], capture_output=True, text=True, check=False).stdout.strip()
    except OSError:
        return ""


def _save_originals():
    # Existing installations also need originals for newly supported settings.
    saved = _read_json(ORIGINALS, {})
    for schema, key in TOUCHED:
        if f"{schema} {key}" in saved:
            continue
        s = _settings(schema)
        if s is not None and key in s.list_keys():
            saved[f"{schema} {key}"] = s.get_value(key).print_(True)
    if "terminal-default" not in saved:
        saved["terminal-default"] = _dconf("read", f"{TERMINAL}/default")
        saved["terminal-list"] = _dconf("read", f"{TERMINAL}/list")
    _write(ORIGINALS, json.dumps(saved, indent=2) + "\n")


# --- wallpaper --------------------------------------------------------------------

def _cache_name(path, ext):
    st = os.stat(path)
    key = f"{os.path.realpath(path)}:{st.st_size}:{st.st_mtime_ns}"
    return hashlib.sha1(key.encode()).hexdigest()[:16] + ext


def video_frame(video):
    """A still from the video (2 s in, or the first frame), cached."""
    out = os.path.join(CACHE_DIR, "frames", _cache_name(video, ".jpg"))
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if shutil.which("ffmpeg"):
        for seek in ("2", "0"):
            result = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", seek, "-i", video,
                 "-frames:v", "1", "-vf", "scale='min(1920,iw)':-2", "-y", out],
                capture_output=True, text=True, timeout=30, check=False,
            )
            if result.returncode == 0 and os.path.isfile(out):
                return out
    if not shutil.which("cvlc"):
        return None
    with tempfile.TemporaryDirectory(dir=os.path.dirname(out)) as tmp:
        for start in (["--start-time=2"], []):
            # software decoding: the snapshot filter can't read hardware-decoded frames
            subprocess.run(
                ["cvlc", "--intf", "dummy", "--no-audio", "--avcodec-hw=none", "--vout", "dummy",
                 "--video-filter=scene", "--scene-format=jpg", "--scene-ratio=1000", "--scene-prefix=f",
                 f"--scene-path={tmp}", *start, "--run-time=1", "--play-and-exit", video],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False)
            frames = sorted(f for f in os.listdir(tmp) if f.endswith(".jpg"))
            if frames:
                os.replace(os.path.join(tmp, frames[0]), out)
                return out
    return None


def still_of(path):
    """The picture itself, or for a video its still frame."""
    return video_frame(path) if is_video(path) else path


def set_wallpaper(path):
    """Apply a native still wallpaper, or play a video over its native poster."""
    path = os.path.realpath(path)
    if not os.path.isfile(path) or not is_wallpaper(path):
        raise ValueError(f"not a picture or video: {path}")
    still = still_of(path)
    if still is None:
        raise ValueError("couldn't read a frame from this video (install FFmpeg or VLC)")
    config = load_config()
    extraction_options = palette.extraction_options(config)
    pal = palette.from_image(still, extraction_options)
    for colours in pal.values():
        palette.validate(colours)
    candidate = {"wallpaper": path, "still": still, "palette": pal,
                 "palette_version": palette.EXTRACTION_VERSION,
                 "palette_options": extraction_options, "changed": time.time()}
    with locked():
        _recover_apply_locked()
        previous = load_state()
        _save_originals()
        _write_apply_journal(previous)
        # GNOME only accepts image URIs.  Videos therefore use their cached
        # poster frame natively; desktop.py optionally plays the source video
        # in the old X11 window while the session is visible.
        try:
            shell_loaded = NativeWallpaper().apply_image(still)
            if shell_loaded is not True:
                logging.getLogger(__name__).warning(
                    "Native wallpaper profile was installed but GNOME Shell has not loaded it; "
                    "a normal logout/login may be required once."
                )
            _apply_theme_locked(candidate, config)
        except Exception:
            try:
                _rollback_apply_locked(previous)
            except Exception:
                logging.getLogger(__name__).exception("Could not restore the previous wallpaper/theme")
            raise
        _remove_apply_journal()
    return {"native_wallpaper_pending_login": shell_loaded is not True}


def next_wallpaper():
    """A random different wallpaper from the folder; returns it, or None if there's nothing to pick."""
    current = load_state().get("wallpaper")
    choices = [p for p in wallpapers() if os.path.realpath(p) != current]
    if not choices:
        return None
    pick = random.choice(choices)
    set_wallpaper(pick)
    return pick


# --- colours ----------------------------------------------------------------------

def effective_mode(config=None):
    config = config or load_config()
    if config["mode"] in ("light", "dark"):
        return config["mode"]
    return "light" if is_light_hour(time.localtime().tm_hour, config["light_from"], config["dark_from"]) else "dark"


THEMES_DIR = os.path.join(HOME, ".local/share/themes")
# GTK re-reads a theme's files only when the theme *name* changes (and never re-reads gtk.css), so the
# colours live in a small theme of our own and every recolour flips between two identical copies of it:
# one setting change, and every running GTK 3 app restyles itself on the spot
OUR_THEMES = ("trpStrata A", "trpStrata B")
ICONS_DIR = os.path.join(GLib.get_user_data_dir(), "icons")


def _theme_dir(name):
    for d in (THEMES_DIR, os.path.join(HOME, ".themes"), "/usr/share/themes"):
        if os.path.isdir(os.path.join(d, name)):
            return os.path.join(d, name)
    return None


def _write_themes(dark, p):
    """Our theme: adw-gtk3 (or GTK's built-in Adwaita) underneath, the wallpaper colours on top."""
    adw = _theme_dir("adw-gtk3-dark" if dark else "adw-gtk3")
    base3 = Gio.File.new_for_path(os.path.join(adw, "gtk-3.0", "gtk.css")).get_uri() if adw else \
        f"resource:///org/gtk/libgtk/theme/Adwaita/gtk-contained{'-dark' if dark else ''}.css"
    base4 = f"resource:///org/gtk/libgtk/theme/Default/Default-{'dark' if dark else 'light'}.css"
    colours = Gio.File.new_for_path(THEME_CSS).get_uri()
    for name in OUR_THEMES:
        d = os.path.join(THEMES_DIR, name)
        _write(os.path.join(d, "index.theme"), f"[X-GNOME-Metatheme]\nName={name}\nType=X-GNOME-Metatheme\n"
                                               f"GtkTheme={name}\nIconTheme={name}\n"
                                               "Comment=Made by trpStrata from your wallpaper\n")
        _write(os.path.join(d, "gnome-shell", "gnome-shell.css"), system_theme.shell_css(p))
        for version, base in (("gtk-3.0", base3), ("gtk-4.0", base4)):
            css = f'@import url("{base}");\n@import url("{colours}");\n'
            _write(os.path.join(d, version, "gtk.css"), css)
            _write(os.path.join(d, version, "gtk-dark.css"), css)


def _switch_theme():
    current = Gio.Settings.new("org.gnome.desktop.interface").get_string("gtk-theme")
    _set("org.gnome.desktop.interface", "gtk-theme",
         GLib.Variant("s", OUR_THEMES[1] if current == OUR_THEMES[0] else OUR_THEMES[0]))


def _apply_system_theme(p):
    interface = _settings("org.gnome.desktop.interface")
    current = interface.get_string("icon-theme")
    original = _read_json(ORIGINALS, {}).get("org.gnome.desktop.interface icon-theme")
    inherited = GLib.Variant.parse(None, original, None, None).unpack() if original else current
    if inherited in OUR_THEMES:
        inherited = "Adwaita"
    for name in OUR_THEMES:
        system_theme.write_icons(os.path.join(ICONS_DIR, name), name, inherited, p)
    _set("org.gnome.desktop.interface", "icon-theme",
         GLib.Variant("s", OUR_THEMES[1] if current == OUR_THEMES[0] else OUR_THEMES[0]))
    shell = _settings(system_theme.SHELL_SCHEMA)
    if shell is not None:
        current = shell.get_string("name")
        _set(system_theme.SHELL_SCHEMA, "name",
             GLib.Variant("s", OUR_THEMES[1] if current == OUR_THEMES[0] else OUR_THEMES[0]))
    # Ubuntu Dock can override the Shell stylesheet with inline background styles.
    for key, value in {
        "custom-background-color": GLib.Variant("b", True),
        "background-color": GLib.Variant("s", p["paper"]),
        "background-opacity": GLib.Variant("d", 1.0),
        "transparency-mode": GLib.Variant("s", "FIXED"),
    }.items():
        _set(system_theme.DOCK_SCHEMA, key, value)


def _add_import(gtk_css):
    line = CSS_IMPORT.format(THEME_CSS)
    try:
        with open(gtk_css) as f:
            text = f.read()
    except OSError:
        text = ""
    if line in text:
        return
    kept = "".join(l for l in text.splitlines(True) if "/* trpstrata */" not in l)
    _write(gtk_css, line + kept)


def _remove_import(gtk_css):
    try:
        with open(gtk_css) as f:
            text = f.read()
    except OSError:
        return
    kept = "".join(l for l in text.splitlines(True) if "/* trpstrata */" not in l)
    if kept.strip():
        _write(gtk_css, kept)
    else:
        os.remove(gtk_css)


def _reload_gtk(theme):
    # switching through another theme makes running GTK 3 apps reload gtk.css
    _set("org.gnome.desktop.interface", "gtk-theme", GLib.Variant("s", "HighContrast" if theme == "Adwaita" else "Adwaita"))
    Gio.Settings.sync()
    _set("org.gnome.desktop.interface", "gtk-theme", GLib.Variant("s", theme))


def _terminal_profile(p):
    """A 'trpStrata' profile in GNOME Terminal, made the default."""
    uid_file = os.path.join(CONFIG_DIR, "terminal-profile")
    try:
        with open(uid_file) as f:
            uid = f.read().strip()
    except OSError:
        uid = subprocess.run(["uuidgen"], capture_output=True, text=True, check=False).stdout.strip()
        if not uid:
            return
        _write(uid_file, uid + "\n")
    listed = _dconf("read", f"{TERMINAL}/list")
    if uid not in listed:
        ids = [x.strip(" '") for x in listed.strip("[]").split(",") if x.strip(" '")] or \
              ["b1dcc9dd-5262-4d8d-a863-c897e6d979b9"]   # GNOME Terminal's built-in default profile
        _dconf("write", f"{TERMINAL}/list", str(ids + [uid]))
    _dconf("write", f"{TERMINAL}/default", f"'{uid}'")
    path = f"{TERMINAL}/:{uid}/"
    for key, value in {
        "visible-name": "'trpStrata'", "use-theme-colors": "false",
        "background-color": f"'{p['paper']}'", "foreground-color": f"'{p['ink']}'",
        "bold-color-same-as-fg": "true", "palette": str(p["ansi"]),
        "cursor-colors-set": "true", "cursor-background-color": f"'{p['accent']}'",
        "cursor-foreground-color": f"'{p['on_accent']}'",
        "highlight-colors-set": "true", "highlight-background-color": f"'{p['accent']}'",
        "highlight-foreground-color": f"'{p['on_accent']}'",
    }.items():
        _dconf("write", path + key, value)


def _lock_screen(still):
    # Keep a real PNG outside the disposable frame cache. Codam's URI parser
    # does not decode escaped filenames, so give it this fixed, simple name.
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    destination = os.path.join(CONFIG_DIR, "lock-wallpaper.png")
    fd, temporary = tempfile.mkstemp(prefix=".lock-wallpaper-", dir=CONFIG_DIR)
    os.close(fd)
    try:
        image = GdkPixbuf.Pixbuf.new_from_file(still)
        image.savev(temporary, "png", [], [])
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    settings = _settings("org.gnome.desktop.screensaver")
    if settings is None or not settings.is_writable("picture-uri"):
        raise ValueError("The lock-screen picture setting is unavailable or locked.")
    if not settings.set_string("picture-uri", "file://" + destination):
        raise ValueError("GNOME could not save the lock-screen picture.")
    Gio.Settings.sync()
    NativeWallpaper().refresh_lock_screen()


def _refresh_palette(state, config=None):
    """Upgrade cached extraction once; missing or unreadable sources keep their last colours."""
    options = palette.extraction_options(config) if config is not None else None
    needs_refresh = state.get("palette_version") != palette.EXTRACTION_VERSION
    if config is not None and state.get("palette_options") != options:
        needs_refresh = True
    if needs_refresh and os.path.isfile(state.get("still") or ""):
        try:
            refreshed = (palette.from_image(state["still"], options)
                         if options is not None else palette.from_image(state["still"]))
            for colours in refreshed.values():
                palette.validate(colours)
            state["palette"] = refreshed
            state["palette_version"] = palette.EXTRACTION_VERSION
            if options is not None:
                state["palette_options"] = options
        except (OSError, ValueError, GLib.Error) as error:
            logging.getLogger(__name__).warning("Cannot refresh wallpaper colours; keeping previous palette: %s", error)


def _apply_theme_locked(state, config, refresh=True):
    """Apply a validated state while the caller owns the storage lock."""
    if "palette" not in state:
        return False
    if refresh:
        _refresh_palette(state, config)
    mode = effective_mode(config)
    dark = mode == "dark"
    p = state["palette"][mode]
    palette.validate(p)

    _write(THEME_CSS, palette.gtk_css(p, dark, config["glass"]))
    _write_themes(dark, p)
    _apply_system_theme(p)
    # GTK 3 apps take the colours from the theme, live. libadwaita apps ignore themes and only
    # read gtk-4.0/gtk.css when they start, so it imports the colours too (the trpStrata
    # window reloads it itself). A gtk-3.0 import would pin GTK 3 apps to their start-up colours.
    _remove_import(os.path.join(HOME, ".config", "gtk-3.0", "gtk.css"))
    _add_import(os.path.join(HOME, ".config", "gtk-4.0", "gtk.css"))

    _set("org.gnome.desktop.interface", "color-scheme", GLib.Variant("s", "prefer-dark" if dark else "default"))
    _switch_theme()
    _set("org.gnome.desktop.background", "primary-color", GLib.Variant("s", p["paper"]))
    if config["terminal"] and shutil.which("dconf"):
        _terminal_profile(p)
    if config["lock_screen"] and state.get("still"):
        _lock_screen(state["still"])
    Gio.Settings.sync()

    state["mode"] = mode
    _save_state(state)
    _run_hooks(p, mode)
    return True


def _rollback_apply_locked(previous):
    """Restore the last good state after a failed or interrupted apply."""
    if not isinstance(previous, dict):
        raise ValueError("apply journal has no previous state")
    if previous.get("palette"):
        still = previous.get("still")
        if still and os.path.isfile(still):
            NativeWallpaper().apply_image(still)
        _apply_theme_locked(previous, load_config(), refresh=False)
    else:
        _save_state(previous)
    _remove_apply_journal()


def _recover_apply_locked():
    journal = _read_json(APPLY_JOURNAL, {})
    if not journal:
        return
    try:
        _rollback_apply_locked(journal.get("previous"))
    except Exception as error:
        raise ValueError("an interrupted theme change could not be restored; run 'trpstrata restore'") from error


def apply_theme():
    """Recolour the session from the current wallpaper, in the current light/dark mode."""
    with locked():
        _recover_apply_locked()
        state, config = load_state(), load_config()
        if "palette" not in state:
            return
        previous = copy.deepcopy(state)
        _save_originals()
        _write_apply_journal(state)
        try:
            _apply_theme_locked(state, config)
        except Exception:
            try:
                _rollback_apply_locked(previous)
            except Exception:
                logging.getLogger(__name__).exception("Could not restore the previous theme after apply failure")
            raise
        _remove_apply_journal()


def _run_hooks(p, mode):
    """Your own scripts in ~/.config/trpstrata/hooks run after every recolour (see README).

    Each executable file there gets the palette in WS_* variables and runs in the background."""
    try:
        names = sorted(os.listdir(HOOKS))
    except OSError:
        return
    env = {**os.environ, "WS_MODE": mode, "WS_STATE": STATE}
    env.update({f"WS_{k.upper()}": v for k, v in p.items() if k != "ansi"})
    env.update({f"WS_ANSI_{i}": c for i, c in enumerate(p["ansi"])})
    for name in names:
        path = os.path.join(HOOKS, name)
        if not name.startswith(".") and os.path.isfile(path) and os.access(path, os.X_OK):
            subprocess.Popen([path], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)


def restore():
    """Put back every setting as it was before trpStrata, and take the wallpaper away."""
    save_config(clock=False, widgets_enabled=False, layout_edit=False)
    _write(AWAKE, json.dumps({"until": None, "minutes": None}) + "\n")
    with locked():
        saved = _read_json(ORIGINALS, None)
        if saved:
            for name, value in saved.items():
                if name == "terminal-default":
                    _dconf("write", f"{TERMINAL}/default", value) if value else _dconf("reset", f"{TERMINAL}/default")
                elif name == "terminal-list":
                    _dconf("write", f"{TERMINAL}/list", value) if value else _dconf("reset", f"{TERMINAL}/list")
                else:
                    schema, key = name.split(" ")
                    _set(schema, key, GLib.Variant.parse(None, value, None, None))
            os.remove(ORIGINALS)
        uid_file = os.path.join(CONFIG_DIR, "terminal-profile")
        if os.path.exists(uid_file):
            with open(uid_file) as f:
                _dconf("reset", "-f", f"{TERMINAL}/:{f.read().strip()}/")
            os.remove(uid_file)
        for version in ("gtk-3.0", "gtk-4.0"):
            _remove_import(os.path.join(HOME, ".config", version, "gtk.css"))
        _remove_apply_journal()
        with contextlib.suppress(FileNotFoundError):
            os.remove(THEME_CSS)
        theme = Gio.Settings.new("org.gnome.desktop.interface").get_string("gtk-theme")
        if theme in OUR_THEMES:          # nothing was saved to go back to
            _set("org.gnome.desktop.interface", "gtk-theme", GLib.Variant("s", "Adwaita"))
        else:
            _reload_gtk(theme)
        Gio.Settings.sync()
        for name in OUR_THEMES:
            shutil.rmtree(os.path.join(THEMES_DIR, name), ignore_errors=True)
            shutil.rmtree(os.path.join(ICONS_DIR, name), ignore_errors=True)
        _save_state({})
