"""Routes for other apps, like The Vault, signed with an app key made in
Settings, under Apps (see services/apps.py). Each call says whose request it
is with X-Requestarr-User; it then counts as that person's request.

- GET /api/service/ping: is the key right (and the profile, if given)?
- POST /api/service/requests: ask for a game from Arcadarr's list.
- GET /api/service/requests: that person's requests.
- DELETE /api/service/requests/{id}: take back their own waiting request.

These are the routes in the public API description (openapi.py,
docs/openapi.json), so the summaries and descriptions here are written for
other apps' developers.
"""

from __future__ import annotations

import hashlib
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import __version__
from ..db import get_session
from ..models import (
    KIND_GAME,
    STATUS_APPROVED,
    STATUS_AVAILABLE,
    STATUS_DECLINED,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_FREED,
    STATUS_PENDING,
    STATUS_REMOVED,
    MediaRequest,
    ServiceKey,
    User,
)
from ..services import apps, media, requesting
from ..services.words import tr
from .common import username_key

router = APIRouter(prefix="/service", tags=["service"])

LINK = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)

# The key travels in X-Api-Key. Declared this way so the API description
# says so; a missing key still gets the 401 below, not FastAPI's own 403.
APP_KEY = APIKeyHeader(
    name="X-Api-Key",
    scheme_name="AppKey",
    description=(
        "An app key, made by an admin in Requestarr's Settings, under Apps (Make a key). "
        "It starts with rqa_ and is shown only once."
    ),
    auto_error=False,
)

WhoseRequest = Annotated[
    str | None,
    Header(
        alias="X-Requestarr-User",
        description="The Requestarr user name of the person the app is asking for, in any case.",
    ),
]


def calling_app(key: str | None = Depends(APP_KEY), db: Session = Depends(get_session)) -> ServiceKey:
    row = apps.find(db, key)
    if row is None:
        raise HTTPException(
            status_code=401,
            detail=tr("That app key isn't right. An admin makes one in Requestarr's Settings, under Apps."),
        )
    return row


def _named(who: str | None) -> str:
    return " ".join((who or "").split())[:64]


def _find(db: Session, name: str) -> User | None:
    user = db.scalar(select(User).where(User.username_key == username_key(name)))
    return user if user is not None and user.is_active else None


def asking_profile(
    who: WhoseRequest = None, _app: ServiceKey = Depends(calling_app), db: Session = Depends(get_session)
) -> User:
    name = _named(who)
    if not name:
        raise HTTPException(status_code=422, detail=tr("Say whose request it is (X-Requestarr-User)."))
    user = _find(db, name)
    if user is None:
        raise HTTPException(status_code=404, detail=tr("No Requestarr user named {name}.", name=name))
    if user.must_change_password or not media.can_sign_in(db, user):
        # Not set up yet (an Ombi import, or a temporary password): other
        # apps can't act for it until its owner has signed in.
        raise HTTPException(
            status_code=403,
            detail=tr(
                "{name} has to sign in to Requestarr once before other apps can ask for them.", name=name
            ),
        )
    return user


# What another app sees of a request: enough to show where it stands.
BRIEF = (
    "id", "kind", "title", "platform", "platform_name", "source", "link", "status",
    "decline_reason", "error", "created_at", "decided_at", "available_at",
)  # fmt: skip

STATUSES = [
    STATUS_PENDING, STATUS_APPROVED, STATUS_DOWNLOADING, STATUS_AVAILABLE, STATUS_DECLINED, STATUS_FAILED,
    STATUS_REMOVED, STATUS_FREED,
]  # fmt: skip
WHEN = {"format": "date-time"}


class Problem(BaseModel):
    detail: str = Field(description="What went wrong, written for people.")


class Unfit(BaseModel):
    detail: str | list[dict] = Field(
        description=(
            "A sentence, or, when the body or a parameter doesn't fit, a list of the problems, "
            "each with where (loc), what (msg) and the kind of problem (type)."
        )
    )


class PingOut(BaseModel):
    ok: bool = Field(description="Always true: the key is right.")
    version: str = Field(description="Requestarr's version.", examples=[__version__])
    app: str = Field(description="The name the admin gave this app's key.", examples=["The Vault"])
    user: str | None = Field(
        description=(
            "The named person's user name as Requestarr spells it. Null when no one was named "
            "or no user has that name."
        ),
        examples=["Kid"],
    )
    user_ref: str | None = Field(
        description=(
            "Stays the same for that user and changes if they are deleted and made again under the "
            "same name. Keep it to tell that the person an app linked is still the same one."
        ),
        examples=["5f2c0e9a1b7d4c3e"],
    )


class GameRequest(BaseModel):
    id: int = Field(description="The request's number in Requestarr.")
    kind: str = Field(description='Always "game" here.', examples=["game"])
    title: str = Field(examples=["The Legend of Zelda: Ocarina of Time"])
    platform: str | None = Field(description="Arcadarr's short name for the system.", examples=["n64"])
    platform_name: str | None = Field(description="The system's full name.", examples=["Nintendo 64"])
    source: str | None = Field(
        description="The name of the app key it was asked through. Null when it was asked on the website or phone app."
    )
    link: str | None = Field(description="The asking app's page for the game, if it sent one.")
    status: str = Field(
        description=(
            "Where it stands: pending (waiting for an admin), approved (sent to Arcadarr), "
            "downloading, available (ready to play), declined, or failed (Arcadarr couldn't take it)."
        ),
        json_schema_extra={"enum": STATUSES},
    )
    decline_reason: str | None = Field(description="The admin's reason, when it was declined.")
    error: str | None = Field(description="What went wrong, when it failed.")
    created_at: str | None = Field(description="When it was asked for.", json_schema_extra=WHEN)
    decided_at: str | None = Field(
        description="When an admin approved or declined it.", json_schema_extra=WHEN
    )
    available_at: str | None = Field(description="When it became ready to play.", json_schema_extra=WHEN)
    mine: bool = Field(description="True: it's the named person's own request.")


class SeenRequest(BaseModel):
    """The request someone already made. All of it when it's the named
    person's own; only what it is and where it stands when it's someone
    else's."""

    model_config = ConfigDict(extra="allow")

    kind: str
    title: str
    platform: str | None
    platform_name: str | None
    status: str = Field(json_schema_extra={"enum": STATUSES})
    mine: bool = Field(description="True when it's the named person's own request.")


class AlreadyAsked(BaseModel):
    detail: str = Field(description="What's already there, written for people.")
    request: SeenRequest | None = Field(
        description=(
            "The request that's already there, or null when the game is already on the server or "
            "already wanted in Arcadarr."
        )
    )


def _brief(req: MediaRequest) -> dict:
    out = requesting.request_out(req)
    return {k: out.get(k) for k in BRIEF}


BAD_KEY = {401: {"model": Problem, "description": "The app key is missing or wrong."}}
PERSON = {
    403: {"model": Problem, "description": "That person hasn't signed in to Requestarr yet."},
    404: {"model": Problem, "description": "No Requestarr user has that user name."},
}


@router.get(
    "/ping",
    response_model=PingOut,
    operation_id="ping",
    summary="Check the key and a person",
    description=(
        "Answers 200 when the app key is right. To check a person as well, name them in "
        "`X-Requestarr-User`: `user` and `user_ref` come back null when no user has that name."
    ),
    responses=BAD_KEY,
)
def ping(
    who: WhoseRequest = None, app: ServiceKey = Depends(calling_app), db: Session = Depends(get_session)
) -> dict:
    name = _named(who)
    user = _find(db, name) if name else None
    return {
        "ok": True,
        "version": __version__,
        "app": app.name,
        "user": user.username if user else None,
        "user_ref": profile_ref(user) if user else None,
    }


def profile_ref(user: User) -> str:
    """Stays the same for a profile and changes if it's removed and made
    again under the same name (even when it gets the same id back), so
    another app can tell the person it linked is still the same one."""
    made = user.created_at.isoformat() if user.created_at else ""
    return hashlib.sha256(f"{user.id}|{made}".encode()).hexdigest()[:16]


Name = Annotated[str, Field(min_length=1, max_length=512)]


class ListedGame(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "kind": "game",
                    "platform": "n64",
                    "title": "The Legend of Zelda: Ocarina of Time",
                    "names": ["Zelda no Densetsu: Toki no Ocarina"],
                    "link": "https://games.example.com/n64/zelda-ocarina-of-time",
                }
            ]
        }
    )

    kind: Literal["game"] = Field(description="Only games can be asked for through an app.")
    platform: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Arcadarr's short name for the system, like n64 or snes.",
    )
    title: Name = Field(
        description="The game's name as it is in Arcadarr's list of every game for that system."
    )
    # The asking app's own match key; Requestarr matches the title itself.
    key: str | None = Field(
        default=None,
        max_length=128,
        description="Your app's own id for the game. Requestarr matches by name.",
    )
    # Other names the game goes by in the list (regions, revisions).
    names: list[Name] = Field(
        default=[],
        max_length=10,
        description="Other names it goes by (regions, revisions); any one can match.",
    )
    # The asking app's page for the game.
    link: str | None = Field(
        default=None,
        max_length=2048,
        description="Your app's page for the game, shown with the request. Only http and https links are kept.",
    )


def _seen_by(req: MediaRequest, user: User) -> dict:
    """Someone's request as this person may see it: all of their own, only
    what and where for someone else's."""
    if req.user_id == user.id:
        return requesting.request_out(req) | {"mine": True}
    return {
        "kind": req.kind,
        "title": req.title,
        "platform": req.platform,
        "platform_name": req.platform_name,
        "status": req.status,
        "mine": False,
    }


@router.post(
    "/requests",
    status_code=201,
    response_model=GameRequest,
    operation_id="createRequest",
    summary="Ask for a game",
    description=(
        "Asks for a game from Arcadarr's list for the person named in `X-Requestarr-User`. "
        "It counts against their request limit, waits for an admin to approve it, and they get "
        "alerts as it moves along. Once approved, Arcadarr adds it as wanted."
    ),
    responses=BAD_KEY
    | PERSON
    | {
        409: {
            "model": AlreadyAsked,
            "description": "It's already on the server, already wanted, or someone already asked for it.",
        },
        422: {
            "model": Unfit,
            "description": (
                "Arcadarr doesn't have that system or that game, `X-Requestarr-User` is missing, "
                "or the body doesn't fit."
            ),
        },
        429: {"model": Problem, "description": "The person has reached their request limit for games."},
        502: {"model": Problem, "description": "Arcadarr didn't answer properly."},
        503: {"model": Problem, "description": "Arcadarr isn't connected to Requestarr yet."},
    },
)
def ask(
    body: ListedGame,
    app: ServiceKey = Depends(calling_app),
    user: User = Depends(asking_profile),
    db: Session = Depends(get_session),
):
    link = body.link if body.link and len(body.link) <= 512 and LINK.match(body.link) else None
    try:
        req = requesting.create_listed_game(
            db, user, platform=body.platform, title=body.title, names=body.names, source=app.name, link=link
        )
    except requesting.Duplicate as e:
        # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
        # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
        # at most an error's class name or an app's own short message (arr._why);
        # never a trace, and no httpx, database or file system error text.
        # codeql[py/stack-trace-exposure]
        return JSONResponse(status_code=409, content={"detail": str(e), "request": _seen_by(e.request, user)})
    except requesting.RequestProblem as e:
        if e.status_code == 409:
            # Reviewed: every error passed on here is one of Requestarr's own (ArrError,
            # TmdbError, CatalogProblem, RequestProblem...), written in its own words with
            # at most an error's class name or an app's own short message (arr._why);
            # never a trace, and no httpx, database or file system error text.
            # codeql[py/stack-trace-exposure]
            return JSONResponse(status_code=409, content={"detail": str(e), "request": None})
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    db.refresh(req)
    return _brief(req) | {"mine": True}


@router.get(
    "/requests",
    response_model=list[GameRequest],
    operation_id="listRequests",
    summary="List a person's game requests",
    description=(
        "The game requests of the person named in `X-Requestarr-User`, newest first, including "
        "the ones they made on the website or phone app."
    ),
    responses=BAD_KEY
    | PERSON
    | {422: {"model": Unfit, "description": "`X-Requestarr-User` is missing, or a parameter doesn't fit."}},
)
def mine(
    kind: Literal["game"] | None = Query(default=None, description="Only games for now."),
    limit: int = Query(default=200, ge=1, le=500, description="How many to send back at most."),
    user: User = Depends(asking_profile),
    db: Session = Depends(get_session),
) -> list[dict]:
    """That person's game requests (the only kind other apps can ask for),
    in short form."""
    stmt = (
        select(MediaRequest)
        .where(MediaRequest.user_id == user.id, MediaRequest.kind == KIND_GAME)
        .order_by(MediaRequest.created_at.desc(), MediaRequest.id.desc())
        .limit(limit)
    )
    return [_brief(r) | {"mine": True} for r in db.scalars(stmt)]


@router.delete(
    "/requests/{request_id}",
    status_code=204,
    operation_id="deleteRequest",
    summary="Take back a waiting request",
    description=(
        "Takes back one of the named person's own game requests while it still waits for approval. "
        "Answers 204 with no body."
    ),
    responses=BAD_KEY
    | {
        403: PERSON[403],
        404: {
            "model": Problem,
            "description": "No user has that user name, or no such request of theirs.",
        },
        409: {"model": Problem, "description": "It no longer waits: an admin approved or declined it."},
        422: {"model": Unfit, "description": "`X-Requestarr-User` is missing, or the number doesn't fit."},
    },
)
def take_back(
    request_id: Annotated[int, Path(description="The request's id.")],
    user: User = Depends(asking_profile),
    db: Session = Depends(get_session),
) -> None:
    req = db.get(MediaRequest, request_id)
    if req is None or req.user_id != user.id or req.kind != KIND_GAME:
        raise HTTPException(status_code=404, detail=tr("No such request."))
    if req.status != STATUS_PENDING:
        raise HTTPException(
            status_code=409, detail=tr("Only requests still waiting for approval can be taken back.")
        )
    db.delete(req)
    db.commit()
