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
- Pick a replacement (movies, TV and albums): the app's list of other
  copies. Picking one downloads it, blocks the release the bad copy came
  from, and deletes the bad file (Radarr and Sonarr won't bring in a copy
  of the same quality while it's there).
- Search again: blocks the bad copy's release, deletes the bad file, and
  lets Radarr, Sonarr, Lidarr, Bindarr or Arcadarr choose.
Albums (music) are fixed in Lidarr the way movies are in Radarr: Pick a
replacement or Search again, for the album's track files.
After either, the report closes by itself once a new copy arrives (checked
with requests' tracking), and the person who reported it is told.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime

from sqlalchemy import select, true
from sqlalchemy.orm import Session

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
from . import config, events, problem_files, tmdb
from .arr import ArrError, movie_result, series_result
from .words import Words, keep, now, say, say_n, tr

log = logging.getLogger(__name__)

AV = (KIND_MOVIE, KIND_TV)
READ = (KIND_BOOK, KIND_COMIC, KIND_MANGA, KIND_MAGAZINE)
# Fixed through Radarr, Sonarr or Lidarr: their files, releases and blocklist.
ARR = (KIND_MOVIE, KIND_TV, KIND_MUSIC)
ALL = (
    KIND_MOVIE,
    KIND_TV,
    KIND_BOOK,
    KIND_COMIC,
    KIND_GAME,
    KIND_MUSIC,
    KIND_MANGA,
    KIND_MAGAZINE,
    KIND_PODCAST,
)


def _same(kinds, words: str) -> dict[str, str]:
    return dict.fromkeys(kinds, words)


# Each reason, in the order the form lists them: its words for each kind it
# fits. "other" (type your own) fits everything and needs a note.
REASONS: dict[str, dict[str, str]] = {
    "sound": _same(AV, keep("No sound, or sound out of sync")),
    "audio": _same(AV, keep("Wrong language")),
    "subtitles": _same(AV, keep("Missing or wrong subtitles")),
    "picture": _same(AV, keep("Bad picture")),
    "play": _same((*AV, KIND_MUSIC, KIND_PODCAST), keep("Won't play, or stops partway"))
    | _same(READ, keep("Won't open"))
    | {KIND_GAME: keep("Won't start")},
    "wrong": {
        KIND_MOVIE: keep("Wrong movie"),
        KIND_TV: keep("Wrong show or episode"),
        KIND_BOOK: keep("Wrong book"),
        KIND_COMIC: keep("Wrong issue"),
        KIND_GAME: keep("Wrong game or region"),
        KIND_MUSIC: keep("Wrong album"),
        KIND_MANGA: keep("Wrong manga"),
        KIND_MAGAZINE: keep("Wrong magazine or issue"),
        KIND_PODCAST: keep("Wrong podcast or episode"),
    },
    "episodes": {KIND_TV: keep("Missing episodes"), KIND_PODCAST: keep("Missing episodes")},
    "tracks": {KIND_MUSIC: keep("Missing tracks")},
    "pages": {
        KIND_BOOK: keep("Pages or chapters missing"),
        KIND_COMIC: keep("Pages missing"),
        KIND_MANGA: keep("Pages or volumes missing"),
        KIND_MAGAZINE: keep("Pages missing"),
    },
    "quality": _same((*READ, KIND_MUSIC, KIND_PODCAST), keep("Bad quality")),
    "discs": {KIND_GAME: keep("Missing discs")},
    "other": _same(ALL, keep("Something else")),
}
# The words when the kind isn't known, and for older apps that show one
# label per reason. Older reports' reasons ("quality" for a movie) read
# with these too.
LABELS = {
    "sound": keep("No sound, or sound out of sync"),
    "audio": keep("Wrong language"),
    "subtitles": keep("Missing or wrong subtitles"),
    "picture": keep("Bad picture"),
    "play": keep("Won't play or open"),
    "wrong": keep("Wrong file"),
    "episodes": keep("Missing episodes"),
    "tracks": keep("Missing tracks"),
    "pages": keep("Pages or chapters missing"),
    "quality": keep("Bad quality"),
    "discs": keep("Missing discs"),
    "other": keep("Something else"),
}
NOTE_NEEDED = {"other"}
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
            "label": tr(LABELS[t]),
            "labels": {k: tr(v) for k, v in words.items()},
            "kinds": sorted(words),
            "note_needed": t in NOTE_NEEDED,
        }
        for t, words in REASONS.items()
    ]


STATUS_WORDS = {
    PROBLEM_OPEN: keep("Open"),
    PROBLEM_WORKING: keep("In progress"),
    PROBLEM_RESOLVED: keep("Fixed"),
    PROBLEM_WONTFIX: keep("Can't fix"),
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
        raise ProblemError(tr("No such request."), 404)
    if req.kind not in SERVICE:
        # YouTube channels: added by hand, nothing here to fix.
        raise ProblemError(tr("Problems can't be reported for YouTube channels. Ask an admin."), 422)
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
        "author": req.author,
    }


def _server(db: Session, kind: str, ident: int | None) -> dict:
    """The app that has the title: for movies and TV, the Radarr or Sonarr
    with it (when there are several)."""
    from . import discover

    service = SERVICE[kind]
    if service in config.SERVERS:
        return discover.server_with(db, service, ident)
    return config.get_config(db, service)


def _ident(kind: str, ids) -> int | None:
    get = ids.get if isinstance(ids, dict) else lambda k: getattr(ids, k, None)
    return get("tmdb_id") if kind == KIND_MOVIE else get("tvdb_id") if kind == KIND_TV else None


def _from_library(db: Session, kind: str, ids: dict, user: User | None = None) -> dict:
    """What's on the server, as the app that has it describes it, and
    that ``user`` may see (a podcast marked explicit isn't, for a role that
    hides those)."""
    if kind == KIND_MUSIC:
        return _album_from_library(db, ids)
    service = SERVICE[kind]
    cfg = _server(db, kind, _ident(kind, ids))
    if not config.is_ready(cfg):
        raise ProblemError(tr("{service} isn't connected.", service=service.title()), 503)
    nothing = ProblemError(tr("That isn't on the server."), 404)
    try:
        with config.client(service, cfg["url"], cfg["api_key"]) as app:
            if kind == KIND_MOVIE:
                if not ids.get("tmdb_id"):
                    raise ProblemError(tr("Which movie? (tmdb_id is missing)"), 422)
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
                    raise ProblemError(tr("Which show? (tvdb_id is missing)"), 422)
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
                raise ProblemError(tr("Which one? (provider and foreign_id are missing)"), 422)
            if kind == KIND_COMIC:
                return _comic_from_library(app, ids, nothing)
            if kind == KIND_MANGA:
                return _manga_from_library(app, ids, nothing)
            if kind == KIND_MAGAZINE:
                return _magazine_from_library(app, ids, nothing)
            if kind == KIND_PODCAST:
                return _podcast_from_library(
                    app, cfg, ids, nothing, hide=user is not None and user.hides_explicit_podcasts
                )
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
                raise ProblemError(tr("Which platform?"), 422)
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
        raise ProblemError(tr("Which comic?"), 422)
    try:
        prefix, comic_id = comics.parse(ids["foreign_id"])
    except comics.CatalogProblem as e:
        raise ProblemError(tr("Which comic?"), 422) from e
    if prefix != comics.ISSUE:
        raise ProblemError(tr("Report a problem with one issue, from its page."), 422)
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


def _lidarrs(db: Session, request_id: int | None = None) -> list[dict]:
    """The connected Lidarr servers, the one a request went to first."""
    servers = config.servers(db, "lidarr", False, ready=True)
    req = db.get(MediaRequest, request_id) if request_id else None
    if req is not None and req.kind == KIND_MUSIC and req.server_id:
        servers.sort(key=lambda s: s.get("id") != req.server_id)
    return servers


def _album_from_library(db: Session, ids: dict) -> dict:
    """An album (a MusicBrainz release group) with tracks in a Lidarr: the
    first one that has them, when there are several."""
    from . import music  # music pulls in the media libraries; only needed here

    if ids.get("provider") != music.PROVIDER or not ids.get("foreign_id"):
        raise ProblemError(tr("Which album?"), 422)
    servers = _lidarrs(db)
    if not servers:
        raise ProblemError(tr("{service} isn't connected.", service="Lidarr"), 503)
    trouble = None
    for cfg in servers:
        try:
            with config.client("lidarr", cfg["url"], cfg["api_key"]) as lidarr:
                held = lidarr.held_album(ids["foreign_id"])
                if not held or not (held.get("statistics") or {}).get("trackFileCount"):
                    continue
                # Lidarr's album list may leave the artist out.
                artist = held.get("artist")
                if not isinstance(artist, dict) and held.get("artistId"):
                    artist = lidarr.get(f"/artist/{int(held['artistId'])}")
        except ArrError as e:
            trouble = e
            continue
        row = music.album_row(held, artist if isinstance(artist, dict) else None)
        return {
            "title": row["title"] or "Untitled",
            "year": row["year"],
            "poster": row["poster"],
            "provider": music.PROVIDER,
            "foreign_id": row["foreign_id"],
            "author": row["artist"] or None,
            "server_id": cfg.get("id"),
        }
    if trouble is not None:
        raise ProblemError(str(trouble), 502) from trouble
    raise ProblemError(tr("That isn't on the server."), 404)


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
    cfg = _server(db, KIND_TV, tvdb_id)
    if not config.is_ready(cfg):
        raise ProblemError(tr("Sonarr isn't connected."), 503)
    try:
        with config.client("sonarr", cfg["url"], cfg["api_key"]) as app:
            show = app.in_library(tvdb_id)
            if not show:
                raise ProblemError(tr("That isn't on the server."), 404)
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
    if not user.can("report"):
        from .roles import NOT_ALLOWED

        raise ProblemError(tr(NOT_ALLOWED["report"]), 403)
    ptype = body["type"]
    note = (body.get("note") or "").strip()[:1000] or None
    if body.get("request_id"):
        item = _from_request(db, user, body["request_id"])
    else:
        kind = body.get("kind")
        if kind not in SERVICE:
            raise ProblemError(tr("Say which request, or what on the server, has the problem."), 422)
        item = {"kind": kind, **_from_library(db, kind, body, user)}
    kind = item["kind"]
    if kind not in REASONS.get(ptype, {}):
        raise ProblemError(tr(DOESNT_FIT[kind], label=tr(LABELS.get(ptype, ptype))), 422)
    if ptype in NOTE_NEEDED and not note:
        raise ProblemError(tr("Say a few words about what's wrong."), 422)
    at_time = clean_time(body.get("at"))
    if at_time and kind not in AV:
        raise ProblemError(tr("A time only fits a movie or an episode."), 422)
    season, episode = body.get("season"), body.get("episode")
    if kind != KIND_TV:
        season = episode = None
    elif episode is not None and season is None:
        raise ProblemError(tr("Which season is that episode in?"), 422)
    same = select(Problem).where(
        Problem.user_id == user.id,
        Problem.status.in_(PROBLEM_ACTIVE),
        Problem.type == ptype,
        Problem.kind == kind,
        Problem.title == item["title"],
        Problem.foreign_id == item["foreign_id"] if kind == KIND_MUSIC and item.get("foreign_id") else true(),
        Problem.season.is_(None) if season is None else Problem.season == season,
        Problem.episode.is_(None) if episode is None else Problem.episode == episode,
    )
    if db.scalars(same).first():
        raise ProblemError(tr("You've already reported that. An admin will answer it."))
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
    log.info("Problem %s reported by user %s: %s, %r", p.id, user.id, ptype, p.title)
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
        raise ProblemError(tr("Unknown status."), 422)
    if p.status not in MOVES[status]:
        if status == PROBLEM_OPEN:
            raise ProblemError(tr("That report is already open."))
        raise ProblemError(tr("That report has already been answered."))
    if status == p.status and not note:
        raise ProblemError(tr("It's already in progress. Add a note to send an update."), 422)
    if status == PROBLEM_WONTFIX and not note:
        raise ProblemError(tr("Say why it can't be fixed."), 422)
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
    log.info("Problem %s now %s (user %s, %s)", p.id, status, by, via)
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
        KIND_MUSIC: "album",
        KIND_MANGA: "manga",
        KIND_MAGAZINE: "magazine",
        KIND_PODCAST: "podcast",
    }[kind]


# "“Wrong book” doesn't fit a movie.": one sentence for each kind.
DOESNT_FIT = {
    KIND_MOVIE: keep("“{label}” doesn't fit a movie."),
    KIND_TV: keep("“{label}” doesn't fit a TV show."),
    KIND_BOOK: keep("“{label}” doesn't fit a book."),
    KIND_GAME: keep("“{label}” doesn't fit a game."),
    KIND_COMIC: keep("“{label}” doesn't fit a comic."),
    KIND_MUSIC: keep("“{label}” doesn't fit an album."),
    KIND_MANGA: keep("“{label}” doesn't fit a manga."),
    KIND_MAGAZINE: keep("“{label}” doesn't fit a magazine."),
    KIND_PODCAST: keep("“{label}” doesn't fit a podcast."),
}


def where_said(p: Problem) -> Words | None:
    """'Season 2, episode 5 at 1:12:30', 'Season 1', 'At 48:10', or with
    words instead of a time 'Season 2, episode 5: the whole episode', for
    anyone's language."""
    place = None
    if p.season is not None:
        numbers = episode_numbers(p) if p.episode is None else []
        if p.episode is not None:
            place = say("Season {season}, episode {episode}", season=p.season, episode=p.episode)
        elif numbers:
            place = say_n(len(numbers), "Season {season}, episode {episodes}", "Season {season}, episodes {episodes}",
                          season=p.season, episodes=", ".join(str(n) for n in numbers))  # fmt: skip
        else:
            place = say("Season {season}", season=p.season)
    if not p.at_time:
        return place
    if TIME.match(p.at_time):
        return (
            say("{place} at {time}", place=place, time=p.at_time)
            if place
            else say("At {time}", time=p.at_time)
        )
    return say("{place}: {time}", place=place, time=p.at_time) if place else say("{time}", time=p.at_time)


def where_words(p: Problem) -> str | None:
    """The English, for files in the data folder."""
    said = where_said(p)
    return None if said is None else str(said)


def episode_numbers(p: Problem) -> list[int]:
    """A better copy's episodes in ``p.season``, or [] for one episode or
    the whole season."""
    return sorted({int(n) for n in (p.episodes or "").split(",") if n.strip().isdigit()})


def _magazine_from_library(bindarr, ids: dict, nothing: ProblemError) -> dict:
    """A magazine (its name's key) that Bindarr has issues of."""
    from . import magazines

    k = str(ids["foreign_id"])
    if ids["provider"] != magazines.PROVIDER or k != magazines.key(k.replace("-", " ")):
        raise ProblemError(tr("Which magazine?"), 422)
    there = magazines.in_bindarr(bindarr, k)
    if not there or not magazines._count(there.get("have")):
        raise nothing
    return {
        "title": magazines.tidy(there.get("name")) or "Magazine",
        "provider": magazines.PROVIDER,
        "foreign_id": k,
        "poster": there.get("cover_url") if isinstance(there.get("cover_url"), str) else None,
    }


def _podcast_from_library(abs_, cfg: dict, ids: dict, nothing: ProblemError, hide: bool = False) -> dict:
    """A podcast (Apple's number) that Audiobookshelf has episodes of.
    ``hide``: one marked explicit is as good as not there."""
    from . import podcasts

    pid = str(ids["foreign_id"])
    if ids["provider"] != podcasts.PROVIDER or not podcasts.ID.fullmatch(pid):
        raise ProblemError(tr("Which podcast?"), 422)
    there = podcasts.There(abs_.podcast_items(cfg.get("library_id") or "")).of(pid)
    if not there or not there["episodes"] or (hide and there.get("explicit")):
        raise nothing
    return {"title": there["title"] or "Podcast", "provider": podcasts.PROVIDER, "foreign_id": pid}


def _manga_from_library(bindarr, ids: dict, nothing: ProblemError) -> dict:
    """A manga series (AniList's number) that Bindarr has volumes of."""
    from . import manga  # manga pulls in the catalog; only needed here

    anilist_id = str(ids["foreign_id"])
    if ids["provider"] != manga.PROVIDER or not manga.ID.match(anilist_id):
        raise ProblemError(tr("Which manga?"), 422)
    there = manga._in_bindarr(bindarr, anilist_id)
    if not there or not manga._count(there.get("have")):
        raise nothing
    try:
        # Only a series AniList says isn't for adults, as in Search; an
        # admin may have added any series to Bindarr.
        manga._looked_up(bindarr, anilist_id)
    except manga.CatalogProblem:
        raise nothing from None
    return {
        "title": manga._text(there.get("name"), 512) or "Manga",
        "provider": manga.PROVIDER,
        "foreign_id": anilist_id,
        "poster": there.get("cover_url") if isinstance(there.get("cover_url"), str) else None,
    }


def can_fix(p: Problem) -> dict:
    """Which of the fixing buttons this report gets, and why not."""
    if p.status not in PROBLEM_ACTIVE:
        return {"replace": False, "search": False, "why": None}
    if p.kind == KIND_MOVIE and p.tmdb_id:
        return {"replace": True, "search": True, "why": None}
    if p.kind == KIND_TV and p.tvdb_id:
        if p.season is None:
            return {"replace": False, "search": False, "why": tr("It doesn't say which season.")}
        return {"replace": True, "search": True, "why": None}
    if p.kind in AV:
        return {"replace": False, "search": False, "why": tr("It isn't linked to Radarr or Sonarr.")}
    if p.kind == KIND_MUSIC:
        if p.foreign_id:
            return {"replace": True, "search": True, "why": None}
        return {
            "replace": False,
            "search": False,
            "why": tr("It isn't linked to {service}.", service="Lidarr"),
        }
    if p.kind == KIND_MANGA:
        return {
            "replace": False,
            "search": False,
            "why": tr("It's about a whole series: fix the volume in Bindarr, then Mark fixed."),
        }
    if p.kind == KIND_MAGAZINE:
        return {
            "replace": False,
            "search": False,
            "why": tr("It's about a whole magazine: fix the issue in Bindarr, then Mark fixed."),
        }
    if p.kind == KIND_PODCAST:
        return {
            "replace": False,
            "search": False,
            "why": tr("It's about a whole podcast: fix the episode in Audiobookshelf, then Mark fixed."),
        }
    if p.kind == KIND_COMIC and not (p.foreign_id or "").startswith("4000-"):
        return {"replace": False, "search": False, "why": tr("It's about more than one issue.")}
    if p.provider and p.foreign_id and (p.kind != KIND_GAME or p.platform):
        return {"replace": False, "search": True, "why": None}
    return {
        "replace": False,
        "search": False,
        "why": tr("It isn't linked to {service}.", service=SERVICE[p.kind].title()),
    }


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
            "label": tr("Reported"),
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
                "label": tr("Reopened") if status == PROBLEM_OPEN else tr(STATUS_WORDS[status]),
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
        "type_label": tr(type_label(p.type, p.kind)),
        "note": p.note,
        "status": p.status,
        "status_label": tr(STATUS_WORDS.get(p.status, p.status)),
        "answer": p.answer,
        "history": history_out(p, names),
        "kind": p.kind,
        "title": p.title,
        "year": p.year,
        "poster": tmdb.sized_poster(p.poster),
        "platform_name": p.platform_name,
        "author": p.author,
        "request_id": p.request_id,
        "at_time": p.at_time,
        "season": p.season,
        "episode": p.episode,
        "episodes": episode_numbers(p),
        "where": None if where_said(p) is None else now(where_said(p)),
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

# History events that brought a file in (Lidarr's: trackFileImported, downloadImported).
IMPORTED = (
    "downloadFolderImported",
    "episodeFileImported",
    "movieFileImported",
    "trackFileImported",
    "downloadImported",
)

# The last release list shown for each report, so the name of the one picked
# is kept in words without trusting the browser for it.
_shown: dict[int, dict[str, str]] = {}


def _arr(db: Session, p: Problem, fix: str = "replace"):
    ok = can_fix(p)
    if not ok[fix]:
        raise ProblemError(ok["why"] or tr("That report can't be fixed from here."), 422)
    service = SERVICE[p.kind]
    cfg = _album_server(db, p) if p.kind == KIND_MUSIC else _server(db, p.kind, _ident(p.kind, p))
    if not config.is_ready(cfg):
        raise ProblemError(tr("{service} isn't connected.", service=service.title()), 503)
    return config.client(service, cfg["url"], cfg["api_key"])


def _album_server(db: Session, p: Problem) -> dict:
    """The Lidarr with a report's album: the one it was found on, else the
    one its request went to, else the first that has the album. Kept on the
    report once found, so its fix is watched there."""
    if p.server_id:
        cfg = config.server_by_id(db, p.server_id)
        if cfg and config.is_ready(cfg):
            return cfg
    servers = _lidarrs(db, p.request_id)
    if len(servers) > 1:
        for cfg in servers:
            try:
                with config.client("lidarr", cfg["url"], cfg["api_key"]) as lidarr:
                    held = lidarr.held_album(p.foreign_id)
            except ArrError:
                continue
            if held and held.get("id"):
                p.server_id = cfg.get("id")
                return cfg
    cfg = servers[0] if servers else config.get_config(db, "lidarr")
    p.server_id = cfg.get("id")
    return cfg


def _fix_server_id(db: Session, p: Problem) -> int | None:
    """Which of several Radarr, Sonarr or Lidarr servers a fix is on."""
    if p.kind == KIND_MUSIC and p.server_id:
        return p.server_id
    return _server(db, p.kind, _ident(p.kind, p)).get("id")


class _Target:
    """What a report is about in Radarr, Sonarr or Lidarr: the movie, show
    or album, the episodes (TV), and the files on the server now."""

    def __init__(self, app, p: Problem):
        self.p = p
        self.episodes: list[dict] = []
        self.artist_id = None
        if p.kind == KIND_MUSIC:
            album = app.held_album(p.foreign_id)
            if not album or not album.get("id"):
                raise ProblemError(tr("Lidarr doesn't have that album."), 404)
            self.arr_id = album["id"]
            self.artist_id = album.get("artistId")
            rows = app.get("/trackfile", albumId=self.arr_id) or []
            self.files = [f for f in rows if isinstance(f, dict) and f.get("id")]
            return
        if p.kind == KIND_MOVIE:
            movie = app.in_library(p.tmdb_id)
            if not movie:
                raise ProblemError(tr("Radarr doesn't have that movie."), 404)
            self.arr_id = movie["id"]
            f = movie.get("movieFile") if movie.get("hasFile") else None
            self.files = [f] if f and f.get("id") else []
            return
        show = app.in_library(p.tvdb_id)
        if not show:
            raise ProblemError(tr("Sonarr doesn't have that show."), 404)
        self.arr_id = show["id"]
        rows = app.get("/episode", seriesId=self.arr_id, seasonNumber=p.season) or []
        if p.episode is not None:
            rows = [e for e in rows if e.get("episodeNumber") == p.episode]
            if not rows:
                raise ProblemError(
                    tr(
                        "Sonarr has no episode {episode} in season {season}.",
                        episode=p.episode,
                        season=p.season,
                    ),
                    404,
                )
        elif episode_numbers(p):
            wanted = set(episode_numbers(p))
            rows = [e for e in rows if e.get("episodeNumber") in wanted]
            if not rows:
                raise ProblemError(
                    tr("Sonarr has none of those episodes in season {season}.", season=p.season), 404
                )
        if not rows:
            raise ProblemError(tr("Sonarr has no season {season} of that show.", season=p.season), 404)
        self.episodes = rows
        file_ids = {e["episodeFileId"] for e in rows if e.get("hasFile") and e.get("episodeFileId")}
        found = app.get("/episodefile", seriesId=self.arr_id) if file_ids else []
        self.files = [f for f in found or [] if f.get("id") in file_ids]

    @property
    def missing_only(self) -> bool:
        """Missing episodes or tracks: nothing to block or delete, only to fetch."""
        return self.p.type in ("episodes", "tracks")

    def release_query(self) -> dict:
        if self.p.kind == KIND_MUSIC:
            return {"albumId": self.arr_id}
        if self.p.kind == KIND_MOVIE:
            return {"movieId": self.arr_id}
        if self.p.episode is not None or len(self.episodes) == 1:
            return {"episodeId": self.episodes[0]["id"]}
        return {"seriesId": self.arr_id, "seasonNumber": self.p.season}

    def watch(self) -> list[int]:
        """The episodes that should have a new copy once the fix is done
        (none for a movie or an album: their files are checked instead)."""
        if self.p.kind != KIND_TV:
            return []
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
    if p.kind not in ARR:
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
        "discography": bool(r.get("discography")),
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
    path = {KIND_MOVIE: "/moviefile/", KIND_TV: "/episodefile/", KIND_MUSIC: "/trackfile/"}[t.p.kind]
    for f in t.files:
        app.delete(path + str(int(f["id"])))
    names = [_file_name(f) for f in t.files]
    if t.p.kind == KIND_MUSIC and len(names) > 3:
        done.append(f"Deleted {len(names)} tracks")
    else:
        done += [f"Deleted {n}" for n in names]
    return done


def _block(app, t: _Target) -> list[str]:
    """Mark the grab behind each bad file failed, which blocklists it."""
    key = "episodeId"
    if t.p.kind == KIND_MUSIC:
        if not t.artist_id:
            return []
        history = app.get("/history/artist", artistId=t.artist_id, albumId=t.arr_id) or []
        # An album's tracks can come from several downloads: each track's
        # newest import (or, when Lidarr doesn't say, the newest one).
        files = {f["id"] for f in t.files}
        wanted = {
            r["id"] for r in app.tracks(t.arr_id) if r.get("id") and r.get("trackFileId") in files
        } or None
        key = "trackId"
    elif t.p.kind == KIND_MOVIE:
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
        ep = h.get(key)
        if ep in wanted and ep not in seen:
            seen.add(ep)
            if h["downloadId"] not in downloads:
                downloads.append(h["downloadId"])
    if not downloads and t.p.kind == KIND_MUSIC:
        # Lidarr didn't say which track came from where: the newest import.
        newest = next((h for h in history if h.get("eventType") in IMPORTED and h.get("downloadId")), None)
        if newest is not None:
            downloads.append(newest["downloadId"])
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
    log.info("Problem %s: %s started by user %s (%s)", p.id, fix, admin.id, p.fix_detail)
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
    if p.kind not in ARR:
        return _search_library(db, p, admin, part)
    try:
        with _arr(db, p) as app:
            t = _Target(app, p)
            done = _block_and_delete(app, t)
            if p.kind == KIND_MUSIC:
                app.command("AlbumSearch", albumIds=[t.arr_id])
            elif p.kind == KIND_MOVIE:
                app.command("MoviesSearch", movieIds=[t.arr_id])
            elif p.episode is not None or episode_numbers(p):
                app.command("EpisodeSearch", episodeIds=[e["id"] for e in t.episodes])
            else:
                app.command("SeasonSearch", seriesId=t.arr_id, seasonNumber=p.season)
            done.append("Searching for a new copy")
    except ArrError as e:
        raise ProblemError(str(e), 502) from e
    return _started(db, p, admin, "search", done, t.arr_id, episodes=t.watch())


# --- books, comics and games: Bindarr and Arcadarr ---------------------------------------

PART_WORDS = {"ebook": keep("Ebook"), "audiobook": keep("Audiobook"), "comic": keep("Comic")}
READ_ONLY = keep(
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
        raise ProblemError(tr("{service} doesn't have it any more.", service=SERVICE[p.kind].title()), 404)
    return got


def _update_needed(app, e: ArrError) -> ProblemError | None:
    """An older Bindarr or Arcadarr has no such address."""
    if e.status == 404 and e.detail == "Not Found":
        return ProblemError(tr("{app} needs an update to search again from here.", app=app.name.title()), 502)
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
        raise ProblemError(tr(READ_ONLY), 409)
    if p.kind == KIND_GAME:
        copies = [{"part": None, "label": tr("Game"), "files": [f["name"] for f in found]}] if found else []
    else:
        parts = ("comic",) if p.kind == KIND_COMIC else ("ebook", "audiobook")
        copies = [
            {"part": f["format"], "label": tr(PART_WORDS[f["format"]]), "files": [f["name"]]}
            for f in found
            if f.get("format") in parts
        ]
    if not copies:
        raise ProblemError(tr("{service} has no copy of it any more.", service=SERVICE[p.kind].title()), 404)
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
                        raise ProblemError(tr("Which copy: the ebook or the audiobook?"), 422)
                    answer = (
                        app.post(f"/books/{item_id}/search-again", {"format": part, "reason": reason}) or {}
                    )
                    blocked = [answer["blocked"]] if isinstance(answer.get("blocked"), str) else []
                    deleted = [answer["deleted"]] if isinstance(answer.get("deleted"), str) else []
            except ArrError as e:
                if p.kind == KIND_GAME and e.status == 409:
                    raise ProblemError(tr(READ_ONLY), 409) from e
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


def _arrived_album(app, p: Problem) -> bool:
    """A track came in since the fix started; for missing tracks, the album
    is whole too (a copy still missing some leaves the report open)."""
    start = _aware(p.fix_at)
    rows = app.get("/trackfile", albumId=p.fix_arr_id) or []
    added = [_parse(f.get("dateAdded")) for f in rows if isinstance(f, dict)]
    if not any(when is not None and when >= start for when in added):
        return False
    if p.type != "tracks":
        return True
    stats = (app.get(f"/album/{p.fix_arr_id}") or {}).get("statistics") or {}
    # trackCount leaves out an unmonitored album's missing tracks; totalTrackCount doesn't.
    total = int(stats.get("totalTrackCount") or stats.get("trackCount") or 0)
    return not total or int(stats.get("trackFileCount") or 0) >= total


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
    KIND_MANGA: _arrived_book,
    KIND_MAGAZINE: _arrived_book,
    KIND_GAME: _arrived_game,
    KIND_MUSIC: _arrived_album,
}


def check_fixes(db: Session, service: str, app, server_id: int | None = None) -> int:
    """Close the reports whose new copy has arrived, and tell the person who
    reported each. Returns how many closed. With ``server_id`` (one of
    several Radarr, Sonarr or Lidarr servers), only the reports about what
    that server has."""
    closed = 0
    several = server_id is not None and len(config.servers(db, service, False, ready=True)) > 1
    for p in fixing(db, service):
        if several and _fix_server_id(db, p) != server_id:
            continue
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
