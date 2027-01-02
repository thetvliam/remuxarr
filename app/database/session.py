"""
Database session management and settings helpers.
"""
import json
from copy import deepcopy
import logging
import os
from pathlib import Path
from typing import Any, Generator

from sqlalchemy import and_, create_engine, inspect, or_, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.core.langcodes import canonical, keep_entry
from app.core.timeutil import utcnow
from app.database.models import (AppSetting, AudioLanguageFlag, Base, MediaFile,
                                  PlannedAction, QueueItem, Track)

logger = logging.getLogger(__name__)

# ── Default user-configurable settings (seeded on first run) ─────────────────
DEFAULT_APP_SETTINGS: dict[str, Any] = {
    # Which audio language codes to keep (ISO 639-2/B)
    "keep_audio_languages": ["eng"],
    # Which subtitle language codes to keep
    "keep_subtitle_languages": ["eng"],
    # Always keep forced subtitle tracks regardless of language
    "keep_forced_subtitles": True,
    # Keep the default-flagged audio track even if its language isn't in the list
    "keep_default_audio": True,
    # Off: a file keeps exactly the audio it kept before the setting existed.
    # "keep_both" and "original_only" read MediaFile.original_language
    # (decision.analyze_file).
    "original_language_audio": "off",
    # Remove audio with no language from a file that has the audio the user
    # keeps (issue #83): "never", "any_kept" (one language of those kept is
    # there) or "every_kept" (all of them are). Never, and an upgrading
    # install gets that too: an undefined track is otherwise always kept, and
    # one removed can only be had back with revert_enabled on.
    "remove_undefined_audio": "never",
    # The same for subtitles, on its own, as the undefined-language mode is.
    "remove_undefined_subtitles": "never",
    # Remux to MP4 when all tracks are container-compatible
    "prefer_mp4_container": True,
    # Off: a file with Dolby Vision video keeps its container, whatever
    # prefer_mp4_container says (decision.analyze_file). An upgrading
    # install gets it off too, as _seed_defaults adds a missing key with
    # its default.
    "convert_dolby_vision_to_mp4": False,
    # What happens to a file prefer_mp4_container would convert when an MP4
    # cannot hold some of its own tags (MediaFile.mp4_lost_tags):
    # "leave_file", "drop_tags" or "keep_container" (decision.analyze_file).
    # Leave is what such a file got before the setting, without the job
    # that failed first.
    "mp4_lost_tag_handling": "leave_file",
    # Remove the cover images embedded in a file with video (issue #75: Plex
    # on Fire TV transcodes an MP4 that holds one). On, and an upgrading
    # install gets it on too, as _seed_defaults adds a missing key with its
    # default: most servers fetch their own artwork, and nothing here used
    # to take a cover out.
    "remove_cover_art": True,
    # Global dry-run toggle — no files are modified when True. Defaults to
    # True: a brand-new install's first scan should produce a complete,
    # safe preview of every planned action across the whole library
    # before anything real is touched — the user reviews it and makes a
    # deliberate, informed choice to turn this off once they're
    # confident the decisions match what they actually want.
    "dry_run_mode": True,
    # Directories to scan (populated via UI or env)
    "scan_paths": [],
    # Settings of their own for some of them (app/core/profiles.py). None, so
    # every library goes by the settings here.
    "profiles": [],
    # Files to leave alone (app/core/exclude.py). skip_extras is on by
    # default, and an upgrading install gets it on too, since _seed_defaults
    # adds a missing key with its default.
    "skip_extras":      True,
    "exclude_patterns": [],
    # Overrides both of the above for the files it matches (Always Include).
    "include_patterns": [],
    # Wait for a file's other hard links to go before processing it
    # (app/core/hard_links.py). Off, so an upgrade stops nothing that was
    # being processed.
    "hold_hard_linked_files": False,
    # Where downloads are, as seen inside the container. Watched while a file
    # is held, for the download being deleted (app/core/link_watch.py).
    "downloads_folders": [],
    # Extract kept text-based subtitle tracks (SubRip, mov_text, ASS/SSA) to
    # an external .srt sidecar file (Plex naming: Movie.en.srt /
    # Movie.en.forced.srt) and remove them from the muxed output. Kept
    # image-based subtitles (PGS, VOBSUB, DVD/DVB) can't be converted —
    # see image_subtitle_handling below for how that's resolved.
    "extract_text_subtitles_to_srt": True,
    # What to do when the .srt a subtitle would be extracted to already
    # exists beside the media — one Bazarr downloaded, or one the user
    # edited. Extraction used to overwrite it silently, and the revert point
    # never held a copy, so it was gone for good.
    #   "keep_both" — the extracted one takes the next free number
    #                 (Movie.2.en.srt); the existing file is not touched
    #   "replace"   — the extracted one overwrites it, as before
    #   "embedded_first" — the extracted one takes the name and the existing
    #                 file moves to the next free number (worker._move_aside)
    "existing_srt_handling": "keep_both",
    # What to do with a KEPT image-based subtitle track (PGS, VOBSUB,
    # DVD/DVB) when extraction above is enabled and it can't be converted:
    #   "always_ask"    — flag for manual review (the original, and still
    #                      the default, behavior)
    #   "always_keep"    — leave it embedded, no review needed
    #   "always_remove"  — drop it, no review needed
    "image_subtitle_handling": "always_ask",
    # What to do with a file carrying embedded FONT attachments, which only
    # Matroska can hold. Its styled subtitles reference those fonts by name,
    # so extracting them flattens ASS to SRT — text that was positioned over
    # a sign in the frame ends up at the bottom of the screen with the sign
    # still visible behind it — and converting to MP4 then drops the fonts.
    # Nothing fails. Only consulted while extract_text_subtitles_to_srt is
    # on; with it off the tracks stay embedded and nothing is lost.
    #   "always_ask"     — flag for manual review (the default)
    #   "always_keep"    — leave the ASS/SSA tracks embedded, which keeps the
    #                      file in Matroska and so keeps the fonts. Audio
    #                      rules still apply.
    #   "always_remove"  — convert anyway, losing the fonts and the styling
    "font_attachment_handling": "always_ask",
    # Detect MP4 files missing the moov atom at the front (i.e. not
    # web-optimised / fast-start) and rewrite them with -movflags +faststart
    # so that players and Plex can begin streaming before the full download.
    "add_faststart_to_mp4": True,
    # Maximum number of files processed simultaneously.
    "max_concurrent_jobs": 1,
    # When True (default), queued files are processed as they are queued.
    # When False, the worker is paused — at start-up, when a scan begins,
    # and when the setting is turned off — and a Resume processes the queue
    # and pauses again once it is empty (worker._loop).
    "auto_start_jobs":          True,
    "job_timeout_minutes":      120,
    # ── Metadata ───────────────────────────────────────────────────────────
    # always_leave preserves today's default behavior exactly (was False) —
    # existing installs upgrading see no change until they deliberately
    # pick a different value.
    # Subtitle side. Keeps the original key name on purpose: it is the value
    # every existing install already has, and renaming it to _subtitle for
    # symmetry with the audio key below would hand every upgrading install a
    # fresh always_leave in place of the mode it chose. An untagged subtitle
    # left untagged is kept whatever the mode (decision._sub_is_kept); it
    # used to be dropped for matching nothing in keep_subtitle_languages,
    # which made the reset cost tracks, until 52ec23a.
    "fix_undefined_language":   "always_leave",
    # Audio side, split out from the above so the two types can differ (fix
    # audio automatically, ask about subtitles, or the reverse). New key, so
    # an upgrading install starts at always_leave regardless of what the
    # combined setting said. The cost of that reset is a language tag that
    # was not applied, which reprocessing puts back — chosen over touching
    # the subtitle key, where the same reset cost tracks while an untagged
    # subtitle under always_leave was dropped.
    "fix_undefined_language_audio": "always_leave",
    "undefined_language_value": "eng",
    # ── Plex ───────────────────────────────────────────────────────────────
    "plex_enabled":        False,
    "plex_url":             "",
    "plex_token":           "",
    # Each entry: "remuxarr_local_prefix=plex_container_prefix"
    # e.g. "/media/movies=/Media/Movies"
    "plex_path_mappings":   [],
    # ── Plex Analyze Backlog (separate opt-in — see settings.py) ────────────
    # Off by default. Confirmed via direct testing across a 1,300-item
    # backlog that Plex's own scheduled maintenance, combined with the
    # immediate refresh above, already catches the overwhelming majority
    # of reprocessed files on its own — this backlog only exists to catch
    # the rare remainder. Most installs will never need to turn this on;
    # it's here for large backfills or if files are noticed sitting with
    # stale Plex metadata longer than expected.
    "plex_analyze_backlog_enabled": False,
    # Reprocessed files (RE-PROCESS / retry / replaced-in-place) are queued
    # rather than analyzed immediately — drained only within this window,
    # one item every few seconds, so a large backfill doesn't burst-fire
    # hundreds of calls at once. Defaults roughly match Plex's own default
    # maintenance window (2 AM–5 AM). Irrelevant while the toggle above is
    # off.
    "plex_analyze_window_start": "02:00",
    "plex_analyze_window_end":   "06:00",
    # ── Email ──────────────────────────────────────────────────────────────
    "email_enabled":            False,
    "email_smtp_host":          "",
    "email_smtp_port":          587,
    "email_encryption":         "starttls",   # starttls | ssl | none
    "email_username":           "",
    "email_password":           "",
    "email_from":               "",
    "email_recipients":         [],
    # Consecutive failures before notifications pause. Protects against a
    # configuration mistake (bad codec, bad path, etc.) causing every queued
    # file to fail and flooding the inbox with hundreds of identical emails.
    "email_failure_threshold":  5,
    # ── Recycle bin (revert to original) ───────────────────────────────────
    # Off by default, deliberately. Turning this on starts consuming a
    # volume that an upgrading install has not mounted and has not sized —
    # an existing user who pulls a new image should not discover the
    # feature by running out of disk. A fresh install enables it in the
    # same breath as mounting the volume, which is the point at which the
    # size question has actually been answered.
    "revert_enabled":            False,
    # Retention is bounded twice, because either bound alone fails in a
    # common case: a days-only window has no ceiling during a big library
    # sweep, and a size-only cap keeps a single stale sidecar forever on a
    # quiet library. Age is applied first, then oldest-first eviction until
    # the total is under the cap.
    "revert_retention_days":     7,
    "revert_retention_max_gb":   20,
    # What a job does when the recycle bin cannot provide a revert point —
    # volume missing, disk full, FFmpeg failed. False = process anyway and
    # record nothing; True = fail the job, leaving the file untouched.
    #
    # This governs UNAVAILABLE only. A job that destroyed nothing, or
    # destroyed only attachments (which Matroska cannot store alone), has
    # no revert point to record and never blocks — see revert_capture.py
    # on why those two cases stay separate.
    #
    # Defaults to False so that a recycle bin problem degrades the revert
    # feature rather than stopping the library being maintained. The
    # opposite default reads as the safe one and is not: it converts a
    # full disk into every subsequent job failing.
    "revert_require_point":      False,
    # ── Maintenance ────────────────────────────────────────────────────────
    "auto_cleanup_on_scan":   True,   # remove deleted-file DB rows after each scan
    "scheduled_scan_enabled": False,  # run library scans automatically
    "scheduled_scan_times":   [],     # list of "HH:MM" times in 24-hour format
    # Each scheduled scan then gives back the names of subtitle files
    # renamed when their video's path changed (Movie.eng.srt back to
    # Movie.en.srt), once Sonarr or Radarr has scanned since: see
    # sidecar_restore. Off, they keep the renamed names, which Sonarr,
    # Radarr and Plex all read.
    "restore_renamed_subtitles": False,
    # ── Sonarr integration ─────────────────────────────────────────────────
    # When enabled, Remuxarr calls Sonarr's RescanSeries after a job
    # completes, so Sonarr picks up the processed file. Incoming webhooks are
    # accepted whatever this is set to (test_webhook_enable_scope.py records
    # why). RenameFiles is NOT called (it was in an earlier version — see
    # sonarr.py's own module docstring for why it was removed).
    "sonarr_enabled": False,
    "sonarr_url":     "",   # e.g. http://sonarr:8989
    "sonarr_api_key": "",   # Settings → General → API Key
    # Path mapping: Sonarr's container may see a different root path than
    # Remuxarr's container for the same files on disk. Set these when they
    # differ — e.g. Sonarr reports /media/... but Remuxarr sees /media/tv/...
    "sonarr_path_prefix_remote": "",   # prefix in Sonarr's paths, e.g. /media
    "sonarr_path_prefix_local":  "",   # what that maps to on disk, e.g. /media/tv
    # ── Radarr integration ─────────────────────────────────────────────────
    "radarr_enabled":            False,
    "radarr_url":                "",   # e.g. http://radarr:7878
    "radarr_api_key":            "",   # Settings → General → API Key
    "radarr_path_prefix_remote": "",   # prefix in Radarr's paths, e.g. /media
    "radarr_path_prefix_local":  "",   # what that maps to on disk, e.g. /media/movies
}

# ── Engine ────────────────────────────────────────────────────────────────────
Path(settings.DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)

from sqlalchemy import event as _sa_event

engine = create_engine(
    f"sqlite:///{settings.DATABASE_PATH}",
    connect_args={
        "check_same_thread": False,
        # Wait up to 30 s for a write lock before raising OperationalError.
        # Without this, concurrent _finish_job calls from multiple jobs can
        # collide and immediately fail with "database is locked".
        "timeout": 30,
    },
    # SQLite only ever serves one writer at a time regardless of pool size —
    # a bigger pool doesn't buy real write parallelism. Its value here is
    # purely headroom: with many independent short-lived sessions now open
    # across the worker's per-job notification loaders, the Plex backlog
    # drain, and the scheduler, a burst of near-simultaneous activity can
    # occasionally need more than the default 5+10=15 slots even though
    # each individual session is short-lived and well-behaved. Raising this
    # doesn't fix contention — see _load_post_job_data's docstring for the
    # actual fix — it just gives more room before hitting the ceiling.
    pool_size=10,
    max_overflow=20,
    echo=settings.DEBUG,
    # SQLAlchemy puts a statement's values into the text of its errors, and
    # echo into a line for each statement. Both go to the container's log,
    # which people post in public, and an API key is a value: one whose save
    # failed was in there, and with REMUXARR_DEBUG on, each one saved. The
    # statement is still shown, without its values.
    hide_parameters=True,
)


@_sa_event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, _connection_record):
    """
    Apply per-connection SQLite PRAGMAs that improve concurrent write safety.

    WAL (Write-Ahead Log) journal mode
    ------------------------------------
    SQLite's default journal mode ("DELETE") requires exclusive file locks
    while writing, so any concurrent reader or writer is blocked.  WAL mode
    separates readers from writers: readers never block writers, writers
    never block readers.  Multiple concurrent jobs can read freely while
    one job is committing without hitting "database is locked".

    NORMAL synchronous mode
    -----------------------
    The default FULL mode calls fsync() after every commit, which is safe
    but adds latency.  NORMAL mode skips some fsyncs that are redundant when
    WAL is active, giving better write throughput with no practical loss of
    durability for our use case (worst case: last transaction lost on power
    failure, not corruption).
    """
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


# ── Initialization ─────────────────────────────────────────────────────────
def pending_import_path(live_path: str) -> str:
    """Where an imported backup waits for the next start (see apply_pending_import)."""
    return live_path + ".pending-import"


def apply_pending_import() -> bool:
    """
    Put a backup imported before this start in place of the database.

    The import used to replace the file while the running process held
    pooled connections to it: until the restart, a write landed in the old
    file or the new one depending on which connection it got, and those in
    the old one were gone after it. The import now only stages the file
    (backup.import_backup), and it is swapped here, before anything has
    connected.

    The database it replaces is kept beside it, as <name>.replaced- and the
    time of this start (UTC), with its -wal and -shm under the same name so
    SQLite still pairs them. It was deleted, and with it whatever changed
    between the import and the restart: the import's own backup is of the
    database as it was when the import was made, and a restart can come long
    after that.

    The journal goes first. Left beside the new file, SQLite would replay
    the old journal over it. Every move comes before the rename, so a start
    that dies partway still has the import waiting, and the next start moves
    whatever is left before putting it in place; what each start moved
    carries that start's time. True when an import was applied.
    """
    live = settings.DATABASE_PATH
    pending = pending_import_path(live)
    if not os.path.exists(pending):
        return False
    engine.dispose()
    kept = f"{live}.replaced-{utcnow().strftime('%Y%m%d-%H%M%S')}"
    moved = False
    for suffix in ("-wal", "-shm", ""):
        try:
            os.replace(live + suffix, kept + suffix)
            moved = True
        except FileNotFoundError:
            pass
    os.replace(pending, live)
    logger.warning("Applied the database backup imported before this start: %s", live)
    if moved:
        logger.warning("The database it replaced is kept as %s", kept)
    return True


def init_db() -> None:
    """Create all tables, run lightweight migrations, and seed default settings."""
    # First, before anything connects: an imported backup is migrated below
    # like any other database.
    apply_pending_import()
    Base.metadata.create_all(bind=engine)
    _relax_revert_point_file_id()
    _relax_revert_point_sidecar_path()
    # Runs BEFORE _migrate_schema, like the rebuild above: a rebuilt table
    # already has every current column, so the ADD COLUMN pass then finds
    # nothing to do rather than failing on a column it just created.
    _allow_one_subtitle_flag_per_track()
    _allow_one_audio_flag_per_track()
    _migrate_schema()
    # After _migrate_schema: it reads and writes review_reason, which older
    # databases only gain there.
    _label_subtitle_encoding_reviews()
    # After the encoding backfill: it reads the reason that one writes.
    _label_flagged_track_reasons()
    _release_threshold_holds()
    _key_track_answers_by_descriptor()
    _remove_orphaned_planned_actions()
    _rename_undefined_audio_flags()
    # Before _delete_retired_settings: it runs only while the retired
    # threshold's row is still there, which makes it a one-time step.
    _copy_undefined_audio_confirmations()
    _delete_retired_settings()
    _convert_old_undefined_language_flag()
    with SessionLocal() as db:
        _seed_defaults(db)
    logger.info("Database ready: %s", settings.DATABASE_PATH)


# Settings that no longer exist. Their stored values were left behind with
# nothing reading them, and the export carries every stored row, so a backup
# kept handing them on (the import skips keys it does not know).
#
# A profile can hold one as well (app/core/profiles.py). It is passed over
# there. A value that its setting no longer takes is not: nothing is processed
# while a profile holds one, so where a value is renamed or taken away, the
# stored profiles have to be converted too.
RETIRED_SETTINGS = (
    # Untagged subtitles are kept now (decision._sub_is_kept), and
    # remove_undefined_subtitles is what removes them.
    "keep_undefined_subtitles",
    # Apply To, per type: Always Fix now tags only a file's one untagged
    # track of a type (decision._lone_undefined_track).
    "undefined_language_mode",
    "undefined_language_mode_audio",
    # The Undefined Audio Track Threshold: the undefined-track count sends a
    # file with two or more to review under Fix and Ask.
    "und_audio_threshold",
)


def _rename_undefined_audio_flags() -> None:
    """
    Give every untagged-track audio flag the one origin they share now,
    "undefined". Safe on every start.

    They had two: "threshold" when the retired Undefined Audio Track
    Threshold raised them, and "mismatch" when Always Ask did, which is also
    the origin of a tagged track whose language looks wrong. The origin
    decides which switch Confirm correct writes, so a "mismatch" untagged
    flag answered after the upgrade would have written the language-mismatch
    one. A "mismatch" flag on a tagged track is left as it is.
    """
    with SessionLocal() as db:
        renamed = (
            db.query(AudioLanguageFlag)
            .filter(or_(
                AudioLanguageFlag.origin == "threshold",
                and_(AudioLanguageFlag.origin == "mismatch",
                     AudioLanguageFlag.detected_language == "und"),
            ))
            .update({"origin": "undefined"}, synchronize_session=False)
        )
        db.commit()
    if renamed:
        logger.info("Gave %d untagged-track audio flag(s) the undefined origin", renamed)


def _copy_undefined_audio_confirmations() -> None:
    """
    Carry a file's old Confirm correct over to its untagged audio, once.

    Confirm correct on an untagged track asked about under Always Ask was
    recorded on audio_language_ignored, the language-mismatch switch, and
    that switch is what kept the file's untagged tracks from being asked
    about again. Untagged tracks answer to und_audio_threshold_acknowledged
    now, so a file with that old answer and an untagged audio track gets it
    there too, and is not asked about those tracks again.

    Once per install: only while the retired und_audio_threshold row is
    still stored. Every install that ran a version with that setting has
    the row, as _seed_defaults writes any default missing at start, and
    _delete_retired_settings removes it straight after this. Run on every
    start, it would set the switch back on a file whose confirmation the
    user had cleared since.
    """
    with SessionLocal() as db:
        if db.get(AppSetting, "und_audio_threshold") is None:
            return
        with_untagged_audio = db.query(Track.file_id).filter(
            Track.track_type == "audio", Track.language == "und")
        copied = (
            db.query(MediaFile)
            .filter(MediaFile.audio_language_ignored.is_(True),
                    MediaFile.und_audio_threshold_acknowledged.isnot(True),
                    MediaFile.id.in_(with_untagged_audio))
            .update({"und_audio_threshold_acknowledged": True},
                    synchronize_session=False)
        )
        db.commit()
    if copied:
        logger.info("Carried Confirm correct over to the untagged audio of %d file(s)", copied)


def _convert_old_undefined_language_flag() -> None:
    """
    Give fix_undefined_language the three-state value its old true or false
    meant. Safe on every start.

    The setting took true or false until it became Always Fix, Always Ask
    or Always Leave (0673d01), and that commit kept a stored true working as
    Always Fix and a false as Always Leave, so that an upgrade changed
    nothing; the stored value was never rewritten. Since get_app_settings
    began reading a value of the wrong kind as the default (8a7874a), a
    stored true has read as Always Leave: an install that had turned the
    setting on before then stopped tagging untagged subtitles, and the
    Settings page showed Always Leave. The Settings page saves only the
    settings changed on it, so the old value stays until this one is.

    Rewritten here rather than mapped where it is read, so the stored value
    is the one in force: the Settings page shows it, and an export carries
    a value the import takes. A full backup restore comes through here too
    (apply_pending_import runs first in init_db). Only this key: the audio
    setting was split from it later and has only ever held text.
    """
    with SessionLocal() as db:
        row = db.get(AppSetting, "fix_undefined_language")
        if row is None:
            return
        try:
            stored = json.loads(row.value)
        except (TypeError, json.JSONDecodeError):
            return
        if stored is True:
            converted = "always_fix"
        elif stored is False:
            converted = "always_leave"
        else:
            return
        row.value = json.dumps(converted)
        db.commit()
    logger.info("fix_undefined_language held %s from before it took three values; "
                "converted to %s", json.dumps(stored), converted)


def _delete_retired_settings() -> None:
    """Delete the stored values of RETIRED_SETTINGS. Safe on every start."""
    with SessionLocal() as db:
        deleted = (db.query(AppSetting)
                     .filter(AppSetting.key.in_(RETIRED_SETTINGS))
                     .delete(synchronize_session=False))
        db.commit()
    if deleted:
        logger.info("Removed %d retired setting(s)", deleted)


def _label_subtitle_encoding_reviews() -> None:
    """
    Label subtitle-encoding reviews written before the worker recorded it.

    The worker raises this review when FFmpeg cannot decode a text subtitle
    as UTF-8, and it used to leave review_reason null. Both bulk endpoints
    read a null reason with flagged tracks as an image-subtitle review, so
    resolving subtitle items in bulk re-decided these files, re-queued the
    extraction that had just failed, and sent them straight back to review.

    They are told apart exactly by what they flag. The image gate flags
    only image-based codecs, and an encoding review flags only tracks that
    were being extracted to SRT, which an image-based codec never is. So a
    null-reason review whose flagged tracks include no image-based codec is
    an encoding review. Only rows still in review are touched, and a second
    run finds nothing to change.
    """
    from app.core.decision import IMAGE_BASED_SUBS

    with SessionLocal() as db:
        candidates = db.query(QueueItem).filter(
            QueueItem.status == "manual_review",
            QueueItem.review_reason.is_(None),
            QueueItem.review_subtitles.isnot(None),
        ).all()
        labelled = 0
        for item in candidates:
            try:
                flagged = json.loads(item.review_subtitles) or []
            except (TypeError, ValueError):
                continue
            if flagged and not any(
                (f.get("codec") or "").lower() in IMAGE_BASED_SUBS
                for f in flagged
            ):
                item.review_reason = "subtitle_encoding"
                labelled += 1
        if labelled:
            db.commit()
            logger.info("Labelled %d subtitle-encoding review(s)", labelled)


# The per-track reason for every track on a review raised for one cause,
# keyed by the item's review_reason. See _label_flagged_track_reasons.
_TRACK_REASON_FOR_REVIEW = {
    "image_subtitles":   "image",
    "font_attachments":  "styled",
    "subtitle_encoding": "encoding",
    None:                "image",
}


def _label_flagged_track_reasons() -> None:
    """
    Give every flagged track on a waiting review its own reason.

    Reviews record the problem per track ("image", "styled", "encoding") in
    review_subtitles, because one review can now hold tracks from both
    subtitle gates. Rows written before that carry no per-track reason, and
    each was raised for a single cause, so the item's review_reason names it
    for every track on the row (_TRACK_REASON_FOR_REVIEW).

    A null reason with flagged tracks is read as an image-subtitle review,
    which is what it is once _label_subtitle_encoding_reviews has run:
    QueueItem.review_reason lists where those rows come from, and that
    function names the encoding reviews among them.

    A track is labelled only if its codec is one that cause can flag —
    bitmap codecs for "image", ass/ssa for "styled", the extractable text
    codecs for "encoding". Every writer's rows pass that check. A row that
    does not, such as a null-reason review flagging both a bitmap and a
    text track, keeps the odd track unlabelled rather than calling a text
    track an image. An unrecognised review_reason is left alone for the
    same reason.

    Only rows still in review are touched, a track that already has a
    reason keeps it, and a second run finds nothing to change.
    """
    from app.core.decision import IMAGE_BASED_SUBS, SRT_CONVERTIBLE_SUBS, STYLED_SUBS

    flaggable = {
        "image":    IMAGE_BASED_SUBS,
        "styled":   STYLED_SUBS,
        "encoding": SRT_CONVERTIBLE_SUBS,
    }
    with SessionLocal() as db:
        items = db.query(QueueItem).filter(
            QueueItem.status == "manual_review",
            QueueItem.review_subtitles.isnot(None),
        ).all()
        labelled = 0
        for item in items:
            reason = _TRACK_REASON_FOR_REVIEW.get(item.review_reason)
            if reason is None:
                continue
            try:
                flagged = json.loads(item.review_subtitles)
            except (TypeError, ValueError):
                continue
            if not isinstance(flagged, list):
                continue
            changed = False
            for entry in flagged:
                if (isinstance(entry, dict) and not entry.get("reason")
                        and (entry.get("codec") or "").lower() in flaggable[reason]):
                    entry["reason"] = reason
                    changed = True
            if changed:
                item.review_subtitles = json.dumps(flagged)
                labelled += 1
        if labelled:
            db.commit()
            logger.info("Labelled the flagged tracks on %d review(s)", labelled)


def _release_threshold_holds() -> None:
    """
    Let files the undefined-audio threshold held be re-decided.

    The threshold stopped holding files for manual review, flagging their
    undefined tracks in Audio Language Review instead, and has since been
    retired. The files it held before that sit in manual review until
    something re-decides them, and a scan on its own never would: their
    bytes have not changed, so the delta check skips them. Clearing the scan
    stamp (size and mtime, as queue._force_rescan does) makes the next scan
    of any kind re-probe them, and that re-decision drops the review row and
    raises whatever flags the Fix Undefined Language settings call for.

    A threshold hold is a manual_review row with no review_subtitles: every
    subtitle review writes its flagged tracks. The review row itself is left
    alone until the re-decision.

    Files already stamped for a rescan are left untouched, so this writes
    nothing on later startups, or on a fresh install.
    """
    with SessionLocal() as db:
        held = [
            file_id for (file_id,) in db.query(QueueItem.file_id)
            .filter(
                QueueItem.status == "manual_review",
                QueueItem.review_subtitles.is_(None),
                QueueItem.file_id.isnot(None),
            )
            .distinct()
        ]
        if not held:
            return

        released = (
            db.query(MediaFile)
            .filter(MediaFile.id.in_(held), MediaFile.size != -1)
            .update({"size": -1, "mtime": -1.0}, synchronize_session=False)
        )
        if released:
            db.commit()
            logger.info(
                "Releasing %d file(s) held by the undefined-audio threshold: "
                "their undefined tracks move to Audio Language Review on the "
                "next scan", released
            )


def _remove_orphaned_planned_actions() -> None:
    """
    Delete PlannedActions whose queue item no longer exists.

    The scan's _clear_stale_status_records once deleted skipped and review
    rows without their actions (see its docstring). SQLite reuses the id of
    a deleted last row, so each action left behind would show in the plan
    of whichever queue item is next given that id. Writes nothing once
    they are gone, so later startups and fresh installs do no work here.
    """
    with SessionLocal() as db:
        removed = (
            db.query(PlannedAction)
            .filter(~PlannedAction.queue_item_id.in_(db.query(QueueItem.id)))
            .delete(synchronize_session=False)
        )
        if removed:
            db.commit()
            logger.info(
                "Removed %d planned action(s) left behind by deleted queue items",
                removed,
            )


_TRACK_ANSWER_COLUMNS = (
    "subtitle_overrides",
    "audio_language_overrides",
    "subtitle_language_overrides",
)


def _key_track_answers_by_descriptor() -> None:
    """
    Re-key the stored answers about tracks from stream_index to descriptor.

    The three columns held {stream_index: answer}. A stream_index is a
    position in one probe of one file, and positions move: processing drops
    tracks and renumbers the rest. Answers are keyed by what the track is
    now, resolved back to a position each time they are used
    (scanner.descriptors_by_stream).

    Each row's answers are converted against its own Track rows, which are
    the same probe the answers were given against unless the file has been
    processed or replaced since. An answer whose stream has no track is
    dropped: it can no longer be tied to anything, and the question comes
    back rather than being applied to whatever now sits at that number.

    Only integer keys are converted, so a second start finds nothing to do.
    """
    from app.core.scanner import _track_to_dict, descriptors_by_stream

    converted = dropped = 0
    with SessionLocal() as db:
        rows = (
            db.query(MediaFile)
            .filter(or_(*[getattr(MediaFile, c).isnot(None)
                          for c in _TRACK_ANSWER_COLUMNS]))
            .all()
        )
        for media in rows:
            descriptors = None
            for column in _TRACK_ANSWER_COLUMNS:
                raw = getattr(media, column)
                if not raw:
                    continue
                try:
                    stored = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                legacy = {k: v for k, v in stored.items() if str(k).lstrip("-").isdigit()}
                if not legacy:
                    continue
                if descriptors is None:
                    descriptors = descriptors_by_stream([
                        _track_to_dict(t) for t in
                        db.query(Track).filter(Track.file_id == media.id).all()
                    ])
                rekeyed = {k: v for k, v in stored.items() if k not in legacy}
                for stream_index, answer in legacy.items():
                    key = descriptors.get(int(stream_index))
                    if key is None:
                        dropped += 1
                        continue
                    rekeyed[key] = answer
                    converted += 1
                setattr(media, column, json.dumps(rekeyed))
        if converted or dropped:
            db.commit()
            logger.info(
                "Re-keyed %d stored track answer(s) by descriptor; dropped %d "
                "whose track is gone", converted, dropped
            )


def _relax_revert_point_file_id() -> None:
    """
    Drop the NOT NULL constraint on revert_points.file_id.

    The column shipped NOT NULL and later had to become nullable: a revert
    point outlives the media file row it was attached to, because the
    scanner deletes a row whenever its path is gone and cannot tell a
    deletion from a rename. Detaching sets file_id to NULL.

    SQLite cannot ALTER a column's nullability, so this is the standard
    rebuild — rename aside, recreate from the model, copy, drop. It runs
    before _migrate_schema so the rebuilt table already has every current
    column and the ADD COLUMN pass below finds nothing to do.

    Without it the failure is quiet and late. Nothing breaks at startup;
    the first symptom is an IntegrityError inside cleanup_deleted_files,
    which runs unattended on every scan, on the first file a user renames.

    No-op when the column is already nullable, so it is safe on every
    startup and on fresh installs.
    """
    inspector = inspect(engine)
    if "revert_points" not in set(inspector.get_table_names()):
        return

    columns = {c["name"]: c for c in inspector.get_columns("revert_points")}
    file_id = columns.get("file_id")
    if file_id is None or file_id.get("nullable", True):
        return

    logger.info("Migrating database: making revert_points.file_id nullable")

    from app.database.models import RevertPoint

    _rebuild_table(RevertPoint.__table__, set(columns))


def _relax_revert_point_sidecar_path() -> None:
    """
    Drop the NOT NULL constraint on revert_points.sidecar_path, so a point
    can store no tracks (models.RevertPoint.sidecar_path says when).

    The same rebuild as _relax_revert_point_file_id, run after it: a
    database that needed that one was rebuilt from the current model, which
    already has this column nullable, so this finds nothing to do. No-op on
    a database already relaxed and on a fresh install.
    """
    inspector = inspect(engine)
    if "revert_points" not in set(inspector.get_table_names()):
        return

    columns = {c["name"]: c for c in inspector.get_columns("revert_points")}
    sidecar_path = columns.get("sidecar_path")
    if sidecar_path is None or sidecar_path.get("nullable", True):
        return

    logger.info("Migrating database: making revert_points.sidecar_path nullable")

    from app.database.models import RevertPoint

    _rebuild_table(RevertPoint.__table__, set(columns))


def _rebuild_table(table, live_columns: set[str]) -> None:
    """
    Recreate `table` from the model, carrying its rows across.

    SQLite cannot ALTER a column's nullability or drop a UNIQUE
    constraint, so the only way to change either is the rename-recreate-
    copy-drop dance. Shared by every migration that needs it, because
    getting one of these steps wrong is silent: forget the index drop and
    the rebuild fails on a name collision, forget the column intersection
    and it fails on a column the old shape never had.

    Only columns present in BOTH shapes are copied. Anything the new model
    adds is left at its default, which is what an ADD COLUMN would have
    produced anyway.
    """
    name = table.name
    scratch = f"_{name}_old"
    carried = [c for c in table.columns.keys() if c in live_columns]
    column_list = ", ".join(f'"{c}"' for c in carried)

    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {name} RENAME TO {scratch}"))

        # Indexes follow a renamed table and would collide with the ones
        # the model is about to create under the same names.
        stale = conn.execute(text(
            "SELECT name FROM sqlite_master WHERE type='index' "
            f"AND tbl_name='{scratch}' AND name NOT LIKE 'sqlite_%'"
        )).fetchall()
        for (index_name,) in stale:
            conn.execute(text(f'DROP INDEX IF EXISTS "{index_name}"'))

        table.create(conn)
        conn.execute(text(
            f"INSERT INTO {name} ({column_list}) "
            f"SELECT {column_list} FROM {scratch}"
        ))
        conn.execute(text(f"DROP TABLE {scratch}"))


def _allow_one_subtitle_flag_per_track() -> None:
    """
    Move subtitle_language_flags off UNIQUE(file_id) onto
    UNIQUE(file_id, stream_index).

    One row per file meant a file with several undefined subtitle tracks
    could only ever offer one of them for review, while extraction wrote a
    separate .srt for each — so the rest kept "und" in their filenames
    with no way to correct them.

    SQLite cannot drop a UNIQUE constraint, so this is a table rebuild.
    Existing rows carry over untouched: they are already unique per file
    and therefore unique per (file, stream) too.

    No-op once the constraint is right, so it is safe on every startup and
    on fresh installs.
    """
    inspector = inspect(engine)
    if "subtitle_language_flags" not in set(inspector.get_table_names()):
        return

    uniques = inspector.get_unique_constraints("subtitle_language_flags")
    if not any(u["column_names"] == ["file_id"] for u in uniques):
        return

    logger.info(
        "Migrating database: allowing one subtitle language flag per track"
    )

    from app.database.models import SubtitleLanguageFlag

    columns = {c["name"] for c in
               inspector.get_columns("subtitle_language_flags")}
    _rebuild_table(SubtitleLanguageFlag.__table__, columns)


def _allow_one_audio_flag_per_track() -> None:
    """
    Move audio_language_flags off UNIQUE(file_id) onto
    UNIQUE(file_id, stream_index), and give it an origin column.

    One row per file could flag only one audio track, while a file with
    several undefined tracks needs each answered on its own — they often
    hold different languages.

    The same rebuild as the subtitle table, for the same reason: SQLite
    cannot drop a UNIQUE constraint. Existing rows carry over, already
    unique per file and so unique per (file, stream). The rebuild copies
    only the columns the old shape had, so each row takes origin's server
    default, "mismatch" — correct for all of them, since until now only
    decision.audio_language_mismatch wrote to this table.

    No-op once the constraint is right, so it is safe on every startup and
    on fresh installs.
    """
    inspector = inspect(engine)
    if "audio_language_flags" not in set(inspector.get_table_names()):
        return

    uniques = inspector.get_unique_constraints("audio_language_flags")
    if not any(u["column_names"] == ["file_id"] for u in uniques):
        return

    logger.info(
        "Migrating database: allowing one audio language flag per track"
    )

    columns = {c["name"] for c in
               inspector.get_columns("audio_language_flags")}
    _rebuild_table(AudioLanguageFlag.__table__, columns)


def _migrate_schema() -> None:
    """
    Add columns introduced after the initial release to existing databases.

    Base.metadata.create_all() only creates missing TABLES — it never alters
    existing ones. SQLite supports simple ADD COLUMN migrations, so for each
    (table, column, DDL) below we check whether the column already exists and
    add it if not. Safe to run on every startup.
    """
    migrations = [
        ("tracks", "is_hearing_impaired",
         "ALTER TABLE tracks ADD COLUMN is_hearing_impaired BOOLEAN DEFAULT 0"),
        ("tracks", "is_dub",
         "ALTER TABLE tracks ADD COLUMN is_dub BOOLEAN DEFAULT 0"),
        # No DEFAULT: null is "never read", which a job refreshes when it
        # starts and the next scan that probes the file fills in.
        ("tracks", "language_ietf",
         "ALTER TABLE tracks ADD COLUMN language_ietf TEXT"),
        ("media_files", "subtitle_overrides",
         "ALTER TABLE media_files ADD COLUMN subtitle_overrides TEXT"),
        ("media_files", "audio_language_overrides",
         "ALTER TABLE media_files ADD COLUMN audio_language_overrides TEXT"),
        ("media_files", "audio_language_ignored",
         "ALTER TABLE media_files ADD COLUMN audio_language_ignored BOOLEAN DEFAULT 0"),
        ("media_files", "subtitle_language_overrides",
         "ALTER TABLE media_files ADD COLUMN subtitle_language_overrides TEXT"),
        ("media_files", "subtitle_language_ignored",
         "ALTER TABLE media_files ADD COLUMN subtitle_language_ignored BOOLEAN DEFAULT 0"),
        ("media_files", "und_audio_threshold_acknowledged",
         "ALTER TABLE media_files ADD COLUMN und_audio_threshold_acknowledged BOOLEAN DEFAULT 0"),
        ("media_files", "reevaluate_after_job",
         "ALTER TABLE media_files ADD COLUMN reevaluate_after_job BOOLEAN DEFAULT 0"),
        # No DEFAULT, deliberately: existing rows must come out null, which
        # is what tells the worker their fonts were never counted. A
        # default of 0 would record every existing file as probed and
        # font-free, and the worker would never look.
        ("media_files", "font_attachments",
         "ALTER TABLE media_files ADD COLUMN font_attachments INTEGER"),
        # No DEFAULT either, for the same reason: null tells the worker the
        # file was never looked at for the signs of a recording, so it
        # looks at pickup.
        ("media_files", "recording_signs",
         "ALTER TABLE media_files ADD COLUMN recording_signs TEXT"),
        # No DEFAULT, as for recording_signs: null tells the worker the file
        # was never looked at for Dolby Vision, so it looks at pickup.
        ("media_files", "dolby_vision",
         "ALTER TABLE media_files ADD COLUMN dolby_vision TEXT"),
        # No DEFAULT, as for recording_signs: null says the file was never
        # looked at for the tags an MP4 would lose, which its next scan
        # that probes it, or its next job, does.
        ("media_files", "mp4_lost_tags",
         "ALTER TABLE media_files ADD COLUMN mp4_lost_tags TEXT"),
        # No DEFAULT, as for recording_signs: null says the file was never
        # looked at for cover art, so a re-check probes it
        # (scanner._process_file).
        ("media_files", "cover_art",
         "ALTER TABLE media_files ADD COLUMN cover_art TEXT"),
        ("queue_items", "review_subtitles",
         "ALTER TABLE queue_items ADD COLUMN review_subtitles TEXT"),
        ("queue_items", "review_reason",
         "ALTER TABLE queue_items ADD COLUMN review_reason TEXT"),
        ("queue_items", "sonarr_series_id",
         "ALTER TABLE queue_items ADD COLUMN sonarr_series_id INTEGER"),
        ("queue_items", "radarr_movie_id",
         "ALTER TABLE queue_items ADD COLUMN radarr_movie_id INTEGER"),
        ("queue_items", "is_new_file",
         "ALTER TABLE queue_items ADD COLUMN is_new_file BOOLEAN DEFAULT 1"),
        ("queue_items", "held_for_links",
         "ALTER TABLE queue_items ADD COLUMN held_for_links BOOLEAN DEFAULT 0"),
        ("queue_items", "swap_record",
         "ALTER TABLE queue_items ADD COLUMN swap_record TEXT"),
        # No DEFAULT: an existing row's plan was made without profiles.
        ("queue_items", "profile_name",
         "ALTER TABLE queue_items ADD COLUMN profile_name TEXT"),
        ("planned_actions", "target_language",
         "ALTER TABLE planned_actions ADD COLUMN target_language TEXT"),
        ("plex_analyze_backlog", "expected_language",
         "ALTER TABLE plex_analyze_backlog ADD COLUMN expected_language TEXT"),
        ("plex_analyze_backlog", "expected_audio_languages",
         "ALTER TABLE plex_analyze_backlog ADD COLUMN expected_audio_languages TEXT"),
        ("revert_points", "detached_at",
         "ALTER TABLE revert_points ADD COLUMN detached_at DATETIME"),
        ("revert_points", "processed_digest",
         "ALTER TABLE revert_points ADD COLUMN processed_digest TEXT"),
        ("subtitle_language_flags", "extracted_path",
         "ALTER TABLE subtitle_language_flags ADD COLUMN extracted_path TEXT"),
        # No DEFAULT: null is "not told", which is what every existing row is.
        ("media_files", "original_language",
         "ALTER TABLE media_files ADD COLUMN original_language TEXT"),
        ("webhook_intake", "original_language",
         "ALTER TABLE webhook_intake ADD COLUMN original_language TEXT"),
        # DEFAULT 0: every existing add predates the forge marker, so none
        # of their AC3 tracks carries it.
        ("ac3_forge_jobs", "ac3_marked",
         "ALTER TABLE ac3_forge_jobs ADD COLUMN ac3_marked BOOLEAN DEFAULT 0"),
    ]

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    with engine.begin() as conn:
        for table, column, ddl in migrations:
            if table not in existing_tables:
                continue  # table created fresh by create_all() — already correct
            existing_columns = {c["name"] for c in inspector.get_columns(table)}
            if column not in existing_columns:
                logger.info("Migrating database: adding %s.%s", table, column)
                conn.execute(text(ddl))

    # Indexes added to columns that already existed. create_all() builds
    # indexes only for tables it creates, so adding index=True to a column on
    # an existing install has no effect without this — the column stays
    # unindexed and the query that motivated the index quietly table-scans.
    # CREATE INDEX IF NOT EXISTS is idempotent, so this is safe every startup
    # and needs no existence check of its own.
    index_migrations = [
        ("audio_language_flags", "ix_audio_language_flags_detected_language",
         "CREATE INDEX IF NOT EXISTS ix_audio_language_flags_detected_language "
         "ON audio_language_flags (detected_language)"),
        ("subtitle_language_flags", "ix_subtitle_language_flags_detected_language",
         "CREATE INDEX IF NOT EXISTS ix_subtitle_language_flags_detected_language "
         "ON subtitle_language_flags (detected_language)"),
        # detached_at is added by ALTER TABLE above on any install whose
        # revert_points.file_id was ALREADY nullable, and ALTER TABLE ADD
        # COLUMN never brings an index with it. Installs that took the
        # table-rebuild path get it for free, which is why this was missed:
        # the path that was tested was the one that worked. list_detached
        # orders by this column, so without it that query table-scans.
        ("revert_points", "ix_revert_points_detached_at",
         "CREATE INDEX IF NOT EXISTS ix_revert_points_detached_at "
         "ON revert_points (detached_at)"),
    ]

    with engine.begin() as conn:
        for table, index_name, ddl in index_migrations:
            if table not in existing_tables:
                continue
            existing_indexes = {i["name"] for i in inspector.get_indexes(table)}
            if index_name not in existing_indexes:
                logger.info("Migrating database: adding index %s", index_name)
            conn.execute(text(ddl))


def _seed_defaults(db: Session) -> None:
    for key, value in DEFAULT_APP_SETTINGS.items():
        if db.get(AppSetting, key) is None:
            db.add(AppSetting(key=key, value=json.dumps(value)))
    db.commit()


# ── Session helpers ───────────────────────────────────────────────────────────
def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency — yields a DB session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ── Settings helpers ──────────────────────────────────────────────────────────
def get_app_settings(db: Session) -> dict[str, Any]:
    """
    Load all app settings from DB into a plain dict.

    deepcopy, not dict(). Ten of the defaults are mutable — keep_audio_languages
    and keep_subtitle_languages default to ["eng"], and scan_paths, profiles,
    plex_path_mappings and five more to [] — so a shallow copy hands every
    caller the SAME list object that lives in the module-level
    DEFAULT_APP_SETTINGS.

    Any caller doing cfg["keep_audio_languages"].append(...) would therefore
    mutate the default itself, for the lifetime of the process, for every
    subsequent request and every worker job. Nothing does that today, which is
    the only reason this has not caused a support ticket; a deep copy makes it
    impossible rather than merely unexercised.

    Only the row that is missing from the DB falls back to a default, so this
    copies at most a handful of short lists per call.

    A stored value of the wrong type falls back to the default too
    (_stored_value_fits), with a warning the first time. The settings routes
    check what they write, but a full backup restore replaces the database
    file with whatever it holds, and a row can be edited by hand; either way
    the engine took a list setting stored as "eng" as {"e", "n", "g"}, and a
    flag stored as "false" as true. fix_undefined_language's old true or
    false is converted to the three-state value it meant at every start
    (_convert_old_undefined_language_flag), so it reaches this only when
    written while the app runs.
    """
    rows = db.query(AppSetting).all()
    result = deepcopy(DEFAULT_APP_SETTINGS)      # fall back to defaults
    for row in rows:
        try:
            value = json.loads(row.value)
        except json.JSONDecodeError:
            value = row.value                    # store as raw string if broken
        if row.key in DEFAULT_APP_SETTINGS and not _stored_value_fits(row.key, value):
            if row.key not in _ignored_settings:
                _ignored_settings.add(row.key)
                logger.warning(
                    "Setting %s holds %r, which is not the kind of value it takes; "
                    "using the default, %r, until it is saved again",
                    row.key, value, DEFAULT_APP_SETTINGS[row.key])
            continue
        result[row.key] = value
    return result


# Settings already warned about this run, so a bad row is logged once rather
# than at every read.
_ignored_settings: set[str] = set()


def _stored_value_fits(key: str, value: Any) -> bool:
    """
    Whether a stored value has the basic type of the setting's default.

    Only the basic type: true or false, a whole number, text, or a list of
    text. A select's options, and an integer's range, are checked where
    values are written (settings.setting_problem), from the schema this
    module does not import.
    """
    if key == "profiles":
        # Left as it is, whatever it is. profiles.profiles_problem says what is
        # wrong with it, and nothing is processed until that is put right. Read
        # as the default it would be no profiles at all, and every library would
        # go by the main settings.
        return True
    default = DEFAULT_APP_SETTINGS[key]
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(default, list):
        return isinstance(value, list) and all(isinstance(v, str) for v in value)
    if isinstance(default, str):
        return isinstance(value, str)
    return True


# Saved in one form, ISO 639-2/B (app.core.langcodes), whichever of en, eng,
# de, deu or ger was typed, and a keep-list entry with a region or script in
# BCP 47's (langcodes.keep_entry: pt-br is saved pt-BR). The decision engine
# compares those forms, so a setting saved before this still works; saving
# it again shows the stored form on the Settings page, which reloads from
# here after a save.
_LANGUAGE_LIST_SETTINGS = {"keep_audio_languages", "keep_subtitle_languages"}
_LANGUAGE_SETTINGS = {"undefined_language_value"}


def _canonical_codes(key: str, value: Any) -> Any:
    if key in _LANGUAGE_LIST_SETTINGS and isinstance(value, list):
        out = []
        for code in value:
            if isinstance(code, str):
                code = keep_entry(code) or canonical(code)
            if code not in out:
                out.append(code)
        return out
    if key in _LANGUAGE_SETTINGS and isinstance(value, str):
        return canonical(value)
    return value


def _canonical_setting(key: str, value: Any) -> Any:
    """The form a value is saved in. The codes in a profile have the same one, and
    its name goes without the spaces around it."""
    if key == "profiles":
        return [{**profile, "name": profile["name"].strip(),
                 "settings": {k: _canonical_codes(k, v) for k, v in profile["settings"].items()}}
                for profile in value]
    return _canonical_codes(key, value)


def update_app_settings(db: Session, values: dict[str, Any]) -> dict[str, Any]:
    """
    Upsert several settings in one transaction, and return them as stored.
    Language codes are saved canonical.

    One commit for them all, so that whatever reads the settings meanwhile
    finds every new value or none, and a save that fails leaves none. Each had
    a commit of its own: with a library path and the exclude pattern for a
    folder in it saved together, something that kept asking read one without
    the other in nearly every save.
    """
    stored = {key: _canonical_setting(key, value) for key, value in values.items()}
    for key, value in stored.items():
        setting = db.get(AppSetting, key)
        if setting:
            setting.value = json.dumps(value)
        else:
            db.add(AppSetting(key=key, value=json.dumps(value)))
    db.commit()
    return stored


def update_app_setting(db: Session, key: str, value: Any) -> None:
    """Upsert a single setting value, as update_app_settings does several. Nothing
    in the app calls it; the tests and tools/testlib do."""
    update_app_settings(db, {key: value})
