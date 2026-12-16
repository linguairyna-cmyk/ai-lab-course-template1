# Sound library and extra sounds

> Reference for `../SKILL.md` (REEL AI STUDIO V2). The process, approvals and hard rules are in `SKILL.md`; if anything here differs from it, `SKILL.md` wins. Section names in «» are sections of `SKILL.md` or of the other files in `references/`.

## Sound library and rules «коли який звук»

Code: `VIDEO-EDITING-TOOLKIT/v2/sfx_library.py`, catalog and rules `v2/sfx-catalog.json`, source and permission in `VIDEO-EDITING-TOOLKIT/ASSET-LICENSES.md`. 184 sounds in 21 groups: the course owner's own recordings, shared with every participant. The files are not in GitHub: `sfx_library.py setup` (part of `setup_cloud_environment.sh`) downloads the owner's archive by its Drive link, checks each file's SHA-256 and prepares it once. Before the first render with sounds in a session, run `python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py list`; if a group shows 0 installed, run `setup`. If the archive is unavailable, say so in one line and offer the generated whoosh/pop (`look.sfx`) or «без звуків».

The approved system (the owner approved it on 2026-12-06, `pop` and `fail` added 2026-12-07; change it only with the owner):

| # | Подія в ролику | Група | Гучність |
|---|---|---|---|
| 1 | вставка на весь екран (за 0,25 с до появи) | `whoosh-fast` (вжух швидкий) | normal |
| 2 | картка чи віконце поверх кадру | `click-cyber` (клік кібер) | quiet |
| 3 | напис на екрані зʼявляється | `frame-click` (клацання (перехід кадру)) | quiet |
| 4 | хук — головна фраза на початку (не більше одного на ролик) | `bass-drop` (бас-дроп) | accent |
| 5 | перехід до нової частини ролика | `whoosh-long` (вжух довгий) | normal |
| 6 | помилка, міф, «так не треба» (не більше двох разом зі склом і фейлом) | `glitch` (глітч, перешкоди) | normal |
| 7 | помилка, міф, «так не треба» (не більше двох разом із глітчем і фейлом) | `glass` (розбите скло) | normal |
| 8 | тема ШІ, технологій, екрани | `data` (компʼютерні дані) | quiet |
| 9 | тема ШІ, технологій, екрани | `whoosh-cyber` (вжух кібер) | quiet |
| 10 | список, нотатки, конспект | `paper-flip` (перегортання аркуша) | quiet |
| 11 | закреслити міф, «викидаємо» | `paper-crumple` (зімʼятий папір) | normal |
| 12 | закреслити міф, «викидаємо» | `paper-tear` (рваний папір) | normal |
| 13 | скріншот чи фото у вставці | `shutter` (затвор камери) | quiet |
| 14 | результат, успіх, «вийшло» | `chime` (дзвіночок) | normal |
| 15 | дедлайн, «час іде» | `clock` (цокання годинника) | quiet |
| 16 | текст друкується на екрані (довжина = скільки друкується) | `keyboard` (клавіатура) | very_quiet |
| 17 | текст пишеться від руки (1–2 с) | `pencil` (олівець) | very_quiet |
| 18 | текст пишеться від руки (1–2 с) | `marker` (маркер) | very_quiet |
| 19 | клік по кнопці, вибір | `click` (клік звичайний) | quiet |
| 20 | на екрані зʼявляється емодзі, стікер, значок чи маленька плашка | `pop` (поп) | quiet |
| 21 | «не вийшло», розчарування, «ой» (не більше двох разом із глітчем і склом) | `fail` (фейл) | normal |

Levels: very_quiet −30 dB, quiet −25, normal −20, accent −14 (gain on the prepared file). Rules, checked by every render (`check_rules`; a render with a broken rule is refused):
- one sound per 2.5 s at most;
- never inside a word the voice emphasised (gold/script parts of the approved subtitles); at the word's start is fine;
- one `bass-drop` per video; `glitch` + `glass` + `fail` at most two together;
- the same file never twice in a row: give the group name and the variants rotate; give an exact variant (`chime-02`) only when the person picked it;
- the voice stays primary: sounds mix with `normalize=0` and a peak limiter; no background music; «без звуків» when the video needs none.
`"rule_ok": true` on one sound records that the person explicitly approved breaking a rule for it; never set it on your own. Library sounds and `look.sfx` are not used together (the render refuses both).

### Extra sounds: Openverse, earshot, uisfx

When a moment needs a sound the library has no group for (steps, a door, a bicycle bell, applause, a notification, a specific UI cue), when the person asks for «інший звук», or names Openverse, earshot, Real SFX or uisfx, use the `extra-sfx` Skill (`.claude/skills/extra-sfx/SKILL.md`): it finds or makes the sound, prepares it like a library sound into `job/sfx-extra/` and records its source and licence in `job/sfx-extra/catalog.json`. The plan uses it by name (`{"sound": "x-card-pop", "at": 3.2}`); every rule above applies to it unchanged.
- The library stays the first choice. In the first Sound Design Plan of a person's first video add one line: «Якщо потрібного звуку немає в бібліотеці AI LAB — можу знайти записаний у відкритій базі Openverse або зробити новий в earshot». Do not repeat it in later videos unless asked.
- In the Sound Design Plan write the source after the sound: «x-card-pop (earshot)», «x-door (Openverse, CC0)». A sound under CC BY gets «потрібен автор в описі»; offer CC BY only when no CC0 sound fits, and only after the person agrees to credit the author.
- The render prints `Credit:` for each CC BY sound: give the person the caption text (`extra_sfx.py credits`) with the finished MP4.
- Candidates are proposals: the person picks (Openverse rows link to the page where they can listen). Claude does not hear the sounds.

Edit plan:
```json
"sfx": [{"sound": "whoosh-fast", "at": 4.75, "note": "вставка на весь екран"},
        {"sound": "keyboard", "at": 9.0, "length": 1.4, "note": "друкується «Крок 2»"}]
```
`at` is on the output timeline (after cuts). `level` or `db` (−40…−6) override the group's level; `length` cuts a sound (keyboard, pencil, marker) to the time the text types or writes, with a soft end.

Workflow:
1. After the inserts and titles are known, run `sfx_library.py suggest --plan job/edit-plan.json --duration <s> --first-subtitle-at <s>`: it drafts rows 1–4 (full-screen insert, card, title, hook) by priority hook > full insert > card > title and the 2.5 s gap.
2. Add rows 5–19 only where the approved subtitles say so (a myth, a result, a list, a deadline, typed or handwritten text, a click) and never more than the rules allow.
3. Show the **Sound Design Plan** in chat (`# | Час | Подія в кадрі | Звук | Гучність`, Ukrainian group names) with the Graphic Plan; render only after the person approves it. The subtitle lock still comes first and sounds never change it.
4. On the review page the person adds, moves or removes sounds in timestamped comments («0:05 — тут дзвіночок», «прибери клацання на 0:12», «тихіше»); apply them to `plan.sfx`, list the changes in the reply and in the updated Sound Design Plan. The render prints one `Sound:` line per sound; check them against the plan.

Verified: download of the owner's archive by link, SHA-256 check and preparation of all 184 sounds in a cloud session; synthetic render tests (sounds audible, voice level unchanged around them, `length` cuts, broken rules and missing sounds refused); a test render with the real sounds. Not yet verified: a real Reel with voice; listen before delivery. The sounds were sorted by folder names and measurements, not by listening.
