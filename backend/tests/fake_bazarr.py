"""A made-up Bazarr for the subtitle tests: its status, languages, the movies
and shows it has with their subtitles, searches, syncs, the manual search
and download, history and the job queue. It keeps every call, so tests can
check nothing was ever deleted or blacklisted. TMDB answers come from the
fake TMDB (a movie's IMDb id is how Bazarr's movie is found)."""

from __future__ import annotations

import copy

import httpx

from .fake_tmdb import FakeTmdb

BAZARR_URL = "http://bazarr.test:6767"
BAZARR_KEY = "made-up-bazarr-key-for-tests"

EN = {"name": "English", "code2": "en", "code3": "eng"}
FR = {"name": "French", "code2": "fr", "code3": "fra"}
DE = {"name": "German", "code2": "de", "code3": "deu"}
ES = {"name": "Spanish", "code2": "es", "code3": "spa"}

MATRIX_EN = "/movies/The Matrix (1999)/The Matrix.en.srt"
MATRIX_ES = "/movies/The Matrix (1999)/The Matrix.es.srt"
PILOT_EN = "/tv/Breaking Bad/Season 01/Breaking Bad S01E01.en.srt"


def _sub(lang, path=None, embedded=None, **more):
    return (
        lang
        | {"forced": False, "hi": False, "path": path, "file_size": 1234, "embedded_track_id": embedded}
        | more
    )


def _missing(lang):
    return lang | {"forced": False, "hi": False}


class FakeBazarr:
    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.down = False
        self.slow = False
        self.busy_jobs = False
        # An older Bazarr: no job queue, and a search or sync worked on
        # before it answers ("slow": not in time; "none": none found).
        self.no_jobs = False
        self.queue_answer = None
        # Radarr ids whose history Bazarr can't read.
        self.history_broken: set[int] = set()
        self.next_id = 100
        # The Matrix: English (a file Bazarr downloaded), German inside the
        # video, Spanish (a file someone put there), French missing.
        self.movies = {
            7: {
                "radarrId": 7,
                "imdbId": "tt0133093",
                "title": "The Matrix",
                "year": "1999",
                "monitored": True,
                "subtitles": [_sub(EN, MATRIX_EN), _sub(DE, embedded=3), _sub(ES, MATRIX_ES)],
                "missing_subtitles": [_missing(FR)],
            },
            8: {
                "radarrId": 8,
                "imdbId": "tt0000008",
                "title": "Elsewhere",
                "subtitles": [],
                "missing_subtitles": [],
            },
        }
        self.series = {
            3: {"sonarrSeriesId": 3, "tvdbId": 81189, "imdbId": "tt0903747", "title": "Breaking Bad"}
        }
        self.episodes = {
            31: {
                "sonarrEpisodeId": 31,
                "sonarrSeriesId": 3,
                "season": 1,
                "episode": 1,
                "title": "Pilot",
                "subtitles": [_sub(EN, PILOT_EN)],
                "missing_subtitles": [_missing(FR)],
            },
            32: {
                "sonarrEpisodeId": 32,
                "sonarrSeriesId": 3,
                "season": 1,
                "episode": 2,
                "title": "Cat's in the Bag...",
                "subtitles": [],
                "missing_subtitles": [_missing(EN), _missing(FR)],
            },
        }
        # Newest first, as Bazarr sends it.
        self.movie_history = {
            7: [
                {
                    "id": 11,
                    "action": 1,
                    "language": EN | {"forced": False, "hi": False},
                    "subtitles_path": MATRIX_EN,
                    "provider": "opensubtitlescom",
                    "score": "90%",
                }
            ]
        }
        self.episode_history = {
            31: [
                {
                    "id": 12,
                    "action": 1,
                    "language": EN | {"forced": False, "hi": False},
                    "subtitles_path": PILOT_EN,
                    "provider": "podnapisi",
                }
            ]
        }
        self.languages = [
            EN | {"enabled": True},
            FR | {"enabled": True},
            DE | {"enabled": False},
            ES | {"enabled": True},
        ]
        # What the manual search finds for every title.
        self.found = [
            {"provider": "opensubtitlescom", "language": "en", "score": 95, "subtitle": "cache-a",
             "forced": "False", "hearing_impaired": "False", "original_format": "False"},
            {"provider": "podnapisi", "language": "en", "score": 80, "subtitle": "cache-b",
             "forced": "False", "hearing_impaired": "False", "original_format": "False"},
            {"provider": "podnapisi", "language": "fr", "score": 99, "subtitle": "cache-c",
             "forced": "False", "hearing_impaired": "False", "original_format": "False"},
        ]  # fmt: skip

    def transport(self, tmdb: FakeTmdb | None = None) -> httpx.MockTransport:
        def route(request: httpx.Request) -> httpx.Response:
            if request.url.host == "bazarr.test":
                return self.handle(request)
            if tmdb is not None:
                return tmdb.handle(request)
            return httpx.Response(404)

        return httpx.MockTransport(route)

    def made(self, kind: str, ident: int, action: int, language: dict, path: str, provider="podnapisi"):
        """Something came in: a history row, and the subtitle on the title."""
        self.next_id += 1
        row = {"id": self.next_id, "action": action, "language": language | {"forced": False, "hi": False},
               "subtitles_path": path, "provider": provider}  # fmt: skip
        (self.movie_history if kind == "movie" else self.episode_history).setdefault(ident, []).insert(0, row)
        title = self.movies[ident] if kind == "movie" else self.episodes[ident]
        if action != 5 and not any(s.get("path") == path for s in title["subtitles"]):
            title["subtitles"].append(_sub(language, path))
            title["missing_subtitles"] = [
                m for m in title["missing_subtitles"] if m["code2"] != language["code2"]
            ]

    def asked(self, method: str, path: str) -> list[dict]:
        return [p for m, pth, p in self.calls if m == method and pth == path]

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        if self.slow:
            raise httpx.ReadTimeout("slow", request=request)
        if request.headers.get("X-API-KEY") != BAZARR_KEY:
            return httpx.Response(401, json={"message": "Unauthorized"})
        path = request.url.path.removeprefix("/api")
        q = request.url.params
        body = {}
        if request.method == "POST" and request.content:
            body = dict(httpx.QueryParams(request.content.decode()))
        self.calls.append((request.method, path, {k: q.get_list(k) for k in q} | body))
        if request.method == "DELETE" or path.endswith("/blacklist"):
            return httpx.Response(204)
        if path == "/system/status":
            return httpx.Response(200, json={"data": {"bazarr_version": "1.5.3", "python_version": "3.12"}})
        if path == "/system/languages":
            return httpx.Response(200, json=self.languages)
        if path == "/system/jobs":
            if self.no_jobs:
                return httpx.Response(404, json={"message": "Not found"})
            busy = self.busy_jobs and q.get("status") == "pending"
            return httpx.Response(200, json={"data": [{"job_id": 1, "status": "pending"}] if busy else []})
        if path == "/movies" and request.method == "GET":
            ids = [int(i) for i in q.get_list("radarrid[]")]
            rows = [copy.deepcopy(m) for i, m in self.movies.items() if not ids or i in ids]
            return httpx.Response(200, json={"data": rows, "total": len(rows)})
        if path == "/series" and request.method == "GET":
            rows = list(self.series.values())
            return httpx.Response(200, json={"data": rows, "total": len(rows)})
        if path == "/episodes" and request.method == "GET":
            series = [int(i) for i in q.get_list("seriesid[]")]
            episodes = [int(i) for i in q.get_list("episodeid[]")]
            if not series and not episodes:
                return httpx.Response(404, json={"message": "Series or Episode ID not provided"})
            rows = [
                copy.deepcopy(e)
                for i, e in self.episodes.items()
                if e["sonarrSeriesId"] in series or i in episodes
            ]
            return httpx.Response(200, json={"data": rows})
        if path in ("/movies/subtitles", "/episodes/subtitles", "/subtitles") and request.method == "PATCH":
            if self.queue_answer == "slow":
                raise httpx.ReadTimeout("working on it", request=request)
            if self.queue_answer == "none":
                return httpx.Response(500, json="No subtitles found")
            return httpx.Response(204)
        if path == "/movies/history":
            if int(q.get("radarrid")) in self.history_broken:
                return httpx.Response(500, json={"message": "database is locked"})
            rows = self.movie_history.get(int(q.get("radarrid")), [])
            return httpx.Response(200, json={"data": rows, "total": len(rows)})
        if path == "/episodes/history":
            rows = self.episode_history.get(int(q.get("episodeid")), [])
            return httpx.Response(200, json={"data": rows, "total": len(rows)})
        if path in ("/providers/movies", "/providers/episodes"):
            if request.method == "GET":
                return httpx.Response(200, json={"data": self.found})
            return httpx.Response(204)
        return httpx.Response(404, json={"message": "Not found"})
