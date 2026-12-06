"""
A setting's name, marked in text Remuxarr stores for people to read.

A skip reason or a plan line that names the setting responsible marks the
name, so the page can show it as a setting rather than as part of the
sentence: "Turn on Prefer MP4 Container to convert it" left people unsure
that Prefer MP4 Container was something they could turn on. The marked form
is the label between U+27E6 and U+27E7, "Turn on ⟦Prefer MP4 Container⟧ to
convert it.", and frontend/src/components/atoms/SettingText.jsx draws each
marked name as a chip. That file says why those brackets.

A name is marked where the sentence is written, through mark(), so it is
marked because the sentence means the setting. tests/test_setting_refs.py
fails when a marked name is not a current setting label, and when a marker
is written by hand rather than through mark(). Text stored before marking
began has no brackets and is shown as it was.

The marked text goes to the database and out through the API as it is. A
log line is read as plain text, in the log viewer and in docker logs, so
anything that logs such text removes the brackets with plain() first.
"""
import re

OPEN, CLOSE = "⟦", "⟧"

# As SettingText.jsx reads it: a bracket with no partner, or an empty pair,
# is not a name and is left as it is.
_MARKED = re.compile(f"{OPEN}([^{OPEN}{CLOSE}]+){CLOSE}")


def mark(label: str) -> str:
    """label, a setting's label as the settings page shows it, marked."""
    return f"{OPEN}{label}{CLOSE}"


def plain(text: str) -> str:
    """text with each marked name's brackets removed, for a log line."""
    return _MARKED.sub(r"\1", text)
