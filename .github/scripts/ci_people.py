"""Make the throwaway copy's two accounts and an app key through its own API,
the way a person would: the first admin on the setup route, then a plain
member the admin adds, then an app key the admin makes in Settings, Apps (for
the routes other apps call, /api/service/).

    python3 .github/scripts/ci_people.py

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
    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def send(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        try:
            with self.http.open(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def must(self, method: str, path: str, body: dict | None = None) -> dict:
        status, out = self.send(method, path, body)
        if status not in (200, 201):
            # The answer's words only: no request body, so no password, reaches the log.
            sys.exit(f"{method} {path} answered {status}: {out.get('detail')}")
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


def main() -> None:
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

    made = {
        "REQUESTARR_ADMIN_COOKIE": admin.cookie(),
        "REQUESTARR_MEMBER_COOKIE": member.cookie(),
        "REQUESTARR_APP_KEY": app_key,
    }
    for value in made.values():
        print(f"::add-mask::{value}")
    with open(os.environ.get("GITHUB_ENV", os.devnull), "a", encoding="utf-8") as f:
        for name, value in made.items():
            f.write(f"{name}={value}\n")
    print("Made ci-admin, ci-member and the ci-app key")


if __name__ == "__main__":
    main()
