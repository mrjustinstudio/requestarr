# Requestarr

Request movies, TV, books and games for your media server, follow your requests, and hear when
they're ready. Requestarr sends movies to Radarr, TV to Sonarr, books to
[Bindarr](https://bindarr.app) and games to [Arcadarr](https://arcadarr.app).

![Requestarr's Approvals page, with made-up requests](docs/screenshot.png)

> **Beta.** 0.9 is the first public version. It has run a household's requests every day since
> December 2026, but it's new to other people's setups. Please report what you find.

- One place for everyone in the house to ask, with their own profile, limits and alerts.
- Admins approve requests (or let trusted people skip that), and Requestarr follows each one
  through Radarr, Sonarr, Bindarr or Arcadarr until it's ready.
- Alerts on the website and by email; problem reports with answers from the admin.
- Trending and Popular rows, title and people pages, trailers, and copying users and requests
  from Ombi.

## Install with Docker

Make a folder with a `data` folder inside it, and this `docker-compose.yml`:

```yaml
services:
  requestarr:
    image: ghcr.io/mrjustinstudio/requestarr:latest
    container_name: requestarr
    ports:
      - "7979:7979"
    environment:
      - PUID=1000   # the user and group that own ./data (`id` shows yours)
      - PGID=1000
      - TZ=Etc/UTC  # your time zone, like America/Chicago
    volumes:
      - ./data:/data
    restart: unless-stopped
```

```sh
docker compose up -d
```

Or in one line:

```sh
docker run -d --name requestarr -p 7979:7979 -e PUID=1000 -e PGID=1000 -v "$PWD/data:/data" --restart unless-stopped ghcr.io/mrjustinstudio/requestarr:latest
```

Then open `http://<your-server>:7979` from your home network and make the admin profile. Until
that's done, nothing else works. So that a stranger can't claim a fresh install that faces the
internet, the first admin can only be made from the home network, or with the one-time setup code
Requestarr writes to its log (`docker logs requestarr`, or `logs/requestarr.log` in the data
folder). The setup page asks for the code when it's needed. The image runs on x86 (amd64) and ARM
(arm64).

Synology, Unraid and other step-by-step guides: [the Requestarr wiki](https://wiki.mrjustin.studio/requestarr).

**Updating:** `docker compose pull && docker compose up -d`. Everything is kept in `data`. The
first start after updating from an image that ran as root gives the data folder to `PUID:PGID`.

## Set it up

On the Settings page, under Connections, connect Radarr and Sonarr: paste each one's address and API key
(Settings, General in Radarr/Sonarr), press Test, and pick the folder and quality profile for
new requests. For books and games, connect Bindarr and Arcadarr the same way; they only need
the address and an API key, and choose folders and quality themselves. Sonarr can also have
its own folder and quality profile for anime.

For the Trending and Popular rows on the Discover page, paste a free TMDB key into Settings
(themoviedb.org: sign in, Settings, API).

To hear about downloads straight away, copy each app's webhook address from the "Following
requests" box (Settings, Requests) into that app (Radarr and Sonarr: Settings, Connect, Webhook;
Bindarr and Arcadarr: Settings, Notifications, Generic webhook). Without webhooks, requests are
still checked every few minutes.

Everyone gets alerts on their Alerts page. See "Email alerts" below to email them too.

## Email alerts

Requestarr sends email through a mail account you choose; nothing is tied to anyone else's
account. On the Settings page, under Email:

1. Pick who sends the email. Gmail, iCloud Mail and Yahoo Mail work with an app password
   (made in that account's security settings, once two-step sign-in is on). Brevo, SendGrid
   and Resend are sending services with free plans, made for this; they need a sender or
   domain you verify with them. "Other mail server" takes any server, port and security.
   Picking a provider fills in its server, and a line under it says how to get the password
   or key, with a link to that provider's help page.
2. Type the address emails are sent from, the name they show (for example "Requestarr") and
   paste the app password or key. It's never shown again.
3. Fill in "Requestarr address for links" so emails link back here, save, and send a test
   email. If it fails, the message says what to fix.

Outlook.com and Hotmail don't work: Microsoft now wants its own sign-in for mail apps.

Then each person adds their own address on their My account page, turns email on, and picks
which alerts they want by email. "Stop sending email" in Settings forgets the account and its
password.

## Settings

All optional. In Docker, add them under `environment:`.

| Setting | Default | What it does |
| --- | --- | --- |
| `PUID`, `PGID` | `1000` | Docker only: the user and group Requestarr runs as. They should own the data folder |
| `TZ` | `Etc/UTC` | Docker only: your time zone, for log times |
| `REQUESTARR_DATA_DIR` | `/data` in Docker | Database and log files |
| `REQUESTARR_PORT` | `7979` | Port to listen on |
| `REQUESTARR_TRUSTED_PROXIES` | `127.0.0.1` | Reverse proxies whose forwarded headers are believed (see below). Narrowest is best: the proxy's own address |
| `REQUESTARR_EXPO_ACCESS_TOKEN` | (none) | Only for the phone apps (in testing): Expo's push access token, when "enhanced push security" is on |
| `REQUESTARR_ALLOW_REMOTE_SETUP` | `false` | Let anyone make the first admin from outside the home network, without the setup code. Rarely needed |
| `REQUESTARR_CHECK_MINUTES` | `5` | How often approved requests are checked (0 = only on webhooks) |
| `REQUESTARR_DISCOVER_REFRESH_MINUTES` | `15` | How often Discover's saved lists are refreshed in the background (0 = only when a page finds them old) |
| `REQUESTARR_REPORT_INBOX_SECONDS` | `30` | How often `reports/updates/` is read for problem report changes (0 = never) |
| `REQUESTARR_LOG_LEVEL` | `INFO` | Log detail |

### Behind a reverse proxy

People reach Requestarr through a reverse proxy (for HTTPS, or from outside the house)? Set
`REQUESTARR_TRUSTED_PROXIES` to the address the proxy connects from, as narrow as you can: the
proxy container's address (like `172.18.0.2`) when both are on one Docker network. Requestarr
then believes the visitor address the proxy passes on, for the home-network check and the
sign-in limit, and marks the sign-in cookie Secure over HTTPS. Forwarded headers from any other
address are ignored, and such a request never counts as coming from home. Until the proxy is
trusted, making the first admin through it needs the setup code from the log; so does making it
from a Docker network address (172.16.0.0/12), which may be a proxy that doesn't say who its
visitors are.

A trusted address can claim to be anyone, so don't set it when people reach Requestarr
directly, and never set it to `*` or a whole range like `172.16.0.0/12`. If the proxy can only reach Requestarr through Docker's gateway (a NAS's built-in
proxy, for example), trust the gateway's address (like `172.17.0.1`) and make sure port 7979
can't be reached from the internet except through the proxy.

### Forgot the admin password

On the server, run `requestarr reset-password <user name>`
(`docker exec -it requestarr requestarr reset-password <user name>`; it runs as `PUID:PGID` too). It prints a temporary
password that has to be changed at the next sign-in.

## Problem reports as files

Requestarr keeps every problem report in the data folder too, so another tool (or you)
can read them without signing in:

- `reports/problem-reports.jsonl`: one report a line, newest first: what it's about
  (title, kind, TMDB/TVDB/book/game ids), the reason and the person's note, who
  reported it (their app name, never an email address), the status (`open`,
  `in_progress`, `fixed`, `cant_fix`), the admin's note and every change with its time.
- `reports/problem-reports.md`: the open and recent ones, short.

Both are rewritten on every change. To move a report on without the app, put a `.json`
file in `reports/updates/`:

```json
{"id": 12, "status": "in_progress", "note": "Looking for an English copy"}
```

`status` is `in_progress`, `fixed`, `cant_fix` (needs a note saying why) or `open`. A list
of these in one file works too. Within 30 seconds Requestarr applies it as an admin would
(the person who reported it is told), then moves the file to `reports/updates/done/` with
a `.result.json` beside it saying what happened.

## Books people asked for that search can't find

When search can't find a book, people can ask for it by title and author. An admin
matches it to a book, or declines it, on Approvals. They're kept as files as well, only
for reading:

- `reports/not-listed-books.jsonl`: one a line, newest first: the title, author, series,
  link or ISBN and note as typed, the formats, who asked (their app name, never an email
  address), the status (`waiting`, `approved`, `downloading`, `ready`, `declined`,
  `failed`), the book it was matched to and the admin's reason.
- `reports/not-listed-books.md`: the waiting and recent ones, short.

## Moving from Ombi

Requestarr can copy Ombi's users and their open requests (Ombi 4), through Ombi's own API.
It only reads from Ombi, so nothing in Ombi changes and Ombi can keep running.

1. Connect Radarr and Sonarr first, so requests Ombi already approved are followed. Add the
   TMDB key too: Ombi 4 keeps shows by their TMDB number, and Requestarr needs it to find
   them in Sonarr.
2. On the Settings page, under Ombi, in "Import from Ombi", enter Ombi's address (the one you open Ombi
   at, for example `http://192.168.1.10:3579`) and its API key (in Ombi: Settings, Ombi, API
   key). "Connect to Ombi" checks both. The key is never shown again; "Forget Ombi" removes it.
3. "Trial run" says who and what would be copied, and saves nothing.
4. "Copy now" copies. Running it again later only copies what's new.

Both run in the background, so a big Ombi can take minutes without the page timing out: the
card shows what it's doing ("Finding TV shows' TVDB numbers (12 of 40)"), and you can leave
and come back. Radarr's and Sonarr's libraries are read once each, which can take a minute on
a big library. The log gets one line at the end with the counts and how long each part took
(Ombi, Radarr, TVDB numbers, Sonarr). `pytest tests/bench_ombi.py -s` times a big made-up Ombi.

After a run, "Who's who" lists each Ombi user and the profile their requests go to. If someone
has two Ombi users, or an Ombi user is someone who already has a profile here under another
name, pick that profile there; pick "A new profile" for someone who only shares a name with a
profile here. Then do a trial run again before Copy now.

What gets copied:
- Each Ombi user becomes a profile with no password yet. The Profiles page counts them and can
  show only those; use "Set first password" and pass it on. They choose their own at their
  first sign-in. Ombi admins stay
  admins, people auto-approved for movies and TV stay auto-approved, and disabled users stay
  off. Their email is kept for alerts, which they turn on themselves.
- A user name that's already in Requestarr (often yours) is taken to be the same person: their
  Ombi requests go to that profile, unless Who's who says otherwise.
- Ombi keeps newer shows by their TMDB number; Sonarr needs the TVDB number. Requestarr asks
  TMDB, then tries the show's IMDb number on TMDB, then Sonarr by exact title and year. A show
  still without one is left out, and the trial run says what was tried.
- Open movie and TV requests, with their dates. Ones Ombi approved are followed if Radarr or
  Sonarr has them; otherwise they wait for your approval. Anything already on the server, or
  already requested here, is left out, and so is a movie asked for in 4K only. Music, issue
  reports and Ombi's request limits aren't copied.
- No alerts are sent for copied requests.

## Other apps asking for games

Another app can ask for games for people. In Settings, under Apps, make a key and give it to
the app; it's shown once. The app sends `X-Api-Key: <key>` and `X-Requestarr-User: <user name>`:

| Route | What it does |
| --- | --- |
| `GET /api/service/ping` | Checks the key (and the user name, if sent). `user_ref` stays the same for a profile and changes if it is removed and made again. |
| `POST /api/service/requests` | `{"kind": "game", "platform": "n64", "title": "…", "names": […], "link": "https://…"}`: asks for a game from Arcadarr's list for that system. 201 with the request; 409 already there, wanted or asked for (with `request`); 429 limit reached; 422 unknown system or game. |
| `GET /api/service/requests?kind=game` | That person's requests. |
| `DELETE /api/service/requests/{id}` | Takes back their own request while it waits. |

The request is that person's: their limits and alerts. It always waits for an admin to approve
it, since whoever holds the key can name anyone. Approving adds the game to Arcadarr as wanted.

The full description of these routes is [docs/openapi.json](docs/openapi.json) (OpenAPI 3.1),
also shown on the API Docs page of [requestarr.app](https://requestarr.app). After changing one of them, run
`python scripts/export_openapi.py` from `backend/`; a test fails until the file is current.

## Phone and TV apps

The iPhone, Android and Apple TV apps are in testing and aren't part of this repository yet.

## Help

- Guides: [wiki.mrjustin.studio/requestarr](https://wiki.mrjustin.studio/requestarr)
- Questions and bugs: [GitHub issues](https://github.com/mrjustinstudio/requestarr/issues)
- Security problems: please don't open an issue; see [SECURITY.md](SECURITY.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for running it from source, the tests and the checks.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). The libraries and data sources it uses, and their
licenses, are listed in [THIRD_PARTY.md](THIRD_PARTY.md).
