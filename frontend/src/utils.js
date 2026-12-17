/* ═══════════════════════════════════════════════════════════════════════════
 * UTILITIES
 ═══════════════════════════════════════════════════════════════════════════ */

export const fmtSize = (bytes) => {
  // `== null` rather than a falsy check: 0 is a real size and should read
  // as "0 B", not as the em dash this file uses to mean "unknown". A remux
  // that saved nothing is an ordinary outcome, and rendering it the same as
  // missing data hid the difference between "saved nothing" and "no idea".
  if (bytes == null) return "—";
  const b = parseInt(bytes);
  // parseInt of a non-numeric string is NaN, which formats as "NaN B".
  if (Number.isNaN(b)) return "—";
  if (b < 1024)      return `${b} B`;
  if (b < 1024**2)   return `${(b / 1024).toFixed(1)} KB`;
  if (b < 1024**3)   return `${(b / 1024**2).toFixed(2)} MB`;
  return `${(b / 1024**3).toFixed(2)} GB`;
};

export const fmtDur = (secs) => {
  // Same reasoning as fmtSize: a zero-length track is a fact, not a gap.
  if (secs == null || Number.isNaN(Number(secs))) return "—";
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const s = Math.floor(secs % 60);
  return h ? `${h}h ${m}m` : `${m}m ${s}s`;
};

// SQLAlchemy returns UTC datetimes as "2026-06-18 11:24:37.655" — no
// timezone suffix.  JavaScript's Date() treats a space-separated datetime
// without 'Z' as LOCAL time, making everything appear offset by the
// browser's UTC offset (typically showing "1h ago" for something that just
// happened).  Normalise to an explicit UTC ISO string before parsing.
//
// NOTE: this function must not be altered or removed during refactoring —
// it is a deliberate bug fix, not incidental formatting logic.
export const toUtcDate = (iso) => {
  if (!iso) return null;
  // Already has timezone info — leave it alone
  if (iso.endsWith("Z") || iso.includes("+")) return new Date(iso);
  // "2026-06-18 11:24:37.123" → "2026-06-18T11:24:37.123Z"
  return new Date(iso.replace(" ", "T") + "Z");
};

export const fmtTime = (iso) => {
  const d = toUtcDate(iso);
  if (!d) return "—";
  return d.toLocaleTimeString("en-US", {
    hour: "2-digit", minute: "2-digit", hour12: false,
  });
};

// Same conversion as fmtTime but with seconds, for the log viewer — ordering
// events within a minute is the whole point of a log timestamp, so minute
// precision is not enough there.
//
// The log viewer previously rendered a server-formatted string directly,
// which is why it was the one view that ignored the user's timezone. Anything
// displaying a timestamp should go through toUtcDate rather than printing
// what the backend sent.
export const fmtClock = (iso) => {
  const d = toUtcDate(iso);
  if (!d) return "—";
  return d.toLocaleTimeString("en-US", {
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  });
};

// "Wed 16 Dec", in the reader's timezone, for the log viewer's day headings.
export const fmtDay = (iso) => {
  const d = toUtcDate(iso);
  if (!d) return "—";
  return d.toLocaleDateString("en-GB", {
    weekday: "short", day: "numeric", month: "short",
  });
};

// "2026-12-16 18:40:15", in the reader's timezone: for a log that leaves the
// page, where the day is not in a heading above it.
export const fmtStamp = (iso) => {
  const d = toUtcDate(iso);
  if (!d) return "—";
  const two = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} `
    + `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
};

export const fmtRel = (iso) => {
  const d = toUtcDate(iso);
  if (!d) return "—";
  const mins = Math.floor((Date.now() - d) / 60000);
  if (mins < 1)  return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24)  return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
};

export const basename = (path) => (path || "").split("/").pop() || path;

// Format a large count for compact display in a badge or tab.
// Keeps the tab width predictable without losing the order of magnitude.
//   999 → "999",  1000 → "1k",  19000 → "19k",  19500 → "19.5k"
export const fmtCount = (n) => {
  if (typeof n !== "number" || n < 1000) return String(n ?? "");
  const k = n / 1000;
  return (Number.isInteger(k) ? k.toFixed(0) : k.toFixed(1)) + "k";
};

// Shared by HistoryRow (compact inline text) and DetailModal (labelled Stat
// box) — both need the same underlying classification of a bytes_saved
// value, but render it differently. Centralising this here means the <1%
// guard and the positive/negative/zero split only exist in one place; if
// either display changes independently they could silently drift out of
// sync with each other.
//
// Returns null when there's no bytes_saved value at all (caller decides the
// appropriate "no data" fallback — HistoryRow shows "processed", DetailModal
// shows nothing).
export const formatBytesSaved = (bytesSaved, bytesSavedPct) => {
  if (bytesSaved == null) return null;
  const isPositive = bytesSaved > 0;
  const isNegative = bytesSaved < 0;
  return {
    isPositive,
    isNegative,
    isZero: !isPositive && !isNegative,
    sizeText: fmtSize(Math.abs(bytesSaved)),
    // Any genuine saving below 1% shows "<1" rather than a rounded
    // percentage. The trigger is the real byte delta (bytesSaved > 0),
    // NOT the percentage: bytesSavedPct arrives already rounded to one
    // decimal from the backend, so a tiny saving on a large file (e.g.
    // 5 KB on 300 MB ≈ 0.002%) reaches here as exactly 0. A previous
    // check of `bytesSavedPct > 0` therefore let those through as "0%",
    // which read as "saved nothing" when bytes were in fact saved.
    // `?? 0` is a backstop, not the null guard it reads as: a null pct with
    // a real saving is already caught by the `< 1` branch above (null
    // coerces to 0), so it renders "<1" and never reaches here. What does
    // reach here is undefined, which fails `< 1` as NaN and prints "0%" —
    // the same misreading the paragraph above describes fixing. Not
    // currently possible: _history_serialize sets bytes_saved and
    // bytes_saved_pct together, either both real or both null, and both
    // call sites read pctDisplay only inside their isPositive branch.
    pctDisplay: (isPositive && bytesSavedPct < 1) ? "<1" : (bytesSavedPct ?? 0),
  };
};
