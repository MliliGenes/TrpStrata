#!/usr/bin/env python3
"""Render legacy and OKLab wallpaper palettes side by side as SVGs.

Usage: python3 tools/compare_palettes.py wallpaper.jpg [comparison.svg]
       python3 tools/compare_palettes.py wallpapers/ [comparison-directory]
"""
import html
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trp_strata import color_extraction, palette


def _swatch(x, y, color, label, population=None):
    detail = f" · {population:.0%}" if population is not None else ""
    return (f'<rect x="{x}" y="{y}" width="136" height="64" rx="10" fill="{color}"/>'
            f'<text x="{x}" y="{y + 86}" class="label">{html.escape(label)}{detail}</text>')


def render(path, output):
    path = os.fspath(path)
    old = palette.build(palette.image_colors(path))
    new = color_extraction.extract_theme(path)
    width, height = 1120, 480
    elements = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
                f'viewBox="0 0 {width} {height}">',
                '<rect width="100%" height="100%" fill="#f3f4f6"/>',
                '<style>text{font-family:sans-serif;fill:#18202a}.title{font-size:22px;font-weight:700}'
                '.label{font-size:12px}.meta{font-size:13px;fill:#586273}</style>',
                f'<text x="28" y="42" class="title">{html.escape(Path(path).name)} — palette comparison</text>']
    scheme = new["default_scheme"]
    old_scheme = old[scheme]
    elements += ['<text x="28" y="92" class="title">Current algorithm</text>',
                 '<text x="570" y="92" class="title">OKLab + tonal theme</text>']
    old_items = [("accent", old_scheme["accent"]), ("accent text", old_scheme["accent_text"]),
                 ("paper", old_scheme["paper"]), ("sheet", old_scheme["sheet"]),
                 ("ink", old_scheme["ink"]), ("muted", old_scheme["muted"])]
    for index, (label, color) in enumerate(old_items):
        x = 28 + (index % 3) * 166
        y = 116 + (index // 3) * 112
        elements.append(_swatch(x, y, color, label))
    colors = new["schemes"][scheme]
    new_items = [("accent", new["accent"]["hex"], None),
                 ("secondary" if new["secondary"] else "secondary surface",
                  new["secondary"]["hex"] if new["secondary"] else colors["card_bg_color"], None),
                 ("tertiary" if new["tertiary"] else "tertiary surface",
                  new["tertiary"]["hex"] if new["tertiary"] else colors["hover_bg_color"], None)]
    new_items += [("wallpaper", item["hex"], item["population"]) for item in new["palette"][:5]]
    for index, (label, color, population) in enumerate(new_items):
        x = 570 + (index % 3) * 166
        y = 116 + (index // 3) * 112
        elements.append(_swatch(x, y, color, label, population))
    elements.append(f'<text x="28" y="450" class="meta">Scheme: {scheme} · '
                    f'Visual median luminance: {new["analysis"]["median_luminance"]:.3f}</text>')
    elements.append('</svg>')
    Path(output).write_text("\n".join(elements), encoding="utf-8")
    return new


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not 1 <= len(args) <= 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    source = Path(args[0])
    if source.is_dir():
        destination = Path(args[1]) if len(args) == 2 else source / "palette-comparisons"
        destination.mkdir(parents=True, exist_ok=True)
        formats = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".svg"}
        files = sorted(path for path in source.iterdir() if path.is_file()
                       and path.suffix.lower() in formats)
        for image in files:
            output = destination / (image.stem + ".svg")
            render(image, output)
            print(output)
    else:
        destination = Path(args[1]) if len(args) == 2 else \
            Path(str(source.with_suffix("")) + "-palette-comparison.svg")
        render(source, destination)
        print(destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
