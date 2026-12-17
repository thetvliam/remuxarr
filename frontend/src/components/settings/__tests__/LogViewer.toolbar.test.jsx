/**
 * LogViewer — finding lines, and getting them out.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * The viewer had a level filter and a CLEAR that emptied the log on one click.
 * To follow one job through it, or put it in a bug report, was scrolling and
 * selecting by hand.
 *
 * What a search finds in a text is tested in logLines.test.js, how text leaves
 * the page in saveText.test.js, and what happens to the reader's place in
 * LogViewer.place.test.jsx. This file is the wiring between them and the
 * controls.
 *
 * Verified by mutation, 26 applied, 26 killed. All but one had passed the
 * tests there were before, brought to the new level buttons; the one was an
 * error taken for an empty answer, which LogViewer.test.jsx catches too:
 *
 *   • the counts ignoring the search
 *   • a match in the folded lines not opening them
 *   • a message closed for one search staying closed for the next
 *   • nothing marked in the source
 *   • SHOW ALL LINES keeping the level, and keeping the search
 *   • the ✕ always there
 *   • LIVE before any answer, LIVE never going out, and an error taken for an
 *     empty answer
 *   • what is not listed copied too, and only the first line of a message
 *   • the date left out of the text copied
 *   • a failed copy saying nothing, and ✓ COPIED staying
 *   • CLEAR on one click
 *   • small actions, small levels, small search text and the desktop's height
 *     on a phone
 *   • the levels not chosen dimmed, by the viewer not asking otherwise
 *   • the log read out as it grows
 *   • the folded lines, and the source, not searched
 *   • the line that queued a job, and its FFmpeg command, left out of its lines
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LogViewer } from "../LogViewer";
import { ThemeProvider, themes } from "../../../theme";
import { CONFIRM_MS } from "../../../constants";
import { copyText, downloadText } from "../../../saveText";
import { stubViewport } from "../../../test/viewport";

vi.mock("../../../saveText", () => ({ copyText: vi.fn(), downloadText: vi.fn() }));

const ORIGINAL_TZ = process.env.TZ;
beforeAll(() => { process.env.TZ = "America/New_York"; });
afterAll(() => {
  if (ORIGINAL_TZ === undefined) delete process.env.TZ;
  else process.env.TZ = ORIGINAL_TZ;
});

const line = (id, message, { level = "INFO", module = "app.core.worker" } = {}) => ({
  id, ts: `2026-12-16T18:00:${String(id).padStart(2, "0")}.000100+00:00`, level, module, message,
});

/** Two jobs whose numbers start alike, and an AC3 Forge job with one's number. */
const LOG = [
  line(1, "Queued [3] Film.mkv — Remove 1 audio track", { module: "app.core.scanner" }),
  line(2, "Worker picked up job 3"),
  line(3, "FFmpeg command:\n  ffmpeg -i /media/Film.mkv -f mp4 /tmp/job_3.remuxarr_tmp", { module: "app.core.ffmpeg" }),
  line(4, "Worker picked up job 30"),
  line(5, "Forge job 3 → success"),
  line(6, "Job 3: could not remove the original", { level: "WARNING" }),
  line(7, "Job 30 → failed (disk full)", { level: "ERROR" }),
];

let records;   // what the next poll answers with
let answer;    // how the server answers one: ok unless a test says otherwise
let toast;

const renderViewer = async (first = LOG, width = 1280) => {
  stubViewport(width);
  records = first;
  answer = () => ({ ok: true, json: async () => structuredClone({ records, total: records.length }) });
  toast = vi.fn();
  global.fetch = vi.fn(async (url, options) => {
    if (options?.method === "DELETE") { records = []; return { ok: true }; }
    return answer();
  });
  render(<ThemeProvider><LogViewer api="" toast={toast} /></ThemeProvider>);
  await act(async () => {});
};

const poll = () => act(async () => { await vi.advanceTimersByTimeAsync(3000); });
const log = () => screen.getByRole("log");
const search = () => screen.getByLabelText("Search the log");
const type = (text) => fireEvent.change(search(), { target: { value: text } });
const button = (name) => screen.getByRole("button", { name });
/** The ids of the lines listed, read off their times. */
const listed = () => [...log().textContent.matchAll(/13:00:(\d\d)/g)].map(m => Number(m[1]));
const marks = () => [...log().querySelectorAll("mark")].map(m => m.textContent);

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.mocked(copyText).mockResolvedValue(true);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("LogViewer — the level buttons", () => {
  it("count the lines at that level and above", async () => {
    await renderViewer();

    expect(within(screen.getByRole("group", { name: "Log level" })).getAllByRole("button")
      .map(b => b.textContent)).toEqual(["ALL 7", "WARNINGS 2", "ERRORS 1"]);
  });

  it("count what a search has found, whichever of them is chosen", async () => {
    await renderViewer();
    type("original");
    fireEvent.click(button(/^ERRORS/));

    expect(button("ALL 1")).toBeInTheDocument();
    expect(button("WARNINGS 1")).toBeInTheDocument();
    expect(button("ERRORS 0")).toBeInTheDocument();
  });
});

describe("LogViewer — the levels not chosen", () => {
  it("are in the colour the log's own small text has, not dimmed away", async () => {
    await renderViewer();
    const probe = document.createElement("i");
    probe.style.color = themes.terminal.surface.logMeta;

    expect(button(/^WARNINGS/).style.color).toBe(probe.style.color);
  });
});

describe("LogViewer — search", () => {
  it.each([
    ["a message", "PICKED UP", [2, 4], ["picked up", "picked up"]],
    ["a source", "scanner", [1], ["scanner"]],
    ["the lines folded away", "-f mp4", [3], ["-f mp4"]],
  ])("finds lines by %s, and marks it", async (_, text, ids, marked) => {
    await renderViewer();

    type(text);

    expect(listed()).toEqual(ids);
    expect(marks()).toEqual(marked);
  });

  it("opens a message for what it found in it, until it is closed or the search changes", async () => {
    await renderViewer();
    expect(button("1 MORE LINE")).toBeInTheDocument();

    type("ffmpeg -i");
    fireEvent.click(button("HIDE 1 LINE"));
    expect(button("1 MORE LINE")).toBeInTheDocument();

    type("ffmpeg -i /media");
    expect(button("HIDE 1 LINE")).toBeInTheDocument();

    type("");
    expect(button("1 MORE LINE")).toBeInTheDocument();
  });

  it("says when nothing matches, and goes back to everything", async () => {
    await renderViewer();
    fireEvent.click(button(/^ERRORS/));
    type("original");
    expect(log()).toHaveTextContent("No lines match.");
    expect(button("COPY")).toBeDisabled();
    expect(button("DOWNLOAD")).toBeDisabled();

    fireEvent.click(button("SHOW ALL LINES"));

    expect(listed()).toHaveLength(7);
    expect(search().value).toBe("");
    expect(button("ALL 7")).toHaveAttribute("aria-pressed", "true");
  });

  it("is emptied by its ✕, which is there only when there is something to empty", async () => {
    await renderViewer();
    expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();
    type("job 3");

    fireEvent.click(button("Clear search"));

    expect(search().value).toBe("");
    expect(listed()).toHaveLength(7);
  });

  it("lists them in a log that a keyboard can scroll and a screen reader does not read out", async () => {
    await renderViewer();

    expect(log()).toHaveAttribute("tabindex", "0");
    expect(log()).toHaveAttribute("aria-live", "off");
  });

  it("says how many of the lines are listed", async () => {
    await renderViewer();
    expect(screen.getByText("7 lines")).toBeInTheDocument();

    type("scanner");
    expect(screen.getByText("1 of 7 lines")).toBeInTheDocument();
  });
});

describe("LogViewer — a job's name", () => {
  it("shows every line of that job when clicked, and no other's", async () => {
    await renderViewer();

    fireEvent.click(button("job 3"));

    expect(search().value).toBe("job 3");
    expect(listed()).toEqual([1, 2, 3, 6]);
    expect(marks()).toEqual(["Queued [3]", "job 3", "job_3", "Job 3"]);
  });

  it("is a link in the line that queued it, and for an AC3 Forge job of its own", async () => {
    await renderViewer();
    fireEvent.click(button("Forge job 3"));
    expect(listed()).toEqual([5]);

    fireEvent.click(button("Clear search"));
    fireEvent.click(button("Queued [3]"));
    expect(listed()).toEqual([1, 2, 3, 6]);
  });
});

describe("LogViewer — whether it is live", () => {
  const live = () => screen.queryByText("LIVE") !== null;
  const stuck = () => screen.queryByText("NOT UPDATING") !== null;

  it("says nothing until the server has answered", async () => {
    stubViewport(1280);
    global.fetch = vi.fn(() => new Promise(() => {}));
    render(<ThemeProvider><LogViewer api="" /></ThemeProvider>);

    expect([live(), stuck()]).toEqual([false, false]);
  });

  it.each([
    ["answers with an error", () => ({ ok: false, status: 500, json: async () => ({}) })],
    ["does not answer", () => { throw new TypeError("Failed to fetch"); }],
  ])("goes out when the server %s, keeps the lines, and comes back", async (_, failing) => {
    await renderViewer();
    expect([live(), stuck()]).toEqual([true, false]);
    const working = answer;

    answer = failing;
    await poll();
    expect([live(), stuck()]).toEqual([false, true]);
    expect(listed()).toHaveLength(7);

    answer = working;
    await poll();
    expect([live(), stuck()]).toEqual([true, false]);
  });
});

describe("LogViewer — copy and download", () => {
  const FOUND = [
    "2026-12-16 13:00:03 | INFO     | app.core.ffmpeg | FFmpeg command:",
    "  ffmpeg -i /media/Film.mkv -f mp4 /tmp/job_3.remuxarr_tmp",
    "2026-12-16 13:00:06 | WARNING  | app.core.worker | Job 3: could not remove the original",
    "",
  ].join("\n");

  it("copies the lines listed, whole, and says so for a moment", async () => {
    await renderViewer(LOG.filter(r => r.id === 3 || r.id >= 6));
    type("job 3");
    // Folded or not, the message is copied whole.
    fireEvent.click(button("HIDE 1 LINE"));

    fireEvent.click(button("COPY"));
    await act(async () => {});

    expect(vi.mocked(copyText)).toHaveBeenCalledWith(FOUND);
    expect(button("✓ COPIED")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(button("COPY")).toBeInTheDocument();
    expect(toast).not.toHaveBeenCalled();
  });

  it("says when it could not copy", async () => {
    vi.mocked(copyText).mockResolvedValue(false);
    await renderViewer();

    fireEvent.click(button("COPY"));

    await waitFor(() => expect(toast).toHaveBeenCalledWith(
      "Could not copy the log. DOWNLOAD saves it as a file instead.", "error"));
    expect(button("COPY")).toBeInTheDocument();
  });

  it("downloads the same text, under the time it was taken", async () => {
    await renderViewer(LOG.filter(r => r.id === 3 || r.id >= 6));
    type("job 3");
    vi.setSystemTime(new Date("2026-12-17T03:04:05Z"));

    fireEvent.click(button("DOWNLOAD"));

    expect(vi.mocked(downloadText)).toHaveBeenCalledWith("remuxarr-log-2026-12-16-220405.txt", FOUND);
  });
});

describe("LogViewer — CLEAR", () => {
  const deletes = () => global.fetch.mock.calls.filter(([, o]) => o?.method === "DELETE").length;

  it("asks again before it clears", async () => {
    await renderViewer();

    fireEvent.click(button("CLEAR"));
    expect(deletes()).toBe(0);
    expect(listed()).toHaveLength(7);

    fireEvent.click(button("CLICK AGAIN TO CONFIRM"));
    await act(async () => {});
    expect(deletes()).toBe(1);
    expect(log()).toHaveTextContent("No log records yet");
    expect(button("CLEAR")).toBeDisabled();
  });

  it("stops asking after a while", async () => {
    await renderViewer();
    fireEvent.click(button("CLEAR"));

    await act(async () => { await vi.advanceTimersByTimeAsync(CONFIRM_MS); });

    fireEvent.click(button("CLEAR"));
    expect(deletes()).toBe(0);
  });
});

describe("LogViewer — on a phone", () => {
  it("gives every control a finger's height, and the search text no iPhone zooms in on", async () => {
    await renderViewer(LOG, 390);
    type("job");

    const controls = [button(/^ALL/), button(/^WARNINGS/), button(/^ERRORS/), search(),
      button("COPY"), button("DOWNLOAD"), button("CLEAR")];
    expect(controls.map(c => c.style.minHeight)).toEqual(controls.map(() => "44px"));
    expect(search().style.fontSize).toBe("16px");
    expect(log().style.height).toBe("min(488px, 70vh)");
  });

  it("leaves them as they are elsewhere on a desktop", async () => {
    await renderViewer();

    const controls = [button(/^ALL/), search(), button("COPY")];
    expect(controls.map(c => c.style.minHeight)).toEqual(["", "", ""]);
    expect(log().style.height).toBe("min(600px, 70vh)");
  });
});
