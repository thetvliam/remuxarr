"""
Remove Undefined Audio and Remove Undefined Subtitles: a track with no
language goes when the file has the languages the user keeps.

Asked for in issue #83: a file often has the language wanted and, beside it,
a track that says nothing of what it is. Such a track was always kept, and
still is unless one of these settings says otherwise. Each is Never (the
default), any_kept (one kept language is there) or every_kept (all are).

What the rule must not do is take the only track worth having, so most tests
here are of files it leaves alone: no kept language, a commentary or a forced
subtitle standing in for one, a subtitle that is going itself, an original
language that is missing. The rest are about its place among the other rules:
before Always Fix, which would tag the track as the language beside it and
keep both, and before Always Ask.

Verified by mutation, 40 applied, 40 killed. No test before these turned
either setting on, so the 26 that could be put together passed the suite as
it stood (4160 tests), and nothing in it reached the rule. Four were killed
there already: Never removing as any does, the two defaults, and Never not
offered.

  how much is there    any taken as every, and the reverse; any tagged track
                       enough; a regional entry not looked for; an empty list
                       satisfied by nothing; Never removing as any does
  what stands for a    a commentary counted, or only one named in English
  language             told; a forced subtitle; one an answer or Always
                       Remove takes out; an image kept by an answer, or with
                       extraction off, not counted
  what stays           an undefined forced subtitle going whatever Always Keep
                       Forced says, or staying; one the user said to keep
                       going; AC3 Forge's track taken for another undefined one
  each its own         audio reading the subtitles' setting, and the reverse
  Always Fix           before the rule, for audio and for subtitles; given
                       what goes, for each; given nothing with the setting on
  answers              not read, for audio and for subtitles; an answered
                       track matched by its old region
  the original         not one of every language; passed over when it is not
  language             known; asked for with the setting off, or by any
                       language; the plain list read without it
  the plan             the keep rule not told, for audio and for subtitles;
                       the reason not given, for each; any said for every
  the settings         on by default, for each; Never not offered
"""
import asyncio
import subprocess

import pytest

from app.core.decision import analyze_file
from tests import test_kept_file_tags as _kt
from tests.conftest import make_file_info, make_track
from tests.test_quicktime_files import _packets, needs_ffmpeg

# That file's: a file-backed database, scratch folders and an empty library.
# English audio is kept and revert points are on.
rig = _kt.rig

ANY, EVERY = "any_kept", "every_kept"
AUDIO, SUBS = "remove_undefined_audio", "remove_undefined_subtitles"


def _track(kind, si, spec):
    """"eng", or a dict of make_track's arguments (language, title, ...),
    with language_ietf as well."""
    spec = {"language": spec} if isinstance(spec, str) else dict(spec)
    region = spec.pop("language_ietf", None)
    spec.setdefault("codec", "aac" if kind == "audio" else "subrip")
    return {**make_track(stream_index=si, track_type=kind, **spec), "language_ietf": region}


def _decide(settings, audio=("eng",), subs=(), original=None, **more):
    """The decision for a Matroska with these tracks, numbered from 1 in the
    order given, and the tracks."""
    kinds = [("audio", a) for a in audio] + [("subtitle", s) for s in subs]
    tracks = [make_track(stream_index=0, track_type="video", codec="h264"),
              *(_track(kind, n, spec) for n, (kind, spec) in enumerate(kinds, 1))]
    info = make_file_info(path="/m/Film.mkv", container="mkv", original_language=original)
    cfg = {**settings, "prefer_mp4_container": False,
           "extract_text_subtitles_to_srt": False, **more.pop("cfg", {})}
    return analyze_file(info, tracks, cfg, **more), tracks


def _dropped(decision):
    return [a.stream_index for a in decision.actions if a.action_type == "drop_track"]


def _tagged(decision):
    return {a.stream_index: a.target_language for a in decision.actions
            if getattr(a, "target_language", None)}


def _both(when, **cfg):
    return {AUDIO: when, SUBS: when, **cfg}


# ── Which files it takes a track from ────────────────────────────────────────

ENG, TWO = ["eng"], ["eng", "jpn"]


@pytest.mark.parametrize("tracks, keep, when_any, when_every", [
    (["eng", "und"], ENG, [2], [2]),
    (["und", "eng"], ENG, [1], [1]),
    (["eng", "und", "und"], ENG, [2, 3], [2, 3]),
    # The undefined one may be the Japanese.
    (["eng", "und"], TWO, [2], []),
    (["eng", "jpn", "und"], TWO, [3], [3]),
    # Nothing the user keeps: the undefined one may be all there is.
    (["und"], ENG, [], []),
    (["und", "und"], ENG, [], []),
    (["eng"], ENG, [], []),
], ids=lambda v: "+".join(v) if v and isinstance(v[0], str) else None)
@pytest.mark.parametrize("kind", ["audio", "subs"])
def test_it_goes_when_what_the_user_keeps_is_there(
        settings, kind, tracks, keep, when_any, when_every):
    file = {"audio": tracks} if kind == "audio" else {"audio": (), "subs": tracks}
    for when, gone in ((ANY, when_any), (EVERY, when_every), ("never", [])):
        d, _ = _decide(settings, **file, cfg=_both(
            when, keep_audio_languages=keep, keep_subtitle_languages=keep))
        assert _dropped(d) == gone, when


def test_an_empty_list_names_no_language_that_is_there(settings):
    """The English goes, as nothing keeps it; the undefined ones stay."""
    for when in (ANY, EVERY):
        d, _ = _decide(settings, ["eng", "und"], ["eng", "und"], cfg=_both(
            when, keep_audio_languages=[], keep_subtitle_languages=[]))
        assert _dropped(d) == [1, 3], when


def test_a_file_in_another_language_keeps_its_undefined_tracks(settings):
    """Its French goes for not being in the list, as it always did; its
    undefined tracks may be the English."""
    d, _ = _decide(settings, ["fre", "und"], ["fre", "und"],
                   cfg=_both(ANY, keep_default_audio=False))
    assert _dropped(d) == [1, 3]


def test_each_setting_is_for_its_own_kind_of_track(settings):
    file = (["eng", "und"], ["eng", "und"])
    assert _dropped(_decide(settings, *file, cfg={AUDIO: ANY})[0]) == [2]
    assert _dropped(_decide(settings, *file, cfg={SUBS: ANY})[0]) == [4]


def test_an_install_that_has_not_chosen_removes_none(settings):
    from app.database.session import DEFAULT_APP_SETTINGS

    assert DEFAULT_APP_SETTINGS[AUDIO] == DEFAULT_APP_SETTINGS[SUBS] == "never"
    cfg = {k: v for k, v in settings.items() if k not in (AUDIO, SUBS)}
    assert _dropped(_decide(cfg, ["eng", "und"], ["eng", "und"])[0]) == []


def test_the_plan_says_why(settings):
    file = (["eng", "und"], ["eng", "und"])
    said = {when: [a.description.split(" — ")[1] for a in _decide(
                settings, *file, cfg=_both(when, fix_undefined_language="always_fix",
                                           fix_undefined_language_audio="always_fix"))[0].actions
                   if a.action_type == "drop_track"] for when in (ANY, EVERY)}
    assert said == {
        ANY: ["undefined, and a language you keep is there (⟦Remove Undefined Audio⟧)",
              "undefined, and a language you keep is there (⟦Remove Undefined Subtitles⟧)"],
        EVERY: ["undefined, and every language you keep is there (⟦Remove Undefined Audio⟧)",
                "undefined, and every language you keep is there (⟦Remove Undefined Subtitles⟧)"]}


# ── What does not stand for a language ───────────────────────────────────────

@pytest.mark.parametrize("title", [
    "Director's Commentary", "Commentaire du réalisateur", "Audiokommentar",
    "Comentarios", "Audio Description", "Audiodeskription", "Descriptive Audio"])
@pytest.mark.parametrize("kind", ["audio", "subs"])
def test_a_commentary_does_not_let_the_main_track_go(settings, kind, title):
    tracks = ["und", {"language": "eng", "title": title}]
    file = {"audio": tracks} if kind == "audio" else {"subs": tracks}
    d, _ = _decide(settings, **file, cfg=_both(ANY))
    assert _dropped(d) == []


def test_an_undefined_commentary_goes(settings):
    d, _ = _decide(settings, ["eng", {"language": "und", "title": "Commentary"}], cfg=_both(ANY))
    assert _dropped(d) == [2]


def test_a_forced_subtitle_does_not_let_the_full_one_go(settings):
    signs = {"language": "eng", "is_forced": True}
    assert _dropped(_decide(settings, subs=[signs, "und"], cfg=_both(ANY))[0]) == []
    assert _dropped(_decide(settings, subs=[signs, "eng", "und"], cfg=_both(ANY))[0]) == [4]


@pytest.mark.parametrize("keep_forced, gone", [(True, [3]), (False, [3, 4])])
def test_an_undefined_forced_subtitle_goes_by_always_keep_forced(settings, keep_forced, gone):
    subs = ["eng", "und", {"language": "und", "is_forced": True}]
    d, _ = _decide(settings, subs=subs, cfg=_both(ANY, keep_forced_subtitles=keep_forced))
    assert _dropped(d) == gone


def test_a_subtitle_being_removed_does_not_take_the_undefined_one_with_it(settings):
    """By the user's answer on the Review page."""
    d, _ = _decide(settings, subs=["eng", "und"], cfg=_both(ANY),
                   subtitle_overrides={2: "remove"})
    assert _dropped(d) == [2]


@pytest.mark.parametrize("handling, extract, answers, gone", [
    # The English one is an image, which this setting removes.
    ("always_remove", True, {}, [2]),
    # Unless the user said to keep it, or nothing is being extracted.
    ("always_remove", True, {2: "keep"}, [3]),
    ("always_remove", False, {}, [3]),
    ("always_keep", True, {}, [3]),
])
def test_nor_does_an_image_that_is_always_removed(settings, handling, extract, answers, gone):
    pgs = {"language": "eng", "codec": "hdmv_pgs_subtitle"}
    d, _ = _decide(settings, subs=[pgs, "und"], subtitle_overrides=answers,
                   cfg=_both(ANY, image_subtitle_handling=handling,
                             extract_text_subtitles_to_srt=extract))
    assert _dropped(d) == gone


# ── Before Always Fix and Always Ask ─────────────────────────────────────────

FIX = {"fix_undefined_language": "always_fix", "fix_undefined_language_audio": "always_fix"}
ASK = {"fix_undefined_language": "always_ask", "fix_undefined_language_audio": "always_ask"}


def test_it_comes_before_always_fix(settings):
    """Which would tag the lone undefined track English and keep two."""
    file = (["eng", "und"], ["eng", "und"])
    d, _ = _decide(settings, *file, cfg=FIX)
    assert (_dropped(d), _tagged(d)) == ([], {2: "eng", 4: "eng"})
    d, _ = _decide(settings, *file, cfg=_both(ANY, **FIX))
    assert (_dropped(d), _tagged(d)) == ([2, 4], {})


def test_always_fix_still_tags_what_is_left(settings):
    d, _ = _decide(settings, ["und"], ["und"], cfg=_both(ANY, **FIX))
    assert (_dropped(d), _tagged(d)) == ([], {1: "eng", 2: "eng"})


def test_what_goes_does_not_count_for_always_fix(settings):
    """Of two undefined subtitles the forced one stays, and is then the lone
    one: tagged by this job, not by the one after the next scan."""
    subs = ["eng", "und", {"language": "und", "is_forced": True}]
    d, _ = _decide(settings, subs=subs, cfg=_both(ANY, **FIX))
    assert (_dropped(d), _tagged(d)) == ([3], {4: "eng"})


def test_always_ask_asks_only_about_what_is_left(settings):
    d, _ = _decide(settings, ["eng", "und"], ["eng", "und"], cfg=_both(ANY, **ASK))
    assert (d.undefined_audio_flags, d.subtitle_language_mismatches) == ([], [])
    d, _ = _decide(settings, ["und"], ["und"], cfg=_both(ANY, **ASK))
    assert [f["stream_index"] for f in d.undefined_audio_flags] == [1]
    assert [f["stream_index"] for f in d.subtitle_language_mismatches] == [2]


def test_an_undefined_subtitle_is_neither_extracted_nor_asked_about(settings):
    """A text one would be written beside the video as Film.und.srt, and an
    image one would hold the file for an answer."""
    image = {"language": "und", "codec": "hdmv_pgs_subtitle"}
    d, _ = _decide(settings, subs=["eng", "und", image],
                   cfg=_both(ANY, extract_text_subtitles_to_srt=True))
    assert not d.is_manual_review
    assert _dropped(d) == [3, 4]
    assert [a.stream_index for a in d.actions if a.action_type == "extract_subtitle"] == [2]


# ── The user's answers ───────────────────────────────────────────────────────

def test_an_answered_track_is_the_language_it_was_answered_as(settings):
    """English, it stays and lets the other undefined one go. French, it goes
    by the list and says nothing about the other."""
    file = (["und", "und"], ["und", "und"])
    for answer, gone in (("eng", [2, 4]), ("fre", [1, 3])):
        d, _ = _decide(settings, *file, cfg=_both(ANY),
                       audio_language_overrides={1: answer},
                       subtitle_language_overrides={3: answer})
        assert _dropped(d) == gone


@pytest.mark.parametrize("answer", ["keep", "extract"])
def test_an_undefined_subtitle_the_user_said_to_keep_stays(settings, answer):
    d, _ = _decide(settings, subs=["eng", "und"], cfg=_both(ANY, **FIX),
                   subtitle_overrides={3: answer})
    assert _dropped(d) == []
    if answer == "keep":
        assert _tagged(d) == {3: "eng"}, "and is the lone one, for Always Fix"


# ── Regions, the original language and AC3 Forge ─────────────────────────────

LATIN, SPAIN = ({"language": "spa", "language_ietf": tag} for tag in ("es-419", "es-ES"))


@pytest.mark.parametrize("kind", ["audio", "subs"])
def test_a_regional_entry_is_there_when_its_region_is(settings, kind):
    def gone(tracks, when, keep, **answers):
        file = {"audio": tracks} if kind == "audio" else {"audio": (), "subs": tracks}
        name = "audio_language_overrides" if kind == "audio" else "subtitle_language_overrides"
        d, _ = _decide(settings, **file, **({name: answers["of"]} if answers else {}),
                       cfg=_both(when, keep_audio_languages=keep, keep_default_audio=False,
                                 keep_subtitle_languages=keep))
        return _dropped(d)

    assert gone([LATIN, "und"], ANY, ["es-419"]) == [2]
    # Spain's alone: a subtitle goes, and says nothing about the undefined
    # one. Audio in a file with none in the list is judged by its language
    # (decision._judged_by_language_if_none_match), so it stays and the
    # undefined track goes, as in an MP4 of the same film. The undefined one
    # was kept before, and Spain's dropped.
    assert gone([SPAIN, "und"], ANY, ["es-419"]) == ([2] if kind == "audio" else [1])
    assert gone(["eng", SPAIN, "und"], EVERY, ["eng", "es-419"]) == [2]
    assert gone(["eng", LATIN, "und"], EVERY, ["eng", "es-419"]) == [3]
    # An answer replaces the region, so Spanish may be either.
    assert gone([SPAIN, "und"], ANY, ["es-419"], of={1: "spa"}) == [2]


@pytest.mark.parametrize("mode, original, audio, when, gone", [
    # Beside a dub alone, the undefined track is most likely the original.
    ("keep_both", "jpn", ["eng", "und"], EVERY, []),
    ("keep_both", "jpn", ["eng", "jpn", "und"], EVERY, [3]),
    ("keep_both", "jpn", ["jpn", "und"], EVERY, []),
    ("original_only", "jpn", ["eng", "und"], EVERY, []),
    ("original_only", "jpn", ["jpn", "und"], EVERY, [2]),
    # Not known: it cannot be said to be there.
    ("keep_both", None, ["eng", "und"], EVERY, []),
    ("original_only", None, ["eng", "und"], EVERY, []),
    ("off", None, ["eng", "und"], EVERY, [2]),
    ("off", "jpn", ["eng", "und"], EVERY, [2]),
    # Any language: the original is one of them, and none has to be.
    ("keep_both", "jpn", ["eng", "und"], ANY, [2]),
    ("keep_both", "jpn", ["jpn", "und"], ANY, [2]),
    ("original_only", "jpn", ["jpn", "und"], ANY, [2]),
    ("original_only", "jpn", ["eng", "und"], ANY, [2]),
    ("keep_both", None, ["eng", "und"], ANY, [2]),
])
def test_the_original_language_is_one_the_user_keeps(
        settings, mode, original, audio, when, gone):
    d, _ = _decide(settings, audio, original=original,
                   cfg=_both(when, original_language_audio=mode, keep_default_audio=False))
    assert _dropped(d) == gone


def test_the_track_ac3_forge_added_stays_with_what_it_was_made_from(settings):
    """Made from the English track and left with no language, it is the user's
    own. Made from an undefined one that goes, it goes too."""
    made = {"language": "und", "codec": "ac3", "channels": 6}
    source = {"language": "und", "channels": 6}
    d, _ = _decide(settings, ["eng", made], cfg=_both(ANY), forged_ac3_audio_index=1)
    assert _dropped(d) == []
    d, _ = _decide(settings, ["eng", source, made], cfg=_both(ANY), forged_ac3_audio_index=2)
    assert _dropped(d) == [2, 3]


# ── Through a real job ───────────────────────────────────────────────────────

def _film(path):
    """An English and an undefined track, of audio and of subtitles."""
    srt = path.with_suffix(".txt")
    srt.write_text("1\n00:00:00,100 --> 00:00:00,900\nHello\n")
    command = ["ffmpeg", "-v", "error", "-y",
               "-f", "lavfi", "-i", "testsrc=size=64x36:rate=10:duration=1",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
               "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
               "-f", "srt", "-i", str(srt),
               "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-map", "3:s",
               "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-c:s", "srt",
               "-metadata:s:a:0", "language=eng", "-metadata:s:s:0", "language=eng", str(path)]
    subprocess.run(command, check=True)
    srt.unlink()
    return path


def _languages(path):
    from app.core.probe import extract_tracks, probe_file

    return [(t["track_type"], t["language"]) for t in extract_tracks(probe_file(str(path)))
            if t["track_type"] != "video"]


@needs_ffmpeg
def test_a_job_removes_them_and_a_revert_brings_them_back(rig):
    from app.core import scanner
    from app.core.revert_restore import restore_revert_point
    from app.database.models import QueueItem, RevertPoint

    film = _film(rig.library / "Film.mkv")
    before = _languages(film), _packets(film)
    assert before[0] == [("audio", "eng"), ("audio", "und"),
                         ("subtitle", "eng"), ("subtitle", "und")]
    _kt._set(rig, extract_text_subtitles_to_srt=False, **_both(ANY))

    _kt._scan_and_run(rig)
    assert _languages(film) == [("audio", "eng"), ("subtitle", "eng")]

    with rig.Session() as db:
        scanner.scan_library(db, [str(rig.library)], force_probe=True)
        assert [q.status for q in db.query(QueueItem)].count("pending") == 0
        point = db.query(RevertPoint).one().id
    outcome = asyncio.run(restore_revert_point(point))
    assert outcome.success, outcome.error
    assert (_languages(film), _packets(film)) == before


@pytest.mark.parametrize("key", [AUDIO, SUBS])
def test_the_settings_page_offers_the_three_choices(key):
    from app.api.routes.settings import SETTINGS_SCHEMA

    entry = next(e for e in SETTINGS_SCHEMA if e["key"] == key)
    assert [o["value"] for o in entry["options"]] == ["never", ANY, EVERY]
