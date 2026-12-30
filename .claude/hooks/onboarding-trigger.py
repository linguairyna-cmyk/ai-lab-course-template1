#!/usr/bin/env python3
"""Inject context for a standalone greeting or a bare content-plan request.

- No completed profile → first-run onboarding instructions.
- Completed profile with open items in .user-profile/session-log.md → offer to continue them («що далі»).
- A bare «контент» / «контент-план» request → the interactive content-plan route
  (07-INSTAGRAM-CONTENT-STUDIO/CONTENT-PLAN-ARTIFACT_UA.md), first question about platforms, second about topics.
- A marketing or sales request (offer, launch, sales copy, objections, competitors' sites…) → the matching
  Marketing Skills from 07-INSTAGRAM-CONTENT-STUDIO/MARKETING-SKILLS-INTEGRATION.md, named to the user in one line.
- «Додай / збережи / онови мою дизайн-систему» → save it to .user-profile/ and memory
  (03-CAROUSEL-STUDIO/DESIGN-SYSTEM-SAVE_UA.md), then offer the «Design System» artifact in Claude.

Read-only: checks only the submitted prompt and local profile files.
No network calls, telemetry, writes, or external account access.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from pathlib import Path

GREETINGS = {
    "привіт", "привет", "вітаю", "hello", "hi", "hey",
    "доброго ранку", "добрий ранок", "добрий день", "доброго дня",
    "добрий вечір", "good morning", "good afternoon", "good evening",
}

CONTEXT = (
    "[AI LAB — FIRST-RUN ONBOARDING]\n"
    "The user sent a standalone greeting. This installation has no completed onboarding status.\n"
    "Invoke the project-local /onboarding Skill now and follow its complete welcome message exactly. "
    "Do not replace the welcome with a short generic greeting. Do not ask the user to type /onboarding.\n"
    "Begin in Ukrainian unless the user has clearly chosen another language. After the full welcome, "
    "ask only the first onboarding question, in the wording provided by the Skill.\n"
    "Read .user-profile/onboarding-status.json if it exists and resume from its saved step. "
    "Never inspect, mention, or ask about 02-INSTAGRAM-AGENT/voice.md or its author; if a stale local copy exists, ignore it. "
    "Use only .user-profile/ for this person’s profile. "
    "Do not overwrite existing profile files. Do not mark onboarding complete until the user "
    "explicitly approves the generated profile.\n"
)


RESUME_CONTEXT = (
    "[AI LAB — WHAT'S NEXT]\n"
    "The user sent a standalone greeting. The profile is complete and the session log has unfinished work:\n"
    "{items}\n"
    "Greet the user briefly in Ukrainian (one line), then offer to continue the first item and ask "
    "«З чого продовжимо?». Show other items only if asked. Do not restart onboarding. "
    "Before continuing, open the files the item mentions and check they are current. "
    "Use the project-local /status Skill for details (python3 scripts/status.py).\n"
)
CONTENT_PLAN_CONTEXT = (
    "[AI LAB — INTERACTIVE CONTENT PLAN]\n"
    "The user asked for content / a content plan without naming one specific piece. "
    "Use the project-local /instagram-content Skill and follow "
    "07-INSTAGRAM-CONTENT-STUDIO/CONTENT-PLAN-ARTIFACT_UA.md from step 0, in this order:\n"
    "1. Without asking, open every file about this person (.user-profile/, the voice passport voice.md with its corrections, corrections-log, approved examples, "
    "topics-log, session-log, PERSONAL-PROFILES/, approved PROJECTS/) and give a short factual report (3-5 lines).\n"
    "2. In the same message ask exactly ONE question: which platforms the content is for (Instagram, Telegram, "
    "Threads). Do not answer it for the user and do not ask any other question with it.\n"
    "3. If two or more platforms: the second question is the topic approach: one topic rewritten for every "
    "platform, separate topics per platform, or mixed (the three options from the document). Do not pick a default.\n"
    "Only after that: the rest of the interview one question at a time, the topic repetition check, a short brief "
    "and its approval. The texts go into a private artifact page built from "
    "07-INSTAGRAM-CONTENT-STUDIO/content-plan-template/ in the person's own design system "
    "(checked before showing), not into the chat. Never publish or schedule anything. Answer in Ukrainian.\n"
)
CONTENT_PLAN_RE = re.compile(
    r"^(?:(?:давай|зроби|зробимо|хочу|потрібен|потрібно|треба|склади|створи|напиши|мені|будь ласка|ну)\s+)*"
    r"(?:(?:інтерактивний|новий|наступний|мій)\s+)?"
    r"(?:контент(?:\s+план)?|план\s+контенту)"
    r"(?:\s+(?:в|у)\s+артефакті)?"
    r"(?:\s+на\s+(?:тиждень|місяць|два\s+тижні|2\s+тижні|наступний\s+тиждень))?"
    r"(?:\s+(?:з\s+текстами|будь\s+ласка))?$"
)
# A content plan named in a short request («контент-план для Instagram і Telegram»,
# «склади мені контент план про англійську», «контент-план з текстами для різних платформ»).
# Only short requests count, and not talk about the repository itself («звузь хук контент-плану»,
# «онови AI LAB … контент-планом»): there it is a mention, not a request for a plan.
CONTENT_PLAN_ANYWHERE_RE = re.compile(
    r"(?:\bконтент\s+план\w*|\bплан\w*\s+контенту|\bконтент\s+(?:в|у)\s+артефакті)"
)
CONTENT_PLAN_MAX_WORDS = 14
CONTENT_PLAN_META_RE = re.compile(
    r"\b(?:хук\w*|репозитор\w*|pull\s+request\w*|pr|правил\w*|інструкц\w*|skill\w*|скрипт\w*|"
    r"файл\w*|шаблон\w*|онов\w*|оновлен\w*|артефакт\w*\s+з\s+назв\w*|claude\.md|github|гілк\w*|комміт\w*|коміт\w*)\b"
)


def content_plan_request(text: str) -> bool:
    if CONTENT_PLAN_RE.match(text):
        return True
    if not CONTENT_PLAN_ANYWHERE_RE.search(text):
        return False
    return len(text.split()) <= CONTENT_PLAN_MAX_WORDS and not CONTENT_PLAN_META_RE.search(text)


# Marketing Skills picked by plain words (stems, matched after normalize_greeting).
# Mirrors the routing table in 07-INSTAGRAM-CONTENT-STUDIO/MARKETING-SKILLS-INTEGRATION.md.
MARKETING_TRIGGERS: list[tuple[str, str, tuple[str, ...]]] = [
    ("offers", "офер", ("офер", "оффер", "бонус", "гаранті", "тариф", "не купують", "не продається",
                        "ціна курсу", "ціну курсу", "вартість курсу", "пакети курсу", "дожим", "продажі", "продажу",
                        "продажів")),
    ("launch", "запуск", ("запуск", "набір на", "набір у", "набору на", "старт продаж", "відкриття продаж",
                          "лист очікування", "предзапуск", "передзапуск", "прогрів", "прогріва", "прогріт")),
    ("copywriting", "тексти", ("продаючий", "продаюча", "продаючі", "продажний", "продажна", "продажні",
                                         "опис курсу", "текст для лендінгу", "текст лендінгу", "текст сторінки",
                                         "продажі", "продажу", "продажів")),
    ("customer-research", "дослідження аудиторії", ("болі аудиторії", "біль аудиторії", "болі учнів", "заперечен",
                                                     "дослідження аудиторії", "відгуки учнів", "портрет аудиторії",
                                                     "портрет клієнта", "що хоче аудиторія", "чого хоче аудиторія")),
    ("marketing-psychology", "психологія покупки", ("тригер", "дефіцит", "терміновіст", "соціальний доказ",
                                                    "психологія продаж", "психологія покупки")),
    ("copy-editing", "редагування тексту", ("відредагуй", "вичитай", "покращ текст", "покращи текст",
                                            "скороти текст", "підредагуй")),
]
SITE_COMPETITOR_RE = re.compile(r"конкурент")
INSTAGRAM_HINT_RE = re.compile(r"instagram|інстаграм|інста|reels|рілс|@\w|instagr\.am")
# Any request to write content pulls in social + copywriting, plus the format studio when one is named.
# Stems match at the start of a word with any ending: «пост», «поста», «пости» — but not «постійно».
def _words(*stems: str) -> re.Pattern:
    return re.compile(r"(?<!\w)(?:" + "|".join(stems) + r")")


CONTENT_FORMATS: list[tuple[str, re.Pattern]] = [
    ("carousel-studio", _words(r"карусел\w*", r"слайд\w*", r"carousel\w*")),
    ("ig-story", _words(r"сторі\w*", r"сторис\w*", r"сторіс\w*", r"stor(?:y|ies)\b")),
    ("ig-reel", _words(r"рілс\w*", r"рілз\w*", r"рил(?:с|з)\w*", r"ріл\b", r"reels?\b", r"сценар\w*",
                       r"шортс\w*", r"shorts?\b", r"тікток\w*", r"tiktok\w*")),
    ("ig-caption", _words(r"підпис\w*", r"caption\w*", r"хештег\w*", r"hashtag\w*")),
    ("threads-studio", _words(r"тред\w*", r"threads?\b", r"ланцюж\w*")),
    ("telegram-studio", _words(r"телеграм\w*", r"telegram\w*", r"тг\b", r"тг-канал\w*", r"закріп\w*")),
    ("ig-dm", _words(r"бот\w*", r"чат-бот\w*", r"чатбот\w*", r"автоворон\w*", r"автовідпов\w*", r"manychat\w*",
                     r"директ\w*", r"dm\b", r"особист\w* повідомл\w*")),
]
CONTENT_RE = _words(
    r"пост(?:и|а|у|ом|і|ів|ам|ами|ах)?\b", r"допис\w*", r"текст\w*", r"контент\w*", r"прогрів\w*",
    r"хук\w*", r"заголов\w*", r"розсил\w*", r"лист(?:и|а|ів|ом)?\b", r"біо\b", r"шапк\w*",
    r"публікац\w*", r"анонс\w*", r"оголошен\w*", r"слоган\w*", r"опис\w*",
    r"сторінк\w* в соц\w*", r"caption\w*", r"копірайт\w*", r"копі\b",
)
# Every writing request gets the full content set: audience evidence, angle, motivation, platform logic, draft.
# offers / launch / competitor-profiling join only by keywords (MARKETING_TRIGGERS).
CONTENT_SKILLS = [("customer-research", "болі й мова аудиторії"), ("content-strategy", "кут подачі"),
                  ("marketing-psychology", "психологія аудиторії"), ("social", "соцмережі"), ("copywriting", "тексти")]
NOT_CONTENT_RE = re.compile(r"монтаж|змонтуй|субтитр|skill|скіл|hook|репозитор|гілк|commit|коміт|"
                            r"pull request|скрипт|тест(?!о)|файл|instagram-content")

MARKETING_CONTEXT = (
    "[AI LAB — MARKETING SKILLS]\n"
    "The request matched these project-local Marketing Skills: {skills}.{formats}\n"
    "Work through the /instagram-content coordinator (or the module already in use: /website-builder, "
    "/app-builder, /carousel-studio, /threads-studio, /telegram-studio). Before answering, open "
    "{paths} and follow them, together with 07-INSTAGRAM-CONTENT-STUDIO/MARKETING-SKILLS-INTEGRATION.md. "
    "This is a hint from keywords: drop a skill the request clearly does not need, add one the routing table "
    "calls for, and ignore this block if the request is not marketing work (e.g. editing the repository).\n"
    "Start the answer with one short line in Ukrainian naming what is connected, e.g. «Підключаю: {labels}». "
    "Brand, audience and product facts come only from .user-profile/ and approved PROJECTS/; never invent them.\n"
    "{writing}"
)
WRITING_STEPS = (
    "For this content: (1) before the brief, do 07-INSTAGRAM-CONTENT-STUDIO/MANDATORY-CONTEXT-RETRIEVAL_UA.md "
    "(profile, design system, approved previous work, corrections log, strategy) and the topic repetition check "
    "(07-INSTAGRAM-CONTENT-STUDIO/TOPIC-REPETITION-CHECK_UA.md, python3 scripts/topic_check.py) before choosing "
    "the angle; (2) follow 07-INSTAGRAM-CONTENT-STUDIO/LIVE-MATERIAL_UA.md on your own, without being asked: take "
    "matching stories (.user-profile/story-bank.md) and audience phrases (.user-profile/audience-phrases.md); if there is "
    "no live detail for the topic, ask its one question; offer the opening-line options for this format and wait for the "
    "choice before the full text (skip the steps its section 0 exempts); save new stories afterwards; "
    "(3) before showing any text, run a final pass: copy-editing (.claude/skills/copy-editing/SKILL.md) "
    "and ig-human (.claude/skills/ig-human/SKILL.md) to remove AI tells, keeping the approved voice. "
    "End the «Підключаю» line with «; перед показом: вичитка й перевірка на ознаки ШІ».\n"
)
# «Візьми в мене інтерв'ю для банку історій», «запиши цю історію» -> the story bank, not a new post.
STORY_BANK_RE = re.compile(
    r"(?<!\w)(?:банк\w*\s+істор\w+|інтерв\s?ю\s+(?:\w+\s+){0,3}істор\w+|"
    r"(?:запиши|збережи|запам\s?ятай)\s+(?:\w+\s+){0,2}істор(?:ію|ії))(?!\w)"
)
STORY_BANK_CONTEXT = (
    "[AI LAB — БАНК ІСТОРІЙ]\n"
    "The user wants to add to their story bank. Follow 07-INSTAGRAM-CONTENT-STUDIO/LIVE-MATERIAL_UA.md, section 7: "
    "if the story is already in the message, record it; otherwise interview in Ukrainian, ONE question at a time. "
    "Remove names and identifying details of students and clients, show what will be recorded, let the user correct it, "
    "then save to .user-profile/story-bank.md and run python3 scripts/memory.py sync. Never invent details.\n"
    "If the request is about writing a text or editing the repository instead, ignore this block.\n"
)
OPEN_STATUSES = {"відкрито", "в роботі", "очікує", "очікує погодження", "open", "in_progress", "waiting"}
MAX_ITEMS = 3


def open_session_items(root: Path) -> list[str]:
    """Short descriptions of open rows in the «Відкриті справи» table (paused items are skipped)."""
    log = root / ".user-profile" / "session-log.md"
    service = os.environ.get("AI_LAB_SERVICE", "").strip().casefold()  # set by scripts/project_mode.py --service
    try:
        text = log.read_text(encoding="utf-8")
    except OSError:
        return []
    items, in_table, header = [], False, []
    for line in text.splitlines():
        if line.startswith("## "):
            in_table = "відкриті справи" in line.casefold()
            header = []
            continue
        if not in_table or not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not header:
            header = [c.casefold() for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        row = dict(zip(header, cells))
        if service and row.get("послуга", "").strip().strip("`").casefold() != service:
            continue  # a service project shows only its own work
        if row.get("статус", "").casefold() in OPEN_STATUSES:
            step = row.get("наступний крок") or row.get("що зроблено") or ""
            if step:
                area = row.get("напрямок", "")
                items.append(f"- {area}: {step}"[:200] if area else f"- {step}"[:200])
    return items[:MAX_ITEMS]


# Video link (or a plain "watch / break down this video") -> video-link-analysis runs on its own.
VIDEO_URL_RE = re.compile(
    r"https?://(?:www\.|m\.|vm\.|vt\.)?(?:instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/|instagr\.am/(?:reels?|p)/|"
    r"youtube\.com/(?:watch|shorts/|live/)|youtu\.be/|tiktok\.com/|vimeo\.com/\d|"
    r"facebook\.com/(?:reel|watch)|fb\.watch/|(?:x|twitter)\.com/\w+/status/)",
    re.IGNORECASE,
)
VIDEO_LOOK_RE = re.compile(
    r"(?<!\w)(?:глянь|подивис\w*|переглянь|розбер\w*|проаналізу\w*|аналіз\w*|про що|перекаж\w*|що тут)"
    r"(?:\s+\w+){0,4}?\s+(?:відео\w*|рілс\w*|ролик\w*|reels?|тікток\w*|tiktok|шортс\w*|ютуб\w*|youtube)"
)
# Putting a clip into the person's own video is editing (/video-studio), not watching.
VIDEO_EDIT_RE = re.compile(r"змонту\w*|монтаж\w*|встав\w*|наріж\w*|склей\w*|додай\w*\s+(?:\w+\s+){0,3}(?:у|в)\s+(?:моє|мій|мої)")
VIDEO_LINK_CONTEXT = (
    "[AI LAB — ПЕРЕГЛЯД ВІДЕО]\n"
    "The message has a video link or asks to watch / break down a video. Open "
    ".claude/skills/video-link-analysis/SKILL.md and follow it now, without asking first: run "
    ".claude/skills/video-link-analysis/scripts/analyze_link.py on the link (or ask for the link if there is none), look at the contact sheets "
    "and hook frames before answering, then delete the temporary files. If the site blocks the download, use the "
    "skill's fallbacks (vidIQ after a price check, or a Drive file); never work around the block. If the person "
    "also wants content from it (e.g. «зроби такий самий рілс»), do the breakdown first, then the content route. "
    "An Instagram profile or username (no /reel/ or /p/) is competitor research, not this skill."
)


# "What is working in my niche right now" -> ig-viral (swipe file of outlier reels), not a writing request.
VIRAL_WORD_RE = _words(r"вірусн\w*", r"віральн\w*", r"свайп\s*файл\w*", r"swipe\s*file", r"viral\w*",
                       r"що\s+залітає", r"що\s+стріляє", r"які\s+рілс\w*\s+залітають")
VIRAL_ASK_RE = re.compile(
    r"(?<!\w)(?:що|які|яка|який)\s+(?:\w+\s+){0,2}?(?:заходит\w*|заходят\w*|залітає|залітают\w*|"
    r"набирає|набирают\w*|працює|працюют\w*|стріляє|стріляют\w*|в\s+тренді)"
    r"|тренд\w*\s+(?:\w+\s+){0,2}?(?:рілс\w*|reels?|ніш\w*)|(?:рілс\w*|reels?)\s+(?:\w+\s+){0,2}?тренд\w*"
    r"|(?:збер\w*|знайд\w*|підбер\w*)\s+(?:\w+\s+){0,2}?(?:сильн\w*|успішн\w*|найкращ\w*|топов\w*)\s+"
    r"(?:\w+\s+){0,1}?(?:рілс\w*|reels?|ролик\w*)"
)
VIRAL_TOPIC_RE = re.compile(r"ніш|рілс|reels?|ролик|інстаграм|instagram|інста|конкурент|зараз|тренд|сильн|успішн|топов")
VIRAL_NOT_RE = re.compile(r"skill|скіл|hook|репозитор|гілк|commit|коміт|скрипт|сесі|середовищ|маршрут")
VIRAL_CONTEXT = (
    "[AI LAB — ЩО ЗАХОДИТЬ У НІШІ]\n"
    "The person asks what reels are working right now in their niche (viral / outlier reels, trends, a swipe file). "
    "Open .claude/skills/ig-viral/SKILL.md and follow it through the /instagram-content coordinator; answer in "
    "Ukrainian. Niche, audience and own account size come only from .user-profile/; if the profile is missing, ask "
    "one question at a time. Step 1: agree on 6-12 accounts (direct, adjacent, a few bigger ones for format only) "
    "before looking. Read only public pages through a browser tool this chat actually has (Claude in Chrome on the "
    "person's computer); never log in, never ask for a password, no mass collection. In a cloud chat without a "
    "browser, ask the person to send links, screenshots or numbers instead. Never invent views, medians or links: "
    "mark estimates with ≈ and say what is missing. Rank by the outlier multiple (views / the account's own median), "
    "take the format and hook mechanics, never copy someone's text. Save the swipe file only in "
    ".user-profile/ and, if the person wants ideas from it, hand over to /instagram-content (topic repetition "
    "check first). A single video link is video-link-analysis; a competitor profile URL is competitor-research.\n"
)


def viral_request(prompt: str) -> bool:
    text = normalize_greeting(prompt)
    if VIRAL_NOT_RE.search(text):
        return False
    if VIRAL_WORD_RE.search(text):
        return True
    return bool(VIRAL_ASK_RE.search(text) and VIRAL_TOPIC_RE.search(text))


def video_link_request(prompt: str) -> bool:
    text = normalize_greeting(prompt)
    if VIDEO_EDIT_RE.search(text):
        return False
    return bool(VIDEO_URL_RE.search(prompt) or VIDEO_LOOK_RE.search(text))


# «Додай / збережи / онови мою дизайн-систему», «ось мій брендбук» -> save it to .user-profile/ for every module
# and every later chat (03-CAROUSEL-STUDIO/DESIGN-SYSTEM-SAVE_UA.md). Using it («карусель у моїй дизайн-системі»)
# is not a save request.
DESIGN_SYSTEM_RE = re.compile(
    r"дизайн\s*систем\w*|design\s*system\w*|брендбук\w*|бренд\s*бук\w*|фірмов\w*\s+(?:кольор\w*|шрифт\w*|стил\w*)"
)
DESIGN_SAVE_VERB_RE = re.compile(
    r"(?<!\w)(?:дода\w*|додав\w*|збереж\w*|зберег\w*|збері\w*|запам\s*ята\w*|онов\w*|оновит\w*|"
    r"підключ\w*|завантаж\w*|встанов\w*|внес\w*|занес\w*|запиш\w*|записат\w*|перенес\w*|"
    r"не\s+збер\w*|не\s+видно|зникл\w*|загуби\w*|пропал\w*|ось\s+(?:мій|моя|мої)|"
    r"save\w*|add\w*|update\w*)"
)
DESIGN_SAVE_NOT_RE = re.compile(r"репозитор|гілк|commit|коміт|pull request|скрипт|hook|skill|скіл|шаблон\s+ai\s+lab|учениц|учасник")
DESIGN_SYSTEM_CONTEXT = (
    "[AI LAB — ЗБЕРЕЖЕННЯ ДИЗАЙН-СИСТЕМИ]\n"
    "The person wants to add, save or update their own design system (or says it was lost). Open "
    "03-CAROUSEL-STUDIO/DESIGN-SYSTEM-SAVE_UA.md and follow it, one question at a time, in Ukrainian: "
    "(1) run python3 scripts/memory.py status first and, if the repository is public or memory fails, say so plainly "
    "with how to make it private; (2) gather only this person's sources, never invent values; (3) show a short "
    "summary and wait for an explicit «так»; (4) then write .user-profile/design-system.md (APPROVED) and "
    ".user-profile/design-tokens.json; (5) run python3 scripts/memory.py sync right away and report honestly whether "
    "it is saved for later chats; (6) ask separately whether to create or update their private «Design System» "
    "artifact in Claude with the same values. Never say «збережено» before the file exists and memory.py confirmed it.\n"
)


def design_system_save_request(prompt: str) -> bool:
    text = normalize_greeting(prompt)
    if DESIGN_SAVE_NOT_RE.search(text):
        return False
    return bool(DESIGN_SYSTEM_RE.search(text) and DESIGN_SAVE_VERB_RE.search(text))


MONTAGE_RE = re.compile(r"(?<!\w)(?:змонту\w*|монтаж\w*|edit(?:ing)? video)")
ENV_OFFER_CONTEXT = (
    "[AI LAB — СЕРЕДОВИЩЕ ДЛЯ МОНТАЖУ]\n"
    "This is the person's first video-editing request in a cloud chat, and the separate \"AI LAB\" environment has not "
    "been offered yet (.user-profile/cloud-environment.json is missing). Follow 00-START-HERE/CLOUD-ENVIRONMENT_UA.md, "
    "section «Для Claude», steps 1-3: check get_environment first; if no environment is saved for this repository, "
    "add at the END of your answer the ready offer text from step 3 (what it is, why, how, where to choose it, "
    "in a chat and in a project), then write {\"offered\": true} to .user-profile/cloud-environment.json. "
    "Do not create anything until the person answers «так» in the chat. Continue the editing work as usual."
)


def environment_offer(root: Path, prompt: str) -> str:
    """Offer the "AI LAB" environment once, on the first editing request in a cloud chat."""
    if os.environ.get("CLAUDE_CODE_REMOTE", "").lower() != "true":
        return ""
    if not MONTAGE_RE.search(normalize_greeting(prompt)):
        return ""
    if (root / ".user-profile" / "cloud-environment.json").exists():
        return ""
    return ENV_OFFER_CONTEXT


def content_request(text: str) -> bool:
    if NOT_CONTENT_RE.search(text):
        return False
    return bool(CONTENT_RE.search(text)) or any(rx.search(text) for _, rx in CONTENT_FORMATS)


def marketing_skills(prompt: str, content_plan: bool = False) -> list[tuple[str, str]]:
    """(skill, Ukrainian label) pairs for the request, keyword skills first, then the content base set."""
    text = normalize_greeting(prompt)
    found = [(name, label) for name, label, stems in MARKETING_TRIGGERS if any(st in text for st in stems)]
    if SITE_COMPETITOR_RE.search(text) and not INSTAGRAM_HINT_RE.search(text):
        found.append(("competitor-profiling", "аналіз конкурентів за сайтами"))
    base = []
    if content_plan:
        base = [pair for pair in CONTENT_SKILLS if pair[0] != "copywriting"]
    elif content_request(text):
        base = CONTENT_SKILLS
        if any(n == "copy-editing" for n, _ in found):
            base = [("social", "соцмережі")]  # editing an existing text: no new research or draft
    for pair in base:
        if pair[0] not in {n for n, _ in found}:
            found.append(pair)
    return found


def content_formats(prompt: str) -> list[str]:
    text = normalize_greeting(prompt)
    return [name for name, rx in CONTENT_FORMATS if rx.search(text)]


def marketing_context(prompt: str, content_plan: bool = False) -> str:
    found = marketing_skills(prompt, content_plan)
    if not found:
        return ""
    formats = [] if content_plan else content_formats(prompt)
    return MARKETING_CONTEXT.format(
        skills=", ".join(n for n, _ in found),
        formats=(" Format studio named in the request: " + ", ".join(formats) + " (open its SKILL.md too)."
                 if formats else ""),
        paths=", ".join(f".claude/skills/{n}/SKILL.md" for n, _ in found),
        labels=", ".join(f"{label} ({n})" for n, label in found),
        writing=WRITING_STEPS if content_plan or content_request(normalize_greeting(prompt)) else "",
    )

def normalize_greeting(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().strip()
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    return " ".join(value.split())


def resolve_project_root(payload: dict) -> Path:
    raw_root = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd")
    if not isinstance(raw_root, str) or not raw_root.strip():
        return Path.cwd().resolve()
    return Path(raw_root).expanduser().resolve()


def onboarding_completed(root: Path) -> bool:
    status_file = root / ".user-profile" / "onboarding-status.json"
    if not status_file.is_file():
        return False
    try:
        data = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and data.get("status") == "completed"


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0
    if not isinstance(payload, dict):
        return 0
    prompt = payload.get("prompt")
    if not isinstance(prompt, str):
        return 0
    try:
        env_offer = environment_offer(resolve_project_root(payload), prompt)
    except (OSError, RuntimeError):
        env_offer = ""

    def out(context: str) -> None:
        emit(context + ("\n" + env_offer if env_offer else ""))

    normalized = normalize_greeting(prompt)
    if design_system_save_request(prompt):
        out(DESIGN_SYSTEM_CONTEXT)
        return 0
    if content_plan_request(normalized):
        out(CONTENT_PLAN_CONTEXT + "\n" + marketing_context(prompt, content_plan=True))
        return 0
    if video_link_request(prompt):
        extra = marketing_context(prompt)
        out(VIDEO_LINK_CONTEXT + ("\n" + extra if extra else ""))
        return 0
    if STORY_BANK_RE.search(normalized):
        out(STORY_BANK_CONTEXT)
        return 0
    if viral_request(prompt):
        out(VIRAL_CONTEXT)
        return 0
    if normalize_greeting(prompt) not in GREETINGS:
        context = marketing_context(prompt)
        if context:
            out(context)
        elif env_offer:
            emit(env_offer)
        return 0
    try:
        root = resolve_project_root(payload)
    except (OSError, RuntimeError):
        return 0
    if onboarding_completed(root):
        items = open_session_items(root)
        if not items:
            return 0
        context = RESUME_CONTEXT.format(items="\n".join(items))
    else:
        context = CONTEXT
    out(context)
    return 0


def emit(context: str) -> None:
    output = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    }
    sys.stdout.write(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
