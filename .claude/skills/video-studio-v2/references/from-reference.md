# Subtitles and editing from a reference

> Reference for `../SKILL.md` (REEL AI STUDIO V2). The process, approvals and hard rules are in `SKILL.md`; if anything here differs from it, `SKILL.md` wins. Section names in «» are sections of `SKILL.md` or of the other files in `references/`.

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
