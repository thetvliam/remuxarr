import { useEffect, useRef } from "react";

/* ═══════════════════════════════════════════════════════════════════════════
 *  useOverlay
 *  What a part of a page needs while it covers the rest of it: the log
 *  viewer's full screen, and the options panel that opens over that.
 *
 *  open     whether it is
 *  onClose  asks for it to be closed: Escape, or the browser's Back
 *  rootRef  the element the keyboard's focus stays inside
 *  onTop    false while another overlay is open over it, which then has the
 *           keyboard. Back needs no telling: it closes the last one opened.
 *
 *  Back works by history entries, one for each overlay, at the page's own
 *  address. Each entry's state has how many overlays deep it is, and one that
 *  is deeper than the entry arrived at closes. Closed any other way, an
 *  overlay takes its entry with it, or the next Back would do nothing that
 *  anyone could see.
 *
 *  The depth and not a name, because the browser's Forward arrives at an entry
 *  like these with nothing open. One opened from there found its own name in
 *  the entry Back went to, and stayed.
 *
 *  useRouting hears the same events and needs no telling either: every entry
 *  here names the page it was already on, so it neither moves nor asks about
 *  unsaved settings.
 ═══════════════════════════════════════════════════════════════════════════ */
const depthOf = (state) => state?.overlays ?? 0;

const FOCUSABLE = ["button", "[href]", "input", "select", "textarea", "[tabindex]"]
  .map(kind => `${kind}:not(:disabled):not([tabindex="-1"])`).join(",");

export function useOverlay({ open, onClose, rootRef, onTop = true }) {
  // Read when needed, so that a new function at every render does not set
  // everything below up again.
  const onCloseRef = useRef(onClose);
  useEffect(() => { onCloseRef.current = onClose; });

  useEffect(() => {
    if (!open) return;
    const { state } = window.history;
    const depth = depthOf(state) + 1;
    window.history.pushState({ ...state, overlays: depth }, "", window.location.href);
    const onPop = (e) => { if (depthOf(e.state) < depth) onCloseRef.current(); };
    window.addEventListener("popstate", onPop);
    return () => {
      window.removeEventListener("popstate", onPop);
      // Gone already when it was Back that closed it.
      if (depthOf(window.history.state) >= depth) window.history.back();
    };
  }, [open]);

  useEffect(() => {
    if (!open || !onTop) return;
    const onKey = (e) => {
      if (e.key === "Escape") { onCloseRef.current(); return; }
      if (e.key !== "Tab") return;
      const inside = [...rootRef.current.querySelectorAll(FOCUSABLE)];
      const first = inside[0], last = inside.at(-1), at = document.activeElement;
      // From outside too: a button that goes when it is clicked leaves the
      // focus on the page itself.
      const outside = !rootRef.current.contains(at);
      if (e.shiftKey ? at === first || outside : at === last || outside) {
        e.preventDefault();
        (e.shiftKey ? last : first)?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onTop, rootRef]);
}
