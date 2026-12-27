"""
Executing a revert.

This is the only part of the feature that overwrites the user's media, so
the tests are weighted towards refusing rather than succeeding. A revert
that runs when it should not have is unrecoverable: the tracks it muxes
in belong to a file that no longer exists, and the result plays fine.

The sentinel is the guard that matters. processed_size/processed_mtime
record the file as the job left it, so a mismatch means something else
has written to it since — Sonarr upgrading the episode being the obvious
case. Four tests below are about that check alone, including one that
pins the error message identifying WHAT changed, because "revert failed"
on a file the user can see is right there is not actionable.

Everything else follows from "the bytes are what matter":

  • Every precondition is checked before FFmpeg starts, so a refusal
    leaves the file byte-for-byte as it was.
  • The write is staged, so a crash mid-restore cannot leave a truncated
    file where a working one was.
  • The database is updated only afterwards, and a bookkeeping failure
    never turns a successful restore into a reported failure.

Verified by mutation, 29 applied, 29 killed. Two initially SURVIVED, and
both had the same root cause: no test drove a FAILING FFmpeg run, only
failing validation. Removing the missing-sidecar check survived because
FFmpeg's own failure on a missing input surfaces as "temp file(s) missing
after command completed", so an assertion looking for "missing" passed
either way. Removing the early return on a failed run survived because
nothing ever reached it. test_a_failed_restore_changes_nothing closes
both: a sidecar that exists, passes validation, and is unreadable.

Five more when every failure came to have its line in the log, all passing
the whole suite as it stood (4251 tests, 17 of which reach that line): no
line at all, and each of the four ways a revert fails after its checks not
giving one. Killed by the tests of the log here, and for a cover that cannot
be copied out by test_revert_cover_art.py.

The full list of the first 29:

  • Size sentinel check removed                  → killed
  • Mtime sentinel check removed                 → killed
  • Sentinel compared with != inverted to ==     → killed
  • Missing sidecar not checked                  → killed
  • Missing current file not checked             → killed
  • Database updated even when FFmpeg failed     → killed
  • Revert point kept after a successful revert  → killed
  • Only the used point cleared, siblings kept   → killed
  • Sidecars not deleted when points are cleared → killed
  • status left as "processed" after a revert    → killed
  • Track rows not refreshed                     → killed
  • Font count not refreshed                     → killed
  • Processed file not removed after a container
    change                                        → killed
  • Bookkeeping exception propagated as a failed
    revert                                        → killed

Where a revert writes (restore_destination) came later: the current name
and folder with the original extension, instead of the path recorded at
capture. Mutants run against the suite as it stood first; all but the
first two below survived it, and are killed here now:

  • Destination keeps the current extension      → killed, already, by
                                                    the container-change
                                                    test above
  • Collision check firing on the file itself    → killed, already, by
                                                    every real revert
  • Destination is the recorded path (the old
    behaviour)                                   → killed
  • Recorded folder with the current name        → killed
  • Collision check removed                      → killed
  • Temp folder sized from the recorded path     → killed
  • Temp folder sized from the destination       → killed
  • Processed file removed when the RECORDED
    path differs, deleting the restored file     → killed

No equivalent mutants.

The time limit came later: the revert takes job_timeout_minutes as jobs
do. Four mutants, all surviving the suite as it stood, all killed by the
tests at the end: no limit passed, minutes not converted to seconds, the
"Revert" label not passed, and the runner ignoring its label. A fifth, 0
treated as an immediate timeout rather than none, was not applied: the
runner itself treats a 0 limit as none, so it would change nothing.

A rescan carrying an earlier webhook's Sonarr/Radarr IDs (scanner.
newest_arr_ids) came later. Three mutants survived the suite as it stood
and are killed by the two rescan tests here: no carry-over, a webhook's own
ID overridden by the carried one, and the Radarr ID not carried. Two more,
the newest-item ordering reversed and the has-an-ID filter dropped, were
already killed by the revert-notification tests in test_post_job_notify,
which use the same lookup.

Two protections a job already had came last. Something else writing while
the revert runs: the processed file replaced, or a file arriving at the
destination, between FFmpeg reading the file and the swap, used to be
overwritten, or deleted after a container change, with the revert
reporting success (reproduced first). And a stale record at the restored
name holding rows of its own, whose bare delete failed and lost the whole
record update. Five mutants, all surviving the suite as it stood, all
killed by the tests at the end: no check passed at the swap, the processed
file's check dropped, the destination's check dropped, the removal after
the swap unguarded, and the bare delete put back.

What that check compares with was first noted after the revert had checked and
probed the file, so an upgrade imported during those was still overwritten, by
a file with tracks of both releases, or deleted after a container change, and
one that appeared at the destination was overwritten. The processed file's
size and date are now taken before the checks, and nothing may be at the
destination at all. Two mutants, both surviving the whole suite as it stood
(3979 tests), each killed by the "as it begins" cases: the size and date taken
after the checks, and the destination looked at after the probes.
"""
import asyncio
import json
import os
import shutil
import subprocess

import pytest


ffmpeg_required = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available",
)


# ── Harness ──────────────────────────────────────────────────────────────────

@pytest.fixture
def env(tmp_path, monkeypatch):
    """
    A real original, a real processed file, and a real sidecar cut from
    the original — the whole capture side, run for real, so the restore
    under test is working from genuine inputs.
    """
    from sqlalchemy.orm import sessionmaker

    from tests.conftest import memory_engine

    from app.config import settings as app_settings
    from app.core.ffmpeg import build_sidecar_command
    from app.core.revert import build_manifest, match_streams
    from app.core.timeutil import utcnow_naive
    from app.database.models import Base, MediaFile, RevertPoint
    import app.database.session as session_mod

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")

    media_dir = tmp_path / "media"
    media_dir.mkdir()
    recycle = tmp_path / "recycle"
    recycle.mkdir()
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(recycle), raising=False)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(tmp_path / "tmp"),
                        raising=False)

    original = media_dir / "Show.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
         "-map", "0:v", "-map", "1:a", "-map", "2:a",
         "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fre",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-f", "matroska", str(original)], check=True)

    def probe(path):
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format",
             "-of", "json", str(path)], capture_output=True, text=True)
        return json.loads(out.stdout)

    original_probe = probe(original)
    original_streams = _summarise(original)

    # The job: drop the French track, in place.
    processed = media_dir / "Show.processed.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(original),
         "-map", "0:0", "-map", "0:1", "-c", "copy",
         "-f", "matroska", str(processed)], check=True)
    os.replace(processed, original)

    manifest = build_manifest(original_probe, original_path=str(original),
                              original_container="mkv")
    matches = match_streams(manifest, probe(original))
    lost = [s for s, i in matches if i is None]
    assert len(lost) == 1

    sidecar = recycle / "1_1.remuxarr_revert"
    # Cut from a pristine copy, since the original has already been
    # overwritten in place above — capture does this before the swap.
    pristine = tmp_path / "pristine.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
         "-map", "0:v", "-map", "1:a", "-map", "2:a",
         "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fre",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-f", "matroska", str(pristine)], check=True)
    subprocess.run(
        build_sidecar_command([str(pristine)], str(sidecar),
                              [(s, 0, s["index"]) for s in lost]),
        check=True)

    sidecar_indices = {id(s): n for n, s in enumerate(lost)}
    for stream, produced_index in matches:
        stream["processed_index"] = produced_index
        if id(stream) in sidecar_indices:
            stream["sidecar_index"] = sidecar_indices[id(stream)]

    engine = memory_engine()
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(session_mod, "SessionLocal", factory)

    db = factory()
    stat = original.stat()
    # last_processed is set because _finish_job sets it on every success,
    # so a file with a revert point always carries one. Left at the column
    # default of None the "cleared on revert" assertion could not fail:
    # verified by mutation, deleting _apply's assignment kept the suite
    # green.
    media = MediaFile(path=str(original), filename="Show.mkv",
                      directory=str(media_dir), size=stat.st_size,
                      mtime=stat.st_mtime, container="mkv", status="processed",
                      last_processed=utcnow_naive())
    db.add(media)
    db.commit()

    point = RevertPoint(
        file_id=media.id, sidecar_path=str(sidecar),
        sidecar_size=sidecar.stat().st_size,
        manifest=json.dumps(manifest), original_path=str(original),
        original_container="mkv",
        processed_size=stat.st_size, processed_mtime=stat.st_mtime,
    )
    db.add(point)
    db.commit()

    return {"db": db, "media": media, "point": point, "path": original,
            "recycle": recycle, "sidecar": sidecar,
            "original_streams": original_streams, "probe": probe,
            "media_dir": media_dir}


def _summarise(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True)
    streams = json.loads(out.stdout)["streams"]
    return [(s["codec_type"], s["codec_name"], (s.get("tags") or {}).get("language"))
            for s in streams]


def _revert(point_id):
    from app.core.revert_restore import restore_revert_point

    return asyncio.run(restore_revert_point(point_id))


# ── The happy path ───────────────────────────────────────────────────────────

@ffmpeg_required
def test_revert_puts_the_dropped_track_back(env):
    assert len(_summarise(env["path"])) == 2, "fixture is not in the processed state"

    outcome = _revert(env["point"].id)

    assert outcome.success is True, outcome.error
    assert _summarise(env["path"]) == env["original_streams"]


@ffmpeg_required
def test_a_successful_revert_clears_the_revert_point(env):
    from app.database.models import RevertPoint

    sidecar = env["sidecar"]
    _revert(env["point"].id)

    env["db"].expire_all()
    assert env["db"].query(RevertPoint).count() == 0
    assert not sidecar.exists(), "the sidecar outlived its revert point"


@ffmpeg_required
def test_a_stray_second_point_is_cleared_too(env):
    """
    Capture keeps one point per file, so a second row should not exist —
    this pins what happens if one ever does. Its sidecar describes a state
    the file no longer matches and its fingerprint could never match
    again, so leaving it behind means a dead entry and a sidecar nothing
    can reach.
    """
    from app.database.models import RevertPoint

    sibling_sidecar = env["recycle"] / "1_2.remuxarr_revert"
    sibling_sidecar.write_bytes(b"older tracks")
    env["db"].add(RevertPoint(
        file_id=env["media"].id, sidecar_path=str(sibling_sidecar),
        sidecar_size=12, manifest="{}", original_path=str(env["path"]),
    ))
    env["db"].commit()

    _revert(env["point"].id)

    env["db"].expire_all()
    assert env["db"].query(RevertPoint).count() == 0
    assert not sibling_sidecar.exists()


@ffmpeg_required
def test_the_file_is_queued_for_re_evaluation(env):
    """
    The file now looks the way it did before the job, so the next scan
    should judge it on its merits. Left as "processed" a reverted file is
    hidden from the very analysis that would say what it needs.

    The size/mtime sentinels are the half that actually delivers that,
    and they are asserted here rather than left to the end-to-end test
    below so that breaking either one is caught on its own terms. This
    test used to assert status alone and pass while the file was never
    re-evaluated at all.
    """
    _revert(env["point"].id)

    env["db"].expire_all()
    assert env["media"].status == "unprocessed"
    assert env["media"].last_processed is None
    assert env["media"].size == -1
    assert env["media"].mtime == -1.0


@ffmpeg_required
def test_a_delta_scan_actually_re_evaluates_the_reverted_file(env):
    """
    The property the test above is named for, driven through the real
    scanner rather than inferred from the columns it leaves behind.

    Both are needed. The sibling pins the values _apply writes; this pins
    what the scanner does with them, which is the thing the user cares
    about and the thing that was broken. Asserting the columns alone is
    how a reverted file went a whole release being skipped by every delta
    scan while a test named for re-evaluation passed.
    """
    from tests.conftest import BASE_SETTINGS
    from app.core.scanner import ScanStats, _process_file

    _revert(env["point"].id)

    env["db"].expire_all()
    stats = ScanStats()
    _process_file(env["db"], str(env["path"]), BASE_SETTINGS,
                  force_probe=False, dry_run=False, stats=stats)

    assert stats.unchanged == 0, (
        "the reverted file was skipped by a delta scan — it is only "
        "reachable via a forced full rescan"
    )


def _rescan_after_revert(env, **webhook_ids):
    """
    Revert, then have a scan pick the file up, after an earlier webhook job
    for it left Sonarr and Radarr IDs on its queue item. Returns the queue
    item the scan created.
    """
    from tests.conftest import BASE_SETTINGS
    from app.core.scanner import ScanStats, _process_file
    from app.database.models import QueueItem

    env["db"].add(QueueItem(file_id=env["media"].id, status="completed",
                            priority=1, sonarr_series_id=11,
                            radarr_movie_id=22))
    env["db"].commit()

    _revert(env["point"].id)
    env["db"].expire_all()
    _process_file(env["db"], str(env["path"]), BASE_SETTINGS,
                  force_probe=False, dry_run=False, stats=ScanStats(),
                  **webhook_ids)

    env["db"].expire_all()
    return (env["db"].query(QueueItem)
              .filter(QueueItem.file_id == env["media"].id)
              .order_by(QueueItem.id.desc())
              .first())


@ffmpeg_required
def test_a_rescan_after_a_revert_keeps_the_services_ids(env):
    """
    A scan has no Sonarr or Radarr ID of its own, so the job it queued
    finished without telling them — and after a revert that job turns the
    file back into what the rules make of it, while Sonarr still expects
    the reverted file. The IDs an earlier webhook job left are carried over.
    """
    queued = _rescan_after_revert(env)

    assert queued.status in ("pending", "manual_review"), queued.status
    assert (queued.sonarr_series_id, queued.radarr_movie_id) == (11, 22)


@ffmpeg_required
def test_an_id_the_webhook_brings_wins_over_a_carried_one(env):
    """A webhook's ID is the service's current word; an older item's is history."""
    queued = _rescan_after_revert(env, sonarr_series_id=99)

    assert (queued.sonarr_series_id, queued.radarr_movie_id) == (99, 22)


@ffmpeg_required
def test_track_rows_are_refreshed_to_the_restored_file(env):
    """
    The rows must describe the file that is on disk now, not the one the
    job produced.

    This used to be the only thing standing between a reverted file and
    permanently stale rows, because _apply wrote the restored file's real
    size and mtime and every delta scan therefore skipped it. It now
    writes the sentinels instead, so the next scan re-probes anyway —
    but "the next scan" can be hours away on a schedule, and until then
    anything reading Track directly is served from here. AC3 Forge's
    candidate query is the one that matters: it selects on codec and
    channels, so rows describing the pre-revert file offer the wrong
    files and hide the right ones.
    """
    from app.database.models import Track

    _revert(env["point"].id)

    env["db"].expire_all()
    tracks = env["db"].query(Track).filter(
        Track.file_id == env["media"].id).all()
    languages = sorted(t.language for t in tracks if t.track_type == "audio")
    assert languages == ["eng", "fre"], "Track rows still describe the processed file"


@ffmpeg_required
def test_the_font_count_is_refreshed_to_the_restored_file(env):
    """
    The same gap as the Track rows above, for the count the decision
    engine's font gate reads. The sentinels mean the next scan re-probes
    the file anyway, and until then the row should describe the file on
    disk, not the one the job produced. The restored original here has no
    attachments; the count seeded before the revert stands in for a stale
    one.
    """
    from app.database.models import MediaFile

    env["media"].font_attachments = 5
    env["db"].commit()

    _revert(env["point"].id)

    env["db"].expire_all()
    assert env["db"].get(MediaFile, env["media"].id).font_attachments == 0


# ── Refusing ─────────────────────────────────────────────────────────────────

@ffmpeg_required
def test_a_resized_file_is_refused(env):
    """
    Sonarr upgrading the episode is the everyday case. The sidecar's
    tracks belong to the previous release, and muxing them into the new
    one produces a file that plays and is quietly wrong.
    """
    before = _summarise(env["path"])
    env["point"].processed_size = env["point"].processed_size + 1
    env["db"].commit()

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert "size" in outcome.error
    assert _summarise(env["path"]) == before, "the file was modified anyway"


@ffmpeg_required
def test_a_touched_file_is_refused(env):
    before = _summarise(env["path"])
    env["point"].processed_mtime = env["point"].processed_mtime - 500
    env["db"].commit()

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert "modified" in outcome.error
    assert _summarise(env["path"]) == before


@ffmpeg_required
def test_the_refusal_says_what_changed(env):
    """
    "Revert failed" on a file the user can see is right there is not
    actionable. The message has to name the file and the reason.
    """
    env["point"].processed_size = 999999
    env["db"].commit()

    outcome = _revert(env["point"].id)

    assert "Show.mkv" in outcome.error
    assert "999999" in outcome.error


@ffmpeg_required
def test_a_missing_sidecar_is_refused_before_ffmpeg_runs(env):
    """
    Caught in validation, not by FFmpeg failing on a missing input.

    The message is asserted specifically because both routes produce an
    error containing the word "missing" — FFmpeg's own failure surfaces
    as "temp file(s) missing after command completed" — so a looser
    assertion here passes whether or not the check exists at all.
    """
    before = _summarise(env["path"])
    env["sidecar"].unlink()

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert "recycle volume" in outcome.error
    assert _summarise(env["path"]) == before


def _failures_logged(caplog):
    return [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]


@ffmpeg_required
def test_a_failed_revert_says_so_in_the_log(env, caplog):
    """Its reason used to go to the browsers open at that moment and nowhere
    else. Once, with what stopped it."""
    env["sidecar"].write_bytes(b"not a matroska file")

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert _failures_logged(caplog) == [f"Reverting {env['path']} failed: {outcome.error}"]


@ffmpeg_required
def test_so_does_one_stopped_before_the_file_is_put_back(env, monkeypatch, caplog):
    _meanwhile(monkeypatch, before_swap=lambda: env["path"].write_bytes(b"an upgrade"))

    outcome = _revert(env["point"].id)

    assert "replaced, modified or removed" in outcome.error
    assert _failures_logged(caplog) == [f"Reverting {env['path']} failed: {outcome.error}"]


@ffmpeg_required
@pytest.mark.parametrize("step", ["restore_layout", "build_restore_command"])
def test_so_does_one_that_cannot_be_put_together(env, monkeypatch, caplog, step):
    from app.core import revert_restore

    def refuses(*_args, **_kwargs):
        raise revert_restore.RestoreUnsupported("Stream 2 has no home.")
    monkeypatch.setattr(revert_restore, step, refuses)

    outcome = _revert(env["point"].id)

    assert outcome.error == "Stream 2 has no home."
    assert _failures_logged(caplog) == [f"Reverting {env['path']} failed: {outcome.error}"]


@ffmpeg_required
def test_a_failed_restore_changes_nothing(env):
    """
    The sidecar exists and passes validation but is unreadable, so FFmpeg
    itself fails. Everything must survive: the file, the revert point, and
    the file's status — a failed revert the user can retry is fine, one
    that consumed its own revert point is not.
    """
    from app.database.models import RevertPoint

    before = _summarise(env["path"])
    env["sidecar"].write_bytes(b"not a matroska file")

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert _summarise(env["path"]) == before, "the media file was modified"

    env["db"].expire_all()
    assert env["db"].query(RevertPoint).count() == 1, "the revert point was consumed"
    assert env["sidecar"].exists()
    assert env["media"].status == "processed"


@ffmpeg_required
def test_a_missing_media_file_is_refused(env):
    env["path"].unlink()

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert "no longer on disk" in outcome.error


def test_an_unknown_revert_point_is_refused(tmp_path, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from tests.conftest import memory_engine

    from app.database.models import Base
    import app.database.session as session_mod

    engine = memory_engine()
    Base.metadata.create_all(engine)
    monkeypatch.setattr(session_mod, "SessionLocal", sessionmaker(bind=engine))

    outcome = _revert(999)

    assert outcome.success is False
    assert "no longer exists" in outcome.error


# ── Container change ─────────────────────────────────────────────────────────

@ffmpeg_required
def test_reverting_a_container_change_removes_the_processed_file(env):
    """
    A MKV → MP4 job leaves the file under a different name. The restored
    original goes back to the original name, and the processed copy beside
    it is dead weight the user never asked to keep.
    """
    import json as _json

    from app.database.models import RevertPoint

    processed_mp4 = env["media_dir"] / "Show.mp4"
    env["path"].rename(processed_mp4)

    point = env["db"].get(RevertPoint, env["point"].id)
    manifest = _json.loads(point.manifest)
    manifest["path"] = str(env["path"])
    point.manifest = _json.dumps(manifest)
    stat = processed_mp4.stat()
    point.processed_size, point.processed_mtime = stat.st_size, stat.st_mtime
    env["media"].path = str(processed_mp4)
    env["media"].filename = "Show.mp4"
    env["db"].commit()

    outcome = _revert(point.id)

    assert outcome.success is True, outcome.error
    assert env["path"].exists(), "the original was not restored"
    assert not processed_mp4.exists(), "the processed file was left behind"

    env["db"].expire_all()
    assert env["media"].path == str(env["path"])


# ── Where a revert writes ────────────────────────────────────────────────────
#
# To the file as it is called now, with the original extension. The path
# recorded at capture is only right while nobody renames the file, and a
# point matched back to a renamed file still carries the old one.


def _rename_and_match_back(env, new_path):
    """
    Rename the processed file and put its point back on it the way the app
    does: the scan detaches the point and replaces the row, and the user
    matches the point to the renamed file.
    """
    from app.core.revert_match import attach
    from app.core.timeutil import utcnow_naive
    from app.database.models import MediaFile, RevertPoint

    db = env["db"]
    new_path.parent.mkdir(parents=True, exist_ok=True)
    os.rename(env["path"], new_path)

    point = db.get(RevertPoint, env["point"].id)
    point.file_id = None
    point.detached_at = utcnow_naive()
    db.delete(db.get(MediaFile, env["media"].id))
    db.commit()

    stat = new_path.stat()
    media = MediaFile(path=str(new_path), filename=new_path.name,
                      directory=str(new_path.parent), size=stat.st_size,
                      mtime=stat.st_mtime, container="mkv", status="processed")
    db.add(media)
    db.commit()

    outcome = attach(point.id, media.id)
    assert outcome.success is True, outcome.error
    db.expire_all()
    assert db.get(RevertPoint, point.id).file_id == media.id
    return media


@ffmpeg_required
def test_a_renamed_file_is_reverted_under_its_new_name(env):
    """
    Sonarr renamed the episode after the job; the point was matched back.
    The revert used to write to the name recorded at capture, delete the
    renamed file, and leave Sonarr pointing at a file that was gone.
    """
    renamed = env["media_dir"] / "Show - S01E01 - Pilot.mkv"
    media = _rename_and_match_back(env, renamed)

    outcome = _revert(env["point"].id)

    assert outcome.success is True, outcome.error
    assert outcome.restored_path == str(renamed)
    assert _summarise(renamed) == env["original_streams"]
    assert not env["path"].exists(), "the old name came back"

    env["db"].expire_all()
    assert env["db"].get(type(media), media.id).path == str(renamed)


@ffmpeg_required
def test_a_renamed_conversion_comes_back_with_its_new_name(env):
    """
    The job turned Show.mkv into Show.mp4 and the user renamed that. Only
    the extension the job changed goes back; the new name stays, and the
    processed file it replaces is removed.
    """
    renamed = env["media_dir"] / "New Name.mp4"
    _rename_and_match_back(env, renamed)

    outcome = _revert(env["point"].id)

    assert outcome.success is True, outcome.error
    restored = env["media_dir"] / "New Name.mkv"
    assert outcome.restored_path == str(restored)
    assert _summarise(restored) == env["original_streams"]
    assert not renamed.exists(), "the processed file was left behind"
    assert not env["path"].exists(), "the old name came back"


@ffmpeg_required
def test_a_file_in_a_renamed_folder_is_reverted_where_it_now_is(env, monkeypatch):
    """
    A renamed series folder used to make the revert fail outright, because
    the recorded folder no longer exists.

    TEMP_DIR is made to look full so the temp file falls back to a folder
    derived from a path, which is where the recorded folder used to be
    used too — on Unraid, a large file and a RAM-backed TEMP_DIR do this.
    """
    import app.core.ffmpeg as ffmpeg_mod

    real_usage = ffmpeg_mod.shutil.disk_usage
    temp_dir = str(env["media_dir"].parent / "tmp")

    def full_temp_dir(path):
        usage = real_usage(path)
        if os.path.abspath(path) == os.path.abspath(temp_dir):
            return usage._replace(free=0)
        return usage

    monkeypatch.setattr(ffmpeg_mod.shutil, "disk_usage", full_temp_dir)

    moved = env["media_dir"].parent / "Renamed Show" / "Show.mkv"
    _rename_and_match_back(env, moved)
    os.rmdir(env["media_dir"])

    outcome = _revert(env["point"].id)

    assert outcome.success is True, outcome.error
    assert outcome.restored_path == str(moved)
    assert _summarise(moved) == env["original_streams"]


@ffmpeg_required
def test_temp_space_is_judged_from_the_file_that_exists(env, monkeypatch):
    """
    _pick_temp_dir sizes the temp file from the path it is given, and reads
    a missing path as zero bytes. For a conversion the destination does not
    exist yet, so it must be given the current file — otherwise a large
    revert is sent to a RAM-backed TEMP_DIR however little room it has.
    """
    import app.core.revert_restore as restore_mod

    seen = []
    real_pick = restore_mod._pick_temp_dir

    def recording_pick(path):
        seen.append(path)
        return real_pick(path)

    monkeypatch.setattr(restore_mod, "_pick_temp_dir", recording_pick)

    converted = env["media_dir"] / "Show.mp4"
    _rename_and_match_back(env, converted)

    outcome = _revert(env["point"].id)

    assert outcome.success is True, outcome.error
    assert seen == [str(converted)]


@ffmpeg_required
def test_a_revert_does_not_overwrite_another_file(env):
    """
    The job turned Show.mkv into Show.mp4; since then a different Show.mkv
    has appeared beside it. Reverting would replace that file without a
    word, and drop its database row as stale. It refuses instead, names the
    file early enough to survive the toast's 60 characters, and leaves both
    files and the revert point as they were.
    """
    from app.database.models import RevertPoint

    converted = env["media_dir"] / "Show.mp4"
    _rename_and_match_back(env, converted)
    other = env["media_dir"] / "Show.mkv"
    other.write_bytes(b"a different file the user has")
    converted_bytes = converted.read_bytes()

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert "Show.mkv" in outcome.error[:60]
    assert other.read_bytes() == b"a different file the user has"
    assert converted.read_bytes() == converted_bytes
    env["db"].expire_all()
    assert env["db"].get(RevertPoint, env["point"].id) is not None


# ── Bookkeeping is not the restore ───────────────────────────────────────────

@ffmpeg_required
def test_a_database_failure_does_not_report_a_failed_revert(env, monkeypatch):
    """
    The bytes on disk are already correct at this point. Reporting failure
    would send the user to try again against a file that has already been
    reverted, and the sentinel would then refuse them.
    """
    import app.core.revert_restore as mod

    def boom(*_a, **_k):
        raise RuntimeError("database went away")

    monkeypatch.setattr(mod, "_apply", boom)

    outcome = _revert(env["point"].id)

    assert outcome.success is True
    assert _summarise(env["path"]) == env["original_streams"]


# ── A revert that stalls ─────────────────────────────────────────────────────
#
# Jobs and forge runs give FFmpeg the Job Timeout setting; a revert gave it
# nothing, so a stalled FFmpeg — a share that stops answering — kept the file
# locked against every other writer until a restart.

def test_a_revert_takes_its_time_limit_from_the_job_timeout_setting():
    from app.core.revert_restore import _timeout_seconds

    assert _timeout_seconds({"job_timeout_minutes": 120}) == 7200.0
    assert _timeout_seconds({"job_timeout_minutes": 0}) is None, "0 means no limit"
    assert _timeout_seconds({}) == 7200.0, "the setting's default"


@ffmpeg_required
def test_a_stalled_revert_is_stopped_and_leaves_everything_as_it_was(env, monkeypatch):
    """
    FFmpeg here is a stand-in that never finishes. The limit is cut to a
    second for the test; the setting itself counts in minutes.
    """
    import app.core.revert_restore as restore_mod
    from app.config import settings as app_settings
    from app.database.models import RevertPoint

    stall = env["media_dir"].parent / "stalling-ffmpeg"
    # exec, so the process the runner kills is the one holding its pipes —
    # a shell left waiting on a child sleep would keep them open for the
    # full thirty seconds after the kill.
    stall.write_text("#!/bin/sh\nexec sleep 30\n")
    stall.chmod(0o755)
    monkeypatch.setattr(app_settings, "FFMPEG_PATH", str(stall))
    monkeypatch.setattr(restore_mod, "_timeout_seconds", lambda _cfg: 1.0)
    before = env["path"].read_bytes()

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert outcome.error.startswith("Revert timed out"), outcome.error
    assert env["path"].read_bytes() == before, "the file was touched"
    env["db"].expire_all()
    assert env["db"].get(RevertPoint, env["point"].id) is not None, (
        "the revert point is gone, so the revert cannot be tried again"
    )
    leftovers = [p for p in env["media_dir"].parent.rglob("*.remuxarr_tmp")]
    assert leftovers == [], leftovers


# ── Something else writing while the revert runs ─────────────────────────────
#
# The check at the start refuses a file already at the destination. Nothing
# looked again before the swap, so Sonarr or Radarr importing an upgrade
# while FFmpeg ran was overwritten by the restored original or, after a
# container change, deleted as the processed copy (reproduced first, both
# reporting success). The revert now checks again at the swap, as a job
# does. These stand in for the import with a hook that runs where it would
# land: as soon as the checks at the start have passed, after FFmpeg has
# read the file and before the restored one is swapped in, or straight
# after, for the removal.

def _meanwhile(monkeypatch, *, checked=None, before_swap=None, after=None):
    import app.core.revert_restore as restore_mod
    if checked is not None:
        checks = restore_mod.restore_blocked_reason

        def check_then_change(*args):
            problem = checks(*args)
            checked()
            return problem
        monkeypatch.setattr(restore_mod, "restore_blocked_reason", check_then_change)

    real = restore_mod.run_staged_subprocess

    async def run(*args, **kwargs):
        if before_swap is not None:
            ours = kwargs["before_swap"]

            async def hook():
                before_swap()
                return await ours() if ours is not None else None
            kwargs["before_swap"] = hook
        result = await real(*args, **kwargs)
        if after is not None:
            after()
        return result
    monkeypatch.setattr(restore_mod, "run_staged_subprocess", run)


UPGRADE = b"the upgrade Sonarr imported" * 100
# For what FFmpeg must be able to read: put there as the revert begins, a
# file it cannot read fails the revert by itself.
AT = pytest.mark.parametrize("when", ["checked", "before_swap"],
                             ids=["as it begins", "once FFmpeg has read it"])


def _another_release(env):
    """The bytes of a film with other tracks than the processed file."""
    return (env["media_dir"].parent / "pristine.mkv").read_bytes()


@ffmpeg_required
@AT
@pytest.mark.parametrize("converted", [False, True], ids=["same name", "container change"])
def test_a_file_replaced_during_the_revert_is_left_alone(env, monkeypatch, converted, when):
    from app.database.models import RevertPoint

    upgrade = _another_release(env)
    current = env["path"]
    if converted:
        current = env["media_dir"] / "Show.mp4"
        _rename_and_match_back(env, current)
    _meanwhile(monkeypatch, **{when: lambda: current.write_bytes(upgrade)})

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert ("Show.mp4" if converted else "Show.mkv") in outcome.error
    assert "replaced, modified or removed" in outcome.error
    assert current.read_bytes() == upgrade, "the upgrade was overwritten or deleted"
    if converted:
        assert not (env["media_dir"] / "Show.mkv").exists()
    env["db"].expire_all()
    assert env["db"].get(RevertPoint, env["point"].id) is not None


@ffmpeg_required
@AT
def test_a_file_appearing_at_the_destination_during_the_revert_is_left_alone(
        env, monkeypatch, when):
    converted = env["media_dir"] / "Show.mp4"
    _rename_and_match_back(env, converted)
    converted_bytes = converted.read_bytes()
    arrival = env["media_dir"] / "Show.mkv"
    _meanwhile(monkeypatch, **{when: lambda: arrival.write_bytes(UPGRADE)})

    outcome = _revert(env["point"].id)

    assert outcome.success is False
    assert "Show.mkv appeared" in outcome.error
    assert arrival.read_bytes() == UPGRADE, "the file that arrived was overwritten"
    assert converted.read_bytes() == converted_bytes


@ffmpeg_required
def test_a_file_replaced_just_after_the_swap_is_not_deleted(env, monkeypatch):
    """The restored original is in place, so the revert stands; the file now
    at the processed name is not the one it read, and stays."""
    converted = env["media_dir"] / "Show.mp4"
    _rename_and_match_back(env, converted)
    _meanwhile(monkeypatch, after=lambda: converted.write_bytes(UPGRADE))

    outcome = _revert(env["point"].id)

    assert outcome.success is True, outcome.error
    assert (env["media_dir"] / "Show.mkv").exists()
    assert converted.read_bytes() == UPGRADE, "the file at the processed name was deleted"


@ffmpeg_required
def test_a_stale_record_with_rows_of_its_own_is_cleared_with_them(env):
    """
    A record from earlier still holds the name the revert restores to, with
    no file there, and it has a language question and a forge job of its
    own. The bare delete failed on those (their file_id is NOT NULL), and
    the record update after the revert was lost with it: the live record
    went on naming the processed file, which the revert had just removed.
    """
    from app.database.models import Ac3ForgeJob, AudioLanguageFlag, MediaFile

    converted = env["media_dir"] / "Show.mp4"
    media = _rename_and_match_back(env, converted)
    db = env["db"]
    stale = MediaFile(path=str(env["media_dir"] / "Show.mkv"), filename="Show.mkv",
                      directory=str(env["media_dir"]), size=1, mtime=1.0, container="mkv")
    db.add(stale)
    db.flush()
    db.add_all([
        AudioLanguageFlag(file_id=stale.id, stream_index=1, detected_language="und"),
        Ac3ForgeJob(file_id=stale.id, status="success", aac_stream_index=1,
                    audio_track_count=1),
    ])
    db.commit()
    stale_id = stale.id

    outcome = _revert(env["point"].id)

    assert outcome.success is True, outcome.error
    db.expire_all()
    assert db.get(MediaFile, media.id).path == str(env["media_dir"] / "Show.mkv"), (
        "the record was not moved to the restored file")
    assert db.get(MediaFile, stale_id) is None
    assert db.query(AudioLanguageFlag).filter(AudioLanguageFlag.file_id == stale_id).count() == 0
    assert db.query(Ac3ForgeJob).filter(Ac3ForgeJob.file_id == stale_id).count() == 0
