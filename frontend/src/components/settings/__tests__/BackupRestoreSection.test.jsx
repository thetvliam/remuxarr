/**
 * BackupRestoreSection — the import confirmation window.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * Importing settings overwrites every key present in the file, so it is
 * behind the same two-click confirm as the destructive actions elsewhere.
 * None of it was tested: deleting the auto-cancel outright left all 466
 * tests passing, on the one confirm in the app guarding an action that
 * rewrites the whole configuration.
 *
 * The window here is deliberately not the shared CONFIRM_MS. It asks the
 * user to read a filename and decide whether to overwrite everything they
 * have, which the source records as not a four-second decision, so it runs
 * on IMPORT_CONFIRM_MS instead. Read from the constant rather than written
 * as a number, because a literal is how the two drift apart.
 *
 * What lapsing has to clear is the subtle part, and the reason this is not
 * just "setConfirming(false)". A file input fires no change event when you
 * re-pick the file already in it. So when only `confirming` was reset, the
 * input kept its value — and after letting the window lapse, pressing
 * IMPORT… reopened the picker, choosing the same file did nothing at all,
 * and the button looked broken until the user happened to pick a different
 * one.
 *
 * Nothing tested that until "lets the same file be picked again once the
 * window lapses". Verified by mutation, 2 applied: the lapse leaving the
 * input's value survived the whole suite before that test and is killed by
 * it. The lapse also dropped the staged file; removing that survived the
 * test too, and could not have failed anything, because only the confirming
 * click reads the staged file and the window re-arms only through a new
 * pick, which replaces it. The line was removed rather than kept.
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BackupRestoreSection } from "../BackupRestoreSection";
import { ThemeProvider } from "../../../theme";
import { IMPORT_CONFIRM_MS } from "../../../constants";
import { stubViewport } from "../../../test/viewport";

const API = "http://backend";

let calls;

const setup = () => {
  const toast = vi.fn();
  const onImported = vi.fn();
  render(
    <ThemeProvider>
      <BackupRestoreSection api={API} toast={toast} onImported={onImported} />
    </ThemeProvider>,
  );
  return { toast, onImported };
};

/** The import button, whatever state it is in. */
const importBtn = () =>
  screen.getByRole("button", { name: /IMPORT…|CLICK AGAIN TO CONFIRM|IMPORTING…/ });

/** The hidden file input, which has no accessible role to query by. */
const fileInput = () => document.querySelector('input[type="file"]');

/** Stage a file the way the picker would. */
const pickFile = (name = "settings.json") => {
  const file = new File(['{"scan_paths":[]}'], name, { type: "application/json" });
  fireEvent.change(fileInput(), { target: { files: [file] } });
  return file;
};

beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url, opts) => {
    calls.push({ url: String(url), method: opts?.method });
    return { ok: true, status: 200, json: async () => ({ applied: 3, skipped: 0 }) };
  }));
});

describe("BackupRestoreSection — import confirmation", () => {
  it("arms rather than importing when a file is picked", () => {
    setup();
    pickFile();

    expect(importBtn()).toHaveTextContent(/CLICK AGAIN TO CONFIRM/);
    expect(calls.some(c => c.url.includes("/api/settings/import"))).toBe(false);
  });

  it("imports on the confirming click", async () => {
    setup();
    pickFile();

    await act(async () => { fireEvent.click(importBtn()); });

    expect(calls.some(c => c.url.includes("/api/settings/import") && c.method === "POST")).toBe(true);
  });

  it("disarms itself once the confirmation window lapses", async () => {
    /* Fake timers go in BEFORE the file is picked. Picking is what schedules
     * the timeout, so installing them afterwards leaves a real timer running
     * that advanceTimersByTime does not control — the button then never
     * stands down and the test fails against correct code. */
    vi.useFakeTimers();
    try {
      setup();
      pickFile();
      expect(importBtn()).toHaveTextContent(/CLICK AGAIN TO CONFIRM/);

      act(() => { vi.advanceTimersByTime(IMPORT_CONFIRM_MS - 100); });
      expect(importBtn()).toHaveTextContent(/CLICK AGAIN TO CONFIRM/);

      act(() => { vi.advanceTimersByTime(200); });
      expect(importBtn()).toHaveTextContent(/^IMPORT…$/);
    } finally {
      vi.useRealTimers();
    }
    expect(calls.some(c => c.url.includes("/api/settings/import"))).toBe(false);
  });

  it("lets the same file be picked again once the window lapses", async () => {
    /* The bug the lapse's clearing exists for, reproduced. fireEvent.change
     * cannot show it: it fires whatever the input holds. user-event's upload
     * gives the input a real value and, like a browser, fires no change when
     * the file picked is the one already in it, so without the clearing the
     * second pick does nothing and the button stays at IMPORT….
     *
     * Fake timers that also advance with real time, and user-event told to
     * advance them: with plain fakes, user-event waits on timers the test
     * has replaced and never returns (see DangerZone.test.jsx). */
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      setup();
      const file = new File(['{"scan_paths":[]}'], "settings.json", { type: "application/json" });

      await user.upload(fileInput(), file);
      expect(importBtn()).toHaveTextContent(/CLICK AGAIN TO CONFIRM/);

      act(() => { vi.advanceTimersByTime(IMPORT_CONFIRM_MS + 100); });
      expect(importBtn()).toHaveTextContent(/^IMPORT…$/);

      await user.upload(fileInput(), file);
      expect(importBtn()).toHaveTextContent(/CLICK AGAIN TO CONFIRM/);
    } finally {
      vi.useRealTimers();
    }
    expect(calls.some(c => c.url.includes("/api/settings/import"))).toBe(false);
  });

  it("a timer from an earlier confirmation cannot disarm a fresh one", async () => {
    /* What the cleanup on the effect is for, and the failure DangerZone's
     * comment calls critical. Confirming an import leaves that window's
     * timer pending; without clearTimeout it fires later and clears whatever
     * has been staged since, so a file picked seconds after an import would
     * silently disarm itself partway through its own window.
     *
     * Timed to land between the two: past the first window, short of the
     * second. */
    vi.useFakeTimers();
    try {
      setup();
      pickFile("first.json");
      await act(async () => { fireEvent.click(importBtn()); });   // confirms, disarms

      act(() => { vi.advanceTimersByTime(IMPORT_CONFIRM_MS - 200); });
      pickFile("second.json");                                     // re-arms
      expect(importBtn()).toHaveTextContent(/CLICK AGAIN TO CONFIRM/);

      // Enough for the FIRST window to have elapsed, not the second.
      act(() => { vi.advanceTimersByTime(300); });
      expect(importBtn()).toHaveTextContent(/CLICK AGAIN TO CONFIRM/);
    } finally {
      vi.useRealTimers();
    }
  });
});

/* An import skips a value of the wrong kind, as it skips a key it does not
 * know, and applies the rest (settings.setting_problem). The toast says which
 * were skipped and turns to a warning, since a setting the file meant to
 * change has not. Verified by mutation, 2 applied 2 killed, each surviving
 * the 773-test suite first: the invalid values left out of the toast, and the
 * toast staying a success.
 *
 * A file whose setting profiles can't be taken is refused whole, and the reason
 * is in the reply alone. The toast gives it, as for a file that is no export at
 * all. Verified by mutation, 3 applied 3 killed, each surviving the 1252-test
 * suite first: the reason left out, the toast called a success, and the reply
 * taken for an import. */
describe("BackupRestoreSection — the import's summary", () => {
  const importReplying = async (reply, status = 200) => {
    vi.stubGlobal("fetch", vi.fn(async () => (
      { ok: status === 200, status, json: async () => reply })));
    const { toast, onImported } = setup();
    pickFile();
    await act(async () => { fireEvent.click(importBtn()); });
    expect(onImported).toHaveBeenCalledTimes(status === 200 ? 1 : 0);
    return toast;
  };

  it("names the values it skipped as invalid, as a warning", async () => {
    const toast = await importReplying({
      applied: 2, skipped: 1, invalid: 2,
      invalid_keys: {
        keep_subtitle_languages: "keep_subtitle_languages must be a list of text",
        prefer_mp4_container: "prefer_mp4_container must be true or false",
      },
    });

    expect(toast).toHaveBeenCalledWith(
      "Imported 2 settings — 1 unrecognized key skipped — 2 invalid values skipped "
      + "(keep_subtitle_languages, prefer_mp4_container)",
      "warning",
    );
  });

  it("stays a success when nothing was invalid", async () => {
    const toast = await importReplying({ applied: 3, skipped: 0, invalid: 0, invalid_keys: {} });

    expect(toast).toHaveBeenCalledWith("Imported 3 settings", "success");
  });

  it("says why when nothing was imported", async () => {
    const detail = "Nothing was imported. profiles: two are called Anime.";
    const toast = await importReplying({ detail }, 400);

    expect(toast).toHaveBeenCalledWith(detail, "error");
    expect(toast).toHaveBeenCalledTimes(1);
  });
});

describe("BackupRestoreSection — on a phone and on a desktop", () => {
  /* Both rows are ActionRows. They used to keep EXPORT and IMPORT… beside
   * their text at every width, which at 320px squeezed the descriptions to
   * as little as 152px (measured in Chromium, soft theme). On a phone the
   * button now goes below the text, on a desktop beside it; jsdom has no
   * layout, so this pins the direction each row asks for. Verified by
   * mutation: the export row put back to its hand-written markup survived
   * the suite without this and is killed by it. */
  it.each([[390, "column"], [1280, "row"]])("at %ipx lays out both rows as a %s", (width, direction) => {
    stubViewport(width);
    setup();

    expect(screen.getByRole("button", { name: "EXPORT" }).parentElement.style.flexDirection).toBe(direction);
    expect(importBtn().parentElement.style.flexDirection).toBe(direction);
  });
});

describe("BackupRestoreSection — the secrets option", () => {
  /* "Include connection secrets" is the page's shared OnOffSwitch now, where
   * it was a checkbox. On by default, and switched off the download leaves
   * the secrets out; nothing tested either. The download is a link the
   * section clicks, so the test reads the link it would have followed.
   * Verified by mutation: the switch no longer changing the option survived
   * the suite before this and is killed by it. */
  it("exports with secrets by default, and without them once switched off", () => {
    const hrefs = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function () { hrefs.push(this.getAttribute("href")); });
    setup();
    const exportBtn = screen.getByRole("button", { name: "EXPORT" });

    fireEvent.click(exportBtn);
    fireEvent.click(screen.getByRole("switch", { name: /Include connection secrets/ }));
    fireEvent.click(exportBtn);

    expect(hrefs).toEqual([
      `${API}/api/settings/export?include_secrets=true`,
      `${API}/api/settings/export?include_secrets=false`,
    ]);
  });
});
