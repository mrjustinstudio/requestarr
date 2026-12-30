"""System > Status's health checks, and the count on the sidebar's System
link (DESIGN-RULES.md, B4 and B1.3).

Each check is {key, name, ok, detail, fix}: ``fix`` names where it's put
right ("install" or "help" in the guide, or a page here), for the website's
"How to fix" link. The count is the checks that need a look, plus one when
a newer Requestarr is out. It's light enough for every page: only Status
asks SQLite to check the whole database.
"""

from __future__ import annotations

import logging
import platform
import shutil
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from .. import __version__, migrations
from ..config import settings
from ..db import SessionLocal
from . import backups, jobs, lifecycle, reach, updates
from .words import keep, tr

log = logging.getLogger(__name__)

STARTED_AT = datetime.now(UTC)
# Less free space than this in the data folder is a problem.
LOW_SPACE = 1024**3
# The newest backup may be this old while daily backups are on.
BACKUP_LATE = timedelta(days=2)
# A new server has this long to make its first daily backup.
FIRST_BACKUP = timedelta(hours=2)
# SQLite's whole check reads every page, so its answer is kept this long.
DEEP_EVERY = 10 * 60

_deep_lock = threading.Lock()
_deep: dict = {"at": None, "answer": None}


def _quick_check(db) -> str:
    """SQLite's own check of the whole database, at most every DEEP_EVERY
    seconds; a problem it found is asked again next time."""
    with _deep_lock:
        at = _deep["at"]
        if at is not None and time.monotonic() - at < DEEP_EVERY and _deep["answer"] == "ok":
            return "ok"
        answer = str(db.execute(text("PRAGMA quick_check")).scalar())
        _deep.update(at=time.monotonic(), answer=answer)
        return answer


def _check(
    key: str, name: str, ok: bool, detail: str, fix: str | None = None, since: str | None = None
) -> dict:
    out = {"key": key, "name": name, "ok": ok, "detail": detail, "fix": None if ok else fix}
    if since:
        # When it started (ISO time): the website says "Since 2:10 pm".
        out["since"] = since
    return out


def _database(deep: bool) -> dict:
    name = tr("Database")
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
            if deep:
                answer = _quick_check(db)
                if answer != "ok":
                    log.error("Health: SQLite's check of the database says %s", answer)
                    return _check(
                        "database",
                        name,
                        False,
                        tr("SQLite's check found a problem: {answer}", answer=str(answer)[:200]),
                        "help",
                    )
    except Exception as e:  # any failure is the answer
        log.error("Health: the database didn't answer: %s", e)
        return _check("database", name, False, tr("The database didn't answer."), "help")
    return _check(
        "database",
        name,
        True,
        tr("The database answers.")
        if not deep
        else tr("The database answers and SQLite's check found nothing wrong."),
    )


def _data_folder() -> dict:
    name = tr("Data folder")
    try:
        with tempfile.NamedTemporaryFile(dir=settings.data_dir, prefix=".write-check-"):
            pass
    except OSError as e:
        log.error("Health: can't write in the data folder: %s", e)
        return _check("data_folder", name, False, tr("Requestarr can't write in its data folder."), "install")
    return _check("data_folder", name, True, tr("Requestarr can write in its data folder."))


def _space() -> dict:
    name = tr("Free space")
    try:
        free = shutil.disk_usage(settings.data_dir).free
    except OSError:
        return _check("space", name, False, tr("Couldn't measure the free space."), "install")
    gb = f"{free / 1024**3:.1f}"
    if free < LOW_SPACE:
        return _check("space", name, False, tr("Only {gb} GB left in the data folder.", gb=gb), "install")
    return _check("space", name, True, tr("{gb} GB free in the data folder.", gb=gb))


def _made(backup: dict) -> datetime | None:
    """When a backup was made; a time without a zone is UTC."""
    try:
        made = datetime.fromisoformat(str(backup.get("made_at") or ""))
    except (TypeError, ValueError):
        return None
    return made if made.tzinfo else made.replace(tzinfo=UTC)


def _backups(now: datetime) -> dict:
    name = tr("Backups")
    with SessionLocal() as db:
        daily = backups.get_settings(db)["daily"]
    if not daily or not settings.timers_on:
        return _check("backups", name, True, tr("Daily backups are off."))
    # The newest time any good backup was made: an uploaded one keeps the
    # date it was made elsewhere, so the newest name isn't always it.
    made = max((m for b in backups.listing() if not b.get("broken") and (m := _made(b))), default=None)
    if made is None:
        if now - STARTED_AT < FIRST_BACKUP:
            return _check("backups", name, True, tr("The first daily backup is made soon after starting."))
        return _check("backups", name, False, tr("There's no backup yet."), "backup")
    age = now - made
    if age > BACKUP_LATE:
        return _check(
            "backups", name, False, tr("The newest backup is {days} days old.", days=age.days), "backup"
        )
    return _check("backups", name, True, tr("A backup was made in the last two days."))


def _tasks() -> dict:
    name = tr("Tasks")
    failed = [j for j in jobs.listing() if j["last_ok"] is False and not j["running"]]
    if failed:
        names = ", ".join(j["label"] for j in failed)
        return _check("tasks", name, False, tr("Last run failed: {names}.", names=names), "tasks")
    return _check("tasks", name, True, tr("Every task worked the last time it ran."))


# Why an app is down, in words (services/reach.py).
_WHY = {
    reach.UNREACHABLE: keep("Can't reach {name}."),
    reach.KEY: keep("{name} turned down the API key."),
    reach.ERROR: keep("{name} answered with an error."),
    reach.ADDRESS: keep("Something else answers at {name}'s address."),
}


def _app_name(app: dict) -> str:
    """A server's name, with its app's when the name doesn't say it:
    "Radarr 4K" stays, "Anime" is "Radarr (Anime)"."""
    name = app["name"] or ""
    label = {"radarr": "Radarr", "sonarr": "Sonarr", "lidarr": "Lidarr"}.get(app["app"], name)
    if not name or name.lower().startswith(label.lower()):
        return name or label
    return f"{label} ({name})"


def _connections(ask: bool) -> list[dict]:
    """A check for each set-up app that didn't answer, or one "Connected
    apps" check when every one did lately (none while some are still being
    asked, or none is set up). ``ask`` (System, Status): the ones without a
    fresh answer are asked in the background, shown at the next refresh.
    Without it (the sidebar count) only what's known counts, and a failure
    nobody has checked for a while doesn't."""
    try:
        with SessionLocal() as db:
            found = reach.apps(db)
    except Exception:  # the database check says why
        log.exception("Couldn't read the connected apps")
        return []
    if not found:
        return []
    if ask:
        reach.check_soon(found)
    out = []
    unknown = False
    for app in found:
        st = reach.state(app["app"], app["url"], app["tag"], stale=None if ask else reach.STALE)
        unknown = unknown or st["state"] == "unknown"
        if st["state"] != "down":
            continue
        name = _app_name(app)
        words = _WHY.get(st["why"], _WHY[reach.UNREACHABLE])
        out.append(
            _check(
                f"reach:{app['app']}:{app['id'] or 0}",
                name,
                False,
                tr(words, name=name),
                "connections",
                st["since"],
            )
        )
    if not out and not unknown:
        out.append(_check("reach", tr("Connected apps"), True, tr("Every connected app answered lately.")))
    return out


def checks(deep: bool = False) -> list[dict]:
    """Every check; ``deep`` also asks SQLite to check the whole database,
    and the connected apps without a fresh answer."""
    now = datetime.now(UTC)
    return [_database(deep), _data_folder(), _space(), _backups(now), _tasks(), *_connections(deep)]


def badge() -> dict:
    """The count on the sidebar's System link."""
    problems = sum(1 for c in checks() if not c["ok"])
    with SessionLocal() as db:
        update = updates.state(db)["newer"]
    return {"problems": problems, "update": update, "count": problems + (1 if update else 0)}


def about() -> dict:
    """System > Status's About card. Admins only: it names the data folder."""
    with SessionLocal() as db:
        schema = migrations.current_version(db.connection())
    return {
        "version": __version__,
        "schema_version": schema,
        "started_at": STARTED_AT.isoformat(),
        "runtime": tr(
            "Python {python} on {system}",
            python=platform.python_version(),
            system=platform.system() or tr("an unknown system"),
        ),
        "in_docker": lifecycle.in_container(),
        "data_dir": str(settings.data_dir),
        "url_base": settings.url_base or None,
    }
