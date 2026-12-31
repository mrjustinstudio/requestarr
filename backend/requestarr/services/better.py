"""Get a better copy: someone asks for a new copy of a movie, or of a show's
episodes, that's on the server but not good enough (poor quality, the wrong
language, missing subtitles, the wrong file).

- It's a request marked ``redo``, so it waits on Approvals like any other
  (admins and request managers decide), unless the profile auto-approves
  that kind. Its status badge follows the new copy: Searching, Downloading,
  Importing, Available.
- Sending it runs a problem report's Search again (services/problems.py):
  the release the copy came from is marked failed, so Radarr or Sonarr
  blocklists it; the copy is deleted (they won't take another of the same
  quality while it's there); then they search.
- Each one makes a problem report too, so the history is in one place. The
  report closes by itself when the new copy lands. The request carries the
  alerts, so the report stays quiet.
- Everyone but admins can ask for ``per_day`` of them a day (Settings,
  Request limits).
- When nothing has been found an hour after the search started, the person
  is told once. Radarr or Sonarr keeps looking.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from .. import limits
from ..models import (
    KIND_MOVIE,
    KIND_TV,
    PROBLEM_ACTIVE,
    PROBLEM_OPEN,
    PROBLEM_RESOLVED,
    PROBLEM_WONTFIX,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_PENDING,
    MediaRequest,
    Problem,
    User,
    utcnow,
)
from . import config, events, problem_files, problems, progress
from .arr import ArrError, movie_result, series_result
from .words import keep, say, tr, tr_n

log = logging.getLogger(__name__)

KINDS = (KIND_MOVIE, KIND_TV)
SERVICE = {KIND_MOVIE: "radarr", KIND_TV: "sonarr"}
# What's wrong, in the order the form lists them. The keys are problem
# report types, so the report reads the same on Problems.
REASONS: dict[str, str] = {
    "quality": keep("Bad quality"),
    "audio": keep("Wrong language"),
    "subtitles": keep("Missing or wrong subtitles"),
    "wrong": keep("Wrong file"),
    "other": keep("Something else"),
}
NOTE_NEEDED = {"other"}
NOTE_MAX = 1000
# Still being looked for after this long: tell the person, once.
NOT_FOUND_AFTER = timedelta(hours=1)
NOT_FOUND = "not_found"
# A better copy of the same thing can't be asked for twice while one of
# these is open.
OPEN = (STATUS_PENDING, STATUS_APPROVED, STATUS_DOWNLOADING, STATUS_FAILED)


class BetterProblem(Exception):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


def reasons() -> list[dict]:
    return [{"type": k, "label": tr(v), "note_needed": k in NOTE_NEEDED} for k, v in REASONS.items()]


def reason_of(req: MediaRequest) -> dict | None:
    """{type, label, note} for a better-copy request (kept in ``details``)."""
    if not req.redo:
        return None
    try:
        saved = json.loads(req.details) if req.details else {}
    except ValueError:
        saved = {}
    kind = saved.get("reason") if isinstance(saved, dict) else None
    return {
        "type": kind,
        "label": REASONS.get(kind or "", keep("Better copy")),
        "note": saved.get("note") if isinstance(saved, dict) else None,
    }


# --- how many a day -----------------------------------------------------------------


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def allowance(db: Session, user: User, now: datetime | None = None) -> dict:
    """{per_day, used, left, next_at}: ``left`` is None for no limit (admins)."""
    per_day = limits.better_per_day(db)
    now = now or utcnow()
    since = now - timedelta(days=1)
    mine = (
        MediaRequest.user_id == user.id,
        MediaRequest.redo.is_(True),
        MediaRequest.created_at >= since,
    )
    used = int(db.scalar(select(func.count()).select_from(MediaRequest).where(*mine)) or 0)
    if user.is_admin:
        return {"per_day": None, "used": used, "left": None, "next_at": None}
    left = max(0, per_day - used)
    next_at = None
    if per_day and not left:
        oldest = db.scalar(select(func.min(MediaRequest.created_at)).where(*mine))
        if oldest is not None:
            next_at = (_aware(oldest) + timedelta(days=1)).isoformat()
    return {"per_day": per_day, "used": used, "left": left, "next_at": next_at}


def _check_allowance(db: Session, user: User) -> None:
    got = allowance(db, user)
    if got["left"] is None or got["left"] > 0:
        return
    if not got["per_day"]:
        raise BetterProblem(tr("Asking for better copies is turned off. Report a problem instead."), 403)
    if got["next_at"]:
        raise BetterProblem(
            tr_n(
                got["per_day"],
                "You've asked for your {n} better copy for today. You can ask again {when}.",
                "You've asked for your {n} better copies for today. You can ask again {when}.",
                when=limits.when_words(got["next_at"]),
            ),
            429,
        )
    raise BetterProblem(
        tr_n(
            got["per_day"],
            "You've asked for your {n} better copy for today.",
            "You've asked for your {n} better copies for today.",
        ),
        429,
    )


# --- asking -------------------------------------------------------------------------


def _client(db: Session, kind: str, ident: int | None = None):
    service = SERVICE[kind]
    cfg = problems._server(db, kind, ident)
    if not config.is_ready(cfg):
        raise BetterProblem(tr("{service} isn't connected.", service=service.title()), 503)
    return config.client(service, cfg["url"], cfg["api_key"])


def _on_server(db: Session, kind: str, body: dict) -> tuple[dict, list[int]]:
    """What's there now, as Radarr or Sonarr says, and for TV the episode
    numbers to replace (the ones asked for, or every one with a file in
    the season)."""
    nothing = BetterProblem(tr("That isn't on the server, so there's nothing to replace."), 404)
    try:
        with _client(db, kind, body.get("tmdb_id") if kind == KIND_MOVIE else body.get("tvdb_id")) as app:
            if kind == KIND_MOVIE:
                if not body.get("tmdb_id"):
                    raise BetterProblem(tr("Which movie? (tmdb_id is missing)"), 422)
                found = app.in_library(body["tmdb_id"])
                if not found or not found.get("hasFile"):
                    raise nothing
                info = movie_result(found)
                return {
                    "title": info["title"],
                    "year": info["year"],
                    "poster": info["poster"],
                    "tmdb_id": info["tmdb_id"],
                    "imdb_id": info["imdb_id"],
                }, []
            if not body.get("tvdb_id"):
                raise BetterProblem(tr("Which show? (tvdb_id is missing)"), 422)
            season = body.get("season")
            if not isinstance(season, int) or season < 0:
                raise BetterProblem(tr("Pick a season."), 422)
            show = app.in_library(body["tvdb_id"])
            if not show:
                raise nothing
            rows = app.get("/episode", seriesId=show["id"], seasonNumber=season) or []
    except ArrError as e:
        raise BetterProblem(str(e), 502) from e
    there = {
        e["episodeNumber"]: e for e in rows if isinstance(e, dict) and isinstance(e.get("episodeNumber"), int)
    }
    with_files = sorted(n for n, e in there.items() if e.get("hasFile"))
    asked = sorted({int(n) for n in body.get("episodes") or []})
    for n in asked:
        if n not in there:
            raise BetterProblem(
                tr("Season {season} has no episode {episode}.", season=season, episode=n), 422
            )
        if not there[n].get("hasFile"):
            raise BetterProblem(
                tr("Episode {episode} isn't on the server, so there's nothing to replace.", episode=n), 422
            )
    episodes = asked or with_files
    if not episodes:
        raise BetterProblem(tr("Season {season} has nothing on the server to replace.", season=season), 404)
    info = series_result(show)
    return {
        "title": info["title"],
        "year": info["year"],
        "poster": info["poster"],
        "tvdb_id": info["tvdb_id"],
        "tmdb_id": info["tmdb_id"],
        "imdb_id": info["imdb_id"],
    }, episodes


def _already(db: Session, kind: str, ident, season: int | None, episodes: list[int]) -> MediaRequest | None:
    """An open better copy of the same movie, or of any of these episodes
    (any in the season when ``episodes`` is empty)."""
    if not ident:
        return None
    stmt = select(MediaRequest).where(
        MediaRequest.redo.is_(True), MediaRequest.kind == kind, MediaRequest.status.in_(OPEN)
    )
    if kind == KIND_MOVIE:
        return db.scalars(stmt.where(MediaRequest.tmdb_id == ident)).first()
    for req in db.scalars(stmt.where(MediaRequest.tvdb_id == ident)):
        theirs = set(req.episode_map.get(season, []))
        if theirs and (not episodes or theirs & set(episodes)):
            return req
    return None


def ask(db: Session, user: User, body: dict) -> MediaRequest:
    """Ask for a better copy. ``body``: kind, tmdb_id or tvdb_id, reason,
    note, and for TV the season and (optional) episodes. Two at once take
    turns (requesting.one_at_a_time), so one copy is asked for, not two."""
    from . import requesting  # requesting sends better copies through here

    kind = body.get("kind")
    try:
        title = body.get("tmdb_id") if kind == KIND_MOVIE else body.get("tvdb_id")
        with requesting.one_at_a_time(kind if isinstance(kind, str) else None, title):
            return _ask(db, user, body)
    except requesting.RequestProblem as e:
        raise BetterProblem(str(e), e.status_code) from e


def _ask(db: Session, user: User, body: dict) -> MediaRequest:
    kind = body.get("kind")
    if kind not in KINDS:
        raise BetterProblem(tr("Better copies are for movies and TV shows."), 422)
    if kind not in user.kinds or not user.can("better"):
        from . import roles

        raise BetterProblem(
            tr(roles.NOT_ALLOWED["better"]) if not user.can("better") else roles.cant_ask(kind),
            403,
        )
    reason = body.get("reason")
    if reason not in REASONS:
        raise BetterProblem(tr("Pick what's wrong with it."), 422)
    note = (body.get("note") or "").strip()[:NOTE_MAX] or None
    if reason in NOTE_NEEDED and not note:
        raise BetterProblem(tr("Say a few words about what's wrong."), 422)
    _check_allowance(db, user)
    season = body.get("season") if kind == KIND_TV else None
    ident = body.get("tmdb_id") if kind == KIND_MOVIE else body.get("tvdb_id")
    asked = [int(n) for n in body.get("episodes") or []]
    # Before looking: the copy being replaced is gone from there meanwhile.
    taken = _already(db, kind, ident, season, asked)
    if taken:
        raise BetterProblem(tr("A better copy of {title} has already been asked for.", title=taken.title))
    item, episodes = _on_server(db, kind, body)
    p = Problem(
        user_id=user.id,
        type=reason,
        note=note,
        status=PROBLEM_OPEN,
        kind=kind,
        title=item["title"],
        year=item["year"],
        poster=item["poster"],
        tmdb_id=item.get("tmdb_id") if kind == KIND_MOVIE else None,
        tvdb_id=item.get("tvdb_id"),
        season=season,
        episodes=",".join(str(n) for n in episodes) or None,
    )
    req = MediaRequest(
        user_id=user.id,
        kind=kind,
        title=item["title"],
        year=item["year"],
        poster=item["poster"],
        tmdb_id=item.get("tmdb_id"),
        tvdb_id=item.get("tvdb_id"),
        imdb_id=item.get("imdb_id"),
        seasons=str(season) if kind == KIND_TV else None,
        episodes=json.dumps({str(season): episodes}) if kind == KIND_TV else None,
        details=json.dumps({"reason": reason, "note": note}),
        redo=True,
        # Doesn't count toward request limits: it has its own a day.
        units=0,
        status=STATUS_PENDING,
    )
    db.add(req)
    db.flush()
    p.request_id = req.id
    p.history = json.dumps(
        [{"at": utcnow().isoformat(), "status": PROBLEM_OPEN, "by": user.id, "note": None, "via": "better"}]
    )
    db.add(p)
    db.commit()
    log.info(
        "Request %s: user %s asked for a better copy of %s %r (%s)",
        req.id,
        user.id,
        kind,
        req.title,
        reason,
    )
    from . import requesting  # requesting sends better copies through here

    if user.auto_approves(kind):
        requesting.approve(db, req, user)
    events.request_created(db, req)
    problem_files.refresh(db)
    return req


# --- sending, and keeping the report in step ----------------------------------------------


def problem_for(db: Session, req: MediaRequest) -> Problem | None:
    return db.scalars(select(Problem).where(Problem.request_id == req.id).order_by(Problem.id)).first()


def send(db: Session, req: MediaRequest) -> dict:
    """Approving a better copy: block and delete the copy there, and search.
    Raises ArrError so the request is marked failed with the reason."""
    p = problem_for(db, req)
    if p is None:
        raise ArrError(say("Its problem report is gone, so there's nothing to replace."))
    by = db.get(User, req.decided_by_id) if req.decided_by_id else None
    if by is None:
        raise ArrError(say("Nobody approved it."))
    if p.status not in PROBLEM_ACTIVE:
        # Sent again after failing: the report was closed meanwhile.
        p.status = PROBLEM_OPEN
    try:
        problems.search(db, p, by)
    except problems.ProblemError as e:
        raise ArrError(str(e)) from e
    progress.note(req.id, "searching")
    return {"id": p.fix_arr_id}


def state(app, req: MediaRequest) -> str:
    """Tracking: where a better copy stands. Available once every copy it
    replaces is new (the report's check, services/problems.py)."""
    db = object_session(req)
    p = problem_for(db, req) if db is not None else None
    if p is None or p.fix_at is None or not p.fix_arr_id:
        progress.note(req.id, "searching")
        return STATUS_APPROVED
    if p.status == PROBLEM_RESOLVED or problems.ARRIVED[req.kind](app, p):
        return STATUS_AVAILABLE
    if req.kind == KIND_MOVIE:
        queue = app.get("/queue/details", movieId=p.fix_arr_id) or []
    else:
        watched = {int(i) for i in (p.fix_episodes or "").split(",") if i.strip().isdigit()}
        queue = [
            q
            for q in app.get("/queue/details", seriesId=p.fix_arr_id, includeEpisode="true") or []
            if isinstance(q, dict) and (q.get("episodeId") or (q.get("episode") or {}).get("id")) in watched
        ]
    if queue:
        progress.note_from(req.id, progress.arr_queue(queue))
        return STATUS_DOWNLOADING
    progress.note(req.id, "searching")
    return STATUS_APPROVED


def closed(db: Session, req: MediaRequest, why: str, by: User | None) -> None:
    """The request was declined or cancelled: close its report the same way."""
    p = problem_for(db, req)
    if p is None or p.status not in PROBLEM_ACTIVE:
        return
    p.status = PROBLEM_WONTFIX
    p.answer = why[:1000]
    p.resolved_by_id = by.id if by else None
    p.resolved_at = utcnow()
    problems._log(p, PROBLEM_WONTFIX, by.id if by else None, p.answer, "better")
    db.commit()
    problem_files.refresh(db)


def is_quiet(db: Session, p: Problem) -> bool:
    """A better copy's report: its request does the telling."""
    if not p.request_id:
        return False
    req = db.get(MediaRequest, p.request_id)
    return bool(req and req.redo)


def still_looking(db: Session, req: MediaRequest, now: datetime | None = None) -> bool:
    """Tracking found a better copy still being looked for. An hour after
    the search started, tell the person once (their report remembers).
    Returns whether it told them."""
    now = now or utcnow()
    if not req.redo or not req.sent_at or _aware(req.sent_at) + NOT_FOUND_AFTER > now:
        return False
    p = problem_for(db, req)
    if p is None or any(r.get("via") == NOT_FOUND for r in problems.history(p)):
        return False
    app = SERVICE[req.kind].title()
    problems._log(p, p.status, None, f"Nothing found yet. {app} keeps looking.", NOT_FOUND)
    db.commit()
    log.info("Request %s: no better copy found yet", req.id)
    events.better_copy_not_found(db, req)
    return True
