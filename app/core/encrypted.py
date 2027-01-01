"""
A file's encrypted tracks, which a job or AC3 Forge would make unreadable.

A streaming download that was never decrypted plays with its key and nowhere
without it. What says how to use the key is in the file: the scheme, which bytes
of a packet are encrypted, and the number each packet starts from. FFmpeg does
not copy that. Given such an MP4 it copies the packets as they are, writes a
plain H.264 track around them, and exits 0. The job counted as a success, and
with the key the file that had played without an error gave up to 2239 in twelve
seconds. A revert did not bring it back, as it puts tracks together the same way.

So such a file is left as it is (decision.analyze_file, forge.add_refusal). Each
of its encrypted tracks is stored with the codec "encrypted" (probe.ENCRYPTED),
so whatever asks for an AAC or an H.264 track finds none. One encrypted track is
enough: a job would write the file without what it needs, and a track dropped
could not be put back by a revert.

ffprobe says it for a Matroska or a WebM (enc_key_id, the key's number), and for
a TS as HLS encrypts one, by its stream type. For an MP4 it says nothing, unless
the file also holds what a licence server wants to know. There the name of the
track's sample entry does: "encv" or "enca" stands where "avc1" or "mp4a" would,
and iTunes' own protection has "drmi" and "drms". So that is read here.

Not found: a WMV with Microsoft's protection, which a job ruins as well. ffprobe
shows its key's number as an ordinary tag, and a copy that is no longer protected
still has it. Nor a Matroska that does not say which key it wants, which FFmpeg
does not take for encrypted.
"""
import io
import logging
from collections.abc import Iterator
from typing import BinaryIO

from app.core.itunes_tags import _Box, _boxes, _inside

logger = logging.getLogger(__name__)

# How the names of an encrypted track's sample entry start: ISO/IEC 14496-12
# has encv, enca, enct and encs among others, and iTunes drmi and drms.
_ENTRIES = (b"enc", b"drm")

# What ffprobe gives as the codec tag of a TS's track that HLS has encrypted
# (SAMPLE-AES): the stream type, one each for H.264, AAC, AC3 and E-AC3
# (HLS_SAMPLE_ENC_types, libavformat/mpegts.c, FFmpeg 8.1.3), or "apad", which
# Apple's format puts on a sound track beside it.
_SAMPLE_AES = frozenset({"0x00db", "0x00cf", "0x00c1", "0x00c2", "0x64617061"})


def _down(f: BinaryIO, box: _Box, *kinds: bytes) -> Iterator[_Box]:
    """The boxes of the last of `kinds`, each kind inside the one before it."""
    if not kinds:
        yield box
        return
    for inner in _inside(f, box, kinds[0]):
        yield from _down(f, inner, *kinds[1:])


def _mp4_tracks(path: str) -> set[int]:
    """
    The numbers of an MP4's encrypted tracks. Only the index is read, 0.5 ms
    for a film of two hours, and only the first: one written in fragments has
    thousands of boxes after it.
    """
    found = set()
    with open(path, "rb") as f:
        whole = _Box(b"", 0, 0, f.seek(0, io.SEEK_END))
        index = next(_inside(f, whole, b"moov"), None)
        for track in _inside(f, index, b"trak") if index else ():
            # Past four bytes of flags and four more that count the entries.
            # There can be several: a film's start is often left in the clear.
            if not any(entry.kind.startswith(_ENTRIES)
                       for table in _down(f, track, b"mdia", b"minf", b"stbl", b"stsd")
                       for entry in _boxes(f, table.body + 8, table.end)):
                continue
            for header in _inside(f, track, b"tkhd"):
                f.seek(header.body)
                data = f.read(24)
                # Behind two dates, of eight bytes each in version 1.
                at = 20 if data[:1] == b"\1" else 12
                found.add(int.from_bytes(data[at:at + 4]))
    return found


def mark_encrypted(probe_data: dict, path: str) -> None:
    """Set "encrypted" on each of ffprobe's streams that is (probe.probe_file)."""
    formats = probe_data.get("format", {}).get("format_name", "").split(",")
    numbers: set[int] = set()
    if "mp4" in formats:
        try:
            numbers = _mp4_tracks(path)
        except OSError as exc:
            logger.warning("Could not look for encrypted tracks in %s: %s", path, exc)
    for stream in probe_data.get("streams", []):
        if (int(stream.get("id", "0"), 16) in numbers
                # In small letters. A copy FFmpeg made has the same in capitals,
                # as a tag, and nothing in it is marked as encrypted any more.
                or "enc_key_id" in stream.get("tags", {})
                or ("mpegts" in formats and stream.get("codec_tag") in _SAMPLE_AES)):
            stream["encrypted"] = True
