"""
An extracted subtitle answered in a language the settings do not keep.

A subtitle answered in Subtitle Language Review while still in the file goes
by Keep Subtitle Languages in the job the answer queues: one answered German,
with English kept, is dropped (test_language_answers_keep.py). One answered
after its job had extracted it is no longer in the file, and the answer used
to rename it and keep it, so the same answer left a German sidecar or none
depending on when it was given. It is now removed by the answer itself
(answered_subtitles._remove_if_not_kept), by the rule the decision uses
(decision.subtitle_language_kept), and the reply lists it for the Review
page to say so.

Renamed instead, as before: a language kept, Keep Forced Subtitles keeping a
forced one, a regional entry matching it by its language, and a file a revert
point records as changed since the job wrote it. Nothing is removed under
Dry Run Mode, and a removal that fails keeps its question.

Verified by mutation, 8 applied, 8 killed. Each was run first against
the full suite as it stood (3401 tests: these tests absent, and
test_job_finalisation's rename test given French to keep, as it now has),
and five survived it:

  • a sidecar renamed instead of removed      → five tests here, the real
                                                revert among them
  • Keep Forced Subtitles ignored             → the forced test, kept
  • the edit guard ignored                    → the edited-sidecar test
  • the question left after a removal         → the removal test
  • the question removed when removal failed  → the failure test

Three were already killed and are not claimed: removal under Dry Run Mode,
by opening the gate the rename shares (test_subtitle_rename's two dry-run
tests; the dry-run test here pins the removal half); the shared rule not
matching regional entries by language (six regional tests elsewhere; the
regional test here as well); and "removed" listed in audio replies too
(three tests in test_language_answer_during_job that compare an audio
reply whole). The Review page's toast for removals is recorded in
LanguageReviewSection.test.jsx.
"""
import asyncio
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest


def _flagged(tmp_path, name="Show.und.srt", content="extracted"):
    """A file whose untagged subtitle the job extracted, and the question
    about it. No Track row: extraction took the track out of the file, so
    the sidecar is all the question has left (see test_subtitle_rename)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, MediaFile, SubtitleLanguageFlag
    from tests.engine_disposal import dispose_after_test

    mkv = tmp_path / "Show.mkv"
    mkv.write_bytes(b"video")
    srt = tmp_path / name
    srt.write_text(content)

    engine = dispose_after_test(create_engine("sqlite://"))
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    media = MediaFile(path=str(mkv), filename="Show.mkv",
                      directory=str(tmp_path), size=5, mtime=1.0)
    db.add(media)
    db.commit()
    flag = SubtitleLanguageFlag(file_id=media.id, stream_index=2,
                                detected_language="und", extracted_path=str(srt))
    db.add(flag)
    db.commit()
    return SimpleNamespace(db=db, media=media, flag_id=flag.id, srt=srt, folder=tmp_path)


def _answer(case, language, monkeypatch, **cfg):
    """apply_language with these settings, Dry Run off unless given, and the
    reprocess stubbed out."""
    import app.api.routes._language_review as lr
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.subtitle_language import apply_language

    settings = {"dry_run_mode": False, "keep_subtitle_languages": ["eng"],
                "keep_forced_subtitles": False, **cfg}
    monkeypatch.setattr(lr, "get_app_settings", lambda _db: settings)
    monkeypatch.setattr(lr, "_process_file", lambda *a, **k: None)
    return apply_language(ApplyRequest(flag_ids=[case.flag_id], target_language=language),
                          case.db)


def _asked(case):
    from app.database.models import SubtitleLanguageFlag
    return case.db.query(SubtitleLanguageFlag).count()


def _names(case):
    return sorted(p.name for p in case.folder.iterdir())


def test_a_sidecar_answered_in_a_language_not_kept_is_removed(tmp_path, monkeypatch):
    case = _flagged(tmp_path)
    result = _answer(case, "ger", monkeypatch)
    assert _names(case) == ["Show.mkv"]
    assert result["removed"] == [str(case.srt)]
    assert result["errors"] == []
    assert _asked(case) == 0, "the question is still asked"


def test_a_sidecar_answered_in_a_kept_language_is_renamed(tmp_path, monkeypatch):
    case = _flagged(tmp_path)
    result = _answer(case, "eng", monkeypatch)
    assert _names(case) == ["Show.en.srt", "Show.mkv"]
    assert result["removed"] == []
    assert _asked(case) == 0


@pytest.mark.parametrize("keep_forced, left", [
    (True, ["Show.de.forced.srt", "Show.mkv"]),
    (False, ["Show.mkv"]),
])
def test_keep_forced_subtitles_keeps_a_forced_sidecar(tmp_path, monkeypatch, keep_forced, left):
    """The name says forced after the language, as the extraction wrote it,
    and Keep Forced Subtitles keeps a forced subtitle whatever its
    language, as it would have kept the track."""
    case = _flagged(tmp_path, name="Show.und.forced.srt")
    _answer(case, "ger", monkeypatch, keep_forced_subtitles=keep_forced)
    assert _names(case) == left


def test_a_regional_entry_keeps_a_sidecar_of_its_language(tmp_path, monkeypatch):
    """A sidecar records no region, so es-419 keeps one answered Spanish,
    as it keeps a track whose file records none."""
    case = _flagged(tmp_path)
    result = _answer(case, "spa", monkeypatch, keep_subtitle_languages=["eng", "es-419"])
    assert _names(case) == ["Show.es.srt", "Show.mkv"]
    assert result["removed"] == []


def test_dry_run_removes_nothing_and_keeps_the_question(tmp_path, monkeypatch):
    case = _flagged(tmp_path)
    result = _answer(case, "ger", monkeypatch, dry_run_mode=True)
    assert _names(case) == ["Show.mkv", "Show.und.srt"]
    assert result["removed"] == []
    assert _asked(case) == 1


def _recorded(case, size_delta=0):
    """A revert point recording the sidecar as its job's, with the file's
    fingerprint, or a size that differs by size_delta."""
    from app.database.models import RevertPoint

    stat = case.srt.stat()
    manifest = {"version": 2, "path": case.media.path, "container": "mkv",
                "streams": [], "duration": 1.0,
                "created_files": [{"path": str(case.srt), "size": stat.st_size + size_delta,
                                   "mtime": stat.st_mtime}]}
    case.db.add(RevertPoint(file_id=case.media.id, sidecar_path=str(case.folder / "x"),
                            sidecar_size=1, manifest=json.dumps(manifest),
                            original_path=case.media.path,
                            processed_size=5, processed_mtime=1.0))
    case.db.commit()


def test_a_sidecar_edited_since_its_job_is_renamed_not_removed(tmp_path, monkeypatch):
    """A revert leaves a created file that has changed since its job wrote
    it, and so does the answer: someone has made it their own."""
    case = _flagged(tmp_path)
    _recorded(case, size_delta=7)
    result = _answer(case, "ger", monkeypatch)
    assert _names(case) == ["Show.de.srt", "Show.mkv"]
    assert result["removed"] == []


def test_a_sidecar_as_its_job_wrote_it_is_removed(tmp_path, monkeypatch):
    case = _flagged(tmp_path)
    _recorded(case)
    _answer(case, "ger", monkeypatch)
    assert _names(case) == ["Show.mkv"]


def test_a_removal_that_fails_keeps_the_question(tmp_path, monkeypatch):
    import app.api.routes._language_review as lr

    case = _flagged(tmp_path)

    def refuse(_path):
        raise OSError("read-only file system")

    monkeypatch.setattr(lr.os, "remove", refuse)
    result = _answer(case, "ger", monkeypatch)
    assert _names(case) == ["Show.mkv", "Show.und.srt"]
    assert result["removed"] == []
    assert "Show.und.srt could not be removed" in result["errors"][0]["error"]
    assert _asked(case) == 1


def test_a_name_without_its_language_is_left_and_still_asked_about(tmp_path, monkeypatch):
    """Not recognisably the file the question is about, so neither removed
    nor renamed, as the rename already declines it."""
    case = _flagged(tmp_path, name="Show.srt")
    _answer(case, "ger", monkeypatch)
    assert _names(case) == ["Show.mkv", "Show.srt"]
    assert _asked(case) == 1


# ── For real: a revert after the removal ─────────────────────────────────────

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available",
)


class _WS:
    async def broadcast_json(self, *args, **kwargs):
        pass


def _subtitle_streams(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "s", "-show_entries",
         "stream=codec_name", "-of", "json", str(path)],
        capture_output=True, text=True, check=True)
    return len(json.loads(out.stdout)["streams"])


@needs_ffmpeg
def test_a_revert_brings_back_a_removed_subtitle(tmp_path, monkeypatch):
    """
    Movie.mkv with an untagged SubRip track, under Ask, extraction on and
    revert on: the job extracts Movie.und.srt and records it. Answered
    German, with English kept, it is removed. A revert then puts the track
    back in the video from the revert point, passing over the recorded
    sidecar that has gone.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.core.worker as worker
    import app.database.session as session_module
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.subtitle_language import apply_language
    from app.config import settings as app_settings
    from app.core import scanner
    from app.core.revert_restore import restore_revert_point
    from app.database.models import AppSetting, Base, RevertPoint, SubtitleLanguageFlag

    engine = create_engine(f"sqlite:///{tmp_path / 'remuxarr.db'}",
                           connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(tmp_path / "tmp"))
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(tmp_path / "recycle"))
    (tmp_path / "recycle").mkdir()
    library = tmp_path / "library"
    library.mkdir()

    srt_in = tmp_path / "in.srt"
    srt_in.write_text("1\n00:00:00,000 --> 00:00:00,900\nFROM THE RELEASE\n")
    video = library / "Movie.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-i", str(srt_in),
        "-map", "0:v", "-map", "1:a", "-map", "2",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-c:s", "srt", "-metadata:s:a:0", "language=eng",
        "-f", "matroska", str(video)], check=True)

    try:
        with factory() as db:
            for key, value in (("dry_run_mode", False), ("revert_enabled", True),
                               ("fix_undefined_language", "always_ask"),
                               ("extract_text_subtitles_to_srt", True),
                               ("prefer_mp4_container", False),
                               ("keep_audio_languages", ["eng"]),
                               ("keep_subtitle_languages", ["eng"]),
                               ("keep_forced_subtitles", False)):
                db.merge(AppSetting(key=key, value=json.dumps(value)))
            db.commit()
            scanner.scan_library(db, [str(library)], force_probe=True)

        async def run_job():
            job_id = worker._claim_next()
            assert job_id is not None, "no job to extract the subtitle"
            await worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
        asyncio.run(run_job())

        sidecar = library / "Movie.und.srt"
        assert sidecar.exists() and _subtitle_streams(video) == 0, "nothing was extracted"
        with factory() as db:
            scanner.scan_library(db, [str(library)], force_probe=True)
            flag = db.query(SubtitleLanguageFlag).one()
            assert flag.extracted_path == str(sidecar)
            result = apply_language(ApplyRequest(flag_ids=[flag.id], target_language="ger"), db)
        assert result["removed"] == [str(sidecar)], result
        assert not sidecar.exists()

        with factory() as db:
            point_id = db.query(RevertPoint).one().id
        outcome = asyncio.run(restore_revert_point(point_id))
        assert outcome.success, outcome.error
        assert _subtitle_streams(video) == 1, "the revert did not bring the subtitle back"
        assert sorted(p.name for p in library.iterdir()) == ["Movie.mkv"]
    finally:
        engine.dispose()
