"""
A file with an encrypted track is left as it is, by a job and by AC3 Forge.

FFmpeg copies an encrypted MP4's packets as they are and writes none of what says
how to decrypt them. A job on one counted as a success, and its key opened the
file no longer. Seen in the real app with films encrypted here under a key made
up for it, by FFmpeg and by GPAC's MP4Box (cenc and cbcs): with the key, the
original played without an error and what the job left gave 68 to 2239, and no
fewer after a revert. A Matroska and a TS lost what says so as well.

encrypted.py finds such tracks, and each is stored with the codec "encrypted".
The MP4s here are FFmpeg's, or boxes put together where it writes none of the
kind. The Matroska and the TS are FFmpeg's with the sign written over what it
put there, which is all that is read of it.

Verified by mutation, 29 applied, 29 killed. No test of the suite as it stood has
such a file. Six that read or find too much were run against all 4843 of it
together, in a copy that wrote down each track it took for encrypted: every test
passed, and nothing was written. So the other 23, which only matter where there is
such a track, could not be seen there either.

Finding them:

  • the standard's names, or iTunes', missing    → each by itself
  • a name looked for anywhere in an entry's     → what is no encrypted track
  • only a track's first entry looked at, a
    header of version 1 read as one of 0, a
    track matched by its place in the file       → by its number
  • what comes before the entries not passed
    over                                         → most
  • every index read, not only the first         → what is no encrypted track
  • one encrypted track taken for all            → each by itself
  • a file that cannot be read an error          → a missing file
  • boxes looked for in any container            → no other container
  • a Matroska's key number not looked for, or
    in capitals too                              → a Matroska, its copy
  • a TS's types not looked for, one of the
    five missing, or looked for anywhere         → a TS, another container
  • not looked for when a file is probed, or
    the track's own codec stored all the same    → most

And the rest:

  • no rule in the plan                          → left as it is, and more
  • every track has to be encrypted, or only
    the picture counts                           → one track is enough
  • Forge offers one, or takes one into its
    queue                                        → does not offer one
  • a waiting add runs, or a waiting undo alone  → queued by an earlier version
"""
import asyncio
import logging
import random
import shutil
import subprocess

import pytest

from app.core import encrypted, scanner
from app.core.decision import analyze_file
from app.core.probe import extract_tracks, probe_file
from conftest import make_file_info, make_track
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import _WS, needs_ffmpeg
from tests.test_unlabelled_tracks import _rows, _run_next, _set

rig = _qt.rig

WHY = ("This file is encrypted, in whole or in part, and writing it again would lose what it "
       "takes to decrypt it")
LEFT = f"{WHY}, so this one is left as it is."
REFUSED = f"{WHY}, so AC3 Forge leaves this file as it is. It was not changed."

KEY, KEY_ID = "00112233445566778899aabbccddeeff", "0f0e0d0c0b0a09080706050403020100"
CENC = ["-encryption_scheme", "cenc-aes-ctr", "-encryption_key", KEY, "-encryption_kid", KEY_ID]


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    """H.264 with English AAC 5.1 and German AAC stereo, in an MP4."""
    path = tmp_path_factory.mktemp("film") / "plain.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=3",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
            "-map", "0:v", "-map", "1:a", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac:a:0", "6", "-ac:a:1", "2",
            "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=ger", path)
    return path


def _encrypted(film, path, *more):
    _ffmpeg("-i", film, "-map", "0", "-c", "copy", *more, *CENC, path)
    return path


def _renamed(film, path, old, new, *, encrypt=False):
    """The MP4 with every sample entry of one name given another. Encrypted
    first and a name taken back, one with only its other tracks encrypted."""
    data = (_encrypted(film, path) if encrypt else film).read_bytes()
    table = data.index(b"moov")
    assert old in data[table:], "fixture"
    path.write_bytes(data[:table] + data[table:].replace(old, new))
    return path


def _matroska(film, path, which=range(3)):
    """
    `film` in a Matroska whose header says that these tracks are encrypted. Each
    is written with a name as long as what says so, which then takes its place.
    """
    method = bytes.fromhex("5031 8100 5032 8101 5033 8101 5035 97 47e1 8105 47e2 90" + KEY_ID)
    says = b"\x62\x40" + bytes([0x80 | len(method)]) + method
    names = {n: chr(ord("A") + n) * len(says) for n in which}
    _ffmpeg("-i", film, "-map", "0", "-c", "copy", "-write_crc32", "0",
            *(arg for n, name in names.items() for arg in (f"-metadata:s:{n}", f"title={name}")), path)
    data = path.read_bytes()
    for name in names.values():
        title = b"\x53\x6e" + bytes([0x80 | len(says)]) + name.encode()
        assert data.count(title) == 1, "fixture"
        data = data.replace(title, b"\x6d\x80" + bytes([0x80 | len(says)]) + says)
    path.write_bytes(data)
    return path


def _codecs(path):
    return [track["codec"] for track in extract_tracks(probe_file(str(path)))]


# ── An MP4 ───────────────────────────────────────────────────────────────────

ALL = ["encrypted"] * 3


@needs_ffmpeg
@pytest.mark.parametrize("name, more", [
    ("Film.mp4", []),
    ("Film.mp4", ["-movflags", "+faststart"]),
    ("Film.mp4", ["-movflags", "+frag_keyframe+empty_moov"]),
    ("Film.m4v", ["-f", "mp4"]),
    ("Film.mov", []),
], ids=["index last", "index first", "in fragments", "m4v", "QuickTime"])
def test_an_encrypted_mp4_is_told_apart(film, tmp_path, name, more):
    """ffprobe takes every track of it for what it is once decrypted."""
    path = _encrypted(film, tmp_path / name, *more)

    assert [s["codec_name"] for s in probe_file(str(path))["streams"]] == ["h264", "aac", "aac"]
    assert _codecs(path) == ALL
    assert _codecs(film) == ["h264", "aac", "aac"]


@needs_ffmpeg
@pytest.mark.parametrize("old, new, encrypt, codecs", [
    (b"enca", b"mp4a", True, ["encrypted", "aac", "aac"]),
    (b"encv", b"avc1", True, ["h264", "encrypted", "encrypted"]),
    (b"avc1", b"drmi", False, ["encrypted", "aac", "aac"]),
    (b"mp4a", b"drms", False, ["h264", "encrypted", "encrypted"]),
], ids=["the picture", "the sound", "iTunes' picture", "iTunes' sound"])
def test_each_track_is_told_apart_by_itself(film, tmp_path, old, new, encrypt, codecs):
    path = _renamed(film, tmp_path / "Film.mp4", old, new, encrypt=encrypt)

    assert _codecs(path) == codecs


@needs_ffmpeg
def test_ffmpeg_copies_one_without_what_its_key_needs(film, tmp_path):
    """Why one is left as it is. Should FFmpeg keep it one day, this says so."""
    source = _encrypted(film, tmp_path / "Film.mp4")

    _ffmpeg("-i", source, "-map", "0", "-c", "copy", tmp_path / "copy.mp4")

    boxes = [b"encv", b"enca", b"sinf", b"senc"]
    assert [box in source.read_bytes() for box in boxes] == [True] * 4
    assert [box in (tmp_path / "copy.mp4").read_bytes() for box in boxes] == [False] * 4


def _box(kind, *inside):
    body = b"".join(inside)
    return (len(body) + 8).to_bytes(4) + kind + body


def _track(number, *entries, version=0):
    header = bytes([version, 0, 0, 1]) + bytes(16 if version else 8) + number.to_bytes(4) + bytes(68)
    table = bytes(4) + len(entries).to_bytes(4) + b"".join(_box(e, bytes(20)) for e in entries)
    return _box(b"trak", _box(b"tkhd", header), _box(b"mdia", _box(b"mdhd", bytes(24)), _box(
        b"minf", _box(b"vmhd", bytes(12)), _box(b"stbl", _box(b"stsd", table), _box(b"stts", bytes(8))))))


def _marked(path, *numbers, formats="mov,mp4,m4a,3gp,3g2,mj2"):
    """The numbers of those of these tracks that are found to be encrypted."""
    streams = [{"index": i, "id": hex(number)} for i, number in enumerate(numbers)]
    encrypted.mark_encrypted({"format": {"format_name": formats}, "streams": streams}, str(path))
    return [int(s["id"], 16) for s in streams if s.get("encrypted")]


START, MEDIA = _box(b"ftyp", b"isom" + bytes(4)), _box(b"mdat", bytes(50))


def test_a_track_is_found_by_its_number_not_its_place(tmp_path):
    """And by any of its entries: the start of a film is often left in the clear."""
    (tmp_path / "Film.mp4").write_bytes(START + MEDIA + _box(
        b"moov", _box(b"mvhd", bytes(100)), _track(9, b"avc1"), _track(300, b"avc1", b"encv"),
        _track(2, b"enca", version=1), _track(5, b"tx3g"), _track(4, b"enct")))

    assert _marked(tmp_path / "Film.mp4", 2, 4, 5, 9, 300) == [2, 4, 300]


@pytest.mark.parametrize("parts", [
    [START, MEDIA],
    [START, _box(b"moov", _track(1, b"avc1", b"mp4v", b"hvc1", b"dvh1", b"mp4a"))],
    [START, _box(b"moov", _track(1)), MEDIA],
    [START, _box(b"moov", _box(b"udta", _track(1, b"encv")), _track(1, b"avc1", b"\xa9enc"))],
    [START, _box(b"moov", _track(1, b"avc1")), _box(b"moov", _track(1, b"encv"))],
], ids=["no index", "ordinary names", "no entry", "a name elsewhere", "a second index"])
def test_what_is_no_encrypted_track(tmp_path, parts):
    """A player reads the first index too."""
    (tmp_path / "Film.mp4").write_bytes(b"".join(parts))

    assert _marked(tmp_path / "Film.mp4", 1) == []


def test_no_other_container_is_read_for_boxes(tmp_path, monkeypatch):
    monkeypatch.setattr(encrypted, "_mp4_tracks", lambda _path: pytest.fail("read"))

    assert _marked(tmp_path / "Film.mkv", 1, formats="matroska,webm") == []


def test_a_damaged_or_missing_file_is_no_error(tmp_path, caplog):
    """Any byte wrong, or the file cut anywhere, and nothing is raised."""
    path, chance = tmp_path / "Film.mp4", random.Random(127)
    whole = START + _box(b"moov", _track(1, b"encv"), _track(2, b"enca", version=1))
    for _ in range(3000):
        data = bytearray(whole[:chance.randrange(len(whole) + 1)] if chance.random() < .3 else whole)
        for _ in range(chance.randrange(1, 9)):
            if data:
                data[chance.randrange(len(data))] = chance.randrange(256)
        path.write_bytes(data)
        _marked(path, 1, 2)
    assert not caplog.records

    assert _marked(tmp_path / "gone.mp4", 1) == []
    assert [r.levelno for r in caplog.records] == [logging.WARNING]


# ── A Matroska and a TS ──────────────────────────────────────────────────────

@needs_ffmpeg
def test_an_encrypted_matroska_is_told_apart(film, tmp_path):
    assert _codecs(_matroska(film, tmp_path / "Film.mkv")) == ALL
    assert _codecs(_matroska(film, tmp_path / "Sound.mkv", which=[1])) == ["h264", "encrypted", "aac"]


@needs_ffmpeg
def test_a_copy_that_is_not_encrypted_any_more_is_not_taken_for_one(film, tmp_path):
    """FFmpeg writes the key's number into its copy as a tag."""
    _ffmpeg("-i", _matroska(film, tmp_path / "Film.mkv"), "-map", "0", "-c", "copy",
            tmp_path / "copy.mkv")

    tags = [s["tags"] for s in probe_file(str(tmp_path / "copy.mkv"))["streams"]]
    assert all("ENC_KEY_ID" in t for t in tags)
    assert _codecs(tmp_path / "copy.mkv") == ["h264", "aac", "aac"]


def _checksum(table):
    value = 0xFFFFFFFF
    for byte in table:
        value ^= byte << 24
        for _ in range(8):
            value = (value << 1 ^ 0x04C11DB7 * (value >> 31)) & 0xFFFFFFFF
    return value.to_bytes(4)


@needs_ffmpeg
@pytest.mark.parametrize("described", [True, False], ids=["as Apple has it", "by its types alone"])
def test_a_ts_that_hls_encrypted_is_told_apart(film, tmp_path, described):
    """One track of each kind HLS has a type for, and one in the clear."""
    path = tmp_path / "Film.ts"
    _ffmpeg("-i", film, *"-map 0:0 -map 0:1 -map 0:1 -map 0:1 -map 0:1 -c copy -c:a:1 ac3 -c:a:2 eac3 "
            "-c:a:3 mp2 -ac:a:3 2".split(), "-f", "mpegts", path)
    assert _codecs(path) == ["h264", "aac", "ac3", "eac3", "mp2"]
    data = bytearray(path.read_bytes())
    types = {0x1B: 0xDB, 0x0F: 0xCF, 0x81: 0xC1, 0x87: 0xC2}
    for at in range(0, len(data), 188):
        if data[at + 1] & 0x1F != 0x10 or data[at + 2]:      # the table of tracks, PID 0x1000
            continue
        table = data[at + 5:at + 188]
        listed, track = b"", 12
        while track < 3 + int.from_bytes(table[1:3]) % 0x1000 - 4:
            kind, after = table[track], track + 5 + int.from_bytes(table[track + 3:track + 5]) % 0x1000
            said = (b"\x05\x08apad\0\0\0\0" if described and kind in types and kind != 0x1B else b"")
            listed += (bytes([types.get(kind, kind)]) + table[track + 1:track + 3]
                       + (0xF000 | len(said)).to_bytes(2) + said)
            track = after
        new = table[:1] + (0xB000 | 9 + len(listed) + 4).to_bytes(2) + table[3:12] + listed
        data[at + 5:at + 188] = (new + _checksum(new)).ljust(183, b"\xff")
    path.write_bytes(data)

    assert _codecs(path) == ["encrypted"] * 4 + ["mp2"]


def test_those_types_mean_nothing_in_another_container(tmp_path):
    streams = [{"index": 0, "codec_tag": "0x00db"}]
    encrypted.mark_encrypted({"format": {"format_name": "avi"}, "streams": streams}, "/media/x/Film.avi")

    assert streams == [{"index": 0, "codec_tag": "0x00db"}]


# ── What is decided ──────────────────────────────────────────────────────────

def _decide(settings, container="mkv", *more, picture="encrypted", sound="aac", language="eng"):
    tracks = [make_track(stream_index=0, track_type="video", codec=picture),
              make_track(stream_index=1, track_type="audio", codec=sound, language=language,
                         is_default=True)]
    for kind, codec, its_language in more:
        tracks.append(make_track(stream_index=len(tracks), track_type=kind, codec=codec,
                                 language=its_language))
    return analyze_file(make_file_info(path=f"/media/x/Film.{container}", container=container,
                                       video_codec=picture), tracks, settings, has_faststart=False)


GERMAN = ("audio", "aac", "ger")


@pytest.mark.parametrize("prefer_mp4", [True, False])
@pytest.mark.parametrize("container", ["mp4", "mkv", "ts"])
def test_one_is_left_as_it_is_whatever_a_job_was_for(settings, container, prefer_mp4):
    settings.update(prefer_mp4_container=prefer_mp4, keep_default_audio=False)
    assert _decide(settings, container, GERMAN, picture="h264").should_process, "nothing to do anyway"

    decision = _decide(settings, container, GERMAN)

    assert (decision.should_process, decision.actions, decision.reason) == (False, [], LEFT)


def test_one_track_is_enough_even_one_to_be_removed(settings):
    """A revert could not put it back."""
    settings.update(keep_default_audio=False)
    german = ("audio", "encrypted", "ger")

    assert _decide(settings, "mkv", german, picture="h264").reason == LEFT


def test_one_with_nothing_to_do_says_so_too(settings):
    settings.update(prefer_mp4_container=False)
    assert _decide(settings, picture="h264").reason.startswith("File already meets")

    assert _decide(settings).reason == LEFT


def test_nothing_is_asked_about_one(settings):
    settings.update(fix_undefined_language_audio="always_ask", keep_default_audio=False)
    subtitle = ("subtitle", "hdmv_pgs_subtitle", "eng")

    def asked(picture):
        return (len(_decide(settings, picture=picture, language="und").undefined_audio_flags),
                _decide(settings, "mkv", subtitle, picture=picture).is_manual_review)

    assert asked("h264") == (1, True)
    assert asked("encrypted") == (0, False)


# ── Real files ───────────────────────────────────────────────────────────────

MAKE = {"Film.mp4": _encrypted, "Film.mkv": _matroska}


@needs_ffmpeg
@pytest.mark.parametrize("name", MAKE)
@pytest.mark.parametrize("prefer_mp4", [True, False])
def test_a_scan_leaves_the_film_as_it_is(rig, film, name, prefer_mp4):
    _set(rig, prefer_mp4_container=prefer_mp4)
    path = finished(MAKE[name](film, rig.library / name))
    before = path.read_bytes()

    with rig.Session() as db:
        scanner.scan_library(db, [str(rig.library)])

    assert _rows(rig) == [("skipped", LEFT)]
    assert [p.name for p in rig.library.iterdir()] == [name] and path.read_bytes() == before


@needs_ffmpeg
@pytest.mark.parametrize("name", MAKE)
def test_a_job_queued_by_an_earlier_version_leaves_it_too(rig, film, monkeypatch, name):
    path = finished(MAKE[name](film, rig.library / name))
    before = path.read_bytes()
    with monkeypatch.context() as earlier, rig.Session() as db:
        earlier.setattr(encrypted, "mark_encrypted", lambda *_: None)
        assert scanner.queue_single_file(db, str(path)).status == "pending"

    _run_next(rig)

    assert [status for status, _ in _rows(rig)] == ["cancelled", "skipped"]
    assert _rows(rig)[1][1] == LEFT
    assert [p.name for p in rig.library.iterdir()] == [name] and path.read_bytes() == before


# ── AC3 Forge ────────────────────────────────────────────────────────────────

def _picture_only(film, path):
    """Its AAC 5.1 can be read, so an add worked, and cost the picture its key."""
    if path.suffix == ".mkv":
        return finished(_matroska(film, path, which=[0]))
    return finished(_renamed(film, path, b"enca", b"mp4a", encrypt=True))


def _forge_job(rig):
    from app.database.models import Ac3ForgeJob
    with rig.Session() as db:
        job = db.query(Ac3ForgeJob).one()
        return job.status, job.error_message


@needs_ffmpeg
@pytest.mark.parametrize("name", MAKE)
def test_forge_does_not_offer_one_and_refuses_it(rig, film, name):
    from app.database.models import MediaFile

    _picture_only(film, rig.library / name)
    shutil.copy(film, rig.library / "Other.mp4")

    with rig.Session() as db:
        scanner.scan_library(db, [str(rig.library)])
        assert [f["filename"] for f in rig.forge.get_candidates(db)["items"]] == ["Other.mp4"]
        file_id = db.query(MediaFile).filter(MediaFile.filename == name).one().id
        with pytest.raises(ValueError) as refused:
            rig.forge.queue_forge_job(db, file_id)
    assert str(refused.value) == REFUSED


@needs_ffmpeg
@pytest.mark.parametrize("name", MAKE)
@pytest.mark.parametrize("undo", [False, True], ids=["an add", "an undo"])
def test_a_forge_job_queued_by_an_earlier_version_leaves_it_too(rig, film, monkeypatch, name, undo):
    """Or one whose film an encrypted one has taken the place of."""
    from app.database.models import Ac3ForgeJob, MediaFile

    path = _picture_only(film, rig.library / name)
    before = path.read_bytes()
    with monkeypatch.context() as earlier, rig.Session() as db:
        earlier.setattr(encrypted, "mark_encrypted", lambda *_: None)
        scanner.scan_library(db, [str(rig.library)])
        job = db.get(Ac3ForgeJob, rig.forge.queue_forge_job(db, db.query(MediaFile).one().id).id)
        if undo:
            job.status, job.is_undo = "undo_pending", True
            db.commit()

    assert asyncio.run(rig.worker._process_next_forge(_WS())) is True

    assert _forge_job(rig) == ("undo_failed" if undo else "failed", REFUSED)
    assert path.read_bytes() == before
