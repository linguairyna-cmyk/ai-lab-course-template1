#!/usr/bin/env python3
"""Клієнти AI LAB у режимі кількох клієнтів (00-START-HERE/MULTIPLE-CLIENTS_UA.md, варіант 2).

    python3 scripts/clients.py add maria "Марія"    # додати клієнта (і ввімкнути режим) + текст для проєкту
    python3 scripts/clients.py instructions maria   # текст для Project instructions цього клієнта
    python3 scripts/clients.py list                 # хто є в списку

Змінює лише файл ai-lab-clients.json у корені. Нічого не комітить, не пушить і не надсилає:
щоб проєкти побачили нового клієнта, файл має потрапити в основну гілку (main).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

CLIENTS_FILE = "ai-lab-clients.json"
CLIENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")

INSTRUCTIONS = (
    "AI LAB, клієнт: {cid} ({name}).\n"
    "Це проєкт AI LAB для клієнта {name}. Спілкуйся українською. Працюй лише з профілем і файлами цього клієнта "
    "(PROJECTS/{cid}/, PERSONAL-PROFILES/{cid}/).\n"
    "Перед першою відповіддю відкрий CLAUDE.md репозиторію AI LAB і дій за ним; якщо файлів репозиторію немає — "
    "запусти завдання в цьому репозиторії й передай йому моє повідомлення разом із цим текстом; відповідь завдання "
    "покажи мені повністю.\n"
    "Автоматичні кроки (hooks) у проєкті не запускаються, тому виконуєш їх сам, у корені AI LAB:\n"
    "Якщо файлу scripts/project_mode.py немає, скажи мені, що копію треба оновити, і запропонуй «онови AI LAB».\n"
    "1. На початку розмови: python3 scripts/project_mode.py start --client {cid}\n"
    "2. Перед КОЖНОЮ відповіддю передай моє повідомлення дослівно:\n"
    "python3 scripts/project_mode.py route <<'AI_LAB_MSG'\n"
    "<моє повідомлення>\n"
    "AI_LAB_MSG\n"
    "і виконай блоки [AI LAB — …], які він надрукує: відкрий названі SKILL.md і дій за ними.\n"
    "3. Після кожної відповіді, у якій змінилися файли: python3 scripts/project_mode.py finish --client {cid}\n"
    "Першим рядком першої відповіді — «Клієнт: {name}». На окреме привітання не відповідай власним коротким "
    "привітанням: покажи те, що скаже route."
)


class ClientsError(Exception):
    pass


def load(root: Path) -> dict[str, str]:
    path = root / CLIENTS_FILE
    if not path.is_file():
        return {}
    try:
        clients = json.loads(path.read_text(encoding="utf-8"))["clients"]
        if not isinstance(clients, dict):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise ClientsError(f"Файл {CLIENTS_FILE} пошкоджений. Потрібен вигляд {{\"clients\": {{\"maria\": \"Марія\"}}}}.")
    return {str(k): str(v or k) for k, v in clients.items()}


def save(root: Path, clients: dict[str, str]) -> None:
    (root / CLIENTS_FILE).write_text(json.dumps({"clients": clients}, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")


def check_id(cid: str) -> str:
    cid = cid.strip().lower()
    if not CLIENT_ID_RE.match(cid):
        raise ClientsError(f"Ім'я «{cid}» не підходить: лише малі латинські літери, цифри й дефіс, "
                           "до 40 знаків, наприклад «maria» або «olena-k».")
    return cid


def instructions(cid: str, name: str) -> str:
    return INSTRUCTIONS.format(cid=cid, name=name)


def add(root: Path, cid: str, name: str) -> tuple[bool, str]:
    cid = check_id(cid)
    name = " ".join(name.split()) or cid
    clients = load(root)
    if cid in clients and clients[cid] != name:
        raise ClientsError(f"Клієнт «{cid}» уже є під іменем «{clients[cid]}». Обери інше латинське ім'я.")
    added = cid not in clients
    clients[cid] = name
    save(root, clients)
    return added, instructions(cid, name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["add", "instructions", "list"])
    parser.add_argument("client", nargs="?", help="латинське ім'я клієнта, наприклад maria")
    parser.add_argument("name", nargs="?", help="ім'я для людини, наприклад «Марія»")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.command == "list":
            clients = load(root)
            if not clients:
                print("Режим кількох клієнтів не ввімкнено: клієнтів немає.")
            for cid, name in clients.items():
                print(f"{cid} — {name}")
            return 0
        if not args.client:
            raise ClientsError("Вкажи латинське ім'я клієнта, наприклад: clients.py add maria \"Марія\".")
        if args.command == "add":
            added, text = add(root, args.client, args.name or args.client)
            print(("Клієнта додано" if added else "Клієнт уже є в списку") + f" ({CLIENTS_FILE}).")
        else:
            cid = check_id(args.client)
            clients = load(root)
            if cid not in clients:
                raise ClientsError(f"Клієнта «{cid}» немає в {CLIENTS_FILE}. Спершу: clients.py add {cid} \"Ім'я\".")
            text = instructions(cid, clients[cid])
        print("\nТекст для Project instructions:\n")
        print(text)
        return 0
    except ClientsError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
