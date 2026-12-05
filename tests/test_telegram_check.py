"""Тести технічної перевірки дописів Telegram Studio."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".claude" / "skills" / "telegram-studio" / "scripts" / "telegram_check.py"
spec = importlib.util.spec_from_file_location("telegram_check", SCRIPT)
tc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tc)

GOOD = """Учні кажуть «я все зрозуміла», а через тиждень не можуть повторити.

Це не лінь. Це означає, що знання ще не перевірені дією.

Що я роблю на уроці:
**1.** Прошу пояснити своїми словами.
**2.** Даю одне завдання без підказок.

А як ви перевіряєте, що учень справді зрозумів? Напишіть у коментарях."""


def codes(text, media=False):
    return {i["code"] for i in tc.check(text, media=media)}


class TelegramCheckTest(unittest.TestCase):
    def test_good_post_passes(self):
        self.assertEqual(tc.check(GOOD), [])

    def test_length_limits_for_text_and_caption(self):
        self.assertIn("too_long", codes("а" * 4097))
        self.assertNotIn("too_long", codes("а" * 4096))
        self.assertIn("too_long", codes("а" * 1025, media=True))
        self.assertNotIn("too_long", codes("а" * 1025))

    def test_markup_is_not_counted_and_emoji_count_as_utf16(self):
        self.assertNotIn("too_long", codes("**" + "а" * 4095 + "**"))
        self.assertEqual(tc.utf16_len("🔥"), 2)

    def test_first_line(self):
        self.assertIn("first_line_greeting", codes("Привіт, друзі! Сьогодні розповім про план.\n\nТекст."))
        self.assertIn("first_line_long", codes("а" * 120 + "\n\nТекст."))

    def test_unclosed_markup_placeholder_and_markdown(self):
        self.assertIn("unclosed_markup", codes("Це **важливо, але не закрито."))
        self.assertIn("placeholder", codes("Ось випадок: [ваш приклад з уроку]."))
        self.assertIn("markdown_table", codes("Порівняння\n\n| а | б |\n|---|---|\n| 1 | 2 |"))
        self.assertIn("markdown_heading", codes("# Заголовок\n\nТекст."))
        self.assertNotIn("markdown_heading", codes("Короткий допис.\n\n#рубрика"))

    def test_hashtags_links_and_paragraphs(self):
        self.assertIn("hashtags", codes("Допис.\n\n#а #б #в #г"))
        self.assertIn("links", codes("Допис https://a.ua https://b.ua https://c.ua https://d.ua"))
        self.assertNotIn("links", codes("Допис [тут](https://a.ua) [і тут](https://b.ua)"))
        self.assertIn("long_paragraph", codes("Перший рядок.\n\n" + "слово " * 120))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            good, bad = Path(d, "g.txt"), Path(d, "b.txt")
            good.write_text(GOOD, encoding="utf-8")
            bad.write_text("а" * 1100, encoding="utf-8")
            run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), *a], capture_output=True, text=True)
            self.assertEqual(run(str(good)).returncode, 0)
            self.assertEqual(run(str(bad), "--media").returncode, 1)
            self.assertEqual(run(str(Path(d, "none.txt"))).returncode, 2)


if __name__ == "__main__":
    unittest.main()
