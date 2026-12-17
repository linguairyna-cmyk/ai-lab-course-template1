"""Tests for scripts/update_check.py (new-version notice at chat start). Offline: the "template" is a local folder."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import env_check as ec  # noqa: E402
import update_ai_lab as ual  # noqa: E402
import update_check as uc  # noqa: E402

FILES = {"CLAUDE.md": "rules v1", ".claude/skills/menu/SKILL.md": "menu v1", "docs/a.md": "a v1"}


def write(root: Path, files: dict) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def manifest(root: Path, version: str) -> None:
    (root / ual.MANIFEST).write_text(json.dumps(ual.build_manifest(root, version)), encoding="utf-8")


class UpdateCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.template = write(self.tmp / "template", FILES)
        manifest(self.template, "v1")
        self.local = self.tmp / "local"
        shutil.copytree(self.template, self.local)
        subprocess.run(["git", "init", "-q", str(self.local)], check=True)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AI_LAB_UPDATE_CHECK", None)

    def refresh(self, **kw):
        return uc.refresh(self.local, source=str(self.template), **kw)

    def test_up_to_date_is_silent(self):
        result = self.refresh()
        self.assertEqual((result["status"], result["ok"], result["count"]), ("checked", True, 0))
        self.assertIsNone(uc.pending(self.local))

    def test_new_template_file_is_counted_and_announced_once(self):
        write(self.template, {"docs/a.md": "a v2", "docs/new.md": "new"})
        manifest(self.template, "v2")
        result = self.refresh()
        self.assertEqual((result["count"], result["add"], result["update"]), (2, 1, 1))
        first = uc.pending(self.local, mark_announced=True)
        self.assertEqual(first["count"], 2)
        self.assertIsNone(uc.pending(self.local, mark_announced=True))     # the same update: mentioned once
        self.assertEqual(uc.pending(self.local)["count"], 2)               # a manual report still shows it

    def test_reminder_after_a_week_and_on_a_new_update(self):
        write(self.template, {"docs/new.md": "new"})
        self.refresh()
        uc.pending(self.local, mark_announced=True)
        state = uc.read_state(uc.git_dir(self.local))
        state["announced_at"] -= uc.REMIND_AFTER + 10
        uc.write_state(uc.git_dir(self.local), state)
        self.assertIsNotNone(uc.pending(self.local, mark_announced=True))
        uc.pending(self.local, mark_announced=True)
        write(self.template, {"docs/another.md": "x"})
        self.refresh(force=True)
        self.assertIsNotNone(uc.pending(self.local, mark_announced=True))  # a different set of changes

    def test_result_is_cached_for_a_day(self):
        self.refresh()
        write(self.template, {"docs/new.md": "new"})
        self.assertEqual(self.refresh()["status"], "cached")
        self.assertEqual(self.refresh(force=True)["count"], 1)

    def test_failure_is_silent_and_retried_later(self):
        result = uc.refresh(self.local, source=str(self.tmp / "missing"))
        self.assertEqual((result["status"], result["ok"]), ("checked", False))
        self.assertIsNone(uc.pending(self.local, mark_announced=True))
        self.assertEqual(self.refresh()["status"], "cached")               # not retried at once
        state = uc.read_state(uc.git_dir(self.local))
        state["checked"] -= uc.FAIL_TTL + 10
        uc.write_state(uc.git_dir(self.local), state)
        self.assertEqual(self.refresh()["ok"], True)

    def test_off_switch_and_not_a_copy_and_template_itself(self):
        with mock.patch.dict(os.environ, {"AI_LAB_UPDATE_CHECK": "off"}):
            self.assertEqual(self.refresh()["status"], "off")
        plain = self.tmp / "plain"
        plain.mkdir()
        self.assertEqual(uc.refresh(plain, source=str(self.template))["status"], "not_applicable")
        subprocess.run(["git", "-C", str(self.local), "remote", "add", "origin",
                        "https://github.com/Example/Template.git"], check=True)
        self.assertEqual(uc.refresh(self.local, source="https://github.com/example/template")["status"],
                         "template_itself")
        self.assertFalse((uc.git_dir(self.local) / uc.STATE).exists())

    def test_protected_personal_files_never_count(self):
        personal = ["." + "user-profile/voice.md", "PROJECTS/" + "mine/notes.md"]   # built at runtime: not repo links
        write(self.template, {rel: "x" for rel in personal})
        self.assertEqual(self.refresh()["count"], 0)

    def test_env_check_item_for_claude(self):
        write(self.template, {"docs/new.md": "new"})
        self.refresh()
        item = ec.check_update(self.local, hook_mode=True)
        self.assertEqual(item["status"], "info")
        self.assertIn("1 файл", item["detail"])
        self.assertIn("онови AI LAB", item["fix"])
        self.assertIsNone(ec.check_update(self.local, hook_mode=True))    # already announced
        context = ec.hook_context([item])
        self.assertIn("Нова версія AI LAB", context)
        self.assertIn("не повторюй", context)

    def test_session_start_hook_runs_the_check_before_memory_and_keeps_stdout_clean(self):
        settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        command = settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn('update_check.py" refresh >/dev/null 2>&1;', command)
        self.assertLess(command.index("update_check.py"), command.index("scripts/memory.py"))


if __name__ == "__main__":
    unittest.main()
