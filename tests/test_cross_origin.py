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
import handlers, and deliver a Sonarr event. Nothing here stops those yet.

Verified by mutation, 2 applied, 2 killed, both surviving the whole suite
before this file:

  • the middleware put back as it was (the code before this change)
  • the middleware put back for reading only: every origin, GET, no
    credentials, which still hands any page the API keys
"""
import pytest
from fastapi.testclient import TestClient

FOREIGN = "http://elsewhere.example"


@pytest.fixture
def client(monkeypatch):
    from sqlalchemy.orm import sessionmaker

    import app.database.session as session_mod
    from app.database.models import Base
    from tests.conftest import memory_engine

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
        yield TestClient(app)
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
