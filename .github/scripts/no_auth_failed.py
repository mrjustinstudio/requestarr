"""Fail when a Schemathesis log says "Authentication failed".

Schemathesis says that when routes answered only 401 or 403: they weren't
really tried, so the run proved nothing about them. schemathesis.toml's
missing_auth fail-on should already fail such a run; this is the second
check, on the words themselves (as in The Vault's quality.yml).

    python3 no_auth_failed.py schemathesis.log
"""

from __future__ import annotations

import re
import sys

COLOURS = re.compile(r"\x1b\[[0-9;]*m")


def main(path: str) -> int:
    with open(path, encoding="utf-8", errors="replace") as f:
        text = COLOURS.sub("", f.read())
    if "Authentication failed" in text:
        print(
            "::error::Schemathesis says sign-in failed: some routes answered only "
            "401/403, so they weren't really tried."
        )
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: no_auth_failed.py LOG", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
