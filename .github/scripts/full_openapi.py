"""Print Requestarr's full API description, every route marked by who may use
it, for the quality checks (start_copy.sh runs it inside the throwaway copy).

The app serves no API description of its own (docs/openapi.json is only the
public app-key API), so this builds one from the app itself:

- `x-signed-in`: the route needs a signed-in person (or a key): 401 without.
- `x-admin-only`: a plain member is turned away with 403: the route needs an
  admin, a request manager, or a role's right (problems, users, settings).

The marks come from each route's own guards (requestarr.auth), so a new route
is marked by what it really asks for. Run with REQUESTARR_DATA_DIR set to an
empty folder: making the app object never starts it.

    REQUESTARR_DATA_DIR=/tmp/spec python full_openapi.py > full-openapi.json
"""

from __future__ import annotations

import json
import sys

from fastapi.routing import iter_route_contexts

from requestarr import auth
from requestarr.main import create_app

SIGNED_IN = {auth.signed_in_user}
ADMIN = {auth.require_admin, auth.require_manager, auth.require_signed_in_admin}


def guards(dependant) -> set:
    """Every function the route depends on, all the way down."""
    found, todo = set(), [dependant]
    while todo:
        d = todo.pop()
        if d.call is not None:
            found.add(d.call)
        todo.extend(d.dependencies)
    return found


def admin_only(calls: set) -> bool:
    # A role's right: auth._needs makes one `check` for each.
    return bool(calls & ADMIN) or any(
        getattr(c, "__qualname__", "") == "_needs.<locals>.check" for c in calls
    )


def main() -> int:
    app = create_app()
    spec = app.openapi()
    marked = 0
    for ctx in iter_route_contexts(app.routes):
        route = getattr(ctx, "original_route", None)
        dependant = getattr(route, "dependant", None)
        if dependant is None or ctx.path not in spec["paths"]:
            continue
        calls = guards(dependant)
        for method in ctx.methods or ():
            op = spec["paths"][ctx.path].get(method.lower())
            if op is None:
                continue
            if calls & SIGNED_IN:
                op["x-signed-in"] = True
                marked += 1
            if admin_only(calls):
                op["x-admin-only"] = True
    if marked < 100:
        print(f"Only {marked} routes marked as needing sign-in: the marks are missing", file=sys.stderr)
        return 1
    json.dump(spec, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
