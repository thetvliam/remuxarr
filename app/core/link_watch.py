"""
Releasing held files as soon as the download they are linked to is deleted.

A file held for its hard links (app/core/hard_links.py) is released by the
next scan. This module asks the kernel to say when there is something to look
at instead, so nothing is read on a timer. While at least one file is held it
watches two things, each in a task of its own:

  * The held files. On an ordinary disk, deleting the download is reported on
    the library file as well, since both names are one inode. No setup needed.
  * The folders in Downloads Folders, for a deletion in them. An Unraid user
    share, and any other FUSE share that gives each path an inode of its own,
    reports nothing on the library file: measured on a real one. The folder
    the download was in does report it, also when another container did it.

What neither sees is a deletion made behind a share, on the pool or disk it is
put together from, or on another machine. A scan still finds those.

A report is only a reason to look. hard_links.refresh_holds decides, from the
link counts, as it does after a scan.
"""
import asyncio
import logging
import os
import time
from collections.abc import Callable
from contextlib import aclosing

from watchfiles import Change, awatch

from app.core.hard_links import refresh_holds
from app.database.models import MediaFile, QueueItem
from app.database.session import SessionLocal, get_app_settings

logger = logging.getLogger(__name__)

# It logs "1 change detected" for every batch, which is every second or two
# while something downloads.
logging.getLogger("watchfiles.main").setLevel(logging.WARNING)

# Seconds between looks at what should be watched. A query, never the disk.
LOOK_SECONDS = 5

# Seconds from a deletion to reading the links. A FUSE share answers from the
# kernel's cache for a second by default, and a count read just before the
# deletion is in it. Read at once it was still 2, and with no further report
# to come the file stayed held.
SETTLE_SECONDS = 3

# Seconds before trying again to watch something that could not be watched.
RETRY_SECONDS = 600

# What to watch, as (queue item id or 0, path). The id makes a file that was
# replaced and queued again a different thing to watch: the old one's watch
# is on an inode that is gone.
Wanted = tuple[tuple[int, str], ...]


def _held_files() -> Wanted:
    with SessionLocal() as db:
        if not get_app_settings(db).get("hold_hard_linked_files"):
            return ()
        return tuple(
            (item_id, path) for item_id, path in
            db.query(QueueItem.id, MediaFile.path)
              .join(MediaFile, MediaFile.id == QueueItem.file_id)
              .filter(QueueItem.status == "pending",
                      QueueItem.held_for_links.is_(True))
              .order_by(QueueItem.id)
        )


def _downloads_folders() -> Wanted:
    """None while nothing is held: there is nothing a deletion could release,
    and a watch costs a little for every write to a running download."""
    if not _held_files():
        return ()
    with SessionLocal() as db:
        folders = get_app_settings(db).get("downloads_folders") or []
    return tuple((0, folder) for folder in folders if folder)


def _present(wanted: Wanted) -> list[str]:
    """
    The paths that exist. One that does not would fail the watch on the rest.

    A folder added later is not noticed until something else changes what is
    watched. In a container that is the rule anyway: a new mapping needs the
    container made again.
    """
    present = []
    for item_id, path in wanted:
        if os.path.exists(path):
            present.append(path)
        elif not item_id:
            logger.warning(
                "Downloads folder %s does not exist inside the container, so "
                "a download deleted there is only noticed by a scan", path)
    return present


def _recheck() -> bool:
    with SessionLocal() as db:
        return refresh_holds(db, get_app_settings(db), held_only=True)


async def _release(ws_manager) -> None:
    if await asyncio.to_thread(_recheck):
        await ws_manager.broadcast_json({"event": "queue_changed"})


async def _follow(paths: list[str], wanted: Callable[[], Wanted], now: Wanted,
                  any_change: bool, ws_manager) -> None:
    """
    Watch paths until something else is wanted, or one of them is gone.

    The reports are read in a task of their own, so that stopping can tell the
    watch to end. watchfiles waits for them in a thread, and ends that when the
    cancellation reaches it. anyio 4.17 holds one back until the thread is
    done, so the app's shutdown waited for the next look. The event is set
    before the cancellation, and the thread asks for it every 50 ms.
    """
    stop = asyncio.Event()
    reading = asyncio.create_task(
        _read_reports(paths, wanted, now, any_change, ws_manager, stop))
    try:
        await asyncio.wait({reading})
    finally:
        stop.set()
        reading.cancel()
        await asyncio.gather(reading, return_exceptions=True)
    # What went wrong with the watch, for _watch to say.
    reading.result()


async def _read_reports(paths: list[str], wanted: Callable[[], Wanted], now: Wanted,
                        any_change: bool, ws_manager, stop: asyncio.Event) -> None:
    checked = False
    looked = time.monotonic()
    async with aclosing(awatch(
        *paths,
        watch_filter=None,
        rust_timeout=int(LOOK_SECONDS * 1000),
        yield_on_timeout=True,
        stop_event=stop,
        # Off, though it would also let an unreadable folder be passed over:
        # it hides running out of watches as well. With 100 allowed and 300
        # folders, 203 deletions were missed and nothing said so.
        ignore_permission_denied=False,
    )) as reports:
        async for changes in reports:
            deleted = {path for change, path in changes if change == Change.deleted}
            if deleted or (any_change and changes):
                await asyncio.sleep(SETTLE_SECONDS)
                await _release(ws_manager)
                checked = True
                # A watched path that is gone takes its watch with it. For a
                # file any report can mean that, as one replaced by a rename
                # is not reported as deleted.
                if any_change or deleted.intersection(paths):
                    return
            elif not checked:
                # A link that went between the file being held and the watch
                # being in place was reported to nobody.
                await _release(ws_manager)
                checked = True
            if time.monotonic() - looked >= LOOK_SECONDS:
                looked = time.monotonic()
                if await asyncio.to_thread(wanted) != now:
                    return


async def _wait_for_a_change(wanted: Callable[[], Wanted], now: Wanted,
                             at_most: float | None = None) -> None:
    started = time.monotonic()
    while at_most is None or time.monotonic() - started < at_most:
        await asyncio.sleep(LOOK_SECONDS)
        try:
            if await asyncio.to_thread(wanted) != now:
                return
        except Exception:
            logger.debug("Could not read what to watch", exc_info=True)


async def _watch(what: str, wanted: Callable[[], Wanted], any_change: bool,
                 ws_manager) -> None:
    while True:
        now: Wanted = ()
        try:
            now = await asyncio.to_thread(wanted)
            paths = await asyncio.to_thread(_present, now)
            if paths:
                logger.debug("Watching %s: %s", what, ", ".join(paths))
                await _follow(paths, wanted, now, any_change, ws_manager)
            else:
                await _wait_for_a_change(wanted, now)
        except Exception as exc:
            # Running out of inotify watches and a folder that cannot be read
            # both end up here, and the error names the folder.
            logger.warning(
                "Could not watch %s, so files held for their hard links are "
                "released by a scan instead. Trying again in %d minutes: %s",
                what, RETRY_SECONDS // 60, exc)
            await _wait_for_a_change(wanted, now, RETRY_SECONDS)


async def watch_held_files(ws_manager) -> None:
    """Perpetual task. Any report will do: a link going is a change to the
    file's metadata, which is not told apart from any other change."""
    await _watch("the held files", _held_files, True, ws_manager)


async def watch_downloads_folders(ws_manager) -> None:
    """Perpetual task. Only deletions count, as a download being written is
    reported all the time."""
    await _watch("the downloads folders", _downloads_folders, False, ws_manager)
