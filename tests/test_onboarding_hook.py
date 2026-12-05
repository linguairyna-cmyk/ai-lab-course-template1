"""Unit tests for .claude/hooks/onboarding-trigger.py (UserPromptSubmit hook)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / ".claude" / "hooks" / "onboarding-trigger.py"


def run_hook(prompt, project_dir: Path, status=None, raw_stdin=None):
    if status is not None:
        profile = project_dir / ".user-profile"
        profile.mkdir(exist_ok=True)
        content = status if isinstance(status, str) else json.dumps(status)
        (profile / "onboarding-status.json").write_text(content, encoding="utf-8")
    stdin = raw_stdin if raw_stdin is not None else json.dumps({"prompt": prompt, "cwd": str(project_dir)})
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir)}
    result = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True,
                            text=True, env=env, timeout=10)
    return result


class OnboardingHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def assertInjects(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        ctx = data["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(data["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("/onboarding", ctx)

    def assertSilent(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "")

    def test_greetings_trigger_onboarding_for_new_user(self):
        for prompt in ["привіт", "Привіт!", "  HELLO ", "hi", "Доброго ранку!", "вітаю."]:
            with self.subTest(prompt=prompt):
                self.assertInjects(run_hook(prompt, self.project))

    def test_non_greeting_is_ignored(self):
        for prompt in ["привіт, зроби карусель", "меню", "напиши пост про планування", ""]:
            with self.subTest(prompt=prompt):
                self.assertSilent(run_hook(prompt, self.project))

    def test_completed_profile_is_not_reonboarded(self):
        self.assertSilent(run_hook("привіт", self.project, status={"status": "completed"}))

    def test_in_progress_profile_still_gets_resume_context(self):
        self.assertInjects(run_hook("привіт", self.project, status={"status": "in_progress", "step": 3}))

    def test_broken_status_file_does_not_crash(self):
        self.assertInjects(run_hook("привіт", self.project, status="{not json"))

    def test_invalid_stdin_is_ignored(self):
        self.assertSilent(run_hook(None, self.project, raw_stdin="not json at all"))
        self.assertSilent(run_hook(None, self.project, raw_stdin="[1, 2, 3]"))

    def test_hook_writes_nothing(self):
        run_hook("привіт", self.project)
        self.assertEqual(list(self.project.iterdir()), [])

    def write_log(self, rows):
        profile = self.project / ".user-profile"
        profile.mkdir(exist_ok=True)
        table = "| Дата | Напрямок | Що зроблено | Наступний крок | Файли | Статус |\n|---|---|---|---|---|---|\n" + "\n".join(rows)
        (profile / "session-log.md").write_text("## Відкриті справи\n\n" + table + "\n", encoding="utf-8")

    def test_completed_profile_with_open_items_offers_to_continue(self):
        self.write_log(["| 2026-12-01 | Карусель | Текст погоджено | Зробити макет | x | відкрито |",
                        "| 2026-12-02 | Сайт | Структура | Тексти | y | на паузі |"])
        result = run_hook("привіт", self.project, status={"status": "completed"})
        ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Карусель: Зробити макет", ctx)
        self.assertNotIn("Тексти", ctx)
        self.assertIn("/status", ctx)
        self.assertNotIn("/onboarding", ctx)

    def test_completed_profile_with_only_paused_or_done_items_is_silent(self):
        self.write_log(["| 2026-12-02 | Сайт | Структура | Тексти | y | на паузі |",
                        "| 2026-12-03 | Пост | Готово | — | z | готово |"])
        self.assertSilent(run_hook("привіт", self.project, status={"status": "completed"}))

    def test_open_items_do_not_trigger_on_regular_requests(self):
        self.write_log(["| 2026-12-01 | Карусель | Текст погоджено | Зробити макет | x | відкрито |"])
        self.assertSilent(run_hook("зроби пост", self.project, status={"status": "completed"}))

    def test_bare_content_request_routes_to_content_plan_artifact(self):
        for status in (None, {"status": "completed"}):
            for prompt in ["контент", "Контент!", "контент-план", "давай контент", "зроби контент-план на тиждень",
                           "інтерактивний контент-план", "контент план в артефакті", "план контенту на місяць"]:
                with self.subTest(prompt=prompt, status=status):
                    result = run_hook(prompt, self.project, status=status)
                    ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
                    self.assertIn("CONTENT-PLAN-ARTIFACT_UA.md", ctx)
                    self.assertIn("ONE question", ctx)
                    self.assertNotIn("/onboarding", ctx)

    def test_specific_content_requests_are_not_hijacked(self):
        for prompt in ["контент про вигорання для Threads", "напиши пост про планування",
                       "зроби карусель про помилки", "контент-стратегія"]:
            with self.subTest(prompt=prompt):
                self.assertSilent(run_hook(prompt, self.project, status={"status": "completed"}))

    def test_context_keeps_stale_voice_file_rule(self):
        data = json.loads(run_hook("hello", self.project).stdout)
        self.assertIn("02-INSTAGRAM-AGENT/voice.md", data["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__":
    unittest.main()
