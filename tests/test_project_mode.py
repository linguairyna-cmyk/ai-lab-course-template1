"""Tests for scripts/project_mode.py (hooks as commands for Claude Code Projects). Offline, read-only."""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "project_mode.py"


def route(message: str) -> str:
    r = subprocess.run([sys.executable, str(SCRIPT), "route"], input=message, capture_output=True,
                       text=True, cwd=ROOT, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout


class RouteTests(unittest.TestCase):
    def test_greeting_gets_hook_context(self):
        out = route("привіт")
        self.assertIn("[AI LAB —", out)

    def test_content_plan_route(self):
        self.assertIn("INTERACTIVE CONTENT PLAN", route("контент-план"))

    def test_registry_skill_for_video_editing(self):
        out = route("змонтуй мені рілс, будь ласка")
        self.assertIn("SKILLS ЗА РЕЄСТРОМ", out)
        self.assertIn(".claude/skills/video-studio/SKILL.md", out)

    def test_instagram_internal_skills(self):
        cases = {"оціни тригерність хука": "ig-reel", "зроби аудит мого профілю": "ig-profile",
                 "відповідай на коментарі під рілсом": "ig-reply", "прибери ознаки ШІ з тексту": "ig-human",
                 "зроби з подкасту рілси": "ig-repurpose"}
        for phrase, skill in cases.items():
            with self.subTest(phrase=phrase):
                self.assertIn(f".claude/skills/{skill}/SKILL.md", route(phrase))

    def test_short_trigger_is_whole_word(self):
        self.assertNotIn("instagram-content", route("постійно забуваю"))

    def test_apostrophes_are_safe(self):
        out = route("запам'ятай: «мій стиль» — коротко")
        self.assertIn("onboarding", out)

    def test_no_route(self):
        self.assertIn("[AI LAB — МАРШРУТ]", route("яка погода"))

    def test_empty_message_fails(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "route"], input="", capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
