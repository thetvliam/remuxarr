"""
An AVI whose H.264 or HEVC video has B-frames stays an AVI.

An AVI stores the order of its frames and no presentation time. For MPEG-4
Part 2, FFmpeg works the times out when asked to (test_avi_timestamps.py);
for H.264 and HEVC it does not try (probe.UNTIMED_IN_AVI), so a conversion to
MP4 gave each frame the time of the one stored after it. With B-frames, as
x264 and x265 write by default, that is out of order: 69 of 150 frames went
back in time on six seconds of x264. Without them the whole video was one
frame late against its sound.

So one with B-frames is not converted, as one with packed B-frames is not
(test_packed_divx.py), and for one without, FFmpeg is not asked for times:
its frames are stored in the order they are shown. probe.has_reordered_frames
reads which it is, scanner.untimed_bframes_for asks it for an AVI wherever a
decision is made, and analyze_file keeps such a file out of MP4. That the
scan, the worker and the queue routes all ask is tested in
test_packed_divx.py, as both kinds go through the same function.

Verified by mutation, 10 applied, 10 killed. Of the whole suite as it stood
(4238 tests), none reached the reader or the reason, and three built a
command for an H.264 AVI without looking at its times, so nothing covered
any of the ten:

  • H.264, or HEVC, not among the codecs    → the reading, the reason, the
                                              command, the real conversion,
                                              one codec each
  • no AVI read for B-frames                → the reading, the scan
  • one level of B-frames taken for none    → told from none
  • any video taken to have them            → told from none, the real
                                              conversion
  • times still generated for both codecs   → the command, the real
                                              conversion
  • the packed sentence given as the reason → not converted, the scan
  • the reason naming ffprobe's codec       → not converted (H.264), the scan
  • an unreadable file, or an ffprobe that
    cannot start, not allowed for           → one that cannot be read
"""
import asyncio
import json
import subprocess

import pytest

from app.core.decision import Action, ProcessingDecision, analyze_file
from app.core.ffmpeg import build_ffmpeg_command
from app.core.probe import has_reordered_frames
from conftest import make_file_info, make_track
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import _WS, _run_job, needs_ffmpeg

# That file's fixture: a file-backed database every session points at,
# scratch folders and an empty library. Bound by assignment, as
# test_forge_undo_identity.py does: pyflakes reads an imported fixture as
# unused.
rig = _qt.rig

FRAMES, RATE = 48, 24

REASON = ("Its {} video has B-frames, and an AVI does not record when each frame is shown, "
          "so it cannot be converted to MP4 correctly and stays AVI.")
CODECS = pytest.mark.parametrize("codec, name", [("h264", "H.264"), ("hevc", "HEVC")])


# ── What is read, and for which files ────────────────────────────────────────

def test_h264_and_hevc_in_an_avi_are_read_for_b_frames(monkeypatch):
    import app.core.scanner as scanner

    read = []
    monkeypatch.setattr(scanner, "has_reordered_frames", lambda path, _: read.append(path) or True)
    monkeypatch.setattr(scanner, "is_packed_divx", lambda *_: pytest.fail("not MPEG-4 Part 2"))

    def ask(path, container, codec):
        return scanner.untimed_bframes_for(path, container, [
            {"track_type": "video", "codec": codec}, {"track_type": "audio", "codec": "mp3"}])

    assert ask("/x/a.avi", "avi", "h264") is True
    assert ask("/x/b.avi", "avi", "hevc") is True
    assert read == ["/x/a.avi", "/x/b.avi"]
    # Every other container stores the times, and MJPEG has no B-frames.
    assert ask("/x/c.mkv", "mkv", "h264") is None
    assert ask("/x/d.avi", "avi", "mjpeg") is None
    assert len(read) == 2


# ── The decision ─────────────────────────────────────────────────────────────

def _avi(codec, *audio):
    tracks = [make_track(stream_index=0, track_type="video", codec=codec)]
    for language in audio:
        tracks.append(make_track(stream_index=len(tracks), track_type="audio", codec="mp3",
                                 language=language, is_default=len(tracks) == 1))
    return make_file_info(path="/media/x/clip.avi", container="avi", video_codec=codec), tracks


@CODECS
def test_one_with_b_frames_is_not_converted(settings, codec, name):
    settings.update(prefer_mp4_container=True)
    file_info, tracks = _avi(codec, "eng")

    without = analyze_file(file_info, tracks, settings, has_untimed_bframes=False)
    held = analyze_file(file_info, tracks, settings, has_untimed_bframes=True)

    assert without.target_container == "mp4"
    assert (held.should_process, held.actions, held.reason) == (False, [], REASON.format(name))


def test_with_prefer_mp4_off_the_b_frames_are_not_the_reason(settings):
    settings.update(prefer_mp4_container=False)
    file_info, tracks = _avi("h264", "eng")

    decision = analyze_file(file_info, tracks, settings, has_untimed_bframes=True)

    assert decision.reason == "File already meets all configured criteria — no changes needed."


# ── The command ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("codec, asked", [("h264", False), ("hevc", False), ("mpeg4", True)])
def test_times_are_generated_only_where_ffmpeg_can(codec, asked):
    decision = ProcessingDecision(
        should_process=True, reason="", target_container="mp4", source_container="avi",
        actions=[Action(action_type="change_container", description="")])
    tracks = [{"stream_index": 0, "track_type": "video", "codec": codec, "language": "und"},
              {"stream_index": 1, "track_type": "audio", "codec": "mp3", "language": "und"}]

    cmd = build_ffmpeg_command("in.avi", "out.tmp", decision, tracks)

    assert ("+genpts" in cmd) is asked


# ── Real files ───────────────────────────────────────────────────────────────

def _encode(path, encoder, b_frames):
    """Two seconds from x264 or x265 with that many B-frames in a row. AC3
    sound: FFmpeg's MP3 starts before zero, which moves the video in an AVI.
    HEVC is tagged, as FFmpeg reads its own untagged one back as raw video."""
    params = {"libx264": ["-x264-params", f"bframes={b_frames}"],
              "libx265": ["-tag:v", "HEVC", "-x265-params", f"log-level=error:bframes={b_frames}"]
              }[encoder]
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", f"testsrc=size=64x64:rate={RATE}:duration={FRAMES / RATE}",
                    "-f", "lavfi", "-i", f"sine=duration={FRAMES / RATE}",
                    "-map", "0:v", "-map", "1:a", "-c:v", encoder, *params, "-pix_fmt", "yuv420p",
                    "-c:a", "ac3", "-f", "avi", str(path)], check=True)
    return path


def _prefer_mp4(rig):
    from app.database.models import AppSetting
    with rig.Session() as db:
        db.merge(AppSetting(key="prefer_mp4_container", value=json.dumps(True)))
        db.commit()


def _times(path, stream):
    """Each decoded frame's presentation time in milliseconds."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries",
                          "frame=pts_time", "-print_format", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return [round(float(f["pts_time"]) * 1000) for f in json.loads(out)["frames"]]


@needs_ffmpeg
@pytest.mark.parametrize("encoder", ["libx264", "libx265"])
def test_b_frames_are_told_from_none(tmp_path, encoder):
    for b_frames, expected in ((0, False), (1, True), (3, True)):
        clip = _encode(tmp_path / f"{b_frames}.avi", encoder, b_frames)
        assert has_reordered_frames(str(clip)) is expected, b_frames


@needs_ffmpeg
def test_a_file_that_cannot_be_read_says_nothing(tmp_path):
    (tmp_path / "text.avi").write_text("not a video")
    assert has_reordered_frames(str(tmp_path / "text.avi")) is None
    assert has_reordered_frames(str(tmp_path / "missing.avi")) is None
    assert has_reordered_frames(str(tmp_path / "missing.avi"), str(tmp_path / "no-ffprobe")) is None


@needs_ffmpeg
def test_neither_a_scan_nor_the_worker_converts_one_with_b_frames(rig):
    """The worker as well: a job queued before the check existed is decided
    again when it is picked up."""
    from app.core import scanner
    from app.database.models import QueueItem

    _prefer_mp4(rig)
    clip = finished(_encode(rig.library / "Clip.avi", "libx264", 3))
    before = clip.read_bytes()

    with rig.Session() as db:
        assert scanner.queue_single_file(db, str(clip)) is None
        item = db.query(QueueItem).one()
        assert (item.status, item.reason) == ("skipped", REASON.format("H.264"))
        item.status = "pending"
        db.commit()

    async def go():
        job_id = rig.worker._claim_next()
        await rig.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
    asyncio.run(go())

    assert sorted(p.name for p in rig.library.iterdir()) == ["Clip.avi"]
    assert clip.read_bytes() == before


@needs_ffmpeg
@pytest.mark.parametrize("encoder", ["libx264", "libx265"])
def test_one_without_b_frames_keeps_its_picture_with_its_sound(rig, encoder):
    _prefer_mp4(rig)
    clip = finished(_encode(rig.library / "Clip.avi", encoder, 0))

    assert "change_container" in _run_job(rig, clip)
    converted = rig.library / "Clip.mp4"

    assert _times(converted, "v:0") == [round(n * 1000 / RATE) for n in range(FRAMES)]
    assert _times(converted, "a:0")[0] == 0
