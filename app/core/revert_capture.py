"""
Capturing a revert point, from inside the staging window.

This runs at the one moment where the source file and the finished output
both exist — see run_staged_subprocess's before_staging hook. It probes
both, works out what the job destroyed, and cuts those streams into a
sidecar on the recycle volume.

One revert point per file, anchored to the original
--------------------------------------------------
A revert point describes the PRISTINE file — the way it was before
Remuxarr ever touched it — not the state before the most recent job. A
second job on the same file extends the existing point rather than
adding another: it works out what is missing relative to that stored
original, and rebuilds the sidecar to hold all of it.

The alternative, one point per job, was tried first and is broken in a
way that is easy to miss. Each point fingerprints the file as its own job
left it, so the next job invalidates the previous point simply by
rewriting the file — even a job that destroys nothing, like a language
re-tag. The dropped subtitles would still be sitting on the recycle
volume, intact and permanently unreachable, and the user would be told
the file "has been modified since it was processed", blaming an outside
change for something Remuxarr did itself.

Rebuilding the sidecar needs two inputs, because neither alone has
everything: what THIS job destroyed is still in the file it was handed,
while what an EARLIER job destroyed exists only in the previous sidecar.

Nothing here writes to the database. The sidecar is produced during the
window; the row that points at it is written by the worker only once the
job has actually succeeded, because a run can still fail after this
returns (staging can hit ENOSPC) and a revert point for a job that never
happened would be worse than none. The worker owns deleting the sidecar
on those paths.

Two kinds of "no revert point", deliberately treated differently
----------------------------------------------------------------
IMPOSSIBLE — the job destroyed nothing a revert point can give back.
Nothing is wrong and nothing is failing; there is simply nothing to keep.
A job that removed no track can still have changed something a restore
puts back (restorable_changes); its point stores no tracks. One that lost
attachments alone, the fonts of a Matroska made an MP4, stores them behind
a placeholder track (ffmpeg.sidecar_placeholder). These never block a job,
whatever revert_require_point says, once the volume is known to be there:
that is looked at first, before anything is known about what the job
changed, so with it missing and revert_require_point on every job is
refused. A full disk stops only a job with something to store.

UNAVAILABLE — the volume is not mounted, the disk is full, FFmpeg failed,
or a track went from an original the app cannot write back, such as an FLV
(revert_restore.unwritable_reason): its tracks could be stored, and no
revert could ever use them. One that lost no track is IMPOSSIBLE, above.
The user asked for a revert point and the system could not provide one.
That is what revert_require_point governs: leave it off and the job
proceeds without a revert point, turn it on and the job refuses while the
source file is still untouched.

Collapsing these two would mean either failing jobs over nothing, or
silently ignoring a broken recycle volume. Both have been chosen against.
"""

import asyncio
import json
import logging
import os
from dataclasses import dataclass

from app.config import settings as app_settings
from app.core.ffmpeg import (
    _CONTAINER_FORMAT, alignment_offsets, build_sidecar_command,
    output_muxer, sidecar_placeholder,
)
from app.core.itunes_tags import to_put_back
from app.core.mkvtoolnix import matroska_record
from app.core.probe import (
    ProbeError, extract_format_info, extract_tracks, first_packet_times,
    is_faststart_mp4, probe_file, start_time,
)
from app.core.recycle import SIDECAR_SUFFIX, recycle_dir_status
from app.core.revert import build_manifest, match_streams, positional_pairs
from app.core.revert_restore import revert_blocked_reason, unwritable_reason
from app.core.subprocess_runner import AT_FAULT, unread_input

logger = logging.getLogger(__name__)


@dataclass
class CapturedRevertPoint:
    """A written sidecar, waiting for the job to succeed before it is recorded.
    sidecar_path is None for a point that stores no tracks: the job removed
    none but changed something a restore puts back (restorable_changes)."""
    sidecar_path: str | None
    sidecar_size: int
    manifest_json: str
    original_path: str
    original_container: str | None
    # Set when this extends an existing revert point rather than creating
    # one. The worker updates that row instead of inserting a second, and
    # unlinks the superseded sidecar once the new row is safely recorded —
    # in that order, so a crash in between leaves a file the orphan sweep
    # collects rather than a row pointing at nothing.
    replaces_point_id: int | None = None
    replaces_sidecar_path: str | None = None


@dataclass
class _ExistingPoint:
    """
    The revert point already held for this file.

    `manifest` is None when the row exists but cannot be built on — an
    older manifest layout, unreadable JSON, a sidecar that is no longer on
    the volume. That is deliberately NOT the same as there being no point
    at all, and conflating the two was a bug: capture created a second row
    beside the unusable one, so the file ended up with two revert points,
    two sidecars, and a revert that deleted both.
    """
    point_id: int
    sidecar_path: str | None    # None for a point that stores no tracks
    manifest: dict | None = None

    @property
    def usable(self) -> bool:
        return self.manifest is not None


def _load_existing_point(file_id: int, current_path: str) -> _ExistingPoint | None:
    """
    The revert point already held for this file, if any.

    There is at most one by design. It describes the PRISTINE original,
    not the state before the most recent job, and every later job extends
    it rather than adding another — see the module docstring.

    A point that cannot be built on — older manifest layout, unreadable
    JSON, sidecar gone from the volume, an original the app cannot write
    back, or a fingerprint that no longer matches the file — comes back
    with manifest=None rather than as nothing at all.

    The fingerprint check is the one that stops a point being extended
    onto content it does not describe, and it covers two quite different
    routes to the same corruption:

      • Something replaced the file between jobs. A Sonarr upgrade is the
        obvious one. The stored manifest describes the previous release
        and its sidecar holds that release's tracks, so extending would
        build a sidecar mixing two releases together.
      • The row is a leftover pointing at a REUSED id. clear_database
        wipes media_files without enforced foreign keys, so a surviving
        revert point keeps a file_id that the next scanned file inherits.
        Extending then reads another file's manifest entirely.

    Either way the point describes a file that is not this one, so it is
    superseded rather than built upon. Capture then starts a fresh manifest
    anchored to the current file but still SUPERSEDES that row, taking it
    over and unlinking its sidecar.

    Returning None for those cases instead is what produced duplicates:
    the unusable row survived, a second was created beside it, and the
    file had two revert points claiming to restore it. Only one could
    ever work — the older row's fingerprint stops matching the moment the
    new job rewrites the file — and a revert deleted both, so the counts
    dropped by two.
    """
    from app.core.revert import MANIFEST_VERSION
    from app.database.models import RevertPoint
    from app.database.session import SessionLocal

    with SessionLocal() as db:
        point = (
            db.query(RevertPoint)
            .filter(RevertPoint.file_id == file_id)
            .order_by(RevertPoint.created_at.desc())
            .first()
        )
        if point is None:
            return None

        try:
            manifest = json.loads(point.manifest)
        except (TypeError, ValueError):
            logger.warning(
                "Revert point %d has an unreadable manifest; replacing it",
                point.id,
            )
            return _ExistingPoint(point.id, point.sidecar_path)

        if manifest.get("version") != MANIFEST_VERSION:
            logger.warning(
                "Revert point %d uses manifest version %r, not %r; replacing it",
                point.id, manifest.get("version"), MANIFEST_VERSION,
            )
            return _ExistingPoint(point.id, point.sidecar_path)

        # An older version made one for an FLV that lost a track, an AVI that
        # lost the text subtitle inside it, or an MP4 that lost a track FFmpeg
        # cannot write into one. Extended, it took in every later job on the
        # MP4 as well, and none of them could be reverted.
        problem = unwritable_reason(point.original_container, manifest)
        if problem:
            logger.warning(
                "Revert point %d can never be used (%s); replacing it",
                point.id, problem,
            )
            return _ExistingPoint(point.id, point.sidecar_path)

        # The same rule the revert itself applies, for the same reason:
        # this point is only usable if it still describes the file in
        # front of us. Covers the missing sidecar too.
        problem = revert_blocked_reason(point, current_path)
        if problem:
            logger.warning(
                "Revert point %d no longer describes %s (%s); replacing it",
                point.id, current_path, problem,
            )
            return _ExistingPoint(point.id, point.sidecar_path)

        return _ExistingPoint(point_id=point.id,
                              sidecar_path=point.sidecar_path,
                              manifest=manifest)


class _Unavailable(Exception):
    """The recycle bin could not provide a revert point. Governed by the setting."""


def _job_part(job_id: int, forge: bool) -> str:
    """
    The job half of a sidecar's name. AC3 Forge jobs number from their own
    table, so forge job 5 and queue job 5 on the same file would otherwise
    share a name — and a forge run that failed after capture would then
    delete, as its own leftover, the sidecar the earlier job's point holds.
    """
    return f"forge{job_id}" if forge else str(job_id)


def sidecar_path_for(file_id: int, job_id: int, *, forge: bool = False) -> str:
    """
    Name a sidecar after the file and job that produced it.

    Both parts are needed. file_id alone collides when a file is processed
    twice before retention sweeps the first sidecar, and the second write
    would silently overwrite a revert point another row still points at.
    """
    return os.path.join(
        app_settings.RECYCLE_DIR,
        f"{file_id}_{_job_part(job_id, forge)}{SIDECAR_SUFFIX}",
    )


def staged_sidecar_path(file_id: int, job_id: int, *, forge: bool = False) -> str:
    """
    Where a sidecar is written before it is renamed into place.

    Named from the same two ids as the sidecar itself, NOT by appending to
    the sidecar's name. Appending makes the temporary name longer than the
    name it stands in for, and that rule already failed once in this
    codebase: a staged copy named "<final>.part" beside a media file whose
    own name was at 252 bytes could not be created at 257, and the job
    failed after FFmpeg had done the work. subprocess_runner.staged_part_path
    carries the same fix for FFmpeg's outputs.

    Nothing here is at the limit today — both parts are integers — so this
    is the rule being made uniform rather than a live failure. It is the
    rule that matters: the moment a sidecar is named after the file it
    belongs to, which is the obvious next change for anyone debugging a
    recycle bin full of numbers, the append version starts failing on
    exactly the long-named files that are hardest to reproduce.

    The ".part" suffix is load-bearing: the startup sweep collects "*.part"
    from the recycle volume, which is the only thing that collects a
    sidecar write interrupted by a crash. The retention pass ignores it,
    because it only touches names ending in SIDECAR_SUFFIX.
    """
    return os.path.join(app_settings.RECYCLE_DIR,
                        f"{file_id}_{_job_part(job_id, forge)}.part")


async def _off_loop(fn, *args):
    """
    Run blocking work on a thread instead of the event loop.

    capture() is awaited from inside run_staged_subprocess's hook, which
    runs on the main loop alongside every job's progress broadcasts and
    every HTTP handler. ffprobe on a spun-down array takes hundreds of
    milliseconds, and capture does two probes plus a database query — all
    of it synchronous, all of it previously on the loop.

    Measured at 412 ms of stalled loop per probe against 12 ms through an
    executor. That is not a slow revert; it is every OTHER job's progress
    freezing while one job finishes.
    """
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)


async def _run(cmd: list[str]) -> None:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise _Unavailable(
            f"FFmpeg failed writing the sidecar (rc={proc.returncode}): "
            f"{(stderr or b'').decode(errors='replace').strip()[:300]}"
        )
    # Half a track is no copy of it, and a revert would give it back as the
    # whole one.
    unread = unread_input(cmd, (stderr or b"").decode(errors="replace").splitlines())
    if unread:
        raise _Unavailable(f"{unread}. {AT_FAULT}")


def _located_in_inputs(manifest: dict) -> list[tuple[dict, tuple[int, int]]]:
    """
    Where a later run's sidecar command finds each stream of the original
    it can find: in the previous sidecar (input 1), or in the file the run
    was handed (input 0), by the same rule as _plan_sources but for every
    stream, kept ones included, since any of them can place its file
    (ffmpeg.alignment_offsets).
    """
    located = []
    for stream in manifest.get("streams") or []:
        if stream.get("sidecar_index") is not None:
            located.append((stream, (1, stream["sidecar_index"])))
        elif stream.get("processed_index") is not None:
            located.append((stream, (0, stream["processed_index"])))
    return located


def _language(stream: dict) -> str | None:
    """A stream's language, with none and "und" the same: FFmpeg writes "und"
    for a track that had none, and both mean no language."""
    language = stream.get("language")
    return None if language in (None, "", "und") else language


def restorable_changes(manifest: dict, produced_probe: dict,
                       matches: list[tuple[dict, int | None]]) -> list[str]:
    """
    What a restore would put back of the original that the job's output
    lacks, though it removed no track: the reasons a point that stores no
    tracks is made, as words for the log. Empty when there are none.

    Counted, because a restore writes each from the manifest
    (ffmpeg.build_restore_command): the original's container; a kept
    track's language, title or flags; the kept tracks' order. matches is
    match_streams' answer, pinned to where the job put each track where the
    job said. Nothing at all when the original's container is one the app
    has no muxer for, a FLV: the restore would refuse it (restore_layout),
    though converting one changes flags as well (the MP4 muxer makes a lone
    track of each kind the default).

    Not counted. Moving an MP4's index to the front (faststart) loses
    nothing, though a restore would move it back. File-level tags cannot
    be lost: a run that would lose one is refused before capture
    (probe.lost_file_tags). And what MKVToolNix reads of a Matroska
    original never decides alone, though a point gives it back: a job
    that keeps a Matroska file Matroska and every track either retags a
    track, which counts above, or removes only attachments, which is a
    loss with no sidecar to hold it.
    """
    original = manifest.get("container")
    if not output_muxer(original):
        return []
    changes = []
    produced = extract_format_info(produced_probe).get("container")
    if original != produced:
        changes.append(f"the {original} container")

    processed = {p["index"]: p for p in build_manifest(
        produced_probe, original_path="", original_container=None)["streams"]}
    kept = [(stream, index) for stream, index in matches if index is not None]
    for stream, index in kept:
        now = processed[index]
        what = [name for name, changed in (
            ("language", _language(stream) != _language(now)),
            ("title", (stream.get("title") or None) != (now.get("title") or None)),
            ("flags", sorted(stream.get("disposition") or [])
             != sorted(now.get("disposition") or [])),
        ) if changed]
        if what:
            changes.append(f"stream {stream.get('index')}'s {' and '.join(what)}")
    order = [index for _stream, index in kept]
    if order != sorted(order):
        changes.append("the track order")
    return changes


def _plan_sources(
    lost: list[dict], *, has_previous_sidecar: bool, first_job: bool | None = None,
) -> list[tuple[dict, int, int]]:
    """
    Work out where each lost stream can be read from RIGHT NOW.

    Input 0 is the file this job was handed; input 1, when there is one,
    is the revert point's previous sidecar. Streams THIS job destroyed are
    still in input 0, at the index the previous capture recorded for them.
    Streams an EARLIER job destroyed are only in input 1.

    The sidecar is checked first. A capture gives a stream a place in one
    or the other, never both, but attaching a point by hand to a changed
    file can give a stored one a place in the file as well
    (revert_match.attach). The sidecar copy is the one that came out of the
    pristine original, while the copy in input 0 has been through however
    many jobs since and may have been re-tagged or re-encoded on the way,
    if it is the same track at all.

    first_job says whether this is the point's first run, where a stream
    not yet annotated is still at its original index. Taken from
    has_previous_sidecar when not given, which was the same question until
    a point could store no tracks: one being extended has no previous
    sidecar, and its streams have been re-indexed all the same.

    Raises _Unavailable for a stream in neither. Refusing beats writing a
    sidecar that silently omits a track while the manifest claims it is
    there — restore would then map a slot that holds something else.

    Attachments are placed LAST, and that ordering is load-bearing rather
    than cosmetic. sidecar_index is positional — the nth source becomes
    output stream n — but the Matroska muxer does not write streams in map
    order: it emits every real track first and attachments afterwards.
    Feed it [subtitle, font, cover-art] and it writes [subtitle, cover-art,
    font], so every index from the first attachment onward points at the
    wrong stream.

    That is not hypothetical. It is what shipped, and it corrupted exactly
    the files where a non-attachment stream follows an attachment in the
    original — Matroska cover art, which the demuxer surfaces as an
    attached_pic video stream after all the fonts. Sorting here makes map
    order and file order the same by construction, and capture verifies it
    against the written file rather than trusting this comment.
    """
    ordered = ([s for s in lost if s.get("type") != "attachment"]
               + [s for s in lost if s.get("type") == "attachment"])

    if first_job is None:
        first_job = not has_previous_sidecar
    sources: list[tuple[dict, int, int]] = []
    for stream in ordered:
        sidecar_index = stream.get("sidecar_index")
        processed_index = stream.get("processed_index")

        if has_previous_sidecar and sidecar_index is not None:
            sources.append((stream, 1, sidecar_index))
        elif processed_index is not None:
            sources.append((stream, 0, processed_index))
        elif first_job:
            # A file's first job: nothing has been re-indexed yet, so the
            # stream is still where the original said it was.
            sources.append((stream, 0, stream["index"]))
        else:
            raise _Unavailable(
                f"Stream {stream.get('index')} of the original is in "
                f"neither the current file nor the previous sidecar."
            )
    return sources


def _discard_partial(staged: str) -> None:
    """Remove a sidecar write that did not complete; already gone is fine."""
    try:
        os.remove(staged)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("Could not remove the partial sidecar %s: %s", staged, exc)


def _pins(
    manifest: dict,
    input_probe: dict,
    produced_probe: dict,
    removed: frozenset[int],
    *,
    extend: bool,
    added: frozenset[int] = frozenset(),
) -> dict[int, int | None]:
    """
    Where this run put each original stream it was handed, for
    match_streams' pinned: a manifest stream's "index" -> the processed
    stream it became, or None for one the run removed. added is the
    output streams the run made from nothing, the AC3 a Forge add writes:
    left out before pairing, they would otherwise make positional_pairs
    leave every audio track out, as the count it kept no longer matches.

    A stream is found in the input by the index it has there: its own index
    on a first job, where the input is the original; the processed_index
    the previous capture recorded on a later one. A stream positional_pairs
    could not place (attachments, covers, data streams, a type whose count in
    the output is not what the run kept) is not pinned: those are matched
    from the files, as before.

    A stream the sidecar holds is pinned as lost too, as no run brings one
    back. Left to the matching, a German AC3 5.1 a job had dropped was paired
    with the AC3 5.1 a Forge add made after it, alike in codec, channels and
    sample rate. The capture took it for still in the file, so it rebuilt the
    sidecar without it, or never looked for it there again, and a revert put
    the English Forge track in its place. A later job on the forged file did
    the same. It is the sidecar that is asked, not whether the stream has a
    place in the file: a point attached by hand to a changed file is matched
    from the files alone (revert_match.attach), as any attached one once was,
    and that can give a stored stream such a place.

    Not where the tracks of its type do not add up: the kept ones are matched
    there, and a stored one can have a copy among them (match_streams stores
    every look-alike when it cannot tell which went), which another would
    then be given. Fonts and covers are always matched, but have no such
    copy: a job drops those that look alike together.
    """
    mapping, left_out = positional_pairs(
        extract_tracks(input_probe),
        [t for t in extract_tracks(produced_probe) if t["stream_index"] not in added],
        removed)
    uncounted = {kind for kind, _kept, _in_output in left_out}
    pins: dict[int, int | None] = {}
    for stream in manifest.get("streams", []):
        source = stream.get("processed_index") if extend else stream.get("index")
        stored = stream.get("sidecar_index") is not None
        if source in removed or (stored and stream.get("type") not in uncounted):
            pins[stream["index"]] = None
        elif source in mapping:
            pins[stream["index"]] = mapping[source]
    return pins


def _forge_moved(
    input_probe: dict,
    produced_probe: dict,
    added_audio: int | None,
    removed_audio: int | None,
) -> tuple[frozenset[int] | None, frozenset[int]]:
    """
    The input stream an AC3 Forge undo strips, and the output stream an add
    makes, for _pins: (removed, added), each a stream index found from the
    AC3's place among the audio tracks. (None, empty) when neither is given
    or the place is not there, so capture matches from the files.
    """
    def audio(probe: dict) -> list[int]:
        return [t["stream_index"] for t in extract_tracks(probe)
                if t["track_type"] == "audio"]

    if added_audio is not None:
        made = audio(produced_probe)
        if 0 <= added_audio < len(made):
            return frozenset(), frozenset([made[added_audio]])
    elif removed_audio is not None:
        had = audio(input_probe)
        if 0 <= removed_audio < len(had):
            return frozenset([had[removed_audio]]), frozenset()
    return None, frozenset()


def _keep_reencoded_lost(
    matches: list[tuple[dict, int | None]],
) -> list[tuple[dict, int | None]]:
    """
    Keep a track an older version re-encoded counted as lost, whatever the
    matching says.

    A job whose audio could not be copied used to be run again with every
    kept audio track re-encoded to AAC, and capture marked each such stream
    "reencoded" in the manifest and stored its original. Nothing re-encodes
    now (worker._explain_failure), so the mark is no longer written, but a
    revert point recorded then still carries it. When the original was AAC
    too, the re-encode in the file has the same codec, channels and sample
    rate, so matching would pair the two on the next job, and _reannotate
    would drop the stored original in favour of the file's lossy copy. A
    marked stream is never paired with a later file.
    """
    return [(stream, None if stream.get("reencoded") else index)
            for stream, index in matches]


def _reannotate(
    matches: list[tuple[dict, int | None]],
    sources: list[tuple[dict, int, int]],
) -> None:
    """
    Rewrite every stream's processed_index/sidecar_index in place, now
    that both the sidecar and the processed file have changed.

    Restore could re-derive this by matching the manifest against the
    processed file again, but it should not have to: that file may have
    been re-tagged, re-scanned or partially rewritten by then, and
    re-running fuzzy matching against a moved target is exactly how a
    revert puts the wrong track back. Resolved once, here, where both
    files are known-good and one line from being swapped.

    sidecar_index is positional: build_sidecar_command maps `sources` in
    order, so the nth entry is output stream n.

    Old annotations are CLEARED, not overwritten. Overwriting alone would
    leave a stale sidecar_index on any stream that was lost before and is
    matched now — and restore prefers the sidecar when both are present,
    so it would source that track from whatever happens to sit at that
    slot in the new sidecar.
    """
    new_sidecar_indices = {id(stream): n
                           for n, (stream, _input, _index) in enumerate(sources)}
    for stream, produced_index in matches:
        stream["processed_index"] = produced_index
        stream.pop("sidecar_index", None)
        if id(stream) in new_sidecar_indices:
            stream["sidecar_index"] = new_sidecar_indices[id(stream)]


def _record_created_files(manifest: dict, created_files: list[str]) -> None:
    """
    Note the files this job created alongside the media, so a revert can
    take them away again.

    Only subtitle extraction does this today: it writes .srt files next to
    the media AND removes those subtitles from the mux, so re-embedding
    them on revert without removing the files leaves the user with each
    subtitle twice.

    Each entry carries a fingerprint as well as a path. A user who has
    since edited or replaced an extracted .srt clearly wants it, and a
    revert should not take it — the same reasoning as the sentinel on the
    media file itself, applied to a much smaller thing.

    Merged rather than replaced. A later job that extracts to a path an
    earlier job already created does not "create" it, so the earlier
    record is the one that matters and must survive the extend.

    Called by the worker AFTER the job's outputs are swapped into place,
    not from capture. Capture runs inside the staging window, and the
    extracted subtitles are staged outputs like everything else — at that
    moment they exist only under temporary names in the temp directory,
    so every stat here failed and the record came out empty. Which is
    precisely the shape of the bug this function exists to fix, arrived
    at from the other direction.
    """
    existing = {entry["path"]: entry for entry in manifest.get("created_files", [])}

    for path in created_files or []:
        if path in existing:
            continue
        try:
            stat = os.stat(path)
        except OSError:
            # The job said it would create this and did not, or something
            # removed it again already. Nothing to clean up later.
            continue
        existing[path] = {"path": path, "size": stat.st_size,
                          "mtime": stat.st_mtime}

    manifest["created_files"] = list(existing.values())


def repoint_created_file(db, file_id: int, old_path: str, new_path: str) -> None:
    """
    Follow a rename of a file a job created in any revert point that
    recorded it.

    A revert removes the subtitle files its job created, matching them by
    the path recorded at capture. Rename one without telling the revert
    point and the match fails, so reverting re-embeds the subtitle and
    leaves the sidecar behind — the user ends up with it twice, which is
    the exact duplication that cleanup exists to prevent.

    Two renames call this: Language Review naming an extracted sidecar
    after the language chosen, and Sonarr or Radarr renaming the media
    file and its sidecars with it (scanner.move_renamed_file).

    Only the path is updated. A rename preserves size and mtime, so the
    fingerprint recorded alongside it is still accurate and still protects
    a file the user has since edited.

    Never raises. The rename has already happened; a manifest that cannot
    be updated means one stale sidecar after a revert, which is untidy
    rather than harmful, and is no reason to undo what the caller did.
    """
    from app.database.models import RevertPoint
    try:
        # Filtered by file_id for cost, not for safety: the path match
        # below is what prevents another file's records being touched, and
        # extracted subtitle paths are derived from the media filename so
        # two files cannot record the same one. Without the filter this
        # would load and JSON-parse every revert point in the bin on every
        # rename.
        points = (
            db.query(RevertPoint)
            .filter(RevertPoint.file_id == file_id)
            .all()
        )
        for point in points:
            try:
                manifest = json.loads(point.manifest)
            except (TypeError, ValueError):
                continue

            entries = manifest.get("created_files") or []
            hits = [e for e in entries if e.get("path") == old_path]
            if not hits:
                continue
            for entry in hits:
                entry["path"] = new_path
            point.manifest = json.dumps(manifest)
            logger.info(
                "Revert point %d now tracks the renamed subtitle", point.id,
            )
    except Exception:
        logger.exception(
            "Could not update revert points for the renamed subtitle %s",
            new_path,
        )


def created_file_changed(db, file_id: int, path: str) -> bool:
    """
    Whether a revert point that recorded this file as one its job created
    records a different size or modification time from the file's now:
    someone has edited or replaced it since the job wrote it.

    A revert leaves such a file alone (revert_restore._remove_created_files),
    as it is no longer only what Remuxarr made. Subtitle Language Review
    applies the same test before it removes an extracted subtitle answered
    in a language that is not kept. False when no point records the file,
    which is every file when revert is off: nothing then says what the job
    wrote, and the answer, given beside the file's name, decides.
    """
    from app.database.models import RevertPoint
    try:
        stat = os.stat(path)
    except OSError:
        return False
    for point in db.query(RevertPoint).filter(RevertPoint.file_id == file_id).all():
        try:
            manifest = json.loads(point.manifest)
        except (TypeError, ValueError):
            continue
        for entry in manifest.get("created_files") or []:
            if entry.get("path") != path:
                continue
            if ((entry.get("size") is not None and entry["size"] != stat.st_size)
                    or (entry.get("mtime") is not None and entry["mtime"] != stat.st_mtime)):
                return True
    return False


async def capture(
    *,
    input_path: str,
    produced_path: str,
    file_id: int,
    job_id: int,
    app_cfg: dict,
    forge: bool = False,
    removed: frozenset[int] | None = None,
    added_audio: int | None = None,
    removed_audio: int | None = None,
) -> tuple[CapturedRevertPoint | None, str | None]:
    """
    Produce a sidecar for whatever this job destroyed.

    forge marks an AC3 Forge run rather than a queue job. It rewrites the
    file in place just as a job does, so it goes through here too. The flag
    changes the sidecar's name and the log lines, and a Forge run with no
    usable point to extend records none (see where it returns early).

    removed is the input stream indices this run dropped or extracted. Given,
    each kept track is followed to where the job put it rather than matched
    by its metadata (_pins, match_streams' pinned). None matches every
    stream from the files alone.

    An AC3 Forge run gives instead the place of its AC3 among the audio
    tracks: added_audio in the output for an add, removed_audio in the
    input for an undo, as its commands place and strip it. Its tracks are
    pinned the same way, around that AC3 (_forge_moved). Matching them from
    the files alone was a bug. A Forge run relabels nothing, but an earlier
    job may have: one that dropped a Japanese track and relabelled a kept
    English one Japanese left a file where the matching paired the dropped
    original with the relabelled track, as alike in every field it compares
    and the only such pair. Forge's capture then counted the Japanese track
    as still in the file, rebuilt the sidecar without it and deleted the
    old one, and a revert put the English track's audio in both places.
    Where the AC3 cannot be found, the files are matched as before.

    Returns (captured, error). A non-None error is returned straight to the
    staging hook and aborts the run with the source file untouched; it is
    only ever produced when revert_require_point is on.
    """
    if not app_cfg.get("revert_enabled"):
        return None, None

    require = bool(app_cfg.get("revert_require_point"))
    label = f"Forge job {job_id}" if forge else f"Job {job_id}"

    try:
        ready, reason = await _off_loop(recycle_dir_status)
        if not ready:
            raise _Unavailable(reason)

        try:
            produced_probe = await _off_loop(probe_file, produced_path)
        except ProbeError as exc:
            raise _Unavailable(f"Could not probe for a revert point: {exc}") from exc

        existing = await _off_loop(_load_existing_point, file_id, input_path)
        # A row that exists but cannot be built on is superseded, not
        # ignored: `extend` decides what to build FROM, `existing` decides
        # which row to write back to.
        extend = existing is not None and existing.usable

        # An AC3 Forge run only keeps a revert point up to date; it never
        # starts one. Adding an AC3 loses nothing, and undoing one removes
        # only the track Forge itself added. With no point to build on, the
        # file an undo is handed is the forged one, and taking that as the
        # original recorded Forge's own AC3 as an original track, stored it,
        # and a restore put back the AC3 the user had just undone. A point
        # that cannot be built on is left as it is, as an add always left
        # it, rather than replaced by one anchored to the forged file.
        #
        # A point that exists and is usable is extended as for a job. When
        # its original already held a forged AC3 (forged, then processed),
        # undoing that AC3 stores it: the point describes the file as it
        # was before the job, and that file had it.
        if forge and not extend:
            logger.info("%s: no revert point to keep up to date", label)
            return None, None

        if not extend:
            # Either this file's first job, or one whose existing point
            # cannot be built on. Both take the file they were handed as
            # the original — for a first job that is exactly right, and for
            # a superseded point it is the best available, since whatever
            # the unusable row described can no longer be reconstructed.
            try:
                original_probe = await _off_loop(probe_file, input_path)
            except ProbeError as exc:
                raise _Unavailable(
                    f"Could not probe for a revert point: {exc}"
                ) from exc
            # extract_format_info, not format_name.split(",")[0]. ffprobe
            # reports "mov,mp4,m4a,3gp,3g2,mj2" for every MP4, so taking
            # the first element yields "mov" — a real muxer, but not the
            # one this file was, and restore would write a MOV where an
            # MP4 belongs. _normalise_container already owns that
            # translation and has the matroska/webm trap documented
            # alongside it.
            container = extract_format_info(original_probe).get("container")
            # The original's layout, read now because only the first job
            # sees the original; later jobs carry this manifest forward.
            faststart = (is_faststart_mp4(input_path)
                         if _CONTAINER_FORMAT.get(container) == "mp4" else None)
            # When each stream starts, so a restore can put it back there
            # (ffmpeg.alignment_offsets).
            first_packets = await _off_loop(first_packet_times, input_path)
            # What only MKVToolNix reads of a Matroska original: recorded
            # for a restore that writes it back (mkvtoolnix.matroska_record).
            matroska = await _off_loop(matroska_record, input_path, original_probe)
            manifest = build_manifest(original_probe, original_path=input_path,
                                      original_container=container,
                                      faststart=faststart,
                                      first_packets=first_packets,
                                      matroska=matroska,
                                      own_items=await _off_loop(to_put_back, input_path))
        else:
            # A later job. The manifest is NOT rebuilt from input_path —
            # that file is already a processed version, and treating it as
            # the original is exactly the bug this design replaces: each
            # job would anchor to the last one's output, so reverting
            # would only ever undo the most recent job while the earlier
            # losses stayed gone.
            manifest = existing.manifest
            container = manifest.get("container")

        if extend:
            # Only a first job has the file it was handed probed already.
            # Probed for every later run, an AC3 Forge run's included: its
            # start time keeps the previous sidecar's streams in time with
            # it (build_sidecar_command), as well as giving _pins its
            # streams.
            try:
                input_probe = await _off_loop(probe_file, input_path)
            except ProbeError as exc:
                raise _Unavailable(
                    f"Could not probe for a revert point: {exc}"
                ) from exc
        else:
            input_probe = original_probe

        pinned = None
        added: frozenset[int] = frozenset()
        if forge and removed is None:
            removed, added = _forge_moved(input_probe, produced_probe,
                                          added_audio, removed_audio)
        if removed is not None:
            pinned = _pins(manifest, input_probe, produced_probe, removed, extend=extend,
                           added=added)
        matches = _keep_reencoded_lost(
            match_streams(manifest, produced_probe, pinned))
        lost = [stream for stream, index in matches if index is None]

        # IMPOSSIBLE, not UNAVAILABLE — see the module docstring.
        if not lost:
            # A point being extended is kept current all the same: its
            # streams have moved, and its fingerprint must name the file
            # this job leaves, or the revert refuses it as changed since.
            # One with a sidecar always has a stream lost, so only one that
            # stores no tracks gets here.
            changes = [] if extend else restorable_changes(manifest, produced_probe, matches)
            if not extend and not changes:
                logger.info(
                    "%s: nothing is missing from the original, no revert "
                    "point needed", label,
                )
                return None, None
            _reannotate(matches, [])
            previous = existing.sidecar_path if extend else None
            if extend:
                logger.info("%s: revert point kept up to date, no tracks to store", label)
            else:
                logger.info("%s: revert point %s with no tracks stored, giving back %s",
                            label, "replaced" if existing else "captured",
                            ", ".join(changes))
            try:
                size = (await _off_loop(os.path.getsize, previous)
                        if previous is not None else 0)
            except OSError as exc:
                raise _Unavailable(f"Sidecar vanished: {exc}") from exc
            return CapturedRevertPoint(
                sidecar_path=previous,
                sidecar_size=size,
                manifest_json=json.dumps(manifest),
                original_path=manifest.get("path") or input_path,
                original_container=container,
                replaces_point_id=existing.point_id if existing else None,
                replaces_sidecar_path=existing.sidecar_path if existing else None,
            ), None

        # UNAVAILABLE, and said before anything is stored. Only now that a
        # track is known to be lost: a conversion that lost none has nothing
        # to refuse over, and went its way above.
        problem = unwritable_reason(container, manifest)
        if problem:
            raise _Unavailable(problem)

        # Where each lost stream can be read from RIGHT NOW. Streams this
        # job destroyed are still in the file it was handed (input 0, at
        # the index the previous capture recorded). Streams an earlier job
        # destroyed exist only in the previous sidecar (input 1).
        # A point being extended that stores no tracks has no sidecar, and
        # nothing an earlier job destroyed to read from one.
        previous = existing.sidecar_path if extend else None
        inputs = [input_path]
        if previous is not None:
            inputs.append(previous)

        sources = _plan_sources(lost, has_previous_sidecar=previous is not None,
                                first_job=not extend)
        # Attachments alone, fonts an MP4 cannot hold, say: a placeholder
        # track first, as Matroska holds no file without one
        # (ffmpeg.sidecar_placeholder).
        if not any(stream.get("type") in ("video", "audio", "subtitle")
                   for stream, _input, _index in sources):
            sources = [(sidecar_placeholder(), -1, 0), *sources]

        sidecar = sidecar_path_for(file_id, job_id, forge=forge)
        # Staged through a .part, like FFmpeg's outputs.
        #
        # It was not, and that made two things untrue at once. The startup
        # orphan sweep claims to collect crashed sidecar writes from the
        # recycle volume, but nothing ever put a .part there, so it swept
        # a volume that could not contain what it was looking for. And a
        # crash mid-write left a TRUNCATED file at the real sidecar path,
        # which the sweep deliberately will not touch and the retention
        # orphan pass only collects an hour later.
        #
        # Writing to .part and renaming means a partial sidecar is always
        # named as one, and a complete sidecar appears atomically.
        staged = staged_sidecar_path(file_id, job_id, forge=forge)
        # A later run mixes the file it was handed with the previous
        # sidecar, and puts both in the original's timeline, as a restore
        # does, where the point recorded when each stream started.
        offsets = None
        if extend and manifest.get("start_time") is not None:
            times = {}
            for number, path in enumerate(inputs):
                found = await _off_loop(first_packet_times, path)
                times.update(((number, index), time) for index, time in found.items())
            offsets = alignment_offsets(manifest, _located_in_inputs(manifest), times)
        # No handler for SidecarUnsupported: its one refusal, attachments
        # alone, cannot happen here, as the placeholder above comes first.
        # The handler that went ahead without a revert point could not be
        # reached once the placeholder came, and turning it into a refusal
        # survived the whole suite, so it went.
        cmd = build_sidecar_command(inputs, staged, sources,
                                    first_input_start=start_time(input_probe),
                                    offsets=offsets)

        # From here until the rename, a .part may exist. Any way out of
        # this block but the rename removes it: FFmpeg failing part-way, the
        # layout check refusing what it wrote, the rename itself failing —
        # and cancellation, which is a BaseException and would slip past
        # an "except Exception". Left behind, a .part is collected only by
        # the startup sweep, counts against nothing, and on a nearly full
        # volume each failed attempt added another. Removed synchronously:
        # a cancelled task may not get to await anything more.
        try:
            await _run(cmd)

            # Check the sidecar we just wrote actually has the layout the
            # indices assume. sidecar_index is positional, and _plan_sources
            # orders attachments last so map order and file order coincide —
            # but that is a claim about the Matroska muxer, not a guarantee,
            # and it is the exact claim that was wrong before. A mismatch means
            # every index past the divergence points at the wrong stream, which
            # produces a revert that succeeds and rebuilds the file with tracks
            # and metadata shuffled. Refusing is the only safe answer.
            try:
                written = await _off_loop(probe_file, staged)
            except ProbeError as exc:
                raise _Unavailable(f"Could not read the sidecar just written: {exc}") from exc

            expected = [stream.get("type") for stream, _i, _x in sources]
            actual = [s.get("codec_type") for s in written.get("streams", [])]
            if expected != actual:
                raise _Unavailable(
                    f"The sidecar was written with a different stream order than "
                    f"requested ({actual} rather than {expected}); refusing to "
                    f"record indices that would point at the wrong streams."
                )

            # Re-resolve where every original stream lives, now that both the
            # sidecar and the processed file have changed. _reannotate's
            # docstring covers why it happens here and not at restore time,
            # and what sidecar_index means; that reasoning lived in both
            # places and only one copy would get corrected.
            # Renamed only once the layout check has passed, so a sidecar at
            # the real path is always one that was written completely AND
            # verified.
            try:
                await _off_loop(os.replace, staged, sidecar)
            except OSError as exc:
                raise _Unavailable(f"Could not stage the sidecar into place: {exc}") from exc
        except BaseException:
            _discard_partial(staged)
            raise

        _reannotate(matches, sources)

        try:
            size = await _off_loop(os.path.getsize, sidecar)
        except OSError as exc:
            raise _Unavailable(f"Sidecar vanished after being written: {exc}") from exc

        logger.info(
            "%s: revert point %s (%d stream(s) from the original, "
            "%.1f MB) → %s",
            label,
            "extended" if extend else ("replaced" if existing else "captured"),
            len(lost), size / 1024 / 1024, sidecar,
        )
        return CapturedRevertPoint(
            sidecar_path=sidecar,
            sidecar_size=size,
            manifest_json=json.dumps(manifest),
            original_path=manifest.get("path") or input_path,
            original_container=container,
            replaces_point_id=existing.point_id if existing else None,
            replaces_sidecar_path=existing.sidecar_path if existing else None,
        ), None

    except _Unavailable as exc:
        if require:
            # Aborts the run. The source file has not been touched at this
            # point, so the cost is the wasted remux and nothing else —
            # which is the only reason refusing is a reasonable option.
            logger.error(
                "%s: refusing to process %s without a revert point — %s",
                label, input_path, exc,
            )
            return None, (f"No revert point could be recorded: {exc} "
                          f"(Fail Jobs That Cannot Be Reverted is on)")

        logger.warning(
            "%s: proceeding without a revert point for %s — %s",
            label, input_path, exc,
        )
        return None, None
