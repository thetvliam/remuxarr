"""
MKVToolNix for the Matroska jobs FFmpeg would strip.

A job that keeps a file Matroska is a stream copy through FFmpeg, and
FFmpeg's Matroska muxer writes back less than the file held. Measured with
FFmpeg n8.1.3, a remux that removed one track lost:

  • every track's BCP 47 language: pt-BR, es-419, zh-Hans and en-GB came
    back as por, spa, chi and eng, so two subtitles told apart only by their
    region (es-419 and es-ES, a real web release's) became indistinguishable;
  • every chapter edition but the first, every nested chapter, every name of
    a chapter but one (the last, or the TITLE of a tag aimed at the chapter,
    which it shows as the chapter's name), and every chapter's language;
  • every tag at a level other than the film's (a collection's TITLE at 70)
    and every tag aimed at a chapter.

mkvmerge 104.0 kept all of it, and drops only a tag aimed at an edition, in a
file it did not write itself (put_back_after_job). It is not used for every
Matroska job, because it also changes what FFmpeg leaves alone, measured over
the generated test library and files built for these cases:

  • it writes back its own reading of a track's old language code: en as
    eng, fra as fre, deu as ger, undefined as und;
  • it replaces bytes that are not UTF-8 in a text subtitle with U+FFFD,
    destroying a Latin-1 subtitle's accented letters, and exits 1 with a
    warning when it does;
  • it stamps the time it ran as the file's date unless told otherwise, and
    mkvpropedit, the obvious way to put the date back, drops its fraction;
  • it copies an HEVC stream's parameter sets into its keyframes (the
    decoded frames are bit for bit the same), adds a BCP 47 tag beside every
    old code, and gives the chapters and editions of a file it did not write
    itself new UIDs.

So a file goes to mkvmerge only when it holds something FFmpeg would drop
that the job keeps (benefits) and none of the measured changes can reach it
(blockers). A chapter's language alone does not count: it matters only
where a chapter has names in several languages to choose between, which
benefits counts on its own.

This module decides and builds the command; ffmpeg.plan_mkvmerge and
_run_mkvmerge put it in a job's path, with FFmpeg behind it. It also puts a
file's Matroska properties back with mkvpropedit, which edits the headers in
place (write_matroska_record): after a revert, after an AC3 Forge run, and
after a job, where FFmpeg wrote it all the same (put_back_after_job).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Mapping, NamedTuple, Sequence

from app.config import settings as app_settings
from app.core.decision import dropped_covers
from app.core.langcodes import canonical

logger = logging.getLogger(__name__)

# mkvmerge prints nothing for --help under a POSIX locale (measured with
# 104.0); muxing worked there, but its messages are what a failed job
# shows, so every run gets a UTF-8 locale.
_ENV = {**os.environ, "LC_ALL": "C.UTF-8"}

# Reading a file's header, chapters and tags reads no packets; a minute is
# far beyond any real file and only stops a hung binary holding a job.
_READ_TIMEOUT = 60


@dataclass(frozen=True)
class MkvTrack:
    id: int
    type: str                 # "video", "audio" or "subtitles", as mkvmerge names them
    language: str | None      # the old code, as mkvmerge would write it back
    language_ietf: str | None


@dataclass(frozen=True)
class ChapterAtom:
    names: tuple[tuple[str, str | None, str | None], ...]   # (name, old code, BCP 47)
    hidden: bool
    enabled: bool
    linked: bool              # plays a part of another file (ChapterSegmentUID)
    children: tuple["ChapterAtom", ...]
    # Its ChapterUID, which ffprobe gives as the chapter's id (chapter_titles).
    uid: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Edition:
    ordered: bool
    hidden: bool
    atoms: tuple[ChapterAtom, ...]


@dataclass(frozen=True)
class Tag:
    level: str                # TargetTypeValue, "50" when the tag names none
    aims: frozenset[str]      # what its targets name: "track", "chapter", "edition", "attachment"
    name: str
    nested: bool
    # Its TargetType, which FFmpeg puts in front of the name it shows the
    # tag under (COLLECTION/TITLE), and its value: what an MP4 gets of it
    # (mp4_tags).
    type: str | None = field(default=None, compare=False)
    value: str = field(default="", compare=False)
    # Its TagLanguage: FFmpeg shows a tag with one other than und under its
    # name and the language (TITLE-eng).
    language: str | None = field(default=None, compare=False)
    # The UIDs its targets name: two tracks' comments are not one tag twice.
    uids: frozenset[str] = field(default=frozenset(), compare=False)


@dataclass(frozen=True)
class MatroskaInfo:
    tracks: tuple[MkvTrack, ...]
    editions: tuple[Edition, ...]
    tags: tuple[Tag, ...]
    title: str | None = None   # the segment's own title, which ffprobe shows as title
    # Each attachment's (id, file name): fonts, covers and anything else.
    attachments: tuple[tuple[int, str], ...] = ()


def available() -> bool:
    """Whether both binaries this needs can be run."""
    return bool(shutil.which(app_settings.MKVMERGE_PATH)
                and shutil.which(app_settings.MKVEXTRACT_PATH))


def _run(cmd: list[str]) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=_ENV,
                              timeout=_READ_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Could not run %s: %s", cmd[0], exc)
        return None


def _xml(path: str, what: str) -> ET.Element | None | bool:
    """mkvextract's chapters or tags as XML: None when the file has none,
    False when they could not be read."""
    r = _run([app_settings.MKVEXTRACT_PATH, path, what, "-"])
    if r is None or r.returncode != 0:
        return False
    if not r.stdout.strip():
        return None
    try:
        return ET.fromstring(r.stdout)
    except ET.ParseError:
        return False


def _atom(element: ET.Element) -> ChapterAtom:
    return ChapterAtom(
        names=tuple((d.findtext("ChapterString") or "", d.findtext("ChapterLanguage"),
                     d.findtext("ChapLanguageIETF"))
                    for d in element.findall("ChapterDisplay")),
        hidden=element.findtext("ChapterFlagHidden") == "1",
        enabled=element.findtext("ChapterFlagEnabled") != "0",
        linked=element.find("ChapterSegmentUID") is not None,
        children=tuple(_atom(a) for a in element.findall("ChapterAtom")),
        uid=element.findtext("ChapterUID"),
    )


# Tags every muxer writes for itself.
_STATISTICS = frozenset({"BPS", "DURATION", "NUMBER_OF_FRAMES", "NUMBER_OF_BYTES", "ENCODER"})


def is_statistics_tag(name: str) -> bool:
    """
    Whether a Matroska tag, by its name without a language, is one a muxer
    writes about a track's packets (mkvmerge's statistics, with their
    _STATISTICS_ bookkeeping, and FFmpeg's ENCODER and DURATION) rather
    than one someone wrote about the content. read_matroska leaves these
    out, and AC3 Forge keeps them from passing from an AAC to the AC3 made
    from it (forge.inherited_statistics).
    """
    return name in _STATISTICS or name.startswith("_STATISTICS")


def packet_count(stream: dict) -> int | None:
    """
    How many packets a Matroska track holds, as the program that wrote it
    counted them, from ffprobe's view of the track; None where it says
    nothing. mkvmerge writes the count for every track, FFmpeg for none.
    """
    return _statistic(stream, "NUMBER_OF_FRAMES")


def byte_count(stream: dict) -> int | None:
    """The same for the bytes in them."""
    return _statistic(stream, "NUMBER_OF_BYTES")


def _statistic(stream: dict, statistic: str) -> int | None:
    """The tag's name can have a language after it ("NUMBER_OF_FRAMES-eng")."""
    for name, value in (stream.get("tags") or {}).items():
        if name.split("-", 1)[0] == statistic and value.isdecimal():
            return int(value)
    return None


def read_matroska(path: str) -> MatroskaInfo | None:
    """
    What mkvmerge and mkvextract read of a Matroska file. None for a file
    that is not Matroska, or whose tracks, chapters or tags could not be
    read: such a file stays with FFmpeg.
    """
    r = _run([app_settings.MKVMERGE_PATH, "-J", path])
    if r is None:
        return None
    try:
        identified = json.loads(r.stdout)
    except ValueError:
        return None
    container = identified.get("container") or {}
    if not container.get("recognized") or container.get("type") != "Matroska":
        return None
    tracks = tuple(
        MkvTrack(id=t["id"], type=t["type"],
                 language=(t.get("properties") or {}).get("language"),
                 language_ietf=(t.get("properties") or {}).get("language_ietf"))
        for t in identified.get("tracks", []))

    chapters, tags = _xml(path, "chapters"), _xml(path, "tags")
    if chapters is False or tags is False:
        return None
    editions = () if chapters is None else tuple(
        Edition(ordered=e.findtext("EditionFlagOrdered") == "1",
                hidden=e.findtext("EditionFlagHidden") == "1",
                atoms=tuple(_atom(a) for a in e.findall("ChapterAtom")))
        for e in chapters.findall("EditionEntry"))
    found = []
    for tag in [] if tags is None else tags.findall("Tag"):
        targets = tag.find("Targets")
        level = (targets.findtext("TargetTypeValue") if targets is not None else None) or "50"
        aimed = [child for child in (targets if targets is not None else [])
                 if child.tag.endswith("UID")]
        aims = frozenset(child.tag[:-3].lower() for child in aimed)
        for simple in tag.findall("Simple"):
            name = simple.findtext("Name") or ""
            if is_statistics_tag(name):
                continue
            found.append(Tag(level=level, aims=aims, name=name,
                             nested=simple.find("Simple") is not None,
                             type=(targets.findtext("TargetType") if targets is not None
                                   else None) or None,
                             value=simple.findtext("String") or "",
                             language=simple.findtext("TagLanguage"),
                             uids=frozenset(child.text or "" for child in aimed)))
    return MatroskaInfo(tracks=tracks, editions=editions, tags=tuple(found),
                        title=(container.get("properties") or {}).get("title") or None,
                        attachments=tuple((a["id"], a.get("file_name") or "")
                                          for a in identified.get("attachments", [])))


# ── What an MP4 gets of a Matroska's tags and chapter names ─────────────────

class Mp4Tags(NamedTuple):
    """
    What a job writing a Matroska as an MP4 gives it of the Matroska's own
    tags (mp4_tags): metadata, FFmpeg's MP4 keys and the values to write
    under them ("" to write none); kept_as, for each source tag that comes
    back under another name, the tag as ffprobe shows it on the source
    (name lower-cased, value) and the MP4 key and value it comes back as,
    which the checks that refuse a lost tag count as kept
    (probe.lost_file_tags); and others, every other tag of the file, shown
    or not, as (name as ffprobe would show it, value), which those checks
    look for as well, since ffprobe shows one value for a name.
    """
    metadata: dict[str, str]
    kept_as: dict[tuple[str, str], tuple[str, str]]
    others: tuple[tuple[str, str], ...] = ()


def mp4_tags(info: MatroskaInfo | None) -> Mp4Tags:
    """
    The MP4 metadata a Matroska's file-level tags call for, by the levels
    the Matroska gives them: the show (TITLE at 70, the collection), the
    season (PART_NUMBER at 60), the episode (PART_NUMBER at 50, in a file
    with a show or a season), the title (TITLE at 50) and the release date
    (DATE_RELEASED at 50), as the MP4's show, season, episode, title and
    date. FFmpeg reads the tags without their levels: one TITLE and one
    PART_NUMBER shown for several, the season's number written as the
    MP4's track number while the episode's and the show's title were lost
    (measured with 8.1.3), and, for tags that name their level (EPISODE,
    SEASON), nothing written at all, not even the title. In a series the
    track number is the episode's, or none. A season or episode that is not
    a number is left out, as the MP4 holds a number there.

    A file's own title (the segment's) comes before the TITLE at 50. FFmpeg
    writes it, unless it read a TITLE tag in its place (_title_hidden): then
    it is written here. All of these only from tags in no particular language
    (TagLanguage und, or none), as one in a language can be a translation.

    Then the film's or episode's other tags (level 50) that FFmpeg shows
    under more than their name, each written under the name alone:

    - One naming its level. mkvmerge has written an MP4's comment as
      MOVIE/COMMENT since its version 76, and a film that had been through
      it was left alone over a comment the MP4 holds.
    - One in a language, which FFmpeg shows as TITLE-eng, and as TITLE too
      when it is marked the default for that language. Left out, the mark
      means the same, and MKVToolNix leaves it out of all it writes, so both
      are treated alike: a job or a revert turns the one into the other.

    Not where the file has another value by that name: titles in two
    languages, or one that differs from the file's own. One of them would
    go, and FFmpeg may not even show which: it shows a TITLE tag in place of
    the file's own title. The show's title is no such value, as the MP4 has it
    as its show: counted as one, it left an episode alone over a title that is
    the file's own as well. Any other TITLE is, a second show's or a season's
    too, as the MP4 has no place for it.
    """
    if info is None:
        return Mp4Tags({}, {})
    own = [t for t in info.tags if not t.aims and not t.nested and t.value.strip()
           and (t.language or "und") == "und"]

    def first(level: str, name: str) -> Tag | None:
        return next((t for t in own if t.level == level and t.name == name), None)

    def number(tag: Tag | None) -> Tag | None:
        return tag if tag is not None and tag.value.strip().isdigit() else None

    show, season = first("70", "TITLE"), number(first("60", "PART_NUMBER"))
    episode = number(first("50", "PART_NUMBER"))
    series = show is not None or season is not None
    title = None if info.title else first("50", "TITLE")
    wanted = [(title, "title"), (show, "show"), (season, "season_number"),
              (first("50", "DATE_RELEASED"), "date")]
    if series:
        wanted += [(episode, "episode_sort"), (episode, "track")]
    metadata: dict[str, str] = {}
    kept_as: dict[tuple[str, str], tuple[str, str]] = {}
    for tag, key in wanted:
        if tag is None:
            continue
        value = str(int(tag.value)) if key in ("season_number", "episode_sort", "track") \
            else tag.value
        metadata[key] = value
        kept_as.setdefault((_shown_as(tag), tag.value), (key, value))
    if series and episode is None:
        metadata["track"] = ""
    if _title_hidden(info):
        metadata["title"] = info.title

    values: dict[str, set[str]] = {"title": {info.title}} if info.title else {}
    for tag in info.tags:
        if tag is not show and not tag.aims - {"edition"}:
            values.setdefault(tag.name.lower(), set()).add(tag.value)
    for tag in info.tags:
        key = tag.name.lower()
        if tag.aims or tag.level != "50" or len(values[key]) > 1:
            continue
        shown = [_shown_as(tag)] if tag.type else []
        if (tag.language or "und") != "und":
            shown.append(f"{_shown_as(tag)}-{tag.language}".lower())
        for name in shown:
            if (name, tag.value) not in kept_as:
                metadata.setdefault(key, tag.value)
                kept_as[(name, tag.value)] = (key, tag.value)
    others = tuple((_shown_as(tag), tag.value) for tag in info.tags
                   if not tag.aims - {"edition"} and (tag.language or "und") == "und"
                   and (_shown_as(tag), tag.value) not in kept_as)
    return Mp4Tags(metadata, kept_as, others)


def _title_hidden(info: MatroskaInfo) -> bool:
    """
    Whether FFmpeg reads another title than the file's own (the segment's):
    it takes a TITLE tag in its place, a blank one too, and an episode's then
    gives way to its show's. One aimed at an edition counts among the file's.
    """
    return bool(info.title) and any(
        tag.name.upper() == "TITLE" and not tag.type and not tag.aims - {"edition"}
        and tag.value != info.title for tag in info.tags)


def _shown_as(tag: Tag) -> str:
    """A file-level tag's name as ffprobe shows it, lower-cased: after its
    TargetType, or by FFmpeg's own name for PART_NUMBER (track)."""
    if tag.type:
        return f"{tag.type}/{tag.name}".lower()
    return "track" if tag.name == "PART_NUMBER" else tag.name.lower()


def mp4_tags_of(path: str) -> Mp4Tags:
    """mp4_tags for a file: nothing for one that is not Matroska, or without
    MKVToolNix, which reads the levels."""
    return mp4_tags(read_matroska(path) if available() else None)


def chapter_titles(info: MatroskaInfo | None, chapters: Sequence[dict],
                   preferred: Sequence[str]) -> dict[int, str]:
    """
    For a job writing a Matroska with FFmpeg: the name each chapter named
    in several languages gets, by its place among the chapters FFmpeg
    writes (ffprobe's, in order; a Matroska chapter's id is its ChapterUID),
    where FFmpeg's own differs. FFmpeg keeps the last name (Partie un, not
    Part one); this takes the first name in the first of the preferred
    languages (ProcessingDecision.preferred_languages) the chapter has, or
    its first name. A name with no language is English, as Matroska
    reads it.
    """
    if info is None:
        return {}
    names_by_uid: dict[int, tuple] = {}

    def walk(atom: ChapterAtom) -> None:
        if atom.uid and atom.uid.strip().isdigit():
            names_by_uid[int(atom.uid)] = atom.names
        for child in atom.children:
            walk(child)

    for edition in info.editions:
        for atom in edition.atoms:
            walk(atom)
    titles = {}
    for n, chapter in enumerate(chapters):
        try:
            # FFmpeg holds the ID signed: a UID past 2^63 shows negative.
            uid = int(chapter.get("id")) & 0xFFFFFFFFFFFFFFFF
        except (TypeError, ValueError):
            continue
        names = names_by_uid.get(uid) or ()
        if len(names) < 2:
            continue
        chosen = _preferred_name(names, preferred)
        if chosen != (chapter.get("tags") or {}).get("title"):
            titles[n] = chosen
    return titles


def _preferred_name(names: tuple, preferred: Sequence[str]) -> str:
    def language(old: str | None, ietf: str | None) -> str:
        return canonical((ietf or "").split("-")[0] or old or "eng")
    for wanted in preferred:
        for name, old, ietf in names:
            if language(old, ietf) == wanted:
                return name
    return names[0][0]


# ── Each track's BCP 47 language, for the tracks table ──────────────────────

def bcp47_languages(path: str, probe_data: dict) -> dict[int, str] | None:
    """
    Each track's BCP 47 language as mkvmerge reads it, by ffprobe's stream
    index: what Track.language_ietf stores. "" for a track with none, and
    for every track of a file that is not Matroska, where FFmpeg writes no
    region. None when it could not be read (no mkvmerge, a failed read, or
    tracks mkvmerge numbers differently from ffprobe, where a tag could land
    on the wrong track): stored as unknown, and read again at the next
    probe that stores tracks or when a job starts.

    Only mkvmerge -J: the file's header, no chapters or tags.
    """
    if "matroska" not in ((probe_data.get("format") or {}).get("format_name") or ""):
        return {}
    tracks = _tracks_as_probed(path, probe_data, _identify(path))
    if tracks is None:
        return None
    return {t["id"]: (t.get("properties") or {}).get("language_ietf") or "" for t in tracks}


def _identify(path: str) -> dict | None:
    """mkvmerge -J of a Matroska file; None without mkvmerge, for a failed
    read, and for anything mkvmerge does not read as Matroska."""
    if not shutil.which(app_settings.MKVMERGE_PATH):
        return None
    r = _run([app_settings.MKVMERGE_PATH, "-J", path])
    try:
        identified = json.loads(r.stdout) if r is not None else None
    except ValueError:
        identified = None
    if not identified or (identified.get("container") or {}).get("type") != "Matroska":
        return None
    return identified


def _tracks_as_probed(path: str, probe_data: dict, identified: dict | None) -> list[dict] | None:
    """mkvmerge -J's tracks of a Matroska file (identified, from _identify),
    each one's id being its ffprobe stream index. None when there is no
    identification, and when mkvmerge numbers the tracks differently from
    ffprobe."""
    if identified is None:
        return None
    names = {"video": "video", "audio": "audio", "subtitles": "subtitle"}
    tracks = identified.get("tracks", [])
    streams = [(s.get("index"), s.get("codec_type")) for s in probe_data.get("streams", [])
               if s.get("codec_type") in ("video", "audio", "subtitle")
               and not (s.get("disposition") or {}).get("attached_pic")]
    if [(t["id"], names.get(t["type"])) for t in tracks] != streams:
        logger.info("mkvmerge numbers the tracks of %s differently from ffprobe; "
                    "their BCP 47 languages are not read or written", path)
        return None
    return tracks


class RecordToWrite(NamedTuple):
    """
    What a revert writes back into the file it restored (revert_restore),
    from the revert point's record: by the restored file's stream index,
    each track's BCP 47 language and its UID; the attachments' UIDs, each
    with its name, size and type to find it by; the segment's title and
    UIDs; the chapters and the tags as mkvextract wrote them. None for a
    part the point did not record: points from before UIDs were recorded
    have languages, chapters and tags only.

    codec_delays is the encoder delay to mark on each audio track the
    restore has moved later by it (ffmpeg.lost_encoder_delays), by the
    restored file's stream index, in nanoseconds. Only a revert has any.
    """
    languages: dict[int, str]
    track_uids: dict[int, int] | None
    attachments: list[dict] | None
    info: dict | None
    chapters: str | None
    tags: str | None
    codec_delays: Mapping[int, int] | None = None


# The segment's own properties, as mkvmerge -J names them and as
# mkvpropedit sets them.
_SEGMENT_PROPERTIES = (("title", "title"), ("segment_uid", "segment-uid"),
         ("previous_segment_uid", "prev-uid"), ("next_segment_uid", "next-uid"))


def write_matroska_record(path: str, probe_data: dict, record: RecordToWrite) -> str | None:
    """
    Write back, in place, with mkvpropedit, what FFmpeg changed or dropped
    of a Matroska original a revert rebuilt: each track's BCP 47 language
    and UID, each attachment's UID, the segment's title and UIDs, the
    chapters and the tags. Measured on every Matroska file in the test
    library: chapters, tags, track UIDs, attachments and the segment's
    properties then match the original's exactly. Header edits only, the
    file's media untouched.

    The UIDs are what tags aim at: FFmpeg gives every track and attachment
    a new one, so tags written back without them would aim at nothing. And
    FFmpeg turns a film-level TITLE tag into the segment's title, so the
    title is set back, or removed when the original had none.

    Chapters or tags already as recorded are not written: mkvpropedit gives
    an edition with no UID one, and FFmpeg's own copy is exact for an
    FFmpeg-made original's chapters. mkvpropedit adds a BCP 47 code beside
    every old one it writes unless told not to, and then drops those that
    were there, so the tags, whose existing codes survive it, are written
    in a pass of their own with --disable-language-ietf, and the chapters
    with it only when they carry no BCP 47 code. A point without UIDs
    writes no tag or chapter aimed at a track or attachment, which would
    aim at nothing: FFmpeg's stay.

    None when written, or when nothing could be: no mkvpropedit or mkvmerge,
    or tracks mkvmerge numbers differently from ffprobe, where a UID or a
    language could land on the wrong track. Such a file keeps what FFmpeg
    wrote. The message when mkvpropedit failed, and when nothing could be
    written of a record with encoder delays: their tracks have been moved
    already, and unmarked would play late by them.
    """
    unwritten = "The audio's encoder delay could not be marked" if record.codec_delays else None
    if not shutil.which(app_settings.MKVPROPEDIT_PATH):
        logger.warning("No mkvpropedit, so %s keeps what FFmpeg wrote of its "
                       "Matroska properties", path)
        return unwritten
    identified = _identify(path)
    tracks = _tracks_as_probed(path, probe_data, identified)
    if tracks is None:
        return unwritten

    edits: list[str] = []
    for t in tracks:
        properties = t.get("properties") or {}
        sets = []
        uid = (record.track_uids or {}).get(t["id"])
        if uid and properties.get("uid") != uid:
            sets += ["--set", f"track-uid={uid}"]
        tag = record.languages.get(t["id"])
        if tag and properties.get("language_ietf") != tag:
            sets += ["--set", f"language-ietf={tag}"]
        delay = (record.codec_delays or {}).get(t["id"])
        if delay:
            sets += ["--set", f"codec-delay={delay}"]
        if sets:
            edits += ["--edit", f"track:@{properties['number']}", *sets]

    if record.attachments is not None:
        # Each attachment's MIME type as the file holds it, which ffprobe
        # reads in the same order mkvmerge lists them (covers among them).
        # mkvpropedit writes the type of an attachment it updates in its
        # modern form (font/ttf for application/x-truetype-font), which
        # FFmpeg does not know, unless it is given the type to keep.
        held = [(st.get("tags") or {}).get("mimetype") for st in probe_data.get("streams", [])
                if st.get("codec_type") == "attachment"
                or ((st.get("disposition") or {}).get("attached_pic")
                    and (st.get("tags") or {}).get("filename"))]
        found = identified.get("attachments") or []
        wanted = list(record.attachments)
        for n, a in enumerate(found if len(held) == len(found) else [], 1):
            key = (a.get("file_name"), a.get("size"), a.get("content_type"))
            match = next((w for w in wanted if (w["name"], w["size"], w["type"]) == key), None)
            if match is None:
                continue
            wanted.remove(match)
            if (a.get("properties") or {}).get("uid") != match["uid"]:
                edits += ["--attachment-uid", str(match["uid"])]
                if held[n - 1]:
                    edits += ["--attachment-mime-type", held[n - 1]]
                edits += ["--update-attachment", str(n)]

    if record.info is not None:
        now = identified.get("container", {}).get("properties") or {}
        info = []
        for key, name in _SEGMENT_PROPERTIES:
            if now.get(key) == record.info.get(key):
                continue
            info += (["--set", f"{name}={record.info[key]}"] if record.info.get(key)
                     else ["--delete", name])
        if info:
            edits += ["--edit", "info", *info]

    def aims_without_uids(xml: str) -> bool:
        return record.track_uids is None and any(
            f"<{element}>" in xml for element in ("TrackUID", "AttachmentUID", "ChapterTrack"))

    def changed(what: str, xml: str | None) -> bool:
        if xml is None or aims_without_uids(xml):
            return False
        r = _run([app_settings.MKVEXTRACT_PATH, path, what, "-"])
        return r is None or r.returncode != 0 or r.stdout != xml

    written: list[str] = []

    def xml_file(what: str, xml: str) -> str:
        if not xml:
            return ""
        name = f"{path}.{what}.xml"
        with open(name, "w", encoding="utf-8") as f:
            f.write(xml)
        written.append(name)
        return name

    try:
        first = [app_settings.MKVPROPEDIT_PATH, path]
        if changed("chapters", record.chapters):
            if record.chapters and "<ChapLanguageIETF>" not in record.chapters:
                first.append("--disable-language-ietf")
            edits += ["--chapters", xml_file("chapters", record.chapters)]
        passes = [first + edits] if edits else []
        if changed("tags", record.tags):
            passes.append([app_settings.MKVPROPEDIT_PATH, path, "--disable-language-ietf",
                           "--tags", f"all:{xml_file('tags', record.tags)}"])
        for cmd in passes:
            r = _run(cmd)
            # 1 is a warning: the change was made.
            if r is None or r.returncode not in (0, 1):
                detail = ("it could not be run" if r is None
                          else (r.stdout + r.stderr).strip()[-300:])
                return f"mkvpropedit could not write the original's Matroska properties back: {detail}"
    finally:
        for name in written:
            try:
                os.remove(name)
            except OSError:
                pass
    return None


def put_back_after_forge(input_path: str, produced_path: str, *,
                         added_audio: int | None = None,
                         removed_audio: int | None = None,
                         source: int | None = None) -> str | None:
    """
    Put back into an AC3 Forge run's output what FFmpeg dropped of the
    Matroska file it was made from: each track's BCP 47 language and UID,
    the attachments' UIDs, the segment's title and UIDs, the chapters and
    the tags (write_matroska_record, as a revert does). Forge writes every
    file with FFmpeg, and measured on the test library an add and an undo
    each lost a file's regions, chapter editions after the first, nested
    chapters, chapter names in other languages and tags at other levels,
    and a film-level TITLE tag replaced the segment's title.

    added_audio is the audio track an add made, counted among the output's
    audio tracks, and removed_audio the one an undo removes, counted among
    the input's: the AC3, which the commands place and strip by the same
    count. Every other track is paired in order with the input's. Covers
    and other attachments are not tracks: Forge attaches a cover again
    after every other stream, so pairing them by position failed on a file
    whose cover came before a font, and write_matroska_record finds each by
    its name, size and type instead.

    The AC3 is given the BCP 47 language of the AAC it was made from
    (source, its stream index), as the AAC is given its own back; without
    it, a Keep Audio Languages entry with a region treated the two
    differently (a track with no BCP 47 language is kept by an entry in its
    language), and a rescan dropped the AACs a job had kept. The tags are
    the original's, with those FFmpeg wrote on the AC3 after an add, which
    carry Forge's marker (FORGE_AC3_HANDLER_NAME, how an undo finds the
    track), and without those aimed at the AC3 an undo removes, which
    would aim at nothing.

    It never stops a run: when nothing can be put back, the output stays as
    FFmpeg wrote it, as every Forge run's output was before this. None for
    a file that is not Matroska and when the record was written; otherwise
    the reason nothing, or not everything, was put back, for the log: no
    MKVToolNix, a file that could not be read, tracks that do not pair or
    that mkvmerge numbers differently from ffprobe, or mkvpropedit failing.
    """
    from app.core.probe import ProbeError, probe_file

    try:
        before = probe_file(input_path, app_settings.FFPROBE_PATH)
    except ProbeError as exc:
        return f"its Matroska properties were not put back, as it could not be read: {exc}"
    if ("matroska" in ((before.get("format") or {}).get("format_name") or "")
            and not available()):
        return "its Matroska properties were not put back: MKVToolNix was not found"
    record = matroska_record(input_path, before)
    if record is None:
        return None
    if record["languages"] is None or record["track_uids"] is None:
        return ("its Matroska properties were not put back: mkvmerge numbers "
                "its tracks differently from ffprobe")
    try:
        after = probe_file(produced_path, app_settings.FFPROBE_PATH)
    except ProbeError as exc:
        return f"its Matroska properties were not put back, as the output could not be read: {exc}"

    def tracks(info: dict) -> list[dict]:
        return [s for s in info.get("streams", [])
                if s.get("codec_type") in ("video", "audio", "subtitle")
                and not (s.get("disposition") or {}).get("attached_pic")]

    def audio_at(streams: list[dict], n: int | None) -> int | None:
        audio = [s["index"] for s in streams if s.get("codec_type") == "audio"]
        return audio[n] if n is not None and 0 <= n < len(audio) else None

    was_all, now_all = tracks(before), tracks(after)
    removed = audio_at(was_all, removed_audio)
    added = audio_at(now_all, added_audio)
    was = [s for s in was_all if s["index"] != removed]
    now = [s for s in now_all if s["index"] != added]
    if ((removed_audio is not None and removed is None)
            or (added_audio is not None and added is None)
            or [s.get("codec_type") for s in was] != [s.get("codec_type") for s in now]):
        return "its Matroska properties were not put back: its tracks do not pair with the output's"
    to = {w["index"]: n["index"] for w, n in zip(was, now)}
    languages = {to[k]: v for k, v in record["languages"].items() if k in to and v}
    uids = {to[k]: v for k, v in record["track_uids"].items() if k in to and v}

    ac3_tags: list[ET.Element] = []
    if added is not None:
        if source is not None and record["languages"].get(source):
            languages[added] = record["languages"][source]
        produced = _tracks_as_probed(produced_path, after, _identify(produced_path))
        if produced is None:
            return ("its Matroska properties were not put back: mkvmerge numbers "
                    "the output's tracks differently from ffprobe")
        ac3_uid = next(((t.get("properties") or {}).get("uid")
                        for t in produced if t["id"] == added), None)
        written = _xml(produced_path, "tags")
        if written is False:
            return "its Matroska properties were not put back, as the output's tags could not be read"
        ac3_tags = [tag for tag in ([] if written is None else written.findall("Tag"))
                    if _aimed_at(tag) == {ac3_uid}]
    gone = {record["track_uids"].get(removed)} - {None} if removed is not None else set()
    tags = record["tags"]
    if tags is not None and (ac3_tags or gone):
        tags = _forge_tags(tags, ac3_tags, gone)

    return write_matroska_record(produced_path, after, RecordToWrite(
        languages=languages, track_uids=uids or None, attachments=record["attachments"],
        info=record["info"], chapters=record["chapters"], tags=tags))


def put_back_after_job(input_path: str, produced_path: str, kept: Sequence[int],
                       retagged: dict[int, str]) -> str | None:
    """
    Put back into a job's Matroska output what the tool that wrote it dropped
    of the Matroska it was made from, as put_back_after_forge does for AC3
    Forge: the tracks' BCP 47 languages and UIDs, the attachments' UIDs, the
    segment's title and UIDs, the chapters and the tags. kept is the source's
    tracks the job keeps, in the output's order (kept_track_ids), and
    retagged those it gives another language (retagged_languages), which do
    not get their old one back. Tags aimed at a track the job drops go with
    it.

    For a file FFmpeg wrote though mkvmerge would have kept more (blockers,
    or its attempt thrown away): one with ordered chapters lost them, its
    next re-check found none, and the file became an MP4. And for one
    mkvmerge wrote with tags aimed at an edition, a cut's own title. mkvmerge
    104.0 gives editions new UIDs, and drops the tags aimed at them, in every
    file whose writing application does not name it, so the job was refused
    over the lost title (worker._lost_tags_error).

    None when written; otherwise the reason nothing, or not everything, was.
    """
    from app.core.probe import ProbeError, probe_file

    if not shutil.which(app_settings.MKVPROPEDIT_PATH):
        return "mkvpropedit was not found"
    try:
        before = probe_file(input_path, app_settings.FFPROBE_PATH)
        after = probe_file(produced_path, app_settings.FFPROBE_PATH)
    except ProbeError as exc:
        return f"it could not be read: {exc}"
    record = matroska_record(input_path, before)
    if record is None or record["languages"] is None or record["track_uids"] is None:
        return "mkvmerge could not read its tracks, or numbers them differently from ffprobe"
    now = [s["index"] for s in after.get("streams", [])
           if s.get("codec_type") in ("video", "audio", "subtitle")
           and not (s.get("disposition") or {}).get("attached_pic")]
    if len(now) != len(kept):
        return "its tracks do not pair with the output's"
    to = dict(zip(kept, now))
    tags = record["tags"]
    gone = {uid for index, uid in record["track_uids"].items() if uid and index not in to}
    if tags and gone:
        tags = _forge_tags(tags, [], gone)
    return write_matroska_record(produced_path, after, RecordToWrite(
        languages={to[k]: v for k, v in record["languages"].items()
                   if v and k in to and k not in retagged},
        track_uids={to[k]: v for k, v in record["track_uids"].items() if v and k in to},
        attachments=record["attachments"], info=record["info"],
        chapters=record["chapters"], tags=tags))


def _aimed_at(tag: ET.Element) -> set[int]:
    """The track UIDs a tag's Targets name."""
    return {int(e.text) for e in tag.findall("Targets/TrackUID") if (e.text or "").strip()}


def _forge_tags(xml: str, add: list[ET.Element], gone: set[int]) -> str:
    """
    A file's tags as mkvextract wrote them (xml, "" for none), with the tags
    in add appended and every aim at a track UID in gone taken away: a tag
    aimed only at those is dropped, one aimed at other tracks too keeps
    those.
    """
    root = ET.fromstring(xml) if xml.strip() else ET.Element("Tags")
    for tag in list(root.findall("Tag")):
        aims = _aimed_at(tag)
        if not aims & gone:
            continue
        if not aims - gone:
            root.remove(tag)
            continue
        targets = tag.find("Targets")
        for e in list(targets.findall("TrackUID")):
            if int(e.text) in gone:
                targets.remove(e)
    root.extend(add)
    if not len(root):
        return ""
    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def matroska_record(path: str, probe_data: dict) -> dict | None:
    """
    What a revert point records of a Matroska original that ffprobe cannot
    see (revert.build_manifest): each track's BCP 47 language
    (bcp47_languages), and the chapters and the tags as mkvextract writes
    them, verbatim, so they can be written back as they were; each track's
    and attachment's UID, which tags aim at; each track's encoder delay, in
    nanoseconds (ffmpeg.lost_encoder_delays); and the segment's title and
    UIDs. A revert writes the file with FFmpeg, which keeps none of them,
    then writes them back (write_matroska_record). A part that could not be
    read is None, and so are the languages, the UIDs and the delays of
    tracks mkvmerge numbers differently from ffprobe.

    None for a file that is not Matroska, or without MKVToolNix. A part
    that could not be read is None; chapters or tags the file does not
    have are "".
    """
    if "matroska" not in ((probe_data.get("format") or {}).get("format_name") or ""):
        return None
    if not available():
        return None

    def extract(what: str) -> str | None:
        r = _run([app_settings.MKVEXTRACT_PATH, path, what, "-"])
        return r.stdout if r is not None and r.returncode == 0 else None

    identified = _identify(path)
    tracks = _tracks_as_probed(path, probe_data, identified)
    return {
        "languages": None if tracks is None else {
            t["id"]: (t.get("properties") or {}).get("language_ietf") or "" for t in tracks},
        # What tags aim at, and the segment FFmpeg retitles: see
        # write_matroska_record.
        "track_uids": None if tracks is None else {
            t["id"]: (t.get("properties") or {}).get("uid") for t in tracks},
        "codec_delays": None if tracks is None else {
            t["id"]: (t.get("properties") or {}).get("codec_delay") for t in tracks},
        "attachments": None if identified is None else [
            {"uid": (a.get("properties") or {}).get("uid"), "name": a.get("file_name"),
             "size": a.get("size"), "type": a.get("content_type")}
            for a in identified.get("attachments") or []],
        "info": None if identified is None else {
            key: (identified.get("container", {}).get("properties") or {}).get(key)
            for key, _name in _SEGMENT_PROPERTIES},
        "chapters": extract("chapters"), "tags": extract("tags")}


def with_bcp47(track_list: list[dict], languages: dict[int, str] | None) -> list[dict]:
    """probe.extract_tracks' list with each track's language_ietf added from
    bcp47_languages' answer (None for every track when it was unknown)."""
    for t in track_list:
        t["language_ietf"] = None if languages is None else languages.get(t["stream_index"], "")
    return track_list


# ── Which tracks a job keeps ─────────────────────────────────────────────────

def kept_track_ids(decision, all_tracks: Sequence[dict]) -> list[int]:
    """
    The input tracks a job's output holds, in the order build_ffmpeg_command
    maps them: every video track but a cover it drops, then the audio and
    the subtitles it neither drops nor extracts to a sidecar.
    """
    covers = dropped_covers(decision)
    gone = {a.stream_index for a in decision.actions
            if a.action_type in ("drop_track", "extract_subtitle")}
    order = []
    for kind in ("video", "audio", "subtitle"):
        order += [t["stream_index"] for t in all_tracks
                  if t["track_type"] == kind
                  and t["stream_index"] not in (covers if kind == "video" else gone)]
    return order


def retagged_languages(decision) -> dict[int, str]:
    """The tracks a job gives a language (the Fix pass's target), by index."""
    return {a.stream_index: a.target_language for a in decision.actions
            if getattr(a, "target_language", None)}


# ── Whether mkvmerge would keep more ─────────────────────────────────────────

def _atoms(atoms: Sequence[ChapterAtom], depth: int = 1):
    for a in atoms:
        yield a, depth
        yield from _atoms(a.children, depth + 1)


def benefits(info: MatroskaInfo, kept: Sequence[int], retagged: dict[int, str]) -> list[str]:
    """
    What this job's output would hold through mkvmerge and lose through
    FFmpeg, as reasons for the job log; empty when FFmpeg loses nothing that
    matters. A track's region counts only on a track the job keeps with its
    own language: a dropped one leaves, and a retagged one gets the job's.
    """
    reasons = []
    regional = [f"{t.language_ietf} (track {t.id})" for t in info.tracks
                if t.id in kept and t.id not in retagged
                and t.language_ietf and "-" in t.language_ietf]
    if regional:
        reasons.append("regional languages " + ", ".join(regional))
    if len(info.editions) > 1:
        reasons.append(f"{len(info.editions)} chapter editions")
    every = [(a, d) for e in info.editions for a, d in _atoms(e.atoms)]
    if any(d > 1 for _, d in every):
        reasons.append("nested chapters")
    if any(len(a.names) > 1 for a, _ in every):
        reasons.append("chapters named in several languages")
    if (any(e.ordered or e.hidden for e in info.editions)
            or any(a.hidden or not a.enabled or a.linked for a, _ in every)):
        reasons.append("ordered, hidden or linked chapters")
    if any(t.level != "50" or t.aims - {"track"} or t.nested for t in info.tags):
        reasons.append("tags at other levels or aimed at chapters")
    # FFmpeg holds one value for a name, the last it reads.
    values: dict[tuple[frozenset[str], str], set[str]] = {}
    for t in info.tags:
        values.setdefault((t.uids, t.name.upper()), set()).add(t.value)
    if any(len(said) > 1 for said in values.values()):
        reasons.append("a tag given more than once")
    if _title_hidden(info):
        reasons.append("a title of its own beside a TITLE tag")
    # It writes the level into the name, MOVIE/COMMENT, which nothing then
    # reads as a comment (mp4_tags).
    if any(t.type for t in info.tags):
        reasons.append("tags that name their level")
    return reasons


# ── What would stop it ───────────────────────────────────────────────────────

def blockers(info: MatroskaInfo, probe_data: dict, kept: Sequence[int],
             retagged: dict[int, str], input_path: str) -> list[str]:
    """
    Why this job must stay with FFmpeg even though mkvmerge would keep
    more: an output it would write differently in a way the job did not ask
    for. Empty when nothing stops it.

    probe_data is ffprobe's own output for the file, not probe.extract_tracks':
    that normalises a track's language, and what mkvmerge changes is the tag
    as written.
    """
    reasons = []
    # A WebM written as Matroska. FFmpeg writes it as Matroska too (its
    # container normalises to mkv, ffmpeg._CONTAINER_FORMAT), so mkvmerge
    # would change nothing there, but its WebM mode refuses what a WebM
    # cannot hold, and no file here has been measured through it.
    if input_path.lower().endswith(".webm"):
        reasons.append("a WebM file")
    # The job names tracks by ffprobe's index and mkvmerge by its own id.
    # They matched for every Matroska file measured; a file where they do
    # not would have the wrong tracks kept.
    streams = [(s.get("index"), s.get("codec_type")) for s in probe_data.get("streams", [])
               if s.get("codec_type") in ("video", "audio", "subtitle")
               and not (s.get("disposition") or {}).get("attached_pic")]
    names = {"video": "video", "audio": "audio", "subtitles": "subtitle"}
    if [(t.id, names.get(t.type)) for t in info.tracks] != streams:
        # Nothing below can pair a track with its ffprobe stream.
        return reasons + ["mkvmerge numbers its tracks differently from ffprobe"]
    tags_by_index = {s.get("index"): (s.get("tags") or {}) for s in probe_data.get("streams", [])}
    rewritten = []
    for t in info.tracks:
        if t.id not in kept or t.id in retagged:
            continue
        written = tags_by_index.get(t.id, {}).get("language") or "und"
        if written != (t.language or "und"):
            rewritten.append(f"{written} (track {t.id}) as {t.language or 'und'}")
    if rewritten:
        reasons.append("mkvmerge would write back " + ", ".join(rewritten))
    return reasons


def attachments_kept(info: MatroskaInfo, probe_data: dict, dropped: set[int]) -> list[int] | None:
    """
    The attachments left once the covers in dropped (ffprobe's indices) are
    gone, by mkvmerge's ids, which count attachments alone. None when the
    two do not list the same files in the same order, as nothing then says
    which id is the cover: the job stays with FFmpeg rather than guess.

    ffprobe shows an attachment as one, or, when it is an image it reads,
    as a video stream with the attached_pic disposition.
    """
    shown = [(s.get("index"), (s.get("tags") or {}).get("filename") or "")
             for s in probe_data.get("streams", [])
             if s.get("codec_type") == "attachment"
             or (s.get("disposition") or {}).get("attached_pic")]
    if [name for _, name in shown] != [name for _, name in info.attachments]:
        return None
    return [ident for (ident, _), (index, _) in zip(info.attachments, shown)
            if index not in dropped]


# ── The command ──────────────────────────────────────────────────────────────

def build_mkvmerge_command(input_path: str, output_path: str, decision,
                           all_tracks: Sequence[dict], keep_date: bool,
                           attachments: Sequence[int] | None = None) -> list[str]:
    """
    The mkvmerge argv for a job's Matroska output, keeping what
    build_ffmpeg_command keeps: every video track (named only when the job
    drops one, a cover), the audio and subtitles the job neither drops nor
    extracts, the attachments (fonts and cover art alike, all of which
    mkvmerge copies unasked; only those given, by mkvmerge's ids, when the
    job drops a cover), and the file's chapters and tags. Tracks come out in
    build_ffmpeg_command's order, so a revert point's capture finds them
    where an FFmpeg run would have put them.

    keep_date says the source has a date of its own. mkvmerge then writes
    the time it ran, and write_date_utc puts the source's back; without one
    it writes none, as FFmpeg writes none.

    --gui-mode prints progress as "#GUI#progress 45%" (parse_gui_progress).
    """
    kept = kept_track_ids(decision, all_tracks)
    kind_of = {t["stream_index"]: t["track_type"] for t in all_tracks}
    by_type = {kind: [i for i in kept if kind_of[i] == kind]
               for kind in ("video", "audio", "subtitle")}
    cmd = [app_settings.MKVMERGE_PATH, "--gui-mode", "--output", output_path]
    cmd += (["--audio-tracks", ",".join(map(str, by_type["audio"]))] if by_type["audio"]
            else ["--no-audio"])
    cmd += (["--subtitle-tracks", ",".join(map(str, by_type["subtitle"]))] if by_type["subtitle"]
            else ["--no-subtitles"])
    if len(by_type["video"]) < list(kind_of.values()).count("video"):
        cmd += ["--video-tracks", ",".join(map(str, by_type["video"]))]
    for index, language in sorted(retagged_languages(decision).items()):
        if index in kept:
            cmd += ["--language", f"{index}:{language}"]
    if kept:
        cmd += ["--track-order", ",".join(f"0:{i}" for i in kept)]
    if attachments is not None:
        cmd += (["--attachments", ",".join(map(str, attachments))] if attachments
                else ["--no-attachments"])
    if not keep_date:
        cmd.append("--no-date")
    cmd.append(input_path)
    return cmd


_GUI_PROGRESS = re.compile(r"^#GUI#progress (\d+(?:\.\d+)?)%$")


def parse_gui_progress(line: str) -> float | None:
    """A percentage from one line of mkvmerge --gui-mode output, or None."""
    m = _GUI_PROGRESS.match(line.strip())
    return float(m.group(1)) if m else None


# ── The date the file says it was made ───────────────────────────────────────
#
# Matroska keeps it as DateUTC in the segment's Info: nanoseconds since
# 2001-01-01, an 8-byte signed integer. ffprobe shows it as creation_time to
# the microsecond, so it is copied from file to file as stored rather than
# through that text. mkvpropedit --set date drops the fraction (measured
# with 104.0: .460353 came back .000000), so it is written here, in place
# of the value mkvmerge wrote, which is the same size.

_EBML_HEADER, _SEGMENT, _INFO, _DATE_UTC = 0x1A45DFA3, 0x18538067, 0x1549A966, 0x4461
# Info follows the SeekHead and any padding at the start of the segment,
# well inside this for every muxer measured.
_HEADER_READ = 1 << 20


class DateUnreadable(Exception):
    """The file's Info, or a DateUTC in it, could not be found or read. Also
    what _vint and _element raise for bytes that are not EBML, whatever is
    being read."""


def _vint(data: bytes, pos: int, keep_marker: bool) -> tuple[int, int, bool]:
    """(value, position after it, whether it is EBML's "unknown size")."""
    if pos >= len(data):
        raise DateUnreadable("the header ends early")
    first = data[pos]
    length = 1
    while length <= 8 and not first & (0x80 >> (length - 1)):
        length += 1
    if length > 8 or pos + length > len(data):
        raise DateUnreadable("not an EBML number")
    value = first if keep_marker else first & (0xFF >> length)
    for b in data[pos + 1:pos + length]:
        value = (value << 8) | b
    unknown = not keep_marker and value == (1 << (7 * length)) - 1
    return value, pos + length, unknown


def _element(data: bytes, pos: int) -> tuple[int, int, int, bool]:
    """(id, start of its data, size, unknown size) of the element at pos."""
    eid, pos, _ = _vint(data, pos, keep_marker=True)
    size, pos, unknown = _vint(data, pos, keep_marker=False)
    return eid, pos, size, unknown


def _date_position(data: bytes) -> int | None:
    """Where DateUTC's eight bytes start, or None for an Info without one."""
    eid, start, size, unknown = _element(data, 0)
    if eid != _EBML_HEADER or unknown:
        raise DateUnreadable("not an EBML file")
    eid, pos, _, _ = _element(data, start + size)
    if eid != _SEGMENT:
        raise DateUnreadable("no segment after the EBML header")
    while pos < len(data):
        eid, start, size, unknown = _element(data, pos)
        if eid == _INFO:
            if unknown:
                raise DateUnreadable("the Info has no size")
            end, at = start + size, start
            while at < end:
                child, cstart, csize, cunknown = _element(data, at)
                if cunknown:
                    raise DateUnreadable("an element of the Info has no size")
                if child == _DATE_UTC:
                    if csize != 8:
                        raise DateUnreadable(f"a DateUTC of {csize} bytes")
                    return cstart
                at = cstart + csize
            return None
        if unknown:
            raise DateUnreadable("an element before the Info has no size")
        pos = start + size
    raise DateUnreadable("no Info in the first megabyte")


def read_date_utc(path: str) -> int | None:
    """The file's DateUTC as stored, or None when it has none."""
    with open(path, "rb") as f:
        data = f.read(_HEADER_READ)
    at = _date_position(data)
    return None if at is None else struct.unpack(">q", data[at:at + 8])[0]


def write_date_utc(path: str, value: int) -> None:
    """
    Overwrite the file's DateUTC with value, in place. The file must
    already have one (mkvmerge writes one unless told --no-date); the
    value is read back before this returns.
    """
    with open(path, "r+b") as f:
        data = f.read(_HEADER_READ)
        at = _date_position(data)
        if at is None:
            raise DateUnreadable("the file has no DateUTC to overwrite")
        f.seek(at)
        f.write(struct.pack(">q", value))
    if read_date_utc(path) != value:
        raise DateUnreadable("the date did not read back")


# ── Chapters that set the order a file plays in ──────────────────────────────
#
# An edition with EditionFlagOrdered set does not only name parts of the
# film: it says which parts play, and in which order. One file can hold two
# cuts of a film that way, and an episode can play an opening kept in a file
# of its own (a chapter that names another segment occurs only in such an
# edition, by the Matroska specification). Nothing in ffprobe's output says
# so, and mkvmerge -J only counts chapters. mkvextract does, but took 19 ms a
# file where this takes well under one, and it is asked of every Matroska
# file whenever one is decided: on 600 files it added 11 s to a re-check of
# 2.8 s. The two agreed on 95 files of 96, the other cut off inside its
# header.

_SEEK_HEAD, _SEEK, _SEEK_ID, _SEEK_POSITION = 0x114D9B74, 0x4DBB, 0x53AB, 0x53AC
_CLUSTER, _CHAPTERS, _EDITION, _ORDERED = 0x1F43B675, 0x1043A770, 0x45B9, 0x45DD
_TRACKS, _TRACK, _TRACK_TYPE, _CODEC_ID = 0x1654AE6B, 0xAE, 0x83, 0x86
# An element's id and size take at most 4 and 8 bytes.
_ELEMENT_HEAD = 12
# Far beyond any real file's chapters or tracks, and no more than this is read
# for a size that is not one.
_MOST_READ = 1 << 24


def _children(data: bytes, start: int, end: int):
    """(id, start of its data, end of it) of each element from start to end."""
    while start < end:
        eid, at, size, _ = _element(data, start)
        start = at + size
        yield eid, at, start


def _in_segment(f, wanted: int) -> bytes | None:
    """
    The data of an open Matroska file's Chapters or Tracks, whichever id is
    wanted, or None when it has none. Muxers put them before the first
    cluster. mkvpropedit puts them at the end of a file with no room for them
    there, and the SeekHead then says where, or names another SeekHead at the
    end that does.
    """
    def element_at(position: int) -> tuple[int, int, int]:
        """(id, start of its data, size) of the element at position."""
        f.seek(position)
        eid, start, size, _ = _element(f.read(_ELEMENT_HEAD), 0)
        return eid, position + start, size

    def data_at(start: int, size: int) -> bytes:
        f.seek(start)
        data = f.read(min(size, _MOST_READ))
        if len(data) != size:
            raise DateUnreadable("an element is not as long as it says")
        return data

    def places_named_by(seek_head: bytes) -> list[int]:
        found = []
        for eid, start, end in _children(seek_head, 0, len(seek_head)):
            if eid != _SEEK:
                continue
            entry = {child: seek_head[a:b]
                     for child, a, b in _children(seek_head, start, end)}
            if int.from_bytes(entry.get(_SEEK_ID, b"")) in (wanted, _SEEK_HEAD):
                found.append(segment + int.from_bytes(entry.get(_SEEK_POSITION, b"")))
        return found

    _, start, size = element_at(0)      # the EBML header
    eid, segment, _ = element_at(start + size)
    if eid != _SEGMENT:
        raise DateUnreadable("no segment after the EBML header")
    end_of_file = f.seek(0, os.SEEK_END)
    named: list[int] = []
    position = segment
    while position < end_of_file:
        eid, start, size = element_at(position)
        if eid == _CLUSTER:
            break
        if eid == wanted:
            return data_at(start, size)
        if eid == _SEEK_HEAD:
            named += places_named_by(data_at(start, size))
        position = start + size
    # Grows as a SeekHead names another; each place is read once, so two
    # that name each other end.
    for n, position in enumerate(named):
        if position in named[:n]:
            continue
        eid, start, size = element_at(position)
        if eid == wanted:
            return data_at(start, size)
        if eid == _SEEK_HEAD:
            named += places_named_by(data_at(start, size))
    return None


def has_ordered_chapters(path: str) -> bool | None:
    """
    Whether a Matroska file has an edition whose chapters set the order it
    plays in. Any edition, not only the default one: the others are what a
    player offers to choose between. None when it could not be read, with
    the reason in the log.
    """
    try:
        with open(path, "rb") as f:
            chapters = _in_segment(f, _CHAPTERS)
        return chapters is not None and any(
            child == _ORDERED and int.from_bytes(chapters[a:b]) == 1
            for eid, start, end in _children(chapters, 0, len(chapters)) if eid == _EDITION
            for child, a, b in _children(chapters, start, end))
    except (OSError, DateUnreadable) as exc:
        # The text rather than the exception: a log record that is kept keeps
        # its arguments, and through the traceback the scan that called this
        # and its rows, which SQLAlchemy then warned about.
        logger.warning("Could not read whether the chapters of %s set the order it "
                       "plays in: %s", path, str(exc))
        return None


def stored_as_in_avi(path: str) -> bool | None:
    """
    Whether a Matroska's film, its first video track, is stored the way an AVI
    stores it (V_MS/VFW/FOURCC): in the order its frames are decoded, with
    nothing that says when each is shown.

    mkvmerge stores most of what it takes from an AVI that way, Xvid and DivX
    with it, and H.264 when told to (--engage allow_avc_in_vfw_mode). FFmpeg
    takes the time such a file does give a frame for when it is decoded
    (matroska_parse_frame, libavformat/matroskadec.c, FFmpeg 8.1.3), so with
    B-frames it is an AVI's trouble over again: see probe.UNTIMED_IN_AVI and
    ffmpeg.times_to_generate. None when it could not be read, with the reason
    in the log.
    """
    try:
        with open(path, "rb") as f:
            tracks = _in_segment(f, _TRACKS) or b""
        for eid, start, end in _children(tracks, 0, len(tracks)):
            if eid != _TRACK:
                continue
            track = {child: tracks[a:b] for child, a, b in _children(tracks, start, end)}
            if int.from_bytes(track.get(_TRACK_TYPE, b"")) == 1:        # video
                return track.get(_CODEC_ID, b"").rstrip(b"\0") == b"V_MS/VFW/FOURCC"
        return False
    except (OSError, DateUnreadable) as exc:
        logger.warning("Could not read how the video of %s is stored: %s", path, str(exc))
        return None
