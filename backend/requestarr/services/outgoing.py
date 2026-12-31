"""Alerts that leave Requestarr for a Discord channel, a Telegram chat, Slack
(or Mattermost), an ntfy topic, Pushover, Gotify, Pushbullet or any address
that takes JSON (Settings > Webhooks).

- An admin adds a target and ticks the alerts it gets. Each alert goes to
  each target once, whoever else hears about it, so a family Discord channel
  gets "Ready: Dune" once, not once per person who asked.
- A target gets the same alerts people do (services/alerts.py): an admin
  approving their own request, for example, makes no "Approved" alert.
- Webhooks send JSON the admin writes, with {{placeholders}} filled in. The
  values are put in as JSON strings, so a placeholder goes inside quotes.
- Sending happens on the alerts' background thread. Each target remembers
  its last send and why it failed, for Settings.
- The address and secret never go back to the website whole: a Discord
  address is its password, and webhook addresses often hold one too.
- What "address" means depends on the kind: a web address for Discord,
  Slack, ntfy, Gotify and webhooks; a chat for Telegram; a user key for
  Pushover; an optional channel for Pushbullet. Telegram, Pushover, Gotify
  and Pushbullet also need their token, kept as the secret.
"""

from __future__ import annotations

import html
import json
import logging
import re
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    TARGET_DISCORD,
    TARGET_GOTIFY,
    TARGET_KINDS,
    TARGET_NTFY,
    TARGET_PUSHBULLET,
    TARGET_PUSHOVER,
    TARGET_SLACK,
    TARGET_TELEGRAM,
    TARGET_WEBHOOK,
    AlertTarget,
    utcnow,
)
from . import regional
from .words import Words, english, keep, now, say, tr

log = logging.getLogger(__name__)

TIMEOUT = 15
NAME = "Requestarr"
AMBER = 0xF59E0B
# Tests swap in a fake web.
TRANSPORT: httpx.BaseTransport | None = None

# What a target can get, in words for whoever runs Requestarr.
# (They stay English in the footers sent out: LABEL, values_for.)
EVENTS: dict[str, str] = {
    "request_new": keep("A new request waits for approval"),
    "request_approved": keep("A request was approved"),
    "request_declined": keep("A request was declined"),
    "request_downloading": keep("A request was found and is on its way"),
    "request_ready": keep("A request is ready"),
    "request_failed": keep("A request couldn't be sent, or was removed from Radarr or Sonarr"),
    "problem_new": keep("Someone reported a problem"),
    "problem_fixed": keep("A problem report is in progress, fixed or can't be fixed"),
    "better_new": keep("Someone asked for a better copy"),
    "better_ready": keep("A better copy is ready, or none was found yet"),
    "free_up_asked": keep("Someone says a movie or show is no longer needed"),
    "request_freed": keep("A request was freed up from the server"),
}
# Alerts that count as another one here (as on My account).
SAME_AS = {
    "problem_progress": "problem_fixed",
    "problem_cant_fix": "problem_fixed",
    "request_removed": "request_failed",
    "better_not_found": "better_ready",
    "subtitles_not_found": "request_ready",
}
# The words in a target's footer for each alert.
LABEL = {**EVENTS, "test": "Test alert"}

PLACEHOLDERS: dict[str, str] = {
    "event": keep("Which alert, like request_ready"),
    "event_label": keep("That alert in words"),
    "subject": keep("The alert's first line, like Ready: Dune (2021)"),
    "message": keep("The rest of the alert"),
    "link": keep("The Requestarr page it's about (needs the website address on Settings > Email)"),
    "image": keep("The poster's address, when there is one"),
    "kind": keep("movie, tv, book, game, comic, music, manga, magazine, podcast, youtube or subtitles"),
    "media_title": keep("The title"),
    "year": keep("The year"),
    "status": keep("Where the request is: pending, approved, downloading, available..."),
    "requested_by": keep("Who asked for it, or who reported the problem"),
    "request_id": keep("The request's number"),
    "problem_id": keep("The problem report's number"),
    "seasons": keep("The seasons asked for, like 1, 2"),
    "episodes": keep("Episodes asked for one by one, like S2: E3, E5"),
    "reason": keep("For a better copy: what's wrong with the one there"),
    "tmdb_id": keep("TMDB's number for it"),
    "tvdb_id": keep("TVDB's number for it"),
    "time": keep("When it happened (ISO 8601, UTC)"),
}
PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")

DEFAULT_TEMPLATE = """{
  "event": "{{event}}",
  "subject": "{{subject}}",
  "message": "{{message}}",
  "link": "{{link}}",
  "image": "{{image}}",
  "media": {
    "kind": "{{kind}}",
    "title": "{{media_title}}",
    "year": "{{year}}",
    "status": "{{status}}"
  },
  "requested_by": "{{requested_by}}"
}"""

SAMPLE = {
    "event": "request_ready",
    "event_label": LABEL["request_ready"],
    "subject": "Ready: Dune (2021)",
    "message": "It's ready to watch.",
    "link": "https://requests.example.com/requests",
    "image": "https://image.tmdb.org/t/p/w342/example.jpg",
    "kind": "movie",
    "media_title": "Dune",
    "year": "2021",
    "status": "available",
    "requested_by": "Sam",
    "request_id": "12",
    "tmdb_id": "438631",
    "time": "2026-12-27T20:00:00+00:00",
}

DISCORD_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
TELEGRAM_API = "https://api.telegram.org"
PUSHOVER_API = "https://api.pushover.net/1/messages.json"
PUSHBULLET_API = "https://api.pushbullet.com/v2/pushes"
# Kinds whose address is a web address.
URL_KINDS = {TARGET_DISCORD, TARGET_NTFY, TARGET_WEBHOOK, TARGET_SLACK, TARGET_GOTIFY}
# Kinds whose token goes to the address typed with it (the others' go to
# their own fixed service). A saved token never follows a new address.
TOKEN_FOLLOWS_ADDRESS = frozenset({TARGET_GOTIFY, TARGET_NTFY, TARGET_WEBHOOK})


def keeps_token_for(kind: str, saved_url: str | None, new_url: str, saved_secret: str | None) -> None:
    """A TargetProblem when the saved token would go to an address it
    wasn't typed for: the person types it again (like the email password
    and the API keys)."""
    if saved_secret and kind in TOKEN_FOLLOWS_ADDRESS and new_url != saved_url:
        raise TargetProblem(
            tr(
                "Type the token again: the address changed, and the saved token only goes to the address it was typed for."
            )
        )


# Kinds that can't send without their token (the secret).
NEEDS_SECRET = {
    TARGET_TELEGRAM: keep("Paste the bot's token from BotFather, like 123456789:AA…."),
    TARGET_PUSHOVER: keep("Paste the application's API token from pushover.net."),
    TARGET_GOTIFY: keep("Paste the application's token from Gotify's Apps page."),
    TARGET_PUSHBULLET: keep("Paste the access token from Pushbullet's Settings, Account."),
}
# A token of the wrong shape: one sentence for each kind.
BAD_SECRET = {
    TARGET_TELEGRAM: keep(
        "That doesn't look like a Telegram token. Paste the bot's token from BotFather, like 123456789:AA…."
    ),
    TARGET_PUSHOVER: keep(
        "That doesn't look like a Pushover token. Paste the application's API token from pushover.net."
    ),
    TARGET_GOTIFY: keep(
        "That doesn't look like a Gotify token. Paste the application's token from Gotify's Apps page."
    ),
    TARGET_PUSHBULLET: keep(
        "That doesn't look like a Pushbullet token. Paste the access token from Pushbullet's Settings, Account."
    ),
}
SECRET_SHAPE = {
    TARGET_TELEGRAM: re.compile(r"^\d{3,15}:[A-Za-z0-9_-]{30,64}$"),
    TARGET_PUSHOVER: re.compile(r"^[A-Za-z0-9]{30}$"),
    TARGET_GOTIFY: re.compile(r"^[A-Za-z0-9._-]{8,128}$"),
    TARGET_PUSHBULLET: re.compile(r"^[A-Za-z0-9._-]{16,128}$"),
}
TELEGRAM_CHAT = re.compile(r"^(-?\d{1,20}|@[A-Za-z][A-Za-z0-9_]{4,31})$")
PUSHOVER_USER = re.compile(r"^[A-Za-z0-9]{30}$")
PUSHBULLET_CHANNEL = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class TargetProblem(Exception):
    def __init__(self, message: Words | str, status_code: int = 422):
        super().__init__(now(message))
        self.words = message
        self.status_code = status_code

    def __str__(self) -> str:
        return now(self.words)


# --- checking what an admin typed --------------------------------------------------


def check_url(kind: str, url: str) -> str:
    """The target's address, checked for its kind."""
    url = (url or "").strip()
    if kind == TARGET_TELEGRAM:
        if not TELEGRAM_CHAT.match(url):
            raise TargetProblem(
                tr(
                    "Type the chat's ID, like -1001234567890, or a public channel's name, like @family_requests."
                )
            )
        return url
    if kind == TARGET_PUSHOVER:
        if not PUSHOVER_USER.match(url):
            raise TargetProblem(
                tr("Type your user key (or a group key) from pushover.net: 30 letters and numbers.")
            )
        return url
    if kind == TARGET_PUSHBULLET:
        if url and not PUSHBULLET_CHANNEL.match(url):
            raise TargetProblem(
                tr("A channel's tag is letters, numbers, - and _. Leave it empty for your own devices.")
            )
        return url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise TargetProblem(tr("Type the whole address, starting with https://."))
    if len(url) > 1000:
        raise TargetProblem(tr("That address is too long."))
    if kind == TARGET_DISCORD:
        if (
            parts.scheme != "https"
            or parts.hostname not in DISCORD_HOSTS
            or not parts.path.startswith("/api/webhooks/")
        ):
            raise TargetProblem(
                tr(
                    "That isn't a Discord webhook address. In Discord: Server Settings, Integrations, Webhooks, Copy Webhook URL. It starts with https://discord.com/api/webhooks/."
                )
            )
    if kind == TARGET_NTFY and not _ntfy_topic(url):
        raise TargetProblem(tr("Put the topic at the end of the address, like https://ntfy.sh/my-requests."))
    if kind == TARGET_SLACK and parts.scheme != "https":
        raise TargetProblem(tr("Slack and Mattermost webhook addresses start with https://."))
    if (
        kind == TARGET_SLACK
        and parts.hostname == "hooks.slack.com"
        and not parts.path.startswith("/services/")
    ):
        raise TargetProblem(
            tr("That isn't a Slack webhook address. It starts with https://hooks.slack.com/services/.")
        )
    return url


def check_secret(kind: str, secret: str | None) -> str | None:
    """The token, checked for its kind. None: no secret."""
    secret = (secret or "").strip() or None
    if kind in NEEDS_SECRET and not secret:
        raise TargetProblem(tr(NEEDS_SECRET[kind]))
    shape = SECRET_SHAPE.get(kind)
    if secret and shape and not shape.match(secret):
        raise TargetProblem(tr(BAD_SECRET[kind]))
    return secret


def render(template: str, values: dict) -> str:
    """The template with each {{placeholder}} filled in, JSON-escaped.
    Unknown placeholders become empty."""

    def fill(m: re.Match) -> str:
        value = values.get(m.group(1))
        return json.dumps("" if value is None else str(value))[1:-1]

    return PLACEHOLDER.sub(fill, template)


def check_template(template: str | None) -> str:
    template = (template or "").strip() or DEFAULT_TEMPLATE
    if len(template) > 20000:
        raise TargetProblem(tr("That JSON is too long (20,000 characters at most)."))
    unknown = sorted({m.group(1) for m in PLACEHOLDER.finditer(template)} - set(PLACEHOLDERS))
    if unknown:
        raise TargetProblem(
            tr("There's no placeholder called {placeholder}.", placeholder="{{" + unknown[0] + "}}")
        )
    try:
        json.loads(render(template, SAMPLE))
    except json.JSONDecodeError as e:
        raise TargetProblem(
            tr(
                "That isn't valid JSON (line {line}, column {column}: {error}). Put each placeholder inside quotes.",
                line=e.lineno,
                column=e.colno,
                error=e.msg,
            )
        ) from e
    return template


def check_events(events: list[str] | None) -> str:
    chosen = [e for e in EVENTS if e in set(events or [])]
    if not chosen:
        raise TargetProblem(tr("Tick at least one alert to send."))
    return ",".join(chosen)


def check_name(name: str | None) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise TargetProblem(tr("Give it a name, like Family Discord."))
    return name[:64]


def address_hint(kind: str, url: str) -> str:
    """Enough of the address to tell targets apart, and no secret part."""
    if kind == TARGET_TELEGRAM:
        return tr("chat {name}", name=url) if url.startswith("@") else tr("chat …{end}", end=url[-4:])
    if kind == TARGET_PUSHOVER:
        return tr("user key …{end}", end=url[-4:])
    if kind == TARGET_PUSHBULLET:
        return tr("channel {name}", name=url) if url else tr("your devices")
    return hint(url)


def hint(url: str) -> str:
    """Enough of a web address to tell targets apart, and no secret part."""
    parts = urlsplit(url)
    if parts.hostname is None:
        return ""
    port = f":{parts.port}" if parts.port else ""
    if (parts.path or "/") in ("", "/"):
        return f"{parts.scheme}://{parts.hostname}{port}"
    return f"{parts.scheme}://{parts.hostname}{port}/…"


def out(t: AlertTarget) -> dict:
    return {
        "id": t.id,
        "kind": t.kind,
        "name": t.name,
        "url_hint": address_hint(t.kind, t.url),
        "secret_set": bool(t.secret),
        "template": t.template if t.kind == TARGET_WEBHOOK else None,
        "events": t.event_list,
        "enabled": t.enabled,
        "last_sent_at": t.last_sent_at.isoformat() if t.last_sent_at else None,
        "last_ok": t.last_ok,
        "last_error": t.last_error,
    }


def choices() -> dict:
    return {
        "kinds": list(TARGET_KINDS),
        "events": [{"event": e, "label": tr(label)} for e, label in EVENTS.items()],
        "placeholders": [{"name": n, "about": tr(about)} for n, about in PLACEHOLDERS.items()],
        "default_template": DEFAULT_TEMPLATE,
    }


# --- sending -----------------------------------------------------------------------


def _ntfy_topic(url: str) -> tuple[str, str] | None:
    """(server address, topic) from an ntfy address like
    https://ntfy.sh/my-topic."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if "/" not in path:
        return None
    base, topic = path.rsplit("/", 1)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
        return None
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{parts.hostname}{port}{base}", topic


def _https(address: str | None) -> str:
    return address if address and address.startswith("https://") else ""


def payload(t: AlertTarget, values: dict) -> tuple[str, dict, bytes]:
    """(address, headers, body) for one send."""
    headers = {"User-Agent": NAME, "Content-Type": "application/json"}
    subject = values.get("subject") or NAME
    message = values.get("message") or ""
    link = _https(values.get("link")) or (values.get("link") or "")
    if t.kind == TARGET_DISCORD:
        embed: dict = {
            "title": subject[:256],
            "description": message[:4000],
            "color": AMBER,
            "footer": {"text": values.get("event_label") or NAME},
            "timestamp": values.get("time"),
        }
        if link.startswith(("http://", "https://")):
            embed["url"] = link
        if _https(values.get("image")):
            embed["thumbnail"] = {"url": values["image"]}
        body = {"username": NAME, "embeds": [embed], "allowed_mentions": {"parse": []}}
        # People who asked to be mentioned (My account), and only them.
        ids = [i for i in values.get("mentions") or [] if str(i).isdigit()]
        if ids:
            body["content"] = " ".join(f"<@{i}>" for i in ids)
            body["allowed_mentions"] = {"parse": [], "users": ids}
        return t.url, headers, json.dumps(body).encode()
    web = link if link.startswith(("http://", "https://")) else ""
    if t.kind == TARGET_TELEGRAM:
        text = f"<b>{html.escape(subject)}</b>"
        if message:
            text += f"\n{html.escape(message)}"
        if web:
            text += f'\n<a href="{html.escape(web)}">Open in Requestarr</a>'
        body = {
            "chat_id": t.url,
            "text": text[:4000],
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        return f"{TELEGRAM_API}/bot{t.secret or ''}/sendMessage", headers, json.dumps(body).encode()
    if t.kind == TARGET_PUSHOVER:
        body = {
            "token": t.secret or "",
            "user": t.url,
            "title": subject[:250],
            "message": (message or subject)[:1024],
        }
        if web:
            body |= {"url": web[:512], "url_title": "Open in Requestarr"}
        return PUSHOVER_API, headers, json.dumps(body).encode()
    if t.kind == TARGET_GOTIFY:
        body = {"title": subject[:250], "message": message or subject, "priority": 5}
        if web:
            body["extras"] = {"client::notification": {"click": {"url": web}}}
        headers["X-Gotify-Key"] = t.secret or ""
        return f"{t.url.rstrip('/')}/message", headers, json.dumps(body).encode()
    if t.kind == TARGET_SLACK:

        def esc(s: str) -> str:
            return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        text = f"*{esc(subject)}*"
        if message:
            text += f"\n{esc(message)}"
        if web:
            text += f"\n<{esc(web)}|Open in Requestarr>"
        body = {"text": text[:3000], "unfurl_links": False, "unfurl_media": False}
        return t.url, headers, json.dumps(body).encode()
    if t.kind == TARGET_PUSHBULLET:
        body = {"type": "link" if web else "note", "title": subject[:250], "body": message}
        if web:
            body["url"] = web
        if t.url:
            body["channel_tag"] = t.url
        headers["Access-Token"] = t.secret or ""
        return PUSHBULLET_API, headers, json.dumps(body).encode()
    if t.kind == TARGET_NTFY:
        base, topic = _ntfy_topic(t.url) or (t.url, "")
        body = {
            "topic": topic,
            "title": subject[:250],
            "message": (message or subject)[:4000],
            "tags": ["clapper"],
        }
        if link.startswith(("http://", "https://")):
            body["click"] = link
        if t.secret:
            headers["Authorization"] = _ntfy_auth(t.secret)
        return base, headers, json.dumps(body).encode()
    text = render(t.template or DEFAULT_TEMPLATE, values)
    json.loads(text)  # a broken template fails here, before anything is sent
    if t.secret:
        headers["Authorization"] = t.secret
    return t.url, headers, text.encode()


def _ntfy_auth(secret: str) -> str:
    import base64

    if ":" in secret and not secret.startswith("tk_"):
        return "Basic " + base64.b64encode(secret.encode()).decode()
    return f"Bearer {secret}"


WHO = {
    TARGET_DISCORD: "Discord",
    TARGET_NTFY: "ntfy",
    TARGET_WEBHOOK: keep("The webhook"),
    TARGET_TELEGRAM: "Telegram",
    TARGET_PUSHOVER: "Pushover",
    TARGET_GOTIFY: "Gotify",
    TARGET_SLACK: "Slack",
    TARGET_PUSHBULLET: "Pushbullet",
}


def deliver(t: AlertTarget, values: dict) -> None:
    """Send one alert to one target, or raise TargetProblem in plain words."""
    who = say(WHO.get(t.kind, "The webhook"))
    try:
        address, headers, body = payload(t, values)
    except json.JSONDecodeError as e:
        raise TargetProblem(say("The webhook's JSON broke with these values ({why}).", why=e.msg)) from e
    try:
        with httpx.Client(timeout=TIMEOUT, transport=TRANSPORT, follow_redirects=False) as client:
            r = client.post(address, content=body, headers=headers)
    except httpx.TimeoutException as e:
        raise TargetProblem(say("{who} didn't answer within {n} seconds.", who=who, n=TIMEOUT), 502) from e
    except httpx.HTTPError as e:
        raise TargetProblem(
            say("Can't reach {where} ({why}).", where=hint(address), why=e.__class__.__name__), 502
        ) from e
    if r.status_code >= 400:
        detail = " ".join(r.text.split())[:160]
        if r.status_code in (401, 403):
            raise TargetProblem(
                say(
                    "{who} turned it down ({status}): check the token or address.",
                    who=who,
                    status=r.status_code,
                ),
                502,
            )
        if r.status_code == 404 and t.kind == TARGET_TELEGRAM:
            raise TargetProblem(
                say("Telegram doesn't know that bot token (404). Copy it again from BotFather."), 502
            )
        if r.status_code == 404:
            raise TargetProblem(
                say("{who} says there's nothing at that address (404). Was it deleted?", who=who), 502
            )
        detail = _said(t.kind, r) or detail
        if detail:
            raise TargetProblem(
                say("{who} answered {status}: {detail}", who=who, status=r.status_code, detail=detail), 502
            )
        raise TargetProblem(say("{who} answered {status}.", who=who, status=r.status_code), 502)


def _said(kind: str, r: httpx.Response) -> str:
    """The service's own reason, in its words, when it gives one."""
    try:
        data = r.json()
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    if kind == TARGET_TELEGRAM:
        return str(data.get("description") or "")[:160]
    if kind == TARGET_PUSHOVER and isinstance(data.get("errors"), list):
        return "; ".join(str(e) for e in data["errors"])[:160]
    if kind in (TARGET_GOTIFY, TARGET_PUSHBULLET):
        error = data.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or "")[:160]
        return str(data.get("errorDescription") or error or "")[:160]
    return ""


def _record(target_id: int, error: str | None) -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        t = db.get(AlertTarget, target_id)
        if t is None:
            return
        t.last_sent_at = utcnow()
        t.last_ok = error is None
        t.last_error = error[:500] if error else None
        db.commit()


def _job(snapshot: AlertTarget, values: dict):
    def run() -> None:
        try:
            deliver(snapshot, values)
        except TargetProblem as e:
            log.warning("Alert not sent to %s (%s): %s", snapshot.name, snapshot.kind, e)
            _record(snapshot.id, str(e))
            return
        _record(snapshot.id, None)

    return run


def _copy(t: AlertTarget) -> AlertTarget:
    """A detached copy, since the job runs away from the database session."""
    return AlertTarget(
        id=t.id, kind=t.kind, name=t.name, url=t.url, secret=t.secret, template=t.template, events=t.events
    )


def jobs_for(db: Session, event: str, values: dict) -> list:
    """The admins' targets that want this alert (not people's own)."""
    wanted = SAME_AS.get(event, event)
    targets = db.scalars(
        select(AlertTarget)
        .where(AlertTarget.enabled.is_(True), AlertTarget.user_id.is_(None))
        .order_by(AlertTarget.id)
    )
    return [_job(_copy(t), values) for t in targets if wanted in t.event_list]


def job_for(t: AlertTarget, values: dict):
    """One send to one (detached) target, remembering how it went."""
    return _job(t, values)


def values_for(note, link: str | None, image: str | None) -> dict:
    data = dict(getattr(note, "data", None) or {})
    return {
        **{k: ("" if v is None else str(v)) for k, v in data.items()},
        "event": note.event,
        "event_label": LABEL.get(SAME_AS.get(note.event, note.event), note.event),
        "subject": note.title,
        "message": note.body or "",
        "link": link or "",
        "image": image or "",
        "time": utcnow().isoformat(timespec="seconds"),
    }


def test(db: Session, t: AlertTarget, link: str | None = None, record: bool = True) -> None:
    """Send a test alert to one target now, and (``record``) remember how it
    went. A target that isn't saved yet isn't recorded."""
    # Chat apps and webhooks get the server's language, like real alerts.
    language = regional.server_place(db).language
    values = {
        **SAMPLE,
        "event": "test",
        "event_label": LABEL["test"],
        "subject": say("Test alert from Requestarr").text(language),
        "message": say("If you can read this, {name} gets Requestarr's alerts.", name=t.name).text(language),
        "link": link or "",
        "time": utcnow().isoformat(timespec="seconds"),
    }
    try:
        deliver(t, values)
    except TargetProblem as e:
        if record:
            t.last_sent_at, t.last_ok, t.last_error = utcnow(), False, english(e)[:500]
            db.commit()
        raise
    if record:
        t.last_sent_at, t.last_ok, t.last_error = utcnow(), True, None
        db.commit()
