"""Whether a movie or show is anime, and what that changes when it's sent:
the server's anime folder, profile and tags, and for Sonarr the "anime"
series type (Sonarr then numbers and searches episodes the anime way).

A title is anime when Sonarr's own lookup says so (TVDB's "Anime" genre),
or when TMDB has it under the "anime" keyword, or as Japanese animation (by
TMDB's facts or Radarr's own lookup). TMDB's facts are the ones routing
rules use, kept a day, and need a TMDB key. They're only asked for a server
with anime settings: elsewhere nothing changes, and a send doesn't wait on
TMDB. Telling anime never fails a send: if it can't be told, it's not anime.

What an admin or a rule picks wins: a picked folder over the anime folder,
a picked profile over the anime profile (each on its own). A Sonarr rule's
series type wins over what's found."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..models import KIND_MOVIE, MediaRequest

log = logging.getLogger(__name__)

# TMDB's "anime" keyword and its Animation genre (the same id for movies
# and TV).
KEYWORD = 210024
ANIMATION = 16
SERIES_TYPES = ("standard", "anime", "daily")


def from_facts(found: dict | None) -> bool:
    """TMDB's facts (routing.facts) say anime: the keyword, or animation
    made in Japanese."""
    if not found:
        return False
    if KEYWORD in (found.get("keywords") or []):
        return True
    return ANIMATION in (found.get("genres") or []) and found.get("language") == "ja"


def has_settings(cfg: dict) -> bool:
    """The server does something of its own with anime."""
    folder = bool(cfg.get("anime_root_folder") and cfg.get("anime_quality_profile_id"))
    return folder or bool(cfg.get("anime_tags"))


def _japanese_animation(looked_up: dict | None) -> bool:
    """Radarr's lookup says Animation, made in Japanese (TMDB's facts,
    through Radarr: works without a TMDB key here)."""
    if not looked_up:
        return False
    genres = {str(g).lower() for g in looked_up.get("genres") or []}
    language = looked_up.get("originalLanguage")
    name = language.get("name") if isinstance(language, dict) else None
    return "animation" in genres and str(name or "").lower() == "japanese"


def _found_anime(db: Session, req: MediaRequest, goes, looked_up: dict | None) -> bool:
    """Radarr's lookup or TMDB's facts say anime. TMDB isn't asked twice for
    one send: the rules' answer is used when they asked."""
    from . import routing

    try:
        if req.kind == KIND_MOVIE and _japanese_animation(looked_up):
            return True
        found = goes.found if goes.looked else routing.facts(db, req.kind, req.tmdb_id, req.tvdb_id)
        return from_facts(found)
    except Exception:  # an odd answer only means "not anime"
        log.warning("Couldn't tell whether request %s is anime", req.id, exc_info=True)
        return False


@dataclass
class Plan:
    """What a request is sent with, anime or not."""

    anime: bool
    root_folder: str | None
    quality_profile_id: int | None
    tags: list[str] = field(default_factory=list)
    # Sonarr: what a new show is added as (None for Radarr).
    series_type: str | None = None


def plan(db: Session, req: MediaRequest, goes, looked_up: dict | None, *, defaults: bool = False) -> Plan:
    """Where ``req`` goes (``goes``: routing.target) once anime is counted.
    ``looked_up``: Radarr's or Sonarr's lookup of the title, when there is
    one. ``defaults``: leave an admin's picks out ("Settings' choice" on a
    waiting request); a rule's picks still count."""
    from . import arr

    cfg = goes.cfg
    if defaults:
        folder, profile = goes.default_root_folder, goes.default_quality_profile_id
        own_folder, own_profile = goes.rule_folder, goes.rule_profile
    else:
        folder, profile = goes.root_folder, goes.quality_profile_id
        own_folder, own_profile = goes.picked_folder, goes.picked_profile
    series_type = None
    if req.kind == KIND_MOVIE:
        anime = has_settings(cfg) and _found_anime(db, req, goes, looked_up)
    elif goes.series_type:
        anime = goes.series_type == "anime"
        series_type = goes.series_type
    else:
        anime = bool(looked_up and arr.is_anime(looked_up)) or (
            has_settings(cfg) and _found_anime(db, req, goes, looked_up)
        )
        series_type = "anime" if anime else "standard"
    if anime and cfg.get("anime_root_folder") and cfg.get("anime_quality_profile_id"):
        if not own_folder:
            folder = cfg["anime_root_folder"]
        if not own_profile:
            profile = cfg["anime_quality_profile_id"]
    return Plan(anime, folder, profile, tags(cfg, goes.tags, anime), series_type)


def tags(cfg: dict, base: list[str], anime: bool) -> list[str]:
    """The tags to send: ``base``, and the server's anime tags for anime."""
    if not anime:
        return list(base)
    return list(base) + [t for t in cfg.get("anime_tags") or [] if t not in base]
