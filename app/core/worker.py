"""
Background Worker
=================
A long-running asyncio task that polls the queue for pending jobs and runs
them concurrently up to the configured max_concurrent_jobs limit.

Key controls (set at runtime, no restart needed):
  pause_worker()  / resume_worker()  — stop/start picking up new jobs
  is_worker_paused()                 — current pause state
  get_active_job_count()             — how many jobs are running right now
"""
import asyncio
import functools
import dataclasses
import json
import logging
import os
import shutil
import urllib.error
from app.core.timeutil import utcnow

from app.config import settings as app_settings
from app.core.answered_subtitles import answered_meanwhile, settle_answered
from app.core.arr_lookup import arr_connection, find_arr_id
from app.core.decision import ProcessingDecision, analyze_file
from app.core.email_notify import send_breaker_tripped_email, send_failure_email
from app.core.exclude import ExcludeRules
from app.core.hard_links import deleted_by_itself, must_hold, out_of_reach, refresh_holds
from app.core.setting_refs import plain
from app.core.ffmpeg import FFmpegProgress, determine_output_path, execute_ffmpeg, execute_ffmpeg_combined, execute_subtitle_extraction, _pick_temp_dir
from app.core.probe import count_font_attachments, probe_file, extract_format_info, extract_tracks, ProbeError
from app.core.mkvtoolnix import bcp47_languages, with_bcp47
from app.core.probe import lost_dolby_vision, lost_file_tags, mp4_lost_tags
from app.core import itunes_tags, mkvtoolnix, revert_lock
from app.core.recycle import delete_sidecar
from app.core import revert_capture, stream_check
from app.core.revert_capture import CapturedRevertPoint, _record_created_files
from app.core.revert_fingerprint import content_digest
from app.core.sidecar_names import next_free_name, rename_after_path_change, sidecars_beside
from app.core.plex import notify_plex_new_file, plex_connection, refresh_in_background
from app.core.profiles import ProfilesUnreadable, profile_name, profiles_problem, settings_for
from app.core.radarr import notify_radarr, restore_movie_quality
from app.core.scanner import ANSWER_COLUMNS, ScanStats, _build_analysis_inputs, _clear_stale_status_records, _delete_media_file_and_related, _process_file, clear_media_answers, job_stream_mapping, newest_arr_ids, _track_shapes, _track_to_dict, _upsert_language_flags, rekey_language_flags, rekey_media_answers, queue_single_file, replace_track_rows
from app.core.sonarr import notify_sonarr, restore_episode_quality
from app.core.unfinished import still_being_copied
from app.database.models import Ac3ForgeJob, AudioLanguageFlag, MediaFile, NotificationState, PlannedAction, PlexAnalyzeBacklog, QueueItem, RevertPoint, SubtitleLanguageFlag, Track
from app.database.session import SessionLocal, get_app_settings

logger = logging.getLogger(__name__)

# ── Module-level state ─────────────────────────────────────────────────────────

_worker_task: asyncio.Task | None = None
_running      = False
_paused       = False          # set by pause_worker() / resume_worker()
# The auto_start_jobs value _loop() last saw. The loop acts on the setting
# changing to off, not on it being off: with auto-start off, Resume is how a
# user processes the queue by hand, and a check of the level would pause
# that run again on the next pass. start_worker() seeds it with the value
# the worker starts from, so the first pass compares against that rather
# than whatever an earlier start in the same process left here.
_auto_start_seen = True
_active_jobs: set[int] = set() # job IDs currently being processed
# Mirrors _loop()'s local active_tasks dict — updated in lockstep — so
# abort_job() (called from the API route) can find and cancel a specific
# running job's asyncio.Task from outside the loop. _active_jobs above
# only tracks which IDs are active; this additionally holds the Task
# object itself, which is what .cancel() needs to act on.
_active_task_registry: dict[int, asyncio.Task] = {}
# The forge run _loop() started, mirrored for the same reason: stop_worker()
# has to reach it from outside the loop. It was a local of _loop() only, so
# a stop left the run going until the event loop's own teardown cancelled it,
# after the lifespan had returned. Nothing then updated its row, and the
# next start failed it as a crash.
_forge_task: asyncio.Task | None = None
# Forge runs that may have replaced their file and have not yet recorded an
# outcome: added when the swap check lets the run go on, which is the only
# way to the swap, and removed once the outcome is written. While a job is
# here _process_next_forge's net leaves its row alone: "the file was not
# changed" would be false. Left at "processing", the next start marks it
# interrupted, with a message that says the file may have changed. The
# shutdown requeue needs no such check: a stop that arrives while the
# outcome is being written waits for it (_run_forge_job), and if writing it
# fails, that error comes out rather than the cancellation.
_forge_unsettled: set[int] = set()
# Jobs passed over because their file is still being copied, so that each is
# logged once and not on every pass of the loop.
_waiting_for_copy: set[int] = set()


def pause_worker() -> None:
    global _paused
    _paused = True
    logger.info("Worker paused — no new jobs will be claimed until resumed")


def resume_worker() -> None:
    global _paused
    _paused = False
    logger.info("Worker resumed")


def is_worker_paused() -> bool:
    return _paused


def get_active_job_count() -> int:
    return len(_active_jobs)


def abort_job(job_id: int) -> bool:
    """
    Cancel a currently-processing job immediately, AND stop the worker
    from claiming the next pending job.

    The second half matters as much as the first: the scenario this
    exists for is a new user seeing the very first file do the wrong
    thing (bad settings, wrong language, etc.) — cancelling that one file
    alone doesn't help if the worker just claims the next item on its very
    next loop tick. Calling pause_worker() here sets the actual in-memory
    flag the live loop checks (_paused), which is distinct from the
    auto_start_jobs database setting the API route also updates. The loop
    does pause itself when it sees that setting turn off, but only on its
    next pass, up to a second later, and the next job could be claimed in
    between. Both are needed: pause_worker() stops the current
    session immediately, auto_start_jobs keeps it paused through a
    restart, and has every later scan pause it again.

    Marks the DB row "cancelled" (reusing the existing status rather than
    inventing a new one, so every existing filter/tab/badge that already
    understands "cancelled" — e.g. the Failed tab — picks this up with no
    further changes) BEFORE cancelling the task, so that by the time
    _run_and_broadcast's finally block reads the final state, it already
    reflects the abort rather than racing to overwrite it with "failed" via
    the emergency-cleanup safety net.

    Retry All is the exception: it re-queues failed rows only, because a
    cancelled row is otherwise something the user removed on purpose (see
    queue.retry_all_failed). An aborted file comes back through its own
    Retry in the detail window, or on the next delta scan once the sentinels
    below are reset.

    Returns True if a matching running task was found and cancelled, False
    if the job wasn't actually running (already finished, or never
    existed) — the caller uses this to return 404 vs success.

    The actual subprocess kill happens inside run_staged_subprocess's
    explicit CancelledError handler once the cancellation propagates down
    to wherever the task is currently awaiting — see subprocess_runner.py.
    """
    task = _active_task_registry.get(job_id)
    if task is None or task.done():
        return False

    pause_worker()

    with SessionLocal() as db:
        job = db.get(QueueItem, job_id)
        if job and job.status == "processing":
            job.status         = "cancelled"
            job.error_message  = "Aborted by user"
            job.completed_at   = utcnow()
            if job.media_file:
                # Reset the delta-scan sentinels alongside the status, the
                # same as cancel_item / clear_pending / clear_dry_run and
                # the history delete path. An aborted file's bytes
                # are unchanged on disk (staging never completed), so the
                # scanner's size/mtime delta check would read it as
                # "nothing to do" and never re-evaluate it — leaving it
                # reachable only via Retry or a forced full rescan. The
                # abort scenario is exactly "fix the wrong setting and let
                # it re-process," so the file must resurface on the next
                # delta scan. abort_job was the one cancel path that reset
                # status but not the sentinels.
                job.media_file.size   = -1
                job.media_file.mtime  = -1.0
                job.media_file.status = "skipped"
            db.commit()
            logger.info("Job %d marked cancelled — aborting task now", job_id)

    task.cancel()
    return True


# ── Lifecycle ──────────────────────────────────────────────────────────────────

def recover_interrupted_jobs(db, finished: list[int] | None = None) -> tuple[int, int]:
    """
    Reset every job left at "processing" by an unclean shutdown.

    Takes a caller-supplied session and does not commit anything else, so it
    can be driven directly by a test. start_worker() is the only production
    caller; it was the only home for this logic until the test file named
    after it had to transcribe a copy to reach it, which meant deleting the
    block from start_worker broke nothing in the suite.

    A job whose swap record shows its output is already in place is
    finished instead, as the success it was (_recover_from_swap_record),
    and its id appended to `finished`, so the caller can run what follows
    a success: the Sonarr, Radarr and Plex notices, and the re-check.

    Returns (queue_items_reset, forge_jobs_reset); a job finished is not
    counted as reset.
    """
    # Jobs still in "processing" were left behind by a crash, SIGKILL, or an
    # unclean container restart. Without this they stay in "processing"
    # forever and block the UI.
    stuck = db.query(QueueItem).filter(QueueItem.status == "processing").all()
    records = [(job.id, job.file_id, job.swap_record) for job in stuck
               if job.swap_record]
    if records:
        # Nothing changed yet: this only ends the read, so the sessions the
        # recovery opens can write while this one is still open.
        db.commit()
    done: set[int] = set()
    unswapped: set[int] = set()
    for job_id, file_id, record in records:
        try:
            if _recover_from_swap_record(job_id, file_id, record):
                done.add(job_id)
            else:
                unswapped.add(job_id)
        except Exception:
            logger.exception("Could not recover job %d from its swap record", job_id)
    if done:
        db.expire_all()
        stuck = [job for job in stuck if job.id not in done]
        if finished is not None:
            finished.extend(sorted(done))
    if stuck:
        for job in stuck:
            job.status        = "failed"
            job.error_message = (
                "Interrupted by container restart or crash, before its output "
                "replaced anything" if job.id in unswapped
                else "Interrupted by container restart or crash")
            job.completed_at  = utcnow()
            job.swap_record   = None
            if job.media_file:
                job.media_file.status = "error"
        db.commit()
        logger.info(
            "Reset %d interrupted 'processing' job(s) to 'failed' on startup",
            len(stuck),
        )

    # Same treatment for forge jobs, which previously had none. A forge row
    # left at "processing" was permanently wedged: _has_pending_forge()
    # matches only pending/undo_pending so it is never reclaimed;
    # get_candidates() and add_to_queue exclude "processing" so the file
    # cannot be re-added; GET /api/forge/active matches "processing" so the
    # UI shows it running forever; DELETE /api/forge/{id}/ requires
    # "pending" so it cannot be cancelled; and abort_job() only knows
    # _active_task_registry, which forge tasks are never added to. Every
    # exit was closed — the only recovery was editing the database.
    #
    # The mapping is deliberate. A forward job goes to "failed", which is
    # NOT in the candidate-exclusion list, so the file becomes re-addable.
    # An undo goes to "undo_failed", which IS excluded from candidates but
    # is explicitly accepted by the undo route as a retryable state.
    stuck_forge = (
        db.query(Ac3ForgeJob)
        .filter(Ac3ForgeJob.status == "processing")
        .all()
    )
    if stuck_forge:
        for job in stuck_forge:
            job.status       = "undo_failed" if job.is_undo else "failed"
            # Deliberately hedged rather than asserting the work was lost.
            # run_staged_subprocess swaps outputs into place atomically, so
            # an interruption leaves the file either untouched OR fully
            # rewritten — and from the job row alone there is no way to
            # tell which. Claiming "failed, nothing happened" would be a
            # lie half the time, and forge is in-place, so a user who
            # re-runs it on an already-forged file would add a second AC3
            # track.
            job.error_message = (
                "Interrupted by container restart or crash. The file may or "
                "may not have been modified — check its audio tracks before "
                "running this again."
            )
            job.completed_at = utcnow()
        db.commit()
        logger.info(
            "Reset %d interrupted forge job(s) on startup", len(stuck_forge)
        )

    return len(stuck), len(stuck_forge)


# The after-job steps of jobs startup recovery finished, held so they are
# not collected while they run.
_startup_tasks: set[asyncio.Task] = set()

# hold_hard_linked_files as the loop last acted on it, so a change is acted
# on once. None at start-up, which the first pass reads as a change: links
# can come and go while the app is stopped.
_hold_seen: bool | None = False


async def start_worker() -> None:
    global _worker_task, _running, _paused, _auto_start_seen, _hold_seen
    _running = True
    _hold_seen = None

    # Initialise the pause state from the auto_start_jobs setting.
    # auto_start_jobs = True  → start unpaused (process immediately)
    # auto_start_jobs = False → start paused (user must click Resume)
    with SessionLocal() as db:
        cfg = get_app_settings(db)
        _auto_start_seen = bool(cfg.get("auto_start_jobs", True))
        _paused = not _auto_start_seen

        finished: list[int] = []
        recover_interrupted_jobs(db, finished=finished)

    if finished:
        from app.api.ws_manager import ws_manager   # avoid circular import
        loop = asyncio.get_running_loop()
        for job_id in finished:
            task = asyncio.create_task(_after_job(job_id, ws_manager, loop),
                                       name=f"remuxarr-after-job-{job_id}")
            _startup_tasks.add(task)
            task.add_done_callback(_startup_tasks.discard)

    _worker_task = asyncio.create_task(_loop(), name="remuxarr-worker")
    logger.info("Background worker started (paused=%s)", _paused)


def _write_swap_record(job_id: int, record: str) -> str | None:
    """
    Store what a job is about to swap into place (QueueItem.swap_record).

    Returns an error that declines the swap when it cannot be stored: a
    job that swapped without its record would leave a crash straight after
    as unrecoverable as it was before the record existed.
    """
    db = SessionLocal()
    try:
        job = db.get(QueueItem, job_id)
        if job is None:
            return "The job is no longer in the queue. Nothing was replaced."
        job.swap_record = record
        db.commit()
        return None
    except Exception as exc:
        db.rollback()
        logger.exception("Job %d: could not record the swap", job_id)
        return f"Could not record the swap: {exc}. Nothing was replaced."
    finally:
        db.close()


def _matches(path: str | None, size, mtime) -> bool:
    """Whether the file at `path` is the one recorded: same size and mtime."""
    if not path or size is None or mtime is None:
        return False
    print_ = _fingerprint(path)
    return (print_ is not None and print_[0] == size
            and abs(print_[1] - mtime) < 0.001)


def _recover_from_swap_record(job_id: int, file_id: int, record_json: str) -> bool:
    """
    Finish, or clean up after, a job a crash stopped at its swap.

    The record is written just before the swap (_write_swap_record), and
    the main file is swapped last (run_staged_subprocess), so whether the
    job happened comes down to one question: is the main output at its
    final path, the same size and mtime as the copy staged for it? A
    rename keeps both, and nothing else writes a file to match them.

    If it is, every other output went in before it, and the job is finished
    as a success with what its own finish would have done: the revert point
    recorded, the original removed after a container change while it is
    still the file the job read, then _finish_job, which carries the
    answers across, sets the languages given while the job ran and stores
    the new tracks, size and mtime. Before this a crash in that window
    failed the job, and the next scan read the new file as a replacement
    and forgot its answers; a conversion left the old MKV beside the new
    MP4.

    If it is not, nothing was replaced, and what the job did put in place
    is taken out again, as undo_own_files does on any other ending short of
    success: the subtitles it swapped in, only while each is still the file
    it wrote, and the files moved aside for them back to their names. Its
    staged copies still waiting go too, and the revert copy nothing will
    record is deleted. Returns False, and the caller fails the job.

    Returns True when the job was finished.
    """
    try:
        record = json.loads(record_json)
    except (TypeError, ValueError):
        return False
    if not isinstance(record, dict):
        return False
    main = record.get("main")
    outputs = {e.get("path"): e for e in record.get("outputs") or []
               if isinstance(e, dict)}
    revert = record.get("revert") if isinstance(record.get("revert"), dict) else None

    main_entry = outputs.get(main)
    if main_entry and _matches(main, main_entry.get("size"), main_entry.get("mtime")):
        source = record.get("source") or {}
        original = source.get("path")
        if (original and original != main and os.path.exists(original)
                and _matches(original, source.get("size"), source.get("mtime"))):
            try:
                os.remove(original)
                logger.info("Job %d: removed the original after the container "
                            "change, finishing at startup: %s", job_id, original)
            except OSError as exc:
                logger.warning("Job %d: could not remove the original %s: %s",
                               job_id, original, exc)
        # As complete() does once the original is gone. A record written
        # before the swap record carried the names lists none, and then
        # every subtitle named after the original counts: renaming one
        # this job wrote costs nothing, missing one costs the file.
        created = record.get("created_files") or []
        if original and original != main and not os.path.exists(original):
            held = record.get("sidecars_before")
            if not isinstance(held, list):
                held = sidecars_beside(original)
            renamed = dict(rename_after_path_change(
                SessionLocal, file_id, original, main, held))
            created = [renamed.get(p, p) for p in created]
        else:
            renamed = {}
        if revert:
            if not _revert_point_recorded(file_id, revert, main_entry):
                try:
                    _record_revert_point(file_id,
                                         _follow_renames(CapturedRevertPoint(**revert), renamed),
                                         main, created)
                except TypeError:
                    logger.warning("Job %d: the revert point in its swap record "
                                   "could not be read", job_id)
        _finish_job(job_id, True, main, main_entry.get("size"), None)
        logger.info(
            "Job %d finished at startup: Remuxarr stopped after its output "
            "replaced %s and before the job was recorded", job_id, main)
        return True

    for path, entry in outputs.items():
        if path != main and _matches(path, entry.get("size"), entry.get("mtime")):
            try:
                os.remove(path)
            except OSError as exc:
                logger.warning("Job %d: could not remove %s: %s", job_id, path, exc)
        # A staged copy the crash left: the startup clean-up only takes one
        # five minutes old, so a quick restart left it in the library.
        part = entry.get("part")
        if part and _matches(part, entry.get("size"), entry.get("mtime")):
            try:
                os.remove(part)
            except OSError as exc:
                logger.warning("Job %d: could not remove %s: %s", job_id, part, exc)
    for pair in reversed(record.get("moved_aside") or []):
        try:
            old, new = pair
            if not os.path.exists(old) and os.path.exists(new):
                os.rename(new, old)
        except (OSError, TypeError, ValueError) as exc:
            logger.warning("Job %d: could not move %r back: %s", job_id, pair, exc)
    if revert and revert.get("sidecar_path"):
        with SessionLocal() as db:
            recorded = (db.query(RevertPoint.id)
                          .filter(RevertPoint.sidecar_path == revert["sidecar_path"])
                          .first())
        if not recorded:
            delete_sidecar(revert["sidecar_path"])
    return False


# How long a clean stop waits for running jobs to wind down. Docker gives a
# container ten seconds between SIGTERM and SIGKILL unless told otherwise, and
# neither docker-compose.yml nor the Unraid template sets a longer stop
# timeout, so this leaves room for the rest of the shutdown inside that.
SHUTDOWN_JOB_GRACE_SECONDS = 8.0


async def stop_worker() -> None:
    """
    Stop claiming jobs, and stop the ones running, so they can be re-run.

    It used to stop only the claiming loop. Running jobs were then cancelled
    by the event loop's own teardown after the lifespan had returned, found
    still at "processing", and force-failed by the emergency net in
    _run_and_broadcast — "Job did not complete cleanly (finalisation
    failed)", counted towards the failure email. Every container update did
    that to whatever was running.

    Now each job task is cancelled here and waited for. A job cancelled
    before it replaced anything goes back to "pending" (_run_and_broadcast,
    _requeue_cut_off_job); one whose output was already swapped in finishes
    its bookkeeping first (_run_job), so it is recorded as the success it
    was. A job still going after SHUTDOWN_JOB_GRACE_SECONDS is left to the
    kill, and recover_interrupted_jobs deals with it on the next start, as
    with a crash: finished if its output was already in place, failed if
    not (_recover_from_swap_record).

    A forge run is stopped the same way and in the same wait. Cut off before
    it replaced the file, it goes back to the forge queue
    (_requeue_cut_off_forge_job); after, it finishes its bookkeeping first
    (_run_forge_job).
    """
    # _worker_task is only READ here, never reassigned — no `global`
    # needed for it specifically (only _running, which IS reassigned
    # below, actually requires the declaration).
    global _running
    _running = False
    if _worker_task and not _worker_task.done():
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass

    jobs = [task for task in _active_task_registry.values() if not task.done()]
    if _forge_task is not None and not _forge_task.done():
        jobs.append(_forge_task)
    for task in jobs:
        task.cancel()
    if jobs:
        _done, still_running = await asyncio.wait(
            jobs, timeout=SHUTDOWN_JOB_GRACE_SECONDS)
        if still_running:
            logger.warning(
                "%d job(s) still running after %.0f s; they will be marked "
                "interrupted on the next start",
                len(still_running), SHUTDOWN_JOB_GRACE_SECONDS,
            )
    logger.info("Background worker stopped")


# ── Main loop ──────────────────────────────────────────────────────────────────

async def _loop() -> None:
    """
    Concurrent job-pool loop.

    Each iteration:
      1. Prune completed tasks from the active set.
      2. Read max_concurrent_jobs and auto_start_jobs from settings, and
         pause if auto-start has just been turned off.
      3. While not paused and active < max, claim and launch a new job.
         With auto-start off, pause once nothing is running and nothing
         is left to claim. Neither while the saved profiles cannot be read.
      4. Sleep briefly before the next iteration.
    """
    from app.api.ws_manager import ws_manager   # avoid circular import
    global _forge_task, _auto_start_seen, _hold_seen

    loop         = asyncio.get_running_loop()
    active_tasks: dict[int, asyncio.Task] = {}  # job_id → Task
    forge_task:   asyncio.Task | None = None
    unreadable:   str | None = None     # profiles_problem() at the last pass

    while _running:
        try:
            # ── Prune finished tasks ───────────────────────────────────────
            done_ids = [jid for jid, t in active_tasks.items() if t.done()]
            for jid in done_ids:
                del active_tasks[jid]
                _active_jobs.discard(jid)
                _active_task_registry.pop(jid, None)

            if forge_task and forge_task.done():
                forge_task = None

            # ── Read current settings ──────────────────────────────────────
            with SessionLocal() as db:
                cfg = get_app_settings(db)
            max_jobs = max(1, int(cfg.get("max_concurrent_jobs", 1)))

            # ── Auto-start turned off ──────────────────────────────────────
            # Read here, on every pass, rather than where the setting is
            # written, because four places write it: the header toggle, a
            # Settings save, a settings import, and abort. The setting used
            # to be read only at start-up and when a scan began, so turning
            # it off while the worker ran stopped nothing, and every
            # Sonarr/Radarr import after that was processed as it arrived.
            #
            # Turning it on does not resume. A paused worker stays paused
            # until the user presses Resume, whichever way it was paused.
            auto_start = bool(cfg.get("auto_start_jobs", True))
            turned_off = _auto_start_seen and not auto_start
            _auto_start_seen = auto_start
            if turned_off:
                pause_worker()
                await ws_manager.broadcast_json({"event": "worker_paused"})

            # ── Hold Hard-Linked Files turned on or off ────────────────────
            # Read on every pass for the same reason, and acted on while
            # paused as well, as the queue is on screen then too. In the
            # executor: it reads every waiting file's link count.
            hold_links = bool(cfg.get("hold_hard_linked_files"))
            if hold_links != _hold_seen:
                await loop.run_in_executor(None, _refresh_holds)
                _hold_seen = hold_links
                await ws_manager.broadcast_json({"event": "queue_changed"})

            # ── Saved profiles that cannot be read ─────────────────────────
            # Every job waits where it is, in the queue and in AC3 Forge's,
            # and goes on once they are put right (profiles.profiles_problem).
            # So does a run begun with Resume: nothing being claimed is not
            # its end. Said once, as this is asked every second.
            problem = profiles_problem(cfg)
            if problem != unreadable:
                if problem:
                    logger.error("%s", problem)
                else:
                    logger.info("Your saved profiles can be read again")
                unreadable = problem

            if not _paused and not problem:
                total_active = len(active_tasks) + (1 if forge_task is not None else 0)

                # ── Forge gets first priority on any available slot ─────────
                # Checked whenever there's room for at least one more task
                # overall (regular + forge combined), not only when ALL
                # regular slots are simultaneously empty. At
                # max_concurrent_jobs > 1, requiring complete emptiness of
                # active_tasks meant the exact starvation this check exists
                # to prevent could still happen: under a continuous
                # main-queue backlog, the very same iteration's regular-claim
                # loop below refilled any freed slot the moment
                # len(active_tasks) < max_jobs held true — which is true
                # the instant even ONE slot frees up, well before
                # active_tasks could ever become fully empty. Forge
                # priority effectively never fired above
                # max_concurrent_jobs=1, reappearing under a different
                # concurrency setting. Tracking total_active explicitly
                # (rather than checking active_tasks in isolation) fixes
                # this at any concurrency level.
                if total_active < max_jobs and forge_task is None:
                    forge_result = await loop.run_in_executor(None, _has_pending_forge)
                    if forge_result:
                        forge_task = asyncio.create_task(
                            _process_next_forge(ws_manager)
                        )
                        _forge_task = forge_task
                        total_active += 1

                # ── Claim regular jobs up to the concurrency limit ─────────
                # total_active already accounts for a forge task started
                # above this iteration, so regular claims correctly stop
                # one slot short of max_jobs when forge just took one —
                # rather than the old skip-entirely-if-forge-started
                # approach, which under-utilised remaining slots at
                # max_concurrent_jobs > 2 (forge taking 1 of 3 slots should
                # still leave room to claim 2 regular jobs the same
                # iteration, not zero).
                while total_active < max_jobs:
                    job_id = await loop.run_in_executor(None, _claim_next)
                    if job_id is None:
                        break
                    logger.info("Worker picked up job %d", job_id)
                    _active_jobs.add(job_id)
                    await ws_manager.broadcast_json({"event": "job_started", "job_id": job_id})
                    task = asyncio.create_task(_run_and_broadcast(job_id, ws_manager, loop))
                    active_tasks[job_id] = task
                    _active_task_registry[job_id] = task
                    total_active += 1

                # ── A manual run has finished ──────────────────────────────
                # With auto-start off, Resume processes what is in the queue
                # and stops there: anything queued later waits for the next
                # Resume. Nothing running at this point means the forge
                # check and the claim above both ran this pass and found
                # nothing, so the queue is empty, except for a job the claim
                # skips because a revert is rewriting its file or because the
                # file is still being copied. That one stays pending until the
                # next Resume, as does one held for its hard links.
                if not auto_start and total_active == 0:
                    logger.info("Queue finished with auto-start off")
                    pause_worker()
                    await ws_manager.broadcast_json({"event": "worker_paused"})

        except asyncio.CancelledError:
            break
        except Exception:
            logger.exception("Unhandled error in worker loop — backing off 5 s")
            await asyncio.sleep(5)
            continue

        await asyncio.sleep(1)


async def _run_and_broadcast(
    job_id: int, ws_manager, loop: asyncio.AbstractEventLoop
) -> None:
    """Wrap _run_job with the completed broadcast."""
    cancelled = False
    try:
        await _run_job(job_id, ws_manager, loop)
    except asyncio.CancelledError:
        # Two things cancel a job task, and they leave the row differently.
        # abort_job() marks it "cancelled" before calling task.cancel();
        # stop_worker() cancels it as the container shuts down and leaves
        # it at "processing", which the finally below puts back in the
        # queue. We re-raise so the task still ends cancelled — the
        # broadcast itself happens in the finally below, which runs to
        # completion even under cancellation (see the note there). This
        # branch exists so a cancellation is explicit and logged rather
        # than an unlabelled BaseException silently skipping past `except
        # Exception`.
        cancelled = True
        logger.info("Job %d cancelled — finalising", job_id)
        raise
    except Exception:
        logger.exception("_run_job raised for job %d — attempting emergency cleanup", job_id)
    finally:
        # This block runs on EVERY exit path — normal return, exception,
        # and cancellation. It is safe under cancellation specifically
        # because abort_job() and stop_worker() each issue a single
        # task.cancel(): the resulting CancelledError is delivered once, at
        # _run_job's await, so by the time control reaches here the
        # cancellation is already consumed and the awaits below (executor
        # calls + the broadcast) complete normally. That's what guarantees
        # EVERY connected client gets the "cancelled" job_completed event,
        # not just the one that clicked abort (which also re-fetches over
        # REST). Verified empirically.
        #
        # A cancelled job still at "processing" was cut off by a shutdown
        # (an abort has already marked its row). It goes back to the queue
        # before anything below reads the row, so the emergency net does
        # not take it for a job whose finalisation failed.
        if cancelled:
            await loop.run_in_executor(None, _requeue_cut_off_job, job_id)
        await _after_job(job_id, ws_manager, loop)


async def _after_job(job_id: int, ws_manager, loop: asyncio.AbstractEventLoop) -> None:
    """
    What follows a job's end: the completed broadcast, and after a success
    the Sonarr, Radarr and Plex notices and the re-check, then the email.

    Run by _run_and_broadcast for every job, and by start_worker for a job
    startup recovery finished (_recover_from_swap_record), which would
    otherwise leave Sonarr unaware that Movie.mkv had become Movie.mp4.
    """
    post_job = await loop.run_in_executor(None, _load_post_job_data, job_id)
    if post_job:
        final = post_job["final"]
        # Safety net: if the job is still "processing" after _run_job
        # returned (e.g. _finish_job's commit failed and the rollback
        # left the row unchanged), force it to "failed" via a minimal
        # fresh session so the frontend doesn't stay stuck at 100%.
        if final.get("status") == "processing":
            logger.warning(
                "Job %d still in 'processing' state after completion — "
                "forcing to 'failed' via emergency cleanup",
                job_id,
            )
            await loop.run_in_executor(
                None, _emergency_fail_job, job_id,
                "Job did not complete cleanly (finalisation failed)",
            )
            final = final.copy()
            final["status"] = "failed"
            final["error"]  = "Finalisation failed — check container logs"

        await ws_manager.broadcast_json({
            "event":    "job_completed",
            "job_id":   job_id,
            "status":   final["status"],
            "filename": final["filename"],
            "error":    final["error"],
        })

        # Post-job *arr notifications — only for real successes.
        # sonarr/radarr data was already read in the same session as
        # `final` above (see _load_post_job_data) rather than each
        # opening its own separate connection here.
        if final.get("status") == "success":
            if post_job["sonarr"]:
                asyncio.create_task(
                    _trigger_arr_notify(
                        post_job["sonarr"], loop, notify_sonarr,
                        restore_episode_quality, "Sonarr",
                    )
                )
            if post_job["radarr"]:
                asyncio.create_task(
                    _trigger_arr_notify(
                        post_job["radarr"], loop, notify_radarr,
                        restore_movie_quality, "Radarr",
                    )
                )
            # A file that came with neither ID: a scan found it.
            if post_job["lookup"]:
                asyncio.create_task(
                    _find_then_notify(
                        post_job["lookup"], loop,
                        functools.partial(_remember_arr_id_on_job, job_id),
                        f"job {job_id}",
                    )
                )

            # Plex — independent of Sonarr/Radarr. Fires a lightweight
            # refresh for every successful job; reprocessed files
            # additionally get queued for a delayed explicit Analyze
            # (see _load_plex_notify_data for why both are needed).
            plex_data = await loop.run_in_executor(
                None, _load_plex_notify_data, job_id,
            )
            if plex_data:
                asyncio.create_task(_trigger_plex_notify(plex_data, loop))

            # A language answered while this job ran. Only after a
            # success: a failed or aborted job leaves it to the next scan
            # or a retry, rather than queueing a job nobody asked for.
            await loop.run_in_executor(None, _reevaluate_after_job, job_id)

        # Email — runs for BOTH success and failure, unlike the blocks
        # above. A success quietly resets the consecutive-failure
        # breaker (even if email is currently disabled, so the state
        # stays accurate if it's re-enabled later); a failure may
        # trigger an email depending on the breaker's current state.
        # See _load_email_notify_data's docstring for the full logic.
        if final.get("status") in ("success", "failed", "dry_run"):
            email_data = await loop.run_in_executor(
                None, _load_email_notify_data, job_id,
            )
            if email_data:
                asyncio.create_task(_trigger_email_notify(email_data, loop))


def _is_corrupt_audio_copy_failure(error: str | None) -> bool:
    """
    Return True if the error is specifically caused by corrupt audio frames
    in a stream that was being copied.

    All four conditions must be present:
      "aost#"      — audio output stream (not vost# video, not sost# subtitle)
      "/copy"      — the stream was being copied
      "error submitting a packet to the muxer" — the muxer rejected the packet
      "invalid data found" — the packet data itself is corrupt/malformed

    This combination uniquely identifies corrupt source audio frames. It cannot
    trigger for:
      - Video errors (vost# not aost#)
      - Subtitle errors (sost# not aost#)
      - Disk / permission errors (different error text entirely)

    Note: the subtitle encoding failure handler (_is_subtitle_encoding_failure)
    runs BEFORE this check in _run_job.  A subtitle-caused cascade that also
    produces an aost#/copy line is already caught there and never reaches here.
    """
    if not error:
        return False
    lower = error.lower()
    return (
        "aost#" in lower
        and "/copy" in lower
        and "error submitting a packet to the muxer" in lower
        and "invalid data found" in lower
    )


def _is_unknown_timestamp_audio_failure(error: str | None) -> bool:
    """
    Sibling to _is_corrupt_audio_copy_failure above — the same outcome (the
    audio cannot be copied), but a genuinely different root cause, so kept
    as a separate, narrowly-scoped function rather than folded into that
    one's conditions, which specifically and accurately claim to identify
    corrupt packet DATA — not this.

    This one is source audio packets that simply have no usable timestamp
    at all — most often seen in older/non-standard AVI files, where the
    container itself doesn't reliably carry per-packet timing the way
    more modern formats do. A pure stream copy has nothing to preserve in
    that case.

    All four conditions must be present:
      "aost#"      — audio output stream (not vost# video, not sost# subtitle)
      "/copy"      — the stream was being copied
      "error submitting a packet to the muxer" — the muxer rejected the packet
      "can't write packet with unknown timestamp" — the specific reason:
        no usable timestamp, not corrupt data (that's the sibling function)
    """
    if not error:
        return False
    lower = error.lower()
    return (
        "aost#" in lower
        and "/copy" in lower
        and "error submitting a packet to the muxer" in lower
        and "can't write packet with unknown timestamp" in lower
    )


# What a job that hit audio it cannot copy is recorded as failing with. The
# testlib explorer reads the first sentence to tell this refusal from any
# other failure (tools/testlib/explore.py).
UNCOPYABLE_AUDIO = (
    "The audio in this file cannot be copied without re-encoding it, and "
    "Remuxarr does not re-encode audio. The file has been left as it was."
)


# What a job or an AC3 Forge run is recorded as failing with when its
# output lacks a track it was made to keep (stream_check.lost_tracks). A full
# scan queues the file again, as after any failure whose cause is not known:
# the cases that are known are left alone before a job starts.
LOST_TRACKS = (
    "The new file lacks a track it should hold, so it was not put in place. "
    "The file has been left as it was."
)

# What a job or an AC3 Forge run is recorded as failing with when its
# output would lose some of the file's own tags (_lost_tags_error). The
# testlib explorer reads the first sentence, as for UNCOPYABLE_AUDIO, and so
# does a scan, which does not queue such a file again unchanged
# (scanner._held_back).
LOST_TAGS = (
    "Writing this file would lose tags it holds, and Remuxarr does not drop "
    "a file's own tags. The file has been left as it was."
)

# What the same run is recorded as failing with when its output would lose
# a video stream's Dolby Vision record (probe.lost_dolby_vision). Unlike
# LOST_TAGS, a scan queues the file again: the likely cause, a job whose
# first probe of the file failed and so did not ask FFmpeg for the record,
# goes away on a retry. The explorer counts it as a finding, since a job
# and a Forge run keep the record on purpose.
LOST_DOLBY_VISION = (
    "Writing this file would lose what marks its video as Dolby Vision, and "
    "Remuxarr does not drop it. The file has been left as it was."
)


# What the same run is recorded as failing with when its output would lose
# the order its chapters play it in (mkvtoolnix.has_ordered_chapters).
# mkvpropedit writes them back after FFmpeg drops them
# (mkvtoolnix.put_back_after_job, put_back_after_forge), so this is met only
# where that failed. Without it the file came out playing straight through,
# and the next re-check, finding no ordered chapters, made it an MP4. A scan
# does not queue it again unchanged, as for LOST_TAGS: the same run would
# fail the same way.
LOST_PLAY_ORDER = (
    "Writing this file would lose the order its chapters play it in, and "
    "Remuxarr does not drop it. The file has been left as it was."
)


async def _put_back_mp4_tags(input_path: str, produced_path: str,
                             container: str | None) -> str | None:
    """
    Put an MP4's own tags back into the file FFmpeg made of it, as they were
    (itunes_tags). None when they are there, or when FFmpeg had written them
    all alike; otherwise the error that stops the run, as the tags it lost
    are ones _lost_tags_error cannot see. Run in the staging hook before that
    looks, and once the source is known to be the file the command was built
    for: it made the room, in an MP4 alone. container is what the new file is
    written as.
    """
    if container != "mp4":
        return None
    loop = asyncio.get_running_loop()
    items = await loop.run_in_executor(None, itunes_tags.to_put_back, input_path)
    if items is None:
        return "Could not read the file's own tags, so it has been left as it was."
    if not items:
        return None
    problem = await loop.run_in_executor(None, itunes_tags.put_back, items, produced_path)
    return None if problem is None else f"{LOST_TAGS} They could not be put back: {problem}."


async def _lost_tags_error(input_path: str, produced_path: str, dropped=(),
                           removed=frozenset(), added_audio: int = 0,
                           timeout_seconds: float | None = None) -> str | None:
    """
    None when the finished output holds every track it should, and keeps every
    one of the source's own tags, every video stream's Dolby Vision record, and
    the order a Matroska's chapters play it in, or else the error that stops the
    run before the source is touched (stream_check.lost_tracks,
    probe.lost_file_tags, probe.lost_dolby_vision,
    mkvtoolnix.has_ordered_chapters). Run in the staging hook, where both
    files exist and nothing has been written over.

    removed is the source's streams the job drops or extracts. added_audio is
    for AC3 Forge's own track, as in lost_tracks.

    dropped are tags the job may lose, a conversion to MP4 under
    mp4_lost_tag_handling "drop_tags" (ProcessingDecision.dropped_tags):
    exactly those, by the names lost_file_tags gives, and no other.

    The tracks and Dolby Vision first: a refusal over tags is an accepted loss
    to the testlib explorer, and one naming both would hide these there.

    A file that cannot be probed stops the run too, with that said: a tag
    cannot be shown kept on a file nothing could read.
    """
    loop = asyncio.get_running_loop()
    try:
        source = await loop.run_in_executor(None, probe_file, input_path)
        output = await loop.run_in_executor(None, probe_file, produced_path)
    except ProbeError as exc:
        return f"Could not check that the file keeps its own tags, so it has been left as it was: {exc}"
    lacking = await stream_check.lost_tracks(
        [stream_check.Wanted(t["track_type"], input_path, t["stream_index"])
         for t in extract_tracks(source) if t["stream_index"] not in removed],
        [t["track_type"] for t in extract_tracks(output)],
        added_audio=added_audio, timeout_seconds=timeout_seconds)
    if lacking:
        return f"{LOST_TRACKS} It lacks {lacking}."
    lost = lost_dolby_vision(source, output)
    if lost:
        return f"{LOST_DOLBY_VISION} It would lose: {', '.join(lost)}."
    from_matroska = "matroska" in ((source.get("format") or {}).get("format_name") or "")
    if from_matroska and await loop.run_in_executor(
            None, mkvtoolnix.has_ordered_chapters, input_path):
        if not await loop.run_in_executor(None, mkvtoolnix.has_ordered_chapters, produced_path):
            return LOST_PLAY_ORDER
    # A Matroska written as an MP4 holds some of its tags under the MP4's
    # names (mkvtoolnix.mp4_tags), which the job wrote there.
    tags = mkvtoolnix.Mp4Tags({}, {})
    if (from_matroska
            and "mp4" in ((output.get("format") or {}).get("format_name") or "")):
        tags = await loop.run_in_executor(None, mkvtoolnix.mp4_tags_of, input_path)
    lost = [tag for tag in lost_file_tags(source, output, tags.kept_as, tags.others)
            if tag not in dropped]
    if lost:
        return f"{LOST_TAGS} It would lose: {', '.join(lost)}."
    return None


def _explain_failure(error: str | None) -> str | None:
    """
    The error a failed job is recorded with: FFmpeg's own, or, for audio
    that cannot be copied, a plain statement of that in front of it.

    Such a job used to be run again with every kept audio track re-encoded
    to AAC. That was the one place the pipeline re-encoded anything, against
    what the README promises; it re-encoded every kept audio track, not
    only the one FFmpeg had refused; and the plan the job showed still said
    "copy". Now the job fails, the source untouched as after any failure,
    and says why. FFmpeg's text is kept after the explanation, since it
    names the stream.
    """
    if _is_corrupt_audio_copy_failure(error):
        why = "An audio track has corrupt frames."
    elif _is_unknown_timestamp_audio_failure(error):
        why = "An audio track has packets with no timestamps."
    else:
        return error
    return f"{UNCOPYABLE_AUDIO} {why}\n\nFFmpeg: {error}"


def _removed_indices(decision: ProcessingDecision) -> set[int]:
    """The input streams a decision leaves out of the output file."""
    return {a.stream_index for a in decision.actions
            if a.action_type in ("drop_track", "extract_subtitle")}


def _is_subtitle_encoding_failure(error: str | None) -> bool:
    """
    Return True if the error string looks like a subtitle-encoding failure
    rather than a video/audio or filesystem problem.

    Used by BOTH execution paths in _run_job to decide whether to flag for
    manual review instead of failing the job outright:
      • combined pass — a subtitle decode failure cascades and kills the
        whole multi-output command even though the video/audio was fine;
      • two-pass extraction loop — the same underlying file fails its
        standalone `-map 0:N -c:s srt` command instead.
    Either way, the user should get the per-track Keep/Remove review
    rather than a raw failure (or, worse, a silent drop).

    Patterns are encoding/decoding-specific and won't false-positive on
    video/audio, filesystem, or container-capability failures — "sist#"
    only appears in the combined multi-output form, while "invalid utf-8"
    and "sub_charenc" match the single-command form. FFmpeg's canonical
    message for the exact production case this exists for is "Invalid
    UTF-8 in decoded subtitles text; maybe missing -sub_charenc option",
    which matches on two of the three patterns. A bare "subtitle"
    catch-all was deliberately removed — see the note at the return.
    """
    if not error:
        return False
    lower = error.lower()
    # Patterns are encoding/decoding-specific and won't false-positive on
    # video/audio, filesystem, or container-capability failures. Two
    # bare-substring catch-alls have been removed for exactly that
    # reason: "subtitle" (matched "...WebVTT subtitles are supported for
    # WebM", a container rejection) and "mov_text" (would match a
    # container/mux error naming that codec — e.g. muxing a kept mov_text
    # track into a non-MP4 output). The canonical encoding failure
    # ("Invalid UTF-8 in decoded subtitles text; maybe missing
    # -sub_charenc option") still matches via both "invalid utf-8" and
    # "sub_charenc", so no real coverage is lost.
    return any(pat in lower for pat in (
        "invalid utf-8",     # the actual decode diagnostic for non-UTF-8 text subs
        "sub_charenc",       # FFmpeg's hint for the encoding issue
        "sist#",             # FFmpeg's notation for subtitle input streams in combined commands
    ))


def _flag_subtitle_encoding_review(
    job_id: int,
    subtitle_pairs: list[tuple[int, str]],
    tracks: list[dict],
) -> None:
    """
    Transition a job that failed due to subtitle encoding issues from
    "processing" to "manual_review" so the user can decide whether to
    keep the problematic subtitle tracks embedded or drop them.

    Mirrors exactly what the scanner does when it encounters image-based
    subtitle tracks (PGS/VOBSUB): sets MediaFile.status = "manual_review",
    transitions the QueueItem to status = "manual_review", and populates
    review_subtitles with the track details for the Review page UI.
    """
    failed_stream_indices = {si for si, _ in subtitle_pairs}

    # Build the review_subtitles payload from the track metadata we already
    # have in memory — the same shape decision.py's subtitle gates produce,
    # which the Review page renders one choice per entry.
    #
    # Each entry names its own problem, as the gates' entries do. "encoding"
    # marks a track that must not be offered Extract, because extracting it
    # is exactly what just failed. /review/apply (queue._answer_subtitle_
    # review) enforces that from the item-level review_reason set below,
    # which is exact for this review: it only ever holds the tracks whose
    # extraction failed.
    flagged = [
        {
            "stream_index": t["stream_index"],
            "language":     t.get("language") or "und",
            "codec":        t.get("codec") or "",
            "is_forced":    bool(t.get("is_forced", False)),
            "title":        t.get("title"),
            "reason":       "encoding",
            # Its own BCP 47 language, as the gates' entries carry it: the
            # Review page shows its region or script (queue._shown_region).
            "language_ietf": t.get("language_ietf"),
        }
        for t in tracks
        if t.get("track_type") == "subtitle"
        and t["stream_index"] in failed_stream_indices
    ]

    track_desc = ", ".join(
        f"{(f['language'] or 'und').upper()} {f['codec']}"
        f"{' (forced)' if f['is_forced'] else ''}"
        for f in flagged
    )
    n = len(flagged)
    reason = (
        f"Contains {n} subtitle track{'s' if n > 1 else ''} "
        f"({track_desc}) with non-UTF-8 encoded characters that cannot be "
        f"extracted to external SRT — manual review required to decide "
        f"whether to keep {'them' if n > 1 else 'it'} embedded or remove "
        f"{'them' if n > 1 else 'it'}."
    )

    with SessionLocal() as db:
        job = db.get(QueueItem, job_id)
        if job:
            file = db.get(MediaFile, job.file_id)

            if not flagged:
                # No Track row matched any failing stream index — reachable
                # when the stored tracks are stale relative to the file on
                # disk. Two reasons not to raise a manual review here:
                #
                # 1. There is nothing to review. The Review page renders one
                #    Keep/Remove row per flagged track, so the user would get
                #    an empty decision, and `reason` above degrades to the
                #    nonsense "Contains 0 subtitle track () with non-UTF-8
                #    encoded characters".
                #
                # 2. It corrupted an unrelated signal. review_subtitles IS NULL
                #    was the discriminator for "this review came from the
                #    undefined-audio-count gate" — the bulk resolver and the
                #    approve endpoint, both since removed, relied on it, and
                #    session._release_threshold_holds still does. Writing a
                #    NULL here made a subtitle-encoding review indistinguishable
                #    from a threshold review, so approving it set
                #    und_audio_threshold_acknowledged on a file that never
                #    tripped that gate, permanently exempting it.
                #
                # Failing is both honest and actionable: a rescan refreshes the
                # Track rows, after which a retry flags the real tracks.
                logger.warning(
                    "Job %d failed on subtitle encoding but no stored track "
                    "matched stream indices %s — the track records are stale. "
                    "Failing the job rather than raising an empty review.",
                    job_id, sorted(failed_stream_indices),
                )
                job.status        = "failed"
                job.error_message = (
                    "Subtitle extraction failed on non-UTF-8 encoded text, but "
                    "the affected tracks could not be identified from this "
                    "file's stored track list. Re-scan the file to refresh its "
                    "track data, then retry."
                )
                job.completed_at   = utcnow()
                job.progress       = 0.0
                job.current_action = None
                if file:
                    file.status = "error"
            else:
                job.status           = "manual_review"
                job.reason           = reason
                job.review_subtitles = json.dumps(flagged)
                # No gate raised this, so it names itself. Left null it was
                # read as an image-subtitle review, and resolving those in
                # bulk re-decided the file, which cannot see an encoding
                # failure: the same extraction was queued, failed the same
                # way, and the file came straight back here.
                job.review_reason    = "subtitle_encoding"
                job.error_message    = None
                job.progress         = 0.0
                job.current_action   = None
                job.started_at       = None
                if file:
                    file.status = "manual_review"
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise


def _has_pending_forge() -> bool:
    """
    Quick check: are there any forge jobs waiting to be processed?

    Must match the statuses claim_next_forge_job() actually claims
    (["pending", "undo_pending"]) — checking only "pending" here was a bug:
    undo jobs would be set to "undo_pending" by the API endpoint but this
    gate would never see them as pending work, so the worker loop would
    never create a forge_task and the job would sit at "undo_pending"
    (shown as "REMOVING…" in the UI) forever.
    """
    with SessionLocal() as db:
        return db.query(Ac3ForgeJob).filter(
            Ac3ForgeJob.status.in_(["pending", "undo_pending"])
        ).first() is not None


# ── Job execution ──────────────────────────────────────────────────────────────

async def _run_job(job_id: int, ws_manager, loop: asyncio.AbstractEventLoop) -> None:
    """Load job data, run FFmpeg (or dry-run), then persist the result."""
    job_data = await loop.run_in_executor(None, _load_job_data, job_id)
    if job_data is None:
        return

    job_dict, file_dict, tracks, app_cfg, decision = job_data

    extract_actions = [
        a for a in decision.actions if a.action_type == "extract_subtitle"
    ]

    # ── Dry run ────────────────────────────────────────────────────────────
    if job_dict["is_dry_run"]:
        # A preview of a job that would be refused is reported the way the
        # real run would end, so the collision shows up before it is real.
        taken = _output_name_taken(
            file_dict["path"], determine_output_path(file_dict["path"], decision))
        if taken:
            logger.warning("[DRY RUN] Job %d: %s", job_id, taken)
            await loop.run_in_executor(None, _finish_job, job_id, False, None, None, taken)
            return
        logger.info("[DRY RUN] Job %d: would process %s", job_id, file_dict["path"])
        for action in extract_actions:
            logger.info("[DRY RUN] Job %d: would extract subtitle → %s",
                        job_id, action.external_path)
        await asyncio.sleep(0.3)
        await loop.run_in_executor(None, _finish_job, job_id, True, None, None, None)
        return

    input_path  = file_dict["path"]
    output_path = determine_output_path(input_path, decision)

    # ── The output name is free ────────────────────────────────────────────
    # Before anything is captured, run or written. The guard below catches
    # a file that APPEARS at the output name during the job; one that was
    # there from the start would pass it and be overwritten. See
    # _output_name_taken.
    taken = _output_name_taken(input_path, output_path)
    if taken:
        logger.error("Job %d: %s", job_id, taken)
        await loop.run_in_executor(None, _finish_job, job_id, False, None, None, taken)
        return

    # ── What the job started from ──────────────────────────────────────────
    # The source, as it was before _load_job_data read it, and the name a
    # container change will write to, as it is now. Checked again before the
    # revert capture and once more after the output has been copied beside
    # its destination, just before it replaces anything: if either has
    # changed, something else wrote to the library while this job ran, and
    # swapping the output in would overwrite or resurrect a file this job
    # never read. Sonarr or Radarr importing an upgrade, deleting or renaming
    # are the ordinary causes.
    source_print = file_dict["source_print"]
    target_print = (_fingerprint(output_path)
                    if output_path != input_path else None)
    changed: list[str] = []    # why the job stopped, once it has

    def what_changed() -> str | None:
        name = os.path.basename(input_path)
        now = _fingerprint(input_path)
        if now != source_print:
            if now is None:
                return f"{name} is no longer there (deleted or renamed)"
            return f"{name} was replaced or modified"
        if output_path != input_path and _fingerprint(output_path) != target_print:
            return (f"{os.path.basename(output_path)} appeared or changed at "
                    f"the name this job writes to")
        # Under keep_both a subtitle extracted onto a name that holds a file
        # would overwrite it, so one that arrived at an extraction name while
        # the job ran (Bazarr reacting to the same import, typically) stops
        # it like any other change. Re-decided, the job then numbers past
        # the new file. The other two modes deal with it at the swap.
        if srt_mode == "keep_both":
            for path in will_create:
                if path not in written_here and os.path.exists(path):
                    return (f"{os.path.basename(path)} appeared beside it, at a "
                            f"name this job extracts a subtitle to")
        return None

    def stop_if_changed() -> str | None:
        detail = what_changed()
        if detail is None:
            return None
        message = (f"The file changed on disk while it was being processed: "
                   f"{detail}. Nothing was written.")
        changed.append(message)
        logger.warning("Job %d: %s", job_id, message)
        return message

    def failed_over_a_change() -> bool:
        """
        Asked about a run that failed. On an NFS share the old file cannot be
        read on once another takes its place ("Stale file handle"), so the run
        ends before either of the looks above.

        A film gone with its folder is what a lost share looks like, and that
        is a failure, as it is for one gone before its turn (_load_job_data).
        """
        return (not out_of_reach(input_path, app_cfg.get("scan_paths"))
                and stop_if_changed() is not None)

    async def on_before_swap() -> str | None:
        # The subtitle names that hold a file before any output of this job
        # goes in, which are the names Sonarr or Radarr can have linked to
        # the source. Taken at the first swap only, since the two-pass path
        # swaps each extraction in a run of its own before the remux, and
        # before make_room, whose moves create names nothing held. Renamed
        # once the source is gone after a container change (complete).
        if not held_before:
            held_before.append(sidecars_beside(input_path))
        return stop_if_changed() or make_room(
            [p for p in extraction_targets if p not in written_here])

    # ── The swap record ────────────────────────────────────────────────────
    # Written just before each swap, so a crash after it leaves startup
    # recovery what it needs to tell whether this job replaced anything,
    # and to finish it if it did: see _recover_from_swap_record. The
    # two-pass path swaps each extracted subtitle in its own run and the
    # remux last, so the record gathers the outputs of every run.
    swap_record: dict = {
        "main": output_path,
        "source": ({"path": input_path, "size": source_print[0],
                    "mtime": source_print[1]} if source_print else None),
        "outputs": [],
    }

    async def on_swap_ready(staged: list[tuple[str, str]]) -> str | None:
        for part, final in staged:
            print_ = _fingerprint(part)
            if print_ is None:
                return (f"The staged copy of {os.path.basename(final)} is "
                        f"missing. Nothing was replaced.")
            swap_record["outputs"] = [e for e in swap_record["outputs"]
                                      if e["path"] != final]
            swap_record["outputs"].append(
                {"path": final, "part": part,
                 "size": print_[0], "mtime": print_[1]})
        swap_record["revert"] = (dataclasses.asdict(captured[0])
                                 if captured else None)
        swap_record["created_files"] = sorted(will_create)
        swap_record["moved_aside"] = [list(m) for m in moved_aside]
        swap_record["sidecars_before"] = held_before[0] if held_before else []
        # For the end of the job, crash or not: the subtitles it extracts
        # while their language is being asked about, one of which can be
        # answered before then (answered_subtitles).
        swap_record["asked_about"] = [
            [m["stream_index"], m["extracted_path"]]
            for m in decision.subtitle_language_mismatches if m["extracted_path"]]
        return await loop.run_in_executor(
            None, _write_swap_record, job_id, json.dumps(swap_record))

    def undo_own_files() -> None:
        # A job that ends without success leaves the video as it was, every
        # subtitle still in it. The two-pass path has by then extracted some
        # of them beside it, and those used to be left there as harmless:
        # a retry would overwrite them. Under keep_both a retry treats them
        # as someone else's and numbers past them instead, and every failed
        # attempt added another Movie.en.N.srt; embedded_first moves them
        # aside, to the same effect. So they go, and the retry extracts to
        # the same names again.
        #
        # Only what this job wrote: a planned name it had not reached yet
        # may hold a file another program put there while the job ran, and
        # removing every planned name deleted that file. What embedded_first
        # moved aside for them goes back to its name.
        for path in written_here:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.warning("Job %d: could not remove %s: %s", job_id, path, exc)
        written_here.clear()
        for old, new in reversed(moved_aside):
            try:
                if not os.path.exists(old):
                    os.rename(new, old)
            except OSError as exc:
                logger.warning("Job %d: could not move %s back to %s: %s",
                               job_id, new, old, exc)
        moved_aside.clear()

    async def stop_for_change() -> None:
        # Stopped by the check above, with nothing swapped into place. What
        # this job produced describes a file that is no longer the one on
        # disk, so it all goes: the revert sidecar, and any subtitle files
        # the two-pass path extracted from the old source before it was
        # refused. Then the job is cancelled rather than failed, and
        # whatever is at the path now is decided afresh: a webhook
        # announcing the new file while this job ran found the job in
        # progress and queued nothing of its own.
        for stale in captured:
            delete_sidecar(stale.sidecar_path)
        undo_own_files()
        await loop.run_in_executor(
            None, _cancel_for_changed_source, job_id, changed[0]
        )

    # ── Room for an extracted subtitle (embedded_first) ────────────────────
    # The decision gave each extracted subtitle its own name whatever is
    # already there. Under embedded_first, a file holding that name when the
    # subtitle is about to be swapped in is moved to the next free number
    # first, so the embedded track takes the name and nothing is lost. At
    # the swap rather than at the start, so one that arrived while the job
    # ran is kept the same way. The name it freed is one this job then
    # creates, so a revert removes the extracted file; the moved one keeps
    # its new number, which the setting's description says.
    srt_mode = app_cfg.get("existing_srt_handling", "keep_both")
    extraction_targets = [a.external_path for a in extract_actions if a.external_path]
    written_here: set[str] = set()       # two-pass extractions already in place
    moved_aside: list[tuple[str, str]] = []
    held_before: list[list[str]] = []    # see on_before_swap
    def make_room(paths: list[str]) -> str | None:
        if srt_mode != "embedded_first" or not paths:
            return None
        try:
            moves = _move_aside(paths, input_path, {t.casefold() for t in extraction_targets})
        except OSError as exc:
            message = (f"Could not move an existing subtitle file aside to make "
                       f"room for the extracted one: {exc}. Nothing was replaced.")
            logger.error("Job %d: %s", job_id, message)
            return message
        for old, new in moves:
            logger.info("Job %d: moved existing %s to %s", job_id,
                        os.path.basename(old), os.path.basename(new))
            moved_aside.append((old, new))
            will_create.append(old)
        return None

    # ── Disk space pre-flight ──────────────────────────────────────────────
    # Check before spawning FFmpeg to give a clear, immediate error rather
    # than a cryptic mid-encode failure.  Skipped if stat() is unavailable
    # (e.g. some NFS mounts) — warning is logged but the job proceeds.
    file_size = file_dict.get("size") or 0
    if file_size > 0:
        temp_dir   = _pick_temp_dir(input_path)
        output_dir = os.path.dirname(os.path.abspath(output_path))
        for label, directory in [("temp dir", temp_dir), ("output dir", output_dir)]:
            try:
                os.makedirs(directory, exist_ok=True)
                free = shutil.disk_usage(directory).free
                if free < file_size:
                    def _fmt(n: float) -> str:
                        for unit in ("B", "KB", "MB", "GB", "TB"):
                            if n < 1024 or unit == "TB":
                                return f"{n:.1f} {unit}"
                            n /= 1024
                    msg = (
                        f"Insufficient disk space in {label} "
                        f"({directory}) — need {_fmt(file_size)}, "
                        f"have {_fmt(free)} free"
                    )
                    logger.error("Job %d: %s", job_id, msg)
                    await loop.run_in_executor(
                        None, _finish_job, job_id, False, None, None, msg
                    )
                    return
            except OSError as exc:
                logger.warning(
                    "Job %d: disk space check failed for %s (%s) — proceeding",
                    job_id, directory, exc,
                )

    # ── Timeout ────────────────────────────────────────────────────────────
    timeout_minutes  = app_cfg.get("job_timeout_minutes", 120)
    timeout_seconds  = float(timeout_minutes) * 60 if timeout_minutes else None

    # ── Progress callback ──────────────────────────────────────────────────
    async def on_progress(prog: FFmpegProgress) -> None:
        # Fire-and-forget DB write (non-blocking)
        # run_in_executor schedules the sync DB write on the thread pool
        # and returns a Future immediately — no create_task wrapper needed.
        loop.run_in_executor(
            None, _update_progress, job_id, prog.percent, prog.current_action
        )
        await ws_manager.broadcast_json({
            "event":          "job_progress",
            "job_id":         job_id,
            "progress":       round(prog.percent, 1),
            "current_action": prog.current_action,
        })

    # ── Execute ────────────────────────────────────────────────────────────
    #
    # Single-pass optimisation: when the job includes BOTH subtitle
    # extractions AND a main remux (the overwhelming common case), run a
    # single FFmpeg command that reads the source file once and writes all
    # outputs simultaneously.  This halves the read I/O vs. the previous
    # two-pass approach, which is the dominant cost on HDD arrays.
    #
    # Falls back to the original two-pass approach for jobs that only have
    # subtitle extractions or only have a main remux (no combined work).
    #
    # NOT dead code, despite reading like it — the else-branch is the MAJORITY
    # path. Measured against the 18-file sample library at production
    # defaults: 5 records take the combined path and 13 take this one. The
    # common case is a file with NO extractable text subtitle —
    # none at all, or only PGS/VOBSUB, which are image-based and never
    # extracted to SRT — where extract_actions is empty and the whole job is
    # a plain remux.
    #
    # The reachability argument also has to hold on BOTH sides of the `and`,
    # not just one: extract_actions empty is ordinary, and a file needing only
    # extraction with no other work reaches it too.
    non_extract_actions = [
        a for a in decision.actions if a.action_type != "extract_subtitle"
    ]
    use_combined = bool(extract_actions) and bool(non_extract_actions)

    # ── Revert point capture ───────────────────────────────────────────────
    # The hook fires inside run_staged_subprocess, after FFmpeg has
    # succeeded and before the result is copied anywhere — the first point
    # where the source and the result both exist, and the one capture
    # needs, since it reads the result from the temp directory. See
    # revert_capture.py.
    #
    # The captured sidecar is held here rather than recorded immediately:
    # the run can still fail after the hook (staging can hit ENOSPC), and a
    # revert point for a job that never happened is worse than none. Every
    # exit below either records it or deletes it.
    captured: list[CapturedRevertPoint] = []

    will_create = _files_the_job_will_create(extract_actions)

    # Which input streams the job removes, so capture follows each kept
    # track to where the job put it instead of matching it by metadata the
    # job may have just rewritten. See revert_capture._pins.
    removed_by_this_run = frozenset(_removed_indices(decision))

    async def on_before_staging(produced_path: str) -> str | None:
        # Cleared BEFORE capturing, not after.
        #
        # Each job runs its command once, so the hook fires once. Should a
        # job ever run it again, anything an earlier attempt left behind
        # has no row and must not accumulate. Doing that afterwards looked
        # equivalent and was not: sidecar_path_for is deterministic on
        # (file_id, job_id), both unchanged across attempts, so the "stale"
        # path is the same path the capture above just wrote. It would
        # have deleted the new sidecar and then recorded a row pointing at
        # nothing.
        for stale in captured:
            delete_sidecar(stale.sidecar_path)
        captured.clear()

        # Before capturing, not only at the swap. Capture probes the
        # source to record what it was: a replaced source would be
        # recorded as the original, and a missing one, with a revert point
        # required, fails the job outright before the swap check is ever
        # reached.
        stopped = stop_if_changed()
        if stopped:
            return stopped

        # Before the capture, so a run that is refused spends nothing on a
        # revert point it would only discard.
        lost = (await _put_back_mp4_tags(input_path, produced_path, decision.target_container)
                or await _lost_tags_error(input_path, produced_path,
                                          dropped=decision.dropped_tags,
                                          removed=removed_by_this_run,
                                          timeout_seconds=timeout_seconds))
        if lost:
            return lost
        if decision.dropped_tags:
            logger.info("Job %d: dropping tags an MP4 cannot hold, as Tags an MP4 "
                        "Can't Hold says: %s", job_id, ", ".join(decision.dropped_tags))

        result, error = await revert_capture.capture(
            input_path    = input_path,
            produced_path = produced_path,
            file_id       = file_dict["id"],
            job_id        = job_id,
            app_cfg       = app_cfg,
            removed       = removed_by_this_run,
        )
        if result:
            captured.append(result)
        return error

    try:
        if use_combined:
            subtitle_pairs = [
                (a.stream_index, a.external_path) for a in extract_actions
            ]
            result, _ = await execute_ffmpeg_combined(
                input_path          = input_path,
                output_path         = output_path,
                decision            = decision,
                all_tracks          = tracks,
                subtitle_extractions= subtitle_pairs,
                job_id              = job_id,
                progress_callback   = on_progress,
                timeout_seconds     = timeout_seconds,
                before_staging      = on_before_staging,
                before_swap         = on_before_swap,
                on_swap_ready       = on_swap_ready,
            )

            if not result.success and _is_subtitle_encoding_failure(result.error):
                # The subtitle decode failure cascaded to kill the entire
                # combined command even though the video/audio was fine.
                # This happens with mov_text (and similar text-based codecs)
                # that contain non-UTF-8 encoded characters — FFmpeg can't
                # decode them to SRT, and the error kills all outputs in the
                # same invocation.
                #
                # Rather than silently falling back to remux-only (which
                # would drop the subtitle entirely without telling the user),
                # transition this job to manual_review so the user can
                # explicitly choose to keep the subtitle embedded as-is or
                # drop it. This matches how image-based subtitle conflicts
                # are handled (PGS/VOBSUB gate in decision.py).
                logger.warning(
                    "Combined pass failed due to subtitle encoding issue for job %d "
                    "(%s) — flagging for manual review (subtitle stream(s): %s)",
                    job_id, file_dict["path"],
                    ", ".join(str(si) for si, _ in subtitle_pairs),
                )
                await loop.run_in_executor(
                    None, _flag_subtitle_encoding_review,
                    job_id, subtitle_pairs, tracks,
                )
                return

            # All-or-nothing staging: result.success now guarantees every
            # extracted .srt landed alongside the main file (per-SRT
            # logging happens inside execute_ffmpeg_combined). A missing
            # or unstageable SRT fails the whole run with the source file
            # untouched — the previous partial-success contract here could
            # record job SUCCESS while a subtitle had silently vanished
            # (removed from the mux, never written as a sidecar, only a
            # log warning to show for it). The per-track ExtractionResults
            # are therefore discarded above rather than inspected: under
            # all-or-nothing every one of them mirrors result.success, so
            # checking them would only re-test result.success under another
            # name. They remain in the function's return shape for callers
            # that want the per-track paths.
        else:
            # Two-pass fallback: subtitle extractions first, then remux.
            #
            # Encoding failures here get the SAME manual-review routing as
            # the combined path's _is_subtitle_encoding_failure handler —
            # previously only the combined path had it, so the identical
            # underlying file (non-UTF-8 text subtitle) produced two
            # different outcomes depending on which internal execution
            # path happened to run: per-track Keep/Remove review when a
            # remux was also needed, but a raw failed job when the only
            # work was extraction.
            #
            # One deliberate asymmetry with the combined path remains: a
            # combined command's cascade can't be attributed to a specific
            # stream, so that path flags EVERY extraction stream for
            # review. Here each stream runs as its own command, so only
            # the stream(s) that actually failed are flagged — strictly
            # better information, not a divergence. Encoding failures are
            # accumulated across the loop (rather than flagging on the
            # first one) so a file whose subtitles share the same bad
            # charset resolves in ONE review visit instead of one per
            # track; any NON-encoding failure (disk, permissions, missing
            # stream) still fails the job immediately, exactly as before.
            encoding_failed_pairs: list[tuple[int, str]] = []
            for i, action in enumerate(extract_actions, start=1):
                label = f"Extracting subtitle to SRT ({i}/{len(extract_actions)})"
                logger.info("Job %d: %s — stream %d → %s",
                            job_id, label, action.stream_index, action.external_path)
                # Awaited, unlike on_progress's writes: one per extraction,
                # and two in flight at once can land in either order, which
                # left the stored label on "(1/2)" while the second ran.
                await loop.run_in_executor(None, _update_progress, job_id, 0.0, label)
                await ws_manager.broadcast_json({
                    "event": "job_progress", "job_id": job_id,
                    "progress": 0.0, "current_action": label,
                })
                # Each extraction gets the full timeout, as each FFmpeg
                # command in this function does. A timeout here is a hard failure:
                # its message matches none of the encoding patterns below.
                async def room_for_this_one(path=action.external_path) -> str | None:
                    return stop_if_changed() or make_room([path])
                ext_result = await execute_subtitle_extraction(
                    input_path     = input_path,
                    stream_index   = action.stream_index,
                    output_srt_path= action.external_path,
                    job_id         = job_id,
                    timeout_seconds= timeout_seconds,
                    before_swap    = room_for_this_one,
                    on_swap_ready  = on_swap_ready,
                )
                if ext_result.success:
                    written_here.add(action.external_path)
                elif changed or failed_over_a_change():
                    # Refused by the check above, or failed because of what it
                    # looks for: cancelled, not failed.
                    await stop_for_change()
                    return
                if not ext_result.success:
                    if _is_subtitle_encoding_failure(ext_result.error):
                        logger.warning(
                            "Subtitle extraction failed with an encoding "
                            "error for job %d (%s), stream %d — will flag "
                            "for manual review: %s",
                            job_id, file_dict["path"],
                            action.stream_index, ext_result.error,
                        )
                        encoding_failed_pairs.append(
                            (action.stream_index, action.external_path)
                        )
                        continue
                    undo_own_files()
                    await loop.run_in_executor(
                        None, _finish_job, job_id, False, None, None,
                        f"Subtitle extraction failed (stream {action.stream_index}): {ext_result.error}",
                    )
                    return

            if encoding_failed_pairs:
                # Flag and stop BEFORE the remux — the remux would remove
                # these tracks from the muxed output (extracted streams are
                # excluded from the map list) with no sidecar to replace
                # them, which is exactly the silent loss this routing
                # exists to prevent. Sidecars from streams that DID extract
                # successfully above are removed, as on every ending short
                # of success (see undo_own_files): the run after the review
                # extracts them again under the same names.
                logger.warning(
                    "Two-pass extraction hit encoding failures for job %d "
                    "(%s) — flagging for manual review (subtitle stream(s): %s)",
                    job_id, file_dict["path"],
                    ", ".join(str(si) for si, _ in encoding_failed_pairs),
                )
                undo_own_files()
                await loop.run_in_executor(
                    None, _flag_subtitle_encoding_review,
                    job_id, encoding_failed_pairs, tracks,
                )
                return

            result = await execute_ffmpeg(
                input_path        = input_path,
                output_path       = output_path,
                decision          = decision,
                all_tracks        = tracks,
                job_id            = job_id,
                progress_callback = on_progress,
                timeout_seconds   = timeout_seconds,
                before_staging    = on_before_staging,
                before_swap       = on_before_swap,
                on_swap_ready     = on_swap_ready,
            )

    except asyncio.CancelledError:
        # Aborted, or cut off by a clean stop and put back in the queue.
        # Always before the output replaced anything: run_staged_subprocess
        # awaits nothing between the swap and its return, so a cancellation
        # can only land before it. The video still holds every subtitle.
        undo_own_files()
        raise
    except Exception as exc:
        logger.exception("FFmpeg raised an exception for job %d", job_id)
        for stale in captured:
            delete_sidecar(stale.sidecar_path)
        undo_own_files()
        await loop.run_in_executor(
            None, _finish_job, job_id, False, None, None, str(exc)
        )
        return

    if changed or not result.success and failed_over_a_change():
        await stop_for_change()
        return

    if result.success:
        def complete() -> None:
            # If the container changed, delete the now-replaced original —
            # but only if it is still the file this job read. Something can
            # replace it in the moment between the swap and here, and that
            # file is not this job's to delete.
            if output_path != input_path and os.path.exists(input_path):
                if _fingerprint(input_path) != source_print:
                    logger.warning(
                        "Job %d: not removing %s after the container change — "
                        "it changed while the job ran and is not the file the "
                        "job converted", job_id, input_path,
                    )
                else:
                    try:
                        os.remove(input_path)
                        logger.info("Job %d: removed original after container change: %s",
                                    job_id, input_path)
                    except OSError as exc:
                        logger.warning("Job %d: could not remove original %s: %s",
                                       job_id, input_path, exc)

            # The source's name is gone, so Sonarr or Radarr will drop its
            # record at their next scan and recycle every subtitle still at
            # a name linked to it: see sidecar_names. Straight after the
            # removal, so only a scan they start themselves in between can
            # see the old names, and before the revert point is recorded,
            # so it lists the files this job created where they now are.
            # The rescan Remuxarr asks for comes after the job (_after_job).
            created = will_create
            held = held_before[0] if held_before else []
            if held and output_path != input_path and not os.path.exists(input_path):
                renamed = dict(rename_after_path_change(
                    SessionLocal, file_dict["id"], input_path, output_path, held))
                created = [renamed.get(p, p) for p in will_create]
                if captured:
                    captured[0] = _follow_renames(captured[0], renamed)

            # Recorded BEFORE the job is marked finished. The swap has
            # already happened by this point, so the sidecar genuinely
            # describes what is now on disk; writing the row first means a
            # crash in between leaves a usable revert point and a job that
            # recover_interrupted_jobs will sort out, rather than a sidecar
            # on the volume that nothing references and nothing will ever
            # collect.
            if captured:
                _record_revert_point(
                    file_dict["id"], captured[0], result.output_path, created,
                )

            _finish_job(job_id, True, result.output_path, result.output_size, None)

        # One executor call that a cancellation does not interrupt. The
        # output is already in place, so this job has to be recorded as the
        # success it is: stop_worker cancels running jobs on a clean stop,
        # and a job cut off here, between the swap and _finish_job, would
        # otherwise be left at "processing" and put back in the queue —
        # to be re-run against a file it had already converted, whose
        # original may now be gone. On cancellation the bookkeeping is
        # waited for and the cancellation then let through, so a job
        # still at "processing" when one arrives never replaced anything.
        # The same shield-then-await shape as the staging copy in
        # run_staged_subprocess.
        tail = asyncio.ensure_future(loop.run_in_executor(None, complete))
        try:
            await asyncio.shield(tail)
        except asyncio.CancelledError:
            await tail
            raise
    else:
        # The main remux failed AFTER subtitles were already extracted to
        # disk. They go (see undo_own_files): the original is unmodified and
        # still holds them, and a retry extracts them again.
        #
        # A captured sidecar goes too: the file it describes was never
        # written, so it documents a state that does not exist. Staging
        # failing after the hook has run is the ordinary way to get here.
        for stale in captured:
            delete_sidecar(stale.sidecar_path)
        undo_own_files()
        if _explain_failure(result.error) != result.error:
            logger.warning(
                "Job %d (%s): the audio cannot be copied (corrupt frames or "
                "packets with no timestamps), and is not re-encoded; the "
                "file is left as it was",
                job_id, file_dict["path"],
            )
        await loop.run_in_executor(
            None, _finish_job, job_id, False, None, None,
            _explain_failure(result.error),
        )

# ── Sync DB helpers (run in thread executor) ───────────────────────────────────

def _refresh_holds() -> None:
    with SessionLocal() as db:
        refresh_holds(db, get_app_settings(db))


def _claim_next() -> int | None:
    """Atomically claim the highest-priority pending job. Returns its ID or None."""
    with revert_lock.CLAIM_LOCK:
        return _claim_next_locked()


def _claim_next_locked() -> int | None:
    db = SessionLocal()
    try:
        query = (
            db.query(QueueItem)
            .filter(QueueItem.status == "pending",
                    # Waiting for another hard link to go (hard_links.py).
                    QueueItem.held_for_links.isnot(True))
        )

        # Never claim the file a revert is rewriting.
        #
        # restore() refuses to start while this file is pending or
        # processing, but that check is a snapshot: a scan running during
        # the revert queues the file again, and without this the worker
        # takes it immediately. Both write through a staged swap, so the
        # loser's output silently replaces the winner's and the result is
        # whichever finished second — a file that plays, with a revert
        # point and a queue item that both describe something that never
        # existed. Refusing beats racing, in both directions.
        #
        # The job is skipped, not the whole queue: everything else keeps
        # moving, and this file is claimed on a later pass once the revert
        # has released.
        #
        # The `is not None` check is defensive rather than load-bearing,
        # and the distinction is worth stating so nobody "simplifies" it
        # on a wrong assumption in either direction. Filtering
        # unconditionally would compare against None, which SQLAlchemy
        # renders as `file_id IS NOT NULL` — not as "matches nothing" —
        # and since QueueItem.file_id is nullable=False that matches every
        # row and behaves identically today. Verified by mutation: the
        # unconditional form passes the whole suite. It is kept explicit
        # because it stops being equivalent the moment file_id becomes
        # nullable, and the failure then is silent — those jobs would just
        # stop being claimed.
        reverting = revert_lock.reverting_file_id()
        if reverting is not None:
            query = query.filter(QueueItem.file_id != reverting)

        # Nor a file the forge is rewriting. Forge runs are tasks beside
        # queue jobs once max_concurrent_jobs is above 1, and they write
        # the same way — see revert_lock, THREE WRITERS.
        forging = (db.query(Ac3ForgeJob.file_id)
                     .filter(Ac3ForgeJob.status == "processing"))
        query = query.filter(QueueItem.file_id.notin_(forging))

        query = query.order_by(QueueItem.priority.asc(), QueueItem.created_at.asc())

        # The SELECT and the UPDATE are two moments. The driver starts a
        # transaction only at the first write, so the SELECT reads whatever
        # is committed, and the job can stop waiting before the UPDATE runs.
        # A language answer deletes the file's waiting job and probes the
        # file before it commits, so the worker selected a job that was
        # already gone; Cancel can mark the job cancelled in between. The
        # UPDATE was by id alone. On a deleted job it matched nothing and
        # raised StaleDataError, logged as a failed claim that returned
        # None, which the loop reads as an empty queue: with auto-start off
        # and nothing running, it paused. On a cancelled job it put the job
        # back to processing, and the job ran.
        #
        # So the job is claimed only while it is still pending, and a miss
        # looks again. The UPDATE has taken SQLite's write lock even when it
        # matched nothing (checked with the driver in both journal modes), so
        # a miss lets go of it first: the next job's file is read before its
        # own UPDATE.
        #
        # A job whose file is still being copied into the library is passed
        # over, not the queue, and is looked at again on the next pass
        # (unfinished.py). Asked here and not at pickup, it stays "pending"
        # all along and takes no slot from the others.
        while True:
            job = query.first()
            if job is None:
                return None
            job_id = job.id
            if job.media_file and still_being_copied(job.media_file.path):
                if job_id not in _waiting_for_copy:
                    _waiting_for_copy.add(job_id)
                    logger.info("Job %d waits: %s is still being copied into the library",
                                job_id, job.media_file.path)
                query = query.filter(QueueItem.id != job_id)
                continue
            claimed = (
                db.query(QueueItem)
                .filter(QueueItem.id == job_id, QueueItem.status == "pending")
                .update({
                    QueueItem.status:     "processing",
                    QueueItem.started_at: utcnow(),
                    # An earlier attempt's record describes outputs this run
                    # has not made; recovery reading it would act on the
                    # wrong files.
                    QueueItem.swap_record: None,
                }, synchronize_session=False)
            )
            if claimed:
                db.commit()
                _waiting_for_copy.discard(job_id)
                return job_id
            db.rollback()
            logger.info("Job %d stopped waiting while it was being claimed; "
                        "claiming the next", job_id)
    except Exception:
        db.rollback()
        logger.exception("Failed to claim next job")
        return None
    finally:
        db.close()


def _clear_leftover_rows(db, file_id: int) -> None:
    """
    Clear the file's other skipped and review rows before pickup turns its
    job into one, as the scanner clears them before it records either
    outcome. Left, History listed the file twice. The job itself is still
    "processing" here, so it is not among them.
    """
    _clear_stale_status_records(db, file_id, ("skipped", "manual_review"))


def _tell_plex_skipped_at_pickup(job: QueueItem, path: str, app_cfg: dict) -> None:
    """
    Refresh a newly found file's folder in Plex when its job is skipped at
    pickup: excluded by settings changed since it was queued, or decided
    again with nothing left to do.

    Plex hears about a file when a job finishes, and about one nothing will
    change when the webhook skips the import (webhooks._tell_plex_if_unchanged)
    or a review ends (queue.left_alone_after_review). A job skipped here got
    neither, so a new import stayed out of Plex until Plex's own scan found
    it. Gated on is_new_file, as the review is: a file seen before is one
    Plex already has. A job that turns into a review here is left to that
    review, and one that runs to its own refresh.

    In the background, as the review routes send it: pickup does not wait
    on Plex. refresh_in_background sends nothing while dry run is on, or
    when Plex notifications are off.
    """
    if job.is_new_file:
        refresh_in_background(app_cfg, [path], f"job {job.id}, skipped at pickup")


def _load_job_data(job_id: int):
    """
    Load everything _run_job needs, re-running the decision engine fresh —
    and APPLY that fresh decision's outcome, as queue.py's
    _apply_decision_to_item does when a review is answered:

      • is_manual_review  → item transitions to "manual_review" (with the
        fresh reason and flagged subtitles), returns None — no execution.
      • should_process=False → item transitions to "skipped" (+ completed_at),
        returns None — no execution.
      • the file has another hard link and Hold Hard-Linked Files is on →
        item goes back to "pending", held, returns None (hard_links.py).
      • the saved profiles cannot be read → item goes back to "pending",
        returns None (profiles.profiles_problem).
      For the first two the file's other skipped and review rows are cleared
      first (_clear_leftover_rows), and so they are for a job skipped
      because the file has been excluded since it was queued. A skipped
      job for a newly found file tells Plex (_tell_plex_skipped_at_pickup).
      • otherwise → PlannedActions refreshed to the FRESH decision's
        actions, with the line that sums them up and the size of the file
        they are for, returns (job_dict, file_dict, tracks, app_cfg, decision)
        for execution. app_cfg is the settings of the file's library
        (profiles.settings_for). Everything returned is plain Python — no
        ORM objects cross the thread boundary.

    The first two outcomes were previously unhandled entirely — any
    decision was returned for execution unconditionally. A pending item
    whose circumstances changed between queuing and pickup (settings
    edited, an answer given, an override landing mid-queue) could
    compute a manual-review or nothing-to-do decision here, and instead
    of transitioning cleanly, the job would "execute" it: no-op decisions
    carry target_container=None, which build_ffmpeg_command now
    hard-rejects (deliberately, after the silent-matroska corruption
    fix), so the job failed with a baffling "Unsupported output container
    None" instead of just being marked skipped. Manual-review decisions
    were worse: executed as if approved, silently bypassing the gate.

    On returning None for either no-op outcome: _run_and_broadcast's
    finally block already broadcasts the item's final status whatever it
    is, and its stuck-job safety net only force-fails items still at
    "processing" — so transitioning here integrates with the existing
    machinery with no extra broadcast plumbing needed.

    _upsert_language_flags placement — AFTER the manual-review
    early-return, deliberately, mirroring both scanner.py's ordering and
    _apply_decision_to_item's: a manual-review decision returns before
    mismatch detection ever runs, so its mismatch fields are always None,
    and upserting on that outcome would incorrectly CLEAR valid existing
    flags (the exact hazard this function previously had — it called the
    upsert unconditionally, on every decision including manual-review
    ones). For the other two outcomes the upsert is what makes
    corrections answered on the Review page show up in Language Review without
    waiting for a later full scan (reported directly, fixed earlier);
    that behavior is preserved, now correctly guarded.
    """
    db = SessionLocal()
    try:
        job: QueueItem | None = db.get(QueueItem, job_id)
        if job is None:
            logger.error("Job %d not found", job_id)
            return None

        media: MediaFile | None = db.get(MediaFile, job.file_id)
        if media is None:
            _finish_job(job_id, False, None, None, "File not found on disk")
            return None
        if not os.path.exists(media.path):
            # Gone before its turn. Whether that is worth a failure depends on
            # what else is gone with it.
            #
            # The folder still there means the file went on its own: Sonarr
            # or Radarr upgraded it to a release with another extension,
            # renamed or deleted it. Nothing went wrong in Remuxarr, so the
            # job is cancelled, as one whose file changes while it runs is
            # (_cancel_for_changed_source), and the failure-email breaker
            # never hears of it.
            #
            # The folder gone as well is what an unmounted share or an array
            # that has not started looks like, and that is exactly when the
            # failures and the email should still come. A file directly in a
            # scan path is treated the same way: an unmounted mount point is
            # still there as an empty folder, so its existing proves nothing.
            if deleted_by_itself(media.path, get_app_settings(db).get("scan_paths")):
                _cancel_for_changed_source(
                    job_id,
                    f"{media.filename} is no longer on disk: it was deleted, "
                    f"renamed or replaced before its turn came. Nothing was done.",
                )
            else:
                _finish_job(
                    job_id, False, None, None,
                    "File not found on disk, and Remuxarr cannot tell whether "
                    "it was removed or its library is not mounted. If your "
                    "library is on a network share or an array, check that it "
                    "is mounted.",
                )
            return None

        # Its library's, for the decision below and for the job: _run_job puts
        # the subtitles it extracts where Existing Subtitle Files says.
        try:
            app_cfg = settings_for(get_app_settings(db), media.path)
        except ProfilesUnreadable:
            # Damaged since _loop looked and claimed this job. It waits with
            # the others, and _loop says why.
            job.status     = "pending"
            job.started_at = None
            db.commit()
            logger.info("Job %d: the saved profiles can't be read — back in the queue",
                        job_id)
            return None

        # Excluded since it was queued. The exclude settings are checked
        # when a scan, a webhook or the single-file scan queues a file, and a
        # record they match is removed at the end of the next completed
        # scan. A job already waiting was never checked again, so a pattern
        # added while it waited did not stop it, and Retry, Retry All,
        # Process Now and the review answers queue a file without the check
        # at all. Every one of them passes through here.
        #
        # After the on-disk checks above: the extras rule looks at the
        # folders around the file, which an unmounted share does not have.
        #
        # The record is left for that next scan to remove, with its size and
        # mtime cleared as cancel_item clears them. Left as they were, a
        # delta scan would read the file as unchanged, so removing the
        # pattern before a scan ran would leave it skipped until a Force
        # Full Rescan.
        excluded_by = ExcludeRules.from_settings(app_cfg).reason(media.path)
        if excluded_by:
            _clear_leftover_rows(db, media.id)
            job.status           = "skipped"
            job.reason           = f"Excluded: {excluded_by}"
            job.review_subtitles = None
            job.completed_at     = utcnow()
            media.status         = "skipped"
            media.size           = -1
            media.mtime          = -1.0
            db.commit()
            logger.info("Job %d: %s is excluded (%s) — skipped",
                        job_id, media.path, plain(excluded_by))
            _tell_plex_skipped_at_pickup(job, media.path, app_cfg)
            return None

        # Linked since it was queued, or since the last scan. Asked here
        # and not where the job is claimed: the claim runs under CLAIM_LOCK,
        # which a revert's start waits for on the event loop, and a disk
        # that is asleep can take seconds to answer. Before the probe, which
        # a job that is not going to run does not need.
        if must_hold(app_cfg, media.path, job.is_dry_run):
            job.status         = "pending"
            job.started_at     = None
            job.held_for_links = True
            first_seen         = job.is_new_file
            job.is_new_file    = False
            db.commit()
            logger.info("Job %d: %s has another hard link — held in the queue",
                        job_id, media.path)
            # As for one skipped here (_tell_plex_skipped_at_pickup): its job
            # would have told Plex, and may now be weeks away.
            if first_seen:
                refresh_in_background(app_cfg, [media.path],
                                      f"job {job_id}, held at pickup")
            return None

        # The job is decided below from the stored tracks, so they are
        # checked against the file first. A record can stop describing its
        # file in two ways nothing else catches here: the file replaced
        # between queueing and pickup (the job's own size-and-mtime check
        # starts only here, below), and a record that was already wrong
        # when the job was queued, as for files processed before a job
        # stored its output's tracks (2f3c521) and re-checked since from
        # that record. Decided from those tracks, a job would run against
        # streams the file does not have.
        #
        # Compared as a scan compares them (_track_shapes), and on tracks
        # alone: a size or mtime change over the same tracks leaves the
        # decision right. A mismatch cancels the job and decides the file
        # again from a fresh probe, which refreshes the record. The scan
        # stamp is left alone for that, so the scan's own replacement check
        # (_replaced_on_disk) keeps the answers of a file that did not
        # change on disk and forgets those of one that did.
        #
        # A probe failure decides from the stored tracks, as before this
        # check existed: FFmpeg reports an unreadable file when the job
        # runs, and failing it here would be a new way to fail.
        #
        # The size and mtime _run_job holds the file to until the swap, from
        # before anything is read of it. They were taken when the run began,
        # about half a second later on a real library, and an upgrade put at
        # the same name in between passed for the file the job had read: it
        # got the old release's plan, and lost its English audio where the
        # old one had its French. None when the file is gone at this moment,
        # and then no file put there since is the one that was read.
        source_print = _fingerprint(media.path)
        try:
            probe_data = probe_file(media.path, app_settings.FFPROBE_PATH)
        except ProbeError as exc:
            probe_data = None
            logger.warning(
                "Job %d: could not probe %s (%s) — deciding from the stored "
                "tracks", job_id, media.path, exc,
            )
        # Beside the probe, as it runs FFmpeg: the tags an MP4 would lose,
        # stored below (probe.mp4_lost_tags).
        lost_in_mp4 = None if probe_data is None else mp4_lost_tags(probe_data, path=media.path)
        # And each track's BCP 47 language, which runs mkvmerge: stored
        # below on the rows the check that follows finds unchanged.
        regions = None if probe_data is None else bcp47_languages(media.path, probe_data)
        # Both were read after the probe. A file put at the name in between
        # had its own tags looked for among the old one's, and was left alone
        # as one that would lose them.
        if _fingerprint(media.path) not in (source_print, None):
            _cancel_for_changed_source(
                job_id,
                f"The file changed on disk while it was being processed: "
                f"{media.filename} was replaced or modified. Nothing was written.",
            )
            return None
        if probe_data is not None:
            stored = [_track_to_dict(t) for t in
                      db.query(Track).filter(Track.file_id == media.id)]
            if _track_shapes(stored) != _track_shapes(extract_tracks(probe_data)):
                logger.info(
                    "Job %d: the tracks stored for %s do not match the file "
                    "— deciding it again", job_id, media.path,
                )
                _cancel_for_changed_source(
                    job_id,
                    f"{media.filename} no longer matched the tracks Remuxarr "
                    f"had on record for it, so it was probed and decided "
                    f"again. Nothing was done to it.",
                    reset_stamp=False,
                )
                return None

        # A row that has never been probed for fonts — every row from before
        # the count was stored — reads as font-free to the gate below, and a
        # normal scan skips unchanged files, so it can stay that way through
        # any number of scans. Here is where a wrong answer converts the
        # file, so it is counted here, once, and stored, from the probe
        # above. Left null when that probe failed, and the job goes on as it
        # would have before the count existed.
        if media.font_attachments is None and probe_data is not None:
            media.font_attachments = count_font_attachments(probe_data)
        # The signs of a phone's or camera's own recording are taken from
        # the probe above every time, not only for a row from before the
        # column was added (probe.recording_signs). The track check above
        # passes a file replaced on disk since the scan by one with the same
        # tracks, and a recording can have a download's tracks: with the
        # stored answer trusted, the job ran on it. Left as stored when the
        # probe failed. The Dolby Vision profiles the same way, for a row
        # from before their column was added and for a file replaced since
        # (probe.dolby_vision_profiles).
        if probe_data is not None:
            fresh = extract_format_info(probe_data)
            media.recording_signs = fresh["recording_signs"]
            media.dolby_vision = fresh["dolby_vision"]
            # And the covers, whose indices the plan below names.
            media.cover_art = fresh["cover_art"]
        # The tags an MP4 would lose, from the probe above every time for
        # the same reason. Left as stored when they could not be found out.
        if lost_in_mp4 is not None:
            media.mp4_lost_tags = json.dumps(lost_in_mp4)
        # Each track's BCP 47 language, from the read above every time: a
        # row stored before it was read holds none, and a normal scan skips
        # an unchanged file. Left as stored when it could not be read.
        if regions is not None:
            for row in db.query(Track).filter(Track.file_id == media.id):
                row.language_ietf = regions.get(row.stream_index, "")

        # Locked from here to the commit of whichever outcome follows, so the
        # answers it is decided from are the ones there are when it is saved.
        file_info, tracks, analysis_kwargs = _build_analysis_inputs(
            db, media, lock=True, to_the_end=True)
        decision = analyze_file(file_info, tracks, app_cfg, **analysis_kwargs)
        # For all three outcomes, as each takes this decision's reason.
        job.profile_name = profile_name(app_cfg, media.path)

        if decision.is_manual_review:
            _clear_leftover_rows(db, media.id)
            job.status = "manual_review"
            job.reason = decision.reason
            job.review_subtitles = (
                json.dumps(decision.flagged_subtitles)
                if decision.flagged_subtitles else None
            )
            # Which gate fired, as queue._apply_decision_to_item and the
            # scanner record it. Left null, a row with flagged tracks is an
            # image-subtitle review to the bulk endpoints whatever gate
            # raised it.
            job.review_reason = decision.review_reason
            media.status = "manual_review"
            db.commit()
            return None

        _upsert_language_flags(db, media, decision)

        if not decision.should_process:
            _clear_leftover_rows(db, media.id)
            job.status = "skipped"
            job.reason = decision.reason
            job.review_subtitles = None
            job.completed_at = utcnow()
            media.status = "skipped"
            db.commit()
            _tell_plex_skipped_at_pickup(job, media.path, app_cfg)
            return None

        # Proceeding — refresh stored PlannedActions to match the FRESH
        # decision actually about to be executed. Previously the fresh
        # actions were executed while the stale scan-time rows stayed in
        # the DB, so the UI could show a plan that no longer matched what
        # the job was really doing.
        #
        # And the line that sums it up. It stands above those actions in the
        # details window, and is all History says of a preview: one queued
        # before Keep Audio Languages and Prefer MP4 were changed said it
        # would remove two tracks and make an MP4, where the job removed one
        # and kept the MKV.
        job.reason = decision.reason
        # And the size History works the saving out from: this file's, from
        # the reading _run_job holds it to until the swap. The one stored was
        # taken when the job was queued. Where AC3 Forge had run on the film
        # since, or an upgrade had landed at its name, a job that made a file
        # smaller was shown as having made it larger. Left as stored when the
        # file was gone at that reading.
        if source_print is not None:
            job.original_size = source_print[0]
        db.query(PlannedAction).filter(PlannedAction.queue_item_id == job.id).delete()
        db.flush()
        for i, action in enumerate(decision.actions):
            db.add(PlannedAction(
                queue_item_id    = job.id,
                order            = i,
                action_type      = action.action_type,
                description      = action.description,
                track_type       = action.track_type,
                stream_index     = action.stream_index,
                target_language  = getattr(action, "target_language", None),
            ))

        # Dry Run switched on after this job was queued: it runs as a
        # preview. is_dry_run is stamped when the job is queued, and a
        # rescan does not touch a waiting job, so without this a job queued
        # before the switch rewrote the file after it — past the one setting
        # that promises nothing will be modified. Saved on the row, not only
        # returned: _finish_job reads the row to record a dry run and leave
        # the file queued for a later real pass.
        #
        # One way only. A job queued as a preview stays one when Dry Run is
        # switched off; the next scan queues the file for real, as it always
        # has. A job already running when Dry Run goes on finishes for real.
        # The AC3 Forge and reverts never consult Dry Run, by design: each
        # is started by hand from its own page.
        if app_cfg.get("dry_run_mode", False) and not job.is_dry_run:
            job.is_dry_run = True
            logger.info(
                "Job %d: Dry Run was switched on after it was queued — "
                "running it as a preview", job_id,
            )
        db.commit()

        return (
            {"id": job.id, "is_dry_run": job.is_dry_run},
            {"id": media.id, "path": media.path, "filename": media.filename,
             "size": media.size, "source_print": source_print},
            tracks,
            app_cfg,
            decision,
        )
    finally:
        db.close()


def _update_progress(job_id: int, percent: float, current_action: str) -> None:
    db = SessionLocal()
    try:
        job = db.get(QueueItem, job_id)
        if job:
            job.progress       = percent
            job.current_action = current_action
            db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def _output_name_taken(input_path: str, output_path: str) -> str | None:
    """
    Why a job must not run because its output name already holds a file,
    or None.

    A container change writes to a new name: Movie.mkv becomes Movie.mp4.
    Nothing checked that name was free, so a Movie.mp4 already beside the
    MKV, a different file, was overwritten by the conversion, and the MKV
    then deleted. The revert point holds only the converted file's tracks,
    so nothing could bring the overwritten one back.

    The job is refused as a failure, which counts towards failure emails:
    only the user can say which of the two files to keep. Same-file names
    are not a collision: on a case-insensitive share Movie.MP4 and
    Movie.mp4 are one file, and converting it in place is what should
    happen. os.path.exists answers the share's way, so a Movie.MP4 that is
    a different file from Movie.mkv is caught there too.
    """
    if output_path == input_path or not os.path.exists(output_path):
        return None
    try:
        if os.path.samefile(input_path, output_path):
            return None
    except OSError:
        pass
    return (f"{os.path.basename(output_path)} already exists beside "
            f"{os.path.basename(input_path)}, and converting would overwrite "
            f"it. Move or rename one of them, then retry.")


def _follow_renames(captured: "CapturedRevertPoint",
                    renamed: dict[str, str]) -> "CapturedRevertPoint":
    """
    captured, with the files earlier jobs created where a rename at this
    job's path change took them (sidecar_names).

    Capture carries the point's created files over from the point it
    extends, and it runs before the swap, so its copy still names them as
    they were. Recorded as it is, it would overwrite the paths the rename
    repointed in the stored point, and a revert would look for each at its
    old name and leave it beside the file it had just put the subtitle
    back into.
    """
    if not renamed:
        return captured
    try:
        manifest = json.loads(captured.manifest_json)
    except (TypeError, ValueError):
        return captured
    for entry in manifest.get("created_files") or []:
        if isinstance(entry, dict) and entry.get("path") in renamed:
            entry["path"] = renamed[entry["path"]]
    return dataclasses.replace(captured, manifest_json=json.dumps(manifest))


def _files_the_job_will_create(extract_actions) -> list[str]:
    """
    The subtitle files this job is about to CREATE, as opposed to
    overwrite.

    Only knowable BEFORE the job runs. Afterwards every extraction target
    exists and nothing distinguishes one this job wrote from one Bazarr
    put there months ago — which matters because a revert re-embeds the
    subtitles and removes these files, and removing a file that predated
    the job would destroy something Remuxarr never made.
    """
    return [
        action.external_path for action in extract_actions
        if action.external_path and not os.path.exists(action.external_path)
    ]


def _move_aside(paths: list[str], video_path: str,
                avoid: set[str]) -> list[tuple[str, str]]:
    """
    Move each file at `paths` to the next free numbered name beside it, for
    existing_srt_handling="embedded_first": the extracted subtitle takes the
    name and the file that held it is kept rather than overwritten.

    Movie.en.srt goes to Movie.2.en.srt, or the first number after that
    which is neither on disk nor in `avoid` (casefolded), which holds every
    name this job is about to write: a job extracting two English tracks
    writes Movie.en.srt and Movie.2.en.srt, so the old file goes to
    Movie.3.en.srt. The name is sidecar_names.next_free_name's, and
    `video_path` the video they are named after.

    Returns (old, new) for each file moved. A path holding nothing is
    skipped. If a move fails, the ones already made are put back before the
    OSError is raised, so the folder is left as it was found.
    """
    moved: list[tuple[str, str]] = []
    try:
        for path in paths:
            if not os.path.exists(path):
                continue
            candidate = next_free_name(path, video_path, avoid)
            os.rename(path, candidate)
            moved.append((path, candidate))
    except OSError:
        for old, new in reversed(moved):
            try:
                os.rename(new, old)
            except OSError:
                logger.warning("Could not move %s back to %s", new, old)
        raise
    return moved


def _record_revert_point(
    file_id:       int,
    captured:      "CapturedRevertPoint",
    produced_path: str | None,
    created_files: list[str] | None = None,
) -> None:
    """
    Persist a captured sidecar as a RevertPoint row.

    Updates the file's existing revert point when there is one, rather
    than inserting a second. A revert point describes the pristine
    original and accumulates — see revert_capture.py for why one per job
    is broken.

    processed_size/processed_mtime fingerprint the file as this job left
    it, stat'ed here rather than taken from the FFmpeg result because the
    swap has already happened and what matters is what is on disk now. If
    Sonarr later replaces the episode, those two stop matching and revert
    refuses rather than muxing old tracks into a different release.
    Refreshing them on every job is also what stops Remuxarr invalidating
    its own revert points just by processing a file twice.

    Deliberately not stored in MediaFile.size/mtime, which several routes
    reset to the -1/-1.0 dismissal sentinels and so cannot be trusted for
    this comparison.

    A failure here deletes the sidecar. The alternative is a file on the
    recycle volume with no row pointing at it, which nothing scans for and
    nothing will ever collect — the job itself has already succeeded and
    is not put at risk either way.
    """
    try:
        size = mtime = digest = None
        if produced_path and os.path.exists(produced_path):
            stat = os.stat(produced_path)
            size, mtime = stat.st_size, stat.st_mtime
            # What decides when only the mtime later moves, as Radarr and
            # Sonarr move it (revert_fingerprint).
            digest = content_digest(produced_path)

        # The files the job created alongside the media are recorded HERE,
        # not during capture. Capture runs inside the staging window and
        # extracted subtitles are staged outputs like everything else, so
        # at that point they exist only under temporary names in the temp
        # directory — every stat failed and the record came out empty
        # while looking like it had worked.
        manifest_json = captured.manifest_json
        if created_files:
            manifest = json.loads(manifest_json)
            _record_created_files(manifest, created_files)
            manifest_json = json.dumps(manifest)

        with SessionLocal() as db:
            point = None
            if captured.replaces_point_id is not None:
                point = db.get(RevertPoint, captured.replaces_point_id)

            if point is None:
                point = RevertPoint(file_id=file_id)
                db.add(point)

            point.sidecar_path       = captured.sidecar_path
            point.sidecar_size       = captured.sidecar_size
            point.manifest           = manifest_json
            point.original_path      = captured.original_path
            point.original_container = captured.original_container
            point.processed_size     = size
            point.processed_mtime    = mtime
            point.processed_digest   = digest
            # Refreshed on every capture, including an extend.
            #
            # created_at is what retention ages against, and leaving it at
            # the first job's timestamp made a freshly written sidecar
            # expire immediately: process a file today that was last
            # processed more than revert_retention_days ago, and the sweep
            # sixty seconds later deletes the entry as stale. The user gets
            # no revert point for work they just did, with nothing in the
            # UI to explain it.
            #
            # The point DESCRIBES the pristine original, which argues for
            # the first date; but retention is answering "how long can I
            # undo recent work", and a recycle bin's mental model is keyed
            # to when the removal happened. The sidecar was in fact
            # rewritten just now.
            point.created_at         = utcnow()
            db.commit()

        # Only once the row is committed. The other order would leave a row
        # pointing at a file that had already been deleted; this order, at
        # worst, leaves a superseded sidecar that the retention sweep's
        # orphan pass collects.
        if captured.replaces_sidecar_path and \
                captured.replaces_sidecar_path != captured.sidecar_path:
            delete_sidecar(captured.replaces_sidecar_path)
    except Exception:
        # A failure here does not prove the row is absent. A commit can
        # raise after it has written, and the superseded-sidecar removal
        # above runs after the commit; either way the row may now name this
        # sidecar, and deleting it would leave a revert point whose stored
        # tracks are gone — along with the earlier jobs', since the sidecar
        # it replaced was the only other copy. So the database decides.
        # A point that stores no tracks has no sidecar to keep or discard.
        if captured.sidecar_path is None:
            logger.exception("Could not record revert point for file %d", file_id)
        elif _sidecar_is_recorded(captured.sidecar_path):
            logger.exception(
                "Recording the revert point for file %d raised, but it was "
                "recorded; keeping its sidecar", file_id,
            )
        else:
            logger.exception(
                "Could not record revert point for file %d — discarding the "
                "sidecar", file_id,
            )
            delete_sidecar(captured.sidecar_path)


def _revert_point_recorded(file_id: int, revert: dict, main_entry: dict) -> bool:
    """
    Whether the revert point in a swap record was recorded before the crash
    (_recover_from_swap_record), so that it is not recorded twice.

    A point with a sidecar is found by it: sidecar_path_for names one per
    job. A point that stores no tracks has none, and matching on its NULL
    would find any other file's such point, so a crashed job's point would
    never be recorded. It is found instead by what _record_revert_point writes: this
    file's point, fingerprinted as the main output the swap put in place.
    A point this job only meant to extend still carries the fingerprint of
    the file the job replaced.
    """
    with SessionLocal() as db:
        if revert.get("sidecar_path"):
            query = db.query(RevertPoint.id).filter(
                RevertPoint.sidecar_path == revert["sidecar_path"])
        else:
            size, mtime = main_entry.get("size"), main_entry.get("mtime")
            if size is None or mtime is None:
                return False
            query = db.query(RevertPoint.id).filter(
                RevertPoint.file_id == file_id,
                RevertPoint.processed_size == size,
                RevertPoint.processed_mtime.between(mtime - 0.001, mtime + 0.001))
        return query.first() is not None


def _sidecar_is_recorded(sidecar_path: str) -> bool:
    """
    Whether a revert point names sidecar_path. True when that cannot be
    found out, too: a sidecar nothing names is collected by the retention
    sweep's orphan pass within the hour, while deleting one a row does name
    cannot be undone — so doubt keeps the file.
    """
    try:
        with SessionLocal() as db:
            return (db.query(RevertPoint.id)
                      .filter(RevertPoint.sidecar_path == sidecar_path)
                      .first()) is not None
    except Exception:
        logger.exception(
            "Could not check whether %s is recorded; keeping it", sidecar_path,
        )
        return True


def _answers_as_they_are_now(db, media: MediaFile) -> None:
    """
    Read a file's stored answers again as its job ends, with SQLite's write
    lock held from here to the caller's commit. The flush takes it, as the
    job's outcome is waiting to be written by now.

    `media` was loaded before the finished file was probed, and an answer
    given since is not in it. One being stored now waits for the commit, and
    then finds the job over (_language_review.apply_answers). Without this, an
    answer that landed here was overwritten with the ones read before it, or
    it had deleted a question the job was about to move, and the job was
    recorded as failed after it had replaced its file.
    """
    db.flush()
    db.refresh(media, ANSWER_COLUMNS)


def _finish_job(
    job_id:      int,
    success:     bool,
    output_path: str | None,
    output_size: int | None,
    error:       str | None,
) -> None:
    db = SessionLocal()
    try:
        job: QueueItem | None = db.get(QueueItem, job_id)
        if job is None:
            return

        # Dry runs get their own terminal status — they must never be
        # indistinguishable from a real "success" in the History panel,
        # since no file was actually touched.
        if job.is_dry_run:
            job.status = "dry_run" if success else "failed"
        else:
            job.status = "success" if success else "failed"

        job.completed_at  = utcnow()
        if success:
            job.progress = 100.0   # leave progress untouched on failure
        job.output_path   = output_path
        job.output_size   = output_size
        job.error_message = error
        # Of the record, only the subtitles asked about are for here. The
        # rest is for a job a crash leaves at processing.
        asked_about = dict(json.loads(job.swap_record or "{}").get("asked_about", []))
        answered: dict[int, str] = {}
        job.swap_record   = None

        media: MediaFile | None = db.get(MediaFile, job.file_id)
        if media:
            if success:
                if job.is_dry_run:
                    # Dry run finished — leave status as "queued" so the
                    # next real scan re-evaluates and queues for real processing.
                    media.status = "queued"
                else:
                    media.status         = "processed"
                    media.last_processed = utcnow()
                    # Track new path if container changed (e.g. MKV → MP4)
                    if output_path and output_path != media.path:
                        # A stale MediaFile row from a previous processing
                        # cycle (dismiss → re-copy original → re-scan) may
                        # already own the target path. Its file was not on
                        # disk: the job refuses to start when the output
                        # name holds a file (_output_name_taken), and stops
                        # before the swap if one appears there. Removed
                        # before updating the current row, to avoid a UNIQUE
                        # constraint error, the way a scan removes a
                        # deleted file's record: its jobs, flags and backlog
                        # entries go with it and a revert point is detached.
                        # A bare delete failed outright on a record holding
                        # a language review flag (its file_id cannot be
                        # NULL), after the conversion had already replaced
                        # the file, and unlinked a revert point without
                        # marking it detached.
                        stale = (
                            db.query(MediaFile)
                            .filter(
                                MediaFile.path == output_path,
                                MediaFile.id   != media.id,
                            )
                            .first()
                        )
                        if stale:
                            logger.info(
                                "Removing stale MediaFile row for %s "
                                "(left from a previous dismiss/re-scan cycle)",
                                output_path,
                            )
                            _delete_media_file_and_related(db, stale)
                            db.flush()   # ensure deletion lands before the UPDATE

                        media.path      = output_path
                        media.filename  = os.path.basename(output_path)
                        media.directory = os.path.dirname(output_path)
                        # The container History shows. The probe below
                        # replaces it with what the file itself says; this
                        # stays only if that probe fails. A path changes only
                        # when determine_output_path renames a conversion's
                        # output, which it names after the target container,
                        # so the extension is the container: mp4, the only
                        # one a job converts to.
                        media.container = os.path.splitext(output_path)[1].lstrip(".")

                    # Refresh stored size + mtime to the processed file's
                    # on-disk stats.  Without this, the DB still holds the
                    # ORIGINAL file's values.  If the user later dismisses
                    # the job, deletes the processed file, and restores the
                    # original (preserving its timestamps), size+mtime match
                    # the stale DB values exactly — the scanner sees no
                    # change and skips the file even though it needs
                    # re-processing.  Updating here ensures any restored
                    # original (different size or mtime) triggers a re-probe.
                    final_path = output_path if output_path else media.path
                    try:
                        st = os.stat(final_path)
                        media.size  = st.st_size
                        media.mtime = st.st_mtime
                    except OSError:
                        pass  # non-critical — worst case next scan re-probes

                    # Re-probe and replace this file's Track rows to match
                    # what's actually on disk now.
                    #
                    # This step exists because of a real, confirmed gap:
                    # syncing size/mtime above (needed to fix a DIFFERENT
                    # bug — a restored original file looking "unchanged")
                    # is exactly what makes every future DELTA scan (the
                    # default mode, and what the scheduler always uses)
                    # see this file as unchanged and skip re-probing it —
                    # permanently, until someone runs a full/forced
                    # rescan. Without refreshing Track rows here, they'd
                    # keep describing the PRE-processing file forever.
                    #
                    # Concrete impact this was causing: AC3 Forge's own
                    # candidate query (files with an AAC 5.1 track and no
                    # existing forge job) depends entirely on the Track
                    # table's codec/channels fields staying accurate. A
                    # stale row can point that query wrong in either
                    # direction — still offering a file whose audio isn't
                    # actually AAC anymore, or failing to offer one that
                    # now is, depending on what the pipeline just changed.
                    #
                    # A probe failure here is non-critical in the same
                    # spirit as the size/mtime OSError above — the actual
                    # FFmpeg work already succeeded and the file is
                    # correctly on disk; this is best-effort bookkeeping,
                    # not something that should turn a real success into
                    # a failure. The file is marked to be looked at again
                    # (see the ProbeError branch below).
                    try:
                        probe_data = probe_file(final_path, app_settings.FFPROBE_PATH)
                        fmt_info   = extract_format_info(probe_data)
                        track_list = with_bcp47(extract_tracks(probe_data),
                                                bcp47_languages(final_path, probe_data))

                        _answers_as_they_are_now(db, media)

                        # The rows about to be replaced are what the stored
                        # answers and the Language Review questions are
                        # keyed against, so both are carried across first.
                        # See rekey_track_answers and rekey_language_flags.
                        has_answers = any(getattr(media, a) for a in ANSWER_COLUMNS)
                        has_flags = any(
                            db.query(Flag.id).filter(Flag.file_id == media.id).first()
                            for Flag in (AudioLanguageFlag, SubtitleLanguageFlag)
                        )
                        if has_answers or has_flags:
                            before = [_track_to_dict(t) for t in
                                      db.query(Track).filter(Track.file_id == media.id)]
                            removals = {
                                (a.action_type, a.stream_index)
                                for a in db.query(PlannedAction).filter(
                                    PlannedAction.queue_item_id == job.id,
                                    PlannedAction.action_type.in_(
                                        ("drop_track", "extract_subtitle")),
                                )
                            }
                            mapping = job_stream_mapping(
                                before, track_list,
                                {si for _kind, si in removals}, final_path)
                            if has_answers:
                                # First, as the next line drops the answers
                                # of the subtitles that left the file.
                                answered = answered_meanwhile(db, media, asked_about)
                                rekey_media_answers(media, before, track_list, mapping)
                            if has_flags or answered:
                                rekey_language_flags(
                                    db, media.id, mapping,
                                    {si for kind, si in removals
                                     if kind == "extract_subtitle"})

                        replace_track_rows(db, media.id, track_list)

                        # A job can drop a forged AC3 with the AAC it was
                        # built from, as the two share a language. Its forge
                        # job kept saying "success", which kept the file off
                        # the Forge page's candidates until an undo found
                        # nothing to remove. From the same probe, in the
                        # same commit, as a revert does it.
                        from app.core.forge import settle_forge_jobs
                        settle_forge_jobs(db, media.id, track_list, after="job")

                        primary_video_codec = next(
                            (t["codec"] for t in track_list if t["track_type"] == "video"),
                            None,
                        )
                        media.duration    = fmt_info.get("duration")
                        media.video_codec = primary_video_codec
                        # 0 after a conversion to MP4, which cannot hold
                        # fonts; unchanged when the file stayed MKV.
                        media.font_attachments = fmt_info.get("font_attachments")
                        media.cover_art = fmt_info.get("cover_art")
                        # Always wins over the extension-based guess above
                        # (used when the path changed) — an actual fresh
                        # probe is strictly more reliable than inferring
                        # the container from a filename extension.
                        fresh_container = fmt_info.get("container")
                        if fresh_container:
                            media.container = fresh_container
                    except ProbeError as exc:
                        logger.warning(
                            "Post-job track refresh failed for %s: %s — "
                            "Track rows may be stale until the file can be "
                            "probed again",
                            final_path, exc,
                        )
                        # The subtitles the job extracted are beside the
                        # file whatever the probe says, and as they are no
                        # longer in it, no later look at it brings their
                        # questions back.
                        _answers_as_they_are_now(db, media)
                        answered = answered_meanwhile(db, media, asked_about)
                        clear_media_answers(media, "the processed file could not be probed")
                        # The rows still describe the file before the job,
                        # and the size and mtime written above are the new
                        # file's, so a delta scan saw nothing to look at and
                        # the record stayed wrong until a Force Full Rescan.
                        # Marked, the worker looks again straight after this
                        # successful job, and a scan does after that until a
                        # probe works (MediaFile.reevaluate_after_job).
                        #
                        # Not the -1 stamp a revert writes. With it, the scan
                        # that re-probed found the stamp changed and the
                        # tracks unlike the stale rows, read the file as
                        # replaced (scanner._replaced_on_disk), and forgot
                        # its Confirm correct answers too, which this branch
                        # deliberately keeps. Both measured with a real job.
                        media.reevaluate_after_job = True
            else:
                media.status = "error"

        db.commit()
        logger.info("Job %d → %s%s", job_id,
                    "success" if success else "failed",
                    f" ({error})" if error else "")
        if answered:
            settle_answered(db, job_id, answered)
    except Exception as exc:
        db.rollback()
        logger.exception("Failed to finalise job %d", job_id)
        # Emergency fallback: open a FRESH connection (not contaminated by
        # the failed transaction above) and do a minimal status update so
        # the job doesn't stay "processing" indefinitely in the UI.
        _emergency_fail_job(
            job_id,
            f"Finalisation failed: {type(exc).__name__}: {exc}",
        )
    finally:
        db.close()


def _fingerprint(path: str) -> tuple[int, float] | None:
    """
    Size and mtime, or None when the path cannot be stat'ed.

    The identity revert already relies on (RevertPoint.processed_size and
    processed_mtime): a file whose size and mtime both match is treated as
    the same file. Inode is left out on purpose. A move between disks
    underneath the same path — Unraid's mover taking a file from cache to
    array, for instance — may give an unchanged file a new inode. Whether
    it does on a real Unraid share has not been checked, so inode is not
    relied on in either direction.
    """
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return stat.st_size, stat.st_mtime


def _requeue_cut_off_job(job_id: int) -> None:
    """
    Put a job a shutdown cut off back in the queue, as though never claimed.

    Only a row still at "processing": an aborted job is "cancelled" already
    and stays so, and one that finished before the cancellation reached it
    keeps its outcome. _run_job finishes its bookkeeping before letting a
    cancellation through once the output has been swapped in, so a job
    still at "processing" here never replaced anything, and running it
    again from the start is safe.
    """
    with SessionLocal() as db:
        job = db.get(QueueItem, job_id)
        if job is None or job.status != "processing":
            return
        job.status         = "pending"
        job.started_at     = None
        job.progress       = 0.0
        job.current_action = None
        db.commit()
        logger.info("Job %d was cut off by shutdown — back in the queue", job_id)


def _cancel_for_changed_source(job_id: int, reason: str, *, reset_stamp: bool = True) -> None:
    """
    End a job whose source changed while it ran, or was gone by the time
    its turn came (_load_job_data), and decide the file again.

    Cancelled, not failed. Nothing went wrong in Remuxarr: something else
    replaced, renamed or removed the file, and a failure would put it in
    the Failed tab and count towards the failure-email breaker, which
    reads only success, failed and dry_run (_load_email_notify_data).

    The scan stamp is reset the way abort_job resets it, so a delta scan
    looks at the file again even if the re-evaluation below cannot. Then,
    if anything is at the path now, it is probed and decided at once —
    the same evaluation a retry runs — and the Sonarr and Radarr IDs carry
    over through newest_arr_ids from this job's own row.

    A job no longer at "processing" (aborted by the user meanwhile) is
    left as it is.

    reset_stamp=False is for a file whose record, not the file, was found
    wrong at pickup. The stamp is left for the re-evaluation's replacement
    check to compare (see _load_job_data), and written only if the
    re-evaluation fails, so the next delta scan still looks at the file.
    """
    with SessionLocal() as db:
        job = db.get(QueueItem, job_id)
        if job is None or job.status != "processing":
            return
        job.status         = "cancelled"
        job.error_message  = reason
        job.completed_at   = utcnow()
        job.progress       = 0.0
        job.current_action = None
        path = None
        if job.media_file:
            path = job.media_file.path
            if reset_stamp:
                job.media_file.size   = -1
                job.media_file.mtime  = -1.0
            job.media_file.status = "skipped"
        db.commit()
        logger.info("Job %d cancelled: %s", job_id, reason)

        if not path or not os.path.exists(path):
            return
        try:
            cfg = get_app_settings(db)
            _process_file(
                db, path, cfg,
                force_probe = True,
                dry_run     = cfg.get("dry_run_mode", False),
                stats       = ScanStats(),
            )
        except Exception:
            db.rollback()
            if not reset_stamp:
                db.query(MediaFile).filter(MediaFile.path == path).update(
                    {"size": -1, "mtime": -1.0}, synchronize_session=False)
                db.commit()
            logger.exception(
                "Job %d: re-evaluating %s after its source changed failed — "
                "the next scan will pick it up", job_id, path,
            )


def _emergency_fail_job(job_id: int, reason: str) -> None:
    """
    Minimal last-resort update: mark a job as 'failed' using a brand-new
    database session that is not contaminated by any previous transaction.

    Called when _finish_job's main commit fails (e.g. database is locked)
    to ensure the job always leaves the "processing" state and the UI does
    not get stuck showing 100% progress indefinitely.
    """
    try:
        with SessionLocal() as db:
            job = db.get(QueueItem, job_id)
            if job and job.status == "processing":
                job.status        = "failed"
                job.error_message = reason[:500]
                job.completed_at  = utcnow()
                if job.media_file:
                    job.media_file.status = "error"
                db.commit()
                logger.info(
                    "Emergency cleanup: job %d marked 'failed' via fresh session",
                    job_id,
                )
    except Exception:
        # At this point there is nothing more we can do — the startup
        # cleanup in start_worker() will catch it on the next restart.
        logger.exception(
            "Emergency cleanup also failed for job %d — "
            "job will be reset to 'failed' on next restart",
            job_id,
        )


def _reevaluate_after_job(job_id: int) -> None:
    """
    Look at the job's file again if it was marked while the job ran or as it
    finished (MediaFile.reevaluate_after_job): a language answered, a
    confirmation cleared, a scan that reached the file, or a post-job probe
    that failed.

    The job decided before the first three, and _finish_job has just recorded
    the file's new size and mtime, so no delta scan would look; after the
    last the stored tracks still describe the file before the job.
    queue_single_file re-probes and re-decides the way a webhook does, and
    _process_file clears the mark once its probe works; nothing is running
    for the file any more.
    """
    db = SessionLocal()
    try:
        job = db.get(QueueItem, job_id)
        media = db.get(MediaFile, job.file_id) if job else None
        if media is None or not media.reevaluate_after_job:
            return
        logger.info("Job %d: %s was marked to be looked at again after it — "
                    "looking now", job_id, media.path)
        queue_single_file(db, media.path)
    except Exception:
        db.rollback()
        logger.exception("Job %d: could not look at its file again after it finished; "
                         "the next scan will", job_id)
    finally:
        db.close()


def _load_post_job_data(job_id: int) -> dict | None:
    """
    Consolidated read for everything _run_and_broadcast needs after a job
    finishes: the final status/filename/error for the WebSocket broadcast,
    plus Sonarr and Radarr notification data if applicable.

    This replaces what used to be three separate sequential SessionLocal()
    opens (_load_final_state, then _load_arr_notify_data called once for
    Sonarr and again for Radarr) with one. All three were pure reads with
    no mutation, so merging them changes no observable behavior — it only
    reduces how many times this, the highest-frequency code path in the
    app (runs after every single completed job), checks a connection out
    of the pool. Under a busy scan with several jobs completing close
    together, each additional sequential session open is one more chance
    to collide with SQLite's single-writer lock and sit blocked holding a
    pool slot for up to the 30s busy_timeout — cutting three opens down to
    one directly reduces that exposure.

    Sonarr/Radarr data is computed unconditionally here (previously it was
    only fetched when the job succeeded) since the extra in-session reads
    are effectively free once the session is already open — the caller
    still only acts on them when final["status"] == "success", so this
    changes no observable output, only when the read happens.
    """
    with SessionLocal() as db:
        job: QueueItem | None = db.get(QueueItem, job_id)
        if job is None:
            return None

        final = {
            "status":      job.status,
            "filename":    job.media_file.filename if job.media_file else "",
            "error":       job.error_message,
            "is_new_file": job.is_new_file,
            "output_path": job.output_path,
        }

        cfg = get_app_settings(db)

        sonarr = _arr_notify_target(cfg, "sonarr", job.sonarr_series_id,
                                    job.output_path, f"job {job_id}")
        radarr = _arr_notify_target(cfg, "radarr", job.radarr_movie_id,
                                    job.output_path, f"job {job_id}")
        lookup = _arr_lookup_candidates(cfg, job.sonarr_series_id,
                                        job.radarr_movie_id, job.output_path,
                                        f"job {job_id}")
        return {"final": final, "sonarr": sonarr, "radarr": radarr,
                "lookup": lookup}


def _arr_notify_target(cfg: dict, service: str, entity_id: int | None,
                       local_path: str | None, context: str) -> dict | None:
    """
    What _trigger_arr_notify needs to tell Sonarr or Radarr about a file,
    or None when there is no one to tell: no series/movie id (neither the
    service's webhook nor a lookup has given the file one), the service
    off, or its url or key missing.

    service is "sonarr" or "radarr", which is also the prefix of each of
    its settings. Shared by jobs and reverts; context names which, for the
    log line.
    """
    if not entity_id:
        return None
    connection = arr_connection(cfg, service, local_path, context)
    if connection is None:
        return None
    return {"entity_id": entity_id, **connection}


def _arr_lookup_candidates(cfg: dict, sonarr_id: int | None,
                           radarr_id: int | None, local_path: str | None,
                           context: str) -> list[dict]:
    """
    The services to ask which series or movie a file belongs to, in the
    order to ask them, when it carries no ID from either.

    The IDs used to come only from a webhook, so a file a scan found was
    never announced to Sonarr or Radarr at all. A file that carries one
    service's ID belongs to that service and asks nobody. Sonarr comes
    first; Radarr is asked only when Sonarr has no match (_find_then_notify).
    Each entry is arr_connection's, with the service named, so the path is
    already in that service's terms.
    """
    if sonarr_id or radarr_id or not local_path:
        return []
    candidates = []
    for service in ("sonarr", "radarr"):
        connection = arr_connection(cfg, service, local_path, context)
        if connection is not None:
            candidates.append({"service": service, **connection})
    return candidates


def _remember_arr_id_on_job(job_id: int, service: str, entity_id: int) -> None:
    """
    Store an ID found by lookup on the job's own row, where newest_arr_ids
    reads it back for the file's later jobs and reverts, so the lookup is
    made once per file rather than once per job.
    """
    column = "sonarr_series_id" if service == "sonarr" else "radarr_movie_id"
    with SessionLocal() as db:
        job = db.get(QueueItem, job_id)
        if job is not None:
            setattr(job, column, entity_id)
            db.commit()


def _remember_arr_id_on_file(file_id: int, service: str, entity_id: int) -> None:
    """
    The same for a revert, which has no row of its own: the file's newest
    queue item takes the ID, which is the row newest_arr_ids reads first.
    """
    column = "sonarr_series_id" if service == "sonarr" else "radarr_movie_id"
    with SessionLocal() as db:
        item = (db.query(QueueItem)
                  .filter(QueueItem.file_id == file_id)
                  .order_by(QueueItem.id.desc())
                  .first())
        if item is not None:
            setattr(item, column, entity_id)
            db.commit()


async def _find_then_notify(candidates: list[dict], loop: asyncio.AbstractEventLoop,
                            remember, context: str) -> None:
    """
    Fire-and-forget task: find the file's series or movie, store the ID,
    then rescan and restore quality as for a file that came with one.

    Runs here rather than in the loaders, which hold a database session:
    the lookup is an HTTP request, and a slow Sonarr would hold the
    connection with it. A failed request is logged and the next service is
    asked, as a failed rescan is logged and costs a delayed refresh.
    """
    def _find():
        for candidate in candidates:
            try:
                entity_id = find_arr_id(candidate["service"], candidate["url"],
                                        candidate["api_key"], candidate["output_path"])
            except Exception as exc:
                # An HTTP error holds the server's response, and the
                # connection with it, until it is closed; left to the
                # garbage collector, Python 3.14 reports it.
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()
                logger.warning("Could not look up %s in %s for %s: %s",
                               candidate["output_path"], candidate["service"],
                               context, exc)
                continue
            if entity_id:
                return candidate, entity_id
        return None, None

    try:
        candidate, entity_id = await loop.run_in_executor(None, _find)
    except Exception:
        logger.exception("Sonarr/Radarr lookup failed for %s", context)
        return
    if not entity_id:
        logger.info("%s is not in Sonarr or Radarr, so neither is told about %s",
                    candidates[0]["output_path"], context)
        return

    try:
        await loop.run_in_executor(None, remember, candidate["service"], entity_id)
    except Exception:
        logger.exception("Could not store the %s ID found for %s",
                         candidate["service"], context)

    data = {"entity_id": entity_id, "url": candidate["url"],
            "api_key": candidate["api_key"], "output_path": candidate["output_path"]}
    if candidate["service"] == "sonarr":
        await _trigger_arr_notify(data, loop, notify_sonarr,
                                  restore_episode_quality, "Sonarr")
    else:
        await _trigger_arr_notify(data, loop, notify_radarr,
                                  restore_movie_quality, "Radarr")


async def _trigger_arr_notify(
    data:         dict,
    loop:         asyncio.AbstractEventLoop,
    notify_fn,              # notify_sonarr or notify_radarr
    restore_fn,             # restore_episode_quality or restore_movie_quality
    service_name: str,
) -> None:
    """
    Fire-and-forget task: rescan, then put the quality back.

    Both run in one executor job so the ordering is not in doubt. The
    restore polls for the file record the rescan creates, so starting it
    before the command is queued would spend its whole deadline waiting
    for work that had not been asked for yet.
    """
    def _rescan_then_restore():
        notify_fn(data["url"], data["api_key"], data["entity_id"])
        if data.get("output_path"):
            restore_fn(
                data["url"], data["api_key"], data["entity_id"],
                data["output_path"],
            )

    try:
        await loop.run_in_executor(None, _rescan_then_restore)
    except Exception:
        logger.exception(
            "%s post-job notification failed for entity %d",
            service_name, data["entity_id"],
        )


def _load_plex_notify_data(job_id: int) -> dict | None:
    """
    Load Plex notification parameters — an immediate lightweight library
    refresh is returned for EVERY successful job, regardless of whether it
    was classified as new or reprocessed, and regardless of the backlog
    toggle below. For reprocessed files, IF plex_analyze_backlog_enabled
    is on (off by default), this ALSO enqueues a PlexAnalyzeBacklog row so
    a delayed explicit Analyze runs later (during the configured window)
    to fix stream metadata that a plain refresh alone won't force Plex to
    re-read.

    The backlog is a separate, opt-in safety net rather than something
    that runs unconditionally: direct testing across a 1,300-item backlog
    showed the refresh below (combined with Plex's own scheduled
    maintenance) already catches the overwhelming majority of reprocessed
    files on its own. Most installs won't need the backlog at all.

    Returning the refresh data unconditionally (rather than only for
    is_new_file cases) is what protects against is_new_file being wrong —
    see the inline comment below for why that classification can diverge
    from Plex's actual indexed state.

    Plex notification is considered for EVERY successful job when enabled,
    and needs no ID: Plex is told by path. Sonarr and Radarr are told by
    series or movie ID, which a scanned file has to have looked up first
    (_arr_lookup_candidates).
    """
    with SessionLocal() as db:
        job = db.get(QueueItem, job_id)
        if not job:
            return None
        cfg = get_app_settings(db)
        connection = plex_connection(cfg, f"job {job_id}")
        if connection is None:
            return None
        url, token, mappings = connection

        # Always fire the immediate lightweight refresh, regardless of
        # is_new_file. A plain refresh is a single cheap call (no full
        # section-item-listing fetch — that expense is unique to the
        # Analyze path below) so doing it unconditionally is safe even
        # during a large batch, and it's what actually fixes the case
        # where is_new_file was WRONG:
        #
        # is_new_file reflects "does Remuxarr's own DB already have a row
        # for this path" — a proxy for "has Plex already indexed this
        # file" that can diverge from reality (a stale row from an earlier
        # partial import, a previous version that got deleted and
        # re-downloaded, an earlier attempt that never actually reached
        # Plex, etc.). When that happens, the reprocessed branch below
        # would otherwise queue the file for the backlog and it would sit
        # there — possibly for hours — until the analyze window opens,
        # even though Plex never had anything to "re"-analyze in the
        # first place. Firing the refresh here means a misclassified new
        # file still gets Plex's automatic deep-scan immediately; the
        # backlog's later Analyze attempt (if is_new_file is genuinely
        # False) becomes a harmless, correctly-targeted no-op in that
        # case since the file will already be properly indexed by then.
        refresh_data = {
            "url":        url,
            "token":      token,
            "mappings":   mappings,
            "local_path": job.output_path,
        }

        if job.is_new_file:
            return refresh_data

        # Reprocessed file. Whether this ALSO queues for the backlog drain
        # is gated by its own separate toggle, off by default — direct
        # testing across a 1,300-item backlog showed the refresh above
        # (plus Plex's own scheduled maintenance) already catches the
        # overwhelming majority of reprocessed files on its own, so this
        # queue is an opt-in safety net rather than something that should
        # run unconditionally for every reprocess. See settings.py's
        # "Plex Analyze Backlog" group.
        if not cfg.get("plex_analyze_backlog_enabled", False):
            return refresh_data

        # Queue for the backlog drain so a delayed explicit Analyze runs
        # later to catch the case where Plex DOES already have this path
        # indexed with now-stale stream metadata (the refresh above alone
        # won't force that re-read). Dedup: skip if this file already has
        # a pending backlog entry (e.g. retried twice before the previous
        # entry drained).
        existing = (
            db.query(PlexAnalyzeBacklog)
            .filter(PlexAnalyzeBacklog.file_id == job.file_id)
            .first()
        )
        if not existing:
            # If this job changed an audio track's language, record every
            # audio track's language in the file it wrote, so the drain loop
            # can check whether Plex's own scheduled maintenance already
            # picked the change up before bothering with an explicit Analyze
            # call. Confirmed (via manual testing) that Plex's own
            # maintenance does often catch these on its own, just not
            # reliably for every file — this lets Remuxarr skip the redundant
            # Analyze call for the files Plex already got right, while still
            # guaranteeing correctness via the fallback for the ones it
            # missed. The whole list, not one language: see
            # PlexAnalyzeBacklog.expected_audio_languages. From the Track
            # rows, which _finish_job has just refreshed from the output.
            audio_fix = (
                db.query(PlannedAction.id)
                .filter(
                    PlannedAction.queue_item_id == job.id,
                    PlannedAction.target_language.isnot(None),
                    PlannedAction.track_type == "audio",
                )
                .first()
            )
            expected_audio = None
            if audio_fix:
                expected_audio = [
                    t.language or "und"
                    for t in db.query(Track)
                    .filter(Track.file_id == job.file_id, Track.track_type == "audio")
                    .order_by(Track.stream_index)
                ]

            # Deliberately explicit rather than folded into the queued-for-
            # backlog message below — this is the one line that tells us,
            # unambiguously, whether the capture at THIS end worked. If
            # this ever logs "no target_language found on any PlannedAction"
            # for a job whose reason clearly says "Fix undefined language
            # tag", the bug is here (or upstream in how actions are
            # persisted) — not in the Plex-side verification check.
            logger.info(
                "Plex: backlog capture for job %d (reason=%r) — "
                "expected audio languages=%r",
                job.id, job.reason, expected_audio,
            )

            db.add(PlexAnalyzeBacklog(
                file_id=job.file_id,
                expected_audio_languages=(json.dumps(expected_audio)
                                          if expected_audio is not None else None),
            ))
            db.commit()
            logger.info(
                "Plex: queued %s for backlog analyze (drains during the "
                "configured window)%s",
                job.output_path,
                f" — will verify audio languages {expected_audio} first" if expected_audio else "",
            )
        return refresh_data


def _load_forge_plex_notify_data(forge_job_id: int) -> dict | None:
    """
    Plex notification parameters for a completed AC3 Forge job — the forge
    counterpart to _load_plex_notify_data.

    Forge REPLACES a file in place with a changed audio layout, so Plex's
    stored stream metadata goes stale the instant the job finishes: the AC3
    track the user just created isn't in Plex's index, and clients won't be
    offered it. Since bitstreaming that track to a receiver is the entire
    point of the feature, having no notification here made a perfectly
    successful forge look like it had done nothing at all. The main
    pipeline notified Plex after every job; this path never did.

    Sonarr/Radarr are deliberately NOT notified. Forge neither renames nor
    moves the file, so their databases stay correct, and Ac3ForgeJob
    carries no *arr IDs to notify with — forge jobs are user-initiated
    from the Forge page, not webhook-originated.

    Returns the same {url, token, mappings, local_path} payload
    _trigger_plex_notify expects, or None when Plex is off or unconfigured.
    """
    with SessionLocal() as db:
        job = db.get(Ac3ForgeJob, forge_job_id)
        if not job:
            return None
        media = db.get(MediaFile, job.file_id)
        if not media:
            return None

        cfg = get_app_settings(db)
        return _plex_refresh_target(db, cfg, media, f"forge job {forge_job_id}")


def _plex_refresh_target(db, cfg: dict, media: MediaFile,
                         context: str) -> dict | None:
    """
    What _trigger_plex_notify needs to refresh media.path in Plex, or None
    when Plex is off or unconfigured. Queues the deeper Analyze too, when
    plex_analyze_backlog_enabled is on: used where a file's tracks changed
    — a forge run, a revert — which a plain refresh often does not make
    Plex re-read. context names the caller for the log lines.
    """
    connection = plex_connection(cfg, context)
    if connection is None:
        return None
    url, token, mappings = connection

    # Tracks appearing or disappearing is precisely the case the backlog
    # exists for: a plain refresh often won't make Plex re-read stream
    # metadata, and the whole point of forging AC3 — or of a revert — is
    # that the client sees the tracks the file now has. Queue the deeper
    # Analyze when the user has opted into it. No expected_language: that
    # check is for a job that re-tagged a track, and neither caller is one.
    if cfg.get("plex_analyze_backlog_enabled", False):
        # Same dedup as the main pipeline's enqueue. Without it a file that
        # is forged and then undone — or forged twice while the drain is
        # behind — accumulates a backlog row per operation, and every one
        # of them issues its own Analyze against the same ratingKey.
        # Analyze is the expensive Plex call the backlog exists to
        # rate-limit in the first place, so duplicates defeat the point of
        # the queue and multiply load on a server that is often a NAS.
        existing = (
            db.query(PlexAnalyzeBacklog)
            .filter(PlexAnalyzeBacklog.file_id == media.id)
            .first()
        )
        if existing:
            logger.debug(
                "Plex: %s already queued for backlog analyze, not re-adding "
                "after %s", media.path, context,
            )
        else:
            db.add(PlexAnalyzeBacklog(file_id=media.id, expected_language=None))
            db.commit()
            logger.info(
                "Plex: queued %s for backlog analyze after %s",
                media.path, context,
            )

    return {
        "url":        url,
        "token":      token,
        "mappings":   mappings,
        "local_path": media.path,
    }


def _load_revert_notify_data(file_id: int, restored_path: str) -> dict:
    """
    Who to tell about a reverted file: Sonarr or Radarr, and Plex — the
    same as after a job. A revert changes the tracks and often the
    extension, so the services' view of the file is as stale as after one.

    The series/movie id comes from the newest queue item for the file that
    carries one: from the service's webhook, or from an earlier lookup by
    folder. A file with neither is looked up as a job's is
    (_arr_lookup_candidates), and the ID found goes on its newest queue item.

    restored_path, not MediaFile.path: the revert's own bookkeeping can fail
    after the file is written, leaving the row on the old path, and it is
    the file on disk the services need to find.
    """
    with SessionLocal() as db:
        cfg = get_app_settings(db)
        context = f"the revert of {restored_path}"

        sonarr_id, radarr_id = newest_arr_ids(db, file_id)
        sonarr = _arr_notify_target(cfg, "sonarr", sonarr_id,
                                    restored_path, context)
        radarr = _arr_notify_target(cfg, "radarr", radarr_id,
                                    restored_path, context)
        lookup = _arr_lookup_candidates(cfg, sonarr_id, radarr_id,
                                        restored_path, context)

        plex = None
        media = db.get(MediaFile, file_id)
        if media is not None:
            plex = _plex_refresh_target(db, cfg, media, context)
            if plex is not None:
                plex["local_path"] = restored_path

        return {"sonarr": sonarr, "radarr": radarr, "lookup": lookup,
                "plex": plex}


async def notify_after_revert(file_id: int, restored_path: str) -> None:
    """
    Tell Sonarr, Radarr and Plex about a reverted file, as _run_and_broadcast
    does after a job: rescan then put the quality back, and refresh Plex.

    Runs on the main loop, fire-and-forget, AFTER the revert has released the
    file — the quality restore can wait up to two minutes for the rescan, and
    the file must not stay locked against jobs while it does.
    """
    loop = asyncio.get_running_loop()
    try:
        data = await loop.run_in_executor(
            None, _load_revert_notify_data, file_id, restored_path,
        )
    except Exception:
        logger.exception("Could not load notification settings after a revert")
        return

    if data["sonarr"]:
        asyncio.create_task(_trigger_arr_notify(
            data["sonarr"], loop, notify_sonarr, restore_episode_quality,
            "Sonarr",
        ))
    if data["radarr"]:
        asyncio.create_task(_trigger_arr_notify(
            data["radarr"], loop, notify_radarr, restore_movie_quality,
            "Radarr",
        ))
    if data["lookup"]:
        asyncio.create_task(_find_then_notify(
            data["lookup"], loop,
            functools.partial(_remember_arr_id_on_file, file_id),
            f"the revert of {restored_path}",
        ))
    if data["plex"]:
        asyncio.create_task(_trigger_plex_notify(data["plex"], loop))


async def _trigger_plex_notify(data: dict, loop: asyncio.AbstractEventLoop) -> None:
    """
    Fire-and-forget task that fires the immediate lightweight refresh.
    Called for every successful job when Plex is enabled — both new and
    reprocessed files get this call; reprocessed files additionally get a
    PlexAnalyzeBacklog entry queued (see _load_plex_notify_data) for a
    delayed explicit Analyze on top of this refresh.
    """
    try:
        await loop.run_in_executor(
            None, notify_plex_new_file,
            data["url"], data["token"], data["mappings"], data["local_path"],
        )
    except Exception:
        logger.exception(
            "Plex post-job notification failed for %s", data["local_path"],
        )


def _load_email_notify_data(job_id: int) -> dict | None:
    """
    Decide whether a failure-notification email should be sent for this
    job, updating the consecutive-failure circuit breaker in the process.

    Called once per finished job, for every outcome — success, dry_run
    preview, or failed — never for cancelled/skipped/manual_review, since
    those statuses are set via entirely separate code paths that never
    reach _run_and_broadcast's completion block at all.

    Breaker semantics:
      success / dry_run  → counter resets to 0, breaker un-trips.
                            This happens even if email_enabled is False, so
                            the state stays accurate if email gets turned
                            on again later. A dry-run preview success
                            counts as a reset too — it demonstrates the
                            pipeline is currently working for that file.
      failed              → counter increments by 1, UNTIL the breaker
                            trips; once tripped the counter freezes and
                            stays frozen until a success resets it —
                            identically whether or not email is enabled
                            (so toggling email off after a trip can't
                            resume counting). The frozen value is the
                            "tripped at N" figure.
                            A dry-run preview FAILURE counts as a real
                            failure here too — if dry-run previews are
                            failing due to a config mistake, that's exactly
                            the kind of thing this feature should catch,
                            arguably more urgently, since the user is
                            actively testing a change at that point.

    Threshold crossing produces exactly ONE "tripped" email; every failure
    after that produces nothing at all until a success resets the breaker.

    Returns None (nothing to send) or a dict describing the one email to
    send — handed to _trigger_email_notify for the actual SMTP work.
    """
    with SessionLocal() as db:
        job = db.get(QueueItem, job_id)
        if not job or job.status not in ("success", "failed", "dry_run"):
            return None

        cfg = get_app_settings(db)

        state = db.get(NotificationState, 1)
        if state is None:
            state = NotificationState(id=1, consecutive_failures=0, breaker_tripped=False)
            db.add(state)
            db.flush()

        if job.status in ("success", "dry_run"):
            state.consecutive_failures = 0
            state.breaker_tripped      = False
            db.commit()
            return None

        # job.status == "failed"
        threshold = cfg.get("email_failure_threshold", 5)

        # Once tripped, the incident is already "open": no further
        # counting and no further emails until a success resets it —
        # identically whether or not email is enabled. Previously the
        # email-DISABLED branch kept incrementing past the threshold
        # while the email-ENABLED+tripped branch froze, so toggling email
        # off after a trip silently resumed counting and the two paths
        # disagreed about the same state. The frozen value is the
        # "tripped at N" figure; keeping it stable is what makes that
        # number meaningful.
        if state.breaker_tripped:
            return None

        state.consecutive_failures += 1
        if state.consecutive_failures >= threshold:
            state.breaker_tripped = True

        # Email off: breaker state is now updated and accurate (the
        # reason this runs even while disabled — so it's coherent if
        # email is re-enabled later); nothing to send.
        if not cfg.get("email_enabled", False):
            db.commit()
            return None

        if state.breaker_tripped:
            # Crossed the threshold on THIS failure → the one tripped
            # email (which doesn't include a filename).
            db.commit()
            return {"kind": "tripped", "count": state.consecutive_failures, "cfg": cfg}

        # Only the per-failure email below needs the filename, so resolve
        # it here rather than before the tripped branch that ignores it.
        media    = job.media_file
        filename = media.filename if media else "unknown file"
        db.commit()
        return {
            "kind":     "failure",
            "filename": filename,
            "error":    job.error_message,
            "count":    state.consecutive_failures,
            "cfg":      cfg,
        }


async def _trigger_email_notify(data: dict, loop: asyncio.AbstractEventLoop) -> None:
    """Fire-and-forget task: sends the email decided by _load_email_notify_data."""
    try:
        if data["kind"] == "tripped":
            await loop.run_in_executor(
                None, send_breaker_tripped_email, data["cfg"], data["count"],
            )
        else:
            await loop.run_in_executor(
                None, send_failure_email,
                data["cfg"], data["filename"], data["error"], data["count"],
            )
    except Exception:
        logger.exception("Email notification dispatch failed for job")


# ── Forge job processing ───────────────────────────────────────────────────────

async def _process_next_forge(ws_manager) -> bool:
    """Claim and run the next pending forge job. Returns True if a job ran."""
    from app.core.forge import claim_next_forge_job, load_forge_final_state

    loop   = asyncio.get_running_loop()
    job_id = await loop.run_in_executor(None, claim_next_forge_job)
    if job_id is None:
        return False

    # Only a stop cancels this task: stop_worker, or the event loop's own
    # teardown if that never ran. A run cut off before the file was replaced
    # goes back to the queue; one that got further has already recorded its
    # outcome (see _run_forge_job), and is left as it is. The single
    # cancellation is spent by the time it gets here, so this await
    # completes, as the one in _run_and_broadcast's finally does.
    try:
        return await _run_forge_job(job_id, ws_manager, loop)
    except asyncio.CancelledError:
        await loop.run_in_executor(None, _requeue_cut_off_forge_job, job_id)
        raise
    except Exception as exc:
        # The forge counterpart of _run_and_broadcast's net. Nothing else
        # caught an error raised outside _run_forge_job's own try, loading
        # the job's data for instance: the task ended with it unretrieved,
        # nothing was logged until the app stopped, and the row stayed at
        # "processing" until the next start, refusing a cancel and keeping
        # the file's queue job from being claimed.
        logger.exception("Forge job %d raised outside its own error handling", job_id)
        if job_id in _forge_unsettled:
            logger.error(
                "Forge job %d may have rewritten its file and its outcome "
                "could not be recorded; it is left as it is, and the next "
                "start marks it interrupted", job_id)
            return True
        try:
            failed = await loop.run_in_executor(
                None, _fail_unfinished_forge_job, job_id,
                f"Stopped by an unexpected error before the file was changed: "
                f"{type(exc).__name__}: {exc}",
            )
            if failed:
                final = await loop.run_in_executor(None, load_forge_final_state, job_id)
                if final:
                    await ws_manager.broadcast_json({
                        "event":    "forge_job_completed",
                        "job_id":   job_id,
                        "status":   final["status"],
                        "filename": final["filename"],
                        "error":    final.get("error"),
                    })
        except Exception:
            logger.exception("Could not mark forge job %d failed", job_id)
        return True
    finally:
        _forge_unsettled.discard(job_id)


def _fail_unfinished_forge_job(job_id: int, error: str) -> bool:
    """
    Fail a forge job still at "processing", for _process_next_forge's net.
    One that recorded its outcome before the error is left as it is. True
    when the row was changed.
    """
    with SessionLocal() as db:
        job = db.get(Ac3ForgeJob, job_id)
        if job is None or job.status != "processing":
            return False
        job.status        = "undo_failed" if job.is_undo else "failed"
        job.error_message = error
        job.completed_at  = utcnow()
        db.commit()
        return True


def _requeue_cut_off_forge_job(job_id: int) -> None:
    """
    Put a forge run a shutdown cut off back in the forge queue.

    The forge counterpart of _requeue_cut_off_job, and safe for the same
    reason: _run_forge_job records the outcome before letting a cancellation
    through once run_forge_command has returned, and the file is replaced
    only inside that call, so a row still at "processing" here never
    replaced it. An undo goes back to "undo_pending", the state it was
    claimed from.
    """
    with SessionLocal() as db:
        job = db.get(Ac3ForgeJob, job_id)
        if job is None or job.status != "processing":
            return
        job.status         = "undo_pending" if job.is_undo else "pending"
        job.started_at     = None
        job.progress       = 0.0
        job.current_action = None
        db.commit()
        logger.info("Forge job %d was cut off by shutdown — back in the queue", job_id)



async def _forge_run(job_id, job_data, input_path, temp_path, covers,
                     on_progress, on_before_staging, on_before_swap,
                     timeout_seconds):
    """
    Build a forge job's command and run it, for _run_forge_job.

    Called inside _run_forge_job's try deliberately: the builders raise
    ValueError on containers their format map doesn't know (instead of
    silently corrupting the file with a matroska default), and that failure
    must mark the forge job failed via the handler there, not escape it.
    """
    from app.core.forge import (
        build_add_ac3_command, build_undo_command, run_forge_command,
    )
    if job_data["is_undo"]:
        action_label = "Removing AC3 5.1 track"
        cmd = build_undo_command(
            input_path              = input_path,
            # Resolved against a fresh probe at load time — NOT the
            # stored add-time audio_track_count. After any pipeline
            # drop that index points past the end, and FFmpeg
            # silently ignores an unmatched negative map: the old
            # undo rewrote the file unchanged and recorded a false
            # "undone" with the AC3 still embedded. See
            # resolve_forge_ac3_for_undo.
            ac3_audio_output_index  = job_data["undo_audio_output_index"],
            temp_path               = temp_path,
            container               = job_data["container"],
            add_faststart           = job_data["add_faststart"],
            titles                  = job_data.get("titles"),
            covers                  = covers,
            quicktime               = job_data.get("quicktime", False),
            rebuilt_tracks          = job_data.get("rebuilt_tracks", ()),
            creation_time           = job_data.get("creation_time"),
            tag_room                = job_data.get("tag_room"),
            dolby_vision            = job_data.get("dolby_vision", ()),
            generate_times          = job_data.get("generate_times", False),
        )
    else:
        action_label = "Adding AC3 5.1 track"
        cmd = build_add_ac3_command(
            input_path        = input_path,
            temp_path         = temp_path,
            aac_stream_index  = job_data["aac_stream_index"],
            audio_track_count = job_data["audio_track_count"],
            container         = job_data["container"],
            add_faststart     = job_data["add_faststart"],
            titles            = job_data.get("titles"),
            covers            = covers,
            rebuilt_tracks    = job_data.get("rebuilt_tracks", ()),
            creation_time     = job_data.get("creation_time"),
            tag_room          = job_data.get("tag_room"),
            dolby_vision      = job_data.get("dolby_vision", ()),
            clear_tags        = job_data.get("inherited_statistics", ()),
            generate_times    = job_data.get("generate_times", False),
        )

    result = await run_forge_command(
        cmd           = cmd,
        input_path    = input_path,
        output_path   = input_path,   # overwrite in-place
        temp_path     = temp_path,
        action_label  = action_label,
        job_id        = job_id,
        progress_callback = on_progress,
        timeout_seconds   = timeout_seconds,
        before_staging    = on_before_staging,
        before_swap       = on_before_swap,
    )
    return result

async def _run_forge_job(job_id: int, ws_manager, loop: asyncio.AbstractEventLoop) -> bool:
    """Run a claimed forge job. Returns True, as it was claimed."""
    from app.core.forge import (
        load_forge_job_data, ForgeProgress, ForgeResult,
        update_forge_progress, finish_forge_job, load_forge_final_state,
        probe_tracks_after_forge,
    )
    from app.core.ffmpeg import copy_out_cover_art, discard_cover_art

    logger.info("Forge worker picked up forge job %d", job_id)
    await ws_manager.broadcast_json({"event": "forge_job_started", "job_id": job_id})

    job_data = await loop.run_in_executor(None, load_forge_job_data, job_id)
    if job_data is None:
        # The job reached a terminal state inside load_forge_job_data
        # itself (file missing, probe failure, no AAC 5.1 left to add
        # from, AC3 already absent → undone, or a layout mismatch →
        # failed) — broadcast that final state now, same as the
        # post-execution path below does.
        # Previously this returned silently, so a job settled at load
        # time looked stuck in the UI until the next poll happened by.
        final = await loop.run_in_executor(None, load_forge_final_state, job_id)
        if final:
            await ws_manager.broadcast_json({
                "event":    "forge_job_completed",
                "job_id":   job_id,
                "status":   final["status"],
                "filename": final["filename"],
                "error":    final.get("error"),
            })
        return True   # job was claimed and settled — counts as "ran"

    input_path = job_data["file_path"]

    # Mirrors the main pipeline's exact formula (_run_job, worker.py) —
    # see run_forge_command's docstring for why this is here at all.
    timeout_minutes = job_data.get("job_timeout_minutes", 120)
    timeout_seconds = float(timeout_minutes) * 60 if timeout_minutes else None

    # Stage the temp file in TEMP_DIR (RAM-backed tmpfs on Unraid) when
    # there's enough free space, falling back to the source file's own
    # directory otherwise — same space-aware logic the main remux pipeline
    # uses. Previously this just did `input_path + ".forge_tmp"`, writing
    # directly next to the source on the array for every add/undo, which
    # meant forge jobs got none of the benefit of staging through RAM and
    # added extra array I/O contention during processing.
    #
    # Named from job_id, not the original basename — mirrors
    # ffmpeg.execute_ffmpeg's own temp naming exactly. Using the original
    # basename here (even after the RAM-staging fix above) reintroduced
    # the exact NAME_MAX failure the main pipeline already fixed:
    # appending a suffix to an already-long Sonarr-style filename can push
    # it past the 255-byte filesystem component limit (confirmed in
    # production there: a 247-byte original filename failed). A job_id is
    # always short and unique, so this can never happen here.
    tmp_dir   = _pick_temp_dir(input_path)
    temp_path = os.path.join(tmp_dir, f"forge_{job_id}.forge_tmp")
    os.makedirs(tmp_dir, exist_ok=True)

    # A forge run rewrites the file in place, as a job does, so it goes
    # through the same revert capture. Adding an AC3 loses nothing, but an
    # existing revert point still has to be rebuilt against the file the
    # forge leaves, or its fingerprint no longer matches and the point is
    # dead. Undoing a forged AC3 that was there before a job ran removes a
    # track that point counts as original, and capture stores it. A file
    # with no usable point gains none from a forge run, add or undo: a point
    # anchored to the forged file would hold only Forge's own AC3, and a
    # restore would put it back (revert_capture.capture).
    #
    # Handled the way _run_job handles its capture: held until the swap has
    # happened, then recorded; deleted on any failure, because a sidecar for
    # a write that never happened describes nothing.
    captured: list[CapturedRevertPoint] = []

    # The file as it was before load_forge_job_data probed it, checked the
    # way _run_job checks its source: first in the staging hook and again
    # just before the swap. Sonarr or Radarr importing an upgrade at this
    # name, or deleting or renaming the file, while FFmpeg ran used to end
    # in a success that overwrote the upgrade with the forged old file, or
    # wrote a deleted file back. A change fails the run (undo_failed for an
    # undo), where a job in the same position is cancelled: a cancelled forge
    # job is not listed in the Forge panel, so nobody would learn of it, and
    # a failed add puts the file back among the candidates. The Forge panel
    # shows the filename above the first 60 characters of the error, so the
    # message starts with what happened.
    source_print = job_data["source_print"]

    def changed_on_disk() -> str | None:
        now = _fingerprint(input_path)
        if now == source_print:
            return None
        what = "Deleted or renamed" if now is None else "Replaced or modified"
        message = (f"{what} on disk while AC3 Forge was running. "
                   f"Nothing was written.")
        logger.warning("Forge job %d: %s: %s", job_id, input_path, message)
        return message

    async def on_before_swap() -> str | None:
        changed = changed_on_disk()
        if changed is None:
            # The run goes on to the swap, with no await in between.
            _forge_unsettled.add(job_id)
        return changed

    async def on_before_staging(produced_path: str) -> str | None:
        # Unlike _run_job's, this fires at most once: a forge run has no
        # retry that re-runs the command, so there is no earlier capture
        # to clear first.
        #
        # The change check comes first: the tag check probes the file, and
        # would refuse one deleted during the encode for the wrong reason.
        changed = changed_on_disk()
        if changed:
            return changed
        # What FFmpeg dropped of a Matroska file is put back first, so the
        # tag check and the capture see the file that will replace it
        # (mkvtoolnix.put_back_after_forge). It never stops the run: when it
        # cannot, the output stays as FFmpeg wrote it, as every Forge
        # output did before.
        problem = await asyncio.get_running_loop().run_in_executor(None, functools.partial(
            mkvtoolnix.put_back_after_forge, input_path, produced_path,
            added_audio=None if job_data["is_undo"] else job_data["audio_track_count"],
            removed_audio=job_data["undo_audio_output_index"] if job_data["is_undo"] else None,
            source=None if job_data["is_undo"] else job_data["aac_stream_index"]))
        if problem:
            logger.warning("Forge job %d: %s: %s", job_id, input_path, problem)
        # An add or an undo that would lose another track or the file's own
        # tags is refused as a job is (_lost_tags_error), before the capture.
        lost = (await _put_back_mp4_tags(input_path, produced_path, job_data["container"])
                or await _lost_tags_error(input_path, produced_path,
                                          added_audio=-1 if job_data["is_undo"] else 1,
                                          timeout_seconds=timeout_seconds))
        if lost:
            return lost
        result, error = await revert_capture.capture(
            input_path    = input_path,
            produced_path = produced_path,
            file_id       = job_data["file_id"],
            job_id        = job_id,
            app_cfg       = job_data["app_cfg"],
            forge         = True,
            # Where the AC3 is, so the capture follows every other track
            # rather than matching it from the files (revert_capture.capture).
            added_audio   = None if job_data["is_undo"] else job_data["audio_track_count"],
            removed_audio = job_data["undo_audio_output_index"] if job_data["is_undo"] else None,
        )
        if result:
            captured.append(result)
        return error

    async def on_progress(prog: ForgeProgress) -> None:
        loop.run_in_executor(
            None, update_forge_progress, job_id, prog.percent, prog.action
        )
        await ws_manager.broadcast_json({
            "event":          "forge_job_progress",
            "job_id":         job_id,
            "progress":       round(prog.percent, 1),
            "current_action": prog.action,
        })

    try:
        # The file's Matroska covers, found by load_forge_job_data in the
        # probe it makes, copied out so the command can attach them again
        # rather than copy each as a video track (build_add_ac3_command). A
        # cover that cannot be copied fails the run here, before FFmpeg
        # starts. It removes its own copies if cancelled, and nothing awaits
        # between its return and the finally that removes them after.
        found, attachments = job_data.get("cover_art") or ([], 0)
        covers, cover_error = await copy_out_cover_art(
            input_path, found, attachments, tmp_dir,
            f"forge_{job_id}", ".forge_tmp", f"Forge job {job_id}",
        )
        try:
            if cover_error:
                result = ForgeResult(success=False, output_path=None,
                                     output_size=None, error=cover_error)
            else:
                result = await _forge_run(
                    job_id, job_data, input_path, temp_path, covers,
                    on_progress, on_before_staging, on_before_swap,
                    timeout_seconds,
                )
        finally:
            discard_cover_art(covers)
    except asyncio.CancelledError:
        # Stopped before the file was replaced: run_staged_subprocess swaps
        # and returns with no await in between. A revert point captured
        # for the output describes a write that never happened.
        for stale in captured:
            delete_sidecar(stale.sidecar_path)
        raise
    except Exception as exc:
        logger.exception("Forge job %d raised an exception", job_id)
        for stale in captured:
            delete_sidecar(stale.sidecar_path)
        await loop.run_in_executor(
            None, finish_forge_job, job_id, False, None, str(exc)
        )
    else:
        def complete() -> None:
            fresh_tracks = None
            if result.success:
                # Before the job is marked finished, for the reason _run_job
                # gives: a crash in between leaves a usable point.
                if captured:
                    _record_revert_point(
                        job_data["file_id"], captured[0], input_path,
                    )
                # For the Track refresh finish_forge_job does with the status.
                # Nothing here may stop the outcome being written: the file
                # has been rewritten, and a row left at "processing" is
                # failed at the next start, which puts a forged file back
                # among the candidates, and adding again gave it a second
                # AC3. Without fresh tracks the stored ones stay until the
                # next scan, which re-probes a file whose size and mtime
                # changed, as after a probe that fails outright.
                try:
                    fresh_tracks = probe_tracks_after_forge(input_path)
                except Exception:
                    logger.exception(
                        "Forge job %d: could not re-read the tracks of %s after "
                        "the run; recording the outcome without them",
                        job_id, input_path)
            else:
                for stale in captured:
                    delete_sidecar(stale.sidecar_path)
            # One retry, for a database briefly locked by a scan's writes.
            # A second failure is let through, and _process_next_forge's net
            # leaves the row as it is (_forge_unsettled).
            for attempt in (1, 2):
                try:
                    finish_forge_job(
                        job_id, result.success, result.output_size, result.error,
                        fresh_tracks=fresh_tracks,
                    )
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    logger.exception(
                        "Forge job %d: recording its outcome failed; trying once more",
                        job_id)
            _forge_unsettled.discard(job_id)

        # One executor call that a cancellation does not interrupt, as in
        # _run_job. The run is over and its outcome known, and after a
        # success the file has already been rewritten: cut off here, the
        # row would stay at "processing" and be put back in the queue, and
        # an add run again appends a second AC3. On cancellation the
        # bookkeeping is waited for and the cancellation then let through.
        # The completion broadcast and the Plex refresh below are skipped,
        # as the app is stopping.
        tail = asyncio.ensure_future(loop.run_in_executor(None, complete))
        try:
            await asyncio.shield(tail)
        except asyncio.CancelledError:
            await tail
            raise

    final = await loop.run_in_executor(None, load_forge_final_state, job_id)
    if final:
        await ws_manager.broadcast_json({
            "event":    "forge_job_completed",
            "job_id":   job_id,
            "status":   final["status"],
            "filename": final["filename"],
            "error":    final.get("error"),
        })

        # Tell Plex the file changed on disk. "success" means an AC3 track
        # was added, "undone" means it was removed — both rewrite the file
        # in place, so Plex's indexed stream metadata is stale either way
        # and the change won't reach clients until Plex re-reads it.
        # Fire-and-forget, exactly as the main pipeline does it: a Plex
        # outage must never mark an otherwise-successful forge job failed.
        if final["status"] in ("success", "undone"):
            plex_data = await loop.run_in_executor(
                None, _load_forge_plex_notify_data, job_id
            )
            if plex_data:
                asyncio.create_task(_trigger_plex_notify(plex_data, loop))

    return True
