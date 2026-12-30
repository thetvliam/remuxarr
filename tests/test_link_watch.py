"""
Releasing a held file when its download is deleted, without a scan
(app/core/link_watch.py).

Real files, real links and the kernel's own reports, with the module's waits
shortened. The two watches are run one at a time, so that each test says which
of them did it: on the ordinary disk these tests run on either would.

What cannot be shown here is the share the downloads folder exists for, as
mounting one takes privileges CI does not have. On a FUSE share that gives
every path its own inode, the library file reports nothing when its other name
is deleted; that was measured on a stand-in and on a real Unraid share. Two
things stand in for it. The tests of the downloads folder never watch the
library file. And its cached link count, which goes on saying 2 for a while, is
faked in test_the_links_are_read_once_a_share_has_stopped_answering_from_cache.

That a deletion is reported on the file's other name, that a folder made later
is watched, and that ignore_permission_denied hides running out of watches are
the kernel's and watchfiles' doing. The first two are run for real here, so a
new watchfiles that stops doing them fails; the last was measured.

Verified by mutation, 24 applied, 24 killed. All ran against the whole suite
before these tests existed and survived it, and each is now killed by a test
written for it, all of them here but one:

  * What is watched: either of the two watches not started; both running with
    the setting off; every waiting job's file taken for a held one; the
    downloads folder watched with nothing held; a missing folder handed to
    the watch, or not reported; a file queued again taken for the same one.
  * Releasing: the links read at once; not read when the watch starts; not
    read after a deletion; a deletion ignored; every write to a download taken
    for one; every waiting file read, and not only the held; the page not
    told; nothing reported as changed when something was.
  * Keeping on: running out of watches hidden; a failed watch not tried again,
    or ending the task; a changed folder list ignored; a folder that was
    deleted, and a library file that was replaced, not watched anew.
  * watchfiles' own line for every batch left in the log, and the folder's
    path lowercased by the settings page (SettingInput.test.jsx).

Stopping has 5 more, all killed, with anyio 4.16 installed and with 4.17. With
4.16 the tests that were here before missed the first four, and with 4.17 the
third and fourth: the watch not given the event that ends it; the event not
set; the reading of the reports not cancelled, or not waited for; what went
wrong with the watch not passed on.
"""
import asyncio
import json
import logging
import os
import shutil
import threading
import time
from types import SimpleNamespace

import anyio.to_thread
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.core.hard_links as hard_links
import app.core.link_watch as link_watch
from app.database.models import AppSetting, Base, MediaFile, QueueItem
from tests.engine_disposal import dispose_after_test

try:
    from starlette.testclient import TestClient
except (ImportError, RuntimeError):  # pragma: no cover - missing httpx
    TestClient = None


@pytest.fixture
def lib(tmp_path, monkeypatch):
    engine = dispose_after_test(create_engine(
        f"sqlite:///{tmp_path / 'remuxarr.db'}",
        connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(link_watch, "SessionLocal", factory)
    monkeypatch.setattr(link_watch, "LOOK_SECONDS", 0.2)
    monkeypatch.setattr(link_watch, "SETTLE_SECONDS", 0.1)

    movies, downloads = tmp_path / "movies", tmp_path / "Downloads"
    movies.mkdir()
    downloads.mkdir()

    def settings(**values):
        with factory() as db:
            for key, value in values.items():
                db.merge(AppSetting(key=key, value=json.dumps(value)))
            db.commit()

    def film(name, held=True, folder=downloads):
        """A library film and its download, in a folder of the download's own.
        held=False leaves it waiting its turn with no link."""
        path = movies / f"{name}.mkv"
        path.write_bytes(b"\0" * 64)
        if held:
            (folder / name).mkdir()
            os.link(path, folder / name / f"{name}.mkv")
        with factory() as db:
            media = MediaFile(path=str(path), filename=path.name,
                              directory=str(movies), size=64, mtime=1.0,
                              status="queued")
            db.add(media)
            db.flush()
            db.add(QueueItem(file_id=media.id, status="pending", held_for_links=held))
            db.commit()
        return path

    def held():
        with factory() as db:
            return {i.media_file.filename.removesuffix(".mkv")
                    for i in db.query(QueueItem).filter(QueueItem.held_for_links.is_(True))}

    events = []

    async def broadcast_json(message):
        events.append(message)

    ws = SimpleNamespace(broadcast_json=broadcast_json)

    def watching(task, scenario):
        """Run scenario(until) beside one of the two tasks, then cancel it.
        Nothing of it may be running after that."""
        async def until(condition, seconds=8.0):
            deadline = time.monotonic() + seconds
            while not condition():
                assert time.monotonic() < deadline, "it never happened"
                await asyncio.sleep(0.02)

        async def main():
            running = asyncio.create_task(task(ws))
            try:
                await scenario(until)
                assert not running.done(), "the watch stopped"
            finally:
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
            assert asyncio.all_tasks() == {asyncio.current_task()}, "a task was left behind"

        asyncio.run(main())

    settings(hold_hard_linked_files=True, downloads_folders=[str(downloads)])
    return SimpleNamespace(
        Session=factory, settings=settings, film=film, held=held,
        events=events, watching=watching, movies=movies, downloads=downloads,
        download=lambda name: downloads / name / f"{name}.mkv")


@pytest.fixture
def watched(monkeypatch):
    """The paths of every watch set up, in order, and the arguments of each.
    A watch is in place a moment after it is listed."""
    calls = []
    real = link_watch.awatch

    def recorder(*paths, **kwargs):
        calls.append((paths, kwargs))
        return real(*paths, **kwargs)

    monkeypatch.setattr(link_watch, "awatch", recorder)
    return calls


async def _in_place(until, watched, count=1):
    await until(lambda: len(watched) >= count)
    await asyncio.sleep(0.3)


# ── A deletion ───────────────────────────────────────────────────────────────

def test_deleting_a_download_releases_its_file_and_no_other(lib, watched):
    lib.film("One")
    lib.film("Two")

    async def scenario(until):
        await _in_place(until, watched)
        assert lib.held() == {"One", "Two"}
        lib.download("One").unlink()
        await until(lambda: lib.held() == {"Two"})
        await until(lambda: lib.events == [{"event": "queue_changed"}])

    lib.watching(link_watch.watch_downloads_folders, scenario)

    assert watched[0][0] == (str(lib.downloads),)


def test_on_an_ordinary_disk_no_folder_has_to_be_named(lib, watched):
    """Both names are one inode there, so the library file reports it."""
    lib.settings(downloads_folders=[])
    film = lib.film("One")

    async def scenario(until):
        await _in_place(until, watched)
        lib.download("One").unlink()
        await until(lambda: lib.held() == set())

    lib.watching(link_watch.watch_held_files, scenario)

    assert watched[0][0] == (str(film),)


def test_a_download_folder_deleted_whole_releases_its_file(lib, watched):
    lib.film("One")

    async def scenario(until):
        await _in_place(until, watched)
        shutil.rmtree(lib.downloads / "One")
        await until(lambda: lib.held() == set())

    lib.watching(link_watch.watch_downloads_folders, scenario)


def test_a_download_in_a_folder_made_later_is_watched_too(lib, watched):
    """Every new download is one: the watch is already in place when its
    folder appears."""
    lib.film("One")

    async def scenario(until):
        await _in_place(until, watched)
        lib.film("Later")
        await asyncio.sleep(0.5)
        lib.download("Later").unlink()
        await until(lambda: lib.held() == {"One"})

    lib.watching(link_watch.watch_downloads_folders, scenario)

    assert len(watched) == 1, "the folders were all walked again for a new film"


def test_the_links_are_read_once_a_share_has_stopped_answering_from_cache(
        lib, watched, monkeypatch):
    """
    A share's kernel cache goes on saying 2 for a second after the deletion,
    and nothing else will be reported. Read at once, the file stayed held.
    """
    monkeypatch.setattr(link_watch, "SETTLE_SECONDS", 0.6)
    lib.film("One")
    real, gone_at = hard_links.link_count, []

    def cached(path):
        fresh = gone_at and time.monotonic() - gone_at[0] > 0.4
        return real(path) if fresh else 2

    monkeypatch.setattr(hard_links, "link_count", cached)

    async def scenario(until):
        await _in_place(until, watched)
        gone_at.append(time.monotonic())
        lib.download("One").unlink()
        await until(lambda: lib.held() == set(), seconds=3)

    lib.watching(link_watch.watch_downloads_folders, scenario)


def test_a_link_gone_before_the_watch_was_in_place_is_noticed(lib):
    """It was reported to nobody, and nothing will report it again."""
    lib.film("One")
    lib.download("One").unlink()

    async def scenario(until):
        await until(lambda: lib.held() == set())

    lib.watching(link_watch.watch_downloads_folders, scenario)


def test_a_library_file_replaced_by_another_linked_one_is_watched_again(lib, watched):
    """An upgrade renamed over the film. The first watch is on an inode that
    is gone, and would never hear of the new download being deleted."""
    lib.settings(downloads_folders=[])
    film = lib.film("One")

    async def scenario(until):
        await _in_place(until, watched)
        better = lib.downloads / "better.mkv"
        better.write_bytes(b"\1" * 64)
        os.link(better, lib.movies / "incoming")
        os.replace(lib.movies / "incoming", film)
        await _in_place(until, watched, count=2)
        assert lib.held() == {"One"}
        better.unlink()
        await until(lambda: lib.held() == set())

    lib.watching(link_watch.watch_held_files, scenario)


# ── What is watched ──────────────────────────────────────────────────────────

def test_nothing_is_watched_with_nothing_held(lib):
    """A job waiting its turn is not held."""
    lib.film("Waiting", held=False)

    assert link_watch._held_files() == ()
    assert link_watch._downloads_folders() == ()


def test_nothing_is_watched_with_the_setting_off(lib):
    lib.film("One")
    assert [path for _, path in link_watch._downloads_folders()] == [str(lib.downloads)]

    lib.settings(hold_hard_linked_files=False)

    assert link_watch._held_files() == ()
    assert link_watch._downloads_folders() == ()


def test_a_file_queued_again_is_a_different_thing_to_watch(lib):
    """Gone and back at the same path between two looks, with another file
    in it: the path alone would say nothing had changed."""
    lib.film("One")
    before = link_watch._held_files()
    with lib.Session() as db:
        old = db.query(QueueItem).one()
        db.add(QueueItem(file_id=old.file_id, status="pending", held_for_links=True))
        old.status = "cancelled"
        db.commit()

    after = link_watch._held_files()

    assert [path for _, path in after] == [path for _, path in before]
    assert after != before


def test_a_missing_folder_is_reported_and_does_not_stop_the_others(lib, watched, caplog):
    missing = str(lib.downloads.parent / "not mapped")
    lib.settings(downloads_folders=[missing, str(lib.downloads)])
    lib.film("One")

    async def scenario(until):
        await _in_place(until, watched)
        lib.download("One").unlink()
        await until(lambda: lib.held() == set())

    with caplog.at_level(logging.WARNING, logger="app.core.link_watch"):
        lib.watching(link_watch.watch_downloads_folders, scenario)

    assert watched[0][0] == (str(lib.downloads),)
    assert [r.args for r in caplog.records] == [(missing,)]


def test_a_changed_folder_list_is_taken_up_while_a_download_is_written(
        lib, watched, tmp_path):
    """A running download reports without a pause, so the quiet moments are
    not enough to look in."""
    other = tmp_path / "other"
    other.mkdir()
    lib.film("One", folder=other)
    stop = threading.Event()

    def download():
        with open(lib.downloads / "big.part", "wb", buffering=0) as part:
            while not stop.is_set():
                part.write(b"x")
                time.sleep(0.005)

    writer = threading.Thread(target=download)
    writer.start()

    async def scenario(until):
        await _in_place(until, watched)
        lib.settings(downloads_folders=[str(lib.downloads), str(other)])
        await _in_place(until, watched, count=2)
        (other / "One" / "One.mkv").unlink()
        await until(lambda: lib.held() == set())

    try:
        lib.watching(link_watch.watch_downloads_folders, scenario)
    finally:
        stop.set()
        writer.join()


def test_a_download_being_written_is_no_reason_to_read_the_links(lib, watched, monkeypatch):
    """That would be a timer after all, for as long as it downloads."""
    lib.film("One")
    looks = []
    real = link_watch._recheck
    monkeypatch.setattr(link_watch, "_recheck", lambda: looks.append(1) or real())

    async def scenario(until):
        await _in_place(until, watched)
        await until(lambda: len(looks) == 1)        # the one when it starts
        for n in range(8):
            (lib.downloads / "big.part").write_bytes(b"x" * n)
            await asyncio.sleep(0.15)
        assert len(looks) == 1

    lib.watching(link_watch.watch_downloads_folders, scenario)

    assert lib.events == [], "the page was told of a change there was none of"


def test_a_folder_deleted_itself_is_reported_as_missing(lib, watched, caplog):
    """Its watch went with it, and would stay silent if it came back."""
    folder = lib.downloads / "TV"
    folder.mkdir()
    lib.settings(downloads_folders=[str(folder)])
    lib.film("One")

    async def scenario(until):
        await _in_place(until, watched)
        folder.rmdir()
        await until(lambda: any(str(folder) in r.getMessage() for r in caplog.records))

    with caplog.at_level(logging.WARNING, logger="app.core.link_watch"):
        lib.watching(link_watch.watch_downloads_folders, scenario)


# ── When it cannot be watched ────────────────────────────────────────────────

@pytest.mark.parametrize("error", [
    OSError('OS file watch limit reached. about ["/downloads/a"]'),
    PermissionError('Permission denied about ["/downloads/private"]'),
], ids=["out of watches", "an unreadable folder"])
def test_a_watch_that_fails_is_reported_and_tried_again(lib, monkeypatch, caplog, error):
    """Nothing in the settings has changed the second time: the limit was
    raised on the host, or the folder's mode put right."""
    monkeypatch.setattr(link_watch, "RETRY_SECONDS", 0.5)
    lib.film("One")
    real, attempts = link_watch.awatch, []

    def fails_once(*paths, **kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise error
        return real(*paths, **kwargs)

    monkeypatch.setattr(link_watch, "awatch", fails_once)

    async def scenario(until):
        await until(lambda: len(attempts) == 2)
        await asyncio.sleep(0.3)
        lib.download("One").unlink()
        await until(lambda: lib.held() == set())

    with caplog.at_level(logging.WARNING, logger="app.core.link_watch"):
        lib.watching(link_watch.watch_downloads_folders, scenario)

    warning, = [r.getMessage() for r in caplog.records]
    assert str(error) in warning and "released by a scan" in warning
    # Or running out of watches would raise nothing at all.
    assert attempts[0]["ignore_permission_denied"] is False


# ── The links that are read, and the log ─────────────────────────────────────

def test_only_held_files_are_read_after_a_deletion(lib, monkeypatch):
    """Thousands can be waiting their turn after a first scan."""
    lib.film("Held")
    lib.film("Waiting", held=False)
    read = []
    monkeypatch.setattr(hard_links, "link_count",
                        lambda path: read.append(os.path.basename(path)) or 2)

    with lib.Session() as db:
        cfg = {"hold_hard_linked_files": True}
        assert hard_links.refresh_holds(db, cfg, held_only=True) is False
        assert read == ["Held.mkv"]
        assert hard_links.refresh_holds(db, cfg) is True
        assert sorted(read[1:]) == ["Held.mkv", "Waiting.mkv"]


def test_the_watching_itself_stays_out_of_the_log(lib, watched, caplog):
    """watchfiles logs every batch at info, which while something downloads
    would be a line every second or two in the log viewer."""
    lib.film("One")

    async def scenario(until):
        await _in_place(until, watched)
        (lib.downloads / "big.part").write_bytes(b"x")
        await asyncio.sleep(0.5)

    with caplog.at_level(logging.INFO):
        lib.watching(link_watch.watch_downloads_folders, scenario)

    assert [r.getMessage() for r in caplog.records if r.name.startswith("watchfiles")] == []


# ── Starting and stopping ────────────────────────────────────────────────────

def test_stopping_does_not_wait_for_the_next_look(lib, watched, monkeypatch):
    """The watch is in a thread, which the app's shutdown waits for. docker
    stop gives the whole of it ten seconds."""
    monkeypatch.setattr(link_watch, "LOOK_SECONDS", 30)
    lib.film("One")
    stopping = []

    async def scenario(until):
        await _in_place(until, watched)
        stopping.append(time.monotonic())

    lib.watching(link_watch.watch_downloads_folders, scenario)

    assert time.monotonic() - stopping[0] < 3


@pytest.mark.parametrize("watch", ["watch_held_files", "watch_downloads_folders"])
def test_nor_where_a_cancellation_waits_for_the_thread(lib, watched, monkeypatch, watch):
    """
    As anyio 4.17 has it, whichever is installed. watchfiles tells its thread
    to stop when the cancellation reaches it, and here that is once the thread
    is done.
    """
    monkeypatch.setattr(link_watch, "LOOK_SECONDS", 30)
    real, held_back = anyio.to_thread.run_sync, []

    async def run_sync(*args, **kwargs):
        running = asyncio.ensure_future(real(*args, **kwargs))
        cancelled = None
        while not running.done():
            try:
                await asyncio.wait({running})
            except asyncio.CancelledError as exc:
                cancelled = exc
                held_back.append(running.done())
        if cancelled:
            raise cancelled
        return running.result()

    monkeypatch.setattr(anyio.to_thread, "run_sync", run_sync)
    lib.film("One")
    stopping = []

    async def scenario(until):
        await _in_place(until, watched)
        stopping.append(time.monotonic())

    lib.watching(getattr(link_watch, watch), scenario)

    assert time.monotonic() - stopping[0] < 3
    assert held_back == [False], "no cancellation was held back"


def test_nor_for_the_pause_before_the_links_are_read(lib, watched, monkeypatch):
    monkeypatch.setattr(link_watch, "SETTLE_SECONDS", 30)
    lib.film("One")
    stopping = []

    async def scenario(until):
        await _in_place(until, watched)
        lib.download("One").unlink()
        await asyncio.sleep(1)
        assert lib.held() == {"One"}, "there was no pause"
        stopping.append(time.monotonic())

    lib.watching(link_watch.watch_downloads_folders, scenario)

    assert time.monotonic() - stopping[0] < 3


@pytest.mark.skipif(TestClient is None, reason="starlette TestClient requires httpx")
def test_the_app_runs_both_watches(monkeypatch):
    from app import main
    from app.core import scheduler, worker

    # What the real lifespan leaves behind: see test_health_build_identity.
    monkeypatch.setattr(worker, "_worker_task", worker._worker_task)
    monkeypatch.setattr(worker, "_hold_seen", worker._hold_seen)
    monkeypatch.setattr(scheduler, "_last_checked", scheduler._last_checked)

    with TestClient(main.app):
        running = {task.get_coro().__name__ for task in main._background_tasks}

    assert {"watch_held_files", "watch_downloads_folders"} <= running
