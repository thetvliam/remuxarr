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

A question can also go while the request runs, which over a season takes
seconds: another tab settles it, or a scan or a finished job does. They were
all read at the start, and one gone by its file's turn failed the request with
the files after it never reached. The tests of that act from a session of
their own, on a connection of its own, at a point of the request where nothing
is uncommitted, as another tab's request would.

These run a real scan against a database in a file with ffprobe replaced,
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
"removed", only a file's first answer used, and the code stored as typed. All
of these but the last were run again, and killed here, once a question was
read at its file's turn.

For that change, 9 applied, 9 killed, each surviving first the tests above and
the older files that reach the code:

  * every question read at the start again
  * its stamp not compared at its file's turn, or the row left in the session
    (two)
  * one passed over not counted, in all or by the new route's reply (two)
  * a file skipped when one of its questions has gone, or processed with none
    left (two)
  * an answered question deleted from the file's first list, whichever it is in
  * a file that fails logged without its lists

Three more were covered: the count in the replies of the lists' own routes, an
answered question not deleted, and every question of the list deleted.

Four tests came when an answer and the end of a job were made to take turns
for a file (test_subtitle_answer_during_job.py, which has the rest of that
record). 4 applied, 4 killed, each surviving first the suite as it stood:

  * a file's stored answers not read again under the lock, or only its
    confirmations not (two)
  * a file that is refused keeping the lock
  * a file whose record has been deleted meanwhile looked for nowhere
"""
import json
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

import app.api.routes._language_review as lr
import app.core.scanner as scanner
from app.core.scanner import scan_library
from app.database.models import (
    AppSetting, AudioLanguageFlag, Base, MediaFile, PlannedAction, QueueItem,
    SubtitleLanguageFlag,
)
from app.database.session import get_db
from tests.engine_disposal import dispose_after_test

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

    # In a file, for the tests that need a second connection to it.
    engine = dispose_after_test(create_engine(
        f"sqlite:///{tmp_path}/remuxarr.db", connect_args={"check_same_thread": False}))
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
        client=client, session=sessionmaker(bind=engine, autoflush=False),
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


def _meanwhile(case, monkeypatch, action, step="probe_ahead"):
    """Have `action` done by another tab the first time a request gets to this
    step: its first file's probe, unless said otherwise. It is given a session
    of its own."""
    real = getattr(lr, step)
    done = []

    def then(*args, **kwargs):
        if not done:
            done.append(True)
            with case.session() as other:
                action(other)
        return real(*args, **kwargs)

    monkeypatch.setattr(lr, step, then)
    return done


def _confirms(file_id):
    """Another tab pressing Confirm Correct on this file's audio."""
    from app.api.routes.audio_language import ignore_flags
    return lambda other: ignore_flags(lr.IgnoreRequest(file_ids=[file_id]), other)


def test_a_question_settled_meanwhile_is_passed_over(review, monkeypatch):
    """Beta's is settled while Alpha is answered. Gamma, after it, still gets
    its answer, and what the other tab said of Beta stands."""
    review.add("Gamma.mkv", audio=1, subtitles=0)
    review.scan()
    a1, a2 = review.rows("audio", "Alpha.mkv")
    [b1], [g1] = review.rows("audio", "Beta.mkv"), review.rows("audio", "Gamma.mkv")
    looks = []
    process = lr._process_file
    monkeypatch.setattr(lr, "_process_file", lambda db, path, *a, **k: (
        looks.append(os.path.basename(path)), process(db, path, *a, **k)))
    done = _meanwhile(review, monkeypatch, _confirms(b1["file_id"]))

    reply = review.post(audio={"languages": _answers(
        (a1, "eng"), (a2, "ger"), (b1, "ita"), (g1, "ita"))})

    assert done and reply.status_code == 200
    assert reply.json() == {"applied": 2, "errors": [], "deferred": [], "removed": [],
                            "dry_run": False, "confirmed": 0, "gone": 1}
    assert looks == ["Alpha.mkv", "Gamma.mkv"], "a file with no question left was processed"
    assert _planned(review, "Gamma.mkv") == [{1: "ita"}]
    beta = review.media("Beta.mkv")
    assert beta.audio_language_overrides is None
    assert beta.und_audio_threshold_acknowledged is True


def test_a_lists_own_route_passes_it_over_too(review, monkeypatch):
    """With the reply it has always given."""
    a1, _a2 = review.rows("audio", "Alpha.mkv")
    [b1] = review.rows("audio", "Beta.mkv")
    done = _meanwhile(review, monkeypatch, _confirms(b1["file_id"]))
    reply = review.client.post("/api/audio-language-review/apply", json={
        "flag_ids": [a1["id"], b1["id"]], "target_language": "eng"})
    assert done and reply.status_code == 200
    assert reply.json() == {"applied": 1, "errors": [], "deferred": [], "dry_run": False}


def test_a_files_other_answer_is_still_given(review, monkeypatch):
    """Beta's audio question goes; its subtitle's does not."""
    a1, _a2 = review.rows("audio", "Alpha.mkv")
    [b1], [b2] = review.rows("audio", "Beta.mkv"), review.rows("subtitle", "Beta.mkv")
    done = _meanwhile(review, monkeypatch, _confirms(b1["file_id"]))
    reply = review.send(audio={"languages": _answers((a1, "eng"), (b1, "ita"))},
                        subtitle={"languages": _answers((b2, "ger"))})
    assert done and (reply["applied"], reply["gone"]) == (2, 1)
    assert _planned(review, "Beta.mkv") == [{2: "ger"}]
    assert review.rows("subtitle", "Beta.mkv") == []


def test_a_question_that_takes_its_id_meanwhile_is_not_answered(review, monkeypatch):
    """Beta's question, the newest, is settled and the next film imported while
    Alpha is answered: SQLite gives the new question the same id."""
    a1, _a2 = review.rows("audio", "Alpha.mkv")
    [b1] = review.rows("audio", "Beta.mkv")
    ids = []

    def settled_and_imported(other):
        _confirms(b1["file_id"])(other)
        gamma = MediaFile(path=str(review.root / "Gamma.mkv"), filename="Gamma.mkv",
                          directory=str(review.root), size=1, mtime=1.0)
        other.add(gamma)
        other.flush()
        question = AudioLanguageFlag(file_id=gamma.id, stream_index=1,
                                     detected_language="und", origin="undefined")
        other.add(question)
        other.commit()
        ids.append(question.id)

    _meanwhile(review, monkeypatch, settled_and_imported)
    reply = review.send(audio={"languages": _answers((a1, "eng"), (b1, "ita"))})

    assert ids == [b1["id"]], "the id was not given again, so this proves nothing"
    assert (reply["applied"], reply["gone"]) == (1, 1)
    assert len(review.rows("audio", "Gamma.mkv")) == 1, "the new question was settled"
    assert review.media("Beta.mkv").audio_language_overrides is None


def test_a_question_that_goes_in_its_files_own_turn_is_still_answered(review, monkeypatch):
    """Settled after it was read and before its sidecar is renamed. The turn
    goes by what it read, so both sidecars get their names."""
    _extracted(review, "Alpha.und.srt", "Alpha.2.und.srt")
    by_name = {os.path.basename(r["extracted_path"]): r
               for r in review.rows("subtitle", "Alpha.mkv")}
    ids = [r["id"] for r in by_name.values()]

    def settled(other):
        other.query(SubtitleLanguageFlag).filter(SubtitleLanguageFlag.id.in_(ids)).delete()
        other.commit()

    done = _meanwhile(review, monkeypatch, settled, step="_remove_if_not_kept")
    reply = review.post(subtitle={"languages": _answers(
        (by_name["Alpha.und.srt"], "fre"), (by_name["Alpha.2.und.srt"], "spa"))})
    assert done and reply.status_code == 200
    assert (reply.json()["applied"], reply.json()["errors"]) == (1, [])
    assert _sidecars(review) == ["Alpha.2.es.srt", "Alpha.fr.srt"]


def test_an_answer_given_meanwhile_for_the_same_file_is_kept(review, monkeypatch):
    """Another tab's, for Alpha's other audio track, stored after this request
    has read Alpha's answers and before it stores its own."""
    from app.api.routes.audio_language import AUDIO_LANGUAGE_REVIEW

    a1, a2 = review.rows("audio", "Alpha.mkv")

    def answers_the_other(other):
        lr.apply_answers(other, [
            lr.answer_for(other, AUDIO_LANGUAGE_REVIEW, a2["id"], "ger")])
    done = _meanwhile(review, monkeypatch, answers_the_other, step="descriptors_by_stream")
    review.send(audio={"languages": _answers((a1, "eng"))})
    assert done
    assert _planned(review, "Alpha.mkv") == [{1: "eng", 2: "ger"}]


def test_a_language_takes_back_a_confirmation_given_meanwhile(review, monkeypatch):
    """As it does one given before: the language is the more specific of the
    two, and Alpha's other subtitle is asked about again."""
    from app.api.routes.subtitle_language import ignore_flags

    s3, _s4 = review.rows("subtitle", "Alpha.mkv")
    done = _meanwhile(review, monkeypatch, lambda other: ignore_flags(
        lr.IgnoreRequest(file_ids=[s3["file_id"]]), other), step="descriptors_by_stream")
    review.send(subtitle={"languages": _answers((s3, "fre"))})
    assert done
    assert review.media("Alpha.mkv").subtitle_language_ignored is False
    assert [r["stream_index"] for r in review.rows("subtitle", "Alpha.mkv")] == [4]


def test_a_file_that_is_refused_does_not_keep_the_database_locked(review, monkeypatch):
    """Alpha's question is about a track it does not have. By Beta's turn,
    whose disk can be asleep, another connection can write."""
    import sqlite3

    a1, _a2 = review.rows("audio", "Alpha.mkv")
    [b1] = review.rows("audio", "Beta.mkv")
    review.db.query(AudioLanguageFlag).filter(AudioLanguageFlag.id == a1["id"]).update(
        {"stream_index": 9})
    review.db.commit()
    question, seen = lr._question, []

    def then_beta(db, answer):
        if answer.file_id == b1["file_id"]:
            other = sqlite3.connect(db.get_bind().url.database, timeout=0,
                                    isolation_level=None)
            try:
                other.execute("BEGIN IMMEDIATE")
                other.execute("ROLLBACK")
                seen.append("free")
            except sqlite3.OperationalError as exc:
                seen.append(str(exc))
            finally:
                other.close()
        return question(db, answer)
    monkeypatch.setattr(lr, "_question", then_beta)
    reply = review.send(audio={"languages": _answers((a1, "eng"), (b1, "ita"))})
    assert seen == ["free"]
    assert reply["applied"] == 1
    assert ["not in this file any more" in e["error"] for e in reply["errors"]] == [True]


def test_a_file_whose_record_goes_meanwhile_is_recorded_again(review, monkeypatch):
    """As Clear Database in another tab has it go. The film is still there, so
    it is looked at as one never seen."""
    [b1] = review.rows("audio", "Beta.mkv")

    def clears(other):
        scanner._delete_media_file_and_related(other, other.get(MediaFile, b1["file_id"]))
        other.commit()
    done = _meanwhile(review, monkeypatch, clears)
    reply = review.send(audio={"languages": _answers((b1, "ita"))})
    assert done
    assert (reply["applied"], reply["errors"]) == (1, [])
    assert [r["stream_index"] for r in review.rows("audio", "Beta.mkv")] == [1]


def test_both_questions_of_a_file_being_processed_are_settled(review):
    """Its answers are kept for when the job ends, and nothing looks at the
    file until then, so what settles its questions is the request alone. The
    two lists count their ids apart, and here the two are the same."""
    [b1], [b2] = review.rows("audio", "Beta.mkv"), review.rows("subtitle", "Beta.mkv")
    assert b1["id"] == b2["id"]
    job = review.db.query(QueueItem).filter(QueueItem.file_id == b1["file_id"]).one()
    job.status = "processing"
    review.db.commit()

    reply = review.send(audio={"languages": _answers((b1, "ita"))},
                        subtitle={"languages": _answers((b2, "ger"))})

    assert (reply["applied"], reply["deferred"]) == (0, [b1["file_id"]])
    assert review.rows("audio", "Beta.mkv") == [] and review.rows("subtitle", "Beta.mkv") == []
    assert len(review.rows("audio")) == 2 and len(review.rows("subtitle")) == 2


def test_a_file_that_fails_is_logged_with_its_lists_and_the_rest_go_on(review, monkeypatch, caplog):
    a1, _a2 = review.rows("audio", "Alpha.mkv")
    [b1], [b2] = review.rows("audio", "Beta.mkv"), review.rows("subtitle", "Beta.mkv")
    process = lr._process_file

    def fails_on_beta(db, path, *args, **kwargs):
        if path.endswith("Beta.mkv"):
            raise ValueError("no container")
        return process(db, path, *args, **kwargs)

    monkeypatch.setattr(lr, "_process_file", fails_on_beta)
    reply = review.send(audio={"languages": _answers((b1, "ita"), (a1, "eng"))},
                        subtitle={"languages": _answers((b2, "ger"))})
    assert reply["applied"] == 1
    assert reply["errors"] == [{"file_id": b1["file_id"], "error": "no container"}]
    assert "Failed to apply audio and subtitle language to" in caplog.text


def test_the_app_serves_the_route():
    from app.main import app
    assert ROUTE in app.openapi()["paths"]
