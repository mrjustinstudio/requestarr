"""Following approved requests through to "ready".

- Every few minutes Requestarr asks Radarr, Sonarr, Bindarr and Arcadarr
  about each approved or downloading request: is it downloading, is it
  there?
- Their webhooks (Settings, Connect, Webhook in Radarr/Sonarr; the generic
  webhook in Bindarr and Arcadarr) only say "something changed".
  Requestarr then checks that service's open requests at once, so nothing
  depends on a webhook's exact contents, and a missed webhook is caught by
  the next regular check.
- The same checks close problem reports an admin fixed with a replacement
  or a new search, once the new copy is there.
- When Radarr or Sonarr no longer has a request's movie or show (it answers
  404 and has no copy under a new id either), the request is marked removed
  and isn't followed any more. Nothing adds it back by itself: an admin
  sends it again or closes it on the Approvals page.
- A webhook address carries a secret token, made on first use. Anyone
  without it gets a 404.
"""

from __future__ import annotations

import logging
import secrets
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import (
    KIND_BOOK,
    KIND_COMIC,
    KIND_GAME,
    KIND_MOVIE,
    KIND_TV,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DOWNLOADING,
    STATUS_REMOVED,
    MediaRequest,
    Setting,
    utcnow,
)
from . import comics, config, events, looking, problems
from .arr import GAME_ACTIVE, ArrError, ArrUnreachable

log = logging.getLogger(__name__)

TRACKED = (STATUS_APPROVED, STATUS_DOWNLOADING)
SERVICE = {
    KIND_MOVIE: "radarr",
    KIND_TV: "sonarr",
    KIND_BOOK: "bindarr",
    KIND_GAME: "arcadarr",
    KIND_COMIC: "bindarr",
}
HOOK_TOKEN_KEY = "hook_token"

# One check per service at a time; a webhook arriving mid-check asks for
# one more run instead of starting a second.
_locks = {s: threading.Lock() for s in config.SERVICES}
_again = dict.fromkeys(config.SERVICES, False)
_last: dict[str, dict] = {}


# --- webhook token ----------------------------------------------------------------


def hook_token(db: Session) -> str:
    row = db.get(Setting, HOOK_TOKEN_KEY)
    if row is None or not row.value:
        value = secrets.token_urlsafe(24)
        if row is None:
            db.add(Setting(key=HOOK_TOKEN_KEY, value=value))
        else:
            row.value = value
        db.commit()
        return value
    return row.value


def new_hook_token(db: Session) -> str:
    row = db.get(Setting, HOOK_TOKEN_KEY)
    if row is not None:
        db.delete(row)
        db.commit()
    return hook_token(db)


def token_ok(db: Session, presented: str | None) -> bool:
    row = db.get(Setting, HOOK_TOKEN_KEY)
    return bool(row and row.value and presented and secrets.compare_digest(row.value, presented))


# --- what each app says about a request ---------------------------------------------


def _movie_state(radarr, req: MediaRequest) -> str:
    movie = radarr.get(f"/movie/{req.arr_id}") or {}
    if movie.get("hasFile"):
        return STATUS_AVAILABLE
    queue = radarr.get("/queue/details", movieId=req.arr_id) or []
    return STATUS_DOWNLOADING if queue else STATUS_APPROVED


def _tv_state(sonarr, req: MediaRequest) -> str:
    series = sonarr.get(f"/series/{req.arr_id}") or {}
    wanted = set(req.season_list)
    stats = {
        s.get("seasonNumber"): s.get("statistics") or {}
        for s in series.get("seasons") or []
        if s.get("seasonNumber") in wanted
    }
    if wanted and all(
        stats.get(n, {}).get("episodeFileCount", 0) > 0
        and stats.get(n, {}).get("percentOfEpisodes", 0) >= 100
        for n in wanted
    ):
        return STATUS_AVAILABLE
    some = any(st.get("episodeFileCount", 0) > 0 for st in stats.values())
    queue = sonarr.get("/queue/details", seriesId=req.arr_id, includeEpisode="true") or []
    queued = any(
        (
            item.get("seasonNumber")
            if item.get("seasonNumber") is not None
            else (item.get("episode") or {}).get("seasonNumber")
        )
        in wanted
        for item in queue
        if isinstance(item, dict)
    )
    return STATUS_DOWNLOADING if (queued or some) else STATUS_APPROVED


def _book_state(bindarr, req: MediaRequest) -> str:
    book = bindarr.get(f"/ebooks/{req.arr_id}") or {}
    looking.keep(req, book)
    formats = req.format_list or ["ebook"]
    if all(book.get(f"has_{f}") for f in formats):
        return STATUS_AVAILABLE
    if book.get("status") == "downloading" or any(book.get(f"has_{f}") for f in formats):
        return STATUS_DOWNLOADING
    return STATUS_APPROVED


def _game_state(arcadarr, req: MediaRequest) -> str:
    game = arcadarr.get(f"/games/{req.arr_id}") or {}
    status = game.get("status")
    if status == "owned":
        return STATUS_AVAILABLE
    if status in GAME_ACTIVE and status != "wanted":
        return STATUS_DOWNLOADING
    return STATUS_APPROVED


STATE = {
    KIND_MOVIE: _movie_state,
    KIND_TV: _tv_state,
    KIND_BOOK: _book_state,
    KIND_GAME: _game_state,
    KIND_COMIC: comics.progress_state,
}

# The id Radarr and Sonarr can find a movie or show by, whatever their own id.
OWN_ID = {KIND_MOVIE: "tmdb_id", KIND_TV: "tvdb_id"}


def _state(app, req: MediaRequest) -> str:
    """Where the request stands, or removed when Radarr or Sonarr no longer
    has its movie or show. A 404 for its id isn't enough on its own: a title
    deleted and added again has a new id, which is followed from then on.
    A lookup that fails raises, so nothing is marked removed on a guess."""
    try:
        return STATE[req.kind](app, req)
    except ArrError as e:
        if e.status != 404 or req.kind not in OWN_ID:
            raise
    ident = getattr(req, OWN_ID[req.kind])
    found = app.in_library(ident) if ident else None
    if found and found.get("id") and found["id"] != req.arr_id:
        log.info("Request %s %r: %s has it under id %s now", req.id, req.title, app.name.title(), found["id"])
        req.arr_id = found["id"]
        return STATE[req.kind](app, req)
    return STATUS_REMOVED


# --- checking ----------------------------------------------------------------------


def check(db: Session, service: str | None = None) -> dict:
    """Ask the apps about every approved or downloading request (or one
    service's) and move the ones that changed. Returns counts."""
    stmt = select(MediaRequest).where(MediaRequest.status.in_(TRACKED), MediaRequest.arr_id.is_not(None))
    by_service: dict[str, list[MediaRequest]] = {}
    for req in db.scalars(stmt.order_by(MediaRequest.id)):
        by_service.setdefault(SERVICE[req.kind], []).append(req)
    summary = {"checked": 0, "changed": 0, "ready": 0, "fixed": 0, "problems": []}
    names = sorted(set(by_service) | problems.fixing_services(db))
    for name in names:
        if service and name != service:
            continue
        cfg = config.get_config(db, name)
        if not config.is_ready(cfg):
            continue
        with config.client(name, cfg["url"], cfg["api_key"]) as app:
            reachable = True
            for req in by_service.get(name, []):
                try:
                    new = _state(app, req)
                except ArrUnreachable as e:
                    # Don't wait out a timeout per request.
                    summary["problems"].append(str(e))
                    log.warning("Tracking: %s", e)
                    reachable = False
                    # Nobody can say it's still looking until it's back.
                    for r in by_service[name]:
                        r.searches = None
                    break
                except ArrError as e:
                    summary["problems"].append(f"Request {req.id}: {e}")
                    log.info("Tracking request %s: %s", req.id, e)
                    req.searches = None
                    continue
                summary["checked"] += 1
                req.checked_at = utcnow()
                if new != req.status:
                    old = req.status
                    req.status = new
                    if new == STATUS_REMOVED:
                        req.error = f"Removed from {app.name.title()}."
                        req.searches = None
                    if new == STATUS_AVAILABLE:
                        req.available_at = utcnow()
                        summary["ready"] += 1
                    summary["changed"] += 1
                    db.commit()
                    log.info("Request %s %r: %s -> %s", req.id, req.title, old, new)
                    events.request_changed(db, req, old)
            if reachable:
                summary["fixed"] += problems.check_fixes(db, name, app)
        db.commit()
    return summary


def check_now(service: str | None = None) -> dict:
    """Run a check in its own database session, one per service at a time.
    A call while that service is being checked asks for one more run.
    Returns the counts added up over the services checked."""
    names = [service] if service else list(config.SERVICES)
    total: dict = {"checked": 0, "changed": 0, "ready": 0, "fixed": 0, "problems": []}
    for name in names:
        lock = _locks[name]
        if not lock.acquire(blocking=False):
            _again[name] = True
            continue
        try:
            while True:
                _again[name] = False
                with SessionLocal() as db:
                    summary = check(db, name)
                _last[name] = summary | {"at": utcnow().isoformat()}
                for k in ("checked", "changed", "ready", "fixed"):
                    total[k] += summary[k]
                total["problems"] += summary["problems"]
                if not _again[name]:
                    break
        except Exception:
            log.exception("Tracking check for %s failed", name)
        finally:
            lock.release()
    return total


def last_checks() -> dict:
    """The latest check of each service: when, and what it found."""
    return {name: dict(v) for name, v in _last.items()}
