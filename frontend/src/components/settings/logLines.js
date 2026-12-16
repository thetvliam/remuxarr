/* ═══════════════════════════════════════════════════════════════════════════
 * LOG LINES
 * What the log viewer works out from a record's text alone: which line it is,
 * the short name of what wrote it, where its message folds, and which parts of
 * it are folders. No React and no theme, so each rule can be tested by itself.
 ═══════════════════════════════════════════════════════════════════════════ */
import { toUtcDate } from "../../utils";

// What makes a line the same line from one poll to the next. The number
// alone does not: the backend counts from 1 again after a restart.
export const lineKey = (r) => `${r.id} ${r.ts}`;

/* `now`, with each record already in `had` replaced by the object it was
 * there. Every poll parses the whole log into new objects, and a row that is
 * handed the same one is not drawn again (LogRow is memoised). A line never
 * changes once written, so the old object is as good. */
export const keepKnown = (had, now) => {
  const known = new Map(had.map(r => [lineKey(r), r]));
  return now.map(r => known.get(lineKey(r)) ?? r);
};

/* "app.core.worker" is "worker", and a library goes by its own name:
 * "uvicorn.error" is "uvicorn". The full name is the column's tooltip. */
export const sourceName = (module) => {
  const parts = module.split(".");
  return parts[0] === "app" ? parts.at(-1) : parts[0];
};

/** Whether two timestamps fall on one day where the reader is. */
export const sameDay = (a, b) =>
  toUtcDate(a).toDateString() === toUtcDate(b).toDateString();

/* A message's first line, and the rest, which the row keeps folded away. Most
 * of the long ones are an FFmpeg command under the words "FFmpeg command:",
 * or what FFmpeg printed when it failed. */
export const splitMessage = (message) => {
  const [first, ...rest] = message.trimEnd().split("\n");
  return { first, rest: rest.join("\n"), more: rest.length };
};

export const foldLabel = ({ rest, more }, open) => {
  const lines = `${more} ${more === 1 ? "LINE" : "LINES"}`;
  if (rest.includes("Traceback (most recent call last):")) {
    return open ? "HIDE TRACEBACK" : `TRACEBACK, ${lines}`;
  }
  return open ? `HIDE ${lines}` : `${more} MORE ${more === 1 ? "LINE" : "LINES"}`;
};

// Every container Remuxarr scans (MEDIA_EXTENSIONS in probe.py, which
// tests/test_application_log.py compares this with), and the subtitles that
// sit beside them.
const MEDIA = ["mkv", "mp4", "avi", "mov", "m4v", "ts", "m2ts", "wmv", "flv", "webm"];
const SUBTITLES = ["srt", "ass", "ssa", "sub", "idx", "sup", "smi", "vtt"];

/* A file's full path: from a slash that starts one (not the one in "1/2", nor
 * one with a space after it) to the first extension that ends one. Names have
 * spaces in them, so a space ends nothing unless another path starts after it.
 * One that runs on to another slash is in a folder's name, not the file's:
 * release names have them, as in "/films/Film.2019.TS-GRP/Film.2019.TS.mkv". */
const PATH = new RegExp(
  String.raw`(^|[^\w/])(/[^\s/](?:[^\n→ ]| (?!/))*?\.(?:${[...MEDIA, ...SUBTITLES].join("|")}))(?!\w|[\w.\-()[\]]*/)`,
  "gi",
);

/* `text` in pieces, in order, those that are a file's folder marked, so the
 * row can dim them and leave the file's own name to stand out. */
export const pathPieces = (text) => {
  const pieces = [];
  const put = (piece, folder = false) => { if (piece) pieces.push({ text: piece, folder }); };
  let from = 0;
  for (const match of text.matchAll(PATH)) {
    const start = match.index + match[1].length;
    const name = match[2].lastIndexOf("/") + 1;
    put(text.slice(from, start));
    put(match[2].slice(0, name), true);
    from = start + name;
  }
  put(text.slice(from));
  return pieces;
};
