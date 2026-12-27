"""Requestarr: request movies, TV, books and games for your media server."""

from importlib.metadata import PackageNotFoundError, version

try:
    # The one place the version is set is backend/pyproject.toml.
    __version__ = version("requestarr")
except PackageNotFoundError:  # a source tree that was never installed
    __version__ = "0.0.0+unknown"
