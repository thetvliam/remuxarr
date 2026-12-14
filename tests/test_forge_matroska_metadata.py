"""
AC3 Forge keeps what only Matroska holds.

Forge writes every file with FFmpeg, whose Matroska muxer drops a track's
BCP 47 language (en-GB comes back plain English), every chapter edition but
the first, nested chapters, every name of a chapter but one, chapter
languages, tags at levels other than the film's and tags aimed at a
chapter, and makes a film-level TITLE tag the segment's title. Reproduced
with the real route and worker before this file existed: an add lost all of
it, and so did an undo. The testlib explorer's checks 31 to 33 found it
after each add and undo of its file 47.

The staging hook now puts all of it back with mkvpropedit before the tag
check (mkvtoolnix.put_back_after_forge, through write_matroska_record, as a
revert does). It never stops a run: when it cannot, the output stays as
FFmpeg wrote it, as before.

The real-file tests run the real scan, Forge queue and worker, with FFmpeg
and MKVToolNix, and skip without them.

Verified by mutation, 21 applied, 21 killed: 12 here, 9 for the statistics
below. The 12 were each first run against the
88 tests the suite already had that reach this code (17 files, found with a
sys.monitoring scope plugin), with the change in place. 9 survived them;
3 were already killed there, marked below. Killed now:

  • the hook not putting anything back         → the add, the undo, the
                                                  cover, and the two tests
                                                  that read the log
  • the AC3's own tags not kept, so the marker
    is lost (already killed by five tests in
    test_forge_undo_identity.py and
    test_revert_multiple_jobs.py)               → the add
  • the undo keeping tags aimed at the AC3      → the undo
  • the AC3 not given its AAC's region          → the add
  • the hook not passing the AAC (wiring)       → the add
  • covers and attachments paired as tracks     → the cover before a font
  • the check that the tracks pair removed      → tracks that do not pair
  • the track UIDs not written back             → the add, the undo, the
                                                  cover
  • a write-back that fails stopping the run
    (already killed by five tests in
    test_forge_orchestration.py, whose file
    does not exist)                             → mkvpropedit failing, no
                                                  MKVToolNix
  • an unreadable file raising (already killed
    by the same five)                           → an unreadable file
  • the undo's AC3 not found                    → the undo, the cover
  • a tag aimed at the AC3 and another track
    dropped whole                               → _forge_tags

The AC3 no longer inherits its AAC's statistics (forge.inherited_statistics,
PARKED item 64): 9 applied, 9 killed, each run against the whole suite.
Run first against the suite without these tests, with the change in place:
8 survived, and the one clearing every tag was already killed by 13 tests
(the AC3 lost its language and Forge's marker). Killed now:

  • the builder ignoring what to clear          → both adds, the builder
  • the clears aimed at the audio track before
    the AC3 (the write-back puts that track's
    tags back, so nothing else saw it)          → both adds, the builder
  • a key's language not taken off              → the add with a language,
                                                  the picker
  • _STATISTICS_ tags not counted as statistics
    (the rule read_matroska shares, which no
    test pinned there either)                   → both adds, the picker
  • a bare ENCODER cleared, taking FFmpeg's own
    off the AC3                                 → both adds, the picker
  • every tag cleared (already killed)          → both adds, the picker
  • the job data carrying nothing to clear      → both adds
  • the worker not passing it on (wiring)       → both adds
  • the first audio stream read in place of the
    AAC (alike in the real fixture, where the
    AAC 5.1 comes first)                        → the picker
"""
import asyncio
import json
import logging
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest

from app.config import settings as app_settings
from app.core import forge as forge_mod
from app.core import mkvtoolnix
from tests import test_quicktime_files as _qt
from tests.test_quicktime_files import _WS

# That file's fixture: a file-backed database every session points at,
# scratch folders and an empty library, English audio kept. Bound by
# assignment, as test_forge_creation_date.py does: pyflakes reads an
# imported fixture as unused.
rig = _qt.rig

needs_tools = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe", "mkvmerge",
                                       "mkvextract", "mkvpropedit")),
    reason="needs FFmpeg and MKVToolNix")

MARKER = "AC3 5.1 (Remuxarr)"

CHAPTERS = """<?xml version="1.0"?>
<Chapters>
 <EditionEntry><EditionUID>101</EditionUID><EditionFlagDefault>1</EditionFlagDefault>
  <ChapterAtom><ChapterUID>11</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Part one</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay>
   <ChapterDisplay><ChapterString>Partie un</ChapterString><ChapLanguageIETF>fr</ChapLanguageIETF></ChapterDisplay>
   <ChapterAtom><ChapterUID>12</ChapterUID><ChapterTimeStart>00:00:00.500</ChapterTimeStart>
    <ChapterDisplay><ChapterString>Nested</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
  </ChapterAtom>
  <ChapterAtom><ChapterUID>13</ChapterUID><ChapterTimeStart>00:00:01.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Part two</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
 <EditionEntry><EditionUID>102</EditionUID>
  <ChapterAtom><ChapterUID>21</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Director's cut</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
</Chapters>
"""

TAGS = """<?xml version="1.0"?>
<Tags>
 <Tag><Targets><TargetTypeValue>70</TargetTypeValue></Targets>
  <Simple><Name>TITLE</Name><String>The Collection</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue></Targets>
  <Simple><Name>TITLE</Name><String>The Film</String></Simple>
  <Simple><Name>IMDB</Name><String>tt0000047</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>30</TargetTypeValue><ChapterUID>13</ChapterUID></Targets>
  <Simple><Name>TITLE</Name><String>The Second Part</String></Simple></Tag>
</Tags>
"""

TRACK_TAGS = """<?xml version="1.0"?>
<Tags><Tag><Targets><TargetTypeValue>50</TargetTypeValue></Targets>
 <Simple><Name>COMMENT</Name><String>Main mix</String></Simple></Tag></Tags>
"""


def _run(*cmd):
    subprocess.run([str(c) for c in cmd], check=True, capture_output=True)


def _streams(path, tmp, *, subtitle=True):
    """A two-second film: video, English AAC 5.1, English stereo AAC, and
    with subtitle an English SubRip, as a Matroska FFmpeg wrote."""
    srt = tmp / "en.srt"
    srt.write_text("1\n00:00:00,200 --> 00:00:01,000\nHello\n")
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-f", "lavfi", "-i", "testsrc=size=64x36:rate=10:duration=2",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
           "-f", "lavfi", "-i", "sine=frequency=550:duration=2"]
    cmd += ["-i", str(srt)] if subtitle else []
    cmd += ["-map", "0", "-map", "1", "-map", "2"] + (["-map", "3"] if subtitle else [])
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ac:a:0", "6", "-ac:a:1", "2",
            "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=eng",
            "-disposition:a:1", "0", str(path)]
    _run(*cmd)
    return path


def _kept_whole(tmp, name="Film.mkv"):
    """A Matroska holding what only Matroska holds, assembled by mkvmerge:
    en-GB, en-US and en-GB tracks, two editions, a nested chapter named in
    one language and a chapter in two, a collection's title at level 70, a
    film's title and IMDB ID at 50, a tag aimed at a chapter, a comment on
    the AAC 5.1 and a segment title unlike the film's TITLE tag."""
    _streams(tmp / "streams.mkv", tmp)
    (tmp / "chapters.xml").write_text(CHAPTERS)
    (tmp / "tags.xml").write_text(TAGS)
    (tmp / "track.xml").write_text(TRACK_TAGS)
    out = tmp / "library" / name
    _run("mkvmerge", "-q", "--no-date", "-o", out, "--title", "A Film",
         "--chapters", tmp / "chapters.xml", "--global-tags", tmp / "tags.xml",
         "--language", "1:en-GB", "--tags", f"1:{tmp / 'track.xml'}",
         "--language", "2:en-US", "--language", "3:en-GB", tmp / "streams.mkv")
    return out


def _identify(path):
    return json.loads(subprocess.run(["mkvmerge", "-J", str(path)], capture_output=True,
                                     text=True, check=True).stdout)


def _tags(path):
    """Every simple tag as (the UIDs it is aimed at, level, name, value),
    as a sorted list, so order does not count."""
    out = subprocess.run(["mkvextract", str(path), "tags", "-"], capture_output=True,
                         text=True, check=True).stdout
    found = []
    for tag in [] if not out.strip() else ET.fromstring(out).findall("Tag"):
        aims = tuple(sorted((e.tag, e.text) for e in tag.find("Targets")
                            if e.tag.endswith("UID")))
        level = tag.findtext("Targets/TargetTypeValue") or "50"
        for simple in tag.iter("Simple"):
            found.append((aims, level, simple.findtext("Name"), simple.findtext("String")))
    return sorted(found)


def _state(path):
    """What only MKVToolNix reads: each track's type, BCP 47 language and
    UID, the segment's title, the chapters as mkvextract writes them and
    the tags."""
    j = _identify(path)
    chapters = subprocess.run(["mkvextract", str(path), "chapters", "-"],
                              capture_output=True, text=True, check=True).stdout
    return {
        "tracks": [(t["type"], t["codec"], t["properties"].get("language_ietf"),
                    t["properties"]["uid"]) for t in j["tracks"]],
        "title": j["container"]["properties"].get("title"),
        "chapters": chapters,
        "tags": _tags(path),
    }


def _forge(rig, path, *, undo):
    """Queue a Forge add on the library's one file and run it, then with
    undo its undo. The job's status after each."""
    from app.core import scanner
    from app.database.models import Ac3ForgeJob, MediaFile

    with rig.Session() as db:
        scanner.scan_library(db, [str(rig.library)], force_probe=True)
        job_id = rig.forge.queue_forge_job(db, db.query(MediaFile).one().id).id
    assert asyncio.run(rig.worker._process_next_forge(_WS())) is True
    with rig.Session() as db:
        added = db.get(Ac3ForgeJob, job_id).status
    if not undo or added != "success":
        return added, None
    with rig.Session() as db:
        job = db.get(Ac3ForgeJob, job_id)
        job.status, job.is_undo, job.progress = "undo_pending", True, 0.0
        db.commit()
    assert asyncio.run(rig.worker._process_next_forge(_WS())) is True
    with rig.Session() as db:
        return added, db.get(Ac3ForgeJob, job_id).status


def _marked(path):
    """The stream indexes ffprobe reads Forge's marker on."""
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)],
        capture_output=True, text=True, check=True).stdout)
    return [s["index"] for s in probe["streams"]
            if {k.lower(): v for k, v in (s.get("tags") or {}).items()}
            .get("handler_name") == MARKER]


# ── An add and its undo ─────────────────────────────────────────────────────

@needs_tools
def test_an_add_keeps_what_only_matroska_holds_and_marks_its_ac3(rig, tmp_path):
    source = _kept_whole(tmp_path)
    was = _state(source)
    assert [t[2] for t in was["tracks"]] == ["und", "en-GB", "en-US", "en-GB"], "fixture"

    assert _forge(rig, source, undo=False) == ("success", None)

    now = _state(source)
    ac3 = next(t for t in now["tracks"] if t[1] == "AC-3")
    rest = [t for t in now["tracks"] if t is not ac3]
    assert rest == was["tracks"]
    # After the last audio track among the audio, marked, in the region of
    # the AAC 5.1.
    assert [t for t in now["tracks"] if t[0] == "audio"][-1] is ac3
    assert ac3[2] == "en-GB"
    assert _marked(source) == [now["tracks"].index(ac3)]
    assert now["title"] == "A Film"
    assert now["chapters"] == was["chapters"]
    ac3_aim = (("TrackUID", str(ac3[3])),)
    assert [t for t in now["tags"] if t[0] != ac3_aim] == was["tags"]


@needs_tools
def test_an_undo_gives_back_exactly_what_the_file_held(rig, tmp_path):
    source = _kept_whole(tmp_path)
    was = _state(source)

    assert _forge(rig, source, undo=True) == ("success", "undone")

    now = _state(source)
    assert now == was
    # Nothing aimed at the AC3 is left behind, aimed at no track.
    uids = {str(t[3]) for t in now["tracks"]}
    aimed = {uid for aims, *_ in now["tags"] for kind, uid in aims if kind == "TrackUID"}
    assert aimed <= uids


@needs_tools
def test_a_cover_before_a_font_does_not_stop_the_tracks_pairing(rig, tmp_path):
    # Forge attaches a cover again after every other stream, so by position
    # a cover that came before a font no longer lines up: the tracks are
    # paired, and the attachments found by name, size and type.
    cover = tmp_path / "cover.jpg"
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=32x32",
         "-frames:v", "1", cover)
    font = tmp_path / "font.ttf"
    font.write_bytes(b"\0\1\0\0" + bytes(60))
    source = rig.library / "Covered.mkv"
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=64x36:rate=10:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-map", "0", "-map", "1", "-c:v", "libx264", "-preset", "ultrafast",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "6", "-metadata:s:a:0", "language=eng",
         "-attach", cover, "-metadata:s:t:0", "mimetype=image/jpeg",
         "-metadata:s:t:0", "filename=cover.jpg",
         "-attach", font, "-metadata:s:t:1", "mimetype=application/x-truetype-font",
         "-metadata:s:t:1", "filename=Font.ttf", source)
    _run("mkvpropedit", "-q", source, "--edit", "track:a1", "--set", "language-ietf=en-GB")
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(source)],
        capture_output=True, text=True, check=True).stdout)
    assert [(s["codec_type"], s["disposition"]["attached_pic"]) for s in probe["streams"]] == [
        ("video", 0), ("audio", 0), ("video", 1), ("attachment", 0)], "fixture"
    was = _identify(source)

    assert _forge(rig, source, undo=True) == ("success", "undone")

    now = _identify(source)
    assert ([(t["type"], t["properties"].get("language_ietf"), t["properties"]["uid"])
             for t in now["tracks"]]
            == [(t["type"], t["properties"].get("language_ietf"), t["properties"]["uid"])
                for t in was["tracks"]])
    assert (sorted((a["file_name"], a["properties"]["uid"]) for a in now["attachments"])
            == sorted((a["file_name"], a["properties"]["uid"]) for a in was["attachments"]))


# ── The AC3 does not inherit its AAC's statistics ───────────────────────────

_COUNTS = ("BPS", "NUMBER_OF_FRAMES", "NUMBER_OF_BYTES")


def _stream_tags(path):
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)],
        capture_output=True, text=True, check=True).stdout)
    return [s.get("tags") or {} for s in probe["streams"]]


def _with_statistics(path, language):
    """
    Give the AAC 5.1 the bare ENCODER FFmpeg writes, beside the statistics
    mkvmerge wrote and its comment, and with language every statistic the
    TagLanguage older mkvmerge versions gave them, which ffprobe shows as
    BPS-eng.
    """
    aac = str(_identify(path)["tracks"][1]["properties"]["uid"])
    root = ET.fromstring(subprocess.run(["mkvextract", str(path), "tags", "-"],
                                        capture_output=True, text=True, check=True).stdout)
    for tag in root.findall("Tag"):
        for simple in tag.findall("Simple"):
            if language and mkvtoolnix.is_statistics_tag(simple.findtext("Name")):
                ET.SubElement(simple, "TagLanguage").text = language
        if [e.text for e in tag.findall("Targets/TrackUID")] == [aac]:
            encoder = ET.SubElement(tag, "Simple")
            ET.SubElement(encoder, "Name").text = "ENCODER"
            ET.SubElement(encoder, "String").text = "Lavc aac"
    xml = path.parent.parent / "statistics.xml"
    xml.write_text('<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode"))
    _run("mkvpropedit", "-q", path, "--tags", f"all:{xml}")


@needs_tools
@pytest.mark.parametrize("language", [None, "eng"], ids=["bare", "with a language"])
def test_an_added_ac3_carries_none_of_its_aacs_statistics(rig, tmp_path, language):
    """
    FFmpeg gives the AC3 the tags of the AAC it is encoded from, so it came
    out with the AAC's BPS, frame and byte counts and the _STATISTICS_ tags
    vouching for them, all untrue of an AC3 (measured on the test library's
    file 47: BPS 330405 on a 640 kb/s AC3, 260 frames where it has 173).
    What it keeps: FFmpeg's own ENCODER and DURATION, the comment, which
    describes the mix it is made from, and Forge's marker.
    """
    source = _kept_whole(tmp_path)
    _with_statistics(source, language)
    suffix = f"-{language}" if language else ""
    was = _stream_tags(source)
    assert {f"BPS{suffix}", f"_STATISTICS_TAGS{suffix}", f"DURATION{suffix}",
            "ENCODER", "COMMENT"} <= set(was[1]), "fixture"

    assert _forge(rig, source, undo=False) == ("success", None)

    now = _stream_tags(source)
    [at] = _marked(source)
    ac3 = now.pop(at)
    inherited = [k for k in ac3 if k.split("-", 1)[0] in _COUNTS
                 or k.startswith(("_STATISTICS", "DURATION-"))]
    assert inherited == [], ac3
    assert ac3["ENCODER"].endswith(" ac3") and "DURATION" in ac3
    assert ac3["COMMENT"] == "Main mix"
    # Every other track keeps its own, the AAC's statistics included.
    assert now == was


def test_the_statistics_are_read_from_the_aac_the_ac3_is_made_from():
    probe = {"streams": [
        {"index": 0, "codec_type": "video", "tags": {"BPS": "1"}},
        {"index": 1, "codec_type": "audio", "tags": {"BPS-ger": "2", "language": "ger"}},
        {"index": 2, "codec_type": "audio", "tags": {
            "language": "eng", "title": "Surround", "COMMENT": "Main mix",
            "handler_name": "SoundHandler", "vendor_id": "[0][0][0][0]",
            "ENCODER": "Lavc aac", "ENCODER-eng": "old", "BPS": "330405",
            "NUMBER_OF_FRAMES-eng": "260", "_STATISTICS_TAGS": "BPS",
            "DURATION": "00:00:06.037", "DURATION-eng": "00:00:06.037"}},
        {"index": 3, "codec_type": "audio",
         "tags": {"language": "eng", "handler_name": "SoundHandler", "name": "Surround"}},
    ]}

    assert forge_mod.inherited_statistics(probe, 2) == (
        "ENCODER-eng", "BPS", "NUMBER_OF_FRAMES-eng", "_STATISTICS_TAGS",
        "DURATION", "DURATION-eng")
    # An MP4's AAC has none, and nothing is found for a stream not there.
    assert forge_mod.inherited_statistics(probe, 3) == ()
    assert forge_mod.inherited_statistics(probe, 9) == ()


def test_each_statistic_is_cleared_on_the_ac3_alone():
    plain = forge_mod.build_add_ac3_command("/m/in.mkv", "/m/t.tmp", 1, 2, container="mkv")
    cleared = forge_mod.build_add_ac3_command("/m/in.mkv", "/m/t.tmp", 1, 2, container="mkv",
                                              clear_tags=("BPS", "DURATION-eng"))

    # Aimed at the AC3, audio index 2 after the file's two.
    extra = ["-metadata:s:a:2", "BPS=", "-metadata:s:a:2", "DURATION-eng="]
    [at] = [i for i in range(len(cleared)) if cleared[i:i + 4] == extra]
    assert cleared[:at] + cleared[at + 4:] == plain
    assert forge_mod.build_add_ac3_command("/m/in.mkv", "/m/t.tmp", 1, 2, container="mkv",
                                           clear_tags=()) == plain


# ── When nothing can be put back, the run goes ahead as before ──────────────

@needs_tools
def test_without_mkvtoolnix_the_run_goes_ahead_as_ffmpeg_writes_it(rig, tmp_path, monkeypatch,
                                                                    caplog):
    source = _kept_whole(tmp_path)
    for name in ("MKVMERGE_PATH", "MKVEXTRACT_PATH", "MKVPROPEDIT_PATH"):
        monkeypatch.setattr(app_settings, name, str(tmp_path / "missing"))

    with caplog.at_level(logging.WARNING, logger="app.core.worker"):
        assert _forge(rig, source, undo=False) == ("success", None)

    assert any("MKVToolNix was not found" in r.getMessage() for r in caplog.records)

    # As FFmpeg wrote it: the AC3 is there, the regions are not.
    now = _state(source)
    assert sorted(t[1] for t in now["tracks"] if t[0] == "audio") == ["AAC", "AAC", "AC-3"]
    assert all(t[2] in (None, "en", "und") for t in now["tracks"])


@needs_tools
def test_mkvpropedit_failing_does_not_stop_the_run(rig, tmp_path, monkeypatch, caplog):
    source = _kept_whole(tmp_path)
    failing = tmp_path / "mkvpropedit"
    failing.write_text("#!/bin/sh\necho broken >&2\nexit 2\n")
    failing.chmod(0o755)
    monkeypatch.setattr(app_settings, "MKVPROPEDIT_PATH", str(failing))

    with caplog.at_level(logging.WARNING, logger="app.core.worker"):
        assert _forge(rig, source, undo=False) == ("success", None)

    assert "AC-3" in [t[1] for t in _state(source)["tracks"]]
    assert any("mkvpropedit could not write" in r.getMessage() for r in caplog.records)


@needs_tools
def test_tracks_that_do_not_pair_are_left_as_ffmpeg_wrote_them(tmp_path):
    (tmp_path / "library").mkdir()
    source = _kept_whole(tmp_path)
    # An output with the subtitle gone where the add should have kept it.
    produced = tmp_path / "produced.mkv"
    _run("ffmpeg", "-v", "error", "-y", "-i", source, "-i", source,
         "-map", "0:v", "-map", "0:a", "-map", "1:a:0", "-c", "copy", "-c:a:2", "ac3",
         "-f", "matroska", produced)
    before = produced.read_bytes()

    problem = mkvtoolnix.put_back_after_forge(str(source), str(produced),
                                              added_audio=2, source=1)

    assert "do not pair" in problem
    assert produced.read_bytes() == before


def test_an_unreadable_file_is_left_alone(tmp_path):
    produced = tmp_path / "produced.mkv"
    produced.write_bytes(b"not a film")

    problem = mkvtoolnix.put_back_after_forge(str(tmp_path / "gone.mkv"), str(produced),
                                              added_audio=1, source=1)

    assert "could not be read" in problem
    assert produced.read_bytes() == b"not a film"


@needs_tools
def test_an_mp4_is_not_touched(tmp_path):
    source = _streams(tmp_path / "Film.mp4", tmp_path, subtitle=False)
    before = source.read_bytes()

    assert mkvtoolnix.put_back_after_forge(str(source), str(source), added_audio=2) is None
    assert source.read_bytes() == before


# ── The tags written back ───────────────────────────────────────────────────

def test_an_aim_at_the_removed_ac3_is_taken_away_and_the_rest_kept():
    xml = """<?xml version="1.0"?>
<Tags>
 <Tag><Targets><TrackUID>5</TrackUID></Targets><Simple><Name>HANDLER_NAME</Name><String>m</String></Simple></Tag>
 <Tag><Targets><TrackUID>5</TrackUID><TrackUID>6</TrackUID></Targets><Simple><Name>ARTIST</Name><String>a</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>70</TargetTypeValue></Targets><Simple><Name>TITLE</Name><String>c</String></Simple></Tag>
</Tags>
"""
    added = ET.fromstring("<Tag><Targets><TrackUID>9</TrackUID></Targets>"
                          "<Simple><Name>HANDLER_NAME</Name><String>m</String></Simple></Tag>")

    root = ET.fromstring(mkvtoolnix._forge_tags(xml, [added], {5}))

    got = [([e.text for e in tag.findall("Targets/TrackUID")], tag.findtext("Simple/Name"))
           for tag in root.findall("Tag")]
    assert got == [(["6"], "ARTIST"), ([], "TITLE"), (["9"], "HANDLER_NAME")]


def test_no_tags_left_is_no_tags():
    xml = ('<?xml version="1.0"?><Tags><Tag><Targets><TrackUID>5</TrackUID></Targets>'
           '<Simple><Name>HANDLER_NAME</Name><String>m</String></Simple></Tag></Tags>')
    assert mkvtoolnix._forge_tags(xml, [], {5}) == ""
    assert mkvtoolnix._forge_tags("", [], set()) == ""
