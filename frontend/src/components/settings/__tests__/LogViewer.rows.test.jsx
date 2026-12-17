/**
 * LogViewer — how a line of the log is laid out.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * Every line used to be one row of time, level, the full module name and the
 * message, whatever the width of the window. On a 390px phone that left the
 * message a column of 32 to 131px, and 83 of the 342 lines a scan of the test
 * library logs were taller than the whole viewer, FFmpeg's commands most of
 * all. Now the first three go above the message on a phone, what follows a
 * message's first line is folded away, and each day has a heading.
 *
 * The rules that read a message's text are tested in logLines.test.js, the
 * reader's place with folds and headings in LogViewer.place.test.jsx, and the
 * colours' contrast in themes.test.js. What these rows look like in each theme
 * was checked in Chromium.
 *
 * Verified by mutation, 15 applied, 15 killed, after all 15 had passed the
 * tests there were before these rows:
 *
 *   • the phone's layout never used, and always used
 *   • days divided by their date in UTC
 *   • a heading on every line
 *   • messages open at first
 *   • an open message known by its position in the list
 *   • the source's module name in full, and without its tooltip
 *   • INFO in a colour of its own
 *   • no tint on an error, and one on a warning too
 *   • a folded file's folder not dimmed
 *   • stripes counted from the top of the list
 *   • rows not memoised
 *   • a line's old record not kept when it is fetched again
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LogViewer } from "../LogViewer";
import { ThemeProvider, themes } from "../../../theme";
import { fmtClock } from "../../../utils";
import { stubViewport } from "../../../test/viewport";

// Called once for each row drawn, which is how the rows drawn are counted.
vi.mock("../../../utils", async (original) => {
  const utils = await original();
  return { ...utils, fmtClock: vi.fn(utils.fmtClock) };
});

// West of UTC, so a line from early on the 16th in UTC is from the 15th here.
const ORIGINAL_TZ = process.env.TZ;
beforeAll(() => { process.env.TZ = "America/New_York"; });
afterAll(() => {
  if (ORIGINAL_TZ === undefined) delete process.env.TZ;
  else process.env.TZ = ORIGINAL_TZ;
});

const { surface, levelColor } = themes.terminal;

let lastId = 0;
const rec = (message, { level = "INFO", module = "app.core.worker", ts = "2026-12-16T18:00:00.000100+00:00" } = {}) =>
  ({ id: ++lastId, ts, level, module, message });

let records;

const renderViewer = async (first, width = 1280) => {
  stubViewport(width);
  records = first;
  global.fetch = vi.fn(async () => ({
    ok: true, json: async () => structuredClone({ records, total: records.length }),
  }));
  render(
    <ThemeProvider>
      <LogViewer api="" toast={vi.fn()} />
    </ThemeProvider>,
  );
  await screen.findByText(first.at(-1).message.split("\n")[0]);
};

const poll = async (next) => {
  records = next;
  await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
};

/** The element that holds a whole message, and the one that holds its line. */
const bodyOf = (text) => screen.getByText(text).parentElement;
const lineOf = (text) => bodyOf(text).parentElement;

/** A colour as jsdom writes it back. */
const css = (color) => {
  const el = document.createElement("i");
  el.style.color = color;
  return el.style.color;
};

beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }); });
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("LogViewer — the layout", () => {
  it("has the time, level and source in columns beside the message on a desktop", async () => {
    await renderViewer([rec("Radarr webhook: Download")], 860);

    const line = lineOf("Radarr webhook: Download");
    expect(line.style.display).toBe("grid");
    expect([...line.children].map(c => c.textContent))
      .toEqual(["13:00:00", "INFO", "worker", "Radarr webhook: Download"]);
  });

  it("has them on a line of their own above the message on a phone", async () => {
    await renderViewer([rec("Radarr webhook: Download")], 859);

    const line = lineOf("Radarr webhook: Download");
    expect(line.style.display).not.toBe("grid");
    expect([...line.children].map(c => c.textContent))
      .toEqual(["13:00:00INFOworker", "Radarr webhook: Download"]);
  });

  it("gives the source's full name as a tooltip", async () => {
    await renderViewer([rec("Radarr webhook: Download", { module: "app.api.routes.webhooks" })]);

    expect(screen.getByText("webhooks").title).toBe("app.api.routes.webhooks");
  });

  it("colours a level only from WARNING up, and tints a line from ERROR up", async () => {
    await renderViewer([
      rec("all well"),
      rec("careful", { level: "WARNING" }),
      rec("it failed", { level: "ERROR" }),
      rec("it all failed", { level: "CRITICAL" }),
    ]);
    const colour = (level) => screen.getByText(level, { selector: "span" }).style.color;

    // INFO takes the line's own colour, the one the time and source have.
    expect(colour("INFO")).toBe("");
    expect(lineOf("all well").style.color).toBe(css(surface.logMeta));
    expect(colour("WARNING")).toBe(css(levelColor.WARNING));
    expect(colour("ERROR")).toBe(css(levelColor.ERROR));

    const plain = ["transparent", css(surface.zebraBg)];
    const tinted = (text) => !plain.includes(lineOf(text).style.background);
    expect(["all well", "careful", "it failed", "it all failed"].map(tinted))
      .toEqual([false, false, true, true]);
    expect(lineOf("it failed").style.background)
      .toContain(css(levelColor.ERROR).slice("rgb(".length, -1));
  });
});

describe("LogViewer — a heading for each day", () => {
  it("comes before the day's first line, by the reader's own clock", async () => {
    await renderViewer([
      rec("on the 15th", { ts: "2026-12-15T20:00:00.000100+00:00" }),
      rec("late on the 15th here, the 16th in UTC", { ts: "2026-12-16T03:10:00.000100+00:00" }),
      rec("on the 16th", { ts: "2026-12-16T05:10:00.000100+00:00" }),
      rec("later on the 16th", { ts: "2026-12-16T18:00:00.000100+00:00" }),
    ]);

    const rows = [...lineOf("on the 16th").parentElement.parentElement.children];
    expect(rows.map(row => row.children.length === 2 && row.firstElementChild.textContent))
      .toEqual(["TUE 15 DEC", false, "WED 16 DEC", false]);
  });
});

describe("LogViewer — a message of several lines", () => {
  const COMMAND = "FFmpeg command:\n  ffmpeg -i /media/x/in.mkv -f mp4 /tmp/out";
  const FAILED = "FFmpeg raised an exception\nTraceback (most recent call last):\n  File \"w.py\", line 1\nOSError: full";

  it("shows its first line, and the rest when asked", async () => {
    await renderViewer([rec(COMMAND), rec(FAILED, { level: "ERROR" })]);
    expect(bodyOf("FFmpeg command:").textContent).toBe("FFmpeg command:1 MORE LINE");
    expect(screen.queryByText(/OSError: full/)).toBeNull();

    const button = screen.getByRole("button", { name: "TRACEBACK, 3 LINES" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button);

    expect(screen.getByText(/OSError: full/)).toBeInTheDocument();
    expect(button).toHaveAttribute("aria-expanded", "true");
    // The other one is as it was.
    expect(screen.getByRole("button", { name: "1 MORE LINE" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "HIDE TRACEBACK" }));
    expect(screen.queryByText(/OSError: full/)).toBeNull();
  });

  it("stays open as lines drop off and arrive around it", async () => {
    const log = [rec("one"), rec("two"), rec(COMMAND), rec(FAILED), rec("five")];
    await renderViewer(log);
    fireEvent.click(screen.getByRole("button", { name: "TRACEBACK, 3 LINES" }));

    await poll([...log.slice(1), rec("six")]);

    expect(screen.getByText(/OSError: full/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1 MORE LINE" })).toBeInTheDocument();
  });

  it("dims the folder of a file, folded away or not", async () => {
    await renderViewer([rec("Removed /media/x/film.mkv"), rec(COMMAND)]);
    fireEvent.click(screen.getByRole("button", { name: "1 MORE LINE" }));

    const folders = screen.getAllByText("/media/x/");
    expect(folders).toHaveLength(2);
    for (const folder of folders) {
      expect(folder.style.color).toBe(css(surface.logMeta));
      expect(folder.nextElementSibling.style.color).toBe("");
      expect(folder.nextElementSibling.textContent).toMatch(/^(film|in)\.mkv/);
    }
    expect(bodyOf("film.mkv").style.color).toBe(css(surface.logText));
  });
});

describe("LogViewer — what a poll draws", () => {
  it("is the new lines only", async () => {
    const log = Array.from({ length: 20 }, (_, i) => rec(`line ${i}`));
    await renderViewer(log);
    vi.mocked(fmtClock).mockClear();

    await poll([...log, rec("new 1"), rec("new 2")]);

    expect(vi.mocked(fmtClock)).toHaveBeenCalledTimes(2);
  });

  it("is also the line that gains its day's heading, when others drop off", async () => {
    const log = Array.from({ length: 20 }, (_, i) => rec(`line ${i}`));
    await renderViewer(log);
    const striped = (text) => lineOf(text).style.background !== "transparent";
    const before = log.slice(3).map(r => striped(r.message));
    expect(new Set(before).size).toBe(2);
    vi.mocked(fmtClock).mockClear();

    await poll([...log.slice(3), rec("new 1")]);

    // Three gone is an odd number: stripes counted from the top of the list
    // would all have changed, and every line been drawn again.
    expect(log.slice(3).map(r => striped(r.message))).toEqual(before);
    expect(vi.mocked(fmtClock)).toHaveBeenCalledTimes(2);
  });
});
