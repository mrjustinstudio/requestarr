# Third-party software and data

Requestarr is GPL-3.0-or-later (see [LICENSE](LICENSE)). It ships with the libraries below, under
their own licenses, all of which allow this. No fonts are bundled: the website uses the system's
own font. The icons are drawn for Requestarr.

## In the website (bundled into its JavaScript and CSS)

| Library | License |
| --- | --- |
| React, React DOM, scheduler | MIT |
| React Router, @remix-run/route-pattern, cookie-es | MIT |
| Tailwind CSS (its generated styles) | MIT |

## In the server (installed into the Docker image)

| Library | License |
| --- | --- |
| FastAPI, Starlette, Uvicorn | MIT, BSD-3-Clause |
| Pydantic, pydantic-core, pydantic-settings | MIT |
| SQLAlchemy | MIT |
| HTTPX, httpcore, h11, AnyIO, idna | BSD-3-Clause, MIT |
| Pillow | MIT-CMU |
| certifi | MPL-2.0 |
| click, python-dotenv, PyYAML, httptools, watchfiles, websockets | BSD-3-Clause, MIT |
| typing-extensions, annotated-types, typing-inspection, annotated-doc | PSF-2.0, MIT |
| OpenTelemetry API (a FastAPI dependency) | Apache-2.0 |

The image is based on the official `python` image (Debian), whose packages keep their own free
licenses.

## Data from other services

Requestarr fetches these while it runs; none of their data is bundled.

- **TMDB** (movies, TV, people, posters, trailers' video ids), with the admin's own free key.
  This product uses the TMDB API but is not endorsed or certified by TMDB. See
  [TMDB's API terms](https://www.themoviedb.org/api-terms-of-use).
  `frontend/public/tmdb.svg` is TMDB's official logo, unchanged, from
  [TMDB's logos and attribution page](https://www.themoviedb.org/about/logos-attribution).
  It is TMDB's trademark and is not covered by this project's license.
- **Open Library** (book lists and covers), from the Internet Archive.
- **YouTube** trailers, in YouTube's privacy-enhanced player (youtube-nocookie.com), only when
  someone presses a trailer button.
- Book, comic and game details come from Bindarr and Arcadarr, which name their own sources.
  Comic pages link to **ComicVine** (comicvine.gamespot.com), where their details come from.
