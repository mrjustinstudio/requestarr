"""Music through Lidarr: search, artist and album pages, and sending album
requests.

A music request is always one album: provider "musicbrainz", foreign_id the
album's MusicBrainz release-group id (Lidarr's foreignAlbumId), author the
artist's name. ``details`` holds the artist's MusicBrainz id, the album's
type and whether new albums should come too. A whole artist, or the albums
ticked on its page, is one request per album in one batch, like Request all
for books, so each album counts as one under the Music limit.

Sending groups a batch's albums by artist: an artist Lidarr doesn't have
is added watching only those albums; one it has gets them watched and
searched for. Asking for "new ones too" turns on Lidarr's "new albums" for
the artist.

Search and pages read the default Lidarr. An artist Lidarr doesn't have
yet gets its albums from MusicBrainz (services/musicbrainz.py), with the
release types the Lidarr's metadata profile allows.

An album Plex, Jellyfin or Emby has counts as on the server too, even when
Lidarr doesn't (services/library.py): found by its release group, any of
its releases, or its artist and title. It then says where ("on": "Plex")
and gets a link that opens it there ("play").
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import Counter
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KIND_MUSIC, MEDIA_NAMES, OPEN_STATUSES, MediaRequest, User
from . import config, library, musicbrainz, routing, search_cache
from .arr import ArrError
from .catalog import AlreadyAsked, CatalogProblem
from .words import say, tr

log = logging.getLogger(__name__)

PROVIDER = "musicbrainz"
# The most albums one Request all (or picked albums) may ask for.
MAX_AT_ONCE = 300
MBID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_ARTISTS = 8
MAX_ALBUMS = 20
# Held albums looked up for their tracks on disk, per search.
MAX_HELD = 10
# The groups on an artist's page, in order.
GROUPS = ("album", "ep", "single", "live", "compilation", "other")
# Lidarr's name for "no secondary type".
STUDIO = "Studio"


def check_id(value: str | None) -> str:
    mbid = (value or "").strip().lower()
    if not MBID.match(mbid):
        raise CatalogProblem(tr("That isn't a MusicBrainz id."), 422)
    return mbid


def group_of(primary: str | None, secondary: list[str] | None) -> str:
    """Which group of an artist's page an album goes in."""
    secondary = [s.lower() for s in secondary or []]
    if "live" in secondary:
        return "live"
    if "compilation" in secondary:
        return "compilation"
    if secondary:
        return "other"
    primary = (primary or "").lower()
    return primary if primary in ("album", "ep", "single") else "other"


def details(req: MediaRequest) -> dict:
    try:
        out = json.loads(req.details or "{}")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def _say(e: ArrError) -> CatalogProblem:
    return CatalogProblem(str(e), 502)


@contextmanager
def _lidarr(db: Session):
    cfg = config.default_server(db, "lidarr")
    if not cfg or not config.is_ready(cfg):
        raise CatalogProblem(
            tr(
                "Music can't be requested yet: an admin connects {service} on the Settings page.",
                service="Lidarr",
            ),
            503,
        )
    with config.client("lidarr", cfg["url"], cfg["api_key"]) as arr:
        try:
            yield cfg, arr
        except ArrError as e:
            raise _say(e) from e


def _picture(item: dict, *kinds: str) -> str | None:
    for kind in kinds:
        for img in item.get("images") or []:
            if img.get("coverType") == kind:
                url = img.get("remoteUrl") or img.get("url")
                if url and url.startswith("http"):
                    return url
    return item.get("remoteCover") or item.get("remotePoster")


def _year(date: str | None) -> int | None:
    text = (date or "")[:4]
    return int(text) if text.isdigit() else None


def artist_row(artist: dict) -> dict:
    """An artist as a search result or a page's header."""
    return {
        "kind": KIND_MUSIC,
        "scope": "artist",
        "foreign_id": artist.get("foreignArtistId"),
        "title": artist.get("artistName") or "",
        "disambiguation": artist.get("disambiguation") or None,
        "type": artist.get("artistType") or None,
        "overview": artist.get("overview") or None,
        "genres": list(artist.get("genres") or [])[:5],
        "poster": _picture(artist, "poster", "headshot", "fanart"),
        "in_lidarr": bool(artist.get("id")),
    }


# At most this many of an album's releases are kept on its request (a
# well-known album can have hundreds).
MAX_RELEASES = 400


def release_ids(album: dict | None) -> list[str]:
    """The MusicBrainz ids of a Lidarr album's releases (its editions)."""
    return [
        str(r["foreignReleaseId"])
        for r in (album or {}).get("releases") or []
        if isinstance(r, dict) and r.get("foreignReleaseId")
    ]


def _with_library(row: dict, releases: list[str], by_name: bool = True) -> dict:
    """The row, with the library that has the album ("on": "Plex", and
    "play", its link), which makes it available. ``by_name`` False: only
    its MusicBrainz ids find it."""
    found = library.album_here(
        group_id=row["foreign_id"],
        release_ids=releases,
        artist_id=row["artist_id"],
        artist_name=row["artist"],
        title=row["title"],
        year=row["year"],
        tracks=row["tracks_total"] or None,
        by_name=by_name,
    )
    row["on"] = MEDIA_NAMES[found[0]] if found else None
    row["play"] = library.media_link(found[0], found[1]) if found else None
    if found:
        row["state"] = "available"
    return row


def on_library(req: MediaRequest, album: dict | None = None) -> str | None:
    """Which library has a request's album ("plex"), or None. ``album``:
    Lidarr's, for its releases (kept on the request for its link, see
    ``note_releases``)."""
    info = details(req)
    found = library.album_here(
        group_id=req.foreign_id,
        release_ids=release_ids(album) or info.get("releases") or (),
        artist_id=info.get("artist_id"),
        artist_name=req.author,
        title=req.title,
        year=req.year,
    )
    return found[0] if found else None


def note_releases(req: MediaRequest, album: dict | None) -> None:
    """Keeps a Lidarr album's release ids on its request, so the request
    finds the copy a library has (Plex knows an album by one release)."""
    ids = release_ids(album)[:MAX_RELEASES]
    info = details(req)
    if ids and info.get("releases") != ids:
        req.details = json.dumps(info | {"releases": ids})


def album_row(album: dict, artist: dict | None = None) -> dict:
    """An album (Lidarr's) as a search result or a row of an artist's page.
    ``state``: "available" (every track on disk, or a library has it),
    "partial" (some: ``tracks_have`` of ``tracks_total``), "requested"
    (Lidarr already watches it, with nothing on disk yet) or "none"."""
    artist = artist or album.get("artist") or {}
    stats = album.get("statistics") or {}
    total = int(stats.get("totalTrackCount") or stats.get("trackCount") or 0)
    if not total:
        total = max((int(r.get("trackCount") or 0) for r in album.get("releases") or []), default=0)
    have = int(stats.get("trackFileCount") or 0)
    secondary = [str(s) for s in album.get("secondaryTypes") or []]
    row = {
        "kind": KIND_MUSIC,
        "scope": "album",
        "provider": PROVIDER,
        "foreign_id": album.get("foreignAlbumId"),
        "title": album.get("title") or "",
        "artist": artist.get("artistName") or "",
        "artist_id": artist.get("foreignArtistId"),
        "year": _year(album.get("releaseDate")),
        "date": (album.get("releaseDate") or "")[:10] or None,
        "type": album.get("albumType") or None,
        "secondary": secondary,
        "group": group_of(album.get("albumType"), secondary),
        "poster": _picture(album, "cover", "disc"),
        "tracks_have": have,
        "tracks_total": total,
        "state": _state(album, have, total),
        "in_lidarr": bool(album.get("id")),
    }
    return _with_library(row, release_ids(album))


def _state(album: dict, have: int, total: int) -> str:
    if total and have >= total:
        return "available"
    if have:
        return "partial"
    if album.get("id") and album.get("monitored"):
        return "requested"
    return "none"


def _group_row(group: dict, artist: dict, shared: bool = False) -> dict:
    """A MusicBrainz release group (an album Lidarr doesn't have yet).
    ``shared``: another of the artist's albums has the same title (a
    single and its album, two self-titled ones), so a library's copy can't
    be told apart by name."""
    row = {
        "kind": KIND_MUSIC,
        "scope": "album",
        "provider": PROVIDER,
        "foreign_id": group["id"],
        "title": group["title"],
        "artist": artist.get("artistName") or "",
        "artist_id": artist.get("foreignArtistId"),
        "year": group["year"],
        "date": group["date"],
        "type": group["type"],
        "secondary": group["secondary"],
        "group": group_of(group["type"], group["secondary"]),
        "poster": group["cover"],
        "tracks_have": 0,
        "tracks_total": 0,
        "state": "none",
        "in_lidarr": False,
    }
    return _with_library(row, [], by_name=not shared)


def allowed_types(profile: dict | None) -> tuple[set[str], set[str]] | None:
    """The primary and secondary release types a metadata profile allows
    (lower case), or None to allow everything."""
    if not profile:
        return None

    def names(key: str) -> set[str]:
        return {
            str((t.get("albumType") or {}).get("name") or "").lower()
            for t in profile.get(key) or []
            if t.get("allowed")
        }

    return names("primaryAlbumTypes"), names("secondaryAlbumTypes")


def type_allowed(types: tuple[set[str], set[str]] | None, primary: str | None, secondary: list[str]) -> bool:
    """Lidarr's own rule: the primary type is allowed, and either one of the
    secondary types is, or there are none and "Studio" is."""
    if types is None:
        return True
    primaries, secondaries = types
    if (primary or "").lower() not in primaries:
        return False
    if not secondary:
        return STUDIO.lower() in secondaries
    return any(s.lower() in secondaries for s in secondary)


# --- Popular albums (Discover) ---------------------------------------------------------

# What Lidarr said about one album, kept this long (seconds): Discover's row is
# read on every visit, and Lidarr is asked about each album at most once
# meanwhile. The refresh (every 15 minutes) asks first, so pages find it
# ready. A request made here shows at once anyway (its own mark).
HELD_TTL = 30 * 60.0
# At most this many albums are looked up in Lidarr for the row: some are on
# the server already and are left out.
POPULAR_LOOKUPS = 40
# A page waits on Lidarr this long (seconds) at most; albums not looked up by
# then show as not asked for yet, and asking checks with Lidarr again.
POPULAR_BUDGET = 3.0
# After Lidarr doesn't answer, the row doesn't ask it for this long.
LIDARR_REST = 5 * 60.0
# (Lidarr's address, album id) -> (when, Lidarr's album or None)
_held: dict[tuple[str, str], tuple[float, dict | None]] = {}
_lidarr_resting: dict[str, float] = {}
_held_lock = threading.Lock()


def forget_held(mbid: str | None = None) -> None:
    """Forget what Lidarr said: about one album (it was just asked for), or
    all of it (Lidarr's settings were saved, and tests)."""
    with _held_lock:
        if mbid is None:
            _held.clear()
            _lidarr_resting.clear()
            return
        for key in [k for k in _held if k[1] == mbid]:
            del _held[key]


def _held_album(arr, url: str, mbid: str, cached_only: bool = False) -> tuple[bool, dict | None]:
    """(known, Lidarr's album): known is False when it wasn't looked up."""
    now = time.monotonic()
    with _held_lock:
        hit = _held.get((url, mbid))
    if hit and now - hit[0] < HELD_TTL:
        return True, hit[1]
    if cached_only:
        return False, None
    album = arr.held_album(mbid)
    with _held_lock:
        for key in [k for k, (when, _) in _held.items() if now - when >= HELD_TTL]:
            del _held[key]
        _held[(url, mbid)] = (now, album)
    return True, album


def _popular_row(item: dict, covers: bool) -> dict:
    """A popular album Lidarr doesn't have: ListenBrainz's name and artist,
    and its cover from the Cover Art Archive (not with MusicBrainz off,
    which turns the Cover Art Archive off too)."""
    row = {
        "kind": KIND_MUSIC,
        "scope": "album",
        "provider": PROVIDER,
        "foreign_id": item["foreign_id"],
        "title": item["title"],
        "artist": item.get("artist") or "",
        "artist_id": item.get("artist_id"),
        "year": None,
        "date": None,
        "type": None,
        "secondary": [],
        "group": "album",
        "poster": musicbrainz.cover(item["foreign_id"]) if covers else None,
        "tracks_have": 0,
        "tracks_total": 0,
        "state": "none",
        "in_lidarr": False,
    }
    return _with_library(row, [])


def popular_rows(db: Session, albums: list[dict], limit: int, wait: bool = False) -> list[dict]:
    """ListenBrainz's popular albums as Discover's row, in its order: Lidarr's
    copy where it has one (what's on disk, whether it's watched), without
    the ones already on the server. A page waits on Lidarr POPULAR_BUDGET
    seconds at most (wait: no limit, for the refresh); albums not looked up
    by then, or while Lidarr isn't answering, show as not asked for yet,
    and asking checks with Lidarr again."""
    budget = None if wait else POPULAR_BUDGET
    cfg = config.default_server(db, "lidarr")
    if not cfg or not config.is_ready(cfg):
        return []
    url = cfg["url"]
    covers = musicbrainz.is_on(db)
    started = time.monotonic()
    with _held_lock:
        resting = time.monotonic() < _lidarr_resting.get(url, 0.0)
    out: list[dict] = []
    seen: set[str] = set()
    with config.client("lidarr", url, cfg["api_key"]) as arr:
        for item in albums[:POPULAR_LOOKUPS]:
            if len(out) >= limit:
                break
            late = budget is not None and time.monotonic() - started > budget
            held = None
            try:
                _known, held = _held_album(arr, url, item["foreign_id"], cached_only=resting or late)
            except ArrError as e:
                log.info("Popular albums: Lidarr didn't answer: %s", e)
                resting = True
                with _held_lock:
                    _lidarr_resting[url] = time.monotonic() + LIDARR_REST
            if held:
                # Lidarr may leave the artist out of an album: ListenBrainz's,
                # so the media-server check can match it.
                artist = held.get("artist") or {
                    "artistName": item.get("artist") or "",
                    "foreignArtistId": item.get("artist_id"),
                }
                row = album_row(held, artist)
                row["artist"] = row["artist"] or item.get("artist") or ""
                row["artist_id"] = row["artist_id"] or item.get("artist_id")
                if not row["poster"] and covers:
                    row["poster"] = musicbrainz.cover(item["foreign_id"])
            else:
                row = _popular_row(item, covers)
            # Lidarr can answer for an old id with the album's current one.
            if row["state"] == "available" or row["foreign_id"] in seen:
                continue
            seen.add(row["foreign_id"])
            out.append(row)
    return out


# --- what's asked for ---------------------------------------------------------------


def open_requests(db: Session, album_ids: list[str] | None = None) -> dict[str, list[MediaRequest]]:
    """Open music requests by album id."""
    stmt = select(MediaRequest).where(
        MediaRequest.kind == KIND_MUSIC, MediaRequest.status.in_(OPEN_STATUSES), MediaRequest.redo.is_(False)
    )
    if album_ids is not None:
        stmt = stmt.where(MediaRequest.foreign_id.in_(album_ids))
    out: dict[str, list[MediaRequest]] = {}
    for req in db.scalars(stmt.order_by(MediaRequest.id)):
        out.setdefault(req.foreign_id, []).append(req)
    return out


# --- reading ------------------------------------------------------------------------


def _with_files(arr, rows: list[dict], found: list[dict]) -> None:
    """Lidarr's lookup leaves out what's on disk: read it for the albums
    it has (a few)."""
    held = [f for f in found if f.get("id")][:MAX_HELD]
    for album in held:
        try:
            now = arr.held_album(album["foreignAlbumId"])
        except ArrError:
            continue
        if now:
            row = next(r for r in rows if r["foreign_id"] == album["foreignAlbumId"])
            fresh = album_row(now, album.get("artist"))
            row.update({k: fresh[k] for k in ("tracks_have", "tracks_total", "state", "on", "play")})


def search(db: Session, term: str) -> list[dict]:
    """Artists, then albums, matching the words."""
    with _lidarr(db) as (_cfg, arr):
        key = (search_cache.words(term), arr.url)
        artists = search_cache.fetch("music-artists", key, lambda: arr.find_artists(term))
        albums = search_cache.fetch("music-albums", key, lambda: arr.find_albums(term))
        rows = [artist_row(a) for a in artists[:MAX_ARTISTS]]
        found = albums[:MAX_ALBUMS]
        album_rows = [album_row(a) for a in found]
        _with_files(arr, album_rows, found)
    return rows + album_rows


def _artist(arr, mbid: str) -> dict:
    artist = arr.artist(mbid)
    if artist is None:
        raise CatalogProblem(tr("Lidarr doesn't know that artist."), 404)
    return artist


def _albums_of(db: Session, cfg: dict, arr, artist: dict) -> tuple[list[dict], str | None]:
    """The artist's albums, and a note when they couldn't all be read.
    Lidarr's library for its own artists; MusicBrainz for the rest, or, with
    MusicBrainz turned off, what Lidarr's album search finds by the
    artist's name (often only some of them)."""
    if artist.get("id"):
        return [album_row(a, artist) for a in arr.albums(artist["id"])], None
    types = allowed_types(arr.metadata_profile(cfg.get("metadata_profile_id")))
    if not musicbrainz.is_on(db):
        mbid = artist.get("foreignArtistId")
        found = [
            a
            for a in arr.find_albums(artist.get("artistName") or "")
            if (a.get("artist") or {}).get("foreignArtistId") == mbid
            and type_allowed(types, a.get("albumType"), [str(s) for s in a.get("secondaryTypes") or []])
        ]
        return [album_row(a, artist) for a in found], None
    try:
        groups = musicbrainz.release_groups(artist["foreignArtistId"])
    except musicbrainz.MusicBrainzError:
        return [], tr(
            "MusicBrainz didn't answer, so this artist's albums can't be listed right now. Try again in a few minutes."
        )
    kept = [g for g in groups if type_allowed(types, g["type"], g["secondary"])]
    titles = Counter(library.plain(g["title"]) for g in kept)
    rows = [_group_row(g, artist, titles[library.plain(g["title"])] > 1) for g in kept]
    return rows, None


def artist_page(db: Session, artist_id: str) -> dict:
    """An artist with their albums in groups (Albums, EPs, Singles, Live,
    Compilations, Other), newest first, each with where it stands."""
    mbid = check_id(artist_id)
    with _lidarr(db) as (cfg, arr):
        artist = _artist(arr, mbid)
        albums, note = _albums_of(db, cfg, arr, artist)
    albums.sort(key=lambda a: (a["date"] or "", a["title"].lower()), reverse=True)
    groups = [{"type": g, "albums": [a for a in albums if a["group"] == g]} for g in GROUPS]
    return artist_row(artist) | {
        "groups": [g for g in groups if g["albums"]],
        "album_count": len(albums),
        "missing": sum(a["state"] != "available" for a in albums),
        "note": note,
        # Where the albums came from, for the page's credit line.
        "source": "lidarr" if artist.get("id") or not musicbrainz.is_on(db) else "musicbrainz",
    }


def _album(arr, mbid: str) -> tuple[dict, dict | None]:
    """The album as looked up, and as Lidarr's library has it (or None)."""
    found = arr.album_lookup(mbid)
    if found is None:
        raise CatalogProblem(tr("Lidarr doesn't know that album."), 404)
    held = arr.held_album(mbid) if found.get("id") else None
    return found, held


def album_page(db: Session, album_id: str) -> dict:
    """An album with its tracks: from Lidarr when it has the album (with
    which are on disk), else from MusicBrainz."""
    mbid = check_id(album_id)
    note = None
    source = "lidarr"
    with _lidarr(db) as (_cfg, arr):
        found, held = _album(arr, mbid)
        row = album_row(held or found, found.get("artist"))
        if held:
            tracks = [
                {
                    "disc": int(t.get("mediumNumber") or 1),
                    "number": int(t.get("absoluteTrackNumber") or t.get("trackNumber") or 0) or None,
                    "title": t.get("title") or "",
                    "length": round(t["duration"] / 1000) if t.get("duration") else None,
                    "here": bool(t.get("hasFile")),
                }
                for t in arr.tracks(held["id"])
            ]
        elif not musicbrainz.is_on(db):
            tracks = []
            note = tr("The track list shows once Lidarr has this album.")
        else:
            source = "musicbrainz"
            try:
                tracks = [t | {"here": False} for t in musicbrainz.tracks(mbid)]
            except musicbrainz.MusicBrainzError:
                tracks = []
                note = tr("MusicBrainz didn't answer, so the tracks can't be listed right now.")
    if not row["tracks_total"]:
        row["tracks_total"] = len(tracks)
    return row | {"overview": found.get("overview") or None, "tracks": tracks, "note": note, "source": source}


# --- asking ---------------------------------------------------------------------------


def _fields(row: dict, new_albums: bool, releases: list[str] | None = None) -> dict:
    extra = {"releases": releases[:MAX_RELEASES]} if releases else {}
    return {
        "kind": KIND_MUSIC,
        "title": (row["title"] or "?")[:512],
        "year": row["year"],
        "poster": row["poster"],
        "provider": PROVIDER,
        "foreign_id": row["foreign_id"],
        "author": (row["artist"] or None) and row["artist"][:255],
        "details": json.dumps(
            {
                "artist_id": row["artist_id"],
                "type": row["type"],
                "secondary": row["secondary"],
                "new_albums": bool(new_albums),
            }
            | extra
        ),
    }


def request_fields(db: Session, album_id: str, new_albums: bool = False) -> dict:
    """What a new request for one album saves. Someone else's open request
    for it is joined instead (AlreadyAsked); an album with every track on
    the server, one a library has, or one Lidarr is already getting, can't
    be asked for. A library having it is said first, as for movies."""
    mbid = check_id(album_id)
    with _lidarr(db) as (_cfg, arr):
        found, held = _album(arr, mbid)
        row = album_row(held or found, found.get("artist"))
    if row["on"]:
        raise CatalogProblem(tr("{title} is already on {server}.", title=row["title"], server=row["on"]))
    asked = open_requests(db, [mbid]).get(mbid)
    if asked:
        title = asked[0].title
        raise AlreadyAsked(
            tr("{title} has already been requested.", title=title),
            asked[0],
            asked,
            yours=tr("{title} is already requested. It's on your My requests.", title=title),
        )
    if row["state"] == "available":
        raise CatalogProblem(tr("{title} is already on the server.", title=row["title"]))
    if row["state"] == "requested":
        raise CatalogProblem(tr("Lidarr is already getting {title}.", title=row["title"]))
    if not row["artist_id"]:
        raise CatalogProblem(tr("Lidarr didn't say whose album that is."), 502)
    return _fields(row, new_albums, release_ids(held or found))


def plan(db: Session, user: User, artist_id: str, album_ids: list[str] | None, new_albums: bool) -> dict:
    """Asking for an artist's albums at once: every one on its page
    (``album_ids`` None) or the ones picked. Albums on the server (or in a
    library), already yours or that Lidarr is already getting are skipped; ones someone else
    asked for are joined (the page shows the same: what's left to ask for).
    {"artist", "new": [fields], "join": [[requests]], "skipped": [titles]}."""
    mbid = check_id(artist_id)
    picked = None if album_ids is None else {check_id(a) for a in album_ids}
    with _lidarr(db) as (cfg, arr):
        artist = _artist(arr, mbid)
        albums, note = _albums_of(db, cfg, arr, artist)
    if note and not albums:
        raise CatalogProblem(note, 502)
    if picked is not None:
        unknown = picked - {a["foreign_id"] for a in albums}
        if unknown:
            raise CatalogProblem(
                tr("Those albums aren't by {artist}.", artist=artist.get("artistName") or "?"), 422
            )
        albums = [a for a in albums if a["foreign_id"] in picked]
    asked = open_requests(db, [a["foreign_id"] for a in albums])
    from . import followers

    mine = followers.mine_ids(db, user)
    out: dict = {"artist": artist_row(artist), "new": [], "join": [], "skipped": []}
    for album in albums:
        if album["state"] == "available":
            out["skipped"].append(album["title"])
            continue
        others = asked.get(album["foreign_id"]) or []
        if others:
            if {r.id for r in others} & mine:
                out["skipped"].append(album["title"])
            else:
                out["join"].append(others)
            continue
        if album["state"] == "requested":
            out["skipped"].append(album["title"])
            continue
        out["new"].append(_fields(album, new_albums))
    return out


# --- sending --------------------------------------------------------------------------


def send_many(db: Session, reqs: list[MediaRequest]) -> dict[int, dict | ArrError]:
    """Send albums to Lidarr, one call per artist (and server, folder,
    profile and tags). Each request's answer: Lidarr's artist, or the error."""
    answers: dict[int, dict | ArrError] = {}
    groups: dict[tuple, tuple[routing.Target, str, list[MediaRequest]]] = {}
    for req in reqs:
        # Popular albums ask Lidarr again about it.
        forget_held(req.foreign_id)
        artist_id = details(req).get("artist_id")
        if not artist_id:
            answers[req.id] = ArrError(say("This request doesn't say whose album it is."))
            continue
        goes = routing.target(db, req)
        if not config.is_ready(goes.cfg):
            answers[req.id] = ArrError(say("{name} isn't connected yet.", name="Lidarr"))
            continue
        key = (goes.cfg["id"], artist_id, goes.root_folder, goes.quality_profile_id, tuple(goes.tags))
        groups.setdefault(key, (goes, artist_id, []))[2].append(req)
    for goes, artist_id, todo in groups.values():
        cfg = goes.cfg
        try:
            with config.client("lidarr", cfg["url"], cfg["api_key"]) as arr:
                artist = arr.artist(artist_id)
                if artist is None:
                    raise ArrError(tr("Lidarr can't find that artist any more."))
                added = arr.add_albums(
                    artist,
                    [r.foreign_id for r in todo],
                    root_folder=goes.root_folder,
                    quality_profile_id=goes.quality_profile_id,
                    metadata_profile_id=cfg["metadata_profile_id"],
                    tags=goes.tags,
                    new_albums=any(details(r).get("new_albums") for r in todo),
                )
        except ArrError as e:
            for req in todo:
                answers[req.id] = e
            continue
        for req in todo:
            # Followed on the Lidarr it went to.
            req.server_id = cfg["id"]
            answers[req.id] = added if isinstance(added, dict) else {}
        log.info("%d album(s) sent to %s for artist %s", len(todo), cfg["name"], artist_id)
    return answers


def send(db: Session, req: MediaRequest) -> dict:
    answer = send_many(db, [req])[req.id]
    if isinstance(answer, ArrError):
        raise answer
    return answer
