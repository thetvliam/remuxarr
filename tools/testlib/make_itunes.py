#!/usr/bin/env python3
"""
Give an MP4 the tags of an iTunes-style series episode, for
make_test_library.sh (file 57).

    make_itunes.py IN.mp4 COVER.jpg OUT.mp4

FFmpeg writes one value for a tag, a fixed list of tags, and one byte of an
episode's number, so it cannot write this file: two genres, two artists,
episode 300, a content rating and a cast, a tempo and an executive producer.
The list of tags is written here instead and put at the end of the moov, in
place of FFmpeg's own. IN.mp4 must end with its moov, as for make_chpl.py,
whose reasons and helpers this shares.

Python 3, standard library only, like the other helpers here.
"""
import struct
import sys

from make_chpl import boxes

CAST = ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>cast</key>'
        "<array><dict><key>name</key><string>Ann Actor</string></dict></array></dict></plist>\n")
TEXT, NUMBER, JPEG, NONE = 1, 21, 13, 0


def box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", 8 + len(body), kind) + body


def item(kind: bytes, *values, of: int = TEXT) -> bytes:
    return box(kind, *(box(b"data", struct.pack(">II", of, 0),
                           v.encode() if isinstance(v, str) else v) for v in values))


def own_name(name: str, value: str) -> bytes:
    """A tag by a name of its own, as iTunes writes its rating and cast."""
    return box(b"----", box(b"mean", bytes(4), b"com.apple.iTunes"),
               box(b"name", bytes(4), name.encode()),
               box(b"data", struct.pack(">II", TEXT, 0), value.encode()))


def main(source: str, cover: str, out: str) -> None:
    data = open(source, "rb").read()
    top = boxes(data, 0, len(data))
    if not top or top[-1][0] != "moov" or top[-1][3] != 8:
        raise SystemExit(f"{source} does not end with a moov of 32-bit size")
    _, moov, size, header = top[-1]
    kept = [data[at:at + n] for kind, at, n, _ in boxes(data, moov + header, moov + size)
            if kind != "udta"]
    tags = box(
        b"ilst",
        item(b"\xa9nam", "Three Hundred"), item(b"tvsh", "A Long Show"),
        item(b"tvsn", struct.pack(">I", 12), of=NUMBER),
        item(b"tves", struct.pack(">I", 300), of=NUMBER),
        item(b"trkn", struct.pack(">HHHH", 0, 300, 320, 0), of=NONE),
        item(b"\xa9gen", "Drama", "Comedy"),
        item(b"\xa9ART", "Ann Actor"), item(b"\xa9ART", "Bob Actor"),
        item(b"\xa9xpd", "Cid Producer"), item(b"tmpo", struct.pack(">H", 120), of=NUMBER),
        own_name("iTunEXTC", "us-tv|TV-14|500|"), own_name("iTunMOVI", CAST),
        item(b"covr", open(cover, "rb").read(), of=JPEG),
        item(b"\xa9too", "make_itunes.py"))
    handler = box(b"hdlr", bytes(8), b"mdirappl", bytes(9))
    udta = box(b"udta", box(b"meta", bytes(4), handler, tags))
    with open(out, "wb") as f:
        f.write(data[:moov] + box(b"moov", *kept, udta))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
