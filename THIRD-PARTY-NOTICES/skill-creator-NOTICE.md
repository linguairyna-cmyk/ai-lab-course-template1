# Third-party notice: skill-creator

Source: https://github.com/anthropics/claude-plugins-official/tree/main/plugins/skill-creator
Upstream commit: 669039194fe272fe458c3c112cb6441b6dcc25a2
Copyright (c) Anthropic, PBC
License: Apache License 2.0 (full text: `.claude/skills/skill-creator/LICENSE.txt`)

Vendored: `plugins/skill-creator/skills/skill-creator/` → `.claude/skills/skill-creator/`, unmodified (SKILL.md, agents/, references/, scripts/, eval-viewer/, assets/, LICENSE.txt).
Not vendored: the plugin wrapper (`.claude-plugin/plugin.json`, README).

AI LAB routing: in this repository the project-local copy takes priority over the account-level `anthropic-skills:skill-creator`. Every new or renamed Skill must also be registered in `09-SYSTEM-MENU/SKILLS-REGISTRY.json` and pass `python3 scripts/check_repo.py`.
