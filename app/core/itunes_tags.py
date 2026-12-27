"""
An MP4's own tags, put back as they were after FFmpeg has rewritten the file.

An MP4 holds its tags as a list of items, each a four-character name with its
values ("ilst", in moov/udta/meta), the way iTunes writes them. FFmpeg reads
some of the names, one value of each, and writes a fixed list of them
(mov_read_udta_string in libavformat/mov.c, mov_write_ilst_tag in movenc.c,
FFmpeg 8.1.3). Measured with real jobs on 23 tagged files: of two genres or
artists only one was left, episode 300 came out as 44, as one byte of the
number is kept, and the names FFmpeg does not know were gone. ffprobe shows
what FFmpeg reads, so the check for lost tags (probe.lost_file_tags) saw
nothing in 17 of them. Where it did see one, a content rating or a cast, the
file was left alone for good, and that was every file sickbeard_mp4_automator
had tagged, as it writes the cast into each.

So the items are copied from the original instead, byte for byte, into the
finished file while it is still in the temp folder: after a job, after an AC3
Forge add or undo (worker._put_back_mp4_tags), and after a revert, whose point
holds them (revert_restore). The room for them is made by FFmpeg. The command
gives it a tag at least as long as all of them (room_for), and put_back writes
over that, so no box after it moves and nothing else in the file is touched.
What is left over becomes a "free" box behind the list, as iTunes leaves one.

A file whose items FFmpeg writes back alike is not touched (not_written).
Other kinds of tags in an MP4, QuickTime metadata keys for one, are not read
here, and probe.lost_file_tags answers for those as before.
"""
import base64
import io
import logging
import struct
from collections.abc import Iterator, Mapping, Sequence
from typing import NamedTuple

from app.core.unfinished import _MP4_STARTS

logger = logging.getLogger(__name__)

# The tag whose value makes the room. Any that FFmpeg writes would do: the
# whole list is written over.
_ROOM_TAG = "lyrics"
# A command's argument can be 128 KiB long on Linux, and one longer stops
# FFmpeg from starting. Files with more than this are left alone.
MOST_BYTES = 100_000

# What put_back leaves as FFmpeg wrote it: the covers, which a job may be
# there to remove, and the name of the program that wrote the file.
_FFMPEGS = (b"covr", b"\xa9too")
# Room left over, by its two names.
_PADDING = (b"free", b"skip")
# How many samples the encoder put before and after one audio track. A job can
# remove that track, and FFmpeg reads it for whichever comes last, so it is
# not copied, and a file that has it is left alone, as it was.
_GAPLESS = "iTunSMPB"

# The items FFmpeg 8.1.3 writes back as they were, when each is there once:
# a text, a number in so many bytes of which FFmpeg keeps the last, and a
# number with a total.
_TEXTS = frozenset({b"\xa9nam", b"\xa9ART", b"aART", b"\xa9wrt", b"\xa9alb", b"\xa9day",
                    b"\xa9cmt", b"\xa9gen", b"cprt", b"\xa9grp", b"\xa9lyr", b"desc", b"ldes",
                    b"tvsh", b"tven", b"tvnn", b"keyw"})
_NUMBERS = {b"tves": 4, b"tvsn": 4, b"stik": 1, b"hdvd": 1, b"pgap": 1, b"cpil": 1}
_COUNTS = frozenset({b"trkn", b"disk"})
_TEXT, _INTEGER = 1, 21


class Item(NamedTuple):
    """One tag: its four-character name, the name to show for it, and the
    whole box as it is in the file."""
    kind: bytes
    name: str
    raw: bytes


class _Box(NamedTuple):
    kind: bytes
    start: int
    body: int
    end: int


def _boxes(f, start: int, end: int) -> Iterator[_Box]:
    """The boxes from start to end. Stops at one that does not fit."""
    while start + 8 <= end:
        f.seek(start)
        head = f.read(16)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head[:8])
        body = start + 8
        if size == 1 and len(head) == 16:
            size, body = struct.unpack(">Q", head[8:])[0], start + 16
        elif size == 0:
            size = end - start
        if start + size > end or start + size < body:
            return
        yield _Box(kind, start, body, start + size)
        start += size


def _inside(f, box: _Box, kind: bytes) -> Iterator[_Box]:
    return (inner for inner in _boxes(f, box.body, box.end) if inner.kind == kind)


def _tag_list(f) -> _Box | None:
    """The list of tags, or None for a file without one: not an MP4, or one
    whose tags are of another kind."""
    if f.read(8)[4:] not in _MP4_STARTS:
        return None
    whole = _Box(b"", 0, 0, f.seek(0, io.SEEK_END))
    moov = next(_inside(f, whole, b"moov"), None)
    if moov is None:
        return None
    for udta in _inside(f, moov, b"udta"):
        for meta in _inside(f, udta, b"meta"):
            # Four bytes of version and flags first, which QuickTime's own
            # leaves out.
            f.seek(meta.body + 4)
            if f.read(4) != b"hdlr":
                meta = meta._replace(body=meta.body + 4)
            for handler in _inside(f, meta, b"hdlr"):
                f.seek(handler.body + 8)
                if f.read(4) == b"mdir":
                    return next(_inside(f, meta, b"ilst"), None)
    return None


def _raw(f, box: _Box) -> bytes:
    f.seek(box.start)
    return f.read(box.end - box.start)


def _shown_name(kind: bytes, raw: bytes) -> str:
    """An item's name for the user. One of the user's own ("----") has its
    name in a box, after four bytes of version and flags."""
    if kind == b"----":
        for box in _boxes(io.BytesIO(raw), 8, len(raw)):
            if box.kind == b"name":
                return raw[box.body + 4:box.end].decode("utf-8", "replace")
    return kind.decode("latin-1")


def read_items(path: str) -> list[Item] | None:
    """The file's own tags, without what put_back leaves to FFmpeg and
    without _GAPLESS. [] for a file with none, None for one that cannot be
    read."""
    try:
        with open(path, "rb") as f:
            found = _tag_list(f)
            if found is None:
                return []
            items = []
            for box in _boxes(f, found.body, found.end):
                if box.kind in _FFMPEGS or box.kind in _PADDING:
                    continue
                raw = _raw(f, box)
                items.append(Item(box.kind, _shown_name(box.kind, raw), raw))
    except OSError as exc:
        logger.warning("Could not read the tags of %s: %s", path, exc)
        return None
    return [item for item in items if item.name != _GAPLESS]


def _written_alike(item: Item) -> bool:
    """Whether FFmpeg writes the item back as it is (_TEXTS, _NUMBERS,
    _COUNTS): one value, of the one type FFmpeg gives it, whole."""
    first = next(_boxes(io.BytesIO(item.raw), 8, len(item.raw)), None)
    if first is None or first.kind != b"data":
        return False
    # To the end of the item: a second value makes the first too long for a
    # number, and puts zero bytes in a text.
    held = item.raw[first.body:]
    if len(held) < 8 or held[4:8] != bytes(4):
        return False
    of_type, value = int.from_bytes(held[:4], "big"), held[8:]
    if item.kind in _TEXTS:
        try:
            value.decode()
        except UnicodeDecodeError:
            return False
        return of_type == _TEXT and value != b"" and b"\0" not in value
    if item.kind in _NUMBERS:
        return (of_type == _INTEGER and len(value) == _NUMBERS[item.kind]
                and not any(value[:-1]))
    if item.kind in _COUNTS:
        # Nothing, the number, the total, nothing: two bytes each.
        return (of_type == 0 and len(value) == 8 and value[2:4] != b"\0\0"
                and value[:2] == value[6:] == b"\0\0")
    return False


def not_written(items: Sequence[Item]) -> list[str]:
    """The names of the items FFmpeg would not write back as they are."""
    kinds = [item.kind for item in items]
    names = [item.name for item in items
             if kinds.count(item.kind) > 1 or not _written_alike(item)]
    return list(dict.fromkeys(names))


def to_put_back(path: str) -> list[Item] | None:
    """All of the file's items (read_items) when FFmpeg would not write each
    back as it is, or [] when it would. None when they cannot be read."""
    items = read_items(path)
    return items if items is None or not_written(items) else []


def room_for(items: Sequence[Item] | None) -> dict[str, str]:
    """
    The tag to give FFmpeg so that the file it writes has room for the items
    (put_back): as long as they are, with its own two headers to spare. {}
    for none, and for more than one argument holds (MOST_BYTES).
    """
    size = sum(len(item.raw) for item in items or ())
    return {_ROOM_TAG: "x" * size} if 0 < size <= MOST_BYTES else {}


def for_log(command: Sequence[str]) -> str:
    """A command as the log shows it, with the tag that makes the room cut
    short."""
    return " ".join(f"{_ROOM_TAG}=(room for the file's own tags)"
                    if arg.startswith(f"{_ROOM_TAG}=xxxxxxxx") else arg for arg in command)


def put_back(items: Sequence[Item], path: str) -> str | None:
    """
    Write the items over the tags FFmpeg wrote into the file, where room_for
    made room for them. None when the file then holds them all; otherwise why
    it does not, and it must not replace anything, as it may hold the tag that
    made the room.
    """
    if sum(len(item.raw) for item in items) > MOST_BYTES:
        return f"they take up more than {MOST_BYTES} bytes"
    try:
        with open(path, "r+b") as f:
            found = _tag_list(f)
            if found is None:
                return "the new file has no place for them"
            new = b"".join([*(item.raw for item in items),
                            *(_raw(f, box) for box in _boxes(f, found.body, found.end)
                              if box.kind in _FFMPEGS)])
            spare = found.end - found.body - len(new)
            if spare < 8:
                return "the new file has no room for them"
            f.seek(found.start)
            f.write(struct.pack(">I4s", 8 + len(new), b"ilst") + new
                    + struct.pack(">I4s", spare, b"free") + bytes(spare - 8))
    except OSError as exc:
        return str(exc)
    return None if read_items(path) == list(items) else "the new file does not hold them"


def pack(items: Sequence[Item]) -> str:
    """The items as a revert point's manifest holds them."""
    return base64.b64encode(b"".join(item.raw for item in items)).decode()


def unpack(manifest: Mapping) -> list[Item]:
    """The items a revert point recorded (revert.build_manifest); [] for a
    point from before it recorded any."""
    raw = base64.b64decode(manifest.get("itunes_tags") or "")
    found = [(box.kind, raw[box.start:box.end]) for box in _boxes(io.BytesIO(raw), 0, len(raw))]
    return [Item(kind, _shown_name(kind, whole), whole) for kind, whole in found]
