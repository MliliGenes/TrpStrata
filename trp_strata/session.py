"""Session and feature capability detection without importing GTK."""
import os


def session_type(environment=None):
    """Return ``x11``, ``wayland`` or ``unknown`` from a supplied environment."""
    environment = os.environ if environment is None else environment
    declared = (environment.get("XDG_SESSION_TYPE") or "").strip().lower()
    if declared in ("x11", "wayland"):
        return declared
    if environment.get("WAYLAND_DISPLAY"):
        return "wayland"
    if environment.get("DISPLAY"):
        return "x11"
    return "unknown"


def graphical(environment=None):
    environment = os.environ if environment is None else environment
    kind = session_type(environment)
    if kind == "x11":
        return bool(environment.get("DISPLAY"))
    if kind == "wayland":
        return bool(environment.get("WAYLAND_DISPLAY"))
    return False


def supports_desktop_layer(environment=None):
    """Whether the X11 desktop window used by widgets and video is available."""
    environment = os.environ if environment is None else environment
    return session_type(environment) == "x11" and bool(environment.get("DISPLAY"))


def feature_summary(environment=None):
    kind = session_type(environment)
    if kind == "x11" and supports_desktop_layer(environment):
        return {
            "session": kind, "native_wallpaper": True, "themes": True,
            "terminal": True, "desktop_widgets": True, "video_wallpaper": True,
        }
    if kind == "wayland" and graphical(environment):
        return {
            "session": kind, "native_wallpaper": True, "themes": True,
            "terminal": True, "desktop_widgets": False, "video_wallpaper": False,
        }
    return {
        "session": kind, "native_wallpaper": False, "themes": False,
        "terminal": False, "desktop_widgets": False, "video_wallpaper": False,
    }
