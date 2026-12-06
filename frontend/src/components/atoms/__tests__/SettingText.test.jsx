/**
 * SettingText — a setting's name, marked in the server's text, shown as a
 * chip so that it reads as a setting rather than as part of the sentence.
 *
 * The marked form is the label between ⟦ and ⟧ (SettingText.jsx says why
 * those). These pin how text is split and how a name is drawn; each place
 * that shows server text through it has a test of its own beside the rest
 * of that component's tests.
 *
 * Verified by mutation. Fourteen mutants were run first against the whole
 * unchanged 817-test suite, with the component in place and no test of it
 * written, and all fourteen survived. Seven are pinned here: a bracket with
 * no partner at the end of the text taken as a name; two names in one text
 * read as one, from the first bracket to the last; an empty pair taken as a
 * name; a name shown without its chip; no text shown as "null"; the chip
 * allowed to break across lines; and its text drawn in amber. The other
 * seven are the places that show server text each showing it as it is,
 * recorded with those components' tests. All fourteen are killed, each by
 * the test written for it; the chip removed and the chip allowed to break
 * are killed by every place's test as well. A fifteenth, the text after the
 * last name dropped, was already killed by ExcludedFilesSection's tests and
 * is not claimed.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SettingText, splitSettingRefs } from "../SettingText";
import { themes, DEFAULT_THEME_ID } from "../../../theme";

const { palette } = themes[DEFAULT_THEME_ID];

/** What jsdom reads back for `value` set on `prop`, so colours compare
 *  whichever notation the theme writes them in. */
const css = (prop, value) => {
  const el = document.createElement("div");
  el.style[prop] = value;
  return el.style[prop];
};

const plain = (text) => ({ text, setting: false });
const setting = (text) => ({ text, setting: true });

describe("splitSettingRefs", () => {
  it("leaves text with no marked name as one plain piece", () => {
    expect(splitSettingRefs("File already meets all configured criteria."))
      .toEqual([plain("File already meets all configured criteria.")]);
  });

  it("takes a marked name out of its sentence and keeps the text either side", () => {
    expect(splitSettingRefs("Turn on ⟦Prefer MP4 Container⟧ to convert it."))
      .toEqual([plain("Turn on "), setting("Prefer MP4 Container"), plain(" to convert it.")]);
  });

  it("keeps two marked names apart", () => {
    expect(splitSettingRefs(
      "Turn on ⟦Prefer MP4 Container⟧ and ⟦Convert Dolby Vision Files to MP4⟧ to convert it.",
    )).toEqual([
      plain("Turn on "), setting("Prefer MP4 Container"), plain(" and "),
      setting("Convert Dolby Vision Files to MP4"), plain(" to convert it."),
    ]);
  });

  it("leaves a bracket with no partner, and an empty pair, as they are", () => {
    for (const text of ["Turn on ⟦Prefer MP4 Container",
                        "Turn on Prefer MP4 Container⟧ to convert it.",
                        "Turn on ⟦⟧ to convert it."]) {
      expect(splitSettingRefs(text)).toEqual([plain(text)]);
    }
  });
});

describe("SettingText", () => {
  it("shows a marked name, without its brackets, as a chip in the text colour that does not break", () => {
    const { container } = render(
      <div><SettingText text="Turn on ⟦Prefer MP4 Container⟧ to convert it." /></div>,
    );

    const chip = screen.getByText("Prefer MP4 Container");
    expect(chip.tagName).toBe("SPAN");
    expect(chip.style.color).toBe(css("color", palette.text));
    expect(chip.style.whiteSpace).toBe("nowrap");
    expect(container.textContent).toBe("Turn on Prefer MP4 Container to convert it.");
  });

  it("shows nothing for no text", () => {
    const { container } = render(<div><SettingText text={null} /><SettingText /></div>);

    expect(container.textContent).toBe("");
  });
});
