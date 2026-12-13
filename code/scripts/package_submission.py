"""Build the three upload files per SUBMISSION.md, from the repository root:

    python code/scripts/package_submission.py [--sessions DIR] [--skip-code]

1. Scrub: replaces every key-shaped string, and the account email, in log.txt, docs/, code/ (code/.env is never
   read into any archive and is left alone) and in the staged session copies; prints hit counts before and after.
   The account email is read from the harness sentence in the session files (never written in this code), plus any
   --redact value. The originals in ~/.claude are only read, never changed.
2. agent-trace/claude-code/: copies of every Claude Code session JSONL of this checkout plus its subagent and
   tool-result folders (scrubbed); agent-trace.zip; chat_transcript.zip = log.txt + agent-trace.zip at its root.
3. submission-stage/ -> code.zip: code/ without .venv, __pycache__, .cache, .env, runs, the dataset; traces of
   scored requests only; plus docs/ (the decision log the README links to). Each archive is listed, tested and extracted to check the expected files.
Re-run after the last session closes so the trace holds its final turns.
"""
import argparse
import csv
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REDACTED = "[REDACTED: API key removed before submission]"
PERSONAL_REDACTED = "[REDACTED: account email]"
ACCOUNT_EMAIL_RE = re.compile(r"user's email address is ([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
KEY_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}|sk-(?:proj-)?[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}"
                    r"|gh[pousr]_[A-Za-z0-9]{30,}|xox[abp]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35}")
CODE_EXCLUDE = {".venv", "__pycache__", ".cache", ".pytest_cache", ".ruff_cache", "runs", "traces_adversarial"}


def live_key() -> str | None:
    env = ROOT / "code" / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("ANTHROPIC_API_KEY=") and len(line.split("=", 1)[1].strip()) > 10:
                return line.split("=", 1)[1].strip()
    return None


def files(paths):
    for p in paths:
        if p.is_file():
            yield p
        elif p.is_dir():
            yield from (f for f in p.rglob("*") if f.is_file() and not CODE_EXCLUDE & set(f.parts)
                        and f.name != ".env" and f.suffix != ".pyc")      # every file, whatever its extension


def account_emails(sessions: Path) -> set[str]:
    """The account email Claude Code puts into each session's context, so it is redacted without being hard-coded."""
    return {m for p in sessions.rglob("*.jsonl")
            for m in ACCOUNT_EMAIL_RE.findall(p.read_text(encoding="utf-8", errors="replace"))}


def scrub(paths, key: str | None, write: bool, personal: frozenset[str] = frozenset()) -> dict[str, int]:
    hits = {}
    for f in files(paths):
        t = f.read_text(encoding="utf-8", errors="surrogateescape")
        n = ((t.count(key) if key else 0) + len(KEY_RE.findall(t.replace(key, REDACTED) if key else t))
             + sum(t.count(e) for e in personal))
        if n:
            hits[str(f.relative_to(ROOT) if f.is_relative_to(ROOT) else f)] = n
            if write:
                t = KEY_RE.sub(REDACTED, t.replace(key, REDACTED) if key else t)
                for e in personal:
                    t = t.replace(e, PERSONAL_REDACTED)
                f.write_text(t, encoding="utf-8", errors="surrogateescape", newline="")
    return hits


def zip_dir(src: Path, dest: Path, keep_root: bool = False) -> None:
    dest.unlink(missing_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(src.parent if keep_root else src).as_posix())


def check_zip(path: Path, must: list[str]) -> None:
    with zipfile.ZipFile(path) as z:
        bad = z.testzip()
        names = z.namelist()
        with tempfile.TemporaryDirectory() as d:
            z.extractall(d)
            missing = [m for m in must if not (Path(d) / m).exists()]
    print(f"{path.name}: {len(names)} files, {path.stat().st_size:,} bytes, crc {'OK' if bad is None else 'BAD ' + bad}, "
          f"required {must} {'present' if not missing else 'MISSING ' + str(missing)}")
    if bad is not None or missing:
        raise SystemExit(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=Path,
                    default=Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(ROOT)),
                    help="Claude Code project history folder (default: derived from this checkout's path)")
    ap.add_argument("--skip-code", action="store_true", help="only the transcript archives")
    ap.add_argument("--redact", nargs="*", default=[], help="extra personal strings to redact")
    a = ap.parse_args()
    key = live_key()
    personal = frozenset(account_emails(a.sessions) | set(a.redact))

    # 1-2. traces
    stage = ROOT / "agent-trace" / "claude-code"
    shutil.rmtree(ROOT / "agent-trace", ignore_errors=True)
    stage.mkdir(parents=True)
    for p in sorted(a.sessions.glob("*.jsonl")):
        shutil.copy2(p, stage / p.name)
        if (a.sessions / p.stem).is_dir():
            shutil.copytree(a.sessions / p.stem, stage / p.stem)
    targets = [ROOT / "log.txt", ROOT / "docs", ROOT / "code", stage]
    before = scrub(targets, key, write=True, personal=personal)
    after = scrub(targets, key, write=False, personal=personal)
    print(f"key and account-email hits before: {sum(before.values())} {before}")
    print(f"key and account-email hits after: {sum(after.values())} ({len(personal)} account email(s) redacted)")
    if after:
        raise SystemExit(1)
    zip_dir(ROOT / "agent-trace", ROOT / "agent-trace.zip", keep_root=True)
    check_zip(ROOT / "agent-trace.zip", [f"agent-trace/claude-code/{p.name}" for p in sorted(a.sessions.glob("*.jsonl"))])
    ct = ROOT / "chat_transcript.zip"
    ct.unlink(missing_ok=True)
    with zipfile.ZipFile(ct, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(ROOT / "log.txt", "log.txt")
        z.write(ROOT / "agent-trace.zip", "agent-trace.zip")
    check_zip(ct, ["log.txt", "agent-trace.zip"])
    if a.skip_code:
        return 0

    # 3. code.zip
    with open(ROOT / "dataset" / "marketing_requests.csv", encoding="utf-8", newline="") as f:
        scored = {r["case_id"] for r in csv.DictReader(f)}
    cs = ROOT / "submission-stage"
    shutil.rmtree(cs, ignore_errors=True)
    for f in (ROOT / "code").rglob("*"):
        rel = f.relative_to(ROOT / "code")
        if not f.is_file() or CODE_EXCLUDE & set(rel.parts) or f.name == ".env" or f.suffix == ".pyc":
            continue
        if rel.parts[0] == "traces" and f.stem not in scored:
            continue                                     # sample/dev traces: only scored requests ship
        (cs / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, cs / rel)
    shutil.copytree(ROOT / "docs", cs / "docs")
    if scrub([cs], key, write=False, personal=personal):
        raise SystemExit("key-shaped string or account email in submission-stage")
    zip_dir(cs, ROOT / "code.zip")
    check_zip(ROOT / "code.zip", ["README.md", "main.py", "requirements.txt", ".env.example",
                                  "evaluation/evaluation.md", "evaluation/usage_report.md", "docs/decisions.md"])
    with zipfile.ZipFile(ROOT / "code.zip") as z:
        n = sum(1 for x in z.namelist() if x.startswith("traces/"))
    print(f"code.zip traces: {n} (scored requests: {len(scored)})")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
