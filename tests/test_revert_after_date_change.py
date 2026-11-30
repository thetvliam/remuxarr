"""
A revert point outlives its file's date being moved.

Radarr and Sonarr, with Media Management's Change File Date set to anything
but None, set a file's mtime to its release or air date whenever they scan
it and the date differs, and a scan follows every Remuxarr job on their
files (revert_fingerprint says where in their code). A revert point
recognised its file by size and mtime alone, so the user's point for
Clayface (2026).mp4 was "modified since it was processed" minutes after the
job. Worse, the next job on such a file found the point no longer
describing it and superseded it, so the tracks an earlier job had removed
were lost for good. Reproduced here with a German track: removed by the
first job, gone from the point after the second.

A point now also records a sampled digest of the file's content, which
decides when only the mtime moved (revert_fingerprint).

Real FFmpeg, the real scanner, worker and revert.

Verified by mutation, 11 applied 11 killed, each surviving the suite before
these tests first (eleven full runs on the new code; the eleventh, written
after the others, run against e160d83's tests): the date-only rule put back
(killed by the later-job tests and the point from before the digest); any
stored digest accepted (the same-size edits); no digest stored at the end
of a job (the later-job tests and the Recycle Bin one); none stored on a
manual attach (test_revert_match.py's test_attaching_refreshes_the_
fingerprint); the end of the file left out of the sample, and the blocks
between the ends left out (the 4 MiB test, one each; both survived the
media tests, which the first MiB covers whole); the recorded date not
moved after a match (the Recycle Bin test); no digest given to an old
point (the point from before the digest); the migration entry removed
(test_schema_migration.py's test_the_digest_column_is_added_to_the_table_
installs_have); the Recycle Bin not settling the fingerprint (the Recycle
Bin test and the point from before the digest); the settling update
ignoring the date it checked (the settling test).
"""
import asyncio
import json
import os
import subprocess

import pytest

from tests import test_quicktime_files as _qt
from tests.test_quicktime_files import _run_job, needs_ffmpeg

# That file's fixture: a file-backed database every session points at,
# scratch temp and recycle folders, an empty library, revert points on.
# Bound by assignment, as test_avi_language_tags.py does: pyflakes reads an
# imported fixture as unused.
rig = _qt.rig

# 2026-10-21 00:00 UTC: the mtime Radarr gave the user's file, its release
# date, as it writes one.
RELEASE_DATE = 1792540800


def _mkv(path):
    """Video and three audio tracks, English, German and French."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1",
         "-f", "lavfi", "-i", "sine=duration=1",
         "-f", "lavfi", "-i", "sine=f=880:duration=1",
         "-f", "lavfi", "-i", "sine=f=660:duration=1",
         "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a",
         "-c:v", "libx264", "-c:a", "aac",
         "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=ger",
         "-metadata:s:a:2", "language=fre", "-f", "matroska", str(path)],
        check=True)
    return path


def _audio_languages(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
         "-select_streams", "a", str(path)],
        capture_output=True, text=True, check=True).stdout
    return [(s.get("tags") or {}).get("language") for s in json.loads(out)["streams"]]


def _setting(rig, key, value):
    from app.database.models import AppSetting

    with rig.Session() as db:
        db.merge(AppSetting(key=key, value=json.dumps(value)))
        db.commit()


def _released(path):
    """What Radarr's Change File Date does to the file when it scans it."""
    os.utime(path, (RELEASE_DATE, RELEASE_DATE))


def _the_point(rig):
    from app.database.models import RevertPoint

    with rig.Session() as db:
        point = db.query(RevertPoint).one()
        db.expunge(point)
    return point


def _first_job(rig):
    """Film.mkv after a job that removed its German track."""
    _setting(rig, "keep_audio_languages", ["eng", "fre"])
    clip = _mkv(rig.library / "Film.mkv")
    assert _run_job(rig, clip).count("drop_track") == 1, "fixture changed"
    assert _audio_languages(clip) == ["eng", "fre"]
    return clip


@needs_ffmpeg
@pytest.mark.parametrize("second", ["converts", "drops a track"])
def test_a_later_job_keeps_what_an_earlier_one_removed(rig, second):
    """
    The German track the first job removed is still in the point after the
    file's date moves and a second job runs, whichever kind: a conversion,
    which removes nothing, or one that removes the French track too. The
    date moves again after the second job, as the scan after it moves it,
    and the revert gives back all three tracks.
    """
    from app.core.revert_restore import restore_revert_point

    clip = _first_job(rig)
    _released(clip)

    if second == "converts":
        _setting(rig, "prefer_mp4_container", True)
        current = rig.library / "Film.mp4"
    else:
        _setting(rig, "keep_audio_languages", ["eng"])
        current = clip
    _run_job(rig, clip)
    _released(current)

    point = _the_point(rig)
    stored = [s.get("language") for s in json.loads(point.manifest)["streams"]
              if s.get("type") == "audio"]
    assert stored == ["eng", "ger", "fre"], "the point was superseded"
    assert point.sidecar_path and os.path.exists(point.sidecar_path)

    outcome = asyncio.run(restore_revert_point(point.id))
    assert outcome.success, outcome.error
    assert _audio_languages(rig.library / "Film.mkv") == ["eng", "ger", "fre"]


@needs_ffmpeg
@pytest.mark.parametrize("where", ["start", "end"])
def test_an_edit_that_keeps_the_size_still_blocks_the_revert(rig, where):
    """
    The digest reads the file's ends, where an in-place edit writes: bytes
    changed there, with the size kept and the date then moved, still make
    the file a different one.
    """
    from app.core.revert_restore import revert_blocked_reason

    clip = _first_job(rig)
    size = clip.stat().st_size
    offset = 64 if where == "start" else size - 64
    with open(clip, "r+b") as f:
        f.seek(offset)
        original = f.read(16)
        f.seek(offset)
        f.write(bytes(b ^ 0xFF for b in original))
    assert clip.stat().st_size == size
    _released(clip)

    reason = revert_blocked_reason(_the_point(rig), str(clip))
    assert reason is not None and "modified since it was processed" in reason


@needs_ffmpeg
def test_the_recycle_bin_moves_the_recorded_date_once_the_content_matches(rig):
    """
    Listing the Recycle Bin finds the content unchanged and records the
    file's new date, so the next check costs two stats, not a read.
    """
    from app.api.routes.revert import list_points

    clip = _first_job(rig)
    _released(clip)

    with rig.Session() as db:
        body = list_points(include_detached=False, db=db)
    assert [row["restorable"] for row in body["attached"]] == [True]
    assert _the_point(rig).processed_mtime == RELEASE_DATE


@needs_ffmpeg
def test_a_point_from_before_the_digest_gets_one_while_it_still_matches(rig):
    """
    A point made before the digest existed keeps the size and date rule:
    once the date moves, it is refused, as before. While its size and date
    still match, listing the Recycle Bin gives it a digest, and from then on
    a moved date no longer blocks it.
    """
    from app.api.routes.revert import list_points
    from app.core.revert_fingerprint import content_digest
    from app.core.revert_restore import revert_blocked_reason
    from app.database.models import RevertPoint

    clip = _first_job(rig)
    with rig.Session() as db:
        db.query(RevertPoint).update({RevertPoint.processed_digest: None})
        db.commit()
    made = clip.stat().st_mtime_ns

    _released(clip)
    assert revert_blocked_reason(_the_point(rig), str(clip)) is not None

    os.utime(clip, ns=(made, made))
    with rig.Session() as db:
        list_points(include_detached=False, db=db)
    assert _the_point(rig).processed_digest == content_digest(str(clip))

    _released(clip)
    assert revert_blocked_reason(_the_point(rig), str(clip)) is None


@needs_ffmpeg
def test_settling_never_overwrites_a_fingerprint_written_meanwhile(rig):
    """
    The Recycle Bin judged the point from a row it read before a job on the
    file recorded its own fingerprint. Its update is conditional on the
    date it checked, so the job's record stands.
    """
    from app.core.revert_fingerprint import settle_fingerprint
    from app.database.models import RevertPoint

    clip = _first_job(rig)
    _released(clip)
    with rig.Session() as listing:
        seen = listing.query(RevertPoint).one()
        with rig.Session() as job:
            job.query(RevertPoint).update({RevertPoint.processed_mtime: 12345.0})
            job.commit()
        settle_fingerprint(listing, seen, str(clip))

    assert _the_point(rig).processed_mtime == 12345.0


def _flip(path, offset):
    with open(path, "r+b") as f:
        f.seek(offset)
        byte = f.read(1)
        f.seek(offset)
        f.write(bytes([byte[0] ^ 0xFF]))


@pytest.mark.parametrize("where", ["near the end", "in a block between the ends"])
def test_the_digest_reads_more_than_the_first_mib(tmp_path, where):
    """
    The media files above are smaller than the first MiB the digest reads,
    so they cannot show it reading anything else. On a 4 MiB file, a byte
    changed in the last MiB, or at one of the 16 points between the ends,
    changes the digest, though the size stays the same.
    """
    from app.core.revert_fingerprint import content_digest

    large = tmp_path / "large.bin"
    large.write_bytes(os.urandom(4 << 20))
    size = large.stat().st_size
    before = content_digest(str(large))

    _flip(large, size - 100 if where == "near the end" else (size * 8) // 17)

    assert large.stat().st_size == size
    assert content_digest(str(large)) != before
