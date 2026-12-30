from __future__ import annotations

import argparse
import asyncio
import logging
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from . import __version__, auth, logbuffer, runas
from .api import account as account_api
from .api import alerts as alerts_api
from .api import apps as apps_api
from .api import auth as auth_api
from .api import hooks as hooks_api
from .api import ombi as ombi_api
from .api import problems as problems_api
from .api import requests as requests_api
from .api import searches as searches_api
from .api import service as service_api
from .api import settings as settings_api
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
    discover,
    problem_files,
    titles,
    tracking,
    unlisted,
)
from .trailer import add_trailer_page

log = logging.getLogger("requestarr")
STATIC_DIR = Path(__file__).parent / "static"
CONSOLE_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


FIRST_CHECK_SECONDS = 60


async def _check_regularly(minutes: int) -> None:
    """Check approved requests every few minutes, starting a minute after
    start-up. Webhooks start a check sooner."""
    await asyncio.sleep(FIRST_CHECK_SECONDS)
    while True:
        try:
            await asyncio.to_thread(tracking.check_now)
        except Exception:
            log.exception("Request check failed")
        await asyncio.sleep(minutes * 60)


FIRST_REFRESH_SECONDS = 20


async def _refresh_discover_regularly(minutes: int) -> None:
    """Keep Discover's saved lists fresh (Radarr's and Sonarr's libraries,
    TMDB's and Open Library's lists), so pages don't wait on them."""
    await asyncio.sleep(FIRST_REFRESH_SECONDS)
    while True:
        try:
            await asyncio.to_thread(discover.refresh)
            await asyncio.to_thread(titles.prune)
        except Exception:
            log.exception("Discover refresh failed")
        await asyncio.sleep(minutes * 60)


async def _read_report_inbox_regularly(seconds: int) -> None:
    """Apply report changes dropped in data/reports/updates/."""
    while True:
        await asyncio.sleep(seconds)
        try:
            await asyncio.to_thread(problem_files.read_inbox_now)
        except Exception:
            log.exception("Reading the report inbox failed")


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
    tasks = []
    if settings.check_minutes > 0:
        tasks.append(asyncio.create_task(_check_regularly(settings.check_minutes)))
    if settings.discover_refresh_minutes > 0:
        tasks.append(asyncio.create_task(_refresh_discover_regularly(settings.discover_refresh_minutes)))
    if settings.report_inbox_seconds > 0:
        tasks.append(asyncio.create_task(_read_report_inbox_regularly(settings.report_inbox_seconds)))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()


# No request body is read past this, signed in or not: without a limit,
# anyone who can reach the server could send one of any size (to the sign-in
# page, say) and it would be kept in memory. Bigger ones get 413. Everything
# but the photo upload is far smaller; that sets its own (api/account.py).
MAX_BODY = 1024 * 1024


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

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        if request.method in UNSAFE and request.url.path.startswith("/api/") and not from_this_site(request):
            return JSONResponse(
                {"detail": "That came from another site, so Requestarr turned it down."}, status_code=403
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
        if request.url.scheme == "https":
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        return response

    for module in (
        auth_api,
        users_api,
        requests_api,
        searches_api,
        problems_api,
        alerts_api,
        account_api,
        hooks_api,
        ombi_api,
        apps_api,
        settings_api,
        service_api,
        system_api,
    ):
        app.include_router(module.router, prefix="/api")

    add_privacy_page(app)
    add_trailer_page(app)
    _mount_web_ui(app)
    # Added last, so it runs first: everything after it sees the visitor's
    # address and scheme, not a trusted proxy's.
    app.add_middleware(auth.ForwardedFor)
    return app


UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; "
    "connect-src 'self'; font-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    # Trailers play in YouTube's privacy-enhanced player, in a pop-up.
    "frame-src https://www.youtube-nocookie.com; form-action 'self'"
)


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

    @app.get("/{path:path}", include_in_schema=False)
    def web_ui(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        if path:
            candidate = (STATIC_DIR / path).resolve()
            if candidate.is_file() and root in candidate.parents:
                return FileResponse(candidate)
        return FileResponse(index)


def reset_password(username: str) -> int:
    """Recovery from the host: give a profile a temporary password it must
    change at its next sign-in. Prints the temporary password."""
    init_db()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username_key == username_key(username)))
        if user is None:
            print(f"No profile named {username!r}.", file=sys.stderr)
            return 1
        temp = secrets.token_urlsafe(12)
        user.password_hash = hash_password(temp)
        user.must_change_password = True
        user.is_active = True
        user.session_epoch += 1
        db.commit()
    print(f"Temporary password for {username}: {temp}")
    print("It has to be changed at the next sign-in.")
    return 0


def run() -> None:
    # In the Docker image: switch from root to PUID:PGID before anything else.
    runas.drop_root()
    parser = argparse.ArgumentParser(prog="requestarr", description="Requestarr server")
    sub = parser.add_subparsers(dest="command")
    rp = sub.add_parser("reset-password", help="Give a profile a temporary password")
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


if __name__ == "__main__":
    run()
