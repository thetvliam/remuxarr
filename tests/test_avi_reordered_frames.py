"""
An AVI whose H.264 or HEVC video has B-frames stays an AVI, and a WMV whose
video has any stays a WMV.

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

A WMV gives each frame one time, which FFmpeg takes for when it is decoded
(probe.UNTIMED_IN_WMV), so the same happened there: 68 of 150 frames of the
same x264 went back in time, and two were never shown. There it is every
codec an MP4 takes but MJPEG, as MPEG-4 is not left to be worked out either.
The WMVs here are FFmpeg's own; none from another program was tried.

Verified by mutation, 20 applied, 20 killed, the first ten for an AVI. Of the
whole suite as it stood (4238 tests), none reached the reader or the reason,
and three built a command for an H.264 AVI without looking at its times, so
nothing covered any of them. Run again, and killed again, when a WMV joined:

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

The other ten are for a WMV. Two tests of the suite as it stood (4292 tests)
read one, without B-frames, in test_revert_start_codes.py. They killed the
first two here already, and none of the other eight:

  • any WMV taken to have B-frames, or the
    answer reversed for one                 → the reading, the real
                                              conversion
  • no WMV read                             → the reading, the scan, the
                                              track that goes
  • H.264, HEVC, MPEG-4 or MPEG-2 not among
    its codecs                              → the reading, not converted,
                                              one codec each
  • a WMV read whatever its video           → the reading
  • the reason naming an AVI, or the codec
    looked up among an AVI's                → not converted, the scan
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

REASON = {"avi": "Its {} video has B-frames, and an AVI does not record when each frame is shown, "
                 "so it cannot be converted to MP4 correctly and stays AVI.",
          "wmv": "Its {} video has B-frames, and FFmpeg cannot tell from a WMV when each frame is "
                 "shown, so it cannot be converted to MP4 correctly and stays WMV."}
NAMES = {"h264": "H.264", "hevc": "HEVC", "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2"}
HELD = [("avi", "h264"), ("avi", "hevc"), *(("wmv", codec) for codec in NAMES)]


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
    # Every other container but a WMV stores the times, as a Matroska does unless
    # it was made from an AVI (test_matroska_stored_as_avi.py), and MJPEG has no
    # B-frames.
    assert ask("/x/c.mkv", "mkv", "h264") is None
    assert ask("/x/d.avi", "avi", "mjpeg") is None
    assert len(read) == 2


def test_every_codec_an_mp4_takes_is_read_in_a_wmv(monkeypatch):
    """MPEG-4 too, for any B-frames and not for packed ones as in an AVI. Not
    a WMV's usual video, which no MP4 takes, so there is nothing to ask."""
    import app.core.scanner as scanner

    read = []
    answers = iter([True, False, None, True])
    monkeypatch.setattr(scanner, "has_reordered_frames",
                        lambda path, _: read.append(path) or next(answers))
    monkeypatch.setattr(scanner, "is_packed_divx", lambda *_: pytest.fail("not an AVI"))

    def ask(codec):
        return scanner.untimed_bframes_for(f"/x/{codec}.wmv", "wmv", [
            {"track_type": "video", "codec": codec}, {"track_type": "audio", "codec": "mp3"}])

    assert [ask(codec) for codec in NAMES] == [True, False, None, True]
    assert read == [f"/x/{codec}.wmv" for codec in NAMES]
    assert [ask(codec) for codec in ("wmv3", "vc1", "mjpeg")] == [None] * 3
    assert len(read) == 4


# ── The decision ─────────────────────────────────────────────────────────────

def _film(container, codec, *audio):
    tracks = [make_track(stream_index=0, track_type="video", codec=codec)]
    for language in audio:
        tracks.append(make_track(stream_index=len(tracks), track_type="audio", codec="mp3",
                                 language=language, is_default=len(tracks) == 1))
    return make_file_info(path=f"/media/x/clip.{container}", container=container,
                          video_codec=codec), tracks


@pytest.mark.parametrize("container, codec", HELD)
def test_one_with_b_frames_is_not_converted(settings, container, codec):
    settings.update(prefer_mp4_container=True)
    file_info, tracks = _film(container, codec, "eng")

    without = analyze_file(file_info, tracks, settings, has_untimed_bframes=False)
    held = analyze_file(file_info, tracks, settings, has_untimed_bframes=True)

    assert without.target_container == "mp4"
    assert (held.should_process, held.actions, held.reason) == (
        False, [], REASON[container].format(NAMES[codec]))


def test_with_prefer_mp4_off_the_b_frames_are_not_the_reason(settings):
    settings.update(prefer_mp4_container=False)
    file_info, tracks = _film("avi", "h264", "eng")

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

def _encode(path, encoder, b_frames, *languages):
    """Two seconds with that many B-frames in a row, as an AVI or a WMV by
    its name, with a sound track in each language, or one in none. AC3 sound:
    FFmpeg's MP3 starts before zero, which moves the video in an AVI. HEVC is
    tagged, as FFmpeg reads its own untagged one back as raw video."""
    params = {"libx264": ["-x264-params", f"bframes={b_frames}"],
              "libx265": ["-tag:v", "HEVC", "-x265-params", f"log-level=error:bframes={b_frames}"],
              "mpeg4": ["-bf", str(b_frames)]}[encoder]
    sound = [arg for n, language in enumerate(languages or ["und"])
             for arg in ("-map", "1:a", f"-metadata:s:a:{n}", f"language={language}")]
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", f"testsrc=size=64x64:rate={RATE}:duration={FRAMES / RATE}",
                    "-f", "lavfi", "-i", f"sine=duration={FRAMES / RATE}",
                    "-map", "0:v", *sound, "-c:v", encoder, *params, "-pix_fmt", "yuv420p",
                    "-c:a", "ac3", "-f", {".avi": "avi", ".wmv": "asf"}[path.suffix], str(path)],
                   check=True)
    return path


def _prefer_mp4(rig):
    from app.database.models import AppSetting
    with rig.Session() as db:
        db.merge(AppSetting(key="prefer_mp4_container", value=json.dumps(True)))
        db.commit()


def _packets(path, stream):
    """Each packet's time as it is stored, and its data's hash."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_packets",
                          "-show_data_hash", "md5", "-show_entries", "packet=dts_time,data_hash",
                          "-print_format", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return [(p["dts_time"], p["data_hash"]) for p in json.loads(out)["packets"]]


def _times(path, stream):
    """Each decoded frame's presentation time in milliseconds."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries",
                          "frame=pts_time", "-print_format", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return [round(float(f["pts_time"]) * 1000) for f in json.loads(out)["frames"]]


@needs_ffmpeg
@pytest.mark.parametrize("encoder, suffix", [
    ("libx264", "avi"), ("libx265", "avi"),
    ("libx264", "wmv"), ("libx265", "wmv"), ("mpeg4", "wmv")])
def test_b_frames_are_told_from_none(tmp_path, encoder, suffix):
    for b_frames, expected in ((0, False), (1, True), (3, True)):
        clip = _encode(tmp_path / f"{b_frames}.{suffix}", encoder, b_frames)
        assert has_reordered_frames(str(clip)) is expected, b_frames


@needs_ffmpeg
def test_a_file_that_cannot_be_read_says_nothing(tmp_path):
    (tmp_path / "text.avi").write_text("not a video")
    assert has_reordered_frames(str(tmp_path / "text.avi")) is None
    assert has_reordered_frames(str(tmp_path / "missing.avi")) is None
    assert has_reordered_frames(str(tmp_path / "missing.avi"), str(tmp_path / "no-ffprobe")) is None


@needs_ffmpeg
@pytest.mark.parametrize("name, encoder, codec", [
    ("Clip.avi", "libx264", "h264"), ("Clip.wmv", "libx264", "h264"),
    ("Clip.wmv", "mpeg4", "mpeg4")])
def test_neither_a_scan_nor_the_worker_converts_one_with_b_frames(rig, name, encoder, codec):
    """The worker as well: a job queued before the check existed is decided
    again when it is picked up."""
    from app.core import scanner
    from app.database.models import QueueItem

    _prefer_mp4(rig)
    clip = finished(_encode(rig.library / name, encoder, 3))
    before = clip.read_bytes()

    with rig.Session() as db:
        assert scanner.queue_single_file(db, str(clip)) is None
        item = db.query(QueueItem).one()
        assert (item.status, item.reason) == (
            "skipped", REASON[clip.suffix[1:]].format(NAMES[codec]))
        item.status = "pending"
        db.commit()

    async def go():
        job_id = rig.worker._claim_next()
        await rig.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
    asyncio.run(go())

    assert sorted(p.name for p in rig.library.iterdir()) == [name]
    assert clip.read_bytes() == before


@needs_ffmpeg
def test_a_wmv_with_b_frames_still_loses_a_track_as_a_wmv(rig):
    """Only the conversion is held. Each frame keeps the time and the place
    it was stored with."""
    _prefer_mp4(rig)
    clip = finished(_encode(rig.library / "Clip.wmv", "libx264", 3, "eng", "ger"))
    video, sound = _packets(clip, "v:0"), _packets(clip, "a")
    assert len(video) == FRAMES and len(sound) % 2 == 0

    assert _run_job(rig, clip).count("drop_track") == 1

    assert [p.name for p in rig.library.iterdir()] == ["Clip.wmv"]
    assert _packets(clip, "v:0") == video
    assert len(_packets(clip, "a")) == len(sound) // 2


@needs_ffmpeg
@pytest.mark.parametrize("encoder, suffix", [
    ("libx264", "avi"), ("libx265", "avi"),
    ("libx264", "wmv"), ("libx265", "wmv"), ("mpeg4", "wmv")])
def test_one_without_b_frames_keeps_its_picture_with_its_sound(rig, encoder, suffix):
    _prefer_mp4(rig)
    clip = finished(_encode(rig.library / f"Clip.{suffix}", encoder, 0))
    # A WMV's video starts where its AC3 does, 6 ms in.
    stored = [round(float(time) * 1000) for time, _ in _packets(clip, "v:0")]
    if suffix == "avi":
        assert stored == [round(n * 1000 / RATE) for n in range(FRAMES)]

    assert "change_container" in _run_job(rig, clip)
    converted = rig.library / "Clip.mp4"

    assert len(stored) == FRAMES
    assert _times(converted, "v:0") == stored
    assert _times(converted, "a:0")[0] == 0
