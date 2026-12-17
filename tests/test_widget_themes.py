import unittest

from trp_strata import styles


class WidgetThemeTests(unittest.TestCase):
    def test_all_builtin_styles_have_a_stylesheet_and_nook_is_unchanged(self):
        self.assertEqual(styles.widget_stylesheet("nook", "dark"), "")
        for name, _label in styles.WIDGET_STYLES:
            with self.subTest(name=name):
                if name == "nook":
                    continue
                css = styles.widget_stylesheet(name, "dark")
                self.assertIn("#ws-desktop-widgets .desktop-widget", css)
                self.assertNotIn("%%", css)

    def test_nothing_uses_its_light_and_dark_design_tokens(self):
        dark = styles.widget_stylesheet("nothing", "dark")
        light = styles.widget_stylesheet("nothing", "light")
        self.assertIn("#0D0D0D", dark)
        self.assertIn("#D71921", dark)
        self.assertIn("#F2F2F2", light)
        self.assertIn("#D71921", light)

    def test_google_and_apple_keep_wallpaper_derived_semantic_colors(self):
        google = styles.widget_stylesheet("google", "dark")
        apple = styles.widget_stylesheet("apple", "light")
        self.assertIn("@define-color style_accent @accent_bg_color", google)
        self.assertIn("@define-color style_tint @accent_bg_color", apple)

    def test_transparent_style_has_no_filled_surfaces(self):
        css = styles.widget_stylesheet("transparent", "dark")
        self.assertIn("Transparent", dict(styles.WIDGET_STYLES)["transparent"])
        self.assertIn("#ws-desktop-widgets .desktop-widget", css)
        for declaration in (part.strip() for part in css.split(";") if ":" in part):
            property_name, value = declaration.split(":", 1)
            if property_name.strip().startswith("background"):
                self.assertIn(value.strip(), ("transparent", "none"), declaration)

    def test_unknown_style_falls_back_to_nook(self):
        self.assertEqual(styles.widget_stylesheet("invalid", "dark"), "")


if __name__ == "__main__":
    unittest.main()
