"""User-owned styles are seeded once; shipped defaults remain available as fallbacks."""
import os
from pathlib import Path

from . import storage

DIRECTORY = Path(__file__).with_name("styles")

WIDGET_STYLES = (
    ("nook", "Nook · pixel"),
    ("nothing", "Nothing OS-inspired · monochrome"),
    ("google", "Google Material"),
    ("apple", "Apple · HIG inspired"),
    ("transparent", "Transparent · wallpaper-first"),
)

# These light/dark values mirror nothing-os-design-system.json's widget tokens.
_NOTHING_COLORS = {
    "dark": {
        "background": "#000000", "surface": "#0D0D0D", "raised": "#161616",
        "high": "#202020", "border": "#2A2A2A", "strong": "#4A4A4A",
        "text": "#FFFFFF", "muted": "#9A9A9A", "disabled": "#5C5C5C",
        "accent": "#D71921", "on_accent": "#FFFFFF", "dot_off": "#2A2A2A",
    },
    "light": {
        "background": "#F2F2F2", "surface": "#FFFFFF", "raised": "#FAFAFA",
        "high": "#E8E8E8", "border": "#D9D9D9", "strong": "#9A9A9A",
        "text": "#000000", "muted": "#6B6B6B", "disabled": "#A8A8A8",
        "accent": "#D71921", "on_accent": "#FFFFFF", "dot_off": "#D0D0D0",
    },
}


def widget_stylesheet(name, mode="dark"):
    """Return the selected built-in widget skin; colors follow the effective mode."""
    if name not in {key for key, _label in WIDGET_STYLES}:
        name = "nook"
    if name == "nook":
        return ""
    source = (DIRECTORY / f"{name}.css").read_text()
    if name == "nothing":
        colors = _NOTHING_COLORS.get(mode, _NOTHING_COLORS["dark"])
        for token, value in colors.items():
            source = source.replace(f"%%{token}%%", value)
    return source


def ensure_user_styles():
    from .layout import ensure_layout
    ensure_layout()
    os.makedirs(storage.CONFIG_DIR, exist_ok=True)
    for name in ("app.css", "widgets.css"):
        try:
            with open(os.path.join(storage.CONFIG_DIR, name), "x") as target:
                target.write(f"/* Your overrides; changes reload automatically. See docs/widgets.md. */\n")
        except FileExistsError:
            pass
