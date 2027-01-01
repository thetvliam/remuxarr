"""
Settings sent together are saved together.

A save of several settings had a commit for each of them, from the Settings
page and from an import alike, and some belong together: a library path and the
pattern that excludes a folder in it. On the real server, with something
reading the two all the while, nearly every one of 200 such saves was read half
done. A scan, an import and the worker read the settings at any moment. A save
that failed part-way left what it had got to saved, each setting with its line
in the log.

They are one write now (session.update_app_settings), and every route saves
through it (settings.save_settings).

What another connection can find changes only at a commit, so these tests look
at each one the save makes, rather than race it.

Verified by mutation, 4 applied, 4 killed. Each survived the suite as it
stood, of whose 4887 tests only four save more than one setting at once:

  a save written one setting at a time      → both tests, for a save
  an import written one setting at a time   → both tests, for an import
  a commit for each setting                 → both tests, both ways
  one for the settings that have a row and
  another for the new ones                  → both tests, both ways

The log's lines written before the save were already caught, by
test_change_log.py.
"""
import json
import logging
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.api.routes import settings as settings_routes
from app.database.models import AppSetting, Base
from app.database.session import _set_sqlite_pragmas
from tests.engine_disposal import dispose_after_test

# The timeout has no row before the save, so that one is added beside the two
# that are changed.
BEFORE = {"scan_paths": ["/media/tv"], "exclude_patterns": []}
SENT = {"scan_paths": ["/media/tv", "/media/films"], "exclude_patterns": ["films/4K"],
        "job_timeout_minutes": 30}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "remuxarr.db"


@pytest.fixture
def engine(path):
    """A database in a file, as the app opens its own, holding BEFORE."""
    engine = dispose_after_test(create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False}))
    event.listen(engine, "connect", _set_sqlite_pragmas)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        db.add_all([AppSetting(key=k, value=json.dumps(v)) for k, v in BEFORE.items()])
        db.commit()
    return engine


@pytest.fixture
def client(engine):
    sessions = sessionmaker(bind=engine, autoflush=False)

    def get_db():
        with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(settings_routes.router)
    app.dependency_overrides[settings_routes.get_db] = get_db
    return TestClient(app, raise_server_exceptions=False)


def _saved(path):
    """The settings as another connection finds them."""
    conn = sqlite3.connect(path)
    try:
        return {k: json.loads(v) for k, v in conn.execute("SELECT key, value FROM app_settings")}
    finally:
        conn.close()


def _save(client, values):
    return client.put("/api/settings/", json=values)


def _import(client, values):
    export = json.dumps({"remuxarr_export": "settings", "settings": values})
    return client.post("/api/settings/import", files={"file": ("settings.json", export)})


both_ways = pytest.mark.parametrize("send", [_save, _import], ids=["a save", "an import"])


@both_ways
def test_whatever_reads_them_meanwhile_finds_all_or_none(client, engine, path, send):
    found = []
    event.listen(engine, "commit", lambda conn: found.append(_saved(path)))

    assert send(client, SENT).status_code == 200
    found.append(_saved(path))

    assert BEFORE in found and SENT in found, "looked before the save and after it"
    assert [half for half in found if half not in (BEFORE, SENT)] == []


@both_ways
@pytest.mark.parametrize("refused", SENT)
def test_one_that_fails_part_way_changes_nothing_and_says_nothing(
        client, engine, path, caplog, send, refused):
    """Whichever of them the database turns down, those before it included."""
    with engine.begin() as conn:
        for write in ("INSERT", "UPDATE"):
            conn.execute(text(
                f"CREATE TRIGGER no_{write} BEFORE {write} ON app_settings "
                f"WHEN NEW.key = '{refused}' BEGIN SELECT RAISE(ABORT, 'refused'); END"))

    with caplog.at_level(logging.INFO, logger=settings_routes.__name__):
        assert send(client, SENT).status_code == 500

    assert _saved(path) == BEFORE
    assert [r.getMessage() for r in caplog.records if r.name == settings_routes.__name__] == []
