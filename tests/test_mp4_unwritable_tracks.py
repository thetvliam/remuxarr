"""
An MP4 with a track FFmpeg cannot write into one is left as it is.

FFmpeg reads more from an MP4 than it writes into one. Films from iTunes can
have their closed captions as a track of their own (CEA-608, which ffprobe
calls eia_608), and FFmpeg's MP4 muxer has no tag for it. Every job on such a
film failed, whether it was to drop another track, extract a subtitle or move
the index to the front, and every Force Full Rescan queued it again. AC3 Forge
offered it and failed too. The same goes for ProRes, H.263, AMR and some ADPCM
in an MP4, and for a track ffprobe has no name for, such as the video of a
film with iTunes' copy protection.

decision.analyze_file now leaves such a film alone when a job would keep the
track, and History says which it is; AC3 Forge neither offers nor takes one
(ffmpeg.MP4_CODECS, ffmpeg.unwritable_in_mp4). Captions in a language that is
not kept are removed, as any subtitle is, and the job runs. A revert point for
a film that lost such a track is no use either, as no revert could write it
back: those tests are in test_revert_no_sidecar.py.

The first tests pin FFmpeg, not Remuxarr. When one that writes captions into an
MP4 is moved to, the first fails, and MP4_CODECS can be looked at again.

Verified by mutation, 21 applied, 21 killed. No test of the suite as it stood
(4417 tests) looked at such a file, once five of test_decision.py's had a
subtitle an MP4 can hold in place of an SRT or a PGS, and 17 survived it. The
four marked * were caught there already:

  • nothing left alone                      → one is left as it is, the scan,
                                              and what FFmpeg does
  • only closed captions counted            → video, audio
  • a codec ffprobe has no name for, or
    none recorded, let through              → each has its case
  • the same track named twice              → several
  • a file of any container judged *        → test_decision.py
  • TTML and DVD subtitles *, or PCM, taken
    as not writable                         → what FFmpeg does write
  • a name FFmpeg does not have             → the names
  • a track the job drops counted *         → a track that is not kept
  • video, or audio, not looked at          → one is left as it is
  • its questions still asked               → no question
  • none asked about the track itself       → one about the track itself is
  • AC3 Forge still lists one, or lists no
    file of any container with such a track → does not offer one
  • AC3 Forge still takes one               → both refusals

and in test_revert_no_sidecar.py:

  • a point for one still offered and made  → its tests on an MP4
  • a QuickTime movie's point refused, a
    cover taken for a video track, a data
    track counted *                         → only what the app cannot write

A question about the track itself was asked only of a film with nothing else to
do. Asked of any now, 4 applied, 4 killed. No test of the 4547 got that far:

  • none asked about audio in the wrong
    language, audio with none, or captions  → where there is other work
  • a subtitle file named before there is
    one                                     → no file is named
"""
import asyncio
import json
import subprocess

import pytest
from fastapi import HTTPException

from app.core.decision import analyze_file
from app.core.ffmpeg import MP4_CODECS, unwritable_in_mp4
from conftest import make_file_info, make_track
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import _WS, _run_job, needs_ffmpeg

# That file's fixture: a file-backed database every session points at,
# scratch folders and an empty library, English audio kept and revert points
# on. Bound by assignment: pyflakes reads an imported fixture as unused.
rig = _qt.rig

LEFT = "FFmpeg cannot write {} into an MP4, so this one is left as it is."
CAPTIONS = "closed captions (CEA-608)"
UNCHANGED = "File already meets all configured criteria — no changes needed."

# "Hello" from one second to three, in the form captions are exchanged in.
SCC = ("Scenarist_SCC V1.0\n\n"
       "00:00:01:00\t9420 9420 94ae 94ae 9470 9470 c8e5 ecec ef80 942f 942f\n\n"
       "00:00:03:00\t942c 942c\n")


def _mp4(path, *, video="libx264", audio=("aac",), captions=None, channels=2):
    """
    Four seconds of film with English audio, in the codecs given, and a caption
    track in the language of `captions`. Its index is at the end, so there is a
    job for it. FFmpeg's QuickTime muxer writes it, as its MP4 one cannot, under
    an MP4's brand.
    """
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-f", "lavfi", "-i", "testsrc=size=352x288:rate=10:duration=4",
           "-f", "lavfi", "-i", "sine=duration=4"]
    if captions:
        scc = path.parent.parent / "captions.scc"
        scc.write_text(SCC)
        cmd += ["-i", str(scc)]
    cmd += ["-map", "0"] + ["-map", "1"] * len(audio)
    for n, codec in enumerate(audio):
        cmd += [f"-c:a:{n}", codec, f"-metadata:s:a:{n}", "language=eng"]
    if captions:
        cmd += ["-map", "2", "-c:s", "copy", "-metadata:s:s:0", f"language={captions}"]
    subprocess.run([*cmd, "-c:v", video, "-ac", str(channels), "-f", "mov", "-brand", "mp42",
                    str(path)], check=True)
    return path


def _codecs(path):
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", "-show_streams", str(path)],
        capture_output=True, text=True, check=True).stdout)
    return [s.get("codec_name") for s in probe["streams"]]


# ── What FFmpeg does ─────────────────────────────────────────────────────────

@needs_ffmpeg
@pytest.mark.parametrize("made, kind, codec", [
    (dict(captions="eng"), "subtitle", "eia_608"),
    (dict(video="prores_ks"), "video", "prores"),
    (dict(video="h263"), "video", "h263"),
    (dict(audio=["adpcm_ima_qt"]), "audio", "adpcm_ima_qt"),
], ids=["closed captions", "ProRes", "H.263", "ADPCM"])
def test_ffmpeg_reads_it_from_an_mp4_and_writes_none_into_one(tmp_path, made, kind, codec):
    (tmp_path / "library").mkdir()
    film = _mp4(tmp_path / "library" / "Film.mp4", **made)
    assert codec in _codecs(film)

    copy = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(film), "-map", "0", "-c",
                           "copy", str(tmp_path / "copy.mp4")], capture_output=True, text=True)

    assert copy.returncode != 0
    assert f"Could not find tag for codec {codec} in stream" in copy.stderr
    assert unwritable_in_mp4("mp4", [(kind, codec)])


@needs_ffmpeg
def test_every_codec_taken_as_writable_goes_by_ffmpegs_name():
    """A misspelt one would leave every file with that codec alone."""
    known = subprocess.run(["ffmpeg", "-v", "error", "-codecs"], capture_output=True,
                           text=True, check=True).stdout
    assert MP4_CODECS <= {line.split()[1] for line in known.splitlines() if len(line.split()) > 1}


# ── What a job does ──────────────────────────────────────────────────────────

def _film(*more, video="h264", audio="aac", language="eng", container="mp4"):
    """A film, with what else is inside it as (type, codec, language)."""
    tracks = [make_track(stream_index=0, track_type="video", codec=video),
              make_track(stream_index=1, track_type="audio", codec=audio, language=language,
                         is_default=True)]
    for kind, codec, its_language in more:
        tracks.append(make_track(stream_index=len(tracks), track_type=kind, codec=codec,
                                 language=its_language))
    return make_file_info(path=f"/media/x/Film.{container}", container=container,
                          video_codec=video), tracks


CC = ("subtitle", "eia_608", "eng")


@pytest.mark.parametrize("film, what", [
    (_film(CC), CAPTIONS),
    (_film(video="prores"), "prores video"),
    (_film(audio="amr_nb"), "amr_nb audio"),
    (_film(video="unknown"), "a video track it does not know"),
    (_film(audio="unknown"), "an audio track it does not know"),
    (_film(("subtitle", None, "eng")), "a subtitle track it does not know"),
    (_film(CC, ("subtitle", "eia_608", "eng"), audio="amr_nb"), f"amr_nb audio or {CAPTIONS}"),
], ids=["closed captions", "video", "audio", "video it has no name for",
        "audio it has no name for", "a track with no codec recorded", "several"])
def test_one_is_left_as_it_is(settings, film, what):
    """All that was to be done is to move its index to the front."""
    decision = analyze_file(*film, settings, has_faststart=False)

    assert (decision.should_process, decision.actions, decision.reason) == (
        False, [], LEFT.format(what))


@pytest.mark.parametrize("film, changed", [
    (_film(CC, ("audio", "aac", "ger")), {"keep_default_audio": False}),
    (_film(CC, ("subtitle", "mov_text", "eng")), {}),
    (_film(CC, language="und"), {"fix_undefined_language_audio": "always_fix"}),
], ids=["audio to drop", "a subtitle to extract", "a language to write"])
def test_whatever_the_job_was_for(settings, film, changed):
    settings.update(changed)

    decision = analyze_file(*film, settings, has_faststart=True)

    assert (decision.should_process, decision.reason) == (False, LEFT.format(CAPTIONS))


def test_one_with_nothing_to_do_gives_its_usual_reason(settings):
    assert analyze_file(*_film(CC), settings, has_faststart=True).reason == UNCHANGED


@pytest.mark.parametrize("more, dropped", [
    (("subtitle", "eia_608", "fre"), "Remove 1 subtitle track"),
    (("audio", "amr_nb", "fre"), "Remove 1 audio track"),
], ids=["captions", "audio"])
def test_a_track_that_is_not_kept_holds_nothing_back(settings, more, dropped):
    decision = analyze_file(*_film(more), settings, has_faststart=True)

    assert (decision.should_process, decision.reason) == (True, dropped)


@pytest.mark.parametrize("film", [
    _film(("subtitle", "ttml", "eng")),
    _film(("subtitle", "dvd_subtitle", "eng")),
    _film(audio="pcm_s16be"),
    _film(audio="pcm_s16le"),
    _film(video="mjpeg"),
], ids=["TTML", "DVD subtitle", "PCM", "little-endian PCM", "Motion JPEG"])
def test_what_ffmpeg_does_write_is_still_processed(settings, film):
    settings.update(image_subtitle_handling="always_keep")

    decision = analyze_file(*film, settings, has_faststart=False)

    assert decision.reason == "Add fast start (web-optimised streaming)"


# ── Its Language Review questions ────────────────────────────────────────────

def _asked(decision):
    """The tracks a question is raised about."""
    wrong = decision.audio_language_mismatch
    return ([wrong["stream_index"]] if wrong else [],
            [f["stream_index"] for f in decision.undefined_audio_flags],
            [m["stream_index"] for m in decision.subtitle_language_mismatches])


@pytest.fixture
def asking(settings):
    settings.update(fix_undefined_language_audio="always_ask",
                    fix_undefined_language="always_ask")
    return settings


@pytest.mark.parametrize("language", ["und", "jpn"])
def test_no_question_is_raised_whose_answer_could_not_be_written(asking, language):
    questions = _asked(analyze_file(*_film(language=language), asking, has_faststart=True))
    assert questions != ([], [], []), "no question even without the captions"

    decision = analyze_file(*_film(CC, language=language), asking, has_faststart=True)

    assert (_asked(decision), decision.reason) == (([], [], []), UNCHANGED)


def test_one_about_the_track_itself_is(asking):
    """Named in a language that is not kept, the captions go, and the rest can
    be written. So can an answer to any other question about the film."""
    film = _film(("subtitle", "eia_608", "und"), language="und")

    assert _asked(analyze_file(*film, asking, has_faststart=True)) == ([], [1], [2])

    answered = analyze_file(*film, asking, has_faststart=True,
                            audio_language_overrides={1: "eng"},
                            subtitle_language_overrides={2: "fre"})
    assert answered.reason == "Remove 1 subtitle track; Correct language tag on 1 track"


@pytest.mark.parametrize("language, questions", [("und", ([], [1], [2])), ("jpn", ([1], [], [2]))])
def test_so_is_one_where_there_is_other_work(asking, language, questions):
    """French subtitles to remove. The file is left as it is until the answer,
    and the job then does both."""
    film = _film(("subtitle", "eia_608", "und"), ("subtitle", "mov_text", "fre"),
                 language=language)

    decision = analyze_file(*film, asking, has_faststart=True)

    assert (_asked(decision), decision.reason) == (questions, LEFT.format(CAPTIONS))
    answered = analyze_file(*film, asking, has_faststart=True,
                            subtitle_language_overrides={2: "ger"})
    assert answered.reason == "Remove 2 subtitle tracks"


def test_no_file_is_named_for_a_subtitle_that_is_not_extracted_yet(asking):
    """An answer renames the file its question names. While nothing has been
    extracted, one with that name is the user's own."""
    text = ("subtitle", "mov_text", "und")
    named = analyze_file(*_film(text), asking, has_faststart=True).subtitle_language_mismatches
    assert named[0]["extracted_path"], "no file named even without the captions"

    decision = analyze_file(*_film(text, ("subtitle", "eia_608", "und")), asking,
                            has_faststart=True)

    assert decision.subtitle_language_mismatches == [
        {"stream_index": 2, "language": "und", "extracted_path": None},
        {"stream_index": 3, "language": "und", "extracted_path": None}]


# ── Real files ───────────────────────────────────────────────────────────────

@needs_ffmpeg
def test_a_scan_leaves_the_file_as_it_is(rig):
    from app.core import scanner
    from app.database.models import QueueItem

    film = finished(_mp4(rig.library / "Film.mp4", captions="eng"))
    before = film.read_bytes()
    with rig.Session() as db:
        assert scanner.queue_single_file(db, str(film)) is None
        assert [(q.status, q.reason) for q in db.query(QueueItem)] == [
            ("skipped", LEFT.format(CAPTIONS))]
    assert film.read_bytes() == before


@needs_ffmpeg
def test_a_job_removes_captions_that_are_not_kept(rig, caplog):
    """Without a revert point, as none could give them back, and the log says
    so."""
    from app.database.models import AppSetting, QueueItem, RevertPoint

    film = finished(_mp4(rig.library / "Film.mp4", captions="fra"))
    assert _codecs(film) == ["h264", "aac", "eia_608"]
    with rig.Session() as db:
        db.merge(AppSetting(key="keep_subtitle_languages", value='["eng"]'))
        db.commit()

    _run_job(rig, film)

    with rig.Session() as db:
        assert [(q.status, q.error_message) for q in db.query(QueueItem)] == [("success", None)]
        assert db.query(RevertPoint).count() == 0
    assert _codecs(film) == ["h264", "aac"]
    assert (f"FFmpeg cannot write {CAPTIONS} into an MP4, so the original cannot be put back."
            in caplog.text)


# ── AC3 Forge ────────────────────────────────────────────────────────────────

def _refused(what):
    return (f"FFmpeg cannot write {what} into an MP4, so AC3 Forge leaves this file as it is. "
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
                ("captions", "mp4", "subtitle", "eia_608"),
                ("prores", "mp4", "video", "prores"),
                ("text", "mp4", "subtitle", "mov_text"),
                ("matroska", "mkv", "subtitle", "subrip"),
                ("no container", None, "subtitle", "eia_608")], 1):
            db.add(MediaFile(id=n, path=f"/m/{name}", filename=name, directory="/m", size=100,
                             mtime=1.0, container=container))
            db.add(Track(file_id=n, stream_index=1, track_type="audio", codec="aac", channels=6,
                         channel_layout="5.1", language="eng", is_default=True))
            db.add(Track(file_id=n, stream_index=2, track_type=kind, codec=codec, language="eng"))
        db.commit()
        yield db


def test_forge_does_not_offer_one(films):
    from app.core.forge import get_candidates

    found = get_candidates(films)

    assert sorted(item["filename"] for item in found["items"]) == [
        "matroska", "no container", "text"]
    assert found["total"] == 3


@pytest.mark.parametrize("name, what", [("captions", CAPTIONS), ("prores", "prores video")])
def test_forge_refuses_one_that_is_queued(films, name, what):
    from app.api.routes.forge import QueueForgeRequest, add_to_queue
    from app.database.models import Ac3ForgeJob, MediaFile

    file_id = films.query(MediaFile).filter_by(filename=name).one().id

    with pytest.raises(HTTPException) as refused:
        add_to_queue(QueueForgeRequest(file_id=file_id), films)

    assert (refused.value.status_code, refused.value.detail) == (400, _refused(what))
    assert films.query(Ac3ForgeJob).count() == 0


@needs_ffmpeg
def test_forge_refuses_one_queued_before_in_its_turn(rig, monkeypatch):
    """Queued by a version that took them, and run by this one."""
    from app.core import scanner
    from app.database.models import Ac3ForgeJob, MediaFile

    film = finished(_mp4(rig.library / "Film.mp4", captions="eng", channels=6))
    before = film.read_bytes()
    with rig.Session() as db, monkeypatch.context() as earlier:
        earlier.setattr(rig.forge, "unwritable_in_mp4", lambda *_: [])
        scanner.scan_library(db, [str(rig.library)], force_probe=True)
        job_id = rig.forge.queue_forge_job(db, db.query(MediaFile).one().id).id

    assert asyncio.run(rig.worker._process_next_forge(_WS())) is True

    with rig.Session() as db:
        job = db.get(Ac3ForgeJob, job_id)
        assert (job.status, job.error_message) == ("failed", _refused(CAPTIONS))
    assert film.read_bytes() == before
