"""GTK-independent health checks for installations and desktop integration."""
import fcntl
import json
import os
import shutil
import subprocess
import sys

from . import __version__, palette, session, settings, storage


def _check(checks, name, status, detail):
    checks.append({"name": name, "status": status, "detail": detail})


def _probe_python(interpreter):
    # GTK 3 and GTK 4 cannot be loaded into the same Python process, so mirror
    # the installer and probe them independently.
    scripts = (
        "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1'); "
        "from gi.repository import Gtk, Adw",
        "import gi, cairo; gi.require_version('Gtk', '3.0'); "
        "gi.require_version('GdkPixbuf', '2.0'); from gi.repository import Gtk, GdkPixbuf",
    )
    # GTK imports can wait on an unreachable inherited display. Dependency
    # probing only needs the bindings, not a compositor or X server.
    environment = {**os.environ, "DISPLAY": "", "WAYLAND_DISPLAY": "", "GDK_BACKEND": ""}
    for script in scripts:
        try:
            result = subprocess.run([interpreter, "-c", script], capture_output=True,
                                    text=True, timeout=8, check=False, env=environment)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode != 0:
            return False
    return True


def _helper_running():
    try:
        with open(storage.HELPER_LOCK, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lock, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


def _terminal_profile_ok():
    try:
        with open(os.path.join(storage.CONFIG_DIR, "terminal-profile")) as profile:
            uid = profile.read().strip()
    except OSError:
        return False
    if not uid or not shutil.which("dconf"):
        return False
    try:
        palette_result = subprocess.run(
            ["dconf", "read", f"/org/gnome/terminal/legacy/profiles:/:{uid}/palette"],
            capture_output=True, text=True, timeout=5, check=False)
        default_result = subprocess.run(
            ["dconf", "read", "/org/gnome/terminal/legacy/profiles:/default"],
            capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return (palette_result.returncode == 0 and bool(palette_result.stdout.strip())
            and default_result.returncode == 0 and uid in default_result.stdout)


def collect():
    """Return a redacted, machine-readable health report."""
    checks = []
    config = settings.load_config()
    if os.path.isfile(storage.CONFIG):
        _check(checks, "configuration", "ok", "configuration is readable")
    else:
        _check(checks, "configuration", "warn", "configuration file is not created yet")

    installed = (os.path.isdir(storage.PATHS.app)
                 and os.path.isfile(os.path.join(storage.PATHS.app, "trpstrata")))
    source_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if installed:
        _check(checks, "installation", "ok", "installed application is present")
    elif os.path.isfile(os.path.join(source_root, "trpstrata")):
        _check(checks, "installation", "warn", "running from a source checkout; install for desktop startup")
    else:
        _check(checks, "installation", "error", "installed application is missing")

    state = storage.read_json(storage.STATE, {})
    if not state:
        _check(checks, "wallpaper state", "warn", "no wallpaper has been selected yet")
    else:
        wallpaper = state.get("still") or state.get("wallpaper")
        if wallpaper and os.path.isfile(wallpaper):
            _check(checks, "wallpaper", "ok", "current wallpaper is readable")
        else:
            _check(checks, "wallpaper", "error", "current wallpaper is missing")
        if state.get("palette_version") == palette.EXTRACTION_VERSION:
            _check(checks, "palette cache", "ok", "palette cache is current")
        else:
            _check(checks, "palette cache", "warn", "palette will be refreshed on the next apply")
        palettes = state.get("palette", {})
        try:
            palette.validate(palettes["light"])
            palette.validate(palettes["dark"])
        except (KeyError, ValueError) as error:
            _check(checks, "palette integrity", "error", str(error))
        else:
            _check(checks, "palette integrity", "ok", "light and dark palettes are valid")

    if os.path.isfile(storage.APPLY_JOURNAL):
        _check(checks, "apply recovery", "warn", "an interrupted change will be recovered on the next apply")
    else:
        _check(checks, "apply recovery", "ok", "no interrupted theme change is pending")

    if config.get("terminal"):
        if not shutil.which("dconf"):
            _check(checks, "terminal integration", "error", "dconf is unavailable")
        elif _terminal_profile_ok():
            _check(checks, "terminal integration", "ok", "trpStrata terminal profile is active")
        else:
            _check(checks, "terminal integration", "warn", "terminal profile has not been applied yet")
    else:
        _check(checks, "terminal integration", "ok", "terminal recolouring is disabled")

    candidates = []
    for candidate in (sys.executable, "/usr/bin/python3"):
        if candidate and candidate not in candidates and os.path.isfile(candidate):
            candidates.append(candidate)
    working = next((candidate for candidate in candidates if _probe_python(candidate)), None)
    if working:
        _check(checks, "GTK dependencies", "ok", "GTK, libadwaita, GdkPixbuf and Cairo are available")
    else:
        _check(checks, "GTK dependencies", "error", "no Python interpreter has GTK, libadwaita and Cairo")

    if session.graphical():
        _check(checks, "graphical session", "ok", "a graphical session is available")
    else:
        _check(checks, "graphical session", "warn", "no graphical session detected")

    capabilities = session.feature_summary()
    if not session.graphical():
        _check(checks, "desktop layer", "warn", "desktop layer is unavailable without a live display")
    elif capabilities["session"] == "wayland":
        _check(checks, "desktop layer", "warn",
               "Wayland supports native wallpaper/themes/terminal; widgets and video need X11")
    elif capabilities["session"] == "x11":
        _check(checks, "desktop layer", "ok", "X11 desktop widgets and video are available")
    else:
        _check(checks, "desktop layer", "warn", "desktop layer is unavailable without X11 or Wayland")

    if not session.supports_desktop_layer():
        if session.graphical() and session.session_type() == "wayland":
            _check(checks, "desktop helper", "ok",
                   "not started: desktop widgets and video are disabled on Wayland")
        else:
            _check(checks, "desktop helper", "warn", "not started without an X11 desktop layer")
    elif _helper_running():
        _check(checks, "desktop helper", "ok", "desktop helper is running")
    else:
        _check(checks, "desktop helper", "warn", "desktop helper is not running")

    errors = sum(check["status"] == "error" for check in checks)
    warnings = sum(check["status"] == "warn" for check in checks)
    return {"version": __version__, "ok": errors == 0, "errors": errors,
            "warnings": warnings, "checks": checks}


def main(json_output=False):
    report = collect()
    if json_output:
        print(json.dumps(report, indent=2))
    else:
        print(f"trpStrata {report['version']} doctor")
        for check in report["checks"]:
            marker = {"ok": "OK", "warn": "WARN", "error": "ERROR"}[check["status"]]
            print(f"{marker:5} {check['name']}: {check['detail']}")
        result = "healthy" if report["ok"] else "needs attention"
        print(f"\nResult: {result} ({report['errors']} errors, {report['warnings']} warnings)")
    return 0 if report["ok"] else 1
