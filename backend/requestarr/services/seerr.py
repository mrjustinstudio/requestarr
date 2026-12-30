"""Copy users and open requests from Overseerr, Jellyseerr or Seerr (one
API: Seerr is the two joined), through Seerr's own API.

- Whoever runs Requestarr enters Seerr's address and its API key (Seerr:
  Settings, General, API Key) on the Settings page. Requestarr only reads
  from Seerr; nothing there changes, and Seerr can keep running.
- It works like the copy from Ombi (services/ombi.py does the copying):
  users become profiles with no password yet, admins stay admins, people
  Seerr auto-approved stay auto-approved, and request managers become
  request managers. Open requests (pending, approved, or approved but
  failed to send) are copied with their date; declined and finished ones
  aren't. A trial run checks everything and saves nothing, and running it
  twice copies nothing twice.
- Seerr keeps each person's Plex, Jellyfin or Emby account. A profile that
  is already linked to that account is the same person. New profiles, and
  ones an admin picked, are linked to it, so people sign in with Plex,
  Jellyfin or Emby as they did in Seerr. A profile matched only by its
  user name is never linked: a name proves nothing.
- 4K requests go to the 4K Radarr or Sonarr, when there is one.
- Seerr's requests carry TMDB numbers only, so each title, year and poster
  is read from Seerr's own movie and TV pages (Seerr asks TMDB for them).
- No alerts are sent for copied requests. Nothing about people goes to the
  log, only counts.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import MEDIA_EMBY, MEDIA_JELLYFIN, MEDIA_PLEX, MediaLink, Setting
from . import config, ombi
from .ombi import Job, OmbiError, Progress, Report
from .words import Words, say

log = logging.getLogger(__name__)

TIMEOUT = 60
LIST_TIMEOUT = httpx.Timeout(300, connect=15)
# How many rows Requestarr asks for at a time.
PAGE = 100
# A page count no real Seerr reaches (stops a loop on a strange answer).
MOST_PAGES = 2000
SYNC = False
MATCHES_SETTING = "seerr_matches"

# Seerr's permissions (server/lib/permissions.ts). An admin has them all.
ADMIN = 2
MANAGE_REQUESTS = 16
AUTO_APPROVE = 128
AUTO_APPROVE_MOVIE = 256
AUTO_APPROVE_TV = 512
REQUEST_4K = 1024 | 2048 | 4096

# Request statuses (server/constants/media.ts).
PENDING, APPROVED, DECLINED, FAILED, COMPLETED = 1, 2, 3, 4, 5
# A title's status there: on the server.
AVAILABLE = 5
# Who someone is there (server/constants/user.ts): Plex, local, Jellyfin, Emby.
USER_PLEX, USER_JELLYFIN, USER_EMBY = 1, 3, 4


class SeerrError(OmbiError):
    pass


# --- where Seerr is ----------------------------------------------------------------


def get_settings(db: Session) -> dict:
    out = {}
    for name in ("url", "api_key"):
        row = db.get(Setting, f"seerr_{name}")
        out[name] = row.value if row and row.value else None
    return out


def public_settings(db: Session) -> dict:
    s = get_settings(db)
    return {"url": s["url"], "api_key_set": bool(s["api_key"])}


def save_settings(db: Session, url: str | None, api_key: str | None) -> None:
    for name, value in (("url", url), ("api_key", api_key)):
        row = db.get(Setting, f"seerr_{name}")
        if row is None:
            db.add(Setting(key=f"seerr_{name}", value=value or ""))
        else:
            row.value = value or ""
    db.commit()


def get_matches(db: Session) -> dict[str, int]:
    return ombi.get_matches(db, MATCHES_SETTING)


def save_matches(db: Session, matches: dict[str, int]) -> None:
    ombi.save_matches(db, matches, MATCHES_SETTING)


class SeerrApi:
    def __init__(self, url: str, api_key: str, transport: httpx.BaseTransport | None = None, timeout=TIMEOUT):
        self.url = url
        self.http = httpx.Client(
            base_url=url,
            headers={"X-Api-Key": api_key, "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self.http.close()

    def get(self, path: str, params: dict | None = None, *, missing_ok: bool = False):
        try:
            r = self.http.get(path, params=params)
        except httpx.TimeoutException as e:
            raise SeerrError(say("Seerr took too long to answer. Try again in a minute.")) from e
        except httpx.HTTPError as e:
            raise SeerrError(
                say("Can't reach Seerr at {url}. Check the address and port.", url=self.url)
            ) from e
        if r.status_code in (401, 403):
            raise SeerrError(
                say("Seerr turned down the API key. Copy it again from Seerr: Settings, General, API Key.")
            )
        if r.status_code == 404 and missing_ok:
            return None
        if r.status_code >= 400:
            raise SeerrError(
                say(
                    "Seerr answered {status} for {path}. Is this Overseerr, Jellyseerr or Seerr?",
                    status=r.status_code,
                    path=path,
                )
            )
        try:
            return r.json()
        except ValueError as e:
            raise SeerrError(
                say("That address answered, but not like Seerr does. Check the address and port.")
            ) from e

    def pages(self, path: str, params: dict | None = None) -> Iterator[dict]:
        """Every row of a list Seerr answers a page at a time."""
        skip = 0
        for _ in range(MOST_PAGES):
            data = self.get(path, (params or {}) | {"take": PAGE, "skip": skip})
            rows = data.get("results") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                raise SeerrError(say("Seerr's answer for {path} wasn't a list. Is this Seerr?", path=path))
            yield from (row for row in rows if isinstance(row, dict))
            total = (data.get("pageInfo") or {}).get("results")
            skip += PAGE
            if not rows or not isinstance(total, int) or skip >= total:
                return

    def check(self) -> int:
        """Reach Seerr with the key; say how many users it has."""
        status = self.get("/api/v1/status")
        if not isinstance(status, dict) or "version" not in status:
            raise SeerrError(
                say("That address answered, but not like Seerr does. Check the address and port.")
            )
        users = self.get("/api/v1/user", {"take": 1})
        total = (users.get("pageInfo") or {}).get("results") if isinstance(users, dict) else None
        return total if isinstance(total, int) else 0


def connect(db: Session) -> SeerrApi:
    s = get_settings(db)
    if not (s["url"] and s["api_key"]):
        raise SeerrError(say("Enter Seerr's address and API key first."))
    return SeerrApi(s["url"], s["api_key"], transport=config.TRANSPORT, timeout=LIST_TIMEOUT)


# --- reading Seerr ---------------------------------------------------------------------


def _text(value) -> str:
    return str(value).strip() if value not in (None, "") else ""


def _accounts(u: dict) -> list[tuple[str, str, str]]:
    """Their media server accounts: [(kind, account id, name)]."""
    out = []
    if u.get("plexId"):
        out.append(
            (MEDIA_PLEX, str(u["plexId"]), _text(u.get("plexUsername")) or _text(u.get("displayName")))
        )
    if u.get("jellyfinUserId"):
        kind = MEDIA_EMBY if u.get("userType") == USER_EMBY else MEDIA_JELLYFIN
        out.append(
            (kind, str(u["jellyfinUserId"]), _text(u.get("jellyfinUsername")) or _text(u.get("displayName")))
        )
    return [(kind, ref[:64], name[:128]) for kind, ref, name in out]


def _roles(permissions) -> set[str]:
    """Seerr's permissions as the role names the copy knows (Ombi's)."""
    p = permissions if isinstance(permissions, int) else 0
    roles = set()
    if p & ADMIN:
        return {"admin", "autoapprovemovie", "autoapprovetv"}
    if p & MANAGE_REQUESTS:
        roles.add("poweruser")
    if p & (AUTO_APPROVE | AUTO_APPROVE_MOVIE):
        roles.add("autoapprovemovie")
    if p & (AUTO_APPROVE | AUTO_APPROVE_TV):
        roles.add("autoapprovetv")
    return roles


def read_users(api: SeerrApi) -> list[dict]:
    out = []
    for u in api.pages("/api/v1/user", {"sort": "created"}):
        if not isinstance(u.get("id"), int):
            continue
        email = _text(u.get("email"))
        name = (
            _text(u.get("username"))
            or _text(u.get("plexUsername"))
            or _text(u.get("jellyfinUsername"))
            or email
        )
        shown = _text(u.get("displayName"))
        out.append(
            {
                "id": f"seerr:{u['id']}",
                "username": name,
                "alias": shown if shown and shown != name else None,
                "email": email or None,
                "movie_limit": u.get("movieQuotaLimit"),
                "episode_limit": u.get("tvQuotaLimit"),
                "roles": _roles(u.get("permissions")),
                "four_k": isinstance(u.get("permissions"), int) and bool(u["permissions"] & REQUEST_4K),
                "accounts": _accounts(u),
            }
        )
    return out


def read_requests(api: SeerrApi) -> tuple[list[dict], list[dict]]:
    """Open requests: (movies, shows), in the shapes the copy takes. Titles
    come later (``add_titles``)."""
    movies: list[dict] = []
    shows: list[dict] = []
    for r in api.pages("/api/v1/request", {"filter": "all", "sort": "added", "sortDirection": "asc"}):
        status = r.get("status")
        if status not in (PENDING, APPROVED, FAILED) or not isinstance(r.get("id"), int):
            continue
        m = r.get("media") if isinstance(r.get("media"), dict) else {}
        four_k = bool(r.get("is4k"))
        if (m.get("status4k") if four_k else m.get("status")) == AVAILABLE:
            continue
        who = r.get("requestedBy") if isinstance(r.get("requestedBy"), dict) else {}
        row = {
            "id": f"seerr:{r['id']}",
            "user_id": f"seerr:{who.get('id')}",
            # Failed: approved, but sending it to Radarr or Sonarr didn't work.
            "approved": status in (APPROVED, FAILED),
            "requested_at": r.get("createdAt"),
            "tmdb_id": m.get("tmdbId"),
            "imdb_id": m.get("imdbId"),
            "title": None,
            "poster": None,
            "released": None,
            "is_4k": four_k,
            "only_4k": False,
        }
        kind = r.get("type") or m.get("mediaType")
        if kind == "movie":
            movies.append(row)
        elif kind == "tv":
            seasons = set()
            for s in r.get("seasons") or []:
                n = s.get("seasonNumber") if isinstance(s, dict) else None
                if isinstance(n, int) and n >= 0 and s.get("status") not in (DECLINED, COMPLETED):
                    seasons.add(n)
            shows.append(row | {"tvdb_id": m.get("tvdbId"), "seasons": sorted(seasons)})
    return movies, shows


def _details(api: SeerrApi, kind: str, tmdb_id: int) -> dict | None:
    """A title's name, date, poster and other numbers, from Seerr's own
    movie or TV page. None when Seerr can't find it."""
    data = api.get(f"/api/v1/{kind}/{tmdb_id}", missing_ok=True)
    if not isinstance(data, dict):
        return None
    ids = data.get("externalIds") if isinstance(data.get("externalIds"), dict) else {}
    return {
        "title": _text(data.get("title") or data.get("name")) or None,
        "released": data.get("releaseDate") or data.get("firstAirDate"),
        "poster": data.get("posterPath"),
        "imdb_id": data.get("imdbId") or ids.get("imdbId"),
        "tvdb_id": ids.get("tvdbId"),
    }


def add_titles(
    api: SeerrApi, movies: list[dict], shows: list[dict], done: set[str], report: Report, progress: Progress
):
    """Fill in each request's title, year and poster. Ones Seerr can't
    name are left out. Returns (movies, shows) still to copy."""
    keep: dict[str, list[dict]] = {}
    for kind, rows, prefix in (("movie", movies, "movie"), ("tv", shows, "tv")):
        todo = [r for r in rows if f"{prefix}:{r['id']}" not in done and ombi._int(r["tmdb_id"])]
        found = ombi._lookup_all(
            lambda n, kind=kind: _details(api, kind, n),
            [ombi._int(r["tmdb_id"]) for r in todo],
            progress,
            "seerr",
            ombi.keep("Reading titles from Seerr"),
        )
        keep[kind] = []
        for r in rows:
            if f"{prefix}:{r['id']}" in done:
                continue
            tmdb_id = ombi._int(r["tmdb_id"])
            info = found.get(tmdb_id) if tmdb_id else None
            if not info or not info["title"]:
                what = f"TMDB {tmdb_id}" if tmdb_id else say("A request")
                report.skipped.append((what, say("Seerr couldn't say what it is")))
                continue
            r["title"], r["released"], r["poster"] = info["title"], info["released"], info["poster"]
            r["imdb_id"] = r["imdb_id"] or info["imdb_id"]
            if kind == "tv":
                r["tvdb_id"] = r["tvdb_id"] or info["tvdb_id"]
            keep[kind].append(r)
    return keep["movie"], keep["tv"]


def read_left_out(api: SeerrApi) -> list[Words]:
    data = api.get("/api/v1/issue", {"take": 1, "filter": "open"}, missing_ok=True)
    total = (data.get("pageInfo") or {}).get("results") if isinstance(data, dict) else None
    if isinstance(total, int) and total > 0:
        return [say("Not copied: {n} open issue reports (Requestarr doesn't take them).", n=total)]
    return []


# --- copying ---------------------------------------------------------------------------


def _known(db: Session, users: list[dict]) -> dict[str, tuple[int, str]]:
    """People whose Plex, Jellyfin or Emby account is linked to a profile
    here already: {Seerr id: (profile id, how)}."""
    from . import media  # here: media and ombi import each other

    out: dict[str, tuple[int, str]] = {}
    for u in users:
        for kind, ref, _ in u["accounts"]:
            link = media.link_for(db, kind, ref)
            if link is not None:
                out[u["id"]] = (link.user_id, f"same {media.MEDIA_NAMES[kind]} account")
                break
    return out


def _link_accounts(db: Session, users: list[dict], mapped: dict, report: Report) -> None:
    """Link each new or picked profile to its Seerr account(s)."""
    from . import media

    how = {w["ombi_id"]: w["how"] for w in report.who}
    for u in users:
        user = mapped.get(u["id"])
        if user is None or how.get(u["id"]) == "same name":
            continue
        for kind, ref, name in u["accounts"]:
            if media.link_for(db, kind, ref) is not None:
                continue
            mine = db.scalar(select(MediaLink.id).where(MediaLink.user_id == user.id, MediaLink.kind == kind))
            if mine is not None:
                continue
            db.add(MediaLink(user_id=user.id, kind=kind, ref=ref, name=name or user.username))
            db.flush()
            report.linked.append((user.username, media.MEDIA_NAMES[kind]))


def copy(db: Session, api: SeerrApi, *, dry_run: bool = False, progress: Progress | None = None) -> Report:
    p = progress or Progress()
    report = Report(dry_run=dry_run, source="Seerr")
    with p.phase("seerr", ombi.keep("Reading Seerr's users")):
        users = read_users(api)
    with p.phase("seerr", ombi.keep("Reading Seerr's requests")):
        movies, shows = read_requests(api)
        report.not_copied = read_left_out(api)
    movies, shows = add_titles(api, movies, shows, ombi._copied_refs(db), report, p)
    four_k = sum(1 for u in users if u["four_k"] and "admin" not in u["roles"])
    if four_k:
        report.warnings.append(
            say(
                "Could ask for 4K in Seerr: {n}. Turn on 4K for their role on the Roles page if you want that here.",
                n=four_k,
            )
        )
    try:
        mapped = ombi._copy_users(db, users, report, matches=get_matches(db), known=_known(db, users))
        _link_accounts(db, users, mapped, report)
        ombi._copy_movies(db, movies, mapped, report, p)
        ombi._copy_shows(db, shows, mapped, report, p)
        with p.phase("save", ombi.keep("Finishing") if dry_run else ombi.keep("Saving")):
            if dry_run:
                db.rollback()
            else:
                db.commit()
    except BaseException:
        db.rollback()
        raise
    return report


# --- runs in the background ------------------------------------------------------------

_jobs_lock = threading.Lock()
_job: Job | None = None
_last_id = 0


def current() -> Job | None:
    """The run going now, or the last one since Requestarr started."""
    return _job


def start(db: Session, *, dry_run: bool, by: int) -> Job:
    """Start a trial run or the copy in the background. One copy at a time,
    from Ombi or Seerr (they share the lock)."""
    global _job, _last_id
    api = connect(db)
    if not ombi.RUNNING.acquire(blocking=False):
        api.close()
        raise SeerrError(say("A copy is already running. Wait for it to finish."))
    with _jobs_lock:
        _last_id += 1
        job = _job = Job(_last_id, dry_run, by)
    log.info("Seerr %s started by user %s", _what(job), by)
    ombi.run_alone(_work, job, api, name="seerr-import", sync=SYNC)
    return job


def _what(job: Job) -> str:
    return "trial run" if job.dry_run else "copy"


def _work(job: Job, api: SeerrApi) -> None:
    db = SessionLocal()
    try:
        report = copy(db, api, dry_run=job.dry_run, progress=job.progress)
        job.result = report.out()
        job.ended = time.monotonic()
        job.state = "done"
        took = job.progress.phases
        log.info(
            "Seerr %s finished in %.1f s: %s new users, %s linked, %s movies, %s shows, %s left out "
            "(Seerr %.1f s, Radarr %.1f s, TVDB numbers %.1f s, Sonarr %.1f s)",
            _what(job),
            job.seconds,
            len(report.new_users),
            len(report.linked),
            report.movies,
            report.shows,
            len(report.skipped),
            took.get("seerr", 0.0),
            took.get("radarr", 0.0),
            took.get("tmdb", 0.0),
            took.get("sonarr", 0.0),
        )
    except OmbiError as e:
        job.error = e.words
        job.ended = time.monotonic()
        job.state = "failed"
        log.warning("Seerr %s stopped after %.1f s: %s", _what(job), job.seconds, e)
    except Exception:
        job.error = say("Something went wrong during the copy. The Logs page has the details.")
        job.ended = time.monotonic()
        job.state = "failed"
        log.exception("Seerr %s failed after %.1f s", _what(job), job.seconds)
    finally:
        db.close()
        api.close()
        ombi.RUNNING.release()
