"""Is there a newer Requestarr? Asked once a day, unless turned off.

- Requestarr asks GitHub for the releases of mrjustinstudio/requestarr
  (api.github.com, no sign-in). Nothing about this server, its people or its
  requests goes with it: GitHub only sees an ordinary visit, with
  "Requestarr" as the program's name.
- A full release (1.0.0) is only ever offered full releases. A beta, or any
  test version with a hyphen in its tag (1.0.0-beta.1), is offered the next
  test version, or the full release if that's newer (1.0.0-beta.1, then
  1.0.0-beta.2, then 1.0.0). Drafts, and tags that aren't versions, never
  count.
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
# A release or a test version: 1.2.0, 1.2.0-beta.1, 1.2.0-rc.2 (semver).
# Releases are tagged vX.Y.Z-beta.N (RELEASE-PROCESS), which is also how
# __init__.py writes pip's 0.10.0b1, so a server finds its own tag.
TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$")

# Tests swap in a fake GitHub here.
TRANSPORT: httpx.BaseTransport | None = None

# One check at a time: the start-up task and Look now never save at once.
_checking = threading.Lock()


def order(version: str | None) -> tuple | None:
    """A key that sorts versions the way semver does, None for anything that
    isn't one: 1.0.0-beta.1 < 1.0.0-beta.2 < 1.0.0-rc.1 < 1.0.0 < 1.0.1. A
    test version's parts compare one by one, numbers as numbers and before
    words. A local "+build" part is ignored."""
    m = TAG.match((version or "").strip().split("+", 1)[0])
    if not m:
        return None
    numbers = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if m.group(4) is None:
        return (*numbers, 1, ())
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in m.group(4).split("."))
    return (*numbers, 0, parts)


def is_test(key: tuple | None) -> bool:
    """Whether an order() key is a test version (beta, rc...)."""
    return bool(key) and key[3] == 0


def running() -> tuple | None:
    """This server's version as an order() key."""
    return order(__version__)


def _is_newer(theirs: tuple | None) -> bool:
    mine = running()
    if not (mine and theirs):
        return False
    # Someone on a full release is never offered a test version.
    if is_test(theirs) and not is_test(mine):
        return False
    return theirs > mine


def _is_this_one(theirs: tuple | None) -> bool:
    mine = running()
    return bool(mine and theirs == mine)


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
    """Full releases and test versions, newest version first, each as
    {version, url, published_at, notes, prerelease}. A test version is one
    whose tag has a hyphen; a release GitHub calls a pre-release without one
    is left out, as is a draft."""
    if not isinstance(data, list):
        raise ValueError("not a list of releases")
    found = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        tag = str(item.get("tag_name") or "")
        number = order(tag)
        if item.get("draft") or number is None or number in found:
            continue
        if item.get("prerelease") and not is_test(number):
            continue
        url = str(item.get("html_url") or "")
        if not url.startswith("https://github.com/"):
            url = RELEASES
        found[number] = {
            "version": tag.lstrip("v").split("+", 1)[0],
            "url": url,
            "published_at": item.get("published_at"),
            "notes": str(item.get("body") or "")[:NOTES_MAX],
            "prerelease": is_test(number),
        }
    return [found[n] for n in sorted(found, reverse=True)]


def _ask_github() -> list[dict]:
    """Every release and test version, newest first; empty when there are
    none yet.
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
        # Right after an upgrade there's no list of releases yet, or one an
        # older Requestarr saved, without the newest test version
        # ("latest_any"): ask anyway.
        has_list = isinstance(_read(db, _RELEASES_KEY), list) and "latest_any" in saved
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

    def brief(r):
        return {k: v for k, v in r.items() if k != "notes"} if r else None

    # The newest full release, and the newest of all: state() picks the one
    # for this server, so an update from a beta to a release needs no check.
    latest = brief(next((r for r in releases if not r["prerelease"]), None))
    newest = brief(releases[0] if releases else None)
    with SessionLocal() as db:
        _write(
            db,
            _LATEST_KEY,
            {"latest": latest, "latest_any": newest, "checked_at": now, "tried_at": now, "problem": None},
        )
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
    newest = saved.get("latest_any") if isinstance(saved.get("latest_any"), dict) else None
    # A test version hears about the newest of all; a full release only
    # about full releases.
    if is_test(running()) and newest:
        latest = newest
    theirs = order(latest.get("version")) if latest else None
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
    """System > Updates: state() plus every release, newest first, each
    marked as the one running here or newer. Test versions are listed only
    on a test version. Empty while the check is off: nothing kept from before
    is shown as current."""
    out = state(db)
    kept = _read(db, _RELEASES_KEY) if out["on"] else None
    on_test = is_test(running())
    releases = []
    for r in kept if isinstance(kept, list) else []:
        if not isinstance(r, dict):
            continue
        theirs = order(r.get("version"))
        if theirs is None or (is_test(theirs) and not on_test):
            continue
        releases.append({**r, "running": _is_this_one(theirs), "newer": _is_newer(theirs)})
    out["releases"] = releases
    out["page"] = RELEASES
    return out
