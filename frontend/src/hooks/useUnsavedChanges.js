import { useEffect } from "react";

/* ═══════════════════════════════════════════════════════════════════════════
 *  useUnsavedChanges
 *  For a page that holds something the reader would lose by leaving it: the
 *  Settings page's edits, and the Review page's answers not applied yet.
 *
 *  dirty          whether there is anything to lose right now
 *  onDirtyChange  told when that changes, and that it is false once the page
 *                 has gone. App asks before leaving a page that said true,
 *                 by a nav tab or by Back (its navigation guard), and has no
 *                 other way to know that the page has been left.
 *
 *  A refresh or a closed tab unloads the document, which App's guard does not
 *  see, so the browser is asked to warn then. It shows words of its own.
 ═══════════════════════════════════════════════════════════════════════════ */
export function useUnsavedChanges(dirty, onDirtyChange) {
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
}
