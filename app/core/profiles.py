"""
Setting profiles: settings of its own for a library.

The settings on Library & Processing used to be the same for every library. A
profile changes some of them for the libraries it names, such as keeping
Japanese audio and styled subtitles for anime. It holds only what it changes:
every other setting stays the main one, also when that is changed later.

They are stored as the setting "profiles", a list of

    {"id": "p1", "name": "Anime", "paths": ["/media/anime"],
     "settings": {"keep_audio_languages": ["eng", "jpn"],
                  "extract_text_subtitles_to_srt": false}}

No page shows them yet. They are saved through the settings routes or come with
an import of settings, and save_problem() says what either refuses.

Every place that decides something about a file by these settings asks
settings_for() for them first. One that went by the main settings would
disagree with the others about the same file: a scan that planned to keep its
Japanese audio, and a job that removed it. tests/test_setting_profiles.py has a
test for each of them, and one that finds a place that does not ask.
"""
import json
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

# What a profile can change: the settings that decide what happens to a file's
# tracks and its container, which are the ones decision.analyze_file reads
# (test_settings_schema.py compares the two). Every other setting is one for
# the whole app, such as what is scanned, dry run and the recycle bin, and
# none of those is taken from a profile.
PROFILE_SETTINGS = frozenset({
    "prefer_mp4_container",
    "convert_dolby_vision_to_mp4",
    "mp4_lost_tag_handling",
    "remove_cover_art",
    "add_faststart_to_mp4",
    "fix_undefined_language",
    "fix_undefined_language_audio",
    "undefined_language_value",
    "keep_audio_languages",
    "keep_default_audio",
    "original_language_audio",
    "remove_undefined_audio",
    "keep_subtitle_languages",
    "keep_forced_subtitles",
    "remove_undefined_subtitles",
    "extract_text_subtitles_to_srt",
    "existing_srt_handling",
    "image_subtitle_handling",
    "font_attachment_handling",
})

# What a job says where its file has no profile (profile_name), so that none can
# be called that.
NO_PROFILE = "Default"
LONGEST_NAME = 32


class ProfilesUnreadable(Exception):
    """The saved profiles cannot be read, so no file can be decided. Its text is
    profiles_problem's, for a log or a reply."""


# (profile, setting) pairs already warned about this run, as the worker asks
# every second.
_ignored_settings: set[tuple[str, str]] = set()


def profiles_problem(cfg: dict[str, Any]) -> str | None:
    """
    What to tell the user while the saved profiles cannot be read, or None when
    they can be.

    They cannot when they are not in the form above, when a library is in two of
    them, or when they hold a value that the setting itself would refuse. Then
    nothing is processed until they are put right. To go on without them would be
    worse than to stop: a job by the main settings removes the very tracks that a
    profile is there to keep. Nothing fails either. A waiting job goes on waiting
    (worker._loop), and so does an import (webhooks._wait_for_profiles). Whatever
    else would decide a file is refused with this text: to the page
    (api/profiles_gate.py), and for a scheduled scan in the log (scheduler._tick).

    Only a database edited by hand, a damaged backup, or going back to a version
    that does not know one of the values should lead here.

    A setting that a profile cannot change does not count. One from a later
    version is passed over, with a line in the log, as an import passes over a
    setting it does not know.
    """
    if "profiles" not in cfg:
        return None
    unknown: list[tuple[dict, str]] = []
    wrong = _misshapen(cfg["profiles"]) or _wrong_inside(cfg["profiles"], unknown)
    for profile, key in unknown:
        if (profile["name"], key) not in _ignored_settings:
            _ignored_settings.add((profile["name"], key))
            logger.warning("The profile %s holds %r, which is not a setting a profile "
                           "can change in this version, so that is ignored",
                           profile["name"], key)
    if wrong is None:
        return None
    return f"Your saved profiles can't be read, so nothing is processed: {wrong}."


def check_profiles(cfg: dict[str, Any]) -> None:
    """Raises ProfilesUnreadable while profiles_problem has something to say."""
    problem = profiles_problem(cfg)
    if problem:
        raise ProfilesUnreadable(problem)


def save_problem(profiles: Any, saved: Any = None) -> str | None:
    """
    Why these profiles can't be saved, or None when they can be. `saved` is what
    is saved now.

    Whatever could not be read again is refused, and also:

      • a name that is blank, too long, or another's in any capitals, and an
        id that is another's. A person tells profiles apart by the one and the
        log by the other (settings._log_profiles).
      • the name Default, which a job has where its file has no profile.
      • a setting that no profile can change, as an unknown one is in any save.
        One that the profile holds already stays, though. It is from a later
        version, and whoever saves here has changed something else and sends the
        rest as it came.
      • half an emoji, as a program leaves that cuts a text in the middle of
        one, and the like. It can be stored but not sent, so the settings would
        not load any more. In a name it also failed every file of the library,
        as no job could be written with it.
    """
    wrong = _misshapen(profiles)
    if wrong:
        return wrong
    try:
        json.dumps(profiles, ensure_ascii=False, allow_nan=False).encode()
    except ValueError:
        return "they hold something that can't be sent to a page, such as half an emoji"
    ids: set[str] = set()
    names: set[str] = set()
    for profile in profiles:
        name = profile["name"].strip()
        if not 1 <= len(name) <= LONGEST_NAME:
            return f"a name must have 1 to {LONGEST_NAME} characters, not {name!r}"
        if name.lower() == NO_PROFILE.lower():
            return f"{NO_PROFILE} can't be a name, as it stands for the main settings"
        if name.lower() in names:
            return f"two are called {name}"
        if profile["id"] in ids:
            return f"two have the id {profile['id']!r}"
        names.add(name.lower())
        ids.add(profile["id"])

    unknown: list[tuple[dict, str]] = []
    wrong = _wrong_inside(profiles, unknown)
    if wrong:
        return wrong
    had = {} if _misshapen(saved) else {profile["id"]: profile["settings"] for profile in saved}
    for profile, key in unknown:
        if (key, profile["settings"][key]) not in had.get(profile["id"], {}).items():
            return f"in {profile['name']}, {key!r} is not a setting a profile can change"
    return None


def without_unknown(profiles: Any) -> tuple[Any, list[str]]:
    """The profiles of an import without the settings that no profile can change
    in this version, and the names of those. An import passes over what it does
    not know and says so, in a profile as anywhere else in the file."""
    if _misshapen(profiles):
        return profiles, []
    return (
        [{**profile, "settings": {key: value for key, value in profile["settings"].items()
                                  if key in PROFILE_SETTINGS}} for profile in profiles],
        [f"{key!r} in the profile {profile['name']!r}" for profile in profiles
         for key in profile["settings"] if key not in PROFILE_SETTINGS])


def _misshapen(profiles: Any) -> str | None:
    """What is not in the form at the top of this file, or None."""
    if not isinstance(profiles, list):
        return "they are not a list"
    for number, profile in enumerate(profiles, start=1):
        if not _is_profile(profile):
            return f"number {number} in the list is not a profile"
    return None


def _wrong_inside(profiles: list[dict], unknown: list[tuple[dict, str]]) -> str | None:
    """What is wrong in profiles that have the form, or None. Each setting met
    that no profile can change goes into `unknown`, with its profile."""
    # The rules for a value are kept with the settings' schema. Imported here, as
    # that module imports this one. Core is not to depend on a route
    # (revert_lock.py), but a second copy of the rules would drift from the first.
    from app.api.routes.settings import setting_problem

    owner: dict[str, dict] = {}
    for profile in profiles:
        for folder in profile["paths"]:
            first = owner.setdefault(os.path.normpath(folder), profile)
            if first is not profile:
                return f"{folder} is in both {first['name']} and {profile['name']}"
        for key, value in profile["settings"].items():
            if key in PROFILE_SETTINGS:
                if wrong := setting_problem(key, value):
                    return f"in {profile['name']}, {wrong}"
            else:
                unknown.append((profile, key))
    return None


def _is_profile(value: Any) -> bool:
    return (isinstance(value, dict)
            and isinstance(value.get("id"), str) and isinstance(value.get("name"), str)
            and isinstance(value.get("paths"), list)
            and all(isinstance(folder, str) for folder in value["paths"])
            and isinstance(value.get("settings"), dict))


def profile_for(cfg: dict[str, Any], path: str) -> dict[str, Any] | None:
    """
    The profile a file goes by, or None for one that goes by the main settings.
    Raises ProfilesUnreadable when the saved ones cannot be read, so that no
    place can decide a file without them.

    The closest folder above the file decides, of the library paths and the
    folders that profiles name. So a library inside another one has its own
    profile or none, and never the outer one's.

    A folder that a profile names counts when it is not a library path, too. A
    library taken out of Media Library Paths can still have a job waiting, or
    an import on its way. Going by the library paths alone, both lost the
    Japanese audio their profile keeps.

    The path is taken as it was recorded. Where a symlink leads from one
    library into another, a scan records the files under the one it walked
    first, and they go by that one, which its log says (settings_missed).
    Following the link here would take a read of the disk for every file
    decided.
    """
    check_profiles(cfg)
    if not cfg.get("profiles"):
        return None
    libraries = _libraries(cfg)
    folder = os.path.dirname(os.path.normpath(path))
    while folder not in libraries:
        above = os.path.dirname(folder)
        if above == folder:
            return None
        folder = above
    return libraries[folder]


def _libraries(cfg: dict[str, Any]) -> dict[str, dict[str, Any] | None]:
    """Each folder that decides for the files below it, with its profile if it
    has one: the library paths, and the folders that profiles name."""
    libraries = {os.path.normpath(folder): None for folder in cfg.get("scan_paths") or []}
    for profile in cfg["profiles"]:
        libraries.update((os.path.normpath(folder), profile) for folder in profile["paths"])
    return libraries


def profile_name(cfg: dict[str, Any], path: str) -> str | None:
    """
    What a job says of the settings its plan was made with
    (QueueItem.profile_name): the name of the file's profile, NO_PROFILE where
    it goes by the main settings, or None while there are no profiles at all,
    as it would say nothing then.

    cfg can be the main settings or what settings_for made of them.
    """
    if not cfg.get("profiles"):
        return None
    profile = profile_for(cfg, path)
    return profile["name"] if profile else NO_PROFILE


def libraries_named(cfg: dict[str, Any], folders: list[str]) -> str:
    """For the first line of a scan of these folders: each with the profile that
    its files go by, and so each library inside one of them, as the scan goes
    through that too. Nothing while there are no profiles."""
    if not cfg.get("profiles"):
        return ""
    named = {os.path.normpath(folder): folder for folder in folders}
    for library in _libraries(cfg):
        if any(at_or_below(library, folder) for folder in folders):
            named.setdefault(library, library)
    return ", with their profiles: " + ", ".join(
        f"{folder} ({profile_name(cfg, _a_file_in(folder))})" for folder in named.values())


def settings_missed(cfg: dict[str, Any], folder: str, walked_as: str) -> str | None:
    """
    What the log says of a folder that a scan passes over, because it walks it
    under another name, when its files go by other settings for that. None when
    they do not.

    None, too, when the folder is not a library, and is a symlink or is walked
    as a library of its own. Then the name passed over is only another way to
    files that are on record where they should be.
    """
    if not cfg.get("profiles"):
        return None
    libraries = _libraries(cfg)
    if os.path.normpath(folder) not in libraries and (
            os.path.islink(folder) or os.path.normpath(walked_as) in libraries):
        return None
    now, own = (profile_for(cfg, _a_file_in(name)) for name in (walked_as, folder))
    if now is own:
        return None
    now_by, own_by = (f"the profile {profile['name']}" if profile else "the main settings"
                      for profile in (now, own))
    return (f"Files in {folder} follow {now_by}, not {own_by}, because a scan comes to them "
            f"first as {walked_as} and records them there. To change that, make {walked_as} "
            f"a library path too, with {'the same' if own else 'no'} profile.")


def at_or_below(path: str, folder: str) -> bool:
    """Whether a path is a folder or something in it, by whole names: /media/tv2
    is not in /media/tv."""
    path, folder = os.path.normpath(path), os.path.normpath(folder)
    return path == folder or path.startswith(os.path.join(folder, ""))


def _a_file_in(folder: str) -> str:
    """For asking of a folder what is asked of a file: profile_for and
    profile_name look at the folders above what they are given."""
    return os.path.join(folder, "a file")


def settings_for(cfg: dict[str, Any], path: str) -> dict[str, Any]:
    """The settings the file at path is decided by: the main ones, as
    get_app_settings gives them, with what its profile changes laid over."""
    profile = profile_for(cfg, path)
    if profile is None:
        return cfg
    return {**cfg, **{key: value for key, value in profile["settings"].items()
                      if key in PROFILE_SETTINGS}}
