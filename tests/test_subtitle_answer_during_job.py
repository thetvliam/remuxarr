"""
A subtitle's language answered while the job that extracts it runs.

The job had already decided, and named the subtitle's file "und". The answer
was stored and its question deleted, and the end of the job then dropped the
answer, as it does those of every track that has left the file. The file kept
its "und", nothing asked about it, and no scan of any kind brought it back,
while the Review page had said "applied once its job finishes". One Apply for
24 films while the queue ran left "und" on 11 of 180 subtitles over three runs
of the real app, eight of them with no question.

The end of the job now carries out what was answered while it ran
(core/answered_subtitles.py), and an answer keeps its hands off the files of a
job that is waiting or running. The tests run the real worker, scanner and
FFmpeg, with the answer given at a moment of the job that is held for it.
test_language_answer_during_job.py has the answers for tracks that stay in the
file.

Verified by mutation, 31 applied, 31 killed, four of them by the tests that
came with these in test_language_answers_together.py. All 31 survived the
suite as it stood (3935 tests) on the code they change: 11 were run against
it, in three groups in which none can hide another. For the rest a whole run
wrote down each time their lines had anything to act on. That was never, but
for one test of a file at a subtitle's name, which the four about that leave
passing.

At the end of the job:

  • nothing carried out                    → every test of an answer during it
  • the subtitles asked about left out of
    the job's record                       → the same
  • the answers not read again after the
    probe                                  → the finished file is probed
  • read again without the write lock      → waits while it is recorded
  • looked for after they are dropped      → every test of an answer during it
  • every subtitle extracted counted,
    asked about or not                     → the answer the job already used
  • the questions not moved when an
    answered one is all there is           → cannot be renamed, and Dry Run
  • nothing looked for, or the answers not
    read again, when the finished file
    cannot be probed (two)                 → cannot be probed

The subtitle's file, and its question:

  • Keep Subtitle Languages, or Existing
    Subtitle Files, ignored (two)          → answered during the job
  • carried out under Dry Run              → Dry Run switched on meanwhile
  • the rest given up when one has gone    → the one whose file has gone
  • the question not put back, or left
    once it is settled (two)               → every test of an answer during it
  • deleted though its file could not be
    renamed                                → cannot be renamed

The answer:

  • whatever has the name renamed, or only
    a running job, a waiting one, or one
    in review missed (four)                → leaves a running job's files, and
                                             your own file, alone
  • refused at a conversion's last moment  → the finished MP4 is probed
  • the file looked for under the name it
    had, or compared with the record from
    before the job (two)                   → a conversion ends meanwhile
  • no look for a job that ended while the
    questions were read, or only after a
    question about no track is refused
    (two)                                  → the job ends meanwhile
  • an answer whose question has gone
    counted twice                          → the same
  • its turn started again with the record
    as it was                              → never ends: the run's time limit

One more was already caught by test_language_review_isolation.py: a question
left where its track was, its file never renamed.
"""
import asyncio
import json
import os
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available",
)

FILM = "Movie.mkv"


class _WS:
    async def broadcast_json(self, *args, **kwargs):
        pass


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """
    An empty library, and a database in WAL mode with sessions that do not
    flush by themselves, both as the app has them: whether an answer waits for
    the end of a job depends on the first, and a missing flush shows only with
    the second. Untagged tracks are asked about, English and Japanese are
    kept, revert points are on, and a Matroska stays one.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.core.worker as worker
    import app.database.session as session_module
    from app.config import settings as app_settings
    from app.database.models import Base
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(create_engine(
        f"sqlite:///{tmp_path / 'remuxarr.db'}",
        connect_args={"check_same_thread": False, "timeout": 30}))
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode=WAL").scalar() == "wal"
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(tmp_path / "tmp"))
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(tmp_path / "recycle"))
    (tmp_path / "recycle").mkdir()
    (tmp_path / "library").mkdir()
    case = SimpleNamespace(Session=factory, worker=worker, library=tmp_path / "library")
    _set(case, dry_run_mode=False, revert_enabled=True, prefer_mp4_container=False,
         fix_undefined_language="always_ask", fix_undefined_language_audio="always_ask",
         keep_audio_languages=["eng", "jpn"], keep_subtitle_languages=["eng"],
         keep_forced_subtitles=False)
    return case


def _set(lib, **settings):
    from app.database.models import AppSetting

    with lib.Session() as db:
        for key, value in settings.items():
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()


def _queue(lib, audio=("eng",), subtitles=(None, None), name=FILM, subtitles_first=False):
    """
    A film with these audio and subtitle tracks, each a language or None for
    an untagged one, scanned and its job queued. The audio comes first unless
    told otherwise. The subtitles' texts are "Line 1" and up, in order.
    """
    from app.core import scanner
    from app.database.models import QueueItem

    inputs, sound, text, tags = [], [], [], []
    for n, language in enumerate(audio):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={300 + 200 * n}:duration=1"]
        sound += ["-map", f"{n + 1}:a"]
        tags += [f"-metadata:s:a:{n}", f"language={language}"] if language else []
    for n, language in enumerate(subtitles):
        srt = lib.library.parent / f"{n + 1}.srt"
        srt.write_text(f"1\n00:00:00,000 --> 00:00:00,900\nLine {n + 1}\n")
        inputs += ["-i", str(srt)]
        text += ["-map", f"{len(audio) + n + 1}:s"]
        tags += [f"-metadata:s:s:{n}", f"language={language}"] if language else []
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1", *inputs,
        "-map", "0:v", *(text + sound if subtitles_first else sound + text),
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-c:s", "srt", *tags,
        *(["-disposition:s", "0"] if subtitles else []),
        "-f", "matroska", str(lib.library / name)], check=True)
    with lib.Session() as db:
        scanner.scan_library(db, [str(lib.library)], force_probe=True)
        assert [q.status for q in db.query(QueueItem)] == ["pending"]


def _asked(lib):
    """The subtitle questions there are: (stream, name of its file)."""
    from app.database.models import SubtitleLanguageFlag

    with lib.Session() as db:
        return [(f.stream_index, os.path.basename(f.extracted_path or ""))
                for f in db.query(SubtitleLanguageFlag).order_by(SubtitleLanguageFlag.id)]


def _answer(lib, *languages):
    """Apply on the Review page, with a language for each subtitle question."""
    from app.api.routes._language_review import answer_for, apply_answers
    from app.api.routes.subtitle_language import SUBTITLE_LANGUAGE_REVIEW
    from app.database.models import SubtitleLanguageFlag

    with lib.Session() as db:
        flags = db.query(SubtitleLanguageFlag).order_by(SubtitleLanguageFlag.id).all()
        assert len(flags) == len(languages)
        return apply_answers(db, [
            answer_for(db, SUBTITLE_LANGUAGE_REVIEW, flag.id, language)
            for flag, language in zip(flags, languages)])


def _run(lib):
    """The next job, through the worker's own wrapper."""
    async def go():
        job_id = lib.worker._claim_next()
        assert job_id is not None, "nothing to claim"
        await lib.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
    asyncio.run(go())


def _jobs(lib):
    from app.database.models import QueueItem

    with lib.Session() as db:
        return [q.status for q in db.query(QueueItem).order_by(QueueItem.id)]


def _beside(lib):
    """{name: text} of the subtitle files beside the film."""
    return {p.name: p.read_text().split("\n")[2] for p in lib.library.glob("*.srt")}


def _taken_away_by_a_revert(lib):
    """The files the film's revert point has as its job's own."""
    from app.database.models import RevertPoint

    with lib.Session() as db:
        (point,) = db.query(RevertPoint).all()
        return sorted(os.path.basename(entry["path"])
                      for entry in json.loads(point.manifest)["created_files"])


def _videos(lib):
    """Which files the film is, to see that a job has put its own in place."""
    return {p.name: p.stat().st_ino for p in lib.library.glob("*.m*")}


def _during(lib, monkeypatch, moment, act):
    """Have act() done once, at this moment of the next job. The list
    returned gets what it returned."""
    worker, done, before = lib.worker, [], _videos(lib)

    def once():
        if not done:
            done.append(act())

    if moment == "while it runs":
        load = worker._load_job_data
        monkeypatch.setattr(worker, "_load_job_data",
                            lambda job_id: (load(job_id), once())[0])
        return done
    probe = worker.probe_file

    def probe_file(path, *args, **kwargs):
        # The worker probes a film as it picks its job up, with the film's
        # record read once already, and again once its own file is in place.
        if moment == "as it is picked up" or _videos(lib) != before:
            once()
        return probe(path, *args, **kwargs)
    monkeypatch.setattr(worker, "probe_file", probe_file)
    return done


# ── The end of the job carries the answer out ────────────────────────────────
#
# Two untagged subtitles, answered English, which is kept, and German, which is
# not, and a third that is tagged English. Under Embedded first the answered
# one takes the name the tagged one had. A revert point keeps the removed
# file's entry, as a revert passes over one that has gone.

THREE = (None, None, "eng")


def _settled(lib):
    assert _jobs(lib)[0] == "success"
    assert _beside(lib) == {"Movie.en.srt": "Line 1", "Movie.2.en.srt": "Line 3"}
    assert _asked(lib) == []
    assert _taken_away_by_a_revert(lib) == [
        "Movie.2.en.srt", "Movie.2.und.srt", "Movie.en.srt"]


def test_answered_after_the_job(lib):
    """What the tests below are to come out as."""
    _set(lib, existing_srt_handling="embedded_first")
    _queue(lib, subtitles=THREE)
    _run(lib)
    _answer(lib, "eng", "ger")
    _settled(lib)


@pytest.mark.parametrize("moment, mp4", [
    ("while it runs", False),
    ("as the finished file is probed", False),
    # The conversion has removed the MKV by then, and the film is still
    # recorded under that name.
    ("as the finished file is probed", True),
])
def test_answered_during_the_job(lib, monkeypatch, moment, mp4):
    _set(lib, existing_srt_handling="embedded_first", prefer_mp4_container=mp4)
    _queue(lib, subtitles=THREE)
    replies = _during(lib, monkeypatch, moment, lambda: _answer(lib, "eng", "ger"))
    _run(lib)
    assert [(r["deferred"], r["errors"]) for r in replies] == [([1], [])]
    _settled(lib)


def test_answered_as_the_job_is_picked_up(lib, monkeypatch):
    """The job reads the answers after its probe of the film, so it uses these
    itself: the German one is never extracted, and a revert has no file of its
    to take away."""
    _set(lib, existing_srt_handling="embedded_first")
    _queue(lib, subtitles=THREE)
    replies = _during(lib, monkeypatch, "as it is picked up", lambda: _answer(lib, "eng", "ger"))
    _run(lib)
    assert [(r["deferred"], r["errors"]) for r in replies] == [([1], [])]
    assert _jobs(lib)[0] == "success"
    assert _beside(lib) == {"Movie.en.srt": "Line 1", "Movie.2.en.srt": "Line 3"}
    assert _asked(lib) == []
    assert _taken_away_by_a_revert(lib) == ["Movie.2.en.srt", "Movie.en.srt"]


def test_answered_during_a_job_that_a_crash_cut_off(lib, monkeypatch):
    """Between putting its files in place and being recorded. The start that
    follows finishes the job (test_crash_after_swap.py), answers included."""
    import app.core.ffmpeg as ffmpeg

    class Crash(BaseException):
        """Stands in for the process dying: nothing catches it."""

    _set(lib, existing_srt_handling="embedded_first")
    _queue(lib, subtitles=THREE)
    replies = _during(lib, monkeypatch, "while it runs", lambda: _answer(lib, "eng", "ger"))
    real = ffmpeg.run_staged_subprocess

    async def then_crash(*args, **kwargs):
        await real(*args, **kwargs)
        raise Crash()

    async def go():
        with pytest.raises(Crash):
            await lib.worker._run_job(lib.worker._claim_next(), _WS(),
                                      asyncio.get_running_loop())
    with monkeypatch.context() as crash:
        crash.setattr(ffmpeg, "run_staged_subprocess", then_crash)
        asyncio.run(go())
    assert len(replies) == 1
    assert _jobs(lib) == ["processing"]
    with lib.Session() as db:
        lib.worker.recover_interrupted_jobs(db)
    _settled(lib)


def test_an_answer_the_job_already_used_is_not_carried_out_again(lib):
    """Given before the job, so its file has the right name from the start.
    An "und" in the film's own name is not the subtitle's language."""
    _queue(lib, subtitles=(None,), name="Sturm.und.Drang.mkv")
    _answer(lib, "eng")
    _run(lib)
    assert _beside(lib) == {"Sturm.und.Drang.en.srt": "Line 1"}
    assert _asked(lib) == []


def test_one_that_cannot_be_renamed_is_asked_about_again(lib, monkeypatch):
    """At a negative position, as every question about an extracted subtitle,
    so that it claims no track of the file (rekey_language_flags)."""
    _queue(lib, subtitles=(None,))
    replies = _during(lib, monkeypatch, "while it runs", lambda: _answer(lib, "eng"))
    rename = os.rename

    def refuse(src, dst, **kwargs):
        if str(src).endswith("Movie.und.srt"):
            raise OSError("read-only file system")
        return rename(src, dst, **kwargs)
    with monkeypatch.context() as broken:
        broken.setattr(os, "rename", refuse)
        _run(lib)
    assert len(replies) == 1
    assert _jobs(lib)[0] == "success", "the job failed for a name"
    assert _beside(lib) == {"Movie.und.srt": "Line 1"}
    assert _asked(lib) == [(-1, "Movie.und.srt")]

    _answer(lib, "eng")
    assert _beside(lib) == {"Movie.en.srt": "Line 1"}
    assert _asked(lib) == []


def test_one_whose_file_has_gone_is_passed_over(lib, monkeypatch, caplog):
    """Taken away by someone before the job was recorded. The other one still
    gets its answer."""
    import logging

    _queue(lib)

    def answered_and_one_deleted():
        _answer(lib, "eng", "ger")
        (lib.library / "Movie.und.srt").unlink(missing_ok=True)
    done = _during(lib, monkeypatch, "as the finished file is probed",
                   answered_and_one_deleted)
    _run(lib)
    assert len(done) == 1
    assert _beside(lib) == {}
    assert _asked(lib) == []
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def _probe_after_it_fails(lib, monkeypatch, meanwhile=lambda: None):
    """The next job's finished file cannot be read by ffprobe the first time.
    meanwhile() is done as it fails."""
    from app.core.probe import ProbeError

    probe, before, failed = lib.worker.probe_file, _videos(lib), []

    def probe_file(path, *args, **kwargs):
        if _videos(lib) != before and not failed:
            failed.append(path)
            meanwhile()
            raise ProbeError("the disk did not answer")
        return probe(path, *args, **kwargs)
    monkeypatch.setattr(lib.worker, "probe_file", probe_file)
    return failed


@pytest.mark.parametrize("moment", ["while it runs", "as the finished file is probed"])
def test_a_finished_file_that_cannot_be_probed(lib, monkeypatch, moment):
    """The answers for its tracks are forgotten then, and asked for again when
    it can be read. One for a subtitle beside it never would be."""
    _queue(lib, subtitles=(None,))
    if moment == "while it runs":
        _during(lib, monkeypatch, moment, lambda: _answer(lib, "eng"))
        failed = _probe_after_it_fails(lib, monkeypatch)
    else:
        failed = _probe_after_it_fails(lib, monkeypatch, lambda: _answer(lib, "eng"))
    _run(lib)
    assert failed and _jobs(lib)[0] == "success"
    assert _beside(lib) == {"Movie.en.srt": "Line 1"}
    assert _asked(lib) == []


def test_dry_run_switched_on_meanwhile(lib, monkeypatch):
    """The job goes on, and its subtitle's file is then left as it is. The
    answer is not lost with it: it is asked for again."""
    _queue(lib, subtitles=(None,))

    def answered_then_switched():
        _answer(lib, "eng")
        _set(lib, dry_run_mode=True)
    done = _during(lib, monkeypatch, "while it runs", answered_then_switched)
    _run(lib)
    assert len(done) == 1
    assert _jobs(lib)[0] == "success"
    assert _beside(lib) == {"Movie.und.srt": "Line 1"}
    assert _asked(lib) == [(-1, "Movie.und.srt")]


# ── An answer and the files of a job that has not ended ──────────────────────

@pytest.mark.parametrize("ending", ["success", "failed"])
def test_an_answer_leaves_a_running_jobs_files_to_it(lib, monkeypatch, ending):
    """
    A film without sound: extracting its subtitle is all there is to do, and
    a job like that writes the subtitles first and the video after. Answered
    in between, the file was renamed at once. The job then did not find it to
    take it away when it failed, and neither did a revert, so it was left
    beside a film that still held the subtitle, and a retry wrote it again.
    """
    _queue(lib, audio=(), subtitles=(None,))
    real, replies = lib.worker.execute_ffmpeg, []

    async def answered_first(*args, **kwargs):
        assert _beside(lib) == {"Movie.und.srt": "Line 1"}, "not written first"
        replies.append(_answer(lib, "eng"))
        if ending == "failed":
            return SimpleNamespace(success=False, output_path=None, output_size=None,
                                   error="stopped for the test")
        return await real(*args, **kwargs)
    monkeypatch.setattr(lib.worker, "execute_ffmpeg", answered_first)
    _run(lib)
    assert len(replies) == 1
    assert _jobs(lib)[0] == ending
    if ending == "failed":
        assert _beside(lib) == {}
    else:
        assert _beside(lib) == {"Movie.en.srt": "Line 1"}
        assert _taken_away_by_a_revert(lib) == ["Movie.en.srt"]


@pytest.mark.parametrize("mode, waiting", [
    ("embedded_first", "pending"), ("replace", "pending"), ("replace", "manual_review")])
def test_an_answer_before_the_job_leaves_your_own_file_alone(lib, mode, waiting):
    """
    The job is to take the name of a file of the user's, and its question
    records that name. The answer renamed the file there, so the user's own
    subtitle said English.
    """
    from app.database.models import QueueItem

    (lib.library / "Movie.und.srt").write_text(
        "1\n00:00:00,000 --> 00:00:00,900\nMine\n")
    _set(lib, existing_srt_handling=mode)
    _queue(lib, subtitles=(None,))
    with lib.Session() as db:
        db.query(QueueItem).update({"status": waiting})
        db.commit()
    assert _asked(lib) == [(2, "Movie.und.srt")]
    _answer(lib, "eng")
    assert _beside(lib) == {"Movie.und.srt": "Mine"}
    _run(lib)
    assert _beside(lib) == {"Movie.en.srt": "Line 1", "Movie.und.srt": "Mine"}


def test_a_question_left_where_its_track_was_still_has_its_file(lib, monkeypatch):
    """
    The subtitle comes before the audio here, and the probe after the job
    fails, so its question stays at stream 1, where the audio is now. With no
    job waiting or running, the file is the question's own.
    """
    _queue(lib, subtitles=(None,), subtitles_first=True)
    failed = _probe_after_it_fails(lib, monkeypatch)
    _run(lib)
    assert failed and _asked(lib) == [(1, "Movie.und.srt")]
    _answer(lib, "eng")
    assert _beside(lib) == {"Movie.en.srt": "Line 1"}
    assert _asked(lib) == []


# ── An answer and the end of the job at the same time ────────────────────────

def _on_a_thread(act):
    """Start act() on a thread. Returns the thread and the list its result
    goes into."""
    results = []
    thread = threading.Thread(target=lambda: results.append(act()))
    thread.start()
    return thread, results


def _ending_at(lib, monkeypatch, step, act):
    """
    Run the next job up to the probe of its finished file, then act(), in
    which the first call of this step of an answer (a name in _language_review)
    lets the job end before it goes on. Returns what act() returned.
    """
    import app.api.routes._language_review as lr

    worker, before = lib.worker, _videos(lib)
    finished, go_on = threading.Event(), threading.Event()
    probe, real = worker.probe_file, getattr(lr, step)

    def probe_file(path, *args, **kwargs):
        if _videos(lib) != before and not finished.is_set():
            finished.set()
            assert go_on.wait(60)
        return probe(path, *args, **kwargs)
    monkeypatch.setattr(worker, "probe_file", probe_file)

    def once_it_has_ended(*args, **kwargs):
        if not go_on.is_set():
            go_on.set()
            job.join(60)
            assert _jobs(lib)[0] == "success"
        return real(*args, **kwargs)
    monkeypatch.setattr(lr, step, once_it_has_ended)

    job, _ = _on_a_thread(lambda: _run(lib))
    try:
        assert finished.wait(60), "the job never finished its file"
        return act()
    finally:
        go_on.set()
        job.join(60)


def test_an_answer_waits_while_the_end_of_the_job_is_recorded(lib, monkeypatch):
    """
    The end of the job has read the answers and has yet to write them to
    where their tracks now are. One stored in between was lost. A moment later
    it had deleted a question the job was about to move, and the job was
    recorded as failed after it had replaced its file. It now waits, and finds
    the job over.
    """
    _set(lib, existing_srt_handling="embedded_first")
    _queue(lib, subtitles=THREE)
    real, started = lib.worker.job_stream_mapping, []

    def answered_here(*args):
        started.append(_on_a_thread(lambda: _answer(lib, "eng", "ger")))
        started[0][0].join(1)
        assert started[0][0].is_alive(), "the answer was stored in between"
        return real(*args)
    monkeypatch.setattr(lib.worker, "job_stream_mapping", answered_here)
    _run(lib)
    ((thread, replies),) = started
    thread.join(60)
    assert [(r["applied"], r["errors"]) for r in replies] == [(1, [])]
    _settled(lib)


@pytest.mark.parametrize("step, stream", [
    ("row_stamp", 4),                 # its question read, its tracks not yet
    ("descriptors_by_stream", 3),     # both read, and nothing stored
    ("probe_ahead", 3),               # stored, and about to look at the file
])
def test_the_job_ends_while_an_answer_is_given(lib, monkeypatch, step, stream):
    """
    English, German and two untagged tracks. The job drops German, so the
    tracks after it move up one, and one of the untagged ones is answered as
    the job ends. Stored for the tracks from before the job, the answer for
    the first of them went to the other one, and the next job tagged that
    Japanese. A question about a track that had moved was refused as being
    about none. In the same request, an answer whose question has gone, to be
    counted once.
    """
    from app.api.routes._language_review import Answer, answer_for, apply_answers
    from app.api.routes.audio_language import AUDIO_LANGUAGE_REVIEW
    from app.database.models import AudioLanguageFlag, PlannedAction

    _queue(lib, audio=("eng", "ger", None, None), subtitles=())
    with lib.Session() as db:
        flag = (db.query(AudioLanguageFlag)
                  .filter(AudioLanguageFlag.stream_index == stream).one())
        answers = [answer_for(db, AUDIO_LANGUAGE_REVIEW, flag.id, "jpn"),
                   Answer(AUDIO_LANGUAGE_REVIEW, 9999, flag.file_id, None, "jpn")]

    def apply():
        with lib.Session() as db:
            return apply_answers(db, answers)
    reply = _ending_at(lib, monkeypatch, step, apply)
    assert (reply["applied"], reply["errors"], reply["gone"]) == (1, [], 1)
    assert _jobs(lib) == ["success", "pending"]
    answered, other = stream - 1, {3: 3, 4: 2}[stream]
    with lib.Session() as db:
        assert [f.stream_index for f in db.query(AudioLanguageFlag)] == [other]
        assert [(a.stream_index, a.target_language) for a in
                db.query(PlannedAction).filter(PlannedAction.target_language.isnot(None))
                ] == [(answered, "jpn")]


def test_a_conversion_ends_while_an_answer_is_given(lib, monkeypatch):
    """The answer has been stored, and the film has another name when it comes
    to look at it again. The reply said that it could not be read."""
    _set(lib, prefer_mp4_container=True)
    _queue(lib, subtitles=(None,))
    reply = _ending_at(lib, monkeypatch, "probe_ahead", lambda: _answer(lib, "eng"))
    assert (reply["applied"], reply["errors"]) == (1, [])
    assert _beside(lib) == {"Movie.en.srt": "Line 1"}
    assert _asked(lib) == []
