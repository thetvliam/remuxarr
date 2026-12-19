import { useState, useCallback, useEffect, useLayoutEffect, useMemo, useRef } from "react";
import { useTheme, alpha, ALPHA, LAYER } from "../../theme";
import { useArmedConfirm } from "../../hooks/useArmedConfirm";
import { useBreakpoint } from "../../hooks/useBreakpoint";
import { useOverlay } from "../../hooks/useOverlay";
import { useRemembered } from "../../hooks/useRemembered";
import { copyText, downloadText } from "../../saveText";
import { fmtStamp } from "../../utils";
import { Btn } from "../atoms/Btn";
import { LED } from "../atoms/LED";
import { SegmentedControl } from "../atoms/SegmentedControl";
import { LogRow, LEVEL_ORDER } from "./LogRow";
import { SectionHeader } from "./SectionHeader";
import { keepKnown, lineKey, logText, sameDay, searchFor, sourceName, splitMessage } from "./logLines";

/* ═══════════════════════════════════════════════════════════════════════════
 * LOG VIEWER
 * Polls GET /api/logs every 3 seconds while mounted. Mounted only by the
 * Maintenance & Logs category of Settings, so polling starts and stops on
 * category switch, not just on leaving the page — the other categories
 * never start it. The theme editor's Settings preview mounts it too.
 *
 * The level and the search are applied here, to every record the backend
 * keeps, so both answer at once without another request.
 *
 * The list follows the newest line, and says LIVE, until the reader scrolls
 * up. Scrolling back to the end, or JUMP TO NEWEST, follows again.
 *
 * FULL SCREEN lays the same viewer over the whole window, with room for the
 * source filter, the text size and wrapping. It is the same elements in
 * another layout, not a second viewer, so the search, the messages that are
 * open and the reader's place are simply still there, both ways.
 *
 * While it does not follow, the line being read stays where it is. The
 * backend keeps a fixed number of records, so once that is reached every poll
 * that brings lines at the bottom takes as many from the top, and the text
 * slid up under the reader: measured in Chromium, by about 20 lines for a
 * poll of 20.
 ═══════════════════════════════════════════════════════════════════════════ */

// What each button shows: that level and everything above it. No INFO: the
// backend keeps nothing below it, so it would show what ALL does.
const LEVELS = [["ALL", "ALL"], ["WARNING", "WARNINGS"], ["ERROR", "ERRORS"]];
const passes = (record, level) =>
  level === "ALL" || LEVEL_ORDER[record.level] >= LEVEL_ORDER[level];

// How many records to ask for: all the backend keeps (MAX_RECORDS in
// log_handler.py). It refuses a larger number, and a smaller one hid lines
// it still had.
const LIMIT = 500;

// The log's text in full screen, in pixels.
const SIZE = { min: 10, max: 18 };
const storedSize = (text) => {
  const size = Number(text);
  return Number.isInteger(size) && size >= SIZE.min && size <= SIZE.max ? size : undefined;
};
const storedWrap = (text) => ({ true: true, false: false })[text];

/* The line at the top of the visible part of the log, and how far below the
 * box's top edge it starts (less than zero when it is cut off there). `shown`
 * is the rows on screen, in order: one child of `el` each. Null when there are
 * none, since the one child is then the "no records" message. */
const topLine = (el, shown) => {
  const edge = el.getBoundingClientRect().top;
  const rows = [...el.children].map(row => row.getBoundingClientRect());
  const i = rows.findIndex(row => row.bottom > edge);
  if (i < 0 || !shown[i]) return null;
  return { line: shown[i].record, at: rows[i].top - edge };
};

export const LogViewer = ({ api, toast, first = false }) => {
  const { palette, type, space, radius, surface, levelColor } = useTheme();
  const { isMobile } = useBreakpoint();
  const [allRecords,  setAllRecords]  = useState([]);
  const [level,       setLevel]       = useState("ALL");
  const [query,       setQuery]       = useState("");
  const [source,      setSource]      = useState(null);   // a sourceName, or every one
  const [full,        setFull]        = useState(false);
  const [options,     setOptions]     = useState(false);  // full screen's panel, on a phone
  const [size,        setSize]        = useRemembered("remuxarr.logTextSize", storedSize, type.size.md);
  const [wrapped,     setWrapped]     = useRemembered("remuxarr.logWrap", storedWrap, true);
  const [following,   setFollowing]   = useState(true);
  const [updating,    setUpdating]    = useState(null);  // the last poll worked; null before one has
  const [clearing,    setClearing]    = useState(false);
  const [copied,      setCopied]      = useState(false);
  // lineKey → whether its message is open, for those the reader has clicked.
  const [opened,      setOpened]      = useState(() => new Map());
  const { armed, arm, disarm } = useArmedConfirm();

  const rootRef      = useRef(null);
  const optionsRef   = useRef(null);
  const openerRef    = useRef(null);  // holds FULL SCREEN, which has the focus back after it
  const moreRef      = useRef(null);  // and the button the panel's focus goes back to
  const scrollRef    = useRef(null);
  const shownRef     = useRef([]);    // the rows on screen
  const placeRef     = useRef(null);  // the reader's place: topLine(), and the
                                      // scroll position it was taken at
  const settledRef   = useRef(null);  // where the box was left by the last change
  const toggledRef   = useRef(false); // a message has just been opened or closed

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
     * backend was still running. A poll that fails, either way, leaves the
     * lines alone and puts LIVE out, and the next tick tries again.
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
      let d = null;
      try {
        const r = await fetch(`${api}/api/logs/?limit=${LIMIT}`);
        if (r.ok) d = await r.json();
      } catch {
        // No answer at all: as one that was not ok.
      }
      if (seq !== latest) return;
      setUpdating(d !== null);
      if (!d) return;
      notePlace();
      setAllRecords(had => keepKnown(had, d.records || []));
    };
    poll();
    const id = setInterval(poll, 3000);
    return () => clearInterval(id);
  }, [api, notePlace]);

  // ── Which lines are listed ───────────────────────────────────────────────
  const search = useMemo(() => searchFor(query), [query]);
  const found  = useMemo(() => allRecords.filter(r =>
    (source === null || sourceName(r.module) === source) && (!search || search.matches(r))),
                         [allRecords, search, source]);
  const records = useMemo(() => found.filter(r => passes(r, level)), [found, level]);

  /* Stripes alternate from the first line's own, not from the top of the
   * list: counted from there, every line changed its stripe under the reader
   * whenever an odd number dropped off, and had to be drawn again. */
  const rows = useMemo(() => {
    const first = records.length > 0 && lineKey(records[0]);
    const start = shownRef.current.find(row => lineKey(row.record) === first)?.striped ?? false;
    return records.map((record, i) => ({
      record,
      striped: start !== (i % 2 === 1),
      newDay: i === 0 || !sameDay(records[i - 1].ts, record.ts),
      // What was searched for is in the folded lines, so they are shown.
      foundInFold: !!search && search.find(splitMessage(record.message).rest).length > 0,
    }));
  }, [records, search]);

  // ── Following, or holding the reader's place ───────────────────────────
  /* Pinned to the newest line when following, and otherwise scrolled by as
   * much as the line being read has moved on screen, which puts it back. When
   * that line has gone (dropped by the backend, or hidden by the level, the
   * source or the search), the first one after it goes to the top instead.
   * With none after it, every line left was above it: the list now ends there,
   * and the browser has already brought the box back to its end.
   *
   * Some browsers do this by themselves for rows with stable keys (scroll
   * anchoring); Safari does not. Where one has, the line is already back
   * within a pixel by the time it is measured here, and less than a pixel is
   * rounding, so nothing is scrolled twice. */
  useLayoutEffect(() => {
    const el = scrollRef.current;
    const place = placeRef.current;
    shownRef.current = rows;
    placeRef.current = null;
    const hold = ({ line, at }) => {
      let i = rows.findIndex(row => lineKey(row.record) === lineKey(line));
      if (i < 0) {
        i = rows.findIndex(row => row.record.ts > line.ts);
        at = 0;
      }
      if (i < 0) return;
      const moved = el.children[i].getBoundingClientRect().top
        - el.getBoundingClientRect().top - at;
      if (Math.abs(moved) >= 1) el.scrollTop += moved;
      placeRef.current = { line: rows[i].record, at, scrollTop: el.scrollTop };
    };
    if (following) el.scrollTop = el.scrollHeight;
    else if (place) hold(place);
    settledRef.current = el.scrollTop;
  }, [rows, following, full, size, wrapped]);

  /* At the end, or within 40px of it, is following. A list with nothing to
   * scroll says neither, and leaves things as they are. */
  const checkEnd = useCallback(() => {
    const el = scrollRef.current;
    if (!el || el.scrollHeight <= el.clientHeight) return;
    setFollowing(el.scrollHeight - el.scrollTop - el.clientHeight < 40);
  }, []);

  /* Only the reader's own scrolling counts. A search that shortens the list
   * moves the box as well, to the list's new end as often as not, and the
   * browser reports that like any other scroll. Taken for the reader going to
   * the end, it lost their place: clearing a search went to the newest line,
   * not back to what the search had found. */
  const handleScroll = useCallback(() => {
    if (scrollRef.current?.scrollTop === settledRef.current) return;
    settledRef.current = null;
    checkEnd();
  }, [checkEnd]);

  const jump = () => {
    setFollowing(true);
    // The button goes as it is clicked, and would take the focus with it.
    scrollRef.current?.focus({ preventScroll: true });
  };

  // ── Unfolding a message ──────────────────────────────────────────────────
  const toggle = useCallback((key, open) => {
    toggledRef.current = true;
    setOpened(was => new Map(was).set(key, open));
  }, []);

  /* Unfolding moves the end of the log away without a scroll, so nothing else
   * notices: still following, the next poll took the message just opened off
   * the screen. */
  useLayoutEffect(() => {
    if (toggledRef.current) checkEnd();
    toggledRef.current = false;
  }, [opened, checkEnd]);

  // ── Narrowing the list ───────────────────────────────────────────────────
  const showLevel = (to) => { notePlace(); setLevel(to); };

  const searchTo = useCallback((to) => {
    notePlace();
    setQuery(to);
    // A message closed during one search is not closed for the next, which may
    // have found something else in it.
    setOpened(was => ([...was.values()].includes(false)
      ? new Map([...was].filter(([, open]) => open)) : was));
  }, [notePlace]);

  const showSource = (to) => { notePlace(); setSource(to); };

  const showAll = useCallback((to) => {
    setLevel("ALL");
    setSource(null);
    searchTo(to);
  }, [searchTo]);

  // ── Full screen ──────────────────────────────────────────────────────────
  // Everything that lays the same lines out again: the place is noted first.
  const resize = (by) => { notePlace(); setSize(size + by); };
  const wrapLines = (to) => { notePlace(); setWrapped(to); };

  const enterFull = () => { notePlace(); setFull(true); };
  const exitFull = () => {
    notePlace();
    setFull(false);
    setOptions(false);
    // Its control is only in full screen: kept, it would go on hiding lines
    // with nothing on the page to say so.
    setSource(null);
  };
  const panel = full && isMobile && options;

  useOverlay({ open: full, onClose: exitFull, rootRef, onTop: !panel });
  useOverlay({ open: panel, onClose: () => setOptions(false), rootRef: optionsRef });

  // To the log itself, which a keyboard can then scroll, and not to the search
  // box, which would bring a phone's keyboard up over it. Then back to what
  // opened it.
  const wasRef = useRef({ full: false, panel: false });
  useEffect(() => {
    const was = wasRef.current;
    wasRef.current = { full, panel };
    const to = panel ? optionsRef.current?.querySelector("button")
      : full ? (was.panel ? moreRef.current : scrollRef.current)
      : was.full ? openerRef.current?.querySelector("button") : null;
    to?.focus({ preventScroll: true });
  }, [full, panel]);

  // ── Copy and download ────────────────────────────────────────────────────
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(t);
  }, [copied]);

  const copy = async () => {
    if (await copyText(logText(records))) setCopied(true);
    else toast?.("Could not copy the log. DOWNLOAD saves it as a file instead.", "error");
  };

  const download = () => {
    const now = fmtStamp(new Date().toISOString()).replace(" ", "-").replaceAll(":", "");
    downloadText(`remuxarr-log-${now}.txt`, logText(records));
  };

  // ── Clear ────────────────────────────────────────────────────────────────
  const clearLogs = async () => {
    if (!armed) { arm(); return; }
    disarm();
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
      setFollowing(true);
    } catch (err) {
      console.error("Clear logs failed", err);
      toast?.("Could not reach the server", "error");
    } finally {
      setClearing(false);
    }
  };

  const tool   = isMobile ? "touch" : "sm";
  const quiet  = surface.logMeta;
  const lines  = (n) => `${n} line${n === 1 ? "" : "s"}`;

  /* ── The parts, which the page and full screen arrange differently ─────── */

  /* The colours are the same map the log rows use, rather than a second copy
   * of it: an inline ternary that listed INFO, WARNING and ERROR and sent
   * everything else to red once agreed with levelColor only by coincidence. */
  const levels = (
    <SegmentedControl
    label="Log level"
    value={level}
    onChange={showLevel}
    fill={isMobile}
    tall={isMobile}
    idle={quiet}
    options={LEVELS.map(([value, label]) => ({
      value,
      label: `${label} ${found.filter(r => passes(r, value)).length}`,
      color: levelColor[value] ?? palette.text,
    }))}
    />
  );

  const searchBox = (
    <div style={{ position: "relative", flex: full && !isMobile ? "0 1 340px" : "1 1 200px", minWidth: 0 }}>
    <input
    type="text"
    aria-label="Search the log"
    placeholder="Search"
    autoComplete="off"
    spellCheck={false}
    value={query}
    onChange={e => searchTo(e.target.value)}
    style={{
      width: "100%",
      // As tall as what it is beside.
      height: "100%",
      boxSizing: "border-box",
      minHeight: isMobile ? 44 : undefined,
      padding: `${space.xs}px ${space.xxxl}px ${space.xs}px ${space.md}px`,
      background: palette.bg,
      border: `1px solid ${query ? alpha(palette.amber, ALPHA.half) : palette.border}`,
      borderRadius: radius.sm,
      color: palette.text,
      fontFamily: type.family,
      // An iPhone zooms the page in on a field with smaller text.
      fontSize: isMobile ? 16 : type.size.md,
    }}
    />
    {query && (
      <button
      type="button"
      aria-label="Clear search"
      onClick={() => searchTo("")}
      style={{
        position: "absolute", top: 0, right: 0, bottom: 0,
        width: isMobile ? 44 : space.xxxl,
        background: "transparent",
        border: "none",
        color: quiet,
        fontFamily: type.family,
        fontSize: type.size.md,
        cursor: "pointer",
      }}
      >
      ✕
      </button>
    )}
    </div>
  );

  const status = (
    <>
    {updating && following && (
      <span style={{ display: "inline-flex", alignItems: "center", gap: space.xs, color: palette.green }}>
      <LED color={palette.green} pulse />LIVE
      </span>
    )}
    {updating === false && <span style={{ color: palette.amber }}>NOT UPDATING</span>}
    <span>
    {records.length === allRecords.length
      ? lines(allRecords.length)
      : `${records.length} of ${lines(allRecords.length)}`}
    </span>
    </>
  );

  const actions = (
    <>
    <Btn size={tool} label={copied ? "✓ COPIED" : "COPY"} color={quiet}
    onClick={copy} disabled={records.length === 0} />
    <Btn size={tool} label="DOWNLOAD" color={quiet}
    onClick={download} disabled={records.length === 0} />
    <Btn size={tool}
    label={clearing ? "CLEARING…" : armed ? "CLICK AGAIN TO CONFIRM" : "CLEAR"}
    color={armed ? palette.red : quiet}
    onClick={clearLogs} disabled={clearing || allRecords.length === 0} />
    </>
  );

  const textSize = (
    <div role="group" aria-label="Text size" style={{ display: "flex", gap: space.xs }}>
    <Btn size={tool} label="A−" name="Smaller text" color={quiet}
    onClick={() => resize(-1)} disabled={size <= SIZE.min} />
    <Btn size={tool} label="A+" name="Larger text" color={quiet}
    onClick={() => resize(1)} disabled={size >= SIZE.max} />
    </div>
  );

  const fullScreen = (
    <div ref={openerRef} style={{ display: "flex", minWidth: isMobile ? 120 : undefined }}>
    <Btn size={tool} label="FULL SCREEN" color={palette.amber} onClick={enterFull} />
    </div>
  );

  const sources = [...new Set([...allRecords.map(r => sourceName(r.module)), ...(source ? [source] : [])])].sort();
  const bar = {
    display: "flex",
    alignItems: "center",
    flexWrap: "wrap",
    gap: space.sm,
    padding: `${space.sm}px ${isMobile ? space.md : space.xl}px`,
    background: palette.card,
    color: quiet,
    fontSize: type.size.sm,
  };

  const iconButton = {
    flexShrink: 0,
    width: 44,
    height: 44,
    padding: 0,
    background: "transparent",
    borderRadius: radius.sm,
    fontFamily: type.family,
    fontSize: type.size.lg,
    cursor: "pointer",
  };

  const onPage = (
    <div>
    <SectionHeader label="Application Logs" first={first} aside={isMobile ? fullScreen : undefined} />
    {/* The top margin is the gap under the heading's rule. */}
    <div style={{
      display: "flex",
      // The level buttons as tall as the search box beside them.
      alignItems: "stretch",
      gap: space.sm,
      marginTop: space.lg,
      marginBottom: space.sm,
      flexWrap: "wrap",
    }}>
    {levels}
    {searchBox}
    {!isMobile && fullScreen}
    </div>
    </div>
  );

  const acrossDesktop = (
    <div style={{ borderBottom: `1px solid ${palette.border}` }}>
    <div style={bar}>
    <span style={{ color: palette.amber, fontSize: type.size.sm, letterSpacing: type.tracking.max, fontWeight: type.weight.bold }}>
    APPLICATION LOGS
    </span>
    {status}
    <div style={{ display: "flex", flexWrap: "wrap", gap: space.sm, marginLeft: "auto" }}>
    {actions}
    <Btn name="Exit full screen" color={palette.amber} onClick={exitFull}
    label={<>✕ EXIT FULL SCREEN <span style={{ color: quiet }}>ESC</span></>} />
    </div>
    </div>
    <div style={{ ...bar, alignItems: "stretch", background: palette.bg }}>
    {levels}
    <select
    aria-label="Source"
    value={source ?? ""}
    onChange={e => showSource(e.target.value || null)}
    style={{
      padding: `${space.xs}px ${space.sm}px`,
      background: palette.bg,
      border: `1px solid ${source ? alpha(palette.amber, ALPHA.half) : palette.border}`,
      borderRadius: radius.sm,
      color: source ? palette.amber : palette.text,
      fontFamily: type.family,
      fontSize: type.size.md,
      cursor: "pointer",
    }}
    >
    <option value="">All sources</option>
    {sources.map(name => <option key={name} value={name}>{name}</option>)}
    </select>
    {searchBox}
    <div style={{ display: "flex", gap: space.sm, marginLeft: "auto" }}>
    <Btn label={wrapped ? "■ WRAP" : "□ WRAP"} name="Wrap long lines" pressed={wrapped}
    color={wrapped ? palette.green : quiet} onClick={() => wrapLines(!wrapped)} />
    {textSize}
    </div>
    </div>
    </div>
  );

  const abovePhone = (
    <div style={{ ...bar, flexWrap: "nowrap", borderBottom: `1px solid ${palette.border}` }}>
    {searchBox}
    <button type="button" aria-label="Exit full screen" onClick={exitFull}
    style={{ ...iconButton, border: `1px solid ${palette.amber}`, color: palette.amber }}>
    ✕
    </button>
    </div>
  );

  const belowPhone = (
    <div style={{ ...bar, borderTop: `1px solid ${palette.border}` }}>
    {updating === false && <span style={{ flex: "1 0 100%", color: palette.amber }}>NOT UPDATING</span>}
    <div style={{ flex: "1 1 0", minWidth: 0 }}>{levels}</div>
    <button ref={moreRef} type="button" aria-label="Sources, text size and actions" onClick={() => setOptions(true)}
    style={{
      ...iconButton,
      border: `1px solid ${source ? palette.amber : palette.border}`,
      color: source ? palette.amber : quiet,
    }}>
    ☰
    </button>
    </div>
  );

  const panelTitle = {
    marginRight: "auto",
    color: palette.amber,
    fontSize: type.size.xs,
    fontWeight: type.weight.bold,
    letterSpacing: type.tracking.max,
  };
  const overPhone = (
    <div
    ref={optionsRef}
    role="dialog"
    aria-modal="true"
    aria-label="Log options"
    style={{
      position: "absolute", inset: 0,
      // Over the chosen level button, which is raised above its neighbours.
      zIndex: 2,
      display: "flex", flexDirection: "column", justifyContent: "flex-end",
      background: surface.modalScrimBg,
    }}
    // Anywhere outside the panel closes it.
    onClick={e => { if (e.target === e.currentTarget) setOptions(false); }}
    >
    <div style={{
      display: "flex",
      flexDirection: "column",
      gap: space.xl,
      maxHeight: "85%",
      overflowY: "auto",
      padding: space.xl,
      background: palette.card,
      borderTop: `1px solid ${palette.border}`,
      color: quiet,
      fontSize: type.size.md,
    }}>
    <div style={{ display: "flex", alignItems: "center", gap: space.sm }}>
    {status}
    <div style={{ display: "flex", width: 96, marginLeft: "auto" }}>
    <Btn size="touch" label="DONE" color={palette.amber} onClick={() => setOptions(false)} />
    </div>
    </div>
    <div>
    <div style={{ ...panelTitle, marginBottom: space.sm }}>SOURCE</div>
    <div role="group" aria-label="Source" style={{ display: "flex", flexWrap: "wrap", gap: space.sm }}>
    {[null, ...sources].map(name => {
      const on = source === name;
      return (
        <button
        key={name ?? ""}
        type="button"
        aria-pressed={on}
        onClick={() => showSource(name)}
        style={{
          minHeight: 44,
          padding: `0 ${space.lg}px`,
          background: on ? alpha(palette.amber, ALPHA.low) : "transparent",
          border: `1px solid ${on ? palette.amber : palette.border}`,
          borderRadius: radius.sm,
          color: on ? palette.amber : palette.text,
          fontFamily: type.family,
          fontSize: type.size.md,
          cursor: "pointer",
        }}
        >
        {name ?? "All sources"}
        </button>
      );
    })}
    </div>
    </div>
    <div style={{ display: "flex", alignItems: "center", gap: space.md }}>
    <span style={panelTitle}>TEXT SIZE</span>
    <span>{size}</span>
    <div style={{ width: 128 }}>{textSize}</div>
    </div>
    <div style={{ display: "flex", gap: space.sm }}>{actions}</div>
    </div>
    </div>
  );

  // Full screen covers the app's header too, as its dialogs do.
  const covering = full && {
    position: "fixed",
    inset: 0,
    zIndex: LAYER.modal,
    display: "flex",
    flexDirection: "column",
    background: palette.bg,
  };

  // The log keeps its place among its neighbours in every layout, so it is
  // the same element in all of them.
  return (
    <div
    ref={rootRef}
    {...(full ? { role: "dialog", "aria-modal": true, "aria-label": "Application log, full screen" } : {})}
    style={covering || undefined}
    >
    {full ? (isMobile ? abovePhone : acrossDesktop) : onPage}

    <div style={{ position: "relative", ...(full ? { flex: "1 1 0", minHeight: 0 } : {}) }}>
    <div
    ref={scrollRef}
    onScroll={handleScroll}
    role="log"
    aria-label="Application log"
    // A log is read out as it grows unless told otherwise, and this one can
    // grow by dozens of lines at a time.
    aria-live="off"
    tabIndex={0}
    style={{
      boxSizing: "border-box",
      // On the page, never so tall that what is around it cannot be reached
      // to scroll.
      height: full ? "100%" : isMobile ? "min(488px, 70vh)" : "min(600px, 70vh)",
      overflowY: "auto",
      background: surface.logBg,
      border: full ? "none" : `1px solid ${palette.border}`,
      borderRadius: full ? 0 : radius.sm,
      padding: `${space.md}px 0`,
      fontFamily: type.mono,
      fontSize: full ? size : type.size.md,
      lineHeight: type.leading.loose,
    }}
    >
    {rows.length === 0 ? (
      <div style={{ color: quiet, padding: `${space.sm}px ${space.xl}px` }}>
      {allRecords.length === 0
        ? "No log records yet — records appear here as the application logs events."
        : (
          <>
          <div style={{ marginBottom: space.sm }}>No lines match.</div>
          <Btn label="SHOW ALL LINES" color={quiet} onClick={() => showAll("")} />
          </>
        )}
      </div>
    ) : (
      rows.map(({ record, striped, newDay, foundInFold }) => {
        const key = lineKey(record);
        return (
          <LogRow
          key={key}
          record={record}
          striped={striped}
          newDay={newDay}
          stacked={isMobile}
          wide={full}
          // A phone has no button for it: cut to one row of a phone's width,
          // a message says little.
          wrap={!full || isMobile || wrapped}
          search={search}
          open={opened.get(key) ?? foundInFold}
          onToggle={toggle}
          onJob={showAll}
          />
        );
      })
    )}
    </div>
    {!following && rows.length > 0 && (
      <button
      type="button"
      onClick={jump}
      style={{
        position: "absolute",
        left: "50%",
        bottom: space.lg,
        transform: "translateX(-50%)",
        minHeight: isMobile ? 44 : undefined,
        padding: `${space.xs}px ${space.xl}px`,
        background: surface.logBg,
        border: `1px solid ${palette.blue}`,
        borderRadius: radius.sm,
        color: palette.blue,
        fontFamily: type.family,
        fontSize: type.size.xs,
        fontWeight: type.weight.bold,
        letterSpacing: type.tracking.normal,
        whiteSpace: "nowrap",
        cursor: "pointer",
      }}
      >
      ↓ JUMP TO NEWEST
      </button>
    )}
    </div>

    {full ? isMobile && belowPhone : (
      <div style={{
        display: "flex",
        alignItems: "center",
        flexWrap: "wrap",
        gap: space.sm,
        marginTop: space.sm,
        color: quiet,
        fontSize: type.size.sm,
      }}>
      {status}
      <div style={{
        display: "flex",
        gap: space.sm,
        ...(isMobile ? { flex: "1 0 100%" } : { marginLeft: "auto" }),
      }}>
      {actions}
      </div>
      </div>
    )}

    {panel && overPhone}
    </div>
  );
};
