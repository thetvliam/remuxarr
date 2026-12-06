import { useState, useEffect } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { useArmedConfirm } from "../../hooks/useArmedConfirm";
import { SectionHeader } from "./SectionHeader";
import { ActionRow } from "./ActionRow";
import { OnOffSwitch } from "../atoms/OnOffSwitch";
import { Btn } from "../atoms/Btn";
import { SettingName } from "../atoms/SettingText";
import { startRecheck } from "./startRecheck";

/* ═══════════════════════════════════════════════════════════════════════════
 * MAINTENANCE SECTION
 * The five cards of the Maintenance & Logs category, above LogViewer and
 * BuildInfoSection. This category has no schema-driven fields of its own, so
 * there is no SaveBar here — DangerZone is not below this, it is in the
 * separate Backup & Danger Zone category:
 *
 * 1. Scheduled Scans — enable/disable, configure HH:MM times, toggle
 *    whether automatic cleanup runs at the end of each scan.
 *
 * 2. Manual Cleanup — run the deleted-file cleanup on demand, shows
 *    how many DB entries were removed.
 *
 * 3. Re-check Scanned Files — decides every file already scanned again
 *    against the current settings, from its stored tracks; only new or
 *    changed files are probed. SettingsPage offers the same after a save.
 *
 * 4. Force Full Rescan — clears the fingerprint cache so the next scan
 *    re-probes every file rather than skipping unchanged ones.
 *
 * 5. Orphaned Files — find and remove DB rows whose file is gone. Once a
 *    check has shown something, the list or the line saying there is
 *    nothing, its button hides it again, as Show Excluded Files does; it
 *    used to check again on every press, with no way to put the list away.
 *

 * Each toggle/tag saves immediately via PUT /api/settings/{key} so there's
 * no separate Save button needed. There is no PATCH route on that endpoint,
 * only GET and PUT.
 ═══════════════════════════════════════════════════════════════════════════ */

/* ── Small reusable toggle row ──────────────────────────────────────────── */
/* The page's one on/off control, as every setting uses. This was an amber
 * sliding knob of its own, the only one on the page. */
const ToggleRow = ({ label, description, checked, onChange }) => (
  <ActionRow
  divider
  title={label}
  description={description}
  action={<OnOffSwitch on={checked} onChange={onChange} label={label} />}
  />
);

/* ── Tag input for HH:MM times ──────────────────────────────────────────── */
const TimeTagInput = ({ value = [], onChange }) => {
  const { palette, type, space, radius } = useTheme();
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");

  const isValidTime = (s) => /^([01]\d|2[0-3]):[0-5]\d$/.test(s.trim());

  const add = () => {
    const t = draft.trim();
    if (!t) return;
    if (!isValidTime(t)) {
      setError("Use HH:MM 24-hour format, e.g. 02:00 or 14:30");
      return;
    }
    if (value.includes(t)) {
      setError("That time is already in the list");
      return;
    }
    // Explicit comparator: the intent is chronological order, and a bare
    // .sort() only happens to produce it because isValidTime above enforces
    // zero-padded 24-hour HH:MM, where lexicographic and chronological
    // coincide. That is an invisible coupling between two functions — relax
    // the regex to allow "9:00", or move to 12-hour times, and the schedule
    // list silently misorders with nothing pointing back here.
    onChange([...value, t].sort((a, b) => a.localeCompare(b)));
    setDraft("");
    setError("");
  };

  const remove = (t) => onChange(value.filter(x => x !== t));

  const handleKeyDown = (e) => {
    if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); }
    if (e.key === "Escape") { setDraft(""); setError(""); }
  };

  return (
    <div style={{ minWidth: 200, maxWidth: 300 }}>
    {/* Existing tags */}
    {value.length > 0 && (
      <div style={{ display: "flex", flexWrap: "wrap", gap: space.xs, marginBottom: space.sm }}>
      {value.map(t => (
        <span
        key={t}
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: space.xs,
          padding: `${space.hair}px ${space.sm}px`,
          background: alpha(palette.amber, ALPHA.low),
                       border: `1px solid ${alpha(palette.amber, ALPHA.heavy)}`,
                       borderRadius: radius.sm,
                       color: palette.amber,
                       fontSize: type.size.md,
                       fontFamily: type.family,
        }}
        >
        {t}
        <button aria-label="Remove"
        onClick={() => remove(t)}
        style={{
          background: "none", border: "none",
          color: palette.amber, cursor: "pointer",
          fontSize: type.size.xl, lineHeight: type.leading.none, padding: 0,
          fontFamily: type.family,
        }}
        >×</button>
        </span>
      ))}
      </div>
    )}

    {/* Input row */}
    <div style={{ display: "flex", gap: space.xs }}>
    <input
    value={draft}
    onChange={e => { setDraft(e.target.value); setError(""); }}
    onKeyDown={handleKeyDown}
    placeholder="14:30"
    maxLength={5}
    style={{
      width: 70,
      padding: `${space.xxs}px ${space.sm}px`,
      background: palette.bg,
      border: `1px solid ${error ? palette.red : palette.border}`,
      borderRadius: radius.sm,
      color: palette.text,
      fontSize: type.size.base,
      fontFamily: type.family,
    }}
    />
    <button
    onClick={add}
    style={{
      padding: `${space.xxs}px ${space.md}px`,
      background: "transparent",
      border: `1px solid ${palette.border}`,
      borderRadius: radius.sm,
      color: palette.dim,
      fontSize: type.size.sm,
      fontFamily: type.family,
      letterSpacing: type.tracking.normal,
      cursor: "pointer",
    }}
    >ADD</button>
    </div>
    {error && (
      <div style={{ color: palette.red, fontSize: type.size.sm, marginTop: space.xs }}>{error}</div>
    )}
    </div>
  );
};

/* ── Main component ─────────────────────────────────────────────────────── */
export const MaintenanceSection = ({ api, toast, reloadKey = 0, onRecordsRemoved, first = false }) => {
  const { palette, type, space, radius, surface } = useTheme();
  const [settings, setSettings]         = useState({
    scheduled_scan_enabled: false,
    scheduled_scan_times:   [],
    auto_cleanup_on_scan:   true,
    restore_renamed_subtitles: false,
  });
  const [cleanupRunning, setCleanupRunning] = useState(false);
  const [cleanupResult,  setCleanupResult]  = useState(null); // null | number

  // Orphaned files — fetched on demand, not on mount, since this is a
  // rare-use maintenance check, not something that needs to stay live.
  const [orphanedChecked,  setOrphanedChecked]  = useState(false);
  const [orphanedLoading,  setOrphanedLoading]  = useState(false);
  const [orphanedItems,    setOrphanedItems]    = useState([]);
  const [orphanedSelected, setOrphanedSelected] = useState(new Set());
  const [orphanedRemoving, setOrphanedRemoving] = useState(false);
  // Removal, the re-check and Force Full Rescan each take two clicks,
  // disarming themselves after CONFIRM_MS: see useArmedConfirm. The
  // re-check can queue a job for every file a settings change affects.
  const { armed: orphanedRemoveArmed, arm: armOrphanedRemove, disarm: disarmOrphanedRemove } = useArmedConfirm();
  const { armed: forceScanArmed, arm: armForceScan, disarm: disarmForceScan } = useArmedConfirm();
  const { armed: recheckArmed, arm: armRecheck, disarm: disarmRecheck } = useArmedConfirm();

  // Load current values on mount
  useEffect(() => {
    /* Status-checked, so an error response fails the Promise.all and the
     * catch below leaves the toggles as they are. Without it the error body
     * was read as data, and each fallback then produced its own default:
     * scans off, no scan times, auto-cleanup on. On first mount that is
     * invisible because those are also the initial state — it bites on the
     * reload, where the panel silently replaced loaded values with defaults
     * while the server had something else. The network-failure path already
     * behaved this way; only this one was unchecked.
     *
     * The fallbacks are deliberately not all the same shape. Each matches
     * its own key's default in database/session.py — False for
     * scheduled_scan_enabled and restore_renamed_subtitles, [] for
     * scheduled_scan_times, True for auto_cleanup_on_scan — so a value the
     * server omits reads the way the server would treat it. Normalising
     * them to one form would put a wrong default on some of them. */
    const readSetting = async (key) => {
      const r = await fetch(`${api}/api/settings/${key}`);
      if (!r.ok) throw new Error(`HTTP ${r.status} from ${key}`);
      return r.json();
    };
    Promise.all([
      readSetting("scheduled_scan_enabled"),
      readSetting("scheduled_scan_times"),
      readSetting("auto_cleanup_on_scan"),
      readSetting("restore_renamed_subtitles"),
    ])
    .then(([enabled, times, cleanup, restore]) => {
      setSettings({
        scheduled_scan_enabled: !!enabled.value,
        scheduled_scan_times:   Array.isArray(times.value) ? times.value : [],
                  auto_cleanup_on_scan:   cleanup.value !== false,
        restore_renamed_subtitles: restore.value === true,
      });
    })
    .catch(() => {
      // Keep whatever the toggles already show; a later reload retries.
    });
    // reloadKey: bumped by SettingsPage after a settings import, which changes
    // these keys server-side without this component knowing. Without it
    // the toggles kept rendering pre-import values indefinitely.
  }, [api, reloadKey]);

  /* Applied optimistically so the toggle responds instantly, and rolled
   * back if the write fails. Previously the toast reported the failure but
   * the switch stayed in its new position, so "Scheduled Scans: on" could
   * be displayed indefinitely while the server had it off — and the toast
   * is gone after five seconds, leaving no trace that the two disagree
   * until the next mount refetches. Reverting is what makes the toggle
   * mean what it shows. */
  const saveSetting = async (key, value) => {
    const previous = settings[key];
    setSettings((prev) => ({ ...prev, [key]: value }));
    const revert = () => setSettings((prev) => ({ ...prev, [key]: previous }));
    try {
      const r = await fetch(`${api}/api/settings/${key}`, {
        method:  "PUT",
        headers: { "Content-Type": "application/json" },
        body:    JSON.stringify({ value }),
      });
      if (!r.ok) {
        revert();
        toast?.("Failed to save setting", "error");
      }
    } catch (err) {
      console.error("Save maintenance setting failed", err);
      revert();
      toast?.("Failed to save setting", "error");
    }
  };

  const runCleanup = async () => {
    setCleanupRunning(true);
    setCleanupResult(null);
    try {
      const r = await fetch(`${api}/api/scan/cleanup`, { method: "POST" });
      if (r.ok) {
        const data = await r.json();
        setCleanupResult(data.removed);
        // No success toast here. The backend broadcasts "cleanup_completed"
        // over the WebSocket and useAppData raises the toast from that, so
        // toasting the HTTP response too produced two near-identical messages
        // for every click ("removed N stale entries" here vs "N stale entries
        // removed" there — and character-for-character identical when the
        // count was zero).
        //
        // The WebSocket is the right one to keep: it also refreshes the
        // history and review panels, and it fires for a cleanup triggered
        // anywhere, not just from this button. The inline cleanupResult below
        // still gives immediate local feedback.
        //
        // For the same reason this does NOT call onRecordsRemoved the way the
        // orphaned removal below does. The broadcast already refreshes what
        // cleanup invalidates; calling both would refetch everything twice
        // per click. Orphaned removal has no broadcast at all, which is the
        // whole difference between the two.
        //
        // The failure paths keep their toasts — a request that never reached
        // the backend produces no broadcast, so nothing else would report it.
      } else {
        toast?.("Cleanup failed", "error");
      }
    } catch (err) {
      console.error("Cleanup failed", err);
      toast?.("Cleanup failed", "error");
    } finally {
      setCleanupRunning(false);
    }
  };

  const runRecheck = async () => {
    if (!recheckArmed) {
      armRecheck();
      return;
    }
    disarmRecheck();
    await startRecheck(api, toast);
  };

  const runForceFullScan = async () => {
    if (!forceScanArmed) {
      armForceScan();
      return;
    }
    disarmForceScan();
    try {
      const r = await fetch(`${api}/api/scan/trigger`, {
        method:  "POST",
        headers: { "Content-Type": "application/json" },
        body:    JSON.stringify({ force_probe: true }),
      });
      if (r.ok) {
        toast?.("Force full rescan started — progress shown in the header", "notice");
      } else if (r.status === 409) {
        toast?.("A scan is already in progress", "error");
      } else {
        toast?.("Failed to start rescan", "error");
      }
    } catch (err) {
      console.error("Rescan request failed", err);
      toast?.("Failed to start rescan", "error");
    }
  };

  const checkOrphaned = async () => {
    setOrphanedLoading(true);
    setOrphanedChecked(false);
    setOrphanedSelected(new Set());
    try {
      const r = await fetch(`${api}/api/scan/orphaned`);
      const data = await r.json().catch(() => null);
      if (r.ok) {
        setOrphanedItems(data?.items || []);
        setOrphanedChecked(true);
      } else {
        // The server refuses this with no scan paths configured, because
        // every row would be reported as orphaned. Its reason names the
        // action that does mean "remove everything", so surface it rather
        // than replacing it with a generic failure.
        toast?.(data?.detail || "Failed to check for orphaned files", "error");
      }
    } catch (err) {
      console.error("Orphaned-file check failed", err);
      toast?.("Failed to check for orphaned files", "error");
    } finally {
      setOrphanedLoading(false);
    }
  };

  // Hiding also cancels a removal waiting for its second click. The armed
  // window belongs to the section, not to the list, so it outlives the
  // list: hide, check again and tick a row, and one click within the window
  // would remove it. Checking is reachable only through hiding now (the
  // button is HIDE while anything is shown), so disarming here covers it.
  const hideOrphaned = () => {
    disarmOrphanedRemove();
    setOrphanedChecked(false);
  };

  const toggleOrphaned = (id) => {
    setOrphanedSelected(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const allOrphanedSelected = orphanedItems.length > 0 &&
  orphanedItems.every(i => orphanedSelected.has(i.id));
  const toggleAllOrphaned = () => {
    setOrphanedSelected(allOrphanedSelected ? new Set() : new Set(orphanedItems.map(i => i.id)));
  };

  const removeSelectedOrphaned = async () => {
    if (orphanedSelected.size === 0) return;
    if (!orphanedRemoveArmed) {
      armOrphanedRemove();
      return;
    }
    disarmOrphanedRemove();
    setOrphanedRemoving(true);
    try {
      const r = await fetch(`${api}/api/scan/orphaned/remove`, {
        method:  "POST",
        headers: { "Content-Type": "application/json" },
        body:    JSON.stringify({ file_ids: Array.from(orphanedSelected) }),
      });
      if (r.ok) {
        const data = await r.json();
        toast?.(
          `Removed ${data.removed} orphaned ${data.removed === 1 ? "entry" : "entries"}`,
          "info",
        );
        // Re-check rather than assume — reflects the real current state
        await checkOrphaned();
        // Everything else that referenced those rows is now stale, and this
        // is the only thing that will say so: unlike Manual Cleanup above,
        // POST /api/scan/orphaned/remove broadcasts nothing, and this section
        // lives in Settings with the dashboard panels unmounted, so their
        // state survives in useAppData untouched.
        //
        // Removal runs the same _delete_media_file_and_related as cleanup, so
        // the reach is the same: queue items and their planned actions (queue
        // and every history tab), forge jobs, the Plex backlog, and both
        // language-flag tables (review). Revert points are detached rather
        // than deleted, which still moves them from the recycle bin's
        // attached list to its detached one. That is the whole set
        // refreshAllPanels covers, which is why this hands back to it rather
        // than invalidating history alone.
        onRecordsRemoved?.();
      } else {
        // Same refusal as the check above: the server declines this with no
        // scan paths configured, and its reason is more use than ours.
        const body = await r.json().catch(() => null);
        toast?.(body?.detail || "Failed to remove orphaned files", "error");
      }
    } catch (err) {
      console.error("Remove orphaned files failed", err);
      toast?.("Failed to remove orphaned files", "error");
    } finally {
      setOrphanedRemoving(false);
    }
  };

  return (
    <div>
    <SectionHeader label="Maintenance" first={first} />

    {/* ── Card 1: Scheduled Scans ─────────────────────────────────────── */}
    {/* The top margin is the gap under the heading's rule, the same as a
      * schema group's first row has. */}
    <div style={{
      marginTop: space.lg,
      padding: space.xl,
      border: `1px solid ${palette.border}`,
      borderRadius: radius.sm,
      marginBottom: space.xl,
    }}>
    <div style={{ color: palette.text, fontSize: type.size.base, fontWeight: type.weight.semibold, marginBottom: space.xl }}>
    Scheduled Scans
    </div>

    <ToggleRow
    label="Enable Scheduled Scans"
    description="Automatically run a library scan at the times configured below. Uses server local time — set the TZ environment variable on the container to match your timezone."
    checked={settings.scheduled_scan_enabled}
    onChange={v => saveSetting("scheduled_scan_enabled", v)}
    />

    {/* Scan times — always visible so times can be configured before enabling */}
    <div style={{
      padding: `${space.xl}px 0`,
      borderBottom: `1px solid ${palette.border}`,
    }}>
    <div style={{ color: palette.text, fontSize: type.size.base, fontWeight: type.weight.semibold, marginBottom: space.xxs }}>
    Scan Times
    </div>
    <div style={{ color: palette.muted, fontSize: type.size.md, lineHeight: type.leading.relaxed, marginBottom: space.md }}>
    Times to run the scheduled scan each day, in 24-hour HH:MM format.
    Add as many as needed — e.g. 02:00 for 2 AM, 14:30 for 2:30 PM.
    </div>
    <TimeTagInput
    value={settings.scheduled_scan_times}
    onChange={v => saveSetting("scheduled_scan_times", v)}
    />
    </div>

    <ToggleRow
    label="Restore Renamed Subtitle Files"
    description="When a conversion or a revert changes a file's name, Remuxarr renames its subtitle files (Movie.en.srt to Movie.eng.srt) so Sonarr and Radarr do not send them to their Recycle Bin. With this on, each scheduled scan puts the original names back once Sonarr or Radarr has rescanned the file. Needs Sonarr or Radarr connected under Integrations; files neither manages keep the new names."
    checked={settings.restore_renamed_subtitles}
    onChange={v => saveSetting("restore_renamed_subtitles", v)}
    />

    <ToggleRow
    label="Auto-cleanup on Scan"
    description="At the end of every scan, automatically remove database entries for files that no longer exist on disk. Files whose jobs are currently processing are skipped. Files in a folder that is now empty are kept, because an unmounted share looks the same. You can also trigger this manually below."
    checked={settings.auto_cleanup_on_scan}
    onChange={v => saveSetting("auto_cleanup_on_scan", v)}
    />
    </div>

    {/* ── Card 2: Manual Cleanup ──────────────────────────────────────── */}
    <div style={{
      padding: space.xl,
      border: `1px solid ${palette.border}`,
      borderRadius: radius.sm,
    }}>
    <div style={{ color: palette.text, fontSize: type.size.base, fontWeight: type.weight.semibold, marginBottom: space.xl }}>
    Manual Cleanup
    </div>

    {/* Each card's description and button share an ActionRow, flush
      * because the card's padding spaces it; the card's title stays above. */}
    <ActionRow
    flush
    description={<>
      Scan the database for files that no longer exist on disk and remove
      their entries — including tracks, queue items, history, and forge
      records. Scoped to configured scan paths only. Files in a folder that
      is now empty are kept, because an unmounted share looks the same.
    </>}
    action={
      <Btn
      size="md"
      label={cleanupRunning ? "RUNNING…" : "RUN CLEANUP NOW"}
      color={cleanupRunning ? palette.muted : palette.blue}
      onClick={runCleanup}
      disabled={cleanupRunning}
      />
    }
    >
    {cleanupResult !== null && (
      <div style={{ color: palette.blue, fontSize: type.size.md, marginTop: space.sm }}>
      {cleanupResult === 0
        ? "No stale entries found."
        : `Removed ${cleanupResult} stale ${cleanupResult === 1 ? "entry" : "entries"}.`}
        </div>
    )}
    </ActionRow>
    </div>

    {/* ── Card 3: Re-check Scanned Files ───────────────────────────────── */}
    <div style={{
      padding: space.xl,
      border: `1px solid ${palette.border}`,
      borderRadius: radius.sm,
      marginTop: space.xl,
    }}>
    <div style={{ color: palette.text, fontSize: type.size.base, fontWeight: type.weight.semibold, marginBottom: space.xl }}>
    Re-check Scanned Files
    </div>

    <ActionRow
    flush
    description={<>
      Applies the current settings to every file already scanned. Each is
      decided again from the tracks stored for it, so only new or changed
      files are probed with ffprobe, where a Force Full Rescan probes every
      file. Files that now need processing are queued as a
      scan would queue them, so <SettingName>Dry Run Mode</SettingName> and{" "}
      <SettingName>Auto-Start Processing</SettingName> apply. Use it after
      changing audio, subtitle, language or container settings.
    </>}
    action={
      <Btn
      size="md"
      label={recheckArmed ? "CLICK AGAIN TO CONFIRM" : "RE-CHECK SCANNED FILES"}
      color={palette.amber}
      bg={recheckArmed ? alpha(palette.amber, ALPHA.medium) : undefined}
      onClick={runRecheck}
      />
    }
    />
    </div>

    {/* ── Card 4: Force Full Rescan ────────────────────────────────────── */}
    <div style={{
      padding: space.xl,
      border: `1px solid ${palette.border}`,
      borderRadius: radius.sm,
      marginTop: space.xl,
    }}>
    <div style={{ color: palette.text, fontSize: type.size.base, fontWeight: type.weight.semibold, marginBottom: space.xl }}>
    Force Full Rescan
    </div>

    <ActionRow
    flush
    description={<>
      Re-probes every file with ffprobe regardless of whether its size or
      modification time has changed. Database records are updated if the
      probe results differ from what is stored. Each file is then
      re-evaluated against the current settings. To apply changed settings,
      Re-check Scanned Files above does the same without re-probing
      unchanged files; this also catches a file that was changed without
      its size or modification time changing.
      Files that need processing will be queued normally. Slower than a
      routine scan; not recommended for everyday use.
    </>}
    action={
      <Btn
      size="md"
      label={forceScanArmed ? "CLICK AGAIN TO CONFIRM" : "FORCE FULL RESCAN"}
      color={palette.amber}
      bg={forceScanArmed ? alpha(palette.amber, ALPHA.medium) : undefined}
      onClick={runForceFullScan}
      />
    }
    />
    </div>

    {/* ── Card 5: Orphaned Files ──────────────────────────────────────── */}
    <div style={{
      padding: space.xl,
      border: `1px solid ${palette.border}`,
      borderRadius: radius.sm,
      marginTop: space.xl,
    }}>
    <div style={{ color: palette.text, fontSize: type.size.base, fontWeight: type.weight.semibold, marginBottom: space.xl }}>
    Orphaned Files
    </div>

    <ActionRow
    flush
    description={<>
      Manual Cleanup above only ever checks files inside your currently
      configured <SettingName>Media Library Paths</SettingName>, by design — it never touches
      anything outside them. If a path is ever removed from that list
      after files under it were scanned, those database entries become
      permanently invisible to Manual Cleanup, even if the files are
      long gone. This checks for exactly that — entries sitting outside
      every currently configured path — so they're visible instead of
      silently accumulating. Only removes the database entry; never
      touches anything on disk.
    </>}
    action={
      <Btn
      size="md"
      label={orphanedLoading
        ? "CHECKING…"
        : orphanedChecked ? "HIDE ORPHANED FILES" : "CHECK FOR ORPHANED FILES"}
      color={orphanedLoading ? palette.muted : palette.blue}
      onClick={orphanedChecked ? hideOrphaned : checkOrphaned}
      // A removal ends by checking again, which would bring back a list
      // hidden while it ran.
      disabled={orphanedLoading || orphanedRemoving}
      />
    }
    />
    {orphanedChecked && orphanedItems.length === 0 && (
      <div style={{ color: palette.blue, fontSize: type.size.md, marginTop: 14 }}>
      No orphaned entries found ✓
      </div>
    )}

    {orphanedChecked && orphanedItems.length > 0 && (
      <div style={{ marginTop: 14 }}>
      <div style={{
        display: "flex",
        alignItems: "center",
        gap: space.md,
        padding: `${space.xs}px ${space.lg}px`,
        background: palette.card,
        borderTop: `1px solid ${palette.border}`,
        borderRight: `1px solid ${palette.border}`,
        borderBottom: "none",
        borderLeft: `1px solid ${palette.border}`,
        borderRadius: `${radius.sm}px ${radius.sm}px 0 0`,
      }}>
      <input type="checkbox" checked={allOrphanedSelected} onChange={toggleAllOrphaned} />
      <span style={{ color: palette.dim, fontSize: type.size.xs, letterSpacing: type.tracking.normal }}>
      SELECT ALL ({orphanedItems.length})
      </span>
      </div>

      <div style={{ maxHeight: 280, overflowY: "auto", border: `1px solid ${palette.border}`, borderRadius: radius.sm }}>
      {orphanedItems.map(item => (
        <div
        key={item.id}
        onClick={() => toggleOrphaned(item.id)}
        style={{
          display: "flex",
          alignItems: "center",
          gap: space.md,
          padding: `${space.sm}px ${space.lg}px`,
          borderBottom: `1px solid ${palette.border}`,
          cursor: "pointer",
          background: orphanedSelected.has(item.id) ? surface.rowSelectedBg : "transparent",
        }}
        >
        <input
        type="checkbox"
        checked={orphanedSelected.has(item.id)}
        onChange={() => toggleOrphaned(item.id)}
        onClick={e => e.stopPropagation()}
        />
        <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{
          color: palette.text, fontSize: type.size.md,
          overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
        }}>
        {item.filename}
        </div>
        <div style={{
          color: palette.muted, fontSize: type.size.sm,
          overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
        }}>
        {item.path}
        </div>
        </div>
        <span style={{
          flexShrink: 0,
          padding: `${space.hair}px ${space.xs}px`,
          background: item.on_disk ? (alpha(palette.blue, ALPHA.low)) : (alpha(palette.dim, ALPHA.low)),
                                  border: `1px solid ${alpha(item.on_disk ? palette.blue : palette.dim, ALPHA.strong)}`,
                                  borderRadius: radius.sm,
                                  color: item.on_disk ? palette.blue : palette.dim,
                                  fontSize: type.size.xs,
                                  letterSpacing: type.tracking.normal,
        }}>
        {item.on_disk ? "STILL ON DISK" : "FILE GONE"}
        </span>
        </div>
      ))}
      </div>

      <div style={{ marginTop: space.md }}>
      <Btn
      size="md"
      label={orphanedRemoving
        ? "REMOVING…"
        : orphanedRemoveArmed
        ? "CLICK AGAIN TO CONFIRM"
        : `REMOVE SELECTED (${orphanedSelected.size})`}
      color={orphanedSelected.size === 0 ? palette.muted : palette.red}
      bg={orphanedRemoveArmed ? alpha(palette.red, ALPHA.medium) : undefined}
      onClick={removeSelectedOrphaned}
      disabled={orphanedRemoving || orphanedSelected.size === 0}
      />
        </div>
        </div>
    )}
    </div>
    </div>
  );
};
