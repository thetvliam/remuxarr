"""
The subtitle-language data path: flagging, override application, and the
sidecar filename.

WHY THIS FILE EXISTS
--------------------
This whole path was 100% uncovered, and three separate defects lived in it.
The reason it was uncovered is itself the finding: conftest.BASE_SETTINGS had
extract_text_subtitles_to_srt=False while production ships True, so every
default-configured test ran against the minority configuration — the one where
kept text subtitles become copy_track actions instead of extract_subtitle, and
the language override pass therefore works.

What was broken, on a stock install:

  * Subtitle Language Review produced NO rows at all. The und pass excluded
    extracted streams from its candidate set, and with extraction on that is
    every SRT-convertible subtitle. A feature with its own table, migration,
    index, router and UI section was dormant.

  * If a row did somehow exist and the user resolved it, Apply did nothing.
    _apply_language_override_pass only rewrites copy/transcode actions, so the
    override was skipped, the sidecar kept its .und. name permanently, and
    _upsert_language_flags then DELETED the flag row because the mismatch had
    cleared. Success toast, vanished row, nothing changed.

  * The flagged stream index came from next(iter(set)), which is hash-slot
    order, not ascending — next(iter({18, 2, 10})) is 18. That index is the
    track Apply writes to.

Every test below runs at production defaults unless it says otherwise.

The two dropped-subtitle tests pin the setting a dropped subtitle's line
names, Keep Subtitle Languages marked, where it used to say "not in keep
list". Its two sites each named Keep Audio Languages, or unmarked, survived
the whole suite and are killed, one test each; the record is in
test_setting_refs.py.

A dubtitle's word moved in front of the language (Movie.dubtitle.en.srt).
Verified by mutation, 4 applied, 4 killed: the word after the language,
shortened to "dub", and said of a forced or an SDH track too. All four were
caught by the dub tests that were here, once they expected the new name, so
the one added for two dub tracks claims none.
"""

import asyncio
import json
import shutil
import subprocess

import pytest

from app.core.decision import analyze_file
from app.core.ffmpeg import execute_ffmpeg
from app.core.probe import extract_tracks, probe_file
from app.database.session import DEFAULT_APP_SETTINGS


def _prod(**overrides):
    """Production settings, so these tests cannot drift from what users run."""
    cfg = dict(DEFAULT_APP_SETTINGS)
    cfg.update(overrides)
    return cfg


def _fmt(path="/media/Movie.mkv"):
    return {"path": path, "container": "mkv", "format_name": "matroska,webm",
            "duration": 100.0, "size": 1000, "bit_rate": 1000}


VIDEO = {"track_type": "video", "stream_index": 0, "codec": "h264",
         "language": None, "channels": None, "is_default": True,
         "is_forced": False, "title": None}


def _audio(si=1, lang="eng"):
    return {"track_type": "audio", "stream_index": si, "codec": "aac",
            "language": lang, "channels": 2, "is_default": True,
            "is_forced": False, "title": None}


def _sub(si, lang="und", codec="subrip", forced=False):
    return {"track_type": "subtitle", "stream_index": si, "codec": codec,
            "language": lang, "channels": None, "is_default": False,
            "is_forced": forced, "title": None}


def _action_for(decision, si):
    return next(a for a in decision.actions if a.stream_index == si)


# ── Reachability at default settings ─────────────────────────────────────────

def test_subtitle_language_review_reachable_with_extraction_on():
    """
    THE dormancy bug. extract_text_subtitles_to_srt defaults to True, and the
    und pass used to exclude extracted streams from its candidate set — so
    und_kept was empty for every text subtitle and subtitle_language_mismatch
    was never populated on a stock install.
    """
    cfg = _prod(fix_undefined_language="always_ask")
    assert cfg["extract_text_subtitles_to_srt"] is True, "not testing the default config"

    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg)

    assert d.subtitle_language_mismatches != [], (
        "no subtitle language flag raised under default (extraction-on) "
        "settings — Subtitle Language Review is dormant"
    )
    assert [m["stream_index"] for m in d.subtitle_language_mismatches] == [2]
    assert d.subtitle_language_mismatches[0]["language"] == "und"


def test_extraction_off_still_flags():
    """The pre-existing behaviour must survive the change."""
    cfg = _prod(fix_undefined_language="always_ask",
                extract_text_subtitles_to_srt=False)
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg)
    assert [m["stream_index"] for m in d.subtitle_language_mismatches] == [2]
    assert d.subtitle_language_mismatches[0]["language"] == "und"


def test_dropped_subtitle_is_not_flagged():
    """
    A dropped track genuinely has nothing to review — that is the distinction
    the exclusion was reaching for, and it must still hold. A non-forced
    Spanish subtitle is dropped under the default keep list.
    """
    cfg = _prod(fix_undefined_language="always_ask")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, lang="spa")], cfg)
    assert _action_for(d, 2).action_type == "drop_track"
    assert d.subtitle_language_mismatches == []


# ── Flagged index ────────────────────────────────────────────────────────────

def test_every_und_subtitle_is_flagged_in_a_stable_order():
    """
    All of them, not one representative. Each undefined subtitle can be
    extracted to its own .srt carrying the language in its filename, so
    each needs its own answer — reporting one meant a file with three of
    them had two left named "und" with no way to correct them.

    Ascending, because these come from a set and set iteration follows
    hash-table slot order: iterating {18, 2, 10} yields 18 first. The
    review page would otherwise list a file's tracks in an order that
    changed between scans, and the index is what Apply writes the
    corrected language to.
    """
    cfg = _prod(fix_undefined_language="always_ask")
    tracks = [VIDEO, _audio(),
              _sub(18, forced=True), _sub(2, forced=True), _sub(10, forced=True)]

    d = analyze_file(_fmt(), tracks, cfg)

    assert [m["stream_index"] for m in d.subtitle_language_mismatches] == [2, 10, 18]


def test_und_audio_flags_are_in_stream_order():
    """
    Same rule on the audio side, where the flags drive AudioLanguageFlag.

    Only the lowest index used to be flagged, because the table held one row
    per file; it holds one per track now, so every track always_ask left for
    a person is flagged. The order still matters: these come from a set, and
    hash order for ints is not ascending — sorted({18, 3, 11}) is the
    difference between a review page listing tracks as a player would and
    listing them arbitrarily.
    """
    cfg = _prod(fix_undefined_language_audio="always_ask")
    tracks = [VIDEO, _audio(si=18, lang="und"), _audio(si=3, lang="und"),
              _audio(si=11, lang="und")]

    d = analyze_file(_fmt(), tracks, cfg)

    assert d.audio_language_mismatch is None
    assert d.undefined_audio_flags == [
        {"stream_index": 3,  "origin": "undefined"},
        {"stream_index": 11, "origin": "undefined"},
        {"stream_index": 18, "origin": "undefined"},
    ]


# ── The override reaching the sidecar ────────────────────────────────────────

def test_subtitle_override_reaches_the_sidecar_filename():
    """
    THE silent-failure bug. The sidecar carries the language in its filename —
    that is how Plex identifies it — so an override that does not reach
    _build_srt_path accomplishes nothing while reporting success.
    """
    cfg = _prod(fix_undefined_language="always_ask")
    tracks = [VIDEO, _audio(), _sub(2, forced=True)]

    d = analyze_file(_fmt(), tracks, cfg, subtitle_language_overrides={2: "eng"})

    action = _action_for(d, 2)
    assert action.action_type == "extract_subtitle"
    assert action.external_path.endswith("Movie.en.forced.srt"), (
        f"sidecar written as {action.external_path!r} — the language override "
        "never reached the filename, so the correction is invisible to Plex "
        "and permanent on disk"
    )
    assert action.language == "eng"


def test_resolved_override_clears_the_flag():
    """
    Once the override IS applied the mismatch must clear, because there is
    genuinely nothing left to review. Previously it also cleared — but with
    the work not done, which is what deleted the row from the Review page
    while leaving the file wrong.
    """
    cfg = _prod(fix_undefined_language="always_ask")
    tracks = [VIDEO, _audio(), _sub(2, forced=True)]

    before = analyze_file(_fmt(), tracks, cfg)
    after = analyze_file(_fmt(), tracks, cfg, subtitle_language_overrides={2: "eng"})

    assert before.subtitle_language_mismatches != []
    assert after.subtitle_language_mismatches == []
    assert _action_for(after, 2).external_path.endswith(".en.forced.srt")


def test_an_answered_subtitle_goes_by_its_answer_not_its_old_region():
    """
    A track tagged Spanish (es-419) and answered French, with English and
    es-419 kept. The answer replaces the tag and its region, so the track is
    judged French and dropped; matched by the region it had, it would be
    kept and extracted as Movie.fr.srt. Answered subtitles used to be kept
    whatever the keep list said (decision.py, "Language Review answers").
    The same track answered Spanish is extracted under its answer: with no
    region of its own any more, it matches es-419 by its language.
    """
    cfg = _prod(fix_undefined_language="always_ask",
                keep_subtitle_languages=["eng", "es-419"], keep_forced_subtitles=False)
    track = {**_sub(2, lang="spa"), "language_ietf": "es-419"}
    d = analyze_file(_fmt(), [VIDEO, _audio(), track], cfg,
                     subtitle_language_overrides={2: "fre"})
    assert _action_for(d, 2).action_type == "drop_track"

    d = analyze_file(_fmt(), [VIDEO, _audio(), track], cfg,
                     subtitle_language_overrides={2: "spa"})
    action = _action_for(d, 2)
    assert action.action_type == "extract_subtitle"
    assert action.external_path.endswith("Movie.es.srt"), action.external_path


@pytest.mark.parametrize("video, names", [
    ("Movie.mkv", ["Movie.es-419.srt", "Movie.es.srt", "Movie.zh-Hans.srt",
                   "Movie.zh-Hant.srt"]),
    # "hant" is in the title, so that name would lose its language in Sonarr.
    ("Enchanted.mkv", ["Enchanted.es-419.srt", "Enchanted.es.srt",
                       "Enchanted.zh-Hans.srt", "Enchanted.zh.srt"]),
])
def test_an_extracted_subtitle_is_named_by_its_region(video, names):
    """Two Spanish and two Chinese subtitles were told apart by a number
    alone (Movie.es.srt, Movie.2.es.srt)."""
    cfg = _prod(keep_subtitle_languages=["spa", "chi"])
    regions = [("spa", "es-419"), ("spa", "es-ES"), ("chi", "zh-Hans"), ("chi", "zh-Hant-TW")]
    subs = [{**_sub(n, lang=lang), "language_ietf": tag}
            for n, (lang, tag) in enumerate(regions, start=2)]

    d = analyze_file(_fmt(f"/media/{video}"), [VIDEO, _audio(), *subs], cfg)

    assert [_action_for(d, s["stream_index"]).external_path for s in subs] == [
        f"/media/{name}" for name in names]


def test_override_is_ignored_when_extraction_is_off():
    """With extraction off the track stays embedded and the existing
    copy_track override pass handles it — the older path must still work."""
    cfg = _prod(fix_undefined_language="always_ask",
                extract_text_subtitles_to_srt=False)
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg,
                     subtitle_language_overrides={2: "eng"})
    action = _action_for(d, 2)
    assert action.action_type == "copy_track"
    assert action.target_language == "eng"


# ── always_fix on an extracted track ─────────────────────────────────────────

def test_always_fix_renames_the_sidecar():
    """
    always_fix means "tag und tracks automatically". For an extracted subtitle
    that means renaming the artifact — setting target_language would do
    nothing, since the stream is not in the output at all.
    """
    cfg = _prod(fix_undefined_language="always_fix", undefined_language_value="eng")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg)

    action = _action_for(d, 2)
    assert action.external_path.endswith("Movie.en.forced.srt"), action.external_path
    assert action.language == "eng"
    assert d.subtitle_language_mismatches == [], "always_fix should not also flag"


def test_always_fix_retags_the_description_not_just_the_path():
    """
    The relabel rebuilt the filename half of the description but reused the
    prefix verbatim, so the row read "[und] ... to external SRT: Movie.en.srt"
    — the language and the file it names disagreeing in the one panel that
    tells a user what is about to happen. action.language was already correct;
    only the displayed text was stale.

    Asserting on the tag rather than the whole string so the codec and stream
    number stay free to change without dragging this test with them.
    """
    cfg = _prod(fix_undefined_language="always_fix", undefined_language_value="eng")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg)

    action = _action_for(d, 2)
    assert "[eng]" in action.description, action.description
    assert "[und]" not in action.description, action.description
    # The two halves have to agree: the tag names the language the sidecar
    # filename carries.
    assert action.external_path.endswith("Movie.en.forced.srt"), action.external_path


def test_always_fix_rename_does_not_collide_with_itself():
    """
    The relabel discharges the old path from used_paths first. Without that the
    rebuilt name collides with the name it is replacing and picks up a spurious
    number. The whole name is compared, as a check that no ".2.srt" ends it
    stopped seeing a number once that went before the language.
    """
    cfg = _prod(fix_undefined_language="always_fix", undefined_language_value="eng")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg)
    path = _action_for(d, 2).external_path
    assert path.endswith("Movie.en.forced.srt"), path


def test_always_fix_does_not_read_sdh_or_dub_out_of_the_media_filename():
    """
    The relabel recovered is_sdh and is_dub by testing for ".sdh." and
    ".dub." in the sidecar path it had just built. That path starts with
    the MEDIA file's stem, so any release whose own name contains either
    substring hands the relabel a tag that no track ever had.

    ".dub." is the one that bites: dubbed anime is routinely released as
    Show.dub.S01E01.mkv, and the sidecar for an ordinary non-dubtitle
    subtitle comes back as Show.dub.S01E01.en.dub.srt. Plex reads that
    trailing tag and labels the subtitle a dubtitle.

    is_forced sits on the Action as a real field for exactly this reason;
    these two were the ones left being re-derived from a string.

    Both directions are asserted. Carrying the flags is only half the fix
    — hardcoding them to False also stops the false positive, and passes
    a test that checks the false case alone, so a real SDH track has to
    be shown keeping its tag across the same relabel.
    """
    cfg = _prod(fix_undefined_language="always_fix", undefined_language_value="eng")

    d = analyze_file(_fmt("/media/Show.dub.S01E01.mkv"), [VIDEO, _audio(), _sub(2)], cfg)
    path = _action_for(d, 2).external_path
    assert path.endswith("Show.dub.S01E01.en.srt"), path

    d = analyze_file(_fmt("/media/Movie.sdh.2020.mkv"), [VIDEO, _audio(), _sub(2)], cfg)
    path = _action_for(d, 2).external_path
    assert path.endswith("Movie.sdh.2020.en.srt"), path

    # A track that genuinely IS hearing-impaired keeps its tag through the
    # retag, on an ordinary filename that supplies no tag of its own.
    sdh = dict(_sub(2), is_hearing_impaired=True)
    d = analyze_file(_fmt("/media/Movie.mkv"), [VIDEO, _audio(), sdh], cfg)
    path = _action_for(d, 2).external_path
    assert path.endswith("Movie.en.sdh.srt"), path

    dub = dict(_sub(2), is_dub=True)
    d = analyze_file(_fmt("/media/Movie.mkv"), [VIDEO, _audio(), dub], cfg)
    path = _action_for(d, 2).external_path
    assert path.endswith("Movie.dubtitle.en.srt"), path


def test_always_leave_touches_nothing():
    cfg = _prod(fix_undefined_language="always_leave")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg)
    assert d.subtitle_language_mismatches == []
    assert _action_for(d, 2).external_path.endswith("Movie.und.forced.srt")


# ── What Always Ask and Always Fix flag ──────────────────────────────────────
#
# These pinned the two Apply To modes that had no tests, and were rewritten
# when Apply To was retired: Always Ask now flags every untagged subtitle,
# and Always Fix every one it does not tag, which is any of two or more.

def test_ask_flags_an_untagged_subtitle_beside_a_tagged_one():
    cfg = _prod(fix_undefined_language="always_ask")
    tracks = [VIDEO, _audio(), _sub(2, forced=True), _sub(3, lang="eng")]
    d = analyze_file(_fmt(), tracks, cfg)
    # stream 3 is defined, so only 2 is flagged — even though a defined
    # sibling exists.
    assert [m["stream_index"] for m in d.subtitle_language_mismatches] == [2]
    assert d.subtitle_language_mismatches[0]["language"] == "und"


def test_ask_flags_every_one_of_several_untagged_subtitles():
    cfg = _prod(fix_undefined_language="always_ask")

    one = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg)
    assert [m["stream_index"] for m in one.subtitle_language_mismatches] == [2]

    two = analyze_file(
        _fmt(), [VIDEO, _audio(), _sub(2, forced=True), _sub(3, forced=True)], cfg
    )
    assert [m["stream_index"] for m in two.subtitle_language_mismatches] == [2, 3]


def test_fix_flags_untagged_subtitles_it_does_not_tag():
    """Two untagged: neither is the file's only one, so both are asked about."""
    cfg = _prod(fix_undefined_language="always_fix")

    two = analyze_file(
        _fmt(), [VIDEO, _audio(), _sub(2, forced=True), _sub(3, forced=True)], cfg
    )
    assert [m["stream_index"] for m in two.subtitle_language_mismatches] == [2, 3]
    assert two.subtitle_language_mismatches[0]["language"] == "und"

    one = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, forced=True)], cfg)
    assert one.subtitle_language_mismatches == [], "the only untagged one is tagged, not asked"


# ── Config alignment guard ───────────────────────────────────────────────────

def test_base_settings_match_production_defaults():
    """
    The reason all of the above was undetectable. BASE_SETTINGS diverging from
    DEFAULT_APP_SETTINGS means the suite's largest module tests a configuration
    almost nobody runs.
    """
    from tests.conftest import BASE_SETTINGS

    mismatched = {
        k: (v, DEFAULT_APP_SETTINGS[k])
        for k, v in BASE_SETTINGS.items()
        if k in DEFAULT_APP_SETTINGS and v != DEFAULT_APP_SETTINGS[k]
    }
    assert not mismatched, (
        f"BASE_SETTINGS diverges from production defaults: {mismatched}. "
        "A test needing a non-production value should set it on the settings "
        "fixture rather than changing the shared default."
    )


# ── Sidecar naming: positive assertions ──────────────────────────────────────
#
# Found by an independent mutation audit (Phase 1). The existing collision test
# asserted only an ABSENCE (".2.srt" not in path), which passes whether the
# sequence starts at 2, 3, or 99 — and would pass if numeric
# disambiguation were removed altogether. These pin the scheme positively.

def _dub(si, lang="eng", forced=False, sdh=False):
    return {"track_type": "subtitle", "stream_index": si, "codec": "subrip",
            "language": lang, "channels": None, "is_default": False,
            "is_forced": forced, "is_hearing_impaired": sdh, "is_dub": True,
            "title": None}


def test_a_genuine_sidecar_collision_is_disambiguated_from_two():
    """
    Two subtitle tracks with the same language and no distinguishing forced,
    SDH or dub flag produce the same candidate filename. The second must
    become exactly number 2 — the first free integer, not an arbitrary one.

    Audit ref: DEC-10 — starting the sequence at 3 instead of 2 survived,
    because the only assertion touching this was a negative one.
    """
    cfg = _prod(fix_undefined_language="always_leave")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, lang="eng"),
                              _sub(3, lang="eng")], cfg)

    first  = _action_for(d, 2).external_path
    second = _action_for(d, 3).external_path

    assert first.endswith("Movie.en.srt"), first
    assert second.endswith("Movie.2.en.srt"), (
        f"second sidecar named {second!r} — the numeric disambiguation "
        f"sequence must start at 2"
    )


def test_a_third_collision_continues_the_sequence():
    """The counter increments rather than reusing the first free value."""
    cfg = _prod(fix_undefined_language="always_leave")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, lang="eng"),
                              _sub(3, lang="eng"), _sub(4, lang="eng")], cfg)

    assert _action_for(d, 4).external_path.endswith("Movie.3.en.srt"), \
        _action_for(d, 4).external_path


# ── Sidecar naming: dubtitles ─────────────────────────────────────────────────
#
# is_dub was False in every fixture in the entire suite, so none of this
# branch was reachable. Audit ref: DEC-11.

def test_a_plain_dub_track_is_named_a_dubtitle():
    cfg = _prod(fix_undefined_language="always_leave")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _dub(2)], cfg)

    assert _action_for(d, 2).external_path.endswith("Movie.dubtitle.en.srt"), \
        _action_for(d, 2).external_path


def test_two_dub_tracks_are_numbered_before_the_word():
    cfg = _prod(fix_undefined_language="always_leave")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, lang="eng"), _dub(3), _dub(4)], cfg)

    assert [_action_for(d, n).external_path.rsplit("/", 1)[-1] for n in (2, 3, 4)] == [
        "Movie.en.srt", "Movie.dubtitle.en.srt", "Movie.2.dubtitle.en.srt"]


def test_a_forced_dub_track_is_named_forced_not_forced_dub():
    """
    decision.py's comment: forced and SDH serve a specific purpose that
    matters more than the dub/sub distinction, and combining them adds noise
    without benefit. So the word is left out.
    """
    cfg = _prod(fix_undefined_language="always_leave")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _dub(2, forced=True)], cfg)

    path = _action_for(d, 2).external_path
    assert path.endswith("Movie.en.forced.srt"), path
    assert "dub" not in path, f"called a dubtitle for a forced track: {path}"


def test_an_sdh_dub_track_is_named_sdh_not_sdh_dub():
    cfg = _prod(fix_undefined_language="always_leave")
    d = analyze_file(_fmt(), [VIDEO, _audio(), _dub(2, sdh=True)], cfg)

    path = _action_for(d, 2).external_path
    assert path.endswith("Movie.en.sdh.srt"), path
    assert "dub" not in path, f"called a dubtitle for an SDH track: {path}"


def test_a_dropped_subtitle_says_what_fix_took_it_as():
    """
    An untagged subtitle Always Fix took as English, dropped as English is
    not kept. The line shows its current [und] tag, and said it was "taken
    as und", the one thing it was not.
    """
    cfg = _prod(fix_undefined_language="always_fix", undefined_language_value="eng",
                keep_subtitle_languages=["jpn"], keep_forced_subtitles=False,
                extract_text_subtitles_to_srt=False)
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2)], cfg)
    action = _action_for(d, 2)
    assert action.action_type == "drop_track"
    assert action.description.endswith(
        " — not in ⟦Keep Subtitle Languages⟧ "
        "(undefined, taken as eng by ⟦Fix Undefined Subtitle Language Tags⟧)")


def test_a_dropped_tagged_subtitle_names_keep_subtitle_languages():
    """
    A German subtitle, with Keep Subtitle Languages at Japanese. The line
    said "not in keep list", which named no setting; it names the one that
    dropped the track, marked so the page shows it as a setting.
    """
    cfg = _prod(keep_subtitle_languages=["jpn"], keep_forced_subtitles=False,
                extract_text_subtitles_to_srt=False)
    d = analyze_file(_fmt(), [VIDEO, _audio(), _sub(2, lang="ger")], cfg)
    action = _action_for(d, 2)
    assert action.action_type == "drop_track"
    assert action.description.endswith(" — not in ⟦Keep Subtitle Languages⟧")


# ── A kept subtitle, through to the file ─────────────────────────────────────

ffmpeg_required = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available",
)


def _languages(path):
    """(codec_type, language tag) for every stream of a real file."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    return [(s["codec_type"], s.get("tags", {}).get("language"))
            for s in json.loads(out)["streams"]]


@ffmpeg_required
def test_a_kept_subtitle_always_fix_tags_is_written_with_the_tag(tmp_path):
    """
    With extraction off a kept subtitle stays in the file, and the tag
    Always Fix gives it is written by the subtitle loop of
    build_ffmpeg_command. The tests above stop at the action's
    target_language; nothing ran that loop, and a mutant of it passed the
    whole suite.

    The French track comes before the untagged one and a German track
    before both, which the job drops: the tag has to land on the second
    subtitle of the output, which is neither the first subtitle nor the
    untagged track's place among the source's subtitles. FFmpeg accepts a
    tag aimed at a stream the output does not have and writes nothing, so
    only the file can tell.

    Verified by mutation, 4 applied, 4 killed, all four surviving the whole
    suite first: the tag never written, written to the first subtitle,
    written to the track's place among the source's subtitles (the dropped
    one counted), and written as an audio tag.
    """
    def srt(name):
        path = tmp_path / f"{name}.srt"
        path.write_text(f"1\n00:00:00,000 --> 00:00:01,500\n{name}\n")
        return str(path)

    source = tmp_path / "Movie.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=2",
        "-f", "lavfi", "-i", "sine=duration=2",
        "-i", srt("ger"), "-i", srt("fre"), "-i", srt("und"),
        *[a for i in range(5) for a in ("-map", str(i))],
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-c:s", "copy",
        "-metadata:s:a:0", "language=jpn",
        "-metadata:s:s:0", "language=ger", "-metadata:s:s:1", "language=fre",
        "-metadata:s:s:2", "language=und", str(source)], check=True)
    # Matroska stores "und" as its default, so the third is read back
    # untagged, which the scanner reads as und.
    assert [lang for kind, lang in _languages(source) if kind == "subtitle"] == \
        ["ger", "fre", None], "fixture changed"

    tracks = extract_tracks(probe_file(str(source)))
    cfg = _prod(prefer_mp4_container=False, extract_text_subtitles_to_srt=False,
                fix_undefined_language="always_fix", undefined_language_value="eng",
                keep_audio_languages=["jpn"], keep_subtitle_languages=["fre", "eng"])
    decision = analyze_file(_fmt(str(source)), tracks, cfg)
    assert decision.target_container == "mkv", "fixture changed"
    assert [(a.action_type, a.stream_index, a.target_language)
            for a in decision.actions if a.track_type == "subtitle"] == [
        ("drop_track", 2, None), ("copy_track", 3, None),
        ("copy_track", 4, "eng")], "fixture changed"

    result = asyncio.run(execute_ffmpeg(str(source), str(source), decision, tracks, job_id=1))
    assert result.success, result.error
    assert _languages(result.output_path) == [
        ("video", None), ("audio", "jpn"), ("subtitle", "fre"), ("subtitle", "eng")]
