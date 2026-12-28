"""
An AVI with a text subtitle inside is left as it is.

AVI-Mux GUI can put a whole SRT or SSA file inside an AVI. Remuxarr used to
extract it, and rewrite the film or convert it to MP4. Two things went wrong,
both FFmpeg's doing (ffmpeg.text_subtitle_in_avi says how):

  • it can misread the start of such a film, and the job saved what it read:
    with x264's video every picture up to the next keyframe was wrong;
  • it cannot write a text subtitle into an AVI, so the revert that should
    have given back the original always failed. The Recycle Bin offered it all
    the same, and every later job on the file extended the same point.

decision.analyze_file now leaves such an AVI alone, whatever it would have
become, and History says why. A point made before is listed as not usable, and
the next job that needs one replaces it, as for an FLV: those tests are in
test_revert_no_sidecar.py, which makes its AVI with put_inside below.

The first two tests pin FFmpeg, not Remuxarr. When one that does better is
moved to, they fail, and the rule can be looked at again.

Verified by mutation, 15 applied, 15 killed. No test of the suite as it stood
(4397 tests) had such an AVI, once those of test_avi_spoiled_audio.py had a
DivX subtitle in place of their SRT, and 11 survived it. The four marked *
were caught there already:

  • SRT not counted, SSA not counted        → the one left as it is, the
                                              codec it is read as
  • text FFmpeg has no name for not counted → so is one it does not know
  • a DivX subtitle counted as well *       → test_avi_spoiled_audio.py
  • any container with a text subtitle *    → any other file
  • such an AVI processed all the same      → left as it is, the scan
  • left alone only where it would stay AVI → the same, to MP4
  • only its first subtitle looked at       → the one after a DivX one
  • the reason given to one with nothing to
    do                                      → its usual reason

and in test_revert_no_sidecar.py:

  • a new point made all the same           → no point, and the refusal
  • an old point still built on             → the replaced point
  • the list and the revert not told        → the refusal with the reason
  • a record that cannot be read, or one
    with no streams *, not allowed for      → each has its test
  • every stream taken for a subtitle *     → only what the app cannot write
"""
import json
import struct
import subprocess

import pytest

from app.core.decision import analyze_file
from app.core.ffmpeg import text_subtitle_in_avi
from conftest import make_file_info, make_track
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import needs_ffmpeg

# That file's fixture: a file-backed database every session points at,
# scratch folders and an empty library, revert points on. Bound by assignment:
# pyflakes reads an imported fixture as unused.
rig = _qt.rig

LEFT = ("This AVI has a text subtitle inside. FFmpeg can misread the start of such a file "
        "and cannot write one back, so it is left as it is.")
SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello\n\n2\n00:00:01,500 --> 00:00:02,000\nThere\n"
SSA = ("[Script Info]\nScriptType: v4.00+\n\n[Events]\nFormat: Layer, Start, End, Style, Text\n"
       "Dialogue: 0,0:00:00.00,0:00:01.00,Default,Hello\n")


# ── Making one ───────────────────────────────────────────────────────────────

def _chunk(kind, contents):
    return kind + struct.pack("<I", len(contents)) + contents + b"\0" * (len(contents) % 2)


def _chunks(data, at, end):
    """(kind, contents) of each chunk between two places in a RIFF file."""
    while at + 8 <= end:
        size, = struct.unpack("<I", data[at + 4:at + 8])
        yield data[at:at + 4], data[at + 8:at + 8 + size]
        at += 8 + size + size % 2


def put_inside(avi, text):
    """
    Write a subtitle file into an AVI of FFmpeg's, as AVI-Mux GUI's author
    describes it in his paper on the format: a stream of type "txts" with one
    chunk, which holds the whole file behind a "GAB2" header. FFmpeg writes
    none. It goes ahead of the film, where FFmpeg misreads it.
    """
    data = avi.read_bytes()
    lists = {c[:4]: c[4:] for kind, c in _chunks(data, 12, len(data)) if kind == b"LIST"}
    header, streams = b"", []
    for kind, contents in _chunks(lists[b"hdrl"], 0, len(lists[b"hdrl"])):
        if kind == b"avih":
            header = contents
        elif contents[:4] == b"strl":
            streams.append(b"".join(_chunk(k, c) for k, c in _chunks(contents, 4, len(contents))
                                    if k in (b"strh", b"strf")))
    number = len(streams)
    streams.append(_chunk(b"strh", struct.pack("<4s16x7I8x", b"txts", 1, 3, 0, 1, 0, 0, 0))
                   + _chunk(b"strf", b""))
    name, body = "English\0".encode("utf-16-le"), text.encode()
    inside = (b"GAB2\0" + struct.pack("<HI", 2, len(name)) + name
              + struct.pack("<HI", 4, len(body)) + body)
    film = [(b"%02dtx" % number, inside), *_chunks(lists[b"movi"], 0, len(lists[b"movi"]))]
    movie, index = b"movi", b""
    for kind, contents in film:
        if kind[:2].isdigit():
            index += kind + struct.pack("<3I", 16, len(movie), len(contents))
            movie += _chunk(kind, contents)
    header = header[:24] + struct.pack("<I", number + 1) + header[28:]
    whole = (b"AVI " + _chunk(b"LIST", b"hdrl" + _chunk(b"avih", header)
                              + b"".join(_chunk(b"LIST", b"strl" + s) for s in streams))
             + _chunk(b"LIST", movie) + _chunk(b"idx1", index))
    avi.write_bytes(_chunk(b"RIFF", whole))
    return avi


def _avi(path, *video):
    """Three seconds of film and MP3 sound."""
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=64x36:rate=25:duration=3",
                    "-f", "lavfi", "-i", "sine=duration=3", "-map", "0", "-map", "1",
                    "-c:v", *(video or ["mpeg4"]), "-c:a", "libmp3lame", str(path)], check=True)
    return path


def _probe(path, *what):
    return json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", *what, str(path)],
        capture_output=True, text=True, check=True).stdout)


# ── What FFmpeg does ─────────────────────────────────────────────────────────

@needs_ffmpeg
def test_ffmpeg_misreads_the_film_of_one(tmp_path):
    def film(path):
        return [int(p["size"]) for p in _probe(path, "-show_packets", "-select_streams",
                                                "v:0")["packets"]]
    avi = _avi(tmp_path / "Film.avi", "libx264", "-bf", "2")
    before = film(avi)
    after = film(put_inside(avi, SRT))
    assert after[:1] == before[:1] and after != before


@needs_ffmpeg
@pytest.mark.parametrize("text, codec", [(SRT, "subrip"), (SSA, "ass")], ids=["SRT", "SSA"])
def test_ffmpeg_reads_the_subtitle_and_writes_none_back(tmp_path, text, codec):
    avi = put_inside(_avi(tmp_path / "Film.avi"), text)
    assert [s.get("codec_name") for s in _probe(avi, "-show_streams")["streams"]] == [
        "mpeg4", "mp3", codec]

    copy = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(avi), "-map", "0", "-c",
                           "copy", str(tmp_path / "copy.avi")], capture_output=True, text=True)

    assert copy.returncode != 0 and "Could not write header" in copy.stderr
    assert text_subtitle_in_avi("avi", [codec]) is True


# ── What a job does ──────────────────────────────────────────────────────────

def _film(*subtitles, container="avi"):
    tracks = [make_track(stream_index=0, track_type="video", codec="mpeg4"),
              make_track(stream_index=1, track_type="audio", codec="mp3", is_default=True)]
    for codec in subtitles:
        tracks.append(make_track(stream_index=len(tracks), track_type="subtitle", codec=codec))
    return make_file_info(path=f"/media/x/Film.{container}", container=container,
                          video_codec="mpeg4"), tracks


@pytest.mark.parametrize("prefer_mp4", [True, False], ids=["to MP4", "stays AVI"])
@pytest.mark.parametrize("subtitles", [["subrip"], ["ass"], ["xsub", "subrip"]],
                         ids=["SRT", "SSA", "after a DivX one"])
def test_one_is_left_as_it_is(settings, subtitles, prefer_mp4):
    settings.update(prefer_mp4_container=prefer_mp4)

    decision = analyze_file(*_film(*subtitles), settings)

    assert (decision.should_process, decision.actions, decision.reason) == (False, [], LEFT)


def test_so_is_one_whose_text_ffmpeg_does_not_know(settings):
    """No codec is named for it. Counted as English and not kept, it would go
    with a conversion to MP4."""
    settings.update(prefer_mp4_container=True, fix_undefined_language="always_fix",
                    undefined_language_value="eng", keep_subtitle_languages=["jpn"])

    decision = analyze_file(*_film(None), settings)

    assert (decision.should_process, decision.reason) == (False, LEFT)


@pytest.mark.parametrize("container", ["mkv", "wmv"])
def test_any_other_file_with_one_is_still_processed(settings, container):
    settings.update(prefer_mp4_container=True)

    decision = analyze_file(*_film("subrip", container=container), settings)

    assert decision.reason == (f"Convert {container.upper()} → MP4; "
                               "Extract 1 subtitle to external SRT")


def test_one_with_nothing_to_do_gives_its_usual_reason(settings):
    settings.update(prefer_mp4_container=False, extract_text_subtitles_to_srt=False)

    decision = analyze_file(*_film("subrip"), settings)

    assert decision.reason == "File already meets all configured criteria — no changes needed."


@needs_ffmpeg
def test_a_scan_leaves_the_file_and_its_folder_as_they_are(rig):
    from app.core import scanner
    from app.database.models import AppSetting, QueueItem

    film = finished(put_inside(_avi(rig.library / "Film.avi"), SRT))
    before = film.read_bytes()
    with rig.Session() as db:
        db.merge(AppSetting(key="prefer_mp4_container", value="true"))
        db.commit()
        assert scanner.queue_single_file(db, str(film)) is None
        assert [(q.status, q.reason) for q in db.query(QueueItem)] == [("skipped", LEFT)]
    assert film.read_bytes() == before
    assert [p.name for p in rig.library.iterdir()] == ["Film.avi"]
