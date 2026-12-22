import { useEffect, useId, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useTheme, alpha, ALPHA, LAYER } from "../../theme";
import { keepEntry, languageOf, searchLanguages, typedEntry } from "./languageKeep";

/* A search of the languages a schema entry's choices name, with the list it
 * controls: a combobox, as the ARIA pattern has it.
 *
 * Used two ways, told apart by `selected`:
 *
 *   - left out, it adds to a list (LanguageKeepInput): a pick empties the
 *     search and leaves it open for the next one, `added` marks what is there
 *     already, and a code with a region (es-AR) can be typed;
 *   - given, it holds one language (LanguageSelect): closed, the box shows
 *     that language's name and code, and a pick closes it. Focus leaving
 *     takes what was typed if it can mean one language only. Anything else
 *     stays in the box with the reason, and onUnclear says so, for a button
 *     that would act on the language set: the click that presses it is also
 *     what takes focus from the box, so typing "fre" and pressing SET
 *     LANGUAGE sent English while typed text was dropped here. One plain
 *     code only: neither place that uses it can take a region.
 *
 * A code the list has no name for (fil, und) is offered as typed. That is
 * also what is left when the list could not be loaded: any three-letter code
 * can still be given, and the backend puts it in the form it saves. */

const LIST_WIDTH = 220;

const severalMatch = (text) =>
  `"${text}" could be more than one language: pick one from the list`;

const notACode = (text, single) => (single
  ? `"${text}" is not a language code (eng, fre, jpn), and a region cannot be set here`
  : `"${text}" is not a language code (eng, fre, jpn) or one with a region or `
    + "script (es-419, pt-BR, zh-Hans)");

export const LanguageSearch = ({
  index, onPick, onUnclear, selected, added, inputLabel, listLabel, placeholder, onFocus,
}) => {
  const { palette, type, space, radius, surface } = useTheme();
  const single = selected !== undefined;
  const nameOf = (code) => index.byCode.get(code)?.name ?? code;
  const id = useId();

  const [query, setQuery] = useState("");
  const [listOpen, setListOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [error, setError] = useState("");
  const inputRef = useRef(null);
  const listRef = useRef(null);

  const found = searchLanguages(query, index).map(l => ({ code: l.code, name: l.name }));
  const typedCode = typedEntry(query, index);
  const typed = single && typedCode?.includes("-") ? null : typedCode;
  // With nothing typed, the language set is first, whichever it is: it is
  // the option Enter picks, so opening the list and pressing Enter changes
  // nothing.
  const listed = single && selected && !query.trim()
    ? [{ code: selected, name: nameOf(selected) }, ...found.filter(o => o.code !== selected)]
    : found;
  const options = [
    ...listed.map(o => ({
      ...o, note: added?.has(o.code) ? "added" : (single && o.code === selected ? "selected" : ""),
    })),
    ...(typed ? [{ code: typed, name: nameOf(languageOf(typed, index)), note: "as typed", typed: true }] : []),
  ];
  const optionId = (i) => `${id}-option-${i}`;
  const current = Math.min(active, options.length - 1);

  // The language the text means, if it can be one only: its code or name, or
  // the last option left. A code the list has no name for counts only as the
  // last one: "jap" has the shape of a code, and Japanese is listed above it.
  const text = query.trim();
  const meant = !text ? null
    : options.length === 1 ? options[0]
    : options.find(o => !o.typed && (o.code === keepEntry(text, index)
                                     || o.name.toLowerCase() === text.toLowerCase()));
  const unclear = single && text !== "" && !meant;
  useEffect(() => { onUnclear?.(unclear); }, [unclear, onUnclear]);

  useEffect(() => {
    if (!listOpen || current < 0) return;
    listRef.current?.querySelector(`[id="${optionId(current)}"]`)
      ?.scrollIntoView?.({ block: "nearest" });
  });

  // The whole list, once, as it opens: on the Review page the box can be at
  // the bottom of the window, and the list opened below its edge.
  useEffect(() => {
    if (listOpen) listRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [listOpen]);

  // Closed with focus still in it, the box holds the language's name as
  // text. Selected, so that typing starts a search instead of adding to it.
  useEffect(() => {
    if (single && !listOpen && document.activeElement === inputRef.current) {
      inputRef.current.select();
    }
  }, [single, listOpen]);

  const reset = () => { setQuery(""); setActive(0); setError(""); };

  const pick = (option) => {
    onPick(option.code);
    reset();
    if (single) setListOpen(false);
  };

  const onLeave = () => {
    setListOpen(false);
    if (!single) return;
    if (unclear) {
      // Kept in the box, which keeps the button greyed. Dropped here, the
      // text enabled it again between a click's press and its release, and
      // the click went through (measured in Chromium).
      setError(options.length ? severalMatch(text) : notACode(text, single));
      return;
    }
    if (meant) onPick(meant.code);
    reset();
  };

  const onKey = (e) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setListOpen(true);
      if (listOpen || !single) setActive(Math.min(current + 1, options.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive(Math.max(current - 1, 0));
    } else if (e.key === "Enter") {
      // Enter must not submit an enclosing form, as in TagInput.
      e.preventDefault();
      if (single && !listOpen) setListOpen(true);
      else if (options[current]) pick(options[current]);
      else if (text) setError(notACode(text, single));
    } else if (e.key === "Tab" && listOpen) {
      // Closed before the browser moves focus. With a list long enough to
      // scroll open, Tab left focus on nothing and had to be pressed again;
      // with a short one it went on (Chromium 158, every language box in
      // Settings). The list is where it was going: tabIndex -1 on the list
      // stopped it too, but then a click on its scrollbar took focus and
      // closed it. flushSync, as a state change alone was in place before
      // focus moved only because React happened to draw it first.
      flushSync(() => setListOpen(false));
    } else if (e.key === "Escape") {
      if (listOpen) setListOpen(false);
      if (single || !listOpen) reset();
    }
  };

  const showing = single && !listOpen && selected && !unclear ? selected : null;
  const codeShown = showing !== null && nameOf(showing) !== showing;

  return (
    <>
    <div style={{ position: "relative" }}>
    <input
    ref={inputRef}
    role="combobox"
    aria-label={inputLabel}
    aria-expanded={listOpen}
    aria-controls={`${id}-list`}
    aria-autocomplete="list"
    aria-activedescendant={listOpen && current >= 0 ? optionId(current) : undefined}
    value={showing !== null ? nameOf(showing) : query}
    placeholder={single && selected ? nameOf(selected) : placeholder}
    onChange={e => { setQuery(e.target.value); setActive(0); setListOpen(true); setError(""); }}
    onFocus={() => { setListOpen(true); onFocus?.(); }}
    // A click in a box that already has focus, closed by a pick or Escape.
    onMouseDown={() => setListOpen(true)}
    onBlur={onLeave}
    onKeyDown={onKey}
    style={{
      width: "100%",
      boxSizing: "border-box",
      // The height of the buttons and dropdowns the single box sits among;
      // a keep list's search sits under its chips. Room on the right for
      // the code shown there.
      padding: single
        ? `${space.xs}px ${codeShown ? space.huge + space.sm : space.sm}px ${space.xs}px ${space.sm}px`
        : `${space.xxs}px ${space.sm}px`,
      background: palette.bg,
      border: `1px solid ${palette.border}`,
      borderRadius: radius.sm,
      color: palette.text,
      fontFamily: type.family,
      fontSize: type.size.md,
      textOverflow: "ellipsis",
    }}
    />
    {codeShown && (
      <span
      style={{
        position: "absolute",
        top: 0,
        bottom: 0,
        right: space.sm,
        display: "flex",
        alignItems: "center",
        pointerEvents: "none",
        color: palette.blue,
        fontSize: type.size.sm,
      }}
      >
      {showing}
      </span>
    )}
    {listOpen && (
      <div
      ref={listRef}
      id={`${id}-list`}
      role="listbox"
      aria-label={listLabel}
      style={{
        position: "absolute",
        top: "100%",
        left: 0,
        width: LIST_WIDTH,
        boxSizing: "border-box",
        maxHeight: 220,
        overflowY: "auto",
        zIndex: LAYER.popover,
        padding: `${space.hair}px 0`,
        background: palette.card,
        border: `1px solid ${palette.border}`,
        borderRadius: radius.sm,
        boxShadow: surface.drawerShadow,
      }}
      >
      {options.map((option, i) => (
        <div
        key={`${option.code}${option.typed ? "-typed" : ""}`}
        id={optionId(i)}
        role="option"
        aria-selected={i === current}
        // mousedown, not click: a click lands after the input's blur has
        // closed the list.
        onMouseDown={e => {
          e.preventDefault();
          // At once, so that the blur below finds the search empty: it took
          // the text still there over the option clicked ("nd" is North
          // Ndebele's code, with South Ndebele clicked).
          flushSync(() => pick(option));
          // Done with, where one is picked: leaving focus in it would keep a
          // phone's keyboard up. A keep list may be getting more.
          if (single) inputRef.current?.blur();
        }}
        onMouseEnter={() => setActive(i)}
        style={{
          display: "flex",
          alignItems: "center",
          gap: space.xs,
          padding: `${space.xxs}px ${space.sm}px`,
          background: i === current ? alpha(palette.text, ALPHA.trace) : "transparent",
          color: option.note === "added" ? palette.muted : palette.text,
          fontSize: type.size.md,
          cursor: "pointer",
        }}
        >
        <span style={{ flex: 1, minWidth: 0, overflowWrap: "anywhere" }}>{option.name}</span>
        {option.note && (
          <span style={{ color: palette.muted, fontSize: type.size.sm }}>{option.note}</span>
        )}
        {/* A code the list has no name for (fil) is its own name. */}
        {option.name !== option.code && (
          <span style={{ color: option.code.includes("-") ? palette.violet : palette.blue, fontSize: type.size.sm }}>
          {option.code}
          </span>
        )}
        </div>
      ))}
      {options.length === 0 && (
        <div style={{ padding: `${space.xs}px ${space.sm}px`, color: palette.muted, fontSize: type.size.md }}>
        No language matches "{query.trim()}"
        </div>
      )}
      </div>
    )}
    </div>
    {error && (
      <div
      role="alert"
      // It quotes what was typed, and on the Review page has 160px: a long
      // word ran out of it and under the button beside it.
      style={{ marginTop: space.xxs, color: palette.red, fontSize: type.size.sm, overflowWrap: "anywhere" }}
      >
      {error}
      </div>
    )}
    </>
  );
};
