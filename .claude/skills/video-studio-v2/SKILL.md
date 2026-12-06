---
name: video-studio-v2
description: Main REEL AI STUDIO editing workflow behind /video-studio — one consolidated edit plan, the «Перегляд ролика» review page for timestamped comments, subtitle look and inserts, and the final MP4 in chat. Entered from /video-studio; not a separate menu command.
disable-model-invocation: true
---

# REEL AI STUDIO V2 — main editing workflow

## Activation

- This is the main editing workflow. `/video-studio` routes ready-made video files here after its first questions (type of video, hook) and the Drive download. In this file «the person» means whoever uses this AI LAB copy and edits their own video.
- Stay on the V1 chat flow from `.claude/skills/video-studio/SKILL.md` when the review page cannot be used (no Artifact tool in this host, the page does not open, or the person asks to work only in chat) and for jobs V2 does not render: «Нарізка + озвучка», a hook clip, Motion Effects, Take Selector, the meme/GIF studio (`asset-add`, GIPHY) and the person's own sound files (V2 mixes only the AI LAB sound library, see «Sound library and rules»). Say in one line which path is used and why.
- All V1 rules from `CLAUDE.md` (Video Studio) still apply: no render before the subtitle version is approved, full transcript in chat, the four-column Graphic Plan, a separate Sound Design Plan, no background music unless asked, processing only in the cloud session, the final MP4 in the same chat.
- Do not describe V2 as production-ready. Say what was verified (see the review page section) and what was not.

## Product goal

Minimize the person's Claude Usage by consolidating analysis, review feedback and editing into as few interaction cycles as practical, while preserving the quality and approval safeguards of V1.

## V2 workflow

1. Receive the source video and supporting assets in the current Claude chat.
2. Inspect the media once. Reuse valid transcripts, timestamps, media inspection and other analysis outputs whenever their source dependencies have not changed.
3. Produce one consolidated Editing Plan covering cuts, pacing, subtitles, on-screen text, effects, transitions, motion graphics, sound design and export settings. Transcribe with the V1 `transcribe` (default model `large-v3-turbo`, language from `video_language` in the profile) and include the Take Selector and Mistake Finder proposals in the same plan, so the person decides takes, stutters and false starts in one pass. Follow `.claude/skills/video-studio/references/editing-rules.md`: cuts between phrases only, fillers only with silence on both sides, a «Перші 3 секунди» block before the Graphic Plan table, and **never speed up the voice unless the person explicitly asked**.
4. Once the subtitles and the cut list are both approved and recorded in job state, render the first version and put it on the **REEL AI STUDIO review page** (below). Do not send the MP4 to chat.
5. Let the person leave timestamped comments on the page and press «Виправ». Additional chat instructions count too. If the page cannot be used, fall back to a timestamped feedback list in the current chat.
6. Consolidate all comments and instructions into one ordered change list. Resolve compatible edits together; ask only about blocking ambiguity or conflicting instructions.
7. Apply the complete change set in one main render cycle where technically possible. Use targeted preview renders only when a specific change genuinely needs verification. Do not render the full video after every individual comment.
8. Preserve subtitle approval integrity. If subtitle text or segmentation changes, the previous approval is invalid and must be renewed before the affected render. Never bypass the existing approval safeguards.
9. Run final visual, audio and technical quality checks.
10. Deliver the final MP4 as a downloadable attachment in the same chat **only after the person presses «Фінальна версія в чат» on the page** (or writes «фінал» in chat). Intermediate versions go only to the page player, never to chat. Report delivery only after the host confirms the attachment is available.

## REEL AI STUDIO review page (primary review surface)

Template: `assets/reel-ai-studio.html` (next to this file). Artifact title «REEL AI STUDIO», page heading «Перегляд ролика». Capabilities: `assets`, `comments`, `db`, `user`. Light theme: light-grey background, white cards, graphite buttons, gold accents.

Data in the page database:
- `review_comments/<id>`: `{t, text, status: new|sent|done|blocked, reply?, createdAt, by}`; `t` is final-timeline seconds or `null` for a general comment.
  Optional `insert: {url, mode: card|full|pip, box?: {x, y, w, h}}` comes from the page's «Додати вставку» block: fetch the link with `v2_toolkit.py fetch`, place it from `t` for about 2 s unless the comment says otherwise, add it to the Inserts Plan, and get the plan approved in chat before rendering. `text` may be empty when `insert` is set. When the person added a file instead of a link, `insert` also has `asset` (32-hex id), `name` and `type`, and `url` is `/_blob/<id>`: download it with the Artifact tool (`action: "read"`, the page url, `path: <asset id>`) instead of `fetch`, keep it in the gitignored job folder, and never commit it. The page shows a file in the frame picker at once; a link previews only when the browser may load it (the artifact sandbox blocks most other sites), otherwise the page offers «Показати прев'ю».

**Link previews (`insert_previews/<key>`).** The artifact sandbox blocks media from other sites (Vlipsy, Giphy, Instagram…), so «Показати прев'ю» writes `{url, status: requested}` and wakes Claude with a message starting «ПРЕВ'Ю ВСТАВКИ». Then, without waiting for «Виправ»: set `status: working`; run `v2_toolkit.py fetch --url <url> --out-dir VIDEO-EDITING-TOOLKIT/job/inserts --name <key>` (page links resolve through `og:video`/`og:image`, social links through yt-dlp); upload the file to the page's asset store (Artifact publish with `url`, `file_path`, `asset: true`); write `{status: done, asset: <id>, type: <mime>, url}` to the same doc. On failure write `status: blocked` and a short Ukrainian `reply`. Only fetch the link the person pasted; this is a preview, not approval of the insert, and the file stays in the gitignored job folder. When the comment is saved, `insert.asset` points to that same file, so «Виправ» reuses it instead of downloading again.
- `state/video`: `{url: "/_blob/<id>", version, note, clean}`; the player always shows this version. `clean` is the same cut rendered with `v2_toolkit.py render ... --subtitles <approved> --clean-preview` (same lock check, subtitles not burned in), uploaded as an asset: while the live subtitle preview is on, the player switches to it so the old burned-in subtitles do not overlap the preview. It is a review aid only, never a delivery. Write `url` and `clean` together for each new version (or leave `clean` out; the page then says the old subtitles show under the preview).
- `state/fix`: `{status: requested|working|done|blocked, message?}`.
- `state/final`: `{status: requested|done|blocked, version, message?}`.
- `state/look`: `{subtitle_preset, text_case, subtitle_scale, accent, shade, shade_strength, brightness, contrast, voice_clean, sfx, status: new|sent|done, applied}` from the page's «Вигляд» card (see «Look layer» below). `status: new` enables «Виправ» even with no comments; on «Виправ» the page sets `sent`. After the render, write `status: done` and `applied` = the values actually rendered, so the page preview stays relative to the current version.
- `state/subtitles`: `{segments: [{start, end, words: [{t, s, a, b}]}]}`: the approved subtitles on the output timeline with word times, for the live subtitle preview in the collapsible «Субтитри» block. Write it with `v2_toolkit.py preview-data` after the first render and again whenever the approved text or the cuts change. Without it the page shows sample text.

Cycle:
1. Publish the page for the job, upload the rendered MP4 (at most 20 MiB) as an asset, write `state/video`.
2. The person comments and presses «Виправ»: the page sends a comment to Claude starting with «ВИПРАВ» and sets `state/fix` to `requested`.
3. On wake: set `state/fix` to `working`, read all `sent` comments, apply them in one render (subtitle text changes need new approval in chat first), upload the new version, write `state/video` with the next version, set each comment `done` (or `blocked`) with a short `reply`, set `state/fix` to `done`, reply and resolve the comment thread. Do not send the MP4 to chat.
4. The person presses «Фінальна версія в чат» (enabled only when no comments are pending and no fix is running): the page sends «ФІНАЛ … (версія N)» and sets `state/final` to `requested`.
5. On wake: send the MP4 of version N plus the four-column Graphic Plan and the Sound Design Plan in chat, set `state/final` to `done`, reply and resolve the thread.

Job persistence (so a new session can continue). The cloud session's files disappear when the session is reclaimed. After subtitle approval and after every render, write `job/state` in the page database with:
- `source`: `{driveFileId, sha256, bytes}`;
- `currentVersion`, `versionNote`, `subtitleStatus`, `render` (the exact render recipe: toolkit command, `--config` if any, loudness settings);
- `files`: the exact text of `approved_subtitles.json`, `subtitle-approval.json`, `edit-plan.json`, `video-metadata.json`, any job-local renderer config and the Graphic and Sound Plan;
- `sha256`: SHA-256 of each stored file.

Read it back and check every SHA before telling the person it is saved. Never store the video itself there (it is already in Drive and in the page assets).

Resume in a new session (the person writes «продовж монтаж» with the page link): read `job/state`, download the source from Drive by `driveFileId` and check its SHA-256, restore the files byte for byte and check their SHA-256. If every hash matches, the person's recorded subtitle approval still holds and the render lock passes unchanged; if any hash differs, stop and ask for approval again. Then read pending comments and continue from `currentVersion`. The page buttons may keep waking only the old session: after resuming, republish the page from the new session (or watch it with ArtifactComments) and confirm with the person that «Виправ» reaches it before relying on the buttons.

Verified in the real host: one full «Виправ» cycle; writing `job/state` and reading it back with matching hashes. Not yet verified: an actual resume in a new session, the «Фінальна версія в чат» button, phone playback.

Consent: the page is a private Artifact of the person's own account, but uploading their video to it is still an upload. Before the first upload ask once in chat («Завантажити робочу копію відео на вашу приватну сторінку перегляду?»), record the answer in `.user-profile/session-log.md` (never in Git), and do not ask again for later versions of the same job.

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

Workflow: collect the person's links (chat, the page's «Додати вставку» block, or comment text such as «0:05 — цей мем <link>»), fetch them, show an **Inserts Plan** table in chat (`# | Час | Що показуємо | Джерело | Вигляд`) and wait for approval before rendering. Render with `v2_toolkit.py render` (same arguments as V1 render; the subtitle approval lock applies unchanged), then run V1 `validate` and two-pass loudness normalisation as before. Describe each insert in the Graphic Plan's «Камера / ефект» column. Sounds (`plan.sfx`) come from the AI LAB sound library by name (see «Sound library and rules»); the generated whoosh/pop of the look layer are the fallback when the library is not installed.

Verified in this session: card, full and pip with images and video on the real job; subtitles stay on top; fetch of direct images and page preview images; meme captions; synthetic tests. Not yet verified: a social-platform download that succeeds, animated GIF inserts.

## Look layer: subtitle styles, smooth zoom, colour, voice, whoosh/pop, safe zones

Code: `VIDEO-EDITING-TOOLKIT/v2/look.py`, used by `v2_toolkit.py render` through an optional `look` object in the edit plan:

```json
"look": {"subtitle_preset": "editorial|karaoke|label|custom",
         "text_case": "as_approved|lower", "subtitle_scale": 1.0,
         "accent": "gold|red|white|#RRGGBB", "shade": "none|bottom|both", "shade_strength": 0.5,
         "brightness": 1.0, "contrast": 1.0, "voice_clean": false, "sfx": false, "smooth_zoom": true,
         "custom": {"font": "sans|serif|script", "weight": 300|600|900, "color": "#RRGGBB",
                    "accent_mode": "color|bigger|caps|serif", "outline": 0|1|2, "shadow": true,
                    "plate": "none|line", "plate_color": "#RRGGBB", "plate_opacity": 0.6,
                    "position": "low|middle|high", "align": "center|left", "highlight": false},
         "word_styles": {"<segment>:<word>": {"color": "accent|text|#RRGGBB", "size": 1.3|1.6,
                         "font": "sans|serif|script", "upper": true, "bold": true}}}
```

- **Subtitle styles** (three, default `editorial`): `editorial` «Журнал» (normal words Inter Light, accent words Inter Display Black in the accent colour, script words PT Serif Bold Italic), `karaoke` «Слово за словом» (current word in the accent colour and slightly larger), `label` «Заголовок на плашці» (accent words as a heading on a plate in the accent colour). The other earlier styles and the V1 `classic` look are removed from V2; the render refuses unknown names. Emphasis comes only from the approved file's gold/script parts; never add emphasis that was not approved. Word timing comes from `--transcript` (word timestamps) when the words match one to one, otherwise it is estimated by word length. Changing the style never changes the approved text, so the subtitle approval stays valid; a text change still needs new approval. Before the first render in a new session run `bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh`; the render refuses `editorial`/`label` when a font is missing (libass would substitute silently).
- **«Свій вигляд»** (`subtitle_preset: custom`, built in the page constructor): font family and weight, text colour, how approved accent words stand out (colour only, bigger, capitals or PT Serif italic), outline and shadow or a plate behind the text (colour and density), position (low/middle/high) and alignment, and optional highlighting of the word being spoken. `custom` is read only when the preset is `custom`; `look.custom_style` validates it and the render refuses bad values. Fonts: Inter Light/SemiBold/Black, PT Serif, Great Vibes (all installed by `setup_fonts.sh`).
- **Single words** (`word_styles`, page block «Окремі слова»): the person picks a word or a phrase inside one subtitle line and changes its colour, size, font, capitals or weight. Keys are `"<segment index>:<word index>"` in the approved subtitles file (original indexes, before any cuts); at most 400. It works with every preset, is display only and never changes the text, so the subtitle approval stays valid. The render prints how many words were restyled.
- **Own styles** (`my_styles` collection on the page): the person saves the current style, accent, size, letter case and the «Свій вигляд» settings (not single-word changes) under a name (up to 8) and applies them with one tap; applying one only writes `state/look`, so render from `state/look` as usual. When the person asks to keep a style beyond this page, copy it to `.user-profile/` (never commit it).
- **Letter case** (`text_case`): `as_approved` shows the approved text (typographic styles put gold words in capitals); `lower` shows normal words in lower case and keeps emphasised words (gold, script) exactly as written in the approved file, with no automatic capitals. Case is display only: the approved file and its lock are untouched. Apply the person's saved rule from `.user-profile/` or `PERSONAL-PROFILES/` when one exists.
- **Size** (`subtitle_scale` 0.7–1.4): every subtitle font size, inline sizes included, scaled together; the safe-zone check uses the scaled height.
- **Accent colour** (`accent`): gold (default), red, white or the person's own `#RRGGBB` from the page colour picker; for a custom colour the plate text in `label` turns dark on light colours.
- **Gradient shade** (`shade`, `shade_strength` 0.15–0.85): a soft black gradient from 55 % of the height down (`bottom`), plus a lighter one from the top down to 22 % (`both`). It sits above the picture and below inserts, titles and subtitles. The page shows the same gradient live on the player and in the subtitle preview.
- **Smooth zoom** (default on): zoom events become eased glides in output time instead of jump cuts; back-to-back events glide from one level to the next.
- **Brightness / contrast**: 0.5–1.5, same maths as the page's CSS preview (`lutrgb`).
- **Voice clean** (`voice_clean`): high-pass, FFT noise reduction, a small cut of room boom near 250 Hz, a little presence near 3.5 kHz, gentle compression. Run with `--loudnorm` (two-pass, −14 LUFS, true peak −1.5 dB).
- **Whoosh / pop** (`sfx`): generated by FFmpeg, no files or licences: a whoosh 0.25 s before each full-screen insert, a pop when a card or a title appears. No background music.
- **Instagram safe zones**: top 11 % (header), bottom 21 % (caption, audio, buttons), right 12 % between 45–79 % height (like/comment/share). V2 subtitles use 140 px side margins to stay clear of the right column, and the default card sits between the zones. Every render prints `SAFE ZONE:` lines for subtitles, cards, pips and titles that enter a zone, and `--safe-zone-report <file>` writes them as JSON. Fix them or tell the person in the comment reply before showing the version. The page shows the same zones on the player (toggle) and in the insert frame picker, and warns live when the frame enters a zone or covers the subtitles.

Render command with the look layer:
`v2_toolkit.py render --input … --plan … --approval … --subtitles … --transcript transcript.json --loudnorm --safe-zone-report job/qc/safe-zones.json --output …`

Mention the look in the Graphic Plan (subtitle style in the «Субтитри» column header note, glides and whoosh/pop in «Камера / ефект») and in the Sound Design Plan (voice clean, library sounds or whoosh/pop moments).

## Sound library and rules «коли який звук»

Code: `VIDEO-EDITING-TOOLKIT/v2/sfx_library.py`, catalog and rules `v2/sfx-catalog.json`, source and permission in `VIDEO-EDITING-TOOLKIT/ASSET-LICENSES.md`. 179 sounds in 19 groups: the course owner's own recordings, shared with every participant. The files are not in GitHub: `sfx_library.py setup` (part of `setup_cloud_environment.sh`) downloads the owner's archive by its Drive link, checks each file's SHA-256 and prepares it once. Before the first render with sounds in a session, run `python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py list`; if a group shows 0 installed, run `setup`. If the archive is unavailable, say so in one line and offer the generated whoosh/pop (`look.sfx`) or «без звуків».

The approved system (the owner approved it on 2026-12-06; change it only with the owner):

| # | Подія в ролику | Група | Гучність |
|---|---|---|---|
| 1 | вставка на весь екран (за 0,25 с до появи) | `whoosh-fast` (вжух швидкий) | normal |
| 2 | картка чи віконце поверх кадру | `click-cyber` (клік кібер) | quiet |
| 3 | напис на екрані зʼявляється | `frame-click` (клацання (перехід кадру)) | quiet |
| 4 | хук — головна фраза на початку (не більше одного на ролик) | `bass-drop` (бас-дроп) | accent |
| 5 | перехід до нової частини ролика | `whoosh-long` (вжух довгий) | normal |
| 6 | помилка, міф, «так не треба» (не більше двох разом зі склом) | `glitch` (глітч, перешкоди) | normal |
| 7 | помилка, міф, «так не треба» (не більше двох разом із глітчем) | `glass` (розбите скло) | normal |
| 8 | тема ШІ, технологій, екрани | `data` (компʼютерні дані) | quiet |
| 9 | тема ШІ, технологій, екрани | `whoosh-cyber` (вжух кібер) | quiet |
| 10 | список, нотатки, конспект | `paper-flip` (перегортання аркуша) | quiet |
| 11 | закреслити міф, «викидаємо» | `paper-crumple` (зімʼятий папір) | normal |
| 12 | закреслити міф, «викидаємо» | `paper-tear` (рваний папір) | normal |
| 13 | скріншот чи фото у вставці | `shutter` (затвор камери) | quiet |
| 14 | результат, успіх, «вийшло» | `chime` (дзвіночок) | normal |
| 15 | дедлайн, «час іде» | `clock` (цокання годинника) | quiet |
| 16 | текст друкується на екрані (довжина = скільки друкується) | `keyboard` (клавіатура) | very_quiet |
| 17 | текст пишеться від руки (1–2 с) | `pencil` (олівець) | very_quiet |
| 18 | текст пишеться від руки (1–2 с) | `marker` (маркер) | very_quiet |
| 19 | клік по кнопці, вибір | `click` (клік звичайний) | quiet |

Levels: very_quiet −30 dB, quiet −25, normal −20, accent −14 (gain on the prepared file). Rules, checked by every render (`check_rules`; a render with a broken rule is refused):
- one sound per 2.5 s at most;
- never inside a word the voice emphasised (gold/script parts of the approved subtitles); at the word's start is fine;
- one `bass-drop` per video; `glitch` + `glass` at most two together;
- the same file never twice in a row: give the group name and the variants rotate; give an exact variant (`chime-02`) only when the person picked it;
- the voice stays primary: sounds mix with `normalize=0` and a peak limiter; no background music; «без звуків» when the video needs none.
`"rule_ok": true` on one sound records that the person explicitly approved breaking a rule for it; never set it on your own. Library sounds and `look.sfx` are not used together (the render refuses both).

Edit plan:
```json
"sfx": [{"sound": "whoosh-fast", "at": 4.75, "note": "вставка на весь екран"},
        {"sound": "keyboard", "at": 9.0, "length": 1.4, "note": "друкується «Крок 2»"}]
```
`at` is on the output timeline (after cuts). `level` or `db` (−40…−6) override the group's level; `length` cuts a sound (keyboard, pencil, marker) to the time the text types or writes, with a soft end.

Workflow:
1. After the inserts and titles are known, run `sfx_library.py suggest --plan job/edit-plan.json --duration <s> --first-subtitle-at <s>`: it drafts rows 1–4 (full-screen insert, card, title, hook) by priority hook > full insert > card > title and the 2.5 s gap.
2. Add rows 5–19 only where the approved subtitles say so (a myth, a result, a list, a deadline, typed or handwritten text, a click) and never more than the rules allow.
3. Show the **Sound Design Plan** in chat (`# | Час | Подія в кадрі | Звук | Гучність`, Ukrainian group names) with the Graphic Plan; render only after the person approves it. The subtitle lock still comes first and sounds never change it.
4. On the review page the person adds, moves or removes sounds in timestamped comments («0:05 — тут дзвіночок», «прибери клацання на 0:12», «тихіше»); apply them to `plan.sfx`, list the changes in the reply and in the updated Sound Design Plan. The render prints one `Sound:` line per sound; check them against the plan.

Verified: download of the owner's archive by link, SHA-256 check and preparation of all 179 sounds in a cloud session; synthetic render tests (sounds audible, voice level unchanged around them, `length` cuts, broken rules and missing sounds refused); a test render with the real sounds. Not yet verified: a real Reel with voice; listen before delivery. The sounds were sorted by folder names and measurements, not by listening.

## Reel cover on the page («Обкладинка»)

The page's «Обкладинка» block replaces the chat-only Cover Studio loop in V2; the PNG, the checks and the approval are still V1 Cover Studio (`video_toolkit.py cover` / `cover-approve`, CLAUDE.md rule 13). The person picks the background (a frame taken from the player, their own photo uploaded as a page asset, or a colour), writes a heading and an optional subheading, sets font, weight, size, colour, alignment, upper case, outline and a plate, and drags the text on a 9:16 canvas. The canvas dims everything outside the profile-grid crop (3:4, visible y 240–1680) and can show the Reels button zones. It is a preview only: the real PNG comes from V1.

Data:
- `state/cover` (written by the page): `{bg: frame|photo|color, at, photo_asset, color, darken, gradient, texts: [{id: title|sub, text, font: sans|serif|script, weight, size, color, align, x, y, max_width, outline, upper, box: {on, color, opacity}}], in_reel, duration, rev}`. `at` is a time on the **current version's** output timeline; `rev` changes with every visual change (not with `in_reel`/`duration`).
- `state/cover_result` (written by Claude): `{status: requested|working|done|blocked, rev, png, guides, sha, report, message, approved: requested|done, applied}`.

«Зробити обкладинку» wakes Claude with a message starting «ОБКЛАДИНКА»:
1. Set `status: working`. Save `state/cover` to the job folder as JSON (for `bg: photo`, download `photo_asset` with the Artifact tool into the gitignored job folder).
2. `v2_toolkit.py cover-spec --page job/cover/page.json --source job/source.mp4 --plan <plan of the current version> [--photo <file>] --out job/cover/cover.json` (maps `at` through the cuts to the source; needs the fonts from `v2/setup_fonts.sh`).
3. `video_toolkit.py cover --spec job/cover/cover.json --output job/cover/cover.png --guides job/cover/cover-guides.png --report job/cover/cover-report.md` (always pass all three paths). Fix every FAIL before showing it: move or shrink the text in `cover.json` and tell the person what changed in `message`, or write `status: blocked` with a short Ukrainian reason when the fix would change their design.
4. Upload the PNG and the guides sheet as assets; write `{status: done, rev: <the rev you rendered>, png, guides, sha: <SHA-256 of cover.png>, report: <short Ukrainian FAIL/WARN summary>, message}`. Do not mark it approved.

«Погоджую цю обкладинку» sends «ПОГОДЖУЮ ОБКЛАДИНКУ sha256=…» and sets `approved: requested`. Only then run `cover-approve --cover job/cover/cover.png --approval job/cover/cover-approval.json --confirm-user-approval`, and only if the sha in the message equals the SHA-256 of the current `cover.png` and the page's `state/cover.rev` equals `cover_result.rev`; otherwise write `approved` back to absent with a message to make the cover again. The person's click on the page is the explicit approval of this exact PNG; never approve a cover yourself. Write `approved: done` after `cover-approve` succeeds and record the approval in `job/state`.

«Поставити обкладинку першим кадром ролика» (only after approval) goes with the next «Виправ» (the message has an «Обкладинка (state/cover)» line): put `"cover": {"image": "<cover.png>", "duration": <duration>}` in the edit plan (`cover.reel_cover` builds it) and render with `--cover-approval job/cover/cover-approval.json`. The V2 render runs the V1 check: exact PNG approval, 0.1–3 s, never hides the first approved subtitle; on refusal tell the person in the reply. Unticked: remove `cover` from the plan. After the render write `cover_result.applied` = `"on:<duration with one decimal>"` or `"off"`.

With «Фінальна версія в чат» also send the approved cover PNG in chat. Nothing is published. Checked in tests (synthetic media): the spec mapping, a render with an approved cover, refusal of a changed PNG and of a missing approval; checked with a stub runtime: the page block, its messages and the «Виправ» line. Not yet checked in the real host: the page buttons waking Claude and the photo upload.

## Artifact boundary

- Artifact is only a visual review and comment-collection surface.
- Artifact is not the rendering engine, file store, or a standalone nonlinear editor.
- Do not claim that video playback, timestamped commenting, or transfer of Artifact comments into the editing workflow works until each capability has been tested in the actual Claude environment.
- If a required Artifact capability is unavailable, state the limitation and use a timestamped feedback list in the current chat as the fallback.
- Do not introduce a separate application, external review service, or additional user-facing tool beyond the review page.

## Usage-efficiency rules

- Analyse once; reuse cached outputs while their source dependencies remain unchanged.
- Collect and batch feedback before applying edits.
- Avoid repeated full renders. Prefer one consolidated render after the person has finished commenting.
- Track changed inputs and invalidate only outputs that depend on those inputs.
- Keep technical implementation details out of the person's normal editing experience.
- Do not sacrifice subtitle approval, visual quality, audio quality or technical QC merely to reduce Usage.

## Rendering and reuse

- Reuse the existing FFmpeg editing toolkit only through its documented, stable interfaces; V1 stays the fallback and must keep working unchanged.
- Do not fork, overwrite or silently alter V1 rendering scripts for the sake of V2.
- If the current renderer cannot implement a requested effect, explain the limitation and propose the closest supported alternative. Do not pretend that an unsupported effect has been rendered.
- Keep V2-specific orchestration and state separate from V1. Any shared renderer invocation must be explicit and must preserve V1's approval checks.

## Delivery and honest status

- Required deliverable: final MP4 attachment in the same Claude chat.
- Never report a successful render, QC pass, Artifact interaction or attachment delivery until the relevant tool or host confirms it.
- Clearly distinguish between repository code that exists, capabilities verified in the current host, and planned behavior.
- V2 is the main workflow but not production-ready: say which parts were checked in this host and which were not.
