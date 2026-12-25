"""
Holding queued files that have more than one hard link
(app/core/hard_links.py).

A library file hard-linked to a download that is still seeding loses the
link when a job replaces it, and the two then take their space twice. With
Hold Hard-Linked Files on, its job waits in the queue, marked, until the file
has one link left.

Real files and real links throughout, with a database in a file, since the
worker, a scan and a route each have a session of their own. Only the probe
is faked. What a filesystem has to do for any of this to work, and does not
on one that reports no link count, is raise st_nlink when a link is made and
lower it when one is deleted; tmp_path's does, and so does an Unraid user
share (checked on a real one, 2 while the download was there and 1 after).

The rest is tested where its neighbours are: the loop acting on the setting
in test_worker_loop.py, Plex in test_plex_on_import.py, the column in
test_schema_migration.py, and what the pages show in QueuePanel, DetailModal,
App, useAppData and useActions' own tests.

Verified by mutation, 63 applied, 63 killed, here and in the files above.
Forty are the hold's, six AC3 Forge's, eight a file that cannot be read's and
two the setting changing part-way through. Of the forty, thirty-eight ran
against the whole suite before these tests existed, with five test rigs that
start the real worker changed to put worker._hold_seen back. Three were killed
there and are not claimed: the setting ignored and the default turned on (both
by test_output_name_taken's hard-linked file), and queue_changed not broadcast
(test_ws_manager). The rest survived, and each is now killed by a test written
for it:

  * Which files: three links needed instead of two; a file that cannot be
    read taken as linked; a dry run held.
  * Holding: no check when a scan queues the file, at pickup, or when a
    review answer queues it; the worker claiming a held job; a job the
    worker has taken marked held; started_at kept when pickup puts one back.
  * Releasing: nothing read at the end of a scan; nothing read when the
    setting changes; start-up not reading; a failed read not tried again;
    jobs held and never released; the column's ADD COLUMN left out.
  * Plex: a held import not told; is_new_file left set by the scan, by the
    later hold, at pickup and by the review answer (four).
  * The queue's reply: held jobs in their ordinary place; a cancelled job
    still shown as held.
  * The pages: the badge, the dot's colour, the row's, the name's, the count
    and the missing TOP button in the queue; the badge and the explanation in
    the details window; the active strip counting held jobs; the message for
    a job that went back to waiting, its text and its tone; the queue not read
    again on queue_changed; and the message after a retry.

Two were thought of while the tests were written, so they are no evidence
about the suite before them: the setting acted on only while the worker is
not paused, and the claim passing over a null flag.

AC3 Forge refusing a linked file came in the commit after. Its six all
survived the whole suite as that commit found it, and each is killed by a
test written for it: no check when the file is added, or when the job's turn
comes; the setting ignored; an undo refused as well; and, in useActions'
tests, the server's reason left out of the message, or shown only as long as
a short one.

Keeping a held file that cannot be read came later, after a review. Six of its
eight survived the whole suite as it was, and each is killed by a test written
for it: the check left out; a missing file never, or always, taken for one out
of reach; any other error taken for a deletion; the setting ignored; and the
scan paths not passed on. The other two are in the rule it shares with pickup
(deleted_by_itself), which no longer asked about the folder or about the scan
paths. The tests of pickup in test_job_preflight.py and
test_source_changed_mid_job.py killed those already, so they are not claimed.

Reading the setting again, where a long run has it from its start, came after
that. Both of its mutants survived the whole suite, together, and each is
killed by a test written for it: the run's own settings used when a file is
queued, and at the end of a scan.

Reading the link count before a review answer writes came after that. Its four
mutants ran first against the six files whose tests reach those lines. Three
survived, and each is killed by a test written for it: the count read below the
writes again, read for an answer that queues nothing, and a dry run held all the
same. The fourth, the dry-run flag from the file's scan used in place of the
setting now, was killed there already (test_plex_after_review.py's dry-run
job), so it is not claimed.

That change read the settings before the count as well, outside the lock, and
one changed while the disk answered was missed. Of three mutants, run first
against the files that reach a hold, two survived and are each killed by a test
written for it: Hold Hard-Linked Files, and Dry Run, read before the count. The
third, the count passed in and not used, was killed already by the test that
the count is read before the writes. The four above were run again: all killed.

An answered review is decided under SQLite's write lock since
(test_reads_before_writes.py), so its links are counted before it is known what
the answer comes to: for every answer, those that queue nothing too, and only
with Hold on. Two mutants, each surviving the whole suite as it stood and
killed by a test written for it: counted with Hold off, and Hold turned on in
between missed. The others of the seven were run again: all killed.
"""
import asyncio
import errno
import json
import logging
import os
import shutil
import sqlite3
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.core.hard_links as hard_links
import app.core.worker as worker
import app.database.session as session_module
from app.api.routes import forge as forge_routes
from app.api.routes import queue as queue_routes
from app.api.routes import revert as revert_routes
from app.core import forge, scanner
from app.core.decision import ProcessingDecision
from app.database.models import (Ac3ForgeJob, AppSetting, Base, MediaFile,
                                 QueueItem, RevertPoint)
from tests.engine_disposal import dispose_after_test
from tests.finished_file import finished


def _probe_mkv():
    """H.264 and one English AAC track: the defaults convert it to MP4."""
    return {"format": {"format_name": "matroska,webm", "duration": "1.0"},
            "streams": [
                {"index": 0, "codec_type": "video", "codec_name": "h264"},
                {"index": 1, "codec_type": "audio", "codec_name": "aac",
                 "channels": 2, "tags": {"language": "eng"},
                 "disposition": {"default": 1}},
            ]}


@pytest.fixture
def lib(tmp_path, monkeypatch):
    engine = dispose_after_test(create_engine(
        f"sqlite:///{tmp_path / 'remuxarr.db'}",
        connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    monkeypatch.setattr(worker, "SessionLocal", factory)

    probed = []

    def probe(path, *_a, **_kw):
        probed.append(path)
        return _probe_mkv()

    monkeypatch.setattr(scanner, "probe_file", probe)
    monkeypatch.setattr(worker, "probe_file", probe)

    root, downloads = tmp_path / "movies", tmp_path / "downloads"
    root.mkdir()
    downloads.mkdir()

    def film(name, linked=False):
        path = root / name
        path.write_bytes(b"\0" * 64)
        finished(path)
        if linked:
            link(name)
        return str(path)

    def link(name):
        os.link(root / name, downloads / name)

    def unlink(name):
        os.unlink(downloads / name)

    def settings(**values):
        with factory() as db:
            for key, value in values.items():
                db.merge(AppSetting(key=key, value=json.dumps(value)))
            db.commit()

    def scan(**kwargs):
        with factory() as db:
            return scanner.scan_library(db, [str(root)], **kwargs)

    def waiting():
        """{file name: held} for every pending job."""
        with factory() as db:
            return {i.media_file.filename: bool(i.held_for_links)
                    for i in db.query(QueueItem).filter(QueueItem.status == "pending")}

    def item(name):
        with factory() as db:
            row = (db.query(QueueItem).join(MediaFile)
                   .filter(MediaFile.filename == name)
                   .order_by(QueueItem.id.desc()).first())
            return SimpleNamespace(
                id=row.id, status=row.status, held=row.held_for_links,
                new=row.is_new_file, started_at=row.started_at)

    settings(scan_paths=[str(root)], dry_run_mode=False, hold_hard_linked_files=True)
    return SimpleNamespace(Session=factory, film=film, link=link, unlink=unlink,
                           settings=settings, scan=scan, waiting=waiting,
                           item=item, probed=probed, root=root)


# ── Which files are held ─────────────────────────────────────────────────────

@pytest.mark.parametrize("links,setting,dry_run,expected", [
    (1, True, False, False),
    (2, True, False, True),
    (3, True, False, True),
    (2, False, False, False),
    (2, None, False, False),
    (2, True, True, False),
], ids=["one link", "two links", "three links", "setting off",
        "setting never saved", "a dry run"])
def test_a_job_waits_only_for_a_linked_file_with_the_setting_on(
        tmp_path, links, setting, dry_run, expected):
    """A dry run writes a preview and nothing else, so it has no link to
    break and nothing to wait for."""
    path = tmp_path / "Film.mkv"
    path.write_bytes(b"x")
    for n in range(1, links):
        os.link(path, tmp_path / f"link {n}.mkv")
    cfg = {} if setting is None else {"hold_hard_linked_files": setting}

    assert hard_links.must_hold(cfg, str(path), dry_run) is expected


def test_a_file_that_cannot_be_read_is_not_held(tmp_path):
    """Nothing new is held for a file that cannot be read: pickup finds it
    missing and says so. One already held is asked about further down."""
    assert not hard_links.must_hold({"hold_hard_linked_files": True},
                                    str(tmp_path / "gone.mkv"), False)


# ── A scan ───────────────────────────────────────────────────────────────────

def test_a_scan_queues_a_linked_file_held(lib, caplog):
    lib.film("Linked.mkv", linked=True)
    lib.film("Single.mkv")

    with caplog.at_level(logging.INFO, logger="app.core.scanner"):
        lib.scan()

    assert lib.waiting() == {"Linked.mkv": True, "Single.mkv": False}
    queued = [r.getMessage() for r in caplog.records
              if r.getMessage().startswith("Queued [")]
    assert ["held" in m for m in queued] == ["Linked.mkv" in m for m in queued]


def test_nothing_is_held_until_the_setting_is_turned_on(lib):
    """Off by default, read from the app's own defaults: an upgrade must not
    stop a library that was being processed."""
    with lib.Session() as db:
        db.query(AppSetting).filter(AppSetting.key == "hold_hard_linked_files").delete()
        db.commit()
    lib.film("Linked.mkv", linked=True)

    lib.scan()

    assert lib.waiting() == {"Linked.mkv": False}


def test_a_held_file_is_released_by_the_next_scan_once_it_has_one_link(lib):
    """
    Deleting the download changes neither the file's size nor its date, so
    the walk reads it as unchanged and does not look at it again. The other
    file keeps its link and keeps waiting.
    """
    path = lib.film("Film.mkv", linked=True)
    lib.film("Other.mkv", linked=True)
    lib.scan()
    before = os.stat(path)
    probes = len(lib.probed)

    lib.unlink("Film.mkv")
    after = os.stat(path)
    assert (before.st_size, before.st_mtime) == (after.st_size, after.st_mtime)
    assert lib.waiting() == {"Film.mkv": True, "Other.mkv": True}, \
        "released before anything looked"

    lib.scan()

    assert lib.waiting() == {"Film.mkv": False, "Other.mkv": True}
    assert len(lib.probed) == probes, "the scan probed files that had not changed"


def test_a_scan_holds_a_file_linked_while_it_waited(lib):
    lib.film("Film.mkv")
    lib.scan()
    assert lib.waiting() == {"Film.mkv": False}

    lib.link("Film.mkv")
    lib.scan()

    assert lib.waiting() == {"Film.mkv": True}


def test_a_held_file_no_longer_counts_as_new(lib):
    """
    By the time its job runs Plex has the file, so the job has to ask for
    the tracks to be read again. One held when it was queued, one later.
    """
    lib.film("At once.mkv", linked=True)
    lib.film("Later.mkv")
    lib.film("Never.mkv")
    lib.scan()
    assert (lib.item("At once.mkv").new, lib.item("Later.mkv").new) == (False, True)

    lib.link("Later.mkv")
    lib.scan()

    assert lib.item("Later.mkv").new is False
    assert lib.item("Never.mkv").new is True


def test_a_job_taken_while_the_links_were_being_read_is_left_alone(lib, monkeypatch):
    """The files are read before anything is written, and the worker can
    claim one in between. It has the job by then, held or not."""
    lib.film("Film.mkv")
    lib.scan()
    lib.link("Film.mkv")
    real = hard_links.link_count

    def claimed_meanwhile(path):
        with lib.Session() as other:
            other.query(QueueItem).update({"status": "processing"})
            other.commit()
        return real(path)

    monkeypatch.setattr(hard_links, "link_count", claimed_meanwhile)
    with lib.Session() as db:
        hard_links.refresh_holds(db, {"hold_hard_linked_files": True})

    film = lib.item("Film.mkv")
    assert (film.status, bool(film.held)) == ("processing", False)


# ── The setting changed part-way through ─────────────────────────────────────
#
# A scan reads the settings once, when it starts. The worker acts on this one
# as soon as it changes, which worker._refresh_holds stands for here.

def _once(action):
    """A progress callback that does it after the first file only."""
    def progress(scanned, _total):
        if scanned == 1:
            action()
    return progress


def test_turning_the_setting_off_during_a_scan_holds_nothing_again(lib):
    """Not even in a scan that queues nothing: it looks at every waiting job
    when it ends."""
    lib.film("One.mkv", linked=True)
    lib.film("Two.mkv", linked=True)
    lib.scan()
    released = []

    def turn_off():
        lib.settings(hold_hard_linked_files=False)
        worker._refresh_holds()
        released.append(lib.waiting())

    stats = lib.scan(progress_callback=_once(turn_off))

    assert stats.unchanged == 2
    assert released == [{"One.mkv": False, "Two.mkv": False}]
    assert lib.waiting() == {"One.mkv": False, "Two.mkv": False}


def test_turning_the_setting_on_during_a_scan_holds_what_it_queued(lib):
    """Queued before the change or after it."""
    lib.settings(hold_hard_linked_files=False)
    lib.film("One.mkv", linked=True)
    lib.film("Two.mkv", linked=True)

    def turn_on():
        lib.settings(hold_hard_linked_files=True)
        worker._refresh_holds()

    lib.scan(progress_callback=_once(turn_on))

    assert lib.waiting() == {"One.mkv": True, "Two.mkv": True}


def test_turning_the_setting_off_while_an_import_is_probed_does_not_hold_it(
        lib, monkeypatch):
    """Held, it stayed so until the next scan. Retry All had the same gap for
    every file it had still to queue, and goes through the same place."""
    path = lib.film("Film.mkv", linked=True)

    def probe(*_a, **_kw):
        lib.settings(hold_hard_linked_files=False)
        return _probe_mkv()

    monkeypatch.setattr(scanner, "probe_file", probe)
    with lib.Session() as db:
        scanner.queue_single_file(db, path)

    assert lib.waiting() == {"Film.mkv": False}


# ── A held file that cannot be read ──────────────────────────────────────────
#
# Films in folders of their own here, as a library has them: whether the
# folder is still there is what tells a deleted file from a missing share.

def _film_in_a_folder(lib, name):
    (lib.root / name).mkdir()
    (lib.root.parent / "downloads" / name).mkdir()
    return lib.film(f"{name}/{name}.mkv", linked=True)


def _unmount(lib):
    """What an unmounted share leaves: its mount point, as an empty folder.
    Returns what mounts it again."""
    away = lib.root.with_name("away")
    lib.root.rename(away)
    lib.root.mkdir()

    def mount():
        lib.root.rmdir()
        away.rename(lib.root)
    return mount


def test_a_library_out_of_reach_releases_nothing(lib):
    """
    Every held file used to be released, and failed at pickup. Failed they
    stayed once the share was back, as a scan sees files that have not
    changed. Held, they go on waiting for what they waited for before.
    """
    _film_in_a_folder(lib, "One")
    _film_in_a_folder(lib, "Two")
    lib.scan()
    mount = _unmount(lib)

    lib.scan()
    assert lib.waiting() == {"One.mkv": True, "Two.mkv": True}

    mount()
    lib.unlink("One/One.mkv")
    lib.scan()
    assert lib.waiting() == {"One.mkv": False, "Two.mkv": True}


def test_a_held_file_deleted_from_its_folder_is_let_go(lib):
    """Replaced by an upgrade of another type, say. Pickup cancels its job,
    as it does one that was not held, and nothing is left waiting."""
    path = _film_in_a_folder(lib, "Film")
    lib.scan()
    os.remove(path)

    worker._refresh_holds()
    assert lib.waiting() == {"Film.mkv": False}

    assert worker._load_job_data(worker._claim_next()) is None
    assert lib.item("Film.mkv").status == "cancelled"


def test_a_held_file_deleted_with_its_folder_waits_for_a_scan(lib):
    """That alone could be a share that is away. A scan sees the films beside
    it and removes the record, and the job with it."""
    _film_in_a_folder(lib, "Gone")
    _film_in_a_folder(lib, "Kept")
    lib.scan()
    shutil.rmtree(lib.root / "Gone")

    worker._refresh_holds()
    assert lib.waiting() == {"Gone.mkv": True, "Kept.mkv": True}

    lib.scan()
    assert lib.waiting() == {"Kept.mkv": True}


def test_a_held_file_missing_from_a_scan_path_itself_stays_held(lib):
    """Its folder still being there says nothing: a mount point always is."""
    path = lib.film("Film.mkv", linked=True)
    lib.scan()
    os.remove(path)

    worker._refresh_holds()

    assert lib.waiting() == {"Film.mkv": True}


def test_a_held_file_on_a_share_that_does_not_answer_stays_held(lib, monkeypatch):
    """Any error but "no such file" says nothing about the file, even with its
    folder in plain view. This one is what a FUSE share that died gives."""
    path = _film_in_a_folder(lib, "Film")
    lib.scan()
    real = os.stat

    def stat(name, *args, **kwargs):
        if name == path:
            raise OSError(errno.ENOTCONN, os.strerror(errno.ENOTCONN), path)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    worker._refresh_holds()

    assert lib.waiting() == {"Film.mkv": True}


def test_turning_the_setting_off_releases_a_file_out_of_reach_too(lib):
    """Nothing is held with the setting off, whatever can be read."""
    _film_in_a_folder(lib, "Film")
    lib.scan()
    _unmount(lib)
    lib.settings(hold_hard_linked_files=False)

    worker._refresh_holds()

    assert lib.waiting() == {"Film.mkv": False}


# ── The worker ───────────────────────────────────────────────────────────────

def test_the_worker_passes_over_a_held_job(lib):
    """Even one at the top of the queue, and the rest keep moving."""
    lib.film("Linked.mkv", linked=True)
    lib.film("Single.mkv")
    lib.scan()
    with lib.Session() as db:
        db.query(QueueItem).filter(QueueItem.held_for_links.is_(True)).update(
            {"priority": 1})
        db.commit()

    assert worker._claim_next() == lib.item("Single.mkv").id
    assert worker._claim_next() is None
    assert lib.waiting() == {"Linked.mkv": True}


def test_a_job_queued_before_the_column_existed_is_still_claimed(lib):
    """The flag is null on a row another version wrote without it."""
    lib.film("Film.mkv")
    lib.scan()
    with lib.Session() as db:
        db.query(QueueItem).update({"held_for_links": None})
        db.commit()

    assert worker._claim_next() == lib.item("Film.mkv").id


def test_a_file_linked_while_it_waited_is_held_when_its_turn_comes(lib):
    """No scan has run since the link was made, so the job is claimed. It goes
    back to waiting as though it never was, without its file being probed."""
    lib.film("Film.mkv")
    lib.scan()
    lib.link("Film.mkv")
    probes = len(lib.probed)
    job_id = worker._claim_next()
    assert job_id == lib.item("Film.mkv").id

    assert worker._load_job_data(job_id) is None

    film = lib.item("Film.mkv")
    assert (film.status, film.held, film.started_at, film.new) == (
        "pending", True, None, False)
    assert len(lib.probed) == probes
    assert worker._claim_next() is None


def test_a_dry_run_previews_a_linked_file(lib):
    lib.settings(dry_run_mode=True)
    lib.film("Film.mkv", linked=True)
    lib.scan()
    assert lib.waiting() == {"Film.mkv": False}

    job = worker._load_job_data(worker._claim_next())

    assert job is not None


def test_starting_up_releases_what_changed_while_the_app_was_stopped(lib, monkeypatch):
    """
    The setting turned off with the app stopped (a restored backup, say)
    leaves nothing for the loop to see change: it was never on in this
    process. Run through the real start_worker and loop.
    """
    lib.film("Film.mkv", linked=True)
    lib.scan()
    assert lib.waiting() == {"Film.mkv": True}
    lib.settings(hold_hard_linked_files=False, auto_start_jobs=False)
    monkeypatch.setattr(worker, "_hold_seen", False)
    monkeypatch.setattr(worker, "_running", False)
    monkeypatch.setattr(worker, "_paused", False)
    monkeypatch.setattr(worker, "_auto_start_seen", True)
    monkeypatch.setattr(worker, "_worker_task", None)

    async def boot():
        await worker.start_worker()
        try:
            deadline = time.monotonic() + 5
            while lib.waiting()["Film.mkv"] and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
        finally:
            await worker.stop_worker()

    asyncio.run(boot())

    assert lib.waiting() == {"Film.mkv": False}


# ── The queue's routes ───────────────────────────────────────────────────────

def test_a_review_answer_holds_a_linked_file(lib):
    """Answered while its download still seeds: the answer is taken, and the
    job it leads to waits like any other."""
    lib.film("Linked.mkv", linked=True)
    lib.film("Single.mkv")
    lib.scan()
    decided = ProcessingDecision(should_process=True, reason="Convert MKV → MP4",
                                 actions=[], target_container="mp4")
    with lib.Session() as db:
        db.query(QueueItem).update({"status": "manual_review",
                                    "held_for_links": False, "is_new_file": True})
        db.commit()
        for row in db.query(QueueItem).all():
            queue_routes._apply_decision_to_item(db, row, row.media_file, decided)
        db.commit()

    assert lib.waiting() == {"Linked.mkv": True, "Single.mkv": False}
    assert (lib.item("Linked.mkv").new, lib.item("Single.mkv").new) == (False, True)


def _answered_in_review(lib, monkeypatch, decided):
    """Linked.mkv put back in review, and answered on the Review page with an
    answer that comes to this decision."""
    with lib.Session() as db:
        db.query(QueueItem).update({"status": "manual_review", "held_for_links": False})
        db.commit()
    monkeypatch.setattr(queue_routes, "analyze_file", lambda *_a, **_kw: decided)
    with lib.Session() as db:
        reply = queue_routes.apply_review_decisions(queue_routes.ReviewApplyRequest(
            files=[queue_routes.ReviewFileDecision(file_id=1, answers={})]), db)
    assert reply["errors"] == []


def test_a_review_answer_reads_the_links_before_it_locks(lib, monkeypatch, tmp_path):
    """The link count is a stat of the file, and the answer holds SQLite's
    write lock until /review/apply commits the file. Read under it, a stat
    slowed to 2 s kept another save waiting 2.04 s."""
    lib.film("Linked.mkv", linked=True)
    lib.scan()
    locked = []
    real = hard_links.link_count

    def count(path):
        other = sqlite3.connect(tmp_path / "remuxarr.db", timeout=0)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            locked.append(False)
        except sqlite3.OperationalError:
            locked.append(True)
        finally:
            other.close()
        return real(path)

    monkeypatch.setattr(hard_links, "link_count", count)
    _answered_in_review(lib, monkeypatch, ProcessingDecision(
        should_process=True, reason="Convert MKV → MP4", actions=[], target_container="mp4"))

    assert locked == [False]
    assert lib.waiting() == {"Linked.mkv": True}


def test_a_review_answer_does_not_read_the_links_with_hold_off(lib, monkeypatch):
    """They are read before the answer is decided, so for one that leaves
    nothing to do as well, but only for the setting that asks."""
    lib.film("Linked.mkv", linked=True)
    lib.scan()
    lib.settings(hold_hard_linked_files=False)
    asked = []
    monkeypatch.setattr(hard_links, "link_count", lambda path: asked.append(path) or 2)

    _answered_in_review(lib, monkeypatch, ProcessingDecision(
        should_process=True, reason="Convert MKV → MP4", actions=[], target_container="mp4"))

    assert asked == []
    assert lib.waiting() == {"Linked.mkv": False}


def test_hold_turned_on_as_a_review_is_answered_holds_its_job(lib, monkeypatch):
    """With it off the links were not read. Turning it on looks at the jobs
    waiting, and this one was not waiting yet."""
    lib.film("Linked.mkv", linked=True)
    lib.scan()
    lib.settings(hold_hard_linked_files=False)
    real = queue_routes._build_analysis_inputs

    def turned_on(*args, **kwargs):
        lib.settings(hold_hard_linked_files=True)
        return real(*args, **kwargs)

    monkeypatch.setattr(queue_routes, "_build_analysis_inputs", turned_on)

    _answered_in_review(lib, monkeypatch, ProcessingDecision(
        should_process=True, reason="Convert MKV → MP4", actions=[], target_container="mp4"))

    assert lib.waiting() == {"Linked.mkv": True}


@pytest.mark.parametrize("changed, now", [
    ({"hold_hard_linked_files": False}, (False, False)),
    ({"dry_run_mode": True}, (False, True)),
], ids=["Hold turned off", "Dry Run turned on"])
def test_a_setting_changed_while_the_links_are_read_counts(lib, monkeypatch, changed, now):
    """A disk that is asleep takes seconds to give the link count. Decided
    from the settings as they were before it, a job stayed held with Hold
    Hard-Linked Files off until the next scan."""
    lib.film("Linked.mkv", linked=True)
    lib.scan()

    def count(_path):
        lib.settings(**changed)
        return 2

    monkeypatch.setattr(hard_links, "link_count", count)
    _answered_in_review(lib, monkeypatch, ProcessingDecision(
        should_process=True, reason="Convert MKV → MP4", actions=[], target_container="mp4"))

    with lib.Session() as db:
        row = db.query(QueueItem).one()
        assert (row.held_for_links, row.is_dry_run) == now


def test_a_review_answer_does_not_hold_a_dry_run(lib, monkeypatch):
    """Dry run on as the answer is given, though not at the scan: the job
    only writes a preview, so it is not held."""
    lib.film("Linked.mkv", linked=True)
    lib.scan()
    lib.settings(dry_run_mode=True)

    _answered_in_review(lib, monkeypatch, ProcessingDecision(
        should_process=True, reason="Convert MKV → MP4", actions=[], target_container="mp4"))

    assert lib.waiting() == {"Linked.mkv": False}


def test_the_queue_lists_held_jobs_last(lib):
    """Whatever their priority, as they are not what runs next."""
    for name, linked in (("A.mkv", True), ("B.mkv", False), ("C.mkv", True), ("D.mkv", False)):
        lib.film(name, linked=linked)
    lib.scan()
    with lib.Session() as db:
        ids = {i.media_file.filename: i.id for i in db.query(QueueItem)}
        for priority, name in enumerate(("C.mkv", "D.mkv", "A.mkv", "B.mkv")):
            db.get(QueueItem, ids[name]).priority = priority
        db.commit()
        listed = [(i["file"]["filename"], i["held_for_links"])
                  for i in queue_routes.list_queue(db=db)]

    assert listed == [("D.mkv", False), ("B.mkv", False),
                      ("C.mkv", True), ("A.mkv", True)]


def test_clearing_the_queue_clears_held_jobs_and_a_scan_brings_them_back(lib):
    """A cancelled job is not shown as held: nothing is waiting any more."""
    lib.film("Film.mkv", linked=True)
    lib.scan()
    cleared = lib.item("Film.mkv").id

    with lib.Session() as db:
        assert queue_routes.clear_pending(db=db) == {"cancelled": 1}
        row = queue_routes.get_queue_item(cleared, db=db)
    assert (row["status"], row["held_for_links"]) == ("cancelled", False)
    assert lib.waiting() == {}

    lib.scan()
    assert lib.waiting() == {"Film.mkv": True}


def test_a_revert_is_refused_while_a_held_job_waits(lib):
    """
    A revert writes a new file, which has one link, so the held job would be
    released and could process the file the user had just put back. Waiting is
    waiting, held or not: the job is removed from the queue first.
    """
    lib.film("Film.mkv", linked=True)
    lib.scan()
    with lib.Session() as db:
        media = db.query(MediaFile).one()
        point = RevertPoint(file_id=media.id, manifest="{}",
                            original_path=media.path, original_container="mkv")
        db.add(point)
        db.commit()
        with pytest.raises(HTTPException) as refused:
            asyncio.run(revert_routes.restore(point.id, db=db))

    assert refused.value.status_code == 409
    assert "pending in the queue" in refused.value.detail


# ── AC3 Forge ────────────────────────────────────────────────────────────────
#
# Forge has a queue of its own and refuses such a file instead of holding it:
# when the user adds it, and again when the job's turn comes.

def _audio(index, codec):
    return {"index": index, "codec_type": "audio", "codec_name": codec,
            "channels": 6, "channel_layout": "5.1", "tags": {"language": "eng"},
            "disposition": {"default": int(index == 1)}}


@pytest.fixture
def forge_lib(lib, monkeypatch):
    """lib with files Forge takes: an MP4 with one AAC 5.1 track. probe_as
    changes the audio a later probe finds."""
    audio = ["aac"]
    probed = []

    def probe(path, *_a, **_kw):
        probed.append(path)
        return {"format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "1.0"},
                "streams": [{"index": 0, "codec_type": "video", "codec_name": "h264"},
                            *(_audio(n, codec) for n, codec in enumerate(audio, 1))]}

    monkeypatch.setattr(scanner, "probe_file", probe)
    monkeypatch.setattr(forge, "probe_file", probe)
    monkeypatch.setattr(forge, "SessionLocal", lib.Session)

    def add(name):
        with lib.Session() as db:
            file_id = db.query(MediaFile).filter(MediaFile.filename == name).one().id
            return forge_routes.add_to_queue(
                forge_routes.QueueForgeRequest(file_id=file_id), db=db)["id"]

    def jobs():
        with lib.Session() as db:
            return [(j.status, j.error_message) for j in db.query(Ac3ForgeJob)]

    def probe_as(*codecs):
        audio[:] = codecs

    lib.add, lib.jobs, lib.probe_as, lib.probed = add, jobs, probe_as, probed
    return lib


def test_forge_refuses_to_queue_a_linked_file_and_says_why(forge_lib):
    """The single file beside it is taken, so it is the link that decides."""
    forge_lib.film("Linked.mp4", linked=True)
    forge_lib.film("Single.mp4")
    forge_lib.scan()

    with pytest.raises(HTTPException) as refused:
        forge_lib.add("Linked.mp4")

    assert refused.value.status_code == 400
    assert "another hard link" in refused.value.detail
    assert forge_lib.jobs() == []

    forge_lib.add("Single.mp4")
    assert forge_lib.jobs() == [("pending", None)]


def test_forge_takes_a_linked_file_with_the_setting_off(forge_lib):
    forge_lib.settings(hold_hard_linked_files=False)
    forge_lib.film("Linked.mp4", linked=True)
    forge_lib.scan()

    job_id = forge_lib.add("Linked.mp4")

    assert forge.load_forge_job_data(job_id) is not None


def test_a_forge_job_is_refused_when_its_file_was_linked_while_it_waited(forge_lib):
    forge_lib.film("Film.mp4")
    forge_lib.scan()
    job_id = forge_lib.add("Film.mp4")
    forge_lib.link("Film.mp4")
    probes = len(forge_lib.probed)

    assert forge.load_forge_job_data(job_id) is None

    (status, error), = forge_lib.jobs()
    assert status == "failed"
    assert "another hard link" in error
    assert len(forge_lib.probed) == probes


def test_undoing_a_forge_run_goes_ahead_on_a_linked_file(forge_lib):
    """The user's decision, as a revert is."""
    forge_lib.film("Film.mp4")
    forge_lib.scan()
    job_id = forge_lib.add("Film.mp4")
    with forge_lib.Session() as db:
        db.query(Ac3ForgeJob).update({"status": "processing", "is_undo": True})
        db.commit()
    forge_lib.link("Film.mp4")
    forge_lib.probe_as("aac", "ac3")

    data = forge.load_forge_job_data(job_id)

    assert data is not None
    assert data["undo_audio_output_index"] == 1
