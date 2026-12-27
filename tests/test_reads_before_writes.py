"""
A file is read before anything about it is written, and nothing read about one
file is read under a lock taken for another.

SQLite lets one writer in at a time, and the first write of a transaction
keeps every other out until its commit. _process_file wrote the file's record
and tracks before it decided, and deciding reads the disk: the names beside
the file, an MP4's fast start, an AVI's first video packet (through FFmpeg,
with a 60 s limit) and the file's hard links. In a scan of one AVI whose
packet took 35 s to come, run on the real server, saving a setting waited for
the engine's 30 s busy timeout and failed with "database is locked". On a disk
that answers it hardly shows: over the test library the longest a file kept the
lock was 24 to 34 ms before, and 23 to 27 ms after. A Matroska's chapters
(test_ordered_chapters.py) are read with them since.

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

The decision itself is made after the first write, from the user's answers as
they are by then. Moved out from under the lock with the reads, it used the
answers from before them, and one given while the file was read was undone: on
the real server a review answer lost its job and was asked for again, and a
language confirmed or set was flagged again, in 18 of 18 cases over a full
rescan and a re-check. (On a re-check, and during a probe, that was so before.)

A job's pickup reads the same of its file, after the probe the worker makes, and
decides it again from the answers stored. Those were loaded before the probe:
on the real server a language confirmed as correct in between, audio or
subtitle, was asked about again until a re-check, and an audio language set in
between took a second job. They are read again now as a scan reads them, with
the disk read before the lock.

An answered review reads the same of its file, and was decided and saved from
the review as it stood before that. The Review page has a second Apply, for the
languages, which replaces a file's row in the queue: on the real server, both
pressed for the same 20 films failed with a server error in 3 of 20 times and
left 3 to 14 of the films in review. With the moment held open, a language
confirmed or set in it was asked about again. The review is looked up again
under the lock now, once the disk has been read, and decided and saved there. A
skip takes the lock before it looks.

At the end of a scan, two passes remove the records of files that are gone or
now excluded. Each reads the disk about one record after removing another, so
each removal has a commit of its own (scanner._remove_record). Before, one file
gone and a disk that took 35 s to answer for the next failed the same save.
Nothing is locked while the disk is read there, so the record is compared with
what was read, and its jobs looked at, once the lock is held.

Verified by mutation, 13 applied, 13 killed. The first five ran first against the 91 test
files that name the scanner or a route into it, as they stood, and survived:

  • the file's record written before the reads        → the new file, both kinds
                                                        of scan and the import
  • its tracks written before the reads               → the full rescan
  • a finished dry run cleared before the reads       → both kinds of scan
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

The first three said "before the decision" until that moved back under the lock,
and were aimed at the reads and run again then, with the other ten.

Ordered chapters came later with three of their own, 3 applied, 3 killed,
which the whole suite of 3807 tests survived:

  • read after the writes                             → both kinds of scan
                                                        over a finished dry
                                                        run, and all three
                                                        callers
  • what was read ahead not used                      → all three callers
  • used although the file has changed since          → the changed file

Verified by mutation for the answers, 7 applied, 7 killed, each surviving the
whole suite as it stood (3781 tests) first:

  • the answers not read again                        → every case but the job
                                                        and Ask Again
  • read again just before the lock, not under it     → just before the lock,
                                                        and the finished job
  • the review answers left out                       → the review, just before
                                                        the lock, and the
                                                        replaced file
  • the confirmations left out                        → the language
  • read again though the record has changed          → the finished job
  • a replaced file's answers forgotten before that   → the replaced file
  • a caller's own changes not saved first            → Ask Again

Verified by mutation for the pickup, 10 applied, 10 killed, each surviving the
whole suite as it stood (3962 tests) first, some of them in one run together,
where none can hide another. One case there pinned the old pickup and is left
out of that: test_answered_as_the_job_is_picked_up has taken its place.

  • the answers not read again                        → both kinds of answer,
                                                        and a real job of each
  • read again just before the lock, not under it     → just before the lock,
                                                        and the changed record
  • the confirmations left out                        → the confirmations
  • the answers left out                              → the language, and a
                                                        real job of each kind
  • the names, fast start, packed B-frames or ordered
    chapters read under the lock (four)               → that read's case
  • read again though the record has changed          → the changed record
  • the preview and the Ask again check locking too   → what only shows

One more was already caught here: every caller locking, which undid the answer
that an answered review had not saved yet. It locks too since, and puts its
answer in after.

Verified by mutation for an answered review, 8 applied, 8 killed, each
surviving first the whole suite as it stood (3979 tests, less one that pinned
when the links are counted), in three runs of several together, where none can
hide another:

  • the lock taken after the review is looked at
    again                                           → the language confirmed,
                                                        and the language set
  • the review not looked at again                    → the language set, with
                                                        a newer row, the one
                                                        answered meanwhile, and
                                                        the one that asks
                                                        something else
  • looked at again, but given back as it was         → the one that asks
                                                        something else, whose
                                                        row the session holds
  • a record that has changed not refused             → the replaced file
  • a skip that does not lock                         → the one answered as it
                                                        is skipped, and the
                                                        language set, with a
                                                        newer row
  • the lock kept when an answer or a skip is
    refused (two)                                     → that one's refusal
  • the reply read after the commit                   → what the page is told

Two more, about its hard links, are in test_hard_linked_files.py's record. Three
were already caught: the lock taken before the disk is read, the links counted
under it, and the engine not given the new answers.

Verified by mutation for the two passes, 10 applied, 10 killed. Each ran first
against the five test files that reach _remove_record, as they stood. Six
survived:

  • one commit at the end of each pass                → the lock, both passes
  • the lock kept when a record is left alone         → the running job, both
  • the size not compared                             → the import, by size
  • the date not compared                             → the import, by date
  • the running job looked for before the lock        → the job claimed late
  • an excluded record counted though it was left     → the running job,
                                                        excluded

Four were killed there already. A change since it was read ignored, the path
not compared, and a deleted record counted though it was left are killed by
test_a_job_that_finishes_during_the_cleanup_is_not_removed
(test_scan_library.py), and the running job ignored by
test_a_record_whose_job_is_running_is_left_for_a_later_scan
(test_exclude_scan.py). All but the path are killed here as well.
"""
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import app.core.hard_links as hard_links
from app.api.routes.queue import (ReviewApplyRequest, ReviewFileDecision,
                                  apply_review_decisions)
from app.core import scanner, worker
from app.database.models import (AppSetting, AudioLanguageFlag, Base, MediaFile,
                                 QueueItem, SubtitleLanguageFlag, Track)
from tests.engine_disposal import dispose_after_test
from tests.finished_file import finished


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
    (scanner, "has_ordered_chapters", "Film.mkv"),
    (hard_links, "link_count", "Film.mkv"),
], ids=["the names beside it", "fast start", "packed B-frames", "ordered chapters", "hard links"])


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
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"\0" * 64)
        return str(finished(root / name))

    def scan(**kwargs):
        with Session() as db:
            return scanner.scan_library(db, [str(root)], **kwargs)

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
                           write_lock=write_lock, root=str(root), engine=engine)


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
        "is_packed_divx": (False, True), "has_ordered_chapters": (True, False),
        "link_count": (2, 1)}[reader]
    monkeypatch.setattr(module, reader, lambda *_: before)
    probed = scanner.probe_ahead(path)
    monkeypatch.setattr(module, reader, lambda *_: now)
    decided = []
    real = scanner.analyze_file

    def analyze(file_info, *args, **kwargs):
        decided.append({"_folder_entries": file_info["folder_entries"],
                        "is_faststart_mp4": kwargs["has_faststart"],
                        "is_packed_divx": kwargs["has_untimed_bframes"],
                        "has_ordered_chapters": kwargs["has_ordered_chapters"]})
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


# ── Answers given while a file is read ───────────────────────────────────────

def _track(index, codec_type, codec_name, **tags):
    return {"index": index, "codec_type": codec_type, "codec_name": codec_name,
            "channels": 2, "tags": tags, "disposition": {"default": int(index == 1)}}


# Two image subtitles alike in all an answer is stored by: neither has a title,
# and the language is not part of it.
SUBTITLED = {"format": {"format_name": "matroska,webm", "duration": "60"}, "streams": [
    {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080},
    _track(1, "audio", "aac", language="eng"),
    _track(2, "subtitle", "hdmv_pgs_subtitle", language="eng"),
    _track(3, "subtitle", "hdmv_pgs_subtitle", language="fre")]}
# The first of the two gone, as a job that removes it leaves the file.
ONE_LEFT = {**SUBTITLED, "streams": [*SUBTITLED["streams"][:2],
                                     _track(2, "subtitle", "hdmv_pgs_subtitle", language="fre")]}
UNTAGGED = {**SUBTITLED, "streams": [SUBTITLED["streams"][0], _track(1, "audio", "aac")]}


def _film_of(lib, monkeypatch, probe):
    monkeypatch.setattr(scanner, "probe_file", lambda *_: probe)
    lib.settings(keep_subtitle_languages=["eng", "fre"], fix_undefined_language_audio="always_ask")
    return lib.film("Film.mkv")


def _while_read(monkeypatch, act):
    """Has act run once, at the next read of what is beside a file."""
    real = scanner._folder_entries
    left = [act]

    def entries(path):
        if left:
            left.pop()()
        return real(path)

    monkeypatch.setattr(scanner, "_folder_entries", entries)


def _answers(first="keep", second="remove"):
    return ReviewApplyRequest(
        files=[ReviewFileDecision(file_id=1, answers={2: first, 3: second})])


def _answer_review(lib, first="keep", second="remove"):
    with lib.Session() as db:
        reply = apply_review_decisions(_answers(first, second), db)
    assert not reply["errors"]


def _confirm_language(lib):
    from app.api.routes._language_review import IgnoreRequest
    from app.api.routes.audio_language import ignore_flags
    with lib.Session() as db:
        ignore_flags(IgnoreRequest(file_ids=[1]), db)


def _questions(lib):
    """What the Review page would ask: the reviews' tracks, and the languages."""
    with lib.Session() as db:
        reviews = db.query(QueueItem).filter(QueueItem.status == "manual_review")
        return ([[t["stream_index"] for t in json.loads(i.review_subtitles)] for i in reviews],
                db.query(AudioLanguageFlag).count())


def _removes(lib):
    """The streams the one job waiting would remove."""
    with lib.Session() as db:
        job = db.query(QueueItem).filter(QueueItem.status == "pending").one()
        return [a.stream_index for a in job.planned_actions if a.action_type == "drop_track"]


EITHER_SCAN = pytest.mark.parametrize("kind", ["force_probe", "recheck"])


@EITHER_SCAN
def test_a_review_answered_while_its_file_is_read_stays_answered(lib, monkeypatch, kind):
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    assert _questions(lib) == ([[2, 3]], 0)
    _while_read(monkeypatch, lambda: _answer_review(lib))

    lib.scan(**{kind: True})

    assert _questions(lib) == ([], 0)
    assert _removes(lib) == [3]


@EITHER_SCAN
def test_a_language_confirmed_while_its_file_is_read_stays_confirmed(lib, monkeypatch, kind):
    _film_of(lib, monkeypatch, UNTAGGED)
    lib.scan()
    assert _questions(lib) == ([], 1)
    _while_read(monkeypatch, lambda: _confirm_language(lib))

    lib.scan(**{kind: True})

    assert _questions(lib) == ([], 0)


def test_an_answer_given_just_before_the_lock_counts(lib, monkeypatch):
    """The last moment one can land, after everything has been read."""
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    left = [lambda: _answer_review(lib)]

    @event.listens_for(lib.engine, "before_cursor_execute")
    def answer(_conn, _cursor, statement, *_):
        if statement.startswith("UPDATE") and left:
            left.pop()()

    lib.scan(force_probe=True)

    assert not left
    assert _questions(lib) == ([], 0)
    assert _removes(lib) == [3]


def test_answers_a_finished_job_has_moved_are_not_read_against_the_old_tracks(lib, monkeypatch):
    """Remove the first subtitle, keep the second. The job leaves one, now the
    first of its kind, and moves its Keep there. Read against the tracks from
    before the job, that Keep was the removed one's and the other had none."""
    path = _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    _answer_review(lib, first="remove", second="keep")

    def finish():
        """What worker._finish_job records, by its own means."""
        before, after = (scanner.extract_tracks(p) for p in (SUBTITLED, ONE_LEFT))
        with lib.Session() as db:
            media = db.get(MediaFile, 1)
            media.subtitle_overrides = json.dumps(scanner.rekey_track_answers(
                json.loads(media.subtitle_overrides), before, after, {0: 0, 1: 1, 3: 2}))
            media.size, media.mtime = 48, 99.0
            scanner.replace_track_rows(db, media.id, after)
            db.query(QueueItem).one().status = "success"
            db.commit()

    _while_read(monkeypatch, finish)

    with lib.Session() as db:
        scanner._process_file(db, path, scanner.get_app_settings(db), force_probe=True,
                              dry_run=False, stats=scanner.ScanStats())

    assert _questions(lib) == ([], 0)


def test_an_answer_for_a_file_that_has_been_replaced_is_forgotten(lib, monkeypatch):
    """Sonarr or Radarr put another release at the path, and the question about
    the old one is answered while the new one is read."""
    path = _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    monkeypatch.setattr(scanner, "probe_file", lambda *_: ONE_LEFT)
    with open(path, "ab") as f:
        f.write(b"another release")
    finished(path)
    _while_read(monkeypatch, lambda: _answer_review(lib))

    lib.scan()

    assert _questions(lib) == ([[2]], 0)
    with lib.Session() as db:
        assert db.get(MediaFile, 1).subtitle_overrides is None


def test_ask_again_forgets_with_a_session_that_does_not_autoflush(lib, monkeypatch):
    """It forgets the answers and has the file decided before it saves. Its own
    tests use a session that would save first, as the app's does not."""
    from app.api.routes.queue import ask_again
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    _answer_review(lib)
    with lib.Session() as db:
        ask_again(db.query(QueueItem).one().id, db)

    assert _questions(lib) == ([[2, 3]], 0)
    with lib.Session() as db:
        assert db.get(MediaFile, 1).subtitle_overrides is None


# ── A job's pickup ───────────────────────────────────────────────────────────

def _pick_up(lib, monkeypatch, act=None, moment=None):
    """What the worker has for the next job once it has picked it up, with
    act() done once at this moment of it."""
    left = [act] if act else []

    def once():
        if left:
            left.pop()()

    def probe(path, *_):
        if moment == "as the file is probed":
            once()
        return scanner.probe_file(path)

    monkeypatch.setattr(worker, "SessionLocal", lib.Session)
    monkeypatch.setattr(worker, "probe_file", probe)
    monkeypatch.setattr(worker, "mp4_lost_tags", lambda *_a, **_kw: [])
    monkeypatch.setattr(worker, "bcp47_languages", lambda *_a, **_kw: {})
    job_id = worker._claim_next()
    if moment == "as the names beside it are read":
        _while_read(monkeypatch, once)
    if moment == "just before the lock":
        @event.listens_for(lib.engine, "before_cursor_execute")
        def answer(_conn, _cursor, statement, *_):
            if statement.startswith("UPDATE"):
                once()

    loaded = worker._load_job_data(job_id)

    assert not left
    assert loaded is not None
    return loaded[-1].actions


AT_PICKUP = pytest.mark.parametrize("moment", [
    "as the file is probed", "as the names beside it are read", "just before the lock"])
# Each of the three things a language can be confirmed for: an audio language
# that is not kept, an audio track and a subtitle without one.
UNSURE = {**SUBTITLED, "streams": [
    SUBTITLED["streams"][0], _track(1, "audio", "aac", language="jpn"),
    _track(2, "audio", "aac"), _track(3, "subtitle", "subrip")]}


def _languages_asked(lib):
    with lib.Session() as db:
        return (sorted(f.stream_index for f in db.query(AudioLanguageFlag)),
                [f.stream_index for f in db.query(SubtitleLanguageFlag)])


@READS
def test_a_file_is_read_before_its_job_is_decided(lib, monkeypatch, module, reader, name):
    lib.film(name)
    lib.scan()
    seen = _watch(lib, monkeypatch, module, reader)

    assert _pick_up(lib, monkeypatch)

    assert seen == ["free"]


@AT_PICKUP
def test_languages_confirmed_as_a_job_is_picked_up_stay_confirmed(lib, monkeypatch, moment):
    from app.api.routes import audio_language, subtitle_language
    from app.api.routes._language_review import IgnoreRequest
    _film_of(lib, monkeypatch, UNSURE)
    lib.settings(fix_undefined_language="always_ask", keep_default_audio=True)
    lib.scan()
    assert _languages_asked(lib) == ([1, 2], [3])

    def confirm():
        with lib.Session() as db:
            audio_language.ignore_flags(IgnoreRequest(file_ids=[1]), db)
            subtitle_language.ignore_flags(IgnoreRequest(file_ids=[1]), db)

    _pick_up(lib, monkeypatch, confirm, moment)

    assert _languages_asked(lib) == ([], [])


@AT_PICKUP
def test_a_language_set_as_a_job_is_picked_up_is_that_jobs(lib, monkeypatch, moment):
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.audio_language import apply_language
    _film_of(lib, monkeypatch, UNSURE)
    lib.scan()

    def set_language():
        with lib.Session() as db:
            (flag,) = db.query(AudioLanguageFlag).filter(AudioLanguageFlag.stream_index == 2)
            reply = apply_language(ApplyRequest(flag_ids=[flag.id], target_language="eng"), db)
        assert (reply["deferred"], reply["errors"]) == ([1], [])

    actions = _pick_up(lib, monkeypatch, set_language, moment)

    assert [a.target_language for a in actions if a.stream_index == 2] == ["eng"]
    assert _languages_asked(lib)[0] == []


def test_answers_a_scan_has_forgotten_are_read_with_the_tracks_they_were_for(lib, monkeypatch):
    """A scan during the pickup finds another release at the path, records its
    tracks and forgets the answers. The job's tracks were read before that, and
    without the answers for them it became a review of tracks that had gone."""
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    _answer_review(lib)

    def replaced():
        with lib.Session() as db:
            media = db.get(MediaFile, 1)
            media.size, media.subtitle_overrides = 48, None
            scanner.replace_track_rows(db, 1, scanner.extract_tracks(ONE_LEFT))
            db.commit()

    actions = _pick_up(lib, monkeypatch, replaced, "as the names beside it are read")

    assert [a.stream_index for a in actions if a.action_type == "drop_track"] == [3]


def test_what_only_shows_a_decision_takes_no_lock(lib, monkeypatch):
    """The preview of a review's answers, and the details window, which decides
    the file twice to say whether Ask again would change anything."""
    from app.api.routes.queue import get_queue_item, preview_review_decisions
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    with lib.Session() as db:
        preview = preview_review_decisions(_answers(), db)
        assert preview["outcomes"][0]["will_process"]
        assert lib.write_lock() == "free"
    _answer_review(lib)
    with lib.Session() as db:
        assert get_queue_item(1, db)["file"]["ask_again_changes"]
        assert lib.write_lock() == "free"


# ── A review answered ────────────────────────────────────────────────────────

# In review for its subtitles, and asked about for its audio: a file is in both
# lists of the Review page when the review was raised after the language was
# asked about, as when Image-Based Subtitle Handling is changed.
IN_BOTH = {**SUBTITLED, "streams": [
    SUBTITLED["streams"][0], _track(1, "audio", "aac"), *SUBTITLED["streams"][2:]]}

# SQLite gives the id of a deleted row to the next one if it was the newest.
ROW = pytest.mark.parametrize("newest", [True, False],
                              ids=["the newest row", "with a newer row"])


def _in_both_lists(lib, monkeypatch, newest=True):
    _film_of(lib, monkeypatch, IN_BOTH)
    lib.settings(image_subtitle_handling="always_keep")
    lib.scan()
    lib.settings(image_subtitle_handling="always_ask")
    lib.scan(recheck=True)
    assert _questions(lib) == ([[2, 3]], 1)
    if not newest:
        with lib.Session() as db:
            other = MediaFile(path="/films/Other.mkv", filename="Other.mkv", directory="/films",
                              size=1, mtime=1.0, container="mkv")
            other.queue_items.append(QueueItem(status="success"))
            db.add(other)
            db.commit()


def _set_language(lib):
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.audio_language import apply_language
    with lib.Session() as db:
        flag = db.query(AudioLanguageFlag).one()
        reply = apply_language(ApplyRequest(flag_ids=[flag.id], target_language="eng"), db)
    assert reply["errors"] == []


def _just_before_a_write(lib, act):
    """Has act run once, as the next UPDATE is about to: the last moment
    before a request that has written nothing yet takes the lock."""
    left = [act]

    @event.listens_for(lib.engine, "before_cursor_execute")
    def meanwhile(_conn, _cursor, statement, *_):
        if statement.startswith("UPDATE") and left:
            left.pop()()
    return left


def _job(lib):
    """The film's row in the queue, and what is planned for its tracks."""
    with lib.Session() as db:
        item = db.query(QueueItem).filter(QueueItem.file_id == 1).one()
        return item.status, {(a.action_type, a.stream_index, a.target_language)
                             for a in item.planned_actions if a.stream_index}


@READS
def test_a_file_in_review_is_read_before_its_answer_locks(
        lib, monkeypatch, module, reader, name):
    lib.film(name)
    lib.scan()
    with lib.Session() as db:
        db.query(QueueItem).one().status = "manual_review"
        db.commit()
    seen = _watch(lib, monkeypatch, module, reader)

    with lib.Session() as db:
        reply = apply_review_decisions(ReviewApplyRequest(
            files=[ReviewFileDecision(file_id=1, answers={})]), db)

    assert [o["status"] for o in reply["outcomes"]] == ["pending"]
    assert seen == ["free"]


@pytest.mark.parametrize("moment", ["as the names beside it are read", "just before the lock"])
def test_a_language_confirmed_while_a_review_is_answered_stays_confirmed(
        lib, monkeypatch, moment):
    """The answer leaves nothing to do, so no job puts it right."""
    _in_both_lists(lib, monkeypatch)
    if moment == "just before the lock":
        _just_before_a_write(lib, lambda: _confirm_language(lib))
    else:
        _while_read(monkeypatch, lambda: _confirm_language(lib))

    _answer_review(lib, "keep", "keep")

    assert _questions(lib) == ([], 0)
    assert _job(lib)[0] == "skipped"


@ROW
def test_a_language_set_while_a_review_is_answered_is_carried_out_with_it(
        lib, monkeypatch, newest):
    """It replaces the file's row in the queue. The answer was saved to the row
    from before: gone, that failed the request, and with its id given to the
    new row, that lost the language."""
    _in_both_lists(lib, monkeypatch, newest)
    _while_read(monkeypatch, lambda: _set_language(lib))

    _answer_review(lib, "keep", "remove")

    assert _questions(lib) == ([], 0)
    status, planned = _job(lib)
    assert status == "pending"
    assert {("copy_track", 1, "eng"), ("drop_track", 3, None)} <= planned


def test_a_review_answered_meanwhile_is_not_answered_again(lib, monkeypatch):
    """In another tab, and its job has begun: the second answer put the row back
    to waiting, and the worker could take it again with the first job running."""
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    monkeypatch.setattr(worker, "SessionLocal", lib.Session)

    def answered_and_begun():
        _answer_review(lib, "keep", "remove")
        assert worker._claim_next() is not None

    _while_read(monkeypatch, answered_and_begun)

    with lib.Session() as db:
        reply = apply_review_decisions(_answers("remove", "keep"), db)

    assert reply["outcomes"] == []
    assert "answered or re-scanned already" in reply["errors"][0]["error"]
    status, planned = _job(lib)
    assert status == "processing"
    assert [s for action, s, _ in planned if action == "drop_track"] == [3]


def test_a_file_replaced_while_its_review_is_answered_is_asked_about_again(lib, monkeypatch):
    """A scan finds another release at the path, with the two languages the
    other way round, and asks about the same two streams."""
    path = _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    other = {**SUBTITLED, "streams": [
        *SUBTITLED["streams"][:2], _track(2, "subtitle", "hdmv_pgs_subtitle", language="fre"),
        _track(3, "subtitle", "hdmv_pgs_subtitle", language="eng")]}

    def replaced():
        monkeypatch.setattr(scanner, "probe_file", lambda *_: other)
        with open(path, "ab") as f:
            f.write(b"another release")
        lib.scan()

    _while_read(monkeypatch, replaced)

    with lib.Session() as db:
        reply = apply_review_decisions(_answers("keep", "remove"), db)

    assert "changed since it was shown" in reply["errors"][0]["error"]
    assert _questions(lib) == ([[2, 3]], 0)
    with lib.Session() as db:
        assert db.get(MediaFile, 1).subtitle_overrides is None


def test_a_review_that_asks_something_else_by_now_is_not_answered(lib, monkeypatch):
    """A setting changed and a re-check: the row can be the same one, now
    about a single track."""
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()

    def asked_otherwise():
        lib.settings(keep_subtitle_languages=["eng"])
        lib.scan(recheck=True)
        assert _questions(lib) == ([[2]], 0)

    _while_read(monkeypatch, asked_otherwise)

    with lib.Session() as db:
        (_held,) = db.query(QueueItem).all()    # a row still held is given back as it was
        reply = apply_review_decisions(_answers("keep", "keep"), db)

    assert "changed since it was shown" in reply["errors"][0]["error"]
    assert _questions(lib) == ([[2]], 0)


@ROW
def test_a_review_skipped_as_its_language_is_set_is_skipped(lib, monkeypatch, newest):
    _in_both_lists(lib, monkeypatch, newest)
    left = _just_before_a_write(lib, lambda: _set_language(lib))

    with lib.Session() as db:
        reply = apply_review_decisions(ReviewApplyRequest(skips=[1]), db)

    assert not left
    assert ([o["status"] for o in reply["outcomes"]], reply["errors"]) == (["cancelled"], [])
    assert _job(lib)[0] == "cancelled"


def test_a_review_answered_as_it_is_skipped_stays_answered(lib, monkeypatch):
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()
    _just_before_a_write(lib, lambda: _answer_review(lib))

    with lib.Session() as db:
        reply = apply_review_decisions(ReviewApplyRequest(skips=[1]), db)

    assert "answered or re-scanned already" in reply["errors"][0]["error"]
    assert _job(lib)[0] == "pending"


@pytest.mark.parametrize("refused", [
    ReviewApplyRequest(files=[ReviewFileDecision(file_id=1, answers={2: "keep"})]),
    ReviewApplyRequest(skips=[2]),
], ids=["an answer", "a skip"])
def test_a_refusal_lets_go_of_the_lock(lib, monkeypatch, refused):
    """The next file's disk is read after it."""
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()

    with lib.Session() as db:
        reply = apply_review_decisions(refused, db)

        assert len(reply["errors"]) == 1
        assert lib.write_lock() == "free"


@pytest.mark.parametrize("asked", [_answers("remove", "keep"), ReviewApplyRequest(skips=[1])],
                         ids=["an answer", "a skip"])
def test_what_the_page_is_told_is_read_before_the_lock_is_let_go(lib, monkeypatch, asked):
    """The row can be gone right after: the language Apply replaces it."""
    _film_of(lib, monkeypatch, SUBTITLED)
    lib.scan()

    with lib.Session() as db:
        @event.listens_for(db, "after_commit")
        def row_deleted(_session):
            with lib.Session() as other:
                other.delete(other.query(QueueItem).one())
                other.commit()

        reply = apply_review_decisions(asked, db)

    assert [o["status"] for o in reply["outcomes"]] == ["cancelled" if asked.skips else "pending"]


# ── Records a scan removes ───────────────────────────────────────────────────

def _in_order(lib):
    """The paths as a pass takes them, which is the order they were walked in
    and so not one to rely on."""
    with lib.Session() as db:
        return [seen.path for seen in scanner._file_records(db)]


def _two_deleted(lib):
    """The first two of three films gone."""
    for name in ("A", "B", "C"):
        lib.film(f"{name}/{name}.mkv")
        lib.film(f"{name}/{name}.nfo")   # an empty folder could be a share
    lib.scan()
    gone = _in_order(lib)[:2]
    for path in gone:
        os.unlink(path)
    return gone


def _two_excluded(lib):
    """Two extras scanned before Skip Trailers and Extras was turned on. That
    rule looks at the folders around each."""
    lib.settings(skip_extras=False)
    for name in ("A", "B"):
        lib.film(f"{name}/{name}.mkv")
        lib.film(f"{name}/Extras/Making of.mkv")
    lib.scan()
    lib.settings(skip_extras=True)
    return [path for path in _in_order(lib) if "Extras" in path]


EITHER_PASS = pytest.mark.parametrize("two_to_remove", [_two_deleted, _two_excluded],
                                      ids=["deleted", "excluded"])


def _watch_disk(lib, monkeypatch):
    """The write lock's state each time the library is looked at, with
    "decided" at each record a pass has finished with."""
    seen = []

    def watch(module, name):
        real = getattr(module, name)

        def look(path, *args):
            if str(path).startswith(lib.root):
                seen.append(lib.write_lock())
            return real(path, *args)

        monkeypatch.setattr(module, name, look)

    watch(os.path, "exists")
    watch(os, "listdir")
    watch(os, "scandir")
    real = scanner._remove_record

    def remove(*args):
        try:
            return real(*args)
        finally:
            seen.append("decided")

    monkeypatch.setattr(scanner, "_remove_record", remove)
    return seen


def _paths(lib):
    with lib.Session() as db:
        return {m.path for m in db.query(MediaFile)}


@EITHER_PASS
def test_no_disk_is_read_under_the_lock_of_a_removal(lib, monkeypatch, two_to_remove):
    first, second = two_to_remove(lib)
    seen = _watch_disk(lib, monkeypatch)

    assert lib.scan().removed == 2

    assert not {first, second} & _paths(lib)
    assert "held" not in seen
    assert "free" in seen[seen.index("decided"):], "nothing was read after the first removal"


@EITHER_PASS
def test_a_record_left_for_its_running_job_keeps_no_lock_and_is_not_counted(
        lib, monkeypatch, two_to_remove):
    first, second = two_to_remove(lib)
    with lib.Session() as db:
        media = db.query(MediaFile).filter(MediaFile.path == first).one()
        db.query(QueueItem).filter(QueueItem.file_id == media.id).one().status = "processing"
        db.commit()
    seen = _watch_disk(lib, monkeypatch)

    assert lib.scan().removed == 1

    assert _paths(lib) & {first, second} == {first}
    assert "held" not in seen
    assert "free" in seen[seen.index("decided"):], "nothing was read after the first record"


@pytest.mark.parametrize("changed", [{"size": 65}, {"mtime": 99.0}], ids=["size", "date"])
def test_a_file_imported_while_the_disk_is_read_about_it_keeps_its_record(
        lib, monkeypatch, changed):
    """An upgrade under the same name: the old file is gone when it is looked
    for, and the new one is recorded before the old one's record is removed."""
    imported, _other = _two_deleted(lib)
    real = scanner._deletion_is_shown

    def shown(path, *args):
        answer = real(path, *args)
        if path == imported:
            lib.film(os.path.relpath(path, lib.root))
            with lib.Session() as db:
                db.query(MediaFile).filter(MediaFile.path == path).update(changed)
                db.commit()
        return answer

    monkeypatch.setattr(scanner, "_deletion_is_shown", shown)

    assert lib.scan().removed == 1
    assert imported in _paths(lib)


def test_a_job_claimed_just_before_the_lock_is_seen(lib):
    """The worker can claim the file's job at any moment until the lock is
    taken, so it is looked for after that."""
    path, _other = _two_deleted(lib)
    claimed = []

    @event.listens_for(lib.engine, "before_cursor_execute")
    def claim(_conn, _cursor, statement, *_):
        if statement.startswith(("UPDATE", "DELETE")) and not claimed:
            claimed.append(statement)
            with lib.Session() as db:
                media = db.query(MediaFile).filter(MediaFile.path == path).one()
                db.query(QueueItem).filter(QueueItem.file_id == media.id).one().status = "processing"
                db.commit()

    with lib.Session() as db:
        assert scanner.cleanup_deleted_files(db, [lib.root]) == 1

    assert claimed and path in _paths(lib)
