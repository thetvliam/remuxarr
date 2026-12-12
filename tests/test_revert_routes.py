"""
Revert API routes.

Two things carry real risk here and the rest is plumbing.

Concurrency. A revert rewrites a media file through a staged swap, and so
does the worker. If both run on one file the loser's output silently
replaces the winner's, and the result is whichever finished second — with
a revert point and a queue item that both now describe a file that never
existed. Nothing downstream can detect that, so it has to be refused up
front: one revert at a time, and never on a file the queue is holding.

Consent. Attaching a detached point to a file that cannot be confirmed is
the one place a user can overrule a safety check. The route must not be
able to do it by accident, and a refusal has to carry the reasons — the
user is choosing from a list, and a bare "no" just sends them to try the
next point at random.

The restore endpoint returns as soon as the work is RUNNING, so the tests
assert what it refuses and what it starts, not what it produces. What it
produces is tested against real files in test_revert_execution.py.

Verified by mutation, 33 applied, 33 killed:

  • Single-flight check removed                      → killed
  • Flag not rolled back when the thread fails to
    start                                             → killed
  • Flag not cleared when the revert finishes         → killed
  • Active-queue-item check removed                   → killed
  • Active check narrowed to "processing" only        → killed
  • Active check widened to every queue state         → killed
  • Detached point accepted for restore               → killed
  • confirm_mismatch defaulting to True               → killed
  • Attach refusal returning no reasons               → killed
  • Discard leaving the sidecar on the volume         → killed
  • Empty-bin ignoring detached_only                  → killed

Added with restore_destination, both surviving the suite before it:

  • restore_path reporting the recorded path          → killed
  • Listing skipping the destination collision check  → killed

Added with the forge as a third writer (TestOneWriterPerFile), all of them
surviving the suite as it stood first:

  • Queue claim ignoring a forge run in progress     → killed
  • Queue claim held back by any forge job, finished
    ones included                                    → killed
  • Forge claim ignoring the file being reverted     → killed
  • Forge claim ignoring a queue job in progress     → killed
  • Forge claim held back by any queue item          → killed
  • Revert ignoring the forge queue                  → killed
  • Revert missing a pending forge job               → killed
  • Revert missing a processing forge job            → killed
  • Revert missing an undo_pending forge job         → killed
  • Revert held back by a finished forge job         → killed
  • Queue claim outside CLAIM_LOCK                   → killed
  • Forge claim outside CLAIM_LOCK                   → killed
  • Revert's checks and acquire outside CLAIM_LOCK   → killed

The last three are killed by tests that pin the mechanism, the lock being
held at commit and at acquire, rather than by a race: the window is too
narrow to hit on purpose.

Added with the notification after a revert (TestNotifyAfterRevert), all
surviving the suite as it stood first:

  • No announcement after a successful revert       → killed
  • An announcement after a failed one too          → killed
  • The announcement made while the file is locked  → killed
  • The coroutine left open when it cannot be
    scheduled                                       → killed

Two for whether a point stores tracks, each surviving this file and
test_revert_match.py first: the attached listing, and the unmatched one,
always saying it does. Both killed by
test_the_listing_says_whether_each_point_stores_tracks. (They took the
count to 32; the header still said 30 until the next one was added.)

One for the client fixture waiting for a revert its test started, which
it once did not: three tests ended with the revert still running, and
its release() landed in the next test. Leaving the wait out survived three
full parallel runs with conftest's thread guard in place, as those
reverts often ended in time; it is killed by
test_the_fixture_waits_for_a_revert_the_test_started, whose revert is
slowed so that it outlasts the test.

No equivalent mutants.
"""
import json
import threading

import pytest

from app.core import revert_lock
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The app wired to an isolated database and a mounted recycle volume."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from sqlalchemy.orm import sessionmaker

    from app.config import settings as app_settings
    from app.database.models import Base
    import app.database.session as session_mod
    from tests.engine_disposal import dispose_after_test

    recycle = tmp_path / "recycle"
    recycle.mkdir()
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(recycle), raising=False)

    # StaticPool, and it is not optional: every new connection to
    # "sqlite://" gets its OWN empty database, and the TestClient opens a
    # session per request. Without it create_all runs against one
    # throwaway connection and every request then reports "no such table".
    engine = dispose_after_test(create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    ))
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(session_mod, "SessionLocal", factory)

    # Reset the revert lock: it is process-wide state that outlives any
    # single test, and a test that left it held would 409 every test after
    # it. release() rather than monkeypatch because acquire() mutates the
    # module's own globals, which monkeypatch would not restore.
    #
    # On the way out as well as in. Released only here, eleven of these
    # tests could end with the lock held, all but one naming file 1, and
    # the next test in this file always cleared it, so a serial run never
    # showed it. Under
    # pytest-xdist the next test in a worker can come from any module, and
    # every test database numbers its files from 1: the worker and AC3
    # Forge stepped round that file's jobs, so test_timecode_track and
    # test_track_regions failed waiting for a job that was never claimed.
    # conftest's guard fails any test that ends with the lock held.
    revert_lock.release()

    from app.main import app

    app.dependency_overrides[session_mod.get_db] = lambda: factory()
    already_running = {t for t in threading.enumerate() if t.name == "remuxarr-revert"}
    try:
        yield TestClient(app), factory(), recycle
    finally:
        # Wait for any revert the test started before putting anything
        # back. Three tests here checked only restore()'s response and
        # ended with its thread still going; it ran on into the next test
        # and released that test's revert lock (conftest's
        # _the_tests_revert_threads_have_ended fails a test that does so).
        for thread in threading.enumerate():
            if thread.name == "remuxarr-revert" and thread not in already_running:
                thread.join(10)
        app.dependency_overrides.clear()
        revert_lock.release()


_seq = iter(range(1, 1000))


def _seed(db, recycle, *, detached=False, with_sidecar=True):
    """
    A media file and its revert point. Paths are unique per call because
    media_files.path is UNIQUE — tests that seed twice are seeding two
    different files, not the same one twice.
    """
    from app.database.models import MediaFile, RevertPoint

    n = next(_seq)
    path = f"/m/Show{n}.mkv"
    media = MediaFile(path=path, filename=f"Show{n}.mkv", directory="/m",
                      size=100, mtime=1.0, container="mkv")
    db.add(media)
    db.commit()

    sidecar = recycle / f"{media.id}_1.remuxarr_revert"
    if with_sidecar:
        sidecar.write_bytes(b"dropped tracks")

    point = RevertPoint(
        file_id=None if detached else media.id,
        sidecar_path=str(sidecar), sidecar_size=14,
        manifest=json.dumps({"version": 2, "streams": [], "duration": 60.0}),
        original_path=path, original_container="mkv",
        processed_size=100, processed_mtime=1.0,
    )
    db.add(point)
    db.commit()
    return media, point, sidecar


def _queue(db, media, status):
    from app.database.models import QueueItem

    db.add(QueueItem(file_id=media.id, status=status))
    db.commit()


# ── Listing ──────────────────────────────────────────────────────────────────

def test_attached_and_detached_are_returned_separately(client):
    """
    Mixed into one list with a flag, a UI ends up offering Revert on a
    point that has no file to revert. They support different actions, so
    they arrive as different lists.
    """
    api, db, recycle = client
    _seed(db, recycle)
    _seed(db, recycle, detached=True)

    body = api.get("/api/revert/").json()

    assert len(body["attached"]) == 1
    assert len(body["detached"]) == 1
    assert body["attached"][0]["current_path"].startswith("/m/Show")


def test_the_listing_says_whether_each_point_stores_tracks(client):
    """
    A point that stores no tracks (a conversion or a retag that removed
    none) has no sidecar, and the Recycle Bin says so in place of a size of
    0 B, which read as a point with nothing left in it. Attached and
    unmatched points come from two places (list_detached), each saying so.
    """
    api, db, recycle = client
    for detached in (False, True):
        _seed(db, recycle, detached=detached)
        _media, empty, _sidecar = _seed(db, recycle, detached=detached, with_sidecar=False)
        empty.sidecar_path, empty.sidecar_size = None, 0
    db.commit()

    body = api.get("/api/revert/").json()

    for kind in ("attached", "detached"):
        assert sorted(p["stores_tracks"] for p in body[kind]) == [False, True], kind


def test_listing_reports_whether_the_recycle_volume_is_mounted(client,
                                                               monkeypatch,
                                                               tmp_path):
    """
    An empty list means two very different things — nothing kept yet, or
    the volume was never mounted. The UI cannot tell them apart without
    this and would show "no revert points" to someone whose bin is simply
    not plugged in.
    """
    api, _db, _recycle = client
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(tmp_path / "gone"),
                        raising=False)

    body = api.get("/api/revert/").json()

    assert body["recycle_bin_ready"] is False
    assert "mounted" in body["recycle_bin_reason"]


# ── Restorability in the listing ─────────────────────────────────────────────

def test_a_usable_point_is_listed_as_restorable(client, tmp_path):
    api, db, recycle = client
    from app.database.models import MediaFile, RevertPoint

    media_file = tmp_path / "Live.mkv"
    media_file.write_bytes(b"processed output")
    stat = media_file.stat()

    media = MediaFile(path=str(media_file), filename="Live.mkv",
                      directory=str(tmp_path), size=stat.st_size,
                      mtime=stat.st_mtime, container="mkv")
    db.add(media)
    db.commit()
    sidecar = recycle / "live.remuxarr_revert"
    sidecar.write_bytes(b"stored tracks")
    db.add(RevertPoint(file_id=media.id, sidecar_path=str(sidecar),
                       sidecar_size=1, manifest="{}", original_path=str(media_file),
                       processed_size=stat.st_size, processed_mtime=stat.st_mtime))
    db.commit()

    entry = api.get("/api/revert/").json()["attached"][0]

    assert entry["restorable"] is True
    assert entry["blocked_reason"] is None


def test_a_changed_file_is_listed_as_not_restorable(client, tmp_path):
    """
    Sonarr upgrading the episode is the everyday case. The entry stays —
    the stored tracks are still there and still take up space, so it has
    to be visible to be discarded — but offering Revert on it produces a
    refusal the user cannot explain. The reason travels with the row.
    """
    api, db, recycle = client
    from app.database.models import MediaFile, RevertPoint

    media_file = tmp_path / "Upgraded.mkv"
    media_file.write_bytes(b"a different release entirely")
    stat = media_file.stat()

    media = MediaFile(path=str(media_file), filename="Upgraded.mkv",
                      directory=str(tmp_path), size=stat.st_size,
                      mtime=stat.st_mtime, container="mkv")
    db.add(media)
    db.commit()
    sidecar = recycle / "upgraded.remuxarr_revert"
    sidecar.write_bytes(b"stored tracks")
    db.add(RevertPoint(file_id=media.id, sidecar_path=str(sidecar),
                       sidecar_size=1, manifest="{}", original_path=str(media_file),
                       processed_size=stat.st_size + 4096,
                       processed_mtime=stat.st_mtime))
    db.commit()

    entry = api.get("/api/revert/").json()["attached"][0]

    assert entry["restorable"] is False
    assert "changed size" in entry["blocked_reason"]


def test_the_listing_and_the_revert_agree(client, tmp_path):
    """
    Both call the same function, and this is what that buys. Written
    twice they drift, and the drift is invisible in the direction that
    matters: the list keeps offering Revert on entries the revert then
    refuses, so the button looks broken rather than the file looking
    changed.
    """
    api, db, recycle = client
    from app.database.models import MediaFile, RevertPoint

    media_file = tmp_path / "Upgraded.mkv"
    media_file.write_bytes(b"a different release entirely")
    stat = media_file.stat()

    media = MediaFile(path=str(media_file), filename="Upgraded.mkv",
                      directory=str(tmp_path), size=stat.st_size,
                      mtime=stat.st_mtime, container="mkv")
    db.add(media)
    db.commit()
    sidecar = recycle / "agree.remuxarr_revert"
    sidecar.write_bytes(b"stored tracks")
    point = RevertPoint(file_id=media.id, sidecar_path=str(sidecar),
                        sidecar_size=1, manifest="{}",
                        original_path=str(media_file),
                        processed_size=stat.st_size + 4096,
                        processed_mtime=stat.st_mtime)
    db.add(point)
    db.commit()

    entry = api.get("/api/revert/").json()["attached"][0]

    from app.core.revert_restore import restore_revert_point
    import asyncio

    outcome = asyncio.run(restore_revert_point(point.id))

    assert entry["restorable"] is False
    assert outcome.success is False
    assert entry["blocked_reason"] == outcome.error


# ── Restore: what it refuses ─────────────────────────────────────────────────

def _live_point(db, recycle, media_file, original_path):
    """A usable point on `media_file`, captured when it lived at `original_path`."""
    from app.database.models import MediaFile, RevertPoint

    media_file.write_bytes(b"processed output")
    stat = media_file.stat()
    media = MediaFile(path=str(media_file), filename=media_file.name,
                      directory=str(media_file.parent), size=stat.st_size,
                      mtime=stat.st_mtime, container=media_file.suffix[1:])
    db.add(media)
    db.commit()
    sidecar = recycle / f"{media.id}.remuxarr_revert"
    sidecar.write_bytes(b"stored tracks")
    db.add(RevertPoint(file_id=media.id, sidecar_path=str(sidecar),
                       sidecar_size=1, manifest="{}",
                       original_path=str(original_path),
                       processed_size=stat.st_size,
                       processed_mtime=stat.st_mtime))
    db.commit()


def test_the_listing_says_where_a_revert_will_write(client, tmp_path):
    """
    The row tells the user what name the file will come back under, so the
    listing has to give the name the revert will actually use: the current
    one with the original extension, not the one recorded at capture. This
    file was renamed after the job that turned it into an MP4.
    """
    api, db, recycle = client
    _live_point(db, recycle, tmp_path / "New Name.mp4",
                original_path=tmp_path / "Old Name.mkv")

    entry = api.get("/api/revert/").json()["attached"][0]

    assert entry["restore_path"] == str(tmp_path / "New Name.mkv")
    assert entry["restorable"] is True


def test_a_point_whose_revert_would_overwrite_a_file_is_not_offered(client, tmp_path):
    """
    The revert refuses when another file already sits where it would
    write. The list has to know that too, or it offers a Revert button the
    revert then turns down.
    """
    api, db, recycle = client
    _live_point(db, recycle, tmp_path / "Show.mp4",
                original_path=tmp_path / "Show.mkv")
    (tmp_path / "Show.mkv").write_bytes(b"a different file the user has")

    entry = api.get("/api/revert/").json()["attached"][0]

    assert entry["restorable"] is False
    assert "Show.mkv" in entry["blocked_reason"]


def test_restoring_a_detached_point_is_refused(client):
    api, db, recycle = client
    _media, point, _sidecar = _seed(db, recycle, detached=True)

    r = api.post(f"/api/revert/{point.id}/restore/")

    assert r.status_code == 409
    assert "not attached" in r.json()["detail"]


def test_restoring_an_unknown_point_is_a_404(client):
    api, _db, _recycle = client

    assert api.post("/api/revert/999/restore/").status_code == 404


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_restoring_a_file_the_queue_is_holding_is_refused(client, status):
    """
    The dangerous one. Both the worker and revert write through a staged
    swap, so two writers on one path means the second silently replaces
    the first — and nothing downstream can detect it afterwards.

    "pending" counts as well as "processing": the worker may pick the job
    up at any moment, and a revert that starts first simply loses the race
    a few seconds later.
    """
    api, db, recycle = client
    media, point, _sidecar = _seed(db, recycle)
    _queue(db, media, status)

    r = api.post(f"/api/revert/{point.id}/restore/")

    assert r.status_code == 409
    assert status in r.json()["detail"]


def test_a_finished_queue_item_does_not_block_a_revert(client):
    """
    Every processed file has a completed queue item. Treating those as
    active would make revert impossible for exactly the files that have
    something to revert.
    """
    api, db, recycle = client
    media, point, _sidecar = _seed(db, recycle)
    _queue(db, media, "completed")

    started = api.post(f"/api/revert/{point.id}/restore/")

    assert started.status_code == 200


def test_the_fixture_waits_for_a_revert_the_test_started(client, monkeypatch):
    """
    The client fixture waits for a revert its test started. Whether the
    three tests that start one end with it still running depends on
    timing: in a full parallel run they often finished in time, so leaving
    the wait out passed. Slowed here, the revert outlasts the test every
    time, and conftest's guard fails the test unless the fixture waited.
    """
    import time

    import app.api.routes.revert as revert_routes

    api, db, recycle = client
    _media, point, _sidecar = _seed(db, recycle)
    real = revert_routes._run_revert

    def slow(*args):
        time.sleep(0.3)
        real(*args)

    monkeypatch.setattr(revert_routes, "_run_revert", slow)

    assert api.post(f"/api/revert/{point.id}/restore/").status_code == 200
    assert any(t.name == "remuxarr-revert" for t in threading.enumerate())


def test_a_second_revert_is_refused_while_one_is_running(client, monkeypatch):
    api, db, recycle = client

    _media, point, _sidecar = _seed(db, recycle)
    revert_lock.acquire(file_id=999, point_id=999, path="/media/other.mkv")

    r = api.post(f"/api/revert/{point.id}/restore/")

    assert r.status_code == 409
    assert "already running" in r.json()["detail"]


def test_the_running_flag_is_released_when_the_thread_cannot_start(client,
                                                                   monkeypatch):
    """
    The lifecycle contract scan.py documents: whoever sets the flag either
    hands it to a thread that clears it, or clears it themselves on every
    other exit. Without the rollback one failure wedges every future
    revert behind a 409 until the container restarts.
    """
    api, db, recycle = client
    import app.api.routes.revert as revert_routes

    _media, point, _sidecar = _seed(db, recycle)

    def boom(*_a, **_k):
        raise RuntimeError("cannot spawn")

    monkeypatch.setattr(revert_routes.threading, "Thread", boom)

    with pytest.raises(RuntimeError):
        api.post(f"/api/revert/{point.id}/restore/")

    assert revert_lock.is_running() is False


def test_a_completed_revert_releases_the_flag(client, monkeypatch):
    api, db, recycle = client
    import app.api.routes.revert as revert_routes

    _media, point, _sidecar = _seed(db, recycle)
    monkeypatch.setattr(revert_routes, "restore_revert_point", None)

    # Drive the worker body directly: the thread is what clears the flag,
    # and a test that only calls the route races it.
    revert_lock.acquire(file_id=point.file_id, point_id=point.id, path="/m/a.mkv")
    revert_routes._run_revert(point.id, point.file_id, loop=_DummyLoop())

    assert revert_lock.is_running() is False
    assert revert_lock.reverting_file_id() is None


class _DummyLoop:
    """Absorbs the completion broadcast without a running event loop."""

    def call_soon_threadsafe(self, *_a, **_k):
        return None


@pytest.fixture(autouse=True)
def _no_broadcast(monkeypatch):
    """
    Swallow the completion broadcast.

    Patches broadcast_threadsafe, the helper revert.py actually calls, and
    not asyncio.run_coroutine_threadsafe underneath it. Patching the inner
    call is what this used to do, and it left the stub responsible for
    closing a coroutine it had been handed — a responsibility a stub kept
    forgetting, and one it could not honour at all once a real worker
    thread outlived the test and reached the unpatched original after
    teardown. The helper's signature takes a plain dict, so there is no
    coroutine here to leak.
    """
    import app.api.routes.revert as revert_routes

    monkeypatch.setattr(revert_routes, "broadcast_threadsafe",
                        lambda _payload, _loop: None)
    # And the Sonarr/Radarr/Plex notification after a successful revert,
    # at its plain-argument helper for the same reason.
    monkeypatch.setattr(revert_routes, "_announce_revert",
                        lambda _file_id, _path, _loop: None)


# ── Attach ───────────────────────────────────────────────────────────────────

def test_attaching_forwards_the_refusal_reasons(client, monkeypatch):
    """
    A refusal the user cannot act on is a refusal that sends them to try
    the next point at random.
    """
    api, db, recycle = client
    import app.api.routes.revert as revert_routes
    from app.core.revert_match import AttachOutcome, INCOMPATIBLE

    media, point, _sidecar = _seed(db, recycle, detached=True)
    monkeypatch.setattr(
        revert_routes, "attach",
        lambda *_a, **_k: AttachOutcome(False, tier=INCOMPATIBLE,
                                        error="does not belong",
                                        reasons=["runtime differs by 47s"]),
    )

    r = api.post(f"/api/revert/{point.id}/attach/", json={"file_id": media.id})

    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["tier"] == INCOMPATIBLE
    assert detail["reasons"] == ["runtime differs by 47s"]


def test_confirm_mismatch_defaults_to_false(client, monkeypatch):
    """
    The one place a user can overrule the safety check, so the route must
    not be able to do it by omission.
    """
    api, db, recycle = client
    import app.api.routes.revert as revert_routes
    from app.core.revert_match import AttachOutcome

    media, point, _sidecar = _seed(db, recycle, detached=True)
    seen = {}

    def fake(_pid, _fid, *, confirm_mismatch):
        seen["confirm"] = confirm_mismatch
        return AttachOutcome(True, tier="exact")

    monkeypatch.setattr(revert_routes, "attach", fake)

    api.post(f"/api/revert/{point.id}/attach/", json={"file_id": media.id})

    assert seen["confirm"] is False


def test_confirm_mismatch_is_forwarded_when_given(client, monkeypatch):
    api, db, recycle = client
    import app.api.routes.revert as revert_routes
    from app.core.revert_match import AttachOutcome

    media, point, _sidecar = _seed(db, recycle, detached=True)
    seen = {}

    def fake(_pid, _fid, *, confirm_mismatch):
        seen["confirm"] = confirm_mismatch
        return AttachOutcome(True, tier="compatible")

    monkeypatch.setattr(revert_routes, "attach", fake)

    api.post(f"/api/revert/{point.id}/attach/",
             json={"file_id": media.id, "confirm_mismatch": True})

    assert seen["confirm"] is True


# ── The completion broadcast ─────────────────────────────────────────────────

def test_the_completion_broadcast_uses_the_key_the_frontend_reads(client,
                                                                  monkeypatch):
    """
    The frontend switches on msg.event. A payload keyed "type" is
    delivered, matches nothing, and is dropped in silence — which is
    exactly what shipped: the panel never learned a revert had finished,
    so entries stayed on screen looking as though the button did nothing.

    Asserted here rather than left to the UI, because nothing on either
    side fails when the key is wrong. The message simply goes nowhere.
    """
    import app.api.routes.revert as revert_routes
    from app.core.revert_restore import RestoreOutcome

    api, db, recycle = client
    _media, point, _sidecar = _seed(db, recycle)

    sent = []
    # One stub at the boundary revert.py calls, with the same signature it
    # has. The previous pair — one on run_coroutine_threadsafe, one on
    # broadcast_json returning a live coroutine — had to hand-close that
    # coroutine to avoid leaking it.
    monkeypatch.setattr(revert_routes, "broadcast_threadsafe",
                        lambda payload, _loop: sent.append(payload))
    # _run_revert wraps this in asyncio.run(), so the stub has to be a
    # coroutine function — returning the outcome directly raises, and the
    # test then passes or fails on the exception handler instead.
    async def fake(_pid, **_k):
        return RestoreOutcome(success=True, restored_path="/m/Show.mkv")

    monkeypatch.setattr(revert_routes, "restore_revert_point", fake)

    revert_routes._run_revert(point.id, point.file_id, loop=None)

    payload = next(p for p in sent if isinstance(p, dict))
    assert payload["event"] == "revert_complete", (
        "the frontend switches on 'event'; a payload keyed otherwise is "
        "silently dropped"
    )
    assert payload["success"] is True
    assert payload["restored_path"] == "/m/Show.mkv"


def test_a_failed_revert_broadcasts_the_reason(client, monkeypatch):
    import app.api.routes.revert as revert_routes
    from app.core.revert_restore import RestoreOutcome

    api, db, recycle = client
    _media, point, _sidecar = _seed(db, recycle)

    sent = []
    monkeypatch.setattr(revert_routes, "broadcast_threadsafe",
                        lambda payload, _loop: sent.append(payload))
    async def fake(_pid, **_k):
        return RestoreOutcome(success=False, error="Show.mkv has changed size")

    monkeypatch.setattr(revert_routes, "restore_revert_point", fake)

    revert_routes._run_revert(point.id, point.file_id, loop=None)

    payload = next(p for p in sent if isinstance(p, dict))
    assert payload["event"] == "revert_complete"
    assert payload["success"] is False
    assert "changed size" in payload["error"]


# ── Candidates ───────────────────────────────────────────────────────────────

def test_candidates_are_offered_for_a_detached_point(client):
    api, db, recycle = client
    from app.database.models import MediaFile, RevertPoint

    _media, point, _sidecar = _seed(db, recycle, detached=True)
    # A renamed copy: same size and mtime, new path.
    stored = db.get(RevertPoint, point.id)
    renamed = MediaFile(path="/m/Renamed.mkv", filename="Renamed.mkv",
                        directory="/m", size=stored.processed_size,
                        mtime=stored.processed_mtime, container="mkv")
    db.add(renamed)
    db.commit()

    body = api.get(f"/api/revert/{point.id}/candidates/").json()

    assert renamed.id in [c["id"] for c in body["exact"]]


def test_candidates_are_refused_for_an_attached_point(client):
    """
    An attached point already knows its file. Offering candidates invites
    a UI that quietly reassigns a live revert point to a different file.
    """
    api, db, recycle = client

    _media, point, _sidecar = _seed(db, recycle)

    assert api.get(f"/api/revert/{point.id}/candidates/").status_code == 409


def test_candidates_for_an_unknown_point_are_a_404(client):
    api, _db, _recycle = client

    assert api.get("/api/revert/999/candidates/").status_code == 404


# ── Discarding ───────────────────────────────────────────────────────────────

def test_discarding_removes_the_sidecar_too(client):
    """
    Row without file is an invisible leak: nothing scans the volume and
    no row records the path.
    """
    api, db, recycle = client
    from app.database.models import RevertPoint

    _media, point, sidecar = _seed(db, recycle)

    assert api.delete(f"/api/revert/{point.id}/").status_code == 200

    db.expire_all()
    assert db.query(RevertPoint).count() == 0
    assert not sidecar.exists()


def test_emptying_the_bin_discards_everything(client):
    api, db, recycle = client
    from app.database.models import RevertPoint

    _seed(db, recycle)
    _seed(db, recycle, detached=True)

    body = api.delete("/api/revert/").json()

    assert body["discarded"] == 2
    db.expire_all()
    assert db.query(RevertPoint).count() == 0


def test_emptying_only_the_detached_leaves_live_points_alone(client):
    """
    Two very different acts behind one button otherwise. Clearing
    leftovers after a library rename is housekeeping; clearing everything
    throws away every undo inside the retention window.
    """
    api, db, recycle = client
    from app.database.models import RevertPoint

    _media, live, live_sidecar = _seed(db, recycle)
    _seed(db, recycle, detached=True)

    body = api.delete("/api/revert/?detached_only=true").json()

    assert body["discarded"] == 1
    db.expire_all()
    remaining = db.query(RevertPoint).all()
    assert [p.id for p in remaining] == [live.id]
    assert live_sidecar.exists()


# ── The other half of the exclusion ──────────────────────────────────────────

class TestTheWorkerStaysOffAFileBeingReverted:
    """
    restore() refuses to start while the worker holds the file. Nothing
    stopped the worker starting while restore() held it.

    The refusal in restore() is a snapshot taken once, before the thread
    starts. A scan running during the revert queues the same file again,
    the worker claims it on its next pass, and both write through a staged
    swap — so the loser's output silently replaces the winner's and the
    file that survives is whichever finished second. It plays. The revert
    point and the queue item both describe something that never existed.

    _claim_next is where this has to be enforced, because it is the point
    at which a job stops being pending and becomes this process's problem.
    """

    @pytest.fixture(autouse=True)
    def _worker_sees_the_test_db(self, client, monkeypatch):
        """
        worker.py does `from app.database.session import SessionLocal`, so
        it holds its own reference and the client fixture's patch of the
        session module does not reach it.

        Without this, _claim_next() queries the real database, finds it
        empty, and returns None — which is the answer the first test below
        asserts. It passed for that reason before this fixture existed,
        and would have gone on passing with the guard deleted.

        Depends on `client` so it runs AFTER that fixture has installed
        the test factory — taking the reference first copies the real one.
        """
        import app.core.worker as worker_mod
        import app.database.session as session_mod

        monkeypatch.setattr(worker_mod, "SessionLocal",
                            session_mod.SessionLocal)

    def _pending(self, db, file_id):
        from app.database.models import MediaFile, QueueItem

        media = MediaFile(path=f"/media/f{file_id}.mkv",
                          filename=f"f{file_id}.mkv", directory="/media",
                          size=1, mtime=1.0)
        db.add(media)
        db.commit()
        item = QueueItem(file_id=media.id, status="pending", priority=1)
        db.add(item)
        db.commit()
        return media.id, item.id

    def test_a_queued_job_for_the_reverting_file_is_not_claimed(self, client):
        from app.core.worker import _claim_next

        _api, db, _recycle = client
        file_id, _item_id = self._pending(db, 1)

        revert_lock.acquire(file_id=file_id, point_id=1, path="/media/f1.mkv")

        assert _claim_next() is None, (
            "the worker claimed the file a revert is rewriting"
        )

    def test_other_files_keep_moving_while_a_revert_runs(self, client):
        """
        The guard skips a job, not the queue. A revert can take minutes on
        a large file, and stalling every unrelated job for that long would
        be a worse bug than the one being fixed — and a tempting thing to
        'optimise' back out later without knowing why it was narrow.
        """
        from app.core.worker import _claim_next

        _api, db, _recycle = client
        reverting_id, _ = self._pending(db, 1)
        _other_id, other_item = self._pending(db, 2)

        revert_lock.acquire(file_id=reverting_id, point_id=1,
                            path="/media/f1.mkv")

        assert _claim_next() == other_item

    def test_the_file_is_claimable_again_once_the_revert_releases(self, client):
        from app.core.worker import _claim_next

        _api, db, _recycle = client
        file_id, item_id = self._pending(db, 1)

        revert_lock.acquire(file_id=file_id, point_id=1, path="/media/f1.mkv")
        revert_lock.release()

        assert _claim_next() == item_id

    def test_starting_a_revert_records_the_file_it_will_rewrite(self, client,
                                                                monkeypatch):
        """
        The route has to hand acquire() the FILE id, not just the point id.

        Passing None there leaves is_running() true — so a second revert is
        still refused and the status endpoint still reports correctly —
        while reverting_file_id() stays None and the worker sees nothing to
        avoid. Every guard looks present and the exclusion silently does
        not happen. The other tests in this class call acquire() directly
        and cannot see that; this one goes through the route.
        """
        import app.api.routes.revert as revert_routes

        api, db, recycle = client
        _media, point, _sidecar = _seed(db, recycle)

        # Hold the worker thread so the revert is still "running" when the
        # assertion below reads the lock.
        monkeypatch.setattr(revert_routes.threading, "Thread",
                            lambda *a, **k: type("T", (), {"start": lambda s: None})())

        r = api.post(f"/api/revert/{point.id}/restore/")

        assert r.status_code == 200
        assert revert_lock.reverting_file_id() == point.file_id

    def test_an_idle_lock_claims_jobs_normally(self, client):
        """
        The guard must not cost anything when no revert is running, which
        is nearly all the time.

        Note what this does NOT pin: writing the filter unconditionally,
        comparing file_id against None, passes too. SQLAlchemy renders
        that as `file_id IS NOT NULL` rather than as a match on nothing,
        and QueueItem.file_id is nullable=False, so it selects every row
        and behaves identically. Recorded as an equivalent mutant rather
        than covered by a test that could not tell the difference — the
        explicit check in _claim_next is kept for the day file_id becomes
        nullable, not for today.
        """
        from app.core.worker import _claim_next

        _api, db, _recycle = client
        _file_id, item_id = self._pending(db, 1)

        revert_lock.release()

        assert _claim_next() == item_id


# ── Discarding out from under a running restore ──────────────────────────────

class TestTheBinCannotBeEmptiedDuringARevert:
    """
    restore_revert_point reads the sidecar as it runs — the tracks are
    pulled back out of it stream by stream, not loaded up front. Deleting
    it mid-restore does not cancel anything cleanly: the revert fails
    partway with the media file already swapped out and the sidecar that
    would have completed it gone.

    The UI disables these buttons during a revert, but a disabled button
    is not a guard. The endpoints are reachable directly, and a second
    browser tab has no idea a revert was started in the first.
    """

    def test_the_point_being_restored_cannot_be_discarded(self, client):
        api, db, recycle = client
        _media, point, sidecar = _seed(db, recycle)

        revert_lock.acquire(file_id=point.file_id, point_id=point.id,
                            path="/media/a.mkv")

        r = api.delete(f"/api/revert/{point.id}/")

        assert r.status_code == 409
        assert "being restored" in r.json()["detail"]
        assert sidecar.exists(), "the sidecar the restore is reading was deleted"

    def test_an_unrelated_point_can_still_be_discarded(self, client):
        """
        Scoped to the point in use. A different point has a different
        sidecar, and blocking every discard for the length of a revert
        would be a stall with no safety behind it.
        """
        api, db, recycle = client
        _media, point, _sidecar = _seed(db, recycle)
        _other_media, other, other_sidecar = _seed(db, recycle)

        revert_lock.acquire(file_id=point.file_id, point_id=point.id,
                            path="/media/a.mkv")

        r = api.delete(f"/api/revert/{other.id}/")

        assert r.status_code == 200
        assert not other_sidecar.exists()

    def test_emptying_the_bin_is_refused_outright(self, client):
        api, db, recycle = client
        _media, point, sidecar = _seed(db, recycle)

        revert_lock.acquire(file_id=point.file_id, point_id=point.id,
                            path="/media/a.mkv")

        r = api.delete("/api/revert/")

        assert r.status_code == 409
        assert sidecar.exists()

    def test_the_detached_only_sweep_is_refused_too(self, client):
        """
        This one looks safe: restore() only accepts an attached point, so
        a sweep of detached ones should not be able to touch it. It can —
        a rescan that no longer finds the file detaches the point while
        its revert is still in flight, and the sweep then deletes the
        sidecar being read.
        """
        api, db, recycle = client
        _media, point, sidecar = _seed(db, recycle)

        revert_lock.acquire(file_id=point.file_id, point_id=point.id,
                            path="/media/a.mkv")
        point.file_id = None          # what a rescan does mid-revert
        db.commit()

        r = api.delete("/api/revert/?detached_only=true")

        assert r.status_code == 409
        assert sidecar.exists()

    def test_the_bin_empties_normally_when_no_revert_is_running(self, client):
        api, db, recycle = client
        _media, _point, sidecar = _seed(db, recycle)

        revert_lock.release()

        r = api.delete("/api/revert/")

        assert r.status_code == 200
        assert not sidecar.exists()


class TestOneWriterPerFile:
    """
    Three things rewrite a media file in place — queue jobs, AC3 Forge runs
    and revert — and two of them on one file race, the loser's output
    silently replacing the winner's. Queue and forge tasks run side by side
    once max_concurrent_jobs is above 1. See revert_lock, THREE WRITERS.

    Each writer skips a file another holds, and only that file: the tests
    pair each refusal with something unrelated that still moves, and with
    a finished job of the other kind that must not hold anything back.
    """

    @pytest.fixture(autouse=True)
    def _claims_see_the_test_db(self, client, monkeypatch):
        """worker.py and forge.py each hold their own SessionLocal reference."""
        import app.core.forge as forge_mod
        import app.core.worker as worker_mod
        import app.database.session as session_mod

        monkeypatch.setattr(worker_mod, "SessionLocal", session_mod.SessionLocal)
        monkeypatch.setattr(forge_mod, "SessionLocal", session_mod.SessionLocal)

    def _file(self, db):
        from app.database.models import MediaFile

        n = next(_seq)
        media = MediaFile(path=f"/media/w{n}.mkv", filename=f"w{n}.mkv",
                          directory="/media", size=1, mtime=1.0)
        db.add(media)
        db.commit()
        return media

    def _queued(self, db, media, status="pending"):
        from app.database.models import QueueItem

        item = QueueItem(file_id=media.id, status=status, priority=1)
        db.add(item)
        db.commit()
        return item.id

    def _forge(self, db, media, status="pending"):
        from app.database.models import Ac3ForgeJob

        job = Ac3ForgeJob(file_id=media.id, status=status,
                          is_undo=status == "undo_pending")
        db.add(job)
        db.commit()
        return job.id

    # ── The queue ────────────────────────────────────────────────────────

    def test_a_queue_job_waits_while_the_forge_rewrites_its_file(self, client):
        from app.core.worker import _claim_next

        _api, db, _recycle = client
        forging, other = self._file(db), self._file(db)
        self._forge(db, forging, "processing")
        self._queued(db, forging)
        other_item = self._queued(db, other)

        assert _claim_next() == other_item
        assert _claim_next() is None, (
            "the worker claimed a file the forge is rewriting"
        )

    def test_a_finished_forge_job_does_not_hold_back_the_queue(self, client):
        """Every forged file keeps a 'success' row; only a running one counts."""
        from app.core.worker import _claim_next

        _api, db, _recycle = client
        media = self._file(db)
        self._forge(db, media, "success")
        item = self._queued(db, media)

        assert _claim_next() == item

    # ── The forge ────────────────────────────────────────────────────────

    def test_a_forge_job_waits_while_its_file_is_reverted(self, client):
        from app.core.forge import claim_next_forge_job

        _api, db, _recycle = client
        reverting, other = self._file(db), self._file(db)
        self._forge(db, reverting)
        other_job = self._forge(db, other)

        revert_lock.acquire(file_id=reverting.id, point_id=1, path=reverting.path)

        assert claim_next_forge_job() == other_job
        assert claim_next_forge_job() is None, (
            "the forge claimed the file a revert is rewriting"
        )

    def test_a_forge_job_waits_while_the_queue_processes_its_file(self, client):
        from app.core.forge import claim_next_forge_job

        _api, db, _recycle = client
        busy, other = self._file(db), self._file(db)
        self._queued(db, busy, "processing")
        self._forge(db, busy)
        other_job = self._forge(db, other)

        assert claim_next_forge_job() == other_job
        assert claim_next_forge_job() is None, (
            "the forge claimed a file a queue job is rewriting"
        )

    def test_a_finished_queue_item_does_not_hold_back_the_forge(self, client):
        """Every processed file keeps a completed queue item."""
        from app.core.forge import claim_next_forge_job

        _api, db, _recycle = client
        media = self._file(db)
        self._queued(db, media, "completed")
        job = self._forge(db, media)

        assert claim_next_forge_job() == job

    # ── Revert ───────────────────────────────────────────────────────────

    @pytest.mark.parametrize("status", ["pending", "undo_pending", "processing"])
    def test_a_revert_is_refused_while_the_forge_holds_the_file(self, client, status):
        """
        Waiting counts, as it does for the queue: the forge may pick the
        job up at any moment, and the revert would lose that race.
        """
        api, db, recycle = client
        media, point, _sidecar = _seed(db, recycle)
        self._forge(db, media, status)

        r = api.post(f"/api/revert/{point.id}/restore/")

        assert r.status_code == 409
        assert "AC3 Forge" in r.json()["detail"]
        assert revert_lock.is_running() is False

    def test_a_finished_forge_job_does_not_block_a_revert(self, client):
        api, db, recycle = client
        media, point, _sidecar = _seed(db, recycle)
        self._forge(db, media, "success")

        assert api.post(f"/api/revert/{point.id}/restore/").status_code == 200

    # ── Taking turns ─────────────────────────────────────────────────────

    def test_each_claim_commits_under_the_shared_lock(self, client, monkeypatch):
        """
        A check that a file is free and the claim that takes it have to
        happen as one step, or two writers in different threads can both
        see the file free and both take it. The race itself is too narrow
        to reproduce in a test, so this pins the mechanism: each claim's
        commit happens while CLAIM_LOCK is held.
        """
        from sqlalchemy.orm import Session

        from app.core.forge import claim_next_forge_job
        from app.core.worker import _claim_next

        _api, db, _recycle = client
        self._queued(db, self._file(db))
        self._forge(db, self._file(db))

        held = []
        real_commit = Session.commit

        def recording_commit(session):
            held.append(revert_lock.CLAIM_LOCK.locked())
            return real_commit(session)

        monkeypatch.setattr(Session, "commit", recording_commit)

        assert _claim_next() is not None
        queue_commits, held[:] = list(held), []
        assert claim_next_forge_job() is not None
        forge_commits = list(held)

        assert queue_commits and all(queue_commits), "queue claim outside the lock"
        assert forge_commits and all(forge_commits), "forge claim outside the lock"

    def test_starting_a_revert_holds_the_shared_lock_until_acquired(self, client,
                                                                     monkeypatch):
        """The route's checks and its acquire are one step for the same reason."""
        api, db, recycle = client
        _media, point, _sidecar = _seed(db, recycle)

        held = []
        real_acquire = revert_lock.acquire

        def recording_acquire(*args, **kwargs):
            held.append(revert_lock.CLAIM_LOCK.locked())
            return real_acquire(*args, **kwargs)

        monkeypatch.setattr(revert_lock, "acquire", recording_acquire)

        assert api.post(f"/api/revert/{point.id}/restore/").status_code == 200
        assert held == [True]


# Taken at import, before the autouse fixture replaces it for every test.
from app.api.routes.revert import _announce_revert as _REAL_ANNOUNCE  # noqa: E402


class TestNotifyAfterRevert:
    """
    After a successful revert, Sonarr, Radarr and Plex are told about the
    file as they are after a job — from the revert thread, once the file is
    unlocked, through _announce_revert. These drive the thread body directly,
    as the broadcast tests above do.
    """

    def _drive(self, client, monkeypatch, outcome):
        import app.api.routes.revert as revert_routes

        _api, db, recycle = client
        _media, point, _sidecar = _seed(db, recycle)

        async def fake(_pid, **_k):
            return outcome

        monkeypatch.setattr(revert_routes, "restore_revert_point", fake)

        announced = []
        monkeypatch.setattr(
            revert_routes, "_announce_revert",
            lambda file_id, path, _loop: announced.append(
                (file_id, path, revert_lock.is_running())),
        )

        revert_lock.acquire(file_id=point.file_id, point_id=point.id, path="/m/a.mkv")
        revert_routes._run_revert(point.id, point.file_id, loop=None)
        return point, announced

    def test_a_successful_revert_is_announced_with_the_restored_path(self, client, monkeypatch):
        from app.core.revert_restore import RestoreOutcome

        point, announced = self._drive(client, monkeypatch, RestoreOutcome(
            success=True, restored_path="/m/Show.mkv"))

        assert [(f, p) for f, p, _locked in announced] == [(point.file_id, "/m/Show.mkv")]

    def test_a_failed_revert_is_not_announced(self, client, monkeypatch):
        """The file did not change, so there is nothing for anyone to rescan."""
        from app.core.revert_restore import RestoreOutcome

        _point, announced = self._drive(client, monkeypatch, RestoreOutcome(
            success=False, error="Show.mkv has changed size"))

        assert announced == []

    def test_the_announcement_waits_until_the_file_is_unlocked(self, client, monkeypatch):
        """
        The quality restore behind it waits up to two minutes for the
        service's rescan. Announced under the lock, the file would stay
        closed to jobs, forge runs and other reverts all that time.
        """
        from app.core.revert_restore import RestoreOutcome

        _point, announced = self._drive(client, monkeypatch, RestoreOutcome(
            success=True, restored_path="/m/Show.mkv"))

        assert [locked for _f, _p, locked in announced] == [False]

    def test_an_announcement_that_cannot_be_scheduled_closes_its_coroutine(self, monkeypatch):
        """
        If the app's loop is gone, scheduling raises — and the coroutine was
        already built. Left open it is reported, at some later garbage
        collection, as a warning against whatever else is running.
        """
        import app.api.routes.revert as revert_routes

        made = []

        async def notify(_file_id, _path):
            return None

        def building(file_id, path):
            coro = notify(file_id, path)
            made.append(coro)
            return coro

        monkeypatch.setattr(revert_routes, "notify_after_revert", building)

        _REAL_ANNOUNCE(1, "/m/Show.mkv", None)

        assert len(made) == 1
        assert made[0].cr_frame is None, "the coroutine was left open"

