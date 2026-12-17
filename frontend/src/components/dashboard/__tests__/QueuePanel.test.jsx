/**
 * QueuePanel — the CLEAR QUEUE control.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * The panel had no tests. Its visibility rule was written as a filter on
 * item.status, which cannot ever exclude anything: /api/queue/ returns only
 * pending and processing rows, and useAppData's pendingQueue strips the
 * processing ones before this panel is rendered. Rewriting it as items.length
 * is meant to be exactly equivalent, and replacing the count with a constant
 * zero broke nothing in the whole suite — so the rule was pinned here before
 * the line was simplified, rather than trusting that reading of two other
 * files.
 *
 * The two-click confirmation is covered for the same reason DangerZone covers
 * its own: clearing the queue on a single stray click is not undoable from
 * the UI.
 *
 * The last test is a setting's name in a reason, shown as a chip through
 * SettingText. The reason shown as it is survived the unchanged 817-test
 * suite and is killed by it.
 *
 * The held tests are for a job waiting on its file's other hard links. Their
 * mutants are recorded in tests/test_hard_linked_files.py with the rest of
 * that change's.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { QueuePanel } from "../QueuePanel";
import { ThemeProvider } from "../../../theme";
import { CONFIRM_MS } from "../../../constants";

const pending = (id) => ({
  id, status: "pending", file: { filename: `f${id}.mkv` }, reason: "remux",
});

const setup = (items) => {
  const onClear = vi.fn();
  render(
    <ThemeProvider>
      <QueuePanel items={items} onClear={onClear}
                  onSelect={vi.fn()} onDismiss={vi.fn()} onPrioritize={vi.fn()} />
    </ThemeProvider>,
  );
  return { onClear };
};

const clearButton = () => screen.queryByTitle(/confirm|Remove all pending items/i);

describe("QueuePanel — CLEAR QUEUE", () => {
  it("is offered when the queue has items", () => {
    setup([pending(1), pending(2)]);
    expect(clearButton()).toBeTruthy();
  });

  it("is not offered when the queue is empty", () => {
    setup([]);
    expect(clearButton()).toBeNull();
  });

  it("needs a second click before it clears", () => {
    const { onClear } = setup([pending(1)]);

    fireEvent.click(clearButton());

    expect(onClear).not.toHaveBeenCalled();
    expect(clearButton()).toHaveAttribute("title", expect.stringMatching(/confirm/i));

    fireEvent.click(clearButton());
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("disarms itself once the confirmation window lapses", () => {
    /* Read from the shared constant rather than written as a number: this
       site's own comment claimed 3 seconds while the code used CONFIRM_MS,
       which is the drift the constant exists to stop. */
    vi.useFakeTimers();
    try {
      const { onClear } = setup([pending(1)]);

      fireEvent.click(clearButton());
      expect(clearButton()).toHaveAttribute("title", expect.stringMatching(/confirm/i));

      act(() => { vi.advanceTimersByTime(CONFIRM_MS - 100); });
      expect(clearButton()).toHaveAttribute("title", expect.stringMatching(/confirm/i));

      act(() => { vi.advanceTimersByTime(200); });
      expect(clearButton()).not.toHaveAttribute("title", expect.stringMatching(/confirm/i));

      // A lapsed arming must not leave the next click firing straight through.
      fireEvent.click(clearButton());
      expect(onClear).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("QueuePanel — setting names", () => {
  it("shows a setting's name in a reason as a chip", () => {
    setup([{ ...pending(1), reason: "Turn on ⟦Prefer MP4 Container⟧ to convert it." }]);

    expect(screen.getByText("Prefer MP4 Container").style.whiteSpace).toBe("nowrap");
  });
});

describe("QueuePanel — a job held for its file's hard links", () => {
  const held = (id) => ({ ...pending(id), held_for_links: true });
  // The row: the filename button's nearest ancestor that takes the click.
  const rowOf = (name) => screen.getByRole("button", { name }).parentElement.parentElement;

  it("is marked, and the others are not", () => {
    setup([pending(1), held(2)]);

    expect(within(rowOf("f2.mkv")).getByText("HELD")).toBeTruthy();
    expect(within(rowOf("f1.mkv")).queryByText("HELD")).toBeNull();
  });

  it("has a colour of its own: the dot, the row and the name", () => {
    setup([pending(1), held(2), held(3)]);
    const look = (name) => {
      const row = rowOf(name);
      return [
        row.querySelector("span").style.background,           // the dot
        row.style.background,
        screen.getByRole("button", { name }).style.color,
      ];
    };

    expect(look("f2.mkv")).toEqual(look("f3.mkv"));
    look("f1.mkv").forEach((value, i) => expect(look("f2.mkv")[i]).not.toBe(value));
  });

  it("can be removed but not moved to the top, where the worker would pass it over", () => {
    setup([pending(1), held(2)]);

    const buttons = (name) => within(rowOf(name)).getAllByRole("button")
      .map(b => b.getAttribute("aria-label")).filter(Boolean);
    expect(buttons("f1.mkv")).toEqual(["Move to top of queue", "Remove from queue"]);
    expect(buttons("f2.mkv")).toEqual(["Remove from queue"]);
  });

  it("is counted beside the total, which is left alone when nothing is held", () => {
    setup([pending(1), held(2), held(3)]);
    expect(screen.getByText("3 · 2 held")).toBeTruthy();
    cleanup();

    setup([pending(1), pending(2)]);
    expect(screen.getByText("QUEUE").nextSibling.textContent).toBe("2");
  });
});
