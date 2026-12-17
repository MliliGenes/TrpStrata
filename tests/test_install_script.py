import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def supported_system_python():
    scripts = (
        "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')",
        "import gi, cairo; gi.require_version('Gtk', '3.0'); "
        "gi.require_version('GdkPixbuf', '2.0')",
    )
    try:
        return all(subprocess.run(["/usr/bin/python3", "-c", script],
                                  capture_output=True, timeout=10, check=False).returncode == 0
                   for script in scripts)
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(supported_system_python(), "the supported GTK system Python is unavailable")
class InstallerScriptTests(unittest.TestCase):
    def run_command(self, command, environment):
        result = subprocess.run(command, cwd=ROOT, env=environment,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_install_and_update_in_an_isolated_home(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "goinfre").mkdir()
            (home / ".local/share/themes/adw-gtk3").mkdir(parents=True)
            (home / ".local/share/themes/adw-gtk3-dark").mkdir(parents=True)
            runtime = home / "runtime"
            runtime.mkdir(mode=0o700)
            environment = {
                **os.environ,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_RUNTIME_DIR": str(runtime),
                "XDG_SESSION_TYPE": "x11",
                "DISPLAY": ":99",
                "WAYLAND_DISPLAY": "",
            }
            config_environment = {**environment, "DISPLAY": ""}

            self.run_command(["bash", str(ROOT / "install.sh"), "--no-start"], environment)

            link = home / ".local/share/trpstrata"
            app = home / "goinfre/trpstrata/app"
            cache = home / "goinfre/trpstrata/cache"
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.resolve(), app.resolve())
            self.assertTrue((app / "trpstrata").is_file())
            self.assertEqual((app / "trpstrata").read_text().splitlines()[0], "#!/usr/bin/python3")
            self.assertTrue((home / ".local/bin/trpstrata").is_symlink())
            self.assertTrue((home / ".config/autostart/trpstrata-desktop.desktop").is_file())
            self.assertTrue(cache.is_dir())

            launcher = home / ".local/bin/trpstrata"
            self.run_command([str(launcher), "config", "set", "theme_variant", "vibrant"], config_environment)
            paths = json.loads(self.run_command([str(launcher), "paths"], config_environment).stdout)
            self.assertEqual(Path(paths["app"]).resolve(), app.resolve())
            self.assertEqual(Path(paths["cache"]).resolve(), cache.resolve())

            # A second install must replace only the staged application and retain user config.
            self.run_command(["bash", str(ROOT / "install.sh"), "--no-start"], environment)
            self.assertEqual(self.run_command([str(launcher), "config", "get", "theme_variant"], config_environment).stdout.strip(),
                             "vibrant")

            # The storage uninstaller is safe to run independently of desktop restoration.
            self.run_command([
                "/usr/bin/python3", "-m", "trp_strata.install_storage", "uninstall",
            ], environment)
            self.assertFalse(link.exists())
            self.assertFalse(app.exists())
            self.assertFalse(cache.exists())
            self.assertTrue((home / ".local/share/themes/adw-gtk3").exists())

    def test_bundled_uninstaller_restores_then_removes_the_install(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "goinfre").mkdir()
            (home / ".local/share/themes/adw-gtk3").mkdir(parents=True)
            (home / ".local/share/themes/adw-gtk3-dark").mkdir(parents=True)
            runtime = home / "runtime"
            runtime.mkdir(mode=0o700)
            environment = {
                **os.environ,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_RUNTIME_DIR": str(runtime),
                "XDG_SESSION_TYPE": "x11",
                "DISPLAY": ":99",
                "WAYLAND_DISPLAY": "",
            }
            config_environment = {**environment, "DISPLAY": ""}
            self.run_command(["bash", str(ROOT / "install.sh"), "--no-start"], environment)

            destination = home / ".local/share/trpstrata"
            launcher = home / ".local/bin/trpstrata"
            (home / ".local/bin/ws").symlink_to(destination / "trpstrata")
            (home / ".local/bin/wallpaper-studio").symlink_to(
                home / ".local/share/wallpaper-studio/wallpaper-studio")
            self.run_command([str(launcher), "config", "set", "theme_variant", "subtle"], config_environment)

            result = self.run_command([str(destination / "uninstall.sh")], config_environment)
            self.assertIn("trpStrata removed", result.stdout)
            self.assertFalse(launcher.exists())
            self.assertFalse((home / ".local/bin/ws").exists())
            self.assertFalse((home / ".local/bin/wallpaper-studio").is_symlink())
            self.assertFalse(destination.exists())
            self.assertFalse((home / "goinfre/trpstrata/app").exists())
            self.assertFalse((home / "goinfre/trpstrata/cache").exists())
            self.assertFalse((home / ".config/trpstrata").exists())
            self.assertFalse((home / ".config/autostart/trpstrata-desktop.desktop").exists())
            self.assertFalse((home / ".local/share/applications/io.github.TrpStrata.desktop").exists())
            self.assertTrue((home / ".local/share/themes/adw-gtk3").exists())

    def test_bundled_uninstaller_stops_before_removing_on_restore_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "goinfre").mkdir()
            (home / ".local/share/themes/adw-gtk3").mkdir(parents=True)
            (home / ".local/share/themes/adw-gtk3-dark").mkdir(parents=True)
            runtime = home / "runtime"
            runtime.mkdir(mode=0o700)
            environment = {
                **os.environ,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_RUNTIME_DIR": str(runtime),
                "XDG_SESSION_TYPE": "x11",
                "DISPLAY": ":99",
                "WAYLAND_DISPLAY": "",
            }
            self.run_command(["bash", str(ROOT / "install.sh"), "--no-start"], environment)
            destination = home / ".local/share/trpstrata"
            launcher = home / ".local/bin/trpstrata"
            installed_launcher = home / "goinfre/trpstrata/app/trpstrata"
            installed_launcher.write_text("#!/bin/sh\nexit 7\n")
            installed_launcher.chmod(0o755)

            result = subprocess.run([str(destination / "uninstall.sh")], cwd=ROOT,
                                    env=environment, capture_output=True, text=True, timeout=120)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(launcher.is_symlink())
            self.assertTrue(destination.is_symlink())
            self.assertTrue((home / "goinfre/trpstrata/app").exists())
            self.assertTrue((home / ".config/autostart/trpstrata-desktop.desktop").exists())


if __name__ == "__main__":
    unittest.main()
