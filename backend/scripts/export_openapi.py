"""Write docs/openapi.json, the public API description that the API Docs page
on requestarr.app shows (see requestarr/openapi.py for what's in it).

Run it from backend/ after changing a public route or the version:

    python scripts/export_openapi.py

tests/test_openapi.py fails until the file matches the code again.
"""

import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
OUT = BACKEND.parent / "docs" / "openapi.json"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="requestarr-openapi-") as data:
        # Loading the app opens a data folder: a throwaway one, not a real
        # install's.
        os.environ["REQUESTARR_DATA_DIR"] = data
        sys.path.insert(0, str(BACKEND))
        from requestarr.openapi import build_spec, dump

        text = dump(build_spec())
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
