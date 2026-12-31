"""What's in the media servers' libraries, and the links that open it.

- Plex, Jellyfin and Emby (the ones connected under Settings, Sign-in) are
  read every hour by the "Read media libraries" timer: every movie and show,
  with the TMDB, TVDB and IMDb numbers the server matched it to. Only those
  numbers and the server's own id for each title are kept, as a saved list
  per server (one JSON copy, so a restart doesn't lose it), and in memory.
- Each show's seasons are read too, with how many episodes of each the
  server has (Plex: its seasons; Jellyfin and Emby: their episodes that
  aren't missing). A movie a library has counts as on the server, and so
  does a season with episodes, even when Radarr or Sonarr don't have them
  (``have_movie``, ``show_seasons``). Each title's own type decides whether
  it's a movie or a show, so a library with both is read right.
- Music libraries are read too: every album, with the MusicBrainz ids
  the server matched it to and its artist's name and title. Plex gives an
  album its release id (one edition: ``mbid://`` in its Guid list) and an
  artist its artist id; Jellyfin and Emby give the release, the release
  group and the album artist. An album Lidarr asks about is found by its
  release group, then any of its releases, then its artist and title (for
  albums the server didn't match, with the years and track counts close),
  so an album a library has counts as on the server (``album_here``).
- A movie, show or album that's available and found in a library says
  where it lives ("On Plex") and gets a link that opens it there (``play``):
  app.plex.tv for Plex, the server's own web page for Jellyfin and Emby (at
  the address people open, when the admin typed one).
- Books, comics and games link to the apps they live in: Bookend (an
  address the admin types) and Arcadarr (an address the admin types, or else
  the one Requestarr uses).

A link is ``{"on": "plex", "name": "Plex", "verb": "play", "url": ...}``.
``verb`` is play, read, listen or open; the pages turn it into words.

Plex: Requestarr only saved which server was picked, not its address. The
address is the one the admin typed (Settings, Sign-in, Plex), or else the
first of the server's addresses at plex.tv that answers as that server,
nearby ones first; the one that worked is remembered.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from urllib.parse import quote, urlencode

import httpx
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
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
    MEDIA_EMBY,
    MEDIA_JELLYFIN,
    MEDIA_KINDS,
    MEDIA_NAMES,
    MEDIA_PLEX,
    SavedList,
    Setting,
    utcnow,
)
from ..saving import put_setting
from . import config as service_config
from . import jobs, media
from .media import MediaError
from .words import Words, now, say

log = logging.getLogger(__name__)

# The order a title found in more than one library is linked in.
ORDER = (MEDIA_PLEX, MEDIA_JELLYFIN, MEDIA_EMBY)
PAGE = 500
# Enough for any home library; a server answering more is cut off here.
MOST = 200_000
FIND_TIMEOUT = 5.0
# After something becomes available, the libraries are read again this
# much later: the media server needs a moment to add it.
SOON_SECONDS = 120
PLEX_WEB = "https://app.plex.tv/desktop/#!/server/{machine}/details?key={key}"
# Settings: the addresses people open for the apps books and games live in.
LINK_KEYS = {"arcadarr": "link_arcadarr_url", "bookend": "link_bookend_url"}
APP_NAMES = {"arcadarr": "Arcadarr", "bookend": "Bookend"}

_lock = threading.Lock()
# kind -> {"movie": {"tmdb": {id: ref}, "imdb": {...}}, "tv": {"tvdb": ..., "tmdb": ..., "imdb": ...},
#          "music": {"id": {MusicBrainz id: ref},
#                    "name": {"id:<artist>|<title>" or "name:<artist>|<title>": [[year, tracks, ref, has_id]]}},
#          "link": {...}, "count": {"movie": n, "tv": n, "music": n}, "at": unix time}
_maps: dict[str, dict] = {}
_loaded = False
# kind -> what went wrong on the last read (cleared when one works).
_errors: dict[str, Words | str] = {}
# The app addresses, read from the settings once (None until then).
_apps: dict[str, str | None] | None = None
_soon: threading.Timer | None = None


def _saved_key(kind: str) -> str:
    return f"media:{kind}"


# --- reading the libraries ---------------------------------------------------------

_GUID = re.compile(r"^(?:com\.plexapp\.agents\.)?(tmdb|themoviedb|tvdb|thetvdb|imdb)://([^?/]+)", re.I)
_SOURCE = {"themoviedb": "tmdb", "thetvdb": "tvdb"}


def plex_ids(guids: list[str]) -> dict[str, str]:
    """{"tmdb": "603", "imdb": "tt0133093"} from Plex's guids, new
    ("tmdb://603") or old ("com.plexapp.agents.themoviedb://603?lang=en")."""
    out: dict[str, str] = {}
    for g in guids:
        m = _GUID.match(str(g or ""))
        if m:
            source = m.group(1).lower()
            out.setdefault(_SOURCE.get(source, source), m.group(2))
    return out


def provider_ids(ids: dict | None) -> dict[str, str]:
    """{"tmdb": ..., "tvdb": ..., "imdb": ...} from Jellyfin's or Emby's
    ProviderIds."""
    out: dict[str, str] = {}
    for name, value in (ids or {}).items():
        key = str(name).lower()
        if key in ("tmdb", "tvdb", "imdb") and value:
            out[key] = str(value)
    return out


def _empty() -> dict:
    return {
        KIND_MOVIE: {"tmdb": {}, "imdb": {}},
        KIND_TV: {"tvdb": {}, "tmdb": {}, "imdb": {}},
        KIND_MUSIC: {"id": {}, "name": {}},
        "seasons": {},
    }


# --- music: albums by MusicBrainz id, or by artist and title ---------------------

_MBID_GUID = re.compile(r"^mbid://([^?/\s]+)", re.I)
# Brackets made only of these words (and numbers) just name an edition:
# "(Deluxe Edition)", "[2011 Remaster]", "(20th Anniversary Super Deluxe)".
# "(Taylor's Version)" or "(Blue Album)" name another album, so they stay.
_EDITION_WORDS = frozenset(
    "deluxe super edition remaster remastered expanded anniversary bonus track tracks version reissue"
    " explicit clean mono stereo special limited collector collectors s the digital".split()
)
_BRACKETS = re.compile(r"[(\[]([^)\]]*)[)\]]")
_NUMBER = re.compile(r"^\d+(?:st|nd|rd|th)?$")
# A name match: how many years apart two copies may be (a release in
# another country), and how far their track counts (within double).
YEARS_APART = 1


def plex_mbid(guids: list) -> str | None:
    """The MusicBrainz id in Plex's guids ("mbid://…"), or None."""
    for g in guids:
        m = _MBID_GUID.match(str(g or ""))
        if m:
            return m.group(1).lower()
    return None


def plain(text) -> str:
    """Words as compared: lower case, no accents or punctuation, "&" as
    "and"."""
    text = unicodedata.normalize("NFKD", str(text or "")).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c)).replace("&", " and ")
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def _edition_only(inside: str) -> bool:
    words = plain(inside).split()
    return bool(words) and all(w in _EDITION_WORDS or _NUMBER.match(w) for w in words)


def title_keys(title) -> set[str]:
    """A library album's title as compared: as it is, and without brackets
    that only name an edition."""
    text = str(title or "")
    bare = _BRACKETS.sub(lambda m: " " if _edition_only(m.group(1)) else m.group(0), text)
    out = {plain(text), plain(bare)}
    out.discard("")
    return out


def _artist_name(name) -> str:
    return re.sub(r"^the ", "", plain(name))


def _number(value) -> int | None:
    """A year or a count: 2006, "2006-09-24" or "12"; None when it isn't one."""
    text = str(value or "")[:4]
    return int(text) if text.isdigit() and int(text) > 0 else None


def _add_album(
    found: dict, ref: str, *, ids=(), artist_id=None, artist_name=None, title=None, year=None, tracks=None
) -> None:
    """An album of a library: its MusicBrainz ids (a release's or a release
    group's; the two never share an id), and its title under its artist (by
    the artist's MusicBrainz id when the server knows it, else by name) with
    its year and track count, for albums the server didn't match, and for
    albums looked up without their releases."""
    part = found[KIND_MUSIC]
    has_id = False
    for value in ids:
        if value:
            part["id"].setdefault(str(value).lower(), ref)
            has_id = True
    if artist_id:
        who = f"id:{str(artist_id).lower()}"
    else:
        name = _artist_name(artist_name)
        if not name:
            return
        who = f"name:{name}"
    entry = [_number(year), _number(tracks), ref, has_id]
    for key in title_keys(title):
        part["name"].setdefault(f"{who}|{key}", []).append(entry)


def _music_refs(part: dict) -> set[str]:
    out = set((part.get("id") or {}).values())
    for entries in (part.get("name") or {}).values():
        out |= {e[2] for e in entries if isinstance(e, list) and len(e) == 4}
    return out


def music_ids(ids: dict | None) -> dict[str, str]:
    """Jellyfin's or Emby's MusicBrainz ProviderIds of an album:
    {"release": ..., "group": ..., "artist": ...}."""
    names = {
        "musicbrainzalbum": "release",
        "musicbrainzreleasegroup": "group",
        "musicbrainzalbumartist": "artist",
    }
    out: dict[str, str] = {}
    for name, value in (ids or {}).items():
        key = names.get(str(name).lower())
        if key and value:
            out[key] = str(value).lower()
    return out


def _season_count(found: dict, show_ref: str, number, episodes) -> None:
    """A show's season and how many of its episodes the server has.
    Specials (season 0) aren't asked for, so they're left out."""
    try:
        n, count = int(number), int(episodes or 0)
    except (TypeError, ValueError):
        return
    if n < 1 or count < 1:
        return
    seasons = found["seasons"].setdefault(str(show_ref), {})
    seasons[str(n)] = seasons.get(str(n), 0) + count


def _add(found: dict, media_kind: str, ref: str, ids: dict[str, str]) -> None:
    for source, value in ids.items():
        if source in found[media_kind]:
            found[media_kind][source].setdefault(value, ref)


def _plex_http(url: str, token: str | None, timeout: float) -> httpx.Client:
    headers = {"Accept": "application/json", "X-Plex-Product": media.PRODUCT}
    if token:
        headers["X-Plex-Token"] = token
    return httpx.Client(
        base_url=url, headers=headers, timeout=timeout, transport=media.TRANSPORT, follow_redirects=False
    )


def plex_answers(url: str, machine: str) -> bool:
    """Whether the server at ``url`` says it's the one picked. Asked
    without the Plex token (any Plex server answers /identity to anyone),
    so a typo, an address that's now another Plex server, or something
    that isn't Plex never gets the token. The id isn't secret, so this
    doesn't stop a server built to lie: only a signed-in admin can type a
    new address (api/media.py), and addresses found here come from plex.tv."""
    try:
        with _plex_http(url, None, FIND_TIMEOUT) as http:
            r = http.get("/identity")
        data = r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return False
    box = data.get("MediaContainer") if isinstance(data, dict) else None
    return isinstance(box, dict) and box.get("machineIdentifier") == machine


def _plex_addresses(db: Session, token: str, machine: str) -> list[tuple[str, str]]:
    """The picked server's addresses at plex.tv, nearby ones first, each
    with the token for it."""
    r = media._plex(
        db, "GET", "/api/v2/resources", token=token, params={"includeHttps": 1, "includeRelay": 1}
    )
    if r.status_code != 200:
        raise MediaError(
            say("plex.tv said no ({status}) when asked where the Plex server is.", status=r.status_code)
        )
    data = media._json(r, "plex.tv")
    for d in data if isinstance(data, list) else []:
        if not isinstance(d, dict) or d.get("clientIdentifier") != machine:
            continue
        key = str(d.get("accessToken") or token)
        conns = [c for c in d.get("connections") or [] if isinstance(c, dict) and c.get("uri")]
        conns.sort(key=lambda c: (bool(c.get("relay")), not c.get("local"), c.get("protocol") != "https"))
        return [(str(c["uri"]).rstrip("/"), key) for c in conns]
    return []


def plex_server(db: Session) -> tuple[str, str, str]:
    """(address, token, machine id) of the picked Plex server."""
    cfg = media.get(db, MEDIA_PLEX)
    token, machine = cfg["token"], cfg["machine_id"]
    if not token or not machine:
        raise MediaError(say("Plex isn't set up."), 409)
    tried = [u for u in (cfg["url"], cfg["found_url"]) if u]
    for url in dict.fromkeys(tried):
        if plex_answers(url, machine):
            return url, token, machine
    if cfg["url"]:
        raise MediaError(say("The Plex server didn't answer at {url}. Check the address.", url=cfg["url"]))
    for url, key in _plex_addresses(db, token, machine):
        if plex_answers(url, machine):
            if url != cfg["found_url"]:
                media.save(db, MEDIA_PLEX, {"found_url": url})
            return url, key, machine
    raise MediaError(
        say("Couldn't reach the Plex server at any of its addresses. Type its address under Plex.")
    )


def _plex_get(http: httpx.Client, path: str, params: dict | None = None) -> dict:
    try:
        r = http.get(path, params=params)
    except httpx.HTTPError as e:
        raise MediaError(say("The Plex server stopped answering while its library was read.")) from e
    if r.status_code in (401, 403):
        raise MediaError(say("The Plex server no longer accepts the saved sign-in. Connect Plex again."), 409)
    if r.status_code != 200:
        raise MediaError(
            say("The Plex server said no ({status}) when its library was read.", status=r.status_code)
        )
    try:
        box = r.json().get("MediaContainer")
    except (ValueError, AttributeError) as e:
        raise MediaError(say("The Plex server sent back something unexpected.")) from e
    return box if isinstance(box, dict) else {}


PLEX_TYPES = {"movie": KIND_MOVIE, "show": KIND_TV}
# Plex's item types in a music section.
PLEX_ARTIST, PLEX_ALBUM = 8, 9


def _plex_pages(http: httpx.Client, key: str, params: dict):
    """Every item of a library section, a page at a time."""
    start = 0
    while start < MOST:
        box = _plex_get(
            http,
            f"/library/sections/{quote(key, safe='')}/all",
            params | {"X-Plex-Container-Start": start, "X-Plex-Container-Size": PAGE},
        )
        items = box.get("Metadata") or []
        yield from (i for i in items if isinstance(i, dict))
        start += len(items)
        if len(items) < PAGE:
            break


def _guids(item: dict) -> list:
    return [item.get("guid"), *(g.get("id") for g in item.get("Guid") or [] if isinstance(g, dict))]


def _read_plex_music(http: httpx.Client, key: str, found: dict) -> None:
    """A music section: its artists' MusicBrainz ids, then its albums.
    Plex's album id is a release's (one edition)."""
    artists: dict[str, str] = {}
    for artist in _plex_pages(http, key, {"type": PLEX_ARTIST, "includeGuids": 1}):
        mbid = plex_mbid(_guids(artist))
        if mbid and artist.get("ratingKey") is not None:
            artists[str(artist["ratingKey"])] = mbid
    for album in _plex_pages(http, key, {"type": PLEX_ALBUM, "includeGuids": 1}):
        if album.get("ratingKey") is None:
            continue
        _add_album(
            found,
            str(album["ratingKey"]),
            ids=[plex_mbid(_guids(album))],
            artist_id=artists.get(str(album.get("parentRatingKey"))),
            artist_name=album.get("parentTitle"),
            title=album.get("title"),
            year=album.get("year") or album.get("originallyAvailableAt"),
            tracks=album.get("leafCount"),
        )


def read_plex(db: Session) -> tuple[dict, dict]:
    """(what's in the library, what the links need)."""
    url, token, machine = plex_server(db)
    found = _empty()
    with _plex_http(url, token, media.TIMEOUT) as http:
        for section in _plex_get(http, "/library/sections").get("Directory") or []:
            if str(section.get("type")) == "artist" and section.get("key") is not None:
                try:
                    _read_plex_music(http, str(section["key"]), found)
                except MediaError as e:
                    # Movies and shows still count; the albums read last time stay.
                    log.warning("Plex music section %s couldn't be read: %s", section.get("title"), e)
                    found["music_failed"] = True
                continue
            section_kind = PLEX_TYPES.get(str(section.get("type")))
            if not section_kind or section.get("key") is None:
                continue
            key = str(section["key"])
            shows_here = section_kind == KIND_TV
            for item in _plex_pages(http, key, {"includeGuids": 1}):
                if item.get("ratingKey") is None:
                    continue
                # The title's own type first: a section can hold both.
                media_kind = PLEX_TYPES.get(str(item.get("type")), section_kind)
                shows_here = shows_here or media_kind == KIND_TV
                _add(found, media_kind, str(item["ratingKey"]), plex_ids(_guids(item)))
            if shows_here:
                # Its seasons (type 3), with the episodes Plex has of each.
                for season in _plex_pages(http, key, {"type": 3}):
                    if season.get("parentRatingKey") is not None:
                        _season_count(
                            found, season["parentRatingKey"], season.get("index"), season.get("leafCount")
                        )
    return found, {"machine": machine}


def read_server(db: Session, kind: str) -> tuple[dict, dict]:
    """Jellyfin's or Emby's library: every movie, show and album, read
    with the saved API key."""
    cfg = media.get(db, kind)
    found = _empty()
    with media.server_for(db, kind) as server:
        start = 0
        while start < MOST:
            path = "/Items?" + urlencode(
                {
                    "Recursive": "true",
                    "IncludeItemTypes": "Movie,Series,MusicAlbum",
                    "Fields": "ProviderIds",
                    "EnableImages": "false",
                    "EnableUserData": "false",
                    "StartIndex": start,
                    "Limit": PAGE,
                }
            )
            r = server._call("GET", path, token=server.api_key)
            if r.status_code in (401, 403):
                raise MediaError(say("{name} didn't accept the saved API key.", name=server.name), 409)
            if r.status_code != 200:
                raise MediaError(
                    say(
                        "{name} said no ({status}) when its library was read.",
                        name=server.name,
                        status=r.status_code,
                    )
                )
            try:
                items = r.json().get("Items") or []
            except (ValueError, AttributeError) as e:
                raise MediaError(say("{name} sent back something unexpected.", name=server.name)) from e
            for item in items:
                if not isinstance(item, dict) or not item.get("Id"):
                    continue
                media_kind = {"Movie": KIND_MOVIE, "Series": KIND_TV}.get(str(item.get("Type")))
                if media_kind:
                    _add(found, media_kind, str(item["Id"]), provider_ids(item.get("ProviderIds")))
                elif item.get("Type") == "MusicAlbum":
                    ids = music_ids(item.get("ProviderIds"))
                    _add_album(
                        found,
                        str(item["Id"]),
                        ids=[ids.get("release"), ids.get("group")],
                        artist_id=ids.get("artist"),
                        artist_name=item.get("AlbumArtist"),
                        title=item.get("Name"),
                        year=item.get("ProductionYear"),
                    )
            start += len(items)
            if len(items) < PAGE:
                break
        if found[KIND_TV]["tvdb"] or found[KIND_TV]["tmdb"] or found[KIND_TV]["imdb"]:
            _read_episodes(server, found)
    return found, {"base": (cfg["play_url"] or cfg["url"]).rstrip("/"), "server": cfg["server_id"]}


def _read_episodes(server, found: dict) -> None:
    """Jellyfin's or Emby's episodes that have a file (not the missing
    ones some servers list), counted per show and season."""
    start = 0
    while start < MOST:
        path = "/Items?" + urlencode(
            {
                "Recursive": "true",
                "IncludeItemTypes": "Episode",
                "IsMissing": "false",
                "EnableImages": "false",
                "EnableUserData": "false",
                "StartIndex": start,
                "Limit": PAGE,
            }
        )
        r = server._call("GET", path, token=server.api_key)
        if r.status_code != 200:
            raise MediaError(
                say(
                    "{name} said no ({status}) when its episodes were read.",
                    name=server.name,
                    status=r.status_code,
                )
            )
        try:
            items = r.json().get("Items") or []
        except (ValueError, AttributeError) as e:
            raise MediaError(say("{name} sent back something unexpected.", name=server.name)) from e
        for item in items:
            if isinstance(item, dict) and item.get("SeriesId") and item.get("LocationType") != "Virtual":
                _season_count(found, item["SeriesId"], item.get("ParentIndexNumber"), 1)
        start += len(items)
        if len(items) < PAGE:
            break


def _refs(part: dict) -> set[str]:
    out: set[str] = set()
    for refs in part.values():
        out |= set(refs.values())
    return out


def scan(db: Session, kind: str) -> dict:
    """Read one server's library and keep it. Raises MediaError (the old
    copy stays)."""
    try:
        found, link = read_plex(db) if kind == MEDIA_PLEX else read_server(db, kind)
    except MediaError as e:
        with _lock:
            _errors[kind] = getattr(e, "words", None) or str(e)
        raise
    if found.pop("music_failed", False):
        with _lock:
            old = (_maps.get(kind) or {}).get(KIND_MUSIC)
        if old:
            found[KIND_MUSIC] = old
    entry = found | {
        "link": link,
        "count": {
            KIND_MOVIE: len(_refs(found[KIND_MOVIE])),
            KIND_TV: len(_refs(found[KIND_TV])),
            KIND_MUSIC: len(_music_refs(found[KIND_MUSIC])),
        },
        "at": time.time(),
    }
    with _lock:
        _maps[kind] = entry
        _errors.pop(kind, None)
    _save(db, kind, entry)
    log.info(
        "%s library read: %s movies, %s shows, %s albums",
        MEDIA_NAMES[kind],
        entry["count"][KIND_MOVIE],
        entry["count"][KIND_TV],
        entry["count"][KIND_MUSIC],
    )
    return entry


def scan_all() -> int:
    """The timer: read every connected server's library. Servers no longer
    connected are forgotten. Returns how many were read."""
    _load()
    done, problems = 0, []
    with SessionLocal() as db:
        for kind in MEDIA_KINDS:
            if not media.ready(kind, media.get(db, kind)):
                forget(db, kind)
                continue
            try:
                scan(db, kind)
                done += 1
            except MediaError as e:
                problems.append(say("{name}: {why}", name=MEDIA_NAMES[kind], why=e.words))
    if problems:
        out = problems[0]
        for more in problems[1:]:
            out = say("{a} {b}", a=out, b=more)
        raise MediaError(out)
    return done


def soon() -> None:
    """Read the libraries again in a couple of minutes (once, however often
    it's asked meanwhile)."""
    global _soon
    if settings.library_seconds <= 0:
        return
    with _lock:
        if _soon is not None and _soon.is_alive():
            return
        _soon = threading.Timer(SOON_SECONDS, jobs.run_now, args=("library",))
        _soon.daemon = True
        _soon.start()


def forget(db: Session, kind: str) -> None:
    with _lock:
        had = _maps.pop(kind, None)
        _errors.pop(kind, None)
    row = db.get(SavedList, _saved_key(kind))
    if row is not None:
        db.delete(row)
        db.commit()
    if had:
        log.info("%s library forgotten (no longer connected)", MEDIA_NAMES[kind])


def _save(db: Session, kind: str, entry: dict) -> None:
    text = json.dumps(entry, separators=(",", ":"))
    row = db.get(SavedList, _saved_key(kind))
    if row is None:
        db.add(SavedList(key=_saved_key(kind), saved_at=utcnow(), data=text))
    else:
        row.saved_at, row.data = utcnow(), text
    db.commit()


def _load() -> None:
    """Read the saved copies once, after a restart."""
    global _loaded
    if _loaded:
        return
    try:
        with SessionLocal() as db:
            for kind in MEDIA_KINDS:
                row = db.get(SavedList, _saved_key(kind))
                if row is None or kind in _maps:
                    continue
                try:
                    entry = json.loads(row.data)
                except ValueError:
                    continue
                if isinstance(entry, dict) and KIND_MOVIE in entry and KIND_TV in entry:
                    with _lock:
                        _maps.setdefault(kind, entry)
    except Exception:
        log.exception("Couldn't read the saved media libraries")
        return
    _loaded = True


def clear() -> None:
    """Forget everything in memory (tests)."""
    global _loaded, _apps, _soon
    with _lock:
        _maps.clear()
        _errors.clear()
        _merged.clear()
        if _soon is not None:
            _soon.cancel()
            _soon = None
    _loaded = False
    _apps = None


def status() -> dict:
    """For Settings: each server's last read (movies, shows, albums, when)
    and what went wrong last. A copy saved before albums were read has
    none (None) until the next read."""
    _load()
    out = {}
    with _lock:
        for kind in MEDIA_KINDS:
            entry = _maps.get(kind)
            out[kind] = {
                "movies": entry["count"][KIND_MOVIE] if entry else None,
                "shows": entry["count"][KIND_TV] if entry else None,
                "albums": entry["count"].get(KIND_MUSIC) if entry else None,
                "read_at": entry["at"] if entry else None,
                "error": now(_errors[kind]) if _errors.get(kind) else None,
            }
    return out


# --- links -------------------------------------------------------------------------


def _media_url(kind: str, link: dict, ref: str) -> str | None:
    if kind == MEDIA_PLEX:
        machine = link.get("machine")
        if not machine:
            return None
        return PLEX_WEB.format(
            machine=quote(machine, safe=""), key=quote(f"/library/metadata/{ref}", safe="")
        )
    base, server = link.get("base"), link.get("server")
    if not base:
        return None
    query = urlencode({"id": ref, "serverId": server or ""})
    if kind == MEDIA_JELLYFIN:
        return f"{base}/web/#/details?{query}"
    return f"{base}/web/index.html#!/item?{query}"


def find(media_kind: str, *, tmdb_id=None, tvdb_id=None, imdb_id=None) -> dict | None:
    """Where a movie or show is, and the link that opens it, or None when
    no library has it."""
    _load()
    wanted = (("tvdb", tvdb_id), ("tmdb", tmdb_id), ("imdb", imdb_id))
    with _lock:
        for kind in ORDER:
            entry = _maps.get(kind)
            part = entry.get(media_kind) if entry else None
            if not part:
                continue
            for source, value in wanted:
                ref = part.get(source, {}).get(str(value)) if value else None
                if ref:
                    url = _media_url(kind, entry.get("link") or {}, ref)
                    if url:
                        return {"on": kind, "name": MEDIA_NAMES[kind], "verb": "play", "url": url}
    return None


def album_here(
    *,
    group_id=None,
    release_ids=(),
    artist_id=None,
    artist_name=None,
    title=None,
    year=None,
    tracks=None,
    by_name=True,
) -> tuple[str, str, str | None] | None:
    """(server, its id, the MusicBrainz id that matched) of a library that
    has this album, or None.
    - By MusicBrainz id first, on every server: the release group's, or any
      of its releases'.
    - Then, with ``by_name``, by artist and exact title (Plex first): the
      artist's id finds the albums filed under it; the name only finds those
      whose server didn't know the artist. The years must be within one of
      each other and the track counts within double, when both are known.
      Given ``release_ids`` (a Lidarr album lists all its releases), a
      library album with an id of its own can't match by name: its id
      would have matched, so it's another album.
    The id that matched is None for a match by name."""
    ids = [str(v).lower() for v in (group_id, *(release_ids or ())) if v]
    keys = []
    words = plain(title)
    if by_name and words:
        if artist_id:
            keys.append(f"id:{str(artist_id).lower()}|{words}")
        name = _artist_name(artist_name)
        if name:
            keys.append(f"name:{name}|{words}")
    strict = bool(release_ids)
    year, tracks = _number(year), _number(tracks)
    _load()
    with _lock:
        music = [(kind, (_maps.get(kind) or {}).get(KIND_MUSIC) or {}) for kind in ORDER]
        for kind, part in music:
            by_id = part.get("id") or {}
            for value in ids:
                if by_id.get(value):
                    return kind, by_id[value], value
        for kind, part in music:
            by_title = part.get("name") or {}
            for key in keys:
                entries = by_title.get(key)
                for entry in entries if isinstance(entries, list) else ():
                    if not isinstance(entry, list) or len(entry) != 4:
                        continue
                    their_year, their_tracks, ref, has_id = entry
                    if strict and has_id:
                        continue
                    if year and their_year and abs(year - their_year) > YEARS_APART:
                        continue
                    if tracks and their_tracks and (tracks > 2 * their_tracks or their_tracks > 2 * tracks):
                        continue
                    return kind, ref, None
    return None


def media_link(kind: str, ref: str) -> dict | None:
    """The link that opens an item of a media server ("Play on Plex")."""
    with _lock:
        link = (_maps.get(kind) or {}).get("link") or {}
    url = _media_url(kind, link, ref)
    return {"on": kind, "name": MEDIA_NAMES[kind], "verb": "play", "url": url} if url else None


def album_link(**album) -> dict | None:
    """Where an album is and the link that opens it, or None
    (``album_here``'s arguments)."""
    found = album_here(**album)
    return media_link(found[0], found[1]) if found else None


# --- what counts as on the server -------------------------------------------------

_merged: dict[str, tuple] = {}


def _stamp() -> tuple:
    return tuple((kind, (_maps.get(kind) or {}).get("at")) for kind in ORDER)


def movies_on_media() -> dict[int, str]:
    """{TMDB number: "plex"} for every movie a library has (Plex first,
    then Jellyfin, then Emby)."""
    _load()
    with _lock:
        stamp = _stamp()
        kept = _merged.get(KIND_MOVIE)
        if kept and kept[0] == stamp:
            return kept[1]
        out: dict[int, str] = {}
        for kind in reversed(ORDER):
            for value in ((_maps.get(kind) or {}).get(KIND_MOVIE) or {}).get("tmdb", {}):
                if str(value).isdigit():
                    out[int(value)] = kind
        _merged[KIND_MOVIE] = (stamp, out)
        return out


def _seasons_of(entry: dict, ref: str) -> dict[int, int]:
    return {
        int(n): int(c) for n, c in ((entry.get("seasons") or {}).get(ref) or {}).items() if str(n).isdigit()
    }


def _join(into: dict[int, int], more: dict[int, int]) -> None:
    for n, c in more.items():
        into[n] = max(into.get(n, 0), c)


def shows_on_media() -> dict[int, dict[int, int]]:
    """{TVDB number: {season: episodes}} for every show a library has
    episodes of, joined over the servers (the most episodes of each
    season)."""
    _load()
    with _lock:
        stamp = _stamp()
        kept = _merged.get(KIND_TV)
        if kept and kept[0] == stamp:
            return kept[1]
        out: dict[int, dict[int, int]] = {}
        for kind in ORDER:
            entry = _maps.get(kind) or {}
            for value, ref in ((entry.get(KIND_TV) or {}).get("tvdb") or {}).items():
                seasons = _seasons_of(entry, ref)
                if seasons and str(value).isdigit():
                    _join(out.setdefault(int(value), {}), seasons)
        _merged[KIND_TV] = (stamp, out)
        return out


def have_movie(*, tmdb_id=None, imdb_id=None) -> str | None:
    """Which library has this movie ("plex"), or None."""
    _load()
    with _lock:
        for kind in ORDER:
            part = (_maps.get(kind) or {}).get(KIND_MOVIE) or {}
            for source, value in (("tmdb", tmdb_id), ("imdb", imdb_id)):
                if value and part.get(source, {}).get(str(value)):
                    return kind
    return None


def show_seasons(*, tvdb_id=None, tmdb_id=None, imdb_id=None) -> dict[int, int]:
    """{season: episodes} the libraries have of this show (empty when
    none has it)."""
    _load()
    out: dict[int, int] = {}
    with _lock:
        for kind in ORDER:
            entry = _maps.get(kind) or {}
            part = entry.get(KIND_TV) or {}
            for source, value in (("tvdb", tvdb_id), ("tmdb", tmdb_id), ("imdb", imdb_id)):
                ref = part.get(source, {}).get(str(value)) if value else None
                if ref:
                    _join(out, _seasons_of(entry, ref))
                    break
    return out


def add_media_seasons(
    seasons: list[dict], media_seasons: dict[int, int], *, add_new: bool = False
) -> list[dict]:
    """Sonarr's seasons (number, have, episodes, complete) with what the
    libraries have: a season they have at least as many episodes of as
    Sonarr counts (any, when Sonarr doesn't say) is on the server, and
    says ``media``. With ``add_new``, seasons only a library has are added.
    The dicts given aren't changed."""
    by = {s["number"]: dict(s) for s in seasons}
    for n, count in media_seasons.items():
        s = by.get(n)
        if s is None:
            if add_new:
                by[n] = {
                    "number": n,
                    "monitored": False,
                    "episodes": None,
                    "have": count,
                    "complete": True,
                    "media": True,
                }
            continue
        if s.get("complete"):
            continue
        total = s.get("episodes")
        if count > s.get("have", 0):
            s["have"] = count
            if not total or count >= total:
                s["complete"] = True
                s["media"] = True
    return [by[n] for n in sorted(by)]


def plex_numbers() -> dict[str, dict[str, dict[str, str]]]:
    """The Plex library read last, the other way round: {"movie": {Plex's
    id: {"tmdb": "603", "imdb": ...}}, "tv": {...}} (services/watching.py)."""
    _load()
    with _lock:
        entry = _maps.get(MEDIA_PLEX) or {}
        out: dict[str, dict[str, dict[str, str]]] = {KIND_MOVIE: {}, KIND_TV: {}}
        for media_kind in (KIND_MOVIE, KIND_TV):
            for source, refs in (entry.get(media_kind) or {}).items():
                for value, ref in refs.items():
                    out[media_kind].setdefault(ref, {})[source] = value
    return out


def plex_ref(media_kind: str, *, tmdb_id=None, tvdb_id=None, imdb_id=None) -> str | None:
    """A movie's or show's Plex item number (its ratingKey), or None when
    Plex doesn't have it (or isn't read)."""
    _load()
    with _lock:
        entry = _maps.get(MEDIA_PLEX)
        part = entry.get(media_kind) if entry else None
        if not part:
            return None
        for source, value in (("tvdb", tvdb_id), ("tmdb", tmdb_id), ("imdb", imdb_id)):
            ref = part.get(source, {}).get(str(value)) if value else None
            if ref:
                return ref
    return None


def _app_urls() -> dict[str, str | None]:
    global _apps
    if _apps is None:
        try:
            with SessionLocal() as db:
                _apps = app_settings(db)
        except Exception:
            log.exception("Couldn't read the app addresses")
            return {"arcadarr": None, "bookend": None}
    return _apps


def typed_links(db: Session) -> dict[str, str | None]:
    """The app addresses the admin typed (Settings, Links)."""
    out: dict[str, str | None] = {}
    for app, key in LINK_KEYS.items():
        row = db.get(Setting, key)
        out[app] = row.value if row and row.value else None
    return out


def app_settings(db: Session) -> dict[str, str | None]:
    """The addresses people open: what the admin typed, or for Arcadarr the
    address Requestarr uses."""
    out = typed_links(db)
    if not out["arcadarr"]:
        out["arcadarr"] = service_config.get_config(db, "arcadarr")["url"]
    return out


def save_links(db: Session, values: dict[str, str | None]) -> None:
    global _apps
    for app, value in values.items():
        put_setting(db, LINK_KEYS[app], value or "")
    db.commit()
    _apps = None


def settings_changed() -> None:
    """An address changed: links are made again from the settings."""
    global _apps
    _apps = None


def _app_link(app: str, verb: str, path: str, params: dict) -> dict | None:
    base = _app_urls().get(app)
    if not base:
        return None
    query = urlencode({k: v for k, v in params.items() if v})
    return {
        "on": app,
        "name": APP_NAMES[app],
        "verb": verb,
        "url": f"{base.rstrip('/')}{path}" + (f"?{query}" if query else ""),
    }


def book_verb(formats: list[str]) -> str:
    """Listen for an audiobook alone, otherwise read."""
    return "listen" if formats and all(f == "audiobook" for f in formats) else "read"


def with_place(badge: dict | None, link: dict | None) -> dict | None:
    """The badge, saying which media server has it ("on": "Plex") when one
    does, so it reads "On Plex" instead of "Available"."""
    if badge and link and link.get("on") in MEDIA_NAMES and badge.get("stage") in ("available", "partial"):
        return {**badge, "on": link["name"]}
    return badge


def request_link(req, badge: dict | None) -> dict | None:
    """The link for a request that's (partly) there, or None."""
    if not badge or badge.get("stage") not in ("available", "partial"):
        return None
    thing = {
        "tmdb_id": req.tmdb_id,
        "tvdb_id": req.tvdb_id,
        "imdb_id": req.imdb_id,
        "title": req.title,
        "platform": req.platform,
    }
    if req.kind == KIND_MUSIC:
        # An album: its release group, its releases, artist (all kept in
        # services/music.py's details), title and year.
        try:
            details = json.loads(req.details or "{}")
        except ValueError:
            details = {}
        if not isinstance(details, dict):
            details = {}
        releases = details.get("releases")
        thing |= {
            "foreign_id": req.foreign_id,
            "release_ids": [str(r) for r in releases] if isinstance(releases, list) else [],
            "artist_id": details.get("artist_id"),
            "artist": req.author,
            "year": req.year,
        }
    if req.kind == KIND_PODCAST:
        from . import podcasts

        thing["item_id"] = podcasts.item_id(req)
    return link_for(req.kind, thing, formats=req.format_list)


def link_for(kind: str, thing: dict, *, formats: list[str] | None = None) -> dict | None:
    """The link for something that's there (a card or a request, as a
    dict with the usual keys)."""
    if kind in (KIND_MOVIE, KIND_TV):
        return find(
            kind, tmdb_id=thing.get("tmdb_id"), tvdb_id=thing.get("tvdb_id"), imdb_id=thing.get("imdb_id")
        )
    if kind == KIND_BOOK:
        return _app_link("bookend", book_verb(formats or []), "/search", {"q": thing.get("title")})
    if kind in (KIND_COMIC, KIND_MANGA, KIND_MAGAZINE):
        return _app_link("bookend", "read", "/search", {"q": thing.get("title")})
    if kind == KIND_PODCAST:
        # Bookend's page for an Audiobookshelf podcast is by its id there.
        item = thing.get("item_id")
        if isinstance(item, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", item):
            return _app_link("bookend", "listen", f"/podcasts/show/{item}", {})
        return _app_link("bookend", "listen", "/podcasts", {})
    if kind == KIND_GAME:
        return _app_link(
            "arcadarr", "open", "/games", {"platform": thing.get("platform"), "q": thing.get("title")}
        )
    if kind == KIND_MUSIC:
        return album_link(
            group_id=thing.get("foreign_id"),
            release_ids=thing.get("release_ids") or (),
            artist_id=thing.get("artist_id"),
            artist_name=thing.get("artist"),
            title=thing.get("title"),
            year=thing.get("year"),
        )
    return None
