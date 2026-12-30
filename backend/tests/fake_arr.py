"""A small in-memory Radarr and Sonarr behind httpx.MockTransport, enough for
Requestarr's lookups, adds and searches."""

from __future__ import annotations

import json
from copy import deepcopy

import httpx

RADARR_URL = "http://radarr.test:7878"
SONARR_URL = "http://sonarr.test:8989"
RADARR_KEY = "rrrrrrrrrrrrrrrrrrrrrrrr"
SONARR_KEY = "ssssssssssssssssssssssss"

MOVIES = {
    603: {
        "title": "The Matrix",
        "year": 1999,
        "tmdbId": 603,
        "imdbId": "tt0133093",
        "titleSlug": "the-matrix-603",
        "overview": "A hacker learns the truth.",
        "images": [{"coverType": "poster", "remoteUrl": "https://img.test/603.jpg"}],
    },
    604: {
        "title": "The Matrix Reloaded",
        "year": 2003,
        "tmdbId": 604,
        "imdbId": "tt0234215",
        "titleSlug": "the-matrix-reloaded-604",
        "images": [],
    },
    605: {
        "title": "The Matrix Revolutions",
        "year": 2003,
        "tmdbId": 605,
        "titleSlug": "the-matrix-revolutions-605",
        "images": [],
    },
}

SHOWS = {
    81189: {
        "title": "Breaking Bad",
        "year": 2008,
        "tvdbId": 81189,
        "titleSlug": "breaking-bad",
        "seasons": [{"seasonNumber": 0}, {"seasonNumber": 1}, {"seasonNumber": 2}, {"seasonNumber": 3}],
    },
    267440: {
        "title": "Attack on Titan",
        "year": 2013,
        "tvdbId": 267440,
        "titleSlug": "attack-on-titan",
        "genres": ["Action", "Anime", "Animation"],
        "seasons": [{"seasonNumber": 1}, {"seasonNumber": 2}],
    },
    # Long enough for Watch as you go.
    72368: {
        "title": "Law & Order",
        "year": 1990,
        "tvdbId": 72368,
        "titleSlug": "law-and-order",
        "seasons": [{"seasonNumber": n} for n in range(7)],
    },
    121361: {
        "title": "Game of Thrones",
        "year": 2011,
        "tvdbId": 121361,
        "titleSlug": "game-of-thrones",
        "seasons": [{"seasonNumber": 1}, {"seasonNumber": 2}],
    },
}


class FakeArr:
    def __init__(self):
        self.radarr_library: dict[int, dict] = {}  # by Radarr id
        self.sonarr_library: dict[int, dict] = {}
        self.calls: list[tuple[str, str, str, dict | None]] = []  # (app, method, path, body)
        self.queries: list[tuple[str, str, dict]] = []  # (app, path, query)
        self.commands: list[tuple[str, dict]] = []
        # Download queue items: {"app": "radarr", "movieId": 1} or
        # {"app": "sonarr", "seriesId": 1, "seasonNumber": 2}
        self.queue: list[dict] = []
        self.down = False
        self.app_names = {"radarr.test": "Radarr", "sonarr.test": "Sonarr"}
        # Root folders on top of the usual ones (an anime folder, say).
        self.extra_folders: dict[str, list[str]] = {"radarr": [], "sonarr": []}
        # Replacing a bad copy: the interactive search's answer, each app's
        # history, and Sonarr's episodes and episode files by show id.
        self.releases: list[dict] = []
        self.history: dict[str, list[dict]] = {"radarr": [], "sonarr": []}
        self.episodes: dict[int, list[dict]] = {}
        self.episode_files: dict[int, list[dict]] = {}
        # Episodes a show gets when it's added ({tvdb id: {season: count}}),
        # none watched and none with a file.
        self.episodes_on_add: dict[int, dict[int, int]] = {}
        # Settings, Media Management, Recycling Bin ("" = not set).
        self.recycle_bin = {"radarr": "/recycle", "sonarr": "/recycle"}
        # An older Sonarr without DELETE /episodefile/bulk.
        self.no_bulk_delete = False
        # Tags each app has: [{"id", "label"}].
        self.tags: dict[str, list[dict]] = {"radarr": [], "sonarr": []}

    # --- library helpers for tests ---

    def have_movie(self, tmdb_id: int, *, has_file=True, monitored=True) -> dict:
        m = deepcopy(MOVIES[tmdb_id]) | {
            "id": len(self.radarr_library) + 1,
            "hasFile": has_file,
            "monitored": monitored,
        }
        self.radarr_library[m["id"]] = m
        return m

    def have_show(self, tvdb_id: int, complete: dict[int, bool]) -> dict:
        s = deepcopy(SHOWS[tvdb_id]) | {"id": len(self.sonarr_library) + 1, "monitored": True}
        for season in s["seasons"]:
            full = complete.get(season["seasonNumber"], False)
            season["monitored"] = full
            season["statistics"] = {
                "totalEpisodeCount": 10,
                "episodeFileCount": 10 if full else 0,
                "percentOfEpisodes": 100.0 if full else 0.0,
            }
        self.sonarr_library[s["id"]] = s
        return s

    def give_movie_file(self, movie: dict, name: str, added: str = "2026-01-01T00:00:00Z") -> dict:
        f = {"id": movie["id"] * 100, "relativePath": name, "dateAdded": added}
        movie.update(hasFile=True, movieFile=f)
        return f

    def give_episodes(
        self, show: dict, season: int, count: int, *, files=True, added="2026-01-01T00:00:00Z", monitored=None
    ):
        """Episodes 1..count of a season, each with its own file. Returns the new ones."""
        eps, filed = self.episodes.setdefault(show["id"], []), self.episode_files.setdefault(show["id"], [])
        new = []
        for n in range(1, count + 1):
            ep_id = show["id"] * 1000 + season * 100 + n
            ep = {
                "id": ep_id,
                "seriesId": show["id"],
                "seasonNumber": season,
                "episodeNumber": n,
                "title": f"Episode {n}",
                "airDateUtc": "2020-01-01T00:00:00Z",
                "hasFile": files,
                "episodeFileId": ep_id if files else 0,
                "monitored": files if monitored is None else monitored,
            }
            eps.append(ep)
            new.append(ep)
            if files:
                filed.append(
                    {
                        "id": ep_id,
                        "seriesId": show["id"],
                        "seasonNumber": season,
                        "size": 1_000_000,
                        "relativePath": f"S{season:02d}E{n:02d}.mkv",
                        "dateAdded": added,
                    }
                )
        return new

    def imported(self, app: str, download_id: str, title: str, **ids) -> None:
        """A grab and its import, as history records (newest last)."""
        h = self.history[app]
        for event in ("grabbed", "downloadFolderImported"):
            h.append(
                {
                    "id": len(h) + 1,
                    "eventType": event,
                    "downloadId": download_id,
                    "sourceTitle": title,
                    "date": f"2025-01-01T00:00:{len(h):02d}Z",
                    **ids,
                }
            )

    def posts(self, app: str, path: str) -> list[dict]:
        return [b for a, m, p, b in self.calls if a == app and m == "POST" and p == path]

    # --- transport ---

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        host = request.url.host
        app = {"radarr.test": "radarr", "sonarr.test": "sonarr"}.get(host)
        if app is None:
            raise httpx.ConnectError("no such host", request=request)
        key = RADARR_KEY if app == "radarr" else SONARR_KEY
        if request.headers.get("X-Api-Key") != key:
            return httpx.Response(401, json={"message": "Unauthorized"})
        path = request.url.path.removeprefix("/api/v3")
        body = json.loads(request.content) if request.content else None
        self.calls.append((app, request.method, path, body))
        self.queries.append((app, path, dict(request.url.params)))
        q = request.url.params
        if path == "/system/status":
            return httpx.Response(200, json={"appName": self.app_names[host], "version": "5.0.0"})
        if path == "/rootfolder":
            folders = (["/movies"] if app == "radarr" else ["/tv", "/anime"]) + self.extra_folders[app]
            return httpx.Response(200, json=[{"path": f, "freeSpace": 10} for f in folders])
        if path == "/qualityprofile":
            return httpx.Response(200, json=[{"id": 4, "name": "HD-1080p"}, {"id": 7, "name": "Space saver"}])
        if path == "/command":
            self.commands.append((app, body))
            return httpx.Response(201, json={"id": len(self.commands)})
        if path == "/queue/details":
            field = "movieId" if app == "radarr" else "seriesId"
            mine = [i for i in self.queue if i["app"] == app]
            if field not in q:  # the whole queue
                return httpx.Response(200, json=mine)
            want = int(q[field])
            return httpx.Response(200, json=[i for i in mine if i.get(field) == want])
        if path == "/release" and request.method == "GET":
            return httpx.Response(200, json=deepcopy(self.releases))
        if path == "/release" and request.method == "POST":
            if not any(r["guid"] == body.get("guid") for r in self.releases):
                return httpx.Response(404, json={"message": "Couldn't find requested release in cache"})
            return httpx.Response(200, json=body)
        if path.startswith("/history/failed/") and request.method == "POST":
            return httpx.Response(200, json={})
        if path == "/tag" and request.method == "GET":
            return httpx.Response(200, json=deepcopy(self.tags[app]))
        if path == "/tag" and request.method == "POST":
            label = (body or {}).get("label", "")
            if not label or label != label.lower() or not all(c.isalnum() or c == "-" for c in label):
                return httpx.Response(400, json=[{"errorMessage": "Allowed characters a-z, 0-9 and -"}])
            tag = {"id": len(self.tags[app]) + 1, "label": label}
            self.tags[app].append(tag)
            return httpx.Response(201, json=tag)
        if path == "/config/mediamanagement" and request.method == "GET":
            return httpx.Response(
                200, json={"id": 1, "recycleBin": self.recycle_bin[app], "recycleBinCleanupDays": 7}
            )
        if app == "radarr":
            return self._radarr(request.method, path, q, body)
        return self._sonarr(request.method, path, q, body)

    def _radarr(self, method, path, q, body):
        by_tmdb = {m["tmdbId"]: m for m in self.radarr_library.values()}
        if path == "/history/movie":
            want = int(q["movieId"])
            return httpx.Response(200, json=[h for h in self.history["radarr"] if h.get("movieId") == want])
        if path == "/moviefile" and method == "GET":
            m = self.radarr_library.get(int(q["movieId"])) or {}
            return httpx.Response(200, json=[m["movieFile"]] if m.get("movieFile") else [])
        if path.startswith("/moviefile/") and method == "DELETE":
            file_id = int(path.split("/")[2])
            for m in self.radarr_library.values():
                if (m.get("movieFile") or {}).get("id") == file_id:
                    m.update(hasFile=False)
                    m.pop("movieFile")
                    return httpx.Response(200, json={})
            return httpx.Response(404, json={"message": "NotFound"})
        if path == "/movie/lookup":
            term = q.get("term", "").lower()
            # Like Radarr: a movie it has comes back with its library id,
            # but without its file (only /movie/{id} says that).
            return httpx.Response(
                200,
                json=[
                    {k: v for k, v in by_tmdb[t].items() if k not in ("hasFile", "movieFile")}
                    if t in by_tmdb
                    else deepcopy(m)
                    for t, m in MOVIES.items()
                    if term in m["title"].lower()
                ],
            )
        if path == "/movie/lookup/tmdb":
            t = int(q["tmdbId"])
            if t not in MOVIES:
                return httpx.Response(404, json={"message": "Movie not found"})
            return httpx.Response(200, json=by_tmdb.get(t, deepcopy(MOVIES[t])))
        if path == "/movie" and method == "GET":
            if "tmdbId" not in q:
                return httpx.Response(200, json=list(self.radarr_library.values()))
            t = int(q["tmdbId"])
            return httpx.Response(200, json=[by_tmdb[t]] if t in by_tmdb else [])
        if path.startswith("/movie/") and method == "GET":
            m = self.radarr_library.get(int(path.split("/")[2]))
            if m is None:
                return httpx.Response(404, json={"message": "NotFound"})
            return httpx.Response(200, json=m)
        if path == "/movie" and method == "POST":
            m = deepcopy(body) | {"id": len(self.radarr_library) + 1, "hasFile": False}
            self.radarr_library[m["id"]] = m
            return httpx.Response(201, json=m)
        if path.startswith("/movie/") and method == "PUT":
            self.radarr_library[body["id"]] = body
            return httpx.Response(202, json=body)
        return httpx.Response(404, json={"message": f"no fake for {method} {path}"})

    def _sonarr(self, method, path, q, body):
        by_tvdb = {s["tvdbId"]: s for s in self.sonarr_library.values()}
        if path == "/history/series":
            sid, season = int(q["seriesId"]), q.get("seasonNumber")
            rows = [
                h
                for h in self.history["sonarr"]
                if h.get("seriesId") == sid and (season is None or h.get("seasonNumber") == int(season))
            ]
            return httpx.Response(200, json=rows)
        if path == "/episode" and method == "GET":
            eps = self.episodes.get(int(q["seriesId"]), [])
            if "seasonNumber" in q:
                eps = [e for e in eps if e["seasonNumber"] == int(q["seasonNumber"])]
            return httpx.Response(200, json=deepcopy(eps))
        if path == "/episode/monitor" and method == "PUT":
            wanted = set(body.get("episodeIds") or [])
            for eps in self.episodes.values():
                for e in eps:
                    if e["id"] in wanted:
                        e["monitored"] = bool(body.get("monitored"))
            return httpx.Response(202, json=[])
        if path == "/episodefile" and method == "GET":
            return httpx.Response(200, json=deepcopy(self.episode_files.get(int(q["seriesId"]), [])))
        if path == "/episodefile/bulk" and method == "DELETE":
            if self.no_bulk_delete:
                return httpx.Response(405, json={"message": "Method not allowed"})
            gone = set(body.get("episodeFileIds") or [])
            for sid, files in self.episode_files.items():
                self.episode_files[sid] = [f for f in files if f["id"] not in gone]
                for e in self.episodes.get(sid, []):
                    if e["episodeFileId"] in gone:
                        e.update(hasFile=False, episodeFileId=0)
            return httpx.Response(200, json={})
        if path.startswith("/episodefile/") and method == "DELETE":
            file_id = int(path.split("/")[2])
            for sid, files in self.episode_files.items():
                if any(f["id"] == file_id for f in files):
                    self.episode_files[sid] = [f for f in files if f["id"] != file_id]
                    for e in self.episodes.get(sid, []):
                        if e["episodeFileId"] == file_id:
                            e.update(hasFile=False, episodeFileId=0)
                    return httpx.Response(200, json={})
            return httpx.Response(404, json={"message": "NotFound"})
        if path == "/series/lookup":
            term = q.get("term", "").lower()
            if term.startswith("tvdb:"):
                t = int(term[5:])
                # Like Sonarr: the library's own show (with its id) when it's there.
                show = by_tvdb.get(t) or (deepcopy(SHOWS[t]) if t in SHOWS else None)
                found = [show] if show else []
                found = [
                    {
                        **h,
                        "seasons": [{k: v for k, v in s.items() if k != "statistics"} for s in h["seasons"]],
                    }
                    for h in found
                ]
                return httpx.Response(200, json=found)
            hits = [by_tvdb.get(t, deepcopy(s)) for t, s in SHOWS.items() if term in s["title"].lower()]
            # Real lookups don't carry season statistics.
            hits = [
                {**h, "seasons": [{k: v for k, v in s.items() if k != "statistics"} for s in h["seasons"]]}
                for h in hits
            ]
            return httpx.Response(200, json=hits)
        if path == "/series" and method == "GET":
            if "tvdbId" not in q:
                return httpx.Response(200, json=list(self.sonarr_library.values()))
            t = int(q["tvdbId"])
            return httpx.Response(200, json=[by_tvdb[t]] if t in by_tvdb else [])
        if path.startswith("/series/") and method == "GET":
            sid = int(path.split("/")[2])
            if sid not in self.sonarr_library:
                return httpx.Response(404, json={"message": "NotFound"})
            return httpx.Response(200, json=self.sonarr_library[sid])
        if path == "/series" and method == "POST":
            s = deepcopy(body) | {"id": len(self.sonarr_library) + 1}
            self.sonarr_library[s["id"]] = s
            for season, count in self.episodes_on_add.get(s["tvdbId"], {}).items():
                self.give_episodes(s, season, count, files=False)
            return httpx.Response(201, json=s)
        if path.startswith("/series/") and method == "PUT":
            self.sonarr_library[body["id"]] = body
            return httpx.Response(202, json=body)
        return httpx.Response(404, json={"message": f"no fake for {method} {path}"})
