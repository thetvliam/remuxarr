"""
A revert gives audio back the encoder delay an MP4 lost.

An encoder puts start-up samples before the sound, and a Matroska track says
how long they last (CodecDelay), for a player to skip them. An MP4 keeps that
in its edit list, which FFmpeg does not carry back into a Matroska. So a
Matroska converted to MP4 and reverted played them: 23 ms of FFmpeg's AAC at
44.1 kHz before the film, 6 ms of its AC-3, with the whole file stored that
much later. It was accepted, and in the README, from before a revert wrote
anything back with mkvpropedit (PARKED 92).

A point now records each track's delay (mkvtoolnix.matroska_record). A revert
has FFmpeg move the audio later by it and mkvpropedit mark it
(ffmpeg.lost_encoder_delays says when), and stops if it cannot be marked, as
audio moved and not marked would play late.

Verified by mutation, 13 applied, 13 killed, each surviving the whole suite as
it stood (3875 tests) first:

  • the delay not read, or not recorded in
    the point                               → everything that comes back
  • the audio marked and not moved, or
    moved and not marked                    → comes back as it was, audio
                                              stored first, the later job
  • another stream moved                    → comes back as it was, the
                                              later job
  • a track that kept its delay moved       → the file that stayed
                                              Matroska, the dropped track
  • the sidecar not looked at               → the later job
  • a file nothing could read taken for one
    with no delay                           → not guessed at
  • tried without the tools, or without
    mkvmerge                                → comes back as before
  • going on unmarked: no mkvpropedit by
    then, tracks numbered differently, a
    restored file that cannot be read       → a mark that cannot be made,
                                              and stops the revert, a case
                                              each
"""
import asyncio
import json
import shutil
import subprocess

import pytest

from app.config import settings as app_settings
from app.core import mkvtoolnix as mkv
from app.core import revert_restore
from app.core.ffmpeg import RestoreLayout, lost_encoder_delays
from app.core.probe import ProbeError, probe_file
from app.database.models import RevertPoint
from tests import test_revert_timing as _rt

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe", "mkvmerge", "mkvextract", "mkvpropedit")),
    reason="needs FFmpeg and MKVToolNix")

# That file's: a revert volume, a database, and the steps of a job.
rig = _rt.rig

TO_MP4 = ["-c", "copy", "-f", "mp4"]
TO_MKV = ["-c", "copy", "-f", "matroska"]


def _original(rig, *codecs):
    """A Matroska of video and a tone in each codec, as FFmpeg writes one."""
    args = [*_rt._VIDEO, *(a for n in range(len(codecs)) for a in _rt._tone(440 + 110 * n))]
    args += [a for n in range(len(codecs) + 1) for a in ("-map", str(n))] + _rt._ENCODE
    for n, codec in enumerate(codecs):
        args += [f"-c:a:{n}", codec]
    rig.original("Film.mkv", *args)


def _padding(path):
    return [s.get("initial_padding") for s in probe_file(str(path))["streams"]
            if s["codec_type"] == "audio"]


def _samples(path, track):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:a:{track}",
                           "-f", "s16le", "-"], capture_output=True, check=True).stdout


def _assert_as_it_was(rig, tracks):
    """Every stream at its own time, by the clock and not only against the
    video, the same delays marked, and the same samples to hear."""
    before, after = _rt._packet_times(rig.pristine), _rt._packet_times(rig.path)
    assert before.keys() == after.keys()
    for index, times in before.items():
        assert after[index][0] == pytest.approx(times[0], abs=_rt.TOLERANCE)
    assert _padding(rig.path) == _padding(rig.pristine)
    for track in range(tracks):
        assert _samples(rig.path, track) == _samples(rig.pristine, track)


def _point(rig):
    rig.db.expire_all()
    return rig.db.query(RevertPoint).one()


def _restore(rig):
    return asyncio.run(revert_restore.restore_revert_point(_point(rig).id))


# ── What comes back ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("codec, dropped, padding", [
    ("aac", "ac3", [1024, 256]), ("ac3", "aac", [256, 1024]), ("eac3", "aac", [256, 1024])],
    ids=["AAC", "AC-3", "E-AC-3"])
def test_audio_kept_in_an_mp4_comes_back_as_it_was(rig, codec, dropped, padding):
    """
    Beside a track the job dropped, which the sidecar held as it was. The
    two differ in codec: capture could not tell two alike apart and stored
    both, and the kept one then never came from the MP4.
    """
    _original(rig, codec, dropped)
    assert _padding(rig.path) == padding

    rig.job("-map", "0:0", "-map", "0:1", *TO_MP4)
    assert _padding(rig.path) == [0]
    assert _padding(_point(rig).sidecar_path) == padding[1:]
    rig.revert()

    _assert_as_it_was(rig, tracks=2)


def test_with_the_audio_stored_before_the_video(rig):
    """The stream that places the file (ffmpeg.alignment_offsets) is then one
    that is moved."""
    rig.original("Film.mkv", *_rt._VIDEO, *_rt._tone(440), "-map", "1", "-map", "0",
                 *_rt._ENCODE, "-c:a", "aac")

    rig.job("-map", "0", *TO_MP4)
    rig.revert()

    _assert_as_it_was(rig, tracks=1)


def test_a_track_a_later_job_dropped_from_the_mp4(rig):
    """Its sidecar is a Matroska cut from the MP4, with nothing marked
    either."""
    _original(rig, "aac", "ac3")

    rig.job("-map", "0", *TO_MP4)
    rig.job("-map", "0:0", "-map", "0:1", *TO_MP4)
    assert _padding(_point(rig).sidecar_path) == [0]
    rig.revert()

    _assert_as_it_was(rig, tracks=2)


def test_a_file_that_stayed_matroska_is_not_moved(rig):
    _original(rig, "aac", "ac3")

    rig.job("-map", "0:0", "-map", "0:1", *TO_MKV)
    assert _padding(rig.path) == [1024]
    rig.revert()

    _assert_as_it_was(rig, tracks=2)


@pytest.mark.parametrize("codec, padding", [("libmp3lame", 1105), ("libopus", 312)])
def test_an_mp3_or_opus_track_still_plays_its_last_padding(rig, codec, padding):
    """
    Pins FFmpeg, for docs/reverting.md. Both also mark padding to drop from their
    last packet (DiscardPadding), which the MP4 loses, so there is nothing
    to give back: the same samples, and then less than a packet more.
    """
    _original(rig, codec)

    rig.job("-map", "0", *TO_MP4)
    rig.revert()

    assert _padding(rig.path) == _padding(rig.pristine) == [padding]
    before, after = _samples(rig.pristine, 0), _samples(rig.path, 0)
    assert after[:len(before)] == before
    assert 0 < (len(after) - len(before)) / 2 < 1152


# ── Where it cannot be ───────────────────────────────────────────────────────

def _forget_delays(rig):
    """Make the point one from before the delay was recorded."""
    point = _point(rig)
    manifest = json.loads(point.manifest)
    assert [s.pop("codec_delay", None) is not None for s in manifest["streams"]] == [False, True]
    point.manifest = json.dumps(manifest)
    rig.db.commit()


@pytest.mark.parametrize("missing", ["an older point", "MKVPROPEDIT_PATH", "MKVMERGE_PATH"])
def test_without_what_it_takes_the_audio_comes_back_as_before(rig, monkeypatch, missing):
    """In time with the film after its start-up samples, which it plays."""
    _original(rig, "aac")
    rig.job("-map", "0", *TO_MP4)
    if missing == "an older point":
        _forget_delays(rig)
    else:
        monkeypatch.setattr(app_settings, missing, str(rig.tmp / "gone"))

    assert rig.revert() == []

    assert _padding(rig.path) == [0]


@pytest.mark.parametrize("why", ["numbered differently", "unreadable"])
def test_audio_that_cannot_be_marked_stops_the_revert(rig, monkeypatch, why):
    _original(rig, "aac")
    rig.job("-map", "0", *TO_MP4)
    processed = rig.path.read_bytes()
    if why == "numbered differently":
        monkeypatch.setattr(mkv, "_tracks_as_probed", lambda *_: None)
    else:
        def probe(path, *args):
            if path.endswith(".remuxarr_tmp"):
                raise ProbeError("simulated")
            return probe_file(path, *args)
        monkeypatch.setattr(revert_restore, "probe_file", probe)

    outcome = _restore(rig)

    assert not outcome.success
    assert outcome.error.endswith("Nothing was changed.")
    assert rig.path.read_bytes() == processed
    assert _point(rig) is not None


def test_a_mark_that_cannot_be_made_is_said(tmp_path, monkeypatch):
    """mkvpropedit gone between the look for it and the write."""
    monkeypatch.setattr(app_settings, "MKVPROPEDIT_PATH", str(tmp_path / "gone"))
    record = mkv.RecordToWrite({}, None, None, None, None, None)

    assert mkv.write_matroska_record("/x/Film.mkv", {}, record) is None
    assert "could not be marked" in mkv.write_matroska_record(
        "/x/Film.mkv", {}, record._replace(codec_delays={1: 23219955}))


def test_a_file_nothing_could_read_is_not_guessed_at():
    """Its audio may still have the delay."""
    layout = RestoreLayout("matroska", [({"codec_delay": 5}, (0, 1)), ({"codec_delay": 7}, (1, 0)),
                                        ({}, (1, 1))], [])
    read = {"streams": [{"index": 0}, {"index": 1}]}

    assert lost_encoder_delays(layout, {0: read, 1: read}) == {0: 5, 1: 7}
    assert lost_encoder_delays(layout, {0: read, 1: None}) == {0: 5}
    assert lost_encoder_delays(layout, {0: None, 1: read}) == {1: 7}
