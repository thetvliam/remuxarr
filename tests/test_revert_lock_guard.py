"""
conftest's guard fails a test that leaves the revert lock held.

app.core.revert_lock is process-wide state: the file a revert is rewriting,
which the worker's and AC3 Forge's claims step round, and the point being
restored, over which a second revert is refused. test_revert_routes' client
fixture released it when a test started and not when it ended, so eleven
tests could leave it held. Serially the next test came from the same module
and cleared it; under pytest-xdist the next test in a worker came from
anywhere, and since every test database numbers its files from 1,
test_timecode_track and test_track_regions failed waiting for jobs that
were never claimed.

The guard (_the_revert_lock_is_released_when_a_test_ends in conftest.py)
turns that into a failure of the test that leaked, and releases the lock so
nothing after it is affected. These tests run a small file of leaking tests
in a child pytest that loads conftest.py as a plugin, because a guard can
only be seen failing a test other than the one checking it.

Verified by mutation, 5 applied, 5 killed, each first run against the suite
without this module (the first serially, without the guard, as CI ran it;
the others at -n 2 with the guard) and surviving it:
- test_revert_routes' client fixture not releasing on the way out (killed
  by the guard itself: eleven of that module's tests error at teardown);
- the guard never failing a test (first test here);
- the guard not releasing what it reported (second test);
- the guard looking only at the file, or only at the point (first test,
  on the point-only and the file-only probe respectively).

A revert's thread ends by releasing the lock, so one left running by its
test released the next test's lock: three tests in test_revert_routes left
one. conftest's _the_tests_revert_threads_have_ended fails such a test once
the thread has ended. Its tests here run a second probe file the same way.
Verified by mutation, 3 applied, 3 killed, run against the full suite (the
guard was new, so there was no earlier code to run them against):
- the guard never failing a test (the first thread test);
- the guard looking for a thread of another name (both thread tests);
- the guard not waiting for the thread before failing (the second thread
  test, whose probe holds the lock across the thread's release).
The client fixture's own wait is test_revert_routes' to record.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Run in the order written: each leak is one the guard has to name, and the
# last test fails if any of them was left behind.
_PROBE = '''
from app.core import revert_lock


def test_a_revert_left_running():
    revert_lock.acquire(file_id=1, point_id=1, path="/media/a.mkv")


def test_only_a_point_left_held():
    revert_lock.acquire(file_id=None, point_id=7, path=None)


def test_only_a_file_left_held():
    revert_lock._reverting_file_id = 3


def test_the_lock_is_free_afterwards():
    assert revert_lock.status()["point_id"] is None
    assert revert_lock.reverting_file_id() is None
'''


def _run_probe(tmp_path, source=_PROBE):
    probe = tmp_path / "test_leaks.py"
    probe.write_text(source)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider",
         "-p", "no:randomly", "-p", "tests.conftest", str(probe)],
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


def test_each_test_that_leaves_the_lock_held_fails_by_name(tmp_path):
    result = _run_probe(tmp_path)

    assert result.returncode == 1, result.stdout[-3000:]
    for name in ("test_a_revert_left_running",
                 "test_only_a_point_left_held",
                 "test_only_a_file_left_held"):
        assert _summary(result, "ERROR", name), (
            f"{name} left the revert lock held and was not failed for it:\n"
            + result.stdout[-3000:]
        )
        assert "left the revert lock held" in _teardown_error(result, name)


def test_the_guard_releases_the_lock_so_the_next_test_is_unaffected(tmp_path):
    result = _run_probe(tmp_path)

    assert _summary(result, "PASSED", "test_the_lock_is_free_afterwards"), (
        "a leak the guard reported was still held for the next test:\n"
        + result.stdout[-3000:]
    )
    assert not _summary(result, "ERROR", "test_the_lock_is_free_afterwards")


# A revert thread is a daemon thread named as restore() names it. The one
# left running sleeps long enough to outlast its test and then releases the
# lock, as _run_revert's last act does; the test after it holds the lock
# across that moment. The one that ends with its test is joined there.
_THREAD_PROBE = '''
import threading
import time

from app.core import revert_lock


def _revert_thread(target, *args):
    return threading.Thread(target=target, args=args, name="remuxarr-revert", daemon=True)


def _sleep_then_release():
    time.sleep(0.3)
    revert_lock.release()


def test_a_revert_thread_left_running():
    _revert_thread(_sleep_then_release).start()


def test_the_next_test_keeps_its_lock():
    revert_lock.acquire(file_id=2, point_id=2, path="/media/b.mkv")
    try:
        time.sleep(0.6)
        assert revert_lock.status()["point_id"] == 2, "released by an earlier test's thread"
    finally:
        revert_lock.release()


def test_a_revert_thread_that_ends_with_its_test():
    thread = _revert_thread(time.sleep, 0.05)
    thread.start()
    thread.join()


def test_another_thread_left_running():
    threading.Thread(target=time.sleep, args=(0.3,), name="something-else", daemon=True).start()
'''


def test_a_test_that_leaves_a_revert_thread_running_fails_by_name(tmp_path):
    result = _run_probe(tmp_path, _THREAD_PROBE)

    assert _summary(result, "ERROR", "test_a_revert_thread_left_running"), (
        "a test left a revert thread running and was not failed for it:\n"
        + result.stdout[-3000:]
    )
    assert "left 1 revert thread(s) running" in _teardown_error(
        result, "test_a_revert_thread_left_running")
    for name in ("test_a_revert_thread_that_ends_with_its_test",
                 "test_another_thread_left_running"):
        assert _summary(result, "PASSED", name), result.stdout[-3000:]
        assert not _summary(result, "ERROR", name), result.stdout[-3000:]


def test_the_guard_waits_for_the_thread_so_the_next_test_keeps_its_lock(tmp_path):
    result = _run_probe(tmp_path, _THREAD_PROBE)

    assert _summary(result, "PASSED", "test_the_next_test_keeps_its_lock"), (
        "a revert thread the guard reported ran on into the next test:\n"
        + result.stdout[-3000:]
    )
