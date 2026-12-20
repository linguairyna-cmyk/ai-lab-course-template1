# Video Editing Toolkit — V1

Невеликий FFmpeg-based набір інструментів для монтажу Reels у **Claude Code cloud sessions**. GitHub зберігає код, налаштування, схеми й тести. Монтаж виконується у віддаленій хмарній сесії Claude Code, а не на Mac користувача й не в окремому застосунку.

## Що входить у V1

- Перевірка технічних параметрів відео через ffprobe.
- Розпізнавання мовлення через multilingual faster-whisper із таймкодами сегментів і слів.
- Словник термінів (`--glossary`) і автоматичне позначення сумнівних слів [у квадратних дужках] з окремим списком для перевірки.
- Чернетка плану склейок за реальними паузами (`suggest-cuts`), яка не ріже всередині субтитрів; слова-паразити й повтори — лише як кандидати.
- Take Selector V1 (`scripts/take_selector.py`): знаходить у транскрипції повторні дублі однієї фрази й пропонує, який залишити. Лише пропозиція: нічого не вирізає й не змінює субтитри.
- Mistake Finder (`scripts/mistake_finder.py`): запинки («я я»), обірвані слова, хибні початки фраз і слова-паразити з позначкою, чи склейка буде в паузі, чи всередині фрази. Лише пропозиція.
- Мова відео зберігається один раз (`video_language` у профілі) і сама передається в транскрипцію; `font-check` перевіряє, що шрифт малює всі літери цієї мови.
- Автоматична перевірка Плану графіки (`check-graphic-plan`) і контактний аркуш кадрів (`contact-sheet`).
- Обов'язкове явне погодження субтитрів перед будь-яким рендером. Погодження прив'язується до SHA-256 вихідного відео та точного JSON субтитрів.
- Субтитри ASS: білий текст, золоті голосові наголоси (#FFC95C), Great Vibes для фрагментів, які позначені курсивом у погодженому Плані графіки.
- Вирізання визначених фрагментів, помірні punch-in zoom 1.00–1.25, прості текстові заголовки.
- Додавання лише явно запланованих SFX з наданих або ліцензованих аудіофайлів.
- Експорт вертикального MP4 1080×1920, H.264/AAC та базова технічна перевірка.
- Студія мемів і GIF: GIF/відео/картинки учасника з комп'ютера, Google Drive, прямого https-посилання або одного відео YouTube/TikTok (`asset-add`), необов'язковий пошук GIF через GIPHY з власним ключем учасника, вставки поверх відео лише після окремого погодження (розділ нижче).

V1 навмисно є простим монтажним інструментом, а не повноцінним нелінійним відеоредактором. Він не генерує B-roll, складні 3D-сцени, автоматичне відстеження облич, складні маски/ротоскопіювання чи довільні ефекти з референсів. Складні motion graphics залишаються наступним етапом після перевірки простого циклу.

## Середовище виконання

Запускай Toolkit лише в підтримуваній **Anthropic-hosted Claude Code cloud session**, підключеній до цього GitHub-репозиторію. Не проси користувача встановлювати FFmpeg або запускати скрипти на своєму Mac.

Початкове налаштування в новій хмарній сесії:

    bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh

Скрипт встановлює FFmpeg/FFprobe, системні шрифти, Python virtual environment, faster-whisper та Great Vibes у хмарному середовищі. Модель faster-whisper завантажується під час першої транскрипції. Для встановлення потрібен доступ до пакетних і model/font host. Якщо середовище не дозволяє встановлення або завантаження, повідом точний blocker; не заявляй, що середовище готове.

## Вхідне відео й доставка результату

Затверджений напрямок продукту: Google Drive — лише джерело вихідного відео; готовий MP4 повертається **в той самий чат Claude Code**, де користувач дав завдання.

**Посилання на файл у Google Drive (основний спосіб).** Учасник відкриває доступ до відеофайлу «Усі, хто має посилання» (Anyone with the link, роль «Читач») і надсилає звичайне посилання в чат. Команда `fetch-drive` завантажує файл у хмарну сесію без Google-акаунта, OAuth чи API-ключа:

    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py fetch-drive "<посилання>" --out VIDEO-EDITING-TOOLKIT/job/source.mp4 --manifest VIDEO-EDITING-TOOLKIT/job/drive-download.json

- Приймає посилання `…/file/d/<id>/view?usp=sharing`, `open?id=`, `uc?id=`, `drive.usercontent.google.com/download?id=` або сам ID файлу.
- Великі файли: сама проходить сторінку Google «не вдається перевірити на віруси».
- Якщо Google повертає сторінку замість файлу (доступ не відкритий, ліміт завантажень, папка, видалений файл), команда завершується з кодом 2 і українським поясненням, що саме змінити — передай його учаснику.
- Пише в `<out>.<хеш>.part`, перевіряє вільне місце, докачує після обриву (повторний запуск продовжує з місця зупинки), звіряє розмір із заявленим Google, перевіряє, що це відео (ffprobe, а без нього — сигнатура файлу), і лише потім перейменовує в `<out>`.
- Відмовляється писати у шлях, який Git не ігнорує; використовуй `VIDEO-EDITING-TOOLKIT/job/`.
- Папки не підтримуються: потрібне посилання на кожен відеофайл окремо. Google не дає контрольної суми для публічних завантажень, тому цілісність перевіряється розміром і читанням файлу як відео; sha256 записується в manifest.
- Після завантаження порадь учаснику повернути доступ «Обмежений», якщо файл не має лишатися відкритим.

Інший шлях — файл, який авторизований Drive connector або інший підтримуваний механізм уже поклав у поточну хмарну сесію. OAuth-доступу до приватних файлів, watcher або автоматичного опитування папки V1 не має. Не додавай відео до GitHub.

Після рендерингу та успішної перевірки Claude Code має прикріпити файл VIDEO-EDITING-TOOLKIT/dist/final.mp4 безпосередньо в цей самий чат, використовуючи підтримуваний host file-transfer механізм. GitHub Actions artifact, посилання на Google Drive або зовнішній URL не є заміною такої доставки. Доступність вкладень потрібно перевірити в реальному акаунті/host користувача. Якщо Claude Code не може повернути MP4 attachment у цей чат, повідом, що доставка заблокована, і не заявляй про завершення.

## Робочий процес

1. Отримай відеофайл: за посиланням Google Drive командою `fetch-drive` (див. вище) або через підтримуваний connector/file transfer. Зберігай його поза Git, у тимчасовій папці VIDEO-EDITING-TOOLKIT/job/source.mp4.
2. Перевір відео:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py inspect --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --output VIDEO-EDITING-TOOLKIT/job/video-metadata.json

3. Створи транскрипцію:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py transcribe --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --output VIDEO-EDITING-TOOLKIT/job/transcript.json

   Модель за замовчуванням — `large-v3-turbo` (~1,6 ГБ, завантажується один раз під час setup; найточніша для української). Якщо її не вдалося завантажити, команда попереджає й переходить на `small`. Іншу модель можна задати через `--model small|medium|…`.

   Мова: `--language uk|en|pl…|auto`; без нього — змінна `VIDEO_LANGUAGE`, далі поле `video_language` у `.user-profile/profile.json`, далі автовизначення. Команда друкує, яку мову й звідки взято. Це машинна чернетка, не підтверджений текст.

   **Словник термінів.** Якщо є `.user-profile/video-glossary.txt` (шаблон: `PERSONAL-PROFILES/video-glossary.template.md`), додай `--glossary .user-profile/video-glossary.txt`. Терміни передаються розпізнаванню як підказка; рядки `неправильно -> Правильно` замінюються автоматично й показуються окремим списком.

   **Сумнівні слова.** Поруч із transcript.json з'являється transcript.review.md: таблиця `# | Час | Текст`, де слова з ймовірністю нижче 60% (`--uncertain-threshold`) уже взяті в [квадратні дужки], список сумнівних слів із часом і список замін за словником. Терміни зі словника в дужки не беруться. Таблицю можна перебудувати без повторного розпізнавання:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py review --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --glossary .user-profile/video-glossary.txt --output VIDEO-EDITING-TOOLKIT/job/transcript.review.md

3b. **Запинки й хибні початки (Mistake Finder).**

    python3 VIDEO-EDITING-TOOLKIT/scripts/mistake_finder.py --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --output VIDEO-EDITING-TOOLKIT/job/mistakes.json

   Поруч з'явиться mistakes.report.md: що прибрати, що лишається, тип (запинка, обірване слово, хибний початок, паразит), склейка «у паузі» чи «усередині фрази» й порада. Паразит, що зливається з наступним словом, позначається «залишити»: склейка обрізала б сусіднє слово. Повтор із комою («Ніколи, ніколи») — «вирішити на слух». Модуль нічого не вирізає й не змінює субтитри. Голос ніколи не пришвидшується, якщо людина сама не попросила. Правила — `.claude/skills/video-studio/references/editing-rules.md`.

3a. **Повторні дублі (Take Selector).** Якщо людина перезаписувала фрази, проаналізуй транскрипцію:

    python3 VIDEO-EDITING-TOOLKIT/scripts/take_selector.py --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --output VIDEO-EDITING-TOOLKIT/job/take-analysis.json

   Поруч з'явиться take-analysis.report.md: групи схожих фраз із таймкодами, оцінка кожного дубля й пропозиція («залишити», «кандидат на вилучення» або «порівняти вручну», якщо різниця оцінок менша за 3 бали). Оцінка враховує лише текст і впевненість розпізнавання (паразити, повтори слів, маркери самовиправлення, завершеність речення) — не інтонацію, міміку, кадр чи звук. Покажи таблицю людині разом із чернеткою субтитрів; рішення приймає вона. Модуль не змінює відео, субтитри, погодження чи edit plan, а `edit_decisions.cuts` у JSON завжди порожній. Деталі: TAKE-SELECTOR-V1.md.

4. Підготуй повний текст субтитрів із таймкодами з транскрипції та покажи його користувачеві в чаті. Не перекладай, не переписуй і не покращуй слова спікера. Сумнівні місця позначай у квадратних дужках. Дочекайся явного погодження саме цієї версії або явного рішення не додавати субтитри.

   Формат approved_subtitles.json:

    {
      "version": 1,
      "language": "en",
      "segments": [
        {
          "start": 0.8,
          "end": 2.6,
          "parts": [
            {"text": "The first phrase ", "style": "normal"},
            {"text": "with vocal emphasis", "style": "gold"}
          ]
        }
      ]
    }

   Стилі: normal, gold, script, gold_script. Використовуй script лише для фрагментів, які в погодженому Плані графіки явно мають бути набрані Great Vibes. Звичайні субтитри не перетворюй автоматично на курсив.

5. Зафіксуй рішення тільки після явного погодження в чаті:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py approve --source VIDEO-EDITING-TOOLKIT/job/source.mp4 --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json --approval VIDEO-EDITING-TOOLKIT/job/subtitle-approval.json --confirm-user-approval

   Якщо користувач явно обирає відео без субтитрів, використовуй --no-subtitles замість --subtitles. Не вважай мовчання або початкову згоду на монтаж погодженням субтитрів.

6. Склади VIDEO-EDITING-TOOLKIT/job/edit-plan.json. Таймкоди cuts і zoom_events задаються відносно вихідного відео; titles і SFX — відносно фінальної монтажної шкали часу:

    {
      "version": 1,
      "fps": 30,
      "cuts": [{"start": 8.2, "end": 8.8}],
      "zoom_events": [{"start": 12.0, "end": 15.0, "zoom": 1.08}],
      "titles": [{"start": 0.4, "end": 2.5, "text": "A short hook", "position": "top"}],
      "sfx": [{"path": "VIDEO-EDITING-TOOLKIT/assets/sound-effects/whoosh.wav", "at": 2.4, "volume": 0.16}]
    }

   **Рух камери.** Подія `zoom_events` може мати `move`: `hold` (звичайне наближення, як раніше), `push` (повільний наїзд до `zoom`), `pull` (від'їзд з `zoom` до 1.0), `jerk` (ривок до деталі за 0.3 с із коротким трусінням), `pan` (панорама при сталому `zoom` від `from_anchor` до `anchor`). `anchor` — точка інтересу `{"x": 0–1, "y": 0–1}`, яка лишається на місці, поки кадр збільшується (за замовчуванням центр). Рух потребує `zoom` ≥ 1.05, ривок — щонайменше 0.5 с. Приклад: `{"start": 4.0, "end": 5.2, "zoom": 1.2, "move": "jerk", "anchor": {"x": 0.7, "y": 0.35}}`. Рух малює V1 `render` (і рушій); V2 `render` поки показує такі події як звичайне наближення в центр.

   **Чистий голос.** `"voice": {"clean": true}` у плані вмикає обробку голосу під час рендера: зріз гулу нижче 80 Гц, м'який де-есер, менше «бубнявості» (250 Гц), трохи чіткості (3,5 кГц) і м'який компресор. Вихідне відео не змінюється, швидкість і тривалість теж; без поля або з `false` лишається оригінальний звук (так і скасовують). Шумоподавлення немає: воно змінює сам голос. Гучність після цього вирівнює `--target-lufs -14` (−14 LUFS, пік −1 dBTP — рівень, який найчастіше радять для Instagram Reels; офіційної вимоги Instagram не публікує). Перевірено лише на синтетичному звуці; на справжньому голосі треба послухати.

   **Чернетка склейок.** Після погодження субтитрів:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py suggest-cuts --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --output VIDEO-EDITING-TOOLKIT/job/edit-plan.draft.json

   Команда знаходить паузи через FFmpeg silencedetect (за замовчуванням тихіше −35 dB і довше 0.3 с) і, якщо передано `--transcript`, за таймінгами слів між фразами (так знаходяться й паузи, які приховує шум кімнати), лишає запас 0.15 с біля слів і ніколи не ріже всередині сегментів субтитрів. Слова-паразити («еее», «um») і повтори («я я») лише перелічуються як кандидати: щоб їх прибрати, треба змінити сегментацію субтитрів і отримати нове погодження. Звіт edit-plan.draft.report.md показуй людині; після правок перенеси cuts в edit-plan.json. Це пропозиція, а не погоджений монтаж. Щоб паузи між фразами можна було вирізати, `transcribe` робить чернетку фраз точно по голосу (від першого до останнього слова) і ділить фразу там, де між словами пауза від 0.35 с (`--split-gap`, 0 — не ділити). Поріг тиші за замовчуванням `auto`: його виміряно під шум кімнати цього запису (`--noise-db -35` — задати вручну). Після рендеру `check-pace --video dist/final.mp4` прослуховує готовий ролик і показує всі паузи довші за 0.3 с (FAIL); їх прибирають до показу. У чернетці субтитрів кожне «еее»/«um» — окрема фраза: якщо її видалити при погодженні, `suggest-cuts --transcript … --subtitles …` вирізає цей звук разом із паузою навколо. `scripts/job_memory.py` зберігає текстові файли монтажу між чатами (автоматично після кожної відповіді; `list` / `restore` / `verify`), відео — ніколи.

   **Паузи в V2.** Після першої версії людина сама керує паузами на сторінці «Перегляд ролика», блок «Паузи»: «Більше повітря» / «Як зараз» / «Щільніше», повернути чи прибрати окрему паузу. Дані для блоку — `v2/v2_toolkit.py pause-data`, застосування вибору до плану — `pause-apply` (лише тиша між фразами, голос не пришвидшується, вставки й ефекти лишаються на тих самих словах). Процес — `.claude/skills/video-studio-v2/SKILL.md`, розділ «Pauses on the page».

   **Дублі в чернетці склейок.** Додай `--take-analysis VIDEO-EDITING-TOOLKIT/job/take-analysis.json`. Дубль потрапляє в чернетку склейок (причина «дубль») лише тоді, коли людина вже прибрала його текст із субтитрів і погодила цю нову версію, а інший дубль тієї самої групи в субтитрах лишився. Склейка не перетинає погоджені сегменти субтитрів; аналіз, зроблений для іншого відео (інший SHA-256), відхиляється. Межі дубля — за таймкодами слів, тож перевір їх на слух.

   **Запинки в чернетці склейок.** Додай `--mistakes VIDEO-EDITING-TOOLKIT/job/mistakes.json`. Місце потрапляє в чернетку (причина «запинка / хибний початок») лише тоді, коли його час уже поза погодженими сегментами субтитрів: людина погодила його прибрати, сегмент поділено, нову версію погоджено. Аналіз для іншого відео відхиляється.

   **Шрифт і літери мови.** Перед рендером із новим шрифтом:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py font-check --font "Montserrat" --font "Great Vibes"

   FAIL — шрифт не встановлено або він не малює якусь літеру мови відео (список літер друкується).

   Cuts мають бути обрані у справжніх паузах і не повинні перетинати погоджений сегмент субтитрів. Renderer перевіряє конфлікт із сегментами субтитрів, а suggest-cuts знаходить паузи акустично; однак тихе мовлення може виглядати як тиша, тож перед рендером перевір запропоновані склейки. Zoom обмежений 1.00–1.25. Час titles і SFX вказується за фінальною монтажною шкалою. SFX має бути наданий користувачем або належно ліцензований та внесений до ASSET-LICENSES.md. Порожній масив sfx — нормальний варіант.

7. **Перевір План графіки** (збережи таблицю в VIDEO-EDITING-TOOLKIT/job/graphic-plan.md):

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py check-graphic-plan --plan-md VIDEO-EDITING-TOOLKIT/job/graphic-plan.md --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json --video VIDEO-EDITING-TOOLKIT/job/source.mp4 --edit-plan VIDEO-EDITING-TOOLKIT/job/edit-plan.json

   FAIL (код виходу 1): не рівно 4 колонки або інші назви колонок; збій нумерації; нечитабельний час; прогалина чи накладка між рядками; план не починається з 0:00 або не доходить до кінця ролика (тривалість після склейок); рядок довший за 6 с; порожня «Камера / ефект»; текст субтитрів у плані не збігається з погодженим (порівнюються слова, без розмітки ** і *). WARN: рядок довший за 4 с. Не перевіряється: доречність ефектів і чи збігаються золоті слова з наголосами голосу.

8. Перевір, що жодне слово не вирізано випадково (має бути 0; слова з дублів, помилок, «еее» й повторів, які прибрала людина, лише перелічуються):

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/v2/v2_toolkit.py check-words --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --plan VIDEO-EDITING-TOOLKIT/job/edit-plan.json --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json

   Запусти рендер та перевір MP4 (`validate` також ловить чорний хвіст наприкінці, тишу замість звуку й тривалість, що не збігається з планом):

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py render --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --plan VIDEO-EDITING-TOOLKIT/job/edit-plan.json --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json --approval VIDEO-EDITING-TOOLKIT/job/subtitle-approval.json --output VIDEO-EDITING-TOOLKIT/dist/final.mp4 --target-lufs -14
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py validate --input VIDEO-EDITING-TOOLKIT/dist/final.mp4 --output VIDEO-EDITING-TOOLKIT/dist/qc-report.json --expected-duration <тривалість після склейок>

   Додатково (порадча перевірка, не замінює `validate`): що відбувається з картинкою й звуком у часі. Статичний кадр довше 4 с, застиглі кадри, різкий спалах, тиша посеред ролика й гучність поза −14 LUFS ±2 — WARN; чорна вставка посеред ролика від 0,5 с, true peak вище −0,5 dBTP, розбіжність тривалості звуку й відео, змінна частота кадрів — FAIL. Статичний план — дозволене творче рішення, тому лише WARN. Пороги статичного кадру підібрано на синтетичних кліпах; на справжніх записах їх ще треба звірити:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/frame_check.py --input VIDEO-EDITING-TOOLKIT/dist/final.mp4 --output VIDEO-EDITING-TOOLKIT/dist/frame-check.json

   Для погодженого варіанта без субтитрів пропусти параметр --subtitles під час рендера. Не доставляй відео, якщо технічна перевірка не пройшла. Ручний перегляд MP4 також обов'язковий: автоматичний PASS не доводить естетичну якість, точність усіх таймкодів або відсутність візуальних артефактів.

9. **Контактний аркуш кадрів** — один кадр із середини кожного рядка Плану графіки (або `--every 3` секунди):

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py contact-sheet --input VIDEO-EDITING-TOOLKIT/dist/final.mp4 --graphic-plan VIDEO-EDITING-TOOLKIT/job/graphic-plan.md --output VIDEO-EDITING-TOOLKIT/dist/contact-sheet.png

   Переглянь аркуш сам (ритм, субтитри поверх облич, чорні кадри) і покажи його людині разом із MP4. Це прев'ю, а не заміна перегляду ролика.

10. Поверни VIDEO-EDITING-TOOLKIT/dist/final.mp4 як вкладення в цей самий чат Claude Code разом із точною чотириколонковою таблицею Плану графіки та окремим Sound Design Plan. Не використовуй GitHub Actions artifacts чи Drive як місце доставки готового ролика.

## Motion Effects (окремий модуль, частково)

`scripts/motion_effects.py` рендерить **12 з 18** ефектів зі специфікації `08-VIDEO-STUDIO/MOTION-EFFECTS-ENGINE-INTEGRATION.md`:

- 3 прості FFmpeg-наближення без маски (V1): `digital-zoom`, `zoom-through-cut`, `checklist`.
- 9 ефектів із маскою людини (person matte): `text-behind-head`, `headline-wall`, `couch-wall`, `green-screen`, `chart-grow`, `frame-break`, `cover-story`, `doodle-boil`, `paper-cut`.

`orbit`, `vertigo`, `glass-type` спробувано й залишено нереалізованими: на реальних кадрах вони виглядали погано (причина — у `list`). `ui-world`, `phone-mockup`, `pull-back-reveal` потребують upstream Chrome-рушія, якого немає. Запит на будь-який із них завершується помилкою `not implemented`.

    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py check
    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py list
    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py preview --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --effect checklist --items "Крок 1|Крок 2|Крок 3" --at "<фраза>" --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --approval VIDEO-EDITING-TOOLKIT/job/subtitle-approval.json --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json

### Маска людини (person matte)

Модель — MODNet (Apache-2.0, ONNX, лише CPU). Вона не входить у репозиторій: `matte-setup` (або `setup_cloud_environment.sh`) завантажує її в `~/.cache/ai-lab-video/models/` за закріпленим URL і перевіряє SHA-256. Пакети — окремо в `requirements-matte.txt`. Ліцензії й бенчмарк — у `THIRD-PARTY-NOTICES/person-matte-NOTICE.md`.

    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py matte-setup
    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py matte --input VIDEO-EDITING-TOOLKIT/job/source.mp4
    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py preview --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --effect text-behind-head --text "ФОКУС" --start 12.4 --approval VIDEO-EDITING-TOOLKIT/job/subtitle-approval.json --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json

- `matte` рахує маску один раз для кожного відео: lossless-кеш (FFV1, 540×960) у `job/matte/<sha>-modnet-matte-v1/`, з часовим згладжуванням і уточненням країв (guided filter). Також пише QA-аркуш `matte-qa.png` (фон підфарбований пурпуровим, контур жовтий). Відео команда не рендерить і Hard Render Lock не потребує.
- Швидкість на 4 vCPU: близько 8 кадрів/с, тобто ~5–6 хв на 90-секундний ролик. Прев'ю ефекту на 5 с займає ~10–30 с.
- Шари йдуть у такому порядку: фон → графіка позаду → людина (маска) → графіка спереду → субтитри (ASS).
- Увесь контент дає людина: `--text`, `--items`, `--images` (лише її фото/скріни), `--background` (лише її фон), `--values` (лише її перевірені числа, без них `chart-grow` відмовляє). Двигун нічого не вигадує.
- Ефект відмовляє з поясненням, якщо кадр не підходить: текст ховається за головою (видно < 70 %), немає вільного фону для карток, голова надто низько для `frame-break` тощо.
- **Перевір очима QA-аркуш і кожне прев'ю:** краї волосся, руки й пальці, швидкі рухи й повороти, окуляри, мікрофон. Стіл чи крісло, яких торкається людина, модель може вважати частиною людини.

Також є `compare`, `preview-all` (лише V1-ефекти) і `apply --confirm-effect-approval`. Усі команди, що пишуть відео, проходять той самий Hard Render Lock, що й `render`. Прев'ю пишуться в `job/motion-effects/`, `apply` — у `dist/motion-<id>.mp4`; оригінальний звук зберігається. `apply` дає окремий MP4 на шкалі вихідного відео: поєднання зі склейками `render` ще не реалізоване. Деталі й обмеження — у специфікації.

**Дані для сторінки «Перегляд ролика» (V2, `v2_toolkit.py page-data`).** Після кожної версії одна команда готує для сторінки все, що потрібно для живого прев'ю стилів субтитрів. Це копія тієї самої версії без вшитих субтитрів (`clean.mp4`, 540×960, до 20 MiB, лише для перегляду, не для доставки), погоджені субтитри з часом слів, розкладка чотирьох готових стилів і склейки. Без копії без субтитрів старі субтитри видно під прев'ю нового стилю.

**Приклади стилів субтитрів для чату (V2, `v2_toolkit.py style-samples`).** Після погодження субтитрів робить коротке (5 с) відео й кадр кожного готового стилю на відео людини, з погодженими субтитрами й кольором наголосу з її дизайн-системи (`--accent "#RRGGBB"`), і аркуш `sheet.png` для порівняння. Діє той самий замок погодження субтитрів. Це лише для вибору стилю в чаті, не доставка; файли лишаються в ігнорованій `job/`.

**Усі стилі субтитрів у русі (V2, `v2_toolkit.py style-demo --accent "#RRGGBB" --output job/style-demo.mp4`).** Коротке відео (близько 7 с): чотири готові стилі поруч на прикладі слів, з підписами українською й кольором наголосу з дизайн-системи людини. Claude надсилає його в чат одразу після погодження тексту субтитрів, щоб людина обрала стиль. Відео людини не потрібне; це не доставка.

**Субтитри на своєму місці (V2, `v2/subtitle_fit.py`).** Під час кожного рендера V2 з субтитрами студія малює готові субтитри тим самим libass і тими самими шрифтами на прозорому кадрі й вимірює реальну рамку кожного субтитру: усі рядки, плашки, обведення. Субтитр має триматися щонайменше 24 px від країв кадру й не заходити в зони інтерфейсу Instagram. Перевірка обличчя (той самий YuNet) бере кадри під кожним субтитром: якщо текст накриває обличчя, субтитр переїжджає трохи вище або нижче, тобто туди, де переміщення коротше й лишається вільна смуга. Субтитр, що не вміщується, малюється меншим (90 → 80 → 70 %) і вимірюється знову. Слова, порядок і час не змінюються. Якщо після 70 % субтитр усе одно не вміщується, рендер не запускається, і студія називає таймкоди: вирішує людина (`--allow-subtitle-issues` додаємо лише після її згоди). Звіт `--subtitle-fit-report`. `--subtitle-sheet <png>` після рендера складає контрольний аркуш: по одному кадру готового ролика на кожен субтитр, де червоним позначено зони Instagram, помаранчевим рамку субтитру, а зеленим обличчя. Людина один раз переглядає його очима перед тим, як забрати файл. Під час повноекранних вставок, ефектів із мовцем у фігурі і без моделі облич обличчя не перевіряється: звіт так і пише, а ці місця переглядаємо очима.

**Кадри для перевірки перед відправкою (V2).** `--review-sheet <png>` після рендера складає ще один аркуш: по одному підписаному кадру готового ролика на початку, одразу після кожної склейки, на кожному переході, вставці, ефекті й заголовку та в кінці. Claude переглядає його очима перед тим, як показати версію чи надіслати MP4: чорний чи застиглий кадр після склейки, вставка чи ефект не на своєму місці, заголовок на обличчі, неправильний останній кадр. Це перевірка для Claude, людині аркуш не надсилається.

**Face check (V1-ефекти з графікою спереду).** Перед прев'ю чи `apply` ефектів `checklist` і `digital-zoom --text` студія бере ~8 кадрів вікна ефекту, шукає обличчя (YuNet, MIT, ~0,2 МБ) і ставить панель або підпис туди, де вони не закривають обличчя: угорі або нижче, над субтитрами. Якщо вільного місця немає, рендер не запускається; `--allow-face-overlap` можна додати лише після згоди людини, `--no-face-check` вимикає перевірку. Без ваг моделі перевірка не запускається, і звіт чесно пише «NOT RUN». Це вибірка кадрів, а не покадровий трекінг, тому прев'ю все одно переглядаємо очима. Matte-ефекти face check не використовують.

    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py face-setup
    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py face-check --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --start 10 --end 14

## Мікс SFX і гучність голосу

Аудіограф будує функція `build_audio_filter()` у `scripts/video_toolkit.py`. У `amix` потрапляють лише змонтований оригінальний звук (`[acat]`) і явно перелічені SFX-входи. Будь-який майбутній беззвучний оверлей (GIF, зображення, відео без звуку) не може додати вхід в аудіограф: функція приймає тільки SFX-події з їхніми індексами входів і відхиляє вхід 0 та дублікати.

**Виправлений дефект (2026-12-02).** Раніше мікс із SFX мав вигляд `amix=inputs=N:duration=first:dropout_transition=0,alimiter=limit=0.95`. Перевірено вимірюваннями на синтетичному звуці (FFmpeg 6.1.1):

- `amix` типово працює з `normalize=1` і множить кожен вхід на 1/(кількість активних входів). `adelay` робить SFX «активним» (тишею) від t=0, тому голос був тихіший на ~6 дБ (1 SFX) або ~12 дБ (3 SFX), доки не закінчився останній SFX, а потім стрибком повертався. Це головна причина.
- `dropout_transition=0` робив цей стрибок миттєвим. Значення 2 не виправляє проблему, лише розтягує зміну гучності на 2 секунди.
- `alimiter` типово має `level=1` (auto-level) і додавав +0,45 дБ (×1/0,95) до всього звуку. Також `latency=0` зсував звук на 5 мс (240 семплів при 48 кГц) відносно відео.
- `aresample=48000` на гучність не впливає (0,00 дБ).

Новий ланцюжок: `amix=inputs=N:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95:level=0:latency=1`. Кожен SFX додається з тією гучністю, що вказана в плані (`volume`), голос не змінюється, лімітер обмежує лише піки вище 0,95. Рендер без SFX не змінився: `[acat]aresample=48000[aout]` (декодований звук і відео побайтно збігаються з попередньою версією).

Вплив на старі ролики: у нових рендерах із SFX голос і SFX звучать на ~6 дБ (при 3 SFX — до ~12 дБ) гучніше, ніж у роликах, змонтованих до виправлення, тобто так само гучно, як в оригіналі. Співвідношення SFX і голосу в момент звучання SFX не змінилося. Якщо SFX тепер здається занадто гучним, зменш `volume` у плані.

Виміри: різниця рівня голосу (RMS) з оригіналом, 440 Гц «голос», SFX 880 Гц 0,25 с, `volume` 0.1.

| Сценарій | Вікно | До виправлення | Після |
|---|---|---|---|
| 1 SFX на 3,0 с | 0,5–1,0 с (до SFX) | −5,58 дБ | 0,00 дБ |
| 1 SFX на 3,0 с | 3,5–4,0 с (після SFX) | +0,45 дБ | 0,00 дБ |
| 3 SFX (1,5 / 3,0 / 4,5 с) | 0,5–1,0 с | −11,60 дБ | 0,00 дБ |
| 3 SFX | 2,0–2,5 с | −9,10 дБ | 0,00 дБ |
| 3 SFX | 3,5–4,0 с | −5,58 дБ | 0,00 дБ |
| 3 SFX | 5,0–5,5 с | +0,45 дБ | 0,00 дБ |
| 1 SFX на 5,85 с (кінець ролика) | 0,5–1,0 і 5,0–5,5 с | −5,58 дБ | 0,00 дБ |
| Зсув звуку в часі | — | 240 семплів (5 мс) | 0 |

Регресійні тести: `tests/test_sfx_mix_loudness.py` (лише синтетичні сигнали FFmpeg lavfi). Вони перевіряють рівень голосу до, під час і після SFX із допуском 0,1 дБ на рівні фільтра і 0,5 дБ після повного рендера в AAC; один і кілька SFX, SFX, що перекриваються, SFX наприкінці ролика, гучний SFX, зсув у часі, незмінний граф без SFX та те, що беззвучний вхід не змінює звук. Тест на старому ланцюжку відтворює дефект.

## Нарізка + озвучка і кліп-хук (`assemble-voiceover`)

Для двох типів ролика, які звичайний `render` сам не збирає:
- **нарізка + озвучка** — кілька власних кліпів учасника, поверх яких іде окремий файл голосу (m4a, mp3, wav або відео з голосом);
- **експертне відео з кліпом-хуком** — окремий короткий кліп на початку, далі саме експертне відео синхронно з його голосом (спеціальна назва кліпу `VOICE`).

Команда склеює кліпи за погодженою монтажною таблицею в **один проміжний** MP4 1080×1920, звук якого — погоджений голос. Далі працює звичайний `render` (субтитри, написи, мем-вставки, SFX) під тим самим Hard Render Lock.

    # 1. Голос: розшифровка (аудіофайл без картинки підтримується) і погодження субтитрів у чаті
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py transcribe --input job/voice.m4a --output job/transcript.json
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py approve --source job/voice.m4a --subtitles job/approved_subtitles.json --approval job/subtitle-approval.json --confirm-user-approval
    # 2. Погоджена в чаті монтажна таблиця -> job/montage-plan.json; склейка
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py assemble-voiceover --voice job/voice.m4a --montage job/montage-plan.json --subtitles job/approved_subtitles.json --approval job/subtitle-approval.json --output job/assembled.mp4 --derived-approval job/assembled-approval.json --confirm-montage-approval --confirm-rights
    # 3. Звичайний рендер склеєного файлу з похідним погодженням
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py render --input job/assembled.mp4 --plan job/edit-plan.json --subtitles job/approved_subtitles.json --approval job/assembled-approval.json --output dist/final.mp4 --target-lufs -14

Монтажна таблиця (`schemas/montage-plan.schema.json`):

    {"version": 1, "mode": "voiceover", "clip_audio": "mute",
     "segments": [
       {"id": "hook", "start": 0, "end": 2.5, "clip": "job/clips/01.mp4", "clip_in": 0.5, "role": "hook"},
       {"start": 2.5, "end": 5.0, "clip": "job/clips/02.mov", "clip_in": 1.0, "zoom": 1.1},
       {"start": 5.0, "end": 8.4, "clip": "job/clips/03.mp4"}
     ]}

Правила, які перевіряє команда:
- спершу замок субтитрів голосу (точний SHA-256 голосу й файлу субтитрів); без нього нічого не склеюється;
- `--confirm-montage-approval` — лише після явного погодження саме цієї таблиці в чаті; `--confirm-rights` — лише після відповіді учасника, що кліпи власні або є дозвіл;
- відрізки покривають голос від 0 до кінця без пропусків і накладок, кожен ≥ 0,5 с і вміщається в свій кліп;
- `VOICE` дозволений лише для голосу з картинкою і лише з `clip_in == start` (губи синхронні з голосом);
- звук кліпів вимкнений (`mute`, типово) або тихо фоном (`background`, гучність ≤ 0,3); рівень голосу не змінюється (моно-голос дублюється в обидва канали, а не приглушується на −3 дБ; `amix normalize=0`);
- після склейки тривалість звіряється з голосом, і пишеться похідне погодження `assembled-approval.json` (той самий статус і файл субтитрів, SHA-256 склеєного файлу, посилання на голос і таблицю). Початкове погодження голосу для склеєного файлу не підходить.

**Переходи між кліпами.** Поле `transition` у відрізку — перехід **у** цей відрізок із попереднього; поле `transition` на рівні таблиці — типовий перехід для всіх меж (окремий відрізок може його змінити, наприклад на `"cut"`). Значення: назва (`"crossfade"`) або `{"type": "flash_white", "duration": 0.3}`; тривалість 0,15–1,0 с, типово 0,4 с.

| Назва в таблиці | Як виглядає |
|---|---|
| `cut` | різка склейка (типово) |
| `crossfade` | плавне перетікання одного кадру в інший |
| `dissolve` | розчинення (зернисте перетікання) |
| `flash_white` | білий спалах |
| `dip_black` | через чорне |
| `fade_grays` | через чорно-біле |
| `slide_left`, `slide_right`, `slide_up`, `slide_down` | новий кадр виїжджає збоку, старий виїжджає геть |
| `smooth_left`, `smooth_right`, `smooth_up`, `smooth_down` | м'який зсув з розмитою межею |
| `wipe_left`, `wipe_right`, `wipe_up`, `wipe_down` | шторка з чіткою межею |
| `circle_open`, `circle_close` | коло відкривається / закривається |
| `zoom_in` | перехід-наближення |
| `blur` | розмиття |
| `pixelize` | пікселі |
| `radial` | радар (по колу, як стрілка годинника) |
| `squeeze` | стискання |

Перехід відцентрований на межі: попередній кліп триває на половину переходу довше, наступний починається на половину раніше. Тому межі відрізків, а отже й синхрон із голосом і субтитрами, лишаються точно там, де їх погодили. Команда перевіряє, що в кліпах є цей запас (інакше підкаже, який `clip_in` поставити) і що перехід не довший за половину сусіднього відрізка. Звук кліпів (у режимі `background`) перемикається різко на межі; голос не змінюється. Технічно це фільтр FFmpeg `xfade` (FFmpeg ≥ 5.0).

Для хука в `titles` плану рендера є два необов'язкові поля: `"y"` (верхній край напису в пікселях, 100–1700) і `"font": "script"` (шрифт `graphics.script_font_file`, типово Great Vibes з `setup_cloud_environment.sh`). Так робиться напис у два рівні: великий жирний рядок + рядок курсивом.

Межі: команда не розуміє зміст кадру й не обирає кадри сама — таблицю погоджує людина; немає пошуку чи генерації B-roll; переходи — лише з переліку вище (без власних анімацій). Перевірено лише на синтетичних кліпах і голосі (`tests/test_voiceover_assembly.py`: переходи й запас у кліпах, пропуски/накладки, замок, похідне погодження, рівень голосу ±0,5 дБ, експертне відео з хуком, повний рендер); реальні ролики учасників — NOT RUN.

## Обкладинка рілса (Cover Studio)

PNG-обкладинка 1080×1920 з кадру відео, власного фото учасника або кольору, з текстовими блоками, які можна рухати, змінювати розмір, шрифт, колір, обведення й плашку. Після кожної зміни — нове прев'ю й автоматична перевірка. Потрібен Pillow (`requirements.txt`).

    # кандидати кадрів (пропозиція за різкістю/яскравістю, обирає людина)
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py cover-frames --input job/source.mp4 --count 6
    # обкладинка + прев'ю з напрямними + звіт (код 1, якщо є FAIL)
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py cover --spec job/cover.json [--tokens .user-profile/design-tokens.json]
    # правки одного блоку
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py cover-edit --text title --move up:40 --size +12 --font serif
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py cover-edit --undo
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py cover-fonts
    python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py cover-approve --cover job/cover.png --confirm-user-approval

Формат `job/cover.json`:

    {"version": 1,
     "background": {"type": "video_frame", "video": "job/source.mp4", "at": 3.2},
     "focus": {"x": 0.5, "y": 0.4}, "zoom": 1.0, "darken": 0.3, "gradient": "bottom", "grid_crop": "3:4",
     "texts": [
       {"id": "title", "text": "лід-магніти\nбільше\n(не) працюють", "font": "serif", "size": 120,
        "color": "#FFFFFF", "x": 540, "y": 700, "align": "center", "max_width": 900, "outline": 0},
       {"id": "sub", "text": "як отримати заявки", "font": "regular", "size": 52, "color": "#FFFFFF",
        "x": 540, "y": 1180, "box": {"color": "#B01E23", "opacity": 0.95, "padding": 24, "radius": 16}}
     ]}

- Фон: `video_frame` (кадр відео в секунду `at`), `image` (фото учасника; кадрується під 9:16 за `focus` і `zoom`) або `color`. `darken` 0–0,8 затемнює все або, з `gradient`, лише верх чи низ.
- Текстовий блок: `x` — центр (для `align: center`), лівий або правий край; `y` — верхній край, у пікселях. `max_width` переносить рядки; `\n` — примусовий перенос. Також `line_spacing`, `outline` (0–16), `outline_color`, `box`, `uppercase`, `shadow`.
- Шрифти (`cover-fonts`): `title` (DejaVu Sans Bold), `regular`, `serif`, `serif_regular`, `script` (Great Vibes після `setup_cloud_environment.sh`), шрифти з погоджених design tokens (`heading`, `body`, `script`), або шлях до власного .ttf/.otf учасника в `job/`. Кольори — `#RRGGBB` або назва кольору з design tokens. Design tokens зі статусом не `approved` відхиляються.
- Шрифти з бібліотеки AI LAB (`fonts/font-library.json`, 12 шрифтів OFL з і ї є ґ: montserrat, manrope, onest, playfair, lora, cormorant, unbounded, oswald, fira, caveat, marck, pacifico) — за ключем у `--font`, товщина `--weight 100–900` (`"weight"` у блоці). Встановлює `fonts/font_library.py install --all` (викликається з `setup_cloud_environment.sh` і `v2/setup_fonts.sh`), перевіряє SHA-256 і літери. Опис: `00-START-HERE/FONT-LIBRARY_UA.md`.
- `cover-edit`: `--move up|down|left|right:PX` (можна кілька), `--place top|middle|bottom` (усередині видимої в сітці частини), `--align`, `--size 120|+12|-12|x1.2|15%`, `--font`, `--color`, `--outline`, `--box COLOR|off`, `--width`, `--set-text`, `--add`, `--remove`, `--undo` (попередня версія зберігається поруч як `cover.prev.json`).

Перевірки `cover` (звіт `job/cover-report.md`, прев'ю `job/cover-guides.png`):
- FAIL: текст виходить за край обкладинки; текст обріжеться в сітці профілю (`grid_crop`: 3:4 — видно y 240–1680; також 4:5 і 1:1);
- WARN: ближче 60 px до боку; заходить у зони інтерфейсу Reels (верхня панель, підпис унизу, кнопки праворуч — приблизно); розмір < 48 px (дрібно в плитці сітки); контраст < 3:1 без обведення ≥ 3 px; блоки накладаються.

Обкладинка першим кадром у відео: у плані рендера `"cover": {"image": "job/cover.png", "duration": 0.5}` і `render --cover-approval job/cover-approval.json`. Рендер вимагає погодження саме цього PNG (SHA-256), тривалості 0,1–3 с і не дозволяє обкладинці закрити перший погоджений субтитр. Обкладинка накладається поверх відео, звук не змінюється.

Межі: зони інтерфейсу й обрізання сітки — орієнтир, перевір у застосунку; контраст рахується за середнім кольором під текстом; колажів із кількох фото немає; текст не генерується модулем. Перевірено тестами `tests/test_cover_studio.py` на синтетичних кадрах і фото; реальні обкладинки учасників — NOT RUN.

## Студія мемів і GIF (Meme & GIF Studio)

Інструкція для учасника: `08-VIDEO-STUDIO/MEME-GIF-STUDIO/README.md`. Технічні деталі: `08-VIDEO-STUDIO/MEME-GIF-STUDIO/TECHNICAL-NOTES.md`. Правила GIPHY: `08-VIDEO-STUDIO/MEME-GIF-STUDIO/GIPHY-TERMS-REVIEW.md`.

**Свої файли (без ключів):**

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py asset-import --file VIDEO-EDITING-TOOLKIT/job/inbox/reaction.gif --confirm-rights
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py asset-trim --asset ast_xxxxxxxxxxxx --start 1.2 --end 3.0
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py asset-preview --asset ast_xxxxxxxxxxxx --output VIDEO-EDITING-TOOLKIT/job/previews/ast_xxxxxxxxxxxx.png

`--confirm-rights` — лише після того, як учасник у чаті підтвердив, що має право використати файл. Без нього `license_status: unknown`.

**Додати кліп з будь-якого джерела (`asset-add`):** одна команда визначає джерело сама й далі працює так само, як `asset-import`:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py asset-add VIDEO-EDITING-TOOLKIT/job/inbox/reaction.gif
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py asset-add "https://drive.google.com/file/d/…/view?usp=sharing"
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py asset-add "https://example.com/memes/facepalm.gif"
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py asset-add "https://www.youtube.com/shorts/…" --start 2 --end 5 --confirm-rights

- Джерела: локальний шлях; Google Drive «Усі, хто має посилання» (через `drive_fetch`, відео або GIF/PNG/JPEG); YouTube/TikTok — лише одне публічне відео через yt-dlp (`requirements-social.txt`, ставить `setup_cloud_environment.sh`), результат завжди MP4 H.264/AAC; будь-яке інше `https://` — пряме посилання на файл або og:video/og:image сторінки. **Instagram не підтримується** (`E_SOURCE_NOT_SUPPORTED`).
- Ліміти: 200 МБ (`--max-size-mb`, `AI_LAB_ASSET_MAX_MB`), YouTube/TikTok до 300 с (`--max-duration`, `AI_LAB_ASSET_MAX_SECONDS`). Захист: лише HTTPS, публічні IP, перевірка кожного редіректу, Content-Type + magic bytes, `.part` у git-ignored `job/assets/`.
- yt-dlp запускається без входу в акаунт, cookies, паролів чи impersonation; плейлисти, канали, профілі, приватні, вікові (18+), live- і DRM-відео відхиляються. Якщо платформа вимагає вхід або блокує запит — передай учаснику українське повідомлення помилки (зберегти кліп самому й додати через Drive чи з комп'ютера). У перевіреній хмарній сесії 2026-12-05 і YouTube, і TikTok блокували завантаження.
- Права: `--confirm-rights` лише після відповіді учасника в чаті, що кліп власний або є дозвіл. Умови YouTube і TikTok загалом забороняють завантаження сторонніми інструментами — відповідальність на учасникові; не стверджуй, що це законно.
- `link-check --url U` лише класифікує посилання (нічого не завантажує).

**Пошук GIPHY (лише з власним ключем учасника `GIPHY_API_KEY`):**

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py media-providers
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py media-search --query "facepalm" --output VIDEO-EDITING-TOOLKIT/job/search/facepalm.json
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py media-fetch --results VIDEO-EDITING-TOOLKIT/job/search/facepalm.json --pick 2 --confirm-user-approval

- Без ключа `media-search` завершується `ERROR: [E_PROVIDER_UNAVAILABLE]`, файл не створюється. Скажи учаснику, що пошук недоступний, і запропонуй його власні файли. Ніколи не проси ключ у чаті й не підставляй вигадані результати.
- У GIPHY іде лише точний текст учасника; `meme-queries` дає лише ідеї формулювань. Порядок результатів не змінюється. Покажи результати з «Powered by GIPHY», посиланням на сторінку GIF і прев'ю.
- Рейтинг: `--rating` або `GIPHY_RATING` (`g`, `pg`, `pg-13`; за замовчуванням `pg`).
- `media-fetch` — лише для результату, який учасник побачив і погодив; результати старші за 1 годину відхиляються. Файл перевіряється як будь-який імпорт і записується з `provider: giphy`, атрибуцією, `license_status: restricted`, `retention: job`.
- Мережа: лише HTTPS до `api.giphy.com` і медіахостів GIPHY, перевірка редіректів, лише публічні IP, ліміти розміру (JSON 2 MB, медіа 50 MB), таймаут 10 s.
- Ключ: змінна середовища в особистому середовищі Claude Code учасника. Захищена форма network secret додає ключ як заголовок, а GIPHY документує `api_key` у параметрі адреси, тож цей шлях не перевірений.

**Вставки у відео (edit plan версії 2):** додай `overlays` до `edit-plan.json` і зміни `version` на 2 (формат — `TECHNICAL-NOTES.md`). Покажи учаснику кожну вставку (прев'ю, час, позиція, розмір). Після його явного погодження всіх вставок:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py approve-overlays --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --plan VIDEO-EDITING-TOOLKIT/job/edit-plan.json --approve-ids ov_01,ov_02 --confirm-user-approval
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py render --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --plan VIDEO-EDITING-TOOLKIT/job/edit-plan.json --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json --approval VIDEO-EDITING-TOOLKIT/job/subtitle-approval.json --output VIDEO-EDITING-TOOLKIT/dist/final.mp4 --target-lufs -14

- `render` спершу перевіряє Hard Render Lock субтитрів, потім погодження вставок: точний набір `id` і `composition_sha256` (вставки, склейки, zoom, fps, titles, шрифт, вихідне відео, SHA-256 assets). Будь-яка зміна — `E_APPROVAL_STALE`; `overlay-status` показує це до рендера.
- Вставки беззвучні; мікс SFX не змінюється. Субтитри й titles завжди поверх вставок. Після рендера перевір `contact-sheet`, чи вставка не закриває обличчя або субтитри.
- Після доставки: `asset-cleanup --all` (план) → згода учасника → `asset-cleanup --all --confirm-delete`; файли пошуку в `job/search/` теж видаляються після згоди.
- Вихідні файли нових команд у межах репозиторію мають бути git-ignored (`job/`, `dist/`), інакше команда відмовляє (`E_PATH_UNSAFE`).

## Hard Render Lock

Команда approve записує SHA-256 вихідного відео та точного JSON субтитрів. Команда render (і команди motion_effects.py, що пишуть відео) відмовляється працювати без статусу SUBTITLES_APPROVED або NO_SUBTITLES_APPROVED та збігу обох хешів. Зміна вихідного відео або погодженого JSON вимагає повторного погодження.

Це захист від випадкового запуску рендера без актуального погодження у межах job workspace, а не незламний security boundary проти людини, яка може редагувати файли workspace. Claude також зобов'язаний дотримуватися правил погодження в чаті.

## GitHub Actions

.github/workflows/video-toolkit-tests.yml запускає тільки unit tests і синтетичний smoke test на штучно створених тестових відео. Workflow не повинен отримувати, зберігати або монтувати приватні відео користувача. Реальний монтаж відбувається в поточній Claude Code cloud session, щоб готовий MP4 можна було повернути в той самий чат.

## Межі V1

- Є: завантаження відео за посиланням Google Drive «Усі, хто має посилання» (`fetch-drive`, без акаунта й ключів; перевірено mock-тестами та реальним завантаженням публічних тестових файлів через proxy хмарної сесії), inspect, multilingual transcript draft with word timestamps, glossary hints and automatic [uncertain] marking, draft cut plan from silences, Graphic Plan check, contact sheet, explicit subtitle approval lock, clean cuts, restrained punch-in zoom, basic title overlays, styled subtitles, optional SFX, vertical MP4 export and technical validation.
- Take Selector V1: лише аналіз транскрипції (схожість фраз + прозорі евристики); не оцінює відео/аудіо, не вирізає й не погоджує дублі сам; перевірено на синтетичних транскрипціях, не на реальних відео.
- Motion Effects: `digital-zoom`, `zoom-through-cut`, `checklist` (FFmpeg, без маски) і 9 ефектів із маскою людини (MODNet, CPU). Їх перевірено лише на синтетичному відео й на AI-згенерованих портретних кліпах (CC-BY-SA-4.0), а не на реальних роликах учасників. `orbit`, `vertigo`, `glass-type`, `ui-world`, `phone-mockup`, `pull-back-reveal` і upstream Chrome-рушій не реалізовані.
- Нарізка + озвучка і кліп-хук (`assemble-voiceover`): склейка власних кліпів учасника за погодженою таблицею під погоджений голос, далі звичайний `render`; перевірено лише на синтетичних кліпах і голосі.
- Обкладинка рілса (Cover Studio): PNG із кадру, фото чи кольору, текст рухається/змінює розмір і шрифт через `cover-edit`, перевірка сітки й зон Reels, обкладинка першим кадром після погодження; перевірено на синтетичних даних.
- Студія мемів і GIF: кліпи з комп'ютера, Google Drive, прямого https-посилання й одного відео YouTube/TikTok (`asset-add`; Instagram — ні), пошук лише GIF через GIPHY з ключем учасника, беззвучні вставки після окремого погодження; перевірено автоматичними тестами на синтетичних файлах, моках HTTP/yt-dlp/GIPHY; пряме посилання — на реальному файлі Wikimedia Commons; YouTube і TikTok у хмарній сесії блокували завантаження; реальний пошук із ключем і реальне відео учасника — NOT RUN.
- Немає: Google Drive OAuth для приватних файлів, завантаження папок, watcher/опитування папки, proactive notifications, гарантованої автоматичної доставки attachment без перевірки host, пошуку B-roll чи стокового відео, завантаження з Instagram, обходу входу/блокувань соцмереж, складних 3D/Remotion-сцен, складних масок/ротоскопіювання (крім маски людини). Стеження за обличчям і підбір музики — лише у V2 (`v2_toolkit.py face-track`, `music-pick`, `.claude/skills/video-studio-v2/references/face-and-music.md`): трекер веде одну людину й не впізнає її; музику не пише й не завантажує сама — лише бібліотека Instagram (додає людина) або власні треки людини з ліцензією, і лише на прохання людини.
- faster-whisper створює машинну чернетку; користувач має перевірити повний текст і погодити його.
- Статус READY дозволений лише після запуску тестів, перевірки реального cloud environment та підтвердження доставки файлу як вкладення в той самий чат. Невиконані перевірки позначай NOT RUN.

### Кеш рендера частинами (M9)

`render ... --chunk-cache` збирає ролик частинами за часом **запису**: частина — це все, що лишилося з 4 с джерела (`--chunk-seconds`), плюс окрема звукова доріжка. Кожна частина читає лише свій шматок запису й кешується в `job/render-cache` за тим, з чого вона складається: її шматки джерела з камерою, титри, субтитри й графіка в ній (час рахується від початку частини), вміст вхідних файлів і версія FFmpeg. Повторний рендер без змін бере все з кешу, і файл виходить побайтно таким самим. Правка титру, субтитру чи графіки перезбирає лише частини, де вона видна. Правка склейки перезбирає частину з цією склейкою і звук, а решта лише зсувається в часі й береться з кешу, якщо титри й графіка після склейки зсунуті разом із мовою. Перед кожною частиною працює той самий замок субтитрів і ті самі перевірки. Плани з вставками V2 рендеряться одним проходом. Без прапорця рендер іде одним проходом, як і раніше. `--chunk-cache-dir ПАПКА` кладе кеш в іншу папку (студія тримає окрему папку для кожного проєкту).

Щоб титри, графіка й звуки не їхали після нової склейки, перед рендером переведи план на нові склейки: `python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py retime --input job/input.mp4 --plan job/plan.json --cuts cuts.json --output job/plan.json`. Команда рахує кожен титр, графіку й звук за часом запису, тож вони лишаються на тих самих словах; край, що потрапив у вирізаний шматок, стає на край склейки, а графіка лишається не коротшою за 1 с. Режисер і автоочищення пауз у рушії роблять те саме самі (раніше вони губили графіку й звуки).
