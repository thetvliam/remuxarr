"""
Database Backup & Restore API
==============================
GET  /api/backup/export  — full database backup, as a downloadable zip
POST /api/backup/import  — replace the live database with an uploaded backup

Distinct from /api/settings/export|import, which only ever touches the
app_settings table. This is the whole database — every scanned file,
every track, the full queue and history, Forge job history, everything.

The one thing this deliberately does NOT try to do: rewrite MediaFile
paths to match a different system's mount layout. A restored backup
assumes the target system uses the same container-side paths
(/media/movies, /media/tv, etc.) as the system it was exported from —
if it doesn't, the affected rows simply won't correspond to real files
on disk, and the existing Orphaned Files tool (Settings > Maintenance)
is exactly the mechanism to clean those up afterward. Deliberately not
building path-rewriting logic here — too much complexity and fragility
for what a much simpler, already-existing tool already handles safely.
"""
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from app.core.timeutil import utcnow, utcnow_iso_z

from fastapi import APIRouter, File, HTTPException, Response, UploadFile

from app.api.routes.settings import SECRET_KEYS
from app.config import settings as app_settings
from app.core.worker import pause_worker
from app.database.session import pending_import_path

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/backup", tags=["backup"])

# Held by an import from the moment it pauses the worker until its backup is
# waiting under the pending name. Every import stages through the one
# staging name beside the database, so two at once would write the same file
# and the second rename would find it gone. When the import ran on the event
# loop nothing could interleave there, as nothing in that stretch awaited;
# in a thread it can. Measured without the lock: of two imports of one
# backup sent together, the second failed every time with FileNotFoundError
# on the staging name. A second import still waits its turn and then
# replaces the first, as it did before.
_IMPORT_LOCK = threading.Lock()


def _wal_safe_backup(source_path: str, dest_path: str) -> None:
    """
    Copy the live database using SQLite's own online backup API — NOT a
    raw file copy. This app runs SQLite in WAL mode, so the .db file on
    disk alone doesn't necessarily reflect everything that's been
    committed; a plain file copy risks capturing an inconsistent
    snapshot if anything is mid-write. The backup API is specifically
    designed to produce a complete, consistent copy even while other
    connections are actively reading/writing the source.
    """
    source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
    dest = sqlite3.connect(dest_path)
    try:
        source.backup(dest)
    finally:
        source.close()
        dest.close()


def _redact_secrets(db_path: str) -> None:
    """
    Remove the four secret app_settings rows from a database FILE — never
    the live database, always a standalone copy already produced by
    _wal_safe_backup. Deleting the rows entirely (not blanking their
    value) so a later import's merge semantics — see
    /api/settings/import — correctly treat them as simply absent, not as
    an explicit empty value to apply.

    Then the copy is written anew from what its tables still hold. A deleted
    row's bytes stay in the file until something takes their place, and so
    do those of a key that was changed earlier. Debian's SQLite, the one in
    the image, wipes them, but that is a choice of its build and not
    SQLite's default: on a Python that brings its own, such as uv's, all four
    could be read in every backup. Wiping does not reach all of them either.
    When a setting outgrows its page, SQLite can leave a copy of the rows
    beside it in the page's unused part. With SQLite built as in the image,
    that kept a current key in 27 of 3,000 random histories with very long
    settings, and in none of 5,000 with ordinary ones. PRAGMA secure_delete
    is the same wiping, and only for what is deleted after it.

    VACUUM INTO, not VACUUM: 0.4 s against 0.9 for a database of 170 MB, and
    half the extra disk.
    """
    clean_path = db_path + ".clean"
    conn = sqlite3.connect(db_path)
    try:
        placeholders = ",".join("?" * len(SECRET_KEYS))
        conn.execute(
            f"DELETE FROM app_settings WHERE key IN ({placeholders})",
            tuple(SECRET_KEYS),
        )
        conn.commit()
        conn.execute("VACUUM INTO ?", (clean_path,))
    finally:
        conn.close()
    os.replace(clean_path, db_path)


def _looks_like_sqlite(path: str) -> bool:
    """Cheap, fast sanity check via the file's own magic header bytes —
    checked before ever trying to open something as a real database."""
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


@router.get("/export")
def export_backup(include_secrets: bool = True):
    """
    Full database backup as a downloadable zip — database.db (a WAL-safe
    copy, secrets redacted first if requested) plus manifest.json
    describing the export.
    """
    with tempfile.TemporaryDirectory() as tmp:
        db_copy_path = os.path.join(tmp, "database.db")
        _wal_safe_backup(app_settings.DATABASE_PATH, db_copy_path)

        if not include_secrets:
            _redact_secrets(db_copy_path)

        manifest = {
            "remuxarr_export": "full_backup",
            "exported_at": utcnow_iso_z(),
            "includes_secrets": include_secrets,
            "note": (
                "Restoring this on a different system assumes the same "
                "container-side media paths (/media/movies, /media/tv, "
                "etc.) as the system it was exported from. If they don't "
                "match, use Settings > Maintenance > Orphaned Files "
                "afterward to clean up any entries that no longer "
                "correspond to real files."
            ),
        }
        manifest_path = os.path.join(tmp, "manifest.json")
        with open(manifest_path, "w") as f:
            json.dump(manifest, f, indent=2)

        zip_path = os.path.join(tmp, "backup.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_copy_path, "database.db")
            zf.write(manifest_path, "manifest.json")

        with open(zip_path, "rb") as f:
            content = f.read()

    filename = f"remuxarr-backup-{utcnow().strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import")
def import_backup(file: UploadFile = File(...)):
    """
    Replace the live database with one from a previously exported backup.

    Genuinely destructive — replaces every scanned file, track, queue
    item, and history entry currently in this instance. Safety measures,
    in order: the current database is backed up (via the same WAL-safe
    method) to a timestamped file in /config before anything is touched,
    so there's a real, findable way back if this goes wrong; the worker
    is paused immediately, before any file operation, so no job starts
    work the import is about to discard; the upload is staged atomically
    (written to a temp path, then a single os.replace() to the pending
    name) and never written over the live file.

    Does NOT make the new database take effect now. The live process
    holds connections to the current file, so the backup waits beside it
    and replaces it at the next start, before anything connects
    (session.apply_pending_import). Until then everything keeps using
    the current database, and what changes in it is discarded at the
    restart. The response tells the caller a restart is required; the
    frontend is responsible for making that unmistakable rather than
    silent.

    A plain def, so FastAPI runs it in a thread, as it does the export.
    It used to be async (for await file.read()) and did all of its file
    work on the event loop: extracting the zip, the WAL-safe backup of
    the live database and the copy to the staging name, with nothing in
    between to give way. Measured with the real app under uvicorn in a
    two-CPU sandbox, a 168 MB database stalled every request, the
    WebSocket and a running job's progress for 0.64 to 0.77 s, about as
    long again in extraction as in the backup. A thread reads the upload
    from file.file instead, and _IMPORT_LOCK keeps imports in turn.
    """
    with tempfile.TemporaryDirectory() as tmp:
        upload_path = os.path.join(tmp, "upload.zip")
        with open(upload_path, "wb") as f:
            shutil.copyfileobj(file.file, f)

        try:
            with zipfile.ZipFile(upload_path) as zf:
                names = zf.namelist()
                if "manifest.json" not in names or "database.db" not in names:
                    raise HTTPException(
                        400,
                        "This doesn't look like a Remuxarr backup — missing "
                        "manifest.json or database.db inside the zip.",
                    )
                zf.extractall(tmp)
        except zipfile.BadZipFile:
            raise HTTPException(400, "That file isn't a valid zip archive.")

        # A manifest whose bytes could not be decoded as text, or that was
        # JSON but not an object (a list, a string, null), answered 500: the
        # decode error was not caught, and manifest.get() raised. Both now
        # get the 400 their cousins already get, as the settings import does.
        # The export writes the manifest with json.dump, all ASCII, so the
        # encoding open() uses cannot matter to a real backup.
        manifest_path = os.path.join(tmp, "manifest.json")
        try:
            with open(manifest_path) as f:
                manifest = json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(400, "manifest.json inside the zip isn't valid JSON.")

        if not isinstance(manifest, dict) or manifest.get("remuxarr_export") != "full_backup":
            raise HTTPException(
                400,
                "This doesn't look like a Remuxarr full database backup "
                "(missing or incorrect 'remuxarr_export' marker in "
                "manifest.json).",
            )

        new_db_path = os.path.join(tmp, "database.db")
        if not _looks_like_sqlite(new_db_path):
            raise HTTPException(
                400,
                "database.db inside the zip doesn't look like a valid "
                "SQLite database.",
            )

        # Under the lock from the pause to the rename; _IMPORT_LOCK says why.
        with _IMPORT_LOCK:
            # From here on we're actually touching the live system — pause
            # first, before any file operation.
            pause_worker()

            live_path = app_settings.DATABASE_PATH
            pre_import_backup = os.path.join(
                os.path.dirname(live_path),
                f"remuxarr.db.before-import-{utcnow().strftime('%Y%m%d-%H%M%S')}",
            )
            try:
                _wal_safe_backup(live_path, pre_import_backup)
            except Exception:
                logger.exception("Failed to back up the current database before import")
                raise HTTPException(
                    500,
                    "Could not back up the current database before importing — "
                    "aborted without touching anything, to be safe.",
                )

            # Staged, not swapped. Replacing the live file here, with the pool
            # holding connections to it, split every write until the restart
            # between the old file and the new one, and those in the old one were
            # gone after it. The file waits beside the database and is put in
            # place at the next start, before anything connects, which is also
            # where the old -wal and -shm are removed (session.apply_pending_
            # import). Written fully under another name first, then renamed, so
            # a crash never leaves half a backup waiting. A second import before
            # the restart replaces the first.
            staging_path = live_path + ".importing"
            shutil.copy2(new_db_path, staging_path)
            os.replace(staging_path, pending_import_path(live_path))

            logger.warning(
                "Database import staged; it replaces the database at the next "
                "container restart. Current database backed up to %s.",
                pre_import_backup,
            )

    return {
        "success": True,
        "restart_required": True,
        "previous_database_backup": pre_import_backup,
    }
