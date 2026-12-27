"""
A Matroska's tag an MP4 holds, though FFmpeg shows it under more than its
name, does not keep the file from becoming one.

What a job writing an MP4 would lose is found by ffprobe's names
(probe.mp4_lost_tags), and a file that would lose any is left alone by
default (Tags an MP4 Can't Hold), unwanted tracks and all. Two kinds of name
were counted lost with nothing going (PARKED 95):

  • MOVIE/COMMENT and MOVIE/ENCODER, which mkvmerge has written for an MP4's
    comment and encoder since its version 76. FFmpeg writes neither into an
    MP4, so every MP4 it had made and MKVToolNix had put into a Matroska was
    left alone. The comment is now written under the MP4's own name
    (mkvtoolnix.mp4_tags), and the program that wrote an earlier copy of the
    file is passed over as it is without its level (probe._is_rewritten).
  • TITLE-eng, a tag in a language: a file's own title given again in English,
    or a title given only in English. FFmpeg shows and writes the second as
    the title only where it is marked the default for its language, a mark
    that means nothing more when it is there and that MKVToolNix leaves out.
    With only the marked one taken, a file was converted the first time and
    left alone once it had been reverted (the explorer's check 14).

What really goes still counts: a tag beside another of its name that says
something else, where FFmpeg may not even show the one that goes, as it shows
a TITLE tag in place of the file's own title.

Verified by mutation, 14 applied, 14 killed. Ten survived the suite as it
stood (3890 tests). Four were killed there already, by test_mp4_from_matroska's
and test_mp4_tag_loss's own cases: another value, and the file's own title, not
looked at, names told apart by their capitals, and a tag the show's rules had
already placed taken again, which only those see.

  • a tag in a language, or one naming its
    level, left out (one mutant each)       → converted, and the mapping
  • not written under the plain name, or
    not counted kept there                  → converted, and the mapping
  • another value by that name not looked
    at: any, the file's own title's, or a
    title aimed at an edition's             → beside another, a case each,
                                              and leaves the file alone
  • names told apart by their capitals      → beside another, in small
                                              letters
  • taken at any level, or aimed at an
    edition                                 → not the film's, a case each
  • written over the release date           → that test
  • the encoder passed over by its whole
    name only, or still looked for in a
    file with nothing else                  → passed over with its level
"""
import shutil
import subprocess

import pytest

from app.config import settings as app_settings
from app.core import mkvtoolnix as mkv
from app.core.probe import lost_file_tags, mp4_lost_tags, probe_file
from tests import test_kept_file_tags as _kt
from tests import test_matroska_put_back as _pb
from tests.test_mp4_from_matroska import _info, _tag

needs_tools = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe", "mkvmerge", "mkvextract", "mkvpropedit")),
    reason="needs FFmpeg and MKVToolNix")

# That file's: a file-backed database, scratch folders and an empty library.
# English audio is kept; every file here has a German track to drop.
rig = _kt.rig


# ── The mapping ──────────────────────────────────────────────────────────────

def test_a_tag_naming_the_films_level_is_written_by_its_name():
    tags = mkv.mp4_tags(_info(_tag("50", "COMMENT", "Nice", "MOVIE")))
    assert tags.metadata == {"comment": "Nice"}
    assert tags.kept_as == {("movie/comment", "Nice"): ("comment", "Nice")}


def test_the_release_date_is_not_written_over():
    """DATE_RELEASED is the MP4's date."""
    tags = mkv.mp4_tags(_info(_tag("50", "DATE_RELEASED", "1999-03-31", "MOVIE"),
                              _tag("50", "DATE", "2001", "MOVIE")))
    assert tags.metadata["date"] == "1999-03-31"


@pytest.mark.parametrize("title", ["A Film", None], ids=["the file's own title too", "alone"])
def test_so_is_one_in_a_language(title):
    tags = mkv.mp4_tags(_info(_tag("50", "TITLE", "A Film", language="eng"), title=title))
    assert tags.metadata == {"title": "A Film"}
    assert tags.kept_as == {("title-eng", "A Film"): ("title", "A Film")}


def test_and_one_with_both():
    """Shown under the first name too when it is marked the default."""
    tags = mkv.mp4_tags(_info(_tag("50", "COMMENT", "Nice", "MOVIE", language="eng")))
    assert tags.metadata == {"comment": "Nice"}
    assert tags.kept_as == {("movie/comment", "Nice"): ("comment", "Nice"),
                            ("movie/comment-eng", "Nice"): ("comment", "Nice")}


@pytest.mark.parametrize("tags, title", [
    ([_tag("50", "TITLE", "Another", language="eng")], "A Film"),
    ([_tag("50", "TITLE", "A Film"), _tag("50", "TITLE", "Another", language="eng")], None),
    ([_tag("50", "TITLE", "Le Film", language="fre"),
      _tag("50", "TITLE", "A Film", language="eng")], None),
    ([_tag("50", "TITLE", "A Film", language="eng"),
      _tag("50", "TITLE", "The Cut", aims={"edition"}, language="eng")], None),
    ([_tag("50", "COMMENT", "Nice", "MOVIE"), _tag("50", "Comment", "Another")], None),
    ([_tag("50", "TITLE", "A Film", aims={"edition"}, language="eng")], "A Film"),
    ([_tag("70", "TITLE", "A Film", language="eng")], "A Film"),
    ([_tag("70", "COMMENT", "Nice", "COLLECTION")], None),
], ids=["the file's own title", "one in no language", "another language", "an edition's",
        "a name in small letters", "aimed at an edition", "the show's", "the collection's"])
def test_nothing_is_said_of_one_beside_another_or_not_the_films(tags, title):
    """With another value under the name, one of the two would go."""
    found = mkv.mp4_tags(_info(*tags, title=title))
    assert not {name for name, _ in found.kept_as} - {"title"}
    # A title may be written: the file's own, or the one in no language.
    assert set(found.metadata) <= {"title"}


# ── The program that wrote an earlier copy ───────────────────────────────────

def _probed(**tags):
    return {"format": {"format_name": "matroska,webm", "tags": tags}}


def test_the_encoder_is_passed_over_with_its_level_too(tmp_path):
    source = _probed(**{"MOVIE/ENCODER": "Lavf62.12.103", "MOVIE/ENCODED_BY": "Someone"})
    assert lost_file_tags(source, _probed()) == ["MOVIE/ENCODED_BY"]

    # A file with nothing else has nothing to look for: no FFmpeg is run.
    assert mp4_lost_tags(_probed(**{"MOVIE/ENCODER": "Lavf62.12.103"}),
                         ffmpeg_bin=str(tmp_path / "no-ffmpeg-here")) == []


# ── Jobs ─────────────────────────────────────────────────────────────────────

def _through_mkvmerge(rig, *, comment="Nice"):
    """An MP4 with a comment, put into a Matroska by mkvmerge."""
    made = _kt._file(rig.library.parent / "made.mp4", "mp4",
                     extra=["-metadata", f"comment={comment}"])
    film = rig.library / "Film.mkv"
    subprocess.run(["mkvmerge", "-q", "-o", str(film), str(made)], check=True)
    assert _pb._shown(film).keys() == {"title", "MOVIE/COMMENT", "MOVIE/ENCODER"}
    return film


def _titled(rig, *titles, own="", marked=0):
    """A Matroska with the file's own title, a TITLE tag for each (value,
    language), and `marked` of them the default for their language."""
    made = _kt._file(rig.library.parent / "made.mkv", "matroska")
    film = rig.library / "Film.mkv"
    subprocess.run(["mkvmerge", "-q", "-o", str(film), "--title", own, str(made)], check=True)
    xml = rig.library.parent / "tags.xml"
    xml.write_text("<Tags>" + "".join(
        f"<Tag><Targets/><Simple><Name>TITLE</Name><String>{value}</String>"
        f"<TagLanguage>{language}</TagLanguage></Simple></Tag>"
        for value, language in titles) + "</Tags>")
    subprocess.run(["mkvpropedit", "-q", str(film), "--tags", f"global:{xml}"], check=True)
    if marked:
        _pb._mark_default(film, marked)
    return film


def _as_mp4(rig):
    """The film a job made an MP4 of, without its German track: its tags."""
    out = rig.library / "Film.mp4"
    assert (_kt._audio(out), (rig.library / "Film.mkv").exists()) == (["eng"], False)
    return _pb._shown(out)


def _own(tags):
    return {k: v for k, v in tags.items()
            if k not in ("major_brand", "minor_version", "compatible_brands")}


@needs_tools
@pytest.mark.parametrize("comment, kept", [("Nice", "Nice"), ("First\r\nSecond", "First\nSecond")],
                         ids=["one line", "Windows line breaks"])
def test_an_mp4_that_has_been_through_mkvmerge_is_converted(rig, comment, kept):
    _kt._set(rig, prefer_mp4_container=True)
    _through_mkvmerge(rig, comment=comment)

    assert _kt._scan_and_run(rig)[0] == [("success", None)]

    assert _own(_as_mp4(rig)) == {"title": "A Film", "comment": kept}


@needs_tools
@pytest.mark.parametrize("own, marked, shown", [
    ("A Film", 0, {"title", "TITLE-eng"}), ("A Film", 1, {"TITLE", "TITLE-eng"}),
    ("", 1, {"TITLE", "TITLE-eng"}), ("", 0, {"TITLE-eng"}),
], ids=["the file's own and in English", "and marked the default",
        "in English, marked the default", "in English alone"])
def test_a_title_in_english_is_converted(rig, own, marked, shown):
    """The last is what a revert, or a job that stays Matroska, makes of the
    one before it."""
    _kt._set(rig, prefer_mp4_container=True)
    film = _titled(rig, ("A Film", "eng"), own=own, marked=marked)
    assert _pb._shown(film) == dict.fromkeys(shown, "A Film")

    assert _kt._scan_and_run(rig)[0] == [("success", None)]

    assert _own(_as_mp4(rig)) == {"title": "A Film"}


@needs_tools
@pytest.mark.parametrize("titles, own, marked, shown, lost", [
    ([("Another", "eng")], "A Film", 0, {"title": "A Film", "TITLE-eng": "Another"},
     ["TITLE-eng"]),
    ([("Another", "eng")], "A Film", 1, {"TITLE": "Another", "TITLE-eng": "Another"},
     ["TITLE", "TITLE-eng"]),
], ids=["beside the file's own", "in place of the file's own"])
def test_a_title_that_would_go_leaves_the_file_alone(rig, titles, own, marked, shown, lost):
    """The second is the one ffprobe cannot tell from a title shown twice.
    The MP4 would have the file's own, which it hides, and neither of the two."""
    _kt._set(rig, prefer_mp4_container=True)
    film = _titled(rig, *titles, own=own, marked=marked)
    assert _pb._shown(film) == shown
    before = film.read_bytes()

    [(status, _)] = _kt._scan_and_run(rig)[0]

    assert status == "skipped"
    assert film.read_bytes() == before
    assert mp4_lost_tags(probe_file(str(film)), path=str(film)) == lost


@needs_tools
def test_a_conversion_without_the_tags_says_only_what_goes(rig):
    """Tags an MP4 Can't Hold on converting: the comment is kept and an IMDB
    tag is not."""
    from app.database.models import QueueItem

    _kt._set(rig, prefer_mp4_container=True, mp4_lost_tag_handling="drop_tags")
    film = _through_mkvmerge(rig)
    xml = rig.library.parent / "tags.xml"
    xml.write_text("<Tags><Tag><Targets><TargetType>MOVIE</TargetType></Targets>" + "".join(
        f"<Simple><Name>{name}</Name><String>{value}</String></Simple>"
        for name, value in (("COMMENT", "Nice"), ("IMDB", "tt1"))) + "</Tag></Tags>")
    subprocess.run(["mkvpropedit", "-q", str(film), "--tags", f"global:{xml}"], check=True)

    assert _kt._scan_and_run(rig)[0] == [("success", None)]

    assert _own(_as_mp4(rig)) == {"title": "A Film", "comment": "Nice"}
    with rig.Session() as db:
        assert "cannot hold (MOVIE/IMDB)" in db.query(QueueItem).one().reason


@needs_tools
def test_without_mkvtoolnix_the_comment_is_still_lost(rig, monkeypatch):
    """Nothing reads the tag's level then, so nothing would write it."""
    film = _through_mkvmerge(rig)
    monkeypatch.setattr(app_settings, "MKVMERGE_PATH", str(rig.library / "gone"))
    assert mp4_lost_tags(probe_file(str(film)), path=str(film)) == ["MOVIE/COMMENT"]
