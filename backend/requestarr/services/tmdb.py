"""TMDB, for the Discover page's Trending and Popular rows, the title and
people pages, and searching for people. It needs a free key that an admin
pastes into Settings: either TMDB's "API key" or its longer "API read
access token". Searching for movies and shows never needs it.

The key is stored like the other apps' keys and never sent back to the
browser.
"""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy.orm import Session

from ..models import Setting

BASE = "https://api.themoviedb.org/3"
IMAGE = "https://image.tmdb.org/t/p/w342"
PHOTO = "https://image.tmdb.org/t/p/w185"  # cast photos, and posters in long lists
PROFILE = "https://image.tmdb.org/t/p/h632"  # a person page's photo
BACKDROP = "https://image.tmdb.org/t/p/w780"
KEY_SETTING = "tmdb_key"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)


class TmdbError(Exception):
    pass


class TmdbNotFound(TmdbError):
    pass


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


def photo(path: str | None) -> str | None:
    return f"{PHOTO}{path}" if path else None


def profile(path: str | None) -> str | None:
    return f"{PROFILE}{path}" if path else None


def backdrop(path: str | None) -> str | None:
    return f"{BACKDROP}{path}" if path else None


class Tmdb:
    def __init__(self, key: str, *, transport: httpx.BaseTransport | None = None):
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
            raise TmdbError("TMDB didn't answer in time.") from e
        except httpx.HTTPError as e:
            raise TmdbError("Can't reach TMDB.") from e
        if r.status_code == 401:
            raise TmdbError("TMDB turned down the key.")
        if r.status_code == 404:
            raise TmdbNotFound("TMDB answered 404.")  # same words as other errors (Ombi import notes)
        if r.status_code == 429:
            raise TmdbError("TMDB asked to slow down. Try again in a minute.")
        if r.status_code >= 400:
            raise TmdbError(f"TMDB answered {r.status_code}.")
        try:
            return r.json()
        except ValueError as e:
            raise TmdbError("TMDB sent something that isn't JSON.") from e

    def check(self) -> None:
        if not (self.get("/authentication") or {}).get("success"):
            raise TmdbError("TMDB turned down the key.")

    def row(self, kind: str, which: str, pages: int = 1) -> list[dict]:
        """Trending (this week) or popular movies or TV."""
        path = f"/trending/{kind}/week" if which == "trending" else f"/{kind}/popular"
        items: list[dict] = []
        for page in range(1, pages + 1):
            items += (self.get(path, page=page, language="en-US") or {}).get("results") or []
        return items

    def movie(self, tmdb_id: int) -> dict:
        """A movie with its cast and crew, videos and US release ratings."""
        return (
            self.get(f"/movie/{tmdb_id}", language="en-US", append_to_response="credits,videos,release_dates")
            or {}
        )

    def tv(self, tmdb_id: int) -> dict:
        """A show with everyone who was in any season, videos, other ids and
        US ratings."""
        return (
            self.get(
                f"/tv/{tmdb_id}",
                language="en-US",
                append_to_response="aggregate_credits,videos,external_ids,content_ratings",
            )
            or {}
        )

    def person(self, person_id: int) -> dict:
        """A person with everything they were in or made."""
        return (
            self.get(
                f"/person/{person_id}", language="en-US", append_to_response="combined_credits,external_ids"
            )
            or {}
        )

    def search_people(self, query: str) -> list[dict]:
        data = self.get("/search/person", query=query, include_adult="false", language="en-US", page=1) or {}
        return [p for p in data.get("results") or [] if isinstance(p, dict) and p.get("id")]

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
