# Third-party notices

## AI CAMP video-edit kit (MIT)

Source: https://github.com/ai-camp-ua/ai-camp-video-edit-kit (version 2.0.0, reviewed 2026-12-05).

What was adapted (rewritten in Python for this toolkit, no files copied as-is):
- `scripts/video_language.py` — the language sample lines and the idea of one saved video language,
  from the kit's `scripts/lib/lang.mjs`;
- `scripts/mistake_finder.py` — stutter / false-start detection, adapted from the kit's
  `cut-mistakes` skill (`find-cut-candidates.mjs`), extended to Cyrillic text;
- `.claude/skills/video-studio/references/editing-rules.md` — editing rules (cut between phrases,
  fillers only with silence on both sides, the first-3-seconds check), adapted from the kit's
  `docs/EDITING-PLAYBOOK.md` and `short-form-edit` references.

Not adopted: HyperFrames, GSAP and the kit's render pipeline, its style library (styles named after
real creators and media), AI-generated B-roll, music and paid transcription services.

MIT License

Copyright (c) 2026 Nate Herk (original Herk Edit Kit)
Copyright (c) 2026 AI CAMP (changes and additions)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
