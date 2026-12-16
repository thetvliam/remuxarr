#!/usr/bin/env python3
"""Build frontend/src/assets/remuxarr-symbols.woff2 from Phosphor Icons (MIT).

The font holds the symbols the UI draws that neither bundled font has (see
frontend/src/symbols.css). It is committed, so nothing at build time or in CI
runs this: it is only for adding or changing a symbol. From a scratch folder:

    npm pack @phosphor-icons/core@2.1.1 && tar xf phosphor-icons-core-2.1.1.tgz
    pip install fonttools==4.69.1 brotli==1.2.1
    python3 <repo>/tools/build_symbol_font.py package/assets \\
        <repo>/frontend/src/assets/remuxarr-symbols.woff2

With those versions it writes the committed file byte for byte.

To add a symbol: add a line to ICONS, rebuild, and add its code point to both
unicode-range lists in symbols.css. src/__tests__/symbolFont.test.js fails if
the UI uses a symbol no bundled font has, or if the lists and the font differ.
"""
import re
import sys
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.svgLib.path import parse_path

ICONS = {
    "→": "bold/arrow-right-bold",
    "↺": "bold/arrow-counter-clockwise-bold",
    "↻": "bold/arrow-clockwise-bold",
    "⏸": "fill/pause-fill",
    "■": "fill/square-fill",
    "□": "bold/square-bold",
    "▭": "fill/subtitles-fill",
    "▶": "fill/play-fill",
    "▾": "fill/caret-down-fill",
    "◆": "fill/diamond-fill",
    "◇": "bold/diamond-bold",
    "●": "fill/circle-fill",
    "☰": "bold/list-bold",
    "♪": "fill/music-note-fill",
    "⚠": "fill/warning-fill",
    "⚡": "fill/lightning-fill",
    "✓": "bold/check-bold",
    "✕": "bold/x-bold",
    "✗": "fill/x-circle-fill",
    "⤺": "bold/arrow-u-up-left-bold",
}
UPM = 1000
BOX = 256            # Phosphor's viewBox
ADVANCE = 1200       # every icon is 1.2em wide, two JetBrains Mono cells
CENTRE = 364         # half the cap height of Inter and JetBrains Mono
ASCENT, DESCENT = 960, -240  # no taller than either font, so no line grows
# Seconds since 1904: 2026-12-16 00:00 UTC. FontBuilder would write the time
# of the run, and no two builds would be the same file.
BUILT = 3880224000


def main(assets, out):
    scale = ADVANCE / BOX
    glyphs = {".notdef": TTGlyphPen(None).glyph()}
    cmap = {}
    for char, icon in ICONS.items():
        svg = (Path(assets) / f"{icon}.svg").read_text(encoding="utf-8")
        paths = re.findall(r'<path[^>]*?\sd="([^"]+)"', svg)
        if not paths or re.search(r"<(circle|rect|line|poly|ellipse)", svg):
            sys.exit(f"{icon}: expected only <path> shapes")
        pen = TTGlyphPen(None)
        flip = (scale, 0, 0, -scale, 0, CENTRE + BOX / 2 * scale)
        for d in paths:
            parse_path(d, TransformPen(Cu2QuPen(pen, 0.8), flip))
        name = f"u{ord(char):04X}"
        glyphs[name] = pen.glyph()
        cmap[ord(char)] = name

    fb = FontBuilder(UPM, isTTF=True)
    fb.setupHead(unitsPerEm=UPM, created=BUILT, modified=BUILT)
    fb.font.recalcTimestamp = False
    fb.setupGlyphOrder(list(glyphs))
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    glyf = fb.font["glyf"]
    metrics = {}
    for name in glyphs:
        glyf[name].recalcBounds(glyf)
        metrics[name] = (ADVANCE, getattr(glyf[name], "xMin", 0) or 0)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=ASCENT, descent=DESCENT)
    fb.setupOS2(sTypoAscender=ASCENT, sTypoDescender=DESCENT, sTypoLineGap=0,
                usWinAscent=ASCENT, usWinDescent=-DESCENT)
    fb.setupNameTable({
        "familyName": "Remuxarr Symbols", "styleName": "Regular",
        "copyright": "Icons from Phosphor Icons, (c) 2023 Phosphor Icons, MIT License",
    })
    fb.setupPost()
    fb.font.flavor = "woff2"
    fb.font.save(out)
    print(f"{out}: {len(cmap)} symbols, {Path(out).stat().st_size} bytes")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
