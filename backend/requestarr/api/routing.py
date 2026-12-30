"""Rules for where movie and show requests go (Settings, Services). Admins
and roles that change settings only. The page gets the servers, profiles,
roles, TMDB genres and languages to pick from with the rules."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import require_settings
from ..db import get_session
from ..models import KIND_MOVIE, KIND_TV, Role, RoutingRule, User
from ..services import config, discover, eventlog, regional, routing, titles, tmdb
from ..services.arr import ArrError
from ..services.words import tr

log = logging.getLogger(__name__)
router = APIRouter(prefix="/settings/routing", tags=["settings"])


class Keyword(BaseModel):
    id: int = Field(gt=0)
    name: str = Field(default="", max_length=80)


class RuleSave(BaseModel):
    name: str = Field(max_length=60)
    on: bool = True
    server_id: int = Field(gt=0)
    genres: list[int] = Field(default_factory=list, max_length=40)
    languages: list[str] = Field(default_factory=list, max_length=40)
    keywords: list[Keyword] = Field(default_factory=list, max_length=20)
    user_ids: list[int] = Field(default_factory=list, max_length=500)
    role_ids: list[int] = Field(default_factory=list, max_length=50)
    quality_profile_id: int | None = Field(default=None, gt=0)
    root_folder: str | None = Field(default=None, max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=10)
    # Sonarr only: standard, anime or daily (left out: as Requestarr finds).
    series_type: str | None = Field(default=None, max_length=16)


class Move(BaseModel):
    by: int = Field(ge=-1, le=1)


def _genres(db: Session) -> dict:
    """TMDB's movie and TV genres in the server's language (kept a day);
    empty lists without a TMDB key or when TMDB doesn't answer."""
    key = tmdb.get_key(db)
    out = {KIND_MOVIE: [], KIND_TV: []}
    if not key:
        return out
    place = regional.server_place(db)
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT, language=place.language) as tm:
            for kind in out:
                found = titles.kept(
                    f"genres:{discover._fingerprint(key)}:{kind}:{place.language}",
                    lambda kind=kind: {"genres": tm.genres(kind)},
                )
                out[kind] = [{"id": g["id"], "name": g.get("name") or str(g["id"])} for g in found["genres"]]
    except tmdb.TmdbError as e:
        log.warning("TMDB genres for the rules page: %s", e)
    return out


def _listing(db: Session) -> dict:
    servers = [
        {
            "id": c["id"],
            "service": c["service"],
            "name": c["name"],
            "is_4k": c["is_4k"],
            "ready": config.is_ready(c),
        }
        for service in config.ROUTED
        for c in config.servers(db, service)
    ]
    users = [
        {"id": u.id, "name": u.display_name or u.username}
        for u in db.scalars(select(User).order_by(User.username_key)).all()
    ]
    roles = [{"id": r.id, "name": r.name} for r in db.scalars(select(Role).order_by(Role.name_key)).all()]
    return {
        "rules": [routing.rule_out(r) for r in routing.rules(db)],
        "servers": servers,
        "users": users,
        "roles": roles,
        "languages": list(routing.LANGUAGES),
    }


def _options(db: Session, server_id: int) -> dict:
    """The rule's server's folders and profiles, to check the picks."""
    cfg = config.server_by_id(db, server_id)
    if cfg is None:
        raise HTTPException(status_code=422, detail=tr("Pick the Radarr or Sonarr the rule sends to."))
    if not config.is_ready(cfg):
        raise HTTPException(status_code=422, detail=tr("{name} isn't connected yet.", name=cfg["name"]))
    try:
        with config.client(cfg["service"], cfg["url"], cfg["api_key"]) as arr:
            return {"quality_profiles": arr.quality_profiles(), "root_folders": arr.root_folders()}
    except ArrError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


def _save(db: Session, body: RuleSave, rule: RoutingRule | None) -> RoutingRule:
    values = body.model_dump()
    if body.quality_profile_id or body.root_folder:
        values["options"] = _options(db, body.server_id)
    try:
        return routing.save_rule(db, values, rule)
    except routing.RoutingError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


def _rule(db: Session, rule_id: int) -> RoutingRule:
    rule = db.get(RoutingRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail=tr("That rule is gone. Reload the page."))
    return rule


@router.get("")
def read_rules(_: User = Depends(require_settings), db: Session = Depends(get_session)) -> dict:
    return _listing(db) | {"genres": _genres(db)}


@router.get("/servers/{server_id}/options")
def server_options(
    server_id: int, _: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    """A server's folders and profiles, for a rule's picks."""
    found = _options(db, server_id)
    return {
        "quality_profiles": found["quality_profiles"],
        "root_folders": [f["path"] for f in found["root_folders"]],
    }


@router.get("/keywords")
def find_keywords(
    q: str = Query(min_length=2, max_length=80),
    _: User = Depends(require_settings),
    db: Session = Depends(get_session),
) -> list[dict]:
    """TMDB keywords for a rule, like "anime"."""
    key = tmdb.get_key(db)
    if not key:
        raise HTTPException(status_code=409, detail=tr("Keywords need a TMDB key. Add it under TMDB first."))
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
            found = tm.search_keywords(q.strip())
    except tmdb.TmdbError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    return [{"id": k["id"], "name": k.get("name") or str(k["id"])} for k in found[:20]]


@router.post("", status_code=201)
def add_rule(
    body: RuleSave, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    rule = _save(db, body, None)
    eventlog.write(db, "rule.add", by=admin, target=rule.name)
    log.info("Routing rule %s added by user %s", rule.id, admin.id)
    return _listing(db)


@router.put("/{rule_id}")
def save_rule(
    rule_id: int, body: RuleSave, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    rule = _save(db, body, _rule(db, rule_id))
    eventlog.write(db, "rule.change", by=admin, target=rule.name)
    log.info("Routing rule %s saved by user %s", rule.id, admin.id)
    return _listing(db)


@router.post("/{rule_id}/move")
def move_rule(
    rule_id: int, body: Move, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    routing.move_rule(db, _rule(db, rule_id), body.by)
    log.info("Routing rule %s moved by user %s", rule_id, admin.id)
    return _listing(db)


@router.delete("/{rule_id}")
def remove_rule(
    rule_id: int, admin: User = Depends(require_settings), db: Session = Depends(get_session)
) -> dict:
    rule = _rule(db, rule_id)
    eventlog.record(db, "rule.remove", by=admin, target=rule.name)
    db.delete(rule)
    db.commit()
    log.info("Routing rule %s removed by user %s", rule_id, admin.id)
    return _listing(db)
