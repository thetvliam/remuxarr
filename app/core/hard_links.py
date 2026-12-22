"""
Holding queued files that have more than one hard link.

A job puts a new file in place of the old one, so a library file that is a
hard link to a download still seeding loses the link: the download keeps the
old copy and the two take their space twice. With Hold Hard-Linked Files on,
such a file waits in the queue until it has one link left.

A held item is an ordinary pending one with QueueItem.held_for_links set,
which the worker's claim passes over. It is not a status of its own, so
everything that asks whether a file is waiting (a revert, Clear Queue, the
scan's check for a job already there) goes on being right about it.

The flag is set in four places: when a scan or a webhook queues the file
(scanner._process_file), when a review answer does
(queue._apply_decision_to_item), at pickup, for a file linked while it waited
(worker._load_job_data), and here for the whole queue. It is cleared only
here. refresh_holds runs at the end of every scan, in the worker's loop when
the setting changes or the app starts, and when a deletion is reported
(app/core/link_watch.py). There is no timer: deleting a download changes
nothing but the link count, which takes a stat of every held file to notice,
and a timer would do that to files whose disks may be asleep.

Each of these places reads the setting at that moment. A scan used the one it
had read at its start, and so undid a change made since.

AC3 Forge has a queue of its own and refuses such a file instead
(forge_refusal). A revert and a Forge undo go ahead.

The count is all that is asked. The other name cannot be found from it, and
need not be inside a library or even visible in the container. Inode numbers
are not compared: Unraid's forum has linked files on a user share showing two
different ones, each with a link count of 2.

A held file that cannot be read stays held unless the disk shows it was
deleted (out_of_reach). Held files can wait for weeks, so a share that is away
for a moment finds a queue of them. They used to be released, and every job
failed at pickup and stayed failed once the share was back.
"""
import logging
import os

from sqlalchemy.orm import Session

from app.database.models import MediaFile, QueueItem

logger = logging.getLogger(__name__)


def link_count(path: str) -> int:
    """How many names the file has, or 1 when it cannot be read: nothing new
    is held for that, and pickup is what says a file is gone. One already held
    is another matter: see out_of_reach."""
    try:
        return os.stat(path).st_nlink
    except OSError:
        return 1


def must_hold(app_cfg: dict, path: str, is_dry_run: bool | None,
              links: int | None = None) -> bool:
    """
    Whether a queued job for this file has to wait. Never a dry run's,
    which only writes a preview.

    links is the file's link_count, for a caller that read it before its
    first write: the count comes from the disk, which can be slow to answer,
    and the write takes SQLite's lock. app_cfg is read after that write even
    so. Under the lock nobody can change the setting before the job is saved,
    and a change saved after it finds the job (refresh_holds). Read before,
    with the count, a setting turned off while the disk answered left its job
    held until the next scan.
    """
    return (bool(app_cfg.get("hold_hard_linked_files"))
            and not is_dry_run
            and (link_count(path) if links is None else links) > 1)


def deleted_by_itself(path: str, scan_paths: list[str] | None) -> bool:
    """
    Whether a file that is missing was deleted, renamed or replaced, rather
    than gone with everything around it. Asked only about a missing file.

    Its folder still being there is what shows it. A folder that is gone too
    is what an unmounted share looks like. So is a file missing from a scan
    path itself, since the mount point stays behind as an empty folder.
    """
    folder = os.path.dirname(path)
    roots = {os.path.normpath(p) for p in (scan_paths or [])}
    return os.path.isdir(folder) and os.path.normpath(folder) not in roots


def out_of_reach(path: str, scan_paths: list[str] | None) -> bool:
    """
    Whether the file cannot be read and nothing shows that it was deleted.

    One that was is let go, so that pickup cancels its job and says why. One
    deleted together with its folder looks like a missing share and stays
    held, until a scan removes its record (scanner.cleanup_deleted_files).
    """
    try:
        os.stat(path)
    except FileNotFoundError:
        return not deleted_by_itself(path, scan_paths)
    except OSError:
        # A share that has stopped answering, for one.
        return True
    return False


def job_is_held(db: Session, file_id: int) -> bool:
    """
    Whether the file has a job waiting for its other hard links to go, which
    can be weeks away. Plex is told about a new file then and not by its job.

    With the status, as QueueItem.held_for_links says: a job cancelled while
    it was held keeps the flag.
    """
    return (db.query(QueueItem.id)
            .filter(QueueItem.file_id == file_id,
                    QueueItem.status == "pending",
                    QueueItem.held_for_links.is_(True))
            .first()) is not None


def forge_refusal(app_cfg: dict, path: str) -> str | None:
    """
    Why AC3 Forge may not add a track to this file now, or None.

    Refused rather than held: the user picks the file and is there to be
    told, where a job found by a scan has nobody to tell. Only an add asks.
    An undo is let through, as a revert is.
    """
    if not must_hold(app_cfg, path, False):
        return None
    return ("This file has another hard link, usually a download that is still "
            "seeding, and Hold Hard-Linked Files is on. The file was not "
            "changed. Add it again once that link is gone.")


def refresh_holds(db: Session, app_cfg: dict, held_only: bool = False) -> bool:
    """
    Hold or release every waiting job, as its file and the setting now are.
    Returns whether anything changed. held_only looks at the held ones alone,
    for a caller that knows a link has gone and not that one was made.

    With the setting off everything is released, in reach or not.

    Every file is read before anything is written. The first write takes
    SQLite's lock, and a disk that has to spin up would keep every other
    write in the app waiting for it.
    """
    waiting = (
        db.query(QueueItem.id, QueueItem.held_for_links,
                 QueueItem.is_dry_run, MediaFile.path)
        .join(MediaFile, MediaFile.id == QueueItem.file_id)
        .filter(QueueItem.status == "pending")
    )
    if held_only:
        waiting = waiting.filter(QueueItem.held_for_links.is_(True))
    changed = []
    for item_id, held, is_dry_run, path in waiting.all():
        hold = must_hold(app_cfg, path, is_dry_run)
        if hold == bool(held):
            continue
        if (not hold and app_cfg.get("hold_hard_linked_files")
                and out_of_reach(path, app_cfg.get("scan_paths"))):
            continue
        changed.append((item_id, hold))
    if not changed:
        return False

    for item_id, hold in changed:
        values: dict = {"held_for_links": hold}
        if hold:
            values["is_new_file"] = False     # see QueueItem.held_for_links
        # Only while it still waits: the worker may have taken it since.
        (db.query(QueueItem)
           .filter(QueueItem.id == item_id, QueueItem.status == "pending")
           .update(values, synchronize_session=False))
    db.commit()
    held_now = sum(1 for _, hold in changed if hold)
    logger.info("Hard-linked files in the queue: %d held, %d released",
                held_now, len(changed) - held_now)
    return True
