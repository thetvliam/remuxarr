/**
 * LogViewer — level emphasis and the level filter.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * LEVEL_ORDER deliberately ranks CRITICAL above ERROR, so that filtering on
 * ERRORS includes CRITICAL. The row rendering did not follow: it bolded the
 * level label with `r.level === "ERROR" || r.level === "WARNING"`, naming two
 * levels instead of reading the rank, which left CRITICAL at normal weight.
 * Since buildLevelColor gives CRITICAL and ERROR the same red, the most
 * severe line in the buffer rendered less prominently than an ordinary error
 * directly above it, in an identical colour.
 *
 * CRITICAL is not something Remuxarr's own code emits — nothing calls
 * logger.critical — but the buffer is a handler on the ROOT logger at INFO,
 * so any dependency that emits one lands here.
 *
 * The filter itself is pinned alongside, because the bold rule and the filter
 * now read from the same table and a change to it moves both.
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LogViewer } from "../LogViewer";
import { ThemeProvider } from "../../../theme";

// Numbered, as the backend numbers them: the viewer tells lines apart by
// number and time together, and every line here has the same time.
let lastId = 0;
const rec = (level, message) => ({
  id: ++lastId, ts: "2026-06-18 11:24:37.655", level, module: "worker", message,
});

const RECORDS = [
  rec("DEBUG",    "debug line"),
  rec("INFO",     "info line"),
  rec("WARNING",  "warning line"),
  rec("ERROR",    "error line"),
  rec("CRITICAL", "critical line"),
];

const renderViewer = (records = RECORDS) => {
  global.fetch = vi.fn(() =>
    Promise.resolve({ ok: true, json: () => Promise.resolve({ records, total: records.length }) }),
  );
  return render(
    <ThemeProvider>
      <LogViewer api="" toast={vi.fn()} />
    </ThemeProvider>,
  );
};

/** The level label for a row. Scoped to the span: every level is also a
 *  filter button with the same text, so an unscoped lookup matches both. */
const weightOf = (level) =>
  screen.getByText(level, { selector: "span" }).style.fontWeight;

/** A level's button, whatever count it has after its name. */
const filter = (label) => screen.getByRole("button", { name: new RegExp(`^${label} \\d+$`) });

/** fireEvent rather than the button's own click(): fireEvent runs inside
 *  act(), so the filter's state update is applied before the next line. A
 *  bare click() updated outside act(), which src/test/setup.js fails. */
const clickFilter = (label) => fireEvent.click(filter(label));

beforeEach(() => { vi.restoreAllMocks(); });
afterEach(() => { vi.restoreAllMocks(); });

describe("LogViewer — level emphasis", () => {
  it("gives CRITICAL at least the emphasis of ERROR", async () => {
    renderViewer();
    await screen.findByText("critical line");

    expect(weightOf("CRITICAL")).toBe(weightOf("ERROR"));
  });

  it("emphasises WARNING and above, and nothing below it", async () => {
    renderViewer();
    await screen.findByText("info line");

    const bold = weightOf("ERROR");
    expect(weightOf("WARNING")).toBe(bold);
    expect(weightOf("CRITICAL")).toBe(bold);
    expect(weightOf("INFO")).not.toBe(bold);
  });

  it("leaves an unranked level unemphasised rather than defaulting it bold", async () => {
    // Anything the backend sends that is not in LEVEL_ORDER has no rank. It
    // must not fall on the emphasised side of the comparison.
    renderViewer([rec("ERROR", "error line"), rec("NOTICE", "odd line")]);
    await screen.findByText("odd line");

    expect(weightOf("NOTICE")).not.toBe(weightOf("ERROR"));
  });
});

describe("LogViewer — level filter", () => {
  it("shows CRITICAL when filtering on ERRORS, since it outranks it", async () => {
    renderViewer();
    await screen.findByText("error line");

    clickFilter("ERRORS");

    await waitFor(() => expect(screen.queryByText("warning line")).toBeNull());
    expect(screen.queryByText("critical line")).toBeTruthy();
    expect(screen.queryByText("error line")).toBeTruthy();
  });

  it("shows every line there is until a level is chosen", async () => {
    // There was an INFO button, chosen at first, which hid DEBUG. The backend
    // keeps nothing below INFO, so it and ALL showed the same lines.
    renderViewer([...RECORDS, rec("NOTICE", "odd line")]);
    await screen.findByText("info line");

    for (const { message } of RECORDS) expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.getByText("odd line")).toBeInTheDocument();

    // A level with no rank is above none of them.
    clickFilter("WARNINGS");
    expect(screen.queryByText("odd line")).toBeNull();
    expect(screen.queryByText("info line")).toBeNull();
    expect(screen.getByText("warning line")).toBeInTheDocument();
  });
});

/**
 * The poll loop.
 *
 * It refetches every 3s and wrote whatever came back straight into state,
 * with no status check and nothing tying a response to the request that asked
 * for it. Two things followed.
 *
 * An HTTP error parsed as data: `d.records || []` found no records on the
 * error body and emptied the view, so a single 500 blanked the log while the
 * backend was still running and the next tick refilled it. The network
 * failure path was already right — its catch leaves the lines alone — so the
 * two disagreed.
 *
 * And responses were applied in whatever order they arrived. At 3s intervals
 * against a slow backend two polls overlap, and the older one landing last
 * put stale lines back on screen.
 */
describe("LogViewer — polling", () => {
  let resolvers;

  const mockPoll = () => {
    resolvers = [];
    global.fetch = vi.fn(() => new Promise((res) => { resolvers.push(res); }));
  };
  const answer = (n, records) =>
    resolvers[n]({ ok: true, json: async () => ({ records, total: records.length }) });
  const failPoll = (n, status = 500) =>
    resolvers[n]({ ok: false, status, json: async () => ({ detail: "boom" }) });

  const renderBare = () => render(
    <ThemeProvider>
      <LogViewer api="" toast={vi.fn()} />
    </ThemeProvider>,
  );

  /** Let the next interval tick fire. */
  const tick = async () => {
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
  };

  beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }); });
  afterEach(() => { vi.useRealTimers(); });

  it("keeps the lines on screen when a poll returns an HTTP error", async () => {
    mockPoll();
    renderBare();
    await act(async () => { answer(0, [rec("INFO", "first line")]); });
    await screen.findByText("first line");

    await tick();
    await act(async () => { failPoll(1); });

    expect(screen.getByText("first line")).toBeInTheDocument();
  });

  it("does not let a slow earlier poll overwrite a newer one", async () => {
    mockPoll();
    renderBare();
    await act(async () => { answer(0, [rec("INFO", "first line")]); });
    await screen.findByText("first line");

    await tick();
    await tick();

    await act(async () => { answer(2, [rec("INFO", "third line")]); });
    await screen.findByText("third line");
    await act(async () => { answer(1, [rec("INFO", "second line")]); });

    expect(screen.getByText("third line")).toBeInTheDocument();
    expect(screen.queryByText("second line")).not.toBeInTheDocument();
  });

  it("still applies each new poll response in order", async () => {
    // The guards must not freeze the view at whatever loaded first.
    mockPoll();
    renderBare();
    await act(async () => { answer(0, [rec("INFO", "first line")]); });
    await screen.findByText("first line");

    await tick();
    await act(async () => { answer(1, [rec("INFO", "second line")]); });

    await screen.findByText("second line");
    expect(screen.queryByText("first line")).not.toBeInTheDocument();
  });
});


/** Each side of an element's own border as styled: [style, width, colour]. */
const edges = (el) => ["Top", "Right", "Bottom", "Left"].map(side => [
  el.style[`border${side}Style`], el.style[`border${side}Width`], el.style[`border${side}Color`],
]);

describe("LogViewer — the selected level's outline", () => {
  /* The same defect as History's tabs, built the same way: the border
   * shorthand plus borderRight: "none", which React applies in order on the
   * first render and only partly on later ones. ALL is selected by default and
   * is not the last button, so it is the case that shows. */
  it("is drawn on all four sides on first render", async () => {
    renderViewer();
    await screen.findByText("info line");

    const [top, right, bottom, left] = edges(filter("ALL"));
    expect(top[0]).toBe("solid");
    expect([right, bottom, left]).toEqual([top, top, top]);
  });

  it("moves to the level that was clicked", async () => {
    renderViewer();
    await screen.findByText("info line");
    const pressed = () => ["ALL", "WARNINGS", "ERRORS"].map(label =>
      filter(label).getAttribute("aria-pressed"));

    expect(pressed()).toEqual(["true", "false", "false"]);
    act(() => clickFilter("ERRORS"));
    expect(pressed()).toEqual(["false", "false", "true"]);
  });

  it("looks the same after switching away and back", async () => {
    renderViewer();
    await screen.findByText("info line");
    const before = edges(filter("ALL"));

    act(() => clickFilter("ERRORS"));
    act(() => clickFilter("ALL"));

    expect(edges(filter("ALL"))).toEqual(before);
  });
});
