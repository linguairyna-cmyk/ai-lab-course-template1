# Website Builder

**Claude Code Skill:** `/website-builder`

Для сайту-візитки, сайту курсу, landing page, каталогу або багатосторінкового сайту.

## Послідовність
Інтерв'ю про мету, аудиторію, пропозицію й основну дію → sitemap, journeys, контентні блоки, інтеграції та SEO → дизайн-напрямок (кольори, типографіка, фото, компоненти, адаптивність) → редагований прототип → погодження → responsive production-сайт → перевірки → пакет Netlify та інструкція українською.

## Стартовий прототип і перевірка
- `starter/` — нейтральний лендінг курсу із заглушками, адаптивною версією, демо-формою, сторінками «дякуємо» й «політика конфіденційності».
- `starter-business-card/` — сайт-візитка: фото, послуги, «Про мене», контакти; без форми. З нього починається `02-prototype/`, якщо стеку ще немає.
- `node scripts/prototype_check.mjs <папка> --type site` — автоматична перевірка сторінок на телефоні й desktop: мова, title, description, H1, alt, контраст, підписи полів, посилання й якорі, горизонтальний скрол, помилки JavaScript, робота з клавіатури, секрети, а з `--tokens` — шрифти й кольори дизайн-системи. `--release` перед production робить заглушки й відсутні SEO-метадані FAIL.

## Анімації та деталі інтерфейсу
Плагін `emil` ([emilkowalski/skills](https://github.com/emilkowalski/skills), MIT) підключений у `.claude/settings.json`: анімації, поведінка кнопок і меню, зручність на телефоні, перевірка на довгих текстах. `/website-builder` бере з нього лише потрібне. Якщо в новому чаті плагіна немає, введи в Claude Code по черзі:

```
/plugin marketplace add emilkowalski/skills
/plugin install emil@emilkowalski
```

Плагін `frontend-design` (Anthropic) допомагає уникати шаблонного вигляду, коли обираємо дизайн-напрямок:

```
/plugin marketplace add anthropics/claude-plugins-official
/plugin install frontend-design@claude-plugins-official
```

## Швидкий режим
Для простого односторінкового лендінгу — один короткий бриф (`templates/QUICK_LANDING_BRIEF_TEMPLATE.md`) замість повного набору документів. Погодження й перевірка прототипу залишаються.

## Структура результату
Новий сайт створюється в `PROJECTS/<slug>/website/`:
- `01-discovery/` — brief, sitemap, journeys, design brief, SEO;
- `02-prototype/` — перший клікабельний прототип;
- `03-site/` — погоджена реалізація;
- `docs/` — контент, дизайн-система, інструкції;
- `netlify.toml`, functions та `.env.example` — за потреби.

Спочатку з'ясуй, що сайт має зробити для бізнесу. Не починай з кольорів без розуміння аудиторії, цілі та контенту.


## Журнал рішень проєкту

Кожен website project має вести PROJECT_DECISION_LOG.md у 01-discovery/, за шаблоном PROJECTS/_TEMPLATES/PROJECT-DECISION-LOG.template.md. Читай його перед відновленням роботи; зберігай approved, rejected і deferred рішення без втрати історії. Не змінюй погоджену структуру, дизайн або інтеграції без нового погодження.
