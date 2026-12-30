"""Watch as you go: a long show is downloaded a season or so ahead of where
its requester is, instead of all at once.

- Offered when asking for a show with 4 or more seasons, to a profile linked
  to Plex while watch history is read (services/watching.py). The request
  starts with the first seasons (1 and 2 with one season ahead).
- The "Watch as you go" timer, after each read of watch history: once the
  requester has watched every episode of a season, Sonarr watches and looks
  for the next one, so they stay ``ahead`` seasons ahead (Settings: 1 to 3).
- Seasons they finished go on Ready to free up (services/freeing.py) unless
  someone else is partway through them; nothing is deleted until an admin
  approves it, unless the admin turned on freeing them without asking.
- After ``pause_weeks`` without a play it pauses: Sonarr stops looking for
  the seasons ahead that haven't come yet. The next play picks it up again.
- The request says where it stands: "Season 3 of 38 – next downloads when
  you finish Season 2".
"""

from __future__ import annotations

import logging
from contextlib import ExitStack
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import (
    KIND_TV,
    MEDIA_PLEX,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DOWNLOADING,
    MediaLink,
    MediaRequest,
    Setting,
    User,
    WatchAlong,
    utcnow,
)
from . import config, media, routing, watching
from .arr import ArrError, series_result
from .words import english, tr

log = logging.getLogger(__name__)

AHEAD_KEY = "along_ahead"
PAUSE_KEY = "along_pause_weeks"
AUTO_KEY = "along_auto_free"
DEFAULT_AHEAD = 1
DEFAULT_PAUSE_WEEKS = 3
# Shorter shows are simply asked for whole.
MIN_SEASONS = 4
# Requests it follows: sent on, and not freed, declined or removed.
ACTIVE = (STATUS_APPROVED, STATUS_DOWNLOADING, STATUS_AVAILABLE)


# --- settings ---------------------------------------------------------------------------


def _int(db: Session, key: str, default: int, low: int, high: int) -> int:
    row = db.get(Setting, key)
    try:
        value = int(row.value) if row else default
    except ValueError:
        value = default
    return min(high, max(low, value))


def settings(db: Session) -> dict:
    row = db.get(Setting, AUTO_KEY)
    return {
        "ahead": _int(db, AHEAD_KEY, DEFAULT_AHEAD, 1, 3),
        "pause_weeks": _int(db, PAUSE_KEY, DEFAULT_PAUSE_WEEKS, 1, 52),
        # Off unless an admin turns it on: then finished seasons are freed
        # up without waiting on Ready to free up.
        "auto_free": bool(row and row.value == "1"),
    }


def save_settings(db: Session, *, ahead: int, pause_weeks: int, auto_free: bool) -> dict:
    values = {AHEAD_KEY: str(min(3, max(1, ahead))), PAUSE_KEY: str(min(52, max(1, pause_weeks))),
              AUTO_KEY: "1" if auto_free else "0"}  # fmt: skip
    for key, value in values.items():
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=value))
        else:
            row.value = value
    db.commit()
    return settings(db)


def available(db: Session, user: User | None) -> bool:
    """Whether this profile can ask for Watch as you go: watch history is
    read from Plex, the profile is linked to a Plex account, and its role
    allows it."""
    if user is None or not user.can("along") or KIND_TV not in user.kinds:
        return False
    if not watching.on(db) or not media.ready(MEDIA_PLEX, media.get(db, MEDIA_PLEX)):
        return False
    return (
        db.scalar(select(MediaLink.id).where(MediaLink.kind == MEDIA_PLEX, MediaLink.user_id == user.id))
        is not None
    )


# --- asking for it ----------------------------------------------------------------------


def real_seasons(info: dict) -> list[int]:
    """The show's season numbers, not counting specials."""
    return sorted({s["number"] for s in info.get("seasons") or [] if (s.get("number") or 0) >= 1})


class TooShort(ValueError):
    """A show with too few seasons for Watch as you go, in plain words."""


def first_seasons(db: Session, info: dict) -> list[int]:
    """What a new Watch as you go request asks for: the first season and the
    ones ahead of it. Raises TooShort for a show that's too short."""
    real = real_seasons(info)
    if len(real) < MIN_SEASONS:
        raise TooShort(tr("Watch as you go is for shows with {count} or more seasons.", count=MIN_SEASONS))
    return real[: settings(db)["ahead"] + 1]


def start(db: Session, req: MediaRequest, info: dict, seasons: list[int]) -> WatchAlong:
    plan = WatchAlong(
        request_id=req.id,
        user_id=req.user_id,
        tvdb_id=req.tvdb_id,
        total=len(real_seasons(info)),
        through=max(seasons),
        next_up=min(seasons),
    )
    db.add(plan)
    db.commit()
    log.info("Request %s: Watch as you go, through season %s of %s", req.id, plan.through, plan.total)
    return plan


# --- where it stands --------------------------------------------------------------------


def line(plan: WatchAlong, pause_weeks: int) -> str:
    if plan.done_at:
        return tr("Watch as you go: all {total} seasons watched", total=plan.total)
    if plan.paused_at:
        return tr(
            "Season {through} of {total} – paused after {weeks} weeks without a play; playing Season {next} picks it up again",
            through=plan.through,
            total=plan.total,
            weeks=pause_weeks,
            next=plan.next_up,
        )
    if plan.through >= plan.total:
        return tr(
            "Season {through} of {total} – every season is asked for", through=plan.through, total=plan.total
        )
    return tr(
        "Season {through} of {total} – next downloads when you finish Season {next}",
        through=plan.through,
        total=plan.total,
        next=plan.next_up,
    )


def add_to_requests(db: Session, rows: list[dict]) -> None:
    """Each show request row gets "along" (or None): where its Watch as you
    go stands."""
    ids = [r["id"] for r in rows if r.get("kind") == KIND_TV]
    plans = {}
    if ids:
        plans = {
            p.request_id: p for p in db.scalars(select(WatchAlong).where(WatchAlong.request_id.in_(ids)))
        }
    weeks = settings(db)["pause_weeks"] if plans else DEFAULT_PAUSE_WEEKS
    for r in rows:
        plan = plans.get(r["id"])
        r["along"] = (
            None
            if plan is None
            else {
                "through": plan.through,
                "total": plan.total,
                "next": plan.next_up,
                "paused": plan.paused_at is not None,
                "done": plan.done_at is not None,
                "line": line(plan, weeks),
            }
        )


def plan_ids(db: Session, request_ids) -> set[int]:
    """Which of these requests are Watch as you go."""
    ids = list(request_ids)
    if not ids:
        return set()
    return set(db.scalars(select(WatchAlong.request_id).where(WatchAlong.request_id.in_(ids))))


# --- the timer ----------------------------------------------------------------------------


def _finished(mine: dict | None, number: int, season: dict) -> bool:
    """Whether every episode of the season was watched to the end."""
    of = season.get("episodes") or 0
    if not mine or of <= 0:
        return False
    done = sum(1 for (s, _e), fin in mine["episodes"].items() if s == number and fin)
    return done >= of


def _others_watching(
    db: Session, plan: WatchAlong, req: MediaRequest, number: int, season: dict, since
) -> bool:
    """Someone else has played this season lately and not finished it."""
    everyone = watching.watched_by(db, KIND_TV, tvdb_id=plan.tvdb_id, tmdb_id=req.tmdb_id)
    for uid, theirs in everyone.items():
        if uid == plan.user_id or theirs["last"] < since:
            continue
        if any(s == number for (s, _e) in theirs["episodes"]) and not _finished(theirs, number, season):
            return True
    return False


def _ask(app, cfg: dict, item: dict, numbers: list[int]) -> None:
    """Sonarr watches these seasons and looks for them."""
    app.add(
        item,
        numbers,
        root_folder=cfg["root_folder"],
        quality_profile_id=cfg["quality_profile_id"],
        tags=routing.server_tags(cfg),
    )


def _stop_looking(app, item: dict, numbers: list[int]) -> None:
    """Sonarr stops looking for these seasons (they have no files yet)."""
    changed = False
    for s in item.get("seasons") or []:
        if s.get("seasonNumber") in numbers and s.get("monitored"):
            s["monitored"] = False
            changed = True
    if changed:
        app.put(f"/series/{item['id']}", item)


def _list_finished(
    db: Session, plan: WatchAlong, req: MediaRequest, seasons: dict, finished: set, prefs: dict
) -> None:
    from . import freeing

    since = utcnow() - timedelta(weeks=prefs["pause_weeks"])
    listed = plan.listed_seasons
    for n in sorted(finished - listed):
        if not seasons[n].get("have"):
            listed.add(n)
            continue
        if _others_watching(db, plan, req, n, seasons[n], since):
            continue
        freeing.add_finished(db, req, n, auto=prefs["auto_free"])
        listed.add(n)
    plan.listed = ",".join(str(n) for n in sorted(listed))


def _step(db: Session, app, cfg: dict, plan: WatchAlong, req: MediaRequest, prefs: dict) -> str | None:
    """One plan, once. Returns what changed, for the log."""
    item = app.in_library(plan.tvdb_id)
    if not item:
        return None
    info = series_result(item)
    seasons = {s["number"]: s for s in info["seasons"] if (s.get("number") or 0) >= 1}
    real = sorted(seasons)
    if not real:
        return None
    plan.total = len(real)
    mine = watching.watched_by(db, KIND_TV, tvdb_id=plan.tvdb_id, tmdb_id=req.tmdb_id).get(plan.user_id)
    finished = {n for n in real if _finished(mine, n, seasons[n])}
    _list_finished(db, plan, req, seasons, finished, prefs)
    left = [n for n in real if n not in finished]
    if not left:
        if plan.done_at is None:
            plan.done_at = utcnow()
            return "all watched"
        return None
    plan.done_at = None
    plan.next_up = left[0]
    now = utcnow()
    last = max(mine["last"], plan.created_at) if mine else plan.created_at
    idle = now - last > timedelta(weeks=prefs["pause_weeks"])
    ahead = [n for n in real if plan.next_up < n <= plan.through]
    if idle:
        if plan.paused_at is None:
            plan.paused_at = now
            _stop_looking(app, item, [n for n in ahead if not seasons[n].get("have")])
            return "paused"
        return None
    said = None
    if plan.paused_at is not None:
        plan.paused_at = None
        waiting = [n for n in ahead if not seasons[n].get("complete")]
        if waiting:
            _ask(app, cfg, item, waiting)
        said = "picked up again"
    at = real.index(plan.next_up)
    want = real[: at + prefs["ahead"] + 1]
    new = [n for n in want if n > plan.through]
    if new:
        _ask(app, cfg, item, new)
        # Seasons freed up since aren't waited for again.
        kept = [n for n in req.season_list if n >= plan.next_up or seasons.get(n, {}).get("have")]
        req.seasons = ",".join(str(n) for n in sorted(set(kept) | set(new)))
        plan.through = max(want)
        if req.status == STATUS_AVAILABLE:
            # Tracking follows it again until the new season is in.
            req.status = STATUS_APPROVED
        said = f"asked for season {', '.join(str(n) for n in new)}"
    return said


def run(db: Session) -> dict:
    """Every Watch as you go request, once. Returns counts."""
    out = {"plans": 0, "changed": 0}
    plans = list(db.scalars(select(WatchAlong).order_by(WatchAlong.id)))
    if not plans:
        return out
    if not config.servers(db, "sonarr", ready=True) or not watching.on(db):
        return out
    prefs = settings(db)
    # Each show on the Sonarr its request went to.
    with ExitStack() as stack:
        apps: dict = {}
        for plan in plans:
            req = db.get(MediaRequest, plan.request_id)
            if req is None or req.status not in ACTIVE:
                continue
            cfg = config.for_request(db, req)
            if not config.is_ready(cfg):
                continue
            if cfg["id"] not in apps:
                apps[cfg["id"]] = stack.enter_context(config.client("sonarr", cfg["url"], cfg["api_key"]))
            app = apps[cfg["id"]]
            out["plans"] += 1
            try:
                said = _step(db, app, cfg, plan, req, prefs)
            except ArrError as e:
                plan.error = english(e)[:500]
                db.commit()
                log.info("Watch as you go, request %s: %s", req.id, e)
                continue
            plan.error = None
            db.commit()
            if said:
                out["changed"] += 1
                log.info("Watch as you go, request %s %r: %s", req.id, req.title, said)
    return out


def run_now() -> dict:
    """The timer."""
    with SessionLocal() as db:
        return run(db)
