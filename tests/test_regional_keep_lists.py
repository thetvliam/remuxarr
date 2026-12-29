"""
Keep Audio and Subtitle Languages entries with a region or a script
(langcodes.keep_entry, decision._keep_list, decision._regional_match).

A plain code (spa) matches a track's old code, as before, and so keeps every
Spanish track. An entry with a region or a script (es-419) matches the
track's BCP 47 language, which only a Matroska file carries and which
Track.language_ietf stores, so es-419 keeps Latin American Spanish and drops
Spain's, which a real web release carries side by side. A track whose file
records no BCP 47 language for it (an MP4, a Matroska written without them,
one whose codes could not be read) matches a regional entry by its language,
as does one the job gives a language of its own (a Language Review answer,
the Fix pass), whose old region the new language replaces.

Before this, an entry such as pt-BR was saved as pt-br, matched no track, and
every Portuguese track was dropped without a word: an entry that is not a
code is now refused with a message.

Verified by mutation, 19 applied, 19 killed. Run first against the suite as
it stood before this file, two (regional entries read as plain codes, an
entry that is not a code accepted) survived all 3107 tests. Killed now,
each by the test for its behaviour:

  • regional entries read as plain codes; a region matched on its language
    alone; a prefix that is not a whole subtag matched; a narrower tag not
    matched; a plain code no longer keeping regional tracks
  • a subtitle or an audio track the job retags kept by its old region
    (one mutant each)
  • the preferred-audio test, the last-resort test, the keep test and the
    Original Only reason ignoring regional entries (one mutant each);
    Original Only keeping them
  • an entry that is not a code accepted; one saved without normalising
  • an unknown two-letter code accepted; the language not shortened to two
    letters; the script or the region left in the case typed (one mutant
    each); extra subtags accepted

A track whose file records no region matched by its language (item 10),
verified by mutation, 9 applied, 9 killed. Run first against the suite as
it stood before, that matching undone survived. Killed now: such a track
not matched by its language; an und code taken as a region; a subtitle or
an audio track the job retags kept by its old region (one mutant each); an
audio track matched by the language it had rather than the one it is given
(first surviving: the answered track it was tested with was then kept
whatever the list said, so a track the Fix pass makes English tests it); an
entry's language not taken from it; the preferred languages taken from Keep
Audio Languages only, a regional entry not read as its language, or none
carried by the decision (one mutant each).

A file none of whose audio is in the list, judged by language (item 97,
decision._judged_by_language_if_none_match), verified by mutation, 11 applied,
11 killed. A run of the whole suite that noted each use of a regional audio
entry found them in this file and test_remove_undefined_tracks only, so those
two and test_decision were the scope. Run first against them as they stood,
with the one case of test_remove_undefined_tracks that the rule changes
brought to it, six were killed: by that case alone, the keep rules or Remove
Undefined Audio judging by region as before, and a plain entry not counted as
in the list by either; by it and three tests here, regions never looked at,
or only when every track is in the list. Five survived, and are killed by the
tests under "none of it is in the list": an answered track counted by its old
region; what Always Fix makes of a track not counted; the original language
not counted, by the keep rules or by Remove Undefined Audio (one mutant
each); the caller's own tracks changed.
"""
from copy import deepcopy

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes.settings import setting_problem
from app.core.decision import analyze_file
from app.core.langcodes import keep_entry, regional
from app.database.models import Base
from app.database.session import get_app_settings, update_app_setting
from conftest import make_file_info, make_track
from tests.engine_disposal import dispose_after_test


# ── The entry as saved ───────────────────────────────────────────────────────

@pytest.mark.parametrize("typed, saved", [
    ("eng", "eng"), ("en", "eng"), ("deu", "ger"), ("und", "und"), ("fil", "fil"),
    ("es-419", "es-419"), ("ES-419", "es-419"), ("spa-419", "es-419"), ("pt-br", "pt-BR"),
    ("zh-hans", "zh-Hans"), ("zh-Hant-tw", "zh-Hant-TW"), ("nob-NO", "nb-NO"), ("fil-PH", "fil-PH"),
    (" pt-BR ", "pt-BR"),
])
def test_an_entry_is_saved_in_one_form(typed, saved):
    assert keep_entry(typed) == saved


@pytest.mark.parametrize("typed", ["english", "e", "eng,ger", "xx-YY", "xx", "en-",
                                   "-US", "en-US-x-twain", "en-Latn-GB-oxendict", "en-1234"])
def test_what_is_not_a_language_code_is_none(typed):
    assert keep_entry(typed) is None


def test_only_an_entry_with_a_subtag_is_regional():
    assert regional("es-419") and regional("zh-Hans")
    assert not regional("spa") and not regional("eng")


@pytest.mark.parametrize("key", ["keep_audio_languages", "keep_subtitle_languages"])
def test_an_entry_that_is_not_a_code_is_refused(key):
    problem = setting_problem(key, ["eng", "english", "pt-BR", "xx-YY"])
    assert problem is not None
    assert "'english'" in problem and "'xx-YY'" in problem and "'pt-BR'" not in problem


@pytest.mark.parametrize("key", ["keep_audio_languages", "keep_subtitle_languages"])
def test_codes_with_and_without_regions_are_accepted(key):
    assert setting_problem(key, ["eng", "es-419", "zh-Hant", "fil"]) is None


def test_other_lists_are_not_held_to_language_codes():
    assert setting_problem("scan_paths", ["/media/tv"]) is None


@pytest.fixture
def db():
    engine = dispose_after_test(create_engine("sqlite://"))
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session


def test_regional_entries_are_saved_in_bcp_47s_form(db):
    update_app_setting(db, "keep_subtitle_languages", ["pt-br", "EN", "zh-hans", "eng"])
    assert get_app_settings(db)["keep_subtitle_languages"] == ["pt-BR", "eng", "zh-Hans"]


# ── Subtitles ────────────────────────────────────────────────────────────────

def _mkv():
    return make_file_info(path="/media/Film/Film.mkv", container="mkv")


def _sub(index, language, tag, **kw):
    track = make_track(stream_index=index, track_type="subtitle", codec="subrip",
                       language=language, channels=None, channel_layout="", **kw)
    track["language_ietf"] = tag
    return track


def _audio(index, language, tag, **kw):
    track = make_track(stream_index=index, track_type="audio", language=language, **kw)
    track["language_ietf"] = tag
    return track


def _video():
    track = make_track(stream_index=0, track_type="video", codec="h264", channels=None,
                       channel_layout="")
    track["language_ietf"] = ""
    return track


def _settings(settings, **changes):
    return {**settings, "prefer_mp4_container": False, "extract_text_subtitles_to_srt": False,
            "keep_audio_languages": ["eng"], **changes}


def _dropped(decision):
    return sorted(a.stream_index for a in decision.actions if a.action_type == "drop_track")


def _why(decision, index):
    return next(a.description for a in decision.actions
                if a.action_type == "drop_track" and a.stream_index == index)


SPANISH = [_video(), _audio(1, "eng", "en"), _sub(2, "spa", "es-419"), _sub(3, "spa", "es-ES")]


def test_a_regional_entry_keeps_its_region_and_drops_the_other(settings):
    decision = analyze_file(_mkv(), SPANISH, _settings(settings, keep_subtitle_languages=["es-419"]))
    assert _dropped(decision) == [3]


def test_a_plain_code_still_keeps_every_region(settings):
    decision = analyze_file(_mkv(), SPANISH, _settings(settings, keep_subtitle_languages=["spa"]))
    assert _dropped(decision) == []


def test_a_narrower_tag_matches_the_entry_above_it(settings):
    tracks = [_video(), _audio(1, "eng", "en"), _sub(2, "chi", "zh-Hant-TW"), _sub(3, "chi", "zh-Hans")]
    decision = analyze_file(_mkv(), tracks, _settings(settings, keep_subtitle_languages=["zh-Hant"]))
    assert _dropped(decision) == [3]


def test_a_prefix_that_is_not_a_subtag_does_not_match(settings):
    """zh-Han is not zh-Hant's parent: only a whole subtag counts."""
    tracks = [_video(), _audio(1, "eng", "en"), _sub(2, "chi", "zh-Hant")]
    decision = analyze_file(_mkv(), tracks, _settings(settings, keep_subtitle_languages=["zh-Han"]))
    assert _dropped(decision) == [2]


def test_a_track_whose_file_records_no_region_is_kept_by_its_language(settings):
    """Unknown (None), absent ("") or und: the file does not say where its
    Spanish is from, so es-419 keeps it. Another language still goes."""
    tracks = [_video(), _audio(1, "eng", "en"), _sub(2, "spa", None), _sub(3, "spa", ""),
              _sub(4, "spa", "und"), _sub(5, "fre", "")]
    decision = analyze_file(_mkv(), tracks, _settings(settings, keep_subtitle_languages=["es-419"]))
    assert _dropped(decision) == [5]


def test_a_recorded_bcp_47_code_without_the_region_still_decides(settings):
    """A file that records es says Spanish from nowhere in particular, as it
    could have said es-419: that is not Latin American Spanish."""
    tracks = [_video(), _audio(1, "eng", "en"), _sub(2, "spa", "es")]
    decision = analyze_file(_mkv(), tracks, _settings(settings, keep_subtitle_languages=["es-419"]))
    assert _dropped(decision) == [2]


def test_a_script_entry_matches_by_its_language_too(settings):
    tracks = [_video(), _audio(1, "eng", "en"), _sub(2, "chi", ""), _sub(3, "chi", "zh-Hans")]
    decision = analyze_file(_mkv(), tracks, _settings(settings, keep_subtitle_languages=["zh-Hant"]))
    assert _dropped(decision) == [3]


def test_a_subtitle_the_fix_pass_retags_is_kept_by_its_new_language(settings):
    """An untagged subtitle the Fix pass makes English has no region of its
    own: en-GB keeps it, by its language."""
    tracks = [_video(), _audio(1, "eng", "en"), _sub(2, "und", "")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_subtitle_languages=["en-GB"], fix_undefined_language="always_fix",
        undefined_language_value="eng"))
    assert _dropped(decision) == []


def test_a_subtitle_the_fix_pass_retags_is_not_kept_by_its_region(settings):
    """An untagged subtitle that a Matroska nonetheless marks es-419: the
    Fix pass writes English onto it, which replaces the region."""
    tracks = [_video(), _audio(1, "eng", "en"), _sub(2, "und", "es-419")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_subtitle_languages=["es-419"], fix_undefined_language="always_fix",
        undefined_language_value="eng"))
    assert _dropped(decision) == [2]


# ── Audio ────────────────────────────────────────────────────────────────────

def test_a_regional_audio_entry_keeps_its_region_and_drops_the_other(settings):
    tracks = [_video(), _audio(1, "eng", "en-GB"), _audio(2, "eng", "en-US")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_audio_languages=["en-GB"], keep_default_audio=False))
    assert _dropped(decision) == [2]


def test_a_regional_match_is_a_preferred_track(settings):
    """With a preferred track present, the default track is not kept for
    being the default."""
    tracks = [_video(), _audio(1, "eng", "en-US", is_default=True), _audio(2, "eng", "en-GB")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_audio_languages=["en-GB"], keep_default_audio=True))
    assert _dropped(decision) == [1]


def test_a_lone_regional_match_needs_no_last_resort(settings):
    """The only audio track matches by region: kept on its own account,
    not as the absolute fallback that keeps the first track of a file
    whose every track would go."""
    tracks = [_video(), _audio(1, "fre", "fr-FR"), _audio(2, "fre", "fr-CA")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_audio_languages=["fr-CA"], keep_default_audio=False))
    assert _dropped(decision) == [1]


def test_an_audio_track_the_fix_pass_retags_is_not_kept_by_its_region(settings):
    tracks = [_video(), _audio(1, "eng", "en-US"), _audio(2, "und", "en-GB")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_audio_languages=["en-GB", "eng"], keep_default_audio=False,
        fix_undefined_language_audio="always_fix", undefined_language_value="jpn"))
    assert 2 in _dropped(decision)


def test_two_regional_tracks_an_mp4_holds_are_both_kept(settings):
    """The trap item 10 found: a job kept en-GB main and commentary audio and
    wrote an MP4, which holds no region, so both came back plain eng, and
    the next scan kept only the default and dropped the commentary."""
    original = [_video(), _audio(1, "eng", "en-GB", is_default=True),
                _audio(2, "eng", "en-GB", title="Commentary"), _audio(3, "jpn", "ja")]
    settings = _settings(settings, keep_audio_languages=["en-GB"], prefer_mp4_container=True,
                         extract_text_subtitles_to_srt=True)
    assert _dropped(analyze_file(_mkv(), original, settings)) == [3]
    converted = [_video(), _audio(1, "eng", "", is_default=True),
                 _audio(2, "eng", "", title="Commentary")]
    mp4 = make_file_info(path="/media/Film/Film.mp4", container="mp4")
    decision = analyze_file(mp4, converted, settings)
    assert _dropped(decision) == []
    assert decision.audio_language_mismatch is None


def test_an_answered_audio_track_is_kept_beside_a_regional_one(settings):
    """An answered track is judged by its answer, which has no region:
    answered English, it is kept by en-GB's language, as a track whose file
    records no region is. The region the file recorded for its old language
    plays no part, and the en-GB track is kept by its region beside it."""
    tracks = [_video(), _audio(1, "eng", "en-GB", is_default=True), _audio(2, "jpn", "ja"),
              _audio(3, "fre", "fr")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_audio_languages=["en-GB"], keep_default_audio=False),
        audio_language_overrides={2: "eng"})
    assert _dropped(decision) == [3]


def test_an_audio_track_the_fix_pass_makes_english_is_kept_by_it(settings):
    """An untagged audio track the Fix pass makes English has no region:
    en-GB keeps it by the language it is given, not the und it had."""
    tracks = [_video(), _audio(1, "eng", "en-GB", is_default=True), _audio(2, "und", ""),
              _audio(3, "fre", "fr")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_audio_languages=["en-GB"], keep_default_audio=False,
        fix_undefined_language_audio="always_fix", undefined_language_value="eng"))
    assert _dropped(decision) == [3]


# ── Audio, when none of it is in the list ────────────────────────────────────

BRITISH = {"keep_audio_languages": ["en-GB"]}


@pytest.mark.parametrize("tag", ["en", "en-US"])
@pytest.mark.parametrize("default", [1, 2, None])
@pytest.mark.parametrize("first", ["eng", "ger"])
@pytest.mark.parametrize("mp4, keep_default", [(True, True), (True, False), (False, True)])
def test_english_from_elsewhere_is_kept_rather_than_a_dub(
        settings, caplog, tag, default, first, mp4, keep_default):
    """The fault this rule is for: en, which is how mkvmerge writes plain
    English, is not en-GB, so nothing was in the list and the German stayed
    whenever it was marked default, or came first with no track marked. The
    English is in the list now: the file is not one to ask about, and no
    warning says its language is wrong."""
    tracks = [_audio(1, "eng", tag), _audio(1, "ger", "de")]
    if first == "ger":
        tracks.reverse()
    for index, track in enumerate(tracks, 1):
        track.update(stream_index=index, is_default=index == default)
    decision = analyze_file(_mkv(), [_video(), *tracks], _settings(
        settings, **BRITISH, keep_default_audio=keep_default, prefer_mp4_container=mp4))
    assert _dropped(decision) == [t["stream_index"] for t in tracks if t["language"] == "ger"]
    assert decision.audio_language_mismatch is None
    assert "No usable audio track" not in caplog.text


def test_one_job_settles_a_file_with_none_in_the_list(settings):
    """Both marked default, so both were kept, and the MP4 the job wrote was
    queued again for its German: it records no region, so its English was in
    the list and the German was not."""
    tracks = [_video(), _audio(1, "eng", "en", is_default=True), _audio(2, "ger", "de", is_default=True)]
    settings = _settings(settings, **BRITISH, prefer_mp4_container=True)
    first = analyze_file(_mkv(), tracks, settings)
    assert (first.target_container, _dropped(first)) == ("mp4", [2])
    mp4 = make_file_info(path="/media/Film/Film.mp4", container="mp4")
    left = [_video(), _audio(1, "eng", "", is_default=True)]
    assert not analyze_file(mp4, left, settings).should_process


def test_every_track_in_the_language_is_kept_when_none_has_the_region(settings):
    """As in an MP4 of the same film: nothing says which is nearer."""
    tracks = [_video(), _audio(1, "eng", "en"), _audio(2, "eng", "en-US"), _audio(3, "ger", "de")]
    assert _dropped(analyze_file(_mkv(), tracks, _settings(settings, **BRITISH))) == [3]


def test_a_region_still_counts_beside_audio_in_the_list(settings):
    """English is listed, so there is audio in the list, and es-419 goes on
    meaning not Spain's."""
    tracks = [_video(), _audio(1, "eng", "en"), _audio(2, "spa", "es-ES", is_default=True)]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_audio_languages=["eng", "es-419"]))
    assert _dropped(decision) == [2]


def test_what_always_fix_tags_is_audio_in_the_list(settings):
    """The untagged track becomes English, which en-GB keeps by its language,
    so the American track goes, as it did before. Judged by its tag alone
    there would be nothing in the list, both would stay, and the next scan
    would drop the one this job kept."""
    tracks = [_video(), _audio(1, "eng", "en-US"), _audio(2, "und", "")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, **BRITISH, fix_undefined_language_audio="always_fix", undefined_language_value="eng"))
    assert _dropped(decision) == [1]


def test_the_original_language_is_audio_in_the_list(settings):
    """A Japanese original kept by Keep both: the file has audio to keep, so
    American English goes as it did, and with every language wanted before an
    untagged track may go, the British one is still missing."""
    tracks = [_video(), _audio(1, "jpn", "ja"), _audio(2, "eng", "en-US"), _audio(3, "und", "")]
    decision = analyze_file({**_mkv(), "original_language": "jpn"}, tracks, _settings(
        settings, **BRITISH, original_language_audio="keep_both", remove_undefined_audio="every_kept"))
    assert _dropped(decision) == [2]


def test_an_answered_track_is_not_in_the_list_by_its_old_region(settings):
    """Tagged es-419 and answered English, the first track is no Spanish, so
    none of the audio is in the list. Spain's Spanish is then what es-419
    keeps, and the untagged track may go."""
    tracks = [_video(), _audio(1, "spa", "es-419"), _audio(2, "spa", "es-ES"), _audio(3, "und", "")]
    decision = analyze_file(_mkv(), tracks, _settings(
        settings, keep_audio_languages=["es-419"], remove_undefined_audio="any_kept"),
        audio_language_overrides={1: "eng"})
    assert _dropped(decision) == [1, 3]


def test_the_tracks_given_are_left_as_they_are(settings):
    """analyze_file changes nothing it is given, and a region taken out of
    the caller's own track would be stored as the file having none."""
    tracks = [_video(), _audio(1, "eng", "en-US"), _audio(2, "ger", "de")]
    before = deepcopy(tracks)
    analyze_file(_mkv(), tracks, _settings(settings, **BRITISH))
    assert tracks == before


def test_preferred_languages_follow_the_keep_lists():
    from app.core.decision import preferred_languages
    assert preferred_languages({"keep_audio_languages": ["en-GB", "jpn"],
                                "keep_subtitle_languages": ["eng", "es-419", "und"]}) == (
        "eng", "jpn", "spa")
    assert preferred_languages({}) == ("eng",)


def test_original_only_leaves_regional_entries_out_and_says_why(settings):
    """Keep original only keeps just the original language when the file
    has it; a track kept by a regional entry otherwise goes, and the line
    names the setting that dropped it, as it does for a plain code."""
    tracks = [_video(), _audio(1, "jpn", "ja"), _audio(2, "eng", "en-GB")]
    file_info = {**_mkv(), "original_language": "jpn"}
    decision = analyze_file(file_info, tracks, _settings(
        settings, keep_audio_languages=["en-GB"], keep_default_audio=False,
        original_language_audio="original_only"))
    assert _dropped(decision) == [2]
    assert "not the original language" in _why(decision, 2)
