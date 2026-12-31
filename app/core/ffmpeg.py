"""
FFmpeg command builder and async executor.

build_ffmpeg_command()       — pure function, returns argv for the main remux
execute_ffmpeg()              — runs the main remux, streams progress via async callback
build_extract_subtitle_command() — pure function, argv for one SRT extraction
execute_subtitle_extraction()    — runs a single subtitle extraction to a sidecar .srt
determine_output_path()       — decides where to write the output file
"""

import asyncio
import logging
import os
import re
import shutil
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from app.config import settings as app_settings
from app.core import itunes_tags, mkvtoolnix
from app.core.decision import ProcessingDecision, dropped_covers
from app.core.probe import (MP4_DATA_ENTRIES, QUICKTIME_BRAND, UNTIMED_IN_AVI, DolbyVision,
                            ProbeError, dolby_vision, is_packed_divx, probe_file)
from app.core.probe import creation_time as source_creation_time
from app.core.subprocess_runner import (
    STAGING_ACTION,
    StagedOutput,
    cleanup_temp_file,
    parse_out_time_seconds,
    probe_duration,
    read_tracks,
    run_staged_subprocess,
    staging_percent,
    subprocess_percent,
    unread_input,
)

logger = logging.getLogger(__name__)


# ── Data classes ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CoverStream:
    """A Matroska cover image as ffprobe reports it; see find_matroska_covers."""
    index: int
    filename: str
    mimetype: str


@dataclass(frozen=True)
class CoverArt:
    """
    A Matroska cover image copied out of the source to be attached again.
    See _prepare_extra_streams for why. ordinal is its place among the output's
    attachments, which is what -metadata:s:t:N addresses; stream_index is
    the source stream it came from, which AC3 Forge leaves out of its copy.
    """
    path: str
    filename: str
    mimetype: str
    ordinal: int
    stream_index: int


@dataclass
class FFmpegProgress:
    # Only what the UI reads. It also carried the seconds processed and
    # FFmpeg's speed figure, and job_progress sent the speed, but no screen
    # has ever shown either.
    percent: float  # 0–100
    current_action: str  # human label shown in the UI


def _staging_progress(
    progress_callback: Callable[[FFmpegProgress], Awaitable[None]] | None,
) -> Callable[[float], Awaitable[None]] | None:
    """
    Adapt run_staged_subprocess's 0.0-1.0 staging fraction to FFmpegProgress.

    The split itself lives in subprocess_runner, with the staging it
    describes; this only puts it in the dataclass the remux pipeline's
    callers expect. forge.py has a near-identical function for the same
    reason, and the two are not shared: ForgeProgress is a different
    dataclass with a differently named label field.

    Returns None when there is no callback to feed, which also keeps the
    runner from measuring a copy nobody is watching.
    """
    if progress_callback is None:
        return None

    async def on_staging(fraction: float) -> None:
        await progress_callback(
            FFmpegProgress(
                percent=staging_percent(fraction),
                current_action=STAGING_ACTION,
            )
        )

    return on_staging


@dataclass
class FFmpegResult:
    success: bool
    output_path: str | None
    error: str | None
    output_size: int | None


@dataclass
class ExtractionResult:
    success: bool
    output_path: str | None
    error: str | None


# ── Command builder — main remux ────────────────────────────────────────────────


# A codec tag a restore writes back into an AVI or a WMV
# (build_restore_command).
_FOURCC = re.compile(r"[0-9A-Za-z]{4}")

# The filters that put start codes back into video an MP4 held.
_START_CODE_FILTERS = {"h264": "h264_mp4toannexb", "hevc": "hevc_mp4toannexb"}


def _start_code_filter(stream: dict) -> str | None:
    """
    The filter that gives one video stream of a revert manifest the start
    codes its original had, or None when it had none or is another codec.

    H.264 and HEVC are stored in one of two ways: each unit behind a start
    code, as an AVI or a WMV usually has them, or behind its length, as an
    MP4 does. A conversion to MP4 changes the first into the second, and a
    copy back leaves it so. FFmpeg refuses the MP4's way in an AVI only
    under the tag H264. Under any other it writes the file: HEVC tagged H265
    came back as one broken frame, and HEVC in a WMV could not be read.

    ffprobe tells the two ways apart for H.264 (is_avc). For HEVC, and for a
    point recorded before that was kept, the tag has to: avc1, hvc1 and hev1
    are what FFmpeg gives a stream it copies from an MP4, whose way it
    keeps. A stream already with start codes passes through unchanged.
    """
    codec, tag, is_avc = stream.get("codec"), stream.get("codec_tag"), stream.get("is_avc")
    if tag == "H264" or is_avc is None:
        starts = tag not in ("avc1", "hvc1", "hev1")
    else:
        starts = is_avc == "false"
    return _START_CODE_FILTERS.get(codec) if starts else None


# Normalised container name (probe._normalise_container) → FFmpeg muxer.
#
# Module-level rather than function-local so build_restore_command shares
# the one table: a revert writes the ORIGINAL container back, and a second
# copy of this map is a second place for the mkv/webm trap below to be got
# wrong.
_CONTAINER_FORMAT = {
    "mkv": "matroska",
    "mp4": "mp4",
    "avi": "avi",
    # No "m2ts" entry — _normalise_container (probe.py) can never
    # actually produce it: every real .m2ts file's ffprobe format_name
    # contains "mpegts", which the "ts" branch there always matches
    # first, before any fallback path could return "m2ts" literally.
    # Confirmed directly, including during the real .m2ts investigation
    # for F-B2 earlier — genuinely unreachable, not just unlikely.
    "ts": "mpegts",
    "wmv": "asf",
    # "webm" and "mov" are unreachable defensive keys, kept for
    # intent (matching probe.py's annotated copy): _normalise_container
    # can never return "webm" (its format_name always contains
    # "matroska", matched first) and maps "mov"→"mp4", and
    # target_container is only ever the file's own normalised container
    # or "mp4" — so it is never either value. Nothing reaches these; they
    # just document the intended format if that ever changes.
    "webm": "webm",
    "mov": "mov",
}


# Muxers that keep no language for a stream. FFmpeg's AVI muxer writes 0 in
# every stream header's language field and its demuxer skips that field
# (libavformat/avienc.c line 393, avidec.c line 682, FFmpeg 8.1.3); only an
# XSUB subtitle's language goes into its stream name, which is read back
# as a title. FLV keeps none either, but has no muxer here at all.
_NO_LANGUAGE_MUXERS = frozenset({"avi"})


def stores_language(container: str | None) -> bool:
    """
    Whether a file written as `container` keeps a language tag, so that a
    tag Remuxarr writes is still there on the next scan. A container with
    no muxer counts as keeping one: it is not written at all
    (decision.analyze_file leaves such a file alone).
    """
    return output_muxer(container) not in _NO_LANGUAGE_MUXERS

def text_subtitle_in_avi(container: str | None, subtitle_codecs: Iterable[str | None]) -> bool:
    """
    Whether a file of this container is an AVI with a text subtitle inside,
    given the codecs of its subtitles.

    AVI-Mux GUI stores a whole SRT or SSA file in one piece of an AVI, and
    FFmpeg reads it as a subtitle stream. It can write none back: its AVI
    muxer takes a DivX bitmap (XSUB) and no other (avi_write_header,
    libavformat/avienc.c, FFmpeg 8.1.3). And it can misread the film: with
    that one piece near the start, FFmpeg takes the file for one whose
    streams are not interleaved (guess_ni_flag, libavformat/avidec.c), and
    then misread the second packet of a stream. On 12 s of x264 every picture
    up to the next keyframe came out wrong, 249 of 288, and a job wrote that
    into the new file. With the subtitle further in, the film was read right.

    Any codec but xsub counts: text FFmpeg cannot name is no more written
    back than text it can.
    """
    return output_muxer(container) == "avi" and any(c != "xsub" for c in subtitle_codecs)


# Sound whose times FFmpeg spoils when it copies it from one AVI into
# another, by the name shown for each. The copy takes the block size from the
# source's audio format (nBlockAlign) and writes it as the size of one sample
# (dwSampleSize), and readers then time the sound by counting its bytes
# (ff_parse_specific_params, libavformat/riffenc.c, FFmpeg 8.1.3). FFmpeg
# leaves it out for AC3 and most MP3 (streamcopy_init,
# fftools/ffmpeg_mux_init.c) and for no other, and its command line has no
# option that does. MP2, PCM and WMA come out right all the same, as their
# blocks are of one size. Measured on 60 s of sound: AAC came out 13 s long,
# Vorbis 4 and FLAC 226. DTS came out 58.9 s long, as FFmpeg writes 1536 kb/s
# for frames that hold 1509. mpv, which reads files with FFmpeg, played the
# AAC in pieces and then nothing; VLC, which reads an AVI itself, played it
# right. In an MP4 made from an AVI the AAC is right.
_SPOILED_IN_AVI = {"aac": "AAC", "dts": "DTS", "flac": "FLAC", "vorbis": "Vorbis"}


def spoiled_audio(container: str | None, audio: Sequence[dict]) -> list[str]:
    """
    The kinds of sound in `audio` whose times a job writing `container` would
    spoil, each named once (_SPOILED_IN_AVI). A job writes an AVI only from
    an AVI. A revert is not asked: it writes one from the MP4 a job made of
    it, whose AAC has no block size to copy, and it comes out right.
    """
    if output_muxer(container) != "avi":
        return []
    codecs = {(t.get("codec") or "").lower() for t in audio}
    return [name for codec, name in _SPOILED_IN_AVI.items() if codec in codecs]


# The muxers that write a Dolby Vision configuration record: Matroska's
# always, and the MP4 muxer when asked (dolby_vision_args). FFmpeg's MPEG-TS
# demuxer reads a Dolby Vision descriptor, but its muxer writes none, and
# AVI and ASF have no place for one.
_DOVI_MUXERS = frozenset({"matroska", "mp4"})


def keeps_dolby_vision(container: str | None) -> bool:
    """
    Whether a file written as `container` keeps its Dolby Vision record
    (decision.analyze_file leaves alone a file that would not). An MP4 that
    is a QuickTime movie is written by the QuickTime muxer, which writes no
    record either, but such a file is a recording and never processed
    (probe.recording_signs).
    """
    return output_muxer(container) in _DOVI_MUXERS


def output_muxer(container: str | None, quicktime: bool = False) -> str | None:
    """
    The FFmpeg muxer that writes `container`, or None for one this does
    not know.

    quicktime says the file being written is a QuickTime movie and stays
    one (probe.is_quicktime: its major brand is "qt  "). Its container
    normalises to "mp4", but FFmpeg's MP4 muxer turned a QuickTime file
    into an MP4 under its .mov name: the brand became "isom", PCM audio's
    "sowt" sample entry became the ISO "ipcm" that many players cannot
    play, and the video gained an "und" language. The QuickTime muxer
    keeps all three, so a revert gives the original back. Both muxers are
    libavformat/movenc.c, so -movflags and the rest apply alike.
    """
    fmt = _CONTAINER_FORMAT.get(container)
    return "mov" if quicktime and fmt == "mp4" else fmt


# The video, audio and subtitle codecs FFmpeg's MP4 muxer has a tag for, by
# the names ffprobe gives them (codec_mp4_tags, libavformat/movenc.c, FFmpeg
# 8.1.3). Copying any other into an MP4 fails when the header is written:
# "Could not find tag for codec eia_608 in stream #2, codec not currently
# supported in container".
MP4_CODECS = frozenset({
    "h264", "hevc", "mpeg4", "mpeg2video", "mpeg1video", "av1", "vp9", "vvc", "evc", "avs3",
    "apv", "vc1", "dirac", "tscc2", "ffv1", "mjpeg", "png", "jpeg2000",
    "aac", "ac3", "eac3", "mp3", "mp2", "alac", "flac", "opus", "vorbis", "dts", "truehd",
    "mp4als", "mpegh_3d_audio", "qcelp", "evrc",
    "pcm_s16be", "pcm_s16le", "pcm_s24be", "pcm_s24le", "pcm_s32be", "pcm_s32le",
    "pcm_f32be", "pcm_f32le", "pcm_f64be", "pcm_f64le",
    "mov_text", "ttml", "dvd_subtitle",
})


# And those its TS muxer writes so that they can be read again
# (get_dvb_stream_type and mpegts_write_pmt, libavformat/mpegtsenc.c, the same
# release). Copying any other into a TS does not fail. FFmpeg writes it as data
# of no known kind, warns that it "is muxed as a private data stream and may not
# be recognized upon reading", and exits 0. Of what it reads from a TS
# (libavformat/mpegts.c), that is a Blu-ray's PGS and text subtitles and its
# LPCM sound, AC-4, JPEG 2000, JPEG XS and LCEVC.
#
# Its muxer has a mode for the Blu-ray kind of TS (mpegts_m2ts_mode), which
# writes the first three. It is not used: a film with TrueHD sound then shows an
# AC3 track with nothing in it, and the next copy of that film fails.
TS_CODECS = frozenset({
    "mpeg1video", "mpeg2video", "mpeg4", "h264", "hevc", "vvc", "cavs", "avs2", "avs3",
    "dirac", "vc1",
    "mp2", "mp3", "aac", "aac_latm", "ac3", "eac3", "dts", "truehd", "opus", "s302m",
    "dvb_subtitle", "dvb_teletext", "arib_caption",
})

# The two by the names the rest of the app gives the containers.
WRITABLE_CODECS = {"mp4": MP4_CODECS, "ts": TS_CODECS}

_TRACK_NAMES = {
    "eia_608":            "closed captions (CEA-608)",
    "hdmv_pgs_subtitle":  "PGS subtitles",
    "hdmv_text_subtitle": "Blu-ray text subtitles",
    "pcm_bluray":         "Blu-ray LPCM audio",
}


def unwritable_tracks(container: str | None, tracks: Iterable[tuple[str, str | None]],
                      quicktime: bool = False) -> str:
    """
    What in `tracks` FFmpeg cannot write into a file of this container, and
    into what, in words for the user and each named once: "PGS subtitles into
    a TS". Empty when it can write them all, and for any container but an MP4
    or a TS. `tracks` holds the type and codec of each, and quicktime is as in
    output_muxer: the QuickTime muxer takes more.

    Both can hold what FFmpeg reads from one and does not write into one. In an
    MP4 the closed captions of a film from iTunes are the usual case, a track
    of their own (CEA-608, which ffprobe calls eia_608). Every job on such a
    file failed, whatever it was for. A film with iTunes' copy protection is
    another: ffprobe knows no codec for its video. In a TS it is a Blu-ray's
    subtitles and LPCM sound, and there nothing failed: the job lost them and
    counted as a success.
    """
    codecs = WRITABLE_CODECS.get(container)
    if codecs is None or quicktime:
        return ""
    names = []
    for kind, codec in tracks:
        codec = (codec or "unknown").lower()
        if codec in codecs:
            continue
        names.append(_TRACK_NAMES.get(codec)
                     or (f"{'an' if kind == 'audio' else 'a'} {kind} track it does not know"
                         if codec == "unknown" else f"{codec} {kind}"))
    if not names:
        return ""
    return (f"{' or '.join(dict.fromkeys(names))} into "
            f"{'an MP4' if container == 'mp4' else 'a TS'}")


# Every stream keeps the flags it came with: default, forced, commentary
# and the rest. FFmpeg copies each output stream's flags from its input,
# and then, unless the command sets a disposition on some stream, marks
# the first stream of a type default wherever two or more streams of that
# type have no default between them (set_dispositions in
# fftools/ffmpeg_mux_init.c, FFmpeg 8.1). So a remux of an MKV with two
# subtitles, neither on by default, turned the first one on, and a player
# showed it unasked. "+0" adds nothing to output stream 0, which leaves
# every flag as it was, and counts as a disposition set, which turns that
# rule off. An MP4 output is not changed by this: its muxer enables the
# first track of a type with no default itself (enable_tracks in
# libavformat/movenc.c). The revert restore writes every stream's flags
# itself, so it needs none of this.
KEEP_STREAM_FLAGS = ["-disposition:0", "+0"]

# The HEVC sample entries FFmpeg's MP4 muxer keeps when a stream is copied
# into it (codec_mp4_tags, libavformat/movenc.c, n8.1.3). Any other a
# source carries, dvhe among them, is replaced by the first, hev1.
MP4_HEVC_TAGS = frozenset({"hev1", "hvc1", "dvh1"})


def dolby_vision_args(out_fmt: str | None,
                      video: Sequence[DolbyVision | None]) -> list[str]:
    """
    What a command copying Dolby Vision video into the muxer out_fmt names
    needs to keep it. `video` is the output's video streams in order, each
    with its Dolby Vision (probe.dolby_vision) or None. A job and AC3
    Forge's add and undo use it (build_ffmpeg_command,
    forge.build_add_ac3_command, forge.build_undo_command).

    FFmpeg's MP4 muxer writes a Dolby Vision stream's configuration record
    (dvcC, dvvC or dvwC) only under -strict unofficial, and otherwise drops
    it with a warning that -v error hides (mov_write_video_tag,
    libavformat/movenc.c, n8.1.3). The RPUs ride in the packets and were
    copied all the same, so every job and Forge run writing such a stream
    to an MP4 kept the metadata and lost what tells a player it is there
    (issue #62). Matroska writes the record unasked, and the QuickTime
    muxer never writes it.

    Only for such a file: -strict unofficial also lets the MP4 muxer take
    MP3 below 16 kHz, which it refuses otherwise, and write stereo 3D and
    spherical video boxes, both measured. No file of the generated test
    library at the time (tools/testlib, 49 files) came out differently with
    it, or failed or succeeded differently.

    Profile 5 has no HDR10 or SDR layer under it, and a player that takes
    it for plain HEVC shows it in the wrong colours. Its sample entry is
    what decides: played from USB on an HDR television, a Profile 5 MP4
    tagged hev1 came out green and purple with the record and without it,
    and tagged dvh1 played in Dolby Vision (checked by hand for issue #62).
    Apple's file format document asks for dvh1 too. A tag the MP4 muxer
    keeps (MP4_HEVC_TAGS) is kept, so a revert or an undo gives it back.
    Any other gets dvh1: a Matroska has none, and dvhe is not on that list,
    so FFmpeg would write hev1 in its place. Other profiles keep FFmpeg's
    choice, hev1, which has not been tried on a player here.

    One video stream at a time: a cover is a video stream too, and a dvh1
    given to one fails the mux.
    """
    if out_fmt != "mp4" or not any(d is not None and d.profile is not None for d in video):
        return []
    args = ["-strict", "unofficial"]
    for n, d in enumerate(video):
        if d is not None and d.profile == 5 and d.codec_tag not in MP4_HEVC_TAGS:
            args += [f"-tag:v:{n}", "dvh1"]
    return args


# FFmpeg's option for an input that says only when a frame is decoded, to work
# out when it is shown. It goes before that input's -i.
GENERATE_TIMES = ("-fflags", "+genpts")

# And, where a job reads such a Matroska, to leave its times where they are.
# FFmpeg moves a file's times back by where the file starts, and works that
# out before the times above. The first pictures say none, so a film whose
# sound starts after them starts, for FFmpeg, with its sound. An MP4 of one
# with 5 s of silence had its first 5 s ahead of 0, where its edit list hides
# them, and the chapters and an extracted subtitle came 5 s early in an MP4
# and in a Matroska. The option is documented for seeking; what it does here is
# take no start time off (ifile_open, fftools/ffmpeg_demux.c, FFmpeg 8.1.3). A
# film whose every track starts late keeps that as well, as the Matroska has it.
#
# AC3 Forge does without. It keeps the container and every track in it, and
# FFmpeg's Matroska muxer moves a film that would start before 0 up to 0
# again; the chapters, which it leaves, are put back
# (mkvtoolnix.put_back_after_forge). So does a revert, which gives offsets of
# its own (_input_args). Subtitles read out beside a film mkvmerge writes have
# it always (_sidecar_command).
KEEP_START = ("-seek_timestamp", "1")

# The video that needs it in a Matroska that stores it as an AVI does. Not
# H.264 or HEVC, which FFmpeg cannot time (probe.UNTIMED_IN_AVI). Other video
# has no B-frames, or FFmpeg writes it back as it was stored, by the time each
# frame is decoded, as it does VC-1 (write_dts, libavformat/matroskaenc.c,
# FFmpeg 8.1.3).
_TIMED_FROM_AVI = frozenset({"mpeg1video", "mpeg2video", "mpeg4"})


def times_to_generate(path: str, probe_data: dict | None) -> bool:
    """
    Whether a command that reads this file has to give GENERATE_TIMES: for a
    Matroska whose film is stored as an AVI stores it, as mkvmerge stores
    Xvid and DivX (mkvtoolnix.stored_as_in_avi). An AVI has a rule of its own,
    in build_ffmpeg_command, as nothing but a job makes another kind of file
    of one.

    A conversion to MP4 without it reported success with the frames timed in
    the order they are decoded: on four seconds of Xvid with B-frames, 33 of
    100 went back in time. FFmpeg writes no Matroska without the times, so
    whatever wrote one failed: a job, AC3 Forge, a revert.

    Not for packed B-frames, which FFmpeg would then time wrong. No job and no
    add takes such a file (decision.analyze_file, forge.add_refusal). A revert
    can meet one, which an earlier version processed through mkvmerge, and
    fails with the file as it was.
    """
    probe_data = probe_data or {}
    if "matroska" not in ((probe_data.get("format") or {}).get("format_name") or ""):
        return False
    codec = next((s.get("codec_name") for s in probe_data.get("streams", [])
                  if s.get("codec_type") == "video"), None)
    return (codec in _TIMED_FROM_AVI and bool(mkvtoolnix.stored_as_in_avi(path))
            and not (codec == "mpeg4" and is_packed_divx(path, app_settings.FFMPEG_PATH)))


def build_ffmpeg_command(
    input_path: str,
    output_path: str,
    decision: ProcessingDecision,
    all_tracks: list[dict],
    covers: Sequence[CoverArt] = (),
    mp4_covers: Sequence[int] = (),
    data_streams: Sequence[int] = (),
    creation_time: str | None = None,
    dolby_vision: Mapping[int, DolbyVision] | None = None,
    mp4_tags: Mapping[str, str] | None = None,
    chapter_titles: Mapping[int, str] | None = None,
    generate_times: bool = False,
) -> list[str]:
    """
    Return the full FFmpeg argv for this decision.

    mp4_tags are the MP4 metadata a Matroska's tags call for
    (mkvtoolnix.mp4_tags: show, season, episode, title, date, and others
    that name their level), which _prepare_extra_streams hands over only for
    an MP4 output. chapter_titles are the names chapters named in several
    languages get, by their place among the chapters FFmpeg writes
    (mkvtoolnix.chapter_titles).

    covers are Matroska cover images already copied out of the source by
    _prepare_extra_streams, which hands over none unless the output is Matroska.
    mp4_covers are the source's cover streams an MP4 can hold, which it
    hands over only for an MP4 output (find_mp4_covers). data_streams are
    the source's data streams the output can hold, which it hands over
    only for an MP4 output (find_data_streams).
    creation_time is the date the source says it was made
    (probe.creation_time), which it also hands over.
    dolby_vision is the source's Dolby Vision streams (probe.dolby_vision),
    which it hands over only for an MP4 output.
    generate_times is times_to_generate's answer for the source, which it
    hands over too.

    Strategy
    --------
    • Video streams      → always mapped, always copy, but for a cover the
      plan drops (decision.dropped_covers)
    • Kept audio streams → copy
    • Kept sub streams   → copy (subtitles being extracted to external SRT,
      or dropped entirely, are excluded from the map list)
    • -progress pipe:1   → structured key=value progress on stdout
    • -nostats -v error  → suppress noisy stderr; errors still appear
    """
    dropped = {
        a.stream_index for a in decision.actions if a.action_type == "drop_track"
    }
    # Subtitles being extracted to an external .srt are removed from the
    # muxed output entirely — treat them the same as "dropped" for mapping.
    extracted = {
        a.stream_index for a in decision.actions if a.action_type == "extract_subtitle"
    }
    # Tracks whose language metadata should be overwritten — set by
    # decision.py's language-fix pass when fix_undefined_language is enabled.
    language_map = {
        a.stream_index: a.target_language
        for a in decision.actions
        if getattr(a, "target_language", None)
    }

    # An AVI stores no presentation time for its frames, only the order
    # they are stored in. For video with B-frames, as Xvid and DivX
    # usually have, that order is not the display order, and copied into
    # an MP4 without -fflags +genpts every frame got its storage time as
    # its presentation time: on a six-second Xvid, 48 of 144 frames went
    # backwards, and FFmpeg's own frame sync dropped the last one. The
    # pictures were all there; what showed them when was wrong. genpts
    # works the presentation times out on input. An AVI written back as
    # AVI comes out byte for byte the same with it, as that muxer keeps no
    # presentation times. Packed B-frames, which many Xvid encoders write,
    # are not fixed by this alone: tested on a synthetic file, they also
    # need unpacking (mpeg4_unpack_bframes) in a pass of their own first.
    #
    # Not for H.264 or HEVC (UNTIMED_IN_AVI). FFmpeg then gives every frame
    # the time of the one stored after it, so the whole video played a frame
    # late against its sound. Only one without B-frames is converted
    # (decision.analyze_file), and its frames are stored in the order they
    # are shown, so the time each is stored with is the right one.
    genpts: tuple[str, ...] = ()
    if generate_times:
        genpts = GENERATE_TIMES + KEEP_START
    elif (decision.source_container == "avi"
            and not any(t["codec"] in UNTIMED_IN_AVI for t in all_tracks)):
        genpts = GENERATE_TIMES

    cmd = [
        app_settings.FFMPEG_PATH,
        *genpts,
        "-i", input_path,
        "-y",
        "-v", "error",  # suppress info/warnings but keep error messages
        "-nostats",
        "-progress", "pipe:1",  # structured progress → stdout
    ]

    covers_gone = dropped_covers(decision)
    video_tracks = [t for t in all_tracks
                    if t["track_type"] == "video" and t["stream_index"] not in covers_gone]
    audio_tracks = [t for t in all_tracks if t["track_type"] == "audio"]
    sub_tracks   = [t for t in all_tracks if t["track_type"] == "subtitle"]

    # Track titles are written out for MP4. In an MP4 FFmpeg reads a title
    # as the tag "name", and writing one it takes a title only from
    # "title", so a stream copy from MP4 to MP4 dropped every title: video,
    # audio and subtitles, on a job that only removed one track. Players
    # show these names, and probe reads forced, SDH, dub and commentary
    # hints from them. Matroska keeps titles through a copy, and from
    # Matroska the key is already "title", so only MP4 needs this.
    write_titles = _CONTAINER_FORMAT.get(decision.target_container) == "mp4"

    def title_of(t: dict, spec: str) -> list[str]:
        title = t.get("title")
        return [f"-metadata:s:{spec}", f"title={title}"] if write_titles and title else []

    # ── Video: always copy ─────────────────────────────────────────────────
    for out_idx, t in enumerate(video_tracks):
        cmd += ["-map", f"0:{t['stream_index']}"]
        cmd += title_of(t, f"v:{out_idx}")
    # Covers are copied too: -c:v names every video stream of the output,
    # wherever its map comes, and a cover is a video stream. Without it a
    # cover in a file with no real video, an audio-only MP4, goes to an
    # encoder (H.264 for an MP4 output, which cannot store a cover), and
    # the mux fails.
    if video_tracks or mp4_covers:
        cmd += ["-c:v", "copy"]

    # ── Dolby Vision, MP4 ──────────────────────────────────────────────────
    # dolby_vision_args says what and why. The output's video streams are
    # the kept video tracks, mapped first and in order.
    cmd += dolby_vision_args(_CONTAINER_FORMAT.get(decision.target_container),
                             [(dolby_vision or {}).get(t["stream_index"]) for t in video_tracks])

    # ── Audio ──────────────────────────────────────────────────────────────
    kept_audio = [t for t in audio_tracks if t["stream_index"] not in dropped]
    for out_idx, t in enumerate(kept_audio):
        si = t["stream_index"]
        cmd += ["-map", f"0:{si}"]
        cmd += [f"-c:a:{out_idx}", "copy"]
        if si in language_map:
            cmd += [f"-metadata:s:a:{out_idx}", f"language={language_map[si]}"]
        cmd += title_of(t, f"a:{out_idx}")

    # ── Subtitles ──────────────────────────────────────────────────────────
    # Anything dropped or extracted to external SRT is excluded from the
    # muxed output. Everything else (only possible when SRT extraction is
    # disabled) is copied as-is — no transcoding.
    kept_subs = [
        t for t in sub_tracks
        if t["stream_index"] not in dropped and t["stream_index"] not in extracted
    ]
    for out_idx, t in enumerate(kept_subs):
        cmd += ["-map", f"0:{t['stream_index']}"]
        if t["stream_index"] in language_map:
            cmd += [f"-metadata:s:s:{out_idx}", f"language={language_map[t['stream_index']]}"]
        cmd += title_of(t, f"s:{out_idx}")
    if kept_subs:
        cmd += ["-c:s", "copy"]

    # ── Data streams, MP4 ──────────────────────────────────────────────────
    # A camera's telemetry: no track list holds one, so every job writing
    # the file used to drop them (find_data_streams). After the tracks,
    # which is where cameras put them, so no track's output index moves.
    # Copied without a -c:d: FFmpeg has no encoder for one, and the file is
    # byte for byte the same with or without it (checked with FFmpeg 8.1.3).
    for index in data_streams:
        cmd += ["-map", f"0:{index}"]

    # ── Cover art, MP4 ─────────────────────────────────────────────────────
    # Mapped after every track, so no track's output index moves. In the
    # file a cover is iTunes metadata rather than a track, and FFmpeg reads
    # it back as the last stream whatever order it was mapped in.
    for index in mp4_covers:
        cmd += ["-map", f"0:{index}"]

    cmd += KEEP_STREAM_FLAGS

    # ── The date the file was made ─────────────────────────────────────────
    # FFmpeg copies a file's own tags to the output and then takes this
    # one out again (copy_meta in fftools/ffmpeg_mux_init.c, FFmpeg 8.1.3),
    # so every job that wrote an MP4, a QuickTime file or a Matroska left
    # it with no date, on the file and, in an MP4 or QuickTime file, on
    # each track. For a phone's or a camera's recording that is the day it
    # was shot, which photo libraries sort by: a fast-start rewrite of an
    # Android phone's video removed it. Named outright, it is written.
    #
    # Those three muxers are the ones that store it. Given to the AVI,
    # MPEG-TS and ASF muxers it is accepted and nothing is written, and a
    # value FFmpeg cannot read as a date ("40096-09-19T03:52:44.000000Z",
    # from a real phone video) is passed over the same way, so nothing here
    # checks the muxer or the value. A date that does not come out is lost
    # all the same: the tag check refuses the job before the source is
    # touched (worker._lost_tags_error); converting to AVI, MPEG-TS or ASF
    # is never planned (output_muxer).
    #
    # A track whose own date differs from the file's comes out with the
    # file's: the MP4 muxer stamps every track with the one date, and a
    # date given for a single track changed nothing (tested).
    if creation_time:
        cmd += ["-metadata", f"creation_time={creation_time}"]
    # A Matroska's show, season, episode, title and release date, under the
    # MP4's own names, written after FFmpeg's own copy of the file's tags so
    # they replace what it made of them (mkvtoolnix.mp4_tags says what).
    for key, value in (mp4_tags or {}).items():
        cmd += ["-metadata", f"{key}={value}"]
    # A chapter named in several languages, under the name in the language
    # the user keeps, rather than the last, which FFmpeg takes.
    for index, title in sorted((chapter_titles or {}).items()):
        cmd += [f"-metadata:c:{index}", f"title={title}"]

    # ── Output format & flags ──────────────────────────────────────────────
    # Always pass -f explicitly: the temp file ends in .remuxarr_tmp which
    # FFmpeg doesn't recognise, so it would otherwise refuse to mux.
    # Hard-fail on any container this map doesn't know, rather than
    # silently defaulting to matroska. The old `.get(..., "matroska")`
    # default was a genuine file-corruption bug: MEDIA_EXTENSIONS accepts
    # containers (e.g. .flv) that _normalise_container passes through
    # unchanged and this map has no entry for — those files got Matroska
    # bytes written into their original path, in place, with the original
    # deleted after "success". analyze_file now leaves such a file alone
    # before any job is queued (its output_muxer check), so this is the
    # guard behind that. Raising is caught by the worker's job-level
    # exception handler and becomes a visible failed job with this message
    # — and, critically, it fires before FFmpeg ever starts, so the source
    # file is never touched.
    if decision.target_container not in _CONTAINER_FORMAT:
        raise ValueError(
            f"Unsupported output container {decision.target_container!r} — "
            f"refusing to guess the mux format (supported: "
            f"{', '.join(sorted(_CONTAINER_FORMAT))})"
        )
    out_fmt = output_muxer(decision.target_container)
    if out_fmt is None:
        raise KeyError(decision.target_container)
    # Debug, not info, for the reason given beside analyze_file's own line in
    # decision.py. The "FFmpeg command" line the job logs names the same
    # format, after its -f.
    logger.debug(
        "build_ffmpeg_command: decision.target_container=%r -> out_fmt=%r "
        "(output_path=%s)",
        decision.target_container, out_fmt, output_path,
    )
    cmd += ["-f", out_fmt]

    # Attachments: fonts for styled subtitles, and any other file attached.
    # Not Matroska cover art, though FFmpeg stores it as an attachment: its
    # demuxer reports an image attachment as an attached_pic video stream,
    # which "0:t" does not match. The covers argument puts those back.
    #
    # Without this map they are silently destroyed on every single remux,
    # including a pure metadata fix that changes nothing else. The maps
    # above are built from extract_tracks(), which returns only video,
    # audio and subtitle streams, so no attachment has ever been named in
    # a -map argument; FFmpeg's default stream selection does not pick
    # them up, and the operation reports success. A file loses its fonts
    # and the only evidence is that styled subtitles start rendering in a
    # fallback typeface some time later.
    #
    # The "?" makes the map optional: without it, FFmpeg exits non-zero
    # on any file that has no attachments, which is most of them.
    # Verified both branches directly — attachments preserved when
    # present, exit 0 when absent.
    #
    # Gated on the output format, not skipped defensively. Mapping an
    # attachment into MP4 is not a no-op, it is a hard failure at header
    # write ("Could not find tag for codec ttf"), so this must fire only
    # for containers that can hold one. An MKV → MP4 conversion therefore
    # still loses attachments, which is a real property of MP4 rather
    # than something to work around here.
    if out_fmt in ("matroska", "webm"):
        cmd += ["-map", "0:t?"]

    cmd += cover_attach_args(covers)

    # Apply +faststart when the output is MP4 AND the add_faststart_to_mp4
    # setting is on. The setting is an absolute off switch: with it disabled
    # the flag is never emitted here, on any path. Three cases can otherwise
    # call for it:
    #   1. Container conversion (MKV → MP4): web-optimise the new file. A
    #      genuinely new MP4 should normally be web-optimised — but not when
    #      the user has turned the feature off.
    #   2. add_faststart action: rewriting an EXISTING MP4 that was
    #      missing it. decision.py only generates that action when
    #      add_faststart_to_mp4 is enabled AND the existing file genuinely
    #      needs it, so this case was already gated.
    #   3. source_already_faststart: the source was ALREADY MP4 and
    #      ALREADY faststart-optimised — preserve that on ANY remux,
    #      regardless of why this remux is happening (a language
    #      correction, a track drop, anything). Confirmed directly: a
    #      plain FFmpeg remux that doesn't explicitly include this flag
    #      silently rebuilds the container with the moov atom at the
    #      end, even for a pure, lossless stream-copy with nothing
    #      re-encoded — so with the setting ON, dropping this case would
    #      quietly undo an already-correct file's optimisation as a side
    #      effect, only for a later scan to "discover" it's missing
    #      again and have to re-add it.
    #
    # Cases 1 and 3 used to fire regardless of the setting, so switching it
    # off still produced +faststart on almost every MP4 output — the only
    # thing it actually suppressed was case 2. decision.faststart_enabled now
    # gates all three. With the setting off, case 3 no longer fires and an
    # already-optimised MP4 loses faststart the next time anything remuxes
    # it; that is the intended meaning of "never apply it", and nothing
    # re-adds it, since needs_faststart in decision.py is gated on the same
    # setting and so raises no work.
    #
    # Before either change, this only checked target_container == "mp4",
    # which is true for every MP4 output regardless of the setting's value or
    # whether an add_faststart action was ever generated — meaning the
    # setting had no effect at all and every MP4 got +faststart
    # unconditionally, including plain in-place edits (e.g. a pure
    # language-tag fix) on files that already had it correctly disabled.
    has_container_conversion = any(a.action_type == "change_container" for a in decision.actions)
    has_faststart_action     = any(a.action_type == "add_faststart"    for a in decision.actions)
    if decision.target_container == "mp4" and decision.faststart_enabled and (
        has_container_conversion
        or has_faststart_action
        or decision.source_already_faststart
    ):
        cmd += ["-movflags", "+faststart"]

    cmd.append(output_path)
    return cmd


# ── Command builder — subtitle extraction ────────────────────────────────────────


def build_extract_subtitle_command(
    input_path: str,
    stream_index: int,
    output_srt_path: str,
) -> list[str]:
    """
    Return the FFmpeg argv to extract a single subtitle stream to an
    external SubRip (.srt) file.

    Works for any text-based subtitle codec FFmpeg can decode (SubRip,
    mov_text, ASS/SSA) — the "srt" subtitle encoder handles the conversion.
    """
    return [
        app_settings.FFMPEG_PATH,
        "-i", input_path,
        "-y",
        "-v", "error",
        "-map", f"0:{stream_index}",
        "-c:s", "srt",
        "-f", "srt",
        output_srt_path,
    ]


# ── Command builder — revert sidecar ─────────────────────────────────────────────


class SidecarUnsupported(Exception):
    """Raised when the destroyed streams cannot be stored in a sidecar."""


def sidecar_placeholder() -> dict:
    """
    A source for build_sidecar_command that is no stream of any file: a
    track of a millisecond of silence, from FFmpeg's own anullsrc, for a
    sidecar that would otherwise hold attachments alone, which Matroska
    cannot (see build_sidecar_command). Put first, it is counted like any
    track, so the sidecar's layout check and the indices recorded for the
    attachments after it hold as for any sidecar. No manifest stream names
    it, so no restore and no later sidecar maps it: a later job that loses
    a track writes a sidecar without one. A sidecar of one font and the
    placeholder came to about 2 KB, measured with FFmpeg 8.1.3.
    """
    return {"type": "audio", "placeholder": True}


# Matroska cannot store MP4's mov_text. Copying one in fails at header
# write with "Subtitle codec ... is not supported", so it is converted to
# SubRip instead.
#
# build_restore_command INVERTS this, and must: restoring the converted
# stream with a plain copy tries to mux SubRip back into MP4, which
# FFmpeg refuses at header write. That was shipped, and it made every
# revert point for an MP4 whose job removed a text subtitle unusable —
# listed as restorable, failing only at the moment of use, permanently,
# since the point is not consumed on failure.
#
# The round trip is now exercised end to end rather than as two separate
# FFmpeg commands, which is how the gap survived: each half worked, and
# nothing ran them together.
#
# Listed rather than hardcoded at the call site so anything else found to
# need the same treatment lands in one place — and so restore's inverse
# stays keyed to the same table.
_SUBTITLE_TRANSCODE = {"mov_text": "srt"}


def _is_sparse(stream: dict) -> bool:
    """
    Whether a manifest stream carries packets only now and then, rather
    than continuously the way video and audio do.

    Subtitles, attachments and data streams are, and so is cover art: a
    video or audio stream flagged attached_pic holds one picture for the
    whole file. See _sparse_openings for why it matters.
    """
    if stream.get("type") in ("video", "audio"):
        return "attached_pic" in (stream.get("disposition") or [])
    return True


def _sparse_openings(paths: list[str],
                     sources: list[tuple[dict, int]]) -> dict[int, int]:
    """
    For each input that supplies a sparse stream, the input number of a
    second opening of the same file, which is where those streams are to
    be read from. The caller adds the openings as inputs, in input-number
    order, after `paths`.

    Why: mixing streams from two files, FFmpeg keeps reading whichever
    input feeds the output track that is furthest behind, and a sparse
    track is always behind — between subtitle lines, and permanently for
    an attachment or cover art, which never send a packet after the first.
    So its file is read ahead while the other file waits, the muxer stops
    waiting after ten seconds, and the delayed packets are written later in
    the file than their time. Measured on FFmpeg 8.1, the build the image
    ships: a restore whose fonts came from one file put the whole of the
    other file's tracks after the end of the first, as a second pass
    through the timeline, and a player that seeks to a video frame never
    meets the subtitles or audio stored in the other pass. That is our
    reading of FFmpeg's behaviour, borne out by every measurement rather
    than confirmed in its source.

    Read from a file of their own, sparse streams can run ahead without
    holding anything up — the inputs feeding video and audio stay in step
    — and the file comes out in order. The cost is one more sequential
    read of each file that supplies them.

    Not -max_interleave_delta 0, which also fixes the order: it does so by
    holding packets in memory until every track has one, and a subtitle
    track that ends early made it buffer the rest of the file.
    """
    openings: dict[int, int] = {}
    for stream, input_number in sources:
        if _is_sparse(stream) and input_number not in openings:
            openings[input_number] = len(paths) + len(openings)
    return openings


def _opening_args(paths: list[str], openings: dict[int, int]) -> list[str]:
    """The -i arguments for the second openings, in input-number order."""
    args: list[str] = []
    for source, _number in sorted(openings.items(), key=lambda item: item[1]):
        args += ["-i", paths[source]]
    return args


def alignment_offsets(
    manifest: dict,
    located: list[tuple[dict, tuple[int, int]]],
    times: dict[tuple[int, int], float],
) -> dict[int, float] | None:
    """
    How far to move each input of a command that mixes files of one
    timeline (_input_args), so every stream lands where it was in the
    original, measured from the original's start.

    located pairs each manifest stream with where it is read from (input
    number, stream index), and times holds the first packet time of each
    such stream as the input has it now (probe.first_packet_times). Each
    input is placed by its first stream that both the manifest and the
    input have a time for; the streams of one file keep their distances
    from each other, so one is enough.

    Video, audio and subtitle tracks place a file. An attachment has no
    packets, and a cover's one picture says nothing about the timeline. A
    subtitle is needed for a sidecar of nothing but subtitles: a TS's DVB
    subtitle stored on its own came back 23 ms early unless placed by
    itself. FFmpeg corrects an MPEG-TS input's start time to the streams it
    reads, so a sidecar cut from the subtitle alone was moved back by the
    subtitle's start, not by the original's, which its audio set 23 ms
    earlier and which the manifest records.

    Never by a subtitle the sidecar stored converted (_SUBTITLE_TRANSCODE),
    whose first packet does not mean the same in both files: FFmpeg's MP4
    muxer fills the gaps between mov_text lines with empty samples, so an
    MP4's subtitle begins with one at 0, and its SRT in the sidecar, which
    has no empty lines, begins at the first real one. Placed by it, a
    sidecar holding only that subtitle moved back by the gap (0.5 s
    measured) and lost a line. A subtitle a job converts (an SRT made
    mov_text for an MP4, which gains the same empty sample) does not place
    the processed file in its new form: its codec no longer matches, so
    capture keeps the original in the sidecar (revert.match_streams), and
    it is found there. A file nothing can place keeps its stored times, as every file did
    before these times were recorded.

    None when the manifest recorded no times (a point made before they
    were) or no input could be placed: the caller then times the files as
    before.
    """
    base = manifest.get("start_time")
    if base is None:
        return None
    offsets: dict[int, float] = {}
    for stream, (number, index) in located:
        if number in offsets:
            continue
        if stream.get("type") not in ("video", "audio", "subtitle"):
            continue
        if "attached_pic" in (stream.get("disposition") or []):
            continue
        if stream.get("codec") in _SUBTITLE_TRANSCODE:
            continue
        recorded = stream.get("first_pts")
        now = times.get((number, index))
        if recorded is None or now is None:
            continue
        offsets[number] = (recorded - base) - now
    return offsets or None


def _input_args(paths: list[str], openings: dict[int, int],
                first_start: float | None,
                offsets: dict[int, float] | None = None,
                generate_times: bool = False) -> list[str]:
    """
    The input arguments for a command that mixes streams from several
    files of one timeline (a restore, or a sidecar a later job adds to):
    the -i for each path, then for each second opening (_sparse_openings).

    FFmpeg's command line moves each input's timestamps back by that
    input's own start time unless -copyts is given, and a sidecar's start
    time is often not where its timeline begins. Holding attachments
    beside its subtitles, it gets the time of its first subtitle line
    (holding subtitles alone, none). Measured on FFmpeg 8.1, the build the
    image ships: a restore put the test library's "07 - fonts unused"
    subtitles back 0.5 s early, and a command built as a restore's is put
    a sidecar's one subtitle track, which began at 65 s, at 0. A later
    job's sidecar was cut the same way from the one before it, so the
    shift was stored for good.

    -copyts alone is no better, because the first file's own start time
    is not always where the timeline begins either: a job that leaves a
    file in MPEG-TS writes it starting about 1.4 s in, and a restore with
    -copyts alone moved that file's tracks 1.4 s away from the sidecar's.
    So the first file, through each of its openings, is moved back by its
    own start time exactly as before, and the other files keep the times
    they were stored with.

    A second opening of an MPEG-TS needed this as well. FFmpeg recomputes
    an MPEG-TS input's start time from the streams that input reads (its
    verbose log says "Correcting start time of Input #N"), and without
    -copyts that is what it takes off. A second opening reads only the
    sparse streams, so a subtitle or data stream a job kept in a TS was
    moved back by its own start: one beginning 0.51 s into the file came
    back 0.51 s early. With -copyts FFmpeg takes off no start time at all,
    only the offset given here, so the correction no longer counts.

    That much was not enough on its own. A stream the job removed that
    started before every stream it kept came back late by the difference
    (0.4 s measured): the processed file starts at its first kept stream,
    so moving it back by its own start moved the kept streams too far. An
    MPEG-TS the job left as one lost the difference in the processed file
    itself. Where the revert point recorded when each stream's first
    packet was, offsets (alignment_offsets) moves each file so its streams
    land at those times instead, and first_start is used only for the
    first file when no stream of it could be placed.

    first_start is the first file's start time (probe.start_time). None,
    when the caller could not probe it, with no offsets either, gives the
    arguments used before -copyts, every input moved by its own start time.

    generate_times is times_to_generate's answer for the first file, a
    restore's processed file. No other holds the film, and a second opening
    reads no video.
    """
    asked = GENERATE_TIMES if generate_times else ()
    if first_start is None and offsets is None:
        args: list[str] = [*asked]
        for path in paths:
            args += ["-i", path]
        return args + _opening_args(paths, openings)

    def moved(number: int) -> list[str]:
        offset = (offsets or {}).get(number)
        if offset is None:
            offset = -(first_start or 0.0) if number == 0 else 0.0
        # A zero offset changes nothing, so it is left out of the command.
        return ["-itsoffset", f"{offset:.6f}"] if offset else []

    args = ["-copyts", *asked]
    for number, path in enumerate(paths):
        args += moved(number) + ["-i", path]
    for source, _number in sorted(openings.items(), key=lambda item: item[1]):
        args += moved(source) + ["-i", paths[source]]
    return args


def build_sidecar_command(
    inputs: list[str],
    sidecar_path: str,
    sources: list[tuple[dict, int, int]],
    first_input_start: float | None = None,
    offsets: dict[int, float] | None = None,
) -> list[str]:
    """
    Return the FFmpeg argv to collect destroyed streams into a single
    Matroska sidecar.

    `sources` is (stream, input_number, stream_index) per stream, in the
    order they should appear in the sidecar. Two inputs rather than one
    because a revert point accumulates: a second job on the same file has
    to produce a sidecar holding both what THIS job destroyed (still
    present in the file it was handed) and what an earlier job destroyed
    (only in the previous sidecar). Neither source alone has everything.

    first_input_start is the start time of the file the job was handed
    (probe.start_time), which keeps a previous sidecar's streams in time
    with it (_input_args). Used only with two inputs: one input is cut
    the way the job cuts the same file, so the two already agree.

    Matroska regardless of the source container: it is the only format
    that will hold an arbitrary mix of dropped audio, subtitles and
    attachments. Chapters are excluded — they survive a remux, so they
    are still in the processed file and storing a second copy here would
    only invite the two disagreeing.

    Raises SidecarUnsupported if the only losses are attachments and no
    placeholder track (sidecar_placeholder) comes with them. That is not a
    fussy guard: Matroska has no concept of a file with zero
    tracks, and FFmpeg writes one anyway and EXITS ZERO. The result is a
    file that looks written, has a plausible size, and cannot be opened —
    verified directly, ffmpeg rc=0 and ffprobe rc=1 on the same file. A
    revert point pointing at one of those is worse than no revert point,
    because nothing discovers it until someone tries to use it.
    """
    real_tracks = [s for s, _i, _x in sources
                   if s.get("type") in ("video", "audio", "subtitle")]
    if not real_tracks:
        raise SidecarUnsupported(
            "Nothing but attachments was lost; Matroska cannot store a "
            "file with no tracks."
        )

    # A sidecar read from one file is read in that file's own order and
    # comes out in order. One read from two — a later job adding to a
    # revert point — is a mix, and gets the same treatment as a restore.
    files = [(s, n) for s, n, _i in sources if not s.get("placeholder")]
    openings = _sparse_openings(inputs, files) if len(inputs) > 1 else {}

    cmd = [app_settings.FFMPEG_PATH]
    # offsets (alignment_offsets) only for a mix, like the start time: a
    # sidecar read from one file keeps its old command.
    cmd += _input_args(inputs, openings,
                       first_input_start if len(inputs) > 1 else None,
                       offsets if len(inputs) > 1 else None)
    # The placeholder's input, after every file and second opening.
    placeholder_input = len(inputs) + len(openings)
    if any(s.get("placeholder") for s, _n, _i in sources):
        cmd += ["-f", "lavfi", "-t", "0.001", "-i", "anullsrc=r=8000:cl=mono"]
    cmd += ["-y", "-v", "error"]

    # Output-side subtitle ordinal, which is what -c:s:N addresses. It
    # counts only the subtitles going INTO the sidecar, so it is not the
    # stream's index in any input.
    subtitle_ordinal = 0
    overrides: list[str] = []

    for stream, input_number, stream_index in sources:
        if stream.get("placeholder"):
            cmd += ["-map", f"{placeholder_input}:0"]
            continue
        read_from = (openings.get(input_number, input_number)
                     if _is_sparse(stream) else input_number)
        cmd += ["-map", f"{read_from}:{stream_index}"]
        if stream.get("type") == "subtitle":
            # Only streams coming from a real media file can still be
            # mov_text; anything already in a previous sidecar was
            # converted on its way in and is SubRip by now.
            target = _SUBTITLE_TRANSCODE.get(stream.get("codec"))
            if target and input_number == 0:
                overrides += [f"-c:s:{subtitle_ordinal}", target]
            subtitle_ordinal += 1

    # Base codec first, per-stream overrides after — later options win,
    # so the order here is what lets a single mov_text stream be
    # converted while everything else is still copied.
    cmd += ["-c", "copy"] + overrides
    cmd += ["-map_chapters", "-1", "-f", "matroska", sidecar_path]
    return cmd


# ── Command builder — revert restore ─────────────────────────────────────────────


class RestoreUnsupported(Exception):
    """Raised when a manifest cannot be turned into a restore command."""


class RestoreLayout(NamedTuple):
    """
    What build_restore_command writes: out_fmt, the original's muxer;
    mapped, each stream it maps, in output order, with where it comes from
    (input 0 the processed file, 1 the sidecar, and the stream's index
    there); covers, the Matroska covers it attaches again instead, after
    every mapped stream, in the same form.
    """
    out_fmt: str
    mapped: list[tuple[dict, tuple[int, int]]]
    covers: list[tuple[dict, tuple[int, int]]]


def is_matroska_cover(stream: dict) -> bool:
    """A manifest stream that is a Matroska cover: an image attachment,
    which FFmpeg's demuxer reports as a video stream with the attached_pic
    disposition and its filename and mimetype as tags (find_matroska_covers
    reads a probe the same way)."""
    tags = stream.get("tags") or {}
    return (stream.get("type") == "video"
            and "attached_pic" in (stream.get("disposition") or [])
            and bool(tags.get("filename")) and bool(tags.get("mimetype")))


def restore_layout(manifest: dict, rebuilt_tracks: Sequence[int] = (),
                   has_sidecar: bool = True) -> RestoreLayout:
    """
    Where each stream of a restore comes from, and which are mapped and
    which attached again (RestoreLayout). Raises RestoreUnsupported as
    build_restore_command says, and when has_sidecar is False, for a point
    that stores no tracks, and the manifest still places a stream in a
    sidecar: the restore would have nowhere to read it from.

    A Matroska original's covers are attached again. Mapped, FFmpeg wrote
    one back as a still-image video track (V_MJPEG, measured with 8.1.3),
    which a player can offer as a second video, and the original's
    attachment was gone. Attached from a copy of the image, it comes back
    as the attachment it was, the same bytes, name and type, as a job keeps
    it (_prepare_extra_streams). -attach adds it after every mapped stream,
    so a cover that came before another attachment, a font, comes back
    after it: the order of a file's attachments plays no part in playback.
    Covers always follow the tracks, so no track moves. An MP4 or
    QuickTime file keeps a cover as a mapped stream (find_mp4_covers), so
    only a Matroska original's are attached.
    """
    streams = manifest.get("streams") or []
    if not streams:
        raise RestoreUnsupported("Manifest records no streams.")

    container = manifest.get("container")
    # The original's brand is among the tags capture recorded for it.
    out_fmt = output_muxer(
        container, (manifest.get("format_tags") or {}).get("major_brand") == QUICKTIME_BRAND)
    if not out_fmt:
        raise RestoreUnsupported(
            f"No FFmpeg muxer known for original container {container!r}."
        )

    # Where each stream comes from: input 0 is the processed file, input 1
    # the sidecar.
    #
    # The sidecar wins when a stream has a place in both. A capture never
    # gives it one, but attaching a point by hand to a changed file can
    # (revert_match.attach). Matching errs towards "lost", so an
    # over-captured stream is one the sidecar holds in its ORIGINAL codec and
    # tagging while the processed file holds the job's rewritten version.
    # Preferring the processed copy would quietly restore the very thing
    # being reverted — a MKV → MP4 conversion, for instance, would put the
    # mov_text subtitle back instead of the SubRip original.
    located: list[tuple[int, int]] = []
    for stream in streams:
        sidecar_index = stream.get("sidecar_index")
        processed_index = stream.get("processed_index")
        if sidecar_index is not None:
            if not has_sidecar:
                raise RestoreUnsupported(
                    f"Stream {stream.get('index')} is recorded as stored, but this "
                    f"revert point stores no tracks."
                )
            located.append((1, sidecar_index))
        elif processed_index is not None:
            located.append((0, processed_index))
        else:
            # Neither annotation present. Either the manifest was written
            # before capture recorded them, or the stream was lost and
            # never made it into the sidecar. Both mean this file cannot
            # be rebuilt faithfully, and a partial rebuild is worse than
            # an honest refusal — it would report success while quietly
            # dropping a track the user asked to get back.
            raise RestoreUnsupported(
                f"Stream {stream.get('index')} is in neither the processed "
                f"file nor the sidecar."
            )

    # An original MP4's chapter track is in the manifest like any stream,
    # and the processed file holds the job's copy of it. Copied as well,
    # it came back as a junk data track beside the chapter track the muxer
    # writes from the chapters (probe.chapter_track_indices), so a revert
    # gave back one stream more than the original had. Left out instead:
    # the original had one chapter track, and the muxer writes one. Only
    # the processed file's is matched, so a point made before this fix,
    # whose manifest describes the original, still restores correctly.
    # An MP4's timecode track the same way, for another reason: the MP4
    # muxer refuses a copied one outright, so every such revert failed
    # (probe.timecode_track_indices). It comes back last.
    if rebuilt_tracks:
        kept = [(stream, where) for stream, where in zip(streams, located)
                if not (where[0] == 0 and where[1] in rebuilt_tracks)]
        streams = [stream for stream, _ in kept]
        located = [where for _, where in kept]

    pairs = list(zip(streams, located))
    if out_fmt != "matroska":
        return RestoreLayout(out_fmt, pairs, [])
    return RestoreLayout(out_fmt,
                         [p for p in pairs if not is_matroska_cover(p[0])],
                         [p for p in pairs if is_matroska_cover(p[0])])


def lost_encoder_delays(layout: RestoreLayout,
                        probes: Mapping[int, dict | None]) -> dict[int, int]:
    """
    The encoder delay to give back to each stream a restore maps whose own
    has been lost, by output index, in nanoseconds. probes is ffprobe's
    output for each input, by its number, None for one not probed.

    An encoder puts start-up samples before the sound, and a Matroska track
    says how long they last (CodecDelay), for a player to skip them. An MP4
    says it in its edit list, which FFmpeg reads as samples to skip in the
    first packet and not as the stream's own padding, and its Matroska muxer
    writes only the padding. So audio that went through an MP4 came back with
    nothing marked: a player played 23 ms of FFmpeg's AAC at 44.1 kHz before
    the film, 6 ms of its AC-3, and the whole file was stored that much
    later, as Matroska holds no time below zero.

    The restore moves such a stream later by its delay (build_restore_command)
    and mkvpropedit then marks it (mkvtoolnix.write_matroska_record), which
    is how FFmpeg itself writes one. Both or neither: moved and not marked it
    would play late.

    Not a stream that still has padding: the file a job left Matroska, a
    sidecar cut from one, and Opus, whose MP4 form FFmpeg reads as padding.
    Both files are looked at, as a later job cuts its sidecar from the MP4.
    Nothing for a stream whose file could not be probed, and nothing for a
    point from before the delay was recorded, or for any original but a
    Matroska, which are never given one (revert.build_manifest).
    """
    padded = {(number, s.get("index")) for number, probe in probes.items()
              for s in (probe or {}).get("streams") or [] if s.get("initial_padding")}
    return {out_index: stream["codec_delay"]
            for out_index, (stream, where) in enumerate(layout.mapped)
            if stream.get("codec_delay") and probes.get(where[0]) and where not in padded}


def build_restore_command(
    processed_path: str,
    sidecar_path: str | None,
    output_path: str,
    manifest: dict,
    rebuilt_tracks: Sequence[int] = (),
    dolby_vision: Mapping[int, DolbyVision] | None = None,
    processed_start: float | None = None,
    stream_times: Mapping[tuple[int, int], float] | None = None,
    cover_paths: Sequence[str] = (),
    encoder_delays: Mapping[int, int] | None = None,
    generate_times: bool = False,
) -> list[str]:
    """
    Return the FFmpeg argv to rebuild the original file from the processed
    one plus its sidecar.

    cover_paths are the Matroska covers restore_layout lists, copied out to
    files in its order (revert_restore), which the command attaches again
    rather than maps: see restore_layout.

    rebuilt_tracks are the processed file's chapter and timecode tracks
    (probe.rebuilt_track_indices), which are never copied: -map_chapters
    writes the chapters, and the muxer a chapter track for them, and the
    muxer writes the timecode track from the video's timecode.
    dolby_vision is the processed file's Dolby Vision streams
    (probe.dolby_vision), whose way back is written after the loop below.
    processed_start is the processed file's start time (probe.start_time),
    which keeps the sidecar's streams in time with its own (_input_args);
    None when it could not be probed. stream_times is the first packet
    time of each stream of the two files, keyed (input number, stream
    index) (probe.first_packet_times), which with the times the manifest
    recorded puts every stream back where it was (alignment_offsets).
    encoder_delays are the streams to move later by a delay that is marked
    on them afterwards (lost_encoder_delays). generate_times is
    times_to_generate's answer for the processed file.

    Input 0 is the processed file, input 1 the sidecar, which a point that
    stores no tracks does not have (sidecar_path None): every stream then
    comes from the processed file, and the command is a remux of it with
    the original's container and metadata. Every stream in
    the manifest is mapped from whichever holds it, in the manifest's own
    order — which is the ORIGINAL order, not the processed one. Getting
    that wrong produces a file that plays but whose track order has
    silently changed, which is the kind of difference nobody notices until
    a player picks the wrong default.

    Metadata is written back explicitly rather than left to stream copy.
    Copying preserves whatever the processed file happens to carry, and
    for any track a re-tagging job touched that is precisely the value
    being reverted. Language, title and dispositions therefore all come
    from the manifest, and are CLEARED where the manifest recorded none —
    an absent tag is a value, and leaving the job's version in place would
    make revert a partial undo that looks complete.

    Raises RestoreUnsupported if the manifest predates the index
    annotations or is internally inconsistent. Refusing is the only safe
    response: a restore built on guesses would write a plausible file with
    the wrong tracks in it.
    """
    layout = restore_layout(manifest, rebuilt_tracks, has_sidecar=sidecar_path is not None)
    out_fmt = layout.out_fmt
    streams = [stream for stream, _ in layout.mapped]
    located = [where for _, where in layout.mapped]
    if len(cover_paths) != len(layout.covers):
        raise RestoreUnsupported(
            f"{len(layout.covers)} cover(s) to attach again, {len(cover_paths)} copied out.")

    paths = [processed_path] if sidecar_path is None else [processed_path, sidecar_path]
    openings = _sparse_openings(
        paths, [(stream, n) for stream, (n, _i) in zip(streams, located)])

    cmd = [
        app_settings.FFMPEG_PATH,
        *_input_args(paths, openings, processed_start,
                     alignment_offsets(manifest, list(zip(streams, located)),
                                       dict(stream_times or {})),
                     generate_times),
        "-y",
        "-v", "error",
        "-nostats",
        "-progress", "pipe:1",
    ]

    maps: list[str] = []
    meta: list[str] = []
    codecs: list[str] = []
    dovi_streams: list[tuple[int, DolbyVision]] = []

    # Output-side subtitle ordinal, which is what -c:s:N addresses. It
    # counts subtitles in the OUTPUT, so it is not the stream's index in
    # the manifest or in either input.
    subtitle_ordinal = 0

    for out_index, (stream, (input_number, stream_index)) in enumerate(
            zip(streams, located)):
        sidecar_index = stream_index if input_number == 1 else None

        read_from = (openings.get(input_number, input_number)
                     if _is_sparse(stream) else input_number)
        maps += ["-map", f"{read_from}:{stream_index}"]
        dv = (dolby_vision or {}).get(stream_index) if input_number == 0 else None
        if dv is not None:
            dovi_streams.append((out_index, dv))

        # Undo any conversion capture applied on the way into the sidecar.
        #
        # Matroska cannot hold MP4's mov_text, so build_sidecar_command
        # converts it to SubRip. Restoring with a flat -c copy then tries
        # to mux SubRip into MP4, which FFmpeg refuses at header write —
        # so an MP4 whose job removed a text subtitle produced a revert
        # point that could never be used. That is close to routine under
        # shipped defaults: keep_subtitle_languages is ["eng"], and
        # extract_text_subtitles_to_srt removes every extracted text
        # subtitle from the mux.
        #
        # The manifest records the ORIGINAL codec, so the inverse is
        # available without probing the sidecar. Applied only to
        # sidecar-sourced streams: one still in the processed file was
        # never converted. It holds regardless of which capture did the
        # converting — the manifest always describes the pristine
        # original, so a stream carried through several sidecars still
        # names the codec to restore.
        if stream.get("type") == "subtitle":
            if (sidecar_index is not None
                    and stream.get("codec") in _SUBTITLE_TRANSCODE):
                codecs += [f"-c:s:{subtitle_ordinal}", stream["codec"]]
            subtitle_ordinal += 1

        # Clear this stream's metadata, then write back exactly what the
        # original carried. Clearing first is what removes tags the
        # ORIGINAL never had: a stream that survived the job arrives via
        # the processed container, and an MP4 round trip strips mkvmerge's
        # statistics tags and adds handler_name and vendor_id, which mean
        # nothing in Matroska.
        #
        # EVERY stream is handled here, attachments included, and that is
        # not tidiness. A single per-stream -map_metadata replaces FFmpeg's
        # default "copy all stream metadata" for the WHOLE output, not just
        # the stream named — verified directly. So the moment one stream is
        # cleared, every other stream's tags have to be written back by
        # hand or they are silently dropped. Attachments fail loudest,
        # because Matroska refuses to mux one without a filename tag, but
        # the quiet cases are worse: titles and languages would vanish from
        # streams nothing appeared to touch.
        meta += [f"-map_metadata:s:{out_index}", "-1"]
        for key, value in (stream.get("tags") or {}).items():
            meta += [f"-metadata:s:{out_index}", f"{key}={value}"]

        # Language, title and disposition are not meaningful on an
        # attachment, and its identity lives entirely in the tags above.
        if stream.get("type") == "attachment":
            continue

        # Language and title are written last and unconditionally, so they
        # win over anything in the recorded tag set. Empty values are
        # deliberate: they clear a tag the job added, which is the one case
        # the tag set cannot express — it records what WAS there, and what
        # was there is nothing.
        meta += [f"-metadata:s:{out_index}", f"language={stream.get('language') or ''}"]
        meta += [f"-metadata:s:{out_index}", f"title={stream.get('title') or ''}"]

        flags = stream.get("disposition") or []
        # "0" is FFmpeg's spelling for "no flags at all". Omitting the
        # option entirely would instead inherit whatever the copied stream
        # carries, which is the job's version, not the original's.
        meta += [f"-disposition:{out_index}", "+".join(flags) if flags else "0"]

    cmd += maps
    # Base codec first, per-stream overrides after — later options win.
    cmd += ["-c", "copy"] + codecs
    for out_index, delay in (encoder_delays or {}).items():
        cmd += [f"-bsf:{out_index}", f"setts=ts=TS+round({delay}/1000000000/TB)"]
    # Dolby Vision on its way back. A job writes Profile 5 into an MP4 as
    # dvh1 (build_ffmpeg_command), and FFmpeg will not copy a dvh1 stream
    # into Matroska: its Matroska muxer checks codec tags against the AVI
    # table (ff_codec_bmp_tags, libavformat/riff.c, n8.1.3), where dvh1 is
    # DV video, and refuses the mux. Measured, without this a revert of
    # such a file to its original Matroska failed. "-tag 0" does not clear
    # a copied tag; hvc1 passes the check, and Matroska stores no tag for
    # HEVC, so the stream comes back as the original had it, the same
    # packets and record. Whether or not it has its record, as a copy can
    # lose that and leave the tag (probe.dolby_vision). By output index, so
    # no other video stream is given it.
    #
    # Back into an MP4 the record needs -strict unofficial, as it did on
    # the way in. A QuickTime original is left alone: that muxer never
    # writes the record, whatever it is told (mov_write_video_tag writes
    # it for MP4 only), and -strict changes how it picks some codec tags
    # (mov_get_codec_tag).
    if out_fmt == "matroska":
        for out_index, dv in dovi_streams:
            if dv.codec_tag == "dvh1":
                cmd += [f"-tag:{out_index}", "hvc1"]
    elif out_fmt == "mp4" and any(dv.profile is not None for _, dv in dovi_streams):
        cmd += ["-strict", "unofficial"]
    # The video of an AVI or a WMV by the codec tag its original had, and in
    # the way that stored it (_start_code_filter). Converted to MP4, Xvid's
    # XVID became mp4v, which a copy back into an AVI kept: the same packets
    # under another label, which some players pick their decoder by (measured
    # with FFmpeg 8.1.3, test library file 18). Only a tag of four letters
    # or digits, as a video FourCC is: these files' audio is tagged with a
    # number, which ffprobe shows as U[0][0][0] for MP3, and the copy keeps
    # it. A point recorded before tags were has none, and its video keeps
    # what the copy gives it.
    elif out_fmt in ("avi", "asf"):
        for out_index, stream in enumerate(streams):
            tag = stream.get("codec_tag") or ""
            if _FOURCC.fullmatch(tag):
                cmd += [f"-tag:{out_index}", tag]
            if start_codes := _start_code_filter(stream):
                cmd += [f"-bsf:{out_index}", start_codes]
    cmd += meta
    # Each cover again, with every tag the original's had: -metadata:s:t:N
    # counts attachments, and FFmpeg numbers an attached file after every
    # attachment the command maps (restore_layout says why covers come back
    # this way).
    ordinal = sum(1 for stream in streams if stream.get("type") == "attachment")
    for (stream, _where), path in zip(layout.covers, cover_paths):
        cmd += ["-attach", path]
        for key, value in (stream.get("tags") or {}).items():
            cmd += [f"-metadata:s:t:{ordinal}", f"{key}={value}"]
        ordinal += 1
    cmd += _format_tag_args(manifest)
    # Chapters survive a remux, so the processed file still has them. For
    # an MP4 the muxer writes their chapter track (see above).
    cmd += ["-map_chapters", "0"]
    # The original's layout: an MP4 recorded as fast-start gets its index
    # back in front. Only True asks; False, None and a manifest from before
    # the layout was recorded all leave the muxer's default.
    if out_fmt in ("mp4", "mov") and manifest.get("faststart") is True:
        cmd += ["-movflags", "+faststart"]
    cmd += ["-f", out_fmt, output_path]
    return cmd


def _format_tag_args(manifest: dict) -> list[str]:
    """
    The file's own tags — its title and the like, as opposed to each
    stream's.

    They need saying explicitly. The per-stream -map_metadata above, which
    stops a track inheriting the processed file's tags, also stops FFmpeg
    copying the file-level ones, so a restore used to come out with none.

    With the original's tags recorded (manifest["format_tags"]), nothing is
    copied from the processed file — a converted file's leftovers, an MP4's
    brand keys in a Matroska, would otherwise ride along — and each recorded
    tag is written back. A tag the muxer owns, such as Matroska's ENCODER,
    may still be overwritten by it.

    An MP4 original's own items ("itunes_tags") are put back over the last
    one here once the file is written, which makes room for them
    (itunes_tags.put_back, from revert_restore).

    A manifest from before they were recorded has no "format_tags" key at
    all, as opposed to an empty dict for a file that had none. For those the
    processed file's tags are copied: exact after a job that kept the
    container, and the best there is after one that did not.
    """
    if "format_tags" not in manifest:
        return ["-map_metadata:g", "0:g"]
    args = ["-map_metadata:g", "-1"]
    room = itunes_tags.room_for(itunes_tags.unpack(manifest))
    for key, value in [*manifest["format_tags"].items(), *room.items()]:
        args += ["-metadata", f"{key}={value}"]
    return args


# ── Executor — main remux ───────────────────────────────────────────────────────


async def execute_ffmpeg(
    input_path: str,
    output_path: str,
    decision: ProcessingDecision,
    all_tracks: list[dict],
    job_id: int,
    progress_callback: Callable[[FFmpegProgress], Awaitable[None]] | None = None,
    timeout_seconds: float | None = None,
    before_staging: Callable[[str], Awaitable[str | None]] | None = None,
    before_swap: Callable[[], Awaitable[str | None]] | None = None,
    on_swap_ready: Callable[[list[tuple[str, str]]], Awaitable[str | None]] | None = None,
) -> FFmpegResult:
    """
    Run FFmpeg asynchronously.

    • Writes to a temp file in TEMP_DIR (typically a RAM-backed or fast
      cache location), then moves to output_path on success.  This keeps
      FFmpeg I/O off the main array while it is running, avoiding contention
      with other array activity.  The final move is a sequential write to
      the array and does not compete with encode I/O.
    • Parses -progress pipe:1 output to emit FFmpegProgress objects.
    • Always cleans up the temp file on failure.

    Thin adapter over the shared run_staged_subprocess() executor in
    subprocess_runner.py — this function only handles what's specific to
    the main remux: building the temp path, building the FFmpeg command,
    describing the current action, and translating raw progress snapshots
    into FFmpegProgress objects. The subprocess spawn/drain/stage/cleanup
    machinery itself lives in the shared module (also used by forge.py).
    """
    # Stage in TEMP_DIR (e.g. /tmp/remuxarr) when space allows; fall back
    # to the output file's own directory when TEMP_DIR is too full.
    #
    # The temp filename is derived from job_id, NOT the source/output
    # filename — deliberately. Appending ".remuxarr_tmp" (13 bytes) to an
    # already-long filename can push it past the 255-byte NAME_MAX most
    # Linux filesystems enforce per path component, even when the FINAL
    # filename (without the suffix) is comfortably under that limit. A
    # multi-episode file with several episode titles joined together by
    # Sonarr's naming format is exactly the kind of filename this hits —
    # confirmed in production: a 247-byte original filename failed with
    # "File name too long" purely because of the 260-byte temp version.
    # job_id is always short and always unique, so this eliminates the
    # whole class of failure rather than just raising the threshold.
    tmp_dir     = _pick_temp_dir(input_path)
    temp_output = os.path.join(tmp_dir, f"job_{job_id}.remuxarr_tmp")
    os.makedirs(tmp_dir, exist_ok=True)

    # Get duration once for percentage calculation. Before the covers are
    # copied out, so nothing awaits between that and the try that removes
    # them: a job cancelled in between would leave them behind.
    duration = await probe_duration(input_path)
    current_action = _describe_action(decision)

    # mkvmerge first, for a Matroska job it keeps more of; FFmpeg below for
    # every other job, and for this one if mkvmerge's attempt is thrown away.
    plan = await plan_mkvmerge(input_path, decision, all_tracks, job_id)
    if plan is not None:
        attempt = await _run_mkvmerge(
            plan, input_path, output_path, temp_output, decision, all_tracks, job_id,
            current_action, progress_callback, timeout_seconds, before_staging,
            before_swap, on_swap_ready)
        if attempt is not None:
            return attempt

    extra = await _prepare_extra_streams(input_path, decision, tmp_dir, job_id)
    covers = extra.covers
    if extra.error:
        return FFmpegResult(success=False, output_path=None, error=extra.error,
                            output_size=None)
    cmd = build_ffmpeg_command(input_path, temp_output, decision, all_tracks,
                               covers=covers,
                               mp4_covers=extra.mp4_covers,
                               data_streams=extra.data_streams,
                               creation_time=extra.creation_time,
                               dolby_vision=extra.dolby_vision,
                               mp4_tags=extra.mp4_tags,
                               chapter_titles=extra.chapter_titles,
                               generate_times=extra.generate_times)

    logger.info("FFmpeg command:\n  %s", itunes_tags.for_log(cmd))

    async def on_progress_line(progress_kv: dict[str, str]) -> None:
        if not progress_callback or not duration:
            return
        secs  = parse_out_time_seconds(progress_kv)
        pct   = min(100.0, (secs / duration * 100)) if duration > 0 else 0.0
        await progress_callback(
            FFmpegProgress(
                percent=subprocess_percent(pct),
                current_action=current_action,
            )
        )

    # Handed temp_output, not output_path — see execute_ffmpeg_combined's
    # identical wrapper for why the distinction matters on an in-place remux.
    async def _before_staging() -> str | None:
        await _put_back_after_ffmpeg(input_path, temp_output, decision, all_tracks, job_id)
        return await before_staging(temp_output) if before_staging else None

    try:
        result = await run_staged_subprocess(
            cmd,
            [StagedOutput(temp_path=temp_output, final_path=output_path)],
            on_progress_line=on_progress_line,
            stderr_tail_lines=30,
            timeout_seconds=timeout_seconds,
            before_staging=_before_staging,
            on_staging_progress=_staging_progress(progress_callback),
            before_swap=before_swap,
            on_swap_ready=on_swap_ready,
            ownership_from=input_path,
        )
    finally:
        discard_cover_art(covers)

    if not result.success:
        # Original only logged the genuine-FFmpeg-failure case (non-zero
        # exit), not the "temp file missing after a clean exit" edge case
        # — preserve that distinction. A file that could not be read to its
        # end also exits 0, and is logged like the time limit (unread).
        # No exit code means the run was stopped at its time limit: that is
        # the only result run_staged_subprocess returns without one. Logged
        # with its reason; it used to be either skipped or formatted with
        # %d, which raised inside logging and left a traceback instead.
        if result.returncode is None or result.unread:
            logger.error("Job %d: FFmpeg failed: %s", job_id, result.error)
        elif result.returncode != 0:
            logger.error("Job %d: FFmpeg failed (rc=%d):\n%s",
                         job_id, result.returncode, result.error)
        return FFmpegResult(
            success=False, output_path=None, error=result.error, output_size=None
        )

    output_size = os.path.getsize(output_path)
    logger.info(
        "Job %d: FFmpeg success → %s (%.1f MB)",
        job_id, output_path, output_size / 1024 / 1024,
    )
    return FFmpegResult(
        success=True, output_path=output_path, error=None, output_size=output_size
    )


# ── Executor — subtitle extraction ──────────────────────────────────────────────


async def execute_subtitle_extraction(
    input_path: str,
    stream_index: int,
    output_srt_path: str,
    job_id: int,
    timeout_seconds: float | None = None,
    before_swap: Callable[[], Awaitable[str | None]] | None = None,
    on_swap_ready: Callable[[list[tuple[str, str]]], Awaitable[str | None]] | None = None,
) -> ExtractionResult:
    """
    Extract a single subtitle stream to an external .srt file.

    Stages through TEMP_DIR so the intermediate file never lands on the
    array during extraction — consistent with the main remux executor.
    On success, moves the completed .srt to output_srt_path.

    Thin adapter over run_staged_subprocess() — this function only handles
    what's specific to subtitle extraction: temp path, command building, and
    translating the result into an ExtractionResult. The subprocess machinery
    lives in subprocess_runner.py.

    NOTE: unlike execute_ffmpeg(), exceptions are caught and returned as
    ExtractionResult(success=False) rather than re-raised. worker.py's
    two-pass fallback path calls this in a loop and checks the result
    object — it expects a result, not a raised exception.

    timeout_seconds is the job timeout, applied to this one command the
    same way execute_ffmpeg applies it to the remux. It used to be absent,
    so the job_timeout_minutes setting reached the remux and the combined
    pass but not this: an extraction FFmpeg that hung held its worker slot
    until Abort or a restart. It reads the same source file the remux does,
    so whatever can hang one can hang the other.

    before_swap is awaited once the .srt has been copied beside its
    destination and before it replaces anything, as for the remux; an error
    string from it fails the extraction with nothing written.
    """
    # See execute_ffmpeg's docstring for why the temp name is derived from
    # job_id rather than the destination filename. stream_index (already
    # unique per subtitle track) distinguishes multiple SRT extractions
    # within the same job from each other.
    tmp_dir     = _pick_temp_dir(input_path)
    temp_output = os.path.join(tmp_dir, f"job_{job_id}_srt_{stream_index}.remuxarr_tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    cmd = build_extract_subtitle_command(input_path, stream_index, temp_output)

    logger.info("Subtitle extraction command:\n  %s", " ".join(cmd))

    try:
        result = await run_staged_subprocess(
            cmd,
            [StagedOutput(temp_path=temp_output, final_path=output_srt_path)],
            # No on_progress_line — build_extract_subtitle_command does not
            # include -progress pipe:1 so stdout is empty. run_staged_subprocess
            # always drains stdout, but it just reaches EOF immediately here.
            on_progress_line=None,
            stderr_tail_lines=30,
            timeout_seconds=timeout_seconds,
            before_swap=before_swap,
            on_swap_ready=on_swap_ready,
            # A subtitle written beside the media belongs to whoever the
            # media file does.
            ownership_from=input_path,
        )

        if not result.success:
            # Only log for genuine FFmpeg failures (rc != 0), not for the
            # "temp file missing after a clean exit" edge case — matches the
            # original asymmetric logging behaviour. unread is a file FFmpeg
            # could not read to its end, for which it exits 0 as well.
            # No exit code means the run was stopped at its time limit: that is
            # the only result run_staged_subprocess returns without one. Logged
            # with its reason; it used to be either skipped or formatted with
            # %d, which raised inside logging and left a traceback instead.
            if result.returncode is None or result.unread:
                logger.error("Job %d: subtitle extraction failed (stream %d): %s",
                             job_id, stream_index, result.error)
            elif result.returncode != 0:
                logger.error(
                    "Job %d: subtitle extraction failed (stream %d, rc=%d): %s",
                    job_id, stream_index, result.returncode, result.error,
                )
            return ExtractionResult(success=False, output_path=None, error=result.error)

        logger.info("Job %d: subtitle extracted → %s", job_id, output_srt_path)
        return ExtractionResult(success=True, output_path=output_srt_path, error=None)

    except Exception as exc:
        # run_staged_subprocess already cleaned up temp_output before re-raising.
        cleanup_temp_file(temp_output)
        return ExtractionResult(success=False, output_path=None, error=str(exc))


# ── Path helpers ───────────────────────────────────────────────────────────────


def determine_output_path(input_path: str, decision: ProcessingDecision) -> str:
    """
    Return the target output path.

    • Genuine container conversion (a change_container action exists):
      same directory, extension derived from target_container.
    • Everything else: same path, byte-for-byte (temp→rename keeps it
      atomic) — including containers whose normalised name differs from
      their real extension.

    The rename is gated on an actual change_container ACTION, not on
    extension/suffix comparison. The previous implementation compared
    decision.output_extension (derived from the NORMALISED container
    name) against the file's real suffix and renamed on any mismatch —
    which silently renamed files whose extension legitimately differs
    from their normalised container name: a .m2ts (normalised "ts")
    processed for ANY reason — even a pure track drop — was written to
    Movie.ts, with no change_container action, no mention in the reason,
    and the original deleted at the old path after success; .m4v/.mov
    (normalised "mp4") were renamed to .mp4 the same way. Nothing
    informed Plex/Sonarr/Radarr of those renames.
    ProcessingDecision.output_extension was removed entirely at
    the same time, since carrying a second, derivable field alongside
    target_container is exactly what produced the divergence.
    """
    p = Path(input_path)
    has_container_change = any(
        a.action_type == "change_container" for a in decision.actions
    )
    if has_container_change:
        new_ext = f".{decision.target_container}"
        if new_ext != p.suffix.lower():
            return str(p.parent / (p.stem + new_ext))
    return input_path


def _pick_temp_dir(reference_path: str) -> str:
    """
    Pick the best directory for a temp output file.

    Prefers TEMP_DIR (often RAM-backed tmpfs on Unraid — fast, avoids array
    I/O during encoding).  Falls back to the directory that contains the
    reference path (the output/source file on the array) when TEMP_DIR does
    not have enough free space, cannot be written to, or does not exist
    and cannot be created.

    Why this matters: tmpfs on Unraid is sized to a fraction of system RAM.
    A large video file (2–4 GB) can easily exhaust it, producing the
    misleading "No space left on device" error even though the array has
    plenty of room.  Checking first and falling back keeps the fast-path
    benefit while safely handling files that exceed available RAM.

    A TEMP_DIR this process cannot write to used to be chosen all the same,
    so every job, AC3 Forge run and revert failed with "Permission denied"
    before touching the file (measured with the real app running as 99:100
    and TEMP_DIR root's, mode 755). PUID's entrypoint gives TEMP_DIR away,
    so that is left to a container started with --user, a temp folder
    mounted read-only (which refuses root too) and one whose owner changes
    while the app runs. Each of those now falls back, as a full one does.
    """
    preferred = app_settings.TEMP_DIR
    try:
        os.makedirs(preferred, exist_ok=True)
    except OSError as exc:
        # Its own message. A failed create used to fall to the general
        # except below, which logged "Could not check TEMP_DIR space
        # ([Errno 13] Permission denied ...)" and so blamed space. Reached
        # only when TEMP_DIR is missing: app.config creates it at import
        # when it can, and an existing one passes here whatever its mode.
        logger.warning(
            "TEMP_DIR %s cannot be created as %d:%d (%s); falling back "
            "to source directory", preferred, os.getuid(), os.getgid(),
            exc.strerror or exc,
        )
        return _beside(reference_path)
    try:
        # W_OK and X_OK both: creating a file needs search permission on the
        # directory as well as write. Measured as 99:100 against a real
        # create and a real FFmpeg write in nine shapes of directory (root's
        # at 755, 777 and 1777, group-writable, the user's own at 555, 300,
        # 600 and 755, a read-only mount): W_OK | X_OK agreed with both in
        # every one, as root too, and W_OK alone said yes for the user's own
        # at 600, where the create fails. os.access asks about the real ids,
        # which are the effective ones under --user and after the
        # entrypoint's setuid (measured). Asked rather than proven with a
        # probe file, which agreed as well but writes on every call and is
        # left behind by a kill.
        if not os.access(preferred, os.W_OK | os.X_OK):
            logger.warning(
                "TEMP_DIR %s cannot be written to as %d:%d; falling back "
                "to source directory", preferred, os.getuid(), os.getgid(),
            )
            return _beside(reference_path)
        # How large is the reference file?  Use it as the size estimate for
        # the temp output (remuxed output is typically similar size to input).
        try:
            needed = os.path.getsize(reference_path)
        except OSError:
            needed = 0
        # Add 10 % headroom; always require at least 256 MB free.
        needed = max(int(needed * 1.1), 256 * 1024 * 1024)
        free = shutil.disk_usage(preferred).free
        if free >= needed:
            return preferred
        logger.warning(
            "TEMP_DIR %s only has %.1f MB free (need %.1f MB for %s); "
            "falling back to source directory",
            preferred, free / 1024 / 1024, needed / 1024 / 1024,
            os.path.basename(reference_path),
        )
    except Exception as exc:
        logger.warning("Could not check TEMP_DIR space (%s); falling back", exc)

    return _beside(reference_path)


def _beside(reference_path: str) -> str:
    """_pick_temp_dir's fallback: the folder holding the reference file (on
    the array)."""
    fallback = os.path.dirname(reference_path)
    return fallback if fallback else "."


# ── Executor — combined remux + subtitle extraction ───────────────────────────


async def execute_ffmpeg_combined(
    input_path:           str,
    output_path:          str,
    decision:             ProcessingDecision,
    all_tracks:           list[dict],
    subtitle_extractions: list[tuple[int, str]],  # (stream_index, srt_dest_path)
    job_id:               int,
    progress_callback:    Callable[[FFmpegProgress], Awaitable[None]] | None = None,
    timeout_seconds:      float | None = None,
    before_staging:       Callable[[str], Awaitable[str | None]] | None = None,
    before_swap:          Callable[[], Awaitable[str | None]] | None = None,
    on_swap_ready:        Callable[[list[tuple[str, str]]], Awaitable[str | None]] | None = None,
) -> tuple[FFmpegResult, list[ExtractionResult]]:
    """
    Single-pass combined remux + subtitle extraction.

    Reads the source file ONCE and writes all outputs simultaneously:
      • The remuxed media file (to TEMP_DIR, then moved to output_path)
      • Each subtitle .srt file  (to TEMP_DIR, then moved to its dest path)

    On HDD arrays this halves the read I/O vs. the two-pass approach (one
    FFmpeg call for extraction + one for remux), which is the dominant cost
    for "Extract N subtitles to external SRT" jobs.

    Returns (FFmpegResult, [ExtractionResult, ...]) — one ExtractionResult
    per entry in subtitle_extractions, in the same order.

    before_staging, if given, is awaited with the path of the finished main
    output while it is still a temp file and every original is untouched —
    the first point where the source and the result both exist. Returning an
    error string from it aborts the whole run with nothing swapped into
    place. before_swap is the last such point, after the copy to the
    destination, and is passed straight through. See run_staged_subprocess
    for the full contract of both.

    Thin adapter over run_staged_subprocess(): the main output AND every
    SRT sidecar are passed to it as one staged set, so all outputs land
    together or none do.

    WHY all-or-nothing (this is a deliberate contract change):
    an earlier version staged only the main output through
    run_staged_subprocess and moved the SRT temps itself with
    partial-success semantics — a missing SRT temp after a successful
    main-file move reported only that SRT as failed, a log warning was
    emitted, and the job still recorded SUCCESS. That combination was a
    silent-data-loss mechanism: extracted subtitles are removed from the
    muxed output, so "main file staged, sidecar missing" means the
    subtitle no longer exists anywhere — gone from the media file, never
    written to disk — with nothing but a log line to show for it (and,
    on a container change, the original deleted right after).

    The partial-success contract only ever made sense when moves were
    destructive (delete original, then move) — "rolling back" the main
    file was impossible, so salvaging it was the least-bad option. Since
    run_staged_subprocess switched to two-phase staging (verify every
    temp, stage every .part, THEN swap), nothing is touched until all
    outputs are known good: a missing or unstageable SRT now fails the
    whole run with the source file byte-for-byte untouched, and a plain
    retry gets a clean second attempt. All-or-nothing is strictly safer
    and no longer costs anything.
    """
    tmp_dir   = _pick_temp_dir(input_path)
    os.makedirs(tmp_dir, exist_ok=True)

    # ── Build the combined command ─────────────────────────────────────────
    # See execute_ffmpeg's docstring for why this is derived from job_id
    # rather than the destination filename.
    temp_main = os.path.join(tmp_dir, f"job_{job_id}.remuxarr_tmp")

    # Before the covers are copied out; see execute_ffmpeg.
    duration       = await probe_duration(input_path)
    current_action = _describe_action(decision)

    # mkvmerge for the main file of a Matroska job it keeps more of, with
    # the subtitles extracted by one FFmpeg pass first; the combined run
    # below for every other job, and for this one if that is thrown away.
    plan = await plan_mkvmerge(input_path, decision, all_tracks, job_id)
    if plan is not None:
        attempt = await _combined_through_mkvmerge(
            plan, input_path, output_path, temp_main, tmp_dir, decision, all_tracks,
            subtitle_extractions, job_id, duration, current_action, progress_callback,
            timeout_seconds, before_staging, before_swap, on_swap_ready)
        if attempt is not None:
            return attempt

    extra = await _prepare_extra_streams(input_path, decision, tmp_dir, job_id)
    covers = extra.covers
    if extra.error:
        return (
            FFmpegResult(success=False, output_path=None, error=extra.error,
                         output_size=None),
            [ExtractionResult(success=False, output_path=None, error=extra.error)
             for _ in subtitle_extractions],
        )
    # Base command up to (and including) the format/movflags flags
    main_cmd = build_ffmpeg_command(input_path, temp_main, decision, all_tracks,
                                    covers=covers,
                                    mp4_covers=extra.mp4_covers,
                                    data_streams=extra.data_streams,
                                    creation_time=extra.creation_time,
                                    dolby_vision=extra.dolby_vision,
                                    mp4_tags=extra.mp4_tags,
                                    chapter_titles=extra.chapter_titles,
                                    generate_times=extra.generate_times)

    # Append subtitle output specs after the main output.
    # Each gets its own temp path in the same tmp_dir. stream_idx is
    # already unique per subtitle track, distinguishing multiple SRT
    # extractions within the same job from each other and from the main
    # video temp above.
    srt_temps: list[str] = []
    for stream_idx, srt_dest in subtitle_extractions:
        srt_tmp = os.path.join(tmp_dir, f"job_{job_id}_srt_{stream_idx}.remuxarr_tmp")
        srt_temps.append(srt_tmp)
        main_cmd += [
            "-map", f"0:{stream_idx}",
            "-c:s", "srt",
            "-f", "srt",
            srt_tmp,
        ]

    logger.info("FFmpeg command (combined):\n  %s", itunes_tags.for_log(main_cmd))

    # ── Progress adapter ───────────────────────────────────────────────────
    async def on_progress_line(progress_kv: dict[str, str]) -> None:
        if not progress_callback or not duration:
            return
        secs  = parse_out_time_seconds(progress_kv)
        pct   = min(100.0, (secs / duration * 100)) if duration > 0 else 0.0
        await progress_callback(FFmpegProgress(
            percent=subprocess_percent(pct),
            current_action=current_action,
        ))

    # ── Run via shared executor — ALL outputs staged as one set ────────────
    # Main file first, then each SRT in subtitle_extractions order.
    # run_staged_subprocess owns every temp from here on: it verifies all
    # of them exist post-run, stages all of them as .part files, and only
    # then swaps them into place — so any missing/unstageable output
    # (including an SRT) fails the whole run with every original
    # untouched, and its cleanup paths (failure, timeout, cancellation,
    # exception) already cover the SRT temps too. The copied-out covers are
    # inputs it does not know about, so they are discarded here instead.
    staged_outputs = [StagedOutput(temp_path=temp_main, final_path=output_path)]
    staged_outputs += [
        StagedOutput(temp_path=srt_tmp, final_path=srt_dest)
        for srt_tmp, (_, srt_dest) in zip(srt_temps, subtitle_extractions)
    ]

    # The hook is handed temp_main — the finished output, still in the temp
    # directory. The caller needs the produced file to compare against the
    # source, and output_path does not exist yet at this point in the run
    # (and for an in-place remux still holds the ORIGINAL, which is the
    # opposite of what a caller asking for "the output" wants).
    async def _before_staging() -> str | None:
        await _put_back_after_ffmpeg(input_path, temp_main, decision, all_tracks, job_id)
        return await before_staging(temp_main) if before_staging else None

    try:
        result = await run_staged_subprocess(
            main_cmd,
            staged_outputs,
            on_progress_line=on_progress_line,
            stderr_tail_lines=30,
            timeout_seconds=timeout_seconds,
            before_staging=_before_staging,
            on_staging_progress=_staging_progress(progress_callback),
            before_swap=before_swap,
            on_swap_ready=on_swap_ready,
            ownership_from=input_path,
        )
    finally:
        discard_cover_art(covers)

    if not result.success:
        # Log only for genuine FFmpeg failures (rc != 0), not for the
        # missing-temp edge case — matches original asymmetric logging.
        # unread is a file FFmpeg could not read to its end, for which it
        # exits 0 as well.
        # No exit code means the run was stopped at its time limit: that is
        # the only result run_staged_subprocess returns without one. Logged
        # with its reason; it used to be either skipped or formatted with
        # %d, which raised inside logging and left a traceback instead.
        if result.returncode is None or result.unread:
            logger.error("Job %d: FFmpeg (combined) failed: %s", job_id, result.error)
        elif result.returncode != 0:
            logger.error(
                "Job %d: FFmpeg (combined) failed (rc=%d):\n%s",
                job_id, result.returncode, result.error,
            )
        fail = FFmpegResult(
            success=False, output_path=None, error=result.error, output_size=None
        )
        srt_fails = [
            ExtractionResult(success=False, output_path=None, error=result.error)
            for _ in subtitle_extractions
        ]
        return fail, srt_fails

    output_size = os.path.getsize(output_path)
    logger.info("Job %d: FFmpeg success → %s (%.1f MB)",
                job_id, output_path, output_size / 1024 / 1024)
    main_result = FFmpegResult(
        success=True, output_path=output_path, error=None, output_size=output_size
    )

    # All-or-nothing: success above means every SRT was staged alongside
    # the main file — report and log them all as extracted.
    srt_results: list[ExtractionResult] = []
    for _, srt_dest in subtitle_extractions:
        logger.info("Job %d: subtitle extracted → %s", job_id, srt_dest)
        srt_results.append(ExtractionResult(success=True, output_path=srt_dest, error=None))

    return main_result, srt_results


# ── mkvmerge, for the Matroska jobs FFmpeg would strip ───────────────────────
#
# mkvtoolnix.py says what FFmpeg drops from a Matroska file and why mkvmerge
# is not used for every one. A job keeping a file Matroska goes to mkvmerge
# only when its output would hold something FFmpeg drops and nothing
# measured to change under mkvmerge can reach it (plan_mkvmerge). Then:
#
#   1. mkvmerge writes the temp file, and what it wrote is counted against
#      what the source holds (_packets_missing);
#   2. the source's date goes back onto it as stored (mkvmerge writes the
#      time it ran), and the output is checked against the source for what
#      mkvmerge could have done differently from FFmpeg (_finish_mkvmerge_output);
#   3. the job's own checks run as after FFmpeg: tags, Dolby Vision, the
#      revert point's capture (the worker's before_staging), and staging.
#
# A non-zero exit (1 is warnings: a text subtitle that is not UTF-8, whose
# bytes it replaced), a temp file missing, or a failed check in step 1 or 2
# throws the output away and runs the job through FFmpeg as before, so a
# job is never worse than it was. A refusal by the job's own checks is not
# retried: it can mean the source changed, and FFmpeg would be refused too.


@dataclass(frozen=True)
class MkvmergePlan:
    reasons: list[str]          # what mkvmerge keeps here, for the log
    info: "mkvtoolnix.MatroskaInfo"
    probe: dict                 # ffprobe's own output for the source
    date_utc: int | None        # the source's DateUTC as stored, None for none
    kept: list[int]
    retagged: dict[int, str]
    input_path: str
    # The attachments the output holds, by mkvmerge's ids; None for all.
    attachments: list[int] | None = None


async def plan_mkvmerge(input_path: str, decision: ProcessingDecision,
                        all_tracks: list[dict], job_id: int) -> MkvmergePlan | None:
    """
    Whether this job goes to mkvmerge: a Matroska kept Matroska, with
    MKVToolNix there, whose output would hold something FFmpeg drops
    (mkvtoolnix.benefits) and nothing that keeps it with FFmpeg
    (mkvtoolnix.blockers). None for FFmpeg. Logs why, whenever mkvmerge
    would have kept something.
    """
    if decision.source_container != "mkv" or decision.target_container != "mkv":
        return None
    if not mkvtoolnix.available():
        return None
    loop = asyncio.get_running_loop()
    info = await loop.run_in_executor(None, mkvtoolnix.read_matroska, input_path)
    if info is None:
        logger.info("Job %d: MKVToolNix could not read %s; remuxing with FFmpeg",
                    job_id, input_path)
        return None
    kept = mkvtoolnix.kept_track_ids(decision, all_tracks)
    retagged = mkvtoolnix.retagged_languages(decision)
    reasons = mkvtoolnix.benefits(info, kept, retagged)
    if not reasons:
        return None
    try:
        probe = await loop.run_in_executor(None, probe_file, input_path,
                                           app_settings.FFPROBE_PATH)
        date_utc = await loop.run_in_executor(None, mkvtoolnix.read_date_utc, input_path)
    except (ProbeError, mkvtoolnix.DateUnreadable, OSError) as exc:
        logger.info("Job %d: remuxing with FFmpeg, though mkvmerge would keep %s: "
                    "%s", job_id, "; ".join(reasons), exc)
        return None
    stopped = mkvtoolnix.blockers(info, probe, kept, retagged, input_path)
    # Only those that are attachments: one stored as a video track is left
    # out with the tracks (kept_track_ids).
    dropped = dropped_covers(decision) - {t["stream_index"] for t in all_tracks}
    attachments = mkvtoolnix.attachments_kept(info, probe, dropped) if dropped else None
    if dropped and attachments is None:
        stopped.append("mkvmerge lists its attachments differently from ffprobe")
    if stopped:
        logger.info("Job %d: remuxing with FFmpeg, though mkvmerge would keep %s: %s",
                    job_id, "; ".join(reasons), "; ".join(stopped))
        return None
    logger.info("Job %d: remuxing with mkvmerge, which keeps %s", job_id, "; ".join(reasons))
    return MkvmergePlan(reasons, info, probe, date_utc, kept, retagged, input_path, attachments)


def _tracks_of(probe: dict) -> dict[int, dict]:
    return {s.get("index"): s for s in probe.get("streams", [])
            if s.get("codec_type") in ("video", "audio", "subtitle")
            and not (s.get("disposition") or {}).get("attached_pic")}


async def _put_back_after_ffmpeg(input_path: str, produced: str, decision: ProcessingDecision,
                                 all_tracks: list[dict], job_id: int) -> None:
    """
    After FFmpeg wrote a Matroska from a Matroska that mkvmerge would have
    kept more of (mkvtoolnix.benefits), write that back with mkvpropedit
    (mkvtoolnix.put_back_after_job). It stops no job by itself: with nothing
    put back the output is as FFmpeg wrote it, with the reason in the log,
    and the worker refuses the one loss that changes what plays
    (worker.LOST_PLAY_ORDER).
    """
    if not (decision.source_container == decision.target_container == "mkv"
            and mkvtoolnix.available()):
        return

    def put_back() -> tuple[list[str], str | None]:
        info = mkvtoolnix.read_matroska(input_path)
        if info is None:
            return [], None
        kept = mkvtoolnix.kept_track_ids(decision, all_tracks)
        retagged = mkvtoolnix.retagged_languages(decision)
        reasons = mkvtoolnix.benefits(info, kept, retagged)
        return reasons, (mkvtoolnix.put_back_after_job(input_path, produced, kept, retagged)
                         if reasons else None)

    reasons, problem = await asyncio.get_running_loop().run_in_executor(None, put_back)
    if problem:
        logger.warning("Job %d: FFmpeg dropped %s, not put back: %s",
                       job_id, "; ".join(reasons), problem)
    elif reasons:
        logger.info("Job %d: put back what FFmpeg drops: %s", job_id, "; ".join(reasons))


async def _packets_missing(plan: MkvmergePlan, produced: str,
                           timeout_seconds: float | None) -> str | None:
    """
    None when mkvmerge's output holds as much of every track the job keeps as
    FFmpeg reads of it; otherwise what is wrong, and the job runs through
    FFmpeg instead.

    mkvmerge passes over a block it cannot read, exits 0 and says nothing. Of
    120 runs with 4 or 64 KB that could not be read, at a random place, every
    one left packets out and seven gave a warning. FFmpeg says that it could
    not read on (unread_input), so where the block still cannot be read the
    job fails there, with the film as it was. That is asked here as well as
    the count: with a block in the last seconds of a film both stop at the
    same packet.

    mkvmerge writes how many packets each track holds into every file it
    makes, so a source it made needs no more than a look at both files' tags.
    A source without the count, one FFmpeg wrote, or whose count does not
    agree, as it can have been copied from a longer film, is read again and
    counted. Before _finish_mkvmerge_output, whose mkvpropedit can take the
    output's count away with its other tags.

    More than FFmpeg reads is no loss. The two read the same of most films
    that are only damaged, but one wrong byte can cost FFmpeg the rest of a
    cluster, up to five seconds, where mkvmerge goes on. Of 480 small films
    damaged at random mkvmerge kept more of 25, and FFmpeg of 9.

    PCM is compared by its bytes. It has no packets of its own, and mkvmerge
    cuts it anew.
    """
    try:
        probe = await asyncio.get_running_loop().run_in_executor(
            None, probe_file, produced, app_settings.FFPROBE_PATH)
    except ProbeError as exc:
        return f"could not be counted: {exc}"
    source = _tracks_of(plan.probe)
    wrote = list(zip(plan.kept, _tracks_of(probe).values()))
    counts = [(mkvtoolnix.packet_count(stream), mkvtoolnix.packet_count(source[index]))
              for index, stream in wrote]
    if all(count is not None and count == own for count, own in counts):
        return None
    read, unread = await read_tracks(plan.input_path, plan.kept, timeout_seconds)
    if unread:
        return f"could not be counted: {unread}"
    for index, stream in wrote:
        pcm = (stream.get("codec_name") or "").startswith("pcm_")
        count = (mkvtoolnix.byte_count if pcm else mkvtoolnix.packet_count)(stream)
        if count is None or index not in read:
            return "could not be counted"
        whole = read[index].size if pcm else read[index].packets
        if count < whole:
            return (f"holds {count} {'bytes' if pcm else 'packets'} of track {index}, "
                    f"where FFmpeg reads {whole}")
    return None


def _finish_mkvmerge_output(plan: MkvmergePlan, produced: str) -> str | None:
    """
    Put the source's date on mkvmerge's output, and the tags it dropped
    where any was aimed at an edition (mkvtoolnix.put_back_after_job), then
    check the output for what mkvmerge could have written differently from
    FFmpeg. None when it holds what the job planned; otherwise what is
    wrong, and the job runs through FFmpeg instead. Synchronous: it probes,
    so run it off the loop.

    Checked: the tracks the plan keeps, in its order, each with the
    language tag the source wrote (or the one the job gives it) and the
    same default and forced flags; the date, exactly; and every region a
    kept track had, which is the point of using mkvmerge at all. The job's
    own checks of the file's tags and Dolby Vision follow in the worker.
    """
    if any("edition" in tag.aims for tag in plan.info.tags):
        problem = mkvtoolnix.put_back_after_job(plan.input_path, produced,
                                                plan.kept, plan.retagged)
        if problem:
            # Not a reason to run FFmpeg, which would drop the editions as
            # well. The job's own check of the tags refuses the output.
            logger.warning("mkvmerge dropped tags aimed at chapter editions of %s, not "
                           "put back: %s", plan.input_path, problem)
    try:
        if plan.date_utc is not None:
            mkvtoolnix.write_date_utc(produced, plan.date_utc)
        out = probe_file(produced, app_settings.FFPROBE_PATH)
    except (ProbeError, mkvtoolnix.DateUnreadable, OSError) as exc:
        return f"could not be finished: {exc}"
    source, now = _tracks_of(plan.probe), list(_tracks_of(out).values())
    if [source[i].get("codec_type") for i in plan.kept] != [s.get("codec_type") for s in now]:
        return "does not hold the tracks the job keeps, in its order"
    for index, s in zip(plan.kept, now):
        want = plan.retagged.get(index) or (source[index].get("tags") or {}).get("language")
        got = (s.get("tags") or {}).get("language")
        if (want or "und") != (got or "und"):
            return f"writes track {index}'s language as {got}, not {want}"
        for flag in ("default", "forced"):
            if (source[index].get("disposition") or {}).get(flag) != (s.get("disposition") or {}).get(flag):
                return f"changes track {index}'s {flag} flag"
    made = ((plan.probe.get("format") or {}).get("tags") or {}).get("creation_time")
    now_made = ((out.get("format") or {}).get("tags") or {}).get("creation_time")
    if made != now_made:
        return f"is dated {now_made}, not {made}"
    regions = {t.id: t.language_ietf for t in plan.info.tracks
               if t.id in plan.kept and t.id not in plan.retagged
               and t.language_ietf and "-" in t.language_ietf}
    if regions:
        info = mkvtoolnix.read_matroska(produced)
        written = [t.language_ietf for t in info.tracks] if info else []
        position = {index: n for n, index in enumerate(plan.kept)}
        for index, tag in regions.items():
            n = position[index]
            if n >= len(written) or written[n] != tag:
                return f"loses track {index}'s language {tag}"
    return None


def _from(start: float, pct: float) -> float:
    """A run's own percentage as a percentage of a job that had already
    done `start` of its work before the run began."""
    return min(100.0, start + pct * (100.0 - start) / 100.0)


async def _run_mkvmerge(
    plan: MkvmergePlan,
    input_path: str,
    output_path: str,
    temp_output: str,
    decision: ProcessingDecision,
    all_tracks: list[dict],
    job_id: int,
    current_action: str,
    progress_callback: Callable[[FFmpegProgress], Awaitable[None]] | None,
    timeout_seconds: float | None,
    before_staging: Callable[[str], Awaitable[str | None]] | None,
    before_swap: Callable[[], Awaitable[str | None]] | None,
    on_swap_ready: Callable[[list[tuple[str, str]]], Awaitable[str | None]] | None,
    sidecars: Sequence[StagedOutput] = (),
    progress_from: float = 0.0,
) -> FFmpegResult | None:
    """
    Run the job through mkvmerge (plan_mkvmerge said it goes there). The
    result, or None when the job should run through FFmpeg instead.

    sidecars are subtitles already extracted by FFmpeg (execute_ffmpeg_combined),
    staged with the main file as one set, all or nothing, as a combined run
    stages them. progress_from is where this run's progress starts, as a
    percentage of the job.
    """
    cmd = mkvtoolnix.build_mkvmerge_command(input_path, temp_output, decision, all_tracks,
                                            keep_date=plan.date_utc is not None,
                                            attachments=plan.attachments)
    logger.info("mkvmerge command:\n  %s", " ".join(cmd))
    loop = asyncio.get_running_loop()
    messages: list[str] = []
    rejected: list[str] = []
    refused: list[str] = []

    def parse(line: str) -> dict[str, str] | None:
        if line.startswith(("#GUI#warning", "#GUI#error")):
            messages.append(line[len("#GUI#"):])
        pct = mkvtoolnix.parse_gui_progress(line)
        return None if pct is None else {"percent": str(pct)}

    async def on_progress_line(kv: dict[str, str]) -> None:
        if progress_callback:
            pct = _from(progress_from, float(kv["percent"]))
            await progress_callback(FFmpegProgress(percent=subprocess_percent(pct),
                                                   current_action=current_action))

    async def finish_then_check() -> str | None:
        problem = (await _packets_missing(plan, temp_output, timeout_seconds)
                   or await loop.run_in_executor(None, _finish_mkvmerge_output, plan, temp_output))
        if problem:
            rejected.append(problem)
            return f"mkvmerge's output {problem}"
        if before_staging is None:
            return None
        error = await before_staging(temp_output)
        if error:
            refused.append(error)
        return error

    try:
        result = await run_staged_subprocess(
            cmd,
            [StagedOutput(temp_path=temp_output, final_path=output_path), *sidecars],
            on_progress_line=on_progress_line,
            progress_line_parser=parse,
            stderr_tail_lines=30,
            timeout_seconds=timeout_seconds,
            before_staging=finish_then_check,
            on_staging_progress=_staging_progress(progress_callback),
            before_swap=before_swap,
            on_swap_ready=on_swap_ready,
            ownership_from=input_path,
        )
    except OSError as exc:
        # mkvmerge could not start, though available() found it moments ago.
        logger.warning("Job %d: mkvmerge could not run (%s); remuxing with FFmpeg instead",
                       job_id, exc)
        return None

    if result.success:
        output_size = os.path.getsize(output_path)
        logger.info("Job %d: mkvmerge success → %s (%.1f MB)",
                    job_id, output_path, output_size / 1024 / 1024)
        return FFmpegResult(success=True, output_path=output_path, error=None,
                            output_size=output_size)
    if refused or result.returncode is None:
        # The job's own checks refused it, or it ran out of time: as after FFmpeg.
        return FFmpegResult(success=False, output_path=None, error=result.error,
                            output_size=None)
    if rejected:
        why = rejected[0]
    elif result.returncode != 0:
        why = f"exited {result.returncode}" + (f" ({'; '.join(messages[:3])})" if messages else "")
    else:
        why = result.error or "failed"
    logger.warning("Job %d: mkvmerge %s; remuxing with FFmpeg instead", job_id, why)
    return None


async def _combined_through_mkvmerge(
    plan: MkvmergePlan,
    input_path: str,
    output_path: str,
    temp_main: str,
    tmp_dir: str,
    decision: ProcessingDecision,
    all_tracks: list[dict],
    subtitle_extractions: list[tuple[int, str]],
    job_id: int,
    duration: float | None,
    current_action: str,
    progress_callback: Callable[[FFmpegProgress], Awaitable[None]] | None,
    timeout_seconds: float | None,
    before_staging: Callable[[str], Awaitable[str | None]] | None,
    before_swap: Callable[[], Awaitable[str | None]] | None,
    on_swap_ready: Callable[[list[tuple[str, str]]], Awaitable[str | None]] | None,
) -> tuple[FFmpegResult, list[ExtractionResult]] | None:
    """
    execute_ffmpeg_combined's job with mkvmerge writing the main file: one
    FFmpeg pass writes every subtitle to its temp file (_sidecar_command),
    then _run_mkvmerge writes the main file and stages it with them as one
    set, all or nothing, as a combined run does. The first pass is half the
    job's progress.

    A failed first pass ends the job as a failed combined run would, with
    FFmpeg's own error, so a subtitle that cannot be decoded goes to review
    the same way (worker._is_subtitle_encoding_failure). None when mkvmerge's
    attempt is thrown away: the combined run then does the whole job.
    """
    temps = [(index, os.path.join(tmp_dir, f"job_{job_id}_srt_{index}.remuxarr_tmp"))
             for index, _ in subtitle_extractions]

    def discard() -> None:
        for _, temp in temps:
            cleanup_temp_file(temp)

    def failed(error: str) -> tuple[FFmpegResult, list[ExtractionResult]]:
        return (FFmpegResult(success=False, output_path=None, error=error, output_size=None),
                [ExtractionResult(success=False, output_path=None, error=error)
                 for _ in subtitle_extractions])

    async def on_sidecar_progress(kv: dict[str, str]) -> None:
        if progress_callback and duration:
            pct = min(100.0, parse_out_time_seconds(kv) / duration * 100) / 2
            await progress_callback(FFmpegProgress(percent=subprocess_percent(pct),
                                                   current_action=current_action))

    cmd = _sidecar_command(input_path, temps)
    logger.info("FFmpeg command (subtitles for mkvmerge):\n  %s", " ".join(cmd))
    try:
        # No outputs to stage: these temps are staged with the main file
        # below. The runner gives the run its time limit and its abort.
        sidecar_run = await run_staged_subprocess(
            cmd, [], on_progress_line=on_sidecar_progress, stderr_tail_lines=30,
            timeout_seconds=timeout_seconds)
    except BaseException:
        discard()
        raise
    if not sidecar_run.success:
        discard()
        logger.error("Job %d: FFmpeg (subtitles for mkvmerge) failed: %s",
                     job_id, sidecar_run.error)
        return failed(sidecar_run.error)
    missing = [temp for _, temp in temps if not os.path.exists(temp)]
    if missing:
        discard()
        return failed(f"Temp file(s) missing after command completed: {', '.join(missing)}")

    sidecars = [StagedOutput(temp_path=temp, final_path=dest)
                for (_, temp), (_, dest) in zip(temps, subtitle_extractions)]
    # From here the subtitles' temps are outputs of the mkvmerge run, which
    # removes every one of them on any failure, as it does the main file's.
    result = await _run_mkvmerge(
        plan, input_path, output_path, temp_main, decision, all_tracks, job_id,
        current_action, progress_callback, timeout_seconds, before_staging,
        before_swap, on_swap_ready, sidecars=sidecars, progress_from=50.0)
    if result is None:
        return None
    if not result.success:
        return result, [ExtractionResult(success=False, output_path=None, error=result.error)
                        for _ in subtitle_extractions]
    for _, dest in subtitle_extractions:
        logger.info("Job %d: subtitle extracted → %s", job_id, dest)
    return result, [ExtractionResult(success=True, output_path=dest, error=None)
                    for _, dest in subtitle_extractions]


def _sidecar_command(input_path: str, subtitle_extractions: list[tuple[int, str]]) -> list[str]:
    """
    One FFmpeg pass that writes every subtitle a job extracts and nothing
    else, for a job whose main file mkvmerge writes: two reads of the source
    rather than one per subtitle, as a combined run exists to read a file on
    an array once. Each output is written as a combined run writes it
    (execute_ffmpeg_combined).

    But for its times, whatever the film (KEEP_START). mkvmerge leaves a
    film's where they are, and FFmpeg takes off where it starts: the subtitles
    of an H.264 film whose every track started at 3 s came 3 s before their
    lines. In a combined run FFmpeg moves the film with them.
    """
    cmd = [app_settings.FFMPEG_PATH, *KEEP_START, "-i", input_path, "-y", "-v", "error", "-nostats",
           "-progress", "pipe:1"]
    for stream_idx, temp in subtitle_extractions:
        cmd += ["-map", f"0:{stream_idx}", "-c:s", "srt", "-f", "srt", temp]
    return cmd


# ── Internal helpers ───────────────────────────────────────────────────────────


# Generous for copying one image out; it only guards against a hung FFmpeg,
# which the job's own time limit would not cover, since that starts later.
_COVER_EXTRACTION_TIMEOUT = 120


def _cover_extraction_command(input_path: str, stream_index: int, dest: str) -> list[str]:
    # rawvideo with -c copy writes the stream's one packet as it is, which
    # for an attached picture is the image file itself, byte for byte.
    return [app_settings.FFMPEG_PATH, "-nostdin", "-v", "error", "-y",
            "-i", input_path, "-map", f"0:{stream_index}", "-c", "copy",
            "-f", "rawvideo", dest]


def discard_cover_art(covers: Sequence[CoverArt]) -> None:
    for cover in covers:
        cleanup_temp_file(cover.path)


def cover_attach_args(covers: Sequence[CoverArt]) -> list[str]:
    """
    -attach arguments putting each copied-out cover back. Attached after
    every mapped stream, so FFmpeg numbers them after the attachments the
    command maps, which is what CoverArt.ordinal counts on. Matroska needs a
    mimetype on every attachment, and the copied-out file's name tells
    FFmpeg nothing.
    """
    args: list[str] = []
    for cover in covers:
        args += ["-attach", cover.path,
                 f"-metadata:s:t:{cover.ordinal}", f"mimetype={cover.mimetype}",
                 f"-metadata:s:t:{cover.ordinal}", f"filename={cover.filename}"]
    return args


def find_matroska_covers(probe: dict) -> tuple[list[CoverStream], int]:
    """
    The cover images in a probe result, and how many attachment streams the
    file has. A cover is how FFmpeg's Matroska demuxer reports an image
    attachment: a video stream with the attached_pic disposition and its
    filename and mimetype as tags. An MP4's cover carries no filename, so it
    is not one; "-map 0" keeps that as cover art already.
    """
    streams = probe.get("streams") or []
    attachments = sum(1 for s in streams if s.get("codec_type") == "attachment")
    found = []
    for s in streams:
        tags = s.get("tags") or {}
        if (s.get("codec_type") == "video"
                and (s.get("disposition") or {}).get("attached_pic")
                and tags.get("filename") and tags.get("mimetype")):
            found.append(CoverStream(index=s["index"], filename=tags["filename"],
                                     mimetype=tags["mimetype"]))
    return found, attachments


# The image types FFmpeg's MP4 muxer can store as cover art
# (codec_cover_image_tags, libavformat/movenc.c n8.1.3). The Matroska
# demuxer also reports GIF and TIFF attachments as covers, and mapping one
# of those into an MP4 fails the whole mux at header write ("Could not find
# tag for codec gif"), so they are left out: such a cover is lost in the
# conversion, as fonts are, and a revert point keeps it.
_MP4_COVER_CODECS = frozenset({"mjpeg", "png", "bmp"})


def find_mp4_covers(probe: dict) -> list[int]:
    """
    The stream indices of the covers in a probe result that an MP4 output
    can hold: from an MP4 or a Matroska alike, as both demuxers report a
    cover as a stream with the attached_pic disposition. Copied into an MP4
    each keeps its bytes and its disposition (checked with FFmpeg 8.1.3).
    A still-image track without the flag is a real track, which the
    command maps with the other video already.
    """
    return [s["index"] for s in probe.get("streams") or []
            if (s.get("disposition") or {}).get("attached_pic")
            and s.get("codec_name") in _MP4_COVER_CODECS]


def find_data_streams(probe: dict) -> list[int]:
    """
    The stream indices of the data streams in a probe result that an MP4
    output, written with FFmpeg's MP4 muxer, writes properly
    (probe.MP4_DATA_ENTRIES), so a job keeps them.

    A camera's or a phone's file carries data streams beside its tracks: a
    GoPro's telemetry (bin_data, "gpmd") and timecode (tmcd), an iPhone's
    metadata ("mebx"). No track list holds one, so every job writing the
    file dropped them, and a revert point could not keep them either, as a
    Matroska sidecar holds none ("Only audio, video, and subtitles are
    supported for Matroska"), so the data was gone for good (PARKED 38).
    Copied, a "gpmd" track keeps its packets (checked with FFmpeg 8.1.3).
    An MP4's tmcd is written again by the muxer, last, so in a GoPro file,
    whose timecode comes before its telemetry, the two change places, in
    the job and in a revert.

    Any other data stream FFmpeg cannot write back, an iPhone's metadata
    for one, so no job runs on a file holding one: it is taken for a
    phone's or camera's own recording and left as it is
    (probe.recording_signs). A chapter track ("text") is no data to
    keep: the muxer writes one from the chapters. A real GoPro track and
    the junk ones AC3 Forge and reverts once left (PARKED 37) look alike,
    and both are kept. A Matroska output holds no data stream and is not
    asked about.
    """
    return [s["index"] for s in probe.get("streams") or []
            if s.get("codec_type") == "data" and s.get("codec_tag_string") in MP4_DATA_ENTRIES]


class ExtraStreams(NamedTuple):
    """
    What a job keeps that the track lists leave out (_prepare_extra_streams):
    Matroska covers copied out to attach again, cover streams to map into
    an MP4, data streams to map into an MP4, an error, which stops the
    job, the date the source says it was made, and its Dolby Vision
    streams for an MP4 (build_ffmpeg_command). And whether FFmpeg has to be
    asked when its frames are shown (times_to_generate).
    """
    covers: list[CoverArt]
    mp4_covers: list[int]
    data_streams: list[int]
    error: str | None
    creation_time: str | None = None
    dolby_vision: dict[int, DolbyVision] | None = None
    mp4_tags: dict[str, str] | None = None
    chapter_titles: dict[int, str] | None = None
    generate_times: bool = False


async def copy_out_cover_art(
    input_path: str,
    found: Sequence[CoverStream],
    attachments: int,
    tmp_dir: str,
    temp_stem: str,
    temp_suffix: str,
    label: str,
) -> tuple[list[CoverArt], str | None]:
    """
    Copy each cover in `found` to {temp_stem}_cover_{index}{temp_suffix} in
    tmp_dir. Returns the covers and an error, at most one of them non-empty.

    A cover that cannot be copied out is an error, returned before the
    caller's FFmpeg run starts, so the job fails with the file untouched
    rather than losing the cover. Nothing copied is left behind on an error
    or a cancellation; after a success the caller removes the copies with
    discard_cover_art once its run is over.
    """
    covers: list[CoverArt] = []
    try:
        for n, cover in enumerate(found):
            dest = os.path.join(tmp_dir, f"{temp_stem}_cover_{cover.index}{temp_suffix}")
            error = await _copy_cover_out(input_path, cover.index, dest)
            if error:
                cleanup_temp_file(dest)
                discard_cover_art(covers)
                name = os.path.basename(input_path)
                logger.error("%s: could not copy cover art %s out of %s: %s",
                             label, cover.filename, name, error)
                return [], (f"Could not copy the cover art {cover.filename} out of "
                            f"{name} to keep it, so nothing was done to the file: "
                            f"{error}")
            covers.append(CoverArt(path=dest, filename=cover.filename,
                                   mimetype=cover.mimetype, ordinal=attachments + n,
                                   stream_index=cover.index))
    except BaseException:
        discard_cover_art(covers)
        raise
    return covers, None


async def _prepare_extra_streams(
    input_path: str,
    decision: ProcessingDecision,
    tmp_dir: str,
    job_id: int,
) -> ExtraStreams:
    """
    The source's cover art and data streams, made ready for the output
    (ExtraStreams), with the date it says it was made (probe.creation_time;
    build_ffmpeg_command says why). Both outputs probed for, Matroska and
    MP4, store that date. For an MP4, its Dolby Vision streams too, whose
    record that muxer needs asking for (build_ffmpeg_command). Data streams
    are find_data_streams'; the rest of this is about covers.

    Matroska stores cover art as an image attachment, but FFmpeg's demuxer
    reports one as a video stream with the attached_pic disposition and its
    filename and mimetype as tags. "-map 0:t?" matches attachment streams
    only, so it never caught one, and every job that kept a file as MKV
    dropped its cover. Mapping the stream does not help: the muxer writes
    it as a real still-image video track, which a player can offer as a
    second video. Copying the image out and attaching that file restores it
    exactly.

    An MP4 holds a cover as the image itself in its iTunes metadata, not
    as a track, and FFmpeg's MP4 muxer writes a mapped cover stream there,
    so for an MP4 output the cover streams are mapped (find_mp4_covers).
    Every job writing an MP4 used to drop them all, a Matroska's included,
    as the track lists the command is built from leave covers out.

    A probe failure returns nothing and no error, so the job runs as it
    did before this existed: the worker already decides from stored tracks
    when a probe fails rather than fail the job over it. A cover that is
    there but cannot be copied out is an error; see copy_out_cover_art.
    """
    fmt = output_muxer(decision.target_container)
    if fmt not in ("matroska", "mp4"):
        return ExtraStreams([], [], [], None)
    loop = asyncio.get_running_loop()
    try:
        probe = await loop.run_in_executor(
            None, probe_file, input_path, app_settings.FFPROBE_PATH)
    except ProbeError as exc:
        logger.warning("Job %d: could not probe %s for cover art and data "
                       "streams (%s); running without them", job_id, input_path, exc)
        return ExtraStreams([], [], [], None)

    # The covers the plan drops (remove_cover_art): neither mapped into an
    # MP4 nor copied out to be attached again.
    dropped = dropped_covers(decision)
    made = source_creation_time(probe)
    # A Matroska's tag levels and chapter names, which FFmpeg reads without
    # (mkvtoolnix.mp4_tags, chapter_titles). Without MKVToolNix the job
    # writes what FFmpeg makes of them, as before.
    info = None
    if ("matroska" in ((probe.get("format") or {}).get("format_name") or "")
            and mkvtoolnix.available()):
        info = await loop.run_in_executor(None, mkvtoolnix.read_matroska, input_path)
    titles = mkvtoolnix.chapter_titles(info, probe.get("chapters") or [],
                                       decision.preferred_languages)
    generate_times = await loop.run_in_executor(None, times_to_generate, input_path, probe)
    if fmt == "mp4":
        mp4_covers = [index for index in find_mp4_covers(probe) if index not in dropped]
        # An MP4's own tags are put back once the file is written
        # (worker._put_back_mp4_tags), over a tag that makes room for them.
        room = itunes_tags.room_for(
            await loop.run_in_executor(None, itunes_tags.to_put_back, input_path))
        return ExtraStreams([], mp4_covers, find_data_streams(probe), None, made,
                            dolby_vision(probe), {**mkvtoolnix.mp4_tags(info).metadata, **room},
                            titles, generate_times)
    found, attachments = find_matroska_covers(probe)
    covers, error = await copy_out_cover_art(
        input_path, [cover for cover in found if cover.index not in dropped],
        attachments, tmp_dir, f"job_{job_id}", ".remuxarr_tmp", f"Job {job_id}")
    return ExtraStreams(covers, [], [], error, made, chapter_titles=titles,
                        generate_times=generate_times)


async def copy_cover_out(input_path: str, stream_index: int, dest: str) -> str | None:
    """Copy one cover's image out of a file, byte for byte (a revert's
    covers, restore_layout); None on success, otherwise what went wrong."""
    return await _copy_cover_out(input_path, stream_index, dest)


async def _copy_cover_out(input_path: str, stream_index: int, dest: str) -> str | None:
    """Run the extraction; None on success, otherwise what went wrong."""
    cmd = _cover_extraction_command(input_path, stream_index, dest)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), _COVER_EXTRACTION_TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return f"FFmpeg did not finish within {_COVER_EXTRACTION_TIMEOUT} seconds"
    if proc.returncode != 0:
        return stderr.decode(errors="replace").strip()[-500:] or f"exit {proc.returncode}"
    if not os.path.exists(dest) or not os.path.getsize(dest):
        return "FFmpeg wrote nothing"
    # Half a cover, from an MP4 whose cover could not be read whole.
    return unread_input(cmd, stderr.decode(errors="replace").splitlines())


def _describe_action(decision: ProcessingDecision) -> str:
    has_container  = any(a.action_type == "change_container" for a in decision.actions)
    has_faststart  = any(a.action_type == "add_faststart" for a in decision.actions)
    if has_container:
        return "Remuxing to MP4"
    if has_faststart:
        return "Adding fast start (optimising for streaming)"
    return "Remuxing tracks"
