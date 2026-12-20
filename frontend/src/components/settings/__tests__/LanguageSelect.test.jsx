/**
 * LanguageSelect: one language picked from a list, for Primary Language and
 * the Review page's two language boxes, and LanguageSearch, which it shares
 * with the keep lists, as a box that holds one language.
 *
 * The search's own list, keyboard and messages are pinned in
 * LanguageKeepInput.test.jsx, where it adds to a list. These pin what
 * holding one language changes: what the closed box shows, that nothing but
 * a pick changes it, and that a region is refused. The choices are the
 * backend's own (fixtures/languageChoices.json), without the regions, as
 * langcodes.language_choices() gives them.
 *
 * Verified by mutation, 28 applied, 28 killed, with the tests of the Review
 * page (the language to set, the languages to set) and two in
 * LanguageKeepInput.test.jsx. Nothing rendered a box that holds one language
 * before, so those mutants survive the older tests by construction: the
 * first five were run against them, and the thirteen from the Settings page
 * on against every settings and review test, with the tests this change
 * moved brought to the new state. One was killed there already, an unknown
 * code not offered, by LanguageKeepInput.test.jsx. The rest, each killed by
 * the test named beside it (R: LanguageReviewSection.test.jsx's "the
 * language to set"; P: ReviewPage.test.jsx's "the languages to set"; K:
 * LanguageKeepInput.test.jsx):
 *
 *   • a pick not passed on                     → takes the language typed
 *   • a region offered, or the keep lists'
 *     message given for one                    → refuses a region
 *   • what was typed kept when focus leaves    → drops what was typed
 *   • the same on Escape                       → drops what was typed on Escape
 *   • the list not brought into view           → brings the whole list
 *   • the name not selected after a pick       → starts a new search
 *   • the language set not listed first        → lists the language set first
 *   • the language set listed twice            → lists a common language once
 *   • the closed box showing the code alone    → shows the name, R, P
 *   • a code with no name shown twice          → shows a code ... once
 *   • a pick leaving the list open             → takes the language typed
 *   • a click keeping focus                    → gives focus up
 *   • Enter, or a click, not opening it again  → opens again
 *   • ArrowDown skipping the language set      → only opens on ArrowDown
 *   • text with choices still a text box, or
 *     given no choices                         → on the Settings page
 *   • English sent whatever is picked, or the
 *     pick not kept                            → R
 *   • the section, or the page for either
 *     list, not passing the languages on       → P
 *   • a failed load not logged, or taken as a
 *     list                                     → P
 *   • a keep list's search emptied when focus
 *     leaves, or closed by a pick              → K
 *
 * Typed text kept on Escape, ArrowDown and the last two survived first: the
 * Escape test looked only at the closed box, which shows the name either
 * way, and nothing pinned the others. The list coming into view is pinned as
 * a call here; that it is needed was seen in Chromium, where the Review
 * page's list opened below the window's edge.
 */
import { useState } from "react";

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LanguageSelect } from "../LanguageSelect";
import { SettingsPage } from "../SettingsPage";
import { ThemeProvider } from "../../../theme";
import KEEP_CHOICES from "./fixtures/languageChoices.json";

const { regions: _regions, ...CHOICES } = KEEP_CHOICES;
const LABEL = "Primary Language";

function setup(initial, choices = CHOICES) {
  const onChange = vi.fn();
  function Harness() {
    const [value, setValue] = useState(initial);
    return (
      <ThemeProvider>
      <LanguageSelect
      label={LABEL}
      value={value}
      onChange={(next) => { onChange(next); setValue(next); }}
      choices={choices}
      />
      <button type="button">elsewhere</button>
      </ThemeProvider>
    );
  }
  render(<Harness />);
  return { onChange, user: userEvent.setup() };
}

const box = () => screen.getByRole("combobox", { name: LABEL });
const options = () => within(screen.getByRole("listbox")).getAllByRole("option")
  .map(o => o.textContent);

describe("the closed box", () => {
  it("shows the language's name and its code", () => {
    setup("ger");

    expect(box()).toHaveValue("German");
    expect(screen.getByText("ger")).toBeInTheDocument();
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("shows a code the list does not know as it is, once", () => {
    /* What an older version saved as typed shows too, so it can be seen and
     * put right. */
    setup("english");

    expect(box()).toHaveValue("english");
    expect(screen.queryByText("english")).toBeNull();
  });

  it("asks for one when none is set", () => {
    setup("");

    expect(box()).toHaveValue("");
    expect(box()).toHaveAttribute("placeholder", "Choose a language…");
  });
});

describe("picking", () => {
  it("takes the language typed, by name or code, and closes", async () => {
    const { onChange, user } = setup("eng");

    await user.type(box(), "fren{Enter}");

    expect(onChange).toHaveBeenLastCalledWith("fre");
    expect(box()).toHaveValue("French");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("starts a new search when typing goes on after a pick", async () => {
    /* Focus is still in the box, which holds the name as text: typed after
     * it, "jpn" made "Frenchjpn". */
    const { onChange, user } = setup("eng");
    await user.type(box(), "fre{Enter}");

    await user.keyboard("jpn{Enter}");

    expect(onChange).toHaveBeenLastCalledWith("jpn");
    expect(box()).toHaveValue("Japanese");
  });

  it("takes the option clicked, and gives focus up", async () => {
    const { onChange, user } = setup("eng");
    await user.click(box());

    await user.click(within(screen.getByRole("listbox")).getByText("Italian"));

    expect(onChange).toHaveBeenLastCalledWith("ita");
    expect(box()).toHaveValue("Italian");
    expect(box()).not.toHaveFocus();
  });

  it("lists the language set first, so Enter on an untouched list keeps it", async () => {
    /* Dutch is not among the common languages the list opens with, and the
     * first of those is English. */
    const { onChange, user } = setup("dut");

    await user.tab();
    expect(options()[0]).toBe("Dutchselecteddut");
    expect(options()[1]).toBe("Englisheng");
    await user.keyboard("{Enter}");

    expect(onChange.mock.calls.filter(([code]) => code !== "dut")).toEqual([]);
    expect(box()).toHaveValue("Dutch");
  });

  it("lists a common language that is set once", async () => {
    const { user } = setup("ger");

    await user.click(box());

    expect(options().filter(o => o.startsWith("German"))).toEqual(["Germanselectedger"]);
  });

  it("opens again on Enter, or on a click in the box it still has focus in", async () => {
    const { user } = setup("eng");
    await user.type(box(), "fre{Enter}");

    await user.keyboard("{Enter}");
    expect(screen.getByRole("listbox")).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).toBeNull();
    await user.click(box());
    expect(screen.getByRole("listbox")).toBeInTheDocument();
  });

  it("only opens on ArrowDown, so that and Enter keep the language set", async () => {
    const { onChange, user } = setup("eng");
    await user.type(box(), "fre{Enter}");

    await user.keyboard("{ArrowDown}");
    expect(options()[0]).toBe("Frenchselectedfre");
    await user.keyboard("{Enter}");

    expect(onChange).toHaveBeenLastCalledWith("fre");
  });

  it("brings the whole list into view as it opens", async () => {
    const seen = [];
    Element.prototype.scrollIntoView = function scrollIntoView() { seen.push(this.getAttribute("role")); };
    try {
      const { user } = setup("eng");

      await user.click(box());

      expect(seen).toContain("listbox");
    } finally {
      delete Element.prototype.scrollIntoView;
    }
  });
});

describe("nothing but a pick changes it", () => {
  it("drops what was typed when focus leaves", async () => {
    const { onChange, user } = setup("eng");

    await user.type(box(), "fre");
    await user.tab();

    expect(box()).toHaveValue("English");
    expect(onChange).not.toHaveBeenCalled();
    // Dropped, not only hidden: the next search starts empty.
    await user.click(box());
    expect(box()).toHaveValue("");
  });

  it("drops what was typed on Escape", async () => {
    const { onChange, user } = setup("eng");

    await user.type(box(), "fre{Escape}");

    expect(box()).toHaveValue("English");
    expect(onChange).not.toHaveBeenCalled();
    await user.click(box());
    expect(box()).toHaveValue("");
  });

  it("refuses a region, saying so", async () => {
    const { onChange, user } = setup("eng");

    await user.type(box(), "es-419{Enter}");

    expect(screen.getByRole("alert")).toHaveTextContent(
      '"es-419" is not a language code (eng, fre, jpn), and a region cannot be set here');
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("a code the list has no name for", () => {
  it("is offered as typed", async () => {
    const { onChange, user } = setup("eng");

    await user.type(box(), "fil");
    expect(options()).toEqual(["filas typed"]);
    await user.keyboard("{Enter}");

    expect(onChange).toHaveBeenLastCalledWith("fil");
    expect(box()).toHaveValue("fil");
  });

  it("is any three-letter code when the list could not be loaded", async () => {
    const { onChange, user } = setup("eng", null);
    expect(box()).toHaveValue("eng");

    await user.type(box(), "fre{Enter}");

    expect(onChange).toHaveBeenLastCalledWith("fre");
  });
});

describe("on the Settings page", () => {
  afterEach(() => localStorage.removeItem("remuxarr.settingsCategory"));

  it("is the control for text whose schema entry has choices, and saves its code", async () => {
    const schema = [
      { key: "undefined_language_value", label: LABEL, type: "string",
        group: "Metadata", choices: CHOICES },
      { key: "some_text", label: "Some Text", type: "string", group: "Metadata" },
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
        return { ok: true, json: async () => ({ undefined_language_value: "eng", some_text: "x" }) };
      }
      return { ok: true, json: async () => ({ value: null, count: 0 }) };
    }));
    localStorage.setItem("remuxarr.settingsCategory", "processing");
    render(<ThemeProvider><SettingsPage api="" toast={() => {}} /></ThemeProvider>);
    const user = userEvent.setup();

    await user.type(await screen.findByRole("combobox", { name: LABEL }), "german{Enter}");
    // Text with no choices keeps the typed box.
    expect(screen.getByRole("textbox", { name: "Some Text" })).toHaveValue("x");
    await user.click(screen.getByRole("button", { name: /save/i }));

    await waitFor(() => expect(puts).toEqual([{ undefined_language_value: "ger" }]));
  });
});
