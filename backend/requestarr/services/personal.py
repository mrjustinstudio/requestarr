"""Each person's own alert channels (My account): their Telegram chat,
Pushover, Pushbullet, an ntfy topic, or a mention in the server's Discord.

- They're kept with the admins' targets (AlertTarget) and marked with whose
  they are. They get that person's alerts only, the ones ticked for each,
  as email and phones do (the person's alert choices, not the admins').
- Only services at fixed addresses: Telegram, Pushover and Pushbullet's
  own, and the ntfy server an admin names (ntfy.sh to start). Nobody can
  make the server send to an address they typed, so a profile can't make it
  call into the home network. Gotify, Slack and webhooks stay with admins.
- Telegram uses the server's bot, which an admin sets up once on Settings,
  Webhooks; each person types their chat ID. Pushover uses the person's own
  application token when they give one, else the server's.
- A Discord mention isn't a channel: when the server's Discord gets an
  alert about this person, it mentions them (<@their id>).
- Admins never see anyone's tokens, and nobody else's channels. An admin
  can turn people's channels off for everyone (Settings, Webhooks).
"""

from __future__ import annotations

import logging
import re

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    TARGET_DISCORD,
    TARGET_NTFY,
    TARGET_PUSHBULLET,
    TARGET_PUSHOVER,
    TARGET_TELEGRAM,
    AlertTarget,
    Setting,
    User,
)
from ..saving import put_setting
from . import outgoing
from .outgoing import TargetProblem
from .words import keep, tr

log = logging.getLogger(__name__)

KINDS = (TARGET_TELEGRAM, TARGET_PUSHOVER, TARGET_PUSHBULLET, TARGET_NTFY, TARGET_DISCORD)
LABELS = {
    TARGET_TELEGRAM: "Telegram",
    TARGET_PUSHOVER: "Pushover",
    TARGET_PUSHBULLET: "Pushbullet",
    TARGET_NTFY: "ntfy",
    TARGET_DISCORD: keep("Mention me on Discord"),
}
MAX_PER_PERSON = 10
NTFY_DEFAULT = "https://ntfy.sh"
DISCORD_ID = re.compile(r"^\d{17,20}$")
NTFY_TOPIC = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SETTINGS = ("on", "telegram_token", "telegram_name", "pushover_token", "ntfy_server")
SECRETS = ("telegram_token", "pushover_token")


def _key(name: str) -> str:
    return f"personal_{name}"


# --- the admins' side -------------------------------------------------------------------


def get_settings(db: Session) -> dict:
    out: dict = {}
    for name in SETTINGS:
        row = db.get(Setting, _key(name))
        out[name] = row.value if row and row.value != "" else None
    out["on"] = out["on"] != "0"
    out["ntfy_server"] = out["ntfy_server"] or NTFY_DEFAULT
    return out


def public_settings(db: Session) -> dict:
    """For Settings, Webhooks: no token, only whether one is saved."""
    s = get_settings(db)
    return {
        "on": s["on"],
        "telegram_set": bool(s["telegram_token"]),
        "telegram_name": s["telegram_name"],
        "pushover_set": bool(s["pushover_token"]),
        "ntfy_server": s["ntfy_server"],
        "discord_ready": _discord_ready(db),
    }


def _put(db: Session, name: str, value: str | None) -> None:
    put_setting(db, _key(name), value or "")


def bot_name(token: str) -> str:
    """The Telegram bot's @name, which checks the token too."""
    try:
        with httpx.Client(timeout=outgoing.TIMEOUT, transport=outgoing.TRANSPORT) as client:
            r = client.get(f"{outgoing.TELEGRAM_API}/bot{token}/getMe")
    except httpx.HTTPError as e:
        raise TargetProblem(tr("Can't reach Telegram ({error}).", error=e.__class__.__name__), 502) from e
    if r.status_code in (401, 404):
        raise TargetProblem(tr("Telegram doesn't know that bot token. Copy it again from BotFather."))
    try:
        name = (r.json().get("result") or {}).get("username")
    except (ValueError, AttributeError):
        name = None
    if r.status_code >= 400 or not name:
        raise TargetProblem(tr("Telegram answered {status}.", status=r.status_code), 502)
    return f"@{name}"


def save_settings(
    db: Session,
    *,
    on: bool | None = None,
    telegram_token: str | None = None,
    pushover_token: str | None = None,
    ntfy_server: str | None = None,
) -> dict:
    """A token left as None keeps the saved one; "" removes it."""
    # Telegram is asked first: a setting saved holds the database until the
    # commit, and nobody else should wait on Telegram.
    if telegram_token is not None:
        token = outgoing.check_secret(TARGET_TELEGRAM, telegram_token) if telegram_token.strip() else None
        name = bot_name(token) if token else None
    if on is not None:
        _put(db, "on", "1" if on else "0")
    if telegram_token is not None:
        _put(db, "telegram_token", token)
        _put(db, "telegram_name", name)
    if pushover_token is not None:
        token = outgoing.check_secret(TARGET_PUSHOVER, pushover_token) if pushover_token.strip() else None
        _put(db, "pushover_token", token)
    if ntfy_server is not None:
        server = (ntfy_server.strip() or NTFY_DEFAULT).rstrip("/")
        if not server.startswith("https://") or outgoing.hint(server) != server:
            raise TargetProblem(tr("Type the ntfy server's address on its own, like https://ntfy.sh."))
        _put(db, "ntfy_server", server)
    db.commit()
    return public_settings(db)


def _discord_ready(db: Session) -> bool:
    """A mention needs a Discord channel an admin set up."""
    return bool(
        db.scalar(
            select(AlertTarget.id).where(
                AlertTarget.user_id.is_(None),
                AlertTarget.kind == TARGET_DISCORD,
                AlertTarget.enabled.is_(True),
            )
        )
    )


# --- each person's side ----------------------------------------------------------------


HELP = {
    TARGET_TELEGRAM: keep(
        "Start a chat with {bot} in Telegram and send it /start. Then message @userinfobot: it answers with your ID, a number like 123456789."
    ),
    TARGET_PUSHOVER: keep("Your user key is at the top of pushover.net after you sign in."),
    TARGET_PUSHBULLET: keep(
        "In Pushbullet: Settings, Account, Create Access Token. Alerts go to all your devices."
    ),
    TARGET_NTFY: keep(
        "Pick a long, odd topic name: anyone who knows it can read it. Subscribe to it in the ntfy app."
    ),
    TARGET_DISCORD: keep(
        "In Discord: Settings, Advanced, turn on Developer Mode; then right-click your name and Copy User ID. The server's Discord channel mentions you in your alerts."
    ),
}
# Telegram's, before the bot's name is known.
HELP_NO_BOT = keep(
    "Start a chat with the server's bot in Telegram and send it /start. Then message @userinfobot: it answers with your ID, a number like 123456789."
)


def kinds_for(db: Session) -> list[dict]:
    """The channels people can add right now, with how to set each up."""
    s = get_settings(db)
    if not s["on"]:
        return []
    out = []
    for kind in KINDS:
        if kind == TARGET_TELEGRAM and not s["telegram_token"]:
            continue
        if kind == TARGET_DISCORD and not _discord_ready(db):
            continue
        if kind == TARGET_TELEGRAM and not s["telegram_name"]:
            words = tr(HELP_NO_BOT)
        else:
            words = tr(HELP[kind], bot=s["telegram_name"])
        entry = {"kind": kind, "label": tr(LABELS[kind]), "help": words}
        if kind == TARGET_PUSHOVER:
            # Without the server's token, each person brings their own.
            entry["own_token"] = "needed" if not s["pushover_token"] else "optional"
        if kind == TARGET_NTFY:
            entry["server"] = s["ntfy_server"]
        out.append(entry)
    return out


def check(
    db: Session, user: User, kind: str, address: str | None, secret: str | None
) -> tuple[str, str | None]:
    """(address to keep, secret to keep) for a new channel, or TargetProblem."""
    allowed = {k["kind"]: k for k in kinds_for(db)}
    if kind not in allowed:
        raise TargetProblem(tr("That kind of alert isn't set up on this server."))
    address = (address or "").strip()
    secret = (secret or "").strip() or None
    if kind == TARGET_TELEGRAM:
        if not outgoing.TELEGRAM_CHAT.match(address):
            raise TargetProblem(tr("Type your Telegram ID, a number like 123456789."))
        return address, None
    if kind == TARGET_PUSHOVER:
        address = outgoing.check_url(TARGET_PUSHOVER, address)
        if secret or allowed[kind]["own_token"] == "needed":
            secret = outgoing.check_secret(TARGET_PUSHOVER, secret)
        return address, secret
    if kind == TARGET_PUSHBULLET:
        return "", outgoing.check_secret(TARGET_PUSHBULLET, secret)
    if kind == TARGET_NTFY:
        topic = address.rsplit("/", 1)[-1]
        if not NTFY_TOPIC.match(topic):
            raise TargetProblem(tr("A topic is letters, numbers, - and _, like sam-requests-7f3k."))
        return f"{allowed[kind]['server']}/{topic}", secret
    if not DISCORD_ID.match(address):
        raise TargetProblem(tr("A Discord user ID is a long number, like 123456789012345678."))
    return address, None


def check_events(user: User, events: list[str] | None) -> str:
    from .alerts import EVENTS, choices_for

    mine = {c["event"] for c in choices_for(user)}
    chosen = [e for e in EVENTS if e in set(events or []) and e in mine]
    if not chosen:
        raise TargetProblem(tr("Tick at least one alert to send."))
    return ",".join(chosen)


def mine(db: Session, user: User) -> list[AlertTarget]:
    return list(
        db.scalars(select(AlertTarget).where(AlertTarget.user_id == user.id).order_by(AlertTarget.id))
    )


def count(db: Session, user: User) -> int:
    return db.scalar(select(func.count()).select_from(AlertTarget).where(AlertTarget.user_id == user.id)) or 0


def hint(t: AlertTarget) -> str:
    if t.kind == TARGET_DISCORD:
        return tr("user …{end}", end=t.url[-4:])
    if t.kind == TARGET_TELEGRAM:
        return tr("ID …{end}", end=t.url[-4:])
    if t.kind == TARGET_NTFY:
        return outgoing.hint(t.url)
    return outgoing.address_hint(t.kind, t.url)


def out(t: AlertTarget) -> dict:
    return outgoing.out(t) | {"url_hint": hint(t), "label": tr(LABELS.get(t.kind, t.kind))}


def ready_copy(db: Session, t: AlertTarget) -> AlertTarget:
    """A detached copy to send with, with the server's token where the
    person has none (the job runs away from the database session)."""
    s = get_settings(db)
    copy = outgoing._copy(t)
    if t.kind == TARGET_TELEGRAM:
        copy.secret = s["telegram_token"]
    elif t.kind == TARGET_PUSHOVER and not t.secret:
        copy.secret = s["pushover_token"]
    return copy


def sendable(db: Session, user: User, choice: str) -> list[AlertTarget]:
    """This person's channels that send this alert now (not Discord
    mentions, which ride on the server's Discord)."""
    s = get_settings(db)
    if not s["on"]:
        return []
    out = []
    for t in mine(db, user):
        if not t.enabled or t.kind == TARGET_DISCORD or choice not in t.event_list:
            continue
        if t.kind == TARGET_TELEGRAM and not s["telegram_token"]:
            continue
        if t.kind == TARGET_PUSHOVER and not (t.secret or s["pushover_token"]):
            continue
        out.append(ready_copy(db, t))
    return out


def mentions(db: Session, users: list[User], choice: str) -> list[str]:
    """Discord IDs to mention for this alert, of the people it's for."""
    if not users or not get_settings(db)["on"]:
        return []
    rows = db.scalars(
        select(AlertTarget).where(
            AlertTarget.user_id.in_([u.id for u in users]),
            AlertTarget.kind == TARGET_DISCORD,
            AlertTarget.enabled.is_(True),
        )
    )
    return sorted({t.url for t in rows if choice in t.event_list and DISCORD_ID.match(t.url)})
