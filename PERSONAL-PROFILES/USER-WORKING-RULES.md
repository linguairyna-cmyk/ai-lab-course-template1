# User Working Rules

## Repository memory and change workflow

When the user explicitly says “запам'ятай”, “запам'ятай назавжди” or “запиши це як правило” about their style, working rules or process:

- Record the rule in the appropriate personal reference document in `PERSONAL-PROFILES/` or another appropriate project profile directory.
- Check existing references first. Update an existing rule when the new instruction modifies or clarifies it; do not create duplicates.
- Commit the safe change on a separate branch, open a pull request targeting `main`, and merge it without asking again. The user's explicit standing permission applies only to these safe personal-reference/rule updates.
- Briefly report what was recorded, the file path and the pull request URL.
- Ask one concise clarification if the rule or destination is ambiguous.

## Absolute exclusions

Never commit `.user-profile/` (the only exception is the automatic `ai-lab-memory` branch maintained by `scripts/memory.py`), private media (photos, videos or audio), student data, secrets, credentials, tokens, keys, private messages or other confidential/sensitive information. Inspect the changed files before committing. If content safety is uncertain, do not commit; ask the user. This exclusion overrides the standing merge permission.
