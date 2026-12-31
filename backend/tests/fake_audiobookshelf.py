"""A made-up Audiobookshelf for the podcast tests: its /status, /api/me,
podcast libraries, podcast search (Apple's directory, made up here too),
adding a podcast, its media settings, reading a feed and downloading
episodes. Errors are short plain text, as Audiobookshelf's are."""

from __future__ import annotations

import json
import re

import httpx

ABS_URL = "http://shelf.test:13378"
ABS_KEY = "made-up-shelf-key-for-tests"

FEED_HARBOR = "https://feeds.example.test/harbor-talk.xml"
FEED_NIGHTS = "https://feeds.example.test/harbor-nights.xml"
FEED_GARDEN = "https://feeds.example.test/garden-hour.xml"

DIRECTORY = [
    {
        "id": 1001,
        "artistId": 501,
        "title": "Harbor Talk",
        "artistName": "Bay Radio",
        "description": "<p>Talk from the harbor.</p>",
        "descriptionPlain": "Talk from the harbor.",
        "releaseDate": "2026-12-20T08:00:00Z",
        "genres": ["Society & Culture", "Podcasts"],
        "cover": "https://covers.example.test/1001.jpg",
        "trackCount": 120,
        "feedUrl": FEED_HARBOR,
        "pageUrl": "https://podcasts.example.test/1001",
        "explicit": False,
    },
    {
        "id": 1002,
        "artistId": 502,
        "title": "Harbor Nights: After Dark",
        "artistName": "Late Crew",
        "description": "Stories after dark.",
        "descriptionPlain": "Stories after dark.",
        "releaseDate": "2026-12-18T08:00:00Z",
        "genres": ["Comedy", "Podcasts"],
        "cover": "https://covers.example.test/1002.jpg",
        "trackCount": 40,
        "feedUrl": FEED_NIGHTS,
        "pageUrl": "https://podcasts.example.test/1002",
        "explicit": True,
    },
    {
        "id": 1003,
        "artistId": 503,
        "title": "Garden Hour",
        "artistName": "Green Folk",
        "description": "Plants.",
        "descriptionPlain": "Plants.",
        "releaseDate": "2026-12-01T08:00:00Z",
        "genres": ["Leisure", "Podcasts"],
        "cover": "https://covers.example.test/1003.jpg",
        "trackCount": 12,
        "feedUrl": FEED_GARDEN,
        "pageUrl": "https://podcasts.example.test/1003",
        "explicit": False,
    },
    # No feed: it can't be added, so it isn't shown.
    {"id": 1004, "title": "Harbor Without A Feed", "artistName": "Nobody", "explicit": False},
]


def episodes_of(feed: str, n: int = 5) -> list[dict]:
    """A feed's episodes, oldest first (as a feed may list them)."""
    return [
        {
            "title": f"Episode {i}",
            "description": f"Episode {i} of {feed}",
            "pubDate": f"Mon, {i:02d} Dec 2026 08:00:00 GMT",
            "publishedAt": 1_796_000_000_000 + i * 86_400_000,
            "enclosure": {"url": f"{feed}.ep{i}.mp3", "type": "audio/mpeg", "length": "1000"},
            "guid": f"{feed}#{i}",
        }
        for i in range(1, n + 1)
    ]


class FakeShelf:
    def __init__(self):
        self.user_type = "admin"
        self.libraries = [
            {
                "id": "lib-pods",
                "name": "Podcasts",
                "mediaType": "podcast",
                "folders": [
                    {"id": "fold-1", "fullPath": "/podcasts"},
                    {"id": "fold-2", "fullPath": "/more/"},
                ],
            },
            {
                "id": "lib-books",
                "name": "Books",
                "mediaType": "book",
                "folders": [{"id": "fold-b", "fullPath": "/b"}],
            },
        ]
        self.directory = [dict(d) for d in DIRECTORY]
        # Item id -> {id, libraryId, folderId, path, media: {metadata, episodes, ...}}
        self.items: dict[str, dict] = {}
        self.feeds: dict[str, list[dict]] = {
            f: episodes_of(f) for f in (FEED_HARBOR, FEED_NIGHTS, FEED_GARDEN)
        }
        self.calls: list[tuple[str, str, object, dict, dict]] = []  # (method, path, body, params, headers)
        self.down = False

    # --- helpers for tests ---

    def shelve(
        self, pid: int | None, title: str, feed: str, *, episodes: int = 0, library="lib-pods", explicit=False
    ) -> str:
        """A podcast someone added in Audiobookshelf, with ``episodes`` on disk."""
        item_id = f"li-{len(self.items) + 1}"
        md = {"title": title, "feedUrl": feed, "explicit": explicit}
        if pid is not None:
            md["itunesId"] = str(pid)
        self.items[item_id] = {
            "id": item_id,
            "libraryId": library,
            "folderId": "fold-1",
            "path": f"/podcasts/{title}",
            "mediaType": "podcast",
            "media": {
                "metadata": md,
                "episodes": [{"id": f"ep-{i}"} for i in range(episodes)],
                "autoDownloadEpisodes": False,
                "maxEpisodesToKeep": 0,
                "maxNewEpisodesToDownload": 3,
            },
        }
        return item_id

    def sent(self, method: str, path: str) -> list:
        return [b for m, p, b, _, _ in self.calls if m == method and p == path]

    def searches(self) -> list[dict]:
        return [q for m, p, _, q, _ in self.calls if m == "GET" and p == "/api/search/podcast"]

    # --- transport ---

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != "shelf.test":
            raise httpx.ConnectError("no such host", request=request)
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        path = request.url.path
        q = dict(request.url.params)
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, path, body, q, dict(request.headers)))
        if path == "/status":
            return httpx.Response(
                200, json={"app": "audiobookshelf", "serverVersion": "2.30.0", "isInit": True}
            )
        if not path.startswith("/api/"):
            return httpx.Response(404, text="<pre>Cannot GET</pre>")
        if request.headers.get("Authorization") != f"Bearer {ABS_KEY}":
            return httpx.Response(401, text="Unauthorized")
        return self._api(request.method, path.removeprefix("/api"), q, body)

    def _minified(self, item: dict) -> dict:
        media = item["media"]
        return {
            "id": item["id"],
            "libraryId": item["libraryId"],
            "path": item["path"],
            "mediaType": "podcast",
            "media": {"metadata": media["metadata"], "numEpisodes": len(media["episodes"])},
        }

    def _api(self, method: str, path: str, q: dict, body) -> httpx.Response:
        admin = self.user_type in ("admin", "root")
        if path == "/me" and method == "GET":
            return httpx.Response(200, json={"id": "u-1", "username": "shelf", "type": self.user_type})
        if path == "/libraries" and method == "GET":
            return httpx.Response(200, json={"libraries": self.libraries})
        if path == "/search/podcast" and method == "GET":
            words = (q.get("term") or "").casefold().split()
            found = [d for d in self.directory if all(w in d["title"].casefold() for w in words)]
            return httpx.Response(200, json=found)
        m = re.fullmatch(r"/libraries/([\w-]+)/items", path)
        if m and method == "GET":
            rows = [self._minified(i) for i in self.items.values() if i["libraryId"] == m.group(1)]
            return httpx.Response(200, json={"results": rows, "total": len(rows)})
        m = re.fullmatch(r"/items/([\w-]+)", path)
        if m and method == "GET":
            item = self.items.get(m.group(1))
            return httpx.Response(200, json=item) if item else httpx.Response(404, text="Not Found")
        m = re.fullmatch(r"/items/([\w-]+)/media", path)
        if m and method == "PATCH":
            item = self.items.get(m.group(1))
            if not item:
                return httpx.Response(404, text="Not Found")
            item["media"].update(body)
            return httpx.Response(200, json={"updated": True, "libraryItem": item})
        if path == "/podcasts" and method == "POST":
            return self._create(body, admin)
        if path == "/podcasts/feed" and method == "POST":
            if not admin:
                return httpx.Response(403, text="Forbidden")
            episodes = self.feeds.get(body.get("rssFeed"))
            if episodes is None:
                return httpx.Response(404, text="Podcast RSS feed request failed or invalid response data")
            return httpx.Response(
                200, json={"podcast": {"metadata": {"feedUrl": body["rssFeed"]}, "episodes": episodes}}
            )
        m = re.fullmatch(r"/podcasts/([\w-]+)/download-episodes", path)
        if m and method == "POST":
            item = self.items.get(m.group(1))
            if not item:
                return httpx.Response(404, text="Not Found")
            if not isinstance(body, list) or not body:
                return httpx.Response(400, text="Bad Request")
            item["media"]["episodes"] += [{"id": e["guid"]} for e in body]
            return httpx.Response(200, text="OK")
        return httpx.Response(404, text=f"<pre>Cannot {method} {path}</pre>")

    def _create(self, body: dict, admin: bool) -> httpx.Response:
        if not admin:
            return httpx.Response(403, text="Forbidden")
        media = body.get("media") or {}
        if not media.get("metadata"):
            return httpx.Response(400, text='Invalid request body. "media" and "media.metadata" are required')
        lib = next((lib for lib in self.libraries if lib["id"] == body.get("libraryId")), None)
        if lib is None:
            return httpx.Response(404, text="Library not found")
        folder = next((f for f in lib["folders"] if f["id"] == body.get("folderId")), None)
        if folder is None:
            return httpx.Response(404, text="Folder not found")
        path = body.get("path") or ""
        if not path.startswith(folder["fullPath"].rstrip("/") + "/"):
            return httpx.Response(400, text="Podcast path must be inside the selected library folder")
        if any(i["path"] == path for i in self.items.values()):
            return httpx.Response(400, text="Podcast already exists")
        item_id = f"li-{len(self.items) + 1}"
        self.items[item_id] = {
            "id": item_id,
            "libraryId": lib["id"],
            "folderId": folder["id"],
            "path": path,
            "mediaType": "podcast",
            "media": {
                "metadata": media["metadata"],
                "episodes": [],
                "autoDownloadEpisodes": bool(media.get("autoDownloadEpisodes")),
                "maxEpisodesToKeep": 0,
                "maxNewEpisodesToDownload": 3,
            },
        }
        return httpx.Response(200, json=self.items[item_id])
