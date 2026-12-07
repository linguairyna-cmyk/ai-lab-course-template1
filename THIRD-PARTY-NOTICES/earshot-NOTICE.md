# earshot — Skills `earshot` and `real-sound`

- Source: https://github.com/Leonxlnx/earshot (commit `7a7f7c5c70d4a763a1eca4b3666af7c77e313f97`, 2026-11-20)
- Copied into this repository: `skills/earshot/` → `.claude/skills/earshot/`, `skills/real-sound/` →
  `.claude/skills/real-sound/` (what `npx skills add Leonxlnx/earshot` installs). Only change: an
  «AI LAB — experimental» note at the start of each `description`.
- The tool itself is not copied: `extra_sfx.py install` runs
  `pip install "earshot @ git+https://github.com/Leonxlnx/earshot@7a7f7c5…"` in the cloud session.
- Licence: MIT (below). Sounds earshot renders belong to whoever rendered them: free for any use, commercial too,
  without credit (earshot README, «Licence»). Its learned sounds come from CC0 / public-domain recordings credited in
  the earshot repository. `real-sound/scripts/master.py` is vendored by earshot from the Cinetic skill by the same author.
- Status in AI LAB: active helper of Video Studio (`09-SYSTEM-MENU/SKILLS-REGISTRY.json`), used through the `extra-sfx` Skill.

```
MIT License

Copyright (c) 2026 Leon Lin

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
```
