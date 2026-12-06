/**
 * HistoryPanel — the summary counts behind the tab badges.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * The badge counts came from the one fetch in this app with no protection on
 * it at all:
 *
 *   fetch(`${api}/api/history/summary`).then(r => r.json()).then(setCounts)
 *
 * No status check and no cleanup, in a component whose two neighbours —
 * useHistoryData and usePaginatedFetch — both carry generation guards and
 * abort controllers, with comments explaining at length why they are needed.
 *
 * Two things followed. Its effect re-runs on every historyRefreshKey bump,
 * and job completions bump it, so two requests could be in flight together
 * and the older one could land last, leaving badges that disagree with the
 * list under them until something else happened to refresh. And an HTTP
 * error parsed as data: every `d.success || 0` read undefined off the error
 * body, so a transient 500 rewrote all four badges to zero, over a list that
 * still had rows in it. The network-failure path was already correct — its
 * catch leaves the counts alone — so the two failure modes disagreed.
 *
 * These pin the counts on screen rather than the call count, per the
 * frontend testing note in tests/README.md.
 *
 * The setting-names tests are at the end: a setting's name in a Skipped or
 * a Dry Run line is shown as a chip, through SettingText. Each line shown as
 * it is survived the unchanged 817-test suite, and each is killed by the
 * test for its tab.
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { HistoryPanel } from "../HistoryPanel";
import { ThemeProvider } from "../../../theme";

const COUNTS_A = { success: 12, failed: 3, skipped: 4, dry_run: 5 };
const COUNTS_B = { success: 70, failed: 8, skipped: 9, dry_run: 1 };

/** Resolvers for the summary requests, in the order they were made. */
let summary;

/**
 * The summary endpoint is left pending so a test can choose the order the
 * answers arrive in; everything else answers immediately. The list is empty
 * and total is 0 so hasMore stays false and the scroll observer is never
 * constructed — jsdom has no IntersectionObserver.
 */
function mockApi() {
  summary = [];
  vi.stubGlobal("fetch", vi.fn(async (url) => {
    if (String(url).includes("/api/history/summary")) {
      return new Promise((resolve) => { summary.push(resolve); });
    }
    return { ok: true, status: 200, json: async () => ({ items: [], total: 0 }) };
  }));
}

/** Answer the Nth summary request with counts, or with an HTTP error. */
const answer = (n, counts) =>
  summary[n]({ ok: true, status: 200, json: async () => counts });
const fail = (n, status = 500) =>
  summary[n]({ ok: false, status, json: async () => ({ detail: "boom" }) });

function renderPanel(refreshKey = { key: 1, status: null }) {
  return render(
    <ThemeProvider>
      <HistoryPanel api="" historyRefreshKey={refreshKey}
                    onSelect={() => {}} onRetryAll={() => {}} onClearDryRun={() => {}} />
    </ThemeProvider>,
  );
}

/** The badge text for a tab, e.g. "SUCCESS12". Absent count means zero. */
const badge = (label) =>
  screen.getByRole("button", { name: new RegExp(`^${label}`) }).textContent;

/* jsdom has no IntersectionObserver, and this one records what it observes.
 * Stubbed for the whole file, not just the scroll tests below: without it the
 * counts tests would depend on this component never constructing an observer,
 * and would fail with a ReferenceError the moment it did — for a reason that
 * has nothing to do with what they assert. */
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
  observers = [];
  vi.stubGlobal("IntersectionObserver", FakeObserver);
});

describe("HistoryPanel — summary counts", () => {
  beforeEach(() => mockApi());

  it("shows the counts the server returned", async () => {
    renderPanel();
    await waitFor(() => expect(summary).toHaveLength(1));
    answer(0, COUNTS_A);

    await waitFor(() => expect(badge("SUCCESS")).toContain("12"));
    expect(badge("FAILED")).toContain("3");
  });

  it("does not let a slow earlier response overwrite a newer one", async () => {
    /* Two refreshes in flight together, the first answering last. Without a
     * cleanup guard the stale answer is simply the last writer, and the
     * badges end up disagreeing with the list beneath them. */
    const { rerender } = renderPanel({ key: 1, status: null });
    await waitFor(() => expect(summary).toHaveLength(1));

    rerender(
      <ThemeProvider>
        <HistoryPanel api="" historyRefreshKey={{ key: 2, status: null }}
                      onSelect={() => {}} onRetryAll={() => {}} onClearDryRun={() => {}} />
      </ThemeProvider>,
    );
    await waitFor(() => expect(summary).toHaveLength(2));

    answer(1, COUNTS_B);                       // the newer refresh lands first
    await waitFor(() => expect(badge("SUCCESS")).toContain("70"));

    answer(0, COUNTS_A);                       // the older one lands after it

    await waitFor(() => expect(badge("SUCCESS")).toContain("70"));
    expect(badge("FAILED")).toContain("8");
  });

  it("keeps the counts it has when a refresh returns an HTTP error", async () => {
    /* An error body has no success/failed/skipped/dry_run, so every `|| 0`
     * read undefined and all four badges went to zero — over a list that
     * still had rows in it. */
    const { rerender } = renderPanel({ key: 1, status: null });
    await waitFor(() => expect(summary).toHaveLength(1));
    answer(0, COUNTS_A);
    await waitFor(() => expect(badge("SUCCESS")).toContain("12"));

    rerender(
      <ThemeProvider>
        <HistoryPanel api="" historyRefreshKey={{ key: 2, status: null }}
                      onSelect={() => {}} onRetryAll={() => {}} onClearDryRun={() => {}} />
      </ThemeProvider>,
    );
    await waitFor(() => expect(summary).toHaveLength(2));
    fail(1);

    await waitFor(() => expect(badge("SUCCESS")).toContain("12"));
    expect(badge("FAILED")).toContain("3");
  });

  it("still updates the counts on a successful refresh", async () => {
    // The guards must not freeze the badges at whatever loaded first.
    const { rerender } = renderPanel({ key: 1, status: null });
    await waitFor(() => expect(summary).toHaveLength(1));
    answer(0, COUNTS_A);
    await waitFor(() => expect(badge("SUCCESS")).toContain("12"));

    rerender(
      <ThemeProvider>
        <HistoryPanel api="" historyRefreshKey={{ key: 2, status: null }}
                      onSelect={() => {}} onRetryAll={() => {}} onClearDryRun={() => {}} />
      </ThemeProvider>,
    );
    await waitFor(() => expect(summary).toHaveLength(2));
    answer(1, COUNTS_B);

    await waitFor(() => expect(badge("SUCCESS")).toContain("70"));
  });
});

/**
 * The infinite-scroll gate.
 *
 * Two guards decide whether scrolling can ask for another page: the sentinel
 * is rendered only when hasMore, and the observer effect returns early unless
 * hasMore. They are redundant — the effect's own `!sentinel` check already
 * covers the rendered guard, since React nulls the ref before effects run —
 * so removing either one alone changes nothing observable. Only removing both
 * reopens the loop these were written to prevent, where a page that serves no
 * rows leaves the offset where it was and the observer re-arms on every
 * loading transition against a request that can never advance.
 *
 * So this pins the pair rather than either clause, and says so, because a
 * later reader looking at one of them alone will find no test naming it and
 * has to know that is deliberate.
 */
describe("HistoryPanel — infinite scroll gate", () => {
  const row = (id) => ({ id, status: "success", file: { filename: `f${id}.mkv` } });

  /** A list server: `total` rows overall, served `page` at a time. */
  function mockList({ total, page }) {
    summary = [];
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/api/history/summary")) {
        return new Promise((resolve) => { summary.push(resolve); });
      }
      const offset = Number(new URL(u, "http://x").searchParams.get("offset") || 0);
      const items = Array.from(
        { length: Math.max(0, Math.min(page, total - offset)) },
        (_, i) => row(offset + i + 1),
      );
      return { ok: true, status: 200, json: async () => ({ items, total }) };
    }));
  }

  it("watches for the end of the list while pages remain", async () => {
    mockList({ total: 4, page: 2 });
    renderPanel();

    /* Same ordering as the two tests below: the observer is armed by a passive
     * effect that runs after the commit which put the row in the DOM, so this
     * waits for the arming rather than for the row. */
    await waitFor(() => expect(watching()).toBe(true));
  });

  it("loads the next page when the end of the list comes into view", async () => {
    // The positive control: without this, the test below would pass against a
    // component whose scrolling never loaded anything at all.
    mockList({ total: 4, page: 2 });
    renderPanel();
    /* Wait for the observer, not for the row. The row arriving in the DOM and
     * the observer being armed are two different moments: the rows are put
     * there by the commit, while the observer is created by a passive effect
     * that React flushes afterwards. waitFor wakes on DOM mutations, so
     * waiting on the text can return in the gap between the two, leaving
     * observers empty and `observers.at(-1)` undefined. That is what it did
     * on CI while passing here every time. The row is still covered — f4.mkv
     * below cannot appear unless f2.mkv did first. */
    await waitFor(() => expect(watching()).toBe(true));

    await act(async () => {
      observers.at(-1).cb([{ isIntersecting: true }]);
    });

    await waitFor(() => expect(screen.getByText("f4.mkv")).toBeInTheDocument());
  });

  it("stops watching once the last page has been served", async () => {
    /* The kill. With neither guard, the observer stays armed against an
     * offset that cannot advance, and re-arms on every loading transition —
     * one request per cycle, without end. */
    mockList({ total: 2, page: 2 });
    renderPanel();

    await waitFor(() => expect(screen.getByText("f2.mkv")).toBeInTheDocument());
    expect(watching()).toBe(false);
  });

  it("stops watching when a page serves no rows despite an unreached total", async () => {
    /* The exact shape the hooks guard against: the server counts rows it then
     * drops from the page. Nothing can advance the offset, so nothing should
     * be watching for more. */
    summary = [];
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/api/history/summary")) {
        return new Promise((resolve) => { summary.push(resolve); });
      }
      const offset = Number(new URL(u, "http://x").searchParams.get("offset") || 0);
      // First page serves rows; every later page is empty while total says 99.
      const items = offset === 0 ? [row(1), row(2)] : [];
      return { ok: true, status: 200, json: async () => ({ items, total: 99 }) };
    }));
    renderPanel();
    // Same race as above: wait for the observer to be armed, not for the row.
    await waitFor(() => expect(watching()).toBe(true));

    await act(async () => {
      observers.at(-1).cb([{ isIntersecting: true }]);
    });

    await waitFor(() => expect(watching()).toBe(false));
  });
});

/**
 * The Retry All button.
 *
 * Retry All re-queues failed rows only — queue.retry_all_failed leaves
 * cancelled rows alone, since cancelled records a removal the user asked for.
 * The Failed tab still lists both, so the summary carries two numbers and they
 * drive different things: the badge and the header show `failed`, which has
 * to agree with the rows, and the button is gated on `failed_only`. Gated on
 * `failed`, it is offered over a tab of cancelled rows where pressing it
 * re-queues nothing.
 *
 * Both ways of wiring the wrong number to the button survived the whole
 * 559-test suite before these were written: gating on `failed`, and reading
 * `failed` into `failed_only`. The second test kills both, and the first is
 * its positive control — without it, a panel that never rendered the button
 * would pass. Reading `failed_only` into the badge was already killed by the
 * counts tests above, though only because their summaries carry no
 * `failed_only`. Both tests here catch it too, with the two numbers
 * different, in openFailedTab's wait for the badge.
 */
describe("HistoryPanel — Retry All", () => {
  const row = (id, status) => ({ id, status, file: { filename: `ep${id}.mkv` } });
  const retryAll = () => screen.queryByRole("button", { name: /RETRY ALL/ });

  /** Serves `rows` to the Failed tab only; the summary waits to be answered. */
  function mockFailedTab(rows) {
    summary = [];
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/api/history/summary")) {
        return new Promise((resolve) => { summary.push(resolve); });
      }
      const status = new URL(u, "http://x").searchParams.get("status");
      const items = status === "failed" ? rows : [];
      return { ok: true, status: 200, json: async () => ({ items, total: items.length }) };
    }));
  }

  /** Render, load the counts, then switch to the Failed tab. */
  async function openFailedTab(counts, onRetryAll = () => {}) {
    render(
      <ThemeProvider>
        <HistoryPanel api="" historyRefreshKey={{ key: 1, status: null }}
                      onSelect={() => {}} onRetryAll={onRetryAll} onClearDryRun={() => {}} />
      </ThemeProvider>,
    );
    await waitFor(() => expect(summary).toHaveLength(1));
    answer(0, counts);
    // The counts have to be in before the tab switch, or a missing button
    // would only mean they had not arrived yet.
    await waitFor(() => expect(badge("FAILED")).toContain(String(counts.failed)));
    fireEvent.click(screen.getByRole("button", { name: /^FAILED/ }));
  }

  it("is offered when the Failed tab holds failed rows", async () => {
    const onRetryAll = vi.fn();
    mockFailedTab([row(1, "failed"), row(2, "cancelled")]);
    await openFailedTab(
      { success: 0, failed: 2, failed_only: 1, skipped: 0, dry_run: 0 }, onRetryAll,
    );

    await waitFor(() => expect(retryAll()).toBeInTheDocument());
    fireEvent.click(retryAll());
    expect(onRetryAll).toHaveBeenCalledTimes(1);
  });

  it("is not offered over cancelled rows alone, which the counts still include", async () => {
    mockFailedTab([row(1, "cancelled"), row(2, "cancelled")]);
    await openFailedTab({ success: 0, failed: 2, failed_only: 0, skipped: 0, dry_run: 0 });

    // Only the Failed tab is served these rows, so seeing them means the
    // switch has happened and the button's absence is the gate's doing.
    await waitFor(() => expect(screen.getByText("ep2.mkv")).toBeInTheDocument());
    expect(retryAll()).toBeNull();
    expect(badge("FAILED")).toContain("2");
    expect(screen.getByText("HISTORY").nextSibling).toHaveTextContent(/^2$/);
  });
});


/** Each side of an element's own border as styled: [style, width, colour]. */
const edges = (el) => ["Top", "Right", "Bottom", "Left"].map(side => [
  el.style[`border${side}Style`], el.style[`border${side}Width`], el.style[`border${side}Color`],
]);

describe("HistoryPanel — the selected tab's outline", () => {
  /* The tabs were styled with the border shorthand plus borderRight: "none".
   * On first render React applied both, so the selected tab had no right
   * edge. Switching tabs changed only the shorthand's colour, and React
   * re-applied the shorthand alone, which reset every side: the edge came
   * back and the strip's borders doubled. Neither was the intended look.
   * Both tests read the inline style, which is where the bug lived.
   *
   * Each waits for the list its tab loads before it ends; the load otherwise
   * lands after the test, outside act(), which src/test/setup.js fails. */
  beforeEach(() => mockApi());

  /** Render, and wait for the Success tab's (empty) list to arrive. */
  async function renderLoaded() {
    renderPanel();
    await screen.findByText("No success items");
  }

  it("is drawn in the tab's colour on all four sides on first render", async () => {
    await renderLoaded();
    const success = screen.getByRole("button", { name: /^SUCCESS/ });

    const [top, right, bottom, left] = edges(success);
    expect(top[0]).toBe("solid");
    expect([right, bottom, left]).toEqual([top, top, top]);
  });

  it("moves to the tab that was clicked", async () => {
    await renderLoaded();
    const pressed = () => ["SUCCESS", "SKIPPED", "FAILED", "DRY RUN"].map(label =>
      screen.getByRole("button", { name: new RegExp(`^${label}`) }).getAttribute("aria-pressed"));

    expect(pressed()).toEqual(["true", "false", "false", "false"]);
    fireEvent.click(screen.getByRole("button", { name: /^FAILED/ }));
    expect(pressed()).toEqual(["false", "false", "true", "false"]);
    await screen.findByText("No failed items");
  });

  it("looks the same after switching away and back", async () => {
    await renderLoaded();
    const success = screen.getByRole("button", { name: /^SUCCESS/ });
    const before = edges(success);

    fireEvent.click(screen.getByRole("button", { name: /^SKIPPED/ }));
    await screen.findByText(/^No skipped files/);
    fireEvent.click(success);
    await screen.findByText("No success items");

    expect(edges(success)).toEqual(before);
  });
});


describe("HistoryPanel — the header on a narrow screen", () => {
  /* HISTORY, the count, the four tabs and RETRY ALL or CLEAR ALL shared one
   * row, which needs 517px to 679px depending on the theme and the counts,
   * measured in Chrome. The panel is the screen's width on a phone and half
   * the window on a desktop, so below that the tabs broke their labels, and
   * DRY RUN and the action ran past the panel's edge, out of reach. The tabs
   * now have a row of their own, filled edge to edge, and the action sits on
   * the title row. Measured after, in every theme from 320px to 1280px with
   * five-digit counts, nothing breaks or runs out. Always two rows, so the
   * header does not reflow when the action comes and goes.
   *
   * Verified by mutation: the tabs back on the title row, the tabs not
   * filling theirs, the action moved down beside the tabs, and either
   * action's label free to break, all survived the suite without this block
   * and are killed by it. */
  beforeEach(() => mockApi());

  const titleRow = () => screen.getByText("HISTORY").parentElement;
  const tabs = () => screen.getByRole("group", { name: "History" });

  /** Load counts that offer both actions, then open the given tab. */
  async function openTab(label) {
    renderPanel();
    await waitFor(() => expect(summary).toHaveLength(1));
    answer(0, { success: 3, failed: 2, failed_only: 2, skipped: 1, dry_run: 4 });
    await waitFor(() => expect(badge("DRY RUN")).toContain("4"));
    fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${label}`) }));
  }

  it("gives the tabs a row of their own, which they fill", async () => {
    await openTab("SUCCESS");

    const row = tabs().parentElement;
    expect(row.parentElement).toBe(titleRow());
    expect(row.style.flexBasis).toBe("100%");
    expect(tabs().style.width).toBe("100%");
  });

  it("keeps RETRY ALL on the title row, whole", async () => {
    await openTab("FAILED");

    const retry = await screen.findByRole("button", { name: /RETRY ALL/ });
    expect(tabs().parentElement.contains(retry)).toBe(false);
    expect(retry.parentElement.parentElement).toBe(titleRow());
    expect(retry.style.whiteSpace).toBe("nowrap");
  });

  it("keeps CLEAR ALL on the title row, whole", async () => {
    await openTab("DRY RUN");

    const clear = await screen.findByRole("button", { name: /CLEAR ALL/ });
    expect(tabs().parentElement.contains(clear)).toBe(false);
    expect(clear.parentElement.parentElement).toBe(titleRow());
    expect(clear.style.whiteSpace).toBe("nowrap");
  });
});

/* A setting's name in a Skipped or Dry Run line is shown as a chip. Each
 * tab's row names a different setting, so a chip found on the wrong tab, or
 * one line going through SettingText and the other not, is visible. */
describe("HistoryPanel — setting names", () => {
  const ROWS = {
    skipped: [{ id: 1, status: "skipped", file: { filename: "flash.flv" },
                reason: "Remuxarr cannot write FLV files, so this one is left as it is. "
                        + "Turn on ⟦Prefer MP4 Container⟧ to convert it." }],
    dry_run: [{ id: 2, status: "dry_run", file: { filename: "tagged.mkv" },
                reason: "Remove 1 audio track, as ⟦Tags an MP4 Can't Hold⟧ says" }],
  };

  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/api/history/summary")) {
        return { ok: true, status: 200,
                 json: async () => ({ success: 0, failed: 0, skipped: 1, dry_run: 1 }) };
      }
      const items = ROWS[new URL(u, "http://x").searchParams.get("status")] || [];
      return { ok: true, status: 200, json: async () => structuredClone({ items, total: items.length }) };
    }));
  });

  const openTab = async (label) => {
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${label}`) }));
  };

  it("shows a skipped file's setting as a chip", async () => {
    await openTab("SKIPPED");

    expect((await screen.findByText("Prefer MP4 Container")).style.whiteSpace).toBe("nowrap");
  });

  it("shows a dry run's setting as a chip", async () => {
    await openTab("DRY RUN");

    expect((await screen.findByText("Tags an MP4 Can't Hold")).style.whiteSpace).toBe("nowrap");
  });
});
