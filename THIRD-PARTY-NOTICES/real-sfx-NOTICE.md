# real-sfx — Skill `real-sfx` and the uisfx sounds

- Source: https://github.com/Clipwing/skills, folder `skills/real-sfx/` (commit
  `edbefcbc3474869e6cc1e8a7ca583b0efd0dab7e`, 2026-10-21). Made by Alexander Korbanov at Clipwing.
- Copied into `.claude/skills/real-sfx/` without `vendor/` (936 audio files: this repository holds no media).
  Only change: an «AI LAB — experimental» note at the start of the `description`; a `.gitignore` for the files the
  Skill writes into its own folder.
- Licence of the scripts: MIT, as the Skill's README states («Scripts: MIT»); the repository carries no separate
  licence file or copyright line.
- uisfx (npm package, installed in the session by `setup.py init --uisfx` or `extra_sfx.py install` into
  `.claude/skills/real-sfx/vendor/`, ignored by git): code MIT, Copyright (c) 2026 Yuki Capital; sounds
  CC0 1.0 (`LICENSE-AUDIO` of the package) — copy, modify and use commercially without asking or crediting.
- Status in AI LAB: active helper of Video Studio, used through the `extra-sfx` Skill (uisfx sounds).
