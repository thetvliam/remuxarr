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
 */
import { describe, expect, it } from "vitest";

import { foldLabel, keepKnown, pathPieces, sourceName, splitMessage } from "../logLines";

/** The pieces as one string, the folders in braces. */
const marked = (text) =>
  pathPieces(text).map(p => (p.folder ? `{${p.text}}` : p.text)).join("");

describe("pathPieces", () => {
  it.each([
    ["FFmpeg success → /media/TV/Season 01/Show - S01E01.mp4 (0.3 MB)",
      "FFmpeg success → {/media/TV/Season 01/}Show - S01E01.mp4 (0.3 MB)"],
    ["Subtitle extracted → /media/x/Film.en.srt", "Subtitle extracted → {/media/x/}Film.en.srt"],
    ["(path=/media/x/17 - old.AVI)", "(path={/media/x/}17 - old.AVI)"],
    ["Removed original: /media/x/20 - bluray.m2ts", "Removed original: {/media/x/}20 - bluray.m2ts"],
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
