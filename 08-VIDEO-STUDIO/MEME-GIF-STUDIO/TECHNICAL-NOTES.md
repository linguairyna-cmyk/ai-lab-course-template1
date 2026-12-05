# Meme & GIF Studio — технічні нотатки

Для Claude і розробників. Інструкція для учасника — [README.md](README.md).

## Модулі (`VIDEO-EDITING-TOOLKIT/scripts/`)

| Модуль | Що робить | Мережа |
|---|---|---|
| `media_assets.py` | імпорт і перевірка файлів учасника (magic bytes, FFprobe, повне декодування, ліміти), обрізання з точністю до кадру, маніфест, прев'ю, очищення, класифікація посилань (`link-check`), перевірка, що вихідний шлях ігнорується Git | ні |
| `asset_sources.py` | `asset-add`: визначає джерело (локальний шлях / Google Drive / YouTube чи TikTok / пряме https-посилання), завантажує в сховище завдання й реєструє через ту саму перевірку, що й `asset-import` | так (див. нижче) |
| `meme_tools.py` | нормалізація запиту, варіанти EN/UK за емоцією (`config/meme-emotions.json`), пояснювальна оцінка | ні |
| `media_providers.py` | захищений HTTPS-клієнт, контракт адаптера, GIPHY-адаптер, пошуковий сервіс | так (allowlist) |
| `media_fetch.py` | завантаження одного погодженого результату в сховище завдання | так (allowlist) |
| `media_overlays.py` | валідація вставок, `composition_sha256`, погодження вставок, FFmpeg-граф (лише відео) | ні |
| `media_errors.py` | коди помилок; CLI друкує `ERROR: [CODE] message`, код виходу 2 | — |

`video_toolkit.py` імпортує ці модулі ліниво: звичайні V1-завдання (без вставок) їх не завантажують і не потребують ключів.

## Команди

| Команда | Призначення |
|---|---|
| `meme-queries --text T [--emotion E]` | ідеї запитів EN/UK (для GIPHY іде лише точний текст) |
| `media-providers` | чи доступний пошук і чому |
| `media-search --query Q --output job/search/X.json [--rating g\|pg\|pg-13]` | пошук GIPHY з ключем учасника; без ключа — `E_PROVIDER_UNAVAILABLE`, файл не створюється |
| `media-fetch --results job/search/X.json --pick N --confirm-user-approval` | завантажити один погоджений результат (результати не старші за 1 год) |
| `asset-add SOURCE [--start S --end E] [--confirm-rights] [--max-size-mb N] [--max-duration S]` | кліп з будь-якого з чотирьох джерел (див. «Джерела assets»); `--start/--end` одразу створює обрізану копію |
| `asset-import --file F [--confirm-rights]` | власний файл учасника (як `asset-add` з локальним шляхом) |
| `asset-trim --asset ID --start S --end E` | похідний обрізаний asset |
| `asset-preview --asset ID --output job/previews/ID.png` | смуга з кадрів asset, щоб показати в чаті до погодження |
| `asset-list [--verify]` | assets, права, атрибуція; `--verify` перевіряє хеші |
| `approve-overlays --input V --plan P --approve-ids ov_01,ov_02 --confirm-user-approval` | погодження вставок |
| `overlay-status --input V --plan P` | чи погодження ще чинне (код 1, якщо ні) |
| `render ... --assets job/assets/manifest.json --overlay-approval job/overlay-approval.json` | рендер плану версії 2 |
| `asset-cleanup --all [--confirm-delete]` | без `--confirm-delete` лише показує план |
| `link-check --url U` | лише класифікує посилання (`drive` / `social` / `url` / `refused`) і підказує `asset-add`; нічого не завантажує |

## Джерела assets (`asset-add`)

Рішення власника курсу (2026-12-05): додавати кліпи за прямим посиланням, з YouTube і TikTok, з Google Drive та з комп'ютера. Instagram — ні (відмова з `E_SOURCE_NOT_SUPPORTED` і підказкою додати файл через Drive чи з комп'ютера; це стосується й `cdninstagram.com`).

| Джерело | Як визначається | Що відбувається | `provider` у маніфесті |
|---|---|---|---|
| Локальний файл | рядок без схеми `scheme://` | `media_assets.import_file` (так само, як `asset-import`) | `user_upload` |
| Google Drive | `drive.google.com`, `docs.google.com`, `drive.usercontent.google.com` | `drive_fetch.fetch(kind="media")` → відео, GIF, PNG або JPEG; ті самі повідомлення про доступ «Усі, хто має посилання»; повний ID файлу не зберігається (`source_detail: google-drive:abcd…`) | `google_drive` |
| YouTube / TikTok | `youtube.com`, `youtu.be`, `youtube-nocookie.com`, `tiktok.com` (і піддомени, зокрема `vm.`/`vt.`) | yt-dlp (необов'язкова залежність, `requirements-social.txt`, зафіксована версія) → FFmpeg → MP4 H.264/AAC | `social_link` |
| Пряме посилання | будь-яке інше `https://` | `SecureHttpClient` без allowlist хостів, але з усіма іншими перевірками | `direct_link` |

Спільне для завантажень: файл спершу пишеться як `.part` у сховище (`job/assets/`, git-ignored; `ensure_store` перевіряється **до** мережевого запиту), потім `media_assets.register_download` (magic bytes, FFprobe, повне декодування, ліміти, sha256), `retention: job`, `fetched_at`, `source_platform`, `source_method`. Ліміт розміру — 200 МБ (`--max-size-mb` або `AI_LAB_ASSET_MAX_MB`, не більше 500 МБ ліміту імпорту). Права: без `--confirm-rights` — `license_status: unknown` і попередження під час рендера (`license_notes`), як для `asset-import`. `--confirm-rights` — лише після того, як учасник у чаті сказав, що кліп власний або є дозвіл.

**Пряме посилання.** Лише HTTPS, порт 443, без логіна в URL; кожен хоп (до 3 редиректів) перевіряється: публічна IP-адреса (SSRF), а хости Instagram/YouTube/TikTok/Drive не запитуються взагалі (`before_request`): редирект на YouTube/TikTok передається у гілку соцмереж, на Instagram — відмова. Content-Type + magic bytes: `text/plain`, JSON тощо — `E_SOURCE_NOT_A_FILE`; невідповідність (наприклад, `image/png` з GIF усередині) — `E_FORMAT_MISMATCH`; `application/octet-stream` — за magic bytes. HTML-сторінка: читаються до 2 МБ, береться `og:video:secure_url` → `og:video:url` → `og:video` → `twitter:player:stream` → `og:image…` → `twitter:image`, один хоп, ціль має бути файлом. Query string у `source_page_url` відкидається (може містити підписи), крім YouTube `v=`. HTTP без TLS не підтримується свідомо.

**YouTube/TikTok.** Перевірка URL до запуску yt-dlp: лише одне відео (`watch?v=`, `shorts/`, `embed/`, `live/`, `youtu.be/ID`, `@user/video/ID`, короткі `vm.`/`vt.`/`/t/`); плейлисти, канали, профілі, теги — `E_SOCIAL_PLAYLIST`; `list=` та трекінгові параметри відкидаються. Опції yt-dlp: `noplaylist`, без cookies/`cookiesfrombrowser`/логіна/пароля/`netrc`, без impersonation, `allow_unplayable_formats: false` (без DRM), `age_limit: 17`, `geo_bypass: false`, `max_filesize`. Спершу `extract_info(download=False)`: відмова для плейлиста/добірки, live/upcoming, `availability` private/needs_auth/…, `age_limit ≥ 18`, DRM, тривалість понад ліміт (300 с, `--max-duration` або `AI_LAB_ASSET_MAX_SECONDS`), розмір понад ліміт. Лише потім завантаження в тимчасову папку `job/assets/.social-*` (видаляється в будь-якому разі) і FFmpeg: H.264 копіюється, інше перекодовується (`libx264`, до 1920 px по більшій стороні), аудіо → AAC; метадані файлу прибираються. У маніфест пишуться `source_page_url`, `source_title`, `source_uploader`, `source_license` (те, що повідомляє платформа — інформативно, не перевірено). Помилки yt-dlp перекладаються в коди: `E_SOCIAL_LOGIN_REQUIRED`, `E_SOCIAL_BLOCKED`, `E_SOCIAL_RESTRICTED`, `E_DOWNLOAD_LIMIT`, `E_SOCIAL_FAILED`; без yt-dlp — `E_SOCIAL_UNAVAILABLE`. Текст помилки yt-dlp (з URL) учаснику не показується; кожне повідомлення радить зберегти кліп самостійно й додати через Drive чи з комп'ютера.

**З комп'ютера.** Магії немає: `asset-add` приймає будь-який локальний шлях у сесії. Як файл туди потрапляє: (а) Google Drive «Усі, хто має посилання» — працює всюди; (б) прикріплений до чату файл, якщо застосунок це дозволяє (для великих відео — не гарантовано); (в) папка комп'ютера через Remote Control у застосунку Claude (Settings → Claude Code → Remote Control).

**Перевірка в реальній хмарній сесії (2026-12-05).** `curl -sI` до `www.youtube.com` і `www.tiktok.com` — HTTP 200 через проксі. Реальна спроба yt-dlp 2026.11.23: YouTube (Big Buck Bunny, Blender Foundation, CC BY) — «Sign in to confirm you're not a bot» → `E_SOCIAL_LOGIN_REQUIRED`; TikTok (публічне відео офіційного акаунта, лише метадані) — «No video formats found» без impersonation → `E_SOCIAL_BLOCKED`. Тобто з цієї хмарної сесії обидві платформи завантаження **блокували**; обхід (cookies, impersonation) свідомо не вмикається. Конвеєр yt-dlp → FFmpeg (VP9/Opus → H.264/AAC) перевірено справжнім yt-dlp на локальному HTTP-сервері; пряме посилання й og:image — на файлі з Wikimedia Commons (вільна ліцензія; тестові файли видалено). Unit-тести мокають yt-dlp і HTTP; CI мережу не використовує.

## Edit plan версії 2

Версія 2 = усі поля версії 1 з тим самим значенням + `overlays`. План версії 1 з полем `overlays` рендер відхиляє, тож старий рендерер не може мовчки загубити вставки.

```json
{"version": 2, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "sfx": [],
 "overlays": [{"id": "ov_01", "asset_id": "ast_3f9a1c2b7d10", "start": 8.0, "end": 10.2,
               "mode": "picture_in_picture", "position": "top_right", "margin_px": 40, "scale": 0.32,
               "opacity": 1.0, "loop": true, "asset_offset": 0.0, "audio": "muted"}]}
```

- Час — **вихідна шкала** (після склейок), як у titles і SFX. `end − start ≤ 30 s`, до 20 вставок, до 3 одночасно.
- `mode`: `picture_in_picture` (9 позицій, `scale` — частка ширини кадру 0.10–1.00, `margin_px` 0–300) або `full_screen` (`fit`: `contain` | `cover`).
- `loop` за замовчуванням `true` для GIF і `false` для відео; без повтору вставка зникає після кінця файлу.
- `audio` лише `muted`: аудіограф і мікс SFX не змінюються.
- Порядок шарів: відео → вставки (у порядку масиву) → titles → субтитри.
- Схема: `VIDEO-EDITING-TOOLKIT/schemas/edit-plan.schema.json`.

## Два замки перед рендером

1. **Hard Render Lock субтитрів** (без змін, перевіряється першим): `SUBTITLES_APPROVED` або `NO_SUBTITLES_APPROVED` з SHA-256 вихідного відео й точного JSON субтитрів.
2. **Погодження вставок** (`job/overlay-approval.json`): множина `approved_overlay_ids` має **точно** дорівнювати множині `id` у плані, і `composition_sha256` має збігатися. Хеш покриває: вставки після застосування дефолтів (у порядку), склейки, zoom, fps, розмір кадру, ефективні параметри titles (текст, час, позиція, розмір і колір шрифту, вміст файлу шрифту, обведення), SHA-256 вихідного відео, SHA-256 кожного використаного asset і версію рендерера вставок. Субтитри в хеш не входять — у них окреме погодження.

Помилки: `E_OVERLAY_NOT_APPROVED` (немає погодження або вставка не погоджена), `E_OVERLAY_APPROVAL_INCOMPLETE` (`--approve-ids` не збігається з планом; нічого не записано), `E_APPROVAL_STALE` (набір змінився або змінився компонент; повідомлення називає, який саме).

Відома межа: параметри titles для хешу обчислює `media_overlays.title_params`, яка повторює константи `command_render`. Якщо змінюється малювання titles у рендері, треба збільшити `TITLE_RENDERER`. Спільної функції для рендера й хешу (як у дизайні Phase 1) поки немає.

## Критерії приймання (перевіряються автоматично)

- Без ключа пошук чесно недоступний і не робить запитів; власні файли працюють.
- Ключ не потрапляє у файли результатів і повідомлення про помилки.
- GIPHY отримує лише точний запит, порядок збережено, рейтинг передається, `r` відхиляється, атрибуція є в результатах і маніфесті.
- Завантаження лише з `--confirm-user-approval`, лише зі свіжих результатів, лише з allowlist-хостів, з повною перевіркою файлу; без часткових файлів; тимчасові URL не зберігаються.
- Вихідні шляхи нових команд у репозиторії мають бути git-ignored.
- Рендер: спершу замок субтитрів; без погодження вставок — відмова; часткове погодження неможливе; будь-яка зміна композиції — `E_APPROVAL_STALE`; погоджена вставка справді з'являється в кадрі лише у своєму проміжку (піксельна перевірка на синтетичному відео); `validate` проходить.
- Плани версії 1 рендеряться як раніше; `smoke_render.sh` проходить.

## Відомі обмеження

- Реальний пошук GIPHY з ключем, справжнє відео учасника, перегляд результату людиною і доставка MP4 у чат з вставками — **NOT RUN**.
- Захищена форма network secret додає заголовок, а GIPHY документує `api_key` у параметрі адреси; рекомендовано змінну середовища (див. [GIPHY-TERMS-REVIEW.md](GIPHY-TERMS-REVIEW.md)).
- Анімований WebP і MKV не підтримуються. Звук вставок не міксується. Немає split-screen, масок, трекінгу обличчя, автоматичного уникнення субтитрів — розміщення перевіряється через `contact-sheet` і власним оглядом.
- Пошук лише GIF через GIPHY. Немає стокових відео, Tenor чи B-roll-пошуку. Завантаження з YouTube/TikTok є (`asset-add`), але в перевіреній хмарній сесії обидві платформи блокували запити; Instagram не підтримується.
- Атрибуція GIPHY у самому відео не додається автоматично.
- Правові питання щодо GIPHY не вирішені (див. огляд).

## Походження

Перенесено й адаптовано з неслитих гілок `claude/gifted-bell-5d5zyr` (містить усі 28 комітів `feature/effect-slash-commands` і ще 12 новіших): адаптер провайдера, захищений HTTP, розширення запитів EN/UK, імпорт/перевірка/обрізання/очищення файлів, огляд правил GIPHY, частина дизайну Phase 1 (точне погодження вставок і хеш композиції).

Нове в цьому перенесенні: GIPHY-адаптер з ключем учасника, `media-fetch`, `asset-preview`, рендер вставок у V1 (`media_overlays.py`), перевірка git-ignored шляхів.

Не перенесено: виправлення міксу SFX (робиться окремо); slash-команди для 17 ефектів і 11 «експертних» ефектів, матриця можливостей, P0-протокол і довгі специфікації Phase 0–3 — вони описували стан main на 87 комітів старіший і нереалізовані ефекти.
