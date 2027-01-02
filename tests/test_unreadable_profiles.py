"""
Saved profiles that cannot be read: nothing is processed, and nothing fails.

A profile keeps what the main settings remove, so a film decided without the one
it has loses tracks. While they are damaged every waiting job and every import
waits, and whatever else would decide a file is refused with the reason before
it changes anything (app/core/profiles.profiles_problem). Once they are put
right it all goes on, without a restart.

The worker's loop, which has to claim nothing meanwhile, is in
test_worker_loop.py. Here are the forms that count as damaged, each other way in,
and a job or an AC3 Forge run that was claimed just before.

Verified by mutation, 62 applied, 62 killed. Three of them were covered before,
by test_setting_profiles.py, and say so. The rest survived the suite as it
stood, which never met damaged profiles: 37 of them passed it all at once.

What counts as damaged:

  • nothing at all, or nothing that is     → most tests here
    not a list (two)
  • an entry's shape not looked at, or     → the form of its name
    one of its six parts not (seven)
  • the entries counted from nought        → every form that has a number
  • a library in two profiles let be, or   → that form
    told only when saved alike (two)
  • one that is twice in one profile,      → what can be read
    or no profiles left, or one for no
    library, or one that changes nothing
    (four, the last two covered)
  • a value let be that its setting        → the two values
    refuses, or only past the first
    profile, or not said whose (three)
  • a setting no profile can change        → that it is passed over
    refused (covered), or held to its own
    rules, or warned about at every look,
    or only the first of them (four)
  • a file decided all the same            → every form

Who goes on meanwhile:

  • the worker, for both queues or only    → the loop's first test, in
    for one (three)                          test_worker_loop.py
  • a manual run, which ends               → its second
  • the log, at every pass, or for the     → its third
    first reason only, or without the
    repair, or not while paused (four)
  • a job or a Forge run claimed just      → going back to the queue
    before, which fails, or goes back with
    the time of its claim, or an undo that
    goes back as an add (five)
  • a scan that starts just then           → its test
  • a scheduled scan, or one left out      → its test
    without a word, or its time not used
    up (three)
  • an import, or one given up with its    → the import
    record, or that waits for one look
    only, or says so at every look (four)
  • one of the routes (eleven)             → its way in, and the test
                                             that reads the source
  • a new route, or saving settings        → the test that reads the
    refused as well, and with it a repair    source
    (two)
  • the page, told of a scan already       → every way in
    running (409), or no reason (two)
  • a file's details, which do not open,   → the details
    or offer Ask Again (two)

What counts as damaged was aimed anew and killed again when a save came to ask
the same (test_saving_profiles.py), and with it a setting passed over without a
word in the log.
"""
import ast
import asyncio
import importlib
import json
import os
import pkgutil
import re
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.profiles import ProfilesUnreadable, profile_for, profiles_problem
from tests import test_scheduler as _scheduler
from tests import test_webhook_intake as _intake

# Those modules' fixtures: the scheduler with its settings in the test's hands,
# and an import on its way with its record. Bound here, as pytest looks for a
# fixture by its name in the test's own module.
sched = _scheduler.sched
_reset_guard = _scheduler._reset_guard
imports = _intake.lib

CUT_SHORT = '[{"id": "p1", "name": "Ani'
REASON = "Your saved profiles can't be read, so nothing is processed: they are not a list."


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch):
    """Each test starts with no setting already warned about."""
    monkeypatch.setattr("app.core.profiles._ignored_settings", set())


def _save(factory, text):
    """The row as it is in the database, whatever is in it. None for no row."""
    from app.database.models import AppSetting

    with factory() as db:
        db.query(AppSetting).filter(AppSetting.key == "profiles").delete()
        if text is not None:
            db.add(AppSetting(key="profiles", value=text))
        db.commit()


# ── What counts as damaged ───────────────────────────────────────────────────

ANIME = {"id": "p1", "name": "Anime", "paths": ["/media/anime"],
         "settings": {"keep_audio_languages": ["eng", "jpn"]}}


def _with(**changed):
    return json.dumps([ANIME | changed])


def _without(key):
    return json.dumps([{k: v for k, v in ANIME.items() if k != key}])


def _and_kids(**changed):
    return json.dumps([ANIME, {"id": "p2", "name": "Kids", "paths": ["/media/kids"],
                               "settings": {}} | changed])


DAMAGED = {
    "cut short": (CUT_SHORT, "they are not a list"),
    "null": ("null", "they are not a list"),
    "one profile, not in a list": (json.dumps(ANIME), "they are not a list"),
    "a name for a profile": ('["Anime"]', "number 1 in the list is not a profile"),
    "the second one": (_and_kids(name=None), "number 2 in the list is not a profile"),
    "no id": (_without("id"), "number 1 in the list is not a profile"),
    "no name": (_without("name"), "number 1 in the list is not a profile"),
    "no libraries": (_without("paths"), "number 1 in the list is not a profile"),
    "a library, not in a list": (_with(paths="/media/anime"),
                                 "number 1 in the list is not a profile"),
    "a library that is not text": (_with(paths=["/media/anime", None]),
                                   "number 1 in the list is not a profile"),
    "no settings": (_without("settings"), "number 1 in the list is not a profile"),
    "settings in a list": (_with(settings=[]), "number 1 in the list is not a profile"),
    "a library in two": (_and_kids(paths=["/media/kids", "/media/anime/"]),
                         "/media/anime/ is in both Anime and Kids"),
    "a value of another kind": (
        _with(settings={"extract_text_subtitles_to_srt": "false"}),
        "in Anime, extract_text_subtitles_to_srt must be true or false, not the text 'false'"),
    "a value that is no choice": (
        _and_kids(settings={"font_attachment_handling": "sometimes"}),
        "in Kids, font_attachment_handling must be one of always_ask, always_keep, "
        "always_remove, not 'sometimes'"),
}


@pytest.fixture
def factory():
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _settings(factory):
    from app.database.session import get_app_settings

    with factory() as db:
        return get_app_settings(db)


@pytest.mark.parametrize("stored,wrong", DAMAGED.values(), ids=DAMAGED)
def test_what_cannot_be_read_says_what_is_wrong(factory, stored, wrong):
    """Nor is any file decided, not even one that no profile is for."""
    _save(factory, stored)
    cfg = _settings(factory)
    said = f"Your saved profiles can't be read, so nothing is processed: {wrong}."
    assert profiles_problem(cfg) == said
    with pytest.raises(ProfilesUnreadable, match=re.escape(said)):
        profile_for(cfg, "/media/films/Film.mkv")


@pytest.mark.parametrize("stored", [
    None, "[]", _with(paths=[]), _with(settings={}),
    _with(paths=["/media/anime", "/media/anime/"])],
    ids=["never saved", "all deleted", "for no library", "changes nothing",
         "a library twice in one"])
def test_what_can_be_read(factory, stored):
    _save(factory, stored)
    assert profiles_problem(_settings(factory)) is None


def test_a_setting_no_profile_can_change_is_passed_over(factory, caplog):
    """One from a later version, and one for the whole app. Said once for each,
    as the worker asks every second."""
    _save(factory, _with(settings={"from_a_later_version": 5, "dry_run_mode": "no"}))
    for _ in range(3):
        assert profiles_problem(_settings(factory)) is None
    said = [record.getMessage() for record in caplog.records]
    assert len(said) == 2
    assert all("The profile Anime holds" in line for line in said)
    assert "'from_a_later_version'" in said[0] and "'dry_run_mode'" in said[1]


# ── The ways in ──────────────────────────────────────────────────────────────

def _stream(index, kind, codec, language=None, channels=None):
    return {"index": index, "codec_type": kind, "codec_name": codec, "channels": channels,
            "tags": {"language": language} if language else {}}


VIDEO = _stream(0, "video", "h264")
STYLED = [VIDEO, _stream(1, "audio", "aac", "eng", channels=2),
          _stream(2, "subtitle", "ass", "eng"),
          {"index": 3, "codec_type": "attachment", "codec_name": "ttf",
           "tags": {"mimetype": "application/x-truetype-font"}}]
SURROUND = [VIDEO, _stream(1, "audio", "aac", "eng", channels=6)]
FILMS = {
    "Failed.mkv":   [VIDEO, _stream(1, "audio", "aac", "jpn", channels=2),
                     _stream(2, "audio", "aac", "eng", channels=2)],
    "Untagged.mkv": [VIDEO, _stream(1, "audio", "aac", channels=2),
                     _stream(2, "subtitle", "subrip")],
    "Styled.mkv":   STYLED,
    "Answered.mkv": STYLED,
    "Surround.mp4": SURROUND,
    "Forged.mp4":   [*SURROUND, _stream(2, "audio", "ac3", "eng", channels=6)],
}


@pytest.fixture
def house(tmp_path, monkeypatch):
    """
    The app over a library that has something for every way in: a failed job, a
    film with an untagged track of each kind and a job that waits, one in review
    for its styled subtitles and one where that was answered, one that AC3 Forge
    can add to and one it has. Only the probe is made up.
    """
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.core.forge as forge
    import app.core.scanner as scanner
    import app.core.worker as worker
    import app.database.session as session_module
    import app.main as main
    from app.api import profiles_gate
    from app.api.routes import forge as forge_routes
    from app.api.routes import (_language_review, history, language_answers, queue, scan,
                                settings)
    from app.database.models import Ac3ForgeJob, Base, MediaFile, QueueItem
    from tests.engine_disposal import dispose_after_test

    engine = dispose_after_test(create_engine(
        f"sqlite:///{tmp_path / 'remuxarr.db'}", connect_args={"check_same_thread": False}))
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    for module in (worker, forge, session_module, scan):
        monkeypatch.setattr(module, "SessionLocal", factory)

    library = tmp_path / "Anime"
    library.mkdir()

    def probe(path, *_args, **_kwargs):
        kind = "matroska,webm" if path.endswith(".mkv") else "mov,mp4,m4a,3gp,3g2,mj2"
        return {"format": {"format_name": kind, "duration": "60"},
                "streams": FILMS[os.path.basename(path)]}
    for module in (scanner, forge):
        monkeypatch.setattr(module, "probe_file", probe)
    for name in FILMS:
        # An hour old and not all zeros, or it is taken for a copy in progress.
        (library / name).write_bytes(b"film" * 64)
        os.utime(library / name, (time.time() - 3600,) * 2)

    with factory() as db:
        session_module.update_app_settings(db, {
            "scan_paths": [str(library)], "dry_run_mode": False, "prefer_mp4_container": False,
            "extract_text_subtitles_to_srt": True, "font_attachment_handling": "always_ask",
            "keep_audio_languages": ["eng"], "keep_subtitle_languages": ["eng"],
            "fix_undefined_language": "always_ask", "fix_undefined_language_audio": "always_ask"})
        scanner.scan_library(db, [str(library)])
        file_ids = {media.filename: media.id for media in db.query(MediaFile)}
        job_ids = {item.media_file.filename: item.id for item in db.query(QueueItem)}
        failed = db.get(QueueItem, job_ids["Failed.mkv"])
        failed.status, failed.error_message = "failed", "failed for the test"
        db.commit()
        queue.apply_review_decisions(queue.ReviewApplyRequest(
            files=[{"file_id": file_ids["Answered.mkv"], "answers": {2: "keep"}}]), db)
        job_ids["Answered.mkv"] = (db.query(QueueItem.id)
                                     .filter(QueueItem.file_id == file_ids["Answered.mkv"])
                                     .order_by(QueueItem.id.desc()).first()[0])
        forged = forge.queue_forge_job(db, file_ids["Forged.mp4"])
        forged.status, forged.audio_track_count = "success", 1
        db.commit()
        forge_id = db.query(Ac3ForgeJob.id).scalar()

    # A scan's thread is not started: that it would be is enough here.
    scans = []
    monkeypatch.setattr(scan, "_scan_running", False)
    monkeypatch.setattr(scan, "_run_scan", lambda *args: scans.append(args))

    def session():
        with factory() as db:
            yield db
    # On the get_db each module holds: see _client in test_subtitle_language_review.
    for module in (profiles_gate, _language_review, forge_routes, history, language_answers,
                   queue, scan, settings):
        monkeypatch.setitem(main.app.dependency_overrides, module.get_db, session)
    client = TestClient(main.app)   # no `with`: the lifespan, and its own worker, stay off

    def rows():
        """Every table, for a request that is to change nothing. Less the
        profiles themselves."""
        with engine.connect() as conn:
            return {table.name: [row for row in map(str, conn.execute(table.select()))
                                 if not row.startswith("('profiles'")]
                    for table in Base.metadata.sorted_tables}

    return SimpleNamespace(
        factory=factory, client=client, rows=rows, files=file_ids, jobs=job_ids,
        forge_id=forge_id, library=library, worker=worker, scans=scans,
        profiles=lambda text: _save(factory, text),
        asked=lambda kind: client.get(f"/api/{kind}-language-review/").json()["items"][0])


def _the_review(house):
    return {"files": [{"file_id": house.files["Styled.mkv"], "answers": {2: "keep"}}]}


def _a_language(house, kind):
    return {"flag_ids": [house.asked(kind)["id"]], "target_language": "eng"}


def _languages(house):
    return {kind: {"languages": [{"flag_id": asked["id"], "flagged_at": asked["flagged_at"],
                                  "language": "eng"}]}
            for kind in ("audio", "subtitle") for asked in [house.asked(kind)]}


# {the way in: its route as the app has it, what the page sends}
WAYS_IN = {
    "Scan": ("/api/scan/trigger", lambda h: {}),
    "a scan of one file": ("/api/scan/file",
                           lambda h: {"path": str(h.library / "Failed.mkv")}),
    "Retry": ("/api/history/{item_id}/retry", lambda h: None),
    "Retry All": ("/api/queue/retry-all", lambda h: None),
    "Ask Again": ("/api/queue/{item_id}/ask-again", lambda h: None),
    "a review's preview": ("/api/queue/review/preview", _the_review),
    "a review's answer": ("/api/queue/review/apply", _the_review),
    "an audio language": ("/api/audio-language-review/apply",
                          lambda h: _a_language(h, "audio")),
    "a subtitle language": ("/api/subtitle-language-review/apply",
                            lambda h: _a_language(h, "subtitle")),
    "the languages of both lists": ("/api/language-review/apply", _languages),
    "AC3 Forge": ("/api/forge/queue/", lambda h: {"file_id": h.files["Surround.mp4"]}),
    "AC3 Forge's undo": ("/api/forge/{job_id}/undo/", lambda h: None),
}


@pytest.mark.parametrize("way", WAYS_IN)
def test_a_way_in_is_refused_with_the_reason_until_they_are_repaired(house, way):
    """Before anything is written, and the same request is carried out after."""
    route, body = WAYS_IN[way]
    item = house.jobs["Answered.mkv" if way == "Ask Again" else "Failed.mkv"]
    address, body = route.format(item_id=item, job_id=house.forge_id), body(house)
    before = house.rows()
    house.profiles(CUT_SHORT)
    reply = house.client.post(address, json=body)
    assert (reply.status_code, reply.json()) == (400, {"detail": REASON})
    assert house.rows() == before
    assert house.scans == []

    house.profiles(_with(paths=[str(house.library)]))
    reply = house.client.post(address, json=body)
    assert reply.status_code == 200, reply.text
    assert reply.json().get("errors", []) == []
    assert house.rows() != before or house.scans or way == "a review's preview"


# The rest of what decides a file. An import waits, and a file's details open
# without offering Ask Again (the tests below).
NOT_REFUSED = {"/api/webhooks/sonarr", "/api/webhooks/radarr",
               "/api/queue/{item_id}", "/api/history/{item_id}"}
# And what only has the worker decide one, later.
LEAVES_IT_TO_THE_WORKER = {"/api/forge/queue/", "/api/forge/{job_id}/undo/"}


def test_every_route_that_decides_a_file_is_refused():
    """
    Read from the source, by the names that each route's function leads to. A new
    one that is not refused would end in an error that gives no reason, with part
    of its work done.
    """
    from app.api import routes
    from app.api.profiles_gate import needs_readable_profiles

    names = {}
    for source in Path(routes.__path__[0]).glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names.setdefault(node.name, set()).update(
                    getattr(part, "id", getattr(part, "attr", None)) for part in ast.walk(node))

    def decides(name):
        todo, seen = [name], set()
        while todo:
            name = todo.pop()
            if name in {"settings_for", "_process_file", "queue_single_file", "scan_library"}:
                return True
            if name in names and name not in seen:
                seen.add(name)
                todo += names[name]
        return False

    deciding, refused = set(), set()
    for module in pkgutil.iter_modules(routes.__path__):
        module = importlib.import_module(f"app.api.routes.{module.name}")
        for route in getattr(getattr(module, "router", None), "routes", []):
            if decides(route.endpoint.__name__):
                deciding.add(route.path)
            if needs_readable_profiles in {d.dependency for d in route.dependencies}:
                refused.add(route.path)
    assert refused == {route for route, _ in WAYS_IN.values()}
    assert deciding == (refused | NOT_REFUSED) - LEAVES_IT_TO_THE_WORKER


def test_the_details_of_a_file_still_open(house):
    """With Ask Again not offered, as it would be refused. It is offered for this
    film otherwise: forgetting Keep would have its subtitle asked about again."""
    item = house.jobs["Answered.mkv"]

    def offered():
        for page in ("queue", "history"):
            reply = house.client.get(f"/api/{page}/{item}")
            assert reply.status_code == 200, reply.text
            yield reply.json()["file"]["ask_again_changes"]
    assert list(offered()) == [True, True]
    house.profiles(CUT_SHORT)
    assert list(offered()) == [False, False]


def test_a_scan_that_starts_just_then_reads_no_file(house):
    """The route and the scheduler look before they start one. If it went on,
    each file would fail with a traceback of its own."""
    from app.core.scanner import scan_library

    before = house.rows()
    house.profiles(CUT_SHORT)
    with house.factory() as db, pytest.raises(ProfilesUnreadable, match=re.escape(REASON)):
        scan_library(db, [str(house.library)], force_probe=True)
    assert house.rows() == before


def test_a_scheduled_scan_is_left_out(sched, monkeypatch, caplog):
    """Its time is used up, so that the log has one line for it and not one every
    minute. The next scan sees what this one would have."""
    clock = _scheduler._clock(monkeypatch, sched, 2027, 1, 1, 2, 59, 30)
    scan_route, started = _scheduler._scan_stub(monkeypatch, sched)
    _scheduler._scheduled(sched, "03:00", "04:00")
    sched._cfg["profiles"] = CUT_SHORT
    for _ in range(4):
        asyncio.run(sched._tick(None))
        clock.when += timedelta(minutes=1)
    assert (started, scan_route._scan_running) == ([], False)
    assert caplog.messages == [f"Scheduler: no scan at 03:00. {REASON}"]

    sched._cfg["profiles"] = []
    clock.when += timedelta(hours=1)
    asyncio.run(sched._tick(None))
    assert len(started) == 1


def test_an_import_waits_and_is_queued_after_the_repair(imports, monkeypatch, caplog):
    """With the ID it came with, and its record there for as long as it waits, for
    a stop meanwhile. Left to the next scan it would have neither."""
    from app.api.routes import webhooks

    def said():
        return [line for line in caplog.messages if line.startswith("The import of")]

    monkeypatch.setattr(webhooks, "PROFILES_RETRY_SECONDS", 0.02)
    _save(webhooks.SessionLocal, CUT_SHORT)

    async def receive_repair_and_wait():
        assert (await imports.sonarr(7))["status"] == "accepted"
        await _intake._until(said)
        await asyncio.sleep(0.2)      # ten looks, or so
        meanwhile = imports.items(), imports.rows()
        _save(webhooks.SessionLocal, "[]")
        await _intake._until(lambda: imports.items() and not imports.rows())
        return meanwhile

    assert imports.run(receive_repair_and_wait) == ([], [(imports.path, 7, None)])
    assert imports.items() == [("pending", 7, None)]
    assert said() == [f"The import of {imports.path} waits. {REASON}"]


# ── Claimed just before ──────────────────────────────────────────────────────
#
# The worker looks before it claims. These were claimed when it had looked, and
# the damage was there by the time they read the settings themselves.

def _told(run):
    """What the page is told by run(ws_manager, loop)."""
    sent = []

    class WS:
        async def broadcast_json(self, message):
            sent.append(message)

    async def go():
        await run(WS(), asyncio.get_running_loop())
    asyncio.run(go())
    return [(message["event"], message.get("status")) for message in sent]


def test_a_job_goes_back_to_the_queue(house):
    """As though never claimed, and the page says so ("BACK IN THE QUEUE")."""
    waiting = house.rows()
    job_id = house.worker._claim_next()
    assert house.rows() != waiting
    house.profiles(CUT_SHORT)
    assert _told(lambda ws, loop: house.worker._run_and_broadcast(job_id, ws, loop)) == [
        ("job_completed", "pending")]
    assert house.rows() == waiting


@pytest.mark.parametrize("way,status", [("AC3 Forge", "pending"),
                                        ("AC3 Forge's undo", "undo_pending")])
def test_an_ac3_forge_run_goes_back_too(house, way, status):
    route, body = WAYS_IN[way]
    house.client.post(route.format(job_id=house.forge_id), json=body(house))
    waiting = house.rows()
    house.profiles(CUT_SHORT)
    assert _told(lambda ws, loop: house.worker._process_next_forge(ws)) == [
        ("forge_job_started", None), ("forge_job_completed", status)]
    assert house.rows() == waiting
