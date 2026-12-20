"""
Language codes in any of their three spellings: en, eng and, for twenty
languages, a second three-letter form (deu beside ger, fra beside fre).

Every comparison was an exact string match. Reproduced against a real server
with real files first:

  • Keep Audio Languages eng and ger: a German track tagged deu was removed,
    and on another file an English track tagged en was removed while the
    Japanese default track was kept.
  • Keep Audio Languages en: an English track tagged eng was removed.
  • An MKV whose English track was tagged en, converted to MP4: MP4 cannot
    hold a two-letter code and FFmpeg writes none for it, without an error,
    so the track came out undefined.
  • Set language en in Audio Language Review on a file converted to MP4: the
    same loss, and every Force Full Rescan queued the correction again.

app/core/langcodes.py turns any spelling into ISO 639-2/B, and the decision
engine, saved settings, Language Review and the Plex check compare that.

Mutation, 19 applied, each run against the whole 2121-test suite first.
Fifteen survived it and are killed here: the audio keep list, the subtitle
keep list, the tracks' tags, the audio answers, the subtitle answers and
Primary Language each compared as stored; a two-letter tag never written in
full, written in full for a file with nothing else to do, written over a
language answer, and the other three-letter form rewritten too; the
Norwegian .srt name dropped; settings saved as typed, a keep list saved with
duplicates, Primary Language saved as typed; and the Plex check comparing
as reported. Four were already killed: the .srt name built from the stored
code (by the extraction tests in test_decision.py), and a Set language
answer stored as typed and either table ignored (by the cases in
test_language_review_isolation.py this change updated). All four are
killed here too.

The tests under Sonarr's and Radarr's language names came with
ARR_LANGUAGE_NAMES and from_arr_language, which read the language objects
Sonarr and Radarr send. Nothing imported either yet, so every mutant survived by construction; two were run against
this file as it stood to confirm the harness reached the code, and both
survived. Six, run against this file alone, the only one that reaches
them, and all killed:

  • a name that is no language read as "und"     → read by its name
  • a bare string read as a name                 → read by its name
  • a project's own code changed (Hindi)         → agrees with the
                                                   projects' codes
  • a registry code changed to another valid one
    (Urdu as hin)                                → agrees with the registry
  • an entry missing (Telugu)                    → every language has a
                                                   code, and the registry
  • an entry in its terminologic form (nld)      → the projects' codes, and
                                                   the form tracks compare in

The tests after those came with keep_list_choices(): the language names,
the languages shown first and the regions the two keep lists' schema
entries carry. Nothing read any of it yet. Nine mutants were run against
the whole 3513-test suite first and all nine survived. The seven in
langcodes are killed here, each by the test named beside it; the other
two, in the schema, are recorded in test_settings_schema.py:

  • a language left out of the names (tel)      → every language has a name
  • a registry qualifier left in a name
    (Malay (macrolanguage))                      → the ones people use
  • a region not in its saved form (es-mx)       → the form it is saved in
  • a region under its subtag (es), not spa      → the language by its
                                                   saved code
  • a language shown first not in the table (deu) → shown first are in the
                                                   table
  • the two-letter code with the .srt exception
    (no for Norwegian Bokmal)                    → every code it can be
                                                   typed as
  • the terminologic codes left out              → every code it can be
                                                   typed as

The last two tests came with languageKeep.js, the frontend's mirror of
keep_entry(), and the fixtures its tests read. Nothing on this side read
the fixtures before them. Two mutants, each run against this file:

  • the frontend's copy of the choices with a name
    changed (Spanish)                            → the copy is current
  • a shared case expecting es-mx, which
    keep_entry() saves as es-MX                  → the cases are read as
                                                   keep_entry() reads them

languageKeep.test.js fails on both as well: on the case itself, and on the
renamed language its search no longer finds. Its own record covers the
mirror.

The two srt_name_code() tests came with the region in an extracted
subtitle's name. Mutation, 13 applied, 13 killed, 12 of them by tests of
that commit. Baseline: its code with the suite before it, over the 28 files
whose tests reach the changed lines (recorded in a full run); twelve
survived. Already killed there, and claimed by no new test: an answered
track keeping its region, in test_subtitle_language_path.py. Killed here
unless another file is named (S: test_subtitle_language_path.py's "named by
its region"; R: test_sidecar_renames.py's real job):

  • the region not passed from the plan          → S, R
  • the tag's language not compared              → contradicts the track's
  • a narrower tag not matched, or written whole → zh-Hant-TW, and S
  • the tag compared as the file spells it       → SPA-419
  • the video's name not checked, or by case     → a region the video's name
                                                   contains
  • the video's name not passed                  → S (Enchanted)
  • each of the three regions not listed         → the regions, and S
  • every region named                           → the regions, S and R
"""
import json
from pathlib import Path

import pytest

import app.core.plex as plex_mod
from app.core.decision import analyze_file
from app.core.langcodes import (TERMINOLOGIC, TWO_LETTER, canonical,
                                srt_name_code, two_letter)
from app.database.models import AppSetting
from app.database.session import update_app_setting
from conftest import make_file_info, make_track

MKV = make_file_info(path="/tv/Show/Ep1.mkv", container="mkv")


def _video():
    return make_track(0, "video", "h264", language="und")


def _audio(si, language, default=False):
    return make_track(si, "audio", "aac", language=language, is_default=default)


def _sub(si, language, codec="subrip"):
    return make_track(si, "subtitle", codec, language=language, channels=None,
                      channel_layout=None)


def _actions(decision, kind=None):
    return {a.stream_index: a for a in decision.actions
            if a.stream_index is not None
            and (kind is None or a.action_type == kind)}


# ── The tables ─────────────────────────────────────────────────────────────

def test_the_tables_hold_the_whole_registry():
    """184 two-letter codes; twenty languages with a second three-letter code."""
    assert len(TWO_LETTER) == 184
    assert len(TERMINOLOGIC) == 20
    assert all(len(k) == 2 and len(v) == 3 for k, v in TWO_LETTER.items())
    # Two-letter codes lead to the bibliographic form, never the other one.
    assert not set(TWO_LETTER.values()) & set(TERMINOLOGIC)
    assert set(TERMINOLOGIC.values()) <= set(TWO_LETTER.values())


@pytest.mark.parametrize("code, expected", [
    ("eng", "eng"), ("en", "eng"), (" EN ", "eng"),
    ("ger", "ger"), ("deu", "ger"), ("de", "ger"),
    ("chi", "chi"), ("zho", "chi"), ("zh", "chi"),
    ("wel", "wel"), ("cym", "wel"), ("cy", "wel"),
    ("und", "und"), ("fil", "fil"), ("xyz", "xyz"),
    (None, None), ("", ""),
])
def test_every_spelling_becomes_the_bibliographic_code(code, expected):
    assert canonical(code) == expected


@pytest.mark.parametrize("code, expected", [
    ("eng", "en"), ("en", "en"), ("ger", "de"), ("deu", "de"),
    ("fil", "fil"), ("und", "und"),
    # Named "no" before this change, and kept: a file processed again would
    # otherwise get a second sidecar beside the first.
    ("nob", "no"), ("nno", "no"),
])
def test_srt_names_keep_the_two_letter_code(code, expected):
    assert two_letter(code) == expected


@pytest.mark.parametrize("code, bcp47, expected", [
    ("spa", "es-419", "es-419"),
    ("chi", "zh-Hans", "zh-Hans"),
    ("chi", "zh-Hant", "zh-Hant"),
    ("zho", "zh-Hant-TW", "zh-Hant"),       # a narrower tag, by the one listed
    ("spa", "SPA-419", "es-419"),           # however the file spells it
    # Every other region is left out: Jellyfin would read no language.
    ("spa", "es-ES", "es"), ("eng", "en-US", "en"), ("por", "pt-BR", "pt"),
    ("fre", "fr-CA", "fr"),
    ("spa", "es", "es"), ("spa", "und", "es"), ("spa", "", "es"), ("spa", None, "es"),
    # A tag that contradicts the track's language is not believed.
    ("chi", "es-419", "zh"),
])
def test_srt_names_carry_the_regions_every_program_reads(code, bcp47, expected):
    assert srt_name_code(code, bcp47, "Movie (2024) WEBRip-1080p") == expected


@pytest.mark.parametrize("stem, code, bcp47, expected", [
    ("Enchanted (2007)", "chi", "zh-Hant", "zh"),
    ("THE PHANTOM", "chi", "zh-Hant", "zh"),
    ("Enchanted (2007)", "chi", "zh-Hans", "zh-Hans"),   # only the one it holds
    ("Area 419", "spa", "es-419", "es"),
])
def test_srt_names_leave_out_a_region_the_videos_name_contains(stem, code, bcp47, expected):
    """Sonarr and Radarr drop the region from such a name and take what is
    left as no language, whatever the case (SRT_NAME_REGIONS)."""
    assert srt_name_code(code, bcp47, stem) == expected


# ── The decision engine ────────────────────────────────────────────────────

def test_a_track_tagged_with_the_other_three_letter_code_is_kept(settings):
    settings |= {"keep_audio_languages": ["eng", "ger"], "prefer_mp4_container": False}
    tracks = [_video(), _audio(1, "eng", default=True), _audio(2, "deu")]

    decision = analyze_file(MKV, tracks, settings)

    assert decision.should_process is False


def test_a_track_tagged_with_a_two_letter_code_is_kept(settings):
    """The real server removed this English track and kept the Japanese one."""
    settings |= {"prefer_mp4_container": False}
    tracks = [_video(), _audio(1, "jpn", default=True), _audio(2, "en")]

    decision = analyze_file(MKV, tracks, settings)

    assert _actions(decision, "drop_track").keys() == {1}
    assert _actions(decision, "copy_track").keys() >= {2}


def test_a_keep_list_saved_with_two_letter_codes_still_matches(settings):
    """Saved before settings were stored canonical."""
    settings |= {"keep_audio_languages": ["en"], "prefer_mp4_container": False}
    tracks = [_video(), _audio(1, "jpn", default=True), _audio(2, "eng")]

    decision = analyze_file(MKV, tracks, settings)

    assert _actions(decision, "drop_track").keys() == {1}


def test_subtitles_compare_the_same_way(settings):
    """Both sides in a form other than the stored one: list de, track deu."""
    settings |= {"keep_subtitle_languages": ["de"], "prefer_mp4_container": False,
                 "extract_text_subtitles_to_srt": False}
    tracks = [_video(), _audio(1, "eng", default=True), _sub(2, "deu")]

    decision = analyze_file(MKV, tracks, settings)

    assert decision.should_process is False


def test_a_two_letter_tag_is_written_in_full_when_the_file_is_converted(settings):
    """MP4 would otherwise lose it: FFmpeg writes no language for "en"."""
    tracks = [_video(), _audio(1, "en", default=True)]

    decision = analyze_file(MKV, tracks, settings)

    assert decision.should_process is True
    assert _actions(decision, "copy_track")[1].target_language == "eng"
    assert "three-letter language code on 1 track" in decision.reason


def test_a_two_letter_tag_alone_does_not_queue_the_file(settings):
    settings |= {"prefer_mp4_container": False}
    tracks = [_video(), _audio(1, "en", default=True)]

    decision = analyze_file(MKV, tracks, settings)

    assert decision.should_process is False


def test_the_other_three_letter_form_is_left_as_it_is(settings):
    """Both are valid ISO 639-2, and MP4 holds either: no reason to touch it."""
    settings |= {"keep_audio_languages": ["eng", "ger"]}
    tracks = [_video(), _audio(1, "eng", default=True), _audio(2, "deu")]

    decision = analyze_file(MKV, tracks, settings)

    assert decision.should_process is True          # converted to MP4
    assert _actions(decision, "copy_track")[2].target_language is None


def test_a_language_answer_is_not_replaced_by_the_rewrite(settings):
    settings |= {"keep_audio_languages": ["eng", "fre"]}
    tracks = [_video(), _audio(1, "en", default=True)]

    decision = analyze_file(MKV, tracks, settings,
                            audio_language_overrides={1: "fre"})

    assert _actions(decision, "copy_track")[1].target_language == "fre"


def test_an_audio_answer_saved_as_two_letters_is_not_applied_again(settings):
    """
    The loop from the real server: the answer en, the track eng. Without the
    same form on both sides the file was corrected on every scan.
    """
    settings |= {"prefer_mp4_container": False}
    tracks = [_video(), _audio(1, "eng", default=True)]

    decision = analyze_file(MKV, tracks, settings, audio_language_overrides={1: "en"})

    assert decision.should_process is False


def test_a_subtitle_answer_saved_as_two_letters_is_not_applied_again(settings):
    settings |= {"prefer_mp4_container": False, "extract_text_subtitles_to_srt": False}
    tracks = [_video(), _audio(1, "eng", default=True), _sub(2, "eng")]

    decision = analyze_file(MKV, tracks, settings,
                            subtitle_language_overrides={2: "en"})

    assert decision.should_process is False


def test_primary_language_is_written_in_full(settings):
    settings |= {"fix_undefined_language_audio": "always_fix",
                 "undefined_language_value": "en"}
    tracks = [_video(), _audio(1, "und", default=True)]

    decision = analyze_file(MKV, tracks, settings)

    assert _actions(decision, "copy_track")[1].target_language == "eng"


@pytest.mark.parametrize("language, name", [
    ("deu", "Ep1.de.srt"), ("en", "Ep1.en.srt"), ("nob", "Ep1.no.srt"),
])
def test_extracted_subtitles_are_named_with_the_two_letter_code(settings, language, name):
    settings |= {"keep_subtitle_languages": ["eng", "ger", "nob"]}
    tracks = [_video(), _audio(1, "eng", default=True), _sub(2, language)]

    decision = analyze_file(MKV, tracks, settings)

    assert _actions(decision, "extract_subtitle")[2].external_path == f"/tv/Show/{name}"


# ── Settings ───────────────────────────────────────────────────────────────

@pytest.fixture
def db():
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base
    from tests.conftest import memory_engine
    engine = memory_engine()
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _stored(db, key):
    return json.loads(db.get(AppSetting, key).value)


def test_keep_lists_are_saved_in_one_form_once_each(db):
    update_app_setting(db, "keep_audio_languages", ["en", "EN", "eng", "deu", "jpn"])

    assert _stored(db, "keep_audio_languages") == ["eng", "ger", "jpn"]


def test_primary_language_is_saved_in_full(db):
    update_app_setting(db, "undefined_language_value", "en")

    assert _stored(db, "undefined_language_value") == "eng"


def test_other_settings_are_saved_as_given(db):
    update_app_setting(db, "scan_paths", ["/media/EN"])

    assert _stored(db, "scan_paths") == ["/media/EN"]


# ── Plex ───────────────────────────────────────────────────────────────────

def test_plex_reporting_the_other_form_counts_as_a_match(monkeypatch):
    """The file says deu, Plex says ger: the same language, no Analyze needed."""
    monkeypatch.setattr(plex_mod, "_plex_request", lambda *a, **k: {
        "MediaContainer": {"Metadata": [{"Media": [{"Part": [{"Stream": [
            {"streamType": 2, "languageCode": "ger"}]}]}]}]}})

    assert plex_mod._audio_languages_match("http://plex", "t", 1, ["deu"]) is True


# ── Sonarr's and Radarr's language names ─────────────────────────────────────
#
# Every language each project defines (Languages/Language.cs) on its release
# branch, Sonarr main at bc54afb and Radarr master at a96bf7c, by the name its
# API sends, with the three-letter code its own table (Parser/IsoLanguages.cs)
# gives it, or None where it gives none. Read from the source, not the docs.
# Sonarr's names are a subset of Radarr's, and where both give a code they
# agree. Refreshing these after either project adds a language is what
# keeps ARR_LANGUAGE_NAMES complete.
ARR_PROJECT_CODES = {
    "Afrikaans": None, "Albanian": None, "Any": None, "Arabic": "ara",
    "Bengali": None, "Bosnian": "bos", "Bulgarian": "bul", "Catalan": "cat",
    "Chinese": "zho", "Croatian": "hrv", "Czech": "ces", "Danish": "dan",
    "Dutch": "nld", "English": "eng", "Estonian": "est", "Finnish": "fin",
    "Flemish": "nld", "French": "fra", "Georgian": None, "German": "deu",
    "Greek": "ell", "Hebrew": "heb", "Hindi": "hin", "Hungarian": "hun",
    "Icelandic": "isl", "Indonesian": "ind", "Italian": "ita",
    "Japanese": "jpn", "Kannada": None, "Korean": "kor", "Latvian": "lav",
    "Lithuanian": "lit", "Macedonian": "mkd", "Malayalam": "mal",
    "Marathi": None, "Mongolian": None, "Norwegian": "nor", "Original": None,
    "Persian": "fas", "Polish": "pol", "Portuguese": "por",
    "Portuguese (Brazil)": "por", "Romanian": "ron", "Romansh": None,
    "Russian": "rus", "Serbian": "srp", "Slovak": "slk", "Slovenian": "slv",
    "Spanish": "spa", "Spanish (Latino)": "spa", "Swedish": "swe",
    "Tagalog": None, "Tamil": "tam", "Telugu": None, "Thai": "tha",
    "Turkish": "tur", "Ukrainian": "ukr", "Unknown": None, "Urdu": None,
    "Vietnamese": "vie",
}
SONARR_LANGUAGE_NAMES = {
    "Arabic", "Bosnian", "Bulgarian", "Catalan", "Chinese", "Croatian",
    "Czech", "Danish", "Dutch", "English", "Estonian", "Finnish", "Flemish",
    "French", "German", "Greek", "Hebrew", "Hindi", "Hungarian", "Icelandic",
    "Indonesian", "Italian", "Japanese", "Korean", "Latvian", "Lithuanian",
    "Macedonian", "Malayalam", "Norwegian", "Original", "Persian", "Polish",
    "Portuguese", "Portuguese (Brazil)", "Romanian", "Russian", "Serbian",
    "Slovak", "Slovenian", "Spanish", "Spanish (Latino)", "Swedish", "Tamil",
    "Thai", "Turkish", "Ukrainian", "Unknown", "Vietnamese",
}
NO_LANGUAGE = {"Unknown", "Any", "Original"}
# The eleven neither project gives a code, as the ISO 639-2 registry names
# them (pycountry 26.2.16), in whichever three-letter form it lists.
ISO_REGISTRY_CODES = {
    "Afrikaans": "afr", "Albanian": "sqi", "Bengali": "ben", "Georgian": "kat",
    "Kannada": "kan", "Marathi": "mar", "Mongolian": "mon", "Romansh": "roh",
    "Tagalog": "tgl", "Telugu": "tel", "Urdu": "urd",
}


def test_every_sonarr_and_radarr_language_has_a_code():
    """
    A name missing from the table reads as no original language, so the
    feature quietly does nothing for that film or series.
    """
    from app.core.langcodes import ARR_LANGUAGE_NAMES

    assert SONARR_LANGUAGE_NAMES <= set(ARR_PROJECT_CODES)
    assert set(ARR_LANGUAGE_NAMES) == set(ARR_PROJECT_CODES) - NO_LANGUAGE


def test_the_table_agrees_with_the_projects_own_codes():
    """
    Where a project names the code itself, the table holds that code in the
    form canonical() compares (fra becomes fre); the rest came from the ISO
    639-2 registry by name.
    """
    from app.core.langcodes import ARR_LANGUAGE_NAMES

    theirs = {name: canonical(code) for name, code in ARR_PROJECT_CODES.items() if code}
    assert {name: ARR_LANGUAGE_NAMES[name] for name in theirs} == theirs


def test_the_rest_agree_with_the_iso_registry():
    """
    The eleven a project gives no code for. Checked against the registry's
    entries recorded above, so a wrong but valid code (Urdu as hin) fails
    here rather than passing the shape check below.
    """
    from app.core.langcodes import ARR_LANGUAGE_NAMES

    gaps = {name for name, code in ARR_PROJECT_CODES.items() if not code} - NO_LANGUAGE
    assert gaps == set(ISO_REGISTRY_CODES)
    assert {name: ARR_LANGUAGE_NAMES[name] for name in gaps} == {
        name: canonical(code) for name, code in ISO_REGISTRY_CODES.items()}


def test_every_code_is_already_in_the_form_tracks_are_compared_in():
    from app.core.langcodes import ARR_LANGUAGE_NAMES

    bibliographic = set(TWO_LETTER.values())
    assert all(canonical(code) == code and code in bibliographic
               for code in ARR_LANGUAGE_NAMES.values())


@pytest.mark.parametrize("language, code", [
    ({"id": 2, "name": "French"}, "fre"),
    # The same id in both services, two different languages: only the name
    # can be trusted.
    ({"id": 26, "name": "Arabic"}, "ara"),     # Sonarr's 26
    ({"id": 26, "name": "Hindi"}, "hin"),      # Radarr's 26
    ({"id": 0, "name": "Unknown"}, None),
    ({"id": -1, "name": "Any"}, None),
    ({"id": -2, "name": "Original"}, None),
    ({"id": 99, "name": "Klingon"}, None),
    ({"id": 2}, None),
    (None, None),
    ("French", None),
])
def test_a_language_object_is_read_by_its_name(language, code):
    from app.core.langcodes import from_arr_language

    assert from_arr_language(language) == code


# ── The keep lists' language choices ─────────────────────────────────────────

# The registry names keep_list_choices() replaces with the ones people use,
# as LANGUAGE_NAMES gives them. The registry's own (pycountry 26.2.16) is in
# the comment beside each.
FAMILIAR_NAMES = {
    "ful": "Fula",            # Fulah
    "gre": "Greek",           # Modern Greek (1453-)
    "hat": "Haitian Creole",  # Haitian
    "ina": "Interlingua",     # Interlingua (International Auxiliary ...)
    "kir": "Kyrgyz",          # Kirghiz
    "lim": "Limburgish",      # Limburgan
    "mao": "Māori",           # Maori
    "may": "Malay",           # Malay (macrolanguage)
    "nep": "Nepali",          # Nepali (macrolanguage)
    "oci": "Occitan",         # Occitan (post 1500)
    "ori": "Odia",            # Oriya
    "pan": "Punjabi",         # Panjabi
    "pus": "Pashto",          # Pushto
    "swa": "Swahili",         # Swahili (macrolanguage)
    "ton": "Tongan",          # Tonga (Tonga Islands)
    "uig": "Uyghur",          # Uighur
}


def test_every_language_has_a_name():
    """
    A language with no name could only be found by its code, and one named
    but not in TWO_LETTER would offer a code saved as something else.
    """
    from app.core.langcodes import LANGUAGE_NAMES

    assert set(LANGUAGE_NAMES) == set(TWO_LETTER.values())


def test_names_are_the_ones_people_use():
    """
    The registry qualifies some names for its own purposes. In a list to
    pick from, "Malay (macrolanguage)" reads as a different language from
    the Malay someone is looking for.
    """
    from app.core.langcodes import LANGUAGE_NAMES

    assert {code: LANGUAGE_NAMES[code] for code in FAMILIAR_NAMES} == FAMILIAR_NAMES
    assert not [name for name in LANGUAGE_NAMES.values()
                if any(mark in name for mark in "();,")]


def test_no_two_languages_share_a_name():
    from app.core.langcodes import LANGUAGE_NAMES

    names = list(LANGUAGE_NAMES.values())
    assert len(set(names)) == len(names)


def test_the_languages_shown_first_are_in_the_table():
    """In the form they are saved in, so a click saves what a typed code would."""
    from app.core.langcodes import COMMON_LANGUAGES, LANGUAGE_NAMES

    assert all(code in LANGUAGE_NAMES for code in COMMON_LANGUAGES)
    assert len(set(COMMON_LANGUAGES)) == len(COMMON_LANGUAGES)


def test_every_region_is_in_the_form_it_is_saved_in():
    """
    keep_entry() saves es-mx as es-MX. A region offered as es-mx would be
    saved as es-MX and then shown as a second, unticked region beside it.
    """
    from app.core.langcodes import COMMON_REGIONS, keep_entry, regional

    codes = [code for code, _label in COMMON_REGIONS]
    assert [keep_entry(code) for code in codes] == codes
    assert all(regional(code) for code in codes)
    assert len(set(codes)) == len(codes)
    assert all(label for _code, label in COMMON_REGIONS)


def test_each_region_names_the_language_it_narrows_by_its_saved_code():
    """
    es-419 belongs with spa, the code the keep list holds for Spanish; the
    region's own subtag (es) is not a code any keep list saves.
    """
    from app.core.langcodes import LANGUAGE_NAMES, keep_list_choices

    regions = keep_list_choices()["regions"]
    assert {r["code"]: r["language"] for r in regions} == {
        r["code"]: canonical(r["code"].split("-")[0]) for r in regions}
    assert all(r["language"] in LANGUAGE_NAMES for r in regions)


def test_each_language_carries_every_code_it_can_be_typed_as():
    """
    The two-letter code is BCP 47's (nb for Norwegian Bokmal), which a
    region is written with (nb-NO), not the "no" an .srt name uses. Every
    terminologic code is given, so deu finds German.
    """
    from app.core.langcodes import keep_list_choices

    languages = keep_list_choices()["languages"]
    assert all(TWO_LETTER[lang["two_letter"]] == lang["code"] for lang in languages)
    assert {lang["terminologic"]: lang["code"] for lang in languages
            if "terminologic" in lang} == TERMINOLOGIC


# The frontend's copies: the choices its tests read, and the cases its
# mirror of keep_entry() is checked against (languageKeep.test.js).
FIXTURES = (Path(__file__).resolve().parent.parent
            / "frontend/src/components/settings/__tests__/fixtures")


def test_the_frontends_cases_are_read_as_keep_entry_reads_them():
    """
    languageKeep.js has to group a typed code under its language before it
    is saved, so it mirrors keep_entry(). Both are checked against these
    cases; a rule changed here fails this test until the cases follow, and
    then the frontend's until its mirror does.
    """
    from app.core.langcodes import keep_entry

    cases = json.loads((FIXTURES / "keepEntryCases.json").read_text(encoding="utf-8"))
    assert [[typed, keep_entry(typed)] for typed, _saved in cases] == cases


def test_the_frontends_copy_of_the_choices_is_current():
    """
    Regenerate it after changing the names or regions: write
    json.dumps(keep_list_choices(), indent=1, ensure_ascii=False) and a
    newline to languageChoices.json, as UTF-8.
    """
    from app.core.langcodes import keep_list_choices

    copy = json.loads((FIXTURES / "languageChoices.json").read_text(encoding="utf-8"))
    assert copy == keep_list_choices()
