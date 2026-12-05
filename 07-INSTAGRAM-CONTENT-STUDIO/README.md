# Instagram Content Studio

**Claude Code Skill:** `/instagram-content`

Центральний маршрут для Instagram-контенту.

## Обов'язкове читання контексту

Перед створенням або редагуванням будь-якого матеріалу Claude має відкрити й перевірити три групи джерел: Design System, Previous Work (затверджені попередні матеріали та правки) і Content Strategy. Канонічні правила: [MANDATORY-CONTEXT-RETRIEVAL_UA.md](MANDATORY-CONTEXT-RETRIEVAL_UA.md). Сам факт наявності файлу не означає, що його прочитано.

Інтерактивний контент-план з готовими чернетками для кількох платформ, які людина править на сторінці, а AI LAB вчиться на правках: [CONTENT-PLAN-ARTIFACT_UA.md](CONTENT-PLAN-ARTIFACT_UA.md).

Теми не повторюються: AI LAB веде журнал тем і попереджає, коли нова тема така сама або схожа на ту, що вже була (одну тему можна розкрити ще раз лише під іншим кутом): [TOPIC-REPETITION-CHECK_UA.md](TOPIC-REPETITION-CHECK_UA.md).

## Стандартний процес
Інтерв'ю → контентний кут / основна теза → погодження напряму → створення → редактура → затвердження.

Формати: експертні й продажні пости, Reels scripts, Stories, каруселі, captions, прогріви, запуски й контент-плани.

Claude читає персональні профілі з `.user-profile/`, ставить лише відсутні запитання по одному, не вигадує кейси чи результати та зберігає вже затверджені формулювання.

Для спеціалізованого виробництва передає погоджений бриф у відповідний Skill: `/ig-reel`, `/ig-caption`, `/ig-story`, `/ig-plan`, `/ig-repurpose`, `/carousel-studio`, `/threads-studio` (Threads), `/telegram-studio` (Telegram-канал) тощо.


## Marketing Skills layer

The Content Studio is supported by nine selected Marketing Skills from [coreyhaines31/marketingskills](https://github.com/coreyhaines31/marketingskills). See [MARKETING-SKILLS-INTEGRATION.md](MARKETING-SKILLS-INTEGRATION.md) for source attribution, local adaptations, routing and the full workflow.

`/instagram-content` remains the single entry point. Claude selectively uses customer research, competitor profiling, offer design, marketing psychology, content strategy, launch strategy, social strategy, copywriting and copy editing based on the request. The user does not need to choose or call these specialist skills manually.

Existing `ig-*` and `carousel-studio` workflows remain responsible for format-specific production. Marketing Skills provide strategy and specialist methods; they do not replace the existing production skills.

The imported skills are adapted to expert-led education and personal-brand businesses: online teaching, courses, intensives and membership/community offers. The concrete niche, products and audience come only from each user's `.user-profile/`. SaaS/B2B-only assumptions are not applied by default. No automatic publishing, scheduling, DMs or external account actions are performed.

Instagram competitor profile/post/Reel links use the dedicated local `competitor-research` Skill and Claude in Chrome as the primary browser workflow. See [Claude in Chrome setup](../00-START-HERE/CLAUDE-IN-CHROME-SETUP_UA.md). HasData remains an optional Advanced Workflow; see [HasData Advanced setup](../00-START-HERE/INSTAGRAM-MCP-SETUP_UA.md).


## Marketing Intelligence framework layer

The Studio now has a local Marketing Intelligence reference library:
- Hook Intelligence — hook families, metadata and selection rubric.
- Content Funnel Engine — HOOK / TRUST / CONVERSION planning.
- Storytelling & Sales Sequences — personal/expertise/topic/product warm-up and sales arcs.
- Trigger Psychology — ethical trigger selection.
- Deep Content Generator — 14 angles for expanding a validated topic.

These references extend the existing nine Marketing Skills and format-specific production Skills. See MARKETING-SKILLS-INTEGRATION.md for routing and boundaries. They do not publish or schedule content.


## Threads

Для Threads додатково відкривай і перевіряй окрему папку матеріалів користувача (посилання зберігається лише локально в `.user-profile/sources.md`). Порядок перевірки джерел і правила створення/редагування описані в [THREADS-SOURCE-AND-WORKFLOW_UA.md](THREADS-SOURCE-AND-WORKFLOW_UA.md). Не вважай Drive-посилання прочитаним джерелом, доки файли фактично не відкриті.

## Сітка профілю

Планування сітки — `INSTAGRAM-VISUAL-GRID-PLANNER.md`. Прев'ю кількох постів разом (як у профілі, у розмірі телефона й з позначками) і автоматична перевірка — [grid-kit/README.md](grid-kit/README.md). Звіт містить і таблицю, у якому порядку публікувати пости.
