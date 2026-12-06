"""
Restore Renamed Subtitle Files: giving back the names sidecar_names
changed at a path change, once that is safe (sidecar_restore).

Safe means Sonarr or Radarr has scanned since: until then the original
name is the path they hold for the old video, and a file put back there is
recycled at that scan. These tests stand in for the service with a fake
arr_get answering the file records, and check what the restore does with
each answer: the files, the records, the rescan and Plex.

Verified by mutation, 18 applied, 18 killed. The baseline was the suite
before these tests, with test_settings_schema.py listing the new key among
the settings MaintenanceSection.jsx renders, which that test demands, over
the files that read the settings contract or the scheduler. 16 survived it.
Two were already killed and are claimed by no test here: the key left out
of KNOWN_KEYS (test_settings_export.py) and the scheduled scan's own run
left out (test_scheduler.py's real loop). Killed here:

  • no service check at all                → still knows only the old file
  • a record matched by file name          → same name in another folder
  • no minimum age                         → within half an hour
  • a changed file, or a taken original
    name, restored anyway                  → can no longer be judged
  • the record kept after a restore        → comes back once Sonarr has it
  • the revert point not following         → follows the name back
  • restoring with the setting off         → the scheduled-scan test
  • an unconnected service taken as a yes  → without Sonarr connected
  • the path not translated                → asked about in Sonarr's terms
  • no rescan, or no Plex refresh          → comes back once Sonarr has it
  • dry run ignored                        → dry run renames nothing
  • Radarr asked at Sonarr's endpoint      → Radarr is asked about a movie
  • the default left out                   → off by default
  • an HTTP error left unclosed            → fails the run, reported by
                                             pytest against the test after
                                             the failing-Sonarr one, as an
                                             unraisable is reported at the
                                             next phase
"""
import gc
import json
import os
import urllib.error
from datetime import timedelta
from types import SimpleNamespace

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch):
    """X.mp4 converted from X.mkv, its X.en.srt renamed to X.eng.srt an hour
    ago, a Sonarr job for series 7 on record, and Sonarr, the rescan and
    Plex faked."""
    from sqlalchemy.orm import sessionmaker

    import app.core.plex as plex
    import app.core.radarr as radarr
    import app.core.sidecar_restore as restore
    import app.core.sonarr as sonarr
    from app.core.timeutil import utcnow
    from app.database.models import Base, MediaFile, QueueItem, RenamedSidecar
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    video = tmp_path / "X.mp4"
    video.write_text("video")
    renamed = tmp_path / "X.eng.srt"
    renamed.write_text("subtitle")
    stat = os.stat(renamed)
    with factory() as db:
        media = MediaFile(path=str(video), filename="X.mp4", directory=str(tmp_path),
                          size=1, mtime=1.0)
        db.add(media)
        db.commit()
        db.add(QueueItem(file_id=media.id, status="completed", sonarr_series_id=7))
        db.add(RenamedSidecar(file_id=media.id, original_path=str(tmp_path / "X.en.srt"),
                              renamed_path=str(renamed),
                              from_video_path=str(tmp_path / "X.mkv"),
                              video_path=str(video), size=stat.st_size,
                              mtime=stat.st_mtime,
                              renamed_at=utcnow() - timedelta(hours=1)))
        db.commit()
        file_id = media.id

    state = SimpleNamespace(records=[{"path": str(video)}], asked=[], rescans=[],
                            plex=[], error=None)

    def arr_get(url, key, path, params):
        state.asked.append((path, params))
        if state.error is not None:
            raise state.error
        return state.records
    monkeypatch.setattr(restore, "arr_get", arr_get)
    monkeypatch.setattr(sonarr, "notify_sonarr",
                        lambda url, key, sid: state.rescans.append(("sonarr", sid)))
    monkeypatch.setattr(radarr, "notify_radarr",
                        lambda url, key, mid: state.rescans.append(("radarr", mid)))
    monkeypatch.setattr(plex, "refresh_in_background",
                        lambda cfg, paths, context: state.plex.append(list(paths)))

    cfg = {"sonarr_enabled": True, "sonarr_url": "http://sonarr:8989",
           "sonarr_api_key": "k"}

    def run(**overrides):
        return restore.restore_renamed_sidecars(factory, {**cfg, **overrides})

    def rows():
        with factory() as db:
            return [(os.path.basename(r.original_path), os.path.basename(r.renamed_path))
                    for r in db.query(RenamedSidecar)]

    def names():
        return sorted(os.listdir(tmp_path))

    return SimpleNamespace(path=tmp_path, Session=factory, file_id=file_id, video=video,
                           renamed=renamed, state=state, run=run, rows=rows, names=names)


def test_a_name_comes_back_once_sonarr_has_the_new_file(env):
    restored = env.run()

    assert [(os.path.basename(a), os.path.basename(b)) for a, b in restored] == \
        [("X.eng.srt", "X.en.srt")]
    assert env.names() == ["X.en.srt", "X.mp4"]
    assert env.rows() == []
    assert env.state.asked == [("/api/v3/episodefile", {"seriesId": 7})]
    assert env.state.rescans == [("sonarr", 7)], "Sonarr was not asked to link the name"
    assert env.state.plex == [[str(env.video)]], "Plex was not told"


def test_not_while_sonarr_still_knows_only_the_old_file(env):
    """Its scan has not run: X.en.srt is still linked to X.mkv there."""
    env.state.records = [{"path": str(env.path / "X.mkv")}]

    assert env.run() == []

    assert env.names() == ["X.eng.srt", "X.mp4"]
    assert env.rows() == [("X.en.srt", "X.eng.srt")], "the record was dropped"
    assert env.state.rescans == []


def test_a_record_with_the_same_name_in_another_folder_does_not_count(env):
    """The full path, as arr_quality matches it: Season 2's X.mp4 is not
    this one."""
    env.state.records = [{"path": str(env.path / "Season 2" / "X.mp4")}]

    assert env.run() == []
    assert env.names() == ["X.eng.srt", "X.mp4"]


def test_not_within_half_an_hour_of_the_rename(env):
    """Radarr deals with a deleted file's subtitles after the delete, on a
    thread pool, so its new record can show first."""
    from app.core.timeutil import utcnow
    from app.database.models import RenamedSidecar
    with env.Session() as db:
        db.query(RenamedSidecar).update({"renamed_at": utcnow() - timedelta(minutes=29)})
        db.commit()

    assert env.run() == []

    assert env.names() == ["X.eng.srt", "X.mp4"]
    assert env.state.asked == [], "the service was asked about a rename too new"
    assert env.rows() == [("X.en.srt", "X.eng.srt")]


def test_nothing_without_sonarr_connected(env):
    assert env.run(sonarr_enabled=False) == []

    assert env.names() == ["X.eng.srt", "X.mp4"]
    assert env.rows() == [("X.en.srt", "X.eng.srt")]


def test_nothing_for_a_file_with_no_known_id(env):
    """Remuxarr cannot tell a file Sonarr does not manage from one whose
    Container Paths are wrong, so it keeps the safe name."""
    from app.database.models import QueueItem
    with env.Session() as db:
        db.query(QueueItem).update({"sonarr_series_id": None})
        db.commit()

    assert env.run() == []
    assert env.names() == ["X.eng.srt", "X.mp4"]
    assert env.rows() == [("X.en.srt", "X.eng.srt")]


def test_sonarr_failing_leaves_it_for_next_time(env):
    env.state.error = urllib.error.HTTPError("http://sonarr", 503, "down", {}, None)

    assert env.run() == []

    assert env.names() == ["X.eng.srt", "X.mp4"]
    assert env.rows() == [("X.en.srt", "X.eng.srt")]
    # Collected here, so an error left unclosed fails this test (pytest.ini
    # makes 3.14's warning an error) rather than whichever runs next.
    env.state.error = None
    gc.collect()


def test_the_setting_is_off_by_default_and_takes_only_true_or_false():
    from app.api.routes.settings import setting_problem
    from app.database.session import DEFAULT_APP_SETTINGS

    assert DEFAULT_APP_SETTINGS["restore_renamed_subtitles"] is False
    assert setting_problem("restore_renamed_subtitles", True) is None
    assert setting_problem("restore_renamed_subtitles", "true") is not None


def test_radarr_is_asked_about_a_movie(env):
    from app.database.models import QueueItem
    with env.Session() as db:
        db.query(QueueItem).update({"sonarr_series_id": None, "radarr_movie_id": 3})
        db.commit()

    env.run(sonarr_enabled=False, radarr_enabled=True, radarr_url="http://radarr:7878",
            radarr_api_key="k")

    assert env.state.asked == [("/api/v3/moviefile", {"movieId": 3})]
    assert env.names() == ["X.en.srt", "X.mp4"]
    assert env.state.rescans == [("radarr", 3)]


def test_the_path_is_asked_about_in_sonarrs_terms(env):
    """Sonarr sees the library at /data/tv where Remuxarr sees the folder."""
    env.state.records = [{"path": "/data/tv/X.mp4"}]

    env.run(sonarr_path_prefix_local=str(env.path), sonarr_path_prefix_remote="/data/tv")

    assert env.names() == ["X.en.srt", "X.mp4"]


@pytest.mark.parametrize("change", ["edited", "deleted", "name taken", "video moved"])
def test_a_rename_that_can_no_longer_be_judged_keeps_its_name(env, change):
    """The file was replaced or edited, removed, its old name is taken, or
    the video went somewhere else: the record goes and the name stays."""
    from app.database.models import MediaFile
    if change == "edited":
        env.renamed.write_text("a subtitle Bazarr downloaded since")
    elif change == "deleted":
        env.renamed.unlink()
    elif change == "name taken":
        (env.path / "X.en.srt").write_text("another")
    else:
        with env.Session() as db:
            db.query(MediaFile).update({"path": str(env.path / "Y.mp4")})
            db.commit()
    before = env.names()

    assert env.run() == []

    assert env.names() == before
    assert env.rows() == []
    assert env.state.asked == []


def test_dry_run_renames_nothing(env):
    assert env.run(dry_run_mode=True) == []

    assert env.names() == ["X.eng.srt", "X.mp4"]
    assert env.rows() == [("X.en.srt", "X.eng.srt")]


def test_a_revert_point_follows_the_name_back(env):
    from app.database.models import RevertPoint
    with env.Session() as db:
        db.add(RevertPoint(file_id=env.file_id, sidecar_path="/r/1",
                           original_path=str(env.path / "X.mkv"),
                           manifest=json.dumps({"created_files": [
                               {"path": str(env.renamed), "size": 8, "mtime": 1.0}]})))
        db.commit()

    env.run()

    with env.Session() as db:
        (point,) = db.query(RevertPoint).all()
        paths = [e["path"] for e in json.loads(point.manifest)["created_files"]]
    assert paths == [str(env.path / "X.en.srt")]


# ── With the scheduled scan ──────────────────────────────────────────────────

@pytest.mark.parametrize("on", [True, False])
def test_a_scheduled_scan_restores_afterwards_only_with_the_setting_on(monkeypatch, on):
    import app.api.routes.scan as scan_route
    import app.core.scheduler as scheduler
    import app.core.sidecar_restore as restore

    calls = []
    monkeypatch.setattr(scan_route, "_run_scan", lambda *a: calls.append(("scan", a)))
    monkeypatch.setattr(restore, "restore_renamed_sidecars",
                        lambda factory, cfg: calls.append(("restore", cfg["restore_renamed_subtitles"])))
    monkeypatch.setattr(scheduler, "get_app_settings",
                        lambda db: {"restore_renamed_subtitles": on})
    monkeypatch.setattr(scheduler, "SessionLocal",
                        lambda: SimpleNamespace(close=lambda: None))

    scheduler._scheduled_scan(["/media"], False, "loop")

    assert calls == [("scan", (["/media"], False, "loop"))] + ([("restore", True)] if on else [])
