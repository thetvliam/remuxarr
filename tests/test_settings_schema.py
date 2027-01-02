"""
Every setting must be reachable, end to end.

A setting is only real if four things line up: it has a default, the API
will accept a write to it, the schema describes it, and some category in
the settings UI renders its group. Break any one and the setting still
"exists" — it is just unusable, silently, with nothing failing.

That is not hypothetical. The four Recycle Bin settings were added with
defaults and KNOWN_KEYS entries but no schema, and stayed invisible in the
UI for a dozen commits while every test passed. Nothing was broken; there
was simply no way to reach them.

These tests are derived from the data rather than listing keys by hand, so
a new setting joins them automatically. If one fails after adding a
setting, the fix is the missing piece it names, not a change here.

The frontend category list is parsed out of SettingsPage.jsx. Reading
another language's source with a regex is ugly and it is the only way to
check this boundary from the backend suite — the alternative is the exact
gap described above, which no amount of Python testing catches.

UNRENDERED_KEYS is the sanctioned exception, deliberately small: the
keys with bespoke UI in MaintenanceSection.jsx. Adding to it is a claim
that a setting is rendered somewhere else, and the test verifies that
claim rather than taking it.

Verified by mutation, 6 applied, 6 killed:

  • A schema key removed from KNOWN_KEYS         → killed
  • A schema key's default removed               → killed
  • A schema group removed from every category   → killed
  • A settings key given no schema entry         → killed
  • UNRENDERED_KEYS naming a key that has no
    bespoke UI either                            → killed
  • A retention limit given a minimum of 1       → killed

The third of those is the one worth noting: removing the Recycle Bin
category from SettingsPage.jsx reproduces exactly the state this feature
shipped in for a dozen commits, and it now fails.

The note on the settings a routine scan does not re-apply came later, with
three more mutations, each run against the whole 2082-test suite before the
two tests at the end, all three survived: one of those settings left off the
list, the note given to Existing Subtitle Files as well, and the note never
appended. All three are killed here. 9 applied, 9 killed.

The rescan flag that tells the Settings page which saves to offer a re-check
for came with the re-check scan's controls: the flag left unset survived the
whole 2094-test suite and is killed by
test_the_settings_page_is_told_which_saves_to_offer_a_recheck_for. 10
applied, 10 killed.

The keep lists' language choices came with langcodes.keep_list_choices():
the choices moved from Keep Subtitle Languages to Primary Language, and
Keep Subtitle Languages left without them, both survived the whole
3513-test suite and are killed by
test_the_language_settings_carry_their_choices, then named
test_only_the_keep_lists_carry_language_choices. 12 applied, 12 killed.

Primary Language was given the same languages without the regions, with a
route of its own for the Review page. 5 applied, 5 killed, the baseline
being the suite before it with that test brought to the new state: Primary
Language without choices, or with the regions, by that test as changed; the
route with the regions, or not declared, which survived, by
test_the_languages_route_gives_the_choices_without_regions; and the common
languages left out, already killed by test_language_codes.py.

What two descriptions say came later: the rescan note naming Force Full
Rescan again, the card it names renamed on the page, and Dry Run Mode's
exceptions dropped. 3 applied, 3 killed, all three surviving the 4132-test
suite with the descriptions already corrected. AC3 Forge or a revert refused
while Dry Run is on was already killed, by the two modules
test_dry_run_says_what_it_does_not_cover names.

The sections the page hides while they are switched off came with SWITCHES in
SettingsPage.jsx. 6 applied, 6 killed: Sonarr's switch misnamed, a setting
that is no switch named as one, Plex Analyze Backlog on another page than
Plex's switch, one of the paths that stay misnamed, Radarr's not kept, and
webhooks.py reading another of Sonarr's settings. All six survived the
4363-test suite before the two tests that kill them.

What a re-check applies is taken from profiles.PROFILE_SETTINGS since there are
setting profiles. The four mutants of that list, its note and its flag were
aimed anew there and run again, all killed. What a profile can change is
recorded in test_setting_profiles.py.
"""
import inspect
import re
from pathlib import Path

import pytest

from app.api.routes.settings import KNOWN_KEYS, SETTINGS_SCHEMA
from app.database.session import DEFAULT_APP_SETTINGS


FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "src"
SETTINGS_PAGE = FRONTEND / "components" / "settings" / "SettingsPage.jsx"

# Settings with no schema entry because they have bespoke UI instead.
# Every one is rendered by MaintenanceSection.jsx, which reads them
# directly — asserted below rather than trusted.
UNRENDERED_KEYS = {
    "auto_cleanup_on_scan",
    "restore_renamed_subtitles",
    "scheduled_scan_enabled",
    "scheduled_scan_times",
}

# No page shows the profiles yet. They are saved through the API, or come with
# an import (test_saving_profiles.py).
WITHOUT_A_PAGE = {"profiles"}

SCHEMA_KEYS = {field["key"] for field in SETTINGS_SCHEMA}


def _rendered_groups():
    """Every group name some category in the settings UI renders."""
    if not SETTINGS_PAGE.exists():
        pytest.skip("frontend sources not present in this checkout")

    source = SETTINGS_PAGE.read_text()
    match = re.search(r"const CATEGORIES = \[(.*?)\n\];", source, re.S)
    assert match, "could not find CATEGORIES in SettingsPage.jsx"

    groups = set()
    for listing in re.findall(r"groups:\s*\[([^\]]*)\]", match.group(1)):
        groups.update(re.findall(r'"([^"]+)"', listing))
    assert groups, "parsed CATEGORIES but found no groups — parser is broken"
    return groups


# ── The four links in the chain ──────────────────────────────────────────────

def test_every_schema_key_is_writable():
    """
    A key absent from KNOWN_KEYS is rejected by PUT with a 400, so the UI
    renders the control and saving it fails.
    """
    assert not (SCHEMA_KEYS - KNOWN_KEYS)


def test_every_schema_key_has_a_default():
    """
    Without one the control renders empty and a user who never touches it
    saves a blank over whatever the code assumed.
    """
    assert not (SCHEMA_KEYS - set(DEFAULT_APP_SETTINGS))


def test_every_schema_group_is_rendered_by_a_category():
    """
    The gap that hid the Recycle Bin settings. A group no category lists
    is fetched by the page and drawn by nothing — the setting is present
    in the API, absent from the UI, and no test on either side notices.
    """
    groups = {field["group"] for field in SETTINGS_SCHEMA}
    unrendered = groups - _rendered_groups()

    assert not unrendered, (
        f"settings groups no category renders: {sorted(unrendered)} — add "
        f"them to CATEGORIES in SettingsPage.jsx or they are invisible"
    )


def test_every_setting_is_either_in_the_schema_or_deliberately_not():
    """
    The reverse direction. A setting with a default and no schema entry is
    invisible unless something renders it specially, and the exemption
    list is where that claim gets made explicitly.
    """
    missing = set(DEFAULT_APP_SETTINGS) - SCHEMA_KEYS - UNRENDERED_KEYS - WITHOUT_A_PAGE

    assert not missing, (
        f"settings with no schema entry and no bespoke UI: {sorted(missing)} "
        f"— add a SETTINGS_SCHEMA entry, or add to UNRENDERED_KEYS if "
        f"something else renders them"
    )


def test_the_exemptions_are_actually_rendered_somewhere():
    """
    Otherwise UNRENDERED_KEYS becomes a place to silence the test above by
    asserting the very thing it was supposed to check.
    """
    maintenance = FRONTEND / "components" / "settings" / "MaintenanceSection.jsx"
    if not maintenance.exists():
        pytest.skip("frontend sources not present in this checkout")

    source = maintenance.read_text()
    unrendered = [key for key in UNRENDERED_KEYS if key not in source]

    assert not unrendered, (
        f"exempted from the schema but not rendered by MaintenanceSection "
        f"either: {sorted(unrendered)}"
    )


def test_the_exemption_list_is_not_stale():
    """
    A key that gained a schema entry should leave the exemption list, or
    it quietly protects nothing while looking like it protects something.
    """
    stale = UNRENDERED_KEYS & SCHEMA_KEYS
    assert not stale, f"exempted keys that now have schema entries: {sorted(stale)}"


def test_what_is_without_a_page_has_none():
    """So that the exemption goes once a page shows it."""
    pages = (FRONTEND / "components" / "settings").glob("*.jsx")
    shown = {key for page in pages for key in WITHOUT_A_PAGE if key in page.read_text()}
    assert not shown, f"a page names them now: {sorted(shown)}"


# ── Sections the page hides while they are switched off ──────────────────────

def _switches():
    """{section: (its switch, the settings that stay in view while it is
    off)}, from SWITCHES in SettingsPage.jsx."""
    if not SETTINGS_PAGE.exists():
        pytest.skip("frontend sources not present in this checkout")

    match = re.search(r"const SWITCHES = \{\n(.*?)\n\};", SETTINGS_PAGE.read_text(), re.S)
    assert match, "could not find SWITCHES in SettingsPage.jsx"
    switches = {
        section: (key, set(re.findall(r'"([^"]+)"', paths)))
        for section, key, paths in re.findall(
            r'"([^"]+)": \{\s*key: "([^"]+)", paths: \[([^\]]*)\]', match.group(1))}
    assert len(switches) == match.group(1).count("key:"), "an entry of SWITCHES was not read"
    return switches


def test_a_section_is_hidden_by_a_switch_on_the_same_page():
    """
    A section shows only its switch while that is off. A switch misnamed in
    SWITCHES hides nothing, as the page has no value for it. One the page
    draws elsewhere, or does not draw, hides its section with no word on how
    to get it back.
    """
    fields = {field["key"]: field for field in SETTINGS_SCHEMA}
    pages = [re.findall(r'"([^"]+)"', listing) for listing in
             re.findall(r"groups:\s*\[([^\]]*)\]", SETTINGS_PAGE.read_text())]

    for section, (key, _) in _switches().items():
        assert fields[key]["type"] == "boolean"
        assert any({section, fields[key]["group"]} <= set(groups) for groups in pages), (
            f"{section} is hidden by {key}, which its page does not show")


def test_a_hidden_section_keeps_what_webhooks_read_in_view():
    """
    Webhooks are accepted with the switch off (test_webhook_enable_scope.py),
    so a setting they read still has an effect then, and a wrong value in one
    has to be somewhere it can be seen. Read from webhooks.py, so another one
    read there fails here until the page keeps it too.
    """
    from app.api.routes import webhooks

    group = {field["key"]: field["group"] for field in SETTINGS_SCHEMA}
    read = set(re.findall(r'cfg\.get\("(\w+)"', inspect.getsource(webhooks)))

    for section, (_, kept) in _switches().items():
        assert kept == {key for key in read if group[key] == section}


# ── The recycle bin settings specifically ────────────────────────────────────

def test_the_recycle_bin_settings_are_all_present():
    """
    Named explicitly, not because the derived tests above miss them, but
    because they were added in one commit and rendered in another — this
    is the test that would have failed in between.
    """
    expected = {"revert_enabled", "revert_retention_days",
                "revert_retention_max_gb", "revert_require_point"}

    assert expected <= SCHEMA_KEYS
    assert all(f["group"] == "Recycle Bin"
               for f in SETTINGS_SCHEMA if f["key"] in expected)


def test_the_retention_limits_accept_zero():
    """
    Zero means "no limit" for both, not "discard immediately". A min of 1
    would make the disable case unreachable from the UI.
    """
    limits = [f for f in SETTINGS_SCHEMA
              if f["key"] in ("revert_retention_days",
                              "revert_retention_max_gb")]

    assert len(limits) == 2
    for field in limits:
        assert field.get("min", 0) == 0, f"{field['key']} cannot be set to 0"


def test_the_job_timeout_accepts_zero():
    """
    0 turns the timeout off, as its description says, for jobs, Forge runs
    and reverts alike. A minimum of 1 would make that unreachable.
    """
    (timeout,) = [f for f in SETTINGS_SCHEMA if f["key"] == "job_timeout_minutes"]

    assert timeout.get("min") == 0


def test_every_integer_setting_declares_a_minimum():
    """
    The schema's minimum is what the server checks and what the Settings
    page clamps a field to, and an integer setting without one took any
    value: a negative Job Timeout stopped every job at once. A new integer
    setting has to say what its lowest sensible value is.
    """
    unbounded = [f["key"] for f in SETTINGS_SCHEMA
                 if f["type"] == "integer" and f.get("min") is None]

    assert unbounded == []


# ── Labels, and the Container Path pairs ─────────────────────────────────────
#
# Verified by mutation, 4 applied, 4 killed, each surviving the whole suite
# without these tests: the Movies label made the same as the TV one (killed
# by the uniqueness test), the TV example naming the wrong Sonarr path,
# Sonarr's placeholder back to /media, and the Movies example's Remuxarr
# file put in the TV folder (each killed by its service's example test).

def test_every_label_is_unique():
    """
    A label is also its control's accessible name (SettingInput uses it as
    the aria-label), so two settings sharing one are two controls a screen
    reader cannot tell apart. It came up with the Container Paths: worded
    alike, Sonarr's and Radarr's Remuxarr fields would both have been
    "Remuxarr's Container Path", on the same page.
    """
    labels = [field["label"] for field in SETTINGS_SCHEMA]
    repeated = sorted({label for label in labels if labels.count(label) > 1})

    assert not repeated, f"labels used by more than one setting: {repeated}"


# Each pair is one folder as the *arr's container names it (remote) and as
# Remuxarr's names it (local). The local field's description walks through an
# example; these read it back out. The remote field is named in it as a
# setting (between the markers setting_refs.mark writes), where it used to be
# "above".
EXAMPLE = re.compile(
    r"calls a file (?P<arr_file>/.+?) and Remuxarr calls it (?P<our_file>/.+?), "
    r"enter (?P<remote>/\S+) in \u27e6(?P<field>[^\u27e7]+)\u27e7 "
    r"and (?P<local>/\S+) here\.")


@pytest.mark.parametrize("service", ["sonarr", "radarr"])
def test_the_container_path_example_is_what_the_translation_does(service):
    """
    The example is the explanation, so it has to be right: entering the two
    paths it names turns its *arr file into its Remuxarr file and back,
    through the same function the webhooks and the rescan use, and the two
    paths it names are the fields' own placeholders, so the boxes and the
    sentence under them agree.

    The placeholders were /media and /media/tv, a folder and its own
    subfolder, which read as a typing slip rather than as two names for one
    folder. Two unrelated paths are pinned here too.
    """
    from app.core.pathmap import translate_path

    fields = {f["key"]: f for f in SETTINGS_SCHEMA}
    remote = fields[f"{service}_path_prefix_remote"]
    local = fields[f"{service}_path_prefix_local"]
    example = EXAMPLE.search(local["description"])
    assert example, f"{service}: no worked example in the description"

    assert example["field"] == remote["label"]
    assert (example["remote"], example["local"]) == (remote["placeholder"], local["placeholder"])
    assert translate_path(example["arr_file"], example["remote"], example["local"]) == example["our_file"]
    assert translate_path(example["our_file"], example["local"], example["remote"]) == example["arr_file"]

    a, b = remote["placeholder"], local["placeholder"]
    assert a != b and not b.startswith(a + "/") and not a.startswith(b + "/")


# ── Saying when a change reaches files already scanned ──────────────────────
#
# A routine scan skips a file whose size and mtime are unchanged, so a change
# to a setting the decision engine reads reaches only waiting jobs and files
# scanned afterwards; the rest keep their result until a scan that decides
# every file again (Re-check Scanned Files, or Force Full Rescan).
# Reproduced against a real server: with Keep Audio Languages narrowed from
# English and French to English, a routine scan left a seen file's French
# track in place and only Force Full Rescan removed it. Nothing said so
# outside the Force Full Rescan card, so the settings that work this way say
# it themselves now.

DECISION_SOURCE = Path(__file__).resolve().parent.parent / "app" / "core" / "decision.py"

# Read by analyze_file, but it only names the subtitles a job extracts:
# changing it can make no unchanged file need work, so a rescan would apply
# nothing and the note would mislead.
NAMING_ONLY = {"existing_srt_handling"}


def _settings_the_decision_engine_reads():
    source = DECISION_SOURCE.read_text()
    return {entry["key"] for entry in SETTINGS_SCHEMA
            if re.search(r"""["']%s["']""" % re.escape(entry["key"]), source)}


def test_the_rescan_note_covers_every_setting_the_decision_engine_reads():
    """
    Derived from decision.py, so a new setting the engine reads fails here
    until it carries the note or is added to NAMING_ONLY with its reason.
    """
    from app.api.routes.settings import APPLIES_ON_RESCAN

    reads = _settings_the_decision_engine_reads()

    assert NAMING_ONLY <= reads, "NAMING_ONLY names a setting decision.py does not read"
    assert APPLIES_ON_RESCAN == reads - NAMING_ONLY


def test_each_of_those_settings_says_it():
    from app.api.routes.settings import APPLIES_ON_RESCAN, RESCAN_NOTE

    described = {entry["key"]: entry["description"] for entry in SETTINGS_SCHEMA}

    assert all(described[key].endswith(RESCAN_NOTE) for key in APPLIES_ON_RESCAN)
    assert all(RESCAN_NOTE not in described[key] for key in NAMING_ONLY)


def test_the_note_names_the_card_that_applies_a_change():
    """
    The note sent readers to Force Full Rescan for two months after Re-check
    Scanned Files came, which does the same without probing every file. The
    card is looked for in the page's source, so renaming it there fails this.
    """
    from app.api.routes.settings import RESCAN_NOTE

    named = re.search(r"until you run (.+?) \(Settings, (.+?)\)\.$", RESCAN_NOTE)
    assert named, "the note no longer says what to run, and where"
    card, category = named.groups()
    assert card == "Re-check Scanned Files"

    maintenance = SETTINGS_PAGE.with_name("MaintenanceSection.jsx").read_text()
    assert re.search(rf"^\s*{re.escape(card)}\n\s*</div>", maintenance, re.M), (
        f"the Maintenance page has no card called {card}")
    assert f'label: "{category}"' in SETTINGS_PAGE.read_text()


def test_dry_run_says_what_it_does_not_cover():
    """
    AC3 Forge and reverts never consult Dry Run, by design (worker.py's
    _load_job_data): each is started by hand. The setting said no file would
    be modified, and both change one with it on, as the default settings of
    test_forge_selection_and_counts.py and test_revert_routes.py already have
    them do.
    """
    text = next(e["description"] for e in SETTINGS_SCHEMA
                if e["key"] == "dry_run_mode")
    assert "AC3 Forge and reverting a file are not covered" in text


def test_the_settings_page_is_told_which_saves_to_offer_a_recheck_for():
    """
    The Settings page offers a re-check after a save only for entries
    flagged rescan, so the flag has to mark exactly the settings the note
    is on.
    """
    from app.api.routes.settings import APPLIES_ON_RESCAN

    assert {entry["key"] for entry in SETTINGS_SCHEMA if entry.get("rescan")} == APPLIES_ON_RESCAN


def test_a_profile_can_change_every_setting_the_decision_engine_reads():
    """
    And no other. One missing from the list would be the main setting in every
    library, whatever a profile says (profiles.settings_for). The mark is for a
    page that edits profiles to know them by.
    """
    from app.core.profiles import PROFILE_SETTINGS

    assert PROFILE_SETTINGS == _settings_the_decision_engine_reads()
    assert {entry["key"] for entry in SETTINGS_SCHEMA if entry.get("profile")} == PROFILE_SETTINGS


def test_the_language_settings_carry_their_choices():
    """
    The keep lists' choices have regions, as keep_entry() saves a code with
    one. Primary Language is one code written into a track's tag, so it is
    offered the same languages and no region (setting_problem refuses one).
    """
    from app.core.langcodes import keep_list_choices, language_choices

    carried = {entry["key"]: entry["choices"] for entry in SETTINGS_SCHEMA
               if "choices" in entry}
    assert carried == {"keep_audio_languages": keep_list_choices(),
                       "keep_subtitle_languages": keep_list_choices(),
                       "undefined_language_value": language_choices()}


def test_the_languages_route_gives_the_choices_without_regions():
    """Declared before /{key}, which would otherwise look for a setting
    called languages. The Review page loads it for its language boxes."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.routes.settings import router
    from app.core.langcodes import language_choices

    app = FastAPI()
    app.include_router(router)
    reply = TestClient(app).get("/api/settings/languages")

    assert (reply.status_code, reply.json()) == (200, language_choices())
