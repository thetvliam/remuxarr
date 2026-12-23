"""
A Matroska whose chapters set the order it plays in stays Matroska.

An edition with EditionFlagOrdered set says which parts of the file play, and
in which order: two cuts of a film in one file, or an episode that plays an
opening kept in a file of its own. An MP4 plays straight through whatever its
chapters say. A 30 s file whose chapters play 20 to 30 s and then 0 to 10 s
became an MP4 of all 30 in file order, with the opening's name on the first
part, and nothing said so (PARKED 92, decided by the user).

mkvtoolnix.has_ordered_chapters reads the flag from the file's header;
scanner.ordered_chapters_for asks it for a Matroska wherever a decision is
made (the scan, the worker at pickup, the queue routes); and analyze_file
keeps such a file out of MP4, giving that as the reason ahead of any that
names a setting, as changing the setting would convert nothing.

Verified by mutation, 28 applied, 28 killed. 25 of them the whole suite as it
stood (3807 tests) could not see: no test in it had such a file, which a run
that recorded every one read showed, and those that would show without one
were run and survived. The other three it killed already: chapters of any kind
counted as ordered (test_mp4_from_matroska.py), and a file that cannot be
opened, or is no Matroska, raising (the many tests that scan a stand-in file).

  • the flag never read, read whatever its value, any edition counted,
    only the first looked at                → the hand-written editions and
                                              what mkvextract reads
  • chapters after the film not found, or
    not through a second SeekHead           → the two hand-written places,
                                              and mkvpropedit's own
  • a place read again                      → never ends, in the test of two
                                              SeekHeads that name each other
  • every cluster walked                    → the film itself is not read
  • no segment, or an element shorter than
    it says, taken for a file without
    chapters; a size no file has asked of
    the memory; either error raised; the
    exception itself logged                 → what cannot be read
  • the scan or the routes not reading it   → the scan, the worker and the
                                              routes
  • read ahead of a Retry and not used      → test_reads_before_writes.py
  • read for any container                  → only a Matroska is read
  • the decision ignoring it, or converting
    all the same                            → stays as it is, other changes
                                              as a Matroska, the worker
  • the Review page's part left out         → a subtitle kept in one
  • the reason never given, or lost         → stays as it is, the scan
  • given with Prefer MP4 off, over a track
    an MP4 cannot hold, or a kept subtitle  → nothing would convert it, a
                                              case each
  • Dolby Vision or the tags named with it  → no setting is named, a case
                                              each
"""
import asyncio
import json
import shutil
import subprocess

import pytest

from app.core import mkvtoolnix as mkv
from app.core import scanner
from app.core.decision import analyze_file
from conftest import make_file_info, make_track
from tests import test_quicktime_files as _qt
from tests.test_quicktime_files import _WS

# That file's fixture, as test_packed_divx.py binds it.
rig = _qt.rig

needs_binaries = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe") and shutil.which("mkvmerge")
         and shutil.which("mkvextract") and shutil.which("mkvpropedit")),
    reason="needs FFmpeg and MKVToolNix")

REASON = "Its chapters set the order it plays in, which an MP4 cannot hold, so it stays MKV."
NOTHING_TO_DO = "File already meets all configured criteria — no changes needed."


# ── Files written by hand, for the shapes no muxer gives on request ──────────

EBML, SEGMENT, SEEK_HEAD, SEEK = 0x1A45DFA3, 0x18538067, 0x114D9B74, 0x4DBB
SEEK_ID, SEEK_POSITION, INFO, TRACKS = 0x53AB, 0x53AC, 0x1549A966, 0x1654AE6B
CLUSTER, CHAPTERS, EDITION, ORDERED = 0x1F43B675, 0x1043A770, 0x45B9, 0x45DD
VOID, CUES, FILE_TAGS = 0xEC, 0x1C53BB6B, 0x1254C367


def _id(number):
    return number.to_bytes((number.bit_length() + 7) // 8)


def _element(number, data=b"", size=None):
    """An element, or one that claims another size than it has."""
    return _id(number) + ((len(data) if size is None else size) | 1 << 56).to_bytes(8) + data


def _seek_head(*places):
    return _element(SEEK_HEAD, b"".join(
        _element(SEEK, _element(SEEK_ID, _id(number))
                 + _element(SEEK_POSITION, position.to_bytes(8)))
        for number, position in places))


def _edition(ordered):
    return _element(EDITION, b"" if ordered is None else _element(ORDERED, bytes([ordered])))


ORDERED_CHAPTERS = _element(CHAPTERS, _edition(1))


def _written(tmp_path, *parts, name="Film.mkv"):
    path = tmp_path / name
    path.write_bytes(_element(EBML) + _element(SEGMENT, b"".join(parts)))
    return str(path)


@pytest.mark.parametrize("editions, ordered", [
    ([1], True),
    ([0], False),
    ([None], False),
    # The second cut is there to be chosen, whichever plays by default.
    ([None, 1], True),
    ([], False),
], ids=["ordered", "the flag written as 0", "no flag", "only the second", "no edition"])
def test_any_ordered_edition_counts_and_no_other(tmp_path, editions, ordered):
    chapters = _element(CHAPTERS, b"".join(map(_edition, editions)))

    assert mkv.has_ordered_chapters(_written(tmp_path, chapters, _element(CLUSTER))) is ordered


def test_a_file_without_chapters_has_none(tmp_path):
    assert mkv.has_ordered_chapters(_written(tmp_path, _element(INFO), _element(CLUSTER))) is False


def test_the_film_itself_is_not_read(tmp_path, monkeypatch):
    """A long film has thousands of clusters, and this is asked of every
    Matroska file on a re-check."""
    path = _written(tmp_path, _element(INFO), *[_element(CLUSTER)] * 500)
    read = []
    real = mkv._element
    monkeypatch.setattr(mkv, "_element", lambda *args: read.append(1) or real(*args))

    assert mkv.has_ordered_chapters(path) is False
    assert len(read) == 4       # the header, the segment, its Info, the first cluster


@pytest.mark.parametrize("through_another", [False, True], ids=["named", "named by one that is named"])
def test_chapters_after_the_film_are_found_where_the_seek_head_says(tmp_path, through_another):
    film, size = _element(CLUSTER), len(_seek_head((CHAPTERS, 0)))
    after = size + len(film)
    parts = ([_seek_head((SEEK_HEAD, after)), film, _seek_head((CHAPTERS, after + size))]
             if through_another else [_seek_head((CHAPTERS, after)), film])

    assert mkv.has_ordered_chapters(_written(tmp_path, *parts, ORDERED_CHAPTERS)) is True


def test_two_seek_heads_that_name_each_other_end(tmp_path):
    """Neither MKVToolNix nor FFmpeg writes that; a damaged file could hold
    it, and a scan would never finish."""
    size = len(_seek_head((SEEK_HEAD, 0)))
    first, second = _seek_head((SEEK_HEAD, size + len(_element(CLUSTER)))), _seek_head((SEEK_HEAD, 0))

    assert mkv.has_ordered_chapters(_written(tmp_path, first, _element(CLUSTER), second)) is False


@pytest.mark.parametrize("content", [
    None,
    b"not a Matroska file",
    _element(EBML) + _element(VOID, _element(INFO)),
    _element(EBML) + _element(SEGMENT, ORDERED_CHAPTERS)[:-6],
    # A size no file has: refused, not asked of the system's memory.
    _element(EBML) + _element(SEGMENT, _element(CHAPTERS, _edition(1), size=1 << 55)),
], ids=["no file", "something else", "no segment", "cut off", "a size that is not one"])
def test_what_cannot_be_read_is_said_and_not_guessed(tmp_path, caplog, content):
    path = tmp_path / "Film.mkv"
    if content is not None:
        path.write_bytes(content)

    assert mkv.has_ordered_chapters(str(path)) is None

    [record] = caplog.records
    assert str(path) in record.getMessage()
    # An exception kept in a log record keeps the scan that met it, and its
    # database rows with it (SQLAlchemy warned of two rows with one id).
    assert not [a for a in record.args if isinstance(a, BaseException)]


# ── Files as the tools write them ────────────────────────────────────────────

def _run(*cmd):
    subprocess.run([str(c) for c in cmd], check=True, capture_output=True)


def _xml(path, *editions):
    """A chapters file: each edition is whether it is ordered, and its parts
    as (start, end, name) in seconds."""
    body = ""
    for ordered, parts in editions:
        body += f"<EditionEntry><EditionFlagOrdered>{ordered}</EditionFlagOrdered>"
        for start, end, name in parts:
            body += (f"<ChapterAtom><ChapterTimeStart>00:00:0{start}.000</ChapterTimeStart>"
                     f"<ChapterTimeEnd>00:00:0{end}.000</ChapterTimeEnd><ChapterDisplay>"
                     f"<ChapterString>{name}</ChapterString><ChapterLanguage>eng"
                     "</ChapterLanguage></ChapterDisplay></ChapterAtom>")
        body += "</EditionEntry>"
    path.write_text(f'<?xml version="1.0"?>\n<Chapters>{body}</Chapters>')
    return path


ONE_CUT = (1, [(2, 3, "Opening"), (0, 1, "Part 1")])
STRAIGHT = (0, [(0, 1, "Part 1"), (1, 2, "Part 2")])


def _film(path, *editions):
    """Three seconds of H.264 with an English and a French AAC track."""
    plain = path.with_name("plain.mkv")
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=64x36:rate=24:duration=3",
         "-f", "lavfi", "-i", "sine=duration=3", "-map", "0:v", "-map", "1:a", "-map", "1:a",
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
         "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fre", plain)
    chapters = path.with_name("chapters.xml")
    _run("mkvmerge", "-o", path, *(["--chapters", _xml(chapters, *editions)] if editions else []),
         plain)
    plain.unlink()
    chapters.unlink(missing_ok=True)
    return path


def _ordered_editions(path):
    return [e.ordered for e in mkv.read_matroska(str(path)).editions]


@needs_binaries
@pytest.mark.parametrize("editions, ordered", [
    ([ONE_CUT], True), ([STRAIGHT], False), ([STRAIGHT, ONE_CUT], True), ([], False)],
    ids=["ordered", "straight through", "only the second", "none"])
def test_it_reads_what_mkvextract_reads(tmp_path, editions, ordered):
    film = _film(tmp_path / "Film.mkv", *editions)

    assert _ordered_editions(film) == [bool(flag) for flag, _ in editions]
    assert mkv.has_ordered_chapters(str(film)) is ordered


def _without_spare_room(path):
    """The file with nothing but its Info, tracks and clusters, named by a
    SeekHead with no padding after it, so nothing can be added in place."""
    data = path.read_bytes()
    _, start, size, _ = mkv._element(data, 0)
    header = data[:start + size]
    _, at, _, _ = mkv._element(data, len(header))
    parts = []
    while at < len(data):
        number, start, size, _ = mkv._element(data, at)
        if number not in (SEEK_HEAD, VOID, CUES, FILE_TAGS):
            parts.append((number, data[at:start + size]))
        at = start + size
    places, at = [], len(_seek_head((INFO, 0), (TRACKS, 0)))
    for number, part in parts:
        if number in (INFO, TRACKS):
            places.append((number, at))
        at += len(part)
    path.write_bytes(header + _element(
        SEGMENT, _seek_head(*places) + b"".join(part for _, part in parts)))
    return path


@needs_binaries
@pytest.mark.parametrize("tight", [False, True], ids=["as mkvmerge writes one", "with no spare room"])
def test_chapters_mkvpropedit_adds_are_found(tmp_path, tight):
    """With no spare room before the film it puts the chapters, and a new
    SeekHead that names them, at the end, and leaves one at the front that
    names only that SeekHead."""
    film = _film(tmp_path / "Film.mkv")
    if tight:
        _without_spare_room(film)
    assert mkv.has_ordered_chapters(str(film)) is False

    _run("mkvpropedit", film, "--chapters", _xml(tmp_path / "chapters.xml", ONE_CUT))

    data = film.read_bytes()
    if tight:
        assert data.index(_id(CHAPTERS)) > data.index(_id(CLUSTER))
    assert _ordered_editions(film) == [True]
    assert mkv.has_ordered_chapters(str(film)) is True


# ── The decision ─────────────────────────────────────────────────────────────

def _mkv(*tracks, **info):
    rows = [make_track(stream_index=0, track_type="video", codec="h264"),
            make_track(stream_index=1, track_type="audio", codec="aac", language="eng",
                       is_default=True)]
    for index, track in enumerate(tracks, start=2):
        rows.append(make_track(stream_index=index, **track))
    return make_file_info(path="/media/x/Film.mkv", container="mkv", **info), rows


FRENCH = dict(track_type="audio", codec="aac", language="fre")


def test_a_file_that_would_convert_stays_as_it_is(settings):
    settings.update(prefer_mp4_container=True)
    file_info, tracks = _mkv()

    without = analyze_file(file_info, tracks, settings, has_ordered_chapters=False)
    decision = analyze_file(file_info, tracks, settings, has_ordered_chapters=True)

    assert without.target_container == "mp4"
    assert (decision.should_process, decision.actions, decision.reason) == (False, [], REASON)


def test_one_that_needs_other_changes_gets_them_as_a_matroska(settings):
    settings.update(prefer_mp4_container=True, keep_audio_languages=["eng"],
                    keep_default_audio=False)
    file_info, tracks = _mkv(FRENCH)

    decision = analyze_file(file_info, tracks, settings, has_ordered_chapters=True)

    assert (decision.should_process, decision.target_container) == (True, "mkv")
    assert not any(a.action_type == "change_container" for a in decision.actions)
    assert [a.stream_index for a in decision.actions if a.action_type == "drop_track"] == [2]


def test_a_subtitle_kept_in_one_is_not_what_holds_it(settings):
    """The Review page asks this for an answer before it is applied: without
    it, a card says that keeping the subtitle keeps the file out of MP4."""
    settings.update(prefer_mp4_container=True, keep_subtitle_languages=["eng"])
    file_info, tracks = _mkv(dict(track_type="subtitle", codec="hdmv_pgs_subtitle", language="eng"))

    kept = [analyze_file(file_info, tracks, settings, subtitle_overrides={2: "keep"},
                         has_ordered_chapters=ordered) for ordered in (False, True)]

    assert [d.should_process for d in kept] == [False, False]
    assert [d.mp4_blocked_beyond_subtitles for d in kept] == [False, True]


@pytest.mark.parametrize("changed, track", [
    ({"prefer_mp4_container": False}, None),
    ({}, dict(track_type="audio", codec="truehd", language="eng")),
    ({"extract_text_subtitles_to_srt": False, "keep_subtitle_languages": ["eng"]},
     dict(track_type="subtitle", codec="subrip", language="eng")),
], ids=["Prefer MP4 off", "an audio track an MP4 cannot hold", "a subtitle kept inside it"])
def test_the_chapters_are_not_the_reason_when_nothing_would_convert_it(settings, changed, track):
    settings.update({"prefer_mp4_container": True, **changed})
    file_info, tracks = _mkv(*([track] if track else []))

    decision = analyze_file(file_info, tracks, settings, has_ordered_chapters=True)

    assert (decision.should_process, decision.reason) == (False, NOTHING_TO_DO)


@pytest.mark.parametrize("info, setting", [
    ({"dolby_vision": "8"}, {}),
    ({"mp4_lost_tags": ["IMDB"]}, {"mp4_lost_tag_handling": "keep_container"}),
], ids=["Dolby Vision", "tags an MP4 cannot hold"])
def test_no_setting_is_named_that_would_not_convert_it(settings, info, setting):
    settings.update(prefer_mp4_container=True, **setting)
    file_info, tracks = _mkv()
    file_info.update(info)

    held_by_that = analyze_file(file_info, tracks, settings, has_ordered_chapters=False)
    decision = analyze_file(file_info, tracks, settings, has_ordered_chapters=True)

    assert "⟦" in held_by_that.reason
    assert decision.reason == REASON


def test_one_that_was_left_alone_over_its_tags_is_no_longer(settings):
    """Tags an MP4 Can't Hold leaves alone a file that would convert, unwanted
    tracks and all. This one stays Matroska, which holds the tags."""
    settings.update(prefer_mp4_container=True, keep_audio_languages=["eng"],
                    keep_default_audio=False, mp4_lost_tag_handling="leave_file")
    file_info, tracks = _mkv(FRENCH)
    file_info["mp4_lost_tags"] = ["IMDB"]

    assert analyze_file(file_info, tracks, settings, has_ordered_chapters=False).should_process is False
    decision = analyze_file(file_info, tracks, settings, has_ordered_chapters=True)

    assert (decision.should_process, decision.target_container) == (True, "mkv")


# ── Where it is read ─────────────────────────────────────────────────────────

def test_only_a_matroska_is_read(monkeypatch):
    read = []
    monkeypatch.setattr(scanner, "has_ordered_chapters", lambda path: read.append(path) or True)

    assert [scanner.ordered_chapters_for(f"/x/a.{c}", c) for c in ("mp4", "avi", "ts", None)] == [None] * 4
    assert read == []
    assert scanner.ordered_chapters_for("/x/a.mkv", "mkv") is True


@pytest.fixture
def films(rig):
    from app.database.models import AppSetting
    with rig.Session() as db:
        db.merge(AppSetting(key="prefer_mp4_container", value=json.dumps(True)))
        db.merge(AppSetting(key="keep_audio_languages", value=json.dumps(["eng", "fre"])))
        db.commit()
    return rig


def _work(rig):
    async def go():
        job_id = rig.worker._claim_next()
        await rig.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
    asyncio.run(go())


@needs_binaries
def test_a_scan_leaves_one_as_it_is(films):
    from app.database.models import QueueItem
    film = _film(films.library / "Film.mkv", ONE_CUT)

    with films.Session() as db:
        assert scanner.queue_single_file(db, str(film)) is None
        assert [(q.status, q.reason) for q in db.query(QueueItem)] == [("skipped", REASON)]


@needs_binaries
def test_a_conversion_queued_before_an_upgrade_is_not_carried_out(films):
    """The worker decides again at pickup, and reads the chapters too."""
    from app.database.models import QueueItem
    film = _film(films.library / "Film.mkv", ONE_CUT)
    before = film.read_bytes()
    with films.Session() as db:
        scanner.queue_single_file(db, str(film))
        db.query(QueueItem).one().status = "pending"
        db.commit()

    _work(films)

    assert [p.name for p in films.library.iterdir()] == ["Film.mkv"]
    assert film.read_bytes() == before


@needs_binaries
def test_a_job_on_one_leaves_its_chapters_as_they_were(films):
    from app.database.models import AppSetting, QueueItem
    with films.Session() as db:
        db.merge(AppSetting(key="keep_audio_languages", value=json.dumps(["eng"])))
        db.commit()
    film = _film(films.library / "Film.mkv", ONE_CUT, STRAIGHT)
    editions = mkv.read_matroska(str(film)).editions
    with films.Session() as db:
        scanner.queue_single_file(db, str(film))

    _work(films)

    with films.Session() as db:
        assert [(q.status, q.reason) for q in db.query(QueueItem)] == [("success", "Remove 1 audio track")]
    after = mkv.read_matroska(str(film))
    assert [t.type for t in after.tracks] == ["video", "audio"]
    assert after.editions == editions


@needs_binaries
def test_the_queue_routes_read_the_chapters(films):
    """A preview, or an answer applied from Review, decides the file the way
    a scan does."""
    from app.api.routes.queue import _build_analysis_inputs
    from app.database.models import MediaFile
    film = _film(films.library / "Film.mkv", ONE_CUT)

    with films.Session() as db:
        scanner.queue_single_file(db, str(film))
        _, _, kwargs = _build_analysis_inputs(db, db.query(MediaFile).one())

    assert kwargs["has_ordered_chapters"] is True
