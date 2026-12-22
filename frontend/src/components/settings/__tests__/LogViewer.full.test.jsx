/**
 * LogViewer — full screen.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * On the page the log has a column of it: 180 of the 342 lines a scan of the
 * test library logs needed more than one row there, and 5 did over a 1440px
 * window. Full screen is the same viewer in another layout, so most of what
 * could go wrong is something not carried over, or not given back: the search,
 * the messages that are open, the keyboard's focus, the browser's Back.
 *
 * The reader's place, both ways, is in LogViewer.place.test.jsx, and Back with
 * unsaved settings behind it in App.test.jsx. That it covers the window in
 * every theme, that nothing runs out of it from 320px up, and that the page
 * behind does not scroll was checked in Chromium: jsdom has no layout.
 *
 * Real timers: the browser's history answers in its own time, and these wait
 * for it.
 *
 * Verified by mutation, with the place tests and the one in App.test.jsx: 46
 * applied, 46 killed. All but one had passed the tests of the settings, the
 * atoms, the hooks and the whole app that there were before; the one was SHOW
 * ALL LINES keeping the level, which is the job links' code too now.
 *
 *   • Escape, or Back, doing nothing; closing that leaves a step behind for
 *     Back; Back doing nothing once Forward has been used; the history entry
 *     not saying which page it is on
 *   • the focus getting out at either end, or not brought in from the page
 *     itself; not going in, and not given back; the same for the panel
 *   • the place not noted on the way in, on the way out, at a new size, at
 *     wrapping or at a source, and not held to in a new layout
 *   • the source not filtering, or ignored by the counts, or by COPY; kept on
 *     the page, where nothing shows it; kept, or the level kept, by a job link
 *   • text past 18px, and under 10; the size, or wrapping off, on the page too;
 *     wrapping off on a phone; with it off, a long line not cut short, and
 *     folded lines cut short
 *   • the choices not stored, or not read; any stored size taken; refused
 *     storage breaking the start, or a change
 *   • Escape closing the panel and full screen at once; a tap outside the
 *     panel not closing it, and one inside closing it; the panel open again
 *     the next time
 *   • under the app's header; a second log in place of the same one; no more
 *     room for the sources; a phone not told it is not updating; the heading
 *     taking in the button; symbols without a name
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LogViewer } from "../LogViewer";
import { ThemeProvider, themes, LAYER } from "../../../theme";
import { copyText } from "../../../saveText";
import { stubViewport } from "../../../test/viewport";

vi.mock("../../../saveText", () => ({ copyText: vi.fn(async () => true), downloadText: vi.fn() }));

const line = (id, message, { level = "INFO", module = "app.core.worker" } = {}) => ({
  id, ts: `2026-12-16T18:00:${String(id).padStart(2, "0")}.000100+00:00`, level, module, message,
});
/* Line 4 stands for one that names no job, which several tests here need. The
 * app's own line for a failed run does name it: "Job 3: FFmpeg failed (rc=1)". */
const LOG = [
  line(1, "Queued [3] Film.mkv", { module: "app.core.scanner" }),
  line(2, "Worker picked up job 3"),
  line(3, "FFmpeg command:\n  ffmpeg -f mp4 /tmp/job_3.remuxarr_tmp", { module: "app.core.ffmpeg" }),
  line(4, "FFmpeg failed (rc=1)", { module: "app.core.ffmpeg", level: "ERROR" }),
  line(5, "Job 3 → failed", { level: "ERROR" }),
];

let failing;
const renderViewer = async (width = 1280) => {
  stubViewport(width);
  failing = false;
  global.fetch = vi.fn(async () => (failing
    ? { ok: false, status: 500 }
    : { ok: true, json: async () => structuredClone({ records: LOG, total: LOG.length }) }));
  const view = render(<ThemeProvider><LogViewer api="" toast={vi.fn()} /></ThemeProvider>);
  await act(async () => {});
  return view;
};

const button = (name) => screen.getByRole("button", { name });
const log = () => screen.getByRole("log");
const full = () => screen.queryByRole("dialog", { name: "Application log, full screen" });
const panel = () => screen.queryByRole("dialog", { name: "Log options" });
const opener = () => button("FULL SCREEN");
const open = () => fireEvent.click(opener());
const openPanel = () => fireEvent.click(button("Sources, text size and actions"));
const exit = () => fireEvent.click(button("Exit full screen"));
const key = (name, more) => fireEvent.keyDown(document.activeElement, { key: name, ...more });
const type = (text) => fireEvent.change(screen.getByLabelText("Search the log"), { target: { value: text } });
const listed = () => [...log().children].filter(row => row.lastElementChild)
  .map(row => /:00:(\d\d)/.exec(row.textContent)?.[1]).filter(Boolean).map(Number);
const levels = () => within(screen.getByRole("group", { name: "Log level" }))
  .getAllByRole("button").map(b => b.textContent);
/** Let the browser deliver a Back, which it does in its own time. */
const settled = () => act(async () => { await new Promise(r => setTimeout(r, 30)); });
const back = async () => { window.history.back(); await settled(); };

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState({ page: "settings", modal: false }, "", "#settings");
});
afterEach(async () => {
  // Unmounted here, ahead of the shared cleanup, so that the Backs a full
  // screen or panel still open takes with it land in this test. Left to the
  // shared cleanup, they arrived in the next one after its beforeEach had put
  // the entry back, and what that test opened was a level deeper than it
  // expected: run in a random order, 7 of 20 orders failed so.
  cleanup();
  await settled();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("LogViewer — into full screen and out", () => {
  it("covers the window, the app's header included", async () => {
    await renderViewer();
    expect(full()).toBeNull();

    open();

    expect(full()).toHaveAttribute("aria-modal", "true");
    expect(full().style.position).toBe("fixed");
    expect(full().style.zIndex).toBe(String(LAYER.modal));
    expect(full().contains(log())).toBe(true);
    expect(screen.queryByRole("button", { name: "FULL SCREEN" })).toBeNull();
  });

  it.each([
    ["its button", async () => { exit(); await settled(); }],
    ["Escape", async () => { key("Escape"); await settled(); }],
    ["the browser's Back", back],
  ])("is left by %s, which leaves no step behind for the next Back", async (_, leave) => {
    await renderViewer();
    window.history.replaceState({ page: "settings", modal: false, mark: "here" }, "", "#settings");
    open();
    // The page it is over, so the app's routing stays where it is.
    expect(window.history.state).toEqual(
      { page: "settings", modal: false, mark: "here", overlays: 1 });

    await leave();

    expect(full()).toBeNull();
    expect(window.history.state).toEqual({ page: "settings", modal: false, mark: "here" });
  });

  it("can be opened again, and left the same way", async () => {
    await renderViewer();
    for (let i = 0; i < 2; i++) {
      open();
      expect(full()).not.toBeNull();
      await back();
      expect(full()).toBeNull();
    }
  });

  /* Forward arrives at the entry full screen left behind it, with nothing open.
   * By the name of what was open in it, Back from a second full screen took
   * that one to be still open. */
  it("is left by Back after the browser's Forward too", async () => {
    await renderViewer();
    open();
    await back();
    window.history.forward();
    await settled();
    expect(full()).toBeNull();

    open();
    await back();

    expect(full()).toBeNull();
  });

  it("keeps the level, the search and the open messages, both ways", async () => {
    await renderViewer();
    fireEvent.click(button("1 MORE LINE"));
    type("ffmpeg");
    fireEvent.click(button(/^ERRORS/));
    const same = log();
    const was = () => [listed(), levels(), screen.getByLabelText("Search the log").value];
    const before = was();
    expect(before[0]).toEqual([4]);

    open();
    expect(was()).toEqual(before);
    expect(log()).toBe(same);

    exit();
    await settled();
    expect(was()).toEqual(before);
    type("");
    fireEvent.click(button(/^ALL/));
    expect(button("HIDE 1 LINE")).toBeInTheDocument();
  });

  it("has room for the names of the sources", async () => {
    await renderViewer();
    const columns = () => log().querySelector("[style*='grid-template-columns']").style.gridTemplateColumns;
    expect(columns()).toContain("10ch");

    open();
    expect(columns()).toContain("18ch");
  });
});

describe("LogViewer — the keyboard in full screen", () => {
  it("starts in the log, stays inside, and goes back to FULL SCREEN", async () => {
    await renderViewer();
    opener().focus();
    open();
    expect(document.activeElement).toBe(log());

    const inside = [...full().querySelectorAll("button, select, input, [tabindex]")].filter(e => !e.disabled);
    inside.at(-1).focus();
    key("Tab");
    expect(document.activeElement).toBe(inside[0]);
    key("Tab", { shiftKey: true });
    expect(document.activeElement).toBe(inside.at(-1));

    // In the middle it is the browser's to move, not stopped.
    inside[1].focus();
    expect(key("Tab")).toBe(true);
    expect(document.activeElement).toBe(inside[1]);

    key("Escape");
    await settled();
    expect(document.activeElement).toBe(opener());
  });

  it("comes back inside when the button it was on has gone", async () => {
    await renderViewer();
    open();
    type("job");
    button("Clear search").focus();
    fireEvent.click(button("Clear search"));
    expect(document.activeElement).toBe(document.body);

    key("Tab");

    expect(full().contains(document.activeElement)).toBe(true);
  });

  it("is let alone once it is closed", async () => {
    await renderViewer();
    open();
    exit();
    await settled();
    const state = window.history.state;

    expect(key("Tab")).toBe(true);
    key("Escape");
    await settled();
    expect(window.history.state).toEqual(state);
  });
});

describe("LogViewer — the source filter", () => {
  const source = () => screen.getByLabelText("Source");
  const choose = (name) => fireEvent.change(source(), { target: { value: name } });

  it("lists one source's lines, and the counts and COPY follow", async () => {
    await renderViewer();
    open();
    expect([...source().options].map(o => o.textContent))
      .toEqual(["All sources", "ffmpeg", "scanner", "worker"]);

    choose("ffmpeg");
    expect(listed()).toEqual([3, 4]);
    expect(levels()).toEqual(["ALL 2", "WARNINGS 1", "ERRORS 1"]);
    fireEvent.click(button("COPY"));
    await act(async () => {});
    expect(vi.mocked(copyText).mock.lastCall[0]).toContain("FFmpeg command:");
    expect(vi.mocked(copyText).mock.lastCall[0]).not.toMatch(/Queued|Worker|Job/);

    // Found in one line of each of two sources.
    type("failed");
    expect(listed()).toEqual([4]);
  });

  it("does not go on hiding lines on the page, which has no control for it", async () => {
    await renderViewer();
    open();
    choose("scanner");
    expect(listed()).toEqual([1]);

    exit();
    await settled();
    expect(listed()).toEqual([1, 2, 3, 4, 5]);
  });

  it("gives way to a job, as the level does: its link promises every line", async () => {
    await renderViewer();
    open();
    choose("worker");
    fireEvent.click(button(/^ERRORS/));
    expect(listed()).toEqual([5]);

    fireEvent.click(button("Job 3"));

    expect(listed()).toEqual([1, 2, 3, 5]);
    expect(source().value).toBe("");
    expect(button(/^ALL/)).toHaveAttribute("aria-pressed", "true");
  });

  it("is undone by SHOW ALL LINES", async () => {
    await renderViewer();
    open();
    choose("scanner");
    type("nothing like it");

    fireEvent.click(button("SHOW ALL LINES"));

    expect(listed()).toHaveLength(5);
  });
});

describe("LogViewer — text size and wrapping", () => {
  const size = () => log().style.fontSize;
  const own = `${themes.terminal.type.size.md}px`;
  const first = () => screen.getByText("FFmpeg failed (rc=1)").parentElement.style;

  it("changes the text a pixel at a time, between 10 and 18, in full screen only", async () => {
    await renderViewer();
    expect(size()).toBe(own);
    open();
    expect(size()).toBe(own);

    fireEvent.click(button("Larger text"));
    expect(size()).toBe(`${themes.terminal.type.size.md + 1}px`);

    for (let i = 0; i < 12; i++) fireEvent.click(button("Larger text"));
    expect(size()).toBe("18px");
    expect(button("Larger text")).toBeDisabled();
    for (let i = 0; i < 12; i++) fireEvent.click(button("Smaller text"));
    expect(size()).toBe("10px");
    expect(button("Smaller text")).toBeDisabled();

    exit();
    await settled();
    expect(size()).toBe(own);
  });

  it("keeps each message to one row with wrapping off, and scrolls what was folded", async () => {
    await renderViewer();
    open();
    expect(first().textOverflow).toBe("");
    expect(button("Wrap long lines")).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(button("Wrap long lines"));
    expect([first().whiteSpace, first().overflow, first().textOverflow]).toEqual(["pre", "hidden", "ellipsis"]);
    fireEvent.click(button("1 MORE LINE"));
    const folded = screen.getByText(/ffmpeg -f mp4/).parentElement.style;
    expect([folded.whiteSpace, folded.overflowX]).toEqual(["pre", "auto"]);

    exit();
    await settled();
    expect(first().textOverflow).toBe("");
  });

  it("remembers both in the browser", async () => {
    const { unmount } = await renderViewer();
    open();
    for (let i = 0; i < 3; i++) fireEvent.click(button("Larger text"));
    fireEvent.click(button("Wrap long lines"));
    const chosen = size();
    unmount();
    await settled();

    await renderViewer();
    open();

    expect(size()).toBe(chosen);
    expect(button("Wrap long lines")).toHaveAttribute("aria-pressed", "false");
  });

  it.each([["99", "maybe"], ["", ""], ["12.5", "TRUE"]])(
    "takes no notice of %j and %j left there", async (storedSize, storedWrap) => {
      localStorage.setItem("remuxarr.logTextSize", storedSize);
      localStorage.setItem("remuxarr.logWrap", storedWrap);
      await renderViewer();
      open();

      expect(size()).toBe(own);
      expect(button("Wrap long lines")).toHaveAttribute("aria-pressed", "true");
    });

  it("works without being remembered where the browser refuses storage", async () => {
    const refuse = () => { throw new DOMException("denied", "SecurityError"); };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(refuse);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(refuse);
    // What a click handler throws goes to the window, not to the test.
    const thrown = vi.fn((e) => e.preventDefault());
    window.addEventListener("error", thrown);
    await renderViewer();
    open();

    fireEvent.click(button("Larger text"));
    fireEvent.click(button("Wrap long lines"));
    window.removeEventListener("error", thrown);

    expect(thrown).not.toHaveBeenCalled();
    expect(size()).toBe(`${themes.terminal.type.size.md + 1}px`);
    expect(button("Wrap long lines")).toHaveAttribute("aria-pressed", "false");
  });
});

describe("LogViewer — full screen on a phone", () => {
  it("has the rest in a panel, which has the keyboard while it is open", async () => {
    await renderViewer(390);
    open();
    expect(screen.queryByRole("button", { name: "COPY" })).toBeNull();

    openPanel();
    expect(document.activeElement).toBe(button("DONE"));
    key("Tab", { shiftKey: true });
    expect(document.activeElement).toBe(button("CLEAR"));
    key("Tab");
    expect(document.activeElement).toBe(button("DONE"));
  });

  it.each([
    ["DONE", async () => { fireEvent.click(button("DONE")); await settled(); }],
    ["Escape", async () => { key("Escape"); await settled(); }],
    ["Back", back],
    ["a tap outside it", async () => { fireEvent.click(panel()); await settled(); }],
  ])("closes the panel and not full screen by %s", async (_, close) => {
    await renderViewer(390);
    open();
    openPanel();

    await close();

    expect(panel()).toBeNull();
    expect(full()).not.toBeNull();
    expect(window.history.state.overlays).toBe(1);
    expect(document.activeElement).toBe(button("Sources, text size and actions"));

    await back();
    expect(full()).toBeNull();
    expect(window.history.state.overlays).toBeUndefined();
  });

  it("does not close the panel for a tap inside it", async () => {
    await renderViewer(390);
    open();
    openPanel();
    fireEvent.click(panel().firstElementChild);
    expect(panel()).not.toBeNull();
  });

  it("filters by source and sizes the text from the panel", async () => {
    await renderViewer(390);
    open();
    openPanel();

    fireEvent.click(within(panel()).getByRole("button", { name: "scanner" }));
    expect(listed()).toEqual([1]);
    expect(within(panel()).getByRole("button", { name: "scanner" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(within(panel()).getByRole("button", { name: "All sources" }));
    expect(listed()).toHaveLength(5);

    fireEvent.click(button("Larger text"));
    expect(log().style.fontSize).toBe(`${themes.terminal.type.size.md + 1}px`);
    expect(within(panel()).getByText(String(themes.terminal.type.size.md + 1))).toBeInTheDocument();
  });

  it("starts without the panel the next time", async () => {
    await renderViewer(390);
    open();
    openPanel();
    await back();
    await back();
    open();
    expect(panel()).toBeNull();
  });

  it("does not have the panel open after being turned, left and turned back", async () => {
    const heard = new Set();
    let width = 390;
    const turnTo = async (to) => {
      width = to;
      act(() => heard.forEach(tell => tell()));
      await settled();
    };
    await renderViewer(390);
    cleanup();
    // As stubViewport, and telling those who listen.
    vi.stubGlobal("matchMedia", (q) => {
      const max = Number(/max-width:\s*(\d+)px/.exec(q)?.[1] ?? 0);
      const media = { get matches() { return width <= max; }, media: q };
      let tell;
      media.addEventListener = (_, fn) => heard.add(tell = () => fn(media));
      media.removeEventListener = () => heard.delete(tell);
      return media;
    });
    render(<ThemeProvider><LogViewer api="" toast={vi.fn()} /></ThemeProvider>);
    await act(async () => {});
    open();
    openPanel();

    await turnTo(900);
    expect(panel()).toBeNull();
    expect(full()).not.toBeNull();
    // The panel's step for Back has gone with it.
    expect(window.history.state.overlays).toBe(1);
    exit();
    await settled();
    await turnTo(390);
    open();

    expect(panel()).toBeNull();
  });

  it("wraps whatever was chosen on a wider window", async () => {
    localStorage.setItem("remuxarr.logWrap", "false");
    await renderViewer(390);
    open();
    expect(screen.getByText("FFmpeg failed (rc=1)").parentElement.style.textOverflow).toBe("");
  });

  it("says when it is not updating, which is otherwise in the panel", async () => {
    await renderViewer(390);
    open();
    expect(screen.queryByText("NOT UPDATING")).toBeNull();
    failing = true;

    await waitFor(() => expect(screen.getByText("NOT UPDATING")).toBeInTheDocument(), { timeout: 4000 });
  });

  it("has FULL SCREEN beside the heading, which keeps its name", async () => {
    await renderViewer(390);
    expect(screen.getByRole("heading", { name: "APPLICATION LOGS" })).toBeInTheDocument();
    expect(opener().style.minHeight).toBe("44px");
  });
});
