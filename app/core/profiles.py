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

Nothing can save one yet. The settings routes do not know the key, so they
refuse a save of it, and an import passes over it.

Every place that decides something about a file by these settings asks
settings_for() for them first. One that went by the main settings would
disagree with the others about the same file: a scan that planned to keep its
Japanese audio, and a job that removed it. tests/test_setting_profiles.py has a
test for each of them, and one that finds a place that does not ask.
"""
import os
from typing import Any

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


def profile_for(cfg: dict[str, Any], path: str) -> dict[str, Any] | None:
    """
    The profile a file goes by, or None for one that goes by the main settings.

    The closest folder above the file decides, of the library paths and the
    folders that profiles name. So a library inside another one has its own
    profile or none, and never the outer one's.

    A folder that a profile names counts when it is not a library path, too. A
    library taken out of Media Library Paths can still have a job waiting, or
    an import on its way. Going by the library paths alone, both lost the
    Japanese audio their profile keeps.

    The path is taken as it was recorded. Where a symlink leads from one
    library into another, a scan records the files under the one it walked
    first, and they go by that one. Following the link here would take a read
    of the disk for every file decided.
    """
    profiles = cfg.get("profiles")
    if not profiles:
        return None
    libraries = {os.path.normpath(folder): None for folder in cfg.get("scan_paths") or []}
    for profile in profiles:
        libraries.update((os.path.normpath(folder), profile) for folder in profile["paths"])
    folder = os.path.dirname(os.path.normpath(path))
    while folder not in libraries:
        above = os.path.dirname(folder)
        if above == folder:
            return None
        folder = above
    return libraries[folder]


def settings_for(cfg: dict[str, Any], path: str) -> dict[str, Any]:
    """The settings the file at path is decided by: the main ones, as
    get_app_settings gives them, with what its profile changes laid over."""
    profile = profile_for(cfg, path)
    if profile is None:
        return cfg
    return {**cfg, **{key: value for key, value in profile["settings"].items()
                      if key in PROFILE_SETTINGS}}
