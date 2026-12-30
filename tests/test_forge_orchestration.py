"""
_process_next_forge — the loop step that runs an AC3 forge job.

Uncovered end to end. It matters more than its size suggests because forge is
the only pipeline that rewrites a file IN PLACE: run_forge_command is handed
output_path=input_path, so there is no untouched original to fall back on if
this function mishandles a failure. Everything the main remux pipeline gets
from staging a separate output file, forge has to get right here.

The collaborators all come from app.core.forge and are imported inside the
function body, so they are patched on that module. What is under test is the
orchestration — what gets claimed, what gets broadcast, which branch a
failure takes, and what is passed to whom — not FFmpeg itself.

Verified by mutation: 17 mutations of _process_next_forge, each killed by at
least one test here. Two are worth naming because nothing else catches them:

  • dropping the load-time settle path (`if job_data is None:` → `if False:`),
    which strands a job in the UI at whatever the last poll saw, and
  • letting the command builders sit OUTSIDE the try, so a ValueError from an
    unknown container escapes uncaught and leaves the row at "processing" —
    the exact wedged state recover_interrupted_jobs exists to clean up.

Revert capture came later — a forge run goes through it as a job does. Ten
mutants, run against the suite as it stood first and all surviving it, all
killed now, by the tests at the end of this file and by the real-FFmpeg
forge tests in test_revert_multiple_jobs: the hook not handed to the run,
run_forge_command not forwarding it, the point not recorded after success,
recorded after a failure, fingerprinted from the temp file, the sidecar
kept after a failed run, kept after an exception, capture not told it is a
forge run, a capture refusal ignored, and forge sidecars named like a
queue job's (the last by test_revert_capture).

forge_job_progress's label is checked in
test_progress_reaches_both_the_database_and_the_socket, which pinned FFmpeg's
speed figure until that left the payload. Its mutant, the label blanked
while FFmpeg runs and kept for the copy into place, survived the suite
first. Blanking it throughout did not: test_forge_shutdown waits for the
copy's label to hold a run there, and times out without it.

The number handed to run_forge_command, which its log lines name: one mutant,
the wrong number, survived the suite first and is killed by
test_the_run_is_told_its_own_job_number.
"""
import asyncio
import logging
from dataclasses import dataclass

import pytest


# ── Harness ──────────────────────────────────────────────────────────────────

@dataclass
class _Result:
    success:     bool
    output_path: str | None
    output_size: int | None
    error:       str | None


class _WS:
    """Records broadcasts in order so the event sequence can be asserted."""

    def __init__(self):
        self.events = []

    async def broadcast_json(self, payload):
        self.events.append(payload)

    def names(self):
        return [e["event"] for e in self.events]

    def first(self, name):
        return next(e for e in self.events if e["event"] == name)


def _job_data(**over):
    data = {
        "file_id":              3,
        "app_cfg":              {"revert_enabled": True},
        "file_path":            "/media/Show/ep.mkv",
        "source_print":         None,
        "is_undo":              False,
        "container":            "mkv",
        "aac_stream_index":     1,
        "audio_track_count":    2,
        "undo_audio_output_index": 1,
        "job_timeout_minutes":  120,
        # load_forge_job_data reads add_faststart_to_mp4 and passes it to the
        # command builders. _process_next_forge indexes it directly rather
        # than .get()-ing a default, so a producer that stopped supplying it
        # fails the job loudly instead of silently emitting +faststart on a
        # library where the setting is off.
        "add_faststart":        True,
    }
    data.update(over)
    return data


@pytest.fixture
def forge(monkeypatch, tmp_path):
    """
    Patch app.core.forge with recording stubs and return the namespace so a
    test can adjust individual pieces. Defaults describe a successful add.

    _calls and _capture_answer are set on the module through monkeypatch,
    which removes them when the test ends, even after a test assigns
    _capture_answer itself; assigned directly, they stayed on the real
    app.core.forge for the rest of the run.
    """
    import app.core.forge as forge_mod
    import app.core.worker as worker

    calls = {
        "claimed":   0,
        "finish":    [],
        "progress":  [],
        "built":     [],
        "ran":       [],
        "plex":      [],
        "captures":  [],
        "recorded":  [],
        "sidecars":  [],
        "probed":    [],
    }

    def claim_next_forge_job():
        calls["claimed"] += 1
        return 7 if calls["claimed"] == 1 else None

    def load_forge_job_data(job_id):
        return _job_data()

    def build_add_ac3_command(**kw):
        calls["built"].append(("add", kw))
        return ["ffmpeg", "add"]

    def build_undo_command(**kw):
        calls["built"].append(("undo", kw))
        return ["ffmpeg", "undo"]

    async def run_forge_command(**kw):
        # Runs the staging hook the way run_staged_subprocess does: before
        # the swap, and a non-None answer aborts the run.
        calls["ran"].append(kw)
        if kw.get("before_staging"):
            error = await kw["before_staging"](kw["temp_path"])
            if error:
                return _Result(False, None, None, error)
        return _Result(True, kw["output_path"], 4242, None)

    def update_forge_progress(job_id, percent, action):
        calls["progress"].append((job_id, percent, action))

    def finish_forge_job(job_id, success, output_size, error, *, fresh_tracks=None):
        calls["finish"].append(
            {"job_id": job_id, "success": success,
             "output_size": output_size, "error": error,
             "fresh_tracks": fresh_tracks}
        )

    def probe_tracks_after_forge(path):
        # A stand-in track list, so a test can see it reach finish_forge_job.
        calls["probed"].append(path)
        return [{"stream_index": 0, "probed": path}]

    def load_forge_final_state(job_id):
        return {"status": "success", "filename": "ep.mkv", "error": None}

    for name, fn in [
        ("claim_next_forge_job", claim_next_forge_job),
        ("load_forge_job_data", load_forge_job_data),
        ("build_add_ac3_command", build_add_ac3_command),
        ("build_undo_command", build_undo_command),
        ("run_forge_command", run_forge_command),
        ("update_forge_progress", update_forge_progress),
        ("finish_forge_job", finish_forge_job),
        ("load_forge_final_state", load_forge_final_state),
        ("probe_tracks_after_forge", probe_tracks_after_forge),
    ]:
        monkeypatch.setattr(forge_mod, name, fn)

    # Keep staging inside tmp_path — the real _pick_temp_dir consults free
    # space on TEMP_DIR and can fall back to the media directory, which does
    # not exist here.
    monkeypatch.setattr(worker, "_pick_temp_dir", lambda _p: str(tmp_path))

    # Plex notification is fire-and-forget; record instead of firing.
    monkeypatch.setattr(
        worker, "_load_forge_plex_notify_data",
        lambda jid: calls["plex"].append(jid) or {"job_id": jid},
    )

    async def _noop_plex(data, loop):
        pass

    monkeypatch.setattr(worker, "_trigger_plex_notify", _noop_plex)

    # Revert capture: write a stand-in sidecar so a test can see whether it
    # was kept or discarded, and record what was recorded.
    import app.core.revert_capture as capture_mod
    from app.core.revert_capture import CapturedRevertPoint

    monkeypatch.setattr(forge_mod, "_capture_answer", None, raising=False)

    async def capture(**kw):
        calls["captures"].append(kw)
        sidecar = tmp_path / f"captured_{len(calls['captures'])}.remuxarr_revert"
        sidecar.write_bytes(b"stored tracks")
        calls["sidecars"].append(sidecar)
        if forge_mod._capture_answer is not None:
            return None, forge_mod._capture_answer
        return CapturedRevertPoint(
            sidecar_path=str(sidecar), sidecar_size=13, manifest_json="{}",
            original_path=kw["input_path"], original_container="mkv",
        ), None

    monkeypatch.setattr(capture_mod, "capture", capture)

    # The outputs here are not media files, so the tag check, which probes
    # both files, would refuse every run; it has its own tests
    # (test_kept_file_tags.py).
    async def keeps_its_tags(input_path, produced_path, **_kwargs):
        return None
    monkeypatch.setattr(worker, "_lost_tags_error", keeps_its_tags)
    monkeypatch.setattr(
        worker, "_record_revert_point",
        lambda *args: calls["recorded"].append(args),
    )

    monkeypatch.setattr(forge_mod, "_calls", calls, raising=False)
    return forge_mod


def _run(ws):
    import app.core.worker as worker

    return asyncio.run(worker._process_next_forge(ws))


# ── Claiming ─────────────────────────────────────────────────────────────────

def test_no_pending_job_is_a_no_op(forge, monkeypatch):
    """
    Returns False so _loop knows nothing ran and can go back to sleep.
    Returning True on an empty queue would spin the loop.
    """
    monkeypatch.setattr(forge, "claim_next_forge_job", lambda: None)
    ws = _WS()

    assert _run(ws) is False
    assert ws.events == [], "broadcast for a job that was never claimed"


def test_a_claimed_job_announces_itself_before_doing_any_work(forge):
    """
    forge_job_started must precede the run, or the UI shows nothing while a
    long in-place rewrite is already underway.
    """
    ws = _WS()
    assert _run(ws) is True

    assert ws.names()[0] == "forge_job_started"
    assert ws.events[0]["job_id"] == 7


# ── Settling at load time ────────────────────────────────────────────────────

def test_a_job_that_settles_at_load_time_still_broadcasts_its_result(forge, monkeypatch):
    """
    load_forge_job_data can reach a terminal state by itself — file missing,
    probe failure, AC3 already absent (→ undone), or a layout mismatch
    (→ failed). This used to return silently, leaving the row settled in the
    database but the UI showing it running until some later poll happened by.
    """
    monkeypatch.setattr(forge, "load_forge_job_data", lambda jid: None)
    monkeypatch.setattr(
        forge, "load_forge_final_state",
        lambda jid: {"status": "undone", "filename": "ep.mkv", "error": None},
    )
    ws = _WS()

    assert _run(ws) is True, "a claimed-and-settled job still counts as ran"

    done = ws.first("forge_job_completed")
    assert done["status"] == "undone"
    assert done["filename"] == "ep.mkv"


def test_a_job_that_settles_at_load_time_never_runs_ffmpeg(forge, monkeypatch):
    """The whole point of the early exit: no command is built or executed."""
    monkeypatch.setattr(forge, "load_forge_job_data", lambda jid: None)
    _run(_WS())

    assert forge._calls["built"] == []
    assert forge._calls["ran"] == []


def test_settling_at_load_time_does_not_double_finish_the_job(forge, monkeypatch):
    """
    load_forge_job_data already wrote the terminal state. Calling
    finish_forge_job again would overwrite it — an "undone" job would be
    rewritten as a plain failure.
    """
    monkeypatch.setattr(forge, "load_forge_job_data", lambda jid: None)
    _run(_WS())

    assert forge._calls["finish"] == []


# ── In-place staging ─────────────────────────────────────────────────────────

def test_the_temp_file_is_named_from_the_job_id_not_the_source(forge, tmp_path):
    """
    Appending a suffix to an already-long Sonarr-style filename can exceed the
    255-byte NAME_MAX component limit — confirmed in production on the main
    pipeline with a 247-byte name. A job id is always short and unique.
    """
    _run(_WS())

    temp = forge._calls["ran"][0]["temp_path"]
    assert temp == str(tmp_path / "forge_7.forge_tmp")
    assert "ep" not in temp.rsplit("/", 1)[-1], (
        "temp name derived from the source filename — NAME_MAX risk"
    )


def test_the_file_is_rewritten_in_place(forge):
    """
    output_path is the input path. This is what makes every failure branch
    below load-bearing: there is no separate output to discard.
    """
    _run(_WS())
    ran = forge._calls["ran"][0]
    assert ran["output_path"] == ran["input_path"] == "/media/Show/ep.mkv"


def test_the_timeout_matches_the_main_pipeline_formula(forge):
    """Minutes → seconds, the same conversion _run_job uses."""
    _run(_WS())
    assert forge._calls["ran"][0]["timeout_seconds"] == 7200.0


def test_no_configured_timeout_means_no_timeout(forge, monkeypatch):
    """
    A falsy timeout must become None, not 0.0 — passing 0.0 to the runner
    would time every job out instantly.
    """
    monkeypatch.setattr(
        forge, "load_forge_job_data",
        lambda jid: _job_data(job_timeout_minutes=0),
    )
    _run(_WS())
    assert forge._calls["ran"][0]["timeout_seconds"] is None


# ── Add vs undo ──────────────────────────────────────────────────────────────

def test_an_add_job_builds_the_add_command(forge):
    _run(_WS())

    kind, kw = forge._calls["built"][0]
    assert kind == "add"
    assert kw["aac_stream_index"] == 1
    assert kw["audio_track_count"] == 2


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("is_undo", [False, True])
def test_the_faststart_setting_reaches_the_command_builder(
        forge, monkeypatch, enabled, is_undo):
    """
    The wiring, which the builders' own unit tests cannot see. forge.py reads
    add_faststart_to_mp4 in load_forge_job_data and _process_next_forge hands
    it to whichever builder runs; drop it at either end and the builders fall
    back to their default of True, so a library with the setting off would
    still get +faststart on every forged MP4 — silently, since nothing else
    in the pipeline inspects the flag.
    """
    monkeypatch.setattr(
        forge, "load_forge_job_data",
        lambda jid: _job_data(is_undo=is_undo, add_faststart=enabled),
    )

    _run(_WS())

    _kind, kw = forge._calls["built"][0]
    assert kw["add_faststart"] is enabled


def test_an_undo_job_uses_the_freshly_resolved_track_index(forge, monkeypatch):
    """
    The undo index comes from a fresh probe at load time, NOT the stored
    add-time audio_track_count. After any pipeline that drops a track, the
    stored index points past the end, and FFmpeg silently ignores an
    unmatched negative map — the old undo rewrote the file unchanged and
    recorded a false "undone" with the AC3 still embedded.
    """
    monkeypatch.setattr(
        forge, "load_forge_job_data",
        lambda jid: _job_data(is_undo=True, undo_audio_output_index=3,
                              audio_track_count=99),
    )
    _run(_WS())

    kind, kw = forge._calls["built"][0]
    assert kind == "undo"
    assert kw["ac3_audio_output_index"] == 3
    assert "audio_track_count" not in kw, (
        "undo built from the stale stored count instead of the fresh probe"
    )


# ── Failure handling ─────────────────────────────────────────────────────────

def test_an_unknown_container_fails_the_job_instead_of_escaping(forge, monkeypatch):
    """
    The builders raise ValueError on containers their format map doesn't know,
    rather than silently defaulting to matroska and corrupting the file. That
    raise happens INSIDE the try, so it marks the job failed. If it escaped,
    the row would stay at "processing" — the wedged state that has no exit
    until the next restart.
    """
    def _boom(**kw):
        raise ValueError("unsupported container: avi")

    monkeypatch.setattr(forge, "build_add_ac3_command", _boom)
    ws = _WS()

    assert _run(ws) is True

    assert len(forge._calls["finish"]) == 1
    fin = forge._calls["finish"][0]
    assert fin["success"] is False
    assert "unsupported container" in fin["error"]


def test_a_crash_mid_run_still_finishes_the_job(forge, monkeypatch):
    """
    An exception out of run_forge_command must reach finish_forge_job. Forge
    is in-place, so a job abandoned at "processing" also leaves a possibly
    half-written file with nothing recording that fact.
    """
    async def _boom(**kw):
        raise RuntimeError("ffmpeg vanished")

    monkeypatch.setattr(forge, "run_forge_command", _boom)
    _run(_WS())

    fin = forge._calls["finish"][0]
    assert fin["success"] is False
    assert "ffmpeg vanished" in fin["error"]
    assert fin["output_size"] is None


def test_a_failed_run_is_recorded_with_its_error(forge, monkeypatch):
    """A clean (non-raising) failure still has to be recorded as a failure."""
    async def _fail(**kw):
        return _Result(False, None, None, "exit 1: invalid data")

    monkeypatch.setattr(forge, "run_forge_command", _fail)
    _run(_WS())

    fin = forge._calls["finish"][0]
    assert fin["success"] is False
    assert fin["error"] == "exit 1: invalid data"


def test_the_run_is_told_its_own_job_number(forge, caplog):
    """
    run_forge_command names the job in the lines that log how a run ended,
    which is how the log viewer finds them from the job. A wrong number would
    list FFmpeg's error under someone else's job.

    The line before it says "forge job" for the same reason: "picked up job 7"
    was listed under the queue's job 7, and not under this one. Its mutant is
    recorded in test_timeout_logging.
    """
    with caplog.at_level(logging.INFO, logger="app.core.worker"):
        _run(_WS())

    assert [run["job_id"] for run in forge._calls["ran"]] == [7]
    assert "Forge worker picked up forge job 7" in caplog.messages


def test_a_successful_run_records_the_output_size(forge):
    _run(_WS())

    fin = forge._calls["finish"][0]
    assert fin["success"] is True
    assert fin["output_size"] == 4242
    assert fin["error"] is None


# ── Completion and notification ──────────────────────────────────────────────

def test_progress_reaches_both_the_database_and_the_socket(forge, monkeypatch):
    """
    The UI reads the socket, but a reconnecting client reads the row — so a
    progress update that only broadcasts leaves a refreshed page stuck at
    whatever it last saw.
    """
    from app.core.forge import ForgeProgress

    async def _run_with_progress(**kw):
        await kw["progress_callback"](
            ForgeProgress(percent=41.5, action="Adding AC3 5.1 track")
        )
        return _Result(True, kw["output_path"], 10, None)

    monkeypatch.setattr(forge, "run_forge_command", _run_with_progress)
    ws = _WS()
    _run(ws)

    assert forge._calls["progress"] == [(7, 41.5, "Adding AC3 5.1 track")]
    prog = ws.first("forge_job_progress")
    assert prog["progress"] == 41.5
    assert prog["current_action"] == "Adding AC3 5.1 track"


def test_a_finished_job_broadcasts_its_final_state(forge):
    ws = _WS()
    _run(ws)

    assert ws.names()[-1] in ("forge_job_completed",)
    done = ws.first("forge_job_completed")
    assert done["job_id"] == 7
    assert done["status"] == "success"


@pytest.mark.parametrize("status", ["success", "undone"])
def test_plex_is_told_the_file_changed(forge, monkeypatch, status):
    """
    Both terminal states rewrite the file in place, so Plex's indexed stream
    metadata is stale either way and clients won't see the new track until
    Plex re-reads it.
    """
    monkeypatch.setattr(
        forge, "load_forge_final_state",
        lambda jid: {"status": status, "filename": "ep.mkv", "error": None},
    )
    _run(_WS())

    assert forge._calls["plex"] == [7]


def test_a_failed_job_does_not_touch_plex(forge, monkeypatch):
    """Nothing changed on disk, so there is nothing for Plex to re-read."""
    monkeypatch.setattr(
        forge, "load_forge_final_state",
        lambda jid: {"status": "failed", "filename": "ep.mkv", "error": "boom"},
    )
    _run(_WS())

    assert forge._calls["plex"] == []


# ── Revert points ────────────────────────────────────────────────────────────
#
# A forge run rewrites the file in place, so it goes through the same revert
# capture a queue job does: captured before the swap, recorded after it, and
# discarded if the write never happened. The real-FFmpeg consequences are
# tested in test_revert_multiple_jobs; these pin the orchestration.

def test_a_successful_run_records_its_revert_point(forge):
    """
    Recorded against the file, fingerprinted from the file as the forge
    left it — the media path, since the forge writes in place — and
    captured as a forge run, so its sidecar cannot take a queue job's name.
    """
    _run(_WS())

    calls = forge._calls
    assert len(calls["captures"]) == 1
    assert calls["captures"][0]["forge"] is True
    assert calls["captures"][0]["file_id"] == 3
    assert calls["captures"][0]["job_id"] == 7

    assert len(calls["recorded"]) == 1
    file_id, captured, path = calls["recorded"][0]
    assert (file_id, path) == (3, "/media/Show/ep.mkv")
    assert captured.sidecar_path == str(calls["sidecars"][0])
    assert calls["sidecars"][0].exists()


def test_a_failed_run_discards_its_captured_sidecar(forge, monkeypatch):
    """
    The hook runs before staging, and staging can still fail. A sidecar for
    a write that never happened describes nothing, and nothing would ever
    collect it.
    """
    async def fails_after_the_hook(**kw):
        forge._calls["ran"].append(kw)
        await kw["before_staging"](kw["temp_path"])
        return _Result(False, None, None, "No space left on device")

    monkeypatch.setattr(forge, "run_forge_command", fails_after_the_hook)

    _run(_WS())

    assert forge._calls["recorded"] == []
    assert not forge._calls["sidecars"][0].exists(), "sidecar leaked"


def test_a_run_that_raises_after_capture_discards_its_sidecar(forge, monkeypatch):
    async def raises_after_the_hook(**kw):
        await kw["before_staging"](kw["temp_path"])
        raise RuntimeError("staging blew up")

    monkeypatch.setattr(forge, "run_forge_command", raises_after_the_hook)

    _run(_WS())

    assert forge._calls["recorded"] == []
    assert not forge._calls["sidecars"][0].exists(), "sidecar leaked"
    assert forge._calls["finish"][0]["success"] is False


def test_a_capture_refusal_stops_the_run(forge):
    """
    With revert_require_point on, capture answers with a reason when it
    cannot store what the run would destroy. That answer has to reach the
    runner, which aborts before the swap — a forge run is held to the same
    rule a queue job is.
    """
    forge._capture_answer = "the recycle volume is not mounted"

    _run(_WS())

    finish = forge._calls["finish"][0]
    assert finish["success"] is False
    assert finish["error"] == "the recycle volume is not mounted"
    assert forge._calls["recorded"] == []

