"""
A film that a Matroska stores the way an AVI does keeps its pictures in order,
or is left as it is.

mkvmerge puts Xvid or DivX from an AVI into a Matroska as V_MS/VFW/FOURCC: in
the order its frames are decoded, with nothing that says when each is shown.
A job took one for any other Matroska and did not ask FFmpeg for the times. The
MP4 had the frames in that order, 50 of 150 going back in time on six seconds
with B-frames, and the job counted as a success. Where the file stayed a
Matroska, whatever FFmpeg wrote failed, as it writes none without the times: a
job, AC3 Forge, and the revert of a job that mkvmerge had written. MPEG-2 and
MPEG-1 from an AVI are stored so as well.

Each command that reads such a film asks for the times now
(ffmpeg.times_to_generate), as a job does for an AVI (test_avi_timestamps.py).
FFmpeg cannot work them out for packed B-frames (test_packed_divx.py), nor for
H.264 or HEVC with any (test_avi_reordered_frames.py). One of those is not
converted, and where there is other work it is left as it is.

The real films are put together by mkvmerge, which stores H.264 so only when it
is told to. A player still shows each of them right: FFmpeg's guess at a
picture without a time is what the tests hold the results to.

Every one of those films had its sound start with its picture. Where it starts
later, a job hid the picture before it: 119 of 1439 with 5 s of silence. They
were in the MP4 all the same, but a revert left them out for good. The first
pictures say no time, so FFmpeg took the start of the sound for the film's and
moved everything back by it, the chapters and an extracted subtitle too, and
those in a film that stayed a Matroska as well. A job now has it take nothing
off (ffmpeg.KEEP_START).

Verified by mutation, 38 applied, 38 killed. Each ran first against the whole
suite as it stood (4720 tests), with the change in place, and 32 survived. The
six it killed already are marked.

  • the times left out of a job: one that
    writes an MP4, one that writes a
    Matroska, one that extracts a subtitle,
    one that does not                       → a job and its revert, by the
                                              films each of them is for
  • asked for after the file (already, in
    test_avi_timestamps.py)                 → the same, and the command
  • left out of an AC3 Forge add, or of its
    undo; Forge not looking                 → Forge and its undo
  • left out of a revert, of its command,
    or of either form of its inputs         → the film mkvmerge wrote, and
                                              the revert's inputs
  • asked for of every Matroska             → no other file is asked
  • of an AVI (already, in
    test_avi_reordered_frames.py)           → the same
  • of packed B-frames                      → left as it was
  • H.264 and HEVC, or VC-1, among the
    video FFmpeg can time; MPEG-2 or MPEG-1
    not among it                            → only video FFmpeg can time, and
                                              all but VC-1 by a film
  • any video track counted as the film, or
    the first track of any kind; its codec's
    name not known when a zero ends it      → how it is stored, a case each
  • any codec but MPEG-4's own taken for it
    (already, by 31 tests)                  → the same
  • tracks listed after the film not found  → the SeekHead
  • a file that cannot be read raising
    (already, by the many tests that scan a
    file of a few made-up bytes), or its
    exception logged                        → says so
  • one FFmpeg cannot time converted        → read as an AVI, left as it was
  • any Matroska read as an AVI (already, in
    test_packed_divx.py and
    test_avi_reordered_frames.py)           → read as an AVI
  • a track after the film looked at        → a codec FFmpeg can time
  • a job for one that has other work       → nor is anything else done
  • a subtitle asked about, or a language   → nothing is asked, a case each,
                                              the second one added when its
                                              mutant survived the rest
  • an AVI and a WMV left alone as well
    (already, in the same two)              → by none here
  • the reason naming an AVI, the wrong kind
    of video, or ffprobe's codec            → not converted, nor is anything
                                              else done
  • AC3 Forge taking one, or refusing a WMV → left as it was, only a Matroska

The older mutants whose code this changed ran again, 21 applied, 21 killed: the
reader of a Matroska's header (test_ordered_chapters.py), which files are read
and the reasons given (test_packed_divx.py, test_avi_reordered_frames.py), and
the command (test_avi_timestamps.py).

For the sound that starts late, 8 applied, 8 killed, against the suite as it
stood then (4821 tests), with the command it pins for a job left out. It caught
the four marked.

  • the option left out, or turned off      → no picture goes with the silence,
                                              and the command
  • every job given it                      → the command
  • an AVI's job given it (already, in
    test_avi_timestamps.py)                 → the same, and an AVI is moved
  • put after the file, or given without
    the times (both already)                → a job and its revert, and most
  • AC3 Forge and its undo given it
    (already)                               → the command
  • a revert given it                       → the revert's inputs
"""
import asyncio
import json
import shutil
import subprocess

import pytest

from app.core import ffmpeg, scanner
from app.core import mkvtoolnix as mkv
from app.core.decision import Action, ProcessingDecision, analyze_file
from app.core.ffmpeg import _input_args, build_ffmpeg_command, times_to_generate
from app.core.forge import build_add_ac3_command, build_undo_command
from app.core.probe import probe_file
from conftest import make_file_info, make_track
from tests import test_forge_matroska_metadata as _fm
from tests import test_ordered_chapters as _oc
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_packed_divx import needs_libxvid
from tests.test_quicktime_files import _WS, _run_job

# That file's fixture: a file-backed database every session points at,
# scratch folders and an empty library. Bound by assignment: pyflakes reads an
# imported fixture as unused.
rig = _qt.rig

needs_tools = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe", "mkvmerge", "mkvextract", "mkvpropedit")),
    reason="needs FFmpeg and MKVToolNix")

VFW = b"V_MS/VFW/FOURCC"
FRAMES, RATE = 50, 25       # 40 ms each, which a Matroska's milliseconds hold

PACKED = ("FFmpeg cannot copy this file's video at the right times, as its B-frames are packed, "
          "the way some DivX and Xvid encoders stored them")
UNTIMED = ("FFmpeg cannot copy this file's {} video at the right times, as it has B-frames and "
           "the file does not record when each frame is shown")
WHY = {"mpeg4": PACKED, "h264": UNTIMED.format("H.264"), "hevc": UNTIMED.format("HEVC")}
NOTHING_TO_DO = "File already meets all configured criteria — no changes needed."


# ── How the film is stored ───────────────────────────────────────────────────

TRACK, TRACK_TYPE, CODEC_ID = 0xAE, 0x83, 0x86


def _track(kind, codec):
    return _oc._element(TRACK, _oc._element(TRACK_TYPE, bytes([kind])) + _oc._element(CODEC_ID, codec))


def _tracks(*tracks):
    return _oc._element(_oc.TRACKS, b"".join(_track(*t) for t in tracks))


@pytest.mark.parametrize("tracks, stored_so", [
    ([(1, VFW)], True),
    ([(1, VFW + b"\0")], True),
    ([(1, b"V_MPEG4/ISO/ASP")], False),
    ([(2, b"A_AC3"), (1, VFW)], True),
    # The film is the first video track; the second can be a cover.
    ([(1, b"V_MPEG4/ISO/AVC"), (1, VFW)], False),
    ([(1, VFW), (1, b"V_MJPEG")], True),
    ([(2, b"A_MS/ACM")], False),
], ids=["as in an AVI", "its name ended by a zero", "with times", "after a sound track",
        "a second video track", "with a cover after it", "no video"])
def test_the_film_says_how_it_is_stored(tmp_path, tracks, stored_so):
    path = _oc._written(tmp_path, _tracks(*tracks), _oc._element(_oc.CLUSTER))
    assert mkv.stored_as_in_avi(path) is stored_so


def test_tracks_listed_after_the_film_are_found(tmp_path):
    film, size = _oc._element(_oc.CLUSTER), len(_oc._seek_head((_oc.TRACKS, 0)))
    path = _oc._written(tmp_path, _oc._seek_head((_oc.TRACKS, size + len(film))), film,
                        _tracks((1, VFW)))
    assert mkv.stored_as_in_avi(path) is True


@pytest.mark.parametrize("content", [None, b"not a Matroska file"], ids=["no file", "something else"])
def test_a_file_that_cannot_be_read_says_so(tmp_path, caplog, content):
    path = tmp_path / "Film.mkv"
    if content is not None:
        path.write_bytes(content)

    assert mkv.stored_as_in_avi(str(path)) is None

    [record] = caplog.records
    assert str(path) in record.getMessage()
    assert not any(isinstance(arg, BaseException) for arg in record.args)


# ── Which films are looked at ────────────────────────────────────────────────

@pytest.fixture
def asked(monkeypatch):
    """What each reader of a film's B-frames is asked about, and whether its
    Matroska is one of these."""
    seen = []
    monkeypatch.setattr(scanner, "stored_as_in_avi", lambda path: "as an avi" in path)
    monkeypatch.setattr(scanner, "is_packed_divx", lambda path, _: seen.append("packed") or True)
    monkeypatch.setattr(scanner, "has_reordered_frames", lambda path, _: seen.append("any") or True)

    def ask(path, *codecs):
        seen.clear()
        return scanner.untimed_bframes_for(path, "mkv", [
            {"track_type": "video", "codec": codec} for codec in codecs]
            + [{"track_type": "audio", "codec": "ac3"}]), list(seen)

    return ask


@pytest.mark.parametrize("codec, reader", [("mpeg4", "packed"), ("h264", "any"), ("hevc", "any")])
def test_it_is_read_as_an_avi_would_be(asked, codec, reader):
    assert asked("/x/as an avi.mkv", codec) == (True, [reader])
    # Any other Matroska says when each frame is shown, whatever its video.
    assert asked("/x/film.mkv", codec) == (None, [])


def test_a_codec_ffmpeg_can_time_is_not_read(asked):
    assert asked("/x/as an avi.mkv", "mpeg2video") == (None, [])
    # Only the film is looked at, not a track after it.
    assert asked("/x/as an avi.mkv", "mpeg2video", "h264") == (None, [])


# ── The decision ─────────────────────────────────────────────────────────────

def _decide(settings, codec, *others, held=True, **changes):
    settings.update({"prefer_mp4_container": True, "keep_audio_languages": ["eng"],
                     "keep_default_audio": False, **changes})
    tracks = [make_track(stream_index=0, track_type="video", codec=codec)]
    for kind, track_codec, language in others:
        tracks.append(make_track(stream_index=len(tracks), track_type=kind, codec=track_codec,
                                 language=language))
    return analyze_file(make_file_info(path="/media/x/Film.mkv", container="mkv", video_codec=codec),
                        tracks, settings, has_untimed_bframes=held)


STAYS = {"mpeg4": "Its video stores B-frames packed, the way some DivX and Xvid encoders did, which "
                  "cannot be converted to MP4 correctly, so it stays MKV.",
         "h264": "Its H.264 video has B-frames, and this MKV does not record when each frame is "
                 "shown, so it cannot be converted to MP4 correctly and stays MKV."}


@pytest.mark.parametrize("codec", ["mpeg4", "h264"])
def test_one_ffmpeg_cannot_time_is_not_converted(settings, codec):
    sound = ("audio", "ac3", "eng")

    assert _decide(settings, codec, sound, held=False).target_container == "mp4"
    decision = _decide(settings, codec, sound)

    assert (decision.should_process, decision.actions, decision.reason) == (False, [], STAYS[codec])
    assert decision.mp4_blocked_beyond_subtitles is True
    assert _decide(settings, codec, sound, prefer_mp4_container=False).reason == NOTHING_TO_DO


@pytest.mark.parametrize("codec", ["mpeg4", "h264", "hevc"])
@pytest.mark.parametrize("prefer_mp4", [True, False])
def test_nor_is_anything_else_done_to_it(settings, codec, prefer_mp4):
    sound = [("audio", "ac3", "eng"), ("audio", "ac3", "ger")]

    decision = _decide(settings, codec, *sound, prefer_mp4_container=prefer_mp4)

    assert (decision.should_process, decision.actions, decision.reason) == (
        False, [], WHY[codec] + ", so this one is left as it is.")
    assert decision.mp4_blocked_beyond_subtitles is True
    other = _decide(settings, codec, *sound, held=False, prefer_mp4_container=prefer_mp4)
    assert [a.stream_index for a in other.actions if a.action_type == "drop_track"] == [2]


@pytest.mark.parametrize("others, changes, reason", [
    ([("audio", "ac3", "eng"), ("subtitle", "hdmv_pgs_subtitle", "eng"), ("subtitle", "subrip", "eng")],
     {"extract_text_subtitles_to_srt": True, "image_subtitle_handling": "always_ask",
      "keep_subtitle_languages": ["eng"]}, PACKED + ", so this one is left as it is."),
    ([("audio", "ac3", "und"), ("audio", "ac3", "ger")], {"fix_undefined_language_audio": "always_ask"},
     PACKED + ", so this one is left as it is."),
    ([("audio", "ac3", "und")], {"fix_undefined_language_audio": "always_ask"}, STAYS["mpeg4"]),
], ids=["a picture subtitle", "a track with no language", "that and nothing to do"])
def test_nothing_is_asked_about_one_that_is_left(settings, others, changes, reason):
    """No answer could change anything."""
    asks = _decide(settings, "mpeg4", *others, held=False, **changes)
    assert asks.is_manual_review or asks.undefined_audio_flags, "the settings ask nothing"

    decision = _decide(settings, "mpeg4", *others, **changes)

    assert (decision.is_manual_review, decision.undefined_audio_flags,
            decision.audio_language_mismatch, decision.subtitle_language_mismatches) == (
        False, [], None, [])
    assert (decision.should_process, decision.reason) == (False, reason)


# ── The commands ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("codec, asks", [
    ("mpeg4", True), ("mpeg2video", True), ("mpeg1video", True),
    ("h264", False), ("hevc", False), ("vc1", False)])
def test_only_video_ffmpeg_can_time_is_asked_when_it_is_shown(tmp_path, monkeypatch, codec, asks):
    """H.264 and HEVC would come out a frame late. A Blu-ray's VC-1 is stored
    so as well, and FFmpeg writes it back as it was."""
    monkeypatch.setattr(ffmpeg, "is_packed_divx", lambda *_: False)
    path = _oc._written(tmp_path, _tracks((2, b"A_AC3"), (1, VFW)), _oc._element(_oc.CLUSTER))
    probe = {"format": {"format_name": "matroska,webm"},
             "streams": [{"codec_type": "audio", "codec_name": "ac3"},
                         {"codec_type": "video", "codec_name": codec}]}

    assert times_to_generate(path, probe) is asks


ASKED = ["-fflags", "+genpts"]
KEPT = ["-seek_timestamp", "1"]


def _job(source="mkv", **kwargs):
    decision = ProcessingDecision(should_process=True, reason="", target_container="mkv",
                                  source_container=source,
                                  actions=[Action(action_type="drop_track", description="",
                                                  stream_index=1)])
    return build_ffmpeg_command("in.mkv", "out", decision, [
        {"stream_index": 0, "track_type": "video", "codec": "mpeg4", "language": "und"},
        {"stream_index": 1, "track_type": "audio", "codec": "ac3", "language": "ger"}], **kwargs)


@pytest.mark.parametrize("command, more", [
    (_job, KEPT),
    (lambda **kw: build_add_ac3_command("in.mkv", "out", 1, 1, "mkv", **kw), []),
    (lambda **kw: build_undo_command("in.mkv", "out", 1, "mkv", **kw), []),
], ids=["a job", "AC3 Forge", "its undo"])
def test_the_times_are_asked_for_ahead_of_the_file(command, more):
    asks = command(generate_times=True)
    assert asks[1:asks.index("-i") + 2] == [*ASKED, *more, "-i", "in.mkv"]
    assert not {"-fflags", "-seek_timestamp"} & set(command())


def test_an_avi_is_moved_as_it_was():
    """Its first pictures have a time, that of their place in it."""
    asks = _job("avi")
    assert asks[1:asks.index("-i")] == ASKED


@pytest.mark.parametrize("start, before", [(None, []), (0.5, ["-copyts"])],
                         ids=["with no start time", "with one"])
def test_a_revert_asks_of_the_processed_file_alone(start, before):
    """The sidecar holds no video, and a second opening of either reads none."""
    paths = ["film.mkv", "sidecar"]

    args = _input_args(paths, {0: 2}, start, None, True)

    assert args[:len(before) + 2] == before + ASKED
    assert args.count("+genpts") == 1 and args.count("-i") == 3
    assert KEPT[0] not in args
    assert args[args.index("+genpts"):].index("-i") < args[args.index("+genpts"):].index("film.mkv")
    assert "+genpts" not in _input_args(paths, {0: 2}, start)


# ── Real films ───────────────────────────────────────────────────────────────

VIDEO = {
    "xvid":   ["mpeg4", "-bf", "2", "-vtag", "XVID"],
    "packed": ["libxvid", "-bf", "2"],
    "mpeg2":  ["mpeg2video", "-bf", "2"],
    "mpeg1":  ["mpeg1video", "-bf", "2"],
    "h264":   ["libx264", "-x264-params", "bframes=2:b-adapt=0"],
    "flat":   ["libx264", "-x264-params", "bframes=0"],
}
# mkvmerge gives H.264 its times unless told not to.
AS_IN_AVI = {"h264": ["--engage", "allow_avc_in_vfw_mode"], "flat": ["--engage", "allow_avc_in_vfw_mode"]}


def _run(*cmd):
    subprocess.run([str(part) for part in cmd], check=True, capture_output=True)


def _film(rig, tmp_path, kind, *sound, subtitle=False, silence=0, opening=0):
    """Two seconds of video in an AVI, put into a Matroska by mkvmerge with a
    sound track for each (codec, channels, language), and an English subtitle
    if asked for, which comes with a chapter at each second. The sound starts
    `silence` ms after the picture, and all of it `opening` ms into the file."""
    avi, film = tmp_path / "film.avi", rig.library / "Film.mkv"
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi",
         "-i", f"testsrc=size=64x48:rate={RATE}:duration={FRAMES / RATE}",
         "-pix_fmt", "yuv420p", "-c:v", *VIDEO[kind], "-q:v", "5", avi)
    parts = []
    for n, (codec, channels, language) in enumerate(sound):
        _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
             f"sine=frequency={440 + 110 * n}:duration={FRAMES / RATE}", "-c:a", codec, "-strict", "-2",
             "-ac", channels, tmp_path / f"{n}.mka")
        parts += ["--language", f"0:{language}", "--sync", f"0:{opening + silence}",
                  tmp_path / f"{n}.mka"]
    if subtitle:
        (tmp_path / "eng.srt").write_text("1\n00:00:00,500 --> 00:00:01,000\nHello\n")
        (tmp_path / "chapters.txt").write_text("".join(
            f"CHAPTER0{n + 1}=00:00:0{n}.000\nCHAPTER0{n + 1}NAME=Part {n}\n" for n in range(2)))
        parts += ["--language", "0:eng", tmp_path / "eng.srt",
                  "--chapters", tmp_path / "chapters.txt"]
    _run("mkvmerge", "-q", *AS_IN_AVI.get(kind, []), "-o", film, "--sync", f"0:{opening}", avi, *parts)
    assert mkv.stored_as_in_avi(str(film)) is True, "fixture"
    return finished(film)


def _shown(path):
    """When each picture is shown, in milliseconds, in the order the decoder
    gives them, which is the order to see them in. By its own time where every
    picture has one. A film stored as in an AVI has pictures without, and
    FFmpeg guesses, as a player does: all but the last of one with B-frames.
    It guesses for a film with wrong times too, which hides them."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "frame=pts_time,best_effort_timestamp_time", "-print_format", "json",
                          str(path)], capture_output=True, text=True, check=True).stdout
    frames = json.loads(out)["frames"]
    kind = "pts_time" if all("pts_time" in f for f in frames) else "best_effort_timestamp_time"
    return [round(float(f[kind]) * 1000) if kind in f else None for f in frames]


def _streams(path, *which):
    """The hash of each stream's packets."""
    maps = [arg for stream in which or ("v:0", "a") for arg in ("-map", f"0:{stream}")]
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), *maps, "-c", "copy",
                          "-f", "streamhash", "-"], capture_output=True, text=True, check=True).stdout
    return [line.split("=")[1] for line in out.split()]


def _settings(rig, **values):
    from app.database.models import AppSetting
    with rig.Session() as db:
        for key, value in values.items():
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()


ENGLISH, GERMAN = ("ac3", 2, "eng"), ("ac3", 2, "ger")
BRITISH_DTS = ("dca", 2, "en-GB")       # a region, which mkvmerge keeps


@needs_tools
@pytest.mark.parametrize("kind, sound, subtitle, left, stored_so", [
    ("xvid", [ENGLISH], False, "Film.mp4", None),
    ("xvid", [ENGLISH], True, "Film.mp4", None),
    ("mpeg2", [ENGLISH], False, "Film.mp4", None),
    ("mpeg1", [ENGLISH, GERMAN], False, "Film.mkv", False),
    ("flat", [ENGLISH], False, "Film.mp4", None),
    ("xvid", [("dca", 2, "eng"), GERMAN], False, "Film.mkv", False),
    ("xvid", [BRITISH_DTS, GERMAN], False, "Film.mkv", True),
], ids=["to MP4", "with its subtitle extracted", "MPEG-2 to MP4", "MPEG-1 kept an MKV",
        "H.264 without B-frames", "kept an MKV", "by mkvmerge"])
def test_a_job_and_its_revert_show_each_picture_in_its_turn(
        rig, tmp_path, kind, sound, subtitle, left, stored_so):
    """At the time a player gives it in the original. The picture and the
    sound are the same to the byte, but for H.264, which an MP4 or a Matroska
    of its own stores without start codes."""
    from app.core.revert_restore import restore_revert_point
    from app.database.models import RevertPoint

    _settings(rig, prefer_mp4_container=True, extract_text_subtitles_to_srt=True,
              keep_subtitle_languages=["eng"])
    film = _film(rig, tmp_path, kind, *sound, subtitle=subtitle)
    plays, streams = _shown(film), _streams(film)
    last = [] if kind == "flat" else [plays.pop()]
    assert last in ([], [None]) and None not in plays, "fixture"
    timed = [*plays, *(FRAMES * 40 for _ in last)]
    assert len(timed) == FRAMES and timed == sorted(set(timed)), "fixture"

    assert ("extract_subtitle" in _run_job(rig, film)) is subtitle

    beside = ["Film.en.srt"] if subtitle else []
    assert sorted(p.name for p in rig.library.iterdir()) == [*beside, left]
    result = rig.library / left
    assert _shown(result) == ([*plays, *last] if stored_so else timed)
    if stored_so is not None:
        assert mkv.stored_as_in_avi(str(result)) is stored_so, "another writer than was meant"
    if kind != "flat":
        assert _streams(result) == streams[:2]

    with rig.Session() as db:
        point_id = db.query(RevertPoint).one().id
    outcome = asyncio.run(restore_revert_point(point_id))
    assert outcome.success, outcome.error

    assert [p.name for p in rig.library.iterdir()] == ["Film.mkv"]
    assert _shown(film) == timed
    if kind != "flat":
        assert _streams(film) == streams


def _sound_starts(path):
    """In milliseconds, by its first packet."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                          "packet=pts_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return round(float(out.split()[0].strip(",")) * 1000)


@needs_tools
@pytest.mark.parametrize("prefer_mp4", [True, False], ids=["to MP4", "kept an MKV"])
@pytest.mark.parametrize("kind, silence, opening", [
    ("xvid", 400, 0), ("mpeg2", 400, 0), ("xvid", 0, 400), ("xvid", 400, 400), ("xvid", -200, 400),
], ids=["sound late", "MPEG-2, sound late", "all of it late", "both", "sound first"])
def test_no_picture_goes_with_the_silence_before_the_sound(
        rig, tmp_path, kind, silence, opening, prefer_mp4):
    """Everything stays where the original has it. A revert can move a film up
    to its start, as it does any that starts late, picture and sound alike."""
    from app.core.revert_restore import restore_revert_point
    from app.database.models import RevertPoint

    _settings(rig, prefer_mp4_container=prefer_mp4, extract_text_subtitles_to_srt=True,
              keep_subtitle_languages=["eng"])
    film = _film(rig, tmp_path, kind, ENGLISH, GERMAN, subtitle=True, silence=silence, opening=opening)
    timed = [*_shown(film)[:-1], opening + FRAMES * 40]
    assert timed == [opening + 40 * (n + 1) for n in range(FRAMES)], "fixture"
    starts = _sound_starts(film)
    assert 0 <= opening + silence - starts < 10, "fixture"      # AC3 starts 5 ms early

    _run_job(rig, film)

    result = rig.library / ("Film.mp4" if prefer_mp4 else "Film.mkv")
    assert _shown(result) == timed
    assert abs(_sound_starts(result) - starts) <= 1         # an MP4's own clock
    assert "00:00:00,500 --> 00:00:01,000" in (rig.library / "Film.en.srt").read_text()
    assert [float(c["start_time"]) for c in probe_file(str(result))["chapters"]] == [0, 1]

    with rig.Session() as db:
        point_id = db.query(RevertPoint).one().id
    outcome = asyncio.run(restore_revert_point(point_id))
    assert outcome.success, outcome.error
    moved = timed[0] - _shown(film)[0]
    assert [time + moved for time in _shown(film)] == timed
    assert abs(_sound_starts(film) + moved - starts) <= 1


@needs_tools
def test_a_subtitle_is_in_time_where_mkvmerge_writes_the_film(rig, tmp_path):
    """FFmpeg reads the subtitle out of it by itself, and leaves the times where
    they are, as mkvmerge does. A film of any kind that starts later than 0 is
    test_mkvmerge_jobs.py's."""
    _settings(rig, prefer_mp4_container=True, extract_text_subtitles_to_srt=True,
              keep_subtitle_languages=["eng"])
    film = _film(rig, tmp_path, "xvid", BRITISH_DTS, GERMAN, subtitle=True, silence=400)
    timed, starts = _shown(film)[:-1], _sound_starts(film)

    _run_job(rig, film)

    assert mkv.stored_as_in_avi(str(film)), "another writer than was meant"
    assert (_shown(film)[:-1], _sound_starts(film)) == (timed, starts)
    assert "00:00:00,500 --> 00:00:01,000" in (rig.library / "Film.en.srt").read_text()


@needs_tools
def test_forge_and_its_undo_show_each_picture_in_its_turn(rig, tmp_path):
    """The undo as well where MKVToolNix has put the video in again from the
    AVI since: what Forge writes says when each frame is shown."""
    from app.database.models import Ac3ForgeJob

    film = _film(rig, tmp_path, "xvid", ("aac", 6, "eng"))
    timed, streams = [*_shown(film)[:-1], FRAMES * 40], _streams(film)

    assert _fm._forge(rig, film, undo=False) == ("success", None)
    assert _shown(film) == timed
    assert _streams(film)[:2] == streams

    again = tmp_path / "again.mkv"
    _run("mkvmerge", "-q", "-o", again, tmp_path / "film.avi", "-D", film)
    assert mkv.stored_as_in_avi(str(again)) is True and len(_fm._marked(again)) == 1, "fixture"
    finished(again).replace(film)
    with rig.Session() as db:
        job_id = db.query(Ac3ForgeJob).one().id
    _qt._undo(rig, job_id)

    assert _shown(film) == timed
    assert _streams(film) == streams


@needs_tools
@pytest.mark.parametrize("kind", [pytest.param("packed", marks=needs_libxvid), "h264"])
def test_one_ffmpeg_cannot_time_is_left_as_it_was(rig, tmp_path, kind):
    """By a scan, by the worker, which decides a job queued by an earlier
    version again, and by AC3 Forge."""
    from app.database.models import MediaFile, QueueItem

    film = _film(rig, tmp_path, kind, ENGLISH, GERMAN)
    before = film.read_bytes()
    # A player still shows it as it should be seen.
    plays = [time for time in _shown(film) if time is not None]
    assert plays == sorted(plays)
    why = WHY["mpeg4" if kind == "packed" else kind]

    with rig.Session() as db:
        assert scanner.queue_single_file(db, str(film)) is None
        item = db.query(QueueItem).one()
        assert (item.status, item.reason) == ("skipped", why + ", so this one is left as it is.")
        item.status = "pending"
        db.commit()

    async def go():
        job_id = rig.worker._claim_next()
        await rig.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
    asyncio.run(go())

    with rig.Session() as db:
        with pytest.raises(ValueError) as refused:
            rig.forge.queue_forge_job(db, db.query(MediaFile).one().id)
    assert str(refused.value) == why + ", so AC3 Forge leaves this file as it is. It was not changed."
    assert times_to_generate(str(film), probe_file(str(film))) is False
    assert [p.name for p in rig.library.iterdir()] == ["Film.mkv"]
    assert film.read_bytes() == before


def test_forge_refuses_only_a_matroska(rig, monkeypatch):
    """A WMV's frames keep the times they have when it is copied."""
    from app.database.models import MediaFile, Track

    monkeypatch.setattr(scanner, "untimed_bframes_for", lambda *_: True)
    refused = {}
    with rig.Session() as db:
        for container in ("mkv", "wmv"):
            film = MediaFile(path=str(rig.library / f"Film.{container}"), filename=f"Film.{container}",
                             directory=str(rig.library), size=1, mtime=1.0, container=container)
            db.add(film)
            db.flush()
            db.add(Track(file_id=film.id, stream_index=0, track_type="video", codec="h264"))
            db.flush()
            refused[container] = rig.forge.add_refusal(db, film)

    assert refused == {"mkv": WHY["h264"] + ", so AC3 Forge leaves this file as it is. "
                                            "It was not changed.", "wmv": None}


@needs_tools
def test_no_other_file_is_asked_for_its_times(rig, tmp_path):
    film = _film(rig, tmp_path, "xvid", ENGLISH)
    times_of_its_own = tmp_path / "own.mkv"
    _run("ffmpeg", "-v", "error", "-fflags", "+genpts", "-i", film, "-c", "copy", times_of_its_own)

    def ask(path):
        return times_to_generate(str(path), probe_file(str(path)))

    assert ask(film) is True
    assert ask(times_of_its_own) is False
    # An AVI is asked by a job alone (ffmpeg.build_ffmpeg_command).
    assert ask(tmp_path / "film.avi") is False
    assert times_to_generate(str(film), None) is False
