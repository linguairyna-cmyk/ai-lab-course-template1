"""Тест маршрутизації за тригерами з 09-SYSTEM-MENU/SKILLS-REGISTRY.json.

Перевіряє ДАНІ реєстру, а не поведінку Claude в чаті:
  1. типові фрази учасника (зі SMOKE-SCENARIOS_UA.md і CLAUDE.md) однозначно ведуть до потрібного Skill;
  2. той самий тригер не призначено двом різним Skills (якщо один не маршрутизується через інший).
Якщо змінюєш тригери в реєстрі — цей тест покаже, яку фразу це зламало.
Поведінку в чаті й далі треба перевіряти вручну за SMOKE-SCENARIOS_UA.md.
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = json.loads((ROOT / "09-SYSTEM-MENU" / "SKILLS-REGISTRY.json").read_text(encoding="utf-8"))
PREFIX = 5  # грубе врахування відмінків: «карусель» ≈ «карусельний», «пост» ≈ «постів»

# фраза → очікуваний Skill
CASES = {
    "меню": "menu",
    "що ти вмієш?": "menu",
    "з чого почати": "menu",
    "що далі": "status",
    "на чому ми зупинились": "status",
    "що працює в цій сесії?": "status",
    "перевір середовище": "status",
    "онови AI LAB": "ai-lab-update",
    "хочу пост в Instagram про те, як перестати відкладати важливі справи": "instagram-content",
    "склади контент-план на тиждень": "instagram-content",
    "контент": "instagram-content",
    "ідея для Reels про те, як почати новий проєкт": "instagram-content",
    "зроби карусель про 5 помилок у плануванні": "carousel-studio",
    "напиши тред про страх помилок": "threads-studio",
    "напиши допис у телеграм про домашні завдання": "telegram-studio",
    "зроби прогрів у Telegram до старту курсу": "telegram-studio",
    "потрібен Telegram-контент на тиждень": "instagram-content",
    "змонтуй моє відео": "video-studio",
    "хочу редагувати відео": "video-studio",
    "відредагувати моє відео": "video-studio",
    "встав мем у моє відео": "video-studio",
    "додай гіфку у відео на 5 секунді": "video-studio",
    "додай кліп за посиланням у моє відео": "video-studio",
    "встав кліп з TikTok на 3 секунді": "video-studio",
    "хочу застосунок для своїх учнів": "app-builder",
    "потрібен кабінет учня": "app-builder",
    "потрібен лендінг для інтенсиву": "website-builder",
    "зроби стрічку естетичною": "ig-grid-planner",
    "хочу налаштувати голос бренду": "onboarding",
    "глянь рілс": "video-link-analysis",
    "розбери відео за посиланням": "video-link-analysis",
    "про що це відео?": "video-link-analysis",
    "що зараз заходить у моїй ніші": "ig-viral",
    "покажи вірусні рілси в ніші": "ig-viral",
}

# фрази, які не мають збігатися з жодним тригером
UNRELATED = ["привіт, як справи", "розкажи анекдот", "постав будильник на сьому", "яка сьогодні погода"]


def tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^\w/]+", text.lower().replace("-", " ")) if t]


ENDINGS = {"", "и", "і", "а", "у", "ю", "ом", "ів", "ам", "ами", "ах", "ові", "s"}


def word_match(alt: str, p: str) -> bool:
    if len(alt) <= 4:   # короткі слова: лише сам корінь + типове закінчення («пост» ≠ «постав»)
        return p.startswith(alt) and p[len(alt):] in ENDINGS
    return p.startswith(alt[:PREFIX]) and len(p) >= PREFIX


def token_match(trigger_tok: str, phrase_toks: list[str]) -> bool:
    return any(alt and word_match(alt, p) for alt in trigger_tok.split("/") for p in phrase_toks)


def clean_trigger(trigger: str) -> str:
    return re.sub(r"\([^)]*\)", "", trigger).strip()   # «відео (готові файли)» → «відео»


def route(phrase: str) -> list[tuple[int, str]]:
    """Повертає [(кількість слів найдовшого збігу, skill)], найконкретніші першими."""
    pt = [t.replace("/", "") for t in tokens(phrase)]
    scores = {}
    for skill in REGISTRY["skills"]:
        if skill.get("status") != "active":
            continue
        for trig in skill.get("triggers", []):
            tt = [t for t in tokens(clean_trigger(trig)) if len(t) >= 2 and t not in {"на", "у", "в", "і", "та"}]
            if tt and len(tt) <= 4 and all(token_match(t, pt) for t in tt):
                scores[skill["name"]] = max(scores.get(skill["name"], 0), len(tt))
    return sorted(((s, n) for n, s in scores.items()), reverse=True)


class RoutingTest(unittest.TestCase):
    def test_typical_phrases_route_unambiguously(self):
        for phrase, expected in CASES.items():
            with self.subTest(phrase=phrase):
                ranked = route(phrase)
                self.assertTrue(ranked, f"жоден тригер не підходить до «{phrase}»")
                best = ranked[0][0]
                winners = [n for s, n in ranked if s == best]
                self.assertEqual(winners, [expected], f"«{phrase}» → {ranked}")

    def test_unrelated_phrases_match_nothing(self):
        for phrase in UNRELATED:
            with self.subTest(phrase=phrase):
                self.assertEqual(route(phrase), [])

    def test_no_trigger_shared_by_unrelated_skills(self):
        owners = {}
        via = {s["name"]: s.get("route_via") for s in REGISTRY["skills"]}
        for s in REGISTRY["skills"]:
            for trig in s.get("triggers", []):
                owners.setdefault(clean_trigger(trig).lower(), []).append(s["name"])
        for trig, names in owners.items():
            if len(names) < 2:
                continue
            with self.subTest(trigger=trig):
                related = all(via.get(n) in names or any(via.get(m) == n for m in names) for n in names)
                self.assertTrue(related, f"тригер «{trig}» є в кількох незв'язаних Skills: {names}")

    def test_active_core_skills_have_triggers(self):
        for s in REGISTRY["skills"]:
            if s["group"] == "core" and s.get("status") == "active":
                with self.subTest(skill=s["name"]):
                    self.assertTrue(s.get("triggers"), f"{s['name']}: немає тригерів у реєстрі")


if __name__ == "__main__":
    unittest.main()
