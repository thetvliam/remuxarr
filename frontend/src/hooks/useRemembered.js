import { useCallback, useState } from "react";

/* ═══════════════════════════════════════════════════════════════════════════
 *  useRemembered
 *  A piece of state kept in this browser, for a preference that is the
 *  reader's and not the server's: the log viewer's text size and wrapping.
 *  Returns [value, set], as useState does.
 *
 *  key    what localStorage has it under
 *  parse  turns the stored text into a value, or undefined when it is not one
 *         (left by another version, or edited by hand)
 *  otherwise  the value when nothing usable is stored
 *
 *  A browser can refuse storage altogether, by throwing. The value then lasts
 *  as long as the page does.
 ═══════════════════════════════════════════════════════════════════════════ */
export function useRemembered(key, parse, otherwise) {
  const [value, setValue] = useState(() => {
    try {
      const stored = localStorage.getItem(key);
      return (stored === null ? undefined : parse(stored)) ?? otherwise;
    } catch {
      return otherwise;
    }
  });

  const set = useCallback((next) => {
    setValue(next);
    try { localStorage.setItem(key, String(next)); } catch { /* lasts until a reload */ }
  }, [key]);

  return [value, set];
}
