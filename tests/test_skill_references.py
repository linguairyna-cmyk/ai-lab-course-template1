"""Skills that keep details in references/: every referenced file exists and SKILL.md stays short.

Long SKILL.md files make it easier for a model to miss a rule in the middle, so the process and
hard rules live in SKILL.md and the details in references/ next to it.
"""
import re
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / ".claude" / "skills"
SPLIT_SKILLS = {"video-studio": 32_000, "video-studio-v2": 32_000, "carousel-studio": 36_000}   # bytes


class SkillReferenceTests(unittest.TestCase):
    def test_referenced_files_exist(self):
        for skill in sorted(SKILLS.glob("*/SKILL.md")):
            text = skill.read_text(encoding="utf-8")
            for ref in sorted(set(re.findall(r"(?<![\w./-])(?:[\w.\-]+/)*references/[\w.\-/]+\.md", text))):
                with self.subTest(skill=skill.parent.name, ref=ref):
                    self.assertTrue((skill.parent / ref).is_file() or (SKILLS.parent.parent / ref).is_file(),
                                    f"{skill.parent.name}/SKILL.md points to missing {ref}")

    def test_split_skills_stay_short_and_index_their_references(self):
        for name, limit in SPLIT_SKILLS.items():
            skill = SKILLS / name / "SKILL.md"
            with self.subTest(skill=name):
                self.assertLessEqual(len(skill.read_bytes()), limit, f"{name}/SKILL.md grew past {limit} bytes: "
                                     "move details to references/ and keep the process and hard rules")
                text = skill.read_text(encoding="utf-8")
                for ref in (SKILLS / name / "references").glob("*.md"):
                    self.assertIn(f"references/{ref.name}", text, f"{name}/SKILL.md does not index {ref.name}")


if __name__ == "__main__":
    unittest.main()
