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


def _run_probe(tmp_path):
    probe = tmp_path / "test_leaks.py"
    probe.write_text(_PROBE)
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
