"""Outbound URL checks shared by every client that calls ``urllib.request.urlopen``.

``urlopen`` follows whatever scheme it is given, including ``file://`` (reads a local
file) and ``ftp://``. Every outbound endpoint here is configuration (a model host, a
federation peer, an alert webhook), so a scheme other than http or https is a
misconfiguration or an attempt to read local files, and is refused before any request.
"""

from __future__ import annotations

from urllib.parse import urlsplit

__stability__ = "beta"

ALLOWED_SCHEMES = ("http", "https")


def require_http_url(url: str, what: str = "URL") -> str:
    """Return ``url`` unchanged if it is an http(s) URL with a host; raise ValueError otherwise."""
    if not isinstance(url, str):
        raise ValueError(f"{what} must be a string, got {type(url).__name__}")
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError(f"{what} must use http or https, got {parts.scheme or 'no scheme'!r}: {url!r}")
    if not parts.hostname:
        raise ValueError(f"{what} has no host: {url!r}")
    return url
