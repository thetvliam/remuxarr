/**
 * LogViewer — the line being read stays where it is.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * The backend keeps a fixed number of log lines, so once it has that many,
 * every new one takes the oldest away. The viewer redraws the list every 3
 * seconds, and for someone scrolled up reading, each line that went from the
 * top pulled the text up under them. It also asked for 200 lines of the 500
 * kept, so the window moved from the 200th line on.
 *
 * jsdom has no layout, so one is supplied below: rows of two heights, neither
 * a whole number of pixels, and a box whose scroll position is clamped to its
 * content and rounded to whole pixels, as Chromium was seen to do on a screen
 * that is not high-density. The same steps were measured in Chromium too, with
 * the rows the app really draws.
 *
 * Verified by mutation, 13 applied, 13 killed, after all 13 had passed the
 * other tests that render the viewer (LogViewer, MaintenanceSection,
 * SettingsPage.headings and SettingsPage.scroll):
 *
 *   • rows keyed by their position in the list again
 *   • a line known by its number alone, without its time
 *   • the scroll that puts the line back, removed
 *   • the place held at the bottom too, in place of following
 *   • 200 lines asked for
 *   • the place taken afresh at every update
 *   • the place never taken again once it has been
 *   • a stand-in for a line that has gone left cut off as that line was
 *   • no stand-in
 *   • a level change not noting the place first
 *   • a poll not noting the place first
 *   • a level change acted on only at the next poll
 *   • a scroll made for less than a pixel
 *
 * A fourteenth, for a branch that went to the newest line when no line was
 * left after the one being read, survived: the list then ends above that
 * line and the browser is already at its end (checked in Chromium). The
 * branch was removed.
 *
 * Run again when the rows moved into LogRow and logLines, four of them aimed
 * at the same code's new place: 13 applied, 13 killed. With them, one more:
 *
 *   • opening a message at the bottom does not stop the following
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LogViewer } from "../LogViewer";
import { ThemeProvider } from "../../../theme";

/* ── A layout ─────────────────────────────────────────────────────────────── */

const BOX_TOP = 100;
const BOX_HEIGHT = 380;

const isBox = (el) => el?.style?.height === `${BOX_HEIGHT}px` && el.style.overflowY === "auto";
// A row under a day's heading ("WED 16 DEC") is taller by it, and one whose
// folded lines are shown by those.
const heightOf = (row) =>
  (row.textContent.includes("tall") ? 47.3 : 20.4)
  + (/^[A-Z]{3} \d/.test(row.textContent) ? 26.2 : 0)
  + (row.querySelector('[aria-expanded="true"]') ? 244.8 : 0);
const contentHeight = (box) => [...box.children].reduce((sum, row) => sum + heightOf(row), 0);
const furthest = (box) => Math.max(0, Math.round(contentHeight(box) - BOX_HEIGHT));

const rect = (top, height) => ({ top, height, bottom: top + height });

let scrolls;  // how many times a scroll position has been set

const layOut = () => {
  const positions = new WeakMap();
  scrolls = 0;
  const restore = [];
  const define = (proto, name, descriptor) => {
    const before = Object.getOwnPropertyDescriptor(proto, name);
    Object.defineProperty(proto, name, { configurable: true, ...descriptor });
    restore.push(() => (before ? Object.defineProperty(proto, name, before) : delete proto[name]));
  };
  define(Element.prototype, "getBoundingClientRect", {
    value() {
      if (isBox(this)) return rect(BOX_TOP, BOX_HEIGHT);
      const box = this.parentElement;
      if (!isBox(box)) return rect(0, 0);
      let top = BOX_TOP - box.scrollTop;
      for (const row of box.children) {
        if (row === this) break;
        top += heightOf(row);
      }
      return rect(top, heightOf(this));
    },
  });
  define(Element.prototype, "scrollHeight", { get() { return isBox(this) ? contentHeight(this) : 0; } });
  define(Element.prototype, "clientHeight", { get() { return isBox(this) ? BOX_HEIGHT : 0; } });
  define(Element.prototype, "scrollTop", {
    // Stored as well as returned: content that shrinks and grows again does
    // not bring the old position back.
    get() {
      const v = Math.min(positions.get(this) ?? 0, furthest(this));
      positions.set(this, v);
      return v;
    },
    set(v) { scrolls += 1; positions.set(this, Math.max(0, Math.min(Math.round(v), furthest(this)))); },
  });
  return () => restore.reverse().forEach(undo => undo());
};

/* ── The log ──────────────────────────────────────────────────────────────── */

/** Line `n` of a run. Every third is tall, so lines dropped from the top are
 *  not a round number of rows high; every fourth is a warning. */
const line = (n, run = 1) => ({
  id: n,
  ts: `2026-12-16T${10 + run}:${String(Math.floor(n / 60)).padStart(2, "0")}:${String(n % 60).padStart(2, "0")}.000500+00:00`,
  level: n % 4 === 0 ? "WARNING" : "INFO",
  module: "app.core.worker",
  message: `run ${run} line ${n}${n % 3 === 0 ? " tall" : ""}.`,
});
const lines = (from, to, run) =>
  Array.from({ length: to - from + 1 }, (_, i) => line(from + i, run));

let records;
let undoLayout;

const renderViewer = async (first) => {
  records = first;
  global.fetch = vi.fn(async () => ({
    ok: true, json: async () => structuredClone({ records, total: records.length }),
  }));
  render(
    <ThemeProvider>
      <LogViewer api="" toast={vi.fn()} />
    </ThemeProvider>,
  );
  await screen.findByText(first.at(-1).message);
};

/** The next poll, answered with `next`. */
const poll = async (next) => {
  records = next;
  await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
};

const rowOf = (n, run = 1) => {
  let row = screen.getByText(new RegExp(`^run ${run} line ${n}( tall)?\\.$`));
  while (!isBox(row.parentElement)) row = row.parentElement;
  return row;
};
const box = () => [...document.querySelectorAll("div")].find(isBox);
/** How far below the top of the box a line sits. */
const placeOf = (n, run) => rowOf(n, run).getBoundingClientRect().top - BOX_TOP;
const scrollTo = (top) => {
  box().scrollTop = top;
  fireEvent.scroll(box());
};
/** Scroll up until line `n` is cut off by 7px at the top of the box. */
const readFrom = (n) => scrollTo(box().scrollTop + placeOf(n) + 7);
/** A line sits `at` px below the top of the box, to the nearest whole pixel
 *  the box can scroll to. */
const expectPlace = (n, at, run) =>
  expect(Math.abs(placeOf(n, run) - at)).toBeLessThan(1);

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  undoLayout = layOut();
});
afterEach(() => {
  undoLayout();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("LogViewer — the line being read", () => {
  it("stays where it is when older lines drop off", async () => {
    await renderViewer(lines(1, 100));
    readFrom(40);
    expectPlace(40, -7);

    await poll(lines(6, 105));
    expectPlace(40, -7);

    await poll(lines(26, 125));
    expectPlace(40, -7);
  });

  it("does not creep as the scroll position is rounded time after time", async () => {
    await renderViewer(lines(1, 100));
    readFrom(60);
    const before = placeOf(60);

    for (let gone = 1; gone <= 25; gone++) await poll(lines(1 + gone, 100 + gone));

    expectPlace(60, before);
  });

  it("is left alone by an update that moves nothing above it", async () => {
    await renderViewer(lines(1, 100));
    readFrom(40);
    await poll(lines(6, 105));
    const before = scrolls;

    await poll(lines(6, 110));

    expect(scrolls).toBe(before);
    expectPlace(40, -7);
  });

  it("is the one now at the top, once the reader has scrolled on", async () => {
    await renderViewer(lines(1, 100));
    readFrom(40);
    await poll(lines(6, 105));
    readFrom(52);

    await poll(lines(11, 110));

    expectPlace(52, -7);
  });

  it("keeps its own row, so text selected in it stays selected", async () => {
    await renderViewer(lines(1, 100));
    const row = rowOf(40);

    await poll(lines(6, 105));

    expect(rowOf(40)).toBe(row);
  });

  it("gives its place to the oldest line kept once it has dropped off too", async () => {
    await renderViewer(lines(1, 100));
    readFrom(8);

    await poll(lines(21, 120));

    expectPlace(21, 0);
  });

  it("is not mistaken for the line with its number after a restart", async () => {
    // The numbers start again, so run 2 has a line 8 of its own.
    await renderViewer(lines(1, 100));
    readFrom(8);

    await poll(lines(1, 60, 2));

    expectPlace(1, 0, 2);
  });
});

describe("LogViewer — at the bottom", () => {
  it("follows the newest line", async () => {
    await renderViewer(lines(1, 100));
    expect(box().scrollTop).toBe(furthest(box()));

    await poll(lines(31, 130));

    expect(box().scrollTop).toBe(furthest(box()));
    expectPlace(130, BOX_HEIGHT - heightOf(rowOf(130)));
  });

  it("is still at the newest line as soon as the level changes", async () => {
    await renderViewer(lines(1, 120));
    fireEvent.click(screen.getByRole("button", { name: "WARNING" }));
    expect(box().scrollTop).toBe(furthest(box()));

    fireEvent.click(screen.getByRole("button", { name: "INFO" }));

    expect(box().scrollTop).toBe(furthest(box()));
  });
});

describe("LogViewer — opening a message while at the bottom", () => {
  const log = () => {
    const all = lines(1, 100);
    all[97].message += "\nTraceback (most recent call last):\n  File";
    return all;
  };

  it("stops following, so the next lines do not push it off the screen", async () => {
    await renderViewer(log());
    fireEvent.click(screen.getByRole("button", { name: "TRACEBACK, 2 LINES" }));
    const before = placeOf(98);

    await poll([...log().slice(20), ...lines(101, 120)]);

    expect(screen.getByRole("button", { name: "HIDE TRACEBACK" })).toBeInTheDocument();
    expectPlace(98, before);
  });

  it("follows again once it is closed", async () => {
    await renderViewer(log());
    fireEvent.click(screen.getByRole("button", { name: "TRACEBACK, 2 LINES" }));
    fireEvent.click(screen.getByRole("button", { name: "HIDE TRACEBACK" }));

    await poll([...log().slice(20), ...lines(101, 120)]);

    expect(box().scrollTop).toBe(furthest(box()));
  });
});

describe("LogViewer — changing the level while reading", () => {
  it("puts the next line of that level at the top", async () => {
    await renderViewer(lines(1, 120));
    readFrom(41);

    fireEvent.click(screen.getByRole("button", { name: "WARNING" }));

    expectPlace(44, 0);
  });

  it("goes to the newest line when there is none of that level after it", async () => {
    await renderViewer([...lines(1, 80), ...lines(81, 120).map(r => ({ ...r, level: "INFO" }))]);
    readFrom(85);

    fireEvent.click(screen.getByRole("button", { name: "WARNING" }));

    expect(box().scrollTop).toBe(furthest(box()));
    expect(furthest(box())).toBeGreaterThan(0);
  });
});

describe("LogViewer — how much of the log it asks for", () => {
  it("asks for every line the backend keeps", async () => {
    await renderViewer(lines(1, 3));

    expect(global.fetch).toHaveBeenCalledWith("/api/logs/?limit=500");
  });
});
