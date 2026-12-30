"""The hash a page's own <style> block is let in by, so no page's policy needs
'unsafe-inline' (which would let in any style="..." written into a page,
the website's own or one slipped in)."""

from __future__ import annotations

import base64
import hashlib


def style_hash(css: str) -> str:
    """The CSP source for exactly this text between <style> and </style>."""
    digest = hashlib.sha256(css.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode('ascii')}'"
