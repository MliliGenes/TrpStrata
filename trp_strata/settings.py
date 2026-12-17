"""Validated preferences. This module deliberately has no GTK or display dependency."""
import json
import math
import os
import re

from .storage import BUILT_IN, CONFIG, locked, read_json, write

DEFAULT_CONFIG = {
    "mode": "auto",
    "light_from": 7,
    "dark_from": 19,
    "folder": BUILT_IN,
    "rotate_hours": 0,
    "theme_variant": "balanced",
    "accent_override": "",
    "glass": False,
    "terminal": True,
    "lock_screen": True,
    "lock_password": "",
    "clock": True,
    "clock_format": "%H:%M",
    "clock_date_format": "%A, %d %B",
    "clock_top": 32,
    "widgets_enabled": True,
    "widget_style": "nook",
    "layout_edit": False,
    "layout_grid": True,
    "layout_grid_size": 32,
    "layout_grid_gap": 8,
    "logtime_username": "",
    "logtime_goal": 180,
    "awake_method": "mouse",  # GNOME inhibitor plus a pointer round trip; "inhibit" disables movement
    "awake_interval": 60,
    "spotlight_enabled": True,
    # Ubuntu/GNOME commonly reserves Super+Space for input-source switching.
    "spotlight_shortcut": "<Super>slash",
    "spotlight_folders": [],
}

# These values may be printed by the CLI, so never echo them back verbatim.
# ``lock_password`` is a credential; the username is personal information that
# should not end up in a pasted diagnostic report either.
PRIVATE_CONFIG_KEYS = frozenset(("lock_password", "logtime_username"))

DESCRIPTIONS = {
    "mode": "light, dark or auto",
    "light_from": "Hour light mode begins (0–23)",
    "dark_from": "Hour dark mode begins (0–23); may cross midnight",
    "folder": "Wallpaper folder",
    "rotate_hours": "Hours between random wallpapers (0 disables rotation)",
    "theme_variant": "Colour character: subtle, balanced or vibrant",
    "accent_override": "Accent colour: auto or a 3/6-digit hex colour",
    "glass": "Transparent app windows",
    "terminal": "Recolour GNOME Terminal",
    "lock_screen": "Update the lock-screen picture",
    "lock_password": "Password for trpStrata's optional lock overlay (empty disables it)",
    "clock": "Show the desktop clock",
    "clock_format": "strftime time format",
    "clock_date_format": "strftime date format; empty hides the date",
    "clock_top": "Clock offset below the primary monitor's work area, in pixels",
    "widgets_enabled": "Show the desktop widget layout",
    "widget_style": "Desktop widget style: nook, nothing, google, apple or transparent",
    "layout_edit": "Arrange mode: drag inside to move, resize any edge/corner, scroll to scale text",
    "layout_grid": "Snap widget positions and sizes to the grid",
    "layout_grid_size": "Grid cell size in pixels (8–128)",
    "layout_grid_gap": "Space between grid cells in pixels (0–64)",
    "logtime_username": "1337 login for the Logtime widget; empty pauses requests",
    "logtime_goal": "Target hours per Logtime period (default 180; configurable)",
    "awake_method": "mouse (inhibitor + pointer round trip) or inhibit (GNOME only)",
    "awake_interval": "Seconds between keep-awake movements (10–300)",
    "spotlight_enabled": "Enable the Spotlight-style app and file search",
    "spotlight_shortcut": "GNOME global shortcut for Spotlight search",
    "spotlight_folders": "Additional folders indexed by Spotlight search",
}


def redacted_value(key, value):
    """Return a safe display value for CLI output and diagnostic reports."""
    if key not in PRIVATE_CONFIG_KEYS:
        return value
    return "<set>" if value else "<not set>"


def redacted_config(config=None, redact_paths=False):
    """Copy a config object without credentials or optionally personal paths."""
    config = DEFAULT_CONFIG if config is None else config
    result = {key: redacted_value(key, value) for key, value in config.items()}
    if redact_paths:
        home = os.path.expanduser("~")

        def safe_path(path):
            if not isinstance(path, str):
                return path
            if path == home:
                return "~"
            prefix = home + os.sep
            return "~" + path[len(home):] if path.startswith(prefix) else "<path>"

        if "folder" in result:
            result["folder"] = safe_path(config.get("folder"))
        if "spotlight_folders" in result:
            result["spotlight_folders"] = [safe_path(path)
                                            for path in config.get("spotlight_folders", [])]
    return result


def validate(key, value):
    if key not in DEFAULT_CONFIG:
        raise ValueError(f"unknown setting: {key}; run 'trpstrata config list'")
    default = DEFAULT_CONFIG[key]
    if isinstance(default, bool):
        if isinstance(value, str) and value.lower() in ("true", "false", "on", "off", "1", "0"):
            value = value.lower() in ("true", "on", "1")
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
    elif key == "spotlight_folders":
        if not isinstance(value, list) or any(not isinstance(path, str) or "\0" in path for path in value):
            raise ValueError("spotlight_folders must be a list of folder paths")
        folders = []
        for path in value:
            path = os.path.abspath(os.path.expanduser(path))
            if not os.path.isdir(path):
                raise ValueError(f"search folder does not exist: {path}")
            if path not in folders and path != os.path.abspath(os.path.expanduser("~")):
                folders.append(path)
        value = folders
    elif key in ("light_from", "dark_from", "clock_top", "awake_interval", "layout_grid_size", "layout_grid_gap"):
        if isinstance(value, str):
            try:
                value = int(value)
            except ValueError:
                raise ValueError(f"{key} must be an integer") from None
        lo, hi = (8, 128) if key == "layout_grid_size" else (0, 64) if key == "layout_grid_gap" else (0, 23) if key.endswith("_from") else (10, 300) if key == "awake_interval" else (0, 2000)
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError(f"{key} must be an integer from {lo} to {hi}")
    elif key in ("rotate_hours", "logtime_goal"):
        if isinstance(value, str):
            try:
                value = float(value)
            except ValueError:
                raise ValueError(f"{key} must be a number") from None
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{key} must be a nonnegative finite number")
        if key == "logtime_goal" and not 0 < value <= 10000:
            raise ValueError("logtime_goal must be greater than 0 and at most 10000 hours")
    else:
        if not isinstance(value, str) or "\0" in value or "\n" in value:
            raise ValueError(f"{key} must be a single-line string")
        if key == "mode" and value not in ("light", "dark", "auto"):
            raise ValueError("mode must be light, dark or auto")
        if key == "widget_style" and value not in ("nook", "nothing", "google", "apple", "transparent"):
            raise ValueError("widget_style must be nook, nothing, google, apple or transparent")
        if key == "theme_variant" and value not in ("subtle", "balanced", "vibrant"):
            raise ValueError("theme_variant must be subtle, balanced or vibrant")
        if key == "accent_override":
            value = value.strip()
            if value.lower() in ("", "auto", "automatic"):
                return ""
            if not re.fullmatch(r"#?(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", value):
                raise ValueError("accent_override must be auto or a 3/6-digit hex colour")
            digits = value.lstrip("#")
            if len(digits) == 3:
                digits = "".join(char * 2 for char in digits)
            value = "#" + digits.upper()
        if key == "logtime_username":
            value = value.strip()
            if value and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
                raise ValueError("logtime_username must contain letters, numbers, underscores or hyphens (1–64 characters)")
        if key == "lock_password" and len(value) > 128:
            raise ValueError("lock_password must be at most 128 characters")
        if key == "awake_method":
            if value == "key":  # migrate existing preferences from the former F15 implementation
                value = "mouse"
            if value not in ("mouse", "inhibit"):
                raise ValueError("awake_method must be mouse or inhibit")
        if key == "spotlight_shortcut":
            value = value.strip()
            modifiers, separator, key_name = value.rpartition(">")
            if separator:
                modifiers += ">"
                valid_modifiers = {"<Shift>", "<Control>", "<Ctrl>", "<Alt>", "<Super>",
                                   "<Meta>", "<Hyper>", "<Mod1>", "<Mod2>", "<Mod3>", "<Mod4>", "<Mod5>"}
                parsed, remaining = [], modifiers
                while remaining:
                    end = remaining.find(">")
                    if end < 0:
                        break
                    parsed.append(remaining[:end + 1])
                    remaining = remaining[end + 1:]
                valid = not remaining and all(item in valid_modifiers for item in parsed) and bool(key_name)
            else:
                key_name, valid = value, bool(value)
            if not valid or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", key_name):
                raise ValueError("spotlight_shortcut must be a GTK accelerator, such as <Super>space or <Ctrl><Alt>F")
        if key == "folder":
            value = os.path.abspath(os.path.expanduser(value))
            if not os.path.isdir(value):
                raise ValueError(f"folder does not exist: {value}")
        if key in ("clock_format", "clock_date_format") and (len(value) > 128 or (key == "clock_format" and not value)):
            raise ValueError(f"{key} must be {'1–128' if key == 'clock_format' else '0–128'} characters")
    return value


def load_config():
    result = DEFAULT_CONFIG.copy()
    for key, value in read_json(CONFIG, {}).items():
        try:
            result[key] = validate(key, value)
        except ValueError:
            pass  # a stale or hand-edited value must not crash the login helper
    return result


def save_config(**changes):
    changes = {key: validate(key, value) for key, value in changes.items()}
    with locked():
        config = {**load_config(), **changes}
        write(CONFIG, json.dumps(config, indent=2) + "\n")
    return config


def reset_config(key=None):
    if key is not None:
        if key not in DEFAULT_CONFIG:
            raise ValueError(f"unknown setting: {key}")
        return save_config(**{key: DEFAULT_CONFIG[key]})
    return save_config(**DEFAULT_CONFIG)


def is_light_hour(hour, light_from, dark_from):
    """Half-open interval with support for night shifts crossing midnight."""
    if light_from < dark_from:
        return light_from <= hour < dark_from
    if light_from > dark_from:
        return hour >= light_from or hour < dark_from
    return False  # equal hours: always dark
