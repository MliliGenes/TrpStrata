import unittest

from trp_strata import session


class SessionTests(unittest.TestCase):
    def test_explicit_session_type_wins(self):
        self.assertEqual(session.session_type({"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":1"}), "wayland")
        self.assertEqual(session.session_type({"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "wayland-0"}), "x11")

    def test_display_fallbacks_and_unknown_session(self):
        self.assertEqual(session.session_type({"WAYLAND_DISPLAY": "wayland-0"}), "wayland")
        self.assertEqual(session.session_type({"DISPLAY": ":1"}), "x11")
        self.assertEqual(session.session_type({}), "unknown")

    def test_graphical_requires_the_display_for_the_declared_session(self):
        self.assertTrue(session.graphical({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":1"}))
        self.assertTrue(session.supports_desktop_layer({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":1"}))
        self.assertFalse(session.graphical({"XDG_SESSION_TYPE": "x11"}))
        self.assertFalse(session.supports_desktop_layer({"XDG_SESSION_TYPE": "x11"}))
        self.assertTrue(session.graphical({"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}))
        self.assertFalse(session.graphical({"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":1"}))

    def test_wayland_keeps_native_features_but_disables_x11_layer(self):
        features = session.feature_summary({"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"})
        self.assertTrue(features["native_wallpaper"])
        self.assertTrue(features["themes"])
        self.assertTrue(features["terminal"])
        self.assertFalse(features["desktop_widgets"])
        self.assertFalse(features["video_wallpaper"])
