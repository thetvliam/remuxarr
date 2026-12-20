/**
 * QueuePanel — the CLEAR QUEUE control.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * The panel had no tests. Its visibility rule was written as a filter on
 * item.status, which could not then exclude anything: /api/queue/ returned
 * only pending and processing rows, and useAppData's pendingQueue strips the
 * processing ones before this panel is rendered. (It returns files waiting in
 * review too now, and the rule is a filter on the status again; see below.) Rewriting it as items.length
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
 *
 * The review tests are for a file waiting for an answer on the Review page,
 * which /api/queue/ lists. With them are the review tests in
 * DetailModal.test.jsx and App.test.jsx, and this is their record. Verified by
 * mutation, 17 applied, 17 killed, each surviving these three files as they
 * stood first (the backend's are in tests/test_queue_routes.py):
 *
 *   • no REVIEW badge                              → "is marked..."
 *   • no tint on the row; the name not muted       → "has a colour of its own"
 *   • ↑ TOP on a review row; × on one              → "can be neither moved..."
 *   • the count without its review part; the plain
 *     total when nothing is held                   → "is counted beside..."
 *   • CLEAR QUEUE counting every row               → "is not offered when
 *                                                    only files waiting..."
 *   • the active strip counting a review as next   → App, "leaves the active
 *                                                    strip idle..."
 *   • the window's line about the Review page gone → DetailModal, "says what
 *                                                    it waits for"
 *   • OPEN REVIEW not rendered; the button row not
 *     shown for it alone                           → DetailModal, "offers OPEN
 *                                                    REVIEW on its own", and
 *                                                    App, "opens the Review
 *                                                    page..."
 *   • App not passing it; its handler not going
 *     to the Review page                           → App, "opens the Review
 *                                                    page..."
 *
 * Three more were written after the tests, for the tests that killed none of
 * the above, and also survived those files first: the line, OPEN REVIEW in
 * App, and the button shown for any status rather than for a handler (killed
 * by "says nothing of the sort about any other", "offers no OPEN REVIEW for a
 * job that is not in review" and "is not shown without a handler").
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

describe("QueuePanel — CLEAR QUEUE beside files waiting in review", () => {
  const review = (id) => ({ ...pending(id), status: "manual_review" });

  it("is not offered when only files waiting in review are listed", () => {
    // It takes pending rows only (queue.clear_pending), and with reviews alone
    // it answered "Queue is already empty" and left every row in place.
    setup([review(1), review(2)]);
    expect(clearButton()).toBeNull();
  });

  it("is offered beside them once a job is waiting", () => {
    setup([review(1), pending(2)]);
    expect(clearButton()).toBeTruthy();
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

describe("QueuePanel — a file waiting for an answer on the Review page", () => {
  const held = (id) => ({ ...pending(id), held_for_links: true });
  const review = (id) => ({ ...pending(id), status: "manual_review" });
  const rowOf = (name) => screen.getByRole("button", { name }).parentElement.parentElement;

  it("is marked, and the others are not", () => {
    setup([pending(1), held(2), review(3)]);

    expect(within(rowOf("f3.mkv")).getByText("REVIEW")).toBeTruthy();
    expect(within(rowOf("f1.mkv")).queryByText("REVIEW")).toBeNull();
    expect(within(rowOf("f2.mkv")).queryByText("REVIEW")).toBeNull();
  });

  it("has a colour of its own: the dot, the row and the name", () => {
    setup([pending(1), review(2), review(3)]);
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

  it("can be neither moved to the top nor removed: it is answered on the Review page", () => {
    // The worker never takes it, so ↑ TOP is refused; × on it is the Review
    // page's Skip, which brings the question back at the next scan.
    setup([pending(1), review(2)]);

    const buttons = (name) => within(rowOf(name)).getAllByRole("button")
      .map(b => b.getAttribute("aria-label")).filter(Boolean);
    expect(buttons("f1.mkv")).toEqual(["Move to top of queue", "Remove from queue"]);
    expect(buttons("f2.mkv")).toEqual([]);
  });

  it("is counted beside the total and the held ones", () => {
    setup([pending(1), held(2), review(3), review(4)]);
    expect(screen.getByText("4 · 1 held · 2 review")).toBeTruthy();
    cleanup();

    setup([review(1), review(2)]);
    expect(screen.getByText("2 · 2 review")).toBeTruthy();
  });
});
