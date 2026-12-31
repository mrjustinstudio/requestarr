"""Roles: what the profiles that aren't admins can do.

Every server starts with two, Request manager and User, which an admin can
change but not remove; an admin can add more (Family, Friends, Kids). A
role says which kinds its profiles can search for and ask for (the others
are hidden, not only refused), which approve themselves, its request
limits, and whether they approve others' requests, see everyone's, report
problems, ask for better copies, say what's no longer needed and use Watch
as you go. A profile's own limits and auto-approve pick win over its role's.
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import KINDS, KINDS_4K, RIGHTS, ROLE_ADMIN, ROLE_MANAGER, ROLE_USER, Role, User
from ..saving import clash_means
from . import eventlog
from .words import keep, tr, tr_n

log = logging.getLogger(__name__)

NAME_MAX = 40
WHAT = {
    "movie": "movies",
    "tv": "TV shows",
    "book": "books",
    "game": "games",
    "comic": "comics",
    "music": "music",
    "manga": "manga",
    "magazine": "magazines",
    "podcast": "podcasts",
    "youtube": "YouTube channels",
    "subtitles": "subtitles",
}


class RoleProblem(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class NotAllowed(Exception):
    """The profile's role doesn't allow it (403)."""


def starter(db: Session, key: str = ROLE_USER) -> Role:
    role = db.scalar(select(Role).where(Role.key == key))
    if role is None:  # only a database nobody upgraded
        raise RoleProblem(tr("The starting roles are missing."), 500)
    return role


def get(db: Session, role_id: int) -> Role:
    role = db.get(Role, role_id)
    if role is None:
        raise RoleProblem(tr("No such role."), 404)
    return role


def all_roles(db: Session) -> list[Role]:
    # The starting two first (Request manager, User), then the rest by name.
    rows = list(db.scalars(select(Role)))
    return sorted(rows, key=lambda r: (r.key is None, r.key != ROLE_MANAGER, r.name_key))


def counts(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(User.role_id, func.count(User.id)).where(User.role != ROLE_ADMIN).group_by(User.role_id)
    ).all()
    return {role_id: n for role_id, n in rows if role_id is not None}


def role_out(role: Role, profiles: int = 0) -> dict:
    return {
        "id": role.id,
        "name": role.name,
        # The two every server starts with: changed, never removed.
        "starter": role.key is not None,
        "key": role.key,
        "kinds": role.kind_list,
        "auto_kinds": role.auto_list,
        # Movies and TV whose 4K requests approve themselves.
        "auto_4k_kinds": role.auto_4k_list,
        "limits": {k: role.limit(k) for k in KINDS},
        **{name: bool(getattr(role, column)) for name, column in RIGHTS.items()},
        # Podcasts marked explicit are hidden (a limit, not a right).
        "hide_explicit": bool(role.hide_explicit_podcasts),
        "profiles": profiles,
    }


def givable(giver: User, role: Role) -> bool:
    """Admins give any role. Someone who manages profiles gives only roles
    that can't do anything theirs can't, so nobody hands out more than
    they have."""
    if giver.is_admin:
        return True
    mine = giver.rights
    return all(mine[name] or not getattr(role, column) for name, column in RIGHTS.items())


def listing(db: Session, giver: User | None = None) -> list[dict]:
    n = counts(db)
    return [
        role_out(r, n.get(r.id, 0)) | ({"givable": givable(giver, r)} if giver is not None else {})
        for r in all_roles(db)
    ]


def to_give(db: Session, legacy: str | None, role_id: int | None) -> Role | None:
    """The role ``give`` would give (None for admin)."""
    if legacy == ROLE_ADMIN:
        return None
    if role_id is not None:
        return get(db, role_id)
    return starter(db, ROLE_MANAGER if legacy == ROLE_MANAGER else ROLE_USER)


def _name(db: Session, name: str, role_id: int | None = None) -> tuple[str, str]:
    clean = " ".join((name or "").split())
    if not clean:
        raise RoleProblem(tr("Give the role a name."))
    if len(clean) > NAME_MAX:
        raise RoleProblem(tr("A role's name is at most {count} letters.", count=NAME_MAX))
    key = clean.lower()
    if key == ROLE_ADMIN:
        raise RoleProblem(tr("Admin is already a role: it can do everything."), 409)
    taken = db.scalar(select(Role).where(Role.name_key == key))
    if taken is not None and taken.id != role_id:
        raise RoleProblem(tr("There's a role called {name} already.", name=taken.name), 409)
    return clean, key


def _kinds(kinds) -> str:
    return ",".join(k for k in KINDS if k in set(kinds))


def apply(role: Role, changes: dict) -> None:
    """Set what ``changes`` holds (names as role_out gives them)."""
    if "kinds" in changes:
        role.kinds = _kinds(changes["kinds"])
    if "auto_kinds" in changes:
        role.auto_kinds = _kinds(changes["auto_kinds"])
    if "auto_4k_kinds" in changes:
        role.auto_4k_kinds = ",".join(k for k in KINDS_4K if k in set(changes["auto_4k_kinds"]))
    for kind, value in (changes.get("limits") or {}).items():
        if kind not in KINDS:
            raise RoleProblem(tr("Unknown kind {kind}.", kind=kind))
        setattr(role, f"limit_{kind}", value)
    for name, column in RIGHTS.items():
        if name in changes and changes[name] is not None:
            setattr(role, column, bool(changes[name]))
    if changes.get("hide_explicit") is not None:
        role.hide_explicit_podcasts = bool(changes["hide_explicit"])


def _taken_now(db: Session, clean: str) -> RoleProblem:
    """Another save took this name a moment ago (saving.clash_means): the
    same answer the check before saving gives."""
    taken = db.scalar(select(Role).where(Role.name_key == clean.lower()))
    return RoleProblem(tr("There's a role called {name} already.", name=taken.name if taken else clean), 409)


def create(db: Session, admin: User, name: str, changes: dict) -> dict:
    """A new role. It starts like the starting User role, so a new role is
    only what the admin changes on it."""
    clean, key = _name(db, name)
    base = starter(db)
    role = Role(
        name=clean,
        name_key=key,
        kinds=base.kinds,
        auto_kinds=base.auto_kinds,
        auto_4k_kinds=base.auto_4k_kinds,
    )
    for kind in KINDS:
        setattr(role, f"limit_{kind}", base.limit(kind))
    for column in RIGHTS.values():
        setattr(role, column, getattr(base, column))
    # Off for a new role, whatever the User role has; the admin turns it on.
    role.hide_explicit_podcasts = False
    apply(role, changes)
    with clash_means(db, lambda: _taken_now(db, clean)):
        db.add(role)
        eventlog.record(db, "role.add", by=admin, target=role.name)
        db.commit()
    log.info("Role %s (%s) made by user %s", role.id, role.name, admin.id)
    return role_out(role)


def update(db: Session, admin: User, role_id: int, changes: dict) -> dict:
    role = get(db, role_id)
    clean = role.name
    if changes.get("name") is not None:
        clean, key = _name(db, changes["name"], role.id)
        role.name, role.name_key = clean, key
    apply(role, changes)
    with clash_means(db, lambda: _taken_now(db, clean)):
        eventlog.record(db, "role.change", by=admin, target=role.name)
        db.commit()
    log.info("Role %s (%s) changed by user %s", role.id, role.name, admin.id)
    return role_out(role, counts(db).get(role.id, 0))


def delete(db: Session, admin: User, role_id: int) -> None:
    role = get(db, role_id)
    if role.key is not None:
        raise RoleProblem(
            tr("{name} is a starting role: change it, but it can't be removed.", name=role.name), 409
        )
    using = counts(db).get(role.id, 0)
    if using:
        raise RoleProblem(
            tr_n(
                using,
                "{n} user has the {name} role. Give them another role first.",
                "{n} users have the {name} role. Give them another role first.",
                name=role.name,
            ),
            409,
        )
    eventlog.record(db, "role.remove", by=admin, target=role.name)
    from . import routing

    routing.forget(db, role_id=role.id)
    db.delete(role)
    db.commit()
    log.info("Role %s (%s) removed by user %s", role_id, role.name, admin.id)


def give(db: Session, user: User, *, role_id: int | None = None, legacy: str | None = None) -> None:
    """Make ``user`` an admin (legacy "admin"), or give it a role: by id, or
    by the old names "manager" and "user"."""
    if legacy == ROLE_ADMIN:
        user.role = ROLE_ADMIN
        return
    if role_id is not None:
        role = get(db, role_id)
    else:
        role = starter(db, ROLE_MANAGER if legacy == ROLE_MANAGER else ROLE_USER)
    user.role = ROLE_USER
    user.role_ref = role
    user.role_id = role.id


def role_word(user: User) -> str:
    """The old role names, for older apps: admin, manager or user (a role
    that approves others' requests counts as manager)."""
    if user.is_admin:
        return ROLE_ADMIN
    return ROLE_MANAGER if user.can_manage else ROLE_USER


# --- what a profile can do ---------------------------------------------------------------


def kinds_for(db: Session, user: User) -> list[str]:
    """The kinds this profile sees: set up on the server, and allowed by its role."""
    from . import requesting

    allowed = set(user.kinds)
    return [k for k in requesting.ready_kinds(db) if k in allowed]


def kinds_4k_for(db: Session, user: User) -> list[str]:
    """The kinds this profile can ask for in 4K: its role lets it, and a 4K
    Radarr or Sonarr is connected."""
    from . import config

    if not user.can("four_k"):
        return []
    seen = set(kinds_for(db, user))
    return [k for k in KINDS_4K if k in seen and config.has_4k(db, config.SERVICE_OF[k])]


# "Your account can't ask for movies.": one sentence for each kind.
CANT_ASK = {
    "movie": keep("Your account can't ask for movies."),
    "tv": keep("Your account can't ask for TV shows."),
    "book": keep("Your account can't ask for books."),
    "game": keep("Your account can't ask for games."),
    "comic": keep("Your account can't ask for comics."),
    "music": keep("Your account can't ask for music."),
    "manga": keep("Your account can't ask for manga."),
    "magazine": keep("Your account can't ask for magazines."),
    "podcast": keep("Your account can't ask for podcasts."),
    "youtube": keep("Your account can't ask for YouTube channels."),
    "subtitles": keep("Your account can't ask for subtitles."),
}


def cant_ask(kind: str) -> str:
    """That sentence for ``kind``, in this request's language."""
    if kind in CANT_ASK:
        return tr(CANT_ASK[kind])
    return tr("Your account can't ask for {kind}.", kind=kind)


def check_kind(user: User, kind: str) -> None:
    if kind not in user.kinds:
        raise NotAllowed(cant_ask(kind))


def check(user: User, right: str) -> None:
    if not user.can(right):
        raise NotAllowed(tr(NOT_ALLOWED[right]))


# Put through tr() where they're sent.
NOT_ALLOWED = {
    "approve": keep("Only admins and request managers can do that."),
    "see_others": keep("Your account can see only its own requests."),
    "report": keep("Your account can't report problems. Ask an admin."),
    "better": keep("Your account can't ask for better copies. Ask an admin."),
    "free": keep("Your account can't say what's no longer needed. Ask an admin."),
    "along": keep("Your account can't use Watch as you go."),
    "four_k": keep("Your account can't ask for 4K. Ask an admin."),
}
