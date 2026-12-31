"""
Generic subprocess execution + progress streaming + staged temp-file output.

This module has no knowledge of FFmpeg command-building, ProcessingDecision,
or forge jobs — it is pure infrastructure for "run a command, optionally
stream -progress pipe:1 key=value lines to a callback, then move one or more
temp output files to their final destinations on success."

Used by both the main remux/extract pipeline (app/core/ffmpeg.py) and the
AC3 forge feature (app/core/forge.py), which previously each maintained
their own separate, near-identical copy of this logic.
"""

import asyncio
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import NamedTuple

from app.config import settings as app_settings

logger = logging.getLogger(__name__)


# ── Data classes ─────────────────────────────────────────────────────────────


@dataclass
class StagedOutput:
    """One temp→final file pair to move after a successful subprocess run."""
    temp_path: str
    final_path: str


@dataclass
class SubprocessRunResult:
    success: bool
    error: str | None
    returncode: int | None = None
    # FFmpeg stopped reading a file before its end (unread_input). It exits 0
    # then, so a caller that logs a failure by its exit code asks this too.
    unread: bool = False


# ── Progress parsing ─────────────────────────────────────────────────────────


def parse_out_time_seconds(progress_kv: dict[str, str]) -> float:
    """
    Convert the 'out_time_us' field from an FFmpeg `-progress pipe:1` line
    into seconds.  Guards against FFmpeg emitting "N/A" before the first frame.
    """
    try:
        time_us = int(progress_kv.get("out_time_us", "0") or "0")
    except (ValueError, TypeError):
        time_us = 0
    return time_us / 1_000_000


# ── The progress split ───────────────────────────────────────────────────────
#
# A run has two halves and the subprocess is only the first of them. When it
# exits, its output is still in the temp directory and has to be copied to the
# destination, which on a parity-protected array is most of the wall time — 60
# seconds of a 70-second job in the report this came from. So the subprocess
# gets the first 90 per cent of the bar and the copy owns the last 10, and
# "100%" means the file is in place rather than "the subprocess has stopped".
#
# The split is fixed rather than proportional deliberately. Nothing knows the
# destination's write speed before writing to it, so weighting the two phases
# honestly would be a guess that changes per file, and a bar whose meaning
# moves is worse than one that is merely approximate.
#
# These live here, with the staging they describe, rather than in either
# adapter: ffmpeg.py and forge.py both divide their bars this way, and a
# second copy of the numbers is a second thing to keep in step.
SUBPROCESS_PROGRESS_SHARE = 90.0
STAGING_ACTION            = "Writing to disk"


def subprocess_percent(raw_percent: float) -> float:
    """A subprocess's own 0-100 scaled into the share of the bar it owns."""
    return raw_percent * SUBPROCESS_PROGRESS_SHARE / 100.0


def staging_percent(fraction: float) -> float:
    """A staging fraction (0.0-1.0) placed in the share the copy owns."""
    return (
        SUBPROCESS_PROGRESS_SHARE
        + (100.0 - SUBPROCESS_PROGRESS_SHARE) * fraction
    )


# ── File helpers ──────────────────────────────────────────────────────────────


def cleanup_temp_file(path: str) -> None:
    """Remove a temp file if it exists. Never raises — best-effort cleanup."""
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


async def probe_duration(path: str) -> float | None:
    """
    Quick ffprobe call to get duration in seconds.
    Returns None on any failure — callers must handle None gracefully.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            app_settings.FFPROBE_PATH,
            "-v", "quiet",
            "-show_entries", "format=duration",
            "-of", "csv=p=0",
            path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
        return float(stdout.decode().strip())
    except Exception:
        return None


async def count_packets(path: str, timeout_seconds: float | None = None) -> dict[int, int]:
    """
    How many packets FFmpeg reads from each track, by stream index. Reads the
    whole file. Empty when they could not be counted, or not within the time.
    ffprobe does not say when a read failed and ended the count (read_tracks
    does), but counts a file FFmpeg could not write anywhere, such as one with
    a track that is announced and empty.
    """
    _, stdout, _ = await _run_to_the_end([
        app_settings.FFPROBE_PATH, "-v", "quiet", "-count_packets",
        "-show_entries", "stream=index,nb_read_packets", "-of", "json", path], timeout_seconds)
    try:
        return {s["index"]: int(s["nb_read_packets"]) for s in json.loads(stdout)["streams"]
                if "nb_read_packets" in s}
    except (ValueError, KeyError):
        return {}


async def _run_to_the_end(cmd: list[str],
                          timeout_seconds: float | None) -> tuple[int | None, bytes, bytes]:
    """
    A command that only reads: its exit code and what it wrote. (None, b"",
    b"") when it was not done within the time. Reading a whole film can take
    minutes, so one cut off, by that or by an abort, is not left running.
    """
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout_seconds or None)
        return proc.returncode, stdout, stderr
    except asyncio.TimeoutError:
        return None, b"", b""
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


# ── A file that could not be read to its end ─────────────────────────────────

# What FFmpeg writes when reading an input fails before its end:
# "[in#0/matroska,webm @ 0x55d3] Error during demuxing: Input/output error".
_STOPPED_READING = re.compile(r"\[in#(\d+)[^\]]*\] Error during demuxing: (.*)")

AT_FAULT = "The disk or the network share it is on may be at fault."


def unread_input(cmd: list[str], stderr_lines: Iterable[str]) -> str | None:
    """
    Which of its files FFmpeg could not read to the end, and why, or None when
    it read them all. Asked whatever the exit code. No whole sentence: what it
    means for the film differs, as a job goes on when only its revert point
    could not be stored.

    FFmpeg takes a read that fails, for a bad sector or a network share that
    went away, as the end of the input: it finishes the output with what it
    had, writes the line above and exits 0 (input_thread in
    fftools/ffmpeg_demux.c, FFmpeg 8.1.3). Going by the exit code alone, a job
    put that output in place and deleted the original. One 4 KB block that
    could not be read, half way through a film of two minutes, left one of 60
    seconds, in a job recorded as a success with nothing in the log.

    That line is the only one looked for. A film that is damaged or cut short
    but can be read makes FFmpeg write others, and is processed as before: its
    output holds what FFmpeg can read of it, which is what the film had. 240
    films damaged at random did not give this line once. FFmpeg's own way to
    fail here, -xerror, also refuses a TS with a kilobyte of damage in it,
    which is converted today.
    """
    for line in stderr_lines:
        if m := _STOPPED_READING.search(line):
            inputs = [cmd[i + 1] for i, arg in enumerate(cmd[:-1]) if arg == "-i"]
            index = int(m[1])
            name = os.path.basename(inputs[index]) if index < len(inputs) else "The file"
            return f"{name} could not be read to its end ({m[2].strip()})"
    return None


class TrackRead(NamedTuple):
    packets: int
    size: int       # in bytes


# FFmpeg's own count of what it read, at -v verbose:
# "  Input stream #0:1 (audio): 432 packets read (76413 bytes); ".
_TRACK_READ = re.compile(r"Input stream #0:(\d+) \(\w+\): (\d+) packets read \((\d+) bytes\)")


async def read_tracks(path: str, indices: Iterable[int], timeout_seconds: float | None = None,
                      ) -> tuple[dict[int, TrackRead], str | None]:
    """
    What FFmpeg reads of each of these tracks, by stream index, and
    unread_input's answer. Reads the whole file and writes nothing. ({}, None)
    when that could not be done, or not within the time.

    The packets are numbered in place of their times (setts): two of TrueHD
    can have the same one, and FFmpeg writes a line about each, which came to
    25 KB for every second of film, all held here.
    """
    cmd = [app_settings.FFMPEG_PATH, "-nostdin", "-v", "verbose", "-i", path]
    for index in indices:
        cmd += ["-map", f"0:{index}"]
    cmd += ["-c", "copy", "-bsf", "setts=ts=N", "-f", "null", "-"]
    returncode, _, stderr = await _run_to_the_end(cmd, timeout_seconds)
    if returncode != 0:
        return {}, None
    lines = stderr.decode(errors="replace").splitlines()
    return {int(m[1]): TrackRead(int(m[2]), int(m[3]))
            for m in map(_TRACK_READ.search, lines) if m}, unread_input(cmd, lines)


# ── The generic executor ─────────────────────────────────────────────────────


def staged_part_path(output: StagedOutput) -> str:
    """
    Where a finished copy waits for its atomic swap into place.

    In the destination directory, because os.replace is only atomic on one
    filesystem and the swap is what guarantees a half-written file never
    appears under the final name. Named after the temp file rather than the
    final one, because appending to the final name makes the temporary
    longer than the thing it stands in for — and a media filename can
    already be at the 255-byte limit its own extension left it at.

    That failed in the wild on a sidecar: the final name fitted at 252
    bytes, the .part did not at 257, and the job failed after FFmpeg had
    already done the work. FFmpeg's own output learned this earlier, which
    is why it writes job_35106.remuxarr_tmp instead of anything derived
    from the file. This is the same fix, one step further down.

    The name is load-bearing beyond this module: the startup sweep clears
    "*.remuxarr_tmp.part" and "*.forge_tmp.part" under the scan paths, and
    without it an interrupted run leaves a copy the scanner never surfaces,
    since .part is not in MEDIA_EXTENSIONS. It matches only those two, not
    every ".part", because a library holds other programs' partial files.

    Uniqueness rests on temp paths being distinct, which they are by
    construction: two outputs of one FFmpeg run cannot share an output
    file, and the names carry the job id, so neither two outputs of one job
    nor two jobs staging into the same directory can collide.
    """
    return os.path.join(
        os.path.dirname(output.final_path),
        os.path.basename(output.temp_path) + ".part",
    )


# How much is written between flushes, and how often the event loop looks at
# the counter those flushes advance.
#
# Sized against the slow case rather than the fast one: staging to a
# parity-protected array runs at tens of MB/s, so 64 MiB is a couple of
# seconds between updates there and a fraction of one on an SSD. Smaller
# would report more often at the cost of interrupting the write more often,
# and the write is the thing the user is waiting for.
_STAGE_FLUSH_BYTES  = 64 * 1024 * 1024
_STAGE_COPY_BUFFER  = 1024 * 1024
_STAGE_POLL_SECONDS = 0.5


def _copy_and_flush(src: str, dst: str, flushed: list[int] | None) -> None:
    """
    Copy one file, flushing as it goes, and count only what reached the disk.

    shutil.copyfile did this job and did it faster, and was still the wrong
    tool once anything wanted to watch the copy. It returns when the bytes
    are in the page cache, not when they are on the disk, so the caller's
    fsync afterwards carried a large and invisible share of the wall time —
    on a 700 MB file here, between 40 and 60 per cent of it. Progress
    counted from a copyfile would therefore reach the end and then stop
    dead for the length of that fsync, which is the stall it was added to
    report.

    Flushing every _STAGE_FLUSH_BYTES and advancing the counter AFTER the
    flush makes the number mean "this much survives a power cut", so it
    moves at the speed of the destination rather than the speed of RAM.

    The source is opened before the destination so a missing temp raises
    before any .part exists — copyfile's order, which the caller's cleanup
    contract relies on.
    """
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        since = 0
        while True:
            chunk = fi.read(_STAGE_COPY_BUFFER)
            if not chunk:
                break
            fo.write(chunk)
            since += len(chunk)
            if since >= _STAGE_FLUSH_BYTES:
                fo.flush()
                os.fdatasync(fo.fileno())
                if flushed is not None:
                    flushed[0] += since
                since = 0
        fo.flush()
        # fsync, not fdatasync: this is the durability guarantee the swap
        # depends on, and the test that pins it counts fsync calls.
        os.fsync(fo.fileno())
        if flushed is not None:
            flushed[0] += since


class _Ownership(NamedTuple):
    """The owner, group and permission bits outputs are given, and the
    file they were read from."""
    source: str
    uid: int
    gid: int
    mode: int


def _read_ownership(path: str | None) -> _Ownership | None:
    """
    The owner, group and permission bits of `path`, for _give_ownership.
    None when there is no path, or it cannot be read, which leaves the
    outputs as they are written.

    Permission bits only: setuid, setgid and the sticky bit mean nothing
    on a media file, and are not copied to one.
    """
    if path is None:
        return None
    try:
        st = os.stat(path)
    except OSError as exc:
        logger.warning(
            "Could not read the owner of %s (%s); what this run writes "
            "keeps the owner Remuxarr runs as", path, exc)
        return None
    return _Ownership(path, st.st_uid, st.st_gid, st.st_mode & 0o777)


def _give_ownership(part: str, final: str,
                    ownership: _Ownership) -> OSError | None:
    """
    Give a staged .part the owner, group and permissions it is to have
    under its final name, before it takes that name. Returns the error
    that refused the owner change, for _give_outputs_ownership to report,
    or None.

    Without this every file a job, a revert or AC3 Forge wrote belonged to
    whoever runs Remuxarr, root in the image, with the mode its umask
    leaves (issue #65): a file owned by nobody:users with mode 664 came
    back root-owned with 644, and a program running as that user, Plex or
    Sonarr say, could no longer change it.

    Changing the owner needs root. Run as anyone else, giving a file to
    another user is refused; the run still succeeds, with the file
    belonging to the user Remuxarr runs as, as it always did, and its mode
    still copied. Losing a run over who owns its output would be worse
    than the owner being wrong, so a refusal is logged and nothing more.
    """
    refused = None
    try:
        os.chown(part, ownership.uid, ownership.gid)
    except OSError as exc:
        refused = exc
    try:
        os.chmod(part, ownership.mode)
    except OSError as exc:
        logger.warning(
            "Could not give %s the permissions %s of %s (%s)", final,
            oct(ownership.mode), ownership.source, exc)
    return refused


def _give_outputs_ownership(outputs: list[StagedOutput],
                            ownership_from: str | None) -> None:
    """
    Give every staged .part the owner, group and permissions of
    `ownership_from`. Synchronous, and run through run_in_executor, as
    each change can wait on the server where the library is a network
    share.

    Read once the copy is done, just before the swap, so a file whose
    owner changed while a large copy ran gives the owner it has now.
    """
    ownership = _read_ownership(ownership_from)
    if ownership is None:
        return
    refused = [(o.final_path, exc) for o in outputs
               if (exc := _give_ownership(staged_part_path(o), o.final_path,
                                          ownership)) is not None]
    if not refused:
        return
    # Once per run, not once per output: under PUID a refusal can come with
    # every job (a file copied in over SMB belongs to whoever connected),
    # and it was said once for the video and once per extracted subtitle. Info when root owned the original: root is not held back by a
    # file's owner or mode, so its owner loses nothing it could do before.
    # Anyone else stops being the owner and keeps write access only if the
    # mode's group or other bits give it to them, which cannot be told from
    # in here, as it rests on their groups on the host: a warning, as it
    # is the issue #65 case. A refused os.chown changes the group no more
    # than the owner (measured as 99:100), so the line names both.
    final, exc = refused[0]
    others = len(refused) - 1
    logger.log(
        logging.INFO if ownership.uid == 0 else logging.WARNING,
        "Could not give %s%s the owner %d:%d of %s (%s); %s to the user "
        "Remuxarr runs as", final,
        f" and {others} other file(s) this run wrote" if others else "",
        ownership.uid, ownership.gid, ownership.source, exc,
        "they belong" if others else "it belongs")


def _stage_parts(
    outputs: list[StagedOutput],
    part_paths: list[str],
    flushed: list[int] | None = None,
) -> None:
    """
    Copy every temp output to its staged .part and fsync it. Synchronous.

    staged_part_path names each one; it is not "<final>.part".

    MUST be called through run_in_executor, never directly from a coroutine.
    These are potentially multi-gigabyte cross-filesystem copies (tmpfs → array):
    running one on the event loop stalls WebSocket broadcasts, API responses and
    the worker's job-claiming loop for its entire duration, which is what this
    helper exists to prevent.

    `part_paths` is caller-owned and appended to as each copy completes, so a
    partially-finished run is still visible to the caller's OSError handler
    after the exception propagates out of the executor. Do not turn this into a
    return value — on the failure path there is no return.

    `flushed`, when given, is a single-element list this function adds to as
    bytes reach the disk, across ALL outputs rather than per file. It is read
    from the event loop while this runs on a worker thread: a list holding an
    int is written here and only read there, which needs no lock, and an int
    is the whole of the shared state on purpose. Nothing else may be handed
    back this way — anything requiring the two threads to agree on more than
    one number belongs behind a queue.

    Raises OSError (including ENOSPC), handled by the caller.
    """
    for o in outputs:
        part = staged_part_path(o)
        _copy_and_flush(o.temp_path, part, flushed)
        part_paths.append(part)


async def run_staged_subprocess(
    cmd: list[str],
    outputs: list[StagedOutput],
    *,
    on_progress_line: Callable[[dict[str, str]], Awaitable[None]] | None = None,
    stderr_tail_lines: int = 30,
    timeout_seconds: float | None = None,
    before_staging: Callable[[], Awaitable[str | None]] | None = None,
    on_staging_progress: Callable[[float], Awaitable[None]] | None = None,
    timeout_label: str = "Job",
    before_swap: Callable[[], Awaitable[str | None]] | None = None,
    on_swap_ready: Callable[[list[tuple[str, str]]], Awaitable[str | None]] | None = None,
    ownership_from: str | None = None,
    progress_line_parser: Callable[[str], dict[str, str] | None] | None = None,
) -> SubprocessRunResult:
    """
    Run `cmd` as a subprocess, stream progress, then stage output files.

    progress_line_parser: for a command that does not print FFmpeg's
    -progress key=value lines. Given, it sees every line the command prints
    on stdout, and on_progress_line is called with whatever dict it returns
    for a line (None: nothing to report). mkvmerge prints "#GUI#progress 45%"
    instead (ffmpeg._run_mkvmerge).

    ownership_from: the file whose owner, group and permissions every
    output takes, given to each staged .part before it is swapped in (see
    _give_ownership): the file a job or a Forge run was handed, or the
    processed file a revert rebuilds from. None leaves each output as
    written, owned by the user Remuxarr runs as.

    timeout_seconds: if set and > 0, the entire subprocess (drain + wait) is
    wrapped in asyncio.wait_for() with this limit.  On timeout the process is
    killed and a clean failure result is returned.  Set to None or 0 to disable.
    timeout_label names the run in that result's message: "Job timed out
    after...", or for a revert, "Revert timed out after...".

    before_staging: called once the subprocess has succeeded and every temp
    is verified present, but before anything on the destination is touched —
    the first point at which the originals and the finished outputs both
    exist.  Return None to continue, or an error string to abort the run with
    every original untouched.  See the call site for the full contract.

    before_swap: called after every output has been copied to its staged
    .part beside its destination, immediately before the swap — the last
    point at which declining still leaves every original untouched. Same
    contract as before_staging: None continues, an error string aborts and
    removes every .part and temp. It exists because the copy is not short:
    at the tens of MB/s a parity array stages at (see _STAGE_FLUSH_BYTES), a
    large file takes minutes, and anything that has to be true of the
    destination when it is overwritten has to be checked after that, not
    before it.

    on_staging_progress: called with 0.0 when the copy to the destination
    starts, with the fraction of total bytes flushed to disk as it runs, and
    with 1.0 once every output is staged.  It exists because the copy is the
    long silent tail of a run: the subprocess reports its own progress and
    then finishes, while the bytes still have to travel to the destination.
    Fractions are of the total across all outputs, so one bar covers a main
    file and its sidecars rather than restarting per file.

    on_swap_ready: called after before_swap has let the run go on, with
    each output's (staged .part, final path) in the order they are about to
    be swapped. The worker records them, so startup recovery can tell
    afterwards whether a job cut off by a crash replaced anything
    (worker._write_swap_record). Same contract as before_swap: None
    continues, an error string aborts with every original untouched.

    Staging is two-pass, so a failure while copying leaves every original
    untouched and every output unswapped.  The swap pass itself is a loop of
    per-file os.replace calls: each one is atomic, but the loop is not, so a
    failure part-way through leaves the earlier finals swapped and the rest
    not.  That window is the residual the two-pass design deliberately trades
    down to — same-filesystem metadata renames rather than gigabytes of
    copying with no original — not one it removes.

    The first output is swapped last. It is the main file wherever there is
    one, and extracted subtitles are taken out of it, so swapped first a
    crash part-way through left a subtitle only in its .part, which the
    startup clean-up deletes. Swapped last, the outputs before it land
    beside an original that still holds everything, and the main file's
    rename is the one moment the run counts as done.

    Any failure cleans up all temp paths.  On exception temp paths are
    cleaned and the exception is re-raised so the caller's job-failure
    logic runs normally.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        stderr_lines: list[str] = []
        progress_kv: dict[str, str] = {}

        async def drain_stderr() -> None:
            assert proc.stderr
            async for raw in proc.stderr:
                line = raw.decode(errors="replace").strip()
                if line:
                    stderr_lines.append(line)

        async def drain_progress() -> None:
            assert proc.stdout
            async for raw in proc.stdout:
                line = raw.decode(errors="replace").strip()
                if progress_line_parser is not None:
                    parsed = progress_line_parser(line)
                    if parsed is not None and on_progress_line:
                        await on_progress_line(parsed)
                    continue
                if "=" not in line:
                    continue
                key, _, val = line.partition("=")
                progress_kv[key.strip()] = val.strip()
                if key.strip() == "progress" and on_progress_line:
                    await on_progress_line(dict(progress_kv))

        async def _run() -> None:
            await asyncio.gather(drain_stderr(), drain_progress())
            await proc.wait()

        # ── Timeout guard ─────────────────────────────────────────────────
        effective_timeout = float(timeout_seconds) if timeout_seconds else None
        try:
            if effective_timeout:
                await asyncio.wait_for(_run(), timeout=effective_timeout)
            else:
                await _run()
        except asyncio.TimeoutError:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            for o in outputs:
                cleanup_temp_file(o.temp_path)
            minutes = int(effective_timeout // 60)
            return SubprocessRunResult(
                success=False,
                error=f"{timeout_label} timed out after {minutes} minute(s) — process killed",
                returncode=None,
            )
        except asyncio.CancelledError:
            # The OUTER task (the one wrapping this whole job) was cancelled
            # — e.g. the user pressed Abort. asyncio.wait_for propagates a
            # cancelled parent task's CancelledError rather than converting
            # it to a TimeoutError, so this branch is what actually fires
            # for a manual abort. Without this handler, the coroutine
            # unwinds past proc.kill() entirely, leaving an orphaned FFmpeg
            # process still writing to the temp file.
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            for o in outputs:
                cleanup_temp_file(o.temp_path)
            raise   # re-raise so the cancellation still propagates to the caller

        # Before the exit code, which this leaves at 0. One file can have both
        # wrong, a subtitle that cannot be decoded (exit 69) and a block that
        # cannot be read, and what is in it can only be judged once it has
        # been read whole.
        unread = unread_input(cmd, stderr_lines)
        if unread:
            for o in outputs:
                cleanup_temp_file(o.temp_path)
            return SubprocessRunResult(
                success=False, error=f"{unread}, so nothing was replaced. {AT_FAULT}",
                returncode=proc.returncode, unread=True)

        if proc.returncode != 0:
            for o in outputs:
                cleanup_temp_file(o.temp_path)
            error = (
                "\n".join(stderr_lines[-stderr_tail_lines:])
                or "Unknown error (no stderr output)"
            )
            return SubprocessRunResult(
                success=False, error=error, returncode=proc.returncode
            )

        missing = [o.temp_path for o in outputs if not os.path.exists(o.temp_path)]
        if missing:
            for o in outputs:
                cleanup_temp_file(o.temp_path)
            return SubprocessRunResult(
                success=False,
                error=f"Temp file(s) missing after command completed: {', '.join(missing)}",
                returncode=proc.returncode,
            )

        # ── First look at both versions of the file ────────────────────────
        # This is the first moment in the run where the ORIGINAL and the
        # finished OUTPUT both exist: the subprocess has succeeded, every
        # temp is verified present, and nothing on the destination has
        # been touched yet. The staging copy below runs next, and the
        # before_swap hook after it is the last such moment; past that the
        # originals start being overwritten and the pre-job state is gone.
        #
        # That window is what the revert feature's capture needs — it
        # compares the two to work out what the job actually destroyed,
        # rather than what it planned to. Exposed as a hook rather than
        # done here because this function has no business knowing about
        # revert points; it knows about the window.
        #
        # A hook that returns an error string aborts the run cleanly, with
        # every original exactly as it was, matching what a staging
        # failure does. That is deliberately the same contract as the rest
        # of this function: nothing is half-applied. It is also what makes
        # "refuse to process when a revert point cannot be recorded" a
        # real option rather than a best-effort one — the refusal lands
        # while the source file is still untouched.
        #
        # A hook that RAISES is not caught here. It falls to the outer
        # handler, which cleans up temps and .part files and re-raises to
        # the caller's job-failure logic — same outcome for the file,
        # noisier for the operator, which is the right treatment for an
        # unexpected error as opposed to a considered refusal.
        if before_staging is not None:
            hook_error = await before_staging()
            if hook_error:
                for o in outputs:
                    cleanup_temp_file(o.temp_path)
                return SubprocessRunResult(
                    success=False,
                    error=hook_error,
                    returncode=proc.returncode,
                )

        # ── Stage outputs into place — two phases, originals protected ────
        # The previous implementation deleted each original FIRST, then
        # shutil.move()d the temp into place. With temps on tmpfs and
        # finals on the array, that move is a NON-atomic cross-filesystem
        # copy — so for the entire duration of a potentially multi-GB
        # copy, the original was already gone and the final was partial.
        # A crash, power loss, or mid-copy error (ENOSPC) in that window
        # lost the original outright: FFmpeg had succeeded, the original
        # was deleted, and the only complete copy of the output was a
        # temp on a RAM-backed tmpfs. Worse with multiple outputs (main
        # file + SRT sidecars): a failure mid-loop left earlier originals
        # deleted-and-replaced and later ones deleted with nothing staged,
        # and the outer exception handler then deleted the temps too.
        #
        # The first pass copies every temp to its staged .part on the DESTINATION
        # filesystem — originals untouched, any failure (incl. ENOSPC)
        # cleans up the .part files and fails the job with every original
        # exactly as it was. The worker's disk-space preflight already
        # requires file-size free in the output dir while the original
        # still exists, which is precisely this pass's peak requirement.
        # Each .part is fsync'd: os.replace guarantees which NAME you
        # see, not that the new bytes survived a power cut — without the
        # fsync, a crash shortly after the swap could leave the new name
        # pointing at data still in the page cache. (Directory-entry
        # fsync after the rename is deliberately omitted as
        # disproportionate here — worst realistic post-crash outcome is
        # the OLD file still fully in place, i.e. a retry, not a loss.)
        #
        # The second pass swaps each .part into place with os.replace — atomic on
        # POSIX, and guaranteed same-filesystem since the .part sits in
        # the final's own directory. The exposure drops from
        # "gigabytes of copying with no original" to per-file metadata
        # renames.
        #
        # The first pass runs in an executor rather than inline: it is the one
        # genuinely long blocking operation left in this coroutine, and on the
        # event loop it froze the UI (no progress updates, no API responses) for
        # the whole copy. _stage_parts appends to part_paths as it goes, so the
        # handler below still sees exactly which .part files a failed run had
        # created.
        part_paths: list[str] = []
        # Total across every output, measured before the copy starts: the
        # temps all exist by here (checked above) and none of them changes
        # size while being copied.
        total_bytes = sum(os.path.getsize(o.temp_path) for o in outputs)
        flushed = [0]
        staging = asyncio.ensure_future(
            asyncio.get_running_loop().run_in_executor(
                None, _stage_parts, outputs, part_paths, flushed
            )
        )
        try:
            # Reported before the first byte moves, so a caller showing a
            # label can change it as the copy begins rather than one poll
            # later. On a slow destination that gap is seconds.
            if on_staging_progress:
                await on_staging_progress(0.0)
            # shield(), not a bare await: staging is now interruptible where the
            # inline loop it replaced was not, and an abort landing mid-copy
            # would otherwise send us straight to the outer CancelledError
            # handler while this thread is still running. A default
            # ThreadPoolExecutor thread cannot be interrupted, so that handler's
            # cleanup would race a live copy — deleting .part files the thread
            # then recreates for later outputs, leaving exactly the orphans the
            # cleanup exists to prevent. Shielding lets the copy finish, so
            # cleanup always runs against a settled filesystem, and the abort is
            # re-raised immediately afterwards. This preserves the previous
            # behaviour: staging was effectively uninterruptible before.
            #
            # asyncio.wait() rather than wait_for(): wait_for CANCELS what it
            # is waiting on when the timeout fires, which here would abandon
            # the copy every poll. wait() only tells us whether it finished
            # yet, and leaves it alone — including when this coroutine is
            # itself cancelled, which is how the shield above survives a
            # poll landing at the same moment as an abort.
            shielded = asyncio.shield(staging)
            while True:
                done, _ = await asyncio.wait(
                    {shielded}, timeout=_STAGE_POLL_SECONDS
                )
                if done:
                    break
                if on_staging_progress and total_bytes:
                    await on_staging_progress(min(1.0, flushed[0] / total_bytes))
            await shielded          # re-raises whatever the copy raised
            if on_staging_progress:
                await on_staging_progress(1.0)
        except asyncio.CancelledError:
            try:
                await staging
            except Exception:
                pass          # already aborting; a staging failure changes nothing
            raise
        except OSError as exc:
            # Usually the copy's own error, in which case it has already
            # stopped. Not always: on_staging_progress is awaited while the
            # thread runs, so one raising OSError arrives here mid-copy, and
            # the cleanup below would then race it — the same race the shield
            # exists to prevent. Settling first costs nothing in the common
            # case, where this returns immediately.
            try:
                await staging
            except Exception:
                pass
            for p in part_paths + [staged_part_path(o) for o in outputs]:
                cleanup_temp_file(p)
            for o in outputs:
                cleanup_temp_file(o.temp_path)
            return SubprocessRunResult(
                success=False,
                error=(
                    f"Failed staging output to destination "
                    f"(originals untouched): {exc}"
                ),
                returncode=proc.returncode,
            )
        except Exception:
            # Anything else raised while the copy thread is live — in
            # practice a progress callback failing. Same reasoning as the
            # OSError branch: settle first, then let the outer handler clean
            # up against a filesystem nothing is still writing to.
            try:
                await staging
            except Exception:
                pass
            raise

        # Who the outputs belong to, settled while they are still .part
        # files, so no final name ever shows the wrong owner.
        await asyncio.get_running_loop().run_in_executor(
            None, _give_outputs_ownership, outputs, ownership_from)

        # ── Last look, after the copy ──────────────────────────────────────
        # Every .part is on the destination and flushed; nothing has been
        # swapped. Declining here costs the copy and nothing else, and the
        # cleanup is the same as a staging failure's. A hook that RAISES
        # falls to the outer handler, as before_staging's does.
        def decline(error: str) -> SubprocessRunResult:
            for p in part_paths + [staged_part_path(o) for o in outputs]:
                cleanup_temp_file(p)
            for o in outputs:
                cleanup_temp_file(o.temp_path)
            return SubprocessRunResult(
                success=False,
                error=error,
                returncode=proc.returncode,
            )

        if before_swap is not None:
            swap_error = await before_swap()
            if swap_error:
                return decline(swap_error)

        # The first output last: see the docstring.
        swap_order = outputs[1:] + outputs[:1]
        if on_swap_ready is not None:
            ready_error = await on_swap_ready(
                [(staged_part_path(o), o.final_path) for o in swap_order])
            if ready_error:
                return decline(ready_error)

        for o in swap_order:
            os.replace(staged_part_path(o), o.final_path)

        # Temps are no longer consumed by a move — remove them explicitly.
        for o in outputs:
            cleanup_temp_file(o.temp_path)

        return SubprocessRunResult(success=True, error=None, returncode=proc.returncode)

    except asyncio.CancelledError:
        for o in outputs:
            cleanup_temp_file(o.temp_path)
            cleanup_temp_file(staged_part_path(o))
        raise
    except Exception:
        for o in outputs:
            cleanup_temp_file(o.temp_path)
            cleanup_temp_file(staged_part_path(o))
        raise
