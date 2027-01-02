"""
scan_library: the walk, the cancel contract, and the cleanup pass
=================================================================

The function every scan goes through — manual, scheduled and startup — and
none of its 83 statements had ever run in a test. `test_scan_and_cancellation.py`
reads as though it covers this and does not: it pins three request-lifecycle
regressions in the route (offloading to the executor, cancelled-item
timestamps, the delta sentinels an abort failed to reset). Nothing called
`scan_library` at all. Its per-file worker `_process_file` is well covered;
the orchestration around it was not.

The line that makes this worth a file of its own is the cleanup pass:

    stats.removed = cleanup_deleted_files(db, [p for p in paths if os.path.isdir(p)])

When this file was written, `cleanup_deleted_files` did not check that the
directories it was given still existed. It took the prefixes handed to it,
found every MediaFile underneath them, and deleted any whose file
`os.path.exists` said was gone. That comprehension was the only thing
standing between an unmounted share and a wipe, and an unmounted share is
ordinary: an array still spinning up, a remote mount that has not come back,
and a scheduler firing scans on a timer regardless. Widened, one scan removed
every MediaFile row under the missing path along with its queue items,
planned actions, forge jobs, Plex backlog rows and both language-flag tables.
RevertPoints are detached rather than deleted, so undo survived — every
language override the user set by hand did not. Nothing raised. The scan
logged a cheerful removed=N and returned.

Since 47d9443 the pass looks for itself: a missing file's record is kept
unless the nearest folder still there has something in it
(scanner._deletion_is_shown, and test_cleanup_keeps_unmounted_shares.py). The
comprehension is a second guard now, and what these tests say must still hold.

The two tests covering that pull in opposite directions on purpose. One says
a row under an unmounted path must survive; the other says a row whose file
is genuinely gone must still be removed. Either alone can be satisfied by
breaking the other — "never delete anything" passes the first, and the
symptom of that is deleted files that never leave the UI.

Nineteen mutants, all confirmed surviving the full suite before the tests
that kill them were written: eighteen before this file, and the recheck
hand-on, added with the re-check scan, before its test:

  cleanup     the path filter widened to every path given        ALIVE
              the cleanup call replaced by removed = 0           killed
              the auto_cleanup_on_scan setting ignored           killed
              the pass no longer skipped on cancellation         killed
  cancelling  cancel_check's answer discarded                    killed
              no break out of the file loop                      killed
              no break out of the directory walk                 ALIVE
              no break between scan paths                        ALIVE
              stats.cancelled hardcoded False                    killed
  the walk    a missing path breaking instead of continuing      killed
              the pre-count skipping real directories            killed
              the pre-count guard removed entirely               ALIVE
              the is_media_file filter removed                   killed
  per file    the try/except around _process_file removed        killed
              stats.errors no longer incremented                 killed
              force_probe replaced by a literal False            killed
              recheck not handed on to _process_file             killed
              the time.sleep(0) yield removed                    ALIVE
  progress    the total reported as the running count            killed

Each test names the one it closes. The five left alive, with reasoning
rather than a quiet omission:

  * The path filter widened, killed until 47d9443 (above). A path that is not
    a directory cannot be listed, so the pass keeps every record it decides
    from there. Tried over 600 arrangements of three scan paths, one inside
    another and one a sibling by name, each full, empty, not there or a file,
    in every order: widened, the pass never removed a record the filter would
    have kept, and in 48 it kept more.
  * The breaks out of the directory walk and out of the path loop.
    Cancellation is guarded four times over in this function, nested, and
    only the innermost — the break out of the file loop, killed above —
    changes any outcome. Remove either outer one and control still reaches
    the file loop, whose break fires on its first iteration, so nothing is
    processed either way. What is lost is iterations, not results: one
    directory listing per remaining directory or path. Both were mutated
    separately rather than assumed alike, and a test could catch them by
    asserting on what the walker was handed, but that pins an internal call
    where the outcome is already pinned.
  * Removing the pre-count's `if not os.path.isdir(scan_path): continue`.
    `_walk_media_dirs` on a path that is not a directory yields nothing at
    all (verified), so the guard saves a call and changes no count. The
    second copy of that guard, in the walk itself, is a different matter
    and is killed above — the two are only superficially the same line.
  * Removing `time.sleep(0)` at the end of each file. It exists to let HTTP
    handler threads run between files; nothing a test can assert on
    distinguishes it from its absence in-process, and a test that timed
    thread interleaving would fail on a loaded CI runner for reasons that
    have nothing to do with the scanner.

The cleanup pass is never substituted: those tests use a real settings
read, a real walk, the real cleanup_deleted_files and real rows, because
that is where the consequence lives. `_process_file` is substituted
throughout, since it shells out to ffprobe and has its own coverage.

Run from the project root:
    pytest tests/test_scan_library.py -v

Two more came with the cleanup pass re-reading a row before deleting it.
Removing that re-read survived the suite as it stood and is killed by both
tests at the end: a job that renamed the file while the scan walked, and
one that finished during the cleanup. A second mutant, dropping an
up-front re-read of every row, was equivalent once the per-row re-read
existed, so the up-front one was removed rather than kept untested.

The setting ignored survived too from 47d9443 on, without anything here
changing: the missing file in its test was alone in its folder, and such a
record was now kept whatever the setting. The folder holds another file now,
and the test ends by turning the setting on and seeing the record go, so that
it cannot pass for another reason again.

The re-read has since given way to a comparison: the pass reads each row's
path, size and date from the database when it starts, and removes a record
only if they are still the same once the write lock is held
(scanner._remove_record). Leaving the comparison out, or the path out of it,
is killed by the second of those two tests. The first still says what must
happen, but no mutant of the comparison reaches it.

Two more came when the walk's visited-folder set was shared across library
paths, so that a folder two of them reach is walked once: /media and
/media/tv both configured, or a symlink from one library into another.
Measured before the change, a full scan of the first probed every file under
tv twice and counted its second probe as a change, and the second recorded
and queued one file under two paths. Each library path given its own set in
the walk, and in the pre-count, survived the whole 1870-test suite; both are
killed by the tests at the end of the walk section. A third, removing the
skip of a library path an earlier one already walked, was already killed by
the excluded-files list's tests in test_exclude_scan.py, which walk the same
way, and is killed here too, by the file directly in the inner path.

Three more came with the rollback after a file that fails, each run against
the full 2165-test suite before the two tests after the per-file one
existed, and all three survived: the rollback removed, which is the code as
it was; the rollback limited to database errors; and expire_all in its
place, which resets the objects and leaves the failed transaction. The
first and third are killed by both tests. The second is killed only by the
half-written record, as a ValueError is not a database error, which is why
that test exists.

One more came with the scan route handing scan_library a ScanStats of its
own, which it reads while the walk goes to tell the dashboard when the
Queue has changed. Verified by mutation, 1 applied, 1 killed, surviving
first the 39 test files that reach that line: a new ScanStats made whatever
was given, killed by test_the_counts_go_into_a_scanstats_it_is_given.

And one with scanner._folder_id, which took in what the walk tells folders
apart by. The disk left out of that, and only the folder's number kept, passed
the suite as it stood. Killed by test_two_folders_with_one_number_on_two_disks_
are_both_walked.
"""
import os

import pytest

from app.core.scanner import ScanStats, scan_library


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(create_engine("sqlite://"))
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _setting(db, key, value):
    """A real AppSetting row, so the real get_app_settings reads it."""
    from app.database.models import AppSetting

    db.merge(AppSetting(key=key, value=value))
    db.commit()


def _media(db, path):
    from app.database.models import MediaFile

    mf = MediaFile(path=path, filename=os.path.basename(path),
                   directory=os.path.dirname(path), size=100, mtime=1.0)
    db.add(mf)
    db.commit()
    return mf


def _media_files(db):
    from app.database.models import MediaFile

    return {m.path for m in db.query(MediaFile).all()}


def _record_processed(monkeypatch):
    """
    Substitute _process_file and record what it was handed.

    The real one shells out to ffprobe and is covered elsewhere; what is
    being checked here is the orchestration around it. The parameter names
    mirror the real signature so a change to it fails here rather than
    silently recording the wrong argument.
    """
    from app.core import scanner as sc

    calls: list[dict] = []

    def fake(db, path, app_cfg, force_probe, dry_run, stats,
             sonarr_series_id=None, radarr_movie_id=None, recheck=False,
             original_language=None, from_scan=False):
        calls.append({"path": path, "force_probe": force_probe,
                      "dry_run": dry_run, "recheck": recheck,
                      "from_scan": from_scan})

    monkeypatch.setattr(sc, "_process_file", fake)
    return calls


def _library(tmp_path, name, *filenames):
    d = tmp_path / name
    d.mkdir()
    for f in filenames:
        (d / f).write_text("not really a video")
    return str(d)


# ── The cleanup pass ──────────────────────────────────────────────────────────

def test_a_scan_path_that_is_not_mounted_keeps_its_library(db, tmp_path):
    """
    Closed, until 47d9443, the cleanup filter widened from the paths that are
    directories to every path configured. Either guard is enough alone now
    (the module docstring), and this holds with one of them gone.

    The second library here is configured but not mounted, which is what a
    spun-down array or a share that has not come back looks like from
    inside the container. Its rows must be exactly as they were.

    The queue item is in the assertion deliberately: MediaFile surviving is
    not the whole claim, since the delete takes every related row with it,
    and history is not something a rescan can rebuild.
    """
    from app.database.models import QueueItem

    mounted = _library(tmp_path, "tv")
    unmounted = str(tmp_path / "movies")          # never created
    assert not os.path.isdir(unmounted)

    stranded = _media(db, os.path.join(unmounted, "Film.mkv"))
    db.add(QueueItem(file_id=stranded.id, status="pending"))
    db.commit()

    stats = scan_library(db, [mounted, unmounted])

    assert _media_files(db) == {os.path.join(unmounted, "Film.mkv")}
    assert db.query(QueueItem).count() == 1, "the row's history went with it"
    assert stats.removed == 0


def test_a_file_that_is_really_gone_is_still_removed(db, tmp_path,
                                                    monkeypatch):
    """
    Closes: the cleanup call replaced by removed = 0.

    The other half of the test above. Without this one, "never delete
    anything" passes that test, and the symptom of that is a library where
    files deleted on disk never leave the UI.
    """
    _record_processed(monkeypatch)
    # Something else in the folder: a file missing from an empty one could
    # be on a share that is not mounted, and is kept (see
    # test_cleanup_keeps_unmounted_shares).
    mounted = _library(tmp_path, "tv", "Other.mkv")
    _media(db, os.path.join(mounted, "Deleted.mkv"))
    kept = _library(tmp_path, "kept", "Here.mkv")
    _media(db, os.path.join(kept, "Here.mkv"))

    stats = scan_library(db, [mounted, kept])

    assert _media_files(db) == {os.path.join(kept, "Here.mkv")}
    assert stats.removed == 1


def test_cleanup_is_skipped_when_the_setting_is_off(db, tmp_path, monkeypatch):
    """
    Closes: the auto_cleanup_on_scan check dropped, so the pass runs
    whatever the user set. Someone who turned it off did so because their
    library lives on storage that goes away, which is the case where
    running it anyway costs the most.
    """
    _record_processed(monkeypatch)
    _setting(db, "auto_cleanup_on_scan", "false")
    # Something else in the folder, or the record is kept for that instead.
    mounted = _library(tmp_path, "tv", "Other.mkv")
    _media(db, os.path.join(mounted, "Deleted.mkv"))

    stats = scan_library(db, [mounted])

    assert _media_files(db) == {os.path.join(mounted, "Deleted.mkv")}
    assert stats.removed == 0

    # The setting alone kept it.
    _setting(db, "auto_cleanup_on_scan", "true")
    assert scan_library(db, [mounted]).removed == 1


def test_a_cancelled_scan_does_not_run_the_cleanup_pass(db, tmp_path,
                                                        monkeypatch):
    """
    Closes: the cleanup pass no longer skipped on cancellation.

    Not a correctness argument — the pass checks each file's existence
    directly and would be right either way. It is that the user asked it to
    stop, and a library-wide delete is not what stopping looks like.
    """
    _record_processed(monkeypatch)
    mounted = _library(tmp_path, "tv", "One.mkv")
    _media(db, os.path.join(mounted, "Deleted.mkv"))

    stats = scan_library(db, [mounted], cancel_check=lambda: True)

    assert _media_files(db) == {os.path.join(mounted, "Deleted.mkv")}
    assert stats.removed == 0


# ── Cancelling ────────────────────────────────────────────────────────────────

def test_cancelling_stops_after_the_current_file(db, tmp_path, monkeypatch):
    """
    Closes: cancel_check's answer discarded, and the break out of the file
    loop.

    Cancellation is guarded four times over, nested, and the four were
    mutated separately rather than treated as one. Only this innermost
    break changes an outcome; the two outer ones are redundant while it
    stands, and the module docstring records why they are left alive.

    The season subdirectory and the second library are the shapes that
    would tell the outer two apart if anything could. They are kept because
    they are what a real library looks like — a scan cancelled in the first
    directory of the first show must not go on to the next season, or the
    next library — and the assertion is on the whole scan's outcome rather
    than on which break produced it.
    """
    calls = _record_processed(monkeypatch)
    first = _library(tmp_path, "tv", "A.mkv", "B.mkv")
    season = tmp_path / "tv" / "Season 02"
    season.mkdir()
    (season / "C.mkv").write_text("not really a video")
    second = _library(tmp_path, "movies", "D.mkv")

    stats = scan_library(db, [first, second], cancel_check=lambda: True)

    assert len(calls) == 1, "the scan kept going after it was cancelled"
    assert stats.total == 1


def test_a_cancelled_scan_reports_that_it_was_cancelled(db, tmp_path,
                                                        monkeypatch):
    """
    Closes: stats.cancelled hardcoded to False. It is the only way the
    caller can tell a scan that stopped early from one that finished, and
    the route broadcasts and logs on the strength of it — so the UI would
    report a complete scan of a library that was half walked.
    """
    _record_processed(monkeypatch)
    lib = _library(tmp_path, "tv", "A.mkv", "B.mkv")

    cancelled = scan_library(db, [lib], cancel_check=lambda: True)
    completed = scan_library(db, [lib], cancel_check=lambda: False)

    assert cancelled.cancelled is True
    assert completed.cancelled is False


# ── The walk ──────────────────────────────────────────────────────────────────

def test_a_missing_path_does_not_stop_the_paths_after_it(db, tmp_path,
                                                         monkeypatch):
    """
    Closes: the missing-path branch breaking out of the loop instead of
    continuing to the next path.

    Anyone with two libraries has this: one mount is late, and the scan
    silently covers none of the libraries configured after it. Ordering is
    the whole test, so the missing path goes first.
    """
    calls = _record_processed(monkeypatch)
    missing = str(tmp_path / "not-mounted")
    present = _library(tmp_path, "tv", "A.mkv")

    scan_library(db, [missing, present])

    assert [c["path"] for c in calls] == [os.path.join(present, "A.mkv")]


def test_only_media_files_are_processed(db, tmp_path, monkeypatch):
    """
    Closes: the is_media_file filter removed from the walk. Every artwork
    file, .nfo and sidecar subtitle in the library would be handed to
    _process_file, which stats it and hands it to ffprobe.
    """
    calls = _record_processed(monkeypatch)
    lib = _library(tmp_path, "tv", "Ep.mkv", "Ep.nfo", "Ep.eng.srt",
                   "poster.jpg")

    scan_library(db, [lib])

    assert [os.path.basename(c["path"]) for c in calls] == ["Ep.mkv"]


def test_progress_is_reported_against_the_real_total(db, tmp_path,
                                                     monkeypatch):
    """
    Closes: the pre-count skipping the directories it should count, and the
    total reported as the running count.

    Both produce a progress bar that is wrong rather than absent — X of 0,
    or a bar pinned at 100% for the whole scan — which is the kind of
    breakage that gets lived with rather than reported.
    """
    _record_processed(monkeypatch)
    lib = _library(tmp_path, "tv", "A.mkv", "B.mkv", "C.mkv", "notes.txt")
    seen: list[tuple[int, int]] = []

    scan_library(db, [lib], progress_callback=lambda s, t: seen.append((s, t)))

    assert seen == [(1, 3), (2, 3), (3, 3)]


def test_the_counts_go_into_a_scanstats_it_is_given(db, tmp_path, monkeypatch):
    """
    Closes: a new ScanStats made whatever was given.

    The scan route hands scan_library a ScanStats of its own and reads it
    from progress_callback, to tell the dashboard when the Queue has
    changed, so the counts have to be in it while the walk goes, not only in
    what is returned at the end.
    """
    _record_processed(monkeypatch)
    lib = _library(tmp_path, "tv", "A.mkv", "B.mkv", "C.mkv")
    given = ScanStats()
    seen: list[int] = []

    returned = scan_library(db, [lib], stats=given,
                            progress_callback=lambda s, t: seen.append(given.total))

    assert seen == [1, 2, 3]
    assert returned is given


@pytest.mark.parametrize("inner_first", [False, True], ids=["outer-first", "inner-first"])
def test_a_library_path_inside_another_is_walked_once(db, tmp_path, monkeypatch,
                                                      inner_first):
    """
    Closes: the walk and the pre-count each given a visited set per library
    path, and the skip of a library path an earlier one already walked.

    /media and /media/tv both configured. With a set per path, every file
    under tv was probed twice, counted twice in the summary and the progress
    total, and its second probe counted as a change. Both orders, since
    whichever path comes first is the one that walks the shared folders.
    Top.mkv sits directly in the inner path's own folder, which is the one
    file the top-level skip protects: the subfolders below it are pruned by
    the walk anyway.
    """
    calls = _record_processed(monkeypatch)
    outer = tmp_path / "media"
    inner = outer / "tv"
    (inner / "Show").mkdir(parents=True)
    expected = [outer / "Film.mkv", inner / "Top.mkv", inner / "Show" / "Ep.mkv"]
    for path in expected:
        path.write_text("not really a video")
    (inner / "Show" / "Ep-trailer.mkv").write_text("not really a video")
    paths = [str(inner), str(outer)] if inner_first else [str(outer), str(inner)]
    progress: list[tuple[int, int]] = []

    stats = scan_library(db, paths,
                         progress_callback=lambda s, t: progress.append((s, t)))

    assert sorted(c["path"] for c in calls) == sorted(str(p) for p in expected)
    assert progress[-1] == (3, 3)
    assert (stats.total, stats.excluded) == (3, 1)


def test_a_folder_a_symlink_brings_into_another_library_is_walked_once(
        db, tmp_path, monkeypatch):
    """
    Closes: the walk given a visited set per library path, for the case
    where that recorded and queued one file twice.

    A symlink in one library to a show folder in another. Each path string
    was new to the database, so the same file got two records and two jobs.
    """
    calls = _record_processed(monkeypatch)
    a = tmp_path / "a"
    (a / "Show").mkdir(parents=True)
    (a / "Show" / "Ep.mkv").write_text("not really a video")
    b = tmp_path / "b"
    b.mkdir()
    os.symlink(a / "Show", b / "Show")

    scan_library(db, [str(a), str(b)])

    assert [c["path"] for c in calls] == [str(a / "Show" / "Ep.mkv")]


def test_two_folders_with_one_number_on_two_disks_are_both_walked(db, tmp_path, monkeypatch):
    """
    Closes: a folder told apart by its number without its disk. Each disk
    numbers its own folders, so libraries on two disks can have the same one.
    The second would be taken for the first, and none of its files scanned.
    """
    calls = _record_processed(monkeypatch)
    libraries = [_library(tmp_path, "tv", "A.mkv"), _library(tmp_path, "films", "B.mkv")]
    stat = os.stat

    def numbered(path, *args, **kwargs):
        found = stat(path, *args, **kwargs)
        if path not in libraries:
            return found
        mode, _number, _disk, *rest = found
        return os.stat_result((mode, 7, libraries.index(path), *rest))

    monkeypatch.setattr(os, "stat", numbered)

    scan_library(db, libraries)

    assert sorted(os.path.basename(c["path"]) for c in calls) == ["A.mkv", "B.mkv"]


# ── Per file ──────────────────────────────────────────────────────────────────

def test_one_file_that_raises_does_not_end_the_scan(db, tmp_path,
                                                    monkeypatch):
    """
    Closes: the try/except around _process_file removed, and stats.errors
    left un-incremented.

    A library scan that dies on its first unreadable file leaves everything
    after it unscanned, and the failure surfaces as a scan that finished
    suspiciously early rather than as an error against the file that caused
    it. The count is the other half: it is what the summary reports, and a
    scan reporting zero errors is a scan nobody looks into.
    """
    from app.core import scanner as sc

    seen: list[str] = []

    def fake(db, path, app_cfg, force_probe, dry_run, stats,
             sonarr_series_id=None, radarr_movie_id=None, recheck=False,
             original_language=None, from_scan=False):
        seen.append(path)
        if os.path.basename(path) == "B.mkv":
            raise OSError("unreadable")

    monkeypatch.setattr(sc, "_process_file", fake)
    lib = _library(tmp_path, "tv", "A.mkv", "B.mkv", "C.mkv")

    stats = scan_library(db, [lib])

    assert len(seen) == 3, "the scan stopped at the file that raised"
    assert stats.errors == 1


def _recording_fake(monkeypatch, first_file):
    """
    Substitute _process_file with one that records each file the way the
    real one does, a MediaFile row committed per file, and hands the FIRST
    file walked to first_file(db, path) instead.

    The first file, not a named one: os.walk does not order a directory's
    files, so a test keyed to "B.mkv" could find it walked last, with nothing
    after it to be affected.
    """
    from app.core import scanner as sc
    from app.database.models import MediaFile

    seen: list[str] = []

    def fake(db, path, app_cfg, force_probe, dry_run, stats,
             sonarr_series_id=None, radarr_movie_id=None, recheck=False,
             original_language=None, from_scan=False):
        seen.append(path)
        if len(seen) == 1:
            first_file(db, path)
            return
        db.add(MediaFile(path=path, filename=os.path.basename(path),
                         directory=os.path.dirname(path), size=100, mtime=1.0))
        db.commit()

    monkeypatch.setattr(sc, "_process_file", fake)
    return seen


def test_a_database_error_on_one_file_does_not_end_the_scan(db, tmp_path,
                                                            monkeypatch):
    """
    Closes: the rollback after a failed file removed, and replaced by
    expire_all, which looks like a reset and leaves the failed transaction.

    The session is shared by the whole walk, and a failed flush leaves it
    refusing everything until it is rolled back. The clash is the race the
    real scanner has: a Sonarr or Radarr webhook records the same new file
    while the scan is probing it, so the scan's own insert of that path hits
    the UNIQUE constraint. Without the rollback every file after it failed
    with PendingRollbackError, then the cleanup pass raised out of
    scan_library, and the scan reported failure with 0 files.

    The other writer's row is committed through this same session because
    the module's in-memory database has one connection; what matters is the
    order, its commit landing before the scan's flush.
    """
    from app.database.models import MediaFile

    def clash(db, path):
        row = dict(path=path, filename=os.path.basename(path),
                   directory=os.path.dirname(path), size=100, mtime=1.0)
        db.add(MediaFile(**row))        # the webhook's insert, committed
        db.commit()
        db.add(MediaFile(**row))        # the scan's own insert of the same path
        db.flush()

    seen = _recording_fake(monkeypatch, clash)
    lib = _library(tmp_path, "tv", "A.mkv", "B.mkv", "C.mkv")

    stats = scan_library(db, [lib])

    assert len(seen) == 3
    assert stats.errors == 1, "the files after the clash failed as well"
    assert _media_files(db) == {os.path.join(lib, f) for f in ("A.mkv", "B.mkv", "C.mkv")}


def test_a_file_that_fails_leaves_no_half_written_record(db, tmp_path,
                                                         monkeypatch):
    """
    Closes: the rollback removed, and narrowed to database errors.

    The real _process_file has a file's record in the session before it
    decides, and analyze_file raises on purpose for a container it cannot
    identify. Without the rollback the next file's commit saved that record,
    with the size and mtime it has on disk, so every later delta scan called
    the file unchanged and never tried it again: reported once, then left
    unprocessed until a Force Full Rescan. A rollback only for database
    errors still leaves it, because this is not one.

    No record means the next scan treats the file as new and tries it again,
    which is what the webhook, retry and Ask again paths already do.
    """
    from app.database.models import MediaFile

    failed: list[str] = []

    def half_written(db, path):
        failed.append(path)
        db.add(MediaFile(path=path, filename=os.path.basename(path),
                         directory=os.path.dirname(path), size=100, mtime=1.0))
        db.flush()
        raise ValueError("Cannot determine container format")

    _recording_fake(monkeypatch, half_written)
    lib = _library(tmp_path, "tv", "A.mkv", "B.mkv", "C.mkv")

    stats = scan_library(db, [lib])

    assert stats.errors == 1
    assert failed[0] not in _media_files(db), \
        "the failed file's record was committed by the file after it"
    assert len(_media_files(db)) == 2


def test_the_scan_mode_reaches_every_file(db, tmp_path, monkeypatch):
    """
    Closes: force_probe replaced by a literal False, which turns every full
    scan into a delta scan. Nothing fails — files that changed without
    changing size or mtime are simply never re-probed, so the decisions the
    queue is built from are made against stale track data indefinitely.

    Both flags are asserted, with different values, because they are
    adjacent booleans in a positional call: asserting only force_probe
    would let the two swap places unnoticed.
    """
    _setting(db, "dry_run_mode", "false")
    calls = _record_processed(monkeypatch)
    lib = _library(tmp_path, "tv", "A.mkv")

    scan_library(db, [lib], force_probe=True)
    scan_library(db, [lib], force_probe=False)

    assert [(c["force_probe"], c["dry_run"]) for c in calls] == [
        (True, False), (False, False),
    ]


def test_a_recheck_reaches_every_file(db, tmp_path, monkeypatch):
    """
    Closes: scan_library not handing recheck on to _process_file. The
    re-check would run as a plain delta scan and report success, and the
    settings change it was started for would reach none of the files.
    """
    _setting(db, "dry_run_mode", "false")
    calls = _record_processed(monkeypatch)
    lib = _library(tmp_path, "tv", "A.mkv", "B.mkv")

    scan_library(db, [lib], recheck=True)
    scan_library(db, [lib])

    assert [c["recheck"] for c in calls] == [True, True, False, False]


def test_every_kind_of_scan_says_it_is_one(db, tmp_path, monkeypatch):
    """
    Closes: scan_library not telling _process_file it is a scan. A file
    whose audio cannot be copied would be queued again by every full scan
    and re-check, to fail again (scanner._held_back).
    """
    _setting(db, "dry_run_mode", "false")
    calls = _record_processed(monkeypatch)
    lib = _library(tmp_path, "tv", "A.mkv")

    scan_library(db, [lib])
    scan_library(db, [lib], recheck=True)
    scan_library(db, [lib], force_probe=True)

    assert [c["from_scan"] for c in calls] == [True, True, True]


# ── A job that renames a file while the scan that queued it is still going ───
#
# A scan queues files as it walks, and the worker runs those jobs while the
# walk carries on. A job that changes the container renames the file and
# updates its row. The scan's session could still hold the old path, and its
# cleanup pass then deleted the live row as missing — the file's history with
# it, and its revert point left unmatched. These need two real sessions, so
# they use a database file rather than memory_engine()'s one shared
# connection.

def _two_sessions(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(create_engine(f"sqlite:///{tmp_path / 'remuxarr.db'}",
                                              connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    return factory


def _queued_mkv(scan, lib):
    from app.database.models import MediaFile, QueueItem

    mkv = lib / "Show.mkv"
    mkv.write_bytes(b"original")
    media = MediaFile(path=str(mkv), filename=mkv.name, directory=str(lib),
                      size=8, mtime=1.0)
    scan.add(media)
    scan.commit()
    scan.add(QueueItem(file_id=media.id, status="pending", priority=5))
    scan.commit()
    return media


def _job_converts_to_mp4(factory, media_id, lib):
    """What the worker does to the row and the disk for an MKV → MP4 job."""
    from app.database.models import MediaFile, QueueItem

    worker = factory()
    mkv, mp4 = lib / "Show.mkv", lib / "Show.mp4"
    os.remove(mkv)
    mp4.write_bytes(b"processed")
    row = worker.get(MediaFile, media_id)
    row.path, row.filename = str(mp4), mp4.name
    worker.query(QueueItem).filter(QueueItem.file_id == media_id).one().status = "success"
    worker.commit()
    worker.close()


def test_a_file_a_job_renamed_during_the_scan_is_not_removed(tmp_path):
    """
    The scan read the row after queueing it — it logs the file's name —
    so its session held the .mkv path when the job moved the file to .mp4.
    """
    from app.core.scanner import cleanup_deleted_files
    from app.database.models import MediaFile, QueueItem

    factory = _two_sessions(tmp_path)
    lib = tmp_path / "tv"
    lib.mkdir()
    scan = factory()
    media = _queued_mkv(scan, lib)
    assert media.filename == "Show.mkv"      # the scan's log line reads it

    _job_converts_to_mp4(factory, media.id, lib)

    assert cleanup_deleted_files(scan, [str(lib)]) == 0

    check = factory()
    assert check.get(MediaFile, media.id).path == str(lib / "Show.mp4")
    assert check.query(QueueItem).count() == 1, "the file's history went with it"
    # Closed, so disposing the engine at the end of the test closes their
    # connections: a file engine's pool cannot reach one a session holds.
    check.close()
    scan.close()


def test_a_job_that_finishes_during_the_cleanup_is_not_removed(tmp_path, monkeypatch):
    """
    The cleanup lists the rows, then works through them. A job can rename
    the file between the two: the listed path is gone, the row is not.
    """
    import app.core.scanner as scanner_mod
    from app.core.scanner import cleanup_deleted_files
    from app.database.models import MediaFile

    factory = _two_sessions(tmp_path)
    lib = tmp_path / "tv"
    lib.mkdir()
    scan = factory()
    media = _queued_mkv(scan, lib)
    mkv = str(lib / "Show.mkv")

    real_exists = os.path.exists
    finished = []

    def exists(path):
        # The first look at the .mkv is the moment the job finishes.
        if path == mkv and not finished:
            finished.append(True)
            _job_converts_to_mp4(factory, media.id, lib)
            return False
        return real_exists(path)

    monkeypatch.setattr(scanner_mod.os.path, "exists", exists)

    assert cleanup_deleted_files(scan, [str(lib)]) == 0
    with factory() as check:
        assert check.get(MediaFile, media.id) is not None
    scan.close()
