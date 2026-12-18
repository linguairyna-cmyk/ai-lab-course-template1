"""Тести scripts/update_ai_lab.py: python3 -m unittest discover -s tests"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import update_ai_lab as u  # noqa: E402


def write(root: Path, files: dict) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


BASE = {
    "CLAUDE.md": "rules v1",
    ".claude/skills/menu/SKILL.md": "menu v1",
    "docs/a.md": "a v1",
    "docs/old.md": "old v1",
    "docs/edited-by-user.md": "e v1",
    "docs/both.md": "both v1",
    "PERSONAL-PROFILES/README.md": "pp readme v1",
    "PERSONAL-PROFILES/voice.template.md": "voice tpl v1",
    "PROJECTS/README.md": "projects v1",
    "PROJECTS/_TEMPLATES/log.template.html": "log v1",
}


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        v1 = write(self.tmp / "v1", BASE)
        (v1 / u.MANIFEST).write_text(json.dumps(u.build_manifest(v1, "v1")), encoding="utf-8")
        # копія учасника = v1 + власні правки й дані
        self.local = self.tmp / "local"
        shutil.copytree(v1, self.local)
        write(self.local, {
            "docs/edited-by-user.md": "e mine",
            "docs/both.md": "both mine",
            "docs/my-own.md": "my notes",
            ".user-profile/voice.md": "private",
            "PERSONAL-PROFILES/USER-WORKING-RULES.md": "my rules",
            "PROJECTS/my-site/index.html": "<p>mine</p>",
        })
        # нова версія шаблону
        v2 = dict(BASE)
        v2.update({"CLAUDE.md": "rules v2", "docs/both.md": "both v2", "docs/new.md": "new",
                   "PERSONAL-PROFILES/voice.template.md": "voice tpl v2",
                   "PERSONAL-PROFILES/USER-WORKING-RULES.md": "template rules",
                   "PROJECTS/_TEMPLATES/log.template.html": "log v2"})
        del v2["docs/old.md"]
        self.v2 = write(self.tmp / "v2", v2)
        (self.v2 / u.MANIFEST).write_text(json.dumps(u.build_manifest(self.v2, "v2")), encoding="utf-8")

    def test_clients_list_is_protected(self):
        self.assertTrue(u.is_protected("ai-lab-clients.json"))

    def test_plan_classifies_changes(self):
        plan = u.plan_update(self.local, self.v2)
        self.assertEqual(plan["add"], ["docs/new.md"])
        self.assertEqual(sorted(plan["update"]), ["CLAUDE.md", "PERSONAL-PROFILES/voice.template.md",
                                                  "PROJECTS/_TEMPLATES/log.template.html"])
        self.assertEqual(plan["keep_local"], ["docs/edited-by-user.md"])
        self.assertEqual(plan["conflict"], ["docs/both.md"])
        self.assertEqual(plan["delete"], ["docs/old.md"])

    def test_dry_run_changes_nothing(self):
        before = {r: p.read_text() for r, p in u.list_files(self.local).items()}
        self.assertEqual(u.main(["--source", str(self.v2), "--target", str(self.local)]), 1)
        after = {r: p.read_text() for r, p in u.list_files(self.local).items()}
        self.assertEqual(before, after)

    def test_apply_protects_personal_data_and_conflicts(self):
        self.assertEqual(u.main(["--source", str(self.v2), "--target", str(self.local), "--apply"]), 1)
        read = lambda r: (self.local / r).read_text()
        self.assertEqual(read("CLAUDE.md"), "rules v2")
        self.assertEqual(read("docs/new.md"), "new")
        self.assertFalse((self.local / "docs/old.md").exists())
        self.assertEqual(read("docs/edited-by-user.md"), "e mine")
        self.assertEqual(read("docs/both.md"), "both mine")
        self.assertEqual(read("docs/my-own.md"), "my notes")
        self.assertEqual(read(".user-profile/voice.md"), "private")
        self.assertEqual(read("PERSONAL-PROFILES/USER-WORKING-RULES.md"), "my rules")
        self.assertEqual(read("PROJECTS/my-site/index.html"), "<p>mine</p>")
        # конфлікт без бази — наступний план знову показує його як конфлікт
        manifest = json.loads(read(u.MANIFEST))
        self.assertEqual(manifest["version"], "v2")
        self.assertNotIn("docs/both.md", manifest["files"])
        self.assertIn("docs/both.md", u.plan_update(self.local, self.v2)["conflict"])

    def test_force_overwrites_conflicts(self):
        self.assertEqual(u.main(["--source", str(self.v2), "--target", str(self.local), "--apply", "--force"]), 0)
        self.assertEqual((self.local / "docs/both.md").read_text(), "both v2")
        self.assertEqual((self.local / "PERSONAL-PROFILES/USER-WORKING-RULES.md").read_text(), "my rules")

    def test_old_copy_without_manifest_never_deletes(self):
        (self.local / u.MANIFEST).unlink()
        plan = u.plan_update(self.local, self.v2)
        self.assertFalse(plan["has_manifest"])
        self.assertEqual(plan["delete"], [])
        self.assertIn("CLAUDE.md", plan["conflict"])
        u.main(["--source", str(self.v2), "--target", str(self.local), "--apply"])
        self.assertEqual((self.local / "CLAUDE.md").read_text(), "rules v1")
        self.assertTrue((self.local / "docs/old.md").exists())

    def test_old_copy_updates_known_versions_without_force(self):
        # стара копія без маніфесту; history шаблону знає колишні версії файлів
        (self.local / u.MANIFEST).unlink()
        manifest = json.loads((self.v2 / u.MANIFEST).read_text(encoding="utf-8"))
        manifest["history"] = {rel: [u.sha256(self.tmp / "v1" / rel)] for rel in ("CLAUDE.md", "docs/both.md")}
        (self.v2 / u.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
        plan = u.plan_update(self.local, self.v2)
        self.assertIn("CLAUDE.md", plan["update"])          # не правлено людиною — оновлюється
        self.assertIn("docs/both.md", plan["conflict"])     # людина правила — лишається конфліктом
        self.assertEqual(plan["delete"], [])
        code = u.main(["--source", str(self.v2), "--target", str(self.local), "--apply"])
        self.assertEqual(code, 1)                           # конфлікт лишився
        self.assertEqual((self.local / "CLAUDE.md").read_text(), "rules v2")
        self.assertEqual((self.local / "docs/both.md").read_text(), "both mine")
        self.assertEqual((self.local / ".user-profile/voice.md").read_text(), "private")
        saved = json.loads((self.local / u.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("history", saved)
        self.assertNotIn("docs/both.md", saved["files"])

    def test_git_url_source(self):
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.v2)], check=True)
        subprocess.run(["git", "-C", str(self.v2), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.v2), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-q", "-m", "v2"], check=True)
        code = u.main(["--source", f"file://{self.v2}", "--target", str(self.local), "--apply", "--force"])
        self.assertEqual(code, 0)
        self.assertEqual((self.local / "CLAUDE.md").read_text(), "rules v2")
        self.assertFalse((self.local / ".git").exists() and (self.local / ".git/source").exists())

    def test_rejects_non_ai_lab_target(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertEqual(u.main(["--source", str(self.v2), "--target", str(empty)]), 2)


if __name__ == "__main__":
    unittest.main()
