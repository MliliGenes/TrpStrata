import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from trp_strata import cli, session


class WaylandIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from trp_strata import core
        except ImportError:
            raise unittest.SkipTest("Gio unavailable; use /usr/bin/python3")
        cls.core = core

    def test_wayland_apply_keeps_theme_path_but_skips_x11_helper(self):
        environment = {
            "XDG_SESSION_TYPE": "wayland",
            "WAYLAND_DISPLAY": "wayland-0",
            "DISPLAY": "",
        }
        with patch.dict(os.environ, environment, clear=False), \
                patch.object(self.core, "apply_theme") as apply_theme, \
                patch.object(self.core, "start_helper") as start_helper:
            cli.apply_config()

        apply_theme.assert_called_once_with()
        start_helper.assert_not_called()

    def test_x11_apply_keeps_existing_theme_and_helper_path(self):
        environment = {
            "XDG_SESSION_TYPE": "x11",
            "DISPLAY": ":99",
            "WAYLAND_DISPLAY": "",
        }
        with patch.dict(os.environ, environment, clear=False), \
                patch.object(self.core, "apply_theme") as apply_theme, \
                patch.object(self.core, "start_helper") as start_helper:
            cli.apply_config()

        apply_theme.assert_called_once_with()
        start_helper.assert_called_once_with()

    def test_real_wayland_desktop_guard_when_socket_is_available(self):
        display = os.environ.get("WAYLAND_DISPLAY")
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        if not display or not runtime:
            self.skipTest("no Wayland environment")
        socket = Path(display) if os.path.isabs(display) else Path(runtime) / display
        if not socket.is_socket():
            self.skipTest("Wayland display socket is not available")

        result = subprocess.run([sys.executable, "-m", "trp_strata", "desktop"],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("need an X11 session", result.stderr)

    def test_wayland_capability_report_is_native_only(self):
        features = session.feature_summary({
            "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0",
        })
        self.assertEqual(features["session"], "wayland")
        self.assertEqual({name for name, enabled in features.items() if enabled},
                         {"session", "native_wallpaper", "themes", "terminal"})


if __name__ == "__main__":
    unittest.main()
