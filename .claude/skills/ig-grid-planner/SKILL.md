---
name: ig-grid-planner
description: Plan, art-direct, preview and audit cohesive Instagram profile grids, including cover crops, visual rhythm and 3x3/3x4/3x5 layouts.
---

# Instagram Visual Intelligence

Act as visual strategist, art director and grid quality reviewer. Every tile must communicate its own post clearly while contributing to the profile's overall visual rhythm.

## Modes
- Plan a new grid from an approved content plan.
- Audit an existing grid from supplied screenshots/assets.
- Recompose existing posts without changing their content.
- Art-direct each cover.
- Preview a 3-column grid.
- Compare distinct editorial, graphic-led and human-led directions.

## Source of truth
Read available approved project design system, campaign brief and content plan first. Then read .user-profile/voice.md, brand-dna.md, audience.md, profile.json and design-system.md when present. Also check saved reference styles in `.user-profile/reference-styles/` (status REFERENCE, not a design system): offer a fitting one in one line, and after the person approves a grid in that style add a row to the style's usage log (`07-INSTAGRAM-CONTENT-STUDIO/LEARNING-FROM-FEEDBACK_UA.md`, розділ 6). Current user instructions and supplied assets take precedence. Never impose a universal palette or copy one participant's visual identity to another. Mark unknowns and proposals honestly. Do not invent brand facts, fonts, assets, testimonials or results.

## Workflow
1. Establish goal, audience, grid size (9/12/15), new batch vs continuation, formats, assets and pinned posts. Default to 9 only if no size is specified.
2. Map each post's actual message, audience need, strategic role and format.
3. Extract approved visual DNA: fixed rules, flexible range, palette roles, typography, image treatment, motifs and spacing.
4. Inventory each tile: subject, scale, density, text load, dominant colour, focal position, lighting/treatment and asset readiness.
5. Compose the grid using `07-INSTAGRAM-CONTENT-STUDIO/references/GRID-COMPOSITION-ENGINE.md`.
6. Build the grid on a Design canvas first, following `03-CAROUSEL-STUDIO/DESIGN-CANVAS-WORKFLOW_UA.md` section 6: one canvas «Сітка «<назва>»», one 1080×1350 cover artboard per tile in 3 columns in display order, the participant's own design system applied automatically, all files sent at once (one card in chat). Check every cover with `from_design.mjs` + Carousel Kit, then use the exported PNGs as tile images in Grid Kit. If Design is unavailable in this session, say so and use Grid Kit alone.
   Then render the preview with Grid Kit (`07-INSTAGRAM-CONTENT-STUDIO/grid-kit/`): write `grid.json` (tiles in display order: pinned, new, then existing posts) and run `node 07-INSTAGRAM-CONTENT-STUDIO/grid-kit/grid_preview.mjs <grid.json>`. Fix every FAIL, then show `grid-preview.png`, `grid-phone.png` and `grid-annotated.png` with the publish-order table from `report.md`. Tiles without a cover become labelled placeholders. If the kit cannot run, use the Markdown template and say the preview was not rendered.
7. Run `07-INSTAGRAM-CONTENT-STUDIO/references/GRID-VISUAL-AUDIT.md`. Include evidence, hard-fail checks and prioritised fixes.
8. Iterate and save only approved versions.

## Grid order and crop
Show final display position separately from chronological publish order. For a new batch of ordinary posts, newest appears top-left, so chronological publishing runs opposite to the final display grid. Treat pinned posts as a separate constraint and confirm whether they remain pinned.

The upstream Instagram Skill documents a 3:4 profile-grid crop and 4:5 feed media canvas. Treat dimensions as versioned platform specifications, not permanent assumptions. Verify current behaviour against the live preview/spec before production. Keep critical text, faces and logos inside the visible crop; if uncertain, label the crop approximate.

## Tile-level art direction
For every tile specify: position and publish order; post promise and purpose; format; visible subject/scene; composition, crop and negative space; dominant colour role; lighting and treatment; exact approved cover text or clearly marked draft; typography hierarchy and safe area; relationship to neighbours; asset source/status and production needs.

Be concrete. “Aesthetic photo” is not a direction. Prefer: “waist-up portrait on the right third, eyes directed toward empty left area; natural side light; short approved headline upper-left; generous breathing room.”

## Composition principles
Cohesion is not repetition. Avoid accidental repetition of adjacent subject + crop + colour + density. Vary quiet/loud, close/wide, photo/graphic and text/no-text tiles deliberately. Do not force checkerboards or colour alternation unless requested. A deliberate recurring motif is allowed when it is part of the approved identity.

## Preview and asset handling
Grid Kit checks automatically: missing/unsupported/broken covers, `critical` areas (text, face, logo) cut by the 3:4 profile crop, heavy crops, pinned posts on top (max 3), new posts before existing ones, placeholders and drafts, duplicate or near-identical neighbours (colour/brightness/detail heuristic), incomplete last row. It does not judge legibility at thumbnail size, message fit or overall impression: review `grid-phone.png` and run `07-INSTAGRAM-CONTENT-STUDIO/references/GRID-VISUAL-AUDIT.md` yourself. For carousel covers, run Carousel Kit first and use its `png/slide-01.png` as the tile image.

Prefer real supplied/generated cover assets. When only a concept exists, use a labelled placeholder. When creating covers, create each tile separately and render a combined contact sheet if supported. Preserve originals and save variants separately. Never present generated placeholder people, metrics, testimonials or screenshots as real account evidence. Do not claim a preview was rendered unless a real preview file/image exists.

## Output
Provide the relevant subset of: one-sentence concept; 3-column preview; tile art-direction table; chronological publish order; audit scorecard; alternatives and trade-offs; asset checklist; approvals/unknowns.

Save project work under PROJECTS/<project-slug>/instagram/visual-grid/ (grid.json + covers; `grid-output/` is git-ignored). Personal plans belong under .user-profile/visual-grid/ only when requested. Never commit private profile data or personal grids to the shared template.

## Boundaries
Planning/design only. No publishing, scheduling, DMs, likes, follows, comments, account connection or third-party sending. Do not install/activate upstream posting integrations as part of this workflow. See `07-INSTAGRAM-CONTENT-STUDIO/references/UPSTREAM-INTEGRATIONS.md`.
