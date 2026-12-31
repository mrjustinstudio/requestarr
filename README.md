# Requestarr

Request movies, TV, music, books, comics, manga, magazines, podcasts, YouTube channels and games
for your media server, follow your requests, and hear when they're ready. Requestarr sends movies
to Radarr, TV to Sonarr, music to Lidarr, books, comics, manga and magazines to
[Bindarr](https://bindarr.app), podcasts to [Audiobookshelf](https://www.audiobookshelf.org) and
games to [Arcadarr](https://arcadarr.app). YouTube channels, when turned on, are added by hand,
in [Pinchflat](https://github.com/kieraneglin/pinchflat) or another tool. With
[Bazarr](https://www.bazarr.media) connected, people can see which subtitle languages a movie or
episode has, and ask for missing, wrong or out-of-sync ones.

![Requestarr's Approvals page, with made-up requests](docs/screenshot.png)

> **Beta.** 0.9 is the first public version. It has run a household's requests every day since
> December 2026, but it's new to other people's setups. Please report what you find.

- One place for everyone in the house to ask, with their own account, limits and alerts.
- Sign in with a Requestarr password, or with Plex, Jellyfin or Emby. Admins import a media
  server's people in one go, linking anyone who is already a user here, and can keep them in step
  every day: new people become users, and people who lose access are turned off. Behind Authelia,
  Authentik or oauth2-proxy, the proxy's sign-in works here too.
- Admins and request managers approve requests (or let trusted people skip that, kind by kind),
  and Requestarr follows each one through Radarr, Sonarr, Lidarr, Bindarr or Arcadarr until it's ready.
  Rules send movies and shows to the right Radarr or Sonarr (by genre, language, keyword or who
  asked), with tags for each server and for the person who asked. Admins and request managers
  can ask for someone else, and trusted roles pick the server, profile and folder as they ask.
- Roles you define (Family, Friends, Kids...): what each can search for and ask for, what's
  approved without asking, request limits, and what else it can do.
  A request can still change while it waits.
- Alerts on the website, by email, on the phone and in the browser; Discord, Telegram, Slack (or
  Mattermost), ntfy, Pushover, Gotify, Pushbullet and your own webhooks; each person's own
  Telegram, Pushover, Pushbullet, ntfy or Discord mention; problem reports with answers from the
  admin.
- In English, Spanish, French, German and Portuguese (Brazil): the website, the phone and Apple
  TV apps, alerts, emails, error messages and the privacy page follow each person's language. The four translations were made by
  machine; fixes and new languages are welcome ([TRANSLATING.md](TRANSLATING.md)).
- Your own language and country: TMDB's titles and descriptions in 54 languages, Popular rows by
  country, and where to watch each title (streaming, rent, buy) in your country.
- Episode requests: tick single episodes, or ask for the missing ones of a season or the whole
  show; Sonarr watches and searches for only those, each with its own badge.
- Get a better copy: anyone can ask for a movie or episodes on the server to be replaced (bad
  quality, wrong language, subtitles), with a daily cap, and watch the new copy arrive.
- Trending and Popular rows, title and people pages, trailers, and copying users and requests
  from Ombi, Overseerr, Jellyseerr or Seerr.
- Watch history read from Plex for each linked user (on/off in Settings), so Requestarr knows
  who has watched what.
- Watch as you go: a long show downloads a season ahead of where its requester is on Plex.
- No longer needed: people say what can go; admins see its size and who watched it, and free it
  up (Radarr or Sonarr stop watching it and delete its files) only when they approve.
- Cast photos TMDB lacks come from Plex, then Wikimedia Commons (by TMDB person number, credited);
  anyone with none gets a film strip with their initials.
- Light and dark looks: each person picks in the account menu or on My account, or it follows
  their device.
- Your own data: **Export my data** on My account downloads one file with everything Requestarr
  keeps about you (your account, requests, problem reports, alerts, searches, linked accounts and
  watch history), never a password, key or anyone else's name (an admin's alerts about others keep
  only their title). **Delete my account** is beside it.
- An account menu at the top right (My account, Alerts, Theme, Language, Keyboard shortcuts, Sign
  out), with Restart for admins: it waits for a running backup or timer, then the page reloads by
  itself.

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

Then open `http://<your-server>:7979` from your home network and make the admin account. Until
that's done, nothing else works. So that a stranger can't claim a fresh install that faces the
internet, the first admin can only be made from the home network, or with the one-time setup code
Requestarr writes to its log (`docker logs requestarr`, or `logs/requestarr.log` in the data
folder). The setup page asks for the code when it's needed. The image runs on x86 (amd64) and ARM
(arm64).

Synology, Unraid and other step-by-step guides: [the Requestarr wiki](https://wiki.mrjustin.studio/requestarr).

**Updating:** `docker compose pull && docker compose up -d`. Everything is kept in `data`. The
first start after updating from an image that ran as root gives the data folder to `PUID:PGID`.

**Which tag:** `:latest` is the newest full release. `:1` or `:1.2` stays on that line's newest
fix, and `1.2.0` stays put. `:beta` is the newest of all, betas included. Image tags have no "v".

**Check a download (optional):** every full release's image is signed and lists the packages
inside it (a beta's too, unless its notes say "Not signed"). With the GitHub CLI, signed in
(`gh auth login`): `gh attestation verify oci://ghcr.io/mrjustinstudio/requestarr:1.0.0 --owner mrjustinstudio`.

## Set it up

On the Settings page, under Connections, connect Radarr and Sonarr: paste each one's address and API key
(Settings, General in Radarr/Sonarr), press Test, and pick the folder and quality profile for
new requests. For books and games, connect Bindarr and Arcadarr the same way; they only need
the address and an API key, and choose folders and quality themselves.

Radarr and Sonarr can each have their own folder, quality profile and tags for **anime**. A
title is anime when TVDB's genre says so (shows), when TMDB has it under its "anime" keyword, or
when it's Japanese animation (by TMDB, or Radarr's own lookup). TMDB's part needs the TMDB key,
and it's only asked for a server with anime settings: elsewhere nothing changes. Anime shows go
to Sonarr as the "anime" series type. With anime settings on a Radarr or Sonarr (not a 4K one),
Discover also shows **Popular anime** (movies and TV) from TMDB.

**Manga** come through Bindarr too: a request is a whole series from AniList (`anilist.co`,
which Bindarr asks; it needs no key), and approving it has Bindarr want every volume, new ones
too, and look for them. Titles AniList marks as adult are left out for everyone: in search and
when asking, and a series AniList marks adult later isn't sent. Only a Bindarr new enough to say which
those are; an older Bindarr shows no manga at all, and admins see "Update Bindarr to ask for
manga". A series already in Bindarr shows as on the server or requested, and isn't asked for
again: what Bindarr does with it is the admin's choice there.

**Magazines** are asked for by name, through Bindarr. Search shows the magazines Bindarr already
has, then (with Magazines picked) a card to ask for the name as typed; it asks no other service. Capitals, accents and
apostrophes don't count ("Élan" and "elan" are one request). Approving it adds the magazine to
Bindarr wanting new issues, and has Bindarr look for them in its indexers by that name; the
request is ready once the first issue is in. A name Bindarr has already isn't asked for again. A
Bindarr from before magazines shows none ("Update Bindarr to ask for magazines" for admins).

**Podcasts** go to Audiobookshelf. Connect it under Connections with an API key made by an admin
account (Settings, API Keys in Audiobookshelf), press Test, and pick its podcast library, the
folder in it, and how many episodes to keep of each podcast (10 unless changed; 0 keeps them
all). Search asks Audiobookshelf, which asks Apple's podcast directory (`itunes.apple.com`) by the
words searched and the person's country; Requestarr itself only fetches the cover pictures from
Apple, through its picture proxy. Cards show who makes a podcast, how many episodes it has, and
Explicit when the podcast's own label says so. Approving a request searches again
and adds the podcast with the feed address from that answer (never one a browser sent), has
Audiobookshelf download new episodes on their own, and downloads the newest three at once (asked
once more if none is in half an hour later); the request is ready once an episode is in, with a
Listen link to Bookend when Bookend is connected. A folder name another podcast has gets Apple's
number after it.
A podcast Audiobookshelf has already isn't asked for again. Audiobookshelf sends no webhooks, so
its requests are followed on the regular check. A role can **hide explicit podcasts** (Settings,
Roles; off unless turned on): it uses the podcast's own label, and many ordinary shows are marked
explicit for swearing. Its people don't find those in search and can't ask for or join them, nor
can someone ask for them for that person; others' requests for them aren't shown to it, and
requests made before it was turned on stay. Admins are never limited by it.

**YouTube channels** are added by hand: Requestarr never talks to YouTube or Pinchflat. They're
off unless an admin ticks **Take requests for YouTube channels** (Settings, Connections, YouTube
channels); while off, YouTube shows nowhere and asking answers like a kind that isn't set up.
People then ask for a channel on Search by pasting its address (`youtube.com/@name`,
`/channel/UC…`, `/c/…` or `/user/…`; handles in any alphabet), typing its name, or both. The address is only checked to
look like a channel's, never opened. Once approved (auto-approve only skips the approval), the
channel waits under Approvals, YouTube channels to add, with its address; someone adds it by hand,
in Pinchflat or another tool, and presses Mark done, and whoever asked hears it's in. One that
can't be found is declined there with a reason. Pinchflat's address on the same card is optional:
it only adds an Open Pinchflat link. Admins hear about each approved channel to add. The same
channel asked for again, however its address is written, adds the person to the first request.
A channel counts as one against a limit. Turning it off keeps the requests already made. Problem
reports and Get a better copy aren't offered for channels.

**Subtitles** come from [Bazarr](https://www.bazarr.media), connected on Settings, Connections
with its address and API key (Bazarr's Settings, General, Security). Bazarr has to be connected to
Radarr and Sonarr itself; nothing about subtitles shows anywhere until it's set up, and while
Bazarr is down or slow pages load as usual without it. A movie's page, each episode of an open
season, and My requests (movies and shows on the server) then show the subtitle languages there,
the ones inside the video, and the ones Bazarr's language profile wants but doesn't have (or No
subtitles yet, with asking still offered). People
whose role can ask for subtitles (Settings, Roles; both starting roles, and roles that can ask for
a better copy of movies or TV, can on the update) ask for a language as **missing**, or for one
that's there as **wrong** or **out of sync**. It goes through approvals, roles, auto-approve and
limits like any request; the same language and problem asked again joins the first request.
Approving it has Bazarr search (missing), sync the file with the video (out of sync), or look for
one of the same kind (hearing impaired or not, forced or not) from another subtitle site and
download it in its place (wrong). A file Radarr or Sonarr renamed since is found again.
Whoever asked hears when it's in, or that none was found (after Bazarr's search is done, or six
hours at most); a failed one can be approved again to try again. Older Bazarrs that do the work
before answering work too. Requestarr never deletes a subtitle file, and a file Bazarr didn't make
itself (one someone put next to the video, or uploaded through Bazarr) always waits for an
approver, with a note saying so, even for those who approve their own: for out of sync that's the
file synced, for wrong any file in that language, since the new one may be saved under any of
their names. What Bazarr's API can't do: it handles one Radarr and one Sonarr, so subtitles show for the
titles of those; "wrong" only finds languages in the title's language profile; and a new download
in the same language may replace the old file of the same name (that's the replacement). Problem
reports and Get a better copy aren't offered for subtitle requests.

What Plex, Jellyfin or Emby has (Settings, Sign-in) counts as on the server too, even when Radarr,
Sonarr or Lidarr don't manage it: it isn't offered for request, and a request is ready once the
library has it. Albums are matched by their MusicBrainz numbers (release group or release), or else
by artist and title.

Radarr and Sonarr can each have more than one server (Add another Radarr): new requests go to
the default one, and what any of them has counts as on the server. A server added as a 4K Radarr
or 4K Sonarr takes only 4K requests; turn on "Ask for movies and shows in 4K" for the roles that
may ask (Settings, Roles), and they get Request in 4K on title pages.

For music, connect Lidarr the same way, with a metadata profile too (which release types are
offered: albums, EPs, singles, live and so on). Lidarr can list the albums only of artists it
already has, so for the others Requestarr asks **MusicBrainz** (`musicbrainz.org`, the open
music database Lidarr is built on) by the artist's or album's MusicBrainz number. Nothing about
your server or your people is sent; it's an ordinary visit with "Requestarr" and
requestarr.app as the program's name, at most once a second, and answers are kept for up to a
day. Requestarr fetches the covers from the **Cover Art Archive** (`coverartarchive.org`), so
browsers never visit it. Turn MusicBrainz off under
Settings, Connections, on the MusicBrainz card (it shows once Lidarr is connected): artist pages
then list only what Lidarr's own album search finds, and an album's tracks show once Lidarr has
it.

Discover's Music tab shows **Popular albums**: the albums played most last week on
**ListenBrainz** (`listenbrainz.org`, MusicBrainz's open listening site). Requestarr asks it once
a day, with no account, and sends only its own name, version and website address
(`requestarr.app`): nothing about your server or your people. If ListenBrainz doesn't answer,
the last list stays, for up to two weeks, and it's
asked again six hours later. When ListenBrainz sends its browser check (a web page) instead of the
list, Requestarr doesn't work around it: there's no list that time (the six hours hold over a
restart too). The ListenBrainz card under
Settings, Connections shows the last list and why a newer one didn't come; turn it off there, and
ListenBrainz is never asked. With no list, the Music tab says so and offers Search.

### Tags and rules for where requests go

Tags help Radarr and Sonarr sort what Requestarr sends (their own rules, cleanup tools like
Maintainerr). Each Radarr and Sonarr can have tags too:

1. Open Settings, Connections, and press Edit on a Radarr or Sonarr.
2. Type the tags under "Tags for everything sent here", with commas. Tags use letters, numbers
   and dashes; spaces become dashes.
3. Tick "Also tag who asked" to tag each title with its asker's user number and name, like
   `7-mom`.
4. Press Save. Requestarr makes any tag Radarr or Sonarr doesn't have yet, and adds the tags to
   titles it already has, too.

Rules send some requests somewhere else (the box "Where requests go", under the servers):

1. Press Add a rule, name it, and pick the Radarr or Sonarr it sends to under "Send to".
2. Under When, fill in only what matters: genres, the original language, TMDB keywords (like
   `anime`), the users who asked or their roles. Every part you fill in must match; inside
   a part, any one choice will do. A rule with nothing filled in takes every request.
3. Under Then use, pick a quality profile, a folder and more tags, or leave them as the server's.
   For Sonarr, a rule can also pick the series type (standard, anime or daily).
4. Press Save rule. Use the arrows to order the rules: the first one that matches wins.

Requests no rule takes go to the default server. A rule for a 4K server only takes 4K requests.
What an admin picks for one waiting request (its profile and folder) still wins over a rule, and
a waiting request says which server and rule it goes to. Genres, languages and keywords come from
TMDB, so rules that use them need the TMDB key; when TMDB doesn't answer, those rules are skipped.
A folder or profile that a rule (or an admin, for one request) picks wins over the server's anime
folder or profile, each on its own.

### Asking for someone else, and picking where it goes

Admins and request managers can ask for a movie, show, book or comic for another user:

1. Open its page (a movie, show, book, or a comic's run, issue or story arc) and press "Request
   options…" under its Request button. Books and comics have only "Ask for"; games have no page
   of their own, so they are asked for from Search, for yourself. On an author's or series page,
   the options are for Request all, Request series and Request selected.
2. Under "Ask for", pick the person. Users whose role can't ask for this kind are greyed out.
3. Press Request (or pick seasons first). The request is that person's: it's on their My
   requests, they get its alerts, and it's approved at once. Their request limit doesn't stop it,
   but it counts.

In the same box, admins, request managers and roles with "Pick the server, quality profile and
folder when asking for movies and shows" (Settings, Roles) can pick:

1. The Radarr or Sonarr (when there's more than one), or "Where the rules send it".
2. The quality profile and folder, or that server's default.

Picking any of these keeps the request on that server: rules for where requests go don't move
it. Requests from roles that can pick still wait for approval as usual. The picks are for the
regular request; Request in 4K goes to the 4K server. Admins and request managers can also change
the server of a waiting request with Change (Approvals): save, then press Change again to pick
that server's profile and folder.

### Keeping media-server people in step

Once Plex, Jellyfin or Emby is connected (Settings, Sign-in), press "Keep people in step" on its
card. Once a day, and when you press "Save and run now", Requestarr can:

1. Make a user for each person new on the server, with the role you pick (that role is also
   what a user made at a first sign-in or with "Import people" gets).
2. Turn off someone who lost access to the server, or whose account the server
   turned off. They come back on when they have access again. Admins are never turned off, and a
   user you turned off yourself stays off.
3. With Plex, copy each person's email from plex.tv, for email alerts. An email someone typed
   themselves is kept.

Tick the people to leave out, and they're never made, turned off or changed. A person whose name
matches a user that isn't linked yet gets no new user (it may be them): link them with
"Import people". Nothing is ever deleted. If the server lists nobody but its owner while two or more people
would lose access, that looks like a hiccup, so nobody is turned off that time.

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
| `REQUESTARR_URL_BASE` | (none) | Serve everything under a sub-path, like `/requestarr` (see "Under a sub-path" below). Empty serves at the root |
| `REQUESTARR_EXPO_ACCESS_TOKEN` | (none) | Only for the phone apps (in testing): Expo's push access token, when "enhanced push security" is on |
| `REQUESTARR_ALLOW_REMOTE_SETUP` | `false` | Let anyone make the first admin from outside the home network, without the setup code. Rarely needed |
| `REQUESTARR_CHECK_MINUTES` | `5` | How often approved requests are checked (0 = only on webhooks) |
| `REQUESTARR_DISCOVER_REFRESH_MINUTES` | `15` | How often Discover's saved lists are refreshed in the background (0 = only when a page finds them old) |
| `REQUESTARR_REPORT_INBOX_SECONDS` | `30` | How often `reports/updates/` is read for problem report changes (0 = never) |
| `REQUESTARR_LIBRARY_SECONDS` | `3600` | How often the Plex, Jellyfin and Emby libraries are read: what they have counts as on the server, and gets "Play on Plex" links (0 = never) |
| `REQUESTARR_WATCH_SECONDS` | `900` | How often Plex's play history is read for what each user watched (0 = never; also a switch in Settings) |
| `REQUESTARR_LOG_LEVEL` | `INFO` | Log detail |

### Signing in and out

A browser stays signed in for 30 days from when it signed in; the phone and TV apps stay signed
in while they're opened at least once every 30 days. Each sign-in is kept on the server: only a
hash of its id, the browser and system (or, for the apps, the kind of device or its model, like
"iPhone" or "Pixel 8", never the name you gave it) and when it was made and last used, never an
address. **Sign out** ends that sign-in on the server, so a copy of its cookie or token stops
working too; other browsers and the apps stay signed in. A new password ends every other sign-in
(the device you changed it on stays signed in); an admin's password reset and turning a user off
end them all. Choosing a first password for a profile made from a Plex, Jellyfin or Emby sign-in,
or linking a media account, needs a sign-in from the last 10 minutes. Sign-ins that ran out are
cleared each day. Updating from 0.9.0 signs everyone out once, the apps too.

**My account > Where you're signed in** lists each browser, phone and TV signed in to your
account, with when it signed in and was last used. **Sign out** next to one ends just that one,
such as a lost phone, and stops its alerts. **Sign out everywhere** ends them all, this browser
too, and stops their alerts, without changing your password. Signing out in a browser or the
phone app also stops its alerts. Alerts turned on before this version belong to their sign-in
once that browser or phone opens Requestarr again; until then the list says so.

### Pictures and trailers

Posters, covers, cast photos and logos from TMDB, MusicBrainz, Bindarr's book sites and the others
are fetched by Requestarr and shown from Requestarr, so on the website your browser never visits
those sites and they don't see what you look at. Requestarr fetches only pictures (up to 10 MB)
and only from the public internet, never from your own network; one it can't get shows a plain
placeholder. A picture over 250 KB is made smaller first, and TMDB posters are asked for at a
small size, so a page of twenty posters stays light. The phone and TV apps still load pictures
straight from those sites.

Trailers play in YouTube's privacy-enhanced player. Requestarr's pages keep other sites' content
apart from them, and the player is marked to load that way; a browser that can't load it like
that (Firefox today) shows **Play on YouTube** in the trailer pop-up instead.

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

### Sign in through the proxy (Authelia, Authentik, oauth2-proxy)

If a sign-in service sits in front of Requestarr and puts the user name in a header, people it
signs in are signed in to Requestarr too.

1. Trust the proxy first: `REQUESTARR_TRUSTED_PROXIES` names its address (never `*`; the header
   is ignored then).
2. Settings, Sign-in, "Sign in through your proxy": open it through the proxy. The card says
   whether the page came through a trusted proxy and what name the header holds.
3. Enter the header: `Remote-User` for Authelia, `X-authentik-username` for Authentik,
   `X-Auth-Request-User` for oauth2-proxy. An email header is optional; new users keep the
   address for alerts.
4. A sign-out address (like Authelia's `https://auth.example.com/logout`) makes Sign out sign
   out of the proxy too. Without one, Sign out is hidden for people the proxy signed in.
5. Tick "Make a user for someone new" to let anyone the proxy signs in become a user (role
   User). Off, only names that match a user here sign in.
6. Tick "Sign people in from the header" and Save.

The first time a name comes through, it's linked to the user with exactly that user name (or
a new one), and stays linked if the user is renamed. Requestarr trusts the proxy: whoever it
names gets that account, admins included. So:

- The proxy must remove the header from visitors' own requests, on every address it lets
  through without signing in. Otherwise anyone could send it.
- Only turn it on when the sign-in service decides who people are (no open sign-up).

Password, Plex, Jellyfin and Emby sign-in keep working, and the phone and Apple TV apps sign in
as before. A name the proxy sends with no user here falls back to a password sign-in.

### Under a sub-path

To reach Requestarr at an address like `https://example.com/requestarr`:

1. Set `REQUESTARR_URL_BASE=/requestarr` and restart Requestarr.
2. Point the proxy's `/requestarr` at Requestarr, and pass the path on as it is. Don't strip
   it: Requestarr expects `/requestarr/...`. For nginx, that's
   `location /requestarr/ { proxy_pass http://requestarr:7979; }` (no path after the port).
3. Open `https://example.com/requestarr`. Requestarr's own address
   (`http://<server>:7979/`) now goes to `/requestarr/` too.
4. In the phone and Apple TV apps, type the whole address with its path:
   `example.com/requestarr`.
5. Settings, Email: put the path in "Requestarr address for links in emails" too.
6. Radarr, Sonarr, Bindarr and Arcadarr: copy the webhook addresses again from Settings,
   Requests, "Following requests". They now have the path in them.

### Forgot the admin password

On the server, run `requestarr reset-password <user name>`
(`docker exec -it requestarr requestarr reset-password <user name>`; it runs as `PUID:PGID` too). It prints a temporary
password that has to be changed at the next sign-in.

## Backups

System, Backup (admins). A backup is one zip file with Requestarr's database (users,
requests, problem reports, alerts and every setting) and the profile photos. Never your media
and never the logs.

**Backups contain your keys** (Radarr, Sonarr, Bindarr, Arcadarr, TMDB, the mail account) and
the password hashes. Keep them private, like a password.

1. **Back up now** makes one. Each one in the list shows when it was made, its size and the
   Requestarr version that made it, with Download, Restore and Delete.
2. **Daily backup** is on to begin with: once a day Requestarr makes one by itself and keeps the
   last 7 daily ones (you can pick 1 to 60). Ones made by hand, before a restore or uploaded stay
   until you delete them.
3. **Restore** puts a backup from the list back, after asking. **Restore from a file** does the
   same with a backup you downloaded earlier (from this server or another one).
4. Before every restore, Requestarr backs up how things are right then, so a restore can be
   undone. People may have to sign in again afterwards.
5. A backup from an older Requestarr is upgraded when it's put back. One from a newer Requestarr
   is refused: update first.

Backups live in `backups/` in the data folder (`/data/backups` in Docker). Copying that folder
somewhere else now and then keeps a copy safe if the disk dies. Restoring and making keys need an
admin who is signed in; an admin key can make and download backups but not restore one.

## Status and updates

**System** (admins, last in the sidebar) has the same pages as Radarr and Sonarr:

1. **Status:** health checks (the database, writing in the data folder, free space, backups and
   whether every task worked), each problem with a **How to fix** link, then About (version,
   database size and schema version, free space, last backup, when it started, what it runs on,
   the data folder) and links to the guides, the website and the code. **Copy diagnostics**
   copies a short report for a bug report: version, sizes, counts, checks, tasks and recent
   warnings, in English, with names, addresses, keys and file paths left out.
2. **Tasks:** what Requestarr does by itself: how often, when each one last ran, whether it
   worked, and when it runs next, with **Run now**.
3. **Backup:** see Backups below.
4. **Updates:** every Requestarr version with its notes, the one this server runs marked "You're
   on this one", and how to update the container. Requestarr never updates itself.
5. **Events:** what admins changed and who did it, newest first, with a filter by area: users
   and roles, settings and connections, alert services, routing rules, app keys, copying in from
   Ombi, Seerr or a media server, freeing up space, backups and restores, tasks run by hand, the
   on-screen log, restarts and setup. It also lists each person's own password changes and
   account deletions, and what Requestarr did by itself: a user added or turned off and on by
   Keep people in step, or made at a first media-server sign-in. A change made with an admin key
   shows the name of the admin who made the key. Events are kept 90 days; when a user is deleted, their name comes out of every
   event (backups made before that still hold the list as it was). An event never holds a key,
   password or token, only names. Requests and problem reports keep their own history and
   aren't listed here.
6. **Logs:** the log, with a level filter, search, **Show older** and **Clear** (it empties the
   whole on-screen list; the log files are kept), and the log files to download.

The System link counts what needs a look: each health check that failed, plus one when a newer
version is out. The old addresses (Settings, Status; Settings, Backups; Logs) open the new pages.

**New versions:** once a day Requestarr asks GitHub for its releases
(`api.github.com/repos/mrjustinstudio/requestarr/releases`). Nothing about your server, your
people or your requests is sent; it's an ordinary visit with "Requestarr" as the program's name.
When a newer version is out, admins see a small banner linking System, Updates, and Status says so
too. A full release is only offered full releases. A beta is offered the next beta, or the full
release if that's newer, and System, Updates marks betas. If the server is offline, nothing
breaks: the last answer stays and Tasks says GitHub couldn't be reached. Turn it off on System,
Updates.

**Health:** `GET /api/system/health` needs no key. It answers `{"ok": true, "version": "…"}`
while Requestarr runs and can read its database, and 503 with `"ok": false` when it can't. The
Docker image's health check uses it.

**Upgrades:** the database remembers its schema version. A newer Requestarr upgrades it at start,
one numbered step at a time, and a database from a newer Requestarr is left alone (Requestarr says
so and stops). Back up before a big upgrade anyway: System, Backup, Back up now.

## Problem reports as files

Requestarr keeps every problem report in the data folder too, so another tool (or you)
can read them without signing in:

- `reports/problem-reports.jsonl`: one report a line, newest first: what it's about
  (title, kind, an album's artist, TMDB/TVDB/book/game/album ids), the reason and the person's note, who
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

After a run, "Who's who" lists each Ombi user and the user their requests go to. If someone
has two Ombi users, or an Ombi user is someone who is already a user here under another
name, pick that user there; pick "A new user" for someone who only shares a name with a
user here. Then do a trial run again before Copy now.

What gets copied:
- Each Ombi user becomes a user here with no password yet. The Users page counts them and can
  show only those; use "Set first password" and pass it on. They choose their own at their
  first sign-in. Ombi admins stay
  admins, power users become request managers, auto-approve for movies or TV is kept kind by
  kind, and disabled users stay off. Their email is kept for alerts, which they turn on themselves.
- A user name that's already in Requestarr (often yours) is taken to be the same person: their
  Ombi requests go to that user, unless Who's who says otherwise.
- Ombi keeps newer shows by their TMDB number; Sonarr needs the TVDB number. Requestarr asks
  TMDB, then tries the show's IMDb number on TMDB, then Sonarr by exact title and year. A show
  still without one is left out, and the trial run says what was tried.
- Open movie and TV requests, with their dates. Ones Ombi approved are followed if Radarr or
  Sonarr has them; otherwise they wait for your approval. Anything already on the server, or
  already requested here, is left out, and so is a movie asked for in 4K only (4K requests
  aren't copied). Music, issue
  reports and Ombi's request limits aren't copied.
- No alerts are sent for copied requests.

## Moving from Overseerr, Jellyseerr or Seerr

Seerr is Overseerr and Jellyseerr joined, and all three answer the same way, so one import
covers them. Like the Ombi import, it only reads, and it runs a trial first.

1. Connect Radarr and Sonarr first (and the 4K ones, if Seerr had 4K servers).
2. On the Settings page, under Seerr, enter Seerr's address (for example
   `http://192.168.1.10:5055`) and its API key (in Seerr: Settings, General, API Key).
   "Connect to Seerr" checks both.
3. Press "Trial run", read what it found, fix Who's who if needed, then "Copy now".

What gets copied:
- Each Seerr user becomes a user here. Admins stay admins, people who manage requests become
  request managers, and auto-approve for movies or TV is kept kind by kind.
- People keep signing in the way they did: a new user is linked to their Plex, Jellyfin or Emby
  account, so they sign in with it (once that sign-in is on, under Settings, Sign-in). A user
  already linked to the same account is the same person. A user matched only by their user
  name is never linked: pick them in Who's who to link them.
- Open requests: waiting, approved, and approved but failed to send. Declined and finished ones
  aren't copied, nor is anything already on the server. 4K requests go to the 4K Radarr or
  Sonarr; without one they're left out. Titles, years and posters come from Seerr itself.
- Seerr's 4K permission isn't copied (turn on 4K for a role instead), nor are request limits,
  issue reports or each person's own alert settings.
- No alerts are sent for copied requests.

## Other apps, scripts and dashboards

Settings, Apps makes two kinds of keys. Each is shown once, when it's made.

- **App key**: for another app that asks for games for people, like The Vault.
- **Admin key**: for your own scripts and dashboards. It acts as the admin who made it and can
  do what they can, except make or delete keys, restore a backup, and save a new Plex server
  address. It stops working when that admin is turned off or stops being an admin. Keep it as safe
  as a password.

### App keys

The app sends `X-Api-Key: <key>` and `X-Requestarr-User: <user name>`:

| Route | What it does |
| --- | --- |
| `GET /api/service/ping` | Checks the key (and the user name, if sent). `user_ref` stays the same for a user and changes if they are deleted and made again. |
| `POST /api/service/requests` | `{"kind": "game", "platform": "n64", "title": "…", "names": […], "link": "https://…"}`: asks for a game from Arcadarr's list for that system. 201 with the request; 409 already there, wanted or asked for (with `request`); 429 limit reached; 422 unknown system or game. |
| `GET /api/service/requests?kind=game` | That person's requests. |
| `DELETE /api/service/requests/{id}` | Takes back their own request while it waits. |

The request is that person's: their limits and alerts. It always waits for an admin to approve
it, since whoever holds the key can name anyone. Approving adds the game to Arcadarr as wanted.

### Admin keys

Send `X-Api-Key: <key>` on every call, with no user name. These routes stay steady between
versions:

| Route | What it does |
| --- | --- |
| `GET /api/requests?status=pending` | Everyone's requests, newest first (`status` and `limit` optional). |
| `GET /api/requests/{id}` | One request. |
| `POST /api/requests/{id}/approve` | Approves a waiting request and sends it on. |
| `POST /api/requests/{id}/decline` | `{"reason": "…"}`: declines it; the reason is shown to the person. |
| `GET /api/problems` | Everyone's problem reports. |
| `GET /api/users` | Every user. |
| `GET /api/system/info` | Version, database size, last backup, health checks, tasks, new version. |
| `GET /api/system/badge` | The count on the System link: failed health checks, plus one for a new version. |
| `GET /api/system/updates` | Every Requestarr version with its notes, and which one this server runs. |
| `GET /api/system/events` | System, Events: what admins did, newest first (`before`, `area`, `limit`). |
| `POST /api/system/jobs/{key}/run` | Runs a task now. |
| `GET /api/settings/backups`, `POST /api/settings/backups` | Lists backups; backs up now. |
| `GET /api/settings/backups/{name}` | Downloads a backup. |

An admin key opens the website's other admin routes too, but those change with the website.

### The API description

All of these are in [docs/openapi.json](docs/openapi.json) (OpenAPI 3.1), also shown on the API
Docs page of [requestarr.app](https://requestarr.app). After changing one of them, run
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
