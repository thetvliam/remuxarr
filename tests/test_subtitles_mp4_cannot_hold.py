"""
A file keeping a subtitle MP4 cannot hold stays in its container.

Remuxarr copies the subtitles it keeps, and FFmpeg's MP4 muxer has a tag for
three subtitle codecs only: mov_text, ttml and dvd_subtitle, none of which a
file that would convert can hold. decision.py used to list the codecs that
fail, and an FLV's onTextData captions, which FFmpeg reads as "text", were
not on it: under Prefer MP4 Container such an FLV was queued for MP4 and its
job failed every time (found with the testlib explorer, library file 45).
Now any kept subtitle holds a file that is not an MP4 where it is
(decision.py, at subs_block_mp4).

Real FFmpeg and the real scanner.

Verified by mutation, 5 applied 5 killed, each run first against the suite
before these tests (less the four tests this change rewrote or removed):
the old list of failing codecs put back (survived it; killed here and by
test_decision.py's teletext test); the FLV's "text" alone let through
(survived it; killed here only); DVB teletext alone let through (survived
it; killed by the teletext test only); subtitles never holding a file, and
only bitmap subtitles holding one (both already killed by existing SubRip
and ASS tests, so not claimed here).
"""
import json
import subprocess

from tests import test_quicktime_files as _qt
from tests.test_quicktime_files import needs_ffmpeg

# That file's fixture: a file-backed database every session points at,
# scratch folders and an empty library. Bound by assignment, as
# test_avi_language_tags.py does: pyflakes reads an imported fixture as
# unused.
rig = _qt.rig

_CAPTIONS = "1\n00:00:00,200 --> 00:00:00,800\nHello\n"


def _flv(path, captions=False):
    """An H.264 and AAC FLV, with an onTextData caption track if asked."""
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1",
           "-f", "lavfi", "-i", "sine=duration=1"]
    if captions:
        srt = path.with_suffix(".srt")
        srt.write_text(_CAPTIONS)
        cmd += ["-i", str(srt), "-map", "2:s", "-c:s", "text"]
    cmd += ["-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-c:a", "aac",
            "-f", "flv", str(path)]
    subprocess.run(cmd, check=True)
    if captions:
        srt.unlink()
    return path


def _subtitle_codecs(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
         "-select_streams", "s", str(path)],
        capture_output=True, text=True, check=True).stdout
    return [s["codec_name"] for s in json.loads(out)["streams"]]


@needs_ffmpeg
def test_an_flv_caption_track_cannot_be_copied_into_mp4(tmp_path):
    """What the rule rests on, with the FFmpeg Remuxarr runs: the captions
    read as "text", and MP4 refuses to take them as they are."""
    clip = _flv(tmp_path / "captions.flv", captions=True)
    assert _subtitle_codecs(clip) == ["text"]
    copied = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-map", "0", "-c", "copy",
         "-f", "mp4", str(tmp_path / "out.mp4")],
        capture_output=True, text=True)
    assert copied.returncode != 0
    assert "Could not find tag for codec text" in copied.stderr


@needs_ffmpeg
def test_an_flv_with_captions_is_not_converted(rig):
    """The same FLV without its captions converts, so it is the caption
    track, and nothing else about an FLV, that holds this one."""
    from app.core import scanner
    from app.database.models import AppSetting, QueueItem

    with rig.Session() as db:
        db.merge(AppSetting(key="prefer_mp4_container", value=json.dumps(True)))
        db.commit()
    plain = _flv(rig.library / "Plain.flv")
    captioned = _flv(rig.library / "Captioned.flv", captions=True)

    with rig.Session() as db:
        item = scanner.queue_single_file(db, str(plain))
        assert item is not None and item.status == "pending"
        assert "change_container" in [a.action_type for a in item.planned_actions]

        assert scanner.queue_single_file(db, str(captioned)) is None
        held = [q.status for q in db.query(QueueItem)
                if q.media_file.path == str(captioned)]
    # Recorded as skipped, with the reason a file held by any other kept
    # subtitle gets.
    assert held == ["skipped"]
