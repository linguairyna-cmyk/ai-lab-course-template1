"""Tests for scripts/status.py («що далі»). Temporary project folders only."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "status.py"
spec = importlib.util.spec_from_file_location("ailab_status", SCRIPT)
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

LOG = """# Журнал сесій

## Відкриті справи

| Дата | Напрямок | Що зроблено | Наступний крок | Файли | Статус |
|---|---|---|---|---|---|
| 2026-11-20 | Карусель | Погоджено текст | Зробити макет і перевірку | PROJECTS/a/ | відкрито |
| 2026-11-21 | Відео | Субтитри показано | Дочекатися погодження субтитрів | job/ | очікує погодження |
| 2026-11-01 | Сайт | Структура | Тексти сторінок | PROJECTS/b/ | на паузі |
| 2026-10-01 | Пост | Написано | — | | готово |

## Завершено

| Дата | Напрямок | Результат | Файли |
|---|---|---|---|
| 2026-09-01 | Карусель | Погоджено | x | відкрито |
"""


class StatusTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.profile = self.root / ".user-profile"

    def tearDown(self):
        self._tmp.cleanup()

    def complete_profile(self):
        self.profile.mkdir(exist_ok=True)
        (self.profile / "onboarding-status.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")

    def areas(self, data):
        return [s["area"] for s in data["suggestions"]]

    def test_empty_repo_suggests_onboarding_only(self):
        data = st.collect(self.root, date(2026, 12, 5))
        self.assertEqual(self.areas(data), ["Профіль"])
        self.assertIn("З чого продовжимо?", st.markdown(data))

    def test_completed_profile_without_anything_suggests_first_audit(self):
        self.complete_profile()
        data = st.collect(self.root, date(2026, 12, 5))
        self.assertEqual(self.areas(data), ["Результати"])

    def test_session_log_open_items_only_and_waiting_first(self):
        self.complete_profile()
        (self.profile / "session-log.md").write_text(LOG, encoding="utf-8")
        items = st.parse_session_log(LOG)
        self.assertEqual([i["area"] for i in items], ["Карусель", "Відео", "Сайт"])
        data = st.collect(self.root, date(2026, 12, 5))
        texts = [s["text"] for s in data["suggestions"]]
        self.assertTrue(texts[0].startswith("Дочекатися погодження субтитрів"))
        self.assertTrue(any(t.startswith("Зробити макет") for t in texts))
        self.assertFalse(any("Погоджено" == t for t in texts))

    def test_video_project_carousel_and_rules(self):
        self.complete_profile()
        job = self.root / "VIDEO-EDITING-TOOLKIT" / "job"
        job.mkdir(parents=True)
        (job / "transcript.json").write_text("{}", encoding="utf-8")
        log = self.root / "PROJECTS" / "my-site" / "01-discovery" / "PROJECT_DECISION_LOG.md"
        log.parent.mkdir(parents=True)
        log.write_text("### DEC-1\n- Status: PROPOSED\n### DEC-2\n- Status: APPROVED\n### DEC-3\n- Status: PROPOSED\n", encoding="utf-8")
        app_log = self.root / "PROJECTS" / "my-school" / "app" / "01-discovery" / "PROJECT_DECISION_LOG.md"
        app_log.parent.mkdir(parents=True)
        app_log.write_text("### DEC-1\n- Status: PROPOSED\n", encoding="utf-8")
        report = self.root / "PROJECTS" / "x" / "instagram" / "carousel-a" / "carousel-output" / "report.json"
        report.parent.mkdir(parents=True)
        report.write_text(json.dumps({"title": "Демо", "status": "FAIL", "counts": {"FAIL": 2, "WARN": 0}}), encoding="utf-8")
        (self.profile / "corrections-log.md").write_text("| 2026-11-01 | carousel | a | шрифт | шрифт | 2 | PROPOSED_RULE | |\n", encoding="utf-8")
        (self.profile / "carousel-passport.md").write_text("| Обкладинка | L03 | a, b | 2 | PROPOSED_PREF |\n| Нумерація | є | a | 1 | NOTED |\n", encoding="utf-8")
        results = self.profile / "content-results"
        results.mkdir()
        (results / "2026-10-01-audit.md").write_text("#", encoding="utf-8")
        data = st.collect(self.root, date(2026, 12, 5))
        texts = " ".join(s["text"] for s in data["suggestions"])
        self.assertIn("Субтитри чекають", texts)
        self.assertIn("«my-site»: 2 рішення чекають", texts)
        self.assertIn("«my-school (застосунок)»: 1 рішення чекає", texts)
        self.assertIn("«Демо»: перевірка знайшла 2 помилки", texts)
        self.assertIn("1 запропоноване правило", texts)
        self.assertIn("1 нове вподобання у паспорті каруселі", texts)
        self.assertIn("2026-10-01", texts)

    def test_voice_passport_proposals(self):
        self.complete_profile()
        template = (SCRIPT.parent.parent / "PERSONAL-PROFILES" / "voice.template.md").read_text(encoding="utf-8")
        voice = self.profile / "voice.md"
        voice.write_text(template, encoding="utf-8")
        texts = " ".join(s["text"] for s in st.collect(self.root, date(2026, 12, 5))["suggestions"])
        self.assertNotIn("паспорті голосу", texts)
        voice.write_text(template + "\n| 2026-12-01 | пост | a | б | в | г | тон | 2 | PROPOSED_RULE | |\n"
                         "| VOICE-001 | written_sample | | | | | | 3 | | low | PROPOSED_PATTERN | no |\n", encoding="utf-8")
        texts = " ".join(s["text"] for s in st.collect(self.root, date(2026, 12, 5))["suggestions"])
        self.assertIn("1 запропоноване правило у паспорті голосу", texts)
        self.assertIn("1 нове спостереження у паспорті голосу", texts)

    def test_recent_audit_is_not_suggested(self):
        self.complete_profile()
        results = self.profile / "content-results"
        results.mkdir()
        (results / "2026-11-20-audit.md").write_text("#", encoding="utf-8")
        self.assertEqual(st.collect(self.root, date(2026, 12, 5))["suggestions"], [])
        self.assertIn("Незавершених справ не знайдено", st.markdown(st.collect(self.root, date(2026, 12, 5))))

    def test_plural(self):
        self.assertEqual([st.plural(n, "a", "b", "c") for n in (1, 2, 5, 11, 12, 21, 22, 25)],
                         ["1 a", "2 b", "5 c", "11 c", "12 c", "21 a", "22 b", "25 c"])

    def test_cli_json_and_read_only(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--json", "--today", "2026-12-05"],
                                capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout)["today"], "2026-12-05")
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
