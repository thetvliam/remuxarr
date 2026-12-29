"""
What reaches the application log, and so the log viewer on the Settings page.

Two lines recorded which container a file was decided and written as. Each
was written at info level, one for every file analysed and one for every
FFmpeg command, and in a scan of the test library (tools/testlib) the two
came to nearly a third of the log. The viewer keeps a fixed number of lines,
so each one pushed out a line that says what was done. They are debug lines
now: the viewer never takes those, and the container log shows them only
with REMUXARR_DEBUG on.

Each line the buffer holds is numbered, so that the viewer, which fetches the
whole buffer every few seconds, can tell a line it has from a new one and keep
the one being read where it is (LogViewer.place.test.jsx covers that side).

The database library writes lines of its own: a statement that failed, in the
text of its error, and with REMUXARR_DEBUG on every statement there is. Both
held the values too, so an API key whose save had failed was in the
container's log, which people post in public. They hold the statement alone
now.

Verified by mutation, 4 applied, 4 killed. The whole suite as it stood passed
with both lines at info, which is how they were, and with both removed:

  • the decision's line back at info
  • the command builder's line back at info
  • the decision's line never written
  • the command builder's line never written

The numbers, 3 applied, 3 killed. The first two passed the whole suite as it
stood, and the third the frontend tests that render the viewer:

  • a clear starts the numbers again
  • a line's number is its place in the list
  • the viewer asks for 200 lines (killed in LogViewer.place.test.jsx too)

The values, 3 applied, 3 killed. All three passed the whole suite as it stood
(4550 tests):

  • the values shown
  • the values hidden with REMUXARR_DEBUG on, and not without it
  • the values hidden without it, and not with it
"""
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import logs
from app.core.decision import analyze_file
from app.core.ffmpeg import build_ffmpeg_command, determine_output_path
from app.core.log_handler import MAX_RECORDS, MemoryLogHandler
from app.core.probe import MEDIA_EXTENSIONS
from tests.conftest import make_file_info, make_track


REPO = Path(__file__).parent.parent
SETTINGS_UI = REPO / "frontend" / "src" / "components" / "settings"


def _levels(caplog, start):
    """The level of each captured line that begins with `start`."""
    return [r.levelname for r in caplog.records if r.getMessage().startswith(start)]


def test_the_container_trace_lines_are_debug_lines(settings, caplog):
    """Still written, for someone tracing a wrong container with
    REMUXARR_DEBUG on, and at no level the viewer takes."""
    path = "/media/x/film.mkv"
    tracks = [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, track_type="audio", codec="aac",
                   language="eng", is_default=True),
    ]
    with caplog.at_level(logging.DEBUG):
        decision = analyze_file(
            make_file_info(path=path, container="mkv"), tracks, settings)
        build_ffmpeg_command(
            path, determine_output_path(path, decision), decision, tracks)

    assert _levels(caplog, "analyze_file: ") == ["DEBUG"]
    assert _levels(caplog, "build_ffmpeg_command: ") == ["DEBUG"]


# ── Numbered lines ───────────────────────────────────────────────────────────

def _write(handler, *messages):
    for message in messages:
        handler.handle(logging.LogRecord(
            "app.core.worker", logging.INFO, __file__, 1, message, None, None))


def _numbered(records):
    return [(r["id"], r["message"]) for r in records]


def test_a_line_keeps_its_number_as_older_ones_drop_off():
    """The number is the line's own, not its place in the list, which changes
    with every new line once the buffer is full."""
    handler = MemoryLogHandler(maxlen=3)

    _write(handler, "a", "b", "c")
    assert _numbered(handler.get_records()) == [(1, "a"), (2, "b"), (3, "c")]

    _write(handler, "d", "e")
    assert _numbered(handler.get_records()) == [(3, "c"), (4, "d"), (5, "e")]


def test_clearing_the_log_does_not_start_the_numbers_again():
    """A viewer open elsewhere still shows the old lines until its next fetch,
    and would take new ones with their numbers for them."""
    handler = MemoryLogHandler()
    _write(handler, "a", "b")

    handler.clear()
    _write(handler, "c")

    assert _numbered(handler.get_records()) == [(3, "c")]


def test_the_viewer_asks_for_every_line_kept_and_gets_them(monkeypatch):
    """The viewer's number is its own constant, as the two share no code. One
    above the buffer's size is refused, which would leave the log empty, and
    one below it hides lines that are still there."""
    source = (SETTINGS_UI / "LogViewer.jsx").read_text(encoding="utf-8")
    limit = int(re.search(r"^const LIMIT = (\d+);$", source, re.M).group(1))
    assert limit == MAX_RECORDS

    handler = MemoryLogHandler()
    _write(handler, *(f"line {n}" for n in range(1, MAX_RECORDS + 21)))
    monkeypatch.setattr(logs, "get_handler", lambda: handler)
    app = FastAPI()
    app.include_router(logs.router)

    reply = TestClient(app).get("/api/logs/", params={"limit": limit})

    assert reply.status_code == 200
    assert _numbered(reply.json()["records"]) == [
        (n, f"line {n}") for n in range(21, MAX_RECORDS + 21)]


def test_the_viewer_knows_every_container_remuxarr_scans():
    """The viewer dims a file's folder so that its name stands out, and finds
    where the name ends by its extension. A container added here and not
    there would leave its files' paths all one colour."""
    source = (SETTINGS_UI / "logLines.js").read_text(encoding="utf-8")
    listed = re.search(r"^const MEDIA = \[(.*)\];$", source, re.M).group(1)

    assert {f".{ext}" for ext in re.findall(r'"(\w+)"', listed)} == MEDIA_EXTENSIONS


# ── What the database library writes ─────────────────────────────────────────

# Saves one API key, is refused another, and logs that as the server does.
# What the viewer would show is printed after it. The keys are arguments, as a
# traceback shows the lines of the script.
SAVE_KEYS = """
import logging
import sys

from sqlalchemy import text

import app.main
from app.core.log_handler import get_handler
from app.database.session import SessionLocal, init_db, update_app_setting

init_db()
with SessionLocal() as db:
    update_app_setting(db, "sonarr_api_key", sys.argv[1])
    db.execute(text("CREATE TRIGGER refuse BEFORE UPDATE ON app_settings "
                    "BEGIN SELECT RAISE(ABORT, 'refused'); END"))
    try:
        update_app_setting(db, "sonarr_api_key", sys.argv[2])
    except Exception:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
print(*(record["message"] for record in get_handler().get_records()), sep="\\n")
"""


def _log_of_saving_keys(tmp_path, debug):
    """In a process of its own, as the engine and the log are set up once in
    each, when the app is imported."""
    child = subprocess.run(
        [sys.executable, "-c", SAVE_KEYS, "KEY-SAVED", "KEY-REFUSED"],
        cwd=REPO, capture_output=True, text=True, timeout=120,
        env={**os.environ, "REMUXARR_DEBUG": debug, "REMUXARR_TEMP_DIR": str(tmp_path / "tmp"),
             "REMUXARR_DATABASE_PATH": str(tmp_path / "remuxarr.db")})
    assert child.returncode == 0, child.stderr[-3000:]
    return child.stdout + child.stderr


def test_a_key_whose_save_fails_is_not_in_the_log(tmp_path):
    log = _log_of_saving_keys(tmp_path, debug="false")

    assert "[SQL: UPDATE app_settings SET value=?" in log, "the refused save was not logged"
    assert "KEY-REFUSED" not in log


def test_a_key_saved_in_debug_mode_is_not_in_the_log(tmp_path):
    log = _log_of_saving_keys(tmp_path, debug="true")

    assert "| UPDATE app_settings SET value=?" in log, "the statements were not logged"
    assert "KEY-SAVED" not in log
