"""
A film found while it is still being copied into the library.

Sonarr and Radarr copy a file straight to its final name when they can neither
hard link nor rename, and so does a copy made by hand. A scan that comes past
queues it, and its job checks only that the file is still the one it read. On
the real server a pause of 2.5 s in the copy was enough: the job put its output
in place, which held the first 24 of the film's 60 seconds, the rest of the
copy went to a file that no longer had a name, and the job was a success. AC3
Forge did the same. Without a pause a copy of 40 s cost 20 jobs, 19 of them
cancelled as the file had changed.

app/core/unfinished.py tells such a file from a finished one, and the worker
passes over its job until the copy is over. Films are real ones, made with
FFmpeg and cut short, except where a header no small film has is needed.

Verified by mutation, 12 applied, 12 killed. The first two are how it was, so
the suite as it stood (4009 tests) passed with them; the other ten survived it
together, in one run where none can hide another. The tests of eight files that
wrote a made-up file moments before its job were dated back first
(tests/finished_file.py).

  • the worker not asking                         → the others go ahead
  • Forge not asking when its turn comes          → being copied by then
  • Forge not asking when a file is queued        → does not queue
  • the size of an MP4's large box not read       → over 4 GB
  • a live Matroska's unknown length taken as one → waits until left alone
  • an MP4 box up to the end taken as finished    → runs to the end
  • an empty end not looked at                    → its full size first
  • no wait for a file that gives no length       → waits until left alone
  • a date in the future waited for for good      → a copy that died
  • the whole queue waiting for the file          → the others go ahead
  • logged on every pass of the loop              → the others go ahead
  • the lock kept after a job that stopped
    waiting                                       → read with the lock let go

Four more were already caught: the length of a Matroska or an MP4 file not
read, a copy that died waited for for good, and a Forge undo asking as well.
"""
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.core.worker as worker
import app.database.session as session_module
from app.core import forge, scanner
from app.core.unfinished import still_being_copied
from app.database.models import Ac3ForgeJob, AppSetting, Base, MediaFile, QueueItem
from tests import test_forge_shutdown as _shutdown
from tests.engine_disposal import dispose_after_test

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available",
)

# That file's fixture: a film with one AAC 5.1 track and a forge add waiting.
# Bound by assignment, as pyflakes reads an imported fixture as unused.
forge_lib = _shutdown.lib

FAST_START = ["-movflags", "+faststart"]
# Written as a stream: its length never goes back into its header.
LIVE = ["-live", "1"]


def _make(path, *options):
    """Two seconds of film with an English and a French track, so that there
    is a track to drop."""
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-map", "0:v", "-map", "1:a", "-map", "1:a",
        "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fre",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", *options, str(path)], check=True)
    return path


def _written(path, seconds_ago):
    os.utime(path, (time.time() - seconds_ago,) * 2)
    return str(path)


def _cut(path, full_size=False):
    """The first part of the file, as a copy leaves it when it stops there.
    With full_size, as Windows Explorer does: the rest is there, and empty."""
    size = path.stat().st_size
    os.truncate(path, size * 4 // 10)
    if full_size:
        os.truncate(path, size)
    return path


# ── Telling an unfinished file from a finished one ───────────────────────────

@pytest.mark.parametrize("name,options", [
    ("Film.mkv", []),
    ("Film.mp4", []), ("Film.mp4", FAST_START), ("Film.mov", []),
    ("Film.mp4", ["-movflags", "+frag_keyframe+empty_moov"]),
], ids=["mkv", "mp4", "mp4 fast start", "mov", "mp4 in fragments"])
def test_a_finished_film_is_not_waited_for(tmp_path, name, options):
    film = _make(tmp_path / name, *options)

    assert not still_being_copied(_written(film, 0))


@pytest.mark.parametrize("name,options", [("Film.mkv", []), ("Film.mp4", FAST_START)],
                         ids=["mkv", "mp4"])
def test_a_film_shorter_than_its_header_says_is_unfinished(tmp_path, name, options):
    """Written to a minute ago: a pause says nothing."""
    film = _cut(_make(tmp_path / name, *options))

    assert still_being_copied(_written(film, 60))


@pytest.mark.parametrize("name,options", [
    ("Film.mkv", []), ("Film.mp4", FAST_START), ("Film.ts", []),
], ids=["mkv", "mp4", "ts"])
def test_a_film_given_its_full_size_first_is_unfinished(tmp_path, name, options):
    film = _cut(_make(tmp_path / name, *options), full_size=True)

    assert still_being_copied(_written(film, 60))


def _box(kind, length, large=False):
    if large:
        return (1).to_bytes(4, "big") + kind + (length + 16).to_bytes(8, "big")
    return (length + 8).to_bytes(4, "big") + kind


@pytest.mark.parametrize("there,unfinished", [(5000, False), (4999, True)])
def test_an_mp4_over_4_gb_states_its_length_in_another_place(tmp_path, there, unfinished):
    film = tmp_path / "Film.mp4"
    film.write_bytes(_box(b"ftyp", 8) + b"isom\0\0\0\0"
                     + _box(b"mdat", 5000, large=True) + b"x" * there)

    assert still_being_copied(_written(film, 60)) is unfinished


@pytest.mark.parametrize("name,options", [
    ("Film.ts", []), ("Film.avi", []), ("Film.mkv", LIVE),
], ids=["ts", "avi", "mkv written live"])
def test_a_film_that_does_not_say_how_long_it_is_waits_until_left_alone(
        tmp_path, name, options):
    film = _make(tmp_path / name, *options)

    assert still_being_copied(_written(film, 20))
    assert not still_being_copied(_written(film, 40))


def test_an_mp4_that_runs_to_the_end_of_the_file_waits_until_left_alone(tmp_path):
    """A box of size 0 is as long as the file, whatever that is."""
    film = tmp_path / "Film.mp4"
    film.write_bytes(_box(b"ftyp", 8) + b"isom\0\0\0\0" + b"\0\0\0\0mdat" + b"x" * 5000)

    assert still_being_copied(_written(film, 20))
    assert not still_being_copied(_written(film, 40))


@pytest.mark.parametrize("seconds_ago,unfinished", [
    (590, True), (620, False), (-590, True), (-620, False)],
    ids=["10 minutes not over", "over", "a date in the future", "one further off"])
def test_a_copy_that_died_is_not_waited_for_for_good(tmp_path, seconds_ago, unfinished):
    film = _cut(_make(tmp_path / "Film.mkv"))

    assert still_being_copied(_written(film, seconds_ago)) is unfinished


def test_a_film_that_is_gone_is_left_to_pickup(tmp_path):
    assert not still_being_copied(str(tmp_path / "Film.mkv"))


# ── The queue ────────────────────────────────────────────────────────────────

@pytest.fixture
def lib(tmp_path, monkeypatch):
    database = tmp_path / "remuxarr.db"
    engine = dispose_after_test(create_engine(
        f"sqlite:///{database}", connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session)
    monkeypatch.setattr(worker, "SessionLocal", Session)
    monkeypatch.setattr(worker, "_waiting_for_copy", set())
    root = tmp_path / "films"
    root.mkdir()
    with Session() as db:
        for key, value in dict(scan_paths=[str(root)], dry_run_mode=False,
                               keep_audio_languages=["eng"]).items():
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()

    def scan():
        with Session() as db:
            scanner.scan_library(db, [str(root)])

    def jobs():
        with Session() as db:
            return {i.media_file.filename: i.status for i in db.query(QueueItem)}

    def claim():
        """The file name of the job the worker takes, or None."""
        job_id = worker._claim_next()
        with Session() as db:
            return job_id and db.get(QueueItem, job_id).media_file.filename

    def write_lock():
        other = sqlite3.connect(database, timeout=0)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            return "free"
        except sqlite3.OperationalError:
            return "held"
        finally:
            other.close()

    return SimpleNamespace(Session=Session, root=root, scan=scan, jobs=jobs,
                           claim=claim, write_lock=write_lock)


def _half_copied(lib, name):
    """name part-way in the library, and what finishes the copy."""
    film = _make(lib.root / name)
    whole = film.read_bytes()
    _written(_cut(film), 60)
    return lambda: film.write_bytes(whole)


def test_a_film_still_being_copied_waits_and_the_others_go_ahead(lib, caplog):
    finish = _half_copied(lib, "A.mkv")
    lib.scan()
    _make(lib.root / "B.mkv")
    lib.scan()
    caplog.set_level(logging.INFO, logger="app.core.worker")

    assert lib.claim() == "B.mkv"
    assert lib.claim() is None
    assert lib.jobs() == {"A.mkv": "pending", "B.mkv": "processing"}
    waits = [r.getMessage() for r in caplog.records if "still being copied" in r.getMessage()]
    assert len(waits) == 1 and "A.mkv" in waits[0]

    finish()
    assert lib.claim() == "A.mkv"


def test_the_next_jobs_file_is_read_with_the_lock_let_go(lib, monkeypatch):
    """A job that stops waiting as it is claimed has cost an UPDATE, which
    takes SQLite's write lock though it matched nothing."""
    for name in ("A.mkv", "B.mkv"):
        _make(lib.root / name)
        lib.scan()
    seen = []

    def asked(path):
        seen.append((os.path.basename(path), lib.write_lock()))
        if len(seen) == 1:
            with lib.Session() as db:
                db.query(QueueItem).filter(
                    QueueItem.media_file.has(filename="A.mkv")).one().status = "cancelled"
                db.commit()
        return False

    monkeypatch.setattr(worker, "still_being_copied", asked)

    assert lib.claim() == "B.mkv"
    assert seen == [("A.mkv", "free"), ("B.mkv", "free")]


# ── AC3 Forge ────────────────────────────────────────────────────────────────

def _forge_row(lib):
    with lib.Session() as db:
        job = db.query(Ac3ForgeJob).order_by(Ac3ForgeJob.id.desc()).first()
        return job and (job.status, job.error_message)


def test_forge_does_not_queue_a_film_still_being_copied(forge_lib):
    _written(_cut(forge_lib.video), 60)
    with forge_lib.Session() as db:
        db.query(Ac3ForgeJob).delete()
        db.commit()

        with pytest.raises(ValueError, match="still being copied"):
            forge.queue_forge_job(db, db.query(MediaFile).one().id)

    assert _forge_row(forge_lib) is None


def test_forge_does_not_start_on_a_film_being_copied_by_then(forge_lib):
    _written(_cut(forge_lib.video), 60)

    assert forge.load_forge_job_data(forge_lib.job_id) is None

    status, error = _forge_row(forge_lib)
    assert status == "failed"
    assert "still being copied" in error


def test_an_undo_does_not_ask(forge_lib, monkeypatch):
    """It looks for the AC3 that Forge added, and a TS or AVI that Forge has
    just written would be refused for 30 seconds."""
    def asked(_path):
        raise AssertionError("an undo asked whether the file is still being copied")

    with forge_lib.Session() as db:
        job = db.query(Ac3ForgeJob).one()
        job.status, job.is_undo = "undo_pending", True
        db.commit()
    monkeypatch.setattr(forge, "still_being_copied", asked)

    forge.load_forge_job_data(forge_lib.job_id)

    # No AC3 there: settled as already undone, past the point of asking.
    assert _forge_row(forge_lib)[0] == "undone"
