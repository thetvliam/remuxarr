"""
conftest's guard fails a test that leaves a new attribute on an app module.

Five fixtures (test_plex_client, test_scheduler, test_forge_orchestration,
test_queue_routes, test_arr_notifications) kept their recorded calls and
canned answers as plain attributes on the real app modules, and every one
stayed there for the rest of the run: a check of every app module before
and after each test found 249 such leaks. They now use
monkeypatch.setattr(..., raising=False), and the guard
(_no_attribute_is_left_on_an_app_module in conftest.py) keeps the next one
from going unnoticed. These tests run a small file of probe tests in a
child pytest that loads conftest.py as a plugin, because a guard can only
be seen failing a test other than the one checking it.

Four of the five fixtures imported their module inside the fixture, so on
a file's first test the module had no name list from before the test. The
guard compares such a module with its names when its import finished
(tests/app_module_names.py); a first version that skipped first imports
missed all four whenever their file ran alone.

What the guard must not count is pinned as well as what it must: a name
monkeypatch set and then removed, a submodule's first import, and a
warning raised from app code, each of which adds a name to an app module
while the test runs.

Verified by mutation, 14 applied, 14 killed. Five put one of the five
fixtures back to a plain assignment; each survived the suite without the
guard and is killed by it, at teardown of every test that uses the fixture.
Nine break the guard, which nothing ran before this module, so they have no
earlier baseline; each is killed here:
- never failing (the first test and the first-import test);
- not removing what it reported (the next-test check);
- counting a submodule's name (the first-import test);
- comparing a first-imported module with no names at all (every test);
- counting dunder names (the warning test);
- not autouse (the first, first-import and next-test checks);
- set up after monkeypatch, so checking before its undo (the monkeypatch
  test);
- skipping first imports, as the first version did (the test of a module
  first imported in the test);
- conftest not installing the import record (the first-import tests, by a
  KeyError in the guard).
"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# Run in the order written: the second test sees whether the first one's
# leak was removed.
_PROBE = '''
import importlib
import pkgutil
import sys

import app.core
import app.core.plex as plex


def test_an_attribute_left_on_an_app_module():
    plex._left_by_a_test = []


def test_the_attribute_was_removed_for_the_next_test():
    assert not hasattr(plex, "_left_by_a_test")


def test_an_attribute_monkeypatch_set(monkeypatch):
    monkeypatch.setattr(plex, "_set_through_monkeypatch", [], raising=False)


def _first_import():
    """Any app.core module this process has not imported yet, imported."""
    name = next(f"app.core.{m.name}" for m in pkgutil.iter_modules(app.core.__path__)
                if f"app.core.{m.name}" not in sys.modules)
    return importlib.import_module(name)


def test_an_attribute_left_on_a_module_the_test_imported_first():
    # As the fixtures did that imported their module themselves: on its
    # first import there is no name list from before the test to compare.
    _first_import()._left_by_a_test = []


def test_a_submodule_imported_for_the_first_time():
    # Its import binds its name in app.core, and every name in it is new.
    module = _first_import()
    assert getattr(app.core, module.__name__.rsplit(".", 1)[1]) is module


def test_a_warning_raised_from_app_code():
    # Run with plex's namespace as its globals, as a warning raised by
    # plex itself would be: Python records it in plex.__warningregistry__.
    exec("__import__('warnings').warn('probe', UserWarning)", vars(plex))
    assert "__warningregistry__" in vars(plex)
'''


@pytest.fixture(scope="module")
def probe_run(tmp_path_factory):
    probe = tmp_path_factory.mktemp("guard") / "test_probe.py"
    probe.write_text(_PROBE)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider",
         "-p", "no:randomly", "-W", "ignore::UserWarning",
         "-p", "tests.conftest", str(probe)],
        cwd=ROOT, capture_output=True, text=True,
    )


def _summary(result, outcome, name):
    return [
        line for line in result.stdout.splitlines()
        if line.startswith(f"{outcome} ") and f"::{name}" in line
    ]


def _teardown_error(result, name):
    """The text pytest prints under "ERROR at teardown of <name>"."""
    lines = result.stdout.splitlines()
    for i, line in enumerate(lines):
        if f"ERROR at teardown of {name} " in line:
            return lines[i + 1] if i + 1 < len(lines) else ""
    return ""


def _passed_cleanly(result, name):
    assert _summary(result, "PASSED", name), (
        f"{name} did not pass:\n" + result.stdout[-3000:])
    assert not _summary(result, "ERROR", name), (
        f"the guard failed {name}, which left nothing behind:\n"
        + result.stdout[-3000:])


def test_a_test_that_leaves_an_attribute_fails_by_name(probe_run):
    assert probe_run.returncode == 1, probe_run.stdout[-3000:]
    assert _summary(probe_run, "ERROR", "test_an_attribute_left_on_an_app_module"), (
        "a test that left an attribute on app.core.plex was not failed for it:\n"
        + probe_run.stdout[-3000:])
    assert "app.core.plex._left_by_a_test" in _teardown_error(
        probe_run, "test_an_attribute_left_on_an_app_module")


def test_an_attribute_left_on_a_module_first_imported_in_the_test_fails(probe_run):
    name = "test_an_attribute_left_on_a_module_the_test_imported_first"
    assert _summary(probe_run, "ERROR", name), (
        "a test that imported a module and left an attribute on it was not "
        "failed for it:\n" + probe_run.stdout[-3000:])
    assert "._left_by_a_test" in _teardown_error(probe_run, name)


def test_the_guard_removes_it_so_the_next_test_is_unaffected(probe_run):
    _passed_cleanly(probe_run, "test_the_attribute_was_removed_for_the_next_test")


def test_what_monkeypatch_set_is_not_counted(probe_run):
    _passed_cleanly(probe_run, "test_an_attribute_monkeypatch_set")


def test_a_first_import_is_not_counted(probe_run):
    _passed_cleanly(probe_run, "test_a_submodule_imported_for_the_first_time")


def test_a_warning_from_app_code_is_not_counted(probe_run):
    _passed_cleanly(probe_run, "test_a_warning_raised_from_app_code")
