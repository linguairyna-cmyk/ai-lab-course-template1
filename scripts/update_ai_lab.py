#!/usr/bin/env python3
"""Оновлення власної копії AI LAB з шаблону.

    python3 scripts/update_ai_lab.py [--source <шлях-або-git-URL-шаблону>] [--ref main] [--apply] [--force]

За замовчуванням нічого не змінює: лише показує план (dry run).
З --apply переносить системні файли нової версії у поточну папку. Нічого не комітить і не пушить.

Ніколи не чіпає:
  - .user-profile/ (особисті дані), .env*, .git/
  - PROJECTS/ (власні проєкти), крім PROJECTS/README.md і PROJECTS/_TEMPLATES/
  - ai-lab-clients.json (список клієнтів у режимі кількох клієнтів)
  - PERSONAL-PROFILES/: оновлюються лише README.md і файли *.template.*;
    особисті довідники й правила («запам'ятай») залишаються як є

Маніфест .ai-lab-version.json (з шаблону) зберігає хеші файлів версії, з якої зроблено копію.
Завдяки йому скрипт відрізняє «файл змінили в новій версії» від «файл змінила сама людина»:
  - файл змінено лише в шаблоні               → оновлюється;
  - файл змінено людиною, а в шаблоні — ні    → залишається як є;
  - змінено і там, і там                      → КОНФЛІКТ: не перезаписується без --force;
  - файл видалено з шаблону, людина не міняла → видаляється; міняла → залишається.
Маніфест шаблону може містити також history — відбитки (sha256) усіх колишніх версій кожного
файлу з історії AI LAB. Якщо файл людини збігається з будь-якою колишньою версією, людина його
не правила, і він оновлюється без --force. Так оновлюються й старі копії без маніфесту.
Без маніфесту (стара копія) скрипт нічого не видаляє; відмінні файли, яких немає в history,
вважаються конфліктами й оновлюються лише з --force.

Код виходу: 0 — успіх; 1 — є конфлікти або потрібен --force; 2 — помилка вхідних даних.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MANIFEST = ".ai-lab-version.json"
DEFAULT_TEMPLATE_URL = "https://github.com/linguairyna-cmyk/ai-lab-course-template1"


class UpdateError(Exception):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def is_protected(rel: str) -> bool:
    """True — файл належить людині й оновлення його не чіпає."""
    parts = rel.split("/")
    if parts[0] in {".git", ".user-profile"} or parts[0].startswith(".env"):
        return True
    if parts[0] == "PROJECTS":
        return not (rel == "PROJECTS/README.md" or rel.startswith("PROJECTS/_TEMPLATES/"))
    if parts[0] == "PERSONAL-PROFILES":
        name = parts[-1]
        return not (rel == "PERSONAL-PROFILES/README.md" or ".template." in name)
    if rel == "ai-lab-clients.json":
        return True  # список клієнтів людини (00-START-HERE/MULTIPLE-CLIENTS_UA.md)
    if rel == MANIFEST:
        return True  # записується окремо після оновлення
    return False


def list_files(root: Path) -> dict[str, Path]:
    out = {}
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel.startswith(".git/") or "/__pycache__/" in f"/{rel}" or rel.endswith((".pyc", ".pyo")):
            continue
        out[rel] = p
    return out


def fetch_source(source: str, ref: str, workdir: Path) -> Path:
    local = Path(source).expanduser()
    if local.is_dir():
        return local.resolve()
    target = workdir / "source"
    cmd = ["git", "clone", "--quiet", "--depth", "1", "--branch", ref, source, str(target)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise UpdateError(
            "Не вдалося завантажити шаблон. Перевір посилання й доступ до шаблону.\n" + result.stderr.strip()
        )
    return target


def load_manifest(root: Path) -> dict | None:
    path = root / MANIFEST
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise UpdateError(f"{MANIFEST} пошкоджений: {exc}") from exc
    if not isinstance(data.get("files"), dict):
        raise UpdateError(f"{MANIFEST}: немає списку files")
    return data


def build_manifest(root: Path, version: str) -> dict:
    files = {rel: sha256(p) for rel, p in sorted(list_files(root).items()) if rel != MANIFEST}
    return {"version": version, "files": files}


def plan_update(local_root: Path, source_root: Path) -> dict:
    old = load_manifest(local_root)
    new = load_manifest(source_root)
    src_files = {r: p for r, p in list_files(source_root).items() if not is_protected(r)}
    loc_files = {r: p for r, p in list_files(local_root).items() if not is_protected(r)}
    old_hashes = old["files"] if old else {}
    history = (new or {}).get("history") or {}

    plan = {"add": [], "update": [], "keep_local": [], "conflict": [], "delete": [], "keep_deleted": [],
            "unchanged": 0, "has_manifest": old is not None,
            "old_version": old.get("version") if old else None,
            "new_version": new.get("version") if new else None}
    for rel, src in sorted(src_files.items()):
        src_h = sha256(src)
        loc = loc_files.get(rel)
        if loc is None:
            plan["add"].append(rel)
            continue
        loc_h = sha256(loc)
        if loc_h == src_h:
            plan["unchanged"] += 1
            continue
        base_h = old_hashes.get(rel)
        known = loc_h in history.get(rel, ())     # файл = одна з колишніх версій AI LAB
        if base_h is not None and base_h == loc_h:
            plan["update"].append(rel)            # людина не міняла — оновлюємо
        elif known and base_h != src_h:
            plan["update"].append(rel)            # стара версія AI LAB без правок людини
        elif old is None:
            plan["conflict"].append(rel)          # без маніфесту й history правки людини не відрізнити
        elif base_h == src_h:
            plan["keep_local"].append(rel)        # змінила лише людина
        else:
            plan["conflict"].append(rel)          # змінено і там, і там
    if old is not None:
        for rel, loc in sorted(loc_files.items()):
            if rel in src_files or rel not in old_hashes:
                continue                          # файл людини або досі в шаблоні
            if sha256(loc) == old_hashes[rel]:
                plan["delete"].append(rel)
            else:
                plan["keep_deleted"].append(rel)
    return plan


def apply_plan(plan: dict, local_root: Path, source_root: Path, force: bool) -> None:
    targets = plan["add"] + plan["update"] + (plan["conflict"] if force else [])
    for rel in targets:
        dst = local_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_root / rel, dst)
    for rel in plan["delete"]:
        (local_root / rel).unlink()
    # Маніфест нової версії: хеші файлів шаблону — база для наступного оновлення.
    new = load_manifest(source_root) or build_manifest(source_root, "unknown")
    new.pop("history", None)  # history потрібна лише під час оновлення, у копії людини її не зберігаємо
    if not force:
        # Неперезаписані конфлікти лишаються без бази: наступне оновлення знову покаже їх як конфлікт,
        # а не перезапише мовчки правки людини.
        for rel in plan["conflict"]:
            new["files"].pop(rel, None)
    (local_root / MANIFEST).write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def print_plan(plan: dict, applied: bool, force: bool) -> None:
    def block(title, items, limit=40):
        if not items:
            return
        print(f"\n{title} ({len(items)}):")
        for rel in items[:limit]:
            print(f"  {rel}")
        if len(items) > limit:
            print(f"  … ще {len(items) - limit}")

    print(f"Версія копії: {plan['old_version'] or 'невідома (стара копія без маніфесту)'}")
    print(f"Нова версія:  {plan['new_version'] or 'невідома'}")
    block("Нові файли", plan["add"])
    block("Оновлені файли", plan["update"])
    block("Видалені з AI LAB (ти їх не змінювала/не змінював)", plan["delete"])
    block("Змінено тобою — залишено як є", plan["keep_local"])
    block("Видалено з AI LAB, але ти їх змінювала/змінював — залишено", plan["keep_deleted"])
    title = ("Відмінні системні файли (стара копія: схоже, змінені тобою або невідомої версії)"
             if not plan["has_manifest"] else "КОНФЛІКТИ: змінено і в AI LAB, і тобою")
    block(title, plan["conflict"])
    print(f"\nБез змін: {plan['unchanged']} файлів. Особисті дані, проєкти й особисті правила не перевірялись і не змінюються.")
    if applied:
        print("\nОновлення застосовано. Перевір зміни (git status / git diff) перед комітом.")
    else:
        print("\nЦе лише план. Щоб застосувати: додай --apply" + (" (і --force для конфліктів)" if plan["conflict"] else "") + ".")
    if plan["conflict"] and not force:
        print("Конфлікти не перезаписано. Перед --force збережи свої правки з цих файлів (наприклад, у PERSONAL-PROFILES/).")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Оновити власну копію AI LAB з шаблону")
    ap.add_argument("--source", default=DEFAULT_TEMPLATE_URL,
                    help="шлях до папки або git-URL шаблону AI LAB (за замовчуванням — офіційний шаблон)")
    ap.add_argument("--ref", default="main", help="гілка шаблону (за замовчуванням main)")
    ap.add_argument("--target", default=".", help="папка власної копії (за замовчуванням поточна)")
    ap.add_argument("--apply", action="store_true", help="застосувати план")
    ap.add_argument("--force", action="store_true", help="перезаписати також конфліктні файли")
    args = ap.parse_args(argv)

    local_root = Path(args.target).expanduser().resolve()
    try:
        if not (local_root / "CLAUDE.md").exists() or not (local_root / ".claude").is_dir():
            raise UpdateError(f"{local_root} не схожа на копію AI LAB (немає CLAUDE.md або .claude/)")
        with tempfile.TemporaryDirectory(prefix="ai-lab-update-") as tmp:
            source_root = fetch_source(args.source, args.ref, Path(tmp))
            if source_root == local_root:
                raise UpdateError("Джерело й ціль — та сама папка")
            if not (source_root / "CLAUDE.md").exists():
                raise UpdateError("У джерелі немає CLAUDE.md — це не шаблон AI LAB")
            plan = plan_update(local_root, source_root)
            if args.apply:
                apply_plan(plan, local_root, source_root, args.force)
            print_plan(plan, args.apply, args.force)
    except UpdateError as exc:
        print(f"Помилка: {exc}", file=sys.stderr)
        return 2
    return 1 if plan["conflict"] and not args.force else 0


if __name__ == "__main__":
    sys.exit(main())
