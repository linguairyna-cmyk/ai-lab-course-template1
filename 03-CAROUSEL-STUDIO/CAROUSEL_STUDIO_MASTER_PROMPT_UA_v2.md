# Carousel Studio — Master Prompt

Повний промпт Carousel Studio тепер живе **в одному місці**, щоб копії не розходились:

- `.claude/skills/carousel-studio/SKILL.md` — основний процес, правила й етапи погодження;
- `.claude/skills/carousel-studio/references/brain-dump-to-slides.md` — як перетворити сирий матеріал на слайди;
- `.claude/skills/carousel-studio/references/design-build-and-qa.md` — створення дизайну й контроль якості.

У Claude Code Skill `/carousel-studio` підхоплює ці файли автоматично.

## Якщо потрібен промпт поза Claude Code
Наприклад, для Claude Project: скопіюй вміст `SKILL.md` (без блоку `---` на початку) і двох файлів з `references/` в інструкції проєкту в такому порядку. Посилання на файли репозиторію (Design System, Carousel Kit, бібліотека макетів) там працювати не будуть — завантаж потрібні файли в проєкт окремо або опиши їх словами.

Попередня окрема копія промпту (v2) прибрана: вона дублювала Skill і вже відставала від нього, наприклад не містила бібліотеки макетів L01–L10.
