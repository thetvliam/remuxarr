"""
The image's entrypoint runs the container as PUID:PGID with UMASK.

The bug this file exists for (issue #65)
----------------------------------------
The image ran as root, and the only way to run it as another user was
`docker run --user`. Measured with the real app run as 99:100 on an
install made as root: it did not start (its database was root's: "attempt
to write a readonly database"); with the database given away by hand,
every job failed on the root-owned temp directory; with that given away
too, jobs ran with no revert point and a deleted point left a sidecar
nothing could remove. app/entrypoint.py now starts as root, gives the
database, the recycle bin and the temp directory to PUID:PGID, and drops
to them before running the image's command. Neither set keeps root, as
before.

Every test that calls into the entrypoint replaces the calls that change
the process (setgroups, setgid, setuid, umask, chown, exec) with
recorders, through the autouse fixture below, so that a suite run as
root, as it is in the sandbox, can never drop its own privileges or hand
its own files away. The two child-process tests run the real thing: one
everywhere, without PUID, and one only as root, which drops a real
process to 99:100 and gives real files away.

All of these fail before the change because app.entrypoint did not
exist, and the Dockerfile test because it had no ENTRYPOINT; their
evidence is the mutants below.

Verified by mutation, 17 applied to app/entrypoint.py, 17 killed, run as
root. The first 13 against this file, test_deployment_config.py and the
files that read app/'s sources as text. Two of them were run against the
suite as it stood first (no setgroups, unset meaning 99:100) and survived,
as nothing imported the entrypoint. Every one of the 13 is also killed by
a test that runs as an ordinary user, as CI runs them, not only by the
root-only one:

  • No setgroups                          → killed by the drop-order test
                                            and test_root_by_number_...
  • setuid before setgid                  → killed by the same two, and
                                            the root-only test
  • Neither set meaning 99:100            → killed by every case of
                                            test_with_neither_set_... and
                                            the child-process test
  • UMASK read as decimal                 → killed by the umask cases
                                            whose digits differ in base 10,
                                            and the child-process test
  • UMASK not applied                     → killed by every umask case,
                                            and both child-process tests
                                            that set one
  • A missing PGID defaulting to 100      → killed by every case of
                                            test_only_one_of_them_... and
                                            its child-process test
  • chown following symlinks              → killed by test_a_symlink_...
                                            and the root-only test (the
                                            link's target given away)
  • Every entry in the database's
    directory given                       → killed by test_only_remuxarrs_
                                            own_names_are_given, the
                                            database path test and the
                                            root-only test
  • The recycle directory skipped         → killed by test_only_remuxarrs_
                                            own_names_are_given and the
                                            root-only test
  • The temp directory skipped            → killed by the same two
  • A missing recycle directory made      → killed only by test_a_missing_
                                            recycle_directory_...
  • The command run before the drop       → killed by the drop-order test,
                                            test_root_by_number_... and the
                                            root-only test
  • The root check removed, so a process
    started with --user tries to drop     → killed by both started-as tests

Four for the log line (PARKED item 67), each run against the whole suite,
and first against the suite as it stood, which all four survived (it
checked only "running as 99:100"):

  • Every place named, there or not (the
    old line)                             → killed by both leaves-out tests
  • The database's folder always named    → killed by the database folder
                                            test
  • Only the first place named            → killed by the names-every-
                                            place test, the database
                                            folder test and the root-only
                                            test
  • The places looked at after the drop   → killed only by the root-only
                                            test, so not in CI: under
                                            pytest's 700 temp root,
                                            99:100 sees none of them, and
                                            the line named nothing

And one to the Dockerfile, run first against the three test files that
read it, which it survived:

  • No ENTRYPOINT line                    → killed only by test_deployment_
                                            config.py's test_the_image_
                                            starts_through_the_entrypoint

No equivalent mutants.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app import entrypoint
from app.config import settings as app_settings

REPO = Path(__file__).resolve().parent.parent
CMD = ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "9191"]


class _Exec(Exception):
    """Raised by the recorded execvp, which, like the real one, never
    returns to its caller."""


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    """Record, in order, every call that would change the process."""
    seen = []

    def recorder(name, result=None):
        def record(*args, **kwargs):
            seen.append((name, args, kwargs))
            return result
        return record

    def execvp(file, args):
        seen.append(("execvp", (file, list(args)), {}))
        raise _Exec

    for name in ("setgroups", "setgid", "setuid", "chown"):
        monkeypatch.setattr(os, name, recorder(name))
    monkeypatch.setattr(os, "umask", recorder("umask", 0o022))
    monkeypatch.setattr(os, "execvp", execvp)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    return seen


def _names(calls):
    return [c[0] for c in calls]


def _run(env, argv=CMD):
    with pytest.raises(_Exec):
        entrypoint.main(list(argv), env)


@pytest.fixture
def layout(tmp_path, monkeypatch):
    """A /config, /recycle and temp directory as an install that has run
    leaves them, with something of someone else's in each, and the app's
    settings pointed at them."""
    config = tmp_path / "config"
    recycle = tmp_path / "recycle"
    temp = tmp_path / "tmp"
    for d in (config, recycle, temp):
        d.mkdir()
    for name in ("remuxarr.db", "remuxarr.db-wal", "remuxarr.db-shm",
                 "remuxarr.db.importing", "remuxarr.db.pending-import",
                 "remuxarr.db.replaced-20261210-120000",
                 "remuxarr.db.replaced-20261210-120000-wal",
                 "notes.txt", "remuxarr.dbx", "old-remuxarr.db"):
        (config / name).touch()
    (config / "other").mkdir()
    for name in ("12_34.remuxarr_revert", "12_35.part", "notes.txt"):
        (recycle / name).touch()
    (recycle / "keep").mkdir()
    for name in ("job_7.remuxarr_tmp", "job_7_srt_2.remuxarr_tmp",
                 "forge_8.forge_tmp", "something.bin"):
        (temp / name).touch()
    monkeypatch.setattr(app_settings, "DATABASE_PATH",
                        str(config / "remuxarr.db"), raising=False)
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(recycle), raising=False)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(temp), raising=False)
    return tmp_path


# ── Neither set: as before ───────────────────────────────────────────────────

@pytest.mark.parametrize("env", [{}, {"PUID": "", "PGID": ""},
                                 {"PUID": " ", "PGID": "  "}],
                         ids=["absent", "empty", "blank"])
def test_with_neither_set_the_command_runs_as_root_untouched(env, calls, capsys):
    """An empty field, as an Unraid template leaves a variable whose value
    was cleared, counts as unset."""
    _run(env)
    assert calls == [("execvp", (CMD[0], CMD), {})]
    assert capsys.readouterr().err == ""


# ── Both set ─────────────────────────────────────────────────────────────────

def test_the_files_are_given_away_then_the_process_drops_in_order(layout, calls, capsys):
    """
    setgroups, setgid and setuid in that order, after every chown and
    before the command. The group calls need root, so they cannot follow
    setuid (measured: EPERM), and without setgroups root's supplementary
    groups survive the drop (measured: groups 0, 6 and 10 kept as 99:100).
    """
    _run({"PUID": "99", "PGID": "100"})
    names = _names(calls)
    assert names[-4:] == ["setgroups", "setgid", "setuid", "execvp"]
    assert set(names[:-4]) == {"chown"}
    assert calls[-4][1] == ([100],)
    assert calls[-3][1] == (100,)
    assert calls[-2][1] == (99,)
    assert calls[-1][1] == (CMD[0], CMD)
    assert all(c[1][1:] == (99, 100) for c in calls if c[0] == "chown")
    assert "running as 99:100" in capsys.readouterr().err


def test_root_by_number_is_a_valid_choice(layout, calls):
    _run({"PUID": "0", "PGID": "0"})
    assert _names(calls)[-4:] == ["setgroups", "setgid", "setuid", "execvp"]
    assert calls[-2][1] == (0,)


# ── The log line names the places that are there (PARKED item 67) ──────────
#
# It named the database's folder, the recycle bin and TEMP_DIR whatever was
# there, so a recycle bin not mounted (the usual way to leave revert points
# off), or a TEMP_DIR that could not be created, read as given away.

def _line(capsys):
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if "running as 99:100" in line]
    assert len(lines) == 1, err
    return lines[0]


def test_the_log_line_names_every_place_that_is_there(layout, calls, capsys):
    _run({"PUID": "99", "PGID": "100"})
    assert (f" in {layout / 'config'}, {layout / 'recycle'} and "
            f"{layout / 'tmp'} to 99:100") in _line(capsys)


def test_the_log_line_leaves_out_a_place_that_is_not_there(layout, calls, capsys):
    shutil.rmtree(layout / "recycle")
    shutil.rmtree(layout / "tmp")
    _run({"PUID": "99", "PGID": "100"})
    line = _line(capsys)
    assert f" in {layout / 'config'} to 99:100" in line
    assert str(layout / "recycle") not in line
    assert str(layout / "tmp") not in line


def test_the_log_line_leaves_out_a_database_folder_not_made_yet(layout, calls, capsys, monkeypatch):
    """A REMUXARR_DATABASE_PATH whose folder does not exist yet: nothing in
    the entrypoint makes it (app.database.session does, after the drop,
    measured), so nothing there is given."""
    missing = layout / "elsewhere"
    monkeypatch.setattr(app_settings, "DATABASE_PATH",
                        str(missing / "remuxarr.db"), raising=False)
    _run({"PUID": "99", "PGID": "100"})
    line = _line(capsys)
    assert str(missing) not in line
    assert f" in {layout / 'recycle'} and {layout / 'tmp'} to 99:100" in line


@pytest.mark.parametrize("env,missing", [({"PUID": "99"}, "PGID"),
                                         ({"PGID": "100"}, "PUID"),
                                         ({"PUID": "99", "PGID": ""}, "PGID")],
                         ids=["puid-only", "pgid-only", "pgid-empty"])
def test_only_one_of_them_stops_the_container(env, missing, calls, capsys):
    """A guessed group would look right and not be, so neither is
    defaulted from the other."""
    with pytest.raises(SystemExit) as exited:
        entrypoint.main(list(CMD), env)
    assert exited.value.code == 1
    assert calls == []
    assert f"{missing} is not" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["nobody", "-1", "99.0", "0x63",
                                   "4294967295", "99 100"])
def test_an_id_that_is_not_a_number_stops_the_container(value, calls, capsys):
    """4294967295 is -1 to chown, which means "leave it as it is"."""
    with pytest.raises(SystemExit) as exited:
        entrypoint.main(list(CMD), {"PUID": value, "PGID": "100"})
    assert exited.value.code == 1
    assert calls == []
    assert "PUID is" in capsys.readouterr().err


def test_with_no_command_it_says_so(calls, capsys):
    with pytest.raises(SystemExit) as exited:
        entrypoint.main([], {})
    assert exited.value.code == 2
    assert calls == []
    assert "no command" in capsys.readouterr().err


# ── UMASK ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,mask", [("000", 0), ("022", 0o022),
                                        ("002", 0o002), ("0022", 0o022),
                                        ("7", 0o007), ("0777", 0o777)])
@pytest.mark.parametrize("ids", [{}, {"PUID": "99", "PGID": "100"}],
                         ids=["as-root", "with-ids"])
def test_umask_is_read_as_octal_and_applied(value, mask, ids, layout, calls):
    """Applied with or without PUID: a umask means the same to root."""
    _run({**ids, "UMASK": value})
    umasks = [c[1] for c in calls if c[0] == "umask"]
    assert umasks == [(mask,)]


@pytest.mark.parametrize("value", ["999", "0o22", "1022", "00022", "abc",
                                   "-022", "22 2"])
def test_a_umask_that_is_not_octal_stops_the_container(value, calls, capsys):
    with pytest.raises(SystemExit) as exited:
        entrypoint.main(list(CMD), {"UMASK": value})
    assert exited.value.code == 1
    assert calls == []
    assert "UMASK is" in capsys.readouterr().err


# ── What is given ────────────────────────────────────────────────────────────

def test_only_remuxarrs_own_names_are_given(layout):
    """
    The database's directory and the files named after the database; the
    recycle directory, its sidecars and staged .part files; the temp
    directory and Remuxarr's temp files. Nothing else, and nothing below
    them: a /config can be a folder other programs use too.
    """
    c, r, t = layout / "config", layout / "recycle", layout / "tmp"
    got = entrypoint.owned_paths(str(c / "remuxarr.db"), str(r), str(t))
    assert got == [str(p) for p in (
        c,
        c / "remuxarr.db", c / "remuxarr.db-shm", c / "remuxarr.db-wal",
        c / "remuxarr.db.importing", c / "remuxarr.db.pending-import",
        c / "remuxarr.db.replaced-20261210-120000",
        c / "remuxarr.db.replaced-20261210-120000-wal",
        r, r / "12_34.remuxarr_revert", r / "12_35.part",
        t, t / "forge_8.forge_tmp", t / "job_7.remuxarr_tmp",
        t / "job_7_srt_2.remuxarr_tmp",
    )]


def test_the_database_path_setting_decides_the_directory(layout):
    """A REMUXARR_DATABASE_PATH elsewhere moves the handover with it."""
    elsewhere = layout / "data"
    elsewhere.mkdir()
    (elsewhere / "mine.db").touch()
    (elsewhere / "remuxarr.db").touch()
    got = entrypoint.owned_paths(str(elsewhere / "mine.db"), "", "")
    assert got == [str(elsewhere), str(elsewhere / "mine.db")]


def test_a_missing_recycle_directory_is_neither_given_nor_made(layout):
    """Its presence is how the app knows the volume was mounted, so making
    it here would invent a recycle bin nobody chose a place for."""
    missing = layout / "no-recycle"
    got = entrypoint.owned_paths(str(layout / "config" / "remuxarr.db"),
                                 str(missing), "")
    assert not missing.exists()
    assert not any(p.startswith(str(missing)) for p in got)


def test_what_main_gives_is_what_the_settings_name(layout, calls):
    _run({"PUID": "99", "PGID": "100"})
    given = [c[1][0] for c in calls if c[0] == "chown"]
    assert given == entrypoint.owned_paths(app_settings.DATABASE_PATH,
                                           app_settings.RECYCLE_DIR,
                                           app_settings.TEMP_DIR)


def test_a_symlink_is_given_itself_never_its_target(calls):
    """os.chown follows a link (measured), so a link in /config to any file
    would hand that file over."""
    assert entrypoint.hand_over(["/config/remuxarr.db-shm"], 99, 100) == 1
    assert calls == [("chown", ("/config/remuxarr.db-shm", 99, 100),
                      {"follow_symlinks": False})]


def test_a_refused_change_is_reported_and_the_rest_still_given(monkeypatch, capsys):
    """An NFS share that squashes root refuses chown and may still let the
    user write; the app reports what it then cannot do."""
    given = []

    def chown(path, uid, gid, follow_symlinks=True):
        if path == "/b":
            raise PermissionError(1, "Operation not permitted")
        if path == "/gone":
            raise FileNotFoundError(2, "No such file or directory")
        given.append(path)

    monkeypatch.setattr(os, "chown", chown)
    assert entrypoint.hand_over(["/a", "/b", "/gone", "/c"], 99, 100) == 2
    assert given == ["/a", "/c"]
    err = capsys.readouterr().err
    assert "could not give /b to 99:100" in err
    assert "/gone" not in err


# ── Started as another user ──────────────────────────────────────────────────

def test_started_with_user_puid_is_ignored_and_says_so(monkeypatch, calls, capsys):
    """Only root can change user or give files away; `--user` and PUID
    together run as --user, as they would have before."""
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setattr(os, "getuid", lambda: 1000)
    monkeypatch.setattr(os, "getgid", lambda: 1000)
    _run({"PUID": "99", "PGID": "100"})
    assert _names(calls) == ["execvp"]
    assert "--user" in capsys.readouterr().err


def test_started_as_that_user_already_it_runs_quietly(monkeypatch, calls, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 99)
    monkeypatch.setattr(os, "getuid", lambda: 99)
    monkeypatch.setattr(os, "getgid", lambda: 100)
    _run({"PUID": "99", "PGID": "100"})
    assert _names(calls) == ["execvp"]
    assert capsys.readouterr().err == ""


# ── The real thing, in a child process ───────────────────────────────────────

def _child(env, *command):
    return subprocess.run(
        [sys.executable, "-m", "app.entrypoint", *command],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=60)


def _base_env(tmp_path):
    env = {k: v for k, v in os.environ.items()
           if k not in ("PUID", "PGID", "UMASK")}
    env["REMUXARR_DATABASE_PATH"] = str(tmp_path / "config" / "remuxarr.db")
    env["REMUXARR_RECYCLE_DIR"] = str(tmp_path / "recycle")
    env["REMUXARR_TEMP_DIR"] = str(tmp_path / "tmp")
    return env


def test_the_command_runs_in_its_place_with_its_arguments(tmp_path):
    """Runs everywhere, CI included: no PUID, so nothing needs root. The
    command's own arguments arrive as given, spaces and all, in the same
    process (exec, so uvicorn stays PID 1)."""
    env = {**_base_env(tmp_path), "UMASK": "027"}
    r = _child(env, sys.executable, "-c",
               "import os, sys; print(os.getpid(), os.getuid(), "
               "oct(os.umask(0)), sys.argv[1:])", "a", "b c")
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    _pid, uid, mask, args = r.stdout.split(" ", 3)
    assert int(uid) == os.getuid()
    assert mask == "0o27"
    assert args.strip() == "['a', 'b c']"


def test_only_one_of_them_stops_the_real_container(tmp_path):
    r = _child({**_base_env(tmp_path), "PUID": "99"},
               "sh", "-c", "echo ran")
    assert r.returncode == 1
    assert r.stdout == ""
    assert "PGID is not" in r.stderr


@pytest.mark.skipif(os.geteuid() != 0, reason="giving files away needs root")
def test_as_root_a_real_process_drops_and_real_files_are_given(tmp_path):
    """
    The whole path for real: the files named after the database, a sidecar
    and the temp directory end up 99:100; a file of someone else's in
    /config, and the file a symlink there points to, stay root's; the
    command runs as 99:100 in group 100 alone with umask 000.
    """
    config, recycle = tmp_path / "config", tmp_path / "recycle"
    config.mkdir()
    recycle.mkdir()
    for p in (config / "remuxarr.db", config / "remuxarr.db-wal",
              config / "theirs.txt", recycle / "1_2.remuxarr_revert"):
        p.touch()
    (config / "remuxarr.db-shm").symlink_to(config / "theirs.txt")
    r = _child({**_base_env(tmp_path), "PUID": "99", "PGID": "100",
                "UMASK": "000"},
               "sh", "-c", 'echo "$(id -u) $(id -g) $(id -G) $(umask)"')
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["99", "100", "100", "0000"]
    # Named as root: pytest's own temp root is 700 and root's, so after the
    # drop none of the three could be seen (PARKED item 67).
    assert (f" in {config}, {recycle} and {tmp_path / 'tmp'} to 99:100"
            in r.stderr), r.stderr

    def owner(p):
        st = os.lstat(p)
        return st.st_uid, st.st_gid

    for p in (config, config / "remuxarr.db", config / "remuxarr.db-wal",
              config / "remuxarr.db-shm", recycle,
              recycle / "1_2.remuxarr_revert", tmp_path / "tmp"):
        assert owner(p) == (99, 100), p
    assert owner(config / "theirs.txt") == (0, 0)
