"""
ffprobe wrapper.

probe_file()          → raw dict from ffprobe JSON output
extract_tracks()      → normalised list of track dicts
extract_format_info() → container / duration / font_attachments
is_faststart_mp4()    → True/False/None (box-level MP4 atom check)
"""
import json
import logging
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Mapping, NamedTuple, Sequence

from app.config import settings as app_settings

logger = logging.getLogger(__name__)

MEDIA_EXTENSIONS = {
    ".mkv", ".mp4", ".avi", ".mov", ".m4v",
    ".ts", ".m2ts", ".wmv", ".flv", ".webm",
}

# Matches "SDH" or "CC" (Closed Captions — US equivalent of SDH) as a whole
# word, case-insensitive.  Both indicate accessibility subtitles and map to
# the .sdh.srt Plex suffix.
# Examples: "SDH", "English (SDH)", "English SDH", "CC", "[CC]", "English [CC]"
_SDH_RE = re.compile(r"\b(SDH|CC)\b", re.IGNORECASE)

# Matches "Forced" as a whole word in a track name tag.
# Many MP4 encoders (e.g. Lavf) store the forced flag as a track name rather
# than setting disposition.forced, so we detect both.
# Examples: "Forced", "English (Forced)", "Forced Subtitles"
_FORCED_RE = re.compile(r"\bForced\b", re.IGNORECASE)

# Matches "Dubtitle" or "Dub" as a whole word (case-insensitive).
# Dubtitles transcribe the dubbed dialogue rather than translating the original
# — common in anime rips.
# Examples: "Dubtitle", "English Dubtitle", "English (Dubtitle)", "Dub"
_DUB_RE = re.compile(r"\b(Dubtitle|Dub)\b", re.IGNORECASE)


# The codec of a track that is encrypted, in place of the one it would have once
# decrypted, which is what ffprobe gives (encrypted.py).
ENCRYPTED = "encrypted"


class ProbeError(Exception):
    pass


# ── Public API ─────────────────────────────────────────────────────────────────

def probe_file(path: str, ffprobe_bin: str | None = None) -> dict:
    """
    Run ffprobe and return the raw parsed JSON.
    Raises ProbeError on any failure.

    With no binary given it runs the one REMUXARR_FFPROBE_PATH names, read
    at each call. The default used to be "ffprobe" from PATH, and the calls
    that left the binary out, the tags check and revert capture and
    matching among them, ran that one instead of the configured one.

    Chapters are asked for so an MP4's chapter track can be told apart
    (chapter_track_indices). Before that, nothing asked, so every revert
    manifest recorded 0 chapters whatever the file had.

    A stream that is encrypted has "encrypted" set, which ffprobe does not
    say of an MP4's (encrypted.mark_encrypted).
    """
    from app.core.encrypted import mark_encrypted

    if ffprobe_bin is None:
        ffprobe_bin = app_settings.FFPROBE_PATH
    cmd = [
        ffprobe_bin,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        path,
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            errors="replace", timeout=120,
        )
    except subprocess.TimeoutExpired:
        raise ProbeError(f"ffprobe timed out: {path}")
    except FileNotFoundError:
        raise ProbeError(f"ffprobe binary not found: {ffprobe_bin}")

    if result.returncode != 0:
        raise ProbeError(f"ffprobe failed for {path}: {result.stderr.strip()}")

    try:
        probe_data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"Cannot parse ffprobe output for {path}: {exc}") from exc
    mark_encrypted(probe_data, path)
    return probe_data


def extract_tracks(probe_data: dict) -> list[dict]:
    """
    Parse ffprobe stream objects into normalised track dicts.
    Only video, audio, and subtitle streams are returned.
    """
    tracks = []
    for stream in probe_data.get("streams", []):
        codec_type = stream.get("codec_type", "")
        if codec_type not in ("video", "audio", "subtitle"):
            continue

        disposition = stream.get("disposition", {})

        # Embedded cover art / thumbnail images are reported by ffprobe as
        # codec_type="video" with the "attached_pic" disposition flag. A
        # cover is not a track, so it is left out here, and with it out of
        # every track list the decision engine judges and build_ffmpeg_command
        # maps as a track. The engine gets covers apart (cover_art), and
        # drops them under remove_cover_art. Kept, they go back on their
        # own: into a Matroska
        # output attached again (ffmpeg.find_matroska_covers,
        # cover_attach_args), into an MP4 mapped after the tracks
        # (ffmpeg.find_mp4_covers). An older comment here said mapping one
        # into MP4 failed with "dimensions not set"; with FFmpeg 8.1 a JPEG,
        # PNG or BMP cover copies into MP4 and keeps attached_pic.
        if codec_type == "video" and disposition.get("attached_pic", 0) == 1:
            continue

        tags = stream.get("tags", {})
        language = (
            tags.get("language")
            or tags.get("LANGUAGE")
            or "und"
        ).lower().strip()
        if language in ("", "none", "null", "undefined"):
            language = "und"

        # Track title / name — both MKV ("title") and MP4 ("name") conventions.
        # FFmpeg 8.1+ exposes the MP4 ©nam atom as "name" in the JSON tags,
        # so no secondary probe or manual atom parsing is needed.
        title = (
            tags.get("title") or tags.get("TITLE")
            or tags.get("name") or tags.get("NAME")
        )

        # SDH / CC detection
        any_tag_is_sdh = any(
            isinstance(v, str) and _SDH_RE.search(v)
            for v in tags.values()
        )

        # Forced detection — check disposition flag AND name/title tag.
        # Many MP4 files set the track name to "Forced" or "English (Forced)"
        # without setting disposition.forced; we treat both equally.
        any_tag_is_forced = any(
            isinstance(v, str) and _FORCED_RE.search(v)
            for v in tags.values()
        )

        # Dubtitle detection
        any_tag_is_dub = any(
            isinstance(v, str) and _DUB_RE.search(v)
            for v in tags.values()
        )

        tracks.append({
            "stream_index":   stream.get("index", 0),
            "track_type":     codec_type,
            "codec":          (ENCRYPTED if stream.get("encrypted")
                               else stream.get("codec_name", "unknown")),
            "language":       language,
            "channels":       stream.get("channels"),
            "channel_layout": stream.get("channel_layout", ""),
            "is_default":     disposition.get("default", 0) == 1,
            "is_forced": (
                disposition.get("forced", 0) == 1
                or bool(title and _FORCED_RE.search(title))
                or any_tag_is_forced
            ),
            "is_hearing_impaired": (
                disposition.get("hearing_impaired", 0) == 1
                or bool(title and _SDH_RE.search(title))
                or any_tag_is_sdh
            ),
            "is_dub": (
                disposition.get("dub", 0) == 1
                or bool(title and _DUB_RE.search(title))
                or any_tag_is_dub
            ),
            "title":          title,
            # Read for the AC3 forge's marker (forge.FORGE_AC3_HANDLER_NAME).
            # FFmpeg writes it as the MP4 track's handler name, and into
            # Matroska as a HANDLER_NAME tag, so both spellings are looked
            # for. It is the one stream tag that survived every job the
            # forge marker has to outlive: titles are lost when a job
            # rewrites an MP4, and a tag of our own when one turns Matroska
            # into MP4 (both measured with the FFmpeg 8.1 the image ships).
            "handler_name":   tags.get("handler_name") or tags.get("HANDLER_NAME"),
        })

    return tracks


# Fonts embedded in a Matroska file. Modern mkvmerge writes a "font/*"
# mimetype, but older versions and other muxers write one of these, and
# some write application/octet-stream and leave only the filename to go
# on — so all three signals are checked.
_LEGACY_FONT_MIMETYPES = frozenset({
    "application/x-truetype-font",
    "application/x-font-ttf",
    "application/x-font-otf",
    "application/vnd.ms-opentype",
    "application/font-sfnt",
})
_FONT_SUFFIXES = frozenset({".ttf", ".otf", ".ttc", ".eot", ".woff", ".woff2"})


def _is_font_attachment(stream: dict) -> bool:
    """Whether an attachment stream is a font, by mimetype or by filename."""
    tags = stream.get("tags") or {}
    mimetype = (tags.get("mimetype") or "").strip().lower()
    if mimetype.startswith("font/") or mimetype in _LEGACY_FONT_MIMETYPES:
        return True
    filename = (tags.get("filename") or "").strip().lower()
    return any(filename.endswith(suffix) for suffix in _FONT_SUFFIXES)


# The still-image codecs FFmpeg 8.1.3 writes into a Matroska as a video
# track, whether mapped from an image file or copied from an attachment. It
# refuses BMP and WebP there ("No bmp codec tag found").
_IMAGE_TRACK_CODECS = frozenset({"mjpeg", "png", "gif", "tiff"})


def _holds_one_picture(stream: dict) -> bool:
    """
    Whether a video track's own figures say it is a single frame: an MP4's
    frame count, mkvmerge's NUMBER_OF_FRAMES, or the DURATION tag FFmpeg and
    mkvmerge both write. FFmpeg gives a lone picture a duration of nothing,
    or of one frame at the 25 a second it reads an image file at. A track
    with none of them says nothing, and is not taken for a picture.
    """
    tags = {key.upper(): value for key, value in (stream.get("tags") or {}).items()}
    if "1" in (stream.get("nb_frames"), tags.get("NUMBER_OF_FRAMES")):
        return True
    try:
        hours, minutes, seconds = tags["DURATION"].split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds) < 1
    except (KeyError, ValueError):
        return False


def cover_tracks(probe_data: dict | None) -> set[int]:
    """
    The video tracks that are a cover image, by stream index.

    Copying every stream of a file that has a cover can turn it into one:
    FFmpeg's Matroska muxer writes an attached picture as a video track,
    with no attached_pic to say what it was. Players then see a file with
    two videos.

    Taken for one only with all three: a still-image codec, a single
    picture, and another video track that is in no such codec, so that the
    film itself is never it. A second video that is MJPEG, and a slideshow,
    have more than one picture.
    """
    tracks = [s for s in (probe_data or {}).get("streams") or []
              if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")]
    if all(s.get("codec_name") in _IMAGE_TRACK_CODECS for s in tracks):
        return set()
    return {s["index"] for s in tracks
            if s.get("codec_name") in _IMAGE_TRACK_CODECS and _holds_one_picture(s)}


def cover_art(probe_data: dict) -> list[list]:
    """
    The cover images in a probe result, as [stream index, name] pairs in
    stream order: the file name a Matroska gives its attachment, or the
    image's codec, as an MP4 stores no name.

    What both demuxers report as a video stream with the attached_pic
    disposition, and a cover stored as a video track (cover_tracks), which
    extract_tracks lists as well. A Matroska's WebP or BMP is not among
    them: FFmpeg 8.1.3 reports it as a plain attachment of no known codec,
    so nothing says it is a picture but its mimetype.

    The pictures of an iTunes film's chapters are left out too. They are a
    track of their own, one picture a chapter, which FFmpeg's demuxer gives
    attached_pic and timed_thumbnails both (mov_read_chapters,
    libavformat/mov.c n8.1).
    """
    covers = []
    as_tracks = cover_tracks(probe_data)
    for s in probe_data.get("streams") or []:
        flags = s.get("disposition") or {}
        attached = (s.get("codec_type") == "video" and flags.get("attached_pic")
                    and not flags.get("timed_thumbnails"))
        if attached or s.get("index") in as_tracks:
            # FFmpeg writes an attachment's name into a track as FILENAME.
            tags = s.get("tags") or {}
            name = (tags.get("filename") or tags.get("FILENAME")
                    or s.get("codec_name") or "image")
            covers.append([s["index"], name])
    return covers


def count_font_attachments(probe_data: dict) -> int:
    """
    How many embedded font attachments the file carries.

    Not derivable from extract_tracks(), which keeps only video, audio and
    subtitle streams — an attachment has never appeared in the track list
    and so cannot reach the decision engine through it.

    It has to reach the decision engine because fonts only exist in a file
    because its styled subtitles reference them by name, and only Matroska
    can hold them. Converting such a file to MP4 drops every font and
    flattens the ASS tracks to SRT: the typesetting that placed text over
    signs in the frame becomes lines at the bottom of the screen, over a
    sign still visible underneath. Nothing fails, and the only symptom is
    subtitles rendering in a fallback typeface some time later.

    Cover art is not counted and never could be: ffprobe reports it as
    codec_type="video" with the attached_pic disposition, not as an
    attachment, and extract_tracks drops it separately.
    """
    return sum(
        1 for stream in probe_data.get("streams", [])
        if stream.get("codec_type") == "attachment"
        and _is_font_attachment(stream)
    )


# The major brand QuickTime writes. ffprobe names a QuickTime file and an
# MP4 alike ("mov,mp4,m4a,3gp,3g2,mj2"), and both normalise to "mp4", so the
# brand is what tells them apart.
QUICKTIME_BRAND = "qt  "


def is_quicktime(probe_data: dict | None) -> bool:
    """
    Whether the probed file is a QuickTime movie rather than an MP4, by its
    major brand. A revert or an AC3 Forge undo writes one back with FFmpeg's
    QuickTime muxer, so it stays one (ffmpeg.output_muxer); no job or add
    starts on one (recording_signs).
    """
    tags = ((probe_data or {}).get("format") or {}).get("tags") or {}
    return tags.get("major_brand") == QUICKTIME_BRAND


# A file's own tags a muxer writes for itself, whatever it is given: the
# MP4 and QuickTime muxers their brand fields, every muxer but AVI's the
# program that wrote the file ("encoder"), the AVI muxer that program as
# "software" (its ISFT chunk). A rewrite changes them however carefully it
# copies the rest, and none is the file's own: lost_file_tags passes them
# over. Each was seen changed by an ordinary job on the test library.
REWRITTEN_TAGS = frozenset({"major_brand", "minor_version", "compatible_brands",
                            "encoder", "software"})


# One line break of a tag, in the forms MKVToolNix writes back as a line feed
# (lost_file_tags).
_LINE_BREAK = re.compile(r"\r*\n|\r")


def _is_rewritten(name: str) -> bool:
    """
    Whether a tag, by the name ffprobe shows, is one of REWRITTEN_TAGS, its
    level before it or not: mkvmerge writes the "encoder" of an MP4 it was
    given as MOVIE/ENCODER, since its version 76.
    """
    return name.lower().rpartition("/")[2] in REWRITTEN_TAGS


def lost_file_tags(source: dict | None, output: dict | None,
                   kept_as: Mapping[tuple[str, str], tuple[str, str]] | None = None,
                   others: Sequence[tuple[str, str]] = ()) -> list[str]:
    """
    The source's own tags, as ffprobe shows them on the file, that the
    output does not have with the same value, by the source's names. Names
    are matched ignoring case, as a Matroska stores them in capitals and an
    MP4 in lower case. Tags the output has and the source does not are no
    concern, nor are REWRITTEN_TAGS.

    A job and an AC3 Forge run refuse to replace a file that would lose any
    (worker._lost_tags_error). FFmpeg's MP4 muxer writes a fixed list of
    tags and no others (mov_write_ilst_box, libavformat/movenc.c, FFmpeg
    8.1.3): an MP4 rewritten as an MP4 lost an iTunes-style file's content
    rating ("iTunEXTC"), cast ("iTunMOVI"), purchase date, rating and sort
    name, measured with a real job. Those are put back before this looks
    (itunes_tags); an MP4's tags of another kind are not, and no revert could
    give them back, as a revert writes an MP4 the same way.

    creation_time counts as kept when the output has the same date and time
    to the second (_same_second). An MP4 holds the date in whole seconds,
    and FFmpeg's MP4 muxer drops the fraction rather than rounding it:
    measured, .460353, .5 and .999999 all came back as .000000 in the same
    second. A Matroska or WebM date carries microseconds, as mkvmerge
    writes it, so every conversion of such a file to MP4 was refused as
    losing its date (issue #61). A Matroska output keeps the fraction and
    matches as written.

    kept_as names, for a Matroska written as an MP4, each source tag the MP4
    holds under another name (mkvtoolnix.mp4_tags: the show's title, the
    season, the episode, the release date, a tag shown with its level or a
    language), and the MP4 key and value it comes back as: kept when the
    output has that.

    others are the rest of that Matroska's tags (mkvtoolnix.Mp4Tags). ffprobe
    shows the last of several by a name, so a film with two genres lost one
    in the conversion, and nothing here saw it. They come through XML, which
    leaves their line breaks plain. REWRITTEN_TAGS are passed over among them
    as well: a Matroska FFmpeg made from an MP4 holds that file's brands as
    tags, and one from an AVI its "software", and neither became an MP4 while
    they were counted here.

    A Matroska's tag in a language that is marked as the default for it is
    shown twice, under its name and under its name with the language (TITLE
    and TITLE-eng), and one with no such mark once, under the second. Left
    out, the mark means the same, and MKVToolNix 104 leaves it out of all it
    writes: a real file with a title on each of its editions was refused
    every job as losing TITLE, and an ordinary film with one such tag every
    AC3 Forge add. So a tag counts as kept when the source shows its value
    with a language too, and the output still has that one.

    Line breaks are compared as breaks, whichever characters make them, and a
    tag that holds nothing but blanks is not looked for. Putting a Matroska's
    tags back with MKVToolNix (mkvtoolnix.write_matroska_record) changes both:
    measured with 104.0, a Windows line break (CR LF) came back as a line
    feed, and so did CR CR LF and a CR alone, and a tag of one space came back
    empty. Every AC3 Forge add on a film with such a comment was refused as
    losing it, and so was a job that puts the tags back, though its text was
    all there. An empty tag no MP4 holds either, and a Matroska with one was
    kept from becoming an MP4 over it.
    """
    def tags(probe_data):
        shown = ((probe_data or {}).get("format") or {}).get("tags") or {}
        return {key: _LINE_BREAK.sub("\n", value) for key, value in shown.items() if value.strip()}
    kept = {key.lower(): value for key, value in tags(output).items()}
    own = {key.lower(): value for key, value in tags(source).items()}

    def lost(key, value):
        name = key.lower()
        if _is_rewritten(name) or kept.get(name) == value:
            return False
        if any(other.startswith(f"{name}-") and shown == value and kept.get(other) == value
               for other, shown in own.items()):
            return False
        moved = (kept_as or {}).get((name, value))
        if moved is not None and kept.get(moved[0]) == moved[1]:
            return False
        return not (name == "creation_time" and _same_second(value, kept.get(name)))
    unseen = {name for name, value in others
              if value.strip() and not _is_rewritten(name) and value != kept.get(name)}
    return [key for key, value in tags(source).items()
            if lost(key, value) or key.lower() in unseen]


def _same_second(made: str, kept: str | None) -> bool:
    """
    Whether two creation dates, as ffprobe shows them
    (2026-11-20T08:00:15.460353Z), are the same date and time to the second.
    False when either is not such a date: one FFmpeg could not read is then
    compared as written, as any other tag is.
    """
    try:
        a, b = datetime.fromisoformat(made), datetime.fromisoformat(kept)
    except (TypeError, ValueError):
        return False
    return a.replace(microsecond=0) == b.replace(microsecond=0)


def mp4_lost_tags(probe_data: dict | None, ffmpeg_bin: str | None = None,
                  ffprobe_bin: str | None = None, path: str | None = None) -> list[str] | None:
    """
    The file's own tags that a job writing it as an MP4 would lose, named
    as lost_file_tags names them, or None when that could not be found
    out. [] for a file with no tag beyond REWRITTEN_TAGS, without running
    anything.

    Found by writing the tags alone into a tiny MP4, through the muxer a
    job writes an MP4 with (ffmpeg.output_muxer), and comparing what comes
    back, rather than from a list of the tags that muxer writes. That list
    lives in libavformat/movenc.c and can change with FFmpeg, and even the
    two muxers of that file differ: the QuickTime muxer drops synopsis,
    description, show and others the MP4 muxer keeps. Measured against
    real jobs with 23 tag names, each on a Matroska converted to MP4 and on
    an MP4 rewritten as one, it named every tag a job was refused over and
    no other; tests/test_mp4_tag_loss.py holds part of that. It took about
    33 ms a file, reading the result back included.

    Stored on MediaFile.mp4_lost_tags at scan and at job pickup, for the
    decision engine, which does what mp4_lost_tag_handling says with a
    file that would lose any (decision.analyze_file).

    path, given for a Matroska, adds what a job writes of its tags under
    the MP4's own names (mkvtoolnix.mp4_tags), as the job does, so a show,
    season, episode, release date or comment an MP4 holds keeps no file back.

    Given for an MP4, the tags a job puts back are put into the tiny one too
    (itunes_tags.put_back), so a content rating or a cast keeps no file back
    either. Of more than can be put back, those FFmpeg would not write as they
    are count as lost, by their names in the file.
    """
    from app.core import itunes_tags, mkvtoolnix
    from app.core.ffmpeg import output_muxer

    tags = ((probe_data or {}).get("format") or {}).get("tags") or {}
    own = {key: value for key, value in tags.items()
           if not _is_rewritten(key)}
    items = itunes_tags.to_put_back(path) if path else []
    if items is None:
        return None
    room = itunes_tags.room_for(items)
    if items and not room:
        return itunes_tags.not_written(items)
    if not own:
        return []
    if ffmpeg_bin is None:
        ffmpeg_bin = app_settings.FFMPEG_PATH
    mapped = mkvtoolnix.Mp4Tags({}, {})
    if path and "matroska" in ((probe_data or {}).get("format") or {}).get("format_name", ""):
        mapped = mkvtoolnix.mp4_tags_of(path)
    metadata = []
    for key, value in [*own.items(), *mapped.metadata.items(), *room.items()]:
        metadata += ["-metadata", f"{key}={value}"]

    # In TEMP_DIR, where Remuxarr keeps its temp files, when it can be
    # written to (the test _pick_temp_dir makes); otherwise in Python's own
    # temp folder, never beside the file, as a scan should not write into
    # the library. It used to go to Python's folder alone, created before
    # the try: in a container started read-only with only TEMP_DIR
    # mounted, the OSError escaped, every file with tags of its own failed
    # its scan, and a job already queued failed as "finalisation failed"
    # (measured, Python's folder made unusable). Unknown instead, as when
    # FFmpeg cannot start. Named for the start-up sweep
    # (main._cleanup_orphaned_temp_files), which removes one a kill left in
    # TEMP_DIR; FFmpeg is told the format, so the extension is nothing to it.
    temp_dir = (app_settings.TEMP_DIR
                if os.access(app_settings.TEMP_DIR, os.W_OK | os.X_OK) else None)
    written = None
    try:
        fd, written = tempfile.mkstemp(prefix="remuxarr-tags-",
                                       suffix=".remuxarr_tmp", dir=temp_dir)
        os.close(fd)
        result = subprocess.run(
            [ffmpeg_bin, "-v", "error", "-y",
             "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-t", "0.01",
             "-c:a", "aac", *metadata, "-f", output_muxer("mp4"), written],
            capture_output=True, text=True, errors="replace", timeout=60,
        )
        if result.returncode != 0:
            logger.warning("Could not find out which tags an MP4 would keep: %s",
                           result.stderr.strip())
            return None
        problem = itunes_tags.put_back(items, written) if room else None
        if problem:
            logger.warning("Could not find out which tags an MP4 would keep: %s", problem)
            return None
        output = probe_file(written, ffprobe_bin)
    except (subprocess.TimeoutExpired, OSError, ProbeError) as exc:
        logger.warning("Could not find out which tags an MP4 would keep: %s", exc)
        return None
    finally:
        if written is not None:
            try:
                os.unlink(written)
            except OSError:
                pass
    return lost_file_tags(probe_data, output, mapped.kept_as, mapped.others)


def creation_time(probe_data: dict | None) -> str | None:
    """
    The date the file says it was made, as ffprobe shows it in the file's
    own tags, or None when it gives none. For a phone's or a camera's
    recording this is when it was shot. A job writes it back
    (ffmpeg.build_ffmpeg_command), as FFmpeg does not carry it across.
    """
    tags = ((probe_data or {}).get("format") or {}).get("tags") or {}
    return tags.get("creation_time") or None


# How ffprobe names a Dolby Vision stream's configuration record among its
# side data: an MP4's dvcC, dvvC or dvwC box, a Matroska's
# BlockAdditionMapping. The RPUs that carry the Dolby Vision metadata ride
# in the packets, which every job copies; the record is the container's
# word that they are there, beside an MP4's sample entry, and FFmpeg's MP4
# muxer drops it unless asked (ffmpeg.build_ffmpeg_command, issue #62).
DOVI_RECORD = "DOVI configuration record"


# The HEVC sample entries Dolby Vision defines for an MP4: dvh1, like hvc1,
# with the parameter sets in the sample entry, and dvhe, like hev1, where
# they may be in the stream instead.
DOVI_SAMPLE_ENTRIES = frozenset({"dvh1", "dvhe"})


class DolbyVision(NamedTuple):
    """A video stream's Dolby Vision profile, from its record (None when it
    has none), and the codec tag it has where it is now, as ffprobe shows
    it ("dvh1", "hev1", "[0][0][0][0]" for a Matroska's)."""
    profile: int | None
    codec_tag: str | None


def _dovi_record(stream: dict) -> dict | None:
    """The stream's Dolby Vision configuration record, as ffprobe shows it."""
    return next((d for d in stream.get("side_data_list") or []
                 if d.get("side_data_type") == DOVI_RECORD), None)


def dolby_vision(probe_data: dict | None) -> dict[int, DolbyVision]:
    """
    Each video stream the file says is Dolby Vision, by its stream index:
    with a configuration record, or a sample entry that says so without
    one. The tag can outlast the record: a copy into an MP4 that does not
    ask for the record keeps one and drops the other, as AC3 Forge did
    before it asked, and FFmpeg will not copy such a stream back into
    Matroska as it is (ffmpeg.build_restore_command).
    """
    found = {}
    for stream in (probe_data or {}).get("streams") or []:
        if stream.get("codec_type") != "video":
            continue
        record = _dovi_record(stream)
        tag = stream.get("codec_tag_string")
        if record is not None or tag in DOVI_SAMPLE_ENTRIES:
            found[stream["index"]] = DolbyVision(
                record.get("dv_profile") if record is not None else None, tag)
    return found


def dolby_vision_profiles(probe_data: dict | None) -> str:
    """
    What MediaFile.dolby_vision holds: the profile of each video stream the
    file says is Dolby Vision (dolby_vision), in stream order, joined by
    commas, with "?" for one marked only by its sample entry, which only an
    MP4 or QuickTime file has; "" for none.
    """
    return ",".join("?" if dv.profile is None else str(dv.profile)
                    for dv in dolby_vision(probe_data).values())


def lost_dolby_vision(source: dict | None, output: dict | None) -> list[str]:
    """
    Each video stream's Dolby Vision record in the source that the output's
    video stream in the same place does not have, field for field, said as
    what is lost. A record the output has and the source does not is no
    concern, as for lost_file_tags.

    A job and an AC3 Forge run refuse to replace a file that would lose one
    (worker._lost_tags_error). Both keep it on purpose
    (ffmpeg.dolby_vision_args), so this catches what that cannot: a run
    that went ahead without knowing the stream had one, as a job does when
    its first probe of the file fails (ffmpeg._prepare_extra_streams).

    Streams are paired by their place among the file's video streams. A
    cover is a video stream too, but FFmpeg lists one after the tracks,
    from an MP4 or a Matroska alike, so it does not move the streams
    before it. One stored as a video track (cover_tracks) can come first,
    and a job that drops it moves the film into its place, so those are
    left out on both sides.
    """
    def records(probe_data):
        covers = cover_tracks(probe_data)
        return [_dovi_record(s) for s in (probe_data or {}).get("streams") or []
                if s.get("codec_type") == "video" and s.get("index") not in covers]
    kept = records(output)
    return [f"the record of video stream {n} (Profile {record.get('dv_profile')})"
            for n, record in enumerate(records(source))
            if record is not None and (n >= len(kept) or kept[n] != record)]


# The sample entries an MP4 or QuickTime chapter track carries: QuickTime
# text, which FFmpeg's muxer writes, and 3GPP timed text.
CHAPTER_TRACK_TAGS = frozenset({"text", "tx3g"})


def chapter_track_indices(probe_data: dict | None) -> list[int]:
    """
    The streams that are an MP4's or QuickTime file's chapter track.

    The chapters themselves are read from that track, and FFmpeg shows the
    track as well, as a data stream of codec bin_data (mov_read_chapters
    in libavformat/mov.c, FFmpeg 8.1.3, which makes any text chapter track
    one). A command copying every stream copied it, as bin_data under the
    only tag the muxer has for that codec, "gpmd" (GoPro metadata), while
    the muxer wrote the chapters as a fresh chapter track of its own
    (mov_create_chapter_track in movenc.c). So each AC3 Forge run and each
    revert on an MP4 with chapters added one junk data track. Commands
    writing an MP4 or a QuickTime file leave these streams out; chapters
    are written from the chapter list, which -map_chapters copies by
    default.

    Only in a file with chapters, and only a bin_data stream with a text
    sample entry. A real GoPro track is bin_data too, tagged "gpmd", and so
    are the junk tracks those runs left; neither is a chapter track, and
    both are copied as they are.
    """
    if not (probe_data or {}).get("chapters"):
        return []
    return [stream["index"] for stream in probe_data.get("streams", [])
            if stream.get("codec_type") == "data"
            and stream.get("codec_name") == "bin_data"
            and stream.get("codec_tag_string") in CHAPTER_TRACK_TAGS]


def timecode_track_indices(probe_data: dict | None) -> list[int]:
    """
    The streams that are a timecode track (tmcd) the muxer writes again
    itself, so a command writing an MP4 leaves them out with the chapter
    track (rebuilt_track_indices).

    FFmpeg's MP4 muxer cannot copy a tmcd stream at all: it takes only the
    codecs in its MP4 tag table, which has none for one, and fails at
    header write ("Could not find tag for codec none"; mov_init in
    libavformat/movenc.c, FFmpeg 8.1.3). So every revert of an MP4 with a
    timecode track failed, as did every AC3 Forge add and undo on one, and
    many cameras write one (GoPro, for one). A job never maps it and still
    keeps it: the MP4 and QuickTime muxers write one tmcd track for each
    video stream with a timecode (mov_init again), and FFmpeg's demuxer
    gives the video the timecode of the tmcd track that belongs to it, or
    the file the timecode of one no video claims (mov_read_header,
    export_orphan_timecode, libavformat/mov.c). The track written again
    holds the same sample (checked at 24 and at 29.97 frames a second).

    It goes after every other track, as the muxer adds it last: in a file
    where it was not last, a GoPro file's for one, it moves. So not for a
    QuickTime file, which is written back as one (is_quicktime): FFmpeg's
    QuickTime muxer copies a tmcd track where it stands. And only with a
    video stream to give it the timecode: in a file without one it is not
    written again, so it is copied, which the MP4 muxer refuses, as before.
    """
    streams = (probe_data or {}).get("streams", [])
    if is_quicktime(probe_data):
        return []
    if not any(s.get("codec_type") == "video" for s in streams):
        return []
    return [s["index"] for s in streams
            if s.get("codec_type") == "data" and s.get("codec_tag_string") == "tmcd"]


# The data tracks FFmpeg's MP4 muxer writes properly, by sample entry. It
# takes bin_data as "gpmd" (codec_mp4_tags), but writes a data track's
# sample description only for "tmcd", "gpmd" and its own RTP hint tracks
# (mov_write_stsd_tag, libavformat/movenc.c n8.1.3); any other, an
# iPhone's "mebx" for one, comes out a track whose description announces
# an entry and holds none. It refuses a copied "tmcd" stream, and writes
# its own (timecode_track_indices). A job keeps these
# (ffmpeg.find_data_streams); a file holding any other is taken for a
# phone's or camera's own recording and left alone (recording_signs), as
# is every QuickTime movie.
MP4_DATA_ENTRIES = frozenset({"gpmd"})


# What marks an MP4 or QuickTime file as a phone's or camera's own
# recording (recording_signs). Each is from a real recording's probe
# (tests/real_recordings/probes.json): the brands from iPhones' QuickTime
# movies, a Sony camera ("XAVC"), a file of Sony's "MSNV" brand, a Nokia
# phone and a 3GPP video; the tags from iPhones, Android phones and GoPro
# cameras, but for "make" and "model", which no sample has: they are the
# names FFmpeg gives the maker's atoms, as "firmware" is its name for
# GoPro's and "location" for the GPS position, which it also gives per
# language, as "location-eng" (mov_read_udta_string, mov_metadata_loci,
# libavformat/mov.c, FFmpeg 8.1.3).
RECORDING_BRANDS = frozenset({QUICKTIME_BRAND, "XAVC", "MSNV", "nvr1"})
RECORDING_BRAND_PREFIX = "3g"
DEVICE_TAGS = frozenset({"make", "model", "firmware"})
DEVICE_TAG_PREFIXES = ("com.apple.", "com.android.")
LOCATION_TAGS = frozenset({"location", "com.apple.quicktime.location.ISO6709"})
LOCATION_TAG_PREFIX = "location-"
UNMARKED_DATA_TRACKS = frozenset({"tmcd", "gpmd"})


def recording_signs(probe_data: dict | None) -> list[str]:
    """
    What marks an MP4 or QuickTime file as a phone's or camera's own
    recording, in words for the user, in this order: "data tracks", "GPS
    location", "device tags", "camera brand". Empty for a file with none,
    and for any other container.

    Remuxarr is for downloaded media, the user's call (PARKED 45), and a
    file with any of these is left as it is whatever the settings say
    (decision.analyze_file; AC3 Forge too, forge.load_forge_job_data). A job
    would cost a recording what a download does not have: FFmpeg's MP4
    muxer writes back neither an iPhone's metadata tracks nor a phone's
    device tags (a fast-start rewrite of an Android phone's video lost its
    "com.android.version"), and the brand is rewritten. No revert point
    could hold a data track either, as a Matroska sidecar has none.

      - A data track that is not the chapter track, a timecode track
        ("tmcd") or a "gpmd" track: an iPhone's "mebx", a GoPro's "fdsc",
        a Sony camera's "rtmd". The three left out are no sign of a
        camera. The muxer writes any MP4's chapters as a track, and FFmpeg
        writes a timecode track for any file it is given a timecode for.
        And "gpmd", GoPro's telemetry, is also what released versions of
        AC3 Forge and of revert left behind in a download: each run on an
        MP4 with chapters copied the chapter track in as one more "gpmd"
        track (chapter_track_indices). Counting it would leave those
        downloads alone for good, a Forge undo included. A GoPro file is
        known by its "fdsc" track and "firmware" tag, which all five real
        ones have, and a job keeps a "gpmd" track where it does run
        (MP4_DATA_ENTRIES).
      - A GPS tag (LOCATION_TAGS).
      - A device tag (DEVICE_TAGS, DEVICE_TAG_PREFIXES). An iTunes-style
        download's own tags are not among them: FFmpeg shows
        "com.apple.iTunes" tags by their short names, "iTunEXTC" for one
        (checked on a file tagged that way).
      - A camera's brand (RECORDING_BRANDS), which is all that marked the
        "MSNV" file. A QuickTime movie counts, an editor's export among
        them: every one is left alone, the user's call.

    Not every recording has one. An editor's MP4 export and a video a
    messaging app has rewritten carry none of this, look like any
    download, and are processed like one.
    """
    fmt = (probe_data or {}).get("format") or {}
    if "mov" not in fmt.get("format_name", "").split(","):
        return []
    tags = fmt.get("tags") or {}
    chapter_tracks = set(chapter_track_indices(probe_data))
    brand = tags.get("major_brand") or ""
    found = {
        "data tracks": any(
            s.get("codec_type") == "data" and s["index"] not in chapter_tracks
            and s.get("codec_tag_string") not in UNMARKED_DATA_TRACKS
            for s in probe_data.get("streams", [])),
        "GPS location": any(
            key in LOCATION_TAGS or key.startswith(LOCATION_TAG_PREFIX) for key in tags),
        "device tags": any(
            key in DEVICE_TAGS or key.startswith(DEVICE_TAG_PREFIXES) for key in tags),
        "camera brand": brand in RECORDING_BRANDS or brand.startswith(RECORDING_BRAND_PREFIX),
    }
    return [sign for sign, present in found.items() if present]


def rebuilt_track_indices(probe_data: dict | None) -> list[int]:
    """
    The streams a command writing an MP4 or a QuickTime file leaves out
    because the muxer writes them itself: the chapter track, and an MP4's
    timecode track.
    """
    return sorted(chapter_track_indices(probe_data) + timecode_track_indices(probe_data))


def start_time(probe_data: dict) -> float:
    """
    The file's start time, as probe_file reports it: how far FFmpeg's
    command line moves the file's timestamps back when it reads the file
    as an input without -copyts. ffmpeg._input_args says why that matters,
    and when FFmpeg moves an MPEG-TS by something else.

    0 when the probe reports none. ffprobe leaves start_time out when it
    has none, a sidecar holding only subtitles for instance, and FFmpeg
    then moves nothing: such a sidecar's subtitles came back at their
    stored times. probe_file passes no probing options, so it sees the
    same start time an ffmpeg run with default options does.
    """
    return _float_or_none((probe_data.get("format") or {}).get("start_time")) or 0.0


# How much of a file first_packet_times reads, in seconds from its start.
# Reading every packet took 1.1 s for a ten-minute 87 MB file already in
# the page cache, and would read a whole film from disk; the first 30 s
# took 78 ms. A stream with nothing in that stretch gets no time.
FIRST_PACKET_WINDOW = 30


def first_packet_times(path: str, ffprobe_bin: str | None = None) -> dict[int, float]:
    """
    The earliest presentation time of each stream's packets in the first
    FIRST_PACKET_WINDOW seconds of the file, by stream index. Empty when
    ffprobe fails: the caller then does what it did before these times
    were recorded (revert.build_manifest, ffmpeg.alignment_offsets).

    Packet times rather than each stream's start_time, because the two
    differ where a revert needs them to agree: an MP4's AAC reports a
    start_time of 0 while its first packet sits 21 ms earlier at 48 kHz
    (the priming its edit list skips), and a sidecar cut from it holds the
    packets. Aligned on start_time, that track came back 21 ms late.

    A stream whose first packet carries no time gets none. In an AVI,
    FFmpeg gives no time to the first packets of MPEG-4 video with B-frames
    (the first two, measured), so its earliest timed packet came a frame
    after its first frame; in the MP4 a job converts it to, every packet
    has one. Placed by those, an AVI's video
    came back from a revert 80 ms late, its first frame at 0.12 s against
    the original's 0.04 s. Without a time it does not place its file, and
    the file's audio does (ffmpeg.alignment_offsets).
    """
    if ffprobe_bin is None:
        ffprobe_bin = app_settings.FFPROBE_PATH
    cmd = [
        ffprobe_bin,
        "-v", "quiet",
        "-read_intervals", f"%+{FIRST_PACKET_WINDOW}",
        "-show_entries", "packet=stream_index,pts_time",
        "-print_format", "json",
        path,
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            errors="replace", timeout=120,
        )
        packets = json.loads(result.stdout).get("packets") or []
    except (subprocess.TimeoutExpired, FileNotFoundError, ValueError) as exc:
        logger.warning("Could not read packet times of %s: %s", path, exc)
        return {}
    if result.returncode != 0:
        logger.warning("Could not read packet times of %s: %s",
                       path, result.stderr.strip())
        return {}

    times: dict[int, float] = {}
    first_seen: set[int] = set()
    untimed: set[int] = set()
    for packet in packets:
        pts = _float_or_none(packet.get("pts_time"))
        index = packet.get("stream_index")
        if index is None:
            continue
        if index not in first_seen:
            first_seen.add(index)
            if pts is None:
                untimed.add(index)
        if pts is None or index in untimed:
            continue
        times[index] = min(times.get(index, pts), pts)
    return times


def extract_format_info(probe_data: dict) -> dict:
    """Extract file-level format metadata.

    Container, duration, and the embedded font count — confirmed directly,
    at every call site across the codebase, that bit_rate and size were
    never actually read from this dict once computed (previously computed
    anyway, on every scan, for values nothing consumed).

    font_attachments is here rather than in extract_tracks because it is a
    property of the file, not of a track, and because extract_tracks
    cannot carry it — see count_font_attachments. recording_signs too,
    joined by commas, "" for none (recording_signs), the Dolby Vision
    profiles (dolby_vision_profiles), and the cover images, in the JSON
    MediaFile.cover_art stores (cover_art).
    """
    fmt = probe_data.get("format", {})
    format_names = fmt.get("format_name", "").split(",")
    return {
        "container":        _normalise_container(format_names),
        "duration":         _float_or_none(fmt.get("duration")),
        "font_attachments": count_font_attachments(probe_data),
        "recording_signs":  ",".join(recording_signs(probe_data)),
        "dolby_vision":     dolby_vision_profiles(probe_data),
        "cover_art":        json.dumps(cover_art(probe_data)),
    }


def is_media_file(path: str) -> bool:
    return Path(path).suffix.lower() in MEDIA_EXTENSIONS


# The signature a DivX 5 or Xvid encoder writes into an MPEG-4 Part 2
# stream's user data, ending in "p" when its B-frames are packed. FFmpeg's
# own test (decode_user_data, libavcodec/mpeg4videodec.c, FFmpeg 8.1.3):
# sscanf of "DivX%dBuild%d%c", then "DivX%db%d%c", packed when the %c read
# is "p". A full digit run followed by "p" here is the same: a "p" cannot
# follow a shorter run, as the next byte would be a digit.
_PACKED_DIVX = re.compile(rb"\x00\x00\x01\xb2DivX\d+(?:Build|b)\d+p")


def has_packed_divx_signature(data: bytes) -> bool:
    """Whether MPEG-4 Part 2 bytes carry a packed B-frame signature, such
    as "DivX503b1393p". "DivX500Build413" is a DivX 5 stream without."""
    return _PACKED_DIVX.search(data) is not None


def is_packed_divx(path: str, ffmpeg_bin: str | None = None) -> bool | None:
    """
    Whether the file's first video stream is MPEG-4 Part 2 with packed
    B-frames, the way many DivX 5 and Xvid encoders stored them in AVI: a
    B-frame carried inside the packet of the frame before it.

    Such a file is not converted to MP4 (decision.analyze_file). Copied
    into one, its frames came out timed in storage order, as generating
    presentation times on input (ffmpeg.build_ffmpeg_command) cannot work
    them out from packed frames; only unpacking it in a pass of its own
    first could, which would change the video's bytes and so lose the
    exact revert.

    Reads the first video packet with the stream's extradata joined to it
    (dump_extra), where the encoder's signature sits. None when it cannot
    be read. With no binary given it runs the one REMUXARR_FFMPEG_PATH
    names, as probe_file does REMUXARR_FFPROBE_PATH.
    """
    if ffmpeg_bin is None:
        ffmpeg_bin = app_settings.FFMPEG_PATH
    cmd = [ffmpeg_bin, "-v", "error", "-i", path, "-map", "0:v:0", "-frames:v", "1",
           "-c", "copy", "-bsf:v", "dump_extra=freq=all", "-f", "data", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("Could not read the video of %s for packed B-frames: %s", path, exc)
        return None
    if result.returncode != 0:
        logger.warning("Could not read the video of %s for packed B-frames: %s", path,
                       result.stderr.decode(errors="replace").strip()[:200])
        return None
    return has_packed_divx_signature(result.stdout)


# Of the video an MP4 takes here (decision.MP4_COMPATIBLE_VIDEO), the codecs
# whose frames FFmpeg cannot time from an AVI, by the name shown for each. An
# AVI stores the order of its frames and no presentation time. For the others
# FFmpeg works the times out from where the B-frames are; for these it does
# not try (onein_oneout in compute_pkt_fields, libavformat/demux.c, FFmpeg
# 8.1.3), so frames stored out of display order cannot be put right.
UNTIMED_IN_AVI = {"h264": "H.264", "hevc": "HEVC"}

# The same for a WMV, where it is every codec an MP4 takes but MJPEG, which
# has no B-frames. A WMV gives a frame one time, and FFmpeg takes it for when
# the frame is decoded (asf_parse_packet, libavformat/asfdec_f.c), as its own
# muxer writes it, so nothing says when a frame is shown. Asked for times, it
# gave the right ones for MPEG-4 in a WMV of its own making. Not relied on:
# whether another program's WMV holds the same time there is not known, and
# few of these files can go into an MP4 at all, as the usual WMA sound cannot.
# FFmpeg says MPEG-2 has B-frames whether it has or not, so in a WMV it always
# counts as having them.
UNTIMED_IN_WMV = {**UNTIMED_IN_AVI, "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2"}


def has_reordered_frames(path: str, ffprobe_bin: str | None = None) -> bool | None:
    """
    Whether the file's first video stream stores frames in another order
    than they are shown in, as video with B-frames does.

    Read for an AVI whose codec is in UNTIMED_IN_AVI, or a Matroska that
    stores such video as an AVI does (mkvtoolnix.stored_as_in_avi), and a WMV
    whose codec is in UNTIMED_IN_WMV. Such a file is not converted to MP4
    (decision.analyze_file): on six seconds of x264's default output, 69 of
    150 frames from an AVI went back in time in the MP4, with -fflags +genpts
    or without, and 68 of 150 from a WMV, with two more never shown.

    has_b_frames is FFmpeg's count of the frames it has to hold back to show
    them in order, taken from the stream's headers, or from decoding its
    first frames where the headers do not say. None when it cannot be read.
    With no binary given it runs the one REMUXARR_FFPROBE_PATH names.
    """
    if ffprobe_bin is None:
        ffprobe_bin = app_settings.FFPROBE_PATH
    cmd = [ffprobe_bin, "-v", "error", "-select_streams", "v:0",
           "-show_entries", "stream=has_b_frames", "-print_format", "json", path]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("Could not read the video of %s for B-frames: %s", path, exc)
        return None
    # ffprobe prints an empty object for a file it cannot open.
    streams = json.loads(result.stdout or "{}").get("streams")
    if not streams:
        logger.warning("Could not read the video of %s for B-frames: %s", path,
                       result.stderr.strip()[:200])
        return None
    return streams[0].get("has_b_frames", 0) > 0


def is_faststart_mp4(path: str, max_boxes: int = 64) -> bool | None:
    """
    Determine whether an MP4/MOV file has the 'moov' atom before 'mdat'
    (i.e. is web-optimised / fast-start ready) by walking its top-level
    box headers — no decoding, no ffprobe, just a few bytes at the start.

    Returns
    -------
    True   moov precedes mdat → fast-start IS present
    False  mdat precedes moov → fast-start is NOT present
    None   could not determine (truncated file, non-MP4 container, I/O
           error, or max_boxes exceeded without finding either atom)
    """
    try:
        with open(path, "rb") as fh:
            for _ in range(max_boxes):
                header = fh.read(8)
                if len(header) < 8:
                    return None

                size   = int.from_bytes(header[:4], "big")
                fourcc = header[4:8]

                if fourcc == b"moov":
                    return True
                if fourcc == b"mdat":
                    return False

                if size == 0:
                    return None
                if size == 1:
                    largesize_bytes = fh.read(8)
                    if len(largesize_bytes) < 8:
                        return None
                    size = int.from_bytes(largesize_bytes, "big")
                    remaining = size - 16
                else:
                    remaining = size - 8

                if remaining < 0:
                    return None
                if remaining > 0:
                    fh.seek(remaining, 1)

        return None
    except OSError:
        return None


# ── Helpers ────────────────────────────────────────────────────────────────────

def _normalise_container(format_names: list[str]) -> str:
    name = ",".join(format_names).lower()
    # ⚠ "matroska" MUST be checked before "webm", and the "webm" branch is
    # deliberately unreachable. ffprobe reports format_name="matroska,webm"
    # for EVERY Matroska-family file — both real .mkv AND real .webm —
    # because it's a property of the shared demuxer, not the individual
    # file. So `name` contains "webm" for ordinary MKVs too, and checking
    # "webm" first mislabels every MKV as a webm container. That routes
    # normal H.264/HEVC/AC3/DTS/PGS MKVs to `-f webm` output, which FFmpeg
    # rejects ("Only VP8/VP9/AV1 video and Vorbis/Opus audio and WebVTT
    # subtitles are supported for WebM"), breaking every remux — a real
    # regression that shipped once. format_name genuinely CANNOT
    # distinguish mkv from webm (only the file extension or the EBML
    # DocType can), so both are treated as "mkv": `-f matroska` muxes
    # both correctly, and a real .webm keeps playing. Do not "fix" the
    # dead webm branch by moving it up.
    if "matroska" in name: return "mkv"
    if "mp4"      in name: return "mp4"
    if "mov"      in name: return "mp4"
    if "avi"      in name: return "avi"
    if "mpegts"   in name: return "ts"
    if "mpeg"     in name: return "ts"
    if "wmv"      in name: return "wmv"
    if "asf"      in name: return "wmv"
    if "webm"     in name: return "webm"   # unreachable (see above); kept for intent
    return format_names[0].strip() if format_names else "unknown"


def _float_or_none(val) -> float | None:
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
