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
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir), "CLAUDE_CODE_REMOTE": ""}  # not cloud: no environment offer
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
        for prompt in ["меню", "змонтуй відео", ""]:
            with self.subTest(prompt=prompt):
                self.assertSilent(run_hook(prompt, self.project))
        for prompt in ["привіт, зроби карусель", "напиши пост про планування"]:
            with self.subTest(prompt=prompt):
                self.assertNotIn("ONBOARDING", run_hook(prompt, self.project).stdout)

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
        self.assertNotIn("WHAT'S NEXT", run_hook("зроби пост", self.project, status={"status": "completed"}).stdout)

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
                result = run_hook(prompt, self.project, status={"status": "completed"})
                self.assertNotIn("CONTENT-PLAN-ARTIFACT_UA.md", result.stdout)

    def test_context_keeps_stale_voice_file_rule(self):
        data = json.loads(run_hook("hello", self.project).stdout)
        self.assertIn("02-INSTAGRAM-AGENT/voice.md", data["hookSpecificOutput"]["additionalContext"])


    def marketing(self, prompt, status=None):
        result = run_hook(prompt, self.project, status=status)
        self.assertEqual(result.returncode, 0, result.stderr)
        if not result.stdout.strip():
            return None
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_marketing_requests_pick_matching_skills(self):
        cases = {
            "допоможи з офером курсу": ["offers"],
            "плануємо запуск набору на курс у січні": ["launch"],
            "напиши продаючий опис курсу": ["copywriting", "customer-research", "content-strategy", "marketing-psychology", "social"],
            "як збільшити продажі курсу": ["offers", "copywriting"],
            "які заперечення в моєї аудиторії": ["customer-research"],
            "порівняй ціни конкурентів на сайтах": ["competitor-profiling"],
            "вичитай цей текст": ["copy-editing", "social"],
            "напиши прогрів": ["launch", "customer-research", "content-strategy", "marketing-psychology", "social", "copywriting"],
            "прогрів до курсу в сторіз": ["launch", "customer-research", "content-strategy", "marketing-psychology", "social", "copywriting"],
        }
        for status in (None, {"status": "completed"}):
            for prompt, skills in cases.items():
                with self.subTest(prompt=prompt, status=status):
                    ctx = self.marketing(prompt, status)
                    self.assertIsNotNone(ctx)
                    self.assertIn("[AI LAB — MARKETING SKILLS]", ctx)
                    self.assertIn("Skills: " + ", ".join(skills) + ".", ctx)
                    for name in skills:
                        self.assertIn(f".claude/skills/{name}/SKILL.md", ctx)
                    self.assertIn("«Підключаю:", ctx)

    def test_marketing_skills_exist(self):
        root = HOOK.parent.parent.parent
        import importlib.util
        spec = importlib.util.spec_from_file_location("hook", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for name in [n for n, _, _ in mod.MARKETING_TRIGGERS] + ["competitor-profiling"]:
            with self.subTest(skill=name):
                self.assertTrue((root / ".claude" / "skills" / name / "SKILL.md").is_file())

    def test_instagram_competitors_and_plain_requests_stay_silent(self):
        for prompt in ["проаналізуй конкурентів @abc в інстаграм", "змонтуй відео", "онови скіл carousel-studio",
                       "чому тест каруселі падає", "меню", "постійно забуваю", "змонтуй рілс", "текст субтитрів"]:
            with self.subTest(prompt=prompt):
                self.assertIsNone(self.marketing(prompt, {"status": "completed"}))

    def test_any_content_writing_pulls_social_and_copywriting(self):
        cases = {
            "напиши пост про вигорання": None,
            "зроби сторіз на завтра": "ig-story",
            "напиши сценарій рілс про помилки": "ig-reel",
            "допис у телеграм про канікули": "telegram-studio",
            "зроби карусель про помилки": "carousel-studio",
            "тред про мотивацію": "threads-studio",
            "напиши підпис до фото": "ig-caption",
            "напиши текст": None,
            "пости на тиждень": None,
            "анонс вебінару": None,
            "сторі про ранок": "ig-story",
            "сторіс про ранок": "ig-story",
            "ріл про помилки": "ig-reel",
            "тексти для бота": "ig-dm",
            "повідомлення для чат-бота": "ig-dm",
            "тг допис про канікули": "telegram-studio",
            "слайди про граматику": "carousel-studio",
        }
        for prompt, fmt in cases.items():
            with self.subTest(prompt=prompt):
                ctx = self.marketing(prompt, {"status": "completed"})
                self.assertIsNotNone(ctx)
                self.assertIn("Skills: customer-research, content-strategy, marketing-psychology, social, copywriting.", ctx)
                if fmt:
                    self.assertIn(f"Format studio named in the request: {fmt}", ctx)
                else:
                    self.assertNotIn("Format studio", ctx)

    def test_content_plan_route_adds_strategy_skills(self):
        ctx = self.marketing("контент-план", {"status": "completed"})
        self.assertIn("CONTENT-PLAN-ARTIFACT_UA.md", ctx)
        self.assertIn("Skills: customer-research, content-strategy, marketing-psychology, social.", ctx)

    def test_plain_and_deep_writing_get_the_same_full_set(self):
        for prompt in ["напиши глибокий пост про вигорання", "розкрий тему помилок у сторіс",
                       "історія учня для рілс", "експертний допис у телеграм"]:
            with self.subTest(prompt=prompt):
                ctx = self.marketing(prompt, {"status": "completed"})
                self.assertIn("Skills: customer-research, content-strategy, marketing-psychology, social, copywriting.", ctx)
        self.assertIn("Skills: customer-research, content-strategy, marketing-psychology, social, copywriting.", self.marketing("напиши пост", {"status": "completed"}))

    def test_writing_requests_get_context_and_final_pass(self):
        for prompt in ["напиши пост", "контент-план", "зроби сторіз на завтра"]:
            with self.subTest(prompt=prompt):
                ctx = self.marketing(prompt, {"status": "completed"})
                self.assertIn("MANDATORY-CONTEXT-RETRIEVAL_UA.md", ctx)
                self.assertIn("topic_check.py", ctx)
                self.assertIn(".claude/skills/ig-human/SKILL.md", ctx)
                self.assertIn(".claude/skills/copy-editing/SKILL.md", ctx)
        research = self.marketing("які заперечення в аудиторії", {"status": "completed"})
        self.assertNotIn("ig-human", research)

    def test_video_links_route_to_video_link_analysis(self):
        for prompt in ["https://www.instagram.com/reel/ABC123/", "глянь https://youtu.be/xyz",
                       "розбери це відео", "про що цей рілс?", "https://vm.tiktok.com/ZM123/"]:
            with self.subTest(prompt=prompt):
                result = run_hook(prompt, self.project)
                self.assertEqual(result.returncode, 0, result.stderr)
                ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("[AI LAB — ПЕРЕГЛЯД ВІДЕО]", ctx)
                self.assertIn("video-link-analysis/SKILL.md", ctx)

    def test_video_editing_and_profiles_are_not_video_link_analysis(self):
        for prompt in ["додай кліп за посиланням у моє відео https://youtu.be/x", "змонтуй моє відео",
                       "встав кліп з TikTok на 3 секунді https://www.tiktok.com/@a/video/1",
                       "https://www.instagram.com/someexpert/"]:
            with self.subTest(prompt=prompt):
                self.assertNotIn("ПЕРЕГЛЯД ВІДЕО", run_hook(prompt, self.project).stdout)


    def test_whats_working_in_niche_routes_to_ig_viral(self):
        for prompt in ["що зараз заходить у моїй ніші?", "покажи вірусні рілси про англійську",
                       "які рілси залітають у викладачів", "збери приклади сильних рілсів у ніші",
                       "які тренди в рілсах зараз", "зроби свайп-файл"]:
            with self.subTest(prompt=prompt):
                result = run_hook(prompt, self.project)
                self.assertEqual(result.returncode, 0, result.stderr)
                ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("[AI LAB — ЩО ЗАХОДИТЬ У НІШІ]", ctx)
                self.assertIn("ig-viral/SKILL.md", ctx)

    def test_ig_viral_route_does_not_catch_other_requests(self):
        for prompt in ["що працює в цій сесії?", "напиши рілс про часи", "як працює ця функція",
                       "глянь рілс https://www.instagram.com/reel/abc/", "додай маршрут для скіла ig-viral"]:
            with self.subTest(prompt=prompt):
                self.assertNotIn("ЩО ЗАХОДИТЬ У НІШІ", run_hook(prompt, self.project).stdout)

    def test_design_system_save_requests_get_save_route(self):
        for prompt in ["додай дизайн систему", "Збережи мою дизайн-систему", "онови мою дизайн-систему",
                       "ось мій брендбук", "запам'ятай мої фірмові кольори", "чому не видно моєї дизайн-системи",
                       "add my design system"]:
            with self.subTest(prompt=prompt):
                result = run_hook(prompt, self.project)
                self.assertEqual(result.returncode, 0, result.stderr)
                ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("ЗБЕРЕЖЕННЯ ДИЗАЙН-СИСТЕМИ", ctx)
                self.assertIn("DESIGN-SYSTEM-SAVE_UA.md", ctx)
                self.assertIn("memory.py sync", ctx)
                self.assertNotIn("ONBOARDING", ctx)

    def test_design_system_use_or_repo_talk_is_not_a_save(self):
        for prompt in ["зроби карусель у моїй дизайн-системі", "напиши пост про дизайн",
                       "онови шаблон AI LAB, щоб дизайн-система зберігалась у учениці",
                       "додай у hook маршрут для дизайн-системи", "привіт"]:
            with self.subTest(prompt=prompt):
                self.assertNotIn("ЗБЕРЕЖЕННЯ ДИЗАЙН-СИСТЕМИ", run_hook(prompt, self.project).stdout)

    def test_open_network_code_word_routes_to_environment(self):
        for prompt in ["відкрий інтернет AI LAB", "Відкрий інтернет для AI LAB!", "відкрийте інтернет в ai-lab"]:
            with self.subTest(prompt=prompt):
                result = run_hook(prompt, self.project)
                self.assertEqual(result.returncode, 0, result.stderr)
                ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("ВІДКРИТИ ІНТЕРНЕТ", ctx)
                self.assertIn("CLOUD-ENVIRONMENT_UA.md", ctx)
                self.assertIn("unrestricted", ctx)
        for prompt in ["відкрий сайт AI LAB", "привіт", "що працює в цій сесії?"]:
            with self.subTest(prompt=prompt):
                self.assertNotIn("ВІДКРИТИ ІНТЕРНЕТ", run_hook(prompt, self.project).stdout)
        doc = (HOOK.parent.parent.parent / "00-START-HERE" / "CLOUD-ENVIRONMENT_UA.md").read_text(encoding="utf-8")
        self.assertIn("Кодове слово «відкрий інтернет AI LAB»", doc)

    def test_design_system_save_doc_exists(self):
        root = HOOK.parent.parent.parent
        doc = root / "03-CAROUSEL-STUDIO" / "DESIGN-SYSTEM-SAVE_UA.md"
        self.assertTrue(doc.is_file())
        text = doc.read_text(encoding="utf-8")
        for needle in ["memory.py status", "memory.py sync", ".user-profile/design-system.md",
                       ".user-profile/design-tokens.json", "Design System"]:
            self.assertIn(needle, text)

if __name__ == "__main__":
    unittest.main()


class EnvironmentOfferTest(unittest.TestCase):
    """First editing request in a cloud chat → offer the "AI LAB" environment once."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_cloud(self, prompt, cloud="true"):
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.project), "CLAUDE_CODE_REMOTE": cloud}
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"prompt": prompt, "cwd": str(self.project)}),
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_first_editing_request_offers_environment(self):
        self.assertIn("СЕРЕДОВИЩЕ ДЛЯ МОНТАЖУ", self.run_cloud("змонтуй мені рілс"))

    def test_not_offered_twice(self):
        (self.project / ".user-profile").mkdir()
        (self.project / ".user-profile" / "cloud-environment.json").write_text('{"offered": true}', encoding="utf-8")
        self.assertNotIn("СЕРЕДОВИЩЕ ДЛЯ МОНТАЖУ", self.run_cloud("змонтуй мені рілс"))

    def test_not_outside_cloud_or_editing(self):
        self.assertNotIn("СЕРЕДОВИЩЕ ДЛЯ МОНТАЖУ", self.run_cloud("змонтуй мені рілс", cloud="false"))
        self.assertNotIn("СЕРЕДОВИЩЕ ДЛЯ МОНТАЖУ", self.run_cloud("напиши пост про часи"))
