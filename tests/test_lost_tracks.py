"""
A finished file that lacks a track it was made to keep replaces nothing.

FFmpeg can lose a track and exit 0. It did so with a Blu-ray's PGS subtitles and
LPCM sound in a TS (test_ts_unwritable_tracks.py), and every job on one counted
as a success. Such a file is left alone now. What was missing was a look at the
result: the worker had both files probed (worker._lost_tags_error) and compared
their tags and their Dolby Vision, not their tracks.

It counts the video, audio and subtitle tracks now, for a job, an AC3 Forge add
or undo, and a revert (stream_check.lost_tracks). One that lacks any fails, and
the file, its revert point and the stored tracks stay as they were. An audio
track that holds nothing is not missed, as FFmpeg leaves it out of an MP4.

FFmpeg here is the real one, with a script in its place that takes a track out
of what it wrote. The first test needs none: with the rule for a TS taken away,
FFmpeg does it by itself.

Verified by mutation, 19 applied, 19 killed. No test of the suite as it stood
(4652 tests) gave a file that lacked a track or held one too many, over 624
counts, so 16 survived it. The three marked * were caught there already:

  • nothing counted for a job or a Forge
    run, or for a revert                    → the case it was made for, a job,
                                              Forge's two, the revert
  • video, audio or subtitles not counted   → a job, each its own case
  • the tracks a job removes counted as
    kept *                                  → every job
  • Forge's AC3 not allowed for in an add,
    or in an undo *                         → each its own test
  • an empty track missed                   → one that holds nothing
  • everything excused when the packets
    cannot be counted                       → nothing is excused
  • the packets counted every time          → is not read again
  • the time limit not passed on by a job,
    Forge or a revert                       → one that holds nothing, Forge's
                                              add, the revert
  • every track looked up in one file       → the file it came from
  • one too many taken for a loss           → one type does not make up
  • a cover counted among a revert's tracks → a cover is no track to miss
  • a restored file that cannot be read let
    through                                 → the revert, of everything
  • what else finishes a restored file left
    out *                                   → test_itunes_tags.py
"""
import asyncio
import json
import os
import subprocess
import sys

import pytest

from app.config import settings as app_settings
from app.core import ffmpeg, stream_check
from app.core.stream_check import Wanted, lost_tracks
from app.core.subprocess_runner import count_packets
from app.core.worker import LOST_TRACKS
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import _WS, _run_job, needs_ffmpeg
from tests.test_ts_unwritable_tracks import _m2ts

pytestmark = needs_ffmpeg

# That file's fixture: English audio kept, MP4 not preferred, revert points on.
rig = _qt.rig

# In FFmpeg's place: once it has written a file whose name starts with NAME, the
# streams WITHOUT names are taken out of it, or its content where that is "all".
_LOSING = """#!{python}
import os, subprocess, sys
done = subprocess.run(["ffmpeg", *sys.argv[1:]])
out = next((a for a in sys.argv[1:] if os.path.basename(a).startswith({name!r})), None)
if out and done.returncode == 0:
    if {without!r} == "all":
        open(out, "wb").write(b"nothing")
    else:
        kind = "mp4" if open(out, "rb").read(8)[4:] == b"ftyp" else "matroska"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", out, "-map", "0", "-map",
                        "-0:" + {without!r}, "-c", "copy", "-f", kind, out + ".less"], check=True)
        os.replace(out + ".less", out)
sys.exit(done.returncode)
"""


@pytest.fixture
def losing(tmp_path, monkeypatch):
    def put(name, without):
        script = tmp_path / "losing_ffmpeg"
        script.write_text(_LOSING.format(python=sys.executable, name=name, without=without))
        script.chmod(0o755)
        monkeypatch.setattr(app_settings, "FFMPEG_PATH", str(script))
    return put


@pytest.fixture
def counted(monkeypatch):
    """The files whose packets were counted, each with the time it was given."""
    asked, real = [], stream_check.count_packets

    async def count(path, timeout_seconds=None):
        asked.append((os.path.basename(path), timeout_seconds))
        return await real(path, timeout_seconds)
    monkeypatch.setattr(stream_check, "count_packets", count)
    return asked


def _film(rig, name="Film.mkv", *, empty=False):
    """
    English AAC 5.1, German AC3 and an English subtitle. With `empty`, a second
    English track too, in the header and without a packet: its one second of
    sound was cut off with the start of the film.
    """
    srt = rig.library.parent / "line.srt"
    srt.write_text("1\n00:00:04,000 --> 00:00:05,000\nHello\n")
    whole = rig.library.parent / "whole.mkv"
    extra = (["-f", "lavfi", "-i", "sine=duration=1:sample_rate=48000"] if empty else [])
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=352x288:rate=10:duration=6",
                    "-f", "lavfi", "-i", "sine=duration=6:sample_rate=48000", "-i", str(srt),
                    *extra, "-map", "0", "-map", "1", "-map", "1", *(["-map", "3"] * empty),
                    "-map", "2", "-c:v", "libx264", "-g", "10", "-c:a", "ac3", "-ac", "2",
                    "-c:a:0", "aac", "-ac:a:0", "6", "-c:s", "subrip",
                    "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=ger",
                    "-metadata:s:a:2", "language=eng", "-metadata:s:s:0", "language=eng",
                    str(whole)], check=True)
    film = rig.library / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "3", "-i", str(whole), "-map", "0",
                    "-c", "copy", str(film)], check=True)
    return finished(film)


def _set(rig, **values):
    from app.database.models import AppSetting

    with rig.Session() as db:
        for key, value in values.items():
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()


def _kinds(path):
    return subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of",
                           "csv=p=0", str(path)], capture_output=True, text=True,
                          check=True).stdout.split()


def _job(rig, film):
    """How a job on the film ends: its status and its error."""
    from app.database.models import QueueItem

    _run_job(rig, film)
    with rig.Session() as db:
        (item,) = db.query(QueueItem)
        return item.status, item.error_message


def _left_behind(rig):
    """What a run left in the temp and recycle folders."""
    root = rig.library.parent
    return [f for d in ("tmp", "recycle") if (root / d).exists() for f in os.listdir(root / d)]


# ── A job ────────────────────────────────────────────────────────────────────

def test_the_case_it_was_made_for(rig, monkeypatch):
    """A Blu-ray's LPCM sound in a TS, without the rule that leaves it alone. A
    full scan tries it again, as it does any failure of no known cause."""
    from app.core import scanner
    from app.database.models import QueueItem

    monkeypatch.delitem(ffmpeg.WRITABLE_CODECS, "ts")
    film = finished(_m2ts(rig.library / "Film.m2ts", audio=["pcm_bluray", "ac3"]))
    before = film.read_bytes()

    assert _job(rig, film) == ("failed", f"{LOST_TRACKS} It lacks 1 of 1 audio track.")
    assert film.read_bytes() == before

    with rig.Session() as db:
        scanner.scan_library(db, [str(rig.library)], force_probe=True)
        assert sorted(q.status for q in db.query(QueueItem)) == ["failed", "pending"]


@pytest.mark.parametrize("without, lacks", [
    ("v", "1 of 1 video track"),
    ("a", "1 of 1 audio track"),
    ("s", "1 of 1 subtitle track"),
])
def test_a_job_whose_file_lacks_one_replaces_nothing(rig, losing, without, lacks):
    """The German track it removes is not among those it should keep."""
    _set(rig, extract_text_subtitles_to_srt=False)
    film = _film(rig)
    before = film.read_bytes()
    losing("job_", without)

    assert _job(rig, film) == ("failed", f"{LOST_TRACKS} It lacks {lacks}.")
    assert film.read_bytes() == before
    assert os.listdir(rig.library) == [film.name]
    assert _left_behind(rig) == []


def test_one_with_every_track_is_not_read_again(rig, counted):
    _set(rig, extract_text_subtitles_to_srt=False)
    film = _film(rig)

    assert _job(rig, film) == ("success", None)

    assert _kinds(film) == ["video", "audio", "subtitle"]
    assert counted == []


# ── A track that holds nothing ───────────────────────────────────────────────

@pytest.fixture
def with_an_empty_track(rig):
    """A film that becomes an MP4, which FFmpeg gives no track for it."""
    _set(rig, prefer_mp4_container=True, extract_text_subtitles_to_srt=True)
    film = _film(rig, empty=True)
    assert _kinds(film) == ["video", "audio", "audio", "audio", "subtitle"]
    assert sorted(asyncio.run(count_packets(str(film)))) == [0, 1, 2, 4], "it is not empty"
    return film


def test_one_that_holds_nothing_is_not_missed(rig, with_an_empty_track, counted):
    assert _job(rig, with_an_empty_track) == ("success", None)

    assert _kinds(rig.library / "Film.mp4") == ["video", "audio"]
    assert counted == [("Film.mkv", 7200.0)], "not counted within the job's time limit"


def test_it_excuses_no_other(rig, with_an_empty_track, losing):
    losing("job_", "a:0")

    assert _job(rig, with_an_empty_track) == (
        "failed", f"{LOST_TRACKS} It lacks 1 of 1 audio track.")


def test_nothing_is_excused_when_the_packets_cannot_be_counted(rig, with_an_empty_track,
                                                              monkeypatch):
    async def none(path, timeout_seconds=None):
        return {}
    monkeypatch.setattr(stream_check, "count_packets", none)

    assert _job(rig, with_an_empty_track) == (
        "failed", f"{LOST_TRACKS} It lacks 1 of 2 audio tracks.")


# ── AC3 Forge ────────────────────────────────────────────────────────────────

def _forge(rig, *, undo=None):
    """How an add, or the undo of one, ends: its id, status and error."""
    from app.core import scanner
    from app.database.models import Ac3ForgeJob, MediaFile

    with rig.Session() as db:
        if undo:
            job = db.get(Ac3ForgeJob, undo)
            job.status, job.is_undo, job.progress = "undo_pending", True, 0.0
            db.commit()
        else:
            scanner.scan_library(db, [str(rig.library)], force_probe=True)
            job = rig.forge.queue_forge_job(db, db.query(MediaFile).one().id)
        job_id = job.id
    assert asyncio.run(rig.worker._process_next_forge(_WS())) is True
    with rig.Session() as db:
        job = db.get(Ac3ForgeJob, job_id)
        return job_id, job.status, job.error_message


def test_forge_that_loses_another_track_replaces_nothing(rig, losing, counted):
    """The AC3 it adds does not stand in for the German one."""
    film = _film(rig)
    before = film.read_bytes()
    losing("forge_", "a:1")

    assert _forge(rig)[1:] == ("failed", f"{LOST_TRACKS} It lacks 1 of 3 audio tracks.")
    assert film.read_bytes() == before
    assert counted == [("Film.mkv", 7200.0)]


def test_nor_does_an_undo(rig, losing):
    film = _film(rig)
    job_id, status, error = _forge(rig)
    assert (status, error) == ("success", None)
    assert _kinds(film).count("audio") == 3
    before = film.read_bytes()
    losing("forge_", "a:1")

    assert _forge(rig, undo=job_id)[1:] == (
        "undo_failed", f"{LOST_TRACKS} It lacks 1 of 2 audio tracks.")
    assert film.read_bytes() == before


# ── A revert ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("without, why", [
    ("a:1", "The restored file lacks 1 of 2 audio tracks of the original. Nothing was changed."),
    ("all", "The restored file could not be read: "),
], ids=["a track", "everything"])
def test_a_revert_whose_file_lacks_one_keeps_the_point(rig, losing, counted, without, why):
    """And the stored track, which it used to delete afterwards."""
    from app.core.revert_restore import restore_revert_point
    from app.database.models import RevertPoint

    film = _film(rig)
    assert _job(rig, film) == ("success", None)
    after_the_job, stored = film.read_bytes(), os.listdir(app_settings.RECYCLE_DIR)
    assert len(stored) == 1
    with rig.Session() as db:
        point_id = db.query(RevertPoint).one().id
    losing("revert_", without)

    outcome = asyncio.run(restore_revert_point(point_id))

    assert not outcome.success
    assert outcome.error.startswith(why)
    assert film.read_bytes() == after_the_job
    assert os.listdir(app_settings.RECYCLE_DIR) == stored
    assert set(counted) == (set() if without == "all"
                            else {("Film.mkv", 7200.0), (stored[0], 7200.0)})
    with rig.Session() as db:
        assert db.query(RevertPoint).count() == 1


def test_a_cover_is_no_track_to_miss(rig):
    """The job removes an MP4's cover and stores it. The revert maps it as it
    maps the film's picture, and it comes back as a cover, not a track."""
    from app.core.revert_restore import restore_revert_point
    from app.database.models import RevertPoint

    made = _film(rig, "Made.mkv")
    film = rig.library / "Film.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(made), "-f", "lavfi", "-i",
                    "color=red:size=64x64:duration=1:rate=1", "-map", "0:v", "-map", "0:a",
                    "-map", "1", "-c", "copy", "-c:v:1", "mjpeg", "-disposition:v:1",
                    "attached_pic", str(film)], check=True)
    os.remove(made)
    finished(film)
    kinds = _kinds(film)
    assert kinds.count("video") == 2
    assert _job(rig, film) == ("success", None)
    assert _kinds(film).count("video") == 1
    with rig.Session() as db:
        point_id = db.query(RevertPoint).one().id

    outcome = asyncio.run(restore_revert_point(point_id))

    assert (outcome.success, outcome.error) == (True, None)
    assert _kinds(film) == kinds


# ── The count ────────────────────────────────────────────────────────────────

def _lost(wanted, held, packets, monkeypatch, **kwargs):
    async def count(path, timeout_seconds=None):
        return packets[path]
    monkeypatch.setattr(stream_check, "count_packets", count)
    return asyncio.run(lost_tracks([Wanted(*track) for track in wanted], held, **kwargs))


def test_one_type_does_not_make_up_for_another(monkeypatch):
    wanted = [("video", "a", 0), ("audio", "a", 1), ("audio", "a", 2), ("subtitle", "a", 3)]
    packets = {"a": {0: 9, 1: 9, 2: 9, 3: 9}}

    assert _lost(wanted, ["video", "audio", "audio", "subtitle"], packets, monkeypatch) == ""
    assert _lost(wanted, ["video", "video", "video", "audio"], packets, monkeypatch) == (
        "1 of 2 audio tracks, 1 of 1 subtitle track")


def test_each_track_is_looked_up_in_the_file_it_came_from(monkeypatch):
    """A revert takes its tracks from the processed file and from the stored
    copy, where the same number is another track."""
    wanted = [("video", "film", 0), ("audio", "film", 1), ("audio", "stored", 0)]

    assert _lost(wanted, ["video", "audio"], {"film": {0: 9, 1: 9}, "stored": {1: 9}},
                 monkeypatch) == ""
    assert _lost(wanted, ["video", "audio"], {"film": {0: 9}, "stored": {0: 9, 1: 9}},
                 monkeypatch) == ""
    assert _lost(wanted, ["video", "audio"], {"film": {0: 9, 1: 9}, "stored": {0: 9}},
                 monkeypatch) == "1 of 2 audio tracks"
