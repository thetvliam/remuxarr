"""
Requests from a page on another site.

Remuxarr has no login. Anyone who can reach its port can use it, and that
is the accepted model for a tool on a home network. What a page on some
other site can make a visitor's browser do to it is a different question:
the visitor need only be on the same network and open the page.

The app used to install CORSMiddleware allowing every origin, with
credentials, every method and every header. Measured in Chromium, a page on
another site could then read /api/settings/, which carries the Sonarr and
Radarr API keys and the Plex token in plain text, and change the settings
with a JSON PUT. Neither the UI nor the Vite dev server needs it (the first
is served from the address it calls, the second forwards /api and /ws), so
it was removed. These tests pin its absence: a browser decides from these
headers whether the page may see the answer, or send a request it has to
ask about first, so a header present here is the whole defect.

Removing it does not stop everything. A browser sends some requests to
another site without asking (a POST with no body, a form upload, a body
labelled text/plain); the page just cannot read the answer. Measured: a
foreign page could still pause the worker, reach the settings and backup
import handlers, and deliver a Sonarr event. app/core/cross_site.py refuses
those, from Sec-Fetch-Site or, in an older browser, Origin; its module says
how. The second half of this file pins its rules one by one through
refusal_reason, then through the real app, where an untested installation
would leave every rule unused.

Verified by mutation, 2 applied, 2 killed, both surviving the whole suite
before this file:

  • the middleware put back as it was (the code before this change)
  • the middleware put back for reading only: every origin, GET, no
    credentials, which still hands any page the API keys

CROSS-SITE GUARD — 10 applied, 10 killed, all ten surviving the whole suite
(this file's first two tests included) before the tests below:

  • the guard not installed            → the three real-app refusals
  • POST counted as safe               → the real-app refusals and every
                                         POST case refused in the table
  • same-site accepted                 → "another service on the same machine"
  • none refused                       → "a POST the user started themselves"
  • Sec-Fetch-Site ignored             → "the app's own POST behind a proxy
                                         that rewrites Host"
  • the Origin check skipped           → the three older-browser refusals
  • Origin and Host compared without
    their ports                        → "another port on the same machine"
  • X-Forwarded-Host ignored           → "through a proxy that names the
                                         address"
  • an opaque origin accepted          → "from an opaque origin"
  • the refusal going on to the route  → the three real-app refusals, BY
                                         CRASH: the route answers after the
                                         403 and the client raises on the
                                         second response before the count
                                         is read. The import handler's own
                                         error in that run shows the route
                                         ran.
"""
import pytest
from fastapi.testclient import TestClient

FOREIGN = "http://elsewhere.example"


@pytest.fixture
def client(monkeypatch, tmp_path):
    from sqlalchemy.orm import sessionmaker

    import app.database.session as session_mod
    from app.config import settings as app_settings
    from app.database.models import Base
    from tests.conftest import memory_engine

    # Clear Database empties the Recycle Bin's folder too; keep it in a
    # folder of the test's own.
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(tmp_path), raising=False)

    # Imported before the patch, as test_clear_database's fixture explains:
    # app.main's first import binds SessionLocal into several modules.
    from app.main import app

    engine = memory_engine()
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(session_mod, "SessionLocal", factory)

    def _db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[session_mod.get_db] = _db
    try:
        client = TestClient(app)
        client.session_factory = factory
        yield client
    finally:
        app.dependency_overrides.clear()


def test_a_page_on_another_site_is_not_allowed_to_read_the_settings(client):
    """
    The server still answers (it cannot tell a browser's request from
    curl's); what keeps the keys from the page is the missing header.
    """
    assert client.put("/api/settings/", json={"sonarr_api_key": "SECRET"}).status_code == 200

    r = client.get("/api/settings/", headers={"Origin": FOREIGN})

    assert r.json()["sonarr_api_key"] == "SECRET"
    assert "access-control-allow-origin" not in r.headers
    assert "access-control-allow-credentials" not in r.headers


def test_a_page_on_another_site_is_not_cleared_to_change_the_settings(client):
    """
    A JSON PUT is one a browser asks about first, with OPTIONS. Without an
    answer allowing the page's origin, the PUT is never sent.
    """
    r = client.options("/api/settings/", headers={
        "Origin": FOREIGN,
        "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "content-type",
    })

    assert "access-control-allow-origin" not in r.headers
    assert "access-control-allow-methods" not in r.headers


# ── Requests a browser sends to another site without asking ─────────────────

HOST = "nas:9191"

# (name, method, headers, refused). Headers as ASGI gives them, lower case.
RULES = [
    ("a GET from another site", "GET",
     {"sec-fetch-site": "cross-site", "origin": FOREIGN, "host": HOST}, False),
    ("a POST from another site", "POST",
     {"sec-fetch-site": "cross-site", "origin": FOREIGN, "host": HOST}, True),
    ("a POST from another service on the same machine", "POST",
     {"sec-fetch-site": "same-site", "origin": "http://nas:8989", "host": HOST}, True),
    # A proxy that rewrites Host leaves Origin pointing elsewhere; the
    # browser's own verdict is what lets the app's page through.
    ("the app's own POST behind a proxy that rewrites Host", "POST",
     {"sec-fetch-site": "same-origin", "origin": "https://remuxarr.example",
      "host": "remuxarr:9191"}, False),
    ("a POST the user started themselves", "POST",
     {"sec-fetch-site": "none", "host": HOST}, False),
    ("an older browser's POST from another site", "POST",
     {"origin": FOREIGN, "host": HOST}, True),
    ("an older browser's POST from the app's own page", "POST",
     {"origin": "http://nas:9191", "host": HOST}, False),
    ("an older browser's POST from another port on the same machine", "POST",
     {"origin": "http://nas:8989", "host": HOST}, True),
    ("an older browser's own POST through a proxy that names the address", "POST",
     {"origin": "https://remuxarr.example", "host": "remuxarr:9191",
      "x-forwarded-host": "remuxarr.example"}, False),
    ("an older browser's POST from an opaque origin", "POST",
     {"origin": "null", "host": HOST}, True),
    ("a webhook, which sends neither header", "POST",
     {"host": HOST, "content-type": "application/json"}, False),
]


@pytest.mark.parametrize("method, headers, refused",
                         [r[1:] for r in RULES], ids=[r[0] for r in RULES])
def test_who_may_send_a_request_that_changes_something(method, headers, refused):
    from app.core.cross_site import refusal_reason

    assert (refusal_reason(method, headers) is not None) is refused


CROSS_SITE = {"Sec-Fetch-Site": "cross-site", "Origin": FOREIGN}
SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin", "Origin": "http://testserver"}


def _media_files(client):
    from app.database.models import MediaFile

    db = client.session_factory()
    try:
        return db.query(MediaFile).count()
    finally:
        db.close()


def _add_media_file(client):
    from app.database.models import MediaFile

    db = client.session_factory()
    try:
        db.add(MediaFile(path="/m/Show.mkv", filename="Show.mkv", directory="/m",
                         size=100, mtime=1.0, container="mkv"))
        db.commit()
    finally:
        db.close()


def test_clear_database_from_another_site_is_refused_and_clears_nothing(client):
    """
    A POST with no body, which a browser sends to another site without
    asking. The refusal has to come before the route runs, not after.
    """
    _add_media_file(client)

    r = client.post("/api/settings/clear-database", headers=CROSS_SITE)

    assert r.status_code == 403
    assert "another site" in r.json()["detail"]
    assert _media_files(client) == 1


def test_clear_database_from_the_apps_own_page_still_runs(client):
    _add_media_file(client)

    r = client.post("/api/settings/clear-database", headers=SAME_ORIGIN)

    assert r.status_code == 200
    assert _media_files(client) == 0


def test_an_import_upload_from_another_site_is_refused(client):
    """A form upload is the other kind of request sent without asking."""
    r = client.post("/api/backup/import", headers=CROSS_SITE,
                    files={"file": ("backup.zip", b"not a backup", "application/zip")})

    assert r.status_code == 403


def test_a_webhook_event_from_another_site_is_refused(client):
    """The webhook reads its body as JSON whatever the label says."""
    r = client.post("/api/webhooks/sonarr", headers={**CROSS_SITE, "Content-Type": "text/plain"},
                    content=b'{"eventType": "Test"}')

    assert r.status_code == 403


def test_a_webhook_event_with_no_browser_headers_is_accepted(client):
    """What Sonarr and Radarr send: neither Sec-Fetch-Site nor Origin."""
    r = client.post("/api/webhooks/sonarr", json={"eventType": "Test"})

    assert r.status_code == 200
