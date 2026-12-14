"""
_pick_temp_dir falls back to the media file's own folder when TEMP_DIR
cannot be written to, as it already did when TEMP_DIR was too full; and a
TEMP_DIR that cannot be created no longer stops the app starting.

The bug (PARKED item 59): a TEMP_DIR this process could not write to was
chosen all the same, so every job, AC3 Forge run and revert failed with
"Permission denied" before touching the file. Measured with the real app
running as 99:100 and TEMP_DIR root's at 755: three jobs, a Forge run and a
revert all failed that way, and all succeeded once it fell back. PUID's
entrypoint gives TEMP_DIR away, so the cases left are a container started
with --user, a temp folder mounted read-only and one whose owner changes
while the app runs.

os.access is faked for TEMP_DIR alone, everything else passing through to
the real one. A real permission cannot stand in: the sandbox runs this
suite as root, which every permission bit lets through, and CI as an
ordinary user; and a read-only mount, the one thing that refuses root,
needs privileges to make. Each fake answers the way the real call did for
that shape of directory as 99:100 (measured): root's at 755 refuses any
write, and the user's own at 600 allows write but not search, so W_OK
alone says yes and the create still fails. All of the second shape's
protection rests on that difference.

The second bug (PARKED item 66): app.config creates TEMP_DIR as it is
imported, and a failure there escaped the import, so uvicorn never started
and the fallback above never ran. Measured with the real app: as 99:100
under a root-owned folder, as root under a read-only mount or with a file
in the way, and as root under PUID, in the entrypoint's own import. The
tests for it are at the end of this file.

Verified by mutation, 16 applied, 16 killed, each run against the whole
suite.

For item 59, M1 to M7, run first against the suite as it was, with the
fix in place: six survived, and M3 was already killed by
test_crash_after_swap's test_a_crash_before_the_swap_replaces_nothing (a
temp file landed in its library).

  M1  the permission check removed            → killed (refused, entered,
                                                 the job)
  M2  W_OK | X_OK → W_OK                       → killed (entered only)
  M3  the check inverted, every writable
      TEMP_DIR passed over                     → killed (all but the full
                                                 one, and the crash test)
  M4  the warning removed                      → killed (refused)
  M5  the warning without the uid:gid          → killed (refused)
  M6  warns, then takes TEMP_DIR anyway        → killed (refused, entered,
                                                 the job)
  M7  any writable TEMP_DIR taken, space
      unchecked                                → killed (without room only;
                                                 the reason that test exists)

M1 to M7 were run again against the code as item 66 left it (the create
split out of the general try, ahead of the permission check), re-aimed at
the same lines: each was killed by the same tests as before.

For item 66, C1 to S3, run first against the suite as it was, with the
fix in place: all nine survived.

  C1  the try around app.config's create
      removed                                 → killed (the app loads)
  C2  except OSError → except PermissionError → killed (the app loads; a
                                                 file in the way is
                                                 NotADirectoryError)
  F1  a failed create takes TEMP_DIR anyway   → killed (falls back)
  F2  the creation warning removed            → killed (falls back)
  F3  the warning without the uid:gid         → killed (falls back)
  F4  the creation branch removed, so the
      general except's space message is back  → killed (falls back)
  S1  the startup warning removed             → killed (says once)
  S2  _report_temp_dir not called from the
      lifespan                                → killed (says once)
  S3  the startup check inverted              → killed (says once, and
                                                 says nothing)

No equivalent mutants.
"""
import asyncio
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import app.core.ffmpeg as ffmpeg_mod
import app.main as main
from app.config import settings as app_settings
from app.core.decision import analyze_file
from tests.conftest import make_file_info, make_track


ffmpeg_required = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available",
)

_REFUSED = "cannot be written to"


@pytest.fixture
def folders(tmp_path, monkeypatch):
    """A TEMP_DIR and a media folder holding the file a job is for."""
    temp = tmp_path / "tmp"
    media = tmp_path / "media"
    temp.mkdir()
    media.mkdir()
    source = media / "Show.mkv"
    source.write_bytes(b"x" * 1024)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(temp))
    return temp, media, source


def _deny(monkeypatch, directory, *, search=False):
    """
    os.access as 99:100 sees `directory`: with search=False, root's at 755
    (no write, search allowed); with search=True, the user's own at 600
    (write allowed, no search).
    """
    real = os.access
    target = os.path.abspath(directory)

    def fake(path, mode, *args, **kwargs):
        if os.path.abspath(path) == target:
            if search and mode & os.X_OK:
                return False
            if not search and mode & os.W_OK:
                return False
        return real(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "access", fake)


def _room(monkeypatch):
    """Report TEMP_DIR as roomy, so only the permission check can say no."""
    real = shutil.disk_usage

    def roomy(path):
        return real(path)._replace(free=1 << 40)

    monkeypatch.setattr(ffmpeg_mod.shutil, "disk_usage", roomy)


def test_a_temp_dir_that_cannot_be_written_falls_back(folders, monkeypatch, caplog):
    temp, media, source = folders
    _room(monkeypatch)
    _deny(monkeypatch, temp)

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        chosen = ffmpeg_mod._pick_temp_dir(str(source))

    assert chosen == str(media)
    refused = [r.getMessage() for r in caplog.records if _REFUSED in r.getMessage()]
    assert len(refused) == 1, caplog.text
    # What the user has to fix: which folder, and as whom.
    assert str(temp) in refused[0]
    assert f"{os.getuid()}:{os.getgid()}" in refused[0]


def test_a_temp_dir_that_cannot_be_entered_falls_back(folders, monkeypatch):
    """Writable but not searchable: creating a file in it still fails."""
    temp, media, source = folders
    _room(monkeypatch)
    _deny(monkeypatch, temp, search=True)

    assert ffmpeg_mod._pick_temp_dir(str(source)) == str(media)


def test_a_writable_temp_dir_is_still_chosen(folders, monkeypatch, caplog):
    temp, _media, source = folders
    _room(monkeypatch)

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        chosen = ffmpeg_mod._pick_temp_dir(str(source))

    assert chosen == str(temp)
    assert _REFUSED not in caplog.text


def test_a_writable_temp_dir_without_room_still_falls_back(folders, monkeypatch):
    """
    The permission check comes first and must not end the choice: a
    writable TEMP_DIR is still weighed for space. Nothing else in the suite
    pins this on its own (measured: a version that took any writable
    TEMP_DIR passed every other test, the revert that makes TEMP_DIR look
    full included, as that revert succeeds either way).
    """
    temp, media, source = folders
    real = shutil.disk_usage

    def full(path):
        usage = real(path)
        if os.path.abspath(path) == str(temp):
            return usage._replace(free=0)
        return usage

    monkeypatch.setattr(ffmpeg_mod.shutil, "disk_usage", full)

    assert ffmpeg_mod._pick_temp_dir(str(source)) == str(media)


def _two_languages(path):
    video = path.parent / "v.mkv"
    audio = path.parent / "a.m4a"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
         "-i", "testsrc=size=160x120:rate=10:duration=2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=2", "-c:a", "aac", str(audio)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-i", str(audio),
         "-i", str(audio), "-map", "0:v", "-map", "1:a", "-map", "2:a",
         "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fre",
         "-c", "copy", "-f", "matroska", str(path)],
        check=True,
    )
    video.unlink()
    audio.unlink()


@ffmpeg_required
def test_a_job_stages_beside_the_file_when_temp_dir_is_refused(folders, monkeypatch, settings):
    """
    A real job, end to end: it succeeds, and every temp file it stages is
    in the media folder. Before the fix FFmpeg was handed a path in
    TEMP_DIR and could not open it.
    """
    temp, media, source = folders
    source.unlink()
    _two_languages(source)
    _deny(monkeypatch, temp)

    staged = []
    real_run = ffmpeg_mod.run_staged_subprocess

    async def recording(cmd, outputs, *args, **kwargs):
        staged.extend(o.temp_path for o in outputs)
        return await real_run(cmd, outputs, *args, **kwargs)

    monkeypatch.setattr(ffmpeg_mod, "run_staged_subprocess", recording)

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
    output = ffmpeg_mod.determine_output_path(str(source), decision)

    result = asyncio.run(ffmpeg_mod.execute_ffmpeg(
        str(source), output, decision, tracks, job_id=59))

    assert result.success, result.error
    assert staged, "nothing was staged"
    assert all(os.path.dirname(p) == str(media) for p in staged), staged
    assert os.listdir(temp) == []
    assert [n for n in os.listdir(media) if "remuxarr_tmp" in n] == []
    audio = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream_tags=language", "-of", "csv=p=0", output],
        capture_output=True, text=True, check=True,
    ).stdout.split()
    assert audio == ["eng"]


# ── A TEMP_DIR that cannot be created (PARKED item 66) ──────────────────────
#
# A file in the way stands for every shape that cannot be created: it
# refuses root and an ordinary user alike, as a permission would not (the
# sandbox runs this suite as root, CI as an ordinary user). The shapes
# measured with the real app, as 99:100 under a root-owned folder and as
# root under a read-only mount, fail the same call with another OSError.

_REPO = Path(__file__).resolve().parent.parent


def _blocked(tmp_path):
    """A TEMP_DIR path under a regular file, so it can never be created."""
    blocker = tmp_path / "afile"
    blocker.write_bytes(b"")
    return blocker, blocker / "tmp"


def test_a_temp_dir_that_cannot_be_created_does_not_stop_the_app(tmp_path):
    """
    app.config creates TEMP_DIR as it is imported, and a failure there used
    to escape the import, so uvicorn never started and item 59's fallback
    never got the chance to run. A child process, as that import happens
    once per process; app.main, as that is what uvicorn loads.
    """
    blocker, temp = _blocked(tmp_path)
    env = {**os.environ,
           "REMUXARR_TEMP_DIR": str(temp),
           "REMUXARR_DATABASE_PATH": str(tmp_path / "config" / "remuxarr.db")}
    result = subprocess.run(
        [sys.executable, "-c", "import app.main"],
        cwd=_REPO, env=env, capture_output=True, text=True, timeout=120)

    assert result.returncode == 0, result.stderr[-3000:]
    assert blocker.is_file()


def test_a_temp_dir_that_cannot_be_created_falls_back(tmp_path, monkeypatch, caplog):
    """
    Falls back as it already did, through the general except, but says why:
    that path logged "Could not check TEMP_DIR space", blaming space. One
    message, naming the folder, the user and group, and the system's reason.
    """
    media = tmp_path / "media"
    media.mkdir()
    source = media / "Show.mkv"
    source.write_bytes(b"x" * 1024)
    _blocker, temp = _blocked(tmp_path)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(temp))

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        chosen = ffmpeg_mod._pick_temp_dir(str(source))

    assert chosen == str(media)
    said = [r.getMessage() for r in caplog.records if r.name == "app.core.ffmpeg"]
    assert len(said) == 1, caplog.text
    assert "cannot be created" in said[0]
    assert str(temp) in said[0]
    assert f"{os.getuid()}:{os.getgid()}" in said[0]
    assert "Not a directory" in said[0]


def _start_and_stop(monkeypatch):
    """The real lifespan, with everything but the TEMP_DIR report stubbed
    out, as test_webhook_intake does for the replay."""
    async def nothing():
        pass

    monkeypatch.setattr(main, "init_db", lambda: None)
    monkeypatch.setattr(main, "_cleanup_orphaned_temp_files", lambda: None)
    monkeypatch.setattr(main, "start_worker", nothing)
    monkeypatch.setattr(main, "stop_worker", nothing)
    monkeypatch.setattr(main.webhooks, "replay_webhook_intake", nothing)
    monkeypatch.setattr(main, "_spawn", lambda coro, name: coro.close())

    async def once():
        async with main.lifespan(main.app):
            pass

    asyncio.run(once())


def test_the_start_says_once_that_temp_dir_could_not_be_made(tmp_path, monkeypatch, caplog):
    """Otherwise nothing says so until the first job, and under PUID the
    entrypoint's message names TEMP_DIR among the places it gave away."""
    _blocker, temp = _blocked(tmp_path)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(temp))

    with caplog.at_level(logging.WARNING, logger="app.main"):
        _start_and_stop(monkeypatch)

    said = [r.getMessage() for r in caplog.records
            if r.name == "app.main" and str(temp) in r.getMessage()]
    assert len(said) == 1, caplog.text
    assert "beside the file" in said[0]
    assert f"runs as {os.getuid()}:{os.getgid()}" in said[0]


def test_the_start_says_nothing_of_a_temp_dir_that_is_there(tmp_path, monkeypatch, caplog):
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(temp))

    with caplog.at_level(logging.WARNING, logger="app.main"):
        _start_and_stop(monkeypatch)

    assert "TEMP_DIR" not in caplog.text
