# Video Editing Toolkit — V1

Невеликий FFmpeg-based набір інструментів для монтажу Reels у **Claude Code cloud sessions**. GitHub зберігає код, налаштування, схеми й тести. Монтаж виконується у віддаленій хмарній сесії Claude Code, а не на Mac користувача й не в окремому застосунку.

## Що входить у V1

- Перевірка технічних параметрів відео через ffprobe.
- Розпізнавання мовлення через multilingual faster-whisper із таймкодами сегментів і слів.
- Словник термінів (`--glossary`) і автоматичне позначення сумнівних слів [у квадратних дужках] з окремим списком для перевірки.
- Чернетка плану склейок за реальними паузами (`suggest-cuts`), яка не ріже всередині субтитрів; слова-паразити й повтори — лише як кандидати.
- Автоматична перевірка Плану графіки (`check-graphic-plan`) і контактний аркуш кадрів (`contact-sheet`).
- Обов'язкове явне погодження субтитрів перед будь-яким рендером. Погодження прив'язується до SHA-256 вихідного відео та точного JSON субтитрів.
- Субтитри ASS: білий текст, золоті голосові наголоси (#FFC95C), Great Vibes для фрагментів, які позначені курсивом у погодженому Плані графіки.
- Вирізання визначених фрагментів, помірні punch-in zoom 1.00–1.25, прості текстові заголовки.
- Додавання лише явно запланованих SFX з наданих або ліцензованих аудіофайлів.
- Експорт вертикального MP4 1080×1920, H.264/AAC та базова технічна перевірка.

V1 навмисно є простим монтажним інструментом, а не повноцінним нелінійним відеоредактором. Він не генерує B-roll, складні 3D-сцени, автоматичне відстеження облич, складні маски/ротоскопіювання чи довільні ефекти з референсів. Складні motion graphics залишаються наступним етапом після перевірки простого циклу.

## Середовище виконання

Запускай Toolkit лише в підтримуваній **Anthropic-hosted Claude Code cloud session**, підключеній до цього GitHub-репозиторію. Не проси користувача встановлювати FFmpeg або запускати скрипти на своєму Mac.

Початкове налаштування в новій хмарній сесії:

    bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh

Скрипт встановлює FFmpeg/FFprobe, системні шрифти, Python virtual environment, faster-whisper та Great Vibes у хмарному середовищі. Модель faster-whisper завантажується під час першої транскрипції. Для встановлення потрібен доступ до пакетних і model/font host. Якщо середовище не дозволяє встановлення або завантаження, повідом точний blocker; не заявляй, що середовище готове.

## Вхідне відео й доставка результату

Затверджений напрямок продукту: Google Drive — лише джерело вихідного відео; готовий MP4 повертається **в той самий чат Claude Code**, де користувач дав завдання.

Toolkit приймає приватний файл після того, як авторизований Drive connector або підтримуваний файловий механізм безпечно зробив його доступним у поточній хмарній сесії. V1 ще не реалізує Drive OAuth, watcher або автоматичне опитування папки. Не проси зробити приватне відео публічним. Не додавай відео до GitHub.

Після рендерингу та успішної перевірки Claude Code має прикріпити файл VIDEO-EDITING-TOOLKIT/dist/final.mp4 безпосередньо в цей самий чат, використовуючи підтримуваний host file-transfer механізм. GitHub Actions artifact, посилання на Google Drive або зовнішній URL не є заміною такої доставки. Доступність вкладень потрібно перевірити в реальному акаунті/host користувача. Якщо Claude Code не може повернути MP4 attachment у цей чат, повідом, що доставка заблокована, і не заявляй про завершення.

## Робочий процес

1. Отримай відеофайл з авторизованого Google Drive input через підтримуваний connector/file transfer. Зберігай його поза Git, наприклад у тимчасовій папці VIDEO-EDITING-TOOLKIT/job/source.mp4.
2. Перевір відео:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py inspect --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --output VIDEO-EDITING-TOOLKIT/job/video-metadata.json

3. Створи транскрипцію:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py transcribe --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --output VIDEO-EDITING-TOOLKIT/job/transcript.json --model small

   За потреби можна задати мову явно через --language en, --language uk або --language pl. За замовчуванням мова визначається автоматично. Це машинна чернетка, не підтверджений текст.

   **Словник термінів.** Якщо є `.user-profile/video-glossary.txt` (шаблон: `PERSONAL-PROFILES/video-glossary.template.md`), додай `--glossary .user-profile/video-glossary.txt`. Терміни передаються розпізнаванню як підказка; рядки `неправильно -> Правильно` замінюються автоматично й показуються окремим списком.

   **Сумнівні слова.** Поруч із transcript.json з'являється transcript.review.md: таблиця `# | Час | Текст`, де слова з ймовірністю нижче 60% (`--uncertain-threshold`) уже взяті в [квадратні дужки], список сумнівних слів із часом і список замін за словником. Терміни зі словника в дужки не беруться. Таблицю можна перебудувати без повторного розпізнавання:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py review --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --glossary .user-profile/video-glossary.txt --output VIDEO-EDITING-TOOLKIT/job/transcript.review.md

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

   **Чернетка склейок.** Після погодження субтитрів:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py suggest-cuts --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --output VIDEO-EDITING-TOOLKIT/job/edit-plan.draft.json

   Команда знаходить паузи через FFmpeg silencedetect (за замовчуванням тихіше −35 dB і довше 0.6 с), лишає запас 0.15 с біля слів і ніколи не ріже всередині сегментів субтитрів. Слова-паразити («еее», «um») і повтори («я я») лише перелічуються як кандидати: щоб їх прибрати, треба змінити сегментацію субтитрів і отримати нове погодження. Звіт edit-plan.draft.report.md показуй людині; після правок перенеси cuts в edit-plan.json. Це пропозиція, а не погоджений монтаж.

   Cuts мають бути обрані у справжніх паузах і не повинні перетинати погоджений сегмент субтитрів. Renderer перевіряє конфлікт із сегментами субтитрів, а suggest-cuts знаходить паузи акустично; однак тихе мовлення може виглядати як тиша, тож перед рендером перевір запропоновані склейки. Zoom обмежений 1.00–1.25. Час titles і SFX вказується за фінальною монтажною шкалою. SFX має бути наданий користувачем або належно ліцензований та внесений до ASSET-LICENSES.md. Порожній масив sfx — нормальний варіант.

7. **Перевір План графіки** (збережи таблицю в VIDEO-EDITING-TOOLKIT/job/graphic-plan.md):

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py check-graphic-plan --plan-md VIDEO-EDITING-TOOLKIT/job/graphic-plan.md --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json --video VIDEO-EDITING-TOOLKIT/job/source.mp4 --edit-plan VIDEO-EDITING-TOOLKIT/job/edit-plan.json

   FAIL (код виходу 1): не рівно 4 колонки або інші назви колонок; збій нумерації; нечитабельний час; прогалина чи накладка між рядками; план не починається з 0:00 або не доходить до кінця ролика (тривалість після склейок); рядок довший за 6 с; порожня «Камера / ефект»; текст субтитрів у плані не збігається з погодженим (порівнюються слова, без розмітки ** і *). WARN: рядок довший за 4 с. Не перевіряється: доречність ефектів і чи збігаються золоті слова з наголосами голосу.

8. Запусти рендер та перевір MP4:

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py render --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --plan VIDEO-EDITING-TOOLKIT/job/edit-plan.json --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json --approval VIDEO-EDITING-TOOLKIT/job/subtitle-approval.json --output VIDEO-EDITING-TOOLKIT/dist/final.mp4
    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py validate --input VIDEO-EDITING-TOOLKIT/dist/final.mp4 --output VIDEO-EDITING-TOOLKIT/dist/qc-report.json

   Для погодженого варіанта без субтитрів пропусти параметр --subtitles під час рендера. Не доставляй відео, якщо технічна перевірка не пройшла. Ручний перегляд MP4 також обов'язковий: автоматичний PASS не доводить естетичну якість, точність усіх таймкодів або відсутність візуальних артефактів.

9. **Контактний аркуш кадрів** — один кадр із середини кожного рядка Плану графіки (або `--every 3` секунди):

    VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py contact-sheet --input VIDEO-EDITING-TOOLKIT/dist/final.mp4 --graphic-plan VIDEO-EDITING-TOOLKIT/job/graphic-plan.md --output VIDEO-EDITING-TOOLKIT/dist/contact-sheet.png

   Переглянь аркуш сам (ритм, субтитри поверх облич, чорні кадри) і покажи його людині разом із MP4. Це прев'ю, а не заміна перегляду ролика.

10. Поверни VIDEO-EDITING-TOOLKIT/dist/final.mp4 як вкладення в цей самий чат Claude Code разом із точною чотириколонковою таблицею Плану графіки та окремим Sound Design Plan. Не використовуй GitHub Actions artifacts чи Drive як місце доставки готового ролика.

## Motion Effects V1 (окремий модуль, частково)

`scripts/motion_effects.py` рендерить **3 з 17** сцен-ефектів зі специфікації `08-VIDEO-STUDIO/MOTION-EFFECTS-ENGINE-INTEGRATION.md` як прості FFmpeg-наближення без матів: `digital-zoom`, `zoom-through-cut`, `checklist`. Інші 14 ефектів, subject matte і upstream Chrome-рушій не реалізовані; запит на них завершується помилкою `not implemented`.

    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py check
    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py list
    python3 VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py preview --input VIDEO-EDITING-TOOLKIT/job/source.mp4 --effect checklist --items "Крок 1|Крок 2|Крок 3" --at "<фраза>" --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json --approval VIDEO-EDITING-TOOLKIT/job/subtitle-approval.json --subtitles VIDEO-EDITING-TOOLKIT/job/approved_subtitles.json

Також є `compare`, `preview-all` і `apply --confirm-effect-approval`. Усі команди, що пишуть відео, проходять той самий Hard Render Lock, що й `render`. Прев'ю пишуться в `job/motion-effects/`, `apply` — у `dist/motion-<id>.mp4`; оригінальний звук зберігається. `apply` дає окремий MP4 на шкалі вихідного відео: поєднання зі склейками `render` ще не реалізоване. Перекриття обличчя не перевіряється автоматично — це ручний QA. Деталі й обмеження — у специфікації.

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

## Hard Render Lock

Команда approve записує SHA-256 вихідного відео та точного JSON субтитрів. Команда render (і команди motion_effects.py, що пишуть відео) відмовляється працювати без статусу SUBTITLES_APPROVED або NO_SUBTITLES_APPROVED та збігу обох хешів. Зміна вихідного відео або погодженого JSON вимагає повторного погодження.

Це захист від випадкового запуску рендера без актуального погодження у межах job workspace, а не незламний security boundary проти людини, яка може редагувати файли workspace. Claude також зобов'язаний дотримуватися правил погодження в чаті.

## GitHub Actions

.github/workflows/video-toolkit-tests.yml запускає тільки unit tests і синтетичний smoke test на штучно створених тестових відео. Workflow не повинен отримувати, зберігати або монтувати приватні відео користувача. Реальний монтаж відбувається в поточній Claude Code cloud session, щоб готовий MP4 можна було повернути в той самий чат.

## Межі V1

- Є: inspect, multilingual transcript draft with word timestamps, glossary hints and automatic [uncertain] marking, draft cut plan from silences, Graphic Plan check, contact sheet, explicit subtitle approval lock, clean cuts, restrained punch-in zoom, basic title overlays, styled subtitles, optional SFX, vertical MP4 export and technical validation.
- Motion Effects V1: лише `digital-zoom`, `zoom-through-cut`, `checklist` (FFmpeg, без матів, перевірено на синтетичному відео); 14 інших ефектів, мати й upstream Chrome-рушій — ні.
- Немає: автоматичного Google Drive OAuth/watcher, proactive notifications, гарантованої автоматичної доставки attachment без перевірки host, пошуку B-roll, складних 3D/Remotion-сцен, складних масок/ротоскопіювання, автоматичного face tracking або автоматичного вибору музики.
- faster-whisper створює машинну чернетку; користувач має перевірити повний текст і погодити його.
- Статус READY дозволений лише після запуску тестів, перевірки реального cloud environment та підтвердження доставки файлу як вкладення в той самий чат. Невиконані перевірки позначай NOT RUN.
