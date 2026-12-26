/**
 * useActions — every mutating user action.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * useActions is the write half of the app: every button that changes server
 * state routes through here. It had no tests — 18 mutations, 18 survivors.
 *
 * Three clusters carry documented, already-shipped bugs whose incident notes
 * live in the source and nowhere else:
 *
 *   THE DRY RUN INTERLOCK
 *     toggleDryRun updates optimistically and MUST roll back on failure. With
 *     the rollback gone the header shows ◆ DRY RUN and a toast confirms it
 *     while the backend goes on actually remuxing files. The source calls this
 *     "the difference between a preview and an irreversible write".
 *
 *   THE INVALIDATION TAGS
 *     useAppData's docstring records four call sites that needed
 *     invalidateHistory and did not have it, leaving dismissed and cancelled
 *     rows on screen. The tag matters as much as the call: retryItem is tagged
 *     FROM THE ITEM because it also backs the modal's ▶ PROCESS NOW button for
 *     dry_run rows, and eventAffectsTab("failed", "dry_run") is false — a
 *     hardcoded "failed" left the Dry Run tab showing a row that no longer
 *     existed. dismissQueueItem and clearQueue tag "failed" because the DELETE
 *     sets status "cancelled" and history.py folds cancelled into that tab.
 *     retryAllFailed tags null: it deletes each row before the re-run decides
 *     anything, so one click can empty rows out of Failed and write new ones
 *     into Skipped in the same call.
 *
 *   THE COUNTS
 *     retryAllFailed reads its counts straight into UI copy. "needs review"
 *     items are not done — they are waiting on the user — and folding them
 *     into either other count hid that entirely.
 *
 * The hook takes the whole useAppData bundle and has no state of its own, so
 * these tests pass spies for every setter and assert on what it calls.
 */
import { describe, expect, it, vi, beforeEach } from "vitest";

import { useActions } from "../useActions";
import { REASON_TOAST_MS } from "../useAppData";

/* ── Harness ────────────────────────────────────────────────────────────── */

let deps;
let responses;

/** Queue a response per fetch call, in order. */
function mockFetch(...queued) {
  responses = [...queued];
  vi.stubGlobal("fetch", vi.fn(async (url, opts = {}) => {
    const next = responses.shift() ?? { ok: true, body: {} };
    fetchCalls.push({ url: String(url), method: opts.method, body: opts.body });
    if (next.throws) throw new Error("network down");
    return { ok: next.ok !== false, json: async () => next.body ?? {} };
  }));
}

let fetchCalls;

beforeEach(() => {
  fetchCalls = [];
  deps = {
    api: "",
    dryRun: false,          setDryRun:       vi.fn(),
           workerPaused: false,    setWorkerPaused: vi.fn(),
           autoStart: true,        setAutoStart:    vi.fn(),
           setScanning:      vi.fn(),
           setModal:         vi.fn(),
           toast:            vi.fn(),
           fetchAll:         vi.fn(),
           fetchForge:       vi.fn(),
           invalidateHistory: vi.fn(),
           setForgeRefreshKey: vi.fn(),
           refreshAfterReviewResolved: vi.fn(),
  };
});

/** Build the hook. It holds no state, so calling it directly is safe.
 *  Named with a `use` prefix so react-hooks/rules-of-hooks recognises it as a
 *  custom hook rather than a plain function calling a hook illegally — the
 *  rule is satisfied rather than suppressed. */
const useSubject = (overrides = {}) => useActions({ ...deps, ...overrides });

const ITEM = { id: 7, status: "failed", file: { filename: "Movie.mkv" } };

/* ── The dry run interlock ──────────────────────────────────────────────── */

describe("useActions — toggleDryRun", () => {
  it("sends the TOGGLED value, not the current one", async () => {
    mockFetch({ ok: true });
    await useSubject({ dryRun: false }).toggleDryRun();

    expect(JSON.parse(fetchCalls[0].body)).toEqual({ value: true });
  });

  it("turns dry run off when it was on", async () => {
    mockFetch({ ok: true });
    await useSubject({ dryRun: true }).toggleDryRun();

    expect(JSON.parse(fetchCalls[0].body)).toEqual({ value: false });
    expect(deps.setDryRun).toHaveBeenCalledWith(false);
  });

  it("rolls the toggle back when the request fails", async () => {
    // Without this the header claims DRY RUN while the backend remuxes.
    mockFetch({ ok: false });
    await useSubject({ dryRun: false }).toggleDryRun();

    expect(deps.setDryRun).toHaveBeenNthCalledWith(1, true);   // optimistic
    expect(deps.setDryRun).toHaveBeenNthCalledWith(2, false);  // rolled back
    expect(deps.setDryRun).toHaveBeenLastCalledWith(false);
  });

  it("rolls back on a network error too", async () => {
    mockFetch({ throws: true });
    await useSubject({ dryRun: false }).toggleDryRun();

    expect(deps.setDryRun).toHaveBeenLastCalledWith(false);
  });

  it("reports the failure loudly rather than silently", async () => {
    mockFetch({ ok: false });
    await useSubject({ dryRun: false }).toggleDryRun();

    expect(deps.toast).toHaveBeenCalledTimes(1);
    const [msg, tone] = deps.toast.mock.calls[0];
    expect(tone).toBe("error");
    expect(msg).toMatch(/dry run/i);
  });
});

/* ── Worker controls ────────────────────────────────────────────────────── */

describe("useActions — togglePause", () => {
  it("pauses a running worker", async () => {
    mockFetch({ ok: true });
    await useSubject({ workerPaused: false }).togglePause();

    expect(fetchCalls[0].url).toContain("/api/worker/pause");
    expect(deps.setWorkerPaused).toHaveBeenCalledWith(true);
  });

  it("resumes a paused worker", async () => {
    mockFetch({ ok: true });
    await useSubject({ workerPaused: true }).togglePause();

    expect(fetchCalls[0].url).toContain("/api/worker/resume");
    expect(deps.setWorkerPaused).toHaveBeenCalledWith(false);
  });

  it("does not flip the UI when the request fails", async () => {
    mockFetch({ ok: false });
    await useSubject({ workerPaused: false }).togglePause();

    expect(deps.setWorkerPaused).not.toHaveBeenCalled();
  });

  /* Not flipping the UI was only half of it. The button is a toggle whose
   *  label comes from workerPaused, so a refused POST left PAUSE reading
   *  PAUSE with no toast — indistinguishable from a click that never
   *  registered, which invites clicking again. abortJob and cancelScan both
   *  report theirs; this one reported nothing. */
  it("reports a refused pause rather than doing nothing at all", async () => {
    mockFetch({ ok: false });
    await useSubject({ workerPaused: false }).togglePause();

    expect(deps.toast).toHaveBeenCalledWith(expect.any(String), "error");
  });

  it("reports a pause the network never delivered", async () => {
    mockFetch({ throws: true });
    await useSubject({ workerPaused: false }).togglePause();

    expect(deps.toast).toHaveBeenCalledWith(expect.any(String), "error");
  });

  it("names the state the worker is still in, not the one that failed", async () => {
    // Nothing changed, so what the user needs is which state still holds.
    mockFetch({ ok: false });
    await useSubject({ workerPaused: true }).togglePause();

    expect(deps.toast.mock.calls[0][0]).toMatch(/still PAUSED/);
  });

  it("reports the other direction correctly", async () => {
    mockFetch({ ok: false });
    await useSubject({ workerPaused: false }).togglePause();

    expect(deps.toast.mock.calls[0][0]).toMatch(/still RUNNING/);
  });
});

describe("useActions — triggerScan", () => {
  it("starts a scan and says so", async () => {
    mockFetch({ ok: true });
    await useSubject().triggerScan();

    expect(fetchCalls[0].url).toContain("/api/scan/trigger");
    expect(deps.setScanning).toHaveBeenCalledWith(true);
    expect(deps.toast).toHaveBeenCalledWith(expect.any(String), "notice");
  });

  /* The failure branch existed only to undo the optimistic spinner. A SCAN
   *  click that 500'd therefore flickered the button and stopped, which reads
   *  as a scan that found nothing rather than one that never began — while
   *  cancelScan, immediately below it in the source, reported its own failure
   *  properly. */
  it("reports a refused scan, not just an un-flickered button", async () => {
    mockFetch({ ok: false });
    await useSubject().triggerScan();

    expect(deps.toast).toHaveBeenCalledWith(expect.any(String), "error");
  });

  it("reports a scan the network never delivered", async () => {
    mockFetch({ throws: true });
    await useSubject().triggerScan();

    expect(deps.toast).toHaveBeenCalledWith(expect.any(String), "error");
  });

  it("still clears the optimistic spinner when it fails", async () => {
    mockFetch({ ok: false });
    await useSubject().triggerScan();

    expect(deps.setScanning).toHaveBeenLastCalledWith(false);
  });

  it("does not claim a scan started when it did not", async () => {
    mockFetch({ ok: false });
    await useSubject().triggerScan();

    expect(deps.toast).not.toHaveBeenCalledWith(expect.any(String), "notice");
  });

  it("shows the worker as paused when auto-start is off", async () => {
    // The backend pauses the worker after a scan queued with auto-start off;
    // the UI reflects it immediately rather than waiting for the event.
    mockFetch({ ok: true });
    await useSubject({ autoStart: false }).triggerScan();

    expect(deps.setWorkerPaused).toHaveBeenCalledWith(true);
  });

  it("leaves the worker alone when auto-start is on", async () => {
    mockFetch({ ok: true });
    await useSubject({ autoStart: true }).triggerScan();

    expect(deps.setWorkerPaused).not.toHaveBeenCalled();
  });

  it("does not pause the worker on a failed scan", async () => {
    mockFetch({ ok: false });
    await useSubject({ autoStart: false }).triggerScan();

    expect(deps.setWorkerPaused).not.toHaveBeenCalled();
  });
});

describe("useActions — abortJob", () => {
  it("disables auto-start so the queue stops rather than skipping ahead", async () => {
    // Protects a user who starts a scan without dry run and needs the WHOLE
    // queue to stop, not just the current file.
    mockFetch({ ok: true });
    await useSubject().abortJob(3);

    expect(deps.setAutoStart).toHaveBeenCalledWith(false);
  });

  it("leaves auto-start alone when the abort fails", async () => {
    mockFetch({ ok: false });
    await useSubject().abortJob(3);

    expect(deps.setAutoStart).not.toHaveBeenCalled();
  });
});

/* ── History invalidation ───────────────────────────────────────────────── */

describe("useActions — retryItem", () => {
  it("tags the invalidation from the item, not a hardcoded 'failed'", async () => {
    // The modal's ▶ PROCESS NOW button routes dry_run items through here, and
    // eventAffectsTab("failed", "dry_run") is false — a hardcoded tag left the
    // Dry Run tab showing a row that had already been deleted.
    mockFetch({ ok: true });
    await useSubject().retryItem({ ...ITEM, status: "dry_run" });

    expect(deps.invalidateHistory).toHaveBeenCalledWith("dry_run");
  });

  it("passes a failed item's own status through", async () => {
    mockFetch({ ok: true });
    await useSubject().retryItem({ ...ITEM, status: "failed" });

    expect(deps.invalidateHistory).toHaveBeenCalledWith("failed");
  });

  it("falls back to null when the item has no status", async () => {
    mockFetch({ ok: true });
    await useSubject().retryItem({ id: 7, file: { filename: "x.mkv" } });

    expect(deps.invalidateHistory).toHaveBeenCalledWith(null);
  });

  it("does not invalidate, close the modal, or claim success on failure", async () => {
    mockFetch({ ok: false });
    await useSubject().retryItem(ITEM);

    expect(deps.invalidateHistory).not.toHaveBeenCalled();
    expect(deps.setModal).not.toHaveBeenCalled();
    expect(deps.toast).toHaveBeenCalledWith(expect.stringMatching(/could not/i), "error");
  });
});

/* What the toast says a retry did. queue._retry_with_reprobe replies with the
 * new item when it queued one or sent the file to Review, and otherwise with
 * the file's status: "skipped" when it needs nothing, or the status of a job
 * already running for it, when nothing new is queued either. Every success
 * said "Re-queued", and a refusal left out the server's reason. The reply
 * shapes were taken from the real endpoint, the review one from its code.
 *
 * Verified by mutation, 6 applied, 6 killed, all six surviving these tests'
 * absence first: no review branch, no needs-no-changes branch, any reply
 * without an item read as needing no changes, the reason left out of a
 * refusal, no re-queued branch, and "Re-queued" for every success as before.
 * Run against the three test files that reach useActions (this one,
 * useAppData.test.js and App.test.jsx) on both sides. The held reply's mutant
 * is recorded in tests/test_hard_linked_files.py. */
describe("useActions — what a retry says it did", () => {
  it("says the file was queued again when it was", async () => {
    mockFetch({ ok: true, body: { id: 12, status: "pending" } });
    await useSubject().retryItem(ITEM);

    expect(deps.toast).toHaveBeenCalledWith("Re-queued: Movie.mkv", "notice");
  });

  it("says when the job it queued is held for the file's hard links", async () => {
    mockFetch({ ok: true, body: { id: 12, status: "pending", held_for_links: true } });
    await useSubject().retryItem(ITEM);

    expect(deps.toast).toHaveBeenCalledWith(
      "Re-queued: Movie.mkv, held for its other hard link", "notice");
  });

  it("says the file is waiting in Review when that is where it went", async () => {
    mockFetch({ ok: true, body: { id: 12, status: "manual_review" } });
    await useSubject().retryItem(ITEM);

    expect(deps.toast).toHaveBeenCalledWith("Movie.mkv is waiting in Review", "notice");
    expect(deps.setModal).toHaveBeenCalledWith(null);
  });

  it("says the file needs no changes when nothing was queued for it", async () => {
    mockFetch({ ok: true, body: {
      success: true, message: "File re-evaluated — no further action needed.",
      media_status: "skipped" } });
    await useSubject().retryItem(ITEM);

    expect(deps.toast).toHaveBeenCalledWith("Re-checked: Movie.mkv needs no changes", "notice");
  });

  it("does not say a file with a job already running needs no changes", async () => {
    // The reply's message says "no further action needed" here too, which is
    // why the toast is chosen from the status and not from the message.
    mockFetch({ ok: true, body: {
      success: true, message: "File re-evaluated — no further action needed.",
      media_status: "processing" } });
    await useSubject().retryItem({ ...ITEM, status: "success" });

    expect(deps.toast).toHaveBeenCalledWith(
      "Re-checked: Movie.mkv, nothing new was queued", "notice");
  });

  it("keeps the modal open and gives the server's reason when refused", async () => {
    mockFetch({ ok: false, body: { detail: "File no longer exists on disk: /media/Movie.mkv" } });
    await useSubject().retryItem(ITEM);

    expect(deps.setModal).not.toHaveBeenCalled();
    expect(deps.toast).toHaveBeenCalledWith(
      "Could not re-queue Movie.mkv: File no longer exists on disk: /media/Movie.mkv", "error",
      REASON_TOAST_MS);
  });

  it("reports a request that never arrived, with no reason to give", async () => {
    mockFetch({ throws: true });
    await useSubject().retryItem(ITEM);

    expect(deps.setModal).not.toHaveBeenCalled();
    expect(deps.toast).toHaveBeenCalledWith("Could not re-queue Movie.mkv", "error");
  });
});

/* A file AC3 Forge refuses for its hard links is one the user can do something
 * about, and the Forge page shows the reason nowhere else. Mutant recorded in
 * tests/test_hard_linked_files.py. */
describe("useActions — a file the forge will not take", () => {
  it("gives the server's reason, for long enough to read it", async () => {
    mockFetch({ ok: false, body: { detail: "This file has another hard link." } });
    await useSubject().forgeAdd(7);

    expect(deps.toast).toHaveBeenCalledWith(
      "Could not add to the forge queue: This file has another hard link.",
      "error", REASON_TOAST_MS);
  });

  it("says so without one when the request never arrived", async () => {
    mockFetch({ throws: true });
    await useSubject().forgeAdd(7);

    expect(deps.toast).toHaveBeenCalledWith("Could not add to the forge queue", "error");
  });
});

describe("useActions — dismissItem", () => {
  it("invalidates history so the dismissed row leaves the panel", async () => {
    // fetchAll refetches queue/active/review/worker/scan — never history.
    mockFetch({ ok: true });
    await useSubject().dismissItem(ITEM);

    expect(deps.invalidateHistory).toHaveBeenCalledWith("failed");
  });

  it("tags from the item, since it could have been in any tab", async () => {
    mockFetch({ ok: true });
    await useSubject().dismissItem({ ...ITEM, status: "success" });

    expect(deps.invalidateHistory).toHaveBeenCalledWith("success");
  });

  it("does not invalidate when the DELETE fails", async () => {
    mockFetch({ ok: false });
    await useSubject().dismissItem(ITEM);

    expect(deps.invalidateHistory).not.toHaveBeenCalled();
  });
});

/* ── Queue actions ──────────────────────────────────────────────────────── */

/* A refused removal gives the server's reason, as a refused retry does: the
 * job has started (400, "Cannot cancel item with status 'processing'") or is
 * gone (404). Every refusal read "Failed to remove item".
 *
 * Verified by mutation, 2 applied, 2 killed, both surviving the whole
 * frontend suite without the refusal test first (with this block's two
 * toasts brought to the new wording): the reason left out, and read from
 * another field. */
describe("useActions — dismissQueueItem", () => {
  it("treats a non-ok response as a failure, not just a thrown one", async () => {
    // fetch only rejects on a network failure, so a catch alone let a 500
    // through to the success toast.
    mockFetch({ ok: false });
    await useSubject().dismissQueueItem(ITEM);

    expect(deps.toast).toHaveBeenCalledWith("Could not remove Movie.mkv", "error");
    expect(deps.toast).not.toHaveBeenCalledWith(
      expect.stringMatching(/removed from queue/i), expect.anything());
  });

  it("gives the server's reason when it refuses", async () => {
    // The worker can take the job between the queue showing it and the
    // click; the refusal says so, and the toast used to drop it.
    mockFetch({ ok: false, body: { detail: "Cannot cancel item with status 'processing'" } });
    await useSubject().dismissQueueItem(ITEM);

    expect(deps.toast).toHaveBeenCalledWith(
      "Could not remove Movie.mkv: Cannot cancel item with status 'processing'", "error");
  });

  it("reports failure on a network error too", async () => {
    mockFetch({ throws: true });
    await useSubject().dismissQueueItem(ITEM);

    expect(deps.toast).toHaveBeenCalledWith("Could not remove Movie.mkv", "error");
  });

  it("tags the invalidation 'failed', because the item becomes 'cancelled'", async () => {
    // history.py folds cancelled into the Failed tab.
    mockFetch({ ok: true });
    await useSubject().dismissQueueItem(ITEM);

    expect(deps.invalidateHistory).toHaveBeenCalledWith("failed");
  });

  it("does not invalidate when the request failed", async () => {
    mockFetch({ ok: false });
    await useSubject().dismissQueueItem(ITEM);

    expect(deps.invalidateHistory).not.toHaveBeenCalled();
  });
});

describe("useActions — clearQueue", () => {
  it("reports how many items were removed", async () => {
    mockFetch({ ok: true, body: { cancelled: 4 } });
    await useSubject().clearQueue();

    expect(deps.toast).toHaveBeenCalledWith(
      expect.stringContaining("4 items removed"), "neutral");
  });

  it("uses the singular for exactly one item", async () => {
    mockFetch({ ok: true, body: { cancelled: 1 } });
    await useSubject().clearQueue();

    const [msg] = deps.toast.mock.calls[0];
    expect(msg).toContain("1 item removed");
    expect(msg).not.toContain("1 items");
  });

  it("says the queue was already empty when nothing was cancelled", async () => {
    mockFetch({ ok: true, body: { cancelled: 0 } });
    await useSubject().clearQueue();

    expect(deps.toast).toHaveBeenCalledWith("Queue is already empty", "neutral");
  });

  it("invalidates the Failed tab, where cancelled items land", async () => {
    mockFetch({ ok: true, body: { cancelled: 2 } });
    await useSubject().clearQueue();

    expect(deps.invalidateHistory).toHaveBeenCalledWith("failed");
  });
});

/* ── Bulk retry counts ──────────────────────────────────────────────────── */

describe("useActions — retryAllFailed", () => {
  it("reports every non-zero count", async () => {
    mockFetch({ ok: true, body: { retried: 3, skipped: 2, manual_review: 1, errors: [] } });
    await useSubject().retryAllFailed();

    const [msg] = deps.toast.mock.calls[0];
    expect(msg).toContain("3 requeued");
    expect(msg).toContain("2 skipped");
    expect(msg).toContain("1 need review");
  });

  it("surfaces items needing review separately, not folded into another count", async () => {
    // These are not done — they are waiting on the user in the Review tab.
    mockFetch({ ok: true, body: { retried: 0, skipped: 0, manual_review: 5, errors: [] } });
    await useSubject().retryAllFailed();

    expect(deps.toast.mock.calls[0][0]).toContain("5 need review");
  });

  it("reports errored items with a count", async () => {
    mockFetch({ ok: true, body: { retried: 1, skipped: 0, manual_review: 0, errors: ["a", "b"] } });
    await useSubject().retryAllFailed();

    expect(deps.toast.mock.calls[0][0]).toContain("2 errored");
  });

  it("omits zero counts rather than listing them", async () => {
    mockFetch({ ok: true, body: { retried: 3, skipped: 0, manual_review: 0, errors: [] } });
    await useSubject().retryAllFailed();

    const [msg] = deps.toast.mock.calls[0];
    expect(msg).toContain("3 requeued");
    expect(msg).not.toContain("skipped");
    expect(msg).not.toContain("need review");
  });

  it("says there was nothing to retry when every count is zero", async () => {
    mockFetch({ ok: true, body: { retried: 0, skipped: 0, manual_review: 0, errors: [] } });
    await useSubject().retryAllFailed();

    expect(deps.toast).toHaveBeenCalledWith("No failed items to retry", "neutral");
  });

  it("invalidates every tab when the retry only produced skips", async () => {
    /* Was "only invalidates history when something was actually requeued",
       asserting no invalidation here on the grounds that nothing had left the
       Failed tab. That reading of the response was wrong. retry-all deletes
       each item BEFORE the re-run decides anything, and a re-run that finds
       the file needs no work writes a skipped QueueItem in its place — so
       these four rows left Failed and four arrived in Skipped, with nothing
       requeued. The only case that really changes nothing is a source file
       missing from disk, which the endpoint folds into this same `skipped`
       figure and which therefore cannot be told apart here. */
    mockFetch({ ok: true, body: { retried: 0, skipped: 4, manual_review: 0, errors: [] } });
    await useSubject().retryAllFailed();

    expect(deps.invalidateHistory).toHaveBeenCalledWith(null);
  });

  it("invalidates every tab when the retry only produced reviews", async () => {
    /* Nothing requeued and nothing skipped, but the old rows have gone from
       Failed all the same. */
    mockFetch({ ok: true, body: { retried: 0, skipped: 0, manual_review: 3, errors: [] } });
    await useSubject().retryAllFailed();

    expect(deps.invalidateHistory).toHaveBeenCalledWith(null);
  });

  it("invalidates every tab, not just Failed, when items were requeued", async () => {
    /* Tagged "failed" before. eventAffectsTab("failed", "skipped") is false,
       so a mixed batch refreshed Failed and left Skipped showing rows that
       had moved — beside a badge count that had already updated, since
       HistoryPanel's counts are not gated. */
    mockFetch({ ok: true, body: { retried: 2, skipped: 1, manual_review: 0, errors: [] } });
    await useSubject().retryAllFailed();

    expect(deps.invalidateHistory).toHaveBeenCalledWith(null);
  });

  it("does not invalidate when there was nothing to retry", async () => {
    /* The empty case: no failed items at all, so no row anywhere changed and
       a refetch would be pure noise. */
    mockFetch({ ok: true, body: { retried: 0, skipped: 0, manual_review: 0, errors: [] } });
    await useSubject().retryAllFailed();

    expect(deps.invalidateHistory).not.toHaveBeenCalled();
  });

  it("does not invalidate when the request itself failed", async () => {
    /* Nothing was touched server-side, and refreshing would make a failed
       request look like a completed one. */
    mockFetch({ ok: false, body: {} });
    await useSubject().retryAllFailed();

    expect(deps.invalidateHistory).not.toHaveBeenCalled();
    expect(deps.toast).toHaveBeenCalledWith("Retry all failed", "error");
  });
});

/* ── The auto-start interlock ───────────────────────────────────────────── */

describe("useActions — toggleAutoStart", () => {
  /* Found by re-running this file's own mutation set: removing the rollback
   * from toggleAutoStart survived every test above. toggleDryRun's identical
   * interlock was covered four ways over and this one not at all — the two sit
   * ten lines apart and do the same optimistic-update-then-roll-back dance.
   *
   * It is the same class of failure and nearly as serious. Auto-start decides
   * whether the queue processes on its own. If the header shows it OFF while
   * the backend still has it ON, the user believes nothing will run and the
   * worker keeps remuxing — the mirror image of the dry-run bug, and equally
   * silent, since a failed PUT that leaves the UI flipped looks like success.
   */
  it("sends the TOGGLED value, not the current one", async () => {
    mockFetch({ ok: true });
    await useSubject({ autoStart: true }).toggleAutoStart();

    expect(JSON.parse(fetchCalls[0].body)).toEqual({ value: false });
    expect(fetchCalls[0].url).toContain("/api/settings/auto_start_jobs");
  });

  it("turns auto-start on when it was off", async () => {
    mockFetch({ ok: true });
    await useSubject({ autoStart: false }).toggleAutoStart();

    expect(JSON.parse(fetchCalls[0].body)).toEqual({ value: true });
    expect(deps.setAutoStart).toHaveBeenLastCalledWith(true);
  });

  it("rolls the toggle back when the request fails", async () => {
    mockFetch({ ok: false });
    await useSubject({ autoStart: true }).toggleAutoStart();

    expect(deps.setAutoStart).toHaveBeenNthCalledWith(1, false);  // optimistic
    expect(deps.setAutoStart).toHaveBeenNthCalledWith(2, true);   // rolled back
    expect(deps.setAutoStart).toHaveBeenLastCalledWith(true);
  });

  it("rolls back on a network error too", async () => {
    mockFetch({ throws: true });
    await useSubject({ autoStart: true }).toggleAutoStart();

    expect(deps.setAutoStart).toHaveBeenLastCalledWith(true);
  });

  it("reports the failure loudly rather than silently", async () => {
    mockFetch({ ok: false });
    await useSubject({ autoStart: true }).toggleAutoStart();

    const [msg, tone] = deps.toast.mock.calls[0];
    expect(tone).toBe("error");
    expect(msg).toMatch(/auto-start/i);
  });

  it("does not claim success when the request failed", async () => {
    mockFetch({ ok: false });
    await useSubject({ autoStart: true }).toggleAutoStart();

    expect(deps.toast).toHaveBeenCalledTimes(1);
    expect(deps.toast.mock.calls[0][0]).not.toMatch(/disabled|enabled/i);
  });

  /* Switching to MANUAL pauses the worker, which acts on the setting
   * changing (worker._loop), so PAUSE has to read paused straight away.
   * Switching to AUTO does not resume it, by decision: a paused queue waits
   * for Resume, and PAUSE must not claim it is running.
   *
   * Verified by mutation, 3 applied, 3 killed, all three surviving the whole
   * suite first: not marking it paused (the first test, and App's), marking
   * it running on a switch to AUTO (the second), and marking it paused
   * before the PUT has succeeded (the third). */
  it("marks the worker paused when switching to MANUAL", async () => {
    mockFetch({ ok: true });
    await useSubject({ autoStart: true }).toggleAutoStart();

    expect(deps.setWorkerPaused).toHaveBeenCalledWith(true);
  });

  it("leaves the pause alone when switching to AUTO", async () => {
    mockFetch({ ok: true });
    await useSubject({ autoStart: false, workerPaused: true }).toggleAutoStart();

    expect(deps.setWorkerPaused).not.toHaveBeenCalled();
  });

  it("does not mark the worker paused when the switch failed", async () => {
    mockFetch({ ok: false });
    await useSubject({ autoStart: true }).toggleAutoStart();

    expect(deps.setWorkerPaused).not.toHaveBeenCalled();
  });
});

/* ── Ask again ──────────────────────────────────────────────────────────── */

/* askAgainItem forgets what was answered for the item's file and decides it
 * again (POST /api/queue/{id}/ask-again). Its refresh is the one a resolved
 * review needs: the queue, History and the Review page's language sections
 * can all change. On failure the modal stays open with the server's reason,
 * which for a 409 says to wait for the file's job to finish.
 *
 * Verified by mutation, 4 applied, 4 killed, all four surviving the whole
 * suite first: the wrong endpoint, no refresh, the modal closed on failure,
 * and the server's reason left out of the toast. */
describe("useActions — askAgainItem", () => {
  const ASK = { id: 7, status: "success", file: { filename: "Movie.mkv", ask_again_changes: true } };

  it("posts to the item's ask-again endpoint and refreshes what it changed", async () => {
    mockFetch({ ok: true, body: { status: "manual_review" } });
    await useSubject().askAgainItem(ASK);

    expect(fetchCalls[0]).toMatchObject({ url: "/api/queue/7/ask-again", method: "POST" });
    expect(deps.setModal).toHaveBeenCalledWith(null);
    expect(deps.refreshAfterReviewResolved).toHaveBeenCalledTimes(1);
    expect(deps.toast).toHaveBeenCalledWith(
      "Answers forgotten: Movie.mkv is waiting in Review", "notice");
  });

  it("says so when the file needed no question this time", async () => {
    mockFetch({ ok: true, body: { success: true, media_status: "skipped" } });
    await useSubject().askAgainItem(ASK);

    expect(deps.toast).toHaveBeenCalledWith(
      "Answers forgotten: Movie.mkv decided again", "notice");
  });

  it("keeps the modal open and gives the server's reason on failure", async () => {
    mockFetch({ ok: false, body: { detail: "This file is being processed. Ask again once its job has finished." } });
    await useSubject().askAgainItem(ASK);

    expect(deps.setModal).not.toHaveBeenCalled();
    expect(deps.refreshAfterReviewResolved).not.toHaveBeenCalled();
    expect(deps.toast).toHaveBeenCalledWith(
      "Could not ask again for Movie.mkv: This file is being processed. Ask again once its job has finished.",
      "error");
  });

  it("reports a request that never arrived", async () => {
    mockFetch({ throws: true });
    await useSubject().askAgainItem(ASK);

    expect(deps.setModal).not.toHaveBeenCalled();
    expect(deps.toast).toHaveBeenCalledWith("Could not ask again for Movie.mkv", "error");
  });
});
