# Asset licences

No media files are committed to this repository. Before adding an SFX, font or graphic asset, record:

| Asset | Source / creator | Licence / permission | Attribution required | Date checked |
|---|---|---|---|---|
| Great Vibes font | Google Fonts / The Great Vibes Pro Project Authors | SIL Open Font License 1.1 | Keep licence with font when redistributing | 2026-11-29 |
| AI LAB font library: Montserrat, Manrope, Onest, Playfair Display, Lora, Cormorant Garamond, Unbounded, Oswald, Fira Sans Extra Condensed, Caveat, Marck Script, Pacifico; added 2026-12-13: Inter Tight, Golos Text, Rubik, Nunito, Raleway, Comfortaa, Tenor Sans, Prata, Yeseva One, Forum, Russo One, Days One, Exo 2, Yanone Kaffeesatz, Amatic SC, Lobster, Bad Script | Google Fonts (github.com/google/fonts, `ofl/`) / each font's authors | SIL Open Font License 1.1 | Keep licence with font when redistributing; the files are not redistributed here | 2026-12-06 |

Great Vibes is downloaded at setup time; its binary font file is not committed to this repository. Source and licence: https://github.com/googlefonts/great-vibes and https://github.com/googlefonts/great-vibes/blob/master/OFL.txt.

The font library files are downloaded by `fonts/font_library.py install` from the URLs in `fonts/font-library.json`,
each pinned by SHA-256 and checked for the Ukrainian letters і ї є ґ (capitals too); nothing is committed.
Licence texts: the `OFL.txt` next to each font in https://github.com/google/fonts/tree/main/ofl.

## Central asset registry

`python3 VIDEO-EDITING-TOOLKIT/scripts/asset_registry.py list` shows every asset of the video studio in one view
(fonts, sound groups, V2 effects and transitions, Motion Effects, Motion Library, committed vendor files and models)
with licence, source, availability and implementation status. It reads the catalogs that already own the assets and
`assets/external-assets.json` for the rest. `asset_registry.py check` fails when an asset has no licence or source, a
licence file is missing, a committed file is missing or its SHA-256 changed, or a media file is committed under
`VIDEO-EDITING-TOOLKIT/` or `08-VIDEO-STUDIO/` without being registered. A new asset is added to its catalog, or to
`assets/external-assets.json`, and to the tables above.

## AI LAB sound library — REEL AI STUDIO V2

| Asset | Source / creator | Licence / permission | Attribution required | Date checked |
|---|---|---|---|---|
| 184 sound effects in 21 groups (table below) | The course owner's own recordings | The owner's statement (2026-12-06): own recordings; every AI LAB participant may use them in their own videos. 5 sounds added on 2026-12-07 (`pop`, `fail`, one `whoosh-fast`, one `keyboard`): the owner's statement of the same day, own files | No | 2026-12-07 |

The audio files are **not committed**. They are one ZIP archive on the owner's Google Drive («Усі, хто має посилання»);
`python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py setup` (also run by `setup_cloud_environment.sh`) downloads it by link
(no Google account), checks every file against the SHA-256 pinned in `v2/sfx-catalog.json` and prepares it into
`assets/sound-effects/library/` (ignored by git). Processing is only technical: 184 files kept out of 210
(26 exact duplicates removed), silence before the sound cut, trimmed to the group's length with a fade-out, peak −1 dBFS,
48 kHz stereo 16-bit. If the archive is deleted or closed, the sounds are unavailable and videos are edited without them.

New sounds: only the owner's own recordings or sounds whose licence allows sharing them with every participant; purchased
sounds stay in a person's private library. Add them to the archive, then to `v2/sfx-catalog.json` (with SHA-256) and here.

| Group | Name | Sounds | When it is used |
|---|---|---|---|
| `whoosh-fast` | вжух швидкий | 21 | вставка на весь екран (за 0,25 с до появи) |
| `click-cyber` | клік кібер | 17 | картка чи віконце поверх кадру |
| `frame-click` | клацання (перехід кадру) | 5 | напис на екрані зʼявляється |
| `bass-drop` | бас-дроп | 14 | хук — головна фраза на початку (не більше одного на ролик) |
| `whoosh-long` | вжух довгий | 27 | перехід до нової частини ролика |
| `glitch` | глітч, перешкоди | 30 | помилка, міф, «так не треба» (не більше двох разом зі склом і фейлом) |
| `glass` | розбите скло | 10 | помилка, міф, «так не треба» (не більше двох разом із глітчем і фейлом) |
| `data` | компʼютерні дані | 16 | тема ШІ, технологій, екрани |
| `whoosh-cyber` | вжух кібер | 9 | тема ШІ, технологій, екрани |
| `paper-flip` | перегортання аркуша | 7 | список, нотатки, конспект |
| `paper-crumple` | зімʼятий папір | 3 | закреслити міф, «викидаємо» |
| `paper-tear` | рваний папір | 3 | закреслити міф, «викидаємо» |
| `shutter` | затвор камери | 3 | скріншот чи фото у вставці |
| `chime` | дзвіночок | 4 | результат, успіх, «вийшло» |
| `clock` | цокання годинника | 1 | дедлайн, «час іде» |
| `keyboard` | клавіатура | 3 | текст друкується на екрані (довжина = скільки друкується) |
| `pencil` | олівець | 2 | текст пишеться від руки (1–2 с) |
| `marker` | маркер | 1 | текст пишеться від руки (1–2 с) |
| `click` | клік звичайний | 5 | клік по кнопці, вибір |
| `pop` | поп | 2 | на екрані зʼявляється емодзі, стікер, значок чи маленька плашка |
| `fail` | фейл | 1 | «не вийшло», розчарування, «ой» (не більше двох разом із глітчем і склом) |

## CC0 sound library (Kenney) — REEL AI STUDIO V2

| Asset | Source / creator | Licence / permission | Attribution required | Date checked |
|---|---|---|---|---|
| 166 sound effects in 20 groups (table below), from [Interface Sounds](https://kenney.nl/assets/interface-sounds) (67), [UI Audio](https://kenney.nl/assets/ui-audio) (5), [Impact Sounds](https://kenney.nl/assets/impact-sounds) (45), [Digital Audio](https://kenney.nl/assets/digital-audio) (33), [Sci-fi Sounds](https://kenney.nl/assets/sci-fi-sounds) (16) | Kenney (www.kenney.nl), original packs downloaded from kenney.nl by the owner on 2026-12-13 | CC0 1.0 (`License.txt` in each pack: «Creative Commons Zero, CC0 … personal and commercial projects») | No (credit to Kenney is welcome, not required) | 2026-12-13 |

A second library next to the owner's, catalog `v2/sfx-catalog-cc0.json`; group names start with `cc0-`, the same rules
«коли який звук», levels and preparation apply. The audio files are **not committed**. kenney.nl refuses downloads by
programs, so the owner downloaded the five packs once; they are kept as one archive `kenney-cc0.zip` (only `Audio/*.ogg`
and each pack's `License.txt`, no other changes) in the project's shared files (`/mnt/project-files/sound-packs/`,
or `REEL_SFX_PACKS`) and on the owner's Google Drive («Усі, хто має посилання», link in the catalog) for every participant. `python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py setup` installs it only if the archive's SHA-256
and every sound's own SHA-256 are the pinned ones; `setup --only cc0` installs this library alone. No sound comes from
the third-party studio archive reviewed in Phase 1. To rebuild the archive: download the packs from the pages above,
keep `Audio/` and `License.txt` per pack under `kenney_<pack>/`; files whose SHA-256 differs are refused.

| Group | Name | Sounds | When it is used |
|---|---|---|---|
| `cc0-click` | клік інтерфейсу | 10 | клік по кнопці, вибір варіанта (тихіший і коротший за `click`) |
| `cc0-tick` | тік, перемикач | 7 | галочка в списку, пункт зʼявляється, перемикач |
| `cc0-confirm` | підтвердження | 4 | «готово», правильна відповідь, пункт виконано |
| `cc0-error` | помилка інтерфейсу | 8 | неправильна відповідь, «так не кажуть» (мʼякше за `fail`) |
| `cc0-question` | питання | 4 | на екрані зʼявляється питання чи квіз |
| `cc0-drop` | поп, крапля | 6 | емодзі, стікер чи значок зʼявляється (короткий поп) |
| `cc0-open` | вікно відкривається | 9 | картка чи вікно розгортається поверх кадру |
| `cc0-close` | вікно згортається | 9 | картка чи вікно зникає |
| `cc0-scroll` | прокрутка | 5 | скриншот чи список прокручується (довжина = скільки крутиться) |
| `cc0-glitch` | глітч короткий | 4 | мікроперешкода на зміні кадру, тема технологій |
| `cc0-glass` | дзвін скла | 6 | легкий «дзинь»: ідея, інсайт |
| `cc0-bell` | дзвін | 5 | важливий факт, «запамʼятайте» |
| `cc0-punch` | удар | 10 | різкий акцент, «бах» на ключовому слові |
| `cc0-metal` | удар по металу | 15 | жорсткий акцент, «стоп» |
| `cc0-wood` | удар по дереву | 15 | мʼякий акцент, стук, «тук-тук» |
| `cc0-power-up` | наростання | 19 | рівень вище, прогрес, «до» → «після» |
| `cc0-power-down` | спад | 5 | рівень нижче, «не працює», розчарування |
| `cc0-laser` | лазер | 14 | тема ШІ, технологій, ігор (рідко) |
| `cc0-computer` | компʼютерний шум | 4 | тема ШІ, екрани, дані (довжина = скільки показуємо) |
| `cc0-explosion` | вибух | 7 | «вибухова» новина, бас-акцент (рідко) |

## Extra sounds per job — Skill `extra-sfx` (Video Studio)

| Source | What is taken | Licence / permission | Attribution required | Date checked |
|---|---|---|---|---|
| Openverse (openverse.org, API `api.openverse.org/v1`, no key) | CC0 and Public Domain Mark sounds; CC BY only with `--allow-by` | Each sound's own licence, re-checked before download; NC, ND and SA are never taken | Only CC BY: the render prints `Credit:`, `extra_sfx.py credits` gives the caption text | 2026-12-07 |
| earshot (github.com/Leonxlnx/earshot, MIT) | sounds rendered by code from words in the session | Renders belong to whoever made them: any use, commercial too | No | 2026-12-07 |
| uisfx (npm, via the real-sfx Skill) | interface sounds | CC0 1.0 | No | 2026-12-07 |

Nothing is committed: the prepared WAVs and `catalog.json` (source, author, licence of each sound) live in
`VIDEO-EDITING-TOOLKIT/job/sfx-extra/` and go away with the job. Each participant who publishes a video is responsible
for the licence of the sounds in it. Notices: `THIRD-PARTY-NOTICES/earshot-NOTICE.md`,
`THIRD-PARTY-NOTICES/real-sfx-NOTICE.md`.
