"""
What the container log says when an FFmpeg run ends: failed at the job time
limit, failed with an exit code of its own, stopped by a file that could not
be read to its end, and finished.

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

The lines for a run that finished name the job too, as does every other line
a job always writes: "removed original", "would process" and the rest are
tested beside what they report, in test_mkvmerge_jobs, test_run_job_preflight,
test_source_file_preservation, test_subtitle_extraction_routing and
test_forge_orchestration. 14 mutants over all of them, 14 killed, each having
survived the suite as it stood first: the job left out of each of 12 lines,
"Job" for "Forge job" where forge's run finished, and forge's worker picking
up "job 7" rather than "forge job 7". Six of them are in the lines here, and
killed by the last four tests.

A file that could not be read to its end came later (unread_input): FFmpeg
exits 0 for it, which none of the four places here would log. Their mutants
are counted in test_unreadable_source.py.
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
    # Exit 0, with a file FFmpeg had to stop reading (unread_input).
    "unread":     (["sh", "-c", "echo '[in#0/mpegts @ 0x1] Error during demuxing: "
                                "Input/output error' >&2"], 60.0,
                   "", "could not be read to its end"),
}


@dataclass
class Ending:
    limit:  float
    code:   str
    reason: str


def _replace_runs(monkeypatch, tmp_path, run):
    """`run` in place of the runner, and nothing probed."""
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "TEMP_DIR", str(tmp_path / "tmp"))

    async def no_duration(path):
        return None

    for module in (ffmpeg, forge):
        monkeypatch.setattr(module, "run_staged_subprocess", run)
        monkeypatch.setattr(module, "probe_duration", no_duration)


@pytest.fixture(params=ENDINGS)
def ending(request, monkeypatch, tmp_path):
    """Every FFmpeg run is replaced by one that fails this way."""
    command, limit, code, reason = ENDINGS[request.param]
    real = subprocess_runner.run_staged_subprocess

    async def run(cmd, outputs, **kwargs):
        assert kwargs["timeout_seconds"] == limit, "the limit was not passed down"
        return await real(command, outputs, **kwargs)

    _replace_runs(monkeypatch, tmp_path, run)
    return Ending(limit, code, reason)


@pytest.fixture
def finishing(monkeypatch, tmp_path):
    """Every FFmpeg run is replaced by one that writes each of its outputs and
    exits 0, for the real runner to put in place."""
    real = subprocess_runner.run_staged_subprocess

    async def run(cmd, outputs, **kwargs):
        for output in outputs:
            with open(output.temp_path, "wb") as f:
                f.write(b"WRITTEN")
        return await real(["true"], outputs, **kwargs)

    _replace_runs(monkeypatch, tmp_path, run)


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


# ── A run that finished ──────────────────────────────────────────────────────

def _written(caplog):
    """Every message that says a file was written."""
    return [m for m in caplog.messages if " → " in m]


def test_a_finished_remux_names_its_job(finishing, tmp_path, settings, caplog):
    source = _source(tmp_path)
    decision, tracks = _decision(source, settings)

    with caplog.at_level(logging.INFO, logger=ffmpeg.logger.name):
        result = asyncio.run(ffmpeg.execute_ffmpeg(
            str(source), str(source), decision, tracks, job_id=51))

    assert result.success, result.error
    assert _written(caplog) == [f"Job 51: FFmpeg success → {source} (0.0 MB)"]


def test_a_finished_combined_remux_names_its_job_for_every_file(
        finishing, tmp_path, settings, caplog):
    source = _source(tmp_path)
    decision, tracks = _decision(source, settings)
    srts = [tmp_path / "Movie.en.srt", tmp_path / "Movie.fr.srt"]

    with caplog.at_level(logging.INFO, logger=ffmpeg.logger.name):
        result, _ = asyncio.run(ffmpeg.execute_ffmpeg_combined(
            str(source), str(source), decision, tracks,
            [(3, str(srts[0])), (4, str(srts[1]))], job_id=52))

    assert result.success, result.error
    assert _written(caplog) == [
        f"Job 52: FFmpeg success → {source} (0.0 MB)",
        f"Job 52: subtitle extracted → {srts[0]}",
        f"Job 52: subtitle extracted → {srts[1]}",
    ]


def test_a_finished_extraction_names_its_job(finishing, tmp_path, caplog):
    source = _source(tmp_path)
    srt = tmp_path / "Movie.en.srt"

    with caplog.at_level(logging.INFO, logger=ffmpeg.logger.name):
        result = asyncio.run(ffmpeg.execute_subtitle_extraction(
            str(source), 3, str(srt), job_id=53))

    assert result.success, result.error
    assert _written(caplog) == [f"Job 53: subtitle extracted → {srt}"]


def test_a_finished_forge_run_names_its_forge_job(finishing, tmp_path, caplog):
    source = _source(tmp_path)

    with caplog.at_level(logging.INFO, logger=forge.logger.name):
        result = asyncio.run(forge.run_forge_command(
            ["ffmpeg"], str(source), str(source), str(tmp_path / "forge.tmp"),
            "Adding AC3", job_id=54))

    assert result.success, result.error
    assert _written(caplog) == [f"Forge job 54: FFmpeg success → {source} (0.0 MB)"]
