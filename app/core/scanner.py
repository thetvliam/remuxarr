"""
Library Scanner
===============
scan_library()      — walk one or more directories, detect new/changed files
queue_single_file() — probe + enqueue a single path (called by webhook handler)

Files the exclude settings match (app/core/exclude.py) are passed over by
both, and remove_excluded_files() drops any record already held for one.
find_excluded_files() lists them, since a scan only counts them.

Delta scan logic
----------------
For each media file found on disk:
  1. Look up the existing MediaFile row by path.
  2. If row exists AND size + mtime match → skip (no ffprobe needed).
  3. Otherwise → run ffprobe, upsert the row, run the decision engine,
     and create a QueueItem + PlannedActions if anything needs doing.
"""
import json
import logging
import os
import time
from dataclasses import dataclass
from functools import partial
from itertools import takewhile
from pathlib import Path
from typing import NamedTuple
from app.core.arr_lookup import original_languages
from app.core.timeutil import utcnow

from sqlalchemy.orm import Session

from app.config import settings as app_settings
from app.core import hard_links
from app.core.decision import analyze_file
from app.core.exclude import ExcludeRules
from app.core.hard_links import must_hold, refresh_holds
from app.core.setting_refs import plain
from app.core.revert import positional_pairs
from app.core.revert_capture import repoint_created_file
from app.core.mkvtoolnix import (bcp47_languages, has_ordered_chapters, stored_as_in_avi,
                                 with_bcp47)
from app.core.probe import (
    UNTIMED_IN_AVI,
    UNTIMED_IN_WMV,
    ProbeError,
    extract_format_info,
    extract_tracks,
    has_reordered_frames,
    is_faststart_mp4,
    is_media_file,
    is_packed_divx,
    mp4_lost_tags,
    probe_file,
)
from app.core.profiles import (at_or_below, check_profiles, libraries_named, profile_name,
                               settings_for, settings_missed)
from app.core.unlabelled_tracks import unlabelled_bluray_tracks
from app.database.models import Ac3ForgeJob, AudioLanguageFlag, MediaFile, PlannedAction, PlexAnalyzeBacklog, QueueItem, RenamedSidecar, RevertPoint, SubtitleLanguageFlag, Track
from app.database.session import get_app_settings

logger = logging.getLogger(__name__)


# ── Stats ──────────────────────────────────────────────────────────────────────

@dataclass
class ScanStats:
    total:         int = 0
    new:           int = 0
    changed:       int = 0
    unchanged:     int = 0
    queued:        int = 0
    manual_review: int = 0
    skipped:       int = 0
    errors:        int = 0
    removed:       int = 0   # records removed: file gone from disk, or now excluded
    excluded:      int = 0   # files the exclude settings passed over this scan
    held:          int = 0   # not queued again: a job on it was refused and would be again (_held_back)
    cancelled:     bool = False   # True if the scan was stopped early by the user


# ── A probe made ahead of _process_file ───────────────────────────────────────

class Probed(NamedTuple):
    """
    A file's probe, with the size and mtime it had just before, and what
    else a decision reads from the disk (probe_ahead).
    """
    size:   int
    mtime:  float
    result: dict | ProbeError
    mp4_lost_tags: list[str] | None = None
    bcp47: dict[int, str] | None = None
    folder_entries: list[str] | None = None
    faststart: bool | None = None
    untimed_bframes: bool | None = None
    ordered_chapters: bool | None = None
    unlabelled: str = ""
    links: int | None = None


def probe_ahead(path: str) -> Probed | None:
    """
    Stat and probe a file for a _process_file call to come, so that call
    need not run ffprobe while its caller holds a write transaction open.
    SQLite lets one writer in at a time, so every other write in the app
    waits for as long as ffprobe takes. Its callers delete a row and flush
    before calling _process_file: apply_answers, whose comment has what
    was measured, and both retries in routes/queue.

    A probe that fails is kept as its error, and _process_file reports it as
    it would its own, without probing again. None when the file cannot be
    stat'ed: _process_file then stats it itself and reports that.

    The tags an MP4 would lose are found here too, for the same reason:
    finding them runs FFmpeg (probe.mp4_lost_tags). So are the tracks' BCP
    47 languages, which runs mkvmerge (mkvtoolnix.bcp47_languages), and what
    _process_file reads itself before its first write when nobody has
    written yet: the names beside the file, fast start, an AVI's or a
    WMV's B-frames, which runs FFmpeg or ffprobe too (a Matroska's as well,
    when it is stored as in an AVI), ordered chapters and the hard links.
    """
    try:
        st = os.stat(path)
    except OSError:
        return None
    try:
        result = probe_file(path, app_settings.FFPROBE_PATH)
    except ProbeError as exc:
        return Probed(st.st_size, st.st_mtime, exc)
    container = extract_format_info(result).get("container", "")
    return Probed(st.st_size, st.st_mtime, result, mp4_lost_tags(result, path=path),
                  bcp47_languages(path, result), _folder_entries(path),
                  is_faststart_mp4(path) if container == "mp4" else None,
                  untimed_bframes_for(path, container, extract_tracks(result)),
                  ordered_chapters_for(path, container),
                  unlabelled_tracks_for(path, container),
                  hard_links.link_count(path))


def _as_json(tags: list[str] | None) -> str | None:
    """MediaFile.mp4_lost_tags as stored: a JSON list, or null for unknown."""
    return None if tags is None else json.dumps(tags)


# ── Public API ─────────────────────────────────────────────────────────────────

def _walk_media_dirs(scan_path: str, seen: dict | None = None):
    """
    os.walk with followlinks=True, plus a cycle guard.

    followlinks stays on deliberately: Unraid and similar setups routinely
    point a library path at a symlinked share, and turning it off would make
    those libraries scan as empty. But os.walk offers no protection with it
    enabled — a symlink pointing at any ancestor produces an infinite descent
    and the scan never terminates. Nothing else catches that: the per-job
    timeout does not apply (a scan is not a job), and the cancel flag is only
    read once per directory yielded, so the loop keeps yielding forever while
    re-processing the same files.

    Tracking (st_dev, st_ino) also fixes a quieter problem that existed with no
    cycle at all: two symlinks resolving to the same directory made every file
    beneath it counted twice in the progress total and processed twice.

    `seen` carries those from one library path to the next, each with the path
    it was walked as and then every other that led to it. Pass one dict for
    every path in a walk and a folder is walked once however many paths reach
    it: a library path inside another, or a symlink from one library into
    another. With one per path, a scan probed and counted those files twice,
    and a file reached through two paths was recorded and queued under both.
    Omitted, the guard covers the one path only.

    Hidden-directory pruning lives here too, so both walk sites share one
    definition instead of repeating the filter.
    """
    if seen is None:
        seen = {}
    key = _folder_id(scan_path)
    if key is None:
        return
    if key in seen:
        seen[key].append(scan_path)
        return
    seen[key] = [scan_path]

    for root, dirs, files in os.walk(scan_path, followlinks=True):
        keep = []
        for d in dirs:
            if d.startswith("."):
                continue
            child = os.path.join(root, d)
            key = _folder_id(child)
            if key is None:
                continue                      # broken symlink, or vanished mid-scan
            if key in seen:
                # A symlink back to an ancestor would make this walk never
                # finish; a folder another library path has already covered
                # would be scanned twice. Both arrive here.
                seen[key].append(child)
                continue
            seen[key] = [child]
            keep.append(d)
        dirs[:] = keep
        yield root, dirs, files


def _folder_id(path) -> tuple[int, int] | None:
    """What a folder keeps under every name it has, be it by a symlink or a
    second mount. None if it is not there."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_dev, st.st_ino


def _say_passed_over(cfg: dict, seen: dict) -> None:
    """
    Log each folder that a walk came to again under another name, from the
    `seen` it leaves. A scan walks as its count does, so this can come before
    any file is processed.

    Nothing for a folder it came to again under the same name. That is a
    library inside another, and its files are on record in it whichever comes
    first. A warning only when files go by other settings for their name.
    """
    for walked_as, *again in seen.values():
        for folder in sorted({os.path.normpath(path) for path in again}
                             - {os.path.normpath(walked_as)}):
            missed = settings_missed(cfg, folder, walked_as)
            if missed:
                logger.warning("%s", missed)
            else:
                logger.info("Skipping %s: this scan walks it as %s", folder, walked_as)


def _recorded_dirs(db: Session, libraries: list[str], scan_path: str, seen: dict):
    """
    Like _walk_media_dirs, but only the folders under scan_path with files on
    record, and those files. For a re-check of some libraries.

    A folder is left out when it is on record under a second name, and is really
    in a library that comes earlier in the list. A scan passes over the second
    name, and has the files on record in their own library. What is on record
    under the other came with an import, or from before that library was listed
    first. Deciding it again queued the files of one library by the settings of
    another, and removed the Japanese audio that its profile keeps.
    """
    listed = {library: _folder_id(library) for library in libraries}
    folders: dict[str, list[str]] = {}
    for path, in db.query(MediaFile.path):
        if at_or_below(path, scan_path):
            folders.setdefault(os.path.dirname(path), []).append(os.path.basename(path))
    for folder, names in folders.items():
        if folder in seen or _is_in_an_earlier_library(folder, listed):
            continue
        seen[folder] = [folder]
        yield folder, [], [name for name in names if os.path.exists(os.path.join(folder, name))]


def _is_in_an_earlier_library(folder: str, listed: dict) -> bool:
    """Whether a folder is really in a library that comes before the one its path
    is in. `listed` has each library path, in order, with its _folder_id."""
    earlier = {listed[library] for library in
               takewhile(lambda library: not at_or_below(folder, library), listed)}
    real = Path(folder).resolve()
    return any(_folder_id(above) in earlier for above in (real, *real.parents))


def scan_library(
    db:          Session,
    paths:       list[str],
    force_probe: bool = False,
    progress_callback=None,   # optional: callable(scanned: int, total: int)
    cancel_check=None,        # optional: callable() -> bool, checked per-file; True = stop
    recheck:     bool = False,
    stats:       ScanStats | None = None,
    recorded_only: bool = False,
) -> ScanStats:
    """
    Walk every path and process each media file.

    Parameters
    ----------
    force_probe : bool
        True  → run ffprobe on every file regardless of mtime/size (initial scan).
        False → only ffprobe files that changed since last scan (delta scan).
    recheck : bool
        True → a delta scan that also decides unchanged files again, from
        their stored tracks, so a settings change reaches them (see
        _process_file). Ignored when force_probe is set, which probes all.
    progress_callback : callable | None
        Called after each file is processed with (scanned, total) ints.
        Used by the scan API route to broadcast WebSocket progress updates.
    cancel_check : callable | None
        Called after each file, same checkpoint as progress_callback. If it
        returns truthy, the scan stops cleanly after the current file —
        whatever's already been processed stays committed exactly as-is,
        since _process_file() commits per-file already; nothing about
        cancelling mid-scan can leave a partial or corrupt state. Sets
        ScanStats.cancelled so the caller can distinguish an early stop
        from a normal, complete finish.
    stats : ScanStats | None
        Counted into as the walk goes, and returned. The scan route passes
        its own so progress_callback can read the counts so far; otherwise a
        new one.

    recorded_only : bool
        True → go through the files on record under `paths`, and not through
        the folders. For a re-check of some libraries (the scan route). A new
        file is left to the next scan, because only a walk of every library
        shows that a file is new: another library can lead to it through a
        symlink, and have it on record under that name. A re-check that walked
        one library recorded such a file again, and queued a second job for it.

    Raises ProfilesUnreadable before it walks anything when the saved profiles
    cannot be read, rather than once for every file. The route and the
    scheduler ask before they start one.
    """
    stats    = stats if stats is not None else ScanStats()
    app_cfg  = get_app_settings(db)
    check_profiles(app_cfg)
    dry_run  = app_cfg.get("dry_run_mode", False)
    scan_label = "full" if force_probe else ("re-check" if recheck else "delta")
    rules    = ExcludeRules.from_settings(app_cfg, paths)

    # The original-language lookup. Only for a re-check or a full rescan,
    # the two scans that decide files already seen: a routine scan sees new
    # and changed files, which an import's webhook has usually told about
    # already, and asking each service for its whole library on every
    # scheduled scan was the cost chosen against. One request per enabled
    # service per scan, before the walk, and none without the integration
    # (original_languages asks only enabled services).
    #
    # Whatever Original Language Audio says. It used to ask only while that
    # setting was on, which left the original language unknown for files
    # already in a library otherwise. analyze_file reads it only under Keep
    # both and Keep original only, so a value stored while that setting is
    # off changes no decision.
    original_language_for = None
    if force_probe or recheck:
        original_language_for = original_languages(app_cfg)

    logger.info("Starting %s scan of %d path(s)%s%s", scan_label, len(paths),
                ", files on record only" if recorded_only else "",
                libraries_named(app_cfg, paths))

    walk = (partial(_recorded_dirs, db, app_cfg.get("scan_paths") or []) if recorded_only
            else _walk_media_dirs)

    # Pre-count total media files across all paths so the progress callback
    # can report X/Y.  This is a fast directory listing pass (no I/O per file),
    # or with recorded_only one look at each file on record.
    total_files = 0
    counted: dict = {}
    for scan_path in paths:
        if not os.path.isdir(scan_path):
            continue
        for _root, _dirs, files in walk(scan_path, counted):
            total_files += sum(
                1 for f in files
                if is_media_file(f) and not rules.excludes(os.path.join(_root, f))
            )
    _say_passed_over(app_cfg, counted)

    scanned   = 0
    cancelled = False
    walked: dict = {}
    for scan_path in paths:
        if cancelled:
            break
        if not os.path.isdir(scan_path):
            logger.warning("Scan path not found or not a directory: %s", scan_path)
            continue

        for root, _dirs, files in walk(scan_path, walked):
            if cancelled:
                break

            for filename in files:
                if cancelled:
                    break
                if not is_media_file(filename):
                    continue

                full_path = os.path.join(root, filename)
                why = rules.reason(full_path)
                if why:
                    stats.excluded += 1
                    logger.debug("Excluded (%s): %s", plain(why), full_path)
                    continue

                stats.total += 1
                scanned += 1

                try:
                    _process_file(db, full_path, app_cfg, force_probe, dry_run, stats,
                                  recheck=recheck, from_scan=True,
                                  original_language=(original_language_for(full_path)
                                                     if original_language_for else None))
                except Exception:
                    logger.exception("Unexpected error processing %s", full_path)
                    stats.errors += 1
                    # Every other caller of _process_file rolls back here, and
                    # this one has more reason to: the session is shared by
                    # the whole walk. A failed flush or commit leaves it
                    # refusing all further work, so one UNIQUE clash (a
                    # webhook recording the same new file while this one was
                    # probing it) failed every file after it and then the
                    # cleanup pass, and the scan reported failure with 0
                    # files. Any other error leaves this file's record in
                    # the session but not committed, and the next file's
                    # commit saved it with the real size and mtime, so the
                    # next delta scan called the file unchanged and never
                    # tried it again; the last file walked was retried, as
                    # nothing committed after it. Discarded, the file is
                    # tried by every scan until it succeeds.
                    db.rollback()

                if progress_callback:
                    progress_callback(scanned, total_files)

                if cancel_check and cancel_check():
                    cancelled = True
                    logger.info(
                        "Scan cancelled by user after %d/%d files",
                        scanned, total_files,
                    )

                # Yield to Python's thread scheduler so HTTP handler threads
                # (sync route handlers) can run between files.  Without this
                # the scanner thread can hold the GIL or block on I/O for
                # long stretches, starving other threads.
                time.sleep(0)

    stats.cancelled = cancelled

    # ── Cleanup pass ───────────────────────────────────────────────────────
    # After the directory walk, remove DB rows for files that no longer exist
    # on disk — but only if the setting is enabled (default: True), and only
    # if the scan actually completed. Skipped on cancellation: not because
    # it would be incorrect to run (it checks each file's real existence on
    # disk directly, independent of how far the scan itself got), but
    # because the user explicitly asked to stop, and running one more
    # library-wide pass right after that doesn't honor that request fully.
    if not cancelled and app_cfg.get("auto_cleanup_on_scan", True):
        stats.removed = cleanup_deleted_files(db, [p for p in paths if os.path.isdir(p)])

    # Not gated on auto_cleanup_on_scan. That setting is there for a share
    # that is not mounted, where a missing file proves nothing; an excluded
    # file is one the user asked Remuxarr to leave alone, wherever it is.
    if not cancelled:
        stats.removed += remove_excluded_files(
            db, [p for p in paths if os.path.isdir(p)], rules)

    logger.info(
        "Scan %s — total=%d new=%d changed=%d unchanged=%d "
        "queued=%d review=%d skipped=%d errors=%d removed=%d excluded=%d held=%d",
        "cancelled by user" if cancelled else "done",
        stats.total, stats.new, stats.changed, stats.unchanged,
        stats.queued, stats.manual_review, stats.skipped, stats.errors,
        stats.removed, stats.excluded, stats.held,
    )

    # A file waiting in the queue is one the walk above reads as unchanged:
    # a download deleted beside it leaves its size and date as they were.
    # With the settings as they are now: the worker acts on Hold Hard-Linked
    # Files as soon as it changes, and the ones this scan began with put back
    # what had been released.
    refresh_holds(db, get_app_settings(db))
    return stats


def queue_single_file(
    db: Session,
    path: str,
    sonarr_series_id: int | None = None,
    radarr_movie_id:  int | None = None,
    original_language: str | None = None,
) -> QueueItem | None:
    """
    Probe and (re-)queue a single file immediately.
    Used by the webhook handler after debounce expires.
    Returns the new QueueItem or None if the file was skipped.

    original_language is the webhook's, stored on the file's record
    (MediaFile.original_language).

    A file the exclude settings match is not probed or queued. A record
    already held for it is left to the next scan's remove_excluded_files.
    """
    app_cfg = get_app_settings(db)
    why = ExcludeRules.from_settings(app_cfg).reason(path)
    if why:
        logger.info("Not queuing %s: excluded (%s)", path, plain(why))
        return None
    dry_run = app_cfg.get("dry_run_mode", False)
    stats   = ScanStats()

    _process_file(
        db, path, app_cfg,
        force_probe=True, dry_run=dry_run, stats=stats,
        sonarr_series_id=sonarr_series_id,
        radarr_movie_id=radarr_movie_id,
        original_language=original_language,
    )

    media = db.query(MediaFile).filter(MediaFile.path == path).first()
    if not media:
        return None

    return (
        db.query(QueueItem)
        .filter(
            QueueItem.file_id == media.id,
            QueueItem.status.in_(["pending", "manual_review"]),
        )
        .order_by(QueueItem.created_at.desc())
        .first()
    )


def _delete_media_file_and_related(db: Session, media: MediaFile) -> None:
    """
    Fully remove a MediaFile row and every row across the codebase that
    references it — does NOT commit; the caller controls the transaction.

    tracks and queue_items (and queue_items' own planned_actions) DO
    cascade correctly via SQLAlchemy's own cascade="all, delete-orphan"
    on those specific relationships. Ac3ForgeJob, PlexAnalyzeBacklog,
    AudioLanguageFlag, and SubtitleLanguageFlag do NOT have that
    configured, and their ondelete="CASCADE" foreign keys are not
    actually enforced either — SQLite only respects that when PRAGMA
    foreign_keys=ON is set per-connection, which this project does not
    do. Deleting all four explicitly here, rather than assuming cascade
    behavior that doesn't actually apply to them, is what prevents them
    from being silently orphaned — confirmed this was a real,
    pre-existing gap for PlexAnalyzeBacklog and AudioLanguageFlag
    specifically: this function was written before either table existed
    and was never updated when they were added. SubtitleLanguageFlag was
    added directly alongside this comment specifically to avoid
    repeating that exact mistake a third time.

    RevertPoint is the fifth, and the deliberate exception: it is
    DETACHED rather than deleted, and its sidecar is kept. See the
    comment at that code for why, and test_media_file_deletion.py for
    how the exemption is kept honest.
    """
    db.query(PlannedAction).filter(
        PlannedAction.queue_item_id.in_(
            db.query(QueueItem.id).filter(QueueItem.file_id == media.id)
        )
    ).delete(synchronize_session=False)
    db.query(QueueItem).filter(
        QueueItem.file_id == media.id
    ).delete(synchronize_session=False)
    db.query(Ac3ForgeJob).filter(
        Ac3ForgeJob.file_id == media.id
    ).delete(synchronize_session=False)
    db.query(PlexAnalyzeBacklog).filter(
        PlexAnalyzeBacklog.file_id == media.id
    ).delete(synchronize_session=False)
    db.query(AudioLanguageFlag).filter(
        AudioLanguageFlag.file_id == media.id
    ).delete(synchronize_session=False)
    db.query(SubtitleLanguageFlag).filter(
        SubtitleLanguageFlag.file_id == media.id
    ).delete(synchronize_session=False)
    # A rename waiting to be put back goes with its file: the subtitle
    # keeps the name it has, which is safe whatever scans next.
    db.query(RenamedSidecar).filter(
        RenamedSidecar.file_id == media.id
    ).delete(synchronize_session=False)
    # RevertPoint is the one referencing table NOT cleared here. It is
    # detached instead: file_id goes NULL, the sidecar stays on the recycle
    # volume, and the point survives its file.
    #
    # This function runs for any file whose path is gone from disk, and it
    # cannot tell a deletion from a RENAME. Sonarr changing a naming scheme
    # moves an entire library in one pass, and every one of those files
    # still exists — deleting their stored tracks would throw away the
    # recycle bin for a library that was never deleted. A detached point
    # can be matched back to its file by hand; a deleted one is gone.
    #
    # This is not a leak. Detached points still age out and still count
    # against the size cap, so the volume stays bounded either way. What
    # changes is that the bound is retention rather than a rename.
    detached = (
        db.query(RevertPoint)
        .filter(RevertPoint.file_id == media.id)
        .all()
    )
    for rp in detached:
        # SQLAlchemy would clear file_id on its own here — deleting a
        # parent nullifies the FK on loaded children by default, verified
        # directly. It is written out anyway, because that default is a
        # relationship-configuration detail: adding cascade="all,
        # delete-orphan" to the backref would silently turn this back into
        # a delete. The explicit assignment makes what happens to these
        # rows a property of this function rather than of the model.
        rp.file_id = None
        rp.detached_at = utcnow()
    db.query(Track).filter(
        Track.file_id == media.id
    ).delete(synchronize_session=False)
    db.delete(media)


def _clear_stale_status_records(
    db: Session,
    file_id: int,
    statuses: tuple[str, ...],
    *,
    keep_id: int | None = None,
) -> None:
    """
    Delete any existing QueueItem(s) for this file matching the given
    as-of-this-scan statuses — call this right before creating a
    genuinely new record with a DIFFERENT status for the same file, or
    before moving an existing one to that status.

    keep_id is a row that is never deleted: the one being moved, when it
    currently holds one of the statuses being cleared. A review answer moves
    its own manual_review row (queue._apply_decision_to_item).

    "skipped" and "manual_review" share the same defining trait: each
    one's entire meaning is "as of THIS scan, here's the situation,"
    not a genuine historical event — that meaning becomes actively
    false, not just stale, the moment a LATER scan decides differently
    for the same file (e.g. after a settings change, or — for
    manual_review specifically — the underlying condition resolving
    itself via a full rescan or webhook re-trigger rather than the
    dedicated Approve/Resolve endpoints, which is the one path that
    already updates things correctly). Without this, the old record
    just sits there forever alongside the new, genuine one, so the same
    file ends up visibly listed under two tabs in the History panel at
    once.

    This function originally only ever cleared "skipped" records;
    manual_review has the exact same character and needs the same
    treatment.

    The rows' PlannedActions go first, by hand. A bulk delete bypasses the
    ORM cascade, and SQLite's foreign_keys PRAGMA is off, so the schema's
    ondelete=CASCADE does nothing either. Skipped and review rows do carry
    actions: the worker's pickup moves a pending job to either status
    without removing its plan. Left behind, the actions were picked up by
    the next queue item SQLite gave the same id, which is the one this scan
    creates next whenever the deleted row was the newest, and showed in its
    plan beside its own.

    Deliberately does NOT apply to completed/failed/cancelled/dry_run —
    those represent real, historical events that actually happened and
    should stay in history regardless of the file's current state; only
    "skipped" and "manual_review" can have their entire claim become
    false out from under them like this.
    """
    which = [QueueItem.file_id == file_id, QueueItem.status.in_(statuses)]
    if keep_id is not None:
        which.append(QueueItem.id != keep_id)
    stale = db.query(QueueItem.id).filter(*which)
    db.query(PlannedAction).filter(
        PlannedAction.queue_item_id.in_(stale)
    ).delete(synchronize_session=False)
    db.query(QueueItem).filter(*which).delete(synchronize_session=False)


def _standing_encoding_review(db: Session, file_id: int, track_list: list[dict],
                              decision) -> QueueItem | None:
    """
    The file's unanswered subtitle-encoding review, if a new decision must
    leave it as it is; otherwise None, and the decision applies as usual.

    worker._flag_subtitle_encoding_review raises this review after an
    extraction fails on text that is not UTF-8. The decision engine knows
    nothing of the failure, so it plans the same extraction whenever it
    decides the file again. Once the review is answered, Keep or Remove is
    stored per track and the engine extracts neither, so only the
    unanswered review needs this.

    It stands while both hold:

      • the tracks it asks about are still in the file: the same stream
        number, codec and language. Otherwise the file has changed and the
        question is about tracks it no longer has; if the new file fails
        the same way, the worker asks again.
      • the decision would meet the failure again: it extracts one of those
        tracks, or it is a review of its own, which would replace the
        question and, once answered, extract the track. That review comes
        when this one is answered, since answering decides the file again.

    A decision that no longer extracts the tracks (extraction turned off,
    or the language taken off the keep list) has nothing left to protect
    the question from, and replaces it.
    """
    item = (db.query(QueueItem)
              .filter(QueueItem.file_id == file_id,
                      QueueItem.status == "manual_review",
                      QueueItem.review_reason == "subtitle_encoding")
              .first())
    if item is None:
        return None
    try:
        flagged = json.loads(item.review_subtitles or "[]")
    except (TypeError, ValueError):
        return None
    if not isinstance(flagged, list) or not flagged:
        return None

    subtitles = {t["stream_index"]: t for t in track_list
                 if t.get("track_type") == "subtitle"}
    failed: set[int] = set()
    for entry in flagged:
        if not isinstance(entry, dict):
            return None
        track = subtitles.get(entry.get("stream_index"))
        if track is None:
            return None
        if (track.get("codec") or "").lower() != (entry.get("codec") or "").lower():
            return None
        if (track.get("language") or "und") != (entry.get("language") or "und"):
            return None
        failed.add(entry["stream_index"])

    if decision.is_manual_review:
        return item
    if any(a.action_type == "extract_subtitle" and a.stream_index in failed
           for a in decision.actions):
        return item
    return None


def _supersede_stale_pending_items(db: Session, file_id: int) -> None:
    """
    Delete any PENDING QueueItem(s) for this file — called from the
    manual-review and skip branches of _process_file right before each
    records its state.

    The skip branch needs it for the same reason as the one below, with a
    skipped row in place of the review: a queued MKV-to-MP4 conversion, then
    Prefer MP4 turned off and a Re-check, left the job pending beside the
    skip, and its pickup added a second skipped row.

    Why this exists: a file could hold a pending item AND a
    manual_review item simultaneously. Sequence: a scan queues the file
    (pending, with PlannedActions computed under the then-current
    settings) → conditions change (a settings edit) → a
    later scan's decision is manual-review, which created its review
    item WITHOUT touching the pending one. The worker would then still
    claim the stale pending item, recompute the decision at pickup, and
    — via _load_job_data's manual-review transition — convert IT to
    manual_review as well: a wasted claim cycle ending in a duplicate
    review row for the same file. The pending item's plan is exactly the
    kind of "as of that scan" claim _clear_stale_status_records deals in;
    it just additionally carries children and a claim race, handled
    below.

    NOT routed through _clear_stale_status_records for two load-bearing
    reasons:

    1. Cascade safety — a bulk delete bypasses ORM relationship
       cascades, and this codebase does not enable SQLite's foreign_keys
       PRAGMA, so the schema-level ondelete=CASCADE is inert too. Both
       functions delete the children by hand for that reason; this one
       has to tie that to the guarded delete below, which the helper's
       unguarded one does not need.

    2. Claim race — the worker can claim a pending item (flipping it to
       "processing") between this function's SELECT and its DELETE.
       Each parent delete is therefore GUARDED on status still being
       "pending" and children are only removed when the guarded delete
       actually deleted the row (parent first, then children — safe
       within one transaction precisely because FK enforcement is off).
       If the guard misses, the worker owns the item and its pickup
       transition handles it; that razor-thin window can still produce
       a duplicate review row, but a claimed job's rows must never be
       deleted out from under the worker mid-run.

    "processing" items are never touched for the same reason.
    """
    stale_ids = [
        row[0] for row in
        db.query(QueueItem.id).filter(
            QueueItem.file_id == file_id,
            QueueItem.status  == "pending",
        ).all()
    ]
    for qid in stale_ids:
        deleted = (
            db.query(QueueItem)
            .filter(QueueItem.id == qid, QueueItem.status == "pending")
            .delete(synchronize_session=False)
        )
        if deleted:
            db.query(PlannedAction).filter(
                PlannedAction.queue_item_id == qid
            ).delete(synchronize_session=False)


def _upsert_language_flags(db: Session, media_file: MediaFile, decision) -> None:
    """
    Upsert or clear AudioLanguageFlag/SubtitleLanguageFlag for this file
    based on a freshly-computed decision's audio_language_mismatch,
    undefined_audio_flags and subtitle_language_mismatches fields.

    This was originally inline within _process_file, called only during
    a scan. Extracted into a shared helper specifically so worker.py can
    also call it right after computing its own fresh decision at
    job-pickup time (_load_job_data) — without that, a file whose
    manual-review cause gets answered on the Review page (rather than being
    re-discovered by a normal scan) would compute the correct
    audio_language_mismatch/subtitle_language_mismatch the whole time,
    at every single point along the way (approval, worker pickup), but
    never actually persist it to either flag table until some LATER,
    separate scan happened to re-evaluate the file from scratch —
    reported directly: files approved from manual review, whose jobs
    succeeded and correctly logged the "audio language tag is likely
    wrong" warning, didn't show up in Audio Language Review until an
    entirely separate full scan ran afterward.

    A kind of flag the user has confirmed correct on this file stays off
    it, and this never blocks processing either way — it is purely
    bookkeeping for the Audio/Subtitle Language Review sections.
    """
    # Audio flags are per TRACK: the table is unique on (file_id,
    # stream_index). Each wanted flag updates its track's row or adds one,
    # and every other row for the file is stale and removed.
    #
    # Updated in place rather than deleted and re-added, because the review
    # page selects rows by id: a scan landing while a user is choosing would
    # otherwise replace the ids they had selected. The origin is updated with
    # the rest, since a track can move between them: a tagged track flagged
    # as a mismatch becomes an undefined flag if the file comes back with
    # that track untagged.
    #
    # Each origin is suppressed by its own switch only (AudioLanguageFlag.
    # origin). audio_language_ignored silences mismatch flags here. The
    # undefined-audio acknowledgement is applied by the engine, which
    # already leaves those flags out, so a file confirmed correct on a
    # mismatch is still asked about its undefined tracks.
    existing_audio_flags = {
        flag.stream_index: flag
        for flag in db.query(AudioLanguageFlag)
                      .filter(AudioLanguageFlag.file_id == media_file.id)
                      .all()
    }
    wanted_audio = []
    if decision.audio_language_mismatch:
        wanted_audio.append({**decision.audio_language_mismatch,
                             "origin": "mismatch"})
    wanted_audio += [
        {"stream_index": f["stream_index"], "language": "und",
         "origin": f["origin"]}
        for f in decision.undefined_audio_flags
    ]
    if media_file.audio_language_ignored:
        wanted_audio = [w for w in wanted_audio if w["origin"] != "mismatch"]

    for wanted in wanted_audio:
        flag = existing_audio_flags.pop(wanted["stream_index"], None)
        if flag:
            flag.detected_language = wanted["language"]
            flag.origin            = wanted["origin"]
        else:
            db.add(AudioLanguageFlag(
                file_id=media_file.id,
                stream_index=wanted["stream_index"],
                detected_language=wanted["language"],
                origin=wanted["origin"],
            ))
    # No longer flagged, or silenced by its switch.
    for flag in existing_audio_flags.values():
        db.delete(flag)

    # Subtitles are handled per TRACK as well. A file can have several
    # undefined subtitles, each extracted to its own .srt carrying the
    # language in its filename, so each needs its own answer.
    existing_sub_flags = {
        flag.stream_index: flag
        for flag in db.query(SubtitleLanguageFlag)
                      .filter(SubtitleLanguageFlag.file_id == media_file.id)
                      .all()
    }
    mismatches = (
        [] if media_file.subtitle_language_ignored
        else decision.subtitle_language_mismatches
    )

    for mismatch in mismatches:
        stream_index = mismatch["stream_index"]
        flag = existing_sub_flags.pop(stream_index, None)
        if flag:
            flag.detected_language = mismatch["language"]
            # Only overwritten when this scan actually knows a path.
            # Re-scanning a file whose subtitle has already been extracted
            # produces no extract action for it — the track is no longer
            # in the mux — so a plain assignment would blank the one
            # record of where the sidecar went.
            if mismatch.get("extracted_path"):
                flag.extracted_path = mismatch["extracted_path"]
        else:
            db.add(SubtitleLanguageFlag(
                file_id=media_file.id,
                stream_index=stream_index,
                detected_language=mismatch["language"],
                extracted_path=mismatch.get("extracted_path"),
            ))

    # Whatever is left in the map was flagged before and is not any more —
    # except when its subtitle was extracted and the .srt is still there.
    #
    # That exception is what makes the question survive the job that
    # raises it. Extraction removes the track from the mux, so any later
    # analysis of the OUTPUT (a scan, or the next job's pickup) sees no
    # subtitle tracks, reports no mismatches, and used to delete every row
    # — the review page emptied itself, and three files named "und" were
    # left with nothing offering to correct them. This comment once said
    # _finish_job re-analysed the output; it never has. It moves the rows
    # instead (rekey_language_flags), and an extracted track's row gets a
    # negative stream_index, so it never matches a mismatch above and
    # always arrives here.
    #
    # "No such track any more" does not mean "no longer a problem" here.
    # It means the tag can no longer be fixed in the file and only the
    # filename is still correctable, which is exactly when the question
    # matters most. The row goes when it is answered (apply deletes it),
    # when the file is ignored, or when the sidecar itself is gone.
    for flag in existing_sub_flags.values():
        if (not media_file.subtitle_language_ignored
                and flag.extracted_path
                and os.path.exists(flag.extracted_path)):
            continue
        db.delete(flag)


def _file_records(db: Session) -> list:
    """Every file's id, path, size and date as they are now, for the two
    passes below to work through."""
    return db.query(MediaFile.id, MediaFile.path, MediaFile.size, MediaFile.mtime).all()


def _lock_if_unchanged(db: Session, seen) -> bool:
    """
    Take SQLite's write lock, held until the next commit or rollback, and say
    whether a file's record still has the path, size and date it has in `seen`
    (its MediaFile as this session read it, or a row of _file_records).

    A job, a revert and an import each change one of the three, so False means
    that what was read from the disk may describe another file by now. An
    answer changes none of them.
    """
    # An update that changes nothing, for its two effects.
    return bool(
        db.query(MediaFile)
        .filter(MediaFile.id == seen.id, MediaFile.path == seen.path,
                MediaFile.size == seen.size, MediaFile.mtime == seen.mtime)
        .update({MediaFile.path: seen.path}, synchronize_session=False)
    )


def _remove_record(db: Session, seen) -> bool:
    """
    Remove one file's record and commit. Returns False, leaving it as it is,
    if it has changed since `seen` (a row of _file_records) was read, or its
    job is running.

    One commit for each record, because both passes read the disk about the
    next one, and the first delete takes SQLite's write lock until a commit.
    With one commit for the whole pass, a single file gone and a disk slow to
    answer for another made saving a setting fail after 30 s, and 5,667 files
    gone out of 17,000 kept the lock for over 40 s on a disk that answers. A
    pass that is cut short leaves the rest to the next one.

    So nothing is locked while the disk is read, and what was read can be out
    of date by the time it is acted on. A job that changes the container
    renames its file and updates this row, and an import can put another file
    at the same path; removing the record then takes a live file's history
    with it and leaves its revert point unmatched. Both show in the row, and
    are looked for once the lock is held, when neither can happen any more.
    """
    unchanged = _lock_if_unchanged(db, seen)
    # Deleting mid-job would cause confusing errors in the worker. The job
    # fails naturally when its file is missing.
    processing = (
        db.query(QueueItem)
        .filter(QueueItem.file_id == seen.id, QueueItem.status == "processing")
        .first()
    )
    if not unchanged or processing:
        logger.debug("Leaving the record of %s: %s", seen.path,
                     f"job {processing.id} is still processing" if processing
                     else "it has changed since the disk was read")
        db.rollback()   # lets go of the lock
        return False

    _delete_media_file_and_related(db, db.get(MediaFile, seen.id))
    db.commit()
    return True


def remove_excluded_files(db: Session, scan_paths: list[str], rules: ExcludeRules) -> int:
    """
    Remove the records of files the exclude settings now match.

    Done the way cleanup_deleted_files removes a file that has left the
    disk: through _remove_record, so a waiting job and any review go with
    the record and a revert point is detached rather than deleted. A file
    whose job is running is left until a later scan, for the same reason
    cleanup leaves one. The files themselves are not touched. Scoped to
    scan_paths, as cleanup is.

    Returns the number of records removed.
    """
    if not scan_paths:
        return 0
    prefixes = tuple(p if p.endswith(os.sep) else p + os.sep for p in scan_paths)

    removed = 0
    for seen in _file_records(db):
        # The extras rule looks at the folders around the file.
        if not seen.path.startswith(prefixes) or not rules.excludes(seen.path):
            continue
        if _remove_record(db, seen):
            logger.info("Exclude: removed %s from the database", seen.path)
            removed += 1

    if removed:
        logger.info("Exclude: removed %d excluded file(s) from the database", removed)
    return removed


def find_excluded_files(scan_paths: list[str], rules: ExcludeRules) -> list[tuple[str, str]]:
    """
    Every media file under scan_paths that the exclude settings pass over,
    with the reason, sorted by path.

    A scan only counts these: nothing about an excluded file is stored, so
    this walks the libraries again rather than reading a record. That makes
    it an answer about the settings as they are now, which is what someone
    editing a pattern needs, and it can differ from the count the last scan
    reported if the settings have changed since.

    The walk and the test are the ones scan_library makes, so a file is
    listed here exactly when a scan would pass over it, and once, however
    many library paths reach it.
    """
    found: list[tuple[str, str]] = []
    walked: dict = {}
    for scan_path in scan_paths:
        for root, _dirs, files in _walk_media_dirs(scan_path, walked):
            for filename in files:
                if not is_media_file(filename):
                    continue
                full_path = os.path.join(root, filename)
                why = rules.reason(full_path)
                if why:
                    found.append((full_path, why))
    return sorted(found)


def cleanup_deleted_files(db: Session, scan_paths: list[str]) -> int:
    """
    Remove MediaFile rows (and all related rows) for files that no longer
    exist on disk, within the given scan_paths directories.

    Scoped to scan_paths to prevent accidentally touching files outside the
    configured library.  Files with a currently-processing QueueItem are
    skipped — the running job will fail naturally when it tries to open the
    missing file, which produces a cleaner error than deleting mid-job.

    A missing file is also kept when the nearest folder still on disk above
    it is empty: see _deletion_is_shown for why that proves nothing.

    Returns the number of MediaFile rows removed.
    """
    if not scan_paths:
        return 0

    # Normalise prefixes to end with os.sep so "/media/tv2" never matches
    # paths that merely start with "/media/tv" (without the separator).
    prefixes = tuple(
        p if p.endswith(os.sep) else p + os.sep
        for p in scan_paths
    )

    # Python-level prefix check is fine here — the full table easily fits
    # in memory for any realistic media library.
    candidates = [seen for seen in _file_records(db) if seen.path.startswith(prefixes)]

    removed = 0
    listed: dict[str, bool] = {}
    kept_in: dict[str, int] = {}
    for seen in candidates:
        if os.path.exists(seen.path):
            continue   # still on disk — leave it alone

        root = next(p for p in prefixes if seen.path.startswith(p))
        shown, folder = _deletion_is_shown(seen.path, root, listed)
        if not shown:
            kept_in[folder] = kept_in.get(folder, 0) + 1
            continue

        if _remove_record(db, seen):
            logger.info("Cleanup: removed deleted file from DB — %s", seen.path)
            removed += 1

    for folder, count in kept_in.items():
        logger.warning(
            "Cleanup: kept %d missing file(s) under %s: the folder is empty or "
            "cannot be read, which is also what an unmounted share looks like. "
            "If it is a share, check that it is mounted.", count, folder,
        )

    if removed:
        logger.info("Cleanup: removed %d deleted file(s) from database", removed)

    return removed


def _deletion_is_shown(path: str, root: str, listed: dict[str, bool]) -> tuple[bool, str]:
    """
    Whether the disk shows that the missing file at `path` was deleted,
    rather than out of reach. Returns (shown, the folder that decided it).

    An unmounted share is still there as an empty folder: the mount point
    stays, only what was mounted on it goes. The scan path can be that
    mount point, or a folder below it can be (a scan path of /media holding
    /media/tv and /media/movies as two shares). Either way every file under
    it is missing, and removing their records threw away the user's answers,
    ignores and history, and the forge jobs, so a forged file was offered
    for forging again after the share came back.

    So the decision is made by the nearest folder that still exists on the
    way from the file up to `root` (its scan path, with a trailing
    separator). Anything in it means the disk is there and the file is not:
    a deleted episode beside others, a deleted show beside other shows. An
    empty folder, or one that cannot be listed, could be a share that is not
    mounted, and the record is kept. The cost is a record that stays when the
    last file in a folder is deleted and the empty folder left behind, until
    the folder goes or something new appears in it.

    The walk never goes above `root`. A scan path that is not there at all
    (Run Cleanup Now hands over every configured path, mounted or not)
    stops at the scan path itself, which cannot be listed, so its records
    are kept too.

    `listed` caches each folder's answer for one cleanup pass.
    """
    root = root.rstrip(os.sep)
    folder = os.path.dirname(path)
    while not os.path.isdir(folder) and len(folder) > len(root):
        folder = os.path.dirname(folder)
    if folder not in listed:
        try:
            listed[folder] = bool(os.listdir(folder))
        except OSError:
            listed[folder] = False
    return listed[folder], folder


def find_orphaned_media_files(db: Session, scan_paths: list[str]) -> list[MediaFile]:
    """
    Return every MediaFile row whose path does NOT fall under any
    currently-configured scan path.

    This is the inverse of cleanup_deleted_files' own scoping: that
    function is deliberately scoped to ONLY ever touch files inside
    scan_paths, to avoid accidentally reaching outside the configured
    library. That safety property has a real consequence, though — if a
    scan path is ever removed from settings after files under it were
    scanned, the resulting MediaFile rows become permanently invisible
    to cleanup, since it will never again consider a path outside the
    current configuration. This function surfaces exactly those rows,
    regardless of whether the underlying file still exists on disk —
    membership outside the configured library is the criterion here,
    not whether the file happens to still be there.
    """
    prefixes = tuple(
        p if p.endswith(os.sep) else p + os.sep
        for p in scan_paths
    )
    all_media: list[MediaFile] = db.query(MediaFile).all()
    return [
        m for m in all_media
        if not scan_paths or not any(m.path.startswith(p) for p in prefixes)
    ]


def remove_orphaned_media_files(db: Session, file_ids: list[int]) -> int:
    """
    Remove specific MediaFile rows by ID, using the same complete
    deletion helper cleanup_deleted_files relies on. Intended for
    orphaned rows found via find_orphaned_media_files above — deliberately
    does NOT check scan_paths membership or disk existence itself, since
    the caller has already made that determination (and the whole point
    of this path is to remove rows for files outside the configured
    library, which by definition cleanup_deleted_files can never reach).
    """
    removed = 0
    for file_id in file_ids:
        media = db.get(MediaFile, file_id)
        if not media:
            continue
        logger.info("Orphaned file cleanup: removing %s (id=%d)", media.path, media.id)
        _delete_media_file_and_related(db, media)
        removed += 1

    if removed:
        db.commit()

    return removed

def move_renamed_file(db: Session, old_path: str, new_path: str) -> str:
    """
    Point a file's record at its new name after Sonarr or Radarr renamed it.

    Without this a rename looked like a deletion plus a new file: the new
    name got a fresh record, and the next scan deleted the old one with
    everything hung off its id — the user's review answers, the file's
    history, a pending job (which failed first, "File not found on disk"),
    and the link to its revert point. The record is moved instead, so all
    of that follows by id.

    Only the services' Rename webhook calls this, because only it says
    which old name became which new one. A rename nobody announced still
    goes the old way.

    The disk has to agree before anything moves; otherwise this returns
    without touching the database and the caller carries on as before:

      no_record            nothing is recorded under the old name
      still_at_old_path    the old name still exists, so whatever happened,
                           it was not a rename of that file
      missing_at_new_path  nothing is at the new name to point at
      new_path_busy        the new name has a record whose job is running;
                           deleting a record under a running job is what
                           cleanup_deleted_files refuses to do as well

    A record already at the new name with nothing running is replaced. A
    scan landing between the rename and this call creates exactly that:
    a fresh record with no history, for the same file. It goes through
    _delete_media_file_and_related so nothing it owns is orphaned.

    Extracted subtitle paths follow the file when the sidecar is found
    under the new name and not under the old (_renamed_sidecar): on the
    file's SubtitleLanguageFlags, and in the created_files of its revert
    points, which a revert uses to take the sidecars away again. Left on
    the old names there, the revert found nothing to remove and the user
    had each extracted subtitle twice, embedded and beside the file.
    Whether the service renamed the sidecar at all is not assumed either
    way.

    Returns "moved" or one of the reasons above. Commits only on "moved".
    """
    if old_path == new_path:
        return "unchanged"
    media = db.query(MediaFile).filter(MediaFile.path == old_path).first()
    if media is None:
        return "no_record"
    if os.path.exists(old_path):
        return "still_at_old_path"
    if not os.path.exists(new_path):
        return "missing_at_new_path"

    occupant = db.query(MediaFile).filter(MediaFile.path == new_path).first()
    if occupant is not None:
        running = (db.query(QueueItem.id)
                     .filter(QueueItem.file_id == occupant.id,
                             QueueItem.status == "processing")
                     .first())
        if running:
            return "new_path_busy"
        _delete_media_file_and_related(db, occupant)
        db.flush()   # the path is UNIQUE; the old row must be gone first

    old_stem = os.path.splitext(old_path)[0]
    new_stem = os.path.splitext(new_path)[0]

    media.path      = new_path
    media.filename  = os.path.basename(new_path)
    media.directory = os.path.dirname(new_path)

    flags = (db.query(SubtitleLanguageFlag)
               .filter(SubtitleLanguageFlag.file_id == media.id,
                       SubtitleLanguageFlag.extracted_path.isnot(None))
               .all())
    for flag in flags:
        renamed = _renamed_sidecar(flag.extracted_path, old_stem, new_stem)
        if renamed:
            flag.extracted_path = renamed

    for created in _created_file_paths(db, media.id):
        renamed = _renamed_sidecar(created, old_stem, new_stem)
        if renamed:
            repoint_created_file(db, media.id, created, renamed)

    # A subtitle Remuxarr renamed at a path change (sidecar_names) and has
    # not put back yet: followed like the rest, its original name and both
    # video paths on the new stem with it. One the service renamed beyond
    # the stem is no longer where the record says, and is forgotten, so it
    # keeps whatever name it now has. Sonarr names the subtitles it renames
    # with the two-letter code, so that is the usual case.
    for row in (db.query(RenamedSidecar)
                  .filter(RenamedSidecar.file_id == media.id).all()):
        renamed = _renamed_sidecar(row.renamed_path, old_stem, new_stem)
        if renamed is None:
            db.delete(row)
            continue
        row.renamed_path = renamed
        for column in ("original_path", "from_video_path", "video_path"):
            value = getattr(row, column)
            if value.startswith(old_stem + "."):
                setattr(row, column, new_stem + value[len(old_stem):])

    db.commit()
    logger.info("Renamed: record %d now points at %s (was %s)",
                media.id, new_path, old_path)
    return "moved"


def _renamed_sidecar(path: str, old_stem: str, new_stem: str) -> str | None:
    """
    Where a sidecar of a renamed media file is now, or None if it did not
    move with it.

    _build_srt_path names a sidecar after the media file's stem, so the new
    name is the same suffix on the new stem: "X.en.srt" for "X.mkv" becomes
    "Y.en.srt" for "Y.mkv". The suffix must start with a dot, or renaming
    "X.mkv" would carry off "X2.en.srt", the sidecar of another file in the
    same folder. A name the service changed beyond the stem is not
    followed.

    Followed only when the disk agrees: something at the new name and
    nothing left at the old.
    """
    if not path.startswith(old_stem + "."):
        return None
    renamed = new_stem + path[len(old_stem):]
    if os.path.exists(renamed) and not os.path.exists(path):
        return renamed
    return None


def _created_file_paths(db: Session, file_id: int) -> list[str]:
    """Every created_files path the file's revert points record, once each."""
    paths: list[str] = []
    for (manifest,) in db.query(RevertPoint.manifest).filter(RevertPoint.file_id == file_id):
        try:
            entries = json.loads(manifest).get("created_files") or []
        except (TypeError, ValueError, AttributeError):
            continue
        for entry in entries:
            path = entry.get("path") if isinstance(entry, dict) else None
            if isinstance(path, str) and path not in paths:
                paths.append(path)
    return paths


def newest_arr_ids(db: Session, file_id: int) -> tuple[int | None, int | None]:
    """
    The Sonarr series ID and Radarr movie ID from the newest queue items for
    the file that carry one — each looked up on its own, so a newer item
    without an ID (a scan's) does not hide an older webhook one. The newest,
    because a series re-added in Sonarr gets a new ID and the older item's
    is history. None where no item ever had one.
    """
    def newest(column):
        row = (db.query(column)
                 .filter(QueueItem.file_id == file_id, column.isnot(None))
                 .order_by(QueueItem.id.desc())
                 .first())
        return row[0] if row else None

    return newest(QueueItem.sonarr_series_id), newest(QueueItem.radarr_movie_id)


def _plan_key(actions) -> list[tuple]:
    """What a plan does, track by track, for comparing two plans: from a
    decision's Actions or from a job's PlannedAction rows."""
    return sorted(
        (a.action_type, a.track_type or "", -1 if a.stream_index is None else a.stream_index,
         getattr(a, "target_language", None) or "")
        for a in actions
    )


def _held_back(db: Session, file_id: int, decision) -> bool:
    """
    Whether a scan leaves this file unqueued: its newest job failed because
    its audio cannot be copied, or because the output would have lost some
    of the file's own tags or the order its chapters play it in, and the
    plan now is the plan that job ran.

    The caller has already checked that the file's size is unchanged on
    disk and that the call is a scan's. Its date is not asked: Sonarr and
    Radarr move it (see same_size_on_disk in _process_file).

    A full scan or a re-check decides every file again, so it queued a
    failed one again too, which is how a scan retries a failure. For this
    failure that is no retry: the audio is the same, nothing re-encodes it
    (worker._explain_failure), and the job fails again, at the cost of an
    FFmpeg run and another failed entry in History, on every such scan.
    Nor for lost tags: the same plan writes the same container, which can
    hold the same tags as before (worker._lost_tags_error), nor for a lost
    playing order, from the same check.

    Any change is worth another try, so it is queued after one: a new file,
    one whose size differs (the caller's check), or a plan that differs, such as a keep list that
    now drops the track that would not copy, or Prefer MP4 turned off, so
    that a Matroska is left a Matroska. Retry and Retry All delete the
    failed job before deciding the file again, so there is no failed job
    here for them, and the file is queued.

    Only the newest job counts: one after the failure, of any outcome, means
    the failure is no longer what the file last did.
    """
    # worker imports this module, so its messages are fetched when asked for.
    from app.core.worker import LOST_PLAY_ORDER, LOST_TAGS, UNCOPYABLE_AUDIO

    newest = (
        db.query(QueueItem)
        .filter(QueueItem.file_id == file_id)
        .order_by(QueueItem.created_at.desc(), QueueItem.id.desc())
        .first()
    )
    if (newest is None or newest.status != "failed"
            or not (newest.error_message or "").startswith(
                (UNCOPYABLE_AUDIO, LOST_TAGS, LOST_PLAY_ORDER))):
        return False
    return _plan_key(newest.planned_actions) == _plan_key(decision.actions)


def _process_file(
    db:          Session,
    path:        str,
    app_cfg:     dict,
    force_probe: bool,
    dry_run:     bool,
    stats:       ScanStats,
    sonarr_series_id: int | None = None,
    radarr_movie_id:  int | None = None,
    recheck:     bool = False,
    original_language: str | None = None,
    from_scan:   bool = False,
    probed:      Probed | None = None,
) -> None:
    """
    Probe (when needed), decide and queue one file.

    app_cfg is the main settings, whichever library the file is in. What its
    profile changes is laid over them here, for every caller
    (profiles.settings_for).

    original_language, when given, is stored on the record. None leaves what
    is stored alone: most callers have no source for it, and a retry or a
    scan must not wipe what a webhook brought.

    recheck re-decides a file the delta check would skip, from the tracks
    stored for it, so a settings change reaches files already scanned
    without running ffprobe on every one, as a Force Full Rescan does. A
    file that changed on disk is probed as usual: its stored tracks may no
    longer describe it, and so is one never looked at for cover art, while
    Remove Cover Art is on: every file scanned before that was recorded, whose
    cover a re-check would otherwise pass over. force_probe wins when both
    are set.

    from_scan marks a call from scan_library, of any kind. Only a scan holds
    back a file whose audio cannot be copied (_held_back); a Retry, an Ask
    Again, an applied answer, a webhook or a re-decision after a cancelled
    job queues it as it would any other.

    probed, from probe_ahead, stands in for the probe this call would make,
    while the file's size and mtime are what they were when it was made.

    What the decision needs from the disk is read before the first write. A
    caller that has written already hands it all over in probed; only the
    stat that says whether the file is still that one comes after its write.
    So does one stat in any call: whether an extracted subtitle still asked
    about is there (_upsert_language_flags). The decision itself is made after
    that first write, from the user's answers as they are by then.
    """
    app_cfg = settings_for(app_cfg, path)

    # ── Stat the file ──────────────────────────────────────────────────────
    try:
        st = os.stat(path)
    except OSError:
        logger.warning("Cannot stat %s — skipping", path)
        stats.errors += 1
        return

    current_size  = st.st_size
    current_mtime = st.st_mtime

    # ── Delta check ────────────────────────────────────────────────────────
    existing: MediaFile | None = (
        db.query(MediaFile).filter(MediaFile.path == path).first()
    )
    # Captured here, before `existing` is reused as `media_file` below.
    # True only the very first time this exact path has ever been probed —
    # used by the post-job Plex notification to choose refresh vs analyze.
    is_new_file = existing is None

    # An answer that landed while this file's job was running (see
    # MediaFile.reevaluate_after_job). Honoured, and cleared below, only
    # once no job is running for the file: a scan during the job would
    # otherwise use the mark up and reach the in-progress check further
    # down, which returns without queueing, and the answer would be lost
    # again when the job ended.
    reevaluate = bool(
        existing is not None and existing.reevaluate_after_job
        and not db.query(QueueItem.id).filter(
            QueueItem.file_id == existing.id,
            QueueItem.status == "processing",
        ).first()
    )

    # Read before the record is brought up to date below, which overwrites
    # the stored size and mtime: whether the file is as it was when last
    # seen. The delta check below uses it.
    unchanged_on_disk = (
        existing is not None and existing.size == current_size
        and abs(existing.mtime - current_mtime) < 1.0
    )
    # What _held_back asks instead, for every kind of scan: the size alone.
    # Sonarr and Radarr's Change File Date moves a file's date on their next
    # scan, which a failed job does not stop, so with the mtime counted a
    # held file was queued again once after each move, to fail again. The
    # plan must still be the one the failed job ran, and a moved date still
    # makes the delta check above probe the file again, so the hold-back
    # decides on a fresh probe. Only a file replaced by another of exactly
    # the same size, with exactly the same plan, is held back wrongly, and
    # Retry in History still queues it.
    same_size_on_disk = existing is not None and existing.size == current_size

    from_record = False
    covers_unknown = False
    ahead = False
    if existing and not force_probe:
        # A re-check decides an unchanged file again rather than skipping
        # it, from what was stored when it was last probed.
        from_record = recheck and unchanged_on_disk and not reevaluate
        covers_unknown = (from_record and existing.cover_art is None
                          and app_cfg.get("remove_cover_art", False))
        # An MP4 left alone over its tags is looked at again too: those an
        # iTunes-style file holds are put back now (itunes_tags), and the
        # stored answer can be from before that.
        held_over_tags = (from_record and existing.container == "mp4"
                          and existing.mp4_lost_tags not in (None, "[]"))
        if covers_unknown or held_over_tags:
            from_record = False

        if (unchanged_on_disk and not reevaluate and not from_record
                and not covers_unknown and not held_over_tags):
            # File is identical on disk. media_file.status == "queued" is
            # set in TWO different situations that look identical from
            # this field alone: (a) the file is simply still pending its
            # first attempt (queued for real processing, hasn't run yet
            # — set in this same function when the file is first queued),
            # or (b) a dry-run job already finished and _finish_job
            # deliberately left it as "queued" so the next real scan
            # re-evaluates it with dry_run_mode as it now stands.
            #
            # Checking the file's most recent QueueItem disambiguates —
            # its own status is "dry_run" for a genuinely completed
            # preview, or "pending" for a file that's simply still
            # waiting its turn. Only the former should trigger a
            # re-probe here; treating an ordinary pending item the same
            # way wastes a probe and logs a misleading "post-dry-run"
            # message for something that never actually happened.
            if existing.status == "queued":
                latest_item = (
                    db.query(QueueItem)
                    .filter(QueueItem.file_id == existing.id)
                    .order_by(QueueItem.id.desc())
                    .first()
                )
                if latest_item and latest_item.status == "dry_run":
                    logger.info(
                        "Post-dry-run re-evaluation (file unchanged on disk): %s", path
                    )
                else:
                    stats.unchanged += 1
                    return
            else:
                stats.unchanged += 1
                return

    # Count new vs changed for every file that reaches probing (past the
    # unchanged early-returns above). Kept OUTSIDE the
    # `if existing and not force_probe` block on purpose: a full scan
    # (force_probe=True) skips that block entirely, and the old `else`
    # there bucketed every existing file as `new`. A re-checked file is
    # unchanged on disk, and is counted as that.
    if from_record or covers_unknown:
        stats.unchanged += 1
    elif is_new_file:
        stats.new += 1
    else:
        stats.changed += 1

    if from_record:
        # Nothing on disk changed, so the record still describes the file.
        # Ordered by id, which is the order replace_track_rows wrote them in:
        # the probe's own order, as a scan would hand the engine.
        media_file = existing
        track_list = [
            _track_to_dict(t) for t in
            db.query(Track).filter(Track.file_id == existing.id).order_by(Track.id)
        ]
        fmt_container = existing.container or ""
    else:
        # ── Run ffprobe ────────────────────────────────────────────────────
        # Or take the caller's (probe_ahead), unless the file has changed
        # since: a job finishing in between replaces it, and deciding from
        # the probe of the file it replaced would record tracks that are no
        # longer there. Size and mtime together are the identity revert
        # relies on as well (worker._fingerprint). A probe that failed is
        # reported here as this one failing would be, not repeated.
        ahead = probed is not None and (probed.size, probed.mtime) == (current_size, current_mtime)
        if ahead:
            probe_result = probed.result
        else:
            try:
                probe_result = probe_file(path, app_settings.FFPROBE_PATH)
            except ProbeError as exc:
                probe_result = exc
        if isinstance(probe_result, ProbeError):
            logger.error("ffprobe failed for %s: %s", path, probe_result)
            stats.errors += 1
            return
        probe_data = probe_result
        # Beside the probe, before anything below writes, since it runs
        # FFmpeg (probe.mp4_lost_tags); probe_ahead found it with its probe,
        # for callers that hold a write open.
        lost_in_mp4 = probed.mp4_lost_tags if ahead else mp4_lost_tags(probe_data, path=path)
        # And each track's BCP 47 language, which runs mkvmerge.
        regions = probed.bcp47 if ahead else bcp47_languages(path, probe_data)

        fmt_info  = extract_format_info(probe_data)
        track_list = with_bcp47(extract_tracks(probe_data), regions)

        fmt_container = fmt_info.get("container", "")

    # ── What the decision needs from the disk ──────────────────────────────
    # Before anything is written: the folder's names, whether an MP4 has fast
    # start, an AVI's first video packet, through FFmpeg with a 60 s limit, a
    # Matroska's chapters, a TS's tables and the hard links. The first write
    # takes SQLite's write lock, held to this file's commit. While these were read under it,
    # an AVI on a disk that took 35 s to answer kept a settings save waiting
    # for the engine's 30 s busy timeout, and the save failed.
    folder_entries = probed.folder_entries if ahead else _folder_entries(path)
    # Detect fast-start for MP4 files — cheap (reads < 100 bytes), no
    # ffprobe needed. None for non-MP4 containers or on I/O error.
    faststart = probed.faststart if ahead else (
        is_faststart_mp4(path)
        if fmt_container == "mp4"
        else None
    )
    untimed = (probed.untimed_bframes if ahead
               else untimed_bframes_for(path, fmt_container, track_list))
    ordered = (probed.ordered_chapters if ahead
               else ordered_chapters_for(path, fmt_container))
    unlabelled = (probed.unlabelled if ahead
                  else unlabelled_tracks_for(path, fmt_container))
    # Only the count: the setting it is weighed against is read under the lock
    # (see must_hold).
    links = probed.links if ahead else hard_links.link_count(path)

    # ── The answers as they are now ────────────────────────────────────────
    # `existing` was read before the probe and the reads above, which take as
    # long as the disk does, and an answer given meanwhile is not in it.
    # Decided without it, a review answer lost its job and was asked for again,
    # and a language confirmed or set was flagged again. So the decision is
    # made with the write lock held, when no answer can land any more.
    #
    # Not when the record has changed too. A job that finished meanwhile has
    # moved the answers to the tracks it left (rekey_track_answers), and read
    # against the tracks from before it they raised a review of a subtitle
    # nobody had been asked about. What was loaded goes with those tracks, and
    # the pickup of a job queued from them finds that they no longer match.
    if existing is not None:
        # First, or reading them again would undo what a caller has changed
        # and not yet saved: Ask Again forgets them.
        db.flush()
        if _lock_if_unchanged(db, existing):
            db.refresh(existing, ANSWER_COLUMNS + CONFIRMATION_COLUMNS)

    if not from_record:
        # ── A file replaced by something other than Remuxarr ──────────────
        # Read before replace_track_rows below overwrites what is compared, and
        # after the answers, so that one given for the old file goes too.
        if existing and _replaced_on_disk(db, existing, current_size,
                                          current_mtime, track_list):
            forget_answers(existing, "the file was replaced and its tracks changed")

        # ── Upsert MediaFile ───────────────────────────────────────────────
        primary_video_codec = next(
            (t["codec"] for t in track_list if t["track_type"] == "video"), None
        )

        if existing:
            existing.size          = current_size
            existing.mtime         = current_mtime
            existing.container     = fmt_info.get("container")
            existing.duration      = fmt_info.get("duration")
            existing.video_codec   = primary_video_codec
            existing.font_attachments = fmt_info.get("font_attachments")
            existing.recording_signs = fmt_info.get("recording_signs")
            existing.dolby_vision  = fmt_info.get("dolby_vision")
            existing.mp4_lost_tags = _as_json(lost_in_mp4)
            existing.cover_art     = fmt_info.get("cover_art")
            existing.last_scanned  = utcnow()
            if reevaluate:
                existing.reevaluate_after_job = False
            media_file = existing
        else:
            media_file = MediaFile(
                path        = path,
                filename    = os.path.basename(path),
                directory   = os.path.dirname(path),
                size        = current_size,
                mtime       = current_mtime,
                container   = fmt_info.get("container"),
                duration    = fmt_info.get("duration"),
                video_codec = primary_video_codec,
                font_attachments = fmt_info.get("font_attachments"),
                recording_signs = fmt_info.get("recording_signs"),
                dolby_vision = fmt_info.get("dolby_vision"),
                mp4_lost_tags = _as_json(lost_in_mp4),
                cover_art = fmt_info.get("cover_art"),
                last_scanned = utcnow(),
            )
            db.add(media_file)

    if original_language:
        media_file.original_language = original_language

    # ── Decision engine ────────────────────────────────────────────────────
    # A new file has no id yet here, which is right for the forge lookup: it
    # has no forge job.
    file_info_dict = _file_info_for(media_file, folder_entries)
    overrides = _load_subtitle_overrides(media_file, track_list)
    audio_lang_overrides = _load_audio_language_overrides(media_file, track_list)
    subtitle_lang_overrides = _load_subtitle_language_overrides(media_file, track_list)
    forged_ac3_audio_index = _get_forged_ac3_audio_index(db, media_file.id)

    decision = analyze_file(
        file_info_dict, track_list, app_cfg,
        subtitle_overrides=overrides,
        audio_language_overrides=audio_lang_overrides,
        subtitle_language_overrides=subtitle_lang_overrides,
        has_faststart=faststart,
        has_untimed_bframes=untimed,
        has_ordered_chapters=ordered,
        unlabelled_tracks=unlabelled,
        forged_ac3_audio_index=forged_ac3_audio_index,
    )

    # ── Write what was read ────────────────────────────────────────────────
    # Ahead of the check for a running job below. A new file's is then made with
    # the write lock held too, and the worker cannot claim its job after it.
    if not from_record:
        db.flush()  # ensure media_file.id is populated
        replace_track_rows(db, media_file.id, track_list)
        db.flush()

    # ── Clear stale dry-run results ─────────────────────────────────────────
    # This file is being re-evaluated right now (it changed, or its previous
    # run was a dry run and we're re-checking it). Any earlier dry-run
    # preview for it — reason text, planned actions, flagged subtitles — was
    # computed against the OLD settings/file-state and is now superseded by
    # the decision above (queue, skip, or manual review).
    # Without this, a dry-run "would do X" entry sits in the Dry Run tab
    # forever, even after a later real scan supersedes it.
    stale_dry_run_items = (
        db.query(QueueItem)
        .filter(QueueItem.file_id == media_file.id, QueueItem.status == "dry_run")
        .all()
    )
    for stale_item in stale_dry_run_items:
        db.delete(stale_item)
    if stale_dry_run_items:
        db.flush()

    # A scan has no Sonarr/Radarr ID of its own; only a webhook brings one.
    # A file that came through a webhook before keeps its IDs on that older
    # queue item, so carry them over, or the job this scan queues finishes
    # without telling Sonarr or Radarr. That matters most after a revert:
    # the rescan turns the file back into what the rules make of it — an
    # .mkv back into an .mp4 — while the service still expects the .mkv.
    if media_file.id is not None:
        known_sonarr, known_radarr = newest_arr_ids(db, media_file.id)
        if sonarr_series_id is None:
            sonarr_series_id = known_sonarr
        if radarr_movie_id is None:
            radarr_movie_id = known_radarr

    # ── A job running for this file ────────────────────────────────────────
    # Nothing is recorded while one runs. The decision above came from the
    # file as it was before the job, and the job is about to change it:
    #
    #   • a review raised now named its tracks by their pre-job stream
    #     numbers. Once the job had dropped an audio track, the styled
    #     subtitle the card showed as stream 3 was stream 2, stream 3 was
    #     the French SRT, and the user's "remove" was stored against the
    #     French SRT;
    #   • a skip marked the file "skipped" while it was being processed;
    #   • work the job was not doing (a subtitle language removed from the
    #     keep list mid-job, say) reached the in-progress check in the queue
    #     branch and was dropped. The job then recorded the file's new size
    #     and mtime, so no delta scan looked at it again.
    #
    # All reproduced with a Re-check during a real job. The file is marked
    # instead, as an answer given during a job marks it (see
    # MediaFile.reevaluate_after_job): the worker decides it again from a
    # fresh probe straight after a successful job, and the next scan does
    # after any other outcome. The running job takes the IDs this call
    # brought, for the reason the queue branch gives below.
    running = db.query(QueueItem).filter(
        QueueItem.file_id == media_file.id,
        QueueItem.status == "processing",
    ).first()
    if running:
        running.sonarr_series_id = sonarr_series_id
        running.radarr_movie_id  = radarr_movie_id
        media_file.reevaluate_after_job = True
        db.commit()
        return

    # ── An unanswered subtitle-encoding review ─────────────────────────────
    # Raised by the worker when an extraction failed, so the decision above
    # cannot see it. Left to the branches below, a Re-check planned the same
    # extraction, the review went back to the queue, the job failed the same
    # way and the file came back here; and a review from a gate replaced the
    # question, so answering that one extracted the track again.
    standing = _standing_encoding_review(db, media_file.id, track_list, decision)
    if standing:
        media_file.status = "manual_review"
        if sonarr_series_id is not None:
            standing.sonarr_series_id = sonarr_series_id
        if radarr_movie_id is not None:
            standing.radarr_movie_id = radarr_movie_id
        db.commit()
        return

    # Goes with the decision's reason, on whichever row takes that below.
    made_with = profile_name(app_cfg, path)

    # ── Manual review ──────────────────────────────────────────────────────
    if decision.is_manual_review:
        media_file.status = "manual_review"
        _clear_stale_status_records(db, media_file.id, ("skipped",))
        # A still-pending item from an earlier scan is superseded by this
        # review decision — left in place it becomes a duplicate-review
        # factory (see _supersede_stale_pending_items). Runs before the
        # dedup check below so a pre-existing bad state (pending + review
        # coexisting, created before this fix) also self-heals here.
        _supersede_stale_pending_items(db, media_file.id)

        # Only create one manual-review item per file
        already = db.query(QueueItem).filter(
            QueueItem.file_id == media_file.id,
            QueueItem.status  == "manual_review",
        ).first()

        review_subs = (
            json.dumps(decision.flagged_subtitles)
            if decision.flagged_subtitles else None
        )

        if already:
            # Refresh in place, mirroring the skip branch below. A fresh
            # analyze_file() has just run, so both of these can legitimately
            # differ from what the row was created with — a settings change
            # alters WHY the file needs review, and a file replaced on disk
            # alters WHICH subtitle tracks are flagged.
            #
            # review_subtitles is the one that matters. /review/apply acts
            # on the STREAM INDICES stored here, so leaving them stale means a
            # user's Keep/Remove choice is applied against indices that no
            # longer describe the file — silently operating on the wrong track.
            # The stale reason text is merely confusing; this is incorrect.
            already.reason           = decision.reason
            already.profile_name     = made_with
            already.review_subtitles = review_subs
            # Which gate fired changes for the same reasons, and the bulk
            # resolvers are scoped by it: a stale value hands the row to the
            # resolver for a gate that no longer applies to the file.
            already.review_reason    = decision.review_reason
            already.original_size    = current_size
            # Arr IDs can appear after the row was created (e.g. the file was
            # scanned before Sonarr had imported it), and are never unset.
            if sonarr_series_id is not None:
                already.sonarr_series_id = sonarr_series_id
            if radarr_movie_id is not None:
                already.radarr_movie_id = radarr_movie_id
        else:
            db.add(QueueItem(
                file_id    = media_file.id,
                status     = "manual_review",
                is_dry_run = dry_run,
                reason     = decision.reason,
                profile_name = made_with,
                original_size = current_size,
                review_subtitles = review_subs,
                # Previously omitted, so every review this branch raised was
                # null, and a null review with flagged tracks is an
                # image-subtitle review to the bulk endpoints whatever gate
                # had actually fired.
                review_reason = decision.review_reason,
                # Previously omitted, so the column default (True) applied to
                # every manual-review row. queue._apply_decision_to_item then
                # moves that same row to "pending" without correcting it, so a
                # PRE-EXISTING file that went through review reported
                # is_new_file=True to _load_plex_notify_data — which returns
                # early with a refresh only and never queues the
                # PlexAnalyzeBacklog entry. Plex kept stale stream metadata for
                # exactly the files a human had to intervene on.
                is_new_file = is_new_file,
                sonarr_series_id = sonarr_series_id,
                radarr_movie_id  = radarr_movie_id,
            ))
            stats.manual_review += 1

        db.commit()
        return

    # ── Audio language mismatch flag ─────────────────────────────────────────
    # Runs regardless of whether the file below ends up skipped or queued —
    # a mismatch can exist on either path (e.g. a file that's otherwise
    # fully correct but has a mistagged audio track sitting on the "skip"
    # path). Never applies to a file the user has explicitly confirmed is
    # correct via Ignore, and never blocks processing either way — this is
    # purely bookkeeping for the Audio Language Review section.
    _upsert_language_flags(db, media_file, decision)

    # ── Skip ───────────────────────────────────────────────────────────────
    if not decision.should_process:
        media_file.status = "skipped"
        stats.skipped += 1
        _clear_stale_status_records(db, media_file.id, ("manual_review",))
        # A job still waiting from an earlier scan is superseded, as in the
        # review branch. Left, the Queue held a conversion for a file History
        # said needed nothing (Prefer MP4 turned off, then Re-check), and its
        # pickup decided the same and left a second skipped row.
        _supersede_stale_pending_items(db, media_file.id)

        # Create or update a skipped QueueItem so the file is visible in
        # the History panel with the reason it needed no changes.
        # If one already exists (e.g. from a previous scan), update its
        # reason in-place — the reason can change if settings changed —
        # so each file has at most one skipped record at a time.
        existing_skip = (
            db.query(QueueItem)
            .filter(
                QueueItem.file_id == media_file.id,
                QueueItem.status  == "skipped",
            )
            .first()
        )
        if existing_skip:
            existing_skip.reason       = decision.reason
            existing_skip.profile_name = made_with
            existing_skip.completed_at = utcnow()
            # Refreshed for the same reason the manual_review branch above
            # refreshes it: this row is only being revisited because the
            # file's size or mtime changed, so the size captured when it
            # was first skipped describes a file that is no longer there.
            # Nothing renders it today — the History summary sums only
            # status="success" rows, and the frontend reads original_size
            # from the forge panel's own model — but it is in this row's
            # API response, and a stale number there is worth less than
            # no number.
            existing_skip.original_size = current_size
            # Unguarded for the reason given at the in-progress update below.
            existing_skip.sonarr_series_id = sonarr_series_id
            existing_skip.radarr_movie_id  = radarr_movie_id
        else:
            db.add(QueueItem(
                file_id       = media_file.id,
                status        = "skipped",
                is_dry_run    = False,
                reason        = decision.reason,
                profile_name  = made_with,
                original_size = current_size,
                completed_at  = utcnow(),
                # Kept on a skip as well. A skipped row can be the only
                # trace of the webhook that announced the file, and
                # newest_arr_ids reads it back when a later scan queues
                # work for it — a settings change that makes the file need
                # a conversion, say. Without it that job finished without
                # telling Sonarr or Radarr the file had moved.
                sonarr_series_id = sonarr_series_id,
                radarr_movie_id  = radarr_movie_id,
            ))

        db.commit()
        return

    # ── Queue ──────────────────────────────────────────────────────────────
    # Don't double-queue files already pending. A running job returned
    # further up, and the write lock has been held since before that check, so
    # the worker has claimed none in between.
    in_progress = db.query(QueueItem).filter(
        QueueItem.file_id == media_file.id,
        QueueItem.status == "pending",
    ).first()

    if in_progress:
        # The job that is already there takes the IDs this call brought.
        # One way to get here is a scan queueing a freshly imported file
        # before Sonarr's or Radarr's webhook has fired: the scan has
        # no IDs, the webhook finds the job waiting, and returning without
        # this dropped the IDs, so the job finished without telling the
        # service. Read back by _load_post_job_data after the job ends,
        # which is why a processing row is updated too.
        #
        # No "is not None" guard, here or on the skip row above: when the
        # call brought no ID, newest_arr_ids has already resolved it to the
        # newest one any queue item for this file carries, and this row is
        # one of them. The value can only be this row's own ID or a newer
        # one, never None over a real one. A guard was tried, and removing
        # it changed no test's outcome, including the one that scans a row
        # holding an ID with no ID in hand.
        in_progress.sonarr_series_id = sonarr_series_id
        in_progress.radarr_movie_id  = radarr_movie_id
        db.commit()
        return

    if (from_scan and same_size_on_disk and not reevaluate
            and _held_back(db, media_file.id, decision)):
        stats.held += 1
        logger.info(
            "Not queuing %s again: its last job failed because its audio "
            "cannot be copied or it would have lost the file's own tags, and "
            "neither the file nor what it would do has changed since. Retry "
            "it in History to try again.",
            path,
        )
        # Kept as on every other way out: the re-probe, the original language
        # and the language flags above were flushed, and were saved only if a
        # later file committed: the last file walked, or one before a file
        # that failed, lost them.
        db.commit()
        return

    _clear_stale_status_records(db, media_file.id, ("skipped", "manual_review"))
    media_file.status = "queued"

    # The setting as it is now, not as app_cfg has it. A scan or Retry All
    # reads that once for all its files, and an import before its probe. Held
    # after the setting had been turned off, a job stayed held until a scan.
    held = must_hold(get_app_settings(db), path, dry_run, links)
    qi = QueueItem(
        file_id          = media_file.id,
        status           = "pending",
        is_dry_run       = dry_run,
        reason           = decision.reason,
        profile_name     = made_with,
        original_size    = current_size,
        priority         = 5,
        sonarr_series_id = sonarr_series_id,
        radarr_movie_id  = radarr_movie_id,
        is_new_file      = is_new_file and not held,
        held_for_links   = held,
    )
    db.add(qi)
    db.flush()

    for i, action in enumerate(decision.actions):
        db.add(PlannedAction(
            queue_item_id    = qi.id,
            order            = i,
            action_type      = action.action_type,
            description      = action.description,
            track_type       = action.track_type,
            stream_index     = action.stream_index,
            target_language  = getattr(action, "target_language", None),
        ))

    db.commit()
    stats.queued += 1
    logger.info("Queued [%d]%s %s — %s", qi.id,
                " (held, hard-linked)" if held else "",
                os.path.basename(path), decision.reason)


# ── Stored answers: keyed by what a track IS, not where it sits ──────────────
#
# The three override columns hold what the user answered about a track. They
# were keyed by stream_index, which is a position in one probe of one file,
# and positions move: processing drops tracks and renumbers what is left, so
# a Keep answer given for stream 3 stopped matching the track it was given
# for as soon as the file was processed, and the same question came back on
# the next full scan. Worse, a file replaced in place under the same name
# would have had that answer applied to whatever now sat at stream 3.
#
# They are keyed by a descriptor instead: what the track is, plus which one
# it is among identical ones. Resolved back to a stream_index against the
# file's current tracks every time the answer is used.
#
# The fields are the ones a remux carries through. ffmpeg.py copies titles
# and dispositions to the output and rewrites only language tags, so codec,
# title, forced and hearing-impaired flags, and an audio track's channels and
# layout all survive. Language is deliberately left out: correcting a
# language tag is a thing this app does on purpose, and including it would
# throw away a Keep answer the moment the same file's language was fixed.
#
# The ordinal is what tells identical tracks apart — two untitled ASS tracks,
# or several untagged audio tracks in one file. It is also
# the one part of a descriptor that can change while the track itself does
# not. A job that drops the first of two identical tracks renumbers the
# second from 2 to 1, and the answer given for the dropped one then matched
# the survivor: Remove English, Keep Spanish on two untitled PGS tracks
# became Remove on the Spanish one at the next full scan. So whenever
# Remuxarr rewrites a file itself, the answers are carried across with it
# (rekey_track_answers): a job moves each one to the track it was given for,
# and a revert moves it back. The forge needs neither. It appends its track
# after every existing one of the same shape and its undo removes that last
# one again, so no other track's ordinal moves.
#
# An answer whose descriptor matches no current track, or whose ordinal is
# not there any more, is dropped: the question comes back rather than being
# applied to a track nobody answered for.


def _descriptor_fields(track: dict) -> list:
    """The parts of a track that survive being remuxed. See the note above."""
    return [
        (track.get("track_type") or "").lower(),
        (track.get("codec") or "").lower(),
        (track.get("title") or "").strip(),
        bool(track.get("is_forced")),
        bool(track.get("is_hearing_impaired")),
        track.get("channels"),
        (track.get("channel_layout") or "").lower(),
    ]


def descriptors_by_stream(tracks: list[dict]) -> dict[int, str]:
    """
    The descriptor of every track, keyed by its stream_index.

    JSON rather than a delimited string because a title can contain any
    character, including whatever delimiter would have been picked. Sorted by
    stream_index so the ordinal counts in file order from both sides: the
    writer numbering the track it is answering, and the reader numbering the
    tracks it is matching against.
    """
    counts: dict[str, int] = {}
    out: dict[int, str] = {}
    for track in sorted(tracks, key=lambda t: t["stream_index"]):
        fields = _descriptor_fields(track)
        shape = json.dumps(fields, separators=(",", ":"))
        counts[shape] = counts.get(shape, 0) + 1
        out[track["stream_index"]] = json.dumps(
            fields + [counts[shape]], separators=(",", ":"))
    return out


def resolve_track_answers(stored: dict[str, str], tracks: list[dict]) -> dict[int, str]:
    """
    Stored answers, resolved against the tracks the file has now.

    Keyed by stream_index, which is what analyze_file takes. An answer whose
    descriptor matches nothing is left out — never applied to some other
    track by falling back to a stored position, which is the failure this
    keying exists to close.
    """
    stream_for = {key: si for si, key in descriptors_by_stream(tracks).items()}
    return {stream_for[key]: answer
            for key, answer in stored.items() if key in stream_for}


ANSWER_COLUMNS = (
    "subtitle_overrides",
    "audio_language_overrides",
    "subtitle_language_overrides",
)


def job_stream_mapping(
    before:  list[dict],
    after:   list[dict],
    removed: set[int],
    path:    str,
) -> dict[int, int]:
    """
    Where each track a job kept now sits: before stream_index -> after.

    revert.positional_pairs does the pairing, by position within each track
    type; see there. Revert capture pairs a job's tracks the same way, so
    the two cannot disagree about which track is which.

    A type whose kept count does not match what the output holds is left
    out entirely and its answers dropped. Some step this does not know about
    added or lost a track, and guessing the pairing is exactly the failure
    being fixed here.
    """
    mapping, left_out = positional_pairs(before, after, removed)
    for track_type, kept, out in left_out:
        logger.warning(
            "Stored answers for %s tracks of %s dropped: the job kept %d "
            "but the output has %d, so which is which cannot be told",
            track_type, path, kept, out,
        )
    return mapping


def rekey_track_answers(
    stored:  dict[str, str],
    before:  list[dict],
    after:   list[dict],
    mapping: dict[int, int],
) -> dict[str, str]:
    """
    Stored answers, carried from the file as it was to the file as it is.

    `stored` is keyed against `before`; the result is keyed against `after`.
    Each answer is resolved to the track it was given for, followed through
    `mapping` (before stream_index -> after stream_index), and stored under
    that track's descriptor in the new file. The new descriptor is read from
    `after` rather than carried over: a re-encode changes the codec, and a
    dropped neighbour changes the ordinal, both without changing which track
    it is.

    Dropped, so the question is asked again: an answer for a track that is
    gone, one whose key matched nothing in `before`, and one the mapping
    would put on a track of another type.
    """
    type_before = {t["stream_index"]: t["track_type"] for t in before}
    type_after = {t["stream_index"]: t["track_type"] for t in after}
    key_after = descriptors_by_stream(after)
    carried: dict[str, str] = {}
    for si, answer in resolve_track_answers(stored, before).items():
        new_si = mapping.get(si)
        if new_si is None or type_after.get(new_si) != type_before[si]:
            continue
        carried[key_after[new_si]] = answer
    return carried


def rekey_media_answers(
    media:   MediaFile,
    before:  list[dict],
    after:   list[dict],
    mapping: dict[int, int],
) -> None:
    """rekey_track_answers applied to all three of a file's answer columns."""
    for attr in ANSWER_COLUMNS:
        stored = _load_track_answers(media, attr)
        if not stored:
            continue
        carried = rekey_track_answers(stored, before, after, mapping)
        setattr(media, attr, json.dumps(carried) if carried else None)


def rekey_language_flags(
    db:        Session,
    file_id:   int,
    mapping:   dict[int, int],
    extracted: set[int],
) -> None:
    """
    Move a file's Language Review questions to where their tracks now sit,
    after Remuxarr rewrote it: a job (worker._finish_job), a revert
    (revert_restore._apply, through the revert point's manifest) and an AC3
    Forge undo (forge.finish_forge_job). A forge add needs none, as it
    appends its track after every existing one. Does not commit.

    The rows are keyed by stream_index, a position in one probe of the file,
    and Set language stores its answer against whatever track has that
    position when it is applied. A job that drops or extracts a track
    renumbers everything after it, and its new size and mtime mean no delta
    scan looks at the file again, so a question raised for an untagged track
    at stream 2 was answered onto the English track that had moved into
    stream 2, and the follow-up job retagged it.

    `mapping` is job_stream_mapping's, the one the stored answers follow.
    A kept track's question takes the track's new position. A subtitle the
    job extracted keeps its question while its sidecar exists, for the
    reason _upsert_language_flags gives where it declines to delete one, but
    the track is no longer in the file, so it gets a negative stream_index:
    one below the lowest already used for the file, so a second job
    extracting at the same old position cannot clash with the first. Left at
    its old position it claimed whichever track moved there, both for Set
    language and for the next scan's upsert. Every other question for a
    track the job removed is deleted, as is one the mapping could not pair,
    the case in which the stored answers are dropped too.

    In two steps, through temporary positions no row holds: the table is
    unique on (file_id, stream_index), so moving 3 to 2 while another row
    still held 2 failed outright, depending on the order the rows were
    written in. The rows are updated rather than replaced because the
    review page selects them by id.
    """
    moves: list[tuple[object, int]] = []
    for flag in db.query(AudioLanguageFlag).filter(AudioLanguageFlag.file_id == file_id):
        if flag.stream_index in mapping:
            moves.append((flag, mapping[flag.stream_index]))
        else:
            db.delete(flag)

    sub_flags = (db.query(SubtitleLanguageFlag)
                   .filter(SubtitleLanguageFlag.file_id == file_id)
                   .order_by(SubtitleLanguageFlag.stream_index)
                   .all())
    lowest = min([f.stream_index for f in sub_flags] + [0])
    for flag in sub_flags:
        if flag.stream_index < 0:
            # Extracted by an earlier job, so it holds no position. Kept
            # while its sidecar is there; once it is gone the scan's own
            # rule would delete the row, and until then Set language could
            # only report it as no longer in the file. A revert removes the
            # sidecars it re-embeds before calling this.
            if not (flag.extracted_path and os.path.exists(flag.extracted_path)):
                db.delete(flag)
            continue
        if flag.stream_index in mapping:
            moves.append((flag, mapping[flag.stream_index]))
        elif (flag.stream_index in extracted and flag.extracted_path
                and os.path.exists(flag.extracted_path)):
            lowest -= 1
            moves.append((flag, lowest))
        else:
            db.delete(flag)

    # Temporaries far below any position a file or the allocation above
    # reaches, distinct per row because ids are distinct per table.
    for flag, _new in moves:
        flag.stream_index = -1_000_000_000 - flag.id
    db.flush()
    for flag, new in moves:
        flag.stream_index = new
    db.flush()


def clear_media_answers(media: MediaFile, why: str) -> None:
    """
    Forget a file's answers when it was rewritten and its new tracks could
    not be read, so they cannot be carried across. Left in place they are
    keyed to a layout the file no longer has, and the next full scan would
    resolve them against whatever now matches; cleared, the questions come
    back.
    """
    if any(getattr(media, attr) for attr in ANSWER_COLUMNS):
        logger.warning("Stored answers for %s cleared: %s", media.path, why)
    for attr in ANSWER_COLUMNS:
        setattr(media, attr, None)


# The three answers that are not about one track: Confirm correct on a
# language mismatch, audio and subtitle, and on a file's undefined audio.
# Each stops a whole file being asked about.
CONFIRMATION_COLUMNS = (
    "audio_language_ignored",
    "subtitle_language_ignored",
    "und_audio_threshold_acknowledged",
)


def forget_answers(media: MediaFile, why: str) -> None:
    """
    Forget every answer and confirmation stored for a file, so each
    question it raises is asked again. Does not commit.

    Unlike clear_media_answers, which is for Remuxarr's own rewrite of a
    file and leaves the confirmations alone, this treats the file as one
    nobody has answered for yet.
    """
    if (any(getattr(media, attr) for attr in ANSWER_COLUMNS)
            or any(getattr(media, attr) for attr in CONFIRMATION_COLUMNS)):
        logger.info("Stored answers and confirmations for %s forgotten: %s",
                    media.path, why)
    for attr in ANSWER_COLUMNS:
        setattr(media, attr, None)
    for attr in CONFIRMATION_COLUMNS:
        setattr(media, attr, False)


def _track_shapes(tracks: list[dict]) -> list[list]:
    """Each track's descriptor fields and language, in stream order."""
    return [_descriptor_fields(t) + [(t.get("language") or "").lower()]
            for t in sorted(tracks, key=lambda t: t["stream_index"])]


def _replaced_on_disk(
    db:     Session,
    media:  MediaFile,
    size:   int,
    mtime:  float,
    probed: list[dict],
) -> bool:
    """
    Whether a file Remuxarr already holds answers for was replaced since,
    by something other than Remuxarr: a Sonarr or Radarr upgrade at the
    same path, or a file copied over it. Stored answers and confirmations
    were given for the old file, and applied to a new release they decide
    its tracks without asking: a Keep given for English subtitles kept the
    German ones of a replacement whose tracks were otherwise the same.

    Both have to hold:

      • The file changed on disk: its size or mtime differs from what is
        stored, or is the -1 that asks for it to be looked at again.
        Without this, a Force Full Rescan after an update that changes how
        tracks are read would forget the answers of every file.
      • Its tracks differ from the stored ones, comparing what an answer is
        keyed by plus the language, which a replacement can change while
        everything else stays the same. Remuxarr's own changes never get
        here: a job, a revert and the AC3 forge each probe the file they
        wrote and store its tracks (replace_track_rows), so those match.
        The forge leaves the stored size and mtime as they were, and every
        revert and dismissal writes the -1, so the first test alone would
        have caught them.

    A replacement whose tracks are the same in every one of those fields
    keeps its answers: nothing on record tells it apart from the file that
    was answered for.
    """
    if media.size == size and abs(media.mtime - mtime) < 1.0:
        return False
    stored = [_track_to_dict(t) for t in
              db.query(Track).filter(Track.file_id == media.id)]
    return _track_shapes(stored) != _track_shapes(probed)


def _load_track_answers(media_file: MediaFile, attr: str) -> dict[str, str]:
    """
    The stored answers of one column, exactly as held: descriptor -> answer.

    For writers, which merge a new answer in and write the column back.
    Readers want resolve_track_answers on top of this.
    """
    value = getattr(media_file, attr)
    if not value:
        return {}
    try:
        raw = json.loads(value)
        return {str(k): v for k, v in raw.items()}
    except (ValueError, AttributeError, TypeError):
        logger.warning(
            "Invalid %s JSON for file %d — ignoring", attr, media_file.id
        )
        return {}


def _load_subtitle_overrides(media_file: MediaFile, tracks: list[dict]) -> dict[int, str]:
    """
    MediaFile.subtitle_overrides, resolved against `tracks` into the
    dict[int, str] keyed by stream_index that analyze_file() takes.

    The three loaders were one shared parser while all three columns were
    keyed by stream_index. They are thin wrappers over the same pair of
    helpers now, for the same reason: every call site keeps its own name.
    """
    return resolve_track_answers(
        _load_track_answers(media_file, "subtitle_overrides"), tracks)


def _load_audio_language_overrides(media_file: MediaFile, tracks: list[dict]) -> dict[int, str]:
    """MediaFile.audio_language_overrides, resolved the same way."""
    return resolve_track_answers(
        _load_track_answers(media_file, "audio_language_overrides"), tracks)


def _load_subtitle_language_overrides(media_file: MediaFile, tracks: list[dict]) -> dict[int, str]:
    """Subtitle counterpart to _load_audio_language_overrides above."""
    return resolve_track_answers(
        _load_track_answers(media_file, "subtitle_language_overrides"), tracks)


def untimed_bframes_for(path: str, container: str | None, tracks: list[dict]) -> bool | None:
    """
    Whether an AVI's or a WMV's video has B-frames a conversion to MP4 would
    show at the wrong times, for analyze_file's has_untimed_bframes: any
    B-frames in H.264 or HEVC, or in a WMV's MPEG-4 or MPEG-2 too
    (probe.has_reordered_frames), and packed ones in an AVI's MPEG-4 Part 2
    (probe.is_packed_divx). A Matroska whose film is stored as an AVI stores
    it (mkvtoolnix.stored_as_in_avi) is read as an AVI. Read from the file,
    like fast start, wherever a decision is made: one short read of the start
    of its video, or of a Matroska's header. None for any other file, which
    is all the decision needs: it is read only where it stops a conversion to
    MP4 doing harm.
    """
    kind = (container or "").lower()
    codecs = [(t.get("codec") or "").lower() for t in tracks if t.get("track_type") == "video"]
    if kind == "mkv" and stored_as_in_avi(path):
        # Its film is its first video track, and both readers below read that.
        kind, codecs = "avi", codecs[:1]
    untimed = {"avi": UNTIMED_IN_AVI, "wmv": UNTIMED_IN_WMV}.get(kind)
    if untimed is None:
        return None
    if not untimed.keys().isdisjoint(codecs):
        return has_reordered_frames(path, app_settings.FFPROBE_PATH)
    if "mpeg4" in codecs:
        return is_packed_divx(path, app_settings.FFMPEG_PATH)
    return None


def ordered_chapters_for(path: str, container: str | None) -> bool | None:
    """
    Whether a Matroska file's chapters set the order it plays in
    (mkvtoolnix.has_ordered_chapters), for analyze_file's
    has_ordered_chapters. Read from the file wherever a decision is made,
    as untimed_bframes_for is, so nothing stored has to be brought up to date:
    a few short reads of its header. None for any other container.
    """
    if (container or "").lower() != "mkv":
        return None
    return has_ordered_chapters(path)


def unlabelled_tracks_for(path: str, container: str | None, to_the_end: bool = False) -> str:
    """
    What a TS holds of a Blu-ray without saying so, for analyze_file's
    unlabelled_tracks (unlabelled_tracks.unlabelled_bluray_tracks, which says
    what to_the_end costs and when). Read from the file wherever a decision is
    made, as untimed_bframes_for is. "" for any other container.
    """
    if (container or "").lower() != "ts":
        return ""
    return unlabelled_bluray_tracks(path, to_the_end)


def _file_info_for(media_file: MediaFile, folder_entries: list[str] | None = None) -> dict:
    """
    The file-level input to analyze_file(), from the stored row.

    The only place it is built. There were three — here, the worker at job
    pickup, and queue.py's re-evaluations — each a hand-written dict of the
    same keys. When the font gate added font_attachments it reached none of
    them: the count was probed and then dropped, so the gate never fired in
    production, while every test of it passed on dicts built by hand. A new
    key goes here and nowhere else.

    From the row rather than a probe because two of the three callers have
    only the row. The scanner writes the row from its probe first, so all
    three see the same values.

    folder_entries is the one key read from disk: what is beside the file
    now, so a subtitle is never extracted onto a name that already holds
    one (existing_srt_handling). Read at each decision rather than stored,
    because Bazarr can add a file at any time and the decision a job runs
    is the one made at pickup. Handed in by a caller that read it before
    writing (probe_ahead).
    """
    return {
        "path":             media_file.path,
        "original_language": media_file.original_language,
        "container":        media_file.container,
        "video_codec":      media_file.video_codec,
        "font_attachments": media_file.font_attachments,
        "recording_signs":  media_file.recording_signs,
        "dolby_vision":     media_file.dolby_vision,
        "mp4_lost_tags":    (None if media_file.mp4_lost_tags is None
                             else json.loads(media_file.mp4_lost_tags)),
        "cover_art":        json.loads(media_file.cover_art or "[]"),
        "und_audio_threshold_acknowledged":
            media_file.und_audio_threshold_acknowledged,
        "folder_entries":   (_folder_entries(media_file.path) if folder_entries is None
                             else folder_entries),
    }


def _folder_entries(path: str) -> list[str]:
    """
    Every name in the folder holding `path`, as full paths. A folder that
    cannot be listed gives none, and is decided as though it were empty.
    """
    folder = os.path.dirname(path)
    try:
        return [os.path.join(folder, name) for name in os.listdir(folder)]
    except OSError:
        return []


def _track_to_dict(t: Track) -> dict:
    """
    Serialise a Track ORM row to the plain dict format consumed by
    analyze_file() and the decision engine.

    Single source of truth for this mapping — previously duplicated in
    worker.py (_load_job_data) and queue.py (resolve_subtitles, since
    replaced by _build_analysis_inputs). Both now call this function so any
    future Track field addition only needs to be made here.
    """
    return {
        "stream_index":        t.stream_index,
        "track_type":          t.track_type,
        "codec":               t.codec,
        "language":            t.language,
        "language_ietf":       t.language_ietf,
        "channels":            t.channels,
        "channel_layout":      t.channel_layout or "",
        "is_default":          t.is_default,
        "is_forced":           t.is_forced,
        "is_hearing_impaired": t.is_hearing_impaired,
        "is_dub":              t.is_dub,
        "title":               t.title,
    }


def replace_track_rows(db: Session, file_id: int, track_list: list[dict]) -> None:
    """
    Replace a file's stored Track rows with a freshly probed track list
    (probe.extract_tracks output). Does not commit.

    The one place they are written: by the scan (_process_file above), after
    a job (worker._finish_job), after a revert (revert_restore._apply) and
    after the AC3 forge rewrites a file in place (forge.finish_forge_job).
    The first three wrote the same columns out inline, so a column added to
    one had to be remembered in the others.
    """
    db.query(Track).filter(Track.file_id == file_id).delete()
    for td in track_list:
        db.add(Track(
            file_id        = file_id,
            stream_index   = td["stream_index"],
            track_type     = td["track_type"],
            codec          = td["codec"],
            language       = td["language"],
            language_ietf  = td.get("language_ietf"),
            channels       = td.get("channels"),
            channel_layout = td.get("channel_layout"),
            is_default          = td.get("is_default", False),
            is_forced           = td.get("is_forced", False),
            is_hearing_impaired = td.get("is_hearing_impaired", False),
            is_dub              = td.get("is_dub", False),
            title          = td.get("title"),
            # codec_long/raw_ffprobe/sample_rate/bit_rate deliberately NOT
            # populated — confirmed genuinely write-only (nothing in the
            # codebase ever reads them). Columns kept in the schema in
            # case a future feature wants them (raw_ffprobe especially,
            # for debugging), but there's no reason to spend the write
            # cost until something actually consumes them.
        ))


def _get_forged_ac3_audio_index(db: Session, file_id: int) -> int | None:
    """
    If this file has an AC3 forge job in any state where the added AC3
    track is (or should be treated as) present, return
    Ac3ForgeJob.audio_track_count — the 0-based audio-track-relative
    index the AC3 was appended at. analyze_file() uses this to leave
    that track out of the undefined-track count.

    Only whether this is None matters to the caller. Because the index
    is the position at ADD time, analyze_file locates the track by
    property instead — the last audio track, if it carries the forge
    shape — which is the same rule forge.resolve_forge_ac3_for_undo
    applies. See the exclusion block in analyze_file for why the stored
    position could never be uniquely right.

    Matched states — every one in which the AC3 physically exists:
      "success"      — AC3 added and present;
      "undo_pending" — removal queued, AC3 still present;
      "undo_failed"  — removal attempted and failed, AC3 still present;
      "processing" WITH is_undo=True — removal actively running. The
        moment the worker claims an undo job, claim_next_forge_job flips
        undo_pending → processing, but the AC3 remains in the file for
        the entire (potentially long) rewrite. A plain status list
        couldn't see this window: "processing" is ambiguous on its own
        (an ADD in flight means the AC3 does NOT exist yet), so the
        is_undo flag is what disambiguates. Without this, a scan landing
        mid-undo counted the forge track as an untagged track and could
        ask about a file this feature exists to exempt.

    Excluded: "pending"/"failed" and "processing" with is_undo=False
    (AC3 doesn't exist yet), "undone"/"cancelled" (AC3 already removed
    or never added) — nothing to exclude in any of them.

    Returns None if no such job exists, so analyze_file() falls back to
    its normal (unmodified) und-audio counting.
    """
    from sqlalchemy import and_, or_

    job = (
        db.query(Ac3ForgeJob)
        .filter(
            Ac3ForgeJob.file_id == file_id,
            or_(
                Ac3ForgeJob.status.in_(["success", "undo_pending", "undo_failed"]),
                and_(
                    Ac3ForgeJob.status == "processing",
                    Ac3ForgeJob.is_undo.is_(True),
                ),
            ),
        )
        .order_by(Ac3ForgeJob.created_at.desc())
        .first()
    )
    return job.audio_track_count if job else None


def _build_analysis_inputs(db: Session, media: MediaFile, *, lock: bool = False,
                           to_the_end: bool = False):
    """
    Build (file_info, tracks, analyze_file-kwargs) for deciding a stored
    MediaFile again from its Track rows. The worker decides a job from
    these at pickup (worker._load_job_data), and so do the review routes:
    an answer applied (queue._answer_subtitle_review), its preview
    (queue.preview_review_decisions) and the Ask again check
    (queue.ask_again_changes). A scan decides from the probe instead and
    builds its own (_process_file).

    One function because the copies drifted. Three near-identical inline
    copies in queue endpoints since replaced by /review/apply
    (resolve_subtitles, resolve_subtitles_bulk and approve_manual_review)
    were all missing has_faststart, which the scan and the worker both
    pass, so an MP4 in manual review whose only remaining work was
    add_faststart resolved to "no changes needed" and was skipped. The
    miss was sticky: the file's size and mtime never change on disk, so no
    delta scan re-evaluated it, and the file stayed un-optimised until a
    forced full rescan. A scan of the identical file would have queued it.
    Those three became this function in queue.py; the worker's copy, line
    for line the same, was folded into it when it moved here.

    With `lock` the answers are read again once the disk has been, holding
    SQLite's write lock from there to the caller's commit, for the reason and
    by the rule _process_file gives under "The answers as they are now".
    `media` was loaded before the worker's probe of the file, about half a
    second a job on a real library, and a language confirmed as correct in
    that time was asked about again until a re-check. One set in it was
    applied by a second job. An answered review locks for the same reason
    (queue._answer_subtitle_review), and puts its own answer in after this,
    as reading the stored ones again would undo it. The other callers do
    without: the preview and the Ask again check only read, and must not wait
    for a writer or keep one waiting.

    With `to_the_end` a TS with a track that does not say what it is is read
    whole where a sample does not tell (unlabelled_tracks_for). The worker asks
    for that, as nothing decides after it, and nobody waits for a page then.
    """
    # In stream order, as the scanner's probe gives them: analyze_file reads
    # position (the last audio track is the forge copy), and a job's FFmpeg
    # map follows the list.
    tracks_raw = (db.query(Track).filter(Track.file_id == media.id)
                    .order_by(Track.stream_index).all())
    tracks = [_track_to_dict(t) for t in tracks_raw]
    # Everything the disk is read for comes before the lock.
    folder_entries = _folder_entries(media.path)
    faststart = (
        is_faststart_mp4(media.path)
        if (media.container or "").lower() == "mp4"
        else None
    )
    untimed = untimed_bframes_for(media.path, media.container, tracks)
    ordered = ordered_chapters_for(media.path, media.container)
    unlabelled = unlabelled_tracks_for(media.path, media.container, to_the_end)
    if lock and _lock_if_unchanged(db, media):
        db.refresh(media, ANSWER_COLUMNS + CONFIRMATION_COLUMNS)
    file_info = _file_info_for(media, folder_entries)
    kwargs = dict(
        subtitle_overrides=_load_subtitle_overrides(media, tracks),
        audio_language_overrides=_load_audio_language_overrides(media, tracks),
        subtitle_language_overrides=_load_subtitle_language_overrides(media, tracks),
        has_faststart=faststart,
        has_untimed_bframes=untimed,
        has_ordered_chapters=ordered,
        unlabelled_tracks=unlabelled,
        forged_ac3_audio_index=_get_forged_ac3_audio_index(db, media.id),
    )
    return file_info, tracks, kwargs


