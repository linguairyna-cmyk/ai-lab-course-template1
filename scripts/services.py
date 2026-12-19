#!/usr/bin/env python3
"""Послуги (продукти) AI LAB: окремий проєкт Claude Code на кожну послугу з одним спільним профілем.

    python3 scripts/services.py add club "Розмовний клуб"            # папка послуги + текст для проєкту
    python3 scripts/services.py add club "Розмовний клуб" --client me # у режимі кількох клієнтів
    python3 scripts/services.py instructions club [--client me]      # текст для Project instructions
    python3 scripts/services.py list [--client me]                   # які послуги є

Послуга — це папка PROJECTS/<послуга>/ (у режимі кількох клієнтів — PROJECTS/<клієнт>/<послуга>/) з файлом
SERVICE.md: факти саме цієї послуги (що це, для кого, офер, ціна). Голос бренду, дизайн-система, журнал правок
і пам'ять — спільні для всіх послуг (профіль людини або клієнта). Справи в журналі сесій позначаються послугою,
тож у проєкті послуги «що далі» показує лише її справи.

Створює лише папку й SERVICE.md (нічого не перезаписує). Нічого не комітить, не пушить і не надсилає:
щоб проєкти побачили нову послугу, папка має потрапити в основну гілку (main).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clients as cl  # noqa: E402

SERVICE_FILE = "SERVICE.md"
TITLE_PREFIX = "# Послуга: "

SERVICE_TEMPLATE = """# Послуга: {name}

Факти саме цієї послуги. AI LAB бере їх у проєкті послуги разом зі спільним профілем
(голос бренду, дизайн-система, журнал правок). Заповнюй лише перевіреними фактами; чого немає — порожньо.

- Латинська назва: `{sid}`
- Що це:
- Для кого (аудиторія саме цієї послуги):
- Результат для учня / клієнта:
- Формат і тривалість:
- Ціна й умови:
- Офер і бонуси:
- Найближчий запуск чи набір:
- Посилання (сторінка, запис):

## Правила лише для цієї послуги

Правки, що стосуються тільки цієї послуги (терміни, назви, що не обіцяти), — сюди, а не в голос бренду.
"""

STEPS = (
    "Перед першою відповіддю відкрий CLAUDE.md репозиторію AI LAB і дій за ним; якщо файлів репозиторію немає — "
    "запусти завдання в цьому репозиторії й передай йому моє повідомлення разом із цим текстом; відповідь завдання "
    "покажи мені повністю.\n"
    "Автоматичні кроки (hooks) у проєкті не запускаються, тому виконуєш їх сам, у корені AI LAB:\n"
    "Якщо файлу scripts/services.py немає, скажи мені, що копію треба оновити, і запропонуй «онови AI LAB».\n"
    "1. На початку розмови: python3 scripts/project_mode.py start{flags}\n"
    "2. Перед КОЖНОЮ відповіддю передай моє повідомлення дослівно:\n"
    "python3 scripts/project_mode.py route{flags} <<'AI_LAB_MSG'\n"
    "<моє повідомлення>\n"
    "AI_LAB_MSG\n"
    "і виконай блоки [AI LAB — …], які він надрукує: відкрий названі SKILL.md і дій за ними.\n"
    "3. Після кожної відповіді, у якій змінилися файли: python3 scripts/project_mode.py finish{flags}\n"
    "«Що далі» тут — лише справи цієї послуги: python3 scripts/status.py{flags}. Кожну нову справу в журналі сесій "
    "позначай послугою {sid}.\n"
    "Першим рядком першої відповіді — «{header}». На окреме привітання не відповідай власним коротким "
    "привітанням: покажи те, що скаже route."
)


class ServicesError(Exception):
    pass


def owner(root: Path, client: str | None) -> tuple[str | None, str | None]:
    """Client id and name in multi-client mode, (None, None) otherwise; raises on a missing or unknown client."""
    try:
        clients = cl.load(root)
    except cl.ClientsError as exc:
        raise ServicesError(str(exc))
    if not clients:
        if client:
            raise ServicesError(f"Названо клієнта «{client}», але режим кількох клієнтів не ввімкнено. "
                                "Для власних послуг клієнта не вказуй.")
        return None, None
    if not client:
        listed = ", ".join(f"{c} ({n})" for c, n in clients.items())
        raise ServicesError(f"Увімкнено режим кількох клієнтів: вкажи, чия це послуга (--client). Клієнти: {listed}. "
                            "Для власних послуг додай себе як клієнта, наприклад «me».")
    try:
        cid = cl.check_id(client)
    except cl.ClientsError as exc:
        raise ServicesError(str(exc))
    if cid not in clients:
        raise ServicesError(f"Клієнта «{cid}» немає в {cl.CLIENTS_FILE}.")
    return cid, clients[cid]


def check_sid(sid: str) -> str:
    try:
        return cl.check_id(sid)
    except cl.ClientsError:
        raise ServicesError(f"Назва «{sid.strip()}» не підходить: лише малі латинські літери, цифри й дефіс, "
                            "до 40 знаків, наприклад «club» або «course-b1».")


def folder(root: Path, sid: str, cid: str | None) -> Path:
    return root / "PROJECTS" / (cid or "") / sid if cid else root / "PROJECTS" / sid


def service_name(path: Path) -> str | None:
    try:
        first = (path / SERVICE_FILE).read_text(encoding="utf-8").splitlines()[0]
    except (OSError, IndexError):
        return None
    return first[len(TITLE_PREFIX):].strip() if first.startswith(TITLE_PREFIX) else None


def services(root: Path, cid: str | None) -> dict[str, str]:
    base = root / "PROJECTS" / cid if cid else root / "PROJECTS"
    found = {}
    for path in sorted(base.glob(f"*/{SERVICE_FILE}")) if base.is_dir() else []:
        name = service_name(path.parent)
        if name:
            found[path.parent.name] = name
    return found


def instructions(sid: str, name: str, cid: str | None = None, cname: str | None = None) -> str:
    if cid:
        head = (f"AI LAB, клієнт: {cid} ({cname}), послуга: {sid} ({name}).\n"
                f"Це проєкт AI LAB для послуги «{name}» клієнта {cname}. Спілкуйся українською. Профіль клієнта "
                f"(голос бренду, дизайн-система, журнал правок) — спільний для всіх його послуг; факти цієї послуги — "
                f"лише з PROJECTS/{cid}/{sid}/SERVICE.md, матеріали — лише в PROJECTS/{cid}/{sid}/. "
                "Факти й файли інших послуг і клієнтів не бери.\n")
        flags, header = f" --client {cid} --service {sid}", f"Клієнт: {cname} · Послуга: {name}"
    else:
        head = (f"AI LAB, послуга: {sid} ({name}).\n"
                f"Це мій проєкт AI LAB для послуги «{name}». Спілкуйся українською. Мій профіль (голос бренду, "
                f"дизайн-система, журнал правок) — спільний для всіх послуг; факти цієї послуги — лише з "
                f"PROJECTS/{sid}/SERVICE.md, матеріали — лише в PROJECTS/{sid}/. Факти й файли інших послуг не бери.\n")
        flags, header = f" --service {sid}", f"Послуга: {name}"
    return head + STEPS.format(flags=flags, sid=sid, header=header)


def add(root: Path, sid: str, name: str, client: str | None = None) -> tuple[bool, str]:
    cid, cname = owner(root, client)
    sid = check_sid(sid)
    name = " ".join(name.split()) or sid
    target = folder(root, sid, cid)
    existing = service_name(target)
    if existing and existing != name:
        raise ServicesError(f"Послуга «{sid}» уже є під назвою «{existing}». Обери іншу латинську назву.")
    if (target / SERVICE_FILE).exists() and not existing:
        raise ServicesError(f"У {target.relative_to(root)} уже є {SERVICE_FILE} без рядка «{TITLE_PREFIX.strip()} …». "
                            "Перевір його вручну.")
    created = not existing
    if created:
        target.mkdir(parents=True, exist_ok=True)
        (target / SERVICE_FILE).write_text(SERVICE_TEMPLATE.format(name=name, sid=sid), encoding="utf-8")
    return created, instructions(sid, name, cid, cname)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["add", "instructions", "list"])
    parser.add_argument("service", nargs="?", help="латинська назва послуги, наприклад club")
    parser.add_argument("name", nargs="?", help="назва для людини, наприклад «Розмовний клуб»")
    parser.add_argument("--client", help="режим кількох клієнтів: чия це послуга")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.command == "list":
            cid, _ = owner(root, args.client)
            found = services(root, cid)
            if not found:
                print("Послуг ще немає.")
            for sid, name in found.items():
                print(f"{sid} — {name}")
            return 0
        if not args.service:
            raise ServicesError("Вкажи латинську назву послуги, наприклад: services.py add club \"Розмовний клуб\".")
        if args.command == "add":
            created, text = add(root, args.service, args.name or args.service, args.client)
            print(("Послугу додано" if created else "Послуга вже є") + ": "
                  + str(folder(root, check_sid(args.service), owner(root, args.client)[0]).relative_to(root))
                  + f"/{SERVICE_FILE}.")
        else:
            cid, cname = owner(root, args.client)
            sid = check_sid(args.service)
            name = service_name(folder(root, sid, cid))
            if not name:
                raise ServicesError(f"Послуги «{sid}» немає. Спершу: services.py add {sid} \"Назва\".")
            text = instructions(sid, name, cid, cname)
        print("\nТекст для Project instructions:\n")
        print(text)
        return 0
    except ServicesError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
