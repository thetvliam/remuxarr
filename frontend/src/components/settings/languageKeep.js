/* Keep Audio and Subtitle Languages as their language picker reads them
 * (LanguageKeepInput.jsx), and the search it shares with the boxes that hold
 * one language (LanguageSearch.jsx), whose choices carry no regions.
 *
 * Everything here works on the list of codes the setting saves and the
 * choices its schema entry carries (langcodes.keep_list_choices: every
 * language's saved code, name and other spellings, the languages to show
 * first, and common regions). Nothing here holds a table of its own, so the
 * names and codes cannot drift from the backend's.
 *
 * keepEntry() mirrors langcodes.keep_entry(), which decides what a saved
 * entry is. It is mirrored, not asked for, because a typed code has to be
 * grouped under its language before anything is saved: es-ar belongs with
 * Spanish as es-AR. __tests__/fixtures/keepEntryCases.json holds the cases
 * both are checked against, by test_language_codes.py and by
 * languageKeep.test.js, so the two cannot drift either.
 *
 * Each language is a family: its plain code (spa, any region) or one or
 * more regional codes (es-419, es-MX). Choosing a region takes the plain
 * code out, since spa keeps es-419 tracks already; choosing any region
 * takes the regions out. A list saved by hand can hold both, and is kept
 * as it is until someone changes that language.
 */

const ALPHA_2_3 = /^[a-z]{2,3}$/;
const SCRIPT = /^[A-Za-z]{4}$/;
const REGION = /^(?:[A-Za-z]{2}|[0-9]{3})$/;

/* Lookups over a schema entry's choices, built once per entry. */
export function indexChoices(choices) {
  const languages = choices?.languages ?? [];
  const byCode = new Map(languages.map(l => [l.code, l]));
  const twoLetter = new Map(languages.map(l => [l.two_letter, l.code]));
  const terminologic = new Map(
    languages.filter(l => l.terminologic).map(l => [l.terminologic, l.code]));
  const regions = choices?.regions ?? [];
  const regionsOf = new Map();
  for (const r of regions) {
    if (!regionsOf.has(r.language)) regionsOf.set(r.language, []);
    regionsOf.get(r.language).push(r);
  }
  return {
    languages, byCode, twoLetter, terminologic, regionsOf,
    regionByCode: new Map(regions.map(r => [r.code, r])),
    common: (choices?.common_languages ?? []).filter(c => byCode.has(c)),
  };
}

/* langcodes.canonical() for a lowercased language subtag. */
function canonical(language, index) {
  if (language.length === 2) return index.twoLetter.get(language) ?? language;
  return index.terminologic.get(language) ?? language;
}

/* langcodes.keep_entry(): the form an entry is saved in, or null. */
export function keepEntry(text, index) {
  const parts = String(text).trim().split("-");
  const language = parts[0].toLowerCase();
  if (!ALPHA_2_3.test(language)
      || (language.length === 2 && !index.twoLetter.has(language))) {
    return null;
  }
  const code = canonical(language, index);
  if (parts.length === 1) return code;
  const rest = parts.slice(1);
  const subtags = [index.byCode.get(code)?.two_letter ?? code];
  if (rest.length && SCRIPT.test(rest[0])) {
    const script = rest.shift();
    subtags.push(script[0].toUpperCase() + script.slice(1).toLowerCase());
  }
  if (rest.length && REGION.test(rest[0])) subtags.push(rest.shift().toUpperCase());
  if (rest.length || subtags.length === 1) return null;
  return subtags.join("-");
}

/* The saved code of the language an entry belongs to: spa for es-419. */
export function languageOf(entry, index) {
  const first = entry.split("-")[0].toLowerCase();
  return entry.includes("-") ? canonical(first, index) : entry;
}

/* One family per language, in the order the list first names each. */
export function families(values, index) {
  const out = [];
  for (const code of values) {
    const language = languageOf(code, index);
    let family = out.find(f => f.language === language);
    if (!family) {
      family = { language, codes: [] };
      out.push(family);
    }
    family.codes.push(code);
  }
  return out;
}

/* The list with one language's codes replaced, where that language was. */
function replaceFamily(values, language, codes, index) {
  const at = values.findIndex(c => languageOf(c, index) === language);
  const rest = values.filter(c => languageOf(c, index) !== language);
  const where = at < 0 ? rest.length
    : values.slice(0, at).filter(c => languageOf(c, index) !== language).length;
  return [...rest.slice(0, where), ...codes, ...rest.slice(where)];
}

export function addLanguage(values, code, index) {
  const language = languageOf(code, index);
  const family = families(values, index).find(f => f.language === language);
  if (!family) return [...values, code];
  if (family.codes.includes(code)) return values;
  // A region typed for a language already there joins its family, as
  // choosing that region would.
  return code === language ? values : toggleRegion(values, language, code, index);
}

export function removeLanguage(values, language, index) {
  return replaceFamily(values, language, [], index);
}

export function anyRegion(values, language, index) {
  return replaceFamily(values, language, [language], index);
}

export function toggleRegion(values, language, region, index) {
  const family = families(values, index).find(f => f.language === language);
  const regions = (family?.codes ?? []).filter(c => c !== language);
  const next = regions.includes(region)
    ? regions.filter(c => c !== region)
    : [...regions, region];
  return replaceFamily(values, language, next.length ? next : [language], index);
}

/* The regions a language's ▾ offers: the common ones, then any saved
 * that are not among them. */
export function regionsFor(language, values, index) {
  const common = index.regionsOf.get(language) ?? [];
  const known = new Set(common.map(r => r.code));
  const family = families(values, index).find(f => f.language === language);
  const saved = (family?.codes ?? [])
    .filter(c => c !== language && !known.has(c))
    .map(c => ({ code: c, language, label: c }));
  return [...common, ...saved];
}

function rank(query, language) {
  const codes = [language.code, language.two_letter, language.terminologic];
  if (codes.includes(query)) return 0;
  const name = language.name.toLowerCase();
  if (name.startsWith(query)) return 1;
  if (name.split(/[\s-]+/).some(w => w.startsWith(query))) return 2;
  return name.includes(query) ? 3 : -1;
}

/* The languages a search offers: the common ones for an empty query,
 * otherwise matches by code or name, best first. */
export function searchLanguages(query, index) {
  const q = query.trim().toLowerCase();
  if (!q) return index.common.map(c => index.byCode.get(c));
  return index.languages
    .map(language => ({ language, r: rank(q, language) }))
    .filter(x => x.r >= 0)
    .sort((a, b) => a.r - b.r || a.language.name.localeCompare(b.language.name))
    .map(x => x.language);
}

/* A typed entry to offer as typed: valid, and not a language the search
 * already lists by name (fil, yue, und, es-AR). */
export function typedEntry(query, index) {
  const code = keepEntry(query, index);
  if (!code || index.byCode.has(code)) return null;
  return code;
}
