"""
Refuse requests that change something when a page on another site sent them.

Remuxarr has no login, and anyone who can reach its port can use it. A page
on another site is different: it reaches the port only through the browser
of someone on the network who opened it. Without CORS the page cannot read
an answer, or send a request the browser has to ask about first (a JSON PUT,
any DELETE). It can still send the rest without asking: a POST with no body,
a form upload, a body labelled text/plain. Measured in Chromium, a foreign
page could pause the worker that way, reach the settings and backup import
handlers with an upload, and deliver a Sonarr event, which the webhook reads
whatever its label. Clear Database, revert restore and abort take a POST with
no body as well. FastAPI's strict content type keeps JSON-body routes out of
reach today, but that is a property of the FastAPI version, not of this app.

So any request other than GET, HEAD or OPTIONS is checked here:

  • Sec-Fetch-Site, which browsers set and pages cannot: only same-origin
    (the app's own page) and none (the user's own action, such as a
    bookmark) pass. same-site is refused too: another service on the same
    machine is another site's page here.
  • Without it (an older browser), Origin is compared with the address the
    request was sent to: the Host header, or X-Forwarded-Host where a
    reverse proxy sets one. Sec-Fetch-Site is read first because it is
    unaffected by a proxy that rewrites Host.
  • A request with neither header passes. Browsers send Origin on every
    request to another site that is not a GET or HEAD (the Fetch standard
    requires it, and Chromium did so for each request measured), so one
    with neither came from something that is not a browser: Sonarr's or
    Radarr's webhook, curl, a script.

GET is left alone, as a page cannot read the answer. No GET handler acts
on anything a page could choose; the nearest is the Recycle Bin listing,
which records a revert point's content fingerprint while the file still
matches it (revert_fingerprint.settle_fingerprint), upkeep the next
listing would do anyway. The WebSocket is not checked here (it is not "http" to
ASGI); its events are job progress and file names, and checking its Origin
would break live updates behind a proxy that rewrites Host.
"""
import logging
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
ALLOWED_FETCH_SITES = frozenset({"same-origin", "none"})


def refusal_reason(method: str, headers: dict[str, str]) -> str | None:
    """
    Why this request is refused, or None to let it through. headers is keyed
    by lower-case name, as ASGI gives them.
    """
    if method in SAFE_METHODS:
        return None

    fetch_site = headers.get("sec-fetch-site")
    if fetch_site is not None:
        if fetch_site in ALLOWED_FETCH_SITES:
            return None
        return f"Sec-Fetch-Site is {fetch_site}"

    origin = headers.get("origin")
    if origin is None:
        return None
    sent_from = urlsplit(origin).netloc.lower()
    addresses = {headers.get("host", "").lower()}
    forwarded = headers.get("x-forwarded-host")
    if forwarded:
        addresses.add(forwarded.split(",")[0].strip().lower())
    # An opaque origin ("null", from a sandboxed frame or a file) has no
    # address, and matches nothing.
    if sent_from and sent_from in addresses:
        return None
    return f"Origin {origin} is not this address"


class CrossSiteGuard:
    """ASGI middleware applying refusal_reason to every HTTP request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
            reason = refusal_reason(scope["method"], headers)
            if reason is not None:
                logger.warning("Refused %s %s from another site: %s",
                               scope["method"], scope["path"], reason)
                response = JSONResponse(
                    {"detail": f"Refused a request sent by a page on another site ({reason})."},
                    status_code=403,
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
