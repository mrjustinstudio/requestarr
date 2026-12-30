"""TMDB, for the Discover page's Trending and Popular rows, the title and
people pages, and searching for people. It needs a free key that an admin
pastes into Settings: either TMDB's "API key" or its longer "API read
access token". Searching for movies and shows never needs it.

The key is stored like the other apps' keys and never sent back to the
browser.
"""

from __future__ import annotations

import re
from typing import Any

import httpx
from sqlalchemy.orm import Session

from ..models import Setting
from .anime import KEYWORD as ANIME_KEYWORD
from .words import Words, now, say

BASE = "https://api.themoviedb.org/3"
IMAGE = "https://image.tmdb.org/t/p/w342"
PHOTO = "https://image.tmdb.org/t/p/w185"  # cast photos, and posters in long lists
PROFILE = "https://image.tmdb.org/t/p/h632"  # a person page's photo
BACKDROP = "https://image.tmdb.org/t/p/w780"
LOGO = "https://image.tmdb.org/t/p/w92"  # streaming services' logos
KEY_SETTING = "tmdb_key"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)


class TmdbError(Exception):
    """.words keeps the words, so str() gives them in the language of
    whoever reads them, also later (the Ombi copy's notes)."""

    def __init__(self, words: Words | str) -> None:
        super().__init__(now(words))
        self.words = words

    def __str__(self) -> str:
        return now(self.words)


class TmdbNotFound(TmdbError):
    pass


class TmdbSlowDown(TmdbError):
    """TMDB said 429: searches give it a minute's rest (search_cache)."""


def get_key(db: Session) -> str | None:
    row = db.get(Setting, KEY_SETTING)
    return row.value if row and row.value else None


def set_key(db: Session, key: str | None) -> None:
    row = db.get(Setting, KEY_SETTING)
    if not key:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(Setting(key=KEY_SETTING, value=key))
    else:
        row.value = key
    db.commit()


def poster(path: str | None) -> str | None:
    return f"{IMAGE}{path}" if path else None


# A TMDB picture at any of its sizes: /t/p/original/abc.jpg, /t/p/w500/abc.jpg.
_ANY_SIZE = re.compile(r"(https?://image\.tmdb\.org/t/p/)[a-z0-9]+(/[A-Za-z0-9_.-]+)")


def sized_poster(url: str | None) -> str | None:
    """A poster address as Requestarr shows and sends posters: a TMDB one at
    w342 (about 30 KB), whatever size it names. Radarr gives `original`
    (about 1.8 MB), and requests saved from it keep that, so this is used
    wherever a poster is shown or sent, not only when it's saved. Any other
    address stays as it is."""
    m = _ANY_SIZE.fullmatch(url) if url else None
    return f"{m.group(1)}w342{m.group(2)}" if m else url


def photo(path: str | None) -> str | None:
    return f"{PHOTO}{path}" if path else None


def profile(path: str | None) -> str | None:
    return f"{PROFILE}{path}" if path else None


def backdrop(path: str | None) -> str | None:
    return f"{BACKDROP}{path}" if path else None


def logo(path: str | None) -> str | None:
    return f"{LOGO}{path}" if path else None


def _video_languages(language: str) -> str:
    """TMDB's include_video_language: this language's videos, then English
    ones and ones with no language."""
    own = language.split("-")[0]
    return ",".join(dict.fromkeys([own, "en", "null"]))


class Tmdb:
    def __init__(
        self,
        key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        language: str = "en-US",
        region: str | None = None,
    ):
        # The language titles and descriptions come in, and the country the
        # Popular rows follow (services/regional.py).
        self.language = language
        self.region = region
        headers = {"Accept": "application/json"}
        params: dict[str, str] = {}
        # The read access token is a JWT; the short API key goes in the query.
        if key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {key}"
        else:
            params["api_key"] = key
        self._http = httpx.Client(
            base_url=BASE,
            headers=headers,
            params=params,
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

    def get(self, path: str, **params) -> Any:
        try:
            r = self._http.get(path, params=params)
        except httpx.TimeoutException as e:
            raise TmdbError(say("TMDB didn't answer in time.")) from e
        except httpx.HTTPError as e:
            raise TmdbError(say("Can't reach TMDB.")) from e
        if r.status_code == 401:
            raise TmdbError(say("TMDB turned down the key."))
        if r.status_code == 404:
            raise TmdbNotFound(say("TMDB answered 404."))  # same words as other errors (Ombi import notes)
        if r.status_code == 429:
            raise TmdbSlowDown(say("TMDB asked to slow down. Try again in a minute."))
        if r.status_code >= 400:
            raise TmdbError(say("TMDB answered {status}.", status=r.status_code))
        try:
            return r.json()
        except ValueError as e:
            raise TmdbError(say("TMDB sent something that isn't JSON.")) from e

    def check(self) -> None:
        if not (self.get("/authentication") or {}).get("success"):
            raise TmdbError(say("TMDB turned down the key."))

    def row(self, kind: str, which: str, pages: int = 1) -> list[dict]:
        """Trending (this week) or popular movies or TV, or the most popular
        under TMDB's "anime" keyword (which="anime")."""
        if which == "anime":
            path = f"/discover/{kind}"
            extra = {"with_keywords": ANIME_KEYWORD, "sort_by": "popularity.desc", "include_adult": "false"}
        else:
            path = f"/trending/{kind}/week" if which == "trending" else f"/{kind}/popular"
            extra = {"region": self.region} if self.region and which == "popular" else {}
        items: list[dict] = []
        for page in range(1, pages + 1):
            items += (self.get(path, page=page, language=self.language, **extra) or {}).get("results") or []
        return items

    def movie(self, tmdb_id: int) -> dict:
        """A movie with its cast and crew, videos, release ratings and
        where to watch it in each country."""
        return (
            self.get(
                f"/movie/{tmdb_id}",
                language=self.language,
                append_to_response="credits,videos,release_dates,watch/providers",
                # Trailers in this language, else English ones.
                include_video_language=_video_languages(self.language),
            )
            or {}
        )

    def tv(self, tmdb_id: int) -> dict:
        """A show with everyone who was in any season, videos, other ids,
        ratings and where to watch it."""
        return (
            self.get(
                f"/tv/{tmdb_id}",
                language=self.language,
                append_to_response="aggregate_credits,videos,external_ids,content_ratings,watch/providers",
                include_video_language=_video_languages(self.language),
            )
            or {}
        )

    def season(self, tmdb_id: int, number: int) -> list[dict]:
        """A season's episodes: [{episode_number, name, air_date}]."""
        data = self.get(f"/tv/{tmdb_id}/season/{number}", language=self.language) or {}
        return [e for e in data.get("episodes") or [] if isinstance(e, dict)]

    def person(self, person_id: int) -> dict:
        """A person with everything they were in or made."""
        return (
            self.get(
                f"/person/{person_id}",
                language=self.language,
                append_to_response="combined_credits,external_ids",
            )
            or {}
        )

    def search_people(self, query: str) -> list[dict]:
        data = (
            self.get("/search/person", query=query, include_adult="false", language=self.language, page=1)
            or {}
        )
        return [p for p in data.get("results") or [] if isinstance(p, dict) and p.get("id")]

    def facts(self, kind: str, tmdb_id: int) -> dict:
        """What routing rules look at: genres, original language and
        keywords (in English, the ids are the same in every language)."""
        path = "movie" if kind == "movie" else "tv"
        return self.get(f"/{path}/{tmdb_id}", append_to_response="keywords") or {}

    def genres(self, kind: str) -> list[dict]:
        """Movie or TV genres: [{id, name}], names in this language."""
        path = "movie" if kind == "movie" else "tv"
        data = self.get(f"/genre/{path}/list", language=self.language) or {}
        return [g for g in data.get("genres") or [] if isinstance(g, dict) and isinstance(g.get("id"), int)]

    def search_keywords(self, query: str) -> list[dict]:
        """TMDB keywords whose name has the words: [{id, name}]."""
        data = self.get("/search/keyword", query=query, page=1) or {}
        return [k for k in data.get("results") or [] if isinstance(k, dict) and isinstance(k.get("id"), int)]

    def tvdb_id(self, tmdb_id: int) -> int | None:
        return (self.get(f"/tv/{tmdb_id}/external_ids") or {}).get("tvdb_id") or None

    def tv_by_tvdb(self, tvdb_id: int) -> list[int]:
        """TMDB numbers of the shows with this TVDB number."""
        data = self.get(f"/find/{tvdb_id}", external_source="tvdb_id") or {}
        return [r["id"] for r in data.get("tv_results") or [] if isinstance(r, dict) and r.get("id")]

    def tv_by_imdb(self, imdb_id: str) -> list[int]:
        """TMDB numbers of the shows with this IMDb id (tt1234567)."""
        data = self.get(f"/find/{imdb_id}", external_source="imdb_id") or {}
        return [r["id"] for r in data.get("tv_results") or [] if isinstance(r, dict) and r.get("id")]
