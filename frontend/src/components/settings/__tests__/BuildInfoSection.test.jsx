/**
 * Build info under Maintenance & Logs.
 *
 * The app reported a hardcoded version for the life of the project and
 * showed it nowhere, so the bug report template asked for something no user
 * could find. This is the place they find it, sitting beside the log viewer
 * because the same template asks for both.
 *
 * Two behaviours here are easy to get backwards and both matter to whoever
 * reads the resulting bug report:
 *
 *   • Copy writes the FULL sha, not the seven displayed. A report carrying
 *     seven characters is usually enough and occasionally ambiguous, and the
 *     failure is silent at the point it matters.
 *   • The copy works where the clipboard API is missing, which is the norm
 *     over plain HTTP on a LAN address — how most people reach this app. The
 *     button used to be hidden there. A button that silently does nothing is
 *     worse than no button, so a copy that fails says so, and the value stays
 *     rendered as selectable text either way. How copyText copies is
 *     saveText.test.js's; that this button really copies at a LAN address was
 *     checked in Chromium, as jsdom copies nothing.
 *
 * Renders null on failure rather than showing an error. A version line is
 * not worth an error state on a settings page: if health is unreachable the
 * user has a larger problem and the rest of the page will already say so.
 *
 * Verified by mutation, 9 applied, 9 killed. A tenth, the button rendered
 * when the clipboard is absent, is now what it should do.
 *
 *   • Copy writing commit_short instead of the full sha   → killed
 *   • Short commit rendered as the full sha               → killed
 *   • Failure rendering an error instead of null          → killed
 *   • version omitted from the displayed label            → killed
 *   • Button hidden when the clipboard is absent          → killed
 *   • The clipboard API called directly, not copyText     → killed
 *   • COPIED shown after a copy that failed               → killed
 *   • A copy that failed saying nothing                   → killed
 *   • SettingsPage not passing toast down                 → killed
 *
 * The last four survived the suite before their tests were written.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BuildInfoSection } from "../BuildInfoSection";
import { SettingsPage } from "../SettingsPage";
import { ThemeProvider } from "../../../theme";

const FULL = "94307cc1f2a3b4c5d6e7f8091a2b3c4d5e6f7081";

const HEALTH = {
  status: "ok",
  app: "Remuxarr",
  version: "v1.4.0",
  commit: FULL,
  commit_short: "94307cc",
};

const renderSection = (toast) =>
  render(
    <ThemeProvider>
    <BuildInfoSection api="" toast={toast} />
    </ThemeProvider>
  );

const NOT_COPIED = "Could not copy the build. Select the text beside COPY instead.";

/** A browser whose older way of copying works, or does not. Returns what it
 *  copied. jsdom has neither this nor navigator.clipboard, which is how a
 *  page at a LAN address finds things but for execCommand. */
const stubExecCommand = (works) => {
  const copied = [];
  document.execCommand = vi.fn(() => {
    if (works) copied.push(document.activeElement.value);
    return works;
  });
  return copied;
};

beforeEach(() => {
  global.fetch = vi.fn(() =>
    Promise.resolve({ ok: true, json: () => Promise.resolve(HEALTH) })
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  delete navigator.clipboard;
  delete document.execCommand;
  // Only the key a test here sets.
  localStorage.removeItem("remuxarr.settingsCategory");
});

describe("BuildInfoSection", () => {
  it("shows the version and the short commit", async () => {
    renderSection();

    const code = await screen.findByText(/v1\.4\.0/);
    expect(code.textContent).toBe("v1.4.0 (94307cc)");
  });

  it("keeps the full sha available on the element title", async () => {
    renderSection();

    const code = await screen.findByText(/v1\.4\.0/);
    expect(code.getAttribute("title")).toBe(FULL);
  });

  it("copies the full sha, not the seven shown", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    navigator.clipboard = { writeText };

    renderSection();
    const btn = await screen.findByRole("button", { name: /copy/i });
    await userEvent.click(btn);

    await waitFor(() => expect(writeText).toHaveBeenCalled());
    const written = writeText.mock.calls[0][0];
    expect(written).toContain(FULL);
    expect(written).toBe(`v1.4.0 ${FULL}`);
  });

  it("copies where the browser has no clipboard API", async () => {
    const copied = stubExecCommand(true);
    const toast = vi.fn();
    renderSection(toast);

    const btn = await screen.findByRole("button", { name: "COPY" });
    await userEvent.click(btn);

    await waitFor(() => expect(btn).toHaveTextContent("COPIED"));
    expect(copied).toEqual([`v1.4.0 ${FULL}`]);
    expect(toast).not.toHaveBeenCalled();
  });

  it("says when it could not copy", async () => {
    stubExecCommand(false);
    const toast = vi.fn();
    renderSection(toast);

    const btn = await screen.findByRole("button", { name: "COPY" });
    await userEvent.click(btn);

    await waitFor(() => expect(toast).toHaveBeenCalledWith(NOT_COPIED, "error"));
    expect(btn).toHaveTextContent("COPY");
    expect(btn).not.toHaveTextContent("COPIED");
  });

  it("says so through the Settings page's own toast", async () => {
    // The section alone cannot see the page failing to hand it one.
    stubExecCommand(false);
    localStorage.setItem("remuxarr.settingsCategory", "maintenance");
    global.fetch = vi.fn(async (url) => {
      const u = String(url);
      const body = u.includes("/api/health") ? HEALTH
        : u.includes("/api/settings/schema") ? []
        : u.includes("/api/logs/") ? { records: [], total: 0 }
        : { value: null, count: 0 };
      return { ok: true, json: async () => body };
    });
    const toast = vi.fn();
    render(<ThemeProvider><SettingsPage api="" toast={toast} /></ThemeProvider>);

    // The log viewer above it has a COPY of its own.
    const row = (await screen.findByText(/v1\.4\.0/)).parentElement;
    await userEvent.click(within(row).getByRole("button", { name: "COPY" }));

    await waitFor(() => expect(toast).toHaveBeenCalledWith(NOT_COPIED, "error"));
  });

  it("renders nothing when health cannot be reached", async () => {
    global.fetch = vi.fn(() => Promise.reject(new Error("network down")));

    const { container } = renderSection();

    await waitFor(() => expect(global.fetch).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  it("renders nothing when health returns a non-ok status", async () => {
    global.fetch = vi.fn(() =>
      Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({}) })
    );

    const { container } = renderSection();

    await waitFor(() => expect(global.fetch).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  /* ── The COPIED timer ──────────────────────────────────────────────────
   *
   * This was the last bare setTimeout in a handler left in the app, after
   * SettingsPage's save status and the four confirm buttons were all moved
   * to effects with cleanup. Asserted through vi.getTimerCount() rather than
   * through the label, because what changed is not what the label does — a
   * second copy does NOT restart the window either way — but how many timers
   * exist and whether they survive the section being unmounted, which is one
   * Settings category click away. */

  /* Rendered and awaited under REAL timers, then the clock is swapped before
   * the click: fake timers only track timers created after they are
   * installed, so arming first and clicking second is what puts the COPIED
   * timer where getTimerCount() can see it. fireEvent rather than userEvent
   * for the click itself, matching DangerZone.test.jsx — userEvent schedules
   * its own work on the timers being replaced and the two deadlock. */
  const readyToCopy = async () => {
    navigator.clipboard = { writeText: vi.fn(() => Promise.resolve()) };
    const view = renderSection();
    const btn = await screen.findByRole("button", { name: /copy/i });
    return { ...view, btn };
  };

  const clickCopy = async (btn) => {
    await act(async () => { fireEvent.click(btn); });
  };

  it("arms no timer until something is copied", async () => {
    /* Kills the mutant that drops the `if (!copied) return` guard: without
     * it the effect schedules a timer on mount and re-arms on every change,
     * which is invisible in the label — setCopied(false) when it is already
     * false is a no-op React bails out of — but leaves a timer running for
     * the life of the section. Fake timers are installed before render here,
     * unlike the tests below, so the mount pass is inside the window they
     * can see.
     *
     * Without ThemeProvider, which every other test here renders: it saves
     * the theme to localStorage as it mounts, and jsdom arms a timer for the
     * storage event whenever a save changes the stored value. Rendered with
     * it, this test counted that timer, and passed only after an earlier test
     * had saved the theme. The section reads the default theme from the
     * context instead. */
    vi.useFakeTimers();
    try {
      navigator.clipboard = { writeText: vi.fn(() => Promise.resolve()) };
      render(<BuildInfoSection api="" />);
      await act(async () => {});   // flush the health fetch, a microtask

      expect(screen.getByRole("button", { name: /copy/i })).toBeTruthy();
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("clears COPIED once the window lapses", async () => {
    const { btn } = await readyToCopy();

    vi.useFakeTimers();
    try {
      await clickCopy(btn);
      expect(btn).toHaveTextContent("COPIED");

      act(() => { vi.advanceTimersByTime(2100); });
      expect(btn).toHaveTextContent("COPY");
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps one timer for repeated copies rather than one per click", async () => {
    // The bare version stacked a timer per click, so the earliest one cleared
    // COPIED while a later one was still counting.
    const { btn } = await readyToCopy();

    vi.useFakeTimers();
    try {
      await clickCopy(btn);
      expect(vi.getTimerCount()).toBe(1);

      act(() => { vi.advanceTimersByTime(500); });
      await clickCopy(btn);
      expect(vi.getTimerCount()).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("drops the timer when the section unmounts", async () => {
    const { btn, unmount } = await readyToCopy();

    vi.useFakeTimers();
    try {
      await clickCopy(btn);
      expect(vi.getTimerCount()).toBe(1);

      unmount();
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });
});
