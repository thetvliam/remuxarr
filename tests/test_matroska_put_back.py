"""
What a job's tool drops of a Matroska it writes is put back with mkvpropedit
(mkvtoolnix.put_back_after_job), as after an AC3 Forge run or a revert.

Two ways a job came out with less than it was given, both met with a file of
two cuts, which the user's own test file was one of (PARKED 93):

  • FFmpeg writes a file mkvmerge would change (a kept track tagged fra,
    which mkvmerge writes as fre) or could not write. It dropped every
    edition after the first and the flag that makes chapters ordered, so the
    next re-check found none and made the file an MP4.
  • mkvmerge 104.0 gives the editions of a file it did not write itself new
    UIDs, and drops the tags aimed at them: each cut's own title. The job was
    refused over those tags (worker._lost_tags_error), and every scan held
    the file back.

Where nothing can be put back, a file whose chapters set the order it plays in
is left as it was (worker.LOST_PLAY_ORDER); any other is written as FFmpeg
leaves it, with the reason in the log.

Verified by mutation, 25 applied, 25 killed. 23 survived the whole suite as it
stood (3849 tests, one of them brought to the new behaviour). The other two,
the hook taken for given on a run that has none, alone or extracting
subtitles, were killed there already, by 25 tests and by 7.

  • FFmpeg's output not put back, in a run
    alone or beside an extracted subtitle   → comes out whole, one case each
  • the regions, the track UIDs, the
    chapters, the tags, the attachments'
    UIDs or the file's title and segment
    left out (one mutant each), or a dropped
    track's tags left in                    → comes out whole
  • mkvmerge's output not put back          → titles on the editions
  • its failure sent to FFmpeg              → titles that cannot be put back
  • put back where nothing was lost, by
    either tool, or into an MP4             → not touched, both tests
  • a track given another language getting
    its old region                          → that test
  • no mkvpropedit, tracks that do not
    pair, a file that cannot be read, or one
    numbered otherwise, not looked for      → cannot be sure, a case each
  • the failure logged as a success         → written as FFmpeg leaves it
  • a lost order not refused                → left as it was, and Forge
  • such a refusal queued by every scan     → left as it was
  • an MP4 read for chapters                → only a Matroska is asked
"""
import asyncio
import logging

import pytest

from app.config import settings as app_settings
from app.core import mkvtoolnix as mkv
from app.core.probe import probe_file
from tests import test_forge_matroska_metadata as _fm
from tests import test_kept_file_tags as _kt

rig = _kt.rig

pytestmark = _fm.needs_tools

# Two cuts, the first playing the film's second second alone.
CHAPTERS = """<?xml version="1.0"?>
<Chapters>
 <EditionEntry><EditionUID>101</EditionUID><EditionFlagDefault>1</EditionFlagDefault>
  <EditionFlagOrdered>{ordered}</EditionFlagOrdered>
  <ChapterAtom><ChapterUID>11</ChapterUID><ChapterTimeStart>00:00:01.000</ChapterTimeStart>
   <ChapterTimeEnd>00:00:02.000</ChapterTimeEnd>
   <ChapterDisplay><ChapterString>The film</ChapterString><ChapterLanguage>eng</ChapterLanguage></ChapterDisplay>
   <ChapterDisplay><ChapterString>Le film</ChapterString><ChapterLanguage>fre</ChapterLanguage></ChapterDisplay>
  </ChapterAtom>
 </EditionEntry>
 <EditionEntry><EditionUID>102</EditionUID>
  <ChapterAtom><ChapterUID>21</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Everything</ChapterString><ChapterLanguage>eng</ChapterLanguage></ChapterDisplay></ChapterAtom>
 </EditionEntry>
</Chapters>
"""

TAGS = """<?xml version="1.0"?>
<Tags>
 <Tag><Targets><TargetTypeValue>70</TargetTypeValue></Targets>
  <Simple><Name>TITLE</Name><String>The Collection</String></Simple></Tag>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue><EditionUID>102</EditionUID></Targets>
  <Simple><Name>TITLE</Name><String>Full Transfer</String><TagLanguage>eng</TagLanguage></Simple></Tag>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue><EditionUID>101</EditionUID></Targets>
  <Simple><Name>TITLE</Name><String>Presentation</String><TagLanguage>eng</TagLanguage></Simple></Tag>
 <Tag><Targets><TargetTypeValue>50</TargetTypeValue><AttachmentUID>301</AttachmentUID></Targets>
  <Simple><Name>COMMENT</Name><String>About the font</String></Simple></Tag>
</Tags>
"""


# A comment typed on Windows, and a tag that holds one space.
FROM_WINDOWS = """ <Tag><Targets/>
  <Simple><Name>COMMENT</Name><String>First line&#13;&#10;Second line</String></Simple>
  <Simple><Name>SUMMARY</Name><String>&#32;</String></Simple></Tag>
</Tags>
"""


def _film(folder, *, language, ordered=1, subtitle=False, tags=TAGS):
    """
    Film.mkv as FFmpeg writes it: video, an AAC 5.1 in language, German
    stereo to drop, a comment on each, a font and a date to the quarter
    second, with an English SubRip when asked. Then, by mkvpropedit, the two
    cuts and a title for each, the collection's title (tags), a title of the
    file's own and a region on the kept audio.
    """
    font, srt = folder / "a.ttf", folder / "en.srt"
    font.write_bytes(b"\0\1\0\0" + b"font" * 200)
    srt.write_text("1\n00:00:00,200 --> 00:00:01,000\nHello\n")
    film = folder / "Film.mkv"
    _fm._run("ffmpeg", "-v", "error", "-y",
             "-f", "lavfi", "-i", "testsrc=size=64x36:rate=10:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=550:duration=2",
             *(["-i", srt] if subtitle else []), "-map", "0", "-map", "1", "-map", "2",
             *(["-map", "3"] if subtitle else []),
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-ac:a:0", "6", "-ac:a:1", "2", "-c:s", "copy",
             "-metadata:s:a:0", f"language={language}", "-metadata:s:a:0", "comment=Main mix",
             "-metadata:s:a:1", "language=ger", "-metadata:s:a:1", "comment=Second mix",
             "-metadata:s:s:0", "language=eng",
             "-disposition:a:0", "default", "-disposition:a:1", "0",
             "-metadata", "creation_time=2026-01-02T03:04:05.250000Z",
             "-attach", font, "-metadata:s:t:0", "mimetype=font/ttf", film)
    chapters, tag_xml = folder / "chapters.xml", folder / "tags.xml"
    chapters.write_text(CHAPTERS.format(ordered=ordered))
    tag_xml.write_text(tags)
    _fm._run("mkvpropedit", film, "--edit", "info", "--set", "title=A Film",
             "--edit", "track:a1", "--set", f"language-ietf={language[:2]}-CA",
             "--chapters", chapters, "--attachment-uid", "301", "--update-attachment", "1")
    _fm._run("mkvpropedit", film, "--tags", f"global:{tag_xml}")
    for made in (font, srt, chapters, tag_xml):
        made.unlink()
    return film


def _mark_default(film, tags):
    """
    Mark this many tags as the default for their language (TagDefault 1), as
    the user's file has its titles. Left out it means the same, so
    MKVToolNix never writes it: it goes in over the TagLanguageBCP47 of "en"
    beside it, which is as long. FFmpeg then shows each tag twice.
    """
    ietf, default = b"\x44\x7b\x82en", b"\x44\x84\x82\x00\x01"
    data = film.read_bytes()
    assert data.count(ietf) == tags
    film.write_bytes(data.replace(ietf, default))


def _shown(path):
    """The file's own tags as ffprobe shows them."""
    return {name: value for name, value in probe_file(str(path))["format"]["tags"].items()
            if name.lower() not in ("encoder", "creation_time")}


def _state(path):
    """test_forge_matroska_metadata's, with the date and the attachments."""
    found = _fm._identify(path)
    return {**_fm._state(path), "date": mkv.read_date_utc(str(path)),
            "attachments": [(a["file_name"], a["properties"]["uid"]) for a in found["attachments"]]}


def _without_track(state, position):
    """What a job dropping one track should leave: neither it nor its tags."""
    uid = str(state["tracks"][position][3])
    return {**state, "tracks": [t for n, t in enumerate(state["tracks"]) if n != position],
            "tags": [t for t in state["tags"] if ("TrackUID", uid) not in t[0]]}


def _writer(path):
    return _fm._identify(path)["container"]["properties"]["writing_application"]


def _broken(tmp_path, monkeypatch):
    """An mkvpropedit that is there and fails."""
    failing = tmp_path / "mkvpropedit"
    failing.write_text("#!/bin/sh\necho broken >&2\nexit 2\n")
    failing.chmod(0o755)
    monkeypatch.setattr(app_settings, "MKVPROPEDIT_PATH", str(failing))


@pytest.fixture
def watched(monkeypatch):
    """Each file put_back_after_job is asked for."""
    asked = []
    real = mkv.put_back_after_job
    monkeypatch.setattr(mkv, "put_back_after_job",
                        lambda source, *args: asked.append(source) or real(source, *args))
    return asked


# ── Jobs ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("subtitle", [False, True], ids=["alone", "beside an extracted subtitle"])
def test_a_matroska_ffmpeg_has_to_write_comes_out_whole(rig, subtitle):
    """And stays Matroska at the next scan, with Prefer MP4 on: its chapters
    still say so."""
    _kt._set(rig, prefer_mp4_container=True, keep_audio_languages=["fre"],
             extract_text_subtitles_to_srt=True, keep_subtitle_languages=["eng"],
             font_attachment_handling="always_keep")
    film = _film(rig.library, language="fra", subtitle=subtitle)
    before = _state(film)
    assert [t[0] for t in before["tracks"]] == ["video", "audio", "audio"] + ["subtitles"] * subtitle

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    assert _writer(film).startswith("Lavf")
    after = _without_track(before, 2)
    if subtitle:
        after = _without_track(after, 2)
        assert (rig.library / "Film.en.srt").exists()
    assert _state(film) == after

    _, stats = _kt._scan_and_run(rig)
    assert (stats.queued, film.exists()) == (0, True)


def test_titles_on_the_editions_do_not_stop_a_job(rig):
    """The user's file: mkvmerge writes it, and dropped them."""
    _kt._set(rig, prefer_mp4_container=True)
    film = _film(rig.library, language="eng")
    before = _state(film)

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    assert _writer(film).startswith("mkvmerge")
    after, wanted = _state(film), _without_track(before, 2)
    # mkvmerge writes a BCP 47 language beside every old one.
    assert [t[3] for t in after.pop("tracks")] == [t[3] for t in wanted.pop("tracks")]
    assert after == wanted


@pytest.mark.parametrize("language, writer", [("eng", "mkvmerge"), ("fra", "Lavf")])
def test_titles_marked_default_for_their_language_do_not_stop_one_either(rig, language, writer):
    """The user's file as it is: refused over TITLE once the titles were
    being put back, though they all were."""
    _kt._set(rig, keep_audio_languages=["eng", "fre"])
    film = _film(rig.library, language=language)
    _mark_default(film, 2)
    before = _state(film)
    assert _shown(film)["TITLE"] == _shown(film)["TITLE-eng"] == "Presentation"

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    assert _writer(film).startswith(writer)
    assert _state(film)["tags"] == _without_track(before, 2)["tags"]
    assert (_shown(film)["TITLE"], _shown(film)["TITLE-eng"]) == ("The Collection", "Presentation")


@pytest.mark.parametrize("how", ["job", "Forge"])
def test_nor_does_such_a_tag_on_an_ordinary_film(rig, tmp_path, how):
    """One English credit, no chapters. mkvmerge writes the job, for the
    kept track's region."""
    film = _fm._streams(rig.library / "Film.mkv", tmp_path, subtitle=False)
    (tmp_path / "tags.xml").write_text(
        "<Tags><Tag><Targets/><Simple><Name>DIRECTOR</Name><String>A. Person</String>"
        "<TagLanguage>eng</TagLanguage></Simple></Tag></Tags>")
    _fm._run("mkvpropedit", film, "--edit", "track:a1", "--set", "language-ietf=en-GB",
             "--edit", "track:a2", "--set", "language=ger",
             "--tags", f"global:{tmp_path / 'tags.xml'}")
    _mark_default(film, 1)
    assert _shown(film) == {"DIRECTOR": "A. Person", "DIRECTOR-eng": "A. Person"}

    if how == "job":
        assert _kt._scan_and_run(rig)[0] == [("success", None)]
        assert _writer(film).startswith("mkvmerge")
    else:
        _kt._set(rig, keep_audio_languages=["eng", "ger"])
        assert _fm._forge(rig, film, undo=True) == ("success", "undone")

    assert _shown(film) == {"DIRECTOR-eng": "A. Person"}


@pytest.mark.parametrize("how", ["FFmpeg", "mkvmerge", "Forge"])
def test_nor_do_windows_line_breaks_or_a_blank_tag(rig, how):
    """
    Refused as losing the comment and the summary, by a job either tool wrote
    and by every Forge run. What comes back is what MKVToolNix makes of them,
    which docs/features.md says: the comment's lines, broken by a line feed.
    """
    _kt._set(rig, keep_audio_languages=["eng", "fre"])
    film = _film(rig.library, language="fra" if how == "FFmpeg" else "eng",
                 tags=TAGS.replace("</Tags>\n", FROM_WINDOWS))
    shown = _shown(film)
    assert (shown["COMMENT"], shown["SUMMARY"]) == ("First line\r\nSecond line", " ")

    if how == "Forge":
        _kt._set(rig, keep_audio_languages=["eng", "ger"])
        assert _fm._forge(rig, film, undo=True) == ("success", "undone")
    else:
        assert _kt._scan_and_run(rig)[0] == [("success", None)]
        assert _writer(film).startswith({"FFmpeg": "Lavf", "mkvmerge": "mkvmerge"}[how])

    shown = _shown(film)
    assert (shown["COMMENT"], shown.get("SUMMARY", "")) == ("First line\nSecond line", "")


# ── Where nothing can be put back ────────────────────────────────────────────

@pytest.mark.parametrize("missing", ["mkvpropedit", "MKVToolNix"])
def test_a_file_with_an_order_to_lose_is_left_as_it_was(rig, tmp_path, monkeypatch, missing):
    _kt._set(rig, keep_audio_languages=["fre"])
    film = _film(rig.library, language="fra")
    before = film.read_bytes()
    if missing == "mkvpropedit":
        _broken(tmp_path, monkeypatch)
    else:
        for name in ("MKVMERGE_PATH", "MKVEXTRACT_PATH", "MKVPROPEDIT_PATH"):
            monkeypatch.setattr(app_settings, name, str(tmp_path / "gone"))

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("failed", rig.worker.LOST_PLAY_ORDER)]
    assert film.read_bytes() == before
    assert _kt._leftovers(rig) == (["Film.mkv"], 0)

    # The same job would end the same way: not run again by every scan.
    jobs, stats = _kt._scan_and_run(rig)
    assert (len(jobs), stats.held, stats.queued) == (1, 1, 0)


def test_any_other_is_written_as_ffmpeg_leaves_it(rig, tmp_path, monkeypatch, caplog):
    _kt._set(rig, keep_audio_languages=["fre"])
    film = _film(rig.library, language="fra", ordered=0)
    _broken(tmp_path, monkeypatch)

    with caplog.at_level(logging.INFO, logger="app.core.ffmpeg"):
        jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    assert len(mkv.read_matroska(str(film)).editions) == 1
    [said] = [r.getMessage() for r in caplog.records if "put back" in r.getMessage()]
    assert "FFmpeg dropped" in said and "2 chapter editions" in said
    assert "mkvpropedit could not write" in said


def test_titles_that_cannot_be_put_back_still_stop_a_job(rig, tmp_path, monkeypatch, caplog):
    """Not handed to FFmpeg instead, which would keep one title, as the
    file's own, and drop the editions it was for."""
    film = _film(rig.library, language="eng", ordered=0)
    before = film.read_bytes()
    _broken(tmp_path, monkeypatch)

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("failed", f"{rig.worker.LOST_TAGS} It would lose: TITLE-eng.")]
    assert film.read_bytes() == before
    assert "tags aimed at chapter editions" in caplog.text


def test_forge_leaves_such_a_file_as_it_was_too(rig, tmp_path, monkeypatch):
    film = _film(rig.library, language="eng")
    before = film.read_bytes()
    _broken(tmp_path, monkeypatch)

    assert _fm._forge(rig, film, undo=False) == ("failed", None)
    assert film.read_bytes() == before


# ── Only where there is something to put back ────────────────────────────────

def test_a_file_that_loses_nothing_is_not_touched_again(rig, watched):
    """One FFmpeg writes whole, and one mkvmerge does."""
    plain = rig.library / "Plain.mkv"
    film = _film(rig.library, language="eng")
    _fm._run("ffmpeg", "-v", "error", "-y", "-i", film, "-map", "0:v", "-map", "0:a",
             "-map_metadata", "-1", "-map_chapters", "-1", "-c", "copy",
             "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=ger", plain)
    _fm._run("mkvpropedit", film, "--tags", "all:")

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)] * 2
    assert (_writer(film)[:8], _writer(plain)[:4]) == ("mkvmerge", "Lavf")
    assert watched == []


def test_a_conversion_to_mp4_is_not_touched(rig, watched):
    """An MP4 holds none of it, and mkvpropedit cannot open one."""
    _kt._set(rig, prefer_mp4_container=True, mp4_lost_tag_handling="drop_tags",
             font_attachment_handling="always_remove")
    _film(rig.library, language="eng", ordered=0)

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    assert (rig.library / "Film.mp4").exists()
    assert watched == []


def test_only_a_matroska_is_asked_about_its_chapters(rig, tmp_path, monkeypatch):
    """Any other file would be read for EBML it does not have, with a
    warning in the log for every job on an MP4."""
    clip = tmp_path / "clip.mp4"
    _fm._run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac", clip)
    asked = []
    monkeypatch.setattr(mkv, "has_ordered_chapters", lambda path: asked.append(path) or False)

    assert asyncio.run(rig.worker._lost_tags_error(str(clip), str(clip))) is None
    assert asked == []


# ── The write itself ─────────────────────────────────────────────────────────

def _copied(film, *maps):
    out = film.with_name("out.mkv")
    _fm._run("ffmpeg", "-v", "error", "-y", "-i", film, *(a for m in maps for a in ("-map", m)),
             "-c", "copy", "-f", "matroska", out)
    return out


def test_a_track_given_another_language_does_not_get_its_old_one_back(tmp_path):
    film = _film(tmp_path, language="eng")
    out = _copied(film, "0:0", "0:1", "0:2")

    assert mkv.put_back_after_job(str(film), str(out), [0, 1, 2], {}) is None
    assert _fm._state(out)["tracks"][1][2] == "en-CA"

    out = _copied(film, "0:0", "0:1", "0:2")
    assert mkv.put_back_after_job(str(film), str(out), [0, 1, 2], {1: "ita"}) is None
    assert _fm._state(out)["tracks"][1][2] != "en-CA"


@pytest.mark.parametrize("case, reason", [
    ("no mkvpropedit", "mkvpropedit was not found"),
    ("a track short", "its tracks do not pair with the output's"),
    ("no output", "it could not be read"),
    ("other numbers", "numbers them differently from ffprobe"),
])
def test_nothing_is_written_when_it_cannot_be_sure(tmp_path, monkeypatch, case, reason):
    film = _film(tmp_path, language="eng")
    out = _copied(film, "0:0", "0:1")
    kept, target = [0, 1], out
    if case == "no mkvpropedit":
        monkeypatch.setattr(app_settings, "MKVPROPEDIT_PATH", str(tmp_path / "gone"))
    elif case == "a track short":
        kept = [0, 1, 2]
    elif case == "no output":
        target = tmp_path / "gone.mkv"
    else:
        monkeypatch.setattr(mkv, "_tracks_as_probed", lambda *_: None)
    before = out.read_bytes()

    assert reason in mkv.put_back_after_job(str(film), str(target), kept, {})
    assert out.read_bytes() == before
