/* ═══════════════════════════════════════════════════════════════════════════
 * SAVE TEXT
 * Getting text out of the page: onto the clipboard, or into a file.
 ═══════════════════════════════════════════════════════════════════════════ */

/* Put `text` on the clipboard. Resolves to whether it got there.
 *
 * Browsers offer navigator.clipboard only to pages they consider secure, and
 * Remuxarr is mostly opened at http:// and an address on the LAN, which is not
 * one: it is missing there. The older way, selecting the text in a field and
 * asking for a copy, still works (both checked in Chromium). It is also what
 * is left when the newer one refuses. */
export const copyText = async (text) => {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return copyFromField(text);
  }
};

const copyFromField = (text) => {
  const focused = document.activeElement;
  const field = document.createElement("textarea");
  field.value = text;
  // Read-only, so a phone does not bring its keyboard up, and fixed, so
  // selecting it does not scroll the page to wherever it was put.
  field.readOnly = true;
  Object.assign(field.style, { position: "fixed", top: "0", left: "0", opacity: "0" });
  document.body.appendChild(field);
  // What is copied is the selection in the field with the focus. select() alone
  // was enough in Chromium, but nothing says it moves the focus.
  field.focus({ preventScroll: true });
  field.select();
  field.setSelectionRange(0, text.length);
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    field.remove();
    focused?.focus?.({ preventScroll: true });
  }
};

// How long a finished download's address is kept for. Safari on an iPhone has
// been reported to fail a download whose address went at once (WebKit bug
// 211234); it could not be tried here.
const KEEP_MS = 60_000;

/** Offer `text` as a file called `name`. */
export const downloadText = (name, text) => {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), KEEP_MS);
};
