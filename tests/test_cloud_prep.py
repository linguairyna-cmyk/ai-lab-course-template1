"""Tests for scripts/cloud_prep.py (background video-toolkit setup in cloud chats). Offline: fake setup script."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import cloud_prep as cp  # noqa: E402
import env_check as ec  # noqa: E402

SETTINGS = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))


def make_repo(tmp: Path, script_body: str) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    setup = tmp / cp.SETUP
    setup.parent.mkdir(parents=True)
    setup.write_text("#!/usr/bin/env bash\n" + script_body, encoding="utf-8")
    return tmp


class CloudPrepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}, clear=False)
        self.env.start()
        os.environ.pop("AI_LAB_CLOUD_PREP", None)
        self.ready = mock.patch.object(ec, "video_ready", return_value=False)
        self.ready.start()

    def tearDown(self):
        # A background run still writing into .git would make the folder removal race ("Directory not empty").
        root = Path(self.tmp.name)
        if (root / ".git").exists() and cp.status(root).get("status") == "running":
            cp.wait(root, timeout=20, poll=0.1)
        self.ready.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_settings_start_prep_before_memory_silently(self):
        command = SETTINGS["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertLess(command.index("scripts/cloud_prep.py"), command.index("scripts/memory.py"))
        self.assertIn("cloud_prep.py\" start >/dev/null 2>&1;", command)   # stdout must stay the hook's JSON

    def test_background_run_records_done(self):
        root = make_repo(Path(self.tmp.name), "sleep 0.5; echo ok\n")
        self.assertEqual(cp.status(root)["status"], "not_started")
        self.assertEqual(cp.start(root)["status"], "running")
        self.assertEqual(cp.start(root)["status"], "running")          # never twice at once
        result = cp.wait(root, timeout=20, poll=0.2)
        self.assertEqual(result["status"], "done")
        self.assertIn("ok", Path(result["log"]).read_text())
        self.assertEqual(ec.cloud_prep_status(root), "done")

    def test_failure_is_reported_and_can_restart(self):
        root = make_repo(Path(self.tmp.name), "exit 3\n")
        cp.start(root)
        self.assertEqual(cp.wait(root, timeout=20, poll=0.2)["status"], "failed")
        self.assertEqual(ec.cloud_prep_status(root), "failed")
        self.assertEqual(cp.start(root)["status"], "running")           # a failed run may be retried
        # The restarted run is a detached process writing into .git; let it finish before tearDown removes the folder.
        self.assertEqual(cp.wait(root, timeout=20, poll=0.2)["status"], "failed")

    def test_not_needed_outside_cloud_when_ready_or_off(self):
        root = make_repo(Path(self.tmp.name), "exit 0\n")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": ""}):
            self.assertEqual(cp.start(root)["status"], "not_needed")
        with mock.patch.object(ec, "video_ready", return_value=True):
            self.assertEqual(cp.start(root)["status"], "not_needed")
        with mock.patch.dict(os.environ, {"AI_LAB_CLOUD_PREP": "off"}):
            self.assertEqual(cp.start(root)["status"], "off")
        self.assertFalse((ec.git_dir(root) / cp.STATE).exists())

    def test_environment_offer_shown_once(self):
        root = make_repo(Path(self.tmp.name), "exit 0\n")
        self.assertIsNotNone(ec.check_cloud_environment(root))
        (root / ".user-profile").mkdir()
        (root / ".user-profile" / "cloud-environment.json").write_text('{"offered": true}', encoding="utf-8")
        self.assertIsNone(ec.check_cloud_environment(root))

    def test_setup_script_waits_for_background_run(self):
        source = (ROOT / "VIDEO-EDITING-TOOLKIT" / "scripts" / "setup_cloud_environment.sh").read_text()
        self.assertIn("\"$CLOUD_PREP\" wait", source)
        self.assertIn("AI_LAB_PREP_CHILD", source)


if __name__ == "__main__":
    unittest.main()
