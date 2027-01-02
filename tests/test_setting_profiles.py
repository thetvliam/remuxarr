"""
Setting profiles: a library with settings of its own, followed wherever one of
its files is decided.

Settings used to be one set for every library. app/core/profiles.py lays what a
library's profile changes over them, and eight places decide something about a
file by the result: a scan, a job as it starts, an answered subtitle review and
its preview, whether Ask Again is offered, a language given for a subtitle that
is a file of its own (after its job, or during it), and AC3 Forge. One left on
the main settings decides the same file another way than the others do.

Each has a test here. It puts the same film in two libraries, of which only
Anime has a profile, with the main settings on something else, and has the real
scanner, worker, routes and FFmpeg at work. Anime comes first in every scan, so
that a profile that got into the main settings would show in the TV library.

No test could have noticed a place left out. The suite as it stood decided
files through settings_for 2108 times in 940 tests, on the code this came with,
and never with a profile.

Verified by mutation, 37 applied, 37 killed, two of them by the test that came
with these in test_settings_schema.py. All survived the suite as it stood: 32
need a profile, and it was run with the other five.

A place that goes by the main settings:

  • a scan, or only its look for a cover      → the scan, and the re-check
    (two)
  • a job, or only what it does once it has   → the job, and the room it makes
    decided (two)                               for its subtitle
  • an answered review, and its preview (two) → each one's test
  • whether Ask Again is offered              → its test
  • a language given after the job, or only   → an extracted subtitle, after
    whether the subtitle is kept, or only       its job
    its name (three)
  • the same three, given during the job      → the same, while it runs
  • AC3 Forge                                 → its test
  • every file after the first by the first   → the preview, and an extracted
    one's library, in a preview and for         subtitle after its job
    languages (two)

Which profile a file goes by, each killed by the case of its name, and the last
six written for cases that had caught nothing: the shortest path, half a folder
name, the library's path, the profile's or the file's taken as it was saved
(three), a library taken out, one with none inside one that has, an empty path
as the whole disk; capitals ignored, the top of the disk left out, a library's
own folder left out, only a profile's first library, a file in no library given
a profile, a profile with no library given every file.

What it changes:

  • a setting for the whole app               → its own settings, nothing else
  • the main settings themselves              → the same, and four of the places
  • one of the 19 missing                     → those that use it, and
                                                test_settings_schema.py
  • the mark in the schema missing, or not    → test_settings_schema.py
    on Existing Subtitle Files (two)

And a ninth place, which hands the engine the main settings or reads one by its
name (two), by the test that reads the source.

The name of the profile on each job came after that, with
QueueItem.profile_name. Verified by mutation, 21 applied, 21 killed. No test read
the name before, and ten of these together passed the suite as it stood:

  • left out in one of a scan's five          → a new entry, or one renewed
    places (five)
  • a job that keeps the one it was queued    → the profile it starts with
    with, or only when it runs, is skipped
    or goes to review (four)
  • an answered review that keeps the one it  → an answered review
    was raised with, or only when it ends in
    a job, a skip or another review (four)
  • Default while there are no profiles       → what was made without any
  • nothing for the main settings beside      → most of them
    profiles, or an id for the name (two)
  • the first profile's name for every file   → a waiting job
    that has one
  • left out of the reply, or given as the    → an entry keeps its name
    file's profile is called now (two)
  • not added by an update, or added as       → test_schema_migration.py
    Default (two)
"""
import ast
import asyncio
import copy
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.profiles import PROFILE_SETTINGS, profile_for, settings_for

ROOT = Path(__file__).resolve().parent.parent

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available",
)


# ── Which profile a file goes by, and what it changes ────────────────────────

CASES = json.loads((ROOT / "frontend/src/components/settings/__tests__/fixtures"
                    / "profilePathCases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["why"])
def test_the_closest_library_above_a_file_decides(case):
    """The cases lie with the page's tests, as a page that edits profiles will
    have to know the same."""
    cfg = {"scan_paths": case["libraries"],
           "profiles": [{"id": name, "name": name, "paths": paths, "settings": {}}
                        for name, paths in case["profiles"].items()]}
    profile = profile_for(cfg, case["path"])
    assert (profile and profile["name"]) == case["profile"]


def test_a_profile_changes_its_own_settings_and_nothing_else(monkeypatch):
    """Not one that is for the whole app, whatever the profile holds. And the
    main settings stay as they are: a scan hands the same ones to every file."""
    monkeypatch.setattr("app.core.profiles._ignored_settings", set())
    main = {"scan_paths": ["/media/anime", "/media/tv"], "dry_run_mode": True,
            "keep_audio_languages": ["eng"], "keep_subtitle_languages": ["ger"],
            "profiles": [{"id": "p1", "name": "Anime", "paths": ["/media/anime"],
                          "settings": {"keep_audio_languages": ["jpn"],
                                       "dry_run_mode": False}}]}
    before = copy.deepcopy(main)
    assert settings_for(main, "/media/anime/Film.mkv") == {
        **before, "keep_audio_languages": ["jpn"]}
    assert main == before
    assert settings_for(main, "/media/tv/Film.mkv") == before


# ── The eight places ─────────────────────────────────────────────────────────

class _WS:
    async def broadcast_json(self, *args, **kwargs):
        pass


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """Two empty libraries, and a database as the app has it: in a file, in WAL
    mode, with sessions that do not flush by themselves. A Matroska stays one."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.core.forge as forge
    import app.core.worker as worker
    import app.database.session as session_module
    from app.config import settings as app_settings
    from app.database.models import Base
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(create_engine(
        f"sqlite:///{tmp_path / 'remuxarr.db'}",
        connect_args={"check_same_thread": False, "timeout": 30}))
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode=WAL").scalar() == "wal"
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    for module in (worker, forge, session_module):
        monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(app_settings, "TEMP_DIR", str(tmp_path / "tmp"))
    case = SimpleNamespace(Session=factory, worker=worker, forge=forge, parts=tmp_path,
                           anime=tmp_path / "Anime", tv=tmp_path / "TV")
    for library in (case.anime, case.tv):
        library.mkdir()
    _set(case, dry_run_mode=False, prefer_mp4_container=False,
         scan_paths=[str(case.anime), str(case.tv)])
    return case


def _set(lib, anime=None, **main):
    """Saves main settings and, with `anime`, what that library's profile
    changes. By hand, as no route saves a profile yet."""
    from app.database.session import update_app_settings

    if anime is not None:
        main["profiles"] = [{"id": "p1", "name": "Anime", "paths": [str(lib.anime)],
                             "settings": anime}]
    with lib.Session() as db:
        update_app_settings(db, main)


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def _film(lib, name="Film.mkv", audio=("eng",), subtitle=None, fonts=False, cover=False,
          surround=False):
    """The same film in both libraries: an AAC track for each language, at most
    one subtitle ("und" for one without a language), styled with a font beside
    it if asked for, and a cover. An MP4 has fast start."""
    made = lib.parts / name
    inputs = ["-f", "lavfi", "-i", "testsrc=size=64x36:rate=5:duration=1"]
    maps = ["-map", "0:v"]
    for n, language in enumerate(audio):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={300 + 200 * n}:duration=1"]
        maps += ["-map", f"{n + 1}:a", f"-metadata:s:a:{n}", f"language={language}"]
    if subtitle:
        srt = lib.parts / "line.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:00,900\nExtracted\n")
        inputs += ["-i", srt]
        maps += ["-map", f"{len(audio) + 1}:s", "-c:s", "ass" if fonts else "srt"]
        maps += ["-metadata:s:s:0", f"language={subtitle}"] if subtitle != "und" else []
    if fonts:
        font = lib.parts / "Font.ttf"
        font.write_bytes(b"\0\1\0\0" + b"font" * 64)
        maps += ["-attach", font, "-metadata:s:t:0", "mimetype=application/x-truetype-font"]
    if cover:
        jpg = lib.parts / "cover.jpg"
        _ffmpeg("-f", "lavfi", "-i", "color=red:size=32x32", "-frames:v", "1", jpg)
        maps += ["-attach", jpg, "-metadata:s:t:0", "mimetype=image/jpeg"]
    _ffmpeg(*inputs, *maps, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", *(["-ac", "6"] if surround else []),
            *(["-movflags", "+faststart"] if name.endswith(".mp4") else []), made)
    for library in (lib.anime, lib.tv):
        shutil.copy(made, library / name)


def _scan(lib, **how):
    from app.core.scanner import scan_library

    with lib.Session() as db:
        scan_library(db, [str(lib.anime), str(lib.tv)], **how)


def _run(lib):
    """Every waiting job, through the worker's own wrapper."""
    async def go():
        while (job_id := lib.worker._claim_next()) is not None:
            await lib.worker._run_and_broadcast(job_id, _WS(), asyncio.get_running_loop())
    asyncio.run(go())


def _each(lib, what):
    """{library: what(db, its film's record, its newest queue entry)}"""
    from app.database.models import MediaFile, QueueItem

    with lib.Session() as db:
        out = {}
        for library in (lib.anime, lib.tv):
            (media,) = db.query(MediaFile).filter(MediaFile.directory == str(library))
            item = (db.query(QueueItem).filter(QueueItem.file_id == media.id)
                      .order_by(QueueItem.id.desc()).first())
            out[library.name] = what(db, media, item)
        return out


def _planned(lib):
    """{library: (the state of its film, the streams to be dropped)}"""
    return _each(lib, lambda db, media, item: (
        item.status, [a.stream_index for a in item.planned_actions
                      if a.action_type == "drop_track"]))


def _in_the_files(lib):
    """{library: {file: its audio languages, or the line in a subtitle}}"""
    def read(path):
        if path.suffix == ".srt":
            return path.read_text().split("\n")[2]
        return subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
             "stream_tags=language", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, check=True).stdout.split()
    return {library.name: {p.name: read(p) for p in library.iterdir()}
            for library in (lib.anime, lib.tv)}


KEEPS_JAPANESE = {"keep_audio_languages": ["eng", "jpn"]}


@needs_ffmpeg
def test_a_scan_goes_by_the_library(lib):
    """And with it everything else that ends in a scan of one file: an import, a
    retry, Ask Again, an applied language, a file replaced under its job."""
    _set(lib, keep_audio_languages=["eng"], anime=KEEPS_JAPANESE)
    _film(lib, audio=("jpn", "eng"))
    _scan(lib)
    assert _planned(lib) == {"Anime": ("skipped", []), "TV": ("pending", [1])}


@needs_ffmpeg
def test_a_recheck_looks_for_a_cover_where_the_library_removes_them(lib):
    """A file scanned before covers were recorded is probed again for one while
    Remove Cover Art is on, and only then: a second question for the same file,
    asked before it is decided."""
    from app.database.models import MediaFile

    _set(lib, remove_cover_art=False)
    _film(lib, cover=True)
    _scan(lib)
    with lib.Session() as db:
        db.query(MediaFile).update({"cover_art": None})
        db.commit()
    _set(lib, anime={"remove_cover_art": True})
    _scan(lib, recheck=True)
    assert _planned(lib) == {"Anime": ("pending", [2]), "TV": ("skipped", [])}


@needs_ffmpeg
def test_a_job_goes_by_the_library_as_it_starts(lib):
    """Queued on the main settings, with the profile saved while it waited."""
    _set(lib, keep_audio_languages=["eng"])
    _film(lib, audio=("jpn", "eng"))
    _scan(lib)
    assert _planned(lib) == {"Anime": ("pending", [1]), "TV": ("pending", [1])}
    _set(lib, anime=KEEPS_JAPANESE)
    _run(lib)
    assert _in_the_files(lib) == {"Anime": {"Film.mkv": ["jpn", "eng"]},
                                  "TV": {"Film.mkv": ["eng"]}}


@needs_ffmpeg
def test_a_job_makes_room_for_its_subtitle_as_the_library_says(lib):
    """The job asks for Existing Subtitle Files again once its plan is made. By
    the main settings it replaces the file that the profile has it move."""
    _set(lib, existing_srt_handling="replace", anime={"existing_srt_handling": "embedded_first"})
    _film(lib, subtitle="eng")
    for library in (lib.anime, lib.tv):
        (library / "Film.en.srt").write_text("1\n00:00:00,000 --> 00:00:00,900\nYour own\n")
    _scan(lib)
    _run(lib)
    assert _in_the_files(lib) == {
        "Anime": {"Film.mkv": ["eng"], "Film.en.srt": "Extracted", "Film.2.en.srt": "Your own"},
        "TV": {"Film.mkv": ["eng"], "Film.en.srt": "Extracted"}}


def _in_review(lib):
    """Styled subtitles with a font are asked about in both libraries, and only
    Anime keeps the Japanese sound. Returns the page's answer, Keep for each."""
    from app.api.routes.queue import ReviewApplyRequest

    _set(lib, keep_audio_languages=["eng"], anime=KEEPS_JAPANESE)
    _film(lib, audio=("jpn", "eng"), subtitle="eng", fonts=True)
    _scan(lib)
    files = _each(lib, lambda db, media, item: {"file_id": media.id, "answers": {3: "keep"}})
    return ReviewApplyRequest(files=list(files.values()), skips=[])


@needs_ffmpeg
def test_an_answered_review_goes_by_the_library(lib):
    from app.api.routes.queue import apply_review_decisions

    answers = _in_review(lib)
    with lib.Session() as db:
        assert apply_review_decisions(answers, db)["errors"] == []
    assert _planned(lib) == {"Anime": ("skipped", []), "TV": ("pending", [1])}


@needs_ffmpeg
def test_the_preview_of_an_answer_goes_by_the_library(lib):
    """Files of both libraries in one request, as on one page of cards."""
    from app.api.routes.queue import preview_review_decisions

    answers = _in_review(lib)
    with lib.Session() as db:
        reply = preview_review_decisions(answers, db)
    assert reply["errors"] == []
    assert [o["will_process"] for o in reply["outcomes"]] == [False, True]


@needs_ffmpeg
def test_ask_again_is_offered_as_the_library_has_it(lib):
    """Only where forgetting the answer, Keep, would change something: under
    Always Ask it would be asked again, and where the profile always keeps such
    subtitles, the file would be left the same without it."""
    from app.api.routes.queue import (apply_review_decisions, get_queue_item,
                                      ReviewApplyRequest)

    _set(lib, font_attachment_handling="always_ask")
    _film(lib, subtitle="eng", fonts=True)
    _scan(lib)
    files = _each(lib, lambda db, media, item: {"file_id": media.id, "answers": {2: "keep"}})
    with lib.Session() as db:
        apply_review_decisions(ReviewApplyRequest(files=list(files.values()), skips=[]), db)
    _set(lib, anime={"font_attachment_handling": "always_keep"})
    assert _each(lib, lambda db, media, item:
                 get_queue_item(item.id, db)["file"]["ask_again_changes"]
                 ) == {"Anime": False, "TV": True}


def _answer_french(lib, file_id=None):
    """Apply on the Review page, for the questions about extracted subtitles."""
    from app.api.routes._language_review import answer_for, apply_answers
    from app.api.routes.subtitle_language import SUBTITLE_LANGUAGE_REVIEW
    from app.database.models import SubtitleLanguageFlag as Flag

    with lib.Session() as db:
        ids = [flag.id for flag in db.query(Flag) if file_id in (None, flag.file_id)]
        reply = apply_answers(
            db, [answer_for(db, SUBTITLE_LANGUAGE_REVIEW, i, "fre") for i in ids])
        assert ids and reply["errors"] == []


@needs_ffmpeg
@pytest.mark.parametrize("when", ["after its job", "while its job runs"])
def test_an_extracted_subtitle_is_settled_as_the_library_says(lib, monkeypatch, when):
    """An untagged subtitle is a file by now, and is answered French, which only
    the profile keeps: it takes the name, and the one that had it is moved. By
    the main settings it is deleted, or numbered past the other."""
    from app.database.models import QueueItem

    _set(lib, fix_undefined_language="always_ask", keep_subtitle_languages=["eng"],
         existing_srt_handling="keep_both",
         anime={"keep_subtitle_languages": ["eng", "fre"],
                "existing_srt_handling": "embedded_first"})
    _film(lib, subtitle="und")
    for library in (lib.anime, lib.tv):
        (library / "Film.fr.srt").write_text("1\n00:00:00,000 --> 00:00:00,900\nYour own\n")
    _scan(lib)
    if when == "while its job runs":
        load = lib.worker._load_job_data

        def then_answer(job_id):
            loaded = load(job_id)
            with lib.Session() as db:
                file_id = db.get(QueueItem, job_id).file_id
            _answer_french(lib, file_id)
            return loaded
        monkeypatch.setattr(lib.worker, "_load_job_data", then_answer)
    _run(lib)
    if when == "after its job":
        _answer_french(lib)
    assert _in_the_files(lib) == {
        "Anime": {"Film.mkv": ["eng"], "Film.fr.srt": "Extracted", "Film.2.fr.srt": "Your own"},
        "TV": {"Film.mkv": ["eng"], "Film.fr.srt": "Your own"}}


@needs_ffmpeg
def test_ac3_forge_goes_by_the_library(lib):
    """Whether the MP4 it writes has fast start."""
    from app.core.probe import is_faststart_mp4

    _set(lib, add_faststart_to_mp4=True, anime={"add_faststart_to_mp4": False})
    _film(lib, name="Film.mp4", surround=True)
    _scan(lib)
    _each(lib, lambda db, media, item: lib.forge.queue_forge_job(db, media.id))
    for _ in range(2):
        assert asyncio.run(lib.worker._process_next_forge(_WS())) is True
    assert _each(lib, lambda db, media, item:
                 is_faststart_mp4(media.path)) == {"Anime": False, "TV": True}


# ── The name on each job ─────────────────────────────────────────────────────
#
# A job says which profile its plan was made with, and a file's details show it.
# Eleven places write a plan's reason, and the name goes with it: five in a scan,
# and three each as a job starts and as a review is answered. Anime's profile
# changes nothing here that these films have, so both libraries get the same plan
# and differ in the name alone.

def _stream(index, kind, codec, language, **more):
    return {"index": index, "codec_type": kind, "codec_name": codec,
            "tags": {"language": language}, **more}


VIDEO, ENGLISH = (_stream(0, "video", "h264", "und"),
                  _stream(1, "audio", "aac", "eng", channels=2))
FONT = {"index": 3, "codec_type": "attachment", "codec_name": "ttf",
        "tags": {"mimetype": "application/x-truetype-font"}}
MADE_UP = {
    "a job": [VIDEO, ENGLISH, _stream(2, "audio", "aac", "jpn", channels=2)],
    "a skip": [VIDEO, ENGLISH],
    "a review": [VIDEO, ENGLISH, _stream(2, "subtitle", "ass", "eng"), FONT],
    "two reviews": [VIDEO, ENGLISH, _stream(2, "subtitle", "ass", "eng"), FONT,
                    _stream(4, "subtitle", "hdmv_pgs_subtitle", "eng")],
}
BY_LIBRARY = {"Anime": "Anime", "TV": "Default"}


@pytest.fixture
def made_up(lib, monkeypatch):
    """made_up(kind) puts a film of that kind in both libraries, and no profile
    is saved yet. Only what a probe says of it is made up."""
    import app.core.scanner as scanner

    def film(kind):
        probed = {"format": {"format_name": "matroska,webm", "duration": "60"},
                  "streams": MADE_UP[kind]}
        for module in (scanner, lib.worker):
            monkeypatch.setattr(module, "probe_file", lambda *_args, **_kwargs: probed)
        for library in (lib.anime, lib.tv):
            (library / "Film.mkv").write_bytes(b"film" * 64)
            # An hour old, or the worker waits for the rest of it.
            os.utime(library / "Film.mkv", (time.time() - 3600,) * 2)
    _set(lib, keep_audio_languages=["eng"], font_attachment_handling="always_ask",
         image_subtitle_handling="always_keep")
    return film


def _save_profile(lib, name="Anime", library=None):
    """One that changes what none of these films has."""
    _set(lib, profiles=[{"id": "p1", "name": name, "paths": [str(library or lib.anime)],
                         "settings": {"remove_cover_art": False}}])


def _named(lib):
    """({library: the state of its newest entry}, {library: the name on it})"""
    both = _each(lib, lambda db, media, item: (item.status, item.profile_name))
    return {k: v[0] for k, v in both.items()}, {k: v[1] for k, v in both.items()}


def _both(state):
    return {"Anime": state, "TV": state}


@pytest.mark.parametrize("film,state", [("a job", "pending"), ("a skip", "skipped"),
                                        ("a review", "manual_review")])
def test_a_scan_writes_the_profile_on_a_new_entry(made_up, lib, film, state):
    made_up(film)
    _save_profile(lib)
    _scan(lib)
    assert _named(lib) == (_both(state), BY_LIBRARY)


@pytest.mark.parametrize("film,state,now", [
    ("a skip", "skipped", BY_LIBRARY), ("a review", "manual_review", BY_LIBRARY),
    ("a job", "pending", _both(None))])
def test_a_recheck_writes_it_on_the_entry_it_renews(made_up, lib, film, state, now):
    """A job that waits is left as it is, its reason too, until it starts."""
    made_up(film)
    _scan(lib)
    assert _named(lib) == (_both(state), _both(None))
    _save_profile(lib)
    _scan(lib, recheck=True)
    assert _named(lib) == (_both(state), now)


@pytest.mark.parametrize("film,before,after,state", [
    ("a job", {}, {}, "processing"),
    ("a job", {}, {"keep_audio_languages": ["eng", "jpn"]}, "skipped"),
    ("a review", {"font_attachment_handling": "always_remove"},
     {"font_attachment_handling": "always_ask"}, "manual_review")],
    ids=["runs", "has nothing to do by now", "has a question by now"])
def test_a_job_takes_the_profile_it_starts_with(made_up, lib, film, before, after, state):
    """Queued without one, and decided again as it starts."""
    made_up(film)
    _set(lib, **before)
    _scan(lib)
    assert _named(lib) == (_both("pending"), _both(None))
    _save_profile(lib)
    _set(lib, **after)
    while (job_id := lib.worker._claim_next()) is not None:
        lib.worker._load_job_data(job_id)
    assert _named(lib) == (_both(state), BY_LIBRARY)


@pytest.mark.parametrize("film,answer,after,state", [
    ("a review", "keep", {}, "skipped"),
    ("a review", "remove", {}, "pending"),
    ("two reviews", "keep", {"image_subtitle_handling": "always_ask"}, "manual_review")],
    ids=["nothing to do", "a job", "asked about another track by now"])
def test_an_answered_review_takes_the_profile_it_is_decided_by(
        made_up, lib, film, answer, after, state):
    """Raised without one."""
    from app.api.routes.queue import ReviewApplyRequest, apply_review_decisions

    made_up(film)
    _scan(lib)
    assert _named(lib) == (_both("manual_review"), _both(None))
    _save_profile(lib)
    _set(lib, **after)
    files = _each(lib, lambda db, media, item: {"file_id": media.id, "answers": {2: answer}})
    with lib.Session() as db:
        assert apply_review_decisions(
            ReviewApplyRequest(files=list(files.values()), skips=[]), db)["errors"] == []
    assert _named(lib) == (_both(state), BY_LIBRARY)


def _shown(lib):
    """What the page is sent of each library's newest entry, by both its details
    and the list it is in."""
    from app.api.routes.history import get_history_item, list_history
    from app.api.routes.queue import get_queue_item

    def of(db, media, item):
        listed = [row["profile_name"] for row in list_history(
            status="all", search="", limit=50, offset=0, db=db)["items"]
            if row["id"] == item.id]
        (name,) = {get_queue_item(item.id, db)["profile_name"],
                   get_history_item(item.id, db)["profile_name"], *listed}
        return name
    return _each(lib, of)


def test_an_entry_keeps_the_name_it_was_made_with(made_up, lib):
    """Through a rename, a library given to another profile, and the last profile
    deleted. What is decided after that says nothing of profiles again."""
    made_up("a skip")
    _save_profile(lib)
    _scan(lib)
    assert _shown(lib) == BY_LIBRARY
    for change in (lambda: _save_profile(lib, name="Cartoons"),
                   lambda: _save_profile(lib, name="Kids", library=lib.tv),
                   lambda: _set(lib, profiles=[])):
        change()
        assert _shown(lib) == BY_LIBRARY
    _scan(lib, recheck=True)
    assert _shown(lib) == _both(None)


def test_a_waiting_job_says_what_it_was_queued_with_until_it_starts(made_up, lib):
    """Its library is given to another profile meanwhile, and TV, that had none,
    gets the first one."""
    made_up("a job")
    _save_profile(lib)
    _scan(lib)
    _set(lib, profiles=[
        {"id": "p1", "name": "Anime", "paths": [str(lib.tv)], "settings": {}},
        {"id": "p2", "name": "Kids", "paths": [str(lib.anime)], "settings": {}}])
    assert _named(lib) == (_both("pending"), BY_LIBRARY)
    while (job_id := lib.worker._claim_next()) is not None:
        lib.worker._load_job_data(job_id)
    assert _named(lib) == (_both("processing"), {"Anime": "Kids", "TV": "Anime"})


# ── A ninth place ────────────────────────────────────────────────────────────

# Given their settings by a function that asks for the library's: the job by
# _load_job_data, the other by the two that settle an extracted subtitle.
HANDED_THE_LIBRARYS = {("app/core/worker.py", "_run_job"),
                       ("app/core/answered_subtitles.py", "_remove_if_not_kept")}

# The engine itself, the settings' defaults and their schema.
NOT_A_PLACE = {"app/core/decision.py", "app/core/profiles.py", "app/database/session.py",
               "app/api/routes/settings.py"}


def _functions(name):
    """The functions of one of the app's files, with those inside one as part of it."""
    def of(body):
        for node in body:
            if isinstance(node, ast.ClassDef):
                yield from of(node.body)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield node
    return list(of(ast.parse((ROOT / name).read_text(encoding="utf-8")).body))


def test_every_function_that_decides_a_file_asks_for_its_librarys_settings():
    """
    Read from the source: a function that hands settings to the engine, or reads
    one that a profile can change, has to ask settings_for. A new one that does
    not would go by the main settings in every library, and no other test here
    would notice.
    """
    engine = {f.name for f in _functions("app/core/decision.py")
              if "settings" in {a.arg for a in f.args.args}}
    assert {"analyze_file", "subtitle_language_kept"} <= engine
    left_out = set()
    for path in sorted((ROOT / "app").rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        if name in NOT_A_PLACE:
            continue
        for function in _functions(name):
            nodes = list(ast.walk(function))
            called = {getattr(node.func, "id", getattr(node.func, "attr", None))
                      for node in nodes if isinstance(node, ast.Call)}
            named = {node.value for node in nodes if isinstance(node, ast.Constant)
                     and isinstance(node.value, str)}
            if (called & engine or named & PROFILE_SETTINGS) and "settings_for" not in called:
                left_out.add((name, function.name))
    assert left_out == HANDED_THE_LIBRARYS
