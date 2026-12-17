from pathlib import Path
import random
import tempfile
import unittest

from trp_strata import color_extraction as extraction


NOOK_COLORS = (
    ("#111111", 950000),
    ("#F3EFE6", 36000),
    ("#000000", 3000),
    ("#2A2A2A", 7000),
    ("#FF5A1F", 1100),
)


def _rgb(hex_color):
    return extraction.hex_to_rgb(hex_color)


def _weighted_theme_data(colors):
    neutral = []
    chroma = []
    for hex_color, share in colors:
        rgb = _rgb(hex_color)
        linear = tuple(extraction._linearize(channel) for channel in rgb)
        lum = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
        neutral.append((extraction.to_oklab(rgb), share, lum))
        chroma.append((rgb, share))
    return neutral, chroma


def _nook_theme(colors=NOOK_COLORS, options=None):
    neutral, chroma = _weighted_theme_data(colors)
    return extraction.build_theme(neutral, options, chroma_pixels=chroma)


def _nook_svg(path, width, height, orange_fraction=0.0011, orange_corner="br"):
    # Percentage-based, flat shapes exercise scale-independent chroma extraction.
    orange_w = max(1, round(width * orange_fraction ** 0.5))
    orange_h = max(1, round(height * orange_fraction ** 0.5))
    positions = {"tl": (0, 0), "tr": (width - orange_w, 0),
                 "bl": (0, height - orange_h),
                 "br": (width - orange_w, height - orange_h)}
    x, y = positions[orange_corner]
    # Shares are approximately 95% charcoal, 3.6% cream, 0.3% shadow,
    # 0.7% bar and 0.11% orange; shapes do not overlap the orange block.
    path.write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">
<rect width="100%" height="100%" fill="#111111"/>
<rect x="20%" y="20%" width="40%" height="9%" fill="#000000"/>
<rect x="19%" y="19%" width="40%" height="9%" fill="#F3EFE6"/>
<rect x="10%" y="80%" width="70%" height="1%" fill="#2A2A2A"/>
<rect x="{x}" y="{y}" width="{orange_w}" height="{orange_h}" fill="#FF5A1F"/>
</svg>''', encoding="utf-8")


class ThemeExtractionTests(unittest.TestCase):
    EXPECTED_SCHEME_KEYS = {
        "accent_color", "accent_bg_color", "accent_fg_color",
        "destructive_color", "destructive_bg_color", "destructive_fg_color",
        "success_color", "success_bg_color", "success_fg_color",
        "warning_color", "warning_bg_color", "warning_fg_color",
        "error_color", "error_bg_color", "error_fg_color",
        "window_bg_color", "window_fg_color", "view_bg_color", "view_fg_color",
        "headerbar_bg_color", "headerbar_fg_color", "headerbar_border_color",
        "card_bg_color", "card_fg_color", "popover_bg_color", "popover_fg_color",
        "dialog_bg_color", "dialog_fg_color", "sidebar_bg_color", "sidebar_fg_color",
        "shade_color", "scrollbar_outline_color", "muted_fg_color", "hover_bg_color",
    }

    def assert_theme_accessible(self, theme):
        def colors(value):
            if isinstance(value, str) and value.startswith("#"):
                yield value
            elif isinstance(value, dict):
                for child in value.values():
                    yield from colors(child)
            elif isinstance(value, list):
                for child in value:
                    yield from colors(child)

        for color in colors(theme):
            self.assertEqual(len(extraction.hex_to_rgb(color)), 3)
        self.assertGreaterEqual(len(theme["palette"]), 5)
        self.assertLessEqual(len(theme["palette"]), 8)
        for mode, scheme in theme["schemes"].items():
            with self.subTest(mode=mode):
                self.assertTrue(self.EXPECTED_SCHEME_KEYS.issubset(scheme))
                pairs = (
                    ("accent_fg_color", "accent_bg_color"),
                    ("accent_color", "window_bg_color"),
                    ("window_fg_color", "window_bg_color"),
                    ("view_fg_color", "view_bg_color"),
                    ("headerbar_fg_color", "headerbar_bg_color"),
                    ("card_fg_color", "card_bg_color"),
                    ("popover_fg_color", "popover_bg_color"),
                    ("dialog_fg_color", "dialog_bg_color"),
                    ("sidebar_fg_color", "sidebar_bg_color"),
                    ("muted_fg_color", "window_bg_color"),
                )
                for foreground, background in pairs:
                    self.assertGreaterEqual(extraction.contrast(
                        scheme[foreground], scheme[background]), 4.5,
                        f"{mode}: {foreground} / {background}")
                for name in ("destructive", "error", "success", "warning"):
                    self.assertGreaterEqual(extraction.contrast(
                        scheme[name + "_fg_color"], scheme[name + "_bg_color"]), 4.5)
                    self.assertGreaterEqual(extraction.contrast(
                        scheme[name + "_color"], scheme["window_bg_color"]), 4.5)
                # Filled controls are UI, so their foreground contrast also exceeds 3:1.
                self.assertGreaterEqual(extraction.contrast(
                    scheme["accent_fg_color"], scheme["accent_bg_color"]), 3.0)

    def test_nook_desktop_and_mobile_keep_exact_brand_accent(self):
        # The two sizes have the same flat palette and deliberately tiny accent.
        for scale in (1, 2):
            colors = [(color, share * scale) for color, share in NOOK_COLORS]
            theme = _nook_theme(colors)
            self.assertEqual(theme["default_scheme"], "dark")
            self.assertEqual(theme["accent"]["hex"], "#FF5A1F")
            self.assertEqual(theme["accent"]["tier"], 1)
            self.assertIsNone(theme["secondary"])
            self.assertIsNone(theme["tertiary"])
            dark = theme["schemes"]["dark"]
            self.assertEqual(dark["accent_bg_color"], "#FF5A1F")
            self.assertEqual(dark["accent_fg_color"], "#111111")
            self.assertEqual(dark["accent_color"], "#FF5A1F")
            self.assertEqual(dark["window_bg_color"], "#111111")
            self.assertEqual(dark["window_fg_color"], "#F3EFE6")
            self.assertEqual(dark["card_bg_color"], "#181818")
            self.assertEqual(dark["headerbar_bg_color"], "#181818")
            self.assertEqual(dark["headerbar_border_color"], "#3A3A3A")
            light = theme["schemes"]["light"]
            self.assertEqual(light["accent_bg_color"], "#FF5A1F")
            self.assertEqual(light["accent_fg_color"], "#111111")
            self.assertGreaterEqual(extraction.contrast(
                light["accent_color"], light["window_bg_color"]), 4.5)
            self.assertGreater(extraction.luminance(light["window_bg_color"]), 0.8)
            palette = {item["hex"] for item in theme["palette"]}
            for color in ("#111111", "#F3EFE6", "#000000", "#2A2A2A", "#FF5A1F"):
                self.assertIn(color, palette)
            self.assert_theme_accessible(theme)

    def test_colour_character_changes_the_applied_accent(self):
        themes = {variant: _nook_theme(options={"variant": variant})
                  for variant in ("neutral", "tonal", "vibrant")}
        self.assertEqual(themes["tonal"]["schemes"]["dark"]["accent_bg_color"], "#FF5A1F")
        self.assertNotEqual(themes["neutral"]["schemes"]["dark"]["accent_bg_color"],
                            themes["tonal"]["schemes"]["dark"]["accent_bg_color"])
        self.assertNotEqual(themes["vibrant"]["schemes"]["dark"]["accent_bg_color"],
                            themes["tonal"]["schemes"]["dark"]["accent_bg_color"])
        for theme in themes.values():
            self.assert_theme_accessible(theme)

    def test_scale_changes_keep_accent_and_twenty_runs_are_byte_deterministic(self):
        neutral, chroma = _weighted_theme_data(NOOK_COLORS)
        baseline = extraction.export_json(extraction.build_theme(
            neutral, chroma_pixels=chroma))
        for _ in range(20):
            again = extraction.export_json(extraction.build_theme(
                neutral, chroma_pixels=chroma))
            self.assertEqual(again, baseline)
        # Nearest-neighbor resizing changes pixel counts, not the ratios or seed.
        for factor in (1, 8):  # 640x360 -> 5120x2880 in common integer scaling.
            pixels = [(lab, weight * factor * factor, lum) for lab, weight, lum in neutral]
            samples = [(rgb, weight * factor * factor) for rgb, weight in chroma]
            self.assertEqual(extraction.build_theme(pixels, chroma_pixels=samples)["accent"]["hex"],
                             "#FF5A1F")

    def test_removed_orange_uses_neutral_fallback_not_a_hallucinated_accent(self):
        colors = [entry for entry in NOOK_COLORS if entry[0] != "#FF5A1F"]
        theme = _nook_theme(colors)
        self.assertEqual(theme["accent"]["tier"], 0)
        self.assertLess(theme["accent"]["chroma"], 0.01)
        self.assertNotEqual(theme["accent"]["hex"], "#3584E4")
        self.assertEqual(theme["schemes"]["dark"]["window_bg_color"], "#111111")
        self.assertNotIn("#FF5A1F", {item["hex"] for item in theme["palette"]})
        self.assertIsNone(theme["secondary"])

    def test_neutral_fallback_shade_tracks_dominant_wallpaper_tone(self):
        dark = _nook_theme([("#111111", 0.9), ("#F3EFE6", 0.1)])
        light = _nook_theme([("#F3EFE6", 0.9), ("#111111", 0.1)])
        dark_l = extraction.to_oklab(extraction.hex_to_rgb(dark["accent"]["hex"]))[0]
        light_l = extraction.to_oklab(extraction.hex_to_rgb(light["accent"]["hex"]))[0]
        self.assertEqual(dark["accent"]["tier"], 0)
        self.assertEqual(light["accent"]["tier"], 0)
        self.assertGreater(dark_l, light_l)
        self.assert_theme_accessible(dark)
        self.assert_theme_accessible(light)

    def test_large_blue_region_outranks_tiny_orange(self):
        colors = [("#111111", 0.56), ("#F3EFE6", 0.03), ("#000000", 0.002),
                  ("#2A2A2A", 0.007), ("#FF5A1F", 0.001), ("#3584E4", 0.40)]
        theme = _nook_theme(colors)
        self.assertEqual(theme["accent"]["hex"], "#3584E4")
        self.assertEqual(theme["accent"]["tier"], 1)

    def test_tier_threshold_and_accent_hint(self):
        for share, should_find in ((0.0005, True), (0.0002, False)):
            colors = [("#111111", 1 - share), ("#FF5A1F", share)]
            theme = _nook_theme(colors)
            self.assertEqual(theme["accent"]["hex"] == "#FF5A1F", should_find)
        colors = [("#3584E4", 0.2), ("#FF5A1F", 0.001), ("#111111", 0.799)]
        hinted = _nook_theme(colors, {"accent_hint": "#FF6A20"})
        self.assertEqual(hinted["accent"]["hex"], "#FF5A1F")

    def test_semantic_red_stays_separate_from_orange(self):
        theme = _nook_theme()
        accent_hue = theme["accent"]["hue"]
        red_hue = extraction._lab_to_lch(extraction.to_oklab(
            extraction.hex_to_rgb(theme["schemes"]["dark"]["error_bg_color"])))[2]
        self.assertGreaterEqual(extraction._hue_distance(accent_hue, red_hue), 25)
        self.assertLessEqual(extraction._hue_distance(red_hue, 2), 15)

    def test_synthetic_neutrals_noise_and_options(self):
        rng = random.Random(21)
        fixtures = [
            [(0, 0, 0)] * 24,
            [(1, 1, 1)] * 24,
            [(v, v, v) for v in (i / 255 for i in range(256))],
            [(rng.random(), rng.random(), rng.random()) for _ in range(1024)],
            [(0.05, 0.96, 0.18)] * 50 + [(0.055, 0.065, 0.08)] * 950,
            [(0.98, 0.78, 0.78), (0.72, 0.88, 0.98),
             (0.82, 0.94, 0.76), (0.97, 0.89, 0.68)] * 20,
            [(0.15, 0.45, 0.9)],
        ]
        for pixels in fixtures:
            theme = extraction.build_theme(pixels)
            self.assert_theme_accessible(theme)
            self.assertEqual(theme, extraction.build_theme(pixels))
        gray = extraction.build_theme(fixtures[2])
        self.assertEqual(gray["accent"]["tier"], 0)
        self.assertLess(gray["accent"]["chroma"], 0.01)
        self.assertNotEqual(gray["accent"]["hex"], "#3584E4")
        one_pixel = extraction.build_theme(fixtures[-1], {"force_scheme": "light"})
        self.assertEqual(one_pixel["default_scheme"], "light")
        with self.assertRaises(ValueError):
            extraction.build_theme(fixtures[0], {"accent_hint": "not-a-color"})

    def test_exports_interpolation_and_bounded_quantization(self):
        theme = _nook_theme()
        css = extraction.export_css(theme, "dark")
        self.assertIn("@define-color accent_bg_color #FF5A1F", css)
        self.assertIn("--window-bg-color", css)
        self.assertEqual(len(extraction.flat_palette(theme)), 5)
        self.assertEqual(extraction.interpolate_themes(theme, theme, 0.5), theme)
        rng = random.Random(11)
        pixels = [(rng.random(), rng.random(), rng.random()) for _ in range(2048)]
        colors = extraction.quantize(pixels)
        self.assertLessEqual(len(colors), 128)
        self.assertAlmostEqual(sum(weight for _lab, weight in colors), len(pixels))


class ImageLoadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import gi
            gi.require_version("GdkPixbuf", "2.0")
            from gi.repository import GdkPixbuf, GLib
        except (ImportError, ValueError):
            raise unittest.SkipTest("GdkPixbuf is unavailable")
        cls.GdkPixbuf, cls.GLib = GdkPixbuf, GLib

    def _write_rgba(self, path, width, height, pixels):
        data = bytes(channel for pixel in pixels for channel in pixel)
        pixbuf = self.GdkPixbuf.Pixbuf.new_from_bytes(
            self.GLib.Bytes.new(data), self.GdkPixbuf.Colorspace.RGB, True, 8,
            width, height, width * 4)
        pixbuf.savev(str(path), "png", [], [])

    def _write_nook_png(self, path, width, height, corner="br", fraction=0.0011):
        data = bytearray(bytes((17, 17, 17, 255)) * (width * height))

        def fill(x, y, w, h, color):
            row = bytes(color) * w
            for py in range(y, min(height, y + h)):
                start = (py * width + x) * 4
                data[start:start + len(row)] = row

        for x, y, w, h, color in (
                (int(width * .2), int(height * .2), int(width * .4), int(height * .09), (0, 0, 0, 255)),
                (int(width * .19), int(height * .19), int(width * .4), int(height * .09), (243, 239, 230, 255)),
                (int(width * .1), int(height * .8), int(width * .7), max(1, int(height * .01)), (42, 42, 42, 255))):
            fill(x, y, w, h, color)
        ow = max(1, round((width * height * fraction) ** 0.5))
        oh = max(1, round(width * height * fraction / ow))
        x = 0 if corner.endswith("l") else width - ow
        y = 0 if corner.startswith("t") else height - oh
        fill(x, y, ow, oh, (255, 90, 31, 255))
        pixbuf = self.GdkPixbuf.Pixbuf.new_from_bytes(
            self.GLib.Bytes.new(bytes(data)), self.GdkPixbuf.Colorspace.RGB, True, 8,
            width, height, width * 4)
        pixbuf.savev(str(path), "png", [], [])

    def test_named_nook_reference_svg_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, width, height in (("nook-wallpaper-desktop-2560x1440", 2560, 1440),
                                        ("nook-wallpaper-mobile-1080x1920", 1080, 1920)):
                path = Path(directory) / (name + ".svg")
                _nook_svg(path, width, height)
                theme = extraction.extract_theme(path)
                self.assertEqual(theme["accent"]["hex"], "#FF5A1F")
                self.assertEqual(theme["accent"]["tier"], 1)
                self.assertEqual(theme["schemes"]["dark"]["window_bg_color"], "#111111")
                self.assertEqual(theme["schemes"]["dark"]["window_fg_color"], "#F3EFE6")
                swatches = {item["hex"] for item in theme["palette"]}
                self.assertIn("#FF5A1F", swatches)
                self.assertIn("#F3EFE6", swatches)

    def test_nearest_resizing_and_corner_accents_survive(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            for name, width, height in (("down", 640, 360), ("up", 5120, 2880)):
                path = directory / (name + ".svg")
                _nook_svg(path, width, height)
                self.assertEqual(extraction.extract_theme(path)["accent"]["hex"], "#FF5A1F")
            for corner in ("tl", "tr", "bl", "br"):
                path = directory / (corner + ".png")
                self._write_nook_png(path, 512, 512, corner, 0.0005)
                theme = extraction.extract_theme(path)
                self.assertEqual(theme["accent"]["hex"], "#FF5A1F", corner)
                self.assertEqual(theme["accent"]["tier"], 1)
            tiny = directory / "tiny-corner.png"
            self._write_nook_png(tiny, 512, 512, "tl", 0.0002)
            fallback = extraction.extract_theme(tiny)
            self.assertEqual(fallback["accent"]["tier"], 0)
            self.assertLess(fallback["accent"]["chroma"], 0.01)
            self.assertNotEqual(fallback["accent"]["hex"], "#3584E4")

    def test_transparent_png_tiny_real_wallpaper_and_8k(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            corrupt = directory / "corrupt.png"
            corrupt.write_bytes(b"not an image")
            corrupt_theme = extraction.extract_theme(corrupt)
            self.assertEqual(corrupt_theme["analysis"]["image_error"], "decode-failed")
            self.assertEqual(corrupt_theme, extraction.extract_theme(corrupt))
            self.assert_theme_accessible(corrupt_theme)

            alpha = directory / "alpha.png"
            self._write_rgba(alpha, 3, 1, [(255, 0, 0, 0), (0, 0, 255, 255), (0, 255, 0, 128)])
            samples = extraction.load_image(alpha)
            self.assertEqual(len(samples), 2)
            semi = directory / "semi.png"
            self._write_rgba(semi, 1, 1, [(255, 0, 0, 128)])
            srgb = extraction.from_oklab(extraction.load_image(semi)[0][0])
            self.assertAlmostEqual(srgb[0], 0.737, places=2)
            one = directory / "one.png"
            self._write_rgba(one, 1, 1, [(30, 100, 220, 255)])
            self.assert_theme_accessible(extraction.extract_theme(one))

            huge = directory / "8k.svg"
            huge.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="7680" height="4320">'
                            '<rect width="7680" height="4320" fill="#15233b"/>'
                            '<circle cx="3840" cy="2160" r="800" fill="#efb843"/></svg>')
            self.assert_theme_accessible(extraction.extract_theme(huge))

        wallpaper = Path(__file__).resolve().parents[1] / "wallpapers" / "ghibli.png"
        if wallpaper.is_file():
            self.assert_theme_accessible(extraction.extract_theme(wallpaper))

    def assert_theme_accessible(self, theme):
        ThemeExtractionTests().assert_theme_accessible(theme)


if __name__ == "__main__":
    unittest.main()
