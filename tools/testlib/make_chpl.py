#!/usr/bin/env python3
"""
Write an MP4 whose chapters are only a Nero chpl atom, for
make_test_library.sh (file 49).

    make_chpl.py WITH_CHAPTERS.mp4 WITHOUT_CHAPTERS.mp4 OUT.mp4

FFmpeg's MP4 muxer writes a file's chapters twice, as a chpl atom in
moov/udta and as a QuickTime chapter track, and has no option that leaves
the track out (disable_chpl drops the atom instead). Files with the atom
alone exist, and a job, an AC3 Forge run or a revert writing one with
FFmpeg adds the track (docs/reverting.md, What comes back differently).

So the chpl atom is taken byte for byte from WITH_CHAPTERS, a file FFmpeg
wrote with the chapters, and put at the end of moov/udta in
WITHOUT_CHAPTERS, the same streams written without them. WITHOUT_CHAPTERS
must end with its moov, as FFmpeg writes it without +faststart: growing a
moov that comes last moves no sample, so no chunk offset needs changing.
Anything else is refused rather than patched.

Python 3, standard library only, like the other helpers here.
"""
import struct
import sys


def boxes(buf: bytes, start: int, end: int) -> list[tuple[str, int, int, int]]:
    """(type, offset, size, header length) of each box in buf[start:end]."""
    found = []
    pos = start
    while pos + 8 <= end:
        size, kind = struct.unpack(">I4s", buf[pos:pos + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", buf[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise SystemExit(f"a {kind!r} box at {pos} runs past its parent")
        found.append((kind.decode("latin-1"), pos, size, header))
        pos += size
    return found


def find(buf: bytes, path: list[str]) -> tuple[str, int, int, int] | None:
    """The first box at path, such as ["moov", "udta", "chpl"], or None."""
    start, end, hit = 0, len(buf), None
    for name in path:
        hit = next((b for b in boxes(buf, start, end) if b[0] == name), None)
        if hit is None:
            return None
        start, end = hit[1] + hit[3], hit[1] + hit[2]
    return hit


def main(with_chapters: str, without_chapters: str, out: str) -> None:
    source = open(with_chapters, "rb").read()
    chpl = find(source, ["moov", "udta", "chpl"])
    if chpl is None:
        raise SystemExit(f"{with_chapters} has no moov/udta/chpl")
    atom = source[chpl[1]:chpl[1] + chpl[2]]

    data = bytearray(open(without_chapters, "rb").read())
    top = boxes(data, 0, len(data))
    if not top or top[-1][0] != "moov" or top[-1][3] != 8:
        raise SystemExit(f"{without_chapters} does not end with a moov of 32-bit size")
    moov = top[-1]
    if find(data, ["moov", "udta", "chpl"]) is not None:
        raise SystemExit(f"{without_chapters} already has a chpl atom")
    udta = find(data, ["moov", "udta"])
    if udta is None:
        data += struct.pack(">I4s", 8 + len(atom), b"udta") + atom
        grown = 8 + len(atom)
    elif udta[3] == 8 and udta[1] + udta[2] == moov[1] + moov[2]:
        data += atom
        struct.pack_into(">I", data, udta[1], udta[2] + len(atom))
        grown = len(atom)
    else:
        raise SystemExit(f"{without_chapters}: udta is not the last box in moov")
    struct.pack_into(">I", data, moov[1], moov[2] + grown)
    with open(out, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
