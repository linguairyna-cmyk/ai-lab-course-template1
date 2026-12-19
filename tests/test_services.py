"""Tests for service projects: scripts/services.py, status.py --service and the greeting filter. Offline."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "services.py"
sys.path.insert(0, str(ROOT / "scripts"))
import services as sv  # noqa: E402
import status as st  # noqa: E402

LOG = """# Журнал сесій

## Відкриті справи

| Дата | Напрямок | Що зроблено | Наступний крок | Файли | Статус | Послуга |
|---|---|---|---|---|---|---|
| 2026-12-01 | Карусель | Текст | Макет каруселі клубу | PROJECTS/club/ | відкрито | club |
| 2026-12-02 | Пост | Бриф | Текст поста курсу | PROJECTS/course-b1/ | відкрито | course-b1 |
| 2026-12-03 | Сайт | Структура | Загальна справа | | відкрито | |
"""


def run(root, *args):
    return subprocess.run([sys.executable, str(SCRIPT), *args, "--root", str(root)], capture_output=True, text=True,
                          timeout=30)


class ServicesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def log(self):
        (self.root / ".user-profile").mkdir(exist_ok=True)
        (self.root / ".user-profile" / "session-log.md").write_text(LOG, encoding="utf-8")

    def test_add_creates_folder_and_instructions(self):
        r = run(self.root, "add", "club", "Розмовний клуб")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "PROJECTS" / "club" / "SERVICE.md").is_file())
        self.assertIn("AI LAB, послуга: club (Розмовний клуб).", r.stdout)
        self.assertIn("project_mode.py start --service club", r.stdout)
        self.assertIn("status.py --service club", r.stdout)
        self.assertEqual(sv.services(self.root, None), {"club": "Розмовний клуб"})

    def test_add_never_overwrites(self):
        run(self.root, "add", "club", "Розмовний клуб")
        path = self.root / "PROJECTS" / "club" / "SERVICE.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n- Ціна: моя\n", encoding="utf-8")
        self.assertEqual(run(self.root, "add", "club", "Розмовний клуб").returncode, 0)
        self.assertIn("Ціна: моя", path.read_text(encoding="utf-8"))
        self.assertEqual(run(self.root, "add", "club", "Інша назва").returncode, 1)
        self.assertEqual(run(self.root, "add", "Клуб").returncode, 1)

    def test_clients_mode_needs_a_client(self):
        (self.root / "ai-lab-clients.json").write_text(json.dumps({"clients": {"me": "Я"}}), encoding="utf-8")
        self.assertEqual(run(self.root, "add", "club", "Клуб").returncode, 1)
        r = run(self.root, "add", "club", "Клуб", "--client", "me")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "PROJECTS" / "me" / "club" / "SERVICE.md").is_file())
        self.assertIn("клієнт: me (Я), послуга: club (Клуб)", r.stdout)
        self.assertIn("--client me --service club", r.stdout)

    def test_client_without_clients_mode_is_refused(self):
        self.assertEqual(run(self.root, "add", "club", "Клуб", "--client", "me").returncode, 1)

    def test_status_shows_only_this_service(self):
        self.log()
        texts = [s["text"] for s in st.collect(self.root, service="club")["suggestions"]]
        self.assertTrue(any("клубу" in t for t in texts))
        self.assertFalse(any("курсу" in t or "Загальна" in t for t in texts))
        all_texts = [s["text"] for s in st.collect(self.root)["suggestions"]]
        self.assertTrue(any("курсу" in t for t in all_texts) and any("Загальна" in t for t in all_texts))

    def test_status_projects_scope(self):
        for name in ("club", "course-b1"):
            d = self.root / "PROJECTS" / name / "website" / "01-discovery"
            d.mkdir(parents=True)
            (d / "PROJECT_DECISION_LOG.md").write_text("- Status: PROPOSED\n", encoding="utf-8")
        texts = [s["text"] for s in st.collect(self.root, service="club")["suggestions"] if s["area"] == "Проєкт"]
        self.assertEqual(len(texts), 1)
        self.assertIn("club", texts[0])

    def test_greeting_resume_shows_only_this_service(self):
        self.log()
        spec = importlib.util.spec_from_file_location("trigger", ROOT / ".claude" / "hooks" / "onboarding-trigger.py")
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        with mock.patch.dict(os.environ, {"AI_LAB_SERVICE": "club"}):
            items = hook.open_session_items(self.root)
        self.assertEqual(len(items), 1)
        self.assertIn("клубу", items[0])
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AI_LAB_SERVICE", None)
            self.assertEqual(len(hook.open_session_items(self.root)), 3)

    def test_project_mode_names_the_service(self):
        import project_mode as pm
        with mock.patch.object(pm, "ROOT", self.root):
            self.assertIn("ПОСЛУГА НЕ ЗНАЙДЕНА", pm.service_block(None, "club"))
            run(self.root, "add", "club", "Розмовний клуб")
            block = pm.service_block(None, "club")
        self.assertIn("[AI LAB — ПОСЛУГА] Послуга: Розмовний клуб (club)", block)
        self.assertIn("/".join(("PROJECTS", "club", "SERVICE.md")), block)

    def test_docs_match(self):
        claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("scripts/services.py", claude)
        self.assertIn("--service", claude)
        template = (ROOT / "PERSONAL-PROFILES" / "session-log.template.md").read_text(encoding="utf-8")
        self.assertIn("| Послуга |", template)


if __name__ == "__main__":
    unittest.main()
