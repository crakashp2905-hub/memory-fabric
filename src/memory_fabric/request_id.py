"""Request IDs for every HTTP surface: accept a sane caller value, otherwise mint one.

A request ID lets an operator tie a client's report ("it failed at 14:02") to
one server-side request, and lets a caller correlate retries. It is echoed in
the `X-Request-Id` response header on every response, success or error. It
carries no memory content, identity or secret, and is never trusted for
anything: a caller-supplied value is only echoed back after it is checked to
be short and made of safe characters, so it cannot inject header lines or
flood logs.
"""

from __future__ import annotations

__stability__ = "beta"

import re
import secrets

HEADER = "X-Request-Id"
MAX_LENGTH = 64
_SAFE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def new_request_id() -> str:
    return "req_" + secrets.token_hex(10)


def request_id_from(supplied: str | None) -> str:
    """The caller's ID if it is short and plain, else a fresh one."""
    if supplied is not None and _SAFE.match(supplied):
        return supplied
    return new_request_id()
