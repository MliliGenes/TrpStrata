"""Register the bundled widget typefaces for the helper process."""
import logging
from pathlib import Path

FONT_FILES = tuple(Path(__file__).with_name("assets") / "fonts" / name
                   for name in ("PixelifySans.ttf", "JetBrainsMono.ttf", "Doto.ttf",
                                "IBMPlexSans.ttf", "IBMPlexMono.ttf"))
DISPLAY = '"Pixelify Sans", "DejaVu Sans", sans-serif'
BODY = '"JetBrains Mono", "DejaVu Sans Mono", monospace'
_registered = False


def css():
    """Keep long text mono and short Nook display elements pixelated."""
    return f"""
#ws-desktop-widgets .desktop-widget,
#ws-desktop-widgets .desktop-widget label {{ font-family: {BODY}; }}
#ws-desktop-widgets .nook-copy,
#ws-desktop-widgets .nook-status,
#ws-desktop-widgets .nook-path,
#ws-desktop-widgets .nook-period,
#ws-desktop-widgets .nook-input {{ font-family: {BODY}; }}
#ws-desktop-widgets .desktop-widget label.nook-heading,
#ws-desktop-widgets .desktop-widget label.nook-number,
#ws-desktop-widgets .desktop-widget button.nook-primary,
#ws-desktop-widgets .desktop-widget label.clock-time,
#ws-desktop-widgets .desktop-widget label.calendar-day,
#ws-desktop-widgets .desktop-widget label.metric-value,
#ws-desktop-widgets .desktop-widget label.logtime-percent,
#ws-desktop-widgets .desktop-widget label.logtime-hours {{ font-family: {DISPLAY}; }}
"""


def utility_css():
    """Bind custom view typography utilities to the Nook font pair."""
    return f".font-body {{ font-family: {BODY}; }}\n.font-display {{ font-family: {DISPLAY}; }}"


def register():
    """Register bundled fonts with this process, without installing them system-wide."""
    global _registered
    if _registered:
        return True
    import ctypes
    import ctypes.util
    try:
        library = ctypes.util.find_library("fontconfig")
        existing = [font for font in FONT_FILES if font.is_file()]
        if library is None or not existing:
            raise OSError("Bundled Nook fonts or Fontconfig are unavailable")
        fc = ctypes.CDLL(library)
        fc.FcConfigGetCurrent.argtypes = []
        fc.FcConfigGetCurrent.restype = ctypes.c_void_p
        fc.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        fc.FcConfigAppFontAddFile.restype = ctypes.c_int
        fc.FcConfigBuildFonts.argtypes = [ctypes.c_void_p]
        fc.FcConfigBuildFonts.restype = ctypes.c_int
        config = fc.FcConfigGetCurrent()
        if not config:
            raise OSError("Fontconfig has no active configuration")
        registered = [fc.FcConfigAppFontAddFile(config, str(font).encode()) for font in existing]
        if not any(registered) or not fc.FcConfigBuildFonts(config):
            raise OSError("Fontconfig could not register the Nook fonts")
        _registered = True
    except (OSError, AttributeError) as error:
        logging.getLogger(__name__).warning("Using widget font fallback: %s", error)
    return _registered
