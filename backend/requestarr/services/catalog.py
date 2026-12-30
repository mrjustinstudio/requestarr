"""Books through Bindarr and games through Arcadarr: searching, the checks
before a request is saved, and sending an approved request on.

- Titles, authors, platforms and covers come from Bindarr's and Arcadarr's
  answers, never from the browser. A book's search result is remembered
  for a few hours, because a lookup by id can return less than the search
  did (Open Library only gives the title).
- A book is requested per format (ebook, audiobook); each format counts as
  one book against a limit. A game is requested per platform.
- What the library already has, or already wants, can't be requested.
"""

from __future__ import annotations

import json
import re
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KIND_BOOK, KIND_GAME, OPEN_STATUSES, STATUS_DOWNLOADING, MediaRequest
from . import config, search_cache
from .arr import BOOK_FORMATS, GAME_ACTIVE, Arcadarr, ArrError, _year, book_result, game_result
from .words import say, tr

OPEN = OPEN_STATUSES
MAX_RESULTS = 20
FORMAT_WORD = {"ebook": "ebook", "audiobook": "audiobook"}

_lock = threading.Lock()
# (provider, foreign_id) -> (saved at, Bindarr search result)
_books: dict[tuple[str, str], tuple[float, dict]] = {}
BOOK_TTL = 6 * 3600
BOOK_MAX = 2000
# Arcadarr address -> (saved at, platforms)
_platforms: dict[str, tuple[float, list[dict]]] = {}
PLATFORM_TTL = 600


class CatalogProblem(Exception):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


def clear_caches() -> None:
    with _lock:
        _books.clear()
        _platforms.clear()


def remember_book(item: dict) -> None:
    key = (item["provider"], str(item["foreign_id"]))
    now = time.monotonic()
    with _lock:
        if len(_books) >= BOOK_MAX:
            for k in sorted(_books, key=lambda k: _books[k][0])[: BOOK_MAX // 4]:
                del _books[k]
        _books[key] = (now, {k: v for k, v in item.items() if k != "library"})


def _recall_book(provider: str, foreign_id: str) -> dict | None:
    with _lock:
        hit = _books.get((provider, foreign_id))
    if hit is None or time.monotonic() - hit[0] > BOOK_TTL:
        return None
    return dict(hit[1])


recall_book = _recall_book


def platforms(arc: Arcadarr) -> list[dict]:
    """Arcadarr's enabled platforms, asked for at most every 10 minutes."""
    with _lock:
        hit = _platforms.get(arc.url)
    if hit and time.monotonic() - hit[0] < PLATFORM_TTL:
        return hit[1]
    found = arc.platforms()
    with _lock:
        _platforms[arc.url] = (time.monotonic(), found)
    return found


# --- open requests -------------------------------------------------------------


def _open(db: Session, kind: str, provider: str, foreign_id: str, platform: str | None = None):
    stmt = select(MediaRequest).where(
        MediaRequest.kind == kind,
        MediaRequest.provider == provider,
        MediaRequest.foreign_id == foreign_id,
        MediaRequest.status.in_(OPEN),
    )
    if platform is not None:
        stmt = stmt.where(MediaRequest.platform == platform)
    return list(db.scalars(stmt))


def book_states(db: Session, r: dict) -> dict:
    open_reqs = _open(db, KIND_BOOK, r["provider"], r["foreign_id"])
    asked = {f for q in open_reqs for f in q.format_list}
    coming = {f for q in open_reqs if q.status == STATUS_DOWNLOADING for f in q.format_list}
    for f in r["formats"]:
        f["requested"] = f["format"] in asked
        if f["available"]:
            f["state"] = "available"
        elif f["format"] in coming:
            f["state"] = "downloading"
        else:
            f["state"] = "requested" if (f["requested"] or f["wanted"]) else "none"
    states = {f["state"] for f in r["formats"]}
    r["state"] = "available" if states == {"available"} else "none" if "none" in states else "requested"
    return r


def _game_state(db: Session, r: dict) -> dict:
    open_reqs = _open(db, KIND_GAME, r["provider"], r["foreign_id"], r["platform"])
    r["requested"] = bool(open_reqs)
    if r["has_file"]:
        r["state"] = "available"
    elif any(q.status == STATUS_DOWNLOADING for q in open_reqs):
        r["state"] = "downloading"
    else:
        r["state"] = "requested" if (r["requested"] or r["wanted"]) else "none"
    return r


# --- search ----------------------------------------------------------------------


def search_books(db: Session, term: str) -> list[dict]:
    with config.client_for(db, "bindarr") as bindarr:
        raw = search_cache.fetch(
            "book", (search_cache.words(term), bindarr.url), lambda: bindarr.search(term)[:MAX_RESULTS]
        )
    out = []
    for item in raw:
        remember_book(item)
        out.append(book_states(db, book_result(item)))
    return out


def search_games(db: Session, term: str, platform: str | None = None) -> list[dict]:
    with config.client_for(db, "arcadarr") as arc:
        known = platforms(arc)
        data = search_cache.fetch(
            "game", (search_cache.words(term), platform or "", arc.url), lambda: arc.search(term, platform)
        )
    names = {p["slug"]: p["name"] for p in known}
    by_id = {p["id"]: p for p in known if p.get("id") is not None}
    out: list[dict] = []
    seen: set[int] = set()
    for c in data.get("candidates") or []:
        # Only platforms Arcadarr has (and hasn't switched off) can be requested.
        if c.get("platform_slug") not in names or not c.get("provider") or not c.get("provider_id"):
            continue
        if c.get("game_id"):
            seen.add(c["game_id"])
        out.append(_game_state(db, game_result(c, names)))
    # Library games the metadata search didn't bring up, so people see what's
    # already here (or already on its way).
    for g in data.get("library") or []:
        p = by_id.get(g.get("platform_id"))
        status = g.get("status")
        owned = status == "owned"
        coming = bool(g.get("monitored")) and status in GAME_ACTIVE
        if g.get("id") in seen or p is None or not (owned or coming):
            continue
        if platform and p["slug"] != platform:
            continue
        out.append(
            {
                "kind": "game",
                "title": g.get("title") or "",
                "year": _year(g.get("release_date")),
                "provider": None,
                "foreign_id": None,
                "platform": p["slug"],
                "platform_name": p["name"],
                "overview": (g.get("description") or "")[:600],
                "poster": g.get("cover_url") or None,
                "in_library": True,
                "has_file": owned,
                "wanted": coming,
                "requested": False,
                "state": "available" if owned else "requested",
            }
        )
    return out[: MAX_RESULTS * 2]


def platform_list(db: Session) -> list[dict]:
    with config.client_for(db, "arcadarr") as arc:
        return [{"slug": p["slug"], "name": p["name"]} for p in platforms(arc)]


# --- requesting ------------------------------------------------------------------


def book_request(db: Session, provider: str | None, foreign_id: str | None, formats) -> tuple[dict, int]:
    """The new request's fields and how many books it counts as."""
    if not provider or not foreign_id:
        raise CatalogProblem(tr("Which book? (provider and foreign_id are missing)"), 422)
    asked = [f for f in BOOK_FORMATS if f in set(formats or [])]
    if not asked:
        raise CatalogProblem(tr("Pick ebook, audiobook or both."), 422)
    with config.client_for(db, "bindarr") as bindarr:
        try:
            found = bindarr.lookup(provider, foreign_id)
        except ArrError as e:
            raise CatalogProblem(str(e), 502) from e
    # The search result is richer than a lookup; the lookup proves the book
    # exists and says what the library has now.
    candidate = _recall_book(provider, foreign_id) or dict(found["candidate"])
    candidate["provider"], candidate["foreign_id"] = provider, foreign_id
    info = book_states(db, book_result(candidate | {"library": found.get("library")}))
    by_format = {f["format"]: f for f in info["formats"]}
    wanted = [f for f in asked if by_format[f]["state"] == "none"]
    if not wanted:
        if all(by_format[f]["state"] == "available" for f in asked):
            raise CatalogProblem(tr("{title} is already on the server.", title=info["title"]))
        others = [
            q
            for q in _open(db, KIND_BOOK, provider, foreign_id)
            if any(f in q.format_list and by_format[f]["state"] != "available" for f in asked)
        ]
        if others:
            raise AlreadyAsked(
                tr("{title} has already been requested.", title=info["title"]),
                others[0],
                others,
                yours=tr("{title} is already requested. It's on your My requests.", title=info["title"]),
            )
        raise CatalogProblem(tr("{title} is already on the server or requested.", title=info["title"]))
    return book_fields(info, candidate, wanted), len(wanted)


def match_book(db: Session, provider: str, foreign_id: str, formats: list[str]) -> tuple[dict, list[str]]:
    """The fields of a request for a book an admin picked for someone, and
    which of ``formats`` are on the server already (those are left out of
    the request, unless they all are)."""
    with config.client_for(db, "bindarr") as bindarr:
        try:
            found = bindarr.lookup(provider, foreign_id)
        except ArrError as e:
            raise CatalogProblem(str(e), 502) from e
    candidate = _recall_book(provider, foreign_id) or dict(found["candidate"])
    candidate["provider"], candidate["foreign_id"] = provider, foreign_id
    info = book_result(candidate | {"library": found.get("library")})
    here = [f["format"] for f in info["formats"] if f["available"] and f["format"] in formats]
    wanted = [f for f in formats if f not in here]
    return book_fields(info, candidate, wanted or formats), here


def book_fields(info: dict, candidate: dict, wanted: list[str]) -> dict:
    """A book request's fields: what Bindarr said (``info``, ``candidate``)
    and the formats to ask for."""
    details = {k: v for k, v in candidate.items() if k != "library"}
    if isinstance(details.get("description"), str):
        details["description"] = details["description"][:4000]
    return {
        "kind": KIND_BOOK,
        "title": (info["title"] or "Untitled")[:512],
        "year": info["year"],
        "provider": info["provider"][:32],
        "foreign_id": info["foreign_id"][:128],
        "author": (info["author"] or None) and info["author"][:255],
        "poster": (info["poster"] or None) and info["poster"][:512],
        "formats": ",".join(wanted),
        "details": json.dumps(details),
    }


def game_request(
    db: Session, provider: str | None, foreign_id: str | None, platform: str | None
) -> tuple[dict, int]:
    if not provider or not foreign_id or not platform:
        raise CatalogProblem(tr("Which game? (provider, foreign_id and platform are needed)"), 422)
    with config.client_for(db, "arcadarr") as arc:
        try:
            names = {p["slug"]: p["name"] for p in platforms(arc)}
            if platform not in names:
                raise CatalogProblem(tr("Arcadarr doesn't have that platform."), 422)
            found = arc.lookup(provider, foreign_id, platform)
        except ArrError as e:
            raise CatalogProblem(str(e), 502) from e
    info = _game_state(db, game_result(found | {"platform_slug": platform}, names))
    if info["state"] == "available":
        raise CatalogProblem(
            tr(
                "{title} ({system}) is already on the server.",
                title=info["title"],
                system=info["platform_name"],
            )
        )
    if info["state"] in ("requested", "downloading"):
        message = tr(
            "{title} ({system}) has already been requested.",
            title=info["title"],
            system=info["platform_name"],
        )
        others = _open(db, KIND_GAME, provider, foreign_id, platform)
        if others:
            yours = tr(
                "{title} ({system}) is already requested. It's on your My requests.",
                title=info["title"],
                system=info["platform_name"],
            )
            raise AlreadyAsked(message, others[0], others, yours=yours)
        raise CatalogProblem(message)
    fields = {
        "kind": KIND_GAME,
        "title": (info["title"] or "Untitled")[:512],
        "year": info["year"],
        "provider": provider[:32],
        "foreign_id": foreign_id[:128],
        "platform": platform[:64],
        "platform_name": (info["platform_name"] or platform)[:128],
        "poster": (info["poster"] or None) and info["poster"][:512],
    }
    return fields, 1


# --- sending -----------------------------------------------------------------------


def send_book(cfg: dict, req: MediaRequest) -> dict:
    with config.client("bindarr", cfg["url"], cfg["api_key"]) as bindarr:
        try:
            library = bindarr.lookup(req.provider, req.foreign_id).get("library")
        except ArrError:
            # Adding is keyed on provider and id in Bindarr, so it's safe
            # to go ahead when the metadata source is having a bad day.
            library = None
        try:
            candidate = json.loads(req.details or "{}")
        except ValueError:
            candidate = {}
        candidate = candidate or {"title": req.title, "authors": [req.author] if req.author else []}
        candidate["provider"], candidate["foreign_id"] = req.provider, req.foreign_id
        return bindarr.add(candidate, req.format_list, library)


# --- games from Arcadarr's list (requests made through The Vault) ---------------------

DAT = "dat"


def dat_key(title: str) -> str:
    """Comparable form of a game title, the same as Arcadarr's: "Legend of
    Zelda, The - Ocarina of Time" and "The Legend of Zelda: Ocarina of Time"
    both become "legendofzeldaocarinaoftime"."""
    t = title.lower().replace("&", " and ")
    t = re.sub(r",\s*the(?=\s*(?:[-:]|$))", "", t)
    t = re.sub(r"^the\s+", "", t)
    return re.sub(r"[^a-z0-9]+", "", t)


# No game's name is longer; a longer one (from another app or a person) is
# cut first, so the tag pattern below stays quick on any text.
BARE_NAME_MAX = 300


def _bare_key(name: str) -> str:
    """dat_key of a dat name without its tags: "Zelda no Densetsu (Japan)
    (Rev 1)" and "Zelda no Densetsu" match."""
    # Reviewed: the name is cut to BARE_NAME_MAX characters first, so this
    # pattern and dat_key's finish quickly on any text (test_odd_input.py).
    # codeql[py/polynomial-redos]
    return dat_key(re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", name[:BARE_NAME_MAX]))


class AlreadyAsked(CatalogProblem):
    """Someone already asked for it; ``request`` is that request
    (``requests``: every open one that covers what was asked). ``yours``
    is what to say when every one is already the asker's own."""

    def __init__(
        self,
        message: str,
        request: MediaRequest,
        requests: list[MediaRequest] | None = None,
        yours: str | None = None,
    ):
        super().__init__(message, 409)
        self.request = request
        self.requests = requests or [request]
        self.yours = yours


def open_for(db: Session, kind: str, provider: str, foreign_id: str, platform: str | None = None):
    """The open requests for one book or game."""
    return _open(db, kind, provider, foreign_id, platform)


def dat_game_request(db: Session, platform: str, title: str, names: list[str] | None = None) -> dict:
    """The new request's fields for a game in Arcadarr's list for a system."""
    with config.client_for(db, "arcadarr") as arc:
        try:
            systems = {p["slug"]: p["name"] for p in platforms(arc)}
            if platform not in systems:
                raise CatalogProblem(tr("Arcadarr doesn't have that platform."), 422)
            items = arc.dat_list(platform)
        except ArrError as e:
            raise CatalogProblem(str(e), 502) from e
    wanted = {_bare_key(n) for n in [title, *(names or [])] if n} - {""}
    item = next((i for i in items if _bare_key(i["title"]) in wanted), None)
    if item is None:
        item = next((i for i in items if wanted & {_bare_key(n) for n in i.get("names") or []}), None)
    system = systems[platform]
    if item is None:
        raise CatalogProblem(
            tr("{title} isn't in Arcadarr's list of {system} games.", title=title, system=system), 422
        )
    if item.get("status") == "owned":
        raise CatalogProblem(
            tr("{title} ({system}) is already on the server.", title=item["title"], system=system)
        )
    key = dat_key(item["title"])
    for req in db.scalars(
        select(MediaRequest).where(
            MediaRequest.kind == KIND_GAME, MediaRequest.platform == platform, MediaRequest.status.in_(OPEN)
        )
    ):
        if (req.provider == DAT and req.foreign_id == key) or dat_key(req.title) == key:
            raise AlreadyAsked(
                tr("{title} ({system}) has already been requested.", title=item["title"], system=system), req
            )
    if item.get("status") == "wanted":
        raise CatalogProblem(
            tr("{title} ({system}) is already wanted in Arcadarr.", title=item["title"], system=system)
        )
    return {
        "kind": KIND_GAME,
        "title": item["title"][:512],
        "year": None,
        "provider": DAT,
        "foreign_id": key[:128],
        "platform": platform[:64],
        "platform_name": system[:128],
        "poster": None,
    }


def _send_dat_game(arc: Arcadarr, req: MediaRequest) -> dict:
    added = arc.want_dat(req.platform, req.title)
    if added:
        return {"id": added[0]}
    # Already in Arcadarr's library (someone added it there meanwhile).
    for item in arc.dat_list(req.platform):
        if dat_key(item["title"]) == req.foreign_id and item.get("game_id"):
            return {"id": item["game_id"]}
    raise ArrError(say("Arcadarr didn't add {title}.", title=req.title))


def send_game(cfg: dict, req: MediaRequest) -> dict:
    with config.client("arcadarr", cfg["url"], cfg["api_key"]) as arc:
        if req.provider == DAT:
            return _send_dat_game(arc, req)
        found = arc.lookup(req.provider, req.foreign_id, req.platform)
        found["platform_slug"] = req.platform
        return arc.add(found)
