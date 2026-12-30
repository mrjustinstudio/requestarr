"""Manga: a whole series from AniList, through Bindarr.

- One series is one request, and counts as one manga against the limit,
  the way a TV season does. The request's id is AniList's own number
  (provider "anilist").
- Search asks Bindarr's /manga/lookup (AniList, no key needed). Adult
  titles are left out for everyone, as TMDB's are for movies and shows:
  only a result Bindarr marks ``adult: false`` is shown or can be asked
  for. A Bindarr too old to say shows none, and says so.
- Asking re-reads the series by its id from Bindarr (/search/lookup), never
  the copy a browser sent. Approving adds it to Bindarr wanting every
  volume (new ones too), then looks for them.
- A series that's in Bindarr already is the admin's choice there: it shows
  as on the server or requested, and isn't asked for again.
"""

from __future__ import annotations

import json
import logging
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    KIND_MANGA,
    OPEN_STATUSES,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DOWNLOADING,
    MediaRequest,
)
from . import config, progress, search_cache
from .arr import ArrError, ArrNotFound
from .catalog import AlreadyAsked, CatalogProblem
from .words import say, say_n, tr, tr_n

log = logging.getLogger(__name__)

PROVIDER = "anilist"
ID = re.compile(r"^\d{1,10}$")
MAX_SEARCH = 30
# What a search card keeps of AniList's words.
ABOUT_MAX = 600
# What's sent on to Bindarr's POST /manga/series, from its own lookup.
SENT = ("title", "authors", "cover_url", "description", "volumes", "chapters", "status", "alt_titles")


class TooOld(CatalogProblem):
    """Bindarr's answer doesn't say which titles are for adults."""

    def __init__(self):
        super().__init__(tr("Update Bindarr to ask for manga."), 502)


def _gone(e: ArrError) -> bool:
    """Bindarr's answer says AniList doesn't have that number (any more)."""
    if isinstance(e, ArrNotFound):
        return True
    return e.status == 404 and "not found at provider" in (e.detail or "")  # Bindarr's own words


def _say(e: ArrError) -> CatalogProblem:
    """Bindarr's answer, in words for the person looking."""
    if _gone(e):
        return CatalogProblem(tr("AniList doesn't know that one."), 404)
    if e.status == 404:
        return TooOld()  # a Bindarr from before manga
    if e.status == 502:
        return CatalogProblem(tr("AniList didn't answer. Try again in a while."), 502)
    return CatalogProblem(str(e), 502)


def _ask(db: Session, fn):
    with config.client_for(db, "bindarr") as bindarr:
        try:
            return fn(bindarr)
        except ArrError as e:
            raise _say(e) from e


def _text(value, most: int) -> str:
    """A text field from Bindarr's answer, trimmed; anything else is none."""
    return value.strip()[:most] if isinstance(value, str) else ""


def _count(value) -> int:
    """A count from Bindarr's answer; anything that isn't one is 0."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _year(date: str | None) -> int | None:
    if isinstance(date, str) and re.match(r"\d{4}", date):
        return int(date[:4])
    return None


def _shown(item: dict) -> bool:
    """Only what Bindarr says isn't for adults (False, not null)."""
    return item.get("adult") is False


def details(req: MediaRequest) -> dict:
    try:
        data = json.loads(req.details or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _library_state(lib: dict | None) -> str | None:
    """A series in Bindarr: on the server once nothing it wants is
    missing, else requested (being looked for, or the admin's choice)."""
    if not isinstance(lib, dict):
        return None
    have, wanted = _count(lib.get("have")), _count(lib.get("wanted"))
    return "available" if have and not wanted else "requested"


class Asked:
    """Open manga requests, by AniList id."""

    def __init__(self, db: Session):
        stmt = select(MediaRequest).where(
            MediaRequest.kind == KIND_MANGA, MediaRequest.status.in_(OPEN_STATUSES)
        )
        self.by_id: dict[str, list[MediaRequest]] = {}
        for req in db.scalars(stmt):
            self.by_id.setdefault(req.foreign_id or "", []).append(req)

    def of(self, anilist_id: str) -> list[MediaRequest]:
        return list(self.by_id.get(anilist_id, []))


def _row(item: dict, asked: Asked) -> dict:
    """A series in Search."""
    aid = str(item.get("foreign_id"))
    lib = item.get("library") if isinstance(item.get("library"), dict) else None
    reqs = asked.of(aid)
    state = _library_state(lib)
    if state is None:
        if any(q.status == STATUS_DOWNLOADING for q in reqs):
            state = "downloading"
        elif reqs:
            state = "requested"
        else:
            state = "none"
    authors = [a for a in item.get("authors") or [] if isinstance(a, str)][:3]
    return {
        "kind": KIND_MANGA,
        "provider": PROVIDER,
        "foreign_id": aid,
        "title": _text(item.get("title"), 512),
        "year": _year(item.get("published_date")),
        "poster": item.get("cover_url") if isinstance(item.get("cover_url"), str) else None,
        "author": authors[0] if authors else None,
        "authors": authors,
        "overview": _text(item.get("description"), ABOUT_MAX) or None,
        "volumes": item.get("volumes") if isinstance(item.get("volumes"), int) else None,
        "status_word": item.get("status") if isinstance(item.get("status"), str) else None,
        "have": _count((lib or {}).get("have")),
        "in_bindarr": lib is not None,
        "requested": bool(reqs),
        "state": state,
    }


def search(db: Session, term: str) -> list[dict]:
    """Series matching a search, adult titles left out. TooOld when
    Bindarr's answer doesn't say which those are."""
    found = _ask(
        db,
        lambda b: search_cache.fetch(
            "manga", (search_cache.words(term), b.url), lambda: b.manga_lookup(term)
        ),
    )
    if found and not any("adult" in r for r in found):
        raise TooOld()
    asked = Asked(db)
    return [_row(r, asked) for r in found if _shown(r)][:MAX_SEARCH]


def _in_bindarr(bindarr, anilist_id: str) -> dict | None:
    """The series as Bindarr has it, or None."""
    for s in bindarr.manga_series():
        if str(s.get("anilist_id")) == anilist_id:
            return s
    return None


def _looked_up(bindarr, anilist_id: str) -> dict:
    """The series by its id, from Bindarr (never the browser's copy). A
    title for adults, or one Bindarr doesn't say about, isn't there."""
    cand = bindarr.lookup(PROVIDER, anilist_id).get("candidate")
    if not isinstance(cand, dict):
        raise CatalogProblem(tr("AniList doesn't know that one."), 404)
    if "adult" not in cand:
        raise TooOld()
    if not _shown(cand) or str(cand.get("foreign_id")) != anilist_id:
        raise CatalogProblem(tr("AniList doesn't know that one."), 404)
    return cand


def request_fields(db: Session, anilist_id: str | None) -> dict:
    """What a new request for a series saves. Re-read by id first, so a
    series marked adult since can't be asked for or joined. Someone else's
    open request for it is joined instead (AlreadyAsked); a series in
    Bindarr already can't be asked for again."""
    anilist_id = str(anilist_id or "")
    if not ID.match(anilist_id):
        raise CatalogProblem(tr("That isn't an AniList number."), 422)
    cand, there = _ask(db, lambda b: (_looked_up(b, anilist_id), _in_bindarr(b, anilist_id)))
    open_reqs = Asked(db).of(anilist_id)
    if open_reqs:
        raise AlreadyAsked(
            tr("{title} has already been requested.", title=open_reqs[0].title),
            open_reqs[0],
            open_reqs,
            yours=tr("{title} is already requested. It's on your My requests.", title=open_reqs[0].title),
        )
    title = _text(cand.get("title"), 512) or "Manga"
    if there is not None:
        if _library_state(there) == "available":
            raise CatalogProblem(tr("{title} is on the server.", title=title))
        raise CatalogProblem(tr("{title} is already in Bindarr: new volumes come on their own.", title=title))
    authors = [a for a in cand.get("authors") or [] if isinstance(a, str)]
    kept = {k: cand.get(k) for k in SENT if cand.get(k) is not None}
    kept["description"] = _text(kept.get("description"), 4000) or None
    return {
        "kind": KIND_MANGA,
        "title": title,
        "year": _year(cand.get("published_date")),
        "poster": cand.get("cover_url") if isinstance(cand.get("cover_url"), str) else None,
        "author": (authors[0] if authors else None),
        "provider": PROVIDER,
        "foreign_id": anilist_id,
        "details": json.dumps({"candidate": kept}),
    }


def send(cfg: dict, req: MediaRequest) -> dict:
    """Have Bindarr add the series, wanting every volume (and new ones),
    then look for them. Re-read by id first, every time: a series AniList
    has since marked adult, or no longer has, isn't sent. When that can't
    be read (Bindarr or AniList not answering), nothing is sent and the
    request fails; approving it again tries again."""
    info = details(req)
    gone = say("AniList doesn't know that one any more, so it isn't sent.")
    with config.client("bindarr", cfg["url"], cfg["api_key"]) as bindarr:
        try:
            cand = _looked_up(bindarr, req.foreign_id or "")
        except TooOld as e:
            raise ArrError(say("Update Bindarr to ask for manga.")) from e
        except CatalogProblem as e:  # marked adult since, or not that series
            raise ArrError(gone) from e
        except ArrError as e:
            if _gone(e):
                raise ArrError(gone) from e
            if e.status == 404:
                raise ArrError(say("Update Bindarr to ask for manga."), e.status) from e
            if e.status == 502:
                raise ArrError(say("AniList didn't answer. Try again in a while."), e.status) from e
            raise
        cand = {k: cand.get(k) for k in SENT if cand.get(k) is not None}
        try:
            series = bindarr.manga_add(PROVIDER, req.foreign_id or "", cand)
        except ArrError as e:
            if e.status == 404 and e.detail == "Not Found":
                raise ArrError(say("Update Bindarr to ask for manga."), e.status) from e
            raise
        try:
            bindarr.manga_search(series["id"])
        except ArrError as e:
            # It's added and wanted: Bindarr's own timer looks for it later.
            log.info("Searching for manga series %s: %s", series["id"], e)
    info["series_id"] = series["id"]
    info["volumes"] = series.get("volumes")
    req.details = json.dumps(info)
    return {"id": series["id"]}


def progress_state(bindarr, req: MediaRequest) -> str:
    """Tracking: ready when Bindarr has every volume it wants."""
    sid = req.arr_id or details(req).get("series_id")
    series = bindarr.manga_one(int(sid)) if sid else {}
    if not isinstance(series, dict):
        series = {}
    have, wanted = _count(series.get("have")), _count(series.get("wanted"))
    if have and not wanted:
        return STATUS_AVAILABLE
    total = have + wanted
    if have:
        count = say_n(total, "{have} of {n} volume", "{have} of {n} volumes", have=have)
        progress.note(req.id, "partial", note=count)
        return STATUS_DOWNLOADING
    progress.note(req.id, "searching")
    return STATUS_APPROVED


def note(req: MediaRequest) -> str | None:
    """A line under a manga request: "Manga · 12 volumes"."""
    if req.kind != KIND_MANGA:
        return None
    info = details(req)
    n = info.get("volumes") or (info.get("candidate") or {}).get("volumes")
    return tr_n(n, "Manga · {n} volume", "Manga · {n} volumes") if isinstance(n, int) and n else tr("Manga")
