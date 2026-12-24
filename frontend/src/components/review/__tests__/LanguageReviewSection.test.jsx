/**
 * LanguageReviewSection — marking answers on flagged language tags.
 *
 * WHAT THIS PAGE GETS WRONG QUIETLY
 * ---------------------------------
 * A file can have several undefined subtitle tracks, each extracted to its
 * own .srt carrying the language in its filename. Answering is therefore
 * per TRACK, while confirming is per FILE — "stop asking me about this one"
 * is a decision about the file. Those two are buttons in the same bar over
 * the same selection, so it is easy for one of them to hold the other's
 * ids and for nothing to look wrong: the request succeeds, the list
 * refreshes, and either one track was silenced when the whole file should
 * have been, or a whole file was renamed when one track was meant.
 *
 * The component had no tests at all, which is how it acquired a selection
 * keyed on file_id while the rows it rendered were per track.
 *
 * The list sent its answers itself until LanguageReviews got the one Apply
 * for both lists. What a request held is what the list holds now (`held`
 * below), and the tests of the messages moved to LanguageReviews.test.jsx.
 *
 * Verified by mutation. When the answers were made to wait, the mutants
 * recorded here before were aimed at the new code, 15 applied, 15 killed:
 *
 *   • an answer holding the file's id, or a confirmation the flag's (two)
 *   • ticks keyed on the file, so two of its tracks could not be told apart
 *   • Confirm counting tracks, Set Language counting files, and Confirm
 *     naming the wrong unit (three)
 *   • how long a confirmation lasts dropped from the explanation
 *   • the ticks cleared by a refresh, kept on a search, or kept on a filter
 *     (three)
 *   • either button enabled by a tick whose track has gone (two)
 *   • Set Language usable while the box names no one language
 *   • a repeated row not dropped, or counted in SELECT ALL LOADED (two)
 *
 * and 17 for what is new, all killed, each surviving first the tests brought
 * up to the new behaviour unless said:
 *
 *   • × clearing another row's language, every row's, or every
 *     confirmation (three)
 *   • select all taking the answered rows, or staying usable with none left
 *     (two)
 *   • confirming a file dropping other languages, or keeping the ticked
 *     track's own (two)
 *   • a confirmation kept once every track has a language, or judged by the
 *     ticked rows alone (two)
 *   • an answer, or a confirmation, shown by its id alone (two)
 *   • an answer, or a confirmation, held without its stamp (two; the tests
 *     of what is held killed these already)
 *   • the ticks kept once used (killed already, likewise)
 *   • the language's code shown for its name
 *   • the list not told to refresh, or given no languages to offer (two,
 *     killed already)
 *
 * Two tests pin the setting names this section shows: the subtitle blurb
 * names Fix Undefined Subtitle Language Tags as a chip, and
 * LanguageReviews.test.jsx has the one in the dry-run message. Each,
 * unmarked, survived the unchanged 830-test suite and is killed by its own
 * test.
 *
 * Three more pin what the audio list's blurb says it holds. It described
 * only a defined tag outside Keep Audio Languages, while the list also
 * holds every untagged track Fix Undefined Audio Language Tags leaves for
 * a person. Verified by mutation, 4 applied, 4 killed, each surviving the
 * unchanged 834-test suite (and tests/test_setting_refs.py) first:
 *
 *   • Fix Undefined Audio Language Tags as plain text → the chips test
 *   • Keep Audio Languages as plain text              → the chips test
 *   • the untagged-track clause removed               → the untagged test
 *                                                       (and the chips
 *                                                       test, whose first
 *                                                       name went with it)
 *   • the old empty message, "No audio language
 *     mismatches found"                               → the empty test
 */
import { useState } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SubtitleLanguageReviewSection } from "../SubtitleLanguageReviewSection";
import { AudioLanguageReviewSection } from "../AudioLanguageReviewSection";
import { NO_ANSWERS, toSend } from "../languageAnswers";
import { ThemeProvider } from "../../../theme";
import CHOICES from "../../settings/__tests__/fixtures/languageChoices.json";

const API = "http://backend";

/* One file, three undefined subtitles — the reported shape. */
const ITEMS = [
  { id: 11, file_id: 7, filename: "Show.mkv", path: "/m/Show.mkv",
    stream_index: 2, detected_language: "und", flagged_at: "t11", file_added_at: "t7",
    extracted_path: "/m/Show.und.forced.srt" },
{ id: 12, file_id: 7, filename: "Show.mkv", path: "/m/Show.mkv",
  stream_index: 3, detected_language: "und", flagged_at: "t12", file_added_at: "t7",
  extracted_path: "/m/Show.dubtitle.und.srt" },
{ id: 13, file_id: 7, filename: "Show.mkv", path: "/m/Show.mkv",
  stream_index: 4, detected_language: "und", flagged_at: "t13", file_added_at: "t7",
  extracted_path: "/m/Show.und.sdh.srt" },
];

/** What the list has been told to hold, as LanguageReviews would send it. */
let held;

/* The subtitle list with its answers held, as LanguageReviews holds them. */
const Subtitles = (props) => {
  const [answers, setAnswers] = useState(NO_ANSWERS);
  held = toSend(answers);
  return <SubtitleLanguageReviewSection {...props} answers={answers} setAnswers={setAnswers} />;
};

let calls;

const setup = (items = ITEMS, reviewRefreshKey = 0) => {
  calls = [];
  global.fetch = vi.fn(async (url, options = {}) => {
    calls.push({ url: String(url), method: options.method || "GET",
      body: options.body });
    return {
      ok: true,
      json: async () => ({ total: items.length, items,
        languages: [{ language: "und", count: items.length }] }),
    };
  });

  return render(
    <ThemeProvider>
    <Subtitles api={API} reviewRefreshKey={reviewRefreshKey} languageChoices={CHOICES} />
    </ThemeProvider>,
  );
};

/** The dropdown that filters the list by its current tag, not the box that
 *  says what to set. */
const filterBox = () => screen.getByRole("combobox", { name: /^Filter by/ });

/** GET requests issued so far — one per list fetch. */
const listFetches = () => calls.filter(c => c.method === "GET").length;

/** The flags given a language, and the languages, in the order of the flags. */
const languagesHeld = () => held.languages
  .map(a => [a.flag_id, a.language]).sort(([a], [b]) => a - b);
const filesHeld = () => held.confirmed.map(c => c.file_id);

/* A second mock rather than a `total` parameter on the one above.
 *
 * setup() answers every page with the same body and reports `total` equal to
 * the rows it returns, so hasMore is always false and the scroll path is
 * unreachable through it. Teaching it to page would change what every test
 * above is running against for the sake of the ones below — and those tests
 * depend on the list being complete: their selections assume the rows on
 * screen are all the rows there are. */
/** Resolvers for page requests the mock was told to hold, in request order. */
let pending;

const setupPaged = ({ total, page, holdAfter = Infinity }) => {
  calls = [];
  pending = [];
  let served = 0;
  global.fetch = vi.fn(async (url, options = {}) => {
    const u = String(url);
    calls.push({ url: u, method: options.method || "GET", body: options.body });
    const offset = Number(new URL(u).searchParams.get("offset") || 0);
    const items = Array.from(
      { length: Math.max(0, Math.min(page, total - offset)) },
      (_, n) => {
        const index = offset + n;
        return {
          id: 100 + index, file_id: 100 + index,
          filename: `Ep${index}.mkv`, path: `/m/Ep${index}.mkv`,
          stream_index: 2, detected_language: "und",
          extracted_path: `/m/Ep${index}.und.srt`,
        };
      },
    );
    const body = { ok: true, json: async () => ({ total, items,
      languages: [{ language: "und", count: total }] }) };
    served += 1;
    /* An immediately-resolving mock never lets a render commit with `loading`
     * true: the whole request settles inside one React batch, so the component
     * goes straight from one loaded list to the next and the transition the
     * re-arm test is about does not exist in the harness. Holding the page
     * open is what makes it observable — it is a real network having latency,
     * which is the ordinary case rather than the exotic one. */
    if (served > holdAfter) {
      return new Promise(resolve => pending.push(() => resolve(body)));
    }
    return body;
  });

  return render(
    <ThemeProvider>
    <Subtitles api={API} reviewRefreshKey={0} />
    </ThemeProvider>,
  );
};

/* jsdom has no IntersectionObserver, so the sentinel effect throws a
 * ReferenceError the moment hasMore goes true and the whole section unmounts.
 * HistoryPanel.test.jsx carries the only other copy of this; it is duplicated
 * rather than shared because extracting it would mean editing that file for a
 * change that has nothing to do with it.
 *
 * Stubbed for the whole file, not only the scroll tests below. The tests above
 * happen not to construct one — they report `total` equal to the rows they
 * return — but that is a property of their mock, not something they assert,
 * and without the stub they would start failing with a ReferenceError the day
 * it changed, for a reason unrelated to what they cover. */
let observers;

class FakeObserver {
  constructor(cb) { this.cb = cb; this.targets = []; observers.push(this); }
  observe(el) { this.targets.push(el); }
  unobserve(el) { this.targets = this.targets.filter(t => t !== el); }
  disconnect() { this.targets = []; }
}

/** Whether anything is currently watching for the end of the list. */
const watching = () => observers.some(o => o.targets.length > 0);

beforeEach(() => {
  calls = [];
  observers = [];
  vi.stubGlobal("IntersectionObserver", FakeObserver);
});

describe("per-track rows", () => {
  it("shows every flagged track of a file, not just the first", async () => {
    setup();

    // The sidecar name is what distinguishes them — a stream index does
    // not tell anyone which one is the forced subtitle.
    expect(await screen.findByText("Show.und.forced.srt")).toBeTruthy();
    expect(screen.getByText("Show.dubtitle.und.srt")).toBeTruthy();
    expect(screen.getByText("Show.und.sdh.srt")).toBeTruthy();
  });

  it("shows the filename once, not on every row", async () => {
    setup();
    await screen.findByText("Show.und.forced.srt");

    expect(screen.getAllByText("Show.mkv")).toHaveLength(1);
  });

  it("selects tracks independently", async () => {
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    // The first is the select-all in the header bar.
    await user.click(boxes[1]);

    expect(boxes[1].checked).toBe(true);
    expect(boxes[2].checked).toBe(false);
  });
});

describe("setting a language", () => {
  it("marks the selected track and sends nothing", async () => {
    /* It used to send at once. The stamp goes with the id because ids are
     * given again (languageAnswers.js). */
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[2]);            // the dub track, flag 12
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));

    expect(held).toEqual({
      languages: [{ flag_id: 12, flagged_at: "t12", language: "eng" }], confirmed: [] });
    expect(calls.every(c => c.method === "GET")).toBe(true);
  });

  it("marks only the tracks that were selected", async () => {
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
    await user.click(boxes[3]);
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));

    expect(languagesHeld()).toEqual([[11, "eng"], [13, "eng"]]);
  });
});

describe("confirming", () => {
  it("says that confirming lasts until the file is replaced or asked again", async () => {
    /* CONFIRM CORRECT was labelled IGNORE, which reads as "dismiss" or "not
     * now". It is neither: it sets the ignored column, deletes every flag
     * row for the file, and the scanner then refuses to create new ones for
     * a file already marked — so no language can be given for that file
     * again. Short of Ask again, which takes back every answer stored for the
     * file, the route back is closed by the same action that opens the door,
     * which is why ignore_flags blocks it under dry run.
     *
     * The Approve/Skip pair on ReviewPage already carries this kind of line.
     * This half of the page did not.
     *
     * It was "permanent". A scan that finds the file replaced by a release
     * with different tracks forgets the confirmation with every other answer
     * (scanner.forget_answers), so the line says when it ends. Ask again,
     * in a file's details window, takes it back too. */
    setup();

    const shown = await screen.findByText(/says the tags on those files are already right/i);

    expect(shown.textContent).toMatch(/not flagged for language again/i);
    expect(shown.textContent).toMatch(/until a file is replaced by a release with different tracks/i);
    expect(shown.textContent).toMatch(/or you press Ask again in its details window/i);
  });

  it("counts files on the confirm button and tracks on the apply button", async () => {
    /* The three rows in ITEMS are three subtitle tracks of ONE file, which is
     * the ordinary case: a release with forced, dub and SDH subtitles all
     * tagged und. Confirming is a per-file decision — so a label reading (3)
     * beside a toast reading "Ignoring 1 file" described two different units
     * for one click.
     *
     * SET LANGUAGE keeps the track count on purpose: a language really is
     * given per track.
     *
     * The numbers were fixed when that bug was found; the units were added
     * later, because two bare numbers that disagree still give the reader
     * nothing to reconcile them with. Both are asserted here — a label that
     * says "1" where it means one FILE is only half the fix. */
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
    await user.click(boxes[2]);
    await user.click(boxes[3]);

    expect(screen.getByRole("button", { name: /CONFIRM CORRECT/ }).textContent)
      .toContain("CONFIRM CORRECT (1 file)");
    expect(screen.getByRole("button", { name: /SET LANGUAGE/ }).textContent)
      .toContain("SET LANGUAGE (3 tracks)");
  });

  it("marks the file, not the track", async () => {
    /**
     * Confirming is a per-file decision. Holding the selected flag's id would
     * silence another file, or none — and the request would succeed, so
     * nothing would look wrong until the same file came back on the next scan.
     */
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
    await user.click(screen.getByRole("button", { name: /CONFIRM CORRECT/ }));

    expect(held).toEqual({ languages: [], confirmed: [{ file_id: 7, file_added_at: "t7" }] });
    expect(calls.every(c => c.method === "GET")).toBe(true);
  });

  it("marks the file once for several of its tracks", async () => {
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
    await user.click(boxes[2]);
    await user.click(screen.getByRole("button", { name: /CONFIRM CORRECT/ }));

    expect(filesHeld()).toEqual([7]);
  });
});

describe("an answer waiting for Apply", () => {
  /* ITEMS is one file with three tracks; OTHER is another file. */
  const OTHER = { id: 21, file_id: 8, filename: "Other.mkv", path: "/m/Other.mkv",
    stream_index: 2, detected_language: "und", flagged_at: "t21", file_added_at: "t8",
    extracted_path: "/m/Other.und.srt" };

  const trackBoxes = () => screen.getAllByRole("checkbox").slice(1);
  const tick = async (user, ...indexes) => {
    await screen.findAllByRole("checkbox");
    for (const i of indexes) await user.click(trackBoxes()[i]);
  };
  const setLanguage = async (user, typed) => {
    await user.type(screen.getByRole("combobox", { name: "Set subtitle language to" }), `${typed}{Enter}`);
    await user.click(screen.getByRole("button", { name: /^SET LANGUAGE/ }));
  };
  const confirmCorrect = user => user.click(screen.getByRole("button", { name: /^CONFIRM CORRECT/ }));
  const undo = name => screen.queryByRole("button", { name: `Take back the answer for ${name}` });
  /** What each track's row says after its tag, or "" for no answer. */
  const shown = () => trackBoxes().map(box => box.closest("label").textContent.split("UND")[1]);

  it("is shown on its row, by the language's name", async () => {
    setup([...ITEMS, OTHER]);
    const user = userEvent.setup();
    await tick(user, 0);
    await setLanguage(user, "wel");
    await tick(user, 3);
    await confirmCorrect(user);

    expect(shown()).toEqual(["→ Welsh", "", "", "✓ Correct"]);
    expect(undo("Show.dubtitle.und.srt")).toBeNull();
  });

  it("is taken back by its own ×, and no other", async () => {
    setup([...ITEMS, OTHER]);
    const user = userEvent.setup();
    await tick(user, 0, 1, 3);
    await setLanguage(user, "wel");

    await user.click(undo("Show.dubtitle.und.srt"));

    expect(shown()).toEqual(["→ Welsh", "", "", "→ Welsh"]);
    expect(languagesHeld()).toEqual([[11, "wel"], [21, "wel"]]);
  });

  it("confirms the file's other tracks and leaves a language given", async () => {
    /* Confirming is per file and a language per track, so a file can have
     * both, whichever comes first. The × on a confirmed row takes back the
     * file's confirmation, which every row it was about was showing. */
    setup([...ITEMS, OTHER]);
    const user = userEvent.setup();
    await tick(user, 0);
    await setLanguage(user, "wel");
    await tick(user, 1, 3);
    await confirmCorrect(user);

    expect(shown()).toEqual(["→ Welsh", "✓ Correct", "✓ Correct", "✓ Correct"]);
    expect(languagesHeld()).toEqual([[11, "wel"]]);
    expect(filesHeld()).toEqual([7, 8]);

    await user.click(undo("Show.und.sdh.srt"));
    expect(shown()).toEqual(["→ Welsh", "", "", "✓ Correct"]);
    expect(filesHeld()).toEqual([8]);
  });

  it("is replaced by the next one given", async () => {
    setup();
    const user = userEvent.setup();
    await tick(user, 0);
    await setLanguage(user, "wel");
    await tick(user, 0);
    await setLanguage(user, "fre");
    expect(shown()).toEqual(["→ French", "", ""]);

    await tick(user, 0);
    await confirmCorrect(user);
    expect(held).toEqual({ languages: [], confirmed: [{ file_id: 7, file_added_at: "t7" }] });
  });

  it("is no confirmation once every track of the file has a language", async () => {
    /* Sent all the same, it would have the file never asked about again with
     * nothing on screen saying so. */
    setup();
    const user = userEvent.setup();
    await tick(user, 0);
    await confirmCorrect(user);
    await tick(user, 0, 1);
    await setLanguage(user, "wel");
    expect(filesHeld()).toEqual([7]);
    expect(shown()).toEqual(["→ Welsh", "→ Welsh", "✓ Correct"]);

    await tick(user, 2);
    await setLanguage(user, "fre");
    expect(filesHeld()).toEqual([]);
  });

  it("is passed over by select all", async () => {
    /* The odd ones first, then all the rest: an answered row used to leave the
     * list, so all of them were the rest. */
    setup([...ITEMS, OTHER]);
    const user = userEvent.setup();
    await tick(user, 1);
    await setLanguage(user, "wel");
    expect(screen.getByText("SELECT ALL UNANSWERED (3 of 4 loaded)")).toBeInTheDocument();

    const all = screen.getAllByRole("checkbox")[0];
    await user.click(all);
    expect(trackBoxes().map(b => b.checked)).toEqual([true, false, true, true]);
    expect(all).toBeChecked();
    await setLanguage(user, "fre");

    expect(shown()).toEqual(["→ French", "→ Welsh", "→ French", "→ French"]);
    expect(all).toBeDisabled();
    expect(all).not.toBeChecked();
  });

  it("is not shown on another question that has been given its id", async () => {
    /* Show.mkv's record goes while the answers wait, and the next film added
     * takes its ids: SQLite gives a deleted row's id again. */
    let items = [ITEMS[0], ITEMS[1]];
    calls = [];
    global.fetch = vi.fn(async (url) => {
      calls.push({ url: String(url), method: "GET" });
      return { ok: true, json: async () => ({ total: items.length, items: structuredClone(items),
        languages: [{ language: "und", count: items.length }] }) };
    });
    const view = key => <ThemeProvider><Subtitles api={API} reviewRefreshKey={key}
      languageChoices={CHOICES} /></ThemeProvider>;
    const { rerender } = render(view(0));
    const user = userEvent.setup();
    await tick(user, 0);
    await setLanguage(user, "wel");
    await tick(user, 1);
    await confirmCorrect(user);
    expect(shown()).toEqual(["→ Welsh", "✓ Correct"]);

    items = items.map((item, n) => ({ ...item, filename: "Next.mkv", extracted_path: `/m/Next.${n}.und.srt`,
      flagged_at: `later${n}`, file_added_at: "later" }));
    rerender(view(1));
    await screen.findByText("Next.mkv");

    expect(shown()).toEqual(["", ""]);
  });
});

describe("grouping", () => {
  it("keeps separate files apart", async () => {
    setup([
      ITEMS[0],
      { id: 21, file_id: 8, filename: "Other.mkv", path: "/m/Other.mkv",
        stream_index: 2, detected_language: "und",
        extracted_path: "/m/Other.und.srt" },
    ]);

    expect(await screen.findByText("Show.mkv")).toBeTruthy();
    expect(screen.getByText("Other.mkv")).toBeTruthy();
    expect(screen.getByText("Show.und.forced.srt")).toBeTruthy();
    expect(screen.getByText("Other.und.srt")).toBeTruthy();
  });

  it("falls back to the stream index when a track was not extracted", async () => {
    // An embedded track has no sidecar; there is still something to name.
    setup([{ ...ITEMS[0], extracted_path: null }]);

    expect(await screen.findByText("Stream 2")).toBeTruthy();
  });
});


describe("grouping — non-adjacent rows", () => {
  /* Rows for one file are not guaranteed to arrive next to each other.
   *
   * They normally do — the backend orders by (filename, stream_index), and
   * appending a page keeps that intact because the next page continues
   * where the last stopped. The list changing underneath the offset is
   * what breaks it: a scan flagging files that sort earlier shifts
   * everything back, loadMore() returns rows already rendered above, and a
   * file that was complete shows up a second time.
   *
   * Grouping on adjacency then emits two groups with the same file_id.
   * React sees a duplicate key and reconciles them as one element, so the
   * second group's checkbox state lands on the first and ticking a track
   * can select a different one. */
  const SPLIT = [
    { id: 11, file_id: 7, filename: "Show.mkv", path: "/m/Show.mkv",
      stream_index: 2, detected_language: "und" },
      { id: 21, file_id: 8, filename: "Other.mkv", path: "/m/Other.mkv",
        stream_index: 2, detected_language: "und" },
         // Same file as the first row, arriving after an unrelated one.
         { id: 12, file_id: 7, filename: "Show.mkv", path: "/m/Show.mkv",
           stream_index: 3, detected_language: "und" },
  ];

  it("puts non-adjacent rows of one file in a single group", async () => {
    setup(SPLIT);

    // Two files, so two filename headings — not three groups from three
    // rows, and not two headings for Show.mkv.
    await waitFor(() => expect(screen.getAllByText("Show.mkv").length).toBe(1));
    expect(screen.getAllByText("Other.mkv").length).toBe(1);
  });

  it("keeps both of the split file's tracks selectable apart", async () => {
    /* The consequence worth pinning, rather than the group count: under a
     * duplicate key the second group's checkbox drives the first, so this
     * selects the wrong track. */
    setup(SPLIT);
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    /* boxes[0] is the header select-all. Grouped by file id, Show.mkv
     * owns both its rows and renders first, so boxes[2] is its stream 3 —
     * the row that arrived after an unrelated file. Grouped by adjacency
     * the same index is Other.mkv's row instead, which is what makes this
     * index the one worth asserting on. */
    await user.click(boxes[2]);
    await user.click(screen.getByRole("button", { name: /CONFIRM CORRECT/i }));

    expect(filesHeld()).toEqual([7]);
  });
});


describe("a row repeated on the next page", () => {
  /* The same shift as above, one step further: the next page opens on a
   * row already on screen, not just on another row of a file already
   * shown. Grouping by file keeps the file from appearing twice, but not
   * the row; the section drops the repeat before grouping.
   *
   * Each mutation below survived the whole suite before these existed:
   *
   *   • the repeat not dropped
   *   • the grouping reading the rows as loaded rather than de-duplicated
   *   • SELECT ALL LOADED counting the rows as loaded */
  const row = (id, fileId, stream, name) => ({
    id, file_id: fileId, filename: `${name}.mkv`, path: `/m/${name}.mkv`,
    stream_index: stream, detected_language: "und",
    extracted_path: `/m/${name}.s${stream}.und.srt`,
  });
  const SHOW_2 = row(11, 7, 2, "Show");
  const SHOW_3 = row(12, 7, 3, "Show");
  const OTHER = row(21, 8, 2, "Other");

  const setupShifted = () => {
    calls = [];
    global.fetch = vi.fn(async (url, options = {}) => {
      const u = String(url);
      calls.push({ url: u, method: options.method || "GET", body: options.body });
      const offset = Number(new URL(u).searchParams.get("offset") || 0);
      // Four rows in all. Between the two loads the list moved back one,
      // so the second page opens on SHOW_3, which the first page ended on.
      const items = offset === 0 ? [SHOW_2, SHOW_3] : [SHOW_3, OTHER];
      return { ok: true, json: async () => ({ total: 4, items,
        languages: [{ language: "und", count: 4 }] }) };
    });
    render(
      <ThemeProvider>
      <Subtitles api={API} reviewRefreshKey={0} />
      </ThemeProvider>,
    );
  };

  const loadSecondPage = async () => {
    await waitFor(() => expect(watching()).toBe(true));
    await act(async () => { observers.at(-1).cb([{ isIntersecting: true }]); });
    await screen.findByText("Other.mkv");
  };

  it("shows it once", async () => {
    setupShifted();
    await loadSecondPage();

    expect(screen.getAllByText("Show.s3.und.srt")).toHaveLength(1);
    expect(screen.getAllByRole("checkbox")).toHaveLength(1 + 3);   // select-all + three rows
  });

  it("counts it once in SELECT ALL LOADED", async () => {
    setupShifted();
    await loadSecondPage();

    expect(screen.getByText("SELECT ALL LOADED (3 of 4)")).toBeInTheDocument();
  });
});

describe("refresh signals", () => {
  /* reviewRefreshKey arrives when a scan, a webhook-queued file or a finished
   * job may have written new flag rows, and after LanguageReviews' Apply.
   *
   * It had no test: this file was passing `refreshKey={0}` — not a prop this
   * component takes — so it was spread through and dropped. Mutation, 1
   * applied against the suite before this test, 1 survived: the key not given
   * to the shared hook. */

  it("refetches the list when the external refresh key changes", async () => {
    /* Without this signal a scan can surface twenty new mismatches while the
     * section keeps showing whatever it fetched on mount, until the page is
     * navigated away from and back. */
    const { rerender } = setup();
    await waitFor(() => expect(listFetches()).toBe(1));

    rerender(
      <ThemeProvider>
      <Subtitles api={API} reviewRefreshKey={1} />
      </ThemeProvider>,
    );

    await waitFor(() => expect(listFetches()).toBe(2));
  });

});


describe("the ticks across refreshes", () => {
  /* The ticks went on every change of the combined key, and half of that key
   * is reviewRefreshKey: bumped by every finished job, queued file and
   * finished scan. On a busy queue every finished job unticked whatever the
   * user was in the middle of choosing. They now go only when the user
   * changes what the list is of — the search, the language filter — or
   * uses them, with Set Language or Confirm Correct. A tick whose
   * track has left the list stays in the selection and is neither counted
   * nor used.
   *
   * The first two tests fail on the old code: the refresh unticks
   * everything, so the ticks are gone and the apply button reads 0 tracks.
   * The other four pass on it, and pin the rest of the rule against the
   * mutants below.
   *
   * Mutation, 8 applied 8 killed, each surviving all 785 frontend tests
   * first: the ticks cleared on reviewRefreshKey again (killed by the first
   * two), kept after this section's own Set Language (the last), kept on a
   * new search or language filter (one test each), Set Language sending
   * every tick rather than the listed ones (the second) or counting them
   * (the second and third), and either button enabled by a tick whose track
   * has gone (the third). The list sent its answers then; what it sends is
   * what it marks now.
   *
   * A second mock rather than a change to setup(): setup() serves the same
   * list to every request, and these need the list to change between two
   * fetches, the way it does when a job resolves a track the user ticked. */
  const setupLists = (lists) => {
    calls = [];
    let gets = 0;
    global.fetch = vi.fn(async (url, options = {}) => {
      calls.push({ url: String(url), method: options.method || "GET",
        body: options.body });
      const items = lists[Math.min(gets, lists.length - 1)];
      gets += 1;
      return {
        ok: true,
        json: async () => ({ total: items.length, items,
          languages: [{ language: "und", count: items.length }] }),
      };
    });
    const view = key => (
      <ThemeProvider>
      <Subtitles api={API} reviewRefreshKey={key} />
      </ThemeProvider>
    );
    const { rerender } = render(view(0));
    return { refreshFromOutside: key => rerender(view(key)) };
  };

  /** The track checkboxes, without SELECT ALL LOADED ahead of them. */
  const trackBoxes = () => screen.getAllByRole("checkbox").slice(1);
  const ticked = () => trackBoxes().map(box => box.checked);

  it("keeps the ticked tracks when a finished job refreshes the list", async () => {
    const { refreshFromOutside } = setupLists([ITEMS]);
    const user = userEvent.setup();
    await screen.findAllByRole("checkbox");
    await user.click(trackBoxes()[0]);   // flag 11
    await user.click(trackBoxes()[2]);   // flag 13

    refreshFromOutside(1);
    await waitFor(() => expect(listFetches()).toBe(2));

    await waitFor(() => expect(ticked()).toEqual([true, false, true]));
    expect(screen.getByRole("button", { name: /SET LANGUAGE \(2 tracks\)/ })).toBeTruthy();
  });

  it("marks only the ticked tracks still listed after a refresh", async () => {
    /* The tick outlives the refresh but its track need not: answered in
     * another tab, or resolved by the job that just finished. Marking it
     * would answer a question that is no longer on screen. */
    const { refreshFromOutside } = setupLists([ITEMS, [ITEMS[0], ITEMS[1]]]);
    const user = userEvent.setup();
    await screen.findAllByRole("checkbox");
    await user.click(trackBoxes()[0]);   // flag 11
    await user.click(trackBoxes()[2]);   // flag 13, about to go

    refreshFromOutside(1);
    await waitFor(() => expect(trackBoxes()).toHaveLength(2));

    const set = screen.getByRole("button", { name: /SET LANGUAGE/ });
    expect(set.textContent).toMatch(/\(1 track\)/);
    await user.click(set);
    expect(languagesHeld()).toEqual([[11, "eng"]]);
  });

  it("offers neither button for ticks whose tracks have gone", async () => {
    const { refreshFromOutside } = setupLists([ITEMS, [ITEMS[0], ITEMS[1]]]);
    const user = userEvent.setup();
    await screen.findAllByRole("checkbox");
    await user.click(trackBoxes()[2]);   // flag 13 only

    refreshFromOutside(1);
    await waitFor(() => expect(trackBoxes()).toHaveLength(2));

    expect(screen.getByRole("button", { name: /SET LANGUAGE \(0 tracks\)/ }).disabled).toBe(true);
    expect(screen.getByRole("button", { name: /CONFIRM CORRECT \(0 files\)/ }).disabled).toBe(true);
  });

  it("clears the ticks when the search changes", async () => {
    setupLists([ITEMS]);
    const user = userEvent.setup();
    await screen.findAllByRole("checkbox");
    await user.click(trackBoxes()[0]);

    await user.type(screen.getByPlaceholderText(/Search by filename/), "Show");
    // After the 300 ms debounce.
    await waitFor(() => expect(listFetches()).toBe(2), { timeout: 2000 });

    await waitFor(() => expect(ticked()).toEqual([false, false, false]));
  });

  it("clears the ticks when the language filter changes", async () => {
    setupLists([ITEMS]);
    const user = userEvent.setup();
    await screen.findAllByRole("checkbox");
    await user.click(trackBoxes()[0]);

    await user.selectOptions(filterBox(), "und");
    await waitFor(() => expect(listFetches()).toBe(2));

    await waitFor(() => expect(ticked()).toEqual([false, false, false]));
  });

  it.each(["SET LANGUAGE", "CONFIRM CORRECT"])("clears the ticks once %s has used them", async (name) => {
    /* The rows stay listed until Apply. Left ticked, they would take the next
     * language as well. */
    setupLists([ITEMS]);
    const user = userEvent.setup();
    await screen.findAllByRole("checkbox");
    await user.click(trackBoxes()[1]);   // flag 12

    await user.click(screen.getByRole("button", { name: new RegExp(name) }));

    expect(ticked()).toEqual([false, false, false]);
  });
});


describe("the language to set", () => {
  /* Picked from a list (LanguageSelect, whose own tests cover the picking).
   * These pin that what is picked, or typed so that it can mean one language
   * only, is what the tracks are given. */

  it("starts on English, which a tick is enough to give", async () => {
    setup();
    const user = userEvent.setup();
    expect(await screen.findByRole("combobox", { name: "Set subtitle language to" }))
      .toHaveValue("English");

    await user.click((await screen.findAllByRole("checkbox"))[1]);
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));

    expect(languagesHeld()).toEqual([[11, "eng"]]);
  });

  it("gives the language picked", async () => {
    setup();
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole("checkbox"))[1]);

    await user.type(screen.getByRole("combobox", { name: "Set subtitle language to" }), "wel{Enter}");
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));

    expect(languagesHeld()).toEqual([[11, "wel"]]);
  });

  it("gives the language typed and not picked", async () => {
    /* The button names no language, so what the track gets has to be what the
     * box shows once focus has left it. */
    setup();
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole("checkbox"))[1]);

    await user.type(screen.getByRole("combobox", { name: "Set subtitle language to" }), "wel");
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));

    expect(languagesHeld()).toEqual([[11, "wel"]]);
    expect(screen.getByRole("combobox", { name: "Set subtitle language to" })).toHaveValue("Welsh");
  });

  it("gives nothing while the text names no one language", async () => {
    /* Pressing the button is what takes focus from the box, so the box can
     * have nothing to set only once the press has begun. */
    setup();
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole("checkbox"))[1]);
    const box = screen.getByRole("combobox", { name: "Set subtitle language to" });
    const button = screen.getByRole("button", { name: /SET LANGUAGE/ });

    await user.type(box, "ndebele");
    await user.click(button);

    expect(button).toBeDisabled();
    expect(box).toHaveValue("ndebele");
    expect(held.languages).toEqual([]);

    // Escape gives the language back, and the button with it.
    await user.click(box);
    await user.keyboard("{Escape}");
    await user.click(button);

    expect(languagesHeld()).toEqual([[11, "eng"]]);
  });
});


describe("the heading badge", () => {
  /* The badge read `total`, which is the FILTERED figure, so typing a show
   * name took it from the size of the backlog to the size of the match and
   * the backlog number was then nowhere on the page. The nav tab's count is
   * manual-review queue items, a different thing entirely.
   *
   * It now shows both while a filter is active, rather than swapping one
   * number for another in the same place: a badge that silently means two
   * different things depending on the search box is worse than a longer one.
   *
   * Mutation, 4 applied 4 killed: the pair shown unconditionally, the plain
   * number shown unconditionally, the two operands swapped, and
   * total_unfiltered read straight off `raw` instead of being held. The last
   * of those survived the first three tests and needed the in-flight one
   * below — `raw` is null during a fetch, and an immediately-resolving mock
   * never lets a render commit in that state. */

  let held;

  /* Holds by URL rather than by call count: how many fetches a mount fires
   * is an implementation detail of the hook, and a count-based hold silently
   * held the wrong one. */
  const mountWith = ({ total, totalUnfiltered, items = ITEMS,
                       holdIf = () => false }) => {
    held = [];
    global.fetch = vi.fn(async (url, options = {}) => {
      if ((options.method || "GET") !== "GET") return { ok: true, json: async () => ({}) };
      const body = { ok: true, json: async () => ({
        total, total_unfiltered: totalUnfiltered, items,
        languages: [{ language: "und", count: total }] }) };
      if (holdIf(String(url))) return new Promise(r => held.push(() => r(body)));
      return body;
    });
    render(
      <ThemeProvider>
      <Subtitles api={API} reviewRefreshKey={0} />
      </ThemeProvider>,
    );
  };

  it("shows the plain count when nothing is filtered", async () => {
    mountWith({ total: 57, totalUnfiltered: 57 });

    // The badge itself, not the select-all row, which carries its own
    // "3 of 57" and would match a looser query.
    expect((await screen.findByText("57", { selector: "span" })).textContent)
      .toBe("57");
  });

  it("shows both figures once a search narrows the list", async () => {
    mountWith({ total: 2, totalUnfiltered: 57 });
    const user = userEvent.setup();

    await user.type(screen.getByPlaceholderText(/Search by filename/i), "abc");

    expect(await screen.findByText("2 of 57", { selector: "span" })).toBeTruthy();
  });

  it("shows both figures once a language is picked", async () => {
    /* The other filter. It narrows `total` the same way, and a badge that
     * only noticed the search box would go quiet for half the controls. */
    mountWith({ total: 2, totalUnfiltered: 57 });
    const user = userEvent.setup();

    // The options are built from the facets, which arrive with the response.
    await screen.findByRole("option", { name: /und/ });
    await user.selectOptions(filterBox(), "und");

    expect(await screen.findByText("2 of 57", { selector: "span" })).toBeTruthy();
  });

  it("keeps both figures while the next page is still in flight", async () => {
    /* `raw` is null during a fetch, so reading total_unfiltered straight off
     * it drops the badge back to the bare number on every keystroke —
     * including the keystroke that made the second figure worth showing, so
     * it would flicker away exactly when it started to matter. Held in state
     * for the same reason the facets are. */
    mountWith({ total: 2, totalUnfiltered: 57,
                holdIf: url => url.includes("language=und") });
    const user = userEvent.setup();

    // Get the pair on screen first, from a fetch that completes.
    await user.type(screen.getByPlaceholderText(/Search by filename/i), "abc");
    expect(await screen.findByText("2 of 57", { selector: "span" })).toBeTruthy();

    // Now a fetch that does not complete.
    await screen.findByRole("option", { name: /und/ });
    await user.selectOptions(filterBox(), "und");
    await waitFor(() => expect(held.length).toBeGreaterThan(0));

    /* Mid-flight the hook has reset `total` to 0, so the badge reads
     * "0 of 57" rather than holding the old pair — that part is the hook's
     * business. What matters here is that 57 is still on it: reading
     * total_unfiltered straight off `raw`, which is null during the fetch,
     * loses the figure entirely and leaves a bare "0". */
    expect(screen.getByText(/of 57$/, { selector: "span" })).toBeTruthy();

    await act(async () => { held.shift()(); });
    expect(await screen.findByText("2 of 57", { selector: "span" })).toBeTruthy();
  });

  it("does not show the pair when a filter matches everything", async () => {
    /* Searching for something every file matches leaves the two equal, and
     * "57 of 57" is noise. */
    mountWith({ total: 57, totalUnfiltered: 57 });
    const user = userEvent.setup();

    await user.type(screen.getByPlaceholderText(/Search by filename/i), "mkv");

    expect((await screen.findByText("57", { selector: "span" })).textContent)
      .toBe("57");
  });
});


describe("infinite scroll", () => {
  /* The page size here is 100, chosen so that "search a show name, select all
   * matching episodes" fits one fetch. A long-running show exceeds it, which
   * is the only way the rest of a list is ever reached. None of it had
   * coverage: jsdom has no IntersectionObserver, so any test that let hasMore
   * go true died in the effect rather than in an assertion.
   *
   * Mutation, 8 applied against the unchanged suite. Two were already killed
   * by usePaginatedFetch's own tests — loadMore refetching offset 0, and
   * hasMore dropping its empty-page term — so they are recorded here as
   * already covered rather than claimed below. Of the six that survived:
   *
   *   • The `loading` dependency dropped               → killed
   *   • isIntersecting inverted                        → killed
   *   • The loadMore() call deleted                    → killed
   *   • The sentinel's disconnect cleanup removed      → killed
   *   • observe(scroll) in place of observe(sentinel)  → killed
   *   • The effect's `!hasMore` term dropped           → EQUIVALENT
   *
   * That last one cannot be killed alone, and neither can its mirror: the
   * sentinel is itself rendered only under `hasMore`, so with either guard
   * present the other is unreachable — dropping the effect's term leaves
   * sentinelRef null, and rendering the sentinel unconditionally leaves the
   * effect returning early. Both were applied separately and both survived.
   * Removing BOTH is killed by "does not watch when the list is already
   * complete", which is the test that makes the pair load-bearing rather
   * than either guard on its own. */

  it("watches the sentinel, not the scroll container", async () => {
    /* Observing the scroll container instead loads the next page as soon as
     * the list is on screen at all, so the whole list arrives at once and the
     * pagination is decorative. Both are "something is being observed", which
     * is why this asserts on which element. */
    setupPaged({ total: 300, page: 100 });

    // The observer is armed by a passive effect that runs after the commit
    // putting the sentinel in the DOM, so wait for the arming rather than for
    // a row — see the same note in HistoryPanel.test.jsx.
    await waitFor(() => expect(watching()).toBe(true));

    const [target] = observers.at(-1).targets;
    // The sentinel sits below the rows and holds none of them.
    expect(target.querySelector("input[type=checkbox]")).toBeNull();
    expect(target.textContent).not.toContain("Ep0.mkv");
  });

  it("loads the next page when the sentinel comes into view", async () => {
    setupPaged({ total: 300, page: 100 });
    await waitFor(() => expect(watching()).toBe(true));

    await act(async () => {
      observers.at(-1).cb([{ isIntersecting: true }]);
    });

    await waitFor(() => expect(screen.getByText("Ep100.und.srt")).toBeInTheDocument());
    // Still the first page's rows too — the page appended rather than replaced.
    expect(screen.getByText("Ep0.und.srt")).toBeInTheDocument();
  });

  it("loads nothing while the sentinel is out of view", async () => {
    /* The negative half of the test above. Without it, a callback that called
     * loadMore() unconditionally would pass every other test here. */
    setupPaged({ total: 300, page: 100 });
    await waitFor(() => expect(watching()).toBe(true));
    const before = calls.filter(c => c.method === "GET").length;

    await act(async () => {
      observers.at(-1).cb([{ isIntersecting: false }]);
    });

    expect(calls.filter(c => c.method === "GET").length).toBe(before);
  });

  it("does not watch when the list is already complete", async () => {
    /* Armed against a list with nothing left to fetch, the sentinel is not
     * rendered and the observer has nothing to hold — but the guard is what
     * stops it being constructed at all, and a list that keeps asking for
     * pages past its end is the failure it prevents. */
    setupPaged({ total: 3, page: 100 });

    await waitFor(() => expect(screen.getByText("Ep0.und.srt")).toBeInTheDocument());
    expect(watching()).toBe(false);
  });

  it("re-arms after a page finishes loading", async () => {
    /* `loading` is in that effect's dependency array and the effect body never
     * reads it, so it reads as a stray dep that a tidy-up would remove —
     * exhaustive-deps is an error in this project and does not flag it either.
     * It is load-bearing. A real IntersectionObserver reports intersection
     * when it first observes an element and then only on CHANGES, so a
     * sentinel that is still in view after a page lands never fires again.
     * Re-running on the loading transition builds a fresh observer, which
     * reports the current state, and that is what keeps a long list paging
     * without the user scrolling further. */
    setupPaged({ total: 300, page: 100, holdAfter: 1 });
    await waitFor(() => expect(watching()).toBe(true));
    const armedFirst = observers.length;

    await act(async () => {
      observers.at(-1).cb([{ isIntersecting: true }]);
    });

    // The second page is still in flight, so this is the loading transition
    // itself rather than the list changing underneath it.
    await waitFor(() => expect(observers.length).toBeGreaterThan(armedFirst));
    expect(observers.at(-1).targets).toHaveLength(1);

    await act(async () => { pending.shift()(); });
    await waitFor(() => expect(screen.getByText("Ep100.und.srt")).toBeInTheDocument());
  });

  it("stops watching when the section unmounts", async () => {
    /* Without the disconnect, the observer outlives the component it was
     * built for and keeps a reference to its callback — which closes over
     * loadMore, and through it the hook's state. */
    const { unmount } = setupPaged({ total: 300, page: 100 });
    await waitFor(() => expect(watching()).toBe(true));

    unmount();

    expect(watching()).toBe(false);
  });
});

describe("SubtitleLanguageReviewSection — the setting behind the list", () => {
  it("names Fix Undefined Subtitle Language Tags as a chip", async () => {
    setup();
    await waitFor(() => expect(listFetches()).toBe(1));

    expect(screen.getByText("Fix Undefined Subtitle Language Tags").style.whiteSpace).toBe("nowrap");
  });
});

describe("AudioLanguageReviewSection — what the blurb says the list holds", () => {
  /* The list's GET only, answered with the rows given: these tests read the
   * text around the list, not what its buttons send. */
  const setupAudio = (items) => {
    calls = [];
    global.fetch = vi.fn(async (url, options = {}) => {
      calls.push({ url: String(url), method: options.method || "GET" });
      return {
        ok: true,
        json: async () => ({ total: items.length, items: structuredClone(items),
          languages: items.length ? [{ language: "und", count: items.length }] : [] }),
      };
    });
    return render(
      <ThemeProvider>
      <AudioLanguageReviewSection api={API} reviewRefreshKey={0}
                                  answers={NO_ANSWERS} setAnswers={() => {}} />
      </ThemeProvider>,
    );
  };

  /* One of each kind of row the list holds: an untagged track, and a
   * kept track tagged with a language the user does not keep. */
  const AUDIO_ITEMS = [
    { id: 21, file_id: 9, filename: "Film.mkv", path: "/m/Film.mkv",
      stream_index: 1, detected_language: "und" },
    { id: 22, file_id: 10, filename: "Show.mkv", path: "/m/Show.mkv",
      stream_index: 1, detected_language: "dut" },
  ];

  it("names Fix Undefined Audio Language Tags and Keep Audio Languages as chips", async () => {
    setupAudio(AUDIO_ITEMS);
    await waitFor(() => expect(listFetches()).toBe(1));

    expect(screen.getByText("Fix Undefined Audio Language Tags").style.whiteSpace).toBe("nowrap");
    expect(screen.getByText("Keep Audio Languages").style.whiteSpace).toBe("nowrap");
  });

  it("says the list holds untagged tracks as well as wrongly tagged ones", async () => {
    setupAudio(AUDIO_ITEMS);
    await waitFor(() => expect(listFetches()).toBe(1));

    const text = document.body.textContent;
    expect(text).toContain("an untagged track, flagged by Fix Undefined Audio Language Tags");
    expect(text).toContain("a track tagged with another language");
  });

  it("names both kinds of row in its empty message", async () => {
    setupAudio([]);

    expect(await screen.findByText("No untagged or mismatched audio found ✓")).toBeInTheDocument();
  });
});
