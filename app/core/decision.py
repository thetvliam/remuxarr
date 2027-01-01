"""
Decision Engine
===============
Given a file's format info, its tracks, and the current user settings, produces
a ProcessingDecision that lists every action that needs to happen (or explains
why the file should be skipped / sent to manual review).

Nothing in this module touches disk or the database — it is pure logic.
"""
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace as dc_replace
from pathlib import Path
from typing import Literal

from app.core.langcodes import canonical, regional, srt_name_code
from app.core.sidecar_names import numbered_form
from app.core.probe import (
    _FORCED_RE, _SDH_RE, _DUB_RE, ENCRYPTED, UNTIMED_IN_AVI, UNTIMED_IN_WMV,
)
from app.core.setting_refs import mark

logger = logging.getLogger(__name__)

# ── MP4 compatibility tables ───────────────────────────────────────────────────
# Video codecs that can live inside an MP4/M4V container without transcoding.
# "avc"/"h265" are harmless slack, not live aliases — ffprobe's own
# codec_name is consistently "h264"/"hevc" across every real probe output
# seen throughout this project (confirmed directly, repeatedly); these two
# can never actually match. Kept rather than removed since a stray, unused
# alias here is genuinely harmless — worth a comment rather than the
# risk of deleting.
MP4_COMPATIBLE_VIDEO = frozenset({
    "h264", "avc", "hevc", "h265", "mpeg4", "mpeg2video", "mjpeg",
})
# Audio codecs compatible with MP4. Note: DTS, TrueHD, FLAC are NOT included.
MP4_COMPATIBLE_AUDIO = frozenset({
    "aac", "ac3", "eac3", "mp3", "alac", "opus",
})
# Subtitle codecs that carry styling, positioning and font references. The
# only ones an embedded font can serve: SRT and friends cannot reference a
# font, so a file whose fonts serve nothing needs no decision about them.
STYLED_SUBS = frozenset({"ass", "ssa"})

# Image-based (bitmap) subtitle codecs. These can never be converted to a
# text-based external SubRip (.srt) file — there's no text to extract.
IMAGE_BASED_SUBS = frozenset({
    "hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub",
    "dvb_subtitle", "vobsub",
})

# Text-based subtitle codecs that FFmpeg can losslessly convert to an
# external SubRip (.srt) file via the "srt" subtitle encoder. mov_text
# (MP4), ASS/SSA, and SubRip itself all qualify.
SRT_CONVERTIBLE_SUBS = frozenset({
    "subrip", "srt", "mov_text", "ass", "ssa",
})


# No type re-encodes a track: the pipeline copies what it keeps. A job run
# by an older version can still show a "transcode_track" action in History,
# from the AAC 5.1 to AC3 setting the pipeline once had, which is why the
# frontend keeps a badge for it.
ActionType = Literal[
    "copy_track", "drop_track",
    "change_container", "flag_manual_review", "extract_subtitle",
    "add_faststart",
]


# ── Data classes ───────────────────────────────────────────────────────────────

@dataclass
class Action:
    action_type:  ActionType
    description:  str
    # audio | subtitle | video, or cover for a cover image (probe.cover_art),
    # which is in the track list only when it is stored as a video track.
    track_type:   str | None = None
    stream_index: int | None = None
    order:        int = 0
    # Extra fields for extract_subtitle actions
    external_path: str | None = None
    language:      str | None = None
    is_forced:     bool = False
    # Carried alongside is_forced rather than recovered from external_path.
    # The relabel pass used to test for ".sdh."/".dub." in the path it had
    # just built, and that path opens with the MEDIA file's stem — so a
    # release named Show.dub.S01E01.mkv handed every one of its subtitles a
    # .dub tag that no track ever had, and Plex read it.
    is_sdh:        bool = False
    is_dub:        bool = False
    # Set by the language fix pass when an und track should be re-tagged.
    # The value is the ISO 639-2/B code to write (e.g. "eng").
    # ffmpeg.py reads this to emit -metadata:s:a:N / :s:s:N flags.
    target_language: str | None = None


# Why a file with an encrypted track is left alone, here and by AC3 Forge.
ENCRYPTED_FILE = ("This file is encrypted, in whole or in part, and writing it again would lose "
                  "what it takes to decrypt it")


@dataclass
class ProcessingDecision:
    should_process:   bool
    reason:           str
    actions:          list[Action] = field(default_factory=list)
    is_manual_review: bool = False
    target_container: str | None = None   # None = keep current
    # The container the file is in now, as the scan probed it. Set only on
    # a decision to process, for the command builder: an AVI source needs
    # its presentation times generated (ffmpeg.build_ffmpeg_command).
    source_container: str | None = None
    # NOTE: there is deliberately no output_extension field — the output
    # path is derived in ffmpeg.determine_output_path from target_container
    # plus the presence of a change_container action. An earlier version
    # carried a separate, derivable output_extension here, and the two
    # diverging is exactly what caused real silent file renames
    # (.m2ts → .ts, .m4v/.mov → .mp4) on incidental processing — see
    # determine_output_path's docstring.
    # Populated only for is_manual_review=True decisions raised by the
    # subtitle gates: kept image-based tracks, and kept styled tracks in a
    # file with embedded fonts. Entries are in stream order, each:
    #   {stream_index, language, codec, is_forced, title, reason}
    # reason is the problem with that track: "image" or "styled" here, and
    # "encoding" on the reviews worker._flag_subtitle_encoding_review raises
    # after a failed extraction. The UI renders one choice per entry.
    flagged_subtitles: list[dict] | None = None
    # WHICH gate raised the review, for the caller to persist on the queue
    # item. Recorded rather than inferred: two endpoints used to work this
    # out from flagged_subtitles being non-empty, which only held while the
    # image-subtitle gate was the only trigger that set it. When both
    # subtitle gates flag tracks this is a summary, "image_subtitles" — see
    # where the gates hold the file.
    review_reason: str | None = None
    # Set when the file's surviving (kept) audio track needs a human to look
    # at its language tag: a DEFINED but non-preferred language — e.g.
    # "dut" on an English show, gated on has_preferred_audio. Undefined
    # tags used to land here too, one track per file; they are in
    # undefined_audio_flags now, every track on its own.
    # Shape: {"stream_index": int, "language": str}. None means no track
    # with a defined language needs review. The scanner reads this to
    # upsert/clear an AudioLanguageFlag row — informational only, never
    # blocks should_process the way is_manual_review does. stream_index is
    # included (not just the language) because the Audio Language Review
    # "apply" action needs to know exactly which track to target when
    # writing the corrected language — the language alone isn't enough to
    # reliably identify the track again later.
    audio_language_mismatch: dict | None = None

    # True when something other than the file's kept subtitles stops it
    # being an MP4: a video or audio codec MP4 cannot hold, or
    # prefer_mp4_container being off. Informational, for the Review page's
    # outcome line — see where the container is decided.
    mp4_blocked_beyond_subtitles: bool = False

    # The file's own tags a conversion to MP4 drops because the user chose
    # that (mp4_lost_tag_handling "drop_tags"), by the names
    # probe.lost_file_tags gives them. The job's staging check lets exactly
    # these go (worker._lost_tags_error) and refuses any other loss.
    dropped_tags: list[str] = field(default_factory=list)

    # The languages the user keeps, Keep Audio Languages then Keep Subtitle
    # Languages, each once, in ISO 639-2/B: which name a job gives a chapter
    # named in several languages (mkvtoolnix.chapter_titles).
    preferred_languages: tuple[str, ...] = ()

    # Undefined-language audio tracks for Audio Language Review, one entry
    # per track, in stream order: {"stream_index": int, "origin": str}. The
    # origin is always "undefined": a track Always Fix did not tag, or any
    # under Always Ask. It becomes AudioLanguageFlag.origin, which decides
    # the switch Confirm correct writes (und_audio_threshold_acknowledged,
    # not the language-mismatch one). Informational only, like the field
    # above.
    undefined_audio_flags: list[dict] = field(default_factory=list)

    # Subtitle-track counterpart to audio_language_mismatch above. Unlike
    # that field though, this one is ONLY ever populated by an undefined
    # ("und") tag that fix_undefined_language left for a human decision
    # (every untagged subtitle under "always_ask", and under "always_fix"
    # every one in a file with more than one: und_flagged_subtitle in the
    # language fix pass) — there's no "defined but wrong subtitle
    # language" detection built (wasn't asked for, and subtitle tracks
    # don't have the same safety-net-survivor scenario audio does that
    # motivated that case for audio in the first place).
    # A LIST, unlike its audio counterpart above, because every undefined
    # subtitle can be extracted to its own .srt and each one carries the
    # language in its filename. Reporting a single representative track
    # meant a file with three of them offered one for review and left the
    # other two named "und" with no way to correct them — audio has no
    # equivalent problem, because its tracks stay in the file.
    subtitle_language_mismatches: list[dict] = field(default_factory=list)

    # True specifically when the SOURCE file was already MP4 and already
    # faststart-optimised (i.e. has_faststart was True when this decision
    # was computed) — False whenever that isn't the case, including when
    # it isn't known or doesn't apply (non-MP4 source, probe failed,
    # etc), since "unknown" and "genuinely false" both correctly mean the
    # same thing here: don't force the flag. Exists so
    # build_ffmpeg_command can preserve an already-faststart source's optimisation on ANY
    # remux, not just ones that specifically needed to add faststart or
    # convert containers. Confirmed directly: a plain FFmpeg remux that
    # doesn't explicitly include -movflags +faststart silently rebuilds
    # the container with the moov atom at the end regardless of where it
    # was in the source — even for a pure, lossless stream-copy with no
    # video or audio re-encoding involved. Without this, any unrelated
    # remux (a language correction, a track drop, anything) on an
    # already-optimised MP4 would quietly undo that optimisation as a
    # side effect, only for a later scan to "discover" faststart is
    # missing again and re-add it — not a decision-logic bug, a real,
    # silent regression in the file itself.
    source_already_faststart: bool = False

    # Whether the add_faststart_to_mp4 setting is enabled. Carried on the
    # decision so build_ffmpeg_command can honour it without needing a
    # settings lookup of its own — it takes only (input, output, decision,
    # tracks), and resolving policy here keeps all settings reads in one
    # place.
    #
    # Distinct from source_already_faststart directly above, deliberately:
    # that field is a FACT about the source file, this one is POLICY. Turning
    # the setting off must suppress the flag on every path, including ones
    # that are not "adding" faststart at all — preserving an already-optimised
    # source, and web-optimising a brand-new MP4 from a container conversion.
    # Both of those used to fire regardless of the setting, so switching it
    # off still produced +faststart on most MP4 outputs.
    #
    # Note the consequence, which is intended but worth knowing: with this
    # False, a remux of an already-faststart MP4 no longer re-applies the
    # flag, and FFmpeg silently rebuilds the container with the moov atom at
    # the end. An already-optimised file therefore LOSES its optimisation the
    # next time anything remuxes it. That is what "never apply it" means for
    # a tool that rewrites whole containers; nothing here re-adds it, and
    # needs_faststart is gated on the same setting so no rescan loop results.
    faststart_enabled: bool = True


# ── Main function ──────────────────────────────────────────────────────────────

# The undefined-language mode is per track type, and the two types do NOT
# share a storage key. Audio reads fix_undefined_language_audio;
# subtitles read plain fix_undefined_language.
#
# That asymmetry is deliberate and is the whole reason the split is safe to
# ship. The setting used to cover both types at once, so every existing
# install has exactly one stored value. Whichever type inherits a fresh
# default loses that value on upgrade — and the two types do not lose the
# same thing:
#
#   always_fix → always_leave on AUDIO     copy_track, minus a language tag
#   always_fix → always_leave on SUBTITLE  drop_track — the track is gone
#
# (Verified against analyze_file at the time, not inferred: an und subtitle
# under always_leave was judged on its unresolved "und" tag, matched no
# entry in keep_subtitle_languages, and was dropped unless the since-retired
# keep_undefined_subtitles was on or it was forced. This is the same ordering bug _resolve_undefined_subtitle_language
# exists to prevent, arriving by a different route.)
#
# So the subtitle side keeps the old key and every upgrading install keeps
# its subtitles. Audio takes the new key and the fresh default, where the
# cost of being wrong is a metadata tag that a reprocess puts back. Renaming
# the subtitle key to match the audio one would read better and would mean a
# silent one-way deletion of subtitle tracks on upgrade, with revert_enabled
# defaulting off and no undo.
#
# That was when an undefined subtitle under always_leave was dropped. It is
# now kept (_sub_is_kept) unless Remove Undefined Subtitles removes it, which
# it does whatever the mode, so the table's second row reads "copy, no
# tag" as the first does, and a reset would cost a setting rather than
# tracks. The keys stay as they are: renaming one still resets every
# install's chosen mode for that type.
_UND_MODE_KEYS = {
    "audio":    "fix_undefined_language_audio",
    "subtitle": "fix_undefined_language",
}


def _primary_language(settings: dict) -> str:
    """Primary Language (undefined_language_value), as langcodes.canonical."""
    return canonical((settings.get("undefined_language_value") or "").strip()) or "eng"


def _resolve_und_mode(settings: dict, track_type: str) -> str:
    """
    The undefined-language mode for one track type: always_fix, always_ask
    or always_leave.

    The subtitle setting took true or false before it had three values, and
    this used to map them. None reaches it now: a stored true or false is
    converted at every start (session._convert_old_undefined_language_flag),
    the settings routes refuse one, and get_app_settings, where every
    caller in app/ takes its settings from, reads a value of the wrong kind
    as the default.
    """
    return settings.get(_UND_MODE_KEYS[track_type], "always_leave")


def _lone_undefined_track(
    type_tracks: list[dict],
    answered: set[int],
    excluded: frozenset[int] = frozenset(),
) -> int | None:
    """
    The stream of the one untagged track of a type, when the file has only
    that one to ask about; None otherwise. Pure.

    A track answered in Language Review (`answered`, by stream) counts as
    tagged with its answer, not as untagged: the keep rules judge it by its
    answer, so a job can drop it. Counted as untagged, it held a second
    untagged track back from being the lone one until the job had dropped
    it, and the next scan then tagged that track: two jobs for one
    decision. In the case that showed it, a main audio track answered as a
    language outside the keep list was dropped and the commentary beside it
    kept, then tagged Primary Language. Counted as tagged, the first
    decision already sees what the second would. The cost, under Always
    Fix: answer one of a file's two untagged tracks, and the other is
    tagged Primary Language at once rather than left to be asked about.
    Answering both together avoids it. `excluded` leaves out a track that
    is a copy of another (the AC3 Forge track), which says nothing new about
    the file.

    Tracks never leave this count because a job dropped them: an untagged
    track is kept (audio by the audio keep rule, subtitles by _sub_is_kept)
    unless Remove Undefined Audio or Subtitles removes it, and those are
    left out of type_tracks (_undefined_to_remove). The rules this replaces
    counted tagged tracks as well, and a job dropping those changed the
    answer on the next re-check.
    """
    counted = {t["stream_index"] for t in type_tracks
               if (t.get("language") or "und") == "und"
               and t["stream_index"] not in answered} - excluded
    if len(counted) != 1:
        return None
    (only,) = counted
    return only


def _resolve_undefined_subtitle_language(
    sub_tracks: list[dict], settings: dict, answered: set[int],
) -> dict[int, str]:
    """
    Map the undefined subtitle stream Always Fix will tag to Primary
    Language, or {} when none will be. The fix pass tags exactly what this
    maps, so the two cannot disagree.

    Always Fix tags an untagged subtitle only when it is the file's one
    untagged subtitle (_lone_undefined_track); any other untagged subtitle
    is sent to Subtitle Language Review by the fix pass. always_leave and
    always_ask resolve nothing: one has asked for the tag to be left, the
    other to be asked.

    It runs before keep/drop, so that a track taken as Primary Language is
    judged by Keep Subtitle Languages as that language. A track answered in
    Subtitle Language Review counts as tagged with its answer: see
    _lone_undefined_track.
    """
    # Subtitle mode, not the audio one — this pre-pass decides which
    # subtitles survive the keep/drop filter, so reading the wrong type
    # here would let an audio setting delete subtitle tracks.
    if _resolve_und_mode(settings, "subtitle") != "always_fix":
        return {}
    lone = _lone_undefined_track(sub_tracks, answered)
    return {} if lone is None else {lone: _primary_language(settings)}


def _resolve_undefined_audio_language(
    audio_tracks: list[dict],
    settings: dict,
    answered: set[int],
    original_language: str | None,
    forge_copy_si: int | None,
) -> dict[int, str]:
    """
    Map the undefined audio streams Always Fix will tag to Primary
    Language, or {} when none will be. The audio half of
    _resolve_undefined_subtitle_language, and run before keep/drop for the
    same reason: a track taken as Primary Language is judged by Keep Audio
    Languages as that language.

    Judged as untagged instead, it was always kept, the job tagged it, and
    the next scan dropped it when Primary Language was not in the keep
    list: two jobs for one decision. Worse, an untagged track that
    survived that way stopped the last-resort fallback from firing, so a
    file whose tagged tracks were all outside the keep list kept only the
    untagged one (a commentary, in the case that showed it) and lost its
    main audio.

    Always Fix tags the file's one untagged audio track
    (_lone_undefined_track, leaving out the AC3 Forge copy), provided the
    film is in Primary Language or its original language is unknown:
    Primary Language is the only language Remuxarr writes on its own, and
    a lone untagged track in a film made in another language is most
    likely in that one. The Forge copy, if untagged, takes the same tag:
    it is a copy of that track, which is the only other untagged audio
    track: untagged audio is kept, or all of it goes together
    (_undefined_to_remove) and none is left to map. always_leave and
    always_ask resolve nothing. The fix pass tags exactly what this maps.

    A track answered in Audio Language Review counts as tagged with its
    answer, as for subtitles: see _lone_undefined_track.
    """
    if _resolve_und_mode(settings, "audio") != "always_fix":
        return {}
    primary = _primary_language(settings)
    if original_language not in (None, primary):
        return {}
    excluded = frozenset() if forge_copy_si is None else frozenset({forge_copy_si})
    lone = _lone_undefined_track(audio_tracks, answered, excluded)
    if lone is None:
        return {}
    mapped = {lone: primary}
    if forge_copy_si is not None and any(
            t["stream_index"] == forge_copy_si and (t.get("language") or "und") == "und"
            for t in audio_tracks):
        mapped[forge_copy_si] = primary
    return mapped


# The name of a track that goes beside the main one, a commentary or an audio
# description, in a few languages. Loose on purpose: a name taken for one
# that is not only leaves an undefined track where it was.
_BESIDE_THE_MAIN = re.compile(
    r"comment|kommentar|comentari|audio.?des[ck]ri|descriptive|described", re.IGNORECASE)


def _undefined_to_remove(
    tracks: list[dict],
    when: str | None,
    told: Callable[[dict], str],
    answered: Mapping[int, str],
    languages: set[str],
    regions: tuple[str, ...],
    counts: Callable[[dict], bool],
    copy_si: int | None = None,
) -> set[int]:
    """
    The untagged tracks of one type that Remove Undefined Audio or Remove
    Undefined Subtitles removes, by stream: all of them, or none. Pure.

    `when` is the setting. "any_kept" asks for one track in a language the
    file keeps (languages and regions, as _keep_list gives them), "every_kept"
    for one in each: with English and Japanese kept, an untagged track beside
    English alone may be the Japanese. Anything else removes nothing, and so
    does a file with no such track, whose untagged one may be all it has.

    `told` gives a track's language by its tag or its Language Review answer,
    and nothing Always Fix would make of it: this comes first, as Always Fix
    would tag the lone untagged track beside an English one as English and
    keep both. An answered track is not untagged.

    `counts` says whether a track can stand for its language. A commentary
    cannot (_BESIDE_THE_MAIN), whoever asks: with the main track untagged,
    removing that would leave the commentary alone.

    `copy_si` is AC3 Forge's track. Untagged with every other track tagged,
    it is a copy of one of those, made for the user, and stays.
    """
    if when not in ("any_kept", "every_kept"):
        return set()
    untagged = {t["stream_index"] for t in tracks if told(t) == "und"}
    if not untagged - {copy_si}:
        return set()
    there = [t for t in tracks if told(t) != "und" and counts(t)
             and not _BESIDE_THE_MAIN.search(t.get("title") or "")]
    # An answer replaces the region the track had, as in the keep rules.
    found = [any(told(t) == language for t in there) for language in languages]
    found += [any(_regional_match({**t, "language_ietf": None} if t["stream_index"] in answered
                                  else t, (region,), told(t)) for t in there)
              for region in regions]
    enough = all(found) if when == "every_kept" else any(found)
    return untagged if found and enough else set()


def _undefined_removed_because(when: str | None, setting: str) -> str:
    """Why a track _undefined_to_remove named goes, for its action."""
    there = "every language" if when == "every_kept" else "a language"
    return f"undefined, and {there} you keep is there ({setting})"


def _keep_list(codes) -> tuple[set[str], tuple[str, ...]]:
    """
    A Keep Audio or Subtitle Languages setting as (its plain codes in ISO
    639-2/B, its regional entries lower-cased). A plain code matches a
    track's old code (eng, spa); a regional one (es-419, zh-Hant) matches
    its BCP 47 language (Track.language_ietf), so es-419 keeps Latin
    American Spanish and not Spain's, which spa keeps alike, and matches a
    track whose file records no BCP 47 language by its language
    (_regional_match).
    """
    plain, regions = set(), []
    for code in codes:
        if isinstance(code, str) and regional(code):
            regions.append(code.strip().lower())
        else:
            plain.add(canonical(code))
    return plain, tuple(regions)


def _regional_match(track: dict, regions: tuple[str, ...], language: str) -> bool:
    """
    Whether a track's BCP 47 language is one of the regional entries, or a
    narrower tag under one (zh-Hant-TW under zh-Hant).

    A track whose file records no BCP 47 language for it, unknown or absent
    (an MP4, which cannot; a Matroska written without them, as FFmpeg and
    older mkvmerge write one; a file mkvmerge could not read) or und,
    matches a regional entry by its language (language, as the caller
    resolves it, in ISO 639-2/B): es-419 keeps its Spanish, as the file does
    not say from where. Matching none, such a track was dropped by a list
    of regional entries alone, and a job converting a Matroska to MP4, which
    holds no region, kept two en-GB tracks the next scan dropped one of.
    """
    tag = (track.get("language_ietf") or "").lower()
    if tag and tag != "und":
        return any(tag == r or tag.startswith(r + "-") for r in regions)
    return any(canonical(r.split("-")[0]) == language for r in regions)


def _judged_by_language_if_none_match(
    tracks: list[dict], in_list: Callable[[dict], bool],
) -> list[dict]:
    """
    A file's audio tracks as Keep Audio Languages is to judge them: as they
    are when one of them is in the list (in_list), and otherwise without
    their regions, so that a regional entry matches them by its language
    (_regional_match). Pure: the tracks given are left as they are.

    mkvmerge writes plain English as en, which is not en-GB. With only en-GB
    listed nothing in such a file was in the list, and Keep Default Audio and
    the last resort chose what stayed, by flag and by order: beside a German
    dub marked default the English was dropped and the dub kept, where the
    same tracks in an MP4, which records no region, kept the English. With
    both marked default both were kept, and once that job had made an MP4 of
    the file the next scan queued it again to drop the German.

    Only when nothing is in the list, as the regions are what the user asked
    for: with eng and es-419 listed, Spain's Spanish still goes from a file
    that has English. Not for subtitles: a file may be left with none, so
    nothing has to be chosen when none is in the list, and es-419 alone
    keeps meaning not Spain's.
    """
    if any(in_list(t) for t in tracks):
        return tracks
    return [{**t, "language_ietf": None} for t in tracks]


def subtitle_language_kept(settings: dict, language: str, is_forced: bool,
                           language_ietf: str | None = None) -> bool:
    """
    Whether the settings keep a subtitle of this language: Keep Subtitle
    Languages, by its plain codes or its regional entries (language_ietf,
    the subtitle's own BCP 47 language, None for one it has none of), Keep
    Forced Subtitles for a forced one, and one still undefined ("und")
    always. `language` is ISO 639-2/B, as canonical gives it.

    One rule for both places a subtitle is judged by its language:
    analyze_file, for a track in the file, and Subtitle Language Review, for
    one extracted to a sidecar before it was answered. They used to be
    separate questions, as an answered subtitle was kept whatever the list
    said; once answers went by the list, a sidecar answered in a language
    the list does not hold had to go the way the track would have gone, and
    two copies of the rule would drift apart.
    """
    langs, regions = _keep_list(settings.get("keep_subtitle_languages", ["eng"]))
    return (
        language in langs
        or _regional_match({"language_ietf": language_ietf}, regions, language)
        or (settings.get("keep_forced_subtitles", True) and is_forced)
        # A track still undefined is kept, as an undefined audio track is
        # (Remove Undefined Subtitles comes before this: _sub_is_kept).
        # The keep list is about languages, and this track has
        # not claimed one: dropping it for not matching removed the
        # subtitle a file most often has, and under Always Ask removed it
        # before it could be asked about (Keep Undefined Subtitles was off
        # by default, and was the only way to keep it).
        or language == "und"
    )


def preferred_languages(settings: dict) -> tuple[str, ...]:
    """ProcessingDecision.preferred_languages for these settings: each
    language Keep Audio Languages then Keep Subtitle Languages names, a
    regional entry by its language, once, in order."""
    found: list[str] = []
    for code in (list(settings.get("keep_audio_languages", ["eng"]) or [])
                 + list(settings.get("keep_subtitle_languages", ["eng"]) or [])):
        if not isinstance(code, str) or not code.strip():
            continue
        language = canonical(code.strip().split("-")[0])
        if language not in found and language != "und":
            found.append(language)
    return tuple(found)

def analyze_file(
    file_info: dict,
    tracks:    list[dict],
    settings:  dict,
    subtitle_overrides: dict[int, str] | None = None,
    audio_language_overrides: dict[int, str] | None = None,
    subtitle_language_overrides: dict[int, str] | None = None,
    has_faststart: bool | None = None,
    forged_ac3_audio_index: int | None = None,
    has_untimed_bframes: bool | None = None,
    has_ordered_chapters: bool | None = None,
    unlabelled_tracks: str = "",
) -> ProcessingDecision:
    """
    Analyse a media file and return a ProcessingDecision.

    Parameters
    ----------
    file_info : dict
        Keys: path, container, video_codec
    tracks : list[dict]
        Normalised track dicts from probe.extract_tracks()
    settings : dict
        App settings from session.get_app_settings()
    subtitle_overrides : dict[int, str] | None
        Per-track answers to a subtitle manual review, keyed by
        stream_index with value "keep", "remove" or "extract". Set by the
        user via the manual-review UI and persisted on
        MediaFile.subtitle_overrides. A track with an answer skips both
        subtitle review gates and is embedded as-is ("keep"), dropped
        ("remove"), or extracted to an external SRT ("extract"), whatever
        the keep list and extract_text_subtitles_to_srt would otherwise
        decide. "extract" on a track the extraction branch cannot take is
        ignored, and the track is treated as unanswered — see the block
        just above the gates.
    audio_language_overrides : dict[int, str] | None
        Per-track language corrections from the Audio Language Review
        section, keyed by stream_index with value an ISO 639-2/B code
        (e.g. "eng"). Set by the user when a track has a DEFINED but
        wrong language — distinct from fix_undefined_language, which only
        ever touches "und" tracks. Persisted on
        MediaFile.audio_language_overrides.

        An answered track is judged by the keep rules as the answered
        language, as if the file were tagged with it: see "Language Review
        answers" below. subtitle_language_overrides, from Subtitle Language
        Review, is judged the same way.
    has_faststart : bool | None
        Result of is_faststart_mp4() for this file.  None means unknown
        (non-MP4 container, probe failed, or setting disabled).  Only
        relevant for existing MP4 files; new MP4 outputs from a container
        conversion always get +faststart from the FFmpeg command builder.
    has_untimed_bframes : bool | None
        Whether an AVI's or a WMV's video has B-frames an MP4 would show at
        the wrong times (scanner.untimed_bframes_for, read from the file like
        has_faststart): any in H.264 or HEVC, or in a WMV, and packed ones in
        an AVI's MPEG-4 Part 2. Or a Matroska's, where its film is stored as
        in an AVI. True keeps the file out of MP4, and leaves such a Matroska
        as it is; None means not read, as for any file but one of these with
        such video.
    has_ordered_chapters : bool | None
        Whether a Matroska file's chapters set the order it plays in
        (scanner.ordered_chapters_for, read from the file likewise). True
        keeps the file out of MP4; None means not read, as for any other
        container.
    unlabelled_tracks : str
        What a TS holds of a Blu-ray without saying so, in words for the user
        (scanner.unlabelled_tracks_for, read from the file likewise). A file
        with any is left as it is. "" for none, and for any other container.
    forged_ac3_audio_index : int | None
        Set when a completed (or undo-in-progress/undo-failed)
        Ac3ForgeJob exists for this file — i.e.
        Ac3ForgeJob.audio_track_count, the 0-based audio-track-relative
        index the AC3 was appended at. When set, the forge AC3 is
        left out of the undefined-track count, and so out of the flags
        it raises: it's a known, intentional duplicate of an existing
        audio track (added by the AC3 forge feature for AVR
        passthrough), not a new genuinely-ambiguous source. Without
        this, any file where forge was used on an "und"-language source
        would count two untagged tracks on every subsequent scan, and be
        asked about, even though both tracks are always meant to be
        kept — there's nothing for a human to actually decide.

        Only its PRESENCE is used, not its value. The track is located
        by property — the last audio track, if it has the forge shape —
        because that invariant holds where the stored position does not:
        the index describes the file as it was at add time. The value is
        kept in the signature rather than reduced to a bool so callers
        need not change and the provenance stays visible; see the
        exclusion block below for why trusting the position was wrong.
    """
    # A fresh copy, not a reference to the caller's own dict — the
    # image_subtitle_handling gate below may inject synthetic "keep"/
    # "remove" entries for always_keep/always_remove, and this module's
    # own docstring guarantees it touches nothing outside itself; mutating
    # a caller-owned dict would quietly violate that.
    subtitle_overrides = dict(subtitle_overrides) if subtitle_overrides else {}
    # Every language below is compared in one form, ISO 639-2/B (see
    # langcodes): the keep lists, the answers and the tracks' own tags may
    # each have been written as en, eng, de, deu or ger. Settings and
    # answers are saved that way now, but ones saved before were not.
    audio_language_overrides = {
        si: canonical(lang) for si, lang in (audio_language_overrides or {}).items()}
    subtitle_language_overrides = {
        si: canonical(lang) for si, lang in (subtitle_language_overrides or {}).items()}
    # A regional entry (es-419) is matched against a track's BCP 47
    # language, a plain one against its old code (_keep_list).
    keep_audio_langs, keep_audio_regions = _keep_list(settings.get("keep_audio_languages", ["eng"]))
    keep_default_audio  = settings.get("keep_default_audio",      True)
    prefer_mp4          = settings.get("prefer_mp4_container",    True)
    convert_dv          = settings.get("convert_dolby_vision_to_mp4", False)
    lost_tag_handling   = settings.get("mp4_lost_tag_handling", "leave_file")
    extract_subs_to_srt = settings.get("extract_text_subtitles_to_srt", True)
    add_faststart       = settings.get("add_faststart_to_mp4", True)

    raw_container = file_info.get("container")
    if not raw_container:
        # We genuinely don't know this file's container — proceeding would
        # mean guessing, and a wrong guess here is exactly what can turn a
        # working file into a corrupted one (this replaces a previous
        # `or "mkv"` default that silently treated "unknown" identically
        # to "confirmed MKV" — plausible root cause of a real incident
        # where a genuinely-MP4 file was rewritten as Matroska while
        # keeping its .mp4 extension). Raising here is caught by the
        # scanner's per-file exception handler (logged, counted as an
        # error, scan continues) and by the worker's job-completion
        # handler (job marked failed with this message as the visible
        # error) — a clear, actionable failure instead of a silent wrong
        # guess producing a corrupted file.
        raise ValueError(
            f"Cannot determine container format for "
            f"{file_info.get('path', '<unknown path>')} — container info "
            f"is missing or empty. Refusing to guess rather than risk "
            f"writing the wrong format."
        )
    current_container = raw_container.lower()
    # Debug, not info: it is written for every file analysed, and at info it
    # and build_ffmpeg_command's were nearly a third of the log in a scan of
    # the test library (tools/testlib), pushing out the lines that say what
    # was done.
    logger.debug(
        "analyze_file: file_info.get('container')=%r -> current_container=%r "
        "(path=%s)",
        file_info.get("container"), current_container, file_info.get("path"),
    )

    # ── A file that is encrypted ───────────────────────────────────────────
    # Left as it is before anything else is worked out (encrypted.py). No
    # setting and no answer could make a job of it, so nothing is asked, and
    # one with nothing to do says this too: it plays nowhere without its key,
    # which is worth more than that it meets every setting.
    if any(t.get("codec") == ENCRYPTED for t in tracks):
        return ProcessingDecision(
            should_process=False, reason=f"{ENCRYPTED_FILE}, so this one is left as it is.")

    # A Matroska whose video FFmpeg can write into no file at the right times.
    # It is left as it is, below, so nothing about it is asked either.
    untimed_matroska = bool(has_untimed_bframes) and current_container == "mkv"

    # The tracks' tags too, as copies: analyze_file never changes its
    # caller's inputs. A two-letter tag is remembered, so a file processed
    # for another reason gets its canonical code written (see the end of
    # this function): MP4 cannot hold a two-letter code, and FFmpeg drops it
    # without an error, so a conversion would leave the track undefined.
    two_letter_tags: dict[int, str] = {}
    canonical_tracks = []
    for t in tracks:
        tag = t.get("language")
        code = canonical(tag)
        if code != tag:
            t = {**t, "language": code}
            if (t["track_type"] in ("audio", "subtitle")
                    and len(tag.strip()) == 2 and len(code) == 3):
                two_letter_tags[t["stream_index"]] = code
        canonical_tracks.append(t)
    tracks = canonical_tracks

    video_tracks = [t for t in tracks if t["track_type"] == "video"]
    audio_tracks = [t for t in tracks if t["track_type"] == "audio"]

    # Subtitle dicts are normalised into upgraded COPIES here, before any
    # gating code runs: Track rows scanned before probe.py's
    # title-based detection existed have is_forced/is_hearing_impaired/
    # is_dub stored as False even when the title says otherwise (e.g.
    # title "English (Forced)"). An earlier version applied this
    # fallback only inside the main subtitle loop, into LOCAL variables
    # — so the keep/drop decision (_sub_is_kept reads the dict) and the
    # manual-review gate (runs before the loop entirely) never saw the
    # upgrade, and a legacy forced-by-title subtitle with a non-kept
    # language was dropped despite keep_forced_subtitles=True, defeating
    # the fallback's own stated purpose. It only ever affected
    # description strings and .forced.srt naming of tracks kept for
    # OTHER reasons.
    #
    # Copies, not in-place writes — analyze_file must never mutate its
    # caller's inputs. All three flags are upgraded to mirror probe.py's
    # own three-way title detection exactly (forced gates keep/drop;
    # SDH/dub feed .srt naming and descriptions, same legacy gap).
    # Fresh scans are unaffected either way: probe.py already bakes
    # title detection into the stored flags.
    def _normalise_sub(t: dict) -> dict:
        title = t.get("title") or ""
        if not title:
            return t
        upgraded = dict(t)
        if not upgraded.get("is_forced") and _FORCED_RE.search(title):
            upgraded["is_forced"] = True
        if not upgraded.get("is_hearing_impaired") and _SDH_RE.search(title):
            upgraded["is_hearing_impaired"] = True
        if not upgraded.get("is_dub") and _DUB_RE.search(title):
            upgraded["is_dub"] = True
        return upgraded

    sub_tracks = [_normalise_sub(t) for t in tracks if t["track_type"] == "subtitle"]

    # ── The AC3 Forge copy ───────────────────────────────────────────────────
    # Left out of the undefined-track count (_lone_undefined_track, in
    # _resolve_undefined_audio_language). See the forged_ac3_audio_index docstring above for why: it
    # is a known duplicate, not a new ambiguous source. It used to be left
    # out of the Undefined Audio Track Threshold's count, for the same
    # reason, while that setting existed.
    #
    # WHICH track is resolved by property, not by the stored index. The
    # index is the track's position at ADD time and is deliberately not
    # trusted, because the invariant is stronger than it: forge APPENDS
    # the AC3 after every existing stream, and the main pipeline only
    # ever drops or copies audio in source order — it never reorders and
    # never appends — so a surviving forge AC3 is provably still the LAST
    # audio track. If the last audio track does not have the forge shape,
    # the forge AC3 is genuinely gone (the pipeline legitimately drops it
    # when its inherited language isn't in the keep list) and nothing is
    # excluded.
    #
    # The stored index was checked first, ahead of that fallback, and it
    # could never be uniquely right — only redundant or wrong. The index
    # is Ac3ForgeJob.audio_track_count, the audio count BEFORE the
    # append, and build_add_ac3_command puts the new track at exactly
    # that index. So straight after a forge the file has index+1 audio
    # tracks and the indexed track IS the last one; dropping tracks only
    # pushes the index out of range. The one way it lands in range on
    # something that is not last is if the file GAINED audio tracks,
    # which means the path now holds a different release — and then the
    # ac3/6ch it points at belongs to a file forge never touched, so
    # exempting it left an unknown file's track out of the count.
    #
    # This is the rule forge.resolve_forge_ac3_for_undo applies, and that
    # function calls the same layout "mismatch" and refuses. Kept inline
    # rather than imported because this module is deliberately
    # import-light and pure.
    forge_copy_si: int | None = None
    if forged_ac3_audio_index is not None and audio_tracks:
        last = audio_tracks[-1]
        if (last.get("codec") or "").lower() == "ac3" and last.get("channels") == 6:
            forge_copy_si = last["stream_index"]

    # Whether a subtitle track would be retained under the current language/
    # forced settings — shared by the manual-review gate below and the main
    # subtitle keep/drop loop further down.
    #
    # Which untagged subtitles Remove Undefined Subtitles removes, before
    # anything reads their language (_undefined_to_remove). What stands for a
    # language has to be a subtitle the file keeps and can be read alone: not
    # a forced one, which often covers only signs, and not one that is itself
    # on its way out, by an answer or by Image-Based Subtitles set to Always
    # Remove, or a file could end up with neither. An untagged one stays if it
    # is forced and Always Keep Forced Subtitles is on, or if the user has
    # said on the Review page what to do with it.
    def _told_sub_lang(track: dict) -> str:
        return (subtitle_language_overrides.get(track["stream_index"])
                or track["language"] or "und")

    images_go = (extract_subs_to_srt
                 and settings.get("image_subtitle_handling") == "always_remove")

    def _stands_for_its_language(track: dict) -> bool:
        answer = subtitle_overrides.get(track["stream_index"])
        going = answer == "remove" or (
            images_go and answer is None
            and (track.get("codec") or "").lower() in IMAGE_BASED_SUBS)
        return not going and not track.get("is_forced")

    undefined_subs_removed = _undefined_to_remove(
        sub_tracks, settings.get("remove_undefined_subtitles"), _told_sub_lang,
        subtitle_language_overrides,
        *_keep_list(settings.get("keep_subtitle_languages", ["eng"])),
        _stands_for_its_language,
    ) - {t["stream_index"] for t in sub_tracks
         if t["stream_index"] in subtitle_overrides
         or (t.get("is_forced") and settings.get("keep_forced_subtitles", True))}

    # Which undefined subtitle streams the undefined-language fix is going
    # to retag, and to what. Resolved BEFORE the keep/drop decision.
    #
    # It used to be resolved after, and that made two settings contradict
    # each other. fix_undefined_language = always_fix with
    # undefined_language_value = eng says "an untagged track is English";
    # the keep/drop pass then dropped every und subtitle for not being in
    # the keep list, and the fix pass — which only ever looks at surviving
    # tracks — found nothing left to retag. The same file came out with
    # its und AUDIO retagged to English and its und SUBTITLE deleted,
    # which no setting asked for.
    #
    # "What language is this track" has to be answered before "do I want
    # this language". Only always_fix is resolved here: always_leave leaves
    # the track as it is, and always_ask is a question rather than an answer.
    und_sub_language = _resolve_undefined_subtitle_language(
        [t for t in sub_tracks if t["stream_index"] not in undefined_subs_removed],
        settings, set(subtitle_language_overrides))

    # ── Language Review answers ──────────────────────────────────────────────
    # An answer from Audio or Subtitle Language Review says what language a
    # track is, and the job writes it as the track's tag. The keep rules
    # used to read the tag before it, and the next scan read the tag the
    # job had written, so the two disagreed: a track answered in a language
    # the keep list does not hold was kept, tagged, and removed by the next
    # scan. So:
    #
    #   • Every audio rule reads the answered language, not the tag the
    #     track has now (_audio_lang, below), and goes on to decide as it
    #     would for a file already tagged with it: the keep list, "has
    #     preferred audio", Keep original only, Keep Default Audio, the
    #     fallback and the AC3 Forge copy's rule. A track answered in a
    #     language the keep list does not hold is dropped as a tagged one
    #     would be, by the job that writes the other answers; the fallback
    #     still means the file keeps some audio. Always Fix's pre-pass
    #     counts an answered track as tagged as well
    #     (_lone_undefined_track), so that it agrees.
    #   • Every subtitle rule does the same (_effective_sub_lang, below):
    #     Keep Subtitle Languages and its regional entries read the answer,
    #     and Keep Forced Subtitles still keeps a forced track whatever it
    #     was answered. Subtitles used to keep every answered track, the
    #     rule audio had until a user answered a file's two untagged tracks
    #     English and German, with only English kept, and found the German
    #     one could not be removed. A "remove" answer from manual review
    #     (subtitle_overrides, Delete on the Review page) is a choice to
    #     remove, and still does.
    #
    # Answers persist, carried from job to job (scanner.rekey_track_answers),
    # so the next scan reads the same answer and comes to the same decision,
    # under the settings as they are then: change the keep list after
    # answering and a Re-check decides by the new one.

    def _effective_sub_lang(track: dict) -> str:
        # A Language Review answer first: see "Language Review answers"
        # above. The pre-pass maps no answered track, so the two never
        # meet on one track.
        return (subtitle_language_overrides.get(track["stream_index"])
                or und_sub_language.get(track["stream_index"])
                or track["language"] or "und")

    def _sub_is_kept(track: dict) -> bool:
        if track["stream_index"] in undefined_subs_removed:
            return False
        # Judged by the EFFECTIVE language, so "und is kept" applies
        # only to a track still undefined after resolution. Under always_fix
        # an untagged track has already become a real language and is
        # judged on that, which is the point of resolving first; so is an
        # answered one, by its answer.
        own = (track["stream_index"] not in und_sub_language
               and track["stream_index"] not in subtitle_language_overrides)
        # Its region counts only while the track has its own language: an
        # answer or the Fix pass gives it one the job writes, which
        # replaces the region, and it matches by that.
        return subtitle_language_kept(
            settings, _effective_sub_lang(track), track.get("is_forced", False),
            track.get("language_ietf") if own else None)

    # ── Answers that cannot be carried out ───────────────────────────────────
    # An "extract" answer on a track the extraction branch cannot take is
    # removed from the local copy here, BEFORE the gates below, so the track
    # is treated as if it had never been answered: with extraction on, a kept
    # bitmap track is asked about again by the image-subtitle gate, and
    # everything else takes the normal rules.
    #
    # Both gates treat a track with any entry in subtitle_overrides as
    # answered, whatever the value, and the main loop falls back to the
    # normal rules for a value it does not act on. Left in place, "extract"
    # on a PGS track therefore skipped the image-subtitle gate and then kept
    # the track embedded, holding the file as MKV: an impossible request
    # silently became Keep. The resolve endpoint refuses such an answer, so
    # this is the engine's own guard rather than the only one.
    #
    # Tested against SRT_CONVERTIBLE_SUBS rather than IMAGE_BASED_SUBS: the
    # extraction branch below only handles the codecs in that set, and a
    # text codec outside it (webvtt, say) is no more extractable there than
    # a bitmap is.
    for t in sub_tracks:
        si = t["stream_index"]
        if (subtitle_overrides.get(si) == "extract"
                and (t.get("codec") or "").lower() not in SRT_CONVERTIBLE_SUBS):
            del subtitle_overrides[si]

    # ── Manual-review gates: subtitle tracks ─────────────────────────────────
    # Two gates hold a file for a person to decide about its subtitles: kept
    # image-based tracks, and kept styled tracks in a file with embedded
    # fonts. Each adds its unanswered tracks to review_tracks, tagged with the
    # problem it found, and the file is held ONCE after both have run, with
    # every one of those tracks on the same review.
    #
    # They used to return one at a time — the image gate first, the font gate
    # on the evaluation after its tracks were answered — which was two
    # prompts for one file and hid how the answers interact. Removing a PGS
    # track gains nothing if a styled track is then kept, because the kept
    # track holds the file as MKV anyway; asked in sequence, the user cannot
    # see that.
    #
    # IMAGE_BASED_SUBS and STYLED_SUBS share no codec, so no track is tagged
    # twice. Both gates consider only tracks the file keeps, and both skip a
    # track that already has an entry in subtitle_overrides.
    review_tracks:   list[tuple[dict, str]] = []   # (track, its reason)
    review_messages: list[str] = []

    # ── Manual-review gate: non-convertible kept subtitles ───────────────────
    # When SRT extraction is enabled, any KEPT subtitle track using an
    # image-based codec (PGS, VOBSUB, DVD, DVB) cannot be converted to
    # external SRT. Rather than silently leaving it embedded or dropping it,
    # halt processing so the user can decide whether to keep or remove it.
    #
    # A track with an entry in subtitle_overrides has already been resolved
    # by the user (via the manual-review UI) and is excluded from this gate
    # — it's handled directly in the main subtitle loop below.
    if extract_subs_to_srt:
        non_convertible = [
            t for t in sub_tracks
            if _sub_is_kept(t)
            and (t.get("codec") or "").lower() in IMAGE_BASED_SUBS
            and t["stream_index"] not in subtitle_overrides
        ]
        if non_convertible:
            image_subtitle_handling = settings.get("image_subtitle_handling", "always_ask")

            if image_subtitle_handling in ("always_keep", "always_remove"):
                # Inject synthetic overrides into the LOCAL copy (see the
                # comment where subtitle_overrides was copied above) rather
                # than building drop_track/copy_track actions directly here
                # — this reuses the exact same, already-correct keep/drop
                # logic further down instead of duplicating it, and these
                # synthetic entries are never confused with the user's own
                # explicit per-file choices since they're never persisted
                # to MediaFile.subtitle_overrides.
                choice = "keep" if image_subtitle_handling == "always_keep" else "remove"
                for t in non_convertible:
                    subtitle_overrides[t["stream_index"]] = choice
                # Falls through to the normal subtitle loop below — no
                # early return, no manual review.
            else:
                details = ", ".join(
                    f"{(t['language'] or 'und').upper()} {t.get('codec', '?')}"
                    f"{' (forced)' if t.get('is_forced') else ''}"
                    for t in non_convertible
                )
                n = len(non_convertible)
                msg = (
                    f"Contains {n} image-based subtitle track{'s' if n > 1 else ''} "
                    f"({details}) that cannot be converted to external SRT — "
                    f"manual review required to decide whether to keep or remove "
                    f"{'them' if n > 1 else 'it'}. "
                    + mark("Image-Based Subtitle Handling") + " is set to Always ask."
                )
                review_messages.append(msg)
                review_tracks.extend((t, "image") for t in non_convertible)

    # ── Manual-review gate: embedded font attachments ────────────────────────
    # Fonts only exist in a file because its styled subtitles reference them
    # by name, and only Matroska can hold them. Converting to MP4 therefore
    # loses both halves at once: the fonts go, and the ASS tracks are
    # flattened to SRT, so text positioned over a sign in the picture becomes
    # a line at the bottom of the screen with the sign still visible behind
    # it. A "Signs and Songs" track is worse off than if it had been dropped.
    #
    # Nothing about that fails. The job succeeds, the sizes look right, and
    # the symptom appears whenever someone next watches the episode.
    #
    # Extraction is what puts the styling at risk, so the gate needs it on,
    # as the image gate above does. It flattens a styled track to SRT and
    # takes it out of the file whether or not the file then converts: with
    # Prefer MP4 off, or audio or video MP4 cannot hold, the fonts stay in
    # an MKV with nothing left to use them. With extraction off a kept styled track stays embedded, which
    # keeps the file MKV, and a Matroska output copies every attachment, so
    # nothing is lost. The gate used to fire there too, asking a question
    # whose policies, Always Keep and Always Remove, both leave the file as
    # it is, and which a styled track with no fonts is never asked. An
    # Extract answer stored before still applies; see explicit_extract.
    if file_info.get("font_attachments") and extract_subs_to_srt:
        # Only tracks the file keeps, by the same rule as the image gate
        # above. A styled track in a language the keep list drops is deleted
        # whatever the answer, so asking about it is noise; and under
        # always_keep its synthetic "keep" would outrank the language rule
        # and keep it. Without this, one file whose keep list was English
        # was asked about sixteen styled tracks in thirteen languages, and
        # Always Keep kept all of them. When no kept track is styled the
        # fonts serve nothing in the output, and the gate does not fire.
        styled = [
            t for t in sub_tracks
            if _sub_is_kept(t)
            and (t.get("codec") or "").lower() in STYLED_SUBS
            and t["stream_index"] not in subtitle_overrides
        ]
        font_handling = settings.get("font_attachment_handling", "always_ask")

        if styled and font_handling != "always_remove":
            if font_handling == "always_keep":
                # Synthetic overrides into the LOCAL copy, exactly as the
                # image-subtitle gate above does and for the same reasons:
                # it reuses the already-correct keep logic instead of
                # duplicating it, and these are never persisted so they
                # cannot be mistaken for the user's own choices.
                #
                # Injecting "keep" is the whole of always_keep. It emits
                # copy_track and skips extraction, so the styling survives;
                # the track then sits in kept_subs, which makes
                # subs_block_mp4 true; which makes the container gate
                # decline to convert; which is what keeps the fonts. No new
                # assignment to target_container — the comment at the
                # fast-start block depends on there being only one.
                for t in styled:
                    subtitle_overrides[t["stream_index"]] = "keep"
                # Falls through to the normal subtitle loop below.
            else:
                n_fonts = file_info["font_attachments"]
                details = ", ".join(
                    f"{(t['language'] or 'und').upper()} {t.get('codec', '?')}"
                    + (f" \u2014 {t['title']}" if t.get("title") else "")
                    for t in styled
                )
                # True whether or not the file can convert, which is not
                # known here: the audio rules that decide it run below. The
                # loss is extraction's either way, and keeping a styled
                # track embedded holds the file as MKV either way.
                them = "them" if len(styled) > 1 else "it"
                msg = (
                    f"Carries {n_fonts} embedded font"
                    f"{'s' if n_fonts > 1 else ''} used by "
                    f"{len(styled)} styled subtitle track"
                    f"{'s' if len(styled) > 1 else ''} ({details}). "
                    f"Extracting {them} to SRT flattens the styling, and the "
                    f"fonts are lost if the file then converts to MP4 — "
                    f"manual review required to decide whether to keep {them} "
                    f"embedded, which keeps the file as MKV, or extract {them} "
                    f"anyway. "
                    + mark("Embedded Font Handling") + " is set to Always ask."
                )
                review_messages.append(msg)
                review_tracks.extend((t, "styled") for t in styled)

    # ── The subtitle review, if either gate found anything ───────────────────
    if review_tracks and not untimed_matroska and not unlabelled_tracks:
        # File order, so a review lists tracks the way a player does rather
        # than grouped by the gate that found them.
        review_tracks.sort(key=lambda pair: pair[0]["stream_index"])
        msg = " ".join(review_messages)
        return ProcessingDecision(
            should_process=False,
            is_manual_review=True,
            reason=msg,
            actions=[Action(
                action_type="flag_manual_review",
                description=msg,
            )],
            # The item-level summary, which the current Review page and both
            # bulk endpoints read; each track's own reason is in
            # flagged_subtitles. A review holding any image track is an
            # image-subtitle review even with styled tracks beside it. That
            # is safe for the image bulk endpoint, which re-decides the whole
            # file under every setting: a font policy still applies to the
            # styled tracks, and with font handling on always_ask the file
            # comes back as a font review holding only those.
            review_reason=(
                "image_subtitles"
                if any(reason == "image" for _, reason in review_tracks)
                else "font_attachments"
            ),
            flagged_subtitles=[
                {
                    "stream_index": t["stream_index"],
                    "language":     t["language"] or "und",
                    "codec":        t.get("codec") or "",
                    "is_forced":    t.get("is_forced", False),
                    "title":        t.get("title"),
                    "reason":       reason,
                    # Its own BCP 47 language, which belongs with its own
                    # language above: the Review page shows its region or
                    # script (queue._shown_region).
                    "language_ietf": t.get("language_ietf"),
                }
                for t, reason in review_tracks
            ],
        )

    # ── Audio analysis ─────────────────────────────────────────────────────
    actions: list[Action] = []
    kept_audio: list[dict] = []
    order = 0

    # Original Language Audio. The languages this file keeps, worked out once
    # here because three things below read the keep list, the "has preferred
    # audio" check, the no-silent-output fallback and the keep rule itself,
    # and the comment at the fallback records what letting two of them drift
    # apart cost. Off, or with no original language known (no Sonarr or
    # Radarr match, or one naming none), it is Keep Audio Languages, exactly.
    #
    # keep_both adds the original language. That makes it preferred as well,
    # so a default-flagged dub is not kept by keep_default_audio merely
    # because no Keep Audio Languages track is present: a French original
    # with a default German dub and English in the list keeps the French
    # only. original_only replaces the list with the original language, but
    # only when a track in it exists; otherwise the list applies, so a file
    # whose only audio is a dub still keeps what it would have kept.
    #
    # Compared against the tracks' own tags, as the keep list always is,
    # except that a track Always Fix will tag is taken as the tag it will
    # get (_audio_lang, below); Language Review answers are applied further
    # down, as retags.
    original_language = canonical(file_info.get("original_language")) or None
    original_mode = settings.get("original_language_audio", "off")

    def _languages_kept(language_of: Callable[[dict], str]) -> tuple[set[str], tuple[str, ...]]:
        """This file's (languages, regional entries), with each track's
        language as language_of gives it."""
        if original_language and original_mode == "keep_both":
            return keep_audio_langs | {original_language}, keep_audio_regions
        if (original_language and original_mode == "original_only"
                and any(language_of(t) == original_language for t in audio_tracks)):
            return {original_language}, ()
        return keep_audio_langs, keep_audio_regions

    # Which untagged audio Remove Undefined Audio removes, before Always Fix
    # is given any of it (_undefined_to_remove). The track that lets it go is
    # in the list below, so is kept, and the file is never left without audio.
    #
    # Every language it keeps takes in the original one, whichever way
    # Original Language Audio asks for it: an untagged track beside a dub
    # alone is most likely the original. So nothing goes while the original
    # is not there, or is not known.
    def _told_audio_lang(track: dict) -> str:
        return (audio_language_overrides.get(track["stream_index"])
                or track["language"] or "und")

    remove_undefined_audio = settings.get("remove_undefined_audio")
    told_langs, told_regions = _languages_kept(_told_audio_lang)
    # Judged here by what the tracks say, and again for the keep rules below,
    # by which Always Fix may have made one of them a language in the list.
    told_tracks = _judged_by_language_if_none_match(
        audio_tracks,
        lambda t: _told_audio_lang(t) in told_langs or _regional_match(
            {**t, "language_ietf": None} if t["stream_index"] in audio_language_overrides else t,
            told_regions, _told_audio_lang(t)))
    if remove_undefined_audio == "every_kept" and original_mode != "off":
        told_langs = told_langs | {original_language or "und"}
    undefined_audio_removed = _undefined_to_remove(
        told_tracks, remove_undefined_audio, _told_audio_lang, audio_language_overrides,
        told_langs, told_regions, lambda track: True, forge_copy_si)

    # Which untagged audio track Always Fix is going to tag, and to what,
    # resolved BEFORE the keep/drop decision, as the subtitle one is (see
    # _resolve_undefined_audio_language). Every read of an audio track's
    # language from here to the end of the keep loop goes through
    # _audio_lang, so the keep list, the "has preferred audio" check, the
    # fallback and the keep rule all see the language the job will write.
    und_audio_language = _resolve_undefined_audio_language(
        [t for t in audio_tracks if t["stream_index"] not in undefined_audio_removed],
        settings, set(audio_language_overrides),
        original_language, forge_copy_si,
    )

    def _audio_lang(track: dict) -> str:
        # A Language Review answer first: see "Language Review answers" above.
        return (audio_language_overrides.get(track["stream_index"])
                or und_audio_language.get(track["stream_index"])
                or track["language"] or "und")

    file_keep_audio_langs, file_keep_audio_regions = _languages_kept(_audio_lang)

    def _in_audio_list(track: dict, langs: set, regions: tuple) -> bool:
        # Its region counts only while the track has its own language: a
        # Language Review answer or the Fix pass gives it one the job
        # writes, which replaces the region, and it matches by that.
        own = (track["stream_index"] not in audio_language_overrides
               and track["stream_index"] not in und_audio_language)
        lang = _audio_lang(track)
        return lang in langs or _regional_match(
            track if own else {**track, "language_ietf": None}, regions, lang)

    audio_tracks = _judged_by_language_if_none_match(
        audio_tracks,
        lambda t: _in_audio_list(t, file_keep_audio_langs, file_keep_audio_regions))

    # Pre-check: is there at least one audio track in the preferred language
    # list?  The keep_default_audio guard below uses this to limit its scope —
    # it should only fire as a safety net when NO preferred-language track
    # would otherwise be kept, not unconditionally.
    #
    # Without this, a file like:
    #   Stream 1: Italian EAC3 (default)
    #   Stream 2: English EAC3
    # would keep Italian because it's the default, even though English is
    # already being retained.  The original intent of keep_default_audio is
    # to prevent audio-less output on files where the only track has an
    # undefined or non-preferred language — not to override the language filter
    # when a preferred track is available.
    has_preferred_audio = any(
        _in_audio_list(t, file_keep_audio_langs, file_keep_audio_regions)
        for t in audio_tracks
    )

    # Absolute last-resort fallback. The keep_default_audio guard above
    # protects files where the best-available track happens to also carry
    # the default flag — but that flag is only ever set by whatever
    # encoded/muxed the source file, and plenty of releases simply never
    # set it on any track. Confirmed in production: a single-track file
    # whose only audio was mistagged with a non-preferred, non-"und"
    # language (e.g. an English sitcom with its sole track mislabeled
    # "dan") AND never flagged default fails every check above — lang not
    # in keep list, lang not "und", and is_default is False on every
    # track — leaving the file with zero audio tracks after the drop
    # pass runs. That's not an acceptable outcome under any configuration.
    #
    # This only ever activates when no track would survive on its own, and
    # force-keeps the first audio track by stream index as the
    # unconditional floor: a file may end up with the wrong language
    # audible, but it will never end up with none at all.
    #
    # The condition below deliberately restates should_keep's own terms
    # rather than approximating them. It previously tested
    # "not has_preferred_audio and not has_default_audio", which drifted
    # from the real keep rule in two directions and produced a bug each way:
    #
    #   Fired when it should not have — should_keep retains "und"
    #   audio (see its comment below), but this guard did not know that, so
    #   an und-only file triggered the fallback and logged a warning saying
    #   its language tag was "likely wrong". The tag was not wrong, it was
    #   absent, which is normal and handled elsewhere entirely
    #   (fix_undefined_language, Audio Language Review). The false alarm was the common case, which made the
    #   warning easy to dismiss on the rare occasion it mattered.
    #
    #   Did not fire when it should have — "not has_default_audio" ignored
    #   whether keep_default_audio was actually enabled. With that setting
    #   off, a lone non-preferred track carrying the default flag satisfied
    #   this guard (so no fallback) while failing should_keep's
    #   keep_default_audio term (so it was dropped): a silent output file,
    #   the precise outcome this tier exists to prevent.
    #
    # Keeping the two expressions in step is what makes the invariant hold,
    # so any future change to should_keep's terms belongs here too. The one
    # exception is what Remove Undefined Audio removes: that takes a track in
    # the list, which the first term finds.
    survives_without_fallback = any(
        _in_audio_list(t, file_keep_audio_langs, file_keep_audio_regions)
        or _audio_lang(t) == "und"
        or (keep_default_audio and t.get("is_default") and not has_preferred_audio)
        for t in audio_tracks
    )
    absolute_fallback_stream_index = None
    if audio_tracks and not survives_without_fallback:
        absolute_fallback_stream_index = min(
            t["stream_index"] for t in audio_tracks
        )
        fallback_track = next(
            t for t in audio_tracks
            if t["stream_index"] == absolute_fallback_stream_index
        )
        # Names the file and the offending tag. Reaching here means every
        # audio track carries a defined language that is not in the keep
        # list and none is usable via the default flag, so the tag really
        # is the thing to look at — and the file is already waiting in
        # Audio Language Review, where it can be corrected in bulk
        # alongside every other file with the same wrong tag.
        # A track Always Fix will tag has no tag yet; say what it is taken
        # as rather than call it tagged. An answered track is judged by its
        # answer, not its tag, so name the answer.
        if absolute_fallback_stream_index in audio_language_overrides:
            fallback_tag = (f"answered '{_audio_lang(fallback_track)}' "
                            "in Audio Language Review")
        elif absolute_fallback_stream_index in und_audio_language:
            fallback_tag = (f"untagged, taken as '{_audio_lang(fallback_track)}' "
                            "(Primary Language)")
        else:
            fallback_tag = f"tagged '{fallback_track.get('language') or 'und'}'"
        logger.warning(
            "No usable audio track for %s — every track has a defined, "
            "non-preferred language (kept stream %d, %s) and none "
            "is default-flagged. Force-keeping it to avoid a silent output "
            "file. Correct the tag in Audio Language Review.",
            file_info.get("path", "<unknown path>"),
            absolute_fallback_stream_index,
            fallback_tag,
        )

    for track in audio_tracks:
        lang     = _audio_lang(track)
        codec    = (track["codec"] or "").lower()

        should_keep = track["stream_index"] not in undefined_audio_removed and (
            _in_audio_list(track, file_keep_audio_langs, file_keep_audio_regions)
            # Undefined-language audio is kept, unless Remove Undefined Audio
            # has it removed (above), as an undefined subtitle is
            # (subtitle_language_kept). "und" tells us nothing about the
            # track, and dropping the only audio because its tag happened to
            # be missing would produce a silent, effectively ruined output
            # file (and remuxes are destructive — the original is deleted
            # after). The Fix Undefined Language settings exist precisely to
            # let und tags be resolved properly rather than guessed at here.
            # Under Always Fix, the track it will tag has already been
            # given that language (_audio_lang), so this term keeps only
            # what stays untagged.
            or lang == "und"
            # Only keep the default-flagged track when no preferred-language
            # track exists — preserves audio on edge-case files without
            # overriding the language filter when English (or any other
            # preferred language) is already present.
            or (keep_default_audio and track.get("is_default") and not has_preferred_audio)
            # No term for a track answered in Audio Language Review: it is
            # judged by its answer through the terms above, as a tagged
            # track is (see "Language Review answers" above).
            or track["stream_index"] == absolute_fallback_stream_index
            # AC3 Forge's track is an encode of an audio track the file
            # still has, and carries its language, so it goes where that
            # track goes: kept whenever a kept track has its language. The
            # file does not record which track it came from; the language
            # is what the two share. Without this, two terms above kept the
            # source and not the copy: Keep Default Audio, as the copy is
            # not marked default, and the fallback, which keeps one track;
            # so the next scan removed the track Forge had just added. A
            # track of the copy's language outside the keep list is still
            # dropped, and the copy with it. survives_without_fallback
            # leaves this term out: it holds only when another track is
            # kept, so it never decides whether any audio survives.
            or (track["stream_index"] == forge_copy_si
                and any(_audio_lang(k) == lang for k in kept_audio))
        )

        if not should_keep:
            # Keep original only narrows this file's keep set to the original
            # language, so a track can be dropped while its language is in
            # Keep Audio Languages. "Not in Keep Audio Languages" would then
            # send the user to a setting that already lists it; name the one
            # that dropped it instead. Any other drop is outside both lists. The
            # mode check is implied today, since no other mode drops a listed
            # language; it stays so that one which narrows the set later
            # does not borrow this wording.
            why = (
                f"not the original language [{original_language}] "
                f"({mark('Original Language Audio')}: Keep original only)"
                if original_mode == "original_only"
                and _in_audio_list(track, keep_audio_langs, keep_audio_regions)
                else f"not in {mark('Keep Audio Languages')}"
            )
            if track["stream_index"] in undefined_audio_removed:
                why = _undefined_removed_because(
                    remove_undefined_audio, mark('Remove Undefined Audio'))
            # The line shows the [und] the track has now, and an untagged
            # track was always kept before, so say what it was judged as.
            # The same for an answered track, whose line shows the tag the
            # answer replaces, and which was always kept until answers went
            # by the keep rules.
            if track["stream_index"] in audio_language_overrides:
                why = f"answered {lang} in Audio Language Review: {why}"
            elif track["stream_index"] in und_audio_language:
                why = f"untagged, taken as {lang} ({mark('Primary Language')}): {why}"
            actions.append(Action(
                action_type="drop_track",
                description=(
                    f"Drop audio [{track['language'] or 'und'}] {codec} "
                    f"{track.get('channel_layout', '')} "
                    f"(stream {track['stream_index']}) — {why}"
                ),
                track_type="audio",
                stream_index=track["stream_index"],
                order=order,
            ))
            order += 1
            continue

        # Kept — always a lossless copy, never a transcode.
        actions.append(Action(
            action_type="copy_track",
            description=(
                f"Copy audio [{track['language'] or 'und'}] {codec} "
                f"{track.get('channel_layout', '')} "
                f"(stream {track['stream_index']})"
            ),
            track_type="audio",
            stream_index=track["stream_index"],
            order=order,
        ))
        kept_audio.append(track)
        order += 1

    # ── Subtitle keep/drop/extract decision ─────────────────────────────────
    # For each subtitle track:
    #   • Answered in manual review                  → as answered, and none
    #     of the rules below apply: "remove" → drop_track, "keep" →
    #     kept_subs (copied), "extract" → the extraction branch below
    #   • Not in keep list (language/forced)        → drop_track
    #   • Kept, text-based, extraction enabled       → extract_subtitle
    #     (pulled out to an external .srt sidecar and removed from the
    #     muxed output entirely)
    #   • Kept, extraction disabled (or codec not
    #     SRT-convertible — image-based subs never
    #     reach here when extraction is on, see gate
    #     above)                                      → kept_subs (copied)
    kept_subs: list[dict] = []
    # Seeded with what is already in the folder under keep_both, so a
    # sidecar that is there — one Bazarr downloaded, or one the user edited
    # — is numbered past like a second track of the same language would be,
    # rather than overwritten. Under replace and embedded_first the name is
    # used anyway: replace overwrites the file, as it always did, and
    # embedded_first moves it to the next free number just before the swap
    # (worker._move_aside).
    used_srt_paths: set[str] = (
        set(file_info.get("folder_entries") or ())
        if settings.get("existing_srt_handling", "keep_both") == "keep_both"
        else set()
    )

    for track in sub_tracks:
        lang      = track["language"] or "und"
        # Title-based forced/SDH/dub fallbacks already applied — sub_tracks
        # entries are normalised copies (see _normalise_sub above), so the
        # dict values here are authoritative. No per-loop re-derivation.
        is_forced = track.get("is_forced", False)
        is_sdh    = bool(track.get("is_hearing_impaired"))
        is_dub    = bool(track.get("is_dub"))
        codec     = (track.get("codec") or "").lower()
        si        = track["stream_index"]

        # ── User-resolved override (from a previous manual review) ────────
        # Takes precedence over the normal keep/drop logic entirely.
        override = subtitle_overrides.get(si)
        if override == "remove":
            actions.append(Action(
                action_type="drop_track",
                description=(
                    f"Drop subtitle [{lang}] {track.get('codec', '?')}"
                    f"{' (forced)' if is_forced else ''} "
                    f"(stream {si}) — removed via manual review"
                ),
                track_type="subtitle",
                stream_index=si,
                order=order,
            ))
            order += 1
            continue
        if override == "keep":
            actions.append(Action(
                action_type="copy_track",
                description=(
                    f"Copy subtitle [{lang}] {codec}"
                    f"{' (forced)' if is_forced else ''} "
                    f"(stream {si}) — kept via manual review"
                ),
                track_type="subtitle",
                stream_index=si,
                order=order,
            ))
            kept_subs.append(track)
            order += 1
            continue

        # An explicit "extract" answer skips the keep list, as the two answers
        # above do, and skips extract_text_subtitles_to_srt as well: it is a
        # per-track exception to that setting in the way "keep" is a
        # per-track exception to the keep list. Without that, Extract would
        # mean Keep for anyone with extraction switched off — the track stays
        # embedded and nothing says so. Codecs it cannot apply to were removed
        # before the gates, so every track reaching the branch below with
        # this set can be extracted.
        explicit_extract = override == "extract"

        if not explicit_extract and not _sub_is_kept(track):
            # A track still undefined gets here only by Remove Undefined
            # Subtitles. Any other that arrived undefined was answered in
            # Subtitle Language Review or taken as Primary Language by Fix
            # Undefined Subtitle Language Tags, and that is what the keep
            # list did not match; saying only "not in Keep Subtitle
            # Languages" would read as though the file had tagged it so. An
            # answered track's line shows the tag the answer replaces, so it
            # names the answer, as audio's does.
            why = f"not in {mark('Keep Subtitle Languages')}"
            if si in undefined_subs_removed:
                why = _undefined_removed_because(
                    settings.get("remove_undefined_subtitles"), mark('Remove Undefined Subtitles'))
            elif si in subtitle_language_overrides:
                why = (f"answered {_effective_sub_lang(track)} in Subtitle "
                       f"Language Review: {why}")
            elif (track["language"] or "und") == "und":
                why = (f"{why} (undefined, taken as {_effective_sub_lang(track)} "
                       f"by {mark('Fix Undefined Subtitle Language Tags')})")
            actions.append(Action(
                action_type="drop_track",
                description=(
                    f"Drop subtitle [{lang}] {track.get('codec', '?')}"
                    f"{' (forced)' if is_forced else ''} "
                    f"(stream {track['stream_index']}) — {why}"
                ),
                track_type="subtitle",
                stream_index=track["stream_index"],
                order=order,
            ))
            order += 1
            continue

        if explicit_extract or (extract_subs_to_srt and codec in SRT_CONVERTIBLE_SUBS):
            # The sidecar carries the language in its FILENAME, which is how
            # Plex identifies it — so a subtitle_language_overrides entry has
            # to be resolved here, before the path is built.
            #
            # It previously was not. _apply_language_override_pass only
            # rewrites copy_track actions, and an extracted
            # subtitle is neither, so the override was skipped as a "no-op,
            # the correct and safe outcome". That reasoning holds for a
            # DROPPED track — there is nothing left to tag — but not for an
            # extracted one, where a real artifact's permanent name depends on
            # the language. The user's choice was accepted, the flag row was
            # then deleted because the mismatch had cleared, and the file was
            # still written as Movie.und.forced.srt.
            #
            # The keep/drop decision above already read the answer
            # (_sub_is_kept; see "Language Review answers"), so an answered
            # track that reaches here, or the embedded branch, is one the
            # keep rules keep as its answer.
            srt_lang = (subtitle_language_overrides.get(si) or "").strip().lower() or lang
            srt_path = _build_srt_path(
                file_info.get("path", ""), srt_lang, is_forced, is_sdh, is_dub, used_srt_paths,
                # Its region only while the track has its own language: an
                # answer replaces both, as in _sub_is_kept.
                None if si in subtitle_language_overrides else track.get("language_ietf"),
            )
            used_srt_paths.add(srt_path)
            tags = []
            if is_forced: tags.append("forced")
            if is_sdh:    tags.append("SDH")
            if is_dub:    tags.append("Dubtitle")
            tag_str = f" ({', '.join(tags)})" if tags else ""
            actions.append(Action(
                action_type="extract_subtitle",
                description=(
                    f"Extract subtitle [{srt_lang}] {codec}{tag_str} "
                    f"(stream {track['stream_index']}) to external SRT: "
                    f"{Path(srt_path).name}"
                    + (" — extracted via manual review" if explicit_extract else "")
                ),
                track_type="subtitle",
                stream_index=track["stream_index"],
                order=order,
                external_path=srt_path,
                language=srt_lang,
                is_forced=is_forced,
                is_sdh=is_sdh,
                is_dub=is_dub,
            ))
            order += 1
            continue

        # Extraction disabled — keep this subtitle embedded as before.
        actions.append(Action(
            action_type="copy_track",
            description=(
                f"Copy subtitle [{lang}] {codec}"
                f"{' (forced)' if is_forced else ''} "
                f"(stream {track['stream_index']})"
            ),
            track_type="subtitle",
            stream_index=track["stream_index"],
            order=order,
        ))
        kept_subs.append(track)
        order += 1

    # ── Cover art ──────────────────────────────────────────────────────────
    # Dropped under remove_cover_art (issue #75). Planned as a dropped track
    # is, so the plan lists it, a job runs for it alone, and a revert point
    # stores it. It has no say in the container: an attached cover an MP4
    # cannot hold has never held a file back (ffmpeg.find_mp4_covers), and
    # one stored as a video track (probe.cover_tracks) is taken out of the
    # tracks judged below, where a PNG would.
    #
    # Not in a file with no video track. There the picture is all a player
    # has to show, and nothing about it stands in the way of a video.
    if settings.get("remove_cover_art", False) and video_tracks:
        for index, name in file_info.get("cover_art") or []:
            actions.append(Action(
                action_type="drop_track",
                description=f"Drop cover art {name} (stream {index})",
                track_type="cover",
                stream_index=index,
                order=order,
            ))
            order += 1
            video_tracks = [t for t in video_tracks if t["stream_index"] != index]

    # ── Container decision ─────────────────────────────────────────────────
    # MP4 is blocked by:
    #   • any video codec outside MP4_COMPATIBLE_VIDEO
    #   • any kept audio codec outside MP4_COMPATIBLE_AUDIO (post AAC→AC3)
    #   • any kept (embedded, non-extracted) subtitle, of any codec
    # Note: kept_subs holds every subtitle that stays embedded. With SRT
    # extraction disabled that is every kept track. With it enabled, it is
    # the kept tracks the extraction branch cannot take — a codec outside
    # SRT_CONVERTIBLE_SUBS that no gate asks about, such as webvtt — plus
    # every track answered "keep", whether by the user or by an always_keep
    # setting. That last route is how a Keep answer on a styled or image
    # track holds the file as MKV.
    video_audio_ok = _video_audio_mp4_compatible(video_tracks, kept_audio)

    # Packed B-frames (a DivX 5 or Xvid AVI, probe.is_packed_divx) keep a
    # file out of MP4 as an incompatible codec does. Copied into an MP4,
    # their frames came out timed in storage order: generating presentation
    # times cannot work them out from packed frames, and unpacking the
    # video first would change its bytes, so a revert could no longer give
    # back the original. The file is left in its container instead, which
    # costs little: most Plex clients transcode MPEG-4 Part 2 video
    # whatever it is in.
    #
    # H.264 or HEVC with B-frames in an AVI is kept out for the same reason:
    # FFmpeg does not work out presentation times for either
    # (probe.UNTIMED_IN_AVI). MKVToolNix does for H.264, but not for HEVC,
    # and it would need a second full copy of the file on the way, for the
    # few files there are. So is any video with B-frames in a WMV
    # (probe.UNTIMED_IN_WMV), which MKVToolNix does not read. And so is what
    # an AVI is held for in a Matroska that stores it as the AVI did
    # (mkvtoolnix.stored_as_in_avi). FFmpeg can write that into no Matroska
    # either: see where such a file is left alone, below.
    #
    # untimed_holds_container says this alone held a conversion that would
    # otherwise have happened, for the reason given when nothing else is to
    # be done.
    untimed_holds_container = bool(has_untimed_bframes) and video_audio_ok
    if has_untimed_bframes:
        video_audio_ok = False

    # Dolby Vision video keeps a file out of MP4 unless
    # convert_dolby_vision_to_mp4 is on. A conversion keeps what marks it
    # as Dolby Vision (ffmpeg.dolby_vision_args), but whether a player
    # shows Dolby Vision from an MP4 depends on the player, and Profile 5,
    # with no HDR10 picture under it, plays in green and purple on one that
    # does not (issue #62); so the user decides. The profiles come from
    # MediaFile.dolby_vision. A row from before that column holds null,
    # read here as none: the worker fills it at pickup and decides again.
    # A file already MP4 is not held, as nothing would convert it.
    dolby_vision = file_info.get("dolby_vision") or ""
    dv_held = bool(dolby_vision) and not convert_dv and current_container != "mp4"

    # Chapters that set the order a file plays in (EditionFlagOrdered: two
    # cuts of a film in one file, or an opening kept in a file of its own)
    # keep it Matroska. An MP4 plays straight through whatever its chapters
    # say, so a conversion changed what was seen: a file playing its last
    # ten seconds and then its first ten became one of all thirty in file
    # order, with the first chapter's name on the wrong part. No setting, as
    # for those B-frames: such files are few, and what an MP4 would lose is
    # the film as it was cut.
    order_held = bool(has_ordered_chapters)

    # The file's own tags an MP4 cannot hold (MediaFile.mp4_lost_tags,
    # probe.mp4_lost_tags), and what the user wants done about them
    # (mp4_lost_tag_handling). "keep_container" holds the file here, as
    # Dolby Vision does; "leave_file" leaves it alone altogether, and a
    # file already MP4 is left alone whatever the setting, both further
    # down, beside the other files left as they are; "drop_tags" converts,
    # and the job lets exactly these go. None, not looked at yet, decides
    # as before the setting: the worker looks at pickup and decides again,
    # and the staging check still refuses a loss.
    lost_in_mp4 = file_info.get("mp4_lost_tags") or []
    tags_held = (bool(lost_in_mp4) and lost_tag_handling == "keep_container"
                 and current_container != "mp4")

    # Whether anything OTHER than the kept subtitles keeps this file out of
    # MP4. The Review page needs it to tell two sentences apart: "keeping
    # this track is what holds the file as MKV" and "this file stays MKV
    # whatever you choose". Without it, a card offering to delete a subtitle
    # reads as though deleting it would convert the file, when its audio or
    # video may make that impossible — the answer a person gives then does
    # nothing they were led to expect.
    #
    # Informational, like audio_language_mismatch: it changes no action and
    # no outcome here. Computed from the same conditions the container
    # decision below uses, so the two cannot disagree.
    mp4_blocked_beyond_subtitles = (not video_audio_ok or not prefer_mp4 or dv_held
                                    or tags_held or order_held)

    # Any kept subtitle holds a file that is not already an MP4 where it is.
    # The pipeline copies the subtitles it keeps (the kept_subs block in
    # ffmpeg.build_ffmpeg_command), and copying one into MP4 fails the job at
    # header write unless its codec is one of the three FFmpeg 8.1.3's MP4
    # muxer has a tag for (codec_mp4_tags in libavformat/movenc.c): mov_text,
    # ttml and dvd_subtitle. "Could not find tag for codec subrip in stream
    # #1, codec not currently supported in container", exit 234, nothing
    # written. None of the three reaches here in a file that would convert:
    # FFmpeg will not write mov_text or ttml into Matroska, AVI or FLV, and
    # reads neither back from the TS or ASF it writes them into; and
    # dvd_subtitle is a bitmap subtitle, which was always kept out of MP4
    # here. An MP4 source holds mov_text, but there this value decides
    # nothing: every use of it below also needs a container that is not MP4.
    #
    # This was a list of the codecs that fail, and every codec it did not
    # name converted into a guaranteed failure: an FLV's onTextData
    # captions, which FFmpeg reads as "text", failed every job under Prefer
    # MP4 Container, and so would DVB teletext from a TS. Text subtitles
    # reach this only with extract_text_subtitles_to_srt off, or when the
    # extraction branch cannot take them; the others whenever one is kept.
    # If converting with text subtitles is ever wanted, the way is to
    # transcode them to mov_text, not to let them through here.
    subs_block_mp4 = bool(kept_subs)

    target_container = current_container

    untimed_holds_container = (untimed_holds_container and prefer_mp4
                               and current_container != "mp4" and not subs_block_mp4)
    # Whether the chapters held a conversion the tracks allowed. Ahead of
    # the two below, whose reasons name a setting: with these chapters,
    # changing it would convert nothing.
    order_holds_container = (order_held and prefer_mp4 and video_audio_ok
                             and not subs_block_mp4)
    # Whether Dolby Vision alone held a conversion that would otherwise
    # have happened, for the reasons given below, as for those B-frames.
    dv_holds_container = (dv_held and prefer_mp4 and video_audio_ok and not subs_block_mp4
                          and not order_held)
    # The same for the tags an MP4 cannot hold, under "keep_container".
    tags_hold_container = (tags_held and prefer_mp4 and video_audio_ok
                           and not subs_block_mp4 and not dv_held and not order_held)

    dropped_tags: list[str] = []
    if (prefer_mp4 and current_container != "mp4" and video_audio_ok and not subs_block_mp4
            and not dv_held and not tags_held and not order_held):
        target_container = "mp4"
        if lost_in_mp4 and lost_tag_handling == "drop_tags":
            dropped_tags = list(lost_in_mp4)
        actions.append(Action(
            action_type="change_container",
            description=(f"Convert container: {current_container.upper()} → MP4"
                         + (f" — drops tags an MP4 cannot hold: {', '.join(dropped_tags)}"
                            if dropped_tags else "")),
            order=order,
        ))
        order += 1

    # ── A container that keeps no language tag ─────────────────────────────
    # An AVI kept as AVI (Prefer MP4 Container off, or tracks MP4 cannot
    # hold) stores no language for any stream (ffmpeg.stores_language).
    # Always Fix planned a tag for its untagged audio, the job wrote a file
    # without it, and every full scan queued it again. So nothing below
    # plans a tag for such a file: Always Fix still takes an untagged track
    # as Primary Language for keep and drop (the pre-pass above), an
    # applied Language Review answer is not written, and no Language
    # Review question is raised, as its answer could not be used. Imported
    # here, as ffmpeg imports this module.
    from app.core.ffmpeg import (keeps_dolby_vision, output_muxer, spoiled_audio,
                                 stores_language, text_subtitle_in_avi, unwritable_tracks)
    writes_language = stores_language(target_container)
    # Whether a tag was left unwritten for that reason, for the reason
    # given when nothing else is to be done.
    tag_unwritten = False

    # ── Fast-start (moov atom position) ────────────────────────────────────
    # Only relevant for files that ARE already MP4 — new MP4 outputs from a
    # container conversion above always get +faststart from the FFmpeg
    # command builder unconditionally, so we don't double-count.
    # has_faststart=False  → file confirmed missing fast-start → add it
    # has_faststart=True   → already optimised → nothing to do
    # has_faststart=None   → unknown (non-MP4, probe failed, setting off)
    #
    # has_faststart is only ever non-None when the SOURCE was already MP4
    # (see the "Detect fast-start" block that computes it, in scanner.py /
    # worker.py), which makes current_container == "mp4" below always true
    # whenever this whole expression could possibly matter — and, since
    # target_container only ever differs from current_container when
    # converting TO "mp4" (never away from it — there's no code path that
    # ever assigns anything else), checking target_container == "mp4" here
    # was always implied by current_container == "mp4" already being true.
    # Removed as a no-op condition, not a behavior change — confirmed by
    # tracing every assignment site to target_container in this file.
    needs_faststart = (
        add_faststart
        and has_faststart is False        # confirmed missing
        and current_container == "mp4"    # existing MP4 only
    )
    if needs_faststart:
        actions.append(Action(
            action_type="add_faststart",
            description="Add fast start (move moov atom to front for streaming playback)",
            order=order,
        ))
        order += 1

    # ── Language fix pass ─────────────────────────────────────────────────
    # Runs after all track decisions are finalised so we only tag tracks
    # that are actually being kept (copy_track).
    # Video tracks are intentionally skipped — players don't use video
    # language tags for track selection.
    has_language_fix    = False   # overall flag — either pass counts for should_process
    und_fixed_indices:      set[int] = set()   # tracks fixed by THIS pass specifically
    override_fixed_indices: set[int] = set()   # tracks fixed by the override pass below
    # Undefined kept tracks this pass does not tag, under always_ask or
    # always_fix — fed into the mismatch detection blocks below.
    und_flagged_audio:    set[int] = set()
    und_flagged_subtitle: set[int] = set()

    # Resolved per track type inside the loop rather than once outside it.
    # The two types have independent modes now, so a single value here
    # would make whichever type was not consulted follow the other's
    # setting — the exact coupling this split exists to remove.
    und_modes = {tt: _resolve_und_mode(settings, tt)
                 for tt in ("audio", "subtitle")}

    if any(m in ("always_fix", "always_ask") for m in und_modes.values()):
        # Primary Language is deliberately still shared: a file's untagged
        # tracks are untagged for the same reason whatever their type, and
        # two codes to keep in sync is a way to get them out of sync.
        lang_value = _primary_language(settings)

        dropped_si   = {a.stream_index for a in actions if a.action_type == "drop_track"}

        for track_type in ("audio", "subtitle"):
            und_mode = und_modes[track_type]
            if und_mode not in ("always_fix", "always_ask"):
                # This type is always_leave. `continue`, not a narrower
                # guard further down: falling through would compute
                # qualifying sets for a type the user asked to leave alone,
                # and the always_ask branch below would then flag them for
                # review.
                continue
            overrides_for_type = (
                audio_language_overrides if track_type == "audio"
                else subtitle_language_overrides
            )
            # Kept tracks of this type. "Kept" includes subtitles bound for
            # extraction: previously extracted_si was excluded here alongside
            # dropped_si, which — because extract_text_subtitles_to_srt
            # defaults to ON — emptied und_kept for essentially every text
            # subtitle and left Subtitle Language Review producing no rows at
            # all on a stock install, despite shipping a table, migration,
            # index, router and UI section.
            #
            # A dropped track genuinely has nothing to review; an extracted
            # one does. The sidecar's filename encodes the language
            # permanently and is what Plex reads, so an undefined tag is
            # exactly as worth surfacing there as on an embedded track.
            type_tracks = [
                t for t in tracks
                if t["track_type"] == track_type
                and t["stream_index"] not in dropped_si
            ]
            und_kept = [
                t for t in type_tracks
                if (t.get("language") or "und") == "und"
            ]
            if not und_kept:
                continue

            # What Always Fix tags; every other undefined kept track of the
            # type is sent for review, by Always Fix as by Always Ask. Fix
            # used to leave a track it did not tag as it was and say
            # nothing, so a file whose tracks it would not guess at was
            # never asked about either.
            #
            # Both types: the pre-pass's mapping, so keep/drop and this pass
            # agree on the tracks (_resolve_undefined_subtitle_language,
            # _resolve_undefined_audio_language). A mapped track keep/drop
            # dropped is not in und_kept, so is not tagged.
            if und_mode != "always_fix":
                tag_si: set[int] = set()
            elif track_type == "subtitle":
                tag_si = set(und_sub_language)
            else:
                tag_si = set(und_audio_language)
            qualifying = {t["stream_index"] for t in und_kept}

            for i, action in enumerate(actions):
                if (
                    action.track_type == track_type
                    and action.stream_index in qualifying
                    and action.action_type in ("copy_track", "extract_subtitle")
                ):
                    # A track with an already-pending override (the user
                    # already resolved this via Apply, possibly before a
                    # reprocess attempt that failed and hasn't updated the
                    # stored language yet) is left alone here entirely —
                    # that specific, deliberate choice takes precedence
                    # over the bulk/automatic pass either way.
                    if action.stream_index in overrides_for_type:
                        continue
                    if action.stream_index in tag_si:
                        if not writes_language:
                            # Kept as Primary Language, but not tagged: the
                            # output could not keep the tag. Not sent for
                            # review either. No subtitle is extracted here:
                            # such an output is an AVI, and one with a text
                            # subtitle inside is left alone (below).
                            tag_unwritten = True
                            continue
                        if action.action_type == "extract_subtitle":
                            # The sidecar's language lives in its filename, so
                            # fixing the tag means renaming the artifact, not
                            # setting target_language on a stream that will
                            # not exist in the output.
                            actions[i] = _relabel_extract_action(
                                action, lang_value,
                                file_info.get("path", ""), used_srt_paths,
                            )
                        else:
                            # Named in the plan, as the two-letter pass names
                            # its code: the line still shows the [und] the
                            # track has now, and the reason only says a tag
                            # is fixed, so nothing said what it becomes.
                            actions[i] = dc_replace(
                                action, target_language=lang_value,
                                description=(f"{action.description} — "
                                             f"language tag set to {lang_value}"),
                            )
                        has_language_fix = True
                        und_fixed_indices.add(action.stream_index)
                    else:   # flag for review, don't touch the track
                        if track_type == "audio":
                            und_flagged_audio.add(action.stream_index)
                        else:
                            und_flagged_subtitle.add(action.stream_index)

    # ── Audio language mismatch detection (for Audio Language Review) ───────
    # Distinct from is_manual_review above — this never blocks processing,
    # it's purely informational. Surfaced separately so a human can
    # optionally relabel a wrong-but-defined language tag (e.g. an English
    # show mistagged "dut") or confirm it's already correct (e.g. anime
    # that's genuinely, correctly Japanese) without holding up the file.
    #
    # Deliberately runs here, after the language fix pass above rather than
    # earlier alongside the audio keep/drop loop — und_flagged_audio only
    # gets its final value from that pass, so detection has to wait for it.
    #
    # Iterates every surviving track rather than assuming exactly one,
    # since a file could have "und" tracks alongside the one non-"und"
    # survivor — "und" is deliberately skipped in THIS half, handled
    # separately below via und_flagged_audio instead (which only exists
    # under always_ask). Also skips a track that already has a pending
    # override, since the override pass below will correct it — nothing
    # left to flag.
    audio_language_mismatch = None
    if not has_preferred_audio:
        for t in kept_audio:
            lang = t["language"] or "und"
            if lang != "und" and t["stream_index"] not in audio_language_overrides:
                audio_language_mismatch = {
                    "stream_index": t["stream_index"],
                    "language":     lang,
                }
                break
    # Undefined tracks, each flagged on its own. Deliberately NOT gated by
    # has_preferred_audio the way the defined-but-wrong case is: a track
    # needing a language decision is worth surfacing regardless of whether
    # some OTHER track in the same file already matches a preferred
    # language.
    #
    # The tracks the fix pass left for a person — every one of them, not
    # only the first, since the flag table holds a row per track. The fix
    # pass already skipped tracks with a pending language. None once the
    # user has confirmed this file's undefined audio correct as it is
    # (und_audio_threshold_acknowledged): that answer is about the file's
    # untagged audio, not one track. It stops the asking, not the tagging:
    # Always Fix still tags a lone track that qualifies.
    #
    # The Undefined Audio Track Threshold used to flag every untagged track
    # of a file with two or more, whatever the mode, under an origin of its
    # own. The count in the fix pass sends such a file to review under Fix
    # and Ask now, and Leave means no question; the setting is retired.
    #
    # Sorted, because these are sets and the order reaches the review page.
    undefined_audio_flags = [] if file_info.get("und_audio_threshold_acknowledged") else [
        {"stream_index": si, "origin": "undefined"}
        for si in sorted(und_flagged_audio)
    ]

    # ── Subtitle language mismatch detection (for Subtitle Language Review) ──
    # Subtitle counterpart to the und-flagging half of the block above —
    # see subtitle_language_mismatch's own docstring on ProcessingDecision
    # for why there's no defined-but-wrong-language case here the way
    # there is for audio.
    # Every flagged track, sorted — not one representative. Sorted because
    # these are sets, so iteration follows hash-table slot order, and the
    # review page would otherwise list a file's tracks in an order that
    # changed between scans.
    subtitle_language_mismatches = []
    for si in sorted(und_flagged_subtitle):
        # Carry the sidecar path when there is one, so review can rename
        # the file rather than guess at its name later. By then the track
        # has been extracted OUT of the mux, so the suffixes that shaped
        # the filename are no longer readable from the file.
        extracted_path = next(
            (a.external_path for a in actions
             if a.action_type == "extract_subtitle" and a.stream_index == si),
            None,
        )
        subtitle_language_mismatches.append({
            "stream_index": si, "language": "und",
            "extracted_path": extracted_path,
        })

    # A persisted override (audio_language_overrides / subtitle_language_
    # overrides) never expires or gets cleared once applied — it's meant
    # to survive future re-scans, same as any other override in this
    # file. That's correct and intentional right up until the correction
    # has actually succeeded, at which point the track's REAL, current
    # language (as read from the source file, via `tracks` — not
    # anything derived from the override itself) genuinely already
    # matches what the override says it should be. Both passes below
    # need to check that before reapplying anything, or they can never
    # tell the difference between "still needs correcting" and "already
    # corrected, successfully, a while ago" — confirmed directly: a
    # file that's already been through Audio Language Review keeps
    # showing up as "Correct language tag on 1 track" on every future
    # full scan, forever, even though the actual file is already right.
    current_language_by_stream = {
        t["stream_index"]: (t.get("language") or "und").strip().lower()
        for t in tracks
    }

    # ── Audio & subtitle language override passes ────────────────────────────
    # Per-track, user-directed corrections from the Audio/Subtitle Language
    # Review sections. Shared implementation in
    # _apply_language_override_pass (below analyze_file) — was two
    # separate, structurally identical blocks; see that function's
    # docstring for the full rationale, including why comparing against
    # each track's current, real language matters here.
    # Not for an output that keeps no tag: the answer would be written into
    # a file without it on every scan. It still decides keep and drop.
    if writes_language:
        override_fixed_indices.update(_apply_language_override_pass(
            actions, "audio", audio_language_overrides, current_language_by_stream,
        ))
        override_fixed_indices.update(_apply_language_override_pass(
            actions, "subtitle", subtitle_language_overrides, current_language_by_stream,
        ))
    if override_fixed_indices:
        has_language_fix = True

    # A container Remuxarr has no muxer for, one that would lose the file's
    # Dolby Vision, a phone's or camera's own recording, a Matroska whose
    # video FFmpeg cannot time, or a TS with tracks it does not name: see
    # where each is left alone, below. Their Language Review questions are
    # not raised, here or there: an answer could only come back to that same
    # decision. Nor are they for a container that keeps no tag (above).
    cannot_write = output_muxer(target_container) is None
    loses_dv = bool(dolby_vision) and not cannot_write and not keeps_dolby_vision(target_container)
    recording = file_info.get("recording_signs")
    # Written as an MP4, it would lose tags an MP4 cannot hold, and either
    # the user chose to leave such a file, or no setting lets it lose them:
    # it is an MP4 already, or the tag is the date it says it was made,
    # which a job writes back (ffmpeg.build_ffmpeg_command) and which is
    # lost all the same when FFmpeg cannot write it, as a phone video's
    # was (test_creation_date). See where it is left alone, below.
    keeps_its_date = not any(tag.lower() == "creation_time" for tag in lost_in_mp4)
    tags_left = (bool(lost_in_mp4) and target_container == "mp4"
                 and (lost_tag_handling == "leave_file" or current_container == "mp4"
                      or not keeps_its_date))
    # What it keeps that FFmpeg cannot write into an MP4 or a TS, for the file
    # left alone below. A question about one of those tracks is still asked,
    # and any other with it: named in a language that is not kept, the track
    # goes and the rest can be written.
    kept = {t["stream_index"]: (t["track_type"], t.get("codec"))
            for t in (*video_tracks, *kept_audio, *kept_subs)}
    unwritable = unwritable_tracks(target_container, kept.values())
    asked = und_flagged_audio | und_flagged_subtitle
    stays_unwritable = unwritable_tracks(
        target_container, [track for si, track in kept.items() if si not in asked])
    if (cannot_write or loses_dv or recording or tags_left or stays_unwritable
            or untimed_matroska or unlabelled_tracks or not writes_language):
        audio_language_mismatch = None
        undefined_audio_flags = []
        subtitle_language_mismatches = []

    # ── Is there anything to do? ───────────────────────────────────────────
    has_drops       = any(a.action_type == "drop_track" for a in actions)
    has_container   = any(a.action_type == "change_container" for a in actions)
    has_extract     = any(a.action_type == "extract_subtitle" for a in actions)
    has_faststart_a = any(a.action_type == "add_faststart" for a in actions)

    if not (has_drops or has_container or has_extract
            or has_faststart_a or has_language_fix):
        return ProcessingDecision(
            should_process=False,
            reason=_unchanged_reason(target_container, prefer_mp4,
                                     video_tracks[0]["codec"] if untimed_holds_container else "",
                                     tag_unwritten,
                                     dolby_vision if dv_holds_container else "",
                                     lost_in_mp4 if tags_hold_container else (),
                                     order_holds_container),
            actions=[],
            audio_language_mismatch=audio_language_mismatch,
            undefined_audio_flags=undefined_audio_flags,
        mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            subtitle_language_mismatches=subtitle_language_mismatches,
            source_already_faststart=has_faststart is True,
            faststart_enabled=add_faststart,
        )

    # ── A phone's or camera's own recording ────────────────────────────────
    # Left as it is, whatever the settings say: nothing above or below
    # this can turn it into a job. Remuxarr is for downloaded media, the
    # user's call (PARKED 45), and a job costs a recording what a download
    # does not have: an iPhone video's metadata tracks, which no revert
    # point could hold either, a phone's device tags, the camera's brand
    # (probe.recording_signs, which says what marks one). The reason goes
    # in History.
    if recording:
        return ProcessingDecision(
            should_process=False,
            reason=("This looks like a phone's or camera's own recording "
                    f"({recording.replace(',', ', ')}), so it is left as it is."),
            actions=[],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── A container Remuxarr cannot write ──────────────────────────────────
    # The command builder refuses one it has no muxer for rather than guess
    # (ffmpeg.build_ffmpeg_command), so a job here could only fail. An FLV
    # kept as FLV was queued for a language fix, failed before FFmpeg ran,
    # and every full scan queued it again. A muxer would not help: FLV
    # stores no language tag, so the fix would rewrite the file without it
    # and be queued again all the same. Left as it is instead, with the
    # reason in History. Dolby Vision kept from MP4 (above) can leave a
    # file here too, and the reason then names that setting as well.
    off = (([mark("Prefer MP4 Container")] if not prefer_mp4 else [])
           + ([mark("Convert Dolby Vision Files to MP4")]
              if dolby_vision and not convert_dv else []))
    turn_on = f"Turn on {' and '.join(off)} to convert it."
    if cannot_write:
        name = target_container.upper()
        return ProcessingDecision(
            should_process=False,
            reason=(f"Remuxarr cannot write {name} files, so this one is left as "
                    f"it is. {turn_on}" if not prefer_mp4 or dv_holds_container else
                    f"Remuxarr cannot write {name} files, and this one's tracks "
                    "cannot go into MP4, so it is left as it is."),
            actions=[],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── A container that would lose the file's Dolby Vision ───────────────
    # FFmpeg reads a TS's Dolby Vision descriptor but writes none
    # (ffmpeg.keeps_dolby_vision), so a job keeping a Dolby Vision TS as TS
    # lost its record: the staging check refused it (worker._lost_tags_error)
    # and every scan queued it again. Left as it is instead, as above, with
    # the settings that would convert it named, or why they would not.
    if loses_dv:
        name = target_container.upper()
        return ProcessingDecision(
            should_process=False,
            reason=(f"Remuxarr cannot keep Dolby Vision in a {name} file, so this "
                    f"one is left as it is. {turn_on}"
                    if video_audio_ok and not subs_block_mp4 else
                    f"Remuxarr cannot keep Dolby Vision in a {name} file, and this "
                    "one's tracks cannot go into MP4, so it is left as it is."),
            actions=[],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── A track FFmpeg cannot write into an MP4 or a TS ───────────────────
    # Only a file that is one already can have such a track here: nothing is
    # converted with one (_video_audio_mp4_compatible, subs_block_mp4). A job
    # on such an MP4 could only fail, whatever it was for, and one on such a TS
    # lost the track and counted as a success (ffmpeg.unwritable_tracks).
    # Left as it is instead. Dropping the track would let the job run, and lose
    # it for good: a Matroska sidecar takes no closed captions and no LPCM, and
    # neither container could be given the track back. One whose language is not
    # kept, or a PGS subtitle the user chose to remove, is dropped above, as any
    # track is, and does not count here. One whose language is not known
    # is asked about, as the answer can be what drops it. Nothing is extracted
    # while the file waits for that, so no question names a subtitle file: one
    # with that name would be the user's own, and an answer would rename it.
    if unwritable:
        return ProcessingDecision(
            should_process=False,
            reason=f"FFmpeg cannot write {unwritable}, so this one is left as it is.",
            actions=[],
            audio_language_mismatch=audio_language_mismatch,
            undefined_audio_flags=undefined_audio_flags,
            subtitle_language_mismatches=[
                {**asked_about, "extracted_path": None}
                for asked_about in subtitle_language_mismatches],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── A TS with a Blu-ray's tracks that nothing in it names ─────────────
    # An earlier version wrote them back so, tracks its user had chosen to
    # keep, and the film's next job took them out for good, whatever it was
    # for (unlabelled_tracks.py). They are in no list of tracks, so no setting
    # and no answer is about them. Left as it is instead, which AC3 Forge need
    # not do: it copies every track, and these come out as they were.
    if unlabelled_tracks:
        return ProcessingDecision(
            should_process=False,
            reason=(f"This file holds {unlabelled_tracks} without a label, as an earlier version "
                    "of Remuxarr could leave them. A job would remove them for good, so this one "
                    "is left as it is."),
            actions=[],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── A Matroska whose video FFmpeg cannot time ─────────────────────────
    # Made from an AVI by mkvmerge, it does not say when each frame is shown
    # (mkvtoolnix.stored_as_in_avi). FFmpeg works that out for most
    # (ffmpeg.times_to_generate), but not where B-frames are packed, nor for
    # H.264 or HEVC with any. An MP4 of one had them timed in the wrong order
    # (above), and a job that kept it a Matroska failed, as FFmpeg writes none
    # without the times. Left as it is instead.
    #
    # mkvmerge can write one, and did where the file held something FFmpeg
    # drops (ffmpeg.plan_mkvmerge). With packed B-frames the revert then
    # failed, as that goes through FFmpeg. H.264 came out right and could be
    # reverted, and is left as well now: such files are few, and whether
    # mkvmerge can write a job is not known until the job runs.
    if untimed_matroska:
        return ProcessingDecision(
            should_process=False,
            reason=f"{untimed_video(video_tracks[0]['codec'])}, so this one is left as it is.",
            actions=[],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── An AVI with a text subtitle inside ────────────────────────────────
    # FFmpeg can misread the start of one, and cannot write the subtitle back
    # (ffmpeg.text_subtitle_in_avi). A job extracted the subtitle and saved
    # the film as it had been read, with ten seconds of wrong pictures in the
    # one measured, and the revert that should have given back the original
    # failed every time. Left as it is instead, whatever it would become. The
    # subtitle could be extracted without a rewrite, but is not: a file is
    # left alone or processed as a whole.
    if text_subtitle_in_avi(current_container, [t.get("codec") for t in tracks
                                                if t.get("track_type") == "subtitle"]):
        return ProcessingDecision(
            should_process=False,
            reason=("This AVI has a text subtitle inside. FFmpeg can misread the start of "
                    "such a file and cannot write one back, so it is left as it is."),
            actions=[],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── An AVI whose sound a copy would spoil ─────────────────────────────
    # FFmpeg cannot copy AAC, DTS, FLAC or Vorbis from one AVI into another
    # at the right times (ffmpeg.spoiled_audio). A job on such an AVI that
    # stayed AVI, as one that takes out a DivX subtitle can, reported
    # success, and players that read files with FFmpeg then had broken sound.
    # Left as it is instead, the subtitle included. Prefer MP4 Container is
    # named only where it alone keeps the file from MP4, which is written at
    # the right times.
    spoiled = spoiled_audio(target_container, kept_audio)
    if spoiled:
        only_the_setting = (not prefer_mp4 and video_audio_ok and not subs_block_mp4
                            and not lost_in_mp4)
        return ProcessingDecision(
            should_process=False,
            reason=(f"FFmpeg cannot copy {' or '.join(spoiled)} sound from one AVI into "
                    "another at the right times, so this one is left as it is."
                    + (f" {turn_on}" if only_the_setting else "")),
            actions=[],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── Tags an MP4 cannot hold ────────────────────────────────────────────
    # A job writing this file as an MP4 would lose some of its own tags
    # (probe.mp4_lost_tags), and the staging check would refuse it after
    # the whole job had run (worker._lost_tags_error): issue #67's
    # Matroska, with an IMDB tag, was refused every conversion that way,
    # and held back by every scan after. Left as it is instead, with the
    # tags named in History, when the user chose that; always for a file
    # already MP4, as what is lost there cannot be written back by a revert
    # either, a revert writing an MP4 the same way (an iTunes-tagged file's
    # tags are put back by both: itunes_tags); and always when the date the
    # file says it was made is among them, which no setting lets a job
    # drop (a phone video gave one FFmpeg could not read,
    # test_creation_date).
    if tags_left:
        names = ", ".join(lost_in_mp4)
        if current_container == "mp4":
            reason = (f"Rewriting this MP4 would lose its own tags {names}, which "
                      "FFmpeg cannot write into an MP4, so it is left as it is.")
        else:
            reason = (f"FFmpeg cannot write this file's own tags {names} into an "
                      "MP4, so it is left as it is. " + mark("Tags an MP4 Can't Hold")
                      + " can "
                      + ("convert it without them or keep its container instead."
                         if keeps_its_date else "keep its container instead."))
        return ProcessingDecision(
            should_process=False,
            reason=reason,
            actions=[],
            mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
            faststart_enabled=add_faststart,
        )

    # ── Two-letter tags, written in full ─────────────────────────────────
    # Only for a file being processed anyway: a two-letter tag in Matroska
    # is understood now that every comparison goes through canonical(), and
    # queueing a job for the tag alone would touch every such file in a
    # library. A track already being retagged keeps that tag.
    retagged = 0
    for i, action in enumerate(actions):
        if (action.action_type == "copy_track"
                and action.stream_index in two_letter_tags
                and not action.target_language):
            code = two_letter_tags[action.stream_index]
            actions[i] = dc_replace(
                action, target_language=code,
                description=f"{action.description} — language tag written as {code}",
            )
            retagged += 1

    # ── Build human-readable reason ────────────────────────────────────────
    parts: list[str] = []
    if has_drops:
        n_audio = sum(1 for a in actions
                      if a.action_type == "drop_track" and a.track_type == "audio")
        n_sub   = sum(1 for a in actions
                      if a.action_type == "drop_track" and a.track_type == "subtitle")
        n_cover = sum(1 for a in actions
                      if a.action_type == "drop_track" and a.track_type == "cover")
        if n_audio: parts.append(f"Remove {n_audio} audio track{'s' if n_audio > 1 else ''}")
        if n_sub:   parts.append(f"Remove {n_sub} subtitle track{'s' if n_sub > 1 else ''}")
        if n_cover: parts.append("Remove cover art" if n_cover == 1 else f"Remove {n_cover} cover images")
    if has_container:
        parts.append(f"Convert {current_container.upper()} → MP4"
                     + (f", dropping tags an MP4 cannot hold ({', '.join(dropped_tags)})"
                        if dropped_tags else ""))
    if has_extract:
        n = sum(1 for a in actions if a.action_type == "extract_subtitle")
        parts.append(f"Extract {n} subtitle{'s' if n > 1 else ''} to external SRT")
    if has_faststart_a:
        parts.append("Add fast start (web-optimised streaming)")
    if und_fixed_indices:
        n = len(und_fixed_indices)
        parts.append(f"Fix undefined language tag{'s' if n > 1 else ''} on {n} track{'s' if n > 1 else ''}")
    if override_fixed_indices:
        n = len(override_fixed_indices)
        parts.append(f"Correct language tag{'s' if n > 1 else ''} on {n} track{'s' if n > 1 else ''}")
    if retagged:
        parts.append(f"Write the three-letter language code on {retagged} "
                     f"track{'s' if retagged > 1 else ''} tagged with two letters")

    return ProcessingDecision(
        should_process=True,
        reason="; ".join(parts),
        actions=actions,
        target_container=target_container,
        source_container=current_container,
        audio_language_mismatch=audio_language_mismatch,
        undefined_audio_flags=undefined_audio_flags,
        mp4_blocked_beyond_subtitles=mp4_blocked_beyond_subtitles,
        dropped_tags=dropped_tags,
        subtitle_language_mismatches=subtitle_language_mismatches,
        source_already_faststart=has_faststart is True,
        faststart_enabled=add_faststart,
        preferred_languages=preferred_languages(settings),
    )


# ── Internal helpers ───────────────────────────────────────────────────────────

def _apply_language_override_pass(
    actions: list[Action],
    track_type: str,
    overrides: dict[int, str] | None,
    current_language_by_stream: dict[int, str],
) -> set[int]:
    """
    Shared implementation for the audio and subtitle language override
    passes in analyze_file — previously two separate, structurally
    identical blocks (one built by directly mirroring the other),
    differing only in which track_type/overrides dict to consult.

    Per-track, user-directed corrections from the Audio/Subtitle
    Language Review sections — distinct from the bulk fix_undefined_
    language pass, which only ever touches "und" tracks. Audio
    additionally handles the DEFINED-but-WRONG case (e.g. an English
    show whose only audio track is mistagged "dut"); subtitle only ever
    resolves an undefined tag — see subtitle_language_mismatch's own
    docstring on ProcessingDecision for why there's no defined-but-wrong
    subtitle case the way there is for audio.

    Only ever applies to a track that's still present as a copy
    at this point. The `action_type == "copy_track"`
    guard below is what enforces this: a track that got dropped
    (drop_track action) or extracted to an external .srt
    (extract_subtitle action) simply isn't a copy, so it's
    skipped — a no-op for it, the correct and safe outcome rather than an
    error. (A previous explicit `stream_index not in dropped_si` set was
    redundant with this guard — a stream has exactly one action, so a
    dropped stream can never also be a copy — and was removed.)

    Compares the override against each track's real, current language
    (current_language_by_stream, derived from the source file via
    `tracks` — never from the override itself) and skips reapplying it
    once they already match. An override persists indefinitely once
    set, by design, meant to survive future re-scans — but without this
    check it would keep reapplying itself, and keep counting toward
    has_language_fix, forever, even long after the correction had
    already succeeded. Confirmed as a real, reported bug: a file
    already corrected through Audio Language Review kept showing
    "Correct language tag on 1 track" and getting reprocessed on every
    subsequent full scan.

    Mutates `actions` in place, matching every other pass in
    analyze_file. Returns the set of stream_indices actually relabeled,
    for the caller to fold into has_language_fix / override_fixed_indices.
    """
    fixed_indices: set[int] = set()
    if not overrides:
        return fixed_indices

    for i, action in enumerate(actions):
        override_lang = (overrides.get(action.stream_index) or "").strip().lower()
        if (
            action.track_type == track_type
            and action.stream_index in overrides
            and action.action_type == "copy_track"
            and current_language_by_stream.get(action.stream_index) != override_lang
        ):
            # Named in the plan, as the undefined-tag pass names its tag:
            # the line shows the tag being corrected, and the reason only
            # says that one is.
            actions[i] = dc_replace(
                action, target_language=override_lang,
                description=(f"{action.description} — "
                             f"language tag set to {override_lang}"),
            )
            fixed_indices.add(action.stream_index)

    return fixed_indices


def _unchanged_reason(target_container: str, prefer_mp4: bool,
                      untimed: str, tag_unwritten: bool, dolby_vision: str = "",
                      held_tags=(), ordered_chapters: bool = False) -> str:
    """
    The reason given when a file is left as it is: what kept it from MP4,
    and a language tag its container could not keep, when either is so.
    untimed is the video's codec when B-frames an MP4 would show at the
    wrong times (has_untimed_bframes) alone kept it from MP4, "" otherwise.
    dolby_vision is MediaFile.dolby_vision's profiles when Dolby Vision
    alone kept it from MP4, "" otherwise. held_tags are the file's own tags
    an MP4 cannot hold, when they alone kept it from MP4 under
    mp4_lost_tag_handling "keep_container". ordered_chapters is whether
    chapters that set the order it plays in kept it from MP4.
    """
    if not (untimed or tag_unwritten or dolby_vision or held_tags or ordered_chapters):
        return "File already meets all configured criteria — no changes needed."
    name = target_container.upper()
    parts = []
    if ordered_chapters:
        parts.append("Its chapters set the order it plays in, which an MP4 cannot hold, "
                     f"so it stays {name}.")
    if held_tags:
        parts.append(f"FFmpeg cannot write its own tags {', '.join(held_tags)} into "
                     f"an MP4, so it stays {name}, as "
                     + mark("Tags an MP4 Can't Hold") + " says.")
    named = UNTIMED_IN_WMV if target_container == "wmv" else UNTIMED_IN_AVI
    if untimed in named:
        why = {"wmv": "FFmpeg cannot tell from a WMV when each frame is shown",
               "avi": "an AVI does not record when each frame is shown",
               "mkv": "this MKV does not record when each frame is shown"}[target_container]
        parts.append(f"Its {named[untimed]} video has B-frames, and {why}, so it cannot "
                     f"be converted to MP4 correctly and stays {name}.")
    elif untimed:
        parts.append(f"Its video stores B-frames packed, the way some DivX and Xvid "
                     f"encoders did, which cannot be converted to MP4 correctly, so it "
                     f"stays {name}.")
    if dolby_vision:
        parts.append(f"Its video is {_dolby_vision_name(dolby_vision)}, so it stays "
                     f"{name}. Turn on {mark('Convert Dolby Vision Files to MP4')} "
                     "to convert it.")
    if tag_unwritten:
        tags = f"{name} files cannot store language tags, so this one's are left as they are."
        if not (untimed or dolby_vision or held_tags):
            tags += (f" Turn on {mark('Prefer MP4 Container')} to convert it."
                     if not prefer_mp4 else
                     " Its tracks cannot go into MP4.")
        parts.append(tags)
    return " ".join(parts)


def untimed_video(codec: str) -> str:
    """
    Why a Matroska whose film is stored as in an AVI, with B-frames FFmpeg
    cannot time, is left as it is: the start of a sentence, for the reason
    analyze_file gives and for AC3 Forge's refusal (forge.add_refusal).
    """
    if codec in UNTIMED_IN_AVI:
        return (f"FFmpeg cannot copy this file's {UNTIMED_IN_AVI[codec]} video at the right "
                "times, as it has B-frames and the file does not record when each frame is shown")
    return ("FFmpeg cannot copy this file's video at the right times, as its B-frames are "
            "packed, the way some DivX and Xvid encoders stored them")


def _dolby_vision_name(profiles: str) -> str:
    """
    "Dolby Vision (Profile 5)" from MediaFile.dolby_vision's "5", naming
    each profile once. It holds no "?" here: only an MP4 or QuickTime file
    has a stream marked by its sample entry alone, and neither is held.
    """
    named = list(dict.fromkeys(profiles.split(",")))
    if len(named) == 1:
        return f"Dolby Vision (Profile {named[0]})"
    return f"Dolby Vision (Profiles {', '.join(named[:-1])} and {named[-1]})"


def dropped_covers(decision: ProcessingDecision) -> set[int]:
    """The covers a plan drops, by stream index. The only reason a job ever
    leaves a video track out: a drop of any other type never takes the
    film (mkvtoolnix.kept_track_ids, ffmpeg.build_ffmpeg_command)."""
    return {a.stream_index for a in decision.actions
            if a.action_type == "drop_track" and a.track_type == "cover"}


def _video_audio_mp4_compatible(
    video_tracks: list[dict],
    kept_audio:   list[dict],
) -> bool:
    """Return True only if every video/audio track is MP4-compatible."""
    for t in video_tracks:
        if (t.get("codec") or "").lower() not in MP4_COMPATIBLE_VIDEO:
            logger.debug("MP4 blocked by video codec: %s", t.get("codec"))
            return False

    for t in kept_audio:
        codec = (t.get("codec") or "").lower()
        # Plain membership check — no transcoding happens here. AC3 is
        # simply already MP4-compatible in its own right; nothing about
        # this check involves converting one codec into another.
        if codec not in MP4_COMPATIBLE_AUDIO:
            logger.debug("MP4 blocked by audio codec: %s", codec)
            return False

    return True


def _relabel_extract_action(
    action,
    new_lang:   str,
    media_path: str,
    used_paths: set[str],
):
    """
    Return a copy of an extract_subtitle action retagged to `new_lang`, with
    its sidecar path rebuilt to match.

    An extracted subtitle carries its language in the FILENAME — that is how
    Plex identifies it — so "fix the undefined language tag" means renaming
    the artifact. Setting target_language would do nothing: the stream is not
    in the output at all.

    The old path is discharged from `used_paths` before the new one is built,
    so the rename cannot collide with the name it is replacing and pick up a
    spurious number.

    is_sdh and is_dub are read off the action, not recovered from the path.
    They were re-derived by testing for ".sdh."/".dub." in external_path,
    which begins with the MEDIA file's stem — so Show.dub.S01E01.mkv gave
    every subtitle it owned a .dub tag on the way through here.
    """
    used_paths.discard(action.external_path)
    new_path = _build_srt_path(
        media_path, new_lang,
        action.is_forced or False,
        action.is_sdh,
        action.is_dub,
        used_paths,
    )
    used_paths.add(new_path)
    # The bracketed tag in the description is built from the same srt_lang
    # that becomes action.language, so retagging the action has to retag the
    # text as well. Rebuilding only the filename half left the row reading
    # "Extract subtitle [und] ... to external SRT: Movie.en.srt" — a
    # self-contradicting line in the one panel a user checks to see what is
    # about to happen to a file, and the language shown there was the stale
    # half. Replacing the old tag rather than reformatting the whole prefix
    # keeps the codec and stream number exactly as the builder wrote them.
    prefix = action.description.split(" to external SRT:")[0]
    if action.language:
        prefix = prefix.replace(f"[{action.language}]", f"[{new_lang}]", 1)
    return dc_replace(
        action,
        language=new_lang,
        external_path=new_path,
        description=f"{prefix} to external SRT: {Path(new_path).name}",
    )


def _build_srt_path(
    media_path: str,
    language:   str,
    is_forced:  bool,
    is_sdh:     bool,
    is_dub:     bool,
    used_paths: set[str],
    language_ietf: str | None = None,
) -> str:
    """
    Build the external SRT sidecar path following Plex's naming convention:

        Over Your Dead Body (2026).en.srt
        Over Your Dead Body (2026).en.forced.srt
        Over Your Dead Body (2026).en.sdh.srt
        Over Your Dead Body (2026).dubtitle.en.srt

    The language is named by its 2-letter ISO 639-1 code where it has one
    ("eng" → "en", langcodes.two_letter), and by its 3-letter code where it
    does not ("und", "fil"). Plex reads both. Latin American Spanish and the
    two Chinese scripts are named as such (es-419, zh-Hans, zh-Hant) when
    language_ietf, the track's own BCP 47 language, says so: see
    langcodes.srt_name_code.

    SDH and Dubtitle tracks each get a word of their own so a file with all
    three subtitle types produces three separate, clearly-named SRT files
    rather than falling back to numeric disambiguation.

    If the resulting path is still in use after applying all flags
    (e.g. two plain English subtitle tracks with no distinguishing flags,
    or, under existing_srt_handling="keep_both", a file already in the
    folder), it is numbered: Movie.2.en.srt, Movie.3.en.srt, ... The number
    goes before the language: see sidecar_names.numbered_form.
    """
    p = Path(media_path)
    parts = [p.stem]
    # Only said when the track isn't already distinguished by .forced or
    # .sdh.  Forced and SDH tracks serve a specific purpose that's more
    # important than the dub/sub distinction; combining the two adds noise
    # without benefit.
    #
    # Before the language and in full, where it was Movie.en.dub.srt: of the
    # words after the code Sonarr and Radarr know only a few flags, forced and
    # sdh among them. They took "dub" for a three-letter code no language has,
    # so the subtitle had none, whatever the video was called. In front, "dub"
    # would still be read as a second code and left out of the name by their
    # Rename Files; a longer word is a title, which they keep
    # (LanguageParser.cs at Sonarr bc54afb, and its tests' mytitle.en.ass).
    # Plex shows the language (the user's server, 2026-12).
    if is_dub and not is_forced and not is_sdh:
        parts.append("dubtitle")
    parts.append(srt_name_code(language, language_ietf, p.stem))
    if is_forced:
        parts.append("forced")
    if is_sdh:
        parts.append("sdh")
    plain = str(p.parent / (".".join(parts) + ".srt"))

    # Compared without case: on a share that ignores it, Movie.EN.srt is the
    # file Movie.en.srt would overwrite. Where case does count this only ever
    # numbers past a name that differed by case alone, which costs nothing.
    taken = {p.casefold() for p in used_paths}

    candidate, n = plain, 2
    while candidate.casefold() in taken:
        candidate = numbered_form(plain, media_path, n)
        n += 1
    return candidate
