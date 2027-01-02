# Протокол сторінки «Студія монтажу»

Коли приходить «СТУДІЯ МОНТАЖУ · <сигнал> · job <id>»: прочитай тред (`read_comments`), візьми документ
`jobs/<id>` (`db_get`), зроби крок, запиши результат у сховище сторінки (`db_write`, `upload_asset`), коротко
відповідай у треді (`reply_comment`). Результат лишається на сторінці; у чат — лише фінал. Поверх цього діють
`video-studio-v2/SKILL.md`, `.user-profile/video-style.md` і `.user-profile/voice.md`, якщо вони є.

## Дані
`jobs/{id}`: `name, notes, source, stage, message, progress, eta, blocked, updatedAt, version, versions [{n,video,note}],
subtitles [{start,end,text}], styles [{k,name,img}], look, subLook, video, video_full, thumb, duration,
steps [{n,s,p}], marks, breaks, dropped, cuts [{at,len,reason,src}], kept, fx [{t,dur,kind,name}],
checks [{ok,text,t,tab}], plan [{a,b,sub,cam}], sound [{t,name,why,level,src}], cover, caption`.
`mnotes/{id}`: `job, t, text, kind, status (new|sent|done|blocked), reply`.
`presets/{id}`: `name, look, lookName, subLook, pace, sound [{name}], fx [назви], wish, from, archived` — власні стилі людини.
`lib/sfx`: `{groups: [{id,name,when,level,n,slot,cc0,asset}]}`.

`source`: `{kind:"asset", parts}` — частини по 30 МБ (`read_asset` по черзі, склеїти у `VIDEO-EDITING-TOOLKIT/job/`)
або `{kind:"drive", url}` (`video_toolkit.py fetch-drive`).
`stage`: draft → requested → transcribing → subtitles → subs_approved → styles → render_requested → rendering →
review ⇄ fix_requested → fixing → final_requested → final. Не можеш продовжити — `blocked: "<причина>"`.

## Сигнали
1. **НОВЕ ВІДЕО** — транскрипція; `subtitles` (сумнівні слова в [дужках]), `stage: subtitles`. Нічого не рендерити.
2. **СУБТИТРИ ПОГОДЖЕНО** — запиши погодження в job state (Hard Render Lock), покажи приклади всіх доступних
   стилів на її відео в `styles`, `stage: styles`. «БЕЗ СУБТИТРІВ» — запиши рішення й переходь до рендера.
3. **СТИЛЬ ОБРАНО: X** — План графіки (4 колонки), Sound Design Plan, рендер; `video` (легка копія ≤30 МБ),
   `version`, `stage: review`. З «ЯК У РОЛИКУ <id>» візьми звідти стиль, вигляд субтитрів, щільність пауз і ті
   самі групи звуків.
   З «МІЙ СТИЛЬ <id>» (або правка `like` з полем `preset`) прочитай `presets/<id>` і повтори: стиль, вигляд
   субтитрів, щільність пауз, групи звуків, типи вставок і `wish`. Правила погоджень і Плани — ті самі.
4. **ВИПРАВ** — правки `mnotes` зі `status: sent`; після рендера кожній `done` або `blocked` + `reply`.
5. **ОБКЛАДИНКА** — `cover {t,title}`: чистий кадр із джерела, обкладинка в Design, заголовок не змінювати;
   `cover {status: ready, img, url}`. `stage` не чіпати.
6. **ПІДПИС** — `caption {wish}`: лише погоджений текст ролика й перевірені факти, вичитка `copy-editing` і
   `ig-human`; `caption {status: ready, text}`. Нічого не публікувати. Правки людини (`edited`) не перезаписувати.
7. **ФІНАЛ** — рендер з оригіналу (`source`), повна роздільність, crf 18; файл порізати на частини по 30 МБ
   (`split -b 30000000`), завантажити (`upload_asset`, `origin: person`), записати
   `video_full {parts, bytes, version}`, `stage: final`; повний файл, План графіки й план звуку — у чат.

Під час довгих кроків оновлюй `message`, `progress`, `updatedAt`. Нова версія після фіналу стирає `video_full`.

## Типи правок (`kind`)
`text` {seg,was,now} (застосування = погодження нового тексту), `mark`, `breaks`, `drop`, `style`, `sublook`,
`like`, `pace` {tighter|airier}, `restore` {cut}, `cut` {t}; `sound` (прибрати), `sound_add`
{sound:{id:"<група>-NN"}} — брати саме цей файл бібліотеки, `sound_move` {t,from}; `insert`, `break`,
`transition` {type: dip|dissolve|iris|slide|wipe|pixel|flash|j-cut|l-cut} (`j-cut` / `l-cut`: рендер з `--transcript`;
відмовив через губи — `blocked` з поясненням, `lips_ok` сам не став), `fx_remove`, `fx_move`;
`text_fx` {typewriter|marker|word-swap|checklist} — `v2/effects.py`;
`graphic` {type,duration,params,behind} — 9 схем: `node VIDEO-EDITING-TOOLKIT/v2/gfx_kit/render.mjs
--spec spec.json --out <dir> --onto <video> --at <t> --result <out>`; `headword` — ефект `text-behind-head`
з маскою (покажи перевірочний кадр). Правило порушене чи зробити якісно не вдається — `blocked` із поясненням.
