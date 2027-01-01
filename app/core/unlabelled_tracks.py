"""
A Blu-ray's PGS subtitles or LPCM sound inside a TS that does not say so.

FFmpeg's TS muxer has no type for either. Asked to copy one it writes the track
whole, as private data of no known kind, and exits 0 (ffmpeg.TS_CODECS). Up to
v2.2.6 a job on a Blu-ray's TS that stayed a TS did that to every such track it
was meant to keep. No job does so any more, but the films are there. ffprobe
shows such a track as a data stream, and a job maps none, so the film's next
one, a conversion to MP4 for most, took them out for good and counted as a
success. No revert point could hold them either.

So such a film is left as it is (decision.analyze_file). The packets say what
the table does not: every PGS segment and every LPCM frame starts with its own
length, and those have to add up to exactly the packet they came in.

Rejected: leaving alone every TS with an unlabelled track. A recording that
FFmpeg has copied is full of them, 211 in 101 of TSDuck's captures, and most
hold nothing FFmpeg reads as packets at all. For the same reason a track whose
packets are never found is not taken for one of these.
"""
import logging
import os
import re
from collections.abc import Iterator
from typing import BinaryIO

logger = logging.getLogger(__name__)

# FFmpeg writes a TS in packets of 188 bytes. A Blu-ray's own have 192, and what
# is in one of those was not written by a job.
_PACKET = 188

# How much is read at a time, and from how many places in the film while it is
# only sampled: 1 MB and 32. The tables stand at the start, so a TS without such
# a track costs the first of them.
_PART = _PACKET * 5577
_PLACES = 32

# How many of a track's packets are looked at before it is taken for something
# else: more than one, as the first can be damaged.
_ENOUGH = 5

_PRIVATE_DATA = 0x06        # stream_type in the programme map table
_LANGUAGE = 0x0A            # ISO_639_language_descriptor, all it adds to one

# Segment types, as libbluray names them: palette, object, composition, window
# and end of a PGS subtitle, then style and dialogue of a text one.
_PGS_SEGMENTS = frozenset({0x14, 0x15, 0x16, 0x17, 0x80})
_TEXT_SEGMENTS = frozenset({0x81, 0x82})

# What the header of a frame of LPCM can say (pcm_bluray_parse_header,
# libavcodec/pcm-bluray.c): mono to 7.1, and 48, 96 or 192 kHz.
_LPCM_CHANNELS = frozenset({1, 3, 4, 5, 6, 7, 8, 9, 10, 11})
_LPCM_RATES = frozenset({1, 4, 5})


def _segments(data: bytes, kinds: frozenset[int]) -> bool:
    """Whether `data` is whole subtitle segments of these types and nothing else."""
    at = 0
    while at + 3 <= len(data) and data[at] in kinds:
        at += 3 + int.from_bytes(data[at + 1:at + 3])
    return at == len(data) > 0


def _lpcm(data: bytes) -> bool:
    """Whether `data` is whole frames of LPCM. FFmpeg puts several in a packet."""
    at = 0
    while (at + 4 <= len(data) and data[at + 2] >> 4 in _LPCM_CHANNELS
           and data[at + 2] & 0x0F in _LPCM_RATES and data[at + 3] >> 6):
        at += 4 + int.from_bytes(data[at:at + 2])
    return at == len(data) > 0


def _name(data: bytes) -> str:
    """What a packet's contents are, in words for the user, "" for anything else."""
    if _segments(data, _PGS_SEGMENTS):
        return "PGS subtitles"
    if _segments(data, _TEXT_SEGMENTS):
        return "Blu-ray text subtitles"
    return "Blu-ray LPCM audio" if _lpcm(data) else ""


def _packets(part: bytes, pid: int) -> Iterator[tuple[bool, bytes]]:
    """
    Each TS packet of one track in `part`, as whether something starts in it and
    what it carries. Found with a regular expression, as a film has millions: 6
    GB took 3 s so, and Python looking at each packet would take minutes.
    """
    second = b"".join(re.escape(bytes([flags | pid >> 8])) for flags in (0x00, 0x20, 0x40, 0x60))
    ours = re.compile(b"\x47[" + second + b"]" + re.escape(bytes([pid & 0xFF])), re.DOTALL)
    for match in ours.finditer(part):
        packet = part[match.start():match.start() + _PACKET]
        # The three bytes can stand anywhere in another track's packet.
        if match.start() % _PACKET or len(packet) < _PACKET:
            continue
        yield bool(packet[1] & 0x40), packet[4 + (1 + packet[4] if packet[3] & 0x20 else 0):]


def _table(part: bytes, pid: int) -> bytes:
    """The first whole table sent under `pid`, without its checksum, or b""."""
    table = b""
    for starts, data in _packets(part, pid):
        if starts and data:
            table = data[1 + data[0]:]
        elif table:
            table += data
        end = 3 + (int.from_bytes(table[1:3]) & 0x0FFF)
        if 3 < end <= len(table):
            return table[:end - 4]
    return b""


def _unlabelled(part: bytes) -> list[int]:
    """
    The tracks the film's tables call private data and say nothing more of, but
    perhaps a language. A broadcast's own carry a descriptor saying what they
    are: none of the 854 in TSDuck's captures came without one.
    """
    pids = []
    programmes = _table(part, 0)
    for at in range(8, len(programmes) - 3, 4):
        tracks = _table(part, int.from_bytes(programmes[at + 2:at + 4]) & 0x1FFF)
        start = 12 + (int.from_bytes(tracks[10:12]) & 0x0FFF)
        while start + 5 <= len(tracks):
            end = start + 5 + (int.from_bytes(tracks[start + 3:start + 5]) & 0x0FFF)
            said, tag = set(), start + 5
            while tag + 2 <= min(end, len(tracks)):
                said.add(tracks[tag])
                tag += 2 + tracks[tag + 1]
            if tracks[start] == _PRIVATE_DATA and said <= {_LANGUAGE}:
                pids.append(int.from_bytes(tracks[start + 1:start + 3]) & 0x1FFF)
            start = end
    return pids


def _contents(part: bytes, pid: int) -> Iterator[bytes]:
    """
    What each of a track's own packets (PES) holds, of those that lie whole in
    `part`. They span TS packets, and one of a sparse track can end long before
    the next starts, so its own length says where it does.
    """
    unit = b""
    for starts, data in _packets(part, pid):
        if starts:
            unit = data
        elif unit:
            unit += data
        if unit[:3] == b"\0\0\1" and len(unit) >= 9:
            length = int.from_bytes(unit[4:6])
            if 0 < length <= len(unit) - 6:
                yield unit[9 + unit[8]:6 + length]
                unit = b""


def _parts(film: BinaryIO, to_the_end: bool) -> Iterator[bytes]:
    """The film after its first part: from places spread over it, then, when asked, all of it."""
    size = os.fstat(film.fileno()).st_size
    if size <= _PART:
        return
    for place in range(1, _PLACES):
        film.seek(size * place // _PLACES // _PACKET * _PACKET)
        yield film.read(_PART)
    if to_the_end:
        logger.info("Reading %s to its end: it has a track that does not say what it is", film.name)
        film.seek(0)
        while part := film.read(_PART):
            yield part


def unlabelled_bluray_tracks(path: str, to_the_end: bool = False) -> str:
    """
    The Blu-ray tracks in a TS that nothing in it names, in words for the user:
    "PGS subtitles", or "Blu-ray LPCM audio and PGS subtitles". "" for none, and
    for a file that cannot be read, which FFmpeg reports when a job runs.

    A film's sound is in every part of it, but its first subtitle can come at
    any time, and forced ones are few: of twenty films with a single subtitle
    at a random place, sampling found 3 and reading to the end all 20. So a scan
    samples, and the job, before it starts, reads on `to_the_end` where a track
    is still not known. That is one more reading of the film, for one with such
    a track only.
    """
    try:
        with open(path, "rb") as film:
            first = film.read(_PART)
            if first[:1] != b"\x47" or first[_PACKET:_PACKET + 1] != b"\x47":
                return ""
            pids = _unlabelled(first)
            looked_at = dict.fromkeys(pids, 0)
            names: dict[int, str] = {}

            def look(part: bytes) -> None:
                for pid in list(looked_at):
                    for data in _contents(part, pid):
                        looked_at[pid] += 1
                        if name := _name(data):
                            names[pid] = name
                        if name or looked_at[pid] == _ENOUGH:
                            del looked_at[pid]
                            break

            look(first)
            if looked_at:
                for part in _parts(film, to_the_end):
                    look(part)
                    if not looked_at:
                        break
    except OSError as exc:
        logger.debug("Could not look for unlabelled tracks in %s: %s", path, exc)
        return ""
    return " and ".join(dict.fromkeys(names[pid] for pid in pids if pid in names))
