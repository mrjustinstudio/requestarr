"""Problem reports as files in the data folder, kept current, plus an inbox
there for moving reports on without the app.

- reports/problem-reports.jsonl: every report, one JSON object a line,
  newest first. Rewritten on every change.
- reports/problem-reports.md: the same, short, for reading.
- reports/updates/: put a .json file here to change a report, for example
  {"id": 12, "status": "in_progress", "note": "Looking for an English copy"}
  (or a list of them). status is in_progress, fixed, cant_fix (needs a note
  saying why) or open. Each change works like the Problems page: the
  person who reported it is told. The file then moves to updates/done/,
  with a .result.json beside it saying what happened.

People are named by the name the app shows, never by email address, and
no keys or passwords go in these files.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import (
    PROBLEM_OPEN,
    PROBLEM_RESOLVED,
    PROBLEM_WONTFIX,
    PROBLEM_WORKING,
    Problem,
    utcnow,
)

log = logging.getLogger(__name__)

JSONL = "problem-reports.jsonl"
MARKDOWN = "problem-reports.md"

# The words these files use for each status.
FILE_WORD = {
    PROBLEM_OPEN: "open",
    PROBLEM_WORKING: "in_progress",
    PROBLEM_RESOLVED: "fixed",
    PROBLEM_WONTFIX: "cant_fix",
}
# The words the inbox takes, after lower-casing and turning spaces and
# dashes into underscores.
INBOX_WORD = {
    "open": PROBLEM_OPEN,
    "reopen": PROBLEM_OPEN,
    "in_progress": PROBLEM_WORKING,
    "working": PROBLEM_WORKING,
    "fixed": PROBLEM_RESOLVED,
    "resolved": PROBLEM_RESOLVED,
    "cant_fix": PROBLEM_WONTFIX,
    "can't_fix": PROBLEM_WONTFIX,
    "cannot_fix": PROBLEM_WONTFIX,
    "wontfix": PROBLEM_WONTFIX,
}

MAX_BYTES = 64 * 1024
MAX_CHANGES = 200
# A file that isn't JSON yet may still be being written; give it this long.
SETTLE_SECONDS = 60
# Done reports listed in the .md.
RECENT_DAYS = 30

_write_lock = threading.RLock()
_inbox_lock = threading.Lock()
# Files that were applied but couldn't be moved or deleted, so they are
# never applied twice.
_stuck: set[tuple[str, int, int]] = set()


def folder() -> Path:
    return settings.data_dir / "reports"


def inbox() -> Path:
    return folder() / "updates"


def _name(names: dict[int, str], user_id: int | None) -> str | None:
    """The name the app shows. Never an email address, even when someone's
    username is one."""
    name = names.get(user_id) if user_id else None
    if name and "@" in name:
        name = name.split("@", 1)[0] or None
    return name


def _iso(when) -> str | None:
    return when.isoformat() if when else None


def record(p: Problem, names: dict[int, str]) -> dict:
    from .problems import STATUS_WORDS, history, type_label, where_words

    ids = {
        "request_id": p.request_id,
        "tmdb": p.tmdb_id,
        "tvdb": p.tvdb_id,
        "provider": p.provider,
        "foreign_id": p.foreign_id,
        "platform": p.platform,
    }
    changes = [
        {
            "at": r.get("at"),
            "status": FILE_WORD.get(r.get("status"), "open"),
            "by": _name(names, r.get("by")) if isinstance(r.get("by"), int) else None,
            "note": r.get("note"),
            "via": r.get("via"),
        }
        for r in history(p)
    ]
    if not changes and p.status in (PROBLEM_RESOLVED, PROBLEM_WONTFIX) and p.resolved_at:
        changes = [
            {
                "at": _iso(p.resolved_at),
                "status": FILE_WORD[p.status],
                "by": _name(names, p.resolved_by_id),
                "note": p.answer,
                "via": "app",
            }
        ]
    return {
        "id": p.id,
        "status": FILE_WORD.get(p.status, p.status),
        "status_label": STATUS_WORDS.get(p.status, p.status),
        "reported_at": _iso(p.created_at),
        "updated_at": changes[-1]["at"] if changes else _iso(p.created_at),
        "reported_by": _name(names, p.user_id),
        "kind": p.kind,
        "title": p.title,
        "author": p.author,
        "year": p.year,
        "platform": p.platform_name,
        "ids": {k: v for k, v in ids.items() if v is not None},
        "issue": p.type,
        "issue_label": type_label(p.type, p.kind),
        "where": where_words(p),
        "note": p.note,
        "admin_note": p.answer,
        "fix": (
            {"kind": p.fix, "started_at": _iso(p.fix_at), "part": p.fix_part, "detail": p.fix_detail}
            if p.fix
            else None
        ),
        "history": changes,
    }


def _line(r: dict) -> str:
    title = (
        r["title"]
        + (f" by {r['author']}" if r.get("author") else "")
        + (f" ({r['year']})" if r["year"] else "")
        + (f" ({r['platform']})" if r["platform"] else "")
    )
    bits = [f"#{r['id']}", r["status_label"], r["kind"], title, r["issue_label"]]
    if r["where"]:
        bits.append(r["where"])
    bits.append(f"by {r['reported_by'] or 'a deleted user'}")
    bits.append(f"reported {(r['reported_at'] or '')[:10]}")
    out = ["- " + " · ".join(bits)]
    if r["note"]:
        out.append(f"  - Their words: {r['note']}")
    if r["admin_note"]:
        out.append(f"  - Admin: {r['admin_note']}")
    if r["fix"] and r["fix"]["detail"] and r["status"] == "in_progress":
        out.append(f"  - Fix: {r['fix']['detail']}")
    return "\n".join(out)


def markdown(records: list[dict], now) -> str:
    counts = {word: 0 for word in FILE_WORD.values()}
    for r in records:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    active = [r for r in records if r["status"] in ("open", "in_progress")]
    since = (now - timedelta(days=RECENT_DAYS)).isoformat()
    done = [r for r in records if r["status"] in ("fixed", "cant_fix") and (r["updated_at"] or "") >= since]
    parts = [
        "# Requestarr problem reports",
        "",
        f"Updated {now.strftime('%Y-%m-%d %H:%M')} UTC. {counts['open']} open, {counts['in_progress']} in progress, "
        f"{counts['fixed']} fixed, {counts['cant_fix']} can't fix. Every report, with its history, is in {JSONL}.",
        "",
        "## Open and in progress",
        "",
        "\n".join(_line(r) for r in active) or "None.",
        "",
        f"## Done in the last {RECENT_DAYS} days",
        "",
        "\n".join(_line(r) for r in done) or "None.",
        "",
        "## How to move a report on",
        "",
        "Put a .json file in updates/ (any name), like:",
        "",
        '    {"id": 12, "status": "in_progress", "note": "Looking for an English copy"}',
        "",
        "status is in_progress, fixed, cant_fix (needs a note saying why) or open. A list of",
        "these in one file works too. Within a minute Requestarr applies it, tells the person who",
        "reported it, and moves the file to updates/done/ with a .result.json saying what happened.",
        "",
    ]
    return "\n".join(parts)


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def refresh(db: Session) -> None:
    """Rewrite both files from the database. Never raises: a full disk or a
    locked file never stops a report."""
    from .problems import names_for

    try:
        rows = list(db.scalars(select(Problem).order_by(Problem.created_at.desc(), Problem.id.desc())))
        names = names_for(db, rows)
        records = [record(p, names) for p in rows]
        with _write_lock:
            folder().mkdir(parents=True, exist_ok=True)
            inbox().mkdir(parents=True, exist_ok=True)
            _write(folder() / JSONL, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
            _write(folder() / MARKDOWN, markdown(records, utcnow()))
    except Exception:
        log.exception("Couldn't write the problem report files")


# --- the inbox --------------------------------------------------------------------


def _changes(data) -> list:
    if isinstance(data, dict) and isinstance(data.get("updates"), list):
        return data["updates"]
    if isinstance(data, list):
        return data
    return [data]


def _apply(db: Session, change) -> dict:
    from .problems import ProblemError, set_status

    if not isinstance(change, dict):
        return {"ok": False, "message": 'Each change is an object like {"id": 12, "status": "fixed"}.'}
    pid = change.get("id")
    if isinstance(pid, str) and pid.strip().lstrip("#").isdigit():
        pid = int(pid.strip().lstrip("#"))
    if not isinstance(pid, int) or isinstance(pid, bool):
        return {"ok": False, "message": "No report id."}
    word = (
        str(change.get("status") or "").strip().lower().replace("’", "'").replace(" ", "_").replace("-", "_")
    )
    status = INBOX_WORD.get(word)
    if status is None:
        return {"id": pid, "ok": False, "message": "status is in_progress, fixed, cant_fix or open."}
    note = change.get("note")
    if note is not None and not isinstance(note, str):
        return {"id": pid, "ok": False, "message": "note is words."}
    p = db.get(Problem, pid)
    if p is None:
        return {"id": pid, "ok": False, "message": "No such report."}
    try:
        set_status(db, p, None, status, note, via="file")
    except ProblemError as e:
        db.rollback()
        return {"id": pid, "ok": False, "message": str(e)}
    return {"id": pid, "ok": True, "status": FILE_WORD[status], "message": "Done."}


def _set_aside(path: Path, result: dict) -> None:
    """Move a handled file to done/ with its result. If it can't be moved,
    delete it; if that fails too, remember it so it's never applied again."""
    done = inbox() / "done"
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    target = done / f"{stamp}-{path.name}"
    try:
        done.mkdir(parents=True, exist_ok=True)
        _write(
            done / f"{stamp}-{path.stem}.result.json", json.dumps(result, indent=2, ensure_ascii=False) + "\n"
        )
        os.replace(path, target)
        return
    except OSError as e:
        log.warning("Report inbox: couldn't move %s to done/: %s", path.name, e)
    try:
        path.unlink()
    except OSError as e:
        log.warning("Report inbox: couldn't delete %s either: %s", path.name, e)
        try:
            st = path.stat()
            _stuck.add((path.name, st.st_size, st.st_mtime_ns))
        except OSError:
            pass


def read_inbox(db: Session) -> int:
    """Apply every file waiting in updates/. Returns how many files were
    handled."""
    if not _inbox_lock.acquire(blocking=False):
        return 0
    try:
        box = inbox()
        if not box.is_dir():
            return 0
        handled = 0
        for entry in sorted(os.scandir(box), key=lambda e: e.name):
            if not entry.is_file(follow_symlinks=False) or not entry.name.lower().endswith(".json"):
                continue
            st = entry.stat(follow_symlinks=False)
            if (entry.name, st.st_size, st.st_mtime_ns) in _stuck:
                continue
            path = Path(entry.path)
            result: dict = {"file": entry.name, "at": utcnow().isoformat()}
            if st.st_size > MAX_BYTES:
                result |= {"ok": False, "message": f"Too big (over {MAX_BYTES // 1024} KB)."}
            else:
                try:
                    data = json.loads(path.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError) as e:
                    if time.time() - st.st_mtime < SETTLE_SECONDS:
                        continue  # maybe still being written
                    result |= {"ok": False, "message": f"Not JSON: {e}"}
                else:
                    changes = _changes(data)
                    if len(changes) > MAX_CHANGES:
                        result |= {"ok": False, "message": f"Over {MAX_CHANGES} changes in one file."}
                    else:
                        outcomes = [_apply(db, c) for c in changes]
                        result |= {"ok": all(o["ok"] for o in outcomes), "changes": outcomes}
            log.info("Report inbox: %s, %s", entry.name, "applied" if result.get("ok") else "not all applied")
            _set_aside(path, result)
            handled += 1
        return handled
    finally:
        _inbox_lock.release()


def read_inbox_now() -> int:
    from ..db import SessionLocal

    with SessionLocal() as db:
        return read_inbox(db)


def refresh_now() -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        refresh(db)
