# Instagram AI Manager

Ця папка містить документи налаштування Instagram AI Manager.

## Рекомендований порядок

Відкрий промпти ([guides/PROMPTS_UA.md](guides/PROMPTS_UA.md)) і виконуй етапи в послідовності з дорожньої карти ([guides/ROADMAP_UA.md](guides/ROADMAP_UA.md)). Як інструкцію з налаштування використовуй [guides/HOW-TO_UA.md](guides/HOW-TO_UA.md).

Claude має:
- спершу зібрати відсутню інформацію про бренд та аудиторію;
- відокремити підтверджені факти від припущень;
- підготувати Brand DNA та Knowledge Base;
- допомогти з дослідженням конкурентів і контент-планом;
- узгодити ключові рішення перед тим, як вважати їх затвердженими.

Три документи пакета лежать у `guides/` у форматі Markdown (раніше були файлами Word `documents/*.docx`; текст перенесено без змін, промпти оформлено окремими блоками для копіювання):
- `guides/PROMPTS_UA.md` — 15 промптів;
- `guides/ROADMAP_UA.md` — дорожня карта етапів;
- `guides/HOW-TO_UA.md` — покрокова інструкція.

Ці матеріали описують окремий сценарій у Claude Chat і Claude Project. Якщо вони розходяться з правилами AI LAB (`CLAUDE.md`, `.claude/skills/`), діють правила AI LAB.

Не додавай реальні паролі, токени, особисті дані студентів або конфіденційні дані клієнтів.


## Єдиний процес Week 01 — Instagram Research

Перед створенням стратегії виконай аудит власного профілю, дослідження 5–10 наданих кандидатів і порівняння позиціонування, оферів, контенту, хуків, візуальної подачі та CTA. Рекомендуй рівно п'ять активних акаунтів і активуй їх лише після явного погодження. Методика:  docs/WEEK-01-INSTAGRAM-RESEARCH.md. Онбординг і Tone of Voice evidence: .claude/skills/onboarding/SKILL.md та .claude/skills/onboarding/references/TONE-OF-VOICE-EVIDENCE-SYSTEM.md. Персональні дослідницькі дані зберігай лише в .user-profile/instagram-research/.
