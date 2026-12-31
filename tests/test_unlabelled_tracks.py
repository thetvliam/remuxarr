"""
A TS that holds a Blu-ray's PGS subtitles or LPCM sound without saying so is
left as it is.

Up to v2.2.6 a job on a Blu-ray's TS that stayed a TS wrote both back as data of
no known kind (test_ts_unwritable_tracks.py). They were still inside, whole, and
were the tracks the user had chosen to keep. Nothing said so any more: ffprobe
showed a data stream, so the film looked as if it had none, and its next job,
a conversion to MP4 for most, took them out for good. Seen in the real app, a
film processed by v2.2.6 and re-checked by v2.2.7. The job counted as a success,
the log said nothing, and with revert points on it had none.

unlabelled_tracks.py finds them by what their packets hold. The films here are
written by FFmpeg where it matters what FFmpeg writes, and put together packet
by packet where it does not. The reader was also run over 303 captures of real
broadcasts (TSDuck's test repository), and named nothing in any of them.

Verified by mutation, 46 applied, 46 killed. No test of the suite as it stood
had such a film: a copy of the code that wrote down each time one was found,
under all 4768, wrote nothing. Five that change what is read of any TS were run
against that suite as well, together, and passed it.

The reader:

  • a segment's type, or a frame's channels, rate or depth, not looked at,
    what follows whole ones ignored, an empty packet, one type or the text
    ones missing, one frame a packet at most  → told by what its packets hold
  • a packet's start looked for anywhere      → what only looks like one
  • a packet cut off by the end of the file,
    a track's number not escaped, a missing
    file an error                             → a damaged file
  • what fills a packet up read as contents   → most
  • only packets something starts in, or a
    packet of one TS packet at most           → put together from between
  • a table of one packet only                → more than one packet
  • any type or any descriptor accepted, a
    language not, only the first one read     → says what it is
  • a packet ending where the next starts     → most
  • one packet of something else enough, or
    never enough                              → a damaged packet or two
  • named in the order found, or one found
    track ending the search                   → known long before
  • named once for each track                 → named once each
  • not sampled, never read to the end, or
    always                                    → far into a film
  • read on though every track is known       → no more than it takes

And the rest:

  • the plan not leaving one alone, or doing
    so with nothing to do                     → left as it is, usual reason
  • questions, or a review, still raised      → nothing is asked
  • not looked for by a scan, by a file read
    ahead, or its answer not used             → a scan leaves the film
  • not looked for by a job                   → a job queued earlier
  • a job not reading on (three places), or a
    scan reading on                           → the subtitle a scan did not
  • a TS not looked at, or any container      → a scan, no other container
"""
import asyncio
import json
import random
import subprocess

import pytest

from app.core import scanner, unlabelled_tracks
from app.core.decision import analyze_file
from app.core.unlabelled_tracks import unlabelled_bluray_tracks
from app.database.session import get_app_settings
from conftest import make_file_info, make_track
from tests import test_forge_matroska_metadata as _fm
from tests import test_quicktime_files as _qt
from tests.finished_file import finished
from tests.test_quicktime_files import _WS, needs_ffmpeg
from tests.test_ts_unwritable_tracks import _codecs, _copied, _m2ts

rig = _qt.rig

LEFT = ("This file holds {} without a label, as an earlier version of Remuxarr could leave "
        "them. A job would remove them for good, so this one is left as it is.")
UNCHANGED = "File already meets all configured criteria — no changes needed."
LPCM, PGS, TEXT = "Blu-ray LPCM audio", "PGS subtitles", "Blu-ray text subtitles"


# ── A TS put together here ───────────────────────────────────────────────────

VIDEO, FIRST, SECOND = 0x100, 0x102, 0x15D      # the last byte of one is "]"
PRIVATE = 0x06
LANGUAGE = b"\x0a\x04ger\x00"
AC3_TOO = b"\x05\x04AC-3"
NOTHING = b"\x47\x1f\xff\x10" + b"\xff" * 184


def _segment(kind, length=8):
    return bytes([kind]) + length.to_bytes(2) + bytes(length)


def _frame(length=40, channels=3, rate=1, depth=1):
    return length.to_bytes(2) + bytes([channels << 4 | rate, depth << 6]) + bytes(length)


SUBTITLE, SOUND, OTHER = _segment(0x16, 19), _frame(), b"\x80\xff\xf0\x04" * 10


def _sent(pid, data, starts=True):
    """`data` in TS packets of one track, the last filled up in front of it."""
    packets = b""
    while data or starts:
        part, data = data[:184], data[184:]
        fill = 184 - len(part)
        field = b"" if not fill else bytes([fill - 1]) + (b"\0" + b"\xff" * (fill - 2)) * (fill > 1)
        packets += (bytes([0x47, 0x40 * starts | pid >> 8, pid & 0xFF, 0x30 if fill else 0x10])
                    + field + part)
        starts = False
    return packets


def _pes(data):
    """`data` as one packet of a track, with a time, as FFmpeg writes one."""
    return b"\0\0\1\xbd" + (len(data) + 8).to_bytes(2) + b"\x80\x80\x05\x21\0\1\0\1" + data


def _packet(pid, data):
    return _sent(pid, _pes(data))


def _tables(*tracks):
    """The two tables, for the video and `tracks` as (PID, type, descriptors)."""
    def table(kind, body):
        return bytes([0, kind]) + (0xB000 | len(body) + 9).to_bytes(2) + b"\0\1\xc1\0\0" + body + b"CRC4"
    listed = b"".join(bytes([kind]) + (0xE000 | pid).to_bytes(2) + (0xF000 | len(said)).to_bytes(2) + said
                      for pid, kind, said in [(VIDEO, 0x1B, b""), *tracks])
    return (_sent(0, table(0, b"\0\1" + (0xE000 | 0x1000).to_bytes(2)))
            + _sent(0x1000, table(2, b"\xe1\0\xf0\0" + listed)))


def _film(tmp_path, *parts, tracks=((FIRST, PRIVATE, b""),)):
    path = tmp_path / "Film.ts"
    path.write_bytes(_tables(*tracks) + b"".join(parts) + NOTHING)
    return str(path)


# ── What is found ────────────────────────────────────────────────────────────

@needs_ffmpeg
@pytest.mark.parametrize("made, name", [
    (dict(pgs=True), PGS),
    (dict(audio=["pcm_bluray"]), LPCM),
    (dict(audio=["ac3", "pcm_bluray"], pgs=True), f"{LPCM} and {PGS}"),
], ids=["PGS", "LPCM", "both"])
def test_what_an_earlier_version_left_is_found(tmp_path, made, name):
    """As its job wrote it. In the Blu-ray's own TS nothing is, as FFmpeg can tell."""
    (tmp_path / "library").mkdir()
    film = _m2ts(tmp_path / "library" / "Film.m2ts", **made)
    assert unlabelled_bluray_tracks(str(film)) == ""

    _copied(film, tmp_path / "left.ts")

    assert "bin_data" in _codecs(tmp_path / "left.ts")
    assert unlabelled_bluray_tracks(str(tmp_path / "left.ts")) == name


@pytest.mark.parametrize("data, name", [
    (SUBTITLE, PGS),
    (_segment(0x17) + _segment(0x14) + _segment(0x15, 700) + _segment(0x80, 0), PGS),
    (_segment(0x81) + _segment(0x82, 300), TEXT),
    (SOUND, LPCM),
    (_frame() * 3, LPCM),
    (_frame(5760, channels=11, rate=5, depth=3) + _frame(960, channels=1, rate=4), LPCM),
    (SUBTITLE[:-1], ""),
    (SUBTITLE + b"\x16", ""),
    (SUBTITLE + OTHER, ""),
    (_segment(0x13), ""),
    (SOUND[:-1], ""),
    (SOUND + b"\0", ""),
    (_frame(channels=2), ""),
    (_frame(rate=2), ""),
    (_frame(depth=0), ""),
    (OTHER, ""),
    (b"", ""),
], ids=["a PGS segment", "several", "text segments", "an LPCM frame", "several frames",
        "7.1 at 192 kHz and mono at 96", "a segment cut short", "a byte after one",
        "something after one", "another segment type", "a frame cut short", "a byte after a frame",
        "channels no frame has", "a rate no frame has", "a depth no frame has", "a broadcast's data",
        "nothing"])
def test_a_track_is_told_by_what_its_packets_hold(tmp_path, data, name):
    assert unlabelled_bluray_tracks(_film(tmp_path, _packet(FIRST, data)), True) == name


@pytest.mark.parametrize("kind, said, found", [
    (PRIVATE, LANGUAGE, True),
    (PRIVATE, AC3_TOO, False),
    (PRIVATE, LANGUAGE + AC3_TOO, False),
    (0x90, b"", False),
], ids=["a language", "a descriptor", "both", "its own type"])
def test_a_track_that_says_what_it_is_is_none(tmp_path, kind, said, found):
    film = _film(tmp_path, _packet(FIRST, SUBTITLE), tracks=[(FIRST, kind, said)])

    assert bool(unlabelled_bluray_tracks(film, True)) is found


def test_several_are_named_once_each_in_the_files_order(tmp_path):
    tracks = [(pid, PRIVATE, LANGUAGE) for pid in (SECOND, FIRST, 0x110)]
    film = _film(tmp_path, _packet(0x110, SUBTITLE), _packet(FIRST, SUBTITLE), _packet(SECOND, SOUND),
                 tracks=tracks)

    assert unlabelled_bluray_tracks(film) == f"{LPCM} and {PGS}"


def test_a_table_can_take_more_than_one_packet(tmp_path):
    """A Blu-ray has up to 32 subtitles, and each sound track names its language."""
    tracks = [(0x200 + n, 0x81, LANGUAGE + AC3_TOO) for n in range(20)]
    film = _film(tmp_path, _packet(FIRST, SUBTITLE), tracks=[*tracks, (FIRST, PRIVATE, b"")])

    assert unlabelled_bluray_tracks(film) == PGS


def test_a_packet_is_put_together_from_between_the_others(tmp_path):
    """And ends where it says it does: a subtitle's next can be minutes away."""
    whole = _packet(FIRST, _segment(0x15, 900))
    pieces = [whole[at:at + 188] for at in range(0, len(whole), 188)]
    assert len(pieces) > 4, "fixture"
    film = _film(tmp_path, *(_packet(VIDEO, OTHER) + piece for piece in pieces))

    assert unlabelled_bluray_tracks(film) == PGS


def test_what_only_looks_like_a_packet_is_none(tmp_path):
    """The bytes a packet starts with can stand inside another track's."""
    inside = b"\x47\x41\x02\x10" + _pes(SUBTITLE) + b"\xff" * 100
    film = _film(tmp_path, _packet(VIDEO, inside))
    assert inside in (tmp_path / "Film.ts").read_bytes(), "fixture"

    assert unlabelled_bluray_tracks(film, True) == ""


@pytest.mark.parametrize("before, name", [(4, PGS), (5, "")])
def test_a_damaged_packet_or_two_do_not_hide_a_track(tmp_path, before, name):
    film = _film(tmp_path, _packet(FIRST, OTHER) * before, _packet(FIRST, SUBTITLE))

    assert unlabelled_bluray_tracks(film, True) == name


def test_a_damaged_file_is_no_error(tmp_path):
    """Any byte wrong, or the file cut anywhere, and nothing is raised."""
    data = (tmp_path / "Film.ts", bytearray(_tables((FIRST, PRIVATE, LANGUAGE), (SECOND, PRIVATE, b""))
                                            + _packet(FIRST, SOUND) + _packet(SECOND, SUBTITLE)))
    path, whole = data
    chance = random.Random(140)
    for _ in range(3000):
        film = whole[:chance.randrange(len(whole) + 1)] if chance.random() < .3 else bytearray(whole)
        for _ in range(chance.randrange(1, 9)):
            if film:
                film[chance.randrange(min(len(film), 480))] = chance.randrange(256)
        path.write_bytes(film)
        unlabelled_bluray_tracks(str(path), True)

    assert unlabelled_bluray_tracks(str(tmp_path / "gone.ts")) == ""


# ── How far it is read ───────────────────────────────────────────────────────

@pytest.fixture
def small_parts(monkeypatch):
    """Parts of 20 packets and not 5577, so a film need not have many megabytes."""
    monkeypatch.setattr(unlabelled_tracks, "_PART", 188 * 20)
    return 188 * 20


def _long(tmp_path, at, *also, tracks=((FIRST, PRIVATE, b""),)):
    """A film 100 parts long with a subtitle at this many parts from its start."""
    filler = [NOTHING] * 2000
    filler[int(at * 20)] = _packet(FIRST, SUBTITLE)
    return _film(tmp_path, *also, *filler, tracks=tracks)


@pytest.mark.parametrize("at, sampled", [(50.1, True), (96.95, True), (48, False), (98, False)],
                         ids=["the middle", "the last place", "between two places", "the end"])
def test_a_subtitle_far_into_a_film_is_found(tmp_path, small_parts, at, sampled):
    """By a sample where it happens to look, and by reading on for certain."""
    film = _long(tmp_path, at)

    assert unlabelled_bluray_tracks(film) == (PGS if sampled else "")
    assert unlabelled_bluray_tracks(film, to_the_end=True) == PGS


def test_the_sound_is_known_long_before_the_subtitle(tmp_path, small_parts):
    film = _long(tmp_path, 48, _packet(SECOND, SOUND),
                 tracks=[(FIRST, PRIVATE, b""), (SECOND, PRIVATE, b"")])

    assert unlabelled_bluray_tracks(film) == LPCM
    assert unlabelled_bluray_tracks(film, to_the_end=True) == f"{PGS} and {LPCM}"


@pytest.mark.parametrize("track, data", [
    ((FIRST, PRIVATE, AC3_TOO), OTHER), ((FIRST, PRIVATE, b""), SUBTITLE),
], ids=["with no such track", "with one that is known"])
def test_no_more_of_a_film_is_read_than_it_takes(tmp_path, small_parts, monkeypatch, track, data):
    """Every TS a scan decides is looked at."""
    monkeypatch.setattr(unlabelled_tracks, "_parts", lambda *_: pytest.fail("read on"))

    unlabelled_bluray_tracks(_long(tmp_path, 50, _packet(FIRST, data), tracks=[track]), True)


# ── What a scan and a job decide ─────────────────────────────────────────────

def _decide(settings, *more, language="eng", holds=PGS, **answers):
    tracks = [make_track(stream_index=0, track_type="video", codec="h264"),
              make_track(stream_index=1, track_type="audio", codec="ac3", language=language,
                         is_default=True)]
    for kind, codec, its_language in more:
        tracks.append(make_track(stream_index=len(tracks), track_type=kind, codec=codec,
                                 language=its_language))
    return analyze_file(make_file_info(path="/media/x/Film.ts", container="ts", video_codec="h264"),
                        tracks, settings, unlabelled_tracks=holds, **answers)


GERMAN = ("audio", "ac3", "ger")


@pytest.mark.parametrize("prefer_mp4", [True, False])
def test_one_is_left_as_it_is_whatever_a_job_was_for(settings, prefer_mp4):
    settings.update(prefer_mp4_container=prefer_mp4, keep_default_audio=False)
    assert _decide(settings, GERMAN, holds="").should_process, "nothing to do anyway"

    decision = _decide(settings, GERMAN)

    assert (decision.should_process, decision.actions, decision.reason) == (
        False, [], LEFT.format(PGS))


def test_one_with_nothing_to_do_gives_its_usual_reason(settings):
    settings.update(prefer_mp4_container=False)
    assert _decide(settings).reason == UNCHANGED


@pytest.mark.parametrize("prefer_mp4", [True, False])
def test_nothing_is_asked_about_one(settings, prefer_mp4):
    """No answer could free it, not of one with nothing else to do either."""
    settings.update(fix_undefined_language_audio="always_ask", keep_default_audio=False,
                    prefer_mp4_container=prefer_mp4)
    picture = ("subtitle", "dvb_subtitle", "eng")

    def asked(holds):
        plain = _decide(settings, language="und", holds=holds)
        return (len(plain.undefined_audio_flags),
                _decide(settings, GERMAN, picture, holds=holds).is_manual_review)

    assert asked("") == (1, True)
    assert asked(PGS) == (0, False)


# ── Real files ───────────────────────────────────────────────────────────────

def _left_behind(rig, tmp_path, audio=("ac3", "ac3")):
    """A film as v2.2.6 left it in the library, with its German sound still to go."""
    film = rig.library / "Film.ts"
    _copied(_m2ts(rig.library / "source.m2ts", audio=audio, pgs=True), film)
    (rig.library / "source.m2ts").unlink()
    return finished(film)


def _set(rig, **values):
    from app.database.models import AppSetting
    with rig.Session() as db:
        for key, value in values.items():
            db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()


def _rows(rig):
    from app.database.models import QueueItem
    with rig.Session() as db:
        return [(q.status, q.reason) for q in db.query(QueueItem).order_by(QueueItem.id)]


def _run_next(rig):
    async def go():
        job_id = rig.worker._claim_next()
        await rig.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
    asyncio.run(go())


@needs_ffmpeg
@pytest.mark.parametrize("prefer_mp4", [True, False])
@pytest.mark.parametrize("by", ["a library scan", "one file", "a file read ahead"])
def test_a_scan_leaves_the_film_as_it_is(rig, tmp_path, prefer_mp4, by):
    """The last is how a route reads a file that another program has replaced."""
    _set(rig, prefer_mp4_container=prefer_mp4)
    film = _left_behind(rig, tmp_path)
    before = film.read_bytes()

    with rig.Session() as db:
        if by == "a library scan":
            scanner.scan_library(db, [str(rig.library)])
        elif by == "a file read ahead":
            scanner._process_file(db, str(film), get_app_settings(db), force_probe=True,
                                  dry_run=False, stats=scanner.ScanStats(),
                                  probed=scanner.probe_ahead(str(film)))
            db.commit()
        else:
            assert scanner.queue_single_file(db, str(film)) is None

    assert _rows(rig) == [("skipped", LEFT.format(PGS))]
    assert film.read_bytes() == before


def test_no_other_container_is_read(monkeypatch):
    monkeypatch.setattr(scanner, "unlabelled_bluray_tracks", lambda *_: pytest.fail("read"))

    assert [scanner.unlabelled_tracks_for("/media/x/Film", c) for c in ("mkv", "mp4", None)] == [""] * 3


@needs_ffmpeg
def test_a_job_queued_by_an_earlier_version_leaves_it_too(rig, tmp_path, monkeypatch):
    film = _left_behind(rig, tmp_path)
    before = film.read_bytes()
    with monkeypatch.context() as earlier, rig.Session() as db:
        earlier.setattr(scanner, "unlabelled_bluray_tracks", lambda *_: "")
        assert scanner.queue_single_file(db, str(film)).status == "pending"

    _run_next(rig)

    assert _rows(rig) == [("skipped", LEFT.format(PGS))]
    assert film.read_bytes() == before


@needs_ffmpeg
def test_a_job_finds_the_subtitle_a_scan_did_not(rig, tmp_path, small_parts):
    """Its only packets stand between two places the scan looks at."""
    film = _left_behind(rig, tmp_path)
    data = film.read_bytes()
    packets = [data[at:at + 188] for at in range(0, len(data), 188)]
    subtitle = [p for p in packets if p[1] & 0x1F == 1 and p[2] == 0x03]
    rest = [p for p in packets if p not in subtitle] + [NOTHING] * 2000
    assert subtitle and len(rest) > 2000 + 20 * 32, "fixture"
    gap = len(rest) * 188 * 10 // 32 // 188 + 25     # after what is read from the tenth place
    film.write_bytes(b"".join(rest[:gap] + subtitle[:3] + rest[gap:]))
    before = finished(film).read_bytes()

    with rig.Session() as db:
        assert scanner.queue_single_file(db, str(film)).status == "pending"
    _run_next(rig)

    assert _rows(rig) == [("skipped", LEFT.format(PGS))]
    assert film.read_bytes() == before


@needs_ffmpeg
def test_forge_and_its_undo_leave_the_tracks_inside(rig, tmp_path):
    """It copies every track, so it need not leave such a film alone."""
    from app.database.models import Ac3ForgeJob

    film = _left_behind(rig, tmp_path)
    surround = tmp_path / "surround.ts"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(film), "-map", "0", "-c", "copy", "-c:a:0",
                    "aac", "-ac:a:0", "6", "-f", "mpegts", str(surround)], check=True)
    finished(surround).replace(film)

    def subtitles():
        return subprocess.run(["ffmpeg", "-v", "error", "-i", str(film), "-map", "0:d", "-c", "copy",
                               "-f", "data", "-"], capture_output=True, check=True).stdout

    was = subtitles()
    assert was and _codecs(film).count("ac3") == 1, "fixture"

    assert _fm._forge(rig, film, undo=False) == ("success", None)
    assert (_codecs(film).count("ac3"), subtitles()) == (2, was)
    assert unlabelled_bluray_tracks(str(film)) == PGS

    with rig.Session() as db:
        job_id = db.query(Ac3ForgeJob).one().id
    _qt._undo(rig, job_id)
    assert (_codecs(film).count("ac3"), subtitles()) == (1, was)
