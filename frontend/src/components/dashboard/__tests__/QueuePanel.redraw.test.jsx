/**
 * QueuePanel — a row drawn again only when its own item changes.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * Files in review stay in the Queue until someone answers them, so it can be
 * thousands of rows long, and a running job's progress builds a new list
 * every half second. Every row was drawn again each time: with 2,490 rows,
 * about 230 ms a time. QueueRow is memoised now, and the panel gives the rows
 * handlers that stay the same and call the newest it was given.
 *
 * Rows drawn are counted through SettingText, which each row draws once, for
 * its reason, and which nothing else in the panel draws. It is wrapped, not
 * replaced: the real one still renders. The mock is why this is a file of its
 * own, apart from QueuePanel.test.jsx.
 *
 * The panel is re-rendered as App re-renders it, from state below the
 * ThemeProvider: a test that re-rendered the provider would give the theme
 * context a new value and draw every row again, memo or not.
 *
 * Verified by mutation, 7 applied, 7 killed, each run first against
 * QueuePanel.test.jsx, DetailModal.test.jsx and App.test.jsx, which render
 * the panel. Six survived them:
 *
 *   • QueueRow not memoised                        → both tests
 *   • the rows given the panel's own handlers      → both tests
 *   • a row never drawn again, even when its item
 *     changes                                      → the first test
 *   • the handlers not brought up to date          → the second test
 *   • × calling onSelect; ↑ TOP calling onDismiss  → the second test
 *
 * The seventh, a row's click calling onPrioritize, was already killed by
 * App.test.jsx's Ask again tests, which open a row's details, and is killed
 * by the second test too.
 */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { QueuePanel } from "../QueuePanel";
import { ThemeProvider } from "../../../theme";

const drawn = vi.hoisted(() => ({ rows: 0 }));
vi.mock("../../atoms/SettingText", async (importOriginal) => {
  const real = await importOriginal();
  const { createElement } = await import("react");
  return {
    ...real,
    SettingText: (props) => {
      drawn.rows += 1;
      return createElement(real.SettingText, props);
    },
  };
});

const item = (id, reason = "remux") => ({
  id, status: "pending", file: { filename: `f${id}.mkv` }, reason,
});
const handlers = () => ({ onSelect: vi.fn(), onDismiss: vi.fn(), onPrioritize: vi.fn() });

/** Render the panel; returns a setter for its props, as App's state is. */
function show(initial) {
  let setProps;
  function Harness() {
    const [props, set] = useState(initial);
    setProps = set;
    return <QueuePanel {...props} onClear={() => {}} />;
  }
  render(<ThemeProvider><Harness /></ThemeProvider>);
  return (props) => act(() => { setProps(props); });
}

// The file name is the row's button; the row is two levels up, as in
// QueuePanel.test.jsx.
const rowOf = (name) => screen.getByRole("button", { name }).parentElement.parentElement;

describe("QueuePanel — drawing rows again", () => {
  it("draws again only the row whose item changed", () => {
    const items = Array.from({ length: 20 }, (_, i) => item(i + 1));
    const update = show({ items, ...handlers() });
    drawn.rows = 0;

    // A new list with one row changed, and new handlers, as App gives on
    // every render.
    update({ items: items.map(i => (i.id === 7 ? item(7, "remux, now at 40%") : i)),
             ...handlers() });

    expect(drawn.rows).toBe(1);
    expect(within(rowOf("f7.mkv")).getByText("remux, now at 40%")).toBeTruthy();
  });

  it("calls the newest handlers from a row that was not drawn again", () => {
    const items = [item(1), item(2)];
    const first = handlers();
    const update = show({ items, ...first });
    const latest = handlers();
    drawn.rows = 0;
    update({ items, ...latest });
    expect(drawn.rows).toBe(0);

    fireEvent.click(rowOf("f1.mkv"));
    fireEvent.click(within(rowOf("f2.mkv")).getByRole("button", { name: "Remove from queue" }));
    fireEvent.click(within(rowOf("f1.mkv")).getByRole("button", { name: "Move to top of queue" }));

    expect(latest.onSelect.mock.calls).toEqual([[items[0]]]);
    expect(latest.onDismiss.mock.calls).toEqual([[items[1]]]);
    expect(latest.onPrioritize.mock.calls).toEqual([[items[0]]]);
    expect([first.onSelect, first.onDismiss, first.onPrioritize]
      .map(f => f.mock.calls.length)).toEqual([0, 0, 0]);
  });
});
