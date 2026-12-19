/**
 * saveText — the clipboard, and files.
 *
 * Remuxarr is mostly opened at http:// and an address on the LAN, where the
 * browser has no navigator.clipboard at all. A copy that only used it would
 * work on the developer's localhost and for hardly anyone else, so both ways
 * are pinned, and which is tried when. That both really copy, and the file
 * really downloads, was checked in Chromium at both kinds of address: jsdom
 * does neither.
 *
 * Verified by mutation, 4 applied, 4 killed: the second way to copy never
 * tried, its field left on the page, the focus not given back, and a
 * download's address let go at once.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { copyText, downloadText } from "../saveText";

const offer = (clipboard) =>
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: clipboard });

// jsdom's Blob has no text().
const textOf = (blob) => new Promise((resolve) => {
  const reader = new FileReader();
  reader.onload = () => resolve(reader.result);
  reader.readAsText(blob);
});

let copiedFromField;

beforeEach(() => {
  copiedFromField = null;
  // jsdom has no execCommand. This one copies what is selected, as it would.
  document.execCommand = vi.fn((command) => {
    const field = document.activeElement;
    if (command === "copy") copiedFromField = field.value.slice(field.selectionStart, field.selectionEnd);
    return true;
  });
});
afterEach(() => {
  delete navigator.clipboard;
  delete document.execCommand;
  vi.useRealTimers();
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("copyText", () => {
  it("uses the clipboard where the browser has one", async () => {
    const writeText = vi.fn(async () => {});
    offer({ writeText });

    expect(await copyText("a\nb")).toBe(true);

    expect(writeText).toHaveBeenCalledWith("a\nb");
    expect(document.execCommand).not.toHaveBeenCalled();
  });

  it("copies from a field where it has none, and leaves the page as it was", async () => {
    document.body.innerHTML = "<button>COPY</button>";
    const button = document.querySelector("button");
    button.focus();

    expect(await copyText("a\nb")).toBe(true);

    expect(copiedFromField).toBe("a\nb");
    expect(document.querySelector("textarea")).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it("copies from a field when the clipboard refuses", async () => {
    offer({ writeText: async () => { throw new DOMException("denied", "NotAllowedError"); } });

    expect(await copyText("a")).toBe(true);
    expect(copiedFromField).toBe("a");
  });

  it("says so when neither works", async () => {
    document.execCommand = vi.fn(() => false);
    expect(await copyText("a")).toBe(false);

    document.execCommand = vi.fn(() => { throw new Error("not supported"); });
    expect(await copyText("a")).toBe(false);
    expect(document.querySelector("textarea")).toBeNull();
  });
});

describe("downloadText", () => {
  it("offers the text under its name, and keeps its address long enough to be fetched", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    const blobs = [];
    URL.createObjectURL = vi.fn((blob) => { blobs.push(blob); return "blob:one"; });
    URL.revokeObjectURL = vi.fn();
    const clicked = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function click() { clicked.push([this.href, this.download]); });

    downloadText("log.txt", "a → b\n");

    expect(clicked).toEqual([["blob:one", "log.txt"]]);
    expect(await textOf(blobs[0])).toBe("a → b\n");

    vi.advanceTimersByTime(10_000);
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    vi.advanceTimersByTime(60_000);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:one");
    delete URL.createObjectURL;
    delete URL.revokeObjectURL;
  });
});
