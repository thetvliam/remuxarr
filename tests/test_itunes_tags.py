"""
An MP4's own tags, as they are in the file, through a job, an AC3 Forge run
and a revert.

FFmpeg reads some of the names an MP4's tags can have and one value of each,
and writes a fixed list of them. Before app/core/itunes_tags.py, one of two
genres or artists went in every job, Forge run and revert, episode 300 became
44, and a tempo or an executive producer went altogether. Nothing said so, as
the check for lost tags (test_kept_file_tags) compares what ffprobe shows. A
file with an iTunes content rating or cast, which it does show, was left alone
for good. They are copied from the original now, byte for byte, over a tag
that made FFmpeg leave room for them, and a file FFmpeg writes back alike is
left to it.

Tags are compared here as itunes_tags reads them, whole, and once by finding a
cover's bytes in the file. That the reader is right is what the explorer's own
one checks (tools/testlib/explore.py, check 42).

Verified by mutation, 27 applied, 27 killed. Against the whole suite as it
stood (4072 tests), 26 survived first, 25 of them in one run together: no file
it had held such tags. Tags of another kind read as these was killed there
already, by the QuickTime metadata keys of test_kept_file_tags and
test_mp4_tag_loss:

  • nothing put back by a job, or a Forge
    run or a revert, or no room made for
    one (one mutant each)                   → keeps them as they were, in an
                                              add and its undo, gives them
                                              back
  • a point that does not record them       → gives them back
  • every file written over                 → what FFmpeg writes alike
  • a tag given twice, a second value or a
    zero byte, or a number above 255 not
    counted                                 → would not write back, that case
                                              each
  • an original's covers taken for its own,
    or those FFmpeg wrote left out          → a cover is the job's
  • the samples to skip put back            → still leave the file alone
  • tags of another kind read as these, or
    only the first of two udta boxes        → without what is not theirs
  • no look at the room, or at the file
    afterwards                              → has no room for them, is read
                                              again
  • more than fit not counted by the scan,
    or tried by the job                     → more than can be put back
  • the room left over not marked as such   → nothing but the tags
  • the scan looking without them           → a rating and a cast
  • tags that cannot be read taken for none → cannot be read
  • a re-check not looking again            → a re-check looks again
  • a file put there after the probe not
    noticed                                 → between the probe and its tags
  • the room in the log, of a job or of one
    that also extracts a subtitle           → keeps them as they were, also
                                              extracts
"""
import asyncio
import io
import json
import logging
import os
import struct
import subprocess

import pytest

from app.core import itunes_tags
from app.core.probe import mp4_lost_tags, probe_file
from tests import test_kept_file_tags as _kt
from tests.test_quicktime_files import _WS, _undo, needs_ffmpeg

# That file's: a file-backed database, scratch folders and an empty library.
# English audio is kept and revert points are on.
rig = _kt.rig

TEXT, NUMBER, BARE = 1, 21, 0
CAST = "<plist><dict><key>cast</key><string>" + "Ann, " * 300 + "</string></dict></plist>"


def _box(kind, *parts):
    body = b"".join(parts)
    return struct.pack(">I4s", 8 + len(body), kind) + body


def _item(kind, *values, of=TEXT, locale=0):
    """A tag as an MP4 holds it: its name, and a box for each value."""
    return _box(kind, *(_box(b"data", struct.pack(">II", of, locale),
                             v.encode() if isinstance(v, str) else v) for v in values))


def _own_name(name, value):
    return _box(b"----", _box(b"mean", bytes(4), b"com.apple.iTunes"),
                _box(b"name", bytes(4), name.encode()),
                _box(b"data", struct.pack(">II", TEXT, 0), value.encode()))


def _number(value, width=1):
    return value.to_bytes(width, "big")


def _parsed(*items):
    return itunes_tags.unpack({"itunes_tags": itunes_tags.pack(
        [itunes_tags.Item(b"", "", raw) for raw in items])})


TITLE = _item(b"\xa9nam", "A Film")
TWO_GENRES = _item(b"\xa9gen", "Drama", "Comedy")
RATING = _own_name("iTunEXTC", "mpaa|PG-13|300|")

# Every tag FFmpeg writes back as it was, each with a value of its kind.
PLAIN = [
    *(_item(kind, f"Some {kind[1:].decode()}") for kind in sorted(itunes_tags._TEXTS)),
    *(_item(kind, _number(7, width), of=NUMBER)
      for kind, width in sorted(itunes_tags._NUMBERS.items())),
    _item(b"trkn", struct.pack(">HHHH", 0, 300, 320, 0), of=BARE),
    _item(b"disk", struct.pack(">HHHH", 0, 2, 0, 0), of=BARE),
]


# ── What FFmpeg would not write back ─────────────────────────────────────────

@pytest.mark.parametrize("items, names", [
    ([TITLE], []),
    ([TITLE, TWO_GENRES], ["©gen"]),
    ([_item(b"\xa9gen", "Drama"), _item(b"\xa9gen", "Comedy")], ["©gen"]),
    ([_item(b"\xa9xpd", "Someone")], ["©xpd"]),
    ([TITLE, RATING], ["iTunEXTC"]),
    ([_item(b"tves", _number(255, 4), of=NUMBER)], []),
    ([_item(b"tves", _number(300, 4), of=NUMBER)], ["tves"]),
    ([_item(b"tves", _number(9, 2), of=NUMBER)], ["tves"]),
    ([_item(b"stik", _number(9), of=BARE)], ["stik"]),
    ([_item(b"trkn", struct.pack(">HHHH", 0, 0, 12, 0), of=BARE)], ["trkn"]),
    ([_item(b"disk", struct.pack(">HHH", 0, 1, 2), of=BARE)], ["disk"]),
    ([_item(b"\xa9cmt", "Nice".encode("utf-16-be"), of=2)], ["©cmt"]),
    ([_item(b"\xa9cmt", b"\xff\xfe")], ["©cmt"]),
    ([_item(b"\xa9cmt", "One\0Two")], ["©cmt"]),
    ([_item(b"\xa9cmt", "")], ["©cmt"]),
    ([_item(b"\xa9cmt", "Nice", locale=5)], ["©cmt"]),
    ([_box(b"\xa9cmt")], ["©cmt"]),
], ids=["one title", "two genres in one tag", "or in two", "a name it does not know",
        "a name of its own", "episode 255", "episode 300", "a number in two bytes",
        "a number not marked as one", "a total alone", "a short disc", "UTF-16",
        "not UTF-8", "a zero byte", "an empty text", "for one country", "no value"])
def test_what_ffmpeg_would_not_write_back_is_named(items, names):
    assert itunes_tags.not_written(_parsed(*items)) == names


def test_room_is_made_for_all_of_them_up_to_what_a_command_can_hold():
    fits = _parsed(_item(b"\xa9lyr", "x" * (itunes_tags.MOST_BYTES - 24)))
    assert len(itunes_tags.room_for(fits)["lyrics"]) == itunes_tags.MOST_BYTES

    assert itunes_tags.room_for(fits + _parsed(TITLE)) == {}
    assert itunes_tags.room_for([]) == itunes_tags.room_for(None) == {}


def test_the_log_does_not_show_the_room():
    command = ["ffmpeg", "-metadata", "lyrics=" + "x" * 50_000, "-f", "mp4", "lyrics=mine"]
    assert itunes_tags.for_log(command) == (
        "ffmpeg -metadata lyrics=(room for the file's own tags) -f mp4 lyrics=mine")


# ── Reading them ─────────────────────────────────────────────────────────────

def _tagged(path, *items, udta=(), handler=b"mdir", version=True, **made):
    """
    An MP4 with these tags in place of FFmpeg's: the one at the path, or one
    with German audio beside the English (_kt._file). Its moov is last, so it
    can grow with nothing in the file to correct.
    """
    if not path.exists():
        _kt._file(path, "mp4", **made)
    data = path.read_bytes()
    boxes = list(itunes_tags._boxes(io.BytesIO(data), 0, len(data)))
    assert boxes[-1].kind == b"moov", "fixture"
    kept = [data[b.start:b.end] for b in
            itunes_tags._boxes(io.BytesIO(data), boxes[-1].body, boxes[-1].end)
            if b.kind != b"udta"]
    tags = _box(b"meta", bytes(4) if version else b"",
                _box(b"hdlr", bytes(8), handler, b"appl", bytes(9)), _box(b"ilst", *items))
    path.write_bytes(data[:boxes[-1].start]
                     + _box(b"moov", *kept, *(_box(b"udta", u) for u in udta), _box(b"udta", tags)))
    return path


def _raw(path):
    """The file's own tags, as they are in it."""
    return [item.raw for item in itunes_tags.read_items(str(path))]


@needs_ffmpeg
def test_the_files_own_tags_are_read_without_what_is_not_theirs(tmp_path):
    """Without its covers, the program that wrote it, empty room and the
    samples to skip, and wherever they are."""
    film = _tagged(tmp_path / "Film.mp4", TITLE, _item(b"covr", b"\xff\xd8", of=13), RATING,
                   _box(b"free", bytes(20)), _own_name("iTunSMPB", " 0 840 1CA"),
                   _item(b"\xa9too", "A Program"), TWO_GENRES,
                   udta=[_box(b"name", b"a list of its own")])

    assert _raw(film) == [TITLE, RATING, TWO_GENRES]
    assert _raw(_tagged(tmp_path / "Older.mp4", TITLE, version=False)) == [TITLE]
    assert _raw(_tagged(tmp_path / "Keys.mp4", TITLE, handler=b"mdta")) == []


@pytest.mark.parametrize("data", [
    b"", b"\x1a\x45\xdf\xa3" + bytes(400),
    _box(b"ftyp", b"isom") + _box(b"mdat", bytes(40)),
    _box(b"ftyp", b"isom") + struct.pack(">I4s", 5000, b"moov") + bytes(40),
    _box(b"ftyp", b"isom") + struct.pack(">I4s", 4, b"free") + bytes(40),
], ids=["empty", "a Matroska", "no moov", "cut short", "a size that cannot be"])
def test_a_file_with_none_to_read_has_none(tmp_path, data):
    film = tmp_path / "Film.mp4"
    film.write_bytes(data)
    assert itunes_tags.to_put_back(str(film)) == []


def test_one_that_cannot_be_read_says_so(tmp_path):
    assert itunes_tags.to_put_back(str(tmp_path / "gone.mp4")) is None
    assert mp4_lost_tags({"format": {"format_name": "mov,mp4", "tags": {"title": "A Film"}}},
                         path=str(tmp_path / "gone.mp4")) is None


# ── Jobs ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def written(monkeypatch):
    """The files tags are put back into. The scan's tiny one is not a job's."""
    asked = []
    real = itunes_tags.put_back
    monkeypatch.setattr(itunes_tags, "put_back",
                        lambda items, path: ("remuxarr-tags-" in path or asked.append(path))
                        and real(items, path))
    return asked


def _reason(rig):
    from app.database.models import QueueItem

    with rig.Session() as db:
        return db.query(QueueItem).order_by(QueueItem.id.desc()).first().reason


@needs_ffmpeg
@pytest.mark.parametrize("items", [
    [TITLE, TWO_GENRES],
    [TITLE, _item(b"\xa9ART", "Ann"), _item(b"\xa9ART", "Bob")],
    [_item(b"tvsh", "A Show"), _item(b"tves", _number(300, 4), of=NUMBER)],
    [TITLE, _item(b"tmpo", _number(120, 2), of=NUMBER), _item(b"\xa9xpd", "Someone")],
    [TITLE, RATING, _own_name("iTunMOVI", CAST), _item(b"purd", "2020-01-01")],
    [TITLE, _own_name("TITLE", "Another Name")],
], ids=["two genres", "two artists", "episode 300", "names FFmpeg does not know",
        "a rating and a cast", "a title of its own name"])
def test_a_job_keeps_them_as_they_were(rig, items, caplog):
    film = _tagged(rig.library / "Film.mp4", *items)

    with caplog.at_level(logging.INFO):
        assert _kt._scan_and_run(rig)[0] == [("success", None)]

    assert (_kt._audio(film), _raw(film)) == (["eng"], items)
    assert "lyrics" not in _kt._file_tags(film)
    assert "FFmpeg command:" in caplog.text and "=xxx" not in caplog.text


@needs_ffmpeg
def test_what_ffmpeg_writes_alike_is_left_to_it(rig, written):
    """Each comes back as it was, so this fails when FFmpeg changes one."""
    from app.database.models import RevertPoint

    film = _tagged(rig.library / "Film.mp4", *PLAIN)

    assert _kt._scan_and_run(rig)[0] == [("success", None)]

    assert (_kt._audio(film), sorted(_raw(film))) == (["eng"], sorted(PLAIN))
    assert written == []
    with rig.Session() as db:
        assert "itunes_tags" not in json.loads(db.query(RevertPoint).one().manifest)


@needs_ffmpeg
def test_nothing_but_the_tags_is_written_over(tmp_path):
    """The room is FFmpeg's, so the file keeps its length and every byte
    around the list, and what is left of it is a box of empty room."""
    film = _tagged(tmp_path / "Film.mp4", TITLE, TWO_GENRES)
    items = itunes_tags.to_put_back(str(film))
    out = _kt._file(tmp_path / "out.mp4", "mp4", extra=[
        "-metadata", "lyrics=" + itunes_tags.room_for(items)["lyrics"],
        "-movflags", "+faststart"])
    before = out.read_bytes()
    with open(out, "rb") as f:
        _, start, _, end = itunes_tags._tag_list(f)

    assert itunes_tags.put_back(items, str(out)) is None

    after = out.read_bytes()
    assert (after[:start], after[end:]) == (before[:start], before[end:])
    listed, spare = itunes_tags._boxes(io.BytesIO(after), start, end)
    assert (listed.kind, spare.kind, spare.end) == (b"ilst", b"free", end)
    assert not any(after[spare.body:end])
    assert after[listed.body:].startswith(TITLE + TWO_GENRES)
    assert b"\xa9too" in after[listed.body:listed.end]


@needs_ffmpeg
@pytest.mark.parametrize("remove", [True, False], ids=["removed", "kept"])
def test_a_cover_is_the_jobs_to_keep_or_remove(rig, remove):
    _kt._set(rig, remove_cover_art=remove)
    picture = rig.library.parent / "cover.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=16x16",
                    "-frames:v", "1", str(picture)], check=True)
    cover = _item(b"covr", picture.read_bytes(), of=14)
    film = _tagged(rig.library / "Film.mp4", TITLE, cover, TWO_GENRES)

    assert _kt._scan_and_run(rig)[0] == [("success", None)]

    assert _raw(film) == [TITLE, TWO_GENRES]
    assert (cover in film.read_bytes()) is not remove


@needs_ffmpeg
def test_a_job_that_also_extracts_a_subtitle_keeps_them(rig, tmp_path, caplog):
    srt = tmp_path / "said.srt"
    srt.write_text("1\n00:00:00,100 --> 00:00:00,900\nHello\n")
    plain, film = _kt._file(tmp_path / "plain.mp4", "mp4"), rig.library / "Film.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(plain), "-i", str(srt), "-map", "0",
                    "-map", "1", "-c", "copy", "-c:s", "mov_text",
                    "-metadata:s:s:0", "language=eng", str(film)], check=True)
    _tagged(film, TITLE, TWO_GENRES)

    with caplog.at_level(logging.INFO):
        assert _kt._scan_and_run(rig)[0] == [("success", None)]

    assert "(combined)" in caplog.text and "=xxx" not in caplog.text

    assert (rig.library / "Film.en.srt").exists(), "fixture"
    assert (_kt._audio(film), _raw(film)) == (["eng"], [TITLE, TWO_GENRES])


# ── Where they cannot be put back ────────────────────────────────────────────

@needs_ffmpeg
def test_a_job_that_has_no_room_for_them_leaves_the_file_as_it_was(rig, monkeypatch):
    film = _tagged(rig.library / "Film.mp4", TITLE, TWO_GENRES)
    before = _kt._digest(film)
    monkeypatch.setattr(itunes_tags, "room_for", lambda items: {})
    _kt._not_known_beforehand(monkeypatch)

    assert _kt._scan_and_run(rig)[0] == [("failed", (
        f"{rig.worker.LOST_TAGS} They could not be put back: the new file has no room for "
        "them."))]
    assert _kt._digest(film) == before
    assert _kt._leftovers(rig) == (["Film.mp4"], 0)


@needs_ffmpeg
def test_nor_one_whose_tags_cannot_be_read(rig, monkeypatch):
    film = _tagged(rig.library / "Film.mp4", TITLE, TWO_GENRES)
    before = _kt._digest(film)
    _kt._not_known_beforehand(monkeypatch)
    monkeypatch.setattr(itunes_tags, "to_put_back", lambda path: None)

    assert _kt._scan_and_run(rig)[0] == [("failed", (
        "Could not read the file's own tags, so it has been left as it was."))]
    assert _kt._digest(film) == before


@needs_ffmpeg
def test_what_was_put_back_is_read_again(tmp_path, monkeypatch):
    film = _tagged(tmp_path / "Film.mp4", TITLE, TWO_GENRES)
    items = itunes_tags.to_put_back(str(film))
    real = itunes_tags.read_items
    monkeypatch.setattr(itunes_tags, "read_items", lambda path: real(path)[1:])

    out = _kt._file(tmp_path / "out.mp4", "mp4", extra=["-metadata", "lyrics=" + "x" * 500])

    assert itunes_tags.put_back(items, str(out)) == "the new file does not hold them"


@needs_ffmpeg
def test_a_file_with_no_place_for_them_says_so(tmp_path):
    out = _kt._file(tmp_path / "out.mkv", "matroska")
    assert (itunes_tags.put_back(_parsed(TWO_GENRES), str(out))
            == "the new file has no place for them")
    assert "gone.mp4" in itunes_tags.put_back(_parsed(TWO_GENRES), str(tmp_path / "gone.mp4"))


@needs_ffmpeg
@pytest.mark.parametrize("known", [True, False], ids=["known beforehand", "not known"])
def test_more_than_can_be_put_back_leave_the_file_alone(rig, monkeypatch, known):
    long = _item(b"\xa9lyr", "la " * (itunes_tags.MOST_BYTES // 3))
    film = _tagged(rig.library / "Film.mp4", long, TWO_GENRES)
    before = _kt._digest(film)
    if not known:
        _kt._not_known_beforehand(monkeypatch)

    [(status, error)], _ = _kt._scan_and_run(rig)

    if known:
        assert (status, error) == ("skipped", None)
        assert "would lose its own tags ©gen, " in _reason(rig)
    else:
        assert status == "failed"
        assert error.endswith("They could not be put back: they take up more than 100000 bytes.")
    assert _kt._digest(film) == before


@needs_ffmpeg
def test_samples_to_skip_still_leave_the_file_alone(rig):
    """They are one audio track's, and a job can remove that."""
    film = _tagged(rig.library / "Film.mp4", TITLE, TWO_GENRES,
                   _own_name("iTunSMPB", " 00000000 00000840 000001CA 00000000000003F6"))
    before = _kt._digest(film)

    assert _kt._scan_and_run(rig)[0] == [("skipped", None)]

    assert "would lose its own tags iTunSMPB, " in _reason(rig)
    assert _kt._digest(film) == before


@needs_ffmpeg
def test_a_file_put_there_between_the_probe_and_its_tags_is_decided_again(rig, tmp_path,
                                                                         monkeypatch):
    """The old file's tags were looked for among the new one's, and the new
    one left alone as one that would lose them."""
    film = _kt._file(rig.library / "Film.mp4", "mp4")
    upgrade = _tagged(tmp_path / "upgrade.mp4", _item(b"\xa9nam", "Upgraded"), TWO_GENRES)
    real = rig.worker.probe_file

    def then_replaced(path, *args):
        found = real(path, *args)
        if upgrade.exists():
            os.replace(upgrade, film)
        return found
    monkeypatch.setattr(rig.worker, "probe_file", then_replaced)

    assert _kt._scan_and_run(rig)[0] == [
        ("cancelled", "The file changed on disk while it was being processed: Film.mp4 was "
                      "replaced or modified. Nothing was written."),
        ("success", None)]
    assert _raw(film) == [_item(b"\xa9nam", "Upgraded"), TWO_GENRES]


# ── A file left alone before they were put back ──────────────────────────────

@needs_ffmpeg
def test_a_re_check_looks_again_at_an_mp4_left_alone_over_its_tags(rig, monkeypatch):
    """What is stored can be from before they were put back. An ordinary scan
    passes over a file that has not changed, as after any other update."""
    from app.core import scanner

    film = _tagged(rig.library / "Film.mp4", TITLE, RATING)
    with monkeypatch.context() as before:
        before.setattr(scanner, "mp4_lost_tags", lambda *args, **kwargs: ["iTunEXTC"])
        assert _kt._scan_and_run(rig)[0] == [("skipped", None)], "fixture"

    with rig.Session() as db:
        assert scanner.scan_library(db, [str(rig.library)]).queued == 0
        assert scanner.scan_library(db, [str(rig.library)], recheck=True).queued == 1
    assert _raw(film) == [TITLE, RATING]


# ── AC3 Forge and reverts ────────────────────────────────────────────────────

def _forge(rig):
    from app.core import scanner
    from app.database.models import Ac3ForgeJob, MediaFile

    with rig.Session() as db:
        scanner.scan_library(db, [str(rig.library)], force_probe=True)
        job_id = rig.forge.queue_forge_job(db, db.query(MediaFile).one().id).id
    assert asyncio.run(rig.worker._process_next_forge(_WS())) is True
    with rig.Session() as db:
        job = db.get(Ac3ForgeJob, job_id)
        return job_id, job.status, job.error_message


def _codecs(path):
    return [s["codec_name"] for s in probe_file(str(path))["streams"]
            if s["codec_type"] == "audio"]


@needs_ffmpeg
def test_forge_keeps_them_in_an_add_and_its_undo(rig):
    items = [TITLE, TWO_GENRES, RATING]
    film = _tagged(rig.library / "Film.mp4", *items, audio=("eng",), channels=6)

    job_id, status, error = _forge(rig)
    assert (status, error) == ("success", None)
    assert (_codecs(film), _raw(film)) == (["aac", "ac3"], items)

    _undo(rig, job_id)
    assert (_codecs(film), _raw(film)) == (["aac"], items)


@needs_ffmpeg
def test_forge_that_has_no_room_for_them_leaves_the_file_as_it_was(rig, monkeypatch):
    film = _tagged(rig.library / "Film.mp4", TITLE, TWO_GENRES, audio=("eng",), channels=6)
    before = _kt._digest(film)
    monkeypatch.setattr(rig.forge, "room_for", lambda items: {})

    _, status, error = _forge(rig)

    assert status == "failed"
    assert error.endswith("They could not be put back: the new file has no room for them.")
    assert _kt._digest(film) == before


def _revert(rig):
    from app.core.revert_restore import restore_revert_point
    from app.database.models import RevertPoint

    with rig.Session() as db:
        point_id = db.query(RevertPoint).one().id
    return asyncio.run(restore_revert_point(point_id))


@needs_ffmpeg
@pytest.mark.parametrize("forged", [False, True], ids=["after a job", "and a Forge add"])
def test_a_revert_gives_them_back(rig, forged):
    items = [TITLE, TWO_GENRES, RATING]
    film = _tagged(rig.library / "Film.mp4", *items, channels=6)
    assert _kt._scan_and_run(rig)[0] == [("success", None)], "fixture"
    if forged:
        assert _forge(rig)[1] == "success"

    outcome = _revert(rig)

    assert outcome.success, outcome.error
    assert (_kt._audio(film), _raw(film)) == (["eng", "ger"], items)
    assert "lyrics" not in _kt._file_tags(film)


@needs_ffmpeg
def test_a_revert_takes_them_from_its_point(rig):
    """And not from the file as it is now."""
    from app.database.models import RevertPoint

    film = _tagged(rig.library / "Film.mp4", TITLE, TWO_GENRES)
    assert _kt._scan_and_run(rig)[0] == [("success", None)], "fixture"
    with rig.Session() as db:
        point = db.query(RevertPoint).one()
        manifest = json.loads(point.manifest)
        manifest["itunes_tags"] = itunes_tags.pack(_parsed(TITLE, RATING))
        point.manifest = json.dumps(manifest)
        db.commit()

    assert _revert(rig).success
    assert _raw(film) == [TITLE, RATING]


@needs_ffmpeg
def test_a_revert_that_cannot_put_them_back_changes_nothing(rig, monkeypatch, caplog):
    film = _tagged(rig.library / "Film.mp4", TITLE, TWO_GENRES)
    assert _kt._scan_and_run(rig)[0] == [("success", None)], "fixture"
    before = _kt._digest(film)
    monkeypatch.setattr(itunes_tags, "room_for", lambda items: {})

    with caplog.at_level(logging.WARNING):
        outcome = _revert(rig)

    assert (outcome.success, outcome.error) == (False, (
        "The file's own tags could not be put back: the new file has no room for them. "
        "Nothing was changed."))
    assert _kt._digest(film) == before
