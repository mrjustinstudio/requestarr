"""Pictures through Requestarr: the website shows a poster, cover, cast
photo or logo from another site as /api/covers?url=..., so the browser only
ever loads pictures from Requestarr (the pages' CSP says img-src 'self') and
those sites never see who looks at what.

Copied from Bindarr (services/cover_proxy.py at f9c2b68), with NAT64
addresses unwrapped as well. The address is written by someone else (TMDB,
MusicBrainz, Bindarr, a person), so Requestarr fetches only what a picture
can be:

1. An http(s) address on the usual ports (80 and 8080, 443 and 8443), with
   no name or password in it.
2. From a public address only. The name is looked up once; every address it
   points to must be on the public internet (no home network, no loopback,
   no link-local, no cloud metadata address; IPv4 inside IPv6, 6to4 and
   NAT64 included), and
   the connection goes to that checked address, so a second lookup can't
   swap it. `allow` names (host, port) pairs that may be private anyway.
3. Redirects are followed by hand, at most MAX_REDIRECTS, each checked the
   same way.
4. Nothing of Requestarr's goes along: a new client for each fetch, no cookies,
   no keys, only a User-Agent.
5. A picture, decided from its first bytes, not from its label: JPEG, PNG,
   WebP, GIF or AVIF. Never SVG (it can carry script).
6. At most MAX_BYTES, read in pieces and stopped as soon as it's over; the
   whole fetch, redirects included, within TOTAL_SECONDS; at most AT_ONCE
   fetches at a time; kept in memory (at most CACHE_BYTES) for a while.

It needs only httpx, so another app can take this file as it is.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from collections import OrderedDict
from collections.abc import Collection
from urllib.parse import urljoin, urlsplit

import httpx

from .. import __version__

MAX_BYTES = 10 * 1024 * 1024
TOTAL_SECONDS = 15.0
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# The Cover Art Archive sends a cover on through 2 (archive.org, then one of
# its picture servers); each one is checked like the first address.
MAX_REDIRECTS = 5
AT_ONCE = 6
PORTS = {"http": (80, 8080), "https": (443, 8443)}
CACHE_SECONDS = 6 * 3600
CACHE_BYTES = 64 * 1024 * 1024
# Wikimedia wants clients to say what they are and where to read about them.
USER_AGENT = f"Requestarr/{__version__} (https://requestarr.app)"
# IPv6 addresses that carry an IPv4 address in their last 32 bits, which
# Python counts as public: NAT64's well-known prefix (RFC 6052), the old
# IPv4-compatible form (::a.b.c.d) and IPv4-translated (::ffff:0:a.b.c.d,
# RFC 2765). The address inside is what's checked.
IPV4_INSIDE = [ipaddress.ip_network(n) for n in ("64:ff9b::/96", "::/96", "::ffff:0:0:0/96")]
# Site-local (fec0::/10): withdrawn, but a network may still use it inside.
SITE_LOCAL = ipaddress.ip_network("fec0::/10")


class CoverRefused(ValueError):
    """Not an address Requestarr fetches (a 400)."""


class CoverUnavailable(RuntimeError):
    """The site gave no picture (a 502)."""


def picture_kind(data: bytes) -> str | None:
    """The kind of picture `data` is, from its first bytes, or None."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis"):
        return "image/avif"
    return None


def check_url(url: str) -> tuple[str, str, int, str]:
    """(scheme, host, port, path and query) of an address Requestarr may fetch."""
    if len(url) > 2048:
        raise CoverRefused("too long")
    try:
        url = url.strip()
        # No control characters: httpx can't send them (a written-out %01 is
        # fine, it's sent as it is).
        if any(ch < " " or ch == "\x7f" for ch in url):
            raise ValueError("a control character")
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise CoverRefused("not a web address") from e
    scheme = parts.scheme.lower()
    if scheme not in PORTS or not parts.hostname:
        raise CoverRefused("not http or https")
    if parts.username is not None or parts.password is not None:
        raise CoverRefused("name or password in the address")
    port = port or PORTS[scheme][0]
    if port not in PORTS[scheme]:
        raise CoverRefused("not a usual web port")
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return scheme, _ascii_host(parts.hostname.lower().rstrip(".")), port, path


def _ascii_host(host: str) -> str:
    """`host` as the Host header and TLS need it: a name with letters beyond
    ASCII (bücher.example) in its ASCII form (xn--bcher-kva.example), by the
    same rules as httpx and browsers (IDNA 2008: straße.de stays itself,
    xn--strae-oqa.de, not strasse.de). Refused if it can't be one."""
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    try:
        ascii_host = httpx.URL(f"http://{host}/").raw_host.decode("ascii")
    except (httpx.InvalidURL, UnicodeError) as e:
        raise CoverRefused("not a web address") from e
    if len(ascii_host) > 253 or not all(0 < len(label) <= 63 for label in ascii_host.split(".")):
        raise CoverRefused("not a web address")
    return ascii_host


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour
        if inner is None and any(ip in n for n in IPV4_INSIDE):
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return _is_public(inner)
        if ip.teredo or ip in SITE_LOCAL:
            return False
    return ip.is_global and not ip.is_multicast


def checked_address(host: str, port: int, allow: Collection[tuple[str, int]] = ()) -> str:
    """The one address to connect to for `host`, looked up once. Every address
    the name points to must be public, unless (host, port) is in `allow`."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise CoverUnavailable("the name doesn't resolve") from e
    ips = []
    for info in infos:
        ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        if not _is_public(ip) and (host, port) not in allow:
            raise CoverRefused("not a public address")
        ips.append(ip)
    if not ips:
        raise CoverUnavailable("the name doesn't resolve")
    return str(ips[0])


# ---- the cache, in memory -----------------------------------------------------

_cache: OrderedDict[str, tuple[float, str, bytes]] = OrderedDict()
_cache_size = 0
_at_once: asyncio.Semaphore | None = None
_at_once_loop: asyncio.AbstractEventLoop | None = None


def _cached(url: str) -> tuple[str, bytes] | None:
    hit = _cache.get(url)
    if hit is None:
        return None
    if time.monotonic() - hit[0] > CACHE_SECONDS:
        _forget(url)
        return None
    _cache.move_to_end(url)
    return hit[1], hit[2]


def _forget(url: str) -> None:
    global _cache_size
    old = _cache.pop(url, None)
    if old is not None:
        _cache_size -= len(old[2])


def _keep(url: str, kind: str, data: bytes) -> None:
    global _cache_size
    if len(data) > CACHE_BYTES // 8:
        return
    _forget(url)
    _cache[url] = (time.monotonic(), kind, data)
    _cache_size += len(data)
    while _cache_size > CACHE_BYTES and _cache:
        _forget(next(iter(_cache)))


def clear_cache() -> None:
    global _cache_size
    _cache.clear()
    _cache_size = 0


def _semaphore() -> asyncio.Semaphore:
    global _at_once, _at_once_loop
    loop = asyncio.get_running_loop()
    if _at_once is None or _at_once_loop is not loop:
        _at_once, _at_once_loop = asyncio.Semaphore(AT_ONCE), loop
    return _at_once


# ---- fetching -------------------------------------------------------------------


async def _get_once(client: httpx.AsyncClient, url: str, allow) -> httpx.Response:
    scheme, host, port, path = check_url(url)
    ip = await asyncio.to_thread(checked_address, host, port, allow)
    netloc = f"[{ip}]" if ":" in ip else ip
    request = client.build_request(
        "GET",
        f"{scheme}://{netloc}:{port}{path}",
        headers={
            "Host": host if port == PORTS[scheme][0] else f"{host}:{port}",
            "Accept": "image/*",
            "Accept-Encoding": "identity",
        },
        # The site's certificate is checked against its own name, not the address.
        extensions={"sni_hostname": host} if scheme == "https" else {},
    )
    return await client.send(request, stream=True)


async def _fetch(url: str, allow) -> tuple[str, bytes]:
    async with httpx.AsyncClient(
        timeout=TIMEOUT, follow_redirects=False, trust_env=False, headers={"User-Agent": USER_AGENT}
    ) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            try:
                r = await _get_once(client, current, allow)
            except (httpx.HTTPError, httpx.InvalidURL) as e:
                # InvalidURL isn't an HTTPError: an address httpx can't write.
                raise CoverUnavailable("no answer") from e
            try:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    current = urljoin(current, r.headers["location"])
                    continue
                if r.status_code != 200:
                    raise CoverUnavailable(f"answered {r.status_code}")
                try:
                    if int(r.headers.get("content-length") or 0) > MAX_BYTES:
                        raise CoverUnavailable("too big")
                except ValueError:
                    pass
                data = bytearray()
                try:
                    async for chunk in r.aiter_bytes():
                        data += chunk
                        if len(data) > MAX_BYTES:
                            raise CoverUnavailable("too big")
                except httpx.HTTPError as e:
                    raise CoverUnavailable("no answer") from e
            finally:
                await r.aclose()
            kind = picture_kind(bytes(data[:16]))
            if kind is None:
                raise CoverUnavailable("not a picture")
            return kind, bytes(data)
    raise CoverUnavailable("too many redirects")


async def fetch(url: str, *, allow: Collection[tuple[str, int]] = ()) -> tuple[str, bytes]:
    """(kind, bytes) of the picture at `url`, from the cache when it's there."""
    hit = _cached(url)
    if hit is not None:
        return hit
    check_url(url)
    async with _semaphore():
        try:
            kind, data = await asyncio.wait_for(_fetch(url, allow), TOTAL_SECONDS)
        except TimeoutError as e:
            raise CoverUnavailable("too slow") from e
    _keep(url, kind, data)
    return kind, data
