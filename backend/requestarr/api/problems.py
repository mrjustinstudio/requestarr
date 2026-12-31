"""Problem reports: people flag something wrong with what's on the server;
admins see every report and move it on (In progress, Fixed, Can't fix) or
fix it (a replacement they pick, a new search), which tells the person."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user, require_problems
from ..db import get_session
from ..models import (
    PROBLEM_ACTIVE,
    PROBLEM_CLOSED,
    PROBLEM_OPEN,
    PROBLEM_RESOLVED,
    PROBLEM_WONTFIX,
    PROBLEM_WORKING,
    Problem,
    User,
)
from ..services import problem_files, problems
from ..services.words import tr

router = APIRouter(prefix="/problems", tags=["problems"])

ProblemType = Literal[
    "sound",
    "audio",
    "subtitles",
    "picture",
    "play",
    "wrong",
    "episodes",
    "tracks",
    "pages",
    "quality",
    "discs",
    "other",
]
Kind = Literal["movie", "tv", "book", "game", "comic", "music", "manga", "magazine", "podcast"]


class NewProblem(BaseModel):
    type: ProblemType
    note: str | None = Field(default=None, max_length=1000)
    # One of your requests...
    request_id: int | None = Field(default=None, gt=0)
    # ...or something search shows as on the server.
    kind: Kind | None = None
    tmdb_id: int | None = Field(default=None, gt=0)
    tvdb_id: int | None = Field(default=None, gt=0)
    provider: str | None = Field(default=None, min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")
    foreign_id: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^\S+$")
    platform: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    # Where in it: a time for a movie or episode, or words ("the whole
    # episode"), and for TV the season and episode (no episode = the whole
    # season). No length limit here: too long is cut, never refused.
    at: str | None = None
    season: int | None = Field(default=None, ge=0, le=1000)
    episode: int | None = Field(default=None, ge=0, le=10000)


class Answer(BaseModel):
    answer: str | None = Field(default=None, max_length=1000)


class Change(BaseModel):
    status: Literal["open", "working", "resolved", "wontfix"]
    note: str | None = Field(default=None, max_length=1000)


# ?status= picks: "open" is everything still being looked at and "resolved"
# everything done with, so older apps' Open and Answered lists stay right.
SHOWN = {
    PROBLEM_OPEN: PROBLEM_ACTIVE,
    PROBLEM_RESOLVED: PROBLEM_CLOSED,
    PROBLEM_WORKING: (PROBLEM_WORKING,),
    PROBLEM_WONTFIX: (PROBLEM_WONTFIX,),
}


class Pick(BaseModel):
    """A release from the report's list, as Radarr or Sonarr named it."""

    guid: str = Field(min_length=1, max_length=2000)
    indexer_id: int = Field(gt=0)


def _out(db: Session, rows: list[Problem]) -> list[dict]:
    names = problems.names_for(db, rows)
    return [problems.problem_out(p, names) for p in rows]


def _get(db: Session, problem_id: int, user: User) -> Problem:
    p = db.get(Problem, problem_id)
    if p is None or (p.user_id != user.id and not user.can("problems")):
        raise HTTPException(status_code=404, detail=tr("No such report."))
    return p


def _fail(e: problems.ProblemError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=str(e))


@router.get("/types")
def types(_: User = Depends(current_user)) -> list[dict]:
    """Each reason, its words for each kind it fits, and whether it needs a note."""
    return problems.types()


@router.get("/episodes")
def episodes(
    tvdb_id: int = Query(gt=0), _: User = Depends(current_user), db: Session = Depends(get_session)
) -> list[dict]:
    """A show's seasons and episodes as Sonarr has them, for the report's
    season and episode pickers."""
    try:
        return problems.episode_list(db, tvdb_id)
    except problems.ProblemError as e:
        raise _fail(e) from e


@router.get("")
def list_problems(
    status: str | None = None,
    mine: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(current_user),
    db: Session = Depends(get_session),
) -> list[dict]:
    """Your own reports; admins (and roles that handle problem reports) see
    everyone's unless mine=true."""
    stmt = select(Problem).order_by(Problem.created_at.desc(), Problem.id.desc()).limit(limit)
    if mine or not user.can("problems"):
        stmt = stmt.where(Problem.user_id == user.id)
    if status:
        if status not in SHOWN:
            raise HTTPException(status_code=422, detail=tr("Unknown status."))
        stmt = stmt.where(Problem.status.in_(SHOWN[status]))
    return _out(db, list(db.scalars(stmt)))


@router.post("", status_code=201)
def report(body: NewProblem, user: User = Depends(current_user), db: Session = Depends(get_session)) -> dict:
    try:
        p = problems.report(db, user, body.model_dump())
    except problems.ProblemError as e:
        raise _fail(e) from e
    return _out(db, [p])[0]


@router.post("/{problem_id}/answer")
def answer(
    problem_id: int, body: Answer, admin: User = Depends(require_problems), db: Session = Depends(get_session)
) -> dict:
    """Mark it fixed (or explain why not). The person who reported it is told."""
    try:
        p = problems.answer(db, _get(db, problem_id, admin), admin, body.answer)
    except problems.ProblemError as e:
        raise _fail(e) from e
    return _out(db, [p])[0]


@router.post("/{problem_id}/status")
def change(
    problem_id: int, body: Change, admin: User = Depends(require_problems), db: Session = Depends(get_session)
) -> dict:
    """In progress, Fixed, Can't fix (with the reason) or back to Open. The
    person who reported it is told, except when it's reopened."""
    try:
        p = problems.set_status(db, _get(db, problem_id, admin), admin, body.status, body.note)
    except problems.ProblemError as e:
        raise _fail(e) from e
    return _out(db, [p])[0]


@router.get("/{problem_id}/files")
def files(
    problem_id: int, admin: User = Depends(require_problems), db: Session = Depends(get_session)
) -> dict:
    """The files Pick a replacement or Search again would delete."""
    try:
        return problems.files(db, _get(db, problem_id, admin))
    except problems.ProblemError as e:
        raise _fail(e) from e


@router.get("/{problem_id}/releases")
def releases(
    problem_id: int, admin: User = Depends(require_problems), db: Session = Depends(get_session)
) -> list[dict]:
    """Every copy Radarr's or Sonarr's indexers have. Takes up to a minute or two."""
    try:
        return problems.releases(db, _get(db, problem_id, admin))
    except problems.ProblemError as e:
        raise _fail(e) from e


@router.post("/{problem_id}/replace")
def replace(
    problem_id: int, body: Pick, admin: User = Depends(require_problems), db: Session = Depends(get_session)
) -> dict:
    """Download the copy picked, then block and delete the bad one. The
    report closes by itself when the new copy arrives."""
    try:
        p = problems.replace(db, _get(db, problem_id, admin), admin, body.guid, body.indexer_id)
    except problems.ProblemError as e:
        raise _fail(e) from e
    return _out(db, [p])[0]


class Again(BaseModel):
    # Which of a book's copies, when it has an ebook and an audiobook.
    part: Literal["ebook", "audiobook"] | None = None


@router.post("/{problem_id}/search")
def search(
    problem_id: int,
    body: Again | None = None,
    admin: User = Depends(require_problems),
    db: Session = Depends(get_session),
) -> dict:
    """Block and delete the bad copy and let Radarr, Sonarr, Bindarr or
    Arcadarr find another. The report closes by itself when the new copy
    arrives."""
    try:
        p = problems.search(db, _get(db, problem_id, admin), admin, body.part if body else None)
    except problems.ProblemError as e:
        raise _fail(e) from e
    return _out(db, [p])[0]


@router.delete("/{problem_id}", status_code=204)
def withdraw(problem_id: int, user: User = Depends(current_user), db: Session = Depends(get_session)) -> None:
    """Take back an open report you made; admins can remove any."""
    p = _get(db, problem_id, user)
    if not user.can("problems") and p.status == PROBLEM_WORKING:
        raise HTTPException(status_code=409, detail=tr("An admin is working on it, so it stays."))
    if not user.can("problems") and p.status != PROBLEM_OPEN:
        raise HTTPException(status_code=409, detail=tr("Answered reports stay, so you can see the answer."))
    db.delete(p)
    db.commit()
    problem_files.refresh(db)
