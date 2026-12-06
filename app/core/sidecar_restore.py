"""
Putting back the names of subtitle files renamed at a path change.

sidecar_names renames a subtitle to the other form of its language code
when its video's path changes (Movie.en.srt to Movie.eng.srt), so Sonarr
and Radarr do not recycle it, and records each rename. With Restore Renamed
Subtitle Files on, each scheduled scan ends here and gives back the names it
safely can.

When it is safe
---------------
Only once Sonarr or Radarr has scanned the file since the path changed.
Until then the original name is still the path on record for the old video,
and a file put back there is recycled at that scan, which is the loss the
rename prevents. So a rename is undone only when:

  - the service that manages the file reports a file record at the video's
    current path. Sonarr deletes the old video's record, and deals with its
    subtitles, before it imports anything in the same scan
    (MediaFiles/DiskScanService.cs; MediaFileTableCleanupService), and does
    the latter inside the delete (Extras/Files/ExtraFileService.cs handles
    EpisodeFileDeletedEvent synchronously), so a record at the new path
    means the old one and its subtitles are settled;
  - the rename is at least RESTORE_AFTER old. Radarr handles the deleted
    movie file's subtitles asynchronously (IHandleAsync), after the delete,
    so its new record can show before the old subtitles are dealt with.
    The margin is generous rather than measured: that handler runs on a
    thread pool as soon as the event is published;
  - the renamed file is still there with the size and mtime recorded (a
    rename keeps both), the original name holds nothing, and the video is
    still where the rename left it.

Anything else waits for the next scheduled scan, or, where it can never
become safe to tell (the file moved on, was replaced or deleted, or the
original name was taken), the record is dropped and the file keeps the name
it has, which is safe whatever scans next. With neither service connected,
or no ID known for the file, nothing can be confirmed and the rename stays:
Remuxarr cannot tell a file no service manages from one whose Container
Paths are set wrong.

After putting names back, the service is asked to rescan, so it links the
restored names now rather than at its own next scan, and Plex is told the
folder changed.
"""
import logging
import os
import urllib.error
from datetime import timedelta

from app.core.arr_client import arr_get
from app.core.arr_lookup import arr_connection
from app.core.arr_quality import RADARR, SONARR
from app.core.timeutil import utcnow

logger = logging.getLogger(__name__)

RESTORE_AFTER = timedelta(minutes=30)


def _service_has_record(cfg: dict, service: str, entity_id: int, video: str) -> bool | None:
    """True when the service reports a file record at video, False when it
    answers without one, None when it cannot be asked."""
    connection = arr_connection(cfg, service, video, "restoring renamed subtitles")
    if connection is None or not connection.get("output_path"):
        return None
    descriptor = SONARR if service == "sonarr" else RADARR
    try:
        records = arr_get(connection["url"], connection["api_key"],
                          descriptor.files_path,
                          {descriptor.files_param: entity_id}) or []
    except urllib.error.HTTPError as exc:
        with exc:
            logger.warning("Could not ask %s about %s to restore its subtitle names: %s",
                           descriptor.name, video, exc)
        return None
    except Exception as exc:
        logger.warning("Could not ask %s about %s to restore its subtitle names: %s",
                       descriptor.name, video, exc)
        return None
    # The full path, as arr_quality matches it: a basename would match the
    # same episode in another season.
    return any(r.get("path") == connection["output_path"] for r in records)


def restore_renamed_sidecars(session_factory, cfg: dict, now=None) -> list[tuple[str, str]]:
    """
    Give back every recorded subtitle name it is safe to give back (see the
    module docstring). Returns (renamed, original) for each file renamed
    back. Never raises.
    """
    from app.core.plex import refresh_in_background
    from app.core.radarr import notify_radarr
    from app.core.revert_capture import repoint_created_file
    from app.core.scanner import newest_arr_ids
    from app.core.sonarr import notify_sonarr
    from app.database.models import MediaFile, RenamedSidecar

    if cfg.get("dry_run_mode", False):
        logger.info("Dry run: renamed subtitle files keep their names")
        return []
    # Naive UTC on both sides: the column is stored naive by convention
    # (timeutil), and utcnow() is aware, which cannot be subtracted from it.
    now = (now or utcnow()).replace(tzinfo=None)
    restored: list[tuple[str, str]] = []
    rescans: set[tuple[str, int]] = set()
    folders: list[str] = []
    try:
        with session_factory() as db:
            rows = db.query(RenamedSidecar).order_by(RenamedSidecar.id).all()
            by_file: dict[int, list] = {}
            for row in rows:
                by_file.setdefault(row.file_id, []).append(row)

            for file_id, group in by_file.items():
                media = db.get(MediaFile, file_id)
                ready = []
                for row in group:
                    gone = (media is None or media.path != row.video_path
                            or not os.path.isfile(row.renamed_path))
                    if not gone:
                        stat = os.stat(row.renamed_path)
                        gone = (stat.st_size, stat.st_mtime) != (row.size, row.mtime)
                    if gone or os.path.exists(row.original_path):
                        logger.info("%s keeps its name: it or its video changed since "
                                    "it was renamed, or %s is taken",
                                    os.path.basename(row.renamed_path),
                                    os.path.basename(row.original_path))
                        db.delete(row)
                    elif (row.renamed_at is None
                          or now - row.renamed_at.replace(tzinfo=None) >= RESTORE_AFTER):
                        ready.append(row)
                if not ready:
                    continue

                sonarr_id, radarr_id = newest_arr_ids(db, file_id)
                confirmed = None
                for service, entity_id in (("sonarr", sonarr_id), ("radarr", radarr_id)):
                    if entity_id is None:
                        continue
                    confirmed = _service_has_record(cfg, service, entity_id, media.path)
                    if confirmed is not None:
                        break
                if not confirmed:
                    continue

                for row in ready:
                    if os.path.exists(row.original_path):
                        continue
                    try:
                        os.rename(row.renamed_path, row.original_path)
                    except OSError as exc:
                        logger.warning("Could not rename %s back to %s: %s",
                                       row.renamed_path, row.original_path, exc)
                        continue
                    logger.info("Renamed %s back to %s",
                                os.path.basename(row.renamed_path),
                                os.path.basename(row.original_path))
                    repoint_created_file(db, file_id, row.renamed_path, row.original_path)
                    restored.append((row.renamed_path, row.original_path))
                    rescans.add((service, entity_id))
                    folders.append(media.path)
                    db.delete(row)
            db.commit()
    except Exception:
        logger.exception("Restoring renamed subtitle files failed")

    for service, entity_id in sorted(rescans):
        connection = arr_connection(cfg, service, None, "restored subtitle names")
        if connection is None:
            continue
        notify = notify_sonarr if service == "sonarr" else notify_radarr
        notify(connection["url"], connection["api_key"], entity_id)
    refresh_in_background(cfg, folders, "restored subtitle names")
    return restored
