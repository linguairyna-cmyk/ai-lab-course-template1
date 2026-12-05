---
name: video-studio
description: >-
  Керує монтажем готових відео REEL AI STUDIO: приймає відео з Google Drive, аналізує його,
  запускає погоджений монтаж, дає коментувати версії на сторінці «Перегляд ролика» і повертає
  готовий MP4 у цей самий чат.
---

# Video Studio — керування монтажем

REEL AI STUDIO — чат-агент із невидимим для користувача монтажним backend. Людина керує процесом природною мовою в поточному чаті, а версії ролика дивиться й коментує на приватній сторінці «Перегляд ролика».

## Основний процес — REEL AI STUDIO V2

Після перших запитань нижче (тип ролика, хук) і завантаження відео з Drive відкрий і виконуй `.claude/skills/video-studio-v2/SKILL.md`: одна зведена Editing Plan, погодження субтитрів у чаті, перша версія на сторінці «Перегляд ролика», коментарі з таймкодами й кнопка «Виправ», вигляд субтитрів («Свій вигляд», окремі слова) і вставки, а готовий MP4 — у чат лише після кнопки «Фінальна версія в чат» або слова «фінал».

Решта цього файла — V1, чатовий процес. Він діє, коли сторінка недоступна (немає інструмента Artifact, сторінка не відкривається або людина хоче працювати лише в чаті), і для того, чого V2 не рендерить: нарізка + озвучка, кліп-хук, Motion Effects, Take Selector, Студія мемів і GIF, ліцензовані SFX. Одним реченням скажи людині, який шлях обрано і чому. Інших dashboard, timeline UI чи preview editor не створюй.

## Перше запитання — тип ролика

Коли людина просить відео, рілс чи монтаж і ще не сказала, з якими матеріалами працюємо, спершу постав одне запитання:

> Який ролик робимо?
> 1. **Експертне відео** — ви говорите в кадрі, у вас одне відео з голосом.
> 2. **Нарізка + озвучка** — кілька ваших відеокліпів, поверх яких іде ваш голос окремим файлом.

Потім, теж одним запитанням:

> Що поставимо на початок?
> а) кліп-хук із великим написом (окремий короткий кліп на 2–3 секунди);
> б) нічого — одразу основне відео.

- **Експертне відео без хука** → звичайний процес нижче, нічого не змінюється.
- **Експертне відео з кліпом-хуком** або **нарізка + озвучка** → інтерв'ю з розділу «Нарізка + озвучка і кліп-хук» нижче, а далі той самий шлях REEL: План графіки, Sound Design Plan, рендер, QC, MP4 у цьому чаті.
- Якщо людина сама ясно описала матеріали («ось моє відео», «ось кліпи й озвучка»), не перепитуй — визнач тип сам і коротко назви його.
- Якщо «відео» означає сценарій чи ідею Reels, а не готові файли, — маршрут `/instagram-content`.

## Google Drive — тільки input

### Відео за посиланням (працює зараз)

1. Попроси одне посилання на кожен відеофайл: «Надішли, будь ласка, посилання на відео в Google Drive. Перед цим відкрий файл → «Поділитися» → «Загальний доступ» → «Усі, хто має посилання» (роль «Читач») → «Копіювати посилання».» Google-акаунт, пароль, ключі чи підключення для цього не потрібні — не проси їх.
2. Завантаж файл у хмарній сесії: `python3 VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py fetch-drive "<посилання>" --out VIDEO-EDITING-TOOLKIT/job/source.mp4 --manifest VIDEO-EDITING-TOOLKIT/job/drive-download.json`.
3. Якщо команда повернула помилку (код 2), перекажи людині її українське пояснення простими словами: доступ не відкритий → що натиснути; ліміт завантажень Google → спробувати пізніше або «Створити копію» й надіслати посилання на копію; папка → посилання на сам файл; не відео → інший файл. Після обриву зв'язку просто запусти команду ще раз — завантаження продовжиться.
4. Після успіху коротко підтвердь назву, розмір і тривалість і запитай дозвіл почати монтаж. Можеш порадити повернути доступ «Обмежений», якщо файл не має лишатися відкритим.

Не завантажуй папки (не підтримуються), не зберігай відео поза `VIDEO-EDITING-TOOLKIT/job/` і ніколи не додавай його в Git. Посилання учасника не записуй у репозиторій.

### Автоматичне відстеження папки (ще не реалізовано)

Цільовий сценарій: користувач явно підключає вихідну папку. Watcher/webhook або надійний polling виявляє новий відеофайл, перевіряє тип, розмір, доступ та унікальність і створює pending job. Після цього система має запитати в чаті: «Знайшла нове відео. Почати монтаж?» Монтаж починається тільки після явного підтвердження.

Drive event сам по собі не означає, що Claude host може надіслати proactive push у вже відкритий чат. Це потрібно довести proof of concept у конкретному host/connector. Якщо не підтримується, чітко повідом про blocker; не симулюй повідомлення і не замінюй чат іншим каналом без дозволу.

## Chat editing workflow

Перед монтажем прочитай відповідні файли з бібліотек Video Studio: референси та монтажні архетипи, текст/субтитри й safe zones, переходи, motion graphics та sound design. Усі 16 наданих користувачем відео — рівноцінні референси; не виділяй одне як головне. Не вважай запропоновані SFX підтвердженими звуками з референсів без окремого прослуховування.

Після підтвердження проаналізуй відео, аудіо, мовлення, кадри, паузи й темп; створи повну транскрипцію та чернетку субтитрів із таймкодами; покажи її користувачу й дочекайся явного погодження саме цієї версії або явного рішення не додавати субтитри. Лише після цього фіналізуй Edit Plan, Graphic Plan і окремий Sound Design Plan, запускай рендер, виконуй візуальний, аудіо та технічний QC і поверни MP4 разом із Планом графіки та Sound Design Plan у цей самий чат.

Внутрішній edit plan не є користувацьким timeline UI. Якщо запит неоднозначний або змінює суттєві творчі рішення, спитай коротке уточнення. Для стандартного затвердженого стилю не вимагай повторного погодження кожної дрібниці.

## Обов’язкове погодження субтитрів — до будь-якого рендера

Погодження субтитрів — це окремий етап після стартового дозволу на монтаж. Фраза «почати монтаж» не означає, що користувач погодив розпізнаний текст.

1. Визнач фактичну мову мовлення. Не перекладай автоматично, не переписуй і не покращуй фрази спікера.
2. Виправляй лише очевидні помилки розпізнавання, якщо аудіо однозначно підтверджує правильний варіант. Сумнівні слова позначай у квадратних дужках. Не вигадуй слова. Якщо є `.user-profile/video-glossary.txt`, передай його в транскрипцію (`--glossary`): імена й терміни розпізнаються точніше, а відомі помилки замінюються з показом у таблиці. Toolkit сам бере в [дужки] слова з низькою ймовірністю й складає список сумнівних слів — покажи цей список людині окремо. Якщо людина вдруге виправляє те саме слово, запропонуй додати його в словник (лише за її згодою).
3. Покажи повну транскрипцію та чернетку субтитрів із таймкодами, пунктуацією й поділом на рядки/сегменти. Не обмежуйся фрагментом або коротким підсумком. Довгий текст можна показувати послідовними частинами, але без пропусків.
4. Запитай, чи все правильно. Дозволь виправити текст, пунктуацію, переноси рядків або сегменти, чи явно обрати варіант без субтитрів.
5. Після показу чернетки встанови статус `AWAITING_SUBTITLE_APPROVAL` і зупинись. Не запускай рендер у фоновому режимі.
6. Приймай лише чітке погодження поточної версії (наприклад, «Погоджую субтитри»). Мовчання, неоднозначна реакція або початкове підтвердження монтажу не вважаються погодженням.
7. Якщо користувач вносить правки, застосуй їх точно, покажи оновлений текст, створи нову версію й запитай погодження повторно. Якщо користувач явно відмовляється від субтитрів, запиши `NO_SUBTITLES_APPROVED`.
8. Погодження прив’язане до конкретної версії. Зміна слів, пунктуації, перекладу, переносів або сегментації скасовує попереднє погодження.
9. **Hard render lock:** backend не має дозволяти рендер, preview render, частковий MP4 чи фінальний export без чинного статусу `SUBTITLES_APPROVED` або `NO_SUBTITLES_APPROVED`. Якщо статусу немає або він застарів — job залишається на паузі.
10. Якщо після погодження правка змінює субтитри, повтори цей етап перед новим рендером. Якщо правки стосуються тільки графіки й не змінюють погоджену версію субтитрів, повторне погодження не потрібне.

## Обов’язковий План графіки — формат «По секундах»

Для кожного відео готуй **План графіки** в тому самому форматі, що й затверджений користувачем референс: компактна таблиця **рівно з чотирма колонками**.

| # | Час | Субтитри (золотим = виділено голосом, курсивом = Great Vibes) | Камера / ефект |
|---|---|---|---|
| 1 | 0:00–0:04.7 | Повний текст субтитрів для цього відрізка. **Слова, які спікер голосом виділяє, познач жирним.** *Фрази Great Vibes — курсивом.* | Повільне наближення |
| 2 | 0:04.7–0:07.4 | Наступний повний фрагмент субтитрів | Спалах, наближення |
| 3 | 0:07.4–0:11.6 | Наступний повний фрагмент субтитрів | Спалах, загальний план |

Це приклад структури, а не готовий зміст. Завжди використовуй реальний текст із погодженої транскрипції.

### Правила заповнення таблиці

- **#** — порядковий номер часового відрізка.
- **Час** — початок і кінець цього відрізка у форматі на кшталт `0:00–0:04.7`. Для довгих відео використовуй години за потреби. Не вигадуй точність: приблизні таймкоди позначай `~` або словом «приблизно».
- **Субтитри** — повний текст, який реально буде показано на екрані в цей час. Не переказуй, не скорочуй, не перекладай і не змінюй сказане. Зберігай порядок, зміст, пунктуацію та узгоджені переноси рядків. Хук, заголовок, CTA чи інший текст, що з’являється на екрані, також вкажи тут або в колонці «Камера / ефект» із точним текстом і часом.
- **Жирний текст** у таблиці означає, що спікер голосом наголошує це слово/фразу; у фінальних субтитрах цей фрагмент має бути виділений золотим.
- *Курсив* означає, що цей фрагмент має бути набраний шрифтом **Great Vibes** у фінальному відео. Це інструкція щодо шрифту, а не зміна тексту.
- Якщо слово одночасно має бути золотим і Great Vibes, використовуй ***жирний курсив***.
- Не виділяй золотим слова лише тому, що вони важливі за змістом: орієнтуйся на реальний голосовий наголос у записі.
- **Камера / ефект** — коротко опиши план камери й усі важливі візуальні дії: повільне наближення/віддалення, загальний або крупний план, панорама, спалах, перехід, зміна ракурсу, B-roll, поява графіки, іконки, стрілки, текстового акценту чи CTA.
- Якщо всередині одного часового відрізка ефект змінюється, додай короткі підтаймкоди в тій самій клітинці, наприклад: `0:02.0 — спалах; 0:03.1 — повільне наближення`.
- Якщо в цей час немає мовлення, напиши «Без субтитрів», але все одно вкажи потрібний візуальний план або ефект.
- Не додавай декор у кожен момент. Статичний кадр або відсутність ефекту — нормальне свідоме рішення.

### Часова логіка та перевірка

- Розбий відео на послідовні часові відрізки від першого до останнього кадру. Разом вони мають охоплювати весь ролик без випадкових прогалин або накладок.
- Створюй новий рядок, коли змінюється фрагмент субтитрів, план камери або суттєвий ефект. Не створюй окремий рядок для кожного слова без потреби.
- Кожен текст, який глядач побачить на екрані, має бути відображений у таблиці. Для додаткового графічного елемента вкажи точний текст і підтаймкод його появи/зникнення в колонці «Камера / ефект».
- Таймінг субтитрів має відповідати затвердженому тексту. Якщо текст змінюється після погодження, спочатку повтори погодження субтитрів, а вже потім рендер.
- Перевір, що субтитри не перекривають обличчя, важливі об’єкти, додану графіку чи елементи інтерфейсу платформи.
- Перед рендером збережи План графіки в `VIDEO-EDITING-TOOLKIT/job/graphic-plan.md` і запусти `video_toolkit.py check-graphic-plan` (рівно 4 колонки, нумерація, час без прогалин і накладок від 0:00 до кінця, зміна не рідше ніж кожні 4 с, заповнена «Камера / ефект», текст субтитрів збігається з погодженим). Виправ усі FAIL до рендера.
- Поверни саме цю чотириколонкову таблицю в чаті разом із готовим MP4. Не замінюй її розширеною технічною таблицею або окремим timeline UI.

План готуй на основі погодженого тексту та затвердженого стилю. Не вимагай окремого погодження кожного звичайного руху камери чи ефекту. Якщо користувач просить зміни, онови відповідні часові рядки й надішли нову версію Плану графіки разом із перерендереним відео.

## Sound Design Plan — окремий документ

Для кожного ролика підготуй окремий Sound Design Plan з таймкодами: візуальний тригер → SFX/аудіоактив → примітка щодо міксу. Не додавай звук п'ятою колонкою до обов'язкової чотириколонкової таблиці «По секундах».

Використовуй SOUND-DESIGN-LIBRARY.md. Можливі категорії: Whoosh/Swish, Click/Tap, Pop/Plop, Soft Impact/Hit, Notification, Paper/Page Flip, Typing/Keyboard, Camera/Shutter, Ambient Texture, Riser/Drop. Це бібліотека можливих прийомів, а не вимога використати кожен тип.

Голос завжди залишається головним. Не додавай нову фонову музику без прямого прохання користувача. SFX використовуй вибірково, синхронізуй із видимою подією, не маскуй мовлення та не додавай звук до кожної анімації. Якщо додаткові звуки не потрібні, вкажи «No additional SFX».

Рутинні SFX у межах погодженого стилю не потребують окремого погодження кожного звуку. Погодження потрібне для додавання музики, суттєвої зміни аудіостилю, помітного/незвичного звукового рішення або використання активу з невідомими правами. Поверни Sound Design Plan разом із MP4 та Планом графіки.

### Visual Rhythm — помітна зміна кожні 3–4 секунди

За замовчуванням забезпечуй **помітну візуальну зміну приблизно кожні 3–4 секунди** протягом усього ролика. Не залишай той самий статичний візуальний план незмінним довше ніж приблизно 4 секунди, крім випадків, коли довша пауза є свідомим творчим рішенням і підсилює зміст, емоцію або темп.

Візуальна зміна може бути:
- наближення, віддалення, зміна crop або плану камери;
- перебивка: тематичний B-roll, фото, скриншот чи запис екрана;
- поява ключового слова, заголовка, цифри, іконки, стрілки, схеми або короткої анімації;
- зміна композиції, позиції спікера, розташування тексту чи split-screen;
- доречний перехід, спалах або інший стриманий ефект.

Не перетворюй це правило на механічний таймер ефектів:
- чергуй різні типи змін; не використовуй той самий zoom знову й знову;
- синхронізуй візуальні події з голосовими наголосами, паузами, прикладами й переходами між думками;
- не переривай важливу фразу невдалим монтажним переходом;
- зберігай природність, читабельність субтитрів, видимість обличчя та safe zones;
- довший статичний кадр дозволений, коли він свідомо підсилює важливу думку чи емоційний момент.

**Фіксуй кожну помітну зміну в колонці «Камера / ефект».** Якщо ефект змінюється всередині одного рядка таблиці, додай власний підтаймкод у цій клітинці. Після створення Плану графіки перевір увесь ролик: не повинно бути випадкових відрізків довше приблизно 4 секунд без помітної візуальної зміни. Для довшого статичного кадру має бути зрозуміла творча причина.

## Обов’язкові бібліотеки та технічні правила

Перед роботою використовуй:
- 08-VIDEO-STUDIO/VIDEO-EDITING-REFERENCE-LIBRARY.md — 16 рівноцінних візуальних референсів і п'ять монтажних архетипів;
- 08-VIDEO-STUDIO/TEXT-AND-SUBTITLE-SYSTEM.md — типи тексту, розміщення, safe zones та адаптивна позиція;
- 08-VIDEO-STUDIO/CUT-TRANSITION-LIBRARY.md — склейки, камера, переходи та B-roll;
- 08-VIDEO-STUDIO/MOTION-GRAPHICS-LIBRARY.md — картки, скриншоти, callouts, 3D, схеми та анімація;
- 08-VIDEO-STUDIO/SOUND-DESIGN-LIBRARY.md — запропоновані SFX, правила міксу та аудіоієрархія;
- 08-VIDEO-STUDIO/templates/EDITING-BLUEPRINT-TEMPLATE.md — структурований внутрішній план монтажу, тексту, графіки й звуку;
- 08-VIDEO-STUDIO/VIDEO-STUDIO-QUALITY-CHECKLIST.md — перевірки перед доставкою.

Усі бібліотеки — інструкції та можливі прийоми, а не наказ застосовувати кожен ефект. Обирай тільки те, що відповідає відео, вихідним матеріалам і погодженому стилю. Safe-zone виміри — робочі орієнтири, а не гарантія однакового UI на всіх пристроях; перевіряй фактичне прев'ю, якщо доступне.

## Результат і storage

- Фінальний ролик повертається в чат як файл/відеовкладення, не як Drive URL.
- Разом із MP4 поверни чотириколонковий План графіки та окремий Sound Design Plan.
- Не створюй output folder у Google Drive і не завантажуй готові ролики на Drive.
- Джерело, проміжні файли й render зберігай тільки в захищеному тимчасовому backend storage.
- Після успішної доставки очищуй тимчасові файли відповідно до retention policy.
- Якщо доставка не вдалася, збережи job на обмежений TTL для повторної спроби.
- GitHub містить код, документацію, схеми й нейтральні пресети, але не приватні відео чи готові Reels. Не додавай користувацькі ZIP/MP4 із референсами до репозиторію; зберігай лише текстовий каталог спостережень.

## Style/effects library

Зберігай окремі затверджені пресети: base editing style, captions, highlight effects, transitions, camera movement, sound design, pacing та format-specific variants. Перед глобальною зміною покажи diff і отримай підтвердження. One-off override не змінює глобальний preset.

Канонічний build prompt: `04-REEL-AI-STUDIO/01_Master_Prompt/REEL_AI_STUDIO_Claude_GitHub_Chat_Build_Prompt_v12.md`. v11 і v10 перенесено в `04-REEL-AI-STUDIO/01_Master_Prompt/_archive/` лише для звірки; не використовуй їх як активні інструкції. Використовуй v12 разом із цим Skill.

Використовуй ANIMATION-LOGIC-PROMPT.pdf та motion-effects-pack.tsx як джерела логіки/прикладів. Перевіряй сумісність коду; не вважай TSX готовим production-модулем без інтеграції та тестів.

## Job status, revisions та QA

Показуй українські статуси: очікує підтвердження монтажу, завантаження, аналіз, транскрипція, очікує погодження субтитрів, субтитри погоджено / без субтитрів погоджено, Edit Plan, План графіки, Sound Design Plan, рендер, QC, готово — MP4, План графіки й Sound Design Plan надіслано, помилка/повторна спроба. Рендер недоступний, доки немає чинного погодження субтитрів або явного рішення працювати без них. Асинхронне завершення job не дорівнює завершенню виклику інструмента.

Користувач може попросити правки в тому самому чаті. Перетвори їх на валідовані зміни поточного edit plan, перерендерюй і поверни нове MP4 attachment у цей же чат. Не кажи, що правка виконана, доки рендер і доставка не завершені.

Перевір, що до рендера отримано явне погодження субтитрів або рішення не додавати їх; що фінальні субтитри точно відповідають погодженій версії; що таймкоди й переноси рядків правильні; що План графіки відповідає фактичному відео, містить час появи/зникнення кожного елемента та не має накладок; що Sound Design Plan відповідає фактичним SFX та аудіодоріжці; перевір тривалість, синхронізацію, safe zones, накладки на обличчя/UI, чорні кадри, audio clipping, домінування голосу, відсутність нової музики без запиту, гучність SFX, формат кадру й відтворення MP4. Якщо конкретна перевірка не виконувалася, познач її NOT RUN. Якщо renderer або host delivery недоступні, підготуй edit plan, повідом про blocker і не заявляй, що ролик змонтований.

## Proof of concept before build

Перед повною реалізацією перевір: custom MCP/tools, доступ до приватного Drive без посилання (поки не підтримується; працює лише «Усі, хто має посилання» через `fetch-drive`), async processing, proactive request у чинний чат, повернення MP4 як attachment, редагування другої версії та cleanup. Зафіксуй реальні host limitations, size/duration limits, latency й costs. Не будуй окремий UI як обхідний шлях без згоди користувача.


## Video Editing Toolkit V1 — execution rules

The executable V1 toolkit is in `VIDEO-EDITING-TOOLKIT/`. Read its README before using it. It is a small FFmpeg-based editing toolset, not a separate app or full nonlinear editor.

- **Runtime:** execute only inside a supported Anthropic-hosted Claude Code cloud session connected to this repository. Never ask the user to install or run FFmpeg, Python packages, scripts or models on their Mac. Do not process private user videos in GitHub Actions.
- **Cloud setup:** on a fresh supported cloud session, run `bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh`. This installs FFmpeg/FFprobe, Python dependencies, faster-whisper and Great Vibes in the cloud VM. If package/model/font downloads or system installation are blocked, report the exact blocker. Do not say the environment is ready until setup and smoke tests succeed.
- **Input:** Google Drive remains the approved source. Primary path: the participant shares the video file as "Anyone with the link" (Viewer) and pastes the link; run `video_toolkit.py fetch-drive "<link>" --out VIDEO-EDITING-TOOLKIT/job/source.mp4` (no Google account, OAuth or API key). Relay its Ukrainian error text on exit code 2; rerun after a network drop to resume. Alternatively use a file an authorised connector already placed in the session. V1 does not implement Drive OAuth for private files, folder downloads, folder watching or automatic polling. Never commit source or output media to GitHub. Keep all job files inside the ignored `VIDEO-EDITING-TOOLKIT/job/` directory.
- **Inspect/transcribe:** use `video_toolkit.py inspect` and `video_toolkit.py transcribe`. faster-whisper returns a machine-generated transcript with detected language, segment and word timestamps. It is a draft only; inspect the content and prepare the complete user-facing transcript/subtitle version in chat.
- **Subtitle approval:** show the full transcript and proposed caption segmentation, preserve the original spoken language and wording, and wait for explicit approval or explicit no-subtitles choice. Only then call the `approve` command with `--confirm-user-approval`. The command saves SHA-256 hashes for the source file and exact subtitle JSON. The renderer refuses to run without a matching approval record. Any subtitle/source change requires a new approval.
- **Glossary and uncertain words:** pass `--glossary .user-profile/video-glossary.txt` to `transcribe` when the file exists. The command writes `transcript.review.md`: a `# | Час | Текст` table where low-probability words are already `[bracketed]`, a list of uncertain words and the glossary replacements. Use it as the starting point for the subtitle draft in chat; it is still a machine draft. `review` rebuilds the table from an existing transcript (e.g. after the glossary changes).
- **Draft cut plan:** after subtitle approval run `suggest-cuts --subtitles job/approved_subtitles.json --transcript job/transcript.json`. It finds real pauses with FFmpeg `silencedetect`, keeps a safety margin around words and never cuts inside subtitle segments; filler words and repeats are only listed as candidates. Show the report to the user, adjust, and only then use the result as `edit-plan.json`. It is a proposal, never an approved edit.
- **Take Selector (повторні дублі):** якщо людина перезаписувала фрази, після `transcribe` запусти `python3 VIDEO-EDITING-TOOLKIT/scripts/take_selector.py --transcript job/transcript.json --output job/take-analysis.json` і покажи `take-analysis.report.md` разом із чернеткою субтитрів. Це лише пропозиція за текстом транскрипції (не оцінка інтонації, міміки, кадру чи звуку): модуль нічого не вирізає й не змінює субтитри чи погодження. Людина сама обирає дублі; їхній текст прибирається з субтитрів, нова версія погоджується як звичайно, і лише тоді `suggest-cuts --take-analysis job/take-analysis.json` додає склейки для цих дублів у чернетку плану — теж як пропозицію.
- **Edit plan:** create `VIDEO-EDITING-TOOLKIT/job/edit-plan.json` only after subtitle approval. V1 supports clean cuts, restrained punch-in zooms (1.00–1.25), basic timed title overlays, styled captions and optional SFX. Cuts must be selected inside genuine pauses (start from the `suggest-cuts` draft). The renderer detects caption/cut overlap; quiet speech can look like silence, so review the proposed cuts before rendering.
- **Graphic Plan check:** run `check-graphic-plan --plan-md job/graphic-plan.md --subtitles job/approved_subtitles.json --video job/source.mp4 --edit-plan job/edit-plan.json` before rendering; exit code 1 means FAIL — fix the plan first.
- **Render/QC:** run `render`, then `validate`. After validation run `contact-sheet --input dist/final.mp4 --graphic-plan job/graphic-plan.md --output dist/contact-sheet.png` (one frame per Graphic Plan row), look at it yourself and show it in the chat with the MP4 so the user can review the rhythm at a glance. The automated validator checks streams, vertical 1080×1920, H.264/AAC, duration and non-empty output. Manually inspect the final MP4 as well; technical PASS is not a visual-quality guarantee. Do not claim checks that were not performed.
- **Deliver:** the final file path is `VIDEO-EDITING-TOOLKIT/dist/final.mp4`. Attach this actual MP4 to the **same Claude Code chat** where the user requested the edit, together with the exact four-column Graphic Plan and separate Sound Design Plan. A GitHub Actions artifact, GitHub link or Drive URL is not accepted as delivery. If the current Claude Code host cannot attach the file in the same chat, say delivery is blocked and do not claim the job is complete.
- **CI:** `.github/workflows/video-toolkit-tests.yml` is for unit tests and synthetic generated test videos only. Never pass private source videos, personal footage, credentials or finished Reels to GitHub Actions.
- **Meme & GIF Studio:** GIF/meme/picture/clip overlays are available in V1 under the rules in the section below. GIF search exists only through GIPHY with the participant's own key.
- **Reels cover:** Cover Studio (`cover-frames`, `cover`, `cover-edit`, `cover-fonts`, `cover-approve`) — section above. Text is moved, resized and re-fonted by chat requests translated into `cover-edit`; there is no separate editor UI.
- **Clips + voiceover / hook clip:** `assemble-voiceover` (section above) builds one intermediate MP4 from the participant's own clips on the timeline of the approved voice; it is not B-roll search and it never picks shots by itself.
- **V1 limits:** Drive input is link-based only (`fetch-drive`, single files); no Drive OAuth, folder download or folder watching, proactive notifications, B-roll or stock-video search, Instagram downloads, logging in to or bypassing blocks of social networks, generated 3D scenes, rotoscoping or masks beyond the person matte of the 9 matte effects below, face tracking, Remotion scenes or automatic music selection. Do not describe these as implemented. No new background music unless explicitly requested. Use only user-provided or properly licensed SFX recorded in `VIDEO-EDITING-TOOLKIT/ASSET-LICENSES.md`.


## Нарізка + озвучка і кліп-хук (assemble-voiceover) — execution rules

Учасницький промпт-інтерв'ю: `08-VIDEO-STUDIO/VOICEOVER-REEL-INTERVIEW-PROMPT_UA.md`. Технічні деталі: розділ «Нарізка + озвучка і кліп-хук» у `VIDEO-EDITING-TOOLKIT/README.md`, схема `VIDEO-EDITING-TOOLKIT/schemas/montage-plan.schema.json`.

Інтерв'ю — одне запитання за раз, українською, без повторів уже сказаного:

1. **Про що ролик** — одним реченням.
2. **Голос.** Нарізка + озвучка: файл озвучки (аудіо: m4a, mp3, wav або відео з голосом). Якщо озвучки ще немає — порадь записати чистий файл на диктофон і зачекай. Експертне відео: саме відео. Способи передати файл: прикріпити в чат (*якщо застосунок дозволяє*; великі файли можуть не пройти), папка комп'ютера через Remote Control, посилання Google Drive «Усі, хто має посилання» → `fetch-drive`. Усе — лише в `VIDEO-EDITING-TOOLKIT/job/`. Перевір, що файл справді є, перш ніж казати, що отримано.
3. **Текст і субтитри.** `transcribe --input job/voice.m4a` (аудіофайл без картинки підтримується), повна чернетка з таймкодами в чаті, звичайне погодження субтитрів і `approve --source job/voice.m4a ...`. Замок субтитрів прив'язується до файлу голосу.
4. **Кліпи.** Скажи орієнтир: приблизно один кліп на кожні 3 секунди голосу (для хука — один кліп на 2–3 секунди). Попроси до кожного кліпу 2–5 слів про те, що в кадрі. Запитай, чи всі кліпи власні або є дозвіл автора; без відповіді далі не йди. Instagram-посилання не приймаються. Покажи список `№ | файл | тривалість | що в кадрі` і прямо скажи, якщо кліпів замало. Запитай про звук кліпів: вимкнути (типово) чи тихо фоном.
5. **Монтажна таблиця.** Зроби `contact-sheet` для кожного кліпу, подивись сам і запропонуй таблицю `# | Час голосу | Фраза | Кліп № | Відрізок кліпу (з–до) | Кадрування / зум | Перехід`. Це **пропозиція**: кадри під фрази обирає людина; якщо не знаєш, що пасує, так і скажи. Зміна кадру — приблизно кожні 2–4 секунди. Додай колонку «Перехід»: типово різка склейка; на прохання людини або як пропозицію для 1–3 ключових моментів — перехід із переліку в `VIDEO-EDITING-TOOLKIT/README.md` (плавне перетікання, білий спалах, через чорне, зсув, шторка, коло, наближення, розмиття тощо), людською назвою в таблиці й технічною в `montage-plan.json`. Не став переходи на кожну межу без прохання: у референсах переважають різкі склейки. Якщо команда каже, що в кліпі бракує запасу для переходу, запропонуй інший `clip_in`, коротший перехід або різку склейку. Для експертного відео основні рядки — `VOICE` (саме відео, синхронно з голосом), хук — окремий кліп на початку. Правки — доки людина не напише, що погоджує таблицю.
6. **Склейка.** Перенеси погоджену таблицю в `job/montage-plan.json` і запусти:
   `assemble-voiceover --voice job/voice.m4a --montage job/montage-plan.json --subtitles job/approved_subtitles.json --approval job/subtitle-approval.json --output job/assembled.mp4 --derived-approval job/assembled-approval.json --confirm-montage-approval --confirm-rights`
   `--confirm-montage-approval` — лише після явного погодження саме цієї таблиці в чаті; `--confirm-rights` — лише після відповіді, що кліпи власні або є дозвіл. Команда спершу перевіряє замок субтитрів голосу; без нього нічого не склеює. `job/assembled.mp4` — проміжний файл, **не результат**: людині його не надсилай.
7. **Напис хука.** Свій текст людини або 3–5 варіантів від тебе з погодженого тексту голосу й формул хуків Skill `ig-reel`, голосом бренду з `.user-profile/` (без вигаданих фактів, цифр і обіцянок). Стиль як у референсах: великий жирний рядок + рядок курсивом (`titles` з `"y"` і `"font": "script"`), емодзі — лише якщо людина хоче. Хук — рядок №1 Плану графіки.
8. **Далі — звичайний шлях REEL:** План графіки «По секундах» → `check-graphic-plan --video job/assembled.mp4 ...` → Sound Design Plan → `render --input job/assembled.mp4 --approval job/assembled-approval.json --subtitles job/approved_subtitles.json ...` → `validate` → `contact-sheet` → MP4 і обидва плани в цьому чаті. Не використовуй `suggest-cuts` на склеєному файлі: паузи вже вирішені таблицею.

Межі: студія не розуміє зміст кадру — лише бачить аркуш кадрів і пропонує; не шукає й не генерує B-roll; не завантажує Instagram; переходи — лише з переліку, без власних анімацій. Будь-яка зміна тексту субтитрів → нове погодження й нова склейка; зміна лише таблиці → нове погодження таблиці й нова склейка (субтитри погоджувати не треба). Перевірено лише на синтетичних тестових кліпах — не називай це production-ready.

## Обкладинка рілса (Cover Studio) — execution rules

Коли людина просить обкладинку для свого рілса («зроби обкладинку», «обкладинка з кадру», «обкладинка з мого фото», «напис на обкладинці»), або коли ролик майже готовий — запропонуй її одним запитанням. Обкладинки для постів і каруселей — не тут, а в `/carousel-studio` / `/instagram-content`.

Перед роботою виконай `07-INSTAGRAM-CONTENT-STUDIO/MANDATORY-CONTEXT-RETRIEVAL_UA.md` (дизайн-система, попередні погоджені роботи, стратегія й голос бренду) і коротко звітуй, що знайдено. Шрифти й кольори — лише з затвердженої дизайн-системи (`--tokens .user-profile/design-tokens.json`, якщо файл є й погоджений) або явний вибір людини; не вигадуй фірмовий стиль.

1. **Фон — одне запитання:** кадр із відео, власне фото людини (прикріпити в чат, папка через Remote Control або Google Drive) чи однотонний колір.
   - Кадр: `cover-frames --input job/source.mp4 --count 6` → покажи аркуш `job/cover-frames.png`. Це пропозиція за різкістю й яскравістю, не за змістом; номер кадру обирає людина.
   - Фото чи колаж із чужих картинок не шукай і не генеруй.
2. **Текст:** свій текст людини або 3–5 варіантів хука від тебе — з погодженого тексту відео й формул хуків Skill `ig-reel`, голосом бренду з `.user-profile/`, без вигаданих фактів, цифр і обіцянок. Людина обирає або править.
3. **Перший макет:** склади `job/cover.json` (формат — розділ Cover Studio у `VIDEO-EDITING-TOOLKIT/README.md`), запропонуй 2–3 композиції словами (великий заголовок + підзаголовок курсивом; напис на плашці; заголовок угорі над обличчям) і після вибору запусти `cover`. Виправ усі FAIL до показу. Покажи в чаті `job/cover.png` і `job/cover-guides.png` (рамка видимої частини в сітці профілю, зони інтерфейсу Reels, мініатюра в сітці) і коротко перекажи WARN.
4. **Правки словами — без окремого редактора.** Переклади прохання людини в `cover-edit` і знову запусти `cover`, показавши нове прев'ю:
   - «вище / нижче / лівіше / правіше» → `--move up:40` (типовий крок 40 px; «трохи» — 20, «сильно» — 120);
   - «вгору / посередині / внизу» → `--place top|middle|bottom` (усередині частини, яку видно в сітці);
   - «по лівому краю / по центру / праворуч» → `--align left|center|right`;
   - «більше / менше» → `--size +12` / `--size -12`, «удвічі більше» → `--size x2`, точний розмір → `--size 120`;
   - «інший шрифт» → `cover-fonts` покаже доступні; `--font serif|title|regular|script|heading|...` або шлях до власного .ttf/.otf людини в `job/`;
   - колір, обведення, плашка, ширина рядка, новий чи прибраний блок → `--color`, `--outline`, `--box '#B01E23'`/`--box off`, `--width`, `--add`, `--remove`; новий текст → `--set-text`;
   - «поверни як було» → `cover-edit --undo`.
   Змінюй лише те, що просили; решту погодженого не чіпай.
5. **Погодження:** після явного «погоджую обкладинку» → `cover-approve --cover job/cover.png --confirm-user-approval`. Будь-яка зміна PNG скасовує погодження.
6. **Віддати людині:** PNG `job/cover.png` (1080×1920) у цьому чаті — його завантажують як обкладинку рілса в Instagram вручну (нічого не публікуй сам).
7. **Обкладинка першим кадром у відео (за бажанням):** у плані рендера `"cover": {"image": "job/cover.png", "duration": 0.5}` і `render ... --cover-approval job/cover-approval.json`. Тривалість 0,1–3 с і не довше за початок першого погодженого субтитру — рендер це перевіряє. Запиши це в План графіки рядком №1.

Межі: зони інтерфейсу Reels і обрізання сітки (типово 3:4) приблизні — остаточно перевір у застосунку; контраст — лише орієнтир; колажів із кількох фото поки немає. Перевірено на синтетичних кадрах і фото.

## Студія мемів і GIF (Meme & GIF Studio) — execution rules

Participant guide: `08-VIDEO-STUDIO/MEME-GIF-STUDIO/README.md`. Commands and approval model: `08-VIDEO-STUDIO/MEME-GIF-STUDIO/TECHNICAL-NOTES.md` and the «Студія мемів і GIF» section of `VIDEO-EDITING-TOOLKIT/README.md`. GIPHY rules: `08-VIDEO-STUDIO/MEME-GIF-STUDIO/GIPHY-TERMS-REVIEW.md`. Do not modify or depend on the owner-only experimental V2.

Use it when the participant asks to add a reaction, meme, GIF, picture or short clip on top of their video («встав мем», «гіфку на цьому моменті», «реакцію facepalm»). If «мем» means a meme post or Reels idea rather than an overlay in a ready video, route to `/instagram-content`.

1. **Order.** Subtitle approval (or explicit no-subtitles decision) comes first, exactly as above. Overlays never replace or weaken the Hard Render Lock.
2. **Sources.** Add every clip, meme or picture with one command, `asset-add <source>` (optional `--start/--end`); it detects the source and validates exactly like `asset-import`. GIPHY search only if `media-providers` shows it configured.
   - **From the participant's computer** — the cloud session cannot see their disk. Explain briefly, in Ukrainian, the ways a file gets here: (a) upload to Google Drive with «Усі, хто має посилання» and paste the link — works everywhere; (b) attach the file to the chat *якщо застосунок дозволяє прикріпити файл* (not guaranteed for large videos), then pass the saved path to `asset-add`; (c) connect a folder of their computer through Remote Control in the Claude desktop app (Settings → Claude Code → Remote Control), then take the file from that folder. Never claim a path exists before you checked it.
   - **Google Drive** file link → `asset-add "<link>"` (videos, GIF, PNG, JPEG; relay the Ukrainian sharing hint on `E_DRIVE_*`).
   - **Direct https file link** → `asset-add "<url>"`. A web page is accepted only through its declared og:video/og:image preview; otherwise relay the error and ask for a direct file link or the file. http:// is refused.
   - **YouTube or TikTok** — one public video only (no playlists, channels, profiles). Before running, ask in chat whether the clip is their own or they have the author's permission, and say plainly that YouTube's and TikTok's terms generally prohibit downloading with third-party tools and the participant is responsible; never claim it is legal. Never add cookies, logins, passwords or impersonation, never retry to get around a block. On `E_SOCIAL_LOGIN_REQUIRED`, `E_SOCIAL_BLOCKED`, `E_SOCIAL_RESTRICTED` or `E_SOCIAL_UNAVAILABLE`, relay the Ukrainian message: they save the clip themselves and add it via Drive or from their computer. In the tested cloud session (2026-12-05) both platforms blocked downloads, so set expectations.
   - **Instagram is not supported** (owner decision): `asset-add` refuses Instagram links with `E_SOURCE_NOT_SUPPORTED`; suggest saving the clip themselves and adding it via Drive or from the computer.
   - **Rights.** `--confirm-rights` only after the participant said in chat the clip is their own or they have permission; otherwise the asset stays `license_status: unknown` and render/delivery must mention that rights are not confirmed. `link-check` only classifies a link; it downloads nothing.
3. **No key = no search.** If `GIPHY_API_KEY` is not set, say plainly that GIF search is unavailable, offer the participant's own files, and explain how they can add their own key (guide, section «Як підключити свій ключ GIPHY»). Never ask for the key in chat, never write it into files, never use the owner's or another participant's key, never invent search results. The secure network-secret form injects a header while GIPHY documents an `api_key` URL parameter, so do not claim that form works for GIPHY; recommend a `GIPHY_API_KEY` environment variable in the participant's personal environment, which they enter themselves.
4. **Search.** Send GIPHY only the participant's exact words (`meme-queries` gives wording ideas, which the participant may choose to search with). Keep GIPHY's order. Show 2–3 candidates with preview link, source page and «Powered by GIPHY». Default rating `pg` (`GIPHY_RATING`: `g`, `pg`, `pg-13`).
5. **Approval of the asset.** Download (`media-fetch --confirm-user-approval`) only the exact result the participant approved after seeing it. For every asset, show an `asset-preview` strip in chat before it goes into the plan.
6. **Approval of the overlays.** Put overlays in `edit-plan.json` with `"version": 2`, show the participant the list (asset, output-timeline start–end, position, size), and only after explicit approval of the whole list run `approve-overlays --approve-ids <all ids> --confirm-user-approval`. Rejected overlays are removed from the plan first; partial approval does not exist. Any later change (asset, timing, position, cuts, zoom, titles, source) makes the approval stale: show the new version and ask again.
7. **Render/QC.** `render` checks the subtitle lock and then the overlay approval. Overlays are muted. After rendering, look at `contact-sheet` for overlays covering faces, subtitles or platform UI, and fix before delivery. Mention in the delivery message which overlays came from GIPHY (with source pages) and that the participant decides about public or commercial use.
8. **Privacy and cleanup.** All assets, search files and previews stay in the ignored `VIDEO-EDITING-TOOLKIT/job/`; commands refuse non-ignored paths inside the repository. After delivery, show `asset-cleanup --all` (dry run), and delete with `--confirm-delete` only after the participant agrees; delete `job/search/` the same way.
9. **Honesty.** Not run yet: real GIPHY search with a key, a real participant video with overlays, same-chat delivery of such a render. The GIPHY Terms of Service were not readable and GIPHY's docs ask not to store copies of media; the job-scoped download is an owner decision, not legal approval. Do not describe the studio as production-ready.

## Advanced Reel Motion Effects Engine

Integrate the MIT-licensed upstream project `ravexcode/claude-reel-motion-effects-skill` (https://github.com/ravexcode/claude-reel-motion-effects-skill) as an optional backend separate from the current FFmpeg Toolkit V1. Preserve its LICENSE and copyright notice when copying/adapting code; document source version, modifications and dependency/model licences.

The upstream skill supplies 17 effect template IDs: `orbit`, `couch-wall`, `ui-world`, `frame-break`, `digital-zoom`, `phone-mockup`, `checklist`, `headline-wall`, `zoom-through-cut`, `chart-grow`, `pull-back-reveal`, `green-screen`, `paper-cut`, `doodle-boil`, `vertigo`, `cover-story`, `glass-type`. Read upstream `references/effects.md` before using each template and honor its params and matte requirements. Use actual screenshots/assets only when supplied; never fabricate evidence, customer comments, results or product interfaces.

### Chat command aliases to implement
- `/motion-effects check` — dependency/model checks with PASS/FAIL/NOT RUN.
- `/motion-effects list` — list all effects with matte requirement, suitable use and real implementation status.
- `/motion-effects preview <video> --effect <id> --at "<word or phrase>" [--duration 3]` — render a short example from the user's footage.
- `/motion-effects preview-all <video>` — render a batch preview of all 17 effects using one suitable trigger/segment per effect and create a labelled comparison contact sheet/reel.
- `/motion-effects compare <video> --effects orbit,paper-cut,glass-type --at "<phrase>"` — compare selected effects on the same source segment.
- `/motion-effects auto <video>` — analyse transcript/visuals, propose suitable effects and trigger times; wait for plan approval.
- `/motion-effects apply <video> --effect <id> --at "<word or phrase>"` — add an approved scene and re-render full video.
- `/motion-effects revise <scene-id> <instruction>` and `/motion-effects remove <scene-id>` — revise/remove one scene and reassemble.
- `/motion-effects export-contact-sheet <job-id>` — return a labelled sheet if the chat host supports image attachments.

### Як людина дізнається про ефекти
На запит «які є ефекти», «покажи ефекти», «що можна додати у відео» відповідай українською за `08-VIDEO-STUDIO/MOTION-EFFECTS-CATALOG_UA.md`: людські назви, як виглядає, коли доречний, що потрібно від людини. Не показуй сирий вивід `motion_effects.py list` і технічні ID як основну відповідь (ID — лише в дужках). Шість нереалізованих ефектів згадуй одним рядком як недоступні. Якщо каталог розходиться з `motion_effects.py check`, правда — за `check`; повідом про розбіжність і онови каталог.

### CLI wrappers (Motion Effects: partial)
`motion_effects.py` рендерить 12 з 18 ефектів:

- FFmpeg без маски (V1): `digital-zoom`, `zoom-through-cut`, `checklist`.
- З маскою людини (MODNet, CPU): `text-behind-head`, `headline-wall`, `couch-wall`, `green-screen`, `chart-grow`, `frame-break`, `cover-story`, `doodle-boil`, `paper-cut`.

`orbit`, `vertigo`, `glass-type` спробувано й відхилено через якість. `ui-world`, `phone-mockup`, `pull-back-reveal` і upstream Chrome-рушій не реалізовані: вони завершуються помилкою `not implemented`. Не називай це повним рушієм, production-ready чи перевіреним на реальних роликах. Прапорці й межі — у `08-VIDEO-STUDIO/MOTION-EFFECTS-ENGINE-INTEGRATION.md`.

Порядок для matte-ефекту:

1. Підготуй середовище: `matte-setup` завантажує ваги з перевіркою SHA-256. Ваги ніколи не комітяться.
2. Запусти `matte --input <відео>` (≈ 5–6 хв на 90 с) і покажи людині QA-аркуш.
3. Погодь у чаті ефект, момент і контент. Контент дає лише людина: слово, заголовки, власні фото, власний фон, власні перевірені числа (без них `chart-grow` відмовляє).
4. Зроби `preview` / `compare` і покажи їх як пропозицію.
5. Лише після погодження прев'ю — `apply --confirm-effect-approval`.

Hard Render Lock діє для всіх `preview`/`compare`/`apply`. Відмову ефекту («текст сховається за головою», «немає вільного фону») передай людині українською та запропонуй інший момент або ефект. Не обходь відмову.

**Що перевірити очима в QA-аркуші та прев'ю:** краї волосся, руки й пальці, швидкі рухи й повороти голови, окуляри, мікрофон. Стіл чи крісло модель може вважати людиною. Графіка не має закривати обличчя, а текст позаду людини має читатися.

`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py check`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py matte-setup`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py matte --input <private-video>`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py list`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py preview --input <private-video> --effect <id> --at "<phrase>" --duration 3`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py preview-all --input <private-video>`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py compare --input <private-video> --effects text-behind-head,cover-story --text "<слово>" --at "<phrase>"`
`python VIDEO-EDITING-TOOLKIT/scripts/motion_effects.py apply --input <private-video> --effect <id> --at "<phrase>" --confirm-effect-approval`

### Required execution workflow
1. Work only on a private source video securely present in the current job workspace. Never commit source footage, extracted frames, mattes, contact sheets or rendered videos to Git.
2. Inspect metadata and generate word-level transcript timestamps in the actual spoken language.
3. Enforce the existing exact subtitle approval/no-subtitles gate before any preview render, contact sheet or final render.
4. Analyse script, spoken words, gestures, assets and composition. Propose trigger word/time, effect, what appears, duration and rationale; obtain explicit effect-plan approval.
5. Generate one matte only if approved effects require it. Inspect matte edges, holes, flicker and silhouette before use.
6. Prepare each scene using the upstream template, documented params and scene-local word timings. Render via the upstream headless Chrome engine and create a contact sheet.
7. Review face visibility, word alignment, safe zones, text legibility, clipping, matte artefacts and scene rhythm. Iterate only affected scenes.
8. Assemble approved scenes over original footage, preserve original audio, perform full QC and deliver MP4 plus four-column Graphic Plan and separate Sound Design Plan in the same chat where host file attachments are supported.
9. Keep intermediates under ignored temporary job storage and clean them under the retention policy after confirmed delivery.

Upstream runtime requirements: Python 3.9+, FFmpeg, Node 18+, Chrome/Chromium via Playwright, faster-whisper; matte scenes additionally use onnxruntime, numpy and opencv-python-headless. Install in an isolated pinned environment, run the upstream doctor script and verify model downloads. Do not assert setup is complete until checks pass.

Timing and design: trigger 2–3 frames before a spoken word where appropriate; entrance 0.2–0.35 s, readable hold, clean exit; one main idea at a time; no identical heavy effect back-to-back; at least 1.5 s plain talking between heavy effects unless plan justifies otherwise; conservative top 220 px, bottom 380 px, right 140 px reserves; foreground graphics never obscure the face; behind-speaker graphics require a clean matte. Scene animation must be deterministic as a function of frame/time.

Track effect statuses independently: SPECIFIED, TEMPLATE_IMPORTED, RENDERABLE, QC_PASSED, PRODUCTION_READY. Never mark an effect implemented because documentation was added. Keep current FFmpeg Toolkit V1 intact; prove one matte-free scene (checklist) and one matte scene (paper-cut) before expanding.
