"""
backup.py — export and restore of the whole database.

The most destructive endpoint in the app. /api/backup/import replaces every
scanned file, track, queue item and history row in the instance. It used to
swap the file while the live process held pooled connections to it, and
until the restart writes landed in the old file or the new one depending on
which connection they got (reproduced: two of four writes after an import
reached the file the app restarted on). The import now stages the backup
beside the database, and session.apply_pending_import puts it in place at the
next start, before anything connects.

That makes the ORDER of operations the thing under test, more than any
individual step. Every validation failure has to happen BEFORE the live
database is touched at all, and the pre-import backup has to exist before the
swap — otherwise a malformed upload costs the user their library.

Each test builds a real SQLite file and a real zip rather than mocking the
file operations, because the failure this code was written against is a real
filesystem one: a leftover -wal sidecar replaying the OLD database back over
the restore on next startup. Mocks would not have caught it.

Verified by mutation: 30 mutations of backup.py, each killed by at least one
test here. The one worth naming is dropping the -wal/-shm cleanup, which
leaves a restore that reports success, writes the right bytes to the right
path, and is then silently undone the next time the container starts.

One property needed testing differently. Replacing the staging-file-plus-
rename with a direct overwrite of the live database leaves byte-identical
results, so no end-state assertion can distinguish it — the difference only
shows if the process dies partway through. That one is pinned by observing
that the live path is never a copy destination, rather than by checking what
ends up there.

Staging the import came later. Five mutants were run against the suite as it
stood, less the two tests that pinned the immediate swap (now the
next-start and swap-time journal tests). Four survived it and are killed
here or in test_schema_migration: swapping at the import again, the start
never applying what is waiting, the swap leaving the old -wal and -shm, and
the swap running after the migrations. The fifth, the backup copied straight
to its waiting name, was already killed by the never-written-incrementally
test. Moving the old journal after the rename rather than before is not
tested: it differs only if the process dies between the two, and the
comment at apply_pending_import says why the order matters.

Keeping the database the import replaces came after that. The swap deleted
it, and with it whatever changed between the import and the restart, which
the pre-import backup is too early to hold. Five mutants were run against
the suite as it stood. Leaving the journal under the live name was already
killed by the two journal tests and is not claimed. The other four survived
it and are killed here: deleting the database instead of keeping it, keeping
it but deleting its journal, keeping the journal under a name SQLite does not
pair with it, and one name for every kept copy, so that a second restart
overwrote the first one's.

A manifest of the wrong kind (a list, a string, null, or bytes that are not
text) answered 500 rather than 400; four rows in bad_uploads. Mutation, 3
applied: the object check removed and the decode error left uncaught each
survived the whole 2774-test suite first and are killed here. Opening the
manifest without encoding="utf-8" survived even under an ASCII locale and
was dropped from the change: the export writes it in ASCII.

backup.py kept its own copy of SECRET_KEYS until it imported the set from
settings.py, where /api/settings/export reads it. Before that, settings.py's
set losing a key survived the whole suite: nothing pinned the export's copy.
It is killed now by test_secrets_are_deleted_not_blanked and
test_redaction_covers_exactly_the_four_credential_keys, which pin the one
set both use.

The import moved off the event loop into a thread, with a lock that keeps
two imports in turn, as the loop used to. Mutation, 3 applied, 3 killed:
each survived the whole 3412-test suite first. Back to async def (the
upload still read from file.file) is killed by
test_the_import_does_its_file_work_off_the_event_loop; a fresh lock per
import in place of the shared one, and the lock released before the copy
to the staging name, are killed by
test_two_imports_at_once_are_staged_one_after_the_other.

A backup made without secrets had the four rows deleted, and nothing here
looked at what was left of them in the file: their bytes, and those of keys
changed before, wherever SQLite is built to leave what it deletes. The copy
is now written anew. Mutation, 4 applied, 4 killed, on a SQLite that wipes
and on one that does not; each survived the suite as it stood on both. The
copy not written anew, written anew before the delete, PRAGMA secure_delete
in its place, and the new file left beside the copy instead of replacing it
are all killed by
test_a_backup_without_secrets_does_not_have_them_in_its_bytes.
"""
import asyncio
import io
import json
import os
import sqlite3
import threading
import zipfile

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient


# ── Harness ──────────────────────────────────────────────────────────────────

def _make_db(path, settings=None, marker="live"):
    """A minimal but real SQLite database with an app_settings table."""
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("CREATE TABLE marker (name TEXT)")
        conn.execute("INSERT INTO marker VALUES (?)", (marker,))
        for k, v in (settings or {}).items():
            conn.execute("INSERT INTO app_settings VALUES (?, ?)", (k, v))
        conn.commit()
    finally:
        conn.close()
    return path


def _read_marker(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT name FROM marker").fetchone()[0]
    finally:
        conn.close()


def _settings_of(path):
    conn = sqlite3.connect(path)
    try:
        return dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
    finally:
        conn.close()


def _zip(members):
    """Build an in-memory zip from {name: bytes}."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _good_manifest():
    return json.dumps({"remuxarr_export": "full_backup",
                       "exported_at": "2026-01-01T00:00:00Z",
                       "includes_secrets": True}).encode()


@pytest.fixture
def live(tmp_path, monkeypatch):
    """
    A live database at a temp path, with the worker's pause recorded rather
    than performed. Returns an object exposing the path and the pause log.
    """
    import app.api.routes.backup as backup

    live_path = str(tmp_path / "remuxarr.db")
    _make_db(live_path, {"sonarr_api_key": "SECRET", "scan_paths": "/media"},
             marker="live")

    monkeypatch.setattr(backup.app_settings, "DATABASE_PATH", live_path)

    paused = []
    monkeypatch.setattr(backup, "pause_worker", lambda: paused.append(True))

    class _Live:
        path = live_path
        pauses = paused
        module = backup

    return _Live()


@pytest.fixture
def client(live):
    app = FastAPI()
    app.include_router(live.module.router)
    return TestClient(app)


def _upload(client, content, filename="backup.zip"):
    return client.post("/api/backup/import",
                       files={"file": (filename, content, "application/zip")})


# ── _looks_like_sqlite ───────────────────────────────────────────────────────

def test_a_real_database_is_recognised(live, tmp_path):
    assert live.module._looks_like_sqlite(live.path) is True


@pytest.mark.parametrize("content", [
    b"",
    b"not a database at all",
    b"SQLite format 2\x00" + b"padding here",
    b"PK\x03\x04" + b"\x00" * 20,          # a zip, not a database
])
def test_anything_else_is_rejected(live, tmp_path, content):
    p = tmp_path / "thing.bin"
    p.write_bytes(content)
    assert live.module._looks_like_sqlite(str(p)) is False


def test_an_unreadable_path_is_rejected_rather_than_raising(live, tmp_path):
    """Fails closed — a check that raises would abort the import mid-flight."""
    assert live.module._looks_like_sqlite(str(tmp_path / "nope.db")) is False


# ── _redact_secrets ──────────────────────────────────────────────────────────

def test_secrets_are_deleted_not_blanked(live, tmp_path):
    """
    Deleting the rows, not emptying them. Settings import uses merge
    semantics, so a blank value would be applied as an explicit empty string
    and wipe the target system's real credential; an absent key is skipped.
    """
    p = str(tmp_path / "copy.db")
    _make_db(p, {"sonarr_api_key": "A", "radarr_api_key": "B",
                 "plex_token": "C", "email_password": "D",
                 "scan_paths": "/media"})

    live.module._redact_secrets(p)

    remaining = _settings_of(p)
    assert remaining == {"scan_paths": "/media"}, (
        "a secret survived redaction, or a non-secret was destroyed"
    )


def test_redaction_covers_exactly_the_four_credential_keys(live):
    assert live.module.SECRET_KEYS == {
        "sonarr_api_key", "radarr_api_key", "plex_token", "email_password"
    }


# ── Export ───────────────────────────────────────────────────────────────────

def test_an_export_contains_a_database_and_a_manifest(client):
    r = client.get("/api/backup/export")
    assert r.status_code == 200

    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert set(zf.namelist()) == {"database.db", "manifest.json"}
        assert zf.read("database.db").startswith(b"SQLite format 3\x00")


def test_an_export_round_trips_the_real_data(client, tmp_path):
    """
    The copy is taken through SQLite's online backup API rather than a file
    copy, because WAL mode means the .db file alone may not reflect
    everything committed.
    """
    r = client.get("/api/backup/export")
    out = tmp_path / "out.db"
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        out.write_bytes(zf.read("database.db"))

    assert _read_marker(str(out)) == "live"
    assert _settings_of(str(out))["scan_paths"] == "/media"


def test_exporting_with_secrets_keeps_them(client, tmp_path):
    r = client.get("/api/backup/export?include_secrets=true")
    out = tmp_path / "out.db"
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        out.write_bytes(zf.read("database.db"))

    assert _settings_of(str(out))["sonarr_api_key"] == "SECRET"


def test_exporting_without_secrets_redacts_them(client, tmp_path):
    r = client.get("/api/backup/export?include_secrets=false")
    out = tmp_path / "out.db"
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        out.write_bytes(zf.read("database.db"))

    assert "sonarr_api_key" not in _settings_of(str(out))
    assert manifest["includes_secrets"] is False


@pytest.fixture
def unwiped(monkeypatch):
    """
    SQLite as it is by default, leaving what it deletes in the file. Debian's
    and Ubuntu's builds wipe it, and with one of those neither the older keys
    nor the deleted rows are there to be found, with the fix or without.
    """
    connect = sqlite3.connect

    def _connect(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.execute("PRAGMA secure_delete = OFF")
        return conn

    monkeypatch.setattr(sqlite3, "connect", _connect)


def test_a_backup_without_secrets_does_not_have_them_in_its_bytes(
        unwiped, live, client):
    """
    The rows were gone from the backup, and the keys could still be read in
    the file: the current ones where the rows had been, and older ones where
    an earlier save had written a row anew. No query shows either, so this
    searches the bytes, and first those of a backup made with the secrets,
    which shows that the search finds them.
    """
    older = {key: f"{key} as first saved" for key in sorted(live.module.SECRET_KEYS)}
    current = {key: f"{key} as it is now, after a change" for key in older}
    conn = sqlite3.connect(live.path)
    conn.execute("PRAGMA journal_mode = WAL")           # as the app has it

    def _save(key, value):
        conn.execute("INSERT INTO app_settings VALUES (?, ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))

    for key, value in older.items():
        _save(key, value)
        # Other settings lie between them, as in the app. Side by side, the
        # rows left behind join up, and the next row is written over them.
        _save(f"beside_{key}", "another setting")
    for key, value in current.items():
        _save(key, value)
    conn.commit()
    conn.close()

    def _found(include_secrets):
        r = client.get(f"/api/backup/export?include_secrets={include_secrets}")
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            backup = b"".join(zf.read(name) for name in zf.namelist())
        assert b"/media" in backup, "the other settings are not in the backup"
        return {v for v in (*older.values(), *current.values()) if v.encode() in backup}

    assert _found("true") == {*older.values(), *current.values()}
    assert _found("false") == set()


def test_redaction_never_touches_the_live_database(client, live):
    """
    _redact_secrets operates on the standalone copy. Pointing it at the live
    file would delete the user's real credentials as a side effect of a
    download.
    """
    client.get("/api/backup/export?include_secrets=false")

    assert _settings_of(live.path)["sonarr_api_key"] == "SECRET"


def test_the_manifest_marks_this_as_a_full_backup(client):
    """The marker the import path checks — the two must agree."""
    r = client.get("/api/backup/export")
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        manifest = json.loads(zf.read("manifest.json"))

    assert manifest["remuxarr_export"] == "full_backup"


def test_an_export_can_be_imported_back(client, live):
    """The two halves have to agree on the format, not just individually."""
    exported = client.get("/api/backup/export").content

    r = _upload(client, exported)

    assert r.status_code == 200, r.text
    assert r.json()["success"] is True


def test_the_download_is_named_as_a_zip_attachment(client):
    r = client.get("/api/backup/export")
    disposition = r.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert "remuxarr-backup-" in disposition
    assert disposition.rstrip('"').endswith(".zip")


# ── Import: validation happens before anything destructive ───────────────────

@pytest.fixture
def bad_uploads():
    """Each is a payload that must be rejected before the live db is touched."""
    return {
        "not a zip": b"just some bytes, definitely not a zip",
        "missing database": _zip({"manifest.json": _good_manifest()}),
        "missing manifest": _zip({"database.db": b"SQLite format 3\x00rest"}),
        "manifest not json": _zip({"manifest.json": b"{{{ not json",
                                   "database.db": b"SQLite format 3\x00rest"}),
        "wrong marker": _zip({
            "manifest.json": json.dumps({"remuxarr_export": "settings_only"}).encode(),
            "database.db": b"SQLite format 3\x00rest"}),
        "database not sqlite": _zip({"manifest.json": _good_manifest(),
                                     "database.db": b"this is not a database"}),
        # These four answered 500: manifest.get() raised on JSON that is not
        # an object, and bytes that are not UTF-8 raised before the JSON
        # decode error was caught.
        "manifest a list": _zip({"manifest.json": b"[]",
                                 "database.db": b"SQLite format 3\x00rest"}),
        "manifest a string": _zip({"manifest.json": b'"full_backup"',
                                   "database.db": b"SQLite format 3\x00rest"}),
        "manifest null": _zip({"manifest.json": b"null",
                               "database.db": b"SQLite format 3\x00rest"}),
        "manifest not utf-8": _zip({"manifest.json": b"\xff\xfe{",
                                    "database.db": b"SQLite format 3\x00rest"}),
    }


def test_every_malformed_upload_is_rejected(client, bad_uploads):
    for label, payload in bad_uploads.items():
        r = _upload(client, payload)
        assert r.status_code == 400, f"{label} was accepted: {r.status_code}"


@pytest.mark.parametrize("label, says", [
    ("manifest a list", "missing or incorrect 'remuxarr_export' marker"),
    ("manifest a string", "missing or incorrect 'remuxarr_export' marker"),
    ("manifest null", "missing or incorrect 'remuxarr_export' marker"),
    ("manifest not utf-8", "isn't valid JSON"),
])
def test_a_manifest_of_the_wrong_kind_is_named_as_such(client, bad_uploads, label, says):
    r = _upload(client, bad_uploads[label])

    assert r.status_code == 400
    assert says in r.json()["detail"]


def test_a_rejected_upload_never_touches_the_live_database(client, live, bad_uploads):
    """
    The whole point of validating first. A user who uploads the wrong file
    must still have their library afterwards.
    """
    for label, payload in bad_uploads.items():
        _upload(client, payload)
        assert _read_marker(live.path) == "live", f"{label} replaced the database"
        assert _settings_of(live.path)["sonarr_api_key"] == "SECRET"


def test_a_rejected_upload_never_pauses_the_worker(client, live, bad_uploads):
    """
    pause_worker is the first genuinely live-system side effect. Pausing on a
    validation failure would stop processing for a request that changed
    nothing, with no matching resume.
    """
    for payload in bad_uploads.values():
        _upload(client, payload)

    assert live.pauses == []


def test_a_rejected_upload_leaves_no_pre_import_backup_behind(client, live, bad_uploads):
    """Junk files in /config after a failed upload would be their own problem."""
    for payload in bad_uploads.values():
        _upload(client, payload)

    leftovers = [n for n in os.listdir(os.path.dirname(live.path))
                 if "before-import" in n]
    assert leftovers == []


# ── Import: the destructive path ─────────────────────────────────────────────

@pytest.fixture
def good_upload(tmp_path):
    """A valid backup zip whose database is distinguishable from the live one."""
    src = str(tmp_path / "restore-source.db")
    _make_db(src, {"scan_paths": "/restored"}, marker="restored")
    with open(src, "rb") as f:
        db_bytes = f.read()
    return _zip({"manifest.json": _good_manifest(), "database.db": db_bytes})


def _start(live, monkeypatch):
    """The startup step that puts a staged import in place."""
    import app.database.session as session_mod

    monkeypatch.setattr(session_mod.settings, "DATABASE_PATH", live.path)
    return session_mod.apply_pending_import()


def test_a_valid_import_replaces_the_database_at_the_next_start(
        client, live, good_upload, monkeypatch):
    r = _upload(client, good_upload)

    assert r.status_code == 200, r.text
    assert _read_marker(live.path) == "live", "the database was replaced while in use"
    assert _start(live, monkeypatch) is True
    assert _read_marker(live.path) == "restored"
    assert _settings_of(live.path)["scan_paths"] == "/restored"
    assert not os.path.exists(live.path + ".pending-import")


def test_the_file_in_use_is_left_alone_until_the_restart(client, live, good_upload):
    """
    The same file, not one put in its place: every pooled connection goes on
    using one database until the restart, so no write is split from the
    others. Replaced under them, writes went to whichever file a connection
    had open, and those in the old one were lost at the restart.
    """
    before = os.stat(live.path).st_ino
    held = sqlite3.connect(live.path)

    _upload(client, good_upload)
    held.execute("INSERT INTO app_settings VALUES ('written_after_import', 'x')")
    held.commit()
    held.close()

    assert os.stat(live.path).st_ino == before
    assert _settings_of(live.path)["written_after_import"] == "x"


def test_a_start_with_nothing_waiting_changes_nothing(live, monkeypatch):
    assert _start(live, monkeypatch) is False
    assert _read_marker(live.path) == "live"


def test_a_second_import_before_the_restart_replaces_the_first(
        client, live, good_upload, tmp_path, monkeypatch):
    later = _make_db(str(tmp_path / "later.db"), {"scan_paths": "/later"}, marker="later")
    with open(later, "rb") as f:
        second = _zip({"manifest.json": _good_manifest(), "database.db": f.read()})

    _upload(client, good_upload)
    _upload(client, second)
    _start(live, monkeypatch)

    assert _read_marker(live.path) == "later"


def test_the_worker_is_paused_before_the_swap(client, live, good_upload):
    """
    Nothing may be mid-write against a database about to be replaced out from
    under it.
    """
    _upload(client, good_upload)
    assert live.pauses == [True]


def test_the_previous_database_is_backed_up_first(client, live, good_upload):
    """
    The findable way back. Its path is returned so the user is told where it
    is rather than having to guess.
    """
    r = _upload(client, good_upload)

    prior = r.json()["previous_database_backup"]
    assert "before-import" in os.path.basename(prior)
    assert os.path.exists(prior)
    assert _read_marker(prior) == "live", (
        "the pre-import backup holds the restored data, not the replaced data"
    )


def test_a_failed_pre_import_backup_aborts_without_touching_anything(
        client, live, good_upload, monkeypatch):
    """
    If the way back can't be created, the import must not proceed. Replacing
    the database with no recoverable copy is the one outcome with no remedy.
    """
    def _boom(src, dest):
        raise OSError("no space left on device")

    monkeypatch.setattr(live.module, "_wal_safe_backup", _boom)

    r = _upload(client, good_upload)

    assert r.status_code == 500
    assert _read_marker(live.path) == "live", (
        "database replaced despite having no pre-import backup"
    )
    assert not os.path.exists(live.path + ".pending-import"), (
        "an import was staged despite having no pre-import backup"
    )


def test_stale_wal_and_shm_sidecars_are_removed_at_the_swap(
        client, live, good_upload, monkeypatch):
    """
    The failure this code exists for. The old database's -wal holds its
    recent writes. Left beside the restored file, SQLite replays it over
    the restore and silently reinstates the old state — a restore that
    reports success and then quietly undoes itself. The import leaves them
    alone, as they belong to the database still in use; the swap at the next
    start moves them, with that database, to the name it is kept under.
    """
    for suffix in ("-wal", "-shm"):
        with open(live.path + suffix, "wb") as f:
            f.write(b"stale journal contents")

    _upload(client, good_upload)
    for suffix in ("-wal", "-shm"):
        assert os.path.exists(live.path + suffix), (
            f"the {suffix} of the database in use was removed by the import")

    _start(live, monkeypatch)
    for suffix in ("-wal", "-shm"):
        assert not os.path.exists(live.path + suffix), (
            f"stale {suffix} left beside the restore — it will replay on restart"
        )


def test_a_real_journal_of_the_old_database_does_not_replay_over_the_restore(
        client, live, good_upload, tmp_path, monkeypatch):
    """The same, with a -wal SQLite really wrote rather than stand-in bytes."""
    import shutil

    _upload(client, good_upload)
    conn = sqlite3.connect(live.path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("UPDATE marker SET name = 'written-before-the-restart'")
    conn.commit()
    shutil.copy(live.path + "-wal", tmp_path / "saved-wal")
    conn.close()                      # checkpoints and removes its -wal
    shutil.copy(tmp_path / "saved-wal", live.path + "-wal")

    _start(live, monkeypatch)

    assert _read_marker(live.path) == "restored"


def _kept(live):
    """
    The databases the swap kept, oldest first. Told from their journals by
    SQLite's header rather than by name, so a journal kept under a name
    SQLite does not pair with a database is not counted as one.
    """
    import glob

    def is_database(path):
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"

    return sorted(p for p in glob.glob(glob.escape(live.path) + ".replaced-*")
                  if is_database(p))


def test_the_database_an_import_replaces_is_kept_beside_it(
        client, live, good_upload, monkeypatch):
    """
    A restart can come long after the import, and the pre-import backup is of
    the database as it was when the import was made. Whatever changed in
    between went with the replaced file when the swap deleted it.
    """
    _upload(client, good_upload)
    held = sqlite3.connect(live.path)
    held.execute("INSERT INTO app_settings VALUES ('written_after_import', 'x')")
    held.commit()
    held.close()

    _start(live, monkeypatch)

    assert _read_marker(live.path) == "restored"
    kept = _kept(live)
    assert len(kept) == 1, f"expected one kept database, found {kept}"
    assert _read_marker(kept[0]) == "live"
    assert _settings_of(kept[0]).get("written_after_import") == "x"


def test_a_change_still_in_the_journal_is_kept_with_it(
        client, live, good_upload, tmp_path, monkeypatch):
    """
    A database in WAL mode holds its latest writes in its -wal until a
    checkpoint, and one stopped without closing cleanly keeps them there.
    Kept under the same name as the file, the journal is still paired with
    it and the writes are in the kept copy. Deleted, or kept under a name
    SQLite does not look for, they are gone.
    """
    import shutil

    _upload(client, good_upload)
    conn = sqlite3.connect(live.path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("INSERT INTO app_settings VALUES ('only_in_the_journal', 'x')")
    conn.commit()
    shutil.copy(live.path, tmp_path / "file-without-it")
    shutil.copy(live.path + "-wal", tmp_path / "journal-with-it")
    conn.close()                      # checkpoints and removes its -wal
    shutil.copy(tmp_path / "file-without-it", live.path)
    shutil.copy(tmp_path / "journal-with-it", live.path + "-wal")
    assert "only_in_the_journal" not in _settings_of(str(tmp_path / "file-without-it"))

    _start(live, monkeypatch)

    assert _read_marker(live.path) == "restored"
    kept = _kept(live)
    assert len(kept) == 1, f"expected one kept database, found {kept}"
    assert _settings_of(kept[0]).get("only_in_the_journal") == "x"


def test_each_restart_keeps_the_database_it_replaced(
        client, live, good_upload, tmp_path, monkeypatch):
    """
    Each kept copy carries the time of the start that replaced it, so a
    second import and restart keep their own rather than overwriting the
    first one's.
    """
    import datetime

    import app.database.session as session_mod

    later = _make_db(str(tmp_path / "later.db"), {"scan_paths": "/later"}, marker="later")
    with open(later, "rb") as f:
        second = _zip({"manifest.json": _good_manifest(), "database.db": f.read()})

    for upload, hour in ((good_upload, 1), (second, 2)):
        _upload(client, upload)
        monkeypatch.setattr(session_mod, "utcnow",
                            lambda hour=hour: datetime.datetime(2026, 10, 22, hour))
        _start(live, monkeypatch)

    assert [_read_marker(p) for p in _kept(live)] == ["live", "restored"]
    assert _read_marker(live.path) == "later"


def test_a_missing_sidecar_is_not_an_error(client, live, good_upload):
    """WAL files are not always present; their absence is normal, not a fault."""
    for suffix in ("-wal", "-shm"):
        assert not os.path.exists(live.path + suffix)

    r = _upload(client, good_upload)
    assert r.status_code == 200


def test_the_live_database_is_never_written_to_incrementally(
        client, live, good_upload, monkeypatch):
    """
    Atomicity, which no end-state assertion can catch — copying the new file
    straight to its destination leaves exactly the same bytes behind, and
    differs only if the process dies partway. So this asserts the property
    directly: only the staging name is ever a copy destination. The waiting
    backup only comes into existence via the single os.replace() of a
    fully-written staging file, and the live database only via the rename
    at the next start. A truncate-and-overwrite would leave a window where
    the file is neither the old one nor the new one, and a crash inside that
    window costs the user both.
    """
    real_copy = live.module.shutil.copy2
    destinations = []

    def _record(src, dst, *a, **kw):
        destinations.append(str(dst))
        return real_copy(src, dst, *a, **kw)

    monkeypatch.setattr(live.module.shutil, "copy2", _record)

    r = _upload(client, good_upload)

    assert r.status_code == 200
    assert destinations == [live.path + ".importing"], (
        f"live database written non-atomically: copied to {destinations}"
    )


def test_no_staging_file_is_left_behind(client, live, good_upload):
    """
    The import writes to <live>.importing then renames it to the waiting
    name. A leftover staging file means the rename didn't happen and nothing
    is waiting for the restart.
    """
    _upload(client, good_upload)

    assert not os.path.exists(live.path + ".importing")
    assert _read_marker(live.path + ".pending-import") == "restored"


def test_the_response_demands_a_restart(client, live, good_upload):
    """
    The live process still holds connections to the old file — swapping it on
    disk does not retroactively fix those. The caller has to be told, or the
    UI shows stale data that looks like a failed restore.
    """
    r = _upload(client, good_upload)

    body = r.json()
    assert body["success"] is True
    assert body["restart_required"] is True


# ── Import: off the event loop, and in turn ──────────────────────────────────

def _on_an_event_loop():
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_the_import_does_its_file_work_off_the_event_loop(
        client, live, good_upload, monkeypatch):
    """
    The backup of the live database and the copy to the staging name, the
    two slowest steps after extraction, run where no event loop is running:
    in the thread FastAPI gives a plain def. As an async def they ran on the
    loop and stalled every request and the WebSocket for as long as they
    took (0.64 to 0.77 s for a 168 MB database, measured under uvicorn).
    """
    real_backup = live.module._wal_safe_backup
    real_copy = live.module.shutil.copy2
    seen = []

    def _backup(src, dst):
        seen.append(("backup", _on_an_event_loop()))
        real_backup(src, dst)

    def _copy(src, dst, *a, **kw):
        if str(dst).endswith(".importing"):
            seen.append(("copy", _on_an_event_loop()))
        return real_copy(src, dst, *a, **kw)

    monkeypatch.setattr(live.module, "_wal_safe_backup", _backup)
    monkeypatch.setattr(live.module.shutil, "copy2", _copy)

    r = _upload(client, good_upload)

    assert r.status_code == 200, r.text
    assert seen == [("backup", False), ("copy", False)], (
        f"file work ran on the event loop: {seen}"
    )


def test_two_imports_at_once_are_staged_one_after_the_other(
        client, live, tmp_path, monkeypatch):
    """
    In a thread, two imports can run at once, and both stage through the one
    staging name. Each copy waits after writing it until the other has
    written it too, or a second has passed: with the lock the second import
    cannot start its copy until the first has renamed its own, so the first
    waits the second out alone; without it both have written the one file
    when the first rename takes it, and the second rename finds nothing.
    Measured that way against the real app, before the lock: the second of
    two imports answered 500 every time.

    The two backups differ in content and size, so the file left waiting
    must be byte for byte one of them, not a mix.

    It says nothing about the old async handler. The test client runs each
    request on an event loop of its own, so that handler overlapped here
    too and fails this test, though on uvicorn's one loop two imports of it
    never overlapped. It pins the lock, not the move off the loop.
    """
    sources = {}
    for name, rows in (("first", 1), ("second", 400)):
        path = _make_db(str(tmp_path / f"{name}.db"),
                        {f"pad{i}": "x" * 200 for i in range(rows)}, marker=name)
        with open(path, "rb") as f:
            sources[name] = f.read()
    assert len(sources["first"]) != len(sources["second"])

    real_copy = live.module.shutil.copy2
    both_written = threading.Barrier(2)

    def _copy(src, dst, *a, **kw):
        result = real_copy(src, dst, *a, **kw)
        if str(dst).endswith(".importing"):
            try:
                both_written.wait(timeout=1)
            except threading.BrokenBarrierError:
                pass
        return result

    monkeypatch.setattr(live.module.shutil, "copy2", _copy)

    outcomes = {}

    def _send(name):
        upload = _zip({"manifest.json": _good_manifest(), "database.db": sources[name]})
        try:
            outcomes[name] = _upload(client, upload).status_code
        except Exception as exc:  # the test client re-raises the server's error
            outcomes[name] = repr(exc)

    threads = [threading.Thread(target=_send, args=(n,)) for n in sources]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert outcomes == {"first": 200, "second": 200}
    assert not os.path.exists(live.path + ".importing")
    with open(live.path + ".pending-import", "rb") as f:
        waiting = f.read()
    assert waiting in (sources["first"], sources["second"]), (
        "the file left waiting is neither backup whole"
    )
