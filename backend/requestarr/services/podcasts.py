"""Podcasts: from Apple's podcast directory, through Audiobookshelf.

- Search goes through Audiobookshelf's own podcast search, which asks
  Apple's directory itself: Requestarr asks nobody new. A result is on the
  server once the podcast library has its feed (found by Apple's id or the
  feed address) with an episode in it.
- A podcast is asked for by Apple's id. What the request keeps (title,
  author, cover, explicit) is read again from Audiobookshelf's search when
  it's asked for, never taken from the browser. The browser sends the title
  it showed only to find the podcast again.
- Approving searches Audiobookshelf once more and takes the feed address
  from that answer: never one a browser sent, nor one kept from before. It
  adds the podcast to the library and folder picked on Settings, with new
  episodes downloaded on their own and the newest ``keep_episodes`` kept,
  then has the newest few downloaded at once, in the background.
- A podcast Audiobookshelf has already isn't asked for: its new episodes
  come on their own.
- Ready once Audiobookshelf has an episode of it.
- A role can hide podcasts their own label marks explicit (Apple's
  directory says so; unknown counts as not explicit). Those aren't in its
  search, and can't be asked for or joined, for oneself or by someone asking
  for them; requests made before stay. Admins are never limited by it.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    KIND_PODCAST,
    OPEN_STATUSES,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DOWNLOADING,
    STATUS_REMOVED,
    MediaRequest,
    User,
)
from . import config, progress, regional, search_cache
from .arr import ArrError, Audiobookshelf, abs_id
from .catalog import AlreadyAsked, CatalogProblem
from .words import say, tr

log = logging.getLogger(__name__)

PROVIDER = "itunes"
# Apple's podcast ids are whole numbers.
ID = re.compile(r"^[1-9][0-9]{0,14}$")
MAX_SEARCH = 30
ABOUT_MAX = 600
TERM_MAX = 200
# Episodes downloaded at once when a podcast is added (at most as many as
# are kept), and at most this many new ones at each of Audiobookshelf's
# checks.
FIRST = 3
NEW_PER_CHECK = 3
# A podcast with no episode this long after it was added has its first
# episodes asked for once more (seconds).
RETRY_AFTER = 1800
# How long a search's results remember the words they were found by, to
# find one again when it's asked for.
SEEN_SECONDS = 3600
SEEN_MAX = 2000


def _start(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="podcast-first-episodes", daemon=True).start()


# How the first episodes are fetched after adding: on their own thread.
# Tests run them at once.
LATER: Callable[[Callable[[], None]], None] = _start

_seen: OrderedDict[str, tuple[str, float]] = OrderedDict()
_seen_lock = threading.Lock()


def _remember(pid: str, term: str) -> None:
    with _seen_lock:
        _seen[pid] = (term, time.monotonic())
        _seen.move_to_end(pid)
        while len(_seen) > SEEN_MAX:
            _seen.popitem(last=False)


def _found_by(pid: str) -> str | None:
    with _seen_lock:
        hit = _seen.get(pid)
    if hit and time.monotonic() - hit[1] < SEEN_SECONDS:
        return hit[0]
    return None


def forget() -> None:
    """Tests start from nothing."""
    with _seen_lock:
        _seen.clear()


def _text(value, most: int) -> str:
    return " ".join(value.split())[:most].strip() if isinstance(value, str) else ""


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _picture(value) -> str | None:
    return value if isinstance(value, str) and value.startswith(("http://", "https://")) else None


def details(req: MediaRequest) -> dict:
    try:
        data = json.loads(req.details or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def country(db: Session, user: User | None) -> str:
    """The country whose Apple directory is searched: the person's, or the
    server's."""
    return regional.for_user(db, user).region.lower()


def _feed_key(url: str | None) -> str:
    """A feed address to compare: no scheme, no "www.", no last slash,
    capitals not counting."""
    if not isinstance(url, str):
        return ""
    u = url.strip().casefold()
    u = re.sub(r"^https?://", "", u)
    u = u.removeprefix("www.")
    return u.rstrip("/")


class There:
    """The podcasts in the library, by Apple's id and by feed."""

    def __init__(self, items: list[dict]):
        self.by_id = {i["itunes_id"]: i for i in items if i.get("itunes_id")}
        self.by_feed = {_feed_key(i["feed"]): i for i in items if i.get("feed")}

    def of(self, pid: str, feed: str | None = None) -> dict | None:
        return self.by_id.get(pid) or (self.by_feed.get(_feed_key(feed)) if feed else None)


def _there(abs_: Audiobookshelf, cfg: dict) -> There:
    lib = cfg.get("library_id") or ""
    items = search_cache.fetch("podcast-library", (abs_.url, lib), lambda: abs_.podcast_items(lib))
    return There(items)


class Asked:
    """Open podcast requests, by Apple's id."""

    def __init__(self, db: Session):
        stmt = select(MediaRequest).where(
            MediaRequest.kind == KIND_PODCAST, MediaRequest.status.in_(OPEN_STATUSES)
        )
        self.by_id: dict[str, list[MediaRequest]] = {}
        for req in db.scalars(stmt.order_by(MediaRequest.id)):
            self.by_id.setdefault(req.foreign_id or "", []).append(req)

    def of(self, pid: str) -> list[MediaRequest]:
        return list(self.by_id.get(pid, []))


def _ask(db: Session, fn):
    cfg = config.get_config(db, "audiobookshelf")
    with config.client("audiobookshelf", cfg["url"], cfg["api_key"]) as abs_:
        try:
            return fn(abs_, cfg)
        except ArrError as e:
            raise CatalogProblem(str(e), 502) from e


def _results(abs_: Audiobookshelf, term: str, cc: str) -> list[dict]:
    return search_cache.fetch(
        "podcast", (search_cache.words(term), abs_.url, cc), lambda: abs_.search_podcasts(term, cc)
    )


class Hidden(CatalogProblem):
    """A podcast marked explicit, for someone whose role hides those."""


def explicit(r: dict) -> bool:
    """Its own label marks it explicit. A label that's missing or
    unknown counts as not explicit."""
    return r.get("explicit") is True


def hides(user: User | None) -> bool:
    return user is not None and user.hides_explicit_podcasts


def _genres(r: dict) -> list[str]:
    # Apple lists "Podcasts" itself as a genre of every one.
    return [g for g in r.get("genres") or [] if isinstance(g, str) and g != "Podcasts"][:3]


def _state(item: dict | None) -> str | None:
    if item is None:
        return None
    return "available" if item["episodes"] else "requested"


def _row(r: dict, there: There, asked: Asked) -> dict:
    """A podcast in Search."""
    pid = r["id"]
    reqs = asked.of(pid)
    item = there.of(pid, r.get("feedUrl"))
    state = _state(item)
    if state is None:
        if any(q.status == STATUS_DOWNLOADING for q in reqs):
            state = "downloading"
        elif reqs:
            state = "requested"
        else:
            state = "none"
    return {
        "kind": KIND_PODCAST,
        "provider": PROVIDER,
        "foreign_id": pid,
        "title": _text(r.get("title"), 512),
        "author": _text(r.get("artistName"), 255) or None,
        "poster": _picture(r.get("cover")),
        "overview": _text(r.get("descriptionPlain") or r.get("description"), ABOUT_MAX) or None,
        "genres": _genres(r),
        "episodes": _count(r.get("trackCount")),
        # Apple's own mark: a podcast is explicit when its maker says so.
        "explicit": explicit(r),
        "have": item["episodes"] if item else 0,
        "in_audiobookshelf": item is not None,
        # For the Listen in Bookend link.
        "item_id": item["id"] if item else None,
        "requested": bool(reqs),
        "state": state,
    }


def search(db: Session, term: str, user: User | None = None) -> list[dict]:
    """Audiobookshelf's podcast search (Apple's directory, in the person's
    country), each result marked on the server, followed or asked for.
    Without the ones marked explicit when ``user``'s role hides them."""
    term = _text(term, TERM_MAX)
    if not term:
        return []
    cc = country(db, user)
    found, there = _ask(db, lambda a, cfg: (_results(a, term, cc), _there(a, cfg)))
    asked = Asked(db)
    hide = hides(user)
    rows = []
    for r in found:
        if hide and explicit(r):
            continue
        _remember(r["id"], term)
        rows.append(_row(r, there, asked))
    return rows[:MAX_SEARCH]


def _looked_up(
    abs_: Audiobookshelf, pid: str, terms: list[str], cc: str, *, fresh: bool = False
) -> dict | None:
    """The podcast with Apple's id ``pid`` in Audiobookshelf's search by
    each of ``terms`` in turn, or None. ``fresh``: asked now, not taken
    from the last few minutes' answers."""
    for term in terms:
        found = abs_.search_podcasts(term, cc) if fresh else _results(abs_, term, cc)
        for r in found:
            if r["id"] == pid:
                return r
    return None


def _terms(*words) -> list[str]:
    out = []
    for w in words:
        t = _text(w, TERM_MAX)
        if t and t.casefold() not in {o.casefold() for o in out}:
            out.append(t)
    return out


def request_fields(db: Session, user: User, pid: str | None, name: str | None) -> dict:
    """What a new request for a podcast saves, read again from
    Audiobookshelf's search by the title shown (``name``) or the words it
    was found by. Someone else's open request for it is joined instead
    (AlreadyAsked); one Audiobookshelf has already isn't asked for. One
    marked explicit isn't asked for or joined when ``user``'s role hides
    those (Hidden): ``user`` is whoever it's for."""
    pid = str(pid or "")
    if not ID.fullmatch(pid):
        raise CatalogProblem(tr("That isn't an Apple Podcasts number."), 422)
    terms = _terms(name, _found_by(pid))
    if not terms:
        raise CatalogProblem(tr("Say which podcast: its name is missing."), 422)
    cc = country(db, user)
    found, there = _ask(db, lambda a, cfg: (_looked_up(a, pid, terms, cc), _there(a, cfg)))
    if found is None:
        raise CatalogProblem(tr("Audiobookshelf's podcast search doesn't find that one now."), 404)
    if hides(user) and explicit(found):
        raise Hidden(tr("Your account can't ask for podcasts marked explicit."), 403)
    open_reqs = Asked(db).of(pid)
    if open_reqs:
        title = open_reqs[0].title
        raise AlreadyAsked(
            tr("{title} has already been requested.", title=title),
            open_reqs[0],
            open_reqs,
            yours=tr("{title} is already requested. It's on your My requests.", title=title),
        )
    row = _row(found, there, Asked(db))
    title = row["title"] or "Podcast"
    if row["in_audiobookshelf"]:
        if row["state"] == "available":
            raise CatalogProblem(tr("{title} is on the server.", title=title))
        raise CatalogProblem(
            tr("{title} is already in Audiobookshelf: new episodes come on their own.", title=title)
        )
    return {
        "kind": KIND_PODCAST,
        "title": title,
        "author": row["author"],
        "poster": row["poster"],
        "provider": PROVIDER,
        "foreign_id": pid,
        "explicit": row["explicit"],
        "details": json.dumps(
            {
                "terms": terms,
                "country": cc,
                "genres": row["genres"],
                "episodes": row["episodes"],
            }
        ),
    }


# --- adding it -------------------------------------------------------------------------

_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.IGNORECASE)


def folder_name(title: str) -> str:
    """The podcast's folder name, made the way Audiobookshelf makes its own
    (its sanitizeFilename): the first ":" becomes " - ", the characters a
    file name can't have go, and it's at most 255 bytes. Never "." or "..",
    nor any name of only dots: those are "" (the caller names it)."""
    name = unicodedata.normalize("NFC", title or "").replace(":", " - ", 1)
    name = re.sub(r'[/?<>\\:*|"]', "", name)
    name = re.sub(r"[\x00-\x1f\x80-\x9f]", "", name)
    while True:
        before = name
        name = re.sub(r"\s+", " ", name).strip()
        name = re.sub(r"[. ]+$", "", name)
        if re.fullmatch(r"\.*", name) or _RESERVED.match(name):
            return ""
        while len(name.encode()) > 255:
            name = name[:-1]
        if name == before:
            return name


def _path(base: str, title: str, pid: str, *, own: bool = False) -> str:
    """Where the podcast's folder goes: in the library folder ``base``.
    ``own``: with Apple's id after its name, for a name another podcast has."""
    name = folder_name(title) or f"Podcast {pid}"
    if own:
        name = folder_name(f"{name[:200]} ({pid})")
    if not name or "/" in name or "\\" in name or set(name) <= {"."}:
        raise ArrError(say("Audiobookshelf's podcast can't be given a folder name."))
    return base.rstrip("/\\") + "/" + name


def _folder(abs_: Audiobookshelf, cfg: dict) -> str:
    """The library folder picked on Settings, as Audiobookshelf has it now."""
    for lib in abs_.podcast_libraries():
        if lib["id"] != cfg.get("library_id"):
            continue
        for f in lib["folders"]:
            path = f.get("path")
            if f["id"] == cfg.get("folder_id") and isinstance(path, str) and path.strip("/\\ "):
                return path
    raise ArrError(
        say("The podcast folder picked under Connections isn't in Audiobookshelf any more: pick it again.")
    )


def keep_episodes(cfg: dict) -> int:
    keep = cfg.get("keep_episodes")
    return config.KEEP_EPISODES if keep is None else max(int(keep), 0)


def _metadata(r: dict) -> dict:
    """What Audiobookshelf's own "add podcast" sends, from its search."""
    md = {
        "title": _text(r.get("title"), 512),
        "author": _text(r.get("artistName"), 255) or None,
        "description": r.get("description") if isinstance(r.get("description"), str) else None,
        "releaseDate": r.get("releaseDate") if isinstance(r.get("releaseDate"), str) else None,
        "genres": [g for g in r.get("genres") or [] if isinstance(g, str)],
        "feedUrl": r["feedUrl"],
        "imageUrl": _picture(r.get("cover")),
        "itunesPageUrl": _picture(r.get("pageUrl")),
        "itunesId": r["id"],
        "itunesArtistId": str(r["artistId"]) if isinstance(r.get("artistId"), (int, str)) else None,
        "explicit": r.get("explicit") is True,
        "language": None,
    }
    return {k: v for k, v in md.items() if v is not None}


def _newest(episodes: list[dict], n: int) -> list[dict]:
    def when(ep: dict) -> int:
        t = ep.get("publishedAt")
        return t if isinstance(t, int) and not isinstance(t, bool) else 0

    return sorted(episodes, key=when, reverse=True)[:n]


def _first_episodes(cfg: dict, item_id: str, feed: str, n: int) -> None:
    """Have Audiobookshelf download the newest ``n`` episodes now (it reads
    the feed itself). One that fails is only logged: new episodes still
    come on their own."""
    try:
        with config.client("audiobookshelf", cfg["url"], cfg["api_key"]) as abs_:
            abs_.podcast_download(item_id, _newest(abs_.podcast_feed(feed), n))
    except Exception as e:
        log.warning("Getting podcast %s's first episodes: %s", item_id, e)


def send(cfg: dict, req: MediaRequest) -> dict:
    """Add the podcast to Audiobookshelf's library, with its feed address
    from Audiobookshelf's search just now. One the library gained since it
    was asked for (by Apple's id or that feed) is used as it is."""
    info = details(req)
    pid = req.foreign_id or ""
    terms = [t for t in info.get("terms") or [] if isinstance(t, str)]
    cc = info.get("country") if isinstance(info.get("country"), str) else "us"
    with config.client("audiobookshelf", cfg["url"], cfg["api_key"]) as abs_:
        found = _looked_up(abs_, pid, _terms(req.title, *terms), cc, fresh=True)
        if found is None:
            raise ArrError(say("Audiobookshelf's podcast search doesn't find it any more, so it isn't sent."))
        feed = found["feedUrl"]
        item = There(abs_.podcast_items(cfg.get("library_id") or "")).of(pid, feed)
        added = item is None
        keep = keep_episodes(cfg)
        if added:
            base = _folder(abs_, cfg)

            def add(path: str) -> dict:
                return abs_.podcast_add(
                    {
                        "libraryId": cfg["library_id"],
                        "folderId": cfg["folder_id"],
                        "path": path,
                        "media": {"metadata": _metadata(found), "autoDownloadEpisodes": True},
                    }
                )

            try:
                item = add(_path(base, found["title"], pid))
            except ArrError as e:
                # Another podcast has a folder of that name: this one gets
                # Apple's id after its name.
                if "already exists" not in (e.detail or "").lower():
                    raise
                item = add(_path(base, found["title"], pid, own=True))
            try:
                abs_.podcast_settings(
                    item["id"],
                    {
                        "autoDownloadEpisodes": True,
                        "maxEpisodesToKeep": keep,
                        "maxNewEpisodesToDownload": NEW_PER_CHECK,
                    },
                )
            except ArrError as e:  # it's added: its own settings stay
                log.info("Podcast %s's episode settings: %s", item["id"], e)
    search_cache.forget("podcast-library")
    n = min(FIRST, keep) if keep else FIRST
    info["item_id"] = item["id"]
    info["library_id"] = cfg["library_id"]
    # To find it again if it's added again by hand (Apple's id or this
    # feed), and to ask once more for its first episodes.
    info["feed"] = feed
    info["first"] = n
    info["sent_at"] = time.time()
    req.details = json.dumps(info)
    if added:
        LATER(lambda: _first_episodes(cfg, item["id"], feed, n))
    # Apple's id stands for it on the request: Audiobookshelf's own id
    # isn't a number (it's kept in the details).
    return {"id": int(pid)}


def progress_state(abs_: Audiobookshelf, req: MediaRequest) -> str:
    """Tracking: ready once Audiobookshelf has an episode. One taken out of
    the library is found again by Apple's id or its feed, in case it was
    added again. One with no episode half an hour after it was added has its
    first episodes asked for once more (Audiobookshelf only downloads new
    ones on its own, so a show with none new would wait forever)."""
    info = details(req)
    item_id = abs_id(info.get("item_id"))
    item = abs_.podcast_item(item_id) if item_id else None
    if item is None:
        library = abs_id(info.get("library_id")) or ""
        feed = info.get("feed") if isinstance(info.get("feed"), str) else None
        item = There(abs_.podcast_items(library)).of(req.foreign_id or "", feed)
        if item is None:
            return STATUS_REMOVED
        info["item_id"] = item["id"]
        req.details = json.dumps(info)
    if item["episodes"]:
        return STATUS_AVAILABLE
    sent = info.get("sent_at")
    late = isinstance(sent, (int, float)) and time.time() - sent > RETRY_AFTER
    if late and not info.get("retried") and item.get("feed"):
        info["retried"] = True
        req.details = json.dumps(info)
        first = info.get("first")
        n = first if isinstance(first, int) and 0 < first <= FIRST else FIRST
        try:
            abs_.podcast_download(item["id"], _newest(abs_.podcast_feed(item["feed"]), n))
        except ArrError as e:
            log.warning("Asking again for podcast %s's first episodes: %s", item["id"], e)
    progress.note(req.id, "searching")
    return STATUS_APPROVED


def item_id(req: MediaRequest) -> str | None:
    return abs_id(details(req).get("item_id"))


def note(req: MediaRequest) -> str | None:
    """A line under a podcast request: "Podcast · new episodes"."""
    if req.kind != KIND_PODCAST:
        return None
    return tr("Podcast · new episodes")
