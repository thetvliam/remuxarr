"""
queue.py — the routes a user presses buttons on.

Two things here are worth more than the line coverage suggests.

THE SENTINEL INVARIANT
  Several routes dismiss a file: cancel one item, clear all pending, clear a
  dry-run batch. Every one of them must reset MediaFile.size/mtime to -1
  alongside the status, because the scanner's delta check compares ONLY
  size/mtime against the on-disk stat and has no awareness of .status at all.
  Without the reset, a dismissed file's unchanged bytes read as "nothing to
  do" and it is never re-evaluated by any delta scan — directly contradicting
  the frontend's own copy for all three actions ("they re-appear on the next
  scan").

  This has already been missed twice: clear_dry_run and history clear/delete
  reset the sentinels, cancel_item and clear_pending did not. So the invariant
  is tested as an invariant — test_every_dismissal_route_resets_the_sentinels
  drives each route through a shared table and fails on any that forgets,
  including one added later. tests/test_queue_lifecycle.py already covers the
  two individual routes; this is the generalisation, not a duplicate.

COUNTS THAT MEAN WHAT THEY SAY
  retry_all_failed's return values were wrong in a specific way: "retried"
  counted every item _process_file did not raise on, which is not the same as
  re-queued. A settings change that turned 40 of 50 failures into no-ops
  still reported 50, and the queue then showed 10. The counts are read
  straight into UI copy, so they are tested against the ScanStats outcomes
  rather than against the number of items looped over.

  It also used to re-queue cancelled rows along with the failed ones, though
  cancelled is what Skip, dismiss, Clear queue and Abort write. It takes
  failed rows only now. Widening the filter back to both survived the whole
  1518-test suite and is killed by test_cancelled_items_are_left_where_they_are.

Verified by mutation: 37 mutations of queue.py's cancel/clear/prioritise/retry/
serialise routes, every one killed by at least one test here. The invariant
test was checked the same way — adding a new dismissal route that sets status
but forgets the sentinels fails it by name.

That 37-mutation figure originally read as though it covered queue.py as a
whole. It did not: approve_manual_review was outside it, and an independent
audit found the endpoint had ZERO effective coverage — a test in
test_manual_review_refresh.py appeared to cover it but re-implemented the
inference in its own body and never called it. Four mutations of that endpoint
survived the entire suite. The approve tests below are the fix; the wording
above is now scoped to what it actually measured.

Also added from that audit: worker._claim_next, which nothing referenced at
all (both reversing the claim order and inverting the pending filter survived).
It is tested here rather than in a worker file because it is the consumption
end of the prioritize feature above — the ordering was pinned at the route
level and never verified where it is read.

The claim's job can stop waiting between its SELECT and its UPDATE: a
language answer deletes it, or Cancel marks it cancelled. Verified by
mutation, 3 applied, 3 killed, each surviving first the 23 test files that
reach the claim, as they stood:

  • the UPDATE not conditional on pending   → the cancelled-job test
  • a miss giving up instead of looking again → both tests here, and
                                              test_a_claim_during_an_answer_
                                              takes_the_job_the_answer_queues
                                              in test_language_answer_during_job
  • the row count ignored                    → the same three

Both of the last two are also killed by both cases of
test_a_claim_while_an_answer_replaces_the_job_waits_for_it, which depends on
the claim looking again.

Two more were already killed and are not these tests' to claim: swap_record
kept (test_a_claim_clears_a_record_an_earlier_attempt_left, in
test_crash_after_swap) and started_at not stamped
(test_claiming_marks_the_item_processing_and_stamps_started_at, and now the
deleted-job test as well).

Cancel can also land just after the claim, the other order: it checked a
waiting job, the worker claimed it, and Cancel's write marked the running
job cancelled. Verified by mutation, 3 applied, 3 killed, each surviving
first the 5 test files that reach the cancel route, as they stood, and each
killed by test_a_cancel_landing_just_after_the_claim_is_refused:

  • Cancel's UPDATE not conditional on the job still waiting
  • the row count ignored
  • the refusal naming the status Cancel read rather than the current one

Clear Queue had the same two moments: it read the pending jobs' files,
then cancelled the jobs and reset those files, so a job claimed in between
ran with its file marked skipped. Verified by mutation, 2 applied, 2
killed, run against the full suite, each surviving it first:

  • the files read before the first write, as they were (killed by
    test_a_job_claimed_while_the_queue_is_cleared_keeps_its_file)
  • the files chosen by every queue item rather than the pending ones,
    which that test cannot see, as all its jobs are waiting (killed by
    test_clearing_pending_leaves_a_running_jobs_file_alone)

Cancelling the jobs before resetting their files was already killed by
the sentinel tests, here and in test_queue_lifecycle.

The queue list takes the files waiting in review too, between what runs next
and the held files. Before that, one test reached list_queue at all
(test_the_queue_lists_held_jobs_last, in test_hard_linked_files). Verified by
mutation, 4 applied, 4 killed, each surviving that file and this one first:

  • manual_review left out of the list    → both queue-list tests
  • cancelled let into it                  → ..._every_waiting_item_and_
                                             nothing_finished
  • reviews not sorted apart, by priority  → ..._reviews_after_what_runs_
    with the jobs that run next              next_and_before_held_files
  • reviews sorted after the held files    → the same

The frontend's side of that change is recorded in QueuePanel.test.jsx.

The list loads each row's file in the same query. Loaded one row at a time,
2,000 files in review took a query each, every time the dashboard asked.
Verified by mutation, 1 applied, 1 killed, surviving this file and
test_hard_linked_files first:

  • the joined load removed → test_the_queue_list_costs_the_same_queries_
                               however_long_it_is
"""
import json

import pytest
from fastapi import HTTPException


# ── Harness ──────────────────────────────────────────────────────────────────

REAL_SIZE  = 4_000_000_000
REAL_MTIME = 1_700_000_000.0


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(create_engine("sqlite://"))
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _file(db, file_id=1, status="queued"):
    from app.database.models import MediaFile

    mf = MediaFile(id=file_id, path=f"/media/f{file_id}.mkv",
                   filename=f"f{file_id}.mkv", directory="/media",
                   size=REAL_SIZE, mtime=REAL_MTIME, status=status,
                   container="mkv", duration=1200.0)
    db.add(mf)
    db.commit()
    return mf


def _item(db, item_id=1, file_id=1, status="pending", **kw):
    from app.database.models import QueueItem

    qi = QueueItem(id=item_id, file_id=file_id, status=status, **kw)
    db.add(qi)
    db.commit()
    return qi


def _sentinels(db, file_id=1):
    from app.database.models import MediaFile

    m = db.get(MediaFile, file_id)
    return (m.size, m.mtime, m.status)


# ── The sentinel invariant ───────────────────────────────────────────────────

def _dismiss_via_cancel_item(db):
    from app.api.routes.queue import cancel_item
    _file(db)
    _item(db, status="pending")
    cancel_item(1, db)


def _dismiss_via_clear_pending(db):
    from app.api.routes.queue import clear_pending
    _file(db)
    _item(db, status="pending")
    clear_pending(db)


def _dismiss_via_clear_dry_run(db):
    from app.api.routes.queue import clear_dry_run
    _file(db)
    _item(db, status="dry_run")
    clear_dry_run(db)


def _dismiss_via_cancel_manual_review(db):
    from app.api.routes.queue import cancel_item
    _file(db)
    _item(db, status="manual_review")
    cancel_item(1, db)


DISMISSAL_ROUTES = {
    "cancel_item (pending)":        _dismiss_via_cancel_item,
    "cancel_item (manual_review)":  _dismiss_via_cancel_manual_review,
    "clear_pending":                _dismiss_via_clear_pending,
    "clear_dry_run":                _dismiss_via_clear_dry_run,
}


@pytest.mark.parametrize("label", sorted(DISMISSAL_ROUTES))
def test_every_dismissal_route_resets_the_sentinels(db, label):
    """
    The invariant, applied to every route that dismisses a file.

    A dismissal that sets status but leaves size/mtime matching the on-disk
    file is invisible to every delta scan, because the delta check reads only
    those two fields. The file then sits dismissed forever, or until a forced
    full scan happens to touch it.

    If a new dismissal route is added, add it to DISMISSAL_ROUTES — this test
    is the thing that will catch it forgetting the reset, which has already
    happened twice.
    """
    DISMISSAL_ROUTES[label](db)

    size, mtime, status = _sentinels(db)
    assert size == -1, f"{label}: size not reset — file invisible to delta scans"
    assert mtime == -1.0, f"{label}: mtime not reset"
    assert status == "skipped", f"{label}: media status left at '{status}'"


# ── clear_dry_run ────────────────────────────────────────────────────────────

def test_clearing_dry_runs_deletes_the_rows_outright(db):
    """
    Unlike a cancelled job, a discarded preview has no history worth keeping —
    so the rows go, rather than being marked cancelled.
    """
    from app.api.routes.queue import clear_dry_run
    from app.database.models import QueueItem

    _file(db)
    _item(db, status="dry_run")

    assert clear_dry_run(db) == {"cleared": 1}
    assert db.query(QueueItem).count() == 0


def test_clearing_dry_runs_leaves_other_statuses_alone(db):
    """
    dry_run is a separate terminal status set by _finish_job. This endpoint
    exists precisely because clear_pending never touches it — the reverse must
    hold too.
    """
    from app.api.routes.queue import clear_dry_run
    from app.database.models import QueueItem

    for i, status in enumerate(["pending", "failed", "success", "manual_review"], 1):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status=status)
    _file(db, file_id=99)
    _item(db, item_id=99, file_id=99, status="dry_run")

    assert clear_dry_run(db) == {"cleared": 1}
    assert db.query(QueueItem).count() == 4


def test_clearing_an_empty_dry_run_batch_is_a_no_op(db):
    from app.api.routes.queue import clear_dry_run

    assert clear_dry_run(db) == {"cleared": 0}


def test_a_dry_run_item_with_no_media_row_does_not_break_the_clear(db):
    """
    The `if item.media_file:` guard. One orphaned row must not abort the whole
    batch and leave the rest of the previews stranded.
    """
    from app.api.routes.queue import clear_dry_run
    from app.database.models import QueueItem

    _file(db, file_id=1)
    _item(db, item_id=1, file_id=1, status="dry_run")
    _item(db, item_id=2, file_id=1, status="dry_run")
    db.query(QueueItem).filter(QueueItem.id == 2).update({"file_id": 4242})
    db.commit()

    assert clear_dry_run(db) == {"cleared": 2}
    assert db.query(QueueItem).count() == 0


# ── clear_pending ────────────────────────────────────────────────────────────

def test_clearing_pending_only_touches_pending_items(db):
    from app.api.routes.queue import clear_pending
    from app.database.models import QueueItem

    for i, status in enumerate(["pending", "processing", "dry_run", "failed"], 1):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status=status)

    assert clear_pending(db) == {"cancelled": 1}

    remaining = {q.id: q.status for q in db.query(QueueItem).all()}
    assert remaining == {1: "cancelled", 2: "processing", 3: "dry_run", 4: "failed"}


def test_clearing_pending_stamps_completed_at(db):
    """
    History orders by completed_at DESC and SQLite sorts NULLs last, so a
    cancelled row without it sinks to the bottom of the Failed tab regardless
    of recency and renders a "—" timestamp.
    """
    from app.api.routes.queue import clear_pending
    from app.database.models import QueueItem

    _file(db)
    _item(db, status="pending")

    clear_pending(db)

    assert db.get(QueueItem, 1).completed_at is not None


def test_clearing_pending_leaves_a_running_jobs_file_alone(db):
    """
    Only the files of the jobs it cancels are reset. A file whose job is
    running keeps its status, size and mtime, so the job's own finish
    decides them.
    """
    from app.api.routes.queue import clear_pending

    _file(db, file_id=1)
    _item(db, item_id=1, file_id=1, status="pending")
    _file(db, file_id=2)
    _item(db, item_id=2, file_id=2, status="processing")

    assert clear_pending(db) == {"cancelled": 1}
    assert _sentinels(db, 1) == (-1, -1.0, "skipped")
    assert _sentinels(db, 2) == (REAL_SIZE, REAL_MTIME, "queued")


def test_clearing_pending_resets_every_affected_file(db):
    from app.api.routes.queue import clear_pending

    for i in (1, 2, 3):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status="pending")

    assert clear_pending(db) == {"cancelled": 3}
    for i in (1, 2, 3):
        assert _sentinels(db, i) == (-1, -1.0, "skipped")


def test_clearing_an_empty_queue_is_a_no_op(db):
    from app.api.routes.queue import clear_pending

    assert clear_pending(db) == {"cancelled": 0}


# ── cancel_item guards ───────────────────────────────────────────────────────

def test_cancelling_a_missing_item_is_a_404(db):
    from app.api.routes.queue import cancel_item

    with pytest.raises(HTTPException) as exc:
        cancel_item(999, db)
    assert exc.value.status_code == 404


@pytest.mark.parametrize("status", ["processing", "success", "failed",
                                    "cancelled", "dry_run"])
def test_only_pending_and_manual_review_items_can_be_cancelled(db, status):
    """
    "processing" matters most: the worker owns that row, and cancelling it
    here would race the job rather than stopping it. Aborting a running job is
    a different operation (abort_job) with its own task-registry handling.
    """
    from app.api.routes.queue import cancel_item
    from app.database.models import QueueItem

    _file(db)
    _item(db, status=status)

    with pytest.raises(HTTPException) as exc:
        cancel_item(1, db)
    assert exc.value.status_code == 400

    assert db.get(QueueItem, 1).status == status
    assert _sentinels(db) == (REAL_SIZE, REAL_MTIME, "queued"), (
        "a rejected cancel still reset the file's delta sentinels"
    )


def test_cancelling_stamps_completed_at(db):
    from app.api.routes.queue import cancel_item
    from app.database.models import QueueItem

    _file(db)
    _item(db, status="pending")

    cancel_item(1, db)

    assert db.get(QueueItem, 1).completed_at is not None


# ── prioritize_item ──────────────────────────────────────────────────────────

def test_prioritising_moves_an_item_below_the_current_minimum(db):
    """The worker orders by priority ASC, so lower wins."""
    from app.api.routes.queue import prioritize_item

    for i in (1, 2, 3):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status="pending", priority=5)

    assert prioritize_item(3, db) == {"id": 3, "priority": 4}


def test_prioritising_repeatedly_keeps_producing_a_deterministic_order(db):
    """
    Each call recalculates the minimum across all OTHER pending items, so
    pressing the button on several items in turn puts the last one first.
    """
    from app.api.routes.queue import prioritize_item

    for i in (1, 2, 3):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status="pending", priority=5)

    first  = prioritize_item(1, db)["priority"]
    second = prioritize_item(2, db)["priority"]
    third  = prioritize_item(3, db)["priority"]

    assert second < first, "second press did not overtake the first"
    assert third < second, "third press did not overtake the second"


def test_prioritising_the_only_pending_item_resets_to_the_default(db):
    """
    With nothing to overtake there is no minimum to go below, so it returns to
    the default rather than drifting ever more negative on repeated presses.
    """
    from app.api.routes.queue import prioritize_item

    _file(db)
    _item(db, status="pending", priority=2)

    assert prioritize_item(1, db) == {"id": 1, "priority": 5}


def test_the_minimum_ignores_non_pending_items(db):
    """
    A finished item's priority is stale bookkeeping. Counting it would let a
    long-completed row dictate where a new one lands.
    """
    from app.api.routes.queue import prioritize_item

    _file(db, file_id=1)
    _item(db, item_id=1, file_id=1, status="success", priority=-50)
    _file(db, file_id=2)
    _item(db, item_id=2, file_id=2, status="pending", priority=5)
    _file(db, file_id=3)
    _item(db, item_id=3, file_id=3, status="pending", priority=5)

    assert prioritize_item(3, db)["priority"] == 4


def test_prioritising_a_missing_item_is_a_404(db):
    from app.api.routes.queue import prioritize_item

    with pytest.raises(HTTPException) as exc:
        prioritize_item(999, db)
    assert exc.value.status_code == 404


@pytest.mark.parametrize("status", ["processing", "success", "failed",
                                    "manual_review", "dry_run"])
def test_only_pending_items_can_be_prioritised(db, status):
    from app.api.routes.queue import prioritize_item

    _file(db)
    _item(db, status=status, priority=5)

    with pytest.raises(HTTPException) as exc:
        prioritize_item(1, db)
    assert exc.value.status_code == 400


# ── retry_all_failed ─────────────────────────────────────────────────────────

@pytest.fixture
def retry(monkeypatch):
    """
    Stub _process_file and the settings lookup, and drive ScanStats directly —
    what is under test is which counts come back, not the decision engine.

    _calls and _outcomes are set on the module through monkeypatch, which
    removes them when the test ends; assigned directly, they stayed on the
    real app.api.routes.queue for the rest of the run.
    """
    import app.api.routes.queue as q

    calls = []
    outcomes = {}

    def _process_file(db, path, cfg, **kw):
        calls.append({"path": path, **kw})
        outcome = outcomes.get(path, "queued")
        if outcome == "raise":
            raise ValueError(f"unknown container info for {path}")
        setattr(kw["stats"], outcome, getattr(kw["stats"], outcome) + 1)

    monkeypatch.setattr(q, "_process_file", _process_file)
    monkeypatch.setattr(q, "get_app_settings", lambda _db: {})
    monkeypatch.setattr(q, "_current_dry_run_mode", lambda _db: False)
    monkeypatch.setattr(q.os.path, "exists", lambda p: p != "/media/gone.mkv")

    monkeypatch.setattr(q, "_calls", calls, raising=False)
    monkeypatch.setattr(q, "_outcomes", outcomes, raising=False)
    return q


def test_retrying_with_nothing_failed_is_a_no_op(db, retry):
    from app.api.routes.queue import retry_all_failed

    assert retry_all_failed(db) == {"retried": 0, "skipped": 0}
    assert retry._calls == []


def test_failed_items_are_retried(db, retry):
    from app.api.routes.queue import retry_all_failed

    _file(db)
    _item(db, status="failed")

    assert retry_all_failed(db)["retried"] == 1


def test_cancelled_items_are_left_where_they_are(db, retry):
    """
    Cancelled is what Skip in Review, dismissing a queued item, Clear queue
    and Abort all write, so it records a removal the user asked for. Retry All
    used to re-queue these alongside the failures, so one press sent every
    skipped file back to Review and every cleared file back to the queue.

    Mixed with a failed row on purpose: the failed one still has to be
    retried, so this cannot pass by retrying nothing at all. The cancelled
    row must survive untouched, because retry deletes each row it takes
    before re-running it.
    """
    from app.api.routes.queue import retry_all_failed
    from app.database.models import QueueItem

    _file(db, file_id=1)
    _item(db, item_id=1, file_id=1, status="failed")
    _file(db, file_id=2)
    _item(db, item_id=2, file_id=2, status="cancelled")

    result = retry_all_failed(db)

    assert result["retried"] == 1
    assert [c["path"] for c in retry._calls] == ["/media/f1.mkv"]
    assert db.get(QueueItem, 2).status == "cancelled"


@pytest.mark.parametrize("status", ["pending", "processing", "success",
                                    "manual_review", "dry_run"])
def test_unfinished_and_successful_items_are_left_alone(db, retry, status):
    from app.api.routes.queue import retry_all_failed

    _file(db)
    _item(db, status=status)

    assert retry_all_failed(db) == {"retried": 0, "skipped": 0}


def test_every_retry_forces_a_fresh_probe(db, retry):
    """
    The point of retry: pick up settings changes, code fixes, or on-disk
    changes since the failure. A cached probe would replay the same decision.
    """
    from app.api.routes.queue import retry_all_failed

    _file(db)
    _item(db, status="failed")

    retry_all_failed(db)

    assert retry._calls[0]["force_probe"] is True


def test_arr_ids_survive_the_retry(db, retry):
    """
    Preserved so the notification chain fires after the re-processed job
    completes. Previously "Retry All" dropped them, so webhook-originated
    failures produced jobs that never fired RescanSeries/RescanMovie —
    even though single-item retry preserved them correctly.
    """
    from app.api.routes.queue import retry_all_failed

    _file(db)
    _item(db, status="failed", sonarr_series_id=17, radarr_movie_id=42)

    retry_all_failed(db)

    assert retry._calls[0]["sonarr_series_id"] == 17
    assert retry._calls[0]["radarr_movie_id"] == 42


def test_a_file_gone_from_disk_is_skipped_not_retried(db, retry):
    from app.api.routes.queue import retry_all_failed
    from app.database.models import MediaFile

    _file(db)
    db.query(MediaFile).filter(MediaFile.id == 1).update({"path": "/media/gone.mkv"})
    db.commit()
    _item(db, status="failed")

    assert retry_all_failed(db)["skipped"] == 1
    assert retry._calls == []


def test_the_retried_count_reflects_requeued_work_not_items_looped_over(db, retry):
    """
    The bug this counting was changed for. "retried" used to mean "every item
    _process_file did not raise on", so a settings change that turned most
    failures into no-ops still reported all of them as requeued and the queue
    then showed a fraction of that.
    """
    from app.api.routes.queue import retry_all_failed

    for i in (1, 2, 3, 4):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status="failed")
    retry._outcomes["/media/f2.mkv"] = "skipped"
    retry._outcomes["/media/f3.mkv"] = "skipped"
    retry._outcomes["/media/f4.mkv"] = "manual_review"

    result = retry_all_failed(db)

    assert result["retried"] == 1
    assert result["skipped"] == 2
    assert result["manual_review"] == 1


def test_manual_review_outcomes_are_reported_separately(db, retry):
    """
    Not finished — waiting on the user. Folding them into either other count
    would hide that, and a retry that moved items to Review used to look like
    it had done nothing.
    """
    from app.api.routes.queue import retry_all_failed

    _file(db)
    _item(db, status="failed")
    retry._outcomes["/media/f1.mkv"] = "manual_review"

    result = retry_all_failed(db)

    assert result["manual_review"] == 1
    assert result["retried"] == 0
    assert result["skipped"] == 0


def test_one_bad_file_does_not_abandon_the_rest_of_the_batch(db, retry):
    """
    Mirrors scan_library's own per-file protection. Without it, one raising
    file kills the request with a 500 and silently abandons every item queued
    behind it, with no indication of where the batch stopped.
    """
    from app.api.routes.queue import retry_all_failed

    for i in (1, 2, 3):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status="failed")
    retry._outcomes["/media/f2.mkv"] = "raise"

    result = retry_all_failed(db)

    assert [c["path"] for c in retry._calls] == [
        "/media/f1.mkv", "/media/f2.mkv", "/media/f3.mkv"
    ], "the batch stopped at the failing file"
    assert result["retried"] == 2
    assert len(result["errors"]) == 1
    assert result["errors"][0]["path"] == "/media/f2.mkv"


# ── The queue list ───────────────────────────────────────────────────────────

def test_the_queue_lists_every_waiting_item_and_nothing_finished(db):
    """
    What waits for the worker, what it is running, and what waits for a
    person on the Review page. A finished item is History's, and a cancelled
    one is how Skip, Clear Queue and Abort leave a job: none is waiting.
    """
    from app.api.routes.queue import list_queue

    statuses = ("pending", "processing", "manual_review",
                "success", "failed", "skipped", "cancelled", "dry_run")
    for n, status in enumerate(statuses, start=1):
        _file(db, file_id=n)
        _item(db, item_id=n, file_id=n, status=status)

    listed = sorted(i["status"] for i in list_queue(db=db))

    assert listed == ["manual_review", "pending", "processing"]


def test_the_queue_lists_reviews_after_what_runs_next_and_before_held_files(db):
    """
    Whatever their priority. Neither a review nor a held file is what runs
    next, and a review waits on whoever is looking at the screen, where a
    held file waits on a download. The priorities here would interleave all
    three if the list went by priority alone.
    """
    from app.api.routes.queue import list_queue

    rows = (("held",      "pending",       0, True),
            ("review A",  "manual_review", 1, False),
            ("next A",    "pending",       2, False),
            ("review B",  "manual_review", 3, False),
            ("next B",    "pending",       4, False))
    for n, (name, status, priority, held) in enumerate(rows, start=1):
        _file(db, file_id=n)
        _item(db, item_id=n, file_id=n, status=status, priority=priority,
              held_for_links=held, reason=name)

    listed = [i["reason"] for i in list_queue(db=db)]

    assert listed == ["next A", "next B", "review A", "review B", "held"]


def _statements_to_list(db):
    """
    How many SQL statements list_queue sends for what is waiting now. Listed
    through a session of its own: the one that wrote the rows holds every
    file already, and a lazy load finds a file there without asking the
    database.
    """
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from app.api.routes.queue import list_queue

    engine = db.get_bind()
    sent = []

    def count(*_args):
        sent.append(1)

    event.listen(engine, "before_cursor_execute", count)
    try:
        with Session(bind=engine) as fresh:
            paths = [i["file"]["path"] for i in list_queue(db=fresh)]
    finally:
        event.remove(engine, "before_cursor_execute", count)
    return len(sent), paths


def test_the_queue_list_costs_the_same_queries_however_long_it_is(db):
    """
    Files in review stay in the list until someone answers them, so it can be
    thousands of rows long for good, and the dashboard asks for it again
    during every scan. Loading each row's file on its own made that a query
    per row.
    """
    _file(db, file_id=1)
    _item(db, item_id=1, file_id=1, status="manual_review")
    one, _ = _statements_to_list(db)

    for n in range(2, 21):
        _file(db, file_id=n)
        _item(db, item_id=n, file_id=n, status="manual_review")
    twenty, paths = _statements_to_list(db)

    assert paths == [f"/media/f{n}.mkv" for n in range(1, 21)]
    assert twenty == one


# ── _serialize ───────────────────────────────────────────────────────────────

def test_a_serialised_item_carries_its_file_details(db):
    from app.api.routes.queue import _serialize

    _file(db)
    item = _item(db, status="pending", reason="drop 2 audio tracks")

    out = _serialize(item)

    assert out["id"] == 1
    assert out["status"] == "pending"
    assert out["reason"] == "drop 2 audio tracks"
    assert out["file"]["filename"] == "f1.mkv"
    assert out["file"]["container"] == "mkv"


def test_an_item_whose_media_row_is_gone_serialises_with_a_null_file(db):
    """
    The UI renders this. Raising here would take out the whole list endpoint
    because of one orphaned row.
    """
    from app.api.routes.queue import _serialize
    from app.database.models import QueueItem

    _file(db)
    _item(db, status="pending")
    db.query(QueueItem).filter(QueueItem.id == 1).update({"file_id": 4242})
    db.commit()

    out = _serialize(db.get(QueueItem, 1))

    assert out["file"] is None


def test_flagged_subtitles_are_parsed_from_json(db):
    from app.api.routes.queue import _serialize

    _file(db)
    item = _item(db, status="manual_review",
                 review_subtitles=json.dumps([{"stream_index": 3,
                                               "codec": "hdmv_pgs_subtitle"}]))

    out = _serialize(item)

    assert out["flagged_subtitles"] == [{"stream_index": 3,
                                         "codec": "hdmv_pgs_subtitle"}]


def test_unparseable_flagged_subtitles_degrade_to_null(db):
    """
    Corrupt bookkeeping must not break the queue view — the item still needs
    to be visible so the user can dismiss it.
    """
    from app.api.routes.queue import _serialize

    _file(db)
    item = _item(db, status="manual_review", review_subtitles="{not json")

    assert _serialize(item)["flagged_subtitles"] is None


def test_planned_actions_are_omitted_unless_asked_for(db):
    """
    The list endpoints serialise every item; loading each one's actions would
    be a query per row.
    """
    from app.api.routes.queue import _serialize

    _file(db)
    item = _item(db, status="pending")

    assert "planned_actions" not in _serialize(item)
    assert _serialize(item, include_actions=True)["planned_actions"] == []


def test_planned_actions_are_returned_in_order(db):
    from app.api.routes.queue import _serialize
    from app.database.models import PlannedAction

    _file(db)
    item = _item(db, status="pending")
    for order in (2, 0, 1):
        db.add(PlannedAction(queue_item_id=1, order=order,
                             action_type="drop_track",
                             description=f"step {order}",
                             track_type="audio", stream_index=order))
    db.commit()
    db.refresh(item)

    actions = _serialize(item, include_actions=True)["planned_actions"]

    assert [a["order"] for a in actions] == [0, 1, 2]


def test_missing_timestamps_serialise_as_null_rather_than_raising(db):
    from app.api.routes.queue import _serialize

    _file(db)
    item = _item(db, status="pending")

    out = _serialize(item)

    assert out["started_at"] is None
    assert out["completed_at"] is None
    assert out["created_at"] is not None


# ── worker._claim_next ───────────────────────────────────────────────────────
#
# Found by an independent mutation audit (Phase 1): `grep -rn "_claim_next"
# tests/` returned nothing, and both reversing the claim order and inverting
# the pending filter survived the entire 662-test suite.
#
# This lives here rather than in a worker test file because it is the
# consumption end of the prioritize feature tested above: prioritize_item's
# effect on ordering was pinned at the route level and then never verified at
# the point where the ordering is actually read.

@pytest.fixture
def claim(db, monkeypatch):
    """Bind worker.SessionLocal to the test's own session, unclosed."""
    from sqlalchemy.orm import sessionmaker

    import app.core.worker as worker

    monkeypatch.setattr(worker, "SessionLocal",
                        sessionmaker(bind=db.get_bind()))
    return worker


def test_an_empty_queue_claims_nothing(claim):
    assert claim._claim_next() is None


def test_only_pending_items_are_claimable(claim, db):
    """
    The serious one. Claiming a "processing" item re-runs a job already
    executing; claiming "success" reprocesses a finished file; claiming
    "manual_review" bypasses the gate the user has not answered yet.
    """
    for i, status in enumerate(["processing", "success", "failed",
                                "manual_review", "cancelled", "dry_run"], 1):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status=status)

    assert claim._claim_next() is None, (
        "the worker claimed a job that was not pending — it will re-run "
        "finished or in-flight work"
    )


def test_the_lowest_priority_number_is_claimed_first(claim, db):
    """
    Priority ascends: lower wins. This is what prioritize_item manipulates,
    and reversing it would make "move to top" mean "move to bottom".
    """
    for i, priority in enumerate([5, 1, 9], 1):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status="pending", priority=priority)

    assert claim._claim_next() == 2


def test_ties_are_broken_by_the_oldest_item(claim, db):
    """FIFO within a priority band, so equal-priority work cannot starve."""
    from datetime import datetime, timedelta

    base = datetime(2026, 1, 1, 12, 0, 0)
    for i, offset in enumerate([2, 0, 1], 1):
        _file(db, file_id=i)
        _item(db, item_id=i, file_id=i, status="pending", priority=5,
              created_at=base + timedelta(minutes=offset))

    assert claim._claim_next() == 2


def test_priority_outranks_age(claim, db):
    """A prioritised item jumps the queue even if it is the newest."""
    from datetime import datetime, timedelta

    base = datetime(2026, 1, 1, 12, 0, 0)
    _file(db, file_id=1)
    _item(db, item_id=1, file_id=1, status="pending", priority=5,
          created_at=base)
    _file(db, file_id=2)
    _item(db, item_id=2, file_id=2, status="pending", priority=4,
          created_at=base + timedelta(hours=1))

    assert claim._claim_next() == 2


def test_claiming_marks_the_item_processing_and_stamps_started_at(claim, db):
    """
    The claim has to be recorded, or the next tick claims the same row again
    and two workers process one file concurrently.
    """
    from app.database.models import QueueItem

    _file(db)
    _item(db, status="pending")

    claim._claim_next()

    db.expire_all()
    row = db.get(QueueItem, 1)
    assert row.status == "processing"
    assert row.started_at is not None


def test_a_claimed_item_is_not_claimed_twice(claim, db):
    _file(db)
    _item(db, status="pending")

    assert claim._claim_next() == 1
    assert claim._claim_next() is None, "the same job was claimed twice"


# ── A job that stops waiting while it is being claimed ───────────────────────
#
# The claim selects a job and then updates it, and the two are separate
# moments: the driver starts a transaction only at the UPDATE. Both tests
# below change the selected job from a second session in that gap, from a
# hook on the claim's own thread, so the interleaving is exact with no
# threads of their own.

@pytest.fixture
def claim_on_file(tmp_path, monkeypatch):
    """
    The claim against a file-backed database in WAL mode, as the app's engine
    runs it. The `db` engine above is in memory and its pool gives every
    session on a thread the same connection, so a second session there
    cannot commit between the claim's SELECT and its UPDATE.
    """
    from types import SimpleNamespace

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.core.worker as worker
    from app.database.models import Base
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(create_engine(
        f"sqlite:///{tmp_path / 'claim.db'}",
        connect_args={"check_same_thread": False, "timeout": 30}))
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(worker, "SessionLocal", factory)

    with factory() as db:
        # Job 1 is ahead of job 2, so job 1 is the one the claim selects.
        for n, priority in ((1, 1), (2, 5)):
            _file(db, file_id=n)
            _item(db, item_id=n, file_id=n, status="pending", priority=priority)
    return SimpleNamespace(engine=engine, Session=factory, worker=worker)


def _before_the_claims_update(engine, action):
    """
    Run action once, just before the claim's first UPDATE: after it has
    selected its job and before it has claimed it. Returns a list that holds
    the statement once the hook has fired.
    """
    from sqlalchemy import event

    fired = []

    def hook(conn, cursor, statement, parameters, context, executemany):
        if not fired and statement.lstrip().upper().startswith("UPDATE QUEUE_ITEMS"):
            fired.append(statement)
            action()
    event.listen(engine, "before_cursor_execute", hook)
    return fired


def test_a_job_deleted_while_it_is_claimed_gives_way_to_the_next(claim_on_file, caplog):
    """
    A language answer deletes the file's waiting job and probes the file
    before it commits, so the claim could select a job that was gone by the
    time its UPDATE ran. The UPDATE matched nothing, the claim logged
    "Failed to claim next job" with a StaleDataError and returned None, and
    the worker loop read None as an empty queue: with auto-start off it
    paused with work still waiting.
    """
    import logging

    from app.database.models import QueueItem

    rig = claim_on_file

    def delete_job_1():
        with rig.Session() as other:
            other.query(QueueItem).filter(QueueItem.id == 1).delete()
            other.commit()
    fired = _before_the_claims_update(rig.engine, delete_job_1)

    caplog.set_level(logging.INFO)
    claimed = rig.worker._claim_next()

    assert fired, "the claim never reached its UPDATE"
    assert claimed == 2, f"claimed {claimed!r} instead of the next job"
    with rig.Session() as db:
        assert db.get(QueueItem, 1) is None
        job = db.get(QueueItem, 2)
        assert job.status == "processing"
        assert job.started_at is not None
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR], (
        "a job that stopped waiting was logged as a failed claim")


def test_a_job_cancelled_while_it_is_claimed_stays_cancelled(claim_on_file):
    """
    Cancel checks that the job is waiting and then marks it cancelled. A
    claim that had already selected it set it back to processing over the
    cancel, and the job ran though Cancel had reported success.
    """
    from app.api.routes.queue import cancel_item
    from app.database.models import QueueItem

    rig = claim_on_file

    def cancel_job_1():
        with rig.Session() as other:
            assert cancel_item(1, other) == {"success": True}
    fired = _before_the_claims_update(rig.engine, cancel_job_1)

    claimed = rig.worker._claim_next()

    assert fired, "the claim never reached its UPDATE"
    assert claimed == 2, f"claimed {claimed!r} instead of the next job"
    with rig.Session() as db:
        cancelled = db.get(QueueItem, 1)
        assert cancelled.status == "cancelled", "the cancelled job was claimed"
        assert cancelled.completed_at is not None
        assert db.get(QueueItem, 2).status == "processing"


def test_a_cancel_landing_just_after_the_claim_is_refused(claim_on_file):
    """
    The other order. Cancel read the job as waiting, the worker claimed it,
    and Cancel's write, by id alone, then marked the running job cancelled:
    Cancel replied success, the job ran anyway, and while it ran History
    offered Retry and Dismiss on its row. Cancel is now refused, as it is
    for a job already running when it checks.

    The claim runs from a hook just after Cancel reads the job, on Cancel's
    own thread. Cancel takes no lock, so nothing here waits on anything.
    """
    from fastapi import HTTPException
    from sqlalchemy import event

    from app.api.routes.queue import cancel_item
    from app.database.models import MediaFile, QueueItem

    rig = claim_on_file
    started, claimed = [], []

    def claim_after_cancels_read(conn, cursor, statement, parameters, context, executemany):
        # The claim's own SELECT comes through here as well.
        if (not started and statement.lstrip().upper().startswith("SELECT")
                and "FROM queue_items" in statement):
            started.append(statement)
            claimed.append(rig.worker._claim_next())
    event.listen(rig.engine, "after_cursor_execute", claim_after_cancels_read)
    try:
        with rig.Session() as db:
            try:
                reply = cancel_item(1, db)
            except HTTPException as refused:
                reply = refused
    finally:
        event.remove(rig.engine, "after_cursor_execute", claim_after_cancels_read)

    assert claimed == [1], f"the claim took {claimed}, not the job Cancel read"
    with rig.Session() as db:
        job, media = db.get(QueueItem, 1), db.get(MediaFile, 1)
        assert job.status == "processing", "the running job was marked cancelled"
        assert job.completed_at is None
        assert (media.status, media.size, media.mtime) == ("queued", REAL_SIZE, REAL_MTIME), (
            "the running job's file was reset as if it had been cancelled")
    assert isinstance(reply, HTTPException), f"Cancel replied {reply!r}"
    assert reply.status_code == 400
    assert "processing" in reply.detail, reply.detail


def test_a_job_claimed_while_the_queue_is_cleared_keeps_its_file(claim_on_file):
    """
    Clear Queue read the pending jobs' files, then cancelled the jobs and
    marked those files skipped with the scan sentinels. A claim between the
    read and the cancel left job 1 running while its file was marked
    skipped, and a failed job leaves the sentinels in place.

    The claim starts on a thread of its own just after Clear Queue's first
    statement and is given two seconds, which it needed only milliseconds
    of when nothing held the write lock. Whichever way it goes, every
    running job's file must be as it was and every cancelled job's file
    reset.
    """
    import threading

    from sqlalchemy import event

    from app.api.routes.queue import clear_pending
    from app.database.models import MediaFile, QueueItem

    rig = claim_on_file
    fired, claimed = [], []
    claim = threading.Thread(target=lambda: claimed.append(rig.worker._claim_next()))

    def claim_after_clears_first_statement(conn, cursor, statement, parameters,
                                           context, executemany):
        if not fired and "queue_items" in statement:
            fired.append(statement)
            claim.start()
            claim.join(2)
    event.listen(rig.engine, "after_cursor_execute", claim_after_clears_first_statement)
    try:
        with rig.Session() as db:
            clear_pending(db)
    finally:
        event.remove(rig.engine, "after_cursor_execute", claim_after_clears_first_statement)
    claim.join(30)

    assert fired, "Clear Queue never touched the queue"
    assert not claim.is_alive(), "the claim never finished"
    with rig.Session() as db:
        for n in (1, 2):
            job, media = db.get(QueueItem, n), db.get(MediaFile, n)
            if job.status == "processing":
                assert (media.status, media.size, media.mtime) == (
                    "queued", REAL_SIZE, REAL_MTIME), (
                    f"job {n} is running and its file was reset as if cancelled")
            else:
                assert job.status == "cancelled", job.status
                assert (media.status, media.size, media.mtime) == ("skipped", -1, -1.0)
    assert claimed in ([None], [1]), claimed


# ── A review item with an explicit track list ────────────────────────────────
#
# The fixture the answer tests below build on. It used to belong to a section
# testing approve_manual_review's three outcomes; the endpoint is gone and
# those outcomes are pinned through the batch endpoint instead, where the
# page now sends them.

def _reviewable(db, *, path="/m/Show.mkv", container="mkv", tracks, flagged=None):
    """
    A manual_review item with an explicit track list, flagged for its subtitle
    tracks unless `flagged` says otherwise.

    An answer has to name exactly the tracks the review was raised for, so a
    fixture that flags nothing cannot be answered at all.
    """
    from app.database.models import MediaFile, QueueItem, Track

    mf = MediaFile(id=1, path=path, filename=path.rsplit("/", 1)[-1],
                   directory="/m", size=1, mtime=1.0, container=container,
                   video_codec="h264")
    db.add(mf)
    db.commit()
    for si, tt, codec, lang in tracks:
        db.add(Track(file_id=1, stream_index=si, track_type=tt, codec=codec,
                     language=lang, channels=2, is_default=False,
                     is_forced=False, is_hearing_impaired=False, is_dub=False))
    db.commit()
    flagged_streams = (flagged if flagged is not None
                       else [si for si, tt, *_ in tracks if tt == "subtitle"])
    by_stream = {si: (codec, lang) for si, tt, codec, lang in tracks}
    qi = QueueItem(
        id=1, file_id=1, status="manual_review", is_dry_run=False,
        reason="needs review", review_reason="font_attachments",
        review_subtitles=json.dumps([
            {"stream_index": si,
             "codec": by_stream.get(si, ("ass", "eng"))[0],
             "language": by_stream.get(si, ("ass", "eng"))[1],
             "is_forced": False, "title": None, "reason": "styled"}
            for si in flagged_streams
        ]),
    )
    db.add(qi)
    db.commit()
    return mf, qi


# ── The extract answer ───────────────────────────────────────────────────────
#
# "extract" joins keep and remove. It is refused where it would be accepted
# and then not carried out: on a stream the extraction branch cannot take, and
# on a review raised by a failed extraction, where extracting again repeats
# the failure and sends the job straight back to review.
#
# Six mutants, each run against the whole suite before these tests existed,
# and all six survived: rejecting extract outright, dropping the codec check,
# checking image codecs instead of extractable ones, accepting a stream with
# no stored track, dropping the encoding-review check, and applying that check
# to keep and remove as well. Each is killed below.
#
# They were written against the single-item endpoint, which the page no longer
# has: the rules moved into the one path both endpoints shared, and these
# follow the answer to where it is sent from now.

_EXTRACTABLE_REVIEW = [
    (0, "video", "h264", None),
    (1, "audio", "aac", "eng"),
    (2, "subtitle", "ass", "eng"),
]


def _stored_answers(db, media, attr="subtitle_overrides"):
    """
    The file's stored answers, resolved against its tracks.

    They are keyed by a track descriptor, so a test reads them the way the
    decision engine does rather than by matching the key format.
    """
    from app.core.scanner import (_load_track_answers, _track_to_dict,
                                  resolve_track_answers)
    from app.database.models import Track

    tracks = [_track_to_dict(t) for t in
              db.query(Track).filter(Track.file_id == media.id).all()]
    return resolve_track_answers(_load_track_answers(media, attr), tracks)


def test_an_extract_answer_is_stored_and_queues_the_extraction(db):
    from app.database.models import PlannedAction, QueueItem

    media, _ = _reviewable(db, tracks=_EXTRACTABLE_REVIEW)

    result = _apply(db, files=[(1, {2: "extract"})])

    db.expire_all()
    assert result["errors"] == []
    assert _stored_answers(db, media) == {2: "extract"}
    assert db.get(QueueItem, 1).status == "pending"
    planned = db.query(PlannedAction).filter(PlannedAction.queue_item_id == 1).all()
    assert ("extract_subtitle", 2) in [(a.action_type, a.stream_index) for a in planned]


@pytest.mark.parametrize("stream_index", [3, 4], ids=["pgs", "webvtt"])
def test_extract_is_refused_where_there_is_nothing_to_extract(db, stream_index):
    """
    PGS is a bitmap and webvtt is text the extraction branch does not handle.
    The decision engine ignores either answer, so accepting one would report a
    choice that was never applied.
    """
    from app.database.models import QueueItem

    _reviewable(db, tracks=_EXTRACTABLE_REVIEW + [
        (3, "subtitle", "hdmv_pgs_subtitle", "eng"),
        (4, "subtitle", "webvtt", "eng"),
    ])
    answers = {2: "keep", 3: "keep", 4: "keep"}
    answers[stream_index] = "extract"

    result = _apply(db, files=[(1, answers)])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [1]
    assert db.get(QueueItem, 1).status == "manual_review"


def test_an_answer_for_a_flagged_track_the_file_no_longer_has_is_refused(db):
    """
    The review names a stream the file's tracks do not: it was re-probed and
    the review has not caught up. The answer matches what the page was shown,
    so it gets past the flagged-track check, and there is still nothing to
    tie it to.
    """
    from app.database.models import QueueItem

    _reviewable(db, tracks=_EXTRACTABLE_REVIEW, flagged=[2, 9])

    result = _apply(db, files=[(1, {2: "keep", 9: "keep"})])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [1]
    assert db.get(QueueItem, 1).status == "manual_review"


def _encoding_review(db):
    """A review raised by a failed extraction, on a track that is otherwise extractable."""
    media, item = _reviewable(db, tracks=[
        (0, "video", "h264", None),
        (1, "audio", "aac", "eng"),
        (2, "subtitle", "subrip", "eng"),
    ])
    item.review_reason = "subtitle_encoding"
    db.commit()
    return media, item


def test_extract_is_refused_on_a_review_raised_by_a_failed_extraction(db):
    """
    subrip passes the codec check, so only the review's cause refuses this.
    The job would run the same extraction, fail the same way, and come
    straight back here.
    """
    _encoding_review(db)

    result = _apply(db, files=[(1, {2: "extract"})])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [1]


@pytest.mark.parametrize("choice", ["keep", "remove"])
def test_keep_and_remove_still_answer_a_failed_extraction(db, choice):
    """The only two ways out of that review, so refusing Extract must not reach them."""
    media, _ = _encoding_review(db)

    _apply(db, files=[(1, {2: choice})])

    db.expire_all()
    assert _stored_answers(db, media) == {2: choice}


# ── Stats: the Review badge's backlog ────────────────────────────────────────
#
# The Review tab badge was review.length — manual-review QueueItems only —
# so it read zero while the Audio and Subtitle Language Review sections had
# rows waiting. A file can carry a language flag without ever entering
# manual review: one undefined audio track under a threshold of two, or an
# undefined subtitle that gets extracted. queue_stats now reports that
# backlog so the badge can include it.

def _audio_flag(db, flag_id=1, file_id=1, stream_index=1):
    from app.database.models import AudioLanguageFlag

    f = AudioLanguageFlag(id=flag_id, file_id=file_id,
                          stream_index=stream_index, detected_language="und")
    db.add(f)
    db.commit()
    return f


def _subtitle_flag(db, flag_id=1, file_id=1, stream_index=2):
    from app.database.models import SubtitleLanguageFlag

    f = SubtitleLanguageFlag(id=flag_id, file_id=file_id,
                             stream_index=stream_index, detected_language="und")
    db.add(f)
    db.commit()
    return f


def test_stats_reports_the_language_review_backlog(db):
    from app.api.routes.queue import queue_stats

    _file(db)
    _audio_flag(db)
    _subtitle_flag(db, flag_id=2)
    _subtitle_flag(db, flag_id=3, stream_index=3)

    stats = queue_stats(db=db)

    assert stats["language_review"] == {"audio": 1, "subtitle": 2}


def test_stats_counts_flags_not_the_files_they_sit_on(db):
    """Three flags on one file are three answers the user still owes."""
    from app.api.routes.queue import queue_stats

    _file(db)
    _subtitle_flag(db, flag_id=1, stream_index=2)
    _subtitle_flag(db, flag_id=2, stream_index=3)
    _subtitle_flag(db, flag_id=3, stream_index=4)

    assert queue_stats(db=db)["language_review"]["subtitle"] == 3


def test_stats_reports_an_empty_backlog_as_zero_not_a_missing_key(db):
    """
    The UI adds these to review.length. A missing key would read as NaN and
    blank the badge, which is the failure this endpoint exists to prevent.
    """
    from app.api.routes.queue import queue_stats

    stats = queue_stats(db=db)

    assert stats["language_review"] == {"audio": 0, "subtitle": 0}


def test_stats_keeps_queue_statuses_out_of_the_language_review_key(db):
    """
    Statuses stay top-level and the backlog stays nested, so a caller
    walking this dict as a status map cannot mistake a flag count for one.
    """
    from app.api.routes.queue import queue_stats

    _file(db)
    _item(db, status="manual_review")
    _audio_flag(db)

    stats = queue_stats(db=db)

    assert stats["manual_review"] == 1
    assert "audio" not in stats
    assert "subtitle" not in stats
    assert stats["language_review"]["audio"] == 1


# ── Acknowledged undefined-audio thresholds ──────────────────────────────────
#
# Approving a threshold review sets und_audio_threshold_acknowledged and
# nothing ever set it back. The file is exempt from the gate for good, and
# until these endpoints there was no way to see that, let alone undo it.
#
# It matters because the Approve button used to claim it would process the
# file, which was wrong whenever nothing else needed doing. So an unknown
# number of these were given on a false description.

def _ack_file(db, file_id, path, acknowledged=True, status="skipped"):
    from app.database.models import MediaFile

    m = MediaFile(id=file_id, path=path, filename=path.rsplit("/", 1)[-1],
                  directory="/media/tv", size=5000, mtime=1_700_000_000.0,
                  container="mkv", status=status,
                  und_audio_threshold_acknowledged=acknowledged)
    db.add(m)
    db.commit()
    return m


# The list endpoint goes through TestClient rather than being called
# directly, following test_subtitle_language_review: FastAPI applies Query()
# constraints while parsing a REQUEST, and a direct Python call bypasses
# them entirely — the bound on `limit` would be untested no matter what the
# signature said. That bound is the point of paginating this at all.

def _threadsafe_db():
    """
    The `db` fixture's plain sqlite:// engine cannot be shared with
    TestClient: the request runs on another thread, takes its own
    connection, and finds no tables. conftest.memory_engine exists for this.
    """
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _ack_client(db):
    from fastapi import FastAPI
    from starlette.testclient import TestClient

    from app.api.routes import queue as queue_routes

    app = FastAPI()
    app.include_router(queue_routes.router)
    # Keyed on the object the route closed over, not on an import of get_db
    # from app.database.session — see the note in
    # test_subtitle_language_review, where the equivalent-looking version
    # silently ran against the real database.
    app.dependency_overrides[queue_routes.get_db] = lambda: db
    return TestClient(app)


def test_acknowledged_lists_only_exempted_files():
    db = _threadsafe_db()
    _ack_file(db, 1, "/media/tv/A.mkv", acknowledged=True)
    _ack_file(db, 2, "/media/tv/B.mkv", acknowledged=False)

    out = _ack_client(db).get("/api/queue/acknowledged").json()

    assert out["total"] == 1
    assert [f["path"] for f in out["files"]] == ["/media/tv/A.mkv"]


def test_acknowledged_reports_the_full_total_not_the_page():
    """The count drives a UI control, so it must describe the backlog."""
    db = _threadsafe_db()
    for i in range(1, 6):
        _ack_file(db, i, f"/media/tv/{i}.mkv")

    out = _ack_client(db).get("/api/queue/acknowledged?limit=2").json()

    assert out["total"] == 5
    assert len(out["files"]) == 2


def test_acknowledged_rejects_an_unbounded_limit():
    """
    Unbounded, limit=-1 reaches SQLAlchemy's .limit(), which reads a
    negative as no limit at all — one request returning every exempted file
    in the library. The same hole the language lists already had.
    """
    db = _threadsafe_db()
    _ack_file(db, 1, "/media/tv/A.mkv")

    assert _ack_client(db).get("/api/queue/acknowledged?limit=-1").status_code == 422
    assert _ack_client(db).get("/api/queue/acknowledged?limit=99999").status_code == 422


def test_clearing_lets_the_file_face_the_threshold_again(db):
    from app.api.routes.queue import ClearAcknowledgedRequest, clear_acknowledged
    from app.database.models import MediaFile

    _ack_file(db, 1, "/media/tv/A.mkv")

    out = clear_acknowledged(ClearAcknowledgedRequest(file_ids=[1]), db=db)

    assert out["cleared"] == 1
    assert db.get(MediaFile, 1).und_audio_threshold_acknowledged is False


def test_clearing_also_invalidates_the_scan_stamp(db):
    """
    The half that is easy to forget. Clearing the column alone changes
    nothing a user can see: the file's bytes are untouched, so the delta
    scan finds size and mtime identical, returns early, and analyze_file is
    never called. The acknowledgement would be gone and the file would
    still never come back.
    """
    from app.api.routes.queue import ClearAcknowledgedRequest, clear_acknowledged
    from app.database.models import MediaFile

    _ack_file(db, 1, "/media/tv/A.mkv")

    clear_acknowledged(ClearAcknowledgedRequest(file_ids=[1]), db=db)

    media = db.get(MediaFile, 1)
    assert media.size == -1
    assert media.mtime == -1.0
    # The same check scanner.py makes, against the real on-disk values.
    assert not (media.size == 5000 and abs(media.mtime - 1_700_000_000.0) < 1.0)


def test_clearing_touches_only_the_files_named(db):
    """
    A mutant that ignores file_ids and clears the table passes any test that
    only checks the named file, so the untouched one is asserted too.
    """
    from app.api.routes.queue import ClearAcknowledgedRequest, clear_acknowledged
    from app.database.models import MediaFile

    _ack_file(db, 1, "/media/tv/A.mkv")
    _ack_file(db, 2, "/media/tv/B.mkv")

    clear_acknowledged(ClearAcknowledgedRequest(file_ids=[1]), db=db)

    other = db.get(MediaFile, 2)
    assert other.und_audio_threshold_acknowledged is True
    assert other.size == 5000
    assert other.mtime == 1_700_000_000.0


def test_clearing_an_unknown_id_does_not_fail_the_rest(db):
    """
    Driven by a multi-select whose list may have moved under the user.
    Failing the whole call because one row went stale is worse than saying
    which one did.
    """
    from app.api.routes.queue import ClearAcknowledgedRequest, clear_acknowledged
    from app.database.models import MediaFile

    _ack_file(db, 1, "/media/tv/A.mkv")

    out = clear_acknowledged(ClearAcknowledgedRequest(file_ids=[1, 999]), db=db)

    assert out["cleared"] == 1
    assert out["missing"] == [999]
    assert db.get(MediaFile, 1).und_audio_threshold_acknowledged is False


def test_clearing_a_file_that_was_never_acknowledged_counts_nothing(db):
    """"cleared" describes work done, not ids received. Nor is the file marked
    to be looked at again after its job."""
    from app.api.routes.queue import ClearAcknowledgedRequest, clear_acknowledged
    from app.database.models import MediaFile

    _ack_file(db, 1, "/media/tv/A.mkv", acknowledged=False)

    out = clear_acknowledged(ClearAcknowledgedRequest(file_ids=[1]), db=db)

    assert out["cleared"] == 0
    assert out["missing"] == []
    assert not db.get(MediaFile, 1).reevaluate_after_job


def test_acknowledged_is_not_swallowed_by_the_item_id_route():
    """
    /{item_id} is declared in the same router and FastAPI matches in
    declaration order, so with /acknowledged below it the path resolves to
    the item lookup, which tries to read "acknowledged" as an int and
    returns 422. The OpenAPI schema lists the route either way — it is
    registered, just unreachable — so nothing but a real request catches it.
    """
    db = _threadsafe_db()
    _ack_file(db, 1, "/media/tv/A.mkv")

    r = _ack_client(db).get("/api/queue/acknowledged")

    assert r.status_code == 200
    assert "total" in r.json()


# ── What the page no longer calls ────────────────────────────────────────────

@pytest.mark.parametrize("path, method", [
    ("/manual-review", "GET"),
    ("/resolve-subtitles-bulk", "POST"),
    ("/resolve-fonts-bulk", "POST"),
    ("/{item_id}/approve", "POST"),
    ("/{item_id}/resolve-subtitles", "POST"),
], ids=["the old list", "resolve subtitles in bulk", "resolve fonts in bulk",
        "approve", "resolve one item"])
def test_the_retired_review_routes_are_gone(path, method):
    """
    The page answers a card at a time through /review/apply now, and every
    one of these went with the flow that called it: the unpaginated list the
    page no longer loads, the two library-wide resolvers one card replaces,
    Approve, which only ever answered a threshold hold the page no longer
    shows, and the single-item answer the batch endpoint covers.

    Pinned because a route outliving its caller is invisible: nothing fails,
    nothing 404s, and an endpoint nobody maintains stays reachable to
    anything that once knew its address.
    """
    from app.api.routes.queue import router

    live = {(r.path, m) for r in router.routes for m in getattr(r, "methods", [])}
    assert (path, method) not in live


# ── A page of review decisions, applied in one call ──────────────────────────
#
# Files are named by file_id: item ids do not survive staging, since
# answering an audio language deletes a file's items and re-runs the scan
# path. Everything below was run as a mutation against the whole 1567-test
# suite before these tests existed, and every one survived:
#
#   • one commit at the end instead of per file
#   • answers applied to a file whose flagged tracks have changed
#   • a file with nothing in review dropped without a word
#   • skips written by hand rather than through the shared transition
#   • skips not applied, or missing from the outcomes
#   • one refusal aborting the whole batch
#   • the request-level choice check dropped
#   • a file answered and skipped in the same request allowed
#   • any of the file's items taken, not only one in review

def _review_file(db, file_id, *, flagged, codec="ass", path=None):
    """A file waiting in review, flagged for the given subtitle streams."""
    from app.database.models import MediaFile, QueueItem, Track

    path = path or f"/m/Show {file_id}.mkv"
    mf = MediaFile(id=file_id, path=path, filename=path.rsplit("/", 1)[-1],
                   directory="/m", size=1, mtime=1.0, container="mkv",
                   video_codec="h264")
    db.add(mf)
    db.add(Track(file_id=file_id, stream_index=0, track_type="video", codec="h264"))
    db.add(Track(file_id=file_id, stream_index=1, track_type="audio",
                 codec="aac", language="eng"))
    for si in flagged:
        db.add(Track(file_id=file_id, stream_index=si, track_type="subtitle",
                     codec=codec, language="eng", title=f"Track {si}"))
    db.add(QueueItem(id=file_id, file_id=file_id, status="manual_review",
                     is_dry_run=False, reason="needs review",
                     review_reason="font_attachments",
                     review_subtitles=json.dumps(
                         [{"stream_index": si, "codec": codec,
                           "reason": "styled"} for si in flagged])))
    db.commit()
    return mf


def _apply(db, files=(), skips=()):
    from app.api.routes.queue import (ReviewApplyRequest, ReviewFileDecision,
                                      apply_review_decisions)

    return apply_review_decisions(
        ReviewApplyRequest(
            files=[ReviewFileDecision(file_id=fid, answers=answers)
                   for fid, answers in files],
            skips=list(skips),
        ),
        db,
    )


def test_each_file_lands_on_its_own_outcome(db):
    """
    Two files answered in one call, each re-decided on its own: removing the
    styled track leaves the first with a conversion to do, keeping it holds
    the second as MKV with nothing left to change. One call, two different
    outcomes, and the page builds one summary from them.
    """
    from app.database.models import QueueItem

    _review_file(db, 1, flagged=[2])
    _review_file(db, 2, flagged=[2])

    result = _apply(db, files=[(1, {2: "remove"}), (2, {2: "keep"})])

    assert result["errors"] == []
    assert [(o["file_id"], o["status"]) for o in result["outcomes"]] == [
        (1, "pending"), (2, "skipped"),
    ]
    assert db.get(QueueItem, 1).status == "pending"
    assert db.get(QueueItem, 2).status == "skipped"


def test_a_refusal_leaves_the_files_around_it_applied(db):
    """
    Committed per file. The middle file asks to extract a bitmap track,
    which cannot be done, and a page of decisions must not be lost because
    one of them was refused — the same reasoning retry_all_failed and the
    language apply already follow.
    """
    from app.database.models import QueueItem

    _review_file(db, 1, flagged=[2])
    _review_file(db, 2, flagged=[2], codec="hdmv_pgs_subtitle")
    _review_file(db, 3, flagged=[2])

    result = _apply(db, files=[(1, {2: "remove"}),
                               (2, {2: "extract"}),
                               (3, {2: "remove"})])

    assert [o["file_id"] for o in result["outcomes"]] == [1, 3]
    assert [e["file_id"] for e in result["errors"]] == [2]
    assert db.get(QueueItem, 1).status == "pending"
    assert db.get(QueueItem, 2).status == "manual_review"
    assert db.get(QueueItem, 3).status == "pending"


def test_a_skipped_file_is_cancelled_and_comes_back_on_the_next_scan(db):
    """
    Skip goes through the same transition as the Skip button: the status the
    Failed tab reads, a completed_at so the row does not sink to the bottom
    of it, the file's own status, and the scan-stamp reset that is the only
    reason a delta scan ever looks at the file again.
    """
    from app.database.models import MediaFile, QueueItem

    _review_file(db, 1, flagged=[2])

    result = _apply(db, skips=[1])

    item = db.get(QueueItem, 1)
    media = db.get(MediaFile, 1)
    assert [(o["file_id"], o["status"]) for o in result["outcomes"]] == [(1, "cancelled")]
    assert item.completed_at is not None
    assert (media.size, media.mtime, media.status) == (-1, -1.0, "skipped")


def test_a_file_with_nothing_in_review_is_reported(db):
    """
    Answered on another tab, or re-scanned out of review between the page
    loading and Apply. Reported as its own outcome rather than dropped: the
    summary would otherwise count decisions that were never recorded.
    """
    from app.database.models import QueueItem

    _review_file(db, 1, flagged=[2])
    _review_file(db, 2, flagged=[2])
    # File 2 left review while the page was open; file 9 does not exist.
    db.get(QueueItem, 2).status = "pending"
    db.commit()

    result = _apply(db, files=[(2, {2: "remove"})], skips=[9])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [2, 9]


def test_answers_for_tracks_that_have_changed_are_not_applied(db):
    """
    The file was re-probed since the page was served, so the card the user
    answered described a different set of tracks. Applying the part that
    still matches would record an answer to a question nobody was asked.
    """
    from app.database.models import QueueItem

    _review_file(db, 1, flagged=[2, 3])

    result = _apply(db, files=[(1, {2: "remove"})])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [1]
    assert db.get(QueueItem, 1).status == "manual_review"


def test_skipping_a_file_that_is_no_longer_in_review_leaves_its_job_alone(db):
    """
    Only an item in review can be answered or skipped here. A file that has
    already left review for the queue has a job waiting, and cancelling that
    is not what Skip on a review card means — the user skipped a question,
    not the work. Answers are protected by the flagged-track check above;
    a skip carries no tracks, so the lookup itself is what protects it.
    """
    from app.database.models import QueueItem

    _review_file(db, 1, flagged=[2])
    db.get(QueueItem, 1).status = "pending"
    db.commit()

    result = _apply(db, skips=[1])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [1]
    assert db.get(QueueItem, 1).status == "pending"


def test_a_choice_the_endpoint_does_not_have_fails_the_whole_request(db):
    """
    A caller that has built the request wrong, not one file's problem: it is
    refused before anything is written, so nothing is half-applied.
    """
    from app.database.models import QueueItem

    _review_file(db, 1, flagged=[2])
    _review_file(db, 2, flagged=[2])

    with pytest.raises(HTTPException) as exc:
        _apply(db, files=[(1, {2: "remove"}), (2, {2: "banana"})])

    assert exc.value.status_code == 400
    assert db.get(QueueItem, 1).status == "manual_review"


def test_a_file_answered_and_skipped_at_once_fails_the_whole_request(db):
    """Two contradictory decisions for one file — the page cannot mean both."""
    _review_file(db, 1, flagged=[2])

    with pytest.raises(HTTPException) as exc:
        _apply(db, files=[(1, {2: "remove"})], skips=[1])

    assert exc.value.status_code == 400


# ── The review page's cards ──────────────────────────────────────────────────
#
# One release of one show is one question asked about twelve files, so the
# page is paged by card, not by file: a page boundary through the middle of a
# card cannot be rendered honestly. Every mutation below survived the whole
# 1575-test suite before these tests existed:
#
#   • grouped on the directory alone, or on the signature alone
#   • the signature ignoring the reason, the language, or the font count
#   • headings matched by string prefix, or by the shortest scan path
#   • the fallback heading used even under a configured scan path
#   • the page limit ignored
#   • every file given the first file's stream numbers
#   • a row with nothing flagged listed as a card

def _waiting(db, file_id, path, flagged, *, fonts=0):
    """
    A file waiting in review, flagged as given: (stream, codec, lang,
    reason), or with the track's BCP 47 language as a fifth. A four-part
    entry has no language_ietf key at all, as a review raised before its
    entries recorded one.
    """
    from app.database.models import MediaFile, QueueItem

    def entry(si, codec, lang, reason, *ietf):
        e = {"stream_index": si, "codec": codec, "language": lang,
             "is_forced": False, "title": None, "reason": reason}
        if ietf:
            e["language_ietf"] = ietf[0]
        return e

    db.add(MediaFile(id=file_id, path=path, filename=path.rsplit("/", 1)[-1],
                     directory=path.rsplit("/", 1)[0], size=1, mtime=1.0,
                     container="mkv", font_attachments=fonts))
    db.add(QueueItem(id=file_id, file_id=file_id, status="manual_review",
                     review_reason="font_attachments",
                     review_subtitles=json.dumps(
                         [entry(*t) for t in flagged])))
    db.commit()


def _groups(db, *, limit=25, offset=0):
    """
    The handler, called with its paging spelled out: the defaults are Query
    objects, which only FastAPI fills in.
    """
    from app.api.routes.queue import list_review_groups

    return list_review_groups(limit=limit, offset=offset, db=db)


_ANIME = [(2, "ass", "jpn", "styled"), (3, "ass", "eng", "styled")]


def test_one_card_per_question_not_per_file(db):
    """
    Twelve episodes of one release are one question. The card carries every
    file, because the page stages one answer and applies it to all of them.
    """
    for n in (1, 2, 3):
        _waiting(db, n, f"/media/tv/Show/Season 1/ep0{n}.mkv", _ANIME, fonts=17)

    result = _groups(db)

    assert result["total_groups"] == 1
    assert result["total_files"] == 3
    (group,) = result["groups"]
    assert group["file_count"] == 3
    assert [t["language"] for t in group["tracks"]] == ["jpn", "eng"]


def test_two_releases_in_one_folder_are_two_cards(db):
    """
    A season folder holds what it holds. Episodes 11-12 also carrying a PGS
    commentary cannot share a card with 1-10: half the files would have no
    track for one of its toggles.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep11.mkv",
             _ANIME + [(4, "hdmv_pgs_subtitle", "eng", "image")], fonts=17)

    result = _groups(db)

    assert result["total_groups"] == 2
    assert [g["file_count"] for g in result["groups"]] == [1, 1]


@pytest.mark.parametrize("second, expected_groups", [
    ([(2, "ass", "jpn", "styled"), (3, "ass", "dut", "styled")], 2),
    ([(2, "ass", "jpn", "styled"), (3, "ass", "eng", "image")], 2),
    (_ANIME, 1),
], ids=["different language", "different reason", "identical"])
def test_the_signature_separates_different_questions(db, second, expected_groups):
    """
    Language is what makes two cards different questions — keeping a Japanese
    track and keeping an English one are not the same decision — and the
    reason is what decides the choices a track is offered.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep02.mkv", second, fonts=17)

    assert _groups(db)["total_groups"] == expected_groups


def test_the_font_count_separates_two_otherwise_identical_cards(db):
    """
    Keeping a styled track costs the styling only where there are fonts to
    lose, so the outcome differs and the files are not one question.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep02.mkv", _ANIME, fonts=0)

    assert _groups(db)["total_groups"] == 2


def test_two_folders_that_read_alike_never_merge(db):
    """
    The heading is display only. Two shows under different roots can render
    the same two segments, and merging them would offer one answer for files
    that have nothing to do with each other.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME)
    _waiting(db, 2, "/mnt/old/Show/Season 1/ep01.mkv", _ANIME)

    result = _groups(db)

    assert result["total_groups"] == 2
    assert {g["heading"] for g in result["groups"]} == {"Show / Season 1"}


@pytest.mark.parametrize("scan_paths, path, heading", [
    (["/media/tv"], "/media/tv/Show/Season 1/ep.mkv", "Show / Season 1"),
    (["/media", "/media/tv"], "/media/tv/Show/Season 1/ep.mkv", "Show / Season 1"),
    (["/media"], "/media/tv/Show/Season 1/ep.mkv", "tv / Show / Season 1"),
    (["/media/tv"], "/media/tvshows/Show/Season 1/ep.mkv", "Show / Season 1"),
    (["/media/movies"], "/media/movies/The Movie/movie.mkv", "The Movie"),
    ([], "/media/tv/Show/Season 1/ep.mkv", "Show / Season 1"),
    ([], "/downloads/movie.mkv", "downloads"),
], ids=["under its root", "longest root wins", "broader root", "not a component",
        "film under its root", "no roots at all", "outside every root"])
def test_the_heading_comes_from_the_library_root(db, scan_paths, path, heading):
    """
    Longest match, by whole components. Any other rule rewrites every heading
    the day someone adds a broader library root, and /media/tv is not the
    root of /media/tvshows however the strings compare.
    """
    from app.database.session import update_app_setting

    update_app_setting(db, "scan_paths", scan_paths)
    _waiting(db, 1, path, _ANIME)

    assert _groups(db)["groups"][0]["heading"] == heading


# ── A track's region on the card ──────────────────────────────────────────────
#
# One release's Latin American and Spanish subtitles read as the same line
# on the card, and two episodes carrying them in opposite order were one
# card, so its first Keep kept a different region in each file. Verified by
# mutation, 4 applied, 4 killed. Each survived this file, the only one that
# reaches this code, before these existed:
#
#   • no region given to the card
#   • any tag given as the region, a bare "es" or "en" too
#   • the signature ignoring the region
#   • a region slot in every signature, which gave every card a new key

_ES = [(2, "ass", "spa", "styled", "es-419"), (3, "ass", "spa", "styled", "es-ES")]
_ES_SWAPPED = [(2, "ass", "spa", "styled", "es-ES"), (3, "ass", "spa", "styled", "es-419")]


@pytest.mark.parametrize("tag, shown", [
    ("es-419", "es-419"),
    ("zh-Hant", "zh-Hant"),
    ("es", None),
    ("und", None),
    ("", None),
    (None, None),
], ids=["region", "script", "bare", "und", "none recorded", "not known"])
def test_a_card_shows_a_region_only_where_it_says_more(db, tag, shown):
    """
    mkvmerge writes a bare tag ("es") on the tracks of a file it writes,
    which would only repeat the language beside it; a file FFmpeg wrote
    records none.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv",
             [(2, "ass", "spa", "styled", tag)], fonts=17)

    (group,) = _groups(db)["groups"]

    assert [t["region"] for t in group["tracks"]] == [shown]


def test_a_review_raised_before_regions_shows_none(db):
    """Its entries have no language_ietf key at all."""
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)

    (group,) = _groups(db)["groups"]

    assert [t["region"] for t in group["tracks"]] == [None, None]


def test_tracks_in_opposite_order_by_region_are_two_cards(db):
    """
    The case behind it: the same two Spanish subtitles, swapped between two
    episodes. On one card, a Keep on its first track would keep es-419 in
    one file and es-ES in the other. Each card names its own file's regions.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ES, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep02.mkv", _ES_SWAPPED, fonts=17)

    result = _groups(db)

    assert result["total_groups"] == 2
    by_file = {g["files"][0]["filename"]: [t["region"] for t in g["tracks"]]
               for g in result["groups"]}
    assert by_file == {"ep01.mkv": ["es-419", "es-ES"],
                       "ep02.mkv": ["es-ES", "es-419"]}


@pytest.mark.parametrize("second, expected_groups", [
    (_ES, 1),
    ([(2, "ass", "spa", "styled", "es-419"), (3, "ass", "spa", "styled", "es-MX")], 2),
    ([(2, "ass", "spa", "styled", "es-419"), (3, "ass", "spa", "styled")], 2),
], ids=["same regions", "one region different", "one region not recorded"])
def test_the_signature_separates_tracks_by_region(db, second, expected_groups):
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ES, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep02.mkv", second, fonts=17)

    assert _groups(db)["total_groups"] == expected_groups


@pytest.mark.parametrize("tags", [
    (),
    (None,),
    ("",),
    ("es",),
], ids=["no key", "not known", "none recorded", "bare"])
def test_a_card_without_a_region_keeps_the_key_it_had(db, tags):
    """
    The page keeps a card's staged answers under its key, so a card that
    shows no region keeps the key it had before regions counted: answers
    chosen on a page left open across an upgrade stay on their card, and
    a bare tag beside none is the same question. The key below is the one
    90efe5d gave this card.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv",
             [(2, "ass", "spa", "styled", *tags),
              (3, "ass", "spa", "styled", *tags)], fonts=17)

    (group,) = _groups(db)["groups"]

    assert group["key"] == (
        "1a3f0e8684f1aaccf96dda2936ad4cae05affa65c40449e1312adbed4a9dc70e")


def test_each_file_brings_its_own_stream_numbers(db):
    """
    The card's toggles are shared; the streams behind them are not. The same
    question can sit at different positions in two files, which is why the
    apply endpoint takes answers per file.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep02.mkv",
             [(4, "ass", "jpn", "styled"), (5, "ass", "eng", "styled")], fonts=17)

    (group,) = _groups(db)["groups"]

    assert [f["streams"] for f in group["files"]] == [[2, 3], [4, 5]]


def test_each_file_brings_its_own_size_and_mtime(db):
    """
    What the page compares to tell a replaced file from the one it previewed.

    The outcome line under a card is worked out once and kept until something
    changes. A file replaced at the same path with the same subtitle layout
    arrives under the same card with the same stream numbers, so without
    these the page would keep a sentence about a file that is no longer
    there. A re-probe rewrites both when the file on disk changed.
    """
    from app.database.models import MediaFile

    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep02.mkv", _ANIME, fonts=17)
    db.get(MediaFile, 2).size = 5_000_000
    db.get(MediaFile, 2).mtime = 1_700_000_000.0
    db.commit()

    (group,) = _groups(db)["groups"]

    assert [(f["size"], f["mtime"]) for f in group["files"]] == [
        (1, 1.0), (5_000_000, 1_700_000_000.0)]


def test_cards_are_paged_whole(db):
    """A page of cards, not of files: the limit counts cards."""
    for n in (1, 2, 3):
        _waiting(db, n, f"/media/tv/Show {n}/Season 1/ep.mkv", _ANIME)

    page = _groups(db, limit=2)

    assert [g["heading"] for g in page["groups"]] == ["Show 1 / Season 1",
                                                      "Show 2 / Season 1"]
    assert page["total_groups"] == 3
    assert [g["heading"] for g in _groups(db, limit=2, offset=2)["groups"]] == [
        "Show 3 / Season 1"]


def test_a_row_with_nothing_flagged_is_not_a_card(db):
    """
    This page asks one thing: which tracks that block MP4 to keep. A row with
    no flagged tracks is not that question, and a card with no toggles is
    nothing a person can answer.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep02.mkv", [])

    result = _groups(db)

    assert result["total_groups"] == 1
    assert result["total_files"] == 1


# ── A card's key ─────────────────────────────────────────────────────────────
#
# The page stages answers under a card's key and appends pages without
# clearing them, so the key has to BE the question: the same folder and the
# same flagged tracks, and nothing that moves when another card comes or goes.
#
# It used to be the card's position plus its folder. Two questions in one
# folder were told apart by where they sat, so answering one in another tab
# handed its key to the other on the next load — and a choice staged for one
# card arrived on a different one. The server cannot catch that: the answers
# still name the right streams for that file, only the choice is wrong.
#
# Each mutation below survived the whole 1603-test suite before these existed:
#
#   • the key as position plus folder, as it was
#   • the key as the folder alone
#   • the key as the flagged tracks alone

_PGS = [(4, "hdmv_pgs_subtitle", "eng", "image")]


def _keys(result):
    return {g["key"]: g["files"][0]["file_id"] for g in result["groups"]}


def test_a_card_keeps_its_key_when_another_card_is_answered(db):
    """
    The case that reached a real answer: two questions in one folder, and
    the first of them answered somewhere else while the page stays open.
    """
    from app.database.models import QueueItem

    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep11.mkv", _PGS, fonts=17)
    before = _keys(_groups(db))

    db.query(QueueItem).filter(QueueItem.file_id == 1).delete()
    db.commit()
    after = _keys(_groups(db))

    (key,) = after
    assert key in before, (
        "the card that is still waiting came back under a new key, so "
        "anything staged against it is lost or lands elsewhere"
    )
    assert before[key] == after[key] == 2, (
        "a key that named one question now names another"
    )


def test_two_questions_in_one_folder_have_different_keys(db):
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep11.mkv", _PGS, fonts=17)

    result = _groups(db)

    assert result["total_groups"] == 2
    assert len(_keys(result)) == 2, (
        "two cards share one key, so the page stages both under it"
    )


def test_one_question_in_two_folders_has_two_keys(db):
    """
    Two releases with the same tracks are still two cards — the folder is
    part of the question, because the answer applies to that folder's files
    — so the key has to carry the folder too.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 2/ep01.mkv", _ANIME, fonts=17)

    result = _groups(db)

    assert result["total_groups"] == 2
    assert len(_keys(result)) == 2


def test_a_cards_key_does_not_depend_on_the_page_it_arrives_on(db):
    """
    The page asks for a card on the second page by offset. If the key knew
    where the card sat, the same card would arrive under a different key
    than the one it had when it was fetched with a bigger page.
    """
    _waiting(db, 1, "/media/tv/Show/Season 1/ep01.mkv", _ANIME, fonts=17)
    _waiting(db, 2, "/media/tv/Show/Season 1/ep11.mkv", _PGS, fonts=17)

    whole = _keys(_groups(db, limit=25, offset=0))
    second_page = _keys(_groups(db, limit=1, offset=1))

    (key,) = second_page
    assert whole.get(key) == second_page[key]


# ── What the staged answers would do ─────────────────────────────────────────
#
# The card's outcome line cannot be derived from the answers: keeping a track
# holds a file as MKV, but so does DTS audio, and a file already in MP4
# converts to nothing. Every mutation below survived the whole 1592-test
# suite before these tests existed:
#
#   • the staged answers ignored, or losing to the stored ones
#   • the preview writing what it previewed
#   • the refusal checks skipped, or reported as outcomes
#   • the flagged-set check dropped
#   • the file limit dropped
#   • the file's current container reported as its target
#   • the fast-start input dropped
#   • a file with nothing in review previewed anyway

def _preview(db, files):
    from app.api.routes.queue import (ReviewApplyRequest, ReviewFileDecision,
                                      preview_review_decisions)

    return preview_review_decisions(
        ReviewApplyRequest(files=[ReviewFileDecision(file_id=fid, answers=a)
                                  for fid, a in files]),
        db,
    )


def _styled_review(db, file_id=1, *, audio="aac", path="/m/Show.mkv"):
    """A file held for its styled subtitle, with one audio track."""
    media, item = _reviewable(db, path=path, tracks=[
        (0, "video", "h264", None),
        (1, "audio", audio, "eng"),
        (2, "subtitle", "ass", "eng"),
    ])
    item.review_reason = "font_attachments"
    item.review_subtitles = json.dumps(
        [{"stream_index": 2, "codec": "ass", "language": "eng",
          "is_forced": False, "title": None, "reason": "styled"}])
    media.font_attachments = 4
    db.commit()
    return media, item


def test_removing_the_track_converts_but_keeping_it_does_not(db):
    """
    The two answers the card offers, and the difference between them is the
    whole point of the line: the kept track is what holds the file as MKV.
    """
    _styled_review(db)

    removed = _preview(db, [(1, {2: "remove"})])["outcomes"][0]
    kept = _preview(db, [(1, {2: "keep"})])["outcomes"][0]

    assert (removed["target_container"], removed["will_process"]) == ("mp4", True)
    assert kept["target_container"] != "mp4"


def test_audio_that_blocks_mp4_decides_the_line_not_the_answer(db):
    """
    Checked against the engine when the mockup was reviewed: deriving the
    line from the answers alone was wrong for six of seven files. DTS is one
    of them — removing the subtitle changes nothing about the container,
    because the audio is what holds it.
    """
    _styled_review(db, audio="dts")

    (outcome,) = _preview(db, [(1, {2: "remove"})])["outcomes"]

    assert outcome["target_container"] != "mp4"


def test_a_staged_answer_beats_the_one_already_stored(db):
    """
    Changing your mind. The file was answered Keep at some point, the card
    now has Remove staged, and the line has to describe what Apply would do
    — which is the staged answer, since that is what Apply records.
    """
    from app.core.scanner import _track_to_dict, descriptors_by_stream
    from app.database.models import Track

    media, _ = _styled_review(db)
    keys = descriptors_by_stream(
        [_track_to_dict(t) for t in db.query(Track).filter(Track.file_id == 1)])
    media.subtitle_overrides = json.dumps({keys[2]: "keep"})
    db.commit()

    (outcome,) = _preview(db, [(1, {2: "remove"})])["outcomes"]

    assert outcome["target_container"] == "mp4"


def test_the_preview_writes_nothing(db):
    """
    The user is still choosing. Recording the answer here would apply a
    decision nobody pressed Apply on, and the item would leave review while
    its card was still on screen.
    """
    from app.database.models import MediaFile, QueueItem

    media, item = _styled_review(db)

    _preview(db, [(1, {2: "remove"})])

    db.expire_all()
    assert db.get(MediaFile, 1).subtitle_overrides is None
    assert db.get(QueueItem, 1).status == "manual_review"


def test_an_answer_that_cannot_be_carried_out_is_refused_before_apply(db):
    """
    The same checks Apply uses, run without writing, so the card can say so
    while the user is choosing rather than at Apply.
    """
    media, item = _styled_review(db)
    item.review_reason = "subtitle_encoding"
    db.commit()

    result = _preview(db, [(1, {2: "extract"})])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [1]


def test_files_with_nothing_to_preview_are_reported(db):
    """
    A file answered on another tab, one re-probed since the page was served,
    and one that never existed. None of them can be given a line, and a card
    that quietly showed one for the others would be counting files it cannot
    speak for.
    """
    from app.database.models import QueueItem

    _styled_review(db)
    db.get(QueueItem, 1).status = "pending"
    db.commit()

    reported = _preview(db, [(1, {2: "remove"}), (9, {2: "remove"})])

    assert reported["outcomes"] == []
    assert [e["file_id"] for e in reported["errors"]] == [1, 9]


def test_answers_that_do_not_match_the_flagged_tracks_are_reported(db):
    """The card described tracks this file may no longer have."""
    _styled_review(db)

    result = _preview(db, [(1, {2: "remove", 3: "remove"})])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [1]


def test_an_mp4_missing_fast_start_still_has_a_pass_to_do(db, monkeypatch):
    """
    The preview reads whether an MP4 source is already fast-start, as every
    other caller of the engine does. Keeping the track is the one answer
    that leaves an MP4 with nothing else to do, so fast-start is the only
    thing that can make work here.

    Confirmed missing is what the engine acts on: unknown means it plans
    nothing, so dropping the read turns "this file still needs a pass" into
    "nothing to do" and the card would say the file was already finished.
    That miss once left MP4s un-optimised until a forced rescan, and it is
    recorded on _build_analysis_inputs.
    """
    import app.core.scanner as scanner

    media, item = _reviewable(db, path="/m/Show.mp4", container="mp4", tracks=[
        (0, "video", "h264", None),
        (1, "audio", "aac", "eng"),
        (2, "subtitle", "mov_text", "eng"),
    ])
    item.review_reason = "subtitle_encoding"
    item.review_subtitles = json.dumps(
        [{"stream_index": 2, "codec": "mov_text", "language": "eng",
          "is_forced": False, "title": None, "reason": "encoding"}])
    db.commit()
    # Read through scanner._build_analysis_inputs, so faked where it looks.
    monkeypatch.setattr(scanner, "is_faststart_mp4", lambda _path: False)

    (outcome,) = _preview(db, [(1, {2: "keep"})])["outcomes"]

    assert outcome["will_process"] is True


def test_the_preview_says_what_else_keeps_a_file_out_of_mp4(db):
    """
    The card cannot tell "delete this and it converts" from "this stays MKV
    whatever you choose" without it, and the difference is the whole value of
    the line: on a file whose audio MP4 cannot hold, deleting a subtitle does
    nothing the card promised.
    """
    _styled_review(db, file_id=1, audio="dts")

    (outcome,) = _preview(db, [(1, {2: "remove"})])["outcomes"]

    assert outcome["blocked_beyond_subtitles"] is True


def test_more_files_than_the_limit_are_refused(db):
    """
    A decision per file, each with a query or two and, for an MP4 source, a
    small read. The page previews the card being edited, not the backlog.
    """
    from app.api.routes.queue import PREVIEW_FILE_LIMIT

    _styled_review(db)

    with pytest.raises(HTTPException) as exc:
        _preview(db, [(1, {2: "remove"})] * (PREVIEW_FILE_LIMIT + 1))

    assert exc.value.status_code == 400


# ── Leftover skipped rows when an answer moves the review ────────────────────
#
# An answer turns the review row skipped or pending. A skipped row from an
# earlier scan was left beside it, as pickup left one (see the same section in
# test_job_preflight), and History listed the file under Skipped while it was
# queued, or twice under Skipped.
#
# Two mutations, each against the whole 2272-test suite before these tests.
# No clearing at all survived it and is killed by both. Clearing the answered
# row along with the others (keep_id ignored) was already killed by thirteen
# tests across this file, test_plex_after_review, test_review_reason and
# test_scan_during_job, which all see the row vanish, and is not claimed here.

def _with_an_earlier_skip(db):
    from app.database.models import QueueItem

    media, _ = _reviewable(db, tracks=_EXTRACTABLE_REVIEW)
    db.add(QueueItem(id=2, file_id=1, status="skipped", is_dry_run=False,
                     reason="earlier scan"))
    db.commit()
    return media


def _statuses(db):
    from app.database.models import QueueItem

    db.expire_all()
    return {q.id: q.status for q in db.query(QueueItem).all()}


def test_an_answer_that_skips_the_file_takes_the_place_of_its_earlier_skip(db):
    _with_an_earlier_skip(db)

    result = _apply(db, files=[(1, {2: "keep"})])

    assert result["errors"] == []
    assert _statuses(db) == {1: "skipped"}


def test_an_answer_that_queues_the_file_clears_its_earlier_skip(db):
    _with_an_earlier_skip(db)

    result = _apply(db, files=[(1, {2: "remove"})])

    assert result["errors"] == []
    assert _statuses(db) == {1: "pending"}


# ── An answer for a track that has changed since the review ──────────────────
#
# Answers have to name the flagged streams, but a stream number can stay while
# the track behind it changes. A review raised from the tracks a file had
# before its job named the styled subtitle as stream 3; the job dropped an
# audio track, the French SRT became stream 3, and "remove" on that card was
# stored against the SRT (reproduced with a real job; see test_scan_during_job,
# whose fix stops new rows like that). A row raised that way can still be
# waiting, so the answer is refused, through _refuse_impossible_answers, which
# the preview runs too.
#
# Eight mutations, each against the whole 2277-test suite before these tests.
# Six survived it and are killed here. No check at all is killed by every
# refusal case, the preview's included; each of type, codec, language and
# forced left out of the comparison by its own parametrized case; and an
# older entry without is_forced counted as a change by the older-entry test.
# Counting an older entry's missing
# codec or language as a change was already killed: fixtures across this file,
# test_font_attachment_pipeline and test_plex_after_review flag entries that
# carry a stream number alone.

_SHIFTED = [
    (0, "video", "h264", None),
    (1, "audio", "aac", "eng"),
    (2, "subtitle", "ass", "eng"),
    (3, "subtitle", "subrip", "fre"),
]


def _review_flagging(db, entry, *, forced=()):
    """A review of _SHIFTED flagging the one track `entry` describes."""
    from app.database.models import QueueItem, Track

    media, item = _reviewable(db, tracks=_SHIFTED, flagged=[entry["stream_index"]])
    for track in db.query(Track).filter(Track.stream_index.in_(forced)):
        track.is_forced = True
    db.get(QueueItem, item.id).review_subtitles = json.dumps([entry])
    db.commit()
    return media


def test_an_answer_for_the_track_a_job_moved_another_into_is_refused(db):
    """The reproduction: the card says ENG ASS, stream 3 is the French SRT."""
    from app.database.models import QueueItem

    media = _review_flagging(db, {"stream_index": 3, "codec": "ass", "language": "eng",
                                  "is_forced": False, "title": None, "reason": "styled"})

    result = _apply(db, files=[(1, {3: "remove"})])

    assert result["outcomes"] == []
    assert [e["file_id"] for e in result["errors"]] == [1]
    assert "Re-check Scanned Files" in result["errors"][0]["error"]
    db.expire_all()
    assert db.get(QueueItem, 1).status == "manual_review"
    assert media.subtitle_overrides is None, "the answer was stored anyway"


@pytest.mark.parametrize("entry", [
    {"stream_index": 3, "codec": "ass", "language": "fre", "is_forced": False},
    {"stream_index": 3, "codec": "subrip", "language": "eng", "is_forced": False},
    {"stream_index": 3, "codec": "subrip", "language": "fre", "is_forced": True},
    {"stream_index": 1, "codec": "aac", "language": "eng", "is_forced": False},
], ids=["codec", "language", "forced", "not-a-subtitle"])
def test_any_one_difference_is_enough_to_refuse(db, entry):
    """Each differs from the track at its stream in one respect only."""
    result = _apply_after(db, entry)
    assert result["outcomes"] == [] and [e["file_id"] for e in result["errors"]] == [1]


def test_an_older_entry_is_compared_only_on_what_it_records(db):
    """
    The entry has no is_forced, and the track is forced: nothing it records
    has changed, so the answer goes through.
    """
    result = _apply_after(db, {"stream_index": 3, "codec": "subrip", "language": "fre"},
                          forced=(3,))
    assert result["errors"] == []
    assert [o["file_id"] for o in result["outcomes"]] == [1]


def test_the_preview_refuses_it_as_well(db):
    """So the card can say so before Apply, as for any answer Apply refuses."""
    _review_flagging(db, {"stream_index": 3, "codec": "ass", "language": "eng",
                          "is_forced": False})

    result = _preview(db, files=[(1, {3: "remove"})])

    assert result["outcomes"] == []
    assert "Re-check Scanned Files" in result["errors"][0]["error"]


def _apply_after(db, entry, forced=()):
    _review_flagging(db, entry, forced=forced)
    return _apply(db, files=[(1, {entry["stream_index"]: "remove"})])
