/**
 * Every character the UI draws comes from a bundled font.
 *
 * Inter and JetBrains Mono, as bundled, have none of the symbols in the
 * header's buttons or most of those elsewhere, so each device drew them from
 * its own fonts: at its own widths, and as colour emoji where it had them.
 * symbols.css adds a small font of them to both families. Nothing shows when
 * that stops being enough, so these read the UI's source and the fonts and
 * compare. src/test/symbolFont.js does the reading, and is pinned first, so
 * that the checks after it passing means "nothing missing" rather than
 * "nothing looked for".
 *
 * The weight ranges are pinned because a wrong one fails far from the
 * symbols: with 100 900 on JetBrains Mono, Chromium drew every ordinary
 * letter in Terminal from another font. jsdom draws nothing, so that and the
 * symbols' look are Chromium's to prove.
 *
 * Text the server sends is not read here. The one symbol it uses in text
 * outside the log is the arrow, which the UI draws as well.
 *
 * Verified by mutation, 13 applied, 13 killed:
 *   • JetBrains Mono's symbols at 100 900, and Inter's at 100 800
 *   • a family name misspelt
 *   • a code point dropped from one of the two lists
 *   • the font rebuilt without a symbol the lists still name
 *   • the import of symbols.css commented out
 *   • a new symbol in a string, in a template string and in JSX text (three)
 *   • the notice opening without its exclamation mark, and its text cut
 *   • the scanner ignoring JSX text, and ignoring template strings
 * The first eleven edits survived the whole suite without this file.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { sourceFiles } from "../test/styleConflicts";
import { drawnCharacters, fontCodePoints, fontFaces, importsOf } from "../test/symbolFont";

const SRC = join(dirname(fileURLToPath(import.meta.url)), "..");
const FONTSOURCE = join(SRC, "../node_modules/@fontsource-variable");

const symbolFaces = fontFaces(join(SRC, "symbols.css"));
const textFaces = ["inter", "jetbrains-mono"].flatMap(name =>
  fontFaces(join(FONTSOURCE, name, "wght.css")));
const families = [...new Set(textFaces.map(face => face.family))];

/* SettingText removes these before drawing: they mark a setting's name. */
const MARKERS = "⟦⟧";

const chars = (code) => drawnCharacters(code).map(found => found.char).join("");

describe("the reader of what the UI draws", () => {
  it("finds a symbol in a string, a template string and JSX text", () => {
    expect(chars(`const a = "◆ DRY RUN";`)).toBe("◆");
    expect(chars("const b = `✕ ${n}/${total} ●`;")).toBe("✕●");
    expect(chars(`const C = () => <b title="↻">⚠ Review</b>;`)).toBe("↻⚠");
  });

  it("finds one written as an escape or an entity, and says on which line", () => {
    expect(drawnCharacters(`const a = 1;\nconst b = "\\u25B6";`)).toEqual([{ char: "▶", line: 2 }]);
    expect(chars(`const C = () => <b>&rarr;</b>;`)).toBe("→");
  });

  it("leaves out comments and regular expressions, which are not drawn", () => {
    expect(chars(`
      // ◆
      /* ▶ */
      const C = () => <b>{/* ⚠ */}x</b>;
      const re = /●/;
    `)).toBe("");
  });
});

describe("the reader of a font's characters", () => {
  it("reads the characters of a text font, and not ones it lacks", () => {
    const latin = fontCodePoints(textFaces.find(face => face.range.has(0x41)).file);
    for (const char of "Az09×↑") expect(latin).toContain(char.codePointAt(0));
    for (const char of "◆▶→") expect(latin).not.toContain(char.codePointAt(0));
  });
});

describe("the symbol font", () => {
  it("is loaded with the text fonts", () => {
    expect(importsOf(readFileSync(join(SRC, "fonts.js"), "utf8"))).toContain("./symbols.css");
  });

  it("joins each text family, with that family's own weight range", () => {
    const weights = (faces) => Object.fromEntries(families.map(family =>
      [family, [...new Set(faces.filter(face => face.family === family).map(face => face.weight))]]));
    expect(symbolFaces).toHaveLength(families.length);
    expect(weights(symbolFaces)).toEqual(weights(textFaces));
  });

  it("lists in both families exactly the characters it has", () => {
    for (const face of symbolFaces) {
      const text = (points) => String.fromCodePoint(...[...points].sort((a, b) => a - b));
      expect(text(face.range), face.family).toBe(text(fontCodePoints(face.file)));
    }
  });

  it("carries its licence in the stylesheet, which is what the image ships", () => {
    const licence = readFileSync(join(SRC, "assets/remuxarr-symbols.LICENSE.txt"), "utf8").trim();
    const notice = readFileSync(join(SRC, "symbols.css"), "utf8").match(/^\/\*![\s\S]*?\*\//)?.[0];
    expect(notice).toContain(licence);
  });
});

describe("the frontend source", () => {
  it("draws no character that a bundled family has no glyph for", () => {
    const drawable = families.map(family => {
      const points = new Set();
      for (const face of [...textFaces, ...symbolFaces].filter(f => f.family === family)) {
        const inFont = fontCodePoints(face.file);
        for (const point of face.range) if (inFont.has(point)) points.add(point);
      }
      return points;
    });
    const missing = sourceFiles(SRC)
      .filter(file => !/(^|\/)(__tests__|test)\//.test(file))
      .flatMap(file => drawnCharacters(readFileSync(join(SRC, file), "utf8"))
        .filter(({ char }) => !MARKERS.includes(char)
          && !drawable.every(points => points.has(char.codePointAt(0))))
        .map(({ char, line }) => `${file}:${line}  ${char}`));
    expect(missing).toEqual([]);
  });
});
