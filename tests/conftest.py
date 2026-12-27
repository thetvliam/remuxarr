"""
Shared fixtures for the Remuxarr test suite.

BASE_SETTINGS provides sensible, realistic defaults for every setting
analyze_file() reads — individual tests only need to override the specific
setting they care about, via BASE_SETTINGS | {"some_setting": value}.

make_track() builds a single track dict without repeating every key every
time — pass only the fields that matter for a given test.
"""
import atexit
import os
import shutil
import sys
import tempfile
import threading

# Must be set before ANY test module first imports app.database.session
# (directly or transitively, e.g. via app.core.worker): that module's
# import mkdir()s DATABASE_PATH's parent, and the production default
# (/config) isn't writable on dev machines or CI runners. conftest.py is
# imported by pytest before every test module, making this the one place
# that reliably runs first. setdefault, not assignment — an explicitly
# configured environment still wins.
#
# Each run gets a directory of its own for the database and for TEMP_DIR,
# removed when the run ends. Both used to be fixed paths, shared by every
# run on the machine: two runs at once (a mutation run beside another, say)
# each deleted the other's database at the start, and jobs staging as
# job_1.remuxarr_tmp in the one /tmp/remuxarr wrote over each other's
# output. A test that does not set TEMP_DIR itself stages there, and two
# copies of test_revert_multiple_jobs run together failed three tests
# between them. It also kept tests out of the folder a Remuxarr running on
# the same machine uses.
#
# "A run" means each process, not each pytest command. A process started
# from a test run inherits the environment this file has just written, and
# setdefault would take those paths for configured ones: every pytest-xdist
# worker shared the controller's database, deleting it as each one
# started, and staged its first revert as the same revert_1.remuxarr_tmp
# as the others, so revert and job tests failed whenever the suite ran
# with -n. The collect-only run in test_deployment_config deleted the
# parent run's database the same way. So the process that makes a
# directory records itself in _RUN_OWNER, and a different process drops a
# path that points into that directory before taking its own. A path
# configured in the environment is kept, and so is the first import's
# directory when this file is imported again in the same process, as
# tests.conftest.
_RUN_OWNER = "PYTEST_REMUXARR_RUN_DIR"
_RUN_PATHS = (("REMUXARR_DATABASE_PATH", "remuxarr.db"), ("REMUXARR_TEMP_DIR", "tmp"))
_run_dir = tempfile.mkdtemp(prefix="remuxarr-test-")
atexit.register(shutil.rmtree, _run_dir, ignore_errors=True)
_owner_pid, _, _owner_dir = os.environ.get(_RUN_OWNER, "").partition(":")
if _owner_pid != str(os.getpid()):
    for _name, _leaf in _RUN_PATHS:
        if _owner_dir and os.environ.get(_name) == os.path.join(_owner_dir, _leaf):
            del os.environ[_name]
    os.environ[_RUN_OWNER] = f"{os.getpid()}:{_run_dir}"
for _name, _leaf in _RUN_PATHS:
    os.environ.setdefault(_name, os.path.join(_run_dir, _leaf))

# Start every run from an empty database, so a local run is the same run CI
# gets.
#
# Each run's own directory starts empty anyway; this is for a database path
# set in the environment, which is the same file every run.
#
# This is not tidiness. A shared sqlite file survives between local runs
# and accumulates whatever tables and rows earlier runs created, so a test
# that reaches the real SessionLocal instead of an isolated one PASSES
# locally on state a previous run left behind, and fails on a clean
# checkout. Ten tests shipped that way and were caught by CI rather than
# here, having passed locally every time.
#
# Deleting it means such a test fails in both places, immediately and for
# the same reason. Tests that genuinely want a database build their own
# in-memory one; nothing legitimately depends on this file's contents
# outliving a run.
_db_path = os.environ["REMUXARR_DATABASE_PATH"]
if os.path.exists(_db_path):
    os.remove(_db_path)

import pytest

from tests import app_module_names, engine_disposal

# Before any test module imports the app: see tests/app_module_names.py.
app_module_names.install()


@pytest.fixture(autouse=True)
def _the_revert_lock_is_released_when_a_test_ends():
    """
    Fail a test that leaves app.core.revert_lock held, and release it.

    The lock is process-wide: it tells the worker and AC3 Forge which file
    a revert is rewriting, and they step round that file's jobs. A test
    that took it and never let go left the next test's file 1 unclaimable,
    since every test database numbers its files from 1, and in a serial run
    that never showed because the next test came from the same module and
    cleared it. Under pytest-xdist the failures turned up in whichever
    tests in other modules ran next (test_revert_routes' client fixture,
    until it released on the way out as well as in).

    Released before failing, so the failure stays with the test that
    caused it. Not a fixture that only releases: that would hide the next
    leak instead of naming it. tests/test_revert_lock_guard.py runs a
    leaking test through this file to show it fails.
    """
    yield
    from app.core import revert_lock

    held = revert_lock.status()
    held["file_id"] = revert_lock.reverting_file_id()
    revert_lock.release()
    if held["point_id"] is not None or held["file_id"] is not None:
        pytest.fail(
            f"the test left the revert lock held ({held}); release it "
            f"when the test ends, or every later test in this process "
            f"steps round that file's jobs",
            pytrace=False,
        )


_REVERT_THREAD = "remuxarr-revert"  # the name restore() gives its thread
_REVERT_THREAD_WAIT = 10.0          # seconds; a test's revert ends in milliseconds


@pytest.fixture(autouse=True)
def _the_tests_revert_threads_have_ended(monkeypatch):
    """
    Fail a test that leaves a revert thread running, once the thread ends.

    POST /api/revert/{id}/restore/ starts a daemon thread and returns, so
    a test that only checks the response can end with the revert still
    going. Three in test_revert_routes did. The thread then finished
    during whichever test came next, and its last act is
    revert_lock.release(): a scratch test that held the lock for half a
    second after the first of them found it released, on both runs. Slowed
    by 200 ms, two of the three were still running when the session ended.

    Waits for the thread before failing, so the next test is never the one
    it lands in. Requests monkeypatch so that it is set up after it and
    torn down before its undo: the thread finishes with the state its test
    gave it. Named to sort after the revert lock guard, so it tears down
    first and the thread's own release comes before that guard looks. A
    thread that was already running when the test started is not this
    test's. tests/test_revert_lock_guard.py runs a leaking test through
    this file to show it fails.
    """
    before = {t for t in threading.enumerate() if t.name == _REVERT_THREAD}
    yield
    left = [t for t in threading.enumerate()
            if t.name == _REVERT_THREAD and t not in before and t.is_alive()]
    for thread in left:
        thread.join(_REVERT_THREAD_WAIT)
    if left:
        still = sum(t.is_alive() for t in left)
        pytest.fail(
            f"the test left {len(left)} revert thread(s) running"
            + (f", {still} still running after {_REVERT_THREAD_WAIT:.0f} s" if still else "")
            + "; wait for a revert the test starts (test_revert_routes' client "
            "fixture does), or it ends during a later test and releases that "
            "test's revert lock",
            pytrace=False,
        )


def _app_module_state():
    """The state of each imported app.* module (app_module_names.state_of)."""
    return {name: app_module_names.state_of(module)
            for name, module in list(sys.modules.items())
            if module is not None and app_module_names.is_app_module(name)}


def _put_back(value, contents):
    """Give a set, dict, list or deque the contents it had, in place."""
    value.clear()
    if isinstance(value, (dict, set)):
        value.update(contents)
    else:
        value.extend(contents)


# Its name decides when it runs. pytest sets up the autouse fixtures of one
# file in the order of their names, not the order they are written, and
# tears them down in reverse, so this guard, sorting before
# _the_revert_lock_is_released_when_a_test_ends, is checked after it: that
# guard has already released the lock and named the leak, and the lock's
# state is as the test found it by the time this one looks. A name sorting
# after it would put the lock back here first, under a message about module
# state; tests/test_revert_lock_guard.py fails if that happens.
@pytest.fixture(autouse=True)
def _app_modules_are_left_as_the_test_found_them():
    """
    Fail a test that leaves an app module different from how it found it,
    and put the module back.

    Three kinds of difference are counted:

      • a new name. Five fixtures kept their recorded calls on the real
        modules (plex._calls, scheduler._cfg and others), and every one
        stayed there for the rest of the run;
      • a name that holds a different object. The scan route's progress
        counters, the worker's task and running flag, its forge run and
        the scheduler's last check were left changed by 37 tests, through
        the route fixture's own reset, start_worker, _loop and the app's
        lifespan. The same object, not an equal value: 17 of the 19 that
        left the scan route's counters left an equal dict, and code that
        imported the name holds the old one;
      • a set, dict, list or deque whose contents changed. None did when
        this was added, which is the reason to keep it so: a worker set
        left holding a job id makes that id look active to every later
        test in the process.

    Nothing in the app read any of them in a way another test saw, but a
    module is shared by every later test in the process, and what one test
    leaves there is state another can trip over. Change it with
    monkeypatch (setattr, with raising=False for a new name, or setitem),
    which puts it back when the test ends.

    An autouse fixture here is set up before monkeypatch, so its check runs
    after monkeypatch has undone its changes. A module the test imported
    for the first time is compared with its state when its import finished,
    and what an import changed in the modules already imported is taken as
    it left them (tests/app_module_names.py). Not counted: a submodule's
    name, which its first import binds in its package, and dunder names,
    since a warning raised from app code adds or fills __warningregistry__.

    Not seen: what an object held by a module holds (an attribute of
    app.config.settings, the WebSocket manager's connections), contents
    below the first level, and a change made later by a thread an earlier
    test left running, which would be blamed on the test running then.

    Put back before failing, as the revert lock guard releases first, so
    the failure stays with the test that caused it.
    tests/test_module_attribute_guard.py runs leaking tests through this
    file to show it fails.
    """
    before = _app_module_state()
    app_module_names.SET_BY_IMPORT.clear()
    yield
    by_import = dict(app_module_names.SET_BY_IMPORT)
    left, rebound, changed = [], [], []
    for name, module in list(sys.modules.items()):
        if module is None or not app_module_names.is_app_module(name):
            continue
        then = dict(before[name] if name in before else app_module_names.AT_IMPORT[name])
        # What a module's first import did here is not the test's doing,
        # and is not undone (tests/app_module_names.py).
        then.update({attr: state for (owner, attr), state in by_import.items()
                     if owner == name})
        namespace = module.__dict__.copy()
        for attr in sorted(namespace):
            if attr.startswith("__") and attr.endswith("__"):
                continue
            if attr not in then:
                if sys.modules.get(f"{name}.{attr}") is namespace[attr]:
                    continue
                left.append((module, attr))
                continue
            value, contents = then[attr]
            if namespace[attr] is not value:
                rebound.append((module, attr, value))
            elif contents is not None and contents != value:
                changed.append((module, attr, value, contents))
    for module, attr in left:
        delattr(module, attr)
    for module, attr, value in rebound:
        setattr(module, attr, value)
    for module, attr, value, contents in changed:
        _put_back(value, contents)
    found = (
        [f"left {module.__name__}.{attr} on the module" for module, attr in left]
        + [f"rebound {module.__name__}.{attr}" for module, attr, _ in rebound]
        + [f"changed what {module.__name__}.{attr} holds"
           for module, attr, _, _ in changed]
    )
    if found:
        pytest.fail(
            "the test " + ", ".join(found) + "; make the change with "
            "monkeypatch (setattr, with raising=False for a new name, or "
            "setitem) so it is undone when the test ends",
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _dispose_the_engines_the_test_made():
    """See tests/engine_disposal.py."""
    engine_disposal.begin()
    yield
    engine_disposal.end()


def memory_engine():
    """
    An in-memory SQLite engine that survives being used from more than one
    thread.

    Two defaults make the plain `create_engine("sqlite://")` unusable as
    soon as anything leaves the calling thread, and both fail the same
    confusing way — "no such table", as though the schema were never
    created:

      • Every new connection to ":memory:" gets its OWN empty database.
        StaticPool keeps exactly one, so the tables created on it are the
        tables everything sees.
      • SQLite refuses a connection used from a thread other than the one
        that opened it. Production sets check_same_thread=False for the
        same reason — the worker does its database work on executor
        threads — so the tests should match.

    Any test touching code that awaits run_in_executor, or that goes
    through TestClient, needs this rather than the bare call.

    The engine is disposed when the test ends (tests/engine_disposal.py),
    so call this inside a test or a function-scoped fixture.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    return engine_disposal.dispose_after_test(create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    ))

# Every settings key analyze_file() actually reads, confirmed directly
# against app/core/decision.py rather than assumed — see the grep this was
# built from if these ever need re-verifying:
#   grep -oP 'settings\.get\("[^"]+"' app/core/decision.py
#
# THESE MUST MATCH app/database/session.py's DEFAULT_APP_SETTINGS.
#
# Two of them did not, and it mattered. extract_text_subtitles_to_srt was
# False here while production ships True — so the suite's largest and most
# trusted module ran every test with subtitle extraction OFF, i.e. against a
# configuration almost no install uses. That flag is what routes a kept text
# subtitle down the extract_subtitle path instead of copy_track, and the
# language-override pass only ever rewrote copy/transcode actions. The result
# was a whole data path that no default-configured test could reach.
#
# Flipping it changed no test outcome, because every subtitle-sensitive test
# in test_decision.py already sets the flag explicitly. That is precisely why
# the gap survived: the default never mattered to the tests that cared, and no
# test combined extraction with always_ask at all.
#
# fix_undefined_language was False (the old boolean spelling) where
# production writes one of three strings. The engine no longer maps a
# boolean at all: none can reach it (decision._resolve_und_mode).
#
# A test needing a non-production value should set it explicitly on the
# `settings` fixture, as the extraction tests already do.
BASE_SETTINGS = {
    "keep_audio_languages":         ["eng"],
    "keep_default_audio":           True,
    "keep_subtitle_languages":      ["eng"],
    "keep_forced_subtitles":        True,
    # Unsuffixed = subtitles, _audio = audio. Both present and both at the
    # production default, so a test that cares about one type has to say so
    # rather than inheriting the other type's value by accident.
    "fix_undefined_language":         "always_leave",
    "fix_undefined_language_audio":   "always_leave",
    "undefined_language_value":       "eng",
    "remove_undefined_audio":         "never",
    "remove_undefined_subtitles":     "never",
    "prefer_mp4_container":         True,
    "extract_text_subtitles_to_srt": True,
    "existing_srt_handling":        "keep_both",
    "add_faststart_to_mp4":         True,
}


def make_track(
    stream_index=0,
    track_type="audio",
    codec="aac",
    language="und",
    channels=2,
    channel_layout="stereo",
    is_default=False,
    is_forced=False,
    is_hearing_impaired=False,
    is_dub=False,
    title=None,
):
    """Build one track dict matching probe.extract_tracks()'s output shape."""
    return {
        "stream_index":        stream_index,
        "track_type":          track_type,
        "codec":               codec,
        "language":            language,
        "channels":            channels,
        "channel_layout":      channel_layout,
        "is_default":          is_default,
        "is_forced":           is_forced,
        "is_hearing_impaired": is_hearing_impaired,
        "is_dub":              is_dub,
        "title":               title,
    }


def make_file_info(path="/media/movies/Test Movie (2020)/Test Movie (2020).mp4",
                    container="mp4", video_codec="h264", font_attachments=0,
                    original_language=None):
    """
    file_info as scanner._file_info_for() builds it, which is the only place
    production builds it.

    font_attachments defaults to 0, the stored count for a file with no
    fonts. The key is always present in production, so it is always present
    here too rather than only in the tests that care about it.

original_language defaults to None, a file Sonarr or Radarr has told
nothing about, which is every file until a webhook or a re-check does; the
key is always present in production too.

    This docstring used to name probe.extract_format_info() as the source.
    That function does count the fonts, but production never passed its
    output to analyze_file(): three callers each built their own dict and
    none included the count, so the font gate never fired while every test
    of it passed on dicts built here. test_font_attachment_pipeline.py now
    covers the callers.
    """
    return {
        "path":             path,
        "container":        container,
        "video_codec":      video_codec,
        "font_attachments": font_attachments,
        "original_language": original_language,
    }


@pytest.fixture
def settings():
    """A fresh copy of BASE_SETTINGS per test — mutate freely, no cross-test leakage."""
    return dict(BASE_SETTINGS)
