"""Book pages, author pages, and asking for many books at once (all of an
author's, or a series).

- Everything shown comes from Bindarr. An author's book list is kept for a
  day (Hardcover allows a few thousand lookups a day); what the library
  has and what's been asked for is checked fresh on every view.
- Books are grouped by series when Bindarr's source knows it (Hardcover);
  a series needs two or more of the author's books to be a group.
- A whole series comes with its main books in reading order, and its short
  stories, companions and box sets apart from them (Bindarr's
  series_lookup decides which is which, and keeps them for a day).
- Asking for many books makes one request per book, so alerts and
  tracking work per book. They share a ``batch`` so admins can approve
  them together. Each book and format counts against the limit, as one
  request would.
"""

from __future__ import annotations

import json
import threading
import time

from sqlalchemy.orm import Session

from ..models import KIND_BOOK, MediaRequest
from . import catalog, config, looking
from .arr import BOOK_FORMATS, ArrError, ArrNotFound, book_result
from .catalog import CatalogProblem
from .words import Words, say_n, tr

AUTHOR_TTL = 24 * 3600
# An empty answer may be a bad moment at the source: ask again sooner.
EMPTY_TTL = 600
AUTHOR_MAX = 200
MAX_BULK = 100
MATCH_CHUNK = 100

_lock = threading.Lock()
# casefolded name -> (good until, Bindarr's answer without library marks)
_authors: dict[str, tuple[float, dict]] = {}


def clear_cache() -> None:
    with _lock:
        _authors.clear()


def _key(name: str) -> str:
    return " ".join(name.casefold().split())


def _match_item(item: dict) -> dict:
    authors = item.get("authors") or []
    return {
        "provider": item.get("provider"),
        "foreign_id": str(item.get("foreign_id")),
        "isbn13": item.get("isbn13") or None,
        "title": (item.get("title") or "")[:512] or None,
        "author": (authors[0] if authors else None) and authors[0][:255],
    }


def _library(bindarr, items: list[dict]) -> list[dict | None]:
    """The library's copy of each book (or None), in order."""
    out: list[dict | None] = []
    for i in range(0, len(items), MATCH_CHUNK):
        out.extend(bindarr.match([_match_item(it) for it in items[i : i + MATCH_CHUNK]]))
    return out


# --- one book ------------------------------------------------------------------


def book_page(db: Session, provider: str, foreign_id: str) -> dict:
    """A book's page: what search shows, plus the whole description, series
    and other details. The library is asked fresh."""
    with config.client_for(db, "bindarr") as bindarr:
        try:
            found = bindarr.lookup(provider, foreign_id)
        except ArrError as e:
            if e.status == 404 or isinstance(e, ArrNotFound) or "couldn't find" in e.detail:
                raise CatalogProblem(tr("Bindarr couldn't find that book."), 404) from e
            raise CatalogProblem(str(e), 502) from e
    # A search or author page remembers more than a lookup returns.
    candidate = dict(found["candidate"])
    candidate.update({k: v for k, v in (catalog.recall_book(provider, foreign_id) or {}).items() if v})
    candidate["provider"], candidate["foreign_id"] = provider, foreign_id
    catalog.remember_book(candidate)
    info = catalog.book_states(db, book_result(candidate | {"library": found.get("library")}))
    description = candidate.get("description")
    info["overview"] = description[:4000] if isinstance(description, str) else ""
    info["publisher"] = candidate.get("publisher") or None
    pages = candidate.get("page_count")
    info["pages"] = pages if isinstance(pages, int) and pages > 0 else None
    info["published"] = candidate.get("published_date") or None
    info["searches"] = looking.read(found.get("library"))
    return info


# --- an author --------------------------------------------------------------------


def _author_answer(db: Session, name: str) -> dict:
    key = _key(name)
    now = time.monotonic()
    with _lock:
        hit = _authors.get(key)
    if hit and hit[0] > now:
        return hit[1]
    with config.client_for(db, "bindarr") as bindarr:
        data = bindarr.author(name)
    for item in data["results"]:
        item.pop("library", None)
    with _lock:
        if len(_authors) >= AUTHOR_MAX:
            for k in sorted(_authors, key=lambda k: _authors[k][0])[: AUTHOR_MAX // 4]:
                del _authors[k]
        _authors[key] = (now + (AUTHOR_TTL if data["results"] else EMPTY_TTL), data)
    return data


def _by_position(book: dict):
    pos = book.get("series_position")
    return (pos is None, pos if pos is not None else 0, book["title"].casefold())


def author_page(db: Session, name: str) -> dict:
    """An author's books, grouped by series, each marked available,
    requested, downloading or none per format. Groups and the other books
    keep the source's order (most read first, for Hardcover); books in a
    series go by their number in it."""
    name = " ".join(name.split())
    data = _author_answer(db, name)
    items = data["results"]
    for item in items:
        catalog.remember_book(item)
    if items:
        with config.client_for(db, "bindarr") as bindarr:
            libs = _library(bindarr, items)
    else:
        libs = []
    books = []
    for item, lib in zip(items, libs, strict=False):
        book = catalog.book_states(db, book_result(item | {"library": lib}))
        book.pop("overview", None)
        books.append(book)
    groups: dict[str, list[dict]] = {}
    for book in books:
        if book["series"]:
            groups.setdefault(book["series"], []).append(book)
    series = [
        {"name": series_name, "books": sorted(group, key=_by_position)}
        for series_name, group in groups.items()
        if len(group) >= 2
    ]
    grouped = {id(b) for s in series for b in s["books"]}
    info = data["author"] or {}
    bio = info.get("bio")
    return {
        "name": info.get("name") or name,
        "photo": info.get("image") or None,
        "bio": bio[:3000] if isinstance(bio, str) else None,
        "born_year": info.get("born_year") if isinstance(info.get("born_year"), int) else None,
        "death_year": info.get("death_year") if isinstance(info.get("death_year"), int) else None,
        "source": data["provider"],
        "series_known": data["provider"] == "hardcover",
        "series": series,
        "books": [b for b in books if id(b) not in grouped],
        "total": len(books),
    }


# --- a series ------------------------------------------------------------------------


def _with_states(db: Session, bindarr, found: list[dict]) -> list[dict]:
    """Series as pages show them: each book marked like on Search, with its
    place in this series (``place``), what it is (``part``: main, story,
    companion or box), and whether it's out yet (``out``)."""
    entries = [e for s in found for e in s["books"] + s["extras"]]
    for e in entries:
        catalog.remember_book(e["book"])
    libs = _library(bindarr, [e["book"] for e in entries]) if entries else []
    marks = iter(libs)

    def show(e: dict) -> dict:
        book = catalog.book_states(db, book_result(e["book"] | {"library": next(marks, None)}))
        book.pop("overview", None)
        place, holds = e.get("position"), e.get("holds")
        book["place"] = place if isinstance(place, (int, float)) else None
        book["part"] = (
            e.get("kind") if e.get("kind") in ("main", "story", "companion", "box") else "companion"
        )
        book["holds"] = holds if isinstance(holds, str) else None
        book["out"] = e.get("out") is not False
        return book

    return [
        {
            "id": s["id"],
            "name": s["name"],
            "author": s["author"],
            "books": [show(e) for e in s["books"]],
            "extras": [show(e) for e in s["extras"]],
        }
        for s in found
    ]


def find_series(db: Session, term: str) -> list[dict]:
    """The series a book search is about, or none."""
    with config.client_for(db, "bindarr") as bindarr:
        found = bindarr.find_series(term)
        return _with_states(db, bindarr, found) if found else []


def series_page(db: Session, series_id: int) -> dict:
    with config.client_for(db, "bindarr") as bindarr:
        try:
            found = bindarr.series(series_id)
        except ArrError as e:
            if e.status == 404:
                raise CatalogProblem(tr("Bindarr's book source doesn't know that series."), 404) from e
            raise
        return _with_states(db, bindarr, [found])[0]


def series_name(db: Session, series_id: int) -> str | None:
    """What a series is called, for a batch's name; None when Bindarr can't
    say, which is no reason not to ask for the books."""
    try:
        with config.client_for(db, "bindarr") as bindarr:
            return bindarr.series(series_id)["name"][:255] or None
    except ArrError:
        return None


# --- many books at once ------------------------------------------------------------


def plan(db: Session, items: list[tuple[str, str]], formats) -> dict:
    """What asking for these books in these formats would do:
    ``new`` [(fields, units, others' open requests to join too)],
    ``join`` [others' open requests, for books that are all asked for],
    ``skipped`` [titles already on the server or yours], ``unknown`` (books
    Bindarr couldn't look up)."""
    asked = [f for f in BOOK_FORMATS if f in set(formats or [])]
    if not asked:
        raise CatalogProblem(tr("Pick ebook, audiobook or both."), 422)
    keys = list(dict.fromkeys((p, str(f)) for p, f in items))
    if not keys:
        raise CatalogProblem(tr("Which books?"), 422)
    if len(keys) > MAX_BULK:
        raise CatalogProblem(tr("Ask for {count} books or fewer at a time.", count=MAX_BULK), 422)
    candidates = []
    unknown = 0
    with config.client_for(db, "bindarr") as bindarr:
        for provider, foreign_id in keys:
            candidate = catalog.recall_book(provider, foreign_id)
            if candidate is None:
                try:
                    candidate = dict(bindarr.lookup(provider, foreign_id)["candidate"])
                except ArrError:
                    unknown += 1
                    continue
            candidate["provider"], candidate["foreign_id"] = provider, foreign_id
            catalog.remember_book(candidate)
            candidates.append(candidate)
        try:
            libs = _library(bindarr, candidates) if candidates else []
        except ArrError as e:
            raise CatalogProblem(str(e), 502) from e
    out = {"new": [], "join": [], "skipped": [], "unknown": unknown}
    for candidate, lib in zip(candidates, libs, strict=False):
        info = catalog.book_states(db, book_result(candidate | {"library": lib}))
        by_format = {f["format"]: f for f in info["formats"]}
        wanted = [f for f in asked if by_format[f]["state"] == "none"]
        others = [
            q
            for q in catalog.open_for(db, KIND_BOOK, info["provider"], info["foreign_id"])
            if any(f in q.format_list and by_format[f]["state"] != "available" for f in asked)
        ]
        if wanted:
            out["new"].append((catalog.book_fields(info, candidate, wanted), len(wanted), others))
        elif others:
            out["join"].append(others)
        else:
            out["skipped"].append(info["title"])
    return out


def _series_of(req: MediaRequest) -> str | None:
    try:
        series = json.loads(req.details or "{}").get("series")
    except (ValueError, AttributeError):
        return None
    return series if isinstance(series, str) and series else None


def batch_words(reqs: list[MediaRequest]) -> Words:
    """What a batch is, in a few words: "Mistborn (3 books)", "12 books by
    Brandon Sanderson" or "5 books", for anyone's language. Albums: "3
    albums by Mira Holt" or "3 albums"."""
    n = len(reqs)
    if reqs and all(r.kind == "music" for r in reqs):
        artists = {r.author for r in reqs}
        if len(artists) == 1 and None not in artists:
            return say_n(n, "{n} album by {artist}", "{n} albums by {artist}", artist=artists.pop())
        return say_n(n, "{n} album", "{n} albums")
    # Asked for as a series: its name, whichever series each book leads with.
    series = {r.batch_name for r in reqs}
    if None in series:
        series = {_series_of(r) for r in reqs}
    if len(series) == 1 and None not in series:
        return say_n(n, "{series} ({n} book)", "{series} ({n} books)", series=series.pop())
    authors = {r.author for r in reqs}
    if len(authors) == 1 and None not in authors:
        return say_n(n, "{n} book by {author}", "{n} books by {author}", author=authors.pop())
    return say_n(n, "{n} book", "{n} books")


def batch_label(reqs: list[MediaRequest]) -> str:
    """The English, for webhooks."""
    return str(batch_words(reqs))


def send_many(cfg: dict, reqs: list[MediaRequest]) -> dict[int, dict | ArrError]:
    """Add each book to Bindarr, then search for all of them in one go.
    Returns, per request id, what Bindarr said or the error."""
    out: dict[int, dict | ArrError] = {}
    with config.client("bindarr", cfg["url"], cfg["api_key"]) as bindarr:
        candidates = []
        for req in reqs:
            try:
                candidate = json.loads(req.details or "{}")
            except ValueError:
                candidate = {}
            candidate = candidate or {"title": req.title, "authors": [req.author] if req.author else []}
            candidate["provider"], candidate["foreign_id"] = req.provider, req.foreign_id
            candidates.append(candidate)
        try:
            libs = _library(bindarr, candidates)
        except ArrError:
            # Adding is keyed on provider and id in Bindarr, so it's safe
            # to go ahead without knowing the library.
            libs = [None] * len(reqs)
        added = []
        for req, candidate, lib in zip(reqs, candidates, libs, strict=False):
            try:
                answer = bindarr.add(candidate, req.format_list, lib, search=False)
            except ArrError as e:
                out[req.id] = e
                continue
            out[req.id] = answer
            if answer.get("id"):
                added.append(answer["id"])
        try:
            bindarr.search_now(added)
        except ArrError:
            # They're wanted: Bindarr's own sweep finds them later.
            pass
    return out
