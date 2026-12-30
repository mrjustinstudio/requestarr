"""After a scan (quality.yml): is the copy still up, and still signed in as
the admin the scan used?

A scan that stopped the copy (Restart, which Docker's restart policy brings
back) or ended the admin's sign-in would otherwise pass while every later
answer was an error or a 401, so little was really scanned.

    python3 still_admin.py <scan's name> [--warn] [--app-key]

Waits up to 90 seconds for the copy to answer. Down: always a failure.
Signed out or no longer an admin: a failure, or with --warn a warning in
the log and the job's summary (ZAP's crawler clicks Sign out, and its
packaged scan has no way to keep it off one button yet; see quality.yml).
With --app-key, the ci-app key (REQUESTARR_APP_KEY) must still be taken
too, so a scan of the routes other apps call didn't just get 401s.
Needs REQUESTARR_URL and REQUESTARR_ADMIN_COOKIE. Standard library only.
"""

# ruff: noqa: T201 -- a CI script: it prints what it found.
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ["REQUESTARR_URL"].rstrip("/")


def ask(path: str, cookie: str | None = None, key: str | None = None):
    req = urllib.request.Request(BASE + path)
    if cookie:
        req.add_header("Cookie", f"requestarr_session={cookie}")
    if key:
        req.add_header("X-Api-Key", key)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def main() -> int:
    scan = sys.argv[1]
    warn = "--warn" in sys.argv[2:]
    for _ in range(90):
        try:
            ask("/api/system/health")
            break
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(1)
    else:
        print(f"::error::After {scan}, the copy no longer answers")
        return 1

    if "--app-key" in sys.argv[2:]:
        try:
            ok = ask("/api/service/ping", key=os.environ["REQUESTARR_APP_KEY"]).get("ok")
        except urllib.error.HTTPError as e:
            ok = f"answered {e.code}"
        if ok is not True:
            print(f"::error::After {scan}, the ci-app key no longer works ({ok})")
            return 1
        print(f"After {scan}: the ci-app key still works")

    user = ask("/api/auth/status", os.environ["REQUESTARR_ADMIN_COOKIE"]).get("user")
    if user and user.get("role") == "admin":
        print(f"After {scan}: the copy is up and still signed in as the admin")
        return 0
    what = "signed out" if not user else f"no longer an admin ({user.get('role')})"
    note = f"{scan} ended {what} partway, so what came after was scanned without the admin's pages"
    if not warn:
        print(f"::error::{note}")
        return 1
    print(f"::warning::{note}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"**Note:** {note}.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
