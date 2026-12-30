"""Cast photos when TMDB has none.

The order: TMDB's photo; else the person's photo in that title's own Plex
item (matched by name, but only among that title's cast, and only for
titles on Plex); else the picture on the person's Wikidata entry, found by
their TMDB person number (Wikidata property P4985), never by name: many
people share a name. Wikidata's picture is a Wikimedia Commons file, whose
photographer and licence are kept so the person's page can credit them.

Answers are kept: a photo found for 30 days, none found for 7, a title's
Plex cast for a day. When Wikidata can't be reached it rests for 10
minutes, so pages don't wait on it.
"""

from __future__ import annotations

import html
import logging
import re
import threading
import time
import unicodedata
from datetime import timedelta

import httpx
from sqlalchemy.orm import Session

from .. import __version__
from ..models import KIND_MOVIE, Setting
from . import discover, library
from .media import MediaError

log = logging.getLogger(__name__)

FROM_TMDB, FROM_PLEX, FROM_WIKIMEDIA = "tmdb", "plex", "wikimedia"
BADGES_KEY = "photo_badges"
FOUND_FOR = timedelta(days=30).total_seconds()
NONE_FOR = timedelta(days=7).total_seconds()
ROLES_FOR = timedelta(days=1).total_seconds()
REST_FOR = 600.0
TIMEOUT = 5.0
# Wikidata and Commons take up to 50 at a time.
BATCH = 50
WIDTH = 400
WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
# Wikimedia asks every client to say what it is.
HEADERS = {"User-Agent": f"Requestarr/{__version__} (https://requestarr.app)", "Accept": "application/json"}
TMDB_PROPERTY = "P4985"
IMAGE_PROPERTY = "P18"

# Tests swap in fakes here.
TRANSPORT: httpx.BaseTransport | None = None

_lock = threading.Lock()
_kept: dict[str, tuple[float, object]] = {}
_resting_until = 0.0


class WikiError(Exception):
    """Wikidata or Commons didn't answer as expected."""


# --- the admin's switch ------------------------------------------------------------


def badges_on(db: Session) -> bool:
    """Whether photos show a small badge saying where they came from."""
    row = db.get(Setting, BADGES_KEY)
    return row is None or row.value != "0"


def set_badges(db: Session, on: bool) -> None:
    row = db.get(Setting, BADGES_KEY)
    value = "1" if on else "0"
    if row is None:
        db.add(Setting(key=BADGES_KEY, value=value))
    else:
        row.value = value
    db.commit()


# --- kept answers ---------------------------------------------------------------------


def _get(key: str, ttl_of) -> object | None:
    """A kept answer still fresh (``ttl_of(data)`` seconds), or None."""
    with _lock:
        hit = _kept.get(key)
    if hit is None:
        hit = discover._load(key)
        if hit is not None:
            with _lock:
                _kept[key] = hit
    if hit is None or time.time() - hit[0] >= ttl_of(hit[1]):
        return None
    return hit[1]


def _put(key: str, data: object) -> None:
    with _lock:
        if len(_kept) > 5000:
            _kept.clear()
        _kept[key] = (time.time(), data)
    discover._save(key, data)


def _person_key(person_id: int) -> str:
    return f"photo:{person_id}"


def _person_ttl(entry: object) -> float:
    return FOUND_FOR if isinstance(entry, dict) and entry.get("photo") else NONE_FOR


def clear() -> None:
    """Forget everything kept (tests)."""
    global _resting_until
    with _lock:
        _kept.clear()
        _resting_until = 0.0


# --- Plex --------------------------------------------------------------------------


def _name(name: str) -> str:
    """A name for matching: no accents, case, dots or extra spaces."""
    plain = unicodedata.normalize("NFKD", name or "")
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    plain = re.sub(r"[.\u2019'`]", "", plain.casefold())
    return " ".join(re.sub(r"[^\w]+", " ", plain).split())


def _plex_cast(db: Session, item: dict) -> dict[str, str]:
    """{matching name: photo address} from the title's Plex item. Only
    photos at a public https address are used, so no Plex key ever goes
    to a browser."""
    ref = library.plex_ref(
        item.get("kind") or KIND_MOVIE,
        tmdb_id=item.get("tmdb_id"),
        tvdb_id=item.get("tvdb_id"),
        imdb_id=item.get("imdb_id"),
    )
    if not ref:
        return {}
    key = f"plexcast:{ref}"
    kept = _get(key, lambda _: ROLES_FOR)
    if isinstance(kept, dict):
        return kept
    try:
        url, token, _machine = library.plex_server(db)
        with library._plex_http(url, token, TIMEOUT) as http:
            box = library._plex_get(http, f"/library/metadata/{ref}")
    except MediaError as e:
        log.info("Cast photos: Plex couldn't be asked about item %s: %s", ref, e)
        return {}
    meta = (box.get("Metadata") or [{}])[0]
    found: dict[str, str] = {}
    for role in meta.get("Role") or [] if isinstance(meta, dict) else []:
        if not isinstance(role, dict):
            continue
        thumb = str(role.get("thumb") or "")
        name = _name(str(role.get("tag") or ""))
        if name and thumb.startswith("https://") and name not in found:
            found[name] = thumb
    _put(key, found)
    return found


# --- Wikidata and Commons ------------------------------------------------------------


def _ask(http: httpx.Client, url: str, params: dict) -> dict:
    try:
        r = http.get(url, params={**params, "format": "json"})
    except httpx.HTTPError as e:
        raise WikiError(f"{url} didn't answer") from e
    if r.status_code != 200:
        raise WikiError(f"{url} said {r.status_code}")
    try:
        data = r.json()
    except ValueError as e:
        raise WikiError(f"{url} sent something unexpected") from e
    if not isinstance(data, dict) or "error" in data:
        raise WikiError(f"{url} said no")
    return data


def _claims(entity: dict, prop: str) -> list[str]:
    out = []
    for c in (entity.get("claims") or {}).get(prop) or []:
        value = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(value, str) and c.get("rank") != "deprecated":
            out.append(value)
    return out


def _plain(text: str | None) -> str:
    """Commons' credit is HTML: just its words."""
    words = re.sub(r"<[^>]+>", " ", text or "")
    return " ".join(html.unescape(words).split())


def _files(http: httpx.Client, ids: list[int]) -> dict[int, str]:
    """{TMDB person number: Commons file name} for those Wikidata has a
    picture of. A number two entries claim is left out."""
    query = "|".join(f"haswbstatement:{TMDB_PROPERTY}={i}" for i in ids)
    hits = _ask(
        http,
        WIKIDATA,
        {"action": "query", "list": "search", "srsearch": query, "srlimit": BATCH, "srprop": ""},
    )
    qids = [
        h["title"]
        for h in (hits.get("query") or {}).get("search") or []
        if str(h.get("title", "")).startswith("Q")
    ]
    if not qids:
        return {}
    data = _ask(http, WIKIDATA, {"action": "wbgetentities", "ids": "|".join(qids), "props": "claims"})
    wanted = {str(i) for i in ids}
    claimed: dict[str, list[str]] = {}
    for entity in (data.get("entities") or {}).values():
        if not isinstance(entity, dict):
            continue
        pictures = _claims(entity, IMAGE_PROPERTY)
        for tmdb_id in set(_claims(entity, TMDB_PROPERTY)) & wanted:
            claimed.setdefault(tmdb_id, []).append(pictures[0] if pictures else "")
    return {int(t): files[0] for t, files in claimed.items() if len(files) == 1 and files[0]}


def _pictures(http: httpx.Client, files: list[str]) -> dict[str, dict]:
    """{file name: photo with its credit} from Commons."""
    data = _ask(
        http,
        COMMONS,
        {
            "action": "query",
            "titles": "|".join(f"File:{f}" for f in files),
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "iiurlwidth": WIDTH,
            "iiextmetadatafilter": "Artist|LicenseShortName|LicenseUrl",
        },
    )
    query = data.get("query") or {}
    # Commons answers with its own spelling of each name (underscores,
    # first letter); this leads back to the name asked.
    asked = {f"File:{f}": f for f in files}
    for n in query.get("normalized") or []:
        if n.get("from") in asked:
            asked[n["to"]] = asked[n["from"]]
    out: dict[str, dict] = {}
    for page in (query.get("pages") or {}).values():
        info = (page.get("imageinfo") or [{}])[0] if isinstance(page, dict) else {}
        name = asked.get(page.get("title")) if isinstance(page, dict) else None
        thumb = str(info.get("thumburl") or info.get("url") or "").split("?", 1)[0]
        if not name or not thumb.startswith("https://"):
            continue
        meta = info.get("extmetadata") or {}
        out[name] = {
            "photo": thumb,
            "from": FROM_WIKIMEDIA,
            "credit": {
                "by": _plain((meta.get("Artist") or {}).get("value")) or "Unknown",
                "license": _plain((meta.get("LicenseShortName") or {}).get("value")) or None,
                "license_url": (meta.get("LicenseUrl") or {}).get("value") or None,
                "url": info.get("descriptionurl") or None,
            },
        }
    return out


def _wikimedia(ids: list[int]) -> dict[int, dict | None]:
    """{person: photo with credit, or None when Wikidata has none}. Raises
    WikiError when it can't be asked."""
    out: dict[int, dict | None] = {}
    with httpx.Client(headers=HEADERS, timeout=TIMEOUT, transport=TRANSPORT, follow_redirects=True) as http:
        for start in range(0, len(ids), BATCH):
            part = ids[start : start + BATCH]
            files = _files(http, part)
            pictures = _pictures(http, sorted(set(files.values()))) if files else {}
            for i in part:
                out[i] = pictures.get(files.get(i, ""))
    return out


def _from_wikimedia(ids: list[int]) -> dict[int, dict | None] | None:
    """Wikimedia's answers, kept; None while it's resting after a failure."""
    global _resting_until
    if not ids or time.time() < _resting_until:
        return None
    try:
        found = _wikimedia(ids)
    except WikiError as e:
        log.info("Cast photos: Wikimedia couldn't be asked: %s", e)
        with _lock:
            _resting_until = time.time() + REST_FOR
        return None
    for i, entry in found.items():
        _put(_person_key(i), entry or {"photo": None})
    return found


# --- what pages use ------------------------------------------------------------------


def fill_cast(db: Session, item: dict) -> None:
    """Give a title page's cast the photos TMDB lacks, and say where each
    photo came from. Changes ``item``: give it a copy of a kept page."""
    cast = item.get("cast") or []
    item["photo_badges"] = badges_on(db)
    for c in cast:
        c["photo_from"] = FROM_TMDB if c.get("photo") else None
    missing = [c for c in cast if not c.get("photo") and c.get("id")]
    if not missing:
        return
    plex = _plex_cast(db, item)
    unknown: list[dict] = []
    for c in missing:
        thumb = plex.get(_name(c.get("name") or ""))
        if thumb:
            c["photo"], c["photo_from"] = thumb, FROM_PLEX
            if not (_get(_person_key(c["id"]), _person_ttl) or {}).get("photo"):
                _put(_person_key(c["id"]), {"photo": thumb, "from": FROM_PLEX})
            continue
        kept = _get(_person_key(c["id"]), _person_ttl)
        if isinstance(kept, dict):
            if kept.get("photo"):
                c["photo"], c["photo_from"] = kept["photo"], kept.get("from")
        else:
            unknown.append(c)
    found = _from_wikimedia([c["id"] for c in unknown]) or {}
    for c in unknown:
        entry = found.get(c["id"])
        if entry:
            c["photo"], c["photo_from"] = entry["photo"], entry["from"]


def fill_person(db: Session, page: dict) -> None:
    """A person page's photo when TMDB has none, with the credit a Commons
    photo needs. Changes ``page``: give it a copy of a kept page."""
    page["photo_badges"] = badges_on(db)
    page["photo_credit"] = None
    if page.get("photo"):
        page["photo_from"] = FROM_TMDB
        return
    page["photo_from"] = None
    person_id = page.get("id")
    if not person_id:
        return
    kept = _get(_person_key(person_id), _person_ttl)
    if not isinstance(kept, dict):
        kept = ((_from_wikimedia([person_id]) or {}).get(person_id)) or {}
    if kept.get("photo"):
        page["photo"], page["photo_from"] = kept["photo"], kept.get("from")
        page["photo_credit"] = kept.get("credit")
