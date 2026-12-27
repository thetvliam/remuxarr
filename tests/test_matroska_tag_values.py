"""
A Matroska's tag given more than once, a title of its own beside a TITLE tag,
and a tag that names its level, through a job.

FFmpeg holds one value for a name. Of two GENRE tags it kept the last. A
TITLE tag took the place of the file's own title, the segment's, a blank one
too, which left none. A level's name it wrote into the tag's (MOVIE/COMMENT,
from the comment of an MP4 that mkvmerge had made a Matroska), and the file
was then refused a conversion to MP4 over a tag no MP4 holds. Nothing said
so: ffprobe, which the check for lost tags compares by, shows one value too.
A job that keeps the file Matroska now writes it with mkvmerge, or puts the
tags back after FFmpeg, as for chapter editions (mkvtoolnix.benefits).

Verified by mutation, 8 applied, 8 killed, each surviving first the whole
suite as it stood (4035 tests), in two runs of several together:

  • a tag given twice, a hidden title or a
    level's name not a reason (one mutant
    each)                                   → keeps them all, that case each
  • names told apart by their capitals      → told apart by capitals
  • two tracks' tags taken for one          → a comment each
  • one value given twice counted           → one value twice
  • an edition's title passed over          → an edition's title
  • a blank TITLE tag passed over           → a blank title tag

A conversion to MP4 lost the same, and gave an episode its show's title where
a TITLE tag gives that. The MP4 now gets the file's own title
(mkvtoolnix.mp4_tags), and a value that would still go counts as lost, though
ffprobe does not show it: at the scan, for Tags an MP4 Can't Hold, and before
the file is replaced (probe.lost_file_tags). Verified by mutation, 7 applied,
7 killed, each surviving the same suite first, but for the tests of two files
that hold the mapping's whole answer, brought to the new one:

  • the file's own title not written        → loses nothing, two titles
  • an episode's title written only with
    its level named                         → the show's after the episode's
  • the others not looked for by the scan   → counts as lost
  • nor by the job's check                  → did not know
  • a blank one looked for                  → a blank one beside it
  • only the film's own level looked at     → at two levels
  • one aimed at an edition passed over     → every other tag

One more was already caught, by those two files: a value the MP4 has under
another name looked for.

The tags every muxer writes for itself (probe.REWRITTEN_TAGS) were then looked
for with the others. A Matroska that FFmpeg had made from an MP4 holds that
file's brands as tags, one from an AVI its software, and neither became an MP4
any more: left alone, or, with no tag of its own to look for beforehand, a job
that failed. Verified by mutation, 2 applied, 2 killed, both surviving the
whole suite as it stood (4156 tests):

  • them looked for again                   → the brands of the MP4, both, and
                                              the program that wrote it, both
  • passed over by their whole name only    → the program that wrote it, one
                                              naming its level
"""
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest

from app.core import mkvtoolnix as mkv
from app.core.probe import mp4_lost_tags, probe_file
from tests import test_kept_file_tags as _kt
from tests.test_mp4_from_matroska import _info, _tag

needs_tools = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe", "mkvmerge", "mkvextract", "mkvpropedit")),
    reason="needs FFmpeg and MKVToolNix")

# That file's: a file-backed database, scratch folders and an empty library.
# English audio is kept; every file here has another track to drop.
rig = _kt.rig


def _xml(*tags):
    """Tags as mkvpropedit takes them, each (name, value) or, at a level,
    (name, value, TargetTypeValue, TargetType or None)."""
    made = ""
    for name, value, *at in tags:
        targets = ""
        if at:
            targets = f"<TargetTypeValue>{at[0]}</TargetTypeValue>"
            targets += f"<TargetType>{at[1]}</TargetType>" if at[1] else ""
        made += (f"<Tag><Targets>{targets}</Targets><Simple><Name>{name}</Name>"
                 f"<String>{value}</String></Simple></Tag>")
    return f"<Tags>{made}</Tags>"


def _film(rig, *tags, title=None, language="eng", on="global"):
    """A film with a second track to drop, these tags and this title."""
    film = _kt._file(rig.library / "Film.mkv", "matroska", audio=(language, "ger"))
    xml = rig.library.parent / "tags.xml"
    xml.write_text(_xml(*tags))
    subprocess.run(["mkvpropedit", "-q", str(film), "--edit", "info",
                    *(["--set", f"title={title}"] if title else ["--delete", "title"])], check=True)
    subprocess.run(["mkvpropedit", "-q", str(film), "--tags", f"{on}:{xml}"], check=True)
    return film


def _held(film):
    """The title of the file's own, and every tag someone wrote in it."""
    out = subprocess.run(["mkvextract", str(film), "tags", "-"],
                         check=True, capture_output=True, text=True).stdout
    tags = [(tag.findtext("Targets/TargetTypeValue") or "50", tag.findtext("Targets/TargetType"),
             simple.findtext("Name"), simple.findtext("String") or "")
            for tag in (ET.fromstring(out).findall("Tag") if out.strip() else [])
            for simple in tag.findall("Simple")
            if not mkv.is_statistics_tag(simple.findtext("Name"))]
    return mkv.read_matroska(str(film)).title, tags


# ── Which files FFmpeg would lose some of ────────────────────────────────────

TWICE, TITLE, LEVEL = ("a tag given more than once", "a title of its own beside a TITLE tag",
                       "tags that name their level")


@pytest.mark.parametrize("tags, title, reasons", [
    ([_tag("50", "GENRE", "Drama"), _tag("50", "GENRE", "Comedy")], None, [TWICE]),
    ([_tag("50", "GENRE", "Drama"), _tag("50", "Genre", "Comedy")], None, [TWICE]),
    ([_tag("50", "GENRE", "Drama"), _tag("50", "GENRE", "Drama")], None, []),
    ([_tag("50", "GENRE", "Drama"), _tag("50", "MOOD", "Dark")], None, []),
    ([_tag("50", "TITLE", "Another")], "A Film", [TITLE]),
    ([_tag("50", "TITLE", "")], "A Film", [TITLE]),
    ([_tag("50", "Title", "Another", aims={"edition"})], "A Film",
     ["tags at other levels or aimed at chapters", TITLE]),
    ([_tag("50", "TITLE", "A Film")], "A Film", []),
    ([_tag("50", "TITLE", "Another")], None, []),
    ([_tag("50", "TITLE", "Another", aims={"track"})], "A Film", []),
    ([_tag("50", "COMMENT", "Nice", "MOVIE")], None, [LEVEL]),
], ids=["two genres", "told apart by capitals", "one value twice", "two names", "another title",
        "a blank title", "an edition's title", "the same title", "no title of its own",
        "a track's title", "a level by name"])
def test_what_makes_a_job_keep_more_than_ffmpeg_would(tags, title, reasons):
    assert mkv.benefits(_info(*tags, title=title), kept=[], retagged={}) == reasons


# ── Jobs that keep a file Matroska ───────────────────────────────────────────

@needs_tools
@pytest.mark.parametrize("language", ["eng", "fra"], ids=["by mkvmerge", "by FFmpeg"])
@pytest.mark.parametrize("tags, title", [
    ([("GENRE", "Drama"), ("GENRE", "Comedy")], None),
    ([("TITLE", "Another Name")], "The Film"),
    ([("COMMENT", "Nice", 50, "MOVIE")], None),
], ids=["two genres", "two titles", "a level by name"])
def test_a_job_that_keeps_it_matroska_keeps_them_all(rig, tags, title, language):
    """FFmpeg writes a file with a track tagged fra, and what it drops is
    put back."""
    _kt._set(rig, prefer_mp4_container=False, keep_audio_languages=["eng", "fre"])
    film = _film(rig, *tags, title=title, language=language)
    before = _held(film)
    assert len(before[1]) == len(tags) and before[0] == title

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    assert _kt._audio(film) == [language]
    assert _held(film) == before


@needs_tools
def test_a_blank_title_tag_does_not_take_the_files_own_title(rig):
    _kt._set(rig, prefer_mp4_container=False)
    film = _film(rig, ("TITLE", "&#32;"), title="The Film")

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    assert _held(film)[0] == "The Film"


@needs_tools
def test_two_tracks_with_a_comment_each_are_not_one_tag_twice(rig):
    film = _film(rig, ("COMMENT", "Main mix"), on="track:a1")
    xml = rig.library.parent / "tags.xml"
    xml.write_text(_xml(("COMMENT", "Second mix")))
    subprocess.run(["mkvpropedit", "-q", str(film), "--tags", f"track:a2:{xml}"], check=True)

    assert mkv.benefits(mkv.read_matroska(str(film)), kept=[0, 1, 2], retagged={}) == []


@needs_tools
def test_an_mp4s_comment_can_still_go_back_into_an_mp4_after_a_job(rig):
    """mkvmerge gives it a level, MOVIE. FFmpeg wrote that into its name, and
    the next conversion was refused over a tag no MP4 holds."""
    _kt._set(rig, prefer_mp4_container=False)
    film = _film(rig, ("COMMENT", "Nice", 50, "MOVIE"))
    _kt._scan_and_run(rig)

    assert _kt._audio(film) == ["eng"]
    assert mp4_lost_tags(probe_file(str(film)), path=str(film)) == []


# ── Jobs that make it an MP4 ─────────────────────────────────────────────────

SHOW = ("TITLE", "The Show", 70, None)


@pytest.mark.parametrize("tags, title, expected", [
    ([_tag("50", "TITLE", "")], "The Film", "The Film"),
    ([_tag("50", "TITLE", "Another Name")], "The Film", "The Film"),
    ([_tag("70", "TITLE", "The Show")], "The Episode", "The Episode"),
    ([_tag("50", "TITLE", "The Episode"), _tag("70", "TITLE", "The Show")], None, "The Episode"),
    ([_tag("50", "TITLE", "The Film")], "The Film", None),
], ids=["a blank title tag", "another", "the show's", "the episode's in a tag",
        "FFmpeg writes it itself"])
def test_the_title_an_mp4_is_given(tags, title, expected):
    assert mkv.mp4_tags(_info(*tags, title=title)).metadata.get("title") == expected


def test_every_other_tag_of_the_file_is_looked_for():
    """Not one that is in the MP4 under another name, nor a track's."""
    found = mkv.mp4_tags(_info(
        _tag("70", "TITLE", "The Show"), _tag("50", "GENRE", "Drama", aims={"edition"}),
        _tag("50", "Genre", "Comedy"), _tag("50", "GENRE", "Mix", aims={"track"})))
    assert found.others == (("genre", "Drama"), ("genre", "Comedy"))


@needs_tools
@pytest.mark.parametrize("tags, title, expected", [
    ([("TITLE", "&#32;")], "The Film", {"title": "The Film"}),
    ([SHOW], "The Episode", {"title": "The Episode", "show": "The Show"}),
    ([("TITLE", "The Episode"), SHOW], None, {"title": "The Episode", "show": "The Show"}),
    ([("GENRE", "Drama"), ("GENRE", "Drama")], None, {"genre": "Drama"}),
    ([("GENRE", "&#32;"), ("GENRE", "Drama")], None, {"genre": "Drama"}),
    ([("GENRE", "Drama&#13;&#10;Comedy")], None, {"genre": "Drama\r\nComedy"}),
], ids=["a blank title tag", "the show's title", "the show's after the episode's",
        "one value twice", "a blank one beside it", "Windows line breaks"])
def test_a_conversion_that_loses_nothing_is_made(rig, tags, title, expected):
    _kt._set(rig, prefer_mp4_container=True)
    _film(rig, *tags, title=title)

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    held = _kt._file_tags(rig.library / "Film.mp4")
    assert {k: held.get(k) for k in ("title", "show", "genre") if k in held} == expected


def _converts(rig, film):
    """Whether no tag of the film counts as lost, and a job makes it an MP4."""
    _kt._set(rig, prefer_mp4_container=True)
    assert mp4_lost_tags(probe_file(str(film)), path=str(film)) == []
    assert _kt._scan_and_run(rig)[0] == [("success", None)]
    return _kt._audio(rig.library / "Film.mp4") == ["eng"]


@needs_tools
@pytest.mark.parametrize("title", ["A Film", ""], ids=["with a title", "with no tag of its own"])
def test_the_brands_of_the_mp4_it_was_made_from_are_not_lost(rig, title):
    """FFmpeg gives them to a Matroska as tags, and the next MP4 has its own.
    Without a title the scan has nothing to look for, so only the job's own
    check saw them."""
    made = _kt._file(rig.library.parent / "made.mp4", "mp4",
                     extra=["-brand", "mp42", "-metadata", f"title={title}"])
    film = rig.library / "Film.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(made), "-map", "0", "-c", "copy", str(film)],
                   check=True)
    held = _kt._file_tags(film)
    assert (held["major_brand"], held.get("title", "")) == ("mp42", title)

    assert _converts(rig, film)

    assert _kt._file_tags(rig.library / "Film.mp4")["major_brand"] == "isom"


@needs_tools
@pytest.mark.parametrize("tags", [
    [("SOFTWARE", "MEncoder")],
    [("SOFTWARE", "MEncoder", 50, "MOVIE"), ("SOFTWARE", "Lavf62.12.103")],
], ids=["from an AVI", "one naming its level"])
def test_the_program_that_wrote_it_is_not_lost(rig, tags):
    """FFmpeg gives a Matroska made from an AVI that file's as SOFTWARE."""
    film = _film(rig, *tags, title="A Film")

    assert _converts(rig, film)


TWO_GENRES = [("GENRE", "Drama"), ("GENRE", "Comedy")]


@needs_tools
@pytest.mark.parametrize("tags, title, named", [
    (TWO_GENRES, None, ["GENRE"]),
    ([("TITLE", "Another Name")], "The Film", ["TITLE"]),
    ([("GENRE", "Drama", 70, None), ("GENRE", "Comedy")], None, ["GENRE"]),
], ids=["two genres", "two titles", "at two levels"])
def test_a_tag_that_would_go_counts_as_lost(rig, tags, title, named):
    """ffprobe shows one of them, so it has to be looked for."""
    _kt._set(rig, prefer_mp4_container=True)
    film = _film(rig, *tags, title=title)
    before = _kt._digest(film)

    assert mp4_lost_tags(probe_file(str(film)), path=str(film)) == named
    assert _kt._scan_and_run(rig)[0] == [("skipped", None)]
    assert _kt._digest(film) == before


@needs_tools
def test_told_to_drop_them_a_job_converts_with_the_files_own_title(rig):
    _kt._set(rig, prefer_mp4_container=True, mp4_lost_tag_handling="drop_tags")
    _film(rig, *TWO_GENRES, ("TITLE", "Another Name"), title="The Film")

    jobs, _ = _kt._scan_and_run(rig)

    assert jobs == [("success", None)]
    held = _kt._file_tags(rig.library / "Film.mp4")
    assert (held["title"], held["genre"]) == ("The Film", "Comedy")


@needs_tools
def test_a_job_that_did_not_know_is_stopped(rig, monkeypatch):
    _kt._set(rig, prefer_mp4_container=True)
    _kt._not_known_beforehand(monkeypatch)
    film = _film(rig, *TWO_GENRES)
    before = _kt._digest(film)

    [(status, error)], _ = _kt._scan_and_run(rig)

    assert status == "failed"
    assert "It would lose: GENRE." in error
    assert _kt._digest(film) == before
