# Нотатки про backend: відстеження папки, бібліотека стилів, proof of concept

> Довідник Skill `/video-studio`. Непорушні правила (погодження субтитрів, Hard Render Lock, доставка в той самий чат, права на чужі кліпи) — у `../SKILL.md`; якщо тут щось розходиться з ним, діє `SKILL.md`.

### Автоматичне відстеження папки (ще не реалізовано)

Цільовий сценарій: користувач явно підключає вихідну папку. Watcher/webhook або надійний polling виявляє новий відеофайл, перевіряє тип, розмір, доступ та унікальність і створює pending job. Після цього система має запитати в чаті: «Знайшла нове відео. Почати монтаж?» Монтаж починається тільки після явного підтвердження.

Drive event сам по собі не означає, що Claude host може надіслати proactive push у вже відкритий чат. Це потрібно довести proof of concept у конкретному host/connector. Якщо не підтримується, чітко повідом про blocker; не симулюй повідомлення і не замінюй чат іншим каналом без дозволу.

## Style/effects library

Зберігай окремі затверджені пресети: base editing style, captions, highlight effects, transitions, camera movement, sound design, pacing та format-specific variants. Перед глобальною зміною покажи diff і отримай підтвердження. One-off override не змінює глобальний preset.

Канонічний build prompt: `04-REEL-AI-STUDIO/01_Master_Prompt/REEL_AI_STUDIO_Claude_GitHub_Chat_Build_Prompt_v12.md`. v11 і v10 перенесено в `04-REEL-AI-STUDIO/01_Master_Prompt/_archive/` лише для звірки; не використовуй їх як активні інструкції. Використовуй v12 разом із цим Skill.

Використовуй ANIMATION-LOGIC-PROMPT.pdf та motion-effects-pack.tsx як джерела логіки/прикладів. Перевіряй сумісність коду; не вважай TSX готовим production-модулем без інтеграції та тестів.

## Proof of concept before build

Перед повною реалізацією перевір: custom MCP/tools, доступ до приватного Drive без посилання (поки не підтримується; працює лише «Усі, хто має посилання» через `fetch-drive`), async processing, proactive request у чинний чат, повернення MP4 як attachment, редагування другої версії та cleanup. Зафіксуй реальні host limitations, size/duration limits, latency й costs. Не будуй окремий UI як обхідний шлях без згоди користувача.
