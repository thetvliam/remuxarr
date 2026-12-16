"""
Remove Cover Art, for a cover stored as a video track.

Copying every stream of a file that has a cover can lose what marks it as
one: FFmpeg's Matroska muxer writes an attached picture as an ordinary video
track. The file then has two videos, the second a single JPEG. Until this,
Remuxarr kept it as it keeps every video track, carried it into the MP4, and
left a file in Matroska for a PNG, which an MP4's list of video codecs does
not have.

What gives one away is in the probe already (probe.cover_tracks): a
still-image codec, one picture, and a film in another codec beside it. All
three are needed, as the wrong answer here removes a video. Everything that
took for granted that a job keeps every video track is tested below with one
left out: both commands, the container decision, the Dolby Vision check that
pairs video streams by place, and a revert.

Verified by mutation, 17 applied, 17 killed, all run first against the suite
without this file. Thirteen survived it, and are killed here:

  the image codec not asked for, or the film beside it; an MP4's frame
  count, mkvmerge's or the duration not read; an attached picture counted as
  a track; the FILENAME tag not read; the Dolby Vision check not skipping a
  cover; a cover still judged for the container; a cover still mapped by
  FFmpeg, or still kept for mkvmerge; mkvmerge not told which videos to keep;
  a cover track looked for among the attachments

Four were killed there already, and are here too: any image track taken for
a cover, one that says nothing taken for one, a plain video drop taking the
film, and a cover dropped with the setting off.
"""
import subprocess

import pytest

from app.core.decision import Action, ProcessingDecision, analyze_file
from app.core.ffmpeg import build_ffmpeg_command
from app.core.probe import cover_art, cover_tracks
from tests import test_creation_date as dated
from tests.conftest import make_file_info, make_track
from tests.test_cover_art_removal import _film, _images, _only, _revert, _run
from tests.test_creation_date import needs_ffmpeg
from tests.test_dolby_vision import _dv_file
from tests.test_kept_file_tags import _scan_and_run
from tests.test_mkvmerge_jobs import _writer

# Bound by assignment: pyflakes reads an imported fixture as unused.
rig = dated.rig


# ── Telling a cover from a video ─────────────────────────────────────────────

def _video(index, codec, *, flags=(), nb_frames=None, **tags):
    stream = {"index": index, "codec_type": "video", "codec_name": codec,
              "disposition": {flag: 1 for flag in flags}, "tags": tags}
    return stream if nb_frames is None else {**stream, "nb_frames": nb_frames}


FILM = _video(0, "h264", DURATION="01:30:00.000000000", NUMBER_OF_FRAMES="129600")


@pytest.mark.parametrize("cover", [
    _video(1, "mjpeg", nb_frames="1"),
    _video(1, "mjpeg", NUMBER_OF_FRAMES="1"),
    _video(1, "png", DURATION="00:00:00.000000000"),
    _video(1, "mjpeg", DURATION="00:00:00.040000000"),
], ids=["an MP4's frame count", "mkvmerge's frame count", "copied from an attachment",
        "mapped from an image file"])
def test_a_single_picture_beside_a_film_is_a_cover(cover):
    """The figures are the ones FFmpeg 8.1.3 and mkvmerge 104 write."""
    assert cover_tracks({"streams": [FILM, cover]}) == {1}


def test_a_cover_is_found_before_the_film_too():
    assert cover_tracks({"streams": [_video(0, "mjpeg", nb_frames="1"),
                                     {**FILM, "index": 1}]}) == {0}


@pytest.mark.parametrize("streams", [
    [FILM, _video(1, "mjpeg", DURATION="01:30:00.000000000")],
    [FILM, _video(1, "mjpeg", nb_frames="9")],
    [FILM, _video(1, "mjpeg")],
    [FILM, _video(1, "mjpeg", DURATION="unknown")],
    [FILM, _video(1, "h264", nb_frames="1")],
    [_video(0, "mjpeg", nb_frames="1")],
    [_video(0, "mjpeg", DURATION="01:30:00.000000000"), _video(1, "png", nb_frames="1")],
    [FILM, _video(1, "mjpeg", flags=["attached_pic", "timed_thumbnails"], nb_frames="1")],
], ids=["a second video in MJPEG", "a slideshow", "a track that says nothing",
        "a duration that is not one", "a frame of H.264", "the only video there is",
        "a film in MJPEG itself", "the picture of an iTunes film's one chapter"])
def test_anything_else_is_left_as_a_video(streams):
    assert cover_tracks({"streams": streams}) == set()
    assert cover_art({"streams": streams}) == []


def test_it_is_named_by_the_file_it_was_attached_as():
    cover = _video(2, "mjpeg", DURATION="00:00:00.000000000", FILENAME="cover.jpg")
    unnamed = _video(3, "png", nb_frames="1")

    assert cover_art({"streams": [FILM, cover, unnamed]}) == [[2, "cover.jpg"], [3, "png"]]


# ── The decision and the command ─────────────────────────────────────────────

def _decide(settings, **changed):
    tracks = [make_track(0, "video", "h264"), make_track(1, "audio", "aac", "eng"),
              make_track(2, "video", "png")]
    info = {**make_file_info(container="mkv"), "cover_art": [[2, "cover.png"]]}
    return analyze_file(info, tracks, {**settings, "prefer_mp4_container": True, **changed})


def test_a_png_cover_no_longer_keeps_a_file_from_mp4(settings):
    decision = _decide(settings, remove_cover_art=True)

    assert decision.target_container == "mp4"
    assert "Remove cover art" in decision.reason


def test_with_the_setting_off_it_is_the_video_track_it_was(settings):
    decision = _decide(settings, remove_cover_art=False)

    assert not decision.should_process


@pytest.mark.parametrize("track_type, mapped", [("cover", ["0:0"]), ("video", ["0:0", "0:1"])])
def test_only_a_cover_is_ever_left_out_of_the_videos(track_type, mapped):
    """No plan drops a video today. If one ever did by mistake, the film
    would stay (test_mkvtoolnix pins the same for mkvmerge)."""
    decision = ProcessingDecision(should_process=True, reason="", target_container="mkv", actions=[
        Action("drop_track", "", track_type=track_type, stream_index=1)])

    cmd = build_ffmpeg_command("/m/in.mkv", "/t/out", decision,
                               [make_track(0, "video", "h264"), make_track(1, "video", "mjpeg")])

    assert [cmd[i + 1] for i, arg in enumerate(cmd)
            if arg == "-map" and cmd[i + 1] != "0:t?"] == mapped


# ── Real jobs ────────────────────────────────────────────────────────────────

def _streams(path):
    """Each stream's kind and the checksum of its packets, in order."""
    return [tuple(line.split(",")[1:]) for line in subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-map", "0:a", "-c", "copy",
         "-f", "streamhash", "-hash", "md5", "-"],
        capture_output=True, text=True, check=True).stdout.splitlines()]


def _with_a_cover_track(tmp_path, path, *, image="cover.jpg", first=False):
    """A film whose cover is a video track, after it or before it."""
    _film(tmp_path, tmp_path / "attached.mkv")      # leaves plain.mkv and the images
    maps = ["-map", "1", "-map", "0"] if first else ["-map", "0", "-map", "1"]
    _run("ffmpeg", "-v", "error", "-y", "-i", tmp_path / "plain.mkv", "-i", tmp_path / image,
         *maps, "-c", "copy", path)
    return path


@needs_ffmpeg
def test_copying_every_stream_is_what_makes_one(tmp_path):
    """The premise, which is FFmpeg's doing: an attached cover comes out of
    -map 0 -c copy as a video track with its file's name."""
    from app.core.probe import probe_file

    attached = _film(tmp_path, tmp_path / "attached.mkv")
    copied = tmp_path / "copied.mkv"
    _run("ffmpeg", "-v", "error", "-y", "-i", attached, "-map", "0", "-c", "copy", copied)

    assert cover_tracks(probe_file(str(attached))) == set()
    probe = probe_file(str(copied))
    assert len(cover_tracks(probe)) == 2
    assert [name for _, name in cover_art(probe)] == ["cover.jpg", "small.png"]


@needs_ffmpeg
@pytest.mark.parametrize("name, to_mp4, image, first", [
    ("Film.mkv", False, "cover.jpg", False),
    ("Film.mkv", True, "cover.jpg", True),
    ("Film.mkv", True, "small.png", False),
    ("Film.mp4", False, "cover.jpg", False),
], ids=["kept Matroska", "converted, the cover first", "converted, a PNG", "an MP4"])
def test_a_job_drops_it_and_a_revert_gives_it_back(rig, tmp_path, name, to_mp4, image, first):
    rig.set("prefer_mp4_container", to_mp4)
    source = _with_a_cover_track(tmp_path, rig.library / name, image=image, first=first)
    before = _streams(source)
    film = _streams(tmp_path / "plain.mkv")
    assert len(before) == len(film) + 1, "fixture has no cover track"

    jobs, _ = _scan_and_run(rig)

    assert jobs == [("success", None)]
    output = _only(rig).path
    assert output.endswith(".mp4") == (to_mp4 or name.endswith(".mp4"))
    assert _streams(output) == film
    again, stats = _scan_and_run(rig)
    assert (stats.queued, stats.skipped) == (0, 1)

    _revert(rig)

    assert _streams(source) == before


@needs_ffmpeg
@pytest.mark.parametrize("lists_agree", [True, False])
def test_mkvmerge_is_told_which_video_to_keep(rig, tmp_path, monkeypatch, lists_agree):
    """A regional language sends the job to mkvmerge, which copies every
    video track unless told. The check after it then refused the output and
    FFmpeg ran the job, losing the region. The cover is no attachment, so
    how the two tools list those has no say."""
    import app.core.ffmpeg as ff

    source = _with_a_cover_track(tmp_path, rig.library / "Film.mkv")
    _run("mkvpropedit", "-q", source, "--edit", "track:a1", "--set", "language-ietf=en-GB")
    if not lists_agree:
        monkeypatch.setattr(ff.mkvtoolnix, "attachments_kept", lambda *_args: None)

    jobs, _ = _scan_and_run(rig)

    assert jobs == [("success", None)]
    assert _writer(source).startswith("mkvmerge"), "FFmpeg ran the job"
    assert _streams(source) == _streams(tmp_path / "plain.mkv")


@needs_ffmpeg
def test_a_dolby_vision_film_after_its_cover_is_not_refused(rig, tmp_path):
    """The check that no Dolby Vision record is lost pairs video streams by
    place, and the film moves up one when the cover before it goes."""
    from app.core.probe import dolby_vision, probe_file

    film = tmp_path / "dv.mkv"
    _dv_file(film, profile=8)
    cover = _images(tmp_path)[0]
    source = rig.library / "Film.mkv"
    _run("ffmpeg", "-v", "error", "-y", "-i", cover, "-i", film, "-map", "0", "-map", "1",
         "-c", "copy", "-strict", "unofficial", source)
    assert list(dolby_vision(probe_file(str(source)))) == [1], "fixture has no Dolby Vision"

    jobs, _ = _scan_and_run(rig)

    assert jobs == [("success", None)]
    assert [dv.profile for dv in dolby_vision(probe_file(str(source))).values()] == [8]
    assert cover_tracks(probe_file(str(source))) == set()
