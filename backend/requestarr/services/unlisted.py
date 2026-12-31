"""Books search can't find: someone asks for one by title and author, and an
admin matches it to a book or declines it.

- It's a book request like any other (limits, alerts, My requests), marked
  with what the person typed, and without a provider and id until it's
  matched. It always waits for an admin, whoever asked: only a person can
  say which book it is.
- Matching picks a search result. The request becomes a normal one for that
  book, for the same person, and goes to Bindarr. If the book turns out to
  be on the server already, it's ready at once.
- Asking for the same title and author twice is caught. If someone else
  already asked, you join their request, as everywhere else.
- A link someone gives is only shown to the admins. Requestarr never opens it.
- reports/not-listed-books.jsonl and .md in the data folder list them all,
  rewritten on every change, like the problem reports (problem_files.py).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    KIND_BOOK,
    OPEN_STATUSES,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_FREED,
    STATUS_PENDING,
    STATUS_REMOVED,
    MediaRequest,
    User,
    utcnow,
)
from . import catalog, events, followers, problem_files, requesting
from .arr import BOOK_FORMATS
from .requesting import RequestProblem
from .words import tr

log = logging.getLogger(__name__)

JSONL = "not-listed-books.jsonl"
MARKDOWN = "not-listed-books.md"
FILE_WORD = {
    STATUS_PENDING: "waiting",
    STATUS_APPROVED: "approved",
    STATUS_DOWNLOADING: "downloading",
    STATUS_AVAILABLE: "ready",
    STATUS_DECLINED: "declined",
    STATUS_FAILED: "failed",
    STATUS_REMOVED: "removed",
    STATUS_FREED: "freed",
}


# --- the same book? ----------------------------------------------------------------


def _words(text: str | None) -> list[str]:
    """Lower case words, without accents or punctuation."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold().replace("&", " and ")
    return re.sub(r"[\W_]+", " ", re.sub(r"['’]", "", t)).split()


def title_key(title: str | None) -> str:
    """ "The Final Empire!" and "final empire" are the same. A subtitle counts:
    two books of one author can share all but that."""
    words = _words(title)
    if len(words) > 1 and words[0] in ("the", "a", "an"):
        words = words[1:]
    return " ".join(words)


def _name_key(name: str) -> frozenset[str]:
    """ "Tolkien, J. R. R." and "JRR Tolkien" are the same."""
    out: list[str] = []
    initials = ""
    for w in _words(name):
        if len(w) == 1:
            initials += w
            continue
        if initials:
            out.append(initials)
            initials = ""
        out.append(w)
    if initials:
        out.append(initials)
    return frozenset(out)


def author_keys(author: str | None) -> set[frozenset[str]]:
    """The name as a whole, and each name when there are several."""
    text = author or ""
    keys = {_name_key(text)}
    parts = re.split(r",|;|&|\band\b", text)
    keys |= {k for k in map(_name_key, parts) if len(k) > 1}
    return keys - {frozenset()}


def _same_book(req: MediaRequest, title: str, author: set[frozenset[str]]) -> bool:
    names = [(req.title, req.author)]
    typed = req.asked_for
    if typed:
        names.append((typed.get("title"), typed.get("author")))
    return any(title_key(t) == title and author_keys(a) & author for t, a in names)


# --- asking --------------------------------------------------------------------------


def _tidy(text: str | None) -> str | None:
    return " ".join((text or "").split()) or None


def create(db: Session, user: User, **asked) -> MediaRequest:
    """A book asked for by what someone knows about it (_create), in the
    books' turn (requesting.one_at_a_time)."""
    title = asked.get("title")
    typed = title_key(_tidy(title) or "") if isinstance(title, str) else None
    with requesting.one_at_a_time(KIND_BOOK, typed and f"typed:{typed}"):
        return _create(db, user, **asked)


def _create(
    db: Session,
    user: User,
    *,
    title: str,
    author: str,
    formats: list[str],
    series: str | None = None,
    ref: str | None = None,
    note: str | None = None,
) -> MediaRequest:
    """Ask for a book by what someone knows about it."""
    requesting.allowed(user, KIND_BOOK)
    requesting.service_ready(db, KIND_BOOK)
    asked = [f for f in BOOK_FORMATS if f in set(formats or [])]
    if not asked:
        raise RequestProblem(tr("Pick ebook, audiobook or both."), 422)
    title, author = _tidy(title) or "", _tidy(author) or ""
    key, names = title_key(title), author_keys(author)
    if not key or not names:
        raise RequestProblem(tr("Type the book's title and who wrote it."), 422)
    theirs: set[str] = set()
    joining: list[MediaRequest] = []
    stmt = select(MediaRequest).where(MediaRequest.kind == KIND_BOOK, MediaRequest.status != STATUS_DECLINED)
    for q in db.scalars(stmt.order_by(MediaRequest.id)):
        if not _same_book(q, key, names):
            continue
        if q.user_id == user.id:
            theirs |= set(q.format_list)
        elif q.status in OPEN_STATUSES and set(asked) & set(q.format_list):
            joining.append(q)
    wanted = [f for f in asked if f not in theirs]
    if not wanted:
        raise RequestProblem(tr("You already asked for that book. It's on your My requests."))
    joining = [q for q in joining if set(wanted) & set(q.format_list)]
    wanted = [f for f in wanted if not any(f in q.format_list for q in joining)]
    if not wanted:
        return requesting.join(
            db, user, joining, tr("{title} is already requested. It's on your My requests.", title=title)
        )
    typed = {
        "title": title,
        "author": author,
        "series": _tidy(series),
        "ref": _tidy(ref),
        "note": (note or "").strip() or None,
    }
    fields = {
        "kind": KIND_BOOK,
        "title": title[:512],
        "author": author[:255],
        "formats": ",".join(wanted),
        "unlisted": json.dumps(typed),
    }
    req = requesting.save(db, user, fields, len(wanted), auto=False)
    followers.join_quietly(db, user, joining)
    return req


# --- the admin's answer ----------------------------------------------------------------


def match(db: Session, req: MediaRequest, admin: User, provider: str, foreign_id: str) -> MediaRequest:
    """It's this book: make it a normal request for it and send it."""
    if not req.needs_match or req.status != STATUS_PENDING:
        raise RequestProblem(tr("Only a waiting request for a book that isn't listed can be matched."))
    requesting.service_ready(db, KIND_BOOK)
    try:
        fields, here = catalog.match_book(db, provider, foreign_id, req.format_list)
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    for q in catalog.open_for(db, KIND_BOOK, provider, foreign_id):
        if q.user_id == req.user_id and set(q.format_list) & set(fields["formats"].split(",")):
            raise RequestProblem(
                tr(
                    "They already asked for that book, and it's on their My requests. Pick another one, or decline this and say so."
                )
            )
    fields["author"] = fields["author"] or req.author
    for name, value in fields.items():
        setattr(req, name, value)
    if set(here) >= set(req.format_list):
        now = utcnow()
        req.status = STATUS_AVAILABLE
        req.decided_by_id = admin.id
        req.decided_at = req.available_at = now
        db.commit()
        log.info("Request %s matched by user %s to a book that's already here", req.id, admin.id)
        events.request_changed(db, req, STATUS_PENDING)
        return req
    req.units = len(req.format_list)
    req.already_here = here
    log.info("Request %s matched by user %s to %s %s", req.id, admin.id, provider, foreign_id)
    return requesting.approve(db, req, admin)


def handed_over(db: Session, req: MediaRequest) -> None:
    """Whoever asked took it back and someone who joined has it now: the
    first person's note doesn't go along."""
    if not req.unlisted:
        return
    req.unlisted = json.dumps(req.asked_for | {"note": None})
    db.commit()
    refresh(db)


# --- files for reading outside the app ---------------------------------------------------


def record(req: MediaRequest, names: dict[int, str]) -> dict:
    typed = req.asked_for or {}
    return {
        "id": req.id,
        "status": FILE_WORD.get(req.status, req.status),
        "asked_at": problem_files._iso(req.created_at),
        "asked_by": problem_files._name(names, req.user_id),
        "title": typed.get("title"),
        "author": typed.get("author"),
        "series": typed.get("series"),
        "link_or_isbn": typed.get("ref"),
        "note": typed.get("note"),
        "formats": req.format_list,
        "matched_to": (
            {
                "provider": req.provider,
                "foreign_id": req.foreign_id,
                "title": req.title,
                "author": req.author,
                "year": req.year,
            }
            if req.foreign_id
            else None
        ),
        "answered_at": problem_files._iso(req.decided_at),
        "answered_by": problem_files._name(names, req.decided_by_id),
        "reason": req.decline_reason,
        "error": req.error,
    }


def _line(r: dict) -> str:
    bits = [f"#{r['id']}", r["status"], f"{r['title']} by {r['author']}", " and ".join(r["formats"])]
    bits += [f"by {r['asked_by'] or 'a deleted user'}", f"asked {(r['asked_at'] or '')[:10]}"]
    out = ["- " + " · ".join(bits)]
    for label, value in (
        ("Series", r["series"]),
        ("Link or ISBN", r["link_or_isbn"]),
        ("Their words", r["note"]),
        ("Why declined", r["reason"]),
        ("Couldn't be sent", r["error"]),
    ):
        if value:
            out.append(f"  - {label}: {' '.join(value.split())}")
    m = r["matched_to"]
    if m:
        out.append(
            f"  - Matched to: {m['title']} by {m['author'] or 'unknown'} ({m['provider']} {m['foreign_id']})"
        )
    return "\n".join(out)


def markdown(records: list[dict], now) -> str:
    waiting = [r for r in records if r["status"] == "waiting"]
    since = (now - timedelta(days=problem_files.RECENT_DAYS)).isoformat()
    done = [r for r in records if r["status"] != "waiting" and (r["answered_at"] or "") >= since]
    parts = [
        "# Books people asked for that search can't find",
        "",
        f"Updated {now.strftime('%Y-%m-%d %H:%M')} UTC. {len(waiting)} waiting. Every one is in {JSONL}.",
        "An admin matches or declines them on Approvals; this file is only for reading.",
        "",
        "## Waiting",
        "",
        "\n".join(map(_line, waiting)) or "None.",
        "",
        f"## Answered in the last {problem_files.RECENT_DAYS} days",
        "",
        "\n".join(map(_line, done)) or "None.",
        "",
    ]
    return "\n".join(parts)


def refresh(db: Session) -> None:
    """Rewrite both files from the database. Never raises."""
    try:
        stmt = select(MediaRequest).where(MediaRequest.unlisted.is_not(None))
        rows = list(db.scalars(stmt.order_by(MediaRequest.created_at.desc(), MediaRequest.id.desc())))
        ids = {i for r in rows for i in (r.user_id, r.decided_by_id) if i}
        people = db.scalars(select(User).where(User.id.in_(ids))) if ids else []
        names = {u.id: (u.display_name or u.username) for u in people}
        records = [record(r, names) for r in rows]
        folder = problem_files.folder()
        with problem_files._write_lock:
            folder.mkdir(parents=True, exist_ok=True)
            problem_files._write(
                folder / JSONL, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
            )
            problem_files._write(folder / MARKDOWN, markdown(records, utcnow()))
    except Exception:
        log.exception("Couldn't write the list of books that aren't listed")


def refresh_now() -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        refresh(db)


def _on_event(db: Session, event: str, **ctx) -> None:
    req = ctx.get("req")
    if req is not None and req.unlisted:
        refresh(db)


events.listen(_on_event)
