"""
Embedded fonts: keep the file as MKV, convert it anyway, or ask.

A font is only in a media file because its styled subtitles reference it by
name, and only Matroska can hold one. Converting such a file to MP4 loses
both halves at once — the fonts go, and the ASS tracks are flattened to SRT,
so text that was positioned over a sign in the picture becomes a line at the
bottom of the screen with the sign still visible behind it. A "Signs and
Songs" track ends up worse off than if it had been dropped.

Nothing about that fails. The job succeeds, the output size looks right, and
the symptom arrives whenever someone next watches the episode. The reported
case was 24 episodes of one show, each carrying 17 fonts and two ASS tracks,
all converted before anyone noticed.

WHY always_keep IS ONE LINE OF POLICY
-------------------------------------
It injects "keep" overrides for the styled tracks and nothing else. That is
enough because of machinery that already existed:

  * a "keep" override emits copy_track and skips extraction, so the styling
    survives
  * the track then sits in kept_subs
  * any kept subtitle makes subs_block_mp4 true
  * which makes the container gate decline to convert, and the file stays
    MKV, and the fonts survive

So there is no second assignment to target_container. The fast-start block
carries a comment asserting the container gate is its only assignment site,
and that assertion stays true. The audio rules live in a different section
and run untouched, which is the other half of the requirement: keeping the
styling must not mean keeping four audio tracks nobody wants.

Fourteen mutants, all confirmed surviving the full suite before this file
existed:

  the trigger   the font count ignored                          killed
                fired on any subtitle codec, not just styled    killed
                fired with no styled tracks present             killed
                already-resolved tracks asked about again       killed
  the policy    always_keep and always_remove swapped           killed
                always_keep not injecting the overrides         killed
                always_remove taking the review branch          killed
                the default resolving to something else         killed
  the outcome   the styled track extracted under always_keep    killed
                the container converted under always_keep       killed
                audio rules suppressed along with the rest      killed
  the review    should_process left true                        killed
                the flagged payload omitting the tracks         killed
                the reason not naming the font count            killed

Three more for the keep rule, added when the gate was found asking about
every styled track in the file, run against the full suite before their
tests existed. The rule inverted was already killed by eleven tests here and
elsewhere, every one of whose tracks is English. The other two survived:

  the keep rule the gate ignoring it                            killed
                a bare language check instead of the shared rule killed

Three more for an explicit Extract answer, which matches always_remove
where a Remove answer does not. Each was run against the full 1520-test
suite before its test existed, and all three survived:

  the answer    Extract not overriding the extraction setting   killed
                Extract not overriding the keep list            killed
                the description not naming the review           killed

Four for one review holding both subtitle gates' tracks, each run against
the full 1532-test suite before its test existed, and all four survived:

  the merge     the font gate skipped once image tracks exist   killed
                the font gate replacing the image tracks        killed
                the tracks in gate order, not file order        killed
                the review's text losing the image explanation  killed

Labelling image tracks "styled", or styled tracks "image", was already
killed by the tests that check which gate a review names, because the
review's summary is worked out from those labels.

Three for the gate needing extraction on, and the reason it gives, each
run against the full 2300-test suite before its test existed (one test
that needed a font review with extraction off was reworked, and
deselected), and all three survived:

  the gate      asking with extraction off                      killed
  the reason    the old wording, about a conversion that may
                not happen                                      killed
                "them" for a single track                       killed

Six for each review naming its setting, each run against the full
3431-test suite before its test existed, and all six survived. Two
swapped labels were first written in a form the label check in
test_setting_refs cannot read, which it then failed for that reason
alone; they were re-run as plain swaps:

  the name      the image review not naming its setting          killed
                the font review not naming its setting           killed
                the image setting's name not marked              killed
                the font setting's name not marked               killed
                the image review naming the font setting         killed
                the font review naming the image setting         killed

A name that is not a settings label at all was already killed by that
label check, and is not counted here.

Run from the project root:
    pytest tests/test_font_attachment_review.py -v
"""
import pytest

from app.core.decision import analyze_file
from app.core.setting_refs import mark
from tests.conftest import make_file_info, make_track


def _anime_tracks():
    """
    The reported file's shape: HEVC, English and Japanese stereo AAC, and
    two ASS tracks — one signs-and-songs, one full dialogue.
    """
    return [
        make_track(0, "video", codec="hevc", language="und"),
        make_track(1, "audio", codec="aac", language="eng", is_default=True),
        make_track(2, "audio", codec="aac", language="jpn"),
        make_track(3, "subtitle", codec="ass", language="eng",
                   is_default=True, title="Signs and Songs [Saiki]"),
        make_track(4, "subtitle", codec="ass", language="eng",
                   title="Full Subtitles [Saiki]"),
    ]


def _mkv(fonts=17):
    return make_file_info(
        path="/media/tv/Saiki K/Season 1/Saiki K. - S01E08.mkv",
        container="mkv", video_codec="hevc", font_attachments=fonts,
    )


def _actions(decision, action_type):
    return [a for a in decision.actions if a.action_type == action_type]


# ── always_ask, the default ───────────────────────────────────────────────────

def test_a_file_with_fonts_and_styled_subtitles_goes_to_review(settings):
    """
    Closes: the font count ignored, and should_process left true.

    The default is to ask, because the answer is a judgement about the
    content rather than something the pipeline can infer — a dialogue-only
    ASS track flattens to SRT perfectly well, and a signs track does not.
    """
    decision = analyze_file(_mkv(), _anime_tracks(), settings)

    assert decision.is_manual_review is True
    assert decision.should_process is False
    assert _actions(decision, "flag_manual_review")


def test_the_review_reason_names_the_font_count_and_the_tracks(settings):
    """
    Closes: the reason not naming the count, and the flagged payload
    omitting the tracks.

    17 fonts and two named tracks is the difference between a prompt
    someone can answer and one they dismiss. The titles are the whole
    signal here: "Signs and Songs" is the track that must not be
    flattened, and it says so itself.
    """
    decision = analyze_file(_mkv(fonts=17), _anime_tracks(), settings)

    assert "17 embedded fonts" in decision.reason
    assert "Signs and Songs [Saiki]" in decision.reason
    assert [f["stream_index"] for f in decision.flagged_subtitles] == [3, 4]


@pytest.mark.parametrize("why", ["prefer_mp4_off", "dts_audio"])
def test_a_file_that_cannot_convert_is_still_asked_and_told_why(settings, why):
    """
    With Prefer MP4 off, or audio MP4 cannot hold, the file stays MKV
    whatever the answer, but extraction still flattens the ASS to SRT and
    takes it out of the file, leaving the fonts with nothing to use them.
    So the question stands; what was wrong was its reason. It said
    converting to MP4 loses the fonts and offered to keep the file as MKV,
    about a conversion that cannot happen. The loss is extraction's in
    every case, and that is what the reason says now.
    """
    tracks = _anime_tracks()
    if why == "prefer_mp4_off":
        settings["prefer_mp4_container"] = False
    else:
        tracks[1] = make_track(1, "audio", codec="dts", language="eng",
                               is_default=True, channels=6)

    decision = analyze_file(_mkv(), tracks, settings)

    assert decision.is_manual_review is True
    assert "Extracting them to SRT flattens the styling" in decision.reason
    assert "keep them embedded, which keeps the file as MKV" in decision.reason
    assert "convert it anyway" not in decision.reason


def test_the_reason_says_it_for_one_styled_track(settings):
    tracks = _anime_tracks()[:4]

    decision = analyze_file(_mkv(), tracks, settings)

    assert "Extracting it to SRT" in decision.reason
    assert "keep it embedded" in decision.reason


def test_the_default_is_to_ask_when_the_setting_is_absent(settings):
    """
    Closes: the default resolving to always_keep or always_remove.

    An install that has never seen this setting must not silently convert
    files it cannot convert losslessly, nor silently stop converting
    anything with a stray font in it.
    """
    settings.pop("font_attachment_handling", None)

    decision = analyze_file(_mkv(), _anime_tracks(), settings)

    assert decision.is_manual_review is True


# ── always_keep ───────────────────────────────────────────────────────────────

def test_always_keep_leaves_the_styled_tracks_embedded(settings):
    """
    Closes: always_keep not injecting the overrides, and the styled track
    extracted anyway.

    Extraction is what destroys the styling — an ASS track written out as
    SRT keeps the words and loses every position, colour and font
    reference. Keeping means keeping it in the mux, not converting it to a
    sidecar.
    """
    settings["font_attachment_handling"] = "always_keep"

    decision = analyze_file(_mkv(), _anime_tracks(), settings)

    assert decision.is_manual_review is False
    copied = {a.stream_index for a in _actions(decision, "copy_track")
              if a.track_type == "subtitle"}
    assert copied == {3, 4}
    assert _actions(decision, "extract_subtitle") == []


def test_always_keep_keeps_the_file_as_mkv(settings):
    """
    Closes: the container converted under always_keep.

    This is what actually saves the fonts — MP4 has no attachment stream,
    so any conversion loses them however the subtitles are handled. It
    follows from the kept ASS tracks rather than from a rule of its own:
    any kept subtitle blocks the conversion, ASS among them.
    """
    settings["font_attachment_handling"] = "always_keep"

    decision = analyze_file(_mkv(), _anime_tracks(), settings)

    assert decision.target_container == "mkv"
    assert _actions(decision, "change_container") == []


def test_always_keep_still_removes_unwanted_audio(settings):
    """
    Closes: the audio rules suppressed along with the container change.

    The requirement is a file that can still show its styled subtitles,
    not a file left entirely alone. The Japanese track still goes, and if
    it did not, always_keep would quietly become "ignore this file" for
    everyone whose anime is dual-audio.
    """
    settings["font_attachment_handling"] = "always_keep"

    decision = analyze_file(_mkv(), _anime_tracks(), settings)

    dropped = {a.stream_index for a in _actions(decision, "drop_track")
               if a.track_type == "audio"}
    assert dropped == {2}, "the Japanese track survived, or English went too"
    assert decision.should_process is True


# ── always_remove ─────────────────────────────────────────────────────────────

def test_always_remove_converts_exactly_as_before(settings):
    """
    Closes: always_keep and always_remove swapped, and always_remove
    taking the review branch.

    This is the behaviour every existing install has today, and someone
    who sets it has said they would rather have MP4 everywhere than keep
    the typesetting. Silently declining to convert would be as wrong as
    silently converting.
    """
    settings["font_attachment_handling"] = "always_remove"

    decision = analyze_file(_mkv(), _anime_tracks(), settings)

    assert decision.is_manual_review is False
    assert decision.target_container == "mp4"
    assert _actions(decision, "change_container")
    assert len(_actions(decision, "extract_subtitle")) == 2


# ── When the question does not arise ──────────────────────────────────────────

def test_a_file_whose_fonts_serve_nothing_is_not_flagged(settings):
    """
    Closes: the gate firing with no styled tracks present, and firing on
    any subtitle codec rather than the styled ones.

    SRT cannot reference a font, so fonts alongside only SRT subtitles
    serve nothing and there is no decision to make. Asking anyway trains
    people to click through the prompt.
    """
    tracks = [
        make_track(0, "video", codec="hevc"),
        make_track(1, "audio", codec="aac", language="eng", is_default=True),
        make_track(2, "subtitle", codec="subrip", language="eng"),
    ]

    decision = analyze_file(_mkv(), tracks, settings)

    assert decision.is_manual_review is False


@pytest.mark.parametrize("prefer_mp4", [True, False])
def test_no_question_with_extraction_off(settings, prefer_mp4):
    """
    With extraction off a kept ASS track stays embedded, which keeps the
    file MKV, and a Matroska output copies every attachment, so the styling
    and the fonts both survive. The gate used to ask here anyway, though
    Always Keep and Always Remove both leave such a file as it is, and a
    styled track with no fonts is never asked about. The image gate has
    always needed extraction on, for the same reason.

    Asking about this survived the whole suite.
    """
    settings["extract_text_subtitles_to_srt"] = False
    settings["prefer_mp4_container"] = prefer_mp4

    decision = analyze_file(_mkv(), _anime_tracks(), settings)

    assert decision.is_manual_review is False
    assert _actions(decision, "extract_subtitle") == []
    assert decision.target_container in (None, "mkv")


def test_a_file_with_no_fonts_is_untouched_by_this(settings):
    """The overwhelming majority of files. Nothing here may apply to them."""
    decision = analyze_file(_mkv(fonts=0), _anime_tracks(), settings)

    assert decision.is_manual_review is False
    assert decision.target_container == "mp4"


def test_a_track_already_resolved_in_review_is_not_asked_about_again(settings):
    """
    Closes: already-resolved tracks re-entering the gate.

    Answering a review writes the choice into MediaFile.subtitle_overrides,
    and the next evaluation must honour it rather than ask the same
    question. Without the exclusion the file cannot leave review at all:
    every pass re-flags it.
    """
    decision = analyze_file(
        _mkv(), _anime_tracks(), settings,
        subtitle_overrides={3: "keep", 4: "remove"},
    )

    assert decision.is_manual_review is False


def test_one_resolved_track_still_leaves_the_other_to_ask_about(settings):
    """
    A partial resolution is still unresolved. Treating "some tracks
    answered" as "done" would convert the file with the unanswered track
    flattened, which is the outcome the review exists to prevent.
    """
    decision = analyze_file(
        _mkv(), _anime_tracks(), settings, subtitle_overrides={3: "keep"},
    )

    assert decision.is_manual_review is True
    assert [f["stream_index"] for f in decision.flagged_subtitles] == [4]


# ── An explicit Extract answer ────────────────────────────────────────────────
#
# Keep and Remove cannot express what always_remove does. The policy injects
# no answer for the styled tracks, so they fall through to SRT extraction; a
# Remove answer drops them with no SRT at all. "extract" is the answer that
# matches the policy, and like the other two it outranks the rules that would
# otherwise decide the track.

def _layout(decision):
    return [(a.action_type, a.stream_index) for a in decision.actions]


def test_an_extract_answer_does_what_always_remove_does(settings):
    """
    The same plan as the policy, action for action, so a review answered
    Extract and a library set to always_remove end up with the same files.
    The description is the one difference, and it is deliberate: like the
    other two answers, it says the choice came from a review.
    """
    answered = analyze_file(
        _mkv(), _anime_tracks(), settings,
        subtitle_overrides={3: "extract", 4: "extract"},
    )
    policy = analyze_file(
        _mkv(), _anime_tracks(),
        settings | {"font_attachment_handling": "always_remove"},
    )

    assert answered.is_manual_review is False
    assert _layout(answered) == _layout(policy)
    extracted = _actions(answered, "extract_subtitle")
    assert [a.stream_index for a in extracted] == [3, 4]
    assert all(a.description.endswith("extracted via manual review")
               for a in extracted)


def test_an_extract_answer_holds_with_extraction_switched_off(settings):
    """
    Extract is a per-track exception to extract_text_subtitles_to_srt, as
    Keep is to the keep list. Without the exception the answer fell through
    to the default rules: the tracks stayed embedded and held the file as
    MKV, which is what Keep does.

    The font gate fired with extraction off when this was written, so a
    review could be answered Extract there. It no longer asks with
    extraction off, since nothing is at risk; an Extract answer stored
    before still does what it says, and this pins that.
    """
    settings["extract_text_subtitles_to_srt"] = False

    decision = analyze_file(
        _mkv(), _anime_tracks(), settings,
        subtitle_overrides={3: "extract", 4: "extract"},
    )

    assert [a.stream_index for a in _actions(decision, "extract_subtitle")] == [3, 4]
    assert decision.target_container == "mp4"


def test_an_extract_answer_outranks_the_keep_list(settings):
    """
    The gates only ask about tracks the keep list keeps, so a fresh answer
    never meets this. A stored one does, once the keep list changes after it
    was given, and it is still the user's last word on that track — which is
    why Keep and Remove already take precedence over the language rules.
    """
    settings["keep_subtitle_languages"] = ["jpn"]

    decision = analyze_file(
        _mkv(), _anime_tracks(), settings,
        subtitle_overrides={3: "extract", 4: "extract"},
    )

    assert [a.stream_index for a in _actions(decision, "extract_subtitle")] == [3, 4]
    assert not [a for a in _actions(decision, "drop_track")
                if a.stream_index in (3, 4)]


# ── One review for both subtitle gates ────────────────────────────────────────
#
# A file with a kept bitmap track and kept styled tracks used to be asked
# about the bitmap first and the styling on the evaluation after. That hid
# how the answers interact: a kept styled track holds the file as MKV, so
# removing the bitmap track then changes nothing about the container.

def _mixed_tracks():
    """A styled track BEFORE the bitmap one, so file order and gate order differ."""
    return [
        make_track(0, "video", codec="hevc", language="und"),
        make_track(1, "audio", codec="aac", language="eng", is_default=True),
        make_track(2, "subtitle", codec="ass", language="eng",
                   title="Signs and Songs [Saiki]"),
        make_track(3, "subtitle", codec="hdmv_pgs_subtitle", language="eng"),
    ]


def test_image_and_styled_subtitles_are_asked_about_on_one_review(settings):
    """
    Both kinds at once, each track naming its own problem, in the order the
    file holds them. The image gate runs first, so a list kept in gate order
    would put stream 3 ahead of stream 2.
    """
    decision = analyze_file(_mkv(), _mixed_tracks(), settings)

    assert decision.is_manual_review is True
    assert [(f["stream_index"], f["reason"])
            for f in decision.flagged_subtitles] == [(2, "styled"), (3, "image")]


def test_one_review_for_both_explains_both(settings):
    """
    The review's text is both gates' explanations. Losing one leaves a track
    on the card that nothing on it accounts for.
    """
    decision = analyze_file(_mkv(), _mixed_tracks(), settings)

    assert "image-based subtitle track" in decision.reason
    assert "17 embedded fonts" in decision.reason


# ── The review names the setting that asked ───────────────────────────────────
#
# Both gates ask only because their setting is on Always ask (the settings page
# and a settings import refuse any other value than the three options), and
# someone reading the message on the queue had to guess which setting that
# was. The name goes through mark(), so the page shows it as a setting chip
# like the other names in reasons. The exact string is pinned: a plain name
# would show as text, and the other gate's name would send the reader to the
# wrong setting, and both would pass a check for the words alone.

_IMAGE_ASKS = mark("Image-Based Subtitle Handling") + " is set to Always ask."
_FONTS_ASK = mark("Embedded Font Handling") + " is set to Always ask."


def test_an_image_review_names_its_setting(settings):
    tracks = [
        make_track(0, "video", codec="hevc", language="und"),
        make_track(1, "audio", codec="aac", language="eng", is_default=True),
        make_track(2, "subtitle", codec="hdmv_pgs_subtitle", language="eng"),
    ]
    decision = analyze_file(_mkv(fonts=0), tracks, settings)

    assert decision.is_manual_review is True
    assert decision.reason.endswith("keep or remove it. " + _IMAGE_ASKS)
    assert "Embedded Font Handling" not in decision.reason


def test_a_font_review_names_its_setting(settings):
    decision = analyze_file(_mkv(), _anime_tracks(), settings)

    assert decision.is_manual_review is True
    assert decision.reason.endswith("anyway. " + _FONTS_ASK)
    assert "Image-Based Subtitle Handling" not in decision.reason


def test_a_review_for_both_names_each_setting_after_its_own_message(settings):
    decision = analyze_file(_mkv(), _mixed_tracks(), settings)

    image_part, font_part = decision.reason.split(_IMAGE_ASKS)
    assert "image-based subtitle track" in image_part
    assert font_part.startswith(" Carries 17 embedded fonts")
    assert font_part.endswith(_FONTS_ASK)


# ── Only the tracks the file keeps ────────────────────────────────────────────
#
# The gate once collected every styled track in the file, including languages
# the keep list was about to delete. The reported file carried sixteen ASS
# tracks in thirteen languages with a keep list of English: the review asked
# about all sixteen, and Always Keep kept all sixteen, because its synthetic
# "keep" outranks the language rule. It now asks only about tracks that
# _sub_is_kept keeps, which is the image gate's rule.

def _multilingual_tracks():
    """
    The shape of the SPY x FAMILY report: a forced English signs track, a
    full English track, and styled tracks in languages the keep list drops.
    """
    return [
        make_track(0, "video", codec="h264", language="und"),
        make_track(1, "audio", codec="aac", language="eng", is_default=True),
        make_track(3, "subtitle", codec="ass", language="eng", is_forced=True,
                   title="Forced"),
        make_track(4, "subtitle", codec="ass", language="eng"),
        make_track(6, "subtitle", codec="ass", language="ara",
                   title="Saudi Arabia"),
        make_track(7, "subtitle", codec="ass", language="ger"),
    ]


def test_only_styled_tracks_the_file_keeps_are_asked_about(settings):
    """
    Closes: the gate ignoring the keep rule.

    The Arabic and German tracks are deleted whatever the answer, so a
    question about them has no consequence. In the reported file fourteen
    of them buried the two that mattered.
    """
    decision = analyze_file(_mkv(), _multilingual_tracks(), settings)

    assert decision.is_manual_review is True
    assert [f["stream_index"] for f in decision.flagged_subtitles] == [3, 4]


def test_always_keep_keeps_only_the_kept_languages(settings):
    """
    Closes: Always Keep overriding the keep list.

    Handed every styled track, its synthetic "keep" kept every language. The
    English tracks stay embedded and hold the file in MKV; the others go,
    as they would in a file with no fonts.
    """
    settings["font_attachment_handling"] = "always_keep"

    decision = analyze_file(_mkv(), _multilingual_tracks(), settings)

    assert {3, 4} <= {a.stream_index for a in _actions(decision, "copy_track")}
    assert {6, 7} <= {a.stream_index for a in _actions(decision, "drop_track")}
    assert decision.target_container == "mkv"


def test_no_review_when_every_styled_track_is_being_dropped(settings):
    """
    The consequence of asking only about kept tracks, agreed rather than
    incidental. English survives here only as SRT, and the one styled track
    is in a dropped language. The fonts serve nothing that stays, so the
    file converts as any other would.
    """
    tracks = [
        make_track(0, "video", codec="h264", language="und"),
        make_track(1, "audio", codec="aac", language="eng", is_default=True),
        make_track(2, "subtitle", codec="subrip", language="eng"),
        make_track(3, "subtitle", codec="ass", language="ara"),
    ]

    decision = analyze_file(_mkv(), tracks, settings)

    assert decision.is_manual_review is False
    assert decision.target_container == "mp4"
    assert 3 in {a.stream_index for a in _actions(decision, "drop_track")}


def test_a_forced_styled_track_in_another_language_is_still_asked_about(settings):
    """
    Closes: a bare language check standing in for the shared rule.

    keep_forced_subtitles keeps a forced track whatever its language, so a
    forced Spanish signs track survives the language filter and its styling
    is at stake. A check against the keep list alone would leave out the
    one styled track this file keeps.
    """
    tracks = [
        make_track(0, "video", codec="h264", language="und"),
        make_track(1, "audio", codec="aac", language="eng", is_default=True),
        make_track(2, "subtitle", codec="ass", language="spa", is_forced=True),
        make_track(3, "subtitle", codec="ass", language="ger"),
    ]

    decision = analyze_file(_mkv(), tracks, settings)

    assert [f["stream_index"] for f in decision.flagged_subtitles] == [2]


@pytest.mark.parametrize("answers, container", [
    ({3: "keep", 4: "remove"}, "mkv"),
    ({3: "remove", 4: "remove"}, "mp4"),
], ids=["keeping-a-styled-track-stays-mkv", "removing-them-all-converts"])
def test_the_review_answers_decide_the_container(settings, answers, container):
    """
    Keeping any styled track in the review holds the file in MKV, and
    removing them all lets it convert. The dropped languages play no part
    in either, since they are never in the question.

    Nothing pinned this before: the tests above pin that an answered track
    is not asked about again, not what the answer then does to the file.
    """
    decision = analyze_file(_mkv(), _multilingual_tracks(), settings,
                            subtitle_overrides=answers)

    assert decision.is_manual_review is False
    assert decision.target_container == container
    assert {6, 7} <= {a.stream_index for a in _actions(decision, "drop_track")}
