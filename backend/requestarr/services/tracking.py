"""Following approved requests through to "ready".

- Every few minutes Requestarr asks Radarr, Sonarr, Lidarr, Bindarr and Arcadarr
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

import json
import logging
import secrets
import threading
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import (
    KIND_BOOK,
    KIND_COMIC,
    KIND_GAME,
    KIND_MAGAZINE,
    KIND_MANGA,
    KIND_MOVIE,
    KIND_MUSIC,
    KIND_PODCAST,
    KIND_TV,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DOWNLOADING,
    STATUS_REMOVED,
    MediaRequest,
    Setting,
    utcnow,
)
from ..saving import first_setting
from . import (
    better,
    comics,
    config,
    events,
    library,
    looking,
    magazines,
    manga,
    music,
    podcasts,
    problems,
    progress,
)
from .arr import GAME_ACTIVE, ArrError, ArrUnreachable
from .words import now, say, say_n

log = logging.getLogger(__name__)

TRACKED = (STATUS_APPROVED, STATUS_DOWNLOADING)
SERVICE = {
    KIND_MOVIE: "radarr",
    KIND_TV: "sonarr",
    KIND_BOOK: "bindarr",
    KIND_GAME: "arcadarr",
    KIND_COMIC: "bindarr",
    KIND_MUSIC: "lidarr",
    KIND_MANGA: "bindarr",
    KIND_MAGAZINE: "bindarr",
    KIND_PODCAST: "audiobookshelf",
}
HOOK_TOKEN_KEY = "hook_token"

# One check per service at a time; a webhook arriving mid-check asks for
# one more run instead of starting a second.
_locks = {s: threading.Lock() for s in config.CHECKED}
_again = dict.fromkeys(config.CHECKED, False)
_last: dict[str, dict] = {}


# --- webhook token ----------------------------------------------------------------


def hook_token(db: Session) -> str:
    row = db.get(Setting, HOOK_TOKEN_KEY)
    if row is None or not row.value:
        # Two first asks at once agree on one (saving.first_setting).
        value = first_setting(db, HOOK_TOKEN_KEY, lambda: secrets.token_urlsafe(24))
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


# Each of these also notes the request's badge (services/progress.py):
# not out yet, searching, downloading with its percent, importing, partly
# here or stuck.


def _movie_state(radarr, req: MediaRequest) -> str:
    movie = radarr.get(f"/movie/{req.arr_id}") or {}
    if movie.get("hasFile"):
        return STATUS_AVAILABLE
    # Plex, Jellyfin or Emby has it (from somewhere else): it's here too.
    if not req.is_4k and library.have_movie(tmdb_id=req.tmdb_id, imdb_id=req.imdb_id):
        return STATUS_AVAILABLE
    queue = radarr.get("/queue/details", movieId=req.arr_id) or []
    if queue:
        progress.note_from(req.id, progress.arr_queue(queue))
        return STATUS_DOWNLOADING
    progress.note_from(req.id, progress.movie_waiting(movie))
    return STATUS_APPROVED


def _tv_episodes_state(sonarr, req: MediaRequest) -> str:
    """A request for single episodes: ready once every one has its file.
    Episodes Sonarr didn't list yet when the show was added are watched and
    searched for here, once they appear."""
    picks = req.episode_map
    rows = [
        e
        for e in sonarr.get("/episode", seriesId=req.arr_id) or []
        if isinstance(e, dict) and e.get("episodeNumber") in picks.get(e.get("seasonNumber"), [])
    ]
    asked = sum(len(n) for n in picks.values())
    have = sum(1 for e in rows if e.get("hasFile"))
    if rows and len(rows) >= asked and have == len(rows):
        return STATUS_AVAILABLE
    if any(not e.get("monitored") for e in rows):
        sonarr.watch_episodes(req.arr_id, picks, only_new=True)
    ids = {e.get("id") for e in rows}
    queue = sonarr.get("/queue/details", seriesId=req.arr_id, includeEpisode="true") or []
    mine = [
        item
        for item in queue
        if isinstance(item, dict) and (item.get("episodeId") or (item.get("episode") or {}).get("id")) in ids
    ]
    if mine:
        progress.note_from(req.id, progress.arr_queue(mine, done=have, of=asked))
        return STATUS_DOWNLOADING
    if have:
        progress.note(
            req.id, "partial", note=say_n(asked, "{have} of {n} episode", "{have} of {n} episodes", have=have)
        )
        return STATUS_DOWNLOADING
    now = datetime.now(UTC).isoformat()
    coming = sorted(
        e["airDateUtc"] for e in rows if isinstance(e.get("airDateUtc"), str) and e["airDateUtc"] > now
    )
    if rows and len(coming) == len(rows):
        progress.note(req.id, "unreleased", release=coming[0][:10])
    else:
        progress.note(req.id, "searching")
    return STATUS_APPROVED


def _tv_state(sonarr, req: MediaRequest) -> str:
    if req.episode_map:
        return _tv_episodes_state(sonarr, req)
    series = sonarr.get(f"/series/{req.arr_id}") or {}
    wanted = set(req.season_list)
    stats = {
        s.get("seasonNumber"): s.get("statistics") or {}
        for s in series.get("seasons") or []
        if s.get("seasonNumber") in wanted
    }
    # Seasons Plex, Jellyfin or Emby has every episode of count too.
    on_media = (
        {}
        if req.is_4k
        else library.show_seasons(tvdb_id=req.tvdb_id, tmdb_id=req.tmdb_id, imdb_id=req.imdb_id)
    )

    def full(n: int) -> bool:
        st = stats.get(n, {})
        if st.get("episodeFileCount", 0) > 0 and st.get("percentOfEpisodes", 0) >= 100:
            return True
        total = st.get("episodeCount") or st.get("totalEpisodeCount") or 0
        return bool(total) and on_media.get(n, 0) >= total

    if wanted and all(full(n) for n in wanted):
        return STATUS_AVAILABLE
    some = any(st.get("episodeFileCount", 0) > 0 for st in stats.values())
    queue = sonarr.get("/queue/details", seriesId=req.arr_id, includeEpisode="true") or []
    mine = [
        item
        for item in queue
        if isinstance(item, dict)
        and (
            item.get("seasonNumber")
            if item.get("seasonNumber") is not None
            else (item.get("episode") or {}).get("seasonNumber")
        )
        in wanted
    ]
    done = sum(st.get("episodeFileCount", 0) for st in stats.values())
    # Aired episodes (Sonarr's episodeCount), else every episode.
    of = sum(st.get("episodeCount") or st.get("totalEpisodeCount") or 0 for st in stats.values())
    if mine:
        progress.note_from(req.id, progress.arr_queue(mine, done=done, of=max(of, done + len(mine)) or None))
    elif some:
        full = sum(1 for st in stats.values() if st.get("percentOfEpisodes", 0) >= 100)
        words = (
            say_n(len(wanted), "{have} of {n} season", "{have} of {n} seasons", have=full)
            if len(wanted) > 1
            else say_n(of, "{have} of {n} episode", "{have} of {n} episodes", have=done)
            if of
            else None
        )
        progress.note(req.id, "partial", note=words)
    else:
        progress.note_from(req.id, progress.show_waiting(list(stats.values())))
    return STATUS_DOWNLOADING if (mine or some) else STATUS_APPROVED


def _book_state(bindarr, req: MediaRequest) -> str:
    book = bindarr.get(f"/ebooks/{req.arr_id}") or {}
    looking.keep(req, book)
    formats = req.format_list or ["ebook"]
    if all(book.get(f"has_{f}") for f in formats):
        return STATUS_AVAILABLE
    have = [f for f in formats if book.get(f"has_{f}")]
    if book.get("status") == "downloading":
        if (progress.get(req.id) or {}).get("stage") not in progress.FLYING:
            # The live timer fills in the percent from Bindarr's queue.
            progress.note(req.id, "downloading")
        return STATUS_DOWNLOADING
    if have:  # one of the two formats
        note = (
            say("Ebook in, audiobook still coming")
            if have == ["ebook"]
            else say("Audiobook in, ebook still coming")
        )
        progress.note(req.id, "partial", note=note)
        return STATUS_DOWNLOADING
    progress.note_from(req.id, progress.book_waiting(book))
    return STATUS_APPROVED


def _game_state(arcadarr, req: MediaRequest) -> str:
    game = arcadarr.get(f"/games/{req.arr_id}") or {}
    status = game.get("status")
    if status == "owned":
        return STATUS_AVAILABLE
    if status in GAME_ACTIVE and status != "wanted":
        if status == "importing":
            progress.note(req.id, "importing")
        elif (progress.get(req.id) or {}).get("stage") not in progress.FLYING:
            # The live timer fills in the percent from Arcadarr's queue.
            progress.note(req.id, "downloading")
        return STATUS_DOWNLOADING
    progress.note(req.id, "searching" if status == "wanted" else "approved")
    return STATUS_APPROVED


# How often the check may put right what Lidarr's own adding left out.
MUSIC_REPAIRS = {"added": 1, "rewatched": 2}


def _repairs(req: MediaRequest, key: str) -> int:
    try:
        done = json.loads(req.details or "{}").get("repairs") or {}
    except (ValueError, AttributeError):
        return 0
    return int(done.get(key) or 0) if isinstance(done, dict) else 0


def _repaired(req: MediaRequest, key: str) -> None:
    try:
        details = json.loads(req.details or "{}")
    except ValueError:
        details = {}
    if not isinstance(details, dict):
        details = {}
    done = details.get("repairs") if isinstance(details.get("repairs"), dict) else {}
    details["repairs"] = done | {key: int(done.get(key) or 0) + 1}
    req.details = json.dumps(details)


def _music_state(lidarr, req: MediaRequest) -> str:
    """An album: there when every track is on disk. Lidarr adds an album a
    moment after its artist (it reads the artist's albums first), and two
    things it does can leave a requested album out, which this puts right:
    - its metadata profile leaves the album out of the artist's albums
      (a single, say): added by hand once Lidarr has read the artist;
    - when it finishes adding an artist it unwatches every album but the
      first ones asked for: a later album of the same artist is watched
      and searched for again.
    An album Plex, Jellyfin or Emby has is there too, whatever Lidarr says."""
    album = lidarr.held_album(req.foreign_id)
    music.note_releases(req, album)
    if music.on_library(req, album):
        return STATUS_AVAILABLE
    if album is None:
        artist = None
        if req.arr_id:
            try:
                artist = lidarr.get(f"/artist/{req.arr_id}")
            except ArrError as e:
                if e.status == 404:
                    return STATUS_REMOVED
                raise
        if (
            isinstance(artist, dict)
            and artist.get("id")
            and _repairs(req, "added") < MUSIC_REPAIRS["added"]
            and lidarr.watch_albums(artist, [req.foreign_id])
        ):
            log.info(
                "Request %s %r: added by hand to Lidarr (its metadata profile left it out)", req.id, req.title
            )
            _repaired(req, "added")
            progress.note(req.id, "searching")
            return STATUS_APPROVED
        progress.note(req.id, "approved")
        return STATUS_APPROVED
    stats = album.get("statistics") or {}
    total = int(stats.get("totalTrackCount") or stats.get("trackCount") or 0)
    have = int(stats.get("trackFileCount") or 0)
    if total and have >= total:
        return STATUS_AVAILABLE
    queue = lidarr.get("/queue/details", albumIds=album["id"]) or []
    if queue:
        progress.note_from(req.id, progress.arr_queue(queue))
        return STATUS_DOWNLOADING
    if have:
        progress.note(
            req.id,
            "partial",
            note=say_n(total, "{have} of {n} track in", "{have} of {n} tracks in", have=have),
        )
        return STATUS_DOWNLOADING
    if not album.get("monitored") and req.arr_id and _repairs(req, "rewatched") < MUSIC_REPAIRS["rewatched"]:
        artist = lidarr.get(f"/artist/{req.arr_id}")
        if isinstance(artist, dict) and not lidarr.still_adding(artist):
            lidarr.put("/album/monitor", {"albumIds": [album["id"]], "monitored": True})
            lidarr.command("AlbumSearch", albumIds=[album["id"]])
            log.info(
                "Request %s %r: Lidarr had stopped watching it; watching and searching again",
                req.id,
                req.title,
            )
            _repaired(req, "rewatched")
            progress.note(req.id, "searching")
            return STATUS_APPROVED
    progress.note(req.id, "searching" if album.get("monitored") else "approved")
    return STATUS_APPROVED


STATE = {
    KIND_MOVIE: _movie_state,
    KIND_TV: _tv_state,
    KIND_BOOK: _book_state,
    KIND_GAME: _game_state,
    KIND_COMIC: comics.progress_state,
    KIND_MUSIC: _music_state,
    KIND_MANGA: manga.progress_state,
    KIND_MAGAZINE: magazines.progress_state,
    KIND_PODCAST: podcasts.progress_state,
}

# The id Radarr and Sonarr can find a movie or show by, whatever their own id.
OWN_ID = {KIND_MOVIE: "tmdb_id", KIND_TV: "tvdb_id"}


def _state(app, req: MediaRequest) -> str:
    """Where the request stands, or removed when Radarr or Sonarr no longer
    has its movie or show. A 404 for its id isn't enough on its own: a title
    deleted and added again has a new id, which is followed from then on.
    A lookup that fails raises, so nothing is marked removed on a guess."""
    how = better.state if req.redo else STATE[req.kind]
    try:
        return how(app, req)
    except ArrError as e:
        if e.status != 404 or req.kind not in OWN_ID:
            raise
    ident = getattr(req, OWN_ID[req.kind])
    found = app.in_library(ident) if ident else None
    if found and found.get("id") and found["id"] != req.arr_id:
        log.info("Request %s %r: %s has it under id %s now", req.id, req.title, app.name.title(), found["id"])
        req.arr_id = found["id"]
        return how(app, req)
    return STATUS_REMOVED


# --- checking ----------------------------------------------------------------------


def check(db: Session, service: str | None = None) -> dict:
    """Ask the apps about every approved or downloading request (or one
    service's) and move the ones that changed. Returns counts."""
    stmt = select(MediaRequest).where(MediaRequest.status.in_(TRACKED), MediaRequest.arr_id.is_not(None))
    # Each Radarr and Sonarr is asked about the requests sent to it.
    groups: dict[tuple[str, int | None], tuple[dict, list[MediaRequest]]] = {}

    def group(name: str, req: MediaRequest | None = None) -> list[MediaRequest]:
        if name in config.SERVERS and req is not None:
            cfg = config.for_request(db, req)
        else:
            cfg = config.get_config(db, name)
        return groups.setdefault((name, cfg.get("id")), (cfg, []))[1]

    for req in db.scalars(stmt.order_by(MediaRequest.id)):
        group(SERVICE[req.kind], req).append(req)
    # Problem fixes are followed on the server that has the title.
    fixing = problems.fixing_services(db)
    for name in fixing:
        for cfg in config.servers(db, name, False, ready=True) if name in config.SERVERS else []:
            groups.setdefault((name, cfg["id"]), (cfg, []))
        group(name)
    summary = {"checked": 0, "changed": 0, "ready": 0, "fixed": 0, "problems": []}
    for (name, _server), (cfg, reqs) in sorted(groups.items(), key=lambda g: (g[0][0], g[0][1] or 0)):
        if service and name != service:
            continue
        if not config.is_ready(cfg):
            continue
        with config.client(name, cfg["url"], cfg["api_key"]) as app:
            reachable = True
            for req in reqs:
                try:
                    new = _state(app, req)
                except ArrUnreachable as e:
                    # Don't wait out a timeout per request.
                    summary["problems"].append(e.words)
                    log.warning("Tracking: %s", e)
                    reachable = False
                    # Nobody can say it's still looking until it's back.
                    for r in reqs:
                        r.searches = None
                    break
                except ArrError as e:
                    summary["problems"].append(say("Request {id}: {why}", id=req.id, why=e.words))
                    log.info("Tracking request %s: %s", req.id, e)
                    req.searches = None
                    continue
                summary["checked"] += 1
                req.checked_at = utcnow()
                if req.redo and new == STATUS_APPROVED:
                    # Nothing found an hour on: say so, once.
                    better.still_looking(db, req)
                if new != req.status:
                    old = req.status
                    req.status = new
                    if new == STATUS_REMOVED:
                        req.error = f"Removed from {app.name.title()}."
                        req.searches = None
                    if new == STATUS_AVAILABLE:
                        req.available_at = utcnow()
                        summary["ready"] += 1
                        if req.kind in (KIND_MOVIE, KIND_TV, KIND_MUSIC):
                            # So it says "On Plex" soon, not in an hour.
                            library.soon()
                    if new in (STATUS_AVAILABLE, STATUS_REMOVED):
                        progress.forget(req.id)
                    summary["changed"] += 1
                    db.commit()
                    log.info("Request %s %r: %s -> %s", req.id, req.title, old, new)
                    events.request_changed(db, req, old)
            if reachable and name in fixing and not cfg.get("is_4k"):
                summary["fixed"] += problems.check_fixes(db, name, app, cfg.get("id"))
        db.commit()
    return summary


def check_now(service: str | None = None) -> dict:
    """Run a check in its own database session, one per service at a time.
    A call while that service is being checked asks for one more run.
    Returns the counts added up over the services checked."""
    names = [service] if service else list(config.CHECKED)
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
    return total | {"problems": [now(p) for p in total["problems"]]}


def last_checks() -> dict:
    """The latest check of each service: when, and what it found."""
    return {
        name: dict(v) | {"problems": [now(p) for p in v.get("problems", [])]} for name, v in _last.items()
    }
