# Personal profiles — templates only

Ця папка містить **нейтральні шаблони**, а не персональні дані конкретної людини.

Під час першого запуску Claude проводить онбординг через Skill `/onboarding` і створює персональні файли локально в корені проєкту:

`.user-profile/`
- `voice.md` — паспорт голосу: правила голосу бренду, усі правки до текстів і спостереження зі зразків;
- `brand-dna.md` — Brand DNA;
- `audience.md` — аудиторія;
- `profile.json` — структуровані налаштування;
- `onboarding-status.json` — стан онбордингу.

Папка `.user-profile/` додана до `.gitignore` та виключена з експортованого ZIP. Не додавай туди паролі, токени або приватні дані, які не потрібні для роботи Toolkit.

Кожен користувач має створювати власний профіль і затверджувати його. Не передавай персональний профіль автора Toolkit наступному користувачу.


## Додаткові нейтральні шаблони

- business-profile.template.md — діяльність і модель роботи;
- offers.template.md — каталог оферів;
- proof-bank.template.md — докази та дозволи на публікацію;
- voice-evidence.template.md — порожня таблиця спостережень для розділу 11 паспорта голосу;
- design-system.template.md — дизайн-система зі статусом draft/approved.
- sources.template.md — особисті посилання на папки з матеріалами (наприклад, Threads-папка).
- design-tokens.template.json — точні параметри дизайн-системи для Carousel Kit (`.user-profile/design-tokens.json`);
- corrections-log.template.md — журнал правок до візуалу (правки до текстів — у паспорті голосу), з якого повторювані коментарі стають правилами (після погодження);
- carousel-passport.template.md — паспорт каруселі: як людина любить робити каруселі (макети, обкладинка, щільність тексту, відхилене), лише погоджені вподобання (`.user-profile/carousel-passport.md`);
- reference-style.template.md — стиль-референс, складений із прикладів, які людина надіслала (`.user-profile/reference-styles/<назва>.md`): статус REFERENCE, не дизайн-система; має журнал використання, з якого система вчиться.
- story-bank.template.md — банк історій і думок людини для текстів (`.user-profile/story-bank.md`);
- audience-phrases.template.md — слова аудиторії дослівно, без імен (`.user-profile/audience-phrases.md`);
- approved-example.template.md — формат прикладу для банку погоджених і відхилених матеріалів (`.user-profile/approved-examples/`).
- video-glossary.template.md — словник термінів для субтитрів відео (`.user-profile/video-glossary.txt`).
- video-style.template.md — стиль монтажу роликів, складений із власних роликів чи референсів (`.user-profile/video-style.md`).
- session-log.template.md — журнал сесій для «що далі» (`.user-profile/session-log.md`);
- topics-log.template.md — журнал тем для попереджень про повтори (`.user-profile/topics-log.md`);
- content-results.template.md — розбір статистики публікацій і запропоновані зміни (`.user-profile/content-results/`).

Заповнені персональні версії створюй тільки в .user-profile/; їх не можна комітити у звичайні гілки або включати до спільного ZIP. Між чатами їх автоматично переносить пам'ять AI LAB (гілка `ai-lab-memory` власного приватного репозиторію) — `00-START-HERE/MEMORY-BETWEEN-CHATS_UA.md`.
