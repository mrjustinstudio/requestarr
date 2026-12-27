"""Copy Ombi's users and their open requests into Requestarr, through
Ombi's own API (Ombi 4).

- Whoever runs Requestarr enters Ombi's address and its API key (Ombi:
  Settings, Ombi, API key) on the Settings page. Requestarr only reads from
  Ombi; nothing in Ombi changes, and Ombi can keep running.
- Users become profiles with no password yet; an admin sets a first
  password on the Profiles page and each person picks their own at their
  first sign-in. Ombi admins stay admins, people Ombi auto-approved for
  both movies and TV stay auto-approved, and disabled users stay turned
  off. Their email is kept for alerts, which stay off until they turn them
  on.
- Open requests (not available, not denied) are copied with their date.
  One that Ombi approved is followed straight away if Radarr or Sonarr has
  it; if not, it waits for approval again. Anything already on the server
  is left out.
- Safe to run twice: users and requests copied before are recognised.
- A trial run (dry_run) does all the checks and reports, and saves nothing.
- No alerts are sent for copied requests. Nothing about people (names,
  addresses) goes to the log, only counts.
- A run happens in the background (``start``): a big Ombi takes longer than
  a reverse proxy waits for one page load. The Settings page asks
  ``current()`` how it's going. Radarr's and Sonarr's libraries are read
  once each (asking about one show at a time took Sonarr 20 s a call on a
  1,000-show library); TMDB is asked a few at a time over one connection.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import (
    KIND_MOVIE,
    KIND_TV,
    OPEN_STATUSES,
    ROLE_ADMIN,
    ROLE_USER,
    STATUS_APPROVED,
    STATUS_PENDING,
    MediaRequest,
    Setting,
    User,
    utcnow,
)
from . import alerts, config, tmdb
from .arr import ArrError

log = logging.getLogger(__name__)

_NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{1,31}$")
_NAME_BAD = re.compile(r"[^A-Za-z0-9 ._-]+")
TIMEOUT = 60
# Ombi's request lists can take minutes on a big Ombi; a run is in the
# background, so it can wait.
LIST_TIMEOUT = httpx.Timeout(300, connect=15)
# How many lookups run at once (Radarr, Sonarr, TMDB).
WORKERS = 6
# One copy at a time.
RUNNING = threading.Lock()
# Tests: run jobs right away instead of on a thread.
SYNC = False
# Which profile each Ombi user goes to, as an admin picked.
MATCHES_SETTING = "ombi_matches"
_IMDB = re.compile(r"^tt\d{5,10}$")


class OmbiError(Exception):
    pass


@dataclass
class Report:
    dry_run: bool
    new_users: list[str] = field(default_factory=list)
    new_admins: list[str] = field(default_factory=list)
    turned_off: list[str] = field(default_factory=list)
    # (Ombi user, profile already here, why): "same name" or "your choice".
    matched: list[tuple[str, str, str]] = field(default_factory=list)
    renamed: list[tuple[str, str, str]] = field(default_factory=list)
    # Every Ombi user and the profile they go to, for the Settings page.
    who: list[dict] = field(default_factory=list)
    had_limits: int = 0
    movies: int = 0
    shows: int = 0
    approved: int = 0
    waiting_again: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)
    not_copied: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def out(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "lines": self.lines(),
            "new_profiles": len(self.new_users),
            "movies": self.movies,
            "shows": self.shows,
            "users": self.who,
        }

    def lines(self) -> list[str]:
        out = ["Trial run: nothing was saved." if self.dry_run else "Copied from Ombi."]
        out.append(
            f"New profiles: {len(self.new_users)}"
            + (f" ({', '.join(self.new_users)})" if self.new_users else "")
        )
        if self.new_admins:
            out.append(f"  Admins: {', '.join(self.new_admins)}")
        if self.turned_off:
            out.append(f"  Turned off, as in Ombi: {', '.join(self.turned_off)}")
        for old, new, why in self.renamed:
            out.append(f"  {old!r} became {new!r} ({why})")
        if self.matched:
            out.append("Going to profiles already here:")
            out.extend(
                f"  {ombi_user} (Ombi) → {profile} ({how})" for ombi_user, profile, how in self.matched
            )
        if self.had_limits:
            out.append(
                f"{self.had_limits} had request limits in Ombi; set limits on the Profiles page if you want them."
            )
        out.append(f"Requests: {self.movies} movies, {self.shows} shows")
        if self.approved:
            out.append(f"  {self.approved} already approved, followed from now on")
        if self.waiting_again:
            out.append(
                f"  {self.waiting_again} approved in Ombi but not in Radarr/Sonarr: they wait for your approval"
            )
        if self.skipped:
            out.append(f"Left out: {len(self.skipped)}")
            out.extend(f"  {title}: {why}" for title, why in self.skipped)
        out.extend(self.not_copied)
        out.extend(f"Note: {w}" for w in self.warnings)
        if self.new_users:
            out.append(
                "Copied profiles have no password yet: set a first password for each on the Profiles page. "
                "They choose their own at their first sign-in."
            )
        return out


# --- where Ombi is ----------------------------------------------------------------


def get_settings(db: Session) -> dict:
    out = {}
    for name in ("url", "api_key"):
        row = db.get(Setting, f"ombi_{name}")
        out[name] = row.value if row and row.value else None
    return out


def public_settings(db: Session) -> dict:
    s = get_settings(db)
    return {"url": s["url"], "api_key_set": bool(s["api_key"])}


def save_settings(db: Session, url: str | None, api_key: str | None) -> None:
    for name, value in (("url", url), ("api_key", api_key)):
        row = db.get(Setting, f"ombi_{name}")
        if row is None:
            db.add(Setting(key=f"ombi_{name}", value=value or ""))
        else:
            row.value = value or ""
    db.commit()


def get_matches(db: Session) -> dict[str, int]:
    """Who each Ombi user is, as an admin picked: {Ombi user id: profile
    id}, 0 for a new profile. Ombi users not here go by an earlier copy or
    the same user name."""
    row = db.get(Setting, MATCHES_SETTING)
    try:
        data = json.loads(row.value) if row and row.value else {}
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}


def save_matches(db: Session, matches: dict[str, int]) -> None:
    row = db.get(Setting, MATCHES_SETTING)
    value = json.dumps(matches, sort_keys=True)
    if row is None:
        db.add(Setting(key=MATCHES_SETTING, value=value))
    else:
        row.value = value
    db.commit()


# --- reading Ombi --------------------------------------------------------------------

# Parts of Ombi's answers Requestarr never needs: the full user record that
# comes with each request, and links back up the tree.
_DROP = {
    "requesteduser",
    "parentrequest",
    "childrequest",
    "season",
    "issues",
    "episodes",
    "userqualityprofiles",
}


def _lower(value):
    """Ombi's JSON with every key in lower case, so camelCase and PascalCase
    read the same."""
    if isinstance(value, dict):
        return {str(k).lower(): _lower(v) for k, v in value.items() if str(k).lower() not in _DROP}
    if isinstance(value, list):
        return [_lower(v) for v in value]
    return value


class OmbiApi:
    def __init__(self, url: str, api_key: str, transport: httpx.BaseTransport | None = None, timeout=TIMEOUT):
        self.url = url
        self.http = httpx.Client(
            base_url=url,
            headers={"ApiKey": api_key, "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self.http.close()

    def get(self, path: str, *, optional: bool = False):
        try:
            r = self.http.get(path)
        except httpx.TimeoutException as e:
            raise OmbiError("Ombi took too long to answer. Try again in a minute.") from e
        except httpx.HTTPError as e:
            raise OmbiError(f"Can't reach Ombi at {self.url}. Check the address and port.") from e
        if r.status_code == 401:
            raise OmbiError("Ombi turned down the API key. Copy it again from Ombi: Settings, Ombi, API key.")
        if r.status_code >= 400:
            if optional:
                return None
            raise OmbiError(f"Ombi answered {r.status_code} for {path}. Is this Ombi 4?")
        try:
            data = r.json()
        except ValueError as e:
            raise OmbiError(
                "That address answered, but not like Ombi does. Check the address and port."
            ) from e
        return _lower(data)

    def rows(self, path: str) -> list[dict]:
        data = self.get(path)
        if not isinstance(data, list):
            raise OmbiError(f"Ombi's answer for {path} wasn't a list. Is this Ombi 4?")
        return [row for row in data if isinstance(row, dict)]

    def check(self) -> int:
        """Reach Ombi with the key; say how many users it has."""
        self.get("/api/v1/Status")
        return len(self.rows("/api/v1/Identity/Users"))


def connect(db: Session) -> OmbiApi:
    s = get_settings(db)
    if not (s["url"] and s["api_key"]):
        raise OmbiError("Enter Ombi's address and API key first.")
    return OmbiApi(s["url"], s["api_key"], transport=config.TRANSPORT, timeout=LIST_TIMEOUT)


class Progress:
    """Where a run is, for the Settings page, and how long each part took
    (seconds per part, for the log)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.step = "Starting"
        self.done = 0
        self.total = 0
        self.phases: dict[str, float] = {}

    @contextmanager
    def phase(self, name: str, step: str, total: int = 0) -> Iterator[None]:
        with self._lock:
            self.step, self.done, self.total = step, 0, total
        began = time.monotonic()
        try:
            yield
        finally:
            with self._lock:
                self.phases[name] = self.phases.get(name, 0.0) + time.monotonic() - began

    def tick(self) -> None:
        with self._lock:
            self.done += 1


def _lookup_all(fn: Callable, keys: Iterable, progress: Progress, name: str, step: str) -> dict:
    """``fn(key)`` for each key, a few at a time: {key: answer}. The first
    error stops the rest and is raised."""
    keys = list(dict.fromkeys(k for k in keys if k is not None))
    found: dict = {}
    if not keys:
        return found
    with progress.phase(name, step, len(keys)), ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(fn, k): k for k in keys}
        try:
            for f in as_completed(futures):
                found[futures[f]] = f.result()
                progress.tick()
        except BaseException:
            for f in futures:
                f.cancel()
            raise
    return found


def _yes(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return bool(value)


def _int(value) -> int | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _when(value) -> datetime | None:
    if not value:
        return None
    # Ombi sends dates like "2024-03-01T18:22:05.1234567Z", in UTC. Never
    # set is year 1.
    text = str(value).strip().replace("T", " ")
    for fmt, size in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d", 10)):
        try:
            when = datetime.strptime(text[:size], fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
        return when if when.year > 1800 else None
    return None


def _year(value) -> int | None:
    when = _when(value)
    return when.year if when else None


def _poster(path) -> str | None:
    if not path:
        return None
    path = str(path).strip()
    if path.startswith("https://"):
        return path[:512]
    if path.startswith("/") and len(path) < 200:
        return tmdb.poster(path)
    return None


def read_users(api: OmbiApi) -> list[dict]:
    out = []
    for u in api.rows("/api/v1/Identity/Users"):
        if not u.get("id"):
            continue
        roles = {
            str(c.get("value") or "").lower()
            for c in (u.get("claims") or [])
            if isinstance(c, dict) and _yes(c.get("enabled"))
        }
        out.append(
            {
                "id": str(u["id"]),
                "username": u.get("username"),
                "alias": u.get("alias"),
                "email": u.get("emailaddress"),
                "movie_limit": u.get("movierequestlimit"),
                "episode_limit": u.get("episoderequestlimit"),
                "roles": roles,
            }
        )
    return out


def read_movies(api: OmbiApi) -> list[dict]:
    out = []
    for m in api.rows("/api/v1/Request/movie"):
        if _yes(m.get("available")) or _yes(m.get("denied")):
            continue
        out.append(
            {
                "id": m.get("id"),
                "title": m.get("title"),
                "tmdb_id": m.get("themoviedbid"),
                "imdb_id": m.get("imdbid"),
                "poster": m.get("posterpath"),
                "released": m.get("releasedate"),
                "approved": m.get("approved"),
                "user_id": m.get("requesteduserid"),
                "requested_at": m.get("requesteddate"),
                # Asked for in 4K only: Requestarr has no 4K.
                "only_4k": _yes(m.get("has4krequest")) and _when(m.get("requesteddate")) is None,
            }
        )
    return out


def read_shows(api: OmbiApi) -> list[dict]:
    out = []
    for parent in api.rows("/api/v1/Request/tv"):
        for c in parent.get("childrequests") or []:
            if not isinstance(c, dict) or _yes(c.get("available")) or _yes(c.get("denied")):
                continue
            seasons = set()
            for season in c.get("seasonrequests") or []:
                n = season.get("seasonnumber") if isinstance(season, dict) else None
                if isinstance(n, int) and n >= 0:
                    seasons.add(n)
            out.append(
                {
                    "id": c.get("id"),
                    "user_id": c.get("requesteduserid"),
                    "approved": c.get("approved"),
                    "requested_at": c.get("requesteddate"),
                    "title": parent.get("title") or c.get("title") or "A show",
                    "tvdb_id": parent.get("tvdbid"),
                    "tmdb_id": parent.get("externalproviderid"),
                    "imdb_id": parent.get("imdbid"),
                    "poster": parent.get("posterpath"),
                    "released": parent.get("releasedate"),
                    "seasons": sorted(seasons),
                }
            )
    return out


def read_left_out(api: OmbiApi) -> list[str]:
    out = []
    for path, what in (("/api/v1/request/music", "music requests"), ("/api/v1/Issues", "issue reports")):
        rows = api.get(path, optional=True)
        if isinstance(rows, list) and rows:
            out.append(f"Not copied: {len(rows)} {what} (Requestarr doesn't take them).")
    return out


# --- copying -------------------------------------------------------------------------


def _clean_name(raw: str) -> str:
    name = " ".join(str(raw or "").split())
    if "@" in name:
        name = name.split("@", 1)[0]
    name = _NAME_BAD.sub("_", name).strip(" ._-")[:32]
    return name if _NAME_OK.match(name) else ""


def _key(name: str) -> str:
    return " ".join(name.split()).lower()


def _free_name(name: str, taken: dict) -> str:
    """``name``, or ``name 2``, ``name 3``… if a profile has it."""
    n = 1
    candidate = name
    while _key(candidate) in taken:
        n += 1
        candidate = f"{name[:28]} {n}"
    return candidate


def _copy_users(db: Session, users: list[dict], report: Report) -> dict[str, User]:
    by_ref = {u.ombi_ref: u for u in db.scalars(select(User).where(User.ombi_ref.is_not(None)))}
    by_name = {u.username_key: u for u in db.scalars(select(User))}
    by_id = {u.id: u for u in by_name.values()}
    picked = get_matches(db)
    mapped: dict[str, User] = {}
    for n, o in enumerate(users, start=1):
        label = str(o["username"] or o["alias"] or f"ombi user {n}").strip()[:64]
        pick = picked.get(o["id"])
        name = _clean_name(o["username"]) or _clean_name(o["alias"] or "") or f"ombi user {n}"
        existing, how = None, ""
        if pick and pick in by_id:
            # An admin said who this is (one person can have two Ombi users).
            existing, how = by_id[pick], "your choice"
        elif o["id"] in by_ref:
            existing, how = by_ref[o["id"]], "copied before"
        elif pick != 0 and _key(name) in by_name:
            # Same user name: the same person (often the admin), unless an
            # admin picked "a new profile" for them.
            existing, how = by_name[_key(name)], "same name"
        if existing is not None:
            mapped[o["id"]] = existing
            if existing.ombi_ref is None:
                existing.ombi_ref = o["id"]
            report.who.append(
                {
                    "ombi_id": o["id"],
                    "ombi_name": label,
                    "admin": "admin" in o["roles"],
                    "profile_id": existing.id,
                    "profile_name": existing.username,
                    "how": how,
                }
            )
            if how != "copied before":
                report.matched.append((label, existing.username, how))
            continue
        free = _free_name(name, by_name)
        if name != str(o["username"] or "").strip():
            report.renamed.append(
                (str(o["username"] or ""), name, "user names are letters, numbers, spaces, . _ -")
            )
        if free != name:
            report.renamed.append((name, free, "that name is taken here"))
            name = free
        roles = o["roles"]
        email = (o["email"] or "").strip()
        user = User(
            username=name,
            username_key=_key(name),
            display_name=((o["alias"] or "").strip()[:128] or None),
            # No password yet: nobody can sign in as this profile until an
            # admin gives them a way in.
            password_hash="",
            must_change_password=True,
            role=ROLE_ADMIN if "admin" in roles else ROLE_USER,
            auto_approve={"autoapprovemovie", "autoapprovetv"} <= roles,
            is_active="disabled" not in roles,
            email=email if alerts.email_ok(email) else None,
            email_alerts=False,
            ombi_ref=o["id"],
        )
        db.add(user)
        by_name[user.username_key] = user
        mapped[o["id"]] = user
        report.new_users.append(name)
        report.who.append(
            {
                "ombi_id": o["id"],
                "ombi_name": label,
                "admin": user.role == ROLE_ADMIN,
                "profile_id": None,
                "profile_name": name,
                "how": "new",
            }
        )
        if user.role == ROLE_ADMIN:
            report.new_admins.append(name)
        if not user.is_active:
            report.turned_off.append(name)
        if _int(o["movie_limit"]) or _int(o["episode_limit"]):
            report.had_limits += 1
    db.flush()
    return mapped


def _copied_refs(db: Session) -> set[str]:
    return set(db.scalars(select(MediaRequest.ombi_ref).where(MediaRequest.ombi_ref.is_not(None))))


def _open(db: Session, kind: str, column, ident: int) -> list[MediaRequest]:
    stmt = select(MediaRequest).where(
        MediaRequest.kind == kind, column == ident, MediaRequest.status.in_(OPEN_STATUSES)
    )
    return list(db.scalars(stmt))


def _client(db: Session, service: str, report: Report, needed: bool):
    cfg = config.get_config(db, service)
    if config.is_ready(cfg):
        return config.client(service, cfg["url"], cfg["api_key"])
    if needed:
        report.warnings.append(
            f"{service.title()} isn't connected, so requests Ombi approved can't be followed. "
            f"Connect it in Settings first."
        )
    return None


def _copy_movies(
    db: Session, movies: list[dict], users: dict[str, User], report: Report, progress: Progress
) -> None:
    done = _copied_refs(db)
    radarr = _client(db, "radarr", report, any(_yes(m["approved"]) for m in movies))
    try:
        library: dict = {}
        maybe = any(
            f"movie:{m['id']}" not in done and str(m["user_id"]) in users and not m["only_4k"] for m in movies
        )
        if radarr is not None and maybe:
            with progress.phase("radarr", "Reading Radarr's library"):
                try:
                    library = radarr.library()
                except ArrError as e:
                    raise OmbiError(f"Radarr: {e}") from e
        for m in movies:
            ref = f"movie:{m['id']}"
            title = str(m["title"] or "A movie")[:512]
            user = users.get(str(m["user_id"]))
            tmdb_id = _int(m["tmdb_id"])
            if ref in done:
                continue
            if user is None:
                report.skipped.append((title, "the Ombi user who asked is gone"))
                continue
            if m["only_4k"]:
                report.skipped.append((title, "asked for in 4K only (Requestarr has no 4K)"))
                continue
            if tmdb_id is None:
                report.skipped.append((title, "no TMDB id in Ombi"))
                continue
            if _open(db, KIND_MOVIE, MediaRequest.tmdb_id, tmdb_id):
                report.skipped.append((title, "already requested in Requestarr"))
                continue
            in_radarr = library.get(tmdb_id)
            if in_radarr and in_radarr.get("hasFile"):
                report.skipped.append((title, "already on the server"))
                continue
            req = MediaRequest(
                user_id=user.id,
                kind=KIND_MOVIE,
                title=title,
                year=_year(m["released"]),
                tmdb_id=tmdb_id,
                imdb_id=(str(m["imdb_id"])[:16] if m["imdb_id"] else None),
                poster=_poster(m["poster"]),
                units=1,
                created_at=_when(m["requested_at"]) or utcnow(),
                ombi_ref=ref,
            )
            _set_status(req, _yes(m["approved"]), in_radarr, report)
            db.add(req)
            report.movies += 1
    finally:
        if radarr is not None:
            radarr.close()


def _plain(title) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(title or "").lower()).split())


def _show_key(s: dict) -> tuple:
    """What there is to find a show by: (TMDB id, IMDb id, title, year)."""
    imdb_id = str(s["imdb_id"] or "").strip()
    when = _when(s["released"])
    return (
        _int(s["tmdb_id"]),
        imdb_id if _IMDB.match(imdb_id) else None,
        str(s["title"] or "").strip()[:200],
        when.year if when and when.year > 1900 else None,
    )


def _slowly(fn):
    """A TMDB call, waiting and trying again when TMDB asks to slow down."""
    for attempt in range(3):
        try:
            return fn()
        except tmdb.TmdbError as e:
            if "slow down" not in str(e) or attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def _why(e: Exception) -> str:
    return str(e).rstrip(".")


def _tvdb_finder(client, sonarr) -> Callable:
    """fn(show key) -> (TVDB id or None, what was tried). Ombi's TMDB
    number first, then its IMDb id through TMDB, then Sonarr by title and
    year (only one exact match counts)."""

    def find(show: tuple) -> tuple[int | None, str]:
        tmdb_id, imdb_id, title, year = show
        tried: list[str] = []
        if not tmdb_id:
            tried.append("Ombi has no TMDB number")
        elif client is not None:
            try:
                n = _slowly(lambda: client.tvdb_id(tmdb_id))
            except tmdb.TmdbError as e:
                tried.append(_why(e))  # "TMDB answered 404"
            else:
                if n:
                    return n, ""
                tried.append(f"TMDB has no TVDB number for TMDB id {tmdb_id}")
        if not imdb_id:
            tried.append("Ombi has no IMDb number")
        elif client is not None:
            try:
                others = [t for t in _slowly(lambda: client.tv_by_imdb(imdb_id)) if t != tmdb_id]
                for other in others[:2]:
                    n = _slowly(lambda other=other: client.tvdb_id(other))
                    if n:
                        return n, ""
                if others:
                    tried.append(f"TMDB has no TVDB number for IMDb {imdb_id} either")
                elif not tmdb_id:
                    tried.append(f"TMDB has no show for IMDb {imdb_id}")
            except tmdb.TmdbError as e:
                tried.append(f"IMDb {imdb_id} on TMDB: {_why(e)}")
        if sonarr is not None and title:
            try:
                hits = sonarr.lookup(title)
            except ArrError as e:
                tried.append(f"Sonarr search: {_why(e)}")
            else:
                want = _plain(title)
                same = [
                    h
                    for h in hits
                    if isinstance(h, dict) and h.get("tvdbId") and _plain(h.get("title")) == want
                ]
                if year:
                    same = [h for h in same if h.get("year") == year]
                if len({h["tvdbId"] for h in same}) == 1:
                    return same[0]["tvdbId"], ""
                many = "more than one show" if same else "no show"
                tried.append(f"Sonarr has {many} called {title!r}" + (f" from {year}" if year else ""))
        return None, "; ".join(tried)

    return find


def _tvdb_numbers(key: str | None, sonarr, shows: set, progress: Progress) -> dict:
    """TVDB numbers for shows Ombi has none for (newer Ombi keeps TV by
    TMDB): {show key: (tvdb id or None, what was tried)}."""
    if not shows:
        return {}
    client = tmdb.Tmdb(key, transport=config.TRANSPORT) if key else None
    try:
        return _lookup_all(
            _tvdb_finder(client, sonarr), shows, progress, "tmdb", "Finding TV shows' TVDB numbers"
        )
    finally:
        if client is not None:
            client.close()


def _copy_shows(
    db: Session, shows: list[dict], users: dict[str, User], report: Report, progress: Progress
) -> None:
    done = _copied_refs(db)
    sonarr = _client(db, "sonarr", report, any(_yes(s["approved"]) for s in shows))
    key = tmdb.get_key(db)
    try:
        maybe = [
            s for s in shows if f"tv:{s['id']}" not in done and str(s["user_id"]) in users and s["seasons"]
        ]
        found = _tvdb_numbers(key, sonarr, {_show_key(s) for s in maybe if not _int(s["tvdb_id"])}, progress)

        def tvdb_for(s: dict) -> int | None:
            return _int(s["tvdb_id"]) or found.get(_show_key(s), (None, ""))[0]

        library: dict = {}
        if sonarr is not None and maybe:
            # One read of the whole library: Sonarr is slow to answer
            # about one show at a time.
            with progress.phase("sonarr", "Reading Sonarr's library (this can take a minute)"):
                try:
                    library = sonarr.library()
                except ArrError as e:
                    raise OmbiError(f"Sonarr: {e}") from e
        for s in shows:
            ref = f"tv:{s['id']}"
            title = str(s["title"])[:512]
            # Left-out lines carry the TMDB number, to look the show up.
            shown = f"{title} (TMDB {_int(s['tmdb_id'])})" if _int(s["tmdb_id"]) else title
            user = users.get(str(s["user_id"]))
            if ref in done:
                continue
            if user is None:
                report.skipped.append((shown, "the Ombi user who asked is gone"))
                continue
            if not s["seasons"]:
                report.skipped.append((shown, "no seasons listed in Ombi"))
                continue
            tvdb_id = tvdb_for(s)
            if tvdb_id is None:
                tried = found.get(_show_key(s), (None, ""))[1]
                if not key:
                    why = "needs the TMDB key: add it in Settings and run again"
                elif tried:
                    why = f"no TVDB number ({tried})"
                else:
                    why = "no TVDB number in Ombi"
                report.skipped.append((shown, why))
                continue
            asked = {n for q in _open(db, KIND_TV, MediaRequest.tvdb_id, tvdb_id) for n in q.season_list}
            in_sonarr = library.get(tvdb_id)
            complete = set()
            for season in (in_sonarr or {}).get("seasons") or []:
                st = season.get("statistics") or {}
                if st.get("episodeFileCount", 0) > 0 and st.get("percentOfEpisodes", 0) >= 100:
                    complete.add(season.get("seasonNumber"))
            wanted = [n for n in s["seasons"] if n not in asked and n not in complete]
            if not wanted:
                why = (
                    "already on the server"
                    if set(s["seasons"]) <= complete
                    else "already requested in Requestarr"
                )
                report.skipped.append((shown, why))
                continue
            req = MediaRequest(
                user_id=user.id,
                kind=KIND_TV,
                title=title,
                year=_year(s["released"]),
                tmdb_id=_int(s["tmdb_id"]),
                tvdb_id=tvdb_id,
                imdb_id=(str(s["imdb_id"])[:16] if s["imdb_id"] else None),
                poster=_poster(s["poster"]),
                seasons=",".join(str(n) for n in wanted),
                units=len(wanted),
                created_at=_when(s["requested_at"]) or utcnow(),
                ombi_ref=ref,
            )
            _set_status(req, _yes(s["approved"]), in_sonarr, report)
            db.add(req)
            report.shows += 1
    finally:
        if sonarr is not None:
            sonarr.close()


def _set_status(req: MediaRequest, approved: bool, in_arr: dict | None, report: Report) -> None:
    if approved and in_arr and in_arr.get("id"):
        req.status = STATUS_APPROVED
        req.arr_id = in_arr["id"]
        req.decided_at = req.sent_at = utcnow()
        report.approved += 1
        return
    req.status = STATUS_PENDING
    if approved:
        report.waiting_again += 1


def copy(db: Session, api: OmbiApi, *, dry_run: bool = False, progress: Progress | None = None) -> Report:
    p = progress or Progress()
    report = Report(dry_run=dry_run)
    with p.phase("ombi", "Reading Ombi's users"):
        users = read_users(api)
    with p.phase("ombi", "Reading Ombi's movie requests"):
        movies = read_movies(api)
    with p.phase("ombi", "Reading Ombi's TV requests"):
        shows = read_shows(api)
        report.not_copied = read_left_out(api)
    try:
        mapped = _copy_users(db, users, report)
        _copy_movies(db, movies, mapped, report, p)
        _copy_shows(db, shows, mapped, report, p)
        with p.phase("save", "Finishing" if dry_run else "Saving"):
            if dry_run:
                db.rollback()
            else:
                db.commit()
    except BaseException:
        db.rollback()
        raise
    return report


def run(db: Session, *, dry_run: bool) -> Report:
    """Copy from the Ombi saved in Settings now, one run at a time."""
    if not RUNNING.acquire(blocking=False):
        raise OmbiError("A copy from Ombi is already running. Wait for it to finish.")
    try:
        api = connect(db)
        try:
            return copy(db, api, dry_run=dry_run)
        finally:
            api.close()
    finally:
        RUNNING.release()


@dataclass
class Job:
    """One trial run or copy in the background."""

    id: int
    dry_run: bool
    by: int
    progress: Progress = field(default_factory=Progress)
    state: str = "running"  # running, done, failed
    result: dict | None = None
    error: str | None = None
    started_at: datetime = field(default_factory=utcnow)
    began: float = field(default_factory=time.monotonic)
    ended: float | None = None

    @property
    def seconds(self) -> float:
        return (self.ended or time.monotonic()) - self.began

    def out(self) -> dict:
        p = self.progress
        return {
            "id": self.id,
            "dry_run": self.dry_run,
            "state": self.state,
            "step": p.step,
            "done": p.done,
            "total": p.total,
            "started_at": self.started_at.isoformat(),
            "seconds": round(self.seconds, 1),
            "result": self.result,
            "error": self.error,
        }


_jobs_lock = threading.Lock()
_job: Job | None = None
_last_id = 0


def current() -> Job | None:
    """The run going now, or the last one since Requestarr started."""
    return _job


def start(db: Session, *, dry_run: bool, by: int) -> Job:
    """Start a trial run or the copy in the background, one at a time."""
    global _job, _last_id
    api = connect(db)
    if not RUNNING.acquire(blocking=False):
        api.close()
        raise OmbiError("A copy from Ombi is already running. Wait for it to finish.")
    with _jobs_lock:
        _last_id += 1
        job = _job = Job(_last_id, dry_run, by)
    log.info("Ombi %s started by profile %s", _what(job), by)
    if SYNC:
        _work(job, api)
    else:
        threading.Thread(target=_work, args=(job, api), name="ombi-import", daemon=True).start()
    return job


def _what(job: Job) -> str:
    return "trial run" if job.dry_run else "copy"


def _work(job: Job, api: OmbiApi) -> None:
    db = SessionLocal()
    try:
        report = copy(db, api, dry_run=job.dry_run, progress=job.progress)
        job.result = report.out()
        job.ended = time.monotonic()
        job.state = "done"
        took = job.progress.phases
        log.info(
            "Ombi %s finished in %.1f s: %s new profiles, %s movies, %s shows, %s left out "
            "(Ombi %.1f s, Radarr %.1f s, TVDB numbers %.1f s, Sonarr %.1f s)",
            _what(job),
            job.seconds,
            len(report.new_users),
            report.movies,
            report.shows,
            len(report.skipped),
            took.get("ombi", 0.0),
            took.get("radarr", 0.0),
            took.get("tmdb", 0.0),
            took.get("sonarr", 0.0),
        )
    except OmbiError as e:
        job.error = str(e)
        job.ended = time.monotonic()
        job.state = "failed"
        log.warning("Ombi %s stopped after %.1f s: %s", _what(job), job.seconds, e)
    except Exception:
        job.error = "Something went wrong during the copy. The Logs page has the details."
        job.ended = time.monotonic()
        job.state = "failed"
        log.exception("Ombi %s failed after %.1f s", _what(job), job.seconds)
    finally:
        db.close()
        api.close()
        RUNNING.release()
