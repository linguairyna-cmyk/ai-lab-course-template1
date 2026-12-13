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
- **On the page — the «Хід монтажу» card** above the player (ring with the percentage, «Готую → Монтую → Збираю», the 7 steps, minutes left). Write the doc to the page database as `state/progress` at the start of every step and about every 30 s during long commands. To make this visible for version 1 too, **publish the page before the first render starts** (with `state/source` if there is a cut to show) and tell the person in one line that the progress is on the page. When the version is in the player, write `--status done`: the card turns into «Версія N готова» and the whole page (player, comments, tabs) is there for the person's edits as before. To keep the page light, «Як користуватися» folds itself while a version is being made, and the «Версія N готова» line disappears when the person starts the video.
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

The person can copy the subtitles of any reference **exactly**: look (font, size, colours, outline, shadow, plate, place) and motion (appearance, offset, scale, turn, word by word, exit). Never the other creator's words or music: the subtitle text always comes from the person's approved transcript. Fonts only legal ones: the AI LAB library, Google Fonts (OFL) or the person's own licensed font file; a paid or brand font without the person's file gets the nearest legal one, named as a substitute.

1. Set `status: working`. Get the reference as a video (Drive link or screen recording, same intake rules as references; Instagram only as a screen recording). A screenshot gives the look only, no motion: then measure the look from it the same way (`ref-look` takes a frame of any video; for a picture, turn it into a one-second video with FFmpeg in the job folder).
2. Measure and match with `ref-look`, `ref-motion` and check with `ref-compare`, as in step 4a of `.claude/skills/video-studio/references/style-from-references.md` (commands, files, limits). Look at `fonts.png` and the frames yourself before you show anything.
3. Show it on the person's video (`style-samples --styles custom --custom <look-with-motion.json>`, only after the subtitle text approval) next to the reference frames (`compare.png`), with the measured numbers in words and an honest list of what will differ (gradients or textures inside letters, handwriting reveal, text behind the person, rounded plate corners, per-letter curves, 3D turns; accuracy about one frame and 1–2 px).
4. It goes into the reel only with the person's yes in chat: `look.subtitle_preset: custom` and `look.custom` = the approved JSON; the reference fonts and colours replace the design system for these subtitles only after that yes. Offer once to save it as their style (`my_styles`). The reference itself, its frames and measurements stay in the gitignored `job/refs/` and never go into the reel or into Git.

## Editing from a reference: cuts and rhythm, transitions, zooms, cutaways, effects

Same approach as the subtitles: **measure → structured description → reproduce**. Code: `VIDEO-EDITING-TOOLKIT/v2/ref_edit.py` (numpy + Pillow + FFmpeg). Never the other creator's footage, words or music: only *how* it is edited.

1. Set `status: working`. Get the reference as a video (same intake rules). Measure:
   `python3 VIDEO-EDITING-TOOLKIT/v2/v2_toolkit.py ref-edit --input job/refs/ref-01.mp4 --out-dir job/refs/ref-01-edit` (whole video up to 180 s; longer: `--start/--duration`).
   It writes `edit.json` (every shot, transition, zoom, cutaway and effect with times), `recipe.json` (the style in numbers) and `events.png` (frames before/during/after every event). **Look at `events.png` row by row before you say anything**; a wrong label is fixed in words, not hidden.
   - **Cuts and rhythm:** shots, average/median/shortest/longest shot, cuts per 10 s, shots in the first 3 s, average shot by thirds, pace (fast < 1.5 s, medium < 3.5 s, calm). Hard cuts from a colour jump or a picture-difference spike (so a punch-in on the same background is found); soft transitions by a run of changes that adds up to a new shot.
   - **Transitions:** `cut`, `dissolve`, `dip` (to black), `flash` (to white), `whip` (direction), `zoom` (blurred punch through the cut), `iris`, `wipe` (direction), `blur`, each with its length.
   - **Zooms:** at a cut on the same scene `jump_zoom_in/out` (factor and centre) or `jump_cut`; inside a shot smooth `push_in`/`pull_out` (from, to, length, eased or linear) and slow drifts.
   - **Cutaways:** every shot is `speaker` (the main scene by colour), `insert` (B-roll) or `framed` (picture on a flat colour background: `circle`, `square`, `pip`, `card`, with the background colour).
   - **Effects:** brightness, contrast, saturation, warmth; black & white, vignette, grain, shake, single flash frames, freeze frames inside a moving shot, letterbox bars, blurred shots.
2. Tell the person in plain Ukrainian what was found (from the printed lines), by the five shelves, with what the studio reproduces and what it does not (`not_reproduced`).
3. Reproduce on the person's video (after their cut plan exists):
   `v2_toolkit.py ref-edit-plan --recipe job/refs/ref-01-edit/recipe.json --input job/source.mp4 --plan job/edit-plan.json --transcript job/transcript.json --output job/edit-plan-ref.json`
   It keeps the person's cuts and places changes about every average reference shot, on the person's cuts and phrase ends (gaps between words when needed), in the reference's proportions: transitions of the measured types and lengths **only on real cuts** (`duration`), zoom steps at the measured levels (`smooth_zoom: false`) or smooth pushes with the measured `ramp`, `circle`/`square` with the measured background colour, and **insert slots** (`ref_edit.insert_slots`: times and mode) that need the person's own photos or videos. The colour is moved **half-way** toward the reference and clamped (a reference's colour depends on its content too). Everything is checked with the render's own rules; what does not fit is listed in `ref_edit.left_out`.
4. Show it as a proposal (Editing Plan + a render or `effect-previews`), never render it as final without the person's yes. Insert slots stay empty until the person gives files. «Прибери X» removes it.

**Limits (say them honestly):** measured on frames 108 px wide, about one frame in time; a moving camera can look like a soft transition or a zoom, dark rooms like a vignette, a noisy camera like grain; cutaways are found by colour, so B-roll shot in the same room counts as the speaker; picture-in-picture over a moving picture is not found; sound is not analysed. Not reproduced: wipe (played as `whip`), blur transition (played as `dissolve`), shake, freeze frames, letterbox, blurred shots, slow drift through every shot (offered, not added). Verified: synthetic videos only (every transition type, jump zoom, smooth push, flash frame, circle) and a test render of a proposed plan; not yet on a real reference.

## REEL AI STUDIO review page (primary review surface)

Template: `assets/reel-ai-studio.html` (next to this file). Layout: stages «Правки → Фінал» on top, under them the «Хід монтажу» card while a version is being made (subtitles and their style are settled in chat before); on the left the player and one action card («Застосувати правки (N)», «Готово, надіслати ролик»); on the right four tabs: «Коментарі» («Що вирізано: паузи й склейки» on top, then the comment form and the list), «Субтитри» (the approved subtitle words to tap and mark «кольором і жирним» = gold or «рукописом» = script or back to normal, plus accent colour, size and letter case, saved with «Додати до правок» as one comment), «Ефекти» («Додати ефект» at the current moment: «Додати вставку»; an interruption or a transition is added with «Додати» next to it in «Усі перебивки й переходи» or next to a sample from «Приміряти на моєму відео», which opens the fields of that effect only), «Картинка і звук». When you tell the person where something is, name the tab. Artifact title «REEL AI STUDIO», page heading «Перегляд ролика». Capabilities: `assets`, `comments`, `db`, `user`. Light theme: light-grey background, white cards, graphite buttons, gold accents.

Data in the page database:
- `review_comments/<id>`: `{t, text, status: new|sent|done|blocked, reply?, createdAt, by}`; `t` is final-timeline seconds or `null` for a general comment.
  Optional `insert: {url, mode: card|full|pip, box?: {x, y, w, h}}` comes from the page's «Додати вставку» block: fetch the link with `v2_toolkit.py fetch`, place it from `t` for about 2 s unless the comment says otherwise, add it to the Inserts Plan, and get the plan approved in chat before rendering. `text` may be empty when `insert` is set. When the person added a file instead of a link, `insert` also has `asset` (32-hex id), `name` and `type`, and `url` is `/_blob/<id>`: download it with the Artifact tool (`action: "read"`, the page url, `path: <asset id>`) instead of `fetch`, keep it in the gitignored job folder, and never commit it. The page shows a file in the frame picker at once; a link previews only when the browser may load it (the artifact sandbox blocks most other sites), otherwise the page offers «Показати прев'ю».

**Link previews (`insert_previews/<key>`).** The artifact sandbox blocks media from other sites (Vlipsy, Giphy, Instagram…), so «Показати прев'ю» writes `{url, status: requested}` and wakes Claude with a message starting «ПРЕВ'Ю ВСТАВКИ». Then, without waiting for «Застосувати правки»: set `status: working`; run `v2_toolkit.py fetch --url <url> --out-dir VIDEO-EDITING-TOOLKIT/job/inserts --name <key>` (page links resolve through `og:video`/`og:image`, social links through yt-dlp); upload the file to the page's asset store (Artifact publish with `url`, `file_path`, `asset: true`); write `{status: done, asset: <id>, type: <mime>, url}` to the same doc. On failure write `status: blocked` and a short Ukrainian `reply`. Only fetch the link the person pasted; this is a preview, not approval of the insert, and the file stays in the gitignored job folder. When the comment is saved, `insert.asset` points to that same file, so «Застосувати правки» reuses it instead of downloading again.
- `state/video`: `{url: "/_blob/<id>", version, note}`; the player always shows this version. An older `clean` field is ignored: the page has no subtitle preview.
  Optional `effect` comes from «Додати» next to an effect in the «Ефекти» tab: an interruption `{type: circle|square|bg-only, duration, text?, color?}` starts at `t` and lasts `duration` seconds; a transition `{type: dip|dissolve|whip|iris|zoom}` goes on the cut nearest to `t` (the page offers the cuts as chips from `state/cuts`). Add it to the Effects Plan and get the plan approved in chat before rendering (see «Effects in V2» and «Transitions in V2»).
- `state/fix`: `{status: requested|working|done|blocked, message?}`.
- `state/progress`: `{status: working|waiting|done, version?, percent, step, step_percent, now, eta_min?, skipped, frames: [{step, url}], updatedAt}` from `v2_toolkit.py progress` (see «Visible editing progress»); the page shows it as the «Хід монтажу» card and never writes it. If `updatedAt` is older than 10 minutes while `working`, the card tells the person to ask in chat.
- `state/final`: `{status: requested|done|blocked, version, message?}`.
- `state/look`: `{subtitle_preset, text_case, subtitle_scale, accent, shade, shade_strength, brightness, contrast, voice_clean, sfx, status: new|sent|done, applied}` from the page's «Вигляд» card (see «Look layer» below). `status: new` enables «Застосувати правки» even with no comments; on «Застосувати правки» the page sets `sent`. After the render, write `status: done` and `applied` = the values actually rendered, so the page preview stays relative to the current version.
- `versions/<n>`: `{url, version, note}` for every version shown on the page, so «Порівняти версії» can play an earlier version next to the current one. Write it together with `state/video` for each version; the page also records the version it shows if the doc is missing. Never delete these docs while the job is open.
- `state/pauses_list`: the output of `v2_toolkit.py pause-data` for the current version (see «Pauses on the page»). Without it the «Темп» block in «Коментарі» only says the list comes with a version.
- `state/pauses`: `{pace: keep|airier|tighter, restore: [ids], remove: [ids], status: new|sent|done, basedOn}` from the «Темп» block in «Коментарі»; `basedOn` is the `cuts_key` of the list the person saw. `status: new` enables «Застосувати правки»; on «Застосувати правки» the page sets `sent`.
- `state/cuts`: `{points, removed}`. `points` are the cuts on the reel's timeline (chips for transitions); `removed` is the page's «Що вирізано» list in the «Коментарі» tab: `{at, start, end, length, reason: pause|take|mistake|filler|repeat|other (joined with +), words?}` for every cut of the current version. Keep `reason` on every cut in the edit plan so the page can name it. `audio` is `/_blob/<id>` of `source-audio.m4a` from `page-data` (the source's sound before any cut, mono 64 kbps; upload it once per job and reuse the url): with it, «Повернути трохи» plays the source around a cut so the person hears the given-back part before saving. Without it the page says the change will be heard in the next version.
- A comment with `subs: {marks?: {"<segment>:<word>": "gold"|"script"|"normal"}, accent?, subtitle_scale?, text_case?}` comes from the «Субтитри» tab (`t: null`). Keys use the indexes of the approved subtitles file, as `word_styles`. `accent`, `subtitle_scale` and `text_case` are display only: put them in the plan's `look`. `marks` change the approved subtitles (in a library style they decide the bold line, the plate and the script word), so before the render show the changed lines in chat with the new marks and get an explicit approval; record it with `approve` as for any subtitle change. The text changes only through `subs.text`:
- `subs.text: {"<segment>": "new text"}` comes from the «Текст субтитрів» block of the «Субтитри» tab (the comment's `text` lists «було → стало»). «Застосувати правки» with such a comment is the person's **explicit approval of exactly this text version**: replace the words of those segments in the approved subtitles (spread the segment's word timings over the new words inside the same segment; marks of a changed line are dropped), record it with `approve --confirm-user-approval --approval-source video_studio_ui`, show the changed lines in the reply under the «Застосувати правки» thread, then render. Change nothing else in the text. If a line cannot be matched to the speech (for example a new word that is not said), do not render: say so in chat and ask.
- A comment with `cut: true` («Прибери паузу тут») comes from «✂ Прибрати паузу тут» in «Що вирізано»: find the silence nearest to `t` on the reel timeline (map it to source seconds) with the same rules as `suggest-cuts` (between phrases only, keep 0.15 s on each side, never inside a word or an approved subtitle segment) and add it to the plan's cuts with `reason: pause`. If there is no such silence within about a second, do not cut: reply under the comment with what is there instead.
- A comment with `adjust: {at, back_start, back_end}` (and `restore: {start, end, back_start, back_end}` when the page knew the cut's source times) comes from «Змінити склейку» in «Що вирізано: паузи й склейки»: the person chose to give back (too much cut, a missing word) or to cut more, how much (0.1, 0.3, 0.6 or 1 s) and on which side (both, before the cut, after the cut). Positive values give seconds back, negative values cut that much more. Change that cut in the plan from `[start, end]` to `[start + back_start, end - back_end]` (seconds of the source); with only `adjust` (an old version without `removed`), find the cut at `at` on the reel timeline first. Do not move anything else. Cutting more never goes inside a word or an approved subtitle segment: if it would, cut only up to the word and say so under the comment. If the given-back part holds speech (a whole word or the end of one), show the subtitle text for that place in chat and get it approved before the render, as below; the existing approval holds only if the subtitle text and segmentation stay the same and the render lock check passes; otherwise ask for approval again. Show the person the new cut boundaries in the plan for the version.
- A comment with `restore: {start, end}` comes from «Повернути все» in «Що вирізано»: on «Застосувати правки» take that piece (source seconds) out of the plan's cuts. If it holds speech, the subtitles change: show the new subtitle text for that place in chat and get it approved before the render, as for any subtitle change. A pause comes back without a new approval only when it holds no words.

**Page data for every version (required).** «Що вирізано» needs the cuts and the source sound. After every render that goes to the page (version 1, every «Застосувати правки», every chat change) run one command, with the same plan, approval, subtitles, transcript, `--config` and `--loudnorm` as the version's render:

`python3 VIDEO-EDITING-TOOLKIT/v2/v2_toolkit.py page-data --input job/source.mp4 --plan job/edit-plan.json --approval job/subtitle-approval.json --subtitles job/approved_subtitles.json --transcript job/transcript.json --version N --out-dir job/page-N`

It writes `cuts.json`, `source-audio.m4a`, `subtitles.json` and `page-data.json` (also `clean.mp4` and `styles.json`, which the page no longer uses). Upload the version and `source-audio.m4a` (once per job; add its url to `cuts.json` as `audio`) as assets, then write `state/video {url, version, note}`, `state/cuts` from `cuts.json`, **`state/subtitles` from `subtitles.json`** (the approved subtitles of this version, as `preview-data` makes them; without it the «Слова й колір субтитрів» block stays empty) and `state/pauses_list` from `pause-data` (see «Pauses on the page»). Write all of them with every version, version 1 included. Report the version as ready on the page only after these writes succeeded; if one failed, say which part of the page will not work.

**The page is always the current template.** Pages made earlier can lack newer blocks (for example the four ready subtitle styles). Before writing each new version, read the page and compare its `<meta name="reel-studio-template">` with the one in `assets/reel-ai-studio.html`; if it is missing or older, republish the page from the template under the same artifact (the page database, comments and versions stay) and tell the person in one line that the page was updated.

### Pauses on the page («Темп» in the «Коментарі» tab)

The person sets how dense the reel sounds without knowing seconds or silence thresholds. Code: `VIDEO-EDITING-TOOLKIT/v2/pauses.py`, used by two `v2_toolkit.py` commands. Only silence changes: the voice is never sped up, and no cut ever touches a phrase.

1. **After every version** (with `cut-points` and `preview-data`): `v2_toolkit.py pause-data --input job/source.mp4 --plan <plan of this version> --subtitles <approved> --output job/pauses.json` (`--transcript` only for a job approved without subtitles). Write the file to the page as `state/pauses_list`. It lists the cut pauses (`removed`, `kind: pause`; `kind: other` are removed takes and stutters, which the page does not offer to give back), the pauses still in the video between phrases from 0.3 s (`kept`), on the output timeline, and estimates for the two paces.
2. **The person** picks «Більше повітря» (each cut pause gives back 0.15 s on each side; a short one comes back whole), «Як зараз» or «Щільніше» (every remaining pause between phrases from 0.3 s is cut), and may give back or cut single pauses. Tapping the time plays the place from 1.5 s before.
3. **On «Застосувати правки»** (the message has a line «Паузи змінено (state/pauses)…»): save `state/pauses` as `job/pause-choice.json` and run `v2_toolkit.py pause-apply --input job/source.mp4 --plan <plan> --pause-data job/pauses.json --choice job/pause-choice.json --subtitles <approved> --output job/edit-plan.json`. It refuses when the list was made for other cuts (`basedOn` ≠ `cuts_key`: run `pause-data` again and ask the person to check the block), when a cut would touch a phrase, or when a take or stutter cut is asked back. It moves inserts, effects, transitions, sounds, titles and overlays so they stay on the same spoken moment, and prints the change list; lines with «УВАГА» (an item that almost vanished, a transition left without a cut) must be fixed in the plan before rendering.
4. Put the printed change list (duration before → after) in the reply under the «Застосувати правки» thread together with the other edits, then render as usual: the subtitle text and segmentation do not change, so the subtitle approval stays valid and the render lock checks it as always. After the render run `pause-data`, `cut-points`, `preview-data` and `style-preview` again, write `state/pauses_list`, `state/cuts`, `state/subtitles`, `state/styles`, and set `state/pauses` to `{pace: keep, restore: [], remove: [], status: done}`.
5. Pauses are found by sound (FFmpeg silencedetect): quiet speech can look like silence. Listen to every changed cut in the new version before reporting it.

Verified: synthetic tests (pause lists, paces, give back and cut, moving plan items, refusals, the CLI on a synthetic tone with gaps) and the block in a local headless browser with a mocked page database. Not yet verified: a real participant video, the block inside the Claude host, a phone.

Cycle:
1. Publish the page for the job, upload the rendered MP4 (at most 20 MiB) as an asset, write `state/video`, then the page data above.
2. The person comments and presses «Застосувати правки»: the page sends a comment to Claude starting with «ВИПРАВ» and sets `state/fix` to `requested`.
3. On wake: set `state/fix` to `working`, read all `sent` comments, apply them in one render (subtitle text changes need new approval in chat first), upload the new version, write `state/video` with the next version, set each comment `done` (or `blocked`) with a short `reply`, set `state/fix` to `done`, reply and resolve the comment thread. Do not send the MP4 to chat.
4. The person presses «Готово, надіслати ролик» (enabled only when no comments are pending and no fix is running): the page sends «ФІНАЛ … (версія N)» and sets `state/final` to `requested`.
5. On wake: send the MP4 of version N plus the four-column Graphic Plan and the Sound Design Plan in chat, set `state/final` to `done`, reply and resolve the thread.

Job persistence (so a new session can continue). The cloud session's files disappear when the session is reclaimed. After subtitle approval and after every render, write `job/state` in the page database with:
- `source`: `{driveFileId, sha256, bytes}`;
- `currentVersion`, `versionNote`, `subtitleStatus`, `render` (the exact render recipe: toolkit command, `--config` if any, loudness settings);
- `files`: the exact text of `approved_subtitles.json`, `subtitle-approval.json`, `edit-plan.json`, `video-metadata.json`, any job-local renderer config and the Graphic and Sound Plan;
- `sha256`: SHA-256 of each stored file.

Read it back and check every SHA before telling the person it is saved. Never store the video itself there (it is already in Drive and in the page assets).

Resume in a new session (the person writes «продовж монтаж» with the page link): read `job/state`, download the source from Drive by `driveFileId` and check its SHA-256, restore the files byte for byte and check their SHA-256. If every hash matches, the person's recorded subtitle approval still holds and the render lock passes unchanged; if any hash differs, stop and ask for approval again. Then read pending comments and continue from `currentVersion`. The page buttons may keep waking only the old session: after resuming, republish the page from the new session (or watch it with ArtifactComments) and confirm with the person that «Застосувати правки» reaches it before relying on the buttons.

Verified in the real host: one full «Застосувати правки» cycle; writing `job/state` and reading it back with matching hashes. Not yet verified: an actual resume in a new session, the «Готово, надіслати ролик» button, phone playback.

Consent: the page is a private Artifact of the person's own account, but uploading their video to it is still an upload. First read `.user-profile/working-preferences.md`: if it records a standing yes for uploads to the review page («Перегляд ролика: завантажувати без запитання»), do not ask — upload right away and say it in the same line as the link. Otherwise, before the first upload ask once in chat («Завантажити робочу копію відео на вашу приватну сторінку перегляду?»), record the answer in `.user-profile/session-log.md` (never in Git), and do not ask again for later versions of the same job. When the person says not to ask any more, write the standing yes into `.user-profile/working-preferences.md`.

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

**Who chooses what.** The page shows only some **interruptions** (`circle`, `square`, `bg-only`) and **transitions** (`dip`, `dissolve`, `whip`, `iris`, `zoom`): the person sees, tries and adds them. **Everything else works but is chosen in chat** — text effects and the checklist (`typewriter`, `punch`, `marker`, `word-swap`, `checklist`), `split`, `strip`, `slide`, `wipe`, `pixel`, `flash` and the V1 matte effects: Claude decides whether one fits, puts it in the Editing Plan with the reason in one line, and removes it when the person says «прибери». No more than the moments in the speech justify; none is better than a forced one. **When to use which: [EFFECTS-GUIDE_UA.md](EFFECTS-GUIDE_UA.md)** — read it before every Editing Plan. When the person chose the «Монтаж під голос» style (or says «як у шаблоні»), also follow [STYLE-PRESET-VOICE-LED_UA.md](../../../08-VIDEO-STUDIO/STYLE-PRESET-VOICE-LED_UA.md): its section 6 maps each technique to these effects (`smooth_zoom: false` for jump zooms, `punch`/`marker` for plates, `typewriter`, `bg-only`, `strip`/`whip`) and marks what the studio cannot do.

Code: `VIDEO-EDITING-TOOLKIT/v2/effects.py`, used by `v2_toolkit.py render` through an optional `effects` list in the edit plan; times are on the **final (post-cut) timeline**, like inserts, so effects go into the same render as cuts, inserts, look and subtitles. FFmpeg and libass only, no person matte.

| id | Name | Plan fields | On screen |
|---|---|---|---|
| `checklist` | Чекліст | `items` (1–5, ≤24 chars) | `items × 0.35 + 0.8` to 10 s |
| `typewriter` | Машинка | `text` (≤28) | 1–6 s, long enough to type |
| `punch` | Удар | `text` (≤14) | 0.6–4 s |
| `marker` | Маркер | `text` (≤24) | 1–6 s |
| `word-swap` | Зміна слова | `text`, `text2` (≤18 each) | 1.2–6 s |
| `circle` | Кружечок на фоні | `color` `#RRGGBB` | 1–6 s |
| `square` | Квадрат на фоні | `color` | 1–6 s |
| `bg-only` | Тільки фон | `text` (≤24), `color` | 1.2–6 s |
| `split` | Спліт: ви й вставка | `path` (image/video), `side` `right|left` (where the speaker stands), `color` | 1.5–6 s |

```json
"effects": [{"type": "punch", "start": 2.0, "end": 3.2, "text": "90%", "position": "auto|top|lower"},
            {"type": "circle", "start": 5.0, "end": 7.0, "color": "#F2F2F2"}]
```

- **Rules.** Text only from the person's words; numbers only real ones. Effects never overlap each other or a card/pip insert; `circle`, `square` and `bg-only` also never overlap a full-screen insert and must stay inside one continuous take (no cut inside). Text colour of `punch` and `word-swap` is the look's accent; fonts are Inter from `v2/setup_fonts.sh` (the render refuses when they are missing). Layer order: inserts → effects → titles → subtitles.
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

Optional `"duration"` (0.12–1.2 s, the whole transition) replaces the default window, e.g. the length measured in a reference by `ref-edit`: `{"type": "dissolve", "at": 4.2, "duration": 0.5}`.

- **Rules.** Transitions only on cuts, at least 1 s apart, not on the first or last moments; `dissolve`, `iris`, `wipe`, `pixel`, `whip`, `strip` and `slide` need a little source footage past the cut (the render refuses otherwise and names another transition). A transition never overlaps an interruption or a full-screen insert. Use them for a change of thought, not on every cut: one or two per reel is usually enough.
- **Cuts for the page.** After each version run `v2_toolkit.py cut-points --input job/source.mp4 --plan <plan> --transcript job/transcript.json --output job/cuts.json` (`page-data` does it for you) and write the result to the page as `state/cuts {points: [...]}`: the page shows them as chips in the add form when a transition is chosen.
- **Known limit.** The overlays of `dissolve`, `whip`, `iris`, `strip`, `slide`, `wipe` and `pixel` read the source again without the smooth zoom, so during those few frames the zoom level can differ slightly from the main picture: check by eye.

Verified: synthetic tests only (validation, cuts mapping, face-slot choice with a fake detector, renders where each effect and transition shows inside its window — the dip goes dark on the cut, the film band of «Проїзд стрічкою» shows mid-way, «Спліт» with a synthetic matte — proposals from a sample transcript, preview samples, cut points) and the page blocks in a local headless browser with a mocked page database. Not yet verified: a real participant video (and the real MODNet matte inside «Спліт»), the face check with the real detector, the page inside the Claude host, playback of the sample tiles on a phone.

## Look layer: subtitle styles, smooth zoom, colour, voice, whoosh/pop, safe zones

Code: `VIDEO-EDITING-TOOLKIT/v2/look.py`, used by `v2_toolkit.py render` through an optional `look` object in the edit plan:

```json
"look": {"subtitle_preset": "editorial|karaoke|label|custom|case|type_script|stack|label_explain",
         "text_case": "as_approved|lower", "subtitle_scale": 1.0,
         "accent": "gold|red|white|#RRGGBB", "shade": "none|bottom|both", "shade_strength": 0.5,
         "brightness": 1.0, "contrast": 1.0, "voice_clean": false, "sfx": false, "smooth_zoom": true,
         "saturation": 1.0, "warmth": 0.0, "vignette": 0.0, "grain": 0.0,
         "custom": {"font": "sans|serif|script|<library key>", "weight": 300|600|900, "color": "#RRGGBB",
                    "accent_mode": "color|bigger|caps|serif", "outline": 0|1|2, "shadow": true,
                    "plate": "none|line", "plate_color": "#RRGGBB", "plate_opacity": 0.6,
                    "position": "low|middle|high", "align": "center|left", "highlight": false},
         "word_styles": {"<segment>:<word>": {"color": "accent|text|#RRGGBB", "size": 1.3|1.6,
                         "font": "sans|serif|script|<library key>", "upper": true, "bold": true}}}
```

- **Grade from a reference** (`saturation` 0 = black & white … 2, `warmth` −1 cool … 1 warm, `vignette` 0–1, `grain` 0–1): usually set by `ref-edit-plan`, chat only; the review page does not preview them. Saturation and warmth also apply to inserts and transitions; vignette and grain go over the picture, under text and subtitles. Grain makes the file much bigger (noise does not compress): keep it low. A zoom event may carry `"ramp"` (seconds): the push starts at the event start and lasts the ramp (smooth zoom only).
- **Subtitle styles** (three, default `editorial`): `editorial` «Журнал» (normal words Inter Light, accent words Inter Display Black in the accent colour, script words PT Serif Bold Italic), `karaoke` «Слово за словом» (current word in the accent colour and slightly larger), `label` «Заголовок на плашці» (accent words as a heading on a plate in the accent colour). The other earlier styles and the V1 `classic` look are removed from V2; the render refuses unknown names. Emphasis comes only from the approved file's gold/script parts; never add emphasis that was not approved. Word timing comes from `--transcript` (word timestamps) when the words match one to one, otherwise it is estimated by word length. Changing the style never changes the approved text, so the subtitle approval stays valid; a text change still needs new approval. Before the first render in a new session run `bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh`; the render refuses `editorial`/`label` when a font is missing (libass would substitute silently).
- **Fonts.** Besides `sans` (Inter), `serif` (PT Serif) and `script` (Great Vibes), `custom.font` and `word_styles.*.font` take any key of the AI LAB font library (`VIDEO-EDITING-TOOLKIT/fonts/font-library.json`: montserrat, manrope, onest, playfair, lora, cormorant, unbounded, oswald, fira, caveat, marck, pacifico; all with і ї є ґ, OFL). Weight 300/600/900 maps to the nearest weight the font has; one-weight fonts hide the weight row on the page. `v2/setup_fonts.sh` installs them; render refuses a missing font. Participant guide: `00-START-HERE/FONT-LIBRARY_UA.md`.
- **The review page has no subtitle controls.** Every look setting below (style, «Свій вигляд», single words, size, case, accent) is agreed in chat and written to the edit plan's `look`; an older `state/look` on a page is only read by the render as before. The render still accepts `editorial`, `karaoke` and `label` when the person asks for one in chat.
- **Library styles** (`case` «Кейс», `type_script` «Друк і рукопис», `stack` «Стос», `label_explain` «Мітка й пояснення»; spec `08-VIDEO-STUDIO/SUBTITLE-STYLE-LIBRARY_UA.md`, code `v2/library_styles.py`). One layout feeds both the render and the picker page: groups of 1–5 words by the approved gold/script marks, each line appears on its first word and stays, up to 4 lines left-aligned with the bottom at 1420 px (above the caption zone), the block disappears at once at the end of the subtitle. Timed motions: «Кейс» plate slides in from the left; «Друк і рукопис» letters typed 50 ms apart, handwritten word wiped in; «Стос» first line slides with a fade, thin lines rise; «Мітка й пояснення» label rises from under a mask, explanation shifts up, plate unfolds right to left. Fonts are fixed (Inter Light/SemiBold/Display Black, Great Vibes); colours are white text plus `accent` (gold, red, white or the person's own hex from their design system); «Стос» is white only. **Not drawn yet:** the library's «Акценти» section, single-word changes (`word_styles`; the render prints a WARNING — tell the person), `custom` settings, `subtitle_scale` affects sizes only. Checked only on synthetic clips.
- **«Свій вигляд»** (`subtitle_preset: custom`, built in the page constructor): font family and weight, text colour, how approved accent words stand out (colour only, bigger, capitals or PT Serif italic), outline and shadow or a plate behind the text (colour and density), position (low/middle/high) and alignment, and optional highlighting of the word being spoken. `custom` is read only when the preset is `custom`; `look.custom_style` validates it and the render refuses bad values. Fonts: Inter Light/SemiBold/Black, PT Serif, Great Vibes (all installed by `setup_fonts.sh`).
- **Single words** (`word_styles`, page block «Окремі слова»): the person picks a word or a phrase inside one subtitle line and changes its colour, size, font, capitals or weight. Keys are `"<segment index>:<word index>"` in the approved subtitles file (original indexes, before any cuts); at most 400. It works with every preset, is display only and never changes the text, so the subtitle approval stays valid. The render prints how many words were restyled.
- **Own styles**: when the person asks to keep a subtitle look for later, copy it to `.user-profile/` (never commit it) and offer it in chat next time.
- **Letter case** (`text_case`): `as_approved` shows the approved text (typographic styles put gold words in capitals); `lower` shows normal words in lower case and keeps emphasised words (gold, script) exactly as written in the approved file, with no automatic capitals. Case is display only: the approved file and its lock are untouched. Apply the person's saved rule from `.user-profile/` or `PERSONAL-PROFILES/` when one exists.
- **Size** (`subtitle_scale` 0.7–1.4): every subtitle font size, inline sizes included, scaled together; the safe-zone check uses the scaled height.
- **Accent colour** (`accent`): gold (default), red, white or the person's own `#RRGGBB` from the page colour picker; for a custom colour the plate text in `label` turns dark on light colours.
- **Gradient shade** (`shade`, `shade_strength` 0.15–0.85): a soft black gradient from 55 % of the height down (`bottom`), plus a lighter one from the top down to 22 % (`both`). It sits above the picture and below inserts, titles and subtitles. The page shows the same gradient live on the player and in the subtitle preview.
- **Smooth zoom** (default on): zoom events become eased glides in output time instead of jump cuts; back-to-back events glide from one level to the next.
- **Brightness / contrast**: 0.5–1.5, same maths as the page's CSS preview (`lutrgb`).
- **Voice clean** (`voice_clean`, off by default): turn it on only when the person asks for it in their own words for this job; never during preparation, in the Editing Plan or as an "improvement", and do not suggest it unasked (loudness normalisation is separate and stays). What it does: high-pass, a small cut of room boom near 250 Hz, a little presence near 3.5 kHz, gentle compression. No noise reduction: it changes the voice itself (flatter, slightly metallic), so it is not used. Run with `--loudnorm` (two-pass, −14 LUFS, true peak −1.5 dB).
- **Whoosh / pop** (`sfx`): generated by FFmpeg, no files or licences: a whoosh 0.25 s before each full-screen insert, a pop when a card or a title appears. No background music.
- **Subtitle fit (measured, every render with subtitles)** (`v2/subtitle_fit.py`): the finished captions are drawn by the same libass and fonts on a transparent canvas near the end of every subtitle event, and the real box of each subtitle (all lines, plates, outline) is measured. Each subtitle must keep 24 px from the left/right edge and stay out of the Instagram zones below; the face detector (same YuNet as Motion Effects) samples the source frames under it, and a subtitle on the (padded) face moves just above or just below it, whichever move is shorter and stays inside the free band. A subtitle that does not fit is drawn smaller (90 → 80 → 70 %) and measured again. Only size and vertical position change: words, order, timing and the approval lock are untouched. What still fails after 70 % stops the render (`Subtitles do not fit…` with time codes): tell the person and let them decide (shorten or split the subtitle with a new approval, smaller size or another style); `--allow-subtitle-issues` only after they accept it. The log prints `Subtitle fit:` with every move and size change (say them in the chat with the version) and `SUBTITLE NOTE:` where the face was not checked (no detector: `motion_effects.py face-setup`; full-screen insert; speaker inside a shape): say «обличчя не перевірено, глянь очима» for those times. `--subtitle-fit-report <file>` writes it as JSON. `--subtitle-sheet job/qc/subtitle-sheet.png` adds a contact sheet after the render: one frame of the rendered reel per subtitle (red = Instagram zones, orange = measured subtitle, green = face, red frame and «!» = a problem the person accepted, «обличчя не перевірено» where the face was not checked). Send it in the chat with every delivered version and ask the person to look at it once before taking the file. The detector misses faces in profile, dark or very small: still look at the version.
- **Review sheet (every render that goes to the page or to chat)**: `--review-sheet job/qc/review-sheet.png` adds a second sheet: one labelled frame of the finished reel at the start, just after every join, at every transition, insert, effect and title, and at the end. Open it yourself (Read the PNG) before you upload a version or send the MP4, and look for what the automatic checks miss: a black or frozen frame after a join, an insert or effect in the wrong place or cut off, a title over the face, a wrong last frame. Fix what you find first; mention what you checked in one line. It is your check, not something to send the person.
- **Instagram safe zones**: top 11 % (header), bottom 21 % (caption, audio, buttons), right 12 % between 45–79 % height (like/comment/share). V2 subtitles use 140 px side margins to stay clear of the right column, and the default card sits between the zones. Every render prints `SAFE ZONE:` lines for cards, pips and titles that enter a zone (subtitles: the measured fit above), and `--safe-zone-report <file>` writes them as JSON. Fix them or tell the person in the comment reply before showing the version. The page shows the same zones on the player (toggle) and in the insert frame picker, and warns live when the frame enters a zone or covers the subtitles.

Render command with the look layer:
`v2_toolkit.py render --input … --plan … --approval … --subtitles … --transcript transcript.json --loudnorm --safe-zone-report job/qc/safe-zones.json --subtitle-fit-report job/qc/subtitle-fit.json --subtitle-sheet job/qc/subtitle-sheet.png --review-sheet job/qc/review-sheet.png --output …`

Mention the look in the Graphic Plan (subtitle style in the «Субтитри» column header note, glides and whoosh/pop in «Камера / ефект») and in the Sound Design Plan (voice clean, library sounds or whoosh/pop moments).

## Sound library and rules «коли який звук»

Code: `VIDEO-EDITING-TOOLKIT/v2/sfx_library.py`, catalog and rules `v2/sfx-catalog.json`, source and permission in `VIDEO-EDITING-TOOLKIT/ASSET-LICENSES.md`. 184 sounds in 21 groups: the course owner's own recordings, shared with every participant. The files are not in GitHub: `sfx_library.py setup` (part of `setup_cloud_environment.sh`) downloads the owner's archive by its Drive link, checks each file's SHA-256 and prepares it once. Before the first render with sounds in a session, run `python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py list`; if a group shows 0 installed, run `setup`. If the archive is unavailable, say so in one line and offer the generated whoosh/pop (`look.sfx`) or «без звуків».

The approved system (the owner approved it on 2026-12-06, `pop` and `fail` added 2026-12-07; change it only with the owner):

| # | Подія в ролику | Група | Гучність |
|---|---|---|---|
| 1 | вставка на весь екран (за 0,25 с до появи) | `whoosh-fast` (вжух швидкий) | normal |
| 2 | картка чи віконце поверх кадру | `click-cyber` (клік кібер) | quiet |
| 3 | напис на екрані зʼявляється | `frame-click` (клацання (перехід кадру)) | quiet |
| 4 | хук — головна фраза на початку (не більше одного на ролик) | `bass-drop` (бас-дроп) | accent |
| 5 | перехід до нової частини ролика | `whoosh-long` (вжух довгий) | normal |
| 6 | помилка, міф, «так не треба» (не більше двох разом зі склом і фейлом) | `glitch` (глітч, перешкоди) | normal |
| 7 | помилка, міф, «так не треба» (не більше двох разом із глітчем і фейлом) | `glass` (розбите скло) | normal |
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
| 20 | на екрані зʼявляється емодзі, стікер, значок чи маленька плашка | `pop` (поп) | quiet |
| 21 | «не вийшло», розчарування, «ой» (не більше двох разом із глітчем і склом) | `fail` (фейл) | normal |

Levels: very_quiet −30 dB, quiet −25, normal −20, accent −14 (gain on the prepared file). Rules, checked by every render (`check_rules`; a render with a broken rule is refused):
- one sound per 2.5 s at most;
- never inside a word the voice emphasised (gold/script parts of the approved subtitles); at the word's start is fine;
- one `bass-drop` per video; `glitch` + `glass` + `fail` at most two together;
- the same file never twice in a row: give the group name and the variants rotate; give an exact variant (`chime-02`) only when the person picked it;
- the voice stays primary: sounds mix with `normalize=0` and a peak limiter; no background music; «без звуків» when the video needs none.
`"rule_ok": true` on one sound records that the person explicitly approved breaking a rule for it; never set it on your own. Library sounds and `look.sfx` are not used together (the render refuses both).

### Extra sounds: Openverse, earshot, uisfx

When a moment needs a sound the library has no group for (steps, a door, a bicycle bell, applause, a notification, a specific UI cue), when the person asks for «інший звук», or names Openverse, earshot, Real SFX or uisfx, use the `extra-sfx` Skill (`.claude/skills/extra-sfx/SKILL.md`): it finds or makes the sound, prepares it like a library sound into `job/sfx-extra/` and records its source and licence in `job/sfx-extra/catalog.json`. The plan uses it by name (`{"sound": "x-card-pop", "at": 3.2}`); every rule above applies to it unchanged.
- The library stays the first choice. In the first Sound Design Plan of a person's first video add one line: «Якщо потрібного звуку немає в бібліотеці AI LAB — можу знайти записаний у відкритій базі Openverse або зробити новий в earshot». Do not repeat it in later videos unless asked.
- In the Sound Design Plan write the source after the sound: «x-card-pop (earshot)», «x-door (Openverse, CC0)». A sound under CC BY gets «потрібен автор в описі»; offer CC BY only when no CC0 sound fits, and only after the person agrees to credit the author.
- The render prints `Credit:` for each CC BY sound: give the person the caption text (`extra_sfx.py credits`) with the finished MP4.
- Candidates are proposals: the person picks (Openverse rows link to the page where they can listen). Claude does not hear the sounds.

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

Verified: download of the owner's archive by link, SHA-256 check and preparation of all 184 sounds in a cloud session; synthetic render tests (sounds audible, voice level unchanged around them, `length` cuts, broken rules and missing sounds refused); a test render with the real sounds. Not yet verified: a real Reel with voice; listen before delivery. The sounds were sorted by folder names and measurements, not by listening.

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
