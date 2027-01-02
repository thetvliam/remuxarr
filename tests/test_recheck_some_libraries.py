"""
A re-check of some libraries: only files on record are decided again.

A scan of everything walks the libraries in the order they are listed, and has
each file on record under the first path that leads to it. A re-check of one
library cannot tell what the others lead to, so it goes through the records
and not through the folders. When it walked the one library, a file that
another library reaches through a symlink was new to it: it was recorded again
and queued for a second job, by other settings. And where it was the symlink
that was followed, files went by the settings of a library they are not in, and
lost the Japanese audio that their own library's profile keeps. Both were run
on the real server with films before this was written.

These use the real scan_library and _process_file with real files and symlinks.
Only ffprobe is replaced: every file has an English and a Japanese track.

Which request makes a re-check a limited one is in test_scan_routes.py.

Verified by mutation, 18 applied, 18 killed. Two were covered before and say so.
The others passed the suite as it stood: nothing in it goes this way.

  • new files taken in; or counted, when they  → a new file is left to the next
    are not decided (two)                        scan
  • the limit applied to every re-check, or    → a re-check of everything takes
    to every scan (two, both covered)            new files in
  • every file on record, whatever was asked   → only the library asked for
  • a file in two of them decided twice        → decided once
  • a file that is gone                        → cleaned up, and no error
  • records under a second name decided where  → a record from before is left,
    the library it leads to is listed first;     and a file directly in the
    or only if that one is asked for too;        library as well
    with no symlink followed, or not the
    library's own; with a second mount taken
    for another folder; or those directly in
    the library, or in a folder of it (seven)
  • the same where it is listed after the      → a file on record under the
    other; or the file under its real name       second name is decided by it
    (two)
  • the library itself taken for one that      → most tests here
    comes before it
  • a folder said to be passed over            → nothing is said of the second
                                                 name
"""
import json
import logging
import os

import pytest
from sqlalchemy.orm import sessionmaker

import app.core.scanner as scanner
from app.core.scanner import scan_library
from app.database.models import AppSetting, Base, MediaFile, QueueItem
from tests.conftest import memory_engine

PROBE = {
    "format": {"format_name": "matroska,webm", "duration": "1.0"},
    "streams": [{"index": 0, "codec_type": "video", "codec_name": "h264"}]
    + [{"index": n, "codec_type": "audio", "codec_name": "aac", "channels": 2,
        "tags": {"language": language}, "disposition": {"default": int(n == 1)}}
       for n, language in ((1, "eng"), (2, "jpn"))],
}


class Media:
    """Libraries below one folder, and the files in them, by their names from there."""

    def __init__(self, root, db):
        self.root, self.db = root, db
        self.set(dry_run_mode=False, prefer_mp4_container=False,
                 keep_audio_languages=["eng", "jpn"])

    def set(self, **settings):
        for key, value in settings.items():
            self.db.merge(AppSetting(key=key, value=json.dumps(value)))
        self.db.commit()

    def add(self, *names):
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("not really a video")

    def link(self, name, to):
        (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(self.root / to, self.root / name)

    def libraries(self, *names, anime=()):
        """Media Library Paths, with the profile Anime on those of `anime`."""
        self.set(scan_paths=self.paths(names), profiles=[
            {"id": "p1", "name": "Anime", "paths": self.paths(anime),
             "settings": {"keep_audio_languages": ["eng", "jpn"]}}] if anime else [])
        self.listed = names

    def paths(self, names):
        return [str(self.root / name) for name in names]

    def scan(self, *names, **kwargs):
        return scan_library(self.db, self.paths(names or self.listed), **kwargs)

    def recheck(self, *names, **kwargs):
        return self.scan(*names, recheck=True, recorded_only=True, **kwargs)

    def _name(self, media):
        return os.path.relpath(media.path, self.root)

    def on_record(self):
        return sorted(map(self._name, self.db.query(MediaFile)))

    def waiting(self):
        """Each file with a job, and the settings it was planned with."""
        return {self._name(item.media_file): item.profile_name
                for item in self.db.query(QueueItem).filter(QueueItem.status == "pending")}


@pytest.fixture
def media(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "probe_file", lambda *_a, **_kw: PROBE)
    engine = memory_engine()
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, autoflush=False)() as db:
        yield Media(tmp_path, db)


def _english_only(media):
    """A settings change that leaves work to do in every file it reaches."""
    media.set(keep_audio_languages=["eng"])


def test_a_new_file_is_left_to_the_next_scan(media):
    media.add("tv/Show/a.mkv")
    media.libraries("tv")
    media.scan()
    media.add("tv/Show/new.mkv", "tv/Another/new.mkv")
    _english_only(media)
    progress = []

    stats = media.recheck("tv", progress_callback=lambda *now: progress.append(now))

    assert (stats.total, stats.new, stats.queued) == (1, 0, 1)
    assert progress == [(1, 1)]
    assert media.on_record() == ["tv/Show/a.mkv"]
    assert media.scan().new == 2


def test_a_recheck_of_everything_takes_new_files_in(media):
    """As it did. The page asks for one without naming any path."""
    media.add("tv/Show/a.mkv")
    media.libraries("tv")
    media.scan()
    media.add("tv/Show/new.mkv")

    assert media.scan(recheck=True).new == 1


@pytest.mark.parametrize("asked", ["tv", "tv/"])
def test_only_the_library_asked_for(media, asked):
    """And not one whose name begins the same."""
    media.add("tv/a.mkv", "tv2/b.mkv", "films/c.mkv")
    media.libraries("tv", "tv2", "films")
    media.scan()
    _english_only(media)

    assert media.recheck(asked).total == 1
    assert media.waiting().keys() == {"tv/a.mkv"}


def test_a_library_inside_the_one_asked_for_goes_by_its_own_settings(media):
    media.add("tv/a.mkv", "tv/anime/Show/b.mkv", "tv/kids/c.mkv")
    media.libraries("tv", "tv/anime", "tv/kids", anime=["tv/anime"])
    media.scan()
    _english_only(media)

    assert media.recheck("tv").total == 3
    assert media.waiting() == {"tv/a.mkv": "Default", "tv/kids/c.mkv": "Default"}


def test_a_file_in_two_of_the_libraries_asked_for_is_decided_once(media):
    media.add("tv/a.mkv", "tv/anime/b.mkv")
    media.libraries("tv", "tv/anime")
    media.scan()

    assert media.recheck("tv", "tv/anime").total == 2


def test_a_file_that_is_gone_is_cleaned_up_and_no_error(media):
    media.add("tv/gone.mkv", "tv/here.mkv")
    media.libraries("tv")
    media.scan()
    (media.root / "tv/gone.mkv").unlink()

    stats = media.recheck("tv")

    assert (stats.total, stats.errors, stats.removed) == (1, 0, 1)
    assert media.on_record() == ["tv/here.mkv"]


# ── A library that another one leads to ───────────────────────────────────────

@pytest.fixture(params=["a symlink", "a symlink to a folder in it", "a symlink to a symlink",
                        "a second mount"])
def linked(request, media, monkeypatch):
    """The library anime, and a second name for it in the library tv. Gives the
    name that anime/Show has there."""
    media.add("tv/a.mkv", "disk/Show/b.mkv" if request.param == "a symlink to a symlink"
              else "anime/Show/b.mkv")
    if request.param == "a symlink to a folder in it":
        media.link("tv/Show", to="anime/Show")
        return "tv/Show"
    if request.param == "a symlink to a symlink":
        media.link("anime", to="disk")
    if request.param == "a second mount":
        # A real folder with the same file in it, which the disk says is the same one.
        media.add("tv/anime/Show/b.mkv")
        stat, twice = os.stat, str(media.root / "tv/anime")
        monkeypatch.setattr(os, "stat", lambda path, *a, **kw: stat(
            media.root / "anime" if str(path) == twice else path, *a, **kw))
    else:
        media.link("tv/anime", to="anime")
    return "tv/anime/Show"


def test_a_file_on_record_under_the_second_name_is_not_recorded_again(media, linked):
    """
    The library with the second name is listed first, so that is where a scan
    has the files. A re-check of the other one recorded them a second time, and
    queued each for a second job by other settings.
    """
    media.libraries("tv", "anime", anime=["anime"])
    media.scan()
    _english_only(media)

    assert media.recheck("anime").total == 0
    assert media.on_record() == sorted(["tv/a.mkv", f"{linked}/b.mkv"])
    assert media.waiting() == {}


def test_a_file_on_record_under_the_second_name_is_decided_by_it(media, linked):
    """Though the library it leads to is another, listed later."""
    media.libraries("tv", "anime", anime=["anime"])
    media.scan()
    _english_only(media)

    assert media.recheck("tv").total == 2
    assert media.waiting() == {"tv/a.mkv": "Default", f"{linked}/b.mkv": "Default"}


def test_nothing_is_said_of_the_second_name(media, linked, caplog):
    """What a scan says of it (test_scan_passes_over.py) comes from walking to
    the folder by both."""
    media.libraries("tv", "anime", anime=["anime"])
    media.scan()
    caplog.set_level(logging.INFO, logger=scanner.__name__)
    caplog.clear()

    media.recheck("tv", "anime")

    assert [r.getMessage().split()[0] for r in caplog.records
            if r.name == scanner.__name__] == ["Starting", "Scan"]


def test_a_record_from_before_under_the_second_name_is_left(media, linked):
    """
    The library that it leads to is listed first now. A scan has the files on
    record there and passes over the second name. Decided again under that one,
    they went by the main settings and lost their Japanese audio.
    """
    media.libraries("tv")
    media.scan()
    media.libraries("anime", "tv", anime=["anime"])
    media.scan()
    _english_only(media)

    assert media.recheck("tv").total == 1
    assert media.waiting() == {"tv/a.mkv": "Default"}


def test_a_file_directly_in_the_library_is_left_as_well(media):
    """Its folder is the library itself, and not one in it."""
    media.add("anime/b.mkv", "tv/a.mkv")
    media.link("tv/anime", to="anime")
    media.libraries("tv")
    media.scan()
    media.libraries("anime", "tv")

    assert media.recheck("tv").total == 1


def test_a_folder_that_is_no_library_any_more(media):
    """Its files are still on record."""
    media.add("tv/a.mkv", "old/b.mkv")
    media.libraries("tv", "old")
    media.scan()
    media.libraries("tv")

    assert media.recheck("old").total == 1
