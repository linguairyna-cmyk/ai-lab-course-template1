# Graphics Kit (шаблони графіки й схем)

Дев'ять схем для ролика, намальовані одним кодом як функція часу: `objections`, `windows`, `notify` (поверх відео) і `files`, `rings`, `compare`, `process`, `prompt`, `proof` (на весь екран).

- `gfx_kit.js` — `GK.html(spec, t)` повертає HTML одного кадру. Той самий файл вбудовано в сторінку «Студія монтажу» для примірки, тому примірка й рендер збігаються.
- `render.mjs` — кадри з прозорим фоном → `overlay.mov`; з `--onto`, `--at`, `--result` одразу накладає на відео.

```
node render.mjs --spec spec.json --out outdir --onto in.mp4 --at 3.2 --result out.mp4
```

`spec.json`: `{ "type": "compare", "duration": 3.5, "params": { ... } }` — той самий вигляд, у якому сторінка зберігає правку `graphic`.

Межі: «слово за головою» (`headword`) тут немає, це ефект `text-behind-head` з маскою. Варіант «за спиною» для `objections` і `windows` потребує маски людини окремим кроком. Перевірено на одному вертикальному відео 1080×1920; кольори — нейтральні або з `.user-profile/design-tokens.json` (чи `--theme`), шрифт Montserrat.
