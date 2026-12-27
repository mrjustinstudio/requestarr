"""The public API description, docs/openapi.json, for the API Docs page on
requestarr.app.

Only what another app can call is in it: the routes an app key opens
(/api/service/*) and the health check. Every other route signs in as a
person (the website's cookie, the phone app's token), changes along with
the website and the phone app, and isn't listed.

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

SUMMARY = "Let other apps ask for games for the people on your Requestarr."

DESCRIPTION = """\
Requestarr lets people ask for movies, TV, books and games, and sends what an admin approves to
Radarr, Sonarr, Bindarr and Arcadarr.

This API is for other apps that make requests for people, like a game library site. An app can:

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

- A key opens only the routes listed here.
- Requests made through an app always wait for an admin to approve them in Requestarr, because
  whoever holds the key can name anyone.
- A person has to sign in to Requestarr once before an app can ask for them.
- Call the API from your server, not from a web page: Requestarr turns down `POST` and `DELETE`
  calls that a browser sends from another site.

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
    {
        "name": "system",
        "description": "The health check. No key needed.",
    },
]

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


def is_public(path: str) -> bool:
    return path.startswith(SERVICE_PREFIX) or path in OPEN_PATHS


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
    paths = {path: ops for path, ops in full.get("paths", {}).items() if is_public(path)}
    spec = full | {"paths": paths}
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
            name: scheme for name, scheme in components.get("securitySchemes", {}).items() if name in signs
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
