/**
 * LanguageReviewSection — resolving flagged language tags.
 *
 * WHAT THIS PAGE GETS WRONG QUIETLY
 * ---------------------------------
 * A file can have several undefined subtitle tracks, each extracted to its
 * own .srt carrying the language in its filename. Answering is therefore
 * per TRACK, while ignoring is per FILE — "stop asking me about this one"
 * is a decision about the file. Those two go to the same button bar over
 * the same selection, so it is easy for one of them to send the other's
 * ids and for nothing to look wrong: the request succeeds, the list
 * refreshes, and either one track was silenced when the whole file should
 * have been, or a whole file was renamed when one track was meant.
 *
 * The component had no tests at all, which is how it acquired a selection
 * keyed on file_id while the rows it rendered were per track.
 *
 * Verified by mutation, 11 applied, 11 killed:
 *
 *   • Apply sending file ids instead of flag ids        → killed
 *   • Selection keyed on the file, so two tracks of one
 *     file could not be told apart                       → killed
 *   • Ignore sending flag ids, silencing one track       → killed
 *   • Grouping collapsing every file into one            → killed
 *   • Grouping keyed on adjacency, so one file split in two → killed
 *   • Confirm counting tracks instead of files           → killed
 *   • Apply counting files instead of tracks             → killed
 *   • The confirm label replaced wholesale               → killed
 *   • The apply label replaced wholesale                 → killed
 *   • The confirm button naming the wrong unit           → killed
 *   • Permanence dropped from the explanation            → killed
 *
 * This header read "4 applied, 4 killed" above a list of FIVE. The list is
 * taken as authoritative and the six below were added to it; the original
 * five were NOT re-run, because reconstructing each from its one-line
 * description would risk writing a different mutant and reporting it as
 * verification of the old one.
 *
 * The first four of the six are re-runs of the pre-existing baseline, not
 * new ground: all four already died before this change. They were run
 * again AFTER the labels moved, because updating the assertions that named
 * the old strings is exactly where coverage gets dropped without anyone
 * noticing. They still die.
 *
 * An earlier run of that same suite reported 4/4 against a component with
 * no tests: `vitest run <path>` exits non-zero when it finds no test
 * files, which reads as every mutation dying. The numbers below are from
 * the suite that actually exists.
 *
 * Two tests pin the setting names this section shows: the dry-run toast
 * marks Dry Run Mode, so the toast draws it as a chip, and the subtitle
 * blurb names Fix Undefined Subtitle Language Tags as one. Each, unmarked,
 * survived the unchanged 830-test suite and is killed by its own test.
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
 *
 * The toast that says how many extracted subtitles an answer removed
 * (Subtitle Language Review deletes one answered in a language Keep
 * Subtitle Languages does not keep): never shown survived the unchanged
 * 841-test suite and is killed by the removed-subtitles test. The backend
 * half is recorded in tests/test_answered_sidecar_removal.py.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SubtitleLanguageReviewSection } from "../SubtitleLanguageReviewSection";
import { AudioLanguageReviewSection } from "../AudioLanguageReviewSection";
import { ThemeProvider } from "../../../theme";

const API = "http://backend";

/* One file, three undefined subtitles — the reported shape. */
const ITEMS = [
  { id: 11, file_id: 7, filename: "Show.mkv", path: "/m/Show.mkv",
    stream_index: 2, detected_language: "und",
    extracted_path: "/m/Show.und.forced.srt" },
{ id: 12, file_id: 7, filename: "Show.mkv", path: "/m/Show.mkv",
  stream_index: 3, detected_language: "und",
  extracted_path: "/m/Show.und.dub.srt" },
{ id: 13, file_id: 7, filename: "Show.mkv", path: "/m/Show.mkv",
  stream_index: 4, detected_language: "und",
  extracted_path: "/m/Show.und.sdh.srt" },
];

let calls;
/** Toast calls made during a test, as [message, tone] pairs. */
let toasts;

const setup = (items = ITEMS, reviewRefreshKey = 0,
               postJson = { applied: 1, ignored: 1 }) => {
  calls = [];
  toasts = [];
  global.fetch = vi.fn(async (url, options = {}) => {
    calls.push({ url: String(url), method: options.method || "GET",
      body: options.body });
    if ((options.method || "GET") !== "GET") {
      return { ok: true, json: async () => postJson };
    }
    return {
      ok: true,
      json: async () => ({ total: items.length, items,
        languages: [{ language: "und", count: items.length }] }),
    };
  });

  return render(
    <ThemeProvider>
    <SubtitleLanguageReviewSection api={API}
                                   toast={(msg, tone) => toasts.push([msg, tone])}
                                   reviewRefreshKey={reviewRefreshKey} />
    </ThemeProvider>,
  );
};

/** GET requests issued so far — one per list fetch. */
const listFetches = () => calls.filter(c => c.method === "GET").length;

const bodyOf = (fragment) =>
JSON.parse(calls.find(c => c.url.includes(fragment) && c.method === "POST").body);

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
    if ((options.method || "GET") !== "GET") {
      return { ok: true, json: async () => ({ applied: 1, ignored: 1 }) };
    }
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
    <SubtitleLanguageReviewSection api={API} toast={vi.fn()} reviewRefreshKey={0} />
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
    expect(screen.getByText("Show.und.dub.srt")).toBeTruthy();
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

describe("applying", () => {
  it("sends the selected flag ids", async () => {
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[2]);            // the dub track, flag 12
    // Cleared first: the field is pre-filled, so typing appends and the
    // request goes out with "engeng".
    await user.clear(screen.getByPlaceholderText(/eng/i));
    await user.type(screen.getByPlaceholderText(/eng/i), "eng");
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));

    await waitFor(() => expect(calls.some(c => c.url.includes("/apply"))).toBe(true));
    expect(bodyOf("/apply")).toEqual({ flag_ids: [12], target_language: "eng" });
  });

  it("answers only the tracks that were selected", async () => {
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
    await user.click(boxes[3]);
    // Cleared first: the field is pre-filled, so typing appends and the
    // request goes out with "engeng".
    await user.clear(screen.getByPlaceholderText(/eng/i));
    await user.type(screen.getByPlaceholderText(/eng/i), "eng");
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));

    await waitFor(() => expect(calls.some(c => c.url.includes("/apply"))).toBe(true));
    expect(bodyOf("/apply").flag_ids.sort()).toEqual([11, 13]);
  });

  /* Mutation on the two toast tests below, 4 applied 4 killed. They pin the
   * dry-run branch rather than showing it was once exposed, since the branch
   * is new — but the success toast itself WAS unprotected before them:
   * deleting it outright passed all 490 tests.
   *
   *   • The success toast deleted                  → killed
   *   • The message ternary collapsed to success    → killed
   *   • The tone ternary collapsed to success       → killed
   *   • `preview` inverted                          → killed
   *
   * And 3 more on the nothing-to-do branch, 3 killed: the branch removed,
   * the branch firing regardless of errors, and the success branch disabled
   * so that everything fell through to it. Those pin new code; the baseline
   * for that one is that the zero case produced no toast at all against the
   * unchanged component, which is what the test failure said.
   */

  const applyOne = async () => {
    const user = userEvent.setup();
    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));
    /* Settles on the refresh rather than on a toast arriving. The case below
     * where nothing was left to answer is precisely the one that used to
     * produce no toast at all, so waiting for one would hang instead of
     * failing with something readable. The handler toasts before bumping the
     * refresh key, so a second list fetch means every toast decision has
     * already been made. */
    await waitFor(() => expect(listFetches()).toBe(2));
  };

  it("says nothing changed when the backend reports a dry run", async () => {
    /* The endpoint keeps the flag rows in this mode, so the answered row is
     * still on screen when the list refreshes. Reporting it as a success
     * beside a row that has not moved reads as a failure, and it is not one:
     * the choice is recorded and lands as soon as the mode is off. */
    setup(ITEMS, 0, { applied: 1, errors: [], dry_run: true });

    await applyOne();

    const [message, tone] = toasts[0];
    expect(message).toMatch(/dry run/i);
    expect(message).toMatch(/no files changed/i);
    // The theme carries a `preview` tone for dry-run output, in its own
    // colour, rather than this borrowing the success green.
    expect(tone).toBe("preview");
  });

  it("names Dry Run Mode in that message as a setting", async () => {
    /* Marked, so the toast draws it as a chip (SettingText). */
    setup(ITEMS, 0, { applied: 1, errors: [], dry_run: true });

    await applyOne();

    expect(toasts[0][0]).toBe(
      "Dry run — no files changed. ENG saved for 1 file, applied once ⟦Dry Run Mode⟧ is off");
  });

  it("reports a real apply as a success", async () => {
    /* The positive control. Without it the test above would pass against a
     * component that called everything a dry run. */
    setup(ITEMS, 0, { applied: 1, errors: [], dry_run: false });

    await applyOne();

    const [message, tone] = toasts[0];
    expect(message).toBe("Set subtitle language to ENG on 1 file");
    expect(tone).toBe("success");
  });

  it("says so when there was nothing left to answer", async () => {
    /* Both toasts were gated: the success one on applied > 0, the error one
     * on a non-empty errors list. A response of applied 0 with no errors
     * satisfied neither, so the click produced silence — the same silence as
     * a click that failed to register. It is a real response and it means
     * something specific: every track selected had already been answered,
     * usually from another tab or another device. The rows then vanish on
     * the refresh, which without a word looks like the action half-worked. */
    setup(ITEMS, 0, { applied: 0, errors: [] });

    await applyOne();

    expect(toasts).toHaveLength(1);
    const [message, tone] = toasts[0];
    expect(message).toMatch(/already been answered/i);
    expect(tone).toBe("neutral");
  });

  it("says a choice for a file being processed is saved, not that it failed", async () => {
    /* The backend saves the choice and applies it once the file's job
     * finishes. It used to report the file among the errors, which turned
     * into a red "not updated" toast for a choice that had been kept. Nor is
     * it "already answered": that message is for a click that found nothing. */
    setup(ITEMS, 0, { applied: 0, errors: [], deferred: [7] });

    await applyOne();

    expect(toasts).toHaveLength(1);
    const [message, tone] = toasts[0];
    expect(message).toBe("ENG saved for 1 file being processed — applied once its job finishes");
    expect(tone).toBe("neutral");
  });

  it("reports applied and deferred files side by side", async () => {
    setup(ITEMS, 0, { applied: 2, errors: [], deferred: [7, 8] });

    await applyOne();

    expect(toasts).toEqual([
      ["Set subtitle language to ENG on 2 files", "success"],
      ["ENG saved for 2 files being processed — applied once their jobs finish", "neutral"],
    ]);
  });

  it("says how many extracted subtitles the answer removed", async () => {
    /* An extracted subtitle answered in a language Keep Subtitle Languages
     * does not keep is deleted, not renamed. The success line counts files
     * answered and says nothing of a deletion, so the reply's list gets a
     * line of its own, naming the setting that decided it. */
    setup(ITEMS, 0, { applied: 2, errors: [], removed: ["/m/A.und.srt", "/m/B.und.srt"] });

    await applyOne();

    expect(toasts).toEqual([
      ["Set subtitle language to ENG on 2 files", "success"],
      ["Removed 2 subtitle files answered in a language ⟦Keep Subtitle Languages⟧ does not keep",
       "neutral"],
    ]);
  });

  it("does not add the nothing-to-do message when something failed", async () => {
    /* applied 0 with errors is a different story and already has its own
     * toast. Two messages for one click would be worse than the silence. */
    setup(ITEMS, 0, { applied: 0, errors: [{ file_id: 7, error: "unreadable" }] });

    await applyOne();

    expect(toasts).toHaveLength(1);
    expect(toasts[0][0]).not.toMatch(/already been answered/i);
  });
});

describe("ignoring", () => {
  /* Mutation on the button count, 4 applied 4 killed: the count removed
   * entirely (which survived before this test existed, against all 494),
   * the label reverted to selected.size, the request sending flag ids, and
   * the dedup dropped from the shared derivation. The last two are caught by
   * the existing ignore tests as well, which is the point of deriving the
   * list once — the label and the request now fail together.
   *
   * And 5 on the toast, 5 killed: each of the three new branches removed in
   * turn, the preview tone reduced to neutral, and the ordinary branch
   * removed. Each dies to exactly one test, which is what four branches
   * saying four different things should look like. */

  const TWO_FILES = [
    ITEMS[0],
    { id: 21, file_id: 8, filename: "Other.mkv", path: "/m/Other.mkv",
      stream_index: 2, detected_language: "und",
      extracted_path: "/m/Other.und.srt" },
  ];

  /** Select every track, click CONFIRM CORRECT, and settle on the refresh. */
  const ignoreAll = async (count) => {
    const user = userEvent.setup();
    const boxes = await screen.findAllByRole("checkbox");
    for (let n = 1; n <= count; n += 1) await user.click(boxes[n]);
    await user.click(screen.getByRole("button", { name: /CONFIRM CORRECT/ }));
    await waitFor(() => expect(listFetches()).toBe(2));
  };

  it("says nothing was marked when the backend reports a dry run", async () => {
    /* Ignoring is gated by Dry Run Mode because it cannot be undone, and that
     * mode ships ON, so this is a fresh install's default state. The endpoint
     * marks nothing and returns 0 — reporting that as "Ignoring 0 files —
     * they won't be flagged again" states the opposite of what happened. */
    setup(ITEMS, 0, { ignored: 0, dry_run: true });

    await ignoreAll(3);

    const [message, tone] = toasts[0];
    expect(message).toMatch(/dry run/i);
    expect(message).toMatch(/would stop being flagged/i);
    expect(tone).toBe("preview");
  });

  it("says nothing was ignored when no file could be found", async () => {
    /* A real run returning 0 now means something specific: not one id
     * resolved to a file, because the endpoint marks every file it finds.
     * "Ignoring 0 files — they won't be flagged again" promised a suppression
     * that did not happen to files that are not there. */
    setup(ITEMS, 0, { ignored: 0 });

    await ignoreAll(3);

    expect(toasts).toHaveLength(1);
    expect(toasts[0][0]).toMatch(/nothing to ignore/i);
    expect(toasts[0][0]).not.toMatch(/won't be flagged/i);
  });

  it("says how many of the selection it managed when some were gone", async () => {
    /* The shortfall used to reach a console.warn and nothing else, so the
     * user was told all of them were handled. */
    setup(TWO_FILES, 0, { ignored: 1 });

    await ignoreAll(2);

    expect(toasts[0][0]).toMatch(/1 of 2/);
  });

  it("reports a complete ignore plainly", async () => {
    /* The positive control: without it the three above would pass against a
     * component that never gave the ordinary answer. */
    setup(ITEMS, 0, { ignored: 1 });

    await ignoreAll(3);

    expect(toasts[0]).toEqual([
      "Ignoring 1 file — they won't be flagged again", "neutral",
    ]);
  });

  it("says that confirming lasts until the file is replaced or asked again", async () => {
    /* CONFIRM CORRECT was labelled IGNORE, which reads as "dismiss" or "not
     * now". It is neither: it sets the ignored column, deletes every flag
     * row for the file, and the scanner then refuses to create new ones for
     * a file already marked — so apply_language can never run for that file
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
     * tagged und. Confirming is a per-file decision — ignoreSelected reduces
     * the selected tracks to their files before sending, and the endpoint
     * counts files — so a label reading (3) beside a toast reading
     * "Ignoring 1 file" describes two different units for one click.
     *
     * SET LANGUAGE keeps the track count on purpose: applying really is
     * per-track, and that button sends the flag ids untouched.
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

  it("sends file ids, not flag ids", async () => {
    /**
     * Ignore is a per-file decision. Sending the selected flag ids would
     * silence one track and leave the rest of the file still asking —
     * and the request would succeed, so nothing would look wrong until
     * the same file came back on the next scan.
     */
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
    await user.click(screen.getByRole("button", { name: /CONFIRM CORRECT/ }));

    await waitFor(() => expect(calls.some(c => c.url.includes("/ignore"))).toBe(true));
    expect(bodyOf("/ignore")).toEqual({ file_ids: [7] });
  });

  it("collapses several selected tracks of one file to a single id", async () => {
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
    await user.click(boxes[2]);
    await user.click(screen.getByRole("button", { name: /CONFIRM CORRECT/ }));

    await waitFor(() => expect(calls.some(c => c.url.includes("/ignore"))).toBe(true));
    expect(bodyOf("/ignore")).toEqual({ file_ids: [7] });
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

    expect(bodyOf("ignore").file_ids).toEqual([7]);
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
      <SubtitleLanguageReviewSection api={API} toast={vi.fn()} reviewRefreshKey={0} />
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
  /* Two independent signals are combined into one key for the shared hook:
   * `refreshKey` is local and bumped after this section's own Apply/Ignore,
   * while `reviewRefreshKey` arrives from the WebSocket layer when a scan, a
   * webhook-queued file or a finished job may have written new flag rows.
   *
   * Neither had a test. This file was passing `refreshKey={0}` — not a prop
   * this component takes — so it was spread through and dropped, and the
   * suite would not have noticed either half of the key being deleted.
   *
   * Mutation, 3 applied against the suite before these tests, 3 survived:
   *
   *   • reviewRefreshKey dropped from the combined key → killed
   *   • The local refreshKey dropped from it           → killed
   *   • The `reviewRefreshKey = 0` default removed     → EQUIVALENT
   *
   * The default is unkillable because omitting the prop yields a combined key
   * of "undefined:0", which is every bit as stable as "0:0" — nothing reads
   * the value, only whether it changed. It is defensive rather than
   * load-bearing, and the only caller passes the prop. */

  it("refetches the list when the external refresh key changes", async () => {
    /* Without this signal a scan can surface twenty new mismatches while the
     * section keeps showing whatever it fetched on mount, until the page is
     * navigated away from and back. */
    const { rerender } = setup();
    await waitFor(() => expect(listFetches()).toBe(1));

    rerender(
      <ThemeProvider>
      <SubtitleLanguageReviewSection api={API} toast={vi.fn()} reviewRefreshKey={1} />
      </ThemeProvider>,
    );

    await waitFor(() => expect(listFetches()).toBe(2));
  });

  it("refetches the list after applying a language", async () => {
    /* The local half of the same key. The answered rows are deleted server
     * side, so a list that does not refetch keeps offering tracks whose
     * question has already been settled. */
    setup();
    const user = userEvent.setup();

    const boxes = await screen.findAllByRole("checkbox");
    await waitFor(() => expect(listFetches()).toBe(1));
    await user.click(boxes[1]);
    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/i }));

    await waitFor(() => expect(listFetches()).toBe(2));
  });
});


describe("the ticks across refreshes", () => {
  /* The ticks went on every change of the combined key, and half of that key
   * is reviewRefreshKey: bumped by every finished job, queued file and
   * finished scan. On a busy queue every finished job unticked whatever the
   * user was in the middle of choosing. They now go only when the user
   * changes what the list is of — the search, the language filter — or
   * after this section's own Set Language or Confirm Correct. A tick whose
   * track has left the list stays in the selection and is neither counted
   * nor sent.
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
   * has gone (the third). Two more are equivalent: the early returns in
   * applyLanguage and ignoreSelected counting every tick. Each handler is
   * reached only from its button, and the button is disabled in exactly the
   * case the early return is for.
   *
   * A second mock rather than a change to setup(): setup() serves the same
   * list to every request, and these need the list to change between two
   * fetches, the way it does when a job resolves a track the user ticked. */
  const setupLists = (lists, postJson = { applied: 1, ignored: 1 }) => {
    calls = [];
    toasts = [];
    let gets = 0;
    global.fetch = vi.fn(async (url, options = {}) => {
      calls.push({ url: String(url), method: options.method || "GET",
        body: options.body });
      if ((options.method || "GET") !== "GET") {
        return { ok: true, json: async () => postJson };
      }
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
      <SubtitleLanguageReviewSection api={API}
                                     toast={(msg, tone) => toasts.push([msg, tone])}
                                     reviewRefreshKey={key} />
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

  it("sends only the ticked tracks still listed after a refresh", async () => {
    /* The tick outlives the refresh but its track need not: answered in
     * another tab, or resolved by the job that just finished. Sending it
     * would answer a question that is no longer on screen. */
    const { refreshFromOutside } = setupLists([ITEMS, [ITEMS[0], ITEMS[1]]]);
    const user = userEvent.setup();
    await screen.findAllByRole("checkbox");
    await user.click(trackBoxes()[0]);   // flag 11
    await user.click(trackBoxes()[2]);   // flag 13, about to go

    refreshFromOutside(1);
    await waitFor(() => expect(trackBoxes()).toHaveLength(2));

    const apply = screen.getByRole("button", { name: /SET LANGUAGE/ });
    expect(apply.textContent).toMatch(/\(1 track\)/);
    await user.click(apply);
    await waitFor(() => expect(calls.some(c => c.url.includes("/apply"))).toBe(true));
    expect(bodyOf("/apply").flag_ids).toEqual([11]);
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

    await user.selectOptions(screen.getByRole("combobox"), "und");
    await waitFor(() => expect(listFetches()).toBe(2));

    await waitFor(() => expect(ticked()).toEqual([false, false, false]));
  });

  it("clears the ticks after its own Set Language, even where the tracks stay listed", async () => {
    /* In dry run the endpoint keeps the flag rows, so the answered track is
     * still on screen once the list has refreshed. Its tick has done its
     * job, and leaving it would invite sending the same answer twice. */
    setupLists([ITEMS], { applied: 1, errors: [], dry_run: true });
    const user = userEvent.setup();
    await screen.findAllByRole("checkbox");
    await user.click(trackBoxes()[1]);   // flag 12

    await user.click(screen.getByRole("button", { name: /SET LANGUAGE/ }));
    await waitFor(() => expect(listFetches()).toBe(2));

    await waitFor(() => expect(ticked()).toEqual([false, false, false]));
  });
});


describe("the language code box", () => {
  /* A free-text box with placeholder "eng" and no pattern. Whatever was typed
   * was sent, saved as the override, written into the extracted subtitle's
   * filename and set as the track's language in the file — which is what Plex
   * reads. The backend refuses a bad code now, but a 400 surfaces here as
   * "Failed to set subtitle language on 1 file", which says nothing about
   * why, so the box has to say it before the request goes out.
   *
   * Mutation, 4 applied 4 killed: the validity check dropped from the
   * button's disabled condition, the pattern loosened to search, the hint
   * shown whenever the code is invalid including empty, and the hint removed. */

  const selectOne = async (user) => {
    const boxes = await screen.findAllByRole("checkbox");
    await user.click(boxes[1]);
  };

  /* The box is pre-filled with "eng", so typing appends. Without the clear,
   * "english" becomes "engenglish" — still invalid, so the refusal tests
   * passed while exercising a different string than the one they name, and
   * the acceptance tests produced "engeng" and failed. */
  const enterCode = async (user, code) => {
    const box = await screen.findByPlaceholderText("eng");
    await user.clear(box);
    if (code) await user.type(box, code);
  };

  it("will not send a code that is not one", async () => {
    setup();
    const user = userEvent.setup();
    await selectOne(user);

    await enterCode(user, "english");

    expect(screen.getByRole("button", { name: /SET LANGUAGE/ })).toBeDisabled();
  });

  it.each([["eng"], ["en"], ["cym"]])("allows %s", async (code) => {
    /* The check is on shape, not membership: a code no table knows is still
     * a code. The server stores each as ISO 639-2/B (app/core/langcodes.py),
     * so en is saved as eng and cym, Welsh's other three-letter code, as wel. */
    setup();
    const user = userEvent.setup();
    await selectOne(user);

    await enterCode(user, code);

    expect(screen.getByRole("button", { name: /SET LANGUAGE/ })).toBeEnabled();
  });

  it("says why the button is dead", async () => {
    /* A disabled control with no explanation is the thing this is meant to
     * avoid — the user would be left retyping a code that is already right
     * as far as they can tell. */
    setup();
    const user = userEvent.setup();

    await enterCode(user, "en-GB");

    expect(screen.getByText(/2- or 3-letter/i)).toBeTruthy();
  });

  it("stays quiet for the default value and for an emptied box", async () => {
    /* The box ships holding "eng", which is valid, and clearing it is how a
     * user starts typing another code — neither is a mistake. Scolding
     * someone mid-keystroke is worse than saying nothing. */
    setup();
    const user = userEvent.setup();

    await screen.findByPlaceholderText("eng");
    expect(screen.queryByText(/2- or 3-letter/i)).toBeNull();

    await enterCode(user, "");

    expect(screen.queryByText(/2- or 3-letter/i)).toBeNull();
    // Empty is not valid either, so the button is still dead — just quietly.
    expect(screen.getByRole("button", { name: /SET LANGUAGE/ })).toBeDisabled();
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
      <SubtitleLanguageReviewSection api={API} toast={vi.fn()} reviewRefreshKey={0} />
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
    await user.selectOptions(screen.getByRole("combobox"), "und");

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
    await user.selectOptions(screen.getByRole("combobox"), "und");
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
      <AudioLanguageReviewSection api={API} toast={() => {}} reviewRefreshKey={0} />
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
