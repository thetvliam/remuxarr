import { memo } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { fmtClock, fmtDay } from "../../utils";
import { foldLabel, hitParts, lineKey, linePieces, sourceName, splitMessage } from "./logLines";

/* ═══════════════════════════════════════════════════════════════════════════
 * LOG ROW
 * One line of the log, under a heading for its day when it is the first of
 * one. The heading is inside the row, so that the list has one element for
 * each record: LogViewer finds a line by its position when it puts the line
 * being read back.
 *
 * On a desktop the time, level and source are columns, and a long message
 * wraps within its own. `stacked` puts them on a line of their own above the
 * message instead. Side by side on a phone, they left the message a column
 * of 32 to 131px, measured at 390px wide, and a quarter of the lines in a
 * real log came out taller than the whole viewer.
 *
 * `wide` has room for every source's name in full. `wrap` off keeps each
 * message's first line to one row, cut short where it runs out, and lets what
 * is folded under it scroll sideways.
 *
 * A job named in a message is a link to its other lines (`onJob`), and what
 * `search` finds is marked.
 *
 * Memoised, and the list hands it the same record for as long as a line is
 * kept, so a poll draws the new lines only.
 ═══════════════════════════════════════════════════════════════════════════ */

// CRITICAL ranks above ERROR. It was equal, so the two were
// indistinguishable to the filter: selecting ERROR included CRITICAL with
// no way to isolate it, and adding a CRITICAL option to LEVELS would have
// shown ERROR lines too.
export const LEVEL_ORDER = { DEBUG: 0, INFO: 1, WARNING: 2, ERROR: 3, CRITICAL: 4 };

export const LogRow = memo(function LogRow({
  record, striped, newDay, stacked, wide = false, wrap = true, search, open, onToggle, onJob,
}) {
  const { palette, type, space, radius, surface, levelColor } = useTheme();
  const { level, module, ts } = record;
  const message = splitMessage(record.message);

  // Read off LEVEL_ORDER rather than naming levels: written as
  // `ERROR || WARNING` this left CRITICAL at normal weight, so the most
  // severe line rendered less prominently than an ERROR directly above it,
  // in the same red. An unknown level has no rank and stays quiet.
  const notable = LEVEL_ORDER[level] >= LEVEL_ORDER.WARNING;
  const failed = LEVEL_ORDER[level] >= LEVEL_ORDER.ERROR;

  const marked = (parts) => parts.map((part, i) => (part.hit
    ? <mark key={i} style={{ background: palette.amber, color: surface.logBg }}>{part.text}</mark>
    : part.text));

  const drawn = (text) => linePieces(text, search).map(({ folder, job, parts }, i) => (job
    ? (
      <button
      key={i}
      type="button"
      onClick={() => onJob(job)}
      title={`Show every line that names ${job}`}
      style={{
        padding: 0,
        background: "transparent",
        border: "none",
        color: palette.blue,
        font: "inherit",
        textDecoration: "underline",
        textUnderlineOffset: 3,
        cursor: "pointer",
        // Part of the sentence it is in, so it is selected with it.
        userSelect: "text", WebkitUserSelect: "text",
      }}
      >
      {marked(parts)}
      </button>
    ) : (
      <span key={i} style={folder ? { color: surface.logMeta } : undefined}>{marked(parts)}</span>
    )));

  const meta = (
    <>
    <span>{fmtClock(ts)}</span>
    <span style={{
      color: notable ? levelColor[level] : undefined,
      fontWeight: notable ? type.weight.bold : type.weight.normal,
    }}>
    {level}
    </span>
    <span
    title={module}
    style={{ marginLeft: stacked ? "auto" : 0, overflow: "hidden", textOverflow: "ellipsis" }}
    >
    {marked(hitParts(sourceName(module), search))}
    </span>
    </>
  );

  const body = (
    <div style={{ color: surface.logText, minWidth: 0, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
    {wrap ? drawn(message.first) : (
      <div style={{ whiteSpace: "pre", overflow: "hidden", textOverflow: "ellipsis" }}>
      {drawn(message.first)}
      </div>
    )}
    {message.more > 0 && (
      <>
      <div>
      <button
      type="button"
      onClick={() => onToggle(lineKey(record), !open)}
      aria-expanded={open}
      style={{
        // A finger needs more to aim at than a pointer.
        minHeight: stacked ? 32 : undefined,
        margin: `${space.hair}px 0`,
        padding: `0 ${space.sm}px`,
        background: "transparent",
        border: `1px solid ${alpha(surface.logMeta, ALPHA.half)}`,
        borderRadius: radius.sm,
        color: surface.logMeta,
        fontFamily: type.family,
        fontSize: type.size.xs,
        letterSpacing: type.tracking.normal,
        cursor: "pointer",
      }}
      >
      {foldLabel(message, open)}
      </button>
      </div>
      {open && (
        <div style={wrap ? undefined : { whiteSpace: "pre", overflowX: "auto" }}>
        {drawn(message.rest)}
        </div>
      )}
      </>
    )}
    </div>
  );

  return (
    <div>
    {newDay && (
      <div style={{
        display: "flex",
        alignItems: "center",
        gap: space.md,
        padding: `${space.sm}px ${space.xl}px`,
        color: surface.logMeta,
        fontSize: type.size.xs,
        fontWeight: type.weight.semibold,
        letterSpacing: type.tracking.wide,
      }}>
      <span>{fmtDay(ts).toUpperCase()}</span>
      <span style={{ flex: 1, height: 1, background: palette.border }} />
      </div>
    )}
    <div style={{
      padding: stacked ? `${space.xs}px ${space.xl}px` : `0 ${space.xl}px`,
      color: surface.logMeta,
      background: failed ? alpha(levelColor[level], ALPHA.low)
      : striped ? surface.zebraBg : "transparent",
      ...(stacked ? {} : {
        display: "grid",
        // ch is a character's width in the log's own font, so the columns
        // fit their text in every theme. A source longer than 10 is cut
        // short on the page; none is longer than 18.
        gridTemplateColumns: `8ch 8ch ${wide ? 18 : 10}ch minmax(0, 1fr)`,
        columnGap: space.md,
      }),
    }}>
    {stacked
      ? <div style={{ display: "flex", gap: space.md, fontSize: type.size.sm }}>{meta}</div>
      : meta}
    {body}
    </div>
    </div>
  );
});
