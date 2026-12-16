import { useState, useCallback, useEffect, useLayoutEffect, useMemo, useRef } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { fmtClock } from "../../utils";
import { SegmentedControl } from "../atoms/SegmentedControl";
import { SectionHeader } from "./SectionHeader";

/* ═══════════════════════════════════════════════════════════════════════════
 * LOG VIEWER
 * Polls GET /api/logs every 3 seconds while mounted. Mounted only by the
 * Maintenance & Logs category of Settings, so polling starts and stops on
 * category switch, not just on leaving the page — the other categories
 * never start it. The theme editor's Settings preview mounts it too.
 *
 * Level filter is client-side — every record the backend keeps is fetched
 * and the selected minimum level is applied locally, so toggling is instant
 * without a new network round-trip.
 *
 * Auto-scroll keeps the list pinned to the newest entry.  It disengages
 * automatically when the user scrolls up, and re-engages when they scroll
 * back to the bottom.
 *
 * While it is off, the line being read stays where it is. The backend keeps
 * a fixed number of records, so once that is reached every poll that brings
 * lines at the bottom takes as many from the top, and the text slid up under
 * the reader: measured in Chromium, by about 20 lines for a poll of 20.
 ═══════════════════════════════════════════════════════════════════════════ */

// CRITICAL ranks above ERROR. It was equal, so the two were
// indistinguishable to the filter: selecting ERROR included CRITICAL with
// no way to isolate it, and adding a CRITICAL option to LEVELS would have
// shown ERROR lines too.
const LEVEL_ORDER = { DEBUG: 0, INFO: 1, WARNING: 2, ERROR: 3, CRITICAL: 4 };
const LEVELS = ["ALL", "INFO", "WARNING", "ERROR"];

// How many records to ask for: all the backend keeps (MAX_RECORDS in
// log_handler.py). It refuses a larger number, and a smaller one hid lines
// it still had.
const LIMIT = 500;

// What makes a line the same line from one poll to the next. The number
// alone does not: the backend counts from 1 again after a restart.
const lineKey = (r) => `${r.id} ${r.ts}`;

/* The line at the top of the visible part of the log, and how far below the
 * box's top edge it starts (less than zero when it is cut off there). `shown`
 * is the records the rows on screen were drawn from, in order: one child of
 * `el` each. Null when there are none, since the one child is then the "no
 * records" message. */
const topLine = (el, shown) => {
  const edge = el.getBoundingClientRect().top;
  const rows = [...el.children].map(row => row.getBoundingClientRect());
  const i = rows.findIndex(row => row.bottom > edge);
  if (i < 0 || !shown[i]) return null;
  return { line: shown[i], at: rows[i].top - edge };
};

export const LogViewer = ({ api, toast, first = false }) => {
  const { palette, type, space, radius, surface, levelColor } = useTheme();
  const [allRecords,  setAllRecords]  = useState([]);
  const [levelFilter, setLevelFilter] = useState("INFO");
  const [autoScroll,  setAutoScroll]  = useState(true);
  const [clearing,    setClearing]    = useState(false);

  const scrollRef    = useRef(null);
  const atBottomRef  = useRef(true);  // tracks whether user is at the bottom
  const shownRef     = useRef([]);    // the records the rows on screen show
  const placeRef     = useRef(null);  // the reader's place: topLine(), and the
                                      // scroll position it was taken at

  /* Called just before anything that changes which lines are listed. A place
   * the reader has not scrolled away from is kept rather than taken afresh: a
   * browser rounds the scroll position, and taking the rounded place again at
   * every poll crept by 9px over 60 of them, measured in Chromium. */
  const notePlace = useCallback(() => {
    const el = scrollRef.current;
    if (!el || placeRef.current?.scrollTop === el.scrollTop) return;
    const top = topLine(el, shownRef.current);
    placeRef.current = top && { ...top, scrollTop: el.scrollTop };
  }, []);

  // ── Polling ─────────────────────────────────────────────────────────────
  useEffect(() => {
    /* `seq` ties a response to the request that asked for it. The interval
     * does not wait for the previous poll, so at 3s against a slow backend
     * two are in flight together and the older one landing last put stale
     * lines back on screen.
     *
     * The status check is the other half. fetch does not reject on an HTTP
     * error, so an error body reached `d.records || []`, found no records on
     * it and emptied the view — a single 500 blanked the log while the
     * backend was still running. Returning early leaves the lines alone and
     * the next tick retries, which is what the catch already did for a
     * network failure.
     *
     * No unmount guard, deliberately. cleanup stops the interval, so the most
     * that outlives this component is the one request already in flight, and
     * on React 18 its setState is a silent no-op — verified, not assumed: a
     * poll resolved after unmount logs nothing. A flag for it could not be
     * tested, and an untestable guard is one a later reader cannot tell is
     * still doing anything. */
    let latest = 0;
    const poll = async () => {
      const seq = ++latest;
      try {
        const r = await fetch(`${api}/api/logs/?limit=${LIMIT}`);
        if (!r.ok) return;
        const d = await r.json();
        if (seq !== latest) return;
        notePlace();
        setAllRecords(d.records || []);
      } catch {
        // Keep what is on screen; the next tick tries again.
      }
    };
    poll();
    const id = setInterval(poll, 3000);
    return () => clearInterval(id);
  }, [api, notePlace]);

  // ── Level filter (client-side) ───────────────────────────────────────────
  const records = useMemo(() => levelFilter === "ALL"
    ? allRecords
    : allRecords.filter(r =>
      (LEVEL_ORDER[r.level] ?? 0) >= (LEVEL_ORDER[levelFilter] ?? 0)
    ), [allRecords, levelFilter]);

  // ── Auto-scroll, or holding the reader's place ───────────────────────────
  /* Pinned to the newest line when following, and otherwise scrolled by as
   * much as the line being read has moved on screen, which puts it back. When
   * that line has gone (dropped by the backend, or hidden by the level
   * filter), the first one after it goes to the top instead. With none after
   * it, every line left was above it: the list now ends there, and the
   * browser has already brought the box back to its end.
   *
   * Some browsers do this by themselves for rows with stable keys (scroll
   * anchoring); Safari does not. Where one has, the line is already back
   * within a pixel by the time it is measured here, and less than a pixel is
   * rounding, so nothing is scrolled twice. */
  useLayoutEffect(() => {
    const el = scrollRef.current;
    const place = placeRef.current;
    shownRef.current = records;
    placeRef.current = null;
    if (autoScroll && atBottomRef.current) {
      el.scrollTop = el.scrollHeight;
      return;
    }
    if (!place) return;
    let { line, at } = place;
    let i = records.findIndex(r => lineKey(r) === lineKey(line));
    if (i < 0) {
      i = records.findIndex(r => r.ts > line.ts);
      at = 0;
    }
    if (i < 0) return;
    const moved = el.children[i].getBoundingClientRect().top
      - el.getBoundingClientRect().top - at;
    if (Math.abs(moved) >= 1) el.scrollTop += moved;
    placeRef.current = { line: records[i], at, scrollTop: el.scrollTop };
  }, [records, autoScroll]);

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    // Consider "at bottom" if within 40px of the scrollable end
    atBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    if (atBottomRef.current) setAutoScroll(true);
    else setAutoScroll(false);
  };

    // ── Clear ────────────────────────────────────────────────────────────────
    const clearLogs = async () => {
      setClearing(true);
      // try/finally with no catch let a network failure escape an async click
      // handler as an unhandled rejection, and the missing r.ok meant a 500
      // still emptied the on-screen list while the server kept every line.
      try {
        const r = await fetch(`${api}/api/logs/`, { method: "DELETE" });
        if (!r.ok) {
          toast?.("Failed to clear logs", "error");
          return;
        }
        setAllRecords([]);
      } catch (err) {
          console.error("Clear logs failed", err);
        toast?.("Could not reach the server", "error");
      } finally {
        setClearing(false);
      }
    };

    return (
      <div>
      <SectionHeader label="Application Logs" first={first} />

      {/* Controls. The top margin is the gap under the heading's rule. */}
      <div style={{
        display: "flex",
        alignItems: "center",
        gap: space.sm,
        marginTop: space.lg,
        marginBottom: space.sm,
        flexWrap: "wrap",
      }}>
      {/* Level filter. The colours are the same map the log rows below use,
        * rather than a second copy of it: an inline ternary that listed INFO,
        * WARNING and ERROR and sent everything else to red once agreed with
        * levelColor only by coincidence. "ALL" is not a level, so it falls
        * through to the control's default, muted. */}
      <SegmentedControl
      label="Log level"
      value={levelFilter}
      onChange={(level) => { notePlace(); setLevelFilter(level); }}
      options={LEVELS.map(l => ({ value: l, label: l, color: levelColor[l] }))}
      />

      {/* Auto-scroll toggle */}
      <button
      onClick={() => {
        /* Turning it on jumps to the bottom and clears the
         * at-bottom flag. The scroll effect requires BOTH autoScroll
         * and atBottomRef, and handleScroll sets atBottomRef false the
         * moment the user scrolls up — which is the only way anyone
         * ever turns this off. So clicking it back on lit the button
         * and did nothing, because only manually scrolling to the
         * bottom could reset the flag. The control was inert in
         * exactly the situation it exists for. */
        setAutoScroll((a) => {
          const next = !a;
          if (next && scrollRef.current) {
            atBottomRef.current = true;
            scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
          }
          return next;
        });
      }}
      title="Toggle auto-scroll to newest entry"
      style={{
        padding: `${space.xxs}px ${space.md}px`,
        background: autoScroll ? `${alpha(palette.blue, ALPHA.medium)}` : "transparent",
            border: `1px solid ${autoScroll ? palette.blue : palette.border}`,
            borderRadius: radius.sm,
            color: autoScroll ? palette.blue : palette.dim,
            fontSize: type.size.xs,
            fontFamily: type.family,
            letterSpacing: type.tracking.normal,
            cursor: "pointer",
      }}
      >
      ↓ AUTO-SCROLL
      </button>

      {/* Record count */}
      <span style={{ color: palette.dim, fontSize: type.size.sm, marginLeft: space.xxs }}>
      {records.length} record{records.length === 1 ? "" : "s"}
      </span>

      {/* Clear */}
      <button
      onClick={clearLogs}
      disabled={clearing || allRecords.length === 0}
      style={{
        marginLeft: "auto",
        padding: `${space.xxs}px ${space.md}px`,
        background: "transparent",
        border: `1px solid ${palette.border}`,
        borderRadius: radius.sm,
        color: palette.dim,
        fontSize: type.size.xs,
        fontFamily: type.family,
        letterSpacing: type.tracking.normal,
        cursor: clearing || allRecords.length === 0 ? "not-allowed" : "pointer",
        opacity: allRecords.length === 0 ? 0.4 : 1,
      }}
      >
      {clearing ? "CLEARING…" : "CLEAR"}
      </button>
      </div>

      {/* Log output */}
      <div
      ref={scrollRef}
      onScroll={handleScroll}
      style={{
        height: 380,
        overflowY: "auto",
        background: surface.logBg,
        border: `1px solid ${palette.border}`,
        borderRadius: radius.sm,
        padding: `${space.md}px 0`,
        fontFamily: type.mono,
        fontSize: type.size.md,
        lineHeight: type.leading.loose,
      }}
      >
      {records.length === 0 ? (
        <div style={{ color: palette.dim, padding: `${space.sm}px ${space.xl}px`, fontSize: type.size.md }}>
        {allRecords.length === 0
          ? "No log records yet — records appear here as the application logs events."
          : `No ${levelFilter} or higher records in the buffer.`
        }
        </div>
      ) : (
        records.map((r, i) => {
          const lvlColor = levelColor[r.level] || palette.muted;
          return (
            <div
            key={lineKey(r)}
            style={{
              display: "flex",
              gap: 0,
              padding: `0 ${space.xl}px`,
              background: i % 2 === 0 ? "transparent" : surface.zebraBg,
              whiteSpace: "pre-wrap",
              wordBreak: "break-all",
            }}
            >
            <span style={{ color: surface.logMeta, flexShrink: 0, marginRight: space.sm }}>
            {fmtClock(r.ts)}
            </span>
            <span style={{
              color: lvlColor,
              flexShrink: 0,
              marginRight: space.sm,
              minWidth: 60,
              // Read off LEVEL_ORDER rather than naming levels: written as
              // `ERROR || WARNING` this left CRITICAL at normal weight, so
              // the most severe line rendered less prominently than an ERROR
              // directly above it, in the same red. An unknown level has no
              // rank and stays normal, as before.
              fontWeight: LEVEL_ORDER[r.level] >= LEVEL_ORDER.WARNING
              ? type.weight.bold : type.weight.normal,
            }}>
            {r.level}
            </span>
            <span style={{ color: surface.logMeta, flexShrink: 0, marginRight: space.sm }}>
            {r.module}
            </span>
            <span style={{ color: surface.logText }}>
            {r.message}
            </span>
            </div>
          );
        })
      )}
      </div>
      </div>
    );
};
