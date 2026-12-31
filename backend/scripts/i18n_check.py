"""Which words each server translation file (requestarr/locales/*.json)
is missing, and which it has that the code no longer uses.

    python scripts/i18n_check.py            # report every file
    python scripts/i18n_check.py --write es # write es.json: kept words,
                                            # plus the missing ones empty

Words left empty stay English until someone translates them.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from requestarr.services.words import LOCALES, keys_in_code  # noqa: E402


def empty(key: str):
    """A word still to translate: empty, plurals too (D:/Code/translator
    fills empty values, and an empty plural reads in English)."""
    return ""


def blank(value) -> bool:
    """Nothing translated yet: missing, empty, or a plural with no form
    filled in."""
    if isinstance(value, dict):
        return not any(value.values())
    return not value


def filled(value) -> bool:
    """Translated: a text, or a plural with every form filled in."""
    if isinstance(value, dict):
        return bool(value) and all(isinstance(v, str) and v for v in value.values())
    return bool(value)


def main(argv: list[str]) -> int:
    keys = keys_in_code()
    print(f"{len(keys)} words in the server's code.")
    if argv[:1] == ["--write"] and len(argv) == 2:
        path = LOCALES / f"{argv[1]}.json"
        old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        # A plural with no form filled in becomes "" too.
        new = {k: empty(k) if blank(old.get(k)) else old[k] for k in sorted(keys)}
        LOCALES.mkdir(exist_ok=True)
        path.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {path.name}: {sum(1 for v in new.values() if not filled(v))} still empty.")
        return 0
    for path in sorted(LOCALES.glob("*.json")):
        have = json.loads(path.read_text(encoding="utf-8"))
        missing = [k for k in keys if not filled(have.get(k))]
        stale = [k for k in have if k not in keys]
        print(f"{path.name}: {len(missing)} missing, {len(stale)} no longer used")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
