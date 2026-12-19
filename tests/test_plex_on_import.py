"""
An import that no job will change is shown to Plex at once.

Plex hears about a file at the end of a job that succeeded. Someone who has
removed Plex's own connection from Sonarr or Radarr, as the Enable Plex
Notifications setting suggests, relies on that alone, so an import that never
got such a job never reached Plex: one that needed no changes, or one the
exclude settings match. Each stayed out of Plex until Plex's own periodic
scan found it. They now get the folder refresh a job sends, once the queue
attempt has run (webhooks._tell_plex_if_unchanged).

An import that will be processed is still left to its job, so Plex does not
index the original first and then need to read the file again. And nothing
is sent while dry run is on, whatever the import needed: dry run sends
nothing to Plex, Sonarr or Radarr. It briefly did here, for every import
while dry run was on, which is not what anyone running a dry run expects.

These drive the real Sonarr handler, debounce and queue against a
file-backed database, as test_webhook_intake.py does, with the probe
stubbed and the Plex call recorded rather than sent.

Verified by mutation, 6 applied, 6 killed. Five survived the whole suite
without this file: excluded imports not told; an earlier skip of the same
path counting as this one; every import without a fresh skip told, a queued
one or a failed probe included; the debounce never asking; and an import
telling Plex while dry run is on. The sixth, Plex told with its notifications
off, was already killed by test_post_job_notify.py through the settings check
this shares with the post-job notification, and is killed here too.

The first version told Plex about every import while dry run was on, and
checked separately whether the import had been queued. The first is gone.
The second turned out to change nothing: an import with a job writes no
fresh skipped row, so the fresh-skip check already left it alone, and
removing the queued check survived every test. It was taken out rather than kept as
code nothing can pin.

An import is now ignored while no Media Library Paths are set, and the
fixture sets one for its library; every test above ran with none, which was
incidental to what each asks. The last test pins that an ignored import is
not shown to Plex either. Its mutations are recorded in
test_webhook_intake.py, where the check's own tests are.

An import held for its file's hard links is the one queued import that is
told, as its job may be weeks away. Its mutation is recorded in
test_hard_linked_files.py with the rest of that change's. What says a job is
held moved to hard_links.job_is_held later, with two mutations of its own, 8
applied, 8 killed. Taking any waiting job for a held one was already killed
here. Taking one that had been cancelled for it survived the whole suite, and is
killed by the test of that.
"""
import asyncio
import json
import logging
import os
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.database.session as session_module
from app.api.routes import webhooks
from app.config import settings as app_settings
from app.core import scanner
from app.core.probe import ProbeError
from app.database.models import AppSetting, Base, QueueItem, WebhookIntake

PLEX_ON = {
    "plex_enabled":       True,
    "plex_url":           "http://plex:32400/",
    "plex_token":         "PLEX-TOKEN",
    "plex_path_mappings": ["/media=/data"],
}
PLEX_CALL = ("http://plex:32400", "PLEX-TOKEN", ["/media=/data"])


def _probe_mkv():
    """H.264 and one English AAC track in MKV. The defaults remux it to MP4;
    with prefer_mp4_container off it needs nothing."""
    return {"format": {"format_name": "matroska,webm", "duration": "1.0"},
            "streams": [
                {"index": 0, "codec_type": "video", "codec_name": "h264"},
                {"index": 1, "codec_type": "audio", "codec_name": "aac",
                 "channels": 2, "tags": {"language": "eng"},
                 "disposition": {"default": 1}},
            ]}


class _Request:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


@pytest.fixture
def lib(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'remuxarr.db'}",
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(webhooks, "SessionLocal", factory)
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    monkeypatch.setattr(scanner, "probe_file", lambda *_a, **_kw: _probe_mkv())
    monkeypatch.setattr(app_settings, "WEBHOOK_DEBOUNCE_SECONDS", 0.05)
    monkeypatch.setattr(webhooks, "_pending", {})

    told = []
    monkeypatch.setattr(webhooks, "notify_plex_new_file",
                        lambda url, token, mappings, path:
                        told.append(((url, token, mappings), path)))

    folder = tmp_path / "tv" / "Show" / "Season 01"
    folder.mkdir(parents=True)
    # The library this fixture's files live in. A webhook import is
    # ignored when no Media Library Paths are set, and every install that
    # sends one has its library there.
    with factory() as db:
        db.merge(AppSetting(key="scan_paths", value=json.dumps([str(tmp_path / "tv")])))
        db.commit()

    def media(name="Show - S01E01.mkv"):
        f = folder / name
        f.write_bytes(b"\0" * 64)
        return str(f)

    def settings(**values):
        with factory() as db:
            for key, value in values.items():
                db.merge(AppSetting(key=key, value=json.dumps(value)))
            db.commit()

    def items():
        with factory() as db:
            return [(i.status, i.is_dry_run) for i in db.query(QueueItem).order_by(QueueItem.id)]

    def rows():
        with factory() as db:
            return db.query(WebhookIntake).count()

    def import_(path):
        """Sonarr's webhook for path, waited out to the end of its timer."""
        monkeypatch.setattr(webhooks, "_lock", asyncio.Lock())

        async def go():
            await webhooks.sonarr_webhook(_Request({
                "eventType": "Download", "series": {"id": 7},
                "episodeFile": {"path": path}}))
            await _until(lambda: not webhooks._pending and not rows())

        asyncio.run(go())

    yield SimpleNamespace(media=media, settings=settings, items=items,
                          import_=import_, told=told)
    engine.dispose()


async def _until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "timed out waiting"
        await asyncio.sleep(0.02)


# ── Told at once ─────────────────────────────────────────────────────────────

def test_an_import_that_needs_no_changes_is_shown_to_plex(lib):
    lib.settings(dry_run_mode=False, prefer_mp4_container=False, **PLEX_ON)
    path = lib.media()

    lib.import_(path)

    assert lib.items() == [("skipped", False)]
    assert lib.told == [(PLEX_CALL, path)]


def test_an_excluded_import_is_shown_to_plex(lib):
    lib.settings(dry_run_mode=False, **PLEX_ON)
    path = lib.media("Show - S01E01-trailer.mkv")

    lib.import_(path)

    assert lib.items() == [], "the trailer was not excluded"
    assert lib.told == [(PLEX_CALL, path)]


@pytest.mark.parametrize("name,prefer_mp4,expected", [
    ("Show - S01E01.mkv", False, [("skipped", False)]),
    ("Show - S01E01-trailer.mkv", True, []),
    ("Show - S01E01.mkv", True, [("pending", True)]),
], ids=["needs no changes", "excluded", "a dry-run job"])
def test_nothing_is_sent_while_dry_run_is_on(lib, name, prefer_mp4, expected):
    """
    Dry run sends nothing to Plex, Sonarr or Radarr, whatever it decides
    about a file: it is for watching what Remuxarr would do before trusting
    it. The import reaches Plex through Plex's own scan, as it always has.
    """
    lib.settings(dry_run_mode=True, prefer_mp4_container=prefer_mp4, **PLEX_ON)
    path = lib.media(name)

    lib.import_(path)

    assert lib.items() == expected
    assert lib.told == []


# ── Left to the job, or not told at all ──────────────────────────────────────

def test_an_import_a_job_will_change_waits_for_the_job(lib):
    """Told now, Plex would index the original and then have to re-read the
    file once the job had changed it. Dry run is on by default, so turned
    off here."""
    lib.settings(dry_run_mode=False, **PLEX_ON)
    path = lib.media()

    lib.import_(path)

    assert lib.items() == [("pending", False)]
    assert lib.told == []


@pytest.mark.parametrize("held", [True, False], ids=["held", "not held"])
def test_an_import_held_for_its_hard_links_is_shown_to_plex(lib, caplog, held):
    """
    Its job runs once the download has stopped seeding, and the file is there
    to be watched until then. With the setting off the same linked file is
    one more import its job will tell Plex about.
    """
    lib.settings(dry_run_mode=False, hold_hard_linked_files=held, **PLEX_ON)
    path = lib.media()
    os.link(path, path + ".download")

    with caplog.at_level(logging.INFO, logger="app.api.routes.webhooks"):
        lib.import_(path)

    assert lib.items() == [("pending", False)]
    assert lib.told == ([(PLEX_CALL, path)] if held else [])
    assert any("no job will change yet (its job waits" in r.getMessage()
               for r in caplog.records) is held


def test_a_job_cancelled_while_held_does_not_count_as_held(lib):
    """It keeps the flag. The same name imported again, with no link this
    time, has a job that will run and tell Plex itself."""
    lib.settings(dry_run_mode=False, hold_hard_linked_files=True, **PLEX_ON)
    path = lib.media()
    os.link(path, path + ".download")
    lib.import_(path)
    assert lib.told == [(PLEX_CALL, path)], "fixture changed"
    with webhooks.SessionLocal() as db:
        db.query(QueueItem).update({"status": "cancelled"})
        db.commit()
    os.unlink(path + ".download")

    lib.import_(path)

    assert lib.items() == [("cancelled", False), ("pending", False)]
    assert lib.told == [(PLEX_CALL, path)]


def test_nothing_is_sent_with_plex_notifications_off(lib):
    """Set up in full but switched off, so the switch alone decides."""
    lib.settings(dry_run_mode=False, prefer_mp4_container=False,
                 **{**PLEX_ON, "plex_enabled": False})
    path = lib.media()

    lib.import_(path)

    assert lib.items() == [("skipped", False)]
    assert lib.told == []


def test_an_earlier_skip_is_not_this_import(lib, monkeypatch):
    """
    Sonarr replaces an episode that needed no changes, and the new file
    cannot be probed. The skip on record describes the old file; nothing was
    decided about this one, so Plex is not told on the strength of it.
    """
    lib.settings(dry_run_mode=False, prefer_mp4_container=False, **PLEX_ON)
    path = lib.media()
    lib.import_(path)
    assert lib.told == [(PLEX_CALL, path)]

    def unreadable(*_a, **_kw):
        raise ProbeError("not a media file")

    monkeypatch.setattr(scanner, "probe_file", unreadable)
    time.sleep(0.01)
    lib.import_(path)

    assert lib.told == [(PLEX_CALL, path)], "the earlier skip was taken for this one"


def test_a_plex_failure_leaves_the_import_dealt_with(lib, monkeypatch):
    lib.settings(dry_run_mode=False, prefer_mp4_container=False, **PLEX_ON)
    path = lib.media()

    def down(*_a, **_kw):
        raise OSError("Plex is down")

    monkeypatch.setattr(webhooks, "notify_plex_new_file", down)
    lib.import_(path)

    assert lib.items() == [("skipped", False)]


def test_an_import_ignored_for_want_of_library_paths_is_not_shown_to_plex(lib):
    """
    With no Media Library Paths set, Remuxarr acts on no import at all,
    and telling Plex about one is acting on it. This file needs no
    changes, the case Plex would otherwise be told about at once.
    """
    lib.settings(dry_run_mode=False, prefer_mp4_container=False, scan_paths=[], **PLEX_ON)
    path = lib.media()

    lib.import_(path)

    assert lib.items() == []
    assert lib.told == []
