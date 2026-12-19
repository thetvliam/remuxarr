"""
What the container log says when an FFmpeg run fails: at the job time limit,
and with an exit code of its own.

run_staged_subprocess returns no exit code for a run the time limit stopped,
and only for that one. Each of the four places here that log a failed run
handled it badly:

  • the remux formatted the missing code with %d, so the logging call raised
    and the log got "--- Logging error ---" and a traceback instead of the
    reason;
  • the combined remux, the subtitle extraction and forge skipped it, so the
    reason was not logged at all.

Each now logs "... failed: Job timed out after N minute(s) ...". The run
here is a real one, ended by the real runner: the fake keeps every argument
the executor passed, the time limit included, and swaps only the command, for
one that outlasts the limit or one that exits with a code.

Each line also opens with its job, "Job 41: " or "Forge job 44: ", which is
what the log viewer's job links and search go by (JOB in logLines.js). These
lines carry FFmpeg's own error output, and none of them used to be found from
the job that failed. AC3 Forge numbers its own jobs, so a forge run that said
"Job 44" would be listed under another job. The fifth place that logs a
failed run, the subtitle pass beside mkvmerge, is in test_mkvmerge_jobs, and
the number the worker hands forge in test_forge_orchestration.

Verified by mutation, 4 applied, 4 killed, each surviving the suite as it
stood (2031 tests) first. Each puts one place back as it was, and is killed
by that place's test here.

Then 10 for the job each line names, 10 killed: the job left out of each of
the eight lines here, and "Job" for "Forge job" in forge's two. The five with
an exit code survived the suite as it stood; the five at the time limit were
killed there by these tests, which already compared that line whole. Each is
killed by its place's test here, by the one way of failing it belongs to.
"""
import asyncio
import logging
from dataclasses import dataclass

import pytest

from app.core import ffmpeg, forge
from app.core import subprocess_runner
from app.core.decision import analyze_file
from conftest import make_file_info, make_track


LIMIT = 0.2     # seconds; "sleep 30" outlasts it by a long way

# How a run ends: the command run in FFmpeg's place, its time limit, what the
# log line has after "failed" (and after an extraction's stream), and what the
# reason says.
ENDINGS = {
    "time limit": (["sleep", "30"], LIMIT, "", "timed out"),
    # A limit it cannot reach, however slow the machine.
    "exit code":  (["sh", "-c", "echo 'Invalid data found' >&2; exit 3"], 60.0,
                   "rc=3", "Invalid data found"),
}


@dataclass
class Ending:
    limit:  float
    code:   str
    reason: str


@pytest.fixture(params=ENDINGS)
def ending(request, monkeypatch, tmp_path):
    """Every FFmpeg run is replaced by one that ends this way."""
    from app.config import settings as app_settings

    command, limit, code, reason = ENDINGS[request.param]
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(tmp_path / "tmp"))
    real = subprocess_runner.run_staged_subprocess

    async def run(cmd, outputs, **kwargs):
        assert kwargs["timeout_seconds"] == limit, "the limit was not passed down"
        return await real(command, outputs, **kwargs)

    async def no_duration(path):
        return None

    for module in (ffmpeg, forge):
        monkeypatch.setattr(module, "run_staged_subprocess", run)
        monkeypatch.setattr(module, "probe_duration", no_duration)
    return Ending(limit, code, reason)


def _decision(source, settings):
    settings["prefer_mp4_container"] = False
    tracks = [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, track_type="audio", codec="aac",
                   language="eng", is_default=True),
        make_track(stream_index=2, track_type="audio", codec="aac",
                   language="fre"),
    ]
    decision = analyze_file(
        make_file_info(path=str(source), container="mkv", video_codec="h264"),
        tracks, settings,
    )
    assert decision.should_process, "fixture no longer produces work"
    return decision, tracks


def _logged(caplog, start):
    """The one ERROR record that starts with `start`, formatted. For the
    remux, the old %d fails the test before this: pytest's log capture
    re-raises a record that cannot be formatted, where the container's
    handler printed "--- Logging error ---" and carried on."""
    found = [r for r in caplog.records
             if r.levelno == logging.ERROR and r.getMessage().startswith(start)]
    assert len(found) == 1, (
        f"no single error starting {start!r}: "
        f"{[(r.levelname, r.msg) for r in caplog.records]}")
    return found[0].getMessage()


def _line(start, ending, error):
    """The whole message. An exit code puts FFmpeg's output on lines of its
    own, which the log viewer folds away."""
    return f"{start} ({ending.code}):\n{error}" if ending.code else f"{start}: {error}"


def _source(tmp_path):
    source = tmp_path / "Movie.mkv"
    source.write_bytes(b"ORIGINAL")
    return source


def test_the_remux_logs_the_reason(ending, tmp_path, settings, caplog):
    source = _source(tmp_path)
    decision, tracks = _decision(source, settings)

    with caplog.at_level(logging.ERROR, logger=ffmpeg.logger.name):
        result = asyncio.run(ffmpeg.execute_ffmpeg(
            str(source), str(source), decision, tracks, job_id=41,
            timeout_seconds=ending.limit))

    assert result.success is False
    assert ending.reason in result.error
    assert _logged(caplog, "Job 41: FFmpeg failed") == (
        _line("Job 41: FFmpeg failed", ending, result.error))
    assert source.read_bytes() == b"ORIGINAL"


def test_the_combined_remux_logs_the_reason(ending, tmp_path, settings, caplog):
    source = _source(tmp_path)
    decision, tracks = _decision(source, settings)
    srt = tmp_path / "Movie.eng.srt"

    with caplog.at_level(logging.ERROR, logger=ffmpeg.logger.name):
        result, srt_results = asyncio.run(ffmpeg.execute_ffmpeg_combined(
            str(source), str(source), decision, tracks, [(3, str(srt))], job_id=42,
            timeout_seconds=ending.limit))

    assert result.success is False
    assert ending.reason in result.error
    assert [r.success for r in srt_results] == [False]
    assert _logged(caplog, "Job 42: FFmpeg (combined) failed") == (
        _line("Job 42: FFmpeg (combined) failed", ending, result.error))
    assert not srt.exists()


def test_a_subtitle_extraction_logs_the_reason(ending, tmp_path, caplog):
    source = _source(tmp_path)
    srt = tmp_path / "Movie.eng.srt"

    with caplog.at_level(logging.ERROR, logger=ffmpeg.logger.name):
        result = asyncio.run(ffmpeg.execute_subtitle_extraction(
            str(source), 3, str(srt), job_id=43, timeout_seconds=ending.limit))

    assert result.success is False
    assert ending.reason in result.error
    assert _logged(caplog, "Job 43: subtitle extraction failed") == (
        f"Job 43: subtitle extraction failed (stream 3"
        f"{', ' + ending.code if ending.code else ''}): {result.error}")
    assert not srt.exists()


def test_forge_logs_the_reason(ending, tmp_path, caplog):
    source = _source(tmp_path)
    temp = tmp_path / "forge.tmp"
    cmd = forge.build_add_ac3_command(
        input_path=str(source), temp_path=str(temp),
        aac_stream_index=1, audio_track_count=1, container="mkv")

    with caplog.at_level(logging.ERROR, logger=forge.logger.name):
        result = asyncio.run(forge.run_forge_command(
            cmd, str(source), str(source), str(temp), "Adding AC3", job_id=44,
            timeout_seconds=ending.limit))

    assert result.success is False
    assert ending.reason in result.error
    assert _logged(caplog, "Forge job 44: FFmpeg failed") == (
        _line("Forge job 44: FFmpeg failed", ending, result.error))
    assert source.read_bytes() == b"ORIGINAL"
