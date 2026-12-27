"""Alerts: telling people what happened to their requests and reports.

- Every alert lands in the person's Requestarr inbox (the Alerts page).
- Each person can also have alerts emailed to their own address, and pick
  which ones. Whoever runs Requestarr sets up the mail account in Settings
  (any SMTP account; mail_providers fills in the server for common ones).
- People with the phone app also get them on its lock screen, and pick
  which ones there (services/push.py). Each way to send is one entry in
  CHANNELS.
- Who hears what:
  - admins: a request that waits for approval, a request that couldn't be
    sent on, a problem report;
  - the person who asked: approved, declined, found, ready, and their
    problem report in progress, fixed or can't be fixed.
- Email goes out from a background thread, so a slow mail server never
  holds up a request. A failed send is logged and dropped.
"""

from __future__ import annotations

import logging
import queue
import re
import smtplib
import socket
import ssl
import threading
from dataclasses import dataclass
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr
from functools import partial

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, object_session

from ..models import (
    KIND_BOOK,
    KIND_COMIC,
    KIND_GAME,
    KIND_MOVIE,
    KIND_TV,
    PROBLEM_WONTFIX,
    ROLE_ADMIN,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REMOVED,
    Alert,
    Setting,
    User,
    utcnow,
)
from . import events, followers, mail_providers, push

log = logging.getLogger(__name__)

SETTINGS = (
    "public_url",
    "smtp_provider",
    "smtp_host",
    "smtp_port",
    "smtp_security",
    "smtp_username",
    "smtp_password",
    "smtp_from",
    "smtp_from_name",
)
SECRETS = ("smtp_password",)
SECURITY = ("starttls", "ssl", "none")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
KEEP_DAYS = 90
TIMEOUT = 20

# What a person can choose to get by email. The inbox always gets them all.
# event: (words on My account, only for admins)
EVENTS: dict[str, tuple[str, bool]] = {
    "request_approved": ("My request was approved", False),
    "request_declined": ("My request was declined", False),
    "request_downloading": ("My request was found and is on its way", False),
    "request_ready": ("My request is ready", False),
    "problem_fixed": ("My problem report is in progress or answered", False),
    "request_new": ("A new request waits for approval", True),
    "request_failed": ("A request couldn't be sent, or was removed from Radarr or Sonarr", True),
    "problem_new": ("Someone reported a problem", True),
}

# Alerts that follow another one's choice on My account.
CHOICE_OF = {
    "problem_progress": "problem_fixed",
    "problem_cant_fix": "problem_fixed",
    "request_removed": "request_failed",
}

# Tests deliver inline and swap in a fake mail server.
SYNC = False
SMTP = smtplib.SMTP
SMTP_SSL = smtplib.SMTP_SSL


class AlertError(Exception):
    pass


# --- server settings -------------------------------------------------------------


def _key(name: str) -> str:
    return f"alerts_{name}"


def get_settings(db: Session) -> dict:
    out: dict = {}
    for name in SETTINGS:
        row = db.get(Setting, _key(name))
        out[name] = row.value if row and row.value != "" else None
    try:
        out["smtp_port"] = int(out["smtp_port"]) if out["smtp_port"] else 587
    except ValueError:
        out["smtp_port"] = 587
    out["smtp_security"] = out["smtp_security"] if out["smtp_security"] in SECURITY else "starttls"
    return out


def public_settings(db: Session) -> dict:
    s = get_settings(db)
    ready = email_ready(s)
    for name in SECRETS:
        s[f"{name}_set"] = bool(s.pop(name))
    s["email_ready"] = ready
    s["providers"] = mail_providers.PROVIDERS
    return s


def save_settings(db: Session, values: dict) -> None:
    """Save the settings given. A secret left as None keeps the saved one;
    an empty string removes it."""
    for name, value in values.items():
        if name not in SETTINGS:
            continue
        if name in SECRETS and value is None:
            continue
        text = "" if value is None else str(value)
        row = db.get(Setting, _key(name))
        if row is None:
            db.add(Setting(key=_key(name), value=text))
        else:
            row.value = text
    db.commit()


def email_ready(s: dict) -> bool:
    return bool(s.get("smtp_host") and s.get("smtp_from"))


def email_ok(address: str | None) -> bool:
    return bool(address and len(address) <= 255 and EMAIL.match(address))


def choices_for(user: User) -> list[dict]:
    return [
        {"event": event, "label": label}
        for event, (label, admin_only) in EVENTS.items()
        if user.is_admin or not admin_only
    ]


def _chosen(user: User, saved: str | None) -> set[str]:
    mine = {c["event"] for c in choices_for(user)}
    if saved is None:
        return mine
    return {e for e in saved.split(",") if e} & mine


def email_events(user: User) -> set[str]:
    """The alerts this person wants by email. Not chosen yet = all of them."""
    return _chosen(user, user.email_events)


def push_events(user: User) -> set[str]:
    """The alerts this person wants on their phones. Not chosen yet = all."""
    return _chosen(user, user.push_events)


# --- sending ---------------------------------------------------------------------

_queue: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()


def _run(job) -> None:
    try:
        job()
    except Exception as e:  # a failed send never breaks anything else
        log.warning("Alert not sent: %s", e)


def _work() -> None:
    while True:
        job = _queue.get()
        try:
            _run(job)
        finally:
            _queue.task_done()


def _deliver(job) -> None:
    global _worker
    if SYNC:
        _run(job)
        return
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="alerts", daemon=True)
            _worker.start()
    _queue.put(job)


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def send_email(s: dict, to: str, subject: str, text: str) -> None:
    """Send one email, or raise AlertError saying in plain words what went
    wrong."""
    if not email_ready(s):
        raise AlertError("The mail account isn't set up yet (Settings, Email).")
    host, port = s["smtp_host"], s["smtp_port"]
    msg = EmailMessage()
    msg["From"] = formataddr((s.get("smtp_from_name") or "Requestarr", s["smtp_from"]))
    msg["To"] = to
    msg["Subject"] = _one_line(subject)[:200]
    msg.set_content(text)
    context = ssl.create_default_context()
    try:
        if s["smtp_security"] == "ssl":
            server = SMTP_SSL(host, port, timeout=TIMEOUT, context=context)
        else:
            server = SMTP(host, port, timeout=TIMEOUT)
        with server:
            if s["smtp_security"] == "starttls":
                server.starttls(context=context)
            if s.get("smtp_username"):
                server.login(s["smtp_username"], s.get("smtp_password") or "")
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise AlertError(
            "The mail server turned down the user name or password. Gmail, iCloud and Yahoo need an app "
            "password, not your normal one."
        ) from e
    except smtplib.SMTPSenderRefused as e:
        raise AlertError(
            f"The mail server won't send from {s['smtp_from']}. Use the account's own address or a sender "
            "you verified with the provider."
        ) from e
    except smtplib.SMTPRecipientsRefused as e:
        raise AlertError(f"The mail server turned down the address {to}.") from e
    except smtplib.SMTPNotSupportedError as e:
        raise AlertError("That mail server doesn't offer STARTTLS on this port. Try SSL on port 465.") from e
    except ssl.SSLError as e:
        raise AlertError(
            "The secure connection didn't work. Check the port and security: 587 is usually STARTTLS, "
            "465 is SSL."
        ) from e
    except socket.gaierror as e:
        raise AlertError(f"Can't find the mail server {host}. Check its name.") from e
    except (TimeoutError, ConnectionError, smtplib.SMTPServerDisconnected) as e:
        raise AlertError(
            f"Can't reach {host} on port {port}, or it hung up. Check the port and security."
        ) from e
    except (smtplib.SMTPException, OSError) as e:
        raise AlertError(f"Couldn't send the email ({e.__class__.__name__}).") from e


# --- what an alert says ----------------------------------------------------------


@dataclass
class Note:
    event: str
    title: str
    body: str | None = None
    link: str | None = None
    poster: str | None = None


def what(req) -> str:
    if req.kind == KIND_TV:
        seasons = req.season_list
        s = f"season {seasons[0]}" if len(seasons) == 1 else "seasons " + ", ".join(str(n) for n in seasons)
        return f"{req.title}, {s}"
    if req.kind == KIND_BOOK:
        formats = " and ".join(req.format_list)
        return f"{req.title} ({formats})" if formats else req.title
    if req.kind == KIND_GAME:
        return f"{req.title} ({req.platform_name or req.platform})"
    if req.kind == KIND_COMIC:
        scope = (req.foreign_id or "").split("-")[0]
        if scope == "4050":
            return f"{req.title} (series run)"
        if scope == "4045":
            return f"{req.title} (story arc)"
        return req.title
    return f"{req.title} ({req.year})" if req.year else req.title


def _ready_words(req) -> str:
    if req.kind == KIND_GAME:
        return "ready to play"
    if req.kind == KIND_BOOK:
        return "ready to listen to" if req.format_list == ["audiobook"] else "ready to read"
    if req.kind == KIND_COMIC:
        return "ready to read"
    return "ready to watch" if req.kind in (KIND_MOVIE, KIND_TV) else "ready"


def _name(user: User | None) -> str:
    return (user.display_name or user.username) if user else "Someone"


def _full_link(s: dict, link: str | None) -> str | None:
    base = (s.get("public_url") or "").rstrip("/")
    return f"{base}{link}" if base and link else None


def alert_text(note: Note, link: str | None) -> str:
    parts = [note.title]
    if note.body:
        parts.append(note.body)
    if link:
        parts.append(f"Open Requestarr: {link}")
    parts.append("You get these emails because you turned them on in Requestarr, on My account.")
    return "\n\n".join(parts)


# --- channels: ways an alert leaves Requestarr besides the inbox -------------------


def _email_job(s: dict, user: User, note: Note, link: str | None):
    if not (user.email_alerts and email_ok(user.email) and email_ready(s)):
        return None
    if CHOICE_OF.get(note.event, note.event) not in email_events(user):
        return None
    return partial(send_email, s, user.email, f"Requestarr: {note.title}", alert_text(note, link))


def _push_job(s: dict, user: User, note: Note, link: str | None):
    if CHOICE_OF.get(note.event, note.event) not in push_events(user):
        return None
    db = object_session(user)
    tokens = push.tokens_for(db, user) if db is not None else []
    if not tokens:
        return None
    return partial(push.send, tokens, _one_line(note.title), note.body, note.link)


# Each returns a job to run in the background, or None when this person
# doesn't get this alert that way. Read everything from the profile here:
# the job runs on another thread, away from the database session.
CHANNELS = [_email_job, _push_job]


def notify(db: Session, users: list[User | None], note: Note, s: dict | None = None) -> None:
    """Put the alert in each person's inbox and send it on through every
    channel they turned on."""
    people = [u for u in users if u is not None and u.is_active]
    if not people:
        return
    s = s or get_settings(db)
    for u in people:
        db.add(
            Alert(
                user_id=u.id,
                event=note.event,
                title=_one_line(note.title)[:300],
                body=(note.body or "")[:1000] or None,
                link=note.link,
                poster=note.poster,
            )
        )
    db.execute(delete(Alert).where(Alert.created_at < utcnow() - timedelta(days=KEEP_DAYS)))
    db.commit()
    link = _full_link(s, note.link)
    for u in people:
        for channel in CHANNELS:
            job = channel(s, u, note, link)
            if job is not None:
                _deliver(job)


def _admins(db: Session, but: int | None = None) -> list[User]:
    stmt = select(User).where(User.role == ROLE_ADMIN, User.is_active.is_(True))
    return [u for u in db.scalars(stmt) if u.id != but]


def _person(db: Session, user_id: int | None) -> User | None:
    return db.get(User, user_id) if user_id else None


def _request_note(event: str, ctx: dict, db: Session) -> tuple[Note, list[User | None]] | None:
    """The alert for a request event, and who gets it (None for no alert)."""
    req = ctx["req"]
    asker = _person(db, req.user_id)
    # Everyone who asked: the first person and anyone who asked after.
    askers = [asker, *followers.followers(db, req)]
    name = what(req)
    if event == "request_created":
        if req.status == STATUS_PENDING:
            title = f"New request: {name}"
            body = f"{_name(asker)} asked for it. It waits for your approval."
            if req.needs_match:
                title = f"Not listed: {name}"
                body = (
                    f"By {req.author}. {_name(asker)} couldn't find it and asked for it. "
                    "Match it to a book, or decline it."
                )
            return Note("request_new", title, body, "/approvals", req.poster), _admins(db, but=req.user_id)
        # A request that failed straight away (auto-approved) was already
        # told about by request_decided.
        return None
    if event == "request_decided":
        if req.status == STATUS_FAILED:
            return Note(
                "request_failed", f"Couldn't send {name}", req.error, "/approvals", req.poster
            ), _admins(db)
        # Admins' and auto-approved requests approve themselves: no point
        # telling the person who just decided.
        told = [u for u in askers if u is None or u.id != req.decided_by_id]
        if not any(told):
            return None
        if req.status == STATUS_APPROVED:
            body = "It's being looked for now."
            if req.unlisted:
                by = f" by {req.author}" if req.author else ""
                body = f"An admin found the book you described: {req.title}{by}. {body}"
                for f in getattr(req, "already_here", []):
                    body += f" The {f} is on the server already."
            return Note("request_approved", f"Approved: {name}", body, "/requests", req.poster), told
        if req.status == STATUS_DECLINED:
            body = req.decline_reason or "No reason was given."
            return Note("request_declined", f"Declined: {name}", body, "/requests", req.poster), told
        return None
    if event == "request_changed":
        if req.status == STATUS_REMOVED:
            # Only admins: someone deleted it there, maybe on purpose.
            body = f"{req.error} Send it again or close it on Approvals."
            return Note("request_removed", f"Removed: {name}", body, "/approvals", req.poster), _admins(db)
        if req.status == STATUS_DOWNLOADING and ctx.get("old_status") == STATUS_APPROVED:
            return Note(
                "request_downloading", f"Found: {name}", "It's on its way.", "/requests", req.poster
            ), askers
        if req.status == STATUS_AVAILABLE:
            body = f"It's {_ready_words(req)}."
            return Note("request_ready", f"Ready: {name}", body, "/requests", req.poster), askers
    return None


def _batch_notes(event: str, reqs: list, db: Session) -> list[tuple[Note, list[User | None]]]:
    """One alert for many books asked for, approved or declined together."""
    from .books import batch_label

    if not reqs:
        return []
    first = reqs[0]
    label = batch_label(reqs)
    asker = _person(db, first.user_id)
    if event == "batch_created":
        if not any(r.status == STATUS_PENDING for r in reqs):
            return []
        body = f"{_name(asker)} asked for them. They wait for your approval."
        return [
            (
                Note("request_new", f"New requests: {label}", body, "/approvals", first.poster),
                _admins(db, but=first.user_id),
            )
        ]
    notes = []
    failed = [r for r in reqs if r.status == STATUS_FAILED]
    if failed:
        title = (
            f"Couldn't send {label}"
            if len(failed) == len(reqs)
            else f"Couldn't send {len(failed)} of {label}"
        )
        notes.append(
            (Note("request_failed", title, failed[0].error, "/approvals", first.poster), _admins(db))
        )
    told: dict[int, User] = {}
    for r in reqs:
        for u in [_person(db, r.user_id), *followers.followers(db, r)]:
            if u is not None and u.id != r.decided_by_id:
                told[u.id] = u
    if not told:
        return notes
    if any(r.status == STATUS_APPROVED for r in reqs):
        notes.append(
            (
                Note(
                    "request_approved",
                    f"Approved: {label}",
                    "They're being looked for now.",
                    "/requests",
                    first.poster,
                ),
                list(told.values()),
            )
        )
    declined = [r for r in reqs if r.status == STATUS_DECLINED]
    if declined:
        body = declined[0].decline_reason or "No reason was given."
        notes.append(
            (
                Note("request_declined", f"Declined: {label}", body, "/requests", first.poster),
                list(told.values()),
            )
        )
    return notes


def on_event(db: Session, event: str, **ctx) -> None:
    s = get_settings(db)
    if event in ("request_created", "request_decided", "request_changed"):
        found = _request_note(event, ctx, db)
        if found:
            notify(db, found[1], found[0], s)
        return
    if event in ("batch_created", "batch_decided"):
        for note, people in _batch_notes(event, ctx["reqs"], db):
            notify(db, people, note, s)
        return
    if event == "problem_reported":
        from .problems import type_label, where_words

        p = ctx["problem"]
        where = where_words(p)
        body = (
            f"{_name(_person(db, p.user_id))}: {type_label(p.type, p.kind)}."
            + (f" {where}" + ("" if where.endswith((".", "!", "?")) else ".") if where else "")
            + (f" {p.note}" if p.note else "")
        )
        notify(
            db,
            _admins(db, but=p.user_id),
            Note("problem_new", f"Problem: {p.title}", body, "/problems", p.poster),
            s,
        )
    elif event == "problem_answered":
        p = ctx["problem"]
        if p.resolved_by_id == p.user_id:
            return
        if p.status == PROBLEM_WONTFIX:
            body = p.answer or "An admin couldn't fix it."
            note = Note("problem_cant_fix", f"Can't fix: {p.title}", body, "/problems", p.poster)
        else:
            body = p.answer or "An admin marked your report fixed."
            note = Note("problem_fixed", f"Fixed: {p.title}", body, "/problems", p.poster)
        notify(db, [_person(db, p.user_id)], note, s)
    elif event == "problem_progress":
        p = ctx["problem"]
        if p.user_id is None or ctx.get("by") == p.user_id:
            return
        body = p.answer or "An admin is working on your report."
        notify(
            db,
            [_person(db, p.user_id)],
            Note("problem_progress", f"In progress: {p.title}", body, "/problems", p.poster),
            s,
        )


def test_alert(db: Session, user: User) -> dict:
    """Send a test alert to this person's inbox, and by email now if they
    turned email on. Says how each went."""
    s = get_settings(db)
    note = Note("test", "Test alert", "If you can read this, alerts reach you here.", "/alerts")
    db.add(Alert(user_id=user.id, event=note.event, title=note.title, body=note.body, link=note.link))
    db.commit()
    out = {"inbox": "sent", "email": "off", "push": "off"}
    if user.email_alerts and user.email:
        try:
            send_email(s, user.email, f"Requestarr: {note.title}", alert_text(note, _full_link(s, note.link)))
            out["email"] = "sent"
        except AlertError as e:
            out["email"] = str(e)
    tokens = push.tokens_for(db, user)
    if tokens:
        try:
            sent = push.send(tokens, note.title, note.body, note.link)
            out["push"] = "sent" if sent else "Expo didn't take it. Open the app on your phone and try again."
        except push.PushError as e:
            out["push"] = str(e)
    return out


events.listen(on_event)
