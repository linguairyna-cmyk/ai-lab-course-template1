# Carousel Studio — Design System Integration

Before every carousel, load .user-profile/design-system.md and, where applicable, the approved project-specific PROJECTS/<slug>/design-system.md. Project-specific tokens apply only to that project. Never import another person's brand tokens.

A design system is canonical only when Status is APPROVED and approval date/source are recorded. A draft is not binding. A one-off approved change applies only to the current carousel; it does not update the global file. A global refresh requires a proposed diff and explicit approval. If files conflict, flag the conflict.

Apply palette, typography/weights and Ukrainian glyph coverage; grid, canvas, margins and spacing; type scale; image/crop/contrast rules; shape, icon, illustration, texture and shadow style; recurring components; accessibility; prohibited treatments. Do not invent missing colours, fonts or assets. A font from the AI LAB font library (`00-START-HERE/FONT-LIBRARY_UA.md`, all with і ї є ґ) is used only when the person picks it or the approved design system names it; it never replaces a design-system font on its own. Verify Ukrainian letters і, ї, є, ґ and required weights before marking a font suitable.

Preserve current approval gates: copy approval → format/photo/material choice → design-plan approval → separate explicit permission to create → Content/Visual/Technical QA. Record the design-system path/version in the handoff.

## Design tokens and Carousel Kit

The approved design system can be mirrored as exact values in `.user-profile/design-tokens.json` (template: `PERSONAL-PROFILES/design-tokens.template.json`; project-specific: `PROJECTS/<slug>/design-tokens.json`). Tokens contain only values taken from the approved design-system file; `status: "approved"` is set only after explicit user approval. `03-CAROUSEL-STUDIO/carousel-kit/` renders slides from tokens and automatically checks canvas size, overflow, safe zone, 3:4 grid crop of the cover, minimum font size, contrast, font availability and Ukrainian glyphs (і ї є ґ) and per-slide text limits, plus checks between slides: slide count, `data-bridge` transitions (geometry and pixel seam), slide numbering, off-system text colours and fonts, and consistent title size. See its README.

## Visual carousel concepts and composition

Before preparing a design plan, read `03-CAROUSEL-STUDIO/VISUAL-CAROUSEL-CONCEPTS.md`. This is the visual concept library for complete expert/business carousels. Select one primary concept for each carousel; optional techniques are secondary and must remain consistent with the approved Design System.

The available concepts are:
- Dark Creative
- Warm Editorial
- Dark Photo Story
- Photo-led Recommendations
- Expert Portfolio
- Modern Graphic Explainer
- Seamless Visual Narrative

The concept library is not a fixed-template pack. Build a distinct composition for each slide while maintaining a coherent visual language. A reference can inform composition and treatment but must not overwrite approved brand tokens or be copied literally.

## Canvas presets and safe zones

Supported design presets:
- Primary: 1080 × 1350 px (4:5).
- Alternative: 1080 × 1440 px (3:4), only when selected and supported by the actual publishing workflow.

Use identical dimensions for every slide in one carousel. Check compatibility with the actual publishing/export route rather than assuming every scheduler supports both presets.

For a 1080 px wide canvas, initial internal safe-zone margins are 80–100 px left and right, 80–100 px top, and 90–110 px bottom. These are Carousel Studio design guidelines, not official Instagram interface limits. Scale proportionally for other canvas widths. An approved project Design System may define other margins; flag any change that could reduce readability.

Keep headlines, body copy, meaningful captions, logo, CTA, faces and essential screenshot information inside the safe content zone. Background images, textures, abstract shapes and intentional seamless continuation can extend into the decorative bleed zone. This distinction must appear in the composition plan.

Use the approved type scale where it exists. As initial references only, main headlines may be around 56–100 px, body text 44 px by default and supporting labels around 24–28 px. Body text (paragraphs and list items) must never be smaller than `type_scale.body_min` (40 px by default, ≈ 14.5 pt on a phone): Carousel Kit reports it as FAIL `min_body`. Do not shrink text to fit a composition: shorten the text or split it across two slides and propose that to the person. If an approved Design System has a smaller body size, flag it and propose 44 px; change the Design System only after the person approves.

Check the cover in the actual profile-grid preview/publishing crop where available. Do not assume one universal crop across all app versions and publishing paths.

## Seamless implementation requirements

Seamless is a supported first-class visual direction, not a mandatory effect. It can use continuous photography, connected graphics, continuous typography or progressive reveal.

When using seamless:
- Define the slide count, order, dimensions and exact boundary map before creation.
- For a panoramic source, create a master canvas whose width equals the number of panels multiplied by the panel width; split it into equal panels at exact boundaries.
- Keep all panels at the same approved carousel dimensions.
- Record the element crossing each boundary and how its position, scale and perspective continue.
- Keep important text, faces, logos, CTA and essential objects inside each panel's safe content zone.
- Preview the entire sequence in swipe order and inspect every slide individually.
- If exact alignment cannot be verified with available tools, disclose the limitation; do not claim pixel-accurate seamlessness.

