"""Tests for scripts/topic_check.py (topic repetition warnings). Temporary files only."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "topic_check.py"
TEMPLATE = Path(__file__).resolve().parent.parent / "PERSONAL-PROFILES" / "topics-log.template.md"
spec = importlib.util.spec_from_file_location("ailab_topic_check", SCRIPT)
tc = importlib.util.module_from_spec(spec)
sys.modules["ailab_topic_check"] = tc
spec.loader.exec_module(tc)

LOG = """# Журнал тем

| Дата | Платформа | Формат | Тема | Кут подачі | Головна думка | Статус | Файл |
|---|---|---|---|---|---|---|---|
| 2026-11-02 | Instagram | карусель | Чому учні кидають курс на другому тижні | помилки | Причина не в ліні, а в задачах без швидкого результату | погоджено | PROJECTS/a/ |
| 2026-11-10 | Threads | тред | Як говорити англійською без страху помилок | інструкція | Помилки — частина навчання | опубліковано | |
| 2026-11-12 | Telegram | допис | Безкоштовний урок як продаж | непопулярна думка | | відхилено | |
"""


def run(cands, log_text=LOG):
    return tc.check(cands, tc.parse_table(log_text, "log"))


class TopicCheckTest(unittest.TestCase):
    def test_parse_log(self):
        rows = tc.parse_table(LOG, "log")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0].angle, "помилки")
        self.assertEqual(rows[2].status, "відхилено")

    def test_same_topic_same_angle(self):
        [r] = run([tc.Topic("Чому учень кидає курс на другому тижні", "помилки")])
        self.assertEqual(r.level, tc.SAME)
        self.assertEqual(r.matches[0].with_date, "2026-11-02")

    def test_same_topic_new_angle_is_similar(self):
        [r] = run([tc.Topic("Чому учні кидають курси", "особиста історія")])
        self.assertEqual(r.level, tc.SIMILAR)

    def test_same_main_idea_is_same_whatever_angle(self):
        [r] = run([tc.Topic("Мотивація на курсі", "міф і правда",
                            "Причина не в ліні, а в задачах без швидкого результату")])
        self.assertEqual(r.level, tc.SAME)

    def test_rejected_topic_is_same(self):
        [r] = run([tc.Topic("Безкоштовний урок як інструмент продажу", "кейс")])
        self.assertEqual(r.level, tc.SAME)
        self.assertIn("відхилили", r.matches[0].reason)

    def test_unrelated_topic_is_new(self):
        [r] = run([tc.Topic("Як вибрати перший онлайн-курс", "чек-лист")])
        self.assertEqual(r.level, tc.NEW)
        self.assertEqual(r.matches, [])

    def test_duplicates_inside_plan(self):
        rs = run([tc.Topic("Як вибрати перший онлайн-курс", "чек-лист"),
                  tc.Topic("Як вибрати свій перший онлайн курс", "чек-лист")], log_text="")
        self.assertEqual(rs[0].level, tc.NEW)
        self.assertEqual(rs[1].level, tc.SAME)
        self.assertEqual(rs[1].matches[0].with_date, "цей план")

    def test_no_angle_identical_wording_is_same(self):
        [r] = run([tc.Topic("Чому учні кидають курс на другому тижні")])
        self.assertEqual(r.level, tc.SAME)

    def test_stopwords_alone_do_not_match(self):
        [r] = run([tc.Topic("Чому як що для", "помилки")])
        self.assertEqual(r.level, tc.NEW)

    def test_template_parses(self):
        rows = tc.parse_table(TEMPLATE.read_text(encoding="utf-8"), "template")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].topic)

    def test_cli_plan_json_and_missing_log(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "log.md").write_text(LOG, encoding="utf-8")
            (d / "plan.md").write_text(
                "| День | Тема | Кут подачі |\n|---|---|---|\n| Пн | Чому учні кидають курс на другому тижні | помилки |\n",
                encoding="utf-8")
            out = subprocess.run([sys.executable, str(SCRIPT), "--log", str(d / "log.md"),
                                  "--plan", str(d / "plan.md"), "--json"],
                                 capture_output=True, text=True, check=True).stdout
            data = json.loads(out)
            self.assertEqual(data["log_rows"], 3)
            self.assertEqual(data["results"][0]["level"], tc.SAME)

            md = subprocess.run([sys.executable, str(SCRIPT), "--log", str(d / "none.md"),
                                 "--topic", "Вигорання викладача"],
                                capture_output=True, text=True, check=True).stdout
            self.assertIn("Журналу тем ще немає", md)
            self.assertIn("НОВА", md)

    def test_cli_without_topics_fails(self):
        p = subprocess.run([sys.executable, str(SCRIPT), "--log", "/nonexistent"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
