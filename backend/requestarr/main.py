from __future__ import annotations

import argparse
import asyncio
import html
import json
import logging
import re
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.middleware.gzip import GZipMiddleware

from . import __version__, auth, logbuffer, runas, saving, sessions
from .api import account as account_api
from .api import alerts as alerts_api
from .api import apps as apps_api
from .api import auth as auth_api
from .api import backups as backups_api
from .api import covers as covers_api
from .api import freeups as freeups_api
from .api import hooks as hooks_api
from .api import media as media_api
from .api import ombi as ombi_api
from .api import outgoing as outgoing_api
from .api import problems as problems_api
from .api import requests as requests_api
from .api import roles as roles_api
from .api import routing as routing_api
from .api import searches as searches_api
from .api import seerr as seerr_api
from .api import service as service_api
from .api import settings as settings_api
from .api import subtitles as subtitles_api
from .api import system as system_api
from .api import users as users_api
from .api.common import username_key
from .config import settings
from .db import SessionLocal, init_db
from .login_throttle import LoginThrottle
from .models import User
from .passwords import hash_password
from .privacy import add_privacy_page
from .services import (  # noqa: F401  (alerts and unlisted listen for events)
    alerts,
    along,
    backups,
    discover,
    eventlog,
    jobs,
    library,
    lifecycle,
    media,
    people_sync,
    problem_files,
    progress,
    search_cache,
    subtitles,
    titles,
    tracking,
    unlisted,
    updates,
    watching,
    words,
)
from .services.words import keep
from .textcheck import BrokenText
from .trailer import add_trailer_page

log = logging.getLogger("requestarr")
STATIC_DIR = Path(__file__).parent / "static"
CONSOLE_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


FIRST_CHECK_SECONDS = 60
FIRST_REFRESH_SECONDS = 20
FIRST_BACKUP_SECONDS = 5 * 60
FIRST_UPDATE_SECONDS = 2 * 60
FIRST_PEOPLE_SECONDS = 10 * 60
HOUR = 3600
SUBTITLES_SECONDS = 5 * 60


def _refresh_discover() -> None:
    discover.refresh()
    titles.prune()


def register_jobs() -> None:
    """The timers (services/jobs.py), in the order the Status section lists
    them. A setting of 0 turns one off.

    - Requests: checked with Radarr, Sonarr, Bindarr and Arcadarr every few
      minutes, starting a minute after start-up. Webhooks start a check
      sooner.
    - Discover: its saved lists (Radarr's and Sonarr's libraries, TMDB's and
      Open Library's lists) kept fresh, so pages don't wait on them.
    - Downloads: while something is downloading, each app's queue is read
      every few seconds for the status badges' percent and time left
      (services/progress.py). With nothing downloading it asks nobody.
    - Media libraries: Plex, Jellyfin and Emby read every hour, so what's
      there says where it lives and opens there (services/library.py).
    - People: once a day, Plex's, Jellyfin's and Emby's people kept in step
      with the profiles, where an admin turned it on (services/
      people_sync.py).
    - Watch history: Plex's plays read every 15 minutes, for what each
      profile watched (services/watching.py; off in Settings, Watch history).
    - Report inbox: report changes dropped in data/reports/updates/.
    - Subtitle requests: every 5 minutes, Bazarr's history says which
      approved ones are in or found nothing (services/subtitles.py). With
      none waiting it asks nobody.
    - Daily backup: looked at every hour; makes one when the last daily one
      is a day old (and it's on in System, Backup).
    - New version: GitHub asked once a day (unless it's off in System,
      Updates)."""
    jobs.JOBS.clear()
    jobs.register(
        "requests",
        keep("Check requests"),
        tracking.check_now,
        lambda: settings.check_minutes * 60,
        FIRST_CHECK_SECONDS,
    )
    jobs.register(
        "discover",
        keep("Refresh Discover"),
        _refresh_discover,
        lambda: settings.discover_refresh_minutes * 60,
        FIRST_REFRESH_SECONDS,
    )
    jobs.register(
        "live", keep("Follow downloads"), progress.tick, lambda: settings.live_seconds, FIRST_CHECK_SECONDS
    )
    jobs.register(
        "library",
        keep("Read media libraries"),
        library.scan_all,
        lambda: settings.library_seconds,
        FIRST_CHECK_SECONDS,
    )
    jobs.register(
        "people",
        keep("Keep people in step"),
        people_sync.run_now,
        lambda: 24 * HOUR if settings.timers_on else 0,
        FIRST_PEOPLE_SECONDS,
    )
    jobs.register(
        "watched",
        keep("Read watch history"),
        watching.read_now,
        lambda: settings.watch_seconds,
        FIRST_CHECK_SECONDS,
    )
    jobs.register(
        "along",
        keep("Watch as you go"),
        along.run_now,
        lambda: settings.watch_seconds,
        FIRST_CHECK_SECONDS + 60,
    )
    jobs.register(
        "reports",
        keep("Read the report inbox"),
        problem_files.read_inbox_now,
        lambda: settings.report_inbox_seconds,
        settings.report_inbox_seconds,
    )
    jobs.register(
        "backup",
        keep("Daily backup"),
        backups.make_daily_if_due,
        lambda: HOUR if settings.timers_on else 0,
        FIRST_BACKUP_SECONDS,
    )
    jobs.register(
        "events",
        keep("Tidy the events list"),
        eventlog.prune_old,
        lambda: 24 * HOUR if settings.timers_on else 0,
        FIRST_BACKUP_SECONDS + 60,
    )
    jobs.register(
        "sign_ins",
        keep("Clear sign-ins that ran out"),
        sessions.clear_old_now,
        lambda: 24 * HOUR if settings.timers_on else 0,
        FIRST_BACKUP_SECONDS + 120,
    )
    jobs.register(
        "subtitles",
        keep("Follow subtitle requests"),
        subtitles.check_now,
        lambda: SUBTITLES_SECONDS if settings.timers_on else 0,
        FIRST_CHECK_SECONDS + 30,
    )
    jobs.register("update", keep("Look for a new version"), updates.check_now,
                  lambda: 24 * HOUR if settings.timers_on else 0, FIRST_UPDATE_SECONDS)  # fmt: skip


@asynccontextmanager
async def lifespan(app: FastAPI):
    logbuffer.install(settings.data_dir)
    init_db()
    log.info("Requestarr %s started", __version__)
    with SessionLocal() as db:
        if db.scalar(select(User.id).limit(1)) is None:
            auth.setup_code(app)
    await asyncio.to_thread(problem_files.refresh_now)
    await asyncio.to_thread(unlisted.refresh_now)
    register_jobs()
    tasks = jobs.start_all()
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()


# No request body is read past this, signed in or not: without a limit,
# anyone who can reach the server could send one of any size (to the sign-in
# page, say) and it would be kept in memory. Bigger ones get 413. Everything
# but the two uploads is far smaller (the largest, a media server import of
# 2,000 people, is about 200 KB); the photo and backup uploads set their own
# (api/account.py, api/backups.py).
MAX_BODY = 1024 * 1024


def _route_of(request: Request) -> str:
    """The route as written (/api/requests/{request_id}), not the address
    asked, which can carry a token. FastAPI keeps an included router's
    routes without its prefix (/api): that comes from the address, as many
    parts as the address has before the route's own."""
    route = getattr(request.scope.get("route"), "path", None)
    if not route:
        return "an unknown route"
    if ":path}" in route:  # one part can take many: the prefix can't be told
        return route
    asked, own = request.url.path.split("/"), route.split("/")
    return "/".join(asked[: max(1, len(asked) - len(own) + 1)]) + route


def _where(exc: BaseException) -> str:
    """The last line of Requestarr's own code an error passed through
    (services/roles.py:123 in create): where to look, without the values a
    full traceback can show."""
    root = Path(__file__).resolve().parent
    found = None
    tb = exc.__traceback__
    while tb is not None:
        try:
            Path(tb.tb_frame.f_code.co_filename).resolve().relative_to(root)
            found = tb
        except ValueError:
            pass
        tb = tb.tb_next
    if found is None:
        return "an unknown place"
    code = found.tb_frame.f_code
    file = Path(code.co_filename).resolve().relative_to(root).as_posix()
    return f"{file}:{found.tb_lineno} in {code.co_name}"


def create_app() -> FastAPI:
    # No public API docs: they would list every route, admin ones included.
    app = FastAPI(
        title="Requestarr",
        version=__version__,
        lifespan=lifespan,
        max_body_size=MAX_BODY,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.login_throttle = LoginThrottle()
    # Plex sign-ins waiting to be approved on plex.tv.
    app.state.plex_pins = media.PinBook()
    app.state.search_pace = search_cache.SearchPace()

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        if (
            request.method in UNSAFE
            and route_path(request).startswith("/api/")
            and not from_this_site(request)
        ):
            return JSONResponse(
                {"detail": words.tr("That came from another site, so Requestarr turned it down.")},
                status_code=403,
            )
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Content-Security-Policy", CSP)
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        # Keeps other sites' content out of this page's process (Spectre).
        # "credentialless", not "require-corp": YouTube's trailer player only
        # reports this policy, it doesn't send it, so a page that requires it
        # can't show the player. The player's frame carries the credentialless
        # attribute, which browsers that have it accept (TrailerDialog.jsx,
        # trailer.py); in others the pop-up offers Play on YouTube instead.
        h.setdefault("Cross-Origin-Embedder-Policy", "credentialless")
        # Nothing of Requestarr's is loaded by other sites' pages.
        h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if request.url.scheme == "https":
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        if route_path(request).startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        return response

    for module in (
        auth_api,
        backups_api,
        covers_api,
        users_api,
        requests_api,
        freeups_api,
        searches_api,
        problems_api,
        alerts_api,
        account_api,
        hooks_api,
        ombi_api,
        seerr_api,
        apps_api,
        outgoing_api,
        media_api,
        settings_api,
        subtitles_api,
        routing_api,
        service_api,
        system_api,
        roles_api,
    ):
        app.include_router(module.router, prefix="/api")

    @app.exception_handler(OverflowError)
    async def too_big(_request: Request, exc: OverflowError):
        """A number too big for the database (an id past 2^63, say): the
        asker's mistake, so 422, never a 500. Any other OverflowError (a bad
        date from a media server, say) is still a 500, logged, a fault to
        look at."""
        if "too large to convert to SQLite INTEGER" in str(exc):
            return JSONResponse({"detail": words.tr("That number is too big.")}, status_code=422)
        raise exc

    @app.exception_handler(RequestValidationError)
    async def unfit(request: Request, exc: RequestValidationError):
        """FastAPI's own 422 answer, the same shape, but only where and what
        didn't fit: loc, msg and type (see _plain_errors). For a body with a
        broken character (textcheck.py), which the checks turn down as text
        that isn't Unicode, the plain words broken_text gives instead."""
        if getattr(request.state, "broken_text", False):
            return _broken_text_answer()
        return JSONResponse({"detail": _plain_errors(exc.errors())}, status_code=422)

    @app.exception_handler(IntegrityError)
    async def clashed(request: Request, exc: IntegrityError):
        """A save that broke a unique key because another save of the same
        thing got there a moment before (saving.py covers the ones known).
        The person hears it in words, with a 409, and the log keeps it as an
        error, a fault to look at: the route and the database's own words
        (which name the table and column, never the values). Any other
        broken rule is a bug: a 500, as before."""
        if not saving.is_clash(exc):
            raise exc
        log.error(
            "A save clashed with another one: %s %s, at %s: %s",
            request.method,
            _route_of(request),
            _where(exc),
            exc.orig,
        )
        return JSONResponse(
            {
                "detail": words.tr(
                    "Someone saved the same thing at the same moment. Reload the page to see it, then try again."
                )
            },
            status_code=409,
        )

    @app.exception_handler(UnicodeEncodeError)
    async def broken_text(request: Request, exc: UnicodeEncodeError):
        """Text with a broken character (textcheck.py) can't be saved: 422.
        Any other UnicodeEncodeError is a fault, so it stays a 500."""
        if getattr(request.state, "broken_text", False):
            return _broken_text_answer()
        raise exc

    add_privacy_page(app)
    add_trailer_page(app)
    _mount_web_ui(app)
    # The website's own scripts and styles go out compressed (the main
    # script is about 800 KB, a quarter of that compressed).
    app.add_middleware(AssetGZip)
    # Notes JSON with a broken character, for broken_text above.
    app.add_middleware(BrokenText, limit=MAX_BODY)
    # Errors and labels come back in the language each request asks for.
    app.add_middleware(words.RequestLanguage)
    words.english_logs()
    # Added late, so it runs early: everything after it sees the visitor's
    # address and scheme, not a trusted proxy's.
    app.add_middleware(auth.ForwardedFor)
    if settings.url_base:
        # Added last, so it runs first: the rest only sees paths under the base.
        app.add_middleware(UnderBase, base=settings.url_base)
    return app


class AssetGZip:
    """Compresses the built scripts and styles under /assets/ for a browser
    that asks for it. Only those: never an /api/ answer or index.html, which
    can carry keys or other private text beside text a visitor chose
    (BREACH-style guessing). Pictures are already compressed, and Starlette
    leaves anything under 1 KB alone. Under a URL base the path still starts
    with it (UnderBase sets root_path), so the base is left off first."""

    def __init__(self, app):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024)

    async def __call__(self, scope, receive, send):
        path, root = scope.get("path", ""), scope.get("root_path", "")
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        if scope["type"] == "http" and path.startswith("/assets/"):
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)


class UnderBase:
    """Serves the app under settings.url_base (like /requestarr) for a
    reverse proxy that passes the whole path on. A path under the base goes
    to the app with the base as its root_path, so routes match as at the
    root while request.url keeps the full address. The bare address and the
    base without its slash go to the base; anything else isn't Requestarr's."""

    def __init__(self, app, base: str) -> None:
        self.app = app
        self.base = base

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if path.startswith(self.base + "/"):
            await self.app({**scope, "root_path": self.base}, receive, send)
            return
        if scope["type"] == "http" and path in ("", "/", self.base):
            query = scope.get("query_string", b"").decode("latin-1")
            target = self.base + "/" + (f"?{query}" if query else "")
            # 307, not permanent: the base can change.
            await RedirectResponse(target, status_code=307)(scope, receive, send)
            return
        if scope["type"] == "http":
            await PlainTextResponse("Not found", status_code=404)(scope, receive, send)


def route_path(request: Request) -> str:
    """A request's path inside Requestarr, without the URL base."""
    path, root = request.scope["path"], request.scope.get("root_path", "")
    if root and path.startswith(root + "/"):
        return path[len(root) :]
    return path


UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSP = (
    # Pictures from other sites (TMDB, MusicBrainz, Bindarr...) come through
    # Requestarr (/api/covers), so pages load pictures from here only.
    # Styles from Requestarr's own files only: React's style={...} is set
    # through the page, which this allows; style="..." written in HTML isn't.
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "connect-src 'self'; font-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    # Trailers play in YouTube's privacy-enhanced player, in a pop-up.
    "frame-src https://www.youtube-nocookie.com; form-action 'self'"
)


def _broken_text_answer() -> JSONResponse:
    return JSONResponse(
        {"detail": words.tr("The text has a broken character in it. Nothing was saved.")}, status_code=422
    )


# At most this many in one 422: a list of a million wrong items is one mistake.
MAX_ERRORS = 50


def _plain_errors(errors) -> list[dict]:
    """Each error's loc, msg and type, and nothing else.

    FastAPI's own 422 also repeats the input it turned down, and its ctx.
    That couldn't always be written, so it was a 500 on every route that
    takes a body: bytes that aren't text (sent as anything but JSON), NaN,
    Infinity and 1e999 (JSON has neither), and input nested deep enough
    that writing it passes Python's recursion limit (50,000 "[" on Python
    3.15). It also sent typed passwords back. No page, phone screen or other
    app reads input or ctx, and the API description has both as optional.
    """
    plain = []
    for error in errors[:MAX_ERRORS]:
        loc = [
            part if isinstance(part, int | str) and not isinstance(part, bool) else str(part)
            for part in error.get("loc", ())
        ]
        plain.append({"type": str(error.get("type", "")), "loc": loc, "msg": str(error.get("msg", ""))})
    return plain


def from_this_site(request: Request) -> bool:
    """Whether a browser says this call came from Requestarr's own pages.
    Browsers mark every call with Sec-Fetch-Site; other sites' pages on the
    same domain (like a NAS admin page or Bindarr under the same domain name) say
    "same-site" and are turned down. Clients that aren't browsers (the phone
    app, other apps with a key, Radarr's webhooks) send neither header."""
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    if origin is None:
        return True
    hosts = {request.headers.get("host"), request.headers.get("x-forwarded-host")} - {None}
    return urlsplit(origin).netloc.lower() in {h.lower() for h in hosts}


_index_cache: dict[tuple, str] = {}

# The admin pages' code loads when they're opened (the website's
# lazyPage.js). A page opened by its address names its code in the page, so
# the browser fetches it alongside the main file, not after it. The build's
# manifest (build-manifest.json) says which files those are. Keyed by the
# address's first part, as the website's routes are.
LATER_PAGES = {
    "settings": "src/pages/Settings.jsx",
    "system": "src/pages/System.jsx",
    "users": "src/pages/Users.jsx",
    "approvals": "src/pages/Approvals.jsx",
    "free-up": "src/pages/FreeUp.jsx",
}


# A file the build wrote into assets/, and nothing else.
_ASSET_JS = re.compile(r"assets/[A-Za-z0-9_.-]+\.js")


def page_files(manifest: Path, page: str) -> list[str]:
    """The files of an admin page (LATER_PAGES): its own and the shared ones
    it needs (and those they need), but not the main file, which every page
    loads anyway. None for other pages, or when the build has no manifest or
    an odd one: the page is served as usual then."""
    source = LATER_PAGES.get(page)
    if not source:
        return []
    try:
        chunks = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return []
    if not isinstance(chunks, dict):
        return []
    files: list[str] = []
    seen: set[str] = set()
    todo = [source]
    while todo:
        name = todo.pop(0)
        chunk = chunks.get(name)
        if name in seen or not isinstance(chunk, dict) or chunk.get("isEntry"):
            continue
        seen.add(name)
        file = chunk.get("file")
        if isinstance(file, str) and _ASSET_JS.fullmatch(file) and ".." not in file:
            files.append(file)
        imports = chunk.get("imports")
        if isinstance(imports, list):
            todo += [i for i in imports if isinstance(i, str)]
    return files


def index_html(index: Path, base: str, page: str = "") -> str:
    """The website's index.html, ready for the address it's served at. The
    build writes its own files as ./name; they become {base}/name, so they
    load from any page (/title/movie/603 too). A meta tag tells the website
    its base, for its links and calls (the page allows no inline script).
    An admin page also names its own code (page_files). Read again when the
    build changes."""
    manifest = index.parent / "build-manifest.json"
    try:
        built = manifest.stat().st_mtime_ns
    except OSError:
        built = 0
    page = page if page in LATER_PAGES else ""
    key = (str(index), index.stat().st_mtime_ns, built, base, page)
    cached = _index_cache.get(key)
    if cached is not None:
        return cached
    text = index.read_text(encoding="utf-8").replace('="./', f'="{base}/')
    head = [f'<meta name="requestarr-base" content="{html.escape(base)}" />']
    head += [
        f'<link rel="modulepreload" crossorigin href="{html.escape(f"{base}/{name}")}" />'
        for name in (page_files(manifest, page) if built else [])
    ]
    page_text = text.replace("</head>", "".join(f"  {line}\n" for line in head) + "  </head>", 1)
    # Pages run on several threads at once: look over a copy, and hand back
    # this page, not what another thread may have left in the cache.
    if any(k[:3] != key[:3] for k in list(_index_cache)):
        _index_cache.clear()
    _index_cache[key] = page_text
    return page_text


def _mount_web_ui(app: FastAPI) -> None:
    """Serve the built React app, with every non-API path falling back to
    index.html so the browser's router handles it."""
    index = STATIC_DIR / "index.html"
    if not index.is_file():
        return
    assets = STATIC_DIR / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")
    root = STATIC_DIR.resolve()
    base = settings.url_base

    @app.get("/{path:path}", include_in_schema=False)
    def web_ui(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        # A NUL can't be in a file's name, and resolve() would fail on it.
        if "\0" in path:
            raise HTTPException(status_code=404, detail="Not found")
        if path and path != "index.html":
            # Reviewed: the address is turned into a path here, and that path
            # is used only when it's a file inside the built website's folder
            # (root in candidate.parents, the next line).
            # codeql[py/path-injection]
            candidate = (STATIC_DIR / path).resolve()
            # Reviewed: this line is the check; nothing is read before it.
            # codeql[py/path-injection]
            if candidate.is_file() and root in candidate.parents:
                # Reviewed: a file inside the website's folder, checked above.
                # codeql[py/path-injection]
                return FileResponse(candidate)
        # Always asked for again, so a new version's files are found.
        return HTMLResponse(
            index_html(index, base, path.split("/", 1)[0]), headers={"Cache-Control": "no-cache"}
        )


def reset_password(username: str) -> int:
    """Recovery from the host: give a profile a temporary password it must
    change at its next sign-in. Prints the temporary password."""
    init_db()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username_key == username_key(username)))
        if user is None:
            print(f"No user named {username!r}.", file=sys.stderr)
            return 1
        temp = secrets.token_urlsafe(12)
        user.password_hash = hash_password(temp)
        user.must_change_password = True
        user.is_active = True
        sessions.end_everywhere(db, user)
        db.commit()
    print(f"Temporary password for {username}: {temp}")
    print("It has to be changed at the next sign-in.")
    return 0


def run() -> None:
    # In the Docker image: switch from root to PUID:PGID before anything else.
    runas.drop_root()
    parser = argparse.ArgumentParser(prog="requestarr", description="Requestarr server")
    sub = parser.add_subparsers(dest="command")
    rp = sub.add_parser("reset-password", help="Give a user a temporary password")
    rp.add_argument("username")
    args = parser.parse_args()
    logging.basicConfig(level=settings.log_level.upper(), format=CONSOLE_FORMAT)
    # The console gets the same secret-hiding as the Logs page, and httpx's
    # line per call (which would carry a TMDB key in its address) only when
    # something goes wrong.
    for handler in logging.getLogger().handlers:
        handler.setFormatter(logbuffer.RedactingFormatter(CONSOLE_FORMAT))
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.command == "reset-password":
        sys.exit(reset_password(args.username))

    import copy

    import uvicorn
    from uvicorn.config import LOGGING_CONFIG

    # uvicorn's own console lines (errors, tracebacks, access) get the same
    # secret-hiding too.
    log_config = copy.deepcopy(LOGGING_CONFIG)
    for formatter in log_config["formatters"].values():
        formatter.clear()
        formatter.update({"()": "requestarr.logbuffer.RedactingFormatter", "fmt": CONSOLE_FORMAT})
    uvicorn.run(
        create_app(),
        host=settings.host,
        port=settings.port,
        # The app reads the proxy headers itself (auth.ForwardedFor).
        proxy_headers=False,
        log_level=settings.log_level.lower(),
        log_config=log_config,
    )
    if lifecycle.stopping() == "restart":
        # Not 0: Docker's on-failure policy only starts a container again
        # after a failed exit; unless-stopped and always do either way.
        log.warning("Exiting with code %s so Docker starts Requestarr again", lifecycle.RESTART_EXIT)
        sys.exit(lifecycle.RESTART_EXIT)


if __name__ == "__main__":
    run()
