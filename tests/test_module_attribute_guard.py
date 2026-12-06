"""
conftest's guard fails a test that leaves an app module different from how
it found it.

Five fixtures (test_plex_client, test_scheduler, test_forge_orchestration,
test_queue_routes, test_arr_notifications) kept their recorded calls and
canned answers as plain attributes on the real app modules, and every one
stayed there for the rest of the run: a check of every app module before
and after each test found 249 such leaks. They now use
monkeypatch.setattr(..., raising=False). Later, 37 tests were found leaving
an existing name holding another object (the scan route's progress
counters, the worker's task, running flag and forge run, the scheduler's
last check); they now set those through monkeypatch too. The guard
(_app_modules_are_left_as_the_test_found_them in conftest.py) keeps the
next one from going unnoticed: a new name, a name holding another object
(the same object, not an equal one), or a set, dict, list or deque whose
contents changed. These tests run a small file of probe tests in a child
pytest that loads conftest.py as a plugin, because a guard can only be seen
failing a test other than the one checking it.

Four of the five fixtures imported their module inside the fixture, so on
a file's first test the module had nothing from before the test to compare
with. The guard compares such a module with its state when its import
finished (tests/app_module_names.py); a first version that skipped first
imports missed all four whenever their file ran alone.

What the guard must not count is pinned as well as what it must: a name
monkeypatch set and then removed, or rebound and put back; a submodule's
first import; a warning raised from app code; what an import does to the
modules already imported, or to those it brings in (as app.main's binds
log_handler._handler); a value a module-scoped fixture set after such an
import in an earlier test; and a module reloaded and put back through
monkeypatch (as test_schema_migration reloads app.database.session). The
probe's own app modules (APP_MODULES) are written beside it and found
through app.__path__, so those cases do not depend on which real modules
the probe happens to have imported.

Verified by mutation, 36 applied, 36 killed, and two more not counted
(below).

Fixture regressions, each surviving the suite without the guard and killed
by it at teardown of every test that leaks:
- the five fixtures above, each put back to a plain assignment (first run
  with the guard of 06a8f17; run again with this one);
- the seven fixes for rebound names, each removed: test_scan_routes' reset
  back to plain assignment, and the monkeypatch lines in test_exclude_scan,
  test_crash_after_swap, test_startup_recovery, test_forge_shutdown,
  test_health_build_identity and test_worker_loop's rig.

App code, run against the full suite without the guard first:
- stop_worker not turning _running off: survived; killed by the guard at
  teardown of test_forge_shutdown's five tests and
  test_health_build_identity's four;
- the done-callback that empties worker._startup_tasks removed: survived;
  killed at teardown of test_crash_after_swap's start_worker test;
- not counted: the scheduler not releasing the scan flag when its thread
  did not start, and _process_next_forge's finally not emptying
  _forge_unsettled, already killed by test_scheduler and
  test_forge_unexpected_errors (the guard fails the latter's test at
  teardown as well).

The guard broken, 22 mutants, which no earlier baseline can cover; each is
killed here, and the test named first is the one written for it:
- not comparing objects (the equal-value test);
- not putting a rebound name back (the next-test check);
- comparing by == rather than identity (the equal-value test);
- not comparing contents (the in-place test);
- not putting contents back, or putting them back as a new object (the
  next-test check, which asserts the same dict);
- skipping first imports, as the first version did (both first-import
  tests);
- a name sorting after _the_revert_lock_is_released_when_a_test_ends, so
  this guard tears down first (tests/test_revert_lock_guard.py);
- the import record keeping names without their objects, or not installed
  at all (the first-import tests, among many);
- never failing (the first test);
- not removing a new name (the next-test check);
- counting a submodule's name (the first-import test);
- comparing a first-imported module with nothing (every test);
- counting dunder names (the warning test, and the reload test, whose
  reload rebinds __loader__ and the rest);
- not autouse (every test that expects a failure);
- requesting monkeypatch, so checking before its undo (both monkeypatch
  tests);
- a reload recorded as a first import (the reload test);
- what an import changed not recorded, or recorded and not used (both
  import tests);
- the modules an import brings in not compared (the test of an import
  that changes a module it imports);
- the import record not emptied as each test starts (the module-scoped
  fixture test).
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
import types

import os

import pytest

import app
import app.api.routes.scan as scan_route
import app.core
import app.core.plex as plex

# Small app modules written beside this file (APP_MODULES), found as app.*
# so the import record sees them, with imports this file controls.
app.__path__.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_extra"))
import app.zz_already_imported

# The scan route's progress counters as the run found them, for the tests
# that check the guard put back this object rather than an equal one.
_PROGRESS = scan_route._scan_progress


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


def test_a_name_rebound_to_an_equal_value():
    # As the scan route's own reset fixture did: a new dict, equal to the
    # one it replaced.
    scan_route._scan_progress = dict(scan_route._scan_progress)


def test_the_name_holds_its_own_object_again():
    assert scan_route._scan_progress is _PROGRESS


def test_a_dict_changed_in_place():
    scan_route._scan_progress["scanned"] = 7


def test_its_contents_are_back_in_the_same_dict():
    assert scan_route._scan_progress is _PROGRESS
    assert _PROGRESS == {"scanned": 0, "total": 0}


def test_a_name_rebound_on_a_module_the_test_imported_first():
    module = _first_import()
    name = next(n for n, v in sorted(vars(module).items())
                if not n.startswith("__") and not isinstance(v, types.ModuleType))
    setattr(module, name, object())


def test_an_existing_name_monkeypatch_rebound(monkeypatch):
    monkeypatch.setattr(scan_route, "_scan_progress", {"scanned": 3, "total": 9})
    scan_route._scan_progress["scanned"] = 4


def test_an_import_that_changes_a_module_already_imported():
    # As app.main's import binds log_handler._handler, through get_handler().
    import app.zz_sets_the_imported_one
    assert app.zz_already_imported.VALUE is app.zz_sets_the_imported_one.SET


def test_an_import_that_changes_a_module_it_imports():
    # As app.main imports log_handler and only then calls get_handler().
    import app.zz_sets_the_one_it_imports
    assert app.zz_brought_in.VALUE is app.zz_sets_the_one_it_imports.SET


@pytest.fixture(scope="module")
def held_for_the_module():
    # Set before any test-scoped fixture, so before the guard looks.
    found = app.zz_already_imported.VALUE
    app.zz_already_imported.VALUE = "held for the module"
    yield
    app.zz_already_imported.VALUE = found


def test_a_value_set_after_an_earlier_tests_import(held_for_the_module):
    # Not undone in favour of the value the import in an earlier test set.
    assert app.zz_already_imported.VALUE == "held for the module"


def test_a_module_reloaded_and_put_back(monkeypatch):
    # As test_schema_migration reloads app.database.session.
    import app.zz_reloaded
    for name, value in list(vars(app.zz_reloaded).items()):
        if not name.startswith("__"):
            monkeypatch.setattr(app.zz_reloaded, name, value)
    importlib.reload(app.zz_reloaded)
'''

APP_MODULES = {
    "zz_already_imported.py": "VALUE = None\n",
    "zz_sets_the_imported_one.py": (
        "import app.zz_already_imported\n"
        "SET = object()\n"
        "app.zz_already_imported.VALUE = SET\n"),
    "zz_brought_in.py": "VALUE = None\n",
    "zz_sets_the_one_it_imports.py": (
        "import app.zz_brought_in\n"
        "SET = object()\n"
        "app.zz_brought_in.VALUE = SET\n"),
    "zz_reloaded.py": "VALUE = []\n",
}


@pytest.fixture(scope="module")
def probe_run(tmp_path_factory):
    probe = tmp_path_factory.mktemp("guard") / "test_probe.py"
    probe.write_text(_PROBE)
    extra = probe.parent / "app_extra"
    extra.mkdir()
    for name, text in APP_MODULES.items():
        (extra / name).write_text(text)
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


def test_a_name_rebound_to_an_equal_value_fails_by_name(probe_run):
    name = "test_a_name_rebound_to_an_equal_value"
    assert _summary(probe_run, "ERROR", name), (
        "a test that rebound the scan route's progress counters to an equal "
        "dict was not failed for it:\n" + probe_run.stdout[-3000:])
    assert "rebound app.api.routes.scan._scan_progress" in _teardown_error(
        probe_run, name)


def test_the_guard_puts_the_same_object_back_for_the_next_test(probe_run):
    _passed_cleanly(probe_run, "test_the_name_holds_its_own_object_again")


def test_contents_changed_in_place_fail_by_name(probe_run):
    name = "test_a_dict_changed_in_place"
    assert _summary(probe_run, "ERROR", name), (
        "a test that changed the scan route's progress counters in place was "
        "not failed for it:\n" + probe_run.stdout[-3000:])
    assert "changed what app.api.routes.scan._scan_progress holds" in (
        _teardown_error(probe_run, name))


def test_the_guard_puts_the_contents_back_in_the_same_object(probe_run):
    _passed_cleanly(probe_run, "test_its_contents_are_back_in_the_same_dict")


def test_a_name_rebound_on_a_module_first_imported_in_the_test_fails(probe_run):
    name = "test_a_name_rebound_on_a_module_the_test_imported_first"
    assert _summary(probe_run, "ERROR", name), (
        "a test that imported a module and rebound a name on it was not "
        "failed for it:\n" + probe_run.stdout[-3000:])
    assert "rebound app.core." in _teardown_error(probe_run, name)


def test_what_monkeypatch_rebound_is_not_counted(probe_run):
    # Including a change to the object monkeypatch put in place, which goes
    # with it.
    _passed_cleanly(probe_run, "test_an_existing_name_monkeypatch_rebound")


def test_what_an_import_does_to_a_module_already_imported_is_not_counted(probe_run):
    _passed_cleanly(probe_run, "test_an_import_that_changes_a_module_already_imported")


def test_what_an_import_does_to_a_module_it_imports_is_not_counted(probe_run):
    _passed_cleanly(probe_run, "test_an_import_that_changes_a_module_it_imports")


def test_an_earlier_tests_import_is_not_the_next_tests_before(probe_run):
    _passed_cleanly(probe_run, "test_a_value_set_after_an_earlier_tests_import")


def test_a_reload_put_back_through_monkeypatch_is_not_counted(probe_run):
    _passed_cleanly(probe_run, "test_a_module_reloaded_and_put_back")
