"""
A language answered in Review while the file's job is running.

apply_language saved the override and deleted the question, then saw the
job running and left it alone, saying the choice would apply after the job
"(next scan)". It did not. The job had decided before the answer existed,
and when it finished it recorded the file's new size and mtime, so every
delta scan, scheduled ones included, saw the file as unchanged. The question
was gone from Review and only a Full Scan applied the answer. Reproduced
with real FFmpeg before this file existed. A failed or aborted job leaves
the file as it was, so the stored size and mtime still match and the answer
is lost the same way.

The file is now marked (MediaFile.reevaluate_after_job). After a successful
job the worker looks at it again straight away, so the answer goes into a
follow-up job. After any other ending the next scan does, as it would for a
changed file. The mark is cleared only when the file is looked at with no
job running for it: a scan during the job would otherwise use it up and
stop at the in-progress check, which queues nothing.

Verified by mutation, 7 applied, 7 killed, each surviving the suite as it
stood (1990 tests) first. Six are killed here, the seventh, the column's
upgrade step missing, by test_schema_migration:

  • the mark never set                       → all four
  • no look after a successful job           → the successful job
  • a look after any ending, not only success → both endings
  • a delta scan ignoring the mark           → both endings
  • the mark used up while a job runs        → the scan during the job
  • the mark never cleared                   → the successful job, both
                                               endings

test_an_answer_after_a_job_lands_on_the_track_it_was_asked_about is about
an answer given after the job rather than during it: the question had to
follow its track through the job first. Its mutation record is in
test_job_finalisation.py, beside the tests that pin the re-key itself; three
of those ten mutants are killed here as well (the re-key not called, the old
track list read only with answers, and audio questions left out).

test_a_claim_during_an_answer_takes_the_job_the_answer_queues is about the
worker claiming the file's job while an answer replaces it. Its mutation
record is in test_queue_routes.py, beside the claim tests that kill the same
mutants with no file to probe; two of those three are killed here as well (a
miss giving up, and the row count ignored).

test_a_claim_while_an_answer_replaces_the_job_waits_for_it is about the
answer itself: its running-job check, its read of the waiting job and its
delete, which it now does under revert_lock.CLAIM_LOCK. Verified by
mutation, 4 applied, 4 killed, each surviving first the 55 test files that
reach the answer or the lock, as they stood, and each killed by the claim
taking the job the answer was about to replace:

  • no lock                                  → both moments
  • the lock around the check only           → before the delete
  • the lock released before the delete      → before the delete
  • the lock taken after the check           → after the check

With the lock around the check only, the claim started after the check
waits for the lock and then races the answer's read, so that case may pass
or fail under the mutant; it is not counted.

test_an_answer_given_as_the_job_is_picked_up_is_applied_by_it is about the
half second before the job decides. Its mutation record is in
test_reads_before_writes.py, with the other answers given then.

The two tests of a confirmation cleared are about Clear Confirmation on the
Review page. It resets the file's scan stamp for the next scan to look, and a
job running for the file stamped it anew, so the tracks stayed out of Review
until a re-check. The file is marked now as well. Verified by mutation, 2
applied, 2 killed, each surviving the whole suite as it stood (3962 tests)
first:

  • the mark never set                       → both moments of the job
  • a file with nothing to clear marked      → test_queue_routes, the file
                                               never confirmed

The mark in place of the scan stamp was already caught by test_queue_routes.

The four tests after those are about the answer's probe of the file, which
it now makes before its delete opens a write transaction
(scanner.probe_ahead). Verified by mutation, 4 applied, 4 killed, each
surviving the whole suite as it stood (2823 tests) first:

  • the probe not handed to _process_file    → no write open at the probe,
                                               and the unreadable file (a
                                               second probe)
  • the probe used though the file changed   → the replaced file
  • a failed probe made again                → the unreadable file
  • the probe made after the delete instead  → other writes going ahead,
                                               and no write open at the probe

On the code before probe_ahead, other writes going ahead and no write open
at the probe fail for the reason they exist. The replaced-file test fails
there only because its first probe is then _process_file's own, made before
the file is replaced, and the unreadable-file test passes. Those two pin what
probe_ahead must get right, and their mutants are their evidence.

test_an_answer_for_a_file_that_cannot_be_read_keeps_its_job is about what an
answer leaves when it cannot re-read the file: the delete of the waiting job
is now rolled back. Verified by mutation, 2 applied, 2 killed, each
surviving first the 55 test files that reach the answer or Retry's handling
of an unreadable file, as they stood:

  • no rollback                               → both ways
  • a rollback only when the probe failed     → cannot be stat'ed

test_an_answer_outside_the_keep_list_removes_the_track and
test_a_keep_list_changed_after_answering_decides_at_the_next_recheck run
item 32 for real: an audio answer goes by the keep list, and an answered
track outside it is removed. test_answering_one_of_two_untagged_tracks_
tags_the_other_in_the_same_job is the real re-check of what Always Fix
does once an answer counts as a tag. test_a_subtitle_answer_outside_the_
keep_list_removes_the_track and test_a_keep_list_changed_after_answering_
decides_a_subtitle_at_the_next_recheck run item 33 the same way for
subtitles, on a file the scan leaves alone. Their mutation record is in
test_language_answers_keep.py.

Since then the lib fixture, and the re-key test, keep Japanese as well as
English, so the Japanese answers the other tests give are kept rather than
dropped. When that changed, the six mark mutants, the three re-key ones,
the four probe_ahead ones and the two rollback ones were rebuilt from the
records above and run against this file before the change and after: each
is killed by the same tests both times. The claim and lock mutants were
not run again; their tests assert on claims, job rows and the log, not on
the tracks a job leaves, and passed with either fixture.
"""
import asyncio
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest


needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available",
)
pytestmark = needs_ffmpeg


class _WS:
    async def broadcast_json(self, *args, **kwargs):
        pass


def _audio_languages(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream_tags=language", "-of", "json", str(path)],
        capture_output=True, text=True, check=True)
    return [(s.get("tags") or {}).get("language") for s in json.loads(out.stdout)["streams"]]


@pytest.fixture
def database(tmp_path, monkeypatch):
    """
    A file-backed database the worker and the routes both use, with Dry Run
    off and an empty library folder.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.core.worker as worker
    import app.database.session as session_module
    from app.config import settings as app_settings
    from app.database.models import AppSetting, Base

    engine = create_engine(f"sqlite:///{tmp_path / 'remuxarr.db'}",
                           connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(tmp_path / "tmp"))
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(tmp_path / "recycle"))
    (tmp_path / "recycle").mkdir()

    library = tmp_path / "library"
    library.mkdir()
    with factory() as db:
        db.merge(AppSetting(key="dry_run_mode", value=json.dumps(False)))
        db.commit()

    yield SimpleNamespace(Session=factory, worker=worker, library=library)
    engine.dispose()


@pytest.fixture
def lib(database):
    """
    Movie.mkv with two untagged audio tracks, scanned under Ask for audio:
    a job is queued to convert it to MP4, and each track is a question in
    Audio Language Review. The default, Leave, asks nothing.

    Japanese is kept as well as English. The tests here answer Japanese,
    and an answered track goes by the keep list, so with English alone the
    answered tracks would be dropped (the fallback keeping one) and the
    tests would be about the keep list rather than when an answer applies.
    """
    from app.core import scanner
    from app.database.models import AppSetting, AudioLanguageFlag, QueueItem

    factory, library = database.Session, database.library
    video = library / "Movie.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
        "-map", "0:v", "-map", "1:a", "-map", "2:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-f", "matroska", str(video)], check=True)

    with factory() as db:
        db.merge(AppSetting(key="fix_undefined_language_audio",
                            value=json.dumps("always_ask")))
        db.merge(AppSetting(key="keep_audio_languages", value=json.dumps(["eng", "jpn"])))
        db.commit()
        scanner.scan_library(db, [str(library)], force_probe=True)
        assert [q.status for q in db.query(QueueItem)] == ["pending"], "no job queued"
        assert db.query(AudioLanguageFlag).count() == 2, "no questions to answer"

    return database


def _answer(lib, language="jpn"):
    """Answer every audio question, as the Review page does."""
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.audio_language import apply_language
    from app.database.models import AudioLanguageFlag

    with lib.Session() as db:
        ids = [f.id for f in db.query(AudioLanguageFlag)]
        return apply_language(ApplyRequest(flag_ids=ids, target_language=language), db)


def _run_next(lib):
    """Claim the next job and run it through the worker's own wrapper."""
    async def go():
        job_id = lib.worker._claim_next()
        assert job_id is not None, "nothing to claim"
        await lib.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
        return job_id
    return asyncio.run(go())


def _state(lib):
    from app.database.models import MediaFile, QueueItem

    with lib.Session() as db:
        media = db.query(MediaFile).one()
        return SimpleNamespace(
            path=media.path, marked=media.reevaluate_after_job,
            jobs=[(q.status, q.reason) for q in db.query(QueueItem).order_by(QueueItem.id)])


def _scan(lib):
    from app.core import scanner

    with lib.Session() as db:
        return scanner.scan_library(db, [str(lib.library)], force_probe=False)


def test_an_answer_given_while_the_job_runs_is_applied_after_it(lib, monkeypatch):
    real_load = lib.worker._load_job_data
    replies = []

    def load_then_answer(job_id):
        data = real_load(job_id)        # the job's decision is made here
        replies.append(_answer(lib))
        return data
    monkeypatch.setattr(lib.worker, "_load_job_data", load_then_answer)

    _run_next(lib)
    monkeypatch.setattr(lib.worker, "_load_job_data", real_load)

    assert replies[0]["applied"] == 0, "the file was not running when answered"
    after = _state(lib)
    assert after.jobs[0][0] == "success"
    assert after.jobs[1][0] == "pending", f"nothing queued after the job: {after.jobs}"
    assert "language" in after.jobs[1][1]
    assert after.marked is False

    _run_next(lib)
    assert _audio_languages(after.path) == ["jpn", "jpn"]


def test_an_answer_given_as_the_job_is_picked_up_is_applied_by_it(lib, monkeypatch):
    """The worker has read the file's record by its probe of the file, and
    reads the answers again after it. The film is written once, not twice."""
    probe, replies = lib.worker.probe_file, []

    def answer_then_probe(*args, **kwargs):
        if not replies:
            replies.append(_answer(lib))
        return probe(*args, **kwargs)
    monkeypatch.setattr(lib.worker, "probe_file", answer_then_probe)

    _run_next(lib)

    assert replies[0]["deferred"] == [1]
    after = _state(lib)
    assert [status for status, _ in after.jobs if status != "skipped"] == ["success"]
    assert _audio_languages(after.path) == ["jpn", "jpn"]


@pytest.mark.parametrize("ending", ["failed", "cancelled"])
def test_after_a_job_that_did_not_succeed_the_next_scan_applies_it(lib, monkeypatch, ending):
    """
    Nothing is queued when the job ends: that would be a retry nobody asked
    for. The next delta scan looks at the file although it is unchanged on
    disk, and only that once.
    """
    from app.database.models import QueueItem

    async def answered_then_ended(job_id, ws_manager, loop):
        assert _answer(lib)["applied"] == 0
        with lib.Session() as db:
            db.get(QueueItem, job_id).status = ending
            db.commit()
    monkeypatch.setattr(lib.worker, "_run_job", answered_then_ended)

    _run_next(lib)
    ended = _state(lib)
    assert ended.jobs == [(ending, ended.jobs[0][1])], "a job was queued as this one ended"
    assert ended.marked is True

    stats = _scan(lib)
    assert stats.queued == 1
    after = _state(lib)
    assert "language" in after.jobs[-1][1]
    assert after.marked is False

    assert _scan(lib).unchanged == 1, "the file is looked at on every scan"


# ── A confirmation taken back ────────────────────────────────────────────────

def _confirm(lib):
    from app.api.routes._language_review import IgnoreRequest
    from app.api.routes.audio_language import ignore_flags

    with lib.Session() as db:
        assert ignore_flags(IgnoreRequest(file_ids=[1]), db)["ignored"] == 1


def _clear_confirmation(lib):
    from app.api.routes.queue import ClearAcknowledgedRequest, clear_acknowledged

    with lib.Session() as db:
        assert clear_acknowledged(ClearAcknowledgedRequest(file_ids=[1]), db)["cleared"] == 1


def _questions(lib):
    from app.database.models import AudioLanguageFlag

    with lib.Session() as db:
        return db.query(AudioLanguageFlag).count()


@pytest.mark.parametrize("step", ["probe_file", "_load_job_data"],
                         ids=["as it is picked up", "while it runs"])
def test_a_confirmation_cleared_during_the_job_asks_again_after_it(lib, monkeypatch, step):
    _confirm(lib)
    assert _questions(lib) == 0
    real, left = getattr(lib.worker, step), [None]

    def then_clear(*args, **kwargs):
        result = real(*args, **kwargs)
        if left:
            left.pop()
            _clear_confirmation(lib)
        return result
    monkeypatch.setattr(lib.worker, step, then_clear)

    _run_next(lib)

    assert not left
    assert _questions(lib) == 2
    after = _state(lib)
    assert [status for status, _ in after.jobs if status != "skipped"] == ["success"]
    assert after.marked is False


def test_a_confirmation_cleared_with_no_job_is_looked_at_by_one_scan(lib):
    _run_next(lib)
    _confirm(lib)
    _clear_confirmation(lib)
    assert _questions(lib) == 0

    _scan(lib)
    assert _questions(lib) == 2
    assert _scan(lib).unchanged == 1, "the file is looked at on every scan"


def test_a_scan_while_the_job_runs_leaves_the_mark(lib):
    """The job is still running, so its file cannot be queued yet; using the
    mark up here would lose the answer when the job ends."""
    job_id = lib.worker._claim_next()
    assert _answer(lib)["applied"] == 0

    stats = _scan(lib)

    assert stats.unchanged == 1
    assert _state(lib).marked is True
    lib.worker._finish_job(job_id, False, None, None, "stopped for the test")


# ── The worker claiming the file's job while an answer replaces it ───────────
#
# apply_language deletes the file's waiting job, then probes the file and
# queues a replacement, and commits only after the probe. A test of that
# race needs two things a real queue has and the fixture does not: the
# database in WAL mode, as the app's engine runs it, and a row newer than
# the file's job. SQLite hands a deleted row's id to the next insert when
# the deleted row was the newest, so without that row the replacement takes
# the deleted job's id, the racing UPDATE lands on it, and nothing fails.

def _like_a_real_queue(lib):
    """Switch the fixture's database to WAL and add another file's finished
    job after Movie.mkv's. Returns Movie.mkv's waiting job's id."""
    from app.database.models import MediaFile, QueueItem

    with lib.Session.kw["bind"].connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode=WAL").scalar() == "wal"
    with lib.Session() as db:
        waiting = db.query(QueueItem).filter(QueueItem.status == "pending").one().id
        other = MediaFile(path=str(lib.library / "Other.mkv"), filename="Other.mkv",
                          directory=str(lib.library), size=1, mtime=1.0, status="success")
        db.add(other)
        db.flush()
        db.add(QueueItem(file_id=other.id, status="success"))
        db.commit()
    return waiting


def test_a_claim_during_an_answer_takes_the_job_the_answer_queues(lib, monkeypatch, caplog):
    """
    The worker selected Movie.mkv's job while the answer was probing the
    file, after the answer had deleted the job and before it committed. The
    claim's UPDATE waited for that commit and then matched no row: "Failed
    to claim next job" with a StaleDataError, as in a user's log after
    answering Review questions, and a claim that returned None, which the
    worker loop reads as an empty queue. The claim now takes the job the
    answer queued in its place.
    """
    import logging
    import threading

    from sqlalchemy import event

    import app.api.routes._language_review as review
    from app.database.models import MediaFile, QueueItem

    waiting = _like_a_real_queue(lib)

    # The answer stops before its probe, its delete flushed but not
    # committed, until the claim has selected the job and reached its UPDATE.
    real_process_file = review._process_file
    probing, go_on = threading.Event(), threading.Event()

    def process_file_after_the_claim(*args, **kwargs):
        probing.set()
        go_on.wait(10)
        return real_process_file(*args, **kwargs)
    monkeypatch.setattr(review, "_process_file", process_file_after_the_claim)

    replies = []
    answering = threading.Thread(target=lambda: replies.append(_answer(lib)))
    answering.start()
    assert probing.wait(10), "the answer never reached its probe"

    claiming = threading.get_ident()
    reached = []

    def release_the_answer(conn, cursor, statement, *rest):
        if (threading.get_ident() == claiming
                and statement.lstrip().upper().startswith("UPDATE QUEUE_ITEMS")):
            reached.append(statement)
            go_on.set()
    engine = lib.Session.kw["bind"]
    event.listen(engine, "before_cursor_execute", release_the_answer)
    caplog.set_level(logging.INFO)
    try:
        claimed = lib.worker._claim_next()
    finally:
        go_on.set()
        answering.join(30)
        event.remove(engine, "before_cursor_execute", release_the_answer)

    assert reached, "the claim never reached its UPDATE"
    assert replies == [{"applied": 1, "errors": [], "deferred": [], "dry_run": False}]
    with lib.Session() as db:
        movie = db.query(MediaFile).filter(MediaFile.filename == "Movie.mkv").one()
        assert db.get(QueueItem, waiting) is None, "the answer did not replace the job"
        assert claimed is not None, "the claim gave up with a job waiting"
        job = db.get(QueueItem, claimed)
        assert job is not None, f"claimed job {claimed}, which the answer had deleted"
        assert (job.file_id, job.status) == (movie.id, "processing")
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR], (
        "a job that stopped waiting was logged as a failed claim")


class _WatchedLock:
    """
    A stand-in for revert_lock.CLAIM_LOCK that records which threads found
    it held and had to wait, and sets an event when one does: how a test
    knows a claim is blocked on the lock without sleeping to find out.
    """

    def __init__(self, on_wait):
        import threading

        self._lock = threading.Lock()
        self._on_wait = on_wait
        self.waited = []

    def acquire(self, blocking=True, timeout=-1):
        import threading

        if self._lock.acquire(blocking=False):
            return True
        if not blocking:
            return False
        self.waited.append(threading.get_ident())
        self._on_wait.set()
        return self._lock.acquire(True, timeout)

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()


def _the_running_job_check(statement, parameters):
    return (statement.lstrip().upper().startswith("SELECT")
            and "FROM queue_items" in statement and "processing" in tuple(parameters))


@pytest.mark.parametrize("moment", ["after the running-job check", "before the delete"])
def test_a_claim_while_an_answer_replaces_the_job_waits_for_it(lib, monkeypatch, caplog, moment):
    """
    The answer checked that no job was running for the file, then read the
    waiting job and deleted it. A claim between the check and the delete
    took the job, and the answer deleted it while it ran: its result was
    never recorded, and the job the answer queued in its place could start
    beside it on the same file. A claim between the check and the read took
    it as well: nothing was then deleted and the file was marked, so the
    answer still landed, but only after a job decided without it, and the
    reply counted the answer applied rather than deferred.

    The claim is started at each moment, on its own thread, and must wait
    for the answer: the job the answer deletes is still waiting, and the one
    claimed is the replacement.
    """
    import logging
    import threading

    from sqlalchemy import event

    from app.core import revert_lock
    from app.database.models import MediaFile, QueueItem

    waiting = _like_a_real_queue(lib)
    settled = threading.Event()
    lock = _WatchedLock(on_wait=settled)
    monkeypatch.setattr(revert_lock, "CLAIM_LOCK", lock)

    answering, checked, claims, claimers = [], [], [], []

    def claim():
        try:
            claims.append(lib.worker._claim_next())
        finally:
            settled.set()

    def start_a_claim():
        claimer = threading.Thread(target=claim)
        claimers.append(claimer)
        claimer.start()
        # Until the claim is blocked on the lock, or has finished because
        # nothing was holding it.
        assert settled.wait(10), "the claim neither waited nor finished"

    def after_a_statement(conn, cursor, statement, parameters, context, executemany):
        if (threading.get_ident() in answering and not checked
                and _the_running_job_check(statement, parameters)):
            checked.append(statement)
            if moment == "after the running-job check":
                start_a_claim()

    # The answer's first write after its check. That deletes the waiting
    # job's planned actions, not the job itself, and from that statement on
    # the answer holds SQLite's write lock: a claim started any later would
    # wait for SQLite rather than for CLAIM_LOCK.
    def before_a_statement(conn, cursor, statement, parameters, context, executemany):
        if (moment == "before the delete" and threading.get_ident() in answering
                and checked and not claimers
                and statement.lstrip().upper().startswith("DELETE")):
            start_a_claim()

    engine = lib.Session.kw["bind"]
    event.listen(engine, "after_cursor_execute", after_a_statement)
    event.listen(engine, "before_cursor_execute", before_a_statement)
    replies = []

    def answer():
        answering.append(threading.get_ident())
        replies.append(_answer(lib))
    caplog.set_level(logging.INFO)
    try:
        answerer = threading.Thread(target=answer)
        answerer.start()
        answerer.join(30)
        for claimer in claimers:
            claimer.join(30)
    finally:
        event.remove(engine, "after_cursor_execute", after_a_statement)
        event.remove(engine, "before_cursor_execute", before_a_statement)

    assert claimers, "the answer never reached the moment"
    assert replies == [{"applied": 1, "errors": [], "deferred": [], "dry_run": False}]
    with lib.Session() as db:
        movie = db.query(MediaFile).filter(MediaFile.filename == "Movie.mkv").one()
        assert claims != [waiting], "the claim took the job the answer was about to replace"
        assert db.get(QueueItem, waiting) is None, "the answer did not replace the job"
        running = db.query(QueueItem).filter(QueueItem.file_id == movie.id,
                                             QueueItem.status == "processing").all()
        assert [j.id for j in running] == claims, (
            f"claimed {claims}, running for the file {[j.id for j in running]}")
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert lock.waited == [claimers[0].ident], (
        "the claim did not wait for the answer's check and delete")


# ── The answer probing the file ──────────────────────────────────────────────
#
# apply_language probes the file before deciding it again. It did so with
# the delete of the waiting job flushed, so it held SQLite's write lock for as
# long as ffprobe took. It now probes before the delete (scanner.probe_ahead)
# and hands the probe to _process_file.

def _probe_watched(lib, monkeypatch, on_movie):
    """
    Send every ffprobe of Movie.mkv through on_movie(path, probe), where
    probe() runs the real one. Returns the list of paths probed.
    scanner.probe_file is the name probe_ahead and _process_file both call.
    """
    import app.core.scanner as scanner

    real, calls = scanner.probe_file, []

    def probe_file(path, *args, **kwargs):
        calls.append(path)
        if path.endswith("Movie.mkv"):
            return on_movie(path, lambda: real(path, *args, **kwargs))
        return real(path, *args, **kwargs)
    monkeypatch.setattr(scanner, "probe_file", probe_file)
    return calls


def test_other_writes_go_ahead_while_an_answer_probes_the_file(lib, monkeypatch, caplog):
    """
    While the answer probed, nothing else could write. Past the engine's 30 s
    busy timeout the worker's claim, holding CLAIM_LOCK throughout, logged
    "Failed to claim next job" and returned None, and a job finishing
    meanwhile had its result replaced by "Finalisation failed: ... database
    is locked". Measured with the probe held 33 s before this test existed.

    Here the answer's probe of Movie.mkv is held while a claim and another
    job's finish are given five seconds: both land while it is still probing.
    """
    import logging
    import threading

    from app.database.models import MediaFile, QueueItem

    _like_a_real_queue(lib)
    ids = {}
    with lib.Session() as db:
        for name, status, priority in (("Next.mkv", "pending", 1),
                                       ("Running.mkv", "processing", 5)):
            media = MediaFile(path=str(lib.library / name), filename=name,
                              directory=str(lib.library), size=1, mtime=1.0, status="queued")
            db.add(media)
            db.flush()
            job = QueueItem(file_id=media.id, status=status, priority=priority)
            db.add(job)
            db.flush()
            ids[name] = job.id
        db.commit()

    probing, go_on = threading.Event(), threading.Event()

    def held(path, probe):
        if not go_on.is_set():
            probing.set()
            go_on.wait(60)
        return probe()
    _probe_watched(lib, monkeypatch, held)
    caplog.set_level(logging.INFO)

    replies, claims = [], []
    answering = threading.Thread(target=lambda: replies.append(_answer(lib)))
    claiming = threading.Thread(target=lambda: claims.append(lib.worker._claim_next()))
    finishing = threading.Thread(target=lambda: lib.worker._finish_job(
        ids["Running.mkv"], False, None, None, "stopped for the test"))
    try:
        answering.start()
        assert probing.wait(10), "the answer never probed Movie.mkv"
        claiming.start()
        finishing.start()
        claiming.join(5)
        finishing.join(5)
        waited = [what for what, thread in (("the claim", claiming), ("the finish", finishing))
                  if thread.is_alive()]
    finally:
        go_on.set()
        for thread in (answering, claiming, finishing):
            if thread.ident:
                thread.join(60)

    assert waited == [], f"waited for the answer's probe: {waited}"
    assert claims == [ids["Next.mkv"]]
    assert replies == [{"applied": 1, "errors": [], "deferred": [], "dry_run": False}]
    with lib.Session() as db:
        finished = db.get(QueueItem, ids["Running.mkv"])
        assert (finished.status, finished.error_message) == ("failed", "stopped for the test")
        movie = db.query(MediaFile).filter(MediaFile.filename == "Movie.mkv").one()
        assert [j.status for j in db.query(QueueItem).filter(QueueItem.file_id == movie.id)] \
            == ["pending"], "the answer did not queue the file again"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_the_answer_probes_the_file_with_no_write_of_its_own_open(lib, monkeypatch):
    """
    At every probe the answer makes of Movie.mkv, another connection can
    take SQLite's write lock without waiting.
    """
    import sqlite3

    database_path = lib.Session.kw["bind"].url.database
    seen = []

    def check_then_probe(path, probe):
        other = sqlite3.connect(database_path, timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            seen.append("free")
        except sqlite3.OperationalError as exc:
            seen.append(f"held ({exc})")
        finally:
            other.close()
        return probe()
    _probe_watched(lib, monkeypatch, check_then_probe)

    reply = _answer(lib)

    assert reply["applied"] == 1, reply
    assert seen and set(seen) == {"free"}, f"the write lock at each probe: {seen}"


def test_a_file_replaced_after_the_answer_probed_it_is_probed_again(lib, monkeypatch):
    """
    probe_ahead runs before the running-job check, so a job can finish and
    replace the file between the probe and the decision, and deciding from
    that probe would record the tracks of the file that was replaced. The
    probe is used only while the file's size and mtime are what they were.

    Movie.mkv, with two audio tracks, is replaced by a file with three just
    after the answer's first probe: the record ends with three.
    """
    import os

    from app.database.models import MediaFile, Track

    replacement = lib.library.parent / "Replacement.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=300:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=500:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=700:duration=1",
        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-f", "matroska", str(replacement)], check=True)

    def replaced_after(path, probe):
        data = probe()
        if replacement.exists():
            os.replace(replacement, path)
        return data
    calls = _probe_watched(lib, monkeypatch, replaced_after)

    _answer(lib)

    with lib.Session() as db:
        movie = db.query(MediaFile).filter(MediaFile.filename == "Movie.mkv").one()
        audio = db.query(Track).filter(Track.file_id == movie.id,
                                       Track.track_type == "audio").count()
    assert audio == 3, f"the record kept the replaced file's {audio} audio tracks"
    assert calls.count(movie.path) == 2


def test_an_answer_for_a_file_ffprobe_cannot_read_probes_it_once(lib, monkeypatch):
    """
    The probe made ahead fails, and _process_file reports that failure
    rather than probing again: the reply is the one it was, and ffprobe runs
    once.

    The file keeps its waiting job: see
    test_an_answer_for_a_file_that_cannot_be_read_keeps_its_job.
    """
    from app.core.probe import ProbeError
    from app.database.models import MediaFile

    def unreadable(path, probe):
        raise ProbeError("the test's file cannot be read")
    calls = _probe_watched(lib, monkeypatch, unreadable)

    reply = _answer(lib)

    with lib.Session() as db:
        movie = db.query(MediaFile).filter(MediaFile.filename == "Movie.mkv").one()
    assert reply == {"applied": 0, "deferred": [], "dry_run": False, "errors": [
        {"file_id": movie.id, "error": "Could not re-read the file — see the log for details"}]}
    assert calls.count(movie.path) == 1


@pytest.mark.parametrize("unreadable", ["cannot be probed", "cannot be stat'ed"])
def test_an_answer_for_a_file_that_cannot_be_read_keeps_its_job(lib, monkeypatch, unreadable):
    """
    The answer deleted the file's waiting job before finding it could not
    re-read the file, and the next commit made the delete stick: the reply
    said "Could not re-read the file", the job was gone, and a delta scan,
    seeing the file unchanged, queued nothing. Only a full scan did.
    Reproduced both ways before this test existed. Retry keeps a row whose
    file cannot be read for the same reason (test_retry_unreadable_file).

    The job is now kept, and once the file can be read it runs and applies
    the answer: the worker decides a waiting job afresh, from the stored
    answers, when it picks it up.
    """
    import os

    import app.core.scanner as scanner
    from app.core.probe import ProbeError
    from app.database.models import MediaFile, QueueItem

    with lib.Session() as db:
        movie = db.query(MediaFile).one().path
        waiting = db.query(QueueItem).one().id
    real_probe, real_stat = scanner.probe_file, os.stat

    def probe_file(path, *args, **kwargs):
        if path == movie:
            raise ProbeError("the test's file cannot be read")
        return real_probe(path, *args, **kwargs)

    class _OsWithoutMovie:
        """scanner's os, whose stat fails for Movie.mkv and nothing else."""
        def __getattr__(self, name):
            return getattr(os, name)

        @staticmethod
        def stat(path, *args, **kwargs):
            if str(path) == movie:
                raise OSError("the test's file cannot be stat'ed")
            return real_stat(path, *args, **kwargs)

    with monkeypatch.context() as for_the_answer:
        if unreadable == "cannot be probed":
            for_the_answer.setattr(scanner, "probe_file", probe_file)
        else:
            for_the_answer.setattr(scanner, "os", _OsWithoutMovie())
        reply = _answer(lib)

    assert reply["applied"] == 0 and reply["errors"], reply
    with lib.Session() as db:
        assert [(j.id, j.status) for j in db.query(QueueItem)] == [(waiting, "pending")], (
            "the answer removed the file's job")

    assert _run_next(lib) == waiting
    assert _audio_languages(_state(lib).path) == ["jpn", "jpn"], "the kept job ignored the answer"


def test_an_answer_after_a_job_lands_on_the_track_it_was_asked_about(database):
    """
    French, untagged and English audio, with undefined audio left to ask
    about. The job drops French, so the untagged track moves from stream 2
    to 1 and English takes stream 2. The question stayed at stream 2: the
    answer was stored against English and the follow-up job retagged it,
    leaving [und, jpn] where [jpn, eng] was asked for. Reproduced with real
    FFmpeg before scanner.rekey_language_flags existed.

    Japanese is kept as well as English, as in the lib fixture and for the
    same reason: this test is about where the answer lands.
    """
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.audio_language import apply_language
    from app.core import scanner
    from app.database.models import AppSetting, AudioLanguageFlag, MediaFile, QueueItem

    lib, factory, library = database, database.Session, database.library
    video = library / "Movie.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=300:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=500:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=700:duration=1",
        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-metadata:s:a:0", "language=fre", "-metadata:s:a:2", "language=eng",
        "-f", "matroska", str(video)], check=True)

    with factory() as db:
        for key, value in (("fix_undefined_language_audio", "always_ask"),
                           ("keep_audio_languages", ["eng", "jpn"])):
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()
        scanner.scan_library(db, [str(library)], force_probe=True)
        assert [f.stream_index for f in db.query(AudioLanguageFlag)] == [2]
        assert [q.status for q in db.query(QueueItem)] == ["pending"]
    _run_next(lib)
    # MP4 writes "und" for an untagged track, so that is how it reads back.
    assert _audio_languages(_state(lib).path) == ["und", "eng"], "French was not dropped"

    with factory() as db:
        ids = [f.id for f in db.query(AudioLanguageFlag)]
        apply_language(ApplyRequest(flag_ids=ids, target_language="jpn"), db)
    _run_next(lib)

    with factory() as db:
        path = db.query(MediaFile).one().path
    assert _audio_languages(path) == ["jpn", "eng"]


def test_answering_one_of_two_untagged_tracks_tags_the_other_in_the_same_job(database):
    """
    Always Fix on audio, and two untagged audio tracks: neither is the
    file's only one, so both are asked about. One is answered Japanese.
    An answered audio track counts as tagged with its answer, so the other
    is now the file's one untagged track: the job the answer queues writes
    Japanese on the first and Primary Language (English) on the second, the
    second's question goes, and a Re-check finds nothing to do.

    This used to leave the second asked about: the answer was counted as
    an untagged track, as a subtitle's still is (the Fix-rule section of
    test_decision). Once an answered audio track could be dropped by the
    keep list, that count was no longer stable: the job dropping it made
    the other the lone one, and the next scan tagged it in a second job.

    Japanese is kept as well as English, so the answered track stays and
    the file ends with both. Prefer MP4 is off so the only job is the one
    the answer asks for.
    """
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.audio_language import apply_language
    from app.core import scanner
    from app.database.models import AppSetting, AudioLanguageFlag, QueueItem

    factory, library = database.Session, database.library
    video = library / "Movie.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
        "-map", "0:v", "-map", "1:a", "-map", "2:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-f", "matroska", str(video)], check=True)

    def flagged():
        with factory() as db:
            return sorted(f.stream_index for f in db.query(AudioLanguageFlag))

    def pending():
        with factory() as db:
            return db.query(QueueItem).filter(QueueItem.status == "pending").count()

    with factory() as db:
        for key, value in (("fix_undefined_language_audio", "always_fix"),
                           ("prefer_mp4_container", False),
                           ("keep_audio_languages", ["eng", "jpn"])):
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()
        scanner.scan_library(db, [str(library)], force_probe=True)
    assert flagged() == [1, 2]
    assert pending() == 0, "Always Fix tagged one of two untagged tracks"

    with factory() as db:
        first = db.query(AudioLanguageFlag).filter(AudioLanguageFlag.stream_index == 1).one().id
        apply_language(ApplyRequest(flag_ids=[first], target_language="jpn"), db)
    assert pending() == 1, "the answer queued no job"
    _run_next(database)
    assert _audio_languages(video) == ["jpn", "eng"]
    assert flagged() == []

    with factory() as db:
        scanner.scan_library(db, [str(library)], recheck=True)

    assert pending() == 0, "the re-check queued another job"
    assert flagged() == []
    assert _audio_languages(video) == ["jpn", "eng"]


def _answer_stream(lib, stream, language):
    """Answer one audio question, by its stream, as a row of the Review
    page is answered."""
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.audio_language import apply_language
    from app.database.models import AudioLanguageFlag

    with lib.Session() as db:
        flag = db.query(AudioLanguageFlag).filter(AudioLanguageFlag.stream_index == stream).one()
        return apply_language(ApplyRequest(flag_ids=[flag.id], target_language=language), db)


def _set(lib, key, value):
    from app.database.models import AppSetting

    with lib.Session() as db:
        db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()


def _recheck(lib):
    """Re-check Scanned Files: every file decided again from its stored tracks."""
    from app.core import scanner

    with lib.Session() as db:
        scanner.scan_library(db, [str(lib.library)], recheck=True)


def _pending(lib):
    return [j for j in _state(lib).jobs if j[0] == "pending"]


def test_an_answer_outside_the_keep_list_removes_the_track(lib):
    """
    Item 32, as reported: two untagged tracks, Ask for audio, English kept.
    The file is converted to MP4, then the second track is answered English
    and the first German, one at a time. The German track goes in the job
    the second answer queues. It used to be tagged German and kept, and
    Re-process and Re-check Scanned Files kept it too.
    """
    _set(lib, "keep_audio_languages", ["eng"])
    _run_next(lib)                                   # the MP4 conversion

    _answer_stream(lib, 2, "eng")
    _run_next(lib)
    assert _audio_languages(_state(lib).path) == ["und", "eng"]

    _answer_stream(lib, 1, "ger")
    _run_next(lib)
    assert _audio_languages(_state(lib).path) == ["eng"]

    _recheck(lib)
    assert not _pending(lib), "the re-check queued another job"


def test_a_keep_list_changed_after_answering_decides_at_the_next_recheck(lib):
    """
    Both answers given while German is kept: both tracks are tagged and
    kept. German is then taken out of the keep list, and Re-check Scanned
    Files removes the German track. The answer said what the track is; the
    settings at the time decide whether it stays.
    """
    _set(lib, "keep_audio_languages", ["eng", "ger"])
    _run_next(lib)                                   # the MP4 conversion
    _answer_stream(lib, 2, "eng")
    _run_next(lib)
    _answer_stream(lib, 1, "ger")
    _run_next(lib)
    assert _audio_languages(_state(lib).path) == ["ger", "eng"]

    _set(lib, "keep_audio_languages", ["eng"])
    _recheck(lib)
    assert len(_pending(lib)) == 1, "the re-check queued no job"
    _run_next(lib)
    assert _audio_languages(_state(lib).path) == ["eng"]

    _recheck(lib)
    assert not _pending(lib), "the second re-check queued another job"


# ── Item 33 for real: subtitle answers go by the keep list ──────────────────

def _subtitle_languages(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "s",
         "-show_entries", "stream_tags=language", "-of", "json", str(path)],
        capture_output=True, text=True, check=True)
    return [(s.get("tags") or {}).get("language") for s in json.loads(out.stdout)["streams"]]


@pytest.fixture
def subs(database):
    """
    Movie.mkv with English audio and two untagged text subtitles, scanned
    under Ask for subtitles with extraction off and the file kept Matroska:
    nothing to do, and each subtitle a question in Subtitle Language Review.
    """
    from app.core import scanner
    from app.database.models import AppSetting, QueueItem, SubtitleLanguageFlag

    factory, library = database.Session, database.library
    srts = []
    for n in (1, 2):
        srt = library.parent / f"line{n}.srt"
        srt.write_text(f"1\n00:00:00,000 --> 00:00:00,900\nLine {n}\n")
        srts.append(srt)
    video = library / "Movie.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-i", str(srts[0]), "-i", str(srts[1]),
        "-map", "0:v", "-map", "1:a", "-map", "2", "-map", "3",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-c:s", "srt", "-metadata:s:a:0", "language=eng",
        "-f", "matroska", str(video)], check=True)

    with factory() as db:
        for key, value in (("fix_undefined_language", "always_ask"),
                           ("extract_text_subtitles_to_srt", False),
                           ("prefer_mp4_container", False),
                           ("keep_audio_languages", ["eng"]),
                           ("keep_forced_subtitles", False)):
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()
        scanner.scan_library(db, [str(library)], force_probe=True)
        assert [q.status for q in db.query(QueueItem)] == ["skipped"], "the scan queued a job"
        assert db.query(SubtitleLanguageFlag).count() == 2, "no questions to answer"
    assert _subtitle_languages(video) == [None, None]
    return database


def _answer_subtitle(lib, stream, language):
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.subtitle_language import apply_language
    from app.database.models import SubtitleLanguageFlag

    with lib.Session() as db:
        flag = (db.query(SubtitleLanguageFlag)
                .filter(SubtitleLanguageFlag.stream_index == stream).one())
        return apply_language(ApplyRequest(flag_ids=[flag.id], target_language=language), db)


def test_a_subtitle_answer_outside_the_keep_list_removes_the_track(subs):
    """
    Item 33: two untagged subtitles, English kept, answered German and
    English together. The German one is removed in the job that tags the
    English one. It used to be tagged German and kept, and Re-check Scanned
    Files kept it too.
    """
    _set(subs, "keep_subtitle_languages", ["eng"])
    _answer_subtitle(subs, 2, "ger")
    _answer_subtitle(subs, 3, "eng")
    _run_next(subs)
    assert _subtitle_languages(_state(subs).path) == ["eng"]

    _recheck(subs)
    assert not _pending(subs), "the re-check queued another job"


def test_a_keep_list_changed_after_answering_decides_a_subtitle_at_the_next_recheck(subs):
    """
    Both answers given while German is kept: both subtitles are tagged and
    kept. German is then taken out of the keep list, and Re-check Scanned
    Files removes the German subtitle.
    """
    _set(subs, "keep_subtitle_languages", ["eng", "ger"])
    _answer_subtitle(subs, 2, "ger")
    _answer_subtitle(subs, 3, "eng")
    _run_next(subs)
    assert _subtitle_languages(_state(subs).path) == ["ger", "eng"]

    _set(subs, "keep_subtitle_languages", ["eng"])
    _recheck(subs)
    assert len(_pending(subs)) == 1, "the re-check queued no job"
    _run_next(subs)
    assert _subtitle_languages(_state(subs).path) == ["eng"]

    _recheck(subs)
    assert not _pending(subs), "the second re-check queued another job"
