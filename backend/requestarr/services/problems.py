"""Problem reports: something on the server is wrong (no sound, the wrong
language, missing subtitles or episodes, a file that won't play or open).

People report one of their requests, or anything on the server from its
page or from search. The title and ids are always taken from the request
or from Radarr/Sonarr/Bindarr/Arcadarr, never from the browser.

Each report goes Open -> In progress -> Fixed, or Can't fix (with the
reason). The person who reported it is told at In progress and at the end.
Every change is kept in the report's history, and problem_files keeps a
copy of all reports in the data folder.

An admin fixes a report in one of three ways:
- Mark fixed, with a note. The person who reported it is told.
- Pick a replacement (movies and TV): Radarr's or Sonarr's list of other
  copies. Picking one downloads it, blocks the release the bad copy came
  from, and deletes the bad file (Radarr and Sonarr won't bring in a copy
  of the same quality while it's there).
- Search again (movies and TV): blocks the bad copy's release, deletes the
  bad file, and lets Radarr or Sonarr choose.
After either, the report closes by itself once a new copy arrives (checked
with requests' tracking), and the person who reported it is told.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    KIND_BOOK,
    KIND_COMIC,
    KIND_GAME,
    KIND_MOVIE,
    KIND_TV,
    PROBLEM_ACTIVE,
    PROBLEM_CLOSED,
    PROBLEM_OPEN,
    PROBLEM_RESOLVED,
    PROBLEM_WONTFIX,
    PROBLEM_WORKING,
    MediaRequest,
    Problem,
    User,
    utcnow,
)
from . import config, events, problem_files
from .arr import ArrError, movie_result, series_result

log = logging.getLogger(__name__)

AV = (KIND_MOVIE, KIND_TV)
READ = (KIND_BOOK, KIND_COMIC)
ALL = (KIND_MOVIE, KIND_TV, KIND_BOOK, KIND_COMIC, KIND_GAME)


def _same(kinds, words: str) -> dict[str, str]:
    return dict.fromkeys(kinds, words)


# Each reason, in the order the form lists them: its words for each kind it
# fits. "other" (type your own) fits everything and needs a note.
REASONS: dict[str, dict[str, str]] = {
    "sound": _same(AV, "No sound, or sound out of sync"),
    "audio": _same(AV, "Wrong language"),
    "subtitles": _same(AV, "Missing or wrong subtitles"),
    "picture": _same(AV, "Bad picture"),
    "play": _same(AV, "Won't play, or stops partway")
    | _same(READ, "Won't open")
    | {KIND_GAME: "Won't start"},
    "wrong": {
        KIND_MOVIE: "Wrong movie",
        KIND_TV: "Wrong show or episode",
        KIND_BOOK: "Wrong book",
        KIND_COMIC: "Wrong issue",
        KIND_GAME: "Wrong game or region",
    },
    "episodes": {KIND_TV: "Missing episodes"},
    "pages": {KIND_BOOK: "Pages or chapters missing", KIND_COMIC: "Pages missing"},
    "quality": _same(READ, "Bad quality"),
    "discs": {KIND_GAME: "Missing discs"},
    "other": _same(ALL, "Something else"),
}
# The words when the kind isn't known, and for older apps that show one
# label per reason. Older reports' reasons ("quality" for a movie) read
# with these too.
LABELS = {
    "sound": "No sound, or sound out of sync",
    "audio": "Wrong language",
    "subtitles": "Missing or wrong subtitles",
    "picture": "Bad picture",
    "play": "Won't play or open",
    "wrong": "Wrong file",
    "episodes": "Missing episodes",
    "pages": "Pages or chapters missing",
    "quality": "Bad quality",
    "discs": "Missing discs",
    "other": "Something else",
}
NOTE_NEEDED = {"other"}
SERVICE = {
    KIND_MOVIE: "radarr",
    KIND_TV: "sonarr",
    KIND_BOOK: "bindarr",
    KIND_GAME: "arcadarr",
    KIND_COMIC: "bindarr",
}
# 1:12:30, 72:30 or 12:30: hours optional, then minutes, then two-digit seconds.
TIME = re.compile(r"^(?:(\d{1,2}):)?(\d{1,3}):([0-5]\d)$")
# "When does it happen?" in words ("the whole episode") is kept up to here.
AT_MAX = 200
FIXES = ("replace", "search")


def type_label(ptype: str, kind: str | None) -> str:
    return REASONS.get(ptype, {}).get(kind or "") or LABELS.get(ptype, ptype)


def types() -> list[dict]:
    return [
        {
            "type": t,
            "label": LABELS[t],
            "labels": words,
            "kinds": sorted(words),
            "note_needed": t in NOTE_NEEDED,
        }
        for t, words in REASONS.items()
    ]


STATUS_WORDS = {
    PROBLEM_OPEN: "Open",
    PROBLEM_WORKING: "In progress",
    PROBLEM_RESOLVED: "Fixed",
    PROBLEM_WONTFIX: "Can't fix",
}

# Where each status can be reached from.
MOVES = {
    PROBLEM_WORKING: PROBLEM_ACTIVE,
    PROBLEM_RESOLVED: PROBLEM_ACTIVE,
    PROBLEM_WONTFIX: PROBLEM_ACTIVE,
    PROBLEM_OPEN: (PROBLEM_WORKING, *PROBLEM_CLOSED),
}

# The note a fix leaves, for the person who reported it.
FIX_WORDS = {"replace": "Downloading a new copy.", "search": "Looking for a new copy."}


class ProblemError(Exception):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


def _from_request(db: Session, user: User, request_id: int) -> dict:
    req = db.get(MediaRequest, request_id)
    if req is None or (req.user_id != user.id and not user.is_admin):
        raise ProblemError("No such request.", 404)
    return {
        "request_id": req.id,
        "kind": req.kind,
        "title": req.title,
        "year": req.year,
        "poster": req.poster,
        "tmdb_id": req.tmdb_id,
        "tvdb_id": req.tvdb_id,
        "provider": req.provider,
        "foreign_id": req.foreign_id,
        "platform": req.platform,
        "platform_name": req.platform_name,
    }


def _from_library(db: Session, kind: str, ids: dict) -> dict:
    """What's on the server, as the app that has it describes it."""
    service = SERVICE[kind]
    cfg = config.get_config(db, service)
    if not config.is_ready(cfg):
        raise ProblemError(f"{service.title()} isn't connected.", 503)
    nothing = ProblemError("That isn't on the server.", 404)
    try:
        with config.client(service, cfg["url"], cfg["api_key"]) as app:
            if kind == KIND_MOVIE:
                if not ids.get("tmdb_id"):
                    raise ProblemError("Which movie? (tmdb_id is missing)", 422)
                found = app.in_library(ids["tmdb_id"])
                if not found or not found.get("hasFile"):
                    raise nothing
                info = movie_result(found)
                return {
                    "title": info["title"],
                    "year": info["year"],
                    "poster": info["poster"],
                    "tmdb_id": info["tmdb_id"],
                }
            if kind == KIND_TV:
                if not ids.get("tvdb_id"):
                    raise ProblemError("Which show? (tvdb_id is missing)", 422)
                found = app.in_library(ids["tvdb_id"])
                if not found:
                    raise nothing
                info = series_result(found)
                return {
                    "title": info["title"],
                    "year": info["year"],
                    "poster": info["poster"],
                    "tvdb_id": info["tvdb_id"],
                }
            if not ids.get("provider") or not ids.get("foreign_id"):
                raise ProblemError("Which one? (provider and foreign_id are missing)", 422)
            if kind == KIND_COMIC:
                return _comic_from_library(app, ids, nothing)
            if kind == KIND_BOOK:
                found = app.lookup(ids["provider"], ids["foreign_id"])
                lib = found.get("library") or {}
                if not (lib.get("has_ebook") or lib.get("has_audiobook")):
                    raise nothing
                cand = found["candidate"]
                return {
                    "title": cand.get("title") or "Untitled",
                    "provider": ids["provider"],
                    "foreign_id": ids["foreign_id"],
                    "poster": cand.get("cover_url"),
                }
            if not ids.get("platform"):
                raise ProblemError("Which platform?", 422)
            found = app.lookup(ids["provider"], ids["foreign_id"], ids["platform"])
            if found.get("game_status") != "owned":
                raise nothing
            return {
                "title": found.get("title") or "Untitled",
                "provider": ids["provider"],
                "foreign_id": ids["foreign_id"],
                "platform": ids["platform"],
                "poster": found.get("cover_url"),
            }
    except ArrError as e:
        raise ProblemError(str(e), 502) from e


def _comic_from_library(bindarr, ids: dict, nothing: ProblemError) -> dict:
    """One comic issue (ComicVine 4000-…) that Bindarr has."""
    from . import comics  # comics pulls in the catalog; only needed here

    if ids["provider"] != "comicvine":
        raise ProblemError("Which comic?", 422)
    try:
        prefix, comic_id = comics.parse(ids["foreign_id"])
    except comics.CatalogProblem as e:
        raise ProblemError("Which comic?", 422) from e
    if prefix != comics.ISSUE:
        raise ProblemError("Report a problem with one issue, from its page.", 422)
    page = bindarr.comic_page("issue", comic_id)
    if not (page.get("library") or {}).get("has_comic"):
        raise nothing
    return {
        "title": comics.issue_title(page),
        "year": comics._year(page.get("cover_date")),
        "provider": "comicvine",
        "foreign_id": ids["foreign_id"],
        "poster": page.get("image") if isinstance(page.get("image"), str) else None,
    }


def clean_time(text: str | None) -> str | None:
    """'1:12:30', '72:30' and '12:30' as '1:12:30', '1:12:30' and '12:30'.
    Anything else ("the whole episode") is kept as typed, on one line: what
    someone says here never stops their report."""
    words = " ".join((text or "").splitlines()).strip()
    if not words:
        return None
    m = TIME.match(words.replace(" ", ""))
    if not m:
        return words[:AT_MAX].rstrip()
    hours, minutes, seconds = int(m[1] or 0), int(m[2]), m[3]
    hours, minutes = hours + minutes // 60, minutes % 60
    return f"{hours}:{minutes:02d}:{seconds}" if hours else f"{minutes}:{seconds}"


def episode_list(db: Session, tvdb_id: int) -> list[dict]:
    """[{season, episodes: [{episode, title, has_file}]}] from Sonarr, for
    the report form's pickers."""
    cfg = config.get_config(db, "sonarr")
    if not config.is_ready(cfg):
        raise ProblemError("Sonarr isn't connected.", 503)
    try:
        with config.client("sonarr", cfg["url"], cfg["api_key"]) as app:
            show = app.in_library(tvdb_id)
            if not show:
                raise ProblemError("That isn't on the server.", 404)
            rows = app.get("/episode", seriesId=show["id"]) or []
    except ArrError as e:
        raise ProblemError(str(e), 502) from e
    seasons: dict[int, list[dict]] = {}
    for e in rows:
        if (
            isinstance(e, dict)
            and isinstance(e.get("seasonNumber"), int)
            and isinstance(e.get("episodeNumber"), int)
        ):
            seasons.setdefault(e["seasonNumber"], []).append(
                {
                    "episode": e["episodeNumber"],
                    "title": e.get("title") or "",
                    "has_file": bool(e.get("hasFile")),
                }
            )
    return [
        {"season": n, "episodes": sorted(eps, key=lambda x: x["episode"])}
        for n, eps in sorted(seasons.items(), key=lambda kv: (kv[0] == 0, kv[0]))
    ]


def report(db: Session, user: User, body: dict) -> Problem:
    ptype = body["type"]
    note = (body.get("note") or "").strip()[:1000] or None
    if body.get("request_id"):
        item = _from_request(db, user, body["request_id"])
    else:
        kind = body.get("kind")
        if kind not in SERVICE:
            raise ProblemError("Say which request, or what on the server, has the problem.", 422)
        item = {"kind": kind, **_from_library(db, kind, body)}
    kind = item["kind"]
    if kind not in REASONS.get(ptype, {}):
        raise ProblemError(f"“{LABELS.get(ptype, ptype)}” doesn't fit a {kind_word(kind)}.", 422)
    if ptype in NOTE_NEEDED and not note:
        raise ProblemError("Say a few words about what's wrong.", 422)
    at_time = clean_time(body.get("at"))
    if at_time and kind not in AV:
        raise ProblemError("A time only fits a movie or an episode.", 422)
    season, episode = body.get("season"), body.get("episode")
    if kind != KIND_TV:
        season = episode = None
    elif episode is not None and season is None:
        raise ProblemError("Which season is that episode in?", 422)
    same = select(Problem).where(
        Problem.user_id == user.id,
        Problem.status.in_(PROBLEM_ACTIVE),
        Problem.type == ptype,
        Problem.kind == kind,
        Problem.title == item["title"],
        Problem.season.is_(None) if season is None else Problem.season == season,
        Problem.episode.is_(None) if episode is None else Problem.episode == episode,
    )
    if db.scalars(same).first():
        raise ProblemError("You've already reported that. An admin will answer it.")
    p = Problem(
        user_id=user.id,
        type=ptype,
        note=note,
        status=PROBLEM_OPEN,
        at_time=at_time,
        season=season,
        episode=episode,
        **item,
    )
    db.add(p)
    db.commit()
    log.info("Problem %s reported by profile %s: %s, %r", p.id, user.id, ptype, p.title)
    events.problem_reported(db, p)
    problem_files.refresh(db)
    return p


def answer(db: Session, p: Problem, admin: User, text: str | None) -> Problem:
    """Mark it fixed (older apps' way)."""
    return set_status(db, p, admin, PROBLEM_RESOLVED, text)


def history(p: Problem) -> list[dict]:
    """The changes kept since it was reported, oldest first."""
    try:
        rows = json.loads(p.history) if p.history else []
    except ValueError:
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _log(p: Problem, status: str, by: int | None, note: str | None, via: str) -> None:
    rows = history(p)
    rows.append({"at": utcnow().isoformat(), "status": status, "by": by, "note": note, "via": via})
    p.history = json.dumps(rows[-100:])


def set_status(
    db: Session, p: Problem, admin: User | None, status: str, text: str | None, via: str = "app"
) -> Problem:
    """Move a report on, with an optional note (Can't fix needs one). The
    person who reported it is told, except when it's reopened. ``admin``
    is None for a change from the data folder's inbox."""
    note = (text or "").strip()[:1000] or None
    if status not in MOVES:
        raise ProblemError("Unknown status.", 422)
    if p.status not in MOVES[status]:
        if status == PROBLEM_OPEN:
            raise ProblemError("That report is already open.")
        raise ProblemError("That report has already been answered.")
    if status == p.status and not note:
        raise ProblemError("It's already in progress. Add a note to send an update.", 422)
    if status == PROBLEM_WONTFIX and not note:
        raise ProblemError("Say why it can't be fixed.", 422)
    by = admin.id if admin else None
    p.status = status
    p.answer = note
    if status in PROBLEM_CLOSED:
        p.resolved_by_id = by
        p.resolved_at = utcnow()
    else:
        p.resolved_by_id = None
        p.resolved_at = None
    _log(p, status, by, note, via)
    db.commit()
    log.info("Problem %s now %s (profile %s, %s)", p.id, status, by, via)
    if status in PROBLEM_CLOSED:
        events.problem_answered(db, p)
    elif status == PROBLEM_WORKING:
        events.problem_progress(db, p, by)
    problem_files.refresh(db)
    return p


def kind_word(kind: str) -> str:
    return {
        KIND_MOVIE: "movie",
        KIND_TV: "TV show",
        KIND_BOOK: "book",
        KIND_GAME: "game",
        KIND_COMIC: "comic",
    }[kind]


def where_words(p: Problem) -> str | None:
    """'Season 2, episode 5 at 1:12:30', 'Season 1', 'At 48:10', or with
    words instead of a time 'Season 2, episode 5: the whole episode'."""
    place = None
    if p.season is not None:
        place = f"Season {p.season}" + (f", episode {p.episode}" if p.episode is not None else "")
    if not p.at_time:
        return place
    if TIME.match(p.at_time):
        return f"{place} at {p.at_time}" if place else f"At {p.at_time}"
    return f"{place}: {p.at_time}" if place else p.at_time


def can_fix(p: Problem) -> dict:
    """Which of the fixing buttons this report gets, and why not."""
    if p.status not in PROBLEM_ACTIVE:
        return {"replace": False, "search": False, "why": None}
    if p.kind == KIND_MOVIE and p.tmdb_id:
        return {"replace": True, "search": True, "why": None}
    if p.kind == KIND_TV and p.tvdb_id:
        if p.season is None:
            return {"replace": False, "search": False, "why": "It doesn't say which season."}
        return {"replace": True, "search": True, "why": None}
    if p.kind in AV:
        return {"replace": False, "search": False, "why": "It isn't linked to Radarr or Sonarr."}
    if p.kind == KIND_COMIC and not (p.foreign_id or "").startswith("4000-"):
        return {"replace": False, "search": False, "why": "It's about more than one issue."}
    if p.provider and p.foreign_id and (p.kind != KIND_GAME or p.platform):
        return {"replace": False, "search": True, "why": None}
    return {"replace": False, "search": False, "why": f"It isn't linked to {SERVICE[p.kind].title()}."}


def names_for(db: Session, rows: list[Problem]) -> dict[int, str]:
    """Each profile a report mentions (who reported it, who changed it), by
    the name the app shows."""
    ids = {p.user_id for p in rows if p.user_id} | {p.resolved_by_id for p in rows if p.resolved_by_id}
    for p in rows:
        ids |= {r["by"] for r in history(p) if isinstance(r.get("by"), int)}
    if not ids:
        return {}
    return {u.id: (u.display_name or u.username) for u in db.scalars(select(User).where(User.id.in_(ids)))}


def history_out(p: Problem, names: dict[int, str]) -> list[dict]:
    """Reported, then every change, with names in place of profile ids."""
    rows = history(p)
    if not rows and p.status in PROBLEM_CLOSED and p.resolved_at:
        # Answered before changes were kept.
        rows = [{"at": _iso(p.resolved_at), "status": p.status, "by": p.resolved_by_id, "note": p.answer}]
    out = [
        {
            "at": _iso(p.created_at),
            "status": PROBLEM_OPEN,
            "label": "Reported",
            "by": names.get(p.user_id),
            "note": None,
        }
    ]
    for r in rows:
        status = r.get("status") if r.get("status") in STATUS_WORDS else PROBLEM_OPEN
        by = r.get("by")
        out.append(
            {
                "at": r.get("at"),
                "status": status,
                "label": "Reopened" if status == PROBLEM_OPEN else STATUS_WORDS[status],
                "by": names.get(by) if isinstance(by, int) else None,
                "note": r.get("note"),
            }
        )
    return out


def problem_out(p: Problem, names: dict[int, str] | None = None) -> dict:
    names = names or {}
    return {
        "id": p.id,
        "type": p.type,
        "type_label": type_label(p.type, p.kind),
        "note": p.note,
        "status": p.status,
        "status_label": STATUS_WORDS.get(p.status, p.status),
        "answer": p.answer,
        "history": history_out(p, names),
        "kind": p.kind,
        "title": p.title,
        "year": p.year,
        "poster": p.poster,
        "platform_name": p.platform_name,
        "request_id": p.request_id,
        "at_time": p.at_time,
        "season": p.season,
        "episode": p.episode,
        "where": where_words(p),
        "fix": p.fix,
        "fix_at": _iso(p.fix_at),
        "fix_detail": p.fix_detail,
        "can_fix": can_fix(p),
        "user_id": p.user_id,
        "user": names.get(p.user_id) if p.user_id else None,
        "resolved_by": names.get(p.resolved_by_id) if p.resolved_by_id else None,
        "created_at": _iso(p.created_at),
        "resolved_at": _iso(p.resolved_at),
    }


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when else None


# --- fixing through Radarr and Sonarr ------------------------------------------------

# History events that brought a file in.
IMPORTED = ("downloadFolderImported", "episodeFileImported", "movieFileImported")

# The last release list shown for each report, so the name of the one picked
# is kept in words without trusting the browser for it.
_shown: dict[int, dict[str, str]] = {}


def _arr(db: Session, p: Problem, fix: str = "replace"):
    ok = can_fix(p)
    if not ok[fix]:
        raise ProblemError(ok["why"] or "That report can't be fixed from here.", 422)
    service = SERVICE[p.kind]
    cfg = config.get_config(db, service)
    if not config.is_ready(cfg):
        raise ProblemError(f"{service.title()} isn't connected.", 503)
    return config.client(service, cfg["url"], cfg["api_key"])


class _Target:
    """What a report is about in Radarr or Sonarr: the movie or show, the
    episodes (TV), and the files on the server now."""

    def __init__(self, app, p: Problem):
        self.p = p
        self.episodes: list[dict] = []
        if p.kind == KIND_MOVIE:
            movie = app.in_library(p.tmdb_id)
            if not movie:
                raise ProblemError("Radarr doesn't have that movie.", 404)
            self.arr_id = movie["id"]
            f = movie.get("movieFile") if movie.get("hasFile") else None
            self.files = [f] if f and f.get("id") else []
            return
        show = app.in_library(p.tvdb_id)
        if not show:
            raise ProblemError("Sonarr doesn't have that show.", 404)
        self.arr_id = show["id"]
        rows = app.get("/episode", seriesId=self.arr_id, seasonNumber=p.season) or []
        if p.episode is not None:
            rows = [e for e in rows if e.get("episodeNumber") == p.episode]
            if not rows:
                raise ProblemError(f"Sonarr has no episode {p.episode} in season {p.season}.", 404)
        if not rows:
            raise ProblemError(f"Sonarr has no season {p.season} of that show.", 404)
        self.episodes = rows
        file_ids = {e["episodeFileId"] for e in rows if e.get("hasFile") and e.get("episodeFileId")}
        found = app.get("/episodefile", seriesId=self.arr_id) if file_ids else []
        self.files = [f for f in found or [] if f.get("id") in file_ids]

    @property
    def missing_only(self) -> bool:
        """Missing episodes: nothing to block or delete, only to fetch."""
        return self.p.type == "episodes"

    def release_query(self) -> dict:
        if self.p.kind == KIND_MOVIE:
            return {"movieId": self.arr_id}
        if self.p.episode is not None:
            return {"episodeId": self.episodes[0]["id"]}
        return {"seriesId": self.arr_id, "seasonNumber": self.p.season}

    def watch(self) -> list[int]:
        """The episodes that should have a new copy once the fix is done."""
        if self.missing_only:
            return [e["id"] for e in self.episodes if not e.get("hasFile") and _aired(e)]
        with_files = [e["id"] for e in self.episodes if e.get("hasFile")]
        return with_files or [e["id"] for e in self.episodes]


def _aired(episode: dict) -> bool:
    when = _parse(episode.get("airDateUtc"))
    return when is not None and when <= datetime.now(UTC)


def _parse(text: str | None) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _file_name(f: dict) -> str:
    path = f.get("relativePath") or f.get("path") or "a file"
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def files(db: Session, p: Problem) -> dict:
    """The files a fix would delete, so the admin sees them before saying yes.
    A book with an ebook and an audiobook has a choice of which copy."""
    if p.kind not in AV:
        try:
            with _arr(db, p, "search") as app:
                copies = _copies(app, p, _library_id(app, p))
        except ArrError as e:
            raise ProblemError(str(e), 502) from e
        return {
            "files": [n for c in copies for n in c["files"]],
            "missing_only": False,
            "choices": copies if len(copies) > 1 else [],
        }
    try:
        with _arr(db, p) as app:
            t = _Target(app, p)
    except ArrError as e:
        raise ProblemError(str(e), 502) from e
    return {
        "files": [] if t.missing_only else [_file_name(f) for f in t.files],
        "missing_only": t.missing_only,
        "choices": [],
    }


def releases(db: Session, p: Problem) -> list[dict]:
    """Every copy the indexers have, best first, with Radarr's or Sonarr's
    reasons for the ones it would turn down."""
    try:
        with _arr(db, p) as app:
            t = _Target(app, p)
            rows = app.releases(**t.release_query())
    except ArrError as e:
        raise ProblemError(str(e), 502) from e
    # Radarr and Sonarr answer best first; the ones they'd turn down go last.
    out = sorted((_release_out(r) for r in rows), key=lambda r: r["rejected"])[:200]
    _shown[p.id] = {r["guid"]: r["title"] for r in out}
    while len(_shown) > 50:
        _shown.pop(next(iter(_shown)))
    return out


def _release_out(r: dict) -> dict:
    quality = ((r.get("quality") or {}).get("quality") or {}).get("name")
    langs = [x.get("name") for x in r.get("languages") or [] if isinstance(x, dict) and x.get("name")]
    return {
        "guid": r["guid"],
        "indexer_id": r.get("indexerId"),
        "indexer": r.get("indexer"),
        "title": r.get("title") or "Untitled",
        "quality": quality,
        "size": r.get("size"),
        "languages": langs,
        "seeders": r.get("seeders"),
        "leechers": r.get("leechers"),
        "protocol": r.get("protocol"),
        "age_days": r.get("age"),
        "full_season": bool(r.get("fullSeason")),
        "rejected": bool(r.get("rejected")),
        "rejections": [str(x) for x in (r.get("rejections") or [])][:3],
    }


def _block_and_delete(app, t: _Target) -> list[str]:
    """Block the release each bad file came from, then delete the files.
    Returns what was done, in words. Blocking is best effort: a file put in
    by hand has no download to block."""
    if t.missing_only or not t.files:
        return []
    done = []
    blocked = _block(app, t)
    if blocked:
        done.append("Blocked " + ", ".join(blocked))
    for f in t.files:
        app.delete(("/moviefile/" if t.p.kind == KIND_MOVIE else "/episodefile/") + str(int(f["id"])))
        done.append(f"Deleted {_file_name(f)}")
    return done


def _block(app, t: _Target) -> list[str]:
    """Mark the grab behind each bad file failed, which blocklists it."""
    if t.p.kind == KIND_MOVIE:
        history = app.get("/history/movie", movieId=t.arr_id) or []
        wanted = None  # the newest import is the file there now
    else:
        history = app.get("/history/series", seriesId=t.arr_id, seasonNumber=t.p.season) or []
        wanted = {e["id"] for e in t.episodes if e.get("hasFile")}
    history = sorted(
        (h for h in history if isinstance(h, dict)), key=lambda h: h.get("date") or "", reverse=True
    )
    downloads: list[str] = []
    seen: set = set()
    for h in history:
        if h.get("eventType") not in IMPORTED or not h.get("downloadId"):
            continue
        if wanted is None:
            downloads.append(h["downloadId"])
            break
        ep = h.get("episodeId")
        if ep in wanted and ep not in seen:
            seen.add(ep)
            if h["downloadId"] not in downloads:
                downloads.append(h["downloadId"])
    blocked = []
    for download in downloads:
        grab = next(
            (h for h in history if h.get("eventType") == "grabbed" and h.get("downloadId") == download), None
        )
        if grab is None or not grab.get("id"):
            continue
        try:
            app.mark_failed(grab["id"])
        except ArrError as e:
            log.info("Couldn't block %r: %s", grab.get("sourceTitle"), e)
            continue
        blocked.append(grab.get("sourceTitle") or "the old release")
    return blocked


def _started(
    db: Session,
    p: Problem,
    admin: User,
    fix: str,
    done: list[str],
    arr_id: int,
    *,
    episodes=(),
    part: str | None = None,
) -> Problem:
    p.fix = fix
    p.fix_at = utcnow()
    p.fix_by_id = admin.id
    p.fix_arr_id = arr_id
    p.fix_episodes = ",".join(str(i) for i in episodes) or None
    p.fix_part = part
    p.fix_detail = ". ".join(done)[:1000] or None
    p.status = PROBLEM_WORKING
    p.answer = FIX_WORDS[fix]
    _log(p, PROBLEM_WORKING, admin.id, p.answer, "fix")
    db.commit()
    log.info("Problem %s: %s started by profile %s (%s)", p.id, fix, admin.id, p.fix_detail)
    events.problem_progress(db, p, admin.id)
    problem_files.refresh(db)
    return p


def replace(db: Session, p: Problem, admin: User, guid: str, indexer_id: int) -> Problem:
    """Download the copy the admin picked, then block and delete the bad
    one. Nothing is deleted if the download can't start."""
    try:
        with _arr(db, p) as app:
            t = _Target(app, p)
            app.grab(guid, indexer_id)
            title = _shown.get(p.id, {}).get(guid)
            done = [f"Downloading {title}" if title else "Downloading the copy you picked"]
            done += _block_and_delete(app, t)
    except ArrError as e:
        raise ProblemError(str(e), 502) from e
    _shown.pop(p.id, None)
    return _started(db, p, admin, "replace", done, t.arr_id, episodes=t.watch())


def search(db: Session, p: Problem, admin: User, part: str | None = None) -> Problem:
    """Block and delete the bad copy, then let Radarr, Sonarr, Bindarr or
    Arcadarr choose another. ``part`` says which of a book's copies (ebook
    or audiobook) when it has both."""
    if p.kind not in AV:
        return _search_library(db, p, admin, part)
    try:
        with _arr(db, p) as app:
            t = _Target(app, p)
            done = _block_and_delete(app, t)
            if p.kind == KIND_MOVIE:
                app.command("MoviesSearch", movieIds=[t.arr_id])
            elif p.episode is not None:
                app.command("EpisodeSearch", episodeIds=[e["id"] for e in t.episodes])
            else:
                app.command("SeasonSearch", seriesId=t.arr_id, seasonNumber=p.season)
            done.append("Searching for a new copy")
    except ArrError as e:
        raise ProblemError(str(e), 502) from e
    return _started(db, p, admin, "search", done, t.arr_id, episodes=t.watch())


# --- books, comics and games: Bindarr and Arcadarr ---------------------------------------

PART_WORDS = {"ebook": "Ebook", "audiobook": "Audiobook", "comic": "Comic"}
READ_ONLY = (
    "Arcadarr can't change the game library (it's read-only). Replace the file yourself, then Mark fixed."
)


def _library_id(app, p: Problem) -> int:
    """Bindarr's book number or Arcadarr's game number for what was reported."""
    if p.kind == KIND_GAME:
        got = app.lookup(p.provider, p.foreign_id, p.platform).get("game_id")
    elif p.kind == KIND_COMIC:
        issue = int(p.foreign_id.split("-", 1)[1])
        got = (app.comic_page("issue", issue).get("library") or {}).get("book_id")
    else:
        got = (app.lookup(p.provider, p.foreign_id).get("library") or {}).get("book_id")
    if not isinstance(got, int):
        raise ProblemError(f"{SERVICE[p.kind].title()} doesn't have it any more.", 404)
    return got


def _update_needed(app, e: ArrError) -> ProblemError | None:
    """An older Bindarr or Arcadarr has no such address."""
    if e.status == 404 and str(e).endswith("Not Found."):
        return ProblemError(f"{app.name.title()} needs an update to search again from here.", 502)
    return None


def _copies(app, p: Problem, item_id: int) -> list[dict]:
    """[{part, label, files}]: the copies a new search would take out. One per
    format for a book, the comic file, or all of a game's files."""
    try:
        if p.kind == KIND_GAME:
            data = app.get(f"/games/{item_id}/files") or {}
        else:
            data = app.get(f"/books/{item_id}/files") or {}
    except ArrError as e:
        better = _update_needed(app, e)
        if better is None:
            raise
        raise better from e
    found = [f for f in data.get("files") or [] if isinstance(f, dict) and isinstance(f.get("name"), str)]
    if p.kind == KIND_GAME and found and data.get("read_only"):
        # Arcadarr's library is mounted read-only: nothing to do here.
        raise ProblemError(READ_ONLY, 409)
    if p.kind == KIND_GAME:
        copies = [{"part": None, "label": "Game", "files": [f["name"] for f in found]}] if found else []
    else:
        parts = ("comic",) if p.kind == KIND_COMIC else ("ebook", "audiobook")
        copies = [
            {"part": f["format"], "label": PART_WORDS[f["format"]], "files": [f["name"]]}
            for f in found
            if f.get("format") in parts
        ]
    if not copies:
        raise ProblemError(f"{SERVICE[p.kind].title()} has no copy of it any more.", 404)
    return copies


def _names(items: list[str]) -> str:
    if len(items) > 3:
        return f"{', '.join(items[:3])} and {len(items) - 3} more"
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _search_library(db: Session, p: Problem, admin: User, part: str | None) -> Problem:
    """Bindarr or Arcadarr blocks the release the copy came from, deletes the
    copy and searches for another."""
    reason = type_label(p.type, p.kind)
    try:
        with _arr(db, p, "search") as app:
            item_id = _library_id(app, p)
            copies = _copies(app, p, item_id)
            try:
                if p.kind == KIND_GAME:
                    part = None
                    answer = app.post(f"/games/{item_id}/search-again", {"reason": reason}) or {}
                    blocked = [b for b in answer.get("blocked") or [] if isinstance(b, str)]
                    deleted = [d for d in answer.get("deleted") or [] if isinstance(d, str)]
                else:
                    parts = [c["part"] for c in copies]
                    if part is None and len(parts) == 1:
                        part = parts[0]
                    if part not in parts:
                        raise ProblemError("Which copy: the ebook or the audiobook?", 422)
                    answer = (
                        app.post(f"/books/{item_id}/search-again", {"format": part, "reason": reason}) or {}
                    )
                    blocked = [answer["blocked"]] if isinstance(answer.get("blocked"), str) else []
                    deleted = [answer["deleted"]] if isinstance(answer.get("deleted"), str) else []
            except ArrError as e:
                if p.kind == KIND_GAME and e.status == 409:
                    raise ProblemError(READ_ONLY, 409) from e
                better = _update_needed(app, e)
                if better is None:
                    raise
                raise better from e
    except ArrError as e:
        raise ProblemError(str(e), 502) from e
    done = []
    if blocked:
        done.append("Blocked " + _names(blocked))
    if deleted:
        done.append("Deleted " + _names(deleted))
    done.append("Searching for a new copy")
    return _started(db, p, admin, "search", done, item_id, part=part)


# --- closing fixed reports -------------------------------------------------------------


def fixing(db: Session, service: str) -> list[Problem]:
    kinds = [k for k in ALL if SERVICE[k] == service]
    if not kinds:
        return []
    stmt = select(Problem).where(
        Problem.status.in_(PROBLEM_ACTIVE),
        Problem.fix.in_(FIXES),
        Problem.kind.in_(kinds),
        Problem.fix_arr_id.is_not(None),
    )
    return list(db.scalars(stmt.order_by(Problem.id)))


def fixing_services(db: Session) -> set[str]:
    rows = db.scalars(
        select(Problem.kind).where(Problem.status.in_(PROBLEM_ACTIVE), Problem.fix.in_(FIXES)).distinct()
    )
    return {SERVICE[k] for k in rows if k in SERVICE}


def _arrived_movie(app, p: Problem) -> bool:
    movie = app.get(f"/movie/{p.fix_arr_id}") or {}
    added = _parse((movie.get("movieFile") or {}).get("dateAdded"))
    return bool(movie.get("hasFile")) and added is not None and added >= _aware(p.fix_at)


def _arrived_episodes(app, p: Problem) -> bool:
    want = {int(i) for i in (p.fix_episodes or "").split(",") if i.strip().isdigit()}
    if not want:
        return False
    rows = app.get("/episode", seriesId=p.fix_arr_id, seasonNumber=p.season) or []
    by_id = {e.get("id"): e for e in rows}
    if any(not (by_id.get(i) or {}).get("hasFile") for i in want):
        return False
    file_ids = {by_id[i].get("episodeFileId") for i in want}
    added = {
        f.get("id"): _parse(f.get("dateAdded"))
        for f in app.get("/episodefile", seriesId=p.fix_arr_id) or []
        if f.get("id") in file_ids
    }
    start = _aware(p.fix_at)
    return all(added.get(fid) is not None and added[fid] >= start for fid in file_ids)


def _arrived_book(app, p: Problem) -> bool:
    """Search again deleted the bad copy, so any copy of that format is new."""
    data = app.get(f"/books/{p.fix_arr_id}/files") or {}
    return any(isinstance(f, dict) and f.get("format") == p.fix_part for f in data.get("files") or [])


def _arrived_game(app, p: Problem) -> bool:
    data = app.get(f"/games/{p.fix_arr_id}/files") or {}
    return bool(data.get("files"))


ARRIVED = {
    KIND_MOVIE: _arrived_movie,
    KIND_TV: _arrived_episodes,
    KIND_BOOK: _arrived_book,
    KIND_COMIC: _arrived_book,
    KIND_GAME: _arrived_game,
}


def check_fixes(db: Session, service: str, app) -> int:
    """Close the reports whose new copy has arrived, and tell the person who
    reported each. Returns how many closed."""
    closed = 0
    for p in fixing(db, service):
        try:
            arrived = ARRIVED[p.kind](app, p)
        except ArrError as e:
            log.info("Checking the fix for problem %s: %s", p.id, e)
            continue
        if not arrived:
            continue
        p.status = PROBLEM_RESOLVED
        p.answer = "A new copy is on the server."
        p.resolved_by_id = p.fix_by_id
        p.resolved_at = utcnow()
        _log(p, PROBLEM_RESOLVED, p.fix_by_id, p.answer, "auto")
        db.commit()
        closed += 1
        log.info("Problem %s closed: a new copy arrived", p.id)
        events.problem_answered(db, p)
    if closed:
        problem_files.refresh(db)
    return closed
