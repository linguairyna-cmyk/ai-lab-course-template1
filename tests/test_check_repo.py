"""Runs the repository health checks as a unit test so `python -m unittest` covers them too."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class RepositoryChecksTest(unittest.TestCase):
    def test_repository_checks_pass(self):
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_repo.py")],
                                cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class PublicDriveAllowTest(unittest.TestCase):
    """The public-Drive exception is one exact link in one file; every other Drive link still fails."""

    def check(self, relpath, text):
        spec = importlib.util.spec_from_file_location("check_repo_mod", ROOT / "scripts" / "check_repo.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            mod.ROOT = Path(tmp)
            f = Path(tmp) / relpath
            f.parent.mkdir(parents=True)
            f.write_text(text, encoding="utf-8")
            return mod.check_privacy([f])

    def test_exception_is_narrow(self):
        drive = "https://drive." + "google.com/file/d/"  # split so this file itself passes the privacy check
        allowed = drive + "1EKlCqzlD4rO1lePSOEC8NsaFHcYehVod/view"
        catalog = "/".join(["VIDEO-EDITING-TOOLKIT", "v2", "sfx-catalog.json"])
        self.assertEqual(self.check(catalog, allowed), [])
        self.assertTrue(self.check("notes/other.json", allowed))
        self.assertTrue(self.check(catalog, drive + "1" + "A" * 32 + "/view"))


if __name__ == "__main__":
    unittest.main()
