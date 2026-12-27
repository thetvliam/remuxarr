"""
A revert gives H.264 and HEVC back in the way an AVI or a WMV stored them.

Both are stored in one of two ways: each unit behind a start code, as an AVI
or a WMV usually has them, or behind its length, as an MP4 does. A conversion
to MP4 changes the first into the second, and the revert copied that back as
it was. FFmpeg refuses it in an AVI under the tag H264, x264's own, so the
revert failed. Under any other tag it wrote the file: H.264 played in FFmpeg
but was not the original, HEVC tagged H265 came back as one broken frame, and
HEVC in a WMV could not be read at all, and all of them were reported as
reverted.

The point now records which way H.264 was stored (is_avc in
revert.build_manifest), and the restore puts the start codes back
(ffmpeg._start_code_filter). A WMV's video gets its codec tag back too, as an
AVI's already did (test_revert_restore.py).

Verified by mutation, 12 applied, 12 killed. No test of the whole suite as it
stood (4251 tests) restored H.264 or HEVC into an AVI, or anything into a WMV,
so eleven were uncovered; the twelfth, every container taken for one of the
two, test_revert_restore.py's other-container test kills as well.

  • how H.264 is stored not recorded        → the point, the real files
                                              tagged avc1
  • the tag H264 not enough by itself       → the rule
  • the tag asked where the record says     → the rule, the real files
                                              tagged avc1
  • avc1, hvc1 or hev1 not taken for an
    MP4's (one mutant each)                 → the rule
  • the record read the wrong way round     → the rule, the real files, the
                                              copy from an MP4
  • no filter for H.264, or for HEVC        → the rule, the real files
  • a WMV left out                          → the rule, its tag, its files
  • every container taken for one           → no other container
  • the filter put on the next stream       → the rule, the real files
"""
import asyncio
import json
import subprocess

import pytest

from app.core.ffmpeg import build_restore_command
from app.core.revert import build_manifest
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import _run_job, needs_ffmpeg

# That file's fixture: a file-backed database every session points at,
# scratch folders and an empty library. Bound by assignment, as
# test_forge_undo_identity.py does: pyflakes reads an imported fixture as
# unused.
rig = _qt.rig

H264, HEVC = "h264_mp4toannexb", "hevc_mp4toannexb"


# ── The rule ─────────────────────────────────────────────────────────────────

def _command(container, codec, tag, is_avc=None):
    video = {"index": 0, "type": "video", "codec": codec, "codec_tag": tag, "is_avc": is_avc,
             "processed_index": 0}
    audio = {"index": 1, "type": "audio", "codec": "mp3", "codec_tag": "U[0][0][0]",
             "processed_index": 1}
    return build_restore_command("in.mp4", None, "out.tmp", {
        "version": 1, "path": "/m/Clip", "container": container, "chapters": 0,
        "streams": [video, audio]})


def _written(cmd, option):
    return {a: cmd[i + 1] for i, a in enumerate(cmd) if a.startswith(option)}


@pytest.mark.parametrize("codec, tag, is_avc, expected", [
    # As recorded, whatever the tag says.
    ("h264", "X264", "false", H264),
    ("h264", "avc1", "false", H264),
    ("h264", "X264", "true", None),
    ("h264", "avc1", "true", None),
    # FFmpeg takes nothing but start codes under this tag.
    ("h264", "H264", "false", H264),
    ("h264", "H264", "true", H264),
    # A point from before it was recorded, or from before tags were.
    ("h264", "H264", None, H264),
    ("h264", "X264", None, H264),
    ("h264", "avc1", None, None),
    ("h264", None, None, H264),
    # ffprobe never says it for HEVC.
    ("hevc", "HEVC", None, HEVC),
    ("hevc", "H265", None, HEVC),
    ("hevc", "hvc1", None, None),
    ("hevc", "hev1", None, None),
    # Other video has no such thing.
    ("mpeg4", "XVID", None, None),
])
def test_start_codes_are_put_back_where_the_original_had_them(codec, tag, is_avc, expected):
    for container in ("avi", "wmv"):
        assert _written(_command(container, codec, tag, is_avc), "-bsf") == (
            {"-bsf:0": expected} if expected else {})


def test_no_other_container_gets_them():
    """An MP4 or a Matroska file stores the length, and FFmpeg puts start
    codes into a TS by itself."""
    for container in ("mp4", "mkv", "ts"):
        assert _written(_command(container, "h264", "H264", "false"), "-bsf") == {}, container


def test_a_wmvs_video_gets_its_codec_tag_back():
    assert _written(_command("wmv", "h264", "H264", "false"), "-tag") == {"-tag:0": "H264"}


def test_the_point_records_how_h264_was_stored():
    probe = {"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264",
                          "is_avc": "false"},
                         {"index": 1, "codec_type": "video", "codec_name": "hevc"}]}

    manifest = build_manifest(probe, original_path="/m/Clip.avi", original_container="avi")

    assert [s["is_avc"] for s in manifest["streams"]] == ["false", None]


# ── Real files, through a job and its revert ─────────────────────────────────

def _make(path, encoder, tag, *args):
    """Two seconds without B-frames, as an AVI with them is not converted
    (test_avi_reordered_frames.py)."""
    quiet = {"libx264": ["-x264-params", "bframes=0"],
             "libx265": ["-x265-params", "log-level=error:bframes=0"]}[encoder]
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=64x64:rate=24:duration=2",
                    "-f", "lavfi", "-i", "sine=duration=2", "-map", "0:v", "-map", "1:a",
                    "-c:v", encoder, *quiet, "-pix_fmt", "yuv420p", "-c:a", "ac3",
                    "-tag:v", tag, *args, str(path)], check=True)
    return path


def _video(path):
    """Codec, tag, how H.264 is stored, and each picture's hash."""
    stream = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams",
         "-print_format", "json", str(path)],
        capture_output=True, text=True, check=True).stdout)["streams"][0]
    pictures = subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-map", "0:v:0",
         "-f", "framemd5", "-"], capture_output=True, text=True, check=True).stdout
    return (stream["codec_name"], stream["codec_tag_string"], stream.get("is_avc"),
            [line for line in pictures.splitlines() if not line.startswith("#")])


def _packets(path):
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0", "-c", "copy",
         "-f", "streamhash", "-"], capture_output=True, text=True, check=True).stdout


def _convert_and_revert(rig, clip, *, between=None):
    from app.core.revert_restore import restore_revert_point
    from app.database.models import AppSetting, RevertPoint

    with rig.Session() as db:
        db.merge(AppSetting(key="prefer_mp4_container", value=json.dumps(True)))
        db.commit()
    assert "change_container" in _run_job(rig, clip)
    assert [p.name for p in rig.library.iterdir()] == ["Clip.mp4"]
    with rig.Session() as db:
        point = db.query(RevertPoint).one()
        if between:
            between(point)
            db.commit()
        point_id = point.id

    outcome = asyncio.run(restore_revert_point(point_id))

    assert outcome.success, outcome.error
    assert [p.name for p in rig.library.iterdir()] == [clip.name]


@needs_ffmpeg
@pytest.mark.parametrize("name, encoder, tag", [
    ("Clip.avi", "libx264", "H264"), ("Clip.avi", "libx264", "X264"),
    ("Clip.avi", "libx264", "avc1"), ("Clip.avi", "libx265", "HEVC"),
    ("Clip.avi", "libx265", "H265"), ("Clip.wmv", "libx264", "H264"),
    ("Clip.wmv", "libx265", "HEVC")])
def test_it_comes_back_as_it_was(rig, name, encoder, tag):
    clip = finished(_make(rig.library / name, encoder, tag, "-f",
                          "asf" if name.endswith("wmv") else "avi"))
    video, packets = _video(clip), _packets(clip)
    assert (video[1], len(video[3])) == (tag, 48)

    _convert_and_revert(rig, clip)

    assert _video(clip) == video
    # HEVC, and H.264 in a WMV, get their parameter sets again before a
    # keyframe, so the packets differ; the pictures and their times do not.
    if (encoder, clip.suffix) == ("libx264", ".avi"):
        assert _packets(clip) == packets


@needs_ffmpeg
def test_one_copied_from_an_mp4_stays_as_the_mp4_had_it(rig, tmp_path):
    """FFmpeg gives it the MP4's tag, and its units have their lengths."""
    source = _make(tmp_path / "source.mp4", "libx264", "avc1")
    clip = rig.library / "Clip.avi"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-c", "copy", str(clip)],
                   check=True)
    finished(clip)
    video, packets = _video(clip), _packets(clip)
    assert video[1:3] == ("avc1", "true"), "fixture changed"

    _convert_and_revert(rig, clip)

    assert _video(clip) == video
    assert _packets(clip) == packets


@needs_ffmpeg
def test_a_point_from_before_this_reverts_too(rig):
    """It records the tag and not how the video was stored."""
    clip = finished(_make(rig.library / "Clip.avi", "libx264", "H264"))
    video, packets = _video(clip), _packets(clip)

    def older(point):
        manifest = json.loads(point.manifest)
        for stream in manifest["streams"]:
            del stream["is_avc"]
        point.manifest = json.dumps(manifest)

    _convert_and_revert(rig, clip, between=older)

    assert _video(clip) == video
    assert _packets(clip) == packets
