import { Fragment, useState, useEffect, useCallback, useRef } from "react";
import { useTheme, alpha, ALPHA, LAYER } from "../../theme";
import { fmtCount } from "../../utils";
import { SettingInput } from "./SettingInput";
import { SectionHeader } from "./SectionHeader";
import { DangerZone } from "./DangerZone";
import { AppearanceSection } from "./AppearanceSection";
import { BackupRestoreSection } from "./BackupRestoreSection";
import { FullBackupSection } from "./FullBackupSection";
import { MaintenanceSection } from "./MaintenanceSection";
import { ExcludedFilesSection } from "./ExcludedFilesSection";
import { RecycleBinSection } from "./RecycleBinSection";
import { AddWebhook } from "./AddWebhook";
import { BuildInfoSection } from "./BuildInfoSection";
import { LogViewer } from "./LogViewer";
import { SettingText } from "../atoms/SettingText";
import { startRecheck } from "./startRecheck";
import { useArmedConfirm } from "../../hooks/useArmedConfirm";
import { useUnsavedChanges } from "../../hooks/useUnsavedChanges";

const SAVE_LABEL = { idle: "SAVE CHANGES", saving: "SAVING…", saved: "✓ SAVED", error: "✗ ERROR" };

/* Category → which schema groups (or custom sections) live under it. The
 * config categories list schema `group` names; the two action categories
 * render their own components and have no saveable fields. */
const CATEGORIES = [
  { id: "processing",    label: "Library & Processing", groups: ["Library", "Metadata", "Audio", "Subtitles"] },
{ id: "worker",        label: "Worker",               groups: ["Worker"] },
{ id: "recyclebin",    label: "Recycle Bin",          groups: ["Recycle Bin"], after: "recyclebin" },
{ id: "integrations",  label: "Integrations",         groups: ["Sonarr", "Radarr", "Plex", "Plex Analyze Backlog"] },
{ id: "notifications", label: "Notifications",        groups: ["Email"] },
{ id: "maintenance",   label: "Maintenance & Logs",   custom: "maintenance" },
{ id: "backup",        label: "Backup & Danger Zone", custom: "backup" },
{ id: "appearance",    label: "Appearance",           custom: "appearance" },
];
const CATEGORY_IDS = new Set(CATEGORIES.map(c => c.id));
const STORAGE_KEY = "remuxarr.settingsCategory";

/* ── Sections with a switch ────────────────────────────────────────────────
 * While the switch is off the rest of its section has no effect, so only the
 * switch is shown, with `what` it is for: nothing else on the page says so
 * then, and that Sonarr needs a webhook is what people had not found out
 * (issue #84). Plex Analyze Backlog does nothing without Plex, so it goes
 * with Plex's switch.
 *
 * `paths` are the exception. Webhooks are accepted whatever the switch says,
 * and these two translate the path of every import (routes/webhooks.py), so
 * they stay in view while either is filled in. With them gone, a wrong one
 * would misplace every import and nothing on the page would show why.
 *
 * It goes by the switch on the page, not the saved one, so that what an
 * integration needs can be filled in and saved together with its switch.
 * Scan Times stay in view while Scheduled Scans is off because that switch
 * saves itself, at once (MaintenanceSection).
 *
 * tests/test_settings_schema.py checks these names against the schema. */
const SWITCHES = {
  "Sonarr": {
    key: "sonarr_enabled", paths: ["sonarr_path_prefix_remote", "sonarr_path_prefix_local"],
    what: "Lets Remuxarr tell Sonarr about the files it changes, and add the webhook that sends Sonarr's imports here.",
  },
  "Radarr": {
    key: "radarr_enabled", paths: ["radarr_path_prefix_remote", "radarr_path_prefix_local"],
    what: "Lets Remuxarr tell Radarr about the files it changes, and add the webhook that sends Radarr's imports here.",
  },
  "Plex": {
    key: "plex_enabled", paths: [],
    what: "Lets Remuxarr have Plex refresh a folder when a file in it has changed.",
  },
  "Plex Analyze Backlog": { key: "plex_enabled", paths: [] },
  "Email": {
    key: "email_enabled", paths: [],
    what: "Lets Remuxarr email you when a job fails.",
  },
};

/* ── Test connection button ─────────────────────────────────────────────── */
const TestConnectionButton = ({ api, service }) => {
  const { palette, type, space, radius } = useTheme();
  const [state,  setState]  = useState("idle");   // idle | loading | ok | err
  const [result, setResult] = useState("");

  // Clear the result after 8s, in an effect with cleanup rather than a bare
  // setTimeout in the handler. Two tests in quick succession previously left
  // two timers running, so the first could wipe the second's result early —
  // and either could fire after unmount, setting state on a dead component.
  useEffect(() => {
    if (state !== "ok" && state !== "err") return;
    const t = setTimeout(() => { setState("idle"); setResult(""); }, 8000);
    return () => clearTimeout(t);
  }, [state]);

  const run = async () => {
    setState("loading");
    setResult("");
    try {
      const r = await fetch(`${api}/api/settings/test-${service}`);
      const d = await r.json();
      if (d.success) {
        setState("ok");
        setResult(d.message || `${d.app || service} v${d.version}`);
      } else {
        setState("err");
        setResult(d.error || "Unknown error");
      }
    } catch (err) {
      console.error("Connection test request failed", err);
      setState("err");
      setResult("Request failed");
    }
  };

  const color = { idle: palette.dim, loading: palette.muted, ok: palette.green, err: palette.red }[state];
  const label = {
    idle:    "TEST CONNECTION",
    loading: "TESTING…",
    ok:      `✓ ${result}`,
    err:     `✗ ${result}`,
  }[state];

  return (
    <div style={{ display: "flex", justifyContent: "flex-end", padding: `${space.lg}px 0 ${space.xxs}px` }}>
    <button
    onClick={run}
    disabled={state === "loading"}
    style={{
      padding: `${space.xs}px ${space.xl}px`,
      background: state === "idle" ? "transparent" : `${alpha(color, ALPHA.low)}`,
          border: `1px solid ${color}`,
          borderRadius: radius.sm,
          color,
          fontSize: type.size.sm,
          fontFamily: type.family,
          fontWeight: type.weight.bold,
          letterSpacing: type.tracking.normal,
          cursor: state === "loading" ? "not-allowed" : "pointer",
          transition: "all 0.15s",
          maxWidth: 320,
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
    }}
    >
    {label}
    </button>
    </div>
  );
};

/* ── Plex Analyze backlog status ────────────────────────────────────────── */
const PlexBacklogStatus = ({ api }) => {
  const { palette, type, space, radius } = useTheme();
  const [count, setCount] = useState(null);

  useEffect(() => {
    /* Same shape as the LogViewer poll and guarded the same way: `seq`
     * discards a response the interval has already superseded, and the status
     * check keeps an error body out of the count. No unmount flag, for the
     * reason recorded on that one.
     *
     * The status check matters most here. `d.count ?? 0` turned an error into
     * a count of zero, so "5 files queued" became "0 files queued" on a
     * single 500 — which reads as the backlog having drained rather than as a
     * failed read. Before the first successful poll it invented a zero where
     * the null below deliberately renders nothing at all. */
    let latest = 0;
    const poll = async () => {
      const seq = ++latest;
      try {
        const r = await fetch(`${api}/api/plex/backlog`);
        if (!r.ok) return;
        const d = await r.json();
        if (seq !== latest) return;
        setCount(d.count ?? 0);
      } catch {
        // Keep what is shown; the next tick tries again.
      }
    };
    poll();
    const id = setInterval(poll, 10000);
    return () => clearInterval(id);
  }, [api]);

  if (count === null) return null;

  return (
    <div style={{
      display: "flex", alignItems: "center", gap: space.sm,
      padding: `${space.md}px 0 ${space.xxs}px`, color: palette.muted, fontSize: type.size.md,
    }}>
    <span style={{
      padding: `${space.hair}px ${space.sm}px`,
      background: count > 0 ? alpha(palette.amber, ALPHA.low) : "transparent",
          border: `1px solid ${count > 0 ? alpha(palette.amber, ALPHA.heavy) : palette.border}`,
          borderRadius: radius.sm,
          color: count > 0 ? palette.amber : palette.dim,
          fontSize: type.size.sm, fontWeight: type.weight.bold,
    }}
    title={count >= 1000 ? count.toLocaleString() + " items" : undefined}
    >
    {fmtCount(count)}
    </span>
    <span>
    {count === 0
      ? "files queued for Plex re-analysis"
      : `${count === 1 ? "file" : "files"} queued for Plex re-analysis — drains during the configured window`
    }
    </span>
    </div>
  );
};

/* ── Email circuit-breaker status banner ──────────────────────────────────── */
const EmailBreakerStatus = ({ api }) => {
  const { palette, type, space, radius } = useTheme();
  const [state, setState] = useState(null);

  useEffect(() => {
    /* Guarded like the two pollers above. The failure here is the inverse of
     * the Plex one: setState took the body unfiltered, and an error body has
     * no `tripped`, so a failed read DISMISSED the warning banner rather than
     * inventing one. The breaker was still tripped and the page stopped
     * saying so. */
    let latest = 0;
    const poll = async () => {
      const seq = ++latest;
      try {
        const r = await fetch(`${api}/api/notifications/state`);
        if (!r.ok) return;
        const d = await r.json();
        if (seq !== latest) return;
        setState(d);
      } catch {
        // Keep the banner as it is; the next tick tries again.
      }
    };
    poll();
    const id = setInterval(poll, 10000);
    return () => clearInterval(id);
  }, [api]);

  if (!state?.tripped) return null;

  return (
    <div style={{
      display: "flex", alignItems: "flex-start", gap: space.sm,
      padding: `${space.md}px ${space.lg}px`, marginTop: space.sm,
      background: alpha(palette.red, ALPHA.trace), border: `1px solid ${alpha(palette.red, ALPHA.heavy)}`,
          borderRadius: radius.sm,
          color: palette.red, fontSize: type.size.md, lineHeight: type.leading.normal,
    }}>
    <span style={{ flexShrink: 0 }}>⚠</span>
    <span>
    Failure notifications are paused after {state.consecutive_failures} consecutive
    job failures. No further emails will be sent until a job completes successfully —
    check the History panel's Failed tab to diagnose the issue.
    </span>
    </div>
  );
};

/* ── Settings field row ─────────────────────────────────────────────────────
 * The description is collapsed by default and revealed by clicking the
 * setting's name — hovering the name surfaces a "?" to advertise that it's
 * clickable. Descriptions vary from a few words to several lines, and
 * showing them all at once was most of the page's height. The "?" slot is
 * always laid out (just transparent until hover) so nothing shifts as the
 * pointer moves down the list, and it stays visible on mobile, where there
 * is no hover to discover it with. `note` is text for the row that is not
 * collapsed (SWITCHES). */
const FieldRow = ({ field, value, onChange, isMobile, immediate = false, note }) => {
    const { palette, type, space, radius } = useTheme();
    const [open,  setOpen]  = useState(false);
    const [hover, setHover] = useState(false);

    const hasDesc  = !!(field.description || "").trim();
    const active   = open || hover;
    const showHint = hasDesc && (active || isMobile);
    const hintColor = active ? palette.amber : palette.dim;

    return (
      <div style={{ padding: `${space.lg}px 0`, borderBottom: `1px solid ${palette.border}` }}>
      <div style={{
        display: "flex",
        flexDirection: isMobile ? "column" : "row",
        alignItems: "flex-start",
        gap: isMobile ? space.md : space.huge,
      }}>
      <div style={{ flex: 1, minWidth: 0 }}>
      <button
      type="button"
      onClick={() => hasDesc && setOpen(o => !o)}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      aria-expanded={hasDesc ? open : undefined}
      title={hasDesc ? (open ? "Hide description" : "Show description") : undefined}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: space.xs,
        padding: 0,
        background: "none",
        border: "none",
        textAlign: "left",
        color: active && hasDesc ? palette.amber : palette.text,
        fontSize: type.size.base,
        fontFamily: type.family,
        fontWeight: type.weight.semibold,
        cursor: hasDesc ? "pointer" : "default",
        transition: "color 0.12s",
      }}
      >
      {field.label}
      {hasDesc && (
        <span
        aria-hidden="true"
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          width: 13,
          height: 13,
          flexShrink: 0,
          borderRadius: radius.full,
          border: `1px solid ${showHint ? hintColor : "transparent"}`,
          color: showHint ? hintColor : "transparent",
          fontSize: type.size.xs,
          fontWeight: type.weight.bold,
          lineHeight: type.leading.none,
          transition: "color 0.12s, border-color 0.12s",
        }}
        >
        ?
        </span>
      )}
      </button>

        {note && (
          <div style={{
            color: palette.muted,
            fontSize: type.size.md,
            lineHeight: type.leading.relaxed,
            marginTop: space.xs,
          }}>
          {note}
          </div>
        )}

        {open && hasDesc && (
          <div style={{
            color: palette.muted,
            fontSize: type.size.md,
            lineHeight: type.leading.relaxed,
            marginTop: space.sm,
            paddingRight: isMobile ? 0 : 14,
          }}>
          <SettingText text={field.description} />
          </div>
        )}

        {/* Without this the row is indistinguishable from its neighbours while
          behaving differently — it commits on click and never appears in the
          SaveBar count. An unexplained inconsistency reads as a bug. */}
          {immediate && (
            <div style={{
              color: palette.dim,
              fontSize: type.size.xs,
              letterSpacing: type.tracking.snug,
              marginTop: space.xs,
            }}>
            Applies immediately — no save needed
            </div>
          )}
          </div>

          <div style={{ flexShrink: 0, paddingTop: space.hair }}>
          <SettingInput field={field} value={value} onChange={onChange} />
          </div>
          </div>
          </div>
    );
  };

  /* ── Sidebar / dropdown navigation ──────────────────────────────────────── */
  const NavSidebar = ({ active, onSelect, dirty }) => {
    const { palette, type, space, size } = useTheme();
    return (
      <nav style={{
        flexShrink: 0,
        width: 190,
        // Sticks where it rests: the desktop layout's top padding, space.huge
        // (see the end of SettingsPage). It stuck at 0, so the first 24px of
        // scrolling (30px in soft and linen) carried it up to the header
        // before it stopped, which read as the list sliding away with the page.
        position: "sticky",
        top: space.huge,
        alignSelf: "flex-start",
        display: "flex",
        flexDirection: "column",
        gap: space.hair,
        paddingRight: space.xxl,
        borderRight: `1px solid ${palette.border}`,
      }}>
      {CATEGORIES.map(c => {
        const on = c.id === active;
        return (
          <button
          key={c.id}
          onClick={() => onSelect(c.id)}
          style={{
            textAlign: "left",
            padding: `${space.md}px ${space.lg}px`,
            background: on ? alpha(palette.amber, ALPHA.soft) : "transparent",
                borderTop: "none",
                borderRight: "none",
                borderBottom: "none",
                borderLeft: `${size.accentThin}px solid ${on ? palette.amber : "transparent"}`,
                color: on ? palette.amber : palette.muted,
                fontSize: type.size.md,
                fontFamily: type.family,
                fontWeight: on ? type.weight.bold : type.weight.medium,
                letterSpacing: type.tracking.tight,
                cursor: "pointer",
                transition: "all 0.12s",
          }}
          >
          {c.label}
          </button>
        );
      })}
      {dirty && (
        <div style={{ marginTop: space.xl, paddingLeft: space.lg, color: palette.amber, fontSize: type.size.xs, letterSpacing: type.tracking.wide, fontWeight: type.weight.bold }}>
        ● UNSAVED
        </div>
      )}
      </nav>
    );
  };

  const NavDropdown = ({ active, onSelect }) => {
    const { palette, type, space, radius } = useTheme();
    return (
      <select
      value={active}
      onChange={e => onSelect(e.target.value)}
      style={{
        flex: 1,
        minWidth: 0,
        padding: `${space.md}px ${space.md}px`,
        background: palette.card,
        border: `1px solid ${palette.border}`,
        borderRadius: radius.sm,
        color: palette.text,
        fontSize: type.size.base,
        fontFamily: type.family,
        fontWeight: type.weight.semibold,
        cursor: "pointer",
      }}
      >
      {CATEGORIES.map(c => (
        <option key={c.id} value={c.id} style={{ background: palette.card, color: palette.text }}>
        {c.label}
        </option>
      ))}
      </select>
    );
  };

  /* ── Persistent save bar (status + button; caller wraps it sticky) ──────── */
  const SaveBar = ({ status, dirty, dirtyCount, onSave }) => {
    const { palette, type, space, radius } = useTheme();
    const btnColor = dirty
    ? { idle: palette.amber, saving: palette.muted, saved: palette.green, error: palette.red }[status]
    : palette.dim;
    /* `dirty` outranks the "saved" confirmation. save() captures the values it
     * is going to send before awaiting, and anything typed while the PUT is in
     * flight is left dirty afterwards — it was not part of the request. The
     * confirmation fired regardless, so for the 2.5s it lasted the bar read
     * CHANGES SAVED in green with an unsaved edit sitting on screen and the
     * Save button still enabled beside it.
     *
     * This ordering was written when the edit was in fact being discarded by
     * the post-save reload, so the contradiction it describes could not
     * actually occur — dirty was false, for the wrong reason. loadSettings now
     * preserves those edits, which is what makes this branch reachable and
     * this precedence the right one rather than a no-op. */
    const statusText = status === "saving" ? "Saving…"
    : status === "error" ? "Save failed — check the connection"
    : dirty ? `${dirtyCount} unsaved change${dirtyCount === 1 ? "" : "s"}`
    : status === "saved" ? "Changes saved"
    : "All changes saved";
    const statusColor = status === "error" ? palette.red
    : dirty ? palette.amber
    : status === "saved" ? palette.green : palette.muted;

    return (
      <div style={{
        display: "flex",
        alignItems: "center",
        gap: space.lg,
        padding: `${space.lg}px 0`,
        background: palette.bg,
        borderBottom: `1px solid ${palette.border}`,
      }}>
      <span style={{ color: statusColor, fontSize: type.size.sm, letterSpacing: type.tracking.wider, fontWeight: type.weight.bold }}>
      {dirty && status !== "saving" ? "● " : ""}{statusText.toUpperCase()}
      </span>
      <button
      onClick={onSave}
      disabled={status === "saving" || !dirty}
      style={{
        marginLeft: "auto",
        padding: `${space.xs}px ${space.xxl}px`,
        background: alpha(btnColor, ALPHA.medium),
            border: `1px solid ${btnColor}`,
            borderRadius: radius.sm,
            color: btnColor,
            fontSize: type.size.sm,
            fontFamily: type.family,
            fontWeight: type.weight.bold,
            letterSpacing: type.tracking.wide,
            cursor: (status === "saving" || !dirty) ? "default" : "pointer",
            transition: "all 0.15s",
      }}
      >
      {SAVE_LABEL[status]}
      </button>
      </div>
    );
  };

  /* ── Offer to re-check after a save ────────────────────────────────────────
   * A routine scan does not re-apply a setting the decision engine reads to a
   * file it has already seen, and the descriptions of those settings say so
   * behind their "?". After a save that changed one of them, this row says it
   * where it is seen, and starts the re-check that applies it.
   *
   * A row of its own under the save bar rather than a button in it: measured
   * in Chromium at 390px, the save bar with this button added needed 451 to
   * 529px against 345 to 355px available, in every theme. Two clicks, as the
   * Maintenance card's, since one re-check can queue a job for every file the
   * change affects. A start that fails leaves the row up, with the reason in
   * a toast, so it can be tried again. */
  const RecheckOffer = ({ api, toast, onClose }) => {
    const { palette, type, space, radius } = useTheme();
    const { armed, arm, disarm } = useArmedConfirm();

    const run = async () => {
      if (!armed) { arm(); return; }
      disarm();
      if (await startRecheck(api, toast)) onClose();
    };

    const button = (label, color, onClick, extra = {}) => (
      <button
      onClick={onClick}
      style={{
        padding: `${space.xs}px ${space.lg}px`,
        background: extra.bg ?? "transparent",
        border: `1px solid ${color}`,
        borderRadius: radius.sm,
        color,
        fontSize: type.size.sm,
        fontFamily: type.family,
        fontWeight: type.weight.bold,
        letterSpacing: type.tracking.wide,
        cursor: "pointer",
        whiteSpace: "nowrap",
      }}
      {...(extra.aria ? { "aria-label": extra.aria } : {})}
      >
      {label}
      </button>
    );

    return (
      <div role="status" style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        gap: space.md,
        padding: `${space.md}px 0`,
        borderBottom: `1px solid ${palette.border}`,
        background: palette.bg,
      }}>
      <span style={{ flex: "1 1 220px", color: palette.text, fontSize: type.size.sm }}>
      Files scanned before keep their result. Re-check them against the new settings?
      </span>
      <span style={{ display: "flex", gap: space.sm, marginLeft: "auto" }}>
      {button(armed ? "CLICK AGAIN TO CONFIRM" : "RE-CHECK SCANNED FILES", palette.amber, run,
              { bg: armed ? alpha(palette.amber, ALPHA.medium) : undefined })}
      {button("✕", palette.muted, onClose, { aria: "Dismiss" })}
      </span>
      </div>
    );
  };

  /* ═══════════════════════════════════════════════════════════════════════════
   * SETTINGS PAGE
   ═══════════════════════════════════════════════════════════════════════════ */
  export const SettingsPage = ({ api, toast, isMobile = false, onDirtyChange,
    liveToggles = {}, revertRefreshKey = 0, onRecordsRemoved }) => {
      const { palette, type, space } = useTheme();
      const [schema,   setSchema]   = useState([]);
      const [values,   setValues]   = useState({});
      const [baseline, setBaseline] = useState({});   // last-saved snapshot (dirty is measured against this)
      const [status,   setStatus]   = useState("idle");
      const [loadError, setLoadError] = useState(false);
      // Set by a save that changed a setting the schema marks rescan; see
      // RecheckOffer. Cleared by starting the re-check, dismissing it, or
      // leaving the page, which unmounts it.
      const [recheckOffer, setRecheckOffer] = useState(false);

      // Drop the "saved" confirmation back to idle after 2.5s. Same reason as
      // above: the bare setTimeout it replaces could fire into a remounted
      // Settings page and clear a confirmation the user had just triggered.
      useEffect(() => {
        if (status !== "saved") return;
        const t = setTimeout(() => setStatus("idle"), 2500);
        return () => clearTimeout(t);
      }, [status]);
      const [active,   setActive]   = useState(() => {
        try {
          const s = localStorage.getItem(STORAGE_KEY);
          return s && CATEGORY_IDS.has(s) ? s : CATEGORIES[0].id;
        } catch (_) { return CATEGORIES[0].id; }
      });

      // Each category opens at its top. They are all drawn in one scrolling
      // area, App's container around this page, so switching kept the scroll
      // position: from the bottom of a long category the next one opened
      // partway down, or at its own bottom. Found as the nearest scrolling
      // ancestor because the window does not scroll in this app. On a fresh
      // mount it sets 0 on a container that is already at 0.
      const rootRef = useRef(null);
      useEffect(() => {
        for (let el = rootRef.current?.parentElement; el; el = el.parentElement) {
          if (/(auto|scroll)/.test(getComputedStyle(el).overflowY)) {
            el.scrollTop = 0;
            return;
          }
        }
      }, [active]);

      // Extracted from the mount effect so it can be re-run on demand. Anything
      // that changes settings server-side WITHOUT going through this page's own
      // save() has to call this, or the page keeps rendering pre-change values —
      // see the reload prop passed to BackupRestoreSection below.
      // keepEditsSince is the values snapshot a save was started from. Any key
      // that has moved away from it since is an edit the user made WHILE the
      // PUT was in flight, so it is not part of what the server just stored and
      // the reload must not write over it. Passed only by save(); every other
      // caller wants the server's answer whole (an import is meant to replace
      // what is on screen).
      //
      // Read through the setValues updater rather than a ref: `prev` is the
      // current state at the moment the response lands, whereas save() closes
      // over the `values` of the render its click came from, which is the stale
      // snapshot by definition.
      const loadSettings = useCallback((keepEditsSince = null) => {
        /* Both requests go through this rather than .then(r => r.json())
         * directly. fetch rejects on a network failure but not on an HTTP
         * error, and a FastAPI error carries a {"detail": ...} body that
         * json() parses happily — so an error response used to resolve down
         * the success path and the catch below was reachable only by an
         * unreachable host or an unparseable body.
         *
         * The schema request is the one that mattered. setSchema stored the
         * error object and dirtyKeys then ran schema.map against something
         * with no .map; with no error boundary in the tree that throw
         * unmounts the root, so a 500 here blanked the whole app rather than
         * this page. The values request degraded more quietly and just as
         * wrongly: every field rendered a default it had never been given,
         * and saving wrote those defaults back.
         *
         * Carrying the status in the message rather than swallowing it — the
         * catch reports exactly once, so this is the only place a reader
         * finds out which of the two failed and how. */
        const readJson = async (path) => {
          const r = await fetch(`${api}${path}`);
          if (!r.ok) throw new Error(`HTTP ${r.status} from ${path}`);
          return r.json();
        };
        return Promise.all([
          readJson("/api/settings/schema"),
          readJson("/api/settings/"),
        ])
        .then(([s, v]) => {
          /* A successful response of the wrong shape is a failed load too.
           * The status check above catches an HTTP error, but a 200 whose
           * body is not what the page reads was stored as it came: a schema
           * that is not a list reached schema.map and blanked the whole app,
           * as an error body once did, and values that are not an object
           * rendered every field at a default it was never given. Thrown
           * here, either goes to the catch below, which reports it once and
           * shows the placeholder. */
          if (!Array.isArray(s)) {
            throw new Error("Unexpected response from /api/settings/schema: expected a list");
          }
          if (!v || typeof v !== "object" || Array.isArray(v)) {
            throw new Error("Unexpected response from /api/settings/: expected an object");
          }
          setSchema(s);
          setValues(prev => {
            if (!keepEditsSince) return v;
            const merged = { ...v };
            for (const k of Object.keys(prev)) {
              if (JSON.stringify(prev[k]) !== JSON.stringify(keepEditsSince[k])) {
                merged[k] = prev[k];
              }
            }
            return merged;
          });
          // baseline must move with values. It is what isDirty compares against,
          // so leaving it stale would leave the page looking clean while showing
          // different data than it holds.
          //
          // The raw server response, NOT the merged object above: baseline is
          // what was actually saved, so a preserved in-flight edit measures as
          // dirty against it and the SaveBar offers to save it.
          setBaseline(v);
          setLoadError(false);
        })
        .catch((err) => {
          // Not silent: this is a one-shot load, and on failure `schema` stays []
          // so the entire settings page renders as an empty shell with no field,
          // no error and nothing to retry — indistinguishable from "this app has
          // no settings". The pollers above swallow deliberately (they retry every
          // 10s and would flood the console); this one gets exactly one report.
          console.error("Failed to load settings schema/values", err);
          setLoadError(true);
        });
      }, [api]);

      useEffect(() => { loadSettings(); }, [loadSettings]);

      // Bumped alongside loadSettings so sibling sections that fetch their own
      // settings independently (MaintenanceSection reads its own keys directly) also
      // refetch. Without it the main fields would update after an import while
      // those controls kept showing pre-import state.
      const [reloadKey, setReloadKey] = useState(0);

      const reloadAllSettings = useCallback(() => {
        setReloadKey(k => k + 1);
        return loadSettings();
      }, [loadSettings]);

      useEffect(() => {
        try { localStorage.setItem(STORAGE_KEY, active); } catch (_) { /* ignore */ }
      }, [active]);

      // Dirty = any schema field whose current value differs from the saved snapshot.
      //
      // Live-toggle keys are excluded by definition rather than by accident. Their
      // onChange goes to the shared action instead of set(), so `values` never
      // moves for them and they would not appear here anyway — but relying on that
      // makes a real invariant look incidental. Being explicit also keeps the
      // SaveBar count honest: toggling dry run must not make the page claim an
      // unsaved change, since the change is already saved.
      const dirtyKeys = schema
      .map(f => f.key)
      .filter(k => !liveToggles[k])
      .filter(k => JSON.stringify(values[k]) !== JSON.stringify(baseline[k]));
      const isDirty = dirtyKeys.length > 0;

      useUnsavedChanges(isDirty, onDirtyChange);

      const save = async () => {
        const snapshot = values;
        setStatus("saving");
        try {
          // Only the keys the user actually changed on this page.
          //
          // This previously sent EVERY schema key from `values`, which is a
          // snapshot taken at page load. Two schema fields — dry_run_mode and
          // auto_start_jobs, both group "Worker" — are also written from outside
          // this page: the header toggles both, and abort_job sets
          // auto_start_jobs=False server-side as a safety stop. So:
          //
          //   1. open Settings
          //   2. toggle DRY RUN in the header (backend now true, toast confirms)
          //   3. change anything unrelated, press SAVE
          //   4. the PUT carries dry_run_mode:false from step 1's snapshot
          //
          // Dry run silently switches off, and the same shape re-enables
          // auto_start_jobs after an abort — undoing the stop the abort button
          // exists to apply. BackupRestoreSection's comment already diagnosed
          // this exact mechanism for the import trigger and fixed that one path
          // with reloadAllSettings(); the header-toggle trigger has the same
          // shape and was not covered. Sending dirtyKeys closes both, and is
          // less code than the filter it replaces.
          const payload = Object.fromEntries(dirtyKeys.map(k => [k, snapshot[k]]));

          // Nothing to do — the SaveBar is disabled when clean, but a double
          // click or an Enter keypress can still land here.
          if (dirtyKeys.length === 0) {
            setStatus("saved");
            return;
          }

          const r = await fetch(`${api}/api/settings/`, {
            method:  "PUT",
            headers: { "Content-Type": "application/json" },
            body:    JSON.stringify(payload),
          });
          if (r.ok) {
            setStatus("saved");
            const rescan = new Set(schema.filter(f => f.rescan).map(f => f.key));
            if (dirtyKeys.some(k => rescan.has(k))) setRecheckOffer(true);
            // Re-read rather than trusting the local snapshot. The unsent keys
            // are exactly the ones that may have been changed elsewhere, so this
            // is what makes the page agree with the backend again instead of
            // continuing to render step 1's stale values.
            //
            // `snapshot` is handed over so the re-read keeps anything typed
            // while the PUT was open. Without it the reload overwrote those
            // edits with the server's values: a text field silently reverted,
            // and an integer field diverged instead — IntegerInput holds a
            // draft string until blur, so the box went on showing what was
            // typed while `values` underneath it had gone back, leaving the
            // page reporting no unsaved changes and the next save sending
            // nothing. Neither said anything had been dropped.
            await loadSettings(snapshot);
          } else {
            setStatus("error");
          }
        } catch (err) {
          console.error("Saving settings failed", err);
          setStatus("error");
        }
      };

      const set = (k, v) => setValues(prev => ({ ...prev, [k]: v }));

      // schema grouped by declared group name
      const groupsMap = schema.reduce((acc, field) => {
        const g = field.group || "General";
        acc[g] ??= [];
        acc[g].push(field);
        return acc;
      }, {});

      const renderGroup = (groupName, first) => {
        const sw = SWITCHES[groupName];
        // === false, so that a value the page was not given hides nothing.
        const off = !!sw && values[sw.key] === false;
        // Filled in as saved counts as well as on screen: a box that is
        // cleared to type another path must not go from under the cursor.
        const kept = off && sw.paths.some(k => values[k] || baseline[k]) ? sw.paths : [];
        const fields = (groupsMap[groupName] || [])
        .filter(f => !off || f.key === sw.key || kept.includes(f.key));
        if (fields.length === 0) return null;
        // The switch's line is the same on and off. On a phone it stands
        // above the switch, which would otherwise move from under the thumb
        // that pressed it.
        const noteFor = key => key === sw?.key ? `${sw.what} More settings show while this is on.`
        : key === kept[0] ? "Webhooks use the two Container Paths even while the integration is off."
        : undefined;
        return (
          <div key={groupName}>
          <SectionHeader label={groupName} first={first} />
          {fields.map(field => {
            // dry_run_mode and auto_start_jobs are owned by the app-level state
            // that the header renders from, not by this page's loaded snapshot.
            // Rendering them from `live` and committing through the SAME action
            // the header calls means the two controls cannot disagree: there is
            // one value, not two copies to keep in step.
            //
            // Previously they were ordinary staged fields, so changing one here
            // updated the header only after a full page reload — the page
            // remounts on every tab change and refetches, but useAppData sits
            // above the page switch and never does.
            const live = liveToggles[field.key];
            // The excluded-files list sits under the two settings that decide
            // it, Exclude Patterns and then Always Include, rather than at the
            // end of the group, below unrelated MP4 settings.
            return (
              <Fragment key={field.key}>
              <FieldRow
              field={field}
              value={live ? live.value : values[field.key]}
              onChange={live ? live.onToggle : (v => set(field.key, v))}
              isMobile={isMobile}
              immediate={!!live}
              note={noteFor(field.key)}
              />
              {field.key === "include_patterns" && (
                <ExcludedFilesSection api={api} toast={toast}
                included={values.include_patterns || []}
                onInclude={entry => setValues(prev => ({
                  ...prev, include_patterns: [...(prev.include_patterns || []), entry],
                }))} />
              )}
              </Fragment>
            );
          })}
          {!off && ["Sonarr", "Radarr", "Plex", "Email"].includes(groupName) && (
            <TestConnectionButton api={api} service={groupName.toLowerCase()} />
          )}
          {!off && ["Sonarr", "Radarr"].includes(groupName) && (
            <AddWebhook api={api} app={groupName}
            ready={["url", "api_key"].every(k => {
              const key = `${groupName.toLowerCase()}_${k}`;
              return baseline[key] && !dirtyKeys.includes(key);
            })} />
          )}
          {groupName === "Plex Analyze Backlog" && <PlexBacklogStatus api={api} />}
          {!off && groupName === "Email" && <EmailBreakerStatus api={api} />}
          </div>
        );
      };

      const cat = CATEGORIES.find(c => c.id === active) || CATEGORIES[0];

      // `first` goes to the section whose heading opens the page, so its
      // heading sits under the save bar as the schema groups' first one does.
      // Only this file knows the order; see SectionHeader.
      const renderCategory = () => {
        if (cat.custom === "maintenance") {
          return (
            <>
            <MaintenanceSection first api={api} toast={toast} reloadKey={reloadKey}
                                onRecordsRemoved={onRecordsRemoved} />
            <LogViewer api={api} toast={toast} />
            <BuildInfoSection api={api} toast={toast} />
            </>
          );
        }
        if (cat.custom === "backup") {
          return (
            <>
            <BackupRestoreSection first api={api} toast={toast} onImported={reloadAllSettings} />
            <FullBackupSection api={api} toast={toast} />
            <DangerZone api={api} toast={toast} onCleared={onRecordsRemoved} />
            </>
          );
        }
        if (cat.custom === "appearance") {
          return <AppearanceSection first />;
        }
        if (schema.length === 0) {
          // Two different situations shared one message before. The fetch is a
          // one-shot with no retry, so once it has failed this placeholder is
          // permanent — telling the user to "connect to the backend" implies a
          // wait that will never end. Reloading is the only actual recovery.
          return (
            <div style={{ color: palette.muted, fontSize: type.size.md, textAlign: "center", padding: space.xxxl }}>
            {loadError
              ? "Couldn't load settings from the backend. Reload the page to try again."
              : "Connect to the backend to load settings…"}
              </div>
          );
        }
        // `after` renders a component BELOW a category's saveable fields, for
        // a category that is both configuration and a thing to act on. The
        // recycle bin is the first: its retention limits are ordinary settings,
        // and what those limits are currently holding belongs next to them
        // rather than behind a separate nav item — this is a safety net for
        // people still tuning their rules, not somewhere to visit regularly.
        return (
          <>
          {cat.groups.map((g, i) => renderGroup(g, i === 0))}
          {cat.after === "recyclebin" && (
            <RecycleBinSection api={api} toast={toast}
            reloadKey={`${reloadKey}:${revertRefreshKey}`} />
          )}
          </>
        );
      };

      const saveBar = (
        <>
        <SaveBar status={status} dirty={isDirty} dirtyCount={dirtyKeys.length} onSave={save} />
        {recheckOffer && (
          <RecheckOffer api={api} toast={toast} onClose={() => setRecheckOffer(false)} />
        )}
        </>
      );

      // ── Mobile: sticky dropdown + save bar stacked above the content ──────────
      // The sticky block reaches up over the page's top padding (the negative
      // margin) and fills it with the page's background (the padding), so it
      // stays where it rests instead of sliding up 16px (20px in soft and
      // linen) to the top before it sticks, and what scrolls up passes under
      // that band.
      if (isMobile) {
        return (
          <div ref={rootRef} style={{ maxWidth: 700, margin: "0 auto", padding: `${space.xl}px ${space.xl}px ${space.giant}px` }}>
          <div style={{
            position: "sticky", top: 0, zIndex: LAYER.stickyNav, background: palette.bg,
            marginTop: -space.xl, paddingTop: space.xl,
          }}>
          <div style={{ padding: `${space.hair}px 0 ${space.sm}px` }}>
          <NavDropdown active={active} onSelect={setActive} />
          </div>
          {saveBar}
          </div>
          <div style={{ marginTop: space.xs }}>{renderCategory()}</div>
          </div>
        );
      }

      // ── Desktop: sticky sidebar + content with a sticky save bar ──────────────
      // Both stay where they rest, below the top padding: the sidebar sticks
      // at that offset, and the save bar's sticky block reaches up over the
      // padding with the page's background, as the phone's does, so content
      // scrolling up passes under the band rather than showing above the bar.
      return (
        <div ref={rootRef} style={{ maxWidth: 940, margin: "0 auto", padding: `${space.huge}px ${space.huge}px ${space.mega}px`, display: "flex", gap: space.max }}>
        <NavSidebar active={active} onSelect={setActive} dirty={isDirty} />
        <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{
          position: "sticky", top: 0, zIndex: LAYER.stickySaveBar, background: palette.bg,
          marginTop: -space.huge, paddingTop: space.huge,
        }}>
        {saveBar}
        </div>
        <div style={{ marginTop: space.xs }}>{renderCategory()}</div>
        </div>
        </div>
      );
    };
