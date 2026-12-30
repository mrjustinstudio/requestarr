"""Single episodes of a show.

A season's episodes, each with its own badge (Available, Downloading, Not
released yet, Searching, Pending approval or Missing), for a title page;
and the episodes a request asks for: picked one by one, every aired
episode of a season that isn't on the server ("Missing this season"), or
the same across the whole show ("All missing episodes").

Sonarr's list is used when Sonarr has the show. Otherwise TMDB's, by the
show's TMDB number; TMDB and TVDB (Sonarr's) number episodes the same way
for nearly every show.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KIND_TV, OPEN_STATUSES, STATUS_PENDING, MediaRequest, User
from . import config, followers, progress, tmdb
from .arr import ArrError
from .words import tr

# How many seasons "All missing episodes" reads from TMDB for a show Sonarr
# doesn't have, at most.
MAX_SEASONS = 60


class EpisodeProblem(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _air_date(value) -> str | None:
    """Sonarr's airDateUtc or TMDB's air_date as YYYY-MM-DD."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def _aired(row: dict, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    raw = row.get("_air_utc")
    if isinstance(raw, str) and raw:
        try:
            when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            return when <= now
        except ValueError:
            pass
    day = row.get("air_date")
    return bool(day) and day <= now.date().isoformat()


def _from_sonarr(e: dict) -> dict:
    return {
        "id": e.get("id"),
        "season": e["seasonNumber"],
        "episode": e["episodeNumber"],
        "title": e.get("title") or "",
        "air_date": _air_date(e.get("airDateUtc") or e.get("airDate")),
        "_air_utc": e.get("airDateUtc"),
        "has_file": bool(e.get("hasFile")),
        "monitored": bool(e.get("monitored")),
    }


def _from_tmdb(season: int, e: dict) -> dict | None:
    n = e.get("episode_number")
    if not isinstance(n, int):
        return None
    return {
        "id": None,
        "season": season,
        "episode": n,
        "title": e.get("name") or "",
        "air_date": _air_date(e.get("air_date")),
        "_air_utc": None,
        "has_file": False,
        "monitored": False,
    }


class Show:
    """A show's episodes as Sonarr (or else TMDB) lists them, and what's
    downloading."""

    def __init__(self, in_library: bool, rows: list[dict], queue: list[dict]):
        self.in_library = in_library
        self.rows = sorted(rows, key=lambda r: (r["season"], r["episode"]))
        self.queue = queue

    def season(self, n: int) -> list[dict]:
        return [r for r in self.rows if r["season"] == n]

    def get(self, season: int, episode: int) -> dict | None:
        return next((r for r in self.rows if r["season"] == season and r["episode"] == episode), None)

    def queued(self, row: dict) -> list[dict]:
        if row.get("id") is None:
            return []
        out = []
        for item in self.queue:
            if not isinstance(item, dict):
                continue
            ep_id = item.get("episodeId") or (item.get("episode") or {}).get("id")
            if ep_id == row["id"]:
                out.append(item)
        return out


def _tmdb_rows(db: Session, tvdb_id: int, tmdb_id: int | None, seasons: list[int]) -> list[dict]:
    key = tmdb.get_key(db)
    if not key:
        raise EpisodeProblem(tr("Episodes of a show Sonarr doesn't have yet need a TMDB key."), 409)
    rows: list[dict] = []
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
            if not tmdb_id:
                found = tm.tv_by_tvdb(tvdb_id)
                if not found:
                    raise EpisodeProblem(
                        tr("TMDB doesn't know that show, so its episodes can't be listed."), 404
                    )
                tmdb_id = found[0]
            if not seasons:
                info = tm.get(f"/tv/{tmdb_id}", language="en-US") or {}
                seasons = sorted(
                    s["season_number"]
                    for s in info.get("seasons") or []
                    if isinstance(s, dict)
                    and isinstance(s.get("season_number"), int)
                    and s["season_number"] > 0
                )[:MAX_SEASONS]
            for n in seasons:
                for e in tm.season(tmdb_id, n):
                    row = _from_tmdb(n, e)
                    if row:
                        rows.append(row)
    except tmdb.TmdbNotFound as e:
        raise EpisodeProblem(tr("TMDB doesn't list that season."), 404) from e
    except tmdb.TmdbError as e:
        raise EpisodeProblem(str(e), 502) from e
    return rows


def load(db: Session, tvdb_id: int, tmdb_id: int | None = None, seasons: list[int] | None = None) -> Show:
    """The show's episodes (only ``seasons``' when given; every season but
    the specials otherwise)."""
    from . import discover

    cfg = discover.server_with(db, "sonarr", tvdb_id)
    if not config.is_ready(cfg):
        raise EpisodeProblem(tr("Sonarr isn't connected, so shows can't be requested yet."), 503)
    try:
        with config.client("sonarr", cfg["url"], cfg["api_key"]) as app:
            show = app.in_library(tvdb_id)
            if show:
                if seasons and len(seasons) == 1:
                    raw = app.get("/episode", seriesId=show["id"], seasonNumber=seasons[0]) or []
                else:
                    raw = app.get("/episode", seriesId=show["id"]) or []
                queue = app.get("/queue/details", seriesId=show["id"], includeEpisode="true") or []
            else:
                raw, queue = None, []
    except ArrError as e:
        raise EpisodeProblem(str(e), 502) from e
    if raw is None:
        return Show(False, _tmdb_rows(db, tvdb_id, tmdb_id, list(seasons or [])), [])
    rows = [
        _from_sonarr(e)
        for e in raw
        if isinstance(e, dict)
        and isinstance(e.get("seasonNumber"), int)
        and isinstance(e.get("episodeNumber"), int)
    ]
    if seasons:
        rows = [r for r in rows if r["season"] in seasons]
    else:
        rows = [r for r in rows if r["season"] > 0]
    return Show(True, rows, queue if isinstance(queue, list) else [])


def open_requests(db: Session, tvdb_id: int) -> list[MediaRequest]:
    """Requests for this show still on their way (not better copies)."""
    stmt = select(MediaRequest).where(
        MediaRequest.kind == KIND_TV,
        MediaRequest.tvdb_id == tvdb_id,
        MediaRequest.status.in_(OPEN_STATUSES),
        MediaRequest.redo.is_(False),
    )
    return list(db.scalars(stmt))


def covering(reqs: list[MediaRequest], season: int, episode: int) -> list[MediaRequest]:
    """The open requests that ask for this episode: its whole season, or it."""
    return [r for r in reqs if season in r.full_seasons or episode in r.episode_map.get(season, [])]


def _badge(show: Show, row: dict, reqs: list[MediaRequest]) -> dict:
    if row["has_file"]:
        return progress.public(progress._entry("available"))
    queued = show.queued(row)
    if queued:
        return progress.public(progress._entry(**progress.arr_queue(queued)))
    if not _aired(row):
        return progress.public(progress._entry("unreleased", release=row["air_date"]))
    if reqs:
        if all(r.status == STATUS_PENDING for r in reqs):
            return progress.public(progress._entry("pending"))
        return progress.public(progress._entry("searching"))
    if row["monitored"]:
        return progress.public(progress._entry("searching"))
    return progress.public(progress._entry("missing"))


def season(db: Session, user: User, tvdb_id: int, number: int, tmdb_id: int | None = None) -> dict:
    """One season's episodes with their badges, for a show's title page.
    ``missing``: how many could be asked for with "Missing this season"."""
    show = load(db, tvdb_id, tmdb_id, [number])
    reqs = open_requests(db, tvdb_id)
    mine = followers.mine_ids(db, user)
    episodes = []
    for row in show.season(number):
        asked = covering(reqs, number, row["episode"])
        badge = _badge(show, row, asked)
        episodes.append(
            {
                "episode": row["episode"],
                "title": row["title"],
                "air_date": row["air_date"],
                "badge": badge,
                "has_file": row["has_file"],
                # Free to tick: not on the server and nobody asked for it.
                "free": not row["has_file"] and not asked,
                "mine": any(r.id in mine for r in asked),
                "joinable": bool(asked) and not any(r.id in mine for r in asked),
            }
        )
    missing = sum(
        1 for e, row in zip(episodes, show.season(number), strict=True) if e["free"] and _aired(row)
    )
    return {"season": number, "in_library": show.in_library, "episodes": episodes, "missing": missing}


def resolve(
    db: Session,
    tvdb_id: int,
    tmdb_id: int | None,
    *,
    picks: dict[int, list[int]] | None = None,
    missing: int | str | None = None,
    title: str = "That show",
) -> tuple[dict[int, list[int]], list[MediaRequest]]:
    """The episodes a request asks for that nobody has asked for yet, and
    the open requests that already ask for the rest (to join)."""
    if picks:
        show = load(db, tvdb_id, tmdb_id, sorted(picks))
        candidates = []
        for season_no, numbers in sorted(picks.items()):
            for n in numbers:
                row = show.get(season_no, n)
                if row is None:
                    raise EpisodeProblem(
                        tr(
                            "Season {season} of {title} has no episode {episode}.",
                            season=season_no,
                            title=title,
                            episode=n,
                        ),
                        422,
                    )
                if row["has_file"]:
                    raise EpisodeProblem(
                        tr(
                            "Season {season}, episode {episode} of {title} is already on the server.",
                            season=season_no,
                            episode=n,
                            title=title,
                        )
                    )
                candidates.append(row)
    elif missing == "all":
        show = load(db, tvdb_id, tmdb_id)
        candidates = [r for r in show.rows if not r["has_file"] and _aired(r)]
    elif isinstance(missing, int):
        show = load(db, tvdb_id, tmdb_id, [missing])
        if not show.season(missing):
            raise EpisodeProblem(tr("{title} has no season {season}.", title=title, season=missing), 422)
        candidates = [r for r in show.season(missing) if not r["has_file"] and _aired(r)]
    else:
        raise EpisodeProblem(tr("Pick at least one episode."), 422)
    reqs = open_requests(db, tvdb_id)
    wanted: dict[int, list[int]] = {}
    joining: dict[int, MediaRequest] = {}
    for row in candidates:
        asked = covering(reqs, row["season"], row["episode"])
        if asked:
            for r in asked:
                joining[r.id] = r
        else:
            wanted.setdefault(row["season"], []).append(row["episode"])
    if not wanted and not joining:
        if missing == "all":
            raise EpisodeProblem(
                tr("Every episode of {title} that's out is on the server already.", title=title)
            )
        if missing is not None:
            raise EpisodeProblem(
                tr("Every episode of season {season} that's out is on the server already.", season=missing)
            )
        raise EpisodeProblem(tr("Pick at least one episode."), 422)
    return {s: sorted(set(n)) for s, n in sorted(wanted.items())}, list(joining.values())
