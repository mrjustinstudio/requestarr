"""A small in-memory Bindarr and Arcadarr behind httpx.MockTransport, enough
for Requestarr's searches, lookups, adds and "search now" calls."""

from __future__ import annotations

import json
from copy import deepcopy

import httpx

BINDARR_URL = "http://bindarr.test:8000"
ARCADARR_URL = "http://arcadarr.test:6502"
BINDARR_KEY = "bbbbbbbbbbbbbbbbbbbbbbbb"
ARCADARR_KEY = "aaaaaaaaaaaaaaaaaaaaaaaa"

BOOKS = {
    "gb-1": {
        "provider": "google_books",
        "foreign_id": "gb-1",
        "title": "Hyperion",
        "authors": ["Dan Simmons"],
        "isbn13": "9780553283686",
        "cover_url": "https://img.test/hyperion.jpg",
        "description": "Pilgrims travel to the Time Tombs.",
        "published_date": "1989-05-26",
    },
    "gb-2": {
        "provider": "google_books",
        "foreign_id": "gb-2",
        "title": "The Fall of Hyperion",
        "authors": ["Dan Simmons"],
        "published_date": "1990",
    },
}

# An author's books as Bindarr's /search/author gives them (from Hardcover),
# most read first.
AUTHOR = {
    "name": "Brandon Sanderson",
    "bio": "Writes long books.",
    "born_year": 1975,
    "death_year": None,
    "image": "https://img.test/sanderson.jpg",
}


def _hc(fid, title, series=None, position=None, **extra):
    return {
        "provider": "hardcover",
        "foreign_id": fid,
        "title": title,
        "authors": ["Brandon Sanderson"],
        "series": series,
        "series_position": position,
        "series_foreign_id": "99" if series == "Mistborn" else None,
        "cover_url": f"https://img.test/{fid}.jpg",
        "description": f"About {title}.",
        "published_date": "2006",
        "isbn13": None,
        **extra,
    }


AUTHOR_BOOKS = [
    _hc("hc-1", "The Final Empire", "Mistborn", 1.0, publisher="Tor", page_count=541, description="A thief."),
    _hc("hc-4", "Elantris"),
    _hc("hc-3", "The Hero of Ages", "Mistborn", 3.0),
    _hc("hc-2", "The Well of Ascension", "Mistborn", 2.0),
    # The only book of its series here: shown with the other books.
    _hc("hc-5", "Skyward", "Skyward", 1.0),
]


# A made-up series as Bindarr's /search/series gives it: five main books (the
# last isn't out yet), a short story and a box set.
def _lc(fid, title, position, kind="main", *, out=True, holds=None, series="Lantern Coast"):
    return {
        "kind": kind,
        "position": position,
        "holds": holds,
        "out": out,
        "book": {
            "provider": "hardcover",
            "foreign_id": fid,
            "title": title,
            "authors": ["Mira Holt"],
            "series": series,
            "series_position": position,
            "series_foreign_id": "7",
            "cover_url": f"https://img.test/{fid}.jpg",
            "description": f"About {title}.",
            "published_date": "2015-03-02" if out else "2031-05-01",
            "isbn13": None,
        },
    }


SERIES = {
    7: {
        "id": 7,
        "name": "Lantern Coast",
        "author": "Mira Holt",
        "readers": 2000,
        "books": [
            _lc("lc-1", "The Keeper's Daughter", 1.0),
            _lc("lc-2", "Salt and Cinder", 2.0),
            # Leads with another series of its own.
            _lc("lc-3", "The Drowned Bell", 3.0, series="Bell Stories"),
            _lc("lc-4", "Harbor of Glass", 4.0),
            _lc("lc-5", "The Last Tide", 5.0, out=False),
        ],
        "extras": [
            _lc("lc-6", "Three Lamps Burning", 2.5, "story"),
            _lc("lc-7", "Lantern Coast: Books 1-3", 1.0, "box", holds="1-3"),
        ],
    }
}
SERIES_BOOKS = [e["book"] for s in SERIES.values() for e in s["books"] + s["extras"]]

# Open Library's trending lists: (work, title, author, cover id).
TRENDING = {
    "daily": [
        ("OL17930368W", "Atomic Habits", "James Clear", 12539702),
        ("OL82563W", "Hyperion", "Dan Simmons", 1001),
        ("OL27448W", "The Lord of the Rings", "J.R.R. Tolkien", None),
    ],
    "weekly": [
        ("OL17930368W", "Atomic Habits", "James Clear", 12539702),
        ("OL1168083W", "Dune", "Frank Herbert", 2002),
    ],
}

PLATFORMS = [
    {"id": 1, "slug": "n64", "name": "Nintendo 64", "enabled": True},
    {"id": 2, "slug": "snes", "name": "Super Nintendo", "enabled": True},
    {"id": 3, "slug": "gb", "name": "Game Boy", "enabled": False},
]

GAMES = [
    {
        "provider": "igdb",
        "provider_id": "1074",
        "title": "Super Mario 64",
        "platform_slug": "n64",
        "release_date": "1996-06-23",
        "cover_url": "https://img.test/sm64.jpg",
    },
    {
        "provider": "igdb",
        "provider_id": "1070",
        "title": "Super Mario World",
        "platform_slug": "snes",
        "release_date": "1990-11-21",
    },
    # On a platform that's switched off in Arcadarr.
    {"provider": "igdb", "provider_id": "1071", "title": "Super Mario Land", "platform_slug": "gb"},
    # On a platform Arcadarr doesn't have.
    {"provider": "igdb", "provider_id": "1072", "title": "Super Mario Odyssey", "platform_slug": "switch"},
]


# Arcadarr's lists of every game for a system (No-Intro / Redump), by platform.
DAT = {
    "n64": [
        {
            "title": "Legend of Zelda, The - Ocarina of Time",
            "names": [
                "Legend of Zelda, The - Ocarina of Time (USA)",
                "Zelda no Densetsu - Toki no Ocarina (Japan)",
            ],
        },
        {"title": "Super Mario 64", "names": ["Super Mario 64 (USA)"]},
        {"title": "Mario Kart 64", "names": ["Mario Kart 64 (USA)"]},
    ],
    "snes": [{"title": "Super Mario World", "names": ["Super Mario World (USA)"]}],
}


def _norm(title: str) -> str:
    import re

    t = title.lower().replace("&", " and ")
    t = re.sub(r",\s*the(?=\s*(?:[-:]|$))", "", t)
    t = re.sub(r"^the\s+", "", t)
    return re.sub(r"[^a-z0-9]+", "", t)


class FakeApps:
    def __init__(self):
        # Bindarr: book id -> book
        self.books: dict[int, dict] = {}
        # Arcadarr: game id -> game
        self.games: dict[int, dict] = {}
        self.calls: list[tuple[str, str, str, dict | None, dict]] = []  # (app, method, path, body, params)
        self.down = False
        self.lookups_fail = False
        self.open_library_down = False
        self.match_missing = False  # an older Bindarr without /search/match
        self.author_missing = False  # an older Bindarr without /search/author
        self.series_missing = False  # an older Bindarr without /search/series
        self.series_busy = False  # Hardcover can't say now
        # Search again: book id -> [{format, name, release}], game id -> [{name, release}]
        self.book_files: dict[int, list[dict]] = {}
        self.game_files: dict[int, list[dict]] = {}
        self.no_search_again = False  # an older Bindarr / Arcadarr
        # Book id -> Bindarr's "searches" for it; a book that isn't here
        # answers as an older Bindarr does, without them.
        self.searches: dict[int, list[dict]] = {}
        self.games_read_only = False  # Arcadarr's library mounted read-only
        # Download queues: Bindarr's /queue/active ({book_id, progress,
        # eta_seconds, status}) and Arcadarr's /queue items ({game_id, ...}).
        self.book_queue: list[dict] = []
        self.game_queue: list[dict] = []

    # --- library helpers for tests ---

    def have_book(self, foreign_id: str, *, ebook=False, audiobook=False, want_ebook=True, monitored=True):
        src = BOOKS.get(foreign_id) or next(
            b for b in AUTHOR_BOOKS + SERIES_BOOKS if b["foreign_id"] == foreign_id
        )
        b = {
            "id": len(self.books) + 1,
            "provider": src["provider"],
            "foreign_id": foreign_id,
            "title": src["title"],
            "monitored": monitored,
            "want_ebook": want_ebook,
            "want_audiobook": False,
            "has_ebook": ebook,
            "has_audiobook": audiobook,
        }
        self.books[b["id"]] = b
        return b

    def have_game(self, provider_id: str, platform: str, *, status="owned", monitored=True):
        src = next(g for g in GAMES if g["provider_id"] == provider_id)
        pid = next(p["id"] for p in PLATFORMS if p["slug"] == platform)
        g = {
            "id": len(self.games) + 1,
            "title": src["title"],
            "platform_id": pid,
            "igdb_id": int(provider_id),
            "status": status,
            "monitored": monitored,
            "release_date": src.get("release_date"),
            "cover_url": src.get("cover_url"),
        }
        self.games[g["id"]] = g
        return g

    def sent(self, app: str, method: str, path: str) -> list[tuple[dict | None, dict]]:
        return [(b, q) for a, m, p, b, q in self.calls if a == app and m == method and p == path]

    # --- transport ---

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "openlibrary.org":
            return self._open_library(request)
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        app = {"bindarr.test": "bindarr", "arcadarr.test": "arcadarr"}.get(request.url.host)
        if app is None:
            raise httpx.ConnectError("no such host", request=request)
        path = request.url.path.removeprefix("/api")
        q = dict(request.url.params)
        body = json.loads(request.content) if request.content else None
        self.calls.append((app, request.method, path, body, q))
        open_paths = {"bindarr": {"/system/status"}, "arcadarr": {"/system/health"}}[app]
        key = BINDARR_KEY if app == "bindarr" else ARCADARR_KEY
        if path not in open_paths and request.headers.get("X-Api-Key") != key:
            return httpx.Response(401, json={"detail": "Authentication required"})
        if app == "bindarr":
            return self._bindarr(request.method, path, q, body)
        return self._arcadarr(request.method, path, q, body)

    # --- Open Library ---

    def _open_library(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(("openlibrary", request.method, request.url.path, None, dict(request.url.params)))
        if self.open_library_down:
            raise httpx.ConnectError("refused", request=request)
        period = request.url.path.removeprefix("/trending/").removesuffix(".json")
        works = [
            {
                "key": f"/works/{work}",
                "title": title,
                "author_name": [author],
                "first_publish_year": 2000,
                **({"cover_i": cover} if cover else {}),
            }
            for work, title, author, cover in TRENDING.get(period, [])
        ]
        return httpx.Response(200, json={"query": period, "works": works, "days": 1, "hours": 0})

    # --- Bindarr ---

    def _library_book(self, provider, foreign_id):
        for b in self.books.values():
            if b["provider"] == provider and b["foreign_id"] == foreign_id:
                return {
                    "book_id": b["id"],
                    "monitored": b["monitored"],
                    "status": "downloaded" if b["has_ebook"] else "wanted",
                    "want_ebook": b["want_ebook"],
                    "want_audiobook": b["want_audiobook"],
                    "has_ebook": b["has_ebook"],
                    "has_audiobook": b["has_audiobook"],
                }
        return None

    def _bindarr(self, method, path, q, body):
        if path == "/system/status":
            return httpx.Response(200, json={"app": "bindarr", "version": "0.6.0"})
        if path == "/wanted":
            return httpx.Response(200, json=[])
        if path == "/queue/active":
            return httpx.Response(200, json=deepcopy(self.book_queue))
        if path == "/search":
            term = q.get("q", "").lower()
            hits = [deepcopy(b) for b in BOOKS.values() if term in b["title"].lower()]
            if q.get("with_library") == "true":
                for h in hits:
                    h["library"] = self._library_book(h["provider"], h["foreign_id"])
            return httpx.Response(200, json={"query": term, "format": q.get("format"), "results": hits})
        if path == "/search/match" and method == "POST":
            if self.match_missing:
                return httpx.Response(404, json={"detail": "Not Found"})
            out = []
            for it in body["items"]:
                lib = self._library_book(it.get("provider"), it.get("foreign_id"))
                if lib is None and it.get("title"):
                    same = [x for x in self.books.values() if _norm(x["title"]) == _norm(it["title"])]
                    lib = self._library_book(same[0]["provider"], same[0]["foreign_id"]) if same else None
                out.append(lib)
            return httpx.Response(200, json={"results": out})
        if path == "/search/author":
            if self.author_missing:
                return httpx.Response(404, json={"detail": "Not Found"})
            if " ".join(q.get("name", "").casefold().split()) != "brandon sanderson":
                return httpx.Response(
                    200, json={"name": q.get("name"), "provider": None, "author": None, "results": []}
                )
            hits = [
                deepcopy(b) | {"library": self._library_book(b["provider"], b["foreign_id"])}
                for b in AUTHOR_BOOKS
            ]
            return httpx.Response(
                200, json={"name": q["name"], "provider": "hardcover", "author": AUTHOR, "results": hits}
            )
        if path.startswith("/search/series"):
            if self.series_missing:
                return httpx.Response(404, json={"detail": "Not Found"})
            if self.series_busy:
                return httpx.Response(503, json={"detail": "Hardcover didn't answer"})
            if path == "/search/series":
                term = q["q"].lower()
                hits = [
                    s
                    for s in SERIES.values()
                    if term in s["name"].lower()
                    or any(term in e["book"]["title"].lower() for e in s["books"])
                ]
                return httpx.Response(
                    200, json={"query": term, "provider": "hardcover", "results": deepcopy(hits)}
                )
            one = SERIES.get(int(path.rsplit("/", 1)[1]))
            if one is None:
                return httpx.Response(404, json={"detail": "series not found"})
            return httpx.Response(200, json=deepcopy(one))
        if path == "/search/lookup":
            if self.lookups_fail:
                return httpx.Response(502, json={"detail": "google_books lookup failed"})
            if q.get("provider") == "hardcover":
                known = AUTHOR_BOOKS + SERIES_BOOKS
                b = next((b for b in known if b["foreign_id"] == q.get("foreign_id")), None)
                if b is None:
                    return httpx.Response(404, json={"detail": "book not found at provider"})
                cand = {"provider": "hardcover", "foreign_id": b["foreign_id"], "title": b["title"]}
                lib = self._library_book("hardcover", b["foreign_id"])
                return httpx.Response(200, json={"candidate": cand, "library": lib})
            if q.get("provider") == "open_library":
                for works in TRENDING.values():
                    for work, title, _author, _cover in works:
                        if work == q.get("foreign_id"):
                            cand = {"provider": "open_library", "foreign_id": work, "title": title}
                            lib = self._library_book("open_library", work)
                            return httpx.Response(200, json={"candidate": cand, "library": lib})
                return httpx.Response(404, json={"detail": "book not found at provider"})
            b = BOOKS.get(q.get("foreign_id"))
            if b is None or q.get("provider") != "google_books":
                return httpx.Response(404, json={"detail": "book not found at provider"})
            # Like Open Library: a lookup gives less than a search.
            cand = {"provider": b["provider"], "foreign_id": b["foreign_id"], "title": b["title"]}
            lib = self._library_book(b["provider"], b["foreign_id"])
            if lib and lib["book_id"] in self.searches:
                lib["searches"] = deepcopy(self.searches[lib["book_id"]])
            return httpx.Response(200, json={"candidate": cand, "library": lib})
        if path in ("/ebooks", "/audiobooks") and method == "POST":
            fmt = path.strip("/")[:-1]
            existing = self._library_book(body["provider"], body["foreign_id"])
            if existing:
                b = self.books[existing["book_id"]]
            else:
                b = {
                    "id": len(self.books) + 1,
                    "provider": body["provider"],
                    "foreign_id": body["foreign_id"],
                    "title": body["title"],
                    "monitored": True,
                    "want_ebook": False,
                    "want_audiobook": False,
                    "has_ebook": False,
                    "has_audiobook": False,
                }
                self.books[b["id"]] = b
            b[f"want_{fmt}"] = True
            if body.get("also_audiobook"):
                b["want_audiobook"] = True
            if body.get("also_ebook"):
                b["want_ebook"] = True
            return httpx.Response(200, json=b)
        if path.startswith("/ebooks/") and method == "GET":
            b = self.books.get(int(path.split("/")[2]))
            if b is None:
                return httpx.Response(404, json={"detail": "Book not found"})
            status = b.get("status") or ("downloaded" if b["has_ebook"] or b["has_audiobook"] else "wanted")
            more = {"searches": deepcopy(self.searches[b["id"]])} if b["id"] in self.searches else {}
            return httpx.Response(200, json=b | {"status": status} | more)
        if path.startswith("/ebooks/") and method == "PATCH":
            b = self.books[int(path.split("/")[2])]
            b.update(body)
            return httpx.Response(200, json=b)
        if path == "/wanted/bulk/search" and method == "POST":
            return httpx.Response(200, json={"queued": len(body["book_ids"])})
        if path.startswith("/books/") and path.endswith(("/files", "/search-again")):
            if self.no_search_again:
                return httpx.Response(404, json={"detail": "Not Found"})
            bid = int(path.split("/")[2])
            if bid not in self.book_files:
                return httpx.Response(404, json={"detail": "book not found"})
            files = self.book_files[bid]
            if path.endswith("/files"):
                return httpx.Response(200, json={"book_id": bid, "title": "A book", "files": deepcopy(files)})
            f = next((f for f in files if f["format"] == body["format"]), None)
            if f is None:
                return httpx.Response(404, json={"detail": f"Bindarr has no {body['format']} of that book."})
            files.remove(f)
            return httpx.Response(
                200, json={"blocked": f.get("release"), "deleted": f["name"], "searching": True}
            )
        return httpx.Response(404, json={"detail": f"no fake for {method} {path}"})

    # --- Arcadarr ---

    def _game_match(self, cand):
        pid = next((p["id"] for p in PLATFORMS if p["slug"] == cand.get("platform_slug")), None)
        for g in self.games.values():
            if g["platform_id"] == pid and (
                str(g["igdb_id"]) == cand["provider_id"] or g["title"].lower() == cand["title"].lower()
            ):
                return g
        return None

    def _annotated(self, cand):
        c = deepcopy(cand) | {"game_id": None, "game_status": None, "game_monitored": None}
        g = self._game_match(c)
        if g:
            c |= {"game_id": g["id"], "game_status": g["status"], "game_monitored": g["monitored"]}
        return c

    def _arcadarr(self, method, path, q, body):
        if path == "/system/health":
            return httpx.Response(200, json={"status": "ok", "version": "0.0.1", "checks": {}})
        if path == "/platforms":
            return httpx.Response(200, json=[p | {"game_count": 0} for p in PLATFORMS])
        if path == "/queue":
            return httpx.Response(200, json={"client": "qbittorrent", "items": deepcopy(self.game_queue)})
        if path == "/search":
            term = q.get("q", "").lower()
            plat = q.get("platform")
            cands = [
                self._annotated(g)
                for g in GAMES
                if term in g["title"].lower() and plat in (None, g["platform_slug"])
            ]
            library = [g for g in self.games.values() if term in g["title"].lower()]
            return httpx.Response(200, json={"library": library, "candidates": cands})
        if path == "/metadata/lookup":
            src = next((g for g in GAMES if g["provider_id"] == q.get("provider_id")), None)
            if src is None or q.get("provider") != "igdb":
                return httpx.Response(404, json={"detail": "Candidate not found at provider"})
            cand = deepcopy(src)
            if q.get("platform"):
                cand["platform_slug"] = q["platform"]
            return httpx.Response(200, json=self._annotated(cand))
        if path == "/games" and method == "POST":
            src = next(g for g in GAMES if g["provider_id"] == body["provider_id"])
            pid = next(p["id"] for p in PLATFORMS if p["slug"] == body["platform_slug"])
            g = {
                "id": len(self.games) + 1,
                "title": src["title"],
                "platform_id": pid,
                "igdb_id": int(body["provider_id"]),
                "status": "wanted",
                "monitored": body.get("monitored", True),
            }
            self.games[g["id"]] = g
            return httpx.Response(201, json=g)
        if path.startswith("/platforms/") and path.endswith("/completeness") and method == "GET":
            slug = path.split("/")[2]
            pid = next((p["id"] for p in PLATFORMS if p["slug"] == slug), None)
            if pid is None:
                return httpx.Response(404, json={"detail": "Platform not found"})
            items = []
            for d in DAT.get(slug, []):
                game = next(
                    (
                        g
                        for g in self.games.values()
                        if g["platform_id"] == pid and _norm(g["title"]) == _norm(d["title"])
                    ),
                    None,
                )
                status = "missing" if game is None else ("owned" if game["status"] == "owned" else "wanted")
                items.append(d | {"status": status, "game_id": game and game["id"]})
            return httpx.Response(200, json={"platform": slug, "items": items})
        if path.startswith("/platforms/") and path.endswith("/completeness/want") and method == "POST":
            slug = path.split("/")[2]
            pid = next(p["id"] for p in PLATFORMS if p["slug"] == slug)
            added = []
            for title in body["titles"]:
                d = next((d for d in DAT.get(slug, []) if _norm(d["title"]) == _norm(title)), None)
                have = any(
                    g["platform_id"] == pid and _norm(g["title"]) == _norm(title) for g in self.games.values()
                )
                if d is None or have:
                    continue
                g = {
                    "id": len(self.games) + 1,
                    "title": d["title"],
                    "platform_id": pid,
                    "status": "wanted",
                    "monitored": True,
                }
                self.games[g["id"]] = g
                added.append(g["id"])
            return httpx.Response(200, json={"added": len(added), "game_ids": added})
        if path.startswith("/games/") and path.endswith(("/files", "/search-again")):
            if self.no_search_again:
                return httpx.Response(404, json={"detail": "Not Found"})
            gid = int(path.split("/")[2])
            if gid not in self.games:
                return httpx.Response(404, json={"detail": "Game not found"})
            files = self.game_files.setdefault(gid, [])
            if path.endswith("/files"):
                releases = sorted({f["release"] for f in files if f.get("release")})
                names = [{"name": f["name"]} for f in files]
                return httpx.Response(
                    200,
                    json={
                        "game_id": gid,
                        "files": names,
                        "releases": releases,
                        "read_only": bool(files) and self.games_read_only,
                    },
                )
            if self.games_read_only:
                return httpx.Response(409, json={"detail": "read-only"})
            if not files:
                return httpx.Response(404, json={"detail": "Arcadarr has no files for that game."})
            answer = {
                "blocked": sorted({f["release"] for f in files if f.get("release")}),
                "deleted": [f["name"] for f in files],
                "searching": True,
            }
            files.clear()
            self.games[gid]["status"] = "wanted"
            return httpx.Response(200, json=answer)
        if path.startswith("/games/") and path.endswith("/search") and method == "POST":
            gid = int(path.split("/")[2])
            if gid not in self.games:
                return httpx.Response(404, json={"detail": "Game not found"})
            return httpx.Response(202, json={"queued": True, "game_id": gid})
        if path.startswith("/games/") and method == "GET":
            g = self.games.get(int(path.split("/")[2]))
            if g is None:
                return httpx.Response(404, json={"detail": "Game not found"})
            return httpx.Response(200, json=g)
        if path.startswith("/games/") and method == "PATCH":
            g = self.games[int(path.split("/")[2])]
            g.update(body)
            return httpx.Response(200, json=g)
        return httpx.Response(404, json={"detail": f"no fake for {method} {path}"})
