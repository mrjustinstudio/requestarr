"""Searching, requesting, approving and sending: movies to Radarr, TV to
Sonarr, books to Bindarr and games to Arcadarr. The API routes are thin;
the rules live here (books and games in catalog.py).

- Titles, years and posters come from Radarr/Sonarr/Bindarr/Arcadarr,
  never from the browser.
- Something already on the server can't be requested again. For TV that's
  per season: complete seasons are left out.
- One open request per movie, and per season of a show.
- Limits are checked before a request is saved.
- Admins' and auto-approved profiles' requests are approved and sent at once.
"""

from __future__ import annotations

import logging
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import limits
from ..models import (
    KIND_BOOK,
    KIND_COMIC,
    KIND_GAME,
    KIND_MOVIE,
    KIND_TV,
    OPEN_STATUSES,
    STATUS_APPROVED,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REMOVED,
    MediaRequest,
    User,
    utcnow,
)
from . import books, catalog, comics, config, events, followers, looking
from .arr import ArrError, movie_result, series_result

log = logging.getLogger(__name__)

SERVICE = {
    KIND_MOVIE: "radarr",
    KIND_TV: "sonarr",
    KIND_BOOK: "bindarr",
    KIND_GAME: "arcadarr",
    KIND_COMIC: "bindarr",
}
WHAT = {
    KIND_MOVIE: "Movies",
    KIND_TV: "TV shows",
    KIND_BOOK: "Books",
    KIND_GAME: "Games",
    KIND_COMIC: "Comics",
}
OPEN = OPEN_STATUSES
MAX_RESULTS = 20
LIBRARY_DETAIL = 10  # shows in Sonarr get their season counts looked up


class RequestProblem(Exception):
    """A request that can't be made, with a message for the person making it."""

    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


class Duplicate(RequestProblem):
    """Someone already asked for it; ``request`` is that request."""

    def __init__(self, message: str, request: MediaRequest):
        super().__init__(message, 409)
        self.request = request


def service_ready(db: Session, kind: str) -> None:
    service = SERVICE[kind]
    if not config.is_ready(config.get_config(db, service)):
        raise RequestProblem(
            f"{WHAT[kind]} can't be requested yet: an admin connects {service.title()} on the Settings page.",
            503,
        )


def _open_requests(db: Session, kind: str, ident: int) -> list[MediaRequest]:
    col = MediaRequest.tmdb_id if kind == KIND_MOVIE else MediaRequest.tvdb_id
    return list(
        db.scalars(
            select(MediaRequest).where(MediaRequest.kind == kind, col == ident, MediaRequest.status.in_(OPEN))
        )
    )


# --- search ------------------------------------------------------------------


def search(db: Session, kind: str, term: str, platform: str | None = None) -> list[dict]:
    service_ready(db, kind)
    term = " ".join((term or "").split())
    if len(term) < 2:
        return []
    if kind == KIND_BOOK:
        return catalog.search_books(db, term)
    if kind == KIND_GAME:
        return catalog.search_games(db, term, platform or None)
    if kind == KIND_COMIC:
        try:
            return comics.search(db, term)
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
    with config.client_for(db, SERVICE[kind]) as arr:
        raw = arr.lookup(term)[:MAX_RESULTS]
        if kind == KIND_MOVIE:
            results = [movie_result(item) for item in raw if item.get("tmdbId")]
        else:
            detailed = 0
            results = []
            for item in raw:
                if not item.get("tvdbId"):
                    continue
                if item.get("id") and detailed < LIBRARY_DETAIL:
                    # Lookup results don't carry episode counts; the library copy does.
                    detailed += 1
                    try:
                        item = arr.get(f"/series/{item['id']}") or item
                    except ArrError:
                        pass
                results.append(series_result(item))
    for r in results:
        if kind == KIND_MOVIE:
            _movie_state(db, r)
        else:
            _tv_states(db, r)
    return results


def _movie_state(db: Session, r: dict) -> None:
    open_reqs = _open_requests(db, KIND_MOVIE, r["tmdb_id"])
    r["requested"] = bool(open_reqs)
    if r["has_file"]:
        r["state"] = "available"
    elif any(q.status == STATUS_DOWNLOADING for q in open_reqs):
        r["state"] = "downloading"
    else:
        r["state"] = "requested" if (open_reqs or r["in_library"]) else "none"


def _tv_states(db: Session, r: dict) -> None:
    """Each season: on the server, requested (or being looked for), or free
    to request."""
    open_reqs = _open_requests(db, KIND_TV, r["tvdb_id"])
    asked = {n for q in open_reqs for n in q.season_list}
    coming = {n for q in open_reqs if q.status == STATUS_DOWNLOADING for n in q.season_list}
    for s in r["seasons"]:
        s["requested"] = s["number"] in asked
        if s["complete"]:
            s["state"] = "available"
        elif s["number"] in coming:
            s["state"] = "downloading"
        else:
            s["state"] = "requested" if (s["requested"] or s["monitored"]) else "none"
    states = {s["state"] for s in r["seasons"]} or {"none"}
    r["state"] = "available" if states == {"available"} else "none" if "none" in states else "requested"


def show(db: Session, tvdb_id: int) -> dict:
    """One show with its seasons' states, for Discover's season picker."""
    service_ready(db, KIND_TV)
    with config.client_for(db, "sonarr") as sonarr:
        item = sonarr.in_library(tvdb_id) or sonarr.lookup_tvdb(tvdb_id)
    r = series_result(item)
    _tv_states(db, r)
    return r


# --- requesting ----------------------------------------------------------------


def create(
    db: Session,
    user: User,
    kind: str,
    *,
    tmdb_id: int | None = None,
    tvdb_id: int | None = None,
    seasons=None,
    provider: str | None = None,
    foreign_id: str | None = None,
    formats=None,
    platform: str | None = None,
) -> MediaRequest:
    if kind not in SERVICE:
        raise RequestProblem("Movies, TV, books, games and comics can be requested.", 422)
    service_ready(db, kind)
    if kind == KIND_COMIC:
        try:
            fields = comics.request_fields(db, foreign_id)
        except catalog.AlreadyAsked as e:
            return join(db, user, e.requests, str(e))
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
        # A run, an arc or an issue counts as one, like a TV season.
        return save(db, user, fields, 1)
    if kind in (KIND_BOOK, KIND_GAME):
        try:
            if kind == KIND_BOOK:
                fields, units = catalog.book_request(db, provider, foreign_id, formats)
            else:
                fields, units = catalog.game_request(db, provider, foreign_id, platform)
        except catalog.AlreadyAsked as e:
            return join(db, user, e.requests, str(e))
        except catalog.CatalogProblem as e:
            raise RequestProblem(str(e), e.status_code) from e
        # Formats someone else already asked for: join theirs as well.
        joining = []
        if kind == KIND_BOOK:
            asked = set(formats or [])
            joining = [
                q for q in catalog.open_for(db, KIND_BOOK, provider, foreign_id) if asked & set(q.format_list)
            ]
        req = save(db, user, fields, units)
        followers.join_quietly(db, user, joining)
        return req
    with config.client_for(db, SERVICE[kind]) as arr:
        try:
            if kind == KIND_MOVIE:
                if not tmdb_id:
                    raise RequestProblem("Which movie? (tmdb_id is missing)", 422)
                info = movie_result(arr.lookup_tmdb(tmdb_id))
                library = arr.in_library(tmdb_id)
            else:
                if not tvdb_id:
                    raise RequestProblem("Which show? (tvdb_id is missing)", 422)
                library = arr.in_library(tvdb_id)
                info = series_result(library or arr.lookup_tvdb(tvdb_id))
        except ArrError as e:
            raise RequestProblem(str(e), 502) from e

    if kind == KIND_MOVIE:
        if library and library.get("hasFile"):
            raise RequestProblem(f"{info['title']} is already on the server.")
        open_reqs = _open_requests(db, kind, tmdb_id)
        if open_reqs:
            return join(db, user, open_reqs, f"{info['title']} has already been requested.")
        wanted: list[int] = []
        joining: list[MediaRequest] = []
        units = 1
    else:
        known = {s["number"]: s for s in info["seasons"]}
        asked = sorted({int(n) for n in (seasons or [])})
        if not asked:
            raise RequestProblem("Pick at least one season.", 422)
        unknown = [n for n in asked if n not in known]
        if unknown:
            raise RequestProblem(f"{info['title']} has no season {unknown[0]}.", 422)
        open_reqs = _open_requests(db, kind, tvdb_id)
        already = {n for q in open_reqs for n in q.season_list}
        wanted = [n for n in asked if not known[n]["complete"] and n not in already]
        # Seasons someone else already asked for: join their requests.
        unfinished = {n for n in asked if not known[n]["complete"]}
        joining = [q for q in open_reqs if unfinished & set(q.season_list)]
        if not wanted:
            if joining:
                return join(
                    db, user, joining, f"Those seasons of {info['title']} have already been requested."
                )
            raise RequestProblem(f"Those seasons of {info['title']} are already on the server or requested.")
        units = len(wanted)

    fields = {
        "kind": kind,
        "title": info["title"][:512],
        "year": info.get("year"),
        "tmdb_id": info.get("tmdb_id"),
        "tvdb_id": info.get("tvdb_id"),
        "imdb_id": (info.get("imdb_id") or None),
        "poster": (info.get("poster") or None),
        "seasons": ",".join(str(n) for n in wanted) or None,
    }
    req = save(db, user, fields, units)
    followers.join_quietly(db, user, joining)
    return req


def join(db: Session, user: User, reqs: list[MediaRequest], taken: str) -> MediaRequest:
    """Someone already asked: add this person to their request(s), so they
    hear when it's ready. Uses none of their limit. ``taken`` is what to say
    when it's all theirs already."""
    try:
        req = followers.join(db, user, reqs)
    except followers.AlreadyYours:
        raise RequestProblem(
            taken.replace("has already been", "is already").replace("have already been", "are already")
            + " It's on your My requests."
        ) from None
    req.joined = True
    return req


def create_listed_game(
    db: Session,
    user: User,
    *,
    platform: str,
    title: str,
    names: list[str] | None = None,
    source: str | None = None,
    link: str | None = None,
) -> MediaRequest:
    """A game from Arcadarr's list of every game for a system, asked for
    through another app (The Vault). Approving it adds it to Arcadarr as
    wanted."""
    service_ready(db, KIND_GAME)
    try:
        fields = catalog.dat_game_request(db, platform, title, names)
    except catalog.AlreadyAsked as e:
        raise Duplicate(str(e), e.request) from e
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    fields["source"] = (source or None) and source[:64]
    fields["link"] = link
    # Never approved on its own: whoever holds an app key can name any
    # profile, so an admin always says yes in Requestarr itself.
    return save(db, user, fields, 1, auto=False)


def save(db: Session, user: User, fields: dict, units: int, *, auto: bool = True) -> MediaRequest:
    """Check the limit, save the request, and approve it at once for admins
    and auto-approved profiles (unless ``auto`` is off)."""
    try:
        limits.check(db, user, fields["kind"], units)
    except limits.LimitReached as e:
        raise RequestProblem(str(e), 429) from e
    req = MediaRequest(user_id=user.id, units=units, status=STATUS_PENDING, **fields)
    db.add(req)
    db.commit()
    log.info(
        "Request %s: profile %s asked for %s %r %s",
        req.id,
        user.id,
        req.kind,
        req.title,
        req.seasons or req.formats or req.platform or "",
    )
    if auto and (user.is_admin or user.auto_approve):
        approve(db, req, user)
    # After any auto-approval, so admins only hear about requests that wait
    # for them (or that couldn't be sent).
    events.request_created(db, req)
    return req


def approve(db: Session, req: MediaRequest, admin: User) -> MediaRequest:
    """Approve and send to Radarr/Sonarr. If sending fails the request is
    marked failed with the reason, and approving again retries. A request
    whose movie or show was removed from Radarr/Sonarr is only sent again
    this way, one at a time, by an admin."""
    if req.status not in (STATUS_PENDING, STATUS_FAILED, STATUS_REMOVED):
        raise RequestProblem("Only waiting, failed or removed requests can be approved.")
    if req.needs_match:
        raise RequestProblem("That book isn't listed. Match it to a book first, or decline it.")
    req.decided_by_id = admin.id
    req.decided_at = utcnow()
    req.decline_reason = None
    try:
        added = send(db, req)
    except ArrError as e:
        req.status = STATUS_FAILED
        req.error = str(e)[:500]
        db.commit()
        log.warning("Request %s couldn't be sent: %s", req.id, req.error)
        events.request_decided(db, req)
        return req
    req.status = STATUS_APPROVED
    req.error = None
    req.arr_id = added.get("id") if isinstance(added, dict) else None
    req.sent_at = utcnow()
    db.commit()
    log.info("Request %s approved by profile %s and sent to %s", req.id, admin.id, SERVICE[req.kind].title())
    events.request_decided(db, req)
    return req


def send(db: Session, req: MediaRequest) -> dict:
    service = SERVICE[req.kind]
    cfg = config.get_config(db, service)
    if not config.is_ready(cfg):
        raise ArrError(f"{service.title()} isn't connected yet.")
    if req.kind == KIND_BOOK:
        return catalog.send_book(cfg, req)
    if req.kind == KIND_GAME:
        return catalog.send_game(cfg, req)
    if req.kind == KIND_COMIC:
        return comics.send(cfg, req)
    with config.client(service, cfg["url"], cfg["api_key"]) as arr:
        if req.kind == KIND_MOVIE:
            movie = arr.lookup_tmdb(req.tmdb_id)
            return arr.add(
                movie,
                root_folder=cfg["root_folder"],
                quality_profile_id=cfg["quality_profile_id"],
                minimum_availability=cfg["minimum_availability"],
            )
        series = arr.lookup_tvdb(req.tvdb_id)
        return arr.add(
            series,
            req.season_list,
            root_folder=cfg["root_folder"],
            quality_profile_id=cfg["quality_profile_id"],
            anime_root_folder=cfg.get("anime_root_folder"),
            anime_quality_profile_id=cfg.get("anime_quality_profile_id"),
        )


# --- books: pages, and many at once -------------------------------------------------


def _book_call(db: Session, fn, *args):
    service_ready(db, KIND_BOOK)
    try:
        return fn(db, *args)
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    except ArrError as e:
        raise RequestProblem(str(e), 502) from e


def book_page(db: Session, provider: str, foreign_id: str) -> dict:
    return _book_call(db, books.book_page, provider, foreign_id)


def author_page(db: Session, name: str) -> dict:
    return _book_call(db, books.author_page, name)


def find_series(db: Session, term: str) -> list[dict]:
    """Series for a book search. They're extra: when Bindarr can't say, there
    are just none."""
    try:
        return _book_call(db, books.find_series, term)
    except RequestProblem as e:
        log.info("No series for this search: %s", e)
        return []


def series_page(db: Session, series_id: int) -> dict:
    return _book_call(db, books.series_page, series_id)


# --- comics: pages ------------------------------------------------------------------


def comic_page(db: Session, scope: str, comic_id: int) -> dict:
    """A run, issue, story arc or person, from ComicVine through Bindarr."""
    page = {
        "run": comics.run_page,
        "issue": comics.issue_page,
        "arc": comics.arc_page,
        "person": comics.person_page,
    }
    service_ready(db, KIND_COMIC)
    try:
        return page[scope](db, comic_id)
    except catalog.CatalogProblem as e:
        raise RequestProblem(str(e), e.status_code) from e
    except ArrError as e:
        raise RequestProblem(str(e), 502) from e


def create_books(
    db: Session, user: User, items: list[tuple[str, str]], formats, series_id: int | None = None
) -> dict:
    """Ask for many books in the same formats: one request per book, in
    one batch. Books already on the server or yours are skipped; books
    someone else asked for are joined. The limit counts every book and
    format, and nothing is asked for if they don't all fit. ``series_id``
    names the batch when they're asked for as a series."""
    planned = _book_call(db, books.plan, items, formats)
    new = planned["new"]
    if not new and not planned["join"]:
        if planned["unknown"] and not planned["skipped"]:
            raise RequestProblem("Bindarr couldn't look those books up. Try again in a minute.", 502)
        raise RequestProblem("Those are already on the server or requested.")
    if new:
        try:
            limits.check(db, user, KIND_BOOK, sum(units for _, units, _ in new))
        except limits.LimitReached as e:
            raise RequestProblem(str(e), 429) from e
    batch = secrets.token_hex(6) if len(new) > 1 else None
    name = books.series_name(db, series_id) if batch and series_id else None
    reqs = []
    for fields, units, _ in new:
        req = MediaRequest(
            user_id=user.id, units=units, status=STATUS_PENDING, batch=batch, batch_name=name, **fields
        )
        db.add(req)
        reqs.append(req)
    db.commit()
    for req in reqs:
        log.info("Request %s: profile %s asked for book %r %s", req.id, user.id, req.title, req.formats)
    for _, _, others in new:
        followers.join_quietly(db, user, others)
    joined = 0
    for others in planned["join"]:
        try:
            followers.join(db, user, others)
            joined += 1
        except followers.AlreadyYours:
            planned["skipped"].append(others[0].title)
    if reqs and (user.is_admin or user.auto_approve):
        approve_many(db, reqs, user)
    if len(reqs) > 1:
        events.batch_created(db, reqs)
    elif reqs:
        events.request_created(db, reqs[0])
    return {
        "requests": reqs,
        "joined": joined,
        "skipped": planned["skipped"],
        "unknown": planned["unknown"],
    }


def batch_requests(db: Session, batch: str) -> list[MediaRequest]:
    stmt = select(MediaRequest).where(MediaRequest.batch == batch).order_by(MediaRequest.id)
    return list(db.scalars(stmt))


def approve_many(db: Session, reqs: list[MediaRequest], admin: User) -> list[MediaRequest]:
    """Approve the waiting and failed books of a batch: add them all to
    Bindarr, then search for them in one go."""
    todo = [r for r in reqs if r.status in (STATUS_PENDING, STATUS_FAILED)]
    if not todo:
        raise RequestProblem("None of these wait for approval.")
    if any(r.kind != KIND_BOOK for r in todo):
        raise RequestProblem("Only books are approved together.", 422)
    now = utcnow()
    cfg = config.get_config(db, "bindarr")
    if config.is_ready(cfg):
        answers = books.send_many(cfg, todo)
    else:
        answers = {r.id: ArrError("Bindarr isn't connected yet.") for r in todo}
    for req in todo:
        req.decided_by_id = admin.id
        req.decided_at = now
        req.decline_reason = None
        answer = answers.get(req.id)
        if isinstance(answer, ArrError) or answer is None:
            req.status = STATUS_FAILED
            req.error = str(answer or "Bindarr didn't answer.")[:500]
        else:
            req.status = STATUS_APPROVED
            req.error = None
            req.arr_id = answer.get("id")
            req.sent_at = now
    db.commit()
    sent = sum(r.status == STATUS_APPROVED for r in todo)
    log.info("%d of %d books approved by profile %s and sent to Bindarr", sent, len(todo), admin.id)
    if len(todo) > 1:
        events.batch_decided(db, todo)
    else:
        events.request_decided(db, todo[0])
    return todo


def decline_many(
    db: Session, reqs: list[MediaRequest], admin: User, reason: str | None
) -> list[MediaRequest]:
    todo = [r for r in reqs if r.status in (STATUS_PENDING, STATUS_FAILED)]
    if not todo:
        raise RequestProblem("None of these wait for approval.")
    now = utcnow()
    for req in todo:
        req.status = STATUS_DECLINED
        req.decided_by_id = admin.id
        req.decided_at = now
        req.decline_reason = (reason or "").strip()[:500] or None
    db.commit()
    log.info("%d books declined by profile %s", len(todo), admin.id)
    if len(todo) > 1:
        events.batch_decided(db, todo)
    else:
        events.request_decided(db, todo[0])
    return todo


def decline(db: Session, req: MediaRequest, admin: User, reason: str | None) -> MediaRequest:
    """Say no to a waiting or failed request, or close one whose movie or
    show was removed from Radarr/Sonarr (the reason then says so unless the
    admin wrote one)."""
    if req.status not in (STATUS_PENDING, STATUS_FAILED, STATUS_REMOVED):
        raise RequestProblem("Only waiting, failed or removed requests can be declined.")
    if req.needs_match and not (reason or "").strip():
        raise RequestProblem("Say why, so they know.", 422)
    removed = req.error if req.status == STATUS_REMOVED else None
    req.status = STATUS_DECLINED
    req.decided_by_id = admin.id
    req.decided_at = utcnow()
    req.decline_reason = (reason or "").strip()[:500] or removed
    db.commit()
    log.info("Request %s declined by profile %s", req.id, admin.id)
    events.request_decided(db, req)
    return req


def request_out(req: MediaRequest, names: dict[int, str] | None = None) -> dict:
    names = names or {}
    return {
        "id": req.id,
        "kind": req.kind,
        "title": req.title,
        "year": req.year,
        "tmdb_id": req.tmdb_id,
        "tvdb_id": req.tvdb_id,
        "imdb_id": req.imdb_id,
        "poster": req.poster,
        "seasons": req.season_list,
        "provider": req.provider,
        "foreign_id": req.foreign_id,
        "author": req.author,
        "formats": req.format_list,
        "platform": req.platform,
        "platform_name": req.platform_name,
        "batch": req.batch,
        # Comics: "Series run · Image", "Story arc · 8 issues", "Issue".
        "note": comics.note(req),
        "source": req.source,
        "link": req.link,
        "status": req.status,
        "user_id": req.user_id,
        "user": names.get(req.user_id) if req.user_id else None,
        "decided_by": names.get(req.decided_by_id) if req.decided_by_id else None,
        "decline_reason": req.decline_reason,
        "error": req.error,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "decided_at": req.decided_at.isoformat() if req.decided_at else None,
        "available_at": req.available_at.isoformat() if req.available_at else None,
        # Books: each format Bindarr is still looking for, and when it last
        # looked.
        "searches": looking.of(req),
        # A book search couldn't find: what they typed, and whether it still
        # has to be matched to a book.
        "unlisted": (req.asked_for | {"waiting": req.needs_match}) if req.asked_for else None,
        # True right after asking when someone else had asked already: this
        # person was added to their request.
        "joined": bool(getattr(req, "joined", False)),
    }
