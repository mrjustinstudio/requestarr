"""The "Copy diagnostics" report (STUDIO-GAPS.md, gap 7): plain text an admin
can paste into a problem report. It says how this server is doing and leaves
out names, addresses, keys and file paths. It's in English, like the log, so
whoever reads the report can.

Two layers keep those out (the same as The Vault's). The report's own lines
only ever hold counts, versions, times, sizes and yes/no. Every bit of text
that came from outside (a check's detail, a task's error, a log line) goes
through ``scrub``: the values this server knows are private (people's names
and emails, the data folder, every saved address, key, token and secret) are
replaced first, then anything that looks like an email, a web or network
address, a file path or a key.
"""

from __future__ import annotations

import json
import platform
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select

from .. import __version__, logbuffer, migrations
from ..config import settings
from ..db import SessionLocal
from ..models import (
    PROBLEM_OPEN,
    ROLE_ADMIN,
    Alert,
    AlertTarget,
    ArrServer,
    MediaLink,
    MediaRequest,
    Problem,
    RoutingRule,
    ServiceKey,
    Setting,
    User,
)
from . import backups, jobs, lifecycle, reach
from . import health as checkup
from .words import LANGUAGE

RECENT_PROBLEMS = 20
LINE_MAX = 300
# The most of a line the patterns below look at. Some take time that grows
# with the square of a line's length on odd text (a.a.a.…), and the server
# does nothing else meanwhile; only LINE_MAX letters are kept in the end.
SCRUB_MAX = 2000
# A "word" longer than this is left out whole: it's what costs the patterns
# most, and no use to anyone reading.
WORD_MAX = 200
_LONG_WORD = re.compile(r"\S{" + str(WORD_MAX + 1) + ",}")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_LINK = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://\S+")
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b")
# IPv6: one with "::", or with at least five colons (so a time like 12:34:56
# stays).
_IPV6 = re.compile(r"(?i)(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])")
# Folders may have spaces in them ("/volume1/My Movies/x.mkv"). So may the
# last part, when each word after a space starts with a capital, a digit, a
# bracket, "&" or "-" ("Gigabit Arcade", "The Matrix (1999).mkv"): a log line's
# own words after a path start small ("failed"). After a comma, only a capital
# or a bracket goes on ("Matrix, The (1999).mkv", not "x.db, 10.0.0.2"), and a
# path doesn't end in a comma, full stop, colon or semicolon.
_PART = r"[^\s'\"<>|\\/]"
_LAST = _PART + r"*(?:(?<![,;]) [A-Z0-9(\[&-]" + _PART + r"*|(?<=,) [A-Z(\[]" + _PART + r"*)*(?<![,.;:])"
_WIN_PATH = re.compile(
    r"(?<![\w])(?:[A-Za-z]:[\\/]|\\\\)(?:" + _PART + r"+(?: " + _PART + r"+)*[\\/])*" + _LAST
)
_POSIX_PATH = re.compile(r"(?<![\w.~])~?/(?:" + _PART + r"+(?: " + _PART + r"+)*/)+" + _LAST)
# Host names: ones ending in a well-known or home-network ending, or with at
# least three parts that don't end like a file name.
_TLDS = (
    "com|net|org|io|me|app|dev|info|biz|us|uk|de|ca|eu|xyz|cloud|site|online|tv|studio|"
    "fr|es|pt|br|it|nl|be|ch|at|ie|se|no|dk|fi|pl|cz|au|nz|jp|in|mx|ar|co|ai|"
    "local|lan|home|internal|arpa|localdomain|corp|box|test|example|invalid|localhost"
)
_FILE_ENDINGS = {
    "db", "log", "json", "py", "jpg", "jpeg", "png", "gif", "webp", "zip", "gz", "txt", "csv",
    "dat", "xml", "html", "js", "css", "bak", "tmp", "sqlite", "wal", "shm", "dll", "exe", "mkv",
    "mp4", "epub", "cbz", "m4b", "flac", "mp3",
}  # fmt: skip
_HOST_TLD = re.compile(r"(?i)\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:" + _TLDS + r")\b(?::\d{1,5})?")
_HOST_LONG = re.compile(r"(?i)\b(?:[a-z0-9-]+\.){2,}([a-z]{2,24})\b")
# A bare host and port ("nas:7878", "localhost:7979").
_HOST_PORT = re.compile(r"(?i)\b[a-z][a-z0-9-]{1,62}:\d{2,5}\b")
# The first-admin setup code (XXXX-XXXX-XXXX), which the log shows on purpose.
_SETUP_CODE = re.compile(r"\b[A-Z0-9]{4}(?:-[A-Z0-9]{4}){2,}\b")
# Long runs of letters, digits, dashes and underscores: keys, tokens (Plex's
# are 20), ids. Sign-in tokens (JWTs) and Expo's phone tokens by their shape.
_TOKEN = re.compile(r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{20,}\b")
_JWT = re.compile(r"\beyJ[\w-]*\.[\w-]+\.[\w-]*")
_EXPO = re.compile(r"Expo(?:nent)?PushToken\[[^\]]*\]")
# The apps' own names, and the names Requestarr gives servers by itself
# ("Radarr", "Sonarr 4K", "Radarr 2"): saved as names, but not private.
_PLAIN_NAME = re.compile(
    r"(?i)^(?:requestarr|radarr|sonarr|lidarr|bindarr|arcadarr|audiobookshelf|plex|jellyfin|emby|ombi|overseerr|"
    r"jellyseerr|seerr|tmdb|musicbrainz|listenbrainz|github)(?: 4k)?(?: \d+)?$"
)
# Settings whose values are addresses, keys or names (or hold them, as JSON).
_PRIVATE_SETTING = re.compile(
    r"(?i)url|host|key|token|secret|pass|user|from|mail|address|name|path|folder|header"
)


def _walk(value, out: set[str]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, str) and _PRIVATE_SETTING.search(str(k)):
                out.add(v)
            elif isinstance(v, list) and _PRIVATE_SETTING.search(str(k)):
                out.update(x for x in v if isinstance(x, str))
                _walk([x for x in v if not isinstance(x, str)], out)
            else:
                _walk(v, out)
    elif isinstance(value, list):
        for v in value:
            _walk(v, out)


def private_values() -> list[str]:
    """What this server knows is private, longest first."""
    values: set[str] = set()
    with SessionLocal() as db:
        for row in db.execute(select(User.username, User.display_name, User.email)):
            values.update(v for v in row if v)
        for row in db.execute(select(MediaLink.name, MediaLink.email)):
            values.update(v for v in row if v)
        for row in db.execute(
            select(
                ArrServer.name,
                ArrServer.url,
                ArrServer.api_key,
                ArrServer.root_folder,
                ArrServer.anime_root_folder,
            )
        ):
            values.update(v for v in row if v)
        values.update(v for v in db.scalars(select(RoutingRule.root_folder)) if v)
        for row in db.execute(select(AlertTarget.name, AlertTarget.url, AlertTarget.secret)):
            values.update(v for v in row if v)
        values.update(v for v in db.scalars(select(ServiceKey.name)) if v)
        for key, value in db.execute(select(Setting.key, Setting.value)):
            if not value:
                continue
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = None
            if isinstance(parsed, (dict, list)):
                _walk(parsed, values)
            elif _PRIVATE_SETTING.search(key):
                values.add(value)
        for app in reach.apps(db):
            values.update(v for v in (app["name"], app["url"], app["api_key"]) if v)
    # Folders by their whole path only: "data" alone is a word.
    for folder in (settings.data_dir, settings.db_path):
        if folder:
            values.update(p for p in (str(folder), str(Path(folder).resolve())) if "/" in p or "\\" in p)
    values.add(settings.url_base or "")
    hosts = set()
    for v in values:
        if "://" in v:
            host = re.sub(r"(?i)^[a-z][a-z0-9+.-]*://", "", v).split("/")[0]
            hosts.update((host, host.rsplit(":", 1)[0]))
    values |= hosts
    # Spaces squashed as scrub() squashes the line, so "Jane  Doe" still matches.
    kept = {
        " ".join(v.split()) for v in values if v and len(v.strip()) >= 3 and not _PLAIN_NAME.match(v.strip())
    }
    return sorted(kept, key=len, reverse=True)


def scrub(text: str | None, private: list[str] | None) -> str:
    """``text`` with names, addresses, keys and file paths taken out."""
    if not text:
        return ""
    if private is None:
        # The private list couldn't be read: no free text at all.
        return "[left out]"
    text = " ".join(str(text).split())
    # Keys first, on the whole line (three patterns that cost little): a
    # private value swapped out before them would end a key's match early
    # and leave the rest of the key showing.
    text = logbuffer.redact(text)
    # Then private values, on the whole line too (a plain search): a name of
    # several words can't be cut in half.
    folded = text.casefold()
    for value in private:
        if value.casefold() in folded:
            text = re.sub(r"(?i)(?<!\w)" + re.escape(value) + r"(?!\w)", "[private]", text)
    text = _LONG_WORD.sub("[long]", text)
    if len(text) > SCRUB_MAX:
        # Then cut, less the word the cut goes through: half a key or an
        # address might not look like one to the patterns.
        text = text[: SCRUB_MAX + 1].rsplit(" ", 1)[0] if " " in text[:SCRUB_MAX] else ""
        text += " …"
    text = _JWT.sub("[key]", text)
    text = _EXPO.sub("[key]", text)
    text = _LINK.sub("[link]", text)
    text = _EMAIL.sub("[email]", text)
    text = _WIN_PATH.sub("[path]", text)
    text = _POSIX_PATH.sub("[path]", text)
    text = _IPV4.sub("[address]", text)
    text = _IPV6.sub(
        lambda m: "[address]" if "::" in m.group(0) or m.group(0).count(":") >= 5 else m.group(0), text
    )
    text = _HOST_TLD.sub("[address]", text)
    # Not a file name ("requestarr.db") or a Python class ("sqlalchemy.exc.OperationalError").
    text = _HOST_LONG.sub(
        lambda m: (
            m.group(0)
            if m.group(1).lower() in _FILE_ENDINGS or m.group(1) != m.group(1).lower()
            else "[address]"
        ),
        text,
    )
    text = _HOST_PORT.sub("[address]", text)
    text = _SETUP_CODE.sub("[key]", text)
    text = _TOKEN.sub("[key]", text)
    return text[:LINE_MAX]


def _size(n: int | None) -> str:
    n = n or 0
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _many(n: int, one: str, more: str | None = None) -> str:
    return f"{n} {one if n == 1 else more or one + 's'}"


def _when(iso: str | None) -> str:
    if not iso:
        return "never"
    try:
        stamp = datetime.fromisoformat(iso)
    except ValueError:
        return "unknown"
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _counts() -> dict:
    with SessionLocal() as db:

        def count(model, *where) -> int:
            return db.scalar(select(func.count()).select_from(model).where(*where)) or 0

        by_status = dict(
            db.execute(select(MediaRequest.status, func.count()).group_by(MediaRequest.status)).all()
        )
        by_kind = dict(db.execute(select(MediaRequest.kind, func.count()).group_by(MediaRequest.kind)).all())
        schema = migrations.current_version(db.connection())
        return {
            "schema": schema,
            "users": count(User),
            "admins": count(User, User.role == ROLE_ADMIN),
            "requests": sum(by_status.values()),
            "by_status": by_status,
            "by_kind": by_kind,
            "open_problems": count(Problem, Problem.status == PROBLEM_OPEN),
            "problems": count(Problem),
            "alerts": count(Alert),
            "linked": count(MediaLink),
            "keys": count(ServiceKey),
            "alert_apps": count(AlertTarget),
            "servers": dict(
                db.execute(select(ArrServer.service, func.count()).group_by(ArrServer.service)).all()
            ),
        }


def _counted(c: dict | None) -> list[str]:
    if c is None:
        return ["Counts: couldn't be read (the database didn't answer)"]
    return [
        "Counts: "
        + ", ".join(
            (
                f"{_many(c['users'], 'user')} ({_many(c['admins'], 'admin')})",
                _many(c["requests"], "request"),
                f"{_many(c['problems'], 'problem report')} ({c['open_problems']} open)",
                _many(c["alerts"], "alert"),
                _many(c["linked"], "linked media account"),
                _many(c["keys"], "API key"),
                _many(c["alert_apps"], "alert app"),
            )
        ),
        "Requests by status: " + (", ".join(f"{k} {v}" for k, v in sorted(c["by_status"].items())) or "none"),
        "Requests by kind: " + (", ".join(f"{k} {v}" for k, v in sorted(c["by_kind"].items())) or "none"),
        "Servers set up: " + (", ".join(f"{k} {v}" for k, v in sorted(c["servers"].items())) or "none"),
    ]


def _section(title: str, make) -> list[str]:
    """One part of the report; a part that can't be made says so (with the
    kind of error only), and the rest still comes."""
    try:
        return [title, *make()]
    except Exception as e:
        return [title, f"  couldn't be read ({type(e).__name__})"]


def _report(private: list[str] | None) -> str:
    try:
        c = _counts()
    except Exception:
        c = None
    db_path = settings.db_path
    database = 0
    for end in ("", "-wal"):
        try:
            database += db_path.with_name(db_path.name + end).stat().st_size
        except OSError:
            pass
    try:
        free = _size(shutil.disk_usage(settings.data_dir).free)
    except OSError:
        free = "unknown"
    try:
        newest = backups.latest()
    except Exception:
        newest = None
    lines = [
        f"Requestarr diagnostics, made {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}",
        "Names, addresses, keys and file paths are left out.",
        "",
        f"Version: {__version__} (database schema {c['schema'] if c else 'unknown'})",
        f"Runtime: Python {platform.python_version()} on {platform.system() or 'an unknown system'}"
        + (", in a container" if lifecycle.in_container() else ""),
        f"Started: {_when(checkup.STARTED_AT.isoformat())}",
        f"Served under a sub-path: {'yes' if settings.url_base else 'no'}",
        f"Sizes: database {_size(database)}, free space {free}",
        f"Newest backup: {_when(newest['made_at']) if newest else 'none'}",
        *_counted(c),
    ]
    if private is None:
        lines.append(
            "Free text (check details, task errors, log lines) is left out: the private list couldn't be read."
        )

    def checks() -> list[str]:
        out = []
        for check in checkup.checks(deep=False):
            state = "OK" if check["ok"] else "Problem"
            out.append(f"  {state}: {scrub(check['name'], private)}: {scrub(check['detail'], private)}")
        return out

    def tasks() -> list[str]:
        out = []
        for job in jobs.listing():
            parts = ["on" if job["on"] else "off"]
            if job["running"]:
                parts.append("running now")
            if job["last_end"]:
                result = (
                    "went well"
                    if job["last_ok"]
                    else f"failed: {scrub(job['last_error'], private) or 'no reason given'}"
                )
                parts.append(f"last {_when(job['last_end'])} {result}")
            else:
                parts.append("not run yet")
            if job["next_at"]:
                parts.append(f"next {_when(job['next_at'])}")
            out.append(f"  {job['key']}: {', '.join(parts)}")
        return out

    def warnings() -> list[str]:
        problems = logbuffer.buffer.query(level="WARNING", limit=RECENT_PROBLEMS)
        if not problems:
            return ["  none"]
        out = []
        for e in problems:
            first = (e["exception"] or "").strip().splitlines()[-1:] if e["exception"] else []
            extra = f" ({scrub(first[0], private)})" if first else ""
            out.append(
                f"  {_when(e['time'])} {e['level']} {e['logger']}: {scrub(e['message'], private)}{extra}"
            )
        return out

    lines += ["", *_section("Checks:", checks)]
    lines += ["", *_section("Tasks:", tasks)]
    lines += ["", *_section(f"Recent warnings and errors (newest first, up to {RECENT_PROBLEMS}):", warnings)]
    return "\n".join(lines) + "\n"


def report() -> str:
    """The report, in English whoever asks for it."""
    token = LANGUAGE.set(None)
    try:
        try:
            private = private_values()
        except Exception:
            private = None
        return _report(private)
    finally:
        LANGUAGE.reset(token)
