import { useMemo } from "react";
import { indexChoices } from "./languageKeep";
import { LanguageSearch } from "./LanguageSearch";

/* One language, picked from a list: Primary Language on the Settings page,
 * and the language SET LANGUAGE gives on the Review page. `value` and what
 * onChange is given are the saved code (eng). onUnclear is told whether the
 * box holds text that is not a language yet, for what acts on `value`.
 *
 * Both were text boxes. Primary Language saved whatever was typed, and the
 * Review page could only say that a code was the wrong shape.
 *
 * `choices` is langcodes.language_choices(), from the setting's schema entry
 * or GET /api/settings/languages; null while it loads or if it cannot be
 * (LanguageSearch). */
export const LanguageSelect = ({ label, value, onChange, onUnclear, choices, width = 220 }) => {
  const index = useMemo(() => indexChoices(choices), [choices]);
  return (
    <div style={{ width }}>
    <LanguageSearch
    index={index}
    selected={value ?? ""}
    onPick={onChange}
    onUnclear={onUnclear}
    inputLabel={label}
    listLabel={label}
    placeholder="Choose a language…"
    />
    </div>
  );
};
