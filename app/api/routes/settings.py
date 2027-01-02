"""
Settings API
============
GET  /api/settings               — all settings as a flat dict
GET  /api/settings/schema        — field metadata for the Settings UI
GET  /api/settings/languages     — the languages the Review page offers
GET  /api/settings/export        — settings as a downloadable JSON file
POST /api/settings/import        — replace settings from an uploaded file
GET  /api/settings/test-sonarr   — probe the configured Sonarr
GET  /api/settings/test-radarr   — probe the configured Radarr
GET  /api/settings/test-plex     — probe the configured Plex server
GET  /api/settings/test-email    — send a test notification
POST /api/settings/add-webhook/{service} — add our webhook in Sonarr or Radarr
POST /api/settings/clear-database — wipe scanned files, queue and history
GET  /api/settings/{key}         — single setting
PUT  /api/settings/{key}         — update single setting
PUT  /api/settings               — bulk update (body = {key: value, ...})

Every literal GET is declared above GET /{key} so the catch-all cannot
swallow it, and PUT / sits above PUT /{key} for the same reason. Add new
literal GETs above GET /{key} too. POST /clear-database is the exception: it is
declared below the {key} routes and is safe only because no POST /{key}
exists — adding one would shadow it.

Values are arbitrary JSON (string, list, bool, int). One of them, profiles, is a
list of objects, in the form app/core/profiles.py gives.
"""
import json
import logging
import os
import urllib.error
import urllib.request
from app.core import arr_webhook
from app.core.langcodes import (keep_entry, keep_list_choices, language_choices,
                                regional)
from app.core.profiles import (NO_PROFILE, PROFILE_SETTINGS, profiles_problem,
                               save_problem, without_unknown)
from app.core.setting_refs import mark
from app.core.timeutil import utcnow_iso_z
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database.session import (
    DEFAULT_APP_SETTINGS,
    get_app_settings,
    get_db,
    update_app_settings,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/settings", tags=["settings"])


class SettingValue(BaseModel):
    value: Any


class WebhookAddress(BaseModel):
    address: str


def _test_arr_connection(url: str, api_key: str, app_name_fallback: str) -> dict:
    """
    Call /api/v3/system/status on an *arr instance and return a standard
    {success, version, app} / {success, error} dict.  Shared by the
    test-sonarr and test-radarr endpoints, which were previously identical
    apart from the settings keys they read and the appName fallback string.
    """
    if not url or not api_key:
        return {"success": False, "error": "URL or API key not configured"}
    try:
        req = urllib.request.Request(
            f"{url}/api/v3/system/status",
            headers={"X-Api-Key": api_key},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
        return {
            "success": True,
            "version": data.get("version", "?"),
            "app":     data.get("appName", app_name_fallback),
        }
    except urllib.error.HTTPError as e:
        with e:  # closed on the way out: it holds the server's response
            return {"success": False, "error": f"HTTP {e.code}: {e.reason}"}
    except urllib.error.URLError as e:
        return {"success": False, "error": f"Connection failed: {e.reason}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.get("/")
def get_all(db: Session = Depends(get_db)):
    """Return all settings (merged with defaults for any missing keys)."""
    return get_app_settings(db)


@router.get("/schema")
def get_schema():
    """
    Return a UI-friendly schema so the frontend can render the config page
    without hard-coding field types.
    """
    return SETTINGS_SCHEMA


@router.get("/languages")
def get_languages():
    """The languages the Review page's language boxes offer: what Primary
    Language's schema entry carries, without the rest of the schema."""
    return _LANGUAGE_CHOICES


# PUT / must be declared before PUT /{key} so FastAPI doesn't swallow the
# bulk endpoint as a single-key update with key="".
@router.put("/")
def update_bulk(
    updates: dict[str, Any] = Body(..., description="Map of setting key → new value"),
    db: Session = Depends(get_db),
):
    """
    Update multiple settings in one request.

    All or nothing: every key and value is checked before any is written,
    so one bad value cannot leave half a save behind, and they are written
    together (save_settings).
    """
    for key in updates:
        _validate_key(key)
    saved = get_app_settings(db)
    problems = [p for key, value in updates.items()
                if (p := setting_problem(key, value, saved.get(key)))]
    if problems:
        raise HTTPException(400, "Nothing was saved. " + "; ".join(problems) + ".")
    save_settings(db, updates)
    return updates


# Genuine credentials only — not URLs, not email_username (typically just an
# address, not a credential on its own), not email_recipients (notification
# targets, not something that grants access to anything). A full backup
# without secrets (backup.py) leaves out the same keys.
SECRET_KEYS = {"sonarr_api_key", "radarr_api_key", "plex_token", "email_password"}


@router.get("/export")
def export_settings(include_secrets: bool = True, db: Session = Depends(get_db)):
    """
    Export all current settings as a downloadable JSON file.

    include_secrets controls whether Sonarr/Radarr API keys, the Plex
    token, and the email password are included — defaults to True, since
    the primary use case is genuine migration to a new system, where you
    want the target working immediately without re-entering credentials.
    The exported file is exactly as sensitive as those credentials
    themselves when included, and should be handled the same way you'd
    handle any file containing API keys.

    With include_secrets=false, those four fields are OMITTED from the
    export entirely — not blanked, omitted — so importing this file later
    never touches whatever's already configured for them on the target
    system (see import's merge semantics below).
    """
    cfg = get_app_settings(db)
    settings_out = {
        k: v for k, v in cfg.items()
        if include_secrets or k not in SECRET_KEYS
    }

    payload = {
        "remuxarr_export": "settings",
        "exported_at": utcnow_iso_z(),
        "includes_secrets": include_secrets,
        "settings": settings_out,
    }

    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="remuxarr-settings.json"'},
    )


@router.post("/import")
async def import_settings(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Import settings from a previously exported file.

    Merge, not replace: only keys actually present in the uploaded file
    are applied. Anything not present — most notably secrets that were
    deliberately excluded from the export — is left completely untouched
    on this system, so importing a secrets-free export can never wipe out
    credentials already configured on the target.

    Unrecognized keys (e.g. from an older or newer export whose schema
    has since changed) are silently skipped rather than failing the
    whole import — deliberately more forgiving than _validate_key's
    hard-reject used elsewhere, since schema drift between versions is a
    realistic, expected scenario for this specific endpoint. Skipped
    keys are reported back in the response so nothing is lost silently. So is
    a setting in a profile that no profile can change here, and the profile is
    taken without it (profiles.without_unknown).

    A value of the wrong type (setting_problem) is skipped the same way, and
    reported apart from the unknown keys, with what is wrong with each:
    the rest of the file still applies, as a key this version does not
    know does not stop the others. What applies is written together, as a
    save of several settings is (save_settings).

    Not so the profiles. They are one setting, like any list, and those of the
    file replace the ones here. Where one of them can't be taken, nothing of the
    file is: the rest without them had a library processed by the main settings,
    which took the very tracks that its profile keeps.
    """
    try:
        raw = await file.read()
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "That file isn't valid JSON.")

    if not isinstance(payload, dict) or payload.get("remuxarr_export") != "settings":
        raise HTTPException(
            400,
            "This doesn't look like a Remuxarr settings export "
            "(missing or incorrect 'remuxarr_export' marker).",
        )

    settings_in = payload.get("settings")
    if not isinstance(settings_in, dict):
        raise HTTPException(400, "Malformed export — missing 'settings' object.")

    applied: dict[str, Any] = {}
    skipped: list[str] = []
    invalid: dict[str, str] = {}
    for key, value in settings_in.items():
        if key == "profiles":
            value, unknown = without_unknown(value)
            skipped += unknown
        if key not in KNOWN_KEYS:
            skipped.append(key)
        elif problem := setting_problem(key, value):
            if key == "profiles":
                raise HTTPException(400, f"Nothing was imported. {problem}.")
            invalid[key] = problem
        else:
            applied[key] = value
    save_settings(db, applied)

    return {
        "applied":      len(applied),
        "applied_keys": sorted(applied),
        "skipped":      len(skipped),
        "skipped_keys": sorted(skipped),
        "invalid":      len(invalid),
        "invalid_keys": dict(sorted(invalid.items())),
    }


@router.get("/test-sonarr")
def test_sonarr(db: Session = Depends(get_db)):
    """Test the configured Sonarr connection by calling /api/v3/system/status."""
    cfg = get_app_settings(db)
    return _test_arr_connection(
        (cfg.get("sonarr_url") or "").rstrip("/"),
        cfg.get("sonarr_api_key") or "",
        "Sonarr",
    )


@router.get("/test-radarr")
def test_radarr(db: Session = Depends(get_db)):
    """Test the configured Radarr connection by calling /api/v3/system/status."""
    cfg = get_app_settings(db)
    return _test_arr_connection(
        (cfg.get("radarr_url") or "").rstrip("/"),
        cfg.get("radarr_api_key") or "",
        "Radarr",
    )


@router.post("/add-webhook/{service}")
def add_webhook(service: Literal["sonarr", "radarr"], body: WebhookAddress,
                db: Session = Depends(get_db)):
    """Add the webhook that sends imports here, in the configured Sonarr or
    Radarr. A plain def, so it runs in a thread: the app calls our webhook
    route back while this waits for its answer."""
    cfg = get_app_settings(db)
    return arr_webhook.add_webhook(
        service,
        cfg.get(f"{service}_url") or "",
        cfg.get(f"{service}_api_key") or "",
        body.address,
    )


@router.get("/test-plex")
def test_plex(db: Session = Depends(get_db)):
    """Test the configured Plex connection by calling /identity."""
    from app.core.plex import test_plex_connection
    cfg = get_app_settings(db)
    return test_plex_connection(
        (cfg.get("plex_url") or "").rstrip("/"),
        cfg.get("plex_token") or "",
    )


@router.get("/test-email")
def test_email(db: Session = Depends(get_db)):
    """Send a real test email to confirm SMTP settings work."""
    from app.core.email_notify import test_email_connection
    cfg = get_app_settings(db)
    return test_email_connection(cfg)



@router.get("/{key}")
def get_one(key: str, db: Session = Depends(get_db)):
    cfg = get_app_settings(db)
    if key not in cfg:
        raise HTTPException(404, f"Unknown setting: {key!r}")
    return {"key": key, "value": cfg[key]}


@router.put("/{key}")
def update_one(key: str, body: SettingValue, db: Session = Depends(get_db)):
    """Update a single setting."""
    _validate_key(key)
    problem = setting_problem(key, body.value, get_app_settings(db).get(key))
    if problem:
        raise HTTPException(400, f"Not saved: {problem}.")
    save_settings(db, {key: body.value})
    return {"key": key, "value": body.value}


@router.post("/clear-database")
def clear_database(db: Session = Depends(get_db)):
    """
    Wipe all scanned-file data — media files, tracks, queue items, planned
    actions, history, AC3 forge jobs, the Plex analyze backlog, and both
    audio/subtitle language review flags — while leaving app_settings
    (scan paths, language preferences, dry-run mode, etc.) untouched.

    After this runs, the next scan treats every file on disk as brand new,
    exactly like a first-run baseline scan.

    PlexAnalyzeBacklog, AudioLanguageFlag, and SubtitleLanguageFlag are
    included explicitly, not implicitly — SQLite's foreign keys aren't
    enforced here (no PRAGMA foreign_keys=ON), so nothing cascades
    automatically. Without deleting them here too, their rows would
    survive this wipe with a now-stale file_id — and since IDs get
    reused once media_files is cleared, a later scan could hand that
    same id to a completely unrelated file, silently reattaching an old
    flag to new content. This is the exact same non-cascading-tables
    problem _delete_media_file_and_related (scanner.py) was hardened
    against — that fix just never made it to this separate, independent
    deletion path until now.

    RevertPoint is the fourth such table and the one where the same
    omission is dangerous rather than cosmetic. Left behind, its rows keep
    a non-NULL file_id that no media file answers to, which puts them in a
    dead zone: the listing shows them as attached (so they are neither
    revertable nor matchable), while capture will happily extend one once
    id reuse hands the same id to an unrelated file — building a sidecar
    from another file's manifest and re-establishing the sentinel against
    the wrong content.

    It is DELETED here rather than detached the way the scanner does it.
    That difference is deliberate: the scanner cannot tell a rename from a
    deletion and must assume the file may come back, whereas this endpoint
    is an explicit "forget everything scanned" and carries no such
    ambiguity. The sidecars go too — nothing else records their paths once
    the rows are gone, so skipping that leaks the recycle volume until the
    retention sweep's orphan pass ages them out.

    RenamedSidecar (a subtitle renamed at a path change, waiting to have
    its name put back) is deleted too: like the flags above, a row left
    with a stale file_id would follow id reuse to an unrelated file.

    Refused with 409 while a job or an AC3 Forge run is processing, a
    revert is running or a scan is in progress. Each went on writing after
    a wipe: a job finishing afterwards recorded its revert point under the
    file id it started with, the next file scanned was given that id, and
    the Recycle Bin listed the point under it, where the file's next job
    would have extended it. Pending jobs and forge runs do not count; they
    are among what the wipe removes.

    The check and the wipe are both done under revert_lock.CLAIM_LOCK, which
    the queue and the forge claim under and a revert starts under, so no job
    is claimed and no revert starts in between. A scan is not claimed that
    way: its flag is set on the event loop, and one starting in the moment
    between the check and the wipe is not caught.
    """
    from app.api.routes import scan as scan_route
    from app.core import revert_lock
    from app.core.recycle import delete_sidecar
    from app.database.models import (
        Ac3ForgeJob, AudioLanguageFlag, MediaFile, PlannedAction,
        PlexAnalyzeBacklog, QueueItem, RenamedSidecar, RevertPoint,
        SubtitleLanguageFlag, Track,
    )

    with revert_lock.CLAIM_LOCK:
        running = []
        if db.query(QueueItem).filter(QueueItem.status == "processing").first():
            running.append("a job")
        if db.query(Ac3ForgeJob).filter(Ac3ForgeJob.status == "processing").first():
            running.append("an AC3 Forge run")
        if revert_lock.is_running():
            running.append("a revert")
        if scan_route._scan_running:
            running.append("a scan")
        if running:
            if len(running) == 1:
                what, after = f"{running[0]} is", "it has"
            else:
                what = f"{', '.join(running[:-1])} and {running[-1]} are"
                after = "they have"
            raise HTTPException(
                409,
                f"The database can't be cleared while {what} running. "
                f"Try again once {after} finished.",
            )

        # Unlinked before the rows go, since the rows are what name the files.
        for point in db.query(RevertPoint).all():
            delete_sidecar(point.sidecar_path)

        # Delete in FK-dependency order — children before parents.
        deleted = {
            "planned_actions":      db.query(PlannedAction).delete(),
            "queue_items":          db.query(QueueItem).delete(),
            "forge_jobs":           db.query(Ac3ForgeJob).delete(),
            "plex_analyze_backlog": db.query(PlexAnalyzeBacklog).delete(),
            "audio_language_flags": db.query(AudioLanguageFlag).delete(),
            "subtitle_language_flags": db.query(SubtitleLanguageFlag).delete(),
            "renamed_sidecars":     db.query(RenamedSidecar).delete(),
            "revert_points":        db.query(RevertPoint).delete(),
            "tracks":               db.query(Track).delete(),
            "media_files":          db.query(MediaFile).delete(),
        }
        db.commit()

    # Without it, a log had the same files scanned as known and then as new,
    # with nothing between to say why.
    logger.info(
        "Database cleared: %d file(s), %d queue and history entries, %d AC3 Forge "
        "job(s) and %d revert point(s) removed. Settings are kept, and the next "
        "scan reads every file as new",
        deleted["media_files"], deleted["queue_items"], deleted["forge_jobs"],
        deleted["revert_points"])
    return {"success": True, "deleted": deleted}


# ── Validation ─────────────────────────────────────────────────────────────────

KNOWN_KEYS = {
    "keep_audio_languages",
    "original_language_audio",
    "keep_subtitle_languages",
    "keep_forced_subtitles",
    "keep_default_audio",
    "remove_undefined_audio",
    "remove_undefined_subtitles",
    "prefer_mp4_container",
    "convert_dolby_vision_to_mp4",
    "mp4_lost_tag_handling",
    "remove_cover_art",
    "dry_run_mode",
    "scan_paths",
    "profiles",
    "skip_extras",
    "exclude_patterns",
    "include_patterns",
    "hold_hard_linked_files",
    "downloads_folders",
    "extract_text_subtitles_to_srt",
    "existing_srt_handling",
    "image_subtitle_handling",
    "font_attachment_handling",
    "add_faststart_to_mp4",
    "max_concurrent_jobs",
    "auto_start_jobs",
    "job_timeout_minutes",
    "fix_undefined_language",
    "fix_undefined_language_audio",
    "undefined_language_value",
    "plex_enabled",
    "plex_url",
    "plex_token",
    "plex_path_mappings",
    "plex_analyze_backlog_enabled",
    "plex_analyze_window_start",
    "plex_analyze_window_end",
    "email_enabled",
    "email_smtp_host",
    "email_smtp_port",
    "email_encryption",
    "email_username",
    "email_password",
    "email_from",
    "email_recipients",
    "email_failure_threshold",
    "sonarr_enabled",
    "sonarr_url",
    "sonarr_api_key",
    "sonarr_path_prefix_remote",
    "sonarr_path_prefix_local",
    "radarr_enabled",
    "radarr_url",
    "radarr_api_key",
    "radarr_path_prefix_remote",
    "radarr_path_prefix_local",
    "auto_cleanup_on_scan",
    "scheduled_scan_enabled",
    "scheduled_scan_times",
    "restore_renamed_subtitles",
    "revert_enabled",
    "revert_retention_days",
    "revert_retention_max_gb",
    "revert_require_point",
}


def _validate_key(key: str) -> None:
    if key not in KNOWN_KEYS:
        raise HTTPException(400, f"Unknown setting key: {key!r}. "
                                 f"Valid keys: {sorted(KNOWN_KEYS)}")


def setting_problem(key: str, value: Any, saved: Any = None) -> str | None:
    """
    What is wrong with `value` for the setting `key`, or None if nothing is.
    Only profiles are judged by what is saved now as well (profiles.save_problem).

    Values arrive as arbitrary JSON, and nothing checked them. The engine
    takes a list setting as a set, so keep_subtitle_languages saved as
    "eng" became {"e", "n", "g"} and the English subtitle was dropped;
    "eng,ger" for audio dropped the German track; and any non-empty
    string is true, so prefer_mp4_container saved as "false" converted
    anyway. The Settings page always sends the right type. An import from
    a hand-edited file, or a script calling the API, need not.

    The schema says what each setting is (SETTINGS_SCHEMA "type"), and for a
    select which values it takes, and for an integer any minimum. The few
    settings with no schema entry are held to their default's type. Nothing
    is coerced: "eng" could be meant as ["eng"], but "eng,ger" cannot be
    split safely, so a wrong type is reported rather than guessed at.
    """
    if key == "profiles":
        wrong = save_problem(value, saved)
        return f"profiles: {wrong}" if wrong else None
    entry = _SCHEMA_BY_KEY.get(key)
    kind = entry["type"] if entry else _DEFAULT_KINDS.get(key)
    if kind is None:
        return None
    if kind in ("string", "select") and not isinstance(value, str):
        return f"{key} must be text, not {_json_kind(value)}"
    if key == "undefined_language_value" and value.strip():
        # Primary Language is judged by the keep lists and written into the
        # file as it stands. Saved as typed, "english" matched no list, so
        # under Always Fix a job removed the untagged subtitle it was meant
        # to tag, and tagged the audio "english". es-419 removed the
        # subtitle too, and left an MP4's audio with no language. Empty
        # stays allowed: it is read as English (decision._primary_language).
        code = keep_entry(value)
        if code is None or regional(code):
            return (f"{key} must be one language code (eng, fre, jpn) without "
                    f"a region, not {value!r}")
    if kind == "select":
        allowed = [o["value"] for o in entry.get("options", [])]
        if value not in allowed:
            return f"{key} must be one of {', '.join(allowed)}, not {value!r}"
    if kind == "boolean" and not isinstance(value, bool):
        return f"{key} must be true or false, not {_json_kind(value)}"
    if kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"{key} must be a whole number, not {_json_kind(value)}"
        if entry and entry.get("min") is not None and value < entry["min"]:
            return f"{key} must be at least {entry['min']}, not {value}"
    if kind == "string_list":
        if not isinstance(value, list):
            return f"{key} must be a list of text, not {_json_kind(value)}"
        if not all(isinstance(item, str) for item in value):
            return f"{key} must be a list of text, and holds something else"
        if key in ("keep_audio_languages", "keep_subtitle_languages"):
            # Saved as typed, an entry that is not a code matched no track,
            # and every track in the language meant was dropped: pt-BR
            # became pt-br before regions were understood (langcodes.keep_entry).
            wrong = [item for item in value if keep_entry(item) is None]
            if wrong:
                return (f"{key} holds {', '.join(repr(w) for w in wrong)}, which is not a "
                        f"language code (eng, fre, jpn) or one with a region or script "
                        f"(es-419, pt-BR, zh-Hans)")
    return None


def _json_kind(value: Any) -> str:
    """The JSON name of a value's type, for a message."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return f"the text {value!r}"
    if isinstance(value, list):
        return "a list"
    return "an object"


# ── Saving, with a line in the log ────────────────────────────────────────────

# The settings with no schema entry, by the names the Maintenance page
# (MaintenanceSection.jsx) gives them.
_PAGE_LABELS = {
    "scheduled_scan_enabled":    "Enable Scheduled Scans",
    "scheduled_scan_times":      "Scan Times",
    "restore_renamed_subtitles": "Restore Renamed Subtitle Files",
    "auto_cleanup_on_scan":      "Auto-cleanup on Scan",
}

# The text settings whose value the log shows. A log is posted in public when
# something goes wrong, so a text setting is only named unless it is here:
# the credentials, and also the addresses of the user's servers (which can
# hold a password of their own) and of their mail. The list says what may be
# shown rather than what may not, so that a setting added later and forgotten
# here is hidden. Folders are here, as the log names every file by its path.
_TEXT_SHOWN_IN_LOG = frozenset({
    "keep_audio_languages",
    "keep_subtitle_languages",
    "undefined_language_value",
    "scan_paths",
    "exclude_patterns",
    "include_patterns",
    "downloads_folders",
    "plex_path_mappings",
    "plex_analyze_window_start",
    "plex_analyze_window_end",
    "sonarr_path_prefix_remote",
    "sonarr_path_prefix_local",
    "radarr_path_prefix_remote",
    "radarr_path_prefix_local",
    "scheduled_scan_times",
})


def _for_log(key: str, value: Any) -> str:
    """A setting's value as its log line shows it, as the page words it. None is
    what a profile has for a setting that it leaves to the main ones."""
    if value is None:
        return NO_PROFILE
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, list):
        return f"[{', '.join(map(str, value))}]"
    for option in _SCHEMA_BY_KEY.get(key, {}).get("options", []):
        if option["value"] == value:
            return option["label"]
    return str(value) or "(empty)"


def save_settings(db: Session, values: dict[str, Any]) -> None:
    """
    Save the settings a person changed, and say so in the log for each that
    this changed: a line with the old value and the new one where the log may
    show them (_TEXT_SHOWN_IN_LOG).

    What a scan or a job does follows from the settings of that moment, and a
    log that does not say when they changed cannot be read back. Every route
    that saves one comes through here: the Settings page, the header's
    switches, an import, and the abort that turns Auto-Start Processing off.

    All in one write (update_app_settings), and the lines after it: a save
    that fails changes nothing and says nothing.

    Compared as stored, so typing en where eng was saved is no change.
    """
    before = get_app_settings(db)
    for key, value in update_app_settings(db, values).items():
        if value == before.get(key):
            continue
        if key == "profiles":
            _log_profiles(before[key], value)
        else:
            logger.info("Setting changed: %s", _change(key, before.get(key), value))


def _change(key: str, before: Any, after: Any) -> str:
    """A setting by the name its page gives it, with both values where the log
    may show them."""
    entry = _SCHEMA_BY_KEY.get(key)
    label = entry["label"] if entry else _PAGE_LABELS.get(key, key)
    kind = entry["type"] if entry else _DEFAULT_KINDS.get(key)
    if kind in ("boolean", "integer", "select") or key in _TEXT_SHOWN_IN_LOG:
        return f"{label}, {_for_log(key, before)} → {_for_log(key, after)}"
    return label


def _log_profiles(before: Any, after: list[dict]) -> None:
    """
    A line for each profile deleted, added or renamed, for each change of its
    libraries and for each of its settings that changed, with the name of the
    profile in every one.

    Which profile is which goes by the id, so that a new name is no new profile.
    The libraries are compared as a file's are looked up (profiles.profile_for):
    in another order, or with a slash at the end, they are the same. After
    profiles that could not be read, every one is new.
    """
    if profiles_problem({"profiles": before}):
        logger.info("The saved profiles, which could not be read, were %s",
                    "replaced" if after else "deleted")
        before = []
    left = {profile["id"] for profile in after}
    for profile in before:
        if profile["id"] not in left:
            logger.info("Profile deleted: %s, libraries %s", profile["name"],
                        _for_log("scan_paths", profile["paths"]))
    had = {profile["id"]: profile for profile in before}
    for profile in after:
        name, was = profile["name"], had.get(profile["id"])
        if was is None:
            logger.info("Profile added: %s, libraries %s", name,
                        _for_log("scan_paths", profile["paths"]))
            was = {**profile, "settings": {}}
        elif was["name"] != name:
            logger.info("Profile renamed: %s → %s", was["name"], name)
        if set(map(os.path.normpath, was["paths"])) != set(map(os.path.normpath, profile["paths"])):
            logger.info("Profile changed: %s, libraries %s → %s", name,
                        _for_log("scan_paths", was["paths"]),
                        _for_log("scan_paths", profile["paths"]))
        for key in {**was["settings"], **profile["settings"]}:
            old, new = was["settings"].get(key), profile["settings"].get(key)
            if old != new:
                logger.info("Profile changed: %s, %s", name, _change(key, old, new))


# ── Schema (consumed by the config UI) ────────────────────────────────────────

# Language names, the languages to show first, and common regions, for the
# two keep lists' language picker (LanguageKeepInput.jsx). Built once; both
# entries carry the same lists.
_KEEP_LIST_CHOICES = keep_list_choices()

# The same languages without the regions, for picking one (LanguageSelect.jsx).
_LANGUAGE_CHOICES = language_choices()

SETTINGS_SCHEMA = [
    # ── Library ────────────────────────────────────────────────────────────
    {
        "key":         "scan_paths",
        "group":       "Library",
        "label":       "Media Library Paths",
        "type":        "string_list",
        "placeholder": "/media/tv",
        "description": "Absolute paths to scan for media files. Until at "
                       "least one is set, Sonarr and Radarr imports are "
                       "ignored too. An import from outside all of them is "
                       "still processed, with a warning in the log.",
    },
    {
        "key":         "skip_extras",
        "group":       "Library",
        "label":       "Skip Trailers and Extras",
        "type":        "boolean",
        "description": "Leave alone trailers, featurettes and other extras "
                       "named the way Plex or Jellyfin expect (a Trailers or "
                       "Featurettes folder inside a movie or show folder, or "
                       "a name ending in -trailer, -featurette, -sample and "
                       "so on), and the copies Plex's Optimize writes to a "
                       "Plex Versions folder. Ones already in Remuxarr are "
                       "removed from it at the next scan, and one waiting "
                       "in the queue is skipped when its turn comes; the "
                       "files themselves are not touched.",
    },
    {
        "key":         "exclude_patterns",
        "group":       "Library",
        "label":       "Exclude Patterns",
        "type":        "string_list",
        "placeholder": "Anime or Movies/4K",
        "description": "Files and folders to leave alone. Without a /, a "
                       "pattern matches a file or folder name anywhere in "
                       "your libraries (Anime, *-sample.mkv). With a /, it "
                       "is a path from the library path (Movies/4K) and "
                       "covers everything inside it. * and ? are wildcards, "
                       "and case is ignored. Files already in Remuxarr that "
                       "a pattern matches are removed from it at the next "
                       "scan, and one waiting in the queue is skipped when "
                       "its turn comes; the files themselves are not "
                       "touched.",
    },
    {
        "key":         "include_patterns",
        "group":       "Library",
        "label":       "Always Include",
        "type":        "string_list",
        "placeholder": "Testing or Film-sample.mkv",
        "description": "Files and folders to process even when "
                       + mark("Skip Trailers and Extras") + " or "
                       + mark("Exclude Patterns") + " would leave them "
                       "alone. Written the same way as an exclude pattern. An "
                       "entry naming a file also covers it after Remuxarr "
                       "changes its container, so Film-sample.mkv still "
                       "covers Film-sample.mp4. Files this brings back are "
                       "picked up at the next scan.",
    },
    {
        "key":         "hold_hard_linked_files",
        "group":       "Library",
        "label":       "Hold Hard-Linked Files",
        "type":        "boolean",
        "description": "Keep a file that has another hard link, usually a "
                       "download that is still seeding, waiting in the queue "
                       "instead of processing it. Processing it breaks the "
                       "link, and the two copies then take their space twice. "
                       "It is processed once the other link is gone, which a "
                       "scan finds, or " + mark("Downloads Folders") + " within "
                       "seconds. A file stays held for as long as "
                       "any other name for it exists, including one in your "
                       "library or in a backup made with hard links. Turning "
                       "this off releases everything held. AC3 Forge does "
                       "not add a track to such a file either. Reverting a "
                       "file or undoing an AC3 Forge run still breaks the "
                       "link.",
    },
    {
        "key":         "downloads_folders",
        "group":       "Library",
        "label":       "Downloads Folders",
        "type":        "string_list",
        "placeholder": "/downloads",
        "description": "Where your download client keeps finished downloads, "
                       "as a path inside this container. With "
                       + mark("Hold Hard-Linked Files") + " on, deleting a "
                       "download there releases its file within seconds, "
                       "without a scan. Map the folder into the container "
                       "first; read-only is enough, and Remuxarr never "
                       "changes anything in it. On Unraid both containers "
                       "have to use /mnt/user: a deletion made through "
                       "/mnt/cache or a disk is not seen. On an ordinary "
                       "disk this can stay empty.",
    },
    {
        "key":         "prefer_mp4_container",
        "group":       "Library",
        "label":       "Prefer MP4 Container",
        "type":        "boolean",
        "description": "Remux to .mp4 when every track kept is compatible. "
                       "A file that keeps an incompatible track (DTS, PGS subs, etc.) "
                       "stays in its container, and so does a Matroska whose chapters set the order it plays in "
                       "(ordered chapters), as an MP4 plays straight through. "
                       "An MP4 keeps a Matroska's chapters as one flat list, each "
                       "chapter named in the first language you keep where it has "
                       "several, and its show, season, episode, title and release "
                       "date, but not chapter editions after the first, nested "
                       "chapters, its other tags (see "
                       + mark("Tags an MP4 Can't Hold") + "), "
                       "fonts and other attachments besides a cover (see "
                       + mark("Remove Cover Art") + "), or a "
                       "language's region (en-GB becomes English). It keeps "
                       "which audio track is the default, though Plex ignores "
                       "that and usually starts on the first. "
                       "With " + mark("Keep Removed Tracks") + " on, reverting "
                       "the conversion gives the Matroska all of them back.",
    },
    {
        "key":         "convert_dolby_vision_to_mp4",
        "group":       "Library",
        "label":       "Convert Dolby Vision Files to MP4",
        "type":        "boolean",
        "description": "Also convert files with Dolby Vision video when "
                       + mark("Prefer MP4 Container") + " would convert them. "
                       "Off, they keep their "
                       "container, and anything else planned for them, such as "
                       "removing a track, still happens. A converted file keeps "
                       "what marks it as Dolby Vision, and Profile 5 is written "
                       "as dvh1, the form Apple asks for, but whether a player "
                       "shows Dolby Vision from an MP4 depends on the player. "
                       "Profile 5 has no HDR10 picture underneath, so a player "
                       "that does not recognise it shows green and purple; other "
                       "profiles fall back to their HDR10, HLG or SDR picture. "
                       "Has no effect while " + mark("Prefer MP4 Container")
                       + " is off.",
    },
    {
        "key":     "mp4_lost_tag_handling",
        "group":   "Library",
        "label":   "Tags an MP4 Can't Hold",
        "type":    "select",
        "options": [
            {"value": "leave_file",     "label": "Leave the file as it is"},
            {"value": "drop_tags",      "label": "Convert to MP4 and drop them"},
            {"value": "keep_container", "label": "Keep its container, still remove tracks"},
        ],
        "description": "What to do with a file " + mark("Prefer MP4 Container")
                       + " would convert when an MP4 cannot hold some of its own tags, "
                       "such as an IMDB or TMDB ID in a Matroska: FFmpeg writes "
                       "only a fixed list of tags into an MP4. Leave the file as "
                       "it is: nothing is done to it, and History says which "
                       "tags kept it. Convert to MP4 and drop them: the job "
                       "drops exactly those tags, and is refused as before if "
                       "anything else would be lost; with "
                       + mark("Keep Removed Tracks") + " on, "
                       "reverting it gives a Matroska its tags back. Keep its "
                       "container: it stays as it is, a Matroska for one, and "
                       "anything else planned for it, such as removing a "
                       "track, still happens. A file that is already an MP4 "
                       "keeps its tags, the content rating and cast of an "
                       "iTunes-tagged one included, and is left as it is, "
                       "whatever this says, when rewriting it would lose any. "
                       "Has no effect while "
                       + mark("Prefer MP4 Container") + " is off.",
    },
    {
        "key":         "remove_cover_art",
        "group":       "Library",
        "label":       "Remove Cover Art",
        "type":        "boolean",
        "description": "Remove the cover image embedded in a video file. Some "
                       "players, Plex on Fire TV among those reported, "
                       "transcode a video that has one instead of playing it "
                       "directly, and most media servers fetch their own "
                       "artwork. That includes a cover another tool turned "
                       "into a second video track. A cover alone is enough "
                       "for a file to be processed. Fonts and other "
                       "attachments stay, and so does the cover of a file "
                       "with no video. Turn this off "
                       "if you use embedded covers, as a Plex library set to "
                       "take its posters from MP4 files does. With "
                       + mark("Keep Removed Tracks")
                       + " on, reverting a file gives it its cover back.",
    },
    {
        "key":         "add_faststart_to_mp4",
        "group":       "Library",
        "label":       "Add Fast Start to MP4 Files",
        "type":        "boolean",
        "description": "Detect MP4 files whose moov atom is not at the front "
                       "of the file (i.e. not web-optimised) and rewrite them "
                       "with -movflags +faststart. This lets Plex and other "
                       "players begin streaming before the full file downloads. "
                       "Files converted from MKV, and existing MP4s that are "
                       "already optimised, also get fast start applied or "
                       "preserved on any remux. Turning this off suppresses "
                       "-movflags +faststart everywhere, including MKV-to-MP4 "
                       "conversions and AC3 Forge — note that an MP4 which is "
                       "already fast-start will lose it the next time the file "
                       "is remuxed for any reason.",
    },
    # ── Metadata ───────────────────────────────────────────────────────────
    {
        # Storage key is the original, unsuffixed one while the label says
        # Subtitle. Deliberate: renaming the key would reset every existing
        # install to always_leave, and on the subtitle side always_leave
        # drops the track rather than merely leaving its tag alone.
        "key":     "fix_undefined_language",
        "group":   "Metadata",
        "label":   "Fix Undefined Subtitle Language Tags",
        "type":    "select",
        "options": [
            {
                "value": "always_fix",
                "label": "Always fix (tag with the primary language below)",
            },
            {
                "value": "always_ask",
                "label": "Always ask (flag for review)",
            },
            {
                "value": "always_leave",
                "label": "Always leave (do nothing)",
            },
        ],
        "description": "What to do with SUBTITLE tracks whose language is "
                       "undefined (und). Always Fix tags the track with "
                       + mark("Primary Language") + " when it is the file's "
                       "only untagged subtitle, and sends untagged subtitles to "
                       "Subtitle Language Review when there are more than "
                       "one. Always Ask sends every untagged subtitle there, "
                       "without touching the file until resolved. Always "
                       "Leave keeps them untagged. A subtitle a job "
                       "extracts to a file beside the video is tagged or "
                       "asked about as well, as its language becomes part "
                       "of that file's name. An untagged "
                       "subtitle is removed for having no language only by "
                       + mark("Remove Undefined Subtitles") + ", whichever is "
                       "chosen here; one that Always Fix tags is "
                       "kept or removed by " + mark("Keep Subtitle Languages")
                       + ", like any "
                       "tagged track, and so is one answered in Subtitle "
                       "Language Review: one already extracted to a file "
                       "beside the video is deleted when answered in a "
                       "language that list does not keep. Audio "
                       "is controlled separately by "
                       + mark("Fix Undefined Audio Language Tags") + ".",
    },
    {
        "key":     "fix_undefined_language_audio",
        "group":   "Metadata",
        "label":   "Fix Undefined Audio Language Tags",
        "type":    "select",
        "options": [
            {
                "value": "always_fix",
                "label": "Always fix (tag with the primary language below)",
            },
            {
                "value": "always_ask",
                "label": "Always ask (flag for review)",
            },
            {
                "value": "always_leave",
                "label": "Always leave (do nothing)",
            },
        ],
        "description": "What to do with AUDIO tracks whose language is "
                       "undefined (und). Always Fix tags the track with "
                       + mark("Primary Language") + " when it is the file's "
                       "only untagged audio track and the film or series was "
                       "made in that language, as Sonarr or Radarr records "
                       "it, or the original language is not known. "
                       "Otherwise it sends the untagged tracks to Audio "
                       "Language Review. Always Ask sends every untagged "
                       "audio track there, without touching the file until "
                       "resolved. Always "
                       "Leave keeps them untagged. An undefined audio track "
                       "is removed for having no language only by "
                       + mark("Remove Undefined Audio") + ", whichever is "
                       "chosen here. A track answered in Audio "
                       "Language Review counts as tagged with the answer, "
                       "and is kept or removed by " + mark("Keep Audio Languages")
                       + ", like "
                       "any tagged track. Video tracks are "
                       "never affected.",
    },
    {
        "key":         "undefined_language_value",
        "group":       "Metadata",
        "label":       "Primary Language",
        "type":        "string",
        "choices":     _LANGUAGE_CHOICES,
        "description": "The language to give undefined tracks, picked by "
                       "name or code. Its three-letter code (eng, fre, jpn) "
                       "is what gets written into the file.",
    },
    # ── Audio ──────────────────────────────────────────────────────────────
    {
        "key":         "keep_audio_languages",
        "group":       "Audio",
        "label":       "Keep Audio Languages",
        "type":        "string_list",
        "placeholder": "eng",
        "choices":     _KEEP_LIST_CHOICES,
        "description": "Language codes (e.g. eng, fre, jpn). Two-letter codes (en) and "
                       "either three-letter form (deu or ger) are accepted, "
                       "saved as the ISO 639-2/B form (eng, ger), and match "
                       "tracks tagged with any of them. A code with a region "
                       "or script (es-419, pt-BR, zh-Hans) keeps only tracks "
                       "a Matroska file tags with it, or with a narrower tag "
                       "under it (zh-Hant-TW under zh-Hant): es-419 keeps Latin "
                       "American Spanish and not Spain's, where spa keeps both. "
                       "When none of a file's audio is in the list, such a code "
                       "keeps the audio in its language from anywhere: en-GB "
                       "keeps American English rather than only a German dub. "
                       "Audio in other languages will be removed.",
    },
    {
        "key":         "keep_default_audio",
        "group":       "Audio",
        "label":       "Always Keep Default Audio Track",
        "type":        "boolean",
        "description": "Retain the default-flagged audio track as a safety net "
                       "when no preferred-language track exists — prevents "
                       "accidentally removing the only audio from a file. Has "
                       "no effect when a preferred-language track is present.",
    },
    {
        "key":     "original_language_audio",
        "group":   "Audio",
        "label":   "Original Language Audio",
        "type":    "select",
        "options": [
            {"value": "off", "label": "Off"},
            {"value": "keep_both",
             "label": "Keep both (the original language and Keep Audio Languages)"},
            {"value": "original_only",
             "label": "Keep original only (when the file has a track in it)"},
        ],
        "description": "Keep the audio in the language the film or series "
                       "was made in, as Sonarr or Radarr records it, even when "
                       "it is not in " + mark("Keep Audio Languages")
                       + ". Keep both keeps it "
                       "as well as those languages, and a default-flagged dub "
                       "is then not kept just because none of them is there. "
                       "Keep original only keeps just the original language "
                       "when the file has a track in it, and "
                       + mark("Keep Audio Languages") + " otherwise. Needs "
                       "the Sonarr or Radarr integration: an import brings the original language "
                       "with it, and Re-check Scanned Files or Force Full "
                       "Rescan looks it up for files already in your library. "
                       "Routine scans do not ask, and a file whose original "
                       "language is not known keeps what "
                       + mark("Keep Audio Languages") + " keeps.",
    },
    {
        "key":     "remove_undefined_audio",
        "group":   "Audio",
        "label":   "Remove Undefined Audio",
        "type":    "select",
        "options": [
            {"value": "never", "label": "Never"},
            {"value": "any_kept", "label": "With any language you keep"},
            {"value": "every_kept", "label": "With every language you keep"},
        ],
        "description": "Remove the audio tracks whose language is undefined "
                       "(und) from a file that has audio you keep. Any "
                       "language: a track in one of "
                       + mark("Keep Audio Languages") + " is enough. Every "
                       "language: the file must have a track in each, which "
                       "is safer when you keep more than one, as the "
                       "undefined track may be in the one that is missing. "
                       "With " + mark("Original Language Audio") + " on, "
                       "every language includes the original, which is the "
                       "only one needed under Keep original only, so nothing "
                       "is removed while that is missing or not known. A "
                       "commentary or an audio description, recognised by the "
                       "track's name, does not count as a language being "
                       "present. A file with none of these languages keeps "
                       "its undefined audio. This comes before "
                       + mark("Fix Undefined Audio Language Tags") + ", which "
                       "then tags or asks about only what is left.",
    },
    # ── Subtitles ──────────────────────────────────────────────────────────
    {
        "key":         "keep_subtitle_languages",
        "group":       "Subtitles",
        "label":       "Keep Subtitle Languages",
        "type":        "string_list",
        "placeholder": "eng",
        "choices":     _KEEP_LIST_CHOICES,
        "description": "Language codes (e.g. eng, fre, jpn). Two-letter codes (en) and "
                       "either three-letter form (deu or ger) are accepted, "
                       "saved as the ISO 639-2/B form (eng, ger), and match "
                       "tracks tagged with any of them. A code with a region "
                       "or script (es-419, pt-BR, zh-Hans) keeps only tracks "
                       "a Matroska file tags with it, or with a narrower tag "
                       "under it (zh-Hant-TW under zh-Hant): es-419 keeps Latin "
                       "American Spanish and not Spain's, where spa keeps both. "
                       "Subtitles in other languages will be removed.",
    },
    {
        "key":         "keep_forced_subtitles",
        "group":       "Subtitles",
        "label":       "Always Keep Forced Subtitles",
        "type":        "boolean",
        "description": "Retain forced subtitle tracks regardless of language.",
    },
    {
        "key":     "remove_undefined_subtitles",
        "group":   "Subtitles",
        "label":   "Remove Undefined Subtitles",
        "type":    "select",
        "options": [
            {"value": "never", "label": "Never"},
            {"value": "any_kept", "label": "With any language you keep"},
            {"value": "every_kept", "label": "With every language you keep"},
        ],
        "description": "Remove the subtitle tracks whose language is "
                       "undefined (und) from a file that has subtitles you "
                       "keep. Any language: a track in one of "
                       + mark("Keep Subtitle Languages") + " is enough. Every "
                       "language: the file must have a track in each, which "
                       "is safer when you keep more than one, as the "
                       "undefined track may be in the one that is missing. A "
                       "forced subtitle does not count as a language being "
                       "present, as it often covers only signs, and an "
                       "undefined forced one stays while "
                       + mark("Always Keep Forced Subtitles") + " is on. Only "
                       "tracks in the video file count, and only those are "
                       "removed, not subtitle files beside it. This comes before "
                       + mark("Fix Undefined Subtitle Language Tags")
                       + ", which then tags or asks about only what is left.",
    },
    {
        "key":         "extract_text_subtitles_to_srt",
        "group":       "Subtitles",
        "label":       "Extract Subtitles to External SRT",
        "type":        "boolean",
        "description": "Extract kept text-based subtitle tracks (SubRip, "
                       "mov_text, ASS/SSA) to an external .srt file next to "
                       "the media (e.g. Movie.en.srt, Movie.en.forced.srt) "
                       "and remove them from the file — improves Plex direct "
                       "play compatibility. Kept image-based subtitles (PGS, "
                       "VOBSUB, DVD/DVB) can't be converted — see "
                       + mark("Image-Based Subtitle Handling")
                       + " for how that's resolved.",
    },
    {
        "key":     "existing_srt_handling",
        "group":   "Subtitles",
        "label":   "Existing Subtitle Files",
        "type":    "select",
        "options": [
            {
                "value": "keep_both",
                "label": "Keep both (save the extracted one as Movie.2.en.srt)",
            },
            {
                "value": "replace",
                "label": "Replace (the extracted one overwrites the existing file)",
            },
            {
                "value": "embedded_first",
                "label": "Embedded first (the extracted one takes the name, the existing file moves to Movie.2.en.srt)",
            },
        ],
        "description": "What to do when extracting a subtitle would use a "
                       "name that already holds a file, such as one Bazarr "
                       "downloaded. Replace cannot be undone: a revert puts "
                       "the subtitle back inside the video but cannot bring "
                       "back the file it replaced. With Embedded first, a "
                       "revert removes the extracted file but leaves the "
                       "earlier one under its new number; rename it back if "
                       "you want it at its original name. Set language in "
                       "Subtitle Language Review renames an extracted "
                       "subtitle it keeps by the same rule, except that it never "
                       "replaces a file: under Replace it takes the next "
                       "free number, as under Keep both.",
    },
    {
        "key":     "image_subtitle_handling",
        "group":   "Subtitles",
        "label":   "Image-Based Subtitle Handling",
        "type":    "select",
        "options": [
            {
                "value": "always_ask",
                "label": "Always ask (flag for manual review)",
            },
            {
                "value": "always_keep",
                "label": "Always keep (leave embedded)",
            },
            {
                "value": "always_remove",
                "label": "Always remove (drop the track)",
            },
        ],
        "description": "What to do with a kept image-based subtitle track "
                       "(PGS, VOBSUB, DVD/DVB) when "
                       + mark("Extract Subtitles to External SRT") + " is "
                       "on and it can't be converted to SRT.",
    },
    {
        "key":     "font_attachment_handling",
        "group":   "Subtitles",
        "label":   "Embedded Font Handling",
        "type":    "select",
        "options": [
            {
                "value": "always_ask",
                "label": "Always ask (flag for manual review)",
            },
            {
                "value": "always_keep",
                "label": "Always keep (stay in MKV, keep styled subtitles)",
            },
            {
                "value": "always_remove",
                "label": "Always remove (extract to SRT, lose the styling)",
            },
        ],
        "description": "What to do with a file that carries embedded fonts "
                       "while " + mark("Extract Subtitles to External SRT")
                       + " is on. The "
                       "file's styled subtitles reference the fonts by name, "
                       "and extracting them flattens ASS subtitles to SRT — "
                       "losing the positioning that places text over signs "
                       "in the picture. Only Matroska can hold the fonts, so "
                       "they are lost too if the file then converts to MP4. "
                       "Always Keep leaves those tracks embedded, which keeps "
                       "the file as MKV; unwanted audio tracks are still "
                       "removed. With extraction off the tracks stay "
                       "embedded anyway, and nothing is asked.",
    },
    # ── Recycle Bin ────────────────────────────────────────────────────────
    {
        "key":         "revert_enabled",
        "group":       "Recycle Bin",
        "label":       "Keep Removed Tracks",
        "type":        "boolean",
        "description": "Store the audio and subtitle tracks a job removes, so "
                       "files can be put back the way they were. Only the "
                       "removed tracks are kept, never the video, so this is "
                       "normally a small fraction of each file. Requires the "
                       "/recycle volume to be mounted — without it this stays "
                       "off and the Recycle Bin page says so. Off by default: "
                       "an existing install should not start filling a volume "
                       "nobody has sized.",
    },
    {
        "key":         "revert_retention_days",
        "group":       "Recycle Bin",
        "label":       "Keep For (Days)",
        "type":        "integer",
        "min":         0,
        "description": "Discard stored tracks older than this. 0 disables the "
                       "age limit entirely — it does NOT mean discard "
                       "immediately. Both this and the size limit apply; age "
                       "is checked first.",
    },
    {
        "key":         "revert_retention_max_gb",
        "group":       "Recycle Bin",
        "label":       "Maximum Size (GB)",
        "type":        "integer",
        "min":         0,
        "description": "Discard the oldest stored tracks once the recycle bin "
                       "exceeds this size. 0 disables the size limit. Both "
                       "limits exist because either alone fails a common case: "
                       "an age-only window has no ceiling during a large "
                       "library sweep, and a size-only cap keeps one stale "
                       "entry forever on a quiet library.",
    },
    {
        "key":         "revert_require_point",
        "group":       "Recycle Bin",
        "label":       "Fail Jobs That Cannot Be Reverted",
        "type":        "boolean",
        "description": "When the recycle bin cannot store a job's removed "
                       "tracks — volume missing, disk full — fail the job and "
                       "leave the file untouched rather than processing it "
                       "with no way back. Off by default, deliberately: this "
                       "reads as the safe choice, but a missing volume then "
                       "fails every job, one that removes nothing included, "
                       "and a full disk every job with something to store. An "
                       "FLV that would lose a track fails as well, every time, "
                       "as Remuxarr cannot write an FLV back.",
    },
    # ── Worker ─────────────────────────────────────────────────────────────
    {
        "key":         "max_concurrent_jobs",
        "group":       "Worker",
        "label":       "Concurrent Jobs",
        "type":        "integer",
        # The worker runs at least one job whatever is stored (max(1, ...)),
        # so anything lower only made the field disagree with the app.
        "min":         1,
        "description": "Maximum number of files that can be processed "
                       "simultaneously. Increasing this speeds up large queues "
                       "if your CPU and storage can keep up. Changes take "
                       "effect immediately without a restart.",
    },
    {
        "key":         "auto_start_jobs",
        "group":       "Worker",
        "label":       "Auto-Start Processing",
        "type":        "boolean",
        "description": "When enabled (default), files are processed as soon "
                       "as they are queued, by a scan or by a Sonarr or "
                       "Radarr import. When disabled, processing pauses and "
                       "files wait in the queue until you press Resume, "
                       "which processes the queue and then pauses again. "
                       "Enabling it does not resume a paused queue; press "
                       "Resume.",
    },
    {
        "key":         "job_timeout_minutes",
        "group":       "Worker",
        "label":       "Job Timeout (minutes)",
        "type":        "integer",
        # 0 turns the limit off. Below it, every job, Forge run and revert
        # was stopped at once, "timed out after -5 minute(s)".
        "min":         0,
        "description": "Maximum time in minutes a single FFmpeg job may run "
                       "before it is killed and marked as failed. Protects the "
                       "queue from stalling if FFmpeg hangs on a corrupt or "
                       "unusual file. Also applies to AC3 Forge runs and to "
                       "recycle bin reverts. Set to 0 to disable the timeout "
                       "entirely. "
                       "Default: 120 (2 hours), which comfortably covers any "
                       "legitimate 4K file.",
    },
    {
        "key":         "dry_run_mode",
        "group":       "Worker",
        "label":       "Dry Run Mode",
        "type":        "boolean",
        "description": "Show what a job would do to each file, in the Dry "
                       "Run tab, without changing any of them. Turning this "
                       "off starts nothing by itself: the previews stay "
                       "previews, and the next scan queues those files for "
                       "real. AC3 Forge and reverting a file are not covered: "
                       "you start those yourself, and they change the file "
                       "with this on too.",
    },
    # ── Sonarr ─────────────────────────────────────────────────────────────
    {
        "key":         "sonarr_enabled",
        "group":       "Sonarr",
        "label":       "Enable Sonarr Integration",
        "type":        "boolean",
        "description": "Calls Sonarr's RescanSeries after each job completes, "
                       "so Sonarr re-discovers the file at its new path or "
                       "extension. A file found by a scan rather than sent "
                       "by Sonarr is matched to its series by the folder it "
                       "is in, so " + mark("Sonarr's Container Path") + " and "
                       + mark("Remuxarr's Container Path for TV") + " must be right "
                       "for scanned files too. Incoming webhooks are "
                       "accepted whatever this is set to, and use those two "
                       "paths — to stop Remuxarr acting on them, remove the "
                       "webhook in Sonarr itself. To send imports here, turn "
                       "this on and press Add Webhook. To do it by hand, add "
                       "a Webhook in Sonarr → Settings → Connect "
                       "with the URL http://<this server>:<port>"
                       "/api/webhooks/sonarr and On File Import, On File "
                       "Upgrade and On Rename ticked.",
    },
    {
        "key":         "sonarr_url",
        "group":       "Sonarr",
        "label":       "Sonarr URL",
        "type":        "string",
        "placeholder": "http://sonarr:8989",
        "description": "Base URL of your Sonarr instance (no trailing slash).",
    },
    {
        "key":         "sonarr_api_key",
        "group":       "Sonarr",
        "label":       "Sonarr API Key",
        "type":        "string",
        "sensitive":   True,
        "placeholder": "your-api-key-here",
        "description": "Found in Sonarr → Settings → General → Security → API Key.",
    },
    # The two path settings are one folder as each container names it. They
    # were "Path Prefix (Remote)" and "(Local)", which needed the reader to
    # know which side was remote, and the placeholders, /media and
    # /media/tv, read as a folder and its own subfolder. They are worded in
    # Unraid's term, Container Path, with a worked example; the keys are
    # unchanged, so saved values stay where they are. The Remuxarr labels
    # name their library because a label is also the field's accessible
    # name, and two fields on one page called "Remuxarr's Container Path"
    # could not be told apart. test_settings_schema.py checks the example
    # against the translation itself.
    {
        "key":         "sonarr_path_prefix_remote",
        "group":       "Sonarr",
        "label":       "Sonarr's Container Path",
        "type":        "string",
        "placeholder": "/tv",
        "description": "Where Sonarr finds your TV folder: the Container Path "
                       "mapped into Sonarr's container, usually Sonarr's root "
                       "folder. Leave this and "
                       + mark("Remuxarr's Container Path for TV") + " blank if Sonarr "
                       "and Remuxarr use the same path.",
    },
    {
        "key":         "sonarr_path_prefix_local",
        "group":       "Sonarr",
        "label":       "Remuxarr's Container Path for TV",
        "type":        "string",
        "placeholder": "/media/tv",
        "description": "Where Remuxarr finds that same folder. For example, if "
                       "Sonarr calls a file /tv/Show/S01E01.mkv and Remuxarr "
                       "calls it /media/tv/Show/S01E01.mkv, enter /tv in "
                       + mark("Sonarr's Container Path") + " and /media/tv here. Fill in both or neither.",
    },
    # ── Radarr ─────────────────────────────────────────────────────────────
    {
        "key":         "radarr_enabled",
        "group":       "Radarr",
        "label":       "Enable Radarr Integration",
        "type":        "boolean",
        "description": "Calls Radarr's RescanMovie after each job completes, "
                       "so Radarr re-discovers the file at its new path or "
                       "extension. A file found by a scan rather than sent "
                       "by Radarr is matched to its movie by the folder it "
                       "is in, so " + mark("Radarr's Container Path") + " and "
                       + mark("Remuxarr's Container Path for Movies") + " must be right "
                       "for scanned files too. Incoming webhooks are "
                       "accepted whatever this is set to, and use those two "
                       "paths — to stop Remuxarr acting on them, remove the "
                       "webhook in Radarr itself. To send imports here, turn "
                       "this on and press Add Webhook. To do it by hand, add "
                       "a Webhook in Radarr → Settings → Connect "
                       "with the URL http://<this server>:<port>"
                       "/api/webhooks/radarr and On File Import, On File "
                       "Upgrade and On Rename ticked.",
    },
    {
        "key":         "radarr_url",
        "group":       "Radarr",
        "label":       "Radarr URL",
        "type":        "string",
        "placeholder": "http://radarr:7878",
        "description": "Base URL of your Radarr instance (no trailing slash).",
    },
    {
        "key":         "radarr_api_key",
        "group":       "Radarr",
        "label":       "Radarr API Key",
        "type":        "string",
        "sensitive":   True,
        "placeholder": "your-api-key-here",
        "description": "Found in Radarr → Settings → General → Security → API Key.",
    },
    # Worded as Sonarr's pair is; see the note there.
    {
        "key":         "radarr_path_prefix_remote",
        "group":       "Radarr",
        "label":       "Radarr's Container Path",
        "type":        "string",
        "placeholder": "/movies",
        "description": "Where Radarr finds your movies folder: the Container "
                       "Path mapped into Radarr's container, usually Radarr's "
                       "root folder. Leave this and "
                       + mark("Remuxarr's Container Path for Movies") + " blank if "
                       "Radarr and Remuxarr use the same path.",
    },
    {
        "key":         "radarr_path_prefix_local",
        "group":       "Radarr",
        "label":       "Remuxarr's Container Path for Movies",
        "type":        "string",
        "placeholder": "/media/movies",
        "description": "Where Remuxarr finds that same folder. For example, if "
                       "Radarr calls a file /movies/Film (2024)/Film.mkv and "
                       "Remuxarr calls it /media/movies/Film (2024)/Film.mkv, "
                       "enter /movies in " + mark("Radarr's Container Path")
                       + " and /media/movies here. Fill in "
                       "both or neither.",
    },
    # ── Plex ───────────────────────────────────────────────────────────────
    {
        "key":         "plex_enabled",
        "group":       "Plex",
        "label":       "Enable Plex Notifications",
        "type":        "boolean",
        "description": "When enabled, Remuxarr notifies Plex directly after "
                       "every successful job with a lightweight, path-scoped "
                       "library refresh — confirmed via testing to reliably "
                       "pick up most changes on its own, including files "
                       "Plex already had indexed. This is independent of "
                       "Sonarr/Radarr — if you remove Plex's own connection "
                       "inside Sonarr/Radarr, enable this so Plex still gets "
                       "notified. For the rare cases this refresh doesn't "
                       "catch, see " + mark("Enable Analyze Backlog") + ", in a "
                       "section of its own that shows while this is on — most "
                       "installs won't need it.",
    },
    {
        "key":         "plex_url",
        "group":       "Plex",
        "label":       "Plex URL",
        "type":        "string",
        "placeholder": "http://plex:32400",
        "description": "Base URL of your Plex Media Server (no trailing slash).",
    },
    {
        "key":         "plex_token",
        "group":       "Plex",
        "label":       "Plex Token",
        "type":        "string",
        "sensitive":   True,
        "placeholder": "your-plex-token-here",
        "description": "Your Plex authentication token (X-Plex-Token). "
                       "Search 'Finding an authentication token' on Plex's "
                       "support site for instructions on retrieving yours.",
    },
    {
        "key":     "plex_path_mappings",
        "group":   "Plex",
        "label":   "Plex Path Mappings",
        "type":    "string_list",
        "placeholder": "/media/tv=/data/tv",
        "description": "Maps each Remuxarr scan path to the equivalent path "
                       "inside the Plex container, formatted as "
                       "local_path=plex_path — e.g. /media/movies=/Media/Movies "
                       "and /media/tv=/Media/TV. One entry per scan path. "
                       "Required for Plex notifications to work — without a "
                       "matching mapping, notifications for that path are "
                       "skipped.",
    },
    # ── Plex Analyze Backlog ─────────────────────────────────────────────────
    # Split out from the main Plex section deliberately — this is an opt-in
    # safety net, not part of everyday operation. Direct testing across a
    # 1,300-item backlog showed the refresh above (combined with Plex's own
    # scheduled maintenance) already catches the overwhelming majority of
    # reprocessed files on its own; this only exists for the rare remainder.
    {
        "key":         "plex_analyze_backlog_enabled",
        "group":       "Plex Analyze Backlog",
        "label":       "Enable Analyze Backlog",
        "type":        "boolean",
        "description": "Off by default. When enabled, reprocessed files "
                       "(RE-PROCESS, retry, or a file replaced in place) are "
                       "queued and, during the window set by "
                       + mark("Analyze Window Start") + " and "
                       + mark("Analyze Window End") + ", checked against "
                       "Plex's current data — if Plex hasn't already picked "
                       "up the change on its own, an explicit re-analyze is "
                       "sent to force it. Most installs won't need this: the "
                       "refresh " + mark("Enable Plex Notifications") + " sends "
                       "already handles the vast "
                       "majority of cases. Worth turning on temporarily "
                       "during a large backfill, or if you notice specific "
                       "files sitting with stale Plex metadata longer than "
                       "expected.",
    },
    {
        "key":         "plex_analyze_window_start",
        "group":       "Plex Analyze Backlog",
        "label":       "Analyze Window Start",
        "type":        "string",
        "placeholder": "02:00",
        "description": "24-hour HH:MM time. Only relevant while "
                       + mark("Enable Analyze Backlog") + " is on. This avoids bursting hundreds of "
                       "Plex API calls at once during a large backfill — the "
                       "queue only drains between this start time and "
                       + mark("Analyze Window End") + ".",
    },
    {
        "key":         "plex_analyze_window_end",
        "group":       "Plex Analyze Backlog",
        "label":       "Analyze Window End",
        "type":        "string",
        "placeholder": "06:00",
        "description": "End of the window that "
                       + mark("Analyze Window Start") + " opens. If this is "
                       "earlier than "
                       "the start time (e.g. start 22:00, end 02:00), the "
                       "window is treated as spanning midnight.",
    },
    # ── Email ──────────────────────────────────────────────────────────────
    {
        "key":         "email_enabled",
        "group":       "Email",
        "label":       "Enable Email Notifications",
        "type":        "boolean",
        "description": "Send an email when a job fails. Protected against "
                       "configuration mistakes that cause every file to "
                       "fail: after several consecutive failures (see "
                       + mark("Consecutive Failure Threshold") + "), one combined warning email is "
                       "sent and notifications pause automatically until "
                       "a job succeeds — so a bad config can never flood "
                       "this inbox.",
    },
    {
        "key":         "email_smtp_host",
        "group":       "Email",
        "label":       "SMTP Host",
        "type":        "string",
        "placeholder": "smtp.gmail.com",
        "description": "Hostname of your outgoing mail server.",
    },
    {
        "key":         "email_smtp_port",
        "group":       "Email",
        "label":       "SMTP Port",
        "type":        "integer",
        # 0, not 1: a field cleared on the Settings page falls back to its
        # minimum, and 0 is read as the default port (email_notify._send),
        # where 1 would be used as port 1.
        "min":         0,
        "description": "Common values: 587 (STARTTLS), 465 (SSL), 25 (none, rare).",
    },
    {
        "key":     "email_encryption",
        "group":   "Email",
        "label":   "Encryption",
        "type":    "select",
        "options": [
            {"value": "starttls", "label": "STARTTLS (recommended)"},
            {"value": "ssl",      "label": "SSL/TLS"},
            {"value": "none",     "label": "None"},
        ],
        "description": "Most providers (Gmail, Outlook, etc.) use STARTTLS "
                       "on port 587.",
    },
    {
        "key":         "email_username",
        "group":       "Email",
        "label":       "SMTP Username",
        "type":        "string",
        "placeholder": "you@example.com",
        "description": "Leave blank if your SMTP server doesn't require authentication.",
    },
    {
        "key":         "email_password",
        "group":       "Email",
        "label":       "SMTP Password",
        "type":        "string",
        "sensitive":   True,
        "placeholder": "your-password-or-app-password",
        "description": "Many providers (Gmail included) require an "
                       "app-specific password rather than your normal "
                       "account password when sending via SMTP.",
    },
    {
        "key":         "email_from",
        "group":       "Email",
        "label":       "From Address",
        "type":        "string",
        "placeholder": "remuxarr@example.com",
        "description": "Defaults to " + mark("SMTP Username")
                       + " if left blank.",
    },
    {
        "key":   "email_recipients",
        "group": "Email",
        "label": "Recipients",
        "type":  "string_list",
        "placeholder": "you@example.com",
        "description": "One or more email addresses to notify on failure.",
    },
    {
        "key":         "email_failure_threshold",
        "group":       "Email",
        "label":       "Consecutive Failure Threshold",
        "type":        "integer",
        # 0 or below acted exactly as 1: the first failure sent the combined
        # warning and individual emails paused.
        "min":         1,
        "description": "After this many consecutive job failures, one "
                       "combined warning email is sent and individual "
                       "failure emails pause automatically — protecting "
                       "against a configuration mistake flooding this "
                       "inbox with hundreds of near-identical emails. "
                       "Notifications resume automatically the next time "
                       "a job succeeds.",
    },
]


# ── Settings a routine scan does not re-apply ─────────────────────────────────
#
# A routine scan skips a file whose size and mtime have not changed, so a
# change to one of these reaches only jobs still waiting (the worker
# re-decides at pickup, worker._load_job_data) and files scanned afterwards.
# A file seen before, skipped, processed or held in Review, keeps the result
# it had until a scan that decides every file again. Nothing said so except
# the Force Full Rescan card, so a changed language list appeared to do
# nothing to the library.
#
# The note names Re-check Scanned Files, which decides them from their stored
# tracks. It named Force Full Rescan, from before the re-check existed, which
# probes every file and applies a setting no differently: with one setting
# changed at a time, both planned the same for every file of the test library
# they were tried on.
#
# These are the settings analyze_file reads (PROFILE_SETTINGS), less
# existing_srt_handling: that one only names the subtitles a job extracts,
# so changing it can make no unchanged file need work, and a rescan would
# apply nothing. test_settings_schema.py derives the list from decision.py
# and fails when they disagree. Each also carries "rescan": True, which is
# how the Settings page knows a save of it should offer to re-check files
# already scanned.
RESCAN_NOTE = (
    " A change reaches files waiting in the queue and any scanned from now "
    "on. Files scanned before, including ones held in Review, keep their "
    "result until you run Re-check Scanned Files (Settings, Maintenance & "
    "Logs)."
)

_SCHEMA_BY_KEY = {entry["key"]: entry for entry in SETTINGS_SCHEMA}

# The type of the settings with no schema entry, from their defaults.
_DEFAULT_KINDS = {
    key: ("boolean" if isinstance(default, bool)
          else "integer" if isinstance(default, int)
          else "string_list" if isinstance(default, list)
          else "string")
    for key, default in DEFAULT_APP_SETTINGS.items()
    if key not in _SCHEMA_BY_KEY
}

APPLIES_ON_RESCAN = PROFILE_SETTINGS - {"existing_srt_handling"}

# And the ones a setting profile can change, for a page that edits profiles to
# know them by. There is none yet.
for _entry in SETTINGS_SCHEMA:
    if _entry["key"] in APPLIES_ON_RESCAN:
        _entry["description"] += RESCAN_NOTE
        _entry["rescan"] = True
    if _entry["key"] in PROFILE_SETTINGS:
        _entry["profile"] = True
