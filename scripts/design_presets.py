#!/usr/bin/env python3
"""Готові набори шрифтів і кольорів для каруселей (03-CAROUSEL-STUDIO/design-presets.json).

  python3 scripts/design_presets.py list       коротка таблиця наборів
  python3 scripts/design_presets.py check      перевірка: шрифти є в бібліотеці, контраст проходить
  python3 scripts/design_presets.py gallery    HTML-галерея: кожен набір на прикладі слайда
  python3 scripts/design_presets.py markdown   текст для 03-CAROUSEL-STUDIO/DESIGN-PRESETS_UA.md

Лише читає локальні файли. Набір — чернетка для людини без дизайн-системи, а не її заміна.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRESETS = ROOT / "03-CAROUSEL-STUDIO" / "design-presets.json"
FONTS = ROOT / "VIDEO-EDITING-TOOLKIT" / "fonts" / "font-library.json"
MIN_TEXT, MIN_ACCENT = 4.5, 3.0  # текст і великий акцентний текст за WCAG


def _lum(hex_: str) -> float:
    h = hex_.lstrip("#")
    out = []
    for i in (0, 2, 4):
        v = int(h[i:i + 2], 16) / 255
        out.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def load():
    presets = json.loads(PRESETS.read_text(encoding="utf-8"))["presets"]
    fonts = {f["key"]: f for f in json.loads(FONTS.read_text(encoding="utf-8"))["fonts"]}
    return presets, fonts


def check() -> list[str]:
    presets, fonts = load()
    errors, seen = [], set()
    for p in presets:
        pid = p["id"]
        if pid in seen:
            errors.append(f"{pid}: дубль id")
        seen.add(pid)
        for role in ("heading", "body", "accent_font"):
            key = p.get(role)
            if key and key not in fonts:
                errors.append(f"{pid}: шрифту «{key}» ({role}) немає в бібліотеці")
        c = p["colors"]
        for k in ("bg", "text", "accent", "soft"):
            if not (isinstance(c.get(k), str) and len(c[k]) == 7 and c[k][0] == "#"):
                errors.append(f"{pid}: колір {k} має бути #RRGGBB")
                break
        else:
            for label, fg, bg, need in (("текст/фон", c["text"], c["bg"], MIN_TEXT),
                                        ("акцент/фон", c["accent"], c["bg"], MIN_ACCENT),
                                        ("текст/м'який фон", c["text"], c["soft"], MIN_TEXT)):
                r = contrast(fg, bg)
                if r < need:
                    errors.append(f"{pid}: {label} контраст {r:.2f} < {need}")
    return errors


def _name(fonts, key):
    return fonts[key]["family"] if key else None


def markdown() -> str:
    presets, fonts = load()
    L = ["# Готові набори шрифтів і кольорів для каруселей", "",
         "Для людини, у якої ще немає власної дизайн-системи, або коли хочеться свіжого вигляду. "
         "Набір — **чернетка**: він не замінює затверджену дизайн-систему, а стає нею лише після погодження. "
         "Усі шрифти з бібліотеки AI LAB (є і, ї, є, ґ), а контраст кольорів перевірено: "
         f"текст на фоні не нижче {MIN_TEXT}:1, акцент — не нижче {MIN_ACCENT}:1 (для великого тексту й плашок).", ""]
    for p in presets:
        c = p["colors"]
        accent = f", акцентні слова — {_name(fonts, p['accent_font'])}" if p.get("accent_font") else ""
        L += [f"## {p['name']} (`{p['id']}`)", "",
              f"- **Настрій:** {p['mood']}",
              f"- **Кому підходить:** {p['for']}",
              f"- **Шрифти:** заголовок — {_name(fonts, p['heading'])}, текст — {_name(fonts, p['body'])}{accent}",
              f"- **Кольори:** фон `{c['bg']}`, текст `{c['text']}`, акцент `{c['accent']}`, м'який фон `{c['soft']}`",
              f"- **Контраст:** текст/фон {contrast(c['text'], c['bg']):.1f}:1, акцент/фон {contrast(c['accent'], c['bg']):.1f}:1", ""]
    L += ["## Для Claude", "",
          "- Пропонуй 2–3 набори за настроєм і темою людини, коли `.user-profile/design-system.md` ще немає, або на пряме прохання «покажи варіанти». Затверджену дизайн-систему набором не підміняй.",
          "- Дані: `03-CAROUSEL-STUDIO/design-presets.json`; шрифт у design tokens — `python3 VIDEO-EDITING-TOOLKIT/fonts/font_library.py tokens <ключ> --role heading`.",
          "- Колір чи шрифт, які людина змінила, перевір `node 03-CAROUSEL-STUDIO/carousel-kit/palette.mjs --contrast \"#текст\" \"#фон\"`.",
          "- Новий набір додавай у JSON і запускай `python3 scripts/design_presets.py check`; цей файл відтворює `python3 scripts/design_presets.py markdown`.", ""]
    return "\n".join(L)


def gallery() -> str:
    from html import escape
    presets, fonts = load()
    cards = []
    for p in presets:
        c = p["colors"]
        h, b = _name(fonts, p["heading"]), _name(fonts, p["body"])
        a = _name(fonts, p.get("accent_font"))
        accent_style = f"font-family:'{a}';font-size:30px;" if a else ""
        cards.append(f"""<figure>
<div class="slide" style="background:{c['bg']};color:{c['text']};font-family:'{b}',sans-serif">
<span class="tag" style="background:{c['accent']};color:{c['bg']}">01 / 07</span>
<h2 style="font-family:'{h}',serif">Заголовок слайда, який зупиняє скрол</h2>
<p>Так виглядає основний текст каруселі: коротко, читабельно, з <b style="color:{c['accent']};{accent_style}">виділеним акцентом</b>.</p>
<div class="box" style="background:{c['soft']}">Плашка з додатковою думкою</div>
</div>
<figcaption><b>{escape(p['name'])}</b><br>{escape(h)} + {escape(b)}<br>{escape(p['mood'])}</figcaption>
</figure>""")
    return f"""<!doctype html><html lang="uk"><meta charset="utf-8"><title>Набори шрифтів і кольорів для каруселей</title>
<style>body{{margin:0;padding:24px;background:#e9e7e4;font-family:Inter,sans-serif;display:grid;grid-template-columns:repeat(4,270px);gap:24px;justify-content:center}}
figure{{margin:0}}.slide{{width:270px;height:337px;box-sizing:border-box;padding:22px;display:flex;flex-direction:column;gap:12px;border-radius:6px;overflow:hidden}}
.slide h2{{font-size:25px;line-height:1.12;margin:6px 0 0;font-weight:700}}.slide p{{font-size:13.5px;line-height:1.4;margin:0}}
.tag{{align-self:flex-start;font-size:10px;padding:3px 9px;border-radius:20px;letter-spacing:.5px}}
.box{{margin-top:auto;padding:10px 12px;font-size:12px;border-radius:6px}}figcaption{{font-size:12px;line-height:1.45;margin-top:8px;color:#333}}</style>
<body>{''.join(cards)}</body></html>
"""


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "list"
    if cmd == "check":
        errs = check()
        for e in errs:
            print("FAIL", e)
        print("OK" if not errs else f"{len(errs)} помилок")
        return 1 if errs else 0
    if cmd == "gallery":
        sys.stdout.write(gallery())
        return 0
    if cmd == "markdown":
        sys.stdout.write(markdown())
        return 0
    presets, fonts = load()
    for p in presets:
        print(f"{p['id']:15} {p['name']:22} {_name(fonts, p['heading'])} + {_name(fonts, p['body'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
