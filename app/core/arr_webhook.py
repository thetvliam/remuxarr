"""
Adding Remuxarr's webhook in Sonarr or Radarr (issue #84).

Sonarr's URL and API key let Remuxarr call Sonarr. For Sonarr to call
Remuxarr it needs a webhook of its own, which had to be added there by hand.
add_webhook adds it through Sonarr's API, when the user asks for it on the
Settings page. Not on a save: removing the webhook in Sonarr is how imports
are stopped, and the next save would have put it back.

Both apps test a webhook before they save it, by sending its address a Test
event. That is not enough to go by. Measured with Sonarr 4.0.20 and Radarr
7.1.2:

  • Any answer below 400 passes, and a redirect is not followed. A login
    page in front of Remuxarr answers with one, so the webhook was saved and
    no import would ever have arrived.
  • An address that does not answer is waited for up to 100 seconds. Where
    one answered late, the webhook was saved after the request to add it had
    been given up on.

So the address is first tried with the call that tests and saves nothing,
and the webhook is added only once that test has arrived at our own route
(note_test, which routes/webhooks.py calls). The same call on each webhook
that is already there tells which of them reaches this Remuxarr, whatever
address it uses, so no second one is put beside one added by hand. It
changes nothing about that one, and the app fills in its password, which
neither gives out, before it sends the test.
"""
import json
import logging
import urllib.error
from itertools import chain, count
from threading import Event, Lock

from app.core.arr_client import arr_get, arr_post

logger = logging.getLogger(__name__)

APPS = {"sonarr": "Sonarr", "radarr": "Radarr"}

_WEBHOOKS = "/api/v3/notification"

# What Remuxarr acts on, as both apps' API names it and as their page does.
TRIGGERS = {
    "onDownload": "On File Import",
    "onUpgrade":  "On File Upgrade",
    "onRename":   "On Rename",
}

_SOMETHING_ELSE = "something else answers at its URL"

# One webhook is added at a time. Looking for one that is there and adding
# one are two moments, and Sonarr's own check for a name in use is no help:
# four requests at once left four webhooks, all named Remuxarr.
_ADDING = Lock()

# The test being waited for, if any, by the service it should come from. In
# memory, as the image starts one process, which serves both the webhook
# route and the button.
_awaited: dict[str, Event] = {}


def note_test(service: str) -> None:
    """A Test event has arrived at our webhook route."""
    arrived = _awaited.get(service)
    if arrived:
        arrived.set()


class _Refused(Exception):
    """
    Nothing was added. The page gets the reason in full. The log is posted in
    public when something goes wrong, so it gets `logged`: which refusal it
    was, without the address, which can have a password in it, and without
    the app's own words, which can repeat the address.
    """

    def __init__(self, reason: str, logged: str):
        super().__init__(reason)
        self.logged = logged


def add_webhook(service: str, base_url: str, api_key: str, address: str) -> dict:
    """
    Add the webhook for this Remuxarr, unless one that reaches it is there.

    address is where Sonarr or Radarr reaches Remuxarr, which only the user
    knows for certain. Returns a message for the user, and a status: added,
    exists, incomplete (one is there with a trigger off, and is left as it
    is), or error.
    """
    app = APPS[service]
    try:
        with _ADDING:
            result = _add(service, app, base_url, api_key, address)
    except _Refused as exc:
        logger.warning("Adding the webhook in %s failed: %s", app, exc.logged)
        return {"status": "error", "message": str(exc)}
    logger.info("%s webhook: %s", app, result["message"])
    return result


def _add(service: str, app: str, base_url: str, api_key: str, address: str) -> dict:
    if not base_url or not api_key:
        raise _Refused(f"Fill in {app}'s URL and API key, and save them first.",
                       "its URL or API key is not saved")
    path = f"/api/webhooks/{service}"
    address = _address(address, path)

    there = _connections(app, base_url, api_key)
    for webhook in there:
        if not _is_for_remuxarr(webhook, path):
            continue
        try:
            if _reaches_us(service, base_url, api_key, webhook):
                return _already_there(app, webhook)
        except Exception as exc:
            # Another install's, or one whose address has died. Not ours to
            # judge, and no reason not to add one that works.
            logger.debug("%s's webhook %s does not reach Remuxarr", app, webhook.get("name"))
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()  # it holds the server's response

    # Both apps refuse a name in use, whatever its capitals.
    names = {(webhook.get("name") or "").lower() for webhook in there}
    name = next(n for n in chain(["Remuxarr"], (f"Remuxarr {i}" for i in count(2)))
                if n.lower() not in names)
    webhook = {
        "name":           name,
        "implementation": "Webhook",
        "configContract": "WebhookSettings",
        "fields":         [{"name": "url", "value": address + path},
                           {"name": "method", "value": 1}],  # POST
        "tags":           [],
        **dict.fromkeys(TRIGGERS, True),
    }
    try:
        reached = _reaches_us(service, base_url, api_key, webhook)
    except TimeoutError as exc:
        raise _Refused(f"{app} got no answer from {address}. Nothing was added.",
                       f"{app} got no answer from the address given") from exc
    except Exception as exc:
        raise _Refused(f"{app} could not reach Remuxarr at {address}: {_why(exc)}. "
                       "Nothing was added.",
                       f"{app} could not reach the address given") from exc
    if not reached:
        raise _Refused(f"Something answered {app} at {address}, but not this Remuxarr: a login "
                       "page, perhaps, or another Remuxarr. Nothing was added.",
                       "something else answers at the address given")

    try:
        added = arr_post(base_url, api_key, webhook, _WEBHOOKS)
    except urllib.error.HTTPError as exc:
        raise _Refused(f"{app} did not add the webhook: {_why(exc)}.",
                       f"{app} refused it") from exc
    except Exception:
        added = None  # it may have been, as the module docstring says
    if not isinstance(added, dict) or not added.get("id"):
        raise _Refused(f"{app} did not say whether it added the webhook. Look for it in {app}, "
                       "under Settings → Connect.", f"{app} did not say whether it was added")
    return {"status": "added", "message":
            f"Added in {app}, named \"{name}\". {app} tested it, and the test arrived."}


def _connections(app: str, base_url: str, api_key: str) -> list[dict]:
    """Everything under Settings → Connect in the app at this URL."""
    try:
        status = arr_get(base_url, api_key, "/api/v3/system/status")
        there = arr_get(base_url, api_key, _WEBHOOKS)
    except Exception as exc:
        raise _Refused(f"Remuxarr could not reach {app}: {_why(exc)}.",
                       f"Remuxarr could not reach {app}") from exc
    if not isinstance(status, dict) or not isinstance(there, list):
        raise _Refused(f"Remuxarr could not reach {app}: {_SOMETHING_ELSE}.",
                       f"Remuxarr could not reach {app}")
    # The other app takes this one's webhook just as well, and nothing it
    # would send there names a file.
    if status.get("appName") in set(APPS.values()) - {app}:
        raise _Refused(f"{app}'s URL leads to {status['appName']}. Check it.",
                       f"its URL leads to {status['appName']}")
    return there


def _already_there(app: str, webhook: dict) -> dict:
    found = f"{app} already has a webhook that reaches Remuxarr, named \"{webhook['name']}\""
    off = [label for key, label in TRIGGERS.items() if not webhook.get(key)]
    if not off:
        return {"status": "exists", "message": f"{found}. Nothing was added."}
    which = " and ".join(filter(None, [", ".join(off[:-1]), off[-1]]))
    return {"status": "incomplete", "message":
            f"{found}, but {which} {'is' if len(off) == 1 else 'are'} off in it. Turn "
            f"{'it' if len(off) == 1 else 'them'} on in {app}, under Settings → Connect."}


def _address(typed: str, path: str) -> str:
    """
    The address as typed, without what follows it when it is copied from the
    browser or from a webhook, and with http:// where no scheme was given,
    which both apps insist on.
    """
    address = typed.strip().split("#")[0].split("?")[0].rstrip("/").removesuffix(path)
    if not address:
        raise _Refused("Enter the address of this Remuxarr.", "no address was given")
    return address if "://" in address else f"http://{address}"


def _is_for_remuxarr(webhook: dict, path: str) -> bool:
    """Whether a connection is a webhook to a Remuxarr, which its path says."""
    url = next((field.get("value") for field in webhook.get("fields") or []
                if field.get("name") == "url"), None)
    return (webhook.get("implementation") == "Webhook"
            and (url or "").split("?")[0].rstrip("/").endswith(path))


def _reaches_us(service: str, base_url: str, api_key: str, webhook: dict) -> bool:
    """Whether the app's test of this webhook arrives here. Raises what the
    app answers when it could not send it."""
    arrived = _awaited[service] = Event()
    try:
        arr_post(base_url, api_key, webhook, f"{_WEBHOOKS}/test")
    finally:
        del _awaited[service]
    return arrived.is_set()


def _why(exc: Exception) -> str:
    """What went wrong, in the app's own words where it gives any."""
    if isinstance(exc, urllib.error.HTTPError):
        with exc:  # closed on the way out: it holds the server's response
            if exc.code == 401:
                return "it refused the API key"
            raw = exc.read()
        return _said(raw) or f"HTTP {exc.code}: {exc.reason}"
    if isinstance(exc, urllib.error.URLError):
        return getattr(exc.reason, "strerror", None) or str(exc.reason)
    if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        return _SOMETHING_ELSE
    return str(exc) or type(exc).__name__


def _said(raw: bytes) -> str:
    """
    The reason in an error reply. Both apps answer with a list of failed
    checks when the address gave an answer they did not like, and with one
    message when they could not reach it at all.
    """
    try:
        reply = json.loads(raw)
    except ValueError:
        return ""
    said = [entry.get("errorMessage") or entry.get("message")
            for entry in (reply if isinstance(reply, list) else [reply])
            if isinstance(entry, dict)]
    return "; ".join(text.rstrip(".") for text in said if text)
