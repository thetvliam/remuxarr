/**
 * useUnsavedChanges — what Settings and Review tell App and the browser.
 *
 * Settings had the browser's warning before this hook, untested. That App
 * asks, for both pages and in their own words, is in App.test.jsx, and what
 * the Review page counts as something to lose is in ReviewPage.test.jsx.
 *
 * Verified by mutation across the three, 21 applied, 21 killed, each
 * surviving first the 18 test files that render App or either page:
 *
 *   • language answers, or cards, not counted (two); of the cards, a skipped
 *     one, one file's own answer, or one not yet decided (three); of the
 *     answers, a confirmation
 *   • still asking once the answers are applied, or while either Apply runs
 *     (three)
 *   • the lists not telling the page, the page not telling App, or App not
 *     listening (three)
 *   • each page asked about in the other's words (two)
 *   • Review asked about with nothing chosen, and the theme editor's preview
 *     of Settings asked about at all (two)
 *   • App not told that nothing is unsaved any more, or that the page has
 *     gone, so that the next page asks after Discard (two)
 *   • no warning about a refresh, one with nothing to lose, or one left
 *     behind by a page that has gone (three)
 *
 * Three were covered by App's test of Back from the log's full screen: Back
 * not guarded, a Back that stays on the page asked about, and Settings not
 * telling App.
 */
import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useUnsavedChanges } from "../useUnsavedChanges";

/** Whether the browser would ask before unloading the page now. */
const warnsOnUnload = () => {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
};

describe("useUnsavedChanges", () => {
  it("has the browser warn about a refresh only while there is something to lose", () => {
    const { rerender, unmount } = renderHook(({ dirty }) => useUnsavedChanges(dirty),
                                             { initialProps: { dirty: false } });
    expect(warnsOnUnload()).toBe(false);
    rerender({ dirty: true });
    expect(warnsOnUnload()).toBe(true);
    rerender({ dirty: false });
    expect(warnsOnUnload()).toBe(false);

    rerender({ dirty: true });
    unmount();
    expect(warnsOnUnload()).toBe(false);
  });

  it("says each change, and that nothing is unsaved once the page has gone", () => {
    const said = vi.fn();
    const { rerender, unmount } = renderHook(({ dirty }) => useUnsavedChanges(dirty, said),
                                             { initialProps: { dirty: true } });
    rerender({ dirty: false });
    rerender({ dirty: true });
    unmount();
    expect(said.mock.calls.map(([dirty]) => dirty)).toEqual([true, false, true, false]);
  });
});
