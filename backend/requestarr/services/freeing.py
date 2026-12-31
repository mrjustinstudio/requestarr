"""No longer needed: freeing up space nobody needs any more.

- Anyone can say a movie, a show or one season of a show that's on the
  server is no longer needed (title pages, My requests). It goes on the
  admins' "Ready to free up" list with its size, who asked for it, who said
  it's no longer needed, and who has watched it or is partway
  (services/watching.py).
- Nothing is deleted until an admin approves. Approving has Radarr or Sonarr
  stop looking for it first (unmonitor), then delete its files, so nothing
  downloads it again. Requests for it are marked freed; asking for it again
  later works as usual. Keep takes it off the list.
- Radarr's and Sonarr's Recycling Bin (Settings, Media Management) is where
  their deleted files go for a while. When it isn't set, the list warns
  that freeing up deletes for good.
- Suggestions (a switch on the list, on until an admin turns it off):
  something on the server that only one person asked for, that only they
  watched, all of it, and finished 30 or more days ago. Kept ones aren't
  suggested again.
"""

from __future__ import annotations

import logging
from datetime import UTC, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..models import (
    FREE_FREED,
    FREE_KEPT,
    FREE_WAITING,
    KIND_MOVIE,
    KIND_TV,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FREED,
    FreeUp,
    FreeUpAsk,
    MediaRequest,
    Setting,
    User,
    utcnow,
)
from ..saving import Turns, add_once, put_setting
from . import along as alongs
from . import config, discover, eventlog, events, followers, library, progress, tmdb, watching
from .arr import ArrError, movie_result, series_result
from .words import Words, english, now, say, tr

log = logging.getLogger(__name__)

SUGGEST_KEY = "free_up_suggest"
SUGGEST_DAYS = 30
MOST_SUGGESTIONS = 20
SERVICE = {KIND_MOVIE: "radarr", KIND_TV: "sonarr"}
APP_NAME = {"radarr": "Radarr", "sonarr": "Sonarr"}
# Requests a whole movie or show being freed up ends.
ENDED = (STATUS_AVAILABLE, STATUS_APPROVED, STATUS_DOWNLOADING)


class FreeError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _ident(kind: str, tmdb_id: int | None, tvdb_id: int | None) -> int:
    ident = tmdb_id if kind == KIND_MOVIE else tvdb_id
    if not ident:
        raise FreeError(tr("Which movie or show? Its TMDB (movies) or TVDB (shows) number is missing."))
    return int(ident)


def _col(kind: str):
    return FreeUp.tmdb_id if kind == KIND_MOVIE else FreeUp.tvdb_id


def _req_col(kind: str):
    return MediaRequest.tmdb_id if kind == KIND_MOVIE else MediaRequest.tvdb_id


def label_words(row: FreeUp) -> Words:
    """ "Dune (2021)", "Lost (2004), Season 2", for anyone's language."""
    if row.season is not None:
        if row.year:
            return say("{title} ({year}), Season {season}", title=row.title, year=row.year, season=row.season)
        return say("{title}, Season {season}", title=row.title, season=row.season)
    return (
        say("{title} ({year})", title=row.title, year=row.year)
        if row.year
        else say("{title}", title=row.title)
    )


def _event_name(row: FreeUp) -> str:
    """For System > Events: "Dune (2021)", or "Lost (2004)|2" for a season,
    which the website says in the reader's language."""
    name = f"{row.title} ({row.year})" if row.year else row.title
    return f"{name}|{row.season}" if row.season is not None else name


def label(row: FreeUp) -> str:
    """The English, for logs."""
    return str(label_words(row))


def suggest_on(db: Session) -> bool:
    row = db.get(Setting, SUGGEST_KEY)
    return row is None or row.value != "0"


def set_suggest(db: Session, on: bool) -> None:
    put_setting(db, SUGGEST_KEY, "1" if on else "0")
    db.commit()


# --- on the server? -------------------------------------------------------------------


def _on_server(db: Session, kind: str, ident: int, season: int | None) -> dict:
    """The movie or show as Radarr or Sonarr has it, when it (or that
    season) has files. Raises FreeError."""
    service = SERVICE[kind]
    if not config.is_ready(config.get_config(db, service)):
        raise FreeError(tr("{service} isn't connected.", service=APP_NAME[service]), 409)
    try:
        have = (discover._movies_on_server if kind == KIND_MOVIE else discover._shows_on_server)(db).get(
            ident
        )
    except ArrError as e:
        raise FreeError(str(e), 502) from e
    if kind == KIND_MOVIE:
        if season is not None:
            raise FreeError(tr("Movies have no seasons."))
        if not have or not have.get("has_file"):
            raise FreeError(tr("That movie isn't on the server."), 409)
        return have
    seasons = {s["number"]: s for s in (have or {}).get("seasons") or []}
    if season is None:
        if not any(s.get("have") for s in seasons.values()):
            raise FreeError(tr("That show isn't on the server."), 409)
    elif not seasons.get(season, {}).get("have"):
        raise FreeError(tr("Season {season} isn't on the server.", season=season), 409)
    return have


def _waiting(db: Session, kind: str, ident: int, season: int | None) -> FreeUp | None:
    return db.scalar(
        select(FreeUp).where(
            FreeUp.media_kind == kind,
            _col(kind) == ident,
            FreeUp.season.is_(None) if season is None else FreeUp.season == season,
            FreeUp.status == FREE_WAITING,
        )
    )


def _new(db: Session, kind: str, ident: int, season: int | None) -> FreeUp:
    """A free-up, named as Radarr or Sonarr has it."""
    about: dict = {}
    try:
        with config.client_for(db, SERVICE[kind], discover.server_with(db, SERVICE[kind], ident)) as app:
            item = app.in_library(ident)
        if item:
            about = movie_result(item) if kind == KIND_MOVIE else series_result(item)
    except ArrError as e:
        log.info("Couldn't name %s %s for a free-up: %s", kind, ident, e)
    return FreeUp(
        media_kind=kind,
        tmdb_id=ident if kind == KIND_MOVIE else about.get("tmdb_id"),
        tvdb_id=ident if kind == KIND_TV else None,
        season=season,
        title=about.get("title") or "",
        year=about.get("year"),
        poster=about.get("poster"),
    )


# --- saying it's no longer needed -----------------------------------------------------


# Two people saying it of the same title at once (or a double click) take
# turns (saving.Turns), so they share one free-up instead of making two.
# Other titles don't wait.
_MARKING = Turns()
MARK_WAIT = 15.0  # like requesting.ASK_WAIT
TIMER_WAIT = 120.0  # Watch as you go's timer: nobody is waiting on it


def _busy() -> FreeError:
    return FreeError(tr("Requestarr is still saving another one. Try again in a moment."), 503)


def mark(
    db: Session, user: User, kind: str, *, tmdb_id=None, tvdb_id=None, season: int | None = None
) -> FreeUp:
    """Say a movie, show or season is no longer needed. Joins one already
    waiting. Admins hear about it."""
    title = f"{kind}:{tmdb_id if kind == KIND_MOVIE else tvdb_id}"
    with _MARKING.taken([title], MARK_WAIT, _busy):
        return _mark(db, user, kind, tmdb_id=tmdb_id, tvdb_id=tvdb_id, season=season)


def _mark(db: Session, user: User, kind: str, *, tmdb_id, tvdb_id, season: int | None) -> FreeUp:
    if kind not in SERVICE:
        raise FreeError(tr("Only movies and shows can be freed up."))
    if not user.can("free"):
        from .roles import NOT_ALLOWED

        raise FreeError(tr(NOT_ALLOWED["free"]), 403)
    ident = _ident(kind, tmdb_id, tvdb_id)
    _on_server(db, kind, ident, season)
    row = _waiting(db, kind, ident, season)
    if row is None:
        row = _new(db, kind, ident, season)
        db.add(row)
        db.flush()
    if add_once(db, FreeUpAsk, free_up_id=row.id, user_id=user.id):
        db.commit()
        log.info("User %s says %r is no longer needed", user.id, label(row))
        events.free_up_asked(db, row, user)
    return row


def add_finished(db: Session, req: MediaRequest, season: int, *, auto: bool) -> FreeUp:
    """Watch as you go: a season its requester finished goes on the list
    (joining one someone already put there). With ``auto`` (an admin turned
    on freeing finished seasons without asking) it's freed up at once. In
    the show's turn, like mark: still busy past TIMER_WAIT, the timer's run
    fails and the next one tries again."""
    with _MARKING.taken([f"{KIND_TV}:{req.tvdb_id}"], TIMER_WAIT, _busy):
        return _add_finished(db, req, season, auto=auto)


def _add_finished(db: Session, req: MediaRequest, season: int, *, auto: bool) -> FreeUp:
    row = _waiting(db, KIND_TV, req.tvdb_id, season)
    if row is None:
        row = _new(db, KIND_TV, req.tvdb_id, season)
        row.reason = "along"
        db.add(row)
        db.commit()
        user = db.get(User, req.user_id)
        if not auto and user is not None:
            events.free_up_asked(db, row, user)
    if auto:
        try:
            free(db, None, row)
        except FreeError as e:
            log.info("Watch as you go couldn't free up %r: %s", label(row), e)
    return row


def unmark(db: Session, user: User, free_up_id: int) -> None:
    """Take back "no longer needed". With nobody left asking, it's off the list."""
    row = db.get(FreeUp, free_up_id)
    if row is None or row.status != FREE_WAITING:
        raise FreeError(tr("That isn't waiting to be freed up."), 404)
    db.execute(delete(FreeUpAsk).where(FreeUpAsk.free_up_id == row.id, FreeUpAsk.user_id == user.id))
    left = db.scalar(select(FreeUpAsk.id).where(FreeUpAsk.free_up_id == row.id))
    if left is None:
        db.delete(row)
    db.commit()


def marks(db: Session, user: User) -> dict[tuple[str, int, int | None], int]:
    """{(kind, TMDB or TVDB number, season or None): free-up id} for what
    this person said is no longer needed and still waits."""
    rows = db.execute(
        select(FreeUp)
        .join(FreeUpAsk, FreeUpAsk.free_up_id == FreeUp.id)
        .where(FreeUpAsk.user_id == user.id, FreeUp.status == FREE_WAITING)
    ).scalars()
    out = {}
    for r in rows:
        ident = r.tmdb_id if r.media_kind == KIND_MOVIE else r.tvdb_id
        out[(r.media_kind, ident, r.season)] = r.id
    return out


def add_to_title(db: Session, user: User, kind: str, item: dict) -> dict:
    """A title page's "No longer needed": whether it (and each season) can
    be marked, and this person's marks."""
    ident = item.get("tmdb_id") if kind == KIND_MOVIE else item.get("tvdb_id")
    if not user.can("free"):
        item["free_up"] = {"can": False, "mine": None}
        for s in item.get("seasons") or []:
            s["free_up"] = {"can": False, "mine": None}
        return item
    mine = marks(db, user) if ident else {}
    # What only a Plex, Jellyfin or Emby library has can't be freed up:
    # Radarr and Sonarr don't have it.
    if kind == KIND_MOVIE:
        can = item.get("state") == "available" and not item.get("on_media_only")
        item["free_up"] = {"can": can, "mine": mine.get((kind, ident, None))}
        return item
    for s in item.get("seasons") or []:
        can = bool(s.get("have")) and not s.get("media")
        s["free_up"] = {"can": can, "mine": mine.get((kind, ident, s["number"]))}
    item["free_up"] = {
        "can": any(s["free_up"]["can"] for s in item.get("seasons") or []),
        "mine": mine.get((kind, ident, None)),
    }
    return item


def add_to_requests(db: Session, user: User, rows: list[dict]) -> None:
    """My requests' "No longer needed", on movies and shows that are there."""
    mine = marks(db, user)
    allowed = user.can("free")
    for row in rows:
        kind = row.get("kind")
        ident = row.get("tmdb_id") if kind == KIND_MOVIE else row.get("tvdb_id")
        if allowed and kind in SERVICE and ident and row.get("status") == STATUS_AVAILABLE:
            row["free_up"] = {"can": True, "mine": mine.get((kind, ident, None))}
        else:
            row["free_up"] = None


# --- the admins' list -----------------------------------------------------------------


def _names(db: Session, ids) -> dict[int, str]:
    ids = [i for i in ids if i]
    if not ids:
        return {}
    return {u.id: u.display_name or u.username for u in db.scalars(select(User).where(User.id.in_(ids)))}


def _requests(db: Session, kind: str, ident: int) -> list[MediaRequest]:
    return list(
        db.scalars(
            select(MediaRequest)
            .where(MediaRequest.kind == kind, _req_col(kind) == ident, MediaRequest.status != STATUS_DECLINED)
            .order_by(MediaRequest.created_at)
        )
    )


def _askers(db: Session, reqs: list[MediaRequest]) -> list[int]:
    """Everyone who asked for these requests, first asker first."""
    joined = followers.follower_ids(db, [r.id for r in reqs])
    out: list[int] = []
    for r in reqs:
        for uid in [r.user_id, *joined.get(r.id, [])]:
            if uid and uid not in out:
                out.append(uid)
    return out


def _arr_item(app, kind: str, ident: int) -> dict | None:
    try:
        return app.in_library(ident)
    except ArrError:
        return None


def _size_and_files(kind: str, item: dict | None, season: int | None) -> tuple[int | None, int | None]:
    """(bytes on disk, how many episode files) from Radarr's or Sonarr's own record."""
    if not item:
        return None, None
    if kind == KIND_MOVIE:
        return int(item.get("sizeOnDisk") or (item.get("movieFile") or {}).get("size") or 0), None
    if season is None:
        stats = item.get("statistics") or {}
        files = stats.get("episodeFileCount")
        if files is None:
            files = sum(
                (s.get("statistics") or {}).get("episodeFileCount", 0) for s in item.get("seasons") or []
            )
        size = stats.get("sizeOnDisk")
        if size is None:
            size = sum((s.get("statistics") or {}).get("sizeOnDisk", 0) for s in item.get("seasons") or [])
        return int(size or 0), int(files or 0)
    for s in item.get("seasons") or []:
        if s.get("seasonNumber") == season:
            stats = s.get("statistics") or {}
            return int(stats.get("sizeOnDisk") or 0), int(stats.get("episodeFileCount") or 0)
    return 0, 0


def _watchers(db: Session, kind: str, tmdb_id, tvdb_id, season: int | None, files: int | None) -> list[dict]:
    seen = watching.watched_by(db, kind, tmdb_id=tmdb_id, tvdb_id=tvdb_id)
    names = _names(db, seen)
    out = []
    for uid, w in seen.items():
        if kind == KIND_MOVIE:
            done = w["finished"] > 0
            out.append({"id": uid, "name": names.get(uid, "?"), "state": "watched" if done else "partway",
                        "last": w["last"].isoformat()})  # fmt: skip
            continue
        eps = {k: v for k, v in w["episodes"].items() if season is None or k[0] == season}
        if not eps:
            continue
        finished = sum(1 for v in eps.values() if v)
        whole = bool(files) and finished >= files
        out.append({"id": uid, "name": names.get(uid, "?"), "state": "watched" if whole else "partway",
                    "episodes": finished, "of": files, "last": w["last"].isoformat()})  # fmt: skip
    out.sort(key=lambda x: x["last"], reverse=True)
    return out


def _entry(db: Session, row: FreeUp, item: dict | None) -> dict:
    kind = row.media_kind
    ident = row.tmdb_id if kind == KIND_MOVIE else row.tvdb_id
    size, files = _size_and_files(kind, item, row.season)
    reqs = _requests(db, kind, ident)
    askers = _askers(db, reqs)
    asks = list(
        db.scalars(select(FreeUpAsk).where(FreeUpAsk.free_up_id == row.id).order_by(FreeUpAsk.created_at))
    )
    names = _names(db, [*askers, *(a.user_id for a in asks)])
    return {
        "id": row.id,
        "kind": kind,
        "tmdb_id": row.tmdb_id,
        "tvdb_id": row.tvdb_id,
        "season": row.season,
        "title": row.title,
        "year": row.year,
        "poster": tmdb.sized_poster(row.poster),
        "label": now(label_words(row)),
        "size": size,
        "requested_by": [names.get(u, "?") for u in askers],
        "asked_by": [{"name": names.get(a.user_id, "?"), "at": a.created_at.isoformat()} for a in asks],
        "watched": _watchers(db, kind, row.tmdb_id, row.tvdb_id, row.season, files),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "error": row.error,
        # "along": its requester finished it on Watch as you go.
        "reason": row.reason,
    }


def _bin_warning(app, service: str, name: str | None = None) -> str | None:
    try:
        cfg = app.get("/config/mediamanagement") or {}
    except ArrError:
        return None
    if str(cfg.get("recycleBin") or "").strip():
        return None
    name = name or APP_NAME[service]
    return tr(
        "{name}'s Recycling Bin isn't set, so freeing up deletes its files for good. To keep them for a while first, set a folder in {name}, Settings, Media Management, Recycling Bin.",
        name=name,
    )


def _suggestions(db: Session, apps: dict, skip: set) -> list[dict]:
    """Available movies and shows only one person asked for, that only they
    watched, all of it, finished SUGGEST_DAYS or more days ago."""
    cutoff = utcnow() - timedelta(days=SUGGEST_DAYS)
    reqs = db.scalars(
        select(MediaRequest).where(
            MediaRequest.kind.in_(tuple(SERVICE)), MediaRequest.status == STATUS_AVAILABLE
        )
    )
    titles: dict[tuple[str, int], list[MediaRequest]] = {}
    for r in reqs:
        ident = r.tmdb_id if r.kind == KIND_MOVIE else r.tvdb_id
        if ident and (r.kind, ident) not in skip:
            titles.setdefault((r.kind, ident), []).append(r)
    out = []
    for (kind, ident), group in titles.items():
        if len(out) >= MOST_SUGGESTIONS or SERVICE[kind] not in apps:
            continue
        people = set(_askers(db, _requests(db, kind, ident)))
        if len(people) != 1:
            continue
        first = group[0]
        seen = watching.watched_by(db, kind, tmdb_id=first.tmdb_id, tvdb_id=first.tvdb_id)
        if set(seen) != people:
            continue
        (uid,) = people
        mine = seen[uid]
        last = mine["last"] if mine["last"].tzinfo else mine["last"].replace(tzinfo=UTC)
        if mine["partway"] or last > cutoff:
            continue
        item = _arr_item(apps[SERVICE[kind]], kind, ident)
        size, files = _size_and_files(kind, item, None)
        if not item or (kind == KIND_TV and (not files or mine["finished"] < files)):
            continue
        if kind == KIND_MOVIE and not item.get("hasFile"):
            continue
        row = FreeUp(media_kind=kind, tmdb_id=first.tmdb_id, tvdb_id=first.tvdb_id, season=None,
                     title=first.title, year=first.year, poster=first.poster)  # fmt: skip
        entry = _entry(db, row, item)
        entry |= {"id": None, "suggested": True, "size": size}
        out.append(entry)
    return out


def ready_list(db: Session) -> dict:
    """Ready to free up: what waits, suggestions, warnings and the last
    ones decided."""
    apps = {}
    # Every Radarr and Sonarr that isn't 4K (freeing up is of those copies).
    servers: dict[int, tuple[dict, object]] = {}
    for service in SERVICE.values():
        for cfg in config.servers(db, service, False, ready=True):
            servers[cfg["id"]] = (cfg, config.client(service, cfg["url"], cfg["api_key"]))
            if cfg["is_default"] or service not in apps:
                apps[service] = servers[cfg["id"]][1]
    several = {s: sum(1 for c, _ in servers.values() if c["service"] == s) > 1 for s in SERVICE.values()}
    try:
        rows = list(
            db.scalars(select(FreeUp).where(FreeUp.status == FREE_WAITING).order_by(FreeUp.created_at))
        )
        waiting = []
        for row in rows:
            service = SERVICE[row.media_kind]
            ident = row.tmdb_id if row.media_kind == KIND_MOVIE else row.tvdb_id
            app = apps.get(service)
            if several[service]:
                held = servers.get(discover.server_with(db, service, ident).get("id"))
                app = held[1] if held else app
            waiting.append(_entry(db, row, _arr_item(app, row.media_kind, ident) if app else None))
        skip = {
            (r.media_kind, r.tmdb_id if r.media_kind == KIND_MOVIE else r.tvdb_id)
            for r in db.scalars(select(FreeUp).where(FreeUp.season.is_(None), FreeUp.status != FREE_FREED))
        }
        suggested = _suggestions(db, apps, skip) if suggest_on(db) else []
        warnings = [
            w
            for cfg, app in servers.values()
            if (w := _bin_warning(app, cfg["service"], cfg["name"] if several[cfg["service"]] else None))
        ]
    finally:
        for _cfg, app in servers.values():
            app.close()
    done = list(
        db.scalars(
            select(FreeUp)
            .where(FreeUp.status.in_((FREE_FREED, FREE_KEPT)))
            .order_by(FreeUp.decided_at.desc())
            .limit(10)
        )
    )
    deciders = _names(db, [r.decided_by_id for r in done])
    return {
        "waiting": waiting,
        "suggested": suggested,
        "suggest": suggest_on(db),
        "warnings": warnings,
        "done": [
            {
                "id": r.id,
                "label": now(label_words(r)),
                "status": r.status,
                "size": r.freed_bytes,
                "by": deciders.get(r.decided_by_id),
                "at": r.decided_at.isoformat() if r.decided_at else None,
            }
            for r in done
        ],
    }


def waiting_count(db: Session) -> int:
    return db.scalar(select(func.count(FreeUp.id)).where(FreeUp.status == FREE_WAITING)) or 0


# --- deciding -------------------------------------------------------------------------


def _free_movie(app, tmdb_id: int) -> int:
    movie = app.in_library(tmdb_id)
    if not movie:
        raise ArrError(say("Radarr doesn't have that movie any more."), 404)
    size = int(movie.get("sizeOnDisk") or (movie.get("movieFile") or {}).get("size") or 0)
    # Stop looking first, so nothing downloads it again.
    if movie.get("monitored"):
        movie["monitored"] = False
        app.put(f"/movie/{movie['id']}", movie)
    for f in app.get("/moviefile", movieId=movie["id"]) or []:
        if isinstance(f, dict) and f.get("id"):
            app.delete(f"/moviefile/{f['id']}")
    return size


def _delete_episode_files(app, ids: list[int]) -> None:
    try:
        app._call("DELETE", "/episodefile/bulk", json={"episodeFileIds": ids})
    except ArrError as e:
        if e.status not in (404, 405):
            raise
        for i in ids:
            app.delete(f"/episodefile/{i}")


def _free_show(app, tvdb_id: int, season: int | None) -> int:
    series = app.in_library(tvdb_id)
    if not series:
        raise ArrError(say("Sonarr doesn't have that show any more."), 404)
    size, _files = _size_and_files(KIND_TV, series, season)
    # Stop looking first: the show (or the season), then its episodes.
    if season is None:
        series["monitored"] = False
    for s in series.get("seasons") or []:
        if season is None or s.get("seasonNumber") == season:
            s["monitored"] = False
    app.put(f"/series/{series['id']}", series)
    episodes = [e for e in app.get("/episode", seriesId=series["id"]) or [] if isinstance(e, dict)]
    watched = [
        e["id"]
        for e in episodes
        if e.get("monitored") and (season is None or e.get("seasonNumber") == season)
    ]
    if watched:
        app.put("/episode/monitor", {"episodeIds": watched, "monitored": False})
    files = [
        f["id"]
        for f in app.get("/episodefile", seriesId=series["id"]) or []
        if isinstance(f, dict) and f.get("id") and (season is None or f.get("seasonNumber") == season)
    ]
    if files:
        _delete_episode_files(app, files)
    return size or 0


def _end_requests(db: Session, row: FreeUp) -> None:
    """Requests the free-up ended become freed: a whole movie or show's, or
    a show's that asked only for seasons now freed up."""
    kind = row.media_kind
    ident = row.tmdb_id if kind == KIND_MOVIE else row.tvdb_id
    reqs = [r for r in _requests(db, kind, ident) if r.status in ENDED]
    if row.season is not None:
        gone = {
            r.season
            for r in db.scalars(
                select(FreeUp).where(
                    FreeUp.media_kind == KIND_TV, FreeUp.tvdb_id == ident, FreeUp.status == FREE_FREED
                )
            )
        }
        gone.add(row.season)
        # Watch as you go requests go on with their later seasons.
        along = alongs.plan_ids(db, (r.id for r in reqs))
        for r in reqs:
            left = [n for n in r.season_list if n not in gone]
            if r.id in along and left:
                r.seasons = ",".join(str(n) for n in left)
        db.commit()
        if None not in gone:
            reqs = [
                r
                for r in reqs
                if r.status == STATUS_AVAILABLE and r.season_list and set(r.season_list) <= gone
            ]
    for r in reqs:
        old = r.status
        r.status = STATUS_FREED
        r.error = None
        progress.forget(r.id)
        db.commit()
        log.info("Request %s %r: %s -> freed", r.id, r.title, old)
        events.request_changed(db, r, old)


def free(db: Session, admin: User | None, row: FreeUp) -> FreeUp:
    """Approve: Radarr or Sonarr stops looking for it and deletes its files.
    ``admin`` is None only for Watch as you go's finished seasons, once an
    admin turned on freeing those without asking."""
    if row.status != FREE_WAITING:
        raise FreeError(tr("That was already decided."), 409)
    service = SERVICE[row.media_kind]
    cfg = discover.server_with(db, service, row.tmdb_id if row.media_kind == KIND_MOVIE else row.tvdb_id)
    if not config.is_ready(cfg):
        raise FreeError(tr("{service} isn't connected.", service=APP_NAME[service]), 409)
    try:
        with config.client(service, cfg["url"], cfg["api_key"]) as app:
            if row.media_kind == KIND_MOVIE:
                size = _free_movie(app, row.tmdb_id)
            else:
                size = _free_show(app, row.tvdb_id, row.season)
    except ArrError as e:
        row.error = english(e)[:500]
        db.commit()
        log.warning("Freeing up %r failed: %s", label(row), e)
        raise FreeError(str(e), 502) from e
    row.status, row.error = FREE_FREED, None
    row.decided_by_id, row.decided_at, row.freed_bytes = admin.id if admin else None, utcnow(), size
    eventlog.record(db, "freeup.free" if admin else "freeup.along", by=admin, target=_event_name(row))
    db.commit()
    who = f"User {admin.id}" if admin else "Watch as you go (freeing finished seasons is on)"
    log.info("%s freed up %r (%s bytes)", who, label(row), size)
    _end_requests(db, row)
    discover.library_changed(service)
    library.soon()
    return row


def keep(db: Session, admin: User, row: FreeUp) -> FreeUp:
    """Keep it: off the list, and not suggested again."""
    if row.status != FREE_WAITING:
        raise FreeError(tr("That was already decided."), 409)
    row.status, row.decided_by_id, row.decided_at = FREE_KEPT, admin.id, utcnow()
    db.commit()
    log.info("User %s kept %r", admin.id, label(row))
    return row


def decide_suggestion(
    db: Session, admin: User, kind: str, *, tmdb_id=None, tvdb_id=None, free_it: bool
) -> FreeUp:
    """Free up or keep a suggestion (it becomes a free-up nobody asked for)."""
    if kind not in SERVICE:
        raise FreeError(tr("Only movies and shows can be freed up."))
    ident = _ident(kind, tmdb_id, tvdb_id)
    row = _waiting(db, kind, ident, None)
    if row is None:
        _on_server(db, kind, ident, None)
        row = _new(db, kind, ident, None)
        db.add(row)
        db.commit()
    return free(db, admin, row) if free_it else keep(db, admin, row)
