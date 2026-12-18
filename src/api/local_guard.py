"""
Host and Origin validation for an unauthenticated local server.

A local Pearl has no login. Any process that can reach the port is
trusted, which is only sound if "can reach the port" means "is on this
machine and is the user's own software". A web page open in the user's
browser breaks that assumption in two ways:

* **Cross-site requests.** Any page can make the browser POST to
  ``http://localhost:7474``. The page cannot read the response, but
  endpoints that take no body (approve, reject, cancel) need none.
  Approving a patch the user has not reviewed defeats Pearl's one
  guarantee.
* **DNS rebinding.** A page on ``evil.example`` re-points that name at
  127.0.0.1. The browser now treats Pearl as same-origin with the page,
  so the page may read every response and send any request, including
  ``POST /api/workspace`` with ``{"path": "/"}``.

Both leave a trace the server can see. A rebound request carries the
attacker's name in ``Host``; a cross-site request carries a foreign
``Origin``. This module refuses them.

It does nothing when tokens are configured or the instance is declared
public. A bearer token is not sent automatically by a browser, so those
attacks do not apply, and a hosted deployment is reached by its own
hostname, which this allowlist would wrongly refuse.
"""

from __future__ import annotations

import json
import os
import re

from src.api.tenancy import auth_required, public_mode

#: Names a browser uses to reach a server bound to the loopback address.
LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "[::1]"})

#: Methods that must not change state, so a foreign Origin is harmless.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# A Host header is a hostname or IP literal and an optional port, nothing
# else. Parsing it strictly means "evil.example@localhost" or a path
# smuggled into the header is refused rather than interpreted.
_HOST_RE = re.compile(
    r"^(?P<name>\[[0-9a-f:.]+\]|[a-z0-9]([a-z0-9.-]*[a-z0-9])?)(:(?P<port>\d{1,5}))?$",
    re.IGNORECASE,
)

_MAX_ECHO = 80


def extra_allowed_hostnames() -> frozenset[str]:
    """Hostnames the operator added with ``PEARL_ALLOWED_HOSTS`` (comma separated)."""
    raw = os.getenv("PEARL_ALLOWED_HOSTS", "")
    return frozenset(part.strip().lower() for part in raw.split(",") if part.strip())


def guard_active() -> bool:
    """Whether requests are validated: only for an open, non-public instance."""
    return not auth_required() and not public_mode()


def refusal_reason(
    method: str,
    host: str | None,
    origin: str | None,
    extra_hosts: frozenset[str] = frozenset(),
) -> str | None:
    """
    Return why this request must be refused, or ``None`` to let it through.

    Fails closed: a missing or malformed ``Host`` is a refusal, because
    the check cannot be made.
    """
    match = _HOST_RE.match(host or "")
    if match is None:
        return (
            f"Refused: unreadable Host header {_shown(host)}. "
            "Pearl's local server only answers requests addressed to localhost."
        )

    name = match.group("name").lower()
    if name not in LOCAL_HOSTNAMES and name not in extra_hosts:
        return (
            f"Refused: Host {_shown(host)} is not a local address. "
            "This blocks DNS rebinding. To reach Pearl under another name, "
            "add that name to PEARL_ALLOWED_HOSTS, or configure PEARL_AUTH_TOKENS."
        )

    if method.upper() in SAFE_METHODS or origin is None:
        # No Origin means a non-browser client such as curl or a script,
        # which a hostile web page cannot impersonate.
        return None

    # A browser serialises Origin as scheme://host[:port], so the same
    # origin as this request is exactly the Host header with a scheme.
    # "null" (sandboxed frames, data: URLs) and every other port fail it.
    same_origin = {f"http://{host}".lower(), f"https://{host}".lower()}
    if origin.lower() not in same_origin:
        return (
            f"Refused: this request came from the page {_shown(origin)}, "
            "not from Pearl's own UI. This blocks cross-site requests."
        )
    return None


def _shown(value: str | None) -> str:
    """A header value, quoted and shortened, safe to put in an error message."""
    if value is None:
        return "(missing)"
    text = value if len(value) <= _MAX_ECHO else value[:_MAX_ECHO] + "..."
    return json.dumps(text)


class LocalOnlyGuard:
    """ASGI middleware applying :func:`refusal_reason` to every request."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        kind = scope["type"]
        if kind not in ("http", "websocket") or not guard_active():
            await self.app(scope, receive, send)
            return

        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope["headers"]
        }
        reason = refusal_reason(
            scope.get("method", "GET"),
            headers.get("host"),
            headers.get("origin"),
            extra_allowed_hostnames(),
        )
        if reason is None:
            await self.app(scope, receive, send)
            return

        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return

        body = json.dumps({"detail": reason}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
