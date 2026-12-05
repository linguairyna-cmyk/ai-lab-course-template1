# Motion Effects

> Довідник Skill `/video-studio`. Непорушні правила (погодження субтитрів, Hard Render Lock, доставка в той самий чат, права на чужі кліпи) — у `../SKILL.md`; якщо тут щось розходиться з ним, діє `SKILL.md`.

## Advanced Reel Motion Effects Engine

Integrate the MIT-licensed upstream project `ravexcode/claude-reel-motion-effects-skill` (https://github.com/ravexcode/claude-reel-motion-effects-skill) as an optional backend separate from the current FFmpeg Toolkit V1. Preserve its LICENSE and copyright notice when copying/adapting code; document source version, modifications and dependency/model licences.

The upstream skill supplies 17 effect template IDs: `orbit`, `couch-wall`, `ui-world`, `frame-break`, `digital-zoom`, `phone-mockup`, `checklist`, `headline-wall`, `zoom-through-cut`, `chart-grow`, `pull-back-reveal`, `green-screen`, `paper-cut`, `doodle-boil`, `vertigo`, `cover-story`, `glass-type`. Read upstream `references/effects.md` before using each template and honor its params and matte requirements. Use actual screenshots/assets only when supplied; never fabricate evidence, customer comments, results or product interfaces.

### Chat command aliases to implement
- `/motion-effects check` — dependency/model checks with PASS/FAIL/NOT RUN.
- `/motion-effects list` — list all effects with matte requirement, suitable use and real implementation status.
- `/motion-effects preview <video> --effect <id> --at "<word or phrase>" [--duration 3]` — render a short example from the user's footage.
- `/motion-effects preview-all <video>` — render a batch preview of all 17 effects using one suitable trigger/segment per effect and create a labelled comparison contact sheet/reel.
- `/motion-effects compare <video> --effects orbit,paper-cut,glass-type --at "<phrase>"` — compare selected effects on the same source segment.
- `/motion-effects auto <video>` — analyse transcript/visuals, propose suitable effects and trigger times; wait for plan approval.
- `/motion-effects apply <video> --effect <id> --at "<word or phrase>"` — add an approved scene and re-render full video.
- `/motion-effects revise <scene-id> <instruction>` and `/motion-effects remove <scene-id>` — revise/remove one scene and reassemble.
- `/motion-effects export-contact-sheet <job-id>` — return a labelled sheet if the chat host supports image attachments.

### Як людина дізнається про ефекти
На запит «які є ефекти», «покажи ефекти», «що можна додати у відео» відповідай українською за `08-VIDEO-STUDIO/MOTION-EFFECTS-CATALOG_UA.md`: людські назви, як виглядає, коли доречний, що потрібно від людини. Не показуй сирий вивід `motion_effects.py list` і технічні ID як основну відповідь (ID — лише в дужках). Шість нереалізованих ефектів згадуй одним рядком як недоступні. Якщо каталог розходиться з `motion_effects.py check`, правда — за `check`; повідом про розбіжність і онови каталог.

### CLI wrappers (Motion Effects: partial)
`motion_effects.py` рендерить 12 з 18 ефектів:

- FFmpeg без маски (V1): `digital-zoom`, `zoom-through-cut`, `checklist`.
- З маскою людини (MODNet, CPU): `text-behind-head`, `headline-wall`, `couch-wall`, `green-screen`, `chart-grow`, `frame-break`, `cover-story`, `doodle-boil`, `paper-cut`.

`orbit`, `vertigo`, `glass-type` спробувано й відхилено через якість. `ui-world`, `phone-mockup`, `pull-back-reveal` і upstream Chrome-рушій не реалізовані: вони завершуються помилкою `not implemented`. Не називай це повним рушієм, production-ready чи перевіреним на реальних роликах. Прапорці й межі — у `08-VIDEO-STUDIO/MOTION-EFFECTS-ENGINE-INTEGRATION.md`.

Порядок для matte-ефекту:

1. Підготуй середовище: `matte-setup` завантажує ваги з перевіркою SHA-256. Ваги ніколи не комітяться.
2. Запусти `matte --input <відео>` (≈ 5–6 хв на 90 с) і покажи людині QA-аркуш.
3. Погодь у чаті ефект, момент і контент. Контент дає лише людина: слово, заголовки, власні фото, власний фон, власні перевірені числа (без них `chart-grow` відмовляє).
4. Зроби `preview` / `compare` і покажи їх як пропозицію.
5. Лише після погодження прев'ю — `apply --confirm-effect-approval`.

Hard Render Lock діє для всіх `preview`/`compare`/`apply`. Відмову ефекту («текст сховається за головою», «немає вільного фону») передай людині українською та запропонуй інший момент або ефект. Не обходь відмову.

**Face check.** Для `checklist` і `digital-zoom --text` студія сама шукає обличчя в кількох кадрах і ставить графіку так, щоб вона його не закривала (рядок `Face check:` у звіті). Якщо всі позиції закривають обличчя, рендер не запускається: передай людині українською й запропонуй коротший список, інший момент чи ефект. `--allow-face-overlap` — лише після явної згоди людини. Якщо звіт пише `NOT RUN`, скажи, що перевірки не було, і переглянь прев'ю очима. Не називай це трекінгом обличчя.

**Що перевірити очима в QA-аркуші та прев'ю:** краї волосся, руки й пальці, швидкі рухи й повороти голови, окуляри, мікрофон. Стіл чи крісло модель може вважати людиною. Графіка не має закривати обличчя, а текст позаду людини має читатися.

`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py check`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py matte-setup`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py face-setup`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py face-check --input <private-video> --start <s> --end <s>`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py matte --input <private-video>`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py list`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py preview --input <private-video> --effect <id> --at "<phrase>" --duration 3`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py preview-all --input <private-video>`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py compare --input <private-video> --effects text-behind-head,cover-story --text "<слово>" --at "<phrase>"`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py apply --input <private-video> --effect <id> --at "<phrase>" --confirm-effect-approval`

### Required execution workflow
1. Work only on a private source video securely present in the current job workspace. Never commit source footage, extracted frames, mattes, contact sheets or rendered videos to Git.
2. Inspect metadata and generate word-level transcript timestamps in the actual spoken language.
3. Enforce the existing exact subtitle approval/no-subtitles gate before any preview render, contact sheet or final render.
4. Analyse script, spoken words, gestures, assets and composition. Propose trigger word/time, effect, what appears, duration and rationale; obtain explicit effect-plan approval.
5. Generate one matte only if approved effects require it. Inspect matte edges, holes, flicker and silhouette before use.
6. Prepare each scene using the upstream template, documented params and scene-local word timings. Render via the upstream headless Chrome engine and create a contact sheet.
7. Review face visibility, word alignment, safe zones, text legibility, clipping, matte artefacts and scene rhythm. Iterate only affected scenes.
8. Assemble approved scenes over original footage, preserve original audio, perform full QC and deliver MP4 plus four-column Graphic Plan and separate Sound Design Plan in the same chat where host file attachments are supported.
9. Keep intermediates under ignored temporary job storage and clean them under the retention policy after confirmed delivery.

Upstream runtime requirements: Python 3.9+, FFmpeg, Node 18+, Chrome/Chromium via Playwright, faster-whisper; matte scenes additionally use onnxruntime, numpy and opencv-python-headless. Install in an isolated pinned environment, run the upstream doctor script and verify model downloads. Do not assert setup is complete until checks pass.

Timing and design: trigger 2–3 frames before a spoken word where appropriate; entrance 0.2–0.35 s, readable hold, clean exit; one main idea at a time; no identical heavy effect back-to-back; at least 1.5 s plain talking between heavy effects unless plan justifies otherwise; conservative top 220 px, bottom 380 px, right 140 px reserves; foreground graphics never obscure the face; behind-speaker graphics require a clean matte. Scene animation must be deterministic as a function of frame/time.

Track effect statuses independently: SPECIFIED, TEMPLATE_IMPORTED, RENDERABLE, QC_PASSED, PRODUCTION_READY. Never mark an effect implemented because documentation was added. Keep current FFmpeg Toolkit V1 intact; prove one matte-free scene (checklist) and one matte scene (paper-cut) before expanding.
