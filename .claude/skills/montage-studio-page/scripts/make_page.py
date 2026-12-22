#!/usr/bin/env python3
"""Make the person's studio page: the skill's studio.html with their graphic colours, if they have any."""
import argparse
import json
import re
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parents[2]


def theme_from(tokens: Path) -> dict[str, str]:
    if not tokens.is_file():
        return {}
    data = json.loads(tokens.read_text(encoding="utf-8"))
    c = data.get("colors", data)
    raw = {"light": c.get("light") or c.get("background"), "accent": c.get("accent"),
           "dark": c.get("dark") or c.get("text"), "mid": c.get("mid") or c.get("muted"),
           "main": c.get("main") or c.get("muted")}
    return {k: v for k, v in raw.items() if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, help="where to write index.html")
    p.add_argument("--tokens", default=str(ROOT / ".user-profile" / "design-tokens.json"))
    a = p.parse_args()
    page = (SKILL / "assets" / "studio.html").read_text(encoding="utf-8")
    theme = theme_from(Path(a.tokens))
    page = page.replace("/*__THEME__*/", f";GK.theme({json.dumps(theme)});" if theme else "", 1)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(page, encoding="utf-8")
    print(json.dumps({"page": a.out, "theme": theme}))


if __name__ == "__main__":
    main()
