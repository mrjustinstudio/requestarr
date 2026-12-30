"""Talking to Radarr and Sonarr (API v3) and Lidarr (API v1): look titles
up, see what's already in the library, add what was requested and start the
search.

Searching goes through their own lookup, so it needs no
extra key. The API key only travels in the X-Api-Key header and never
appears in errors or logs.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from . import progress, reach, tmdb
from .words import Words, now, say, tr

log = logging.getLogger(__name__)

TIMEOUT = 20.0
# Settings' Connected pill asks each app this quickly (services/reach.py):
# 3 seconds to connect, 6 for the answer.
PING_TIMEOUT = httpx.Timeout(6.0, connect=3.0)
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
    ``status`` is the HTTP status when the app answered with an error, and
    ``detail`` what the app itself said then (its own words, untranslated).
    ``words`` keeps the message, so str() gives it in the language of whoever
    reads it, also later (a kept error, the Ombi copy's notes, the log in
    English)."""

    def __init__(self, message: Words | str, status: int | None = None, detail: str = ""):
        super().__init__(now(message))
        self.words = message
        self.status = status
        self.detail = detail

    def __str__(self) -> str:
        return now(self.words)


class ArrUnreachable(ArrError):
    """No answer at all (refused, timed out): trying again right away for
    another title won't help."""


class ArrNotFound(ArrError):
    """The app answered, but doesn't have or can't find that title."""


class ArrClient:
    name = "arr"
    api_path = "/api/v3"
    library_path = ""  # the whole library: /movie or /series
    id_field = ""  # what library() is keyed by: tmdbId or tvdbId

    def __init__(self, url: str, api_key: str, *, transport: httpx.BaseTransport | None = None):
        if not url or not api_key:
            raise ArrError(say("{name} isn't connected yet.", name=self.name.title()))
        self.url = url.rstrip("/")
        # For the Connected pill's records (services/reach.py): which key.
        self._key_tag = reach.tag(api_key)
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

    def _seen(self, why: str | None, record: bool | str) -> None:
        """How a call went, for the Connected pill: ``why`` None is a real
        answer from the app."""
        if not record:
            return
        if why is None:
            ping = record == "ping"
            reach.answered(self.name, self.url, self._key_tag, by_ping=ping)
        else:
            reach.failed(self.name, self.url, self._key_tag, why)

    def _call(
        self, method: str, path: str, *, params=None, json=None, timeout=None, record=True, looks_right=None
    ) -> Any:
        """One call. ``record`` says whether it counts for the Connected
        pill: True for everyday calls, False for the ones that need no key,
        "ping" for ping(). An everyday call that's only slow (a search with
        slow indexers, or a proxy giving up on one) or gets the app's own
        error (no ComicVine key, TMDB down) says nothing either way: the
        ping decides. A ping counts every failure, and is recorded once,
        after ``looks_right(answer)`` says whether it's this app's."""
        ping = record == "ping"
        extra = {"timeout": timeout} if timeout else {}
        try:
            r = self._http.request(method, path, params=params, json=json, **extra)
        except httpx.TimeoutException as e:
            if ping or isinstance(e, httpx.ConnectTimeout):
                self._seen(reach.UNREACHABLE, record)
            raise ArrUnreachable(say("{name} didn't answer in time.", name=self.name.title())) from e
        except httpx.HTTPError as e:
            # The address goes to the log only: this message can reach the
            # person who asked. A ping's failures repeat while the
            # Connections page is open, so those are quieter.
            (log.debug if ping else log.warning)(
                "Can't reach %s at %s (%s)", self.name.title(), self.url, e.__class__.__name__
            )
            if ping or isinstance(e, httpx.ConnectError):
                self._seen(reach.UNREACHABLE, record)
            raise ArrUnreachable(say("Can't reach {name}.", name=self.name.title())) from e
        status = r.status_code
        if status == 401:
            self._seen(reach.KEY, record)
            raise ArrError(say("{name} turned down the API key.", name=self.name.title()), 401)
        if status >= 400:
            own = _app_json(r)
            slow = status in (408, 504)  # a proxy giving up on a slow call
            if ping:
                # The ping's path is always there: anything else means the
                # wrong place, or a key the app turns down for it.
                self._seen(reach.KEY if status == 403 and own else _ping_trouble(status), record)
            elif slow:
                pass  # like a timeout: says nothing
            elif status >= 500 and not own:
                self._seen(reach.ERROR, record)  # a proxy's page for the app behind it: down
            elif status < 500 and own:
                self._seen(None, record)  # the app's own answer (a title it doesn't have)
            elif status < 500 and r.content:
                self._seen(reach.ADDRESS, record)  # a web page: something else answers there
            said = _why(r)
            raise ArrError(
                say("{name} answered {status}: {why}.", name=self.name.title(), status=status, why=said)
                if said
                else say("{name} answered {status}.", name=self.name.title(), status=status),
                status,
                said,
            )
        if 300 <= status < 400:
            # A redirect (never followed): something else answers there.
            self._seen(reach.ADDRESS, record)
        data = None
        if r.content:
            try:
                data = r.json()
            except ValueError as e:
                # A web page where the app should be: the wrong address.
                self._seen(reach.ADDRESS, record)
                raise ArrError(
                    say(
                        "{name} sent something that isn't JSON (is the address right?).",
                        name=self.name.title(),
                    )
                ) from e
        if 300 <= status < 400:
            return data
        if ping and looks_right is not None and not looks_right(data):
            self._seen(reach.ADDRESS, record)
        else:
            self._seen(None, record)
        return data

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
            raise ArrError(tr("That doesn't look like {name}.", name=self.name.title()))
        return data

    def ping(self) -> None:
        """A quick call that needs the key, for the Connected pill: how it
        went is kept in services/reach.py. An answer that isn't this app's
        (another app at that address) counts as the wrong address."""

        def mine(data) -> bool:
            # Not another app at this address (Sonarr where Radarr should be).
            app = (data.get("appName") or "").lower() if isinstance(data, dict) else ""
            return isinstance(data, dict) and "version" in data and app in ("", self.name)

        self._call("GET", "/system/status", timeout=PING_TIMEOUT, record="ping", looks_right=mine)

    def root_folders(self) -> list[dict]:
        return [{"path": f["path"], "free_space": f.get("freeSpace")} for f in self.get("/rootfolder") or []]

    def quality_profiles(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"]} for p in self.get("/qualityprofile") or []]

    def options(self) -> dict:
        """What an admin picks from when connecting: version, folders, profiles."""
        st = self.status()
        app = (st.get("appName") or "").lower()
        if app and app != self.name:
            raise ArrError(
                tr("That address is {app}, not {name}.", app=st.get("appName"), name=self.name.title())
            )
        return {
            "version": st["version"],
            "root_folders": self.root_folders(),
            "quality_profiles": self.quality_profiles(),
        }

    def command(self, name: str, **body) -> None:
        self.post("/command", {"name": name, **body})

    def tag_ids(self, labels: list[str] | None) -> list[int]:
        """The numbers of these tags, making the ones it doesn't have yet."""
        if not labels:
            return []
        have = {
            str(t.get("label", "")).lower(): t["id"]
            for t in self.get("/tag") or []
            if t.get("id") is not None
        }
        out = []
        for label in labels:
            tag_id = have.get(label.lower())
            if tag_id is None:
                made = self.post("/tag", {"label": label}) or {}
                tag_id = made.get("id")
                if tag_id is None:
                    raise ArrError(tr("{name} didn't make the tag {tag}.", name=self.name.title(), tag=label))
                have[label.lower()] = tag_id
            if tag_id not in out:
                out.append(tag_id)
        return out

    @staticmethod
    def add_tags(item: dict, tag_ids: list[int]) -> bool:
        """Put these tags on an item it has already; whether any were new."""
        have = list(item.get("tags") or [])
        new = [t for t in tag_ids if t not in have]
        if new:
            item["tags"] = have + new
        return bool(new)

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
    """What the app said back with its error, in its own words (may be empty)."""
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
    return "; ".join(msgs)[:200]


def _ping_trouble(status: int) -> str:
    """What a ping's failed answer means: the app's own trouble (5xx) or
    something that isn't the app at that address (any other 4xx: a wrong
    URL base, a proxy)."""
    return reach.ERROR if status >= 500 else reach.ADDRESS


def _app_json(r: httpx.Response) -> bool:
    """Whether an error answer is the app's own (JSON), not a proxy's page
    (a 502 from nginx is HTML)."""
    try:
        return isinstance(r.json(), (dict, list))
    except ValueError:
        return False


def _poster(item: dict) -> str | None:
    """Radarr's and Sonarr's poster, a TMDB one at the size shown (w342)."""
    for img in item.get("images") or []:
        if img.get("coverType") == "poster":
            return tmdb.sized_poster(img.get("remoteUrl") or img.get("url"))
    return tmdb.sized_poster(item.get("remotePoster"))


class Radarr(ArrClient):
    name = "radarr"
    library_path = "/movie"
    id_field = "tmdbId"

    def lookup(self, term: str) -> list[dict]:
        return self.get("/movie/lookup", term=term) or []

    def lookup_tmdb(self, tmdb_id: int) -> dict:
        data = self.get("/movie/lookup/tmdb", tmdbId=tmdb_id)
        if not data:
            raise ArrNotFound(say("Radarr couldn't find TMDB id {id}.", id=tmdb_id))
        return data

    def in_library(self, tmdb_id: int) -> dict | None:
        found = self.get("/movie", tmdbId=tmdb_id) or []
        return found[0] if found else None

    def add(
        self,
        movie: dict,
        *,
        root_folder: str,
        quality_profile_id: int,
        minimum_availability: str,
        tags: list[str] | None = None,
    ) -> dict:
        """Add a looked-up movie and search for it, or, if it's already in
        Radarr without a file, monitor it and search again. Tags (labels)
        go on it either way."""
        tag_ids = self.tag_ids(tags)
        existing = self.in_library(movie["tmdbId"])
        if existing:
            changed = self.add_tags(existing, tag_ids)
            if not existing.get("monitored"):
                existing["monitored"] = True
                changed = True
            if changed:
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
            "tags": tag_ids,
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
            raise ArrNotFound(say("Sonarr couldn't find TVDB id {id}.", id=tvdb_id))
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
        tags: list[str] | None = None,
        series_type: str | None = None,
    ) -> dict:
        """Add a looked-up show watching only the requested seasons and search
        for them; for a show already in Sonarr, watch those seasons too.
        Anime goes to its own folder and profile when those are set. Tags
        (labels) go on it either way. ``series_type`` (standard, anime,
        daily) is what a new show is added as; left out, anime by TVDB's
        genre is "anime" and the rest "standard"."""
        wanted = set(seasons)
        tag_ids = self.tag_ids(tags)
        existing = self.in_library(series["tvdbId"])
        if existing:
            changed = self.add_tags(existing, tag_ids)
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
        kind = _series_type(series, series_type)
        if kind == "anime" and anime_root_folder and anime_quality_profile_id:
            root_folder, quality_profile_id = anime_root_folder, anime_quality_profile_id
        body = {
            "title": series["title"],
            "year": series.get("year"),
            "tvdbId": series["tvdbId"],
            "titleSlug": series.get("titleSlug"),
            "images": series.get("images") or [],
            "qualityProfileId": quality_profile_id,
            "rootFolderPath": root_folder,
            "seriesType": kind,
            "seasonFolder": True,
            "monitored": True,
            "tags": tag_ids,
            "seasons": [
                {"seasonNumber": s["seasonNumber"], "monitored": s["seasonNumber"] in wanted}
                for s in series.get("seasons") or []
            ],
            "addOptions": {"ignoreEpisodesWithFiles": True, "searchForMissingEpisodes": True},
        }
        return self.post("/series", body)

    def add_episodes(
        self,
        series: dict,
        picks: dict[int, list[int]],
        *,
        root_folder: str,
        quality_profile_id: int,
        anime_root_folder: str | None = None,
        anime_quality_profile_id: int | None = None,
        tags: list[str] | None = None,
        series_type: str | None = None,
    ) -> dict:
        """Watch only these episodes ({season: [episode numbers]}) and search
        for them. A show Sonarr doesn't have is added with nothing watched
        first. Sonarr may list a new show's episodes only after its first
        refresh; tracking watches and searches the rest then (watch_episodes)."""
        tag_ids = self.tag_ids(tags)
        existing = self.in_library(series["tvdbId"])
        if not existing:
            kind = _series_type(series, series_type)
            if kind == "anime" and anime_root_folder and anime_quality_profile_id:
                root_folder, quality_profile_id = anime_root_folder, anime_quality_profile_id
            body = {
                "title": series["title"],
                "year": series.get("year"),
                "tvdbId": series["tvdbId"],
                "titleSlug": series.get("titleSlug"),
                "images": series.get("images") or [],
                "qualityProfileId": quality_profile_id,
                "rootFolderPath": root_folder,
                "seriesType": kind,
                "seasonFolder": True,
                "monitored": True,
                "tags": tag_ids,
                "seasons": [
                    {"seasonNumber": s["seasonNumber"], "monitored": False}
                    for s in series.get("seasons") or []
                ],
                "addOptions": {
                    "monitor": "none",
                    "ignoreEpisodesWithFiles": True,
                    "searchForMissingEpisodes": False,
                },
            }
            existing = self.post("/series", body) or {}
        else:
            changed = self.add_tags(existing, tag_ids)
            if not existing.get("monitored"):
                existing["monitored"] = True
                changed = True
            if changed:
                existing = self.put(f"/series/{existing['id']}", existing) or existing
        self.watch_episodes(existing["id"], picks)
        return existing

    def watch_episodes(self, series_id: int, picks: dict[int, list[int]], *, only_new: bool = False) -> int:
        """Watch these episodes and search for the ones without a file.
        ``only_new``: leave out episodes already watched (tracking's second
        look). Returns how many were searched for."""
        rows = self.get("/episode", seriesId=series_id) or []
        found = [
            e
            for e in rows
            if isinstance(e, dict) and e.get("episodeNumber") in picks.get(e.get("seasonNumber"), [])
        ]
        if only_new:
            found = [e for e in found if not e.get("monitored")]
        ids = [e["id"] for e in found if e.get("id")]
        if not ids:
            return 0
        self.put("/episode/monitor", {"episodeIds": ids, "monitored": True})
        # Only what's out: Sonarr picks up the rest when they air.
        now = datetime.now(UTC).isoformat()
        missing = [
            e["id"]
            for e in found
            if e.get("id") and not e.get("hasFile") and str(e.get("airDateUtc") or "9999") <= now
        ]
        if missing:
            self.command("EpisodeSearch", episodeIds=missing)
        return len(missing)


def is_anime(series: dict) -> bool:
    """Sonarr's own type, or TVDB's "Anime" genre on a lookup."""
    if series.get("seriesType") == "anime":
        return True
    return any(str(g).lower() == "anime" for g in series.get("genres") or [])


def _series_type(series: dict, given: str | None) -> str:
    if given in ("standard", "anime", "daily"):
        return given
    return "anime" if is_anime(series) else "standard"


def movie_result(item: dict) -> dict:
    """The parts of a Radarr movie Requestarr shows. Pass the library's own
    record (/movie/{id}) for a movie Radarr has: a lookup result carries its
    id but not whether it has a file."""
    in_library = bool(item.get("id"))
    has_file = bool(item.get("hasFile"))
    monitored = in_library and bool(item.get("monitored"))
    return {
        "kind": "movie",
        "title": item.get("title") or "",
        "year": item.get("year") or None,
        "tmdb_id": item.get("tmdbId"),
        "imdb_id": item.get("imdbId") or None,
        "overview": (item.get("overview") or "")[:600],
        "poster": _poster(item),
        "in_library": in_library,
        "has_file": has_file,
        "monitored": monitored,
        # Radarr is waiting for it: not out yet, or being looked for. Only
        # the badge reads it (followers.mark takes it off).
        "waiting": progress.movie_waiting(item) if monitored and not has_file else None,
    }


def series_result(item: dict) -> dict:
    seasons = []
    waiting = []  # statistics of the seasons Sonarr is still waiting for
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
        if seasons[-1]["monitored"] and not seasons[-1]["complete"]:
            waiting.append(stats)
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
        # Not aired yet, or being looked for; only the badge reads it.
        "waiting": progress.show_waiting(waiting) if waiting else None,
    }


# --- Bindarr (books) and Arcadarr (games) ---------------------------------------
#
# Both are FastAPI apps under /api with the same X-Api-Key header. Each
# picks its own folders and quality per format or platform, so connecting
# one only needs the address and key.

BOOK_FORMATS = ("ebook", "audiobook")
# Arcadarr game states that mean "already on its way".
GAME_ACTIVE = ("wanted", "grabbing", "downloading", "importing")


class Lidarr(ArrClient):
    """Music. Artists and albums are known by their MusicBrainz ids:
    foreignArtistId (an artist) and foreignAlbumId (a release group)."""

    name = "lidarr"
    api_path = "/api/v1"
    library_path = "/artist"
    id_field = "foreignArtistId"

    def metadata_profiles(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"]} for p in self.get("/metadataprofile") or []]

    def metadata_profile(self, profile_id: int | None) -> dict | None:
        """One metadata profile as Lidarr has it: which primary and
        secondary release types it allows."""
        for p in self.get("/metadataprofile") or []:
            if p.get("id") == profile_id:
                return p
        return None

    def options(self) -> dict:
        return super().options() | {"metadata_profiles": self.metadata_profiles()}

    def find_artists(self, term: str) -> list[dict]:
        rows = self.get("/artist/lookup", term=term) or []
        return [r for r in rows if isinstance(r, dict) and r.get("foreignArtistId")]

    def find_albums(self, term: str) -> list[dict]:
        if not term.strip():
            return []
        rows = self.get("/album/lookup", term=term) or []
        return [r for r in rows if isinstance(r, dict) and r.get("foreignAlbumId")]

    def artist(self, mbid: str) -> dict | None:
        """The artist, from Lidarr's library (with an id) or its lookup."""
        rows = self.find_artists(f"lidarr:{mbid}")
        exact = next((r for r in rows if r.get("foreignArtistId") == mbid), None)
        # One answer with another id: MusicBrainz merged it into that one.
        return exact or (rows[0] if len(rows) == 1 else None)

    def album_lookup(self, mbid: str) -> dict | None:
        """The album (a release group) with its artist, from the library or
        Lidarr's lookup."""
        rows = self.find_albums(f"lidarr:{mbid}")
        exact = next((r for r in rows if r.get("foreignAlbumId") == mbid), None)
        return exact or (rows[0] if len(rows) == 1 else None)

    def albums(self, artist_id: int) -> list[dict]:
        """A library artist's albums, with what's on disk (statistics)."""
        rows = self.get("/album", artistId=artist_id) or []
        return [r for r in rows if isinstance(r, dict) and r.get("foreignAlbumId")]

    def held_album(self, mbid: str) -> dict | None:
        """The album as Lidarr's library has it (with statistics), or None."""
        rows = [r for r in self.get("/album", foreignAlbumId=mbid) or [] if isinstance(r, dict)]
        exact = next((r for r in rows if r.get("foreignAlbumId") == mbid), None)
        # Lidarr also finds an album by an id MusicBrainz merged away.
        return exact or (rows[0] if len(rows) == 1 and rows[0].get("id") else None)

    @staticmethod
    def still_adding(artist: dict) -> bool:
        """Lidarr keeps an artist's add options until it has read its albums
        and looked at its folder; then it sets which albums are watched."""
        return bool(artist.get("addOptions"))

    def tracks(self, album_id: int) -> list[dict]:
        rows = self.get("/track", albumId=album_id) or []
        return [r for r in rows if isinstance(r, dict)]

    def queue(self) -> list[dict]:
        """Everything downloading, with each item's album."""
        out: list[dict] = []
        page = 1
        while page <= 20:
            data = self.get("/queue", page=page, pageSize=200, includeAlbum="true") or {}
            rows = [r for r in data.get("records") or [] if isinstance(r, dict)]
            out += rows
            if not rows or len(out) >= int(data.get("totalRecords") or 0):
                break
            page += 1
        return out

    def add_albums(
        self,
        artist: dict,
        albums: list[str],
        *,
        root_folder: str,
        quality_profile_id: int,
        metadata_profile_id: int,
        tags: list[str] | None = None,
        new_albums: bool = False,
    ) -> dict:
        """Get these albums (release-group ids) of a looked-up artist and
        search for them. An artist Lidarr doesn't have is added with only
        these albums watched; ``new_albums`` also watches the albums it
        puts out from now on (Lidarr's "new", so older albums added to
        MusicBrainz later aren't fetched). Returns the artist as Lidarr has
        it."""
        tag_ids = self.tag_ids(tags)
        if not artist.get("id"):
            body = {
                **{k: v for k, v in artist.items() if k not in ("id", "statistics", "addOptions")},
                "qualityProfileId": quality_profile_id,
                "metadataProfileId": metadata_profile_id,
                "rootFolderPath": root_folder,
                "monitored": True,
                "monitorNewItems": "new" if new_albums else "none",
                "tags": tag_ids,
                "addOptions": {
                    "monitor": "none",
                    "albumsToMonitor": list(albums),
                    "monitored": True,
                    "searchForMissingAlbums": True,
                },
            }
            return self.post("/artist", body)
        held = artist
        changed = self.add_tags(held, tag_ids)
        # Only from "none": an admin's own "all" or "new" stays.
        if new_albums and held.get("monitorNewItems") in (None, "", "none"):
            held["monitorNewItems"] = "new"
            changed = True
        if not held.get("monitored"):
            held["monitored"] = True
            changed = True
        if changed:
            held = self.put(f"/artist/{held['id']}", held) or held
        self.watch_albums(held, albums)
        return held

    def watch_albums(self, held: dict, albums: list[str]) -> list[int]:
        """Watch and search for these albums of a library artist, adding by
        hand any its metadata profile left out. Nothing while Lidarr is
        still adding the artist (it would unwatch them when it's done, and
        hasn't read its albums yet): the regular check does it after.
        Returns the Lidarr ids of the albums watched."""
        if self.still_adding(held):
            return []
        have = {a["foreignAlbumId"]: a for a in self.albums(held["id"])}
        if not have:
            return []
        ids = []
        for mbid in albums:
            album = have.get(mbid)
            if album is None:
                # Its metadata profile left this one out: add it by hand.
                found = self.album_lookup(mbid)
                if found is None:
                    raise ArrError(tr("Lidarr can't find that album any more."))
                album = (
                    self.post(
                        "/album",
                        {
                            **{k: v for k, v in found.items() if k not in ("id", "statistics")},
                            "monitored": True,
                            "anyReleaseOk": True,
                            "artist": held,
                            "addOptions": {"addType": "manual", "searchForNewAlbum": False},
                        },
                    )
                    or {}
                )
            if album.get("id"):
                ids.append(album["id"])
        if ids:
            self.put("/album/monitor", {"albumIds": ids, "monitored": True})
            self.command("AlbumSearch", albumIds=ids)
        return ids


class Bindarr(ArrClient):
    name = "bindarr"
    api_path = "/api"

    def status(self) -> dict:
        # Bindarr answers this one without a key (so it doesn't count for
        # the Connected pill); other apps want one or don't have it.
        try:
            data = self._call("GET", "/system/status", record=False)
        except ArrError as e:
            if e.status in (401, 404):
                raise ArrError(tr("That doesn't look like {name}.", name="Bindarr")) from e
            raise
        if not isinstance(data, dict) or data.get("app") != "bindarr":
            raise ArrError(tr("That doesn't look like {name}.", name="Bindarr"))
        return data

    def ping(self) -> None:
        # /system/status answers without a key; this one checks it.
        self._call(
            "GET",
            "/wanted",
            params={"limit": 1},
            timeout=PING_TIMEOUT,
            record="ping",
            looks_right=lambda data: isinstance(data, (list, dict)),
        )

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
            raise ArrNotFound(say("Bindarr couldn't find that book."))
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
                raise ArrError(tr("Bindarr needs an update to show author pages."), 404) from e
            raise
        if not isinstance(data, dict):
            raise ArrError(tr("Bindarr gave an unexpected answer."))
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
            raise ArrError(tr("Bindarr gave an unexpected answer."))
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
            raise ArrError(tr("Bindarr gave an unexpected answer."))
        return data

    def comic_want(self, target: str) -> dict:
        """Want a run (followed from then on), a story arc or an issue:
        {"series_id", "book_ids"}."""
        data = self._call("POST", "/comicvine/want", json={"target": target}, timeout=COMIC_TIMEOUT)
        if not isinstance(data, dict):
            raise ArrError(say("Bindarr gave an unexpected answer."))
        return data

    def comic_progress(self, *, series_id: int | None = None, book_ids: list[int] | None = None) -> dict:
        """{"total", "have", "downloading", "followed"} for a run or some issues."""
        body = {"series_id": series_id} if series_id else {"book_ids": list(book_ids or [])[:2000]}
        return self.post("/comicvine/progress", body) or {}

    def manga_lookup(self, term: str) -> list[dict]:
        """AniList's series matching a search, each with ``library`` (the
        series Bindarr has, or None) and ``adult``."""
        data = self._call("GET", "/manga/lookup", params={"q": term}, timeout=COMIC_TIMEOUT) or {}
        rows = data.get("results") if isinstance(data, dict) else None
        return [r for r in rows or [] if isinstance(r, dict) and r.get("foreign_id")]

    def manga_series(self) -> list[dict]:
        """Every manga series Bindarr has (its counts, not its volumes)."""
        rows = self.get("/manga/series") or []
        return [s for s in rows if isinstance(s, dict) and s.get("id")] if isinstance(rows, list) else []

    def manga_one(self, series_id: int) -> dict:
        """One series with its volumes (``items``)."""
        data = self.get(f"/manga/series/{int(series_id)}")
        if not isinstance(data, dict) or not data.get("id"):
            raise ArrError(say("Bindarr gave an unexpected answer."))
        return data

    def manga_add(self, provider: str, foreign_id: str, candidate: dict) -> dict:
        """Add the series, wanting every volume and new ones. Bindarr gives
        back the one it has when it's there already."""
        body = dict(candidate) | {"provider": provider, "foreign_id": foreign_id, "monitor": "all"}
        body["title"] = body.get("title") or "Manga"
        data = self._call("POST", "/manga/series", json=body, timeout=COMIC_TIMEOUT)
        if not isinstance(data, dict) or not isinstance(data.get("id"), int):
            raise ArrError(say("Bindarr gave an unexpected answer."))
        return data

    def manga_search(self, series_id: int) -> None:
        """Look for the series' wanted volumes it doesn't have, in the
        background."""
        items = self.manga_one(series_id).get("items") or []
        ids = [
            i["id"]
            for i in items
            if isinstance(i, dict)
            and isinstance(i.get("id"), int)
            and i.get("monitored")
            and i.get("want_manga")
            and not i.get("has_manga")
        ]
        for start in range(0, len(ids), 100):
            self.search_now(ids[start : start + 100])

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
                raise ArrError(say("Bindarr didn't say which book it added."))
        if search:
            self.search_now([book_id])
        return {"id": book_id}


class Arcadarr(ArrClient):
    name = "arcadarr"
    api_path = "/api"

    def status(self) -> dict:
        # Arcadarr answers this one without a key (so it doesn't count for
        # the Connected pill); other apps want one or don't have it.
        try:
            data = self._call("GET", "/system/health", record=False)
        except ArrError as e:
            if e.status in (401, 404):
                raise ArrError(tr("That doesn't look like {name}.", name="Arcadarr")) from e
            raise
        if not isinstance(data, dict) or "checks" not in data:
            raise ArrError(tr("That doesn't look like {name}.", name="Arcadarr"))
        return data

    def ping(self) -> None:
        # /system/health answers without a key; this one checks it.
        self._call(
            "GET",
            "/platforms",
            timeout=PING_TIMEOUT,
            record="ping",
            looks_right=lambda data: isinstance(data, (list, dict)),
        )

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
            raise ArrNotFound(say("Arcadarr couldn't find that game."))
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
                raise ArrError(say("Arcadarr didn't say which game it added."))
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
