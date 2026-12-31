"""Alerts: telling people what happened to their requests and reports.

- Every alert lands in the person's Requestarr inbox (the Alerts page).
- Each person can also have alerts emailed to their own address, and pick
  which ones. Whoever runs Requestarr sets up the mail account in Settings
  (any SMTP account; mail_providers fills in the server for common ones).
- People with the phone app also get them on its lock screen, and pick
  which ones there (services/push.py). Each way to send to a person is one
  entry in CHANNELS.
- Admins can also send alerts to Discord, ntfy or a webhook
  (services/outgoing.py): each alert goes there once, not per person.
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
from dataclasses import dataclass, field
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
    KIND_MAGAZINE,
    KIND_MANGA,
    KIND_MOVIE,
    KIND_MUSIC,
    KIND_PODCAST,
    KIND_SUBTITLES,
    KIND_TV,
    KIND_YOUTUBE,
    PROBLEM_WONTFIX,
    ROLE_ADMIN,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_FREED,
    STATUS_PENDING,
    STATUS_REMOVED,
    Alert,
    Setting,
    User,
    utcnow,
)
from ..saving import put_setting
from . import events, followers, mail_providers, outgoing, personal, push, regional, tmdb, webpush
from .words import Words, now, say, say_n, text_of, tr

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
EVENTS: dict[str, tuple[Words, bool]] = {
    "request_approved": (say("My request was approved"), False),
    "request_declined": (say("My request was declined"), False),
    "request_downloading": (say("My request was found and is on its way"), False),
    "request_ready": (say("My request is ready"), False),
    "problem_fixed": (say("My problem report is in progress or answered"), False),
    "request_new": (say("A new request waits for approval"), True),
    "request_failed": (say("A request couldn't be sent, or was removed from Radarr or Sonarr"), True),
    "problem_new": (say("Someone reported a problem"), True),
    "better_ready": (say("My better copy is ready, or none was found yet"), False),
    "better_new": (say("Someone asked for a better copy"), True),
    "request_freed": (say("Something I asked for was freed up from the server"), False),
    "free_up_asked": (say("Someone says a movie or show is no longer needed"), True),
}

# Alerts that follow another one's choice on My account.
CHOICE_OF = {
    "problem_progress": "problem_fixed",
    "problem_cant_fix": "problem_fixed",
    "request_removed": "request_failed",
    "better_not_found": "better_ready",
    "subtitles_not_found": "request_ready",
}

# Tests deliver inline and swap in a fake mail server.
SYNC = False
SMTP = smtplib.SMTP
SMTP_SSL = smtplib.SMTP_SSL


class AlertError(Exception):
    """Why an alert couldn't go out; str() is the reader's language.
    `names_the_server`: it names the mail server, its port or the sender
    address, which only those who set mail up see (test_alert)."""

    def __init__(self, message: Words | str, *, names_the_server: bool = False):
        super().__init__(now(message))
        self.words = message
        self.names_the_server = names_the_server

    def __str__(self) -> str:
        return now(self.words)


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
    s["providers"] = mail_providers.shown()
    return s


def save_settings(db: Session, values: dict) -> None:
    """Save the settings given. A secret left as None keeps the saved one;
    an empty string removes it."""
    for name, value in values.items():
        if name not in SETTINGS:
            continue
        if name in SECRETS and value is None:
            continue
        put_setting(db, _key(name), "" if value is None else str(value))
    db.commit()


def email_ready(s: dict) -> bool:
    return bool(s.get("smtp_host") and s.get("smtp_from"))


def email_ok(address: str | None) -> bool:
    # Reviewed: the address is checked to be 255 characters at most before the
    # pattern runs, so the slowest match is still quick.
    # codeql[py/polynomial-redos]
    return bool(address and len(address) <= 255 and EMAIL.match(address))


# Admin-only alerts a request manager gets too.
MANAGER_EVENTS = {"request_new", "request_failed", "better_new"}


def choices_for(user: User) -> list[dict]:
    """The alerts this person can pick, labelled in their language."""
    db = object_session(user)
    language = regional.for_user(db, user).language if db is not None else None
    return [
        {"event": event, "label": label.text(language)}
        for event, (label, admin_only) in EVENTS.items()
        if not admin_only
        or user.is_admin
        or (user.can_manage and event in MANAGER_EVENTS)
        or (event == "problem_new" and user.can("problems"))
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
        raise AlertError(say("The mail account isn't set up yet (Settings, Email)."))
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
            say(
                "The mail server turned down the user name or password. Gmail, iCloud and Yahoo need an app "
                "password, not your normal one."
            )
        ) from e
    except smtplib.SMTPSenderRefused as e:
        raise AlertError(
            say(
                "The mail server won't send from {sender}. Use the account's own address or a sender "
                "you verified with the provider.",
                sender=s["smtp_from"],
            ),
            names_the_server=True,
        ) from e
    except smtplib.SMTPRecipientsRefused as e:
        raise AlertError(say("The mail server turned down the address {to}.", to=to)) from e
    except smtplib.SMTPNotSupportedError as e:
        raise AlertError(
            say("That mail server doesn't offer STARTTLS on this port. Try SSL on port 465.")
        ) from e
    except ssl.SSLError as e:
        raise AlertError(
            say(
                "The secure connection didn't work. Check the port and security: 587 is usually STARTTLS, "
                "465 is SSL."
            )
        ) from e
    except socket.gaierror as e:
        raise AlertError(
            say("Can't find the mail server {host}. Check its name.", host=host), names_the_server=True
        ) from e
    except (TimeoutError, ConnectionError, smtplib.SMTPServerDisconnected) as e:
        raise AlertError(
            say(
                "Can't reach {host} on port {port}, or it hung up. Check the port and security.",
                host=host,
                port=port,
            ),
            names_the_server=True,
        ) from e
    except (smtplib.SMTPException, OSError) as e:
        raise AlertError(say("Couldn't send the email ({why}).", why=e.__class__.__name__)) from e


# --- what an alert says ----------------------------------------------------------


@dataclass
class Note:
    # title and body: Words, put into each person's language by notify().
    event: str
    title: str | Words
    body: str | Words | None = None
    link: str | None = None
    poster: str | None = None
    # More about it, for webhooks' placeholders (services/outgoing.py).
    data: dict = field(default_factory=dict)

    def in_language(self, language: str | None) -> Note:
        """This alert with its words in one language."""
        body = text_of(self.body, language) if self.body is not None else None
        return Note(
            self.event, text_of(self.title, language), body or None, self.link, self.poster, self.data
        )


def episode_words(picked: dict[int, list[int]], missing: bool = False) -> Words:
    """{2: [3, 5]} as "S2: E3, E5"; many as "S2: 12 episodes"; asked as the
    missing ones, "S2: 4 missing episodes"."""
    parts: list = []
    for season, numbers in sorted(picked.items()):
        if missing:
            parts.append(say_n(len(numbers), "S{season}: {n} missing episode", "S{season}: {n} missing episodes",
                               season=season))  # fmt: skip
        elif len(numbers) > 4:
            parts.append(
                say_n(len(numbers), "S{season}: {n} episode", "S{season}: {n} episodes", season=season)
            )
        else:
            parts.append(
                say("S{season}: {episodes}", season=season, episodes=", ".join(f"E{n}" for n in numbers))
            )
    return _joined(parts, "; ")


def _joined(parts: list, between: str) -> Words:
    """Words one after another, with between in between."""
    out = say("")
    for i, part in enumerate(parts):
        out = part if i == 0 else say("{a}" + between + "{b}", a=out, b=part)
    return out


FORMAT_WORDS = {"ebook": say("ebook"), "audiobook": say("audiobook")}


def what(req) -> Words:
    title = req.title
    if req.kind == KIND_SUBTITLES:
        from . import subtitles

        d = subtitles.details(req)
        language = d.get("language_name") or d.get("language") or ""
        if d.get("media") == "episode":
            return say("{language} subtitles for {title}, season {season} episode {episode}", language=language,
                       title=title, season=d.get("season"), episode=d.get("episode"))  # fmt: skip
        return say("{language} subtitles for {title}", language=language, title=title)
    if req.kind == KIND_TV:
        if req.episode_map:
            return say(
                "{title}, {episodes}", title=title, episodes=episode_words(req.episode_map, req.missing_only)
            )
        seasons = req.season_list
        if len(seasons) == 1:
            return say("{title}, season {season}", title=title, season=seasons[0])
        return say("{title}, seasons {seasons}", title=title, seasons=", ".join(str(n) for n in seasons))
    if req.kind == KIND_BOOK:
        formats = [FORMAT_WORDS.get(f, f) for f in req.format_list]
        if len(formats) == 2:
            return say("{title} ({a} and {b})", title=title, a=formats[0], b=formats[1])
        return (
            say("{title} ({format})", title=title, format=formats[0])
            if formats
            else say("{title}", title=title)
        )
    if req.kind == KIND_GAME:
        return say("{title} ({platform})", title=title, platform=req.platform_name or req.platform)
    if req.kind == KIND_COMIC:
        scope = (req.foreign_id or "").split("-")[0]
        if scope == "4050":
            return say("{title} (series run)", title=title)
        if scope == "4045":
            return say("{title} (story arc)", title=title)
        return say("{title}", title=title)
    if req.kind == KIND_MUSIC and req.author:
        return say("{title} by {artist}", title=title, artist=req.author)
    return say("{title} ({year})", title=title, year=req.year) if req.year else say("{title}", title=title)


def _ready_words(req) -> str:
    """How it's ready, for "It's {ready}." (a key, not words)."""
    if req.kind == KIND_GAME:
        return "play"
    if req.kind == KIND_BOOK:
        return "listen" if req.format_list == ["audiobook"] else "read"
    if req.kind in (KIND_COMIC, KIND_MANGA, KIND_MAGAZINE):
        return "read"
    if req.kind in (KIND_MUSIC, KIND_PODCAST):
        return "listen"
    return "watch" if req.kind in (KIND_MOVIE, KIND_TV, KIND_YOUTUBE) else "ready"


READY = {
    "play": say("It's ready to play."),
    "listen": say("It's ready to listen to."),
    "read": say("It's ready to read."),
    "watch": say("It's ready to watch."),
    "ready": say("It's ready."),
}
NEW_COPY_READY = {
    "play": say("The new copy is ready to play."),
    "listen": say("The new copy is ready to listen to."),
    "read": say("The new copy is ready to read."),
    "watch": say("The new copy is ready to watch."),
    "ready": say("The new copy is ready."),
}


def _name(user: User | None) -> str | Words:
    return (user.display_name or user.username) if user else say("Someone")


def _full_link(s: dict, link: str | None) -> str | None:
    base = (s.get("public_url") or "").rstrip("/")
    return f"{base}{link}" if base and link else None


def alert_text(note: Note, link: str | None, language: str | None = None) -> str:
    parts = [text_of(note.title, language)]
    if note.body:
        parts.append(text_of(note.body, language))
    if link:
        parts.append(say("Open Requestarr: {link}", link=link).text(language))
    parts.append(
        say("You get these emails because you turned them on in Requestarr, on My account.").text(language)
    )
    return "\n\n".join(parts)


def _language(user: User) -> str | None:
    db = object_session(user)
    return regional.for_user(db, user).language if db is not None else None


# --- channels: ways an alert leaves Requestarr besides the inbox -------------------


def _email_job(s: dict, user: User, note: Note, link: str | None):
    if not (user.email_alerts and email_ok(user.email) and email_ready(s)):
        return None
    if CHOICE_OF.get(note.event, note.event) not in email_events(user):
        return None
    language = _language(user)
    subject = say("Requestarr: {title}", title=note.title).text(language)
    return partial(send_email, s, user.email, subject, alert_text(note, link, language))


def _push_job(s: dict, user: User, note: Note, link: str | None):
    if CHOICE_OF.get(note.event, note.event) not in push_events(user):
        return None
    db = object_session(user)
    tokens = push.tokens_for(db, user) if db is not None else []
    if not tokens:
        return None
    return partial(push.send, tokens, _one_line(note.title), note.body, note.link)


def _channels_job(s: dict, user: User, note: Note, link: str | None):
    """This person's own Telegram, Pushover, Pushbullet or ntfy (My account)."""
    db = object_session(user)
    if db is None:
        return None
    targets = personal.sendable(db, user, CHOICE_OF.get(note.event, note.event))
    if not targets:
        return None
    values = outgoing.values_for(note, link, _image(s, note.poster))
    jobs = [outgoing.job_for(t, values) for t in targets]

    def run() -> None:
        for job in jobs:
            job()

    return run


def _browser_job(s: dict, user: User, note: Note, link: str | None):
    """Browsers signed up on My account get the same alerts as phones."""
    if CHOICE_OF.get(note.event, note.event) not in push_events(user):
        return None
    db = object_session(user)
    browsers = webpush.browsers_for(db, user) if db is not None else []
    if not browsers:
        return None
    who = webpush.contact(s.get("public_url"), s.get("smtp_from"))
    return partial(
        webpush.send, browsers, webpush.key_raw(db), who, _one_line(note.title), note.body, note.link
    )


# Each returns a job to run in the background, or None when this person
# doesn't get this alert that way. Read everything from the profile here:
# the job runs on another thread, away from the database session.
CHANNELS = [_email_job, _push_job, _browser_job, _channels_job]


def _image(s: dict, poster: str | None) -> str | None:
    if poster and poster.startswith("/"):
        return _full_link(s, poster)
    return tmdb.sized_poster(poster)


def notify(db: Session, users: list[User | None], note: Note, s: dict | None = None) -> None:
    """Put the alert in each person's inbox and send it on through every
    channel they turned on, then once to each Discord, ntfy or webhook
    target that wants it."""
    people = [u for u in users if u is not None and u.is_active]
    s = s or get_settings(db)
    link = _full_link(s, note.link)
    # Chat apps and webhooks get the server's language; each person their own.
    server = note.in_language(regional.server_place(db).language)
    values = outgoing.values_for(server, link, _image(s, note.poster))
    # The server's Discord mentions the people this is for, if they asked.
    values["mentions"] = personal.mentions(db, people, CHOICE_OF.get(note.event, note.event))
    for job in outgoing.jobs_for(db, note.event, values):
        _deliver(job)
    if not people:
        return
    theirs = {u.id: note.in_language(regional.for_user(db, u).language) for u in people}
    for u in people:
        mine = theirs[u.id]
        db.add(
            Alert(
                user_id=u.id,
                event=note.event,
                title=_one_line(mine.title)[:300],
                body=(mine.body or "")[:1000] or None,
                link=note.link,
                poster=note.poster,
            )
        )
    db.execute(delete(Alert).where(Alert.created_at < utcnow() - timedelta(days=KEEP_DAYS)))
    db.commit()
    for u in people:
        for channel in CHANNELS:
            job = channel(s, u, theirs[u.id], link)
            if job is not None:
                _deliver(job)


def _admins(db: Session, but: int | None = None) -> list[User]:
    stmt = select(User).where(User.role == ROLE_ADMIN, User.is_active.is_(True))
    return [u for u in db.scalars(stmt) if u.id != but]


def _managers(db: Session, but: int | None = None) -> list[User]:
    """Admins and request managers: whoever handles requests."""
    stmt = select(User).where(User.is_active.is_(True))
    return [u for u in db.scalars(stmt) if u.can_manage and u.id != but]


def _problem_handlers(db: Session, but: int | None = None) -> list[User]:
    """Admins and roles that handle problem reports."""
    stmt = select(User).where(User.is_active.is_(True))
    return [u for u in db.scalars(stmt) if u.can("problems") and u.id != but]


def _person(db: Session, user_id: int | None) -> User | None:
    return db.get(User, user_id) if user_id else None


def _better_note(event: str, ctx: dict, db: Session) -> tuple[Note, list[User | None]] | None:
    """The alert for a better copy's event (a request marked redo)."""
    from .better import reason_of

    req = ctx["req"]
    asker = _person(db, req.user_id)
    name = what(req)
    if event == "request_created":
        if req.status != STATUS_PENDING:
            return None
        why = reason_of(req) or {}
        reason = why.get("label") or say("Better copy")
        if why.get("note"):
            body = say(
                "{who}: {reason}. {note} Approving it deletes the copy there and looks for another.",
                who=_name(asker), reason=reason, note=why["note"],
            )  # fmt: skip
        else:
            body = say(
                "{who}: {reason}. Approving it deletes the copy there and looks for another.",
                who=_name(asker), reason=reason,
            )  # fmt: skip
        return Note("better_new", say("Better copy asked: {name}", name=name), body, "/approvals",
                    req.poster), _managers(db, but=req.user_id)  # fmt: skip
    if event == "request_decided":
        if req.status == STATUS_FAILED:
            return Note(
                "request_failed",
                say("Couldn't replace {name}", name=name),
                req.error,
                "/approvals",
                req.poster,
            ), _managers(db)
        if asker is None or asker.id == req.decided_by_id:
            return None
        if req.status == STATUS_APPROVED:
            body = say("The old copy is gone and a new one is being looked for.")
            title = say("Approved: a better copy of {name}", name=name)
            return Note("request_approved", title, body, "/requests", req.poster), [asker]
        if req.status == STATUS_DECLINED:
            body = req.decline_reason or say("No reason was given.")
            title = say("Declined: a better copy of {name}", name=name)
            return Note("request_declined", title, body, "/requests", req.poster), [asker]
        return None
    if event == "request_changed":
        if req.status == STATUS_REMOVED:
            body = say("{error} Close it on Approvals.", error=req.error)
            return Note("request_removed", say("Removed: {name}", name=name), body, "/approvals",
                        req.poster), _managers(db)  # fmt: skip
        if req.status == STATUS_DOWNLOADING and ctx.get("old_status") == STATUS_APPROVED:
            return Note(
                "request_downloading", say("Found a better copy: {name}", name=name), say("It's on its way."),
                "/requests", req.poster,
            ), [asker]  # fmt: skip
        if req.status == STATUS_AVAILABLE:
            body = NEW_COPY_READY[_ready_words(req)]
            return Note("better_ready", say("New copy ready: {name}", name=name), body, "/requests",
                        req.poster), [asker]  # fmt: skip
        return None
    if event == "better_not_found":
        service = "Radarr" if req.kind == KIND_MOVIE else "Sonarr"
        body = say("No better copy turned up yet. {service} keeps looking, and you'll hear when one lands.",
                   service=service)  # fmt: skip
        return Note("better_not_found", say("Nothing found yet: {name}", name=name), body, "/requests",
                    req.poster), [asker]  # fmt: skip
    return None


def _request_note(event: str, ctx: dict, db: Session) -> tuple[Note, list[User | None]] | None:
    """The alert for a request event, and who gets it (None for no alert)."""
    req = ctx["req"]
    if getattr(req, "redo", False):
        return _better_note(event, ctx, db)
    asker = _person(db, req.user_id)
    # Everyone who asked: the first person and anyone who asked after.
    askers = [asker, *followers.followers(db, req)]
    name = what(req)
    if event == "request_created":
        if req.status == STATUS_PENDING:
            title = say("New request: {name}", name=name)
            body = say("{who} asked for it. It waits for your approval.", who=_name(asker))
            if req.needs_match:
                title = say("Not listed: {name}", name=name)
                body = say(
                    "By {author}. {who} couldn't find it and asked for it. Match it to a book, or decline it.",
                    author=req.author, who=_name(asker),
                )  # fmt: skip
            return Note("request_new", title, body, "/approvals", req.poster), _managers(db, but=req.user_id)
        if req.kind == KIND_YOUTUBE and req.status == STATUS_APPROVED:
            # Approved at once, but nothing is sent: someone adds it by hand.
            body = say(
                "{who} asked for it, and it's approved. Add the channel by hand (in Pinchflat, say), then press Mark done on Approvals.",
                who=_name(asker),
            )
            return Note(
                "request_new",
                say("Add the YouTube channel {name}", name=name),
                body,
                "/approvals",
                req.poster,
            ), _managers(db, but=req.decided_by_id)
        # A request that failed straight away (auto-approved) was already
        # told about by request_decided.
        return None
    if event == "request_decided":
        if req.status == STATUS_FAILED:
            return Note(
                "request_failed", say("Couldn't send {name}", name=name), req.error, "/approvals", req.poster
            ), _managers(db)
        # Admins' and auto-approved requests approve themselves: no point
        # telling the person who just decided.
        told = [u for u in askers if u is None or u.id != req.decided_by_id]
        if not any(told):
            return None
        if req.status == STATUS_APPROVED:
            body = say("It's being looked for now.")
            if req.kind == KIND_SUBTITLES:
                from . import subtitles

                if subtitles.details(req).get("problem") == "sync":
                    body = say("Bazarr is syncing them with the video now. You'll hear when they're done.")
                else:
                    body = say(
                        "Bazarr is looking for them now. You'll hear when they're in, or if none are found."
                    )
            if req.kind == KIND_YOUTUBE:
                body = say("Someone adds the channel by hand next. You'll hear when it's in.")
            if req.unlisted:
                if req.author:
                    body = say("An admin found the book you described: {title} by {author}. It's being looked for now.",
                               title=req.title, author=req.author)  # fmt: skip
                else:
                    body = say("An admin found the book you described: {title}. It's being looked for now.",
                               title=req.title)  # fmt: skip
                for f in getattr(req, "already_here", []):
                    body = say("{a} {b}", a=body, b=say("The {format} is on the server already.",
                                                         format=FORMAT_WORDS.get(f, f)))  # fmt: skip
            return Note(
                "request_approved", say("Approved: {name}", name=name), body, "/requests", req.poster
            ), told
        if req.status == STATUS_DECLINED:
            body = req.decline_reason or say("No reason was given.")
            return Note(
                "request_declined", say("Declined: {name}", name=name), body, "/requests", req.poster
            ), told
        return None
    if event == "request_changed":
        if req.status == STATUS_REMOVED:
            # Only admins: someone deleted it there, maybe on purpose.
            body = say("{error} Send it again or close it on Approvals.", error=req.error)
            return Note("request_removed", say("Removed: {name}", name=name), body, "/approvals",
                        req.poster), _managers(db)  # fmt: skip
        if req.status == STATUS_DOWNLOADING and ctx.get("old_status") == STATUS_APPROVED:
            return Note(
                "request_downloading", say("Found: {name}", name=name), say("It's on its way."), "/requests",
                req.poster,
            ), askers  # fmt: skip
        if req.kind == KIND_SUBTITLES and req.status == STATUS_FAILED:
            # Bazarr looked and found nothing (or couldn't sync them).
            return Note(
                "subtitles_not_found", say("No subtitles yet: {name}", name=name), req.error, "/requests",
                req.poster,
            ), askers  # fmt: skip
        if req.kind == KIND_SUBTITLES and req.status == STATUS_AVAILABLE:
            from . import subtitles

            body = say("They're in. Pick them in your player's subtitles menu.")
            if subtitles.details(req).get("problem") == "sync":
                body = say("They're synced with the video now. Pick them in your player's subtitles menu.")
            return Note(
                "request_ready", say("Ready: {name}", name=name), body, "/requests", req.poster
            ), askers
        if req.status == STATUS_AVAILABLE:
            body = READY[_ready_words(req)]
            return Note(
                "request_ready", say("Ready: {name}", name=name), body, "/requests", req.poster
            ), askers
        if req.status == STATUS_FREED:
            body = say("Nobody needed it any more, so an admin freed up its space on the server. "
                       "Ask for it again any time.")  # fmt: skip
            return Note(
                "request_freed", say("Freed up: {name}", name=name), body, "/requests", req.poster
            ), askers
    return None


def _batch_notes(event: str, reqs: list, db: Session) -> list[tuple[Note, list[User | None]]]:
    """One alert for many books asked for, approved or declined together."""
    from .books import batch_words

    if not reqs:
        return []
    first = reqs[0]
    label = batch_words(reqs)
    asker = _person(db, first.user_id)
    if event == "batch_created":
        if not any(r.status == STATUS_PENDING for r in reqs):
            return []
        body = say("{who} asked for them. They wait for your approval.", who=_name(asker))
        return [
            (
                Note(
                    "request_new", say("New requests: {label}", label=label), body, "/approvals", first.poster
                ),
                _managers(db, but=first.user_id),
            )
        ]
    notes = []
    failed = [r for r in reqs if r.status == STATUS_FAILED]
    if failed:
        title = (
            say("Couldn't send {label}", label=label)
            if len(failed) == len(reqs)
            else say("Couldn't send {count} of {label}", count=len(failed), label=label)
        )
        notes.append(
            (Note("request_failed", title, failed[0].error, "/approvals", first.poster), _managers(db))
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
                    say("Approved: {label}", label=label),
                    say("They're being looked for now."),
                    "/requests",
                    first.poster,
                ),
                list(told.values()),
            )
        )
    declined = [r for r in reqs if r.status == STATUS_DECLINED]
    if declined:
        body = declined[0].decline_reason or say("No reason was given.")
        notes.append(
            (
                Note(
                    "request_declined", say("Declined: {label}", label=label), body, "/requests", first.poster
                ),
                list(told.values()),
            )
        )
    return notes


def _request_data(db: Session, req, title: str | None = None) -> dict:
    return {
        "kind": req.kind,
        "media_title": title or req.title,
        "year": req.year,
        "status": req.status,
        "requested_by": str(_name(_person(db, req.user_id))),
        "request_id": req.id,
        "seasons": ", ".join(str(n) for n in req.season_list) if req.kind == KIND_TV else None,
        "episodes": str(episode_words(req.episode_map, req.missing_only))
        if req.kind == KIND_TV and req.episode_map
        else None,
        "reason": (_reason_of(req) or {}).get("label"),
        "tmdb_id": req.tmdb_id,
        "tvdb_id": req.tvdb_id,
    }


def _reason_of(req) -> dict | None:
    from .better import reason_of

    return reason_of(req) if getattr(req, "redo", False) else None


def _problem_data(db: Session, p) -> dict:
    return {
        "kind": p.kind,
        "media_title": p.title,
        "year": p.year,
        "status": p.status,
        "requested_by": str(_name(_person(db, p.user_id))),
        "problem_id": p.id,
        "tmdb_id": p.tmdb_id,
        "tvdb_id": p.tvdb_id,
    }


def on_event(db: Session, event: str, **ctx) -> None:
    s = get_settings(db)
    if event in ("request_created", "request_decided", "request_changed", "better_not_found"):
        found = _request_note(event, ctx, db)
        if found:
            found[0].data = _request_data(db, ctx["req"])
            notify(db, found[1], found[0], s)
        return
    if event in ("batch_created", "batch_decided"):
        from .books import batch_label

        reqs = ctx["reqs"]
        for note, people in _batch_notes(event, reqs, db):
            note.data = _request_data(db, reqs[0], batch_label(reqs))
            notify(db, people, note, s)
        return
    if event == "free_up_asked":
        from .freeing import label_words as label

        row, user = ctx["free_up"], ctx["user"]
        if row.reason == "along":
            body = say("{who} finished it on Watch as you go. Nothing is removed until you approve it on Ready to "
                       "free up.", who=_name(user))  # fmt: skip
        else:
            body = say("{who} says it can go. Nothing is removed until you approve it on Ready to free up.",
                       who=_name(user))  # fmt: skip
        notify(db, _admins(db, but=user.id), Note("free_up_asked", say("No longer needed: {what}", what=label(row)),
                                                  body, "/free-up", row.poster), s)  # fmt: skip
        return
    if event in ("problem_reported", "problem_answered", "problem_progress"):
        from .better import is_quiet

        # A better copy's report: its request does the telling.
        if is_quiet(db, ctx["problem"]):
            return
    if event == "problem_reported":
        from .problems import type_label, where_said

        p = ctx["problem"]
        where = where_said(p)
        # type_label gives a word kept for translating (problems.LABELS).
        problem = say(type_label(p.type, p.kind))
        body = say("{who}: {problem}.", who=_name(_person(db, p.user_id)), problem=problem)
        if where:
            body = say(
                "{a} {b}", a=body, b=where if str(where).endswith((".", "!", "?")) else say("{w}.", w=where)
            )
        if p.note:
            body = say("{a} {b}", a=body, b=p.note)
        notify(
            db,
            _problem_handlers(db, but=p.user_id),
            Note("problem_new", say("Problem: {title}", title=p.title), body, "/problems", p.poster,
                 _problem_data(db, p)),
            s,
        )  # fmt: skip
    elif event == "problem_answered":
        p = ctx["problem"]
        if p.resolved_by_id == p.user_id:
            return
        if p.status == PROBLEM_WONTFIX:
            body = p.answer or say("An admin couldn't fix it.")
            note = Note(
                "problem_cant_fix", say("Can't fix: {title}", title=p.title), body, "/problems", p.poster
            )
        else:
            body = p.answer or say("An admin marked your report fixed.")
            note = Note("problem_fixed", say("Fixed: {title}", title=p.title), body, "/problems", p.poster)
        note.data = _problem_data(db, p)
        notify(db, [_person(db, p.user_id)], note, s)
    elif event == "problem_progress":
        p = ctx["problem"]
        if p.user_id is None or ctx.get("by") == p.user_id:
            return
        body = p.answer or say("An admin is working on your report.")
        notify(
            db,
            [_person(db, p.user_id)],
            Note("problem_progress", say("In progress: {title}", title=p.title), body, "/problems", p.poster,
                 _problem_data(db, p)),
            s,
        )  # fmt: skip


def test_alert(db: Session, user: User) -> dict:
    """Send a test alert to this person's inbox, and by email now if they
    turned email on. Says how each went."""
    s = get_settings(db)
    language = regional.for_user(db, user).language
    note = Note("test", say("Test alert"), say("If you can read this, alerts reach you here."), "/alerts")
    note = note.in_language(language)
    db.add(Alert(user_id=user.id, event=note.event, title=note.title, body=note.body, link=note.link))
    db.commit()
    out = {"inbox": tr("sent"), "email": "off", "push": "off", "browser": "off"}
    if user.email_alerts and user.email:
        try:
            subject = say("Requestarr: {title}", title=note.title).text(language)
            send_email(s, user.email, subject, alert_text(note, _full_link(s, note.link), language))
            out["email"] = tr("sent")
        except AlertError as e:
            if e.names_the_server and not user.can("settings"):
                # The mail server, its port and the sender address are for
                # those who set mail up, and the log.
                log.warning("Test email to profile %s not sent: %s", user.id, e)
                out["email"] = tr("The email didn't go out. An admin can see why in the log.")
            else:
                out["email"] = str(e)
    tokens = push.tokens_for(db, user)
    if tokens:
        try:
            sent = push.send(tokens, note.title, note.body, note.link)
            out["push"] = (
                tr("sent") if sent else tr("Expo didn't take it. Open the app on your phone and try again.")
            )
        except push.PushError as e:
            out["push"] = str(e)
    browsers = webpush.browsers_for(db, user)
    if browsers:
        who = webpush.contact(s.get("public_url"), s.get("smtp_from"))
        sent = webpush.send(browsers, webpush.key_raw(db), who, note.title, note.body, note.link)
        out["browser"] = (
            tr("sent")
            if sent
            else tr("The browser's push service didn't take it. Turn browser alerts off and on.")
        )
    return out


events.listen(on_event)
