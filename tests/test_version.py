import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from trp_strata import __version__


ROOT = Path(__file__).resolve().parents[1]


class VersionTests(unittest.TestCase):
    def test_version_is_exposed_by_the_cli_without_gtk(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = {
                **os.environ,
                "XDG_CONFIG_HOME": directory,
                "XDG_RUNTIME_DIR": directory,
                "DISPLAY": "",
                "WAYLAND_DISPLAY": "",
            }
            result = subprocess.run([sys.executable, "-m", "trp_strata", "--version"],
                                    cwd=ROOT, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"trpstrata {__version__}")

    def test_version_is_a_release_semver(self):
        parts = __version__.split(".")
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(part.isdigit() for part in parts))


if __name__ == "__main__":
    unittest.main()
