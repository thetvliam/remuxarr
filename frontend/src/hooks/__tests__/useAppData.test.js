/**
 * useAppData — routing, toasts, and history invalidation.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * useAppData is the single source of truth for the whole app and had no
 * tests: 8 mutations, 8 survivors. Three of its behaviours are documented
 * bug fixes whose incident notes live in the source and nowhere else:
 *
 *   toast tone      — the value was stored under `color` while Toasts.jsx read
 *                     `tone`, so every toast silently fell back to the accent
 *                     colour and a failed job looked like a successful save.
 *                     A lookup miss returns a real colour, so nothing failed
 *                     loudly.
 *
 *   setPage guard   — clicking the tab you were already on pushed a duplicate
 *                     history entry, so Back needed one press per click before
 *                     doing anything visible.
 *
 *   invalidateHistory — the raw setHistoryRefreshKey incantation was written
 *                     out by hand at every call site and four sites that
 *                     needed it did not have it. The status argument is what
 *                     lets an unrelated tab skip the refetch, so BOTH halves
 *                     matter: the key must change identity, and the status
 *                     must be carried through.
 *
 * useWebSocket is mocked out — this file is about the hook's own state
 * transitions, not its transport. The mock records the URL it is given, so
 * the address the hook connects to can still be checked.
 *
 * Routing now lives in useRouting, which useAppData calls and passes
 * through unchanged. Its tests stay here and drive it through useAppData's
 * return, which is how App reaches it, so they cover the hand-over too.
 *
 * ROUTING — 14 mutants applied, 14 killed. Each was run against
 * the whole suite in useAppData.js before the move and in useRouting.js
 * after it, with the same result both times:
 *
 *   • setPage's same-page early return removed       → killed
 *   • "themes" dropped from VALID_PAGES              → killed (and App.test)
 *   • a stateless popstate forced to "dashboard"     → killed (and App.test)
 *   • a refused Back not pushing the entry back      → killed
 *   • the leaveGuarded exemption never cleared       → killed
 *   • leaveGuarded not setting the exemption         → killed
 *   • unregistering leaving the guard in place       → killed
 *   • setModal(null) stepping back with nothing open → killed
 *   • the Forge-on-entry effect disabled             → killed
 *   • useAppData's return dropping leaveGuarded      → killed
 *   • useAppData's return dropping setModal          → killed
 *   • a second setModal on an open modal pushing again → killed
 *   • the closedByUserRef suppression removed          → killed
 *   • the initial replaceState removed                 → killed
 *
 * The last three survived the move and the whole suite until three tests
 * were written for them: "enriching an open modal adds no second history
 * entry", "a Back it issued itself does not close a modal opened before it
 * arrived" and "rewrites the address on load to the page it shows".
 *
 * REVIEW BADGE COUNT — 3 mutants applied, 2 killed by assertion, 1 by crash:
 *
 *   • reviewBadgeCount drops languageReviewCount  → killed (2 tests)
 *   • the ?? 0 fallbacks removed, giving NaN      → killed
 *   • optional chaining on `lr` removed           → killed BY CRASH ONLY
 *
 * The third is worth reading before editing that block. A response without
 * language_review makes it throw, and the throw lands in fetchAll's
 * floating promise: vitest reports an unhandled rejection and exits
 * non-zero while every single test still passes. Read the totals alone and
 * that looks like a healthy run. It is the reason the block uses optional
 * chaining rather than an `if (lr)` guard — the guard version turns the
 * same mistake into that crash, where this version turns it into NaN,
 * which "still counts manual-review items when stats omits the backlog"
 * catches as an ordinary failure.
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* useAppData opens a WebSocket on mount. Stub it before importing the hook:
 *the transport has its own surface and is not what these tests are about. */
/* The handler itself is captured so the message cases can be driven
 * directly. vi.hoisted is required: a plain const would still be in its
 * temporal dead zone when vi.mock's factory is hoisted above the imports. */
const ws = vi.hoisted(() => ({ onMessage: null, url: null }));
vi.mock("../useWebSocket", () => ({
  useWebSocket: (url, onMessage) => { ws.url = url; ws.onMessage = onMessage; return true; },
}));

const { useAppData, TOAST_MS, REASON_TOAST_MS, SCAN_QUEUE_GAP_MS } = await import("../useAppData");
const { useActions } = await import("../useActions");

/* ── Harness ────────────────────────────────────────────────────────────── */

beforeEach(() => {
  // Every mount calls fetchAll, which fans out over several endpoints.
  vi.stubGlobal("fetch", vi.fn(async () => ({
    ok: true,
    json: async () => ({ value: false, items: [], total: 0 }),
  })));
  // replaceState, not `location.hash = ""` — the latter queues an ASYNC
  // popstate that lands mid-mount and drags the page back to "dashboard".
  window.history.replaceState(null, "", "/");
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  vi.useRealTimers();
});

/* Assigning window.location.hash fires a popstate whose event.state is null,
 * which the hook's popstate handler resolves to "dashboard" regardless of the
 * URL (see the routing finding in the Phase 3 report). replaceState sets the
 * fragment WITHOUT firing popstate, which is what a real page load looks
 * like — the fragment is already there and no navigation event has occurred. */
function setHash(hash) {
  window.history.replaceState(null, "", hash);
}

/** Mount the hook and let its on-mount effects settle. */
async function mount() {
  const rendered = renderHook(() => useAppData());
  await act(async () => { await Promise.resolve(); });
  return rendered;
}

/* ── Routing: hash parsing ──────────────────────────────────────────────── */

describe("useAppData — initial page from hash", () => {
  it("lands on the page named in the hash", async () => {
    setHash("#settings");
    const { result } = await mount();
    expect(result.current.page).toBe("settings");
  });

  it("falls back to dashboard for an unknown hash", async () => {
    // A stale bookmark or a typo must not leave the app rendering nothing:
    // App.jsx switches on `page` and has no default branch.
    setHash("#nonsense");
    const { result } = await mount();
    expect(result.current.page).toBe("dashboard");
  });

  it("lands on the developer theme editor when its fragment is used", async () => {
    // #themes is absent from AppHeader's NAV_ITEMS by design, so this set is
    // the only thing that makes the route reachable at all. Drop the entry
    // and the editor does not 404 or warn — it silently resolves to the
    // dashboard, which looks exactly like the route never existing.
    setHash("#themes");
    const { result } = await mount();
    expect(result.current.page).toBe("themes");
  });

  it("falls back to dashboard when there is no hash at all", async () => {
    const { result } = await mount();
    expect(result.current.page).toBe("dashboard");
  });
  it("rewrites the address on load to the page it shows", async () => {
    /* A stale or mistyped fragment is corrected in the address bar, and the
     * first entry carries the app's own state, so the URL names the page
     * on screen. What the comment once gave as the reason, that Back to
     * this entry could not restore the page without the state, stopped
     * being true when a stateless Back began reading the URL: see
     * "a stateless popstate honours the URL" below. */
    setHash("#nonsense");
    await mount();

    expect(window.location.hash).toBe("#dashboard");
    expect(window.history.state).toEqual({ page: "dashboard", modal: false });
  });
});

/* ── Routing: setPage ───────────────────────────────────────────────────── */

describe("useAppData — setPage", () => {
  it("navigating pushes exactly one history entry", async () => {
    const push = vi.spyOn(window.history, "pushState");
    const { result } = await mount();
    push.mockClear();

    act(() => { result.current.setPage("settings"); });

    expect(result.current.page).toBe("settings");
    expect(push).toHaveBeenCalledTimes(1);
  });

  it("re-selecting the current page pushes nothing", async () => {
    // Otherwise Back needs one press per click before it does anything
    // visible, and the button reads as broken rather than slow.
    const push = vi.spyOn(window.history, "pushState");
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    push.mockClear();

    act(() => { result.current.setPage("settings"); });
    act(() => { result.current.setPage("settings"); });

    expect(push).not.toHaveBeenCalled();
    expect(result.current.page).toBe("settings");
  });
});

/* ── Routing: setModal ──────────────────────────────────────────────────── */

describe("useAppData — setModal", () => {
  it("closing when nothing is open does not touch history", async () => {
    // A spurious history.back() navigates the app away from the current page.
    const back = vi.spyOn(window.history, "back").mockImplementation(() => {});
    const { result } = await mount();
    back.mockClear();

    act(() => { result.current.setModal(null); });

    expect(back).not.toHaveBeenCalled();
  });

  it("closing an open modal steps history back once", async () => {
    const back = vi.spyOn(window.history, "back").mockImplementation(() => {});
    const { result } = await mount();
    act(() => { result.current.setModal({ id: 1 }); });
    back.mockClear();

    act(() => { result.current.setModal(null); });

    expect(result.current.modal).toBeNull();
    expect(back).toHaveBeenCalledTimes(1);
  });
  it("enriching an open modal adds no second history entry", async () => {
    // Replacing an open modal's contents is not a second modal, so it adds
    // no entry and one Back still closes it. (openDetail's late record goes
    // through enrichModal instead; see "a detail's late load" below.)
    const push = vi.spyOn(window.history, "pushState");
    const { result } = await mount();
    act(() => { result.current.setModal({ id: 1 }); });
    push.mockClear();

    act(() => { result.current.setModal({ id: 1, planned_actions: [] }); });

    expect(push).not.toHaveBeenCalled();
    expect(result.current.modal).toEqual({ id: 1, planned_actions: [] });
  });

  it("a Back it issued itself does not close a modal opened before it arrived", async () => {
    /* Closing calls history.back(), and the browser delivers the popstate
     * later. If a modal opens in between, that popstate lands on the
     * closed modal's entry, which is a modal entry, and handled as an
     * ordinary forward-into-a-modal it would close the new one. The
     * one-shot closedByUserRef is what makes the hook ignore it.
     *
     * history.back() is stubbed, as elsewhere in this file, and the
     * popstate the browser would deliver is dispatched by hand. */
    vi.spyOn(window.history, "back").mockImplementation(() => {});
    const { result } = await mount();
    act(() => { result.current.setModal({ id: 1 }); });
    act(() => { result.current.setModal(null); });
    act(() => { result.current.setModal({ id: 2 }); });

    await act(async () => {
      window.dispatchEvent(new PopStateEvent("popstate", {
        state: { page: "dashboard", modal: true },
      }));
    });

    expect(result.current.modal).toEqual({ id: 2 });
  });
});

/* ── Toasts ─────────────────────────────────────────────────────────────── */

describe("useAppData — toasts", () => {
  it("stores the tone under the key Toasts.jsx reads", async () => {
    // Stored as `color` instead, every toast fell back to the accent colour
    // and a failure was indistinguishable from a success.
    const { result } = await mount();

    act(() => { result.current.toast("Job failed", "bad"); });

    expect(result.current.toasts).toHaveLength(1);
    expect(result.current.toasts[0]).toMatchObject({ msg: "Job failed", tone: "bad" });
    expect(result.current.toasts[0].tone).toBe("bad");
  });

  it("keeps at most the last eight toasts", async () => {
    const { result } = await mount();

    act(() => {
      for (let i = 0; i < 12; i++) result.current.toast(`msg ${i}`, "info");
    });

    expect(result.current.toasts).toHaveLength(8);
    expect(result.current.toasts[0].msg).toBe("msg 4");
    expect(result.current.toasts[7].msg).toBe("msg 11");
  });

  it("a toast dismisses itself, leaving the others alone", async () => {
    const { result } = await mount();

    act(() => { result.current.toast("first", "info"); });
    // Space the toasts apart so only the first one's timer elapses.
    act(() => { vi.advanceTimersByTime(2000); });
    act(() => { result.current.toast("second", "info"); });
    expect(result.current.toasts).toHaveLength(2);

    act(() => { vi.advanceTimersByTime(3100); });   // first hits 5s, second at 3.1s

    expect(result.current.toasts).toHaveLength(1);
    expect(result.current.toasts[0].msg).toBe("second");
  });
});

/* ── History invalidation ───────────────────────────────────────────────── */

describe("useAppData — invalidateHistory", () => {
  it("advances the key so consumers see a new object identity", async () => {
    // useHistoryData compares refreshKey BY REFERENCE in its dependency
    // array. A key that does not change identity produces no refetch at all.
    const { result } = await mount();
    const before = result.current.historyRefreshKey;

    act(() => { result.current.invalidateHistory("failed"); });

    const after = result.current.historyRefreshKey;
    expect(after).not.toBe(before);
    expect(after.key).toBe(before.key + 1);
  });

  it("carries the status through, so unrelated tabs can skip the refetch", async () => {
    const { result } = await mount();

    act(() => { result.current.invalidateHistory("failed"); });

    expect(result.current.historyRefreshKey.status).toBe("failed");
  });

  it("defaults to a null status, which refreshes every tab", async () => {
    // Call sites that cannot know the item's status must fall back to the
    // unfiltered form rather than guessing one.
    const { result } = await mount();

    act(() => { result.current.invalidateHistory(); });

    expect(result.current.historyRefreshKey.status).toBeNull();
  });

  it("repeated invalidations keep advancing the key", async () => {
    const { result } = await mount();
    const start = result.current.historyRefreshKey.key;

    act(() => { result.current.invalidateHistory("failed"); });
    act(() => { result.current.invalidateHistory("success"); });

    expect(result.current.historyRefreshKey.key).toBe(start + 2);
    expect(result.current.historyRefreshKey.status).toBe("success");
  });
});

/* ── Routing: popstate ──────────────────────────────────────────────────── */

describe("useAppData — popstate", () => {
  it("back to a page entry restores that page", async () => {
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });

    await act(async () => {
      window.dispatchEvent(new PopStateEvent("popstate", {
        state: { page: "review", modal: false },
      }));
    });

    expect(result.current.page).toBe("review");
  });

  it("a popstate carrying an invalid page falls back to dashboard", async () => {
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });

    await act(async () => {
      window.dispatchEvent(new PopStateEvent("popstate", {
        state: { page: "nonsense", modal: false },
      }));
    });

    expect(result.current.page).toBe("dashboard");
  });

  it("a stateless popstate honours the URL instead of forcing dashboard", async () => {
    /* Was marked it.fails while the bug was live — it asserted the correct
     *    behaviour and therefore passed only while the handler was wrong.
     *
     *    A history entry created by a hash change — a manually edited fragment,
     *    or an in-page anchor — carries no state object. The handler read only
     *    event.state, resolved the missing page to "dashboard", and navigated
     *    the app away while the URL still said #settings. State and URL then
     *    disagreed and every later Back press compounded it.
     *
     *    Fixed by falling back to _pageFromHash(), which already existed and
     *    does exactly this on initial load. */
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    setHash("#settings");

    await act(async () => {
      window.dispatchEvent(new PopStateEvent("popstate", { state: null }));
    });

    expect(result.current.page).toBe("settings");
  });

  it("a stateless popstate on an unknown fragment still lands on dashboard", async () => {
    /* The fallback must stay a fallback: _pageFromHash validates against
     *    VALID_PAGES, so a stale bookmark or typo resolves to dashboard rather
     *    than leaving App.jsx switching on a page it has no branch for. */
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    setHash("#nonsense");

    await act(async () => {
      window.dispatchEvent(new PopStateEvent("popstate", { state: null }));
    });

    expect(result.current.page).toBe("dashboard");
  });
});


/* ── Navigation guard ────────────────────────────────────────────────────── */

/**
 * App.jsx can refuse a nav tab click by simply not calling setPage. Back
 * offers no such point: by the time popstate fires the entry is already
 * popped and the URL already updated, so refusing means putting it back.
 *
 * That gap was live. The unsaved-changes prompt covered tab clicks only, and
 * the beforeunload handler it was said to be paired with fires on document
 * unload — a refresh or a tab close — which hash and pushState routing never
 * trigger. Pressing Back on a dirty Settings page therefore discarded the
 * edits silently, and on Android that is the primary way out of a page.
 */
describe("useAppData — navigation guard", () => {
  /* A real Back updates the URL and THEN fires popstate. Dispatching the
   *  event alone leaves the address bar on the page being left, which would
   *  make any assertion about the guard restoring the URL pass whether or not
   *  it restores anything. replaceState rather than pushState: the browser is
   *  moving between entries that already exist, not adding one. */
  const back = (page = "dashboard") => act(() => {
    window.history.replaceState({ page, modal: false }, "", `#${page}`);
    window.dispatchEvent(new PopStateEvent("popstate", {
      state: { page, modal: false },
    }));
  });

  it("a guard that refuses leaves the page where it was", async () => {
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    act(() => { result.current.registerNavGuard(() => true); });

    await back();

    expect(result.current.page).toBe("settings");
  });

  it("restores the URL it had already left, so the two cannot drift", async () => {
    // Refusing in state alone leaves the address bar reading #dashboard on a
    // page still showing Settings, and the next Back compounds it.
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    act(() => { result.current.registerNavGuard(() => true); });

    await back();

    expect(window.location.hash).toBe("#settings");
    expect(window.history.state).toEqual({ page: "settings", modal: false });
  });

  it("is told where the navigation was heading", async () => {
    // The predicate takes a target because the guard only blocks leaving:
    // a Back that lands on Settings again is not a departure.
    const seen = [];
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    act(() => { result.current.registerNavGuard((t) => { seen.push(t); return true; }); });

    await back("review");

    expect(seen).toEqual(["review"]);
  });

  it("a guard that permits navigates normally", async () => {
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    act(() => { result.current.registerNavGuard(() => false); });

    await back("review");

    expect(result.current.page).toBe("review");
  });

  it("navigates normally when no guard is registered", async () => {
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });

    await back("review");

    expect(result.current.page).toBe("review");
  });

  /* history.back() is asynchronous in jsdom, and this file already mocks it
   *  rather than waiting on a real navigation (see setModal above). The
   *  popstate is then dispatched by hand to stand in for the event the browser
   *  fires once the entry is popped — which is the part under test here. */
  it("leaveGuarded goes through, rather than being refused again", async () => {
    // The guard is still registered and still says no — the user has said to
    // go anyway, so this one Back has to be exempt or the prompt is a trap.
    const backSpy = vi.spyOn(window.history, "back").mockImplementation(() => {});
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    act(() => { result.current.registerNavGuard(() => true); });
    await back();

    act(() => { result.current.leaveGuarded(); });
    expect(backSpy).toHaveBeenCalledTimes(1);
    await back();

    expect(result.current.page).toBe("dashboard");
  });

  it("leaveGuarded re-issues Back rather than pushing, leaving no dead entry", async () => {
    /* The entry the user wanted is still behind the one pushed to cancel, so
     *    going back reaches it AND removes that pushed entry. Pushing the target
     *    instead would strand two dead Settings entries to press through. */
    const backSpy = vi.spyOn(window.history, "back").mockImplementation(() => {});
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    act(() => { result.current.registerNavGuard(() => true); });
    await back();

    const pushSpy = vi.spyOn(window.history, "pushState");
    act(() => { result.current.leaveGuarded(); });

    expect(backSpy).toHaveBeenCalledTimes(1);
    expect(pushSpy).not.toHaveBeenCalled();
  });

  it("the exemption is one-shot, so a later Back is guarded again", async () => {
    vi.spyOn(window.history, "back").mockImplementation(() => {});
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    act(() => { result.current.registerNavGuard(() => true); });
    await back();
    act(() => { result.current.leaveGuarded(); });
    await back();

    // Back on some later page, with the guard still refusing.
    act(() => { result.current.setPage("settings"); });
    await back();

    expect(result.current.page).toBe("settings");
  });

  it("unregistering restores unguarded navigation", async () => {
    const { result } = await mount();
    act(() => { result.current.setPage("settings"); });
    let unregister;
    act(() => { unregister = result.current.registerNavGuard(() => true); });
    act(() => { unregister(); });

    await back("review");

    expect(result.current.page).toBe("review");
  });
});


/* ── A detail's late load ───────────────────────────────────────────────── */

/**
 * Opening a detail shows the row at once and replaces it with the full
 * record when that arrives over the network. By then the user may have
 * closed the modal or opened another row. Applying the record regardless
 * reopened a closed modal, with a second history entry, and could put the
 * earlier row's file in front of the one just opened.
 *
 * Driven through useActions' openDetail with the real routing underneath,
 * which is the pairing App uses. Each detail request is held until the test
 * answers it, so the order of arrival is the test's to choose. The two
 * failures were reproduced here against the old code before the fix.
 *
 * Verified by mutation, 5 applied, 5 killed, all surviving the suite
 * without these tests: openDetail applying the record with setModal (the
 * old behaviour), enrichModal checking only that a modal is open, enrichModal
 * never applying, useAppData not passing it on, and enrichModal pushing a
 * history entry of its own.
 */
describe("useAppData — a detail's late load", () => {
  let answer;

  /** Mount useAppData and useActions together, holding detail requests. */
  async function mountWithActions() {
    answer = {};
    vi.stubGlobal("fetch", vi.fn((url) => {
      const id = /\/api\/queue\/(\d+)$/.exec(String(url))?.[1];
      if (id) return new Promise(res => { answer[id] = (body) => res({ ok: true, json: async () => body }); });
      return Promise.resolve({ ok: true, json: async () => ({ value: false, items: [], total: 0 }) });
    }));
    vi.spyOn(window.history, "back").mockImplementation(() => {});
    const rendered = renderHook(() => { const d = useAppData(); return { d, a: useActions(d) }; });
    await act(async () => { await Promise.resolve(); });
    return rendered;
  }
  const row = (id, name) => ({ id, file: { filename: name } });
  const full = (id, name) => ({ id, file: { filename: name }, planned_actions: [] });

  it("fills in the open modal, adding no history entry of its own", async () => {
    const { result } = await mountWithActions();
    const push = vi.spyOn(window.history, "pushState");
    act(() => { result.current.a.openDetail(row(7, "seven.mkv"), "/api/queue"); });
    await act(async () => { answer["7"](full(7, "seven.mkv")); });

    expect(result.current.d.modal).toEqual(full(7, "seven.mkv"));
    expect(push).toHaveBeenCalledTimes(1);
  });

  it("does not reopen a modal closed before it arrived", async () => {
    const { result } = await mountWithActions();
    const push = vi.spyOn(window.history, "pushState");
    act(() => { result.current.a.openDetail(row(7, "seven.mkv"), "/api/queue"); });
    act(() => { result.current.d.setModal(null); });
    await act(async () => { answer["7"](full(7, "seven.mkv")); });

    expect(result.current.d.modal).toBeNull();
    expect(push).toHaveBeenCalledTimes(1);
  });

  it("does not replace the row opened since with the earlier one", async () => {
    const { result } = await mountWithActions();
    act(() => { result.current.a.openDetail(row(7, "seven.mkv"), "/api/queue"); });
    act(() => { result.current.d.setModal(null); });
    act(() => { result.current.a.openDetail(row(8, "eight.mkv"), "/api/queue"); });
    await act(async () => { answer["8"](full(8, "eight.mkv")); });
    await act(async () => { answer["7"](full(7, "seven.mkv")); });

    expect(result.current.d.modal).toEqual(full(8, "eight.mkv"));
  });
});


/* ── refreshAllPanels ────────────────────────────────────────────────────── */

/**
 * Clearing the database empties nine tables spanning five separate refresh
 * channels. The endpoint broadcasts nothing and DangerZone is reached from
 * Settings, where the dashboard panels are unmounted, so nothing told them:
 * returning to the dashboard left the queue listing rows the wipe had already
 * deleted, because pendingQueue lives in this hook and survives the page
 * switch.
 *
 * Two of the keys this bumps are not exposed from the hook at all, which is
 * why this is a named helper rather than a caller assembling the same set —
 * the same reasoning as invalidateHistory, whose incantation four call sites
 * had already got wrong.
 */
describe("useAppData — refreshAfterReviewResolved", () => {
  /* The narrow sibling of refreshAllPanels. ReviewPage had fetchAll plus
   * invalidateHistory(null) written out by hand at four call sites and all
   * four were missing the same third line — the reviewRefreshKey bump. That
   * is the shape the comment on refreshAllPanels warns about, arrived at
   * independently.
   *
   * Mutation, 4 applied 4 killed: the review key bump dropped from the
   * callback, the callback widened to bump forge and revert too, approve()
   * reverted to the hand-written pair, and invalidateHistory given a status
   * instead of null. */

  it("bumps the review key, so a re-decided file's language row shows up", async () => {
    /* Resolving calls _apply_decision_to_item, which calls
     * _upsert_language_flags for the skipped and pending outcomes, so a row
     * can appear in a section on the page that was just acted on. */
    const { result } = await mount();
    const before = result.current.reviewRefreshKey;

    await act(async () => { result.current.refreshAfterReviewResolved(); });

    expect(result.current.reviewRefreshKey).toBe(before + 1);
  });

  it("marks history stale for every tab", async () => {
    // Resolving can land the item on skipped, cancelled or pending, which
    // different tabs count, so no tab may decide this refresh is unrelated.
    const { result } = await mount();
    const before = result.current.historyRefreshKey;

    await act(async () => { result.current.refreshAfterReviewResolved(); });

    expect(result.current.historyRefreshKey.key).toBe(before.key + 1);
    expect(result.current.historyRefreshKey.status).toBeNull();
  });

  it("leaves the forge and revert keys alone", async () => {
    /* The narrowness is the point. Resolving one review item does not touch
     * forge_jobs or revert_points, and refetching them would be work nothing
     * asked for — this is why it is not just a call to refreshAllPanels. */
    const { result } = await mount();
    const forge = result.current.forgeRefreshKey;
    const revert = result.current.revertRefreshKey;

    await act(async () => { result.current.refreshAfterReviewResolved(); });

    expect(result.current.forgeRefreshKey).toBe(forge);
    expect(result.current.revertRefreshKey).toBe(revert);
  });
});

describe("useAppData — refreshAllPanels", () => {
  it("marks history stale for every tab, not just one", async () => {
    const { result } = await mount();
    const before = result.current.historyRefreshKey;

    await act(async () => { result.current.refreshAllPanels(); });

    expect(result.current.historyRefreshKey.key).toBe(before.key + 1);
    // null, not a specific status: a wipe touches every tab, so none of them
    // may decide this refresh is unrelated and skip it.
    expect(result.current.historyRefreshKey.status).toBeNull();
  });

  it("bumps the review key, so the language sections refetch", async () => {
    const { result } = await mount();
    const before = result.current.reviewRefreshKey;

    await act(async () => { result.current.refreshAllPanels(); });

    expect(result.current.reviewRefreshKey).toBe(before + 1);
  });

  it("bumps the revert key, since revert points are wiped too", async () => {
    const { result } = await mount();
    const before = result.current.revertRefreshKey;

    await act(async () => { result.current.refreshAllPanels(); });

    expect(result.current.revertRefreshKey).toBe(before + 1);
  });

  it("bumps the forge key, since forge jobs are wiped too", async () => {
    // The wider half: scan_completed and cleanup_completed refresh neither
    // forge nor revert, so copying either of them would have missed both.
    const { result } = await mount();
    const before = result.current.forgeRefreshKey;

    await act(async () => { result.current.refreshAllPanels(); });

    expect(result.current.forgeRefreshKey).toBe(before + 1);
  });

  it("refetches the live lists, including the forge ones", async () => {
    const { result } = await mount();
    fetch.mockClear();

    await act(async () => { result.current.refreshAllPanels(); });

    const urls = fetch.mock.calls.map(c => String(c[0]));
    expect(urls.some(u => u.includes("/api/queue"))).toBe(true);
    expect(urls.some(u => u.includes("/api/forge/active"))).toBe(true);
  });
});


/* ── fetchForge ──────────────────────────────────────────────────────────── */

/**
 * fetchForge guarded one of its two responses and not the other:
 *
 *   setForgeActive(a.value)
 *   setForgeProcessed(Array.isArray(p.value) ? p.value : [])
 *
 * The asymmetry is not carelessness, it is what the shape allows.
 * /api/forge/processed/ returns an array, so Array.isArray tells a real
 * answer apart from an error body. /api/forge/active returns an object or
 * null, and an error body is also an object — no shape test can separate
 * them, which is why the guard stops there.
 *
 * So the error body went straight into the panel as a job. ForgeActivePanel
 * takes any truthy value as work in progress: status undefined is not
 * "pending", so it rendered FORGING with a pulsing LED, "Unknown file", and a
 * progress bar sitting at 0.0%. Nothing polls this — it refetches on
 * navigation and on forge websocket events — so that phantom stayed on screen
 * until one of those happened.
 */
describe("useAppData — fetchForge", () => {
  /** Answer the two forge endpoints independently of everything else. */
  function mockForge({ active = null, activeOk = true,
                       processed = [], processedOk = true } = {}) {
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/api/forge/active")) {
        return activeOk
          ? { ok: true, status: 200, json: async () => active }
          : { ok: false, status: 500, json: async () => ({ detail: "Internal Server Error" }) };
      }
      if (u.includes("/api/forge/processed/")) {
        return processedOk
          ? { ok: true, status: 200, json: async () => processed }
          : { ok: false, status: 500, json: async () => ({ detail: "Internal Server Error" }) };
      }
      return { ok: true, status: 200, json: async () => ({ value: false, items: [], total: 0 }) };
    }));
  }

  const JOB = { id: 4, status: "processing", progress: 12.5, file: { filename: "x.mkv" } };

  it("does not turn an error response into a phantom active job", async () => {
    mockForge({ activeOk: false });
    setHash("#forge");
    const { result } = await mount();

    // Anything truthy here renders as a job in progress.
    expect(result.current.forgeActive).toBeNull();
  });

  it("keeps the job already on screen when a refresh errors", async () => {
    mockForge({ active: JOB });
    setHash("#forge");
    const { result } = await mount();
    expect(result.current.forgeActive).toMatchObject({ id: 4 });

    mockForge({ activeOk: false });
    await act(async () => { await result.current.fetchForge(); });

    // Better a moment stale than replaced by an error body — the next event
    // or navigation corrects it.
    expect(result.current.forgeActive).toMatchObject({ id: 4 });
  });

  it("still clears the panel when the server says nothing is running", async () => {
    /* null is the idle answer, not a failure, so it must still land. This is
     * the test that stops the guard being written as `if (a.value)`, which
     * would leave a finished job on screen for ever. */
    mockForge({ active: JOB });
    setHash("#forge");
    const { result } = await mount();
    expect(result.current.forgeActive).toMatchObject({ id: 4 });

    mockForge({ active: null });
    await act(async () => { await result.current.fetchForge(); });

    expect(result.current.forgeActive).toBeNull();
  });

  it("does not empty the processed list when its request errors", async () => {
    /* The other half of the same asymmetry. Array.isArray caught the error
     * body, but its else branch wrote [] — so a transient 500 cleared the
     * completed-jobs panel rather than leaving what was already there. */
    mockForge({ processed: [{ id: 1 }, { id: 2 }] });
    setHash("#forge");
    const { result } = await mount();
    expect(result.current.forgeProcessed).toHaveLength(2);

    mockForge({ processedOk: false });
    await act(async () => { await result.current.fetchForge(); });

    expect(result.current.forgeProcessed).toHaveLength(2);
  });

  it("still replaces the processed list on a successful refresh", async () => {
    // The guard must not freeze the panel at its first answer.
    mockForge({ processed: [{ id: 1 }, { id: 2 }] });
    setHash("#forge");
    const { result } = await mount();
    expect(result.current.forgeProcessed).toHaveLength(2);

    mockForge({ processed: [{ id: 9 }] });
    await act(async () => { await result.current.fetchForge(); });

    expect(result.current.forgeProcessed).toEqual([{ id: 9 }]);
  });
  it("ignores a processed body that is not a list, even on a 200", async () => {
    /* The status check does not subsume the Array.isArray guard, so this
     * pins the case only the guard covers: a 200 whose body is not the list
     * the panel maps over. ForgeProcessedPanel would call .map on it. */
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/api/forge/processed/")) {
        return { ok: true, status: 200, json: async () => ({ detail: "not a list" }) };
      }
      if (u.includes("/api/forge/active")) {
        return { ok: true, status: 200, json: async () => null };
      }
      return { ok: true, status: 200, json: async () => ({ value: false, items: [], total: 0 }) };
    }));
    setHash("#forge");
    const { result } = await mount();

    expect(result.current.forgeProcessed).toEqual([]);
  });
});


/* ── forge_job_completed ─────────────────────────────────────────────────── */

/**
 * The mirror of job_completed's ordering rule, whose comment reasons at
 * length that state updates must not sit behind a cosmetic string operation
 * that can throw — useWebSocket invokes this callback inside a bare catch, so
 * a throw takes the whole branch with it silently.
 *
 * forge_job_completed guarded msg.status the way that comment credits it for,
 * but ran the toast FIRST and left msg.error unguarded, so the lesson had
 * been drawn and only half applied.
 */
describe("useAppData — forge_job_completed", () => {
  const complete = (msg) => act(async () => {
    ws.onMessage({ event: "forge_job_completed", ...msg });
  });

  it("refreshes the forge panel when a job finishes", async () => {
    const { result } = await mount();
    const before = result.current.forgeRefreshKey;

    await complete({ status: "success", filename: "Movie.mkv" });

    expect(result.current.forgeRefreshKey).toBe(before + 1);
  });

  it("refreshes even when the error field is not a string", async () => {
    // .slice() on a non-string throws. With the toast first that threw before
    // the refresh, so the panel kept showing a job that had already finished.
    const { result } = await mount();
    const before = result.current.forgeRefreshKey;

    await complete({ status: "failed", filename: "Movie.mkv", error: { code: 500 } });

    expect(result.current.forgeRefreshKey).toBe(before + 1);
  });

  it("still reports an error that is not a string", async () => {
    const { result } = await mount();

    await complete({ status: "failed", filename: "Movie.mkv", error: { code: 500 } });

    expect(result.current.toasts).toHaveLength(1);
    expect(result.current.toasts[0].tone).toBe("error");
  });

  it("survives a message with no status at all", async () => {
    const { result } = await mount();
    const before = result.current.forgeRefreshKey;

    await complete({ filename: "Movie.mkv" });

    expect(result.current.forgeRefreshKey).toBe(before + 1);
  });

  it("tones a successful job differently from an undone one", async () => {
    const { result } = await mount();

    await complete({ status: "success", filename: "A.mkv" });
    await complete({ status: "undone", filename: "B.mkv" });

    expect(result.current.toasts.map(t => t.tone)).toEqual(["success", "info"]);
  });
});


/* ── revert_complete ─────────────────────────────────────────────────────── */

describe("useAppData — revert_complete", () => {
  /**
   * A revert's POST returns as soon as the work has STARTED, so the panel
   * that requested it reloads against a file still being rewritten and
   * shows the entry as though nothing happened. This event is the only
   * signal that it finished.
   *
   * Reported: clicking revert on several entries in quick succession left
   * every one of them on screen. Only the first actually ran — the rest
   * were refused, one at a time being the server's rule — and nothing ever
   * refreshed, so all of them looked broken rather than one running and
   * the others declined.
   */
  it("bumps the revert refresh key so the panel reloads", async () => {
    const { result } = await mount();
    const before = result.current.revertRefreshKey;

    await act(async () => {
      ws.onMessage({ event: "revert_complete", success: true,
        restored_path: "/media/tv/Show/S01E01.mkv" });
    });

    expect(result.current.revertRefreshKey).not.toBe(before);
  });

  it("reports the outcome, since the panel may not be on screen", async () => {
    const { result } = await mount();

    await act(async () => {
      ws.onMessage({ event: "revert_complete", success: true,
        restored_path: "/media/tv/Show/S01E01.mkv" });
    });

    expect(result.current.toasts.at(-1).msg).toContain("S01E01.mkv");
    expect(result.current.toasts.at(-1).tone).toBe("success");
  });

  it("carries the reason when a revert fails", async () => {
    // "This file has changed size since it was processed" is actionable;
    // a bare failure on a file sitting right there is not.
    const { result } = await mount();

    await act(async () => {
      ws.onMessage({ event: "revert_complete", success: false,
        error: "Show.mkv has changed size since it was processed" });
    });

    const last = result.current.toasts.at(-1);
    expect(last.tone).toBe("error");
    expect(last.msg).toContain("changed size");
  });

  it("shows the whole reason, not the first sixty characters of it", async () => {
    /* The reason is recorded nowhere else: the entry just goes back to
     * offering Revert. It used to be cut to 60 characters, which rarely
     * reached the part that said what to do. */
    const { result } = await mount();
    const reason = 'Another file already exists as "Show - S01E01 - Pilot.mkv", ' +
      "and reverting would overwrite it. Move or rename that file, then revert.";

    await act(async () => {
      ws.onMessage({ event: "revert_complete", success: false, error: reason });
    });

    expect(result.current.toasts.at(-1).msg).toBe(`Revert failed: ${reason}`);
  });

  it("leaves a failed revert's reason up long enough to read", async () => {
    const { result } = await mount();

    await act(async () => {
      ws.onMessage({ event: "revert_complete", success: false,
        error: "Revert timed out after 120 minute(s) — process killed" });
    });

    act(() => { vi.advanceTimersByTime(TOAST_MS + 100); });
    expect(result.current.toasts.at(-1)?.msg).toContain("timed out");

    act(() => { vi.advanceTimersByTime(REASON_TOAST_MS - TOAST_MS); });
    expect(result.current.toasts).toHaveLength(0);
  });

  it("lets a successful revert's toast go at the usual time", async () => {
    const { result } = await mount();

    await act(async () => {
      ws.onMessage({ event: "revert_complete", success: true,
        restored_path: "/media/tv/Show/S01E01.mkv" });
    });
    act(() => { vi.advanceTimersByTime(TOAST_MS + 100); });

    expect(result.current.toasts).toHaveLength(0);
  });

  it("refreshes the panel when a job completes, not only when one reverts", async () => {
    /**
     * Reported: the recycle bin updated when entries were removed but not
     * when they were added. A completed job is the only thing that creates
     * a revert point, and fetchAll does not cover the recycle bin — it has
     * its own endpoint and its own key. So the panel only ever shrank, and
     * new entries appeared out of nowhere on the next manual reload.
     */
    const { result } = await mount();
    const before = result.current.revertRefreshKey;

    await act(async () => {
      ws.onMessage({ event: "job_completed", status: "success",
        filename: "S01E01.mkv" });
    });

    expect(result.current.revertRefreshKey).not.toBe(before);
  });

  it("does not throw on a message with nothing but a type", async () => {
    // useWebSocket invokes this callback inside a bare catch, so anything
    // that throws here is swallowed and takes the refresh with it — the
    // exact failure job_completed was already fixed for.
    const { result } = await mount();
    const before = result.current.revertRefreshKey;

    await act(async () => { ws.onMessage({ event: "revert_complete" }); });

    expect(result.current.revertRefreshKey).not.toBe(before);
  });
});

/* ── The Review tab badge ───────────────────────────────────────────────── */
//
// The badge was review.length — manual-review QueueItems only — so it read
// zero while the Audio and Subtitle Language Review sections had rows
// waiting. A file can carry a language flag without ever entering manual
// review: an undefined audio track under Always Ask, or an
// undefined subtitle that gets extracted. Verified against the decision
// engine, which returns is_manual_review=False with the mismatch set in
// both cases.
//
// The sum lives in the hook rather than App.jsx so it can be tested here,
// without rendering the whole app. App.test.jsx checks that it reaches the
// tab.

/** fetch stub that answers each endpoint separately. */
function stubEndpoints({ stats = {} } = {}) {
  vi.stubGlobal("fetch", vi.fn(async (url) => {
    const body =
      url.includes("/api/queue/stats")         ? stats
      : url.includes("/api/queue/active")      ? []
      : url.includes("/api/queue/")            ? []
      : { value: false, items: [], total: 0 };
    return { ok: true, json: async () => body };
  }));
}

describe("useAppData — the Review badge count", () => {
  it("adds the language backlog to the manual-review items", async () => {
    stubEndpoints({
      stats: { manual_review: 2, language_review: { audio: 3, subtitle: 4 } },
    });

    const { result } = await mount();

    expect(result.current.reviewBadgeCount).toBe(9);
  });

  it("counts language flags when nothing is in manual review", async () => {
    // The whole bug: this case used to read zero and show no badge.
    stubEndpoints({ stats: { language_review: { audio: 1, subtitle: 0 } } });

    const { result } = await mount();

    expect(result.current.reviewBadgeCount).toBe(1);
  });

  it("is zero when there is nothing of either kind", async () => {
    stubEndpoints({ stats: { manual_review: 0, language_review: { audio: 0, subtitle: 0 } } });

    const { result } = await mount();

    expect(result.current.reviewBadgeCount).toBe(0);
  });

  it("still counts manual-review items when stats omits the backlog", async () => {
    /* An older backend, or a stats response missing a key. Both halves of
     * the badge come from this one response now, so a missing key must read
     * as zero rather than turning the badge into NaN and rendering nothing —
     * undercounting is survivable, a blank badge on a full queue is not. */
    stubEndpoints({ stats: { manual_review: 2 } });

    const { result } = await mount();

    expect(result.current.reviewBadgeCount).toBe(2);
  });
});


/* ── scan_completed toast ────────────────────────────────────────────────── */

/**
 * The scan summary is the one place a user sees the exclude settings at
 * work: a file they excluded is not probed, queued or listed anywhere, so
 * without the count there is no sign the rule matched anything, or that it
 * matched too much. Shown only when there is something to count, like
 * "removed" beside it.
 */
describe("useAppData — scan_completed toast", () => {
  const summary = { event: "scan_completed", queued: 1, manual_review: 0,
    errors: 0, total: 1, removed: 0, cancelled: false };

  it("counts the files the exclude settings passed over", async () => {
    const { result } = await mount();

    await act(async () => { ws.onMessage({ ...summary, excluded: 3 }); });

    expect(result.current.toasts.at(-1).msg).toBe(
      "Scan complete — 1 queued, 0 review, 0 errors, 3 excluded");
  });

  it("says nothing about exclusions when there were none", async () => {
    const { result } = await mount();

    await act(async () => { ws.onMessage({ ...summary, excluded: 0 }); });

    expect(result.current.toasts.at(-1).msg).toBe(
      "Scan complete — 1 queued, 0 review, 0 errors");
  });
});

/**
 * During a scan the Queue is read again only when the scan has changed it:
 * scan_progress carries queue_changes, the files queued, sent to review or
 * skipped so far (scan.py says why those). Reading it on every message sent
 * the whole list every ten files, and files in review stay listed until
 * someone answers them: with 2,000 of them, 61 requests of 1.5 MB in a scan
 * of 660 unchanged files.
 *
 * Verified by mutation, 3 applied, 3 killed, each surviving this file and
 * App.test.jsx first, the two that can reach the handler:
 *
 *   • the comparison removed, reading on every message   → the first test
 *   • the count not recorded, reading on every message
 *     once the scan has changed anything                 → the first test
 *   • the count not reset when a scan starts             → the second test
 */
describe("useAppData — the Queue during a scan", () => {
  const queueRequests = () =>
    fetch.mock.calls.filter(([url]) => String(url).endsWith("/api/queue/")).length;
  const progress = (scanned, queueChanges) =>
    ({ event: "scan_progress", scanned, total: 100, queue_changes: queueChanges });

  it("is read again when the scan has changed it, and not otherwise", async () => {
    await mount();
    await act(async () => { ws.onMessage({ event: "scan_started" }); });
    const before = queueRequests();

    await act(async () => { ws.onMessage(progress(10, 0)); });
    expect(queueRequests()).toBe(before);

    await act(async () => { ws.onMessage(progress(20, 2)); });
    expect(queueRequests()).toBe(before + 1);

    await act(async () => { ws.onMessage(progress(30, 2)); });
    expect(queueRequests()).toBe(before + 1);

    // Past the least time between two reads: see the pacing tests below.
    await act(async () => { vi.advanceTimersByTime(SCAN_QUEUE_GAP_MS); });
    await act(async () => { ws.onMessage(progress(40, 3)); });
    expect(queueRequests()).toBe(before + 2);
  });

  it("counts each scan from nothing", async () => {
    /* The second scan has done as much by its first message as the first
     * had by its last, and that is still a change for the second. */
    await mount();
    await act(async () => { ws.onMessage({ event: "scan_started" }); });
    await act(async () => { ws.onMessage(progress(10, 3)); });
    await act(async () => {
      ws.onMessage({ event: "scan_completed", queued: 3, manual_review: 0,
        errors: 0, total: 10, removed: 0, cancelled: false });
    });
    const afterFirst = queueRequests();
    await act(async () => { vi.advanceTimersByTime(SCAN_QUEUE_GAP_MS); });

    await act(async () => { ws.onMessage({ event: "scan_started" }); });
    await act(async () => { ws.onMessage(progress(10, 3)); });

    expect(queueRequests()).toBe(afterFirst + 1);
  });
});

/**
 * During a scan the list is read one request at a time, at least
 * SCAN_QUEUE_GAP_MS apart, and a change meanwhile is read by the next. A
 * Re-check changes the count on nearly every file, and without this read
 * the list every ten files; paced only by one at a time, a fast answer was
 * followed at once by the next.
 *
 * Here a list request can be held open until the test answers it, and the
 * clock is moved by hand; every other request is the harness's.
 *
 * Verified by mutation, 9 applied, 9 killed, each surviving this file and
 * App.test.jsx first, with the two tests above moved past the gap:
 *
 *   • no wait for an open read                     → one at a time
 *   • no read for what came while one was open     → one at a time
 *   • no gap                                       → the gap
 *   • the time of the last read not recorded       → the gap
 *   • a second wait set beside one already set     → the gap
 *   • a wait that never clears its own timer       → the gap
 *   • the scan's end leaving a waiting read        → a waiting read
 *   • the scan's end leaving the read asked for
 *     while one was open                           → an open read
 *   • leaving the page leaving a waiting read      → leaving the page
 */
describe("useAppData — reading the Queue during a scan, paced", () => {
  const isList = (url) => String(url).endsWith("/api/queue/");
  const lists = () => fetch.mock.calls.filter(([url]) => isList(url)).length;
  const progress = (scanned, queueChanges) =>
    ({ event: "scan_progress", scanned, total: 100, queue_changes: queueChanges });
  const send = (msg) => act(async () => { ws.onMessage(msg); });
  const wait = (ms) => act(async () => { vi.advanceTimersByTime(ms); });
  const scanCompleted = { event: "scan_completed", queued: 3, manual_review: 0,
    errors: 0, total: 30, removed: 0, cancelled: false };
  let holding;
  let open;

  beforeEach(() => {
    holding = false;
    open = [];
    const plain = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn((url, ...rest) => {
      if (!holding || !isList(url)) return plain(url, ...rest);
      return new Promise(resolve => open.push(() => resolve({ ok: true, json: async () => [] })));
    }));
  });

  const answer = () => act(async () => { open.splice(0).forEach(r => r()); });

  async function scanning() {
    const rendered = await mount();
    await send({ event: "scan_started" });
    return rendered;
  }

  it("one at a time, and one more after it for what came meanwhile", async () => {
    await scanning();
    holding = true;
    const before = lists();

    await send(progress(10, 1));
    expect(lists()).toBe(before + 1);

    await wait(SCAN_QUEUE_GAP_MS);
    await send(progress(20, 2));
    await send(progress(30, 3));
    expect(lists()).toBe(before + 1);

    await answer();
    expect(lists()).toBe(before + 2);

    await answer();
    await wait(3 * SCAN_QUEUE_GAP_MS);
    expect(lists()).toBe(before + 2);
  });

  it("the gap: the next waits for it, and one waiting read covers every change", async () => {
    await scanning();
    const before = lists();

    await send(progress(10, 1));
    expect(lists()).toBe(before + 1);

    await wait(SCAN_QUEUE_GAP_MS / 4);
    await send(progress(20, 2));
    await wait(SCAN_QUEUE_GAP_MS / 4);
    await send(progress(30, 3));
    expect(lists()).toBe(before + 1);

    await wait(SCAN_QUEUE_GAP_MS / 2);
    expect(lists()).toBe(before + 2);

    await wait(3 * SCAN_QUEUE_GAP_MS);
    expect(lists()).toBe(before + 2);
  });

  it("a waiting read: the scan's end drops it, as fetchAll reads the list", async () => {
    await scanning();
    await send(progress(10, 1));
    await wait(SCAN_QUEUE_GAP_MS / 4);
    await send(progress(20, 2));

    await send(scanCompleted);
    const afterEnd = lists();
    await wait(3 * SCAN_QUEUE_GAP_MS);

    expect(lists()).toBe(afterEnd);
  });

  it("an open read: the scan's end drops the one more asked for meanwhile", async () => {
    await scanning();
    holding = true;
    await send(progress(10, 1));
    await wait(SCAN_QUEUE_GAP_MS);
    await send(progress(20, 2));

    await send(scanCompleted);
    const afterEnd = lists();
    await answer();
    await wait(3 * SCAN_QUEUE_GAP_MS);

    expect(lists()).toBe(afterEnd);
  });

  it("leaving the page drops a waiting read", async () => {
    const { unmount } = await scanning();
    await send(progress(10, 1));
    await wait(SCAN_QUEUE_GAP_MS / 4);
    await send(progress(20, 2));
    const before = lists();

    unmount();
    await wait(3 * SCAN_QUEUE_GAP_MS);

    expect(lists()).toBe(before);
  });
});

/**
 * The worker pauses itself in two cases the header did not cause: auto-start
 * turned off from somewhere else, and a run started with Resume while
 * auto-start is off reaching the end of the queue. It says so with
 * worker_paused, and PAUSE has to follow, or it reads PAUSE over a worker
 * that has stopped.
 *
 * Verified by mutation, 1 applied, 1 killed: the case ignoring the message
 * survived the whole suite before this test, and is killed by it and by
 * App's test of the same message.
 */
describe("useAppData — worker_paused", () => {
  it("marks the worker paused", async () => {
    const { result } = await mount();
    expect(result.current.workerPaused).toBe(false);

    await act(async () => { ws.onMessage({ event: "worker_paused" }); });

    expect(result.current.workerPaused).toBe(true);
  });
});

/**
 * Requests and the WebSocket go to the address the page was loaded from.
 * The header used to have a box for pointing the tab somewhere else; it was
 * removed, so a wrong address here could no longer be corrected from the
 * screen, and nothing tested it.
 *
 * The expectation is built from window.location.origin, not from
 * DEFAULT_API, so a mistake in how DEFAULT_API is put together shows. The
 * page has a port (jsdom's default address), or a dropped port would read
 * the same; the first assertion says so.
 *
 * Verified by mutation, 2 applied, 2 killed, both surviving the whole
 * frontend suite before these tests:
 *
 *   • the WebSocket URL keeping http:// instead of ws://  → killed (the
 *     WebSocket test)
 *   • DEFAULT_API built from hostname, dropping the port  → killed (both,
 *     and App.test's test of the address its requests go to)
 *
 * Not covered: wss:// for a page served over https. jsdom's address is fixed
 * for the file, and replace(/^http/, "ws") makes https into wss without a
 * case of its own.
 */
describe("useAppData — the address it talks to", () => {
  it("sends its requests to the page's own address", async () => {
    expect(window.location.port).not.toBe("");
    await mount();

    const urls = fetch.mock.calls.map(([url]) => String(url));
    expect(urls.length).toBeGreaterThan(0);
    for (const url of urls) {
      expect(url.startsWith(`${window.location.origin}/api/`)).toBe(true);
    }
  });

  it("opens its WebSocket at /ws on the page's own host", async () => {
    expect(window.location.port).not.toBe("");
    await mount();

    expect(ws.url).toBe(`ws://${window.location.host}/ws`);
  });
});

/* Jobs waiting on their file's other hard links. Mutants recorded in
 * tests/test_hard_linked_files.py. */
describe("useAppData — held jobs", () => {
  it("reads the queue again when jobs are held or released", async () => {
    await mount();
    fetch.mockClear();

    await act(async () => { ws.onMessage({ event: "queue_changed" }); });

    expect(fetch.mock.calls.map(([url]) => String(url)))
      .toContain(`${window.location.origin}/api/queue/`);
  });

  it("does not report a job that went back to waiting as a failure", async () => {
    const { result } = await mount();

    await act(async () => {
      ws.onMessage({ event: "job_completed", status: "pending", filename: "Movie.mkv" });
    });

    expect(result.current.toasts.map(t => [t.msg, t.tone]))
      .toEqual([["Movie.mkv — BACK IN THE QUEUE", "info"]]);
  });
});
