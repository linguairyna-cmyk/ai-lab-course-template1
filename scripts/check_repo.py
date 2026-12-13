#!/usr/bin/env python3
"""AI LAB repository health checks.

Run locally or in GitHub Actions:  python3 scripts/check_repo.py

Checks (read-only, no network):
  1. links     — file paths mentioned in Markdown/Skills/scripts exist
  2. skills    — every SKILL.md has frontmatter with matching name and a description
  3. json      — every JSON file parses
  4. registry  — 09-SYSTEM-MENU/SKILLS-REGISTRY.json matches .claude/skills/ and the menu
  5. counts    — the Instagram Skill count stated in CLAUDE.md matches the ig-* folders
  6. privacy   — no private profile data, media, secrets, personal Drive/Docs links or emails
  7. owner-data — none of the course owner's personal data from the private stop-list
                  (.owner-denylist.txt, or --owner-denylist PATH). The stop-list lives only in the
                  owner's private working repository and is export-ignored, so the participant
                  template has no stop-list and this check is skipped there.

Exit code 0 = all checks passed, 1 = at least one problem.
"""
from __future__ import annotations

import argparse
import json
import re
import zipfile
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "09-SYSTEM-MENU" / "SKILLS-REGISTRY.json"
SKILLS_DIR = ROOT / ".claude" / "skills"

TEXT_SUFFIXES = {".md", ".py", ".sh", ".json", ".txt", ".yml", ".yaml", ".tsx", ".example",
                 ".html", ".css", ".js", ".mjs"}
MEDIA_SUFFIXES = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".mp3", ".wav", ".m4a", ".aac",
                  ".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp"}

# File references that are intentionally absent. Keep this list short and explained.
LINK_ALLOWLIST = {
    # Stale local file that the onboarding rules tell Claude to ignore; must never exist in the template.
    "02-INSTAGRAM-AGENT/voice.md",
    # Owner-only tool, export-ignored: present in the private working repo, absent in the participant template.
    "scripts/sync_template.sh",
    "scripts/template_lag.py",
    "PERSONAL-PROFILES/OWNER-WORKING-RULES.md",
    # Optional personal file: the person's own subtitle look, created only if they fix one on purpose.
    "PERSONAL-PROFILES/video-subtitle-brand.json",
    # Optional Motion Library: registered by asset_registry.py only where 08-VIDEO-STUDIO/motion-library exists.
    "08-VIDEO-STUDIO/motion-library/tests/smoke_motion_pipeline.sh",
    "08-VIDEO-STUDIO/motion-library/README.md",
    "08-VIDEO-STUDIO/motion-library/registry.json",
}
# Files whose references are kept verbatim from upstream sources (provenance) and are not checked.
LINK_SKIP_PREFIXES = (
    "02-INSTAGRAM-AGENT/upstream/",
    ".claude/skills/social/references/listening",  # upstream install paths, AI LAB note added on top
    # copied verbatim from Clipwing/skills and Leonxlnx/earshot (THIRD-PARTY-NOTICES); their paths name files
    # in the user's video project, not in this repository
    ".claude/skills/real-sfx/",
    ".claude/skills/earshot/",
    ".claude/skills/real-sound/",
)
# Generated at runtime inside ignored folders.
RUNTIME_PATH_PARTS = ("/job/", "/dist/")

PATH_RE = re.compile(
    r"(?<![\w/.$-])((?:\.claude|0\d-[A-Z0-9-]+|PROJECTS|PERSONAL-PROFILES|VIDEO-EDITING-TOOLKIT|00-START-HERE|scripts|"
    r"THIRD-PARTY-NOTICES|tests)/[A-Za-z0-9_./-]+\.(?:md|json|py|sh|txt|yml|tsx|pdf|docx))"
)

PRIVACY_PATTERNS = {
    "personal Google Drive folder link": re.compile(r"drive\.google\.com/(?:drive/(?:u/\d+/)?folders|file/d)/[A-Za-z0-9_-]{10,}"),
    "personal Google Docs link": re.compile(r"docs\.google\.com/(?:document|spreadsheets|presentation)/d/[A-Za-z0-9_-]{10,}"),
    "email address": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "API key / token": re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"),
}
# Deliberately public Drive files, one exact link per file. Only for archives the course owner chose to share
# with every participant (licence recorded in VIDEO-EDITING-TOOLKIT/ASSET-LICENSES.md); any other Drive link fails.
PUBLIC_DRIVE_ALLOW = {
    ("VIDEO-EDITING-TOOLKIT/v2/sfx-catalog.json", "drive.google.com/file/d/1EKlCqzlD4rO1lePSOEC8NsaFHcYehVod"),
    # CC0 Kenney packs, shared by the course owner for participants (2026-12-13)
    ("VIDEO-EDITING-TOOLKIT/v2/sfx-catalog-cc0.json", "drive.google.com/file/d/1Ng_fJpO8-UFZ83pKAmTcfP73Sin9wkjw"),
}
EMAIL_ALLOW = re.compile(r"(?:noreply@|no-reply@|@example\.(?:com|org)|@users\.noreply\.github\.com|git@github\.com)", re.I)


def repo_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT, check=True, capture_output=True, text=True,
        ).stdout
        files = [ROOT / line for line in out.splitlines() if line]
    except (OSError, subprocess.CalledProcessError):
        files = [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]
    return [f for f in files if f.is_file()]


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def check_links(files: list[Path]) -> list[str]:
    problems = []
    for f in files:
        r = rel(f)
        if f.suffix not in {".md", ".py", ".sh"} or r.startswith(LINK_SKIP_PREFIXES) or r == "scripts/check_repo.py":
            continue
        for ref in sorted(set(PATH_RE.findall(read(f)))):
            ref = ref.rstrip(".")
            if ref in LINK_ALLOWLIST or any(part in ref for part in RUNTIME_PATH_PARTS):
                continue
            # A reference may be repo-relative or relative to one of the file's parent folders
            # (e.g. "scripts/x.py" inside VIDEO-EDITING-TOOLKIT/).
            if not any((base / ref).exists() for base in [ROOT, *f.parents] if ROOT in [base, *base.parents]):
                problems.append(f"{r}: missing file reference → {ref}")
    return problems


def parse_frontmatter(text: str) -> dict[str, str] | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    if end == -1:
        return None
    data: dict[str, str] = {}
    current = None
    for line in text[4:end].splitlines():
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m:
            current = m.group(1)
            data[current] = m.group(2).strip()
        elif current and line.startswith((" ", "\t")):
            data[current] = (data[current] + " " + line.strip()).strip()
    return data


def check_skills() -> list[str]:
    problems = []
    for d in sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir()):
        skill = d / "SKILL.md"
        if not skill.is_file():
            problems.append(f".claude/skills/{d.name}: SKILL.md missing")
            continue
        fm = parse_frontmatter(read(skill))
        if fm is None:
            problems.append(f".claude/skills/{d.name}/SKILL.md: frontmatter (--- ... ---) missing or unclosed")
            continue
        if fm.get("name", "").strip("'\"") != d.name:
            problems.append(f".claude/skills/{d.name}/SKILL.md: name '{fm.get('name')}' does not match folder")
        desc = fm.get("description", "").strip("'\">-| ")
        if len(desc) < 20:
            problems.append(f".claude/skills/{d.name}/SKILL.md: description missing or too short")
    return problems


def check_json(files: list[Path]) -> list[str]:
    problems = []
    for f in files:
        if f.suffix == ".json":
            try:
                json.loads(read(f))
            except json.JSONDecodeError as exc:
                problems.append(f"{rel(f)}: invalid JSON ({exc})")
    return problems


def check_registry() -> list[str]:
    problems = []
    try:
        reg = json.loads(read(REGISTRY))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{rel(REGISTRY)}: cannot read registry ({exc})"]
    groups = set(reg.get("groups", {}))
    entries = reg.get("skills", [])
    names = [e.get("name") for e in entries]
    dirs = {p.name for p in SKILLS_DIR.iterdir() if p.is_dir()}
    for dup in sorted({n for n in names if names.count(n) > 1}):
        problems.append(f"registry: duplicate entry '{dup}'")
    for missing in sorted(dirs - set(names)):
        problems.append(f"registry: skill folder '.claude/skills/{missing}' is not in SKILLS-REGISTRY.json")
    for extra in sorted(set(names) - dirs):
        problems.append(f"registry: entry '{extra}' has no folder in .claude/skills/")
    menu = read(SKILLS_DIR / "menu" / "SKILL.md")
    for e in entries:
        n = e.get("name")
        if e.get("group") not in groups:
            problems.append(f"registry: '{n}' has unknown group '{e.get('group')}'")
        via = e.get("route_via")
        if via and via not in names:
            problems.append(f"registry: '{n}' routes via unknown skill '{via}'")
        listed = re.search(rf"(?<![\w-])/{re.escape(n)}(?![\w-])", menu) is not None
        if e.get("user_facing_command") and not listed:
            problems.append(f"registry: '{n}' is user-facing but /{n} is not listed in menu/SKILL.md")
        if e.get("group") in {"experimental", "marketing", "instagram-internal"} and listed:
            problems.append(f"registry: internal/experimental skill /{n} must not be listed in menu/SKILL.md")
    return problems


def check_counts() -> list[str]:
    ig_count = sum(1 for p in SKILLS_DIR.iterdir() if p.is_dir() and p.name.startswith("ig-"))
    m = re.search(r"(\d+)\s+активних project-local Instagram Skills", read(ROOT / "CLAUDE.md"))
    if not m:
        return ["CLAUDE.md: Instagram Skill count sentence not found ('N активних project-local Instagram Skills')"]
    if int(m.group(1)) != ig_count:
        return [f"CLAUDE.md: says {m.group(1)} Instagram Skills, but .claude/skills has {ig_count} ig-* folders"]
    return []


def check_conflict_markers(files: list[Path]) -> list[str]:
    """Forgotten git merge-conflict markers (<<<<<<< / >>>>>>>) in text files."""
    problems = []
    pat = re.compile(r"^(<{7} |>{7} )", re.M)
    for path in files:
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        for m in pat.finditer(read(path)):
            line = read(path).count("\n", 0, m.start()) + 1
            problems.append(f"{rel(path)}:{line}: merge-conflict marker")
    return problems


def check_privacy(files: list[Path]) -> list[str]:
    problems = []
    for f in files:
        r = rel(f)
        if r.startswith(".user-profile/"):
            problems.append(f"{r}: private profile data must never be committed")
            continue
        if f.name == ".env" or (f.name.startswith(".env.") and f.name != ".env.example"):
            problems.append(f"{r}: environment file with secrets must not be committed")
            continue
        if f.suffix.lower() in MEDIA_SUFFIXES:
            problems.append(f"{r}: media file in repository (private photos/videos must not be committed)")
            continue
        if f.suffix not in TEXT_SUFFIXES or r == "scripts/check_repo.py":
            continue
        for line_no, line in enumerate(read(f).splitlines(), 1):
            for label, pattern in PRIVACY_PATTERNS.items():
                for match in pattern.finditer(line):
                    if label == "email address" and EMAIL_ALLOW.search(match.group(0)):
                        continue
                    if (r, match.group(0)) in PUBLIC_DRIVE_ALLOW:
                        continue
                    problems.append(f"{r}:{line_no}: {label} → {match.group(0)[:60]}")
    return problems


OWNER_DENYLIST = ".owner-denylist.txt"


def load_denylist(path: Path) -> list[re.Pattern]:
    patterns = []
    for line_no, line in enumerate(read(path).splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            patterns.append(re.compile(line, re.I))
        except re.error as exc:
            raise SystemExit(f"{path}:{line_no}: invalid pattern ({exc})")
    return patterns


def docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            parts = [n for n in z.namelist() if n.startswith(("word/", "docProps/")) and n.endswith(".xml")]
            return "\n".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in parts)
    except (zipfile.BadZipFile, OSError):
        return ""


def export_ignored(files: list[Path]) -> list[Path]:
    """Files marked export-ignore in .gitattributes (left out of `git archive`, so out of the template)."""
    if not files:
        return []
    try:
        out = subprocess.run(["git", "check-attr", "export-ignore", "--stdin"], cwd=ROOT, check=True,
                             input="\n".join(rel(f) for f in files) + "\n", capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    return [ROOT / line.rsplit(": export-ignore: ", 1)[0] for line in out.splitlines() if line.endswith(": export-ignore: set")]


def check_owner_data(files: list[Path], denylist: Path | None) -> list[str]:
    if denylist is None or not denylist.exists():
        return []
    patterns = load_denylist(denylist)
    problems = []
    skip = {denylist.resolve(), (ROOT / "scripts" / "check_repo.py").resolve()}
    skip |= {f.resolve() for f in export_ignored(files)}  # owner-only files never reach the template
    for f in files:
        if f.resolve() in skip:
            continue
        if f.suffix.lower() == ".docx":
            lines = docx_text(f).splitlines()
        elif f.suffix in TEXT_SUFFIXES or f.suffix == ".tsx":
            lines = read(f).splitlines()
        else:
            continue
        for line_no, line in enumerate(lines, 1):
            for pat in patterns:
                m = pat.search(line)
                if m:
                    problems.append(f"{rel(f)}:{line_no}: owner data matches /{pat.pattern}/ → {m.group(0)[:40]}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AI LAB repository health checks")
    ap.add_argument("--owner-denylist", help=f"stop-list of the owner's personal data (default: {OWNER_DENYLIST} if present)")
    args = ap.parse_args(argv)
    denylist = Path(args.owner_denylist).resolve() if args.owner_denylist else ROOT / OWNER_DENYLIST
    if args.owner_denylist and not denylist.exists():
        print(f"Stop-list not found: {denylist}")
        return 1
    files = repo_files()
    checks = {
        "links": check_links(files),
        "skills": check_skills(),
        "json": check_json(files),
        "registry": check_registry(),
        "counts": check_counts(),
        "privacy": check_privacy(files),
        "conflicts": check_conflict_markers(files),
        "owner-data": check_owner_data(files, denylist),
    }
    failed = 0
    for name, problems in checks.items():
        status = "PASS" if not problems else f"FAIL ({len(problems)})"
        if name == "owner-data" and not denylist.exists():
            status = "SKIP (no owner stop-list — expected in the participant template)"
        print(f"[{status}] {name}")
        for p in problems:
            print(f"    - {p}")
        failed += bool(problems)
    print("\nAll checks passed." if not failed else f"\n{failed} check(s) failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
