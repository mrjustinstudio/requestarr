"""Who each API route answers, checked on the running copy
(.github/workflows/quality.yml), from the full API description that
start_copy.sh wrote (full_openapi.py marks each route by its own guards).

1. Signed out, every route marked `x-signed-in` answers 401, and so does
   every /api/service route asked without its app key. A route with no mark
   must be one of the known open ones (OPEN), and every route under
   /api/settings, /api/users, /api/roles and /api/system must be marked for
   admins, so a guard dropped by mistake fails here.
2. As the plain member ci-member, every route marked `x-admin-only` answers
   403, and every other signed-in GET answers neither 401 nor 403.
3. Nothing answers 500 or above, apart from 503: Requestarr's planned answer
   when the app a page needs (Sonarr, Bindarr...) isn't connected yet, and
   nothing is connected in the throwaway copy.

Path parts become "1" and bodies "{}": a guard answers before the values are
looked at, so that's enough to see it. Needs REQUESTARR_URL, FULL_OPENAPI and
REQUESTARR_MEMBER_COOKIE (start_copy.sh sets them). Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

BASE = os.environ["REQUESTARR_URL"].rstrip("/")
METHODS = ("get", "post", "put", "patch", "delete")
NOT_CONNECTED = 503
# Signed-in routes that end the member's own sign-in when asked: left to last
# would still end it, so they're asked signed out only.
ENDS_SIGN_IN = {
    ("post", "/api/auth/logout"),
    ("post", "/api/auth/logout-everywhere"),
    ("post", "/api/account/delete"),
}
# The only routes with no sign-in guard. Any other unmarked route fails, so a
# guard dropped by mistake shows up here and isn't simply left unchecked.
# The /api/service ones check an app key themselves: asked without one, they
# must say 401 too.
OPEN = {
    ("get", "/api/auth/status"),
    ("post", "/api/auth/setup"),
    ("post", "/api/auth/login"),
    ("post", "/api/auth/logout"),
    ("post", "/api/auth/plex/start"),
    ("post", "/api/auth/plex/check"),
    ("post", "/api/auth/media/{kind}"),
    ("get", "/api/system/health"),
    ("get", "/api/service/ping"),
    ("get", "/api/service/requests"),
    ("post", "/api/service/requests"),
    ("delete", "/api/service/requests/{request_id}"),
}
# Every route under these is for admins (or a role given that right), apart
# from the two below: health, and the badge on the System link.
ADMIN_AREAS = ("/api/settings", "/api/users", "/api/roles", "/api/system")
FOR_EVERYONE = {("get", "/api/system/health"), ("get", "/api/system/status")}


def call(method: str, path: str, cookie: str | None = None) -> int:
    data = b"{}" if method != "get" else None
    req = urllib.request.Request(BASE + path, data=data, method=method.upper())
    req.add_header("Content-Type", "application/json")
    if cookie:
        req.add_header("Cookie", f"requestarr_session={cookie}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def main() -> int:
    member = os.environ["REQUESTARR_MEMBER_COOKIE"]
    with open(os.environ["FULL_OPENAPI"], encoding="utf-8") as f:
        spec = json.load(f)
    problems: list[str] = []

    ops = [
        (method, path, op)
        for path, item in sorted(spec["paths"].items())
        for method, op in item.items()
        if method in METHODS
    ]
    guarded = [o for o in ops if o[2].get("x-signed-in")]
    admin_only = [o for o in ops if o[2].get("x-admin-only")]
    print(f"{len(ops)} routes: {len(guarded)} need sign-in, {len(admin_only)} only for admins and roles")
    if len(guarded) < 100 or len(admin_only) < 50:
        problems.append("The description marks too few guarded routes: the marks are missing")

    for method, path, op in ops:
        url = re.sub(r"\{[^}]+\}", "1", path)
        where = f"{method.upper()} {path}"
        if not op.get("x-signed-in") and (method, path) not in OPEN:
            problems.append(f"{where} has no sign-in guard and isn't one of the open routes")
        if path.startswith(ADMIN_AREAS) and not op.get("x-admin-only") and (method, path) not in FOR_EVERYONE:
            problems.append(f"{where} isn't marked for admins only")
        status = call(method, url)
        if (op.get("x-signed-in") or path.startswith("/api/service/")) and status != 401:
            problems.append(f"{where} answered {status} signed out, not 401")
        elif status >= 500:
            problems.append(f"{where} answered {status} signed out")
        if (method, path) in ENDS_SIGN_IN:
            continue
        if op.get("x-admin-only"):
            status = call(method, url, member)
            if status != 403:
                problems.append(f"{where} answered {status} to a member, not 403")
        elif method == "get" and op.get("x-signed-in"):
            status = call(method, url, member)
            if status in (401, 403) or (status >= 500 and status != NOT_CONNECTED):
                problems.append(f"{where} answered {status} to a member")

    for p in problems:
        print(f"::error::{p}")
    print("All guards answered as they should" if not problems else f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
