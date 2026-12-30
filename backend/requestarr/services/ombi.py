"""Copy Ombi's users and their open requests into Requestarr, through
Ombi's own API (Ombi 4).

- Whoever runs Requestarr enters Ombi's address and its API key (Ombi:
  Settings, Ombi, API key) on the Settings page. Requestarr only reads from
  Ombi; nothing in Ombi changes, and Ombi can keep running.
- Users become profiles with no password yet; an admin sets a first
  password on the Users page and each person picks their own at their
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

import contextvars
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
    ROLE_MANAGER,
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
from .words import Words, keep, now, say, say_n, text_of, tr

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
    """Why Ombi or Seerr can't be read or copied. It keeps its words, so a
    run's error reads in the language of whoever looks; str() gives them in
    this request's language (English in the log)."""

    def __init__(self, words: Words | str) -> None:
        super().__init__(words)
        self.words = words

    def __str__(self) -> str:
        return now(self.words)


@dataclass
class Report:
    dry_run: bool
    # Where it's copied from, for the report's words: "Ombi" or "Seerr".
    source: str = "Ombi"
    new_users: list[str] = field(default_factory=list)
    new_admins: list[str] = field(default_factory=list)
    turned_off: list[str] = field(default_factory=list)
    # (Ombi user, user already here, why): "same name" or "your choice".
    matched: list[tuple[str, str, str]] = field(default_factory=list)
    renamed: list[tuple[str, str, Words]] = field(default_factory=list)
    # Every Ombi user and the profile they go to, for the Settings page.
    who: list[dict] = field(default_factory=list)
    # Profiles that can sign in with a media server account copied with
    # them (Seerr keeps each person's Plex, Jellyfin or Emby account).
    linked: list[tuple[str, str]] = field(default_factory=list)
    had_limits: int = 0
    movies: int = 0
    shows: int = 0
    approved: int = 0
    waiting_again: int = 0
    # Reasons, lines and warnings are Words: the page shows them in the
    # language of whoever looks (Job.out).
    skipped: list[tuple[str, Words]] = field(default_factory=list)
    not_copied: list[Words] = field(default_factory=list)
    warnings: list[Words] = field(default_factory=list)

    def out(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "lines": self.lines(),
            "new_profiles": len(self.new_users),
            "movies": self.movies,
            "shows": self.shows,
            "users": self.who,
        }

    def lines(self) -> list[Words | str]:
        src = self.source
        out: list[Words | str] = [
            say("Trial run: nothing was saved.") if self.dry_run else say("Copied from {src}.", src=src)
        ]
        names = ", ".join(self.new_users)
        n = len(self.new_users)
        out.append(say("New users: {n} ({names})", n=n, names=names) if names else say("New users: {n}", n=n))
        if self.new_admins:
            out.append(say("  Admins: {names}", names=", ".join(self.new_admins)))
        if self.turned_off:
            out.append(say("  Turned off, as in {src}: {names}", src=src, names=", ".join(self.turned_off)))
        for old, new, why in self.renamed:
            out.append(say("  {old} became {new} ({why})", old=repr(old), new=repr(new), why=why))
        if self.matched:
            out.append(say("Going to users already here:"))
            out.extend(
                say("  {who} ({src}) → {user} ({how})", who=ombi_user, src=src, user=user, how=_how(how))
                for ombi_user, user, how in self.matched
            )
        if self.linked:
            out.append(say("Can sign in with their media server account:"))
            out.extend(f"  {user}: {service}" for user, service in self.linked)
        if self.had_limits:
            out.append(
                say(
                    "Request limits in {src}: {n}. Set limits on the Users page if you want them.",
                    src=src,
                    n=self.had_limits,
                )
            )
        out.append(
            say(
                "Requests: {movies}, {shows}",
                movies=say_n(self.movies, "{n} movie", "{n} movies"),
                shows=say_n(self.shows, "{n} show", "{n} shows"),
            )
        )
        if self.approved:
            out.append(say("  Already approved: {n}, followed from now on", n=self.approved))
        if self.waiting_again:
            out.append(
                say(
                    "  Approved in {src} but not in Radarr or Sonarr: {n}. They wait for your approval.",
                    src=src,
                    n=self.waiting_again,
                )
            )
        if self.skipped:
            out.append(say("Left out: {n}", n=len(self.skipped)))
            out.extend(say("  {title}: {why}", title=title, why=why) for title, why in self.skipped)
        out.extend(self.not_copied)
        out.extend(say("Note: {what}", what=w) for w in self.warnings)
        linked = {user for user, _ in self.linked}
        if any(name not in linked for name in self.new_users):
            out.append(
                say(
                    "Copied users have no password yet: set a first password for each on the Users page. "
                    "They choose their own at their first sign-in."
                )
            )
        return out


# How an Ombi or Seerr user was matched to someone here (Report.matched).
# The codes stay English (the Settings page and seerr.py compare them).
HOW = {code: code for code in (keep("same name"), keep("your choice"), keep("copied before"))}


def _how(how: str) -> Words | str:
    if how in HOW:
        return say(HOW[how])
    m = re.fullmatch(r"same (.+) account", how)
    return say("same {service} account", service=m.group(1)) if m else how


def result_now(result: dict | None) -> dict | None:
    """A finished run's result, with its lines in this request's language."""
    if not result or "lines" not in result:
        return result
    return {**result, "lines": [now(line) for line in result["lines"]]}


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


def get_matches(db: Session, setting: str = MATCHES_SETTING) -> dict[str, int]:
    """Who each Ombi user is, as an admin picked: {Ombi user id: profile
    id}, 0 for a new profile. Ombi users not here go by an earlier copy or
    the same user name."""
    row = db.get(Setting, setting)
    try:
        data = json.loads(row.value) if row and row.value else {}
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}


def save_matches(db: Session, matches: dict[str, int], setting: str = MATCHES_SETTING) -> None:
    row = db.get(Setting, setting)
    value = json.dumps(matches, sort_keys=True)
    if row is None:
        db.add(Setting(key=setting, value=value))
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
            raise OmbiError(say("Ombi took too long to answer. Try again in a minute.")) from e
        except httpx.HTTPError as e:
            raise OmbiError(
                say("Can't reach Ombi at {url}. Check the address and port.", url=self.url)
            ) from e
        if r.status_code == 401:
            raise OmbiError(
                say("Ombi turned down the API key. Copy it again from Ombi: Settings, Ombi, API key.")
            )
        if r.status_code >= 400:
            if optional:
                return None
            raise OmbiError(
                say("Ombi answered {status} for {path}. Is this Ombi 4?", status=r.status_code, path=path)
            )
        try:
            data = r.json()
        except ValueError as e:
            raise OmbiError(
                say("That address answered, but not like Ombi does. Check the address and port.")
            ) from e
        return _lower(data)

    def rows(self, path: str) -> list[dict]:
        data = self.get(path)
        if not isinstance(data, list):
            raise OmbiError(say("Ombi's answer for {path} wasn't a list. Is this Ombi 4?", path=path))
        return [row for row in data if isinstance(row, dict)]

    def check(self) -> int:
        """Reach Ombi with the key; say how many users it has."""
        self.get("/api/v1/Status")
        return len(self.rows("/api/v1/Identity/Users"))


def connect(db: Session) -> OmbiApi:
    s = get_settings(db)
    if not (s["url"] and s["api_key"]):
        raise OmbiError(say("Enter Ombi's address and API key first."))
    return OmbiApi(s["url"], s["api_key"], transport=config.TRANSPORT, timeout=LIST_TIMEOUT)


class Progress:
    """Where a run is, for the Settings page, and how long each part took
    (seconds per part, for the log)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.step = keep("Starting")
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
                # Asked for in 4K only: 4K requests aren't copied.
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
                    "title": parent.get("title") or c.get("title") or "",
                    "tvdb_id": parent.get("tvdbid"),
                    "tmdb_id": parent.get("externalproviderid"),
                    "imdb_id": parent.get("imdbid"),
                    "poster": parent.get("posterpath"),
                    "released": parent.get("releasedate"),
                    "seasons": sorted(seasons),
                }
            )
    return out


def read_left_out(api: OmbiApi) -> list[Words]:
    out = []
    for path, words in (
        ("/api/v1/request/music", keep("Not copied: {n} music requests (Requestarr doesn't take them).")),
        ("/api/v1/Issues", keep("Not copied: {n} issue reports (Requestarr doesn't take them).")),
    ):
        rows = api.get(path, optional=True)
        if isinstance(rows, list) and rows:
            out.append(say(words, n=len(rows)))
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


def _copy_users(
    db: Session,
    users: list[dict],
    report: Report,
    *,
    matches: dict[str, int] | None = None,
    known: dict[str, tuple[int, str]] | None = None,
) -> dict[str, User]:
    """Each user's profile: {their id there: User}. ``matches`` are the
    admin's picks (Ombi's saved ones when None); ``known`` are profiles
    found another way, like the same Plex account: {id: (profile id, how)}."""
    by_ref = {u.ombi_ref: u for u in db.scalars(select(User).where(User.ombi_ref.is_not(None)))}
    by_name = {u.username_key: u for u in db.scalars(select(User))}
    by_id = {u.id: u for u in by_name.values()}
    picked = get_matches(db) if matches is None else matches
    known = known or {}
    someone = f"{report.source.lower()} user"
    mapped: dict[str, User] = {}
    for n, o in enumerate(users, start=1):
        label = str(o["username"] or o["alias"] or f"{someone} {n}").strip()[:64]
        pick = picked.get(o["id"])
        name = _clean_name(o["username"]) or _clean_name(o["alias"] or "") or f"{someone} {n}"
        existing, how = None, ""
        if pick and pick in by_id:
            # An admin said who this is (one person can have two Ombi users).
            existing, how = by_id[pick], "your choice"
        elif o["id"] in by_ref:
            existing, how = by_ref[o["id"]], "copied before"
        elif pick != 0 and o["id"] in known and known[o["id"]][0] in by_id:
            existing, how = by_id[known[o["id"]][0]], known[o["id"]][1]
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
                (str(o["username"] or ""), name, say("user names are letters, numbers, spaces, . _ -"))
            )
        if free != name:
            report.renamed.append((name, free, say("that name is taken here")))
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
            role=ROLE_ADMIN if "admin" in roles else ROLE_MANAGER if "poweruser" in roles else ROLE_USER,
            auto_approve={"autoapprovemovie", "autoapprovetv"} <= roles,
            auto_approve_kinds=",".join(
                k for k, role in (("movie", "autoapprovemovie"), ("tv", "autoapprovetv")) if role in roles
            )
            or None,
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


def _open(db: Session, kind: str, column, ident: int, four_k: bool = False) -> list[MediaRequest]:
    stmt = select(MediaRequest).where(
        MediaRequest.kind == kind,
        column == ident,
        MediaRequest.status.in_(OPEN_STATUSES),
        MediaRequest.is_4k == four_k,
    )
    return list(db.scalars(stmt))


def _client(db: Session, service: str, report: Report, needed: bool, four_k: bool = False):
    cfg = (config.default_server(db, service, True) or {}) if four_k else config.get_config(db, service)
    if config.is_ready(cfg):
        return config.client(service, cfg["url"], cfg["api_key"])
    if needed:
        report.warnings.append(
            say(
                "{service} isn't connected, so requests {src} approved can't be followed. Connect it in Settings first.",
                service=service.title(),
                src=report.source,
            )
        )
    return None


def _clients(db: Session, service: str, rows: list[dict], report: Report) -> dict:
    """A client for the HD server, and for the 4K one when 4K requests are
    being copied and there's a 4K server: {four_k: client or None}."""
    out: dict = {}
    for four_k in (False, True):
        these = [r for r in rows if bool(r.get("is_4k")) == four_k]
        if four_k and (not these or not config.has_4k(db, service)):
            continue
        out[four_k] = _client(db, service, report, any(_yes(r["approved"]) for r in these), four_k)
    return out


NO_4K = {
    "radarr": keep("asked for in 4K, and no 4K Radarr is set up here"),
    "sonarr": keep("asked for in 4K, and no 4K Sonarr is set up here"),
}


def _copy_movies(
    db: Session, movies: list[dict], users: dict[str, User], report: Report, progress: Progress
) -> None:
    done = _copied_refs(db)
    src = report.source
    radarrs = _clients(db, "radarr", movies, report)
    try:
        libraries: dict[bool, dict] = {}
        for four_k, radarr in radarrs.items():
            maybe = any(
                f"movie:{m['id']}" not in done
                and str(m["user_id"]) in users
                and not m["only_4k"]
                and bool(m.get("is_4k")) == four_k
                for m in movies
            )
            libraries[four_k] = {}
            if radarr is not None and maybe:
                step = keep("Reading the 4K Radarr's library") if four_k else keep("Reading Radarr's library")
                with progress.phase("radarr", step):
                    try:
                        libraries[four_k] = radarr.library()
                    except ArrError as e:
                        raise OmbiError(say("{app}: {why}", app="Radarr", why=_why(e))) from e
        for m in movies:
            ref = f"movie:{m['id']}"
            title = str(m["title"] or "A movie")[:512]
            named = title if m["title"] else say("A movie")  # for the left-out lines
            user = users.get(str(m["user_id"]))
            tmdb_id = _int(m["tmdb_id"])
            four_k = bool(m.get("is_4k"))
            if ref in done:
                continue
            if user is None:
                report.skipped.append((named, say("the {src} user who asked is gone", src=src)))
                continue
            if m["only_4k"]:
                report.skipped.append((named, say("asked for in 4K only (4K requests aren't copied)")))
                continue
            if four_k and four_k not in radarrs:
                report.skipped.append((named, say(NO_4K["radarr"])))
                continue
            if tmdb_id is None:
                report.skipped.append((named, say("no TMDB id in {src}", src=src)))
                continue
            if _open(db, KIND_MOVIE, MediaRequest.tmdb_id, tmdb_id, four_k):
                report.skipped.append((named, say("already requested in Requestarr")))
                continue
            in_radarr = libraries.get(four_k, {}).get(tmdb_id)
            if in_radarr and in_radarr.get("hasFile"):
                report.skipped.append((named, say("already on the server")))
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
                is_4k=four_k,
            )
            _set_status(req, _yes(m["approved"]), in_radarr, report)
            db.add(req)
            report.movies += 1
    finally:
        for radarr in radarrs.values():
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
            if not isinstance(e, tmdb.TmdbSlowDown) or attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


class _NoStop(Words):
    """Words without the full stop at the end, for a list inside a sentence:
    "no TVDB number (TMDB answered 404; Ombi has no IMDb number)"."""

    __slots__ = ("inner",)

    def __init__(self, inner: Words) -> None:
        super().__init__("{inner}", {"inner": inner})
        self.inner = inner

    def text(self, language: str | None = None) -> str:
        return text_of(self.inner, language).rstrip(".")


def _why(e: Exception) -> Words | str:
    """An error's words without the full stop, in the reader's language when
    it kept them (TMDB's do)."""
    words = getattr(e, "words", None)
    return _NoStop(words) if isinstance(words, Words) else str(e).rstrip(".")


def _sonarr_has(many: bool, title: str, year) -> Words:
    if many:
        if year:
            return say("Sonarr has more than one show called {title} from {year}", title=title, year=year)
        return say("Sonarr has more than one show called {title}", title=title)
    if year:
        return say("Sonarr has no show called {title} from {year}", title=title, year=year)
    return say("Sonarr has no show called {title}", title=title)


def _joined(parts: list) -> Words | str:
    """What was tried, one after another: "a; b; c"."""
    if not parts:
        return ""
    out = parts[0]
    for part in parts[1:]:
        out = say("{a}; {b}", a=out, b=part)
    return out


def _tvdb_finder(client, sonarr, src: str = "Ombi") -> Callable:
    """fn(show key) -> (TVDB id or None, what was tried). Ombi's TMDB
    number first, then its IMDb id through TMDB, then Sonarr by title and
    year (only one exact match counts)."""

    def find(show: tuple) -> tuple[int | None, Words | str]:
        tmdb_id, imdb_id, title, year = show
        tried: list[Words | str] = []
        if not tmdb_id:
            tried.append(say("{src} has no TMDB number", src=src))
        elif client is not None:
            try:
                n = _slowly(lambda: client.tvdb_id(tmdb_id))
            except tmdb.TmdbError as e:
                tried.append(_why(e))  # "TMDB answered 404"
            else:
                if n:
                    return n, ""
                tried.append(say("TMDB has no TVDB number for TMDB id {id}", id=tmdb_id))
        if not imdb_id:
            tried.append(say("{src} has no IMDb number", src=src))
        elif client is not None:
            try:
                others = [t for t in _slowly(lambda: client.tv_by_imdb(imdb_id)) if t != tmdb_id]
                for other in others[:2]:
                    n = _slowly(lambda other=other: client.tvdb_id(other))
                    if n:
                        return n, ""
                if others:
                    tried.append(say("TMDB has no TVDB number for IMDb {id} either", id=imdb_id))
                elif not tmdb_id:
                    tried.append(say("TMDB has no show for IMDb {id}", id=imdb_id))
            except tmdb.TmdbError as e:
                tried.append(say("IMDb {id} on TMDB: {why}", id=imdb_id, why=_why(e)))
        if sonarr is not None and title:
            try:
                hits = sonarr.lookup(title)
            except ArrError as e:
                tried.append(say("Sonarr search: {why}", why=_why(e)))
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
                tried.append(_sonarr_has(bool(same), repr(title), year))
        return None, _joined(tried)

    return find


def _tvdb_numbers(key: str | None, sonarr, shows: set, progress: Progress, src: str = "Ombi") -> dict:
    """TVDB numbers for shows Ombi has none for (newer Ombi keeps TV by
    TMDB): {show key: (tvdb id or None, what was tried)}."""
    if not shows:
        return {}
    client = tmdb.Tmdb(key, transport=config.TRANSPORT) if key else None
    try:
        return _lookup_all(
            _tvdb_finder(client, sonarr, src), shows, progress, "tmdb", keep("Finding TV shows' TVDB numbers")
        )
    finally:
        if client is not None:
            client.close()


def _copy_shows(
    db: Session, shows: list[dict], users: dict[str, User], report: Report, progress: Progress
) -> None:
    done = _copied_refs(db)
    src = report.source
    sonarrs = _clients(db, "sonarr", shows, report)
    key = tmdb.get_key(db)
    try:
        maybe = [
            s for s in shows if f"tv:{s['id']}" not in done and str(s["user_id"]) in users and s["seasons"]
        ]
        finder = sonarrs.get(False) or sonarrs.get(True)
        found = _tvdb_numbers(
            key, finder, {_show_key(s) for s in maybe if not _int(s["tvdb_id"])}, progress, src
        )

        def tvdb_for(s: dict) -> int | None:
            return _int(s["tvdb_id"]) or found.get(_show_key(s), (None, ""))[0]

        libraries: dict[bool, dict] = {}
        for four_k, sonarr in sonarrs.items():
            libraries[four_k] = {}
            if sonarr is not None and any(bool(s.get("is_4k")) == four_k for s in maybe):
                # One read of the whole library: Sonarr is slow to answer
                # about one show at a time.
                step = (
                    keep("Reading the 4K Sonarr's library (this can take a minute)")
                    if four_k
                    else keep("Reading Sonarr's library (this can take a minute)")
                )
                with progress.phase("sonarr", step):
                    try:
                        libraries[four_k] = sonarr.library()
                    except ArrError as e:
                        raise OmbiError(say("{app}: {why}", app="Sonarr", why=_why(e))) from e
        for s in shows:
            ref = f"tv:{s['id']}"
            title = str(s["title"] or "A show")[:512]
            named = title if s["title"] else say("A show")
            # Left-out lines carry the TMDB number, to look the show up.
            shown = say("{a} ({b})", a=named, b=f"TMDB {_int(s['tmdb_id'])}") if _int(s["tmdb_id"]) else named
            user = users.get(str(s["user_id"]))
            four_k = bool(s.get("is_4k"))
            if ref in done:
                continue
            if user is None:
                report.skipped.append((shown, say("the {src} user who asked is gone", src=src)))
                continue
            if four_k and four_k not in sonarrs:
                report.skipped.append((shown, say(NO_4K["sonarr"])))
                continue
            if not s["seasons"]:
                report.skipped.append((shown, say("no seasons listed in {src}", src=src)))
                continue
            tvdb_id = tvdb_for(s)
            if tvdb_id is None:
                tried = found.get(_show_key(s), (None, ""))[1]
                if not key:
                    why = say("needs the TMDB key: add it in Settings and run again")
                elif tried:
                    why = say("no TVDB number ({tried})", tried=tried)
                else:
                    why = say("no TVDB number in {src}", src=src)
                report.skipped.append((shown, why))
                continue
            asked = {
                n for q in _open(db, KIND_TV, MediaRequest.tvdb_id, tvdb_id, four_k) for n in q.season_list
            }
            in_sonarr = libraries.get(four_k, {}).get(tvdb_id)
            complete = set()
            for season in (in_sonarr or {}).get("seasons") or []:
                st = season.get("statistics") or {}
                if st.get("episodeFileCount", 0) > 0 and st.get("percentOfEpisodes", 0) >= 100:
                    complete.add(season.get("seasonNumber"))
            wanted = [n for n in s["seasons"] if n not in asked and n not in complete]
            if not wanted:
                why = (
                    say("already on the server")
                    if set(s["seasons"]) <= complete
                    else say("already requested in Requestarr")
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
                is_4k=four_k,
            )
            _set_status(req, _yes(s["approved"]), in_sonarr, report)
            db.add(req)
            report.shows += 1
    finally:
        for sonarr in sonarrs.values():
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
    with p.phase("ombi", keep("Reading Ombi's users")):
        users = read_users(api)
    with p.phase("ombi", keep("Reading Ombi's movie requests")):
        movies = read_movies(api)
    with p.phase("ombi", keep("Reading Ombi's TV requests")):
        shows = read_shows(api)
        report.not_copied = read_left_out(api)
    try:
        mapped = _copy_users(db, users, report)
        _copy_movies(db, movies, mapped, report, p)
        _copy_shows(db, shows, mapped, report, p)
        with p.phase("save", keep("Finishing") if dry_run else keep("Saving")):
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
        raise OmbiError(say("A copy from Ombi is already running. Wait for it to finish."))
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
            "step": tr(p.step),
            "done": p.done,
            "total": p.total,
            "started_at": self.started_at.isoformat(),
            "seconds": round(self.seconds, 1),
            "result": result_now(self.result),
            "error": now(self.error) if self.error is not None else None,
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
        raise OmbiError(say("A copy from Ombi is already running. Wait for it to finish."))
    with _jobs_lock:
        _last_id += 1
        job = _job = Job(_last_id, dry_run, by)
    log.info("Ombi %s started by user %s", _what(job), by)
    run_alone(_work, job, api, name="ombi-import", sync=SYNC)
    return job


def run_alone(work: Callable, job: Job, api, *, name: str, sync: bool) -> None:
    """The copy, in English whoever started it: its log lines stay English,
    and its report and error are Words, put into each reader's language when
    they look (Job.out). In the background unless sync (the tests)."""
    if sync:
        contextvars.Context().run(work, job, api)
    else:
        threading.Thread(
            target=contextvars.Context().run, args=(work, job, api), name=name, daemon=True
        ).start()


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
            "Ombi %s finished in %.1f s: %s new users, %s movies, %s shows, %s left out "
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
        job.error = e.words
        job.ended = time.monotonic()
        job.state = "failed"
        log.warning("Ombi %s stopped after %.1f s: %s", _what(job), job.seconds, e)
    except Exception:
        job.error = say("Something went wrong during the copy. The Logs page has the details.")
        job.ended = time.monotonic()
        job.state = "failed"
        log.exception("Ombi %s failed after %.1f s", _what(job), job.seconds)
    finally:
        db.close()
        api.close()
        RUNNING.release()
