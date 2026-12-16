"""
Remove Cover Art: the cover images embedded in a video file are dropped.

Issue #75: Plex on Fire TV transcoded an MP4 that holds a cover instead of
playing it directly, and the server had its own artwork anyway. Every job
kept a cover on purpose, so nothing in Remuxarr took one out. The setting
(remove_cover_art, on by default) plans one as a dropped track is planned,
so the plan lists it, a job runs for it alone, and a revert gives it back.

A cover is in no track list (probe.extract_tracks), so it reaches the
decision through a column of its own, MediaFile.cover_art, which has to be
kept as current as the Track rows are: its indices are ffprobe's, and every
job moves them. Null means nothing looked yet, as for any file scanned
before the column existed, and a re-check, which decides from the record,
probes such a file instead of passing over its cover.

The jobs here are real, on files FFmpeg and mkvmerge write, through the real
scan and worker (test_creation_date's rig). The re-check tests use fake
probes, to count them.

Verified by mutation, 26 applied, 26 killed. Twenty-five were run first
against the suite as it stood without this file, its fixtures given the new
column. Three were killed there already: a new row stored without its
covers, every video stream taken for a cover, and the setting left out of
those a rescan applies (test_settings_schema, which still kills that one).
The other twenty-two survived, and are killed here:

  the default off; a cover dropped from a file with no video; a dropped
  cover still mapped into an MP4, still attached to a Matroska, still copied
  by mkvmerge; mkvmerge told to drop every attachment, given the wrong ids,
  or trusted when it lists other files; the column not refreshed by a
  rescan, at pickup, after a job or after a revert; the column missing from
  the decision's input, or from the migration; a re-check not probing a
  file never looked at, probing it with the setting off, or counting it as
  changed; the reason left out, or not counting; a chapter's picture taken
  for a cover; the action typed as a video; the cover's name left out

The last, the migration recording every old file as having no cover, came
after the tests.
"""
import json
import subprocess
from collections import namedtuple

import pytest

from app.core import mkvtoolnix as mkv
from app.core.decision import Action, ProcessingDecision, analyze_file
from app.core.probe import cover_art, extract_format_info
from app.database.models import MediaFile, QueueItem
from app.database.session import DEFAULT_APP_SETTINGS
from tests import test_creation_date as dated
from tests import test_recheck_scan as _recheck
from tests.conftest import make_file_info, make_track
from tests.test_creation_date import needs_ffmpeg
from tests.test_kept_file_tags import _scan_and_run
from tests.test_mkvmerge_jobs import _writer

# Bound by assignment: pyflakes reads an imported fixture as unused.
rig = dated.rig
lib = _recheck.lib


# ── Which streams are covers ─────────────────────────────────────────────────

def _stream(index, kind="video", codec="mjpeg", *, flags=(), **tags):
    return {"index": index, "codec_type": kind, "codec_name": codec,
            "disposition": {flag: 1 for flag in flags}, "tags": tags}


def test_a_cover_is_named_by_its_file_or_by_its_codec():
    probe = {"streams": [_stream(0, codec="h264"), _stream(1, "audio", "aac"),
                         _stream(2, flags=["attached_pic"], filename="cover.jpg"),
                         _stream(3, codec="png", flags=["attached_pic"])]}

    assert cover_art(probe) == [[2, "cover.jpg"], [3, "png"]]
    assert json.loads(extract_format_info(probe)["cover_art"]) == cover_art(probe)


@pytest.mark.parametrize("stream", [
    _stream(1, "attachment", "ttf", filename="font.ttf"),
    _stream(1, codec="mjpeg"),
    _stream(1, codec="mjpeg", flags=["attached_pic", "timed_thumbnails"]),
], ids=["a font", "a video track", "the pictures of an iTunes film's chapters"])
def test_what_is_not_a_cover_is_not_taken_for_one(stream):
    assert cover_art({"streams": [_stream(0, codec="h264"), stream]}) == []


# ── The decision ─────────────────────────────────────────────────────────────

VIDEO = make_track(0, "video", "h264")
AUDIO = make_track(1, "audio", "aac", "eng")


def _decide(settings, *, covers=((2, "cover.jpg"),), tracks=(VIDEO, AUDIO), **file_info):
    info = {**make_file_info(), "cover_art": [list(c) for c in covers], **file_info}
    return analyze_file(info, list(tracks), settings, has_faststart=True)


def _dropped(decision):
    return [(a.track_type, a.stream_index, a.description) for a in decision.actions
            if a.action_type == "drop_track"]


def test_it_is_on_by_default():
    assert DEFAULT_APP_SETTINGS["remove_cover_art"] is True


def test_a_cover_alone_is_enough_for_a_job(settings):
    decision = _decide({**settings, "remove_cover_art": True})

    assert decision.should_process
    assert decision.reason == "Remove cover art"
    assert _dropped(decision) == [("cover", 2, "Drop cover art cover.jpg (stream 2)")]


def test_two_covers_are_counted(settings):
    decision = _decide({**settings, "remove_cover_art": True},
                       covers=[(2, "cover.jpg"), (3, "small_cover.jpg")])

    assert decision.reason == "Remove 2 cover images"
    assert [index for _, index, _ in _dropped(decision)] == [2, 3]


def test_off_leaves_the_file_alone(settings):
    decision = _decide({**settings, "remove_cover_art": False})

    assert not decision.should_process
    assert decision.actions == []


def test_a_file_with_no_video_keeps_its_cover(settings):
    decision = _decide({**settings, "remove_cover_art": True},
                       tracks=[make_track(0, "audio", "aac", "eng")], covers=[(1, "mjpeg")])

    assert not decision.should_process


@pytest.mark.parametrize("left_alone", [
    {"recording_signs": "GPS location"},
    {"mp4_lost_tags": ["iTunEXTC"]},
], ids=["a phone's recording", "an MP4 whose tags cannot be written back"])
def test_a_file_left_as_it_is_keeps_its_cover(settings, left_alone):
    decision = _decide({**settings, "remove_cover_art": True}, **left_alone)

    assert not decision.should_process
    assert "left as it is" in decision.reason


# ── mkvmerge's attachments ───────────────────────────────────────────────────

# A font between two covers: ffprobe numbers every stream, mkvmerge the
# attachments alone, from 1.
_ATTACHED = {"streams": [_stream(0, codec="h264"), _stream(1, "audio", "aac"),
                         _stream(2, flags=["attached_pic"], filename="cover.jpg"),
                         _stream(3, "attachment", "ttf", filename="font.ttf"),
                         _stream(4, flags=["attached_pic"], filename="small.jpg")]}


def _info(*attachments):
    return mkv.MatroskaInfo(tracks=(), editions=(), tags=(), attachments=attachments)


def test_the_attachments_left_are_named_by_mkvmerges_ids():
    info = _info((1, "cover.jpg"), (2, "font.ttf"), (3, "small.jpg"))

    assert mkv.attachments_kept(info, _ATTACHED, {2, 4}) == [2]
    assert mkv.attachments_kept(info, _ATTACHED, {2}) == [2, 3]


@pytest.mark.parametrize("attachments", [
    [(1, "cover.jpg"), (2, "font.ttf")],
    [(1, "font.ttf"), (2, "cover.jpg"), (3, "small.jpg")],
], ids=["one missing", "another order"])
def test_attachments_listed_differently_are_not_guessed_at(attachments):
    assert mkv.attachments_kept(_info(*attachments), _ATTACHED, {2}) is None


@pytest.mark.parametrize("attachments, expected", [
    (None, []), ([2, 3], ["--attachments", "2,3"]), ([], ["--no-attachments"]),
])
def test_the_command_names_the_attachments_to_keep(attachments, expected):
    decision = ProcessingDecision(should_process=True, reason="", actions=[
        Action("drop_track", "", track_type="cover", stream_index=2)])

    cmd = mkv.build_mkvmerge_command("/m/in.mkv", "/t/out", decision, [VIDEO, AUDIO],
                                     keep_date=True, attachments=attachments)

    assert cmd[cmd.index("--track-order") + 2:-1] == expected


# ── Real jobs ────────────────────────────────────────────────────────────────

def _run(*cmd):
    subprocess.run([str(c) for c in cmd], check=True, capture_output=True)


def _images(folder):
    """A JPEG, a PNG and a file that passes for a font."""
    made = [folder / "cover.jpg", folder / "small.png", folder / "font.ttf"]
    for path, colour in zip(made[:2], ("red", "blue")):
        _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={colour}:s=64x64:d=1",
             "-frames:v", "1", path)
    made[2].write_bytes(b"\0\1\0\0" + b"font" * 64)
    return made


def _film(tmp_path, path, *, languages=("eng",)):
    """A film with a cover: a Matroska with a font between that and a second
    cover, or an MP4 with the one."""
    cover, small, font = _images(tmp_path)
    plain = tmp_path / "plain.mkv"
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=d=2:s=160x90:r=24",
         *sum((["-f", "lavfi", "-i", f"sine=f={440 + 110 * n}:d=2"]
               for n, _ in enumerate(languages)), []),
         "-map", "0", *sum((["-map", str(n + 1)] for n, _ in enumerate(languages)), []),
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
         *sum(([f"-metadata:s:a:{n}", f"language={lang}"]
               for n, lang in enumerate(languages)), []), plain)
    if path.suffix == ".mkv":
        _run("mkvmerge", "-q", "-o", path, plain, "--attach-file", cover,
             "--attachment-mime-type", "font/ttf", "--attach-file", font,
             "--attach-file", small)
    else:
        _run("ffmpeg", "-v", "error", "-y", "-i", plain, "-i", cover, "-map", "0", "-map", "1",
             "-c", "copy", "-disposition:v:1", "attached_pic", path)
    return path


Held = namedtuple("Held", "covers fonts tracks")


def _held(path):
    """Each cover's image as a checksum, the other attachments' names and
    the tracks, as ffprobe shows them."""
    streams = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", "-show_streams", str(path)],
        capture_output=True, text=True, check=True).stdout)["streams"]
    covers, fonts, tracks = [], [], []
    for s in streams:
        if s["disposition"]["attached_pic"]:
            covers.append(subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:{s['index']}",
                 "-c", "copy", "-f", "md5", "-"],
                capture_output=True, text=True, check=True).stdout.strip())
        elif s["codec_type"] == "attachment":
            fonts.append(s["tags"]["filename"])
        else:
            tracks.append(s["codec_type"])
    return Held(covers, fonts, tracks)


def _only(rig):
    """The one file's row."""
    with rig.Session() as db:
        row = db.query(MediaFile).one()
        return namedtuple("Row", "id path cover_art")(row.id, row.path, row.cover_art)


def _revert(rig):
    import asyncio

    from app.core.revert_restore import restore_revert_point
    from app.database.models import RevertPoint

    with rig.Session() as db:
        point_id = db.query(RevertPoint).one().id
    outcome = asyncio.run(restore_revert_point(point_id))
    assert outcome.success, outcome.error


# The file and whether it converts: each way a job writes a cover.
OUTPUTS = pytest.mark.parametrize("name, to_mp4", [
    ("Film.mkv", False), ("Film.mkv", True), ("Film.mp4", False),
], ids=["kept Matroska", "converted to MP4", "an MP4"])


@needs_ffmpeg
@OUTPUTS
def test_a_job_drops_the_cover_and_a_revert_gives_it_back(rig, tmp_path, name, to_mp4):
    rig.set("prefer_mp4_container", to_mp4)
    source = _film(tmp_path, rig.library / name)
    before = _held(source)
    assert before.covers, "fixture has no cover"

    jobs, _ = _scan_and_run(rig)

    assert jobs == [("success", None)]
    after = _held(_only(rig).path)
    assert after.covers == []
    assert after.tracks == before.tracks
    assert after.fonts == ([] if to_mp4 else before.fonts)

    # Nothing is left to do: the record no longer lists the cover.
    assert _only(rig).cover_art == "[]"
    again, stats = _scan_and_run(rig)
    assert (stats.queued, stats.skipped) == (0, 1)

    _revert(rig)

    back = _held(source)
    assert back == before
    assert len(json.loads(_only(rig).cover_art)) == len(before.covers)


@needs_ffmpeg
@OUTPUTS
def test_with_the_setting_off_a_job_keeps_the_cover(rig, tmp_path, name, to_mp4):
    """Each file has a German track for the job to drop instead."""
    rig.set("prefer_mp4_container", to_mp4)
    rig.set("remove_cover_art", False)
    source = _film(tmp_path, rig.library / name, languages=("eng", "ger"))
    before = _held(source)

    jobs, _ = _scan_and_run(rig)

    assert jobs == [("success", None)]
    after = _held(_only(rig).path)
    assert after.covers == before.covers
    assert after.tracks == ["video", "audio"], "the job did not drop the German track"


@needs_ffmpeg
def test_a_job_run_by_mkvmerge_drops_the_covers_and_keeps_the_font(rig, tmp_path):
    """A regional language sends the job to mkvmerge, which copies every
    attachment unless told which to keep."""
    source = _film(tmp_path, rig.library / "Film.mkv")
    _run("mkvpropedit", "-q", source, "--edit", "track:2", "--set", "language-ietf=en-GB")
    before = _held(source)
    assert (len(before.covers), before.fonts) == (2, ["font.ttf"])

    jobs, _ = _scan_and_run(rig)

    assert jobs == [("success", None)]
    assert _writer(source).startswith("mkvmerge"), "FFmpeg ran the job"
    assert _held(source) == Held([], ["font.ttf"], before.tracks)


@needs_ffmpeg
def test_attachments_mkvmerge_lists_differently_leave_the_job_to_ffmpeg(
        rig, tmp_path, monkeypatch):
    import app.core.ffmpeg as ff

    source = _film(tmp_path, rig.library / "Film.mkv")
    _run("mkvpropedit", "-q", source, "--edit", "track:2", "--set", "language-ietf=en-GB")
    monkeypatch.setattr(ff.mkvtoolnix, "attachments_kept", lambda *_args: None)

    jobs, _ = _scan_and_run(rig)

    assert jobs == [("success", None)]
    assert not _writer(source).startswith("mkvmerge")
    assert _held(source).covers == []


@needs_ffmpeg
def test_a_job_looks_for_covers_again_when_it_is_picked_up(rig, tmp_path):
    """A job queued before the column existed, for another reason: the
    German track. Its row says nothing about a cover."""
    from app.core import scanner

    source = _film(tmp_path, rig.library / "Film.mkv", languages=("eng", "ger"))
    with rig.Session() as db:
        scanner.queue_single_file(db, str(source))
        db.query(MediaFile).one().cover_art = None
        db.commit()

    # Not _scan_and_run, whose scan would fill the column in first.
    import asyncio

    from tests.test_creation_date import _WS

    async def go():
        await rig.worker._run_and_broadcast(rig.worker._claim_next(), _WS(),
                                            asyncio.get_running_loop())
    asyncio.run(go())

    assert _held(source).covers == []
    with rig.Session() as db:
        assert "Drop cover art cover.jpg (stream 3)" in [
            a.description for a in db.query(QueueItem).one().planned_actions]


@needs_ffmpeg
def test_a_file_replaced_by_one_with_a_cover_is_seen_by_the_next_scan(rig, tmp_path):
    """The row exists already, and said there was none."""
    from app.core import scanner

    target = rig.library / "Film.mkv"
    covered = _film(tmp_path, tmp_path / "covered.mkv")
    target.write_bytes((tmp_path / "plain.mkv").read_bytes())
    with rig.Session() as db:
        assert scanner.scan_library(db, [str(rig.library)]).queued == 0
    assert _only(rig).cover_art == "[]"

    target.write_bytes(covered.read_bytes())
    with rig.Session() as db:
        assert scanner.scan_library(db, [str(rig.library)]).queued == 1


# ── A re-check of files scanned before covers were recorded ──────────────────

def _covered_probe():
    probe = _recheck._probe("eng")
    probe["streams"].append(_stream(2, flags=["attached_pic"], filename="cover.jpg"))
    return probe


def _scanned_before_covers_were_recorded(lib):
    """A file with nothing to do but its cover, as an older version left it."""
    lib.media("Ep1.mkv", _covered_probe())
    lib.setting("remove_cover_art", False)
    lib.scan()
    assert lib.items() == [("skipped", False)]
    lib.db.query(MediaFile).one().cover_art = None
    lib.db.commit()


def test_a_recheck_probes_a_file_never_looked_at_for_covers(lib):
    _scanned_before_covers_were_recorded(lib)
    lib.setting("remove_cover_art", True)

    stats = lib.scan(recheck=True)

    assert len(lib.probed) == 1
    assert lib.items()[-1] == ("pending", False)
    # The file itself did not change, and the scan's summary says so.
    assert (stats.unchanged, stats.changed) == (1, 0)


def test_a_recheck_with_the_setting_off_does_not(lib):
    _scanned_before_covers_were_recorded(lib)

    lib.scan(recheck=True)

    assert lib.probed == []


def test_a_recheck_of_a_file_looked_at_decides_from_the_record(lib):
    """What a re-check is for: the setting reaches it without a probe."""
    lib.media("Ep1.mkv", _covered_probe())
    lib.setting("remove_cover_art", False)
    lib.scan()
    lib.setting("remove_cover_art", True)

    lib.scan(recheck=True)

    assert lib.probed == []
    assert lib.items()[-1] == ("pending", False)


def test_a_routine_scan_leaves_such_a_file_alone(lib):
    _scanned_before_covers_were_recorded(lib)
    lib.setting("remove_cover_art", True)

    lib.scan()

    assert lib.probed == []


def test_files_from_before_the_column_come_out_not_looked_at(tmp_path, monkeypatch):
    """Null, which is what sends a re-check to the file. A default of "[]"
    would record every file already there as having no cover."""
    import sqlite3

    from sqlalchemy import create_engine

    from app.database.models import Base
    from tests.test_schema_migration import _point_the_engine_at, _restore_the_engine

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.tables["media_files"].create(engine)
    engine.dispose()
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE media_files DROP COLUMN cover_art")
    conn.execute("INSERT INTO media_files (path, filename, directory, size, mtime, status) "
                 "VALUES ('/m/Film.mkv', 'Film.mkv', '/m', 1, 1.0, 'processed')")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT cover_art FROM media_files").fetchall() == [(None,)]
    finally:
        conn.close()
