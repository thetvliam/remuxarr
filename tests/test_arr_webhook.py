"""
Add Webhook, the button in Sonarr's and Radarr's settings (issue #84):
POST /api/settings/add-webhook/{service} and app/core/arr_webhook.py.

The routes run in one event loop, as uvicorn runs them, and Sonarr is a
server on this machine that calls our webhook route back while the button's
own request waits. What it answers, and when it sends a Test event, is what
Sonarr 4.0.20 and Radarr 7.1.2 were measured to do. No test here can say
whether they still do.

Verified by mutation, 50 applied, 50 killed. The suite without this file
(4319 tests) reaches none of it but note_test, with a Test event that nothing
waits for, and passed with forty of the fifty in at once:

  • before one is added: its test not looked for, a test from the other app
    taken for it, either webhook route not saying that one arrived, the
    button's route on the event loop, which then waits for itself, no lock,
    a test still awaited afterwards
  • one that is there: not looked for, taken without its test arriving, one
    at a dead address ending the whole thing or only the looking, every
    connection or every webhook sent a test, a slash or a query after the
    path not allowed for, a trigger that is off not named, a name in use
    taken, or told by its capitals
  • each of the three triggers left out
  • the address: spaces, a #, a ?, a slash or the webhook's own path kept, no
    scheme given to one without, none needed
  • what is said: no URL or no key needed; no answer, a list of reasons, a
    single reason, a refused key, an app that is not there, a page at its
    URL, a page in another encoding and the other app each not told apart;
    another program's status or connections taken for Sonarr's; a refusal to
    add, an answer without an id or no answer each taken for something else;
    an error's response left open; the reason, or the success, not logged
  • the wiring: Sonarr's URL or its key used for Radarr, any service taken,
    every POST sent to the commands path

What the log gets, 13 applied, 13 killed. Ten of them passed the whole suite
as it stood, all at once. The other three were caught by the one line it
pinned, or by the response left open:

  • the log given what the page is told: for every refusal at once, and for
    each of the ten by itself
  • one that is there and does not reach us: logged with Sonarr's words, or
    the response with them left open

Run from the project root:
    pytest tests/test_arr_webhook.py -v
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

HERE = "http://remuxarr:9191"  # where Sonarr finds this Remuxarr
KEY = "the key"


class _Arr(ThreadingHTTPServer):
    """
    Sonarr or Radarr, as far as Settings → Connect goes. `at` says what it
    finds at an address, by host: a function given the path, which returns
    the reply for a webhook that failed its test, or None for one that
    passed.
    """
    daemon_threads = False  # server_close waits for them

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Replies)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.status = {"appName": "Sonarr", "version": "4.0.20.3014"}
        self.connections = []
        self.tested = []        # every webhook sent a Test event, in order
        self.on_add = None      # an answer to give for a webhook it is asked to add
        self.pause = 0          # seconds it takes to list its connections
        self.over = threading.Event()
        self.at = {
            "remuxarr:9191": self.call_us,
            "other:9191":    lambda path: None,
            "nowhere:9191":  lambda path: (500, {
                "message": "Name or service not known (nowhere:9191)",
                "description": "System.Net.Http.HttpRequestException: Name or service not "
                               "known (nowhere:9191)\n ---> System.Net.Sockets.SocketException"}),
            "refuses:9191":  lambda path: (400, [{
                "isWarning": False, "propertyName": "Url", "severity": "error",
                "errorMessage": "Unable to send test message: Unable to post to webhook: HTTP "
                                "request failed: [401:Unauthorized] [POST] at "
                                f"[http://refuses:9191{path}]"}]),
            "silent:9191":   self.wait_for_ever,
        }

    def call_us(self, path):
        assert self.browser.post(path, json={"eventType": "Test"}).status_code == 200

    def wait_for_ever(self, _path):
        self.over.wait(30)

    def add(self, name, url, implementation="Webhook", **off):
        """Put a connection in, as GET lists it, and return it."""
        connection = {
            "id": len(self.connections) + 1, "name": name, "implementation": implementation,
            "configContract": f"{implementation}Settings", "tags": [],
            "fields": [{"name": "url", "value": url}, {"name": "method", "value": 1},
                       {"name": "username", "value": "me"},
                       {"name": "password", "value": "********"}],
            "onDownload": True, "onUpgrade": True, "onRename": True, **off}
        self.connections.append(connection)
        return connection


class _Replies(BaseHTTPRequestHandler):
    def _reply(self, code, body):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        arr = self.server
        if self.headers["X-Api-Key"] != KEY:
            return self._reply(401, b"")
        if self.path == "/api/v3/system/status":
            return self._reply(200, arr.status)
        assert self.path == "/api/v3/notification"
        there = list(arr.connections) if isinstance(arr.connections, list) else arr.connections
        time.sleep(arr.pause)
        self._reply(200, there)

    def do_POST(self):
        arr = self.server
        webhook = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if any(webhook["name"].lower() == there["name"].lower() and
               webhook.get("id") != there["id"] for there in arr.connections):
            return self._reply(400, [{"propertyName": "Name", "errorMessage": "Should be unique",
                                      "severity": "error"}])
        url = urlsplit(webhook["fields"][0]["value"])
        arr.tested.append(webhook)
        failed = arr.at[url.netloc.rpartition("@")[2]](url.path)
        if arr.over.is_set():
            return None  # nobody is waiting any more
        if failed:
            return self._reply(*failed)
        if self.path == "/api/v3/notification/test":
            return self._reply(200, {})
        assert self.path == "/api/v3/notification"
        if arr.on_add:
            return self._reply(*arr.on_add)
        arr.connections.append({"id": len(arr.connections) + 1, **webhook})
        self._reply(201, arr.connections[-1])

    def log_message(self, *_args):
        pass


@pytest.fixture
def arr(monkeypatch):
    """The stand-in, and our settings page and webhook routes in front of it."""
    from app.api.routes import settings, webhooks
    from app.core import arr_client

    server = _Arr()
    # The other app's address is one that nothing answers at, so a mix-up of
    # the two shows.
    server.saved = {"sonarr_url": server.url, "sonarr_api_key": KEY,
                    "radarr_url": "http://127.0.0.1:1", "radarr_api_key": "another key"}
    monkeypatch.setattr(settings, "get_app_settings", lambda _db: server.saved)
    monkeypatch.setattr(arr_client, "_TIMEOUT", 5)
    app = FastAPI()
    app.include_router(settings.router)
    app.include_router(webhooks.router)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    with TestClient(app) as server.browser:
        yield server
        # Its last call to our routes has to be over before they go: a run
        # hung for good where one was still waiting for them.
        server.over.set()
        server.shutdown()
        thread.join()
        server.server_close()


def press(arr, address=HERE, service="sonarr"):
    """Press the button, and return what the page is told."""
    reply = arr.browser.post(f"/api/settings/add-webhook/{service}", json={"address": address})
    assert reply.status_code == 200, reply.text
    return reply.json()


def refused(arr, *args, **kwargs):
    """The reason nothing was added, having seen that nothing was."""
    before = list(arr.connections)
    result = press(arr, *args, **kwargs)
    assert result["status"] == "error"
    assert arr.connections == before
    return result["message"]


# ── Added ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("service, app_name", [("sonarr", "Sonarr"), ("radarr", "Radarr")])
def test_the_webhook_is_added_with_what_remuxarr_acts_on(arr, service, app_name, caplog):
    arr.status["appName"] = app_name
    if service == "radarr":
        arr.saved = {"radarr_url": arr.url, "radarr_api_key": KEY,
                     "sonarr_url": "http://127.0.0.1:1", "sonarr_api_key": "another key"}

    with caplog.at_level("INFO"):
        result = press(arr, service=service)

    assert result == {"status": "added", "message":
                      f'Added in {app_name}, named "Remuxarr". {app_name} tested it, and the '
                      "test arrived."}
    assert f"{app_name} webhook: {result['message']}" in caplog.messages
    assert arr.connections == [{
        "id": 1, "name": "Remuxarr", "implementation": "Webhook",
        "configContract": "WebhookSettings", "tags": [],
        "fields": [{"name": "url", "value": f"{HERE}/api/webhooks/{service}"},
                   {"name": "method", "value": 1}],
        "onDownload": True, "onUpgrade": True, "onRename": True}]


@pytest.mark.parametrize("typed, address", [
    ("  remuxarr:9191  ", HERE),
    (f"{HERE}/", HERE),
    (f"{HERE}/#settings", HERE),
    (f"{HERE}/?a=1", HERE),
    (f"{HERE}/api/webhooks/sonarr", HERE),
    (f"{HERE}/api/webhooks/sonarr/", HERE),
    ("https://remuxarr:9191/under/a/path/", "https://remuxarr:9191/under/a/path"),
])
def test_the_address_is_taken_however_it_was_copied(arr, typed, address):
    """From the browser's bar, from a webhook, or typed without a scheme,
    which both apps refuse."""
    arr.at["remuxarr:9191"] = lambda path: arr.call_us("/api/webhooks/sonarr")

    assert press(arr, typed)["status"] == "added"

    assert arr.connections[0]["fields"][0]["value"] == f"{address}/api/webhooks/sonarr"


# ── Nothing added, and the reason ─────────────────────────────────────────────

def test_an_address_where_something_else_answers_adds_nothing(arr, caplog):
    """
    A login page answers with a redirect, which both apps count as a pass,
    so they would save a webhook that brings nothing here.
    """
    with caplog.at_level("INFO"):
        message = refused(arr, "http://other:9191")

    assert message == ("Something answered Sonarr at http://other:9191, but not this Remuxarr: a "
                       "login page, perhaps, or another Remuxarr. Nothing was added.")
    assert ("Adding the webhook in Sonarr failed: something else answers at the address given"
            in caplog.messages)


def test_a_test_from_the_other_app_does_not_count(arr):
    """Radarr's own Test button, pressed at that moment."""
    arr.at["other:9191"] = lambda path: arr.call_us("/api/webhooks/radarr")

    assert "but not this Remuxarr" in refused(arr, "http://other:9191")


@pytest.mark.parametrize("address, reason", [
    ("http://nowhere:9191", "Name or service not known (nowhere:9191)"),
    ("http://refuses:9191",
     "Unable to send test message: Unable to post to webhook: HTTP request failed: "
     "[401:Unauthorized] [POST] at [http://refuses:9191/api/webhooks/sonarr]"),
])
def test_an_address_sonarr_cannot_use_is_reported_in_its_own_words(arr, address, reason):
    assert refused(arr, address) == (f"Sonarr could not reach Remuxarr at {address}: {reason}. "
                                     "Nothing was added.")


def test_an_address_that_does_not_answer_is_given_up_on(arr, monkeypatch):
    """
    Sonarr waits up to 100 seconds for one, and what it was asked to do then
    is done all the same: it must not have been asked to add anything.
    """
    from app.core import arr_client
    monkeypatch.setattr(arr_client, "_TIMEOUT", 0.2)

    assert refused(arr, "http://silent:9191") == (
        "Sonarr got no answer from http://silent:9191. Nothing was added.")
    assert len(arr.tested) == 1


@pytest.mark.parametrize("address", ["", "   ", "/", "/api/webhooks/sonarr"])
def test_an_address_is_needed(arr, address):
    assert refused(arr, address) == "Enter the address of this Remuxarr."


@pytest.mark.parametrize("missing", ["sonarr_url", "sonarr_api_key"])
def test_the_url_and_key_have_to_be_saved_first(arr, missing):
    arr.saved[missing] = ""

    assert refused(arr) == "Fill in Sonarr's URL and API key, and save them first."


def test_a_key_sonarr_refuses_is_reported(arr):
    arr.saved["sonarr_api_key"] = "wrong"

    assert refused(arr) == "Remuxarr could not reach Sonarr: it refused the API key."


def test_a_sonarr_that_is_not_there_is_reported(arr):
    arr.saved["sonarr_url"] = "http://127.0.0.1:1"

    assert refused(arr) == "Remuxarr could not reach Sonarr: Connection refused."


@pytest.mark.parametrize("what, answer", [
    ("status", b"<!doctype html><title>Sign in</title>"),
    ("status", b"<title>Acc\xe8s</title>"),
    ("status", ["not", "Sonarr's"]),
    ("connections", {"not": "Sonarr's"}),
])
def test_something_else_at_sonarrs_url_is_told_from_sonarr(arr, what, answer):
    setattr(arr, what, answer)

    assert press(arr) == {"status": "error", "message":
                          "Remuxarr could not reach Sonarr: something else answers at its URL."}


def test_radarr_at_sonarrs_url_is_told_from_sonarr(arr):
    """
    It takes a webhook to our Sonarr route just as well, and its imports name
    a film where that route looks for an episode.
    """
    arr.status["appName"] = "Radarr"

    assert refused(arr) == "Sonarr's URL leads to Radarr. Check it."


@pytest.mark.parametrize("answer, message", [
    ((400, [{"errorMessage": "First reason."}, {"errorMessage": "Second reason"}]),
     "Sonarr did not add the webhook: First reason; Second reason."),
    ((503, b"<html>Service Unavailable</html>"),
     "Sonarr did not add the webhook: HTTP 503: Service Unavailable."),
    ((200, {}), "Sonarr did not say whether it added the webhook. Look for it in Sonarr, under "
                "Settings → Connect."),
    ((200, b"<html>"), "Sonarr did not say whether it added the webhook. Look for it in Sonarr, "
                       "under Settings → Connect."),
])
def test_what_goes_wrong_once_the_test_has_arrived(arr, answer, message):
    arr.on_add = answer

    assert refused(arr) == message


def test_only_sonarr_and_radarr_have_one(arr):
    assert arr.browser.post("/api/settings/add-webhook/plex",
                            json={"address": HERE}).status_code == 422


# ── What the log gets ─────────────────────────────────────────────────────────

LOGIN = "http://me:hunter2@"


def logged(caplog):
    """What the button wrote to the log, at any level."""
    return [record.getMessage() for record in caplog.records
            if record.name == "app.core.arr_webhook"]


@pytest.mark.parametrize("address, changed, why", [
    ("", {}, "no address was given"),
    (f"{LOGIN}silent:9191", {}, "Sonarr got no answer from the address given"),
    (f"{LOGIN}nowhere:9191", {}, "Sonarr could not reach the address given"),
    (f"{LOGIN}refuses:9191", {}, "Sonarr could not reach the address given"),
    (f"{LOGIN}other:9191", {}, "something else answers at the address given"),
    (HERE, {"on_add": (400, [{"errorMessage": f"HTTP request failed at [{LOGIN}remuxarr]"}])},
     "Sonarr refused it"),
    (HERE, {"on_add": (200, {})}, "Sonarr did not say whether it was added"),
    (HERE, {"saved": {"sonarr_api_key": KEY}}, "its URL or API key is not saved"),
    (HERE, {"saved": {"sonarr_api_key": KEY, "sonarr_url": f"{LOGIN}sonarr:8989"}},
     "Remuxarr could not reach Sonarr"),
    (HERE, {"status": ["not", "Sonarr's"]}, "Remuxarr could not reach Sonarr"),
    (HERE, {"status": {"appName": "Radarr"}}, "its URL leads to Radarr"),
])
def test_the_log_says_which_refusal_it_was_and_no_address(arr, caplog, monkeypatch,
                                                          address, changed, why):
    """
    People post their logs in public. An address can have a password in it,
    and what Sonarr answers can repeat the address.
    """
    from app.core import arr_client
    if "silent" in address:
        monkeypatch.setattr(arr_client, "_TIMEOUT", 0.2)
    for name, value in changed.items():
        setattr(arr, name, value)

    with caplog.at_level("DEBUG"):
        refused(arr, address)

    assert logged(caplog) == [f"Adding the webhook in Sonarr failed: {why}"]


def test_one_that_does_not_reach_us_is_logged_by_name_alone(arr, caplog):
    """The log with REMUXARR_DEBUG on is posted just the same."""
    arr.add("Old", f"{LOGIN}nowhere:9191/api/webhooks/sonarr")

    with caplog.at_level("DEBUG"):
        added = press(arr)

    assert logged(caplog) == ["Sonarr's webhook Old does not reach Remuxarr",
                              f"Sonarr webhook: {added['message']}"]


# ── One that is already there ─────────────────────────────────────────────────

def test_one_that_reaches_this_remuxarr_is_not_added_again(arr):
    """
    Whatever address it uses, and wherever it stands in the list. It is
    tested as it was listed, its hidden password included, which Sonarr
    fills in.
    """
    arr.at["192.168.1.10:9191"] = arr.call_us
    before = [arr.add("Old", "http://nowhere:9191/api/webhooks/sonarr"),
              arr.add("Another's", "http://other:9191/api/webhooks/sonarr")]
    there = arr.add("My webhook", "http://192.168.1.10:9191/api/webhooks/sonarr?from=tv")

    assert press(arr) == {"status": "exists", "message":
                          'Sonarr already has a webhook that reaches Remuxarr, named "My '
                          'webhook". Nothing was added.'}
    assert arr.connections == arr.tested == [*before, there]


@pytest.mark.parametrize("off, said", [
    (["onDownload"], "On File Import is off in it. Turn it on"),
    (["onUpgrade"], "On File Upgrade is off in it. Turn it on"),
    (["onRename"], "On Rename is off in it. Turn it on"),
    (["onDownload", "onRename"], "On File Import and On Rename are off in it. Turn them on"),
    (["onDownload", "onUpgrade", "onRename"],
     "On File Import, On File Upgrade and On Rename are off in it. Turn them on"),
])
def test_one_with_a_trigger_off_is_named_and_left_as_it_is(arr, off, said):
    there = arr.add("Mine", f"{HERE}/api/webhooks/sonarr/", **dict.fromkeys(off, False))
    before = dict(there)

    assert press(arr) == {"status": "incomplete", "message":
                          f'Sonarr already has a webhook that reaches Remuxarr, named "Mine", but '
                          f"{said} in Sonarr, under Settings → Connect."}
    assert arr.connections == [before]


@pytest.mark.parametrize("host", ["nowhere", "refuses", "other", "silent"])
def test_one_that_does_not_reach_this_remuxarr_does_not_count(arr, host, monkeypatch):
    """
    An old address, or another install's. Ours is added beside it, under a
    name that is free, whatever the capitals of those in use.
    """
    from app.core import arr_client
    monkeypatch.setattr(arr_client, "_TIMEOUT", 0.5)
    arr.add("remuxarr", f"http://{host}:9191/api/webhooks/sonarr")
    arr.add("Remuxarr 2", "http://elsewhere/hook")

    assert press(arr)["status"] == "added"

    assert [c["name"] for c in arr.connections] == ["remuxarr", "Remuxarr 2", "Remuxarr 3"]


def test_no_other_connection_is_sent_a_test(arr):
    """A test is a message on somebody's phone."""
    arr.add("Discord", "http://discord/hook", implementation="Discord")
    arr.add("Mail", None, implementation="Email")
    arr.add("Script", f"{HERE}/api/webhooks/sonarr", implementation="CustomScript")
    arr.add("Another program", "http://elsewhere/hook")
    arr.add("For Radarr", f"{HERE}/api/webhooks/radarr")
    arr.connections.append({"id": 6, "name": "Bare", "implementation": "Webhook"})

    assert press(arr)["status"] == "added"

    assert [webhook["name"] for webhook in arr.tested] == ["Remuxarr", "Remuxarr"]


def test_two_presses_at_once_add_one(arr):
    """
    Two browser tabs, or a press that seemed not to take. Sonarr lets them
    race: it took four webhooks of one name when they were sent together.
    """
    arr.pause = 0.1
    results = []
    presses = [threading.Thread(target=lambda: results.append(press(arr)["status"]))
               for _ in range(2)]
    for thread in presses:
        thread.start()
    for thread in presses:
        thread.join()

    assert sorted(results) == ["added", "exists"]
    assert len(arr.connections) == 1
