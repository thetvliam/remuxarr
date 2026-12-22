"""
A file is read before anything about it is written.

SQLite lets one writer in at a time, and the first write of a transaction
keeps every other out until its commit. _process_file wrote the file's record
and tracks before it decided, and deciding reads the disk: the names beside
the file, an MP4's fast start, an AVI's first video packet (through FFmpeg,
with a 60 s limit) and the file's hard links. In a scan of one AVI whose
packet took 35 s to come, run on the real server, saving a setting waited for
the engine's 30 s busy timeout and failed with "database is locked". On a disk
that answers it hardly shows: over the test library the longest a file kept the
lock was 24 to 34 ms before, and 23 to 27 ms after.

Retry, Retry All and a language answer delete the job they replace before they
call _process_file, so scanner.probe_ahead makes these reads for them, with its
probe. Retry All failed the same save in the same way, on the same server.

Each read is watched for whether another connection could write at that
moment. The session is the app's own kind: with SQLAlchemy's autoflush, which
the app turns off, the first query writes what is pending, and none of this
would show.

Two stats are left under the lock and not covered here: whether an extracted
subtitle that is still asked about is there (_upsert_language_flags), and, for
those three, whether the file is still the one that was read.

Verified by mutation, 13 applied, 13 killed. The first five ran first against the 91 test
files that name the scanner or a route into it, as they stood, and survived:

  • the file's record written before the decision     → the new file, the full
                                                        rescan and the import
  • its tracks written before the decision            → the same
  • a finished dry run cleared before the decision    → both kinds of scan
                                                        over one
  • the links counted after the writes                → the hard-link cases
                                                        and the import
  • the Hold setting read before the links            → the import

The other eight, two for each read, came with probe_ahead's part. They survived
the same files, run in two groups of four that touch nothing in common:

  • what was read ahead not used                      → that read's case of
                                                        all three callers
  • used although the file has changed since          → that read's case of
                                                        the changed file
"""
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.core.hard_links as hard_links
from app.core import scanner
from app.database.models import (AppSetting, AudioLanguageFlag, Base, MediaFile,
                                 QueueItem, Track)
from tests.engine_disposal import dispose_after_test


def _probe(container, video):
    """A video and an English and a French track: with French not kept, there
    is work to do whatever the container."""
    return {"format": {"format_name": container, "duration": "1.0"},
            "streams": [{"index": 0, "codec_type": "video", "codec_name": video}] + [
                {"index": i, "codec_type": "audio", "codec_name": "aac", "channels": 2,
                 "tags": {"language": language}, "disposition": {"default": int(i == 1)}}
                for i, language in ((1, "eng"), (2, "fre"))]}


PROBES = {".mkv": _probe("matroska,webm", "h264"),
          ".mp4": _probe("mov,mp4,m4a,3gp,3g2,mj2", "h264"),
          ".avi": _probe("avi", "mpeg4")}

# What is read, where the scanner finds the function, and a file it is read for.
READS = pytest.mark.parametrize("module, reader, name", [
    (scanner, "_folder_entries", "Film.mkv"),
    (scanner, "is_faststart_mp4", "Film.mp4"),
    (scanner, "is_packed_divx", "Film.avi"),
    (hard_links, "link_count", "Film.mkv"),
], ids=["the names beside it", "fast start", "packed B-frames", "hard links"])


@pytest.fixture
def lib(tmp_path, monkeypatch):
    database = tmp_path / "remuxarr.db"
    engine = dispose_after_test(create_engine(
        f"sqlite:///{database}", connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    Session = sessionmaker(autoflush=False, bind=engine)
    root = tmp_path / "films"
    root.mkdir()

    monkeypatch.setattr(scanner, "probe_file",
                        lambda path, *_: PROBES[os.path.splitext(path)[1]])
    monkeypatch.setattr(scanner, "mp4_lost_tags", lambda *_a, **_kw: [])
    monkeypatch.setattr(scanner, "bcp47_languages", lambda *_a, **_kw: {})
    # A real AVI would be needed for FFmpeg to answer.
    monkeypatch.setattr(scanner, "is_packed_divx", lambda *_: False)

    def settings(**values):
        with Session() as db:
            for key, value in values.items():
                db.merge(AppSetting(key=key, value=json.dumps(value)))
            db.commit()

    def film(name):
        (root / name).write_bytes(b"\0" * 64)
        return str(root / name)

    def scan(**kwargs):
        with Session() as db:
            scanner.scan_library(db, [str(root)], **kwargs)

    def write_lock():
        """Whether another connection could write now: "free" or "held"."""
        other = sqlite3.connect(database, timeout=0)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            return "free"
        except sqlite3.OperationalError:
            return "held"
        finally:
            other.close()

    settings(scan_paths=[str(root)], dry_run_mode=False, hold_hard_linked_files=True,
             keep_audio_languages=["eng"], keep_default_audio=False)
    return SimpleNamespace(Session=Session, settings=settings, film=film, scan=scan,
                           write_lock=write_lock)


def _watch(lib, monkeypatch, module, reader):
    """The write lock's state each time reader is called."""
    seen = []
    real = getattr(module, reader)

    def read(*args):
        seen.append(lib.write_lock())
        return real(*args)

    monkeypatch.setattr(module, reader, read)
    return seen


def _jobs(lib):
    with lib.Session() as db:
        return [(i.status, len(i.planned_actions)) for i in db.query(QueueItem).order_by(QueueItem.id)]


@READS
def test_a_new_file_is_read_before_it_is_recorded(lib, monkeypatch, module, reader, name):
    lib.film(name)
    seen = _watch(lib, monkeypatch, module, reader)

    lib.scan()

    # The count is read again once the scan is over (refresh_holds).
    assert seen and set(seen) == {"free"}
    with lib.Session() as db:
        assert db.query(MediaFile).count() == 1
        assert [t.language for t in db.query(Track).order_by(Track.id)][1:] == ["eng", "fre"]
    [(status, actions)] = _jobs(lib)
    assert status == "pending" and actions


@READS
@pytest.mark.parametrize("kind", ["force_probe", "recheck"])
def test_a_file_with_a_finished_dry_run_is_read_before_that_is_cleared(
        lib, monkeypatch, module, reader, name, kind):
    """A preview is deleted when its file is decided again, by a re-check as
    well, which writes no record or tracks."""
    lib.film(name)
    lib.scan()
    with lib.Session() as db:
        db.query(QueueItem).one().status = "dry_run"
        db.commit()
    seen = _watch(lib, monkeypatch, module, reader)

    lib.scan(**{kind: True})

    assert seen and set(seen) == {"free"}
    [(status, actions)] = _jobs(lib)
    assert status == "pending" and actions


def test_a_hold_turned_off_while_an_import_reads_the_links_counts(lib, monkeypatch):
    """Through an import: at the end of a scan every hold is looked at again,
    which would put a wrong one right."""
    path = lib.film("Film.mkv")

    def count(_path):
        lib.settings(hold_hard_linked_files=False)
        return 2

    monkeypatch.setattr(hard_links, "link_count", count)
    with lib.Session() as db:
        job = scanner.queue_single_file(db, path)

        assert (job.status, bool(job.held_for_links), job.is_new_file) == ("pending", False, True)


# ── Callers that write first ─────────────────────────────────────────────────

def _retry(lib, job_id):
    from app.api.routes.history import retry_history_item
    with lib.Session() as db:
        return retry_history_item(job_id, db)


def _retry_all(lib, _job_id):
    from app.api.routes.queue import retry_all_failed
    with lib.Session() as db:
        return retry_all_failed(db)


def _language_answer(lib, job_id):
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.audio_language import apply_language
    with lib.Session() as db:
        db.get(QueueItem, job_id).status = "pending"
        flag = AudioLanguageFlag(file_id=1, stream_index=1, detected_language="eng")
        db.add(flag)
        db.commit()
        return apply_language(ApplyRequest(flag_ids=[flag.id], target_language="eng"), db)


@READS
@pytest.mark.parametrize("again", [_retry, _retry_all, _language_answer],
                         ids=["Retry", "Retry All", "a language answer"])
def test_a_row_is_replaced_after_its_file_is_read(lib, monkeypatch, module, reader, name, again):
    """Each deletes the job it replaces, and only then has _process_file decide
    the file, so probe_ahead reads for it before that."""
    lib.film(name)
    lib.scan()
    with lib.Session() as db:
        job = db.query(QueueItem).one()
        job.status, job_id = "failed", job.id
        db.commit()
    seen = _watch(lib, monkeypatch, module, reader)

    again(lib, job_id)

    assert seen == ["free"]
    [(status, actions)] = _jobs(lib)
    assert status == "pending" and actions


@READS
def test_a_file_changed_since_it_was_read_is_read_again(lib, monkeypatch, module, reader, name):
    """What was read ahead belongs to the file as it was, like its probe: a
    job that finished in between has put another in its place."""
    path = lib.film(name)
    before, now = {
        "_folder_entries": (["/old.srt"], ["/new.srt"]), "is_faststart_mp4": (True, False),
        "is_packed_divx": (False, True), "link_count": (2, 1)}[reader]
    monkeypatch.setattr(module, reader, lambda *_: before)
    probed = scanner.probe_ahead(path)
    monkeypatch.setattr(module, reader, lambda *_: now)
    decided = []
    real = scanner.analyze_file

    def analyze(file_info, *args, **kwargs):
        decided.append({"_folder_entries": file_info["folder_entries"],
                        "is_faststart_mp4": kwargs["has_faststart"],
                        "is_packed_divx": kwargs["has_packed_bframes"]})
        return real(file_info, *args, **kwargs)

    monkeypatch.setattr(scanner, "analyze_file", analyze)

    with open(path, "ab") as f:
        f.write(b"another file")
    with lib.Session() as db:
        scanner._process_file(db, path, scanner.get_app_settings(db), force_probe=True,
                              dry_run=False, stats=scanner.ScanStats(), probed=probed)
        held = bool(db.query(QueueItem).one().held_for_links)

    assert decided[0].get(reader, now) == now
    assert held is False
