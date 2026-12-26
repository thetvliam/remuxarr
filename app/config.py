from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path


class Settings(BaseSettings):
    APP_NAME: str = "Remuxarr"
    DEBUG: bool = False

    # Server
    # HOST/PORT deliberately absent. They existed here and nothing read them:
    # the container runs uvicorn with the address on the command line, and
    # docker-compose maps the port. A settings field nobody consumes reads as
    # a supported override, so changing REMUXARR_PORT looked like it should
    # work and silently did nothing.

    # Database — lives in /config so it survives container restarts
    DATABASE_PATH: str = "/config/remuxarr.db"

    # FFmpeg binaries (already on PATH inside the container)
    FFMPEG_PATH: str = "ffmpeg"
    FFPROBE_PATH: str = "ffprobe"

    # MKVToolNix binaries (on PATH inside the container, pinned in the
    # Dockerfile): mkvmerge, and mkvextract to read a file's chapters and
    # tags. A job keeping a file Matroska uses them when mkvmerge keeps more
    # of it (app/core/ffmpeg.py, plan_mkvmerge); without them every job uses
    # FFmpeg. mkvpropedit writes back what FFmpeg changed of a reverted
    # Matroska file (mkvtoolnix.write_matroska_record); without it a revert
    # keeps what FFmpeg wrote.
    MKVMERGE_PATH: str = "mkvmerge"
    MKVEXTRACT_PATH: str = "mkvextract"
    MKVPROPEDIT_PATH: str = "mkvpropedit"

    # Worker
    # Note: worker concurrency (max concurrent jobs) is deliberately NOT
    # here — it's a runtime setting, read exclusively from the
    # database-backed app settings (Settings > Worker in the web UI, see
    # app/database/session.py), not an environment variable. A
    # MAX_CONCURRENT_JOBS field used to live here but was never actually
    # read by anything — confirmed via a full codebase search before
    # removing it.
    TEMP_DIR: str = "/tmp/remuxarr"

    # Recycle bin — where revert sidecars live. A dedicated volume rather
    # than TEMP_DIR (wiped on restart, so it cannot hold a retention window)
    # and rather than a path next to the media (a sidecar sitting in the
    # library is one MEDIA_EXTENSIONS change away from being scanned and
    # processed as if it were a real file).
    #
    # Deliberately NOT mkdir'd at import the way TEMP_DIR is below. If the
    # volume is not mounted, creating it would silently succeed inside the
    # container's own writable layer: sidecars would survive restarts,
    # convince the user their retention window works, and then disappear on
    # the next image pull — precisely when they matter. app/core/recycle.py
    # treats "the directory is not there" as "the feature is not configured"
    # and says so, instead of manufacturing a directory to write into.
    RECYCLE_DIR: str = "/recycle"

    # Webhook debounce — how long to wait after the last trigger before
    # processing (handles rapid season-pack renames from Sonarr).
    WEBHOOK_DEBOUNCE_SECONDS: float = 10.0

    # Build identity — stamped in by the Dockerfile from build args, so an
    # image can say which build it is. Both default to the source-checkout
    # answer rather than a plausible-looking version string: "0.1.0" was
    # hardcoded in two places for the life of the project and never changed,
    # which made every bug report's version field worthless while looking
    # like it had been answered. "dev"/"unknown" are at least honest that
    # nobody stamped them.
    #
    # VERSION is the git ref the image was built from: the branch, main for a
    # release (publish.yml says when it can be a tag). COMMIT is the full SHA
    # and is the part that actually identifies a build — the ref is there to
    # make it readable. Displayed short; kept full so it can be pasted into a
    # checkout without ambiguity.
    VERSION: str = "dev"
    COMMIT: str = "unknown"

    # SettingsConfigDict, not a nested `class Config`. The class-based form
    # is a Pydantic v1 carry-over that v2 still honours but warns about, and
    # v3 drops entirely — at which point the warning becomes silence rather
    # than an error: an unread `class Config` leaves env_prefix unset, so
    # every REMUXARR_* variable stops being matched and the container falls
    # back to defaults without complaining. SettingsConfigDict (not plain
    # ConfigDict, which the deprecation text suggests) is the one that
    # carries env_prefix/env_file at all.
    model_config = SettingsConfigDict(
        env_prefix="REMUXARR_",
        env_file=".env",
    )


settings = Settings()

# Ensure temp dir exists at import time. Under PUID this runs as root, in
# the entrypoint, which then gives the directory it made to PUID:PGID
# (app/entrypoint.py), so it stays here rather than moving to startup.
#
# A TEMP_DIR that cannot be created must not stop the app, as it used to:
# the error escaped this import and uvicorn never started (measured with
# the real app: as 99:100 under a root-owned folder, and as root, PUID or
# not, under a read-only mount or with a file in the way). Everything that
# writes there already copes with its absence: _pick_temp_dir stages beside
# the media file instead. Not logged here: under PUID this is root, before
# the drop, and the log viewer's handler is added later in app/main.py.
# main._report_temp_dir says it at startup, as the user the app runs as.
try:
    Path(settings.TEMP_DIR).mkdir(parents=True, exist_ok=True)
except OSError:
    pass
