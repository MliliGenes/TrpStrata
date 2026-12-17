# Wallpaper color themes

`trp_strata.color_extraction.extract_theme(path, options)` returns a JSON-ready
theme with light and dark libadwaita colors, dedicated light and dark 16-colour
terminal palettes, OKLCH ramps, dominant swatches and a widget-friendly
five-color palette. `build_theme(pixels, options)` accepts
synthetic sRGB pixels for tests. `export_json`, `export_css`, `flat_palette` and
`interpolate_themes(start, end, amount)` provide serialization, GTK/CSS output,
simple widget colors and smooth OKLab slideshow transitions. Image decoding uses
the system GdkPixbuf bindings; the analysis and color math have no Python package
dependencies. A 24-entry SHA-256/options cache bounds repeated file results.

Accent selection uses an independent 512px chroma histogram, separate from the
128px neutral/surface pass. The bounded scan uses a deterministic checkerboard
sample (with doubled weights) and preserves original pixel colors as representatives.
Tier 1 requires OKLCH chroma `>= 0.12` and share
`>= 0.05%`; Tier 2 covers chroma `0.08–0.12`. Within a tier, score is
`(chroma / 0.30) * (0.4 + 0.6 * pop_term)`, where `pop_term` logarithmically
reaches 1 at 5% share. This lets a tiny deliberate brand color beat neutral areas,
while a large saturated region can still outrank a tiny accent.

Options:

- `variant`: `tonal` (default, softer accents), `vibrant`, `neutral`, or
  `monochrome` (neutral surfaces and reduced accent chroma).
- `accent_override`: hex color; skips candidate selection but still gets gamut,
  contrast, semantic colors and ramps.
- `accent_hint`: optional hex hue; when a candidate is within 30°, it is preferred.
- `force_scheme`: `auto` (median image luminance), `light`, or `dark`.
- `vibrance`: `0.0`–`1.0` chroma multiplier (default `1.0`).

The top-level `terminal.light` and `terminal.dark` arrays use the same ANSI
ordering as GNOME Terminal. They are generated independently from widget
surfaces and every slot is checked at a minimum 4.5:1 contrast against its
scheme's `window_bg_color`; this includes black on dark wallpapers and white
on light wallpapers. The adapter also uses the accent foreground for terminal
cursor and selection text.

`python3 tools/compare_palettes.py wallpaper.jpg` renders one comparison SVG;
pass a folder to render an SVG comparison for each supported wallpaper in it.
