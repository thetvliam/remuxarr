"""
A TS with a track FFmpeg cannot write into one is left as it is.

FFmpeg reads a Blu-ray's PGS subtitles and its LPCM sound from a TS, and its TS
muxer has no type for either. Unlike its MP4 muxer (test_mp4_unwritable_tracks.py)
it does not fail over that. It writes the track as data of no known kind, says
so in a warning nobody saw, and exits 0. So a job on an M2TS that stayed a TS
lost its PGS subtitles, those the user had answered Keep for in review as well,
and a language fix alone took the only sound of a film with LPCM. Each counted
as a success. A revert of one that had become an MP4 reported success without
the subtitles too, and deleted the stored copy.

decision.analyze_file now leaves such a film alone when a job would keep the
track, and History says which it is. AC3 Forge neither offers nor takes one, and
no revert point is made for one (ffmpeg.TS_CODECS, ffmpeg.unwritable_tracks). A
subtitle answered Remove, or sound in a language that is not kept, goes as it
did, and the job runs.

The first tests pin FFmpeg, not Remuxarr. When one that writes PGS into a TS is
moved to, the first fails, and TS_CODECS can be looked at again.

Verified by mutation, 15 applied, 15 killed. No test of the suite as it stood
(4593 tests) had such a track in a TS, and 12 survived it. The three marked *
were caught there already:

  • PGS, or LPCM, taken as writable         → what FFmpeg does, one is left as
                                              it is, the scan, AC3 Forge
  • a broadcast's subtitles *, or AC3 *,
    taken as not writable                   → still processed
  • JPEG 2000, which an MP4 can hold, taken
    as writable in a TS too                 → one is left as it is
  • a TS not judged at all, or not by the
    plan                                    → one is left as it is, the answer
                                              in review, the scan
  • questions raised beside a track that
    stays                                   → only a question that can free it
  • AC3 Forge still lists one, or takes one → does not offer, refuses
  • its list judging a TS by what an MP4
    can hold *                              → does not offer
  • a TS called an MP4, PGS or LPCM called
    by FFmpeg's name                        → the reasons

and in test_revert_no_sidecar.py:

  • a point for one still offered and made  → its tests on a TS
"""
import json
import os
import subprocess
import sys

import pytest
from fastapi import HTTPException

from app.core.decision import analyze_file
from app.core.ffmpeg import TS_CODECS, unwritable_tracks
from conftest import make_file_info, make_track
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import _run_job, needs_ffmpeg

# That file's fixture, as test_mp4_unwritable_tracks.py uses it.
rig = _qt.rig

LEFT = "FFmpeg cannot write {} into a TS, so this one is left as it is."
UNCHANGED = "File already meets all configured criteria — no changes needed."

_MAKE_PGS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "tools", "testlib", "make_pgs.py")


def _m2ts(path, *, audio=("ac3", "ac3"), pgs=False):
    """
    Four seconds of film as a Blu-ray holds it, English audio and then German
    in the codecs given, and a PGS subtitle, which the explorer's own generator
    draws, as FFmpeg cannot. FFmpeg writes no language for that one.
    """
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-f", "lavfi", "-i", "testsrc=size=352x288:rate=10:duration=4",
           "-f", "lavfi", "-i", "sine=duration=4:sample_rate=48000"]
    if pgs:
        sup = path.parent.parent / "subs.sup"
        subprocess.run([sys.executable, _MAKE_PGS, str(sup), "352", "288", "2"], check=True)
        cmd += ["-i", str(sup)]
    cmd += ["-map", "0"] + ["-map", "1"] * len(audio)
    for n, (codec, language) in enumerate(zip(audio, ("eng", "ger"))):
        cmd += [f"-c:a:{n}", codec, f"-metadata:s:a:{n}", f"language={language}"]
    if pgs:
        cmd += ["-map", "2", "-c:s", "copy"]
    subprocess.run([*cmd, "-c:v", "libx264", "-ac", "2", "-f", "mpegts", "-mpegts_m2ts_mode", "1",
                    str(path)], check=True)
    return path


def _codecs(path):
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", "-show_streams", str(path)],
        capture_output=True, text=True, check=True).stdout)
    return [s.get("codec_name") for s in probe["streams"]]


def _copied(film, to):
    """The film copied as the app writes a TS, and what FFmpeg says of it."""
    copy = subprocess.run(["ffmpeg", "-v", "warning", "-y", "-i", str(film), "-map", "0", "-c",
                           "copy", "-f", "mpegts", str(to)], capture_output=True, text=True)
    assert copy.returncode == 0, copy.stderr
    return copy.stderr


# ── What FFmpeg does ─────────────────────────────────────────────────────────

@needs_ffmpeg
@pytest.mark.parametrize("made, kind, codec", [
    (dict(pgs=True), "subtitle", "hdmv_pgs_subtitle"),
    (dict(audio=["pcm_bluray"]), "audio", "pcm_bluray"),
], ids=["PGS", "LPCM"])
def test_ffmpeg_reads_it_from_a_ts_and_writes_data_into_one(tmp_path, made, kind, codec):
    """Without failing, which is why nobody noticed."""
    (tmp_path / "library").mkdir()
    film = _m2ts(tmp_path / "library" / "Film.m2ts", **made)
    assert codec in _codecs(film)

    said = _copied(film, tmp_path / "copy.ts")

    assert f"codec {codec}, is muxed as a private data stream" in said
    assert codec not in _codecs(tmp_path / "copy.ts")
    assert unwritable_tracks("ts", [(kind, codec)])


@needs_ffmpeg
@pytest.mark.parametrize("option, encoder, codec", [
    ("-c:v", "libx264", "h264"), ("-c:v", "libx265", "hevc"),
    ("-c:v", "mpeg2video", "mpeg2video"), ("-c:v", "mpeg4", "mpeg4"),
    ("-c:a", "aac", "aac"), ("-c:a", "ac3", "ac3"), ("-c:a", "eac3", "eac3"),
    ("-c:a", "libmp3lame", "mp3"), ("-c:a", "mp2", "mp2"), ("-c:a", "dca", "dts"),
    ("-c:a", "truehd", "truehd"), ("-c:a", "libopus", "opus"), ("-c:a", "s302m", "s302m"),
], ids=lambda value: value if not value.startswith("-") else "")
def test_what_it_writes_it_reads_again(tmp_path, option, encoder, codec):
    """A codec taken as writable that is not would be lost as those were."""
    film = tmp_path / "Film.ts"
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=352x288:rate=25:duration=2",
                    "-f", "lavfi", "-i", "sine=duration=2:sample_rate=48000", "-map", "0",
                    "-map", "1", "-pix_fmt", "yuv420p", "-c:v", "mpeg2video", "-c:a", "ac3",
                    "-ac", "2", option, encoder, "-strict", "-2", "-f", "mpegts", str(film)],
                   check=True, capture_output=True)
    assert codec in _codecs(film)

    _copied(film, tmp_path / "copy.ts")

    assert _codecs(tmp_path / "copy.ts") == _codecs(film)
    assert unwritable_tracks("ts", [("video", codec)]) == ""


@needs_ffmpeg
def test_every_codec_taken_as_writable_goes_by_ffmpegs_name():
    """A misspelt one would leave every file with that codec alone."""
    known = subprocess.run(["ffmpeg", "-v", "error", "-codecs"], capture_output=True,
                           text=True, check=True).stdout
    assert TS_CODECS <= {line.split()[1] for line in known.splitlines() if len(line.split()) > 1}


# ── What a job does ──────────────────────────────────────────────────────────

GERMAN = ("audio", "ac3", "ger")
PGS = ("subtitle", "hdmv_pgs_subtitle", "eng")


def _film(*more, video="h264", audio="ac3", language="eng"):
    """A film, with what else is inside it as (type, codec, language)."""
    tracks = [make_track(stream_index=0, track_type="video", codec=video),
              make_track(stream_index=1, track_type="audio", codec=audio, language=language,
                         is_default=True)]
    for kind, codec, its_language in more:
        tracks.append(make_track(stream_index=len(tracks), track_type=kind, codec=codec,
                                 language=its_language))
    return make_file_info(path="/media/x/Film.ts", container="ts", video_codec=video), tracks


@pytest.fixture(params=[True, False], ids=["MP4 preferred", "MP4 not preferred"])
def keeping(request, settings):
    """An image subtitle is kept without a question."""
    settings.update(prefer_mp4_container=request.param, image_subtitle_handling="always_keep",
                    keep_default_audio=False)
    return settings


@pytest.mark.parametrize("film, what", [
    (_film(GERMAN, PGS), "PGS subtitles"),
    (_film(GERMAN, audio="pcm_bluray"), "Blu-ray LPCM audio"),
    (_film(GERMAN, PGS, PGS, audio="pcm_bluray"), "Blu-ray LPCM audio or PGS subtitles"),
    (_film(GERMAN, ("subtitle", "hdmv_text_subtitle", "eng")), "Blu-ray text subtitles"),
    (_film(GERMAN, audio="ac4"), "ac4 audio"),
    (_film(GERMAN, video="jpeg2000"), "jpeg2000 video"),
    (_film(GERMAN, ("subtitle", None, "eng")), "a subtitle track it does not know"),
], ids=["PGS", "LPCM", "several", "Blu-ray text", "AC-4", "JPEG 2000",
        "a track with no codec recorded"])
def test_one_is_left_as_it_is(keeping, film, what):
    decision = analyze_file(*film, keeping)

    assert (decision.should_process, decision.actions, decision.reason) == (
        False, [], LEFT.format(what))


def test_a_language_to_write_is_no_reason_to_lose_the_sound(keeping):
    """It took the film's only sound."""
    keeping.update(fix_undefined_language_audio="always_fix")
    assert analyze_file(*_film(language="und"), keeping).should_process, (
        "nothing to do even without the LPCM")

    decision = analyze_file(*_film(audio="pcm_bluray", language="und"), keeping)

    assert (decision.should_process, decision.reason) == (
        False, LEFT.format("Blu-ray LPCM audio"))


def test_one_with_nothing_to_do_gives_its_usual_reason(keeping):
    assert analyze_file(*_film(PGS), keeping).reason == UNCHANGED


@pytest.mark.parametrize("answer, reason", [
    ("keep", LEFT.format("PGS subtitles")),
    ("remove", "Remove 1 audio track; Remove 1 subtitle track; Convert TS → MP4"),
])
def test_it_is_still_asked_about_and_the_answer_decides(settings, answer, reason):
    """The subtitle a user answered Keep for was lost in the job that followed."""
    settings.update(keep_default_audio=False)
    film = _film(GERMAN, PGS)
    assert analyze_file(*film, settings).is_manual_review

    assert analyze_file(*film, settings, subtitle_overrides={3: answer}).reason == reason


@pytest.mark.parametrize("film", [
    _film(GERMAN, ("subtitle", "hdmv_pgs_subtitle", "fre")),
    _film(("audio", "pcm_bluray", "ger")),
], ids=["PGS", "LPCM"])
def test_a_track_that_is_not_kept_holds_nothing_back(keeping, film):
    assert analyze_file(*film, keeping).should_process


@pytest.mark.parametrize("codec", ["dvb_subtitle", "dvb_teletext", "arib_caption"])
def test_a_broadcasts_subtitles_are_still_processed(keeping, codec):
    decision = analyze_file(*_film(GERMAN, ("subtitle", codec, "eng")), keeping)

    assert decision.reason == "Remove 1 audio track"


# ── Its Language Review questions ────────────────────────────────────────────

def test_only_a_question_that_can_free_the_file_is_raised(keeping):
    """As for an MP4: named in a language that is not kept, a subtitle goes and
    the rest can be written. Beside one that stays, no answer could be."""
    keeping.update(fix_undefined_language_audio="always_ask", fix_undefined_language="always_ask")

    def asked(*more):
        decision = analyze_file(*_film(*more, language="und"), keeping)
        return ([f["stream_index"] for f in decision.undefined_audio_flags],
                [m["stream_index"] for m in decision.subtitle_language_mismatches])

    assert asked() == ([1], [])
    assert asked(PGS) == ([], [])
    assert asked(("subtitle", "hdmv_pgs_subtitle", "und")) == ([1], [2])


# ── Real files ───────────────────────────────────────────────────────────────

@needs_ffmpeg
@pytest.mark.parametrize("made, what", [
    (dict(pgs=True), "PGS subtitles"),
    (dict(audio=["pcm_bluray", "ac3"]), "Blu-ray LPCM audio"),
], ids=["PGS", "LPCM"])
def test_a_scan_leaves_the_file_as_it_is(rig, made, what):
    from app.core import scanner
    from app.database.models import AppSetting, QueueItem

    film = finished(_m2ts(rig.library / "Film.m2ts", **made))
    before = film.read_bytes()
    with rig.Session() as db:
        db.merge(AppSetting(key="image_subtitle_handling", value='"always_keep"'))
        db.commit()
        assert scanner.queue_single_file(db, str(film)) is None
        assert [(q.status, q.reason) for q in db.query(QueueItem)] == [
            ("skipped", LEFT.format(what))]
    assert film.read_bytes() == before


@needs_ffmpeg
def test_a_job_that_removes_it_gets_no_revert_point(rig, caplog):
    """As a revert could not give it back, and the log says so."""
    from app.database.models import AppSetting, QueueItem, RevertPoint

    film = finished(_m2ts(rig.library / "Film.m2ts", pgs=True))
    assert _codecs(film) == ["h264", "ac3", "ac3", "hdmv_pgs_subtitle"]
    with rig.Session() as db:
        db.merge(AppSetting(key="image_subtitle_handling", value='"always_remove"'))
        db.commit()

    _run_job(rig, film)

    with rig.Session() as db:
        assert [(q.status, q.error_message) for q in db.query(QueueItem)] == [("success", None)]
        assert db.query(RevertPoint).count() == 0
    assert _codecs(film) == ["h264", "ac3"]
    assert ("FFmpeg cannot write PGS subtitles into a TS, so the original cannot be put back."
            in caplog.text)


# ── AC3 Forge ────────────────────────────────────────────────────────────────

def _refused(what):
    return (f"FFmpeg cannot write {what} into a TS, so AC3 Forge leaves this file as it is. "
            "It was not changed.")


@pytest.fixture
def films():
    """Files with AAC 5.1 and one more track, by name."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, MediaFile, Track
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(
        create_engine("sqlite://", connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        for n, (name, container, kind, codec) in enumerate([
                ("pgs", "ts", "subtitle", "hdmv_pgs_subtitle"),
                ("lpcm", "ts", "audio", "pcm_bluray"),
                ("recording", "ts", "subtitle", "dvb_teletext"),
                ("text", "mp4", "subtitle", "mov_text"),
                ("matroska", "mkv", "subtitle", "hdmv_pgs_subtitle")], 1):
            db.add(MediaFile(id=n, path=f"/m/{name}", filename=name, directory="/m", size=100,
                             mtime=1.0, container=container))
            db.add(Track(file_id=n, stream_index=1, track_type="audio", codec="aac", channels=6,
                         channel_layout="5.1", language="eng", is_default=True))
            db.add(Track(file_id=n, stream_index=2, track_type=kind, codec=codec, language="eng"))
        db.commit()
        yield db


def test_forge_does_not_offer_one(films):
    """What an MP4 cannot hold is no matter in a TS, nor the other way round."""
    from app.core.forge import get_candidates

    found = get_candidates(films)

    assert sorted(item["filename"] for item in found["items"]) == [
        "matroska", "recording", "text"]
    assert found["total"] == 3


@pytest.mark.parametrize("name, what", [("pgs", "PGS subtitles"), ("lpcm", "Blu-ray LPCM audio")])
def test_forge_refuses_one_that_is_queued(films, name, what):
    from app.api.routes.forge import QueueForgeRequest, add_to_queue
    from app.database.models import Ac3ForgeJob, MediaFile

    file_id = films.query(MediaFile).filter_by(filename=name).one().id

    with pytest.raises(HTTPException) as refused:
        add_to_queue(QueueForgeRequest(file_id=file_id), films)

    assert (refused.value.status_code, refused.value.detail) == (400, _refused(what))
    assert films.query(Ac3ForgeJob).count() == 0
