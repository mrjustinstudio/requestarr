"""The privacy page at /privacy: plain HTML, open without signing in, so the
phone app and the App Store listing can link to it."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from .services.alerts import KEEP_DAYS
from .services.searches import KEEP as KEEP_SEARCHES

PAGE = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Requestarr privacy</title>
<style>
  body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 42rem; margin: 2rem auto; padding: 0 1rem;
         background: #09090b; color: #e4e4e7; }}
  h1, h2 {{ color: #fbbf24; font-weight: 600; }}
  h1 {{ font-size: 1.5rem; }} h2 {{ font-size: 1.1rem; margin-top: 1.5rem; }}
  a {{ color: #fbbf24; }}
</style>
</head>
<body>
<h1>Privacy</h1>
<p>This Requestarr server is run privately by its owner for the people they give a profile to.
It is not a public service. This page says what it keeps about you and what you can do about it.</p>

<h2>What it keeps</h2>
<ul>
  <li>Your profile: user name, the name shown to others, your role, and when you last signed in.
      Your password is kept only as a one-way hash.</li>
  <li>What you ask for (movies, shows, books, games) and what happens to each request. If you ask for a
      book that isn't listed, what you type about it goes to the admins.</li>
  <li>Problem reports you send, and the answers.</li>
  <li>Your last {KEEP_SEARCHES} searches, so you can see what you already looked for. Only you see them, not
      the admins.</li>
  <li>Your alerts, for {KEEP_DAYS} days.</li>
  <li>If you turn them on: your email address and which alerts you want by email, used only to
      send you your alerts.</li>
  <li>If you use the phone app and allow its alerts: a code for your phone that lets the server
      send alerts to it, and which alerts you want there. Signing out of the app removes it;
      changing your password stops alerts to every phone.</li>
  <li>A log of what the server does, including the network address a request came from. The log
      keeps recent activity only and rolls over as it fills up.</li>
</ul>

<h2>Who sees it</h2>
<ul>
  <li>The server's admins see profiles, requests and problem reports, so they can approve and fix
      things.</li>
  <li>Titles you ask for, and words you search for, are passed to the server's own media apps (and
      people's names to TMDB) so they can be added or found. Your name is not.</li>
  <li>Email alerts go through the mail service the owner set up, only if you turn them on.</li>
  <li>Phone alerts go through Expo's push service and then Apple or Google, the only way an app
      can show alerts on a lock screen. They carry the alert's words, such as the title asked
      for (and, in alerts to admins, who asked and their note), never a password.</li>
  <li>Posters and the Trending and Popular lists come from TMDB. The server asks TMDB for them;
      nothing about you is sent.</li>
  <li>Trailers play in YouTube's privacy-enhanced player (youtube-nocookie.com), only when you
      press a trailer button. YouTube then sees what it sees from anyone watching a video, such
      as your device's internet address, under YouTube's own privacy policy. "Send to my phone"
      on the Apple TV sends the trailer to your phone as a phone alert, as above.</li>
  <li>Nothing is sold, used for ads or tracking, or shared with anyone else.</li>
</ul>

<h2>Your choices</h2>
<ul>
  <li>Turn email alerts on or off, pick which ones you get, and change or remove your address,
      on My account.</li>
  <li>Pick which phone alerts you get in the app, under Me, or turn them off in your phone's
      settings.</li>
  <li>Remove one of your recent searches, or all of them, on the Search page.</li>
  <li>Delete your profile on My account, in the app or on the web. Your profile, alerts, alert
      settings, recent searches and phone sign-ups are deleted at once. Your past requests stay for the admins without your name.</li>
  <li>For anything else, ask the person who runs this server.</li>
</ul>
</body>
</html>
"""


def add_privacy_page(app: FastAPI) -> None:
    @app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
    def privacy() -> str:
        return PAGE
