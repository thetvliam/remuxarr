#!/usr/bin/env python3
"""
Put a subtitle file inside an AVI, for make_test_library.sh (file 65).

    make_gab2.py IN.avi SUBTITLE OUT.avi

AVI-Mux GUI writes an SRT or SSA file into an AVI whole: a stream of type
"txts" with a single chunk, which holds the file behind a "GAB2" header, as
its author's paper on AVI files describes. FFmpeg reads such a stream and
writes none. The chunk goes ahead of the film, which is where FFmpeg then
misreads the film's second packet (ffmpeg.text_subtitle_in_avi). Where
AVI-Mux GUI itself puts it is not known here.

IN.avi must be one of FFmpeg's, under 1 GB: one RIFF part, whose index is
written anew.

Python 3, standard library only, like the other helpers here.
"""
import struct
import sys


def chunk(kind: bytes, contents: bytes) -> bytes:
    return kind + struct.pack("<I", len(contents)) + contents + b"\0" * (len(contents) % 2)


def chunks(data: bytes, at: int = 0):
    """(kind, contents) of each chunk from `at` on."""
    while at + 8 <= len(data):
        size, = struct.unpack("<I", data[at + 4:at + 8])
        yield data[at:at + 4], data[at + 8:at + 8 + size]
        at += 8 + size + size % 2


def with_subtitle(avi: bytes, subtitle: bytes) -> bytes:
    lists = {c[:4]: c[4:] for kind, c in chunks(avi, 12) if kind == b"LIST"}
    parts = list(chunks(lists[b"hdrl"]))
    header = next(c for kind, c in parts if kind == b"avih")
    streams = [b"".join(chunk(k, s) for k, s in chunks(c, 4) if k in (b"strh", b"strf"))
               for kind, c in parts if kind == b"LIST" and c[:4] == b"strl"]
    number = len(streams)
    # One sample, as long as the film: rate over scale is its seconds.
    frame_us, _, _, _, frames = struct.unpack("<5I", header[:20])
    streams.append(chunk(b"strh", struct.pack("<4s16x7I8x", b"txts", 1_000_000, frame_us * frames,
                                              0, 1, 0, 0, 0)) + chunk(b"strf", b""))
    name = "English\0".encode("utf-16-le")
    inside = (b"GAB2\0" + struct.pack("<HI", 2, len(name)) + name
              + struct.pack("<HI", 4, len(subtitle)) + subtitle)
    movie, index = b"movi", b""
    for kind, contents in [(b"%02dtx" % number, inside), *chunks(lists[b"movi"])]:
        if kind[:2].isdigit():
            index += kind + struct.pack("<3I", 16, len(movie), len(contents))
            movie += chunk(kind, contents)
    header = header[:24] + struct.pack("<I", number + 1) + header[28:]
    lists_out = b"hdrl" + chunk(b"avih", header) + b"".join(
        chunk(b"LIST", b"strl" + s) for s in streams)
    return chunk(b"RIFF", b"AVI " + chunk(b"LIST", lists_out) + chunk(b"LIST", movie)
                 + chunk(b"idx1", index))


if __name__ == "__main__":
    source, text, out = sys.argv[1:]
    with open(source, "rb") as a, open(text, "rb") as b, open(out, "wb") as made:
        made.write(with_subtitle(a.read(), b.read()))
