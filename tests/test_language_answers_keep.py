"""
A Language Review answer feeds the keep decision (decision.py, "Language
Review answers"). An answer is judged as if the file were tagged with it:
an audio answer by the keep list and every other audio rule, a subtitle
answer by Keep Subtitle Languages, its regional entries and Keep Forced
Subtitles.

An answer is written into the file as the track's tag. The keep rules used
to read the tag before it, and the next scan read the tag the job had
written, so the two disagreed: a track answered in a language the keep list
does not hold was kept, tagged, and removed by the next scan. That was
fixed by keeping every answered track, which left no way to remove one: a
user answered a file's two untagged tracks English and German, with only
English kept, and the German track stayed through Re-process and Re-check.
An audio answer now goes by the keep list in the job that writes it, and
since item 33 a subtitle answer does too.

Always Fix's pre-pass counts an answered track as tagged too, for either
type. Counted as untagged, it kept a second untagged track from being the
file's lone one until the job had dropped the answered track, and the next
scan then tagged that track Primary Language: two jobs for one decision.

Each test decides a file, applies the plan as a job would (answers carried
to their tracks' new positions, as scanner.rekey_track_answers carries
them), and decides again: the second decision must have nothing to do.

Answers going by the keep list verified by mutation, 6 applied, 6 killed.
Each was run first against the full suite as it stood (3251 tests, with
the nine that pinned an answered audio track as always kept, or the Always
Fix count that went with it, deselected), and each survived it:

  • an answered track kept whatever the keep  → five tests here, and the
    list says (the old rule)                    two real runs of item 32
                                                in test_language_answer_
                                                during_job
  • the fallback counting an answered track   → the fallback test and the
    as surviving                                one-job fallback test (the
                                                first lost all its audio)
  • Always Fix counting an answered track as  → the one-job fallback test,
    untagged again                              the Always Fix test, and
                                                the real re-check in
                                                test_language_answer_
                                                during_job
  • Always Fix ignoring answers altogether    → the Always Fix test and
                                                that real re-check
  • the drop line not naming the answer       → the item 32 test
  • the fallback's warning not naming it      → the one-job fallback test

No mutant is claimed by the keep list test: the old rule kept both tracks
there too. Those six were the audio change (item 32).

Subtitle answers going by the keep list (item 33) verified by mutation, 5
applied, 5 killed. Each was run first against the full suite as it stood
(3390 tests, with the three that pinned an answered subtitle as always
kept deselected by node id), and each survived it:

  • an answered subtitle kept whatever the    → nine tests: five here, the
    keep list says (the old rule)               Always Fix and regional
                                                ones in test_decision and
                                                test_subtitle_language_
                                                path, and both real runs
                                                in test_language_answer_
                                                during_job
  • the answer not read, so an untagged       → six: four here, the
    answered track kept as untagged             regional test and the
                                                first real run
  • an answered track keeping its own region  → the regional test in
                                                test_subtitle_language_path
  • Always Fix counting an answered subtitle  → the Always Fix test here
    as untagged again
  • the drop line not naming the answer       → the item 33 test

Ordering the answer after Always Fix's mapping in _effective_sub_lang is
equivalent and not run: the pre-pass maps no answered track, so the two
never apply to one track.

When _sub_is_kept came to call decision.subtitle_language_kept, the rule
Subtitle Language Review now applies to an extracted subtitle as well, the
first mutant was re-aimed at the call and run with the third against the
full suite: the same killers as above. Not baseline evidence; that came
before the move.
"""

import logging

from app.core.decision import analyze_file
from tests.conftest import make_file_info, make_track

_INFO = make_file_info(path="/m/Film.mkv", container="mkv", video_codec="h264")


def _settings(settings, **over):
    return {**settings, "prefer_mp4_container": False, "extract_text_subtitles_to_srt": False,
            "fix_undefined_language": "always_ask", "fix_undefined_language_audio": "always_ask",
            "undefined_language_value": "eng", **over}


def _decide(tracks, cfg, audio=None, subs=None, subtitle_overrides=None):
    return analyze_file(_INFO, tracks, cfg, audio_language_overrides=audio or {},
                        subtitle_language_overrides=subs or {},
                        subtitle_overrides=subtitle_overrides or {})


def _apply(tracks, decision, audio, subs):
    """The tracks a job leaves, and its answers moved with them."""
    acts = {a.stream_index: a for a in decision.actions if a.stream_index is not None}
    out, moved = [], {}
    for t in tracks:
        a = acts.get(t["stream_index"])
        if a is not None and a.action_type in ("drop_track", "extract_subtitle"):
            continue
        t = dict(t)
        if a is not None and a.target_language:
            t["language"] = a.target_language
        moved[t["stream_index"]] = len(out)
        out.append(t)
    for i, t in enumerate(out):
        t["stream_index"] = i
    rekey = lambda answers: {moved[si]: v for si, v in answers.items() if si in moved}
    return out, rekey(audio), rekey(subs)


def _settled(tracks, cfg, decision, audio=None, subs=None):
    """What the job leaves, as (type, language) pairs, after checking a
    rescan of it, with its answers, has nothing to do."""
    after, audio_after, subs_after = _apply(tracks, decision, audio or {}, subs or {})
    again = _decide(after, cfg, audio_after, subs_after)
    assert not again.should_process, again.reason
    return [(t["track_type"], t["language"]) for t in after if t["track_type"] != "video"]


def _actions(decision, track_type):
    return {a.stream_index: (a.action_type, a.target_language)
            for a in decision.actions if a.track_type == track_type}


def _webdl():
    """The testlib's file 03: English E-AC3 (default), German DTS, and an
    untagged director's commentary."""
    return [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, codec="eac3", language="eng", channels=6,
                   channel_layout="5.1", is_default=True),
        make_track(stream_index=2, codec="dts", language="ger", channels=6,
                   channel_layout="5.1"),
        make_track(stream_index=3, codec="aac", language="und",
                   title="Director's Commentary"),
    ]


def _two_untagged():
    """Item 32's files: two untagged audio tracks, German then English."""
    return [
        make_track(stream_index=0, track_type="video", codec="mpeg4"),
        make_track(stream_index=1, codec="mp3", language="und"),
        make_track(stream_index=2, codec="mp3", language="und"),
    ]


def test_a_track_answered_outside_the_keep_list_is_dropped_in_one_job(settings):
    """
    Item 32. Keep Audio Languages is English, and the file's two untagged
    tracks are answered German and English. The German one goes in the job
    that tags the English one; it used to be kept, tagged, and kept for
    good. German comes first, so a rule that looked only at tracks already
    kept would not yet have seen the English one.
    """
    tracks = _two_untagged()
    cfg = _settings(settings, keep_audio_languages=["eng"])
    answers = {1: "ger", 2: "eng"}
    d = _decide(tracks, cfg, audio=answers)
    assert _actions(d, "audio") == {1: ("drop_track", None), 2: ("copy_track", "eng")}
    drop = next(a for a in d.actions if a.stream_index == 1)
    assert "answered ger in Audio Language Review: not in ⟦Keep Audio Languages⟧" in drop.description
    assert _settled(tracks, cfg, d, audio=answers) == [("audio", "eng")]


def test_the_keep_list_at_the_time_decides_an_answered_track(settings):
    """The same answers with German added to the keep list: both are kept
    and tagged. An answer says what a track is; whether it stays is for the
    settings as they are when the file is decided."""
    tracks = _two_untagged()
    cfg = _settings(settings, keep_audio_languages=["eng", "ger"])
    answers = {1: "ger", 2: "eng"}
    d = _decide(tracks, cfg, audio=answers)
    assert _actions(d, "audio") == {1: ("copy_track", "ger"), 2: ("copy_track", "eng")}
    assert _settled(tracks, cfg, d, audio=answers) == [("audio", "ger"), ("audio", "eng")]


def test_a_tagged_track_answered_outside_the_keep_list_is_dropped(settings):
    """Two tracks tagged English, the second answered German in Audio
    Language Review: it is judged by the answer, not by its tag."""
    tracks = [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, codec="ac3", language="eng"),
        make_track(stream_index=2, codec="aac", language="eng"),
    ]
    cfg = _settings(settings, keep_audio_languages=["eng"])
    d = _decide(tracks, cfg, audio={2: "ger"})
    assert _actions(d, "audio") == {1: ("copy_track", None), 2: ("drop_track", None)}
    assert _settled(tracks, cfg, d, audio={2: "ger"}) == [("audio", "eng")]


def test_an_audio_track_answered_outside_the_keep_list_goes_by_it(settings):
    """
    Keep Audio Languages is French, and Keep Default Audio keeps the default
    English track. The commentary, answered Japanese, is dropped as a track
    tagged Japanese would be. It used to be kept as untagged, tagged
    Japanese, and removed by the next scan; then it was kept for good.
    """
    tracks = _webdl()
    cfg = _settings(settings, keep_audio_languages=["fre"], keep_default_audio=True)
    d = _decide(tracks, cfg, audio={3: "jpn"})
    assert _actions(d, "audio") == {1: ("copy_track", None), 2: ("drop_track", None),
                                    3: ("drop_track", None)}
    assert _settled(tracks, cfg, d, audio={3: "jpn"}) == [("audio", "eng")]


def test_answering_the_track_the_fallback_kept_settles_in_one_job(settings, caplog):
    """
    Keep Default Audio off, nothing French, Always Fix: the fallback keeps
    the English track, and the untagged commentary is taken as English and
    dropped. The English track is answered Japanese. The commentary is
    still the file's one untagged track, so it is still taken as English
    and dropped, and the fallback keeps the answered track as Japanese.

    Counted among the untagged tracks, the answer kept the commentary from
    being the lone one: it stayed untagged and kept, the fallback stood
    down, and the answered track was dropped. The next scan then found the
    commentary alone and tagged it English. Before answers went by the keep
    list, the answered track was kept beside it instead.
    """
    tracks = _webdl()
    cfg = _settings(settings, keep_audio_languages=["fre"], keep_default_audio=False,
                    fix_undefined_language_audio="always_fix")
    with caplog.at_level(logging.WARNING, logger="app.core.decision"):
        d = _decide(tracks, cfg, audio={1: "jpn"})
    assert _actions(d, "audio") == {1: ("copy_track", "jpn"), 2: ("drop_track", None),
                                    3: ("drop_track", None)}
    # The fallback's warning names the answer, not the tag the file has.
    assert "kept stream 1, answered 'jpn' in Audio Language Review" in caplog.text
    assert _settled(tracks, cfg, d, audio={1: "jpn"}) == [("audio", "jpn")]


def test_under_always_fix_answering_one_of_two_untagged_tracks_tags_the_other(settings):
    """
    Always Fix, two untagged tracks: neither is the file's lone one, so
    both are asked about. One is answered German, outside the keep list.
    The other is now the file's one untagged track, so it is taken as
    English and tagged in the same job that drops the German one, rather
    than being asked about. That is the cost of counting an answer as a
    tag; counted as untagged, the German track's answer held the other
    back until a job had dropped it, and a second job tagged it.
    """
    tracks = _two_untagged()
    cfg = _settings(settings, keep_audio_languages=["eng"],
                    fix_undefined_language_audio="always_fix")
    d = _decide(tracks, cfg, audio={1: "ger"})
    assert _actions(d, "audio") == {1: ("drop_track", None), 2: ("copy_track", "eng")}
    assert d.undefined_audio_flags == []
    assert _settled(tracks, cfg, d, audio={1: "ger"}) == [("audio", "eng")]


def test_an_answer_in_a_preferred_language_stops_keep_default_audio(settings):
    """
    A default German track and one tagged Japanese, answered English: there
    is preferred audio, so the German track is not kept as the default. It
    used to be, and the next scan dropped it once English was written.
    """
    tracks = [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, codec="ac3", language="ger", is_default=True),
        make_track(stream_index=2, codec="aac", language="jpn"),
    ]
    cfg = _settings(settings, keep_audio_languages=["eng"], keep_default_audio=True)
    d = _decide(tracks, cfg, audio={2: "eng"})
    assert _actions(d, "audio") == {1: ("drop_track", None), 2: ("copy_track", "eng")}
    assert _settled(tracks, cfg, d, audio={2: "eng"}) == [("audio", "eng")]


def test_an_answered_track_outside_the_keep_list_leaves_the_fallback_to_decide(settings):
    """
    Nothing French, Keep Default Audio off, and the Japanese track answered
    Spanish. No track is kept by the keep rules, so the fallback keeps the
    first audio track, as it would if the file were tagged German and
    Spanish, and the answered track goes. It used to be kept instead, and
    the fallback stood down. Counted as surviving there while the keep
    rules drop it, the answer would leave the file with no audio at all.
    """
    tracks = [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, codec="ac3", language="ger"),
        make_track(stream_index=2, codec="aac", language="jpn"),
    ]
    cfg = _settings(settings, keep_audio_languages=["fre"], keep_default_audio=False)
    d = _decide(tracks, cfg, audio={2: "spa"})
    assert _actions(d, "audio") == {1: ("copy_track", None), 2: ("drop_track", None)}
    assert _settled(tracks, cfg, d, audio={2: "spa"}) == [("audio", "ger")]


def _two_subtitles():
    """The testlib's file 13: an untagged subtitle and an English one."""
    return [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, codec="aac", language="jpn"),
        make_track(stream_index=2, track_type="subtitle", codec="subrip", language=None),
        make_track(stream_index=3, track_type="subtitle", codec="subrip", language="eng"),
    ]


def _two_untagged_subtitles(**forced):
    """Item 32's case for subtitles: English audio and two untagged text
    subtitles, the first German and the second English."""
    return [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, codec="aac", language="eng"),
        make_track(stream_index=2, track_type="subtitle", codec="subrip", language=None,
                   is_forced=forced.get("first", False)),
        make_track(stream_index=3, track_type="subtitle", codec="subrip", language=None),
    ]


def test_a_subtitle_answered_outside_the_keep_list_is_dropped_in_one_job(settings):
    """
    Item 33. Keep Subtitle Languages is English, and the file's two
    untagged subtitles are answered German and English. The German one goes
    in the job that tags the English one, and its line names the answer
    rather than the [und] it has now. It used to be kept, tagged, and kept
    for good, as audio answers were until item 32.
    """
    tracks = _two_untagged_subtitles()
    cfg = _settings(settings, keep_audio_languages=["eng"],
                    keep_subtitle_languages=["eng"], keep_forced_subtitles=False)
    answers = {2: "ger", 3: "eng"}
    d = _decide(tracks, cfg, subs=answers)
    assert _actions(d, "subtitle") == {2: ("drop_track", None), 3: ("copy_track", "eng")}
    drop = next(a for a in d.actions if a.stream_index == 2)
    assert drop.description == (
        "Drop subtitle [und] subrip (stream 2) — answered ger in Subtitle Language "
        "Review: not in ⟦Keep Subtitle Languages⟧")
    assert _settled(tracks, cfg, d, subs=answers) == [("audio", "eng"), ("subtitle", "eng")]


def test_the_keep_list_at_the_time_decides_an_answered_subtitle(settings):
    """
    The same answers with German in the keep list: both are kept and
    tagged. Take German out of the list afterwards and the next Re-check
    drops the German track, whose answer is still stored against it.
    """
    tracks = _two_untagged_subtitles()
    cfg = _settings(settings, keep_audio_languages=["eng"],
                    keep_subtitle_languages=["eng", "ger"], keep_forced_subtitles=False)
    answers = {2: "ger", 3: "eng"}
    d = _decide(tracks, cfg, subs=answers)
    assert _actions(d, "subtitle") == {2: ("copy_track", "ger"), 3: ("copy_track", "eng")}
    after, audio_after, subs_after = _apply(tracks, d, {}, answers)

    narrower = {**cfg, "keep_subtitle_languages": ["eng"]}
    again = _decide(after, narrower, audio_after, subs_after)
    assert _actions(again, "subtitle") == {2: ("drop_track", None), 3: ("copy_track", None)}


def test_a_forced_subtitle_answered_outside_the_keep_list_is_kept_by_keep_forced(settings):
    """Keep Forced Subtitles keeps a forced track whatever its language, so
    a forced one answered German is kept and tagged, as one tagged German
    would be."""
    tracks = _two_untagged_subtitles(first=True)
    cfg = _settings(settings, keep_audio_languages=["eng"],
                    keep_subtitle_languages=["eng"], keep_forced_subtitles=True)
    answers = {2: "ger", 3: "eng"}
    d = _decide(tracks, cfg, subs=answers)
    assert _actions(d, "subtitle") == {2: ("copy_track", "ger"), 3: ("copy_track", "eng")}
    assert _settled(tracks, cfg, d, subs=answers) == [
        ("audio", "eng"), ("subtitle", "ger"), ("subtitle", "eng")]


def test_under_always_fix_answering_one_of_two_untagged_subtitles_tags_the_other(settings):
    """
    Always Fix, two untagged subtitles: neither is the file's lone one, so
    both are asked about. One is answered German, outside the keep list.
    The other is now the file's one untagged subtitle, so it is taken as
    English and tagged in the same job that drops the German one, rather
    than being asked about, as for audio. Counted as untagged, the German
    track's answer held the other back until a job had dropped it, and a
    second job tagged it.
    """
    tracks = _two_untagged_subtitles()
    cfg = _settings(settings, keep_audio_languages=["eng"],
                    keep_subtitle_languages=["eng"], keep_forced_subtitles=False,
                    fix_undefined_language="always_fix")
    d = _decide(tracks, cfg, subs={2: "ger"})
    assert _actions(d, "subtitle") == {2: ("drop_track", None), 3: ("copy_track", "eng")}
    assert d.subtitle_language_mismatches == []
    assert _settled(tracks, cfg, d, subs={2: "ger"}) == [("audio", "eng"), ("subtitle", "eng")]


def test_under_always_fix_the_other_is_tagged_when_the_answered_subtitle_stays(settings):
    """
    The same, answered English and kept: the answered track still has no
    tag in the file until the job writes it, but it counts as tagged, so
    the other is the file's one untagged subtitle and is taken as English.
    The fix pass tags what the pre-pass mapped; counting for itself the
    kept tracks still untagged in the file, it would see two and tag
    neither.
    """
    tracks = _two_untagged_subtitles()
    cfg = _settings(settings, keep_audio_languages=["eng"],
                    keep_subtitle_languages=["eng"], keep_forced_subtitles=False,
                    fix_undefined_language="always_fix")
    d = _decide(tracks, cfg, subs={2: "eng"})
    assert _actions(d, "subtitle") == {2: ("copy_track", "eng"), 3: ("copy_track", "eng")}
    assert d.subtitle_language_mismatches == []


def test_an_image_subtitle_answered_outside_the_keep_list_is_dropped_not_asked_about(settings):
    """
    With extraction on, a kept PGS track is held for a decision, as it
    cannot become an .srt. One answered German, outside the keep list, is
    not kept, so it is dropped rather than asked about.
    """
    tracks = [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, codec="aac", language="eng"),
        make_track(stream_index=2, track_type="subtitle", codec="hdmv_pgs_subtitle",
                   language=None),
    ]
    cfg = _settings(settings, keep_audio_languages=["eng"],
                    keep_subtitle_languages=["eng"], keep_forced_subtitles=False,
                    extract_text_subtitles_to_srt=True, image_subtitle_handling="always_ask")
    d = _decide(tracks, cfg, subs={2: "ger"})
    assert not d.is_manual_review, d.reason
    assert _actions(d, "subtitle") == {2: ("drop_track", None)}


def test_a_subtitle_answered_before_its_extraction_goes_by_the_keep_list(settings):
    """
    With extraction on, an untagged text subtitle is asked about from the
    scan that plans its extraction, before the job takes it out of the
    file. Answered then, the answer reaches the decision: German, outside
    the keep list, is dropped rather than extracted as Film.de.srt, and
    English is extracted under its answer.
    """
    tracks = [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, codec="aac", language="eng"),
        make_track(stream_index=2, track_type="subtitle", codec="subrip", language=None),
    ]
    cfg = _settings(settings, keep_audio_languages=["eng"],
                    keep_subtitle_languages=["eng"], keep_forced_subtitles=False,
                    extract_text_subtitles_to_srt=True)
    asked = _decide(tracks, cfg)
    assert [m["stream_index"] for m in asked.subtitle_language_mismatches] == [2]
    assert _actions(_decide(tracks, cfg, subs={2: "ger"}), "subtitle") == {
        2: ("drop_track", None)}
    english = next(a for a in _decide(tracks, cfg, subs={2: "eng"}).actions
                   if a.stream_index == 2)
    assert (english.action_type, english.external_path) == ("extract_subtitle", "/m/Film.en.srt")


def test_a_remove_answer_still_removes_an_answered_subtitle(settings):
    """A "remove" answer (Delete, in Manual Review) is a choice to remove,
    and still wins."""
    tracks = _two_subtitles()
    cfg = _settings(settings, keep_audio_languages=["jpn"],
                    keep_subtitle_languages=["jpn"], keep_forced_subtitles=False)
    d = _decide(tracks, cfg, subs={2: "eng"}, subtitle_overrides={2: "remove"})
    assert _actions(d, "subtitle")[2] == ("drop_track", None)
