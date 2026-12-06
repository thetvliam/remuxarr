"""
Setting names marked in stored text (app/core/setting_refs.py).

A reason or plan line that names a setting marks the name, and the page
shows it as a chip (frontend/src/components/atoms/SettingText.jsx). These
pin three things. Every name marked in app/ is a label the settings page
shows, so a label renamed in the schema and not where a sentence names it
fails here, rather than leaving a chip that names no setting. A marker is
only ever written through mark(), so that check sees every one. And plain()
gives a log line the text without its brackets, reading them as
SettingText does.

What each reason says, marked, is pinned beside the code that writes it
(test_decision, test_dolby_vision, test_exclude_rules and the rest), and
the log lines that carry a marked reason in test_exclude_scan and
test_job_preflight.

Verified by mutation, 24 applied, 24 killed. The suite before the tests
written for this change was the unchanged one with each assertion on a
reason or plan line that names a setting brought to the marked form, since
that marking is the change: 32 lines in 11 files (test_avi_language_tags,
test_decision, test_dolby_vision, test_exclude_rules, test_exclude_scan,
test_job_preflight, test_mp4_tag_handling, test_original_language_audio,
test_packed_divx, test_subtitle_language_path, test_undefined_audio_fix_keep).

Against it, fifteen were already killed by those assertions, and are
recorded here rather than in each of those modules: the marker left off at
each of the fourteen places a reason or plan line names a setting (Prefer
MP4 Container and Convert Dolby Vision Files to MP4 in the list of settings
that would convert a held file, and again in the reason a file is left
unchanged; Tags an MP4 Can't Hold where a file is left as it is and where
it is kept in its container; Primary Language, Original Language Audio and
Fix Undefined Subtitle Language Tags in a dropped track's line; Exclude
Patterns, and Skip Trailers and Extras at each of its four reasons), and
mark() returning the label unmarked. Run against those 11 files, and this
one once it existed.

Nine survived the whole suite and are killed by the tests written for
them, each run against the whole suite again: the brackets left in at each
of the three log lines that carry an exclusion reason (a scan passing a
file over, a webhook's file not queued, a job skipped at pickup), killed by
the log tests in test_exclude_scan and test_job_preflight; plain() taking a
bracket with no partner at the end as a name, reading two names as one
from the first bracket to the last, taking an empty pair as a name, and
returning its text unchanged, killed by the plain() tests here (the last by
the three log tests as well); Prefer MP4 Container renamed in the schema
and not where reasons name it, killed only by the label check; and a
marker written by hand, with the same output, killed only by the check that
markers come from mark().

The Queued line in the log is left as it was: only a file to be processed
reaches it, and that reason is a summary of what the job will do, which
never names a setting (decision.analyze_file's last return).

A dropped track's line said "not in keep list", which named no setting; it
names Keep Audio Languages or Keep Subtitle Languages, marked. Verified by
mutation, 6 applied, 6 killed, against the unchanged suite with the four
assertions on the old wording brought to the new (test_language_answers_keep,
test_original_language_audio twice, test_undefined_audio_fix_keep). The
audio line naming Keep Subtitle Languages, or its name unmarked, was already
killed by those four. At each of the two subtitle lines (a track taken as
Primary Language by Fix Undefined Subtitle Language Tags, and a tagged one)
the line naming Keep Audio Languages, and its name unmarked, survived the
whole suite: nothing pinned a dropped subtitle's wording past the
parenthesis. test_subtitle_language_path's two dropped-subtitle tests kill
them, one site each.

The settings' own help text marks every setting it names, and the page's
own text names settings with SettingName (a card's blurb) or the marked form
(a toast). The last two tests here pin both: no setting label stands
unmarked in a description, and every name marked in the frontend is a
current label. Verified by mutation, 17 applied, 17 killed, each surviving
first against the ten test files that read the settings schema
(test_arr_connection_check, test_deployment_config, test_exclude_rules,
test_exclude_scan, test_mp4_tag_handling, test_regional_keep_lists,
test_setting_refs, test_setting_values, test_settings_schema,
test_sidecar_restore), and run against the same ten after: the mark left off
at each of the sixteen places a description names a setting, killed by the
description test; and Media Library Paths renamed in the schema while
Maintenance still names it, killed only by the frontend test. The places
that draw those names are recorded with their components' tests.

Help text also pointed at settings without naming them: "the primary
language below", "the toggle above", "the next one". Twenty such places now
name the setting, marked, and two tests pin them. Verified by mutation,
20 applied, 20 killed: each puts one place's old wording back.
Against the fourteen test files that read the settings schema (the ten
above, test_arr_notifications, test_backup_restore, test_settings_export,
test_worker_loop), with test_settings_schema's container-path example
brought to the new wording, two were already killed by that example (the
Sonarr and Radarr examples, "enter /tv above") and eighteen survived; the
eighteen together also survived the whole suite. Run against the same
fourteen files with the new tests, nineteen are killed by the pointing
test. The twentieth, Always Include's "or an exclude pattern would leave
them alone", points by no position, and is killed only by the Always
Include test. Each of the pointing test's three alternatives is the only
one that sees some of them ("below" the primary language, "above" the
extraction setting, "the next one" in the two container-path pairs).
"""
import ast
import re
from pathlib import Path

from app.api.routes.settings import SETTINGS_SCHEMA
from app.core.setting_refs import CLOSE, OPEN, mark, plain

APP = Path(__file__).resolve().parent.parent / "app"


def _sources():
    """(path relative to the repository, parsed module) for each file in app/."""
    return [(path.relative_to(APP.parent), ast.parse(path.read_text(encoding="utf-8")))
            for path in sorted(APP.rglob("*.py"))]


def _module_strings(tree):
    """A module's top-level names bound to a string, as exclude.py binds
    each rule's label."""
    return {target.id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            for target in node.targets if isinstance(target, ast.Name)}


def test_every_name_marked_in_the_app_is_a_settings_label():
    labels = {entry["label"] for entry in SETTINGS_SCHEMA}
    marked = []
    for path, tree in _sources():
        names = _module_strings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "mark":
                arg = node.args[0]
                label = (arg.value if isinstance(arg, ast.Constant)
                         else names.get(getattr(arg, "id", None)))
                marked.append((str(path), node.lineno, label))

    assert marked, "no mark() call found: the check below would pass on nothing"
    assert [m for m in marked if m[2] not in labels] == []


def test_a_marker_is_only_written_through_mark():
    """Else the check above would not see it. Read from the parsed strings,
    so an escape such as \\u27e6 counts as well as the character."""
    by_hand = [(str(path), node.lineno)
               for path, tree in _sources() if path.name != "setting_refs.py"
               for node in ast.walk(tree)
               if isinstance(node, ast.Constant) and isinstance(node.value, str)
               and (OPEN in node.value or CLOSE in node.value)]

    assert by_hand == []


def test_mark_puts_a_label_between_the_brackets_the_page_reads():
    assert mark("Prefer MP4 Container") == "⟦Prefer MP4 Container⟧"


def test_plain_takes_the_brackets_off_each_name_and_keeps_the_rest():
    text = (f"Turn on {mark('Prefer MP4 Container')} and "
            f"{mark('Convert Dolby Vision Files to MP4')} to convert it.")

    assert plain(text) == ("Turn on Prefer MP4 Container and "
                           "Convert Dolby Vision Files to MP4 to convert it.")


def test_plain_leaves_a_bracket_with_no_partner_and_an_empty_pair():
    """As SettingText.jsx does: half a marker is not a setting's name."""
    for text in (f"Turn on {OPEN}Prefer MP4 Container",
                 f"Turn on Prefer MP4 Container{CLOSE} to convert it.",
                 f"Turn on {OPEN}{CLOSE} to convert it."):
        assert plain(text) == text


FRONTEND = APP.parent / "frontend" / "src"

# What SettingText.jsx and plain() read as a marked name.
MARKED_NAME = re.compile(f"{OPEN}([^{OPEN}{CLOSE}]+){CLOSE}")

# A setting named in text the page writes itself, such as a card's blurb.
SETTING_NAME = re.compile(r"<SettingName>([^<{]+)</SettingName>")


def test_a_settings_description_marks_every_setting_it_names():
    """
    A name left plain in another setting's help text reads as part of the
    sentence, which is what marking is for. Read from the schema as served,
    the rescan note included. An option's label is not a description: a
    select's option cannot hold a chip, so "Keep both (the original language
    and Keep Audio Languages)" stays plain.
    """
    labels = [entry["label"] for entry in SETTINGS_SCHEMA]

    unmarked = [(entry["key"], label) for entry in SETTINGS_SCHEMA for label in labels
                if label in MARKED_NAME.sub("", entry.get("description") or "")]

    assert unmarked == []


# Words that point at another setting by where it sits on the page.
POINTING = re.compile(r"\b(?:above|below)\b|\bthe next one\b")


def test_a_settings_description_names_a_setting_rather_than_pointing_at_it():
    """
    "The primary language below" or "the toggle above" holds only while the
    page keeps its order, and a pointer cannot be marked, so help text that
    marked every setting it named still left these as plain words. Each
    names its setting now. An option's label is not checked, as above:
    "Always fix (tag with the primary language below)" cannot hold a chip,
    and stays true where it is shown.
    """
    pointing = [(entry["key"], found.group(0)) for entry in SETTINGS_SCHEMA
                for found in POINTING.finditer(entry.get("description") or "")]

    assert pointing == []


def test_always_include_names_both_settings_it_overrides():
    """
    Its first sentence is what it overrides. Exclude Patterns was "an
    exclude pattern" there, and named only in the next sentence, which says
    how an entry is written.
    """
    entry = next(e for e in SETTINGS_SCHEMA if e["key"] == "include_patterns")
    first_sentence = entry["description"].split(". ")[0]

    assert mark("Skip Trailers and Extras") in first_sentence
    assert mark("Exclude Patterns") in first_sentence


def test_every_name_marked_in_the_frontend_is_a_settings_label():
    """
    A SettingName's text, and a marked name in a string such as a toast's
    message. SettingText.jsx is left out: it is the reader, and its comments
    show the form with an example that names no setting.
    """
    labels = {entry["label"] for entry in SETTINGS_SCHEMA}
    marked = []
    for path in sorted(FRONTEND.rglob("*")):
        if (path.suffix not in (".js", ".jsx") or "__tests__" in path.parts
                or "test" in path.relative_to(FRONTEND).parts or ".test." in path.name
                or path.name == "SettingText.jsx"):
            continue
        text = path.read_text(encoding="utf-8")
        where = str(path.relative_to(APP.parent))
        marked += [(where, m.group(1)) for m in MARKED_NAME.finditer(text)]
        marked += [(where, " ".join(m.group(1).split())) for m in SETTING_NAME.finditer(text)]

    assert marked, "no marked name found in the frontend: the check below would pass on nothing"
    assert [m for m in marked if m[1] not in labels] == []
