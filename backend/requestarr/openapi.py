"""The public API description, docs/openapi.json, for the API Docs page on
requestarr.app.

What's in it:
- the routes an app key opens (/api/service/*), for apps that ask for
  people;
- the admin routes kept steady for scripts and dashboards (ADMIN_DOCS),
  opened by an admin key;
- the health check.

An admin key opens every other admin route too, but those change along with
the website and the phone app and aren't listed.

The server itself still doesn't serve a description (see main.py).
scripts/export_openapi.py writes the file, and tests/test_openapi.py fails
when it's out of date.
"""

from __future__ import annotations

import json

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from . import __version__

SERVICE_PREFIX = "/api/service/"
OPEN_PATHS = frozenset({"/api/system/health"})

# The admin routes listed for scripts and dashboards: (method, path) to
# (operationId, summary, description).
ADMIN_DOCS: dict[tuple[str, str], tuple[str, str, str]] = {
    ("get", "/api/requests"): (
        "listRequests", "List requests",
        "Everyone's requests, newest first. `status` narrows it to one status (pending, approved, downloading, "
        "available, declined, failed, removed), `kind` to one kind (movie, tv, book, game, comic, music, "
        "manga, magazine, podcast, youtube, subtitles); `limit` is 100 unless given (500 at most).",
    ),
    ("get", "/api/requests/{request_id}"): ("getRequest", "One request", "A request and where it stands."),
    ("post", "/api/requests/{request_id}/approve"): (
        "approveRequest", "Approve a request",
        "Approves a waiting request and sends it to Radarr, Sonarr, Bindarr or Arcadarr. The person hears "
        "about it as usual. A YouTube channel is sent nowhere: someone adds it by hand.",
    ),
    ("post", "/api/requests/{request_id}/decline"): (
        "declineRequest", "Decline a request",
        "Declines a waiting request. `reason`, if given, is shown to the person who asked.",
    ),
    ("get", "/api/problems"): (
        "listProblems", "List problem reports",
        "Everyone's problem reports, newest first. `status` is open, waiting or closed.",
    ),
    ("get", "/api/users"): ("listUsers", "List users", "Every user: name, role, whether they're on."),
    ("get", "/api/system/info"): (
        "systemInfo", "Status",
        "The version, the database's schema version and size, free disk space, the last backup, the health "
        "checks (`checks`: each with `ok`, `detail` and `fix`), the tasks (when each last ran and runs next), "
        "`about` (when it started, what it runs on, the data folder) and whether a newer Requestarr is out.",
    ),
    ("get", "/api/system/badge"): (
        "systemBadge", "What needs a look",
        "The count on the website's System link: `problems` (failed health checks), `update` (a newer "
        "Requestarr is out) and `count`, the two together.",
    ),
    ("get", "/api/system/updates"): (
        "listUpdates", "Every version",
        "Every full Requestarr release from GitHub, newest first, with its notes (Markdown), `running` for "
        "the one this server runs and `newer` for ones after it. A server on a test version (a beta) also "
        "gets the test versions, marked `prerelease`. Empty while looking for new versions is off.",
    ),
    ("get", "/api/system/events"): (
        "listEvents", "Events",
        "What admins (and Requestarr itself) did, newest first, kept 90 days: `at`, `who` (null for a "
        "deleted user or Requestarr itself), `action` (a code such as `user.add`) and `target` (what it "
        "was done to). `before` is the last `id` of the page before; `area` keeps one kind (`user`, "
        "`backup`, …); `more` says there are older ones.",
    ),
    ("post", "/api/system/jobs/{key}/run"): (
        "runJob", "Run a task now",
        "Starts one of the tasks listed in System, Tasks at once (`key` from its list). 409 when it's "
        "running already.",
    ),
    ("get", "/api/settings/backups"): ("listBackups", "List backups", "Every backup, newest first, and the daily backup's settings."),
    ("post", "/api/settings/backups"): (
        "makeBackup", "Back up now",
        "Makes a backup of the database and profile photos, and answers with its details.",
    ),
    ("get", "/api/settings/backups/{name}"): (
        "downloadBackup", "Download a backup",
        "The backup file itself (a zip). It holds every key and password hash: keep it private.",
    ),
}  # fmt: skip

ADMIN_KEY = {
    "type": "apiKey",
    "in": "header",
    "name": "X-Api-Key",
    "description": (
        'An admin key, made by an admin in Requestarr\'s Settings, under Apps (pick "Admin key"). It starts '
        "with rqa_, is shown only once, and acts as the admin who made it."
    ),
}

SUMMARY = "Let other apps ask for games for people, and scripts and dashboards look after your Requestarr."

DESCRIPTION = """\
Requestarr lets people ask for movies, TV, books and games, and sends what an admin approves to
Radarr, Sonarr, Bindarr and Arcadarr.

This API is for two kinds of callers:

- **Apps that make requests for people**, like a game library site, with an app key.
- **Scripts and dashboards**, like an uptime board or a nightly copy of the backups, with an admin key.

## Apps that ask for people

An app can:

- check its key and a person's user name,
- ask for a game from Arcadarr's list for that person,
- list that person's game requests and see where each one stands,
- take back a request that is still waiting for approval.

## Signing calls

1. An admin makes a key for the app in Requestarr: Settings, Apps. Type the app's name and press
   Make a key. The key starts with `rqa_` and is shown only once.
2. Send the key on every call, in the `X-Api-Key` header.
3. Say whose request it is in the `X-Requestarr-User` header: that person's Requestarr user
   name, in any case. The request then counts as theirs, with their request limits and their
   alerts.

Good to know:

- An app key opens only the `/api/service` routes.
- Requests made through an app always wait for an admin to approve them in Requestarr, because
  whoever holds the key can name anyone.
- A person has to sign in to Requestarr once before an app can ask for them.
- Call the API from your server, not from a web page: Requestarr turns down `POST` and `DELETE`
  calls that a browser sends from another site.

## Scripts and dashboards

1. An admin makes a key in Requestarr: Settings, Apps. Type a name, pick **Admin key** and press
   Make a key. The key starts with `rqa_` and is shown only once.
2. Send it on every call, in the `X-Api-Key` header. No `X-Requestarr-User`: an admin key acts
   as the admin who made it.

Good to know:

- An admin key can do what its admin can, except make or delete keys and restore a backup:
  those need the admin signed in.
- It stops working when its admin is turned off or stops being an admin, and goes when they're
  deleted.
- The admin routes listed here stay steady between versions. An admin key opens the other
  admin routes too, but those change with the website and aren't promised.
- Keep it as safe as a password: whoever holds it is an admin.

## Errors

Errors come back as JSON with a `detail` message written for people, ready to show as it is:

```json
{"detail": "That app key isn't right. An admin makes one in Requestarr's Settings, under Apps."}
```
"""

TAGS = [
    {
        "name": "service",
        "description": "Routes for other apps. Each call sends an app key (`X-Api-Key`).",
    },
    {"name": "requests", "description": "Requests, for admin keys."},
    {"name": "problems", "description": "Problem reports, for admin keys."},
    {"name": "users", "description": "Users, for admin keys."},
    {"name": "backups", "description": "Backups, for admin keys."},
    {
        "name": "system",
        "description": "The health check (no key needed), and Status for admin keys.",
    },
]

ADMIN_ERRORS = {
    "401": {"description": "No key, or not a working admin key."},
    "403": {"description": "An admin key can't do this one."},
}

SERVERS = [
    {
        "url": "{address}",
        "description": "Your Requestarr",
        "variables": {
            "address": {
                "default": "http://localhost:7979",
                "description": "Your Requestarr's address, without /api at the end.",
            }
        },
    }
]


def is_public(path: str, method: str = "get") -> bool:
    return path.startswith(SERVICE_PREFIX) or path in OPEN_PATHS or (method, path) in ADMIN_DOCS


def _admin_operation(op: dict, docs: tuple[str, str, str]) -> dict:
    op_id, summary, description = docs
    return op | {
        "operationId": op_id,
        "summary": summary,
        "description": description,
        "security": [{"AdminKey": []}],
        "responses": op.get("responses", {}) | ADMIN_ERRORS,
    }


def build_spec(app: FastAPI | None = None) -> dict:
    """The OpenAPI description of the public routes.

    FastAPI describes every route first (routers stay nested inside
    app.routes, so they can't be picked beforehand); then only the public
    paths are kept, with the schemas and sign-in methods they use."""
    if app is None:
        from .main import create_app

        app = create_app()
    full = get_openapi(
        title="Requestarr API",
        version=__version__,
        summary=SUMMARY,
        description=DESCRIPTION,
        routes=app.routes,
        tags=TAGS,
        servers=SERVERS,
    )
    paths: dict = {}
    for path, ops in full.get("paths", {}).items():
        kept_ops = {}
        for method, op in ops.items():
            if not is_public(path, method):
                continue
            docs = ADMIN_DOCS.get((method, path))
            kept_ops[method] = _admin_operation(op, docs) if docs else op
        if kept_ops:
            paths[path] = kept_ops
    used_tags = {tag for ops in paths.values() for op in ops.values() for tag in op.get("tags", [])}
    spec = full | {"paths": paths, "tags": [t for t in TAGS if t["name"] in used_tags]}
    components = full.get("components", {})
    schemas = components.get("schemas", {})
    used = _schema_refs(paths)
    todo = list(used)
    while todo:
        for name in _schema_refs(schemas.get(todo.pop(), {})) - used:
            used.add(name)
            todo.append(name)
    signs = {
        name
        for ops in paths.values()
        for op in ops.values()
        for need in op.get("security", [])
        for name in need
    }
    kept = {
        "schemas": {name: schema for name, schema in schemas.items() if name in used},
        "securitySchemes": {
            name: scheme
            for name, scheme in (components.get("securitySchemes", {}) | {"AdminKey": ADMIN_KEY}).items()
            if name in signs
        },
    }
    spec["components"] = {key: value for key, value in kept.items() if value}
    return spec


def _schema_refs(node: object) -> set[str]:
    """The names of the component schemas that ``node`` points to."""
    found: set[str] = set()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            found.add(ref.rsplit("/", 1)[1])
        for value in node.values():
            found |= _schema_refs(value)
    elif isinstance(node, list):
        for value in node:
            found |= _schema_refs(value)
    return found


def dump(spec: dict) -> str:
    """The file's text: two-space indents, one key per line, a newline at
    the end."""
    return json.dumps(spec, indent=2, ensure_ascii=False) + "\n"
