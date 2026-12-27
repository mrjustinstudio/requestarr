"""Talking to Radarr and Sonarr (API v3): look titles up, see what's already
in the library, add what was requested and start the search.

Searching goes through Radarr's and Sonarr's own lookup, so it needs no
extra key. The API key only travels in the X-Api-Key header and never
appears in errors or logs.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

log = logging.getLogger(__name__)

TIMEOUT = 20.0
# Reading a whole library (thousands of shows, with statistics) takes Sonarr
# seconds to minutes (1-2 minutes on a large library); only background
# work does it.
LIBRARY_TIMEOUT = 300.0
# Bindarr asks Hardcover (or Google Books, then Open Library) for an author.
AUTHOR_TIMEOUT = 60.0
# Bindarr may wait its turn at Hardcover before it answers.
SERIES_TIMEOUT = 30.0
# A comic page can take Bindarr a few ComicVine calls the first time.
COMIC_TIMEOUT = 60.0
# An interactive release search asks every indexer; Radarr and Sonarr give
# each about a minute.
RELEASE_TIMEOUT = 150.0


class ArrError(Exception):
    """Something went wrong talking to Radarr, Sonarr, Bindarr or Arcadarr.
    The message is safe to show an admin (no key, no full response).
    ``status`` is the HTTP status when the app answered with an error."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class ArrUnreachable(ArrError):
    """No answer at all (refused, timed out): trying again right away for
    another title won't help."""


class ArrClient:
    name = "arr"
    api_path = "/api/v3"
    library_path = ""  # the whole library: /movie or /series
    id_field = ""  # what library() is keyed by: tmdbId or tvdbId

    def __init__(self, url: str, api_key: str, *, transport: httpx.BaseTransport | None = None):
        if not url or not api_key:
            raise ArrError(f"{self.name.title()} isn't connected yet.")
        self.url = url.rstrip("/")
        self._http = httpx.Client(
            base_url=f"{self.url}{self.api_path}",
            headers={"X-Api-Key": api_key, "Accept": "application/json"},
            timeout=TIMEOUT,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _call(self, method: str, path: str, *, params=None, json=None, timeout=None) -> Any:
        extra = {"timeout": timeout} if timeout else {}
        try:
            r = self._http.request(method, path, params=params, json=json, **extra)
        except httpx.TimeoutException as e:
            raise ArrUnreachable(f"{self.name.title()} didn't answer in time.") from e
        except httpx.HTTPError as e:
            # The address goes to the log only: this message can reach the
            # person who asked.
            log.warning("Can't reach %s at %s (%s)", self.name.title(), self.url, e.__class__.__name__)
            raise ArrUnreachable(f"Can't reach {self.name.title()}.") from e
        if r.status_code == 401:
            raise ArrError(f"{self.name.title()} turned down the API key.", 401)
        if r.status_code >= 400:
            raise ArrError(f"{self.name.title()} answered {r.status_code}{_why(r)}.", r.status_code)
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError as e:
            raise ArrError(
                f"{self.name.title()} sent something that isn't JSON (is the address right?)."
            ) from e

    def get(self, path: str, **params) -> Any:
        return self._call("GET", path, params=params or None)

    def library(self) -> dict[int, dict]:
        """Everything in the library by TMDB (Radarr) or TVDB (Sonarr) id,
        read once. For background work that checks many at a time: one
        whole list is far quicker than asking about each."""
        rows = self._call("GET", self.library_path, timeout=LIBRARY_TIMEOUT) or []
        return {r[self.id_field]: r for r in rows if isinstance(r, dict) and r.get(self.id_field)}

    def post(self, path: str, body: dict) -> Any:
        return self._call("POST", path, json=body)

    def put(self, path: str, body: dict) -> Any:
        return self._call("PUT", path, json=body)

    def patch(self, path: str, body: dict) -> Any:
        return self._call("PATCH", path, json=body)

    # --- shared ---------------------------------------------------------------

    def status(self) -> dict:
        data = self.get("/system/status")
        if not isinstance(data, dict) or "version" not in data:
            raise ArrError(f"That doesn't look like {self.name.title()}.")
        return data

    def root_folders(self) -> list[dict]:
        return [{"path": f["path"], "free_space": f.get("freeSpace")} for f in self.get("/rootfolder") or []]

    def quality_profiles(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"]} for p in self.get("/qualityprofile") or []]

    def options(self) -> dict:
        """What an admin picks from when connecting: version, folders, profiles."""
        st = self.status()
        app = (st.get("appName") or "").lower()
        if app and app != self.name:
            raise ArrError(f"That address is {st.get('appName')}, not {self.name.title()}.")
        return {
            "version": st["version"],
            "root_folders": self.root_folders(),
            "quality_profiles": self.quality_profiles(),
        }

    def command(self, name: str, **body) -> None:
        self.post("/command", {"name": name, **body})

    # --- replacing a bad copy (problem reports) ---------------------------------

    def releases(self, **params) -> list[dict]:
        """An interactive search: every release the indexers have, with the
        app's own verdict on each. Slow: it asks every indexer."""
        rows = self._call("GET", "/release", params=params, timeout=RELEASE_TIMEOUT) or []
        return [r for r in rows if isinstance(r, dict) and r.get("guid")]

    def grab(self, guid: str, indexer_id: int) -> None:
        """Download one release from the last interactive search."""
        self._call("POST", "/release", json={"guid": guid, "indexerId": indexer_id}, timeout=RELEASE_TIMEOUT)

    def mark_failed(self, history_id: int) -> None:
        """Mark a grab failed, which puts its release on the blocklist."""
        self.post(f"/history/failed/{int(history_id)}", {})

    def delete(self, path: str) -> None:
        self._call("DELETE", path)


def _why(r: httpx.Response) -> str:
    try:
        data = r.json()
    except ValueError:
        return ""
    msgs = []
    if isinstance(data, list):
        msgs = [str(d.get("errorMessage")) for d in data if isinstance(d, dict) and d.get("errorMessage")]
    elif isinstance(data, dict) and data.get("message"):
        msgs = [str(data["message"])]
    elif isinstance(data, dict) and isinstance(data.get("detail"), str):
        # Bindarr and Arcadarr are FastAPI apps.
        msgs = [data["detail"]]
    return f": {'; '.join(msgs)[:200]}" if msgs else ""


def _poster(item: dict) -> str | None:
    for img in item.get("images") or []:
        if img.get("coverType") == "poster":
            return img.get("remoteUrl") or img.get("url")
    return item.get("remotePoster")


class Radarr(ArrClient):
    name = "radarr"
    library_path = "/movie"
    id_field = "tmdbId"

    def lookup(self, term: str) -> list[dict]:
        return self.get("/movie/lookup", term=term) or []

    def lookup_tmdb(self, tmdb_id: int) -> dict:
        data = self.get("/movie/lookup/tmdb", tmdbId=tmdb_id)
        if not data:
            raise ArrError(f"Radarr couldn't find TMDB id {tmdb_id}.")
        return data

    def in_library(self, tmdb_id: int) -> dict | None:
        found = self.get("/movie", tmdbId=tmdb_id) or []
        return found[0] if found else None

    def add(
        self, movie: dict, *, root_folder: str, quality_profile_id: int, minimum_availability: str
    ) -> dict:
        """Add a looked-up movie and search for it, or, if it's already in
        Radarr without a file, monitor it and search again."""
        existing = self.in_library(movie["tmdbId"])
        if existing:
            if not existing.get("monitored"):
                existing["monitored"] = True
                existing = self.put(f"/movie/{existing['id']}", existing) or existing
            if not existing.get("hasFile"):
                self.command("MoviesSearch", movieIds=[existing["id"]])
            return existing
        body = {
            "title": movie["title"],
            "year": movie.get("year"),
            "tmdbId": movie["tmdbId"],
            "titleSlug": movie.get("titleSlug"),
            "images": movie.get("images") or [],
            "qualityProfileId": quality_profile_id,
            "rootFolderPath": root_folder,
            "minimumAvailability": minimum_availability,
            "monitored": True,
            "addOptions": {"searchForMovie": True},
        }
        return self.post("/movie", body)


class Sonarr(ArrClient):
    name = "sonarr"
    library_path = "/series"
    id_field = "tvdbId"

    def lookup(self, term: str) -> list[dict]:
        return self.get("/series/lookup", term=term) or []

    def lookup_tvdb(self, tvdb_id: int) -> dict:
        found = self.get("/series/lookup", term=f"tvdb:{tvdb_id}") or []
        if not found:
            raise ArrError(f"Sonarr couldn't find TVDB id {tvdb_id}.")
        return found[0]

    def in_library(self, tvdb_id: int) -> dict | None:
        """The show as Sonarr has it (with season statistics), or None.

        Not /series?tvdbId=: Sonarr works out statistics for every show
        before filtering, which took 21 s on a 1,000-show library. A lookup
        answers with the library's own show (its id set) when it's there,
        then /series/{id} gives that one show's statistics."""
        found = self.get("/series/lookup", term=f"tvdb:{tvdb_id}") or []
        for hit in found:
            if hit.get("tvdbId") == tvdb_id and hit.get("id"):
                return self.get(f"/series/{hit['id']}")
        return None

    def add(
        self,
        series: dict,
        seasons: list[int],
        *,
        root_folder: str,
        quality_profile_id: int,
        anime_root_folder: str | None = None,
        anime_quality_profile_id: int | None = None,
    ) -> dict:
        """Add a looked-up show watching only the requested seasons and search
        for them; for a show already in Sonarr, watch those seasons too.
        Anime goes to its own folder and profile when those are set."""
        wanted = set(seasons)
        existing = self.in_library(series["tvdbId"])
        if existing:
            changed = False
            for s in existing.get("seasons") or []:
                if s["seasonNumber"] in wanted and not s.get("monitored"):
                    s["monitored"] = True
                    changed = True
            if not existing.get("monitored"):
                existing["monitored"] = True
                changed = True
            if changed:
                existing = self.put(f"/series/{existing['id']}", existing) or existing
            for n in sorted(wanted):
                self.command("SeasonSearch", seriesId=existing["id"], seasonNumber=n)
            return existing
        anime = is_anime(series)
        if anime and anime_root_folder and anime_quality_profile_id:
            root_folder, quality_profile_id = anime_root_folder, anime_quality_profile_id
        body = {
            "title": series["title"],
            "year": series.get("year"),
            "tvdbId": series["tvdbId"],
            "titleSlug": series.get("titleSlug"),
            "images": series.get("images") or [],
            "qualityProfileId": quality_profile_id,
            "rootFolderPath": root_folder,
            "seriesType": "anime" if anime else "standard",
            "seasonFolder": True,
            "monitored": True,
            "seasons": [
                {"seasonNumber": s["seasonNumber"], "monitored": s["seasonNumber"] in wanted}
                for s in series.get("seasons") or []
            ],
            "addOptions": {"ignoreEpisodesWithFiles": True, "searchForMissingEpisodes": True},
        }
        return self.post("/series", body)


def is_anime(series: dict) -> bool:
    """Sonarr's own type, or TVDB's "Anime" genre on a lookup."""
    if series.get("seriesType") == "anime":
        return True
    return any(str(g).lower() == "anime" for g in series.get("genres") or [])


def movie_result(item: dict) -> dict:
    """The parts of a Radarr lookup result Requestarr shows."""
    return {
        "kind": "movie",
        "title": item.get("title") or "",
        "year": item.get("year") or None,
        "tmdb_id": item.get("tmdbId"),
        "imdb_id": item.get("imdbId") or None,
        "overview": (item.get("overview") or "")[:600],
        "poster": _poster(item),
        "in_library": bool(item.get("id")),
        "has_file": bool(item.get("hasFile")),
    }


def series_result(item: dict) -> dict:
    seasons = []
    for s in item.get("seasons") or []:
        n = s.get("seasonNumber")
        if n is None or n == 0:  # specials aren't requested
            continue
        stats = s.get("statistics") or {}
        seasons.append(
            {
                "number": n,
                "monitored": bool(s.get("monitored")) if item.get("id") else False,
                "episodes": stats.get("totalEpisodeCount"),
                "have": stats.get("episodeFileCount", 0) if item.get("id") else 0,
                "complete": bool(item.get("id")) and stats.get("percentOfEpisodes", 0) >= 100,
            }
        )
    return {
        "kind": "tv",
        "title": item.get("title") or "",
        "year": item.get("year") or None,
        "tvdb_id": item.get("tvdbId"),
        "tmdb_id": item.get("tmdbId") or None,  # for its title page
        "imdb_id": item.get("imdbId") or None,
        "overview": (item.get("overview") or "")[:600],
        "poster": _poster(item),
        "in_library": bool(item.get("id")),
        "seasons": seasons,
    }


# --- Bindarr (books) and Arcadarr (games) ---------------------------------------
#
# Both are FastAPI apps under /api with the same X-Api-Key header. Each
# picks its own folders and quality per format or platform, so connecting
# one only needs the address and key.

BOOK_FORMATS = ("ebook", "audiobook")
# Arcadarr game states that mean "already on its way".
GAME_ACTIVE = ("wanted", "grabbing", "downloading", "importing")


class Bindarr(ArrClient):
    name = "bindarr"
    api_path = "/api"

    def status(self) -> dict:
        # Bindarr answers this one without a key; other apps want one or
        # don't have it.
        try:
            data = self.get("/system/status")
        except ArrError as e:
            if e.status in (401, 404):
                raise ArrError("That doesn't look like Bindarr.") from e
            raise
        if not isinstance(data, dict) or data.get("app") != "bindarr":
            raise ArrError("That doesn't look like Bindarr.")
        return data

    def options(self) -> dict:
        st = self.status()
        # /system/status answers without a key; this one checks it.
        self.get("/wanted", limit=1)
        return {"version": st.get("version"), "root_folders": [], "quality_profiles": []}

    def search(self, term: str) -> list[dict]:
        data = self.get("/search", q=term, format="ebook", with_library="true") or {}
        return [r for r in data.get("results") or [] if r.get("provider") and r.get("foreign_id")]

    def lookup(self, provider: str, foreign_id: str) -> dict:
        """{"candidate": ..., "library": ... or None}"""
        data = self.get("/search/lookup", provider=provider, foreign_id=foreign_id)
        if not isinstance(data, dict) or not data.get("candidate"):
            raise ArrError("Bindarr couldn't find that book.")
        return data

    def match(self, items: list[dict]) -> list[dict | None]:
        """The library's copy of each book (or None), in order. An older
        Bindarr without this answers 404: then nothing is known."""
        try:
            data = self.post("/search/match", {"items": items[:100]}) or {}
        except ArrError as e:
            if e.status == 404:
                return [None] * len(items)
            raise
        found = data.get("results") or []
        return [(found[i] if i < len(found) else None) for i in range(len(items))]

    def author(self, name: str) -> dict:
        """Every book by an author, each with its series when Bindarr's
        source knows it: {"provider", "author" (or None), "results"}. Slow
        sources get longer than other calls."""
        try:
            data = self._call("GET", "/search/author", params={"name": name}, timeout=AUTHOR_TIMEOUT)
        except ArrError as e:
            if e.status == 404:
                raise ArrError("Bindarr needs an update to show author pages.", 404) from e
            raise
        if not isinstance(data, dict):
            raise ArrError("Bindarr gave an unexpected answer.")
        author = data.get("author")
        return {
            "provider": data.get("provider") if isinstance(data.get("provider"), str) else None,
            "author": author if isinstance(author, dict) else None,
            "results": [
                r
                for r in data.get("results") or []
                if isinstance(r, dict) and r.get("provider") and r.get("foreign_id") and r.get("title")
            ],
        }

    def find_series(self, term: str) -> list[dict]:
        """The series a book search is about, best first. An older Bindarr
        answers 404: then there are none."""
        try:
            data = self._call("GET", "/search/series", params={"q": term}, timeout=SERIES_TIMEOUT)
        except ArrError as e:
            if e.status == 404:
                return []
            raise
        found = data.get("results") if isinstance(data, dict) else None
        return [s for s in map(_series, found or []) if s]

    def series(self, series_id: int) -> dict:
        """One series with its books, by its source's id."""
        data = self._call("GET", f"/search/series/{int(series_id)}", timeout=SERIES_TIMEOUT)
        found = _series(data)
        if found is None:
            raise ArrError("Bindarr gave an unexpected answer.")
        return found

    # --- comics, from ComicVine through Bindarr ------------------------------------

    def comic_search(self, term: str) -> list[dict]:
        """Series runs (ComicVine volumes) matching a search."""
        data = self._call("GET", "/comicvine/search", params={"q": term}, timeout=COMIC_TIMEOUT) or {}
        return [r for r in data.get("results") or [] if isinstance(r, dict) and r.get("id")]

    def comic_page(self, what: str, comic_id: int) -> dict:
        """A run (volume), issue, story arc (arc) or person, with what the
        library has."""
        data = self._call("GET", f"/comicvine/{what}/{int(comic_id)}", timeout=COMIC_TIMEOUT)
        if not isinstance(data, dict) or not data.get("id"):
            raise ArrError("Bindarr gave an unexpected answer.")
        return data

    def comic_want(self, target: str) -> dict:
        """Want a run (followed from then on), a story arc or an issue:
        {"series_id", "book_ids"}."""
        data = self._call("POST", "/comicvine/want", json={"target": target}, timeout=COMIC_TIMEOUT)
        if not isinstance(data, dict):
            raise ArrError("Bindarr gave an unexpected answer.")
        return data

    def comic_progress(self, *, series_id: int | None = None, book_ids: list[int] | None = None) -> dict:
        """{"total", "have", "downloading", "followed"} for a run or some issues."""
        body = {"series_id": series_id} if series_id else {"book_ids": list(book_ids or [])[:2000]}
        return self.post("/comicvine/progress", body) or {}

    def search_now(self, book_ids: list[int]) -> None:
        """Look for these books now, after Bindarr has answered."""
        if book_ids:
            self._call(
                "POST", "/wanted/bulk/search", params={"background": "true"}, json={"book_ids": book_ids}
            )

    def add(self, candidate: dict, formats: list[str], library: dict | None, *, search: bool = True) -> dict:
        """Want the book in these formats and search for it now (unless
        ``search`` is off: then search_now does it for many at once). A
        book Bindarr already has gets the formats switched on and is
        monitored."""
        if library:
            book_id = library["book_id"]
            self.patch(f"/ebooks/{book_id}", {"monitored": True} | {f"want_{f}": True for f in formats})
        else:
            first = formats[0]
            body = {k: v for k, v in candidate.items() if k != "library"}
            body["also_audiobook"] = first == "ebook" and "audiobook" in formats
            body["also_ebook"] = first == "audiobook" and "ebook" in formats
            book_id = (self.post(f"/{first}s", body) or {}).get("id")
            if not book_id:
                raise ArrError("Bindarr didn't say which book it added.")
        if search:
            self.search_now([book_id])
        return {"id": book_id}


class Arcadarr(ArrClient):
    name = "arcadarr"
    api_path = "/api"

    def status(self) -> dict:
        # Arcadarr answers this one without a key; other apps want one or
        # don't have it.
        try:
            data = self.get("/system/health")
        except ArrError as e:
            if e.status in (401, 404):
                raise ArrError("That doesn't look like Arcadarr.") from e
            raise
        if not isinstance(data, dict) or "checks" not in data:
            raise ArrError("That doesn't look like Arcadarr.")
        return data

    def platforms(self) -> list[dict]:
        rows = self.get("/platforms") or []
        return [
            {"id": p.get("id"), "slug": p["slug"], "name": p.get("name") or p["slug"]}
            for p in rows
            if isinstance(p, dict) and p.get("slug") and p.get("enabled", True) is not False
        ]

    def options(self) -> dict:
        st = self.status()
        # /system/health answers without a key; /platforms checks it.
        found = self.platforms()
        return {
            "version": st.get("version"),
            "root_folders": [],
            "quality_profiles": [],
            "platforms": len(found),
        }

    def search(self, term: str, platform: str | None = None) -> dict:
        params = {"q": term, "limit": 20}
        if platform:
            params["platform"] = platform
        return self.get("/search", **params) or {}

    def lookup(self, provider: str, provider_id: str, platform: str) -> dict:
        data = self.get("/metadata/lookup", provider=provider, provider_id=provider_id, platform=platform)
        if not isinstance(data, dict) or not data.get("title"):
            raise ArrError("Arcadarr couldn't find that game.")
        return data

    def add(self, found: dict) -> dict:
        """Monitor the game (adding it if Arcadarr hasn't got it) and search
        for it now. Arcadarr picks the folder from the platform and never
        moves or renames anything already there."""
        game_id = found.get("game_id")
        if game_id:
            if not found.get("game_monitored"):
                self.patch(f"/games/{game_id}", {"monitored": True})
        else:
            added = self.post(
                "/games",
                {
                    "provider": found["provider"],
                    "provider_id": found["provider_id"],
                    "platform_slug": found["platform_slug"],
                    "monitored": True,
                },
            )
            game_id = (added or {}).get("id")
            if not game_id:
                raise ArrError("Arcadarr didn't say which game it added.")
        self.post(f"/games/{game_id}/search", {})
        return {"id": game_id}

    # Arcadarr's list of every game made for a system (from No-Intro and
    # Redump), each owned, wanted or missing. Every kind is included, so
    # unlicensed games, demos and the like can be asked for too.
    DAT_KINDS = "unlicensed,demo,beta,pirate,aftermarket,bios,other"

    def dat_list(self, platform: str) -> list[dict]:
        data = self.get(f"/platforms/{platform}/completeness", include=self.DAT_KINDS) or {}
        return [i for i in data.get("items") or [] if isinstance(i, dict) and i.get("title")]

    def want_dat(self, platform: str, title: str) -> list[int]:
        """Add a game from that list to the library as wanted. Returns the new
        game ids (none when Arcadarr already had it)."""
        data = self.post(f"/platforms/{platform}/completeness/want", {"titles": [title]}) or {}
        return [g for g in data.get("game_ids") or [] if isinstance(g, int)]


def _series_id(book: dict) -> int | None:
    """The number its series can be opened by: Hardcover's. Other sources'
    books have none."""
    raw = str(book.get("series_foreign_id") or "")
    return int(raw) if book.get("provider") == "hardcover" and raw.isdigit() and len(raw) < 10 else None


def _year(date: str | None) -> int | None:
    head = (date or "")[:4]
    return int(head) if head.isdigit() else None


def _series(data) -> dict | None:
    """A series as Bindarr gives it, or None when it isn't one:
    {"id", "name", "author", "books", "extras"}, each entry with its "book"."""
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("id"), int)
        or not isinstance(data.get("name"), str)
    ):
        return None

    def entries(key: str) -> list[dict]:
        return [
            e
            for e in data.get(key) or []
            if isinstance(e, dict)
            and isinstance(b := e.get("book"), dict)
            and b.get("provider")
            and b.get("foreign_id")
            and b.get("title")
        ]

    return {
        "id": data["id"],
        "name": data["name"],
        "author": data.get("author") if isinstance(data.get("author"), str) else None,
        "books": entries("books"),
        "extras": entries("extras"),
    }


def book_result(item: dict) -> dict:
    """The parts of a Bindarr search result Requestarr shows."""
    lib = item.get("library") or None
    formats = []
    for f in BOOK_FORMATS:
        formats.append(
            {
                "format": f,
                "available": bool(lib and lib.get(f"has_{f}")),
                "wanted": bool(lib and lib.get("monitored") and lib.get(f"want_{f}")),
            }
        )
    authors = [a for a in (item.get("authors") or []) if isinstance(a, str) and a.strip()][:3]
    position = item.get("series_position")
    return {
        "kind": "book",
        "title": item.get("title") or "",
        "author": ", ".join(authors) or None,
        "authors": authors,
        "series": (item.get("series") or None) if isinstance(item.get("series"), str) else None,
        "series_position": position if isinstance(position, (int, float)) else None,
        "series_id": _series_id(item),
        "year": _year(item.get("published_date")),
        "provider": item["provider"],
        "foreign_id": str(item["foreign_id"]),
        "isbn13": item.get("isbn13") or None,
        "overview": (item.get("description") or "")[:600],
        "poster": item.get("cover_url") or None,
        "in_library": bool(lib),
        "formats": formats,
    }


def game_result(item: dict, platform_names: dict[str, str]) -> dict:
    """The parts of an Arcadarr search candidate Requestarr shows."""
    slug = item.get("platform_slug")
    status = item.get("game_status")
    return {
        "kind": "game",
        "title": item.get("title") or "",
        "year": _year(item.get("release_date")),
        "provider": item["provider"],
        "foreign_id": str(item["provider_id"]),
        "platform": slug,
        "platform_name": platform_names.get(slug, slug),
        "overview": (item.get("description") or "")[:600],
        "poster": item.get("cover_url") or None,
        "in_library": bool(item.get("game_id")),
        "has_file": status == "owned",
        "wanted": bool(item.get("game_monitored")) and status in GAME_ACTIVE,
    }
