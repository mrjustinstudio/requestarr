"""Make the throwaway copy's two accounts and an app key through its own API,
the way a person would: the first admin on the setup route, then a plain
member the admin adds, then an app key the admin makes in Settings, Apps (for
the routes other apps call, /api/service/).

    python3 .github/scripts/ci_people.py
    python3 .github/scripts/ci_people.py --fresh-app-key

With --fresh-app-key, after a scan that tried every admin route (deleting
app keys too, so ci-app's may be gone, and making keys, up to the limit of
20), the admin removes every app key there is and makes a new ci-app one:
REQUESTARR_APP_KEY again, for the steps after.

Passwords are random for each run and never printed: GitHub hides them, the
cookies and the key in the log (::add-mask::) before they're written to
$GITHUB_ENV for later steps, as REQUESTARR_ADMIN_COOKIE,
REQUESTARR_MEMBER_COOKIE and REQUESTARR_APP_KEY. Only the Python standard
library, so nothing is installed.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import secrets
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("REQUESTARR_URL", "http://127.0.0.1:7979").rstrip("/")
COOKIE = "requestarr_session"


class Client:
    def __init__(self, signed_in: str | None = None) -> None:
        """``signed_in``: a sign-in cookie made earlier (REQUESTARR_ADMIN_COOKIE)."""
        self.signed_in = signed_in
        self.jar = http.cookiejar.CookieJar()
        self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def send(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | list]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.signed_in:
            req.add_header("Cookie", f"{COOKIE}={self.signed_in}")
        try:
            with self.http.open(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def must(self, method: str, path: str, body: dict | None = None) -> dict | list:
        status, out = self.send(method, path, body)
        if status not in (200, 201, 204):
            # The answer's words only: no request body, so no password, reaches the log.
            detail = out.get("detail") if isinstance(out, dict) else None
            sys.exit(f"{method} {path} answered {status}: {detail}")
        return out

    def cookie(self) -> str:
        for c in self.jar:
            if c.name == COOKIE:
                return c.value
        sys.exit("No sign-in cookie came back")


def password() -> str:
    value = "ci " + secrets.token_urlsafe(24)
    print(f"::add-mask::{value}")
    return value


def keep(made: dict[str, str]) -> None:
    """Hide each value in the log, then hand it to the later steps."""
    for value in made.values():
        print(f"::add-mask::{value}")
    with open(os.environ.get("GITHUB_ENV", os.devnull), "a", encoding="utf-8") as f:
        for name, value in made.items():
            f.write(f"{name}={value}\n")


def fresh_app_key() -> None:
    admin = Client(os.environ.get("REQUESTARR_ADMIN_COOKIE") or sys.exit("REQUESTARR_ADMIN_COOKIE isn't set"))
    keys = admin.must("GET", "/api/settings/apps")
    for row in keys:
        admin.must("DELETE", f"/api/settings/apps/{int(row['id'])}")
    app_key = admin.must("POST", "/api/settings/apps", {"name": "ci-app", "scope": "app"}).get("key")
    if not app_key:
        sys.exit("No app key came back")
    keep({"REQUESTARR_APP_KEY": app_key})
    print(f"Removed {len(keys)} app keys and made a new ci-app key")


def main() -> None:
    if sys.argv[1:] == ["--fresh-app-key"]:
        return fresh_app_key()
    if sys.argv[1:]:
        sys.exit("Usage: python3 ci_people.py [--fresh-app-key]")
    admin = Client()
    admin.must("POST", "/api/auth/setup", {"username": "ci-admin", "password": password()})
    member_pw = password()
    admin.must(
        "POST", "/api/users", {"username": "ci-member", "password": member_pw, "must_change_password": False}
    )
    member = Client()
    member.must("POST", "/api/auth/login", {"username": "ci-member", "password": member_pw})
    app_key = admin.must("POST", "/api/settings/apps", {"name": "ci-app", "scope": "app"}).get("key")
    if not app_key:
        sys.exit("No app key came back")

    keep(
        {
            "REQUESTARR_ADMIN_COOKIE": admin.cookie(),
            "REQUESTARR_MEMBER_COOKIE": member.cookie(),
            "REQUESTARR_APP_KEY": app_key,
        }
    )
    print("Made ci-admin, ci-member and the ci-app key")


if __name__ == "__main__":
    main()
