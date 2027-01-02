"""
worker.py — _loop, the concurrent job pool.

One iteration prunes finished tasks, reads the concurrency limit, gives
the AC3 forge first refusal on any free slot, then claims regular jobs
until the pool is full. Nothing else drives it, and none of its
scheduling body was covered.

The part worth the most here is the bookkeeping. A running job is tracked
in three places at once — the loop's local pool, the `_active_jobs` id
set, and the `_active_task_registry` that holds the Task object — and the
module comment above them says they are updated in lockstep so that
abort_job, called from an API route outside the loop, can find a specific
running job's Task and cancel it. Nothing enforced that. Dropping any one
of the three lines leaves a pool that looks correct from two angles and
is wrong from the third: a slot occupied forever, an id set that grows
without bound, or an abort button that silently does nothing because the
Task it needs was never registered or never removed.

Two of the mutations below are regressions this code has already had, and
both are recorded in the comments rather than in any test. Forge priority
once required the regular pool to be completely empty, which under a
continuous backlog never happens above max_concurrent_jobs=1 — the claim
loop refills a freed slot in the same iteration — so forge jobs starved
at every concurrency setting but one. And a started forge was once not
counted toward the total, so regular claims filled every slot on top of
it and the pool ran one over its limit. Both are reproduced as mutants
and both are now caught.

Speed note: _loop paces itself with a one-second sleep per iteration and
a five-second back-off after an error. Left real, this file would add
close to a minute to a suite that otherwise runs in well under one, so
the worker module's reference to asyncio is swapped for a proxy that
forwards everything except sleep. That is a change to the test's view of
the module, not to the loop's logic — the iteration count is controlled
by _running, exactly as it is in production.

Confirmed unprotected before this file was written: twelve mutations,
each run against the whole 1330-test suite, all twelve survived. Leaving
the finished task in the pool; leaking the id set; leaking the task
registry; never clearing a finished forge; dropping the lower bound on
the limit; ignoring the pause flag; requiring an empty pool before forge
runs; not counting a started forge; running one job over the limit; not
tracking a claimed job's id; not registering its Task; and letting one
failed iteration end the worker. All twelve are killed by the tests
below.

Auto-start off, added when Sonarr and Radarr imports were found being
processed with it off: eight mutations of the new code, each run against
the whole 2048-test suite before these tests existed, all eight survived.
Now 8 applied, 8 killed. Not pausing when the setting turns off (the
off-switch test and both API tests); resuming when it turns back on (the
leaves-paused test); pausing whenever it is off rather than when it
changes (the manual-run, mid-run and forge tests); pausing on an empty
queue whatever the setting (the auto-start-on test, and the off-switch
test, which then sees two events); ending a manual run while a job is
still running (the mid-run and forge tests); ending one while the forge
runs (the forge test); and each of the two worker_paused broadcasts
dropped, a mutant apiece since they are separate lines (the off-switch
test and the manual-run test).
"""
import asyncio
from types import SimpleNamespace

import pytest

import app.api.ws_manager as ws_module
import app.core.worker as worker


class _NoWaitAsyncio:
    """
    Stands in for the asyncio module inside worker.py, with sleep reduced
    to a single yield.

    Everything else is forwarded to the real module, including
    CancelledError and create_task — _loop catches the former by
    reference off this same name, so it has to be the real class.
    """
    @staticmethod
    async def sleep(delay, *args, **kwargs):
        return await asyncio.sleep(0)

    def __getattr__(self, name):
        return getattr(asyncio, name)


class FakeWS:
    def __init__(self):
        self.sent = []

    async def broadcast_json(self, payload):
        self.sent.append(payload)


class _NullSession:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def rig(monkeypatch):
    """
    _loop with its collaborators replaced and its iteration count under
    the test's control.

    The settings read happens once per iteration, before any scheduling,
    which makes it the natural place to count iterations and to switch
    _running off — the same flag stop_worker uses.
    """
    rig = SimpleNamespace(
        iterations=1,
        iteration=0,
        max_jobs=1,
        # auto_start_jobs as the settings read reports it. A value in
        # auto_start_at takes over from that iteration on.
        auto_start=True,
        auto_start_at={},
        # hold_hard_linked_files, the same way.
        hold=False,
        hold_at={},
        # The saved setting profiles, the same way.
        profiles=[],
        profiles_at={},
        # The passes in which the waiting jobs' links were read, and those
        # in which reading them fails.
        link_reads=[],
        failing_link_reads=set(),
        # Queue items that arrive at a given iteration, as an import does
        # while the worker runs.
        arrivals={},
        # Replaces the fake settings read when a test needs the real one.
        read_settings=None,
        claims=[],
        jobs_finish=False,
        forge_pending=False,
        forge_pending_from=None,
        forge_finishes=False,
        failing_iterations=set(),
        started=[],
        forge_runs=0,
        forge_checks=[],
        claim_checks=[],
        ws=FakeWS(),
    )

    def fake_settings(db):
        rig.iteration += 1
        if rig.iteration >= rig.iterations:
            worker._running = False
        if rig.iteration in rig.failing_iterations:
            raise RuntimeError("settings read failed")
        rig.claims.extend(rig.arrivals.get(rig.iteration, []))
        if rig.read_settings is not None:
            return rig.read_settings(db)
        rig.auto_start = rig.auto_start_at.get(rig.iteration, rig.auto_start)
        rig.hold = rig.hold_at.get(rig.iteration, rig.hold)
        rig.profiles = rig.profiles_at.get(rig.iteration, rig.profiles)
        return {"max_concurrent_jobs": rig.max_jobs,
                "auto_start_jobs": rig.auto_start,
                "hold_hard_linked_files": rig.hold,
                "profiles": rig.profiles}

    def fake_refresh_holds():
        rig.link_reads.append((rig.iteration, list(rig.started)))
        if rig.iteration in rig.failing_link_reads:
            raise RuntimeError("database is locked")

    def fake_claim():
        rig.claim_checks.append(rig.iteration)
        return rig.claims.pop(0) if rig.claims else None

    def fake_has_pending_forge():
        rig.forge_checks.append(rig.iteration)
        if rig.forge_pending_from is not None:
            return rig.iteration >= rig.forge_pending_from
        return rig.forge_pending

    async def fake_run_and_broadcast(job_id, ws_manager, loop):
        rig.started.append(job_id)
        if not rig.jobs_finish:
            await asyncio.Event().wait()      # occupies its slot

    async def fake_process_next_forge(ws_manager):
        rig.forge_runs += 1
        if not rig.forge_finishes:
            await asyncio.Event().wait()
        return True

    # The loop's own settings reader, kept for the test that needs the real
    # one. Taken from worker rather than from app.database.session, which
    # test_schema_migration.py reloads: after that, the session module's
    # functions are new objects and worker's are not.
    rig.real_get_app_settings = worker.get_app_settings

    monkeypatch.setattr(worker, "asyncio", _NoWaitAsyncio())
    monkeypatch.setattr(worker, "SessionLocal", lambda: _NullSession())
    monkeypatch.setattr(worker, "get_app_settings", fake_settings)
    monkeypatch.setattr(worker, "_claim_next", fake_claim)
    monkeypatch.setattr(worker, "_has_pending_forge", fake_has_pending_forge)
    monkeypatch.setattr(worker, "_run_and_broadcast", fake_run_and_broadcast)
    monkeypatch.setattr(worker, "_process_next_forge", fake_process_next_forge)
    monkeypatch.setattr(worker, "_paused", False)
    # _loop records each forge run it starts here, for stop_worker.
    monkeypatch.setattr(worker, "_forge_task", None)
    # What start_worker() would have seeded: the worker started with
    # auto-start on, as every test here did before the setting was read.
    monkeypatch.setattr(worker, "_auto_start_seen", True)
    # Not what start_worker() seeds, which is None so that the first pass
    # reads the links whatever the setting: the tests here start from a
    # worker that has already done that, with the setting off.
    monkeypatch.setattr(worker, "_hold_seen", False)
    monkeypatch.setattr(worker, "_refresh_holds", fake_refresh_holds)
    monkeypatch.setattr(ws_module, "ws_manager", rig.ws)

    # Module-level and shared between tests, so both are emptied on the
    # way in as well as the way out.
    worker._active_jobs.clear()
    worker._active_task_registry.clear()
    yield rig
    worker._running = False
    worker._active_jobs.clear()
    worker._active_task_registry.clear()


def run(rig):
    """Run the loop for rig.iterations iterations, then clean up."""
    async def driver():
        worker._running = True
        try:
            await worker._loop()
        finally:
            pending = [t for t in asyncio.all_tasks()
                       if t is not asyncio.current_task()]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    asyncio.run(driver())


def started_events(rig):
    return [m["job_id"] for m in rig.ws.sent if m.get("event") == "job_started"]


# ── Tracking a running job ───────────────────────────────────────────────────

def test_a_claimed_job_is_tracked_where_abort_can_find_it(rig):
    """
    abort_job runs from an API route, outside the loop, and needs the
    Task object to cancel. It reads _active_task_registry; the pause
    logic reads _active_jobs. Both are written here and neither has any
    other writer on this path.
    """
    rig.claims = [7]

    run(rig)

    assert worker._active_jobs == {7}
    assert list(worker._active_task_registry) == [7]
    assert isinstance(worker._active_task_registry[7], asyncio.Task)


def test_a_finished_job_is_released_from_all_three_places(rig):
    """
    The lockstep invariant. Claiming a second job at all proves the local
    pool was pruned, since the limit is one; the two module registries
    are asserted directly. Any one of the three left behind is a
    different bug and none of them raises.
    """
    rig.iterations = 3
    rig.jobs_finish = True
    rig.claims = [1, 2]

    run(rig)

    assert rig.started == [1, 2]
    assert worker._active_jobs == set()
    assert worker._active_task_registry == {}


# ── The concurrency limit ────────────────────────────────────────────────────

def test_no_more_than_the_limit_runs_at_once(rig):
    rig.max_jobs = 2
    rig.claims = [1, 2, 3]

    run(rig)

    assert rig.started == [1, 2]


def test_a_zero_limit_still_runs_one_job(rig):
    """
    max_concurrent_jobs is user-editable. A zero or negative value should
    slow the worker to one job, not stop it dead with no indication of
    why nothing is processing.
    """
    rig.max_jobs = 0
    rig.claims = [1]

    run(rig)

    assert rig.started == [1]


def test_a_paused_worker_claims_nothing(rig, monkeypatch):
    """
    Pause has to stop the claim before it happens: a claimed job is
    already marked processing in the database, so claiming while paused
    would leave a row nothing is working on.
    """
    monkeypatch.setattr(worker, "_paused", True)
    rig.claims = [1]

    run(rig)

    assert rig.started == []
    assert rig.forge_checks == []


# ── Forge priority ───────────────────────────────────────────────────────────

def test_forge_takes_a_free_slot_ahead_of_regular_jobs(rig):
    """
    Forge work is queued by hand and would otherwise never run under a
    continuous main-queue backlog, since the claim loop takes every slot
    the moment one frees.
    """
    rig.forge_pending = True
    rig.claims = [1]

    run(rig)

    assert rig.forge_runs == 1
    assert rig.started == []


def test_forge_does_not_have_to_wait_for_an_empty_pool(rig):
    """
    The starvation regression. Requiring the regular pool to be empty
    reads as equivalent and is not: with a job still running and a slot
    free, forge must take the slot. Under a backlog the pool is never
    empty, so the old condition meant forge effectively never ran above
    max_concurrent_jobs=1.
    """
    rig.iterations = 2
    rig.max_jobs = 2
    rig.claims = [1]                 # one job runs, one slot stays free
    rig.forge_pending_from = 2

    run(rig)

    assert rig.started == [1]
    assert rig.forge_runs == 1


def test_a_forge_slot_still_leaves_room_for_the_others(rig):
    """
    Forge taking one of three slots should leave two for regular jobs,
    not zero. The count has to include the forge task started this same
    iteration, or the pool runs over its limit.
    """
    rig.max_jobs = 3
    rig.forge_pending = True
    rig.claims = [1, 2, 3, 4]

    run(rig)

    assert rig.forge_runs == 1
    assert rig.started == [1, 2]


def test_only_one_forge_runs_at_a_time(rig):
    rig.iterations = 2
    rig.max_jobs = 3
    rig.forge_pending = True

    run(rig)

    assert rig.forge_runs == 1
    assert rig.forge_checks == [1]      # not even asked again while busy


def test_a_finished_forge_frees_the_forge_slot(rig):
    """Without the clear, one forge job would be the last one ever run."""
    rig.iterations = 2
    rig.max_jobs = 3
    rig.forge_pending = True
    rig.forge_finishes = True

    run(rig)

    assert rig.forge_runs == 2


# ── Announcements and resilience ─────────────────────────────────────────────

def test_every_started_job_is_announced(rig):
    rig.max_jobs = 2
    rig.claims = [4, 9]

    run(rig)

    assert started_events(rig) == [4, 9]


def test_a_failed_iteration_does_not_stop_the_worker(rig):
    """
    The loop is the only thing draining the queue and nothing restarts
    it. A transient database error must cost one iteration, not the
    worker.
    """
    rig.iterations = 2
    rig.failing_iterations = {1}
    rig.claims = [1]

    run(rig)

    assert rig.started == [1]


# ── Auto-start off ───────────────────────────────────────────────────────────
#
# With auto-start off, nothing is processed until the user presses Resume,
# and Resume processes the queue and then stops. The setting used to be read
# only at start-up and when a scan began, so turning it off while the worker
# ran stopped nothing, and a single Resume left the worker running for good:
# every Sonarr or Radarr import after either was processed as it arrived.

def paused_events(rig):
    return [m for m in rig.ws.sent if m.get("event") == "worker_paused"]


def test_turning_auto_start_off_pauses_before_the_next_claim(rig):
    """
    An import that arrives after the switch waits. The broadcast is what
    puts the header's PAUSE button into its paused state when the change
    was made somewhere other than the header, such as a Settings save.
    """
    rig.iterations = 2
    rig.auto_start_at = {2: False}
    rig.arrivals = {2: [5]}

    run(rig)

    assert rig.started == []
    assert worker.is_worker_paused()
    assert len(paused_events(rig)) == 1


def test_turning_auto_start_on_leaves_a_paused_worker_paused(rig, monkeypatch):
    """
    Decided, not incidental: switching back to AUTO does not start
    processing a queue the user built up while it was off. They press
    Resume.
    """
    monkeypatch.setattr(worker, "_paused", True)
    monkeypatch.setattr(worker, "_auto_start_seen", False)
    rig.iterations = 3
    rig.auto_start_at = {1: False, 2: True}
    rig.claims = [5]

    run(rig)

    assert rig.started == []
    assert worker.is_worker_paused()


def test_resume_with_auto_start_off_runs_the_queue_then_pauses(rig, monkeypatch):
    """
    The manual run. Both queued jobs run, one after the other at a limit of
    one; the worker pauses once nothing is running and nothing is left, and
    an import arriving after that waits for the next Resume.

    Also what keeps the pause tied to the setting CHANGING rather than to it
    being off: read as a level, auto-start off would pause the worker again
    on the first pass after Resume, before it claimed anything.
    """
    monkeypatch.setattr(worker, "_auto_start_seen", False)   # off at start-up
    # _paused is False: the user pressed Resume.
    rig.auto_start = False
    rig.iterations = 5
    rig.jobs_finish = True
    rig.claims = [1, 2]
    rig.arrivals = {5: [3]}

    run(rig)

    assert rig.started == [1, 2]
    assert worker.is_worker_paused()
    assert len(paused_events(rig)) == 1


def test_with_auto_start_on_an_empty_queue_does_not_pause(rig):
    """The self-pause belongs to a manual run only."""
    rig.iterations = 3
    rig.arrivals = {3: [1]}

    run(rig)

    assert rig.started == [1]
    assert not worker.is_worker_paused()
    assert paused_events(rig) == []


def test_a_job_queued_during_a_manual_run_is_still_claimed(rig, monkeypatch):
    """
    A manual run ends when nothing is running and nothing is waiting, not
    at the first pass that finds nothing to claim. At a limit of two with
    one job running, the queue is briefly empty; an import landing then is
    part of the run.
    """
    monkeypatch.setattr(worker, "_auto_start_seen", False)
    rig.auto_start = False
    rig.iterations = 2
    rig.max_jobs = 2
    rig.claims = [1]
    rig.arrivals = {2: [2]}

    run(rig)

    assert rig.started == [1, 2]
    assert not worker.is_worker_paused()


def test_a_waiting_forge_job_keeps_a_manual_run_going(rig, monkeypatch):
    """
    AC3 Forge work is part of the queue Resume runs. The regular pool is
    empty on the pass the forge starts, so a check of that pool alone would
    pause the worker with the forge still running, and the import that
    follows would wait.
    """
    monkeypatch.setattr(worker, "_auto_start_seen", False)
    rig.auto_start = False
    rig.iterations = 2
    rig.max_jobs = 2
    rig.forge_pending = True
    rig.arrivals = {2: [7]}

    run(rig)

    assert rig.forge_runs == 1
    assert rig.started == [7]
    assert not worker.is_worker_paused()


@pytest.mark.parametrize("save", ["header toggle", "settings page"])
def test_auto_start_switched_off_through_the_api_pauses_the_worker(
        rig, monkeypatch, save):
    """
    The two routes a user turns it off through, with the real settings
    table between them and the loop: the header PUTs the one key, a
    Settings save PUTs the keys that changed. The loop's settings read is
    the real one, so this pins that the stored value comes back as the
    boolean the loop tests rather than, say, a string that is always true.
    """
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    import app.api.routes.settings as settings_routes
    from app.database.models import Base
    from app.main import app
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    # Keyed on the get_db the settings routes hold. test_schema_migration.py
    # reloads app.database.session, so once a test before it has imported
    # app.main, the session module's get_db is a different function from
    # the routes' and an override keyed on it never applies: the PUT went to
    # the suite's database and this test failed only in the full run.
    app.dependency_overrides[settings_routes.get_db] = lambda: factory()
    try:
        client = TestClient(app)   # no `with`: the lifespan, and its own worker, stay off
        if save == "header toggle":
            r = client.put("/api/settings/auto_start_jobs", json={"value": False})
        else:
            r = client.put("/api/settings/", json={"auto_start_jobs": False})
        assert r.status_code == 200
    finally:
        app.dependency_overrides.clear()

    monkeypatch.setattr(worker, "SessionLocal", factory)
    rig.read_settings = rig.real_get_app_settings
    rig.claims = [5]

    run(rig)

    assert rig.started == []
    assert worker.is_worker_paused()


# ── Hold Hard-Linked Files ───────────────────────────────────────────────────
#
# The setting reaches jobs already waiting through the loop, which reads it on
# every pass as it reads auto-start. What holding a job means is tested in
# test_hard_linked_files.py, where these tests' mutants are recorded; here
# the reading of the links is a recorder.

def queue_changed_events(rig):
    return [m for m in rig.ws.sent if m.get("event") == "queue_changed"]


def test_each_change_of_the_hold_setting_is_acted_on_once(rig):
    """On in pass 2 and off in pass 4, each read once and announced, so an
    open page shows it. A pass with nothing changed reads no links: that is
    a stat of every waiting file."""
    rig.iterations = 6
    rig.hold_at = {2: True, 4: False}

    run(rig)

    assert [iteration for iteration, _ in rig.link_reads] == [2, 4]
    assert len(queue_changed_events(rig)) == 2


def test_the_links_are_read_before_the_next_job_is_claimed(rig):
    rig.iterations = 2
    rig.hold_at = {2: True}
    rig.arrivals = {2: [5]}

    run(rig)

    assert rig.link_reads == [(2, [])]
    assert rig.started == [5]


def test_a_paused_worker_still_acts_on_the_hold_setting(rig, monkeypatch):
    """The queue is on screen while nothing runs, which is when someone
    with auto-start off looks at it."""
    monkeypatch.setattr(worker, "_paused", True)
    rig.hold = True

    run(rig)

    assert len(rig.link_reads) == 1
    assert len(queue_changed_events(rig)) == 1


def test_a_failed_read_of_the_links_is_tried_again(rig):
    """Noted as done first, a locked database would leave the queue as it
    was until the setting changed again."""
    rig.iterations = 3
    rig.hold = True
    rig.failing_link_reads = {1}

    run(rig)

    assert [iteration for iteration, _ in rig.link_reads] == [1, 2]
    assert len(queue_changed_events(rig)) == 1


# ── Saved profiles that cannot be read ───────────────────────────────────────
#
# Nothing is processed then, and nothing fails. What counts as that, and the
# other ways in, are in test_unreadable_profiles.py, where these tests' mutants
# are recorded.

def test_nothing_is_claimed_until_the_profiles_can_be_read(rig):
    """Neither a job nor a Forge run. Both go on after the repair by themselves."""
    rig.iterations = 5
    rig.max_jobs = 2
    rig.claims = [5]
    rig.forge_pending = True
    rig.profiles_at = {1: "damaged", 4: []}

    run(rig)

    assert (rig.forge_checks[0], rig.claim_checks[0]) == (4, 4)
    assert (rig.forge_runs, rig.started) == (1, [5])


def test_a_manual_run_waits_for_the_profiles_too(rig, monkeypatch):
    """Nothing running and nothing claimed is how a run begun with Resume ends.
    Ended here, the second job would wait for another Resume."""
    monkeypatch.setattr(worker, "_auto_start_seen", False)
    rig.auto_start = False
    rig.iterations = 6
    rig.jobs_finish = True
    rig.claims = [1, 2]
    rig.profiles_at = {2: "damaged", 4: []}

    run(rig)

    assert rig.started == [1, 2]
    assert len(paused_events(rig)) == 1


def test_the_log_says_once_why_nothing_is_processed(rig, monkeypatch, caplog):
    """Not at every pass, and again when something else is wrong. Paused or not:
    the reason is what someone about to press Resume needs."""
    monkeypatch.setattr(worker, "_paused", True)
    caplog.set_level("INFO", logger=worker.logger.name)
    rig.iterations = 10
    rig.profiles_at = {2: "damaged", 4: [None], 6: [], 8: "damaged"}

    run(rig)

    refused = "Your saved profiles can't be read, so nothing is processed: "
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("ERROR", refused + "they are not a list."),
        ("ERROR", refused + "number 1 in the list is not a profile."),
        ("INFO", "Your saved profiles can be read again"),
        ("ERROR", refused + "they are not a list.")]
