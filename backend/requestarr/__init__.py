"""Requestarr: request movies, TV, books and games for your media server."""

import re as _re
from importlib.metadata import PackageNotFoundError, version

# pip writes a version like 0.10.0-beta.1 as 0.10.0b1. Requestarr gives it
# back in the tag's form, so the sidebar, the API and the update check (which
# compares it with GitHub's release tags) all say 0.10.0-beta.1.
_PRE = {"a": "alpha", "b": "beta", "rc": "rc"}


def _tag_form(number: str) -> str:
    m = _re.fullmatch(r"(\d+\.\d+\.\d+)(a|b|rc)(\d+)", number)
    return f"{m[1]}-{_PRE[m[2]]}.{m[3]}" if m else number


try:
    # The one place the version is set is backend/pyproject.toml.
    __version__ = _tag_form(version("requestarr"))
except PackageNotFoundError:  # a source tree that was never installed
    __version__ = "0.0.0+unknown"
