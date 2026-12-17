/* ═══════════════════════════════════════════════════════════════════════════
 * LOG LINES
 * What the log viewer works out from a record's text alone: which line it is,
 * the short name of what wrote it, where its message folds, which parts of it
 * are folders, which job it names, and whether a search finds it. No React and
 * no theme, so each rule can be tested by itself.
 ═══════════════════════════════════════════════════════════════════════════ */
import { fmtStamp, toUtcDate } from "../../utils";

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

/* ── Jobs ─────────────────────────────────────────────────────────────────── */

/* Every way a message names a job. "Job 3" opens one ("[DRY RUN] " can come
 * first), "job 3" is inside one, the scan's "Queued [3]" is the same number,
 * and FFmpeg's command has it in the name of the file it writes to. A capital
 * further in is not one: it would make a job of "The Italian Job 2.mkv".
 *
 * AC3 Forge numbers its own, so "Forge job 3" is another job altogether. */
const JOB = new RegExp([
  String.raw`\b[Ff]orge job (\d+)\b`,
  String.raw`\bforge_(\d+)(?=\.)`,
  String.raw`(^|\] )Job (\d+)\b`,
  String.raw`\bjob (\d+)\b`,
  String.raw`^Queued \[(\d+)\]`,
  String.raw`\bjob_(\d+)(?=[._])`,
].join("|"), "g");

/* Where `text` names a job, in order: [{ start, end, job, temp }], `job` being
 * what to search for to find the rest of its lines, and `temp` true for the
 * name of a temporary file. */
const jobsIn = (text) => [...text.matchAll(JOB)].map((m) => {
  const [whole, forge, forgeTemp, before = "", opening, inside, queued, temp] = m;
  return {
    start: m.index + before.length,
    end: m.index + whole.length,
    job: forge ?? forgeTemp
      ? `forge job ${forge ?? forgeTemp}`
      : `job ${opening ?? inside ?? queued ?? temp}`,
    temp: (forgeTemp ?? temp) !== undefined,
  };
});

/* ── Search ───────────────────────────────────────────────────────────────── */

/* What a search box's text looks for, or null when it is empty.
 *
 *   find(text)       where it is in a text: [{ start, end }]
 *   matches(record)  whether a line has it, in its message (the folded lines
 *                    too) or the name of its source as the viewer shows it
 *
 * The name of a job finds the lines that name that job, however they do. As
 * plain text, "job 3" found job 30 as well, and neither the line that queued
 * it nor its FFmpeg command. */
export const searchFor = (query) => {
  const text = query.trim().toLowerCase();
  if (!text) return null;
  if (/^(forge )?job \d+$/.test(text)) {
    const find = (s) => jobsIn(s).filter(({ job }) => job === text);
    return { find, matches: (r) => find(r.message).length > 0 };
  }
  const pattern = new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
  const find = (s) =>
    [...s.matchAll(pattern)].map(m => ({ start: m.index, end: m.index + m[0].length }));
  return {
    find,
    matches: (r) => find(r.message).length > 0 || find(sourceName(r.module)).length > 0,
  };
};

/* ── A line, in pieces ────────────────────────────────────────────────────── */

/* `from` to `to` cut at the edges of `marks`, which are in order: each part
 * with the mark it is inside, or none. */
const cut = (from, to, marks) => {
  const parts = [];
  let at = from;
  for (const mark of marks) {
    const start = Math.max(mark.start, at);
    const end = Math.min(mark.end, to);
    if (start >= end) continue;
    if (start > at) parts.push({ start: at, end: start });
    parts.push({ start, end, mark });
    at = end;
  }
  if (at < to) parts.push({ start: at, end: to });
  return parts;
};

/** `text` as [{ text, hit }], the parts `search` finds marked. */
export const hitParts = (text, search) =>
  cut(0, text.length, search?.find(text) ?? [])
    .map(({ start, end, mark }) => ({ text: text.slice(start, end), hit: !!mark }));

/* `text` as the row draws it: [{ folder, job, parts }], in order. `folder` as
 * pathPieces has it, `job` the search a click on the piece makes, if any, and
 * `parts` the piece's text as hitParts has it. */
export const linePieces = (text, search) => {
  const jobs = jobsIn(text).filter(({ temp }) => !temp);
  const hits = search?.find(text) ?? [];
  const pieces = [];
  let from = 0;
  for (const piece of pathPieces(text)) {
    const to = from + piece.text.length;
    for (const { start, end, mark } of cut(from, to, piece.folder ? [] : jobs)) {
      pieces.push({
        folder: piece.folder,
        job: mark?.job,
        parts: cut(start, end, hits)
          .map(part => ({ text: text.slice(part.start, part.end), hit: !!part.mark })),
      });
    }
    from = to;
  }
  return pieces;
};

/* ── Out of the page ──────────────────────────────────────────────────────── */

/* Lines as text to copy or save: in the shape `docker logs` has them, with the
 * date as well, and every message whole. */
export const logText = (records) => records
  .map(r => `${fmtStamp(r.ts)} | ${r.level.padEnd(8)} | ${r.module} | ${r.message.trimEnd()}\n`)
  .join("");
