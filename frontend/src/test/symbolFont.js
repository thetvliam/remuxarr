/* ═══════════════════════════════════════════════════════════════════════════
 * SYMBOL FONT
 * What the UI draws and what its bundled fonts can draw, for
 * src/__tests__/symbolFont.test.js to compare.
 *
 * A character no bundled font has is not an error anywhere: each device
 * quietly draws it from a font of its own, at its own width, perhaps as a
 * colour emoji. So both sides are read from the files themselves.
 *
 * The fonts' characters come from the font files rather than from the
 * stylesheets' unicode-range lists alone. A browser needs both: the range to
 * try the font, and the font to have the character. A symbol listed but
 * never built into the font would pass a check of the lists.
 ═══════════════════════════════════════════════════════════════════════════ */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { brotliDecompressSync } from "node:zlib";
import { parse } from "@babel/parser";

/** Every non-ASCII character in one file's string literals, template strings
 *  and JSX text, as [{ char, line }]. Comments and regular expressions are
 *  not drawn, so they are left out. */
export function drawnCharacters(source) {
  const found = [];
  const add = (text, node) => {
    for (const char of text) {
      if (char.codePointAt(0) > 0x7e) found.push({ char, line: node.loc.start.line });
    }
  };
  const visit = (node) => {
    if (!node || typeof node.type !== "string") return;
    if (node.type === "StringLiteral" || node.type === "JSXText") add(node.value, node);
    if (node.type === "TemplateElement") add(node.value.cooked ?? "", node);
    for (const [key, value] of Object.entries(node)) {
      if (key === "loc" || /comments$/i.test(key)) continue;
      if (Array.isArray(value)) value.forEach(visit);
      else if (value && typeof value === "object") visit(value);
    }
  };
  visit(parse(source, { sourceType: "module", plugins: ["jsx"] }).program);
  return found;
}

/* Table numbers in a WOFF2 directory, and the one that means "spelled out". */
const CMAP = 0, GLYF = 10, LOCA = 11, SPELLED_OUT = 63;

/** The code points a .woff2 file has a glyph for, as a Set. Only what it
 *  takes to reach the cmap table, whose formats 4 and 12 are the ones read.
 *  Checked against fontTools on this app's symbol font and every Inter and
 *  JetBrains Mono subset it bundles. */
export function fontCodePoints(file) {
  const bytes = readFileSync(file);
  const tables = bytes.readUInt16BE(12), compressed = bytes.readUInt32BE(20);
  let at = 48;
  const length = () => {
    let value = 0, byte;
    do { byte = bytes[at++]; value = value * 128 + (byte & 127); } while (byte & 128);
    return value;
  };
  let offset = 0, cmapAt = null;
  for (let i = 0; i < tables; i++) {
    const flags = bytes[at++], tag = flags & 63, transform = flags >> 6;
    if (tag === SPELLED_OUT) at += 4;
    let size = length();
    // glyf and loca are stored transformed unless marked 3, the rest only
    // when marked, and a transformed table's stored size follows its real one.
    if (tag === GLYF || tag === LOCA ? transform !== 3 : transform !== 0) size = length();
    if (tag === CMAP) cmapAt = offset;
    offset += size;
  }
  const cmap = brotliDecompressSync(bytes.subarray(at, at + compressed)).subarray(cmapAt);

  const points = new Set();
  for (let i = 0; i < cmap.readUInt16BE(2); i++) {
    const start = cmap.readUInt32BE(8 + i * 8), format = cmap.readUInt16BE(start);
    if (format === 12) {
      for (let g = 0; g < cmap.readUInt32BE(start + 12); g++) {
        const group = start + 16 + g * 12;
        for (let c = cmap.readUInt32BE(group); c <= cmap.readUInt32BE(group + 4); c++) points.add(c);
      }
    } else if (format === 4) {
      const width = cmap.readUInt16BE(start + 6);
      const ends = start + 14, starts = ends + width + 2;
      const deltas = starts + width, ranges = deltas + width;
      for (let s = 0; s < width; s += 2) {
        const first = cmap.readUInt16BE(starts + s), last = cmap.readUInt16BE(ends + s);
        const delta = cmap.readUInt16BE(deltas + s), range = cmap.readUInt16BE(ranges + s);
        for (let c = first; c <= last && c !== 0xffff; c++) {
          const base = range ? cmap.readUInt16BE(ranges + s + range + (c - first) * 2) : c;
          if (range && base === 0) continue; // listed, with no glyph
          if ((base + delta) & 0xffff) points.add(c);
        }
      }
    }
  }
  return points;
}

const listed = (ranges) => new Set(ranges.split(",").flatMap(range => {
  const [first, last = first] = range.trim().slice(2).split("-").map(hex => parseInt(hex, 16));
  return Array.from({ length: last - first + 1 }, (_, i) => first + i);
}));

/** Each @font-face in a stylesheet: { family, weight, file, range }, the
 *  range a Set of code points. */
export function fontFaces(stylesheet) {
  const css = readFileSync(stylesheet, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  return [...css.matchAll(/@font-face\s*\{([^}]*)\}/g)].map(([, body]) => {
    const value = (name) => body.match(new RegExp(`${name}:\\s*([^;]+);`))?.[1].trim();
    return {
      family: value("font-family")?.replace(/['"]/g, ""),
      weight: value("font-weight"),
      file: join(dirname(stylesheet), value("src").match(/url\(([^)]+)\)/)[1]),
      range: listed(value("unicode-range") ?? ""),
    };
  });
}

/** The modules a file imports, in order. Commented-out imports are not. */
export function importsOf(source) {
  return parse(source, { sourceType: "module", plugins: ["jsx"] }).program.body
    .filter(node => node.type === "ImportDeclaration")
    .map(node => node.source.value);
}
