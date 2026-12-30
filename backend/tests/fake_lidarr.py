"""A small in-memory Lidarr behind httpx.MockTransport, enough for
Requestarr's music lookups, adds, searches and the download queue, and a
small MusicBrainz for the albums and tracks of artists Lidarr doesn't have.
The artists and albums are made up; their ids look like MusicBrainz ids (an
artist id, and a release-group id per album)."""

from __future__ import annotations

import json
from copy import deepcopy

import httpx

LIDARR_URL = "http://lidarr.test:8686"
LIDARR_KEY = "llllllllllllllllllllllll"

ARTISTS = {
    "a1000000-0000-4000-8000-000000000001": {
        "artistName": "The Lantern Keepers",
        "foreignArtistId": "a1000000-0000-4000-8000-000000000001",
        "overview": "A made-up folk band from the coast.",
        "artistType": "Group",
        "disambiguation": "",
        "images": [{"coverType": "poster", "url": "/x.jpg", "remoteUrl": "https://img.test/keepers.jpg"}],
        "genres": ["Folk"],
    },
    "a1000000-0000-4000-8000-000000000002": {
        "artistName": "Mira Holt",
        "foreignArtistId": "a1000000-0000-4000-8000-000000000002",
        "overview": "A made-up singer.",
        "artistType": "Person",
        "disambiguation": "singer",
        "images": [],
        "genres": ["Pop"],
    },
}

# Release groups by id, each with its artist and track count.
ALBUMS = {
    "b2000000-0000-4000-8000-000000000001": {
        "title": "Salt and Cinder",
        "artist": "a1000000-0000-4000-8000-000000000001",
        "albumType": "Album",
        "secondaryTypes": [],
        "releaseDate": "2015-03-02T00:00:00Z",
        "tracks": 10,
    },
    "b2000000-0000-4000-8000-000000000002": {
        "title": "The Drowned Bell",
        "artist": "a1000000-0000-4000-8000-000000000001",
        "albumType": "Album",
        "secondaryTypes": [],
        "releaseDate": "2018-09-14T00:00:00Z",
        "tracks": 12,
    },
    "b2000000-0000-4000-8000-000000000003": {
        "title": "Harbor Lights",
        "artist": "a1000000-0000-4000-8000-000000000001",
        "albumType": "EP",
        "secondaryTypes": [],
        "releaseDate": "2019-05-01T00:00:00Z",
        "tracks": 4,
    },
    "b2000000-0000-4000-8000-000000000004": {
        "title": "Live at the Pier",
        "artist": "a1000000-0000-4000-8000-000000000001",
        "albumType": "Album",
        "secondaryTypes": ["Live"],
        "releaseDate": "2020-01-10T00:00:00Z",
        "tracks": 14,
    },
    "b2000000-0000-4000-8000-000000000005": {
        "title": "Glass",
        "artist": "a1000000-0000-4000-8000-000000000002",
        "albumType": "Album",
        "secondaryTypes": [],
        "releaseDate": "2021-06-04T00:00:00Z",
        "tracks": 11,
    },
}


# Standard: albums and EPs, studio ones only. Everything: all of it.
METADATA_PROFILES = [
    {
        "id": 1,
        "name": "Standard",
        "primaryAlbumTypes": [
            {"albumType": {"id": 0, "name": "Album"}, "allowed": True},
            {"albumType": {"id": 1, "name": "EP"}, "allowed": True},
            {"albumType": {"id": 2, "name": "Single"}, "allowed": False},
        ],
        "secondaryAlbumTypes": [
            {"albumType": {"id": 0, "name": "Studio"}, "allowed": True},
            {"albumType": {"id": 6, "name": "Live"}, "allowed": False},
        ],
    },
    {
        "id": 2,
        "name": "Everything",
        "primaryAlbumTypes": [
            {"albumType": {"id": 0, "name": "Album"}, "allowed": True},
            {"albumType": {"id": 1, "name": "EP"}, "allowed": True},
            {"albumType": {"id": 2, "name": "Single"}, "allowed": True},
        ],
        "secondaryAlbumTypes": [
            {"albumType": {"id": 0, "name": "Studio"}, "allowed": True},
            {"albumType": {"id": 6, "name": "Live"}, "allowed": True},
        ],
    },
]


class FakeMusicBrainz:
    """Release groups by artist and releases by release group, from ALBUMS
    (plus a single Lidarr's lookups don't know)."""

    SINGLE = {
        "id": "b2000000-0000-4000-8000-000000000009",
        "title": "Lantern Song",
        "primary-type": "Single",
        "secondary-types": [],
        "first-release-date": "2014-11-01",
    }

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.down = False
        self.page: bool | int = False  # answers with a web page (a browser check); an int: its status

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        if self.page:
            self.calls.append((request.url.path, dict(request.url.params)))
            return httpx.Response(
                200 if self.page is True else self.page,
                headers={"content-type": "text/html"},
                content=b"<html>Verifying</html>",
            )
        assert request.url.host == "musicbrainz.org"
        # MusicBrainz blocks clients without a name and a contact address.
        agent = request.headers["User-Agent"]
        assert agent.startswith("Requestarr/") and agent.endswith(" ( https://requestarr.app )"), agent
        path = request.url.path.removeprefix("/ws/2")
        q = dict(request.url.params)
        self.calls.append((path, q))
        if path == "/release-group":
            groups = [
                {
                    "id": mbid,
                    "title": a["title"],
                    "primary-type": a["albumType"],
                    "secondary-types": a["secondaryTypes"],
                    "first-release-date": a["releaseDate"][:10],
                }
                for mbid, a in ALBUMS.items()
                if a["artist"] == q["artist"]
            ]
            if q["artist"] == "a1000000-0000-4000-8000-000000000001":
                groups.append(dict(self.SINGLE))
            return httpx.Response(200, json={"release-group-count": len(groups), "release-groups": groups})
        if path == "/release":
            info = ALBUMS.get(q["release-group"])
            if info is None:
                return httpx.Response(200, json={"releases": []})
            tracks = [
                {"position": i, "title": f"Song {i}", "length": 180_000} for i in range(1, info["tracks"] + 1)
            ]
            return httpx.Response(
                200,
                json={
                    "releases": [
                        {
                            "status": "Bootleg",
                            "date": "2000-01-01",
                            "media": [{"position": 1, "track-count": 1, "tracks": tracks[:1]}],
                        },
                        {
                            "status": "Official",
                            "date": info["releaseDate"][:10],
                            "media": [{"position": 1, "track-count": len(tracks), "tracks": tracks}],
                        },
                    ]
                },
            )
        return httpx.Response(404, json={"error": "Not Found"})


def _stats(files: int, total: int) -> dict:
    return {
        "trackFileCount": files,
        "trackCount": total,
        "totalTrackCount": total,
        "sizeOnDisk": files * 30_000_000,
        "percentOfTracks": round(100 * files / total, 1) if total else 0,
    }


class FakeLidarr:
    def __init__(self, host: str = "lidarr.test"):
        self.host = host  # a second Lidarr answers at another address
        # Real Lidarr may leave the artist out of its album list.
        self.nest_artist = True
        self.artists: dict[int, dict] = {}  # Lidarr's own artists, by Lidarr id
        self.albums: dict[int, dict] = {}  # Lidarr's own albums, by Lidarr id
        self.files: dict[str, int] = {}  # tracks on disk, by album (release-group) id
        self.calls: list[tuple[str, str, dict | None]] = []  # (method, path, body)
        self.commands: list[dict] = []
        # Albums an artist's metadata profile leaves out when Lidarr reads the artist.
        self.left_out: set[str] = set()
        # Lidarr takes a while to add an artist: until finish_adding(), a new
        # artist keeps its add options and has no albums yet.
        self.slow = False
        self.queue: list[dict] = []  # {"albumId": Lidarr album id, "sizeleft": ..., ...}
        self.tags: list[dict] = []
        self.down = False
        # Problem fixes: when each album's track files came in, Lidarr's
        # history, the grabs marked failed, and the releases an
        # interactive search finds.
        self.file_dates: dict[str, str] = {}
        self.history: list[dict] = []
        self.failed: list[int] = []
        self.releases: list[dict] = []
        self.grabbed: list[dict] = []

    # --- helpers for tests ---

    def have_album(self, album_mbid: str, tracks: int | None = None, *, monitored: bool = True) -> dict:
        """Lidarr has this album (and its artist), with ``tracks`` on disk
        (all of them when left out)."""
        artist = self._add_artist(ALBUMS[album_mbid]["artist"], monitored=True)
        album = self._album_for(artist, album_mbid, monitored=monitored)
        self.files[album_mbid] = ALBUMS[album_mbid]["tracks"] if tracks is None else tracks
        return album

    def track_files(self, album: dict) -> list[dict]:
        mbid = album["foreignAlbumId"]
        name = ARTISTS[ALBUMS[mbid]["artist"]]["artistName"]
        return [
            {
                "id": album["id"] * 1000 + i,
                "albumId": album["id"],
                "path": f"/music/{name}/{album['title']}/{i:02d} - Track {i}.flac",
                "dateAdded": self.file_dates.get(mbid, "2026-01-01T00:00:00Z"),
            }
            for i in range(1, self.files.get(mbid, 0) + 1)
        ]

    def posts(self, path: str) -> list[dict]:
        return [b for m, p, b in self.calls if m == "POST" and p == path]

    # --- the library ---

    def _add_artist(self, artist_mbid: str, **fields) -> dict:
        """An artist joins the library with all its albums, none watched
        (Lidarr reads them right after adding the artist)."""
        for a in self.artists.values():
            if a["foreignArtistId"] == artist_mbid:
                return a
        new_id = len(self.artists) + 1
        artist = {
            **deepcopy(ARTISTS[artist_mbid]),
            "id": new_id,
            "mbId": artist_mbid,
            "qualityProfileId": 1,
            "metadataProfileId": 1,
            "rootFolderPath": "/music",
            "path": f"/music/{ARTISTS[artist_mbid]['artistName']}",
            "monitorNewItems": "none",
            "tags": [],
            **fields,
        }
        self.artists[new_id] = artist
        if not artist.get("addOptions"):
            self._read_albums(artist)
        return artist

    def _read_albums(self, artist: dict) -> None:
        for album_mbid, info in ALBUMS.items():
            if info["artist"] == artist["foreignArtistId"] and album_mbid not in self.left_out:
                self._album_for(artist, album_mbid, monitored=False)

    def finish_adding(self) -> None:
        """What Lidarr does once it has read a new artist and looked at its
        folder: only the albums asked for at the start stay watched."""
        for artist in self.artists.values():
            options = artist.pop("addOptions", None)
            if not options:
                continue
            self._read_albums(artist)
            wanted = set(options.get("albumsToMonitor") or [])
            for album in self.albums.values():
                if album["artistId"] == artist["id"]:
                    album["monitored"] = options.get("monitor") == "all" or album["foreignAlbumId"] in wanted

    def _album_for(self, artist: dict, album_mbid: str, *, monitored: bool) -> dict:
        for a in self.albums.values():
            if a["foreignAlbumId"] == album_mbid:
                a["monitored"] = a["monitored"] or monitored
                return a
        new_id = len(self.albums) + 1
        album = self._album_out(album_mbid) | {"id": new_id, "artistId": artist["id"], "monitored": monitored}
        self.albums[new_id] = album
        return album

    def _album_out(self, album_mbid: str) -> dict:
        info = ALBUMS[album_mbid]
        artist = ARTISTS[info["artist"]]
        return {
            "title": info["title"],
            "foreignAlbumId": album_mbid,
            "albumType": info["albumType"],
            "secondaryTypes": list(info["secondaryTypes"]),
            "releaseDate": info["releaseDate"],
            "overview": "",
            "images": [
                {"coverType": "cover", "url": "/c.jpg", "remoteUrl": f"https://img.test/{album_mbid}.jpg"}
            ],
            "artist": {"artistName": artist["artistName"], "foreignArtistId": info["artist"]},
            "releases": [
                {"foreignReleaseId": f"r-{album_mbid}", "trackCount": info["tracks"], "monitored": True}
            ],
            "monitored": False,
        }

    def _album_now(self, album: dict) -> dict:
        out = deepcopy(album)
        mbid = album["foreignAlbumId"]
        out["statistics"] = _stats(self.files.get(mbid, 0), ALBUMS[mbid]["tracks"])
        if not album.get("monitored"):
            # Lidarr counts only an unmonitored album's tracks on disk here.
            out["statistics"]["trackCount"] = out["statistics"]["trackFileCount"]
        if not self.nest_artist:
            out.pop("artist", None)
        return out

    # --- transport ---

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        if request.url.host != self.host:
            raise httpx.ConnectError("no such host", request=request)
        if request.headers.get("X-Api-Key") != LIDARR_KEY:
            return httpx.Response(401, json={"message": "Unauthorized"})
        path = request.url.path.removeprefix("/api/v1")
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, path, body))
        q = request.url.params
        method = request.method
        if path == "/system/status":
            return httpx.Response(200, json={"appName": "Lidarr", "version": "3.1.6"})
        if path == "/rootfolder":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "path": "/music",
                        "freeSpace": 10,
                        "defaultQualityProfileId": 1,
                        "defaultMetadataProfileId": 1,
                    }
                ],
            )
        if path == "/qualityprofile":
            return httpx.Response(
                200,
                json=[{"id": 1, "name": "Lossless"}, {"id": 4, "name": "FLAC preferred, MP3 320 allowed"}],
            )
        if path == "/metadataprofile":
            return httpx.Response(200, json=deepcopy(METADATA_PROFILES))
        if path == "/tag" and method == "GET":
            return httpx.Response(200, json=deepcopy(self.tags))
        if path == "/tag" and method == "POST":
            tag = {"id": len(self.tags) + 1, "label": (body or {}).get("label", "")}
            self.tags.append(tag)
            return httpx.Response(201, json=tag)
        if path == "/command" and method == "POST":
            self.commands.append(body)
            return httpx.Response(201, json={"id": len(self.commands), "name": body.get("name")})
        if path == "/queue/details":
            items = deepcopy(self.queue)
            if "albumIds" in q:
                items = [i for i in items if i.get("albumId") == int(q["albumIds"])]
            for i in items:
                album = self.albums.get(i.get("albumId"))
                i["album"] = {"foreignAlbumId": album["foreignAlbumId"]} if album else None
            return httpx.Response(200, json=items)
        if path == "/track":
            album = self.albums.get(int(q.get("albumId", 0)))
            if album is None:
                return httpx.Response(200, json=[])
            have = self.files.get(album["foreignAlbumId"], 0)
            n = ALBUMS[album["foreignAlbumId"]]["tracks"]
            return httpx.Response(
                200,
                json=[
                    {
                        "trackNumber": str(i),
                        "absoluteTrackNumber": i,
                        "mediumNumber": 1,
                        "title": f"Track {i}",
                        "duration": 200_000,
                        "hasFile": i <= have,
                        "id": album["id"] * 100 + i,
                        "trackFileId": album["id"] * 1000 + i if i <= have else 0,
                    }
                    for i in range(1, n + 1)
                ],
            )
        if path == "/queue":
            page, size = int(q.get("page", 1)), int(q.get("pageSize", 10))
            records = deepcopy(self.queue[(page - 1) * size : page * size])
            return httpx.Response(
                200,
                json={"page": page, "pageSize": size, "totalRecords": len(self.queue), "records": records},
            )
        if path == "/artist/lookup":
            term = q.get("term", "").lower()
            if term.startswith("lidarr:"):
                found = [m for m in ARTISTS if m == term.removeprefix("lidarr:")]
            else:
                found = [m for m, a in ARTISTS.items() if term and term in a["artistName"].lower()]
            have = {a["foreignArtistId"]: a for a in self.artists.values()}
            return httpx.Response(200, json=[deepcopy(have.get(m) or ARTISTS[m]) for m in found])
        if path == "/album/lookup":
            term = q.get("term", "").lower()
            if term.startswith("lidarr:"):
                found = [m for m in ALBUMS if m == term.removeprefix("lidarr:")]
            else:
                found = [
                    m
                    for m, a in ALBUMS.items()
                    if term
                    and (term in a["title"].lower() or term in ARTISTS[a["artist"]]["artistName"].lower())
                ]
            have = {a["foreignAlbumId"]: a for a in self.albums.values()}
            return httpx.Response(
                200, json=[self._album_now(have[m]) if m in have else self._album_out(m) for m in found]
            )
        if path == "/artist" and method == "GET":
            return httpx.Response(200, json=[deepcopy(a) for a in self.artists.values()])
        if path.startswith("/artist/") and method == "GET":
            artist = self.artists.get(int(path.rsplit("/", 1)[1]))
            return (
                httpx.Response(200, json=deepcopy(artist))
                if artist
                else httpx.Response(404, json={"message": "NotFound"})
            )
        if path == "/artist" and method == "POST":
            mbid = body.get("foreignArtistId")
            if mbid not in ARTISTS:
                return httpx.Response(400, json=[{"errorMessage": "Artist not found"}])
            if any(a["foreignArtistId"] == mbid for a in self.artists.values()):
                return httpx.Response(400, json=[{"errorMessage": "This artist has already been added"}])
            fields = {
                k: body[k]
                for k in (
                    "qualityProfileId",
                    "metadataProfileId",
                    "rootFolderPath",
                    "monitored",
                    "monitorNewItems",
                    "tags",
                )
                if k in body
            }
            options = body.get("addOptions") or {}
            artist = self._add_artist(mbid, **fields, addOptions=deepcopy(options))
            if not self.slow:
                self.finish_adding()
            return httpx.Response(201, json=deepcopy(artist))
        if path.startswith("/artist/") and method == "PUT":
            artist = self.artists[int(path.rsplit("/", 1)[1])]
            artist.update({k: v for k, v in body.items() if k != "id"})
            return httpx.Response(202, json=deepcopy(artist))
        if path == "/album" and method == "GET":
            albums = list(self.albums.values())
            if "artistId" in q:
                albums = [a for a in albums if a["artistId"] == int(q["artistId"])]
            if "foreignAlbumId" in q:
                albums = [a for a in albums if a["foreignAlbumId"] == q["foreignAlbumId"]]
            return httpx.Response(200, json=[self._album_now(a) for a in albums])
        if path == "/album" and method == "POST":
            mbid = body.get("foreignAlbumId")
            if mbid not in ALBUMS:
                return httpx.Response(400, json=[{"errorMessage": "Album not found"}])
            artist_mbid = (body.get("artist") or {}).get("foreignArtistId")
            artist = self._add_artist(artist_mbid, monitored=True)
            album = self._album_for(artist, mbid, monitored=bool(body.get("monitored", True)))
            return httpx.Response(201, json=self._album_now(album))
        if path == "/trackfile" and method == "GET":
            album = self.albums.get(int(q.get("albumId", 0)))
            return httpx.Response(200, json=self.track_files(album) if album else [])
        if path.startswith("/trackfile/") and method == "DELETE":
            album = self.albums.get(int(path.rsplit("/", 1)[1]) // 1000)
            if album is None:
                return httpx.Response(404, json={"message": "NotFound"})
            mbid = album["foreignAlbumId"]
            self.files[mbid] = max(0, self.files.get(mbid, 0) - 1)
            return httpx.Response(200, json={})
        if path == "/history/artist":
            rows = [h for h in self.history if h.get("artistId") == int(q.get("artistId", 0))]
            if "albumId" in q:
                rows = [h for h in rows if h.get("albumId") == int(q["albumId"])]
            return httpx.Response(200, json=deepcopy(rows))
        if path.startswith("/history/failed/") and method == "POST":
            self.failed.append(int(path.rsplit("/", 1)[1]))
            return httpx.Response(200, json={})
        if path == "/release" and method == "GET":
            rows = [r for r in self.releases if r.get("albumId") == int(q.get("albumId", 0))]
            return httpx.Response(200, json=deepcopy(rows))
        if path == "/release" and method == "POST":
            self.grabbed.append(body)
            return httpx.Response(200, json={})
        if path.startswith("/album/") and path.rsplit("/", 1)[1].isdigit() and method == "GET":
            album = self.albums.get(int(path.rsplit("/", 1)[1]))
            return (
                httpx.Response(200, json=self._album_now(album))
                if album
                else httpx.Response(404, json={"message": "NotFound"})
            )
        if path == "/album/monitor" and method == "PUT":
            for album_id in body.get("albumIds") or []:
                self.albums[album_id]["monitored"] = bool(body.get("monitored"))
            return httpx.Response(202)
        return httpx.Response(404, json={"message": f"No fake for {method} {path}"})
