"""Runs the repository health checks as a unit test so `python -m unittest` covers them too."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class RepositoryChecksTest(unittest.TestCase):
    def test_repository_checks_pass(self):
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_repo.py")],
                                cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
