"""Where each request really is, for the status badges.

- Every badge has a stage: pending, approved, unreleased (not out yet),
  searching, downloading, importing, partial (some of it is here),
  available, declined or attention (something went wrong).
- Waiting, declined, failed, removed and ready requests get theirs from
  their status. For the ones being followed (approved or downloading),
  tracking.check() notes the stage each time it asks Radarr, Sonarr,
  Bindarr or Arcadarr: every few minutes, and at once on their webhooks.
- While something is downloading, the "live" timer reads each of those
  apps' whole download queue once every few seconds (one call per app, not
  one per request) and updates the percent and time left. With nothing
  downloading it asks nobody. When a download leaves the queue, that app's
  requests are checked at once, so "Importing" turns into the right badge.
- It's all kept in memory: after a restart a followed request shows its
  plain status until the first check, a minute later.
- Every change bumps a version number. Open pages wait on /api/live with
  the last version they saw and hear about a change as soon as it happens.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, date, datetime

from sqlalchemy import select

from ..models import (
    KIND_BOOK,
    KIND_GAME,
    KIND_MOVIE,
    KIND_MUSIC,
    KIND_TV,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_FREED,
    STATUS_PENDING,
    STATUS_REMOVED,
    MediaRequest,
)
from .words import Words, keep, now, tr

log = logging.getLogger(__name__)

STAGES = (
    "pending",
    "approved",
    "unreleased",
    "searching",
    "downloading",
    "importing",
    "partial",
    "available",
    "declined",
    "attention",
    # An episode that's out but nobody has asked for or is looking for.
    "missing",
    # It was there, then an admin freed up its space (no longer needed).
    "freed",
)
STATUS_STAGE = {
    STATUS_PENDING: "pending",
    STATUS_DECLINED: "declined",
    STATUS_FAILED: "attention",
    STATUS_REMOVED: "attention",
    STATUS_AVAILABLE: "available",
    STATUS_FREED: "freed",
}
# What the live timer follows.
FLYING = ("downloading", "importing")
# Which badge a card shows when more than one request covers it (seasons,
# formats): the most telling first.
ORDER = ("attention", "downloading", "importing", "searching", "approved", "unreleased", "pending", "partial")

# Radarr and Sonarr's tracked download states.
IMPORTING = {"importPending", "importing", "imported"}
STUCK = {"importBlocked"}
# Kinds whose downloads the live timer can follow, by the app that has them.
LIVE_SERVICE = {
    KIND_MOVIE: "radarr",
    KIND_TV: "sonarr",
    KIND_BOOK: "bindarr",
    KIND_GAME: "arcadarr",
    KIND_MUSIC: "lidarr",
}

_lock = threading.Lock()
_live: dict[int, dict] = {}
_version = 0


def _entry(
    stage: str,
    *,
    percent: float | None = None,
    left: int | None = None,
    episode: list[int] | None = None,
    release: str | None = None,
    note: str | None = None,
    done: int | None = None,
    of: int | None = None,
    items: int | None = None,
) -> dict:
    return {
        "stage": stage,
        "percent": None if percent is None else max(0, min(100, int(percent))),
        "left": left,
        "episode": episode,
        "release": release,
        "note": note,
        # For working out a show's percent between checks.
        "_done": done,
        "_of": of,
        "_items": items,
    }


def public(entry: dict) -> dict:
    """What's sent: the note in the reader's language."""
    out = {k: v for k, v in entry.items() if not k.startswith("_")}
    note = out.get("note")
    if isinstance(note, Words):
        out["note"] = now(note)
    elif note:
        out["note"] = tr(note)
    return out


# --- the store ---------------------------------------------------------------------


def version() -> int:
    return _version


def bump() -> None:
    global _version
    with _lock:
        _version += 1


def note(request_id: int, stage: str, **progress) -> None:
    """Remember where a followed request is. Bumps the version if it changed."""
    global _version
    entry = _entry(stage, **progress)
    with _lock:
        if _live.get(request_id) != entry:
            _live[request_id] = entry
            _version += 1


def forget(request_id: int) -> None:
    global _version
    with _lock:
        if _live.pop(request_id, None) is not None:
            _version += 1


def clear() -> None:
    """Tests start from nothing."""
    global _version
    with _lock:
        _live.clear()
        _version = 0


def get(request_id: int) -> dict | None:
    return _live.get(request_id)


def of(req: MediaRequest) -> dict:
    """The badge for one request: its stage, and for downloads the percent,
    time left in seconds and, for a show, the episode it's on."""
    fixed = STATUS_STAGE.get(req.status)
    if fixed:
        return public(_entry(fixed))
    live = _live.get(req.id)
    if live:
        return public(live)
    # Sent on, but not looked at since (say, just after a restart): it's on
    # its way. It never says Downloading until a queue shows it.
    return public(_entry("approved"))


def pick(badges: list[dict]) -> dict | None:
    """The most telling of several badges (a show's seasons, a book's formats)."""
    ranked = [b for b in badges if b and b.get("stage") in ORDER]
    if not ranked:
        return None
    return min(ranked, key=lambda b: ORDER.index(b["stage"]))


def item_badge(
    state: str | None,
    reqs: list[MediaRequest],
    *,
    some_here: bool = False,
    waiting: dict | None = None,
) -> dict | None:
    """The badge for a search, Discover or title card: on the server, else
    the open requests that cover it, else what the app said about it.
    ``some_here``: part of it (a season, a format) is on the server.
    ``waiting``: movie_waiting() or show_waiting() for a title the app is
    waiting for with no request here, so one that isn't out yet says so."""
    # A better copy on its way says how it's going, even over Available.
    redoing = pick([of(r) for r in reqs if r.redo and r.status in (STATUS_APPROVED, STATUS_DOWNLOADING)])
    if redoing:
        return redoing
    if state == "available":
        return public(_entry("available"))
    best = pick([of(r) for r in reqs if not r.redo])
    if best:
        return best
    if state == "partial" or some_here:
        return public(_entry("partial"))
    if state == "downloading":
        return public(_entry("downloading"))
    if state == "requested":
        # In the app and wanted, but not through a request here.
        if waiting and waiting.get("stage") == "unreleased":
            return public(_entry("unreleased", release=waiting.get("release")))
        return public(_entry("searching"))
    return None


# --- reading what the apps say -----------------------------------------------------


def seconds(timeleft: str | None) -> int | None:
    """Radarr and Sonarr's "hh:mm:ss" or "d.hh:mm:ss"."""
    if not timeleft or not isinstance(timeleft, str):
        return None
    days = 0
    rest = timeleft
    if "." in rest.split(":")[0]:
        d, rest = rest.split(".", 1)
        days = int(d) if d.isdigit() else 0
    parts = rest.split(":")
    try:
        h, m, s = (int(float(p)) for p in parts[:3])
    except ValueError:
        return None
    return days * 86400 + h * 3600 + m * 60 + s


def _fraction(item: dict) -> float:
    size = item.get("size") or 0
    left = item.get("sizeleft")
    if not size or left is None:
        return 0.0
    return max(0.0, min(1.0, (size - left) / size))


def arr_queue(items: list[dict], *, done: int | None = None, of: int | None = None) -> dict:
    """A movie's or a show's queue items as a stage and progress. For a
    show, ``done`` episodes of ``of`` are already in."""
    items = [i for i in items if isinstance(i, dict)]
    states = {i.get("trackedDownloadState") for i in items}
    if states and states <= STUCK:
        return {
            "stage": "attention",
            "note": keep("Downloaded, but it couldn't be added. An admin has to look at it."),
        }
    active = [
        i for i in items if i.get("trackedDownloadState") not in IMPORTING and i.get("status") != "completed"
    ]
    if items and not active:
        return {"stage": "importing", "done": done, "of": of, "items": len(items)}
    waits = [w for w in (seconds(i.get("timeleft")) for i in active) if w is not None]
    left = max(waits) if waits else None
    if of:
        got = (done or 0) + sum(_fraction(i) for i in items)
        return {
            "stage": "downloading",
            "percent": got / of * 100,
            "left": left,
            "episode": [min((done or 0) + 1, of), of],
            "done": done,
            "of": of,
            "items": len(items),
        }
    size = sum(i.get("size") or 0 for i in items)
    sizeleft = sum(i.get("sizeleft") or 0 for i in items)
    percent = (size - sizeleft) / size * 100 if size else None
    return {"stage": "downloading", "percent": percent, "left": left, "items": len(items)}


def client_queue(items: list[dict]) -> dict:
    """Bindarr's or Arcadarr's queue items (progress 0 to 1, eta_seconds)."""
    items = [i for i in items if isinstance(i, dict)]
    if items and all(
        i.get("completed")
        or str(i.get("status") or i.get("state") or "").lower() in ("importing", "imported")
        for i in items
    ):
        return {"stage": "importing", "items": len(items)}
    shares = [float(i["progress"]) for i in items if isinstance(i.get("progress"), (int, float))]
    percent = sum(shares) / len(shares) * 100 if shares else None
    waits = [int(i["eta_seconds"]) for i in items if isinstance(i.get("eta_seconds"), (int, float))]
    return {
        "stage": "downloading",
        "percent": percent,
        "left": max(waits) if waits else None,
        "items": len(items),
    }


def _future(day: str | None) -> str | None:
    """A date in the future as YYYY-MM-DD, else None."""
    if not day or not isinstance(day, str):
        return None
    try:
        when = datetime.fromisoformat(day.replace("Z", "+00:00"))
    except ValueError:
        try:
            when = datetime.combine(date.fromisoformat(day[:10]), datetime.min.time())
        except ValueError:
            return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.date().isoformat() if when > datetime.now(UTC) else None


def movie_waiting(movie: dict) -> dict:
    """A movie Radarr has but nothing is downloading: not out yet, or
    being looked for."""
    if movie.get("isAvailable") is False or movie.get("status") in ("tba", "announced"):
        dates = sorted(
            d
            for d in (_future(movie.get(k)) for k in ("digitalRelease", "physicalRelease", "inCinemas"))
            if d
        )
        return {"stage": "unreleased", "release": dates[0] if dates else None}
    return {"stage": "searching"}


def show_waiting(stats: list[dict]) -> dict:
    """The asked-for seasons of a show with nothing downloading and nothing
    in yet: not aired yet, or being looked for."""
    if (
        stats
        and not any(st.get("previousAiring") for st in stats)
        and any(st.get("nextAiring") for st in stats)
    ):
        dates = sorted(d for d in (_future(st.get("nextAiring")) for st in stats) if d)
        return {"stage": "unreleased", "release": dates[0] if dates else None}
    return {"stage": "searching"}


def book_waiting(book: dict) -> dict:
    out = _future(book.get("published_date") if isinstance(book.get("published_date"), str) else None)
    if out:
        return {"stage": "unreleased", "release": out}
    return {"stage": "searching"}


def note_from(request_id: int, found: dict) -> None:
    stage = found.pop("stage")
    note(request_id, stage, **found)


# --- the live timer ----------------------------------------------------------------


def _read_queue(service: str, app) -> list[dict]:
    if service in ("radarr", "sonarr"):
        reply = app.get("/queue/details", **({"includeEpisode": "true"} if service == "sonarr" else {}))
        return reply if isinstance(reply, list) else []
    if service == "lidarr":
        reply = app.get("/queue/details", includeAlbum="true")
        return reply if isinstance(reply, list) else []
    if service == "bindarr":
        reply = app.get("/queue/active")
        return reply if isinstance(reply, list) else []
    reply = app.get("/queue") or {}
    items = reply.get("items") if isinstance(reply, dict) else None
    return items if isinstance(items, list) else []


def _season_of(item: dict):
    n = item.get("seasonNumber")
    return n if n is not None else (item.get("episode") or {}).get("seasonNumber")


def _episode_of(item: dict):
    n = item.get("episodeNumber")
    return n if n is not None else (item.get("episode") or {}).get("episodeNumber")


def _items_for(service: str, req: MediaRequest, queue: list[dict]) -> list[dict]:
    if service == "radarr":
        return [i for i in queue if i.get("movieId") == req.arr_id]
    if service == "sonarr":
        wanted = set(req.season_list)
        # Episodes asked for one by one: only theirs.
        picked = req.episode_map
        return [
            i
            for i in queue
            if i.get("seriesId") == req.arr_id
            and _season_of(i) in wanted
            and (_season_of(i) not in picked or _episode_of(i) in picked[_season_of(i)])
        ]
    if service == "lidarr":
        # An album: arr_id is its artist, so match the album itself.
        return [i for i in queue if (i.get("album") or {}).get("foreignAlbumId") == req.foreign_id]
    if service == "bindarr":
        return [i for i in queue if i.get("book_id") == req.arr_id]
    return [i for i in queue if i.get("game_id") == req.arr_id]


def tick() -> int:
    """One live round. Returns how many requests it updated. Asks nobody
    when nothing is downloading."""
    flying_ids = [rid for rid, e in list(_live.items()) if e.get("stage") in FLYING]
    if not flying_ids:
        return 0
    from ..db import SessionLocal
    from . import config, tracking
    from .arr import ArrError

    updated = 0
    with SessionLocal() as db:
        stmt = select(MediaRequest).where(
            MediaRequest.id.in_(flying_ids),
            MediaRequest.status.in_((STATUS_APPROVED, STATUS_DOWNLOADING)),
            MediaRequest.arr_id.is_not(None),
        )
        # Each Radarr and Sonarr's queue, for the requests sent to it.
        by_server: dict[tuple[str, int | None], tuple[dict, list[MediaRequest]]] = {}
        followed: set[int] = set()
        for req in db.scalars(stmt):
            followed.add(req.id)
            service = LIVE_SERVICE.get(req.kind)
            if service:
                cfg = (
                    config.for_request(db, req)
                    if service in config.SERVERS
                    else config.get_config(db, service)
                )
                by_server.setdefault((service, cfg.get("id")), (cfg, []))[1].append(req)
        for rid in set(flying_ids) - followed:
            # Ready, cancelled or gone since: its status says it now.
            forget(rid)
        recheck: set[str] = set()
        for (service, _server), (cfg, reqs) in by_server.items():
            if not config.is_ready(cfg):
                continue
            try:
                with config.client(service, cfg["url"], cfg["api_key"]) as app:
                    queue = _read_queue(service, app)
            except ArrError as e:
                log.debug("Live: %s", e)
                continue
            for req in reqs:
                items = _items_for(service, req, queue)
                before = _live.get(req.id) or {}
                if not items or (before.get("_items") and len(items) < before["_items"]):
                    # Something finished (or left): let a full check say what's next.
                    recheck.add(service)
                    if not items:
                        continue
                if service in ("radarr", "sonarr", "lidarr"):
                    found = arr_queue(items, done=before.get("_done"), of=before.get("_of"))
                else:
                    found = client_queue(items)
                note_from(req.id, found)
                updated += 1
    for service in sorted(recheck):
        tracking.check_now(service)
    return updated


# Asked for, approved, declined, moved by a check: open pages hear at once.
def _on_event(_db, _event: str, **_ctx) -> None:
    bump()


def _listen() -> None:
    from . import events

    events.listen(_on_event)


_listen()
