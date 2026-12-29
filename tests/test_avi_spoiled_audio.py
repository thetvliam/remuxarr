"""
An AVI whose sound a copy would spoil is left as it is.

FFmpeg cannot copy AAC, DTS, FLAC or Vorbis from one AVI into another at the
right times (ffmpeg.spoiled_audio, which says why and what was measured).
Every AC3 Forge add to an AVI did that to its AAC 5.1, and the undo did not
bring the times back. So did a job on an AVI that stayed AVI, as one that takes
out a DivX subtitle can. Both reported success, and 60 seconds of sound then
ended after 13 in a player that reads files with FFmpeg.

Forge now offers no AVI, and refuses one that is queued, at once or in its
turn. It treats an FLV the same: Remuxarr has no muxer for one, and every add
to one failed. An AVI forged before is still undone
(test_forge_undo_identity.py). A job leaves an AVI alone that would stay AVI
with such sound, and says so in History (decision.analyze_file). One that
becomes an MP4 is converted as before: its AAC comes out right. An AVI with a
text subtitle inside is left alone whatever its sound
(test_avi_text_subtitle.py).

The first two tests pin FFmpeg, not Remuxarr: when one that copies such sound
at the right times is moved to, the first fails and the rule can go.

Verified by mutation, 23 applied, 23 killed. 19 survived the suite as it
stood (4365 tests) with two of its tests brought to the new rule: the AVI that
test_ffmpeg_command.py builds has MP3, and where test_forge_undo_identity.py
forged an AVI it forges a WMV. The four marked * were caught there already:

  • AAC, DTS, FLAC or Vorbis off the list,
    one each                                → what FFmpeg spoils, left alone
  • MP3 * or AC3 on it                      → what FFmpeg copies right, the
                                              subtitle still removed
  • the rule for every container *          → any other container
  • an AVI that converts left alone too *   → one that becomes an MP4
  • only the first audio track looked at,
    only the first kind named               → left alone, with two tracks
  • the file processed all the same         → left alone
  • the reason given to one with nothing to
    do                                      → its usual reason
  • Prefer MP4 named where the tracks, a
    kept subtitle or the file's tags keep
    it from MP4 as well, one each, or never → where it is named, and where a
                                              kept subtitle would hold the file
  • an AVI and an FLV still offered, or a
    row with no container no longer *       → what Forge offers
  • one not refused when it is queued       → the refusal when queued
  • one queued before not refused           → the refusal in its turn
  • the undo of an old add refused too      → test_forge_undo_identity.py
  • AVI or FLV off Forge's list, one each   → what Forge offers, the refusal
                                              when queued

All 23 were run again, and killed again, when an AVI with a text subtitle
inside came to be left alone whatever its sound, and the film here got a DivX
subtitle in place of an SRT.
"""
import asyncio
import subprocess

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine

from app.core.decision import analyze_file
from app.core.ffmpeg import spoiled_audio
from conftest import make_file_info, make_track
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import _WS, needs_ffmpeg

# That file's fixture: a file-backed database every session points at,
# scratch folders and an empty library. Bound by assignment: pyflakes reads an
# imported fixture as unused.
rig = _qt.rig

SECONDS = 10
NAMES = {"aac": "AAC", "dts": "DTS", "flac": "FLAC", "vorbis": "Vorbis"}
# DTS as films have it: 1509 kb/s in frames that say 1536.
ENCODERS = {"dts": ["dca", "-strict", "-2", "-b:a", "1509k"], "mp3": ["libmp3lame"],
            "vorbis": ["libvorbis"]}
LEFT = "FFmpeg cannot copy {} sound from one AVI into another at the right times, " \
       "so this one is left as it is."
TURN_ON = " Turn on ⟦Prefer MP4 Container⟧ to convert it."


# ── What FFmpeg does ─────────────────────────────────────────────────────────

def _avi(path, codec, channels=2, seconds=SECONDS):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc=size=64x36:rate=5:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=sample_rate=48000:duration={seconds}",
         "-map", "0", "-map", "1", "-c:v", "mpeg4", "-ac", str(channels),
         "-c:a", *ENCODERS.get(codec, [codec]), str(path)], check=True)
    return path


def _sound_ends_after_a_copy(tmp_path, codec, channels):
    """When the last packet of its sound is played, in an AVI copied from an
    AVI with ten seconds of it."""
    copy, film = tmp_path / "copy.avi", _avi(tmp_path / "a.avi", codec, channels)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(film),
                    "-map", "0", "-c", "copy", str(copy)], check=True)
    times = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pts_time",
         "-of", "csv=p=0", str(copy)], capture_output=True, text=True, check=True).stdout.split()
    return float(times[-1])


@needs_ffmpeg
@pytest.mark.parametrize("codec, channels", [("aac", 6), ("aac", 2), ("dts", 6), ("flac", 2),
                                             ("vorbis", 2)])
def test_ffmpeg_spoils_the_times_of_these(tmp_path, codec, channels):
    assert abs(_sound_ends_after_a_copy(tmp_path, codec, channels) - SECONDS) > 0.15
    assert spoiled_audio("avi", [{"codec": codec}]) == [NAMES[codec]]


@needs_ffmpeg
@pytest.mark.parametrize("codec", ["mp3", "ac3", "mp2", "pcm_s16le", "wmav2"])
def test_ffmpeg_copies_the_usual_ones_right(tmp_path, codec):
    assert abs(_sound_ends_after_a_copy(tmp_path, codec, 2) - SECONDS) < 0.07
    assert spoiled_audio("avi", [{"codec": codec}]) == []


# ── A job ────────────────────────────────────────────────────────────────────

# An untagged subtitle counts as English and is not kept, which takes a DivX
# subtitle out of an AVI, whose tracks have no language of their own. The one
# other job known to write an AVI from an AVI removes an audio track whose
# language was answered while the file was still to become an MP4.
@pytest.fixture
def settings(settings):
    settings.update(fix_undefined_language="always_fix", undefined_language_value="eng",
                    keep_subtitle_languages=["jpn"], image_subtitle_handling="always_remove")
    return settings


def _film(*audio, container="avi", video="mpeg4", subtitles=1):
    """A film with DivX subtitles."""
    tracks = [make_track(stream_index=0, track_type="video", codec=video)]
    for kind, codecs in (("audio", audio), ("subtitle", ["xsub"] * subtitles)):
        for codec in codecs:
            tracks.append(make_track(stream_index=len(tracks), track_type=kind, codec=codec))
    return make_file_info(path=f"/media/x/Film.{container}", container=container,
                          video_codec=video), tracks


@pytest.mark.parametrize("audio, named", [
    (["aac"], "AAC"), (["dts"], "DTS"), (["flac"], "FLAC"), (["vorbis"], "Vorbis"),
    (["mp3", "aac"], "AAC"), (["dts", "aac"], "AAC or DTS")])
def test_an_avi_that_stays_avi_with_such_sound_is_left_alone(settings, audio, named):
    """Its B-frames keep it from MP4, whatever its sound."""
    settings.update(prefer_mp4_container=True)

    decision = analyze_file(*_film(*audio, video="h264"), settings, has_untimed_bframes=True)

    assert (decision.should_process, decision.actions, decision.reason) == (
        False, [], LEFT.format(named))


@pytest.mark.parametrize("codec", ["mp3", "ac3"])
def test_with_other_sound_its_subtitle_is_still_removed(settings, codec):
    settings.update(prefer_mp4_container=True)

    decision = analyze_file(*_film(codec, video="h264"), settings, has_untimed_bframes=True)

    assert (decision.should_process, decision.target_container) == (True, "avi")
    assert decision.reason == "Remove 1 subtitle track"


def test_one_that_becomes_an_mp4_is_still_converted(settings):
    settings.update(prefer_mp4_container=True)

    decision = analyze_file(*_film("aac"), settings, has_untimed_bframes=False)

    assert (decision.should_process, decision.target_container) == (True, "mp4")


@pytest.mark.parametrize("container", ["mkv", "ts", "wmv"])
def test_any_other_container_is_still_processed(settings, container):
    settings.update(prefer_mp4_container=False)

    decision = analyze_file(*_film("aac", container=container), settings)

    assert (decision.should_process, decision.target_container) == (True, container)


@pytest.mark.parametrize("film, facts, bframes, hint", [
    (_film("aac"), {}, False, TURN_ON),
    # Each of these would stay an AVI, or be left alone, with the setting on.
    (_film("dts"), {}, False, ""),
    (_film("aac", video="h264"), {}, True, ""),
    (_film("aac"), {"mp4_lost_tags": ["IMDB"]}, False, ""),
], ids=["the setting alone", "sound", "B-frames", "its tags"])
def test_prefer_mp4_is_named_only_where_it_would_convert_the_file(
        settings, film, facts, bframes, hint):
    settings.update(prefer_mp4_container=False)
    file_info, tracks = film

    decision = analyze_file({**file_info, **facts}, tracks, settings, has_untimed_bframes=bframes)

    named = "DTS" if tracks[1]["codec"] == "dts" else "AAC"
    assert (decision.should_process, decision.reason) == (False, LEFT.format(named) + hint)


def test_nor_is_it_named_where_a_kept_subtitle_would_still_hold_the_file(settings):
    """The German track goes, and the DivX subtitle stays."""
    settings.update(prefer_mp4_container=False, keep_audio_languages=["eng"],
                    keep_default_audio=False, keep_subtitle_languages=["eng"])

    decision = analyze_file(*_film("aac", "aac"), settings,
                            audio_language_overrides={2: "ger"})

    assert (decision.should_process, decision.reason) == (False, LEFT.format("AAC"))


def test_one_with_nothing_to_do_gives_its_usual_reason(settings):
    settings.update(prefer_mp4_container=False)

    decision = analyze_file(*_film("aac", subtitles=0), settings)

    assert decision.reason == "File already meets all configured criteria — no changes needed."


# ── AC3 Forge ────────────────────────────────────────────────────────────────

REFUSED = {"avi": "FFmpeg cannot copy AAC sound from one AVI into another at the right times, "
                  "so AC3 Forge leaves this file as it is. It was not changed.",
           "flv": "Remuxarr cannot write FLV files, so AC3 Forge leaves this file as it is. "
                  "It was not changed."}


@pytest.fixture
def films():
    """One file with AAC 5.1 in each container Remuxarr reads, and one whose
    row holds no container."""
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, MediaFile, Track
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(
        create_engine("sqlite://", connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        for n, container in enumerate(["avi", "flv", "mkv", "mp4", "ts", "wmv", None], 1):
            db.add(MediaFile(id=n, path=f"/m/{container}.x", filename=f"{container}.x",
                             directory="/m", size=100, mtime=1.0, container=container))
            db.add(Track(file_id=n, stream_index=1, track_type="audio", codec="aac",
                         channels=6, channel_layout="5.1", language="und", is_default=True))
        db.commit()
        yield db


def test_forge_offers_neither_an_avi_nor_an_flv(films):
    from app.core.forge import get_candidates

    found = get_candidates(films)

    assert sorted(item["filename"] for item in found["items"]) == [
        "None.x", "mkv.x", "mp4.x", "ts.x", "wmv.x"]
    assert found["total"] == 5


@pytest.mark.parametrize("container", REFUSED)
def test_forge_refuses_one_that_is_queued(films, container):
    from app.api.routes.forge import QueueForgeRequest, add_to_queue
    from app.database.models import Ac3ForgeJob, MediaFile

    file_id = films.query(MediaFile).filter_by(container=container).one().id

    with pytest.raises(HTTPException) as refused:
        add_to_queue(QueueForgeRequest(file_id=file_id), films)

    assert (refused.value.status_code, refused.value.detail) == (400, REFUSED[container])
    assert films.query(Ac3ForgeJob).count() == 0


@needs_ffmpeg
def test_forge_refuses_one_queued_before_in_its_turn(rig, monkeypatch):
    """Queued by a version that took AVIs, and run by this one."""
    from app.core import scanner
    from app.database.models import Ac3ForgeJob, MediaFile

    film = finished(_avi(rig.library / "Film.avi", "aac", channels=6, seconds=1))
    before = film.read_bytes()
    with rig.Session() as db, monkeypatch.context() as earlier:
        earlier.setattr(rig.forge, "_NO_ADD", {})
        scanner.scan_library(db, [str(rig.library)], force_probe=True)
        job_id = rig.forge.queue_forge_job(db, db.query(MediaFile).one().id).id

    assert asyncio.run(rig.worker._process_next_forge(_WS())) is True

    with rig.Session() as db:
        job = db.get(Ac3ForgeJob, job_id)
        assert (job.status, job.error_message) == ("failed", REFUSED["avi"])
    assert film.read_bytes() == before
