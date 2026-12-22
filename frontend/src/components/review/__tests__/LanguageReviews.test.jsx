/**
 * LanguageReviews — the two language lists' one Apply.
 *
 * Set Language used to send its answer as it was pressed, one language at a
 * time, and the first queued the file's job. The answers wait now, and Apply
 * sends both lists' in one request. What can go wrong is what goes with it:
 * an answer left out, sent twice, dropped on the way, or reported as done
 * when it was not.
 *
 * What a list marks, and how a row shows it, is LanguageReviewSection's and
 * tested there. The route is tests/test_language_answers_together.py's.
 *
 * Verified by mutation, 24 applied, 24 killed. These survived first the tests
 * brought up to the new behaviour:
 *
 *   • an answer lost on a search, on a filter, or on a refresh (three)
 *   • the audio answers kept after Apply, or both lists' lost when it fails
 *     (two)
 *   • either list left out of the request (two), or the two swapped
 *   • the bar counting the subtitle list alone
 *   • Discard leaving either list (two)
 *   • an answer given, or changed, while the request runs lost (two)
 *   • Apply, or Discard, usable while it runs (two)
 *   • ReviewPage, or App, not passing onReviewResolved down (two; App.test.jsx)
 *
 * and these were killed already by the messages' tests: the subtitle answers
 * kept after Apply, the bar counting the audio list alone or no
 * confirmations, onReviewResolved not called, the lists not given the key
 * they watch, and nothing said of a confirmation in dry run or of an answer
 * no longer needed.
 *
 * The messages' own mutants, from when each list had them, aimed at the new
 * code: 6 applied, 6 killed. Success, a removed subtitle, a file being
 * processed or one not updated left unsaid, a dry run reported as a real one,
 * and its tone.
 */
import { useState } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageReviews } from "../LanguageReviews";
import { ThemeProvider } from "../../../theme";
import CHOICES from "../../settings/__tests__/fixtures/languageChoices.json";

const API = "http://backend";

const row = (kind, id, fileId, name) => ({
  id, file_id: fileId, filename: `${name}.mkv`, path: `/m/${name}.mkv`,
  stream_index: id, detected_language: "und",
  flagged_at: `${kind}${id}`, file_added_at: `f${fileId}`,
});
/* The two tables count their ids apart, so the lists share them. */
const LISTS = {
  audio:    [row("a", 1, 7, "Show"), row("a", 2, 8, "Other")],
  subtitle: [row("s", 1, 7, "Show"), row("s", 2, 7, "Show"), row("s", 3, 9, "Third")],
};

let calls;
/** Toast calls made during a test, as [message, tone] pairs. */
let toasts;
let resolved;

/** `answer` is the reply to Apply, or a function giving the response. */
const setup = (answer = { applied: 1, errors: [] }) => {
  calls = [];
  toasts = [];
  resolved = 0;
  global.fetch = vi.fn(async (url, options = {}) => {
    const u = new URL(String(url));
    calls.push({ path: u.pathname, search: u.search, method: options.method || "GET",
                 body: options.body && JSON.parse(options.body) });
    if (options.method === "POST") {
      return typeof answer === "function" ? answer() : { ok: true, json: async () => answer };
    }
    const all = LISTS[u.pathname.includes("audio") ? "audio" : "subtitle"];
    const wanted = u.searchParams.get("search");
    const items = structuredClone(all.filter(i => !wanted || i.filename.includes(wanted)));
    return { ok: true, json: async () => ({ total: items.length, items,
      languages: [{ language: "und", count: items.length }] }) };
  });
  /* As the app does: resolving bumps the key both lists watch. */
  const Page = () => {
    const [key, setKey] = useState(0);
    return (
      <>
      <button onClick={() => setKey(k => k + 1)}>a job finished</button>
      <LanguageReviews api={API} toast={(message, tone) => toasts.push([message, tone])}
                       reviewRefreshKey={key} languageChoices={CHOICES}
                       onReviewResolved={() => { resolved += 1; setKey(k => k + 1); }} />
      </>
    );
  };
  render(<ThemeProvider><Page /></ThemeProvider>);
  return userEvent.setup();
};

/** One of the two lists: the smallest element with its heading and buttons. */
const list = (kind) => {
  let el = screen.getByText(`${kind.toUpperCase()} LANGUAGE REVIEW`);
  while (!within(el).queryByRole("button", { name: /^SET LANGUAGE/ })) el = el.parentElement;
  return within(el);
};
/** A list's track checkboxes, without SELECT ALL ahead of them. */
const boxes = async (kind) => {
  await waitFor(() => expect(list(kind).getAllByRole("checkbox").length).toBeGreaterThan(1));
  return list(kind).getAllByRole("checkbox").slice(1);
};
const setLanguage = async (user, kind, indexes, typed) => {
  for (const i of indexes) await user.click((await boxes(kind))[i]);
  if (typed) {
    await user.type(list(kind).getByRole("combobox", { name: /^Set / }), `${typed}{Enter}`);
  }
  await user.click(list(kind).getByRole("button", { name: /^SET LANGUAGE/ }));
};
const confirmCorrect = async (user, kind, indexes) => {
  for (const i of indexes) await user.click((await boxes(kind))[i]);
  await user.click(list(kind).getByRole("button", { name: /^CONFIRM CORRECT/ }));
};
const applyButton = () => screen.queryByRole("button", { name: /^Apply/ });
const sent = () => calls.filter(c => c.method === "POST");
const listFetches = () => calls.filter(c => c.method === "GET").length;

beforeEach(() => {
  vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
});

describe("what Apply says it did", () => {
  /* These came from LanguageReviewSection.test.jsx with the messages, which
   * each list gave for its own request. */
  const applyOne = async (reply) => {
    const user = setup(reply);
    await setLanguage(user, "subtitle", [0]);
    await user.click(applyButton());
    await waitFor(() => expect(applyButton()).toBeNull());
  };
  const confirmOne = async (reply) => {
    const user = setup(reply);
    await confirmCorrect(user, "subtitle", [0]);
    await user.click(applyButton());
    await waitFor(() => expect(applyButton()).toBeNull());
  };

  it("says nothing changed when the backend reports a dry run", async () => {
    /* The questions stay listed in this mode, so a success beside a row that
     * has not moved reads as a failure, and it is not one: the choice is
     * recorded and lands as soon as the mode is off. The theme has a tone of
     * its own for this. The setting is marked, so the toast draws it as a
     * chip (SettingText). */
    await applyOne({ applied: 1, errors: [], dry_run: true, confirmed: 0 });
    expect(toasts).toEqual([[
      "Dry run — no files changed. Languages saved for 1 file, applied once ⟦Dry Run Mode⟧ is off",
      "preview"]]);
  });

  it("says nothing was confirmed when the backend reports a dry run", async () => {
    /* Confirming cannot be undone on its own, so the mode that ships ON
     * keeps nothing of it. */
    await confirmOne({ applied: 0, errors: [], dry_run: true, confirmed: 0 });
    expect(toasts).toEqual([[
      "Dry run — nothing was confirmed, so those files are still flagged", "preview"]]);
  });

  it("reports a real apply as a success", async () => {
    await applyOne({ applied: 2, errors: [], dry_run: false, confirmed: 0 });
    expect(toasts).toEqual([["Languages set on 2 files", "success"]]);
  });

  it("counts what was confirmed from the reply", async () => {
    await confirmOne({ applied: 0, errors: [], dry_run: false, confirmed: 1 });
    expect(toasts).toEqual([["1 confirmed correct", "success"]]);
  });

  it("says so when there was nothing left to answer", async () => {
    /* Usually another tab or another device. The rows vanish on the refresh,
     * which without a word looks like the action half-worked. */
    await applyOne({ applied: 0, errors: [], gone: 1 });
    expect(toasts).toEqual([[
      "1 answer was no longer needed — already answered, or the file has gone", "neutral"]]);
  });

  it("reports applied and deferred files side by side", async () => {
    /* The backend saves a choice for a file being processed and applies it
     * once the job finishes: neither applied now nor an error. */
    await applyOne({ applied: 2, errors: [], deferred: [7, 8] });
    expect(toasts).toEqual([
      ["Languages set on 2 files", "success"],
      ["Languages saved for 2 files being processed — applied once their jobs finish", "neutral"],
    ]);
  });

  it("says how many extracted subtitles the answers removed", async () => {
    /* One answered in a language Keep Subtitle Languages does not keep is
     * deleted, not renamed, and the line above says nothing of a deletion. */
    await applyOne({ applied: 2, errors: [], removed: ["/m/A.und.srt", "/m/B.und.srt"] });
    expect(toasts).toEqual([
      ["Languages set on 2 files", "success"],
      ["Removed 2 subtitle files answered in a language ⟦Keep Subtitle Languages⟧ does not keep",
       "neutral"],
    ]);
  });

  it("says which files were not updated, and only that", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    await applyOne({ applied: 0, errors: [{ file_id: 7, error: "unreadable" }] });
    expect(toasts).toEqual([[
      "1 file was not updated — see the browser console for details", "error"]]);
    expect(warn).toHaveBeenCalledWith(expect.any(String), [{ file_id: 7, error: "unreadable" }]);
    warn.mockRestore();
  });

  it("reads the lists again afterwards", async () => {
    /* The answered questions are gone server side, so a list that is not read
     * again keeps offering them. */
    const user = setup();
    await setLanguage(user, "subtitle", [0]);
    expect(listFetches()).toBe(2);
    await user.click(applyButton());
    await waitFor(() => expect(listFetches()).toBe(4));
    expect(resolved).toBe(1);
  });
});

describe("what Apply sends", () => {
  it("sends both lists' answers in one request", async () => {
    /* One, because a file can have a question in each list: this one's audio
     * and subtitle would otherwise be two requests, and two jobs. */
    const user = setup();
    await setLanguage(user, "audio", [0], "ger");
    await setLanguage(user, "subtitle", [0], "fre");
    await confirmCorrect(user, "audio", [1]);
    await confirmCorrect(user, "subtitle", [2]);
    expect(sent()).toEqual([]);

    expect(applyButton()).toHaveTextContent("Apply: 2 set, 2 confirmed");
    await user.click(applyButton());

    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0].path).toBe("/api/language-review/apply");
    expect(sent()[0].body).toEqual({
      audio: { languages: [{ flag_id: 1, flagged_at: "a1", language: "ger" }],
               confirmed: [{ file_id: 8, file_added_at: "f8" }] },
      subtitle: { languages: [{ flag_id: 1, flagged_at: "s1", language: "fre" }],
                  confirmed: [{ file_id: 9, file_added_at: "f9" }] },
    });
  });

  it("keeps an answer through a search, a filter and a finished job", async () => {
    /* One show after another is how this page is used, and a busy queue
     * refreshes the lists all the while. */
    const user = setup();
    const search = () => list("subtitle").getByPlaceholderText(/Search by filename/);
    await setLanguage(user, "subtitle", [0], "fre");

    await user.type(search(), "Third");
    await waitFor(() => expect(list("subtitle").queryByText("Show.mkv")).toBeNull(), { timeout: 2000 });
    await setLanguage(user, "subtitle", [0], "ger");
    expect(applyButton()).toHaveTextContent("Apply: 2 set");

    await user.selectOptions(list("subtitle").getByRole("combobox", { name: /^Filter by/ }), "und");
    await waitFor(() => expect(calls.at(-1).search).toContain("language=und"));
    await user.click(screen.getByRole("button", { name: "a job finished" }));
    await waitFor(() => expect(list("subtitle").getByText("→ German")).toBeTruthy());

    await user.click(applyButton());
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0].body.subtitle.languages.map(a => [a.flag_id, a.language]))
      .toEqual([[1, "fre"], [3, "ger"]]);
  });
});

describe("the bar", () => {
  it("is there only while an answer waits", async () => {
    const user = setup();
    await boxes("audio");
    expect(applyButton()).toBeNull();

    await confirmCorrect(user, "audio", [0]);
    expect(applyButton()).toHaveTextContent("Apply: 1 confirmed");

    await user.click(applyButton());
    await waitFor(() => expect(applyButton()).toBeNull());
    // Nothing of it is left to be sent again.
    expect(screen.queryByText("✓ Correct")).toBeNull();
  });

  it("drops every answer in both lists on Discard, and sends nothing", async () => {
    const user = setup();
    await setLanguage(user, "audio", [0]);
    await setLanguage(user, "subtitle", [0]);

    await user.click(screen.getByRole("button", { name: "Discard" }));

    expect(applyButton()).toBeNull();
    expect(screen.queryByText("→ English")).toBeNull();
    expect(sent()).toEqual([]);
  });
});

describe("while a request runs, and when it fails", () => {
  it("keeps the answers when Apply fails, and refreshes nothing", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const user = setup(() => ({ ok: false, status: 500, json: async () => ({}) }));
    await setLanguage(user, "audio", [0]);
    await setLanguage(user, "subtitle", [0]);

    await user.click(applyButton());

    await waitFor(() => expect(toasts).toEqual([["Could not apply these answers", "error"]]));
    expect(applyButton()).toHaveTextContent("Apply: 2 set");
    expect(resolved).toBe(0);
    console.error.mockRestore();
  });

  it("sends once, and keeps what is answered or changed meanwhile", async () => {
    /* A request over a season takes seconds, and the lists stay usable. */
    let finish;
    const user = setup(() => new Promise(done => {
      finish = () => done({ ok: true, json: async () => ({ applied: 2, errors: [] }) });
    }));
    await setLanguage(user, "subtitle", [0, 1], "fre");
    await user.click(applyButton());

    expect(applyButton()).toHaveTextContent("Applying…");
    expect(applyButton()).toBeDisabled();
    expect(screen.getByRole("button", { name: "Discard" })).toBeDisabled();
    await setLanguage(user, "subtitle", [1], "ger");   // changed
    await setLanguage(user, "subtitle", [2], "spa");   // new
    finish();

    await waitFor(() => expect(applyButton()).toHaveTextContent("Apply: 2 set"));
    expect(list("subtitle").queryByText("→ French")).toBeNull();
    expect(list("subtitle").getByText("→ German")).toBeTruthy();
    expect(list("subtitle").getByText("→ Spanish")).toBeTruthy();
    expect(sent()).toHaveLength(1);
  });
});
