"""
What the scan log says of a folder that two names lead to, and the first line
of a scan.

A scan walks each folder once, however many library paths and symlinks lead to
it. It used to log a warning for every name it passed over, and each one twice:
by the count that comes before a scan, and by the scan. A library inside
another one had them on every scan, though nothing is wrong with it, and with
setting profiles that is an ordinary way to set things up. Now it says nothing
of that, one line of information for any other second name, and a warning in the
one case that matters: the files go by other settings for the name they were
walked under. The warning names the library, whose settings its files go by and
whose they do not, and what to do.

What it says to do is to give the first name the profile too. To list the
library first instead was tried on the real server. Films already waiting under
the other name kept its settings, and lost the Japanese audio that the
library's profile keeps.

Verified by mutation, 31 applied, 31 killed. Two were covered before and say so.
The others passed the suite as it stood, in groups that do not hide each other.

The names a walk leaves behind:

  • a library path, or a folder in one, that   → most tests here
    was passed over not noted; or what it was
    walked as given by its real name (four)

What is said, and when:

  • a library inside another, also where its   → nothing is said of a library
    path has a slash at the end (two)            inside another
  • the same folder twice: by the walk and as  → the symlink listed too is said
    a library, or by the count and the scan      once
    (two)
  • only after the files                       → before any file is processed
  • the warning as information, or not at      → a warning when its files go by
    all; the rest as warnings, or not at all     other settings; no warning when
    (four)                                       they go by the same

Whose settings:

  • a warning for a symlink to a library, or   → no warning when the library is
    to a folder in one, or for a second          listed first; for a symlink to a
    mount, also where the library's path has     folder of a library; for a second
    a slash at the end (four)                    mount
  • none for a library path that is a symlink  → a warning for two library paths
    itself, or for a second one to the same      to one folder
    folder (two)
  • a warning where both are the same; the     → each warning, word for word
    two, or the advice, the wrong way round;
    or the same advice for both (four)
  • those of the folder above (covered)        → the first line of a scan

The first line:

  • without the limit of a re-check, or with   → it says when only files on
    it on every scan (two, one covered)          record are checked
  • without a library inside another, or one   → it names each library that a
    that is no library path; with every          scan goes through
    library there is, or one that only
    begins the same; or one of them twice
    (five)
"""
import json
import logging
import os

import pytest
from sqlalchemy.orm import sessionmaker

import app.core.scanner as scanner
from app.core.profiles import profile_name
from app.core.scanner import scan_library
from app.database.models import AppSetting, Base
from app.database.session import get_app_settings
from tests.conftest import memory_engine


class Libraries:
    """Folders and symlinks below one folder, scanned as libraries. What the
    log says has their names from there on."""

    def __init__(self, root, db, caplog):
        self.root, self.db, self.caplog = root, db, caplog

    def folder(self, *names):
        for name in names:
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def link(self, name, to):
        (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(self.root / to, self.root / name)

    def path(self, name):
        return f"{self.root}/{name}"

    def listed(self, *names, **profiles):
        """Media Library Paths, and the folders of each profile."""
        self.names = names
        for key, value in {
                "scan_paths": list(map(self.path, names)),
                "profiles": [{"id": name, "name": name, "settings": {},
                              "paths": list(map(self.path, folders))}
                             for name, folders in profiles.items()]}.items():
            self.db.merge(AppSetting(key=key, value=json.dumps(value)))
        self.db.commit()

    def scan(self, *names, **kwargs):
        """The lines between the first of a scan and its last, with their level."""
        self.caplog.clear()
        scan_library(self.db, list(map(self.path, names or self.names)), **kwargs)
        lines = [(r.levelname, r.getMessage().replace(f"{self.root}/", ""))
                 for r in self.caplog.records if r.name == scanner.__name__]
        self.first = lines[0][1]
        assert lines[-1][1].startswith("Scan done")
        return lines[1:-1]

    def goes_by(self, name):
        return profile_name(get_app_settings(self.db), self.path(f"{name}/a file"))


@pytest.fixture
def libraries(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=scanner.__name__)
    engine = memory_engine()
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, autoflush=False)() as db:
        yield Libraries(tmp_path, db, caplog)


def _skipped(folder, walked_as):
    return ("INFO", f"Skipping {folder}: this scan walks it as {walked_as}")


def _missed(folder, walked_as, now, own, profile):
    return ("WARNING",
            f"Files in {folder} follow {now}, not {own}, because a scan comes to them first as "
            f"{walked_as} and records them there. To change that, make {walked_as} a library "
            f"path too, with {profile} profile.")


# ── A library inside another ──────────────────────────────────────────────────

@pytest.mark.parametrize("names", [("tv", "tv/anime"), ("tv/anime", "tv"), ("tv/", "tv/anime/"),
                                   ("tv/anime/", "tv/"), ("tv", "tv/")], ids=" then ".join)
@pytest.mark.parametrize("profiles", [{}, {"Anime": ["tv/anime"]}], ids=["no profiles", "a profile"])
def test_nothing_is_said_of_a_library_inside_another(libraries, names, profiles):
    libraries.folder("tv/anime/Show")
    libraries.listed(*names, **profiles)
    assert libraries.scan() == []


# ── A library that a symlink in another leads to ──────────────────────────────

@pytest.fixture(params=["a folder", "a symlink itself"])
def linked(request, libraries):
    """The library anime, and a symlink to it in the library tv."""
    if request.param == "a folder":
        libraries.folder("anime/Show")
    else:
        libraries.folder("disk/Show")
        libraries.link("anime", to="disk")
    libraries.link("tv/anime", to="anime")
    return libraries


def test_a_warning_when_its_files_go_by_other_settings(linked):
    linked.listed("tv", "anime", Anime=["anime"])
    assert linked.scan() == [_missed("anime", "tv/anime", "the main settings",
                                     "the profile Anime", "the same")]


def test_a_warning_when_it_is_the_other_library_that_has_a_profile(linked):
    linked.listed("tv", "anime", Shows=["tv"])
    assert linked.scan() == [_missed("anime", "tv/anime", "the profile Shows",
                                     "the main settings", "no")]


def test_a_warning_when_each_has_a_profile(linked):
    linked.listed("tv", "anime", Shows=["tv"], Anime=["anime"])
    assert linked.scan() == [_missed("anime", "tv/anime", "the profile Shows",
                                     "the profile Anime", "the same")]


@pytest.mark.parametrize("profiles, added, then", [
    ({"Anime": ["anime"]}, {"Anime": ["anime", "tv/anime"]}, "Anime"),
    ({"Shows": ["tv"]}, {"Shows": ["tv"]}, "Default"),
], ids=["the same profile", "no profile"])
def test_what_the_warning_says_to_do_works(linked, profiles, added, then):
    linked.listed("tv", "anime", **profiles)
    assert linked.goes_by("tv/anime") != linked.goes_by("anime") == then
    linked.listed("tv", "anime", "tv/anime", **added)
    assert linked.goes_by("tv/anime") == linked.goes_by("anime") == then
    assert linked.scan() == [_skipped("anime", "tv/anime")]


@pytest.mark.parametrize("profiles", [{}, {"Anime": ["tv", "anime"]}], ids=["no profiles", "the same"])
def test_no_warning_when_its_files_go_by_the_same_settings(linked, profiles):
    linked.listed("tv", "anime", **profiles)
    assert linked.scan() == [_skipped("anime", "tv/anime")]


def test_no_warning_when_the_library_is_listed_first(linked):
    """Its files are on record in it then, and go by its settings."""
    linked.listed("anime", "tv", Anime=["anime"])
    assert linked.scan() == [_skipped("tv/anime", "anime")]


def test_the_symlink_listed_too_is_said_once(linked):
    """A scan comes to it twice: on its way through tv, and as a library."""
    linked.listed("anime", "tv", "tv/anime", Anime=["anime"])
    assert linked.scan() == [_missed("tv/anime", "anime", "the profile Anime",
                                     "the main settings", "no")]


def test_it_is_said_before_any_file_is_processed(linked, monkeypatch):
    linked.listed("tv", "anime", Anime=["anime"])
    (linked.root / "tv/a.mkv").write_text("not really a video")
    said = []
    monkeypatch.setattr(scanner, "_process_file",
                        lambda *_a, **_kw: said.extend(r.levelname for r in linked.caplog.records))
    linked.scan()
    assert "WARNING" in said


# ── Any other folder with two names ───────────────────────────────────────────

def test_a_warning_for_a_folder_of_a_library(libraries):
    """Reached first through a symlink to it alone. The rest of the library goes
    by its own settings."""
    libraries.folder("anime/Show", "anime/Another")
    libraries.link("tv/Show", to="anime/Show")
    libraries.listed("tv", "anime", Anime=["anime"])
    assert libraries.scan() == [_missed("anime/Show", "tv/Show", "the main settings",
                                        "the profile Anime", "the same")]


def test_no_warning_for_a_symlink_to_a_folder_of_a_library(libraries):
    libraries.folder("anime/Show")
    libraries.link("tv/Show", to="anime/Show")
    libraries.listed("anime", "tv", Anime=["anime"])
    assert libraries.scan() == [_skipped("tv/Show", "anime/Show")]


def test_a_warning_for_two_library_paths_to_one_folder(libraries):
    libraries.folder("disk")
    libraries.link("anime", to="disk")
    libraries.link("films", to="disk")
    libraries.listed("anime", "films", Anime=["anime"], Films=["films"])
    assert libraries.scan() == [_missed("films", "anime", "the profile Anime",
                                        "the profile Films", "the same")]


def test_no_warning_for_a_symlink_back_to_a_folder_above_it(libraries):
    libraries.folder("tv/anime/Show")
    libraries.link("tv/anime/Show/again", to="tv")
    libraries.listed("tv", "tv/anime", Anime=["tv/anime"])
    assert libraries.scan() == [_skipped("tv/anime/Show/again", "tv")]


@pytest.mark.parametrize("anime", ["anime", "anime/"])
def test_no_warning_for_a_second_mount_of_a_library(libraries, monkeypatch, anime):
    """
    One folder mapped into the container twice: as a library, and by way of the
    folder above it. Both are real folders, and the disk says they are one.
    """
    libraries.folder("anime/Show", "media/anime")
    stat, twice = os.stat, libraries.path("media/anime")
    monkeypatch.setattr(os, "stat", lambda path, *a, **kw: stat(
        libraries.path("anime") if path == twice else path, *a, **kw))
    libraries.listed(anime, "media", Anime=[anime])
    assert libraries.scan() == [_skipped("media/anime", anime)]


# ── The first line of a scan ──────────────────────────────────────────────────

def test_the_first_line_names_each_library_that_a_scan_goes_through(libraries):
    """One inside a library that is scanned too, whether or not it is a library
    path, and not one beside it."""
    libraries.folder("tv/anime", "tv/old", "tv2")
    libraries.listed("tv/", "tv/anime", "tv2", Anime=["tv/anime"], Old=["tv/old"], Two=["tv2"])
    libraries.scan("tv/")
    assert libraries.first == ("Starting delta scan of 1 path(s), with their profiles: "
                               "tv/ (Default), tv/anime (Anime), tv/old (Old)")


def test_the_first_line_says_when_only_files_on_record_are_checked(libraries):
    libraries.folder("tv", "anime")
    libraries.listed("tv", "anime")
    libraries.scan("anime", recheck=True, recorded_only=True)
    assert libraries.first == "Starting re-check scan of 1 path(s), files on record only"
    libraries.scan(recheck=True)
    assert libraries.first == "Starting re-check scan of 2 path(s)"
