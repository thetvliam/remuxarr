/**
 * DetailModal — the Ask again button.
 *
 * Ask again forgets every answer and confirmation stored for the item's file
 * and decides it again (POST /api/queue/{id}/ask-again, see
 * tests/test_ask_again.py). Nothing brings the answers back short of
 * answering again, so the button takes two clicks, through useArmedConfirm
 * as the Settings actions that cannot be undone do. App decides whether to
 * offer it (see App.test.jsx); the modal shows it only when given a handler.
 *
 * Verified by mutation: the confirm step removed, the button never rendered,
 * and the action row still shown only for Retry or Dismiss, all three
 * survived the suite without this file and are killed here.
 *
 * The setting-names tests: a setting's name in the reason, and in a planned
 * action, is shown as a chip through SettingText. Each of the two shown as
 * it is survived the unchanged 817-test suite, and each is killed by its
 * own test.
 *
 * The profile a plan was made with: 5 mutants, 5 killed, each surviving the
 * tests that rendered the window before. Left out; always there, as Default
 * where the plan has none; in front of the container; in capitals; and a long
 * name that cannot break.
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DetailModal } from "../DetailModal";
import { CONFIRM_MS } from "../../constants";
import { ThemeProvider } from "../../theme";

const ITEM = {
  id: 5, status: "success", reason: "Remove 1 subtitle track",
  file: { id: 1, filename: "Ep1.mkv", path: "/tv/Show/Ep1.mkv", ask_again_changes: true },
  planned_actions: [],
};

const show = (props) => render(
  <ThemeProvider>
    <DetailModal item={ITEM} onClose={() => {}} {...props} />
  </ThemeProvider>,
);

afterEach(() => vi.useRealTimers());

describe("DetailModal — Ask again", () => {
  it("is not shown without a handler", () => {
    show({ onRetry: () => {}, onDismiss: () => {} });

    expect(screen.queryByRole("button", { name: /ASK AGAIN/ })).toBeNull();
  });

  it("asks for a second click before forgetting anything", () => {
    const onAskAgain = vi.fn();
    show({ onAskAgain });

    fireEvent.click(screen.getByRole("button", { name: "↺ ASK AGAIN" }));
    expect(onAskAgain).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "CLICK AGAIN TO CONFIRM" }));
    expect(onAskAgain).toHaveBeenCalledTimes(1);
  });

  it("disarms itself when the second click does not come", () => {
    vi.useFakeTimers();
    const onAskAgain = vi.fn();
    show({ onAskAgain });

    fireEvent.click(screen.getByRole("button", { name: "↺ ASK AGAIN" }));
    act(() => { vi.advanceTimersByTime(CONFIRM_MS); });

    fireEvent.click(screen.getByRole("button", { name: "↺ ASK AGAIN" }));
    expect(onAskAgain).not.toHaveBeenCalled();
  });

  it("is shown on its own, without Retry or Dismiss", () => {
    /* A pending item has neither, and is where an answer that put a file in
     * the queue is most likely to be taken back. */
    show({ item: { ...ITEM, status: "pending" }, onAskAgain: () => {} });

    expect(screen.getByRole("button", { name: "↺ ASK AGAIN" })).toBeTruthy();
  });
});

describe("DetailModal — setting names", () => {
  const ACTION = {
    order: 0, action_type: "drop_track",
    description: "Drop audio [und] aac stereo (stream 3) — untagged, taken as ger "
                 + "(⟦Primary Language⟧): not in keep list",
  };
  const showMarked = () => show({
    item: { ...ITEM, planned_actions: [ACTION],
            reason: "Remuxarr cannot write FLV files, so this one is left as it is. "
                    + "Turn on ⟦Prefer MP4 Container⟧ to convert it." },
  });

  it("shows a setting's name in the reason as a chip", () => {
    showMarked();

    expect(screen.getByText("Prefer MP4 Container").style.whiteSpace).toBe("nowrap");
  });

  it("shows a setting's name in a planned action as a chip", () => {
    showMarked();

    expect(screen.getByText("Primary Language").style.whiteSpace).toBe("nowrap");
  });
});

/* A tooltip explains the badge in the queue, and a phone shows no tooltips, so
 * the window says what the job is waiting for. Mutants recorded in
 * tests/test_hard_linked_files.py. */
describe("DetailModal — the setting profile a plan was made with", () => {
  /* The labels of the figures, in their order. */
  const figures = () => [...screen.getByText("SIZE").parentElement.parentElement.children]
    .map(figure => figure.firstChild.textContent);

  it("follows the container, by the name it was given", () => {
    show({ item: { ...ITEM, profile_name: "Anime", bytes_saved: 1048576, bytes_saved_pct: 40 } });

    expect(figures()).toEqual(["SIZE", "DURATION", "CONTAINER", "PROFILE", "SAVED"]);
    expect(screen.getByText("PROFILE").nextSibling.textContent).toBe("Anime");
  });

  it("is left out of a plan made while there were none", () => {
    show({ item: { ...ITEM, profile_name: null } });

    expect(figures()).toEqual(["SIZE", "DURATION", "CONTAINER"]);
  });

  it("can break a long name anywhere", () => {
    /* jsdom has no layout. In Chromium 32 letters without a space ran up to
     * 167px past the window at 320px wide, in the four themes whose letters
     * differ in width, and the window scrolled sideways. */
    show({ item: { ...ITEM, profile_name: "W".repeat(32) } });

    expect(screen.getByText("W".repeat(32)).style.overflowWrap).toBe("anywhere");
  });
});

describe("DetailModal — a job held for its file's hard links", () => {
  it("is marked, and says what it waits for", () => {
    show({ item: { ...ITEM, status: "pending", held_for_links: true } });

    expect(screen.getByText("HELD")).toBeTruthy();
    expect(screen.getByText(/has another hard link/)).toBeTruthy();
  });

  it("says nothing of the sort about any other", () => {
    show({ item: { ...ITEM, status: "pending", held_for_links: false } });

    expect(screen.queryByText("HELD")).toBeNull();
    expect(screen.queryByText(/hard link/)).toBeNull();
  });
});

/* A file in review is answered on the Review page, and the Queue lists it, so
 * the window opened from its row says so and leads there. App decides whether
 * to offer OPEN REVIEW (see App.test.jsx). Mutants recorded in
 * QueuePanel.test.jsx with the rest of that change's. */
describe("DetailModal — a file waiting for an answer on the Review page", () => {
  const REVIEW = { ...ITEM, status: "manual_review",
                   file: { ...ITEM.file, ask_again_changes: false } };

  it("says what it waits for", () => {
    show({ item: REVIEW });

    expect(screen.getByText(/Waiting for your answer on the Review page/)).toBeTruthy();
  });

  it("says nothing of the sort about any other", () => {
    show({ item: { ...ITEM, status: "pending" } });

    expect(screen.queryByText(/Review page/)).toBeNull();
  });

  it("offers OPEN REVIEW on its own, without Retry, Dismiss or Ask again", () => {
    const onOpenReview = vi.fn();
    show({ item: REVIEW, onOpenReview });

    fireEvent.click(screen.getByRole("button", { name: "OPEN REVIEW" }));
    expect(onOpenReview).toHaveBeenCalledTimes(1);
  });

  it("is not shown without a handler", () => {
    show({ item: REVIEW, onDismiss: () => {} });

    expect(screen.queryByRole("button", { name: "OPEN REVIEW" })).toBeNull();
  });
});

/* PROCESS NOW on a preview, with dry run on. The worker makes another preview
 * of a job picked up then, so the button did nothing but swap the preview for
 * an identical one.
 *
 * Verified by mutation, 5 applied, 5 killed, all five surviving the 1200-test
 * suite with the change made: the button left enabled, the reason not shown,
 * the reason not tied to the button, every status treated as a preview, and
 * the disabled button counted by the Tab handling. That one was also measured
 * in Chromium, where Tab left the window on the second or third press. App
 * handing over whether dry run is on is App.test.jsx's, and the server's own
 * refusal tests/test_history_routes.py's. */
describe("DetailModal — PROCESS NOW while dry run is on", () => {
  const PREVIEW = { ...ITEM, status: "dry_run" };
  const process = () => screen.getByRole("button", { name: "▶ PROCESS NOW" });

  it("is greyed out, and says what to do", () => {
    const onRetry = vi.fn();
    show({ item: PREVIEW, onRetry, dryRun: true });

    expect(process().disabled).toBe(true);
    fireEvent.click(process());
    expect(onRetry).not.toHaveBeenCalled();
    const reason = document.getElementById(process().getAttribute("aria-describedby"));
    expect(reason.textContent).toBe("Turn off Dry Run Mode to process this file.");
  });

  it("works, and says nothing, with dry run off", () => {
    const onRetry = vi.fn();
    show({ item: PREVIEW, onRetry, dryRun: false });

    fireEvent.click(process());
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/to process this file/)).toBeNull();
  });

  it("leaves Retry alone: that makes a preview while dry run is on", () => {
    const onRetry = vi.fn();
    show({ item: { ...ITEM, status: "failed" }, onRetry, dryRun: true });

    fireEvent.click(screen.getByRole("button", { name: "↻ RETRY" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/to process this file/)).toBeNull();
  });

  it("keeps Tab inside the window", () => {
    show({ item: PREVIEW, onRetry: () => {}, onDismiss: () => {}, dryRun: true });
    const dismiss = screen.getByRole("button", { name: "DISMISS" });
    const close = screen.getByRole("button", { name: "Close details" });

    dismiss.focus();
    fireEvent.keyDown(dismiss, { key: "Tab" });
    expect(document.activeElement).toBe(close);

    fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(dismiss);
  });
});
