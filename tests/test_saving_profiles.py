"""
Saving setting profiles: what a save and an import take, the form they are kept
in, and what the log says of a change.

There are three ways in, the two saves and an import of settings, and all of
them ask app/core/profiles.save_problem. What a library then does with its
profile is in test_setting_profiles.py, and what happens while the stored ones
cannot be read in test_unreadable_profiles.py.

Verified by mutation, 61 applied, 61 killed. Four were covered before and say so.
The other 57 passed the suite as it stood, in four runs of as many as fit
together: none of its tests saved a profile.

What is refused:

  • nothing, or not for their form, or for    → what is refused
    what is inside them, or without saying
    that it is the profiles (four)
  • not a name that is blank, one of 33       → the same
    characters, Default, or Default typed
    otherwise; nor a name or an id twice, or
    a name only if typed alike; or a name
    judged with its spaces (eight)
  • not half an emoji, or a number that is    → the same
    none (two)
  • a name of 32 characters, or one in        → what is taken
    other than plain letters (two)
  • not a setting no profile can change       → a save refuses it
  • one from a later version that was there,  → it stays with its profile
    for both saves or one; or not with
    another value, or in another profile
    (five)
  • a save over damaged ones                  → it puts them right

An import:

  • that keeps what no profile can change,    → a profile without it
    or leaves it out without a word, or the
    profile with it, or does not say whose
    it was (four)
  • that takes the rest of a file without its → none without its profiles
    profiles, or takes nothing and does not
    say why (two)

How they are kept:

  • not known to a save (covered), or with    → most tests here
    no default (two)
  • damaged ones read as none, or only those  → test_unreadable_profiles.py
    in a list (two, both covered)
  • codes as they were typed, or a name with  → their saved form
    its spaces (two)

What the log says:

  • nothing of one added, deleted or renamed, → what changed in which
    of its libraries, of its settings, of
    those of a new one, of one it had not
    changed before or leaves to the main
    ones again; or one line for it all (nine)
  • the libraries compared as they were       → the same
    typed, or in any order but with a slash;
    the profiles told apart by name (three)
  • two names, two lists of libraries or two  → the same
    values the wrong way round; the old name
    in the lines after it; deleted ones last;
    None for the main settings (six)
  • nothing of damaged ones, or that they     → damaged ones are gone
    were replaced by none, or what in them
    changed (three)
  • any value (covered for the settings       → no value it would not show
    themselves), or none if a list holds no     elsewhere
    text (two)
  • a scan that does not name them, or those  → a scan begins with them
    of the folder above, or says so while
    there are none (three)
"""
import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api.routes import settings as settings_routes
from app.core.profiles import profiles_problem, settings_for
from app.database.models import AppSetting, Base
from app.database.session import get_app_settings
from tests.conftest import memory_engine

ANIME = {"id": "p1", "name": "Anime", "paths": ["/media/anime"],
         "settings": {"keep_audio_languages": ["eng", "jpn"],
                      "extract_text_subtitles_to_srt": False}}
KIDS = {"id": "p2", "name": "Kids", "paths": ["/media/kids"], "settings": {}}
LATER = {**ANIME, "settings": {**ANIME["settings"], "from_a_later_version": 5}}


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch):
    """Each test starts with no setting already warned about."""
    monkeypatch.setattr("app.core.profiles._ignored_settings", set())


@pytest.fixture
def db():
    engine = memory_engine()
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session


@pytest.fixture
def api(db):
    app = FastAPI()
    app.include_router(settings_routes.router)
    app.dependency_overrides[settings_routes.get_db] = lambda: db
    with TestClient(app) as client:
        yield client


@pytest.fixture
def said(caplog):
    """The lines that saving has logged since the last look."""
    caplog.set_level(logging.INFO, logger=settings_routes.__name__)

    def look():
        lines = [r.getMessage() for r in caplog.records if r.name == settings_routes.__name__]
        caplog.clear()
        return lines

    return look


def _stored(db):
    """The profiles as the database has them, or None without a row."""
    row = db.get(AppSetting, "profiles", populate_existing=True)
    return row and json.loads(row.value)


def _store(db, text):
    """The row as it is, past every check."""
    db.merge(AppSetting(key="profiles", value=text))
    db.commit()


# ── The three ways in ────────────────────────────────────────────────────────

def _put(api, path, body):
    # Written out here, as the client would not send what no page could be sent.
    return api.put(path, content=json.dumps(body), headers={"Content-Type": "application/json"})


def _save(api, profiles):
    return _put(api, "/api/settings/", {"profiles": profiles})


def _save_one(api, profiles):
    return _put(api, "/api/settings/profiles", {"value": profiles})


def _import(api, profiles):
    export = json.dumps({"remuxarr_export": "settings", "settings": {"profiles": profiles}})
    return api.post("/api/settings/import", files={"file": ("settings.json", export)})


def _refused(reply):
    """Why it was, or None if it was not."""
    assert reply.status_code in (200, 400)
    return reply.json()["detail"] if reply.status_code == 400 else None


SAVES = {"a save": _save, "a save of one setting": _save_one}
either_save = pytest.mark.parametrize("send", SAVES.values(), ids=SAVES)
each_way = pytest.mark.parametrize("send", [*SAVES.values(), _import], ids=[*SAVES, "an import"])


@each_way
def test_what_is_saved_is_what_a_file_goes_by(api, db, send):
    assert _refused(send(api, [ANIME, KIDS])) is None
    cfg = get_app_settings(db)
    assert settings_for(cfg, "/media/anime/Film.mkv") == {**cfg, **ANIME["settings"]}
    assert settings_for(cfg, "/media/tv/Film.mkv") == cfg
    assert api.get("/api/settings/").json()["profiles"] == [ANIME, KIDS]


# ── What is refused ──────────────────────────────────────────────────────────

def _named(*names):
    return [{"id": str(n), "name": name, "paths": [], "settings": {}}
            for n, name in enumerate(names)]


REFUSED = {
    "no list": (ANIME, "they are not a list"),
    "no profile": ([ANIME, {"name": "Kids"}], "number 2 in the list is not a profile"),
    "no name": (_named("Anime", ""), "a name must have 1 to 32 characters, not ''"),
    "a blank name": (_named(" \t"), "a name must have 1 to 32 characters, not ''"),
    "33 characters": (_named("A" * 33), "a name must have 1 to 32 characters"),
    "half an emoji": (_named("Anime \ud83d"), "they hold something that can't be sent to a page"),
    "a number that is none": ([ANIME | {"later": float("nan")}],
                              "they hold something that can't be sent to a page"),
    "Default": (_named("Default"), "Default can't be a name"),
    "Default, typed otherwise": (_named("Anime", " dEFAULT "), "Default can't be a name"),
    "a name twice": (_named("Anime", "Kids", "Anime"), "two are called Anime"),
    "a name twice, typed otherwise": (_named("Anime", " ANIME"), "two are called ANIME"),
    "an id twice": ([ANIME, KIDS | {"id": "p1"}], "two have the id 'p1'"),
    "a library in two": ([ANIME, KIDS | {"paths": ["/media/anime/"]}],
                         "/media/anime/ is in both Anime and Kids"),
    "a value of another kind": (
        [KIDS, ANIME | {"settings": {"keep_audio_languages": "jpn"}}],
        "in Anime, keep_audio_languages must be a list of text, not the text 'jpn'"),
    "a language that is none": (
        [ANIME | {"settings": {"keep_audio_languages": ["eng", "japanese"]}}],
        "in Anime, keep_audio_languages holds 'japanese', which is not a language code"),
}


@each_way
@pytest.mark.parametrize("profiles,why", REFUSED.values(), ids=REFUSED)
def test_what_is_refused_says_why_and_changes_nothing(api, db, said, send, profiles, why):
    _store(db, json.dumps([KIDS]))
    refused = _refused(send(api, profiles))
    assert refused and f"profiles: {why}" in refused
    assert _stored(db) == [KIDS]
    assert said() == []


@either_save
@pytest.mark.parametrize("key", ["keep_audio_language", "dry_run_mode"],
                         ids=["a slip of the pen", "one for the whole app"])
def test_a_save_refuses_a_setting_no_profile_can_change(api, db, caplog, send, key):
    """As it does one that it does not know anywhere else. No word in the log that
    it is ignored: it is not there to be."""
    assert f"profiles: in Anime, {key!r} is not a setting a profile can change" in _refused(
        send(api, [KIDS, ANIME | {"settings": {key: False}}]))
    assert _stored(db) is None
    assert caplog.records == []


@either_save
def test_a_setting_from_a_later_version_stays_with_its_profile(api, db, send):
    """Here someone went back to this version and then renames the profile. What
    is read to be changed is sent back whole, with the setting in it."""
    _store(db, json.dumps([LATER, KIDS]))
    renamed = LATER | {"name": "Japanese"}
    assert _refused(send(api, [renamed, KIDS])) is None
    assert _stored(db) == [renamed, KIDS]

    for other in ([renamed | {"settings": {"from_a_later_version": 6}}, KIDS],
                  [renamed, KIDS | {"settings": {"from_a_later_version": 5}}]):
        assert "'from_a_later_version' is not a setting a profile can change" in _refused(
            send(api, other))
    assert _stored(db) == [renamed, KIDS]


def test_an_import_without_its_profiles_is_none(api, db):
    """Any other value that is wrong is left out and the rest applied. Here the
    rest brings the library, which the main settings would then process."""
    export = json.dumps({"remuxarr_export": "settings", "settings": {
        "scan_paths": ["/media/anime"], "profiles": [ANIME | {"name": ""}], "dry_run_mode": False}})
    reply = api.post("/api/settings/import", files={"file": ("settings.json", export)})
    assert reply.status_code == 400
    assert reply.json()["detail"].startswith("Nothing was imported. profiles: a name must have")
    assert db.query(AppSetting).all() == []


def test_an_import_takes_a_profile_without_what_it_does_not_know(api, db):
    """And says so, as of a setting beside the profiles that it does not know."""
    sent = LATER | {"settings": {"dry_run_mode": False, **LATER["settings"]}}
    reply = _import(api, [sent, KIDS]).json()
    assert _stored(db) == [ANIME, KIDS]
    assert reply["applied_keys"] == ["profiles"]
    assert (reply["skipped"], reply["skipped_keys"]) == (
        2, ["'dry_run_mode' in the profile 'Anime'",
            "'from_a_later_version' in the profile 'Anime'"])
    assert reply["invalid_keys"] == {}


# ── What is taken, and how it is kept ────────────────────────────────────────

@each_way
@pytest.mark.parametrize("profiles", [
    _named("A" * 32), _named("A"), _named("Anime", "Anime 2"), _named("アニメ", "👨‍👩‍👧 Kids"),
    [ANIME | {"paths": []}], [ANIME | {"settings": {}}], [ANIME | {"paths": ["/not/a/library"]}],
    [ANIME | {"paths": ["/media/anime", "/media/anime/films"]}],
], ids=["32 characters", "one character", "one name in another", "any script, joined emoji",
        "for no library", "changes nothing", "no library path", "a library inside its own"])
def test_what_is_taken(api, db, send, profiles):
    assert _refused(send(api, profiles)) is None
    assert _stored(db) == profiles


@each_way
def test_codes_and_names_are_put_in_their_saved_form(api, db, send):
    """As the main settings are, so that one language reads the same in both. And
    a space too many makes no other name."""
    typed = ANIME | {"name": " Anime ", "settings": {
        "keep_audio_languages": ["ja", "en", "jpn"], "keep_subtitle_languages": ["pt-br"],
        "undefined_language_value": "DE"}}
    assert _refused(send(api, [KIDS, typed])) is None
    assert _stored(db) == [KIDS, ANIME | {"settings": {
        "keep_audio_languages": ["jpn", "eng"], "keep_subtitle_languages": ["pt-BR"],
        "undefined_language_value": "ger"}}]


def test_an_export_brings_them_back(api, db):
    _save(api, [ANIME, KIDS])
    export = api.get("/api/settings/export").json()
    assert export["settings"]["profiles"] == [ANIME, KIDS]
    _save(api, [])
    reply = _import(api, export["settings"]["profiles"]).json()
    assert _stored(db) == [ANIME, KIDS]
    assert (reply["applied_keys"], reply["skipped_keys"]) == (["profiles"], [])


def test_an_import_replaces_them_only_if_it_has_any_word_of_them(api, db):
    """One from before there were profiles says nothing of them, and one made
    while there were none says that there are none."""
    _save(api, [ANIME])
    old = json.dumps({"remuxarr_export": "settings", "settings": {"scan_paths": ["/media/anime"]}})
    api.post("/api/settings/import", files={"file": ("settings.json", old)})
    assert _stored(db) == [ANIME]
    _import(api, [])
    assert _stored(db) == []


@each_way
def test_a_save_puts_damaged_ones_right(api, db, send):
    """Nothing about the old ones refuses it, as it is the way to repair them."""
    _store(db, '[{"id": "p1", "name": "Ani')
    assert profiles_problem(get_app_settings(db))
    assert _refused(send(api, [ANIME])) is None
    assert profiles_problem(get_app_settings(db)) is None
    assert _stored(db) == [ANIME]


# ── What the log says ────────────────────────────────────────────────────────

def _but(profile, **settings):
    """The profile with these settings changed, and without one given as None."""
    return profile | {"settings": {k: v for k, v in {**profile["settings"], **settings}.items()
                                   if v is not None}}


CHANGES = {
    "added": ([], [ANIME, KIDS], [
        "Profile added: Anime, libraries [/media/anime]",
        "Profile changed: Anime, Keep Audio Languages, Default → [eng, jpn]",
        "Profile changed: Anime, Extract Subtitles to External SRT, Default → off",
        "Profile added: Kids, libraries [/media/kids]"]),
    "deleted": ([ANIME, KIDS], [KIDS], ["Profile deleted: Anime, libraries [/media/anime]"]),
    "renamed": ([ANIME, KIDS], [ANIME | {"name": "Japanese"}, KIDS],
                ["Profile renamed: Anime → Japanese"]),
    "renamed in its capitals alone": ([ANIME], [ANIME | {"name": "ANIME"}],
                                      ["Profile renamed: Anime → ANIME"]),
    "another one under the same name": ([ANIME], [KIDS | {"name": "Anime"}], [
        "Profile deleted: Anime, libraries [/media/anime]",
        "Profile added: Anime, libraries [/media/kids]"]),
    "a library goes from one to the other": (
        [ANIME, KIDS], [ANIME | {"paths": []}, KIDS | {"paths": ["/media/kids", "/media/anime"]}], [
            "Profile changed: Anime, libraries [/media/anime] → []",
            "Profile changed: Kids, libraries [/media/kids] → [/media/kids, /media/anime]"]),
    "one is deleted, and another takes its library": (
        [KIDS, ANIME], [KIDS | {"paths": ["/media/kids", "/media/anime"]}], [
            "Profile deleted: Anime, libraries [/media/anime]",
            "Profile changed: Kids, libraries [/media/kids] → [/media/kids, /media/anime]"]),
    "a setting of each kind, and one left to the main settings again": (
        [_but(ANIME, remove_undefined_audio="never", undefined_language_value="eng")],
        [_but(ANIME, keep_audio_languages=["jpn"], extract_text_subtitles_to_srt=None,
              remove_undefined_audio="any_kept", undefined_language_value="",
              remove_cover_art=False)], [
            "Profile changed: Anime, Keep Audio Languages, [eng, jpn] → [jpn]",
            "Profile changed: Anime, Extract Subtitles to External SRT, off → Default",
            "Profile changed: Anime, Remove Undefined Audio, Never → With any language you keep",
            "Profile changed: Anime, Primary Language, eng → (empty)",
            "Profile changed: Anime, Remove Cover Art, Default → off"]),
    "all at once, by its new name": (
        [ANIME], [_but(ANIME, keep_audio_languages=None) | {"name": "Shows", "paths": ["/media/tv"]}], [
            "Profile renamed: Anime → Shows",
            "Profile changed: Shows, libraries [/media/anime] → [/media/tv]",
            "Profile changed: Shows, Keep Audio Languages, [eng, jpn] → Default"]),
    "nothing, sent again": ([ANIME, KIDS], [ANIME, KIDS], []),
    "nothing, in another order": ([ANIME | {"paths": ["/media/anime", "/media/ova"]}, KIDS], [
        KIDS, {**ANIME, "paths": ["/media/ova/", "/media/anime"],
               "settings": dict(reversed(ANIME["settings"].items()))}], []),
    "nothing, typed otherwise": (
        [ANIME], [_but(ANIME, keep_audio_languages=["en", "ja"]) | {"name": "Anime "}], []),
}


@pytest.mark.parametrize("before,after,lines", CHANGES.values(), ids=CHANGES)
def test_the_log_says_what_changed_in_which(api, said, before, after, lines):
    _save(api, before)
    said()
    assert _refused(_save(api, after)) is None
    assert said() == lines


@pytest.mark.parametrize("after,lines", [
    ([KIDS], ["The saved profiles, which could not be read, were replaced",
              "Profile added: Kids, libraries [/media/kids]"]),
    ([], ["The saved profiles, which could not be read, were deleted"]),
], ids=["replaced", "deleted"])
def test_the_log_says_that_damaged_ones_are_gone(api, db, said, after, lines):
    """Also where only a value is wrong, which the log could not show."""
    _store(db, json.dumps([ANIME | {"settings": {"keep_audio_languages": [1]}}]))
    assert _refused(_save(api, after)) is None
    assert said() == lines


@pytest.mark.parametrize("settings,line", [
    ({"from_a_later_version": "secret"}, "Profile changed: Anime, from_a_later_version"),
    ({"email_password": "secret"}, "Profile changed: Anime, SMTP Password"),
    ({"scan_paths": [1]}, "Profile changed: Anime, Media Library Paths, [1] → Default"),
], ids=["one from a later version", "a credential", "nonsense"])
def test_the_log_shows_no_value_it_would_not_show_elsewhere(api, db, said, settings, line):
    """Of what only a hand edit or a later version puts in a profile."""
    _store(db, json.dumps([ANIME | {"settings": settings}]))
    assert _refused(_save(api, [ANIME | {"settings": {}}])) is None
    assert said() == [line]


def test_a_scan_begins_with_the_profile_of_each_library(api, db, caplog, tmp_path):
    """That of the files in it, so a library inside another has its own or none."""
    from app.core.scanner import scan_library

    folders = [tmp_path / "anime", tmp_path / "anime/films", tmp_path / "tv"]
    for folder in folders:
        folder.mkdir()
    anime, films, tv = paths = list(map(str, folders))
    api.put("/api/settings/", json={"scan_paths": paths, "profiles": [ANIME | {"paths": [anime]}]})
    caplog.set_level(logging.INFO, logger="app.core.scanner")

    def first_line():
        caplog.clear()
        scan_library(db, paths)
        return caplog.messages[0]

    assert first_line() == ("Starting delta scan of 3 path(s), with their profiles: "
                            f"{anime} (Anime), {films} (Default), {tv} (Default)")
    _save(api, [])
    assert first_line() == "Starting delta scan of 3 path(s)"
