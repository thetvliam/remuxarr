"""
Language codes, in the one form Remuxarr compares and writes.

A language reaches Remuxarr in three spellings. Matroska and MP4 tags are
meant to carry an ISO 639-2 code, which itself comes in two forms for twenty
languages: bibliographic (/B: ger, fre, chi, dut) and terminologic (/T: deu,
fra, zho, nld). Tools and people also write the two-letter ISO 639-1 code
(en, de). Settings took whatever was typed and the decision engine compared
strings, so with Keep Audio Languages set to eng and ger, a German track
tagged deu was removed, an English track tagged en was removed while a
Japanese default track was kept, and a list holding en removed every track
tagged eng. And MP4 cannot hold a two-letter code at all: FFmpeg writes no
language for it, without an error, so a track tagged en came out of a
conversion undefined, and a Set language of en could never stick.

canonical() turns any of the three into ISO 639-2/B, the form Matroska
specifies and Remuxarr's settings and docs already use (eng, fre, jpn).
Everything that compares a language goes through it: the decision engine's
keep lists and track tags, saved settings, Language Review answers and the
Plex check. A code it does not know is returned as given, lowercased, since
a shape check is all anything here can do with it.

two_letter() is the other direction, for the .srt names Plex reads
(Movie.en.srt): the ISO 639-1 code where the language has one, the
three-letter code where it does not. srt_name_code() adds the region or
script to the few such names that every program reading them can use
(Movie.es-419.srt).

from_arr_language() reads the language objects Sonarr and Radarr send, such
as a series' or movie's original language, which carry an English name and
an id rather than a code.

language_choices() is what picking one language offers: Primary Language, and
the language boxes on the Review page (LanguageSelect.jsx).
keep_list_choices() is what the Settings page's language picker for Keep
Audio and Subtitle Languages offers (LanguageKeepInput.jsx): an English
name for each of the 184 languages, a dozen it shows before anything is
typed, and regions and scripts people keep apart. Only codes are saved;
the names are there to show and to search.

The tables are the ISO 639-2 registry as published (184 two-letter codes;
the twenty languages whose /T code differs from /B), generated from
pycountry's copy of it rather than typed. test_language_codes.py checks them
against each other.
"""
import re
from typing import overload


TWO_LETTER = {
    "aa": "aar", "ab": "abk", "ae": "ave", "af": "afr", "ak": "aka", "am": "amh",
    "an": "arg", "ar": "ara", "as": "asm", "av": "ava", "ay": "aym", "az": "aze",
    "ba": "bak", "be": "bel", "bg": "bul", "bi": "bis", "bm": "bam", "bn": "ben",
    "bo": "tib", "br": "bre", "bs": "bos", "ca": "cat", "ce": "che", "ch": "cha",
    "co": "cos", "cr": "cre", "cs": "cze", "cu": "chu", "cv": "chv", "cy": "wel",
    "da": "dan", "de": "ger", "dv": "div", "dz": "dzo", "ee": "ewe", "el": "gre",
    "en": "eng", "eo": "epo", "es": "spa", "et": "est", "eu": "baq", "fa": "per",
    "ff": "ful", "fi": "fin", "fj": "fij", "fo": "fao", "fr": "fre", "fy": "fry",
    "ga": "gle", "gd": "gla", "gl": "glg", "gn": "grn", "gu": "guj", "gv": "glv",
    "ha": "hau", "he": "heb", "hi": "hin", "ho": "hmo", "hr": "hrv", "ht": "hat",
    "hu": "hun", "hy": "arm", "hz": "her", "ia": "ina", "id": "ind", "ie": "ile",
    "ig": "ibo", "ii": "iii", "ik": "ipk", "io": "ido", "is": "ice", "it": "ita",
    "iu": "iku", "ja": "jpn", "jv": "jav", "ka": "geo", "kg": "kon", "ki": "kik",
    "kj": "kua", "kk": "kaz", "kl": "kal", "km": "khm", "kn": "kan", "ko": "kor",
    "kr": "kau", "ks": "kas", "ku": "kur", "kv": "kom", "kw": "cor", "ky": "kir",
    "la": "lat", "lb": "ltz", "lg": "lug", "li": "lim", "ln": "lin", "lo": "lao",
    "lt": "lit", "lu": "lub", "lv": "lav", "mg": "mlg", "mh": "mah", "mi": "mao",
    "mk": "mac", "ml": "mal", "mn": "mon", "mr": "mar", "ms": "may", "mt": "mlt",
    "my": "bur", "na": "nau", "nb": "nob", "nd": "nde", "ne": "nep", "ng": "ndo",
    "nl": "dut", "nn": "nno", "no": "nor", "nr": "nbl", "nv": "nav", "ny": "nya",
    "oc": "oci", "oj": "oji", "om": "orm", "or": "ori", "os": "oss", "pa": "pan",
    "pi": "pli", "pl": "pol", "ps": "pus", "pt": "por", "qu": "que", "rm": "roh",
    "rn": "run", "ro": "rum", "ru": "rus", "rw": "kin", "sa": "san", "sc": "srd",
    "sd": "snd", "se": "sme", "sg": "sag", "sh": "hbs", "si": "sin", "sk": "slo",
    "sl": "slv", "sm": "smo", "sn": "sna", "so": "som", "sq": "alb", "sr": "srp",
    "ss": "ssw", "st": "sot", "su": "sun", "sv": "swe", "sw": "swa", "ta": "tam",
    "te": "tel", "tg": "tgk", "th": "tha", "ti": "tir", "tk": "tuk", "tl": "tgl",
    "tn": "tsn", "to": "ton", "tr": "tur", "ts": "tso", "tt": "tat", "tw": "twi",
    "ty": "tah", "ug": "uig", "uk": "ukr", "ur": "urd", "uz": "uzb", "ve": "ven",
    "vi": "vie", "vo": "vol", "wa": "wln", "wo": "wol", "xh": "xho", "yi": "yid",
    "yo": "yor", "za": "zha", "zh": "chi", "zu": "zul",
}


TERMINOLOGIC = {
    "bod": "tib", "ces": "cze", "cym": "wel", "deu": "ger", "ell": "gre",
    "eus": "baq", "fas": "per", "fra": "fre", "hye": "arm", "isl": "ice",
    "kat": "geo", "mkd": "mac", "mri": "mao", "msa": "may", "mya": "bur",
    "nld": "dut", "ron": "rum", "slk": "slo", "sqi": "alb", "zho": "chi",
}


# Sonarr's and Radarr's languages, by the name their API and webhooks give
# (a series' or movie's originalLanguage is {"id": 2, "name": "French"}), in
# the form canonical() returns. By name, because the two number their
# languages differently from 26 on: 26 is Arabic in Sonarr and Hindi in
# Radarr. Every name either defines on its release branch (Sonarr main at
# bc54afb, Radarr master at a96bf7c; Sonarr's are a subset of Radarr's)
# except Unknown, Any and Original, which name no language. Generated: the
# code each project's IsoLanguages gives, and, for the eleven it gives none
# (Afrikaans, Albanian, Bengali, Georgian, Kannada, Marathi, Mongolian,
# Romansh, Tagalog, Telugu, Urdu), the ISO 639-2 registry's entry of that
# name. test_language_codes.py checks the table against both projects' lists.
ARR_LANGUAGE_NAMES = {
    "Afrikaans": "afr", "Albanian": "alb", "Arabic": "ara", "Bengali": "ben",
    "Bosnian": "bos", "Bulgarian": "bul", "Catalan": "cat", "Chinese": "chi",
    "Croatian": "hrv", "Czech": "cze", "Danish": "dan", "Dutch": "dut",
    "English": "eng", "Estonian": "est", "Finnish": "fin", "Flemish": "dut",
    "French": "fre", "Georgian": "geo", "German": "ger", "Greek": "gre",
    "Hebrew": "heb", "Hindi": "hin", "Hungarian": "hun", "Icelandic": "ice",
    "Indonesian": "ind", "Italian": "ita", "Japanese": "jpn",
    "Kannada": "kan", "Korean": "kor", "Latvian": "lav", "Lithuanian": "lit",
    "Macedonian": "mac", "Malayalam": "mal", "Marathi": "mar",
    "Mongolian": "mon", "Norwegian": "nor", "Persian": "per", "Polish": "pol",
    "Portuguese": "por", "Portuguese (Brazil)": "por", "Romanian": "rum",
    "Romansh": "roh", "Russian": "rus", "Serbian": "srp", "Slovak": "slo",
    "Slovenian": "slv", "Spanish": "spa", "Spanish (Latino)": "spa",
    "Swedish": "swe", "Tagalog": "tgl", "Tamil": "tam", "Telugu": "tel",
    "Thai": "tha", "Turkish": "tur", "Ukrainian": "ukr", "Urdu": "urd",
    "Vietnamese": "vie",
}


# Where the .srt names Remuxarr has always written differ from ISO 639-1:
# Norwegian Bokmal and Nynorsk were named "no", not "nb" and "nn". Kept, so a
# file processed again does not get a second sidecar under the other name.
_SRT_NAME_EXCEPTIONS = {"nob": "no", "nno": "no"}

_TO_TWO_LETTER = {b: two for two, b in TWO_LETTER.items()} | _SRT_NAME_EXCEPTIONS


# A str always comes back a str ("" included) and None comes back None. The
# overloads say so: typed str | None -> str | None alone, every caller that
# hands it a str read as possibly getting None back, and annotations that
# rely on it (in two_letter, keep_entry, sidecar_names.other_code,
# mkvtoolnix._preferred_name and analyze_file) looked false to a type
# checker while the code behind them was right.
@overload
def canonical(code: str) -> str: ...
@overload
def canonical(code: None) -> None: ...
def canonical(code: str | None) -> str | None:
    """
    ISO 639-2/B for any spelling of a language: "en", "eng", "de", "deu"
    and "ger" give "eng", "eng", "ger", "ger", "ger". A code not in the
    tables comes back lowercased and stripped, and None or "" as given.
    """
    if not code:
        return code
    code = code.strip().lower()
    if len(code) == 2:
        return TWO_LETTER.get(code, code)
    return TERMINOLOGIC.get(code, code)


def two_letter(code: str) -> str:
    """The code a .srt name carries: ISO 639-1 if the language has one."""
    code = canonical(code)
    return _TO_TWO_LETTER.get(code, code)


# BCP 47's language subtag is the shortest ISO 639 code: the two-letter one
# where the language has one. No .srt-name exceptions here (nb stays nb).
_SHORTEST = {b: two for two, b in TWO_LETTER.items()}
_ALPHA2_3 = re.compile(r"^[a-z]{2,3}$")
_SCRIPT = re.compile(r"^[A-Za-z]{4}$")
_REGION = re.compile(r"^(?:[A-Za-z]{2}|[0-9]{3})$")


def keep_entry(code: str) -> str | None:
    """
    A Keep Audio or Subtitle Languages entry in the form it is saved and
    compared in, or None for one that is not a language code.

    A plain code is canonical()'s ISO 639-2/B ("en" and "eng" give "eng").
    One with a script or a region (BCP 47: es-419, pt-BR, zh-Hans,
    zh-Hant-TW) keeps them, in BCP 47's form: the language as its shortest
    code, the script title-cased, the region upper-cased ("spa-419" and
    "ES-419" give "es-419"), matched against a track's own BCP 47 language
    (Track.language_ietf) rather than its old code.

    Two letters must be an ISO 639-1 code. Three letters are taken as an
    ISO 639-2 code without a table of them all, as canonical() takes them.
    Anything else (a name, a list in one entry, a variant or extension
    subtag) is None: saved as it was typed it matched no track, and every
    track in the language meant was dropped.
    """
    parts = code.strip().split("-")
    language = parts[0].lower()
    if not _ALPHA2_3.match(language) or (len(language) == 2 and language not in TWO_LETTER):
        return None
    if len(parts) == 1:
        return canonical(language)
    rest, subtags = parts[1:], [_SHORTEST.get(canonical(language), canonical(language))]
    if rest and _SCRIPT.match(rest[0]):
        subtags.append(rest.pop(0).title())
    if rest and _REGION.match(rest[0]):
        subtags.append(rest.pop(0).upper())
    if rest or len(subtags) == 1:
        return None
    return "-".join(subtags)


# The regions and scripts an extracted subtitle's name carries. A name is read
# by other programs, and one a program does not know costs the subtitle its
# language there, so this is a short list, not every region a track can have:
#   - Jellyfin knows only the tags in a list of its own (12.4, iso6392.txt):
#     these three, pt-BR, pt-PT, fr-CA and a few more for Chinese.
#     Movie.en-US.srt or Movie.es-ES.srt has no language there.
#   - Sonarr and Radarr read what follows the hyphen as a title or a number,
#     and read the name again without one when the video's own name contains
#     it, whatever the case. They then take pt-BR for "br", no language, and
#     fr-CA for "ca", Catalan. "br" is in every WEBRip. Their Rename Files
#     goes on to write the name without the language. (LanguageParser.cs and
#     AggregateSubtitleInfo.cs, Sonarr bc54afb, Radarr af772b0; their patterns
#     were run in a port, not in the services.)
#   - Plex shows es-419 as Spanish (Latin America) and zh-Hant as Chinese
#     (Taiwan), but pt-BR as plain Portuguese (the user's server, 2026-12).
SRT_NAME_REGIONS = ("es-419", "zh-Hans", "zh-Hant")


def srt_name_code(code: str, language_ietf: str | None = None,
                  video_stem: str = "") -> str:
    """
    The code an extracted subtitle's name carries: two_letter()'s, or the
    track's own BCP 47 language (Track.language_ietf) where that is one of
    SRT_NAME_REGIONS or a narrower tag under one (zh-Hant-TW gives zh-Hant).

    two_letter()'s as well when the tag is of another language than `code`,
    and when the video's name contains the region ("hant" is in Enchanted),
    which Sonarr and Radarr misread: see SRT_NAME_REGIONS.
    """
    plain = two_letter(code)
    entry = keep_entry(language_ietf or "") or ""
    for region in SRT_NAME_REGIONS:
        language, subtag = region.split("-")
        if (entry.startswith(region) and language == plain
                and subtag.lower() not in video_stem.lower()):
            return region
    return plain


def regional(entry: str) -> bool:
    """Whether a saved keep-list entry names a script or a region."""
    return "-" in entry


def from_arr_language(language) -> str | None:
    """
    The code for a Sonarr or Radarr language object ({"id", "name"}), or None
    when it names no language: Unknown, Any, Original, a name this table does
    not have, or anything that is not such an object. Read by name alone; the
    id means a different language in each service.
    """
    if not isinstance(language, dict):
        return None
    return ARR_LANGUAGE_NAMES.get(language.get("name"))


# A name for each language, by the code it is saved as. Generated
# from the ISO 639-2 registry (pycountry 26.2.16) by two-letter code, with
# sixteen of its names replaced by the ones people use: the registry's
# qualifiers dropped ("Modern Greek (1453-)", "Malay (macrolanguage)",
# "Tonga (Tonga Islands)") and older spellings updated ("Panjabi", "Kirghiz",
# "Pushto", "Oriya", "Uighur", "Fulah", "Haitian", "Limburgan", "Maori").
# test_language_codes.py checks it covers TWO_LETTER exactly.
LANGUAGE_NAMES = {
    "aar": "Afar", "abk": "Abkhazian", "afr": "Afrikaans", "aka": "Akan",
    "alb": "Albanian", "amh": "Amharic", "ara": "Arabic", "arg": "Aragonese",
    "arm": "Armenian", "asm": "Assamese", "ava": "Avaric", "ave": "Avestan",
    "aym": "Aymara", "aze": "Azerbaijani", "bak": "Bashkir", "bam": "Bambara",
    "baq": "Basque", "bel": "Belarusian", "ben": "Bengali", "bis": "Bislama",
    "bos": "Bosnian", "bre": "Breton", "bul": "Bulgarian", "bur": "Burmese",
    "cat": "Catalan", "cha": "Chamorro", "che": "Chechen", "chi": "Chinese",
    "chu": "Church Slavic", "chv": "Chuvash", "cor": "Cornish",
    "cos": "Corsican", "cre": "Cree", "cze": "Czech", "dan": "Danish",
    "div": "Divehi", "dut": "Dutch", "dzo": "Dzongkha", "eng": "English",
    "epo": "Esperanto", "est": "Estonian", "ewe": "Ewe", "fao": "Faroese",
    "fij": "Fijian", "fin": "Finnish", "fre": "French",
    "fry": "Western Frisian", "ful": "Fula", "geo": "Georgian",
    "ger": "German", "gla": "Scottish Gaelic", "gle": "Irish",
    "glg": "Galician", "glv": "Manx", "gre": "Greek", "grn": "Guarani",
    "guj": "Gujarati", "hat": "Haitian Creole", "hau": "Hausa",
    "hbs": "Serbo-Croatian", "heb": "Hebrew", "her": "Herero", "hin": "Hindi",
    "hmo": "Hiri Motu", "hrv": "Croatian", "hun": "Hungarian", "ibo": "Igbo",
    "ice": "Icelandic", "ido": "Ido", "iii": "Sichuan Yi", "iku": "Inuktitut",
    "ile": "Interlingue", "ina": "Interlingua", "ind": "Indonesian",
    "ipk": "Inupiaq", "ita": "Italian", "jav": "Javanese", "jpn": "Japanese",
    "kal": "Kalaallisut", "kan": "Kannada", "kas": "Kashmiri", "kau": "Kanuri",
    "kaz": "Kazakh", "khm": "Khmer", "kik": "Kikuyu", "kin": "Kinyarwanda",
    "kir": "Kyrgyz", "kom": "Komi", "kon": "Kongo", "kor": "Korean",
    "kua": "Kuanyama", "kur": "Kurdish", "lao": "Lao", "lat": "Latin",
    "lav": "Latvian", "lim": "Limburgish", "lin": "Lingala",
    "lit": "Lithuanian", "ltz": "Luxembourgish", "lub": "Luba-Katanga",
    "lug": "Ganda", "mac": "Macedonian", "mah": "Marshallese",
    "mal": "Malayalam", "mao": "Māori", "mar": "Marathi", "may": "Malay",
    "mlg": "Malagasy", "mlt": "Maltese", "mon": "Mongolian", "nau": "Nauru",
    "nav": "Navajo", "nbl": "South Ndebele", "nde": "North Ndebele",
    "ndo": "Ndonga", "nep": "Nepali", "nno": "Norwegian Nynorsk",
    "nob": "Norwegian Bokmål", "nor": "Norwegian", "nya": "Chichewa",
    "oci": "Occitan", "oji": "Ojibwa", "ori": "Odia", "orm": "Oromo",
    "oss": "Ossetian", "pan": "Punjabi", "per": "Persian", "pli": "Pali",
    "pol": "Polish", "por": "Portuguese", "pus": "Pashto", "que": "Quechua",
    "roh": "Romansh", "rum": "Romanian", "run": "Rundi", "rus": "Russian",
    "sag": "Sango", "san": "Sanskrit", "sin": "Sinhala", "slo": "Slovak",
    "slv": "Slovenian", "sme": "Northern Sami", "smo": "Samoan",
    "sna": "Shona", "snd": "Sindhi", "som": "Somali", "sot": "Southern Sotho",
    "spa": "Spanish", "srd": "Sardinian", "srp": "Serbian", "ssw": "Swati",
    "sun": "Sundanese", "swa": "Swahili", "swe": "Swedish", "tah": "Tahitian",
    "tam": "Tamil", "tat": "Tatar", "tel": "Telugu", "tgk": "Tajik",
    "tgl": "Tagalog", "tha": "Thai", "tib": "Tibetan", "tir": "Tigrinya",
    "ton": "Tongan", "tsn": "Tswana", "tso": "Tsonga", "tuk": "Turkmen",
    "tur": "Turkish", "twi": "Twi", "uig": "Uyghur", "ukr": "Ukrainian",
    "urd": "Urdu", "uzb": "Uzbek", "ven": "Venda", "vie": "Vietnamese",
    "vol": "Volapük", "wel": "Welsh", "wln": "Walloon", "wol": "Wolof",
    "xho": "Xhosa", "yid": "Yiddish", "yor": "Yoruba", "zha": "Zhuang",
    "zul": "Zulu",
}

# To show before anything is typed, in this order.
COMMON_LANGUAGES = ("eng", "spa", "fre", "ger", "ita", "por", "jpn", "kor",
                    "chi", "rus", "hin", "ara")

# Regions and scripts to offer under a language, each in the form
# keep_entry() saves it: the ones releases commonly tell apart. Any other
# that keep_entry() accepts can still be saved.
COMMON_REGIONS = (
    ("es-419", "Latin America"), ("es-ES", "Spain"), ("es-MX", "Mexico"),
    ("pt-BR", "Brazil"), ("pt-PT", "Portugal"),
    ("fr-FR", "France"), ("fr-CA", "Canada"), ("fr-BE", "Belgium"),
    ("fr-CH", "Switzerland"),
    ("en-US", "United States"), ("en-GB", "United Kingdom"),
    ("en-AU", "Australia"), ("en-CA", "Canada"),
    ("de-DE", "Germany"), ("de-AT", "Austria"), ("de-CH", "Switzerland"),
    ("zh-Hans", "Simplified"), ("zh-Hant", "Traditional"),
    ("zh-Hant-TW", "Traditional, Taiwan"),
    ("zh-Hant-HK", "Traditional, Hong Kong"),
    ("nl-NL", "Netherlands"), ("nl-BE", "Belgium"),
    ("sr-Latn", "Latin script"), ("sr-Cyrl", "Cyrillic script"),
    ("ar-EG", "Egypt"), ("ar-SA", "Saudi Arabia"),
    ("it-IT", "Italy"), ("it-CH", "Switzerland"),
)

_TO_TERMINOLOGIC = {b: t for t, b in TERMINOLOGIC.items()}


def language_choices() -> dict:
    """
    The languages to pick one from: Primary Language's schema entry, and the
    Review page's language boxes.

    Each language has its saved code, its name, and the other spellings a
    search should find it by: the two-letter code (BCP 47's, so nb for
    Norwegian Bokmal, not the "no" .srt names use) and, for the twenty
    that have one, the terminologic code.
    """
    return {
        "languages": [
            {"code": code, "name": name, "two_letter": _SHORTEST[code]}
            | ({"terminologic": _TO_TERMINOLOGIC[code]}
               if code in _TO_TERMINOLOGIC else {})
            for code, name in LANGUAGE_NAMES.items()
        ],
        "common_languages": list(COMMON_LANGUAGES),
    }


def keep_list_choices() -> dict:
    """
    The choices the two keep lists' schema entries carry: language_choices(),
    and the regions offered under a language. Each region names the language
    it narrows by that language's saved code, so the two can be shown
    together.
    """
    return language_choices() | {
        "regions": [
            {"code": code, "language": canonical(code.split("-")[0]),
             "label": label}
            for code, label in COMMON_REGIONS
        ],
    }
