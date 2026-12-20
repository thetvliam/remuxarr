import { Fragment, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTheme, alpha, ALPHA, LAYER } from "../../theme";
import {
  addLanguage, anyRegion, families, indexChoices, keepEntry, languageOf,
  regionsFor, removeLanguage, toggleRegion,
} from "./languageKeep";
import { LanguageSearch } from "./LanguageSearch";

/* Keep Audio and Subtitle Languages: one chip per language, picked from a
 * search of the languages the schema entry's choices name.
 *
 * A chip is a language's family (languageKeep.js): its plain code, which
 * keeps every track in it, or one or more regions, which keep only tracks
 * a Matroska file tags with them. The chip's ▾ chooses between the two.
 * The codes beside the name, and the "Saved as" line, are exactly what the
 * setting will hold, so nothing about the plain/regional difference is left
 * to the description.
 *
 * Any code the backend saves can still be typed: one the list does not
 * name (fil, und, es-AR) is offered as typed, and one that is not a code is
 * refused with the message a save would give.
 *
 * The region choices are native checkboxes in a panel rather than an ARIA
 * menu: Tab, Space and a screen reader work on them as they do everywhere
 * else, where a menu would need its own arrow-key handling. The search is
 * LanguageSearch.jsx, which Primary Language and the Review page use too. */

const WIDTH = 220;

/* Codes as a list that breaks only after a comma. A browser breaks at a
 * hyphen too, and in Chrome a long chip or "Saved as" line did, leaving
 * "zh-" on one line and "Hant-TW" on the next. `last` rides on the final
 * code so the ▾ never sits on a line of its own. */
const CodeList = ({ codes, last = null }) => codes.map((code, i) => (
  <Fragment key={code}>
  {i > 0 && " "}
  <span style={{ whiteSpace: "nowrap" }}>
  {code}{i < codes.length - 1 ? "," : last}
  </span>
  </Fragment>
));

export const LanguageKeepInput = ({ label, values, onChange, choices }) => {
  const { palette, type, space, radius, surface } = useTheme();
  const index = useMemo(() => indexChoices(choices), [choices]);
  const fams = families(values, index);
  const nameOf = (code) => index.byCode.get(code)?.name ?? code;
  const id = useId();

  const [menuFor, setMenuFor] = useState(null);
  const [other, setOther] = useState("");
  const [otherError, setOtherError] = useState("");
  const panelRef = useRef(null);
  const toggles = useRef(new Map());

  const closeMenu = (refocus) => {
    const language = menuFor;
    setMenuFor(null);
    setOther("");
    setOtherError("");
    if (refocus) toggles.current.get(language)?.focus();
  };

  // A click anywhere but the open panel or its own ▾ closes it. The ▾
  // toggles it itself; without the exception the two would fight.
  useEffect(() => {
    if (menuFor === null) return undefined;
    const onDown = (e) => {
      if (panelRef.current?.contains(e.target)) return;
      if (toggles.current.get(menuFor)?.contains(e.target)) return;
      setMenuFor(null);
      setOther("");
      setOtherError("");
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [menuFor]);

  const added = new Set(fams.map(f => f.language));

  const addOther = () => {
    const text = other.trim();
    if (!text) return;
    const language = menuFor;
    const subtag = index.byCode.get(language)?.two_letter ?? language;
    const code = text.includes("-") ? keepEntry(text, index) : keepEntry(`${subtag}-${text}`, index);
    if (!code || !code.includes("-") || languageOf(code, index) !== language) {
      setOtherError(`"${text}" is not a region (AR, 419) or script (Latn) for ${nameOf(language)}`);
      return;
    }
    const family = fams.find(f => f.language === language);
    if (!family?.codes.includes(code)) onChange(toggleRegion(values, language, code, index));
    setOther("");
    setOtherError("");
  };

  const chipColor = (family) => (family.codes.some(c => c.includes("-")) ? palette.violet : palette.blue);
  const popup = {
    position: "absolute",
    left: 0,
    width: WIDTH,
    boxSizing: "border-box",
    zIndex: LAYER.popover,
    background: palette.card,
    border: `1px solid ${palette.border}`,
    borderRadius: radius.sm,
    boxShadow: surface.drawerShadow,
  };
  const field = {
    padding: `${space.xxs}px ${space.sm}px`,
    background: palette.bg,
    border: `1px solid ${palette.border}`,
    borderRadius: radius.sm,
    color: palette.text,
    fontFamily: type.family,
    fontSize: type.size.md,
  };
  const menuFamily = fams.find(f => f.language === menuFor);

  return (
    <div style={{ width: WIDTH }}>
    <div style={{ position: "relative" }}>
    <div style={{ display: "flex", flexWrap: "wrap", gap: space.xxs, marginBottom: space.xs }}>
    {fams.map(family => {
      const color = chipColor(family);
      const name = nameOf(family.language);
      const open = menuFor === family.language;
      return (
        <span
        key={family.language}
        style={{
          display: "inline-flex",
          flexWrap: "wrap",
          alignItems: "center",
          gap: space.xxs,
          maxWidth: "100%",
          padding: `${space.hair}px ${space.hair}px ${space.hair}px ${space.sm}px`,
          background: alpha(color, ALPHA.low),
          border: `1px solid ${alpha(color, ALPHA.strong)}`,
          borderRadius: radius.sm,
          color,
          fontSize: type.size.md,
        }}
        >
        {/* Never broken: squeezed by its codes, "Chinese" came out as
          * "Chin" over "ese" in Chrome. The chip wraps the codes onto a
          * line of their own instead; the longest name, Norwegian Bokmål,
          * is well under the control's width. */}
        <span style={{ whiteSpace: "nowrap" }}>{name}</span>
        {/* The codes and × wrap as one, under the name, so a long list of
          * codes never leaves the × on a line of its own. */}
        <span style={{ display: "inline-flex", alignItems: "center", gap: space.xxs, minWidth: 0, maxWidth: "100%" }}>
        <button
        type="button"
        ref={el => { if (el) toggles.current.set(family.language, el); else toggles.current.delete(family.language); }}
        aria-label={`Regions for ${name}: ${family.codes.join(", ")}`}
        aria-expanded={open}
        aria-controls={open ? `${id}-regions` : undefined}
        onClick={() => {
          setOther("");
          setOtherError("");
          setMenuFor(open ? null : family.language);
        }}
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: space.hair,
          minWidth: 0,
          padding: `0 ${space.xxs}px`,
          background: alpha(palette.text, ALPHA.soft),
          border: `1px solid ${alpha(palette.text, ALPHA.low)}`,
          borderRadius: radius.sm,
          color: "inherit",
          cursor: "pointer",
          fontFamily: type.family,
          fontSize: type.size.sm,
          textAlign: "left",
        }}
        >
        <span>
        <CodeList codes={family.codes} last={<span aria-hidden="true"> ▾</span>} />
        </span>
        </button>
        <button
        type="button"
        aria-label={`Remove ${name}`}
        onClick={() => {
          if (open) closeMenu(false);
          onChange(removeLanguage(values, family.language, index));
        }}
        style={{
          background: "none",
          border: "none",
          color: palette.muted,
          cursor: "pointer",
          fontSize: type.size.xl,
          lineHeight: type.leading.none,
          padding: 0,
          fontFamily: type.family,
        }}
        >
        ×
        </button>
        </span>
        </span>
      );
    })}
    </div>

    {menuFamily && (
      <div
      ref={panelRef}
      id={`${id}-regions`}
      role="group"
      aria-label={`${nameOf(menuFamily.language)}: what to keep`}
      onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); closeMenu(true); } }}
      style={{ ...popup, top: "100%", padding: `${space.xs}px 0` }}
      >
      {[
        { code: menuFamily.language, label: "Any region", any: true },
        ...regionsFor(menuFamily.language, values, index),
      ].map(region => {
        const checked = menuFamily.codes.includes(region.code);
        return (
          <label
          key={region.code}
          style={{
            display: "flex",
            alignItems: "center",
            gap: space.xs,
            padding: `${space.hair}px ${space.sm}px ${region.any ? space.xxs : space.hair}px`,
            color: palette.text,
            fontSize: type.size.md,
            cursor: "pointer",
            borderBottom: region.any ? `1px solid ${palette.border}` : "none",
            marginBottom: region.any ? space.xxs : 0,
          }}
          >
          <input
          type="checkbox"
          checked={checked}
          onChange={() => onChange(region.any
            ? anyRegion(values, menuFamily.language, index)
            : toggleRegion(values, menuFamily.language, region.code, index))}
          style={{ accentColor: region.any ? palette.blue : palette.violet, margin: 0 }}
          />
          <span style={{ flex: 1, minWidth: 0 }}>{region.label}</span>
          <span style={{ color: region.any ? palette.blue : palette.violet, fontSize: type.size.sm }}>
          {region.code}
          </span>
          </label>
        );
      })}
      <div style={{ display: "flex", gap: space.xxs, padding: `${space.xxs}px ${space.sm}px 0` }}>
      <input
      aria-label={`Another region or script for ${nameOf(menuFamily.language)}`}
      value={other}
      placeholder="Other, e.g. AR or Latn"
      onChange={e => { setOther(e.target.value); setOtherError(""); }}
      onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); addOther(); } }}
      style={{ ...field, flex: 1, minWidth: 0 }}
      />
      <button
      type="button"
      onClick={addOther}
      style={{ ...field, cursor: "pointer", color: palette.muted }}
      >
      Add
      </button>
      </div>
      {otherError && (
        <div role="alert" style={{ padding: `${space.xxs}px ${space.sm}px 0`, color: palette.red, fontSize: type.size.sm }}>
        {otherError}
        </div>
      )}
      </div>
    )}
    </div>

    <div style={{ marginBottom: space.sm, color: palette.muted, fontSize: type.size.sm }}>
    Saved as {values.length ? <CodeList codes={values} /> : "nothing"}
    </div>

    <LanguageSearch
    index={index}
    added={added}
    onPick={(code) => {
      const next = addLanguage(values, code, index);
      if (next !== values) onChange(next);
    }}
    onFocus={() => { if (menuFor !== null) closeMenu(false); }}
    inputLabel={label ? `Add a language to ${label}` : "Add a language"}
    listLabel={label ? `Languages for ${label}` : "Languages"}
    placeholder="Add a language…"
    />
    </div>
  );
};
