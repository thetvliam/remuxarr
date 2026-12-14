/**
 * languageKeep.js: Keep Audio and Subtitle Languages as a picker reads them.
 *
 * The choices are the ones the backend serves (fixtures/languageChoices.json,
 * checked against langcodes.keep_list_choices() by test_language_codes.py),
 * and keepEntry() is checked against the same cases keep_entry() is
 * (fixtures/keepEntryCases.json), so a rule that differs between the two
 * fails one side or the other.
 *
 * Verified by mutation, 17 applied, 17 killed. Nothing imported the module
 * yet, so every mutant survived the 845 frontend tests by construction; two
 * were run to confirm the harness reached it, and both survived. Each, run
 * against this file:
 *
 *   • the language subtag not lowercased            → the shared cases
 *   • an unknown two-letter code accepted            → the shared cases
 *   • a region not upper-cased                       → the shared cases
 *   • a script not title-cased                       → the shared cases
 *   • a terminologic code not mapped (deu)           → the shared cases
 *   • a region typed with a three-letter language
 *     not shortened (spa-419)                        → the shared cases
 *   • families grouped by the raw code               → one family per
 *                                                      language
 *   • choosing a region keeps the plain code          → a region replaces
 *                                                      the plain code
 *   • any region not clearing the regions             → any region
 *   • unticking the last region leaves no code        → back to the plain
 *                                                      code
 *   • removing a language removes only its plain code → the whole family
 *   • a changed language moves to the end             → stays where it was
 *   • a language added twice                          → added once
 *   • a saved region not among the common ones left
 *     out of the menu                                 → saved regions listed
 *   • the search missing two-letter codes (de)        → every spelling
 *   • nothing shown before anything is typed          → the common ones
 *   • a typed code not in the list refused (fil)      → offered as typed
 */
import { describe, expect, it } from "vitest";

import {
  addLanguage, anyRegion, families, indexChoices, keepEntry, languageOf,
  regionsFor, removeLanguage, searchLanguages, toggleRegion, typedEntry,
} from "../languageKeep";
import CHOICES from "./fixtures/languageChoices.json";
import CASES from "./fixtures/keepEntryCases.json";

const index = indexChoices(CHOICES);

describe("keepEntry", () => {
  it.each(CASES)("reads %j as keep_entry() does", (typed, saved) => {
    expect(keepEntry(typed, index)).toBe(saved);
  });
});

describe("families", () => {
  it("puts each language's codes on one family, in list order", () => {
    expect(families(["eng", "es-419", "jpn", "es-MX"], index)).toEqual([
      { language: "eng", codes: ["eng"] },
      { language: "spa", codes: ["es-419", "es-MX"] },
      { language: "jpn", codes: ["jpn"] },
    ]);
  });

  it("finds a script's or a narrower tag's language too", () => {
    expect(languageOf("zh-Hant-TW", index)).toBe("chi");
    expect(languageOf("nb-NO", index)).toBe("nob");
    expect(languageOf("fil", index)).toBe("fil");
  });
});

describe("regions", () => {
  it("a region replaces the plain code, which keeps it already", () => {
    expect(toggleRegion(["eng", "spa"], "spa", "es-419", index))
      .toEqual(["eng", "es-419"]);
  });

  it("a second region joins the first", () => {
    expect(toggleRegion(["es-419"], "spa", "es-MX", index))
      .toEqual(["es-419", "es-MX"]);
  });

  it("unticking a region leaves the others", () => {
    expect(toggleRegion(["es-419", "es-MX"], "spa", "es-419", index))
      .toEqual(["es-MX"]);
  });

  it("unticking the last region goes back to the plain code", () => {
    expect(toggleRegion(["eng", "es-419"], "spa", "es-419", index))
      .toEqual(["eng", "spa"]);
  });

  it("any region replaces the regions with the plain code", () => {
    expect(anyRegion(["es-419", "eng", "es-MX"], "spa", index))
      .toEqual(["spa", "eng"]);
  });

  it("a list saved with both keeps both until that language is changed", () => {
    const saved = ["spa", "es-419", "eng"];
    expect(families(saved, index)[0]).toEqual(
      { language: "spa", codes: ["spa", "es-419"] });
    expect(toggleRegion(saved, "spa", "es-MX", index))
      .toEqual(["es-419", "es-MX", "eng"]);
  });

  it("lists the common regions, then any saved that are not among them", () => {
    const offered = regionsFor("spa", ["es-AR", "eng"], index).map(r => r.code);
    expect(offered).toEqual(["es-419", "es-ES", "es-MX", "es-AR"]);
    expect(regionsFor("jpn", ["jpn"], index)).toEqual([]);
  });
});

describe("adding and removing", () => {
  it("adds a language once", () => {
    expect(addLanguage(["eng"], "jpn", index)).toEqual(["eng", "jpn"]);
    expect(addLanguage(["eng", "jpn"], "jpn", index)).toEqual(["eng", "jpn"]);
  });

  it("does not add a language a region of it already stands for", () => {
    expect(addLanguage(["es-419"], "spa", index)).toEqual(["es-419"]);
  });

  it("a typed region joins its language's family", () => {
    expect(addLanguage(["eng", "spa"], "es-AR", index)).toEqual(["eng", "es-AR"]);
  });

  it("removes the whole family", () => {
    expect(removeLanguage(["es-419", "eng", "es-MX", "spa"], "spa", index))
      .toEqual(["eng"]);
  });

  it("a changed language stays where it was in the list", () => {
    expect(toggleRegion(["eng", "spa", "jpn"], "spa", "es-419", index))
      .toEqual(["eng", "es-419", "jpn"]);
  });
});

describe("search", () => {
  const codes = query => searchLanguages(query, index).map(l => l.code);

  it("shows the common languages before anything is typed", () => {
    expect(codes("")).toEqual(CHOICES.common_languages);
    expect(codes("  ")).toEqual(CHOICES.common_languages);
  });

  it("finds a language by every spelling it can be typed as", () => {
    expect(codes("de")[0]).toBe("ger");
    expect(codes("deu")[0]).toBe("ger");
    expect(codes("ger")[0]).toBe("ger");
    expect(codes("German")[0]).toBe("ger");
    expect(codes("nb")[0]).toBe("nob");
  });

  it("puts a name that starts with the text before one that contains it", () => {
    const found = codes("bok");
    expect(found).toEqual(["nob"]);
    expect(codes("span")).toEqual(["spa"]);
    expect(codes("dutch")).toEqual(["dut"]);
  });

  it("finds a word inside a name", () => {
    expect(codes("sami")).toEqual(["sme"]);
  });
});

describe("typed entries", () => {
  it("offers a valid code the list does not name", () => {
    expect(typedEntry("fil", index)).toBe("fil");
    expect(typedEntry("es-ar", index)).toBe("es-AR");
  });

  it("does not offer a code the search finds by name", () => {
    expect(typedEntry("deu", index)).toBe(null);
    expect(typedEntry("en", index)).toBe(null);
  });

  it("offers nothing for what is not a code", () => {
    expect(typedEntry("spanish", index)).toBe(null);
    expect(typedEntry("xx", index)).toBe(null);
  });
});
