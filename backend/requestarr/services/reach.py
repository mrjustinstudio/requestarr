"""Whether each connected app answered lately (DESIGN-RULES A3.6).

Calls to Radarr, Sonarr, Lidarr, Bindarr or Arcadarr say here how they went
(services/arr.py): the ones Requestarr makes anyway count, so a busy app
needs no extra asking. Settings, Connections shows a green Connected pill
only after a good answer in the last FRESH seconds, and asks the app first
when the last one is older. A failure keeps the time it started, for
"Can't reach Radarr since 2:10 PM", until the app answers again.

Each record is for an app, an address and a fingerprint of the key (a short
hash, kept in memory only), so a Test with another key in an edit window
never changes the saved card's pill. In memory only: after a restart every
app is asked again.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

log = logging.getLogger(__name__)

# A good answer counts as Connected this long.
FRESH = 5 * 60
# An app that failed is asked again at most this often (the Connections
# page asks each minute, and the last ask can take a few seconds).
RETRY = 45
# A failure nobody has checked for this long no longer counts on the
# sidebar's System number: the app may well be back.
STALE = 15 * 60
# Records kept at most (typed ones that were tested and never saved, too).
KEEP = 200
# System, Status asks in the background (tests ask at once).
BACKGROUND = True

# Why an app didn't answer: the website has the words for each.
UNREACHABLE = "unreachable"  # refused, no route, timed out
KEY = "key"  # answered 401: the API key is wrong
ERROR = "error"  # answered with a server error (5xx)
ADDRESS = "address"  # something else answered: a redirect, a login page, a web page

_lock = threading.Lock()
# (app, address, key fingerprint) -> {"ok_at", "asked_at" (monotonic),
# "down_since" (UTC), "why"}
_seen: dict[tuple[str, str, str], dict] = {}
# Being asked right now (so two pages don't ask the same app twice): set
# when the answer is in.
_asking: dict[tuple[str, str, str], threading.Event] = {}
# How long a page waits for an ask another page started (a ping takes 9
# seconds at most: 3 to connect, 6 for the answer).
WAIT = 10.0


def _now() -> float:
    return time.monotonic()


def tag(api_key: str | None) -> str:
    """A key's fingerprint for these records: never the key itself."""
    # Reviewed: not password storage. A short fingerprint that tells whether the
    # key that failed is still the saved one, kept with the reach records; the
    # key itself is never kept there, and nobody signs in with it.
    # codeql[py/weak-sensitive-data-hashing]
    return hashlib.blake2s((api_key or "").encode(), digest_size=8).hexdigest()


def _key(app: str, url: str, key_tag: str) -> tuple[str, str, str]:
    return app, (url or "").rstrip("/"), key_tag


def _row(key: tuple[str, str, str]) -> dict:
    row = _seen.get(key)
    if row is None:
        if len(_seen) >= KEEP:
            # The one asked longest ago goes.
            _seen.pop(min(_seen, key=lambda k: _seen[k].get("asked_at") or 0))
        row = _seen[key] = {}
    return row


def answered(app: str, url: str, key_tag: str, *, by_ping: bool = False) -> None:
    """The app answered. Only a ping clears "wrong address": everyday calls
    can get answers from the wrong app (Sonarr at Radarr's address)."""
    now = _now()
    with _lock:
        row = _row(_key(app, url, key_tag))
        if not by_ping and row.get("down_since") and row.get("why") == ADDRESS:
            return
        row.update(ok_at=now, asked_at=now, down_since=None, why=None)


def failed(app: str, url: str, key_tag: str, why: str) -> None:
    with _lock:
        row = _row(_key(app, url, key_tag))
        if not row.get("down_since"):
            row["down_since"] = datetime.now(UTC)
        row.update(ok_at=None, asked_at=_now(), why=why)


def state(app: str, url: str, key_tag: str, *, stale: float | None = None) -> dict:
    """{"state": "ok" | "down" | "unknown", "since": ISO time or None,
    "why": UNREACHABLE | KEY | ERROR | ADDRESS or None}. With ``stale``, a
    failure last seen longer ago than that is "unknown"."""
    with _lock:
        row = dict(_seen.get(_key(app, url, key_tag)) or {})
    now = _now()
    if row.get("down_since"):
        if stale is not None and now - (row.get("asked_at") or 0) > stale:
            return {"state": "unknown", "since": None, "why": None}
        return {"state": "down", "since": row["down_since"].isoformat(), "why": row.get("why")}
    ok_at = row.get("ok_at")
    if ok_at is not None and now - ok_at < FRESH:
        return {"state": "ok", "since": None, "why": None}
    return {"state": "unknown", "since": None, "why": None}


def _due(row: dict, now: float) -> bool:
    if row.get("ok_at") is not None and now - row["ok_at"] < FRESH:
        return False
    if row.get("down_since") and row.get("asked_at") is not None:
        return now - row["asked_at"] >= RETRY
    return True


def due(app: str, url: str, key_tag: str) -> bool:
    """Whether to ask the app now: no fresh good answer, and a failed one
    not asked in the last RETRY seconds."""
    with _lock:
        row = dict(_seen.get(_key(app, url, key_tag)) or {})
    return _due(row, _now())


def apps(db) -> list[dict]:
    """Every app that's set up (an address and a key saved): {app, id
    (a Radarr, Sonarr or Lidarr server's id; None for Bindarr and
    Arcadarr), name, url, api_key, tag}. For this module and health.py
    only: the key never leaves the server."""
    from . import config  # config's clients report here

    out = []

    def add(service: str, server_id, name, url, api_key) -> None:
        if url and api_key:
            out.append(
                {
                    "app": service,
                    "id": server_id,
                    "name": name,
                    "url": url,
                    "api_key": api_key,
                    "tag": tag(api_key),
                }
            )

    for service in config.SERVERS:
        for s in config.servers(db, service):
            add(service, s["id"], s["name"], s.get("url"), s.get("api_key"))
    for service in ("bindarr", "arcadarr", "audiobookshelf", "bazarr"):
        cfg = config.get_config(db, service)
        add(service, None, service.title(), cfg.get("url"), cfg.get("api_key"))
    return out


def check(found: list[dict]) -> None:
    """Ask the apps that are due, all at once (each answers in a few
    seconds at most). One another page is asking already is left to that
    ask, and waited for. How each went is kept by the client's own calls."""
    from . import config

    now = _now()
    asking, others = [], []
    with _lock:
        for a in found:
            key = _key(a["app"], a["url"], a["tag"])
            if key in _asking:
                others.append(_asking[key])
            elif _due(_seen.get(key) or {}, now):
                _asking[key] = threading.Event()
                asking.append((key, a))

    def one(pair) -> None:
        key, a = pair
        try:
            with config.client(a["app"], a["url"], a["api_key"]) as c:
                c.ping()
        except Exception as e:  # kept by the client, or not an answer at all
            log.debug("Connected check for %s: %s", a["app"], e.__class__.__name__)
        finally:
            with _lock:
                done = _asking.pop(key, None)
            if done:
                done.set()

    if asking:
        try:
            with ThreadPoolExecutor(max_workers=min(8, len(asking))) as pool:
                list(pool.map(one, asking))
        finally:
            # Even if no thread could start: nobody is left waiting, and
            # the next page asks again.
            with _lock:
                for key, _a in asking:
                    left = _asking.pop(key, None)
                    if left:
                        left.set()
    end = time.monotonic() + WAIT
    for done in others:
        done.wait(max(0.0, end - time.monotonic()))


def check_soon(found: list[dict]) -> None:
    """check() without waiting for it: for System, Status, which answers
    from what's known now and shows the rest when it next refreshes."""
    if not BACKGROUND:
        check(found)
        return
    threading.Thread(target=check, args=(found,), name="reach-check", daemon=True).start()


def listing(found: list[dict]) -> dict:
    """For the website: {"servers": {server id: state}, "bindarr": state,
    "arcadarr": state}; the apps that aren't set up are left out."""
    out: dict = {"servers": {}}
    for a in found:
        st = state(a["app"], a["url"], a["tag"])
        if a["id"] is not None:
            out["servers"][str(a["id"])] = st
        else:
            out[a["app"]] = st
    return out


def clear() -> None:
    """Forget everything (for tests)."""
    with _lock:
        _seen.clear()
        for done in _asking.values():
            done.set()
        _asking.clear()
