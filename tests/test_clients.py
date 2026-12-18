"""Tests for scripts/clients.py (clients of multi-client mode). Offline, temp folders only."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "clients.py"
sys.path.insert(0, str(ROOT / "scripts"))
import clients as cl  # noqa: E402
import memory  # noqa: E402


def run(root, *args):
    return subprocess.run([sys.executable, str(SCRIPT), *args, "--root", str(root)], capture_output=True, text=True,
                          timeout=30)


class ClientsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_add_turns_mode_on_and_prints_instructions(self):
        r = run(self.root, "add", "Maria", "Марія")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads((self.root / "ai-lab-clients.json").read_text(encoding="utf-8"))
        self.assertEqual(data, {"clients": {"maria": "Марія"}})
        self.assertIn("AI LAB, клієнт: maria (Марія).", r.stdout)
        self.assertIn("CLAUDE.md", r.stdout)

    def test_file_is_accepted_by_memory(self):
        run(self.root, "add", "maria", "Марія")
        run(self.root, "add", "olena-k", "Олена")
        self.assertEqual(memory.load_clients(self.root), {"maria": "Марія", "olena-k": "Олена"})

    def test_bad_name_and_clash_are_refused(self):
        self.assertEqual(run(self.root, "add", "Марія").returncode, 1)
        run(self.root, "add", "maria", "Марія")
        r = run(self.root, "add", "maria", "Марина")
        self.assertEqual(r.returncode, 1)
        self.assertIn("уже є", r.stderr)
        self.assertEqual(run(self.root, "add", "maria", "Марія").returncode, 0)  # same again is fine

    def test_instructions_for_unknown_client_fail(self):
        self.assertEqual(run(self.root, "instructions", "maria").returncode, 1)
        run(self.root, "add", "maria", "Марія")
        r = run(self.root, "instructions", "maria")
        self.assertIn("клієнт: maria (Марія)", r.stdout)

    def test_instructions_line_matches_claude_md(self):
        text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("AI LAB, клієнт:", text)
        self.assertIn("scripts/clients.py", text)
        self.assertIn(cl.instructions("maria", "Марія"),
                      (ROOT / "00-START-HERE" / "MULTIPLE-CLIENTS_UA.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
