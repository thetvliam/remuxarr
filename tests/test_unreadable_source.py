"""
A film that cannot be read to its end is left as it was.

FFmpeg takes a read that fails as the end of its input: it finishes the output
with what it had, says so in one line and exits 0. The app went by the exit
code, so a job replaced a film with the part that could be read and deleted
the original, as a success, with nothing in the log. Measured on a btrfs with
one bit of one 4 KB block changed, half way through a film of 120 s: 60 s were
left. An extracted subtitle, the track a revert point stores, an AC3 Forge
run, a revert and an MP4's cover were cut short the same way.
subprocess_runner.unread_input looks for that line now.

The runs here are real FFmpeg with a read that really fails, which needs
neither root nor a mount: a script in FFmpeg's place hands the film over as an
address on a local server that promises the whole of it and hangs up half way.
FFmpeg's demuxers meet that as they meet a disk's error, with the same
"Input/output error" (the first test pins what FFmpeg makes of it, so a new
FFmpeg that words it differently fails here). ffprobe and MKVToolNix read the
film itself, as when an error comes and goes.

Rejected: -xerror, FFmpeg's own switch for this, as it also fails a TS with
damage in it that is converted today; and comparing the output's length with
the source's, which many containers only estimate and which says nothing of an
MP4 that lost part of one frame.

What a job, a scan and Retry do after such a failure is what they do after any
other that is not held back (scanner._held_back).

Verified by mutation, 15 applied, 15 killed. No old test reaches the new case,
shown by one run of the whole suite of 4552 with that line recorded each time
it was met: never. That clears 14 of the 15, which differ only there. The
other, anything FFmpeg says of an input taken for this, was run against the
whole old suite and survived it. They are: a run that never asks, or only when
it exits 0; the half written output left in the temp folder; the result not
saying which failure it is; only the first line looked at; only "Input/output
error" counted; the first file named whichever it was; a file that is not in
the command looked up; half a track stored in a revert point; half a cover
copied out; and each of the four places that log a failed run silent about it,
which test_timeout_logging.py covers.
"""
import asyncio
import hashlib
import http.server
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.config import settings as app_settings
from app.core.ffmpeg import copy_cover_out
from app.core.subprocess_runner import StagedOutput, run_staged_subprocess, unread_input
from tests import test_quicktime_files as _qt
from tests.test_quicktime_files import _WS, _run_job, needs_ffmpeg

# That file's fixture: a file-backed database every session points at, scratch
# folders and an empty library, English audio kept, revert points on. Bound by
# assignment: pyflakes reads an imported fixture as unused.
rig = _qt.rig

UNREAD = "Film.{} could not be read to its end (Input/output error)"
AT_FAULT = "The disk or the network share it is on may be at fault."
MESSAGE = f"{UNREAD}, so nothing was replaced. {AT_FAULT}"


# ── A read that fails half way ───────────────────────────────────────────────

@pytest.fixture
def reads(tmp_path, monkeypatch):
    """
    reads(film) makes every FFmpeg run of the app that reads `film` lose it
    half way. writing="..." limits that to runs whose output path holds that
    text. upto=1.0 hands over the whole film, the same way.
    """
    # FFmpeg would ask a proxy for the local server's files.
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    served = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            data, upto = served[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data[:int(len(data) * upto)])
            except (BrokenPipeError, ConnectionResetError):
                pass            # FFmpeg had what it wanted
            self.close_connection = True

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    real = shutil.which("ffmpeg")

    def fail(film, writing="", upto=0.5):
        path = f"/{len(served)}{Path(film).suffix}"
        served[path] = Path(film).read_bytes(), upto
        script = tmp_path / f"ffmpeg_{len(served)}"
        script.write_text(f"""#!{sys.executable}
import os, sys
args = sys.argv[1:]
if {writing!r} in args[-1]:
    at = args.index({str(film)!r})
    args[at - 1:at + 1] = ["-seekable", "0", "-i",
                           "http://127.0.0.1:{server.server_port}{path}"]
os.execv({real!r}, ["ffmpeg", *args])
""")
        script.chmod(0o755)
        monkeypatch.setattr(app_settings, "FFMPEG_PATH", str(script))

    yield fail
    server.shutdown()
    thread.join()
    server.server_close()


def _film(path, *, audio=("eng", "ger"), channels=2, subtitle=False, cover=None):
    """Four seconds of noise, so that half the file is about half the film.
    An MP4's index goes first, or losing the end would lose the whole of it.
    Dated back, as a job waits for a TS that was written a moment ago."""
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
           "testsrc2=s=320x180:r=24:d=4,noise=alls=20:allf=t"]
    for n, _ in enumerate(audio):
        cmd += ["-f", "lavfi", "-i", f"sine={440 * (n + 1)}:d=4:r=48000"]
    extra = len(audio) + 1
    if subtitle:
        srt = path.parent.parent / "input.srt"
        srt.write_text("".join(f"{n + 1}\n00:00:0{n},000 --> 00:00:0{n},900\nLine {n + 1}\n\n"
                               for n in range(4)))
        cmd += ["-i", str(srt)]
    if cover:
        cmd += ["-i", str(cover)]
    cmd += ["-map", "0:v"]
    for n, language in enumerate(audio):
        cmd += ["-map", f"{n + 1}:a", f"-metadata:s:a:{n}", f"language={language}"]
    if subtitle:
        cmd += ["-map", f"{extra}:s", "-metadata:s:s:0", "language=eng", "-c:s", "srt"]
    cmd += ["-c:v:0", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-ac", str(channels)]
    if cover:
        cmd += ["-map", f"{extra}:v", "-c:v:1", "copy", "-disposition:v:1", "attached_pic"]
    if path.suffix == ".mp4":
        cmd += ["-movflags", "+faststart"]
    subprocess.run([*cmd, str(path)], check=True)
    os.utime(path, (time.time() - 3600,) * 2)
    return path


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _frames(path):
    return int(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
         "stream=nb_read_packets", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True).stdout.strip().strip(","))


def _outcome(rig):
    from app.database.models import QueueItem

    with rig.Session() as db:
        job = db.query(QueueItem).order_by(QueueItem.id.desc()).first()
        return job.status, job.error_message


def _settings(rig, **values):
    import json

    from app.database.models import AppSetting

    with rig.Session() as db:
        for key, value in values.items():
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()


def _points(rig):
    from app.database.models import RevertPoint

    with rig.Session() as db:
        return [p.id for p in db.query(RevertPoint)]


def _files(folder):
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


# ── What FFmpeg makes of it ──────────────────────────────────────────────────

@needs_ffmpeg
@pytest.mark.parametrize("suffix", [".mkv", ".mp4", ".ts"])
def test_ffmpeg_exits_0_with_half_the_film_and_says_so(tmp_path, reads, suffix):
    (tmp_path / "media").mkdir()
    film, out = _film(tmp_path / "media" / f"Film{suffix}"), tmp_path / "out.mkv"
    reads(film)
    cmd = [app_settings.FFMPEG_PATH, "-i", str(film), "-y", "-v", "error",
           "-map", "0:v", "-map", "0:a:0", "-c", "copy", "-f", "matroska", str(out)]

    run = subprocess.run(cmd, capture_output=True, text=True)

    assert run.returncode == 0
    assert 0 < _frames(out) < 90, "the whole film was read, so this shows nothing"
    assert unread_input(cmd, run.stderr.splitlines()) == UNREAD.format(suffix[1:])


# ── Whole jobs ───────────────────────────────────────────────────────────────

@needs_ffmpeg
@pytest.mark.parametrize("suffix, settings", [
    (".mkv", {}),                                           # rewritten in place
    (".mkv", {"prefer_mp4_container": True}),               # and to a new name
    (".mp4", {}),
    (".ts", {"prefer_mp4_container": True}),
])
def test_a_job_leaves_the_film_as_it_was(rig, reads, suffix, settings):
    film = _film(rig.library / f"Film{suffix}")
    before = _sha(film)
    _settings(rig, **settings)
    reads(film)

    _run_job(rig, film)

    assert _outcome(rig) == ("failed", MESSAGE.format(suffix[1:]))
    assert _files(rig.library) == [film.name] and _sha(film) == before
    assert _files(app_settings.TEMP_DIR) == []
    assert _points(rig) == [] and _files(app_settings.RECYCLE_DIR) == []


@needs_ffmpeg
def test_the_same_job_goes_through_when_the_film_can_be_read(rig, reads):
    """The way the film is handed over is not what fails the jobs here."""
    film = _film(rig.library / "Film.mkv")
    reads(film, upto=1.0)

    _run_job(rig, film)

    assert _outcome(rig) == ("success", None)
    assert _frames(film) == 96


@needs_ffmpeg
def test_no_subtitle_is_left_that_stops_half_way(rig, reads):
    """One FFmpeg run writes the film and its subtitle."""
    film = _film(rig.library / "Film.mkv", subtitle=True)
    before = _sha(film)
    reads(film)

    assert "extract_subtitle" in _run_job(rig, film)

    assert _outcome(rig) == ("failed", MESSAGE.format("mkv"))
    assert _files(rig.library) == ["Film.mkv"] and _sha(film) == before


@needs_ffmpeg
def test_nor_one_a_run_of_its_own_extracts(rig, reads):
    """Of a film with nothing else to do, which here has no sound."""
    film = _film(rig.library / "Film.mkv", audio=(), subtitle=True)
    before = _sha(film)
    reads(film)

    assert _run_job(rig, film) == ["extract_subtitle"]

    status, error = _outcome(rig)
    assert status == "failed"
    assert error == f"Subtitle extraction failed (stream 1): {MESSAGE.format('mkv')}"
    assert _files(rig.library) == ["Film.mkv"] and _sha(film) == before


@needs_ffmpeg
def test_a_film_with_damage_in_it_is_processed_as_before(rig):
    """FFmpeg has something to say of it too. The output holds every frame it
    could read."""
    film = _film(rig.library / "Film.mkv")
    data = bytearray(film.read_bytes())
    data[len(data) // 2:len(data) // 2 + 65536] = bytes(65536)
    film.write_bytes(data)
    os.utime(film, (time.time() - 3600,) * 2)
    said = subprocess.run(["ffmpeg", "-v", "error", "-i", str(film), "-map", "0", "-c", "copy",
                           "-f", "null", "-"], capture_output=True, text=True)
    assert said.returncode == 0 and said.stderr, "FFmpeg has nothing to say of this film"
    readable = _frames(film)
    assert 0 < readable < 96

    _run_job(rig, film)

    assert _outcome(rig) == ("success", None)
    assert _frames(film) == readable


# ── The track a revert point stores ──────────────────────────────────────────

@needs_ffmpeg
def test_no_revert_point_is_made_with_half_a_track(rig, reads, caplog):
    """It would be given back as the whole one. The job goes on without a
    point, as after any other reason none could be made, and replaces the
    film, so the log must not say that nothing was replaced."""
    film = _film(rig.library / "Film.mkv")
    reads(film, writing="recycle")

    with caplog.at_level(logging.WARNING, logger="app.core.revert_capture"):
        _run_job(rig, film)

    assert caplog.text.rstrip().endswith(f"— {UNREAD.format('mkv')}. {AT_FAULT}")
    assert _outcome(rig) == ("success", None)
    assert _frames(film) == 96
    assert _points(rig) == [] and _files(app_settings.RECYCLE_DIR) == []


@needs_ffmpeg
def test_a_job_that_needs_a_point_stops_there(rig, reads):
    film = _film(rig.library / "Film.mkv")
    before = _sha(film)
    _settings(rig, revert_require_point=True)
    reads(film, writing="recycle")

    _run_job(rig, film)

    status, error = _outcome(rig)
    assert status == "failed"
    assert error == (f"No revert point could be recorded: {UNREAD.format('mkv')}. {AT_FAULT} "
                     f"(Fail Jobs That Cannot Be Reverted is on)")
    assert _files(rig.library) == ["Film.mkv"] and _sha(film) == before


# ── A revert, AC3 Forge and a cover ──────────────────────────────────────────

@needs_ffmpeg
def test_a_revert_leaves_the_processed_film_and_its_point(rig, reads):
    from app.core.revert_restore import restore_revert_point

    film = _film(rig.library / "Film.mkv")
    _run_job(rig, film)
    assert _outcome(rig) == ("success", None)
    before, (point,), stored = _sha(film), _points(rig), _files(app_settings.RECYCLE_DIR)
    assert stored, "the job stored no track"
    reads(film)

    outcome = asyncio.run(restore_revert_point(point))

    assert outcome.success is False and outcome.error == MESSAGE.format("mkv")
    assert _files(rig.library) == ["Film.mkv"] and _sha(film) == before
    assert _points(rig) == [point] and _files(app_settings.RECYCLE_DIR) == stored


@needs_ffmpeg
def test_ac3_forge_leaves_the_film_as_it_was(rig, reads):
    from app.core import scanner
    from app.database.models import Ac3ForgeJob, MediaFile

    film = _film(rig.library / "Film.mkv", audio=("eng",), channels=6)
    before = _sha(film)
    with rig.Session() as db:
        scanner.queue_single_file(db, str(film))
        rig.forge.queue_forge_job(db, db.query(MediaFile).one().id)
    reads(film)

    assert asyncio.run(rig.worker._process_next_forge(_WS())) is True

    with rig.Session() as db:
        job = db.query(Ac3ForgeJob).one()
        assert (job.status, job.error_message) == ("failed", MESSAGE.format("mkv"))
    assert _files(rig.library) == ["Film.mkv"] and _sha(film) == before


@needs_ffmpeg
def test_half_a_cover_is_not_copied_out(tmp_path, reads):
    """A revert attaches a cover from the processed file again. A Matroska
    whose cover cannot be read is not opened at all, but an MP4 gives half of
    the image and exit 0."""
    cover = tmp_path / "cover.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=s=600x900:d=1,noise=alls=60", "-frames:v", "1", str(cover)],
                   check=True)
    (tmp_path / "media").mkdir()
    film = _film(tmp_path / "media" / "Film.mp4", cover=cover)
    whole, half = tmp_path / "whole", tmp_path / "half"
    assert asyncio.run(copy_cover_out(str(film), 3, str(whole))) is None
    assert whole.read_bytes() == cover.read_bytes()
    data, image = film.read_bytes(), cover.read_bytes()
    reads(film, upto=(data.index(image) + len(image) // 2) / len(data))

    assert asyncio.run(copy_cover_out(str(film), 3, str(half))) == UNREAD.format("mp4")


# ── The message ──────────────────────────────────────────────────────────────

LINE = "[in#{}/matroska,webm @ 0x55d3aa] Error during demuxing: Input/output error"


def test_it_names_the_file_that_could_not_be_read():
    """A revert reads the processed film and the stored tracks."""
    cmd = ["ffmpeg", "-i", "/films/Film.mkv", "-i", "/recycle/7_1.remuxarr_revert", "-c", "copy",
           "/tmp/out"]

    assert unread_input(cmd, ["Read error", LINE.format(1)]).startswith(
        "7_1.remuxarr_revert could not be read to its end (Input/output error)")
    assert unread_input(cmd, [LINE.format(0)]).startswith("Film.mkv could not")
    assert unread_input(cmd, ["[in#0/matroska,webm @ 0x1] File ended prematurely"]) is None


def test_any_reason_for_not_reading_on_counts():
    """A network share that went away gives others than a disk does."""
    line = "[in#0/mov,mp4,m4a,3gp,3g2,mj2 @ 0x1] Error during demuxing: Stale file handle"

    assert unread_input(["ffmpeg", "-i", "Film.mp4", "out"], [line]).startswith(
        "Film.mp4 could not be read to its end (Stale file handle)")


def test_it_comes_before_what_else_is_wrong_with_the_film(tmp_path):
    """A subtitle that cannot be decoded gives an exit code of its own, and
    would be put to the user, over a film that was read half."""
    temp = tmp_path / "out.tmp"
    script = (f"echo half > {temp}; echo '{LINE.format(0)}' >&2; "
              f"echo 'Error decoding subtitles: Invalid data found' >&2; exit 69")

    result = asyncio.run(run_staged_subprocess(
        ["sh", "-c", script, "-i", "/films/Film.mkv"],
        [StagedOutput(temp_path=str(temp), final_path=str(tmp_path / "Film.mkv"))]))

    assert (result.success, result.error, result.unread) == (False, MESSAGE.format("mkv"), True)
    assert os.listdir(tmp_path) == []
