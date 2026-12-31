"""
A revert point that stores no tracks.

A job can lose something a revert point can give back without removing a
track: a conversion to another container loses the original's, and with it
a Matroska file's chapter editions, its tags' levels, its tracks' regions
and its title; a retag loses the language the track had. Matroska cannot
hold a file with no tracks, so such a point has no sidecar
(models.RevertPoint.sidecar_path is NULL), and a restore rebuilds the
original from the processed file alone: the original's container, the
manifest's metadata, then the record written back
(mkvtoolnix.write_matroska_record).

Capture makes one when a job removed no track and changed something a
restore puts back (revert_capture.restorable_changes): the container, when
the app can write the original's, or a kept track's language, title, flags
or place. Faststart alone does not count, and a FLV, which the app cannot
write, gets nothing however its tracks changed, nor when it loses one
(revert_restore.unwritable_reason): one was made then, and no revert could
use it, nor give back what any later job on the file did. The jobs here are FFmpeg
commands shaped as the app's are (KEEP_STREAM_FLAGS, so FFmpeg does not
mark a track default by itself), with capture and the record in the same
window, as _run_job in test_revert_multiple_jobs does. The schema half is
tested in test_schema_migration.py.

A job that loses attachments alone, the font of a Matroska made an MP4,
loses something a point holds and gets one too, with a sidecar: the font
behind a placeholder track of silence, as Matroska holds no file without a
track (ffmpeg.sidecar_placeholder). Those tests are here, as the same jobs
removed no track.

Verified by mutation in four rounds, 34 applied, 34 killed, each against
the test files that reach revert code (this one, test_schema_migration.py
and the rest found by grep).

When points without a sidecar were first allowed, before capture made
one, 10 of 10. Two were first run against the whole suite with the code
changed and no test written: the migration skipped and restore_layout's
guard removed. Each failed only test_the_documented_test_counts_are_current,
which fails without any mutant while this file is new and uncounted, so
both survived, as every mutant then must: nothing made a point without a
sidecar. Killed:

  - the migration skipped                    -> test_schema_migration
  - a point with no sidecar refused as
    missing its stored tracks                -> the round trips
  - the Unmatched list calling its stored
    tracks missing                           -> the detached test
  - the restore passing a sidecar input
    that does not exist                      -> the command test, a round trip
  - the restore reading first packet times
    from a sidecar that does not exist       -> the round trips
  - a later job's capture reading a sidecar
    that does not exist                      -> the first-sidecar test
  - restore_layout's guard removed           -> the refusal tests
  - capture taking an extended point for a
    first job                                -> the refusal-to-guess test
  - startup recovery finding another file's
    point by its NULL sidecar                -> the recovery test
  - a failed record logging a sidecar kept
    or discarded                             -> the failed-record test

An eleventh then, delete_sidecar's guard against no path removed, was
already killed by test_recycle_bin.py's test_none_path_is_not_an_error, and
is left to it.

When capture came to make them, 11 of 11, every one surviving the same
files as they stood before this round's tests (the eleventh, written after
the others, the same files with its own test deselected). Killed:

  - the container not counted                -> the conversions
  - a container the app cannot write counted -> the FLV test
  - none and "und" not the same language     -> the AVI test, and the
                                                Matroska conversion's
                                                reasons
  - a language, a title, the flags or the
    order not compared (one mutant each)     -> the track-change test
                                                with that change
  - no point made for a first job            -> every test that makes one
  - none kept current for a later job        -> the later-job and Forge tests
  - the first job's manifest left without
    where each track went                    -> every test that reverts one
  - an extension's left where they were      -> the moved-tracks test

When a loss of attachments alone came to be kept behind a placeholder
track, three of five were this file's and test_revert_capture.py's to kill,
surviving first (recorded in full there): no placeholder, the placeholder
put last, and the placeholder taken from the original file, killed by both
font round trips here (the last also by the command test). A placeholder in
every sidecar, already killed by test_revert_capture, is killed here too by
the later-job font test.

When a FLV that loses a track came to get no point, 8 of 8. Three were
killed before these tests: a conversion that loses none refused as well, by
the FLV test already here; a point that does not say what its original was
called unwritable, by test_revert_capture and test_revert_routes; and the
answer reversed, by every test that makes a point. Four of the others
passed the whole suite as it stood (4232 tests), and the fifth, an old
point still built on, is part of one of them: nothing called unwritable.
Killed:

  - nothing called unwritable                -> all six tests of it
  - capture not told                         -> the no-point and the
                                                refused tests
  - an old point still built on, or taken
    for none at all (one mutant each)        -> the replaced test
  - the list and the revert not told         -> the refused-with-the-reason
                                                test

Those five were killed again, on an FLV and an AVI alike, when an AVI with a
text subtitle inside came to be treated the same, and once more, with an MP4
beside them, when one that lost a track FFmpeg cannot write into an MP4 did.
What each added is recorded in test_avi_text_subtitle.py and
test_mp4_unwritable_tracks.py.
"""
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tests import test_revert_matroska_record as _rec
from tests import test_revert_multiple_jobs as _rm
from tests import test_revert_restore as _rr
from tests.test_avi_text_subtitle import SRT, put_inside
from tests.test_revert_timing import _MAKE_PGS


needs_tools = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("mkvmerge") is None,
    reason="ffmpeg and MKVToolNix needed",
)

# What every job here passes FFmpeg, as the app does (ffmpeg.KEEP_STREAM_FLAGS).
_KEEP_FLAGS = ["-disposition:0", "+0"]


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """English (en-GB) and German (de-AT) audio, German the default, the
    video default too, so an MP4 changes none of the flags; two chapter
    editions, nested chapters, one named in two languages; tags at the
    collection, film and chapter levels; a title."""
    rig = _rm._library(tmp_path, monkeypatch, audio=[(440, "eng"), (880, "ger")])
    _rec._remake(rig, "--title", "A Film", "--default-track-flag", "0:1",
                 "--default-track-flag", "1:0", "--default-track-flag", "2:1")
    return rig


@pytest.fixture
def plain(tmp_path, monkeypatch):
    """English and untagged audio and an English subtitle, none default."""
    return _rm._library(tmp_path, monkeypatch, audio=[(440, "eng"), (880, None)],
                        subtitles=[("hello", "eng")])


def _flags(path):
    """Each track's kind, title and flags, leaving out an MP4's chapter
    track."""
    return [(s["codec_type"], _rm._tag(s, "title"),
             sorted(k for k, v in s["disposition"].items() if v))
            for s in _rm._probe(path)["streams"] if s["codec_type"] != "data"]


def _original(lib):
    """What the round trips compare: what MKVToolNix reads of a Matroska
    file, the streams and their languages, titles and flags, and the
    audio's payload."""
    path = lib["path"]
    lib["original_path"] = path
    return {"record": _rec._read(path) if path.suffix == ".mkv" else None,
            "streams": _rm._summarise(path), "flags": _flags(path),
            "audio": _rm._packets(path, "a")}


def _remade_as(lib, name, *ffmpeg_args):
    """The library's file rewritten by FFmpeg as `name`, which replaces it."""
    source, made = lib["path"], lib["path"].with_name(name)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0",
                    *ffmpeg_args, str(made)], check=True)
    os.remove(source)
    _moved(lib, made)


def _moved(lib, path):
    media = lib["media"]
    stat = path.stat()
    media.path, media.filename, media.directory = str(path), path.name, str(path.parent)
    media.size, media.mtime = stat.st_size, stat.st_mtime
    lib["db"].commit()
    lib["path"] = path


def _job(lib, ffmpeg_args, *, job_id, fmt, suffix, removed=frozenset(), forge=False,
         require=True):
    """
    A job, or an AC3 Forge run, on the library's file: FFmpeg writes a temp
    output, capture runs while both files exist (Require a Revert Point on,
    so a point that could not be made would fail it), then the output takes
    the file's place, under `suffix`, and the point is recorded. Returns
    what capture returned.
    """
    from app.core.revert_capture import capture
    from app.core.worker import _record_revert_point

    source = lib["path"]
    produced = lib["tmp"] / f"job{job_id}.remuxarr_tmp"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), *ffmpeg_args,
                    "-f", fmt, str(produced)], check=True)
    captured, error = asyncio.run(capture(
        input_path=str(source), produced_path=str(produced),
        file_id=lib["media"].id, job_id=job_id, forge=forge,
        removed=None if forge else removed,
        app_cfg={"revert_enabled": True, "revert_require_point": require}))
    assert error is None, error
    final = source.with_suffix(suffix)
    os.replace(produced, final)
    if final != source:
        os.remove(source)
    _moved(lib, final)
    if captured:
        _record_revert_point(lib["media"].id, captured, str(final), [])
    return captured


def _convert(lib, *, job_id=1):
    """A conversion to MP4 that drops nothing."""
    return _job(lib, ["-map", "0", "-c", "copy", *_KEEP_FLAGS], job_id=job_id,
                fmt="mp4", suffix=".mp4")


def _assert_restored(lib, outcome, original):
    from app.database.models import RevertPoint

    assert outcome.success, outcome.error
    restored = lib["original_path"]
    assert outcome.restored_path == str(restored)
    assert lib["path"] == restored or not lib["path"].exists(), (
        "the converted file was left beside the restored original")
    if original["record"] is not None:
        assert _rec._read(restored) == original["record"]
    assert _rm._summarise(restored) == original["streams"]
    assert _flags(restored) == original["flags"]
    assert _rm._packets(restored, "a") == original["audio"], (
        "the audio came back with the right tags on the wrong content")
    lib["db"].expire_all()
    assert lib["db"].query(RevertPoint).count() == 0, "the spent point was kept"


def _given_back(caplog):
    """What capture's log says a point that stores no tracks gives back."""
    lines = [r.getMessage() for r in caplog.records
             if "with no tracks stored, giving back " in r.getMessage()]
    assert len(lines) == 1, lines
    return lines[0].split("giving back ", 1)[1]


# ── Conversions ──────────────────────────────────────────────────────────────

@needs_tools
def test_a_conversion_dropping_nothing_gets_a_point_that_gives_everything_back(rig, caplog):
    """The MP4 holds every track and loses the rest; the point stores no
    tracks, and the revert gives back the Matroska file with its chapters
    and tags as they were, its regions, its title and its flags."""
    original = _original(rig)
    with caplog.at_level(logging.INFO, logger="app.core.revert_capture"):
        captured = _convert(rig)
    assert captured is not None and captured.sidecar_path is None
    # The container is all the reasons name: the MP4 kept every flag, and
    # an English track is English in both.
    assert _given_back(caplog) == "the mkv container"
    # What the scenario rests on, as measured with FFmpeg 8.1.3: the MP4
    # keeps one edition, flattened, one name per chapter, and the film-level
    # TITLE as its title in place of the segment's.
    assert original["record"]["chapters"].count("<EditionEntry>") == 2
    assert original["record"]["languages"][1:] == ["en-GB", "de-AT"]
    assert original["record"]["info"]["title"] == "A Film"
    assert _rm._probe(rig["path"])["format"]["tags"]["title"] == "The Film"

    _assert_restored(rig, _rm._revert(rig), original)


@needs_tools
def test_an_avi_converted_to_mp4_comes_back_as_an_avi(plain, caplog):
    """No track has a language in an AVI, and the MP4 calls each "und",
    which is no language too: the container and the flags the MP4 muxer
    gives a lone track of each kind are what come back."""
    _remade_as(plain, "Show.avi", "-map", "-0:s", "-map", "-0:a:1",
               "-c:v", "mpeg4", "-c:a", "libmp3lame")
    original = _original(plain)
    with caplog.at_level(logging.INFO, logger="app.core.revert_capture"):
        captured = _convert(plain)
    assert captured is not None and captured.sidecar_path is None
    given_back = _given_back(caplog)
    assert given_back.startswith("the avi container")
    assert "language" not in given_back

    _assert_restored(plain, _rm._revert(plain), original)


@needs_tools
def test_a_flv_conversion_gets_no_point(plain):
    """The app cannot write a FLV, so there is nothing to give back, though
    the MP4 changes its tracks' flags."""
    from app.database.models import RevertPoint

    _remade_as(plain, "Show.flv", "-map", "-0:s", "-map", "-0:a:1", "-c", "copy")
    assert _convert(plain) is None
    assert plain["db"].query(RevertPoint).count() == 0


# The four originals no revert can write, each losing its last track: the
# subtitle inside an FLV, an AVI or a TS, or an MP4's second audio track. An FLV's
# captions are what an MP4 cannot hold, so a conversion that does not extract
# them drops them. No job starts on an AVI with a text subtitle inside any more
# (test_avi_text_subtitle.py), but an earlier version's did, and the points it
# made are still there. A job still removes a track from an MP4 or a TS that
# FFmpeg cannot write into one (test_mp4_unwritable_tracks.py,
# test_ts_unwritable_tracks.py), here telephone audio and a Blu-ray's subtitle.
# FFmpeg does not fail over that one: the revert reported success without it.

def _flv_with_captions(lib):
    _remade_as(lib, "Show.flv", "-map", "-0:a:1", "-c:v", "copy", "-c:a", "copy",
               "-c:s", "text")


def _avi_with_an_srt(lib):
    _remade_as(lib, "Show.avi", "-map", "-0:s", "-map", "-0:a:1", "-c:v", "mpeg4",
               "-c:a", "libmp3lame")
    _moved(lib, put_inside(lib["path"], SRT))


def _mp4_with_telephone_audio(lib):
    _remade_as(lib, "Show.mp4", "-map", "-0:s", "-c:v", "copy", "-c:a:0", "copy",
               "-c:a:1", "pcm_mulaw", "-ar:a:1", "8000", "-ac:a:1", "1",
               "-f", "mov", "-brand", "mp42")


def _m2ts_with_pgs(lib):
    pgs, made = lib["tmp"] / "subs.sup", lib["path"].with_name("Show.m2ts")
    subprocess.run([sys.executable, _MAKE_PGS, str(pgs), "160", "120", "1"], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(lib["path"]), "-i", str(pgs),
                    "-map", "0:v", "-map", "0:a:0", "-map", "1", "-c", "copy", "-c:a", "ac3",
                    "-f", "mpegts", "-mpegts_m2ts_mode", "1", str(made)], check=True)
    os.remove(lib["path"])
    _moved(lib, made)


_UNWRITABLE = {
    "flv": (_flv_with_captions,
            "Remuxarr cannot write FLV files, so the original cannot be put back."),
    "avi": (_avi_with_an_srt,
            "FFmpeg cannot write a text subtitle into an AVI, so the original cannot be put back."),
    "mp4": (_mp4_with_telephone_audio,
            "FFmpeg cannot write pcm_mulaw audio into an MP4, so the original cannot be put back."),
    "ts": (_m2ts_with_pgs,
           "FFmpeg cannot write PGS subtitles into a TS, so the original cannot be put back."),
}


@pytest.fixture(params=_UNWRITABLE)
def unwritable(request, plain):
    """The library's file as one of them: video, English audio, and the track
    the job drops. Also its container and why it cannot be put back."""
    make, why = _UNWRITABLE[request.param]
    make(plain)
    assert [s["codec_type"] for s in _rm._probe(plain["path"])["streams"]] == [
        "video", "audio", "audio" if request.param == "mp4" else "subtitle"]
    return SimpleNamespace(lib=plain, container=request.param, why=why)


_DROPPING_THE_LAST = dict(
    ffmpeg_args=["-map", "0:0", "-map", "0:1", "-c", "copy", *_KEEP_FLAGS],
    fmt="mp4", suffix=".mp4", removed=frozenset({2}))


def _relabel(lib, *, job_id=2):
    """A later job on the MP4: its audio becomes French."""
    return _job(lib, ["-map", "0", "-c", "copy", "-metadata:s:a:0", "language=fre", *_KEEP_FLAGS],
                job_id=job_id, fmt="mp4", suffix=".mp4")


def _points(lib):
    from app.database.models import RevertPoint

    lib["db"].expire_all()
    return lib["db"].query(RevertPoint).all()


def _a_point_from_before(unwritable, monkeypatch):
    """The point a version that did not ask made for such a conversion."""
    from app.core import revert_capture

    lib = unwritable.lib
    with monkeypatch.context() as patch:
        patch.setattr(revert_capture, "unwritable_reason", lambda *_: None)
        captured = _job(lib, **_DROPPING_THE_LAST, job_id=1)
    (point,) = _points(lib)
    assert (point.original_container, point.sidecar_path) == (
        unwritable.container, captured.sidecar_path)
    assert os.path.exists(point.sidecar_path)
    return point


@needs_tools
def test_one_no_revert_can_write_gets_no_point_for_a_lost_track(unwritable, caplog):
    """One was made, and no revert could use it. The log says why there is
    none, and nothing is stored."""
    lib = unwritable.lib
    film = lib["path"]
    with caplog.at_level(logging.WARNING, logger="app.core.revert_capture"):
        assert _job(lib, **_DROPPING_THE_LAST, job_id=1, require=False) is None
    assert [r.getMessage() for r in caplog.records] == [
        f"Job 1: proceeding without a revert point for {film} — {unwritable.why}"]
    assert _points(lib) == []
    assert os.listdir(lib["recycle"]) == []


@needs_tools
def test_and_is_refused_where_a_revert_point_is_required(unwritable):
    """The user asked for no job that cannot be reverted. An FLV that loses no
    track is still converted: test_a_flv_conversion_gets_no_point, where a
    point is required too."""
    from app.core.revert_capture import capture

    lib = unwritable.lib
    produced = lib["tmp"] / "refused.remuxarr_tmp"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(lib["path"]),
                    *_DROPPING_THE_LAST["ffmpeg_args"], "-f", "mp4", str(produced)], check=True)
    captured, error = asyncio.run(capture(
        input_path=str(lib["path"]), produced_path=str(produced),
        file_id=lib["media"].id, job_id=1, removed=_DROPPING_THE_LAST["removed"],
        app_cfg={"revert_enabled": True, "revert_require_point": True}))
    assert captured is None
    assert error == (f"No revert point could be recorded: {unwritable.why} "
                     f"(Fail Jobs That Cannot Be Reverted is on)")
    assert os.listdir(lib["recycle"]) == []


@needs_tools
def test_a_later_job_on_what_it_became_can_be_reverted(unwritable):
    """It was not: it extended the original's point, which nothing could
    use."""
    lib = unwritable.lib
    _job(lib, **_DROPPING_THE_LAST, job_id=1, require=False)
    original = _original(lib)

    assert _relabel(lib) is not None
    assert _rm._summarise(lib["path"]) != original["streams"]
    _assert_restored(lib, _rm._revert(lib), original)


@needs_tools
def test_its_point_from_before_is_refused_with_the_reason(unwritable, monkeypatch):
    """By the list and by the revert, which leaves everything as it is."""
    from app.core.revert_restore import restore_blocked_reason

    lib = unwritable.lib
    point = _a_point_from_before(unwritable, monkeypatch)
    before = lib["path"].read_bytes()

    assert restore_blocked_reason(point, str(lib["path"])) == unwritable.why
    outcome = _rm._revert(lib)
    assert (outcome.success, outcome.error) == (False, unwritable.why)
    assert lib["path"].read_bytes() == before
    assert len(_points(lib)) == 1


@needs_tools
def test_and_replaced_by_the_next_jobs(unwritable, monkeypatch):
    """In the same row, so the file still has one, and its stored tracks go,
    as nothing could put them back."""
    lib = unwritable.lib
    old = _a_point_from_before(unwritable, monkeypatch)
    row, stored = old.id, old.sidecar_path
    original = _original(lib)

    assert _relabel(lib) is not None
    assert [(p.id, p.original_container) for p in _points(lib)] == [(row, "mp4")]
    assert not os.path.exists(stored)
    _assert_restored(lib, _rm._revert(lib), original)


@needs_tools
def test_a_point_whose_record_cannot_be_read_is_still_judged(plain):
    """The list asks this of every point, and one that raised took the whole
    list with it. The revert itself says what is wrong."""
    from app.core.revert_restore import restore_blocked_reason

    _job(plain, **{**_DROPPING_THE_LAST, "removed": frozenset({2, 3})}, job_id=1)
    (point,) = _points(plain)
    point.manifest = "{"

    assert restore_blocked_reason(point, str(plain["path"])) is None


def test_only_what_the_app_cannot_write_is_refused():
    """Every other kind of file Remuxarr takes can be put back, an AVI with a
    DivX subtitle, a Matroska with an SRT and a TS with a broadcast's subtitles
    among them. So can an MP4 with a BMP cover, which goes back as an image, or a
    data track, which goes by a rule of its own (ffmpeg.find_data_streams); and a
    QuickTime movie, which the QuickTime muxer writes. A point that does not say
    what its original was, or records no streams, is not called unwritable."""
    from app.core.revert_restore import unwritable_reason

    def why(container, *subtitles):
        return unwritable_reason(container, {"streams": [
            {"type": "video", "codec": "mpeg4"},
            *({"type": "subtitle", "codec": codec} for codec in subtitles)]})

    assert why("flv") == _UNWRITABLE["flv"][1]
    assert why("avi", "subrip") == why("avi", "xsub", "ass") == _UNWRITABLE["avi"][1]
    assert [why(c) for c in ("mkv", "mp4", "avi", "ts", "wmv", None)] == [None] * 6
    assert why("avi", "xsub") is why("mkv", "subrip") is None
    assert unwritable_reason("avi", {}) is None

    def mp4(*streams, brand="isom"):
        return unwritable_reason("mp4", {"streams": list(streams),
                                         "format_tags": {"major_brand": brand}})

    mulaw = {"type": "audio", "codec": "pcm_mulaw"}
    assert mp4(mulaw) == _UNWRITABLE["mp4"][1]
    assert mp4({"type": "video", "codec": None}) == (
        "FFmpeg cannot write a video track it does not know into an MP4, so the original "
        "cannot be put back.")
    assert mp4({"type": "video", "codec": "bmp", "disposition": ["attached_pic"]}) is None
    assert mp4({"type": "data", "codec": "bin_data"}) is None
    assert mp4(mulaw, brand="qt  ") is None

    assert why("ts", "dvb_subtitle", "dvb_teletext") is None
    assert why("ts", "dvb_subtitle", "hdmv_pgs_subtitle") == _UNWRITABLE["ts"][1]


@needs_tools
def test_moving_an_mp4s_index_to_the_front_gets_no_point(plain):
    from app.database.models import RevertPoint

    _remade_as(plain, "Show.mp4", "-map", "-0:s", "-c", "copy")
    assert _job(plain, ["-map", "0", "-c", "copy", *_KEEP_FLAGS, "-movflags", "+faststart"],
                job_id=1, fmt="mp4", suffix=".mp4") is None
    assert plain["db"].query(RevertPoint).count() == 0


# ── A track changed ──────────────────────────────────────────────────────────

_CHANGES = {
    "language": ["-map", "0", "-metadata:s:a:1", "language=eng"],
    "title": ["-map", "0", "-metadata:s:a:0", "title=Main"],
    "flags": ["-map", "0", "-disposition:a:0", "default"],
    # The subtitle before the audio, as no job of the app's writes it: each
    # kind keeps its own order, which is what the job's pins follow.
    "order": ["-map", "0:0", "-map", "0:3", "-map", "0:1", "-map", "0:2"],
}


@needs_tools
@pytest.mark.parametrize("change", sorted(_CHANGES))
def test_a_job_that_only_changes_a_track_gets_a_point_that_gives_it_back(plain, caplog, change):
    original = _original(plain)
    with caplog.at_level(logging.INFO, logger="app.core.revert_capture"):
        captured = _job(plain, [*_CHANGES[change], "-c", "copy", *_KEEP_FLAGS],
                        job_id=1, fmt="matroska", suffix=".mkv")
    assert captured is not None and captured.sidecar_path is None
    expected = {"language": "stream 2's language", "title": "stream 1's title",
                "flags": "stream 1's flags", "order": "the track order"}[change]
    assert _given_back(caplog) == expected

    _assert_restored(plain, _rm._revert(plain), original)


# ── Later runs ───────────────────────────────────────────────────────────────

@needs_tools
def test_a_later_job_that_loses_nothing_keeps_the_point_current(rig):
    """Its streams moved nowhere, but the file is another one now: the
    point's fingerprint must name it, or the revert refuses it as changed."""
    original = _original(rig)
    point = _convert(rig)
    later = _job(rig, ["-map", "0", "-c", "copy", *_KEEP_FLAGS, "-movflags", "+faststart"],
                 job_id=2, fmt="mp4", suffix=".mp4")
    assert later is not None and later.sidecar_path is None
    assert later.replaces_point_id is not None and point.sidecar_path is None

    _assert_restored(rig, _rm._revert(rig), original)


@needs_tools
def test_a_later_job_that_moves_the_tracks_moves_them_in_the_point(plain):
    """The first job retitles a track; the second puts the subtitle first.
    The point must follow each track to where the second left it, or the
    revert puts the audio in the subtitle's place."""
    original = _original(plain)
    _job(plain, [*_CHANGES["title"], "-c", "copy", *_KEEP_FLAGS],
         job_id=1, fmt="matroska", suffix=".mkv")
    later = _job(plain, [*_CHANGES["order"], "-c", "copy", *_KEEP_FLAGS],
                 job_id=2, fmt="matroska", suffix=".mkv")
    assert later is not None and later.sidecar_path is None

    _assert_restored(plain, _rm._revert(plain), original)


@needs_tools
def test_an_ac3_forge_run_keeps_the_point_current(rig):
    """Forge's AC3 is not the original's, so the revert leaves it out."""
    original = _original(rig)
    _convert(rig)
    forged = _job(rig, ["-map", "0", "-map", "0:a:0", "-c", "copy", "-c:a:2", "ac3",
                        *_KEEP_FLAGS], job_id=2, fmt="mp4", suffix=".mp4", forge=True)
    assert forged is not None and forged.sidecar_path is None

    _assert_restored(rig, _rm._revert(rig), original)


@needs_tools
def test_a_later_job_that_drops_a_track_gives_the_point_its_first_sidecar(rig):
    """The point is extended as any is, and the German track the second job
    drops is read from the file it was handed: there is no earlier sidecar
    to read anything from."""
    original = _original(rig)
    _convert(rig)
    from app.database.models import RevertPoint
    point = rig["db"].query(RevertPoint).one()

    captured = _job(rig, ["-map", "0:0", "-map", "0:1", "-c", "copy", *_KEEP_FLAGS],
                    job_id=2, fmt="mp4", suffix=".mp4", removed=frozenset({2}))
    assert captured is not None and captured.sidecar_path is not None
    assert captured.replaces_point_id == point.id

    _assert_restored(rig, _rm._revert(rig), original)


@needs_tools
def test_capture_refuses_to_guess_where_a_stream_of_an_extended_point_is(rig):
    """
    A point being extended has been through a job, so a stream the manifest
    does not place is not at its original index any more. With no earlier
    sidecar it used to be taken for a first job's, and read from there.
    """
    from app.core.revert_capture import capture
    from app.database.models import RevertPoint

    _convert(rig)
    point = rig["db"].query(RevertPoint).one()
    manifest = json.loads(point.manifest)
    del manifest["streams"][2]["processed_index"]
    point.manifest = json.dumps(manifest)
    rig["db"].commit()

    produced = rig["tmp"] / "job2.remuxarr_tmp"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(rig["path"]),
                    "-map", "0:0", "-map", "0:1", "-c", "copy", "-f", "mp4", str(produced)],
                   check=True)
    captured, error = asyncio.run(capture(
        input_path=str(rig["path"]), produced_path=str(produced),
        file_id=rig["media"].id, job_id=2, removed=frozenset({2}),
        app_cfg={"revert_enabled": True, "revert_require_point": True}))
    assert captured is None
    assert error and "neither the current file nor the previous sidecar" in error


@needs_tools
def test_a_point_that_places_a_stream_in_a_sidecar_it_lacks_is_refused(rig):
    """Nothing is written, and the reason says why."""
    from app.database.models import RevertPoint

    _original(rig)
    _convert(rig)
    point = rig["db"].query(RevertPoint).one()
    manifest = json.loads(point.manifest)
    manifest["streams"][2]["sidecar_index"] = 0
    point.manifest = json.dumps(manifest)
    rig["db"].commit()
    before = rig["path"].read_bytes()

    outcome = _rm._revert(rig)

    assert not outcome.success
    assert "stores no tracks" in outcome.error
    assert rig["path"].read_bytes() == before
    assert not rig["original_path"].exists()


# ── Fonts alone ──────────────────────────────────────────────────────────────

_FONT = b"FONTDATA" * 64


def _with_font(lib, *, name="Fonts.mkv"):
    """The library's file again, with a font attached and no subtitle."""
    font = lib["tmp"] / "Only.ttf"
    font.write_bytes(_FONT)
    _remade_as(lib, name, "-map", "-0:s", "-c", "copy", "-attach", str(font),
               "-metadata:s:t:0", "mimetype=application/x-truetype-font")


def _convert_without_the_font(lib):
    """A conversion to MP4 as the app's: the tracks only, as an MP4 muxer
    refuses an attachment."""
    return _job(lib, ["-map", "0:v", "-map", "0:a", "-c", "copy", *_KEEP_FLAGS],
                job_id=1, fmt="mp4", suffix=".mp4")


def _font_of(path):
    """The first attachment's name, type and bytes."""
    stream = next(s for s in _rm._probe(path)["streams"] if s["codec_type"] == "attachment")
    out = path.parent / "dumped.ttf"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-dump_attachment:t:0", str(out),
                    "-i", str(path)], capture_output=True)
    data = out.read_bytes()
    out.unlink()
    return _rm._tag(stream, "filename"), _rm._tag(stream, "mimetype"), data


def _sidecar_kinds(captured):
    return [(s["codec_type"], s.get("codec_name"))
            for s in _rm._probe(captured.sidecar_path)["streams"]]


@needs_tools
def test_a_conversion_that_loses_only_a_font_keeps_it(plain):
    """An MP4 holds no font, and the job removed no track: the font is kept
    behind a placeholder track of silence, which the revert does not put
    back, and the font comes back as it was."""
    _with_font(plain)
    original = _original(plain)
    font = _font_of(plain["path"])
    captured = _convert_without_the_font(plain)
    assert captured is not None
    assert [kind for kind, _codec in _sidecar_kinds(captured)] == ["audio", "attachment"]

    _assert_restored(plain, _rm._revert(plain), original)
    assert _font_of(plain["original_path"]) == font


@needs_tools
def test_a_later_job_that_drops_a_track_keeps_the_font_and_no_placeholder(plain):
    """The second sidecar holds the dropped track and the font from the
    first: a track of its own, so no placeholder."""
    _with_font(plain)
    original = _original(plain)
    font = _font_of(plain["path"])
    first = _convert_without_the_font(plain)
    assert [kind for kind, _codec in _sidecar_kinds(first)] == ["audio", "attachment"]

    second = _job(plain, ["-map", "0:0", "-map", "0:1", "-c", "copy", *_KEEP_FLAGS],
                  job_id=2, fmt="mp4", suffix=".mp4", removed=frozenset({2}))
    assert _sidecar_kinds(second) == [("audio", "aac"), ("attachment", "ttf")]

    _assert_restored(plain, _rm._revert(plain), original)
    assert _font_of(plain["original_path"]) == font


def test_the_placeholder_is_opened_after_every_file_and_second_opening():
    """Silence from FFmpeg's anullsrc, as an input of its own: not a stream
    of either file, and numbered after the second opening a sparse stream
    takes (ffmpeg._sparse_openings)."""
    from app.core.ffmpeg import build_sidecar_command, sidecar_placeholder

    font = {"index": 2, "type": "attachment", "codec": "ttf"}
    cmd = build_sidecar_command(["/m/Show.mkv", "/recycle/1.remuxarr_revert"], "/tmp/s.part",
                                [(sidecar_placeholder(), -1, 0), (font, 1, 1)])

    inputs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"]
    assert inputs == ["/m/Show.mkv", "/recycle/1.remuxarr_revert",
                      "/recycle/1.remuxarr_revert", "anullsrc=r=8000:cl=mono"]
    assert cmd[cmd.index("anullsrc=r=8000:cl=mono") - 5:cmd.index("anullsrc=r=8000:cl=mono")] \
        == ["-f", "lavfi", "-t", "0.001", "-i"]
    assert _rr._maps(cmd) == ["3:0", "2:1"]


# ── The command and the layout ───────────────────────────────────────────────

def test_a_restore_with_no_sidecar_reads_only_the_processed_file():
    """Every input it opens is the processed file, the subtitle's second
    opening included, and every map names one of them."""
    from app.core.ffmpeg import build_restore_command

    cmd = build_restore_command(_rr.PROCESSED, None, "/tmp/out.remuxarr_tmp", _rr._manifest(
        _rr._entry(0, "video", "h264", processed=0),
        _rr._entry(1, "audio", "aac", processed=1, language="eng"),
        _rr._entry(2, "subtitle", "subrip", processed=2, language="eng"),
    ))

    inputs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"]
    assert inputs == [_rr.PROCESSED, _rr.PROCESSED]
    assert _rr._sources(cmd) == [(_rr.PROCESSED, 0), (_rr.PROCESSED, 1), (_rr.PROCESSED, 2)]


def test_the_layout_refuses_a_stored_stream_with_no_sidecar():
    from app.core.ffmpeg import RestoreUnsupported, restore_layout

    manifest = _rr._manifest(_rr._entry(0, "video", "h264", processed=0),
                             _rr._entry(1, "audio", "aac", sidecar=0))
    with pytest.raises(RestoreUnsupported, match="stores no tracks"):
        restore_layout(manifest, has_sidecar=False)
    assert len(restore_layout(manifest).mapped) == 2


# ── The rest of the app ──────────────────────────────────────────────────────

@pytest.fixture
def db(monkeypatch):
    from sqlalchemy.orm import sessionmaker

    import app.core.worker as worker_mod
    import app.database.session as session_mod
    from app.database.models import Base
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(session_mod, "SessionLocal", factory)
    monkeypatch.setattr(worker_mod, "SessionLocal", factory)
    with factory() as session:
        yield session


def _point(db, **fields):
    from app.database.models import RevertPoint

    values = {"sidecar_path": None, "sidecar_size": 0, "manifest": json.dumps({"streams": []}),
              "original_path": "/m/Show.mkv", "original_container": "mkv"}
    values.update(fields)
    point = RevertPoint(**values)
    db.add(point)
    db.commit()
    return point


def test_a_detached_point_that_stores_nothing_is_not_listed_as_missing(db):
    """The Unmatched list offers Match only where the stored tracks are
    still there; a point that stores none has nothing to lose."""
    from datetime import datetime, timezone

    from app.core.revert_match import list_detached

    _point(db, file_id=None, detached_at=datetime.now(timezone.utc))

    (listed,) = list_detached()
    assert listed["sidecar_present"] is True


def test_recovery_finds_this_files_point_by_its_fingerprint(db):
    """
    A crash after the swap: was the point recorded? One with a sidecar is
    found by it. One with none used to be looked for by its NULL, which
    found another file's point, and this file's was never recorded.
    """
    from app.core.worker import _revert_point_recorded

    revert = {"sidecar_path": None}
    swapped = {"size": 1000, "mtime": 1700000000.25}
    _point(db, file_id=2, processed_size=1000, processed_mtime=1700000000.25)
    assert not _revert_point_recorded(1, revert, swapped)

    # The point this job meant to extend, still fingerprinted as the file
    # the job replaced.
    mine = _point(db, file_id=1, processed_size=900, processed_mtime=1600000000.0)
    assert not _revert_point_recorded(1, revert, swapped)

    mine.processed_size, mine.processed_mtime = 1000, 1700000000.25
    db.commit()
    assert _revert_point_recorded(1, revert, swapped)


def test_a_failed_record_of_a_point_with_no_sidecar_names_no_sidecar(db, monkeypatch, caplog):
    """Nothing is kept or discarded, so the log says neither."""
    import app.core.worker as worker_mod
    from app.core.revert_capture import CapturedRevertPoint

    def broken():
        raise RuntimeError("the database is gone")

    monkeypatch.setattr(worker_mod, "SessionLocal", broken)
    captured = CapturedRevertPoint(sidecar_path=None, sidecar_size=0, manifest_json="{}",
                                   original_path="/m/Show.mkv", original_container="mkv")
    with caplog.at_level(logging.ERROR, logger=worker_mod.logger.name):
        worker_mod._record_revert_point(1, captured, "/m/Show.mp4", [])

    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["Could not record revert point for file 1"]
