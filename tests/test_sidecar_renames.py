"""
Subtitle files renamed when a job changes their video's path (item 36).

Sonarr and Radarr key an extra file's record on its path alone. When a
rescan finds an episode file's path gone, every extra linked to it whose
path still holds a file goes to their Recycle Bin, or is deleted outright
with none set (sidecar_names says where in their source). A conversion
from MKV to MP4 changes the path, and the rescan Remuxarr itself asks for
after the job found every subtitle beside the MP4 still at a name linked to
the MKV. Reported by the user: both .srt files of an episode were in
Sonarr's Recycle Bin after Re-process converted it.

So what is measured here is the folder at the moment Remuxarr asks for the
rescan: notify_sonarr is replaced by a recorder that lists it when called,
and the jobs are real, with real FFmpeg. The first three tests were written
against 06a8f17, before the fix, and each failed there on its "still at the
name" assertion, with the setup assertions before it passing. The Sonarr
side is not run here: it was read in their source, and the user's own trial
on a real Sonarr (renaming .en.srt to .eng.srt at the swap kept the file
and linked it to the MP4) agreed with it.

Verified by mutation, 27 applied, 27 killed. The baseline was the suite
before this commit's tests: 06a8f17's, with test_media_file_deletion.py
seeding the new table (its own guard demands every referencing table is
seeded) and the four tests in test_existing_subtitle_files.py that pinned
the old names deselected, run over the 13 test files that reach this code
(the files the measurement before the fix found with a path change and a
sidecar beside the file, and the rename, deletion, clear-data, On Rename and
Language Review modules); the same scope afterwards. 24 survived it. Three
were already killed and are claimed by no test here: fresh extractions
renamed too (test_mp4_from_matroska.py's extraction test), the
delete-related line left out (test_media_file_deletion.py's schema test)
and the swap record without the names (test_crash_after_swap.py's
converted case). Killed here unless another module is named:

  • the job not renaming at all            → test_existing_subtitle_files.py
                                             (the four real jobs)
  • only sidecars the job extracted held   → the same, and recovery
  • startup recovery not renaming,
    without the names falling back to none,
    its created files and its captured
    point not following (four mutants)     → test_crash_after_swap.py
  • the stem matched without its dot       → only files named after it
  • the /T form                            → the names, and the real jobs
  • the last code instead of the first     → the names (en.hi)
  • markers and copy numbers dropped       → the names
  • a name holding a file overwritten      → numbered past
  • names held before free to take         → held before stays taken
  • revert points in the database, and the
    point being captured, not following    → follows the rename; a revert
                                             still removes an extraction
  • no record written                      → the record tests
  • Language Review ignoring a name waiting → does not take it
  • On Rename dropping every record, or
    keeping one it cannot follow           → carries a pending rename
  • the database wipe leaving the records  → test_clear_database.py
  • the files the job created not followed → test_existing_subtitle_files.py
                                             (embedded first)
  • a pending rename not going back        → goes back when the video returns
  • names waiting to be put back free      → a name waiting is not taken
  • the names taken after make_room        → test_existing_subtitle_files.py
  • renaming beside an original replaced
    after the swap                         → test_source_file_preservation.py

Retired rather than run: a Language Review question's extracted_path
following the rename. Its sidecar always carries "und", which has no other
form and is never renamed, so the update could not run and was removed.
Not run: the rename moved after the rescan. The rescan is sent by
_after_job, which runs only once complete() has returned, and there is
nothing there to rename with; the at-rescan assertions pin the order as it
stands.

Then a revert that changes the path back, which renames the same way.
Verified by mutation, 6 applied, 5 killed, 1 equivalent. Baseline: the
tests before these (the commit above's), with the three that pinned a
revert leaving the names alone deselected, over the same scope plus
test_revert_execution.py, test_revert_no_sidecar.py and
test_revert_multiple_jobs.py. The revert not renaming, and renaming beside
a processed file it could not remove, survived it and are killed here
(the revert tests; could not remove the processed file). Three were
already killed by the tests of the commit above and are claimed by none
here: renaming before the files the job created are removed (a revert
still removes an extraction a later job renamed), and in the shared code a
pending rename going back but keeping its record, or not going back at all
(goes back when the video returns). Equivalent: listing the subtitles
beside the destination rather than the processed file, as
restore_destination keeps the processed file's folder and stem.

Then a region leaving the name when its code becomes three letters, as
Jellyfin reads none there. Verified by mutation, 3 applied, 3 killed, all by
the names. Baseline: the suite before, with the one pin this changes
(X.es-419.srt) brought to X.spa.srt. That pin alone catches the region kept
as it was; the other two survived all of it:

  • the region kept on three letters       → the names (es-419, pt-BR,
                                             zh-Hant-TW), and the pair
  • the region dropped on two letters too  → the names (spa-419)
  • no check that the code has another form → the names (fil-PH)

Then nothing but a region or a script leaving it, as the change above took
whatever followed the hyphen: "en-forced" lost "forced". Verified by
mutation, 7 applied, 7 killed, all by the names. Baseline: this module
before, the only one of the suite's whose tests reach the changed lines
(recorded over a full run). Five survived it; a script kept, and a region
after a script kept, were caught there by X.zh-Hant-TW.srt:

  • whatever follows the code dropped        → the names (en-forced and the
                                               rest), and the forced one
                                               beside the full one
  • cc and hi taken as regions               → the names (en-hi, en-cc)
  • any word of four letters dropped         → the names (en-full)
  • a region kept before another word        → the names (pt-BR-forced)
  • a script known in one case only          → the names (zh-hans)
  • a script kept                            → the names (zh-Hant-TW)
  • a region after a script kept             → the names (zh-Hant-TW)

The three mutants of the change above were run again on this code and
killed.

Then the number that keeps two names apart going before the language
(X.2.en.srt) in all four places that number a file: extraction, a file moved
aside for embedded first, Language Review and the rename here. Verified by
mutation, 12 applied, 12 killed. Baseline: this code with the suite before,
the names it pins brought to the new order, over the seven modules whose
tests reach numbered_form (recorded over a full run). Those pins caught the
number put last again at extraction and in the shared rule, a number already
in front kept beside the new one, counting from 1 in either loop, and the
wrong video named by embedded first or by Language Review. Killed only by
tests added with it:

  • a number ending the video's own name
    taken for the subtitle's               → the numbers (X.2024), and
                                             test_existing_subtitle_files.py
  • the old order's number kept            → the numbers (X.en.5)
  • no check that the file is named after
    the video                              → the numbers (X2, Other), and
                                             test_subtitle_rename.py
  • that check without its dot             → the numbers (X2)
  • names planned for other files not
    avoided when numbering                 → three subtitles of one language

The last one had survived since the rename was written: the second and third
of three would have been given one name, and the second file lost. Five
mutants recorded before were run again where their code moved, and killed:
the disk ignored when numbering, the job's own targets not avoided (at the
call and in the loop), names compared with their case
(test_existing_subtitle_files.py) and names held before free to take (here).
"""
import asyncio
import json
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="needs real ffmpeg and ffprobe",
)

needs_mkvtoolnix = pytest.mark.skipif(
    shutil.which("mkvmerge") is None or shutil.which("mkvpropedit") is None,
    reason="needs real mkvmerge and mkvpropedit",
)

SRT = "1\n00:00:00,000 --> 00:00:00,900\n{}\n"


class _WS:
    async def broadcast_json(self, payload):
        pass


async def _nothing(*a, **k):
    return None


def _video(path, *, subtitles):
    """A real MKV with English audio and an English SubRip track for each
    entry of `subtitles`, holding that entry's text."""
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=1"]
    for n, text in enumerate(subtitles):
        srt = f"{path}.{n}.input.srt"
        with open(srt, "w") as f:
            f.write(SRT.format(text))
        cmd += ["-i", srt]
    cmd += ["-map", "0:v", "-map", "1:a", "-metadata:s:a:0", "language=eng"]
    for n in range(len(subtitles)):
        cmd += ["-map", f"{n + 2}:s", f"-metadata:s:s:{n}", "language=eng"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-c:s", "srt", str(path)]
    subprocess.run(cmd, check=True)
    for n in range(len(subtitles)):
        os.remove(f"{path}.{n}.input.srt")
    return path


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """A file-backed database the job's sessions all use, Sonarr set up and
    its rescan recorded with the folder as it was, and revert points on."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.core.worker as worker
    import app.database.session as session_module
    from app.config import settings as app_settings
    from app.database.models import AppSetting, Base
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(create_engine(
        f"sqlite:///{tmp_path / 'remuxarr.db'}",
        connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(tmp_path / "tmp"))
    monkeypatch.setattr(app_settings, "RECYCLE_DIR", str(tmp_path / "recycle"))
    (tmp_path / "recycle").mkdir()
    library = tmp_path / "library"
    library.mkdir()

    rescans = []
    monkeypatch.setattr(worker, "notify_sonarr",
                        lambda url, key, series_id: rescans.append(sorted(os.listdir(library))))
    monkeypatch.setattr(worker, "restore_episode_quality", lambda *a, **k: None)
    monkeypatch.setattr(worker, "_trigger_plex_notify", _nothing)

    def setting(key, value):
        with factory() as db:
            db.merge(AppSetting(key=key, value=json.dumps(value)))
            db.commit()

    for key, value in {"dry_run_mode": False, "revert_enabled": True,
                       "sonarr_enabled": True, "sonarr_url": "http://sonarr:8989",
                       "sonarr_api_key": "k"}.items():
        setting(key, value)

    yield SimpleNamespace(Session=factory, worker=worker, library=library,
                          rescans=rescans, setting=setting)


def _run(lib, path):
    """Queue path as a Sonarr file, run its job and what follows it, and
    wait for the rescan task the job leaves behind."""
    from app.core import scanner

    with lib.Session() as db:
        item = scanner.queue_single_file(db, str(path), sonarr_series_id=7)
        assert item is not None and item.status == "pending", "nothing was queued"

    async def go():
        job_id = lib.worker._claim_next()
        await lib.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
        pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        await asyncio.gather(*pending)
    asyncio.run(go())


def _records(lib):
    from app.database.models import RenamedSidecar
    with lib.Session() as db:
        return sorted((os.path.basename(r.original_path), os.path.basename(r.renamed_path),
                       os.path.basename(r.from_video_path), os.path.basename(r.video_path))
                      for r in db.query(RenamedSidecar))


# ── A real job ───────────────────────────────────────────────────────────────

@needs_ffmpeg
def test_a_reprocess_that_converts_renames_the_sidecars_an_earlier_job_extracted(lib):
    """
    The user's case. Job 1, Prefer MP4 Container off, extracts the subtitle
    and keeps the MKV, and the rescan after it links Show - S01E01.en.srt
    to the MKV. Re-process with it on converts to MP4; the rescan after
    that finds the MKV gone, and the subtitle must not be at that name.
    """
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=["EXTRACTED"])
    lib.setting("prefer_mp4_container", False)
    _run(lib, video)
    assert lib.rescans[-1] == ["Show - S01E01.en.srt", "Show - S01E01.mkv"]

    lib.setting("prefer_mp4_container", True)
    _run(lib, video)

    at_rescan = lib.rescans[-1]
    assert "Show - S01E01.mp4" in at_rescan and "Show - S01E01.mkv" not in at_rescan
    assert "Show - S01E01.en.srt" not in at_rescan, (
        "the sidecar is still at the name Sonarr linked to the MKV when the "
        f"rescan is asked for: {at_rescan}")
    assert "EXTRACTED" in (lib.library / "Show - S01E01.eng.srt").read_text()
    assert _records(lib) == [("Show - S01E01.en.srt", "Show - S01E01.eng.srt",
                              "Show - S01E01.mkv", "Show - S01E01.mp4")]


@needs_ffmpeg
def test_a_conversion_renames_a_downloaded_sidecar(lib):
    """One Remuxarr did not write (Bazarr's, or Sonarr's own import) is
    linked to the MKV the same way."""
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=[])
    (lib.library / "Show - S01E01.en.srt").write_text(SRT.format("DOWNLOADED"))

    _run(lib, video)

    at_rescan = lib.rescans[-1]
    assert "Show - S01E01.mp4" in at_rescan and "Show - S01E01.mkv" not in at_rescan
    assert "Show - S01E01.en.srt" not in at_rescan, at_rescan
    assert "DOWNLOADED" in (lib.library / "Show - S01E01.eng.srt").read_text()


@needs_ffmpeg
def test_a_subtitle_the_conversion_extracts_keeps_its_name(lib):
    """Extracted onto a name that held nothing, it is new to Sonarr, which
    cannot have linked it to the MKV; the one beside it is renamed."""
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=["EXTRACTED"])
    (lib.library / "Show - S01E01.fr.srt").write_text(SRT.format("DOWNLOADED"))

    _run(lib, video)

    assert lib.rescans[-1] == ["Show - S01E01.en.srt", "Show - S01E01.fre.srt",
                               "Show - S01E01.mp4"]
    assert _records(lib) == [("Show - S01E01.fr.srt", "Show - S01E01.fre.srt",
                              "Show - S01E01.mkv", "Show - S01E01.mp4")]


@needs_ffmpeg
def test_a_job_that_keeps_the_path_renames_nothing(lib):
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=["EXTRACTED"])
    (lib.library / "Show - S01E01.fr.srt").write_text(SRT.format("DOWNLOADED"))
    lib.setting("prefer_mp4_container", False)

    _run(lib, video)

    assert lib.rescans[-1] == ["Show - S01E01.en.srt", "Show - S01E01.fr.srt",
                               "Show - S01E01.mkv"]
    assert _records(lib) == []


@needs_ffmpeg
def test_a_revert_still_removes_an_extraction_a_later_job_renamed(lib):
    """
    Job 1 created Show - S01E01.en.srt, and its revert point records it so
    a revert can take it away again once the subtitle is back in the
    video. Job 2's conversion renamed it; the point has to follow, or the
    revert leaves the subtitle twice, embedded and beside the file.
    """
    from app.core.revert_restore import restore_revert_point
    from app.database.models import RevertPoint

    video = _video(lib.library / "Show - S01E01.mkv", subtitles=["EXTRACTED"])
    lib.setting("prefer_mp4_container", False)
    _run(lib, video)
    lib.setting("prefer_mp4_container", True)
    _run(lib, video)
    assert (lib.library / "Show - S01E01.eng.srt").exists()

    with lib.Session() as db:
        point_id = db.query(RevertPoint).one().id
    outcome = asyncio.run(restore_revert_point(point_id))

    assert outcome.success, outcome.error
    assert sorted(os.listdir(lib.library)) == ["Show - S01E01.mkv"]


@needs_ffmpeg
@needs_mkvtoolnix
def test_an_extracted_regional_subtitle_is_named_by_it_until_a_conversion(lib):
    """
    Latin American and European Spanish, from the file's own tags: the
    region is in the name the job writes, beside the right text. Converting
    the file later renames both to three letters, where there is no region
    to read, with neither text lost.
    """
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=["LATINO", "CASTELLANO"])
    subprocess.run(["mkvpropedit", "-q", str(video),
                    "--edit", "track:s1", "--set", "language=spa", "--set", "language-ietf=es-419",
                    "--edit", "track:s2", "--set", "language=spa", "--set", "language-ietf=es-ES"],
                   check=True)
    lib.setting("keep_subtitle_languages", ["spa"])
    lib.setting("prefer_mp4_container", False)
    _run(lib, video)

    def text(name):
        return (lib.library / f"Show - S01E01.{name}.srt").read_text()
    assert lib.rescans[-1] == ["Show - S01E01.es-419.srt", "Show - S01E01.es.srt",
                               "Show - S01E01.mkv"]
    assert "LATINO" in text("es-419") and "CASTELLANO" in text("es")

    lib.setting("prefer_mp4_container", True)
    _run(lib, video)

    assert lib.rescans[-1] == ["Show - S01E01.2.spa.srt", "Show - S01E01.mp4",
                               "Show - S01E01.spa.srt"]
    assert "LATINO" in text("spa") and "CASTELLANO" in text("2.spa")


# ── A revert ─────────────────────────────────────────────────────────────────

def _revert(lib):
    """The real revert, then what the revert route runs after it
    (notify_after_revert), waiting for the rescan task it leaves."""
    from app.core.revert_restore import restore_revert_point
    from app.database.models import RevertPoint

    with lib.Session() as db:
        point = db.query(RevertPoint).one()
        point_id, file_id = point.id, point.file_id

    async def go():
        outcome = await restore_revert_point(point_id)
        assert outcome.success, outcome.error
        await lib.worker.notify_after_revert(file_id, outcome.restored_path)
        pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        await asyncio.gather(*pending)
    asyncio.run(go())


@needs_ffmpeg
def test_a_revert_that_changes_the_path_renames_the_sidecars(lib):
    """The revert puts the MKV back and removes the MP4, and a subtitle
    downloaded after the job is linked to the MP4 by then. Written against
    06a8f17 with the others, and failing there the same way."""
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=[])
    _run(lib, video)
    assert (lib.library / "Show - S01E01.mp4").exists()
    (lib.library / "Show - S01E01.fr.srt").write_text(SRT.format("BONJOUR"))

    _revert(lib)

    at_rescan = lib.rescans[-1]
    assert "Show - S01E01.mkv" in at_rescan and "Show - S01E01.mp4" not in at_rescan
    assert "Show - S01E01.fr.srt" not in at_rescan, (
        "the sidecar is still at the name Sonarr linked to the MP4 when the "
        f"revert's rescan is asked for: {at_rescan}")
    assert "BONJOUR" in (lib.library / "Show - S01E01.fre.srt").read_text()
    assert _records(lib) == [("Show - S01E01.fr.srt", "Show - S01E01.fre.srt",
                              "Show - S01E01.mp4", "Show - S01E01.mkv")]


@needs_ffmpeg
def test_a_revert_gives_a_renamed_sidecar_its_name_back(lib):
    """The conversion renamed the downloaded subtitle; the revert brings back
    the MKV that name was linked to, so the name comes back with it, and
    nothing is left to put back later."""
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=[])
    (lib.library / "Show - S01E01.en.srt").write_text(SRT.format("DOWNLOADED"))
    _run(lib, video)
    assert (lib.library / "Show - S01E01.eng.srt").exists()

    _revert(lib)

    assert lib.rescans[-1] == ["Show - S01E01.en.srt", "Show - S01E01.mkv"]
    assert "DOWNLOADED" in (lib.library / "Show - S01E01.en.srt").read_text()
    assert _records(lib) == []


@needs_ffmpeg
def test_a_revert_that_keeps_the_path_renames_nothing(lib):
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=["EXTRACTED"])
    (lib.library / "Show - S01E01.fr.srt").write_text(SRT.format("DOWNLOADED"))
    lib.setting("prefer_mp4_container", False)
    _run(lib, video)

    _revert(lib)

    assert lib.rescans[-1] == ["Show - S01E01.fr.srt", "Show - S01E01.mkv"]
    assert _records(lib) == []


@needs_ffmpeg
def test_a_revert_that_could_not_remove_the_processed_file_renames_nothing(lib, monkeypatch):
    """Something replaced the MP4 between the revert's swap and its removal
    (Sonarr importing an upgrade, say), so it stays, and with it the record
    Sonarr links the subtitle to."""
    import app.core.revert_restore as revert_restore
    video = _video(lib.library / "Show - S01E01.mkv", subtitles=[])
    _run(lib, video)
    (lib.library / "Show - S01E01.fr.srt").write_text(SRT.format("BONJOUR"))
    real = revert_restore.run_staged_subprocess

    async def run(*args, **kwargs):
        result = await real(*args, **kwargs)
        (lib.library / "Show - S01E01.mp4").write_bytes(b"an upgrade")
        return result
    monkeypatch.setattr(revert_restore, "run_staged_subprocess", run)

    _revert(lib)

    assert lib.rescans[-1] == ["Show - S01E01.fr.srt", "Show - S01E01.mkv",
                               "Show - S01E01.mp4"]
    assert _records(lib) == []


# ── The names ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, expected", [
    ("X.en.srt", "X.eng.srt"),
    ("X.de.srt", "X.ger.srt"),               # ISO 639-2/B, which Plex reads
    ("X.eng.srt", "X.en.srt"),               # the user's own three-letter name
    ("X.deu.srt", "X.de.srt"),               # /T read as well
    ("X.en.forced.sdh.2.srt", "X.eng.forced.sdh.2.srt"),
    ("X.2.en.forced.sdh.srt", "X.2.eng.forced.sdh.srt"),
    ("X.en.hi.srt", "X.eng.hi.srt"),         # the first code: hi is Bazarr's flag
    ("X.1.en.srt", "X.1.eng.srt"),           # Sonarr's copy number comes first
    ("X.es-419.srt", "X.spa.srt"),           # no region on three letters:
    ("X.pt-BR.sdh.srt", "X.por.sdh.srt"),    # Jellyfin reads none there
    ("X.zh-Hant-TW.srt", "X.chi.srt"),
    ("X.spa-419.srt", "X.es-419.srt"),       # and kept on two, where it does
    ("X.fil-PH.srt", None),                  # no two-letter code, region or not
    ("X.zh-hans.srt", "X.chi.srt"),          # a script, in either case
    ("X.en-forced.srt", "X.eng-forced.srt"),   # not a region: it says what
    ("X.en-commentary.srt", "X.eng-commentary.srt"),   # the file is
    ("X.en-full.srt", "X.eng-full.srt"),     # four letters, and no script
    ("X.en-hi.srt", "X.eng-hi.srt"),         # two, as a region has, but flags
    ("X.en-cc.srt", "X.eng-cc.srt"),
    ("X.pt-BR-forced.srt", "X.por-forced.srt"),   # the region alone goes
    ("X.EN.SRT", "X.eng.SRT"),
    ("X.en.idx", "X.eng.idx"),
    ("X.en.utf-8", "X.eng.utf-8"),
    ("X.srt", None),                         # no code
    ("X.forced.srt", None),
    ("X.und.srt", None),                     # no other form
    ("X.fil.srt", None),                     # no two-letter code
    ("X.en.nfo", None),                      # not a subtitle
])
def test_the_other_form_of_a_name(name, expected):
    from app.core.sidecar_names import other_form

    got = other_form(os.path.join("/lib", name), "/lib/X.mkv")

    assert got == (os.path.join("/lib", expected) if expected else None)


@pytest.mark.parametrize("name, video, expected", [
    ("X.en.srt", "X.mkv", "X.2.en.srt"),
    ("X.en.forced.sdh.srt", "X.mkv", "X.2.en.forced.sdh.srt"),
    ("X.es-419.srt", "X.mkv", "X.2.es-419.srt"),
    ("X.en.ass", "X.mkv", "X.2.en.ass"),
    ("X.5.en.srt", "X.mkv", "X.2.en.srt"),     # one number, not two
    ("X.en.5.srt", "X.mkv", "X.2.en.srt"),     # the order before this one
    ("X.2024.en.srt", "X.2024.mkv", "X.2024.2.en.srt"),   # the film's own
    ("X2.en.srt", "X.mkv", "X2.en.2.srt"),     # another video's subtitle,
    ("Other.en.srt", "X.mkv", "Other.en.2.srt"),   # never renamed to this one's
])
def test_a_number_goes_between_the_videos_name_and_the_language(
        tmp_path, name, video, expected):
    """Sonarr and Radarr lose the language of X.en.2.srt: see numbered_form."""
    from app.core.sidecar_names import next_free_name

    got = next_free_name(str(tmp_path / name), str(tmp_path / video))

    assert got == str(tmp_path / expected)


def test_only_files_named_after_the_video_are_its_sidecars(tmp_path):
    from app.core.sidecar_names import sidecars_beside

    for name in ("X.en.srt", "X.srt", "X2.en.srt", "X.nfo", "Y.en.srt"):
        (tmp_path / name).write_text("")
    (tmp_path / "X.en.ass").mkdir()

    found = sidecars_beside(str(tmp_path / "X.mkv"))

    assert [os.path.basename(p) for p in found] == ["X.en.srt", "X.srt"]


# ── Renaming, without a job ──────────────────────────────────────────────────

@pytest.fixture
def folder(tmp_path):
    """A folder holding X.mp4 after a conversion from X.mkv, a database
    with X's record, and a helper that writes subtitles beside it."""
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, MediaFile
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as db:
        media = MediaFile(path=str(tmp_path / "X.mp4"), filename="X.mp4",
                          directory=str(tmp_path), size=1, mtime=1.0)
        db.add(media)
        db.commit()
        file_id = media.id
    (tmp_path / "X.mp4").write_text("video")

    def put(*names):
        for name in names:
            (tmp_path / name).write_text(f"text of {name}")
        return [str(tmp_path / n) for n in names]

    def rename(held, old="X.mkv", new="X.mp4"):
        from app.core.sidecar_names import rename_after_path_change
        pairs = rename_after_path_change(factory, file_id, str(tmp_path / old),
                                         str(tmp_path / new), held)
        return [(os.path.basename(a), os.path.basename(b)) for a, b in pairs]

    def records():
        from app.database.models import RenamedSidecar
        with factory() as db:
            return sorted((os.path.basename(r.original_path), os.path.basename(r.renamed_path),
                           os.path.basename(r.from_video_path), os.path.basename(r.video_path))
                          for r in db.query(RenamedSidecar))

    return SimpleNamespace(path=tmp_path, Session=factory, file_id=file_id,
                           put=put, rename=rename, records=records,
                           text=lambda n: (tmp_path / n).read_text())


def test_a_new_name_that_holds_a_file_is_numbered_past(folder):
    held = folder.put("X.en.srt")
    folder.put("X.eng.srt")      # arrived after the snapshot: not held

    assert folder.rename(held) == [("X.en.srt", "X.2.eng.srt")]
    assert folder.text("X.2.eng.srt") == "text of X.en.srt"
    assert folder.text("X.eng.srt") == "text of X.eng.srt"


def test_two_names_that_would_swap_are_both_numbered_past(folder):
    """Each wants the other's name, and both names are on record for the
    MKV, so neither may take one."""
    held = folder.put("X.en.srt", "X.eng.srt")

    assert folder.rename(held) == [("X.en.srt", "X.2.eng.srt"),
                                   ("X.eng.srt", "X.2.en.srt")]
    assert folder.text("X.2.eng.srt") == "text of X.en.srt"
    assert folder.text("X.2.en.srt") == "text of X.eng.srt"


def test_a_forced_subtitle_does_not_take_the_full_ones_name(folder):
    """"en-forced" comes first by name. With the word after the hyphen taken
    for a region it became X.eng.srt, and the full subtitle X.eng.2.srt."""
    held = folder.put("X.en-forced.srt", "X.en.srt")

    assert folder.rename(held) == [("X.en-forced.srt", "X.eng-forced.srt"),
                                   ("X.en.srt", "X.eng.srt")]
    assert folder.text("X.eng.srt") == "text of X.en.srt"


def test_a_regional_subtitle_and_the_plain_one_both_survive_the_rename(folder):
    """Both want X.spa.srt, as three letters hold no region: the second is
    numbered past the first, neither text is lost, and each record keeps the
    name with the region, which comes back when the video does."""
    held = folder.put("X.es-419.srt", "X.es.srt")

    pairs = folder.rename(held)

    assert pairs == [("X.es-419.srt", "X.spa.srt"), ("X.es.srt", "X.2.spa.srt")]
    assert folder.text("X.spa.srt") == "text of X.es-419.srt"
    assert folder.text("X.2.spa.srt") == "text of X.es.srt"

    folder.rename([str(folder.path / new) for _old, new in pairs], old="X.mp4", new="X.mkv")

    assert folder.text("X.es-419.srt") == "text of X.es-419.srt"
    assert folder.text("X.es.srt") == "text of X.es.srt"
    assert folder.records() == []


def test_a_name_held_before_but_gone_now_is_skipped(folder):
    held = folder.put("X.en.srt")
    os.remove(held[0])

    assert folder.rename(held) == []
    assert folder.records() == []


def test_three_subtitles_of_one_language_all_survive_the_rename(folder):
    """The third wants the name the second is about to get, which is not on
    disk yet: numbered by the disk alone, it would replace the second."""
    held = folder.put("X.es-419.srt", "X.es-MX.srt", "X.es.srt")

    pairs = folder.rename(held)

    assert pairs == [("X.es-419.srt", "X.spa.srt"), ("X.es-MX.srt", "X.2.spa.srt"),
                     ("X.es.srt", "X.3.spa.srt")]
    assert [folder.text(new) for _old, new in pairs] == [
        f"text of {old}" for old, _new in pairs]


def test_a_name_held_before_stays_taken_after_its_file_went(folder):
    """X.en.srt was beside the MKV and is gone now (Bazarr replaced it, say),
    but Sonarr still links the name to the MKV until it scans: X.eng.srt,
    whose other form it is, numbers past it rather than landing there."""
    held = folder.put("X.en.srt", "X.eng.srt")
    os.remove(held[0])

    assert folder.rename(held) == [("X.eng.srt", "X.2.en.srt")]


def test_a_file_that_cannot_be_renamed_leaves_the_rest_renamed(folder, monkeypatch):
    import app.core.sidecar_names as sidecar_names
    held = folder.put("X.en.srt", "X.fr.srt")
    real = os.rename

    def rename(src, dst):
        if src.endswith("X.en.srt"):
            raise PermissionError("read-only")
        real(src, dst)
    monkeypatch.setattr(sidecar_names.os, "rename", rename)

    assert folder.rename(held) == [("X.fr.srt", "X.fre.srt")]
    assert folder.records() == [("X.fr.srt", "X.fre.srt", "X.mkv", "X.mp4")]


def test_a_pending_rename_goes_back_when_the_video_returns(folder):
    """A revert of the conversion: the original name is linked to X.mkv,
    which exists again, so putting it back recycles nothing; and the
    record goes, the name being its own again."""
    held = folder.put("X.en.srt")
    folder.rename(held)

    assert folder.rename([str(folder.path / "X.eng.srt")], old="X.mp4",
                         new="X.mkv") == [("X.eng.srt", "X.en.srt")]
    assert folder.records() == []


def test_a_pending_rename_keeps_its_original_on_another_change(folder):
    """The video goes on somewhere new, where the original name is still
    on record for X.mkv: it changes form again, and the record still names
    the original to put back."""
    held = folder.put("X.en.srt")
    folder.rename(held)

    assert folder.rename([str(folder.path / "X.eng.srt")], old="X.mp4",
                         new="X.m4v") == [("X.eng.srt", "X.2.en.srt")]
    assert folder.records() == [("X.en.srt", "X.2.en.srt", "X.mkv", "X.m4v")]


def test_a_name_waiting_to_be_put_back_is_not_taken(folder):
    """X.en.srt waits to come back to its file, so a second subtitle whose
    other form is that name numbers past it."""
    from app.database.models import RenamedSidecar
    with folder.Session() as db:
        db.add(RenamedSidecar(file_id=folder.file_id,
                              original_path=str(folder.path / "X.en.srt"),
                              renamed_path=str(folder.path / "X.elsewhere.srt"),
                              from_video_path=str(folder.path / "X.avi"),
                              video_path=str(folder.path / "X.mkv")))
        db.commit()
    held = folder.put("X.eng.srt")

    assert folder.rename(held) == [("X.eng.srt", "X.2.en.srt")]


def test_a_revert_point_follows_the_rename(folder):
    from app.database.models import RevertPoint
    held = folder.put("X.en.srt")
    with folder.Session() as db:
        db.add(RevertPoint(file_id=folder.file_id, sidecar_path="/r/1",
                           original_path=str(folder.path / "X.mkv"),
                           manifest=json.dumps({"created_files": [
                               {"path": held[0], "size": 1, "mtime": 1.0}]})))
        db.commit()

    folder.rename(held)

    with folder.Session() as db:
        (point,) = db.query(RevertPoint).all()
        paths = [e["path"] for e in json.loads(point.manifest)["created_files"]]
    assert paths == [str(folder.path / "X.eng.srt")]


def test_a_record_holds_the_renamed_files_size_and_mtime(folder):
    from app.database.models import RenamedSidecar
    held = folder.put("X.en.srt")
    os.utime(held[0], (1_000_000, 1_000_000))

    folder.rename(held)

    with folder.Session() as db:
        (row,) = db.query(RenamedSidecar).all()
        assert (row.size, row.mtime) == (len("text of X.en.srt"), 1_000_000)
        assert row.renamed_at is not None


# ── What else follows a rename ───────────────────────────────────────────────

def test_on_rename_carries_a_pending_rename_to_the_new_name(folder):
    """Sonarr renames X.mp4 to Y.mp4 and the subtitle with it. One it
    renamed beyond the stem (it gives subtitles two-letter codes) is not
    where the record says, and is forgotten: it keeps the name it has."""
    from app.core.scanner import move_renamed_file
    from app.database.models import RenamedSidecar
    folder.put("X.en.srt", "X.fr.srt")
    folder.rename([str(folder.path / "X.en.srt"), str(folder.path / "X.fr.srt")])
    os.rename(folder.path / "X.mp4", folder.path / "Y.mp4")
    os.rename(folder.path / "X.eng.srt", folder.path / "Y.eng.srt")
    os.rename(folder.path / "X.fre.srt", folder.path / "Y.fr.srt")

    with folder.Session() as db:
        assert move_renamed_file(db, str(folder.path / "X.mp4"),
                                 str(folder.path / "Y.mp4")) == "moved"
        assert db.query(RenamedSidecar).count() == 1

    assert folder.records() == [("Y.en.srt", "Y.eng.srt", "Y.mkv", "Y.mp4")]


def test_language_review_does_not_take_a_name_waiting_to_be_put_back(folder):
    """
    X.en.srt was renamed to X.eng.srt at the conversion and waits to come
    back. Answering English for the extracted X.und.srt would name it
    X.en.srt, a path Sonarr still links to the old video until it scans,
    so it is recycled at that scan. It takes the three-letter form
    instead, and is recorded to come back to X.en.srt later.
    """
    from app.api.routes._language_review import _rename_extracted_subtitle
    folder.put("X.en.srt")
    folder.rename([str(folder.path / "X.en.srt")])
    (und,) = folder.put("X.und.srt")
    flag = SimpleNamespace(extracted_path=und, detected_language="und",
                           file_id=folder.file_id)

    with folder.Session() as db:
        new_path = _rename_extracted_subtitle(flag, "eng", str(folder.path / "X.mp4"),
                                              db, "keep_both")
        db.commit()

    assert os.path.basename(new_path) == "X.2.eng.srt"
    assert not (folder.path / "X.en.srt").exists()
    assert folder.records() == [("X.en.srt", "X.2.eng.srt", "X.mkv", "X.mp4"),
                                ("X.en.srt", "X.eng.srt", "X.mkv", "X.mp4")]


def test_language_review_names_freely_with_nothing_waiting(folder):
    from app.api.routes._language_review import _rename_extracted_subtitle
    (und,) = folder.put("X.und.srt")
    flag = SimpleNamespace(extracted_path=und, detected_language="und",
                           file_id=folder.file_id)

    with folder.Session() as db:
        new_path = _rename_extracted_subtitle(flag, "eng", str(folder.path / "X.mp4"),
                                              db, "keep_both")
        db.commit()

    assert os.path.basename(new_path) == "X.en.srt"
    assert folder.records() == []
