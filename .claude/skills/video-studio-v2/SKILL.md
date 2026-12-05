---
name: video-studio-v2
description: Experimental owner-invoked batch-editing workflow for REEL AI STUDIO. Use only when the project owner explicitly asks to test V2. Never auto-select for ordinary video requests.
disable-model-invocation: true
---

# REEL AI STUDIO V2 — Experimental Batch Editing

## Activation and isolation

- This is an experimental, opt-in workflow. Activate it only when the project owner explicitly invokes the V2 skill or explicitly asks to test the V2 workflow.
- Never route ordinary "video", "монтаж", "змонтуй" or "edit video" requests to V2. Those continue to use the existing V1 workflow.
- Do not expose V2 in the general menu, onboarding, public-facing help, or ordinary workflow explanations.
- V2 must not silently replace, mutate, disable, or change the behavior of V1.
- Keep V2-specific prompts, scripts, state, outputs, tests and implementation in V2-specific paths wherever practical.
- Do not edit `.claude/skills/video-studio/SKILL.md`, `CLAUDE.md`, the V1 renderer, the V1 subtitle approval lock, or V1 routing as part of V2 work unless the owner separately authorizes a narrowly scoped change.
- Treat this skill as experimental. Do not describe it as production-ready.

## Product goal

Minimize the owner's Claude Usage by consolidating analysis, review feedback and editing into as few interaction cycles as practical, while preserving the quality and approval safeguards of V1.

## V2 workflow

1. Receive the source video and supporting assets in the current Claude chat.
2. Inspect the media once. Reuse valid transcripts, timestamps, media inspection and other analysis outputs whenever their source dependencies have not changed.
3. Produce one consolidated Editing Plan covering cuts, pacing, subtitles, on-screen text, effects, transitions, motion graphics, sound design and export settings.
4. Once the subtitles and the cut list are both approved and recorded in job state, render the first version and put it on the **REEL AI STUDIO review page** (below). Do not send the MP4 to chat.
5. Let the owner leave timestamped comments on the page and press «Виправ». Additional chat instructions count too. If the page cannot be used, fall back to a timestamped feedback list in the current chat.
6. Consolidate all comments and instructions into one ordered change list. Resolve compatible edits together; ask only about blocking ambiguity or conflicting instructions.
7. Apply the complete change set in one main render cycle where technically possible. Use targeted preview renders only when a specific change genuinely needs verification. Do not render the full video after every individual comment.
8. Preserve subtitle approval integrity. If subtitle text or segmentation changes, the previous approval is invalid and must be renewed before the affected render. Never bypass the existing approval safeguards.
9. Run final visual, audio and technical quality checks.
10. Deliver the final MP4 as a downloadable attachment in the same chat **only after the owner presses «Фінальна версія в чат» on the page** (or writes «фінал» in chat). Intermediate versions go only to the page player, never to chat. Report delivery only after the host confirms the attachment is available.

## REEL AI STUDIO review page (primary review surface)

Template: `assets/reel-ai-studio.html` (next to this file). Artifact title «REEL AI STUDIO», page heading «Перегляд ролика». Capabilities: `assets`, `comments`, `db`, `user`. Light theme: light-grey background, white cards, graphite buttons, gold accents.

Data in the page database:
- `review_comments/<id>`: `{t, text, status: new|sent|done|blocked, reply?, createdAt, by}`; `t` is final-timeline seconds or `null` for a general comment.
- `state/video`: `{url: "/_blob/<id>", version, note}`; the player always shows this version.
- `state/fix`: `{status: requested|working|done|blocked, message?}`.
- `state/final`: `{status: requested|done|blocked, version, message?}`.

Cycle:
1. Publish the page for the job, upload the rendered MP4 (at most 20 MiB) as an asset, write `state/video`.
2. Owner comments and presses «Виправ»: the page sends a comment to Claude starting with «ВИПРАВ» and sets `state/fix` to `requested`.
3. On wake: set `state/fix` to `working`, read all `sent` comments, apply them in one render (subtitle text changes need new approval in chat first), upload the new version, write `state/video` with the next version, set each comment `done` (or `blocked`) with a short `reply`, set `state/fix` to `done`, reply and resolve the comment thread. Do not send the MP4 to chat.
4. Owner presses «Фінальна версія в чат» (enabled only when no comments are pending and no fix is running): the page sends «ФІНАЛ … (версія N)» and sets `state/final` to `requested`.
5. On wake: send the MP4 of version N plus the four-column Graphic Plan and the Sound Design Plan in chat, set `state/final` to `done`, reply and resolve the thread.

Job persistence (so a new session can continue). The cloud session's files disappear when the session is reclaimed. After subtitle approval and after every render, write `job/state` in the page database with:
- `source`: `{driveFileId, sha256, bytes}`;
- `currentVersion`, `versionNote`, `subtitleStatus`, `render` (the exact render recipe: toolkit command, `--config` if any, loudness settings);
- `files`: the exact text of `approved_subtitles.json`, `subtitle-approval.json`, `edit-plan.json`, `video-metadata.json`, any job-local renderer config and the Graphic and Sound Plan;
- `sha256`: SHA-256 of each stored file.

Read it back and check every SHA before telling the owner it is saved. Never store the video itself there (it is already in Drive and in the page assets).

Resume in a new session (owner writes «продовж монтаж» with the page link): read `job/state`, download the source from Drive by `driveFileId` and check its SHA-256, restore the files byte for byte and check their SHA-256. If every hash matches, the owner's recorded subtitle approval still holds and the render lock passes unchanged; if any hash differs, stop and ask for approval again. Then read pending comments and continue from `currentVersion`. The page buttons may keep waking only the old session: after resuming, republish the page from the new session (or watch it with ArtifactComments) and confirm with the owner that «Виправ» reaches it before relying on the buttons.

Verified in the real host: one full «Виправ» cycle; writing `job/state` and reading it back with matching hashes. Not yet verified: an actual resume in a new session. Not yet verified: the «Фінальна версія в чат» button, phone playback. Consent: uploading the review copy to this page is not covered by the standing consent below; ask the owner once and record the answer here.

## Reels Studio review step (optional rich preview)

Not used by default since the REEL AI STUDIO review page above was adopted; use only if the owner asks for the Studio.

The owner's review surface is the "Студія рілсів" Artifact: https://claude.ai/artifact/EH2p3uvf7XzoVApA4KCoar

**Standing consent.** On 2026-12-05 the owner gave one standing permission, for all V2 jobs, to upload the review copy described below to this Studio Artifact and to write the job's project into its database. Do not ask again for these two actions. The consent covers only this Artifact, only the review copy and, after the render, the final MP4 of the same job. It does not cover publishing, sharing, deleting Artifacts or data, or uploading anywhere else. The owner can withdraw it at any time in chat.

**Trigger.** Subtitles approved (`approve` succeeded and the approval is in job state) **and** the cut list approved by the owner. If either is missing, do not run this step.

**Steps, in the same turn as the approval:**

1. Build a review copy from the source: approved cuts applied, loudness normalised, no burned-in subtitles, titles or zooms, 720×1280, at most 20 MB. Keep it in the ignored job/dist folders.
2. Upload it to the Studio Artifact as an asset.
3. Write the project document `projects/<job-id>` (`<job-id>`: letters, digits, `-`, `_`, at most 40 characters). Use `savedBy: "agent"`, `rev` = current time in ms, a short `note`, and a `plan` holding:
   - `words`: approved subtitle text exactly, word by word; `br: true` on the first word of each approved segment; gold → `hl`, script → `script`;
   - `fx`: zoom events as `kind: "punch"` with `scale`;
   - `cards`: top titles as `kind: "top"`;
   - `sounds`: only licensed SFX present in the job;
   - `marks: []`; `video: {url, name, duration}` from the upload;
   - `cutMap`: the approved cuts as source-time intervals.

   Studio times are on the final (post-cut) timeline. Convert from source time with the cut map and keep the map in job state.
4. Read the document back. Check that its subtitle text matches the approved subtitles character for character. Save the read-back as the agent snapshot in job state.
5. Open the Studio with the Artifact `open` action. Also give the direct link `…/EH2p3uvf7XzoVApA4KCoar#r-<job-id>`. Tell the owner in one or two sentences: review, place marks, press «Затвердити й передати», then write «виправ мітки» in chat.
6. Stop. No render until the owner returns with marks or explicitly approves the plan as is.

**Return path («виправ мітки»).** Read the project and diff it against the agent snapshot. Sort the owner's changes:
- marks → items in the change list;
- moved or edited zooms, titles or sounds → plan edits, converted back to source time;
- changed subtitle text, segmentation or timing → a new subtitle version that must be approved in chat before rendering;
- style changes → a job-local renderer config passed with `--config`;
- effects the renderer cannot produce → listed as unsupported, with the closest supported alternative.

Show one consolidated change list and wait for approval before rendering.

**After the render.** Write the Studio document once more, to the rendered state. Set each handled mark to `status: "done"` with a short `reply`, and explain unsupported marks in their `reply`. Deliver the MP4 in chat only after the owner asks for the final version.

**Write discipline.** Write to the Studio only twice per cycle: before review and after the render. Between those two writes, only read, so the owner's edits are never overwritten.

**Not yet verified.** None of these is confirmed until it has been tested in the real host:
- whether `open` lands on the `#r-<job-id>` project or on the last viewed one;
- playback on phone;
- reading the owner's marks back;
- the Studio preview matching the MP4.

The Studio previews subtitles and effects approximately, with browser fonts and CSS. The final MP4 is the only source of truth for appearance.

## Artifact boundary

- Artifact is only a visual review and comment-collection surface.
- Artifact is not the rendering engine, file store, or a standalone nonlinear editor.
- Do not claim that video playback, timestamped commenting, or transfer of Artifact comments into the editing workflow works until each capability has been tested in the actual Claude environment.
- If a required Artifact capability is unavailable, state the limitation and use a timestamped feedback list in the current chat as the fallback.
- Do not introduce a separate application, external review service, or additional user-facing tool without the owner's explicit approval.

## Usage-efficiency rules

- Analyse once; reuse cached outputs while their source dependencies remain unchanged.
- Collect and batch feedback before applying edits.
- Avoid repeated full renders. Prefer one consolidated render after the owner has finished commenting.
- Track changed inputs and invalidate only outputs that depend on those inputs.
- Keep technical implementation details out of the owner's normal editing experience.
- Do not sacrifice subtitle approval, visual quality, audio quality or technical QC merely to reduce Usage.

## Rendering and reuse

- Reuse the existing FFmpeg editing toolkit only through its documented, stable interfaces and only after checking that doing so does not change V1 behavior.
- Do not fork, overwrite or silently alter V1 rendering scripts for the sake of V2.
- If the current renderer cannot implement a requested effect, explain the limitation and propose the closest supported alternative. Do not pretend that an unsupported effect has been rendered.
- Keep V2-specific orchestration and state separate from V1. Any shared renderer invocation must be explicit and must preserve V1's approval checks.

## Delivery and honest status

- Required deliverable: final MP4 attachment in the same Claude chat.
- Never report a successful render, QC pass, Artifact interaction or attachment delivery until the relevant tool or host confirms it.
- Clearly distinguish between repository code that exists, capabilities verified in the current host, and planned behavior.
- Keep V2 isolated and experimental until the owner completes real end-to-end acceptance tests.
