# Changelog

All notable changes to Requestarr. The format follows [Keep a Changelog](https://keepachangelog.com/),
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.10.0-beta.3] - 2026-12-31

A beta: the image tag is `:beta` (or `:0.10.0-beta.3`); `:latest` stays on 0.9.1.

**Before you update:** nothing has to be done by hand. The database doesn't change.

### Added

- **Phone and Apple TV apps: "server too old".** On Discover (phone) and Home (Apple TV), the apps
  say plainly when the server runs a Requestarr older than they need (0.10.0-beta.1, the oldest
  tried with them), with the version the server runs and how to update it (admins) or whom to
  ask (everyone else). Nothing shows when the server is new enough or can't be reached.
- **Phone and Apple TV apps 0.10.0** catch up with the website. Search finds manga, magazines
  (with the card to ask for a name as typed) and podcasts; the phone asks for a YouTube channel by
  its address or name. A movie on the server shows its subtitles and asks Bazarr for a missing,
  wrong or out-of-sync language (each episode of a season on the server too, on the phone); My
  requests shows each movie's and show's subtitles, and Approvals warns about a subtitles file
  Bazarr didn't make. Discover (Home on the TV) has Popular anime for movies and TV. On the phone,
  admins and request managers get **Request options…** under Request on a movie, show or album:
  ask for someone else, and pick the server, quality profile and folder. The Apple TV leaves out
  what needs typing or many picks (YouTube channels, Request options). Each part shows only once
  the server has it, so the apps keep working with an older Requestarr. The opening screen gives
  up waiting after 3 seconds and shows a spinner instead, and opens on sign-in, erasing nothing,
  when the phone's safe storage can't be read. The fix for the crash on opening (an iPhone
  without plural rules in its JavaScript engine) is in these builds.

- **A width check for the website** (`frontend/e2e/widths.e2e.js`, in the browser checks). It
  opens the sign-in page, and every main page as a member and as an admin, at 320, 390, 768 and
  1440 px, in English and German, with the account and phone menus open and Search showing
  made-up results of every kind (long titles, a long word, pictures, Notify me, a problem report
  open) and Discover made-up rows on every tab. It fails if the page is wider than the screen,
  anything runs past the screen's edge or is cut off sideways by a box around it, words run out
  of a button or line or reach a button's border, or a cover or picture is drawn out of its
  shape. Title pages and dialogs aren't opened. The first run (which
  makes the made-up admin) is now its own step, so a journey that fails doesn't skip the width
  check.

### Fixed

- **Nothing runs off a narrow screen.** On a phone, magazine and podcast results ran past the
  right edge, cutting off the Request and Report buttons. Result cards now fit, and a button that
  has no room goes under the one before it. The same is fixed on Approvals, Discover, Problems,
  Settings and the sign-in page, for long titles and for longer languages such as German.
- **Covers keep their shape.** With a problem report open, a podcast's cover stretched to the
  full height of the card. Now it stays at the top, on book and series cards too.
- **Words fit their buttons.** A label on two lines makes its button taller instead of spilling
  out, and a word too long for its line breaks onto the next one.

## [0.10.0-beta.2] - 2026-12-31

A beta: the image tag is `:beta` (or `:0.10.0-beta.2`); `:latest` stays on 0.9.1.

**Before you update:** nothing has to be done by hand. Requestarr backs up its database before
it changes it (schema 25 to 29), and everything you set up keeps working. Podcasts, YouTube
channels and subtitles show nothing until an admin sets them up on Settings, Connections.
Magazines need a Bindarr that has them.

### Added

- System, Logs has **Clear** (it asks first, then empties the whole on-screen list, every level;
  the log files are kept), **Show older** for lines past the newest 200, and a **Log files** list
  with a **Download** button for each file, as in Radarr and Sonarr. The server could already do
  all three; the page couldn't. Log lines show your own time zone, file sizes use your language's
  decimal mark, and the page says when log files are off.
- **Magazines.** Ask for a magazine by its name, through Bindarr. Search shows the magazines
  Bindarr already has (with the publisher and how many issues are in), then, with Magazines
  picked, a card to ask for the name as typed. Capitals, accents and apostrophes don't count, so "Élan" and "elan" are one
  request, and others asking for the same name join it. Approving it adds the magazine to Bindarr
  wanting new issues and has Bindarr look for them by that name; the request is ready once the
  first issue is in, with a Read link to Bookend when Bookend is connected. A name Bindarr has already isn't asked for
  again. A name counts as one magazine against a limit. Problem reports fit magazines, with the
  fix done in Bindarr. Needs a Bindarr with magazines; an older one shows none ("Update Bindarr to
  ask for magazines" for admins). On the update, roles that could ask for every kind (both
  starting roles, and any role with all seven kinds) can ask for magazines too, and auto-approve
  lists that had every kind gain magazines; a role or person with fewer kinds gains nothing. Each
  Magazines limit starts as the Comics limit: each role's, each person's and the server's default.
  Database schema 26 (two new columns; an upgrade keeps everything). Not in the phone and TV apps
  yet.
- **Podcasts, through Audiobookshelf.** Connect Audiobookshelf (Settings, Connections) with an API
  key made by an admin account, then pick its podcast library, the folder in it, and how many
  episodes to keep of each podcast (10 unless changed; 0 keeps them all). Search finds podcasts in
  Apple's podcast directory through Audiobookshelf's own search, in each person's country, with
  who makes each one, how many episodes it has and Explicit when the podcast's own label says so. What a request keeps
  comes from that search, not from the browser. Approving it searches again and adds the podcast
  with that answer's feed address, in the library folder as Audiobookshelf has it then, with new
  episodes downloading on their own and the newest three at once (asked for once more if none is in
  half an hour later); it's ready once an episode is in, with a Listen link to Bookend's page for it when
  Bookend is connected. A podcast Audiobookshelf has already isn't asked for again, one added there
  by hand in the meantime is used as it is (by Apple's number or its feed), and one taken out of
  Audiobookshelf shows as removed. A folder name another podcast has gets Apple's number after it.
  A podcast counts as one against a limit. Search cards, request rows and Approvals say
  **Explicit** when the podcast's own label says so, and a role can **hide explicit podcasts**
  (Settings, Roles; off for every role unless turned on). Many ordinary shows are marked explicit
  for swearing, which the option says. Its people don't find those in search, can't ask for or
  join them (not through the API either), can't report one, and nobody can ask for one for
  them; others' requests for them aren't shown to it. Requests made before it's turned on stay.
  Admins are never limited by it, and request managers still see every request to approve.
  Problem reports fit podcasts, with the fix done in Audiobookshelf. Audiobookshelf sends no
  webhooks, so its requests are followed on the regular check (the tracking box lists it with the
  others). On the update, roles that could ask for every
  kind (both starting roles, and any role with all eight kinds) can ask for podcasts too, and
  auto-approve lists that had every kind gain podcasts; a role or person with fewer kinds gains
  nothing. Each Podcasts limit starts as the Music limit: each role's, each person's and the
  server's default. Database schema 27 (four new columns: the Podcasts limits, the role option,
  and a request's Explicit mark; an upgrade keeps everything). Not in the phone and TV apps yet.
- **YouTube channels, added by hand.** Off unless an admin ticks **Take requests for YouTube
  channels** (Settings, Connections, YouTube channels; `GET`/`PUT /api/settings/youtube`); while
  off, Search, roles and asking treat YouTube like a kind that isn't set up, and turning it off
  keeps the requests already made. When on, Search offers Ask for a YouTube channel: paste the
  channel's address (`youtube.com/@name`, `/channel/UC…`, `/c/…` or `/user/…`; handles in any
  alphabet, as browsers copy them or as typed), type its name, or both. Requestarr only checks the address looks like a channel's; it never opens it or asks
  YouTube or Pinchflat anything. Approving sends nothing: the channel waits under Approvals,
  YouTube channels to add, with its address, until someone adds it by hand (in Pinchflat or
  another tool) and presses Mark done (`POST /api/requests/{id}/done`), and whoever asked hears
  it's in; one that can't be found can be declined there. Pinchflat's address on the same card
  is optional and only adds an Open Pinchflat link. Auto-approve only skips the approval, and
  admins hear about each channel to add. The same channel however it's written, or the same
  name, joins the first request. A channel counts as one against a limit; problem reports
  aren't offered. `GET /api/requests` takes `kind` to list one kind. On the update, roles
  and auto-approve lists that had every kind (podcasts too) gain YouTube channels; each YouTube
  limit starts as the Podcasts one. Database schema 28 (two new columns, the YouTube limits; an
  upgrade keeps everything). Not in the phone and TV apps yet.
- **Subtitles, through Bazarr.** Connect Bazarr on Settings, Connections (address and API key,
  with Test; Bazarr connects to Radarr and Sonarr itself). Until it's set up nothing about
  subtitles shows anywhere, and while Bazarr is down or slow every page loads as usual without
  it (the subtitle parts load on their own after the page and give up after a few seconds;
  Bazarr's lists are read in the background and kept, and a Bazarr that fails is left alone for
  a minute). A
  movie's page, each episode of an open season, and My requests then show the subtitle languages
  there (inside the video too) and the ones Bazarr's language profile still wants, or No
  subtitles yet. Only titles on the server ask Bazarr anything. Ask about subtitles asks for a
  language as missing, or for one that's there as wrong or out of sync (`POST /api/requests`
  with kind `subtitles`); the same language and problem joins the first request. It goes through
  approvals, roles, auto-approve and limits like other requests, with Subtitles as its own kind
  on roles and limits. Approving has Bazarr search for missing ones, sync an out-of-sync file
  with the video, or, for wrong ones, search every subtitle site and download the best match of
  the same kind (hearing impaired, forced) from a different site than the one that was wrong.
  The file is read again on approval, so one Radarr or Sonarr renamed is still found. Whoever
  asked hears when they're in, or that none were found once Bazarr's search is done (six hours
  at most, also when Bazarr can't read that title's history); a failed request can be approved
  again to try again, and admins' alert targets count it with ready requests. Older Bazarrs that
  search before answering, or have no job queue, work too. Requestarr never deletes a subtitle
  file (Bazarr's delete and blacklist are never used), and a file Bazarr didn't make itself (put
  there by someone, or uploaded through Bazarr) waits for an approver, with a note saying so,
  even for people whose requests approve themselves: for out of sync the file synced, for wrong
  every file in that language. Export my data has what was asked, not the server's file paths. New: `GET /api/subtitles/languages`,
  `GET /api/subtitles/movie/{tmdb_id}`, `GET /api/subtitles/tv/{tvdb_id}/season/{number}` and
  `POST /api/subtitles/requests`, which answer empty while subtitles aren't set up; a Follow
  subtitle requests timer (every 5 minutes) on Status. On the update, roles that can ask for a
  better copy of movies or TV (both starting roles among them) can ask for subtitles; auto-approve
  lists don't gain them, so those requests wait for approval until a role says otherwise. Each
  Subtitles limit starts as the Movies one. Database schema 29 (two new columns, the Subtitles
  limits; an upgrade keeps everything). Bazarr's API limits: one Radarr and one Sonarr, so
  subtitles show for those; "wrong" only finds languages in the title's language profile; a new
  download in the same language may replace the old file of the same name. Not in the phone and
  TV apps yet.

## [0.10.0-beta.1] - 2026-12-30

A beta: the image tag is `:beta` (or `:0.10.0-beta.1`); `:latest` stays on 0.9.1.

**Before you update:** nothing has to be done by hand. Requestarr backs up its database before
it changes it, and everything you set up keeps working. Three things to know:

1. **Everyone signs in once more**, on the website and in the phone and TV apps: sign-ins are
   kept on the server now, and the ones from before can't be told from a copied cookie.
2. **Changing the address of a saved connection or alert asks for its key or token again**, so a
   saved one never goes to a new address.
3. **The image has no pip in it any more.** Nothing in Requestarr uses it; if you ran pip inside
   the container yourself, that no longer works.

### Changed
- **The phone app's opening screen follows the phone's light or dark setting.** In light mode it's
  the magnifying glass in indigo and pink on a pale background (#eef0ff); in dark mode, the same
  look as before (#141641), larger. The mark is about half the screen's width on an iPhone, and
  Android 12 and later show all of it, with no corner cut. It's the same whichever app icon is
  picked. It comes with the next phone build.
- **Releases are signed and carry a parts list.** Each image has a build record (SLSA provenance)
  and a parts list (SBOM, SPDX) of every package inside it, and is signed through Sigstore by
  GitHub. Check a download with `gh attestation verify oci://ghcr.io/mrjustinstudio/requestarr:<version>
  --owner mrjustinstudio`. The release page has the build record and both parts lists as files.
- **Image tags:** a version (`1.2.0`, no "v"), `:1.2` and `:1` for its latest fix, `:latest` for
  the newest full release and `:beta` for the newest of all, betas included. A tag only moves
  forward: an older fix never takes `:latest` from a newer release, even when its release runs
  again later. A release must be a commit on main whose version has no image yet. A full
  release that can't be signed stops: its version tag is pushed, unsigned, and nothing else
  moves. A beta that can't be signed goes on, and its notes say so.
- **The tests and releases run on one pinned machine** (ubuntu-24.04 and Node 26.13.1), and
  every outside GitHub action and the images the builders run are pinned too. One extra test
  job runs the website on the newest runner and Node 26, so a newer machine fails there first;
  it never holds up a release.
- **Deeper checks run on every push to main and each week** (`quality.yml`), on a throwaway copy
  made from the image with made-up accounts and no way out to the internet: gitleaks over the
  whole history, Semgrep, Trivy on the image, a check that every signed-in route says 401
  signed out and every admin route 403 to a plain member, Schemathesis's odd input to every
  route, OWASP ZAP's baseline, Playwright journeys in light, dark and at phone size with axe on
  every page, and Lighthouse (100 for accessibility and best practices, 90 or more for speed,
  phone and desktop). `security.yml` runs CodeQL on the Python and JavaScript weekly and audits
  the packages (npm audit, pip-audit) when they change and each week.
- **Settings opens a list of its pages**, each with a line on what it's for, in the order of
  DESIGN-RULES B3.2: Requests, Connections, Email, Webhooks, Sign-in, Roles, Apps, Ombi, Seerr.
- **One Save for each Settings page** (DESIGN-RULES B3.4): Requests, Connections, Webhooks,
  Sign-in and Roles have a bar at the top with **Save changes**, greyed as "No changes" until
  something changes, and **Discard changes**, each an icon over its label. The cards' own Save
  buttons are gone, and switches (cast photo badges, MusicBrainz, watch history, Watch as you go)
  wait for Save changes too. Enter in a box or Ctrl/⌘ S saves the page (with nothing changed, it
  says so); a card that can't save says why and stays changed. Leaving the page with changes asks
  first ("Leave without saving?"), and so does closing the tab; signing out doesn't. Sign-in's
  optional proxy headers are under **Show advanced** (shown anyway once they're saved).
- **Every connection is set up and changed in its own window** (DESIGN-RULES A4.4): Radarr,
  Sonarr, Lidarr, Bindarr, Arcadarr, TMDB, email, Plex, Jellyfin, Emby, webhooks and alert
  services, the Ombi and Seerr imports, and routing rules. A card that isn't set up is grey with
  **Set up**; a set-up one lists what's saved, with **Edit**. The window groups its fields under
  headings and ends with Remove (red, on the left), **Test**, Cancel and **Save**; Enter or
  Ctrl/⌘ S saves it. **Test checks what's typed, before anything is saved**: the TMDB key, the
  mail account (it sends the test email with the typed settings), a webhook or alert service
  (it sends a test to the typed address), the Plex server and address, and Ombi or Seerr. Buttons
  are named the same everywhere: Save (not "Check and save", "Save email" or "Save rule"), Test
  (not "Test and load folders"), Remove.
- **Profiles is now Users** (DESIGN-RULES A2): the people list in admin is called Users, as in
  Radarr and Sonarr, where "profiles" means quality profiles. A person's own page stays My
  account, and the wording follows everywhere, in all five languages, on the website, the phone
  and the Apple TV: "Delete my account", "Your account can't ask for…", "New user", the Events
  page and the server's log. Deleting someone is now "Delete", and its box says "Delete Sam?"
  with one sentence of what happens, then Cancel and a red "Delete user". Quality profiles,
  metadata profiles and profile pictures keep their names. The page is still at /users.
- **One set of icons and one way to show dates** (DESIGN-RULES A1.7 and A2.4): the website's
  hand-drawn icons and the symbols used as icons (×, ↑, ↓, ✓, →) are Lucide icons now, the set
  Bookend uses, so the two show a format the same way. Dates read alike on every page: "Dec 29,
  2026" and "1:04 PM" in your language (US style in English, whatever the browser's own region).
  Anything from the last day says "just now", "5 minutes ago" or "2 hours ago", with the exact
  date and time when you point at it (requests, approvals, problem reports, alerts); Free up
  space and the library's last read say it the same way. "Since" on Status and Connections, and
  when a missing book was last looked for, say the time for today and the full date otherwise.
  English times say "PM", not "pm", here and in the request-limit message.
- **Every page has a title, grey shapes while it loads, and bigger buttons** (DESIGN-RULES
  C2.2, A3.1, A1.6): Discover, Search, My requests, Approvals, Free up space, Problems, Alerts,
  My account, Users, Settings and System each have one 24 px title at the top. Pages show grey
  shapes in their own layout while they load (Discover's poster rows, a title page's poster and
  title, a list's rows), never the bare word "Loading…", and "Still working…" after 5 seconds.
  "Show more" on My requests keeps its words and spins. Every kind of button is at least 36 px
  high on a computer and 44 px on a phone or touch screen (quiet ones were 34 px), links that
  look like buttons too.
- **A title's actions in one row** (DESIGN-RULES C2.5): on a movie, show, book or comic page the
  main action (Request, Notify me, or where it stands, and Play when it's on a media server) comes
  first, then up to three quiet buttons (4K, Trailer, TMDB, IMDb), then a **…** menu for the rest:
  Request options…, Get a better copy, Report a problem, No longer needed. What a menu item opens
  shows under the row, and Hide or Cancel puts you back on **…**. Thank-you notes for a report, a
  better copy or "No longer needed" are toasts. On a phone the row wraps to two lines; no more
  stacks of full-width buttons.
- **"Connected" only when it is** (DESIGN-RULES A3.6): each Radarr, Sonarr, Lidarr, Bindarr and
  Arcadarr card on Settings, Connections shows a green **Connected** only after the app answered
  in the last five minutes. When it stops answering, the card turns red with **Can't reach Radarr
  since 2:10 pm** (or "API key turned down since …", "Errors since …", or "Wrong address since
  …" when something else answers there: a redirect, a sign-in page, another app); it's grey with
  "Checking…" while it's asked. The page asks again each minute while it's open and when you come
  back to it, and the calls Requestarr makes anyway count too (a slow search, or the app's own
  error about something further on such as TMDB or a missing ComicVine key, doesn't make it
  "down"; Sonarr answering at a Radarr address is "Wrong address"). Testing another key in an edit
  window never changes the saved card. System, Status lists each app that's down, since when,
  with **How to fix** going to Connections (it asks in the background, so the page never waits),
  and the sidebar's System count counts it until nobody has checked for 15 minutes. The Ombi and
  Seerr cards say "Key saved" instead of "Connected".
- **No more browser pop-ups**: the 13 "are you sure" questions (removing a key, a role, a rule,
  an alert service, a user, a backup, a server; unlinking someone's Plex, Jellyfin or Emby
  account; disconnecting Plex, Jellyfin or Emby; new webhook addresses; deleting your own
  account) are the app's own window now: a title naming the action, one sentence of what
  happens, Cancel (picked first) and a red button named for the action, in your language
  (DESIGN-RULES A4). Screen readers hear the sentence too. Going Back while one is open answers
  no. Removing a role someone has doesn't ask: it says why it stays. Deleting a user who
  signs in with Plex, Jellyfin or Emby says signing in again can make a new one, and that Turn
  off keeps them out.
- **A page your role can't open says so**: Approvals, Free up space, Users, Settings (and its
  admin-only parts) and System say who can open them, with Go home, on the website and the
  phone's Approvals. They used to send you to Discover without a word. An address with no page
  now says "There's no page here" (DESIGN-RULES A3.7). Signing out goes to Discover, so the next
  person doesn't land on the last one's admin page. Old Overseerr and Jellyseerr addresses
  (/discover, /movie/…, /tv/…, /login, /profile) open the same page here.
- **The sidebar has two parts**: your own pages first (Discover, Search, My requests), then
  **Admin** (Approvals, Problems, Free up space, Users, Settings, System) for whoever can see
  them. Folded, Admin is a line. My account, Alerts and Sign out moved to the account menu.
  Problems stays with your own pages if you don't handle reports.
- **System has its own pages**, last in the sidebar, as in Radarr and Sonarr: **Status**,
  **Tasks** (the timers), **Backup**, **Updates** and **Logs**. Status and Backups left Settings,
  and Logs left the sidebar; their old addresses open the new pages. The API routes are
  unchanged.
- The new-version check asks GitHub for the list of releases (`/releases`) instead of only the
  latest one, and keeps their notes for System, Updates. Still once a day, still nothing sent
  about your server. The banner's "What's new" opens System, Updates.
- **The phone asks for alerts only when you turn them on**: it no longer asks right after
  sign-in. Tap Turn on phone alerts on Me. A phone that already allows them is signed up again
  after each sign-in, as before.
- **The phone and TV apps ask for less**: no Face ID entry on the iPhone or Apple TV (nothing
  used it), and the Android app no longer lists the storage, fingerprint, Face ID or overlay
  rights (the photo picker needs none of them).
- **Only what's set up shows** (website, phone and TV): movies, TV, books, comics and games whose
  app isn't connected (Radarr, Sonarr, Bindarr, Arcadarr) are gone from Search's filters,
  Discover's tabs and person pages, for everyone; People needs movies or TV. With nothing
  connected, Search and Discover say so. The sign-in status (and the phone and TV sign-in) lists
  the kinds that are set up, and a newly connected app shows at once.
- **Title page buttons** (website and phone; the icons and cast cards on the TV too): every button has an icon. On the server shows a
  check across the row; Get a better copy and Report a problem sit side by side, with their forms
  opening under them; "Watch the trailer" is now Trailer, sharing a row evenly with TMDB and IMDb,
  which show that they open a website. Cast and crew cards are all one shape: two lines for the
  name and one for who they play. The Apple TV draws the same Ionicons as the phone
  (`@expo/vector-icons` in `tv/`).
- **Search as you type**, on the website, phone and Apple TV: results start at 2 letters, once
  typing pauses (the TV waits a little longer). With no filter picked, Search looks in movies,
  TV, books, games, comics and people at once and shows them in labelled rows, each filling in as
  its source answers; a source that can't be reached says so in its own row. Movies, TV, Books,
  Games, Comics and People are now filters: pick any number, before or after typing; filtering
  what's already found doesn't search again, and All goes back to everything. A search for older
  words is stopped when new ones are typed. To go easy on the server and its sources, each
  source's answer is kept for 5 minutes on the server and for the session in the app, the same
  search running twice at once asks once, a source that says "too many requests" is left to rest
  for a minute, and one person can't run more than about 8 searches a second. Recent searches
  keep a search of every kind as "All".
- The health check (`/api/system/health`) also gives the version, and answers 503 when the
  database can't be read.
- **TMDB's notice moved to About** (My account on the website, Me, About in the phone app), with
  TMDB's logo and its exact wording. Discover and title and people pages show TMDB's logo with a
  small "i" that opens the notice, instead of the full sentence. About also lists the other credits,
  the license and a link to the source code. The Apple TV app keeps the notice on its pages, in
  TMDB's exact wording.
- In the dark look, faint grey words and text box outlines are a little lighter, so they read at
  WCAG AA contrast. The Delete for good button has white words on a darker red, for the same
  reason.

### Security
- **A failed save never shows what it was saving in the log.** A database error written to the
  log, with its traceback, could show the values being saved: an API key, a token, a password
  hash. They're left out now, so the log file, System > Logs and Copy diagnostics name the table
  and column only.
- **Pages take styles from Requestarr's own files only.** The website's policy no longer
  allows `'unsafe-inline'` styles, so a `style="..."` slipped into a page does nothing. The
  privacy and trailer pages, which have their own small style block, let in exactly that block
  (by its sha256 hash) and nothing else.
- **A "that doesn't fit" answer (422) no longer repeats what was sent**, so a typed password
  isn't sent back. Each error keeps `loc`, `msg` and `type`; `input` and `ctx` are left out
  (the API description always had them as optional), and at most 50 errors are listed.
- **A member's test alert no longer names the mail server.** When the test email can't go out
  because of the mail server's name, its port or the sender address, a member sees "The email
  didn't go out. An admin can see why in the log." and the reason goes to the log. Admins, and
  roles that change settings, still see the whole reason.
- **Pictures come through Requestarr.** Posters, covers, cast photos and logos from TMDB,
  MusicBrainz, Bindarr's book sites and the others are fetched by Requestarr
  (`GET /api/covers?url=`), so the website loads pictures only from Requestarr itself
  (`img-src 'self' data: blob:`, no longer any https site) and those sites don't see who looks at
  what. Requestarr fetches only http(s) addresses on the usual ports with no name or password in
  them, only from public addresses (never the home network, this machine or the NAS, including an
  IPv4 address carried inside an IPv6 one, and site-local IPv6: the name is looked up once and
  the connection goes to that checked address, and every redirect is checked the same way, at
  most 5), with no cookies or keys sent along, only pictures judged by their bytes (JPEG, PNG,
  WebP, GIF or AVIF, never SVG) of at most 10 MB, a few at a time and within 15 seconds, and
  keeps them in memory (64 MB at most) for six hours. A JPEG, PNG or WebP over 250 KB, not an
  animated one (TheTVDB's posters through Sonarr are about 560 KB), is made smaller first: at
  most 780 by 1,170 pixels, as WebP, with its colour profile. TMDB posters are shown and sent at
  TMDB's w342 size (about 30 KB), whatever size Radarr gave (`original`, about 1.8 MB) or a
  request was saved with, on the website, in the apps and in alerts; saved requests keep their
  address. A picture it can't get shows a plain placeholder. The privacy page says so. The phone
  and TV apps still load pictures straight from those sites. Copied from Bindarr, with those
  extra address checks.
- **Pages keep other sites' content apart** (`Cross-Origin-Embedder-Policy: credentialless` and
  `Cross-Origin-Resource-Policy: same-origin`). YouTube's trailer player is marked to load under
  it; browsers that can't load it that way (Firefox today) show **Play on YouTube** in the
  trailer pop-up instead of the player.
- **Signing out ends the sign-in on the server.** Requestarr 0.9.0's Sign out only cleared the
  browser's cookie, so a copy of the cookie kept working for up to 30 days. Now each sign-in is
  kept on the server (only a hash of its id, the browser and system or the app's name for the
  device, and when it was made and last used; never an address), and Sign out ends it, so a copy
  stops working at once. Other browsers and the apps stay signed in, and the phone and TV apps
  end their own sign-in on the server too when you sign out in them. A new password ends every
  other sign-in of that user (the device it was changed on stays signed in); an admin's password
  reset, the host's temporary password and turning a user off end them all. Restoring a backup
  keeps who is signed in now, for each person the backup has with the same password. Sign-ins that
  ran out are cleared each day. 0.9.0 is affected.
- **A browser's cookie can't be renewed as an app token.** The cookie and the phone and TV apps'
  token were the same kind of token, and Sign-in status gave a fresh one to anything sent as
  "Authorization: Bearer", so a copied cookie could keep itself alive forever. Now only an app's
  own sign-in is renewed; a browser's runs out 30 days after it signed in, however it's sent.
  0.9.0 is affected.
- **Everyone signs in once more after this update, the phone and TV apps too.** Sign-ins from
  before were never kept on the server, so they can't be told from a copied cookie and they all
  stop working (schema 24 adds the sign_ins table).
- **A first password or a media link needs a recent sign-in.** A profile made from a Plex,
  Jellyfin or Emby sign-in has no password to ask for, so a copied cookie could choose one, or
  link another media account, and keep a way in after Sign out. Now both need a sign-in from the
  last 10 minutes; otherwise Requestarr asks you to sign out and in again first. A password
  change that asks for the current password needs nothing more. 0.9.0 is affected.
- **A page left open stops getting live updates once it's signed out.** A status badge question
  held open (up to 25 seconds) now checks every 5 seconds that its sign-in is still on, and ends
  when it was signed out here or from another device.
- **Noting when a sign-in was last used never holds up a page.** It waits a moment at most for a
  busy database, then leaves it for later.
- **Odd input never ends in a server error.** A number too big for the database (past 2^63) in
  an address, such as `/api/requests/100000000000000000000`, ended in a 500 on 30 routes, and
  text with a broken character (half of a character pair, which can't be saved) did on 23 edit
  routes. Now both answer 422 with a plain message ("That number is too big.", "The text has a
  broken character in it. Nothing was saved."), whether the half is written as an escape, sent
  as raw bytes or in UTF-16, and when the body comes in pieces with no size given. A test sends
  a huge number to every address that takes one, and a null, very long text and a broken
  character to every field of every PATCH and PUT, one at a time inside an otherwise good body.
  0.9.0 and 0.9.1 are affected.
- **pip leaves the image** once Requestarr is installed, with the copy Python keeps for
  ensurepip: pip carries old copies of other packages that image checks report, and nothing at
  run time uses it. The build fails if pip is still there.
- **Security problems can be reported privately on GitHub** (the repository's Security tab,
  Report a vulnerability) as well as by email. SECURITY.md lists the published notices.
- **A saved alert token never goes to a newly typed address.** Changing the address of a saved
  ntfy, Gotify or JSON webhook alert, or testing it with a new address, now asks for its token
  (or Authorization header) again, as the email password and the API keys already did. Before,
  anyone who can change settings could point a saved one at their own server and get its token,
  which they can't see. Telegram, Pushover and Pushbullet tokens only ever go to those services,
  so changing their chat or user key still keeps the token.
- **The Plex sign-in only goes to your own Plex server.** When an address is typed under Plex, or
  found through plex.tv, Requestarr first asks it who it is without the Plex sign-in, and sends the
  sign-in only once it answers as the server you picked. Before, a typed address got it first, so
  someone else's Plex server (or anything else) at that address could keep it. A server's id isn't
  secret, so a new Plex address can now only be saved by an admin signed in to Requestarr, not
  with an admin key (`PUT /api/settings/media/plex` answers 403; Test and the other Plex choices
  still work with a key).

### Fixed
- **Saving the same thing twice at once works.** A double click on Save, or two people saving at
  the same moment, could end in a server error when the setting was new. Settings now save in one
  step that can't clash. A double click on Request, or two people asking for the same title at
  once, makes one request: the second waits its turn, then joins it or hears it's already
  theirs. Asks for other titles don't wait. The same goes for joining a request, saying
  something is no longer needed, new roles and users, first-run setup, and a phone or browser
  signing up for alerts. Anything that still clashes says so in words (a 409) instead of a
  server error, and the log keeps it as an error, with the route and the database's own words.
- Settings, Telegram alerts: saving a bot token no longer holds up other saves while Telegram
  answers.
- Users: the temporary password's Save waits while it saves, so a double click saves once.
- Settings, Connections: the example addresses for Bindarr and Arcadarr had the wrong ports. They
  now show 8000 for Bindarr and 6502 for Arcadarr, the ports each app uses.
- The trailer page (where the phone plays trailers) had no tab icon: its own policy blocked it.
- Settings, Requests: Lidarr's webhook line had no name ("not checked yet" with nothing before
  it) and no note on where to paste the address. It now says Lidarr, Settings, Connect, +,
  Webhook, with On Grab, On Release Import and On Upgrade.
- The MusicBrainz and ListenBrainz cards said covers load in each person's browser. Requestarr
  fetches them now, so the cards (and the README) say that.
- **A beta is offered the next beta**, or the full release if that's newer (0.10.0-beta.1, then
  0.10.0-beta.2, then 0.10.0), and System, Updates lists the betas with a **Beta** mark. A full
  release is still only offered full releases and never lists a beta. The new update check left
  every beta out of GitHub's list, so someone on a beta would only have heard about a full
  release. Not in any released build.
- **My account no longer jumps while it loads.** Its cards came in one by one, each pushing the
  others down; now they show together once they've loaded (at most 4 seconds).
- **A website address with a NUL in it** (like `/a%00b`) answers "Not found" instead of a server
  error.
- **A request body with NaN, Infinity or 1e999 in it, nested very deep, or not text at all**
  (bytes sent as something other than JSON) gets the usual "that doesn't fit" answer (422)
  instead of a server error, on every route that takes a body.
- **A long odd game name** sent by another app is matched quickly: names are cut to 300
  characters before the tags in brackets are taken off.
- **A beta says its version the way it's tagged.** pip writes 0.10.0-beta.1 as 0.10.0b1, so a
  beta would have shown that on System and in the API, and its update check couldn't read it and
  never offered anything. Requestarr gives it back as 0.10.0-beta.1, and a beta is offered the
  full release of its own version (0.10.0) but never an older one (0.9.1).
- **Signing out goes straight to Discover.** On an admin page, the page briefly showed "Only
  admins can open System" (or Settings) on the way out, because who is signed in came back
  before the move to Discover had finished. Now it's asked once Discover is on screen.
- **Links inside text are underlined**, not only when the pointer is on them, so they can be told
  from the words around them without their colour (on My account, Settings, title, book, album
  and comic pages, Alerts, My requests and the sign-in page).
- **Pages open faster on a slow connection.** The website's scripts and styles go out compressed
  (gzip), about a quarter of their size. API answers and pages aren't compressed, as before.
- **The admin pages load when they're opened.** Settings, System, Users, Approvals and Free up
  space each have their own file. The main script every visit loads is 624 KB instead of 816 KB
  (181 KB compressed instead of 228 KB). A page opened by its address names its file in the page,
  so it downloads alongside the main one. From the menu, a page's file is fetched as soon as its
  link is pointed at, touched or focused, and loading lines show if it's still on its way. If
  Requestarr was updated while a tab was open, a page whose old file is gone says so and offers
  Reload. Under a URL base the files come from it too.
- **My account shows something straight away.** The picture, look, password and My data cards
  need nothing from the server, so they come first and show at once. The cards that load wait for
  each other and then show together below them, as before, so nothing moves. On a phone the
  page's largest paint went from 2.8 s to 0.9 s.
- **Settings, Connections no longer jumps while it loads.** Its cards wait until the saved
  connections are known, with the loading lines in their place, instead of moving down when the
  list arrives.
- **The sign-in page has a main landmark**, so a screen reader can jump straight to the form.
- **System, Tasks' buttons are named "Run now: Daily backup"** (and so on) for screen readers and
  voice control, so the spoken name starts with the words on the button.
- **ListenBrainz's browser check is its own case.** When ListenBrainz sends a web page instead of
  the list, Requestarr says so in the log ("ListenBrainz asked for a browser check, so there's no
  list this time"), keeps the last list, and waits six hours, as when it doesn't answer; it never
  works around the check. The wait and the reason last over a restart. The ListenBrainz card
  shows the last list (when, how many albums) and why a newer one didn't come, with when it's
  asked again, also right after saving the switch. MusicBrainz's browser check (a web page, or a
  403 with one) rests it the same way instead of asking again at once.
- **The Music tab with no list** says so in one line, with a Search button.
- **Copy diagnostics on a very long log line** is quick: keys and private values come out first,
  on the whole line; then any "word" over 200 letters is left out, and the line is cut to 2,000
  letters (less the word the cut goes through) before the other patterns run. Some took tens of
  seconds on odd text, and the server did nothing else meanwhile. The anime and rule folders are
  now left out of it too, and a saved name with double spaces is still found.
- **Error messages from connected apps speak your language**: what Requestarr says when Radarr,
  Sonarr, Lidarr, Bindarr or Arcadarr, Plex, Jellyfin or Emby, MusicBrainz, the mail server, a
  webhook or chat app, or the phone push service fails was English only. It now comes in German,
  Spanish, French and Portuguese (Brazil) too: on the Connections and Webhooks test buttons, the
  "send a test alert" answers, the answer when a request can't be sent, Settings' "Check now",
  the library's last read on Settings, and System > Tasks, which puts a timer's last error into
  the language of whoever opens it. A download's badge note ("3 of 10 episodes", "Ebook in,
  audiobook still coming", "5 of 12 tracks in", "3 of 5 issues") and a stuck download's note are
  translated too. An error kept for later (Discover's, or one shared by identical searches) reads
  in the language of whoever sees it. What's saved for everyone stays English, like the server's
  log: a request's reason for failing, a webhook's last error and the "Couldn't send" alert, so
  every admin reads the same words. What an app says back itself (Radarr's own reason after
  "answered 400:") stays as that app said it.
- **The privacy page speaks your language**: /privacy was English only. It now comes in
  German, Spanish, French and Portuguese (Brazil) too, in your browser's language, with links at
  the bottom to the other four; `/privacy?lang=fr` gives one language for good (for a store
  listing). A translated page says the English one is the one that counts. The Privacy links on
  the website and in the phone app open it in the language you picked in Requestarr.
- **A language asked for in other letters (pt-br, DE) is still found**: on the Linux server
  `pt-br` fell back to English, as the words file is `pt-BR`; on Windows it worked but came back
  as `pt-br`.
- **The Ombi and Seerr copy speaks your language**: the trial run's report, why each request
  was left out, the notes, the step it's on ("Reading Ombi's users") and why a run stopped were
  English only. Now they come in German, Spanish, French or Portuguese too, in the language of
  whoever reads them, so one run reads right for each admin. The server's log stays English. A few lines are worded more plainly: "Request limits in
  Ombi: 2", "Already approved: 3", "Approved in Ombi but not in Radarr or Sonarr: 1", and
  "Requests: 1 movie" no longer says "1 movies".
- **Removing a role or deleting a user no longer leaves routing rules that can't be saved.** The rules
  that named it lose it; a rule that named only removed ones is turned off (it matched nobody
  else), instead of failing with "One of those roles is gone. Reload the page." on every save.
  System, Events says which rules were turned off, and a rule's window warns before one with no
  roles or users goes back on (it would then take everyone's requests). Removing a role counts
  its users again first, so it doesn't ask about a role someone got since the page opened.
- **A part of the website that breaks shows Requestarr's own page**, in your language, with
  Reload and Go home, instead of the router's "Unexpected Application Error!" with a stack.
- Removing a saved Telegram bot or Pushover token keeps the page's other unsaved changes.
- In an alert's window, **Remove the saved one** (its token) now waits for Save like the rest of
  the window; Cancel keeps it. Before, it was removed at once and, if that failed, the window
  still said it was gone.
- Leaving a Settings page asks first when something is typed in an open window too, and a link
  clicked while the page saves goes once everything has saved (or asks, if something didn't).
- Enter in the test email box sends the test instead of saving, and the browser's own form
  checks no longer cover the app's messages in the edit windows.
- Removing a role someone has says who has it without sending anything, so a role can't be
  removed without the question when its last user moves off at that moment.
- **Task names show in your language** (System, Tasks, the health check, and the Restarting
  page's "Letting this finish first"), with the same names the website uses for those features.
  They were always in English.
- A server running a pre-release (like 1.0.0-beta.1) now hears about the full release of the same
  version; before, it never counted as newer.
- **The phone and Apple TV apps no longer stop at start-up** on a real device. Their language
  code asked for `Intl.PluralRules`, which Hermes (the apps' JavaScript engine) doesn't have; the
  tests ran in Node, which does. They now use built-in plural rules for the five languages
  (checked against Intl's in the tests). Not in any released build.
- Request options: once the box goes away (the title got requested, or a book's format switch
  moved), who it was for is forgotten, so a later Request with the box closed is your own. Before,
  it could still go to the person picked earlier.
- Signing in on the phone or Apple TV while Requestarr restarted said "That address answered,
  but it isn't Requestarr." Now a proxy's 502, 503 or 504, a timeout or no answer at all says
  Requestarr isn't answering right now (it may be restarting); the app tries once more by itself
  after a few seconds and offers Try again, keeping the password. "Isn't Requestarr" is only for
  an address that answered properly with something else. The website says the same for those
  answers instead of "Something went wrong (502)".
- Search said **Searching** and **Requested** for movies already on the server: Radarr's search
  answer has a movie's library id but not its file. Search now reads Radarr's and Sonarr's own
  record for each title they have (every show, not just the first ten), so those say Available.
  A title Radarr or Sonarr is waiting for says Searching only once it's out; before that it says
  Not released yet, with the day when known (in search, Discover, title and person pages). A
  movie Radarr has but isn't looking for can be requested again. A finished download clears the
  kept search answers, so it shows at once.

### Added
- **Where you're signed in** on My account: each browser, phone and TV signed in to your
  account, with when it signed in and was last used. Sign out one (a lost phone), or sign out
  everywhere without changing your password. Five languages. The phone and TV apps get the list
  in their next build.
- **Signing a browser or phone out stops its alerts**, whether you sign out on it or from Where
  you're signed in, so a lost phone or the next person on a shared browser doesn't get yours.
  Alerts belong to the sign-in that turned them on (schema 25). Alerts turned on before this
  update keep working and find their sign-in the next time that phone or browser opens
  Requestarr; until then the list says older alerts may not stop, and Sign out everywhere stops
  them all. A sign-in that just runs out leaves its alerts as they were. A sign-in's id is never
  given out twice, so an alert or an open list never points at a newer one. Restoring a backup
  keeps phone and browser alerts as they were just before it, as it does sign-ins, so a phone
  signed out since doesn't get alerts again.
- **Signing out everywhere through a reverse proxy** goes to the proxy's sign-out address, as Sign
  out does. Without one, the list says everywhere else is signed out and this browser stays
  signed in.
- **Signing out never waits long for this browser's alerts**: at most 3 seconds, even when the
  server can't be reached.
- **A database upgrade step that stops halfway changes nothing**: each step is one transaction,
  its table changes too, so the next start runs it again from the beginning.
- **Export my data lists your sign-ins**: for each, browser or app, its name, and when it signed
  in and was last used.
- **The phone and TV apps name their sign-in** by the kind of device or its model ("iPhone",
  "Apple TV", "Pixel 8"), never the name you gave it. Needs the next phone and TV build;
  until then their sign-in is named from what the app sends anyway.
- **Manga.** Search for a manga series (from AniList, through Bindarr) and ask for it; approving
  it has Bindarr want every volume, new ones too, and look for them, and the request is ready once
  Bindarr has them all. A series counts as one manga against a limit. Titles AniList marks as
  adult are left out for everyone, in search, when asking or joining, and in problem reports, and
  one marked adult later (or gone from AniList) isn't sent; a Bindarr from before the adult mark shows no manga ("Update Bindarr to ask for manga"
  for admins). A series already in Bindarr isn't asked for again. Problem reports fit manga, with
  the fix done in Bindarr. On the update, roles that could ask for every kind (both starting
  roles, and any role with all six kinds) can ask for manga too, and auto-approve lists that had
  every kind gain manga; a role or person with fewer kinds gains nothing. Each Manga limit starts
  as the Comics limit: each role's, each person's and the server's default. Database schema 23 (two new columns; an upgrade keeps
  everything).
- **Anime for Radarr too, and anime tags.** Radarr can now have its own anime folder and quality
  profile, like Sonarr, and both can add tags to anime ("More tags for anime" on the card). A
  title is anime by TVDB's genre (shows), TMDB's "anime" keyword, or Japanese animation (by
  TMDB, or Radarr's own lookup without a TMDB key). TMDB is asked only for a server with anime
  settings, so nothing changes elsewhere; on one with them, shows TMDB calls anime are added as
  Sonarr's "anime" series type too. A folder or profile an admin or a rule picks wins over the
  anime folder or profile, each on its own, and a waiting request's "Settings' choice" counts
  anime. A Sonarr rule can pick the series type (standard, anime or daily). With anime settings
  on a Radarr or Sonarr (not 4K), Discover shows Popular anime movies and Popular anime from
  TMDB. Database schema 22 (two new columns; an upgrade keeps everything).
- **Popular albums on Discover.** A new Music tab shows the albums played most on ListenBrainz
  last week, leaving out what's on the server, with Request and Notify me on each. Requestarr asks
  ListenBrainz once a day with only its name, version and website address, no account; if it doesn't answer,
  the last list stays (up to two weeks), and with no list the tab says so. An admin can turn it off on the new
  ListenBrainz card under Settings, Connections (it shows once Lidarr is connected); off,
  ListenBrainz is never asked. The privacy page says so, in all five languages.
- **Export my data** (My account, beside Delete my account): one JSON file with everything
  Requestarr keeps about you: your account and settings, profile photo, requests (and ones asked
  for you), followed requests, problem reports and their answers, alerts, recent searches, linked
  Plex, Jellyfin or Emby accounts, watch history, Watch as you go, what you said can go, which
  phones and browsers get your alerts (their kind and dates only), and the names and dates of
  your keys and own alert apps. It never holds a password, token, key, push address or another
  person's name: a report's answers don't say who wrote them, and alerts sent to admins (which
  name who asked) keep only their title. The privacy page and the Delete box point to it.
  `GET /api/account/export`, signed in.
- **Copy diagnostics** (System, Status, under More info): copies a short report to paste into a
  bug report: the version, database schema, sizes, counts, health checks, tasks and the last 20
  warnings and errors, in English. Names, emails, addresses, keys, the setup code and file paths
  are taken out, first by what this server knows is private, then by their shape; if the private
  list can't be read, the report leaves out every bit of free text, and a part that can't be read
  says so instead of failing the report. Where the browser can't copy (an http:// address), it
  shows the report to copy by hand. Admins only: `GET /api/system/diagnostics`.
- **System, Events**: what admins changed and who did it, newest first, filtered by area
  (users, own accounts, roles, settings, connections, alert services, routing rules, app keys,
  copying in, freeing up space, backups, tasks, logs, restarts, setup), with Show older. It also
  lists each person's own password changes and account deletions, and what Requestarr did by
  itself: users added or turned off and on by Keep people in step, or made at a first
  media-server sign-in. A change made with an admin key shows the admin who made the key. Kept 90 days (a daily
  task tidies it); a deleted user's name comes out of every event (backups made before that
  keep the list as it was). Events hold names only, never a key, password or token. New table: the database
  goes to schema 21 at start, adding it. `GET /api/system/events` (admins).
- **Health checks on System, Status**: the database (SQLite's own check), writing in the data
  folder, free space (under 1 GB is a problem), backups (none in two days while daily backups are
  on) and tasks whose last run failed. Each problem has a **How to fix** link to the guide or the
  page that fixes it. About shows when Requestarr started, what it runs on and the data folder.
- **A count on the System link** for admins: failed health checks plus one for a new version
  (`GET /api/system/badge`), asked every five minutes.
- **System, Updates**: every version with its notes from GitHub (drawn as plain text, nothing in
  them runs), "You're on this one", "New", and how to update the container
  (`GET /api/system/updates`). When GitHub can't be reached, Tasks says so.
- **The account menu**: your picture at the top right of every page opens My account, Alerts
  (with the new-alert count), Theme (System, Light, Dark), Language (the five website languages
  or the server's), Keyboard shortcuts and Sign out. Arrows move through it; Esc closes it and
  goes back to the picture. Words in all five languages.
- **Restart for admins**, in the account menu after a confirm. It lets a running backup, restore
  or timer finish first (two minutes at most), goes in the log with who asked, and the page shows
  "Restarting…" and reloads by itself when Requestarr is back. In Docker the menu offers Restart
  (Docker starts it again); run on its own, it offers Shut down instead. New routes
  `POST /api/system/restart` and `POST /api/system/shutdown`, for a signed-in admin only (not an
  admin key); `/api/auth/status` tells admins which one fits (`stop`). After a restart the
  process exits with code 3, so Docker's `on-failure` policy starts it again too. Admins'
  `/api/auth/status` also gains `boot`, a random id that changes each time Requestarr starts
  (the Restarting page reloads once it changes).
- **Keyboard shortcuts**: `?` lists them, and `/` goes to Search with the box ready to type in.
- **The iPhone's own prompts in five languages**: the photos question (before a profile picture)
  and a new home-network one (when your server's address is on your home network; before, iOS
  showed its own vague text) come in English, Spanish, French, German and Portuguese (Brazil)
  (`mobile/native-locales/`, listed under `locales` in `mobile/app.json`).
- **The iPhone and Apple TV apps follow the device's language before you sign in**: a German
  iPhone or Apple TV shows German at once, not only after you pick it on your account. Dates
  follow the device too, as on the website.
- **The privacy page says what the phone and TV apps ask for**: photos only when you tap Upload
  a photo, alerts only when you tap Turn on phone alerts, and nothing else. It also lists the
  profile picture you upload.
- **Problem reports for music**: an album with tracks in Lidarr can be reported from its page
  (website "…" menu, phone button), from a search result, and from My requests, with music's
  reasons: Won't play, Wrong album, Missing tracks, Bad quality or Other (no time to give). A report
  keeps the album's artist, shown on the Problems page ("Low Tide by Harbor Lights"), in the
  report files in the data folder, and in the API's problem list (a new `author` field). Admins fix
  it in Lidarr like a movie in Radarr: Pick a replacement from Lidarr's list of other copies, or
  Search again, which blocks each old download behind the album's tracks, deletes its track files
  and starts an album search. Lidarr's whole-discography copies say "Whole discography". For
  Missing tracks, Search again only searches, deletes nothing, and the report closes once the
  album is whole (monitored or not); for the rest, once new tracks come in. With several Lidarr
  servers, a report is fixed on the one that has the album (its request's Lidarr first). On an
  album's page and in search, an album that only Plex, Jellyfin or Emby has offers no report
  (nothing to fix in Lidarr); one reported from My requests can still be answered by hand. The
  Apple TV app has no problem reports. On the phone, an album's report says "Album", as on the
  website. Words in all five languages. Database: two new columns (`problems.author` and
  `problems.server_id`, schema 20).
- **Music in the phone and Apple TV apps**: a Music filter in Search (when Lidarr is connected);
  artists open their screen, albums show square covers, say how much of them is here, and have
  Request or Notify me. Artist screens list the albums by group (Albums, EPs, Singles…) with Only
  missing and Request all (asking first: "All albums" or "All albums and new ones"); on the phone,
  Select picks some of them, with "And new ones as they come out". Album screens show the tracks
  by disc with their lengths and a tick for each one on the server, a link to the artist, the
  MusicBrainz page (phone), and Play on Plex, Jellyfin or Emby (phone) or which app to listen in
  (TV, which has no browser). Without Lidarr, both say "Music needs Lidarr". My requests names an
  album with its artist and can show just music. On the
  phone's Approvals, an artist's albums asked for together are one card of albums. A request
  Lidarr didn't take is said as a problem, not as done. The phone app's music icons are Lucide's
  (`lucide-react-native` 1.96.0, drawn with `react-native-svg` 15.16.0); the Apple TV app has no
  new packages. Words in all five languages; in Portuguese, the phone's "Play on Plex" now says
  "Reproduzir no Plex".
- **Albums on Plex, Jellyfin or Emby count as on the server**: the hourly Read media libraries
  timer now reads music libraries too. An album a library has says "On Plex" in Search and on
  artist and album pages, isn't offered for request (Request all leaves it out), has "Play on
  Plex" on its page, and a music request is ready once a library has it. Albums are matched by
  MusicBrainz release group, then by any of the album's releases (Plex gives an edition's id),
  then by artist and title for albums the server didn't match (years and track counts close, so
  a single and its album of the same name stay apart). The Plex, Jellyfin and Emby cards say how
  many albums they found. A music library that can't be read keeps its last albums and doesn't
  stop movies and shows. In Portuguese, "Play on Plex" now says "Reproduzir no Plex", not
  "Assistir" (watch).
- **Music on the website**: a Lidarr card under Settings, Connections (folder, quality profile,
  metadata profile, tags, and "Add another Lidarr"; no 4K one), and a MusicBrainz card with the
  switch to turn it off. Music in Search (a Music filter; artists open their page, albums say how
  much of them is here and have Request or Notify me), artist pages (albums by group, Request all
  asking first with "All albums" or "All albums and new ones", Select and Request selected, Only
  missing) and album pages (tracks by disc with their lengths and a tick for each one on the
  server). Request options pick the Lidarr, quality profile and folder too. Music is in roles,
  limits, My requests, Approvals (an artist's albums as one row), the About page and the language
  files. Artist and album pages now say where their albums and tracks came from (`source`). They
  are the first pages built to the new design rules: one row of actions with a "…" menu (Request
  options is in it), pulsing placeholders while loading ("Still working…" after 5 seconds), a
  card with Try again and Show details when loading fails, a grey "Music needs Lidarr" card with
  Connect Lidarr (straight to its card) or Go home, a plain "You can't open this page", and
  toasts for how a request went (errors stay until closed). Their icons are Lucide's
  (`lucide-react` 1.96.0, ISC, imported one icon at a time; the other pages follow). Focus moves
  on when the control that had it goes away, and Esc closes the menu, the Request all question,
  Request options and Select. Albums Lidarr is already getting are
  left out of Request all and can't be asked for one at a time, the same as the page shows.
  Report a problem isn't offered for music requests yet.
- **Music through Lidarr** (server part; the website, phone and TV pages come next): a Lidarr
  connection (more than one allowed, with a folder, quality profile, metadata profile and tags),
  Music in Search (artists, then albums), artist pages (albums in groups: albums, EPs, singles,
  live, compilations, other) and album pages with their tracks. Artists Lidarr doesn't have yet
  get their albums and tracks from MusicBrainz (only ids are sent, one call a second shared by
  everyone, kept up to a day, resting when MusicBrainz asks; covers load in the browser from the Cover Art Archive), with
  the release types the Lidarr's metadata profile allows. Admins can turn MusicBrainz off
  (`PUT /api/settings/musicbrainz`, the MusicBrainz card on the website):
  artist pages then list what Lidarr's own album search finds. The privacy page and README list
  both. Asking for one album adds the artist to Lidarr watching only that album; a whole
  artist, or the albums picked, is one request per album in one batch, counted per album under
  a new Music limit (300 albums at most at once), with "new albums too" turning on Lidarr's
  watching of albums that come out from now on (an admin's own setting on the artist stays).
  Downloading with percent, partly there (some tracks), ready, and removed are followed like
  other kinds, and Lidarr's webhook starts a check. The check also puts right what Lidarr's own
  adding leaves out: an album its metadata profile skips is added by hand, and a second album
  asked for while Lidarr was still adding the artist is watched and searched again. Roles that
  could ask for every kind can ask for music, and what auto-approved every kind auto-approves
  music; a role narrowed to a few kinds stays as it was. Problem reports for music come later
  (asking gives a clear "not yet"). Database schema 19 (Music limits, a Lidarr metadata profile
  on servers).
- **Keep media-server people in step** (Settings, Sign-in, "Keep people in step" on the Plex,
  Jellyfin and Emby cards): once a day, and on "Save and run now", users are made for people new
  on the server with a role you pick (also used at a first sign-in and by Import people), people who lost access or were
  turned off on the server are turned off and back on when access returns, Plex
  emails are copied from plex.tv (never over one the person typed), and people to leave out are
  left alone. Names that match an unlinked user are listed to link with Import people, not
  made. Nothing is deleted; an empty list from the server turns nobody off (unless only one would be). New "Keep people in
  step" timer on the Status page. Database schema 18 (two columns on media links).
- **Ask for someone else, and pick where it goes** (Request options, on movie, show, book and
  comic pages, and for Request all, Request series and Request selected on author and series
  pages): admins and request managers ask for another user; the request is theirs,
  approved at once, and not stopped by their limit. They, and roles with the new "Pick the server, quality profile
  and folder" right, pick the Radarr or Sonarr, quality profile and folder as they ask; a pick
  keeps the request off the rules. The Change box on a waiting request can pick the server too.
- **Tags and rules for where requests go** (Settings, Connections): each Radarr and Sonarr can
  add tags to everything sent to it, and a tag for the person who asked (`7-mom`). Rules send a
  movie or show to another Radarr or Sonarr by genre, original language, TMDB keyword, or the
  user or role of who asked, and can pick its quality profile, folder and more tags. The first
  rule that matches wins; the rest go to the default server. Waiting requests say where they go
  and why. Tags go on titles Radarr or Sonarr already has, too.
- **Sign in through your proxy** (Settings, Sign-in): behind Authelia, Authentik, oauth2-proxy or
  another sign-in service, the user name the proxy puts in a header signs people in. It only
  counts from REQUESTARR_TRUSTED_PROXIES (never `*`), can make users for new names, and can
  send Sign out to the proxy's sign-out address. The card shows what each page brought through.
- **Copy from Overseerr, Jellyseerr or Seerr** (Settings, Seerr): users and their open movie and
  TV requests, through Seerr's API, with a trial run first, like the Ombi import. New users are
  linked to their Plex, Jellyfin or Emby account, so people keep signing in with it; a user
  already linked to that account is the same person. 4K requests go to the 4K Radarr or Sonarr.
- The Ombi import: an open 4K request no longer stops an HD request for the same title from
  being copied.
- **Requestarr in five languages:** English, Spanish, French, German and Portuguese (Brazil). The
  website, the phone and Apple TV apps, alerts, emails and the server's messages follow the
  language each person picks on My account, Language and country (or the server's). Before
  signing in, the website and the apps follow the browser's or device's language. The four
  translations were made by machine, and the About card says so. Words a translation doesn't
  have show in English.
- **Translating is open to everyone** ([TRANSLATING.md](TRANSLATING.md)): one plain JSON file per
  language for the website, the server and the apps, a check script for each that lists missing
  and old words (and writes a new language's file), and tests that every file matches the code.
- **Language and country** (My account, and Settings, Connections for everyone else): TMDB's
  titles, descriptions, people's bios and trailers come in the picked language when TMDB has
  them (54 languages), and Discover's Popular rows follow the picked country (Trending stays
  worldwide). Each language is fetched once and kept like the English pages. The regular refresh
  renews the rows for the server's place and the ones people picked. Age limits still use US
  ratings. Database schema 15 (a language and country on each user).
- **Where to watch** on title pages: the streaming services, free, rent and buy choices in your
  country, with their logos and a link to TMDB's full list, from JustWatch through TMDB (and
  credited so). Hidden when nothing is listed there.
- **Your own alert apps** (My account, My alert apps): each person can get their own alerts in
  Telegram (through the server's bot: they type only their Telegram ID), Pushover (their user key;
  the server's app token, or their own), Pushbullet (their access token) or an ntfy topic, or be
  mentioned in the server's Discord channel in alerts about them. Each picks its alerts, has a
  Test button and shows how the last send went. Only the owner sees them; admins don't. Only
  those services' own addresses (and the ntfy server an admin picks) are ever sent to, so nobody
  can point the server at another address. Admins turn this on or off and set the bot, the
  Pushover token and the ntfy server on Settings, Webhooks, People's own alert apps. Deleting a
  user removes them. Database schema 14 (alert targets can belong to a person).
- **More places for alerts** (Settings, Webhooks): Telegram (a chat or channel, with your bot's
  token), Slack (an incoming webhook; Mattermost's work too), Pushover (your user or group key
  and an app token), Gotify (your server and an app token) and Pushbullet (your devices, or a
  channel). Each gets the alerts it's ticked for in its own format, with a link to the page, and
  shows the service's own reason when a send fails. Tokens are never shown again. "Where to send"
  is now a list.
- **Alerts in the browser** (Web Push), for people without the phone app: My account, Turn on
  alerts in this browser. They're the alerts picked for the phone (now shown on the website too),
  and tapping one opens its page. Each alert is encrypted for that one browser and signed with
  the server's own key, made the first time it's needed. Only the browser makers' push services
  (Google, Mozilla, Apple, Microsoft) are sent to. Browsers that are gone are dropped, and a
  password change stops them until they're turned on again. It needs Requestarr's https://
  address; on an iPhone or iPad, add it to the Home Screen first. Database schema 13 (a table for
  browsers). The server now needs the `cryptography` package.
- **What Plex, Jellyfin or Emby has counts as on the server** (website, phone and TV), even when
  Radarr or Sonarr don't manage it. The hourly library read now keeps each show's seasons and
  how many episodes of each the server has (Jellyfin and Emby: only episodes with a file). A
  movie a library has says On the server (or On Plex) on its title page, in search, on person
  pages and on Discover (which leaves it out), and asking for it says it's already on Plex. A
  season is on the server once the library has as many episodes as TMDB lists on its title page
  (as Sonarr counts elsewhere; any episode when neither says); part of a season can still be
  asked for. A request sent to Radarr or Sonarr is marked ready once a library has it (all its
  seasons, for a show), not only when Radarr or Sonarr do. What only a library has gets no Get a
  better copy and can't be freed up (Radarr and Sonarr can't change it). Each title's own type
  decides whether it's a movie or a show, so a Plex library holding both is read right. 4K is
  still only what a 4K Radarr or Sonarr has. No database change.
- **Several Radarr and Sonarr servers, and 4K** (website, phone and TV): Settings, Connections
  can hold more than one Radarr and Sonarr (Add another Radarr, Add a 4K Radarr), each with its
  own name, address, key, folder and quality profile. One of each is the default: new requests go
  to it, and Make it the default moves that. What any of them has counts as on the server, and
  fixes, better copies, episodes and Free up space act on the server that has the title. A
  server for 4K requests takes only those: roles get an "Ask for movies and shows in 4K" switch
  and their own "Approved without asking in 4K" ticks (admins' and request managers' requests
  approve themselves). Title pages then show Request in 4K beside Request, with where the 4K
  copy stands; a show asks for whole seasons in 4K (no Watch as you go). A 4K request is its own
  request, sent to the default 4K server and followed there, and says "in 4K" on My requests and
  Approvals. Removing a server keeps its requests: they're followed on the default one from then
  on. Upgrading moves the Radarr and Sonarr connections into the new list as the defaults, so
  nothing changes until an admin adds a server. New `/api/settings/servers` (list, add, change,
  make default, remove), `server_id` on the service test, `four_k` on `POST /api/requests` and
  `?four_k=true` on the season picker, `four_k` on title pages, `is_4k` on requests, `kinds_4k`
  on the sign-in status, `four_k` and `auto_4k_kinds` on roles. Database schema 12 (a new
  `arr_servers` table, `requests.server_id` and `requests.is_4k`, `roles.can_4k` and
  `roles.auto_4k_kinds`).
- **Roles you define** (website, phone and TV): Admin stays as it is; Request manager and User
  become starting roles an admin can change, and an admin can add more (Settings, Roles), like
  Family, Friends or Kids. Each role says which kinds it can search for and ask for (only kinds
  that are set up are listed; the others are hidden from its users everywhere, not just
  refused), which kinds are approved without asking, request limits per kind, and whether it can
  approve and decline everyone's requests, see everyone's requests and who asked (a new
  Mine / Everyone's choice on My requests), report problems, ask for better copies, say what's no
  longer needed and use Watch as you go. Three switches hand a trusted role part of an admin's
  work: handling everyone's problem reports (with their alert), making and changing users that
  aren't admins (only with roles that can't do more than its own, never its own account), and
  changing Connections, Requests, Email and Webhooks. Roles, Sign-in, Apps, Backups, Status, Ombi
  and making admins stay with admins. A user has one role (picked on Users); its own
  limits and approved-without-asking choice still win over its role's. Upgrading moves request
  managers to the Request manager role and everyone else to User, keeping their own limits and
  choices, so nothing changes until an admin changes a role. New `/api/roles`; users carry
  `role_id`, `role_name` and `rights`; `/api/requests/mine?whose=everyone`. Database schema 11
  (a new `roles` table and `users.role_id`).
- **A backup before every upgrade**: when a new version needs to change the database, Requestarr
  first makes a backup ("Before an upgrade" on Backups). If that backup fails, it doesn't upgrade.
- **Watch as you go** (website, phone and TV): asking for a show with 4 or more seasons offers All
  seasons or Watch as you go, to users linked to Plex while watch history is read. Watch as you
  go starts with the first seasons (1 and 2). Each time the requester finishes a season on Plex,
  Sonarr watches and searches for the next, so they stay a season ahead (Settings, Sign-in, Watch
  as you go: 1 to 3 seasons ahead). Seasons they finished go on Free up space, unless someone else
  is partway through them; an admin can turn on freeing them without asking (off by default).
  After 3 weeks without a play (1 to 52 in Settings) it pauses, and Sonarr stops looking for the
  seasons ahead that haven't come; the next play picks it up again. The request says where it
  stands, like "Season 3 of 38 – next downloads when you finish Season 2". A new "Watch as you go"
  timer on Status. Database schema 10 (a new `watch_alongs` table, and `free_ups.reason`).
- **No longer needed, and Ready to free up** (website, phone and TV): anyone can say a movie, a
  show or one season on the server is no longer needed, from its title page or My requests, and
  take it back. Admins get an alert, and a new admin page, Free up space, lists each one with its
  size, who asked for it, who said it can go, and who watched it on Plex or is partway. Nothing is
  removed until an admin presses Free up: then Radarr or Sonarr stops watching it (so nothing
  downloads again) and deletes its files, and its requests show "Freed up" (a new request status,
  also in the service API). Anyone can ask for it again later. Keep takes it off the list. The page
  warns when Radarr's or Sonarr's Recycling Bin isn't set (freed files would be gone for good), and
  suggests what only one person asked for, watched all of, and finished over 30 days ago (a switch
  turns suggestions off). New alerts "Freed up" (people) and "No longer needed" (admins), and the
  same webhook events. Database schema 9 (new `free_ups` and `free_up_asks` tables).
- **Watch history from Plex**: every 15 minutes Requestarr reads the Plex server's play history
  (with the admin's saved Plex sign-in) and what's playing now, and keeps which movies and episodes
  each user linked to a Plex account watched, or how far in they are. The owner's plays (account
  1 on their own server) go to the user linked to the Plex account that connected Plex.
  Settings, Sign-in has a Watch history card: an on/off switch (off forgets it all), when it was
  last read, how much each user watched, and Plex accounts not linked to any user. It's on
  the "Read watch history" timer in Status, and on the privacy page. Database schema 8 (a new
  `watches` table).
- **Cast photos from more places** (title and person pages, website, phone and TV): when TMDB has
  no photo of someone, Requestarr uses the one in that title's Plex item (matched by name, only for
  titles on Plex), then their Wikidata photo from Wikimedia Commons (found by their TMDB person
  number, never by name). A Commons photo credits its photographer and licence on the person's
  page. Answers are kept (30 days for a photo, 7 for none), and Wikimedia is left alone for 10
  minutes after it fails. People with no photo anywhere get a film strip with their initials, in a
  colour that stays theirs. A small badge says where each photo came from (Settings, Connections,
  Cast photos; on by default).

- **Episode requests** (a show's title page, on the website, phone and TV): each season lists its
  episodes with their own badge (On Plex or Available, Downloading, Searching, Not released yet,
  Pending approval, Missing). Ask for ticked episodes, for the missing ones of a season, or for
  all missing episodes of the show. Sonarr watches and searches for only those episodes, and a
  show it doesn't have yet is added with nothing else watched. Each season a request touches
  counts as one toward the TV limit. My requests and Approvals say "S2: E3, E5" or "S2: 4
  missing episodes"; episodes can be changed while the request waits, someone else's episodes
  are joined instead of asked for twice, and the badge follows only those episodes.
- **Get a better copy** of a movie or TV show that's on the server (title page and My requests, on
  the website, phone and TV): pick what's wrong (bad quality, wrong language, subtitles, wrong
  file, something else) and, for a show, the season and episodes. It waits in Approvals unless the
  user auto-approves that kind; then the copy there is blocklisted and deleted and another is
  searched for. The badge shows it being found, downloading and ready, the person is told when the
  new copy lands or when nothing turned up after an hour, and it's kept on the problem report.
  Each person can ask for 3 a day (Settings, Limits; 0 turns it off; admins have no cap). New
  webhook alerts: better copy asked for, better copy ready.
- **Backups** (Settings, Backups): back up now, a daily backup that keeps the last 7 (1 to 60),
  download, delete, and restore from the list or from a file, after asking. A restore always backs
  up how things are first. A backup holds the database and profile photos, never media; it
  contains every key, so keep it private.
- **Status** (Settings, Status): version, database size and schema version, free space, the last
  backup, and every timer's last and next run, with Run now.
- **New version notice** for admins: once a day Requestarr asks GitHub for its latest release
  (nothing else is sent) and shows a small banner, a line in Status and on the Logs page when a
  newer one is out. Pre-releases never count. It can be turned off in Status.
- **Admin keys** (Settings, Apps) for scripts and dashboards: they act as the admin who made them,
  except for making keys and restoring backups. The steady admin routes are in
  `docs/openapi.json`.
- **Discord, ntfy and webhooks** (Settings, Webhooks): send alerts to a Discord channel, an
  ntfy topic, or any address as JSON you write, with placeholders such as `{{media_title}}` and
  `{{requested_by}}`. Each one picks its own alerts, has a Test button and remembers its last
  send. Addresses and secrets are never shown again after saving.
- **Change a request while it waits**: the person who asked can change the seasons of a TV
  request (on My requests); admins can also pick Radarr's or Sonarr's quality profile and folder
  for that one request, on Approvals, and change one that failed before sending it again.
- **Request managers**: a role between user and admin. They approve, decline and change
  everyone's requests and get the new-request alerts, but can't open Settings, Users, Logs or
  problem reports. Their own requests approve themselves.
- **Auto-approve per kind**: on Users, pick which kinds approve themselves for each person
  (movies, TV, books, games, comics) instead of all or nothing. People who had it on keep it for
  every kind. Ombi's power users become request managers, and its movie and TV auto-approve are
  copied one by one.
- **Sign in with Plex, Jellyfin or Emby** (Settings, Sign-in): Plex sign-in happens on plex.tv's
  own page, and only people the Plex server is shared with get in. Jellyfin and Emby take the
  server's own user name and password, which go straight to the server and aren't kept.
  Someone signing in for the first time becomes a user (an admin can turn that off). Admins
  import a server's people in one go, each as a new user or linked to an existing one (a
  user with the same name is suggested; a sign-in never takes over an account by name).
  Everyone can link or unlink their own accounts on My account, and a user who signs in
  with a media server can choose a Requestarr password without a current one. Users with
  their own password keep working as before.
- **Under a sub-path** (`REQUESTARR_URL_BASE`, like `/requestarr`): for a reverse proxy that
  serves Requestarr at `https://example.com/requestarr`. The website, its files, links, webhook
  addresses, backup downloads and the sign-in cookie all follow the path, and the bare address
  goes to it. The phone and Apple TV apps take an address with a path; a page's address pasted
  from a browser works too. Empty (the default) serves at the root, as before.
- **Phone and Apple TV apps**: sign in with Plex, Jellyfin or Emby when the Requestarr allows it
  (the buttons only show for the ones it takes). The phone approves Plex on plex.tv's page; the
  Apple TV shows a code to type at plex.tv/link, with a QR code that opens it. On the phone,
  request managers get the Approvals tab, and My requests has Change seasons for a TV request
  that waits.
- **Numbered database upgrades**: the database keeps its schema version, and each upgrade is one
  numbered step. A test upgrades a database made by 0.9.0. A database from a newer Requestarr is
  left alone.
- **Light mode** on the website: My account, Appearance has System (the default: the device's own
  light or dark setting), Light and Dark, kept per browser. Every page is checked for WCAG AA
  contrast in both looks.
- **Tab icons for light and dark browsers**, plus icons for home screens and a web app manifest
  (`frontend/scripts/make-icons.mjs` draws them).
- **Light mode in the Android and iPhone app** (Me, Account, Appearance), with the same three
  choices, kept on the phone. Text boxes now have an outline that stands out in both looks. The
  Apple TV app stays dark.
- **App icon choice** in the Android and iPhone app (Me, Account, App icon): Indigo or Amber, each
  dark or light. Indigo · Dark stays the default. On Android the new icon shows once you leave the
  app. The Apple TV app keeps Indigo · Dark.
- **Status badges** on posters and requests, the same on the website, phone and Apple TV: Pending
  approval, Approved, Not released yet (with the day when known), Searching, Downloading (a thin
  bar with the percent and time left, or the episode for a show), Importing, Partly available,
  Available (On Bookend for books and comics, On Arcadarr for games), Declined and Needs
  attention (with Report a problem). Each has a word and an icon, never colour alone. Open pages
  follow them as they change. Requestarr reads the Radarr, Sonarr, Bindarr and Arcadarr queues
  every 15 seconds, only while something is downloading (`REQUESTARR_LIVE_SECONDS`), and the new
  "Follow downloads" timer shows on Status.
- **Play on Plex, Jellyfin or Emby**: once a movie or show is there, its request, search card and
  title page get a "Play on Plex" button that opens it in that server's app or web page, and its
  badge says On Plex (On Jellyfin, On Emby) instead of Available. Requestarr
  reads the connected servers' libraries every hour (the "Read media libraries" timer on Status,
  `REQUESTARR_LIBRARY_SECONDS`) and keeps only each title's TMDB, TVDB and IMDb numbers. Plex's
  address is found through plex.tv, or typed under Settings, Sign-in; Jellyfin and Emby can have an
  "address people open" for the links. Books and comics get "Read in Bookend" (audiobooks
  "Listen in Bookend") and games "Open in Arcadarr", at the addresses under Settings, Connections,
  Links. The Apple TV says which app to watch in.

## [0.9.1] - 2026-12-30

A security fix for 0.9.0. Nothing else changes, and the database stays as it is.

### Security
- **No request over 1 MB is read.** Requestarr 0.9.0 read a request body of any size, before
  sign-in too (the sign-in and first-admin pages), and kept it in memory, so enough big requests
  could use up its memory and stop it. Now it reads at most 1 MB and answers 413 past that. Your
  own photo (up to 10 MB) checks its own size, so it still says in its own words when a picture
  is too big. What Radarr and Sonarr send to the webhook address is never read, so a big one
  still works.

## [0.9.0] - 2026-12-27

The first public version, a beta.

**Before this:** Requestarr was built from December 2026 as a request app for one household's
media server, replacing Ombi there. It went from the first requests to everything below in daily
use, with Ombi's users and open requests copied in. That history isn't part of this repository.

### What's in it
- **Requests** for movies (Radarr), TV with season picking (Sonarr, with an optional anime folder
  and profile), ebooks, audiobooks and comics (Bindarr), and games (Arcadarr). Each request is
  followed until it's ready, through webhooks plus a regular check. Asking for something already
  asked for adds you to it. A movie or show deleted from Radarr or Sonarr is marked Removed and
  never sent again by itself; an admin sends it again or closes it on Approvals.
- **Profiles** with admin and user roles, request limits per type, auto-approval, first passwords
  set by an admin, and a "delete my profile" button. Sign-in is required; the first admin is made
  at setup, from the home network or with a one-time setup code from the log. Forwarded headers
  count only from the reverse proxies you name.
- **Approvals** for admins, one by one or all at once.
- **Discover:** Trending and Popular rows from TMDB (movies and TV) and Open Library (books),
  without what's already on the server.
- **Title, people, book, author and comic pages,** with trailers in YouTube's privacy-enhanced
  player.
- **Alerts** on the website and by email, through a mail account the admin picks (Gmail, iCloud,
  Yahoo, Brevo, SendGrid, Resend or any server).
- **Problem reports** on anything on the server, with statuses and answers, also kept as files in
  the data folder with a drop-in folder for updates.
- **Books search can't find** can be asked for by title and author; admins match them.
- **Copy from Ombi:** users and open requests, through Ombi's API, with a trial run first.
- **App keys** so another app can ask for games for people (described in `docs/openapi.json`).
- **Docker image** for amd64 and arm64 that runs as `PUID:PGID`, never as root.

[Unreleased]: https://github.com/mrjustinstudio/requestarr/compare/v0.10.0-beta.3...HEAD
[0.10.0-beta.3]: https://github.com/mrjustinstudio/requestarr/compare/v0.10.0-beta.2...v0.10.0-beta.3
[0.10.0-beta.2]: https://github.com/mrjustinstudio/requestarr/releases/tag/v0.10.0-beta.2
[0.10.0-beta.1]: https://github.com/mrjustinstudio/requestarr/releases/tag/v0.10.0-beta.1
[0.9.1]: https://github.com/mrjustinstudio/requestarr/releases/tag/v0.9.1
[0.9.0]: https://github.com/mrjustinstudio/requestarr/releases/tag/v0.9.0
