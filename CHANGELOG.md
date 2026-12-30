# Changelog

All notable changes to Requestarr. The format follows [Keep a Changelog](https://keepachangelog.com/),
and versions follow [Semantic Versioning](https://semver.org/).

## [0.9.1] - unreleased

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

[0.9.0]: https://github.com/mrjustinstudio/requestarr/releases/tag/v0.9.0
