"""
Executing a revert — putting a file back the way it was.

Everything destructive about this feature lives here. Capture writes a
file to a volume nobody else touches; this overwrites the user's media.
The shape of the module follows from that:

  • Refuse loudly rather than restore approximately. Every precondition
    is checked before FFmpeg is started, and a failed check leaves the
    file exactly as it was.
  • Use the same staged write as everything else, so a crash mid-restore
    cannot leave a truncated file where a working one was.
  • Do the database work only after the file on disk is correct, and
    never let a bookkeeping failure turn a successful restore into a
    reported failure — the bytes are right, and a stale row is fixed by
    the next scan.

The sentinel check
------------------
processed_size/processed_mtime record the file as the job left it. If
they no longer match, something else has written to the file since —
Sonarr upgrading the episode is the obvious one — and the sidecar
describes tracks belonging to a different release. Muxing them in would
produce a file that plays and is quietly wrong. So a mismatch refuses,
and says which of the two changed. When only the mtime changed, the
point's sampled digest of the content decides: Radarr and Sonarr move a
file's mtime to its release date when they scan it, and that changes
nothing a revert depends on (revert_fingerprint).

This is deliberately not MediaFile.size/mtime, which several routes reset
to the -1/-1.0 dismissal sentinels and so cannot be trusted here.

Revert goes all the way back
---------------------------
A file has at most one revert point, describing the PRISTINE original,
extended by every job that touches it. So a revert restores the file as
it was before Remuxarr ever ran, not merely as it was before the most
recent job — and there is nothing left to revert afterwards, which is why
the point is consumed on success.

The delete below is still written as "every point for this file" rather
than "the one we used". Under the current model those are the same thing;
written the narrow way, a stray second row would survive with a sidecar
nothing could reach and a fingerprint that could never match again.

Where a revert writes
---------------------
To the file as it is called NOW, with the original extension — see
restore_destination. Not to the path recorded at capture: that is only
right while nobody has renamed the file, and a point matched back to a
renamed file still carries it. Writing there put the file back under its
old name, deleted the renamed one, and failed outright when the folder had
been renamed too.
"""

import json
import logging
import asyncio
import os
import shutil
from dataclasses import dataclass

from app.config import settings as app_settings
from app.core import itunes_tags, mkvtoolnix
from app.core.ffmpeg import (
    RestoreUnsupported,
    _pick_temp_dir,
    build_restore_command,
    copy_cover_out,
    lost_encoder_delays,
    output_muxer,
    restore_layout,
    text_subtitle_in_avi,
    times_to_generate,
    unwritable_tracks,
)
from app.core.mkvtoolnix import RecordToWrite, bcp47_languages, with_bcp47, write_matroska_record
from app.core.probe import (QUICKTIME_BRAND, ProbeError, dolby_vision, extract_format_info,
                            first_packet_times, rebuilt_track_indices,
                            extract_tracks, probe_file, start_time)
from app.core.recycle import delete_sidecar
from app.core.revert_fingerprint import same_content
from app.core.sidecar_names import rename_after_path_change, sidecars_beside
from app.core.stream_check import Wanted, lost_tracks
from app.core.subprocess_runner import StagedOutput, run_staged_subprocess

logger = logging.getLogger(__name__)


@dataclass
class RestoreOutcome:
    success: bool
    error: str | None = None
    restored_path: str | None = None


def revert_blocked_reason(point, path: str) -> str | None:
    """
    Why this revert point cannot be used on `path` right now, or None.

    The checks on the revert point and the file it describes: is the
    sidecar there, and is the file still the one the job left. Capture
    uses this to decide whether a new job can extend the point, so it must
    say nothing about where a revert would write — see
    restore_blocked_reason, which adds that for the revert and the list.

    Deliberately covers ALL of them, not just the fingerprint. A missing
    sidecar is the likelier reason on a bin that retention has been
    through, and a version checking only the fingerprint reports those as
    restorable and is wrong in exactly the way this is meant to prevent.

    Cheap enough to run per row: two stats, no probing, and about 3 MiB
    read when only the mtime differs (revert_fingerprint.same_content),
    which settle_fingerprint makes happen once per change. A point that
    stores no tracks has no sidecar to miss (models.RevertPoint.sidecar_path).
    """
    if point.sidecar_path is not None and not os.path.exists(point.sidecar_path):
        return ("The stored tracks for this revert point are missing from the "
                "recycle volume.")

    if not os.path.exists(path):
        return f"{path} is no longer on disk."

    try:
        stat = os.stat(path)
    except OSError as exc:
        return f"{path} cannot be read: {exc}"

    name = os.path.basename(path)
    if point.processed_size is not None and stat.st_size != point.processed_size:
        return (
            f"{name} has changed size since it was processed "
            f"({point.processed_size} → {stat.st_size} bytes). It has probably "
            f"been replaced or upgraded, and these stored tracks belong to the "
            f"previous version."
        )
    if (point.processed_mtime is not None and stat.st_mtime != point.processed_mtime
            and not same_content(point, path)):
        return (
            f"{name} has been modified since it was processed. These stored "
            f"tracks belong to the previous version."
        )
    return None


def _read_manifest(point) -> dict:
    """The point's manifest, or an empty one where it cannot be read."""
    try:
        return json.loads(point.manifest)
    except (TypeError, ValueError):
        return {}


def recorded_path(point, manifest: dict | None = None) -> str | None:
    """Where the file lived when the point was captured."""
    if manifest is None:
        manifest = _read_manifest(point)
    return manifest.get("path") or point.original_path


def restore_destination(original_path: str, current_path: str) -> str:
    """
    Where a revert writes: the current file's folder and name, with the
    original file's extension.

    A job only ever changes the extension (determine_output_path), so for a
    file nobody has renamed this IS the recorded path, and an MKV turned
    into X.mp4 comes back as X.mkv. For a renamed file it keeps the name
    the user, or Sonarr, gave it.
    """
    return (os.path.splitext(current_path)[0]
            + os.path.splitext(original_path)[1])


def unwritable_reason(container: str | None, manifest: dict) -> str | None:
    """
    Why an original in this container, with the streams this manifest
    records, cannot be put back, or None.

    Its container is one FFmpeg is given no muxer for (ffmpeg.output_muxer),
    which of the files Remuxarr takes is only an FLV; or it is an AVI with a
    text subtitle inside, which FFmpeg writes into none
    (ffmpeg.text_subtitle_in_avi); or an MP4 or a TS with a track FFmpeg reads
    from one and cannot write into one, such as closed captions or a Blu-ray's
    PGS subtitles (ffmpeg.unwritable_tracks), which a job can have removed. A
    restore fails on each but the TS, where it reported success without the
    track and deleted the stored copy. So a revert point for one is no use to
    anybody: capture makes none, builds on none made before it knew that, and
    the list offers no revert for those. No job starts on such an AVI any more
    (decision.analyze_file), so of those there are only the points made
    before. A cover is no track here: the MP4 muxer writes it as an image,
    a BMP too, which it takes as no video.

    A container of None is not known rather than not writable, and the
    restore says what is wrong with such a point.
    """
    streams = manifest.get("streams") or ()
    if text_subtitle_in_avi(container, [s.get("codec") for s in streams
                                        if s.get("type") == "subtitle"]):
        return ("FFmpeg cannot write a text subtitle into an AVI, so the original "
                "cannot be put back.")
    quicktime = (manifest.get("format_tags") or {}).get("major_brand") == QUICKTIME_BRAND
    unwritable = unwritable_tracks(
        container,
        [(s["type"], s.get("codec")) for s in streams
         if s.get("type") in ("video", "audio", "subtitle")
         and "attached_pic" not in (s.get("disposition") or ())],
        quicktime)
    if unwritable:
        return f"FFmpeg cannot write {unwritable}, so the original cannot be put back."
    if container is None or output_muxer(container) is not None:
        return None
    return (f"Remuxarr cannot write {container.upper()} files, so the original "
            f"cannot be put back.")


def restore_blocked_reason(point, path: str,
                           manifest: dict | None = None) -> str | None:
    """
    Why a revert of this point onto `path` would be refused, or None.

    Shared by the revert itself and by the listing the UI renders, and that
    sharing is the point: written twice they drift, and the drift is
    invisible in the direction that matters — the list keeps offering
    Revert on entries the revert then refuses, so the button appears
    broken rather than the file appearing changed.

    Adds two checks to revert_blocked_reason: that the original is a file
    the app can write (unwritable_reason), and that the destination, when it
    is not the file itself, is free. Something already there is a file the
    user has, and the staged write would replace it without asking. The
    message leads with the name because the failure toast keeps only the
    first 60 characters.

    Cheap enough to run per row: a few stats, no probing.
    """
    if manifest is None:
        manifest = _read_manifest(point)
    problem = (unwritable_reason(point.original_container, manifest)
               or revert_blocked_reason(point, path))
    if problem:
        return problem

    original = recorded_path(point, manifest)
    if not original:
        return "This revert point does not record where the file came from."

    destination = restore_destination(original, path)
    if destination != path and os.path.lexists(destination):
        return (
            f'Another file already exists as "{os.path.basename(destination)}", '
            f"and reverting would overwrite it. Move or rename that file, "
            f"then revert."
        )
    return None


def _remove_created_files(manifest: dict) -> None:
    """
    Take away the files the job put next to the media, now that their
    content is back inside it.

    Subtitle extraction writes .srt files AND removes those subtitles from
    the mux. A revert re-embeds them, so leaving the files behind gives
    the user every extracted subtitle twice — which players show as
    duplicate tracks.

    Only files this job CREATED are listed (the worker checks before
    running), and each is removed only if it is still byte-for-byte what
    the job wrote. Someone who has since edited or replaced an extracted
    .srt clearly wants it, and a revert taking it would be destroying
    something Remuxarr did not make.

    Never raises. The media file is already restored at this point; a
    subtitle file that cannot be removed is untidy, not a failure, and
    reporting it as one would send the user to retry a revert that has
    already happened.
    """
    for entry in manifest.get("created_files") or []:
        path = entry.get("path")
        if not path:
            continue
        try:
            stat = os.stat(path)
        except OSError:
            continue    # already gone; nothing to do

        if (entry.get("size") is not None and stat.st_size != entry["size"]) or \
           (entry.get("mtime") is not None and stat.st_mtime != entry["mtime"]):
            logger.info(
                "Leaving %s alone: it has changed since the job wrote it",
                path,
            )
            continue

        try:
            os.remove(path)
            logger.info("Removed %s, extracted by the job being reverted", path)
        except OSError as exc:
            logger.warning("Could not remove %s: %s", path, exc)


@dataclass
class _Plan:
    """Everything needed to run a restore, read out of the database once."""
    point_id: int
    file_id: int
    current_path: str
    sidecar_path: str | None    # None for a point that stores no tracks
    manifest: dict
    original_path: str
    destination: str
    # Size and mtime of the file _plan's checks passed, which must still be
    # there at the swap.
    source_print: tuple[int, float] | None = None


def _plan(db, point_id: int) -> tuple[_Plan | None, str | None]:
    """Validate a revert point and read out what running it needs."""
    from app.database.models import MediaFile, RevertPoint

    point = db.get(RevertPoint, point_id)
    if point is None:
        return None, "That revert point no longer exists."

    media = db.get(MediaFile, point.file_id)
    if media is None:
        return None, "The file this revert point belongs to is no longer tracked."

    try:
        manifest = json.loads(point.manifest)
    except (TypeError, ValueError) as exc:
        return None, f"This revert point's manifest is unreadable: {exc}"

    # ── Preconditions ───────────────────────────────────────────────────
    # The size and mtime first: a file put there after the checks is not the
    # one that passed them.
    from app.core.worker import _fingerprint
    source_print = _fingerprint(media.path)
    problem = restore_blocked_reason(point, media.path, manifest)
    if problem:
        return None, problem

    original_path = recorded_path(point, manifest)
    return _Plan(
        point_id=point.id,
        file_id=media.id,
        current_path=media.path,
        sidecar_path=point.sidecar_path,
        manifest=manifest,
        original_path=original_path,
        destination=restore_destination(original_path, media.path),
        source_print=source_print,
    ), None


def _timeout_seconds(app_cfg: dict) -> float | None:
    """
    The FFmpeg time limit for a revert: job_timeout_minutes, as jobs and
    forge runs use. A revert reads and writes the whole file as a job does,
    and without a limit a stalled FFmpeg — a share that stops answering —
    kept the file locked against every other writer until a restart.
    0 or empty means no limit, as it does for jobs.
    """
    minutes = app_cfg.get("job_timeout_minutes", 120)
    return float(minutes) * 60 if minutes else None


def _apply(db, plan: _Plan, restored_path: str) -> None:
    """
    Bring the database back in line with the file that is now on disk.

    Deliberately mirrors _finish_job's post-success bookkeeping, for the
    same reasons documented there — most importantly the Track refresh,
    without which every future delta scan skips this file and its rows
    describe a version that no longer exists.

    Never raises. The restore has already succeeded and the bytes on disk
    are correct; a bookkeeping failure is fixed by the next full rescan
    and must not be reported to the user as a failed revert.
    """
    from app.core.scanner import (_delete_media_file_and_related, forget_answers,
                                  rekey_language_flags, replace_track_rows)
    from app.database.models import (AudioLanguageFlag, MediaFile, RevertPoint,
                                      SubtitleLanguageFlag)

    media = db.get(MediaFile, plan.file_id)
    if media is None:
        return

    if restored_path != media.path:
        # Same stale-row hazard _finish_job handles: a MediaFile row from
        # an earlier cycle may already own this path, and the UNIQUE
        # constraint would reject the update.
        stale = (
            db.query(MediaFile)
            .filter(MediaFile.path == restored_path, MediaFile.id != media.id)
            .first()
        )
        if stale:
            # With everything that refers to it, as _finish_job removes one.
            # A bare delete failed on a stale row that still had a language
            # flag or a forge job (their file_id is NOT NULL), and the whole
            # update below went with it.
            logger.info("Removing stale MediaFile row for %s", restored_path)
            _delete_media_file_and_related(db, stale)
            db.flush()

        media.path = restored_path
        media.filename = os.path.basename(restored_path)
        media.directory = os.path.dirname(restored_path)

    # The delta-scan sentinels, not the restored file's real stats.
    #
    # The file now looks the way it did before the job, so the next scan
    # should evaluate it on its merits — and evaluating it is the whole
    # point of the workflow this feature exists for: revert a rule that
    # turned out wrong, change the rule, rescan.
    #
    # Status alone does not achieve that. _process_file's delta check
    # compares ONLY size and mtime against the on-disk stat and has no
    # awareness of .status, so writing the restored file's real stats
    # here is precisely what makes every future delta scan — the default,
    # and what the scheduler always uses — see "unchanged" and return
    # before probing. The file was reachable only through a forced full
    # rescan.
    #
    # This mirrored _finish_job, where the same two lines are correct:
    # there the file genuinely IS processed, so skipping it is the right
    # outcome. A revert inverts that, and the copied lines came with a
    # consequence that only made sense at the place they were copied
    # from.
    #
    # -1/-1.0 is the established spelling for "re-evaluate this" —
    # cancel_item, clear_pending, clear_dry_run, abort_job and
    # delete_history_item all write it, for this exact reason. Real files
    # never carry a negative size or mtime, so the value cannot be mistaken
    # for a measurement.
    media.size = -1
    media.mtime = -1.0

    # "unprocessed", matching history's dismissal path rather than the
    # queue cancellation ones. Both resurface a file; they differ in what
    # they claim happened to it, and a revert has put the file back to
    # never-having-been-processed, which is what last_processed=None below
    # already records. "pending" was assigned nowhere else in the app and
    # is a QueueItem status, not a MediaFile one.
    media.status = "unprocessed"
    media.last_processed = None

    # Every answer and confirmation stored for the file is forgotten, so
    # each question the restored file raises is asked again. A user who
    # reverts has most likely seen Remuxarr do something they did not want,
    # and the answers are part of what decided it: carried back, they made
    # the next scan do the same again without asking (an answer on a track
    # the job kept), and the only way out was Ask again. Done before the
    # probe, so a restored file that cannot be read is no exception.
    forget_answers(media, "reverted")

    try:
        probe_data = probe_file(restored_path, app_settings.FFPROBE_PATH)
        fmt_info = extract_format_info(probe_data)
        track_list = with_bcp47(extract_tracks(probe_data),
                                bcp47_languages(restored_path, probe_data))

        # The Language Review questions still open are moved to where their
        # tracks now sit, before the rows below are replaced, for the reason
        # rekey_language_flags gives: a question left at its processed
        # position named whichever track the revert put there, a dropped
        # French track coming back in front of the untagged one it was
        # asked about, say. They are questions, not answers, so they stay.
        # The manifest says where each original stream sat in the processed
        # file: processed_index is kept current across every job a point is
        # extended over, and the restore writes the streams back in manifest
        # order, so each one's own index is where it now sits. Nothing is
        # marked extracted, as a revert extracts nothing; an extracted
        # subtitle's question loses its row if the revert removed its
        # sidecar (_remove_created_files runs first), since the subtitle is
        # back in the file and the next scan asks about it there.
        if any(
            db.query(Flag.id).filter(Flag.file_id == media.id).first()
            for Flag in (AudioLanguageFlag, SubtitleLanguageFlag)
        ):
            mapping = {
                stream["processed_index"]: stream["index"]
                for stream in plan.manifest.get("streams", [])
                if stream.get("processed_index") is not None
            }
            rekey_language_flags(db, media.id, mapping, set())

        replace_track_rows(db, media.id, track_list)

        media.duration = fmt_info.get("duration")
        media.font_attachments = fmt_info.get("font_attachments")
        media.cover_art = fmt_info.get("cover_art")
        media.video_codec = next(
            (t["codec"] for t in track_list if t["track_type"] == "video"), None
        )
        if fmt_info.get("container"):
            media.container = fmt_info["container"]
        from app.core.forge import settle_forge_jobs
        settle_forge_jobs(db, media.id, track_list, after="revert")
    except ProbeError as exc:
        logger.warning(
            "Post-revert track refresh failed for %s: %s — Track rows may be "
            "stale until the next full rescan", restored_path, exc,
        )

    # The point has been spent: the file is back to the original it
    # described, so there is nothing left to restore. Deleting by file_id
    # rather than by id is deliberate — see the module docstring.
    for point in db.query(RevertPoint).filter(RevertPoint.file_id == media.id).all():
        delete_sidecar(point.sidecar_path)
        db.delete(point)


def _discard(paths: list[str]) -> None:
    """Remove a revert's copied-out covers, whatever became of it."""
    for path in paths:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Could not remove %s after a revert: %s", path, exc)


async def restore_revert_point(point_id: int, *, on_progress=None) -> RestoreOutcome:
    """
    Put a file back the way it was before the job that produced `point_id`.

    Validation, then a staged write, then the database. Any failure before
    the swap leaves the file untouched.
    """
    from app.database.session import SessionLocal, get_app_settings

    with SessionLocal() as db:
        plan, error = _plan(db, point_id)
        timeout_seconds = _timeout_seconds(get_app_settings(db))
    if plan is None:
        logger.info("Revert point %d refused: %s", point_id, error)
        return RestoreOutcome(success=False, error=error)

    def failed(error: str) -> RestoreOutcome:
        """One line in the log for any failure from here on. The reason is
        otherwise only in a message to the browsers open at that moment."""
        logger.error("Reverting %s failed: %s", plan.current_path, error)
        return RestoreOutcome(success=False, error=error)

    # Staged like every other write in this codebase: FFmpeg produces a
    # temp file, which is only swapped into place once it is complete. A
    # crash mid-restore therefore leaves the processed file intact rather
    # than a truncated one where a working file used to be.
    #
    # Sized from the current file, which exists. The destination often does
    # not yet — X.mkv while the file is X.mp4 — and _pick_temp_dir reads a
    # missing file as zero bytes, so TEMP_DIR would be chosen however
    # little room it had. The fallback folder is the same either way.
    temp_output = os.path.join(
        _pick_temp_dir(plan.current_path), f"revert_{point_id}.remuxarr_tmp"
    )

    # The processed file's chapter and timecode tracks, which the restore
    # leaves out, its Dolby Vision streams, which need telling FFmpeg how
    # to write back, its start time, which keeps the sidecar's streams in
    # time with its own, and whether FFmpeg has to be asked when its frames
    # are shown (build_restore_command). Read from the file, not the
    # manifest, so a point recorded before chapters were probed, or before
    # timecode tracks were left out, is covered too. A file that cannot be
    # probed here is left to FFmpeg to refuse.
    try:
        processed = await asyncio.get_running_loop().run_in_executor(
            None, probe_file, plan.current_path, app_settings.FFPROBE_PATH)
    except ProbeError:
        processed = None
    generate_times = await asyncio.get_running_loop().run_in_executor(
        None, times_to_generate, plan.current_path, processed)

    # When each stream of the two files starts now, for a point that
    # recorded when each started in the original (ffmpeg.alignment_offsets).
    # Read only for those: an older point is timed as it always was.
    stream_times = None
    if plan.manifest.get("start_time") is not None:
        stream_times = {}
        for number, path in enumerate((plan.current_path, plan.sidecar_path)):
            if path is None:
                continue
            found = await asyncio.get_running_loop().run_in_executor(
                None, first_packet_times, path, app_settings.FFPROBE_PATH)
            stream_times.update(
                ((number, index), time) for index, time in found.items())

    rebuilt = rebuilt_track_indices(processed)
    try:
        layout = restore_layout(plan.manifest, rebuilt,
                                has_sidecar=plan.sidecar_path is not None)
    except RestoreUnsupported as exc:
        return failed(str(exc))

    # A Matroska original's covers, copied out of whichever file holds each
    # to be attached again (ffmpeg.restore_layout says why). One that cannot
    # be copied stops the revert before anything is written, as it does a
    # job: the revert would otherwise give the file back without it.
    cover_paths: list[str] = []
    inputs = (plan.current_path, plan.sidecar_path)
    for n, (stream, (number, index)) in enumerate(layout.covers):
        dest = os.path.join(os.path.dirname(temp_output),
                            f"revert_{point_id}_cover_{n}.remuxarr_tmp")
        cover_paths.append(dest)
        problem = await copy_cover_out(inputs[number], index, dest)
        if problem:
            _discard(cover_paths)
            name = (stream.get("tags") or {}).get("filename")
            held_in = ("the revert point" if number == 1
                       else os.path.basename(inputs[number]))
            return failed(f"Could not copy the cover art {name} out of {held_in} to put it "
                          f"back: {problem}. Nothing was changed.")

    # Audio whose encoder delay the MP4 lost, to be moved here and marked
    # below. Not without the tools that mark it: the revert then goes on
    # without, as it does without the rest of what they write.
    encoder_delays: dict[int, int] = {}
    if mkvtoolnix.available() and shutil.which(app_settings.MKVPROPEDIT_PATH):
        sidecar = None
        if any(s.get("codec_delay") and number == 1 for s, (number, _index) in layout.mapped):
            try:
                sidecar = await asyncio.get_running_loop().run_in_executor(
                    None, probe_file, plan.sidecar_path, app_settings.FFPROBE_PATH)
            except ProbeError:
                pass
        encoder_delays = lost_encoder_delays(layout, {0: processed, 1: sidecar})

    try:
        cmd = build_restore_command(
            plan.current_path, plan.sidecar_path, temp_output, plan.manifest,
            rebuilt_tracks=rebuilt,
            dolby_vision=dolby_vision(processed),
            processed_start=None if processed is None else start_time(processed),
            stream_times=stream_times,
            cover_paths=cover_paths,
            encoder_delays=encoder_delays,
            generate_times=generate_times,
        )
    except RestoreUnsupported as exc:
        _discard(cover_paths)
        return failed(str(exc))

    # What _plan found, looked at again just before the restored file is
    # swapped in: the processed file, and nothing at the destination when
    # that is another name. Sonarr or Radarr importing an upgrade meanwhile
    # used to be overwritten by the restored original, or, after a container
    # change, deleted below as the processed copy. Both were noted only here,
    # after the probes above, and one imported during those was still
    # overwritten, by a file holding tracks of the two releases.
    from app.core.worker import _fingerprint

    async def unchanged() -> str | None:
        if _fingerprint(plan.current_path) != plan.source_print:
            detail = (f"{os.path.basename(plan.current_path)} was replaced, "
                      f"modified or removed while it was being reverted")
        elif (plan.destination != plan.current_path
              and os.path.lexists(plan.destination)):
            detail = (f"{os.path.basename(plan.destination)} appeared at the "
                      f"name the revert writes to while it ran")
        else:
            return None
        return f"{detail}. Nothing was changed."

    # What FFmpeg changed or dropped of a Matroska original, put back into
    # the finished file before it is staged (mkvtoolnix.write_matroska_record
    # says what and how): each track's BCP 47 language (an es-419 subtitle
    # came back plain Spanish, and a Keep Subtitle Languages entry of es-419
    # then matched nothing, so the next job dropped the very track the first
    # one kept) and UID, the attachments' UIDs, the segment's title and
    # UIDs, the chapters (one edition, flattened, came back) and the tags;
    # and the encoder delays of the audio moved for them above.
    # The restored file holds the streams in the order the layout maps them,
    # so stream k is the k-th mapped; a cover attached again is found by its
    # name, size and type. Points recorded before each part was have none of
    # it to put back.
    record = plan.manifest.get("matroska") or {}
    mapped = [s for s, _where in layout.mapped]
    uids = {k: s["uid"] for k, s in enumerate(mapped) if s.get("uid")}
    to_write = RecordToWrite(
        languages={k: s["language_ietf"] for k, s in enumerate(mapped) if s.get("language_ietf")},
        track_uids=uids or None,
        attachments=record.get("attachments"),
        info=record.get("info"),
        chapters=record.get("chapters"),
        tags=record.get("tags"),
        codec_delays=encoder_delays,
    )
    anything = (to_write.languages or to_write.track_uids or record) and layout.out_fmt == "matroska"

    async def put_back_matroska() -> str | None:
        try:
            restored = await asyncio.get_running_loop().run_in_executor(
                None, probe_file, temp_output, app_settings.FFPROBE_PATH)
        except ProbeError as exc:
            # Nothing written, which only audio moved for a mark cannot do
            # without.
            return (f"The restored file could not be read to finish it: {exc}. "
                    "Nothing was changed." if encoder_delays else None)
        problem = await asyncio.get_running_loop().run_in_executor(
            None, write_matroska_record, temp_output, restored, to_write)
        return f"{problem}. Nothing was changed." if problem else None

    # An MP4 original's own tags, over what FFmpeg wrote (itunes_tags). The
    # command made the room (ffmpeg._format_tag_args).
    own_items = itunes_tags.unpack(plan.manifest)

    async def put_back_mp4_tags() -> str | None:
        problem = await asyncio.get_running_loop().run_in_executor(
            None, itunes_tags.put_back, own_items, temp_output)
        return (f"The file's own tags could not be put back: {problem}. Nothing was changed."
                if problem else None)

    finish = (put_back_matroska if anything
              else put_back_mp4_tags if own_items and layout.out_fmt == "mp4" else None)

    # Its tracks counted as a job's are (worker._lost_tags_error). A revert
    # that came out without one reported success, and deleted the stored copy
    # of it. A cover is left out on both sides, as it would stand in for a
    # picture that is not there.
    async def finish_and_count() -> str | None:
        problem = await finish() if finish else None
        if problem:
            return problem
        try:
            restored = await asyncio.get_running_loop().run_in_executor(
                None, probe_file, temp_output, app_settings.FFPROBE_PATH)
        except ProbeError as exc:
            return f"The restored file could not be read: {exc}. Nothing was changed."
        lacking = await lost_tracks(
            [Wanted(stream.get("type"), inputs[number], index)
             for stream, (number, index) in layout.mapped
             if "attached_pic" not in (stream.get("disposition") or ())],
            [t["track_type"] for t in extract_tracks(restored)],
            timeout_seconds=timeout_seconds)
        return (f"The restored file lacks {lacking} of the original. Nothing was changed."
                if lacking else None)

    logger.info(
        "Reverting %s → %s", plan.current_path, plan.destination,
    )
    try:
        result = await run_staged_subprocess(
            cmd,
            [StagedOutput(temp_path=temp_output, final_path=plan.destination)],
            on_progress_line=on_progress,
            stderr_tail_lines=30,
            timeout_seconds=timeout_seconds,
            timeout_label="Revert",
            before_staging=finish_and_count,
            before_swap=unchanged,
            # The processed file's, which is the original's for any file a
            # job has written since jobs kept it. Capture records no owner,
            # so a file a job left root-owned before then is restored
            # root-owned.
            ownership_from=plan.current_path,
        )
    finally:
        _discard(cover_paths)

    if not result.success:
        return failed(result.error)

    # A container change during processing means the file lived under a
    # different extension; the restored original is now beside it and the
    # processed copy is dead weight. Only if it is still the file the revert
    # read: something can replace it in the moment after the swap, and that
    # file is not the revert's to delete.
    if plan.destination != plan.current_path and os.path.exists(plan.current_path):
        if _fingerprint(plan.current_path) != plan.source_print:
            logger.warning(
                "Not removing %s after reverting: it changed while the revert "
                "ran and is not the file the revert read", plan.current_path,
            )
        else:
            try:
                os.remove(plan.current_path)
            except OSError as exc:
                logger.warning(
                    "Could not remove the processed file %s after reverting: %s",
                    plan.current_path, exc,
                )

    # After the swap, so a failed restore leaves the extracted files where
    # they are — they are the user's only copy of those subtitles while
    # the processed file still lacks them.
    _remove_created_files(plan.manifest)

    # The processed file's name is gone now, as the original's was after
    # the job, and Sonarr or Radarr will recycle every subtitle still at a
    # name they linked to it (sidecar_names). Every subtitle named after it
    # held its name before the revert, which writes none, so all of them
    # count. One the job renamed and that is still waiting goes back to its
    # own name, linked to the path the revert has just restored. Before the
    # route asks for the rescan (worker.notify_after_revert).
    if plan.destination != plan.current_path and not os.path.exists(plan.current_path):
        rename_after_path_change(SessionLocal, plan.file_id, plan.current_path,
                                 plan.destination, sidecars_beside(plan.current_path))

    try:
        with SessionLocal() as db:
            _apply(db, plan, plan.destination)
            db.commit()
    except Exception:
        logger.exception(
            "Revert of %s succeeded on disk but its database update failed",
            plan.destination,
        )

    logger.info("Reverted %s", plan.destination)
    return RestoreOutcome(success=True, restored_path=plan.destination)
