# Teacher App Builder

**Claude Code Skill:** `/app-builder`

Повний процес створення навчального застосунку, кабінету учня, клубу, LMS або Telegram Mini App.

## Послідовність
Інтерв'ю про викладача, аудиторію та навчальну модель → ролі, journeys, функції, тарифи й бізнес-правила → архітектура та дизайн → редагований UI-прототип із тестовими даними → погодження → production-код і перевірки → Supabase / Netlify / Telegram-файли за потреби → інструкція українською.

## Стартовий прототип і перевірка
- `starter/` — клікабельний кабінет учня з тестовими даними, ролями учень/викладач, станами й підтримкою теми Telegram Mini App. З нього починається `02-prototype/`, якщо стеку ще немає.
- `node scripts/prototype_check.mjs <папка> --type app` — автоматична перевірка всіх екранів на телефоні й desktop: контраст, підписи полів, горизонтальний скрол, помилки JavaScript, розмір кнопок, робота з клавіатури, секрети в коді, а з `--tokens` — шрифти й кольори дизайн-системи. FAIL виправляються до показу людині.
- `production-starter/` — каркас робочої версії після погодження прототипу: React + TypeScript + Vite, Supabase (таблиці, вхід через email, правила доступу RLS з автоматичними перевірками), Netlify, демо-режим без бази. Див. `production-starter/README_UA.md`.

## Плагіни
`/app-builder` сам бере потрібне з двох плагінів, підключених у `.claude/settings.json`: `frontend-design` (Anthropic) — характер дизайну, `supabase` ([supabase/agent-skills](https://github.com/supabase/agent-skills), MIT) — безпечні вхід, база й права доступу. Зміни в справжній базі — лише після твого «так». Якщо в новому чаті плагінів немає, введи в Claude Code по черзі:

```
/plugin marketplace add anthropics/claude-plugins-official
/plugin install frontend-design@claude-plugins-official
/plugin marketplace add supabase/agent-skills
/plugin install supabase@supabase-agent-skills
```

## Структура результату
Новий продукт створюється в `PROJECTS/<slug>/app/`:
- `01-discovery/` — продуктова документація;
- `02-prototype/` — перша інтерактивна версія;
- `03-app/` — погоджений застосунок;
- `supabase/` — migrations, RLS policies, functions, seed;
- `telegram/` — бот / Mini App за потреби;
- `docs/` — інструкції українською;
- `netlify.toml`, functions та `.env.example`.

Спочатку зрозумій, для кого продукт, яку проблему вирішує, як працює навчання і що критично для MVP. Реальні credentials додає власник у секретах середовища; не коміть їх. Не заявляй про deploy, якщо він не виконаний і не перевірений.


## Журнал рішень проєкту

Кожен app project має вести PROJECT_DECISION_LOG.md у 01-discovery/, за шаблоном PROJECTS/_TEMPLATES/PROJECT-DECISION-LOG.template.md. Читай його перед відновленням роботи; зберігай approved, rejected і deferred рішення без втрати історії. Не змінюй погоджений MVP або архітектуру без нового погодження.
