"""
A revert point that stores no tracks.

A job can lose something a revert point can give back without removing a
track: a conversion to MP4 loses the original's container, and with it a
Matroska file's chapter editions, its tags' levels, its tracks' regions and
its title. Matroska cannot hold a file with no tracks, so
such a point has no sidecar (models.RevertPoint.sidecar_path is NULL), and
a restore rebuilds the original from the processed file alone: the
original's container, the manifest's metadata, then the record written back
(mkvtoolnix.write_matroska_record).

Capture does not make such a point yet, so the round trips here build one
by hand from the same calls capture's first job makes (build_manifest with
the probe, first packet times and the Matroska record, then match_streams
and _reannotate against the converted file). The schema half is tested in
test_schema_migration.py.

Verified by mutation, 10 applied, 10 killed, each against this file,
test_schema_migration.py and the other test files that reach revert code.
Two were first run against the whole suite with the code changed and no
test written, to confirm the harness against code nothing yet reached: the
migration skipped and restore_layout's guard removed. Each failed only
test_the_documented_test_counts_are_current, which fails without any
mutant while this file is present and the counts are not yet updated, so
both survived, as every mutant here must: nothing in that suite makes a
point without a sidecar. Killed now:

  - the migration skipped                    -> test_schema_migration
  - a point with no sidecar refused as
    missing its stored tracks                -> the round trips
  - the Unmatched list calling its stored
    tracks missing                           -> the detached test
  - the restore passing a sidecar input
    that does not exist                      -> the command test, a round trip
  - the restore reading first packet times
    from a sidecar that does not exist       -> the round trips
  - a later job's capture reading a sidecar
    that does not exist                      -> the first-sidecar test
  - restore_layout's guard removed           -> the refusal tests
  - capture taking an extended point for a
    first job                                -> the refusal-to-guess test
  - startup recovery finding another file's
    point by its NULL sidecar                -> the recovery test
  - a failed record logging a sidecar kept
    or discarded                             -> the failed-record test

An eleventh, delete_sidecar's guard against no path removed, was already
killed by test_recycle_bin.py's test_none_path_is_not_an_error, and is
left to it.
"""
import asyncio
import json
import logging
import os
import shutil
import subprocess

import pytest

from tests import test_revert_matroska_record as _rec
from tests import test_revert_multiple_jobs as _rm
from tests import test_revert_restore as _rr


needs_tools = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("mkvmerge") is None,
    reason="ffmpeg and MKVToolNix needed",
)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """English (en-GB) and German (de-AT) audio, German the default; two
    chapter editions, nested chapters, one named in two languages; tags at
    the collection, film and chapter levels; a title."""
    rig = _rm._library(tmp_path, monkeypatch, audio=[(440, "eng"), (880, "ger")])
    _rec._remake(rig, "--title", "A Film",
                 "--default-track-flag", "1:0", "--default-track-flag", "2:1")
    return rig


def _defaults(path):
    """Each track's default flag, leaving out an MP4's chapter track."""
    return [(s["codec_type"], s["disposition"]["default"]) for s in _rm._probe(path)["streams"]
            if s["codec_type"] != "data"]


def _original(rig):
    """What the round trips compare: what MKVToolNix reads, the streams and
    their languages, the default flags and the audio's payload."""
    path = rig["path"]
    return {"record": _rec._read(path), "streams": _rm._summarise(path),
            "defaults": _defaults(path), "audio": _rm._packets(path, "a")}


def _convert_with_a_point_that_stores_nothing(rig):
    """
    Convert the rig's file to MP4, dropping nothing, and record the point
    capture's first job would make of it if it made one: the manifest of
    the original, each stream annotated with where it sits in the MP4, and
    no sidecar. The MP4 replaces the original, as a conversion's does.
    """
    from app.core.mkvtoolnix import matroska_record
    from app.core.probe import extract_format_info, first_packet_times, probe_file
    from app.core.revert import build_manifest, match_streams
    from app.core.revert_capture import _reannotate
    from app.database.models import RevertPoint

    source = rig["path"]
    probe = probe_file(str(source))
    container = extract_format_info(probe)["container"]
    manifest = build_manifest(probe, original_path=str(source),
                              original_container=container,
                              first_packets=first_packet_times(str(source)),
                              matroska=matroska_record(str(source), probe))
    mp4 = source.with_suffix(".mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0",
                    "-c", "copy", "-f", "mp4", str(mp4)], check=True)
    matches = match_streams(manifest, probe_file(str(mp4)))
    assert all(index is not None for _stream, index in matches), "the conversion lost a stream"
    _reannotate(matches, [])
    os.remove(source)

    media, db = rig["media"], rig["db"]
    stat = mp4.stat()
    media.path, media.filename, media.container = str(mp4), mp4.name, "mp4"
    media.size, media.mtime = stat.st_size, stat.st_mtime
    point = RevertPoint(file_id=media.id, sidecar_path=None, sidecar_size=0,
                        manifest=json.dumps(manifest), original_path=str(source),
                        original_container=container,
                        processed_size=stat.st_size, processed_mtime=stat.st_mtime)
    db.add(point)
    db.commit()
    rig["original_path"], rig["path"] = source, mp4
    return point


def _assert_restored(rig, outcome, original):
    from app.database.models import RevertPoint

    assert outcome.success, outcome.error
    assert outcome.restored_path == str(rig["original_path"])
    assert not rig["path"].exists(), "the MP4 was left beside the restored original"
    restored = rig["original_path"]
    assert _rec._read(restored) == original["record"]
    assert _rm._summarise(restored) == original["streams"]
    assert _defaults(restored) == original["defaults"]
    assert _rm._packets(restored, "a") == original["audio"], (
        "the audio came back with the right tags on the wrong content")
    rig["db"].expire_all()
    assert rig["db"].query(RevertPoint).count() == 0, "the spent point was kept"


# ── Round trips ──────────────────────────────────────────────────────────────

@needs_tools
def test_a_conversion_comes_back_from_a_point_that_stores_nothing(rig):
    """The MP4 holds every track and loses the rest; the revert gives back
    the Matroska file with its chapters and tags as they were, its regions,
    its title and its default flags."""
    original = _original(rig)
    _convert_with_a_point_that_stores_nothing(rig)
    # What the scenario rests on, as measured with FFmpeg 8.1.3: the MP4
    # keeps one edition, flattened, one name per chapter, a chapter-level
    # TITLE tag taken as that chapter's name, the film-level TITLE as its
    # title in place of the segment's, and gives the video a default flag
    # the original's video did not have.
    converted = _rm._probe(rig["path"])
    assert original["record"]["chapters"].count("<EditionEntry>") == 2
    assert original["record"]["languages"][1:] == ["en-GB", "de-AT"]
    assert original["record"]["info"]["title"] == "A Film"
    assert converted["format"]["tags"]["title"] == "The Film"
    assert _defaults(rig["path"]) != original["defaults"]

    _assert_restored(rig, _rm._revert(rig), original)


@needs_tools
def test_a_later_job_that_drops_a_track_gives_the_point_its_first_sidecar(rig):
    """The point is extended as any is, and the German track the second job
    drops is read from the file it was handed: there is no earlier sidecar
    to read anything from."""
    from app.core.revert_capture import capture
    from app.core.worker import _record_revert_point

    original = _original(rig)
    point = _convert_with_a_point_that_stores_nothing(rig)

    produced = rig["tmp"] / "job2.remuxarr_tmp"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(rig["path"]),
                    "-map", "0:0", "-map", "0:1", "-c", "copy", "-f", "mp4", str(produced)],
                   check=True)
    captured, error = asyncio.run(capture(
        input_path=str(rig["path"]), produced_path=str(produced),
        file_id=rig["media"].id, job_id=2,
        app_cfg={"revert_enabled": True, "revert_require_point": True}))
    assert error is None, error
    assert captured is not None and captured.sidecar_path is not None
    assert captured.replaces_point_id == point.id
    os.replace(produced, rig["path"])
    _record_revert_point(rig["media"].id, captured, str(rig["path"]), [])

    _assert_restored(rig, _rm._revert(rig), original)


@needs_tools
def test_capture_refuses_to_guess_where_a_stream_of_an_extended_point_is(rig):
    """
    A point being extended has been through a job, so a stream the manifest
    does not place is not at its original index any more. With no earlier
    sidecar it used to be taken for a first job's, and read from there.
    """
    from app.core.revert_capture import capture
    from app.database.models import RevertPoint

    point = _convert_with_a_point_that_stores_nothing(rig)
    manifest = json.loads(point.manifest)
    del manifest["streams"][2]["processed_index"]
    point.manifest = json.dumps(manifest)
    rig["db"].commit()
    assert rig["db"].query(RevertPoint).count() == 1

    produced = rig["tmp"] / "job2.remuxarr_tmp"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(rig["path"]),
                    "-map", "0:0", "-map", "0:1", "-c", "copy", "-f", "mp4", str(produced)],
                   check=True)
    captured, error = asyncio.run(capture(
        input_path=str(rig["path"]), produced_path=str(produced),
        file_id=rig["media"].id, job_id=2,
        app_cfg={"revert_enabled": True, "revert_require_point": True}))
    assert captured is None
    assert error and "neither the current file nor the previous sidecar" in error


@needs_tools
def test_a_point_that_places_a_stream_in_a_sidecar_it_lacks_is_refused(rig):
    """Nothing is written, and the reason says why."""
    point = _convert_with_a_point_that_stores_nothing(rig)
    manifest = json.loads(point.manifest)
    manifest["streams"][2]["sidecar_index"] = 0
    point.manifest = json.dumps(manifest)
    rig["db"].commit()
    before = rig["path"].read_bytes()

    outcome = _rm._revert(rig)

    assert not outcome.success
    assert "stores no tracks" in outcome.error
    assert rig["path"].read_bytes() == before
    assert not rig["original_path"].exists()


# ── The command and the layout ───────────────────────────────────────────────

def test_a_restore_with_no_sidecar_reads_only_the_processed_file():
    """Every input it opens is the processed file, the subtitle's second
    opening included, and every map names one of them."""
    from app.core.ffmpeg import build_restore_command

    cmd = build_restore_command(_rr.PROCESSED, None, "/tmp/out.remuxarr_tmp", _rr._manifest(
        _rr._entry(0, "video", "h264", processed=0),
        _rr._entry(1, "audio", "aac", processed=1, language="eng"),
        _rr._entry(2, "subtitle", "subrip", processed=2, language="eng"),
    ))

    inputs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"]
    assert inputs == [_rr.PROCESSED, _rr.PROCESSED]
    assert _rr._sources(cmd) == [(_rr.PROCESSED, 0), (_rr.PROCESSED, 1), (_rr.PROCESSED, 2)]


def test_the_layout_refuses_a_stored_stream_with_no_sidecar():
    from app.core.ffmpeg import RestoreUnsupported, restore_layout

    manifest = _rr._manifest(_rr._entry(0, "video", "h264", processed=0),
                             _rr._entry(1, "audio", "aac", sidecar=0))
    with pytest.raises(RestoreUnsupported, match="stores no tracks"):
        restore_layout(manifest, has_sidecar=False)
    assert len(restore_layout(manifest).mapped) == 2


# ── The rest of the app ──────────────────────────────────────────────────────

@pytest.fixture
def db(monkeypatch):
    from sqlalchemy.orm import sessionmaker

    import app.core.worker as worker_mod
    import app.database.session as session_mod
    from app.database.models import Base
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(session_mod, "SessionLocal", factory)
    monkeypatch.setattr(worker_mod, "SessionLocal", factory)
    with factory() as session:
        yield session


def _point(db, **fields):
    from app.database.models import RevertPoint

    values = {"sidecar_path": None, "sidecar_size": 0, "manifest": json.dumps({"streams": []}),
              "original_path": "/m/Show.mkv", "original_container": "mkv"}
    values.update(fields)
    point = RevertPoint(**values)
    db.add(point)
    db.commit()
    return point


def test_a_detached_point_that_stores_nothing_is_not_listed_as_missing(db):
    """The Unmatched list offers Match only where the stored tracks are
    still there; a point that stores none has nothing to lose."""
    from datetime import datetime, timezone

    from app.core.revert_match import list_detached

    _point(db, file_id=None, detached_at=datetime.now(timezone.utc))

    (listed,) = list_detached()
    assert listed["sidecar_present"] is True


def test_recovery_finds_this_files_point_by_its_fingerprint(db):
    """
    A crash after the swap: was the point recorded? One with a sidecar is
    found by it. One with none used to be looked for by its NULL, which
    found another file's point, and this file's was never recorded.
    """
    from app.core.worker import _revert_point_recorded

    revert = {"sidecar_path": None}
    swapped = {"size": 1000, "mtime": 1700000000.25}
    _point(db, file_id=2, processed_size=1000, processed_mtime=1700000000.25)
    assert not _revert_point_recorded(1, revert, swapped)

    # The point this job meant to extend, still fingerprinted as the file
    # the job replaced.
    mine = _point(db, file_id=1, processed_size=900, processed_mtime=1600000000.0)
    assert not _revert_point_recorded(1, revert, swapped)

    mine.processed_size, mine.processed_mtime = 1000, 1700000000.25
    db.commit()
    assert _revert_point_recorded(1, revert, swapped)


def test_a_failed_record_of_a_point_with_no_sidecar_names_no_sidecar(db, monkeypatch, caplog):
    """Nothing is kept or discarded, so the log says neither."""
    import app.core.worker as worker_mod
    from app.core.revert_capture import CapturedRevertPoint

    def broken():
        raise RuntimeError("the database is gone")

    monkeypatch.setattr(worker_mod, "SessionLocal", broken)
    captured = CapturedRevertPoint(sidecar_path=None, sidecar_size=0, manifest_json="{}",
                                   original_path="/m/Show.mkv", original_container="mkv")
    with caplog.at_level(logging.ERROR, logger=worker_mod.logger.name):
        worker_mod._record_revert_point(1, captured, "/m/Show.mp4", [])

    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["Could not record revert point for file 1"]
