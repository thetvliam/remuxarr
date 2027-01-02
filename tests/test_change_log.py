"""
What a person changes, in the log: a setting, Clear Database, and the two
buttons that empty the queue (settings.save_settings, settings.clear_database,
queue.clear_pending, queue.clear_dry_run).

A user's log had the same 32 files scanned as known and, eleven minutes
later, as new, with nothing between. They had cleared the database. What a
scan or a job does follows from the settings of the moment as well, and no
change to one was logged either, so a log could not be read back without
asking.

A log is posted in public when something goes wrong, so a text setting is
named without its value unless it is on a list of those that may be shown.
SHOWN below is that list written out again: adding a setting to the app's
fails here until it is added to both.

Verified by mutation, 21 applied, 21 killed. Run first against the suite as it
stood, 4497 tests, in three groups, all survived it: no test looked for such a
line. Killed here:

  what is shown   a private value shown; an address among the values shown;
                  a listed text setting not shown; a choice shown as it is
                  stored; an empty text shown as nothing; the old value and
                  the new one the wrong way round; a setting named by its key,
                  for all or for those with no schema entry; one of those
                  given a name the page does not have
  when            a line for a setting saved as it was; the value compared
                  as typed rather than as stored; a line written before the
                  save; a refused Clear Database logged as done
  each way in     the page's save, a switch, an import, an abort, Clear
                  Database, Clear Queue or clearing the dry runs silent (one
                  mutant each)
  the counts      Clear Database counting tracks as files

Eight of them, those of the save itself, were aimed anew and killed again when
settings sent together came to be one write, which
test_settings_saved_together.py covers. So were twelve when a change in a
setting profile got lines of its own, which test_saving_profiles.py covers.
"""
import json
import logging

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api.routes import queue as queue_routes
from app.api.routes import scan as scan_routes
from app.api.routes import settings as settings_routes
from app.api.routes import worker as worker_routes
from app.database.models import (
    Ac3ForgeJob, Base, MediaFile, QueueItem, RevertPoint, Track,
)
from app.database.session import DEFAULT_APP_SETTINGS, get_db, update_app_setting
from tests.conftest import memory_engine

SHOWN = {
    "keep_audio_languages", "keep_subtitle_languages", "undefined_language_value",
    "scan_paths", "exclude_patterns", "include_patterns", "downloads_folders",
    "plex_path_mappings", "plex_analyze_window_start", "plex_analyze_window_end",
    "sonarr_path_prefix_remote", "sonarr_path_prefix_local",
    "radarr_path_prefix_remote", "radarr_path_prefix_local", "scheduled_scan_times",
}
# Less the profiles, which have a line for each change in one of them
# (test_saving_profiles.py).
TEXT = sorted(key for key, default in DEFAULT_APP_SETTINGS.items()
              if isinstance(default, (str, list)) and key != "profiles"
              and settings_routes._SCHEMA_BY_KEY.get(key, {}).get("type") != "select")


@pytest.fixture
def db():
    engine = memory_engine()
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    engine.dispose()


@pytest.fixture
def api(db):
    app = FastAPI()
    for routes in (settings_routes, queue_routes, worker_routes):
        app.include_router(routes.router)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        yield client


@pytest.fixture
def said(caplog):
    """The lines the routes have logged since the last look."""
    caplog.set_level(logging.INFO, logger="app.api.routes")

    def look():
        lines = [r.getMessage() for r in caplog.records if r.name.startswith("app.api.routes")]
        caplog.clear()
        return lines

    return look


# ── Settings ─────────────────────────────────────────────────────────────────

def test_a_save_says_what_it_changed_and_nothing_else(api, said):
    saved = api.put("/api/settings/", json={
        "keep_audio_languages": ["eng", "ja"],     # was eng
        "keep_subtitle_languages": ["en"],         # is eng, as saved
        "prefer_mp4_container": True,              # is on
        "remove_undefined_audio": "any_kept",
        "max_concurrent_jobs": 2,
    })
    assert saved.status_code == 200
    assert said() == [
        "Setting changed: Keep Audio Languages, [eng] → [eng, jpn]",
        "Setting changed: Remove Undefined Audio, Never → With any language you keep",
        "Setting changed: Concurrent Jobs, 1 → 2",
    ]


def test_a_switch_says_which_way_it_went(api, said):
    api.put("/api/settings/dry_run_mode", json={"value": False})
    api.put("/api/settings/dry_run_mode", json={"value": False})
    api.put("/api/settings/dry_run_mode", json={"value": True})
    assert said() == ["Setting changed: Dry Run Mode, on → off",
                      "Setting changed: Dry Run Mode, off → on"]


def test_an_import_says_what_it_changed(api, said):
    export = {"remuxarr_export": "settings", "settings": {
        "scan_paths": ["/media/tv"], "auto_start_jobs": True, "job_timeout_minutes": 45,
        "no_such_setting": 1, "max_concurrent_jobs": "two"}}
    reply = api.post("/api/settings/import", files={"file": ("s.json", json.dumps(export))})
    assert reply.json()["applied"] == 3
    assert said() == ["Setting changed: Media Library Paths, [] → [/media/tv]",
                      "Setting changed: Job Timeout (minutes), 120 → 45"]


def test_an_abort_says_it_turned_auto_start_off(api, said, monkeypatch):
    monkeypatch.setattr(worker_routes, "abort_job", lambda job_id: True)
    assert api.post("/api/worker/abort/7").status_code == 200
    assert said() == ["Setting changed: Auto-Start Processing, on → off"]


def test_an_empty_text_is_shown_as_empty(api, said):
    api.put("/api/settings/undefined_language_value", json={"value": ""})
    assert said() == ["Setting changed: Primary Language, eng → (empty)"]


@pytest.mark.parametrize("key", TEXT)
def test_a_text_setting_shows_its_value_only_if_listed(api, db, said, key):
    """Neither the value it had nor the one it is given, for all but SHOWN."""
    values = {"undefined_language_value": ("fre", "jpn")}.get(key, ("before-7f3a", "after-7f3a"))
    if key.startswith("keep_"):
        values = ("fre", "jpn")
    as_kind = (lambda v: [v]) if isinstance(DEFAULT_APP_SETTINGS[key], list) else str
    update_app_setting(db, key, as_kind(values[0]))
    assert api.put("/api/settings/", json={key: as_kind(values[1])}).status_code == 200
    (line,) = said()
    assert line.startswith("Setting changed: ")
    assert [value in line for value in values] == [key in SHOWN] * 2
    assert key not in line, "named as the page names it"


def test_the_credentials_and_addresses_are_among_the_hidden():
    """So that SHOWN cannot take one in along with the app's list."""
    hidden = set(TEXT) - SHOWN
    assert hidden >= settings_routes.SECRET_KEYS | {
        "sonarr_url", "radarr_url", "plex_url", "email_smtp_host", "email_username",
        "email_from", "email_recipients"}


def test_a_save_that_fails_says_nothing(db, said, monkeypatch):
    def fail(*_):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(settings_routes, "update_app_settings", fail)
    with pytest.raises(RuntimeError):
        settings_routes.save_settings(db, {"dry_run_mode": False})
    assert said() == []


def test_every_setting_has_the_name_the_page_gives_it():
    """The four with no schema entry are named by MaintenanceSection.jsx. The
    profiles have no name in the log but their own."""
    from pathlib import Path

    page = (Path(__file__).parents[1]
            / "frontend/src/components/settings/MaintenanceSection.jsx").read_text(encoding="utf-8")
    unlabelled = settings_routes.KNOWN_KEYS - set(settings_routes._SCHEMA_BY_KEY) - {"profiles"}
    assert unlabelled == set(settings_routes._PAGE_LABELS)
    for label in settings_routes._PAGE_LABELS.values():
        assert f'label="{label}"' in page or f"\n    {label}\n" in page, label


# ── What empties the lists ───────────────────────────────────────────────────

def _files(db, n):
    files = [MediaFile(path=f"/media/{i}.mkv", filename=f"{i}.mkv", directory="/media",
                       container="mkv", size=1, mtime=1.0) for i in range(n)]
    db.add_all(files)
    db.commit()
    return files


def test_clearing_the_database_says_how_much_went(api, db, said, tmp_path):
    files = _files(db, 5)
    db.add_all([QueueItem(file_id=f.id, status=s) for f, s in
                zip(files, ("success", "success", "pending", "failed"))])
    db.add_all([Track(file_id=files[0].id, stream_index=i, track_type="audio") for i in range(7)])
    db.add_all([Ac3ForgeJob(file_id=f.id, status="success") for f in files[:3]])
    db.add_all([RevertPoint(file_id=f.id, sidecar_path=str(tmp_path / f"{f.id}"), manifest="{}",
                            original_path=f.path) for f in files[:2]])
    db.commit()
    assert api.post("/api/settings/clear-database").status_code == 200
    assert said() == ["Database cleared: 5 file(s), 4 queue and history entries, 3 AC3 Forge job(s) and "
                      "2 revert point(s) removed. Settings are kept, and the next scan reads every file as new"]


def test_a_refused_clear_says_nothing(db, said, monkeypatch):
    monkeypatch.setattr(scan_routes, "_scan_running", True)
    with pytest.raises(HTTPException):
        settings_routes.clear_database(db)
    assert said() == []


def test_clearing_the_queue_says_how_many_were_waiting(api, db, said):
    files = _files(db, 4)
    db.add_all([QueueItem(file_id=f.id, status=s) for f, s in
                zip(files, ("pending", "pending", "pending", "success"))])
    db.commit()
    assert api.delete("/api/queue/").json() == {"cancelled": 3}
    assert said() == ["Queue cleared: 3 waiting job(s) cancelled"]


def test_clearing_the_dry_runs_says_how_many_there_were(api, db, said):
    files = _files(db, 3)
    db.add_all([QueueItem(file_id=f.id, status=s) for f, s in zip(files, ("dry_run", "dry_run", "success"))])
    db.commit()
    assert api.delete("/api/queue/dry-run").json() == {"cleared": 2}
    assert said() == ["Dry-run previews cleared: 2"]
