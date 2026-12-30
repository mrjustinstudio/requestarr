"""Docker's health check: asks this Requestarr's health route at its own
port and URL base, and exits 0 when it answers. Run as
`python -m requestarr.healthcheck`."""

import sys
import urllib.request

from .config import settings


def url() -> str:
    return f"http://127.0.0.1:{settings.port}{settings.url_base}/api/system/health"


def main() -> int:
    try:
        with urllib.request.urlopen(url(), timeout=4) as response:
            return 0 if response.status == 200 else 1
    except OSError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
