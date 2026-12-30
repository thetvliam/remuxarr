"""
Deployment configuration for the recycle volume.

These are cheap file assertions, and they exist for one expensive reason:
the app decides whether the recycle bin is configured by asking whether
its directory exists. That works only because nothing creates the
directory except the user's own bind mount.

Adding /recycle to the Dockerfile's VOLUME list would look like a tidy-up
and would quietly break it. Docker creates an anonymous volume for any
declared VOLUME the user did not map, so the directory would exist
whether or not anyone chose where it lives — the readiness check would
report ready, revert sidecars would go to storage nobody sized, monitors
or backs up, and they would look fine right up until the volume was
pruned. Nothing in the Python suite can catch that, because from inside
the container the directory simply exists.

The rest pin that the volume is actually documented in the three places
a user would look, since a feature that requires a mount nobody mentions
is a feature that silently never turns on — and, since documenting a
variable is only half a promise, that the variable is genuinely read.

Verified by mutation, 6 applied, 6 killed:

  • /recycle added to the Dockerfile VOLUME list  → killed
  • the recycle mount removed from docker-compose → killed
  • the Unraid template entry removed             → killed
  • the template entry marked Required="true"     → killed
  • env_prefix removed from app/config.py         → killed
  • env_file removed from app/config.py           → killed

The template one is not pedantry: Unraid's template UI blocks the
container from starting on a missing required path, so marking it
required would force the recycle bin on every existing user at their next
template refresh, including those who deliberately do not want it.

The last two are recorded here because they survived the entire 1117-test
suite before these tests existed. Each is killed by its own assertion, not
by a collateral error: env_prefix by the two prefix tests (the value falls
back to its default, and a bare RECYCLE_DIR starts being honoured
instead), env_file by the dotenv test. The dotenv test also fails under
the env_prefix mutant, but with a pydantic extra_forbidden error rather
than its own assertion — it is the prefix tests that pin that one.

PUID, PGID and UMASK (issue #65), verified by mutation, 4 applied, 4
killed, each surviving the suite as it stood first:

  • the template's PUID defaulting to 1000 → killed by test_the_unraid_
                                             template_offers_puid_pgid_
                                             and_umask
  • the guide's table giving PUID as 1000  → killed by the same
  • the template's PUID marked required    → killed by the same
  • PUID missing from .env.example         → killed by test_env_example_
                                             documents_puid_pgid_and_umask

The optional /downloads path, verified by mutation, 11 applied, 11 killed,
all 11 together surviving the suite as it stood first:

  • its target renamed in the template       → killed by all four
  • a default host path in the template      → killed by test_the_unraid_
                                               downloads_path_maps_nothing_
                                               until_it_is_filled_in
  • the template's path marked required      → killed by the same
  • the template's path made writable        → killed by test_the_downloads_
                                               folder_is_only_ever_mapped_
                                               read_only
  • the compose file's line uncommented, or
    made writable                            → killed by the same
  • :ro dropped from the README's line       → killed by the same
  • Read Only dropped from the guide's table → killed by the same
  • the /mnt/user advice dropped from the
    template, or /mnt/cache from the guide   → killed by test_unraid_users_
                                               are_told_the_downloads_path_
                                               has_to_be_the_user_share
  • the setting suggesting another path      → killed by test_the_downloads_
                                               mapping_is_the_path_the_
                                               setting_suggests

What the user guides say (the six tests after the webhook URLs' one), verified by mutation, 17 applied, 17 killed, all
17 surviving the suite as it stood first, on the corrected guides:

  • the README's Backup & Danger Zone made Danger Zone, its Metadata section
    renamed, the bug report's Library & Processing made Library, the guide's
    Recycle Bin made Revert, its Subtitles made Captions, or the Settings
    page's Scheduled Scans card renamed → killed by test_every_settings_page_
                                          a_guide_names_exists
  • Keep Removed Tracks dropped from the
    README, or from the guide             → killed by test_every_guide_names_the_
                                            setting_that_turns_reverting_on
  • the guide's docker exec in lower case,
    the README's docker logs in capitals,
    the template's Name changed, or the
    quick reference's                     → killed by test_docker_commands_name_
                                            the_container_each_guide_creates
  • the guide's temp folder row removed,
    or a path added to the template alone → killed by test_the_unraid_guide_and_
                                            template_describe_the_same_container
  • an ARM platform added to publish.yml,
    or the README's x86-64 line dropped   → killed by test_the_guides_say_which_
                                            processors_the_image_is_for
  • the step naming the compose file's
    paths dropped                         → killed by test_building_from_source_
                                            says_which_paths_to_change

Not claimed: a Settings category renamed in the page alone is caught by the
frontend's tests as well.

What the developer docs list, verified by mutation, 4 applied, 4 killed, all
four surviving the 4137-test suite with the lists put right: a test module
dropped from tests/README.md, and one named there that does not exist, by
test_the_test_readme_names_every_test_module; an endpoint dropped from a route
module's list, and one listed that does not exist, by
test_a_route_module_lists_exactly_its_endpoints. GET /api/scan/excluded renamed
without its list is killed there too, but was already by test_exclude_scan.py.

The Docker Hub page, verified by mutation, 25 applied, 25 killed, all 25
surviving the 4147-test suite with only the sync's own test brought to the new
file:

  • the README's feature list pasted in,
    which takes it past 25,000 bytes      → killed by test_docker_hub_can_show_
                                            its_whole_page
  • enable-url-completion: false added to
    the workflow, or the page deleted     → killed by test_a_change_to_the_docker_
                                            hub_page_on_main_reaches_docker_hub
  • a relative link, one to a section the
    page does not have, to a file or an
    image that does not exist, or to a
    heading since renamed in the README,
    and the README's demo video line      → killed by test_every_link_on_the_
                                            docker_hub_page_leads_somewhere
  • a section or subsection renamed on
    the page, one added to the README, or
    the link to Building from source gone → killed by test_the_docker_hub_page_
                                            has_every_section_of_the_readme
  • /config or the downloads' :ro changed
    in its compose example, or the port
    or a new variable in the README's     → killed by test_the_docker_hub_page_
                                            gives_the_readmes_compose_example
  • a setting, the container's name or
    the 7 days changed on the page, or
    the 20GB in the README                → killed by test_the_docker_hub_page_
                                            gives_names_as_the_readme_does
  • the Radarr URL, Keep Removed Tracks
    or the x86-64 line dropped from it    → killed by the test of the guides that
                                            each belongs to
  • the page added to publish.yml's
    filter                                → killed by test_a_change_to_nothing_
                                            in_the_image_does_not_publish

The README and its detail in docs/, verified by mutation, 19 applied, 19
killed, all 19 surviving the suite as it stood first, with the Docker Hub
page's names looked for in docs/ as well:

  • the README's link to a page or to a
    heading that is not there, a heading
    of the page renamed, the page's link
    back wrong or written as from the top
    folder, and one within the README or
    the Unraid guide wrong                → killed by test_every_link_in_a_
                                            guide_leads_somewhere
  • every link to the page taken out of
    the README                            → killed by test_the_readme_leads_to_
                                            every_page_of_its_detail
  • hard links left out of the links at
    the README's top, or a section out of
    those at the page's                   → killed by test_a_guide_starts_with_
                                            a_link_to_each_of_its_sections
  • a Settings page, or a section of one,
    by a name it does not have            → killed by test_every_settings_page_
                                            a_guide_names_exists
  • a setting by another name, and a wrong
    default for one or for two at once    → killed by test_the_pages_give_
                                            settings_the_names_and_defaults_
                                            they_have
  • a setting or an integration's switch
    taken out of the page, and a setting
    renamed in the app alone              → killed by test_every_setting_that_
                                            decides_what_happens_to_a_file_is_
                                            in_a_guide
  • docs/ added to publish.yml's filter   → killed by test_a_change_to_nothing_
                                            in_the_image_does_not_publish

Not claimed: most settings renamed in the app are caught by test_setting_refs.py
or test_change_log.py as well. Not seen: a section named wrongly but beginning
with another's name, "Plex Backlog" for "Plex Analyze Backlog", as what follows
a name can be prose. The 47 older mutants of this file that aim at the README,
at the Docker Hub page or at a test changed since were run again then, 47
killed. The README's Metadata section and the list pasted into the Docker Hub
page were aimed at docs/features.md, where their text now is.

The README's four long sections on pages of their own, 19 applied, 19 killed,
all 19 surviving the suite as it stood first:

  • two paragraphs run together in the
    README, on a page in docs/ and on the
    Docker Hub page, and an item of a list
    grown too long                        → killed by test_no_paragraph_of_a_
                                            guide_is_too_long_to_read_on_a_
                                            phone
  • a codec left out of what fits an MP4,
    one named that does not, and one put
    in or taken out in the app            → killed by test_the_page_on_mp4_
                                            conversion_names_what_fits_one
  • the recycle bin's limits changed in
    the README, once each, in the Unraid
    guide, and the days in the app        → killed by test_every_guide_gives_
                                            the_recycle_bins_limits_as_they_
                                            are
  • docker exec and docker logs with
    Unraid's name on docs/docker.md       → killed by test_docker_commands_
                                            name_the_container_each_guide_
                                            creates
  • /recycle or the downloads mount left
    out of its SELinux note, and :ro,z
    written :ro:z                         → killed by test_the_selinux_labels_
                                            are_the_ones_the_compose_file_uses
  • the cover art's new place not told on
    docs/reverting.md                     → killed by test_the_known_
                                            limitations_of_a_revert_are_
                                            recorded
  • Keep Removed Tracks not named there
    where it says how to turn it on       → killed by test_every_guide_names_
                                            the_setting_that_turns_reverting_
                                            on

The 70 older ones that aim at the guides (the 47, and the 19 and 4 of the
README's first change) were run again then, 70 killed. Nine were aimed anew,
as their text had moved. The README's :ro,z is one of them, and now the same
edit as the one above. Keep Removed Tracks dropped from the Docker Hub page
survived at first: the page had come to name it in another section too, and the
test looks under the heading since.

test_the_image_starts_through_the_entrypoint's mutant, the ENTRYPOINT line
removed, is recorded in tests/test_entrypoint.py with the entrypoint's own.
"""
import ast
import importlib
import json
import posixpath
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent


def _read(name):
    path = ROOT / name
    if not path.exists():
        pytest.skip(f"{name} not present in this checkout")
    return path.read_text()


# The README's detail, on pages of its own.
_DOCS_PAGES = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "docs").glob("*.md"))


# ── The trap ─────────────────────────────────────────────────────────────────

def test_recycle_is_not_a_declared_docker_volume():
    """
    See the module docstring. An anonymous volume here would make a
    missing mount indistinguishable from a configured one.
    """
    dockerfile = _read("Dockerfile")

    volume_lines = [ln for ln in dockerfile.splitlines()
                    if ln.strip().startswith("VOLUME")]
    assert volume_lines, "no VOLUME instruction found — did the Dockerfile change?"
    assert not any("recycle" in ln for ln in volume_lines), (
        "/recycle is declared as a VOLUME; Docker will create an anonymous "
        "volume for it and the app can no longer tell a missing mount from "
        "a configured one"
    )


# ── Documented where a user would look ───────────────────────────────────────

def test_compose_maps_the_recycle_volume():
    compose = _read("docker-compose.yml")
    assert ":/recycle" in compose


def test_unraid_template_offers_the_recycle_path():
    template = _read("templates/remuxarr.xml")
    root = ET.fromstring(template)

    entries = [c for c in root.findall("Config") if c.get("Target") == "/recycle"]
    assert entries, "the Unraid template has no /recycle path mapping"


def test_unraid_recycle_path_is_optional():
    """
    Unraid blocks startup on a missing required path. Marking this
    required would force the recycle bin on at the next template refresh
    for every existing user, including those who do not want it.
    """
    root = ET.fromstring(_read("templates/remuxarr.xml"))
    entry = next(c for c in root.findall("Config") if c.get("Target") == "/recycle")

    assert entry.get("Required") == "false"


def test_unraid_config_and_recycle_defaults_are_siblings():
    """
    The template defaulted /config to the appdata root while the
    deployment guide put it in an appdata/remuxarr/config subfolder, so
    the two Unraid-facing documents disagreed about the same install.
    With the template's value /recycle landed inside /config, which puts
    the recycle bin's 20GB ceiling inside the directory CA Appdata Backup
    takes wholesale.

    Both are now subfolders and neither contains the other. The nesting
    check is the part worth keeping: pointing /recycle back inside
    /config would work perfectly, break nothing, and pass every other
    test here, which is exactly why it needs saying out loud.

    Compares the template against the guide rather than against a literal
    so the two cannot drift apart again silently - the failure mode this
    started as.
    """
    import re

    root = ET.fromstring(_read("templates/remuxarr.xml"))

    def default_for(target):
        entry = next(
            (c for c in root.findall("Config") if c.get("Target") == target), None
        )
        assert entry is not None, f"the Unraid template has no {target} mapping"
        value = (entry.get("Default") or "").rstrip("/")
        assert value, f"the Unraid template has no default host path for {target}"
        return value

    config = default_for("/config")
    recycle = default_for("/recycle")

    assert config != recycle, "/config and /recycle default to the same host path"
    assert not recycle.startswith(config + "/"), (
        f"the template nests /recycle ({recycle}) inside /config ({config}). "
        f"The recycle bin is bounded at 20GB by default, and under /config it "
        f"lands inside the appdata directory backup plugins take whole."
    )
    assert not config.startswith(recycle + "/"), (
        f"the template nests /config ({config}) inside /recycle ({recycle})"
    )

    guide = _read("UNRAID_DEPLOYMENT.md")
    for target, value in (("/config", config), ("/recycle", recycle)):
        # Boundary-anchored rather than a substring test: plain `in` lets a
        # truncated path pass by matching inside the longer correct one, so
        # a template saying .../conf satisfied a guide saying .../config.
        # Found by mutation; the substring form survived it.
        assert re.search(re.escape(value) + r"(?![\w/-])", guide), (
            f"the template defaults {target} to {value}, which does not appear "
            f"in UNRAID_DEPLOYMENT.md. Both describe the same install to the "
            f"same person, so they have to agree."
        )


def _downloads_entry():
    root = ET.fromstring(_read("templates/remuxarr.xml"))
    entry = next((c for c in root.findall("Config")
                  if c.get("Target") == "/downloads"), None)
    assert entry is not None, "the Unraid template has no /downloads path mapping"
    return entry


def test_the_unraid_downloads_path_maps_nothing_until_it_is_filled_in():
    """
    It is for the few who hold hard-linked files. Unraid uses a path's
    default when it is left empty, and creates that folder, so a default
    here would map one on every install. Read in xmlToCommand in Unraid's
    webgui (9c1f69f), not tried on a server.
    """
    entry = _downloads_entry()

    assert entry.get("Required") == "false"
    assert entry.get("Default") == ""
    assert not (entry.text or "").strip()


def test_the_downloads_folder_is_only_ever_mapped_read_only():
    """Somebody's seeding files, which Remuxarr has no business changing."""
    assert _downloads_entry().get("Mode") == "ro"
    for name in ("docker-compose.yml", "README.md"):
        lines = [line for line in _read(name).splitlines() if ":/downloads" in line]
        assert lines, f"{name} does not show the downloads mapping"
        for line in lines:
            assert re.search(r":/downloads:ro(?![\w/-])", line), f"{name}: {line.strip()}"
            assert line.strip().startswith("#"), (
                f"{name} maps a downloads folder for everyone who copies it: {line.strip()}")
    row = next(line for line in _read("UNRAID_DEPLOYMENT.md").splitlines()
               if line.lstrip().startswith("| `/downloads` |"))
    assert "`Read Only`" in row


def test_the_downloads_mapping_is_the_path_the_setting_suggests():
    """The same folder has to be named twice, in the container's settings and
    in Remuxarr's. The placeholder is what a user copies into the second."""
    from app.api.routes.settings import SETTINGS_SCHEMA

    field = next(f for f in SETTINGS_SCHEMA if f["key"] == "downloads_folders")

    assert field["placeholder"] == _downloads_entry().get("Target")


def test_unraid_users_are_told_the_downloads_path_has_to_be_the_user_share():
    """Measured: a deletion on the disk behind a user share is reported to
    nobody, so a mapping through /mnt/cache looks right and never works."""
    for place, text in (("the template", _downloads_entry().get("Description")),
                        ("the guide", _read("UNRAID_DEPLOYMENT.md"))):
        assert re.search(r"/mnt/user(?![\w-])", text) and "/mnt/cache" in text, place


def test_the_image_starts_through_the_entrypoint():
    """
    PUID, PGID and UMASK are read by app/entrypoint.py, which runs CMD in
    its place. Without the ENTRYPOINT line they would be accepted by
    Docker and Unraid and do nothing at all, and the container would go on
    running as root with nothing in its log to say so. Exec form, so the
    entrypoint, and through it uvicorn, is PID 1 rather than a child of a
    shell that does not pass on SIGTERM. CMD stays the uvicorn command the
    entrypoint is handed.
    """
    runtime = _read("Dockerfile").split("\nFROM python:", 1)[1]
    lines = runtime.splitlines()
    assert [l for l in lines if l.startswith("ENTRYPOINT")] == [
        'ENTRYPOINT ["python", "-m", "app.entrypoint"]'
    ], "the runtime stage does not start through app.entrypoint"
    assert (ROOT / "app" / "entrypoint.py").is_file()
    cmd = [l for l in lines if l.startswith("CMD")]
    assert len(cmd) == 1 and cmd[0].startswith('CMD ["uvicorn", "app.main:app"')


def test_the_build_stamps_its_identity_into_the_image():
    """
    /api/health reported a hardcoded "0.1.0" for the life of the project.
    It never changed, appeared nowhere in the UI, and made the bug report
    template's version field unanswerable while looking answered - the
    worst shape for a diagnostic, since a filled-in field stops anyone
    asking again.

    The chain has four links and any one breaking returns it silently to
    a default: publish.yml passes the args, the Dockerfile declares them
    in the runtime stage, the Dockerfile maps them onto REMUXARR_ names,
    and config.py reads them. A missing build-arg yields "dev"/"unknown",
    which is a plausible-looking answer rather than an error, so nothing
    downstream would notice.

    Checks the wiring rather than the values. What VERSION resolves to is
    a property of the ref being built and cannot be asserted from a
    checkout; that the plumbing is connected can.
    """
    dockerfile = _read("Dockerfile")
    runtime = dockerfile.split("FROM python:")[-1]

    for arg in ("VERSION", "COMMIT"):
        assert f"ARG {arg}" in runtime, (
            f"the runtime stage does not declare ARG {arg}. ARGs do not "
            f"cross FROM lines, so a build arg passed without this becomes "
            f"an empty string rather than an error."
        )
        assert f"REMUXARR_{arg}=${arg}" in runtime, (
            f"ARG {arg} is declared but never mapped onto REMUXARR_{arg}, "
            f"so config.py will not see it"
        )

    workflow = _read(".github/workflows/publish.yml")
    assert "build-args:" in workflow, (
        "publish.yml passes no build-args, so every published image reports "
        "the dev defaults"
    )
    for line in ("VERSION=${{ github.ref_name }}", "COMMIT=${{ github.sha }}"):
        assert line in workflow, f"publish.yml no longer passes {line}"

    from app.config import Settings

    fields = Settings.model_fields
    assert "VERSION" in fields and "COMMIT" in fields, (
        "config.py has no VERSION/COMMIT fields, so the stamped environment "
        "variables are read by nothing"
    )

    assert '"0.1.0"' not in _read("app/main.py"), (
        "app/main.py still hardcodes a version string; it should come from "
        "settings so the image reports the build it actually is"
    )


def test_unraid_template_offers_a_timezone_variable():
    """
    Unraid does not pass TZ to containers - its own Date & Time setting
    governs the host - so a template without this field leaves every
    Community Apps install on UTC with no way to change it short of
    adding the variable by hand.

    TZ decides when scheduled scans and the Plex analyze window fire,
    while displayed timestamps are stored in UTC and converted by the
    browser. So an unset zone produces no visible symptom: every clock in
    the UI reads correctly and the only evidence is a scan starting at
    the wrong hour. That is why the field has to exist rather than being
    left to the docs.

    Asserts optional-and-visible rather than checking the default. An
    empty default is deliberate, since seeding a city would be
    confidently wrong for most people, but it is a judgement that could
    reasonably be revisited; the field existing at all is not.
    """
    root = ET.fromstring(_read("templates/remuxarr.xml"))

    entry = next(
        (c for c in root.findall("Config") if c.get("Target") == "TZ"), None
    )
    assert entry is not None, (
        "the Unraid template declares no TZ variable, so a Community Apps "
        "install runs on UTC and scheduled scans fire at the wrong hour"
    )
    assert entry.get("Type") == "Variable", (
        f"TZ is declared as {entry.get('Type')!r}, not a Variable"
    )
    assert entry.get("Required") == "false", (
        "TZ is marked required, which blocks startup on a field that is "
        "legitimately empty - an unset zone is a working container on UTC"
    )
    assert entry.get("Display") == "always", (
        "TZ is hidden behind Unraid's Advanced view, where the people who "
        "most need it will not find it"
    )

    guide = _read("UNRAID_DEPLOYMENT.md")
    assert "TZ" in guide, (
        "the template offers a TZ variable that UNRAID_DEPLOYMENT.md never "
        "mentions; both describe the same install to the same person"
    )


def test_unraid_template_still_parses():
    """
    A malformed template is not rejected loudly by Unraid — it just fails
    to appear, which looks like the app not existing.
    """
    ET.fromstring(_read("templates/remuxarr.xml"))


def test_env_example_documents_the_recycle_dir():
    assert "REMUXARR_RECYCLE_DIR" in _read(".env.example")


def test_the_unraid_template_offers_puid_pgid_and_umask():
    """
    Unraid's nobody:users (99:100) with UMASK 000, the values Unraid's
    Sonarr template gives the same variables, and the values the guide's
    table tells someone setting the container up by hand. Not required: a
    required field cannot be cleared, and clearing both PUID and PGID is
    how a container goes back to running as root. Each value is one the
    entrypoint accepts, so the template cannot ship a container that stops
    at its first start.
    """
    from app import entrypoint

    root = ET.fromstring(_read("templates/remuxarr.xml"))
    guide = _read("UNRAID_DEPLOYMENT.md")
    for target, default in (("PUID", "99"), ("PGID", "100"), ("UMASK", "000")):
        entry = next((c for c in root.findall("Config")
                      if c.get("Target") == target), None)
        assert entry is not None, f"the Unraid template has no {target} variable"
        assert entry.get("Type") == "Variable"
        assert entry.get("Default") == default, (
            f"the template's {target} defaults to {entry.get('Default')!r}, "
            f"not {default!r}")
        assert (entry.text or "").strip() == default, (
            f"the template's {target} is filled in with {entry.text!r}, "
            f"not its default {default!r}")
        assert entry.get("Required") == "false", (
            f"{target} is required, so it cannot be cleared to run as root")
        assert re.search(rf"\|\s*`{target}`\s*\|\s*`{re.escape(default)}`\s*\|",
                         guide), (
            f"UNRAID_DEPLOYMENT.md's table does not give {target} as "
            f"{default}, as the template does")
    assert entrypoint.read_ids({"PUID": "99", "PGID": "100"}) == (99, 100)
    assert entrypoint.read_umask({"UMASK": "000"}) == 0


def test_env_example_documents_puid_pgid_and_umask():
    """Commented out, as unset is the default: root, as before."""
    text = _read(".env.example")
    for name in ("PUID", "PGID", "UMASK"):
        assert re.search(rf"^# {name}=\d+$", text, re.M), (
            f".env.example does not show {name}")


# ── The other half of that promise ───────────────────────────────────────────
#
# The test above proves REMUXARR_RECYCLE_DIR is documented. Nothing proved it
# was read. That gap is not theoretical: removing env_prefix from
# app/config.py passed all 1117 tests, because the one place the suite
# depends on the prefix (conftest.py's REMUXARR_DATABASE_PATH) falls back to
# the production default /config/remuxarr.db, and a runner that can write
# /config gets a green suite while every documented override silently does
# nothing. On a runner that cannot, it dies with a permission error — a
# failure that says nothing about the actual cause.
#
# These instantiate a fresh Settings rather than reading app.config.settings,
# and deliberately do NOT reload app.config: that rebinds `settings` to a new
# object while every module that already imported it keeps the old one, which
# breaks later tests in ways that look unrelated. A new instance reads the
# environment the same way without touching the shared one.

def test_prefixed_environment_variables_are_actually_read(tmp_path,
                                                          monkeypatch):
    """
    The container's whole configuration surface is REMUXARR_* variables.
    If the prefix stops being applied they are all ignored at once, in
    silence, and every setting reports its default as though the user had
    configured nothing.
    """
    from app.config import Settings

    # chdir first: a developer with a real .env in the repo root would
    # otherwise have its values folded in, and the assertion below would be
    # testing their machine rather than this code.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("REMUXARR_RECYCLE_DIR", "/probe/from-env")

    assert Settings().RECYCLE_DIR == "/probe/from-env"


def test_an_unprefixed_variable_is_not_read(tmp_path, monkeypatch):
    """
    The failure mode above has a second half worth pinning separately.
    Dropping env_prefix does not just ignore REMUXARR_RECYCLE_DIR — it
    starts honouring a bare RECYCLE_DIR instead, so an unrelated variable
    in the host environment silently becomes app configuration.
    """
    from app.config import Settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RECYCLE_DIR", "/probe/unprefixed")

    assert Settings().RECYCLE_DIR == "/recycle"


def test_the_dotenv_file_is_read(tmp_path, monkeypatch):
    """
    README's "Building from source" tells the user to `cp .env.example .env`
    and edit it. If env_file goes away that instruction becomes a no-op:
    the file is still there, still looks configured, and is never opened.
    """
    from app.config import Settings

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("REMUXARR_RECYCLE_DIR=/probe/from-dotenv\n")

    assert Settings().RECYCLE_DIR == "/probe/from-dotenv"


# ── Documentation ────────────────────────────────────────────────────────────

def test_the_readme_describes_reverting():
    """
    A feature that needs a volume mounted and is off by default is one
    nobody discovers on their own. The volume was documented from the
    start; the behaviour was not, for a dozen commits.
    """
    readme = _read("README.md")

    assert "## Reverting a processed file" in readme
    # The parts someone has to know before turning it on: what it costs,
    # and that it needs a mount.
    assert "/recycle" in readme
    assert "Settings → Recycle Bin" in readme


def test_readme_images_use_absolute_urls():
    """
    Relative paths work on GitHub and break everywhere else.

    Docker Hub showed the README when this was written, and renders what it
    shows with no repository context — a relative src resolves against
    docker.com and 404s. The failure is invisible from inside the repo,
    because the same markup looks correct on GitHub, so nothing catches it
    until someone looks at the other page. Docker Hub has a page of its own
    now (see "What Docker Hub shows" below), with a shorter copy of this
    table in it.

    Applies to href as much as src: a relative link on a screenshot is
    just as dead there.
    """
    import re

    readme = _read("README.md")
    table = readme[readme.index("<table>"):readme.index("</table>")]

    relative = [
        m.group(2) for m in re.finditer(r'(src|href)="([^"]+)"', table)
        if not m.group(2).startswith(("http://", "https://"))
    ]

    assert not relative, (
        f"relative URLs in the screenshot table: {relative} — these break "
        f"wherever the table is shown without repo context, Docker Hub for one"
    )


def test_the_known_limitations_of_a_revert_are_recorded():
    """
    Both are cases where a revert produces a valid file that differs from
    the original. Left undocumented, each looks like a bug to whoever
    hits it first. Looked for where they are told, as the README names cover
    art and attachments for other reasons.
    """
    page = _read("docs/reverting.md")
    told = page[page.index("## What comes back differently"):].lower()

    assert "cover art" in told
    assert "attachment" in told


def test_the_webhook_urls_are_given_where_a_user_sets_them_up():
    """
    Every webhook route, by its real path, in the README, its short version
    on Docker Hub, the Unraid guide and the Settings page.

    For a long time none of them gave the URL at all, so connecting
    Sonarr or Radarr meant reading the source. The paths are read from the
    router rather than written out here: renaming a route then fails this
    until every place a user is told the URL agrees with it, instead of
    leaving the instructions pointing at an endpoint that answers 404.

    Verified by mutation, 2 applied, 2 killed, both of which survived the
    whole 1841-test suite before this existed: the Sonarr route renamed,
    and the Radarr URL removed from the README. The rename survived because
    every webhook test calls the handler function directly; nothing else
    goes through the URL Sonarr is given.
    """
    from app.api.routes import webhooks
    from app.api.routes.settings import SETTINGS_SCHEMA

    urls = sorted(route.path for route in webhooks.router.routes
                  if "POST" in getattr(route, "methods", ()))
    assert urls, "no webhook routes found"

    places = {
        "README.md": _read("README.md"),
        "DOCKERHUB.md": _read("DOCKERHUB.md"),
        "UNRAID_DEPLOYMENT.md": _read("UNRAID_DEPLOYMENT.md"),
        "the Settings page": " ".join(f.get("description", "") for f in SETTINGS_SCHEMA),
    }
    missing = [f"{url} in {where}" for url in urls
               for where, text in places.items() if url not in text]
    assert not missing, "webhook URL not given: " + "; ".join(missing)


# Pages the guides name that belong to another program: Sonarr's and Radarr's
# webhook page, and the time zone on the Unraid host.
_OTHER_PROGRAMS_PAGES = ("Connect", "Date & Time")


def _settings_pages():
    """{category: [the sections in it]}, from the Settings page's source. A
    category drawn by a component of its own lists no groups there, so its
    sections are the card titles in that component."""
    folder = "frontend/src/components/settings"
    pages = {}
    for label, groups in re.findall(
            r'\{ id: "\w+",\s+label: "([^"]+)",\s+(?:groups: \[([^\]]*)\]|custom: "\w+")',
            _read(f"{folder}/SettingsPage.jsx")):
        pages[label] = re.findall(r'"([^"]+)"', groups)
    pages["Maintenance & Logs"] = re.findall(
        r"^\s*([A-Z][\w -]+)\n\s*</div>",
        _read(f"{folder}/MaintenanceSection.jsx"), re.M)
    return pages


def _starts_with_one_of(text, names):
    """The longest of `names` that `text` begins with, whole words only."""
    return next((n for n in sorted(names, key=len, reverse=True)
                 if re.match(re.escape(n) + r"(?![\w/]| &)", text)), None)


@pytest.mark.parametrize("name", ["README.md", "UNRAID_DEPLOYMENT.md",
                                  ".github/ISSUE_TEMPLATE/bug_report.md",
                                  *_DOCS_PAGES])
def test_every_settings_page_a_guide_names_exists(name):
    """
    The README sent readers to a Danger Zone page and the bug report template
    to a Library one, and the Settings page has neither by that name. The
    names are read from its source, so renaming one there fails this until
    the guides follow.
    """
    pages = _settings_pages()
    # Markdown's bold marks and line breaks fall anywhere in a path.
    text = " ".join(_read(name).replace("*", "").split())

    places = [text[m.end():m.end() + 80]
              for m in re.finditer("Settings → ", text)]
    assert places, f"{name} names no Settings page, so this checks nothing"

    wrong = []
    for place in places:
        page = _starts_with_one_of(place, [*pages, *_OTHER_PROGRAMS_PAGES])
        if page is None:
            wrong.append(place)
            continue
        # "→ Audio", "→ Audio / Subtitles" and "→ Audio / → Subtitles".
        rest = place[len(page):]
        while step := re.match(r" (?:/ )?→ | / ", rest):
            section = _starts_with_one_of(rest[step.end():], pages.get(page, ()))
            if section is None:
                wrong.append(place)
                break
            rest = rest[step.end() + len(section):]
    assert not wrong, f"{name} names Settings pages that do not exist: {wrong}"


def test_every_guide_names_the_setting_that_turns_reverting_on():
    """
    Reverting is off by default, and mapping /recycle does not turn it on.
    Neither the README nor the Unraid guide named the setting that does, and
    the guide read as if the mapping were enough.
    """
    from app.api.routes.settings import SETTINGS_SCHEMA

    label = next(f["label"] for f in SETTINGS_SCHEMA
                 if f["key"] == "revert_enabled")
    # Under the heading where someone looks for it, as a guide can name the
    # setting elsewhere for another reason.
    for name, heading in (("README.md", "## Reverting a processed file"),
                          ("DOCKERHUB.md", "## Reverting a processed file"),
                          ("docs/reverting.md", "## Turn it on"),
                          ("UNRAID_DEPLOYMENT.md", "### By hand")):
        told = re.split(r"^##", _read(name).partition(f"\n{heading}\n")[2],
                        maxsplit=1, flags=re.M)[0]
        assert f"**{label}**" in told, f"{name}, {heading}"


def test_every_guide_gives_the_recycle_bins_limits_as_they_are():
    """
    How long a removed track is kept is what someone plans by, and four
    guides say it. The Docker Hub page's figures were held to the README's,
    and nothing held either to the app.
    """
    from app.database.session import DEFAULT_APP_SETTINGS

    limits = {("day", str(DEFAULT_APP_SETTINGS["revert_retention_days"])),
              ("GB", str(DEFAULT_APP_SETTINGS["revert_retention_max_gb"]))}
    for name in ("README.md", "DOCKERHUB.md", "UNRAID_DEPLOYMENT.md", "docs/reverting.md"):
        told = {(unit, number) for number, unit in
                re.findall(r"\b(\d+) ?(day|GB)s?\b", _read(name))}
        assert told == limits, f"{name} gives other limits than the app has"


def test_docker_commands_name_the_container_each_guide_creates():
    """
    Docker's container names are case-sensitive (tried with a real daemon),
    and the two guides give the container different ones: Unraid's template
    calls it Remuxarr, the compose example remuxarr. The Unraid guide's
    docker exec used the compose one, and failed with "No such container".
    """
    def commanded(text):
        return set(re.findall(r"`docker (?:exec|logs) ([\w.-]+)", text))

    guide, readme = _read("UNRAID_DEPLOYMENT.md"), _read("README.md")
    unraid = ET.fromstring(_read("templates/remuxarr.xml")).findtext("Name")
    compose = re.search(r"container_name: (\S+)", readme).group(1)

    assert commanded(guide) == {unraid}
    assert commanded(readme) == commanded(_read("docs/docker.md")) == {compose}
    # Where the guide gives the name: its table and its quick reference.
    assert f"| Name | `{unraid}` |" in guide
    assert re.search(rf"^Name: +{re.escape(unraid)}$", guide, re.M)


def test_the_unraid_guide_and_template_describe_the_same_container():
    """
    Community Apps fills the container in from the template; the guide's
    tables are for someone adding it by hand. Each has to offer what the
    other does, or the two installs differ.
    """
    guide = _read("UNRAID_DEPLOYMENT.md")
    by_hand = guide[guide.index("### By hand"):
                    guide.index("## 2. First-time configuration")]
    in_guide = set(re.findall(r"^ *\| `([^`]+)` \|", by_hand, re.M))
    in_template = {c.get("Target") for c in
                   ET.fromstring(_read("templates/remuxarr.xml")).findall("Config")}
    assert in_guide == in_template


def test_the_guides_say_which_processors_the_image_is_for():
    """
    The image is built for x86-64 alone, as publish.yml explains, and nothing
    said so to someone about to pull it on an ARM machine. A `platforms:` line
    there means the README and the Docker Hub page have to change with it.
    """
    for name in ("README.md", "DOCKERHUB.md"):
        assert "x86-64 (amd64) only" in _read(name), name
    assert not re.search(r"^\s*platforms:", _read(".github/workflows/publish.yml"),
                         re.M), (
        "publish.yml builds for more than the guides say the image is for")


def test_building_from_source_says_which_paths_to_change():
    """
    The bundled compose file maps placeholder library paths. The README's
    steps for building from source went straight from the clone to
    `docker compose up` without mentioning them.
    """
    mapped = re.findall(r"^\s*- (/path/to/[^:]+):", _read("docker-compose.yml"), re.M)
    assert mapped, "docker-compose.yml maps no placeholder paths"
    readme = _read("README.md")
    steps = re.split(r"^##+ ", readme[readme.index("### Building from source") + 4:],
                     maxsplit=1, flags=re.M)[0]
    missing = [path for path in mapped if f"`{path}`" not in steps]
    assert not missing, f"not said to change: {missing}"


def test_the_test_readme_names_every_test_module():
    """
    tests/README.md says what each module covers. 23 of 174 had been added
    without a word there, and nothing noticed.
    """
    named = set(re.findall(r"\btest_\w+\.py\b", _read("tests/README.md")))
    present = {p.name for p in (ROOT / "tests").glob("test_*.py")}
    assert not present - named, (
        f"tests/README.md does not say what these cover: {sorted(present - named)}")
    assert not named - present, (
        f"tests/README.md names modules that do not exist: {sorted(named - present)}")


def _route_modules_with_a_list():
    """The module name and the endpoints its docstring lists, for each route
    module whose docstring lists any, one to a line: "GET  /api/scan/status"."""
    listed = []
    for path in sorted((ROOT / "app" / "api" / "routes").glob("*.py")):
        doc = ast.get_docstring(ast.parse(path.read_text())) or ""
        lines = re.findall(r"^(GET|POST|PUT|DELETE)\s+(/api/\S+)", doc, re.M)
        if lines:
            listed.append(pytest.param(path.stem, lines, id=path.stem))
    return listed


@pytest.mark.parametrize("name, listed", _route_modules_with_a_list())
def test_a_route_module_lists_exactly_its_endpoints(name, listed):
    """
    The list at the top of a route module is where its endpoints are looked
    up. Two of the lists had each missed one. A path parameter's name and a
    slash at the end do not count.
    """
    module = importlib.import_module(f"app.api.routes.{name}")

    def plain(method, path):
        return method, re.sub(r"\{\w+\}", "{}", path).rstrip("/")

    real = {plain(method, route.path) for route in module.router.routes
            for method in route.methods}
    assert {plain(*entry) for entry in listed} == real


def test_the_documented_test_counts_are_current():
    """
    tests/README.md is the only place either count is written down, and
    this is what keeps it true. Counting here is cheap and the failure
    message says what to write.

    It used to check the root README.md too, because that file quoted the
    same two numbers. Holding one number in two files means updating both
    for every new test module, and the cost of missing one is a page that
    contradicts itself — the frontend count in particular sat in both and
    was easy to update in one and forget in the other. The root README no
    longer quotes any test count at all, so there is nothing there to
    check; its Development section describes what the two suites cover
    without sizing them, and already links here for the detail. If a
    number reappears in that file, this test will not notice, which is
    the accepted cost of not having to keep two copies in step.

    Deliberately tolerant on the test count: this fails when a number is
    stale by enough to mislead, not when a single test is added.

    Exact on the file count, and the difference is the point. That number
    drifted from 54 to 56 without two modules being added, because 56 is
    what you get counting .py files under tests/ — conftest.py and
    sample_library/parse_ffprobe_dump.py included, neither of which holds
    a test. Both readings were defensible while neither was written down.
    A tolerance of even two would have let exactly that drift through, so
    there is none: the count is the modules pytest collects, and adding a
    test file is a large enough event to update a number for.
    """
    import re
    import subprocess

    root = Path(__file__).resolve().parent.parent
    collected = subprocess.run(
        ["python3", "-m", "pytest", "--collect-only", "-q",
         "-p", "no:cacheprovider"],
        cwd=root, capture_output=True, text=True,
    )
    match = re.search(r"(\d+) tests? collected", collected.stdout)
    if not match:
        pytest.skip("could not determine the collected test count")
    actual = int(match.group(1))

    modules = {
        line.split("::", 1)[0]
        for line in collected.stdout.splitlines()
        if "::" in line and line.startswith("tests/")
    }
    if not modules:
        pytest.skip("could not determine the collected module list")
    actual_files = len(modules)

    name = "tests/README.md"
    text = _read(name)

    quoted = re.search(r"(\d[\d,]*) tests across", text)
    assert quoted, f"{name} no longer quotes a backend test count"
    claimed = int(quoted.group(1).replace(",", ""))
    assert abs(claimed - actual) <= 25, (
        f"{name} claims {claimed} backend tests; there are {actual}"
    )

    quoted_files = re.search(r"tests across ([\d,]+) (?:test )?files", text)
    assert quoted_files, (
        f"{name} no longer quotes a backend test file count"
    )
    claimed_files = int(quoted_files.group(1).replace(",", ""))
    assert claimed_files == actual_files, (
        f"{name} claims {claimed_files} test files; pytest collects "
        f"{actual_files}. Count collected modules, not .py files under "
        f"tests/ — conftest.py and the helpers beside it hold no tests and "
        f"are not counted."
    )


def test_the_documented_install_commands_include_the_app_dependencies():
    """
    Both READMEs tell a newcomer how to install before running the suite,
    and both named only tests/requirements-test.txt. That file holds
    pytest, pytest-cov and the TestClient HTTP backend — no fastapi, no
    sqlalchemy, no pydantic-settings — so following the instructions
    verbatim in a clean environment dies at collection on 29 of the 54
    modules before a single test runs.

    It survived precisely because nobody who could have noticed ever runs
    it: anyone with a working checkout already has the app dependencies
    installed, so the short form appears to work for every person in a
    position to spot that it does not.

    Asserted against every pip line in the file rather than one known
    snippet, and satisfied by any one of them, so the two-command form
    passes too: requirements.txt on one line and the test extras on
    another.
    """
    for name in ("README.md", "tests/README.md"):
        installs = [
            line for line in _read(name).splitlines() if "pip install" in line
        ]
        assert installs, f"{name} no longer documents an install command"
        assert any("-r requirements.txt" in line for line in installs), (
            f"{name} documents installing only the test extras. Without "
            f"requirements.txt there is no fastapi, sqlalchemy or "
            f"pydantic-settings, so pytest cannot import app/ and the run "
            f"ends at collection."
        )


def test_ci_and_the_image_build_the_frontend_on_the_same_node_major():
    """
    The image moved to node:24-slim when Node 20 went end-of-life, and the
    CI job stayed on 20, so for a while the frontend suite was verified on
    one major and shipped on another. Nothing caught it because nothing
    compared the two files.

    That gap is worse than it sounds: a Node-major behaviour difference
    shows up as a passing CI run and a broken image, which is the failure
    mode with the longest feedback loop available - it reaches users
    before it reaches anyone who could fix it.

    Compares only the major. The Dockerfile pins a tag (node:24-slim) and
    setup-node takes a major ("24") that resolves to whatever is current
    at run time, so the patch versions legitimately differ and asserting
    on them would fail constantly for no reason.
    """
    import re

    dockerfile = _read("Dockerfile")
    from_line = re.search(r"FROM node:(\d+)[.\-]", dockerfile)
    assert from_line, "Dockerfile no longer pins a node: base image for the UI build"
    image_major = from_line.group(1)

    workflow = _read(".github/workflows/ci.yml")
    pinned = re.search(r"node-version:\s*[\"']?(\d+)", workflow)
    assert pinned, "ci.yml no longer pins a node-version"
    ci_major = pinned.group(1)

    assert image_major == ci_major, (
        f"the image builds the frontend on Node {image_major} and CI tests "
        f"it on Node {ci_major}. Bring them together, or the suite is not "
        f"testing what ships."
    )


def test_ci_the_image_and_sonar_name_the_same_python():
    """
    Three files name the Python the backend runs on: the image's base
    (python:X.Y-slim), CI's setup-python, and Sonar's analysis version.
    They moved from 3.12 to 3.14 together, and nothing compared them
    before, which is how the frontend's Node versions came apart (the test
    above). A suite passing on one minor version says little about another:
    3.13 and 3.14 each added warnings this suite now treats as errors.

    Compares major.minor, the part all three files name. The Dockerfile's
    tag and setup-python both take a minor and resolve the patch release at
    build time.
    """
    import re

    image = re.search(r"^FROM python:(\d+\.\d+)-", _read("Dockerfile"), re.MULTILINE)
    assert image, "Dockerfile no longer builds on a python:X.Y- base image"

    ci = re.search(r"python-version:\s*[\"']?(\d+\.\d+)[\"']?\s*$",
                   _read(".github/workflows/ci.yml"), re.MULTILINE)
    assert ci, "ci.yml no longer pins a python-version"

    sonar = re.search(r"^sonar\.python\.version=(\d+\.\d+)\s*$",
                      _read("sonar-project.properties"), re.MULTILINE)
    assert sonar, "sonar-project.properties no longer declares sonar.python.version"

    versions = {"the image": image.group(1), "CI": ci.group(1), "Sonar": sonar.group(1)}
    assert len(set(versions.values())) == 1, (
        f"the backend's Python is named three ways: {versions}. The image is "
        f"what ships, so CI has to test that version and Sonar analyse it."
    )


def test_ci_and_the_image_install_the_frontend_from_the_lockfile():
    """
    The image ran `npm install --frozen-lockfile 2>/dev/null || npm
    install`, and CI ran `npm install`. --frozen-lockfile is Yarn's; npm
    has no such option, so both resolved fresh from package.json's ranges on
    every run and rewrote the lock as they went. The committed lock fell so
    far behind that npm ci refused it: the test tooling, the fonts and two
    @babel versions were missing or too old. npm ci installs what the lock
    records and fails when it does not match package.json.

    Verified by mutation with the lock test below, 4 applied, 4 killed, each
    surviving the suite as it stood (2042 tests) first: the Dockerfile's old
    install line and ci.yml's npm install, here; a dependency missing from
    the lock's root entry and a stale range in it, there.
    """
    import re

    installs = {
        "Dockerfile": re.findall(r"^RUN .*\bnpm (\w+)", _read("Dockerfile"), re.M),
        ".github/workflows/ci.yml": re.findall(
            r"^\s*run: .*\bnpm (\w+)", _read(".github/workflows/ci.yml"), re.M),
    }
    for name, commands in installs.items():
        assert "ci" in commands, f"{name} no longer installs the frontend with npm ci"
        assert "install" not in commands, (
            f"{name} runs npm install, which ignores the lock and rewrites it")


def test_the_frontend_lockfile_matches_package_json():
    """
    The drift npm ci now fails on, caught before a push: package.json edited
    and the lock not regenerated with it. Compared at the lock's root entry,
    where npm records package.json's own ranges, so this needs no network
    and no install. The rest of the tree is npm ci's to check in CI.
    """
    package = json.loads(_read("frontend/package.json"))
    lock = json.loads(_read("frontend/package-lock.json"))
    root = lock["packages"][""]

    for field in ("dependencies", "devDependencies"):
        assert root.get(field, {}) == package.get(field, {}), (
            f"frontend/package-lock.json's {field} do not match package.json. "
            f"Run `npm install` in frontend/ and commit the lock with the "
            f"package.json change.")


def test_the_release_notes_file_is_shipped_in_the_image():
    """
    The route resolves RELEASE_NOTES.md from its own __file__, four
    directories up, which is /app in the container. The Dockerfile copies
    app/ and the built UI and nothing else from the repo root, so without
    an explicit COPY the file is simply absent.

    The endpoint handles that by reporting no notes — deliberately, so a
    source checkout without the file still runs. Which means the whole
    feature would fail in exactly the way it exists to prevent: silently,
    with users told nothing, and nothing in the logs to say why.
    """
    assert "COPY RELEASE_NOTES.md" in _read("Dockerfile")


# ── The FFmpeg build ───────────────────────────────────────────────────────
#
# The image and CI both download one exact BtbN build of FFmpeg, named by
# three values written in each file: the release tag, the version the
# binary reports, and the archive's SHA-256. The Dockerfile's stage 2
# comment says why the tag is a month-end one and how to move it.
#
# The image followed BtbN's floating "latest" release before this, rebuilt
# daily from the tip of the 8.1 branch, so two builds of the same commit
# could ship different FFmpeg; and before that a daily tag, which BtbN
# deleted after 14 days and which broke a build. These tests keep both
# mistakes from coming back, and give notice before the pinned build
# reaches the end of BtbN's two years.
#
# Verified by mutation, 14 applied, 14 killed, each surviving first every
# test that reads either file (four test files): a daily tag in one file and in both, the
# checksum or version differing between the files, the checksum check
# removed from either, either URL back on the floating release, the image's
# asset name back on it, the tag dropped from CI, either version check
# loosened to the 8.1 branch, the version not reaching CI's confirm step,
# and a month-end pin within 90 days of deletion.

_FFMPEG_FILES = ("Dockerfile", ".github/workflows/ci.yml")
_FFMPEG_PIN_FIELDS = ("FFMPEG_TAG", "FFMPEG_VERSION", "FFMPEG_SHA256")
_FFMPEG_TAG_FORM = r"autobuild-(\d{4})-(\d{2})-(\d{2})-\d{2}-\d{2}"
# How long before BtbN's deletion date the suite starts failing.
_FFMPEG_NOTICE_DAYS = 90


def _ffmpeg_pin(name):
    """The three pinned values as one file writes them: `FFMPEG_TAG="..."`
    in the Dockerfile's shell, `FFMPEG_TAG: ...` in the workflow's env."""
    import re

    text = _read(name)
    pin = {}
    for field in _FFMPEG_PIN_FIELDS:
        found = re.findall(rf'^\s*{field}(?:=|:[ \t]*)"?([^"\s;]+)', text, re.M)
        assert len(found) == 1, (
            f"{name} should set {field} once, and sets it {len(found)} times")
        pin[field] = found[0]
    return pin


def _ffmpeg_tag_date(tag):
    import datetime
    import re

    match = re.fullmatch(_FFMPEG_TAG_FORM, tag)
    assert match, (
        f"FFMPEG_TAG is {tag!r}, not a dated autobuild-YYYY-MM-DD-HH-MM tag. "
        f"A floating tag such as 'latest' ships whatever BtbN built that day.")
    return datetime.date(*(int(part) for part in match.groups()))


def test_ci_installs_the_ffmpeg_build_the_image_ships():
    """
    CI installs FFmpeg so the tests run against the binary users get. That
    is only true while the two files name the same build, and nothing but
    this compares them.
    """
    pins = {name: _ffmpeg_pin(name) for name in _FFMPEG_FILES}
    image, ci = pins["Dockerfile"], pins[".github/workflows/ci.yml"]
    assert image == ci, (
        f"the image pins FFmpeg {image} and CI pins {ci}. Change both "
        f"together, or the suite is not testing what ships.")

    _ffmpeg_tag_date(image["FFMPEG_TAG"])
    assert len(image["FFMPEG_SHA256"]) == 64 and all(
        c in "0123456789abcdef" for c in image["FFMPEG_SHA256"]), (
        "FFMPEG_SHA256 is not a lowercase hex SHA-256")


def test_both_ffmpeg_installs_download_the_pinned_asset():
    """
    The pinned values only matter if the download is built from them. Each
    file must fetch the asset named by FFMPEG_VERSION from the release named
    by FFMPEG_TAG, and nothing from BtbN's floating "latest" release.
    """
    for name in _FFMPEG_FILES:
        text = _read(name)
        assert 'asset="ffmpeg-${FFMPEG_VERSION}-linux64-gpl-8.1.tar.xz"' in text, (
            f"{name} no longer names the asset from FFMPEG_VERSION")
        assert ('"https://github.com/BtbN/FFmpeg-Builds/releases/download/'
                '${FFMPEG_TAG}/${asset}"') in text, (
            f"{name} no longer downloads from the release named by FFMPEG_TAG")
        code = [line for line in text.splitlines()
                if not line.lstrip().startswith("#")]
        floating = [line.strip() for line in code
                    if "/latest/" in line or "-latest-" in line]
        assert not floating, (
            f"{name} downloads from BtbN's floating latest release, which is "
            f"rebuilt every day: {floating}")


def test_both_ffmpeg_installs_check_the_checksum_and_version():
    """
    The checksum is what makes the pin exact: without it a re-uploaded or
    truncated asset installs silently. The version check proves the binary
    runs, and it checks the exact build, not just the 8.1 branch, so the
    wrong build cannot pass it. The image checks ffmpeg and ffprobe; CI
    checks the archive's ffmpeg, then ffmpeg and ffprobe on the PATH.
    """
    import re

    expected_version_checks = {"Dockerfile": 2, ".github/workflows/ci.yml": 3}
    for name in _FFMPEG_FILES:
        text = _read(name)
        assert re.search(r'echo "\$\{FFMPEG_SHA256\}  [^"]+" \| sha256sum -c -', text), (
            f"{name} no longer checks the download against FFMPEG_SHA256")
        exact = text.count('grep -qF "version ${FFMPEG_VERSION}-"')
        assert exact == expected_version_checks[name], (
            f"{name} checks the exact FFmpeg version {exact} times, expected "
            f"{expected_version_checks[name]}")
        loose = re.findall(r"grep -q\w* ['\"]version n[\d.]+['\"]", text)
        assert not loose, (
            f"{name} accepts any build of a branch, not the pinned one: {loose}")


def test_ci_steps_that_check_the_ffmpeg_version_can_see_it():
    """
    A step's env applies to that step only, so the confirm step learns
    FFMPEG_VERSION from $GITHUB_ENV, written by the install step. Without
    that it runs with the variable unset: `set -u` fails it, and without
    `set -u` it would grep for "version -" and fail with no clue why.
    """
    import re

    text = _read(".github/workflows/ci.yml")
    steps = re.split(r"^\s*- name: ", text, flags=re.M)[1:]
    exported = False
    users = 0
    for step in steps:
        if "${FFMPEG_VERSION}" in step:
            users += 1
            title = step.splitlines()[0]
            in_env = re.search(r"^\s*FFMPEG_VERSION:", step, re.M)
            assert in_env or exported, (
                f"the step {title!r} uses FFMPEG_VERSION, which is neither in "
                f"its env nor written to $GITHUB_ENV by an earlier step")
        if re.search(r'FFMPEG_VERSION=\$\{FFMPEG_VERSION\}" >> "\$GITHUB_ENV"', step):
            exported = True
    assert users >= 2, "ci.yml no longer checks the FFmpeg version after installing it"


def test_the_pinned_ffmpeg_tag_is_a_month_end_build():
    """
    BtbN keeps the last build of each month for two years and deletes every
    other build after 14 days. A mid-month tag would build today and break
    every build two weeks later, which is how the June 2026 pin failed.

    This can only check the date: whether that day's build really was the
    month's last needs BtbN's tag list (the Dockerfile says where). BtbN
    builds daily, so a month's last build falls in its last few days, and
    the check allows the last three in case a day's build was skipped.
    """
    import calendar

    tag = _ffmpeg_pin("Dockerfile")["FFMPEG_TAG"]
    built = _ffmpeg_tag_date(tag)
    last_day = calendar.monthrange(built.year, built.month)[1]
    assert built.day >= last_day - 2, (
        f"FFMPEG_TAG {tag} is not from the end of its month, so BtbN deletes "
        f"it 14 days after it was built. Pin the month's last build instead.")


def test_the_pinned_ffmpeg_build_is_not_near_deletion():
    """
    The month-end build is kept for two years, then BtbN deletes it and the
    image stops building. This fails 90 days before that date, on a
    calendar rather than on any change to the code, so whoever sees it has
    time to move the pin before a build breaks.
    """
    import datetime

    tag = _ffmpeg_pin("Dockerfile")["FFMPEG_TAG"]
    built = _ffmpeg_tag_date(tag)
    # A 29 February build is kept until 28 February two years on.
    deleted = built.replace(year=built.year + 2, day=min(built.day, 28)
                            if built.month == 2 else built.day)
    notice = deleted - datetime.timedelta(days=_FFMPEG_NOTICE_DAYS)
    assert datetime.date.today() < notice, (
        f"BtbN deletes {tag} around {deleted:%d %B %Y}. Move FFMPEG_TAG, "
        f"FFMPEG_VERSION and FFMPEG_SHA256 to a newer month-end build in the "
        f"Dockerfile and .github/workflows/ci.yml; the Dockerfile's stage 2 "
        f"comment has the steps.")


# ── The MKVToolNix package ─────────────────────────────────────────────────
#
# The image and CI each install one exact MKVToolNix package from
# MKVToolNix's own repository, named by four values written in each file:
# the release, the distribution release it is built for (the repository's
# suite), MKVToolNix's name for that build, and the package's SHA-256. The
# Dockerfile's comment says why the distributions' own packages are not
# used. Unlike FFmpeg's static build, a .deb is built for one system, so the
# two files install different packages with different checksums; what must
# match is the release, and each package must be the one built for the
# system it lands on.
#
# Verified by mutation, 14 applied, 14 killed, each surviving first every
# test that reads either file (three test files): CI on another release
# than the image; the checksum check removed from either; one version check
# loosened in each file (mkvextract in the image, mkvmerge in CI); the image
# taking the Ubuntu build; CI downloading from the Debian repository; CI's
# runner back on ubuntu-latest; CI's suite not its runner's release; the
# release check removed from either; the image installing a file other than
# the one it checked; the package name not built from the pinned values;
# and the install moved out of the runtime stage.

_MKVTOOLNIX_FILES = ("Dockerfile", ".github/workflows/ci.yml")
_MKVTOOLNIX_PIN_FIELDS = ("MKVTOOLNIX_VERSION", "MKVTOOLNIX_SUITE",
                          "MKVTOOLNIX_BUILD", "MKVTOOLNIX_SHA256")
# The repository directory each file installs from.
_MKVTOOLNIX_REPOSITORY = {"Dockerfile": "debian", ".github/workflows/ci.yml": "ubuntu"}
# MKVToolNix's build name for each release it packages for: the part of a
# package's version between "0~" and "bunkus01".
_MKVTOOLNIX_BUILDS = {"bookworm": "debian12", "trixie": "debian13",
                      "noble": "ubuntu2404", "resolute": "ubuntu2604"}
# The Ubuntu release behind each GitHub runner label CI may name.
_RUNNER_SUITES = {"ubuntu-24.04": "noble", "ubuntu-26.04": "resolute"}
_MKVTOOLNIX_TOOLS = ("mkvmerge", "mkvpropedit", "mkvextract")


def _mkvtoolnix_pin(name):
    """The four pinned values as one file writes them: `MKVTOOLNIX_SUITE="..."`
    in the Dockerfile's shell, `MKVTOOLNIX_SUITE: ...` in the workflow's env."""
    import re

    text = _read(name)
    pin = {}
    for field in _MKVTOOLNIX_PIN_FIELDS:
        found = re.findall(rf'^\s*{field}(?:=|:[ \t]*)"?([^"\s;]+)', text, re.M)
        assert len(found) == 1, (
            f"{name} should set {field} once, and sets it {len(found)} times")
        pin[field] = found[0]
    return pin


def test_ci_installs_the_mkvtoolnix_release_the_image_ships():
    """
    CI installs MKVToolNix so tests that run it run the release users get.
    The packages differ, being built for Debian and for Ubuntu; the release
    must not, and nothing but this compares the two files.
    """
    import re

    pins = {name: _mkvtoolnix_pin(name) for name in _MKVTOOLNIX_FILES}
    image, ci = pins["Dockerfile"], pins[".github/workflows/ci.yml"]
    assert image["MKVTOOLNIX_VERSION"] == ci["MKVTOOLNIX_VERSION"], (
        f"the image installs MKVToolNix {image['MKVTOOLNIX_VERSION']} and CI "
        f"{ci['MKVTOOLNIX_VERSION']}. Move both together, or the suite is not "
        f"testing what ships.")
    for name, pin in pins.items():
        assert re.fullmatch(r"\d+\.\d+", pin["MKVTOOLNIX_VERSION"]), (
            f"{name} pins MKVToolNix {pin['MKVTOOLNIX_VERSION']!r}, not a release number")
        assert re.fullmatch(r"[0-9a-f]{64}", pin["MKVTOOLNIX_SHA256"]), (
            f"{name}'s MKVTOOLNIX_SHA256 is not a lowercase hex SHA-256")


def test_each_mkvtoolnix_install_takes_the_package_built_for_its_system():
    """
    A package built for another release installs against libraries that
    are not there, or not that version. Each file downloads from its own
    distribution's repository, by a package name built from its pinned
    values, and refuses to go on if the system it runs on is not the
    release the package is for. CI's runner is pinned to that release, as
    ubuntu-latest moves on GitHub's schedule.
    """
    import re

    for name in _MKVTOOLNIX_FILES:
        text = _read(name)
        pin = _mkvtoolnix_pin(name)
        repository = _MKVTOOLNIX_REPOSITORY[name]
        suite = pin["MKVTOOLNIX_SUITE"]
        assert _MKVTOOLNIX_BUILDS.get(suite) == pin["MKVTOOLNIX_BUILD"], (
            f"{name} installs the {pin['MKVTOOLNIX_BUILD']} build from the "
            f"{suite} suite; MKVToolNix names that release's build "
            f"{_MKVTOOLNIX_BUILDS.get(suite)!r}")
        assert pin["MKVTOOLNIX_BUILD"].startswith(repository), (
            f"{name} installs on {repository} and takes the "
            f"{pin['MKVTOOLNIX_BUILD']} build")
        assert ('deb="mkvtoolnix_${MKVTOOLNIX_VERSION}-0~${MKVTOOLNIX_BUILD}'
                'bunkus01_amd64.deb"') in text, (
            f"{name} no longer names the package from its pinned values")
        assert (f'url="https://mkvtoolnix.download/{repository}/pool/'
                '${MKVTOOLNIX_SUITE}/main/m/mkvtoolnix/${deb}"') in text, (
            f"{name} no longer downloads the package from the {repository} "
            f"repository's pool for its suite")
        assert re.search(r'\. /etc/os-release;?[ \t]*\\?\n\s*\[ "\$VERSION_CODENAME" = '
                         r'"\$MKVTOOLNIX_SUITE" \]', text), (
            f"{name} no longer stops on a system that is not {suite}")

    workflow = _read(".github/workflows/ci.yml")
    backend = re.search(r"^  backend:\n(.*?)(?=^  \w)", workflow, re.M | re.S).group(1)
    runner = re.search(r"^    runs-on: (\S+)", backend, re.M).group(1)
    suite = _mkvtoolnix_pin(".github/workflows/ci.yml")["MKVTOOLNIX_SUITE"]
    assert _RUNNER_SUITES.get(runner) == suite, (
        f"CI's backend job runs on {runner} and installs the MKVToolNix "
        f"package built for {suite}. Pin runs-on to that release's label.")


def test_both_mkvtoolnix_installs_check_the_checksum_and_version():
    """
    The checksum makes the pin exact: without it a re-uploaded or truncated
    package installs silently. It only counts if the file it checked is the
    file installed. The version checks prove each tool runs and is the
    pinned release, not merely some MKVToolNix: Ubuntu's runner can carry
    its own, and Debian has another version again.
    """
    import re

    for name in _MKVTOOLNIX_FILES:
        text = _read(name)
        checked = re.findall(r'echo "\$\{MKVTOOLNIX_SHA256\}  ([^"]+)" \| sha256sum -c -', text)
        assert len(checked) == 1, (
            f"{name} no longer checks the download against MKVTOOLNIX_SHA256")
        installed = re.findall(r"apt-get install -y --no-install-recommends ([^\s;]+)", text)
        installed = [path.strip('"') for path in installed if "mkvtoolnix" in path]
        assert installed == checked, (
            f"{name} installs {installed}, not the file it checked, {checked}")
        for tool in _MKVTOOLNIX_TOOLS:
            assert re.search(rf'^\s*{tool}\s+--version \| grep -qF '
                             r'"v\$\{MKVTOOLNIX_VERSION\} \("', text, re.M), (
                f"{name} no longer checks that {tool} is the pinned release")


def test_the_image_installs_mkvtoolnix_in_its_runtime_stage():
    """
    The image is its last stage only. Installed in an earlier one, the
    package would pass every check above and never reach the image.
    """
    text = _read("Dockerfile")
    runtime = text.rsplit("\nFROM ", 1)[1]
    assert "apt-get install -y --no-install-recommends /tmp/mkvtoolnix.deb" in runtime, (
        "the Dockerfile no longer installs MKVToolNix in the stage that "
        "becomes the image")


# ── What publishes an image ────────────────────────────────────────────────
#
# publish.yml runs only for a push that changes a file the image is built
# from. Every build stamps its commit into the image, so a rebuild with
# nothing else changed still has a new digest, and Unraid offers it to every
# user as an update: a README edit used to do exactly that. The filter is a
# list kept by hand beside a Dockerfile kept by hand, so these compare the
# two. A COPY added to the Dockerfile and not to the filter would mean
# changes to that path never publish, and nothing would say so.
#
# GitHub documents `**` but not whether `**/` may match no directory at all,
# so each check is made under both readings, and the filter is written to
# mean the same under either.
#
# Verified by mutation, 7 applied, 7 killed, all surviving the tests that
# read these files before the three below existed: app/** or RELEASE_NOTES.md
# dropped from the filter, README.md added to it, either line excluding the
# frontend's tests dropped, the Dockerfile copying a folder the filter does
# not cover, and the Docker Hub sync no longer triggered by the page it sends
# (README.md then, DOCKERHUB.md since). Dropping the frontend/src/__tests__
# line is caught only under the reading where `**/` must match a directory,
# which is the reason that line exists.

def _trigger_list(workflow, key):
    """The `key:` list (paths, branches) under the push trigger, in order."""
    lines = _read(workflow).splitlines()
    try:
        push = lines.index("  push:")
    except ValueError:
        pytest.fail(f"{workflow} has no push trigger")
    found = []
    i = push + 1
    while i < len(lines) and (lines[i].startswith("    ") or not lines[i].strip()):
        if lines[i] == f"    {key}:":
            i += 1
            while i < len(lines) and lines[i].startswith("      - "):
                item = lines[i][len("      - "):].split(" #")[0].strip()
                found.append(item.strip("\"'"))
                i += 1
            return found
        i += 1
    pytest.fail(f"{workflow}'s push trigger has no {key} list")


def _glob(pattern, empty_globstar_dir):
    """GitHub's filter pattern as a regex, for the parts this repo uses."""
    import re
    if re.search(r"[?+\[\]]", pattern):
        pytest.fail(f"{pattern!r}: these tests only read * and **; teach _glob "
                    f"the rest of GitHub's filter syntax before using it")
    out, i = "", 0
    while i < len(pattern):
        if empty_globstar_dir and pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def _publishes(path, patterns, empty_globstar_dir):
    """Whether a push changing `path` runs the workflow: the last pattern
    that matches decides, and a leading ! excludes."""
    decided = False
    for p in patterns:
        if _glob(p.lstrip("!"), empty_globstar_dir).match(path):
            decided = not p.startswith("!")
    return decided


def _never_bundled(path):
    """Files under frontend/ that the image never receives. The build stage
    copies all of frontend/, but only the built bundle reaches the image,
    and these are not part of it: tests, the helpers only tests load (their
    one reference is vitest's setupFiles), and the lint config."""
    parts = path.split("/")
    return (path.startswith("frontend/")
            and ("__tests__" in parts or path.startswith("frontend/src/test/")
                 or path == "frontend/.eslintrc.cjs"))


def _image_inputs():
    """Every repository file the Dockerfile copies into the image, found
    from its COPY lines (not the --from ones, which copy between stages)."""
    import shlex
    files = {"Dockerfile"}
    for line in _read("Dockerfile").splitlines():
        if not line.startswith("COPY ") or "--from=" in line:
            continue
        args = [a for a in shlex.split(line)[1:] if not a.startswith("--")]
        for source in args[:-1]:
            matched = sorted(ROOT.glob(source.rstrip("/"))) or pytest.fail(
                f"the Dockerfile copies {source}, which matches nothing in the repository")
            for hit in matched:
                walk = [hit] if hit.is_file() else [p for p in hit.rglob("*") if p.is_file()]
                for p in walk:
                    rel = p.relative_to(ROOT).as_posix()
                    if {"node_modules", "dist"} & set(rel.split("/")) or _never_bundled(rel):
                        continue
                    files.add(rel)
    return files


@pytest.mark.parametrize("empty_globstar_dir", [True, False])
def test_every_file_the_image_is_built_from_publishes_it(empty_globstar_dir):
    """
    A push that changes any file the Dockerfile copies (or the Dockerfile
    itself) has to publish, or users never receive the change. The files
    come from the Dockerfile's own COPY lines, so a new COPY is checked
    without anyone remembering to add it here.
    """
    patterns = _trigger_list(".github/workflows/publish.yml", "paths")
    inputs = _image_inputs()
    assert any(p.startswith("app/") for p in inputs) and any(
        p.startswith("frontend/src/") for p in inputs), (
        "found no app/ or frontend/src/ files among the image's inputs, so "
        "this test would pass without checking anything")

    missing = sorted(p for p in inputs if not _publishes(p, patterns, empty_globstar_dir))
    assert not missing, (
        f"publish.yml's path filter misses {len(missing)} file(s) the image is "
        f"built from, so changing them would never publish: {missing[:8]}")


@pytest.mark.parametrize("empty_globstar_dir", [True, False])
@pytest.mark.parametrize("path", [
    "README.md",
    "DOCKERHUB.md",
    "UNRAID_DEPLOYMENT.md",
    "docs/features.md",
    "tests/README.md",
    "tests/test_deployment_config.py",
    "docker-compose.yml",
    ".env.example",
    "templates/remuxarr.xml",
    "ca_profile.xml",
    ".github/workflows/ci.yml",
    ".github/workflows/dockerhub-readme.yml",
    "frontend/src/__tests__/App.test.jsx",
    "frontend/src/components/settings/__tests__/SettingsPage.headings.test.jsx",
    "frontend/src/test/setup.js",
    "frontend/.eslintrc.cjs",
])
def test_a_change_to_nothing_in_the_image_does_not_publish(path, empty_globstar_dir):
    """
    The point of the filter. Documentation, tests, the Unraid templates and
    the other workflows are not in the image, so a push that changes only
    them must not publish one: it would reach every user as an update with
    nothing in it.
    """
    patterns = _trigger_list(".github/workflows/publish.yml", "paths")
    assert not _publishes(path, patterns, empty_globstar_dir), (
        f"a push changing only {path} would publish an image")


# ── What Docker Hub shows ──────────────────────────────────────────────────
#
# DOCKERHUB.md, a short version of the README. The README is held to the code
# by the tests above, and these hold the page to the README, so that a path,
# a setting or a section renamed there is not left behind here.

_DOCKERHUB_PAGE = "DOCKERHUB.md"
_REPOSITORY = "https://github.com/thetvliam/remuxarr"


def _prose(name):
    """A Markdown file without its code blocks."""
    return re.sub(r"^```.*?^```$", "", _read(name), flags=re.M | re.S)


def _headings(name):
    return re.findall(r"^##+ (.+)$", _prose(name), re.M)


def _anchor(heading):
    """What GitHub and Docker Hub both call a heading in a link."""
    return re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")


def test_a_change_to_the_docker_hub_page_on_main_reaches_docker_hub():
    """
    Docker Hub shows the page only because a workflow sends it. That was a
    step in publish.yml, run with every image build on main; a change to the
    page publishes no image, so the sync has a workflow of its own, and it
    has to run for exactly that change. On main only, since the testing
    branch should not rewrite the public description.

    enable-url-completion has to be absent, not false. The action takes any
    value as on, "false" included, and then sends the page's links to its own
    sections to GitHub (its published code, run with a stand-in for Docker
    Hub).
    """
    workflow = ".github/workflows/dockerhub-readme.yml"
    assert _trigger_list(workflow, "branches") == ["main"]
    assert _DOCKERHUB_PAGE in _trigger_list(workflow, "paths")
    text = _read(workflow)
    assert "peter-evans/dockerhub-description" in text
    assert f"readme-filepath: ./{_DOCKERHUB_PAGE}" in text
    assert (ROOT / _DOCKERHUB_PAGE).is_file(), "the workflow sends a file that is not there"
    assert not re.search(r"^\s*enable-url-completion:", text, re.M)


def test_docker_hub_gets_a_short_description_of_its_own():
    """
    Docker Hub caps a repository's short description at 100 bytes, while
    GitHub allows 350 characters for its own, so the sync sends Docker Hub
    the DOCKERHUB_SHORT_DESCRIPTION repository variable. Sent the GitHub
    description instead, Docker Hub would show a long one cut off
    mid-sentence. The GitHub description is only the fallback, for a
    repository where the variable is unset.

    Verified by mutation, 4 applied, 4 killed, each surviving the whole
    2802-test suite first: the GitHub description sent alone, as before;
    the variable sent with no fallback; the two swapped, so the variable is
    never read while the GitHub description is set; and no short
    description sent at all.
    """
    text = _read(".github/workflows/dockerhub-readme.yml")
    sent = [line.strip() for line in text.splitlines()
            if line.strip().startswith("short-description:")]
    assert sent == ["short-description: ${{ vars.DOCKERHUB_SHORT_DESCRIPTION"
                    " || github.event.repository.description }}"], sent


def test_docker_hub_can_show_its_whole_page():
    """
    Docker Hub takes 25,000 bytes. The action that sends the page cuts a
    longer one there, warns in its log and succeeds. The README grew past
    that on 2026-10-11, and when this page replaced it Docker Hub showed only
    the first half: nothing on configuring Remuxarr, connecting Sonarr and
    Radarr or reverting a file.
    """
    size = len((ROOT / _DOCKERHUB_PAGE).read_bytes())
    assert size <= 25_000, (
        f"{_DOCKERHUB_PAGE} is {size:,} bytes, and Docker Hub would show only "
        f"the first 25,000. Shorten it, and link to the README for the rest")


def _links(name):
    return [a or b for a, b in
            re.findall(r'\]\(([^)\s]+)\)|(?:href|src)="([^"]+)"', _prose(name))]


def _leads_somewhere(link, page=_DOCKERHUB_PAGE):
    """Whether a link on a page can be followed, as far as this checkout can
    tell: from Docker Hub on the page it shows, from GitHub on any other."""
    address, _, anchor = link.partition("#")
    ours = re.fullmatch(
        rf"(?:{re.escape(_REPOSITORY)}/blob/main"
        r"|https://raw\.githubusercontent\.com/thetvliam/remuxarr/(?:refs/heads/)?main"
        r")/(.+)", address)
    if ours:
        name = ours[1]
    elif address == _REPOSITORY:
        name = "README.md"          # which GitHub shows on the front page
    elif not address:
        name = page
    elif page != _DOCKERHUB_PAGE and "://" not in address:
        name = posixpath.normpath(posixpath.join(posixpath.dirname(page), address))
    else:
        return address.startswith("https://") and (
            page != _DOCKERHUB_PAGE or "/user-attachments/" not in address)
    return (ROOT / name).is_file() and (
        anchor in ("", "readme") or anchor in map(_anchor, _headings(name)))


def test_every_link_on_the_docker_hub_page_leads_somewhere():
    """
    Docker Hub shows the page with no repository behind it, so a relative
    link is dead there and looks right on GitHub. One into this repository
    can also name a file or a heading that has moved since.

    The README's line for the demo video fails both ways. Only GitHub turns
    it into a player: Docker Hub showed its Markdown as it stands, and the
    address by itself is "not found" to anyone not signed in to GitHub. The
    page links to the README's screenshots, which the video is below.
    """
    links = _links(_DOCKERHUB_PAGE)
    assert links, "found no links, so this checks nothing"

    dead = sorted({link for link in links if not _leads_somewhere(link)})
    assert not dead, f"dead on Docker Hub: {dead}"


def test_the_docker_hub_page_has_every_section_of_the_readme():
    """
    The page leaves out detail, not subjects: a section added to the README
    needs a short version there. The two named here are for someone changing
    the code, and the page links to them instead.
    """
    linked_instead = {"Building from source", "Development"}

    missing = [heading for heading in _headings("README.md")
               if heading not in linked_instead | set(_headings(_DOCKERHUB_PAGE))]
    assert not missing, f"in the README and not on the Docker Hub page: {missing}"

    page = _read(_DOCKERHUB_PAGE)
    unlinked = [heading for heading in linked_instead
                if f"({_REPOSITORY}#{_anchor(heading)})" not in page]
    assert not unlinked, f"neither on the page nor linked from it: {unlinked}"


def _compose_example(name):
    """A guide's compose example without its comments. The options in it that
    are commented out stay, as someone may well switch them on."""
    example = re.search(r"^```yaml\n(services:\n.*?)^```$", _read(name),
                        re.M | re.S).group(1)
    lines = []
    for line in example.splitlines():
        if option := re.fullmatch(r"\s*# - (\S+)", line):
            lines.append(f"# {option[1]}")
        elif line.strip() and not line.strip().startswith("#"):
            lines.append(re.sub(r"\s+#.*", "", line))
    return lines


def test_the_docker_hub_page_gives_the_readmes_compose_example():
    """
    Someone installing from Docker Hub copies this one, so it has to make the
    same container. The comments are the page's own, being shorter.
    """
    assert _compose_example(_DOCKERHUB_PAGE) == _compose_example("README.md")


@pytest.mark.parametrize("name", ["README.md", "DOCKERHUB.md", "docs/docker.md"])
def test_the_selinux_labels_are_the_ones_the_compose_file_uses(name):
    """
    The README's note labelled /config and the library and left out /recycle,
    which SELinux can then keep Remuxarr from writing to. docker-compose.yml
    labels every mount, so the note is held to it.

    Verified by mutation, 4 applied, 4 killed, each surviving the tests that
    read these files first: /recycle dropped from the README's note, or from
    the page's; the compose file sharing /recycle; and the README's :ro,z
    written :ro:z, which Compose refuses ("too many colons"). The downloads
    mount is only in docs/docker.md since the note became short.
    """
    labels = dict(re.findall(r"^\s*(?:# )?- \S+?:(/[\w/]+):(\S+)$",
                             _read("docker-compose.yml"), re.M))
    private = {path for path, options in labels.items() if options == "Z"}
    assert private, "docker-compose.yml labels nothing as private"

    note = re.search(r"append `:Z` to the (.+?) mounts? and `:z` to each media mount.*",
                     _read(name))
    assert note, f"{name} does not say how to label the mounts"
    assert set(re.findall(r"`([^`]+)`", note[1])) == private
    if name == "docs/docker.md":
        downloads = re.search(r"^- The downloads mount .+$", _read(name), re.M)
        assert downloads and f"`:{labels['/downloads']}`" in downloads[0]


def test_the_docker_hub_page_gives_names_as_the_readme_does():
    """
    What the page puts in bold or in code is what someone looks for in the
    app or types: a setting, a button, a path, a variable, a command. Each
    has to be in the README or a page of its detail, letter for letter, and so
    do the recycle bin's limits.
    """
    def plain(text):
        return " ".join(re.sub(r"[*`]", "", text).split())

    readme = plain("\n".join(map(_read, ["README.md", *_DOCS_PAGES])))
    found = re.findall(r"`([^`]+)`|\*\*(.+?)\*\*|\b(\d+ ?(?:days|GB))\b",
                       _prose(_DOCKERHUB_PAGE))
    code, bold, limits = ({plain(name) for name in kind if name} for kind in zip(*found))
    assert code and bold and limits, "one kind of name is not found, so it is not checked"

    # Whole names only: "/media/tv" is not in "/media/tv-shows".
    unknown = sorted(name for name in code | bold | limits if not re.search(
        rf"(?<![\w/-]){re.escape(name)}(?![\w/-])", readme))
    assert not unknown, f"on the Docker Hub page and not in the README: {unknown}"


# ── The README and its detail ──────────────────────────────────────────────
#
# The README says what a feature does in a line or two and leaves the rest to
# a page in docs/. These keep the two together, and the pages to the app: what
# is moved out of the README is only of use while it can be found.

@pytest.mark.parametrize("name", ["README.md", "UNRAID_DEPLOYMENT.md", *_DOCS_PAGES])
def test_every_link_in_a_guide_leads_somewhere(name):
    """
    A heading renamed at one end leaves the link at the other opening the
    page at its top, which looks right to whoever renamed it.
    """
    links = _links(name)
    assert links, f"found no links in {name}, so this checks nothing"

    dead = sorted({link for link in links if not _leads_somewhere(link, name)})
    assert not dead, f"dead in {name}: {dead}"


def test_the_readme_leads_to_every_page_of_its_detail():
    """A page nothing links to is one that nobody reading on GitHub finds."""
    assert _DOCS_PAGES, "docs/ holds no pages, so this checks nothing"
    linked = {link.partition("#")[0] for link in _links("README.md")}
    unlinked = sorted(set(_DOCS_PAGES) - linked)
    assert not unlinked, f"not linked from the README: {unlinked}"


@pytest.mark.parametrize("name", ["README.md", *_DOCS_PAGES])
def test_a_guide_starts_with_a_link_to_each_of_its_sections(name):
    """
    The README explained hard links under First-time configuration, 29 screens
    down on a phone, and it took the browser's search to see that it said
    anything of them.
    """
    text = _prose(name)
    top = text[:text.index("\n## ")]
    linked = set(re.findall(r"\]\(#([^)\s]+)\)", top))
    sections = [s for s in re.findall(r"^## (.+)$", text, re.M) if s != "License"]
    missing = [s for s in sections if _anchor(s) not in linked]
    assert not missing, f"not linked from the top of {name}: {missing}"


@pytest.mark.parametrize("name", ["README.md", _DOCKERHUB_PAGE, *_DOCS_PAGES])
def test_no_paragraph_of_a_guide_is_too_long_to_read_on_a_phone(name):
    """
    One of the README's was 626 words, two and a half screens of a phone
    without a break, with the two commands someone needed in the middle. It
    had grown there a sentence at a time. A sentence too many now asks for a
    list, a heading or a page in docs/.
    """
    text = re.sub(r"<table>.*?</table>", "", _prose(name), flags=re.S)
    # A paragraph or one item of a list: what follows a blank line or a marker.
    blocks = re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.) )", text)
    # A link counts for its words, a row of links or of a table not at all.
    words = {" ".join(re.sub(r"\]\([^)]*\)", "", block).split()) for block in blocks
             if not block.lstrip().startswith("|") and " · " not in block}
    assert max(len(w.split()) for w in words) > 30, "found no paragraphs"

    long = {f"{len(w.split())} words: {w[:60]}..." for w in words if len(w.split()) > 80}
    assert not long, f"over 80 words in {name}: {sorted(long)}"


# What docs/mp4-conversion.md calls each codec the app puts into an MP4.
_CODEC_NAMES = {
    "h264": "H.264", "avc": "H.264", "hevc": "HEVC", "h265": "HEVC", "mpeg4": "MPEG-4",
    "mpeg2video": "MPEG-2", "mjpeg": "MJPEG",
    "aac": "AAC", "ac3": "AC3", "eac3": "E-AC3", "mp3": "MP3", "alac": "ALAC", "opus": "Opus",
}


def test_the_page_on_mp4_conversion_names_what_fits_one():
    """
    Which files become an MP4 depends on their video and their sound first,
    and no guide said which kinds count: someone with AV1 or FLAC could only
    find out by trying.
    """
    from app.core.decision import MP4_COMPATIBLE_AUDIO, MP4_COMPATIBLE_VIDEO

    page = _read("docs/mp4-conversion.md")
    for kind, codecs in (("Video", MP4_COMPATIBLE_VIDEO), ("Audio", MP4_COMPATIBLE_AUDIO)):
        line = re.search(rf"^- \*\*{kind}:\*\* (.+)\.$", page, re.M)
        assert line, f"the page does not list the {kind.lower()} that fits"
        said = set(re.split(r", | or ", re.sub(r" \([^)]*\)", "", line[1])))
        assert said == {_CODEC_NAMES.get(codec, codec) for codec in codecs}


def _settings_lines():
    """The lines of the pages in docs/ that name the settings behind a
    feature: "Setting: **Remove Cover Art**, on by default."."""
    lines = [line for name in _DOCS_PAGES
             for line in re.findall(r"^Settings?: .+$", _read(name), re.M)]
    assert lines, "no page in docs/ names a setting, so this checks nothing"
    return lines


def test_the_pages_give_settings_the_names_and_defaults_they_have():
    """
    The README had one as Keep Forced Subtitles, which the Settings page
    calls Always Keep Forced Subtitles. A default is what a reader goes by
    before installing, and nothing held one to the app.
    """
    from app.api.routes.settings import SETTINGS_SCHEMA
    from app.database.session import DEFAULT_APP_SETTINGS

    default = {f["label"]: DEFAULT_APP_SETTINGS[f["key"]] for f in SETTINGS_SCHEMA}
    lines = "\n".join(_settings_lines())
    named = {name for name in re.findall(r"\*\*([^*\n]+)\*\*", lines)
             if not name.startswith("Settings →")}
    unknown = sorted(named - set(default))
    assert not unknown, f"not settings the app has: {unknown}"

    # "**A**, on by default" and "**A** and **B**, both off by default".
    said = []
    for one, two, both, state in re.findall(
            r"(?:\*\*([^*\n]+)\*\* and )?\*\*([^*\n]+)\*\*, (both )?(on|off) by default", lines):
        said += [(name, state) for name in ((one, two) if both else (two,))]
    assert said, "no page gives a default, so this checks nothing"
    values = {"on": (True,), "off": (False, "off", "never")}
    wrong = [f"{name} is not {state}, it is {default[name]!r}"
             for name, state in said if default[name] not in values[state]]
    assert not wrong, wrong


def test_every_setting_that_decides_what_happens_to_a_file_is_in_a_guide():
    """
    The Settings page explains each one, to someone who has Remuxarr running.
    20 of these 38 were named in no guide, among them the ones for several
    jobs at once, the default audio track and an MP4's fast start. What an
    integration needs once it is on (an address, a key) is left out.
    """
    from app.api.routes.settings import SETTINGS_SCHEMA

    pages = _settings_pages()
    groups = {group for page in ("Library & Processing", "Worker", "Recycle Bin")
              for group in pages[page]}
    needed = [f["label"] for f in SETTINGS_SCHEMA
              if f["group"] in groups or f["key"].endswith("_enabled")]
    assert len(groups) > 3 and needed, "found no settings, so this checks nothing"

    guides = "\n".join(map(_read, ["README.md", "UNRAID_DEPLOYMENT.md", *_DOCS_PAGES]))
    missing = [label for label in needed if f"**{label}**" not in guides]
    assert not missing, f"in no guide: {missing}"
