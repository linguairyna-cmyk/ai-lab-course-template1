# GIPHY: огляд правил і що реалізовано

Це не юридичний висновок і не погодження від GIPHY. Документ фіксує, що прочитано, яке рішення ухвалено і що саме робить код.

## 1. Огляд від 2026-12-02 (перенесено з гілки `claude/gifted-bell-5d5zyr`)

Прочитано: `developers.giphy.com/docs/api/`, `/docs/api/endpoint/`, `/docs/api/schema/`. Умови використання GIPHY API (`support.giphy.com/hc/en-us/articles/360028134111`, а також `giphy.com/terms`, що перенаправляє на `support.giphy.com/hc/en-us/articles/360020027752`) повернули **HTTP 403** і не були прочитані. Тому комерційне використання, права на контент, використання в AI/автоматизованих інструментах і атрибуція всередині експортованого відео **не перевірені**.

Опубліковані правила API (розділ документації «Prohibited Integration Practices»), які стосуються цього процесу:

| Правило GIPHY (цитата з документації для розробників) | Що це означає для студії |
|---|---|
| "Do not cache API responses or media URLs or cache or store copies of GIPHY's media assets." | Процес завантажує GIF у завдання й вшиває її в MP4; результати пошуку записуються в JSON-файл |
| "Do not proxy requests to GIPHY … All requests to GIPHY should be made directly from the client side" | Toolkit працює в хмарній сесії, а не в клієнтському застосунку |
| "Do not reorder content or filter out our content returned from GIPHY's search …" | Детерміноване переранжування та фільтрація |
| Пошуковий запит "should be the exact terms the user searched for without any correction/enhancement" | Розширення запитів EN/UK за емоцією |
| "Do not mix GIPHY's content with content from other providers in the same grid." | Змішування результатів кількох провайдерів |
| Атрибуція: застосунки мають "conspicuously display 'Powered By GIPHY' attribution marks where the API is utilized" | Показ у чаті; вимога щодо експортованого відео невідома |

Технічні факти з документації: усі ключі спершу beta, ліміт 100 запитів на годину; для production потрібна заявка, ціна «обговорюється email» (публічної ціни немає); пошук — `GET https://api.giphy.com/v1/gifs/search` з `api_key`, `q` (до 50 символів), `limit` (beta — до 50), `offset`, `rating`, `lang`; рендиції `original`, `fixed_width`, `fixed_width_small`, `preview_gif`, `downsized*` з `url`, `width`, `height`, `size`, `mp4`, `webp`. Авторитетного списку медіахостів документація не публікує.

Висновок огляду тоді: GIPHY **не вмикати**, MVP — лише власні файли користувача.

## 2. Рішення власника курсу — 2026-12-05

«Давай додамо, але так щоб інші могли теж користуватися». GIPHY увімкнено як **необов'язкове** джерело, яке кожен учасник підключає **власним** ключем. Без ключа студія працює з власними файлами учасника.

Конфлікт із правилом «do not … store copies of GIPHY's media assets» **залишається**: щоб вставити GIF у ролик, її треба тимчасово завантажити. Рішення ухвалено свідомо, з обмеженнями нижче. Відповідальність за публікацію ролика з GIF з GIPHY несе учасник, який використовує свій ключ і погоджується з умовами GIPHY.

## 3. Що реалізовано в коді (`VIDEO-EDITING-TOOLKIT/scripts/media_providers.py`, `media_fetch.py`)

| Правило / ризик | Реалізація | Тест |
|---|---|---|
| Ключ учасника, не спільний | `GIPHY_API_KEY` лише зі змінної середовища; ключ не пишеться у файли результатів і не показується в помилках | `test_meme_gif_studio.GiphyProviderTests`, `test_meme_search.test_api_key_is_not_leaked_in_errors` |
| Без ключа | `E_PROVIDER_UNAVAILABLE` з назвою змінної та підказкою про `asset-import`; жодного мережевого запиту | `test_without_key_search_is_unavailable_and_makes_no_request` |
| Точний запит | у GIPHY іде лише перший варіант (точні слова учасника); варіанти EN/UK — тільки підказки для Claude | `test_search_service_keeps_giphy_rules` |
| Без зміни порядку | `allows_reordering=False`: порядок GIPHY зберігається, оцінка лише пояснювальна | те саме |
| Без змішування | `allows_mixing_providers=False` | `test_mixing_forbidden_providers_is_refused` |
| Атрибуція | `attribution: "Powered by GIPHY"` у кожному результаті, у файлі пошуку й у маніфесті asset; Claude показує її поруч із результатами в чаті | `test_normalisation_attribution_and_media_allowlist` |
| Рейтинг | `rating` завжди передається; дозволено `g`, `pg`, `pg-13`; за замовчуванням `pg` (`GIPHY_RATING`); `r` відхиляється | `test_r_rating_is_refused`, `test_default_rating_from_environment` |
| Не накопичувати | завантаження лише однієї погодженої GIF (`media-fetch --confirm-user-approval`), лише з результатів не старших за 1 годину, лише в ігнороване сховище завдання; запис `retention: "job"`; тимчасові URL медіа не зберігаються в маніфесті; видалення — `asset-cleanup` після згоди | `FetchTests` |
| Безпека мережі | лише HTTPS, allowlist `api.giphy.com` і `media*.giphy.com`/`i.giphy.com`, перевірка кожного редіректу, лише публічні IP, ліміти розміру й таймаути | `SecureHttpClientTests` |

Не реалізовано і не стверджується:

- юридична перевірка Умов GIPHY (сторінка була недоступна);
- автоматична атрибуція всередині відео (вимога GIPHY щодо експортованого відео невідома; учасник може сам додати згадку в підпис);
- запити «з клієнтського боку»: запити йдуть із хмарної сесії учасника;
- production-ключ GIPHY і ліміти понад beta.

## 4. Мережа (перевірено 2026-12-05 у хмарній сесії)

`curl -sI https://api.giphy.com` через проксі сесії: з'єднання встановлено, відповідь `HTTP/2 401` (без ключа). Тобто хост досяжний, потрібен ключ. Реальний пошук із ключем **не виконувався**.

Захищена форма network secret у Claude Code додає ключ як HTTP-заголовок, а GIPHY у документації приймає `api_key` як параметр адреси. Чи читає GIPHY ключ із заголовка, перевірити без справжнього ключа неможливо (усі варіанти дають однакове `401 Unauthorized`). Тому рекомендований спосіб — змінна середовища `GIPHY_API_KEY` в особистому середовищі учасника.
