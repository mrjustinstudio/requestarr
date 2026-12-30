# Third-party software and data

Requestarr is GPL-3.0-or-later (see [LICENSE](LICENSE)). It ships with the libraries below, under
their own licenses, all of which allow this. No fonts are bundled: the website uses the system's
own font. Most icons are drawn for Requestarr; the music pages' icons come from Lucide, and the
rest move to it in a later update. The phone and Apple TV apps use the device's own font.

## In the website (bundled into its JavaScript and CSS)

| Library | License |
| --- | --- |
| React, React DOM, scheduler | MIT |
| React Router, @remix-run/route-pattern, cookie-es | MIT |
| Tailwind CSS (its generated styles) | MIT |
| Lucide icons (lucide-react; some icons started in the Feather project) | ISC, MIT (Feather) |

## In the phone and Apple TV apps (bundled into the apps)

| Library | License |
| --- | --- |
| React Native (the Apple TV app uses react-native-tvos), React | MIT |
| Expo and its modules (router, image, notifications, secure store and the rest) | MIT |
| react-native-screens, react-native-safe-area-context, react-native-webview | MIT |
| Ionicons (@expo/vector-icons) | MIT |
| Lucide icons (lucide-react-native, phone app only; some icons started in the Feather project) | ISC, MIT (Feather) |
| react-native-svg (draws the Lucide icons, phone app only) | MIT |
| qrcode-generator (Apple TV app only) | MIT |

**Pinned versions (npm `overrides`).** Some packages ask for an older version of a helper that
has a known security problem, and no newer release of the package fixes that yet. The apps'
`package.json` files then ask npm for the fixed version instead. Each one can go once the package
named here asks for the fixed version itself (look again with every Dependabot update, and at the
latest on 2027-03-31):

| Fixed version | Instead of | Asked for by | Reaches the app? |
| --- | --- | --- | --- |
| parse5 8.1.1 or newer | 7.x | Jest's jsdom test setup | No: tests only (phone and TV) |
| glob 14.0.6 or newer | 9 to 13 | Jest's file finding and coverage | No: tests only (phone and TV) |
| minimatch 11.0.8 or newer | 7 to 10 | Jest, Expo's build fingerprint | No: build and test tools (phone and TV) |
| css-what 8.1.0 | 6.x | react-native-svg's CSS styling (`react-native-svg/css`, through css-select 5) | No: Requestarr and Lucide never load that part (phone) |
| domutils 4.1.2 | 3.x | the same | No: the same (phone) |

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
  This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by
  TMDB. See [TMDB's API terms](https://www.themoviedb.org/api-terms-of-use). The app shows this
  notice and TMDB's logo under About (My account on the website, Me in the phone apps).
  `frontend/public/tmdb.svg` (and its copy, `mobile/assets/tmdb.svg`) is TMDB's official logo, unchanged, from
  [TMDB's logos and attribution page](https://www.themoviedb.org/about/logos-attribution).
  It is TMDB's trademark and is not covered by this project's license.
- **Open Library** (book lists and covers), from the Internet Archive.
- **MusicBrainz** (artists and albums Lidarr doesn't have yet) and the **Cover Art Archive**
  (album covers), both run by the MetaBrainz Foundation. An admin can turn them off.
- **ListenBrainz** (Discover's Popular albums: the albums most played there last week), also
  run by the MetaBrainz Foundation, asked once a day. An admin can turn it off.
- **YouTube** trailers, in YouTube's privacy-enhanced player (youtube-nocookie.com), only when
  someone presses a trailer button.
- Book, comic and game details come from Bindarr and Arcadarr, which name their own sources.
  Comic pages link to **ComicVine** (comicvine.gamespot.com), where their details come from.
