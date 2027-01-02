import hashlib
import json
import logging
import os
from datetime import datetime
from app.core.timeutil import utcnow

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, joinedload

from app.api.profiles_gate import needs_readable_profiles
from app.core import hard_links
from app.core.decision import SRT_CONVERTIBLE_SUBS, analyze_file
from app.core.hard_links import must_hold
from app.core.langcodes import regional
from app.core.plex import refresh_in_background
from app.core.profiles import ProfilesUnreadable, profile_name, settings_for
from app.core.setting_refs import mark
from app.core.scanner import (ANSWER_COLUMNS, CONFIRMATION_COLUMNS,
                              ScanStats, _build_analysis_inputs,
                              _clear_stale_status_records, _process_file,
                              _load_subtitle_overrides, _load_track_answers,
                              _lock_if_unchanged, _track_to_dict,
                              _upsert_language_flags, descriptors_by_stream,
                              forget_answers, probe_ahead)
from app.database.models import (
    AudioLanguageFlag, MediaFile, PlannedAction, QueueItem,
    SubtitleLanguageFlag, Track,
)
from app.database.session import get_app_settings, get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/queue", tags=["queue"])


# ── Shared helpers ─────────────────────────────────────────────────────────────

def _current_dry_run_mode(db: Session) -> bool:
    """
    Read the global dry_run_mode setting as it stands RIGHT NOW.

    Used whenever an item transitions back to "pending" for (re)processing
    via a user action (approve, resolve-subtitles, retry) — the item's
    is_dry_run flag must reflect the setting at the moment processing
    actually happens, not whatever the setting was when the item was
    originally queued by a scan. Otherwise an item queued during a dry-run
    scan stays a "dry run" forever, even after the user turns dry run off
    and explicitly approves/retries it for real processing.
    """
    return get_app_settings(db).get("dry_run_mode", False)


def _retry_with_reprobe(db: Session, item: QueueItem) -> dict:
    """
    Re-queue a failed / cancelled / dry-run item by deleting it and
    re-running the scanner's per-file evaluation with force_probe=True,
    OR re-evaluate a success / skipped item WITHOUT deleting its history
    record (surfaced in the UI as "RE-PROCESS" — see the delete guard
    below). Any exception from the re-evaluation is rolled back and
    reported as a 400 rather than a 500 (see the try/except below).

    Why re-probe on retry?
    -----------------------
    A "failed" item's planned actions (and the Track rows they were derived
    from) were computed from the LAST probe of the file. If the failure was
    caused by something the decision engine or FFmpeg command builder
    mishandled — e.g. an embedded cover-art stream being mapped as a second
    video track — simply flipping status back to "pending" re-runs the
    exact same (broken) plan and fails identically, even after the
    underlying bug has been fixed. Re-probing picks up:

      • Application bugfixes (corrected track extraction, decision logic, …)
      • Settings changes made since the original scan
      • Any on-disk changes to the file itself

    If re-probing determines no action is needed at all (e.g. the file is
    now fully compliant), no new QueueItem is created — that is itself a
    valid and correct outcome of "retry".
    """
    media = item.media_file
    if not media:
        raise HTTPException(404, "Associated media file not found")
    if not os.path.exists(media.path):
        raise HTTPException(400, f"File no longer exists on disk: {media.path}")

    if item.status == "dry_run":
        # "Process Now". With Dry Run on, the worker would make another
        # preview of it at pickup (worker._load_job_data), so the preview was
        # deleted, an identical one took its place, and the reply said
        # re-queued. Refused instead, before anything is deleted. The button
        # is greyed out then; this is for a page that has not heard of the
        # change, another tab's say.
        if _current_dry_run_mode(db):
            raise HTTPException(
                409, f"{mark('Dry Run Mode')} is on. Turn it off to process "
                     f"this file.")
        dry_run = False
    else:
        # failed / cancelled / success / skipped — honor dry_run_mode as
        # it stands NOW.
        dry_run = _current_dry_run_mode(db)

    file_path        = media.path
    file_id          = media.id
    # Preserve arr IDs so the notification chain fires after the re-processed
    # job completes — Sonarr/Radarr run RescanSeries/RescanMovie, which tells
    # Plex the file changed.  Both are None for manually-scanned files, in
    # which case the notification is simply skipped as normal.
    sonarr_series_id = item.sonarr_series_id
    radarr_movie_id  = item.radarr_movie_id

    # Delete only STALE ATTEMPTS (failed / cancelled / dry-run previews) —
    # the re-probe below replaces them with a fresh item if one is needed.
    # A success or skipped item is a COMPLETED EVALUATION and a terminal
    # history record (a success row also carries real bytes-saved /
    # output-size stats), surfaced in the UI as "RE-PROCESS" rather than
    # "RETRY": re-evaluate the file WITHOUT erasing that record.
    # Previously every status was deleted unconditionally, so
    # re-processing an already-compliant success — the common case, since
    # the file is compliant *because* it succeeded — destroyed the
    # history row and its stats and created nothing to replace it.
    # Preserving is safe: _process_file's queue path clears only
    # ("skipped", "manual_review") stale records, never "success", so a
    # kept success row survives a re-probe that queues new work (yielding
    # two legitimate history rows for two operations), and a kept skipped
    # row is updated in place by the skip path.
    # Read the file before the stale attempt is deleted below. The delete
    # opens a write transaction and _process_file probed inside it, so every
    # other write in the app waited for ffprobe, and past the engine's 30 s
    # busy timeout failed (scanner.probe_ahead; apply_answers's comment has
    # what was measured). The re-process path deletes nothing and is read
    # here as well: one probe either way.
    probed = probe_ahead(file_path)

    preserve_completed_record = item.status in ("success", "skipped")
    if not preserve_completed_record:
        # Removes the stale item and its PlannedActions via cascade.
        db.delete(item)
        db.flush()

    app_cfg = get_app_settings(db)
    stats   = ScanStats()
    try:
        _process_file(
            db, file_path, app_cfg,
            force_probe      = True,
            dry_run          = dry_run,
            stats            = stats,
            sonarr_series_id = sonarr_series_id,
            radarr_movie_id  = radarr_movie_id,
            probed           = probed,
        )
    except Exception as exc:
        # Same failure class retry_all_failed guards against per-item
        # (e.g. the ValueError decision.py raises for genuinely unknown
        # container info). The bulk sibling collects these and continues;
        # a single explicit retry instead surfaces the reason directly.
        # Without this the exception propagated as an unhandled 500 with
        # no indication of what went wrong — and, for a stale attempt,
        # left the item already deleted above. Roll back so a failed
        # retry never destroys the item it was meant to re-queue, then
        # report the reason.
        logger.exception("Retry failed for %s", file_path)
        db.rollback()
        raise HTTPException(400, f"Retry failed: {exc}") from exc

    # A file it cannot stat or probe is logged and returned from, before
    # anything is written. The item deleted above was then committed below,
    # and the reply said the file needed no further action: the failure was
    # gone from Failed with nothing in its place. Kept instead, as the
    # exception above keeps it, and the reason is in the log.
    if stats.errors:
        db.rollback()
        raise HTTPException(
            400, "Retry failed: could not re-read the file — see the log for details")

    # Every other way _process_file returns has committed already, so this
    # changes nothing today. It is what makes the deletion above stick on a
    # path added later without a commit of its own.
    db.commit()

    new_item = (
        db.query(QueueItem)
        .filter(QueueItem.file_id == file_id)
        .order_by(QueueItem.created_at.desc())
        .first()
    )
    if new_item and new_item.status in ("pending", "manual_review"):
        return _serialize(new_item, include_actions=True)

    media_after = db.get(MediaFile, file_id)
    return {
        "success": True,
        "message": "File re-evaluated — no further action needed.",
        "media_status": media_after.status if media_after else None,
    }


def _force_rescan(media: MediaFile) -> None:
    """
    Make the next delta scan re-probe this file, whatever its bytes say.

    A delta scan compares the stored size and mtime against what is on disk
    and skips anything unchanged. Every path that retires a file WITHOUT
    touching it therefore has to invalidate that stamp, or the file is never
    re-evaluated: its bytes are identical to what was stamped, the scan
    returns immediately, and analyze_file is never called again until
    something genuinely edits the file on disk.

    That has been fixed twice already, once in clear_pending and once in
    cancel_item, and the two fixes were separate copies of these two lines.
    Clearing an acknowledgement is the third caller, so it is a function now
    rather than a third copy to keep in step.

    Deliberately does not set status: the callers disagree about it
    ("skipped" for a cancelled item, untouched for a cleared
    acknowledgement) and folding it in here would make this do two things.
    """
    media.size  = -1
    media.mtime = -1.0


def _apply_decision_to_item(db: Session, item: QueueItem, media: MediaFile,
                             decision, links: int | None = None) -> None:
    """
    Apply a freshly-computed decision to a manual-review item: it stays in
    review, or becomes skipped or pending. Called by _answer_subtitle_review,
    which /review/apply runs for each file answered. The single-item and bulk
    resolve endpoints and approve_manual_review that once held three copies
    of this block are gone.

    Does NOT commit — the caller controls the transaction: /review/apply
    commits per file, so one bad file cannot roll back earlier successes.
    links is the file's link count, for must_hold, which the caller reads
    before it takes SQLite's write lock.

    Leaving review, the file's other skipped and review rows are cleared, as
    the scanner clears them before recording either outcome and as pickup
    does (worker._clear_leftover_rows). An earlier skipped row was left
    beside the answered one, and History listed the file under Skipped while
    it was queued, or twice under Skipped. The item itself is kept: it is the
    review row being moved.

    Carries two fixes the three copies had let diverge:
    • _upsert_language_flags runs for the skipped and pending outcomes —
      previously the endpoints computed decision.audio/subtitle_language_
      mismatch and then discarded them, so a skipped file with a mismatch
      never appeared in Language Review, and a resolved file's stale flag
      never got cleared (the worker covers pending items at pickup, but
      nothing covered skipped). Deliberately placed AFTER the
      manual_review early-return, mirroring scanner.py's ordering: a
      manual_review decision returns before mismatch detection ever runs,
      so its mismatch fields are always None, and calling the helper for
      that outcome would incorrectly CLEAR valid existing flags.
    • completed_at is stamped on the skipped transition, matching
      scanner's skip path — without it these rows sorted to the bottom
      of the Skipped tab (ORDER BY completed_at DESC puts NULLs last)
      and rendered "—" timestamps.
    """
    if decision.is_manual_review:
        # Still unresolved (or a different gate fired) — stay in review.
        item.reason = decision.reason
        item.review_subtitles = (
            json.dumps(decision.flagged_subtitles) if decision.flagged_subtitles else None
        )
        # Which gate fired, so the Review page and /review/apply do not have
        # to work it out from review_subtitles — see QueueItem.review_reason.
        item.review_reason = decision.review_reason
        return

    _upsert_language_flags(db, media, decision)
    _clear_stale_status_records(db, media.id, ("skipped", "manual_review"),
                                keep_id=item.id)

    if not decision.should_process:
        item.status = "skipped"
        item.reason = decision.reason
        item.review_subtitles = None
        item.review_reason = None
        item.completed_at = utcnow()
        media.status = "skipped"
        return

    # Changes are needed — move to the normal queue with fresh planned actions
    db.query(PlannedAction).filter(PlannedAction.queue_item_id == item.id).delete()
    item.status = "pending"
    item.reason = decision.reason
    item.review_subtitles = None
    item.review_reason = None
    # Honor dry_run_mode as it stands NOW, not as it was when the file
    # was originally scanned.
    item.is_dry_run = _current_dry_run_mode(db)
    item.held_for_links = must_hold(get_app_settings(db), media.path,
                                    item.is_dry_run, links)
    if item.held_for_links:
        item.is_new_file = False
    media.status = "queued"
    db.flush()
    for i, action in enumerate(decision.actions):
        db.add(PlannedAction(
            queue_item_id    = item.id,
            order            = i,
            action_type      = action.action_type,
            description      = action.description,
            track_type       = action.track_type,
            stream_index     = action.stream_index,
            target_language  = getattr(action, "target_language", None),
        ))


# ── Endpoints ──────────────────────────────────────────────────────────────────

@router.get("/")
def list_queue(db: Session = Depends(get_db)):
    """
    Everything waiting (the queue panel): what runs next, then the files
    waiting for a person on the Review page, then those held for their hard
    links. The last two are not what runs next. A review comes before a held
    file because it waits on whoever is looking at the screen, where a held
    file waits on a download.

    Language Review questions are not here: they hold nothing back, as the
    file goes through its job whether or not they are answered
    (AudioLanguageFlag's docstring).

    Each row's file is loaded with the list. _serialize reads it for every
    row, and loaded one row at a time it was a query per row: 2,000 files in
    review took 860 ms a request, 155 ms with the join. The dashboard asks
    for this list again during scans and on every job that starts or ends,
    and files in review stay listed until they are answered.
    """
    waits_for = case(
        (QueueItem.status == "manual_review", 1),
        (QueueItem.held_for_links.is_(True), 2),
        else_=0,
    )
    items = (
        db.query(QueueItem)
        .options(joinedload(QueueItem.media_file))
        .filter(QueueItem.status.in_(["pending", "processing", "manual_review"]))
        .order_by(waits_for,
                  QueueItem.priority.asc(), QueueItem.created_at.asc())
        .all()
    )
    return [_serialize(item) for item in items]


@router.get("/active")
def get_active(db: Session = Depends(get_db)):
    """All currently-processing items (active panel of the UI)."""
    items = (
        db.query(QueueItem)
        .filter(QueueItem.status == "processing")
        .order_by(QueueItem.started_at.asc())
        .all()
    )
    return [_serialize(item, include_actions=True) for item in items]


def _review_heading(path: str, scan_paths: list[str]) -> str:
    """
    What a card calls the folder its files are in.

    Derived from the path, never parsed out of the filename. The longest
    matching scan path wins, so adding a broader library root later does not
    silently rewrite every heading: with /media and /media/tv both configured,
    a file under /media/tv is named relative to /media/tv.

    Matched by whole path components, so /media/tv is not a root for
    /media/tvshows.

    A file under no scan path at all — webhooks do not check them, and
    scanner.find_orphaned_media_files reports rows outside every one of them —
    falls back to the last two segments of its folder. That names the folder
    without asserting a root nobody configured, at the cost of a film under an
    unconfigured folder reading "movies / The Movie".

    Display only. Grouping always keys on the full directory, so two folders
    that render the same heading never merge.
    """
    parent = os.path.dirname(path)
    roots = [r.rstrip(os.sep) for r in scan_paths if r]
    matching = [r for r in roots
                if parent == r or parent.startswith(r + os.sep)]
    if matching:
        root = max(matching, key=len)
        relative = parent[len(root):].strip(os.sep)
        # A file sitting directly in its library root has nothing relative to
        # show, so the root's own folder name is the most it can be called.
        parts = relative.split(os.sep) if relative else [os.path.basename(root)]
    else:
        parts = [p for p in parent.split(os.sep) if p][-2:]
    return " / ".join(parts)


def _shown_region(entry: dict) -> str | None:
    """
    The region or script a review card shows beside a flagged subtitle's
    language (es-419, zh-Hant), read from the BCP 47 language its file
    records for it; None when that says nothing more than the language.

    Only a tag langcodes.regional() calls regional. mkvmerge writes a bare
    one ("en", "es") on the tracks of a file it writes, which would only
    repeat the language beside it, and a file FFmpeg wrote, an MP4, or a
    review raised before its entries recorded the tag has none ("", None,
    or no key at all).
    """
    tag = entry.get("language_ietf") or ""
    return tag if regional(tag) else None


def _flagged_signature(flagged: list[dict], font_attachments: int | None):
    """
    What makes two files the same question.

    The flagged tracks in stream order as (codec, language, forced, reason),
    with the region the card shows where it shows one (_shown_region), plus
    the file's font count, which decides whether keeping a styled track
    costs the styling. Episodes 1-10 carrying jpn ass + eng ass and 11-12
    also carrying a PGS commentary are two questions, and one card cannot
    offer a toggle for a track half its files do not have.

    The region for the reason the language is here, and because the card
    shows it. Two episodes carrying an es-419 and an es-ES subtitle in
    opposite order were one card, so a Keep on its first track kept Latin
    American Spanish in one file and Spain's in the other, and a label on
    that track would have been wrong for half the files.

    Not the track descriptor answers are stored against (scanner.py). That
    one leaves language out, because language gets corrected, and includes
    the title, because it identifies a track within its own file. Here
    language is exactly what makes two cards different questions, and titles
    vary per episode — including them would split a season into one card per
    file.
    """
    return (
        tuple((t.get("codec"), t.get("language"), bool(t.get("is_forced")),
               t.get("reason"))
              # Added only where there is one, so a card without a region
              # keeps the key it had before regions counted: the page keeps
              # a card's staged answers under its key (_card_key).
              + ((region,) if (region := _shown_region(t)) else ())
              for t in flagged),
        font_attachments or 0,
    )


def _card_key(directory: str, signature) -> str:
    """
    The card's identity: the same (directory, signature) pair the page is
    grouped by, and nothing else.

    It used to be the card's position plus its directory. Position is not
    identity. Two questions in one folder were told apart only by where they
    sat in the list, so when one of them was answered — in another tab, on
    another device — the next load gave its key to the other. The page
    stages answers under this key and appends pages without clearing them,
    so a choice made on one card could arrive on a different card in the
    same folder, and nothing on the server could tell: the answers still
    named the right streams for that file, just not the right choice. A
    subtitle kept on one card could be deleted on another.

    Hashed so that it stays short and opaque. The page never reads anything
    out of it, and a readable key would invite something to start.
    """
    raw = json.dumps([directory, signature], separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@router.get("/review/groups")
def list_review_groups(limit:  int = Query(default=25, ge=1, le=200),
                       offset: int = Query(default=0, ge=0),
                       db: Session = Depends(get_db)):
    """
    Files waiting in review, grouped into the cards the Review page shows,
    and paged by card.

    A backlog is thousands of files and a handful of questions: one release
    of one show is one question asked about twelve files. Paging by file
    would put a page boundary through the middle of a card, which cannot be
    rendered honestly — the count would be of what happened to fit.

    Grouped by directory and flagged-track signature; see _flagged_signature.
    Each group carries every one of its files, with the stream numbers that
    file has for each track slot the card shows. The slots are shared, the
    numbers are not: the same question in two files can sit at different
    stream indices, which is why the apply endpoint takes answers per file.

    Rows with no flagged tracks are not on this page. It asks one thing —
    which tracks that block MP4 to keep — and a row with nothing flagged is
    not that question.

    Grouped in Python rather than SQL: the flagged tracks are a JSON column,
    so a signature in SQL means JSON functions for no gain at this size. It
    reads the waiting rows once per request, which is a few thousand small
    rows on a page nobody loads in a loop.
    """
    rows = (
        db.query(QueueItem.file_id, QueueItem.review_subtitles,
                 MediaFile.path, MediaFile.filename, MediaFile.font_attachments,
                 MediaFile.size, MediaFile.mtime)
        .join(MediaFile, QueueItem.file_id == MediaFile.id)
        .filter(QueueItem.status == "manual_review",
                QueueItem.review_subtitles.isnot(None))
        .order_by(MediaFile.path.asc())
        .all()
    )

    scan_paths = get_app_settings(db).get("scan_paths") or []
    groups: dict = {}
    for file_id, flagged_json, path, filename, fonts, size, mtime in rows:
        try:
            flagged = json.loads(flagged_json)
        except (ValueError, TypeError):
            continue
        if not flagged:
            continue

        directory = os.path.dirname(path)
        signature = _flagged_signature(flagged, fonts)
        key = (directory, signature)
        group = groups.get(key)
        if group is None:
            group = groups[key] = {
                "key":          _card_key(directory, signature),
                "heading":      _review_heading(path, scan_paths),
                "directory":    directory,
                "font_attachments": fonts or 0,
                # The slots the card puts one set of choices on. Titles are
                # this file's: they are not part of the signature, so files
                # in one group can name the same track differently. The
                # region is every file's, as the signature holds it.
                "tracks": [
                    {"codec":     t.get("codec"),
                     "language":  t.get("language"),
                     "is_forced": bool(t.get("is_forced")),
                     "reason":    t.get("reason"),
                     "title":     t.get("title"),
                     "region":    _shown_region(t)}
                    for t in flagged
                ],
                "files": [],
            }
        group["files"].append({
            "file_id":  file_id,
            "filename": filename,
            "path":     path,
            # One stream number per track slot above, in the same order.
            "streams":  [t.get("stream_index") for t in flagged],
            # The file as last probed. A re-probe of a file that changed on
            # disk rewrites both, so the page can tell a card whose file was
            # replaced — same path, same subtitle layout, different audio —
            # from one that is as it was, and work its outcome line out
            # again rather than keep a sentence about the old file.
            "size":     size,
            "mtime":    mtime,
        })

    ordered = list(groups.values())
    for group in ordered:
        group["file_count"] = len(group["files"])
    return {
        "groups":      ordered[offset:offset + limit],
        "total_groups": len(ordered),
        "total_files":  sum(g["file_count"] for g in ordered),
    }


class ReviewFileDecision(BaseModel):
    file_id: int
    # Maps stream_index -> "keep" | "remove" | "extract", for every flagged
    # track of that file. See apply_review_decisions.
    answers: dict[int, str]


class ReviewApplyRequest(BaseModel):
    files: list[ReviewFileDecision] = []
    skips: list[int] = []


def _flagged_entries(item: QueueItem) -> dict[int, dict]:
    """The item's flagged tracks, as the page was shown them, by stream."""
    if not item.review_subtitles:
        return {}
    try:
        return {t["stream_index"]: t for t in json.loads(item.review_subtitles)}
    except (ValueError, TypeError, KeyError):
        return {}


def _flagged_streams(item: QueueItem) -> set:
    """
    The streams an item is flagged for, as the page was shown them.

    Answers have to name exactly this set. A file re-probed since then has a
    different one, which means the card the user answered described tracks
    this file may not have any more.
    """
    return set(_flagged_entries(item))


PREVIEW_FILE_LIMIT = 500


@router.post("/review/preview", dependencies=[Depends(needs_readable_profiles)])
def preview_review_decisions(body: ReviewApplyRequest, db: Session = Depends(get_db)):
    """
    What the staged answers would do to each file, without doing any of it.

    The card's outcome line cannot be worked out from the answers alone.
    Keeping a track holds a file as MKV, but so does DTS audio, and a file
    whose container is already MP4 converts to nothing at all: checked
    against the engine, the rule "any keep means it stays MKV" was wrong for
    six of seven files. Only analyze_file knows, so the answer comes from
    analyze_file.

    Returns per file the container it is in, the container it would end in
    (null when the file would not be processed at all), whether it would be
    processed, whether it would still be waiting in review, and whether
    anything other than its subtitles keeps it out of MP4. The sentence
    on the card is built from that, plus the counts of kept, removed and
    extracted tracks, which the page already has because it staged them.

    Writes nothing. The staged answers are merged into a copy of the file's
    stored answers and handed to the engine as an argument; the file's row
    is not touched and nothing is committed.

    An answer that could never be carried out is refused here rather than at
    Apply, through the same checks Apply uses, so a card can say so while
    the user is still choosing. Files with nothing waiting in review, or
    whose flagged tracks have changed since the page was served, are
    reported the same way Apply reports them.

    Capped at PREVIEW_FILE_LIMIT files, because this costs a decision per
    file — a couple of queries, and for an MP4 source a small read to see
    whether it is already fast-start. That read is kept rather than guessed
    at: without it the engine plans a fast-start pass for a file that
    already has one, and the card would promise work that is not needed. The
    page previews the card being edited, not the whole backlog.

    Skips are not previewed. A skipped file has no outcome to compute, and
    the page knows what it staged.
    """
    if len(body.files) > PREVIEW_FILE_LIMIT:
        raise HTTPException(
            400,
            f"Too many files to preview at once: {len(body.files)} "
            f"(limit {PREVIEW_FILE_LIMIT}). Preview one card at a time.")

    outcomes: list[dict] = []
    errors: list[dict] = []
    app_cfg = get_app_settings(db)

    for entry in body.files:
        item = (
            db.query(QueueItem)
            .filter(QueueItem.file_id == entry.file_id,
                    QueueItem.status == "manual_review")
            .order_by(QueueItem.created_at.asc())
            .first()
        )
        if item is None:
            errors.append({
                "file_id": entry.file_id,
                "error": "No file waiting in review — it may have been "
                         "answered or re-scanned already",
            })
            continue

        media = item.media_file
        flagged = _flagged_streams(item)
        if flagged != set(entry.answers):
            errors.append({
                "file_id": entry.file_id,
                "error": "The tracks flagged for this file have changed since "
                         "it was shown — nothing can be previewed for it",
            })
            continue

        try:
            _refuse_impossible_answers(db, item, media, entry.answers)
        except ReviewAnswerRefused as refused:
            errors.append({"file_id": entry.file_id, "error": str(refused)})
            continue

        file_info, tracks, kwargs = _build_analysis_inputs(db, media)
        # The staged answers on top of whatever this file already had
        # answered, as an argument. Nothing is written.
        kwargs["subtitle_overrides"] = {
            **kwargs["subtitle_overrides"], **entry.answers}
        decision = analyze_file(file_info, tracks, settings_for(app_cfg, media.path),
                                **kwargs)

        outcomes.append({
            "file_id":           entry.file_id,
            "current_container": (media.container or "").lower() or None,
            "target_container":  decision.target_container,
            "will_process":      decision.should_process,
            "still_in_review":   decision.is_manual_review,
            # Whether anything other than these subtitles keeps the file out
            # of MP4, so the card can say "delete it and this converts" only
            # when that is true.
            "blocked_beyond_subtitles": decision.mp4_blocked_beyond_subtitles,
        })

    return {"outcomes": outcomes, "errors": errors}


@router.post("/review/apply", dependencies=[Depends(needs_readable_profiles)])
def apply_review_decisions(body: ReviewApplyRequest, db: Session = Depends(get_db)):
    """
    Apply a page's worth of subtitle-review decisions in one call: the files
    answered, and the files skipped.

    Files are named by file_id, not by queue item. The decision has always
    been about the file — subtitle_overrides lives on MediaFile, and the
    item is only the current evaluation of it — and item ids do not survive
    staging: answering an audio language deletes a file's items and re-runs
    the scan path, which creates a new one. Anime routinely has both an
    audio and a subtitle question, so that is a normal thing to happen
    between a page loading and its Apply. Each file is resolved to its
    current manual_review item here instead.

    Returns an outcome per file — the status it landed on, its reason, and
    whether the job that follows is a dry run — plus refusals. One summary
    is built from that, rather than a toast per file.

    Answers have to name exactly the tracks the file is flagged for. A file
    re-probed since the page was served has a different set, which means the
    card the user answered described tracks this file may not have any more;
    applying part of it would record answers for a question nobody was
    asked. That file is reported and left alone.

    Committed per file, for the reason retry_all_failed and the language
    apply share: with a page of decisions, one refusal must not roll back
    the files already applied.

    Each file is looked up, decided and saved under SQLite's write lock. The
    page has a second Apply, for the languages, and nothing keeps the two
    from working through the same files at once. The language one replaces a
    file's review row, and a save of the row read before that failed the
    whole request with a server error: on the real server, in 3 of 20 times
    both were pressed for the same 20 films, with 3 to 14 of them left in
    review. A file answered in another tab, and already being processed, went
    back in the queue as its job ran.

    Everything here is a row change, so there is no dry-run guard. A dry run
    is about what a job writes to disk, and the decision this records is
    what a later job — dry run or not — will act on.
    """
    outcomes: list[dict] = []
    errors: list[dict] = []
    left_alone: list[str] = []

    # Whole-request validation first, before anything is written: a choice
    # this endpoint does not have, or a file both answered and skipped, is a
    # caller that has built the request wrong rather than one file's problem.
    for entry in body.files:
        for stream_index, choice in entry.answers.items():
            if choice not in ("keep", "remove", "extract"):
                raise HTTPException(
                    400,
                    f"Invalid choice for file {entry.file_id} stream "
                    f"{stream_index}: {choice!r} (expected 'keep', 'remove' "
                    f"or 'extract')")
    both = sorted({e.file_id for e in body.files} & set(body.skips))
    if both:
        raise HTTPException(
            400,
            f"Answered and skipped in the same request: "
            f"{', '.join(str(i) for i in both)}")

    def _save(item: QueueItem, first_seen: bool) -> None:
        # The reply first: once the lock is let go of, the language Apply can
        # delete the row, and reading it then fails the request.
        if left_alone_after_review(item, first_seen) and item.media_file:
            left_alone.append(item.media_file.path)
        outcomes.append({
            "file_id":    item.file_id,
            "status":     item.status,
            "reason":     item.reason,
            "is_dry_run": item.is_dry_run,
        })
        db.commit()

    for entry in body.files:
        try:
            _save(*_answer_subtitle_review(db, entry.file_id, entry.answers))
        except ReviewAnswerRefused as refused:
            db.rollback()
            errors.append({"file_id": entry.file_id, "error": str(refused)})

    for file_id in body.skips:
        try:
            item = _review_item(db, file_id, lock=True)
        except ReviewAnswerRefused as refused:
            db.rollback()
            errors.append({"file_id": file_id, "error": str(refused)})
            continue
        _cancel_item_row(item)
        _save(item, item.is_new_file)

    # After every commit, so a slow or absent Plex never holds up the answer.
    refresh_in_background(get_app_settings(db), left_alone, "review answers")
    return {"outcomes": outcomes, "errors": errors}


@router.get("/stats")
def queue_stats(db: Session = Depends(get_db)):
    """
    Quick counts for the UI header badges.

    Queue statuses come back at the top level keyed by status. The
    language-review backlog is nested under "language_review" rather than
    added as two more top-level keys, because it counts FLAG ROWS and not
    QueueItems: a caller walking this dict as a status map must not pick
    them up as though they were statuses.

    The UI adds the three together for the Review tab's badge, which makes
    it the sum of the Review page's three section counts: manual-review
    files, audio tracks and subtitle tracks still to answer. It is not a
    count of files. A file with two flagged tracks counts twice, and a
    file can be in manual review and carry language flags at once: a
    review decision is made before language detection runs, so the scan,
    the worker and the review answer all leave the file's flags alone
    rather than clear questions that still stand
    (tests/test_review_keeps_language_flags.py, and test_job_preflight for
    the worker).

    Counted in SQL rather than by loading rows: the caller wants a number,
    and the list endpoints that return the rows themselves are paginated,
    so their totals are not free to reuse here.
    """
    rows = (
        db.query(QueueItem.status, func.count(QueueItem.id))
        .group_by(QueueItem.status)
        .all()
    )
    # No "or 0" fallback: count() returns 0 on an empty table, never None,
    # so the fallback was unreachable — it survived mutation as an
    # equivalent, which is what flagged it as dead.
    audio = db.query(func.count(AudioLanguageFlag.id)).scalar()
    subtitle = db.query(func.count(SubtitleLanguageFlag.id)).scalar()
    return {
        **{status: count for status, count in rows},
        "language_review": {"audio": audio, "subtitle": subtitle},
    }


# ── Acknowledged undefined-audio thresholds ──────────────────────────────────
#
# DECLARED BEFORE /{item_id}, and it has to be. FastAPI matches in
# declaration order, so with these below it a GET of /api/queue/acknowledged
# is caught by /{item_id}, which tries to parse "acknowledged" as an int and
# returns 422. /active, /manual-review and /stats sit above it for the same
# reason. Note that the OpenAPI schema lists both routes either way — the
# path is registered, just unreachable — so only a real request finds this.
#
# Approving a threshold review set und_audio_threshold_acknowledged, and
# nothing ever set it back: one write site, True, and no route to False.
# The file was exempt from the gate for good. The Approve button is gone;
# Confirm correct in Audio Language Review is what sets it now.
#
# That matters more than a stray flag usually would. The Approve button used
# to say it would "process the file now, keeping every audio track", which
# was wrong whenever nothing else needed doing — the file was marked Skipped
# instead. So an unknown number of these acknowledgements were given on a
# false description, and until now there was no way to see them, let alone
# take one back.


class ClearAcknowledgedRequest(BaseModel):
    # Files, not queue items. The acknowledgement lives on MediaFile and
    # outlives every QueueItem the file has ever had, which is the whole
    # reason it is invisible.
    file_ids: list[int]


@router.get("/acknowledged")
def list_acknowledged(
    limit:  int = Query(default=50, ge=1, le=10000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    """
    Files whose undefined audio tracks the user has confirmed are correct
    as they are: Confirm correct on an untagged-track flag in Audio
    Language Review, or, from before, on a flag of the retired threshold or
    a past Approve on a review it raised while it still held files.

    Bounded like every other list in this codebase. There is no ceiling on
    how many files can carry this — it accumulates for the life of the
    library and nothing ever removes one — so an unbounded version would be
    the same mistake list_manual_review already carries.
    """
    base = db.query(MediaFile).filter(
        MediaFile.und_audio_threshold_acknowledged.is_(True)
    )
    total = base.count()
    rows = (
        base.order_by(MediaFile.path)
        .limit(limit)
        .offset(offset)
        .all()
    )
    return {
        "total": total,
        "files": [
            {
                "id":       m.id,
                "path":     m.path,
                "filename": m.filename,
                "status":   m.status,
            }
            for m in rows
        ],
    }


@router.post("/acknowledged/clear")
def clear_acknowledged(body: ClearAcknowledgedRequest,
                       db: Session = Depends(get_db)):
    """
    Take back an acknowledgement, so the file's undefined audio tracks are
    flagged again.

    Two steps, and the second is the one that is easy to forget. Clearing
    the column alone changes nothing a user can see: the file's bytes are
    untouched, so the next delta scan compares size and mtime, finds them
    identical, and never calls analyze_file. The acknowledgement would be
    gone from the database and the tracks would still never be flagged. So
    the scan stamp is invalidated too — the same pairing cancel_item needs,
    via the same helper.

    A job running for the file writes that stamp anew when it ends, having
    decided before this, and the tracks then stayed out of Review until a
    re-check. So the file is marked as well, for the worker to look at it
    again after the job (MediaFile.reevaluate_after_job). Marked whether or
    not a job is running: one can end between looking for it and this
    commit, and with none the next scan honours the mark and clears it.

    Only the undefined-audio answer is taken back. A language mismatch the user
    confirmed on the same file answers to its own switch and is untouched,
    which is why the two are kept apart.

    Otherwise the file returns on the next scan rather than immediately.
    That matches Skip, whose wording users already know, and avoids the
    queue-item surgery apply_answers needs to reprocess a file on the spot.

    Unknown ids are counted as misses rather than raising: this is driven by
    a multi-select whose list may have moved under the user, and failing the
    whole call because one row went stale would be worse than reporting it.
    """
    cleared = 0
    missing: list[int] = []
    for file_id in body.file_ids:
        media = db.get(MediaFile, file_id)
        if not media:
            missing.append(file_id)
            continue
        # Counted only when there was something to clear, so the number
        # describes work done rather than ids received.
        if media.und_audio_threshold_acknowledged:
            media.und_audio_threshold_acknowledged = False
            _force_rescan(media)
            media.reevaluate_after_job = True
            cleared += 1
    db.commit()
    logger.info("Cleared %d undefined-audio acknowledgement(s)", cleared)
    return {"cleared": cleared, "missing": missing}


@router.get("/{item_id}")
def get_queue_item(item_id: int, db: Session = Depends(get_db)):
    """Single item with full planned-action breakdown (modal detail view)."""
    item = db.get(QueueItem, item_id)
    if not item:
        raise HTTPException(404, "Queue item not found")
    return with_ask_again(db, item, _serialize(item, include_actions=True))


@router.delete("/")
def clear_pending(db: Session = Depends(get_db)):
    """
    Cancel all pending (not yet started) items.

    Also sets MediaFile.status = "skipped" for every affected file,
    matching cancel_item's single-item behavior — the previous version
    only bulk-updated QueueItem.status, never touching MediaFile.status,
    so files were left stranded at "queued" with no pending item behind
    them. That state didn't self-heal on its own: a delta scan sees
    unchanged size/mtime and returns early without re-evaluating, and
    _process_file's "queued"-status disambiguation only special-cases a
    latest item of dry_run, not cancelled — so the file stayed
    (incorrectly) marked "queued" until a forced full scan happened to
    touch it.

    Also resets size/mtime to the delta-scan sentinels, matching
    cancel_item — see its docstring for the full rationale. The
    frontend's copy for this action ("They re-appear on the next scan"
    — useActions.clearQueue) was false for delta scans without it.

    The files are chosen by the same pending items the second statement
    cancels, and written first. The driver starts a transaction only at the
    first write, so they used to be read before it: a job the worker
    claimed between that read and the cancel kept running, while its file
    was marked skipped with the sentinels, which a failed job then left in
    place. The first UPDATE takes SQLite's write lock until the commit, so
    a claim now waits until the clear has landed, and finds the job
    cancelled.
    """
    pending = select(QueueItem.file_id).where(QueueItem.status == "pending")
    db.query(MediaFile).filter(MediaFile.id.in_(pending)).update(
        {"status": "skipped", "size": -1, "mtime": -1.0},
        synchronize_session=False,
    )
    count = (
        db.query(QueueItem)
        .filter(QueueItem.status == "pending")
        # completed_at stamped for the same reason as cancel_item — see
        # its comment (NULLs sort last in the completed_at-DESC history).
        .update({"status": "cancelled", "completed_at": utcnow()})
    )
    db.commit()
    logger.info("Queue cleared: %d waiting job(s) cancelled", count)
    return {"cancelled": count}


@router.delete("/dry-run")
def clear_dry_run(db: Session = Depends(get_db)):
    """
    Remove all dry-run preview items.

    dry_run is a separate terminal status set by _finish_job — it is NOT
    "pending", so clear_pending() above never touches these. Without this
    endpoint there was no way to discard a dry-run batch the user reviewed
    and decided against; they'd sit in the History panel's Dry Run tab
    indefinitely (or until the same files got re-scanned, which overwrites
    them one at a time rather than clearing the batch).

    Deletes the QueueItem rows outright (rather than marking them
    cancelled) since a discarded preview has no ongoing significance to
    keep around — unlike a real cancelled job, there's no "this file used
    to be queued" history worth preserving.
    """
    items = db.query(QueueItem).filter(QueueItem.status == "dry_run").all()
    count = len(items)
    for item in items:
        if item.media_file:
            # Reset size/mtime to sentinel values (real files never have a
            # negative size or mtime) so the scanner's delta check in
            # _process_file — which compares ONLY size/mtime against the
            # current on-disk stat(), and has no awareness of .status at
            # all — cannot see them as "unchanged" and skip re-evaluation.
            #
            # Without this, a plain re-scan (force_probe=False) would see
            # the file's actual bytes are identical to what was stamped
            # during the dry-run probe and return immediately, never
            # calling analyze_file() again — so the cleared preview would
            # simply never reappear on any future scan until the file's
            # bytes genuinely changed on disk.
            _force_rescan(item.media_file)
            item.media_file.status = "skipped"
        db.delete(item)
    db.commit()
    logger.info("Dry-run previews cleared: %d", count)
    return {"cleared": count}


@router.delete("/{item_id}")
def cancel_item(item_id: int, db: Session = Depends(get_db)):
    """
    Cancel a specific pending or manual-review item.

    Resets the file's size/mtime to sentinel values — the same pattern
    clear_dry_run (above) and history's clear/delete endpoints use, and
    for the same reason: the scanner's delta check compares ONLY
    size/mtime against the on-disk stat(), so without the reset a
    cancelled file's unchanged bytes read as "nothing to do" and it is
    never re-evaluated by any delta scan. That directly contradicted
    the frontend's own copy for this action ("it will re-appear on the
    next library scan" — useActions.dismissQueueItem), which was only
    true for forced full scans. The sibling endpoints that faced the
    identical problem all reset the sentinels; this one and
    clear_pending were missed.

    For a manual_review item ("Skip" in the Review page) this means the
    review flag also resurfaces on the next DELTA scan — deliberately
    so: full scans already re-flag it (the underlying condition still
    holds), so this makes the two scan types consistent rather than
    changing what "skip" means. Lasting suppression has its own
    mechanism: Confirm correct in Audio Language Review sets
    und_audio_threshold_acknowledged, and CLEAR CONFIRMATION under
    Confirmed undefined-audio tracks on the Review page takes it back.
    """
    item = db.get(QueueItem, item_id)
    if not item:
        raise HTTPException(404, "Queue item not found")
    if item.status not in ("pending", "manual_review"):
        raise HTTPException(400, f"Cannot cancel item with status '{item.status}'")
    was_review = item.status == "manual_review"

    # The check above and the write are two moments. The driver starts a
    # transaction only at the first write, so the check reads whatever is
    # committed, and the worker could claim the job in between. The write
    # was by id alone and marked the running job cancelled: Cancel replied
    # success, the job ran anyway and its finish overwrote the row, and
    # while it ran History offered Retry and Dismiss on it, both of which
    # deleted the running job's row (Retry queuing a second job for the
    # file as well).
    #
    # So the status changes only while the job is still waiting, and a job
    # the worker has taken is refused as one already running at the check
    # is. This UPDATE holds SQLite's write lock until the commit, so nothing
    # changes the row before the rest of the transition lands with it. The
    # claim makes the same check from its side (worker._claim_next_locked).
    # A refusal needs no rollback: get_db closes the session, which rolls
    # back.
    #
    # The batch review endpoint's skips go through _cancel_item_row without
    # this: they look for the file's row with the lock already taken
    # (_review_item).
    still_waiting = (
        db.query(QueueItem)
        .filter(QueueItem.id == item.id,
                QueueItem.status.in_(("pending", "manual_review")))
        .update({QueueItem.status: "cancelled"}, synchronize_session=False)
    )
    if not still_waiting:
        db.refresh(item)
        raise HTTPException(400, f"Cannot cancel item with status '{item.status}'")

    _cancel_item_row(item)
    db.commit()
    # Only a review: cancelling a pending job leaves the file for the next
    # scan to queue again, and the job that follows tells Plex.
    if (was_review and left_alone_after_review(item, item.is_new_file)
            and item.media_file):
        refresh_in_background(get_app_settings(db), [item.media_file.path],
                              "a skipped review")
    return {"success": True}


@router.post("/retry-all", dependencies=[Depends(needs_readable_profiles)])
def retry_all_failed(db: Session = Depends(get_db)):
    """
    Re-queue every failed item in one call.

    Each item is re-probed with force_probe=True — the same behaviour as
    single-item retry — so the retry picks up any settings changes, code
    fixes, or on-disk changes since the original failure.

    Items whose source file no longer exists on disk are silently skipped
    rather than failing the whole operation.

    Failed only, not cancelled, although the Failed tab lists both. A
    cancelled row is something the user removed on purpose: Skip in Review
    and dismissing a queued item (cancel_item), Clear queue (clear_pending),
    and Abort (worker.abort_job). This endpoint used to re-queue those too,
    so one press put every skipped file back in Review and every cleared file
    back in the queue — the opposite of what was asked for each of them. A
    single cancelled row can still be retried from its detail window
    (history.retry_history_item), and all three of those functions reset the
    delta-scan sentinels, so the file is re-evaluated on the next scan either
    way.

    history_summary reports failed_only for the same reason: the Retry All
    button is gated on it, so a tab holding only cancelled rows does not
    offer a button that would do nothing.
    """
    items = (
        db.query(QueueItem)
        .filter(QueueItem.status == "failed")
        .all()
    )

    if not items:
        return {"retried": 0, "skipped": 0}

    app_cfg = get_app_settings(db)
    dry_run = _current_dry_run_mode(db)
    # One shared ScanStats across the loop instead of a throwaway per item.
    # "retried" previously counted every item _process_file did not raise on,
    # which is not the same thing as re-queued: the decision engine re-runs
    # with force_probe=True and may legitimately decide the file now needs no
    # work (skipped) or needs a human (manual_review). A settings change that
    # made 40 of 50 failures a no-op still reported "50 requeued", and the
    # Queue then showed 10. The stats object already distinguishes these — it
    # was just being discarded.
    stats = ScanStats()
    skipped = 0
    errors: list[dict] = []

    for item in items:
        media = item.media_file
        if not media or not os.path.exists(media.path):
            skipped += 1
            continue

        file_path = media.path
        # Preserve arr IDs so the notification chain fires after the
        # re-processed job completes — identical to _retry_with_reprobe
        # (see that function for the full rationale). Previously this
        # deleted the item and re-processed with no arr IDs at all, so
        # "Retry All" on webhook-originated failures produced jobs that
        # would never fire RescanSeries/RescanMovie on success, even
        # though single-item retry preserved this correctly.
        sonarr_series_id = item.sonarr_series_id
        radarr_movie_id  = item.radarr_movie_id
        # Read before the delete, as single retry is (_retry_with_reprobe).
        probed = probe_ahead(file_path)
        db.delete(item)
        db.flush()

        errors_before = stats.errors
        try:
            _process_file(
                db, file_path, app_cfg,
                force_probe      = True,
                dry_run          = dry_run,
                stats            = stats,
                sonarr_series_id = sonarr_series_id,
                radarr_movie_id  = radarr_movie_id,
                probed           = probed,
            )
        except Exception as exc:
            # Mirrors scan_library()'s own per-file protection — without
            # this, one bad file (e.g. the ValueError decision.py raises
            # for genuinely unknown container info) kills the whole
            # request with an unhandled 500, silently abandoning every
            # item still queued behind it with no indication of where the
            # batch actually stopped.
            logger.exception("Retry failed for %s", file_path)
            errors.append({"path": file_path, "error": str(exc)})
            # Only undoes THIS item's own not-yet-committed partial work
            # (the delete above, plus whatever _process_file started
            # before raising) — every earlier item in this same loop
            # already committed internally inside _process_file, so their
            # results are unaffected.
            db.rollback()
            continue

        # A file it cannot stat or probe is logged and returned from, without
        # a commit or an exception. The delete above stayed pending, and the
        # next item's commit made it permanent: the failure left Failed with
        # nothing re-queued and nothing reported. The same rollback as above
        # puts it back, and it is reported the way the exception is.
        if stats.errors > errors_before:
            db.rollback()
            errors.append({
                "path":  file_path,
                "error": "Could not re-read the file — see the log for details",
            })

    return {
        # Only items that actually became pending work.
        "retried":       stats.queued,
        # Source file gone at the top of the loop, plus files the re-run
        # decided need no work — both are "not re-queued", and the caller
        # renders them as one "skipped" figure.
        "skipped":       skipped + stats.skipped,
        # Reported separately because these are not finished: they are waiting
        # on the user, and folding them into either count above would hide
        # that. Absent before, so a retry that moved items to Review looked
        # like it had done nothing to them.
        "manual_review": stats.manual_review,
        "errors":        errors,
    }


class ReviewAnswerRefused(Exception):
    """
    An answer that cannot be carried out, named for the caller to report.

    One file's problem. The single-item endpoint turns it into a 400; the
    batch endpoint records it against that file and goes on with the rest,
    which is why it is not an HTTPException itself.
    """


def _review_item(db: Session, file_id: int, *, lock: bool = False) -> QueueItem:
    """
    The file's item in review, as the database has it now. Raises
    ReviewAnswerRefused when there is none. With `lock` SQLite's write lock is
    taken first, so that it stays this until the caller's commit or rollback.
    """
    in_review = db.query(QueueItem).filter(QueueItem.file_id == file_id,
                                           QueueItem.status == "manual_review")
    if lock:
        # An update that changes nothing, for its lock.
        in_review.update({QueueItem.file_id: file_id}, synchronize_session=False)
    item = in_review.populate_existing().order_by(QueueItem.created_at.asc()).first()
    if item is None:
        raise ReviewAnswerRefused(
            "No file waiting in review — it may have been answered or "
            "re-scanned already")
    return item


def _track_has_changed(entry: dict, track: Track) -> bool:
    """Whether a flagged entry no longer describes the track at its stream."""
    if track.track_type != "subtitle":
        return True
    if "codec" in entry and (entry["codec"] or "").lower() != (track.codec or "").lower():
        return True
    if "language" in entry and ((entry["language"] or "und").lower()
                                != (track.language or "und").lower()):
        return True
    if "is_forced" in entry and bool(entry["is_forced"]) != bool(track.is_forced):
        return True
    return False


def _refuse_impossible_answers(db: Session, item: QueueItem, media: MediaFile,
                               answers: dict[int, str]) -> None:
    """
    Refuse an answer that would be accepted and then not carried out.

    Its own function because the preview runs it without writing anything:
    a card can say an answer cannot be done while the user is still choosing,
    rather than at Apply. Recording an answer and checking one are the same
    rules, so they are the same code.

    An answer is also refused when the track at its stream number is no
    longer the one the review was raised for. The callers check that the
    answers name the flagged streams, but a number can stay while the track
    behind it changes: a review raised from the tracks a file had before its
    job named the styled subtitle as stream 3, the job dropped an audio
    track, and "remove" on that card was stored against the French SRT that
    had become stream 3. A scan no longer raises a review while a job runs,
    but a row raised that way before can still be waiting, and a Re-check
    is what brings it up to date. Compared on what each flagged entry
    records and the track keeps: type, codec, language and forced. A field
    an older entry does not carry is not compared. A stream with no track
    at all is left to the "no such stream" refusal in _answer_subtitle_review.
    """
    flagged = _flagged_entries(item)
    tracks = {t.stream_index: t for t in
              db.query(Track).filter(Track.file_id == media.id)}
    for stream_index in answers:
        entry, track = flagged.get(stream_index), tracks.get(stream_index)
        if entry is not None and track is not None and _track_has_changed(entry, track):
            raise ReviewAnswerRefused(
                f"Stream {stream_index} is no longer the "
                f"{(entry.get('language') or 'und').upper()} "
                f"{entry.get('codec') or 'subtitle'} track this review asked "
                f"about: the file has changed since. Run Re-check Scanned "
                f"Files to bring the review up to date. Nothing was applied.")

    for stream_index, choice in answers.items():
        if choice not in ("keep", "remove", "extract"):
            raise ReviewAnswerRefused(
                f"Invalid choice for stream {stream_index}: {choice!r} "
                f"(expected 'keep', 'remove' or 'extract')")
        if choice != "extract":
            continue
        if item.review_reason == "subtitle_encoding":
            raise ReviewAnswerRefused(
                f"Cannot extract stream {stream_index}: extracting it is what "
                f"failed. Choose keep or remove.")
        track = (
            db.query(Track)
            .filter(Track.file_id == media.id,
                    Track.stream_index == stream_index,
                    Track.track_type == "subtitle")
            .first()
        )
        if track is None or (track.codec or "").lower() not in SRT_CONVERTIBLE_SUBS:
            raise ReviewAnswerRefused(
                f"Cannot extract stream {stream_index}: it is not a text "
                f"subtitle track that can be converted to SRT.")


def _answer_subtitle_review(db: Session, file_id: int,
                            answers: dict[int, str]) -> tuple[QueueItem, bool]:
    """
    Record a subtitle review's answers on the file and re-decide it. Returns
    the item, and whether it was a new file's before that
    (left_alone_after_review).

    The one path from "the user chose" to "the item moved", shared by the
    single-item endpoint and the batch one so the two cannot drift: the
    validation below is what stops an answer being accepted and then not
    carried out, and it has to hold whichever door the answer came through.

    Does NOT commit. The batch endpoint commits per file, so one refusal
    cannot roll back the files already applied.

    The disk is read first, and SQLite's write lock is held from then to the
    caller's commit or rollback: everything the answer is checked against
    and decided from is as it is by then. See apply_review_decisions for
    what else can be writing.
    """
    media = _review_item(db, file_id).media_file
    # Only with Hold Hard-Linked Files on, as nothing else asks. If that is
    # turned on before the lock is taken, must_hold counts them itself.
    links = (hard_links.link_count(media.path)
             if get_app_settings(db).get("hold_hard_linked_files") else None)
    file_info, tracks, analysis_kwargs = _build_analysis_inputs(db, media, lock=True)

    item = _review_item(db, file_id)
    # With the lock held already, the second only asks: is the record still of
    # the file that was read, which the card was about?
    if _flagged_streams(item) != set(answers) or not _lock_if_unchanged(db, media):
        raise ReviewAnswerRefused(
            "The tracks flagged for this file have changed since it was "
            "shown — nothing was applied to it")
    first_seen = item.is_new_file     # before the answer: holding clears it
    _refuse_impossible_answers(db, item, media, answers)

    # ── Merge new answers into the persisted set ────────────────────────────
    # After _build_analysis_inputs, whose second reading of the stored ones
    # would undo it.
    #
    # Stored against what each track is, not the stream it arrived as: the
    # request names a position in the file as probed, and positions move
    # (scanner.descriptors_by_stream). A stream the file does not have gets
    # no descriptor, and an answer that cannot be recorded is refused rather
    # than dropped quietly.
    descriptors = descriptors_by_stream(
        [_track_to_dict(t) for t in
         db.query(Track).filter(Track.file_id == media.id).all()]
    )
    missing = sorted(set(answers) - set(descriptors))
    if missing:
        raise ReviewAnswerRefused(
            f"No such stream on this file: {', '.join(str(i) for i in missing)}. "
            f"It may have been re-probed since the page loaded.")

    existing_overrides = _load_track_answers(media, "subtitle_overrides")
    existing_overrides.update(
        {descriptors[si]: choice for si, choice in answers.items()})
    media.subtitle_overrides = json.dumps(existing_overrides)
    analysis_kwargs["subtitle_overrides"] = _load_subtitle_overrides(media, tracks)

    # ── Re-run the decision engine with the updated overrides ───────────────
    app_cfg = settings_for(get_app_settings(db), media.path)
    decision = analyze_file(file_info, tracks, app_cfg, **analysis_kwargs)

    # For all three outcomes, as each takes this decision's reason.
    item.profile_name = profile_name(app_cfg, media.path)
    _apply_decision_to_item(db, item, media, decision, links)
    return item, first_seen


def left_alone_after_review(item: QueueItem, first_seen: bool) -> bool:
    """
    Whether a review that has just ended leaves a file Plex should now hear
    about: one Remuxarr first saw when the review was raised, that nothing
    is going to change, or not for as long as its job is held.

    A file first seen with a question is usually an import, and Plex has not
    been told about it: with Plex's own connection removed from Sonarr or
    Radarr, Remuxarr is what tells Plex, and it does so when a job finishes.
    A review answered so the file needs nothing ("skipped"), or skipped from
    the Review page ("cancelled"), never gets that job. A pending job is left
    to tell Plex itself, after it has changed the file, unless it is held for
    the file's hard links: that can take weeks, and an import held at once is
    not left waiting either (webhooks._tell_plex_if_unchanged). Call it on an
    item that was in review.

    first_seen is the item's is_new_file as it was in review, which the scan
    wrote when it raised it; see _process_file. Read it before the answer is
    applied, as holding the job clears it.

    Says nothing about dry run: refresh_in_background sends nothing while it
    is on, for every route that calls it.
    """
    return bool(first_seen) and (
        item.status in ("skipped", "cancelled")
        or (item.status == "pending" and bool(item.held_for_links)))


def _cancel_item_row(item: QueueItem) -> None:
    """
    The transition Skip and Cancel make on one row. Does NOT commit.

    A helper because the batch review endpoint skips files through it too,
    and the three parts have to travel together: the status the Failed tab
    reads, the completed_at without which the row sinks to the bottom of
    that tab, the scan-stamp reset without which a delta scan never looks
    at the file again, and the file's own status. See cancel_item for the
    full story of each.
    """
    item.status = "cancelled"
    item.completed_at = utcnow()
    if item.media_file:
        _force_rescan(item.media_file)
        item.media_file.status = "skipped"


@router.post("/{item_id}/prioritize")
def prioritize_item(item_id: int, db: Session = Depends(get_db)):
    """
    Move a pending item to the top of the queue.

    Sets its priority to one below the current minimum so the worker's
    ORDER BY priority ASC picks it up before everything else.  Works
    regardless of how many times the button is clicked — each call
    recalculates the minimum across all OTHER pending items so repeated
    presses on different items always produce a deterministic order.
    """
    item = db.get(QueueItem, item_id)
    if not item:
        raise HTTPException(404, "Queue item not found")
    if item.status != "pending":
        raise HTTPException(400, "Only pending items can be moved to the top")

    current_min = (
        db.query(func.min(QueueItem.priority))
        .filter(QueueItem.status == "pending", QueueItem.id != item_id)
        .scalar()
    )
    # If no other pending items exist, reset to default priority 5.
    # Otherwise go one lower than the current minimum.
    item.priority = (current_min - 1) if current_min is not None else 5
    db.commit()
    return {"id": item_id, "priority": item.priority}


def ask_again_changes(db: Session, media: MediaFile) -> bool:
    """
    Whether Ask again would change anything for this file: what decides
    if the details window offers it.

    A stored answer can outlive its effect. A language fix that has been
    processed leaves the track carrying that language, and the answer is
    carried across the job with it, so forgetting it changes nothing; the
    button sat on the file's Succeeded record doing nothing. So the file is
    decided twice from its stored tracks, as the re-check scan decides an
    unchanged file: once with everything stored for it, once without. They
    are different outcomes if the file would need review; if any action
    differs, compared with its description, which says what happens to the
    track (a language change included) and, for a review, how many
    subtitles it asks about; or if a language flag would be raised that a
    confirmation is keeping off it. Forgetting only ever adds tracks to a
    review, so the same count is the same tracks.

    Confirm correct does not change the decision itself:
    _upsert_language_flags reads the switch and leaves the flag out, so it
    is applied here the same way.

    False for a file with nothing stored, without deciding anything, and
    for one the engine cannot decide (ValueError on a missing container),
    which Ask again would refuse with a 400 anyway, as it would any file
    while the saved profiles cannot be read.
    """
    if not (any(getattr(media, a) for a in ANSWER_COLUMNS)
            or any(getattr(media, a) for a in CONFIRMATION_COLUMNS)):
        return False
    file_info, tracks, kwargs = _build_analysis_inputs(db, media)
    try:
        settings = settings_for(get_app_settings(db), media.path)
        stored = analyze_file(file_info, tracks, settings, **kwargs)
        forgotten = analyze_file(
            {**file_info, "und_audio_threshold_acknowledged": False},
            tracks, settings,
            **{**kwargs, **{attr: None for attr in ANSWER_COLUMNS}},
        )
    except (ValueError, ProfilesUnreadable):
        return False
    return (_outcome(stored, media.audio_language_ignored,
                     media.subtitle_language_ignored)
            != _outcome(forgotten, False, False))


def _outcome(decision, audio_ignored: bool, subtitle_ignored: bool) -> tuple:
    """What a decision does to the file and asks of the user."""
    return (
        decision.is_manual_review,
        [(str(a.action_type), a.stream_index, a.description)
         for a in decision.actions],
        None if audio_ignored else decision.audio_language_mismatch,
        sorted(f["stream_index"] for f in decision.undefined_audio_flags),
        [] if subtitle_ignored else sorted(
            m["stream_index"] for m in decision.subtitle_language_mismatches),
    )


def with_ask_again(db: Session, item: QueueItem, out: dict) -> dict:
    """A details response, with file.ask_again_changes (see above) added."""
    if out.get("file") and item.media_file:
        out["file"]["ask_again_changes"] = ask_again_changes(db, item.media_file)
    return out


@router.post("/{item_id}/ask-again", dependencies=[Depends(needs_readable_profiles)])
def ask_again(item_id: int, db: Session = Depends(get_db)):
    """
    Forget every answer and confirmation stored for this item's file, then
    decide the file again now, so each question it raises is asked afresh.

    Stored answers are applied each time a file is decided, so a wrong one
    goes on deciding the file until it is taken back: by this, by applying a
    language, by a revert (revert_restore._apply forgets them all), or by a
    scan finding the file replaced by one with different tracks.

    Decided with a fresh probe and the current settings, as Re-process
    does, and through the same _process_file, so a waiting job is replaced
    by the review it now needs and a success record stays in history.
    Refused while a job for the file is running: that job decided from the
    answers and writes the file when it ends. A file that cannot be read
    keeps its answers: the forget is rolled back with everything else.
    """
    item = db.get(QueueItem, item_id)
    if not item:
        raise HTTPException(404, "Queue item not found")
    media = item.media_file
    if not media:
        raise HTTPException(404, "Associated media file not found")
    if db.query(QueueItem.id).filter(
        QueueItem.file_id == media.id, QueueItem.status == "processing",
    ).first():
        raise HTTPException(
            409, "This file is being processed. Ask again once its job has finished.")

    file_id = media.id
    sonarr_series_id = item.sonarr_series_id
    radarr_movie_id  = item.radarr_movie_id
    # Let go of the item before deciding. A waiting job is replaced by a
    # bulk delete (scanner._supersede_stale_pending_items), and SQLite gives
    # the review item that follows the same id when it was the newest row;
    # still held here, the old object and the new row then collide in the
    # session (SQLAlchemy's "Identity map already had an identity" warning).
    db.expunge(item)
    forget_answers(media, "Ask again")
    stats = ScanStats()
    try:
        _process_file(
            db, media.path, get_app_settings(db),
            force_probe      = True,
            dry_run          = _current_dry_run_mode(db),
            stats            = stats,
            sonarr_series_id = sonarr_series_id,
            radarr_movie_id  = radarr_movie_id,
        )
    except Exception as exc:
        logger.exception("Ask again failed for %s", media.path)
        db.rollback()
        raise HTTPException(400, f"Ask again failed: {exc}") from exc
    if stats.errors:
        db.rollback()
        raise HTTPException(
            400, "Ask again failed: could not re-read the file — see the log for details")
    db.commit()

    new_item = (
        db.query(QueueItem)
        .filter(QueueItem.file_id == file_id,
                QueueItem.status.in_(["pending", "manual_review"]))
        .order_by(QueueItem.created_at.desc(), QueueItem.id.desc())
        .first()
    )
    if new_item:
        return _serialize(new_item, include_actions=True)
    media_after = db.get(MediaFile, file_id)
    return {
        "success": True,
        "message": "File decided again — no questions and no further action needed.",
        "media_status": media_after.status if media_after else None,
    }


# ── Serialiser ─────────────────────────────────────────────────────────────────

def _serialize(item: QueueItem, include_actions: bool = False) -> dict:
    media = item.media_file

    flagged_subtitles = None
    if item.review_subtitles:
        try:
            flagged_subtitles = json.loads(item.review_subtitles)
        except (ValueError, TypeError):
            flagged_subtitles = None

    out: dict = {
        "id":             item.id,
        "status":         item.status,
        "is_dry_run":     item.is_dry_run,
        "reason":         item.reason,
        "profile_name":   item.profile_name,
        "progress":       item.progress,
        "current_action": item.current_action,
        "priority":       item.priority,
        "created_at":     _iso(item.created_at),
        "started_at":     _iso(item.started_at),
        "completed_at":   _iso(item.completed_at),
        "error_message":  item.error_message,
        "flagged_subtitles": flagged_subtitles,
        # Which gate raised the review, so the UI can phrase it. Null on
        # items not in review, and on rows written before the column
        # existed.
        "review_reason":     item.review_reason,
        # Waiting for its file's other hard links to go. With the status, as
        # the column says.
        "held_for_links":    item.status == "pending" and bool(item.held_for_links),
        "file": {
            "id":        media.id,
            "filename":  media.filename,
            "path":      media.path,
            "container": media.container,
            "size":      media.size,
            "duration":  media.duration,
        } if media else None,
    }

    if include_actions:
        out["planned_actions"] = [
            {
                "order":        a.order,
                "action_type":  a.action_type,
                "description":  a.description,
                "track_type":   a.track_type,
                "stream_index": a.stream_index,
            }
            for a in item.planned_actions   # already ordered by PlannedAction.order
        ]

    return out


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None
