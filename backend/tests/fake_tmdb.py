"""A small TMDB behind httpx.MockTransport: trending and popular lists, a
show's other ids, movie and show details for the title pages, people and
searching for them, and the key check."""

from __future__ import annotations

import httpx

TMDB_KEY = "tttttttttttttttttttttttt"
TMDB_TOKEN = "eyJhbGciOiJIUzI1NiJ9.fake-read-token"

MOVIES = [
    {"id": 603, "title": "The Matrix", "release_date": "1999-03-30", "poster_path": "/m603.jpg"},
    {"id": 604, "title": "The Matrix Reloaded", "release_date": "2003-05-15", "poster_path": None},
    {"id": 605, "title": "The Matrix Revolutions", "release_date": "2003-11-05"},
    {"id": 999, "title": "Not for kids", "adult": True},
]
SHOWS = [
    {"id": 1396, "name": "Breaking Bad", "first_air_date": "2008-01-20", "poster_path": "/bb.jpg"},
    {"id": 1399, "name": "Game of Thrones", "first_air_date": "2011-04-17"},
    {"id": 7777, "name": "No TVDB number"},
]
TVDB = {1396: 81189, 1399: 121361, 7777: None}
IMDB = {"tt0903747": 1396, "tt0944947": 1399}

# Details, as /movie/{id} and /tv/{id} send them with append_to_response.
MOVIE_DETAILS = {
    603: {
        "id": 603,
        "title": "The Matrix",
        "original_title": "The Matrix",
        "release_date": "1999-03-30",
        "runtime": 136,
        "tagline": "Welcome to the Real World.",
        "overview": "A hacker learns what the world really is.",
        "poster_path": "/m603.jpg",
        "backdrop_path": "/b603.jpg",
        "genres": [{"id": 28, "name": "Action"}, {"id": 878, "name": "Science Fiction"}],
        "vote_average": 8.226,
        "vote_count": 26000,
        "imdb_id": "tt0133093",
        "status": "Released",
        "watch/providers": {
            "results": {
                "US": {
                    "link": "https://www.themoviedb.org/movie/603-the-matrix/watch?locale=US",
                    "flatrate": [
                        {
                            "provider_id": 384,
                            "provider_name": "Max",
                            "logo_path": "/max.jpg",
                            "display_priority": 2,
                        },
                        {
                            "provider_id": 8,
                            "provider_name": "Netflix",
                            "logo_path": "/nf.jpg",
                            "display_priority": 1,
                        },
                    ],
                    "rent": [
                        {
                            "provider_id": 2,
                            "provider_name": "Apple TV",
                            "logo_path": "/atv.jpg",
                            "display_priority": 4,
                        }
                    ],
                },
                "DE": {
                    "link": "https://evil.example/steal",
                    "flatrate": [{"provider_id": 8, "provider_name": "Netflix", "logo_path": "/nf.jpg"}],
                },
                "ZZ": {"flatrate": [{"provider_id": 9, "provider_name": "Nowhere TV"}]},
            }
        },
        "credits": {
            "cast": [
                {"id": 2975, "name": "Laurence Fishburne", "character": "Morpheus", "order": 1},
                {
                    "id": 6384,
                    "name": "Keanu Reeves",
                    "character": "Neo",
                    "order": 0,
                    "profile_path": "/k.jpg",
                },
                {"id": 530, "name": "Carrie-Anne Moss", "character": "Trinity", "order": 2},
            ],
            "crew": [
                {"id": 1000, "name": "A Producer", "job": "Producer", "department": "Production"},
                {"id": 9339, "name": "Lilly Wachowski", "job": "Writer", "department": "Writing"},
                {"id": 9340, "name": "Lana Wachowski", "job": "Director", "department": "Directing"},
                {"id": 9339, "name": "Lilly Wachowski", "job": "Director", "department": "Directing"},
                {"id": 9340, "name": "Lana Wachowski", "job": "Writer", "department": "Writing"},
            ],
        },
        "videos": {
            "results": [
                {"site": "YouTube", "key": "teaser1", "type": "Teaser", "official": True},
                {"site": "YouTube", "key": "fan-trailer", "type": "Trailer", "official": False},
                {"site": "Vimeo", "key": "vimeo1", "type": "Trailer", "official": True},
                {"site": "YouTube", "key": "vKQi3bBA1y8", "type": "Trailer", "official": True},
            ]
        },
        "release_dates": {
            "results": [
                {"iso_3166_1": "DE", "release_dates": [{"type": 3, "certification": "16"}]},
                {
                    "iso_3166_1": "US",
                    "release_dates": [{"type": 5, "certification": ""}, {"type": 3, "certification": "R"}],
                },
            ]
        },
    },
    604: {"id": 604, "title": "The Matrix Reloaded", "release_date": "2003-05-15", "vote_count": 0},
    999: {"id": 999, "title": "Not for kids", "adult": True},
}
# People, as /person/{id} sends them with combined_credits.
PEOPLE = {
    6384: {
        "id": 6384,
        "name": "Keanu Reeves",
        "biography": "A Canadian actor.",
        "birthday": "1964-09-02",
        "deathday": None,
        "place_of_birth": "Beirut, Lebanon",
        "profile_path": "/k.jpg",
        "known_for_department": "Acting",
        "imdb_id": "nm0000206",
        "combined_credits": {
            "cast": [
                {
                    "id": 603,
                    "media_type": "movie",
                    "title": "The Matrix",
                    "release_date": "1999-03-30",
                    "character": "Neo",
                    "poster_path": "/m603.jpg",
                },
                {
                    "id": 604,
                    "media_type": "movie",
                    "title": "The Matrix Reloaded",
                    "release_date": "2003-05-15",
                    "character": "Neo",
                },
                {
                    "id": 604,
                    "media_type": "movie",
                    "title": "The Matrix Reloaded",
                    "release_date": "2003-05-15",
                    "character": "Neo (voice)",
                },
                {
                    "id": 605,
                    "media_type": "movie",
                    "title": "The Matrix Revolutions",
                    "release_date": "2003-11-05",
                    "character": "Neo",
                },
                {"id": 8888, "media_type": "movie", "title": "Untitled Project", "character": "Lead"},
                {
                    "id": 1396,
                    "media_type": "tv",
                    "name": "Breaking Bad",
                    "first_air_date": "2008-01-20",
                    "character": "A guest",
                    "episode_count": 2,
                },
                {
                    "id": 1399,
                    "media_type": "tv",
                    "name": "Game of Thrones",
                    "first_air_date": "2011-04-17",
                    "character": "Himself",
                    "episode_count": 1,
                },
                {
                    "id": 7777,
                    "media_type": "tv",
                    "name": "No TVDB number",
                    "first_air_date": "2020-01-01",
                    "character": "Narrator",
                    "episode_count": 10,
                },
                {
                    "id": 5050,
                    "media_type": "tv",
                    "name": "Late Night Chat",
                    "first_air_date": "1990-01-01",
                    "character": "Self",
                    "genre_ids": [10767, 35],
                },
                {"id": 6060, "media_type": "movie", "title": "Adults only", "adult": True},
            ],
            "crew": [
                {
                    "id": 605,
                    "media_type": "movie",
                    "title": "The Matrix Revolutions",
                    "release_date": "2003-11-05",
                    "job": "Director",
                    "department": "Directing",
                },
                {
                    "id": 603,
                    "media_type": "movie",
                    "title": "The Matrix",
                    "release_date": "1999-03-30",
                    "job": "Producer",
                    "department": "Production",
                },
                {
                    "id": 603,
                    "media_type": "movie",
                    "title": "The Matrix",
                    "release_date": "1999-03-30",
                    "job": "Executive Producer",
                    "department": "Production",
                },
                {
                    "id": 7777,
                    "media_type": "tv",
                    "name": "No TVDB number",
                    "first_air_date": "2020-01-01",
                    "job": "Creator",
                    "department": "Creator",
                },
                {
                    "id": 604,
                    "media_type": "movie",
                    "title": "The Matrix Reloaded",
                    "release_date": "2003-05-15",
                    "job": "Story",
                    "department": "Writing",
                },
                {
                    "id": 605,
                    "media_type": "movie",
                    "title": "The Matrix Revolutions",
                    "release_date": "2003-11-05",
                    "job": "Thanks",
                    "department": "Crew",
                },
            ],
        },
        "external_ids": {"imdb_id": "nm0000206"},
    },
    9999: {"id": 9999, "name": "Not for kids", "adult": True},
}
SEARCH_PEOPLE = [
    {
        "id": 6384,
        "name": "Keanu Reeves",
        "profile_path": "/k.jpg",
        "known_for_department": "Acting",
        "known_for": [
            {"media_type": "movie", "title": "The Matrix"},
            {"media_type": "movie", "title": "John Wick"},
            {"media_type": "tv", "name": "Swedish Dicks"},
            {"media_type": "movie", "title": "Speed"},
        ],
    },
    {"id": 9999, "name": "Keanu Adult", "adult": True},
    {"id": 1234, "name": "Keanu Nobody", "known_for": []},
]
TV_DETAILS = {
    1396: {
        "id": 1396,
        "name": "Breaking Bad",
        "original_name": "Breaking Bad",
        "first_air_date": "2008-01-20",
        "last_air_date": "2013-09-29",
        "number_of_seasons": 3,
        "number_of_episodes": 33,
        "episode_run_time": [47, 45],
        "genres": [{"id": 18, "name": "Drama"}],
        "overview": "A chemistry teacher turns to crime.",
        "poster_path": "/bb.jpg",
        "vote_average": 8.9,
        "vote_count": 15000,
        "status": "Ended",
        "created_by": [{"id": 66633, "name": "Vince Gilligan", "profile_path": "/vg.jpg"}],
        "seasons": [
            {"season_number": 0, "name": "Specials", "episode_count": 9},
            {"season_number": 1, "name": "Season 1", "episode_count": 7, "air_date": "2008-01-20"},
            {"season_number": 2, "name": "Season 2", "episode_count": 13, "air_date": "2009-03-08"},
            {"season_number": 3, "episode_count": 13, "air_date": "2010-03-21"},
        ],
        "external_ids": {"tvdb_id": 81189, "imdb_id": "tt0903747"},
        "content_ratings": {"results": [{"iso_3166_1": "US", "rating": "TV-MA"}]},
        "aggregate_credits": {
            "cast": [
                {
                    "id": 17419,
                    "name": "Bryan Cranston",
                    "order": 0,
                    "roles": [{"character": "Walter White", "episode_count": 33}],
                    "total_episode_count": 33,
                },
                {
                    "id": 84497,
                    "name": "Aaron Paul",
                    "order": 1,
                    "roles": [{"character": "Jesse Pinkman", "episode_count": 33}],
                    "total_episode_count": 33,
                },
            ]
        },
        "videos": {"results": []},
    },
    7777: {
        "id": 7777,
        "name": "No TVDB number",
        "external_ids": {"tvdb_id": None},
        "seasons": [{"season_number": 1}],
    },
}


# What TMDB says in Spanish (language=es-ES).
SPANISH = {603: {"title": "Matrix", "overview": "Un hacker descubre cómo es el mundo de verdad."}}

# What routing rules look at: original languages, keywords (append
# keywords), the genre lists and keyword search.
ORIGINAL_LANGUAGE = {603: "en", 604: "en", 1396: "en", 1399: "en"}
KEYWORDS = {
    603: [{"id": 310, "name": "artificial intelligence"}, {"id": 4565, "name": "dystopia"}],
    1396: [{"id": 210024, "name": "anime"}],
}
GENRE_LISTS = {
    "movie": [
        {"id": 28, "name": "Action"},
        {"id": 16, "name": "Animation"},
        {"id": 878, "name": "Science Fiction"},
    ],
    "tv": [{"id": 16, "name": "Animation"}, {"id": 18, "name": "Drama"}],
}
SEARCH_KEYWORDS = [{"id": 210024, "name": "anime"}, {"id": 287501, "name": "anime adaptation"}]


class FakeTmdb:
    def __init__(self):
        self.calls: list[str] = []
        # Every request's query, with its path (language, region).
        self.queries: list[tuple[str, dict]] = []
        self.down = False
        # Episodes not out yet, as (tmdb id, season, episode).
        self.unaired: set[tuple[int, int, int]] = set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        q = request.url.params
        auth = request.headers.get("Authorization")
        if q.get("api_key") != TMDB_KEY and auth != f"Bearer {TMDB_TOKEN}":
            return httpx.Response(401, json={"status_code": 7, "status_message": "Invalid API key"})
        path = request.url.path.removeprefix("/3")
        self.calls.append(path)
        self.queries.append((path, dict(q)))
        if path == "/authentication":
            return httpx.Response(200, json={"success": True, "status_code": 1})
        if path in ("/trending/movie/week", "/movie/popular"):
            page = int(q.get("page", "1"))
            results = MOVIES if path.startswith("/trending") else list(reversed(MOVIES))
            if path == "/movie/popular" and q.get("region") == "DE":
                results = [MOVIES[1]]  # what's popular in Germany
            if q.get("language") == "es-ES":
                results = [m | SPANISH.get(m["id"], {}) for m in results]
            return httpx.Response(200, json={"page": page, "results": results if page == 1 else []})
        if path in ("/trending/tv/week", "/tv/popular"):
            return httpx.Response(200, json={"page": 1, "results": SHOWS})
        if path in ("/discover/movie", "/discover/tv"):
            # Only the anime keyword is asked for: what's under it here.
            assert q.get("with_keywords") == "210024", q
            listed = MOVIES if path.endswith("movie") else SHOWS
            hits = [t for t in listed if any(k["id"] == 210024 for k in KEYWORDS.get(t["id"], []))]
            page = int(q.get("page", "1"))
            return httpx.Response(200, json={"page": page, "results": hits if page == 1 else []})
        parts = path.strip("/").split("/")
        if len(parts) == 2 and parts[0] == "person" and parts[1].isdigit():
            found = PEOPLE.get(int(parts[1]))
            if found is None:
                return httpx.Response(404, json={"status_code": 34, "status_message": "Not found."})
            return httpx.Response(200, json=found)
        if path == "/search/person":
            hits = SEARCH_PEOPLE if "keanu" in q.get("query", "").lower() else []
            return httpx.Response(200, json={"page": 1, "results": hits})
        if len(parts) == 3 and parts[0] == "genre" and parts[2] == "list":
            return httpx.Response(200, json={"genres": GENRE_LISTS.get(parts[1], [])})
        if path == "/search/keyword":
            hits = [k for k in SEARCH_KEYWORDS if q.get("query", "").lower() in k["name"]]
            return httpx.Response(200, json={"page": 1, "results": hits})
        if len(parts) == 2 and parts[1].isdigit() and parts[0] in ("movie", "tv"):
            details = (MOVIE_DETAILS if parts[0] == "movie" else TV_DETAILS).get(int(parts[1]))
            if details is None:
                return httpx.Response(404, json={"status_code": 34, "status_message": "Not found."})
            if parts[0] == "movie" and q.get("language") == "es-ES":
                details = details | SPANISH.get(details["id"], {})
            if "keywords" in q.get("append_to_response", ""):
                words = KEYWORDS.get(details["id"], [])
                details = details | {
                    "original_language": ORIGINAL_LANGUAGE.get(details["id"]),
                    "keywords": {"keywords": words} if parts[0] == "movie" else {"results": words},
                }
            return httpx.Response(200, json=details)
        if len(parts) == 4 and parts[0] == "tv" and parts[2] == "season" and parts[1].isdigit():
            tid, n = int(parts[1]), int(parts[3])
            season = next(
                (s for s in (TV_DETAILS.get(tid) or {}).get("seasons", []) if s["season_number"] == n), None
            )
            if season is None:
                return httpx.Response(404, json={"status_code": 34, "status_message": "Not found."})
            eps = [
                {
                    "episode_number": e,
                    "name": f"Chapter {e}",
                    "air_date": "2099-01-01" if (tid, n, e) in self.unaired else f"{2007 + n}-02-{e:02d}",
                }
                for e in range(1, season["episode_count"] + 1)
            ]
            return httpx.Response(200, json={"season_number": n, "episodes": eps})
        if path.startswith("/tv/") and path.endswith("/external_ids"):
            tid = int(path.split("/")[2])
            if tid not in TVDB:
                return httpx.Response(404, json={"status_code": 34, "status_message": "Not found."})
            return httpx.Response(200, json={"id": tid, "tvdb_id": TVDB.get(tid)})
        if path.startswith("/find/") and q.get("external_source") == "tvdb_id":
            wanted = int(path.split("/")[2])
            shows = [s for s in SHOWS if TVDB.get(s["id"]) == wanted]
            return httpx.Response(200, json={"movie_results": [], "tv_results": shows})
        if path.startswith("/find/") and q.get("external_source") == "imdb_id":
            tid = IMDB.get(path.split("/")[2])
            shows = [s for s in SHOWS if s["id"] == tid]
            return httpx.Response(200, json={"movie_results": [], "tv_results": shows})
        return httpx.Response(404, json={"status_message": "not faked"})
