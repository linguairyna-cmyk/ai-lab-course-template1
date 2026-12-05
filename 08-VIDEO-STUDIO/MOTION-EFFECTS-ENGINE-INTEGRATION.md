# Motion Effects Engine — Integration Specification

## Source and licence
Upstream: https://github.com/ravexcode/claude-reel-motion-effects-skill
License: MIT. Preserve the upstream LICENSE and copyright notice in copied/adapted code. Record upstream version, source commit, local patches and dependency licences in THIRD-PARTY-NOTICES. Do not vendor dependencies without licence review.

This is an implementation specification. It does not mean the engine or all effects are already installed or production-ready.

## The 17 scene templates

| ID | Name | Matte required | Typical use |
|---|---|---:|---|
| orbit | Orbit | Yes | 3D ring of screenshot cards around speaker |
| couch-wall | Couch Wall | Yes | Proof collage behind speaker |
| ui-world | UI World | No | App UI acts out a spoken workflow |
| frame-break | Frame Break | Yes | Speaker breaks out of a social post frame |
| digital-zoom | Digital Zoom | No | Word-triggered punch-ins and captions |
| phone-mockup | Phone Mockup | No | Floating 3D phone and app flow |
| checklist | Checklist | No | Step-by-step animated checklist |
| headline-wall | Headline Wall | Yes | Headlines and comments behind speaker |
| zoom-through-cut | Zoom-through Cut | No | Zoom blur through a genuine cut |
| chart-grow | Chart Grow | Yes | Animated line chart from verified metrics |
| pull-back-reveal | Pull-back Reveal | No | Shot pulls back into app/window |
| green-screen | Green Screen | Yes | Replace room with genuine product UI |
| paper-cut | Paper Cut | Yes | Scrapbook/person sticker and marker text |
| doodle-boil | Doodle Boil | Yes | Chalk outline and animated doodles |
| vertigo | Vertigo / Dolly Zoom | Yes | Stretch room around a fixed speaker |
| cover-story | Cover Story | Yes | Editorial magazine-cover intro |
| glass-type | Glass Type | Yes | Refractive 3D theme letters behind speaker |

## Chat commands

These are desired chat aliases; implement a dispatcher before claiming they execute. Motion Effects V1 has CLI wrappers for `check`, `list`, `preview`, `preview-all`, `compare`, `apply` (see below) but no chat dispatcher.

- `/motion-effects check`
- `/motion-effects list`
- `/motion-effects preview <video> --effect <id> --at "<word or phrase>" [--duration 3]`
- `/motion-effects preview-all <video>`
- `/motion-effects compare <video> --effects <id,id,...> --at "<phrase>"`
- `/motion-effects auto <video>`
- `/motion-effects apply <video> --effect <id> --at "<word or phrase>"`
- `/motion-effects revise <scene-id> <instruction>`
- `/motion-effects remove <scene-id>`
- `/motion-effects export-contact-sheet <job-id>`

## CLI wrappers — статус Motion Effects V1

> **Статус: частково реалізовано (V1, лише FFmpeg, без матів).** `VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py` існує й покритий тестами на синтетичному відео (`VIDEO-EDITING-TOOLKIT/tests/test_motion_effects.py`). Він рендерить **3 з 17** ефектів як спрощені FFmpeg-наближення. Це власна реалізація AI LAB, а не upstream-рушій: код upstream не скопійовано, headless Chrome і моделі матів не використовуються. На реальному відео людини й у реальному host V1 ще не перевірявся — статус ефектів не вище RENDERABLE (див. нижче), не PRODUCTION_READY.
>
> Це мінімальний FFmpeg V1. Окрема архітектура motion-ефектів (M1: власний каталог ефектів, схеми й валідатори) існує в незлитій гілці власника `feature/motion-effects-m1` і може замінити цей V1. Поки її не злито, джерелом правди для ID ефектів лишається таблиця вище.

**Що працює у V1** (статус `RENDERABLE` — рендер на синтетичному відео пройшов, ручний QA на реальних кадрах не проводився):

| ID | Що робить V1 | Параметри |
|---|---|---|
| `digital-zoom` | Punch-in із плавним входом 0.25 с (ease-out), утримання, вихід 0.2 с; необов'язковий однорядковий підпис зверху в безпечній зоні | `--zoom 1.03–1.35` (типово 1.15), `--duration 0.75–8`, `--text` ≤ 24 символи |
| `zoom-through-cut` | Прискорений zoom до ×1.4 у точку склейки й сповільнений вихід (±0.25 с) + Gaussian blur навколо склейки | Час склейки через `--start` або `--at`; склейку V1 не створює — її треба мати у відео |
| `checklist` | Напівпрозора панель, пункти з'являються по черзі (fade + зсув 0.25 с), через ~0.3 с з'являється золота галочка; чистий fade-out тексту | `--items "Пункт 1\|Пункт 2"` (1–5 пунктів, ≤ 24 символи), `--duration` |

Команди (запускати лише в cloud session, на приватному відео в ignored `VIDEO-EDITING-TOOLKIT/job/`):

- `python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py check` — FFmpeg/ffprobe, потрібні фільтри, шрифт; список доступних ефектів. Код 1, якщо чогось бракує.
- `python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py list [--json]` — усі 17 ID: matte так/ні, `implemented (V1, FFmpeg approximation)` або `not implemented`.
- `python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py preview --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --effect digital-zoom --at "<фраза>" --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --approval VIDEO-EDITING-TOOLKIT/job/subtitle-approval.json [--subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json] --duration 3` — короткий кліп: ефект + по 1 с звичайного відео до й після. Типово пише в `VIDEO-EDITING-TOOLKIT/job/motion-effects/preview-<id>.mp4`.
- `... compare --input ... --effects digital-zoom,zoom-through-cut,checklist --items "..." --at "<фраза>" ...` — прев'ю кількох ефектів на тому самому моменті, послідовно склеєні в один MP4 з підписами `1/3 digital-zoom` тощо.
- `... preview-all --input ... --at "<фраза>" ...` — те саме для всіх реалізованих ефектів (checklist — лише якщо передано `--items`). Не рендерить 14 нереалізованих.
- `... apply --input ... --effect <id> --at "<фраза>" ... --confirm-effect-approval` — повне відео з одним ефектом поверх оригіналу; типово `VIDEO-EDITING-TOOLKIT/dist/motion-<id>.mp4`. Прапорець ставиться лише після погодження плану/прев'ю ефекту в чаті.

Спільні правила V1:

- **Hard Render Lock:** `preview`, `preview-all`, `compare` і `apply` викликають ту саму перевірку, що й `video_toolkit.py render` (`check_render_lock`): потрібен `SUBTITLES_APPROVED` або `NO_SUBTITLES_APPROVED`, збіг SHA-256 вихідного відео й точного JSON субтитрів. Інакше — відмова без жодного файлу.
- `--at "<фраза>"` шукає слова у `transcript.json` від `video_toolkit.py transcribe` (без урахування регістру й пунктуації); якщо фраза трапляється кілька разів, береться перша (`--occurrence N` — інша). Транскрипція іншого відео відхиляється за `source_sha256`. Тригер = початок слова − 0.08 с (`--lead`). Замість фрази можна дати `--start SECONDS` (без зсуву).
- Анімація залежить лише від номера кадру / часу потоку; без wall-clock.
- Оригінальний звук зберігається (перекодування в AAC 48 kHz без змін таймінгу); вихід — 1080×1920, 30 fps, H.264.
- Погоджені субтитри (якщо є) накладаються поверх ефекту тим самим ASS-стилем, що й у render; zoom їх не масштабує.
- Накладки тримаються в межах резервів top 220 / bottom 380 / right 140 px (перевіряється тестом для панелі checklist).
- Відео не записується в шляхи, які відстежує Git (перевірка `git check-ignore`); поруч із MP4 зберігається JSON-запис сцени з таймінгом і списком ручного QA.
- Нереалізований або невідомий ID завершується помилкою `not implemented` / `Unknown effect` — без підміни іншим ефектом.

**Ручний QA (автоматично не перевіряється):** чи не перекриває графіка обличчя (у V1 немає face detection — панель checklist стоїть у верхній частині кадру й може перекрити голову), читабельність, безпечні зони в реальному прев'ю платформи, чи потрапляє тригер у потрібне слово, пауза ~1.5 с між важкими ефектами.

**Ще не реалізовано:**

- 14 ефектів: `orbit`, `couch-wall`, `ui-world`, `frame-break`, `phone-mockup`, `headline-wall`, `chart-grow`, `pull-back-reveal`, `green-screen`, `paper-cut`, `doodle-boil`, `vertigo`, `cover-story`, `glass-type`.
- Генерація subject matte (і всі ефекти, що її потребують), upstream headless-Chrome renderer, Node/Playwright-середовище, завантаження моделей.
- Команди `auto`, `revise`, `remove`, `export-contact-sheet`; кілька сцен в одному `apply`; вбудовування сцен у монтаж `video_toolkit.py render` зі склейками (V1 `apply` дає окремий MP4 на шкалі часу вихідного відео без склейок).
- Чат-диспетчер `/motion-effects …`: чат-аліаси вище не виконуються самі — Claude запускає CLI вручну.
- Перевірка на реальному відео людини та в реальному Claude Code host.

## Pipeline
1. Securely receive the private video in the job workspace; never put source footage in Git.
2. Inspect metadata and transcribe at word-level timestamps in the actual spoken language.
3. Apply the mandatory subtitle approval/no-subtitles gate before any render, preview render or contact sheet.
4. Analyse footage and suggest trigger words/times plus one suitable effect per idea. Obtain effect-plan approval before render.
5. Generate a subject matte once if any selected effect requires it. Inspect edge quality, flicker, holes and silhouette. Matte-free effects must not depend on it.
6. Prepare one scene folder per effect, set params from upstream recipes, render with the upstream headless Chrome renderer, and make contact sheets.
7. QA each preview for timing, legibility, safe zones, face visibility, clipping and matte artefacts.
8. Assemble approved scenes over the original footage, preserve original audio and run full QC.
9. Deliver MP4 plus exact four-column Graphic Plan and separate Sound Design Plan to the same chat where supported. Do not claim delivery if the host cannot attach the file.

## Runtime
Upstream documents Python 3.9+, FFmpeg, Node 18+, Chrome/Chromium via Playwright, faster-whisper, and for matte scenes onnxruntime, numpy and opencv-python-headless. Install in an isolated, pinned environment and run upstream doctor checks. Model downloads and dependency compatibility must be verified.

## Timing / composition
- Trigger 2–3 frames (about 0.08 s at 30 fps) before a spoken word when appropriate.
- Fast entrance 0.2–0.35 s, readable hold, clean exit.
- One primary idea at a time; do not repeat the same heavy effect consecutively.
- Leave at least 1.5 s of plain talking between heavy effects unless the approved plan justifies otherwise.
- Conservative reserves: top 220 px, bottom 380 px, right 140 px; verify against the actual platform preview.
- Never let front-layer graphics cover the face. Behind-subject effects require a clean matte.
- Scene animation must be deterministic by time/frame; no wall-clock time, CSS transitions, CSS animations or setTimeout.

## Integration strategy
Keep FFmpeg Toolkit V1 intact. Integrate this as a separate optional scene-rendering backend. Do not silently claim V1 supports these effects. Prove one matte-free scene (checklist) and one matte scene (paper-cut) before porting all 17.

## Status per effect
Use SPECIFIED → TEMPLATE_IMPORTED → RENDERABLE → QC_PASSED → PRODUCTION_READY. Each status requires evidence. Copying documentation or importing a skill is not a successful render.

Current evidence (Motion Effects V1): `digital-zoom`, `zoom-through-cut`, `checklist` — RENDERABLE as local FFmpeg approximations (synthetic-video render tests in `VIDEO-EDITING-TOOLKIT/tests/test_motion_effects.py`; upstream templates not imported). All other 14 — SPECIFIED. The "prove one matte scene (paper-cut)" milestone above is still open.

## Privacy and safety
Never send private user video through GitHub Actions. Keep extracted frames, matte files, scene folders, contact sheets and rendered clips in ignored private job/temp storage only.
