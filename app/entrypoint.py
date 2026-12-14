"""
The image's entrypoint. Runs the command it is given, the image's CMD
(uvicorn), as the user and group that PUID and PGID name, with the umask
UMASK names, after giving that user the files Remuxarr keeps outside the
library.

Why it exists (issue #65). The image runs as root. Run with `--user
99:100` instead, an install that had run as root before would not start:
its database belonged to root, and SQLite refused to write to it. With
the database given to that user by hand, every job failed, because the
temp directory was root's too; and with that fixed, jobs ran without
revert points, and a deleted revert point left a sidecar in the recycle
bin that nothing could remove. A fresh install whose bind-mounted
directories belong to root did not start either. Measured
with the real app, a copy of the image's files, and the test library, run
as root and as 99:100: with the three places below given to 99:100, a run
as 99:100 gave the same results, warnings and reverts as one as root.
`--user` cannot fix this itself, as a process that starts as 99:100 can
give nothing away; this one starts as root, gives those places away, and
then drops to PUID:PGID for good.

What is given, at every start, and nothing else:

  - the directory holding the database, and the files named after the
    database: the database, its -wal and -shm, and the .importing,
    .pending-import and .replaced- copies a backup import leaves
    (app/database/session.py, app/api/routes/backup.py);
  - the recycle directory, only if it exists, and the sidecars and their
    staged .part files in it. It is never created: its presence is how the
    app knows the volume was mounted (app/core/recycle.py);
  - the temp directory and Remuxarr's temp files in it.

By name, not recursively, so a /config mapped to a folder other programs
use too cannot have their files changed; the library is never touched. A
symlink is given itself, never what it points to: os.chown follows one, so
a link in /config to a file anywhere would hand that file over. At every
start rather than once, so a file root creates later (a `docker exec`
session, a change of PUID) is given back at the next start.

Neither PUID nor PGID set leaves everything as it was: root, no files
changed. Only one of them stops the container with a message naming the
other, as running with a guessed group would look right and not be.
UMASK applies whenever it is set, as root too.

Plain Python, not setpriv or gosu: whether python:3.14-slim carries
setpriv was not established, and the image's own Python needs nothing
installed. The command replaces this process (os.execvp keeps the PID), so
uvicorn is still PID 1 and gets `docker stop`'s SIGTERM itself.

Imports nothing from the app until it has to (app.config makes the temp
directory as it is imported, as root, when it can, which the handover then
gives away), so with no PUID set nothing of the app runs here at all.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable, Mapping

# One past the largest id: os.chown reads -1 (2**32 - 1 unsigned) as
# "leave this one alone".
_ID_LIMIT = 2**32 - 1

# 0 to 777, with or without a leading 0, as Unraid's templates write it
# (000, 022). Four digits only with a leading 0: the setuid, setgid and
# sticky bits mean nothing in a umask.
_UMASK = re.compile(r"0?[0-7]{1,3}")

# Remuxarr's own names in the temp directory: job_<id>.remuxarr_tmp,
# job_<id>_srt_<n>.remuxarr_tmp and forge_<id>.forge_tmp (app/core/ffmpeg.py,
# app/core/worker.py). The same suffixes the startup sweep collects.
_TEMP_SUFFIXES = (".remuxarr_tmp", ".forge_tmp")


class SetupError(Exception):
    """A PUID, PGID or UMASK the container cannot start with."""


def _read_id(env: Mapping[str, str], name: str) -> int:
    value = env[name].strip()
    if not value.isdigit() or int(value) >= _ID_LIMIT:
        raise SetupError(
            f"{name} is {env[name]!r}. It has to be a number, such as 99 for "
            f"Unraid's nobody or 100 for its users group.")
    return int(value)


def read_ids(env: Mapping[str, str]) -> tuple[int, int] | None:
    """(PUID, PGID), or None when neither is set. Empty counts as unset."""
    puid = env.get("PUID", "").strip()
    pgid = env.get("PGID", "").strip()
    if not puid and not pgid:
        return None
    if not puid or not pgid:
        given, missing = ("PUID", "PGID") if puid else ("PGID", "PUID")
        raise SetupError(
            f"{given} is set and {missing} is not. Set both to run as that "
            f"user and group, or neither to run as root.")
    return _read_id(env, "PUID"), _read_id(env, "PGID")


def read_umask(env: Mapping[str, str]) -> int | None:
    """UMASK as a number, read as octal, or None when it is not set."""
    value = env.get("UMASK", "").strip()
    if not value:
        return None
    if not _UMASK.fullmatch(value):
        raise SetupError(
            f"UMASK is {env['UMASK']!r}. It has to be octal digits from 000 "
            f"to 777, such as 000 or 022.")
    return int(value, 8)


def _named(directory: str, wanted) -> list[str]:
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    return [os.path.join(directory, n) for n in names if wanted(n)]


def owned_paths(database_path: str, recycle_dir: str,
                temp_dir: str) -> list[str]:
    """Everything the handover gives to PUID:PGID, in the order given."""
    from app.core.recycle import SIDECAR_SUFFIX

    config_dir = os.path.dirname(os.path.abspath(database_path))
    base = os.path.basename(database_path)
    paths = [config_dir]
    paths += _named(config_dir, lambda n: n == base
                    or n.startswith(base + "-") or n.startswith(base + "."))
    if recycle_dir and os.path.isdir(recycle_dir):
        paths.append(recycle_dir)
        paths += _named(recycle_dir,
                        lambda n: n.endswith((SIDECAR_SUFFIX, ".part")))
    if temp_dir and os.path.isdir(temp_dir):
        paths.append(temp_dir)
        paths += _named(temp_dir, lambda n: n.endswith(_TEMP_SUFFIXES))
    return paths


def hand_over(paths: Iterable[str], uid: int, gid: int) -> int:
    """
    Give each path to uid:gid, without following symlinks. A failure is
    reported and skipped rather than stopping the container: the app then
    says what it cannot do (an NFS share squashing root refuses this, and
    may still let the user write).
    """
    given = 0
    for path in paths:
        try:
            os.chown(path, uid, gid, follow_symlinks=False)
            given += 1
        except FileNotFoundError:
            pass
        except OSError as exc:
            _say(f"could not give {path} to {uid}:{gid} ({exc})")
    return given


def drop_to(uid: int, gid: int) -> None:
    """
    Become uid:gid for good. The order matters: the group calls need root,
    so they come before setuid, and setgroups first replaces root's
    supplementary groups, which a drop without it keeps (measured: a
    process in groups 0, 6 and 10 was still in all three as 99:100).
    """
    os.setgroups([gid])
    os.setgid(gid)
    os.setuid(uid)


def _listed(items: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _say(message: str) -> None:
    print(f"Remuxarr entrypoint: {message}", file=sys.stderr, flush=True)


def main(argv: list[str] | None = None,
         env: Mapping[str, str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    if not argv:
        _say("no command to run; the image's CMD starts uvicorn")
        sys.exit(2)
    try:
        ids = read_ids(env)
        umask = read_umask(env)
    except SetupError as exc:
        _say(f"not starting. {exc}")
        sys.exit(1)

    if umask is not None:
        os.umask(umask)
    if ids is not None:
        uid, gid = ids
        if os.geteuid() == 0:
            from app.config import settings
            # The places named in the log line: only those that are
            # folders. It used to name all three whatever was there, so a
            # recycle bin not mounted, or a TEMP_DIR that could not be
            # created, read as given away (measured), and the app's own
            # warning about TEMP_DIR then said the opposite. Looked at here,
            # as root: after the drop a folder under one only root can
            # enter looks absent, given away or not (measured as 99:100
            # under a root-owned 700 folder).
            config_dir = os.path.dirname(os.path.abspath(settings.DATABASE_PATH))
            places = [p for p in (config_dir, settings.RECYCLE_DIR,
                                  settings.TEMP_DIR) if os.path.isdir(p)]
            given = hand_over(owned_paths(settings.DATABASE_PATH,
                                          settings.RECYCLE_DIR,
                                          settings.TEMP_DIR), uid, gid)
            drop_to(uid, gid)
            where = f" in {_listed(places)}" if places else ""
            _say(f"running as {uid}:{gid}; gave {given} path(s){where} to "
                 f"{uid}:{gid}")
        elif (os.getuid(), os.getgid()) != (uid, gid):
            _say(f"PUID and PGID ignored: the container was started as "
                 f"{os.getuid()}:{os.getgid()} (docker run --user), and only "
                 f"root can change user. Remove --user to use them.")
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main()
