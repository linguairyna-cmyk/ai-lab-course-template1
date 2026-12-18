"""Tests for scripts/env_check.py (session check). Offline: temp git repos, patched environment."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import env_check as ec  # noqa: E402

SETTINGS = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))


def make_repo(tmp: Path, remote: str | None = "https://github.com/someone/ai-lab.git", settings=SETTINGS) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    if remote:
        subprocess.run(["git", "-C", str(tmp), "remote", "add", "origin", remote], check=True)
    (tmp / ".claude").mkdir()
    (tmp / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    return tmp


def by_key(items):
    return {i["key"]: i for i in items}


class EnvCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(Path(self.tmp.name))
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess-1", "CLAUDE_CODE_REMOTE": "true",
                                                "AI_LAB_MODEL_DIR": str(self.root / "models")}, clear=False)
        self.env.start()
        os.environ.pop("AI_LAB_MEMORY", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_settings_register_env_check_after_memory(self):
        # One command: the check must run after the sync, not in parallel with it (Claude Code runs
        # hooks of one event in parallel, and the check then read a stale error and an unrestored profile).
        start = [h["command"] for group in SETTINGS["hooks"]["SessionStart"] for h in group["hooks"]]
        self.assertEqual(len(start), 1)
        self.assertIn("scripts/memory.py", start[0])
        self.assertIn("--with-env-check", start[0])

    def test_hook_mode_writes_marker_and_manual_run_sees_it(self):
        manual = by_key(ec.run_checks(self.root))
        self.assertEqual(manual["hooks"]["status"], "fail")      # hooks did not start in this chat
        self.assertIn("Увімкни мою пам'ять AI LAB", manual["hooks"]["fix"])
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "env_check.py"), "--hook", "--root", str(self.root)],
                             input="{}", capture_output=True, text=True, check=True).stdout
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(context.startswith(ec.CONTEXT_TAG))
        self.assertIn("✅ Автоматичні кроки", context)
        self.assertEqual(by_key(ec.run_checks(self.root))["hooks"]["status"], "ok")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess-2"}):
            self.assertEqual(by_key(ec.run_checks(self.root))["hooks"]["status"], "fail")   # a new chat

    def test_missing_hook_in_settings_fails(self):
        broken = json.loads(json.dumps(SETTINGS))
        broken["hooks"].pop("Stop")
        with tempfile.TemporaryDirectory() as other:
            root = make_repo(Path(other), settings=broken)
            hooks = by_key(ec.run_checks(root, hook_mode=True))["hooks"]
        self.assertEqual(hooks["status"], "fail")
        self.assertIn("Stop", hooks["detail"])

    def test_memory_states(self):
        gdir = ec.git_dir(self.root)
        self.assertEqual(by_key(ec.run_checks(self.root))["memory"]["status"], "unknown")
        (gdir / ec.MEMORY_VISIBILITY).write_text(json.dumps({"visibility": "private"}), encoding="utf-8")
        self.assertEqual(by_key(ec.run_checks(self.root))["memory"]["status"], "ok")
        (gdir / ec.MEMORY_VISIBILITY).write_text(json.dumps({"visibility": "public"}), encoding="utf-8")
        memory = by_key(ec.run_checks(self.root))["memory"]
        self.assertEqual(memory["status"], "fail")
        self.assertIn("приватним", memory["fix"])
        (gdir / ec.MEMORY_ERROR).write_text("push rejected", encoding="utf-8")
        self.assertIn("push rejected", by_key(ec.run_checks(self.root))["memory"]["detail"])
        with mock.patch.dict(os.environ, {"AI_LAB_MEMORY": "off"}):
            self.assertEqual(by_key(ec.run_checks(self.root))["memory"]["status"], "warn")

    def test_memory_without_github_remote(self):
        with tempfile.TemporaryDirectory() as other:
            root = make_repo(Path(other), remote=None)
            self.assertEqual(by_key(ec.run_checks(root))["memory"]["status"], "fail")

    def test_profile_and_local_session(self):
        self.assertEqual(by_key(ec.run_checks(self.root))["profile"]["status"], "warn")
        (self.root / ".user-profile").mkdir()
        (self.root / ".user-profile" / "onboarding-status.json").write_text('{"status": "completed"}', encoding="utf-8")
        self.assertEqual(by_key(ec.run_checks(self.root))["profile"]["status"], "ok")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "", "CLAUDECODE": "1"}):
            items = by_key(ec.run_checks(self.root))
        self.assertIn("лише в хмарній сесії", items["video"]["detail"])
        self.assertEqual(items["chrome"]["status"], "unknown")
        self.assertIn("/chrome", items["chrome"]["detail"])

    def test_cloud_session_warns_about_chrome_and_models(self):
        items = by_key(ec.run_checks(self.root))
        self.assertEqual(items["chrome"]["status"], "warn")
        self.assertIn("телефоні", items["chrome"]["detail"])
        self.assertNotIn("/chrome", items["chrome"]["detail"] + items["chrome"]["fix"])
        self.assertEqual(items["effects"]["status"], "warn")
        (self.root / "models").mkdir()
        (self.root / "models" / "modnet-abc.onnx").write_bytes(b"x")
        (self.root / "models" / "yunet-abc.onnx").write_bytes(b"x")
        self.assertEqual(by_key(ec.run_checks(self.root))["effects"]["status"], "ok")

    def test_client_item_only_in_clients_mode(self):
        self.assertIsNone(ec.check_client(self.root))
        (self.root / "ai-lab-clients.json").write_text(json.dumps({"clients": {"anna": "Анна"}}), encoding="utf-8")
        self.assertEqual(ec.check_client(self.root)["status"], "warn")
        (self.root / ".user-profile").mkdir()
        (self.root / ".user-profile" / ".memory-state.json").write_text(json.dumps({"client": "anna"}), encoding="utf-8")
        item = ec.check_client(self.root)
        self.assertEqual(item["status"], "ok")
        self.assertIn("Анна", item["detail"])
        (self.root / "ai-lab-clients.json").write_text("{}", encoding="utf-8")
        self.assertEqual(ec.check_client(self.root)["status"], "fail")

    def test_human_report_is_ukrainian_and_offline(self):
        report = ec.human_report(ec.run_checks(self.root))
        self.assertIn("Що працює в цій сесії", report)
        self.assertIn("нічого не надсилає", report)
        source = (ROOT / "scripts" / "env_check.py").read_text(encoding="utf-8")
        for forbidden in ("urllib", "requests", "http.client", "socket"):
            self.assertNotIn(f"import {forbidden}", source)


if __name__ == "__main__":
    unittest.main()
