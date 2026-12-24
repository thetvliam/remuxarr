"""
Which of a file's own tags a job writing it as an MP4 would lose, found
before any job runs (probe.mp4_lost_tags) and kept on
MediaFile.mp4_lost_tags, from which the decision engine does what Tags an
MP4 Can't Hold says (test_mp4_tag_handling).

A job refuses to replace a file whose output would lose any of its own
tags (test_kept_file_tags): issue #67's Matroska, with an IMDB tag, was
refused every conversion to MP4, after the whole job had run. Knowing
beforehand is what lets a file be decided differently. It is found by
writing the tags alone into a tiny MP4 and reading back what was kept,
through the muxer a job uses, so the answer is FFmpeg's own: the first
tests here hold it against what real jobs refuse.

It runs FFmpeg, so it runs where the probe does, before anything is
written: SQLite lets one writer in at a time, and every other write in the
app waits while a write is held (test_retry_probes_first). Where a caller
already holds one, the probe made ahead for it finds the tags as well
(scanner.probe_ahead).

Verified by mutation, 17 applied, 17 killed. Run first against the suite
as it stood before this file, the first twelve all survived it. Killed now:

  • Nothing ever found (always [])            → every agreement case of a
                                                lost tag, and every test
                                                below them that expects a
                                                tag or no answer at all
  • Found through the QuickTime muxer         → the agreement cases of
                                                synopsis and description,
                                                both sources, which that
                                                muxer drops
  • The rewritten tags not left out           → test_a_file_with_only_
                                                rewritten_tags_runs_nothing
                                                (an encoder, every rewritten
                                                tag)
  • Not found again when a job starts         → both runs of test_a_job_
                                                finds_them_again_when_it_
                                                starts
  • An FFmpeg that cannot start taken as
    "none lost"                               → test_an_ffmpeg_that_cannot_
                                                start_tells_nothing and
                                                test_a_scan_that_cannot_tell_
                                                leaves_the_file_unknown
  • An FFmpeg that fails taken as "none
    lost"                                     → test_an_ffmpeg_that_fails_
                                                tells_nothing
  • Unknown stored as "none lost"             → test_a_scan_that_cannot_tell_
                                                leaves_the_file_unknown
  • A probe made ahead not bringing them      → test_a_probe_made_ahead_
                                                brings_them_with_it, and both
                                                retry tests, which then see
                                                no look at all
  • A scan of a changed file not storing
    them                                      → test_a_scan_of_a_changed_
                                                file_finds_them_again, and,
                                                since the setting, the
                                                agreement cases of a lost
                                                tag, whose second scan keeps
                                                the answer it should replace
  • A new file's row not storing them         → every agreement case, and
                                                the two tests that read a
                                                new row
  • A scan looking after its first write      → test_a_scan_looks_with_no_
                                                write_open
  • _process_file looking again for a caller
    that probed ahead, inside its write       → test_a_probe_made_ahead_
                                                brings_them_with_it and both
                                                retry tests

No equivalent mutants. The four proposed (nothing found, the wrong muxer,
the rewritten tags not left out, not found again when a job starts) are
among them; the rest were added for each place the answer is stored, for
the two ways the check can fail, and for where it runs.

Five more for where it writes its tiny MP4, each against the whole suite.
Run first against the suite without the four tests below "Where it writes
the tiny MP4", four survived; the third was already killed by the tests
here and in test_mp4_from_matroska, test_mp4_tag_handling and
test_creation_date whose rig points TEMP_DIR at a folder that does not
exist:

  • The file made before the try again       → test_with_no_temp_folder_
                                                it_tells_nothing and test_a_
                                                scan_with_no_temp_folder_
                                                keeps_the_file_unknown
  • TEMP_DIR never used                       → test_it_writes_in_temp_dir_
                                                under_a_name_the_start_up_
                                                sweep_removes
  • TEMP_DIR tried when it cannot be
    written to                                → test_a_temp_dir_it_cannot_
                                                write_to_leaves_it_to_python_
                                                s_own, and the 28 above
  • Named .mp4, which the start-up sweep
    does not remove                           → test_it_writes_in_temp_dir_
                                                under_a_name_the_start_up_
                                                sweep_removes
  • Removing a file that was never made       → the same two as the first
"""
import asyncio
import fnmatch
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import tempfile

import pytest

from tests import test_kept_file_tags as _kt
from tests import test_language_answer_during_job as answers
from tests.test_retry_probes_first import _fail, _retry

pytestmark = answers.needs_ffmpeg

# Fixtures of other modules, bound rather than imported by name, so pytest
# finds them and pyflakes does not report the names as unused.
rig = _kt.rig
database = answers.database
lib = answers.lib


def _stored(Session, name):
    """MediaFile.mp4_lost_tags for the file called name, read back."""
    from app.database.models import MediaFile

    with Session() as db:
        value = db.query(MediaFile).filter(MediaFile.filename == name).one().mp4_lost_tags
    return None if value is None else json.loads(value)


def _scan(Session, library):
    from app.core import scanner

    with Session() as db:
        scanner.scan_library(db, [str(library)], force_probe=False)


def _run_jobs(rig):
    """Run every job waiting; their (status, error) in order."""
    from app.database.models import QueueItem

    async def go():
        while (job_id := rig.worker._claim_next()) is not None:
            await rig.worker._run_and_broadcast(job_id, _kt._WS(), asyncio.get_running_loop())
    asyncio.run(go())
    with rig.Session() as db:
        return [(q.status, q.error_message) for q in db.query(QueueItem).order_by(QueueItem.id)]


def _refused_over(error):
    """The tags a job's error names as lost, [] for no such error."""
    prefix = " It would lose: "
    if not error or prefix not in error:
        return []
    return error.split(prefix, 1)[1].rstrip(".").split(", ")


# ── What it finds, against what a job refuses over ───────────────────────────

# Lost by both kinds of job, and kept by both. synopsis and description are
# kept by the MP4 muxer a job uses and dropped by the QuickTime muxer.
# DATE_RELEASED is lost rewriting an MP4, and kept converting a Matroska,
# whose job writes it as the MP4's own date (mkvtoolnix.mp4_tags).
LOST = ["IMDB", "DATE_RELEASED", "title-eng", "Original Title"]
KEPT = ["synopsis", "description", "comment", "genre"]
KEPT_FROM_MATROSKA = {"DATE_RELEASED"}


@pytest.mark.parametrize("key", LOST + KEPT)
@pytest.mark.parametrize("source", ["Film.mkv", "Film.mp4"],
                         ids=["Matroska converted", "MP4 rewritten"])
def test_it_names_the_tags_a_job_is_refused_over(rig, monkeypatch, source, key):
    """
    Prefer MP4 converts the Matroska, and the MP4 is rewritten to remove
    its German track. The scan stores what the job then finds, and a file
    with nothing to lose is not refused.

    A file known to lose tags is left alone before any job runs
    (test_mp4_tag_handling), so once the scan's answer is read the file is
    scanned again as one whose tags could not be found out beforehand
    (test_kept_file_tags._not_known_beforehand), which queues the job.
    """
    _kt._set(rig, prefer_mp4_container=True)
    muxer = "matroska" if source.endswith(".mkv") else "mp4"
    _kt._file(rig.library / source, muxer, tag=(key, "Some value"))
    _scan(rig.Session, rig.library)
    found = _stored(rig.Session, source)
    _kt._not_known_beforehand(monkeypatch)

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs[-1][0] in ("success", "failed")
    assert found == _refused_over(jobs[-1][1])
    lost = key in LOST and not (muxer == "matroska" and key in KEPT_FROM_MATROSKA)
    assert len(found) == (1 if lost else 0), "the case is not what it says"


@pytest.mark.skipif(not shutil.which("mkvpropedit"), reason="needs MKVToolNix")
def test_an_empty_tag_keeps_no_file_from_mp4(rig, tmp_path):
    """No MP4 holds one, and it says nothing. mkvpropedit makes it here, as
    FFmpeg takes an empty -metadata for no tag."""
    _kt._set(rig, prefer_mp4_container=True)
    film, xml = _kt._file(rig.library / "Film.mkv", "matroska"), tmp_path / "tags.xml"
    xml.write_text("<Tags><Tag><Targets/><Simple><Name>COMMENT</Name><String></String>"
                   "</Simple></Tag></Tags>")
    subprocess.run(["mkvpropedit", "-q", str(film), "--tags", f"global:{xml}"], check=True)
    assert _kt._file_tags(film)["comment"] == ""

    assert _kt._scan_and_run(rig)[0] == [("success", None)]

    assert _kt._file_tags(rig.library / "Film.mp4")["title"] == "A Film"
    assert _stored(rig.Session, "Film.mp4") == []


# ── What it costs, and when it cannot tell ───────────────────────────────────

@pytest.mark.parametrize("tags", [
    {}, {"encoder": "Lavf62.12.103"},
    {"ENCODER": "libebml", "major_brand": "isom", "minor_version": "512",
     "compatible_brands": "isomiso2mp41", "software": "x"},
], ids=["none", "an encoder", "every rewritten tag"])
def test_a_file_with_only_rewritten_tags_runs_nothing(tmp_path, tags):
    """Every job writes these afresh, so there is nothing to find out, and
    an FFmpeg that cannot run is not needed."""
    from app.core.probe import mp4_lost_tags

    assert mp4_lost_tags({"format": {"tags": tags}},
                         ffmpeg_bin=str(tmp_path / "no-ffmpeg-here")) == []


def test_an_ffmpeg_that_cannot_start_tells_nothing(tmp_path):
    from app.core.probe import mp4_lost_tags

    assert mp4_lost_tags({"format": {"tags": {"IMDB": "tt0"}}},
                         ffmpeg_bin=str(tmp_path / "no-ffmpeg-here")) is None


def test_an_ffmpeg_that_fails_tells_nothing():
    from app.core.probe import mp4_lost_tags

    assert mp4_lost_tags({"format": {"tags": {"IMDB": "tt0"}}},
                         ffmpeg_bin=shutil.which("false")) is None


def test_a_scan_that_cannot_tell_leaves_the_file_unknown(rig, monkeypatch, tmp_path):
    """Null, not an empty list: none lost is an answer the check did not
    give."""
    from app.config import settings as app_settings

    _kt._file(rig.library / "Film.mkv", "matroska", tag=("IMDB", "tt0"))
    monkeypatch.setattr(app_settings, "FFMPEG_PATH", str(tmp_path / "no-ffmpeg-here"))

    _scan(rig.Session, rig.library)

    assert _stored(rig.Session, "Film.mkv") is None


# ── Where it writes the tiny MP4 ─────────────────────────────────────────────

def _in_the_way(tmp_path):
    """A file where a folder should be: it refuses root as well as anyone
    else, as a read-only mount does, so these behave alike run as root here
    and as an ordinary user in CI."""
    path = tmp_path / "not-a-folder"
    path.write_text("")
    return path


def test_with_no_temp_folder_it_tells_nothing(tmp_path, monkeypatch, caplog):
    """Neither TEMP_DIR nor Python's own temp folder can take a file. The
    file used to be made before the check's try, so the OSError escaped:
    a scan counted every file with tags of its own as an error, and a job
    already queued failed as "finalisation failed". Unknown instead, as
    when FFmpeg cannot start, and said."""
    from app.config import settings as app_settings
    from app.core.probe import mp4_lost_tags

    monkeypatch.setattr(tempfile, "tempdir", str(_in_the_way(tmp_path)))
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(_in_the_way(tmp_path)))

    with caplog.at_level(logging.WARNING, logger="app.core.probe"):
        assert mp4_lost_tags({"format": {"tags": {"IMDB": "tt0"}}}) is None
    assert [r.getMessage().split(":")[0] for r in caplog.records] == [
        "Could not find out which tags an MP4 would keep"]


def test_it_writes_in_temp_dir_under_a_name_the_start_up_sweep_removes(
        tmp_path, monkeypatch):
    """With Python's own temp folder unusable, as in a container started
    read-only with only TEMP_DIR mounted, the tags are still found: the
    tiny MP4 goes to TEMP_DIR. Its name matches what the start-up sweep
    removes from there (main._cleanup_orphaned_temp_files), should a kill
    leave it, and nothing is left behind."""
    from app.config import settings as app_settings
    from app.core.probe import mp4_lost_tags

    monkeypatch.setattr(tempfile, "tempdir", str(_in_the_way(tmp_path)))
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(temp_dir))
    written = []
    run = subprocess.run

    def recording(cmd, *args, **kwargs):
        if cmd[0] == app_settings.FFMPEG_PATH:
            written.append(cmd[-1])
        return run(cmd, *args, **kwargs)
    monkeypatch.setattr(subprocess, "run", recording)

    assert mp4_lost_tags({"format": {"tags": {"IMDB": "tt0"}}}) == ["IMDB"]
    [path] = written
    assert os.path.dirname(path) == str(temp_dir)
    assert fnmatch.fnmatch(os.path.basename(path), "*.remuxarr_tmp")
    assert list(temp_dir.iterdir()) == []


def test_a_temp_dir_it_cannot_write_to_leaves_it_to_python_s_own(
        tmp_path, monkeypatch):
    """TEMP_DIR is not tried when it cannot be written to (the test jobs
    make, ffmpeg._pick_temp_dir); Python's own folder is, and not the
    library: a scan does not write beside the file."""
    from app.config import settings as app_settings
    from app.core.probe import mp4_lost_tags

    monkeypatch.setattr(app_settings, "TEMP_DIR", str(_in_the_way(tmp_path)))
    python_temp = tmp_path / "python-temp"
    python_temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(python_temp))

    assert mp4_lost_tags({"format": {"tags": {"IMDB": "tt0"}}}) == ["IMDB"]
    assert list(python_temp.iterdir()) == []


def test_a_scan_with_no_temp_folder_keeps_the_file_unknown(rig, monkeypatch, tmp_path):
    """The scan's side of the first test: the file is recorded, unknown,
    rather than failing the scan and being skipped at every scan after."""
    from app.config import settings as app_settings

    _kt._file(rig.library / "Film.mkv", "matroska", tag=("IMDB", "tt0"))
    monkeypatch.setattr(tempfile, "tempdir", str(_in_the_way(tmp_path)))
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(_in_the_way(tmp_path)))

    _scan(rig.Session, rig.library)

    assert _stored(rig.Session, "Film.mkv") is None


# ── Where it is kept ─────────────────────────────────────────────────────────

def test_a_scan_of_a_changed_file_finds_them_again(rig):
    _kt._file(rig.library / "Film.mkv", "matroska")
    _scan(rig.Session, rig.library)
    assert _stored(rig.Session, "Film.mkv") == []

    _kt._file(rig.library / "Film.mkv", "matroska", tag=("IMDB", "tt0"),
              extra=["-metadata", "comment=changed"])
    _scan(rig.Session, rig.library)

    assert _stored(rig.Session, "Film.mkv") == ["IMDB"]


@pytest.mark.parametrize("before", [None, "[]"], ids=["never looked at", "out of date"])
def test_a_job_finds_them_again_when_it_starts(rig, before):
    """
    A row from before the column holds null, and a file replaced since its
    scan by one with the same tracks can hold the wrong answer. The job
    finds them from its own probe, as it does the signs of a recording.
    """
    from app.database.models import MediaFile

    _kt._file(rig.library / "Film.mkv", "matroska", tag=("IMDB", "tt0"))
    _scan(rig.Session, rig.library)
    with rig.Session() as db:
        db.query(MediaFile).one().mp4_lost_tags = before
        db.commit()

    _run_jobs(rig)

    assert _stored(rig.Session, "Film.mkv") == ["IMDB"]


def test_a_probe_made_ahead_brings_them_with_it(database, monkeypatch):
    """
    A caller that holds a write open probes first (scanner.probe_ahead),
    and the tags come with that probe: _process_file does not look again.
    """
    from app.core import scanner
    from app.database.session import get_app_settings

    path = _kt._file(database.library / "Film.mkv", "matroska", tag=("IMDB", "tt0"))
    probed = scanner.probe_ahead(str(path))
    assert probed.mp4_lost_tags == ["IMDB"]

    def not_again(*args, **kwargs):
        raise AssertionError("looked for the tags again")
    monkeypatch.setattr(scanner, "mp4_lost_tags", not_again)
    with database.Session() as db:
        scanner._process_file(db, str(path), get_app_settings(db), force_probe=True,
                              dry_run=False, stats=scanner.ScanStats(), probed=probed)

    assert _stored(database.Session, "Film.mkv") == ["IMDB"]


# ── Never while a write is held ──────────────────────────────────────────────

def _watch(monkeypatch, module, seen, database_path):
    """
    Before every look for the tags through module, try to take SQLite's
    write lock from another connection, without waiting, and note whether
    it was free.
    """
    real = module.mp4_lost_tags

    def check_then_look(probe_data, *args, **kwargs):
        other = sqlite3.connect(database_path, timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            seen.append("free")
        except sqlite3.OperationalError as exc:
            seen.append(f"held ({exc})")
        finally:
            other.close()
        return real(probe_data, *args, **kwargs)
    monkeypatch.setattr(module, "mp4_lost_tags", check_then_look)


def _database_path(lib):
    return lib.Session.kw["bind"].url.database


def test_a_scan_looks_with_no_write_open(database, monkeypatch):
    from app.core import scanner

    _kt._file(database.library / "Film.mkv", "matroska", tag=("IMDB", "tt0"))
    seen = []
    _watch(monkeypatch, scanner, seen, _database_path(database))

    _scan(database.Session, database.library)

    assert seen == ["free"]


@pytest.mark.parametrize("which", ["Retry", "Retry All"])
def test_a_retry_looks_with_no_write_of_its_own_open(lib, monkeypatch, which):
    from app.core import scanner
    from app.database.models import QueueItem

    with lib.Session() as db:
        failed = db.query(QueueItem).one().id
    _fail(lib, failed)
    seen = []
    _watch(monkeypatch, scanner, seen, _database_path(lib))

    _retry(lib, which, failed)

    assert seen == ["free"]


def test_a_job_looks_with_no_write_open(lib, monkeypatch):
    from app.core import worker

    seen = []
    _watch(monkeypatch, worker, seen, _database_path(lib))

    answers._run_next(lib)

    assert seen == ["free"]
