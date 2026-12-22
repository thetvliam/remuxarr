"""
POST /api/language-review/apply: the answers of both language lists in one
request.

Each list's own apply takes one language, so a file with several untagged
tracks was answered in several requests, and its job could start after the
first: measured with the real app, three answers three seconds apart wrote
an MKV three times. The Review page is to collect the answers and send them
together, so a file has to be handled once, with each track getting its own
language from the list it was asked in.

Answers that are collected are also held, and a held answer can outlive its
question. SQLite gives a deleted row's id to the next one, so the ids alone
can come to mean another film: measured with the real app, a held answer was
stored for the next film added. An answer therefore says when its question
was asked, and a confirmed file when it was added.

These run a real scan against an in-memory database with ffprobe replaced,
and go through HTTP: the lists give the rows, and the rows give the request,
as on the page. Applying a language in general, the running job, the rename
and the removal are covered where each list's own route is.

Verified by mutation, 21 applied, 21 killed. In the shared apply_answers and
the list route, each surviving first the older test files that reach them:

  * one language stored, renamed to, or judged by the keep list for every
    answer in a file (three mutants)
  * a file handled once for each list
  * only the first list's Confirm Correct taken back
  * every answer stored in the first list's column
  * the question stamped with its file's time, or the file with the
    question's (two)
  * a rename error naming only the last answer's language

In the new route, which only these tests call:

  * the lists' answers swapped
  * confirmations carried out before the answers, or only audio's (two)
  * a confirmation carried out for a file whose answer failed
  * the question's stamp, or the file's, not compared (two)
  * either stamp optional (two)
  * what has gone not counted, for a question or for a file (two)
  * the language not checked
  * the route not registered in the app

Three more were already covered by older tests: the audio reply listing
"removed", only a file's first answer used, and the code stored as typed.
"""
import json
import os
from types import SimpleNamespace

import pytest

import app.api.routes._language_review as lr
import app.core.scanner as scanner
from app.core.scanner import scan_library
from app.database.models import (
    AppSetting, Base, MediaFile, PlannedAction, QueueItem,
    SubtitleLanguageFlag,
)
from app.database.session import get_db
from tests.conftest import memory_engine

ROUTE = "/api/language-review/apply"


def _probe(audio, subtitles):
    """A Matroska with this many untagged tracks of each kind."""
    streams = [{"index": 0, "codec_type": "video", "codec_name": "h264"}]
    for _ in range(audio):
        streams.append({"index": len(streams), "codec_type": "audio",
                        "codec_name": "aac", "channels": 2})
    for _ in range(subtitles):
        streams.append({"index": len(streams), "codec_type": "subtitle",
                        "codec_name": "subrip"})
    return {"format": {"format_name": "matroska,webm", "duration": "1.0"},
            "streams": streams}


@pytest.fixture
def review(tmp_path, monkeypatch):
    """
    Two films under Always Ask, scanned: Alpha with two untagged audio tracks
    (streams 1 and 2) and two untagged subtitles (3 and 4), Beta with one of
    each (1 and 2). The container is left alone and subtitles stay inside,
    so the language questions are all there is to do.
    """
    from fastapi import FastAPI
    from sqlalchemy.orm import sessionmaker
    from starlette.testclient import TestClient

    from app.api.routes import audio_language, language_answers, subtitle_language

    engine = memory_engine()
    Base.metadata.create_all(engine)
    # As the app's own sessions are.
    db = sessionmaker(bind=engine, autoflush=False)()
    root = tmp_path / "films"
    root.mkdir()
    probes = {}
    monkeypatch.setattr(scanner, "probe_file", lambda p, *_a, **_kw: probes[p])
    for key, value in {"dry_run_mode": False, "prefer_mp4_container": False,
                       "extract_text_subtitles_to_srt": False,
                       "keep_audio_languages": ["eng", "ger", "ita"],
                       "keep_subtitle_languages": ["fre", "spa", "ger"],
                       "fix_undefined_language": "always_ask",
                       "fix_undefined_language_audio": "always_ask",
                       "scan_paths": [str(root)]}.items():
        db.merge(AppSetting(key=key, value=json.dumps(value)))
    db.commit()

    app = FastAPI()
    for module in (audio_language, subtitle_language, language_answers):
        app.include_router(module.router)
    # Each route's own get_db: see _client in test_subtitle_language_review.
    for dependency in {get_db, lr.get_db, language_answers.get_db}:
        app.dependency_overrides[dependency] = lambda: db
    client = TestClient(app)

    def add(name, audio, subtitles):
        path = root / name
        path.write_bytes(b"\0" * 64)
        probes[str(path)] = _probe(audio, subtitles)
        return path

    def rows(kind, name=None):
        """What the page lists, for one film or for all."""
        items = client.get(f"/api/{kind}-language-review/").json()["items"]
        return [i for i in items if name in (None, i["filename"])]

    def media(name):
        db.expire_all()
        return db.query(MediaFile).filter(MediaFile.filename == name).one()

    case = SimpleNamespace(
        db=db, root=root, probes=probes, add=add, rows=rows, media=media,
        scan=lambda **kw: scan_library(db, [str(root)], **kw),
        post=lambda **body: client.post(ROUTE, json=body),
        send=lambda **body: client.post(ROUTE, json=body).json(),
    )
    # One at a time, so that Beta has the newest file and the newest question
    # in each list: a scan takes files as the folder lists them.
    case.alpha = add("Alpha.mkv", audio=2, subtitles=2)
    case.scan()
    case.beta = add("Beta.mkv", audio=1, subtitles=1)
    case.scan()
    yield case
    db.close()


def _answers(*pairs):
    """(row, language) pairs as the page sends them."""
    return [{"flag_id": row["id"], "flagged_at": row["flagged_at"],
             "language": language} for row, language in pairs]


def _confirmed(*rows):
    return [{"file_id": row["file_id"], "file_added_at": row["file_added_at"]}
            for row in rows]


def _planned(case, name):
    """Each pending job of a film, as {stream: language it sets}."""
    jobs = (case.db.query(QueueItem)
                .filter(QueueItem.file_id == case.media(name).id,
                        QueueItem.status == "pending").all())
    return [{a.stream_index: a.target_language
             for a in case.db.query(PlannedAction)
                          .filter(PlannedAction.queue_item_id == job.id)
             if a.target_language}
            for job in jobs]


def test_every_answer_for_a_file_goes_into_one_job(review, monkeypatch):
    """Four tracks, four languages, both lists: one job that sets them all,
    from one look at the file. A second film in the same request keeps its
    own."""
    looks = []
    process = lr._process_file

    def counted(db, path, *args, **kwargs):
        looks.append(os.path.basename(path))
        return process(db, path, *args, **kwargs)

    monkeypatch.setattr(lr, "_process_file", counted)
    # An answer takes back an earlier Confirm Correct, in either list.
    alpha = review.media("Alpha.mkv")
    alpha.und_audio_threshold_acknowledged = True
    alpha.subtitle_language_ignored = True
    review.db.commit()

    a1, a2 = review.rows("audio", "Alpha.mkv")
    s3, s4 = review.rows("subtitle", "Alpha.mkv")
    [b1], [b2] = review.rows("audio", "Beta.mkv"), review.rows("subtitle", "Beta.mkv")
    reply = review.send(
        audio={"languages": _answers((a1, "eng"), (a2, "ger"), (b1, "ita"))},
        subtitle={"languages": _answers((s3, "fre"), (s4, "spa"), (b2, "ger"))})

    assert reply == {"applied": 2, "errors": [], "deferred": [], "removed": [],
                     "dry_run": False, "confirmed": 0, "gone": 0}
    assert _planned(review, "Alpha.mkv") == [{1: "eng", 2: "ger", 3: "fre", 4: "spa"}]
    assert _planned(review, "Beta.mkv") == [{1: "ita", 2: "ger"}]
    assert sorted(looks) == ["Alpha.mkv", "Beta.mkv"], "a file was decided more than once"
    assert review.rows("audio") == [] and review.rows("subtitle") == []
    alpha = review.media("Alpha.mkv")
    assert alpha.und_audio_threshold_acknowledged is False
    assert alpha.subtitle_language_ignored is False


def _extracted(case, *names):
    """Alpha as a job leaves it once it has extracted the subtitles: they are
    not in the file, and each question is about its sidecar."""
    flags = (case.db.query(SubtitleLanguageFlag)
                 .filter(SubtitleLanguageFlag.file_id == case.media("Alpha.mkv").id)
                 .order_by(SubtitleLanguageFlag.stream_index).all())
    for n, (flag, name) in enumerate(zip(flags, names), start=1):
        (case.root / name).write_text("text")
        flag.stream_index = -n
        flag.extracted_path = str(case.root / name)
    case.db.commit()
    case.probes[str(case.alpha)] = _probe(audio=2, subtitles=0)
    case.scan(force_probe=True)


def _sidecars(case):
    return sorted(p.name for p in case.root.glob("*.srt"))


def test_each_sidecar_takes_its_own_language(review):
    _extracted(review, "Alpha.und.srt", "Alpha.2.und.srt")
    by_name = {os.path.basename(r["extracted_path"]): r
               for r in review.rows("subtitle", "Alpha.mkv")}
    review.send(subtitle={"languages": _answers(
        (by_name["Alpha.und.srt"], "fre"), (by_name["Alpha.2.und.srt"], "spa"))})
    assert _sidecars(review) == ["Alpha.2.es.srt", "Alpha.fr.srt"]


def test_each_sidecar_is_judged_by_its_own_language(review):
    """Kept or removed by Keep Subtitle Languages, which holds French and
    not Japanese here."""
    _extracted(review, "Alpha.und.srt", "Alpha.2.und.srt")
    by_name = {os.path.basename(r["extracted_path"]): r
               for r in review.rows("subtitle", "Alpha.mkv")}
    reply = review.send(subtitle={"languages": _answers(
        (by_name["Alpha.und.srt"], "fre"), (by_name["Alpha.2.und.srt"], "jpn"))})
    assert _sidecars(review) == ["Alpha.fr.srt"]
    assert reply["removed"] == [str(review.root / "Alpha.2.und.srt")]


def test_a_file_can_have_a_track_answered_and_its_others_confirmed(review):
    """The answer clears the switch the confirmation sets, so the order they
    are carried out in decides whether the confirmation lasts."""
    a1, _a2 = review.rows("audio", "Alpha.mkv")
    s3, _s4 = review.rows("subtitle", "Alpha.mkv")
    reply = review.send(
        audio={"languages": _answers((a1, "eng")), "confirmed": _confirmed(a1)},
        subtitle={"confirmed": _confirmed(s3)})

    assert (reply["applied"], reply["confirmed"], reply["gone"]) == (1, 2, 0)
    assert _planned(review, "Alpha.mkv") == [{1: "eng"}]
    assert review.rows("audio", "Alpha.mkv") == []
    assert review.rows("subtitle", "Alpha.mkv") == []
    # The next look at the file asks about neither the confirmed audio track
    # nor the subtitles, and Beta, which nobody answered, is still asked about.
    review.scan(recheck=True)
    assert {r["filename"] for r in review.rows("audio") + review.rows("subtitle")} == {"Beta.mkv"}


def test_answers_held_for_a_film_that_has_gone_do_not_reach_the_next_one(review):
    """The next film takes the deleted one's file id and its questions' ids,
    as the asserts in the middle check: without that this proves nothing."""
    [audio], [subtitle] = review.rows("audio", "Beta.mkv"), review.rows("subtitle", "Beta.mkv")
    review.beta.unlink()
    review.scan()
    review.add("Gamma.mkv", audio=1, subtitles=1)
    review.scan()
    [now_audio], [now_subtitle] = (review.rows("audio", "Gamma.mkv"),
                                   review.rows("subtitle", "Gamma.mkv"))
    assert (now_audio["id"], now_subtitle["id"]) == (audio["id"], subtitle["id"])
    assert now_audio["file_id"] == audio["file_id"]

    reply = review.send(audio={"languages": _answers((audio, "ita"))},
                        subtitle={"confirmed": _confirmed(subtitle)})

    assert (reply["applied"], reply["confirmed"], reply["gone"]) == (0, 0, 2)
    gamma = review.media("Gamma.mkv")
    assert gamma.audio_language_overrides is None
    assert gamma.subtitle_language_ignored is not True
    assert review.rows("audio", "Gamma.mkv") and review.rows("subtitle", "Gamma.mkv")


def test_an_answer_without_its_stamp_is_refused(review):
    """Rather than given to whichever question has the id."""
    [row] = review.rows("audio", "Beta.mkv")
    answer, confirmed = _answers((row, "ita"))[0], _confirmed(row)[0]
    del answer["flagged_at"], confirmed["file_added_at"]
    assert review.post(audio={"languages": [answer]}).status_code == 422
    assert review.post(audio={"confirmed": [confirmed]}).status_code == 422


def test_a_bad_code_anywhere_changes_nothing(review):
    [audio], [subtitle] = review.rows("audio", "Beta.mkv"), review.rows("subtitle", "Beta.mkv")
    reply = review.post(audio={"languages": _answers((audio, "ita"))},
                        subtitle={"languages": _answers((subtitle, "english"))})
    assert reply.status_code == 400
    assert "language must be" in reply.json()["detail"]
    assert review.media("Beta.mkv").audio_language_overrides is None
    assert len(review.rows("audio", "Beta.mkv")) == 1


def test_a_file_whose_answer_failed_keeps_its_questions(review):
    """These sidecars' names do not carry the language they were extracted
    under, so neither can be renamed and both are to be asked about again.
    Confirming the file in the same request deletes every question it has in
    the list, those two included."""
    _extracted(review, "Alpha.one.srt", "Alpha.two.srt")
    s1, s2 = review.rows("subtitle", "Alpha.mkv")
    reply = review.send(subtitle={"languages": _answers((s1, "fre"), (s2, "spa")),
                                  "confirmed": _confirmed(s1)})
    [error] = reply["errors"]
    assert "could not be renamed to carry" in error["error"]
    assert "fre" in error["error"] and "spa" in error["error"]
    assert reply["confirmed"] == 0
    assert len(review.rows("subtitle", "Alpha.mkv")) == 2


def test_the_app_serves_the_route():
    from app.main import app
    assert ROUTE in app.openapi()["paths"]
