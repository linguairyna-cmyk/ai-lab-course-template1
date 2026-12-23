---
name: video-studio-v2
description: Main REEL AI STUDIO editing workflow behind /video-studio — one consolidated edit plan, the «Перегляд ролика» review page for timestamped comments, subtitle look and inserts, and the final MP4 in chat. Entered from /video-studio; not a separate menu command.
disable-model-invocation: true
---

# REEL AI STUDIO V2 — main editing workflow

## Activation

- This is the main editing workflow. `/video-studio` routes ready-made video files here after its first questions (type of video, hook) and the Drive download. In this file «the person» means whoever uses this AI LAB copy and edits their own video.
- Stay on the V1 chat flow from `.claude/skills/video-studio/SKILL.md` when the review page cannot be used (no artifact tools in this host, the page does not open, or the person asks to work only in chat) and for jobs V2 does not render: «Нарізка + озвучка», a hook clip, Motion Effects that are not in V2 (see «Effects in V2» below), Take Selector, the meme/GIF studio (`asset-add`, GIPHY) and the person's own sound files (V2 mixes only the AI LAB sound library, see «Sound library and rules»). Say in one line which path is used and why.
- **«Artifact tool» means any artifact tools in this host, whatever their name**: a built-in `Artifact` tool, or the `claude-artifacts` server tools (`mcp__claude-artifacts__publish_files` / `publish_version`, `upload_asset`, `db_write` / `db_get`, `watch`, `read_comments`), which may be deferred and need loading with ToolSearch first. Check the tool list and ToolSearch before deciding the page cannot be used. Never fall back to V1 silently: if the page really cannot be used, say so in chat in one line with the reason.
- All V1 rules from `CLAUDE.md` (Video Studio) still apply: no render before the subtitle version is approved, full transcript in chat, the four-column Graphic Plan, a separate Sound Design Plan, no background music unless asked, processing only in the cloud session, the final MP4 in the same chat.
- Do not describe V2 as production-ready. Say what was verified (see the review page section) and what was not.

## Reference files

The workflow, approvals and hard rules are here; details live next to this file. **Open the one you need before that stage**, not all at once:

| Stage | File |
|---|---|
| Subtitles or editing copied from a reference video | `references/from-reference.md` |
| The «Перегляд ролика» page: data, cycle, «Що вирізано», pauses, persistence | `references/review-page.md` |
| Inserts, effects, transitions | `references/inserts-effects-transitions.md` |
| Look layer, subtitle fit, review sheet, safe zones | `references/look-layer.md` |
| Sound library, table «коли який звук», extra sounds | `references/sound.md` |
| Frame-by-frame face tracking; automatic music when the person asked for music | `references/face-and-music.md` |

## Product goal

Minimize the person's Claude Usage by consolidating analysis, review feedback and editing into as few interaction cycles as practical, while preserving the quality and approval safeguards of V1.

## V2 workflow

1. Receive the source video and supporting assets in the current Claude chat.
2. Inspect the media once. Reuse valid transcripts, timestamps, media inspection and other analysis outputs whenever their source dependencies have not changed.
3. **Before the Editing Plan, open the person's own editing style** ("збережи стилем" / "вчися на цих прикладах" with example videos also lands here, see `07-INSTAGRAM-CONTENT-STUDIO/LEARNING-FROM-FEEDBACK_UA.md`, розділ 6): `.user-profile/video-style.md` (or the older name `.user-profile/video-style-template.md`). If it is approved, build pacing, on-screen text, inserts and structure on it and say in one line which variant was used; if it is a draft, show in 3–5 lines what you will take from it and wait for a yes; if there is none, offer once (skippable) to derive one from 1–3 of the person's videos or references. Fonts and colours still come only from the design system, and the style file never overrides the rules in `CLAUDE.md`. Full procedure: `.claude/skills/video-studio/references/style-from-references.md`.
   Then produce one consolidated Editing Plan covering cuts, pacing, subtitles, on-screen text, effects, transitions, motion graphics, sound design and export settings. Transcribe with the V1 `transcribe` (default model `large-v3-turbo`, language from `video_language` in the profile) and include the Take Selector and Mistake Finder proposals in the same plan, so the person decides takes, stutters and false starts in one pass. Follow `.claude/skills/video-studio/references/editing-rules.md`: cuts between phrases only, fillers only with silence on both sides, a «Перші 3 секунди» block before the Graphic Plan table, and **never speed up the voice unless the person explicitly asked**.
3a. **Right after the subtitles are approved, the style is chosen and approved in chat** (see «Subtitle style choice before the first version»): Claude **always** shows what the styles look like (an animated MP4 or, at the very least, a picture), coloured from the person's design system; the person picks one in chat. Never ask about the style in words alone. Then the page shows only that style and lets the person change its size and colour. No choice made for the person. The choice is display only and never touches the subtitle approval.
4. Once the subtitles and the cut list are both approved and recorded in job state, render the first version and put it on the **REEL AI STUDIO review page** (below). Do not send the MP4 to chat. Tell the person about the page as described in «Telling the person about the review page» — never leave it unmentioned.
5. Let the person leave timestamped comments on the page and press «Застосувати правки». Additional chat instructions count too. If the page cannot be used, fall back to a timestamped feedback list in the current chat.
6. Consolidate all comments and instructions into one ordered change list. Resolve compatible edits together; ask only about blocking ambiguity or conflicting instructions.
7. Apply the complete change set in one main render cycle where technically possible. Use targeted preview renders only when a specific change genuinely needs verification. Do not render the full video after every individual comment.
8. Preserve subtitle approval integrity. If subtitle text or segmentation changes, the previous approval is invalid and must be renewed before the affected render. Never bypass the existing approval safeguards.
9. Run final visual, audio and technical quality checks.
10. Deliver the final MP4 as a downloadable attachment in the same chat **only after the person presses «Готово, надіслати ролик» on the page** (or writes «фінал» in chat). Intermediate versions go only to the page player, never to chat. Report delivery only after the host confirms the attachment is available.
11. Right after the final MP4 is delivered, offer once to make the reel cover in Design (see «Reel cover in Design»). Do not start it without a yes.

## Telling the person about the review page (mandatory)

The person does not know the page exists unless Claude says so. Mention it at three moments, each briefly, in Ukrainian:

1. **Path announcement** — in the first message after the video is downloaded (or with the Editing Plan): «Працюємо в REEL AI STUDIO V2: субтитри й план погоджуємо тут, у чаті, а першу версію ролика я покажу на вашій приватній сторінці «Перегляд ролика» — посилання надішлю, щойно версія буде готова.» If the page cannot be used, say instead which path is used and why.
2. **Before the first upload** — the consent question from «Consent» below, unless the person gave a standing yes.
3. **When the page is ready** — right after the upload and `state/video` are written, send the link and what to do there, for example:
   > ✅ Версія 1 готова. Відкрийте сторінку «Перегляд ролика»: <посилання>
   > Там можна: переглянути ролик; поставити на паузу й залишити коментар до цієї секунди; порівняти версії; змінити склейки й темп пауз; змінити виділені слова, колір і розмір субтитрів; додати вставку, перебивку чи перехід. Коли закінчите — натисніть «Застосувати правки». Готовий ролик надішлю сюди в чат після кнопки «Готово, надіслати ролик» (або напишіть «фінал»).

   After each new version: one line «Версія N вже на сторінці «Перегляд ролика»: <посилання>» plus what changed. Report the page as ready only after the publish and the `state/video`, `state/cuts`, `state/subtitles` and `state/pauses_list` writes succeeded (see «Page data for every version»).
4. **Always the link after a video change** — every message that reports a change to the video (a new version after «Застосувати правки» or a chat instruction, a changed subtitle style or look, inserts, effects, transitions, sounds, a re-render for any reason) includes the link to the REEL AI STUDIO page that already holds the updated version. No exceptions, even for a one-line reply or a reply in a comment thread on the page. Send it only after the upload and the `state/video` write succeeded; if they failed, say so instead of giving the link.

## Visible editing progress with percentages (mandatory)

The person cannot see the work behind the edit, so Claude shows it the whole time, in Ukrainian. The page carries the full picture; the chat stays short.

- **One source for the numbers:** `python3 VIDEO-EDITING-TOOLKIT/v2/v2_toolkit.py progress --step <prep|hook|look|editor|inserts|sound|build> --step-percent N [--now "<кілька слів>"] [--eta-min N] [--version N] [--skip <step>] [--frame <step>=/_blob/<id>] [--status working|waiting|done]`. It prints the `state/progress` doc for the page and the one-line chat status. The 7 steps and their weights in the overall percentage: Підготовка відео 20, Хук 5, Вигляд ролика 10, Редактор 10, Перебивки й ефекти 15, Звук 10, Збірка ролика 30. A step this reel does not need (for example no hook) goes to `--skip` and shows as «не потрібно».
- **On the page — the «Хід монтажу» card** above the player (ring with the percentage, «Готую → Монтую → Збираю», the 7 steps, minutes left). Write the doc to the page database as `state/progress` at the start of every step and, during a long command, at most about every 5 minutes (each write is a full Claude turn and costs the person's Usage; the page marks the card stale only after 10 minutes without a write). To make this visible for version 1 too, **publish the page before the first render starts** (with `state/source` if there is a cut to show) and tell the person in one line that the progress is on the page. When the version is in the player, write `--status done`: the card turns into «Версія N готова» and the whole page (player, comments, tabs) is there for the person's edits as before. To keep the page light, «Як користуватися» folds itself while a version is being made, and the «Версія N готова» line disappears when the person starts the video.
- **Stills of finished steps (optional, only after the subtitle approval):** when a step leaves something to see (hook, subtitle look, an insert), upload one frame of it as a page asset and pass it with `--frame`; the card shows them under «Що вже видно в ролику». Pass all frames of this version every time. A still is a frame of the approved work, never a way around the render lock.
- **In chat — one short line per step**, the one the command prints, e.g. «Монтаж 58 % · перебивки й ефекти · ~4 хв». Show the full list of the 7 steps (✓ готово, ✱ зараз, ○ далі) only twice: at the start of the edit and with the finished version. If the page cannot be used, fall back to the full list in chat after every step.
- Run long commands (transcription, render) in the background. Render percentage = seconds of the reel already rendered against its length; if that is not visible, elapsed time against the expected time, marked «≈» in `--now`.
- While waiting for the subtitle approval (or any other answer) use `--status waiting --now "чекаю на твоє погодження субтитрів"`: the percentage does not grow and the page says the edit is paused.
- **Honest numbers only:** `--status done` (100 %) only for a finished and checked MP4 that is already in the page player. If writing `state/progress` failed, say so in chat instead of pointing the person to the page.

## Subtitle style choice before the first version

The subtitle text and the style are approved in **chat**. The review page has no style choice and no live subtitle preview; it shows each version as rendered. Its «Субтитри» tab only collects small changes as one comment (see `subs` below): corrected subtitle text, other marked words, accent colour, size and letter case.

**Always show, never just describe.** After every subtitle text approval (the first one and every later one before a style is fixed) the next message carries a visual of the styles: the animated demo (step 2) or, if a video cannot be made or sent right now, a picture (a frame of the demo or `sheet.png` from step 3). A question about the style without a video or a picture attached is not allowed. If neither can be made (for example the editing tools are still installing: wait with `python3 scripts/cloud_prep.py wait`), say so in one line and send the visual as soon as it is ready instead of asking in words.

1. Ask about the style **right after the subtitle text is approved**, not before. Take the accent colour from the person's design system (`.user-profile/design-system.md`, the project's design system, or the one AI LAB finds for the Design canvas; say in one line where it came from). If there is none, say so and ask once for a colour or use gold with the person's yes. Fonts: the ready styles use their own fixed fonts (Inter, Great Vibes); say this in one line, never claim the person's fonts are used.
2. First show all styles **animated**: `python3 VIDEO-EDITING-TOOLKIT/v2/v2_toolkit.py style-demo --accent "#RRGGBB" --output job/style-demo.mp4` makes one short MP4 (about 7 s) with the four ready styles side by side on sample words, each signed with its Ukrainian name, moving as in a reel. Watch a frame of it yourself, then send it (SendUserFile; if the MP4 cannot be sent, send a PNG frame of it instead) with the styles numbered 1–4 and one question: which style.
3. Optionally, when the person wants to see it on their own video, run `v2_toolkit.py style-samples --input job/source.mp4 --plan job/edit-plan.json --approval job/subtitle-approval.json --subtitles job/approved_subtitles.json --transcript job/transcript.json --accent "#RRGGBB" --at <seconds> --length 5 --styles <chosen,…> --out-dir job/style-samples` (same render lock). It writes one 5-second MP4 and one frame per style, plus `sheet.png`.
4. When the person answers, put `subtitle_preset`, `accent`, `subtitle_scale` and `text_case` in the edit plan's `look` and name them in the Graphic Plan. A new style later is chosen in chat again; marks, colour, size and case can also come from the page's «Субтитри» tab.
5. When the approved subtitles have no marked words, say before the demo that a ready style then shows only thin lines; offer to mark words (gold = stressed by voice, script = emotional word) and get the marks approved as a subtitle change.

## Subtitle style from a reference

Full procedure, commands and limits: `references/from-reference.md` (open it before this work). Hard rules: copy only how the subtitles look and move, never the other creator's words or music (the text is always the person's approved transcript); legal fonts only (AI LAB library, Google Fonts OFL, or the person's own licensed file; otherwise the nearest legal font, named as a substitute); show it on the person's video only after the subtitle text approval and look at the frames yourself first; it goes into the reel only with the person's yes in chat; the reference, its frames and measurements stay in the gitignored `job/refs/`.

## Editing from a reference: cuts and rhythm, transitions, zooms, cutaways, effects

Measure → describe → reproduce (`ref-edit`, `ref-edit-plan`), as in `references/from-reference.md`. Never the other creator's footage, words or music, only how it is edited. Look at `events.png` before saying anything; tell the person what is and is not reproduced and the honest limits; the result is a proposal: never render it as final without the person's yes; insert slots stay empty until the person gives their own files.

## REEL AI STUDIO review page (primary review surface)

Layout, the page database (`review_comments`, `state/*`, `versions/*`, link previews), the «Застосувати правки» / «ФІНАЛ» cycle, «Що вирізано», job persistence and resume: `references/review-page.md` — open it before publishing the page or handling a page message («ВИПРАВ», «ФІНАЛ», «ПРЕВ'Ю ВСТАВКИ», «ПРИМІРКА ЕФЕКТІВ»). Hard rules:
- Template `assets/reel-ai-studio.html`; before each new version compare its `<meta name="reel-studio-template">` with the published page and republish from the template when older (data stays), telling the person in one line.
- **Page data for every version (required):** after every render that goes to the page run `v2_toolkit.py page-data` with the version's exact render inputs, upload the version (≤ 20 MiB) and `source-audio.m4a` (once per job), then write `state/video`, `versions/<n>`, `state/cuts`, `state/subtitles` and `state/pauses_list`. Report the version as ready only after these writes succeeded; otherwise say which part of the page will not work.
- One «Застосувати правки» = all `sent` comments in one render; set each comment `done` or `blocked` with a short reply. The MP4 goes to chat only after «Готово, надіслати ролик» / «фінал», with the Graphic Plan and the Sound Design Plan.
- Subtitle integrity: `subs.text` on «Застосувати правки» is the person's explicit approval of exactly that text (record it with `approve`); `subs.marks`, and any given-back cut («Повернути», «Змінити склейку») that brings back speech, need the changed lines shown and approved in chat before the render. Never change other text.
- Job persistence: after subtitle approval and every render write `job/state` with the files and their SHA-256 and read it back; on resume every hash must match or the approval is asked again. Never store the video itself there.

Consent: the page is a private Artifact of the person's own account, but uploading their video to it is still an upload. First read `.user-profile/working-preferences.md`: if it records a standing yes for uploads to the review page («Перегляд ролика: завантажувати без запитання»), do not ask — upload right away and say it in the same line as the link. Otherwise, before the first upload ask once in chat («Завантажити робочу копію відео на вашу приватну сторінку перегляду?»), record the answer in `.user-profile/session-log.md` (never in Git), and do not ask again for later versions of the same job. When the person says not to ask any more, write the standing yes into `.user-profile/working-preferences.md`.

### Pauses on the page («Темп» in the «Коментарі» tab)

Only silence between phrases changes: the voice is never sped up and no cut touches a phrase. After every version `pause-data` → `state/pauses_list`; on «Застосувати правки» with changed pauses `pause-apply`, fix every «УВАГА» line before rendering, put the change list (duration before → after) in the reply, and listen to every changed cut. Details: `references/review-page.md`.

## Inserts: B-roll, memes and pictures from the person's links

Commands, modes (`card`, `full`, `pip`), plan fields and limits: `references/inserts-effects-transitions.md`. Hard rules: only files and links the person gives, no stock search; before fetching a third-party clip ask whether it is theirs or they have permission, say that YouTube and TikTok terms generally forbid downloads by third-party tools and the responsibility is theirs, never call it legal; Instagram is not supported (ask for the file); no logins, cookies or bypassing blocks; record every source URL; show the **Inserts Plan** (`# | Час | Що показуємо | Джерело | Вигляд`) and render only after approval. Before every render run `check-words` (FAIL blocks the render) and after it `validate` with `--expected-duration`.

## Effects in V2

The page offers only interruptions (`circle`, `square`, `bg-only`) and transitions (`dip`, `dissolve`, `whip`, `iris`, `zoom`); everything else that works is chosen by Claude in chat with a one-line reason and removed on «прибери». **Read [EFFECTS-GUIDE_UA.md](EFFECTS-GUIDE_UA.md) before every Editing Plan.** Text only from the person's words, numbers only real ones; «Спліт» only after `matte` and its QA sheet checked by the person; the catalog lists only effects that work. Show one **Effects Plan** in chat and render only after approval; an effect never changes the approved subtitle text. Table, plan fields, placement, «Примірка» and the catalog: `references/inserts-effects-transitions.md`.

## Transitions in V2

Only on real cuts, at least 1 s apart, not on the first or last moments, never over an interruption or a full-screen insert; one or two per reel is usually enough. Page: `dip`, `dissolve`, `whip`, `iris`, `zoom`; chat only: `strip`, `slide`, `wipe`, `pixel`, `flash`, `j-cut`, `l-cut` (move only the picture change, never the voice; the render refuses them when the lips would not match). Table, durations and limits: `references/inserts-effects-transitions.md`.

## Look layer: subtitle styles, smooth zoom, colour, voice, whoosh/pop, safe zones

The `look` object, styles, fonts, colour, size, case, shade, zoom and the measured checks: `references/look-layer.md` — open it before the first render. Hard rules:
- Emphasis only from the approved file's gold/script marks; style, size, case and colour are display only and never touch the approval; a text change needs a new approval. Run `bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh` before the first render in a session.
- `voice_clean` only when the person asks for it in their own words for this job; never suggest it. Whoosh/pop are generated; no background music unless the person asked for it (then `music-pick`, see below).
- Every render with subtitles: subtitle fit is measured; what still fails at 70 % stops the render — tell the person and let them decide. Send `subtitle-sheet.png` with every delivered version. Open `review-sheet.png` yourself before uploading or sending any version and fix what you find. Fix `SAFE ZONE:` lines or tell the person before showing the version.
- Render command:
`v2_toolkit.py render --input … --plan … --approval … --subtitles … --transcript transcript.json --loudnorm --safe-zone-report job/qc/safe-zones.json --subtitle-fit-report job/qc/subtitle-fit.json --subtitle-sheet job/qc/subtitle-sheet.png --review-sheet job/qc/review-sheet.png --output …`
- Mention the look in the Graphic Plan and in the Sound Design Plan.

## Face tracking and automatic music

Open `references/face-and-music.md` before a render with zooms, effects or a horizontal take, and when the person asks for music. Run `face-track` and render with `--face-track` (zooms about the face, 9:16 reframing, subtitles off the face); look at `face-track.png` yourself. Music only when the person asked in this reel: `music-pick` — Instagram library first (Buffer `search_instagram_audio` is search only), or the person's own licensed tracks, ducked under the voice.

## Sound library and rules «коли який звук»

The AI LAB library (184 sounds, the course owner's recordings) and the approved table «коли який звук» (which group for which moment, levels; changed only with the owner): `references/sound.md` — open it before every Sound Design Plan. Before the first render with sounds in a session run `sfx_library.py list` (and `setup` if a group shows 0). Rules, checked by every render: one sound per 2.5 s at most; never inside a word the voice emphasised; one `bass-drop` per video; `glitch` + `glass` + `fail` at most two together; the same file never twice in a row; the voice stays primary; no background music; «без звуків» when the video needs none. `rule_ok` only when the person explicitly approved breaking a rule. Library sounds and `look.sfx` are not used together. Show the **Sound Design Plan** (`# | Час | Подія в кадрі | Звук | Гучність`) and render only after approval; the subtitle lock comes first.

### Extra sounds: Openverse, earshot, uisfx

When the library has no fitting sound, or the person asks, use the `extra-sfx` Skill; every rule above applies. In the first Sound Design Plan of a person's first video say once that this is possible. Write the source after each sound; CC BY only when no CC0 fits and the person agrees to credit the author. Details: `references/sound.md`.

## Reel cover in Design

The review page has no cover block. Right after the final MP4 is in chat, offer once: «Зробимо обкладинку для цього рілса в Design?». On yes:
- Make it on the Design canvas following `03-CAROUSEL-STUDIO/DESIGN-CANVAS-WORKFLOW_UA.md`: the person's own design system found automatically, one canvas «Обкладинка «<тема>»», one 1080×1920 layout, everything important inside the profile-grid crop (3:4, y 240–1680) and clear of the Reels button zones; only approved text; the background is a frame of the final video (take it with FFmpeg from the final MP4) or the person's own photo.
- Edits happen on the canvas. When the person approves, export the PNG.
- As the reel's first frames only on request: run V1 `video_toolkit.py cover-approve` on that exact exported PNG after the person's explicit approval, then render with `--cover-approval` (the cover must not hide the first approved subtitle). Never publish.
- V1 Cover Studio in chat (`video_toolkit.py cover`) stays the fallback when Design cannot be used. `v2_toolkit.py cover-spec` and `v2/cover.py` remain for old jobs whose page still has the cover block.

## Artifact boundary

- Artifact is only a visual review and comment-collection surface.
- Artifact is not the rendering engine, file store, or a standalone nonlinear editor.
- Do not claim that video playback, timestamped commenting, or transfer of Artifact comments into the editing workflow works until each capability has been tested in the actual Claude environment.
- If a required Artifact capability is unavailable, state the limitation and use a timestamped feedback list in the current chat as the fallback.
- Do not introduce a separate application, external review service, or additional user-facing tool beyond the review page.

## Usage-efficiency rules

- Analyse once; reuse cached outputs while their source dependencies remain unchanged.
- Write `state/progress` only at step changes and at most about every 5 minutes inside a long command; do not poll a running render more often than that.
- Open the files in `references/` only for the stage at hand.
- Collect and batch feedback before applying edits.
- Avoid repeated full renders. Prefer one consolidated render after the person has finished commenting.
- Track changed inputs and invalidate only outputs that depend on those inputs.
- Keep technical implementation details out of the person's normal editing experience.
- Do not sacrifice subtitle approval, visual quality, audio quality or technical QC merely to reduce Usage.

## First version quality and fast review rounds

- **The first version already avoids the most common review fixes:** pauses between phrases of about 0.3 s at most; no doubled sounds or words and no clipped syllables at cuts; no kept piece without voice between two cuts (a few such frames look like a «doubled frame» to the person); captions and plates never cover the face; on-screen words appear in sync with the voice, each on its own word, never ahead of it. Personal accents (light flashes on cuts, demo tiles, own colours) come from the person's approved profile and style, not from these defaults.
- **Automatic check before every render (seconds):** the audio level around every cut (remove voiceless slivers, clipped word starts and ends, doubled syllables), the pauses, `check-words`, and whether captions overlap the face on frames that carry captions (face detection on sample frames). Fix every finding before rendering, not after the person finds it.
- **Draft cut before effects:** when a review round changes cuts or pauses, first put a plain version with the approved subtitles only (no graphics) on the review page so the person approves the rhythm; render the full graphics once, after that. The subtitle approval lock applies unchanged.
- **Re-render only the changed part:** when an edit is local and does not shift the timing of the rest of the reel, re-render only from the nearest cut before it to the nearest cut after it and splice that piece into the previous version; check both seams (picture and sound) like any cut. A full render is needed only when cuts, timing or subtitles shift later in the reel, and for the final version.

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
