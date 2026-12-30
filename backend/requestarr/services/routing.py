"""Where a movie or show request goes, and the tags it takes along.

Each Radarr and Sonarr can have tags that go with everything sent to it,
and can tag the person who asked ("7-mom"). Rules (the routing_rules
table) go further: the first one, in order, whose conditions all match a
request picks its server, and can pick the quality profile, folder and
more tags. Conditions are TMDB genres, original languages and keywords,
and who asked (their profile or role). A rule's server is a 4K one or not,
so a rule only takes requests of that kind.

What an admin picks for one waiting request (profile, folder) still wins.
A folder or profile picked by a rule or an admin wins over the server's
anime folder or profile, each on its own (services/anime.py)."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KIND_TV, ArrServer, MediaRequest, RoutingRule, User
from . import anime, config, eventlog, tmdb
from .words import tr

log = logging.getLogger(__name__)

# Radarr and Sonarr take tags of lowercase letters, numbers and dashes.
TAG_OK = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TAG_MAX = 40
TAGS_MAX = 10
LANGUAGE_OK = re.compile(r"^[a-z]{2}$")
NAME_MAX = 60
# Original languages a rule can name (ISO 639-1, as TMDB gives them; TMDB
# calls Cantonese "cn"). The website shows their names.
LANGUAGES = (
    "en", "ja", "ko", "zh", "cn", "hi", "ta", "te", "ml", "kn", "bn", "th", "vi", "id", "tl", "ms",
    "fr", "es", "de", "it", "pt", "nl", "sv", "da", "no", "fi", "is", "pl", "cs", "hu", "ro", "el",
    "ru", "uk", "sr", "hr", "tr", "ar", "he", "fa",
)  # fmt: skip


class RoutingError(Exception):
    """A rule or tag that can't be saved, in words for the page."""


# --- tags -------------------------------------------------------------------------------


def clean_tags(value: str | list[str] | None) -> list[str]:
    """Tags as Radarr and Sonarr take them: lowercase, spaces made dashes,
    each once. Raises RoutingError for one they wouldn't take."""
    if value is None:
        return []
    parts = value.split(",") if isinstance(value, str) else list(value)
    out: list[str] = []
    for raw in parts:
        tag = re.sub(r"[\s_]+", "-", str(raw).strip().lower()).strip("-")
        if not tag:
            continue
        if len(tag) > TAG_MAX or not TAG_OK.match(tag):
            raise RoutingError(
                tr("Tags can have only letters, numbers and dashes: {tag}", tag=str(raw).strip()[:TAG_MAX])
            )
        if tag not in out:
            out.append(tag)
    if len(out) > TAGS_MAX:
        raise RoutingError(tr("Use {count} tags at most.", count=TAGS_MAX))
    return out


def requester_tag(user: User | None) -> str | None:
    """The tag for the person who asked: their profile number and name,
    like "7-mom", so it stays theirs after a rename."""
    if user is None:
        return None
    slug = re.sub(r"[^a-z0-9]+", "-", (user.username or "").lower()).strip("-")
    tag = f"{user.id}-{slug}" if slug else str(user.id)
    return tag[:TAG_MAX].rstrip("-")


def _ids(text: str | None) -> list[int]:
    return [int(p) for p in (text or "").split(",") if p.strip().isdigit()]


def _codes(text: str | None) -> list[str]:
    return [p for p in (text or "").split(",") if p]


def _keywords(text: str | None) -> list[dict]:
    try:
        found = json.loads(text or "[]")
    except ValueError:
        return []
    return [k for k in found if isinstance(k, dict) and isinstance(k.get("id"), int)]


# --- rules ------------------------------------------------------------------------------


def forget(db: Session, *, role_id: int | None = None, user_id: int | None = None) -> None:
    """A role or profile is going: take it out of every rule that names it
    (or the rule can't be saved again). A rule left with none of the roles or
    profiles it named matched nobody else, so it's turned off rather than
    left to match everyone. The caller commits."""
    column, gone = ("role_ids", role_id) if role_id is not None else ("user_ids", user_id)
    if gone is None:
        return
    for rule in db.scalars(select(RoutingRule)):
        ids = _ids(getattr(rule, column))
        if gone not in ids:
            continue
        left = [i for i in ids if i != gone]
        setattr(rule, column, ",".join(str(i) for i in left))
        if not left and rule.is_on:
            rule.is_on = False
            eventlog.record(db, "rule.turn_off", target=rule.name)
            log.info("Routing rule %s turned off: the only %s it named is gone", rule.id, column[:-4])


def rule_out(rule: RoutingRule) -> dict:
    return {
        "id": rule.id,
        "name": rule.name,
        "on": bool(rule.is_on),
        "server_id": rule.server_id,
        "genres": _ids(rule.genres),
        "languages": _codes(rule.languages),
        "keywords": _keywords(rule.keywords),
        "user_ids": _ids(rule.user_ids),
        "role_ids": _ids(rule.role_ids),
        "quality_profile_id": rule.quality_profile_id,
        "quality_profile_name": rule.quality_profile_name,
        "root_folder": rule.root_folder,
        "tags": _codes(rule.tags),
        "series_type": rule.series_type or None,
    }


def rules(db: Session) -> list[RoutingRule]:
    return list(db.scalars(select(RoutingRule).order_by(RoutingRule.position, RoutingRule.id)))


def save_rule(db: Session, values: dict, rule: RoutingRule | None = None) -> RoutingRule:
    """Check and save a rule (a new one goes last). The profile and folder
    must be ones the rule's server has: ``values["options"]`` holds that
    server's folders and profiles, from the caller."""
    name = (values.get("name") or "").strip()
    if not name:
        raise RoutingError(tr("Give the rule a name."))
    server = db.get(ArrServer, values.get("server_id") or 0)
    if server is None or server.service not in config.ROUTED:
        raise RoutingError(tr("Pick the Radarr or Sonarr the rule sends to."))
    languages = sorted({str(c).lower() for c in values.get("languages") or []})
    bad = [c for c in languages if not LANGUAGE_OK.match(c)]
    if bad:
        raise RoutingError(tr("{code} isn't a language code.", code=bad[0]))
    keywords = []
    for k in values.get("keywords") or []:
        if isinstance(k, dict) and isinstance(k.get("id"), int) and k["id"] > 0:
            keywords.append({"id": k["id"], "name": str(k.get("name") or k["id"])[:80]})
    if len(keywords) > 20:
        raise RoutingError(tr("Use {count} keywords at most.", count=20))
    user_ids = sorted({int(i) for i in values.get("user_ids") or []})
    known_users = set(db.scalars(select(User.id).where(User.id.in_(user_ids)))) if user_ids else set()
    if set(user_ids) - known_users:
        raise RoutingError(tr("One of those users is gone. Reload the page."))
    from ..models import Role

    role_ids = sorted({int(i) for i in values.get("role_ids") or []})
    known_roles = set(db.scalars(select(Role.id).where(Role.id.in_(role_ids)))) if role_ids else set()
    if set(role_ids) - known_roles:
        raise RoutingError(tr("One of those roles is gone. Reload the page."))
    profile_id = values.get("quality_profile_id") or None
    folder = values.get("root_folder") or None
    options = values.get("options") or {}
    profile_name = None
    if profile_id is not None:
        names = {p["id"]: p.get("name") for p in options.get("quality_profiles") or []}
        if profile_id not in names:
            raise RoutingError(
                tr("{service} has no such quality profile.", service=config.NAMES[server.service])
            )
        profile_name = names[profile_id]
    if folder is not None and folder not in {f["path"] for f in options.get("root_folders") or []}:
        raise RoutingError(
            tr("{service} has no folder {folder}.", service=config.NAMES[server.service], folder=folder)
        )
    tags = clean_tags(values.get("tags"))
    series_type = values.get("series_type") or None
    if series_type is not None and (server.service != "sonarr" or series_type not in anime.SERIES_TYPES):
        raise RoutingError(tr("Only a Sonarr rule can pick a series type: standard, anime or daily."))
    if rule is None:
        last = max((r.position for r in rules(db)), default=0)
        rule = RoutingRule(position=last + 1)
        db.add(rule)
    rule.name = name[:NAME_MAX]
    rule.is_on = bool(values.get("on", True))
    rule.server_id = server.id
    rule.genres = ",".join(str(g) for g in sorted({int(g) for g in values.get("genres") or []}))
    rule.languages = ",".join(languages)
    rule.keywords = json.dumps(keywords) if keywords else ""
    rule.user_ids = ",".join(str(i) for i in user_ids)
    rule.role_ids = ",".join(str(i) for i in role_ids)
    rule.quality_profile_id = profile_id
    rule.quality_profile_name = profile_name
    rule.root_folder = folder
    rule.tags = ",".join(tags)
    rule.series_type = series_type
    db.commit()
    return rule


def move_rule(db: Session, rule: RoutingRule, by: int) -> None:
    """Up (-1) or down (1) one place."""
    order = rules(db)
    i = next(n for n, r in enumerate(order) if r.id == rule.id)
    j = max(0, min(len(order) - 1, i + by))
    order.insert(j, order.pop(i))
    for n, r in enumerate(order, start=1):
        r.position = n
    db.commit()


# --- matching a request -----------------------------------------------------------------


@dataclass
class Target:
    """Where a request goes: the server's settings, the folder and profile
    to use (an admin's picks first), the tag labels, and the rule that
    picked them, if one did."""

    cfg: dict
    root_folder: str | None
    quality_profile_id: int | None
    tags: list[str] = field(default_factory=list)
    rule: dict | None = None
    # A folder (or profile) was picked, by an admin or the rule: the server's
    # anime folder (or profile) doesn't apply. Each counts on its own.
    picked_folder: bool = False
    picked_profile: bool = False
    # Picked by the rule alone (what "Settings' choice" still counts).
    rule_folder: bool = False
    rule_profile: bool = False
    # Sonarr: the series type the rule picked (None: anime or standard, as
    # services/anime.py finds).
    series_type: str | None = None
    # The folder and profile before an admin's picks (what "Settings'
    # choice" means on a waiting request).
    default_root_folder: str | None = None
    default_quality_profile_id: int | None = None
    # TMDB's facts when the rules asked for them (looked), so a send asks
    # TMDB once at most.
    found: dict | None = None
    looked: bool = False


def _needs_facts(rule: RoutingRule) -> bool:
    return bool(rule.genres or rule.languages or rule.keywords)


def facts(db: Session, kind: str, tmdb_id: int | None, tvdb_id: int | None = None) -> dict | None:
    """A title's genres, original language and keywords, from TMDB (kept a
    day, like title pages). None when TMDB can't say."""
    from . import discover, titles

    key = tmdb.get_key(db)
    if not key:
        return None
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
            if kind == KIND_TV and not tmdb_id and tvdb_id:
                tmdb_id = titles._tmdb_for_tvdb(tm, tvdb_id)
            if not tmdb_id:
                return None

            def fetch() -> dict:
                raw = tm.facts(kind, tmdb_id)
                words = raw.get("keywords") or {}
                return {
                    "genres": [g["id"] for g in raw.get("genres") or [] if isinstance(g.get("id"), int)],
                    "language": raw.get("original_language") or None,
                    "keywords": [
                        k["id"]
                        for k in words.get("keywords") or words.get("results") or []
                        if isinstance(k.get("id"), int)
                    ],
                }

            return titles.kept(f"facts:{discover._fingerprint(key)}:{kind}:{tmdb_id}", fetch)
    except tmdb.TmdbError as e:
        log.warning("Rules that look at genres, languages or keywords were skipped: %s", e)
        return None


def matches(rule: RoutingRule, found: dict | None, user: User | None) -> bool:
    """Every filled condition matches (any of its values)."""
    if _needs_facts(rule) and found is None:
        return False
    genres = set(_ids(rule.genres))
    if genres and not genres & set(found["genres"]):
        return False
    languages = set(_codes(rule.languages))
    if languages and found["language"] not in languages:
        return False
    keywords = {k["id"] for k in _keywords(rule.keywords)}
    if keywords and not keywords & set(found["keywords"]):
        return False
    users = set(_ids(rule.user_ids))
    if users and (user is None or user.id not in users):
        return False
    roles = set(_ids(rule.role_ids))
    return not (roles and (user is None or user.role_id not in roles))


def _server_tags(cfg: dict, user: User | None) -> list[str]:
    tags = list(cfg.get("tags") or [])
    if cfg.get("tag_requester"):
        mine = requester_tag(user)
        if mine and mine not in tags:
            tags.append(mine)
    return tags


def target(db: Session, req: MediaRequest) -> Target:
    """Where a movie or show request goes, by the rules."""
    service = config.SERVICE_OF[req.kind]
    user = db.get(User, req.user_id) if req.user_id else None
    rule = None
    found: dict | None = None
    looked = False
    picked = db.get(ArrServer, req.server_id) if req.server_picked and req.server_id else None
    for r in [] if picked is not None else rules(db):
        if not r.is_on:
            continue
        server = db.get(ArrServer, r.server_id)
        if server is None or server.service != service or bool(server.is_4k) != bool(req.is_4k):
            continue
        if not config.is_ready(config.server_config(server)):
            continue
        if _needs_facts(r) and not looked:
            found = facts(db, req.kind, req.tmdb_id, req.tvdb_id)
            looked = True
        if matches(r, found, user):
            rule = r
            break
    if rule is not None:
        cfg = config.server_config(db.get(ArrServer, rule.server_id))
        folder = rule.root_folder or cfg["root_folder"]
        profile = rule.quality_profile_id or cfg["quality_profile_id"]
        rule_folder, rule_profile = bool(rule.root_folder), bool(rule.quality_profile_id)
    else:
        cfg = config.for_request(db, req)
        folder, profile = cfg.get("root_folder"), cfg.get("quality_profile_id")
        rule_folder = rule_profile = False
    tags = _server_tags(cfg, user)
    if rule is not None:
        tags += [t for t in _codes(rule.tags) if t not in tags]
    return Target(
        cfg=cfg,
        root_folder=req.root_folder or folder,
        quality_profile_id=req.quality_profile_id or profile,
        tags=tags,
        rule={"id": rule.id, "name": rule.name} if rule is not None else None,
        picked_folder=bool(req.root_folder) or rule_folder,
        picked_profile=bool(req.quality_profile_id) or rule_profile,
        rule_folder=rule_folder,
        rule_profile=rule_profile,
        default_root_folder=folder,
        default_quality_profile_id=profile,
        series_type=rule.series_type if rule is not None and rule.series_type else None,
        found=found,
        looked=looked,
    )


def server_tags(cfg: dict) -> list[str]:
    """The tags a server adds to everything (watch along adds shows with
    nobody's request)."""
    return list(cfg.get("tags") or [])
