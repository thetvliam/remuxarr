"""
worker.py — _load_job_data, the pre-execution re-decision gate.

Between a file being queued and the worker picking it up, the settings
that produced the queued plan can change: a threshold moves, an override
lands, a language gets corrected. _load_job_data is where that is caught.
It re-runs analyze_file against the current settings and then applies
whichever of three outcomes comes back — gate the job for manual review,
mark it skipped, or refresh the stored plan and hand execution the data it
needs. All 90 statements of its body were uncovered.

The two no-op outcomes are the interesting half, because both were once
unhandled: any decision was returned for execution unconditionally, so an
item that had become a no-op executed a decision carrying
target_container=None and failed with "Unsupported output container None"
instead of being marked skipped, and an item that had become
manual-review executed as though a human had already approved it. Neither
outcome produces an exception, so nothing here fails loudly if the gate
goes: the job runs, and the review it was supposed to wait for never
happens.

Three existing tests — in test_revert_capture.py and
test_source_file_preservation.py — monkeypatch _load_job_data out entirely
and hand _run_job a fixed tuple. That is right for what they test, and it
means the real function had no coverage from them at all.

analyze_file is faked here rather than driven for real. What is under test
is what the caller does with a decision, and the decision engine has its
own suite; the tests that matter for the seam assert what analyze_file was
*called with*, since a fake that this file supplies cannot otherwise see
the caller stop passing something down.

Confirmed unprotected before this file was written: twelve mutations
applied to _load_job_data, each run against the whole 1257-test suite, all
twelve survived. Dropping the on-disk existence check; recording a missing
file as a success; leaving the media row un-gated on manual review;
serialising flagged subtitles unconditionally; hoisting the language-flag
upsert above the manual-review return, which is the documented hazard the
current ordering exists to avoid; removing the skip gate; skipping without
a completion timestamp; leaving stale PlannedActions in place; writing
every action at position zero; dropping target_language; crossing the
audio and subtitle language overrides on the way into the decision engine;
and probing faststart for every container rather than only mp4. All
twelve are killed by the tests below — no survivors, and none recorded as
equivalent.

A file gone by pickup is no longer always a failure. With its folder still
there it is cancelled, through the same helper a job whose file changes
mid-run uses; with the folder gone too, or the file directly in a scan path,
it still fails, because that is what an unmounted library looks like. The
test that pinned the old failure was rewritten for this, so the baseline for
these five mutations was the rest of the suite with that one test
deselected (1749 tests): always failing, always cancelling, ignoring scan
paths, not calling the cancel helper, and the old message for the failure.
All five survived it; all five are killed here, the first, second and
fourth also by test_source_changed_mid_job.py, which runs the real worker.
17 applied, 17 killed.

Dry Run switched on after a job was queued now makes it a preview at
pickup, one way only. Four more mutations, against the suite before the
three tests at the end (1973 tests): ignoring the setting, returning the
preview without saving it on the row, following the setting both ways,
and the comparison inverted. The first three survived it and are killed
here, the second only by the check on the row. The inverted one was already
killed by test_clean_shutdown.py, since it turns every real job into a
preview, and is not claimed here. 21 applied, 21 killed.

The exclude settings applied at pickup to a job queued before they matched.
Five more mutations, each against the whole 2056-test suite before the five
tests at the end, all five survived: no check at all; the rules built
without Always Include; the job cancelled rather than skipped; the record's
size and mtime left as they were; and the check moved ahead of the on-disk
checks. All five are killed here, each by its own test. 26 applied, 26
killed.

The file's other skipped and review rows cleared when pickup turns its job
into one. Four more mutations, each against the whole 2272-test suite
before the three tests at the end, all four survived: no clearing on the
skip, on the review, or on the exclusion, and clearing skipped rows alone.
The first three are killed each by its own test, the fourth by all three.
30 applied, 30 killed.

A newly found file's job skipped at pickup tells Plex, as a skipped import
and a review left alone already did. Six more mutations, each against the
whole 2803-test suite before the six tests at the end, all six survived:
no telling on the nothing-to-do skip or on the exclusion (the old code,
one each), telling for a file seen before, telling while dry run is on,
and telling when the job becomes a review or runs. Each is killed by its
own test. 36 applied, 36 killed.

An AC3 Forge add's index passed on at pickup. One more mutation, against
the whole 2810-test suite first, which it survived: the worker leaving the
index out of what it hands analyze_file, applied at its call. Killed by
test_an_ac3_forge_add_is_named_to_the_decision. The shared
scanner._build_analysis_inputs leaving it out is recorded in
test_forge_undo_resolution, and that test kills it as well. 37 applied,
37 killed.

A newly found file's job held at pickup for its hard links tells Plex too. Two
more mutations, each surviving the whole 3659-test suite before the test beside
the skips': no telling, and telling for a file seen before. 39 applied, 39
killed.

The line that sums a job's plan up written with the plan. Four more
mutations: not written, written for a real job alone or for a preview alone,
and written after the commit. Each leaves the queued line in place of the
fresh one, and none could be seen before the test here: with nonsense for the
line, 4834 of the suite's 4836 tests passed, and the two that read it do so
after a job whose plan had not changed. 43 applied, 43 killed.

The size History works a saving out from, taken again with the plan. Four
more mutations: not taken, taken from the file's record, taken after the
commit, and a file gone at that moment not allowed for. The first three could
not be seen before the test here: with nonsense for the size, all 4838 tests
of the suite passed. The fourth was already killed by
test_source_changed_mid_job.py, and is killed here too. 47 applied, 47 killed.

The log test for a job skipped at pickup came with marked setting names
(setting_refs): the line gives the reason without its brackets. The
brackets left in survived the whole suite and are killed by it; the record
is in test_setting_refs.py with the rest of that change's.
"""
import json
import logging
import os
from types import SimpleNamespace

import pytest

import app.core.scanner as scanner
import app.core.worker as worker
from app.core.decision import Action, ProcessingDecision
from app.database.models import MediaFile, PlannedAction, QueueItem, Track


# ── Harness ──────────────────────────────────────────────────────────────────

@pytest.fixture
def rig(monkeypatch, tmp_path):
    """
    A real in-memory database and a real file on disk, with the decision
    engine and the three writers it triggers replaced by recorders.

    The database is real because the outcomes under test are almost
    entirely row transitions — status, reason, completed_at, the
    PlannedAction set — and asserting those against real rows is what
    makes a lost commit visible. Only analyze_file, _finish_job and
    _upsert_language_flags are faked: the first to drive each outcome
    deterministically, the other two because they open their own sessions
    and are covered elsewhere.
    """
    from sqlalchemy.orm import sessionmaker

    from tests.conftest import memory_engine

    from app.database.models import Base

    engine = memory_engine()
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    monkeypatch.setattr(worker, "SessionLocal", lambda: session)

    video = tmp_path / "Show.mkv"
    video.write_bytes(b"not really a video")

    rig = SimpleNamespace(
        db=session,
        path=str(video),
        decision=proceeding(),
        analyze_calls=[],
        finish_calls=[],
        upsert_calls=[],
        faststart_calls=[],
    )

    def fake_analyze(file_info, tracks, app_cfg, **kwargs):
        rig.analyze_calls.append(
            SimpleNamespace(file_info=file_info, tracks=tracks,
                            app_cfg=app_cfg, kwargs=kwargs)
        )
        return rig.decision

    def fake_faststart(path):
        rig.faststart_calls.append(path)
        return True

    monkeypatch.setattr(worker, "analyze_file", fake_analyze)
    # Read through scanner._build_analysis_inputs, so faked where it looks.
    monkeypatch.setattr(scanner, "is_faststart_mp4", fake_faststart)
    monkeypatch.setattr(worker, "_finish_job",
                        lambda *args: rig.finish_calls.append(args))
    monkeypatch.setattr(worker, "_upsert_language_flags",
                        lambda db, media, decision: rig.upsert_calls.append(decision))
    return rig


def media_row(rig, *, file_id=1, container="mkv", **fields):
    fields.setdefault("video_codec", "h264")
    fields.setdefault("und_audio_threshold_acknowledged", False)
    rig.db.add(MediaFile(
        id=file_id, path=rig.path, filename=os.path.basename(rig.path),
        directory=os.path.dirname(rig.path), size=18, mtime=1.0,
        container=container, **fields,
    ))
    rig.db.commit()


def queue_row(rig, *, job_id=1, file_id=1, **fields):
    fields.setdefault("status", "pending")
    rig.db.add(QueueItem(id=job_id, file_id=file_id, **fields))
    rig.db.commit()


def track_row(rig, *, track_id, stream_index, track_type, file_id=1, **fields):
    rig.db.add(Track(id=track_id, file_id=file_id, stream_index=stream_index,
                     track_type=track_type, **fields))
    rig.db.commit()


def job(rig, job_id=1):
    return rig.db.get(QueueItem, job_id)


def file_row(rig, file_id=1):
    return rig.db.get(MediaFile, file_id)


def actions(rig, job_id=1):
    return (
        rig.db.query(PlannedAction)
        .filter(PlannedAction.queue_item_id == job_id)
        .order_by(PlannedAction.id)
        .all()
    )


# ── Decision builders ────────────────────────────────────────────────────────
# Each stands for one of the three outcomes the function branches on.

def proceeding(action_list=()):
    return ProcessingDecision(
        should_process=True, reason="remux to mkv",
        actions=list(action_list), target_container="mkv",
    )


def manual_review(reason="image-based subtitles", flagged=None):
    return ProcessingDecision(
        should_process=False, reason=reason,
        is_manual_review=True, flagged_subtitles=flagged,
    )


def nothing_to_do(reason="already compliant"):
    return ProcessingDecision(should_process=False, reason=reason)


# ── The two ways a job never loads ───────────────────────────────────────────

def test_a_job_that_no_longer_exists_loads_nothing(rig):
    assert worker._load_job_data(404) is None
    assert rig.finish_calls == []


def test_a_job_whose_media_row_is_gone_is_failed_rather_than_loaded(rig):
    queue_row(rig, file_id=99)

    assert worker._load_job_data(1) is None
    assert rig.finish_calls == [(1, False, None, None, "File not found on disk")]


def test_a_file_gone_from_its_folder_is_cancelled_rather_than_loaded(rig):
    """
    The row surviving its file is the ordinary case — Sonarr or Radarr
    upgraded it to another extension, renamed or deleted it between the
    scan and the pickup. Without the on-disk check the job proceeds to
    ffmpeg and fails there instead, with an error describing the wrong
    problem.

    This used to be recorded as a failure, which put it in the Failed tab
    and counted it towards the failure email, for something nothing in
    Remuxarr got wrong. With its folder still there it is cancelled
    instead. The job is at "processing", as _claim_next leaves it before
    this runs.
    """
    media_row(rig)
    queue_row(rig, status="processing")
    os.remove(rig.path)

    assert worker._load_job_data(1) is None
    assert rig.finish_calls == []
    assert job(rig).status == "cancelled"
    assert "no longer on disk" in job(rig).error_message
    assert (file_row(rig).size, file_row(rig).mtime) == (-1, -1.0)


MISSING_LIBRARY = (
    "File not found on disk, and Remuxarr cannot tell whether it was removed "
    "or its library is not mounted. If your library is on a network share or "
    "an array, check that it is mounted."
)


def test_a_file_gone_with_its_folder_is_still_a_failure(rig, tmp_path):
    """
    The folder going too is what an unmounted share or an array that has
    not started looks like. That is exactly when the failures, and the
    email they lead to, should still come.
    """
    folder = tmp_path / "Show" / "Season 01"
    folder.mkdir(parents=True)
    rig.path = str(folder / "Show - S01E01.mkv")
    open(rig.path, "wb").close()
    media_row(rig)
    queue_row(rig, status="processing")
    os.remove(rig.path)
    folder.rmdir()

    assert worker._load_job_data(1) is None
    assert rig.finish_calls == [(1, False, None, None, MISSING_LIBRARY)]
    assert job(rig).status == "processing"   # left for _finish_job to settle


def test_a_file_directly_in_a_scan_path_is_still_a_failure(rig):
    """
    An unmounted mount point is still there, as an empty folder, so a scan
    path existing proves nothing about whether the library is mounted.
    """
    from app.database.models import AppSetting

    rig.db.add(AppSetting(key="scan_paths",
                          value=json.dumps([os.path.dirname(rig.path) + "/"])))
    media_row(rig)
    queue_row(rig, status="processing")
    os.remove(rig.path)

    assert worker._load_job_data(1) is None
    assert rig.finish_calls == [(1, False, None, None, MISSING_LIBRARY)]


# ── Outcome one: manual review ───────────────────────────────────────────────

def test_a_manual_review_decision_gates_both_the_job_and_the_file(rig):
    """
    Both rows have to move. The queue item is what the worker looks at and
    the media row is what Language Review lists from, so gating only one
    leaves the file either invisible to review or eligible to be queued
    again by the next scan.
    """
    media_row(rig)
    queue_row(rig)
    rig.decision = manual_review(reason="two image-based subtitle tracks")

    assert worker._load_job_data(1) is None
    assert job(rig).status == "manual_review"
    assert job(rig).reason == "two image-based subtitle tracks"
    assert file_row(rig).status == "manual_review"


def test_a_review_stores_the_tracks_it_flagged(rig):
    media_row(rig)
    queue_row(rig)
    flagged = [{"stream_index": 3, "language": "eng", "codec": "hdmv_pgs_subtitle"}]
    rig.decision = manual_review(flagged=flagged)

    worker._load_job_data(1)

    assert json.loads(job(rig).review_subtitles) == flagged


def test_a_review_with_nothing_flagged_stores_no_subtitles(rig):
    """
    Not every manual review comes from subtitles. The column has to be
    left empty rather than holding the JSON text "null", which the UI
    would read as a list of flagged tracks and fail to render.
    """
    media_row(rig)
    queue_row(rig)
    rig.decision = manual_review(flagged=None)

    worker._load_job_data(1)

    assert job(rig).review_subtitles is None


def test_a_manual_review_leaves_the_language_flags_alone(rig):
    """
    The ordering guard the docstring is mostly about. A manual-review
    decision returns before mismatch detection runs, so its mismatch
    fields are always None — upserting on it would read those Nones as
    "no mismatch" and clear flags that are still valid. The upsert sits
    below this branch for that reason, and nothing else records that it
    has to.
    """
    media_row(rig)
    queue_row(rig)
    rig.decision = manual_review()

    worker._load_job_data(1)

    assert rig.upsert_calls == []


# ── Outcome two: nothing to do ───────────────────────────────────────────────

def test_a_no_op_decision_is_skipped_rather_than_executed(rig):
    """
    A no-op decision carries target_container=None, which
    build_ffmpeg_command hard-rejects. Executing one produces
    "Unsupported output container None" — a failure that describes the
    plumbing rather than the fact there was simply nothing left to do.
    """
    media_row(rig)
    queue_row(rig)
    rig.decision = nothing_to_do(reason="already mkv with the wanted tracks")

    assert worker._load_job_data(1) is None
    assert job(rig).status == "skipped"
    assert job(rig).reason == "already mkv with the wanted tracks"
    assert job(rig).review_subtitles is None
    assert file_row(rig).status == "skipped"


def test_a_skipped_job_is_given_a_completion_time(rig):
    """Nothing else sets it on this path, and the history view orders by
    it — a skipped job without one does not appear as finished."""
    media_row(rig)
    queue_row(rig)
    rig.decision = nothing_to_do()

    worker._load_job_data(1)

    assert job(rig).completed_at is not None


def test_a_no_op_decision_still_updates_the_language_flags(rig):
    """
    The other side of the ordering guard: skipping is a real outcome of a
    completed analysis, so its mismatch fields are meaningful and a
    correction resolved via Approve should show up in Language Review
    without waiting for the next full scan.
    """
    media_row(rig)
    queue_row(rig)
    rig.decision = nothing_to_do()

    worker._load_job_data(1)

    assert rig.upsert_calls == [rig.decision]


# ── Outcome three: proceeding ────────────────────────────────────────────────

def test_a_proceeding_job_returns_plain_data_for_execution(rig):
    """
    Everything returned crosses a thread boundary into the executor, so
    none of it can be an ORM object bound to the session this function
    closes on the way out.
    """
    media_row(rig)
    queue_row(rig, is_dry_run=True)
    track_row(rig, track_id=1, stream_index=0, track_type="video", codec="h264")

    loaded = worker._load_job_data(1)

    assert loaded is not None
    job_dict, file_dict, tracks, app_cfg, decision = loaded
    assert job_dict == {"id": 1, "is_dry_run": True}
    assert file_dict == {"id": 1, "path": rig.path, "filename": "Show.mkv", "size": 18,
                         "source_print": worker._fingerprint(rig.path)}
    assert all(isinstance(t, dict) for t in tracks)
    assert isinstance(app_cfg, dict)
    assert decision is rig.decision


def test_the_stale_plan_is_replaced_rather_than_added_to(rig):
    """
    The plan is rewritten because the decision was recomputed and may no
    longer match the one queued. Leaving the old rows means the UI shows a
    plan the job is not running — which is what happened before this
    refresh existed.
    """
    media_row(rig)
    queue_row(rig)
    rig.db.add(PlannedAction(queue_item_id=1, order=0, action_type="drop_track",
                             description="stale row from scan time"))
    rig.db.commit()
    rig.decision = proceeding([
        Action(action_type="copy_track", description="keep english audio",
               track_type="audio", stream_index=1),
    ])

    worker._load_job_data(1)

    assert [a.description for a in actions(rig)] == ["keep english audio"]


@pytest.mark.parametrize("preview", [False, True], ids=["a real job", "a preview"])
def test_the_line_that_sums_the_plan_up_is_the_fresh_ones(rig, preview):
    """
    The actions were the new plan's and the line above them the old one's.
    For a preview History shows that line and nothing else of the plan.
    """
    media_row(rig)
    queue_row(rig, is_dry_run=preview, reason="Remove 2 audio tracks; Convert MKV → MP4")
    _dry_run_setting(rig, preview)

    assert worker._load_job_data(1) is not None

    assert (job(rig).reason, job(rig).is_dry_run) == ("remux to mkv", preview)


def test_the_size_a_job_starts_from_is_the_files_own(rig):
    """
    The one queued was of the file as it was then. History takes the size
    written from this one, so a film that AC3 Forge or an upgrade had made
    larger since was shown with an overhead its job never caused. Neither the
    row nor the file's record, which no scan has brought up to date, has it.
    """
    media_row(rig)
    queue_row(rig, original_size=18)
    _dry_run_setting(rig, False)
    with open(rig.path, "ab") as film:
        film.write(b", and larger than it was")

    assert worker._load_job_data(1) is not None

    assert job(rig).original_size == os.path.getsize(rig.path) == 42
    assert file_row(rig).size == 18


def test_a_job_whose_file_is_gone_at_that_moment_keeps_its_size(rig, monkeypatch):
    """
    There, when the job looked for it, and not a moment later. The job is
    loaded all the same, for the run to find the file changed.
    """
    media_row(rig)
    queue_row(rig, original_size=18)
    monkeypatch.setattr(worker, "_fingerprint", lambda _path: None)

    loaded = worker._load_job_data(1)

    assert loaded[1]["source_print"] is None
    assert job(rig).original_size == 18


def test_the_fresh_plan_is_stored_in_the_order_it_will_run(rig):
    """
    Position in the list is what decides the stored order, not the
    Action's own order field — every action here carries order=9 and none
    of them is stored that way. The UI renders the plan by this column, so
    losing it turns an ordered plan into an arbitrary one.
    """
    media_row(rig)
    queue_row(rig)
    rig.decision = proceeding([
        Action(action_type="copy_track", description="first", order=9),
        Action(action_type="drop_track", description="second", order=9),
        Action(action_type="change_container", description="third", order=9),
    ])

    worker._load_job_data(1)

    assert [(a.order, a.description) for a in actions(rig)] == [
        (0, "first"), (1, "second"), (2, "third"),
    ]


def test_an_action_keeps_the_language_it_targets(rig):
    """
    target_language is read back much later, by the Plex backlog drain,
    to work out whether Plex has already picked the change up. Dropping
    it here costs nothing visible until that drain has nothing to compare
    against.
    """
    media_row(rig)
    queue_row(rig)
    rig.decision = proceeding([
        Action(action_type="copy_track", description="set audio to english",
               track_type="audio", stream_index=1, target_language="eng"),
    ])

    worker._load_job_data(1)

    stored = actions(rig)[0]
    assert stored.target_language == "eng"
    assert (stored.action_type, stored.track_type, stored.stream_index) == (
        "copy_track", "audio", 1,
    )


# ── What the decision is recomputed from ─────────────────────────────────────

def test_the_decision_is_recomputed_from_the_stored_file_and_tracks(rig):
    media_row(rig, container="mkv", video_codec="hevc",
              und_audio_threshold_acknowledged=True, font_attachments=3,
              recording_signs="", dolby_vision="")
    queue_row(rig)
    track_row(rig, track_id=1, stream_index=0, track_type="video", codec="hevc")
    track_row(rig, track_id=2, stream_index=1, track_type="audio",
              codec="ac3", language="eng")

    worker._load_job_data(1)

    assert len(rig.analyze_calls) == 1
    call = rig.analyze_calls[0]
    assert call.file_info == {
        "path": rig.path,
        "container": "mkv",
        "video_codec": "hevc",
        "font_attachments": 3,
        "recording_signs": "",
        "dolby_vision": "",
        "mp4_lost_tags": None,
        "cover_art": [],
        "und_audio_threshold_acknowledged": True,
        "original_language": None,
        # The rig's folder holds only the video itself.
        "folder_entries": [rig.path],
    }
    assert [(t["stream_index"], t["track_type"]) for t in call.tracks] == [
        (0, "video"), (1, "audio"),
    ]


def test_each_language_override_set_reaches_its_own_parameter(rig):
    """
    Two same-shaped dicts read from two columns and passed as two
    adjacent keyword arguments. Crossed, they produce a decision that
    relabels audio from the subtitle corrections and vice versa — no
    error, just the wrong languages written into the file.
    """
    from app.core.scanner import _track_to_dict, descriptors_by_stream
    from app.database.models import Track

    media_row(rig)
    track_row(rig, track_id=1, stream_index=1, track_type="audio", codec="aac")
    track_row(rig, track_id=2, stream_index=2, track_type="subtitle", codec="subrip")
    track_row(rig, track_id=3, stream_index=3, track_type="subtitle", codec="ass")

    # The columns are keyed by track descriptor, so the keys come from the
    # file's own tracks — that is what the loader matches against.
    keys = descriptors_by_stream(
        [_track_to_dict(t) for t in rig.db.query(Track).all()])
    media = file_row(rig)
    media.audio_language_overrides = json.dumps({keys[1]: "eng"})
    media.subtitle_language_overrides = json.dumps({keys[2]: "fre"})
    media.subtitle_overrides = json.dumps({keys[3]: "keep"})
    rig.db.commit()
    queue_row(rig)

    worker._load_job_data(1)

    kwargs = rig.analyze_calls[0].kwargs
    assert kwargs["audio_language_overrides"] == {1: "eng"}
    assert kwargs["subtitle_language_overrides"] == {2: "fre"}
    assert kwargs["subtitle_overrides"] == {3: "keep"}


def test_an_ac3_forge_add_is_named_to_the_decision(rig):
    """
    The add's index is what lets analyze_file leave the forged copy out of
    the undefined-track count. Left out, the copy counts as a second
    untagged source: an untagged AAC 5.1 and its forged AC3, with Always
    Fix on, are both tagged when the copy is known and left untagged when
    it is not, with nothing reported either way.
    """
    from app.database.models import Ac3ForgeJob

    media_row(rig)
    rig.db.add(Ac3ForgeJob(file_id=1, status="success", is_undo=False,
                           aac_stream_index=1, audio_track_count=1))
    rig.db.commit()
    queue_row(rig)

    worker._load_job_data(1)

    assert rig.analyze_calls[0].kwargs["forged_ac3_audio_index"] == 1


@pytest.mark.parametrize("container", ["mkv", "avi", None])
def test_faststart_is_not_probed_for_anything_but_mp4(rig, container):
    """
    is_faststart_mp4 opens and reads the file. Running it for every
    container costs a read per job on formats where the answer is
    meaningless, and None — not False — is what tells the decision engine
    the question does not apply.
    """
    media_row(rig, container=container)
    queue_row(rig)

    worker._load_job_data(1)

    assert rig.faststart_calls == []
    assert rig.analyze_calls[0].kwargs["has_faststart"] is None


def test_faststart_is_probed_for_mp4(rig):
    media_row(rig, container="MP4")      # case-insensitive by design
    queue_row(rig)

    worker._load_job_data(1)

    assert rig.faststart_calls == [rig.path]
    assert rig.analyze_calls[0].kwargs["has_faststart"] is True


# ── Dry Run switched on after the job was queued ─────────────────────────────

def _dry_run_setting(rig, on):
    from app.database.models import AppSetting
    rig.db.merge(AppSetting(key="dry_run_mode", value=json.dumps(on)))
    rig.db.commit()


def test_a_job_queued_for_real_runs_as_a_preview_once_dry_run_is_on(rig):
    """
    The job was stamped at queue time, before Dry Run went on, and a rescan
    does not touch a waiting job. Without this it rewrote the file — the
    one thing the setting promises will not happen. Reproduced with the real
    worker before this test existed: the MKV was converted and deleted.

    The row has to change, not only what is returned: _finish_job reads
    the row to record a dry run and leave the file queued for a real pass.
    """
    media_row(rig)
    queue_row(rig, is_dry_run=False)
    _dry_run_setting(rig, True)

    job_dict, *_rest = worker._load_job_data(1)

    assert job_dict["is_dry_run"] is True
    assert job(rig).is_dry_run is True, "the preview was not saved on the row"


def test_a_preview_stays_a_preview_when_dry_run_is_switched_off(rig):
    """
    One way only, by decision: switching Dry Run off never turns a waiting
    preview into a real run. The preview finishes, and the next scan queues
    the file for real.
    """
    media_row(rig)
    queue_row(rig, is_dry_run=True)
    _dry_run_setting(rig, False)

    job_dict, *_rest = worker._load_job_data(1)

    assert job_dict["is_dry_run"] is True
    assert job(rig).is_dry_run is True


def test_a_real_job_stays_real_while_dry_run_is_off(rig):
    media_row(rig)
    queue_row(rig, is_dry_run=False)
    _dry_run_setting(rig, False)

    job_dict, *_rest = worker._load_job_data(1)

    assert job_dict["is_dry_run"] is False
    assert job(rig).is_dry_run is False


# ── Excluded since it was queued ─────────────────────────────────────────────
#
# The exclude settings were checked only when a file was queued. A pattern
# added while its job waited did not stop it, and Retry, Retry All, Process
# Now and the review answers queue a file without the check at all.
# Reproduced against the real server first: with an Exclude Pattern listed
# as matching the file, Resume converted it, and so did Retry All.

def _setting(rig, key, value):
    from app.database.models import AppSetting
    rig.db.merge(AppSetting(key=key, value=json.dumps(value)))
    rig.db.commit()


def _file_in(rig, tmp_path, *parts):
    path = tmp_path.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not really a video")
    rig.path = str(path)
    return path


def test_a_job_excluded_since_it_was_queued_is_skipped(rig, tmp_path):
    """
    Skipped, with the reason naming the setting, so the Skipped tab says
    which control to change. Not cancelled: History folds that into the
    Failed tab, and nothing failed.
    """
    _file_in(rig, tmp_path, "lib", "Kids", "Show.mkv")
    media_row(rig)
    queue_row(rig, status="processing")
    _setting(rig, "exclude_patterns", ["Kids"])

    assert worker._load_job_data(1) is None
    assert job(rig).status == "skipped"
    assert job(rig).reason == "Excluded: ⟦Exclude Patterns⟧: 'Kids'"
    assert job(rig).completed_at is not None
    assert file_row(rig).status == "skipped"
    assert rig.analyze_calls == []


def test_the_log_says_why_such_a_job_was_skipped_without_brackets(rig, tmp_path, caplog):
    """The stored reason marks the setting for the page (setting_refs); the
    log line is read as plain text."""
    caplog.set_level(logging.INFO, logger="app.core.worker")
    _file_in(rig, tmp_path, "lib", "Kids", "Show.mkv")
    media_row(rig)
    queue_row(rig, status="processing")
    _setting(rig, "exclude_patterns", ["Kids"])

    worker._load_job_data(1)

    assert (f"Job 1: {rig.path} is excluded (Exclude Patterns: 'Kids') — skipped"
            in [r.getMessage() for r in caplog.records])


def test_an_extras_file_queued_before_it_was_excluded_is_skipped(rig, tmp_path):
    """The extras rule is the other half of the same settings."""
    _file_in(rig, tmp_path, "lib", "Film (2020)", "Film-trailer.mkv")
    media_row(rig)
    queue_row(rig, status="processing")

    assert worker._load_job_data(1) is None
    assert job(rig).status == "skipped"
    assert job(rig).reason.startswith("Excluded: ⟦Skip Trailers and Extras⟧")


def test_always_include_still_runs_a_job_a_pattern_would_exclude(rig, tmp_path):
    """
    Always Include is how a file the other two settings catch is processed
    on purpose, so it has to work here as it does at queueing. The entry is
    a path from the library path, which only means anything when the check
    is given the scan paths.
    """
    _file_in(rig, tmp_path, "lib", "Kids", "Show.mkv")
    media_row(rig)
    queue_row(rig, status="processing")
    _setting(rig, "scan_paths", [str(tmp_path / "lib")])
    _setting(rig, "exclude_patterns", ["Kids"])
    _setting(rig, "include_patterns", ["Kids/Show.mkv"])

    assert worker._load_job_data(1) is not None
    assert len(rig.analyze_calls) == 1


def test_an_excluded_job_leaves_its_file_for_the_next_scan(rig, tmp_path):
    """
    The next completed scan removes the record if the file is still
    excluded. If the pattern was removed first, that scan has to look at
    the file again, and a delta scan only does so when the stored size and
    mtime no longer match.
    """
    _file_in(rig, tmp_path, "lib", "Kids", "Show.mkv")
    media_row(rig)
    queue_row(rig, status="processing")
    _setting(rig, "exclude_patterns", ["Kids"])

    worker._load_job_data(1)

    assert (file_row(rig).size, file_row(rig).mtime) == (-1, -1.0)


def test_an_excluded_file_in_a_library_that_is_not_mounted_still_fails(rig, tmp_path):
    """
    The check comes after the on-disk ones. A library that is not mounted
    is reported as one whatever its files' patterns say, so the failure
    and its email still come; skipping instead would hide it.
    """
    folder = tmp_path / "lib" / "Kids"
    _file_in(rig, tmp_path, "lib", "Kids", "Show.mkv")
    media_row(rig)
    queue_row(rig, status="processing")
    _setting(rig, "exclude_patterns", ["Kids"])
    os.remove(rig.path)
    folder.rmdir()

    assert worker._load_job_data(1) is None
    assert rig.finish_calls == [(1, False, None, None, MISSING_LIBRARY)]
    assert job(rig).status == "processing"


# ── Leftover skipped and review rows ─────────────────────────────────────────
#
# A job that pickup turns skipped or manual_review becomes the file's skipped
# or review row. Any other such row for the file was left beside it, and the
# History tabs listed the file twice. The scanner clears them when it records
# either outcome (scanner._clear_stale_status_records); pickup did not. The
# old scanner left a waiting job beside a skipped row whenever a Re-check
# turned a queued conversion into a skip, so such pairs can be in a database
# from before that was fixed, and the claim race _supersede_stale_pending_items
# describes can still make one.

def _leftovers(rig):
    """A skipped row and a review row beside job 1, from earlier scans."""
    queue_row(rig, job_id=2, status="skipped", reason="earlier scan")
    queue_row(rig, job_id=3, status="manual_review", reason="earlier scan")


def _statuses(rig):
    rig.db.expire_all()
    return {q.id: q.status for q in rig.db.query(QueueItem).all()}


def test_a_job_pickup_skips_takes_the_place_of_the_files_other_skip(rig):
    media_row(rig)
    queue_row(rig, status="processing")
    _leftovers(rig)
    rig.decision = nothing_to_do()

    assert worker._load_job_data(1) is None
    assert _statuses(rig) == {1: "skipped"}


def test_a_job_pickup_sends_to_review_takes_the_place_of_the_files_other_rows(rig):
    media_row(rig)
    queue_row(rig, status="processing")
    _leftovers(rig)
    rig.decision = manual_review()

    assert worker._load_job_data(1) is None
    assert _statuses(rig) == {1: "manual_review"}


def test_a_job_pickup_finds_excluded_takes_the_place_of_the_files_other_rows(rig, tmp_path):
    _file_in(rig, tmp_path, "lib", "Kids", "Show.mkv")
    media_row(rig)
    queue_row(rig, status="processing")
    _leftovers(rig)
    _setting(rig, "exclude_patterns", ["Kids"])

    assert worker._load_job_data(1) is None
    assert _statuses(rig) == {1: "skipped"}


# ── Telling Plex about a new file skipped at pickup ──────────────────────────
#
# Plex hears about a file when a job finishes, and about an import nothing
# will change when the webhook skips it or a review ends. A job skipped here
# got neither, and a new import stayed out of Plex until Plex's own scan
# found it. The refresh is the real one, waited for, with only the Plex call
# recorded, as in test_plex_after_review.py, so its dry-run check is part of
# what is tested.

PLEX_ON = {
    "plex_enabled":       True,
    "plex_url":           "http://plex:32400",
    "plex_token":         "PLEX-TOKEN",
    "plex_path_mappings": ["/=/"],
}


@pytest.fixture
def told(rig, monkeypatch):
    """
    The paths Plex is sent, with Plex notifications on and dry run off,
    which a new install has on.
    """
    import app.core.plex as plex

    for key, value in {**PLEX_ON, "dry_run_mode": False}.items():
        _setting(rig, key, value)
    sent = []
    monkeypatch.setattr(plex, "notify_plex_new_file",
                        lambda url, token, mappings, path: sent.append(path))
    real = plex.refresh_in_background

    def and_wait(cfg, paths, context):
        thread = real(cfg, paths, context)
        if thread is not None:
            thread.join(5)
        return thread

    monkeypatch.setattr(worker, "refresh_in_background", and_wait)
    return sent


def test_a_new_files_job_with_nothing_left_to_do_tells_plex(rig, told):
    media_row(rig)
    queue_row(rig, is_new_file=True)
    rig.decision = nothing_to_do()

    assert worker._load_job_data(1) is None
    assert job(rig).status == "skipped", "fixture changed"
    assert told == [rig.path]


def test_a_new_files_job_excluded_at_pickup_tells_plex(rig, told, tmp_path):
    """The webhook tells Plex about an excluded import too."""
    _file_in(rig, tmp_path, "lib", "Kids", "Show.mkv")
    media_row(rig)
    queue_row(rig, is_new_file=True)
    _setting(rig, "exclude_patterns", ["Kids"])

    assert worker._load_job_data(1) is None
    assert job(rig).reason.startswith("Excluded:"), "fixture changed"
    assert told == [rig.path]


def test_a_file_seen_before_is_not_told(rig, told):
    """Plex already has it, and nothing changed it."""
    media_row(rig)
    queue_row(rig, is_new_file=False)
    rig.decision = nothing_to_do()

    assert worker._load_job_data(1) is None
    assert job(rig).status == "skipped", "fixture changed"
    assert told == []


@pytest.mark.parametrize("new", [True, False], ids=["new", "seen before"])
def test_a_job_held_at_pickup_tells_plex_about_a_new_file(rig, told, new):
    """Linked since it was queued. Its job would have told Plex, and now waits
    until the other link is gone, which can take weeks."""
    media_row(rig)
    queue_row(rig, is_new_file=new)
    os.link(rig.path, rig.path + ".download")
    _setting(rig, "hold_hard_linked_files", True)

    assert worker._load_job_data(1) is None
    assert (job(rig).status, job(rig).held_for_links) == ("pending", True), \
        "fixture changed"
    assert told == ([rig.path] if new else [])


def test_a_new_files_job_that_becomes_a_review_is_not_told_yet(rig, told):
    """The review tells Plex when it ends with nothing to change."""
    media_row(rig)
    queue_row(rig, is_new_file=True)
    rig.decision = manual_review()

    assert worker._load_job_data(1) is None
    assert job(rig).status == "manual_review", "fixture changed"
    assert told == []


def test_a_new_files_job_that_runs_is_not_told_at_pickup(rig, told):
    """The job tells Plex when it finishes, after it has changed the file."""
    media_row(rig)
    queue_row(rig, is_new_file=True)
    track_row(rig, track_id=1, stream_index=0, track_type="video", codec="h264")

    assert worker._load_job_data(1) is not None, "fixture changed"
    assert told == []


def test_nothing_is_told_while_dry_run_is_on(rig, told):
    media_row(rig)
    queue_row(rig, is_new_file=True)
    _setting(rig, "dry_run_mode", True)
    rig.decision = nothing_to_do()

    assert worker._load_job_data(1) is None
    assert job(rig).status == "skipped", "fixture changed"
    assert told == []
