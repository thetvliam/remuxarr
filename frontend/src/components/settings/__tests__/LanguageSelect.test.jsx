/**
 * LanguageSelect: one language picked from a list, for Primary Language and
 * the Review page's two language boxes, and LanguageSearch, which it shares
 * with the keep lists, as a box that holds one language.
 *
 * The search's own list, keyboard and messages are pinned in
 * LanguageKeepInput.test.jsx, where it adds to a list. These pin what
 * holding one language changes: what the closed box shows, what text typed
 * and not picked does, and that a region is refused. The choices are the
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
 *   • what was typed kept when focus leaves    → retired: see the end
 *   • what was typed kept on Escape            → drops what was typed on Escape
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
 *
 * Then what was typed being taken when focus leaves, if it can mean one
 * language only, and kept with the reason if not. It used to be dropped, and
 * the click on SET LANGUAGE that took the focus then sent English. Verified
 * by mutation, 15 applied, 15 killed. Baseline: every settings and review
 * test and App.test.jsx with the new code, the two that pinned the dropping
 * brought to the new state. Three were caught there already (*); the last was
 * thought of after these tests and has no baseline run. R and K as above:
 *
 *   • clear text not taken (*)                 → takes the language typed, R
 *   • the last option left not taken           → takes swah, takes fil
 *   • a name not matched                       → takes norwegian
 *   • "jap" taken as a code                    → keeps jap
 *   • unclear text dropped, its message left
 *     out, or the language set shown over it   → keeps ..., until Escape
 *   • several languages called not a code      → keeps ndebele, keeps jap
 *   • the text taken over an option clicked    → gives way to the option
 *   • the button never told it is clear (*)    → R
 *   • the box or the section not passing it
 *     on, or the button ignoring it            → R
 *   • a keep list taking text as well (*)      → K
 *   • a long word not breaking in the message  → keeps ..., until Escape
 *
 * Thirteen of the earlier mutants, in code this touched, were run again and
 * killed. That the click went through while the text was dropped on leaving,
 * with the button greyed until then, was seen in Chromium by mouse.
 *
 * Then Tab closing the list before focus moves, which LanguageSearch does for
 * the keep lists as well (K: "closes the list before Tab moves focus on").
 * Verified by mutation, 4 applied, 3 killed, 1 equivalent. Baseline: every
 * settings and review test and App.test.jsx with the new code, where all
 * four survived:
 *
 *   • the Tab branch removed                   → leaving by Tab, K
 *   • a box that holds one language left out   → leaving by Tab
 *   • a keep list left out                     → K
 *   • a state change without flushSync         → equivalent: jsdom's events
 *     run in act(), which draws before focus moves, and in Chromium 158 the
 *     list was gone in time as well (measured with a build of it). Kept for
 *     the order it makes explicit.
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

describe("typed and not picked", () => {
  it("takes the language typed when focus leaves", async () => {
    const { onChange, user } = setup("eng");

    await user.type(box(), "fre");
    await user.tab();

    expect(box()).toHaveValue("French");
    expect(onChange.mock.calls).toEqual([["fre"]]);
    // Taken, not only shown: the next search starts empty.
    await user.click(box());
    expect(box()).toHaveValue("");
  });

  it.each([
    // [typed, the code taken, what the box shows]
    ["FRA", "fre", "French"],            // any spelling of a code
    ["norwegian", "nor", "Norwegian"],   // a name in full, with two longer ones listed
    ["swah", "swa", "Swahili"],          // the only language left
    ["fil", "fil", "fil"],               // a code with no name, and nothing else listed
  ])("takes %s, which can mean one language only", async (typed, code, shown) => {
    const { onChange, user } = setup("eng");

    await user.type(box(), typed);
    await user.tab();

    expect(onChange.mock.calls).toEqual([[code]]);
    expect(box()).toHaveValue(shown);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    ["ndebele", '"ndebele" could be more than one language: pick one from the list'],
    // The shape of a code, with Japanese listed above it.
    ["jap", '"jap" could be more than one language: pick one from the list'],
    ["klingon", '"klingon" is not a language code (eng, fre, jpn), and a region cannot be set here'],
    ["es-419", '"es-419" is not a language code (eng, fre, jpn), and a region cannot be set here'],
  ])("keeps %s in the box and says why, until Escape", async (typed, why) => {
    const { onChange, user } = setup("eng");

    await user.type(box(), typed);
    await user.tab();

    expect(box()).toHaveValue(typed);
    expect(screen.getByRole("alert")).toHaveTextContent(why);
    // It quotes the text, so a long word has to break (measured in Chromium).
    expect(screen.getByRole("alert")).toHaveStyle({ overflowWrap: "anywhere" });

    await user.click(box());
    await user.keyboard("{Escape}");

    expect(box()).toHaveValue("English");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(onChange).not.toHaveBeenCalled();
  });

  it.each(["nd", "ndebele"])("gives way to the option clicked: %s", async (typed) => {
    /* The click takes focus from the box as well. "nd" is North Ndebele's
     * code, and was taken over the South Ndebele clicked; "ndebele" left its
     * message under the language picked. */
    const { onChange, user } = setup("eng");
    await user.type(box(), typed);

    await user.click(within(screen.getByRole("listbox")).getByText("South Ndebele"));

    expect(onChange.mock.calls).toEqual([["nbl"]]);
    expect(box()).toHaveValue("South Ndebele");
    expect(screen.queryByRole("alert")).toBeNull();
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

describe("leaving by Tab", () => {
  it("closes the list before focus moves, and goes on to what comes next", async () => {
    /* With a list long enough to scroll open, Chromium's Tab left focus on
     * nothing (LanguageSearch's onKey has the measurements). jsdom's Tab
     * never goes to the list, so what is pinned is the list being gone by
     * the time the box loses focus: it was still there. */
    const { onChange, user } = setup("ger");
    await user.click(box());
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    let listOnLeaving = "not left";
    box().addEventListener("blur", () => { listOnLeaving = screen.queryByRole("listbox"); });

    await user.tab();

    expect(listOnLeaving).toBeNull();
    expect(screen.getByRole("button", { name: "elsewhere" })).toHaveFocus();
    expect(box()).toHaveValue("German");
    expect(onChange.mock.calls.filter(([code]) => code !== "ger")).toEqual([]);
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
