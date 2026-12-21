/**
 * LanguageKeepInput: Keep Audio and Subtitle Languages picked from a list.
 *
 * The list logic is languageKeep.js's and pinned in its own tests; these
 * pin what the control does with it: which chip a code lands on, what the
 * ▾ panel and the search change, the codes they save, and the keyboard and
 * focus behaviour of both popups. The choices are the backend's own
 * (fixtures/languageChoices.json, checked against keep_list_choices()).
 *
 * The last test mounts the Settings page, so that the schema entry's
 * choices reaching the control, and the codes reaching the PUT, are pinned
 * as well as the control itself.
 *
 * Verified by mutation, 22 applied, 22 killed. Nothing rendered the control
 * before these tests, so every mutant survived the other 914 frontend tests
 * by construction; two (the wiring and the × removing only the plain code)
 * were run against them to confirm the harness reached it, and both
 * survived. The wiring was then run against the whole suite and the rest
 * against this file, each killed by the test named beside it:
 *
 *   • a list with choices still given TagInput      → on the Settings page
 *   • × setting any region, not removing the language → removes a language
 *   • a region's checkbox adding it beside the plain
 *     code                                          → unticking a region
 *   • any region changing nothing                   → any region goes back
 *   • Escape leaving focus in the panel             → closes on Escape
 *   • a click elsewhere not closing the panel       → closes on a click
 *   • the open panel's own ▾ not excepted from that → toggles closed
 *   • another language's region accepted (pt-BR)    → refuses a region of
 *                                                     another language
 *   • a saved region the list does not offer left
 *     out of the panel                              → lists, ticked
 *   • no aria-activedescendant                      → the arrow keys
 *   • ArrowDown not moving                          → the arrow keys
 *   • Enter picking the first option, not the active → the arrow keys
 *   • no option for a typed code                    → offered as typed
 *   • Enter on what is not a code saying nothing    → refuses what is not
 *                                                     a code
 *   • Escape not closing the list                   → closes the list on
 *                                                     Escape
 *   • the list left open when focus leaves          → closes the list when
 *                                                     focus leaves
 *   • focus reaching the search not closing the
 *     panel                                         → when the keyboard
 *                                                     brings focus to it
 *   • a pick that changes nothing still reported    → not added again
 *   • Saved as giving the languages, not the codes  → one chip per language
 *   • a name allowed to break                       → layout
 *   • a code allowed to break at its hyphen         → layout
 *   • the × not kept with the codes                 → layout
 *
 * The region's checkbox survived first: adding a region and toggling it on
 * do the same, so only unticking one tells them apart, and no test did.
 * The focus test reached the search with a click at first, which closes
 * the panel anyway; it uses the keyboard now. The last three are style
 * rules jsdom cannot lay out; each was measured in Chrome (see layout).
 * The stacking rule, LAYER.popover, has no test here: measured in Chrome,
 * the desktop save bar covered the open panel without it, in two themes.
 *
 * The search became LanguageSearch.jsx, shared with LanguageSelect. The nine
 * mutants above that are in it, or in what it is given, were aimed at the
 * new place and run again with a tenth, the languages already there not
 * marked: 10 applied, 10 killed, each by the test named for it (the tenth by
 * "lists the common languages"). Two more tests came then, recorded in
 * LanguageSelect.test.jsx: staying open after a pick, and keeping what was
 * typed.
 */
import { useState } from "react";

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LanguageKeepInput } from "../LanguageKeepInput";
import { SettingsPage } from "../SettingsPage";
import { ThemeProvider } from "../../../theme";
import CHOICES from "./fixtures/languageChoices.json";

const LABEL = "Keep Audio Languages";

function setup(initial) {
  const onChange = vi.fn();
  function Harness() {
    const [values, setValues] = useState(initial);
    return (
      <ThemeProvider>
      <button type="button">elsewhere</button>
      <LanguageKeepInput
      label={LABEL}
      values={values}
      onChange={(next) => { onChange(next); setValues(next); }}
      choices={CHOICES}
      />
      </ThemeProvider>
    );
  }
  render(<Harness />);
  return { onChange, user: userEvent.setup() };
}

const regions = (name) => screen.getByRole("button", { name: new RegExp(`^Regions for ${name}:`) });
const panel = (name) => screen.getByRole("group", { name: `${name}: what to keep` });
const box = () => screen.getByRole("combobox", { name: `Add a language to ${LABEL}` });
const option = (text) => within(screen.getByRole("listbox")).getByText(text).closest('[role="option"]');

describe("chips", () => {
  it("shows one chip per language, with the codes it saves", () => {
    setup(["eng", "es-419", "jpn", "es-MX"]);

    expect(regions("English")).toHaveAccessibleName("Regions for English: eng");
    expect(regions("Spanish")).toHaveAccessibleName("Regions for Spanish: es-419, es-MX");
    expect(regions("Japanese")).toHaveAccessibleName("Regions for Japanese: jpn");
    expect(screen.getByText(/^Saved as/)).toHaveTextContent("Saved as eng, es-419, jpn, es-MX");
  });

  it("names a code the list does not know by the code", () => {
    setup(["fil"]);

    expect(regions("fil")).toHaveAccessibleName("Regions for fil: fil");
  });

  it("removes a language with every code it saves", async () => {
    const { onChange, user } = setup(["es-419", "eng", "es-MX"]);

    await user.click(screen.getByRole("button", { name: "Remove Spanish" }));

    expect(onChange).toHaveBeenLastCalledWith(["eng"]);
  });
});

describe("the ▾ panel", () => {
  it("opens under the chip with any region and the language's regions", async () => {
    const { user } = setup(["eng", "spa"]);

    await user.click(regions("Spanish"));

    expect(regions("Spanish")).toHaveAttribute("aria-expanded", "true");
    const boxes = within(panel("Spanish")).getAllByRole("checkbox");
    expect(boxes.map(b => b.closest("label").textContent)).toEqual([
      "Any regionspa", "Latin Americaes-419", "Spaines-ES", "Mexicoes-MX",
    ]);
    expect(boxes.map(b => b.checked)).toEqual([true, false, false, false]);
  });

  it("a region replaces the plain code", async () => {
    const { onChange, user } = setup(["eng", "spa"]);

    await user.click(regions("Spanish"));
    await user.click(within(panel("Spanish")).getByRole("checkbox", { name: /^Latin America/ }));

    expect(onChange).toHaveBeenLastCalledWith(["eng", "es-419"]);
    expect(regions("Spanish")).toHaveAccessibleName("Regions for Spanish: es-419");
  });

  it("unticking a region takes it out, and the last gives back the plain code", async () => {
    const { onChange, user } = setup(["es-419", "es-MX"]);

    await user.click(regions("Spanish"));
    await user.click(within(panel("Spanish")).getByRole("checkbox", { name: /^Latin America/ }));
    expect(onChange).toHaveBeenLastCalledWith(["es-MX"]);

    await user.click(within(panel("Spanish")).getByRole("checkbox", { name: /^Mexico/ }));
    expect(onChange).toHaveBeenLastCalledWith(["spa"]);
  });

  it("any region goes back to the plain code", async () => {
    const { onChange, user } = setup(["es-419", "es-MX"]);

    await user.click(regions("Spanish"));
    await user.click(within(panel("Spanish")).getByRole("checkbox", { name: /^Any region/ }));

    expect(onChange).toHaveBeenLastCalledWith(["spa"]);
  });

  it("lists, ticked, a saved region the list does not offer", async () => {
    const { user } = setup(["es-AR"]);

    await user.click(regions("Spanish"));

    expect(within(panel("Spanish")).getByRole("checkbox", { name: /es-AR/ })).toBeChecked();
  });

  it("shows a list saved with both spa and es-419 as it is", async () => {
    const { user } = setup(["spa", "es-419"]);

    expect(regions("Spanish")).toHaveAccessibleName("Regions for Spanish: spa, es-419");
    await user.click(regions("Spanish"));
    const inPanel = within(panel("Spanish"));
    expect(inPanel.getByRole("checkbox", { name: /^Any region/ })).toBeChecked();
    expect(inPanel.getByRole("checkbox", { name: /^Latin America/ })).toBeChecked();
  });

  it("adds another region typed there", async () => {
    const { onChange, user } = setup(["eng", "spa"]);

    await user.click(regions("Spanish"));
    await user.type(screen.getByRole("textbox", { name: "Another region or script for Spanish" }), "ar{Enter}");

    expect(onChange).toHaveBeenLastCalledWith(["eng", "es-AR"]);
  });

  it("refuses a region of another language, saying why", async () => {
    const { onChange, user } = setup(["spa"]);

    await user.click(regions("Spanish"));
    await user.type(screen.getByRole("textbox", { name: "Another region or script for Spanish" }), "pt-BR");
    await user.click(within(panel("Spanish")).getByRole("button", { name: "Add" }));

    expect(screen.getByRole("alert")).toHaveTextContent(
      '"pt-BR" is not a region (AR, 419) or script (Latn) for Spanish');
    expect(onChange).not.toHaveBeenCalled();
  });

  it("closes on Escape and gives focus back to its ▾", async () => {
    const { user } = setup(["spa"]);

    await user.click(regions("Spanish"));
    await user.click(screen.getByRole("textbox", { name: "Another region or script for Spanish" }));
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("group")).not.toBeInTheDocument();
    expect(regions("Spanish")).toHaveFocus();
  });

  it("closes on a click anywhere else", async () => {
    const { user } = setup(["spa"]);

    await user.click(regions("Spanish"));
    await user.click(screen.getByRole("button", { name: "elsewhere" }));

    expect(screen.queryByRole("group")).not.toBeInTheDocument();
  });

  it("toggles closed from its own ▾", async () => {
    const { user } = setup(["spa"]);

    await user.click(regions("Spanish"));
    await user.click(regions("Spanish"));

    expect(screen.queryByRole("group")).not.toBeInTheDocument();
  });
});

describe("the search", () => {
  it("lists the common languages when nothing is typed", async () => {
    const { user } = setup(["eng"]);

    await user.click(box());

    const names = within(screen.getByRole("listbox")).getAllByRole("option")
      .map(o => o.firstChild.textContent);
    expect(names).toEqual(CHOICES.common_languages.map(
      code => CHOICES.languages.find(l => l.code === code).name));
    expect(option("English")).toHaveTextContent("added");
  });

  it("adds the language found, by name or code", async () => {
    const { onChange, user } = setup(["eng"]);

    await user.type(box(), "germ{Enter}");
    expect(onChange).toHaveBeenLastCalledWith(["eng", "ger"]);
    expect(box()).toHaveValue("");

    await user.type(box(), "ja{Enter}");
    expect(onChange).toHaveBeenLastCalledWith(["eng", "ger", "jpn"]);
  });

  it("moves through the list with the arrow keys", async () => {
    const { onChange, user } = setup(["eng"]);

    await user.click(box());
    await user.keyboard("{ArrowDown}{ArrowDown}{ArrowUp}");

    const spanish = option("Spanish");
    expect(spanish).toHaveAttribute("aria-selected", "true");
    expect(box()).toHaveAttribute("aria-activedescendant", spanish.id);
    await user.keyboard("{Enter}");
    expect(onChange).toHaveBeenLastCalledWith(["eng", "spa"]);
  });

  it("adds the option clicked", async () => {
    const { onChange, user } = setup([]);

    await user.click(box());
    await user.click(option("Korean"));

    expect(onChange).toHaveBeenLastCalledWith(["kor"]);
  });

  it("does not add a language already there", async () => {
    const { onChange, user } = setup(["eng"]);

    await user.type(box(), "english{Enter}");

    expect(onChange).not.toHaveBeenCalled();
  });

  it("offers a code the list does not name, as typed", async () => {
    const { onChange, user } = setup(["eng"]);

    await user.type(box(), "fil");
    expect(option("fil")).toHaveTextContent("as typed");
    await user.keyboard("{Enter}");

    expect(onChange).toHaveBeenLastCalledWith(["eng", "fil"]);
  });

  it("puts a typed region on its language's chip", async () => {
    const { onChange, user } = setup(["eng", "spa"]);

    await user.type(box(), "es-ar{Enter}");

    expect(onChange).toHaveBeenLastCalledWith(["eng", "es-AR"]);
  });

  it("refuses what is not a code with the message a save would give", async () => {
    const { onChange, user } = setup(["eng"]);

    await user.type(box(), "zzzz");
    expect(screen.getByText('No language matches "zzzz"')).toBeInTheDocument();
    await user.keyboard("{Enter}");

    expect(screen.getByRole("alert")).toHaveTextContent(
      '"zzzz" is not a language code (eng, fre, jpn) or one with a region or script (es-419, pt-BR, zh-Hans)');
    expect(onChange).not.toHaveBeenCalled();
  });

  it("closes the list on Escape, and clears what was typed on a second", async () => {
    const { user } = setup(["eng"]);

    await user.type(box(), "ger");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(box()).toHaveAttribute("aria-expanded", "false");
    expect(box()).toHaveValue("ger");

    await user.keyboard("{Escape}");
    expect(box()).toHaveValue("");
  });

  it("closes an open ▾ panel when the keyboard brings focus to it", async () => {
    const { user } = setup(["spa"]);

    await user.click(regions("Spanish"));
    await user.click(screen.getByRole("textbox", { name: "Another region or script for Spanish" }));
    await user.tab();   // Add
    await user.tab();   // the search

    expect(box()).toHaveFocus();
    expect(screen.queryByRole("group")).not.toBeInTheDocument();
  });

  it("stays open and empty after a pick, for the next one", async () => {
    /* A box that holds one language closes instead (LanguageSelect). */
    const { onChange, user } = setup([]);

    await user.type(box(), "fre{Enter}");

    expect(box()).toHaveValue("");
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    await user.keyboard("ger{Enter}");
    expect(onChange).toHaveBeenLastCalledWith(["fre", "ger"]);
  });

  it("keeps what was typed when focus leaves it", async () => {
    /* Nothing is set by it, and it is still on show. A box that holds one
     * language drops it, as it goes back to showing that language. */
    const { onChange, user } = setup([]);

    await user.type(box(), "fre");
    await user.tab();

    expect(box()).toHaveValue("fre");
    expect(onChange).not.toHaveBeenCalled();
  });

  it("closes the list when focus leaves it", async () => {
    const { user } = setup(["eng"]);

    await user.click(box());
    await user.click(screen.getByRole("button", { name: "elsewhere" }));

    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("closes the list before Tab moves focus on", async () => {
    /* As a box that holds one language does: see LanguageSelect.test.jsx,
     * "leaving by Tab". */
    const { onChange, user } = setup(["eng"]);
    await user.click(box());
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    let listOnLeaving = "not left";
    box().addEventListener("blur", () => { listOnLeaving = screen.queryByRole("listbox"); });

    await user.tab();

    expect(listOnLeaving).toBeNull();
    expect(box()).not.toHaveFocus();
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("layout", () => {
  /* jsdom lays nothing out, so these pin the rules; each was measured in
   * Chrome against the build without it. Without the first, "Chinese"
   * broke into "Chin" over "ese" beside four codes; without the second, a
   * code broke at its hyphen ("zh-" over "Hant-TW") on the chip and in the
   * Saved as line; without the third, the × sat on a line of its own. */
  it("keeps a name and each code whole, and the × with the codes", () => {
    setup(["eng", "zh-Hans", "zh-Hant-TW"]);

    const toggle = regions("Chinese");
    const name = screen.getByText("Chinese");
    const whole = (el) => [...el.querySelectorAll("span")]
      .filter(s => s.style.whiteSpace === "nowrap").map(s => s.textContent);
    expect(name).toHaveStyle({ whiteSpace: "nowrap" });
    expect(whole(toggle)).toEqual(["zh-Hans,", "zh-Hant-TW ▾"]);
    expect(whole(screen.getByText(/^Saved as/))).toEqual(["eng,", "zh-Hans,", "zh-Hant-TW"]);
    const group = toggle.parentElement;
    expect(group).not.toBe(name.parentElement);
    expect(group).toContainElement(screen.getByRole("button", { name: "Remove Chinese" }));
  });
});

describe("on the Settings page", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is the control for a list whose schema entry has choices, and saves its codes", async () => {
    const schema = [
      { key: "keep_audio_languages", label: LABEL, type: "string_list",
        group: "Audio", choices: CHOICES },
      { key: "scan_paths", label: "Scan paths", type: "string_list", group: "Library" },
    ];
    const puts = [];
    vi.stubGlobal("fetch", vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (opts.method === "PUT") {
        puts.push(JSON.parse(opts.body));
        return { ok: true, json: async () => ({}) };
      }
      if (u.includes("/api/settings/schema")) return { ok: true, json: async () => schema };
      if (u.match(/\/api\/settings\/?$/)) {
        return { ok: true, json: async () => ({ keep_audio_languages: ["eng"], scan_paths: ["/tv"] }) };
      }
      return { ok: true, json: async () => ({ value: null, count: 0 }) };
    }));
    localStorage.setItem("remuxarr.settingsCategory", "processing");
    render(<ThemeProvider><SettingsPage api="" toast={() => {}} /></ThemeProvider>);
    const user = userEvent.setup();

    await user.type(await screen.findByRole("combobox", { name: `Add a language to ${LABEL}` }), "jpn{Enter}");
    // The list with no choices keeps the typed box.
    expect(screen.getByLabelText("Add to Scan paths")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /save/i }));

    await waitFor(() => expect(puts).toEqual([{ keep_audio_languages: ["eng", "jpn"] }]));
  });
});
