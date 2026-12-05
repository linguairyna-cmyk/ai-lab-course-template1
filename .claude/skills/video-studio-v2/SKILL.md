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
4. Prepare a review preview or review package using only capabilities actually available in the current Claude environment.
5. Let the owner review the material and provide multiple timestamped comments in an Artifact if supported, together with any additional chat instructions.
6. Consolidate all comments and instructions into one ordered change list. Resolve compatible edits together; ask only about blocking ambiguity or conflicting instructions.
7. Apply the complete change set in one main render cycle where technically possible. Use targeted preview renders only when a specific change genuinely needs verification. Do not render the full video after every individual comment.
8. Preserve subtitle approval integrity. If subtitle text or segmentation changes, the previous approval is invalid and must be renewed before the affected render. Never bypass the existing approval safeguards.
9. Run final visual, audio and technical quality checks.
10. Deliver the final MP4 as a downloadable attachment in the same chat, but report delivery only after the host confirms the attachment is available.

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
