# Inserts, effects and transitions

> Reference for `../SKILL.md` (REEL AI STUDIO V2). The process, approvals and hard rules are in `SKILL.md`; if anything here differs from it, `SKILL.md` wins. Section names in «» are sections of `SKILL.md` or of the other files in `references/`.

## Inserts: B-roll, memes and pictures from the person's links

Tool: `VIDEO-EDITING-TOOLKIT/v2/v2_toolkit.py` (V2-only; imports the V1 toolkit and reuses its render lock, timeline and subtitle helpers; V1 is not modified). Tests: `VIDEO-EDITING-TOOLKIT/v2/tests/`. Social downloads need `yt-dlp` in the toolkit venv (`v2/requirements.txt`).

Sources: only files and links the person gives. No stock search.
- `fetch --url … --out-dir job/<job>/assets --name …` downloads a direct image, GIF or video; for a web page it takes the page's declared preview video or image; for Instagram, TikTok, YouTube, X, Facebook, Vimeo, Reddit and Threads it uses yt-dlp. Platforms often block downloads from cloud servers (YouTube returned HTTP 403 in testing); then ask the person for the file itself. Instagram is not supported for participants (see `CLAUDE.md`, rule 11): ask them to save the clip and add it as a file. Before fetching a third-party clip, ask whether it is their own or they have permission, say plainly that YouTube and TikTok terms generally forbid downloads by third-party tools and the responsibility is theirs, and never call it legal. No logins, cookies or bypassing blocks.
- `meme --image … --top … --bottom …` adds classic top and bottom caption text to an image.
- Rights: record every source URL in the Inserts Plan. The person checks the right to use memes and third-party clips; never claim a clip is licensed.

Edit plan: `inserts` on the final (post-cut) timeline, each `{start, end, path, mode, box?, clip_start?}`; inserts may not overlap and last at least 0.5 s. Modes:
- `card` (default): rounded card; without a box it sits in the upper part of the frame (max 960×820, top 150 px) and may partly cover the face;
- `full`: full-screen cutaway; still images get a slow 6% push-in;
- `pip`: small rounded window at the top right (max 400×520). Not offered on the page (a resized card does the same); use only when the person asks in words.
`box` (card and pip only) is the frame the person drew on the page: fractions of the 1080×1920 frame; the media is fitted inside it without cropping and centred. Pass the page's box unchanged.
Every insert fades in and out (0.2 s), its own audio is muted, the speaker's voice continues, titles and subtitles stay on top. The renderer warns when a card or pip overlaps a title.

Workflow: collect the person's links (chat, the page's «Додати вставку» block, or comment text such as «0:05 — цей мем <link>»), fetch them, show an **Inserts Plan** table in chat (`# | Час | Що показуємо | Джерело | Вигляд`) and wait for approval before rendering. Render with `v2_toolkit.py render` (same arguments as V1 render; the subtitle approval lock applies unchanged), then run V1 `validate` and two-pass loudness normalisation as before. Before every render run `v2_toolkit.py check-words --input <source video> --plan … --transcript …` (with `--input` only the audible part of a word counts: recognition stretches word edges over pauses) («жодне слово не вирізано»: 0 words lost or clipped by a cut; FAIL blocks the render until the cut is moved into a pause or the person's own take/mistake/filler/repeat choice is labelled), and run `validate` with `--expected-duration` set to the render's «duration after cuts» (it also fails a black tail at the end and a silent audio track). Describe each insert in the Graphic Plan's «Камера / ефект» column. Sounds (`plan.sfx`) come from the AI LAB sound library by name (see «Sound library and rules»); the generated whoosh/pop of the look layer are the fallback when the library is not installed.

Verified in this session: card, full and pip with images and video on the real job; subtitles stay on top; fetch of direct images and page preview images; meme captions; synthetic tests. Not yet verified: a social-platform download that succeeds, animated GIF inserts.

## Effects in V2

**Who chooses what.** The page shows only some **interruptions** (`circle`, `square`, `bg-only`) and **transitions** (`dip`, `dissolve`, `whip`, `iris`, `zoom`): the person sees, tries and adds them. **Everything else works but is chosen in chat** — text effects and the checklist (`typewriter`, `punch`, `marker`, `word-swap`, `checklist`), `split`, `product-flash`, `picture-list`, `square-product`, `strip`, `slide`, `wipe`, `pixel`, `flash` and the V1 matte effects: Claude decides whether one fits, puts it in the Editing Plan with the reason in one line, and removes it when the person says «прибери». No more than the moments in the speech justify; none is better than a forced one. **When to use which: [EFFECTS-GUIDE_UA.md](../EFFECTS-GUIDE_UA.md)** — read it before every Editing Plan. When the person chose the «Монтаж під голос» style (or says «як у шаблоні»), also follow [STYLE-PRESET-VOICE-LED_UA.md](../../../../08-VIDEO-STUDIO/STYLE-PRESET-VOICE-LED_UA.md): its section 6 maps each technique to these effects (`smooth_zoom: false` for jump zooms, `punch`/`marker` for plates, `typewriter`, `bg-only`, `strip`/`whip`) and marks what the studio cannot do.

Code: `VIDEO-EDITING-TOOLKIT/v2/effects.py`, used by `v2_toolkit.py render` through an optional `effects` list in the edit plan; times are on the **final (post-cut) timeline**, like inserts, so effects go into the same render as cuts, inserts, look and subtitles. FFmpeg and libass only, no person matte.

| id | Name | Plan fields | On screen |
|---|---|---|---|
| `checklist` | Чекліст | `items` (1–5, ≤24 chars) | `items × 0.35 + 0.8` to 10 s |
| `typewriter` | Машинка | `text` (≤28) | 1–6 s, long enough to type |
| `punch` | Удар | `text` (≤14) | 0.6–4 s |
| `marker` | Маркер | `text` (≤24) | 1–6 s |
| `word-swap` | Зміна слова | `text`, `text2` (≤18 each) | 1.2–6 s |
| `font-flicker` | Мерехтіння шрифтів | `text` (≤14), optional `font`, `font2` (font families; default Inter Display Black / Oswald) | 0.8–4 s |
| `double-word` | Подвійне слово | `text` (≤14), optional `font`, `font2` | 1.5–5 s |
| `number-badge` | Номер пункту | `text` `#1`…`#99`; fixed at the top under the Reels header; **may run under one other text effect** (that text moves down a little), never with an interruption or checklist | 1–20 s |
| `negative-text` | Негатив у літерах | `text` (≤12), optional `font`; the letters show the picture in negative colours (mask over the frame, thin white outline) | 0.8–5 s |
| `cta-reminder` | Тихе нагадування | `text` (≤40), `color` (plate; ink black or white by contrast); sits in the lower slot by default | 1–8 s |
| `circle` | Кружечок на фоні | `color` `#RRGGBB` | 1–6 s |
| `square` | Квадрат на фоні | `color` | 1–6 s |
| `bg-only` | Тільки фон | `text` (≤24), `color` | 1.2–6 s |
| `split` | Спліт: ви й вставка | `path` (image/video), `side` `right|left` (where the speaker stands), `color` | 1.5–6 s |
| `product-flash` | Продукт на початку | `text` topic (≤40, breaks into two lines), `paths` 1–4 product screens (pictures; they change every 0.5 s), optional `caption` (≤32), `color` (panel) | 1–6 s |
| `picture-list` | Список із картинками | `items` 2–5 (≤28), `paths` one picture per item, optional `at` (final-timeline time of each item, ≥0.4 s apart; default evenly spread), `color` (panel) | `items × 0.8 + 0.4` to 12 s |
| `square-product` | Квадрат на фоні продукту | `path` product picture (blurred, scrolls up slowly behind the square), optional `text` code word (≤14) on a plate, `color` (plate) | 1.5–8 s |

```json
"effects": [{"type": "punch", "start": 2.0, "end": 3.2, "text": "90%", "position": "auto|top|lower"},
            {"type": "circle", "start": 5.0, "end": 7.0, "color": "#F2F2F2"}]
```

- **Fonts of the four reference effects** (`font-flicker`, `double-word`, `negative-text`): take them from the person's approved design system or video style (accent from the look); a library font is drawn bold (800), a script font as is; the render refuses a font that is not installed (`v2/setup_fonts.sh`). Source: frame analysis of a reference reel, 2026-12-19.
- **Rules.** Text only from the person's words; numbers only real ones. Effects never overlap each other or a card/pip insert; `circle`, `square` and `bg-only` also never overlap a full-screen insert and must stay inside one continuous take (no cut inside). Text colour of `punch` and `word-swap` is the look's accent; fonts are Inter from `v2/setup_fonts.sh` (the render refuses when they are missing). Layer order: inserts → effects → titles → subtitles.
- **Panel effects and the blurred product** (`product-flash`, `picture-list`, `square-product`): interruptions drawn with the person's **own** pictures (real product screenshots, their own photos or their mood board; never drawn or generated). A light panel (top 820 px) holds the topic or the numbered list with the picture; the speaker's take shows below it (no person matte). Text colour follows the panel (dark ink on a light panel, the look's accent for the list numbers on a light panel); `ink` `#RRGGBB` sets the text colour and `font` the font family from the person's design system (also for `cta-reminder`). Like the other interruptions: inside one take, no overlap with inserts. `effect-previews --types product-flash,picture-list,square-product` makes samples with grey placeholder pictures. Source: frame analysis of a reference reel, 2026-12-19.
- **«Спліт».** The speaker is cut out with the V1 person matte (`motion_effects.py matte --input job/source.mp4`, cached per source in `job/matte/`), slides aside on the colour background, and the insert comes in as a rounded card on the other side. Before the first split: run `matte`, show its QA sheet in chat and let the person check the edges (hair, hands, fast motion). Without a matte for this exact source the render refuses. Not on the page: Claude proposes it in chat when the person shows and comments on a result, a student's work or a product, and asks for that photo or video. `render` and `effect-previews` take `--workspace` when the job folder is elsewhere.
- **Placement.** `position: auto` (default) runs the V1 face detector on the shown source piece and moves the checklist or the text below the face; without the face packages (`motion_effects.py face-setup`) it prints `Face check: NOT RUN` and keeps the top slot: check by eye. Interruptions show the face area of the frame inside the shape: check the crop by eye. The render prints one `Effect:` line per effect and `SAFE ZONE:` lines when a graphic enters an Instagram zone or overlaps the subtitles.
- **Catalog.** `VIDEO-EDITING-TOOLKIT/v2/effects-catalog.json` lists **only effects that work**, each with `kind`: `interrupt` and `transition` are `where: page`; `effect` is `where: chat` (the text effects and checklist above, plus V1 Motion Effects rendered through the chat). Effects that do not work are never listed and never shown or offered to participants. The page embeds the same catalog (`<script id="fxCatalog">`); a test keeps them equal. When an effect is added, renamed or removed, update the catalog, the page copy and `SUPPORTED` / `TRANSITIONS` together.
- **Claude's choice of effects.** After transcription run `v2_toolkit.py suggest-effects --transcript transcript.json --plan edit-plan.json --output job/effect-proposals.json`: up to 3 candidates (enumerations → checklist, numbers → punch, «не …, а …» → word-swap, «головне/важливо …» → bg-only), at least 1.5 s apart, cut-out words skipped. Treat them as raw material: keep only those that help the viewer, fix item wording only from the transcript, and put the chosen ones in the Editing Plan as «Ефекти, які я додаю» (`# | Час | Ефект | Текст | Чому`). Nothing is written to the page; the person approves or removes them in chat together with the plan.
- **«Примірка» (try on own video).** The page's collapsed row «Приміряти на моєму відео» in «Перебивки й переходи» writes `state/fx_preview {status: requested, at, version}` and wakes Claude with «ПРИМІРКА ЕФЕКТІВ». Then: set `status: working`; run `v2_toolkit.py effect-previews --input job/source.mp4 --plan <plan of the current version> --approval … --subtitles <approved> --at <at> --out-dir VIDEO-EDITING-TOOLKIT/job/effect-previews` (same render lock; subtitles checked, not burned in; by default the page items from the catalog (`where: page`): interruptions on the current frame and transitions; chat items such as `split` (grey placeholder card, only when the matte exists; otherwise `skipped_no_matte`) and `strip` only with `--types`, to show a sample in chat, on the real cut nearest to `at` with 1.5 s of footage on each side; 540×960, no audio; placeholder text marked as an example; `previews.json` lists `skipped_no_cut` when the video has no such cut); upload each MP4 as a page asset and write `effect_previews/<type> {type, asset, at, version}`; set `status: done` (or `blocked` with a short Ukrainian `message`). The person taps a sample to play it and «Додати» opens the add form at that moment with that item. Samples are a review aid, never a delivery, and stay in the gitignored job folder. Chat effects are not in the strip; text effects can be shown as a short sample in chat on request. Matte effects: on request, preview them in chat with V1 `motion_effects.py preview` after `matte` and its QA sheet.
- **Workflow.** Collect interruptions and transitions from the page, Claude's chosen effects and chat («0:05 — удар: 90%»), show one **Effects Plan** in chat (`# | Час | Ефект | Текст | Місце`), render only after approval, describe each effect in the Graphic Plan's «Камера / ефект» column. An effect never changes the approved subtitle text, so the subtitle approval stays valid.

## Transitions in V2

Code: `VIDEO-EDITING-TOOLKIT/v2/transitions.py`, used by `v2_toolkit.py render` through an optional `transitions` list: `"transitions": [{"type": "dissolve", "at": 4.2}]`. `at` is on the final timeline and snaps to the nearest cut within 0.35 s (a cut is a point where two kept source pieces meet; zoom changes inside one take are not cuts). The video length and the subtitle timing do not change.

| id | Name | What happens | Window |
|---|---|---|---|
| `dip` | Спокійна зміна | short dip to dark on the cut | ±0.18 s |
| `dissolve` | Перетікання | the old shot melts into the new one | 0.35 s after the cut |
| `whip` | Ривок убік | sideways swipe with motion blur, old shot out, new shot in | ±0.14 s |
| `iris` | Діафрагма з точки | the new shot opens in a growing circle from the centre | 0.4 s after the cut |
| `zoom` | Зум-перехід | punch-in with blur through the cut | ±0.22 s |
| `strip` | Проїзд стрічкою (chat only) | the shot shrinks into a film frame, the strip rolls up to the new shot, it grows back | ±0.32 s |
| `slide` | Зсув угору (chat only) | the new shot pushes the old one up and out in one eased move, no blur | ±0.2 s |
| `wipe` | Шторка (chat only) | a soft slanted edge sweeps right to left and uncovers the new shot | 0.35 s after the cut |
| `pixel` | Розсипання (chat only) | the old shot breaks into growing squares and fades to the new one | 0.4 s after the cut |
| `flash` | Спалах (chat only) | a short flash to white on the cut | ±0.1 s |
| `j-cut` | Голос раніше (J-cut) (chat, «Студія монтажу») | the next phrase is heard, the old shot stays a moment longer | 0.3 s after the cut |
| `l-cut` | Голос довше (L-cut) (chat, «Студія монтажу») | the new shot is already on screen, the old phrase is still heard | 0.3 s before the cut |

Optional `"duration"` (0.12–1.2 s, the whole transition) replaces the default window, e.g. the length measured in a reference by `ref-edit`: `{"type": "dissolve", "at": 4.2, "duration": 0.5}`.

- **Rules.** Transitions only on cuts, at least 1 s apart, not on the first or last moments; `dissolve`, `iris`, `wipe`, `pixel`, `whip`, `strip` and `slide` need a little source footage past the cut (the render refuses otherwise and names another transition). A transition never overlaps an interruption or a full-screen insert. Use them for a change of thought, not on every cut: one or two per reel is usually enough.
- **J-cut and L-cut.** Only the picture change moves (`duration` 0.12–0.8 s = the whole shift, default 0.3); the voice, subtitles and length are exactly those of a plain cut, so picture and voice stay in sync everywhere outside that window. Inside it the shown picture is another piece of the source, so the render needs `--transcript` and **refuses** when a word is spoken in that shown piece: the lips would not match the voice. Offer them only when the shots really differ (second angle, hands, lesson, screen); for one talking head use a full-screen insert instead. `"lips_ok": true` only when no speaking lips are visible in that shot and the person approved it. After the render watch that moment with sound. `effect-previews` refuses them (samples are silent).
- **Cuts for the page.** After each version run `v2_toolkit.py cut-points --input job/source.mp4 --plan <plan> --transcript job/transcript.json --output job/cuts.json` (`page-data` does it for you) and write the result to the page as `state/cuts {points: [...]}`: the page shows them as chips in the add form when a transition is chosen.
- **Known limit.** The overlays of `dissolve`, `whip`, `iris`, `strip`, `slide`, `wipe` and `pixel` read the source again without the smooth zoom, so during those few frames the zoom level can differ slightly from the main picture: check by eye.

Verified: synthetic tests only (validation, cuts mapping, face-slot choice with a fake detector, renders where each effect and transition shows inside its window — the dip goes dark on the cut, the film band of «Проїзд стрічкою» shows mid-way, «Спліт» with a synthetic matte — proposals from a sample transcript, preview samples, cut points) and the page blocks in a local headless browser with a mocked page database. Not yet verified: a real participant video (and the real MODNet matte inside «Спліт»), the face check with the real detector, the page inside the Claude host, playback of the sample tiles on a phone.
