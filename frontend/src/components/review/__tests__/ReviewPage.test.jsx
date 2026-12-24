/**
 * The review page: cards in, one Apply out.
 *
 * Nothing is written while a person is choosing. Answers, per-file
 * exceptions and skips are staged here and sent together, so what these
 * tests pin is what Apply carries, what the button claims it carries, and
 * what the summary says came back.
 *
 * The old page resolved one item at a time and its tests went with it. Every
 * mutation below survived the suite as it stood before these were written:
 *
 *   • answers sent by slot rather than by each file's stream numbers
 *   • a file's own exception ignored, or applied to every file
 *   • skipped cards left out of the request
 *   • a card with an unanswered track sent anyway
 *   • the button counting cards instead of files, or dropping the skipped count
 *   • the summary counting what was sent rather than what came back
 *   • the outcome line derived on the page instead of from the preview
 *
 * This list used to end with "staged answers surviving a refresh". Nothing
 * here tested that: deleting the reset left the whole suite green. The
 * behaviour has since been reversed on purpose, and what now pins it is the
 * refresh block at the end of this file.
 *
 * And, added later, each of these survived the suite of its day:
 *
 *   • every outcome called an answer, skips included
 *   • a skip counted from the request, so one the server refused was
 *     still called skipped
 *   • the skipped count dropped when some files were also answered
 *   • a request of only skips summarised as "0 files answered"
 *
 * Those four lived because the apply mocks answered body.files alone. The
 * endpoint returns an outcome for every skip as well, with the same fields
 * as an answer — which is the whole of the bug — so a mock without them
 * could not show it. Both mocks below now answer skips the way it does.
 *
 * And, when a refresh stopped dropping the cards past the first page, four
 * more, each surviving all 799 frontend tests first, all killed by the
 * tests under "a refresh with more than one page loaded":
 *
 *   • a refresh asking for the first page alone again
 *   • the reload not capped at the endpoint's 200
 *   • the number of cards loaded never recorded, so a reload asks for one page
 *   • no floor of one page, so the first load asks for none
 *
 * The last lived because every other mock here serves the same cards
 * whatever limit is asked for.
 */
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ReviewPage } from "../ReviewPage";
import CHOICES from "../../settings/__tests__/fixtures/languageChoices.json";

const API = "http://x";

/* Two files whose tracks sit at different stream numbers: the card's slots
 * are shared, the numbers behind them are not. */
const GROUP = {
  key: "g1",
  heading: "Show / Season 1",
  directory: "/media/tv/Show/Season 1",
  file_count: 2,
  font_attachments: 17,
  tracks: [
    { codec: "ass", language: "jpn", is_forced: false, reason: "styled", title: "Signs" },
    { codec: "hdmv_pgs_subtitle", language: "eng", is_forced: false, reason: "image", title: null },
  ],
  files: [
    { file_id: 1, filename: "ep01.mkv", path: "/media/tv/Show/Season 1/ep01.mkv", streams: [2, 3] },
    { file_id: 2, filename: "ep02.mkv", path: "/media/tv/Show/Season 1/ep02.mkv", streams: [4, 5] },
  ],
};

const SECOND = { ...GROUP, key: "g2", heading: "Other / Season 2", file_count: 1,
                 files: [{ file_id: 3, filename: "x.mkv", path: "/x.mkv", streams: [2, 3] }] };

let posted;
let toast;

function mockApi({ groups = [GROUP], applyBody = null, applyOk = true,
                   previewContainer = "mp4", currentContainer = "mkv",
                   blockedBeyondSubtitles = false,
                   // Per file, for cards whose files do not all end the same way.
                   previewPerFile = null, languagesOk = true } = {}) {
  posted = [];
  toast = vi.fn();
  global.fetch = vi.fn(async (url, opts = {}) => {
    const u = String(url);
    if (opts.method === "POST") {
      posted.push({ url: u, body: JSON.parse(opts.body) });
      if (u.includes("/review/preview")) {
        return { ok: true, json: async () => ({
          outcomes: JSON.parse(opts.body).files.map(f => ({
            file_id: f.file_id,
            current_container: currentContainer,
            target_container: previewContainer,
            will_process: true, still_in_review: false,
            blocked_beyond_subtitles: blockedBeyondSubtitles,
            ...(previewPerFile?.[f.file_id] || {}),
          })),
          errors: [],
        }) };
      }
      return {
        ok: applyOk,
        /* As /review/apply answers: one outcome per file, skipped ones
         * included and indistinguishable by their fields. */
        json: async () => applyBody
          ?? { outcomes: [
                 ...JSON.parse(opts.body).files.map(f => ({ file_id: f.file_id })),
                 ...JSON.parse(opts.body).skips.map(id => ({ file_id: id })),
               ],
               errors: [] },
      };
    }
    if (u.includes("/review/groups")) {
      return { ok: true, json: async () => ({
        groups, total_groups: groups.length,
        total_files: groups.reduce((n, g) => n + g.file_count, 0),
      }) };
    }
    if (u.endsWith("/api/settings/languages")) {
      return { ok: languagesOk, status: languagesOk ? 200 : 500, json: async () => CHOICES };
    }
    return { ok: true, json: async () => ({ items: [], total: 0, files: [], languages: [] }) };
  });
}

class FakeObserver {
  observe() {}
  disconnect() {}
}

beforeEach(() => {
  vi.stubGlobal("IntersectionObserver", FakeObserver);
});

const show = () => render(<ReviewPage api={API} toast={toast} onReviewResolved={() => {}} />);

/**
 * Answer both tracks of the FIRST card.
 *
 * By index rather than by the last match: the cards render in order, so the
 * first two Deletes are this card's two tracks and the later ones belong to
 * whatever card comes next.
 */
async function answerCard(user) {
  await screen.findByText("Show / Season 1");
  const deletes = () => screen.getAllByRole("button", { name: "Delete" });
  await user.click(deletes()[0]);
  await user.click(deletes()[1]);
}

const applyButton = () => screen.getByRole("button", { name: /^Apply/ });
const applyButtonOrNull = () => screen.queryByRole("button", { name: /^Appl/ });
const applyRequest = () => posted.find(p => p.url.includes("/review/apply"))?.body;

/* Finding things by what they are called rather than where they fall.
 *
 * An indexed query — the third Delete on the page — moves whenever a card
 * gains a control or another card arrives above it, and the test then
 * clicks something else and fails for a reason that has nothing to do with
 * what it tests. These find the card by its heading, the row by its track's
 * name, and the button by its label. Both test cards share their tracks, so
 * a track name alone is never enough: everything is looked up inside a card.
 */

/* The card under a heading: the smallest element holding the heading and
 * the card's Show files button ("Hide files" once pressed). Not the Skip
 * button: that sits in a header row beside the heading, and the smallest
 * element holding both is that row, without the tracks. */
function card(heading) {
  let el = screen.getByText(heading);
  while (el && !within(el).queryByRole("button", { name: /^(Show|Hide) files/ })) {
    el = el.parentElement;
  }
  if (!el) throw new Error(`No card under "${heading}"`);
  return el;
}

/* A card's own answer for one track. The card's track rows render before
 * its file list, so the first row with the track's name is the card's even
 * when a file below has been opened and shows the same names. */
async function choose(user, heading, track, choice) {
  const row = within(card(heading)).getAllByText(track)[0].parentElement;
  await user.click(within(row).getByRole("button", { name: choice }));
}

/* Both of a card's tracks given the same answer. */
async function chooseAll(user, heading, choice) {
  await screen.findByText(heading);
  for (const track of ["Signs", "Track 2"]) await choose(user, heading, track, choice);
}

/* One file's own answer for one track, opening the card's file list and the
 * file's row as needed. Looked up inside the file's row, so the card's rows
 * of the same names are never in reach. */
async function chooseForFile(user, heading, filename, track, choice) {
  const name = new RegExp(filename.replace(/\./g, "\\."));
  if (!within(card(heading)).queryByRole("button", { name })) {
    await user.click(within(card(heading)).getByRole("button", { name: /^Show files/ }));
  }
  const fileRow = within(card(heading)).getByRole("button", { name }).parentElement;
  if (!within(fileRow).queryByText(track)) {
    await user.click(within(fileRow).getByRole("button", { name }));
  }
  const row = within(fileRow).getByText(track).parentElement;
  await user.click(within(row).getByRole("button", { name: choice }));
}

describe("what Apply carries", () => {
  it("sends each file's own stream numbers, not the card's slots", async () => {
    const user = userEvent.setup();
    mockApi();
    show();

    await answerCard(user);
    await user.click(applyButton());

    await waitFor(() => expect(applyRequest()).toBeTruthy());
    expect(applyRequest().files).toEqual([
      { file_id: 1, answers: { 2: "remove", 3: "remove" } },
      { file_id: 2, answers: { 4: "remove", 5: "remove" } },
    ]);
  });

  it("sends a file's own answer only for that file", async () => {
    const user = userEvent.setup();
    mockApi();
    show();

    await answerCard(user);
    await user.click(screen.getByRole("button", { name: /Show files/ }));
    await user.click(screen.getByRole("button", { name: /ep02.mkv/ }));
    await user.click(screen.getAllByRole("button", { name: "Keep" }).at(-1));
    await user.click(applyButton());

    await waitFor(() => expect(applyRequest()).toBeTruthy());
    expect(applyRequest().files).toEqual([
      { file_id: 1, answers: { 2: "remove", 3: "remove" } },
      { file_id: 2, answers: { 4: "remove", 5: "keep" } },
    ]);
  });

  it("sends skipped cards as skips, and leaves undecided ones out", async () => {
    const user = userEvent.setup();
    mockApi({ groups: [GROUP, SECOND] });
    show();

    await screen.findByText("Other / Season 2");
    // The first card is skipped; the second is left half-answered.
    await user.click(screen.getAllByRole("button", { name: "Skip" })[0]);
    await user.click(screen.getAllByRole("button", { name: "Keep" }).at(0));
    await user.click(applyButton());

    await waitFor(() => expect(applyRequest()).toBeTruthy());
    expect(applyRequest()).toEqual({ files: [], skips: [1, 2] });
  });
});

describe("what the page says", () => {
  it("counts files, not cards, and names the skipped ones separately", async () => {
    const user = userEvent.setup();
    mockApi({ groups: [GROUP, SECOND] });
    show();

    await answerCard(user);
    expect(applyButton()).toHaveTextContent("Apply: 2 decided");

    await user.click(screen.getAllByRole("button", { name: "Skip" })[1]);
    expect(applyButton()).toHaveTextContent("Apply: 2 decided, 1 skipped");
  });

  it("calls skipped files skipped, not answered", async () => {
    const user = userEvent.setup();
    mockApi({ groups: [GROUP] });
    show();

    await screen.findByText("Show / Season 1");
    await user.click(screen.getByRole("button", { name: "Skip" }));
    expect(applyButton()).toHaveTextContent("Apply: 0 decided, 2 skipped");
    await user.click(applyButton());

    await waitFor(() => expect(toast).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith("2 files skipped", "success");
  });

  it("names answered and skipped files separately", async () => {
    const user = userEvent.setup();
    mockApi({ groups: [GROUP, SECOND] });
    show();

    await answerCard(user);
    await user.click(screen.getAllByRole("button", { name: "Skip" })[1]);
    await user.click(applyButton());

    await waitFor(() => expect(toast).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith("2 files answered, 1 skipped", "success");
  });

  it("does not call a skip the server refused skipped", async () => {
    // The file was answered or rescanned elsewhere first. What the server
    // did is one skip and one refusal, not two skips.
    const user = userEvent.setup();
    mockApi({ groups: [GROUP],
              applyBody: { outcomes: [{ file_id: 1 }],
                           errors: [{ file_id: 2, error: "No file waiting in review" }] } });
    show();

    await screen.findByText("Show / Season 1");
    await user.click(screen.getByRole("button", { name: "Skip" }));
    await user.click(applyButton());

    await waitFor(() => expect(toast).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith("1 file skipped, 1 could not be", "warning");
  });

  it("offers nothing to apply until something is staged", async () => {
    mockApi();
    show();

    await screen.findByText("Show / Season 1");
    expect(screen.queryByRole("button", { name: /^Apply/ })).toBeNull();
  });

  it("summarises what came back, not what was sent", async () => {
    const user = userEvent.setup();
    mockApi({ applyBody: { outcomes: [{ file_id: 1 }],
                           errors: [{ file_id: 2, error: "tracks changed" }] } });
    show();

    await answerCard(user);
    await user.click(applyButton());

    await waitFor(() => expect(toast).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith("1 file answered, 1 could not be", "warning");
  });

  it("says so when the whole call fails", async () => {
    const user = userEvent.setup();
    mockApi({ applyOk: false, applyBody: { detail: "nope" } });
    show();

    await answerCard(user);
    await user.click(applyButton());

    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith("Could not apply these decisions", "error"));
  });
});

describe("the outcome line", () => {
  it("shows what the server worked out for the staged answers", async () => {
    const user = userEvent.setup();
    mockApi();
    show();

    await answerCard(user);

    expect(await screen.findByText("Converts to MP4, 2 deleted")).toBeInTheDocument();
    const preview = posted.find(p => p.url.includes("/review/preview"));
    expect(preview.body.files).toEqual([
      { file_id: 1, answers: { 2: "remove", 3: "remove" } },
      { file_id: 2, answers: { 4: "remove", 5: "remove" } },
    ]);
  });

  it("says what the server said, not what the answers suggest", async () => {
    const user = userEvent.setup();
    // Deleting both tracks looks like a conversion, and something else about
    // these files - their audio, or the container they are already in -
    // means it is not. Only the engine knows that.
    mockApi({ previewContainer: "mkv" });
    show();

    await answerCard(user);

    expect(await screen.findByText("Stays MKV, 2 deleted")).toBeInTheDocument();
  });

  it("takes the line down when a later preview fails", async () => {
    const user = userEvent.setup();
    mockApi();
    show();

    await answerCard(user);
    expect(await screen.findByText("Converts to MP4, 2 deleted")).toBeInTheDocument();

    // The answers change and the server cannot be reached. The line on screen
    // describes the answers from before: leaving it up is a sentence about a
    // decision nobody is making any more.
    const previous = global.fetch;
    global.fetch = vi.fn(async (url, opts) =>
      String(url).includes("/review/preview")
        ? Promise.reject(new Error("network"))
        : previous(url, opts));
    await user.click(screen.getAllByRole("button", { name: "Keep" })[0]);

    await waitFor(() =>
      expect(screen.queryByText("Converts to MP4, 2 deleted")).toBeNull());
  });

  it("offers the conversion only when the kept tracks are what hold the file", async () => {
    const user = userEvent.setup();
    mockApi({ previewContainer: "mkv" });
    show();

    await screen.findByText("Show / Season 1");
    // Keep the styled track, delete the bitmap one.
    await user.click(screen.getAllByRole("button", { name: "Keep" })[0]);
    await user.click(screen.getAllByRole("button", { name: "Delete" })[1]);

    expect(await screen.findByText(
      "Stays MKV, 1 kept, 1 deleted — delete the kept tracks and it converts to MP4",
    )).toBeInTheDocument();
  });

  it("says so when the file stays MKV whatever is chosen", async () => {
    const user = userEvent.setup();
    // Its audio or video is what holds it, so no answer on this card moves it.
    mockApi({ previewContainer: "mkv", blockedBeyondSubtitles: true });
    show();

    await screen.findByText("Show / Season 1");
    await user.click(screen.getAllByRole("button", { name: "Keep" })[0]);
    await user.click(screen.getAllByRole("button", { name: "Delete" })[1]);

    expect(await screen.findByText(
      "Stays MKV, 1 kept, 1 deleted — it stays MKV whatever you choose here",
    )).toBeInTheDocument();
  });

  it("promises no conversion when nothing is kept and it still stays MKV", async () => {
    const user = userEvent.setup();
    mockApi({ previewContainer: "mkv" });
    show();

    await answerCard(user);

    // Deleting everything and still not converting means the reason is not on
    // this card, so there is nothing to offer deleting.
    expect(await screen.findByText("Stays MKV, 2 deleted")).toBeInTheDocument();
  });

  it("does not call an MP4 that stays an MP4 a conversion", async () => {
    const user = userEvent.setup();
    mockApi({ currentContainer: "mp4", previewContainer: "mp4" });
    show();

    await answerCard(user);

    expect(await screen.findByText("Stays MP4, 2 deleted")).toBeInTheDocument();
  });

  it("counts a file that is already MP4 as staying, not converting", async () => {
    const user = userEvent.setup();
    mockApi({ previewPerFile: {
      1: { current_container: "mp4", target_container: "mp4" },
      2: { current_container: "mkv", target_container: "mp4" },
    } });
    show();

    await answerCard(user);

    expect(await screen.findByText(
      "Converts 1 of 2 to MP4, 2 deleted. The other 1 stay as they are.",
    )).toBeInTheDocument();
  });

  it("says which of a mixed card's files cannot move whatever is chosen", async () => {
    const user = userEvent.setup();
    mockApi({ previewPerFile: {
      1: { current_container: "mkv", target_container: "mkv",
           blocked_beyond_subtitles: true },
      2: { current_container: "mkv", target_container: "mp4" },
    } });
    show();

    await answerCard(user);

    expect(await screen.findByText(
      "Converts 1 of 2 to MP4, 2 deleted. The other 1 stay as they are "
      + "whatever you choose here.",
    )).toBeInTheDocument();
  });

  /* A file the preview still holds in review. Its decision describes no
   * container, so the line must not describe one: it read "Stays MKV, 2
   * deleted" when nothing would be deleted or done. Each mutation below
   * survived the whole suite before these existed:
   *
   *   • still_in_review ignored
   *   • a mixed card's line counting the files still in review
   *   • no line of its own for a card whose files all need review again
   *   • several files spoken of as one, and one as several
   */
  it("says a file still needs review rather than what happens to it", async () => {
    const user = userEvent.setup();
    const held = { still_in_review: true, will_process: false, target_container: null };
    mockApi({ previewPerFile: { 1: held, 2: held } });
    show();

    await answerCard(user);

    expect(await screen.findByText(
      "All 2 still need review after these answers: there is something else to ask about them",
    )).toBeInTheDocument();
    expect(screen.queryByText(/Stays MKV/)).toBeNull();
  });

  it("says it of one file as one", async () => {
    const user = userEvent.setup();
    mockApi({ groups: [{ ...GROUP, file_count: 1, files: [GROUP.files[0]] }],
              previewPerFile: {
                1: { still_in_review: true, will_process: false, target_container: null },
              } });
    show();

    await answerCard(user);

    expect(await screen.findByText(
      "Still needs review after these answers: there is something else to ask about it",
    )).toBeInTheDocument();
  });

  it("describes the other files of a card from those alone", async () => {
    const user = userEvent.setup();
    mockApi({ previewPerFile: {
      1: { still_in_review: true, will_process: false, target_container: null },
    } });
    show();

    await answerCard(user);

    expect(await screen.findByText(
      "1 of 2 files still need review after these answers. "
      + "The others: Converts to MP4, 2 deleted",
    )).toBeInTheDocument();
  });

  it("shows no line at all when the preview cannot be had", async () => {
    const user = userEvent.setup();
    mockApi();
    const realFetch = global.fetch;
    global.fetch = vi.fn(async (url, opts) =>
      String(url).includes("/review/preview")
        ? Promise.reject(new Error("network"))
        : realFetch(url, opts));
    show();

    await answerCard(user);

    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining("/review/preview"), expect.anything()));
    expect(screen.queryByText(/Converts/)).toBeNull();
    expect(screen.queryByText(/Stays MKV/)).toBeNull();
  });
});

/**
 * Paging when the list moves between two loads.
 *
 * Cards arrive a page at a time, and the list can change in between: a card
 * answered in another tab shifts everything after it, and /review/apply
 * broadcasts nothing, so this page is not told. The next page can then open
 * on a card already shown.
 *
 * A card's key is its identity now (the server's folder and flagged tracks),
 * so a repeat is the same question and is dropped — shown twice, its files
 * went twice on Apply. Dropping it means the cards on screen no longer count
 * the server's offset, so paging advances by what each response carried.
 *
 * Each mutation below survived the whole suite before these existed:
 *
 *   • a repeated card appended again
 *   • the next page asked for at the number of cards on screen, which asks
 *     for the same offset forever once one is dropped
 *   • "more to load" judged by the cards on screen, which never reaches the
 *     total once one is dropped, and keeps asking past the end
 */
describe("paging while the list moves", () => {
  /* The sentinel is in view: every observe() reports it immediately, the way
   * a real IntersectionObserver does for a target already on screen. */
  class VisibleObserver {
    constructor(callback) { this.callback = callback; }
    observe() { this.callback([{ isIntersecting: true }]); }
    disconnect() {}
  }

  const A = { ...GROUP, key: "card-a" };
  const C = { ...SECOND, key: "card-c" };

  /* Three cards in all. The page at offset 1 opens on A again, as it would
   * after a card ahead of it was answered elsewhere. */
  function mockPages(pages = { 0: [A], 1: [A], 2: [C] }, total = 3) {
    const offsets = [];
    posted = [];
    toast = vi.fn();
    global.fetch = vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes("/review/groups")) {
        const offset = Number(new URL(u).searchParams.get("offset"));
        offsets.push(offset);
        return { ok: true, json: async () => ({
          groups: pages[offset] || [], total_groups: total, total_files: total,
        }) };
      }
      if (opts.method === "POST") {
        const body = JSON.parse(opts.body);
        posted.push({ url: u, body });
        return { ok: true, json: async () => ({
          outcomes: [
            ...(body.files || []).map(f => ({ file_id: f.file_id })),
            ...(body.skips || []).map(id => ({ file_id: id })),
          ],
          errors: [],
        }) };
      }
      return { ok: true, json: async () => ({ items: [], total: 0, files: [], languages: [] }) };
    });
    return offsets;
  }

  /* Long enough for a runaway loader to ask several more times. */
  const settle = () => new Promise(resolve => setTimeout(resolve, 50));

  it("shows a repeated card once and stops at the end of the list", async () => {
    vi.stubGlobal("IntersectionObserver", VisibleObserver);
    const offsets = mockPages();
    show();

    await screen.findByText(C.heading);
    await settle();

    expect(screen.getAllByText(A.heading)).toHaveLength(1);
    expect(offsets).toEqual([0, 1, 2]);
  });

  it("sends a repeated card's files once", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("IntersectionObserver", VisibleObserver);
    mockPages();
    show();

    await screen.findByText(C.heading);
    await answerCard(user);
    await user.click(applyButton());

    await waitFor(() => expect(applyRequest()).toBeDefined());
    expect(applyRequest().files.map(f => f.file_id)).toEqual([1, 2]);
  });
});

/**
 * A refresh while choices are staged.
 *
 * reviewRefreshKey is bumped whenever a job finishes or a file is queued, so
 * on a busy queue it moves every minute or so while someone is working
 * through the cards. Staging used to be dropped on every bump, which erased
 * every choice not yet applied. It is kept now, and these pin what keeping it
 * means: the choice follows the card by its key, the stream numbers come from
 * the card as last loaded, and a card that did not come back is not sent.
 *
 * Each mutation below survived the whole suite before these existed:
 *
 *   • staging dropped on a refresh again
 *   • a first-page load appended to the old list instead of replacing it,
 *     which keeps the card as it was before the refresh — old stream
 *     numbers, old files, and cards that have gone
 *   • staging kept after Apply
 */
describe("a refresh while choices are staged", () => {
  /* The page as it is at each load: the nth request for the first page gets
   * loads[n], and the last entry repeats. */
  function mockLoads(loads, { applyBody = null } = {}) {
    posted = [];
    toast = vi.fn();
    let n = 0;
    global.fetch = vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes("/review/groups")) {
        const groups = loads[Math.min(n++, loads.length - 1)];
        return { ok: true, json: async () => ({
          groups, total_groups: groups.length,
          total_files: groups.reduce((t, g) => t + g.file_count, 0),
        }) };
      }
      if (opts.method === "POST") {
        const body = JSON.parse(opts.body);
        posted.push({ url: u, body });
        if (u.includes("/review/preview")) {
          return { ok: true, json: async () => ({ outcomes: [], errors: [] }) };
        }
        return { ok: true, json: async () => applyBody ?? {
          outcomes: [
            ...body.files.map(f => ({ file_id: f.file_id })),
            ...body.skips.map(id => ({ file_id: id })),
          ],
          errors: [],
        } };
      }
      return { ok: true, json: async () => ({ items: [], total: 0, files: [], languages: [] }) };
    });
    return () => n;
  }

  const page = key =>
    <ReviewPage api={API} toast={toast} onReviewResolved={() => {}} reviewRefreshKey={key} />;

  /* Bump the key the way a finished job does, and wait for the reload to
   * land rather than for the old page to still be on screen. */
  async function refresh(rerender, loadsSoFar, heading) {
    const before = loadsSoFar();
    rerender(page(1));
    await waitFor(() => expect(loadsSoFar()).toBe(before + 1));
    await screen.findByText(heading);
  }

  it("keeps a choice when the same card comes back", async () => {
    const user = userEvent.setup();
    const loads = mockLoads([[GROUP]]);
    const { rerender } = render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await refresh(rerender, loads, GROUP.heading);

    expect(applyButton()).toHaveTextContent("Apply: 2 decided");
    await user.click(applyButton());
    await waitFor(() => expect(applyRequest()).toBeDefined());
    expect(applyRequest().files).toEqual([
      { file_id: 1, answers: { 2: "remove", 3: "remove" } },
      { file_id: 2, answers: { 4: "remove", 5: "remove" } },
    ]);
  });

  it("sends a file re-probed since the choice its new stream numbers", async () => {
    const user = userEvent.setup();
    const reprobed = { ...GROUP, files: [
      GROUP.files[0],
      { ...GROUP.files[1], streams: [6, 7] },
    ] };
    const loads = mockLoads([[GROUP], [reprobed]]);
    const { rerender } = render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await refresh(rerender, loads, GROUP.heading);
    await user.click(applyButton());

    await waitFor(() => expect(applyRequest()).toBeDefined());
    expect(applyRequest().files).toEqual([
      { file_id: 1, answers: { 2: "remove", 3: "remove" } },
      { file_id: 2, answers: { 6: "remove", 7: "remove" } },
    ]);
  });

  it("neither counts nor sends a card that did not come back", async () => {
    // Both cards answered; the first was then answered in another tab.
    const user = userEvent.setup();
    const loads = mockLoads([[GROUP, SECOND], [SECOND]]);
    const { rerender } = render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await chooseAll(user, SECOND.heading, "Delete");
    expect(applyButton()).toHaveTextContent("Apply: 3 decided");

    await refresh(rerender, loads, SECOND.heading);
    await waitFor(() => expect(screen.queryByText(GROUP.heading)).toBeNull());

    expect(applyButton()).toHaveTextContent("Apply: 1 decided");
    await user.click(applyButton());
    await waitFor(() => expect(applyRequest()).toBeDefined());
    expect(applyRequest().files.map(f => f.file_id)).toEqual([3]);
  });

  it("gives a file that joined the card since the choice the card's answer", async () => {
    // A new episode with the same tracks in the same folder is the same
    // question, so it is answered with the card. Its own stream numbers.
    const user = userEvent.setup();
    const joined = { ...GROUP, file_count: 3, files: [
      ...GROUP.files,
      { file_id: 4, filename: "ep03.mkv", path: "/media/tv/Show/Season 1/ep03.mkv",
        streams: [8, 9] },
    ] };
    const loads = mockLoads([[GROUP], [joined]]);
    const { rerender } = render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await refresh(rerender, loads, GROUP.heading);
    await waitFor(() => expect(applyButton()).toHaveTextContent("Apply: 3 decided"));

    await user.click(applyButton());
    await waitFor(() => expect(applyRequest()).toBeDefined());
    expect(applyRequest().files).toContainEqual(
      { file_id: 4, answers: { 8: "remove", 9: "remove" } });
  });

  it("clears what it sent once Apply is done", async () => {
    // The server refused both files, so the card is still waiting when the
    // page reloads. It comes back unanswered: the choice was made and sent,
    // and carrying it into the next Apply would send it twice.
    const user = userEvent.setup();
    mockLoads([[GROUP]], { applyBody: { outcomes: [], errors: [
      { file_id: 1, error: "tracks changed" }, { file_id: 2, error: "tracks changed" },
    ] } });
    render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await user.click(applyButton());

    await waitFor(() => expect(toast).toHaveBeenCalled());
    await screen.findByText(GROUP.heading);
    expect(screen.queryByRole("button", { name: /^Apply/ })).toBeNull();
  });
});

/**
 * Which cards are previewed.
 *
 * A card's outcome line is worked out by the engine, one run per file, so
 * the page asks only when the line could have changed: the card's answers
 * are not the ones last sent, or its files are not. Its files means which
 * ones, their stream numbers, and each file's size and mtime — a file
 * replaced at the same path keeps its card and its streams, and only those
 * two say it is not the file that was previewed.
 *
 * Each mutation below survived the whole suite before these existed:
 *
 *   • every decided card previewed on every change
 *   • what was sent recorded when the effect ran rather than when the
 *     request went out
 *   • a card's files left out of deciding whether to preview it
 *   • every line dropped on a refresh
 *   • a failed preview remembered as sent, so never asked again
 *   • size, or mtime, left out of what counts as the card's files
 *   • the line of a card whose files changed left up until the new one came
 */
describe("which cards are previewed", () => {
  const LINE = "Converts to MP4, 2 deleted";

  /* The first-page loads in order (the last repeats), and every preview
   * request recorded as the file ids it carried. mode: "ok" answers,
   * "fail" rejects, "hang" never answers. */
  function mockPreviews(loads, { mode = "ok" } = {}) {
    posted = [];
    toast = vi.fn();
    const state = { mode, previews: [], loads: 0 };
    global.fetch = vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes("/review/groups")) {
        /* A fresh copy per load, as parsed JSON is. Handing back the same
         * objects lets React skip the update on a refresh, and a test of
         * what a refresh re-previews then passes without one happening. */
        const groups = structuredClone(loads[Math.min(state.loads++, loads.length - 1)]);
        return { ok: true, json: async () => ({
          groups, total_groups: groups.length,
          total_files: groups.reduce((t, g) => t + g.file_count, 0),
        }) };
      }
      if (u.includes("/review/preview")) {
        const body = JSON.parse(opts.body);
        state.previews.push(body.files.map(f => f.file_id));
        if (state.mode === "fail") throw new Error("network");
        if (state.mode === "hang") return new Promise(() => {});
        return { ok: true, json: async () => ({
          outcomes: body.files.map(f => ({
            file_id: f.file_id, current_container: "mkv", target_container: "mp4",
            will_process: true, still_in_review: false, blocked_beyond_subtitles: false,
          })),
          errors: [],
        }) };
      }
      return { ok: true, json: async () => ({ items: [], total: 0, files: [], languages: [] }) };
    });
    return state;
  }

  const page = key =>
    <ReviewPage api={API} toast={toast} onReviewResolved={() => {}} reviewRefreshKey={key} />;

  /* Longer than the debounce, so anything the page was going to send has
   * gone by the time this returns. Inside act, because the previews it lets
   * through update the page. */
  const quiet = () => act(() => new Promise(resolve => setTimeout(resolve, 400)));


  async function refresh(rerender, state, heading) {
    const before = state.loads;
    rerender(page(1));
    await waitFor(() => expect(state.loads).toBe(before + 1));
    await screen.findByText(heading);
  }

  it("previews only the card a click changed", async () => {
    const user = userEvent.setup();
    const state = mockPreviews([[GROUP, SECOND]]);
    render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await waitFor(() => expect(state.previews).toEqual([[1, 2]]));
    await chooseAll(user, SECOND.heading, "Delete");
    await waitFor(() => expect(state.previews).toEqual([[1, 2], [3]]));

    await choose(user, SECOND.heading, "Signs", "Keep");
    await quiet();
    expect(state.previews).toEqual([[1, 2], [3], [3]]);
  });

  it("previews both of two cards answered inside the debounce", async () => {
    const user = userEvent.setup();
    const state = mockPreviews([[GROUP, SECOND]]);
    render(page(0));

    await screen.findByText(SECOND.heading);
    await choose(user, GROUP.heading, "Signs", "Delete");
    await choose(user, SECOND.heading, "Signs", "Delete");
    // Each click below completes a card, the second well inside 250ms.
    await choose(user, GROUP.heading, "Track 2", "Delete");
    await choose(user, SECOND.heading, "Track 2", "Delete");
    await quiet();

    expect(state.previews).toContainEqual([1, 2]);
    expect(state.previews).toContainEqual([3]);
  });

  it("sends nothing and keeps the line when a refresh brings the same cards", async () => {
    const user = userEvent.setup();
    const state = mockPreviews([[GROUP]]);
    const { rerender } = render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await screen.findByText(LINE);
    await refresh(rerender, state, GROUP.heading);
    await quiet();

    expect(state.previews).toEqual([[1, 2]]);
    expect(screen.getByText(LINE)).toBeInTheDocument();
  });

  it("previews a card again with a file that joined it", async () => {
    const user = userEvent.setup();
    const joined = { ...GROUP, file_count: 3, files: [
      ...GROUP.files,
      { file_id: 4, filename: "ep03.mkv", path: "/media/tv/Show/Season 1/ep03.mkv",
        streams: [8, 9] },
    ] };
    const state = mockPreviews([[GROUP], [joined]]);
    const { rerender } = render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await waitFor(() => expect(state.previews).toEqual([[1, 2]]));
    await refresh(rerender, state, GROUP.heading);

    await waitFor(() => expect(state.previews).toEqual([[1, 2], [1, 2, 4]]));
  });

  it("takes a card's line down as soon as its files change", async () => {
    // The new preview never arrives: the old line is about files the card
    // no longer has, so it goes without waiting for its replacement.
    const user = userEvent.setup();
    const joined = { ...GROUP, file_count: 3, files: [
      ...GROUP.files,
      { file_id: 4, filename: "ep03.mkv", path: "/x/ep03.mkv", streams: [8, 9] },
    ] };
    const state = mockPreviews([[GROUP], [joined]]);
    const { rerender } = render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await screen.findByText(LINE);
    state.mode = "hang";
    await refresh(rerender, state, GROUP.heading);

    await waitFor(() => expect(screen.queryByText(LINE)).toBeNull());
  });

  it("asks again, on the next change, for a card whose preview failed", async () => {
    const user = userEvent.setup();
    const state = mockPreviews([[GROUP, SECOND]], { mode: "fail" });
    render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await waitFor(() => expect(state.previews).toEqual([[1, 2]]));
    state.mode = "ok";
    await chooseAll(user, SECOND.heading, "Delete");

    await waitFor(() => expect(state.previews.slice(1)).toContainEqual([1, 2]));
    // Both cards now have their line, the one that failed included.
    await waitFor(() => expect(screen.getAllByText(LINE)).toHaveLength(2));
  });

  it.each([
    ["size", { size: 5_000_000 }],
    ["mtime", { mtime: 1_700_000_000 }],
  ])("previews a card again when a file's %s changed under the same streams", async (_what, change) => {
    // Replaced at the same path with the same subtitle layout: same card,
    // same stream numbers, different file.
    const user = userEvent.setup();
    const replaced = { ...GROUP, files: [
      GROUP.files[0], { ...GROUP.files[1], ...change },
    ] };
    const state = mockPreviews([[GROUP], [replaced]]);
    const { rerender } = render(page(0));

    await chooseAll(user, GROUP.heading, "Delete");
    await waitFor(() => expect(state.previews).toEqual([[1, 2]]));
    await refresh(rerender, state, GROUP.heading);

    await waitFor(() => expect(state.previews).toEqual([[1, 2], [1, 2]]));
  });
});

/**
 * Previews that land late.
 *
 * A response can outlive its question. It is used only if its card has not
 * changed since it was sent: not re-answered, not given new files, not
 * applied. A card whose answers change still keeps its current line until
 * the new one arrives — what goes is a response that is out of date by the
 * time it lands.
 *
 * Each mutation below survived the whole suite before these existed:
 *
 *   • a late response used without checking its card
 *   • a late failure used without checking its card
 *   • a card's last preview still counted as current after the card changed
 *   • records kept through Apply
 *   • a card changed mid-batch still sent
 */
describe("previews that land late", () => {
  const DELETED = "Converts to MP4, 2 deleted";
  const STAYS = /^Stays MKV/;

  /* Every preview waits until the test releases it: resolve(target) answers
   * with that container for every file, fail() rejects. Arrival order is
   * then whatever the test says, not whatever the timers make it. */
  function mockHeld(loads, { applyBody } = {}) {
    posted = [];
    toast = vi.fn();
    const state = { requests: [], loads: 0 };
    global.fetch = vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes("/review/groups")) {
        const groups = structuredClone(loads[Math.min(state.loads++, loads.length - 1)]);
        return { ok: true, json: async () => ({
          groups, total_groups: groups.length,
          total_files: groups.reduce((t, g) => t + g.file_count, 0),
        }) };
      }
      const body = JSON.parse(opts.body);
      if (u.includes("/review/preview")) {
        return new Promise((resolve, reject) => state.requests.push({
          ids: body.files.map(f => f.file_id),
          choices: Object.values(body.files[0].answers),
          resolve: target => resolve({ ok: true, json: async () => ({
            outcomes: body.files.map(f => ({
              file_id: f.file_id, current_container: "mkv", target_container: target,
              will_process: true, still_in_review: false, blocked_beyond_subtitles: false,
            })),
            errors: [],
          }) }),
          fail: () => reject(new Error("network")),
        }));
      }
      posted.push({ url: u, body });
      return { ok: true, json: async () => applyBody };
    });
    return state;
  }

  const page = key =>
    <ReviewPage api={API} toast={toast} onReviewResolved={() => {}} reviewRefreshKey={key} />;
  const release = fn => act(async () => { fn(); });
  const quiet = () => act(() => new Promise(resolve => setTimeout(resolve, 400)));
  const answerBoth = (user, choice) => chooseAll(user, GROUP.heading, choice);

  it("does not let a slow preview for answers since changed replace the newer line", async () => {
    const user = userEvent.setup();
    const state = mockHeld([[GROUP]]);
    render(page(0));
    await screen.findByText(GROUP.heading);

    await answerBoth(user, "Keep");
    await waitFor(() => expect(state.requests).toHaveLength(1));
    await answerBoth(user, "Delete");
    await waitFor(() => expect(state.requests).toHaveLength(2));

    await release(() => state.requests[1].resolve("mp4"));
    await screen.findByText(DELETED);
    await release(() => state.requests[0].resolve("mkv"));

    expect(screen.getByText(DELETED)).toBeInTheDocument();
    expect(screen.queryByText(STAYS)).toBeNull();
  });

  it("does not let a slow failure for answers since changed take the newer line down", async () => {
    const user = userEvent.setup();
    const state = mockHeld([[GROUP]]);
    vi.spyOn(console, "error").mockImplementation(() => {});
    render(page(0));
    await screen.findByText(GROUP.heading);

    await answerBoth(user, "Keep");
    await waitFor(() => expect(state.requests).toHaveLength(1));
    await answerBoth(user, "Delete");
    await waitFor(() => expect(state.requests).toHaveLength(2));

    await release(() => state.requests[1].resolve("mp4"));
    await screen.findByText(DELETED);
    await release(() => state.requests[0].fail());

    expect(screen.getByText(DELETED)).toBeInTheDocument();
    console.error.mockRestore();
  });

  it("drops a preview for answers since changed that lands before the new one is sent", async () => {
    // Inside the debounce the new request has not gone out yet, so nothing
    // has replaced the old one's record except the change itself.
    const user = userEvent.setup();
    const state = mockHeld([[GROUP]]);
    render(page(0));
    await screen.findByText(GROUP.heading);

    await answerBoth(user, "Keep");
    await waitFor(() => expect(state.requests).toHaveLength(1));
    await answerBoth(user, "Delete");
    await release(() => state.requests[0].resolve("mkv"));
    await quiet();

    expect(state.requests).toHaveLength(2);   // the new one went out, still held
    expect(screen.queryByText(STAYS)).toBeNull();
  });

  it("does not put back the line of a card whose files changed", async () => {
    // A preview for the card's old files is in flight when a refresh brings
    // a new file. The line comes down at once and stays down.
    const user = userEvent.setup();
    const joined = { ...GROUP, file_count: 3, files: [
      ...GROUP.files,
      { file_id: 4, filename: "ep03.mkv", path: "/x/ep03.mkv", streams: [8, 9] },
    ] };
    const state = mockHeld([[GROUP], [joined]]);
    const { rerender } = render(page(0));
    await screen.findByText(GROUP.heading);

    await answerBoth(user, "Delete");
    await waitFor(() => expect(state.requests).toHaveLength(1));
    await release(() => state.requests[0].resolve("mp4"));
    await screen.findByText(DELETED);
    await choose(user, GROUP.heading, "Signs", "Keep");
    await waitFor(() => expect(state.requests).toHaveLength(2));   // old files, held

    rerender(page(1));
    await waitFor(() => expect(screen.queryByText(DELETED)).toBeNull());
    await release(() => state.requests[1].resolve("mkv"));
    await quiet();

    expect(state.requests.at(-1).ids).toEqual([1, 2, 4]);         // new files, held
    expect(screen.queryByText(STAYS)).toBeNull();
  });

  it("does not put a line under a card left with no answers by Apply", async () => {
    // The server refused both files, so the card is still on the page after
    // Apply, unanswered. The preview sent before Apply then lands.
    const user = userEvent.setup();
    const state = mockHeld([[GROUP]], { applyBody: { outcomes: [], errors: [
      { file_id: 1, error: "tracks changed" }, { file_id: 2, error: "tracks changed" },
    ] } });
    render(page(0));
    await screen.findByText(GROUP.heading);

    await answerBoth(user, "Delete");
    await waitFor(() => expect(state.requests).toHaveLength(1));
    await user.click(applyButton());
    await waitFor(() => expect(toast).toHaveBeenCalled());
    await waitFor(() => expect(state.loads).toBe(2));
    await release(() => state.requests[0].resolve("mp4"));

    expect(screen.queryByText(DELETED)).toBeNull();
  });

  it("does not send a card that changed while earlier ones in its batch were waiting", async () => {
    // Both cards answered inside one debounce: one batch, sent in turn. The
    // second card is changed while the first card's preview is held.
    const user = userEvent.setup();
    const state = mockHeld([[GROUP, SECOND]]);
    render(page(0));
    await screen.findByText(SECOND.heading);

    await choose(user, GROUP.heading, "Signs", "Delete");
    await choose(user, SECOND.heading, "Signs", "Delete");
    await choose(user, GROUP.heading, "Track 2", "Delete");
    await choose(user, SECOND.heading, "Track 2", "Delete");
    await waitFor(() => expect(state.requests).toHaveLength(1));
    expect(state.requests[0].ids).toEqual([1, 2]);

    await choose(user, SECOND.heading, "Signs", "Keep");                      // second card changes
    await waitFor(() => expect(state.requests).toHaveLength(2));
    await release(() => state.requests[0].resolve("mp4"));
    await quiet();

    const second = state.requests.filter(r => r.ids[0] === 3).map(r => r.choices);
    expect(second).toEqual([["keep", "remove"]]);
  });
});

/**
 * Page loads that a refresh has overtaken.
 *
 * A refresh starts a new list. Anything already in flight for the old one —
 * a later page the sentinel asked for, or an earlier refresh's first page —
 * is dropped when it lands: its cards, its offset, its totals, and its hold
 * on the loading flag.
 *
 * Each mutation below survived the whole suite before these existed:
 *
 *   • a load that a newer list overtook used anyway
 *   • a superseded load clearing the loading flag under the newer one
 *   • only later pages checked, so an older first page still replaced a
 *     newer one
 */
describe("page loads a refresh has overtaken", () => {
  class VisibleObserver {
    constructor(callback) { this.callback = callback; }
    observe() { this.callback([{ isIntersecting: true }]); }
    disconnect() {}
  }

  const THIRD = { ...SECOND, key: "g3", heading: "Third / Season 3",
                  files: [{ file_id: 5, filename: "y.mkv", path: "/y.mkv", streams: [2, 3] }] };

  /* Every request for cards waits until the test answers it, so which load
   * lands first is the test's choice. */
  function mockHeldPages() {
    const requests = [];
    global.fetch = vi.fn((url) => {
      const u = String(url);
      if (u.includes("/review/groups")) {
        const offset = Number(new URL(u).searchParams.get("offset"));
        return new Promise(resolve => requests.push({
          offset,
          answer: (groups, total) => resolve({ ok: true, json: async () => ({
            groups: structuredClone(groups), total_groups: total,
            total_files: groups.reduce((t, g) => t + g.file_count, 0),
          }) }),
        }));
      }
      return Promise.resolve({ ok: true, json: async () => ({ items: [], total: 0, files: [], languages: [] }) });
    });
    return requests;
  }

  const page = key => <ReviewPage api={API} reviewRefreshKey={key} />;
  const answer = (request, groups, total) => act(async () => { request.answer(groups, total); });
  const quiet = () => act(() => new Promise(resolve => setTimeout(resolve, 100)));

  it("does not add a page asked for before a refresh to the list after it", async () => {
    // The second page is in flight when a refresh lands. By then both cards
    // on the old list were answered elsewhere; only SECOND is waiting.
    vi.stubGlobal("IntersectionObserver", VisibleObserver);
    const requests = mockHeldPages();
    const { rerender } = render(page(0));

    await waitFor(() => expect(requests).toHaveLength(1));
    await answer(requests[0], [GROUP], 2);
    await waitFor(() => expect(requests).toHaveLength(2));          // offset 1, held
    expect(requests[1].offset).toBe(1);

    rerender(page(1));
    await waitFor(() => expect(requests).toHaveLength(3));          // offset 0, new list
    await answer(requests[2], [SECOND], 1);
    await screen.findByText(SECOND.heading);
    await answer(requests[1], [THIRD], 2);
    await quiet();

    expect(screen.queryByText(THIRD.heading)).toBeNull();
    expect(screen.queryByText(GROUP.heading)).toBeNull();
  });

  it("does not ask for more of the old list while the new one is loading", async () => {
    // The overtaken page lands first. The new first page is still loading,
    // so the sentinel must not take that as its cue to ask for the next page.
    vi.stubGlobal("IntersectionObserver", VisibleObserver);
    const requests = mockHeldPages();
    const { rerender } = render(page(0));

    await waitFor(() => expect(requests).toHaveLength(1));
    await answer(requests[0], [GROUP], 2);
    await waitFor(() => expect(requests).toHaveLength(2));          // offset 1, held

    rerender(page(1));
    await waitFor(() => expect(requests).toHaveLength(3));          // offset 0, held
    await answer(requests[1], [THIRD], 2);
    await quiet();

    expect(requests.map(r => r.offset)).toEqual([0, 1, 0]);
  });

  it("keeps the newer of two refreshes when the older lands last", async () => {
    const requests = mockHeldPages();
    const { rerender } = render(page(0));

    await waitFor(() => expect(requests).toHaveLength(1));
    await answer(requests[0], [GROUP], 1);
    await screen.findByText(GROUP.heading);

    rerender(page(1));
    await waitFor(() => expect(requests).toHaveLength(2));
    rerender(page(2));
    await waitFor(() => expect(requests).toHaveLength(3));
    await answer(requests[2], [THIRD], 1);
    await screen.findByText(THIRD.heading);
    await answer(requests[1], [SECOND], 1);
    await quiet();

    expect(screen.getByText(THIRD.heading)).toBeInTheDocument();
    expect(screen.queryByText(SECOND.heading)).toBeNull();
  });
});

/**
 * Answering file by file.
 *
 * A card is decided once every file has an answer for every track, its own
 * or the card's. Before, only the card's own row counted, so a card answered
 * entirely file by file showed every choice made and sent nothing.
 *
 * Mutation, 3 applied against the unchanged suite. One was already killed,
 * by "sends a file's own answer only for that file" above, and is recorded
 * here as covered rather than claimed below:
 *
 *   • only the card's row counted, as before         → killed below
 *   • any complete file enough, rather than every    → killed below
 *   • a file with answers of its own ignoring the
 *     card's for the tracks it has not set           → already covered
 */
describe("answering file by file", () => {
  /* Sets both of one file's tracks on the file itself. */
  async function answerFile(user, filename, first, second) {
    await chooseForFile(user, GROUP.heading, filename, "Signs", first);
    await chooseForFile(user, GROUP.heading, filename, "Track 2", second);
  }

  async function showFiles(user) {
    await screen.findByText(GROUP.heading);
    await user.click(screen.getByRole("button", { name: /Show files/ }));
  }

  it("counts a card whose every file was answered on its own", async () => {
    const user = userEvent.setup();
    mockApi();
    show();
    await showFiles(user);

    await answerFile(user, "ep01.mkv", "Delete", "Keep");
    await answerFile(user, "ep02.mkv", "Keep", "Delete");
    expect(applyButton()).toHaveTextContent("Apply: 2 decided");
    await user.click(applyButton());

    await waitFor(() => expect(applyRequest()).toBeTruthy());
    expect(applyRequest().files).toEqual([
      { file_id: 1, answers: { 2: "remove", 3: "keep" } },
      { file_id: 2, answers: { 4: "keep", 5: "remove" } },
    ]);
  });

  it("does not count it while any file is still unanswered", async () => {
    const user = userEvent.setup();
    mockApi();
    show();
    await showFiles(user);

    await answerFile(user, "ep01.mkv", "Delete", "Keep");

    expect(screen.queryByRole("button", { name: /^Apply/ })).toBeNull();
  });

  it("counts a track answered on the card and the rest file by file", async () => {
    // The card answers the first track for every file; each file answers
    // the second on its own.
    const user = userEvent.setup();
    mockApi();
    show();
    await showFiles(user);

    await choose(user, GROUP.heading, "Signs", "Delete");
    await chooseForFile(user, GROUP.heading, "ep01.mkv", "Track 2", "Keep");
    await chooseForFile(user, GROUP.heading, "ep02.mkv", "Track 2", "Delete");
    await user.click(applyButton());

    await waitFor(() => expect(applyRequest()).toBeTruthy());
    expect(applyRequest().files).toEqual([
      { file_id: 1, answers: { 2: "remove", 3: "keep" } },
      { file_id: 2, answers: { 4: "remove", 5: "remove" } },
    ]);
  });
});

/**
 * The outcome line for answers set on the files themselves.
 *
 * The line counted only the card's own row. Apply sends each file's own
 * answer where it has one, so a card answered file by file said nothing of
 * its answers, and a track kept on the card but deleted on every file was
 * still called kept, with advice to delete it. It now counts each track
 * once, from what every file will be sent; a track the files answer
 * differently is counted as differing.
 *
 * Mutation, 5 applied, 5 killed, each surviving the suite as it stood
 * (743 tests) first:
 *
 *   • only the card's row counted, as before          → all three
 *   • the hint judged from the card's row only        → all three
 *   • a file's own answer ignored where the card
 *     has one                                         → kept on the card only
 *   • a track answered differently counted under
 *     the first file's answer                         → differing
 *   • a keep among differing answers not offered
 *     the hint                                        → differing
 */
describe("the outcome line for answers set on files", () => {
  async function showFiles(user) {
    await screen.findByText(GROUP.heading);
    await user.click(screen.getByRole("button", { name: /Show files/ }));
  }

  it("counts a card answered file by file", async () => {
    const user = userEvent.setup();
    mockApi({ previewContainer: "mkv" });
    show();
    await showFiles(user);

    for (const file of ["ep01.mkv", "ep02.mkv"]) {
      await chooseForFile(user, GROUP.heading, file, "Signs", "Keep");
      await chooseForFile(user, GROUP.heading, file, "Track 2", "Delete");
    }

    expect(await screen.findByText(
      "Stays MKV, 1 kept, 1 deleted — delete the kept tracks and it converts to MP4",
    )).toBeInTheDocument();
  });

  it("does not call a track kept when every file deletes it", async () => {
    const user = userEvent.setup();
    mockApi({ previewContainer: "mkv" });
    show();
    await showFiles(user);

    await choose(user, GROUP.heading, "Signs", "Keep");
    await choose(user, GROUP.heading, "Track 2", "Delete");
    for (const file of ["ep01.mkv", "ep02.mkv"]) {
      await chooseForFile(user, GROUP.heading, file, "Signs", "Delete");
    }

    expect(await screen.findByText("Stays MKV, 2 deleted")).toBeInTheDocument();
  });

  it("says a track differs when the files answer it differently", async () => {
    const user = userEvent.setup();
    mockApi({ previewContainer: "mkv" });
    show();
    await showFiles(user);

    await choose(user, GROUP.heading, "Track 2", "Delete");
    await chooseForFile(user, GROUP.heading, "ep01.mkv", "Signs", "Keep");
    await chooseForFile(user, GROUP.heading, "ep02.mkv", "Signs", "Delete");

    // ep01 keeps a track, so deleting it is still what would convert it.
    expect(await screen.findByText(
      "Stays MKV, 1 deleted, 1 differs by file — delete the kept tracks and it "
      + "converts to MP4",
    )).toBeInTheDocument();
  });
});

/**
 * Files the preview refused.
 *
 * The preview checks each answer the way Apply will and reports the ones it
 * cannot carry out, so that a card can say so while it is still being
 * answered. The page dropped that half of the response, and a card with a
 * file refused described every file as fine until Apply said otherwise.
 *
 * Each mutation below survived the whole suite before these existed:
 *
 *   • the refusals ignored
 *   • a response that is not OK read as a result
 *   • the "of M" taken from the refusals rather than the card's files
 *   • the first refusal's reason put against the card's first file
 *   • the last refusal's reason given rather than the first
 *   • "(and N more)" never added
 *   • a reason's own full stop kept, so the sentence ends twice
 */
describe("files the preview refused", () => {
  const EP03 = { file_id: 4, filename: "ep03.mkv",
                 path: "/media/tv/Show/Season 1/ep03.mkv", streams: [8, 9] };
  const THREE = { ...GROUP, file_count: 3, files: [...GROUP.files, EP03] };

  /* Its own mock rather than an option on mockApi: that one answers every
   * preview with no refusals, and the tests above rely on it. Here the
   * preview refuses the files named in `refusals`, each with its own
   * reason, and answers the rest; `status` answers every preview with that
   * HTTP status for as long as it is set. */
  function mockRefusing({ groups = [GROUP], refusals = {} } = {}) {
    toast = vi.fn();
    const state = { status: 200, previews: 0 };
    global.fetch = vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes("/review/groups")) {
        return { ok: true, json: async () => ({
          groups: structuredClone(groups), total_groups: groups.length,
          total_files: groups.reduce((n, g) => n + g.file_count, 0),
        }) };
      }
      if (u.includes("/review/preview")) {
        state.previews += 1;
        if (state.status !== 200) {
          return { ok: false, status: state.status,
                   json: async () => ({ detail: "Too many files to preview at once" }) };
        }
        const files = JSON.parse(opts.body).files;
        return { ok: true, json: async () => ({
          outcomes: files.filter(f => !refusals[f.file_id]).map(f => ({
            file_id: f.file_id, current_container: "mkv", target_container: "mp4",
            will_process: true, still_in_review: false, blocked_beyond_subtitles: false,
          })),
          errors: files.filter(f => refusals[f.file_id])
            .map(f => ({ file_id: f.file_id, error: refusals[f.file_id] })),
        }) };
      }
      return { ok: true, json: async () => ({ items: [], total: 0, files: [], languages: [] }) };
    });
    return state;
  }

  const deleteBoth = user => chooseAll(user, GROUP.heading, "Delete");

  const page = key =>
    <ReviewPage api={API} toast={toast} onReviewResolved={() => {}} reviewRefreshKey={key} />;

  it("names the refused file and its reason, then the outcome for the rest", async () => {
    const user = userEvent.setup();
    mockRefusing({ refusals: {
      2: "Cannot extract stream 5: extracting it is what failed. Choose keep or remove.",
    } });
    render(page(0));

    await deleteBoth(user);

    expect(await screen.findByText(
      "1 of 2 files can't be answered as chosen: ep02.mkv: Cannot extract stream 5: "
      + "extracting it is what failed. Choose keep or remove. "
      + "The others: Converts to MP4, 2 deleted",
    )).toBeInTheDocument();
  });

  it("gives the first refusal against its own file and counts the rest", async () => {
    // Two refusals with different reasons, neither on the card's first file.
    const user = userEvent.setup();
    mockRefusing({ groups: [THREE], refusals: {
      2: "No such stream on this file: 5. It may have been re-probed since the page loaded.",
      4: "No file waiting in review — it may have been answered or re-scanned already",
    } });
    render(page(0));

    await deleteBoth(user);

    expect(await screen.findByText(
      "2 of 3 files can't be answered as chosen: ep02.mkv: No such stream on this file: 5. "
      + "It may have been re-probed since the page loaded (and 1 more). "
      + "The others: Converts to MP4, 2 deleted",
    )).toBeInTheDocument();
  });

  it("says none can be when every file was refused", async () => {
    const user = userEvent.setup();
    // The endpoint's own wording, dash and all.
    const changed = "The tracks flagged for this file have changed since it was "
      + "shown — nothing can be previewed for it";
    mockRefusing({ refusals: { 1: changed, 2: changed } });
    render(page(0));

    await deleteBoth(user);

    expect(await screen.findByText(
      `None of these files can be answered as chosen: ep01.mkv: ${changed} (and 1 more)`,
    )).toBeInTheDocument();
  });

  it("treats a response that is not OK as a failed preview, and asks again", async () => {
    // A failed preview is asked again on the next change or refresh; one
    // read as a result is remembered as answered, so a refresh that brings
    // the same card back asks nothing and the card stays without a line.
    const user = userEvent.setup();
    const state = mockRefusing();
    vi.spyOn(console, "error").mockImplementation(() => {});
    const { rerender } = render(page(0));

    state.status = 400;
    await deleteBoth(user);
    await waitFor(() => expect(state.previews).toBe(1));
    await act(() => new Promise(resolve => setTimeout(resolve, 50)));
    expect(screen.queryByText(/Converts to MP4/)).toBeNull();

    state.status = 200;
    rerender(page(1));

    expect(await screen.findByText("Converts to MP4, 2 deleted")).toBeInTheDocument();
    console.error.mockRestore();
  });
});

describe("the reload after Apply", () => {
  /* The page reloads its cards itself after Apply, rather than leaving it to
   * the refresh its parent runs, so that answered cards leaving the page does
   * not depend on App.jsx passing onReviewResolved down. Rendered here with
   * no callback at all.
   *
   * Removing the reload was already killed before this existed, but only by
   * the late-previews test above, which waits for a second load as part of
   * its setup. Nothing asserted the cards leaving. */
  it("takes the answered cards off the page with no parent to refresh it", async () => {
    const user = userEvent.setup();
    let answered = false;
    global.fetch = vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes("/review/groups")) {
        const groups = answered ? [] : [GROUP];
        return { ok: true, json: async () => ({
          groups: structuredClone(groups), total_groups: groups.length,
          total_files: groups.reduce((n, g) => n + g.file_count, 0),
        }) };
      }
      if (u.includes("/review/apply")) {
        answered = true;
        const body = JSON.parse(opts.body);
        return { ok: true, json: async () => ({
          outcomes: body.files.map(f => ({ file_id: f.file_id })), errors: [] }) };
      }
      return { ok: true, json: async () => ({ outcomes: [], errors: [] }) };
    });
    render(<ReviewPage api={API} toast={vi.fn()} />);

    await chooseAll(user, GROUP.heading, "Delete");
    await user.click(screen.getByRole("button", { name: /^Apply/ }));

    await waitFor(() => expect(screen.queryByText(GROUP.heading)).toBeNull());
  });
});

/**
 * A refresh with more than one page of cards loaded.
 *
 * reviewRefreshKey is bumped by every finished job and queued file, and the
 * refresh asked for the first page of 25 again, so every card loaded past
 * it left the page — the one being answered included. Its staged answers
 * were kept, but the card was gone until scrolled back to. The first test
 * fails on the code that did; the other two pin the floor and the cap a
 * reload stays between.
 */
describe("a refresh with more than one page loaded", () => {
  class ManualObserver {
    static last = null;
    constructor(callback) { this.callback = callback; ManualObserver.last = this; }
    observe() {}
    disconnect() {}
  }
  const card = i => ({ ...SECOND, key: `c${i}`, heading: `Folder ${i} / Season 1`,
    files: [{ file_id: 1000 + i, filename: `f${i}.mkv`, path: `/f${i}.mkv`, streams: [2, 3] }] });

  /* A server holding `total` cards, serving whatever slice is asked for. */
  function mockCards(total) {
    const all = Array.from({ length: total }, (_, i) => card(i));
    const asked = [];
    global.fetch = vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/review/groups")) {
        const params = new URL(u).searchParams;
        const limit = Number(params.get("limit"));
        const offset = Number(params.get("offset"));
        asked.push({ limit, offset });
        const groups = all.slice(offset, offset + limit);
        return { ok: true, json: async () => ({
          groups: structuredClone(groups), total_groups: total, total_files: total }) };
      }
      return { ok: true, json: async () => ({ items: [], total: 0, files: [], languages: [] }) };
    });
    return asked;
  }
  const page = key => <ReviewPage api={API} reviewRefreshKey={key} />;
  const scrollToEnd = () => act(async () => { ManualObserver.last.callback([{ isIntersecting: true }]); });

  it("keeps the cards loaded past the first page", async () => {
    vi.stubGlobal("IntersectionObserver", ManualObserver);
    const asked = mockCards(30);
    const { rerender } = render(page(0));
    await screen.findByText("Folder 0 / Season 1");
    await scrollToEnd();
    await screen.findByText("Folder 29 / Season 1");

    rerender(page(1));
    await waitFor(() => expect(asked).toHaveLength(3));

    expect(asked[2]).toEqual({ limit: 30, offset: 0 });
    await act(() => new Promise(resolve => setTimeout(resolve, 50)));
    expect(screen.getByText("Folder 29 / Season 1")).toBeInTheDocument();
  });

  it("asks for a full page on the first load, and on a refresh of a short list", async () => {
    /* The endpoint refuses a limit of 0, which is what a reload would ask
     * for before anything had loaded, and a refresh of two cards should
     * still bring in any that have arrived since. The mocks above serve the
     * same cards whatever limit is asked for, so they cannot see this. */
    const asked = mockCards(2);
    const { rerender } = render(page(0));
    await screen.findByText("Folder 1 / Season 1");
    expect(asked[0]).toEqual({ limit: 25, offset: 0 });

    rerender(page(1));
    await waitFor(() => expect(asked).toHaveLength(2));
    expect(asked[1]).toEqual({ limit: 25, offset: 0 });
  });

  it("asks for no more cards than the endpoint allows in one request", async () => {
    /* list_review_groups caps limit at 200; past it the reload would be
     * refused rather than shortened. */
    vi.stubGlobal("IntersectionObserver", ManualObserver);
    const asked = mockCards(240);
    const { rerender } = render(page(0));
    await screen.findByText("Folder 0 / Season 1");
    for (let n = 1; n <= 8; n++) {
      await scrollToEnd();
      await screen.findByText(`Folder ${n * 25 + 24} / Season 1`);
    }

    rerender(page(1));
    await waitFor(() => expect(asked).toHaveLength(10));
    expect(asked[9]).toEqual({ limit: 200, offset: 0 });
  });
});

describe("the languages to set", () => {
  const boxes = () => ["audio", "subtitle"].map(
    kind => screen.getByRole("combobox", { name: `Set ${kind} language to` }));

  it("are loaded once, for both language lists", async () => {
    mockApi();
    show();

    await waitFor(() => expect(boxes().map(b => b.value)).toEqual(["English", "English"]));
    expect(global.fetch.mock.calls.filter(([u]) => String(u).endsWith("/api/settings/languages")))
      .toHaveLength(1);
  });

  it("can still be typed as codes when they do not load", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    mockApi({ languagesOk: false });
    show();
    await waitFor(() => expect(logged).toHaveBeenCalledWith(
      "Failed to load the language list", expect.any(Error)));
    const user = userEvent.setup();

    await user.type(boxes()[0], "fre{Enter}");

    expect(boxes().map(b => b.value)).toEqual(["fre", "eng"]);
  });
});

/* App asks before this page is left with something chosen and not applied.
 * What counts is anything the reader would have to choose again, decided or
 * not: the button's own count is of decided cards only, and an answer to one
 * track of two is lost just the same. */
describe("what leaving the page would lose", () => {
  const ROW = { id: 1, file_id: 7, filename: "ep7.mkv", path: "/tv/ep7.mkv", stream_index: 1,
                detected_language: "und", flagged_at: "t1", file_added_at: "t7" };
  let unsaved;
  let answerApply;

  /* The cards of mockApi and one language question; Apply waits to be
   * answered when `held`. */
  const open = async ({ held = false } = {}) => {
    mockApi();
    const rest = global.fetch;
    global.fetch = vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes("/api/audio-language-review/")) {
        return { ok: true, json: async () => ({ total: 1, items: [{ ...ROW }], languages: [] }) };
      }
      if (held && u.endsWith("/apply")) await new Promise(done => { answerApply = done; });
      if (u.includes("/api/language-review/apply")) {
        return { ok: true, json: async () => ({ applied: 1, errors: [] }) };
      }
      return rest(url, opts);
    });
    unsaved = null;
    render(<ReviewPage api={API} toast={toast} onReviewResolved={() => {}}
                       onDirtyChange={value => { unsaved = value; }} />);
    await screen.findByText(GROUP.heading);
    await screen.findByText("ep7.mkv");
    expect(unsaved).toBe(false);
    return userEvent.setup();
  };
  const mark = async (user, name) => {
    await user.click(screen.getByRole("checkbox", { name: /Stream 1/ }));
    await user.click(screen.getAllByRole("button", { name })[0]);
  };

  it("is a skipped card, until it is not skipped", async () => {
    const user = await open();
    await user.click(screen.getByRole("button", { name: "Skip" }));
    expect(unsaved).toBe(true);
    await user.click(screen.getByRole("button", { name: "Skipped" }));
    expect(unsaved).toBe(false);
  });

  it("is an answer for one track of a card, before the card is decided", async () => {
    const user = await open();
    await choose(user, GROUP.heading, "Signs", "Delete");
    expect(applyButtonOrNull()).toBeNull();
    expect(unsaved).toBe(true);
  });

  it("is one file's own answer", async () => {
    const user = await open();
    await chooseForFile(user, GROUP.heading, "ep01.mkv", "Signs", "Delete");
    expect(unsaved).toBe(true);
  });

  it.each([/^SET LANGUAGE/, /^CONFIRM CORRECT/])("is a language answer given with %s, until it is discarded", async (name) => {
    const user = await open();
    await mark(user, name);
    expect(unsaved).toBe(true);
    await user.click(screen.getByRole("button", { name: "Discard" }));
    expect(unsaved).toBe(false);
  });

  it("is not a language answer that Apply has taken", async () => {
    /* It is carried out whether or not the page is still open. */
    const user = await open({ held: true });
    await mark(user, /^SET LANGUAGE/);
    await user.click(screen.getByRole("button", { name: "Apply: 1 set" }));
    expect(screen.getByRole("button", { name: "Applying…" })).toBeDisabled();
    expect(unsaved).toBe(false);

    answerApply();
    await waitFor(() => expect(applyButtonOrNull()).toBeNull());
    expect(unsaved).toBe(false);
  });

  it("is not a card that Apply has taken", async () => {
    const user = await open({ held: true });
    await user.click(screen.getByRole("button", { name: "Skip" }));
    await user.click(applyButton());
    expect(screen.getByRole("button", { name: "Applying…" })).toBeDisabled();
    expect(unsaved).toBe(false);

    answerApply();
    await waitFor(() => expect(applyButtonOrNull()).toBeNull());
    expect(unsaved).toBe(false);
  });
});
