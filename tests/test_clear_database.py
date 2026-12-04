"""
The clear-database endpoint.

It had no test coverage at all, which is why the same omission has now
been made three times. Its own docstring records the first two:
PlexAnalyzeBacklog and AudioLanguageFlag were both left behind, both for
the same reason, and both found later. RevertPoint was the third — and the
first where the consequence is data corruption rather than a stale flag.

Why the omission keeps happening: SQLite's foreign keys are not enforced
(no PRAGMA foreign_keys=ON), so `ondelete="CASCADE"` on the model does
nothing and a forgotten table simply survives. Nothing fails. The rows sit
there with a file_id no media file answers to, and because SQLite reuses
rowids once a table is emptied, the next scanned file inherits that id and
silently adopts them.

For a language flag that is a wrong badge. For a revert point it is worse:
capture will extend the stale point, build a sidecar from another file's
manifest, and re-establish the sentinel against the wrong content — so
every later check passes and a revert writes a mux of two unrelated files.

The first test below is therefore derived from the schema rather than
written as a list, so the fourth table to reference media_files is covered
the day it is added.
"""
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from app.config import settings as app_settings
    from app.database.models import Base
    import app.database.session as session_mod
    from tests.conftest import memory_engine

    recycle = tmp_path / "recycle"
    recycle.mkdir()
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(recycle), raising=False)

    engine = memory_engine()
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    # Imported before the patch, deliberately. app.main pulls in the five
    # modules that do `from app.database.session import SessionLocal` at
    # module scope -- worker, scheduler, forge, routes.scan and
    # routes.webhooks -- and each binds its own copy at that first import.
    # Importing under the patch gave all five a permanent copy of this
    # fixture's in-memory factory: monkeypatch restores the attribute on
    # session_mod at teardown and cannot reach the copies, so they stayed
    # bound to a dead engine for the rest of the process. It only bit when
    # this module was the first to import app.main, which is why the full
    # suite was green while test_clear_database.py followed by
    # test_scan_and_cancellation.py failed on an unrelated assertion.
    #
    # The patch below is still needed and is unaffected by the move: the
    # path this endpoint reaches (revert_capture._load_existing_point)
    # imports SessionLocal inside the function, so it reads the patched
    # name at call time whatever the import order was.
    from app.main import app

    monkeypatch.setattr(session_mod, "SessionLocal", factory)

    app.dependency_overrides[session_mod.get_db] = lambda: factory()
    try:
        yield TestClient(app), factory(), recycle
    finally:
        app.dependency_overrides.clear()


def _populate(db, recycle):
    """One media file with a row in every table that references it."""
    from app.database.models import (
        Ac3ForgeJob, AudioLanguageFlag, MediaFile, PlannedAction,
        PlexAnalyzeBacklog, QueueItem, RenamedSidecar, RevertPoint,
        SubtitleLanguageFlag, Track,
    )

    media = MediaFile(path="/m/Show.mkv", filename="Show.mkv", directory="/m",
                      size=100, mtime=1.0, container="mkv")
    db.add(media)
    db.commit()

    item = QueueItem(file_id=media.id, status="completed")
    db.add(item)
    db.commit()

    sidecar = recycle / f"{media.id}_1.remuxarr_revert"
    sidecar.write_bytes(b"dropped tracks")

    db.add_all([
        PlannedAction(queue_item_id=item.id, action_type="drop",
                      description="drop track 2"),
        Track(file_id=media.id, stream_index=0, track_type="video"),
        Ac3ForgeJob(file_id=media.id, status="pending"),
        PlexAnalyzeBacklog(file_id=media.id, expected_language="eng"),
        AudioLanguageFlag(file_id=media.id, stream_index=1,
                          detected_language="dut"),
        SubtitleLanguageFlag(file_id=media.id, stream_index=2,
                             detected_language="und"),
        RevertPoint(file_id=media.id, sidecar_path=str(sidecar), sidecar_size=14,
                    manifest=json.dumps({"version": 2, "streams": []}),
                    original_path=media.path,
                    processed_size=100, processed_mtime=1.0),
        RenamedSidecar(file_id=media.id, original_path="/m/Show.en.srt",
                       renamed_path="/m/Show.eng.srt",
                       from_video_path=media.path, video_path="/m/Show.mp4"),
    ])
    db.commit()
    return media, sidecar


def test_every_table_referencing_media_files_is_wiped(client):
    """
    Derived from the schema, not from a list, so the next table to
    reference media_files is covered the day it is added rather than the
    day someone notices it survived.

    Unlike the scanner's equivalent there is no exemption here: detaching
    exists because a rename is indistinguishable from a deletion, and this
    endpoint carries no such ambiguity.
    """
    from sqlalchemy import text

    from app.database.models import Base, MediaFile

    api, db, recycle = client
    _populate(db, recycle)

    referencing = {
        table.name
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
        if fk.column.table.name == "media_files"
    }
    assert referencing, "metadata introspection found nothing — test is broken"

    # A table _populate never gave a row has nothing to leave behind, so
    # without this it passes whether or not the wipe deletes from it.
    # renamed_sidecars passed that way until _populate seeded it. The twin
    # in test_media_file_deletion.py has had the same check since b89c721.
    #
    # Verified by mutation, 10 applied, 10 killed, 8 of them only by this
    # check. Removing _populate's row for each of seven tables (queue_items
    # with its planned action, tracks, forge_jobs, plex_analyze_backlog,
    # audio_language_flags, subtitle_language_flags, renamed_sidecars)
    # survived this file before the check, and removing renamed_sidecars'
    # row together with its delete in clear_database survived the whole
    # suite. Already killed: the revert_points row, which the refusal and
    # sidecar tests below need, and a new table referencing media_files,
    # neither seeded nor deleted, which passed here but failed the twin.
    unseeded = [
        name for name in referencing
        if db.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar() == 0
    ]
    assert not unseeded, (
        f"tables reference media_files but _populate never seeds them: "
        f"{sorted(unseeded)} — add them to _populate"
    )

    assert api.post("/api/settings/clear-database").status_code == 200

    leftovers = {
        name: db.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar()
        for name in referencing
    }
    orphaned = {n: c for n, c in leftovers.items() if c}
    assert not orphaned, (
        f"rows left behind referencing a wiped media file: {orphaned} — "
        f"clear_database needs a delete for each"
    )
    assert db.query(MediaFile).count() == 0


def test_wiping_removes_the_sidecars_too(client):
    """
    The rows are the only record of where the sidecars are. Deleting them
    without unlinking leaks the recycle volume until the retention sweep's
    orphan pass ages the files out an hour later.
    """
    api, db, recycle = client
    _media, sidecar = _populate(db, recycle)

    api.post("/api/settings/clear-database")

    assert not sidecar.exists(), "sidecar left on the recycle volume"


def test_a_wiped_revert_point_cannot_be_adopted_by_a_reused_id(client, tmp_path):
    """
    The consequence that makes this table different from the others.

    SQLite reuses rowids once a table is emptied, so the next scanned file
    gets the id the stale point still holds. If the point survived, capture
    would find it, judge it usable, and extend it — building a sidecar from
    a different file's manifest and re-establishing the sentinel against
    the wrong content, so every check afterwards passes.
    """
    from app.core.revert_capture import _load_existing_point
    from app.database.models import MediaFile

    api, db, recycle = client
    _populate(db, recycle)
    api.post("/api/settings/clear-database")

    replacement = tmp_path / "Unrelated.mkv"
    replacement.write_bytes(b"a completely different film")
    stat = replacement.stat()
    media = MediaFile(path=str(replacement), filename="Unrelated.mkv",
                      directory=str(tmp_path), size=stat.st_size,
                      mtime=stat.st_mtime, container="mkv")
    db.add(media)
    db.commit()

    assert media.id == 1, "expected SQLite to reuse the id — test premise gone"
    assert _load_existing_point(media.id, str(replacement)) is None


def test_settings_survive_the_wipe(client):
    """
    The endpoint's whole contract: scanned-file data goes, configuration
    stays. Deleting a table too many is as bad as too few.
    """
    from app.database.models import AppSetting

    api, db, recycle = client
    db.add(AppSetting(key="keep_audio_languages", value=json.dumps(["eng"])))
    db.commit()

    api.post("/api/settings/clear-database")

    assert db.query(AppSetting).count() == 1


# ── Refused while something is running ───────────────────────────────────────
#
# Each of these went on writing after a wipe. A job finishing afterwards
# recorded its revert point under the file id it started with; the next file
# scanned was given that id, and the Recycle Bin listed the point under it.
#
# Verified by mutation, 7 applied, 7 killed. Each of the four checks removed,
# pending queue items counted as running, and the check made outside
# CLAIM_LOCK survived the suite as it stood. The seventh, pending and
# undo_pending forge runs counted as running, was already killed: _populate
# adds a pending forge run, so every wipe test above was refused.

def _queue_processing(db, media):
    from app.database.models import QueueItem

    db.add(QueueItem(file_id=media.id, status="processing"))
    db.commit()


def _forge_processing(db, media):
    from app.database.models import Ac3ForgeJob

    db.add(Ac3ForgeJob(file_id=media.id, status="processing"))
    db.commit()


def _reverting(db, media, monkeypatch):
    from app.core import revert_lock

    monkeypatch.setattr(revert_lock, "_status", {"point_id": 1, "path": media.path})


def _scanning(db, media, monkeypatch):
    from app.api.routes import scan as scan_route

    monkeypatch.setattr(scan_route, "_scan_running", True)


@pytest.mark.parametrize("start, named", [
    (lambda db, media, _mp: _queue_processing(db, media), "a job"),
    (lambda db, media, _mp: _forge_processing(db, media), "an AC3 Forge run"),
    (_reverting, "a revert"),
    (_scanning, "a scan"),
], ids=["job", "forge", "revert", "scan"])
def test_the_wipe_is_refused_while_work_is_running(client, monkeypatch, start, named):
    from app.database.models import MediaFile, RevertPoint

    api, db, recycle = client
    media, sidecar = _populate(db, recycle)
    start(db, media, monkeypatch)

    r = api.post("/api/settings/clear-database")

    assert r.status_code == 409
    assert r.json()["detail"] == (f"The database can't be cleared while {named} "
                                  f"is running. Try again once it has finished.")
    db.expire_all()
    assert db.query(MediaFile).count() == 1
    assert db.query(RevertPoint).count() == 1
    assert sidecar.exists(), "a refused wipe deleted a sidecar"


def test_everything_running_is_named(client, monkeypatch):
    api, db, recycle = client
    media, _sidecar = _populate(db, recycle)
    _queue_processing(db, media)
    _forge_processing(db, media)
    _reverting(db, media, monkeypatch)
    _scanning(db, media, monkeypatch)

    r = api.post("/api/settings/clear-database")

    assert r.status_code == 409
    assert r.json()["detail"] == (
        "The database can't be cleared while a job, an AC3 Forge run, a revert "
        "and a scan are running. Try again once they have finished.")


def test_waiting_jobs_do_not_stop_the_wipe(client):
    """Pending jobs and forge runs are among what it removes."""
    from app.database.models import Ac3ForgeJob, MediaFile, QueueItem

    api, db, recycle = client
    media, _sidecar = _populate(db, recycle)  # adds a pending forge run
    db.add_all([QueueItem(file_id=media.id, status="pending"),
                Ac3ForgeJob(file_id=media.id, status="undo_pending")])
    db.commit()

    assert api.post("/api/settings/clear-database").status_code == 200

    db.expire_all()
    assert db.query(QueueItem).count() == 0
    assert db.query(Ac3ForgeJob).count() == 0
    assert db.query(MediaFile).count() == 0


def test_a_job_claimed_while_the_wipe_waits_is_seen(client):
    """
    The queue and the forge claim under CLAIM_LOCK, and so does the wipe,
    so a job cannot be claimed between the check that found nothing running
    and the delete. Here the lock is held while a clear is sent and a job is
    claimed before letting go: the clear has to wait for the lock, then see
    the job. Checked outside the lock, it wiped first and answered 200.
    """
    import threading

    from app.core import revert_lock
    from app.database.models import MediaFile, QueueItem

    api, db, recycle = client
    media, _sidecar = _populate(db, recycle)
    db.add(QueueItem(file_id=media.id, status="pending"))
    db.commit()

    answer = {}
    with revert_lock.CLAIM_LOCK:
        sender = threading.Thread(
            target=lambda: answer.update(r=api.post("/api/settings/clear-database")))
        sender.start()
        sender.join(0.5)
        assert sender.is_alive(), "the clear did not wait for the claim lock"
        db.query(QueueItem).filter(QueueItem.status == "pending") \
          .update({"status": "processing"})
        db.commit()
    sender.join(10)

    assert answer["r"].status_code == 409
    db.expire_all()
    assert db.query(MediaFile).count() == 1
