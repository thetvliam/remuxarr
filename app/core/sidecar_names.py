"""
Subtitle files renamed when their video's path changes, so Sonarr and
Radarr do not throw them away.

Why
---
Sonarr and Radarr record each subtitle file beside an episode or movie as an
"extra" linked to that video's file record, keyed on its path and nothing
else (Sonarr's Extras/Files/ExtraFile.cs: no size, mtime or content). When a
rescan finds a video's path gone, it deletes that file's record before it
imports anything new (MediaFiles/DiskScanService.cs, then
MediaFileTableCleanupService), and every extra linked to it whose path still
holds a file goes to the Recycle Bin, or is deleted outright with none set
(Extras/Files/ExtraFileService.cs, MediaFiles/RecycleBinProvider.cs). Read
in Sonarr main at bc54afb and Radarr master at af772b0.

A conversion (Movie.mkv to Movie.mp4) changes the path, so every subtitle
beside the MKV went to the bin at the rescan Remuxarr itself asks for after
the job, or at Sonarr's own next scan. Reported by the user, with both .srt
files found in Sonarr's Recycle Bin.

What
----
A sidecar whose name held a file before the path changed is renamed to the
other form of its language code (Movie.en.srt to Movie.eng.srt). The record
Sonarr holds then points at a path that no longer exists, which it drops
without recycling anything, and the same scan links the new name to the new
video (Extras/Subtitles/ExistingSubtitleImporter.cs). A sidecar the job
wrote onto a name that held nothing is new to Sonarr and keeps its name.

Plex reads ISO 639-1 and ISO 639-2/B codes in a sidecar's name, so the
three-letter form is the /B one that langcodes.canonical gives ("ger", not
"deu"). The reverse direction (a user's own Movie.eng.srt becomes
Movie.en.srt) uses the same function, so whatever the name was, it changes.

A region or a script goes when the code becomes three letters:
Movie.es-419.srt becomes Movie.spa.srt, not Movie.spa-419.srt. Jellyfin
looks the whole code up in a list of its own, which holds es-419, pt-BR and
zh-Hant and no three-letter code with a region, so the subtitle lost its
language there, and the plain spa keeps it (read in Jellyfin 12.4:
LocalizationManager.FindLanguageInfo and iso6392.txt). The recorded
original name still has the region, for when that name is put back. A
three-letter code that has one already (Movie.spa-419.srt) keeps it on the
way to two letters.

Only a region or a script goes. Anything else joined to the code stays, as
it says what the file is: Sonarr reads Movie.en-forced.srt as English,
forced (LanguageParser.cs, at 5c6c271). While everything after the hyphen
went, that file became Movie.eng.srt and the full Movie.en.srt beside it,
second to the name, the numbered one.

Each rename is recorded (RenamedSidecar), so a later step can put the
original name back once Sonarr or Radarr has scanned since: before that
scan, the original name is still the path on record for the old video, and
putting it back is exactly the loss this module prevents.

Not covered, and said in docs/sonarr-and-radarr.md: a sidecar with no
language code, "und", or a language with no two-letter code has no other
form and keeps its name; a subtitle named after something other than the
video's stem; and other extras the services link the same way (an .nfo, a
thumbnail), whose names a player reads exactly.
"""
import logging
import os
import re
from collections.abc import Collection

from app.core import langcodes
from app.core.timeutil import utcnow

logger = logging.getLogger(__name__)


# Sonarr's and Radarr's own lists (Extras/Subtitles/SubtitleFileExtensions.cs
# at the commits above): Radarr's has ".sup" as well. Anything with one of
# these extensions can be linked as a subtitle, and so can be recycled.
SUBTITLE_EXTENSIONS = frozenset({
    ".aqt", ".ass", ".idx", ".jss", ".psb", ".rt", ".smi", ".srt", ".ssa",
    ".sub", ".sup", ".txt", ".utf", ".utf8", ".utf-8", ".vtt",
})

# A BCP 47 tag's language subtag and whatever follows it: "es-419", "pt-BR".
_TAGGED = re.compile(r"^([A-Za-z]{2,3})(-[A-Za-z0-9-]+)$")

# What a region looks like, and the scripts, which no shape tells from a word
# of four letters ("en-full"): the ones the keep lists offer. A rarer one
# (az-Arab) stays in the name.
_REGION = re.compile(r"^(?:[A-Za-z]{2}|[0-9]{3})$")
_SCRIPTS = frozenset(subtag for code, _label in langcodes.COMMON_REGIONS
                     for subtag in code.split("-")[1:] if len(subtag) == 4)
# Hearing-impaired flags with a region's shape (Jellyfin reads both,
# NamingOptions.cs at 6d6fd2e; Sonarr reads cc).
_FLAGS_LIKE_REGIONS = frozenset({"cc", "hi"})


def _extension(name: str) -> str | None:
    lower = name.lower()
    # ".utf-8" is the one extension with a dot-free hyphen in it; splitext
    # handles every entry, the hyphen included.
    ext = os.path.splitext(lower)[1]
    return ext if ext in SUBTITLE_EXTENSIONS else None


def sidecars_beside(video_path: str) -> list[str]:
    """
    Every subtitle file beside video_path named after its stem: "X.en.srt"
    and "X.srt" for "X.mkv", not "X2.en.srt", which belongs to "X2.mkv".
    Full paths, sorted. An unreadable folder gives none.
    """
    folder = os.path.dirname(video_path) or "."
    prefix = os.path.splitext(os.path.basename(video_path))[0] + "."
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(
        os.path.join(folder, n) for n in names
        if n.startswith(prefix) and _extension(n)
        and os.path.isfile(os.path.join(folder, n))
    )


def _without_region(rest: str) -> str:
    """What follows a language code ("-Hant-TW-forced") without the script
    and the region it starts with ("-forced")."""
    parts = rest.split("-")[1:]
    if parts and parts[0].title() in _SCRIPTS:
        parts.pop(0)
    if (parts and _REGION.match(parts[0])
            and parts[0].lower() not in _FLAGS_LIKE_REGIONS):
        parts.pop(0)
    return "".join(f"-{part}" for part in parts)


def other_code(token: str) -> str | None:
    """The other form of one language code, or None if it has none."""
    tagged = _TAGGED.match(token)
    if tagged:
        language, rest = tagged.groups()
        swapped = other_code(language)
        if swapped is None:
            return None
        # A region is kept on a two-letter code only: see the module docstring.
        return swapped + (rest if len(swapped) == 2 else _without_region(rest))
    code = token.lower()
    if len(code) == 2:
        return langcodes.TWO_LETTER.get(code)
    if len(code) == 3:
        b = langcodes.canonical(code)
        two = langcodes.two_letter(b)
        # two_letter hands back a code with no two-letter form unchanged
        # ("und", "fil"), which is no other form.
        return two if len(two) == 2 else None
    return None


def other_form(path: str, video_path: str) -> str | None:
    """
    path with its language code in the other form, or None if its name
    carries no code that has one.

    The code is the first token after the video's stem that is a language
    code with another form: Remuxarr writes it before any flag
    (X.en.forced.sdh.srt), Bazarr too (X.en.hi.srt, where "hi" would
    otherwise read as Hindi), and a number in front of it (X.2.en.srt, as
    numbered_form and Sonarr write one) is not a code. Every other token
    stays as it was.
    """
    folder, name = os.path.split(path)
    stem = os.path.splitext(os.path.basename(video_path))[0]
    ext = _extension(name)
    if ext is None or not name.startswith(stem + "."):
        return None
    middle = name[len(stem) + 1:len(name) - len(ext)]
    tokens = middle.split(".") if middle else []
    for i, token in enumerate(tokens):
        swapped = other_code(token)
        if swapped:
            tokens[i] = swapped
            return os.path.join(folder, f"{stem}.{'.'.join(tokens)}{name[len(name) - len(ext):]}")
    return None


def numbered_form(path: str, video_path: str, n: int) -> str:
    """
    path, a subtitle file beside video_path, with the number n in its name:
    Movie.en.forced.srt gives Movie.2.en.forced.srt. Every number Remuxarr
    gives a subtitle's name is put there by this.

    Straight after the video's name, never after the language. Sonarr and
    Radarr take what follows the code for a title, and when the video's name
    or the release's contains it they drop it and read the name again, which
    finds no language at the end of Movie.en.2. A "2" is in most names: a
    year, 2160p, H.264. Their Rename Files then writes the name without the
    language. Movie.2.en is the order they write themselves. (LanguageParser.cs,
    AggregateSubtitleInfo.cs and SubtitleService.cs at Sonarr bc54afb and
    Radarr 20851c9, compiled and run over these names.) Plex shows the
    language in either order (the user's server, 2026-12).

    A number the name already has goes, so Movie.2.en.srt gives
    Movie.3.en.srt, and so does Movie.en.2.srt, the order Remuxarr wrote
    before. Both are looked for after the video's name only, as that can end
    in a number of its own (Movie.2024.mkv).

    A file not named after the video gets the number at its end, since there
    is no telling where its own name stops. Language Review can hold one: a
    subtitle left behind when the video was renamed.
    """
    folder, name = os.path.split(path)
    base, ext = os.path.splitext(name)
    stem = os.path.splitext(os.path.basename(video_path))[0]
    if not name.startswith(stem + "."):
        return os.path.join(folder, f"{base}.{n}{ext}")
    tokens = base[len(stem):].split(".")[1:]
    if tokens and tokens[0].isdecimal():
        tokens.pop(0)
    if tokens and tokens[-1].isdecimal():
        tokens.pop()
    return os.path.join(folder, ".".join([stem, str(n), *tokens]) + ext)


def next_free_name(path: str, video_path: str,
                   avoid: Collection[str] = frozenset()) -> str:
    """
    The first numbered_form of path, counting from 2, that nothing holds.
    `avoid` has casefolded names that count as taken although nothing is on
    disk yet, such as the ones a job is about to write.
    """
    n = 2
    while True:
        candidate = numbered_form(path, video_path, n)
        if candidate.casefold() not in avoid and not os.path.exists(candidate):
            return candidate
        n += 1


def rename_after_path_change(
    session_factory,
    file_id: int,
    old_video: str,
    new_video: str,
    held: list[str],
) -> list[tuple[str, str]]:
    """
    Rename the sidecars in `held` that still hold a file, now that the video
    has gone from old_video to new_video, and record each rename. Returns
    (old, new) for every file renamed.

    `held` is every sidecar name that held a file before the path changed:
    those are the names Sonarr or Radarr can have linked to old_video.

    A sidecar this module renamed earlier and that has not been put back
    goes back to its own original name when the video returns to the path
    that name was recorded against (a revert of the conversion that renamed
    it): the services link it to that path, which exists again, so nothing
    is recycled. Otherwise it changes form again and keeps its original.

    A new name has to hold nothing, and must not be a name any sidecar held
    before the change (those are on record too) or an original a pending
    rename is waiting to put back; otherwise it is numbered past
    (X.2.eng.srt).

    The files are renamed first and recorded after. Never raises: a record
    or a revert point that cannot be updated leaves a file under its new
    name, which is safe, and the path change itself has already happened.
    """
    present = [p for p in held if os.path.isfile(p)]
    if not present:
        return []

    from app.core.revert_capture import repoint_created_file
    from app.database.models import RenamedSidecar

    try:
        with session_factory() as db:
            pending = {r.renamed_path: r for r in
                       db.query(RenamedSidecar)
                         .filter(RenamedSidecar.file_id == file_id).all()}
    except Exception:
        logger.exception("Could not read the renamed subtitle records of file %d", file_id)
        pending = {}

    taken = {p.casefold() for p in held}
    taken |= {r.original_path.casefold() for r in pending.values()}
    plans: list[tuple[str, str, object]] = []
    for path in present:
        record = pending.get(path)
        if (record is not None and record.from_video_path == new_video
                and not os.path.exists(record.original_path)):
            plans.append((path, record.original_path, record))
            continue
        target = other_form(path, old_video)
        if target is None:
            logger.warning(
                "%s has no language code that can change form, so it keeps its "
                "name; Sonarr or Radarr may send it to their Recycle Bin at "
                "their next scan, now that %s is gone",
                os.path.basename(path), os.path.basename(old_video))
            continue
        if target.casefold() in taken or os.path.exists(target):
            target = next_free_name(target, old_video, taken)
        taken.add(target.casefold())
        plans.append((path, target, record))

    done: list[tuple[str, str, object]] = []
    for path, target, record in plans:
        try:
            os.rename(path, target)
        except OSError as exc:
            logger.warning("Could not rename %s to %s: %s; Sonarr or Radarr may "
                           "send it to their Recycle Bin", path, target, exc)
            continue
        logger.info("Renamed %s to %s, as %s is gone", os.path.basename(path),
                    os.path.basename(target), os.path.basename(old_video))
        done.append((path, target, record))
    if not done:
        return []

    try:
        with session_factory() as db:
            # A revert removes the subtitles its job created by the paths
            # recorded, so those follow. A Language Review question's
            # extracted_path needs nothing: its sidecar always carries
            # "und", which has no other form and is never renamed here.
            for path, target, record in done:
                repoint_created_file(db, file_id, path, target)
                row = db.get(RenamedSidecar, record.id) if record is not None else None
                if row is not None and target == row.original_path:
                    db.delete(row)
                    continue
                stat = os.stat(target)
                if row is None:
                    row = RenamedSidecar(file_id=file_id, original_path=path,
                                         from_video_path=old_video)
                    db.add(row)
                row.renamed_path = target
                row.video_path = new_video
                row.size = stat.st_size
                row.mtime = stat.st_mtime
                row.renamed_at = utcnow()
            db.commit()
    except Exception:
        logger.exception("Renamed the subtitle files of %s but could not record it",
                         new_video)
    return [(path, target) for path, target, _record in done]


def pending_original(db, file_id: int, path: str):
    """
    The recorded rename of this file waiting to put back the name path, or
    None. Such a name is still on record in Sonarr or Radarr for the old
    video until they scan again, so nothing else may take it meanwhile.
    """
    from app.database.models import RenamedSidecar
    folded = path.casefold()
    return next((r for r in
                 db.query(RenamedSidecar).filter(RenamedSidecar.file_id == file_id).all()
                 if r.original_path.casefold() == folded), None)
