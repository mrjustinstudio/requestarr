"""Is there a newer Requestarr? Asked once a day, unless turned off.

- Requestarr asks GitHub for the releases of mrjustinstudio/requestarr
  (api.github.com, no sign-in). Nothing about this server, its people or its
  requests goes with it: GitHub only sees an ordinary visit, with
  "Requestarr" as the program's name.
- Pre-releases and drafts never count, and a version with a hyphen
  (1.0.0-beta.1) is skipped as well.
- Each release's notes are kept for System > Updates, which lists every
  version and marks the one this server runs.
- When the newest is newer than this one, admins see a small banner and a
  line on System > Status, with a link to System > Updates.
- When GitHub can't be reached, nothing is shown and nothing breaks: the
  last answer stays, the next day's check tries again, and System > Tasks
  says what went wrong.
- An admin can turn the check off on System > Updates (it's on to begin
  with).
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.orm import Session

from .. import __version__
from ..db import SessionLocal
from ..models import Setting

log = logging.getLogger(__name__)

URL = "https://api.github.com/repos/mrjustinstudio/requestarr/releases?per_page=30"
RELEASES = "https://github.com/mrjustinstudio/requestarr/releases"
# A release's notes are kept up to this many characters.
NOTES_MAX = 20_000
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "Requestarr"}
EVERY = timedelta(days=1)
# A restart doesn't ask again if the last check is this recent.
RECENT = timedelta(hours=20)

_ON_KEY = "update_check"
_LATEST_KEY = "update_latest"
# Kept apart so the banner's check (every admin page) stays small.
_RELEASES_KEY = "update_releases"
VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")

# Tests swap in a fake GitHub here.
TRANSPORT: httpx.BaseTransport | None = None

# One check at a time: the start-up task and Look now never save at once.
_checking = threading.Lock()


def parse(version: str | None) -> tuple[int, int, int] | None:
    """(major, minor, patch) for a plain release version, None otherwise
    (pre-releases, made-up tags). A local "+build" part is ignored."""
    m = VERSION.match((version or "").strip().split("+", 1)[0])
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def running() -> tuple[tuple[int, int, int] | None, bool]:
    """This server's version as numbers, and whether it's a pre-release
    (1.0.0-beta.1 is (1, 0, 0) before 1.0.0 itself)."""
    plain = (__version__ or "").strip().split("+", 1)[0]
    numbers, _, rest = plain.partition("-")
    return parse(numbers), bool(rest)


def _is_newer(theirs: tuple[int, int, int] | None) -> bool:
    mine, pre = running()
    if not (mine and theirs):
        return False
    return theirs > mine or (pre and theirs == mine)


def _is_this_one(theirs: tuple[int, int, int] | None) -> bool:
    mine, pre = running()
    return bool(mine and theirs == mine and not pre)


def is_on(db: Session) -> bool:
    row = db.get(Setting, _ON_KEY)
    return row is None or row.value != "0"


def set_on(db: Session, on: bool) -> None:
    row = db.get(Setting, _ON_KEY)
    value = "1" if on else "0"
    if row is None:
        db.add(Setting(key=_ON_KEY, value=value))
    else:
        row.value = value
    db.commit()


def _read(db: Session, key: str):
    row = db.get(Setting, key)
    try:
        return json.loads(row.value) if row and row.value else None
    except ValueError:
        return None


def _write(db: Session, key: str, data) -> None:
    row = db.get(Setting, key)
    value = json.dumps(data)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def _saved(db: Session) -> dict:
    data = _read(db, _LATEST_KEY)
    return data if isinstance(data, dict) else {}


def _releases(data) -> list[dict]:
    """Full releases only, newest version first, each as {version, url,
    published_at, notes}."""
    if not isinstance(data, list):
        raise ValueError("not a list of releases")
    found = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        tag = str(item.get("tag_name") or "")
        number = parse(tag)
        if item.get("prerelease") or item.get("draft") or "-" in tag or number is None or number in found:
            continue
        url = str(item.get("html_url") or "")
        if not url.startswith("https://github.com/"):
            url = RELEASES
        found[number] = {
            "version": tag.lstrip("v").split("+", 1)[0],
            "url": url,
            "published_at": item.get("published_at"),
            "notes": str(item.get("body") or "")[:NOTES_MAX],
        }
    return [found[n] for n in sorted(found, reverse=True)]


def _ask_github() -> list[dict]:
    """Every full release, newest first; empty when there are none yet.
    Raises httpx errors when GitHub can't be reached, ValueError when the
    answer isn't a list of releases."""
    with httpx.Client(timeout=10, headers=HEADERS, transport=TRANSPORT, follow_redirects=True) as client:
        r = client.get(URL)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    return _releases(r.json())


def check_now(force: bool = False) -> dict:
    """Ask GitHub (when on, and not asked recently unless ``force``) and
    return state()."""
    with _checking:
        return _check(force)


def _check(force: bool) -> dict:
    with SessionLocal() as db:
        if not is_on(db):
            return state(db)
        saved = _saved(db)
        last = saved.get("checked_at")
        # Right after an upgrade there's no list of releases yet: ask anyway.
        has_list = isinstance(_read(db, _RELEASES_KEY), list)
        if not force and last and has_list:
            try:
                if datetime.now(UTC) - datetime.fromisoformat(last) < RECENT:
                    return state(db)
            except ValueError:
                pass
    now = datetime.now(UTC).isoformat()
    try:
        releases = _ask_github()
    except (httpx.HTTPError, ValueError) as e:
        log.info("Couldn't check for a new Requestarr version (%s); trying again tomorrow", type(e).__name__)
        with SessionLocal() as db:
            # The last answer stays; Tasks shows when it was tried and why it failed.
            _write(db, _LATEST_KEY, {**_saved(db), "tried_at": now, "problem": type(e).__name__})
            db.commit()
            return state(db)
    latest = {k: v for k, v in releases[0].items() if k != "notes"} if releases else None
    with SessionLocal() as db:
        _write(db, _LATEST_KEY, {"latest": latest, "checked_at": now, "tried_at": now, "problem": None})
        _write(db, _RELEASES_KEY, releases)
        db.commit()
        out = state(db)
    if out["newer"]:
        log.info("Requestarr %s is out (this is %s)", out["latest"]["version"], __version__)
    return out


def state(db: Session) -> dict:
    """What the website shows: this version, the latest release, and whether
    it's newer."""
    saved = _saved(db)
    latest = saved.get("latest") if isinstance(saved.get("latest"), dict) else None
    theirs = parse(latest.get("version")) if latest else None
    on = is_on(db)
    return {
        "on": on,
        "current": __version__,
        "latest": latest,
        "newer": bool(on and _is_newer(theirs)),
        "checked_at": saved.get("checked_at"),
        "tried_at": saved.get("tried_at") or saved.get("checked_at"),
        "problem": saved.get("problem"),
    }


def history(db: Session) -> dict:
    """System > Updates: state() plus every full release, newest first,
    each marked as the one running here or newer. Empty while the check is
    off: nothing kept from before is shown as current."""
    out = state(db)
    kept = _read(db, _RELEASES_KEY) if out["on"] else None
    releases = []
    for r in kept if isinstance(kept, list) else []:
        if not isinstance(r, dict):
            continue
        theirs = parse(r.get("version"))
        releases.append({**r, "running": _is_this_one(theirs), "newer": _is_newer(theirs)})
    out["releases"] = releases
    out["page"] = RELEASES
    return out
