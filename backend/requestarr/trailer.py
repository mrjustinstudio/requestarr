"""The trailer page at /trailer?v=<YouTube id>: YouTube's privacy-enhanced
player alone on a black page, open without signing in.

The phone app plays trailers by loading this page in its web view. YouTube's
player refuses to start (error 153) on a page it can't tell the address of,
and an app's own web view has none, so the app loads this real page from
the Requestarr server instead. Only YouTube's player can run here, and only
for a well-formed video id."""

from __future__ import annotations

import re

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse

from .inline_style import style_hash

# YouTube video ids are 11 letters, digits, - and _; a little room either way.
# Matched whole (fullmatch): "$" alone would let a newline through at the end.
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{6,20}")
PLAYER = "https://www.youtube-nocookie.com/embed/"

CSS = """
  html, body { margin: 0; height: 100%; background: #000; color: #e4e4e7; font: 16px system-ui, sans-serif; }
  .wrap { height: 100%; display: flex; align-items: center; justify-content: center; }
  iframe { width: 100%; aspect-ratio: 16 / 9; max-height: 100%; border: 0; }
"""

CSP = (
    # img-src: the tab icon (favicon.svg), which default-src 'none' blocked.
    f"default-src 'none'; frame-src https://www.youtube-nocookie.com; style-src {style_hash(CSS)}; "
    "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trailer</title>
<link rel="icon" type="image/svg+xml" href="favicon.svg">
<style>{css}</style>
</head>
<body>
<div class="wrap">{body}</div>
</body>
</html>
"""


def page_for(video: str | None) -> tuple[str, int]:
    if not video or not VIDEO_ID.fullmatch(video):
        return PAGE.format(css=CSS, body="<p>That trailer can't be found.</p>"), 404
    src = f"{PLAYER}{video}?autoplay=1&playsinline=1&rel=0"
    body = (
        # credentialless: the page's embedder policy (main.py) blocks a frame
        # that doesn't carry it, and YouTube's player doesn't send its own.
        f'<iframe credentialless src="{src}" title="Trailer" referrerpolicy="strict-origin-when-cross-origin" '
        'allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen></iframe>'
    )
    return PAGE.format(css=CSS, body=body), 200


def add_trailer_page(app: FastAPI) -> None:
    @app.get("/trailer", response_class=HTMLResponse, include_in_schema=False)
    def trailer(v: str | None = Query(default=None, max_length=64)) -> HTMLResponse:
        html, status = page_for(v)
        # Its own rules, set before the site-wide ones (which only fill in
        # what's missing): YouTube's player may load here, and YouTube is
        # told which site the player is on, as its player needs.
        return HTMLResponse(
            # Reviewed: the only text from the address that reaches the page
            # is a video id that fully matches VIDEO_ID (letters, digits, _, -).
            # codeql[py/reflective-xss]
            html,
            status_code=status,
            headers={
                "Content-Security-Policy": CSP,
                "Referrer-Policy": "strict-origin-when-cross-origin",
                "Cache-Control": "no-store",
            },
        )
