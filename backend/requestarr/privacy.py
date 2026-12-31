"""The privacy page at /privacy: plain HTML, open without signing in, so the
phone app and the App Store listing can link to it. It comes in the reader's
language (their browser's, or ?lang=de for a fixed one), with links to the
others; the English page is the one that counts."""

from __future__ import annotations

import html

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from .inline_style import style_hash
from .services.alerts import KEEP_DAYS
from .services.eventlog import KEEP_DAYS as EVENT_DAYS
from .services.searches import KEEP as KEEP_SEARCHES
from .services.words import LANGUAGE, file_for, keep, say

# The languages it comes in, each named in its own language.
LANGUAGES = {
    "en": "English",
    "de": "Deutsch",
    "es": "Español",
    "fr": "Français",
    "pt-BR": "Português (Brasil)",
}

TITLE = keep("Requestarr privacy")
HEADING = keep("Privacy")
INTRO = keep(
    "This Requestarr server is run privately by its owner for the people they give an account to. It is not a public service. This page says what it keeps about you and what you can do about it."
)
NOTE = keep(
    "This page is translated from English. If the two differ, the English page is the one that counts."
)
OTHERS = keep("This page in:")

# (heading, its points)
SECTIONS = [
    (
        keep("What it keeps"),
        [
            keep(
                "Your account: user name, the name shown to others, your role, and when you last signed in. Your password is kept only as a one-way hash."
            ),
            keep(
                "Where you're signed in: for each browser or app, its browser and system (or the kind of phone or TV, like iPhone or Pixel 8, never the name you gave it) and when it signed in and was last used, never your address. Signing out deletes it, a new password deletes all the others, and ones that ran out are deleted each day. You see them, and can sign each one out, on My account."
            ),
            keep(
                "If you sign in with Plex, Jellyfin or Emby: that account's id and user name, to know which account it signs in to. Your Plex sign-in happens on plex.tv's own page; a Jellyfin or Emby password goes straight to that server and isn't kept, and neither is any token it hands back."
            ),
            keep(
                "If your account is linked to a Plex account and the server uses Plex: which movies and episodes you watched there, and how far into one you are, read from the Plex server's own play history. It shows who is done with something before it is removed, and keeps a show a season ahead. The admins see it, and can turn it off, which forgets it."
            ),
            keep(
                "What you ask for (movies, shows, books, games) and what happens to each request. If you ask for a book that isn't listed, what you type about it goes to the admins."
            ),
            keep("Problem reports you send, and the answers."),
            keep(
                "If you upload a profile picture: a small square copy of it, without the photo's location or camera details. Removing the picture or deleting your account deletes it."
            ),
            keep(
                "Your last {searches} searches, so you can see what you already looked for. Only you see them, not the admins."
            ),
            keep("Your alerts, for {days} days."),
            keep(
                "If you turn them on: your email address and which alerts you want by email, used only to send you your alerts."
            ),
            keep(
                "If you use the phone app and allow its alerts: a code for your phone that lets the server send alerts to it, which alerts you want there, and which sign-in turned them on. Signing that phone out, in the app or on My account, removes it; changing your password stops alerts to every phone."
            ),
            keep(
                "If you turn on alerts in a browser: that browser's push address and the keys that let only it read them, which alerts you want there, and which sign-in turned them on. Turning them off or signing that browser out removes it; changing your password stops alerts to every browser."
            ),
            keep(
                "If you add your own alert apps on My account: your Telegram ID, Pushover user key, ntfy topic or Discord user ID, any access token you give for them, and which alerts each gets. Only you see them; the admins don't. Removing one deletes it."
            ),
            keep(
                "A log of what the server does, including the network address a request came from. The log keeps recent activity only and rolls over as it fills up."
            ),
            keep(
                'A list of what admins changed, for {event_days} days: who did it, when, and the user or setting it was done to (for example "Boss turned off kid"). If you change your own password or delete your account, that\'s on it too. It never holds a password, key or token. When a user is deleted, their name comes out of every entry; backups made before that still hold the list as it was then.'
            ),
        ],
    ),
    (
        keep("What the phone and TV apps ask for"),
        [
            keep("Your photos: only when you tap Upload a photo, and the app gets only the one you pick."),
            keep(
                "Alerts: only when you tap Turn on phone alerts. If you say no, everything else still works."
            ),
            keep(
                "Your home network (iPhone): only to reach your Requestarr server when its address is on your home network. The app doesn't look at anything else there."
            ),
            keep(
                "Nothing else. The apps never use the microphone, camera, location, contacts or Face ID, and the Android app doesn't ask for your phone's storage."
            ),
        ],
    ),
    (
        keep("Who sees it"),
        [
            keep(
                "The server's admins see users, requests, problem reports and the list of what admins changed, so they can approve and fix things. Request managers, if the owner names any, see everyone's requests and who asked."
            ),
            keep(
                "Titles you ask for, and words you search for, are passed to the server's own media apps (and people's names to TMDB) so they can be added or found. Your name is not."
            ),
            keep("Email alerts go through the mail service the owner set up, only if you turn them on."),
            keep(
                "If the owner sets up Discord, Telegram, Slack, ntfy, Pushover, Gotify, Pushbullet or a webhook, the alerts they pick go there too, with the title and who asked for it."
            ),
            keep(
                "Your own alert apps get only your alerts, sent to that service (Telegram, Pushover, Pushbullet or the ntfy server the owner picked). If you asked to be mentioned on Discord, the server's Discord channel names you in alerts about you."
            ),
            keep(
                "Phone alerts go through Expo's push service and then Apple or Google, the only way an app can show alerts on a lock screen. They carry the alert's words, such as the title asked for (and, in alerts to admins, who asked and their note), never a password."
            ),
            keep(
                "Browser alerts go through your browser maker's push service (Google, Mozilla, Apple or Microsoft), the only way a website can show alerts. Each one is encrypted so only your browser can read it."
            ),
            keep(
                "Posters, the Trending and Popular lists, and where to watch a title come from TMDB (where to watch: from JustWatch, through TMDB). The server asks TMDB for them in your language and country, if you picked them; nothing else about you is sent."
            ),
            keep(
                "Cast photos TMDB doesn't have come from the server's Plex and from Wikidata and Wikimedia Commons, which the server asks by each actor's TMDB number; nothing about you is sent."
            ),
            keep(
                "Music pages ask MusicBrainz (musicbrainz.org) for the albums and tracks of artists the server's Lidarr doesn't have yet, by their MusicBrainz numbers only; nothing about you is sent (the owner can turn this off). Album covers come from the Cover Art Archive (coverartarchive.org) and the picture servers Lidarr points to."
            ),
            keep(
                "Comic and manga searches go to the server's Bindarr, which asks ComicVine (comics) or AniList (anilist.co, manga) by the words searched; nothing about you is sent. Their covers come from ComicVine's and AniList's picture servers."
            ),
            keep(
                "Magazines are asked for by name. Search only looks through the magazines the server's Bindarr already has, and asks nobody else. Once a request is approved, Bindarr looks for that magazine's issues by its name in the indexers the owner set up in it; nothing about you is sent."
            ),
            keep(
                "Podcast searches go to the server's Audiobookshelf, which asks Apple's podcast directory (itunes.apple.com) by the words searched and your country; nothing else about you is sent. Their covers come from Apple's picture servers. Once a request is approved, Audiobookshelf reads the podcast's feed from where its maker publishes it, and downloads its episodes from there."
            ),
            keep(
                "YouTube channels are asked for by their address or name. Requestarr checks the address looks like a YouTube channel's and never opens it, nor asks YouTube or Pinchflat anything; someone who runs the server adds the channel by hand. YouTube channels can be asked for only once an admin turns them on."
            ),
            keep(
                "Subtitle languages come from the server's Bazarr, once an admin connects it. Asking for subtitles has Bazarr search the subtitle sites the owner set up in it, by the movie or episode; nothing about you is sent."
            ),
            keep(
                "Discover's Popular albums ask ListenBrainz (listenbrainz.org) once a day for the albums most played on its site last week. Only Requestarr's name, version and website address (requestarr.app) go with it, nothing about you or the server (the owner can turn this off). Their covers come from the Cover Art Archive, as above."
            ),
            keep(
                "On the website, these posters, covers and photos come through the server: it fetches each picture and passes it on, so those sites see the server's internet address, not your device's. The phone and TV apps load them straight from those sites, which then see your device's internet address, as with any picture on the web."
            ),
            keep(
                "Trailers play in YouTube's privacy-enhanced player (youtube-nocookie.com), only when you press a trailer button. YouTube then sees what it sees from anyone watching a video, such as your device's internet address, under YouTube's own privacy policy. \"Send to my phone\" on the Apple TV sends the trailer to your phone as a phone alert, as above."
            ),
            keep(
                "Once a day the server asks GitHub whether a newer Requestarr is out (the owner can turn this off). Nothing about you or your requests goes with it."
            ),
            keep(
                "Backups of the server, which hold everything above, are kept on the server, and copied only where its owner puts them."
            ),
            keep("Nothing is sold, used for ads or tracking, or shared with anyone else."),
        ],
    ),
    (
        keep("Your choices"),
        [
            keep(
                "Turn email alerts on or off, pick which ones you get, and change or remove your address, on My account."
            ),
            keep(
                "Pick which phone and browser alerts you get in the app, under Me, or on My account, or turn them off in your phone's or browser's settings."
            ),
            keep("Remove one of your recent searches, or all of them, on the Search page."),
            keep("Unlink a Plex, Jellyfin or Emby account on My account."),
            keep("Pick your language and country on My account, or follow the server's."),
            keep(
                "Download everything Requestarr keeps about you as one file on My account (Export my data). Passwords, keys and other people's names are never in it."
            ),
            keep(
                "Delete your account on My account (Delete my account), in the app or on the web. Your account, sign-ins, alerts, alert settings, own alert apps, recent searches and phone and browser sign-ups are deleted at once. Your past requests stay for the admins without your name."
            ),
            keep("For anything else, ask the person who runs this server."),
        ],
    ),
]

CSS = """
  body { font: 16px/1.5 system-ui, sans-serif; max-width: 42rem; margin: 2rem auto; padding: 0 1rem;
         background: #09090b; color: #e4e4e7; }
  h1, h2 { color: #fbbf24; font-weight: 600; }
  h1 { font-size: 1.5rem; } h2 { font-size: 1.1rem; margin-top: 1.5rem; }
  a { color: #fbbf24; }
  .note, .langs { color: #a1a1aa; font-size: 0.9rem; margin-top: 2rem; }
"""
STYLE = f"<style>{CSS}</style>"
# Its own policy (the site-wide one, main.py, only fills in what's missing):
# a page of words, its own style block (by its hash) and the tab icon.
CSP = (
    f"default-src 'none'; style-src {style_hash(CSS)}; img-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def page(language: str | None) -> tuple[str, str]:
    """The page in this language (English if it has no words file), and the
    language it came in."""
    code = file_for(language) or "en"

    def words(text: str) -> str:
        filled = say(text, searches=KEEP_SEARCHES, days=KEEP_DAYS, event_days=EVENT_DAYS).text(code)
        return html.escape(filled, quote=False)

    parts = [
        "<!doctype html>",
        f'<html lang="{code}">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{words(TITLE)}</title>",
        '<link rel="icon" type="image/svg+xml" href="favicon.svg">',
        STYLE,
        "</head>",
        "<body>",
        f"<h1>{words(HEADING)}</h1>",
        f"<p>{words(INTRO)}</p>",
    ]
    for heading, points in SECTIONS:
        parts.append(f"<h2>{words(heading)}</h2>")
        parts.append("<ul>")
        parts.extend(f"  <li>{words(point)}</li>" for point in points)
        parts.append("</ul>")
    if code != "en":
        parts.append(f'<p class="note">{words(NOTE)}</p>')
    links = " · ".join(
        name if other == code else f'<a href="?lang={other}" hreflang="{other}" lang="{other}">{name}</a>'
        for other, name in LANGUAGES.items()
    )
    parts.append(f'<p class="langs">{words(OTHERS)} {links}</p>')
    parts += ["</body>", "</html>", ""]
    return "\n".join(parts), code


def add_privacy_page(app: FastAPI) -> None:
    @app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
    def privacy(lang: str | None = None) -> HTMLResponse:
        # ?lang= only picks one of the five; anything else is ignored.
        body, code = page(lang if lang in LANGUAGES else LANGUAGE.get())
        return HTMLResponse(
            body,
            headers={"Content-Language": code, "Vary": "Accept-Language", "Content-Security-Policy": CSP},
        )
