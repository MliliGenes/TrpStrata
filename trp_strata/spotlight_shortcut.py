"""Register the popup with GNOME's supported custom-keybinding settings."""
import logging
from pathlib import Path
import shlex
import sys

from . import settings, storage

LOG = logging.getLogger(__name__)
CUSTOM_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
MEDIA_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/trpstrata-search/"


def _normalize_backend():
    """Some terminal app images use a settings backend GNOME never reads."""
    import os
    if os.environ.get("GSETTINGS_BACKEND") == "keyfile":
        os.environ["GSETTINGS_BACKEND"] = "dconf"


def _settings_for(schema_name, path=None):
    _normalize_backend()
    from gi.repository import Gio
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup(schema_name, True) if source else None
    if schema is None:
        return None
    return Gio.Settings.new_full(schema, None, path) if path else Gio.Settings.new_full(schema, None, None)


def _same_accelerator(first, second):
    return first.strip().casefold() == second.strip().casefold()


def input_shortcut_conflict(shortcut):
    """Return the GNOME input-switching binding that would collide, if any."""
    _normalize_backend()
    try:
        from gi.repository import Gio
        source = Gio.SettingsSchemaSource.get_default()
    except (ImportError, ValueError):
        # Python without system GI bindings is headless and cannot have GNOME shortcuts.
        return None
    for schema_name in ("org.gnome.desktop.wm.keybindings", MEDIA_SCHEMA):
        try:
            schema = source.lookup(schema_name, True) if source else None
            if schema is None:
                continue
            current = Gio.Settings.new_full(schema, None, None)
            for key in ("switch-input-source", "switch-input-source-backward"):
                if key in schema.list_keys():
                    bindings = current.get_strv(key)
                    if any(_same_accelerator(shortcut, binding) for binding in bindings):
                        return key
        except Exception:
            continue
    return None


def sync_shortcut(enabled=True, shortcut=None):
    """Install or remove trpStrata's one custom GNOME shortcut without changing others."""
    _normalize_backend()
    config = settings.load_config()
    shortcut = shortcut or config["spotlight_shortcut"]
    media = _settings_for(MEDIA_SCHEMA)
    custom = _settings_for(CUSTOM_SCHEMA, CUSTOM_PATH)
    if media is None or custom is None or "custom-keybindings" not in media.list_keys():
        return "GNOME custom keyboard shortcuts are unavailable"
    if not media.is_writable("custom-keybindings"):
        return "GNOME custom keyboard shortcuts are locked by the administrator"

    paths = list(media.get_strv("custom-keybindings"))
    name_key = "name"
    command_key = "command"
    binding_key = "binding"
    if any(key not in custom.list_keys() for key in (name_key, command_key, binding_key)):
        return "GNOME custom keyboard shortcut settings are incomplete"
    if enabled and any(not custom.is_writable(key) for key in (name_key, command_key, binding_key)):
        return "GNOME custom keyboard shortcut is locked by the administrator"

    if enabled:
        # Point GNOME at the installed launcher, not a source checkout that may later move.
        script = Path(storage.PATHS.app) / "trpstrata"
        python = sys.executable or "/usr/bin/python3"
        command = f"{shlex.quote(python)} {shlex.quote(str(script))} search"
        if CUSTOM_PATH not in paths:
            paths.append(CUSTOM_PATH)
        if custom.is_writable(name_key):
            custom.set_string(name_key, "trpStrata Search")
        if custom.is_writable(command_key):
            custom.set_string(command_key, command)
        if custom.is_writable(binding_key):
            custom.set_string(binding_key, shortcut)
    else:
        paths = [path for path in paths if path != CUSTOM_PATH]
        if custom.is_writable(binding_key):
            custom.set_string(binding_key, "")
    media.set_strv("custom-keybindings", paths)

    conflict = input_shortcut_conflict(shortcut) if enabled else None
    if conflict:
        message = f"{shortcut} is also assigned to GNOME input switching ({conflict}); choose another shortcut"
        LOG.warning(message)
        return message
    return "Spotlight shortcut registered" if enabled else "Spotlight shortcut removed"


def remove_shortcut():
    """Remove only trpStrata's custom binding, for the uninstaller."""
    return sync_shortcut(enabled=False)
