#!/usr/bin/env python3
"""
Run a media library through Remuxarr under many settings profiles and report
anything that breaks a rule which should hold whatever the settings are.

This is an exploratory tool, not part of the test suite. It exists because
the decision engine and the worker branch on more settings than a hand-written
expectation table can follow: the first expectation table written for the
generated library went stale in two places within one release cycle, and
neither was a bug. So nothing here says what a file's decision should be.
Each profile is checked against invariants instead:

  1. Every job ends as success, review or skipped, and nothing logs an
     exception. A scan error is expected only on a file ffprobe cannot read.
     A job refused because its output would lose some of the file's own
     tags is an accepted loss, unless one of them is the date the file says
     it was made, which a job writes back, or the job wrote an MP4 and which
     tags an MP4 would lose was known before it ran: Tags an MP4 Can't Hold
     decides about those, and the refusal is left to stop the rest.
  2. Every output probes, and its video and audio decode without an error.
  3. Every input stream is in the output, dropped by a planned action or
     extracted to a sidecar, and the chapters survive. Every stream kept
     holds what it held: the same packets, or the same decoded frames.
     Losses the project has already decided on are listed separately with
     where that is recorded.
  4. Every kept audio and subtitle track carries the language the plan gave
     it: the Fix target if there is one, otherwise its own tag.
  5. Each extraction adds exactly one sidecar, and an existing sidecar's text
     survives somewhere unless Existing Subtitle Files is Replace.
  6. Nothing outside a processed file and its sidecars changes: files sent to
     review, skipped or excluded keep every byte.
  7. A full rescan afterwards queues nothing for a file that was processed
     or had nothing to do, or whose job failed because its audio cannot be
     copied.
  8. No temp file is left behind, and the source is gone only when the
     container changed.
 26. Every kept video, audio and subtitle track keeps its own tags, its
     title above all. Its language is check 4's, and DURATION and ENCODER
     are the muxer's own. A Matroska track's other tags going in a
     conversion to MP4, which has no place for them, is an accepted loss:
     a conversion is not refused over one, the user's call. The same goes
     after each AC3 Forge add and undo below, against the file before the
     add and leaving out the AC3 an add makes, reported under this number
     too: there any lost tag is a finding, as Forge copies every track into
     the same container.
 27. Every kept video stream keeps its Dolby Vision configuration record,
     field for field. The same goes after each AC3 Forge add and undo and
     each revert below, reported under this number too.
 28. With Convert Dolby Vision Files to MP4 off, a file whose video has a
     Dolby Vision record is not converted to MP4.
 29. Every kept video, audio and subtitle track starts where it did against
     the file's first video stream, to within 2 ms: video and audio at their
     first decoded frame, subtitles at their first packet. The same goes
     after each revert below, reported under this number too.
 30. Every processed file keeps its own tags, as opposed to its streams':
     each name, matched ignoring case, with its value, but for an MP4's
     brand and the name of the program that wrote the file, which muxers
     write for themselves. The date the file says it was made counts as
     kept in the same second in an MP4, which holds whole seconds. A
     conversion to MP4 under Tags an MP4 Can't Hold's drop_tags may lose
     the tags the worker found an MP4 would lose, an accepted loss, and no
     others. The same goes after each AC3 Forge add and undo below, against
     the file before the add, reported under this number too: there any
     lost tag is a finding, as the worker refuses a Forge run that would
     lose one before it replaces the file (check 20).
 31. Every kept track of a Matroska original whose language has a region
     or a script (BCP 47, as mkvmerge reads it: en-GB, zh-Hans) keeps
     exactly that tag, unless the plan gives the track a language.
 32. A Matroska original's chapters survive as mkvextract reads them: every
     edition and its flags, nesting, each name with its language, and the
     default edition's chapters where they started, under their own names.
 33. A Matroska original's tags that checks 26 and 30 cannot see survive:
     those at a level other than 50, those aimed at a chapter, an edition
     or an attachment, and nested ones, in any order.
     For 31 to 33, a job written by FFmpeg loses each of these and an MP4
     holds none but a flat list of chapters, both listed as accepted
     losses; anything else is a finding, and so is any loss in a file
     mkvmerge wrote. After each revert below, reported under these numbers,
     any loss is a finding: a revert writes them all back from its point,
     unless mkvmerge numbers the original's tracks differently from
     ffprobe, where it writes none. After each AC3 Forge add and undo below
     of a Matroska, against the file before the add and leaving out the AC3
     an add makes, reported under these numbers too, any loss is a finding:
     nothing decides one.
 34. A Matroska output is written by mkvmerge exactly when it keeps
     something FFmpeg drops (31 to 33) and nothing stops it: a WebM, tracks
     numbered differently from ffprobe, a kept track's old language code
     mkvmerge reads differently, or a kept text subtitle that is not UTF-8,
     on which mkvmerge exits 1 and the job goes back to FFmpeg. Worked out
     here, not taken from the app.
 35. In a profile whose Keep Subtitle Languages has an entry with a region
     or script (the fixed profiles r01 and r02), a subtitle with that
     region, or a narrower one under it, is kept, and one of the same
     language with no matching region is dropped unless the language is
     listed plainly. One whose file records no BCP 47 language for it is
     kept when an entry is in its language. Forced, answered and retagged
     subtitles are left out. Worked out here.
 36. After a revert of a Matroska original, as mkvmerge -J reads both: the
     track UIDs, the attachments (UID, name, size, type, in any order), the
     segment's title and its UIDs are the original's. FFmpeg gives every
     track and attachment a new UID and makes a film-level TITLE tag the
     title; the revert sets them back. Unless the tracks are numbered
     unalike, as for 31 to 33.
 37. An MP4 made from a Matroska holds the Matroska's show (TITLE at 70),
     season (PART_NUMBER at 60), episode (PART_NUMBER at 50, as the track
     number too, never the season's), release date (DATE_RELEASED at 50)
     and, where FFmpeg writes none, title, under the MP4's own names, from
     the file-level tags in no language. Check 30 counts those as kept
     there. Worked out from mkvextract's tags here.
 38. A chapter named in several languages, in a file FFmpeg wrote, carries
     the name in the first language Keep Audio then Keep Subtitle Languages
     names that it has, or its first name. Worked out here.
 39. After a job that changed a file's path, no subtitle named after it is
     at a name that held one before the job, if that name's language code
     has another form: Sonarr and Radarr recycle a subtitle still at a
     name they linked to the old path (sidecar_names). Its text is check
     5's. The same goes after each revert below that changes the path
     back, reported under this number too.

Every question is answered as the profile's runner choices say, through
the app's own route functions: after the scan and after each queue run,
until none is left. Then:

 16. What the review preview refuses, apply refuses; for an answer it
     accepts, the preview's outcome is what apply did.
 17. A processed file's job plans what its subtitle answers said, and a
     file whose every question was answered is not still waiting.
 18. An applied language is the planned language of its track; an ignored
     one plans none.
 19. After a rescan, nothing answered is asked again.

Then every AC3 Forge candidate is queued through the app's own route
function and the worker runs the Forge jobs:

 20. Every add succeeds, and nothing logs an exception. An add refused over
     the file's own tags is an accepted loss, as in check 1, unless one of
     them is the file's creation date. So is one refused because FFmpeg
     cannot time the film's frames, where it does get them wrong here.
 21. The file gains exactly one AC3 5.1 carrying Forge's marker, after the
     last audio track, and every other stream is as it was, packet for
     packet.
 22. The forged file probes and decodes cleanly.
 23. A full rescan queues nothing for a forged file that had nothing left
     to do before the forge.
 24. With the runner's _forge_undo choice, every add is undone the same
     way, and the file is back to exactly the streams it had before,
     packet for packet.
 25. No Forge temp file or unfinished Forge job is left, and nothing in
     the library changed but the forged files.
Checks 26, 27, 30 and 31 to 33 above run after each add and each undo too.

Then, with revert on, every revert point is restored through the app's own
restore_revert_point (a file check 7 found queued again is skipped, as the
revert route refuses one), and:

  9. A file has a revert point exactly when its job lost a track a point
     can hold: anything but an attachment. With revert off, none has one.
 10. Every restore succeeds, onto the original name and extension, and a
     converted output goes away.
 11. The restored file matches the original stream for stream, in what
     each stream says it is and in what it holds (its packets, or the same
     decoded frames), and an MP4's fast-start layout matches too, as does
     the date the file says it was made, exactly, and every other tag of
     the file's own, as check 30 compares them, with none added.
 12. The restored file probes and decodes cleanly.
 13. The job's other files are back as they were, and nothing else moved.
     A subtitle the revert renamed (check 39) counts at the name the job
     recorded, when that is the other form of its own.
 14. A revert leaves no answer or confirmation stored for the file, and a
     full rescan then decides the restored file exactly as the first scan
     decided the original, before any question was answered: the same
     queue item, plan, review questions and Language Review questions.
 15. The point is spent: no row, no sidecar, no temp file left, and no
     Forge job on the file still marked a success.

A broken rule is a lead, not a verdict. Reproduce it with the real code
before calling it a bug, and turn a real one into a normal test in tests/.

Every profile runs in its own process with its own copy of the library, its
own database, temp folder and recycle folder, all under --out. The app's
DATABASE_PATH, TEMP_DIR and RECYCLE_DIR are pointed there before it is
imported, so a run inside the Remuxarr container leaves the live database,
temp folder and recycle bin alone. Dry run is turned off in the copy, which
is the point: the worker really rewrites the copied files.

Usage (from the repository root, with the FFmpeg the app uses first on PATH):

    tools/testlib/make_test_library.sh /tmp/testlib
    python tools/testlib/explore.py /tmp/testlib
    python tools/testlib/explore.py /tmp/testlib --profile default -j 2
    python tools/testlib/explore.py /tmp/testlib --via-profile --out /tmp/via
    python tools/testlib/explore.py --list-profiles

Exit status: 0 when every check passed, 1 when anything was found, 2 when a
profile could not run at all.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import itertools
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Collection
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_APP = HERE.parent.parent

# Settings every profile gets, whatever else it sets. dry_run_mode defaults
# on, and nothing would be processed with it. scan_paths is filled in per run.
FORCED = {"dry_run_mode": False, "auto_start_jobs": True}

# The settings the profiles vary: every one the decision engine, the job path
# or revert reads that can be set without Sonarr, Radarr or Plex. Left out:
# original_language_audio, which needs an original language from Sonarr or
# Radarr, and max_concurrent_jobs, since jobs here run one at a time.
# Each list starts with the app's default.
VARIED = {
    "prefer_mp4_container":          [True, False],
    "convert_dolby_vision_to_mp4":   [False, True],
    "mp4_lost_tag_handling":         ["leave_file", "drop_tags", "keep_container"],
    "remove_cover_art":              [True, False],
    "add_faststart_to_mp4":          [True, False],
    "fix_undefined_language":        ["always_leave", "always_fix", "always_ask"],
    "fix_undefined_language_audio":  ["always_leave", "always_fix", "always_ask"],
    "keep_default_audio":            [True, False],
    "keep_forced_subtitles":         [True, False],
    "remove_undefined_audio":        ["never", "any_kept", "every_kept"],
    "remove_undefined_subtitles":    ["never", "any_kept", "every_kept"],
    "extract_text_subtitles_to_srt": [True, False],
    "existing_srt_handling":         ["keep_both", "replace", "embedded_first"],
    "image_subtitle_handling":       ["always_ask", "always_keep", "always_remove"],
    "font_attachment_handling":      ["always_ask", "always_keep", "always_remove"],
    "keep_audio_languages":          [["eng"], ["eng", "jpn"], ["fre"]],
    "keep_subtitle_languages":       [["eng"], ["eng", "fre"], ["jpn"]],
    "skip_extras":                   [True, False],
    "revert_enabled":                [True, False],
}

# Choices the runner makes for the user, varied with the settings so every
# setting value meets every answer at least once. Not app settings: they
# are kept out of the settings each profile writes. The first of each is
# the default profile's. See _answer_reviews.
RUNNER_CHOICES = {
    # Every flagged track of a subtitle review (image, styled, encoding)
    # gets this; an answer the app refuses falls back to keep.
    "_subtitle_answer": ["keep", "remove", "extract"],
    # Every audio and subtitle language question: ignore, or this code.
    "_language_answer": ["ignore", "eng", "jpn"],
    # Whether every successful AC3 Forge add is then undone.
    "_forge_undo": [False, True],
}

IMAGE_SUB_CODECS = {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub",
                    "dvb_subtitle", "vobsub", "xsub"}

# Losses the project has decided to accept, keyed by stream kind. Each is
# listed in the report rather than counted as a finding, with where the
# decision is written down.
# A job whose audio cannot be copied fails and leaves the file alone, as
# nothing is re-encoded to get past it.
_UNCOPYABLE_AUDIO = ("audio that cannot be copied is not re-encoded: README.md, "
                     '"Nothing is ever re-encoded"; app/core/worker.py, _explain_failure')

# A job or a Forge run whose output would lose some of the file's own tags
# fails and leaves the file alone, rather than drop them. Not the date the
# file says it was made, which is written back on purpose (_loses_its_date).
# Nor on a file that stays Matroska, which holds any tag: a job on a file with
# titles on its editions, and every scan after, was refused over what mkvmerge
# had dropped, and listed here.
_LOST_TAGS = ("a file's own tags are not dropped: app/core/worker.py, "
              "_lost_tags_error; app/core/probe.py, lost_file_tags")


# AC3 Forge refuses a Matroska that stores its film as an AVI does, where
# FFmpeg cannot work out when the frames are shown. That is read from the file
# once it is picked, so the file is offered all the same (file 70).
_UNTIMED = ("FFmpeg cannot tell when its frames are shown: docs/features.md, AC3 Forge; "
            "app/core/forge.py, add_refusal")


def _loses_its_date(error: str) -> bool:
    """
    Whether a refusal over lost tags (worker.LOST_TAGS) names the file's
    creation date. A job and a Forge run write the date back on purpose
    (ffmpeg.build_ffmpeg_command, forge._creation_time_args), so losing it
    is not the decision _LOST_TAGS records but a finding: a Matroska dated
    to the microsecond was refused that way by every conversion to MP4
    (issue #61).
    """
    lost = error.split("It would lose: ")[-1].rstrip(".")
    return "creation_time" in {name.strip().lower() for name in lost.split(",")}


KNOWN_LOSSES = {
    "attachment": "MP4 cannot hold attachments; app/core/ffmpeg.py, the "
                  "attachment map in build_ffmpeg_command",
    "cover": "an MP4 holds only JPEG, PNG and BMP covers, and a QuickTime file "
             "none; app/core/ffmpeg.py, find_mp4_covers and _prepare_cover_art",
}

# The covers an MP4 output can hold, written out here rather than imported
# so the check does not take its answer from the code it is checking
# (app/core/ffmpeg.py, _MP4_COVER_CODECS). A cover of one of these types
# lost from an MP4 output, other than a QuickTime file, is a finding.
MP4_COVER_CODECS = {"mjpeg", "png", "bmp"}


def _covers_mp4_cannot_hold(expected: list[tuple[str, dict]], info_after: dict) -> int:
    """How many of the covers a job should keep its MP4 output could not."""
    covers = [s for k, s in expected if k == "cover"]
    brand = ((info_after.get("format") or {}).get("tags") or {}).get("major_brand", "")
    if brand.strip() == "qt":
        return len(covers)
    return sum(1 for s in covers if s.get("codec_name") not in MP4_COVER_CODECS)


# ── Profiles ────────────────────────────────────────────────────────────────

def _pairwise_profiles() -> list[dict]:
    """
    A small set of profiles in which every pair of values of any two varied
    settings appears together at least once. Greedy and seeded, so the same
    VARIED gives the same profiles; the coverage is checked, not assumed.
    """
    dims = {**VARIED, **RUNNER_CHOICES}
    keys = list(dims)
    order = {k: i for i, k in enumerate(keys)}

    def pair(a, va, b, vb):
        if order[a] > order[b]:
            a, va, b, vb = b, vb, a, va
        return (a, json.dumps(va), b, json.dumps(vb))

    def pairs_of(row):
        return {pair(a, row[a], b, row[b]) for a, b in itertools.combinations(keys, 2)}

    need = {pair(a, va, b, vb)
            for a, b in itertools.combinations(keys, 2)
            for va in dims[a] for vb in dims[b]}
    everything = set(need)
    rng = random.Random(0)
    rows: list[dict] = []
    while need:
        best = None
        seed_pair = min(need)
        for _ in range(60):
            a, va, b, vb = seed_pair
            row = {k: rng.choice(dims[k]) for k in keys}
            row[a], row[b] = json.loads(va), json.loads(vb)
            for k in rng.sample(keys, len(keys)):
                if k in (a, b):
                    continue
                row[k] = max(dims[k], key=lambda v, k=k: sum(
                    pair(k, v, x, row[x]) in need for x in keys if x != k))
            got = pairs_of(row) & need
            if best is None or len(got) > len(best[1]):
                best = (row, got)
        rows.append(best[0])
        need -= best[1]
    covered = set().union(*(pairs_of(r) for r in rows))
    if not everything <= covered:
        raise SystemExit("pairwise profiles do not cover every pair")
    return rows


# Profiles run as well as the pairwise ones, for a combination pairwise
# cannot reach without growing every profile. r02 is r01 converting to MP4.
# r01 keeps by region (check
# 35): English from Britain and Latin American Spanish, in Matroska, with
# subtitles left in the file so the plan says what each one's fate was.
# Adding a regional value to VARIED instead would rebuild every profile.
FIXED_PROFILES = {
    "r01": {"prefer_mp4_container": False, "extract_text_subtitles_to_srt": False,
            "keep_audio_languages": ["en-GB"], "keep_subtitle_languages": ["en-GB", "es-419"],
            "revert_enabled": True},
    # r02 converts to MP4, which holds no region: two tracks kept for their
    # region come back plain, and a rescan must still keep both (check 7,
    # file 42), and must not drop what the first job kept of a file with no
    # track in the list (file 67). Subtitles extracted, as a kept text
    # subtitle holds a file in Matroska.
    "r02": {"prefer_mp4_container": True, "extract_text_subtitles_to_srt": True,
            "keep_audio_languages": ["en-GB"], "keep_subtitle_languages": ["en-GB", "es-419"],
            "revert_enabled": True},
}


def all_profiles() -> dict[str, dict]:
    profiles = {"default": {}}
    for i, row in enumerate(_pairwise_profiles(), 1):
        profiles[f"p{i:02d}"] = row
    profiles.update(FIXED_PROFILES)
    return profiles


# With --via-profile, what the main settings say where VARIED has no value to
# take. Korean is in no file of the library, so a place that goes by them picks
# other tracks than the run's own settings do.
_MAIN_INSTEAD = {
    "keep_audio_languages": "kor", "keep_subtitle_languages": "kor",
    "undefined_language_value": "kor", "original_language_audio": "original_only",
}


def _through_a_profile(settings: dict, lib: Path) -> dict:
    """
    The same run with its settings in a setting profile for the library
    (app/core/profiles.py), and every one of them something else in the main
    settings. Each place that decides about a file has to go by the profile, so
    the run has to come out as it does without this, file by file.
    """
    from app.core.profiles import PROFILE_SETTINGS
    from app.database.session import DEFAULT_APP_SETTINGS
    own = {key: settings.get(key, DEFAULT_APP_SETTINGS[key]) for key in PROFILE_SETTINGS}
    main = {}
    for key, value in own.items():
        if key in _MAIN_INSTEAD:
            other = _MAIN_INSTEAD[key]
            main[key] = [other] if isinstance(value, list) else other
        else:
            main[key] = next(v for v in VARIED[key] if v != value)
    return {**settings, **main, "profiles": [
        {"id": "p1", "name": "All of them", "paths": [str(lib)], "settings": own}]}


def _check_profile_against_app(settings: dict) -> None:
    """
    update_app_setting stores whatever it is given; only the API checks a
    value. A profile naming a retired setting or value would otherwise run
    as if it meant something, so check it against the app's own schema.
    """
    from app.api.routes.settings import _SCHEMA_BY_KEY
    from app.database.session import DEFAULT_APP_SETTINGS
    for key, value in settings.items():
        if key not in DEFAULT_APP_SETTINGS:
            raise SystemExit(f"profile sets {key!r}, which the app does not have")
        options = (_SCHEMA_BY_KEY.get(key) or {}).get("options")
        if options:
            allowed = [o.get("value", o) if isinstance(o, dict) else o for o in options]
            if value not in allowed:
                raise SystemExit(f"profile sets {key}={value!r}; the app allows {allowed}")


# ── Media helpers ───────────────────────────────────────────────────────────

FFPROBE = os.environ.get("FFPROBE", "ffprobe")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")


def probe(path: str) -> dict | None:
    r = subprocess.run(
        [FFPROBE, "-v", "error", "-show_streams", "-show_chapters",
         "-show_format", "-of", "json", path],
        capture_output=True, text=True)
    if r.returncode != 0:
        return None
    data = json.loads(r.stdout or "{}")
    return data if data.get("streams") else None


def decode_errors(path: str) -> str:
    r = subprocess.run(
        [FFMPEG, "-nostdin", "-v", "error", "-i", path,
         "-map", "0:v?", "-map", "0:a?", "-f", "null", "-"],
        capture_output=True, text=True)
    return r.stderr.strip() or (f"exit {r.returncode}" if r.returncode else "")


def times_go_back(path: str) -> bool:
    """
    Whether FFmpeg, asked to work out when the frames of a file's video are
    shown, gets them in the wrong order. Found by having it do so, not taken
    from the app, so that a file it can time is not excused as one it cannot.
    """
    with tempfile.TemporaryDirectory() as folder:
        copy = os.path.join(folder, "copy.mp4")
        subprocess.run(
            [FFMPEG, "-nostdin", "-v", "error", "-fflags", "+genpts", "-i", path,
             "-map", "0:v:0", "-c", "copy", copy], capture_output=True)
        shown = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
             "frame=pts_time", "-of", "csv=p=0", copy], capture_output=True, text=True).stdout
    times = [float(t) for t in shown.replace(",", "").split() if t != "N/A"]
    return any(later <= earlier for earlier, later in zip(times, times[1:]))


def stream_hashes(path: str, info: dict | None) -> list[str] | None:
    """
    One checksum per stream of what the stream holds, in stream order: its
    packets as they are stored, or an attachment's data. None when they
    cannot all be taken.

    A stream's tags and flags say what it claims to be; this says what it
    is. The two can part: a revert that put one subtitle's text in two
    slots gave every stream the right codec, language and flags, written
    from the manifest, and passed every comparison made on those.

    Packets come from FFmpeg's streamhash muxer, one line per stream, in
    one run. An attachment has no packets, so every one hashes alike there;
    ffprobe hashes the data it carries in their place.
    """
    if info is None:
        return None
    streams = info["streams"]
    r = subprocess.run(
        [FFMPEG, "-nostdin", "-v", "error", "-i", path, "-map", "0", "-c", "copy",
         "-f", "streamhash", "-hash", "md5", "-"],
        capture_output=True, text=True)
    packets: dict[int, str] = {}
    for line in r.stdout.splitlines():
        index, _, rest = line.strip().partition(",")
        _type, _, digest = rest.partition(",")
        if index.isdigit() and digest.startswith("MD5="):
            packets[int(index)] = digest
    if r.returncode != 0 or sorted(packets) != list(range(len(streams))):
        return None
    hashes = [packets[i] for i in range(len(streams))]
    attached = [i for i, st in enumerate(streams) if st.get("codec_type") == "attachment"]
    if attached:
        p = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "stream=index,extradata_hash",
             "-show_data_hash", "md5", "-of", "json", path],
            capture_output=True, text=True)
        try:
            data = {st.get("index"): st.get("extradata_hash")
                    for st in json.loads(p.stdout or "{}").get("streams", [])}
        except ValueError:
            return None
        for i in attached:
            if not data.get(streams[i].get("index")):
                return None
            hashes[i] = "data " + data[streams[i]["index"]]
    return hashes


def unlabelled_bluray(path: str, info: dict | None) -> Counter:
    """
    The Blu-ray tracks in a TS that FFmpeg shows as data of no known kind, as
    a job of an earlier version left them, by what they are (check 43). Told by
    the first packet: a PGS segment gives its own length, and LPCM comes in
    frames of one size that each start with it. Worked out here, not taken from
    app/core/unlabelled_tracks.py, which the check is of.
    """
    found: Counter = Counter()
    if (info or {}).get("format", {}).get("format_name") != "mpegts":
        return found
    for s in info["streams"]:
        if s.get("codec_name") != "bin_data":
            continue
        data = subprocess.run(
            [FFMPEG, "-v", "error", "-nostdin", "-i", path, "-map", f"0:{s['index']}", "-c", "copy",
             "-frames:d", "1", "-f", "data", "-"], capture_output=True).stdout
        if data[:1] == b"\x16" and int.from_bytes(data[1:3], "big") == len(data) - 3:
            found["PGS"] += 1
        elif len(data) > 4 and len(data) % (int.from_bytes(data[:2], "big") + 4) == 0:
            found["LPCM"] += 1
    return found


def encrypted(path: str) -> bool:
    """Whether an MP4 says of a track how it is encrypted (check 44). Looked for
    in all of its bytes, not taken from app/core/encrypted.py, which the check is of."""
    data = Path(path).read_bytes()
    return data[4:8] == b"ftyp" and b"sinf" in data and b"schm" in data


def decoded_hash(path: str, index: int) -> str | None:
    """A checksum of one video or audio stream's decoded frames."""
    r = subprocess.run(
        [FFMPEG, "-nostdin", "-v", "error", "-i", path, "-map", f"0:{index}",
         "-f", "md5", "-"],
        capture_output=True, text=True)
    line = r.stdout.strip()
    return line if r.returncode == 0 and line.startswith("MD5=") else None


def content_differences(streams: list[dict], was: list[str], now: list[str],
                        in_place: bool, decoded=None) -> tuple[list[int], list[int]]:
    """
    Which of a file's earlier streams no longer hold what they held:
    (differing, repackaged), as indices into `streams`, the earlier file's.
    `was` and `now` are stream_hashes() of the earlier and the later file.

    in_place says the two files list the same streams in the same order, so
    each is compared with the one in its position. Otherwise the layouts
    differ in some way a signature check has already judged (a Matroska
    cover that came back after the other attachments, or a finding of its
    own), and
    all that is asked is that what each earlier stream held is still
    somewhere in the later file.

    decoded(index) gives the two files' decoded checksums for a stream, and
    is asked only in place, about a video or audio stream whose packets
    differ. Equal, the stream is repackaged rather than differing: it
    decodes to the same frames. Seen with H.264 that a job moved from
    MPEG-TS to MP4 and a revert moved back (the generated library's files
    19 and 20): every NAL unit was the same, but going back to MPEG-TS
    FFmpeg writes start codes of its own lengths, four bytes on a packet's
    first unit and on a parameter set and three on the rest (count_or_copy
    in libavcodec/bsf/h264_mp4toannexb.c, FFmpeg 8.1).
    """
    if not in_place:
        missing = Counter(was) - Counter(now)
        differing = []
        for i, h in enumerate(was):
            if missing[h] > 0:
                missing[h] -= 1
                differing.append(i)
        return differing, []
    differing, repackaged = [], []
    for i, (a, b) in enumerate(zip(was, now)):
        if a == b:
            continue
        if decoded is not None and streams[i].get("codec_type") in ("video", "audio"):
            before, after = decoded(i)
            if before is not None and before == after:
                repackaged.append(i)
                continue
        differing.append(i)
    return differing, repackaged


def _content_finding(streams: list[dict], differing: list[int], in_place: bool,
                     now: str, was: str) -> str:
    names = ", ".join(f"stream {i} ({streams[i].get('codec_type')} "
                      f"{streams[i].get('codec_name')})" for i in differing)
    if in_place:
        return f"{names}: holds different content {now} than {was}"
    return f"{names}: what it held {was} is nowhere in the file {now}"


def kind(stream: dict) -> str | None:
    t = stream.get("codec_type")
    if t == "video":
        return "cover" if (stream.get("disposition") or {}).get("attached_pic") else "video"
    if t == "audio":
        return "audio"
    if t == "subtitle":
        return "image-sub" if stream.get("codec_name") in IMAGE_SUB_CODECS else "text-sub"
    if t == "attachment":
        return "attachment"
    return None     # data streams: an MP4 chapter track, for one


# Check 9. The containers a revert can write an original back into: those
# the app has an FFmpeg muxer for (ffmpeg._CONTAINER_FORMAT), named as
# ffprobe's format_name names them. FLV is not one, so converting one loses
# nothing a revert point could give back.
_REWRITABLE = frozenset({"matroska", "mov", "avi", "mpegts", "asf"})


def _restored_track(stream: dict) -> tuple:
    """What a revert writes back of a track from its revert point: its
    language (none and "und" the same, as FFmpeg writes "und" for none),
    title and flags, with what kind of track it is."""
    # The language from the tags as they are: _track_tags leaves it out,
    # as check 4 judges it.
    language = {k.lower(): v for k, v in (stream.get("tags") or {}).items()}.get("language")
    return (kind(stream), None if language in (None, "", "und") else language,
            _track_tags(stream).get("title") or None,
            tuple(sorted(k for k, v in (stream.get("disposition") or {}).items() if v)))


def restorable_changes(before: dict, after: dict) -> list[str]:
    """
    Check 9: what a revert would put back though the job lost no track, read
    from the two probes rather than taken from the app
    (revert_capture.restorable_changes): the container, and the tracks'
    languages, titles, flags and order. Nothing when a revert cannot write
    the original's container at all, as for a FLV. Faststart is not
    compared, as moving an MP4's index loses nothing.
    """
    out = []
    was = ((before.get("format") or {}).get("format_name") or "").split(",")
    now = ((after.get("format") or {}).get("format_name") or "").split(",")
    if not _REWRITABLE.intersection(was):
        return out
    if was != now:
        out.append(f"the container ({was[0]} to {now[0]})")
    held = ("video", "cover", "audio", "text-sub", "image-sub")
    if ([_restored_track(s) for s in before["streams"] if kind(s) in held]
            != [_restored_track(s) for s in after["streams"] if kind(s) in held]):
        out.append("the tracks' languages, titles, flags or order")
    return out


# Check 26. A track's tags a job is not held to: the language is check 4's,
# and the Matroska muxer writes DURATION and ENCODER for itself.
_TRACK_TAGS_NOT_COMPARED = frozenset({"language", "duration", "encoder"})
_TRACK_TAGS_MP4 = ("MP4 has no place for a Matroska track's own tags beyond its "
                   "title and language, and a conversion is not refused over "
                   "one: the user's call; tools/testlib/README.md, check 26")


def _track_tags(stream: dict) -> dict:
    """A track's own tags by lower-case name. FFmpeg shows an MP4 track's
    title as "name" and a Matroska's as "title": both are "title" here."""
    tags = {k.lower(): v for k, v in (stream.get("tags") or {}).items()}
    if "name" in tags and "title" not in tags:
        tags["title"] = tags.pop("name")
    return {k: v for k, v in tags.items() if k not in _TRACK_TAGS_NOT_COMPARED}


def lost_track_tags(before: dict, after: dict) -> list[str]:
    """The tags of the track `before` that `after` lacks or holds another
    value for, by lower-case name, in order."""
    now = _track_tags(after)
    return sorted(k for k, v in _track_tags(before).items() if now.get(k) != v)


# Check 27. How ffprobe reports a Dolby Vision stream's configuration record,
# from an MP4's dvcC, dvvC or dvwC box or a Matroska's BlockAdditionMapping.
# It is the container's word that a stream is Dolby Vision, beside an MP4's
# sample entry (dvh1, dvhe), which check 11 compares as the codec tag. The
# RPUs ride in the packets, which checks 3, 11, 21 and 24 compare, so a copy
# without the record passes all of them while a player can show Profile 5
# as plain HEVC, in the wrong colours (issue #62).
DOVI_RECORD = "DOVI configuration record"


def dovi_records(info: dict) -> list[dict | None]:
    """Each video stream's Dolby Vision configuration record, in order,
    covers left out; None for a stream without one."""
    return [next((d for d in s.get("side_data_list") or []
                  if d.get("side_data_type") == DOVI_RECORD), None)
            for s in info["streams"] if kind(s) == "video"]


def dovi_difference(before: dict, after: dict, when: str) -> str | None:
    """
    Check 27: the first video stream whose Dolby Vision record `after` does
    not have field for field, said as happening `when`, or None. Streams
    are paired in order; a video count that differs is another check's
    finding, not this one's.
    """
    was, now = dovi_records(before), dovi_records(after)
    if len(was) != len(now):
        return None
    for i, (a, b) in enumerate(zip(was, now)):
        if a == b:
            continue
        if b is None:
            return (f"video {i}: its Dolby Vision record (profile {a.get('dv_profile')}, "
                    f"compatibility {a.get('dv_bl_signal_compatibility_id')}) is gone {when}")
        if a is None:
            return f"video {i}: a Dolby Vision record appeared {when}"
        changed = ", ".join(f"{k} {a.get(k)} -> {b.get(k)}"
                            for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k))
        return f"video {i}: its Dolby Vision record changed {when}: {changed}"
    return None


# Check 29. How far a kept stream may move against the video, in seconds:
# Matroska keeps time in whole milliseconds, so each of two streams there
# can be half of one out. And how much of a file is read to find where
# each stream starts.
START_TOLERANCE = 0.002
START_WINDOW = 30


def stream_starts(path: str) -> dict[int, float] | None:
    """
    Check 29: when each video, audio and subtitle stream of a file starts,
    in seconds, by stream index, from its first START_WINDOW seconds. None
    when ffprobe cannot read it.

    Video and audio start at their first decoded frame, which is what a
    player shows or plays, and which their packets do not always say. The
    first packets of an AVI's MPEG-4 with B-frames carry no time, where
    FFmpeg still gives the first frame one (best_effort_timestamp), and a
    revert that placed the file by the first packet that had one brought
    its video back 80 ms late with every packet's checksum the same. And
    an AAC, AC-3 or E-AC-3 track begins with start-up samples a decoder
    leaves out only when the container says how many there are. Subtitles
    start at their first packet. One ffprobe run reads every stream.
    """
    r = subprocess.run(
        [FFPROBE, "-v", "error", "-read_intervals", f"%+{START_WINDOW}",
         "-show_entries", "stream=index,codec_type:packet=stream_index,pts_time"
         ":frame=stream_index,best_effort_timestamp_time", "-of", "json", path],
        capture_output=True, text=True)
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        return None
    if r.returncode != 0 or not data.get("streams"):
        return None
    types = {s.get("index"): s.get("codec_type") for s in data["streams"]}
    starts: dict[int, float] = {}
    for item in data.get("packets_and_frames") or []:
        index = item.get("stream_index")
        if item.get("type") == "frame" and types.get(index) in ("video", "audio"):
            t = _seconds(item.get("best_effort_timestamp_time"))
        elif item.get("type") == "packet" and types.get(index) == "subtitle":
            t = _seconds(item.get("pts_time"))
        else:
            continue
        if t is not None:
            starts.setdefault(index, t)
    return starts


def _seconds(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _timed(stream: dict) -> str | None:
    """
    The kind check 29 pairs a stream by, or None for one it does not time:
    a cover, a still picture with no place in the playback, known by the
    file name it keeps, which a revert that gave one back as a plain video
    track would leave too.
    """
    k = kind(stream)
    if k == "video" and any(t.lower() == "filename" for t in stream.get("tags") or {}):
        return None
    return k if k in ("video", "audio", "text-sub", "image-sub") else None


def moved_starts(before: list[dict], after: list[dict], was: dict[int, float],
                 now: dict[int, float]) -> tuple[dict | None, list[tuple[dict, dict, float]]]:
    """
    Check 29: (reference, moved). Each stream of `before` that starts
    somewhere else in `after` against the reference, with its stream in
    `after` and how far it moved, in seconds, later positive. The reference
    is the first pair with a start on both sides, video before audio before
    subtitles: the first video stream, in a file that has one. `was` and
    `now` are stream_starts() of the two files.

    Streams are paired by kind and in order, as check 3 pairs them. A kind
    whose count differs is left out, as another check reports that, and so
    is a stream with no start on either side.
    """
    pairs = []
    for k in ("video", "audio", "text-sub", "image-sub"):
        a = [s for s in before if _timed(s) == k]
        b = [s for s in after if _timed(s) == k]
        if len(a) == len(b):
            pairs.extend(zip(a, b))
    timed = [(s, t) for s, t in pairs if s.get("index") in was and t.get("index") in now]
    if not timed:
        return None, []
    ref, ref_now = timed[0]
    base, base_now = was[ref["index"]], now[ref_now["index"]]
    moved = []
    for s, t in timed[1:]:
        shift = (now[t["index"]] - base_now) - (was[s["index"]] - base)
        if abs(shift) > START_TOLERANCE:
            moved.append((s, t, shift))
    return ref, moved


def moved_finding(ref: dict, moved: list[tuple[dict, dict, float]],
                  when: str, was: str) -> str:
    """Check 29's finding for moved_starts(), in whole milliseconds, so that
    one cause in several profiles groups as one line."""
    names = "; ".join(
        f"{s.get('codec_type')} stream {s['index']} ({s.get('codec_name')}) starts "
        f"{abs(shift) * 1000:.0f} ms {'later' if shift > 0 else 'earlier'}"
        for s, _, shift in moved)
    return (f"against {ref.get('codec_type')} stream {ref['index']} "
            f"({ref.get('codec_name')}), {names} {when} than {was}")


# Check 30. A file's own tags no job or revert is held to: an MP4's file
# type box, which check 11 compares as the brand, and the name of the
# program that wrote the file, which every muxer writes for itself.
# Written out here rather than imported (probe.REWRITTEN_TAGS), so the
# check does not take its answer from the code it is checking.
_FILE_TAGS_NOT_COMPARED = frozenset({"major_brand", "minor_version", "compatible_brands",
                                     "encoder", "software"})
_TAGS_DROPPED = ("Tags an MP4 Can't Hold set to convert without them: docs/features.md, "
                 "The file's own tags")


def own_tags(info: dict) -> dict:
    """A file's own tags, as opposed to its streams', by name as the file
    has them, leaving out _FILE_TAGS_NOT_COMPARED."""
    tags = (info.get("format") or {}).get("tags") or {}
    return {k: v for k, v in tags.items() if k.lower() not in _FILE_TAGS_NOT_COMPARED}


def lost_own_tags(before: dict, after: dict, whole_seconds: bool = False,
                  moved: dict | None = None) -> list[str]:
    """
    The own tags of the file `before` that `after` lacks or holds another
    value for, by `before`'s names, in order. Names match ignoring case, as
    a Matroska stores them in capitals and an MP4 in lower case. With
    whole_seconds the date the file says it was made counts as kept in the
    same second, as an MP4 holds it in whole seconds. moved names a tag an
    MP4 holds under its own name (mp4_tag_expectations): kept there. In an
    MP4 nor is one of _FILE_TAGS_NOT_COMPARED lost with its level before it,
    as mkvmerge writes the encoder of an MP4 it was given (MOVIE/ENCODER).

    FFmpeg shows a Matroska's tag in a language under its name as well when
    the file spells out that it is the default for that language (TITLE and
    TITLE-eng). MKVToolNix leaves that out of what it writes, as Matroska
    takes it for granted, so the first is kept where the second is.
    """
    now = {k.lower(): v for k, v in own_tags(after).items()}
    had = {k.lower(): v for k, v in own_tags(before).items()}

    def kept(name: str, value) -> bool:
        if now.get(name) == value:
            return True
        if is_mp4(after) and name.rpartition("/")[2] in _FILE_TAGS_NOT_COMPARED:
            return True
        to = (moved or {}).get((name, value))
        if to is not None and now.get(to[0]) == to[1]:
            return True
        if any(had[k] == now.get(k) == value for k in had if k.startswith(f"{name}-")):
            return True
        return (whole_seconds and name == "creation_time"
                and _to_the_second(value) is not None
                and _to_the_second(value) == _to_the_second(now.get(name)))
    return sorted(k for k, v in own_tags(before).items() if not kept(k.lower(), v))


def _to_the_second(value):
    try:
        return datetime.fromisoformat(value).replace(microsecond=0)
    except (TypeError, ValueError):
        return None


def stored_list(value: str | None) -> list[str] | None:
    """A JSON list of names as the app stores one (MediaFile.mp4_lost_tags),
    or None for none stored or one that does not read as a list."""
    try:
        names = json.loads(value) if value is not None else None
    except ValueError:
        return None
    return names if isinstance(names, list) else None


# ── What only MKVToolNix reads (checks 31 to 33) ────────────────────────────
#
# ffprobe shows a track's old three-letter language and nothing of a BCP 47
# one, the chapters of one edition with one name each, and tags flattened to
# names, so a job could lose a region, an edition or a tag level and pass
# checks 3, 4, 26 and 30. These read the file the way mkvmerge and
# mkvextract do.

MKVMERGE = os.environ.get("MKVMERGE", "mkvmerge")
MKVEXTRACT = os.environ.get("MKVEXTRACT", "mkvextract")
_MKV_ENV = {**os.environ, "LC_ALL": "C.UTF-8"}

# Measured with FFmpeg n8.1.3: a Matroska it writes keeps each track's old
# code and no BCP 47 one, the first edition's top-level chapters with one
# name each (the last, or the TITLE of a tag aimed at the chapter) and no
# chapter language, and no tag at another level. A job puts all of it back
# (mkvtoolnix.put_back_after_job) when it lost any of it but the chapters'
# languages, so those alone are what a job may still lose.
_FFMPEG_MATROSKA = ("FFmpeg writes a Matroska file's chapters with no language "
                    "(measured with n8.1.3), and a job that lost nothing else puts "
                    "nothing back: tools/testlib/README.md, checks 31 to 33")
_MP4_HOLDS_NONE = ("an MP4 holds one list of chapters with one name each and no tag "
                   "levels, and FFmpeg writes no regional language into one: "
                   "docs/mp4-conversion.md, What it loses")
# A revert writes back each track's region and UID, the attachments' UIDs,
# the segment's title and UIDs, the chapters and the tags, from its point,
# but nothing at all when mkvmerge numbers the tracks differently from
# ffprobe, where a UID or a region could land on the wrong track.
_REVERT_UNNUMBERED = ("mkvmerge numbers the original's tracks differently from ffprobe, "
                      "so the revert writes none of these back: docs/reverting.md, "
                      "What MKVToolNix puts back")

# Tags a muxer writes for itself, left out of check 33. mkvmerge's statistics
# say what a track's bitrate and counts were in the Matroska file it wrote, so
# check 26 does not list them as lost to an MP4 either.
_MKV_STATISTICS = frozenset({"BPS", "DURATION", "NUMBER_OF_FRAMES", "NUMBER_OF_BYTES",
                             "ENCODER"})


def _is_mkv_statistic(name: str) -> bool:
    return name in _MKV_STATISTICS or name.startswith("_STATISTICS")


def _mkv_xml(path: str, what: str):
    r = subprocess.run([MKVEXTRACT, path, what, "-"], capture_output=True, text=True,
                       env=_MKV_ENV)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    import xml.etree.ElementTree as ET
    try:
        return ET.fromstring(r.stdout)
    except ET.ParseError:
        return None


def _chapter_atom(atom) -> dict:
    names = []
    for d in atom.findall("ChapterDisplay"):
        legacy = d.findtext("ChapterLanguage") or "und"
        names.append((d.findtext("ChapterString") or "", legacy,
                      d.findtext("ChapLanguageIETF")))
    return {"start": atom.findtext("ChapterTimeStart"),
            "hidden": atom.findtext("ChapterFlagHidden") == "1",
            "enabled": atom.findtext("ChapterFlagEnabled") != "0",
            "names": names,
            "children": [_chapter_atom(a) for a in atom.findall("ChapterAtom")]}


def matroska_meta(path: str) -> dict | None:
    """
    What MKVToolNix reads that ffprobe does not: each video, audio and
    subtitle track's BCP 47 language in mkvmerge's order (the same order and
    numbering as ffprobe's for every Matroska file of the library), and for
    a Matroska its chapters and its tags. chapters and tags are None for a
    file that is not Matroska, which mkvextract cannot read. None for a file
    mkvmerge does not read at all.
    """
    r = subprocess.run([MKVMERGE, "-J", path], capture_output=True, text=True, env=_MKV_ENV)
    try:
        j = json.loads(r.stdout)
    except ValueError:
        return None
    container = j.get("container") or {}
    if not container.get("recognized"):
        return None
    tracks = [{"id": t["id"], "type": t["type"],
               "ietf": (t.get("properties") or {}).get("language_ietf"),
               "language": (t.get("properties") or {}).get("language")}
              for t in j.get("tracks", [])]
    props = container.get("properties") or {}
    meta = {"tracks": tracks, "chapters": None, "tags": None,
            "writer": props.get("writing_application") or "",
            # Check 36: what a revert sets back that no muxer keeps by
            # itself. Attachments sorted, as a revert may move a cover.
            "identity": {
                "track UIDs": [(t.get("properties") or {}).get("uid") for t in j.get("tracks", [])],
                "attachments": sorted(
                    ((a.get("properties") or {}).get("uid"), a.get("file_name"), a.get("size"),
                     a.get("content_type")) for a in j.get("attachments") or []),
                "title": props.get("title"),
                "segment UIDs": [props.get(k) for k in
                                 ("segment_uid", "previous_segment_uid", "next_segment_uid")]}}
    if container.get("type") != "Matroska":
        return meta
    root = _mkv_xml(path, "chapters")
    meta["chapters"] = [] if root is None else [
        {"default": e.findtext("EditionFlagDefault") == "1",
         "ordered": e.findtext("EditionFlagOrdered") == "1",
         "hidden": e.findtext("EditionFlagHidden") == "1",
         "atoms": [_chapter_atom(a) for a in e.findall("ChapterAtom")]}
        for e in root.findall("EditionEntry")]
    # Only the tags FFmpeg's reading cannot carry: at a level other than
    # 50, aimed at a chapter, an edition or an attachment, or nested. A file
    # tag at level 50 is check 30's and a track's own is check 26's.
    tags = []
    root = _mkv_xml(path, "tags")
    for tag in [] if root is None else root.findall("Tag"):
        targets = tag.find("Targets")
        level = (targets.findtext("TargetTypeValue") if targets is not None else None) or "50"
        aims = sorted({c.tag[:-3].lower() for c in (targets if targets is not None else [])
                       if c.tag.endswith("UID")})
        for simple in tag.findall("Simple"):
            name = simple.findtext("Name") or ""
            if _is_mkv_statistic(name):
                continue
            nested = simple.find("Simple") is not None
            if level != "50" or set(aims) - {"track"} or nested:
                tags.append((level, "+".join(aims) or "file", name,
                             simple.findtext("String"), nested))
    meta["tags"] = sorted(tags, key=repr)
    return meta


def _atoms(atoms, depth=1):
    for a in atoms:
        yield a, depth
        yield from _atoms(a["children"], depth + 1)


def _chapter_shape(chapters: list[dict]) -> dict:
    """Counts of what FFmpeg is known to drop, and the default edition's
    top-level chapters by start, which nothing may move or rename."""
    every = [(a, d) for e in chapters for a, d in _atoms(e["atoms"])]
    main = next((e for e in chapters if e["default"]), chapters[0] if chapters else None)
    return {
        "editions": len(chapters),
        "nested": sum(1 for _, d in every if d > 1),
        "names": sum(len(a["names"]) for a, _ in every),
        "languages": sum(1 for a, _ in every for _, legacy, ietf in a["names"]
                         if (ietf or legacy) not in ("und", None)),
        "flags": sum(1 for e in chapters if e["ordered"] or e["hidden"])
                 + sum(1 for a, _ in every if a["hidden"] or not a["enabled"]),
        "main": [(a["start"], [n for n, _, _ in a["names"]])
                 for a in (main["atoms"] if main else [])],
    }


def chapter_losses(before: list[dict], after: list[dict] | None,
                   tag_titles: frozenset = frozenset()) -> tuple[list[str], list[str]]:
    """
    (losses, findings) between two files' chapters. A loss is something of
    a kind FFmpeg drops (an edition, a nested chapter, a name, a chapter
    language, an edition's or a chapter's flags), or a chapter shown under
    the TITLE of a tag aimed at a chapter (tag_titles), which FFmpeg reads
    as the chapter's name; after None means a file that holds none of that,
    and every such thing is a loss. A finding is anything else: a top-level
    chapter of the default edition gone, moved, or shown under a name the
    original never gave it.
    """
    shape = _chapter_shape(before)
    if after is None:
        now = {"editions": min(shape["editions"], 1), "nested": 0,
               "names": len(shape["main"]), "languages": 0, "flags": 0, "main": None}
    else:
        now = _chapter_shape(after)
    words = {"editions": "chapter edition(s)", "nested": "nested chapter(s)",
             "names": "chapter name(s)", "languages": "chapter language(s)",
             "flags": "edition or chapter flag(s)"}
    losses = [f"{shape[k] - now[k]} {w}" for k, w in words.items() if now[k] < shape[k]]
    findings = [f"{now[k] - shape[k]} {w} appeared" for k, w in words.items()
                if now[k] > shape[k]]
    if now["main"] is not None:
        if [s for s, _ in now["main"]] != [s for s, _ in shape["main"]]:
            findings.append(f"chapters start at {[s for s, _ in now['main']]}, "
                            f"not {[s for s, _ in shape['main']]}")
        else:
            for (start, names), (_, had) in zip(now["main"], shape["main"]):
                strange = [n for n in names if n not in had]
                tagged = [n for n in strange if n in tag_titles]
                if tagged:
                    losses.append(f"the chapter at {start} renamed {tagged} from a tag")
                    strange = [n for n in strange if n not in tag_titles]
                if strange:
                    findings.append(f"the chapter at {start} is named {strange}, "
                                    f"which the original never called it")
    if not losses and not findings and after is not None and not _same_chapters(before, after):
        findings.append("the chapters differ in a way checks 3 and 32 do not name")
    return losses, findings


def _same_chapters(before, after) -> bool:
    """Whether two files' chapters match, a name's BCP 47 language counted
    only where the original has one: mkvmerge adds one beside every old
    code, which says the same thing."""
    def atom_same(a, b):
        if (a["start"], a["hidden"], a["enabled"]) != (b["start"], b["hidden"], b["enabled"]):
            return False
        if len(a["names"]) != len(b["names"]) or len(a["children"]) != len(b["children"]):
            return False
        for (n, legacy, ietf), (m, legacy2, ietf2) in zip(a["names"], b["names"]):
            if n != m or legacy != legacy2 or (ietf is not None and ietf != ietf2):
                return False
        return all(atom_same(x, y) for x, y in zip(a["children"], b["children"]))
    if len(before) != len(after):
        return False
    for e, f in zip(before, after):
        if (e["default"], e["ordered"], e["hidden"]) != (f["default"], f["ordered"], f["hidden"]):
            return False
        if len(e["atoms"]) != len(f["atoms"]):
            return False
        if not all(atom_same(x, y) for x, y in zip(e["atoms"], f["atoms"])):
            return False
    return True


def regional_losses(before: list[dict], after: list[dict],
                    skip: Collection[int] = frozenset()) -> tuple[list[str], list[str]]:
    """
    (losses, findings) between the tracks of a file and the same tracks in
    another, paired in order within each type. A track whose BCP 47
    language has a region or a script (en-GB, zh-Hans) must keep exactly
    that tag. Losing the region is a loss; any other tag in its place is a
    finding. Pairs only when both sides have as many tracks of a type, as
    check 3 owns a missing track. A track in skip (by the original's id)
    is paired but not compared.
    """
    losses, findings = [], []
    for kind_ in ("video", "audio", "subtitles"):
        was = [t for t in before if t["type"] == kind_]
        now = [t for t in after if t["type"] == kind_]
        if len(was) != len(now):
            continue
        for n, (t, u) in enumerate(zip(was, now)):
            tag = t["ietf"] or ""
            if t["id"] in skip or "-" not in tag or u["ietf"] == tag:
                continue
            if u["ietf"] in (None, tag.split("-")[0]):
                losses.append(f"{kind_} {n}'s {tag}")
            else:
                findings.append(f"{kind_} {n} is {u['ietf']}, not {tag}")
    return losses, findings


def tag_losses(before: list, after: list | None) -> tuple[list[str], list[str]]:
    """(losses, findings) for the tags matroska_meta keeps, compared as a
    multiset: FFmpeg reorders a file's tags (file 37), and order says
    nothing a player reads. after None is a file that holds none of them."""
    now = Counter(map(tuple, after or []))
    was = Counter(map(tuple, before))
    losses = [f"tag {name} at level {level} ({aim})"
              for level, aim, name, _, _ in sorted((was - now).elements(), key=repr)]
    findings = [f"tag {name} at level {level} ({aim}) appeared"
                for level, aim, name, _, _ in sorted((now - was).elements(), key=repr)]
    return losses, findings


_TEXT_SUBTITLE_CODECS = {"subrip", "ass", "ssa", "webvtt", "text"}


def _utf8(path: str, index: int) -> bool | None:
    """Whether a text subtitle stream's packets are UTF-8, read as stored
    (mkvextract replaces bytes that are not, so it cannot tell)."""
    r = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-i", path, "-map", f"0:{index}",
                        "-c", "copy", "-f", "data", "-"], capture_output=True)
    if r.returncode != 0:
        return None
    try:
        r.stdout.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def expected_muxer(was: dict, info_before: dict, kept: set[int], retagged: set[int],
                   source: str) -> tuple[bool, str]:
    """
    (whether mkvmerge should have written a Matroska job's output, why),
    worked out here rather than imported (app/core/mkvtoolnix.py), so the
    check does not take its answer from the code it is checking. mkvmerge
    when the output keeps something FFmpeg drops (checks 31 to 33's
    losses) and nothing measured to change under mkvmerge reaches it: a
    WebM, tracks numbered differently from ffprobe, a kept track's old
    language code mkvmerge reads differently, or a kept text subtitle that
    is not UTF-8, on which it exits 1 and the job goes back to FFmpeg.
    """
    gains = []
    if any(t["id"] in kept and t["id"] not in retagged and "-" in (t["ietf"] or "")
           for t in was["tracks"]):
        gains.append("regional languages")
    shape = _chapter_shape(was["chapters"])
    every = [a for e in was["chapters"] for a, _ in _atoms(e["atoms"])]
    if shape["editions"] > 1 or shape["nested"] or shape["flags"] \
            or any(len(a["names"]) > 1 for a in every):
        gains.append("chapters")
    if was["tags"]:
        gains.append("tags at other levels")
    if not gains:
        return False, "FFmpeg drops nothing from it"
    if source.lower().endswith(".webm"):
        return False, "it is a WebM"
    streams = [s for s in info_before["streams"]
               if s.get("codec_type") in ("video", "audio", "subtitle")
               and not (s.get("disposition") or {}).get("attached_pic")]
    names = {"video": "video", "audio": "audio", "subtitles": "subtitle"}
    if [(t["id"], names.get(t["type"])) for t in was["tracks"]] != \
            [(s["index"], s["codec_type"]) for s in streams]:
        return False, "mkvmerge numbers its tracks differently from ffprobe"
    by_index = {s["index"]: s for s in streams}
    for t in was["tracks"]:
        if t["id"] not in kept or t["id"] in retagged:
            continue
        s = by_index[t["id"]]
        if ((s.get("tags") or {}).get("language") or "und") != (t["language"] or "und"):
            return False, f"mkvmerge reads track {t['id']}'s language code differently"
        if s.get("codec_type") == "subtitle" and s.get("codec_name") in _TEXT_SUBTITLE_CODECS \
                and _utf8(source, t["id"]) is False:
            return False, f"track {t['id']} is a text subtitle that is not UTF-8"
    return True, f"mkvmerge keeps its {', '.join(gains)} and nothing stops it"


def mp4_tag_expectations(path: str, own_title: str | None) -> tuple[dict, dict, list]:
    """
    Checks 30 and 37, worked out from mkvextract's tags here, not taken
    from app/core/mkvtoolnix.py: what an MP4 made from a Matroska holds of
    its own file-level tags in no language (TagLanguage und or none), by
    their levels. The show is TITLE at 70; the season PART_NUMBER at 60
    and, with a show or a season, the episode PART_NUMBER at 50, each a
    number, the episode also the track number (none with a season and no
    episode); the date DATE_RELEASED at 50; and the title the file's own
    where a TITLE tag says another, else TITLE at 50.
    Any other tag at 50 that names its level (MOVIE/COMMENT) or is in a
    language (TITLE-eng) is held under the name alone, unless the file has
    another value by that name, its own title included and the show's, which
    has a key of its own, not.
    Returns (MP4 key: value, None for none), and for each source tag held
    under another key, (its name as ffprobe shows it on the source,
    lower-cased, its value): (that key, the value there). Each moved key
    also comes as (level, name, value), for check 33. Last, every other tag
    of the file but _FILE_TAGS_NOT_COMPARED, as (its name as ffprobe would
    show it, its value): ffprobe shows one of several by a name.
    """
    root = _mkv_xml(path, "tags")
    own, named, every = [], [], []
    texts, the_show = [], None
    for tag in [] if root is None else root.findall("Tag"):
        targets = tag.find("Targets")
        aims = {c.tag for c in ([] if targets is None else targets) if c.tag.endswith("UID")}
        # FFmpeg shows a tag aimed at an edition among the file's own.
        if aims <= {"EditionUID"}:
            texts += [(simple, (simple.findtext("Name") or "").lower(),
                       simple.findtext("String") or "") for simple in tag.findall("Simple")]
        if aims:
            continue
        level = (targets.findtext("TargetTypeValue") if targets is not None else None) or "50"
        kind = (targets.findtext("TargetType") if targets is not None else None) or None
        for simple in tag.findall("Simple"):
            value = simple.findtext("String") or ""
            language = simple.findtext("TagLanguage") or "und"
            if language == "und" and value.strip():
                every.append((level, kind, simple.findtext("Name") or "", value))
            if level == "50":
                name = (simple.findtext("Name") or "").lower()
                full = f"{kind}/{name}".lower() if kind else name
                named += [(full, name, value)] if kind else []
                named += [(f"{full}-{language}".lower(), name, value)] if language != "und" else []
            if simple.find("Simple") is not None or not value.strip() or language != "und":
                continue
            own.append((level, kind, simple.findtext("Name") or "", value))
            if the_show is None and (level, simple.findtext("Name")) == ("70", "TITLE"):
                the_show = simple
    said = {"title": {own_title}} if own_title else {}
    for simple, name, value in texts:
        if simple is not the_show:
            said.setdefault(name, set()).add(value)

    def first(level, name, digits=False):
        found = next((o for o in own if o[0] == level and o[2] == name), None)
        return None if found is None or (digits and not found[3].strip().isdigit()) else found

    def shown(o):
        return (f"{o[1]}/{o[2]}" if o[1] else ("track" if o[2] == "PART_NUMBER" else o[2])).lower()

    show, season = first("70", "TITLE"), first("60", "PART_NUMBER", True)
    episode, title = first("50", "PART_NUMBER", True), first("50", "TITLE")
    series = show is not None or season is not None
    pairs = [(show, "show"), (season, "season_number"), (first("50", "DATE_RELEASED"), "date")]
    if title is not None and not own_title:
        pairs.append((title, "title"))
    if series:
        pairs += [(episode, "episode_sort"), (episode, "track")]
    expected, moved = {}, {}
    if own_title and any(name == "title" and value != own_title for _, name, value in texts):
        expected["title"] = own_title
    for o, key in pairs:
        if o is None:
            continue
        value = str(int(o[3])) if key in ("season_number", "episode_sort", "track") else o[3]
        expected[key] = value
        moved.setdefault((shown(o), o[3]), (key, value))
        moved.setdefault((o[0], o[2], o[3]), (key, value))
    if series and episode is None:
        expected["track"] = None
    for full, name, value in named:
        if said[name] == {value}:
            moved.setdefault((full, value), (name, value))
    return expected, moved, [(shown(o), o[3]) for o in every
                             if (shown(o), o[3]) not in moved
                             and o[2].lower() not in _FILE_TAGS_NOT_COMPARED
                             and not _is_mkv_statistic(o[2])]


def chapter_name_problems(was_chapters: list[dict], chapters: list[dict],
                          preferred: list[str], canonical) -> list[str]:
    """
    Check 38, worked out here: each chapter FFmpeg wrote (chapters,
    ffprobe's) whose chapter in the original's default edition, found by
    its start, has names in several languages, carries the first name in
    the first of the preferred languages it has, or its first name. A name
    with no language counts as English, as Matroska reads it.
    """
    main = next((e for e in was_chapters if e["default"]), was_chapters[0] if was_chapters else None)

    def seconds(hms):
        h, m, sec = (hms or "0:0:0").split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)

    atoms = [(seconds(a["start"]), a["names"]) for a in (main["atoms"] if main else [])]
    problems = []
    for n, chapter in enumerate(chapters):
        start = float(chapter.get("start_time") or 0)
        names = next((ns for at, ns in atoms if abs(at - start) < 0.001), [])
        if len(names) < 2:
            continue

        def language(legacy, ietf):
            return canonical((ietf or "").split("-")[0] or
                             (legacy if legacy not in (None, "und") else "") or "eng")
        want = next((name for lang in preferred for name, legacy, ietf in names
                     if language(legacy, ietf) == lang), names[0][0])
        got = (chapter.get("tags") or {}).get("title")
        if got != want:
            problems.append(f"chapter {n} is named {got!r}, not {want!r}, the name in "
                            f"the first language kept of {[nm for nm, _, _ in names]}")
    return problems


def regional_keep_problems(was: dict, info_before: dict, by_stream: dict, cfg: dict,
                           canonical, answers: dict) -> list[str]:
    """
    Check 35, for subtitles: with a regional entry in Keep Subtitle
    Languages (es-419), a subtitle whose BCP 47 language is that entry, or a
    narrower tag under it, is kept (or extracted), and one of the same
    language whose region matches no entry is dropped, unless its language
    is in the list plainly. A subtitle whose file records no BCP 47
    language for it (none, or und) is kept when an entry is in its
    language, as the file does not say where it is from. Worked out here,
    not taken from the app. Forced, answered and retagged tracks, and ones
    of no language, are left out: other rules keep those.
    """
    entries = cfg.get("keep_subtitle_languages") or []
    regions = [e.lower() for e in entries if "-" in e]
    if not regions:
        return []
    plain = {canonical(e) for e in entries if "-" not in e}
    # Stream indexes with an answer of any kind (subtitle, language).
    answered = {int(si) for record in answers.values() if isinstance(record, dict)
                for si in record if str(si).isdigit()}
    streams = {s["index"]: s for s in info_before["streams"]}
    problems = []
    for t in was["tracks"]:
        tag = (t["ietf"] or "").lower()
        s = streams.get(t["id"], {})
        if t["type"] != "subtitles":
            continue
        action = by_stream.get(t["id"])
        # Forced by flag or by title, as the probe reads either.
        forced = ((s.get("disposition") or {}).get("forced")
                  or "forced" in ((s.get("tags") or {}).get("title") or "").lower())
        if (forced or t["id"] in answered
                or (action is not None and action.target_language)):
            continue
        # Read as the probe reads it: these spellings are und.
        raw = ((s.get("tags") or {}).get("language") or "").strip().lower()
        language = "und" if raw in ("", "none", "null", "undefined") else canonical(raw)
        if language == "und":
            continue
        kept = action is None or action.action_type != "drop_track"
        if tag and tag != "und":
            matched = any(tag == r or tag.startswith(r + "-") for r in regions)
        else:
            matched = language in {canonical(r.split("-")[0]) for r in regions}
        if matched and not kept:
            problems.append(f"subtitle {t['id']} ({t['ietf'] or language}) dropped, though "
                            f"Keep Subtitle Languages holds {entries}")
        elif not matched and language not in plain and kept:
            problems.append(f"subtitle {t['id']} ({t['ietf'] or language}) kept, though "
                            f"Keep Subtitle Languages holds {entries}")
    return problems


def numbered_alike(was: dict, info: dict) -> bool:
    """Whether mkvmerge numbers a Matroska file's tracks (was, from
    matroska_meta) as ffprobe numbers its streams (info), cover art and
    attachments aside."""
    names = {"video": "video", "audio": "audio", "subtitles": "subtitle"}
    streams = [(s["index"], s.get("codec_type")) for s in info["streams"]
               if s.get("codec_type") in ("video", "audio", "subtitle")
               and not (s.get("disposition") or {}).get("attached_pic")]
    return [(t["id"], names.get(t["type"])) for t in was["tracks"]] == streams


def _matroska_checks(find, known, rel_source: str, source: str, was: dict, now: dict,
                     why: str | None, kept: set[int] | None, where: str,
                     retagged: Collection[int] = frozenset()) -> None:
    """Checks 31 to 33 between a Matroska original (was) and a file made
    from it (now): each kind of loss FFmpeg is known for is listed with
    why, anything else is a finding (every loss, with why None, and every
    one but the chapters' languages alone in a Matroska a job had FFmpeg
    write). kept is
    the original's tracks the
    file should still hold, by id (None for all of them), and retagged those
    of them the plan gives another language."""
    tracks = [t for t in was["tracks"] if kept is None or t["id"] in kept]
    for check, (losses, findings) in (
            (31, regional_losses(tracks, now["tracks"], retagged)),
            (32, chapter_losses(was["chapters"], now["chapters"], frozenset(
                value for _, aim, name, value, _ in was["tags"]
                if name == "TITLE" and "chapter" in aim.split("+")))),
            (33, tag_losses(was["tags"], now["tags"]))):
        if losses and (why is None or (why == _FFMPEG_MATROSKA and any(
                not loss.endswith(" chapter language(s)") for loss in losses))):
            find(check, source, f"lost {', '.join(losses)} {where}")
        elif losses:
            known.append({"file": rel_source, "lost": ", ".join(losses), "why": why})
        for f in findings:
            find(check, source, f"{f} {where}")


def mp4_items(path: str) -> list[tuple[str, bytes]] | None:
    """
    Check 42: an MP4's own tags as they are in the file, each by its name
    with the bytes of its values, in no order. Read here, not through
    app/core/itunes_tags.py. Left out: the covers, which a job may remove,
    the name of the program that wrote the file, and
    empty room. None for a file that is not an MP4 or has no such list.
    """
    data = Path(path).read_bytes()

    def inside(start: int, end: int):
        while start + 8 <= end:
            size, kind = int.from_bytes(data[start:start + 4], "big"), data[start + 4:start + 8]
            head = 8
            if size == 1:
                size, head = int.from_bytes(data[start + 8:start + 16], "big"), 16
            size = size or end - start
            if size < head or start + size > end:
                return
            yield kind, start + head, start + size
            start += size

    at = (0, len(data))
    for name in (b"moov", b"udta", b"meta", b"ilst"):
        at = next(((a, b) for kind, a, b in inside(*at) if kind == name), None)
        if at is None:
            return None
        if name == b"meta":
            at = (at[0] + 4, at[1])
    found = []
    for kind, start, end in inside(*at):
        if kind in (b"covr", b"\xa9too", b"free"):
            continue
        parts = [(k, data[a:b]) for k, a, b in inside(start, end)]
        name = "".join(v[4:].decode("utf-8", "replace") for k, v in parts if k == b"name")
        found.append((name or kind.decode("latin-1"), b"|".join(v for k, v in parts)))
    return sorted(found)


def lost_items(before: list[tuple[str, bytes]] | None, path: str) -> list[str]:
    """Check 42: the names of the tags in `before` (mp4_items) that the MP4
    at path has another number of, or with other bytes, and of any it has
    besides."""
    was, now = before or [], mp4_items(path) or []
    return sorted({name for name, value in was + now
                   if was.count((name, value)) != now.count((name, value))})


def is_mp4(info: dict) -> bool:
    return "mp4" in ((info.get("format") or {}).get("format_name") or "")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def inventory(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): sha(p)
            for p in sorted(root.rglob("*")) if p.is_file()}


# ── One profile, in its own process ─────────────────────────────────────────

def run_child(spec_path: str) -> None:
    spec = json.loads(Path(spec_path).read_text())
    scratch = Path(spec["scratch"])
    lib = scratch / "library"
    shutil.copytree(spec["library"], lib, symlinks=False)
    (scratch / "recycle").mkdir()

    # Before the app is imported: its settings object reads these once.
    os.environ["REMUXARR_DATABASE_PATH"] = str(scratch / "remuxarr.db")
    os.environ["REMUXARR_TEMP_DIR"] = str(scratch / "tmp")
    os.environ["REMUXARR_RECYCLE_DIR"] = str(scratch / "recycle")
    sys.path.insert(0, spec["app"])

    import asyncio
    import logging

    class Collect(logging.Handler):
        def __init__(self):
            super().__init__(logging.WARNING)
            self.records = []

        def emit(self, record):
            self.records.append({
                "logger": record.name,
                "level": record.levelname,
                "message": record.getMessage()[:500],
                "exception": bool(record.exc_info),
            })

    collect = Collect()
    logging.getLogger().addHandler(collect)
    # The app's own log, to run.log, for reading a finding back.
    to_log = logging.StreamHandler(sys.stderr)
    to_log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(to_log)
    logging.getLogger().setLevel(logging.INFO)

    from app.config import settings as app_paths
    for name, want in (("DATABASE_PATH", scratch / "remuxarr.db"),
                       ("TEMP_DIR", scratch / "tmp"),
                       ("RECYCLE_DIR", scratch / "recycle")):
        if Path(getattr(app_paths, name)) != want:
            raise SystemExit(f"{name} is {getattr(app_paths, name)}, not the scratch copy")

    from app.api.ws_manager import ws_manager
    from app.core import scanner, worker
    from app.core.langcodes import canonical
    from app.database import session as S
    from app.database.models import MediaFile, PlannedAction, QueueItem

    app_settings = {k: v for k, v in spec["settings"].items() if k not in RUNNER_CHOICES}
    choices = {k: spec["settings"].get(k, v[0]) for k, v in RUNNER_CHOICES.items()}
    settings = {**FORCED, **app_settings, "scan_paths": [str(lib)]}
    _check_profile_against_app(app_settings)
    if spec["via_profile"]:
        settings = _through_a_profile(settings, lib)

    before = inventory(lib)
    probes_before = {rel: probe(str(lib / rel)) for rel in before}
    # For check 11: what each stream holds, before any job.
    hashes_before = {rel: stream_hashes(str(lib / rel), info)
                     for rel, info in probes_before.items()}
    # For check 11: whether each MP4 starts with its moov, before any job.
    from app.core.probe import is_faststart_mp4
    faststart_before = {r: is_faststart_mp4(str(lib / r)) for r, info in probes_before.items()
                        if info is not None and is_mp4(info)}
    # For check 29: where each stream of an original starts, read from the
    # library the run was given while its checksum says it is the same file,
    # as a job or a revert can have replaced the copy here. Once per file,
    # and only for a file a job or a revert touched.
    original_starts: dict[str, dict | None] = {}

    def starts_before(path: str) -> dict[int, float] | None:
        if path not in original_starts:
            given = Path(spec["library"]) / path
            same = given.is_file() and sha(given) == before.get(path)
            original_starts[path] = stream_starts(str(given)) if same else None
        return original_starts[path]

    # For checks 31 to 33: what MKVToolNix reads of each Matroska original,
    # taken the same way. None for an original that is not Matroska.
    original_meta: dict[str, dict | None] = {}

    def meta_before(path: str) -> dict | None:
        if path not in original_meta:
            given = Path(spec["library"]) / path
            same = given.is_file() and sha(given) == before.get(path)
            meta = matroska_meta(str(given)) if same else None
            original_meta[path] = meta if meta and meta["chapters"] is not None else None
        return original_meta[path]

    S.init_db()
    timings = {}
    with S.SessionLocal() as db:
        if spec["via_profile"]:     # as a person saves one, checks and all
            from app.api.routes.settings import update_bulk
            update_bulk(settings, db)
        else:
            for key, value in settings.items():
                S.update_app_setting(db, key, value)
        t = time.monotonic()
        scan = scanner.scan_library(db, [str(lib)], force_probe=True)
        timings["scan"] = round(time.monotonic() - t, 2)
        source_of = {m.id: m.path for m in db.query(MediaFile)}
        # For check 14, before any question is answered.
        first_scan = {m.id: _scan_outcome(db, m.id) for m in db.query(MediaFile)}

    async def drain():
        loop = asyncio.get_running_loop()
        ran = 0
        while (job_id := await loop.run_in_executor(None, worker._claim_next)) is not None:
            await worker._run_and_broadcast(job_id, ws_manager, loop)
            ran += 1
        return ran

    findings: list[dict] = []
    known: list[dict] = []
    files: list[dict] = []

    def rel(path: str) -> str:
        try:
            return Path(path).relative_to(lib).as_posix()
        except ValueError:
            return path

    def find(check: int, path: str, detail: str):
        # FFmpeg's messages carry addresses that differ every run; without
        # them, one cause in several profiles groups as one line.
        detail = re.sub(r" @ 0x[0-9a-f]+", "", detail)
        findings.append({"check": check, "file": rel(path), "detail": detail})

    # Every question the scan raised answered, then the queue, then any new
    # question (a job can raise one, as an undecodable subtitle does) and
    # the queue again, until none comes up. Answered before the first run,
    # as a user can: a question answered after its file's job starts a
    # second job on the processed file, which the per-job checks below are
    # not built to judge (a file with two is marked in summary.json).
    t = time.monotonic()
    answered: dict[int, dict] = {}
    _answer_reviews(S, choices, answered, find, canonical)
    ran = asyncio.run(drain())
    for _ in range(4):
        if not _answer_reviews(S, choices, answered, find, canonical):
            break
        ran += asyncio.run(drain())
    timings["jobs"] = round(time.monotonic() - t, 2)

    after = inventory(lib)

    # 1. Outcomes.
    unreadable = sum(1 for r in before if probes_before[r] is None
                     and (lib / r).suffix.lower() in _MEDIA_SUFFIXES)
    if scan.errors > unreadable:
        find(1, str(lib), f"{scan.errors} scan error(s), but only {unreadable} "
                          "file(s) that ffprobe itself cannot read")
    for rec in collect.records:
        if rec["exception"]:
            find(1, "", f"exception logged by {rec['logger']}: {rec['message']}")

    allowed_changes: set[str] = set()
    with S.SessionLocal() as db:
        cfg = S.get_app_settings(db)
        if spec["via_profile"]:     # what the library goes by, for the checks
            cfg.update(settings["profiles"][0]["settings"])
        for media in db.query(MediaFile).order_by(MediaFile.id):
            source = source_of.get(media.id, media.path)
            jobs = db.query(QueueItem).filter(QueueItem.file_id == media.id) \
                     .order_by(QueueItem.id).all()
            entry = {"id": media.id, "file": rel(source), "status": media.status,
                     "jobs": [j.status for j in jobs]}
            if media.id in answered:
                entry["answered"] = answered[media.id]
            entry["first_scan"] = first_scan.get(media.id)
            files.append(entry)
            for j in jobs:
                if j.status in ("success", "manual_review", "skipped"):
                    continue
                error = j.error_message or j.reason or ""
                taken = _refused_name(error)
                if (j.status == "failed" and taken
                        and rel(str(Path(source).parent / taken)) in before):
                    known.append({"file": rel(source), "lost": "job refused",
                                  "why": f"{taken} already existed: app/core/worker.py, "
                                         "_output_name_taken"})
                    entry["refused"] = True
                    continue
                if j.status == "failed" and error.startswith(worker.UNCOPYABLE_AUDIO):
                    known.append({"file": rel(source), "lost": "job refused",
                                  "why": _UNCOPYABLE_AUDIO})
                    entry["refused"] = True
                    entry["uncopyable_audio"] = True
                    continue
                if (j.status == "failed" and error.startswith(worker.LOST_TAGS)
                        and not _loses_its_date(error)):
                    lost = error.split("It would lose: ")[-1]
                    # Known before the job, the tags an MP4 would lose are
                    # for Tags an MP4 Can't Hold to decide on, and a job
                    # writing an MP4 is not refused over them; the refusal
                    # stops only what could not be known beforehand.
                    foreseen = stored_list(media.mp4_lost_tags)
                    wrote_mp4 = (is_mp4(probes_before.get(rel(source)) or {}) or any(
                        a.action_type == "change_container" for a in
                        db.query(PlannedAction).filter(PlannedAction.queue_item_id == j.id)))
                    if foreseen is not None and wrote_mp4:
                        find(1, source, f"job refused over its own tags ({lost.rstrip('.')}), "
                                        "though which tags an MP4 would lose was known "
                                        f"before it ran: {', '.join(foreseen) or 'none'}")
                        continue
                    if not wrote_mp4 and media.container == "mkv":
                        find(1, source, f"job refused over its own tags ({lost.rstrip('.')}), "
                                        "though a Matroska can hold them")
                        continue
                    known.append({"file": rel(source), "lost": "job refused",
                                  "why": f"{_LOST_TAGS} ({lost})"})
                    entry["refused"] = True
                    continue
                find(1, source, f"job {j.status}: {error[:300]}")
            done = [j for j in jobs if j.status == "success"]
            if not done:
                continue
            job = done[-1]
            # A question raised by a job and answered after it starts a
            # second job on the processed file. The checks below judge one
            # job against the original, so they leave such a file out.
            several = len(done) > 1
            if several:
                entry["several_jobs"] = len(done)
            actions = db.query(PlannedAction).filter(PlannedAction.queue_item_id == job.id) \
                        .order_by(PlannedAction.order).all()
            entry["output"] = rel(media.path)
            entry["actions"] = [f"{a.action_type}:{a.stream_index}" for a in actions]
            entry["source"] = source
            entry["plan"] = _plan_of(actions)
            # For check 30, as the worker stored it when it took the job.
            entry["mp4_lost_tags"] = stored_list(media.mp4_lost_tags)
            _check_processed(find, known, lib, source, media.path, actions,
                             probes_before.get(rel(source)), before, after,
                             cfg, canonical, allowed_changes, entry, several,
                             hashes_before.get(rel(source)),
                             Path(spec["library"]) / rel(source), starts_before,
                             meta_before)
            if not several:
                _check_answers_carried_out(find, source, actions, entry.get("answered"),
                                           canonical, probes_before.get(rel(source)))
        _check_answered_left_review(find, db, files, source_of)

    # 6. Nothing else changed.
    for path in sorted(set(before) | set(after)):
        if path in allowed_changes:
            continue
        if before.get(path) != after.get(path):
            what = ("appeared" if path not in before else
                    "disappeared" if path not in after else "changed")
            find(6, str(lib / path), f"{what}, outside any processed file")

    # 8. Temp files: one line per folder, the names in the result file.
    tmp = scratch / "tmp"
    temp_left = {"temp folder": sorted(p.name for p in tmp.rglob("*") if p.is_file())
                 if tmp.exists() else []}
    for p in sorted(lib.rglob("*.remuxarr_tmp")):
        temp_left.setdefault(p.parent.relative_to(lib).as_posix() or ".", []).append(p.name)
    for where, names in temp_left.items():
        if names:
            find(8, where, f"{len(names)} temp file(s) left behind")

    # 7. A full rescan queues nothing for a file that was processed or had
    # nothing to do. A failed job is left out: a full scan decides every
    # file again, so it queues a failed one again, which is how it is
    # retried. Except a job that failed because its audio cannot be copied:
    # it would only fail again, so a scan holds the file back
    # (scanner._held_back).
    settled = {e["id"] for e in files
               if e["jobs"] and (e["jobs"][-1] in ("success", "skipped")
                                 or e.get("uncopyable_audio"))}
    with S.SessionLocal() as db:
        known_jobs = {q.id for q in db.query(QueueItem)}
        rescan = scanner.scan_library(db, [str(lib)], force_probe=True)
        for q in db.query(QueueItem).filter(QueueItem.status == "pending"):
            if q.id not in known_jobs and q.file_id in settled:
                media = db.get(MediaFile, q.file_id)
                find(7, media.path, f"queued again by a rescan: {q.reason or ''}")
        # 19. Answers stick: the rescan asks nothing already answered.
        _check_answers_stick(find, db, files, source_of)

    forge = _forge_round_trips(find, known, lib, scratch, files, rel, collect,
                               choices["_forge_undo"])

    reverts = _revert_round_trips(
        find, known, lib, scratch, cfg, files, before, probes_before,
        faststart_before, rel, collect, hashes_before, Path(spec["library"]),
        starts_before, meta_before,
    )

    result = {
        "profile": spec["name"], "settings": spec["settings"],
        "reverts": reverts,
        "forge": forge,
        "scan": {k: getattr(scan, k) for k in ("total", "queued", "manual_review",
                                                "skipped", "errors", "excluded")},
        "rescan_queued": rescan.queued, "jobs_run": ran, "timings": timings,
        "findings": findings, "known_losses": known,
        "temp_left": {k: v for k, v in temp_left.items() if v},
        "choices": choices,
        "several_jobs": [e["file"] for e in files if e.get("several_jobs")],
        "repackaged": [{"file": e["file"], "by": by, "streams": streams}
                       for e in files for by, streams in (e.get("repackaged") or {}).items()],
        "files": [{k: v for k, v in e.items() if k not in ("id", "source", "plan", "touched")}
                  for e in files],
        "logged_errors": [r for r in collect.records
                          if r["level"] in ("ERROR", "CRITICAL") and not r["exception"]],
    }
    Path(spec["result"]).write_text(json.dumps(result, indent=1))


# ── AC3 Forge (checks 20 to 25) ──────────────────────────────────────────────

def _forge_round_trips(find, known, lib, scratch, files, rel, collect, undo: bool) -> dict:
    """
    Queue every Forge candidate through the app's own route function, run
    the Forge jobs through the worker, and check the result (20 to 23, and
    26, 27, 30 and 31 to 33); with `undo`, undo every add the same way and
    check that (24, and the same five). Then 25.
    Returns counts for summary.json.
    """
    import asyncio

    from fastapi import HTTPException

    from app.api.routes.forge import QueueForgeRequest, add_to_queue, undo_job
    from app.api.ws_manager import ws_manager
    from app.core import scanner, worker
    from app.core.forge import FORGE_AC3_HANDLER_NAME, get_candidates
    from app.database import session as S
    from app.database.models import Ac3ForgeJob, MediaFile, QueueItem

    async def run_forge_jobs():
        while await worker._process_next_forge(ws_manager):
            pass

    first_record = len(collect.records)
    untouched_before = inventory(lib)
    added: dict[int, dict] = {}
    with S.SessionLocal() as db:
        for item in get_candidates(db, limit=10000)["items"]:
            media = db.get(MediaFile, item["id"])
            pre = probe(media.path)
            pre_holds = stream_hashes(media.path, pre)
            pre_meta = matroska_meta(media.path)
            try:
                job = add_to_queue(QueueForgeRequest(file_id=media.id), db)
            except HTTPException as exc:
                if "at the right times" in str(exc.detail) and times_go_back(media.path):
                    known.append({"file": rel(media.path), "lost": "Forge add refused",
                                  "why": _UNTIMED})
                else:
                    find(20, media.path, f"a Forge candidate was refused: {exc.detail}")
                continue
            added[media.id] = {"job": job["id"], "path": media.path, "pre": pre,
                               "pre_items": mp4_items(media.path) if is_mp4(pre) else None,
                               "pre_holds": pre_holds, "pre_meta": pre_meta}
    asyncio.run(run_forge_jobs())

    forged = []
    with S.SessionLocal() as db:
        for file_id, j in added.items():
            job = db.get(Ac3ForgeJob, j["job"])
            # 20. Every add succeeds.
            if (job.status == "failed" and (job.error_message or "").startswith(worker.LOST_TAGS)
                    and not _loses_its_date(job.error_message) and j["pre_meta"] is None):
                known.append({"file": rel(j["path"]), "lost": "Forge add refused",
                              "why": f"{_LOST_TAGS} "
                                     f"({job.error_message.split('It would lose: ')[-1]})"})
                continue
            if job.status != "success":
                find(20, j["path"], f"Forge add {job.status}: {(job.error_message or '')[:200]}")
                continue
            forged.append(file_id)
            post = probe(j["path"])
            # 22. Readable.
            if post is None:
                find(22, j["path"], "the forged file does not probe")
                continue
            errors = decode_errors(j["path"])
            if errors:
                find(22, j["path"], f"decoding the forged file: {errors[:300]}")
            if j["pre"] is None:
                continue
            # 21. Every stream as it was, plus one marked AC3 5.1 after the
            # last audio track.
            marked = [i for i, st in enumerate(post["streams"])
                      if st.get("codec_name") == "ac3" and st.get("channels") == 6
                      and {k.lower(): v for k, v in (st.get("tags") or {}).items()}
                      .get("handler_name") == FORGE_AC3_HANDLER_NAME]
            if len(marked) != 1:
                find(21, j["path"], f"{len(marked)} AC3 5.1 tracks carry the Forge marker")
                continue
            ac3 = post["streams"][marked[0]]
            audio_before = sum(1 for st in j["pre"]["streams"] if st.get("codec_type") == "audio")
            audio_at = [st["index"] for st in post["streams"]
                        if st.get("codec_type") == "audio"].index(ac3["index"])
            if audio_at != audio_before:
                find(21, j["path"], f"the AC3 is audio track {audio_at}, "
                                    f"not {audio_before} after the last")
            rest = [_signature(st) for i, st in enumerate(post["streams"]) if i != marked[0]]
            was = [_signature(st) for st in j["pre"]["streams"]]
            if rest != was:
                find(21, j["path"], "beside the AC3: " + _first_difference(
                    was, rest, now="after the add", was="before"))
            # The brand stays, but for the compatible brands: the MP4 muxer
            # lists "dby1" there whenever a track is AC3, E-AC3, TrueHD or
            # Dolby Vision (has_dolby, libavformat/movenc.c n8.1.3), so an
            # add brings it. The undo, check 24, takes it away again.
            if (_brand(j["pre"]) or ())[:2] != (_brand(post) or ())[:2]:
                find(21, j["path"], f"brand {_brand(j['pre'])} before the add, "
                                    f"{_brand(post)} after")
            # What each holds too, packet for packet: the add copies them.
            holds = stream_hashes(j["path"], post)
            if j["pre_holds"] is None or holds is None:
                find(21, j["path"], "could not checksum the streams of the file "
                                    f"{'before' if j['pre_holds'] is None else 'after'} the add")
            else:
                differing, _ = content_differences(
                    j["pre"]["streams"], j["pre_holds"],
                    [h for i, h in enumerate(holds) if i != marked[0]], rest == was)
                if differing:
                    find(21, j["path"], "beside the AC3: " + _content_finding(
                        j["pre"]["streams"], differing, rest == was,
                        "after the add", "before"))
            # 27. And its Dolby Vision record, which the add copies with it.
            dovi = dovi_difference(j["pre"], post, "after the add")
            if dovi:
                find(27, j["path"], dovi)
            _forge_tag_checks(find, j, post, marked[0], rest == was, "after the add")
            j["post"] = post

    # 23. A rescan queues nothing for a forged file that had nothing left to
    # do before the forge.
    settled = {e["id"] for e in files
               if e["jobs"] and e["jobs"][-1] in ("success", "skipped")}
    with S.SessionLocal() as db:
        queued = {q.file_id for q in db.query(QueueItem)
                  .filter(QueueItem.status.in_(("pending", "processing")))}
        known_jobs = {q.id for q in db.query(QueueItem)}
        scanner.scan_library(db, [str(lib)], force_probe=True)
        for q in db.query(QueueItem).filter(QueueItem.status == "pending"):
            if (q.id not in known_jobs and q.file_id in forged
                    and q.file_id in settled and q.file_id not in queued):
                find(23, added[q.file_id]["path"],
                     f"queued by a rescan after the forge: {q.reason or ''}")

    # 24. An undo gives back exactly the streams from before the add.
    undone = 0
    if undo and forged:
        with S.SessionLocal() as db:
            for file_id in forged:
                try:
                    undo_job(added[file_id]["job"], db)
                except HTTPException as exc:
                    find(24, added[file_id]["path"], f"the undo was refused: {exc.detail}")
        asyncio.run(run_forge_jobs())
        with S.SessionLocal() as db:
            for file_id in forged:
                j = added[file_id]
                job = db.get(Ac3ForgeJob, j["job"])
                if job.status != "undone":
                    find(24, j["path"], f"Forge undo {job.status}: {(job.error_message or '')[:200]}")
                    continue
                undone += 1
                post = probe(j["path"])
                if post is None:
                    find(24, j["path"], "the undone file does not probe")
                    continue
                errors = decode_errors(j["path"])
                if errors:
                    find(24, j["path"], f"decoding the undone file: {errors[:300]}")
                if j["pre"] is not None:
                    was = [_signature(st) for st in j["pre"]["streams"]]
                    now = [_signature(st) for st in post["streams"]]
                    if now != was:
                        find(24, j["path"], _first_difference(
                            was, now, now="after the undo", was="before the add"))
                    if _brand(j["pre"]) != _brand(post):
                        find(24, j["path"], f"brand {_brand(j['pre'])} before the add, "
                                            f"{_brand(post)} after the undo")
                    dovi = dovi_difference(j["pre"], post, "after the undo")
                    if dovi:
                        find(27, j["path"], dovi)
                    _forge_tag_checks(find, j, post, None, now == was, "after the undo")
                    holds = stream_hashes(j["path"], post)
                    if j["pre_holds"] is None or holds is None:
                        if j["pre_holds"] is not None:   # check 21 said so otherwise
                            find(24, j["path"], "could not checksum the streams of "
                                                "the file after the undo")
                    else:
                        differing, _ = content_differences(
                            j["pre"]["streams"], j["pre_holds"], holds, now == was)
                        if differing:
                            find(24, j["path"], _content_finding(
                                j["pre"]["streams"], differing, now == was,
                                "after the undo", "before the add"))

    # 25. Nothing left over: no Forge temp file, no job still on its way,
    # and nothing in the library changed but the forged files.
    tmp = scratch / "tmp"
    left = [p.name for p in tmp.rglob("*") if p.is_file()] if tmp.exists() else []
    left += [p.name for p in lib.rglob("*.forge_tmp")]
    if left:
        find(25, "temp folder", f"{len(left)} temp file(s) left behind by Forge")
    with S.SessionLocal() as db:
        busy = db.query(Ac3ForgeJob).filter(Ac3ForgeJob.status.in_(
            ("pending", "processing", "undo_pending"))).count()
    if busy:
        find(25, "", f"{busy} Forge job(s) never finished")
    mine = {rel(j["path"]) for j in added.values()}
    now_inventory = inventory(lib)
    for p in sorted(set(untouched_before) | set(now_inventory)):
        if p not in mine and untouched_before.get(p) != now_inventory.get(p):
            find(25, str(lib / p), "changed by AC3 Forge, which only touches the forged file")
    for rec in collect.records[first_record:]:
        if rec["exception"]:
            find(20, "", f"exception logged by {rec['logger']}: {rec['message']}")
    return {"candidates": len(added), "forged": len(forged), "undone": undone}


def _forge_tag_checks(find, j: dict, post: dict, ac3: int | None, paired: bool,
                      where: str) -> None:
    """
    Checks 26, 30, 31 to 33 and 42 between a file before an AC3 Forge add
    (j["pre"], j["pre_meta"], j["pre_items"]) and after the add or its undo (post), ac3
    being the stream the add made (None after an undo). A Forge run copies
    every track into the same container, so nothing here is an accepted
    loss: the worker refuses one that would lose a file's own tag before it
    replaces the file (check 20 lists that), and nothing decides any other.
    Track tags are paired only where checks 21 and 24 found the same
    streams in the same order (paired); otherwise those report it.
    """
    path, pre = j["path"], j["pre"]
    lost = lost_own_tags(pre, post, whole_seconds=is_mp4(post))
    if lost:
        find(30, path, f"lost or changed its own tag(s) {', '.join(lost)} {where}")
    if is_mp4(pre) and (lost := lost_items(j["pre_items"], path)):
        find(42, path, f"its own tag(s) {', '.join(lost)} are not as they were {where}")
    if paired:
        kept = [st for st in post["streams"] if st["index"] != ac3]
        for s, t in zip(pre["streams"], kept):
            lost = lost_track_tags(s, t)
            if lost:
                find(26, path, f"{s.get('codec_type')} stream {s['index']} lost or changed "
                               f"its tag(s) {', '.join(lost)} {where}")
    was = j["pre_meta"]
    if was is None or was["chapters"] is None:
        return
    now = matroska_meta(path)
    if now is None or now["chapters"] is None:
        find(31, path, f"mkvmerge does not read it as Matroska {where}")
        return
    # The AC3 is a track of the file mkvmerge reads too, numbered as
    # ffprobe numbers it (matroska_meta): it is not one of the original's.
    now = {**now, "tracks": [t for t in now["tracks"] if t["id"] != ac3]}
    _matroska_checks(find, [], "", path, was, now, None, None, where)


# ── Review answers (checks 16 to 19) ────────────────────────────────────────

def _language_routes():
    """The audio and subtitle language review's apply and ignore functions."""
    from app.api.routes import audio_language, subtitle_language
    from app.database.models import AudioLanguageFlag, SubtitleLanguageFlag
    out = []
    for kind, router, flag in (("audio", audio_language.router, AudioLanguageFlag),
                               ("subtitle", subtitle_language.router, SubtitleLanguageFlag)):
        ends = {r.path.rsplit("/", 1)[-1]: r.endpoint for r in router.routes
                if "POST" in getattr(r, "methods", ())}
        out.append((kind, flag, ends["apply"], ends["ignore"]))
    return out


def _answer_reviews(S, choices, answered, find, canonical) -> int:
    """
    Answer every question waiting, through the app's own route functions
    called with a session, which is the request path less HTTP. Returns how
    many were answered; a question answered once is not answered again.

    Subtitle reviews go through the preview first and then apply, and the
    two are held to each other (check 16). Language questions get ignore or
    the profile's code.
    """
    from app.api.routes._language_review import ApplyRequest, IgnoreRequest
    from app.api.routes.queue import (
        ReviewApplyRequest, ReviewFileDecision, _flagged_entries,
        apply_review_decisions, preview_review_decisions,
    )
    from app.database.models import QueueItem

    count = 0
    with S.SessionLocal() as db:
        items = db.query(QueueItem).filter(QueueItem.status == "manual_review") \
                  .order_by(QueueItem.id).all()
        for item in items:
            flagged = _flagged_entries(item)
            if not flagged:
                continue
            record = answered.setdefault(item.file_id, {})
            if set(flagged) <= set(record.get("subtitle", {})):
                continue
            path = item.media_file.path
            choice = choices["_subtitle_answer"]
            want = {si: choice for si in flagged}

            def ask(answers):
                body = ReviewApplyRequest(files=[ReviewFileDecision(
                    file_id=item.file_id, answers=answers)])
                return body, preview_review_decisions(body, db)

            body, preview = ask(want)
            if preview["errors"]:
                refused = preview["errors"][0]["error"]
                # 16. What the preview refuses, apply refuses.
                applied = apply_review_decisions(body, db)
                if not applied["errors"]:
                    find(16, path, f"the preview refused {choice} but apply took it: "
                                   f"{refused[:160]}")
                    record["subtitle"] = want
                    count += 1
                    continue
                record.setdefault("refused", []).append(f"{choice}: {refused[:160]}")
                want = {si: "keep" for si in flagged}
                body, preview = ask(want)
                if preview["errors"]:
                    find(16, path, f"the preview refused keep as well: "
                                   f"{preview['errors'][0]['error'][:160]}")
                    continue
            applied = apply_review_decisions(body, db)
            if applied["errors"]:
                find(16, path, f"the preview accepted {sorted(set(want.values()))} but apply "
                               f"refused: {applied['errors'][0]['error'][:160]}")
                continue
            # 16. And for an accepted answer, the preview's outcome is the
            # outcome apply produced.
            said, did = preview["outcomes"][0], applied["outcomes"][0]
            if said["still_in_review"] != (did["status"] == "manual_review") or \
                    said["will_process"] != (did["status"] == "pending"):
                find(16, path, f"the preview said will_process={said['will_process']}, "
                               f"still_in_review={said['still_in_review']}; apply left the "
                               f"file {did['status']}")
            record["subtitle"] = {**record.get("subtitle", {}), **want}
            record["preview"] = said
            count += 1

        language = choices["_language_answer"]
        for kind, flag_model, apply_route, ignore_route in _language_routes():
            by_file: dict[int, list] = {}
            for flag in db.query(flag_model).order_by(flag_model.id):
                by_file.setdefault(flag.file_id, []).append(flag)
            for file_id, flags in by_file.items():
                record = answered.setdefault(file_id, {})
                done = record.setdefault(f"{kind}_language", {})
                new = [f for f in flags if str(f.stream_index) not in done]
                if not new:
                    continue
                for f in new:
                    done[str(f.stream_index)] = language
                if language == "ignore":
                    result = ignore_route(IgnoreRequest(file_ids=[file_id]), db)
                else:
                    result = apply_route(ApplyRequest(flag_ids=[f.id for f in new],
                                                      target_language=language), db)
                errors = result.get("errors") if isinstance(result, dict) else None
                if errors:
                    find(18, str(file_id), f"{kind} language {language} not applied: "
                                           f"{str(errors[0])[:160]}")
                count += 1
    return count


def _check_answers_carried_out(find, source, actions, answers, canonical, original):
    """
    17 and 18: a processed file's job plans what its answers said. Keep
    means neither dropped nor extracted; remove, dropped; extract,
    extracted. An applied language is the planned target of its track,
    unless the track is dropped or already carries it; ignore plans no new
    language.
    """
    if not answers:
        return
    tag = {s["index"]: canonical((s.get("tags") or {}).get("language")) or "und"
           for s in (original or {}).get("streams", [])}
    by_stream = {a.stream_index: a for a in actions if a.stream_index is not None}
    meant = {"keep": None, "remove": "drop_track", "extract": "extract_subtitle"}
    for si, choice in (answers.get("subtitle") or {}).items():
        a = by_stream.get(int(si))
        kind = a.action_type if a is not None else None
        if choice == "keep":
            if kind in ("drop_track", "extract_subtitle"):
                find(17, source, f"stream {si} answered keep, planned {kind}")
        elif kind != meant[choice]:
            find(17, source, f"stream {si} answered {choice}, planned {kind}")
    for kind in ("audio", "subtitle"):
        for si, choice in (answers.get(f"{kind}_language") or {}).items():
            a = by_stream.get(int(si))
            if a is None or a.action_type == "drop_track":
                continue
            if a.action_type == "extract_subtitle":
                # An extracted subtitle's language is its file name's, which
                # the job page shows as "Extract subtitle [lang]"; the row
                # has no column for it.
                m = re.match(r"Extract subtitle \[([a-z]+)\]", a.description or "")
                target = canonical(m.group(1)) if m else None
            else:
                target = canonical(a.target_language) if a.target_language else None
            if choice == "ignore":
                # A two-letter tag written in its three-letter form is not a
                # new language, and neither is "und" for a tag that says
                # "undefined" in words.
                was = tag.get(int(si))
                if target and target != was and {target, was} != {"und", "undefined"}:
                    find(18, source, f"{kind} stream {si} ignored, planned language {target}")
            elif target is None and tag.get(int(si)) == canonical(choice):
                continue
            elif target != canonical(choice):
                find(18, source, f"{kind} stream {si} answered {choice}, planned "
                                 f"language {target}")


def _check_answered_left_review(find, db, files, source_of):
    """17: a file whose every question was answered is not still waiting."""
    from app.api.routes.queue import _flagged_entries
    from app.database.models import QueueItem
    for e in files:
        subtitle = (e.get("answered") or {}).get("subtitle")
        if not subtitle:
            continue
        item = db.query(QueueItem).filter(QueueItem.file_id == e["id"]) \
                 .order_by(QueueItem.id.desc()).first()
        if item is not None and item.status == "manual_review":
            again = set(_flagged_entries(item)) & {int(s) for s in subtitle}
            if again:
                find(17, source_of.get(e["id"], e["file"]),
                     f"still in review for answered stream(s) {sorted(again)}")


def _check_answers_stick(find, db, files, source_of):
    """19: after a rescan, nothing answered is asked again."""
    from app.api.routes.queue import _flagged_entries
    from app.database.models import AudioLanguageFlag, QueueItem, SubtitleLanguageFlag
    for e in files:
        answers = e.get("answered") or {}
        path = source_of.get(e["id"], e["file"])
        subtitle = {int(s) for s in answers.get("subtitle") or {}}
        if subtitle:
            item = db.query(QueueItem).filter(QueueItem.file_id == e["id"]) \
                     .order_by(QueueItem.id.desc()).first()
            if item is not None and item.status == "manual_review":
                again = set(_flagged_entries(item)) & subtitle
                if again:
                    find(19, path, f"a rescan asked again about stream(s) {sorted(again)}")
        for kind, model in (("audio", AudioLanguageFlag), ("subtitle", SubtitleLanguageFlag)):
            asked = {int(s) for s in answers.get(f"{kind}_language") or {}}
            if not asked:
                continue
            again = {f.stream_index for f in db.query(model).filter(model.file_id == e["id"])}
            again &= asked
            if again:
                find(19, path, f"a rescan asked the {kind} language of stream(s) "
                               f"{sorted(again)} again")


def _scan_outcome(db, file_id: int) -> dict:
    """
    What a scan decided for a file and asks of the user (check 14): its
    waiting queue item's status and plan, the subtitles a review asks
    about, and its Language Review questions.
    """
    from app.api.routes.queue import _flagged_entries
    from app.database.models import (AudioLanguageFlag, PlannedAction, QueueItem,
                                     SubtitleLanguageFlag)

    item = (db.query(QueueItem)
            .filter(QueueItem.file_id == file_id,
                    QueueItem.status.in_(["pending", "manual_review"]))
            .order_by(QueueItem.id.desc()).first())
    plan = review = None
    if item is not None:
        plan = _plan_of(db.query(PlannedAction)
                        .filter(PlannedAction.queue_item_id == item.id)
                        .order_by(PlannedAction.order).all())
        # A cover without its stream number, which a revert can change: it
        # gives a Matroska's cover back after the file's other attachments
        # (cover_moved_after_attachments).
        plan = [[kind, of, None if of == "cover" else index, language]
                for kind, of, index, language in plan]
        if item.status == "manual_review":
            review = sorted(_flagged_entries(item))
    return {
        "item": item.status if item else None,
        "plan": plan,
        "review": review,
        "audio questions": sorted(
            f.stream_index for f in db.query(AudioLanguageFlag)
            .filter(AudioLanguageFlag.file_id == file_id)),
        "subtitle questions": sorted(
            f.stream_index for f in db.query(SubtitleLanguageFlag)
            .filter(SubtitleLanguageFlag.file_id == file_id)),
    }


def _plan_of(actions) -> list[list]:
    """A job's planned actions, as check 14 compares them."""
    return [[a.action_type, a.track_type, a.stream_index, a.target_language]
            for a in actions]


def _signature(stream: dict) -> tuple:
    """What a revert promises to put back about one stream (check 11)."""
    tags = {k.lower(): v for k, v in (stream.get("tags") or {}).items()}
    flags = sorted(k for k, v in (stream.get("disposition") or {}).items() if v == 1)
    # FFmpeg reads an MP4 track's title back as "name" (forge._title_args).
    title = tags.get("title") or tags.get("name")
    # The codec tag is the sample entry in an MP4 or QuickTime file and the
    # fourcc in an AVI: the codec name alone does not tell them apart. With
    # the MP4 muxer, a QuickTime file's PCM audio went from "sowt" to "ipcm",
    # which many players cannot play, under the same name, pcm_s16le
    # (PARKED 7).
    return (stream.get("codec_type"), stream.get("codec_name"), tags.get("language"),
            title, tags.get("filename"), tags.get("mimetype"), tuple(flags),
            stream.get("codec_tag_string"))


def _brand(info: dict) -> tuple | None:
    """
    An MP4 or QuickTime file's file type box as FFmpeg reports it: major
    brand, minor version and compatible brands. None for other containers.
    The MP4 muxer wrote a QuickTime file as "isom", so it was no longer a
    QuickTime movie, while every stream could still compare equal
    (PARKED 7).
    """
    if not is_mp4(info):
        return None
    tags = (info.get("format") or {}).get("tags") or {}
    return (tags.get("major_brand"), tags.get("minor_version"),
            tags.get("compatible_brands"))


def _made(info: dict) -> str | None:
    """The date the file says it was made: its own creation_time tag."""
    return ((info.get("format") or {}).get("tags") or {}).get("creation_time")


def _is_matroska_cover(sig: tuple) -> bool:
    return sig[0] == "video" and sig[4] is not None and "attached_pic" in sig[6]


def cover_moved_after_attachments(want: list[tuple], got: list[tuple]) -> bool:
    """
    Whether the only difference between two files' stream signatures is
    that each Matroska cover comes after every other attachment: how a
    revert gives covers back (app/core/ffmpeg.py, restore_layout), attached
    again after the attachments it maps. Worked out from the signatures,
    not from that code. A cover back as a video track keeps no
    attached_pic, so it is not this.
    """
    def attachment(sig):
        return sig[0] == "attachment" or _is_matroska_cover(sig)
    if sorted(want, key=repr) != sorted(got, key=repr):
        return False
    if [w for w in want if not attachment(w)] != [g for g in got if not attachment(g)]:
        return False
    moved = ([w for w in want if w[0] == "attachment"]
             + [w for w in want if _is_matroska_cover(w)])
    return [g for g in got if attachment(g)] == moved


def frames_timed(original: dict, want: list[tuple], got: list[tuple]) -> bool:
    """
    Whether all that differs after a revert is that a Matroska's video, which
    it stored as an AVI does, now has a time for each frame. ffprobe shows
    the AVI's fourcc as such a stream's codec tag, and none for any other of a
    Matroska's. docs/reverting.md has it under What comes back differently.
    """
    if "matroska" not in (original.get("format") or {}).get("format_name", ""):
        return False
    changed = [(a, b) for a, b in zip(want, got) if a != b]
    return len(want) == len(got) and bool(changed) and all(
        a[0] == "video" and a[:-1] == b[:-1] and b[-1] == "[0][0][0][0]" for a, b in changed)


def chapter_track_added(original: dict, restored: dict) -> bool:
    """
    Whether a restored MP4 differs from its original by exactly one stream
    added at the end, a QuickTime chapter track, beside chapters the
    original held only as a Nero chpl atom (library file 49). FFmpeg's MP4
    muxer writes both forms for any file with chapters and has no option
    to leave the track out, so a revert adds it; docs/reverting.md says so
    under What comes back differently. Worked out from the two probes: the
    original has chapters and no such stream, the restored file has one
    more stream than the original, and that last one is the track as
    ffprobe shows it (data, bin_data, a "text" sample entry). Anything
    else added stays a finding.
    """
    def chapter_track(s: dict) -> bool:
        return (s.get("codec_type") == "data" and s.get("codec_name") == "bin_data"
                and s.get("codec_tag_string") == "text")
    was, now = original["streams"], restored["streams"]
    return (is_mp4(original) and is_mp4(restored)
            and bool(original.get("chapters"))
            and not any(chapter_track(s) for s in was)
            and len(now) == len(was) + 1
            and chapter_track(now[-1]))


def _revert_round_trips(find, known, lib, scratch, cfg, files, before,
                        probes_before, faststart_before, rel, collect,
                        hashes_before, pristine, starts_before, meta_before) -> int:
    """
    Phase 2: restore every revert point through the app's own
    restore_revert_point, then check the round trip (checks 9 to 15, and
    27 and 29 again). Returns how many points were restored.
    """
    import asyncio

    from app.api.routes.revert import _ACTIVE_QUEUE_STATES
    from app.core import scanner
    from app.core.probe import is_faststart_mp4
    from app.core.revert_restore import restore_revert_point
    from app.database import session as S
    from app.database.models import Ac3ForgeJob, MediaFile, QueueItem, RevertPoint

    enabled = bool(cfg.get("revert_enabled"))
    by_id = {e["id"]: e for e in files}
    with S.SessionLocal() as db:
        points = [(p.id, p.file_id, p.sidecar_path)
                  for p in db.query(RevertPoint).order_by(RevertPoint.id)]
    with_point = {file_id for _, file_id, _ in points}

    # 9. A point exactly when one should be: when a held track was lost, or
    # the job changed something a revert puts back (restorable_changes).
    # Asked of a file any job succeeded on, however its last one ended: a
    # question answered after the job has the file decided again, and that
    # ends as skipped when nothing is left to do, with the point still due.
    for e in files:
        processed = "success" in e["jobs"]
        has = e["id"] in with_point
        wanted = bool(e.get("lost_tracks") or e.get("lost_attachments") or e.get("restorable"))
        if not enabled:
            if has:
                find(9, e["file"], "a revert point was recorded with revert off")
        elif processed and "lost_tracks" in e and wanted != has:
            why = _point_unavailable(collect, e["source"]) if wanted else None
            if why:
                known.append({"file": e["file"], "lost": "no revert point",
                              "why": f"capture reported it unavailable ({why}); "
                                     "app/core/revert_capture.py, Two kinds of "
                                     "\"no revert point\""})
            else:
                find(9, e["file"],
                     "a track was lost but no revert point was recorded" if e["lost_tracks"] else
                     "an attachment was lost but no revert point was recorded"
                     if e.get("lost_attachments") else
                     f"{', '.join(e['restorable'])} changed but no revert point was recorded"
                     if wanted else
                     "a revert point was recorded though no track was lost and nothing a "
                     "revert puts back changed")
        elif has and not processed:
            find(9, e["file"], f"a revert point for a file no job succeeded on: {e['jobs']}")
    if not points:
        return 0

    pre_revert = inventory(lib)
    first_record = len(collect.records)
    reverted = []
    for point_id, file_id, sidecar in points:
        e = by_id.get(file_id)
        if e is None or "source" not in e:
            continue
        source = e["source"]
        # The revert route refuses a file that is queued, and check 7's
        # rescan can have queued it again; that is reported there.
        with S.SessionLocal() as db:
            queued = db.query(QueueItem).filter(
                QueueItem.file_id == file_id,
                QueueItem.status.in_(_ACTIVE_QUEUE_STATES)).first()
        if queued:
            e["revert_skipped"] = f"queued ({queued.status}), which the revert route refuses"
            continue
        outcome = asyncio.run(restore_revert_point(point_id))

        # 10. The restore succeeds, onto the original name.
        if not outcome.success:
            find(10, source, f"revert failed: {(outcome.error or '')[:300]}")
            continue
        reverted.append(e)
        if outcome.restored_path != source:
            find(10, source, f"restored to {rel(outcome.restored_path)}, not the original name")
        output = str(lib / e["output"])
        if output != source and os.path.exists(output):
            find(10, source, f"the processed {e['output']} is still there after the revert")

        # 39. The revert changed the path back, so no subtitle may be left
        # at a name it held beside the processed file (sidecar_names).
        if output != source and not os.path.exists(output):
            from app.core.sidecar_names import other_form
            prefix = Path(e["output"]).with_suffix("").as_posix() + "."
            for p in sorted(pre_revert):
                if (p.startswith(prefix) and p.endswith(".srt") and (lib / p).exists()
                        and other_form(str(lib / p), output) is not None):
                    find(39, source, f"{Path(p).name} is still at the name it had "
                                     f"beside {Path(output).name} after the revert")

        # 15. The point is spent.
        with S.SessionLocal() as db:
            left = db.query(RevertPoint).filter(RevertPoint.file_id == file_id).count()
        if left:
            find(15, source, f"{left} revert point(s) still recorded after the revert")
        # A point that stores no tracks has no sidecar to leave behind.
        if sidecar is not None and os.path.exists(sidecar):
            find(15, source, "the sidecar is still in the recycle folder")
        # An AC3 forged after processing is not part of the original, so the
        # revert takes it away and settles its job (forge.settle_forge_jobs).
        with S.SessionLocal() as db:
            still = db.query(Ac3ForgeJob).filter(Ac3ForgeJob.file_id == file_id,
                                                 Ac3ForgeJob.status == "success").count()
        if still:
            find(15, source, "a Forge job still says success after the revert")

        restored = outcome.restored_path if os.path.exists(outcome.restored_path or "") else None
        info = probe(restored) if restored else None
        # 12. Readable.
        if info is None:
            find(12, source, "the restored file does not probe")
            continue
        errors = decode_errors(restored)
        if errors:
            find(12, source, f"decoding the restored file: {errors[:300]}")

        # 11. Stream for stream, the original.
        original = probes_before.get(rel(source))
        if original is None:
            continue
        want = [_signature(s) for s in original["streams"]]
        got = [_signature(s) for s in info["streams"]]
        # And what each stream holds. Video or audio whose packets differ
        # is decoded, against the library the run was given: the original
        # here is gone, and that copy is the same file while its checksum
        # says so.
        held = hashes_before.get(rel(source))
        holds = stream_hashes(restored, info)
        # A chapter track the revert added beside Nero chapters is set
        # aside, so every stream the original had is still compared in
        # its place.
        if chapter_track_added(original, info):
            got = got[:-1]
            holds = holds[:-1] if holds is not None else None
            known.append({"file": rel(source),
                          "lost": "a QuickTime chapter track added beside Nero chapters",
                          "why": "docs/reverting.md, What comes back differently"})
        if held is None or holds is None:
            find(11, source, "could not checksum the streams of "
                             f"{'the original' if held is None else 'the restored file'}")
        else:
            kept_copy = pristine / rel(source)

            def decoded(i, kept_copy=kept_copy, source=source, restored=restored):
                if not kept_copy.is_file() or sha(kept_copy) != before.get(rel(source)):
                    return None, None
                return decoded_hash(str(kept_copy), i), decoded_hash(restored, i)

            differing, repackaged = content_differences(
                original["streams"], held, holds, want == got, decoded)
            if differing:
                find(11, source, _content_finding(
                    original["streams"], differing, want == got,
                    "after the revert", "in the original"))
            if repackaged:
                e.setdefault("repackaged", {})["revert"] = repackaged
        if want != got:
            # A Matroska cover is attached again after the file's other
            # attachments, so one that came before a font comes back after
            # it. Back as a video track, it is a finding.
            if cover_moved_after_attachments(want, got):
                known.append({"file": rel(source),
                              "lost": "cover comes back after the other attachments",
                              "why": "docs/reverting.md, What comes back differently"})
            elif frames_timed(original, want, got):
                known.append({"file": rel(source),
                              "lost": "video comes back with a time for each frame",
                              "why": "docs/reverting.md, What comes back differently"})
            else:
                find(11, source, _first_difference(want, got))
        # And what kind of file it is, which can change while every stream
        # stays the same: an MP4 or QuickTime file's brand (_brand).
        if _brand(original) != _brand(info):
            find(11, source, f"brand {_brand(original)} in the original, "
                             f"{_brand(info)} after the revert")
        # The layout too, which can differ from the original's without a
        # stream changing: an MP4's moov before or after
        # its media data.
        was = faststart_before.get(rel(source))
        if was is not None:
            now_fs = is_faststart_mp4(restored)
            if was != now_fs:
                find(11, source, f"fast-start {'on' if was else 'off'} in the original, "
                                 f"{'on' if now_fs else 'off'} after the revert")
        # And the date the file says it was made, exactly: a revert writes
        # back the original's from its point (ffmpeg._format_tag_args), so a
        # Matroska's fraction comes back too, though an MP4 between held
        # only whole seconds.
        made, made_now = _made(original), _made(info)
        if made is not None and made_now != made:
            find(11, source, f"creation date {made} in the original, {made_now} after the revert")
        # And every other tag of the file's own, which a revert writes back
        # from its point too, exactly, and no other: a job that converted
        # the file to MP4 under Tags an MP4 Can't Hold's drop_tags lost the
        # ones an MP4 cannot hold, and the revert is where they come back.
        lost = [t for t in lost_own_tags(original, info) if t.lower() != "creation_time"]
        if lost:
            find(11, source, f"own tag(s) {', '.join(lost)} lost or changed after the revert")
        had = {k.lower() for k in own_tags(original)}
        gained = sorted(k for k in own_tags(info) if k.lower() not in had)
        if gained:
            find(11, source, f"own tag(s) {', '.join(gained)} appeared after the revert")
        # 42. And an MP4's as they are in the file.
        kept_copy = pristine / rel(source)
        if is_mp4(original) and is_mp4(info) and kept_copy.is_file() and (
                lost := lost_items(mp4_items(str(kept_copy)), restored)):
            find(42, source, f"its own tag(s) {', '.join(lost)} are not as they were "
                             "after the revert")
        # 27. And each video stream's Dolby Vision record: its own check
        # rather than part of the signature, so that one number covers it
        # wherever it is lost.
        dovi = dovi_difference(original, info, "after the revert")
        if dovi:
            find(27, source, dovi)
        # 29. And where each stream starts against the video.
        was_at, now_at = starts_before(rel(source)), stream_starts(restored)
        if was_at is None or now_at is None:
            find(29, source, "could not read where the streams of the "
                             f"{'original' if was_at is None else 'restored file'} start")
            was_at = now_at = {}
        ref, moved = moved_starts(original["streams"], info["streams"], was_at, now_at)
        if moved:
            find(29, source, moved_finding(ref, moved, "after the revert",
                                           "in the original"))
        # 31 to 33. And what only MKVToolNix reads of a Matroska original.
        was = meta_before(rel(source))
        if was is not None:
            now = matroska_meta(restored)
            if now is None:
                find(31, source, "mkvmerge cannot read the restored file")
            else:
                # All written back (revert_restore), so any loss is a
                # finding, unless the tracks are numbered unalike.
                why = None if numbered_alike(was, original) else _REVERT_UNNUMBERED
                _matroska_checks(find, known, rel(source), source, was, now,
                                 why, None, "after the revert")
                # 36. And the UIDs and the segment's title, as they were.
                for name, was_value in (was.get("identity") or {}).items():
                    now_value = (now.get("identity") or {}).get(name)
                    if now_value == was_value:
                        continue
                    if why:
                        known.append({"file": rel(source), "lost": name, "why": why})
                    else:
                        find(36, source, f"{name} after the revert are {now_value}, "
                                         f"were {was_value}")

    for rec in collect.records[first_record:]:
        if rec["exception"]:
            find(10, "", f"exception logged by {rec['logger']}: {rec['message']}")

    # 13. Everything else is back as it was. The restored media differs in
    # bytes (check 11 judges it); the job's other paths must match the
    # original library, and nothing else may have moved since the reverts
    # began.
    now = inventory(lib)
    mode = cfg.get("existing_srt_handling")
    mine: set[str] = set()
    # A revert that changed the path renames the subtitles beside it to the
    # other form of their code (check 39). Each is read back here at the
    # name the job recorded for it when that is its other form, so the
    # rules below judge it as the file it is: under embedded_first the file
    # moved aside to Movie.2.en.srt is at Movie.2.eng.srt now, and still
    # "stays moved".
    from app.core.sidecar_names import other_form
    for e in reverted:
        if e["output"] == rel(e["source"]):
            continue
        touched = set(e.get("touched", []))
        prefix = Path(e["output"]).with_suffix("").as_posix() + "."
        for p in [p for p in now if p.startswith(prefix) and p not in touched]:
            back = next((q for q in touched if q not in now and
                         other_form(str(lib / q), e["source"]) == str(lib / p)), None)
            if back is not None:
                now[back] = now.pop(p)
                mine.add(p)
    for e in reverted:
        source_rel = rel(e["source"])
        mine.update(e.get("touched", []))
        if source_rel not in now:
            find(13, e["source"], "the restored file is not at its original path")
        sidecars_before = {p: before[p] for p in e.get("touched", [])
                           if p != source_rel and p in before}
        for p in e.get("touched", []):
            if p == source_rel or before.get(p) == now.get(p):
                continue
            if p in sidecars_before and mode == "replace":
                known.append({"file": source_rel, "lost": f"{Path(p).name} stays replaced",
                              "why": "docs/reverting.md, Extracted subtitle files"})
                continue
            if mode == "embedded_first" and p not in before and \
                    now.get(p) in sidecars_before.values():
                known.append({"file": source_rel, "lost": f"{Path(p).name} stays moved",
                              "why": "docs/reverting.md, Extracted subtitle files"})
                continue
            if mode == "embedded_first" and p in sidecars_before and p not in now and \
                    sidecars_before[p] in now.values():
                continue    # the moved file, counted on its new name above
            what = ("left behind" if p not in before else
                    "missing" if p not in now else "changed")
            find(13, e["source"], f"{Path(p).name} {what} after the revert")
    for p in sorted(set(pre_revert) | set(now)):
        if p not in mine and pre_revert.get(p) != now.get(p):
            find(13, str(lib / p), "changed by a revert of another file")

    tmp = scratch / "tmp"
    if tmp.exists() and any(p.is_file() for p in tmp.rglob("*")):
        find(15, "temp folder", "temp file(s) left behind after the reverts")

    # 14. A revert forgets every answer and confirmation stored for the file
    # (revert_restore._apply), so a rescan decides the restored file as the
    # first scan decided the original, before any question was answered.
    # Files with several jobs included: whatever ran, the revert put back
    # the original that scan was made on.
    with S.SessionLocal() as db:
        for e in reverted:
            media = db.get(MediaFile, e["id"])
            left = [a for a in scanner.ANSWER_COLUMNS + scanner.CONFIRMATION_COLUMNS
                    if getattr(media, a)]
            if left:
                find(14, e["source"], f"the revert left {', '.join(left)} stored")
        # Nothing waits for a restored file before the rescan (the revert
        # route refuses a queued file), so whatever waits after it is the
        # rescan's. Told apart by status, not by id: the rescan deletes the
        # file's stale skipped record (scanner._clear_stale_status_records)
        # and SQLite gives the row it adds the same id when that record was
        # the newest, as it is in a one-file library.
        waiting = {e["id"] for e in reverted if _scan_outcome(db, e["id"])["item"]}
        scanner.scan_library(db, [str(lib)], force_probe=True)
        for e in reverted:
            if e["id"] in waiting:
                find(14, e["source"], "the restored file was queued before the rescan")
                continue
            now, first = _scan_outcome(db, e["id"]), e["first_scan"]
            # Not queued again only where the first scan queued it: a file
            # whose job came from an answer alone was not, and the revert
            # forgot the answer (revert_restore._apply), so the rescan asks
            # again as that scan did. Such files had no revert point until a
            # job that removes no track could make one.
            if now["item"] is None and first["item"] is not None:
                find(14, e["source"], "a rescan did not queue the restored file again")
                continue
            for what in now:
                if now[what] != first[what]:
                    find(14, e["source"], f"a rescan gives {what} {now[what]}, "
                                          f"the first scan gave {first[what]}")
    return len(reverted)


def _point_unavailable(collect, source: str) -> str | None:
    """
    Why capture went ahead without a revert point for `source`, if it said
    so: the UNAVAILABLE case revert_capture documents, which with Require
    Revert Point off lets the job proceed. The reason is cut at its first
    colon-separated detail, so one cause groups as one line.
    """
    marker = f"proceeding without a revert point for {source} \u2014 "
    for rec in collect.records:
        if rec["logger"] == "app.core.revert_capture" and marker in rec["message"]:
            reason = rec["message"].split(marker, 1)[1]
            return re.sub(r" @ 0x[0-9a-f]+", "", reason).splitlines()[0][:160]
    return None


def _first_difference(want: list, got: list, now: str = "after the revert",
                      was: str = "in the original") -> str:
    if len(want) != len(got):
        extra = Counter(g[0] for g in got) - Counter(w[0] for w in want)
        missing = Counter(w[0] for w in want) - Counter(g[0] for g in got)
        what = ", ".join([f"+{n} {k}" for k, n in sorted(extra.items())]
                         + [f"-{n} {k}" for k, n in sorted(missing.items())])
        return f"{len(got)} streams {now}, {len(want)} {was} ({what})"
    for i, (w, g) in enumerate(zip(want, got)):
        if w != g:
            return f"stream {i} is {g}, was {w}"
    return "streams differ"


def _refused_name(error: str) -> str | None:
    """The file named by worker._output_name_taken's refusal, or None."""
    marker = " already exists beside "
    return error.split(marker, 1)[0] if marker in error else None


_MEDIA_SUFFIXES = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".ts", ".m2ts",
                   ".wmv", ".flv", ".webm"}


def _check_processed(find, known, lib, source, output, actions, info_before,
                     before, after, cfg, canonical, allowed_changes, entry, several=False,
                     source_holds=None, kept_copy=None, starts_before=None,
                     meta_before=None):
    out_dir = Path(output).parent
    stem = Path(output).stem
    prefix = f"{out_dir.relative_to(lib).as_posix()}/{stem}." if out_dir != lib else f"{stem}."
    srt_before = {p: h for p, h in before.items() if p.startswith(prefix) and p.endswith(".srt")}
    srt_after = {p: h for p, h in after.items() if p.startswith(prefix) and p.endswith(".srt")}
    touched = {Path(p).relative_to(lib).as_posix() for p in (source, output)}
    touched.update(srt_before, srt_after)
    allowed_changes.update(touched)
    entry["touched"] = sorted(touched)

    by_stream = {a.stream_index: a for a in actions if a.stream_index is not None}
    types = {a.action_type for a in actions}

    # 8. The source goes only when the container changed (by this job).
    if several:
        pass
    elif "change_container" in types:
        if source != output and os.path.exists(source):
            find(8, source, "container changed but the source is still there")
    elif source != output:
        find(8, source, f"no container change, yet the output is {Path(output).name}")

    # 39. The path changed, so a subtitle still at a name it held before
    # (and linked to the source by Sonarr or Radarr) would be recycled at
    # their next scan. Names with no other form (no code, und) are left
    # there by design. Several jobs: the before is the first job's.
    if not several and source != output and not os.path.exists(source):
        from app.core.sidecar_names import other_form
        for p in sorted(srt_before):
            if p in after and other_form(str(lib / p), source) is not None:
                find(39, source, f"{Path(p).name} is still at the name it had "
                                 f"beside {Path(source).name}")
    if not os.path.exists(output):
        find(2, source, f"the output {Path(output).name} does not exist")
        return

    # 2. The output is readable.
    info_after = probe(output)
    if info_after is None:
        find(2, source, f"the output {Path(output).name} does not probe")
        return
    errors = decode_errors(output)
    if errors:
        find(2, source, f"decoding {Path(output).name}: {errors[:300]}")
    if info_before is None:
        return

    # For check 9: did the job lose a stream a revert point holds? A track,
    # or an attachment, which a point holds behind a placeholder track when
    # it is all that was lost. A data stream is an MP4's chapter track,
    # which the muxer writes afresh.
    held = ("video", "cover", "audio", "text-sub", "image-sub")
    was = Counter(kind(s) for s in info_before["streams"])
    now = Counter(kind(s) for s in info_after["streams"])
    entry["lost_tracks"] = any(was[k] > now[k] for k in held)
    entry["lost_attachments"] = was["attachment"] > now["attachment"]
    # And did it change something a revert puts back, losing nothing?
    entry["restorable"] = ([] if entry["lost_tracks"] or entry["lost_attachments"]
                           else restorable_changes(info_before, info_after))

    # 28. Dolby Vision is converted to MP4 only when the user said so,
    # after any number of jobs.
    if (not cfg.get("convert_dolby_vision_to_mp4") and is_mp4(info_after)
            and not is_mp4(info_before)):
        profiles = [r.get("dv_profile") for r in dovi_records(info_before) if r is not None]
        if profiles:
            find(28, source, f"converted to MP4 with Convert Dolby Vision Files to MP4 "
                             f"off, though its video is Dolby Vision (profile "
                             f"{', '.join(map(str, profiles))})")
    # 40. A job leaves no cover beside a video while Remove Cover Art is on,
    # and plans to drop none while it is off.
    if cfg.get("remove_cover_art") and now["cover"] and now["video"]:
        find(40, source, f"still holds {now['cover']} cover(s) with Remove Cover Art on")
    if not cfg.get("remove_cover_art") and any(a.track_type == "cover" for a in actions):
        find(40, source, "a cover planned for removal with Remove Cover Art off")
    # 43. No job takes out a Blu-ray's tracks that a TS holds without a label.
    if kept_copy is not None:
        gone = unlabelled_bluray(str(kept_copy), info_before) - unlabelled_bluray(output, info_after)
        if gone:
            find(43, source, f"{' and '.join(sorted(gone))} without a label went, which no action "
                             "was planned for")
    # 44. No job writes an encrypted file again.
    if kept_copy is not None and encrypted(str(kept_copy)):
        find(44, source, "a job wrote it again, though it is encrypted")
    if several:
        return

    # 3. Every stream accounted for.
    expected: list[tuple[str, dict]] = []
    for s in info_before["streams"]:
        k = kind(s)
        if k is None:
            continue
        a = by_stream.get(s["index"])
        if a is not None and a.action_type in ("drop_track", "extract_subtitle"):
            continue
        expected.append((k, s))
    got = Counter(kind(s) for s in info_after["streams"] if kind(s))
    want = Counter(k for k, _ in expected)
    for k in sorted(set(got) | set(want)):
        missing = want[k] - got[k]
        if missing > 0:
            accepted = missing if k in KNOWN_LOSSES and is_mp4(info_after) else 0
            if k == "cover":
                accepted = min(accepted, _covers_mp4_cannot_hold(expected, info_after))
            if accepted:
                known.append({"file": Path(source).relative_to(lib).as_posix(),
                              "lost": f"{accepted} {k}", "why": KNOWN_LOSSES[k]})
            if missing > accepted:
                find(3, source, f"{missing - accepted} {k} stream(s) lost with no planned action")
        elif missing < 0:
            find(3, source, f"{-missing} {k} stream(s) appeared")
    ch_before = len(info_before.get("chapters") or [])
    ch_after = len(info_after.get("chapters") or [])
    if ch_before != ch_after:
        find(3, source, f"chapters {ch_before} -> {ch_after}")
    _check_kept_content(find, lib, source, output, expected, info_before,
                        info_after, source_holds, kept_copy, before, entry)

    # 4. Languages as planned, matched in order within each kind.
    def lang(s):
        return canonical((s.get("tags") or {}).get("language")) or "und"
    for k in ("audio", "text-sub", "image-sub"):
        planned = []
        for kk, s in expected:
            if kk != k:
                continue
            a = by_stream.get(s["index"])
            target = canonical(a.target_language) if a is not None and a.target_language else None
            planned.append(target or lang(s))
        actual = [lang(s) for s in info_after["streams"] if kind(s) == k]
        if len(planned) == len(actual) and planned != actual:
            find(4, source, f"{k} languages {actual}, planned {planned}")

    # 26. Every kept track keeps its own tags, matched as for check 4. A
    # count that differs is check 3's finding, not another one here.
    for k in ("video", "audio", "text-sub", "image-sub"):
        kept = [s for kk, s in expected if kk == k]
        written = [s for s in info_after["streams"] if kind(s) == k]
        if len(kept) != len(written):
            continue
        for s, t in zip(kept, written):
            lost = lost_track_tags(s, t)
            if not lost:
                continue
            to_mp4 = is_mp4(info_after) and not is_mp4(info_before)
            own = [name for name in lost if not _is_mkv_statistic(name.upper())]
            if "title" in lost or not to_mp4:
                find(26, source, f"{k} stream {s['index']} lost or changed "
                                 f"its tag(s): {', '.join(lost)}")
            elif own:
                known.append({"file": Path(source).relative_to(lib).as_posix(),
                              "lost": f"track tag(s) {', '.join(own)}",
                              "why": _TRACK_TAGS_MP4})

    # 27. Every kept video stream keeps its Dolby Vision record.
    dovi = dovi_difference(info_before, info_after, "after the job")
    if dovi:
        find(27, source, dovi)

    # 29. Every kept stream starts where it did against the video, kept
    # streams paired as for check 3.
    if starts_before is not None:
        was = starts_before(Path(source).relative_to(lib).as_posix())
        now = stream_starts(output)
        if was is None or now is None:
            find(29, source, "could not read where the streams of "
                             f"{'the source' if was is None else Path(output).name} start")
        else:
            ref, moved = moved_starts([s for _, s in expected], info_after["streams"],
                                      was, now)
            if moved:
                find(29, source, moved_finding(ref, moved, f"in {Path(output).name}",
                                               "in the source"))

    # 30. The file keeps its own tags. A conversion to MP4 under Tags an MP4
    # Can't Hold's drop_tags may lose the ones the worker found an MP4 would
    # lose when it took the job, and no others: never the date the file
    # says it was made, which a job writes back, and which an MP4 holds in
    # whole seconds.
    to_mp4 = is_mp4(info_after) and not is_mp4(info_before)
    rel_source = Path(source).relative_to(lib).as_posix()
    was_meta = meta_before(rel_source) if meta_before else None
    expected_tags, moved, rest = ({}, {}, [])
    if to_mp4 and was_meta is not None and kept_copy is not None:
        expected_tags, moved, rest = mp4_tag_expectations(
            str(kept_copy), (was_meta.get("identity") or {}).get("title"))
    lost = lost_own_tags(info_before, info_after, whole_seconds=is_mp4(info_after), moved=moved)
    now_held = {k.lower(): "\n".join(v.splitlines()) for k, v in own_tags(info_after).items()}
    lost += [name for name, value in rest if now_held.get(name) != "\n".join(value.splitlines())
             and name not in {t.lower() for t in lost}]
    allowed = set()
    if to_mp4 and cfg.get("mp4_lost_tag_handling") == "drop_tags":
        allowed = {t.lower() for t in entry.get("mp4_lost_tags") or []} - {"creation_time"}
    dropped = [t for t in lost if t.lower() in allowed]
    if dropped:
        known.append({"file": Path(source).relative_to(lib).as_posix(),
                      "lost": f"own tag(s) {', '.join(dropped)}", "why": _TAGS_DROPPED})
    unexplained = [t for t in lost if t.lower() not in allowed]
    if unexplained:
        find(30, source, f"lost or changed its own tag(s) {', '.join(unexplained)} "
                         f"in {Path(output).name}")

    # 42. An MP4 that stays one has its own tags as they were in the file:
    # ffprobe, which 30 compares by, shows one value of each, and not all.
    if is_mp4(info_before) and is_mp4(info_after) and kept_copy is not None and (
            changed := lost_items(mp4_items(str(kept_copy)), output)):
        find(42, source, f"its own tag(s) {', '.join(changed)} are not in {Path(output).name} "
                         "as they were")

    # 37. An MP4 made from a Matroska holds its show, season, episode,
    # release date and title under the MP4's own names, the episode as the
    # track number too, never the season.
    held = {k.lower(): v for k, v in own_tags(info_after).items()}
    for key, value in expected_tags.items():
        if held.get(key) != value:
            find(37, source, f"{Path(output).name} holds {key}={held.get(key)!r}, "
                             f"not {value!r}, as the original's tags call for")

    # 38. A chapter named in several languages, written by FFmpeg, carries
    # the name in the first language the user keeps.
    if was_meta is not None and was_meta.get("chapters"):
        out_meta = None if is_mp4(info_after) else matroska_meta(output)
        if out_meta is None or not out_meta["writer"].startswith("mkvmerge"):
            preferred = []
            for code in ((cfg.get("keep_audio_languages") or ["eng"])
                         + (cfg.get("keep_subtitle_languages") or ["eng"])):
                lang = canonical(code.split("-")[0])
                if lang not in preferred and lang != "und":
                    preferred.append(lang)
            for problem in chapter_name_problems(was_meta["chapters"],
                                                 info_after.get("chapters") or [],
                                                 preferred, canonical):
                find(38, source, f"{Path(output).name}: {problem}")

    # 31 to 33. What only MKVToolNix reads of a Matroska original: each kept
    # track's regional language, the chapters, and tags at other levels.
    was = was_meta
    if was is not None:
        now = matroska_meta(output)
        if now is None:
            find(31, source, f"mkvmerge cannot read {Path(output).name}")
        else:
            kept = {s["index"] for k, s in expected
                    if k in ("video", "audio", "text-sub", "image-sub")}
            # A track the plan gives a language is check 4's: its tag is
            # meant to change.
            retagged = {a.stream_index for a in actions if getattr(a, "target_language", None)}
            matroska_out = now["chapters"] is not None
            by_mkvmerge = matroska_out and now["writer"].startswith("mkvmerge")
            # What mkvmerge writes, it keeps: a loss there is a finding.
            why = None if by_mkvmerge else (_FFMPEG_MATROSKA if matroska_out else _MP4_HOLDS_NONE)
            # A tag an MP4 holds under its own name, which check 37 checks,
            # is no loss.
            if moved:
                was = {**was, "tags": [t for t in was["tags"] if not (
                    t[1] == "file" and not t[4] and (t[0], t[2], t[3]) in moved)]}
            _matroska_checks(find, known, Path(source).relative_to(lib).as_posix(), source,
                             was, now, why, kept, f"in {Path(output).name}", retagged)
            # 41. Chapters that set the order a file plays in stay Matroska.
            if not matroska_out and any(e["ordered"] for e in was["chapters"]):
                find(41, source, f"{Path(output).name} plays straight through, though the "
                                 "original's chapters set the order it plays in")
            # 34. The tool that wrote a Matroska output is the one it should
            # have been.
            if matroska_out:
                want, because = expected_muxer(was, info_before, kept, retagged,
                                               str(kept_copy or source))
                if by_mkvmerge != want:
                    find(34, source, f"{Path(output).name} was written by "
                                     f"{'mkvmerge' if by_mkvmerge else 'FFmpeg'}, though {because}")
            # 35. A regional keep entry keeps its region and drops the rest.
            for problem in regional_keep_problems(
                    was, info_before, by_stream, cfg, canonical, entry.get("answered") or {}):
                find(35, source, problem)

    # 5. Sidecars.
    extracts = sum(1 for a in actions if a.action_type == "extract_subtitle")
    new_text = Counter(srt_after.values()) - Counter(srt_before.values())
    if sum(new_text.values()) != extracts:
        find(5, source, f"{extracts} extraction(s) planned, "
                        f"{sum(new_text.values())} new sidecar text(s) on disk")
    mode = cfg.get("existing_srt_handling")
    if mode != "replace":
        lost = Counter(srt_before.values()) - Counter(srt_after.values())
        if lost:
            find(5, source, f"{sum(lost.values())} existing sidecar(s) lost under {mode}")
    for p in set(srt_after) - set(srt_before):
        if not (lib / p).stat().st_size:
            find(5, source, f"empty sidecar {Path(p).name}")


def _check_kept_content(find, lib, source, output, expected, info_before,
                        info_after, source_holds, kept_copy, before, entry):
    """
    Check 3's second half: every stream the job kept holds what it held.

    Kept streams are paired with the output's as check 3 counts them, by
    kind and in order, which is how build_ffmpeg_command writes them. A
    kind whose count is off has been reported, or accepted, just above, and
    is left out: its positions say nothing.

    A job copies what it keeps, so packets are compared first. Where video
    or audio differs, both are decoded, the source from the library the
    run was given, as the job may have removed its own. The same frames
    pass, and the stream is listed as repackaged. MPEG-TS into MP4 does
    this (the generated library's files 19 and 20): the MP4 muxer stores
    H.264 with length prefixes where MPEG-TS has start codes
    (ff_nal_parse_units, from mov_write_packet), and AAC without its ADTS
    headers (aac_adtstoasc, added by mov_check_bitstream; both in
    libavformat/movenc.c, FFmpeg 8.1). Anything else is a finding: nothing
    in the pipeline re-encodes.

    Subtitles, covers and attachments must match as stored: the pipeline
    never converts a subtitle it keeps (a kept subtitle holds a file out of
    MP4; decision.py, at subs_block_mp4).
    """
    name = Path(output).name
    holds = stream_hashes(output, info_after)
    if source_holds is None or holds is None:
        find(3, source, "could not checksum the streams of "
                        f"{'the source' if source_holds is None else name}")
        return
    at_before = {id(s): i for i, s in enumerate(info_before["streams"])}
    at_after = {id(s): i for i, s in enumerate(info_after["streams"])}
    pristine: list[bool] = []       # worked out once, and only if needed

    def source_is_pristine() -> bool:
        if not pristine:
            pristine.append(kept_copy is not None and kept_copy.is_file() and
                            sha(kept_copy) == before.get(Path(source).relative_to(lib).as_posix()))
        return pristine[0]

    differing, repackaged = [], []
    for k in sorted({kk for kk, _ in expected}):
        kept = [s for kk, s in expected if kk == k]
        out = [s for s in info_after["streams"] if kind(s) == k]
        if len(kept) != len(out):
            continue
        for src, dst in zip(kept, out):
            i, o = at_before[id(src)], at_after[id(dst)]
            if source_holds[i] == holds[o]:
                continue
            if k in ("video", "audio") and source_is_pristine():
                was = decoded_hash(str(kept_copy), i)
                if was is not None and was == decoded_hash(output, o):
                    repackaged.append(i)
                    continue
            differing.append(i)
    if differing:
        find(3, source, _content_finding(info_before["streams"], differing, True,
                                         f"in {name}", "in the source"))
    if repackaged:
        entry.setdefault("repackaged", {})["job"] = sorted(repackaged)


# ── The parent: run the profiles, report ────────────────────────────────────

def run_profile(name, settings, args) -> dict:
    scratch = Path(args.out).resolve() / name
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    spec = {"name": name, "settings": settings, "library": str(Path(args.library).resolve()),
            "app": str(Path(args.app).resolve()), "scratch": str(scratch),
            "via_profile": args.via_profile,
            "result": str(scratch / "result.json")}
    (scratch / "spec.json").write_text(json.dumps(spec, indent=1))
    t = time.monotonic()
    with open(scratch / "run.log", "w") as log:
        try:
            r = subprocess.run([sys.executable, "-I", __file__, "--child", str(scratch / "spec.json")],
                               stdout=log, stderr=subprocess.STDOUT, timeout=args.timeout)
            code = r.returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    took = round(time.monotonic() - t, 1)
    result_file = scratch / "result.json"
    if code != 0 or not result_file.exists():
        return {"profile": name, "settings": settings, "crashed": code, "seconds": took,
                "log": str(scratch / "run.log")}
    result = json.loads(result_file.read_text())
    result["seconds"] = took
    if not result["findings"] and not args.keep:
        for p in scratch.iterdir():
            if p.name not in ("result.json", "run.log", "spec.json"):
                shutil.rmtree(p) if p.is_dir() else p.unlink()
    return result


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        run_child(sys.argv[2])
        return 0

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("library", nargs="?", help="folder of media to copy and process")
    ap.add_argument("--app", default=str(DEFAULT_APP), help="Remuxarr repository root (default: %(default)s)")
    ap.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "remuxarr-testlib-runs"),
                    help="where each profile's copy and results go (default: %(default)s)")
    ap.add_argument("--profile", action="append", help="run only this profile (repeatable)")
    ap.add_argument("--list-profiles", action="store_true")
    ap.add_argument("-j", "--jobs", type=int, default=1, help="profiles run at once")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per profile")
    ap.add_argument("--via-profile", action="store_true",
                    help="hand each run its settings in a setting profile for the library, "
                         "with the main settings on something else")
    ap.add_argument("--keep", action="store_true",
                    help="keep every profile's processed copy, not only those with findings")
    args = ap.parse_args()

    profiles = all_profiles()
    if args.list_profiles:
        for name, s in profiles.items():
            print(name, json.dumps(s) if s else "(app defaults)")
        return 0
    if not args.library:
        ap.error("library is required")
    chosen = args.profile or list(profiles)
    unknown = [p for p in chosen if p not in profiles]
    if unknown:
        ap.error(f"unknown profile(s): {', '.join(unknown)}")

    print(f"{len(chosen)} profile(s), {args.jobs} at a time, into {Path(args.out).resolve()}")
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = {pool.submit(run_profile, n, profiles[n], args): n for n in chosen}
        for fut in concurrent.futures.as_completed(futures):
            r = fut.result()
            results.append(r)
            if "crashed" in r:
                print(f"  {r['profile']:8} could not run ({r['crashed']}); see {r['log']}")
            else:
                print(f"  {r['profile']:8} {r['jobs_run']:3} jobs  {len(r['findings']):3} finding(s)  {r['seconds']}s")
    results.sort(key=lambda r: list(profiles).index(r["profile"]))

    # Group identical findings across profiles, so one cause reads as one line.
    grouped: dict[tuple, list[str]] = {}
    for r in results:
        for f in r.get("findings", []):
            grouped.setdefault((f["check"], f["file"], f["detail"]), []).append(r["profile"])
    known: dict[tuple, list[str]] = {}
    for r in results:
        for k in r.get("known_losses", []):
            known.setdefault((k["file"], k["lost"], k["why"]), []).append(r["profile"])

    print()
    if grouped:
        print(f"Findings ({len(grouped)} distinct):")
        for (check, file, detail), names in sorted(grouped.items()):
            print(f"  [{check}] {file}: {detail}")
            print(f"        in {', '.join(names)}")
    else:
        print("No findings.")
    if known:
        print(f"\nAccepted losses ({len(known)} distinct, not counted):")
        for (file, lost, why), names in sorted(known.items()):
            print(f"  {file}: {lost} ({why}) in {len(names)} profile(s)")
    repackaged: dict[tuple, list[str]] = {}
    for r in results:
        for k in r.get("repackaged", []):
            repackaged.setdefault((k["file"], k["by"], tuple(k["streams"])), []
                                  ).append(r["profile"])
    if repackaged:
        print(f"\nRepackaged ({len(repackaged)} distinct, not counted): "
              "different packets that decode to the same frames")
        for (file, by, streams), names in sorted(repackaged.items()):
            print(f"  {file}: stream(s) {', '.join(map(str, streams))} by a {by} "
                  f"in {len(names)} profile(s)")

    summary = Path(args.out).resolve() / "summary.json"
    summary.write_text(json.dumps(results, indent=1))
    print(f"\nPer-profile results: {summary}")
    if any("crashed" in r for r in results):
        return 2
    return 1 if grouped else 0


if __name__ == "__main__":
    sys.exit(main())
