/**
 * logLines — what the log viewer reads out of a record's text.
 *
 * The messages are made up in the shape of ones the app writes. The same rules
 * were run over the real log of a scan of the test library (tools/testlib).
 *
 * The mock-up these rules started from marked .mkv, .mp4 and .srt files only,
 * and took everything from the first slash it saw to the last: 137 of the 150
 * file names in that run's log came out right, and all 150 do now.
 *
 * Verified by mutation, 14 applied, 14 killed:
 *
 *   • the lines folded counted with the first
 *   • a traceback not named as one
 *   • the mock-up's pattern
 *   • the folder taken as part of the name
 *   • a library named by the last part of its module
 *   • a new path not ending the one before it
 *   • an extension in a folder's name ending the path, always, and only where
 *     a dash or bracket follows it
 *   • part of a longer extension taken for one
 *   • a path starting at any slash
 *   • extensions in lower case only
 *   • a last newline folding an empty line
 *   • a container left out (tests/test_application_log.py catches it too)
 *   • a line from after a restart taken for the one with its number
 *
 * The last was caught already, by LogViewer.place.test.jsx. The two for an
 * extension in a folder's name and the one for part of a longer one came with
 * a change to the pattern, after these tests, so nothing was run before them.
 * The other ten had passed the tests there were before.
 *
 * Jobs, search and the text to copy, 7 applied, 7 killed, all 7 having passed
 * the tests there were before:
 *
 *   • a job found by the start of its number
 *   • an AC3 Forge job taken for the queue's job with its number
 *   • a capital Job taken for one anywhere in a message
 *   • a temporary file's name made a link
 *   • punctuation in a search taken as a pattern
 *   • a search minding capitals
 *   • nothing marked in a message
 */
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import {
  foldLabel, hitParts, keepKnown, linePieces, logText, pathPieces, searchFor, sourceName, splitMessage,
} from "../logLines";

/** The pieces as one string, the folders in braces. */
const marked = (text) =>
  pathPieces(text).map(p => (p.folder ? `{${p.text}}` : p.text)).join("");

describe("pathPieces", () => {
  it.each([
    ["Job 3: FFmpeg success → /media/TV/Season 01/Show - S01E01.mp4 (0.3 MB)",
      "Job 3: FFmpeg success → {/media/TV/Season 01/}Show - S01E01.mp4 (0.3 MB)"],
    ["Job 3: subtitle extracted → /media/x/Film.en.srt",
      "Job 3: subtitle extracted → {/media/x/}Film.en.srt"],
    ["(path=/media/x/17 - old.AVI)", "(path={/media/x/}17 - old.AVI)"],
    ["Job 3: removed original after container change: /media/x/20 - bluray.m2ts",
      "Job 3: removed original after container change: {/media/x/}20 - bluray.m2ts"],
  ])("marks the folder in %s", (text, expected) => {
    expect(marked(text)).toBe(expected);
  });

  it("marks each of two paths, with words between them or none", () => {
    expect(marked("moved /a/one.mkv to /b/two.mkv")).toBe("moved {/a/}one.mkv to {/b/}two.mkv");
    expect(marked("/a/one.mkv → /b/one.mp4")).toBe("{/a/}one.mkv → {/b/}one.mp4");
  });

  it("does not take the words between a name and the next path for a folder", () => {
    expect(marked("ffprobe failed for /m/26 - empty.mkv: /m/26 - empty.mkv: End of file"))
      .toBe("ffprobe failed for {/m/}26 - empty.mkv: {/m/}26 - empty.mkv: End of file");
    expect(marked("no /media/films here, for /media/x/film.mkv"))
      .toBe("no /media/films here, for {/media/x/}film.mkv");
  });

  it("does not start at a slash inside a word, or with a space after it", () => {
    expect(marked("extraction 1/1 of /media/x.mkv")).toBe("extraction 1/1 of {/media/}x.mkv");
    expect(marked("remux / convert: film.mkv")).toBe("remux / convert: film.mkv");
  });

  it("goes past an extension in a folder's name, as release names have", () => {
    expect(marked("/media/film.mkv/film.mp4")).toBe("{/media/film.mkv/}film.mp4");
    expect(marked("/m/Film.2019.TS.1080p/Film.2019.TS.1080p.mkv"))
      .toBe("{/m/Film.2019.TS.1080p/}Film.2019.TS.1080p.mkv");
    expect(marked("/m/Film.2019.TS-GRP/Film.2019.TS-GRP.mkv"))
      .toBe("{/m/Film.2019.TS-GRP/}Film.2019.TS-GRP.mkv");
  });

  it("needs the whole of an extension", () => {
    expect(marked("read /m/notes.tsx and went on")).toBe("read /m/notes.tsx and went on");
  });

  it("leaves a message with no file in it whole", () => {
    expect(pathPieces("Job 2 → success")).toEqual([{ text: "Job 2 → success", folder: false }]);
  });
});

/** The links in a message, as [text, what a click searches for]. */
const links = (message) => linePieces(message, null).filter(p => p.job)
  .map(p => [p.parts.map(part => part.text).join(""), p.job]);

describe("the jobs a message names", () => {
  it.each([
    ["Job 3 → success", [["Job 3", "job 3"]]],
    ["Worker picked up job 3", [["job 3", "job 3"]]],
    ["[DRY RUN] Job 3: would have run", [["Job 3", "job 3"]]],
    ["Queued [3] Film.mkv — Convert MKV → MP4", [["Queued [3]", "job 3"]]],
    ["Forge job 3 → success", [["Forge job 3", "forge job 3"]]],
    ["Could not mark forge job 3 failed", [["forge job 3", "forge job 3"]]],
  ])("finds the one in %s", (message, expected) => {
    expect(links(message)).toEqual(expected);
  });

  it("does not make one of a film's name, a count or a list", () => {
    expect(links("Removed /media/The Italian Job 2.mkv")).toEqual([]);
    expect(links("Scanning The Italian Job 2.mkv")).toEqual([]);
    expect(links("2 job(s) still running")).toEqual([]);
    expect(links("languages [3] and Queued [3]")).toEqual([]);
  });

  it("does not link a temporary file, which is the end of a path", () => {
    expect(links("ffmpeg -f mp4 /tmp/job_3.remuxarr_tmp")).toEqual([]);
  });
});

describe("searchFor", () => {
  const found = (query, messages) => {
    const search = searchFor(query);
    return messages.filter(message => search.matches({ message, module: "app.core.worker" }));
  };

  it("is nothing for an empty box", () => {
    expect(searchFor("")).toBeNull();
    expect(searchFor("   ")).toBeNull();
  });

  it("finds a job by its whole number, however the line names it", () => {
    const named = [
      "Job 3 → success", "Worker picked up job 3", "Queued [3] Film.mkv",
      "FFmpeg command:\n  ffmpeg -f mp4 /tmp/job_3.remuxarr_tmp",
      "FFmpeg command:\n  ffmpeg -f srt /tmp/job_3_srt_2.remuxarr_tmp",
    ];
    const others = [
      "Job 30 → success", "Queued [30] Film.mkv", "/tmp/job_30.remuxarr_tmp", "Job 13 → success",
      "Forge job 3 → success", "/tmp/forge_3.forge_tmp", "The Italian Job 3.mkv",
    ];
    expect(found("job 3", [...named, ...others])).toEqual(named);
    expect(found(" JOB 3 ", [...named, ...others])).toEqual(named);
  });

  it("finds an AC3 Forge job apart from the queue's job with its number", () => {
    const named = ["Forge job 3 → success", "Marked forge job 3", "/tmp/forge_3.forge_tmp"];
    expect(found("forge job 3", [...named, "Job 3 → success", "Forge job 31"])).toEqual(named);
  });

  it("takes anything else as plain text, punctuation and all", () => {
    expect(found("(0.3 mb)", ["x.mp4 (0.3 MB)", "x.mp4 (0a3 MB)"])).toEqual(["x.mp4 (0.3 MB)"]);
    expect(found("[aac", ["[aac @ 0x1] bad", "aac"])).toEqual(["[aac @ 0x1] bad"]);
    expect(found("job", ["Job 3 → success", "The Italian Job"])).toHaveLength(2);
  });

  it("searches the source by the name shown, not the module's", () => {
    const search = searchFor("core");
    expect(search.matches({ message: "x", module: "app.core.worker" })).toBe(false);
    expect(searchFor("work").matches({ message: "x", module: "app.core.worker" })).toBe(true);
    expect(hitParts("worker", searchFor("work"))).toEqual([
      { text: "work", hit: true }, { text: "er", hit: false },
    ]);
  });
});

describe("linePieces", () => {
  it("marks what was found across folders, names and links without losing a letter", () => {
    const message = "Job 3: moved /media/job/film.mkv";
    const pieces = linePieces(message, searchFor("job"));

    expect(pieces.flatMap(p => p.parts.map(part => part.text)).join("")).toBe(message);
    expect(pieces.map(p => [p.parts, p.folder, p.job])).toEqual([
      [[{ text: "Job", hit: true }, { text: " 3", hit: false }], false, "job 3"],
      [[{ text: ": moved ", hit: false }], false, undefined],
      [[{ text: "/media/", hit: false }, { text: "job", hit: true }, { text: "/", hit: false }], true, undefined],
      [[{ text: "film.mkv", hit: false }], false, undefined],
    ]);
  });

  it("marks a match that runs from a folder into the name", () => {
    const pieces = linePieces("/media/film.mkv", searchFor("a/film"));
    expect(pieces.map(p => p.parts.filter(part => part.hit).map(part => part.text))).toEqual([["a/"], ["film"]]);
  });
});

describe("logText", () => {
  const ORIGINAL_TZ = process.env.TZ;
  beforeAll(() => { process.env.TZ = "America/New_York"; });
  afterAll(() => {
    if (ORIGINAL_TZ === undefined) delete process.env.TZ;
    else process.env.TZ = ORIGINAL_TZ;
  });

  it("is what docker logs has, with the reader's date and time and every line", () => {
    expect(logText([
      { ts: "2026-12-16T03:04:05.000100+00:00", level: "INFO", module: "app.main", message: "started\n" },
      { ts: "2026-12-16T18:00:00.000100+00:00", level: "CRITICAL", module: "uvicorn.error", message: "a\n  b" },
    ])).toBe(
      "2026-12-15 22:04:05 | INFO     | app.main | started\n"
      + "2026-12-16 13:00:00 | CRITICAL | uvicorn.error | a\n  b\n");
  });
});

describe("splitMessage and foldLabel", () => {
  it("folds nothing in a message of one line, even one that ends with a newline", () => {
    expect(splitMessage("Job 2 → success\n")).toEqual({ first: "Job 2 → success", rest: "", more: 0 });
  });

  it("counts the lines that are folded, not the first", () => {
    const one = splitMessage("FFmpeg command:\n  ffmpeg -i /media/x.mkv");
    expect(one.first).toBe("FFmpeg command:");
    expect(one.rest).toBe("  ffmpeg -i /media/x.mkv");
    expect(foldLabel(one, false)).toBe("1 MORE LINE");
    expect(foldLabel(one, true)).toBe("HIDE 1 LINE");

    const three = splitMessage("FFmpeg failed (rc=183):\na\nb\nc");
    expect(foldLabel(three, false)).toBe("3 MORE LINES");
    expect(foldLabel(three, true)).toBe("HIDE 3 LINES");
  });

  it("says when what is folded is a traceback", () => {
    const failed = splitMessage(
      "FFmpeg raised an exception for job 4\nTraceback (most recent call last):\n  File \"x.py\"\nOSError: full");
    expect(foldLabel(failed, false)).toBe("TRACEBACK, 3 LINES");
    expect(foldLabel(failed, true)).toBe("HIDE TRACEBACK");
  });
});

describe("sourceName", () => {
  it.each([
    ["app.core.worker", "worker"],
    ["app.api.routes.webhooks", "webhooks"],
    ["app.main", "main"],
    ["uvicorn.error", "uvicorn"],
    ["root", "root"],
  ])("shortens %s to %s", (module, short) => {
    expect(sourceName(module)).toBe(short);
  });
});

describe("keepKnown", () => {
  it("keeps the object a line already had, and takes new lines as they come", () => {
    const had = [{ id: 1, ts: "a" }, { id: 2, ts: "b" }];
    const now = [{ id: 2, ts: "b" }, { id: 3, ts: "c" }];

    const kept = keepKnown(had, now);

    expect(kept[0]).toBe(had[1]);
    expect(kept[1]).toBe(now[1]);
    expect(kept).toHaveLength(2);
  });

  it("does not take a line from after a restart for the one with its number", () => {
    const now = [{ id: 1, ts: "later" }];
    expect(keepKnown([{ id: 1, ts: "a" }], now)[0]).toBe(now[0]);
  });
});
