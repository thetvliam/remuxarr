"""
Database models for Remuxarr.

Tables
------
media_files    — one row per file on disk
tracks         — one row per A/V/S stream inside a file
queue_items    — pending / active / completed processing jobs
planned_actions— individual steps that will/did happen for a job
app_settings   — key/value config store (editable via UI)
"""
from app.core.timeutil import utcnow
from sqlalchemy import (
    UniqueConstraint,
    BigInteger, Boolean, Column, DateTime, Float,
    ForeignKey, Integer, String, Text,
)
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# MediaFile
# ---------------------------------------------------------------------------
class MediaFile(Base):
    __tablename__ = "media_files"

    id        = Column(Integer, primary_key=True, index=True)
    path      = Column(String,  unique=True, nullable=False, index=True)
    filename  = Column(String,  nullable=False)
    directory = Column(String,  nullable=False)

    # Delta-scan fingerprint
    size  = Column(BigInteger, nullable=False)
    mtime = Column(Float,      nullable=False)

    # Format info (from ffprobe)
    container   = Column(String)   # mkv | mp4 | avi | …
    duration    = Column(Float)    # seconds
    video_codec = Column(String)   # first video stream codec

    # Embedded font attachments, from the same probe as the three above.
    # Null means not probed since this column was added, which is not the
    # same as 0: the decision engine's font gate keys on it, and reading
    # null as "no fonts" converts a file whose fonts nobody has counted.
    # A normal scan skips unchanged files, so a null can outlive many
    # scans; the worker probes it once at job pickup — see _load_job_data.
    font_attachments = Column(Integer)

    # What marks the file as a phone's or camera's own recording ("data
    # tracks,GPS location" for one), joined by commas, from the same probe
    # (probe.recording_signs); "" for none. A file with any is left as it
    # is. Null, as for font_attachments, means not probed since the column
    # was added, and the worker fills it at job pickup.
    #
    # It took over from unwritable_data, which held the data tracks FFmpeg
    # cannot write back and nothing reads any more. A database from before
    # still has that column; nothing is done to it.
    recording_signs = Column(String)

    # The Dolby Vision profile of each video stream that has one, joined by
    # commas ("5", "8"), from the same probe (probe.dolby_vision_profiles);
    # "" for none. Such a file keeps its container unless
    # convert_dolby_vision_to_mp4 is on. Null, as for recording_signs,
    # means not probed since the column was added, and the worker fills it
    # at job pickup.
    dolby_vision = Column(String)

    # The file's own tags a job writing it as an MP4 would lose
    # (probe.mp4_lost_tags), as a JSON list of their names, "[]" for none.
    # JSON rather than joined by commas like the two above: a tag's name
    # is whatever the tool that wrote it chose, and a comma is not ruled
    # out. Refreshed at every job pickup, as recording_signs is. Null means
    # not looked at since the column was added, or that the check could
    # not run.
    mp4_lost_tags = Column(String)

    # The cover images embedded in the file (probe.cover_art), as a JSON list
    # of [stream index, name], "[]" for none, from the same probe. No Track
    # row holds one, as a cover is not a track. Refreshed wherever the
    # tracks are, since its indices move with theirs, and at every job
    # pickup. Null means not probed since the column was added.
    cover_art = Column(String)

    # Lifecycle state
    # unprocessed | queued | processing | processed | skipped | manual_review | error
    status = Column(String, default="unprocessed", nullable=False)

    last_scanned   = Column(DateTime, default=utcnow)
    last_processed = Column(DateTime)
    created_at     = Column(DateTime, default=utcnow)

    # JSON dict mapping a track descriptor -> "keep" | "remove" | "extract",
    # set when the user answers a subtitle manual review (image subtitles,
    # embedded fonts, or a failed extraction). Persists the choice across
    # re-scans so the decision engine can act on it instead of re-flagging
    # the same track.
    #
    # The key says what the track IS, plus which one it is among identical
    # ones, and is resolved back to a stream_index against the file's tracks
    # each time it is used — see scanner.descriptors_by_stream for the
    # fields and why. Keyed by stream number, an answer stopped matching its
    # track as soon as processing renumbered the streams, and would have
    # been applied to whatever took that number in a file replaced in place.
    # An answer that matches no current track is left out, so the question
    # comes back instead.
    subtitle_overrides = Column(Text)

    # JSON dict mapping a track descriptor (as for subtitle_overrides above)
    # -> ISO 639-2/B language
    # code, set via the Audio Language Review section when a track has a
    # DEFINED but wrong language (e.g. an English show whose only audio
    # track is mistagged "dut"). Distinct from the "fix undefined language"
    # feature, which only ever touches "und" tracks — this handles the
    # opposite case: a language tag that's present but incorrect.
    audio_language_overrides = Column(Text)

    # Set when a human has explicitly confirmed the file's current audio
    # language is correct despite not matching keep_audio_languages (e.g.
    # anime that's genuinely, correctly Japanese). Once set, no mismatch
    # flag is raised for the file again, until a scan finds it replaced by
    # a file with different tracks, the user presses Ask again on it, or it
    # is reverted (scanner.forget_answers, which forgets this along with
    # every other answer stored for the file).
    #
    # Mismatch flags only: a flag records where it came from and answers to
    # its own switch (AudioLanguageFlag.origin), so a file confirmed correct
    # here is still asked about its untagged tracks, which is a different
    # question with a different answer.
    audio_language_ignored = Column(Boolean, default=False)

    # Set when the user confirms a file's untagged audio tracks are correct
    # as they are: Confirm correct on an "undefined" flag in Audio Language
    # Review, or, from before, on a flag of the retired Undefined Audio
    # Track Threshold or Approve on a review it raised while it still held
    # files. It stops those tracks being flagged; Always Fix still tags a
    # lone track that qualifies. Clear acknowledged takes it back, and the
    # tracks are flagged again on the next scan. The name is the
    # threshold's, kept so the column did not have to change.
    #
    # The threshold used to hold the file for manual review, and had no
    # persistence at all: every fresh analyze_file() call, including the
    # worker's at job-pickup time after Keep was already clicked, re-read
    # the track count and re-raised the same gate forever, since a track's
    # language tag never changes on its own. Confirmed directly at the
    # time: decision.actions ended up as only [flag_manual_review] at the
    # exact point a retry was being built, which is what silently produced
    # a no-op retry rather than the intended one.
    und_audio_threshold_acknowledged = Column(Boolean, default=False)

    # Parallel fields for subtitle tracks — see Subtitle Language Review.
    # Distinct table/column set from the audio ones above even though the
    # shape is identical (descriptor keys included), since a file can
    # independently have an audio override, a subtitle override, both, or
    # neither.
    subtitle_language_overrides = Column(Text)
    subtitle_language_ignored   = Column(Boolean, default=False)

    # Set when this file needs deciding again once its job is over, and a
    # delta scan would not see it: a language answer, a confirmation taken
    # back, or a scan, landing while the job runs (the job decided before any
    # of them, and records the file's new size and mtime when it ends), or
    # the probe after a job failing (worker._finish_job), which leaves the
    # tracks of the file as it was before the job beside the new size and
    # mtime. The worker re-checks the file straight after a successful job
    # (worker._reevaluate_after_job); otherwise a scan does, once no job is
    # running for it (scanner._process_file), which clears it once its
    # probe works.
    reevaluate_after_job = Column(Boolean, default=False)

    # The language the film or series was made in, as Sonarr or Radarr knows
    # it (their originalLanguage, through langcodes.from_arr_language), or
    # null when Remuxarr has not been told. Written from a webhook's payload
    # whatever the settings say, as it costs nothing, and by Re-check Scanned
    # Files and Force Full Rescan, likewise whatever the settings say
    # (arr_lookup.original_languages); never cleared by a caller that brings
    # none. Read by analyze_file through scanner._file_info_for.
    original_language = Column(String)

    tracks      = relationship("Track",     back_populates="media_file",
                               cascade="all, delete-orphan")
    queue_items = relationship("QueueItem", back_populates="media_file",
                               cascade="all, delete-orphan")


# ---------------------------------------------------------------------------
# Track
# ---------------------------------------------------------------------------
class Track(Base):
    __tablename__ = "tracks"

    id      = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("media_files.id", ondelete="CASCADE"),
                     nullable=False)

    stream_index   = Column(Integer, nullable=False)
    track_type     = Column(String,  nullable=False)  # video | audio | subtitle
    codec          = Column(String)
    language       = Column(String)   # ISO 639-2/B  ("eng", "fre", "und", …)
    # The track's BCP 47 language as mkvmerge reads it ("es-419", "zh-Hans",
    # "en"), which ffprobe does not report: two tracks with one old code can
    # differ only here. "" for none (every track of a file that is not
    # Matroska); NULL for not known, as for every row stored before it was
    # read (mkvtoolnix.bcp47_languages). A job refreshes it when it starts.
    language_ietf  = Column(String, nullable=True)
    channels       = Column(Integer)  # audio only
    channel_layout = Column(String)   # "5.1", "stereo", …
    is_default     = Column(Boolean, default=False)
    is_forced      = Column(Boolean, default=False)
    # SDH (Subtitles for the Deaf and Hard-of-hearing) — used to give SDH
    # subtitle tracks a distinct ".sdh.srt" filename on extraction instead
    # of colliding with a same-language non-SDH track.
    is_hearing_impaired = Column(Boolean, default=False)
    is_dub              = Column(Boolean, default=False)
    title          = Column(String)

    # ── Write-only columns — removal candidates ───────────────────────────────
    # These four columns are now neither written nor read: scanner.py
    # (_process_file's Track(...) constructor) and the worker's post-job
    # refresh deliberately stopped populating them, and nothing in the
    # decision engine, workers, or any API serialiser ever read them.
    # The comment previously said they were "populated during scanning,"
    # which contradicted the code once the writes were removed. They're
    # kept only to avoid a schema migration for now; removing them means
    # ALTER TABLE tracks DROP COLUMN … (no write-removal needed anymore).
    #
    # What each held back when it was still written:
    #   raw_ffprobe — highest cost: the full ffprobe JSON blob per track
    #                 (potentially several KB each), zero consumers.
    #   codec_long  — human-readable codec description, never queried.
    #   sample_rate — from probe, never queried.
    #   bit_rate    — from probe, never queried.
    codec_long     = Column(String)
    raw_ffprobe    = Column(Text)
    sample_rate    = Column(Integer)
    bit_rate       = Column(Integer)

    media_file = relationship("MediaFile", back_populates="tracks")


# ---------------------------------------------------------------------------
# QueueItem
# ---------------------------------------------------------------------------
class QueueItem(Base):
    __tablename__ = "queue_items"

    id      = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False)

    # pending | processing | success | failed | manual_review | skipped | cancelled
    status     = Column(String, default="pending", nullable=False, index=True)
    # Lower sorts first; 5 is the default every queued item gets.
    # NOT bounded to 1..10: queue.prioritize_item sets one below the current
    # minimum, so repeated "move to top" presses walk through 0 and negative.
    # That is fine for ORDER BY priority ASC, but do not treat the column as
    # a fixed 1..10 scale.
    priority   = Column(Integer, default=5)
    is_dry_run = Column(Boolean, default=False)

    # Human-readable, "; "-joined from _build_reason's parts, e.g.
    # "Remove 2 audio tracks; Convert MKV → MP4". No language name ever
    # appears here — the reason counts tracks, it does not name them.
    reason         = Column(Text)
    # The setting profile that plan was made with (app/core/profiles.py), by
    # its name, or "Default" for the main settings. Null while there are no
    # profiles, and on a row from before this column. Text and not a link to
    # the profile, so it stays true after that is renamed or deleted.
    #
    # Written with the reason wherever that comes from a decision, so a waiting
    # job names the one it was queued with until it starts.
    profile_name   = Column(String)
    error_message  = Column(Text)
    # What a running job is about to swap into place, written just before
    # the swap (worker._write_swap_record): each output's path with the size
    # and mtime of its staged copy, which the rename keeps, the source's
    # path and fingerprint, the revert point waiting to be recorded, and the
    # subtitles extracted while their language is being asked about.
    # Startup recovery reads it for a job a crash left at "processing" to
    # tell whether the output replaced anything, and finishes the job if it
    # did (worker._recover_from_swap_record). The end of every job reads the
    # last part (answered_subtitles) and clears the record.
    swap_record    = Column(Text)
    progress       = Column(Float, default=0.0)  # 0–100
    # One of the four strings ffmpeg._describe_action returns, e.g.
    # "Remuxing to MP4" or "Remuxing tracks". The old example here,
    # "Transcoding AAC 5.1 → AC3", named the removed AAC 5.1 → AC3 setting
    # and was never a value this column could hold.
    current_action = Column(String)

    # JSON list of flagged subtitle tracks for a manual_review item. Each
    # entry: {stream_index, language, codec, is_forced, title, reason}
    # reason is that track's own problem: "image", "styled" or "encoding".
    # One review can hold tracks from both subtitle gates, so the item-level
    # review_reason below cannot say which applies to which track. Rows
    # written before tracks carried it are labelled at startup
    # (session._label_flagged_track_reasons).
    # Null/empty for causes that flag no track (e.g. undefined-language audio).
    review_subtitles = Column(Text)

    # WHICH gate put this item in manual review, recorded rather than
    # inferred. One of "image_subtitles", "font_attachments",
    # "subtitle_encoding", or null. The first two name a gate in the decision
    # engine; the third is raised by the worker, outside the engine, and so
    # names itself.
    #
    # A summary, now that one review can hold tracks from both gates: such a
    # review is "image_subtitles", and review_subtitles gives each track its
    # own reason. The summary is what the Review page and both bulk
    # endpoints read. It is safe for the image endpoint to take a mixed
    # review, because re-deciding the file applies every setting, including
    # font_attachment_handling to the styled tracks — see where decision.py
    # holds the file.
    #
    # Two separate places used to work this out from review_subtitles being
    # non-null, which was reliable only while the image-subtitle gate was the
    # sole trigger that populated it. resolve_subtitles_bulk's docstring said
    # so explicitly, and the approve endpoint's said that any new
    # subtitle-review trigger would break the inference. The font-attachment
    # gate is that trigger: its items are also flagged subtitles, and bulk
    # resolve would otherwise apply image_subtitle_handling to them —
    # converting away the styling a review existed to protect.
    #
    # Every path that raises a review from a decision copies it here: the
    # queue endpoints, the scanner, and the worker at job pickup. The
    # scanner and the worker did not at first, so their rows came out null.
    #
    # Null with a non-null review_subtitles is read by both bulk endpoints
    # as an image-subtitle review. It is never a font review. It comes
    # from two places: rows from before this column existed, which
    # predate the font gate; and rows the scanner and the worker wrote
    # before they recorded this, when the font count did not reach their
    # decisions and the font gate could not fire from them. The image
    # resolver collects both; the font resolver neither.
    #
    # The worker's subtitle-encoding review was a third source and is not
    # one now. It names itself — worker.py sets "subtitle_encoding" at the
    # same point it writes review_subtitles — and
    # _label_subtitle_encoding_reviews backfills the rows written before it
    # did, on every start. Left null they were read as image-subtitle
    # reviews, and resolving those in bulk re-decided the file, which cannot
    # see an encoding failure: the same extraction was queued, failed the
    # same way, and the file came straight back.
    review_reason = Column(String)

    # Size tracking (populated after success)
    output_path   = Column(String)
    original_size = Column(BigInteger)
    output_size   = Column(BigInteger)

    created_at   = Column(DateTime, default=utcnow)
    started_at   = Column(DateTime)
    completed_at = Column(DateTime)

    # Set when this job was triggered by a Sonarr webhook. After the job
    # completes successfully, Remuxarr calls Sonarr's RescanSeries so
    # Sonarr updates its DB with the processed file's new path/extension.
    # NULL for jobs queued via a manual library scan.
    sonarr_series_id = Column(Integer, nullable=True)

    # Same as above but for Radarr — calls RescanMovie after completion.
    radarr_movie_id  = Column(Integer, nullable=True)

    # True when this is the first time Remuxarr has ever probed this exact
    # file path (i.e. MediaFile row was created fresh, not updated).
    # False for any re-probe of an already-known path — including normal
    # rescans of a replaced file, and any RE-PROCESS / retry action.
    #
    # Used by the Plex notification logic to decide which call to make:
    #   True  → lightweight path-scoped library refresh (Plex has never
    #           seen this path; refresh alone triggers a full deep analyze
    #           on genuinely new content automatically).
    #   False → explicit ratingKey lookup + Analyze call (Plex already has
    #           a record for this exact path with now-stale stream
    #           metadata; a plain refresh does NOT force re-analysis of
    #           paths it has already indexed).
    is_new_file = Column(Boolean, default=True)

    # True while a pending job waits for its file's other hard links to go
    # (app/core/hard_links.py), which the worker's claim passes over. Read it
    # together with the status: a job cancelled while it was held keeps it.
    #
    # Holding a job clears is_new_file. The wait can last as long as a
    # download seeds, and Plex has the file by the time the job runs. It is
    # told when a new file is held: by the import (webhooks.
    # _tell_plex_if_unchanged), by the answer that led to the job (queue.
    # left_alone_after_review, _language_review), or at pickup
    # (worker._load_job_data). Not when a scan finds the file, nor when
    # hard_links.refresh_holds holds what was already waiting: the setting
    # turned on after a first scan would send a refresh for every folder in the
    # library. Plex's own scan finds those.
    held_for_links = Column(Boolean, default=False)

    media_file      = relationship("MediaFile",    back_populates="queue_items")
    planned_actions = relationship("PlannedAction", back_populates="queue_item",
                                   cascade="all, delete-orphan",
                                   order_by="PlannedAction.order")


# ---------------------------------------------------------------------------
# PlannedAction
# ---------------------------------------------------------------------------
class PlannedAction(Base):
    __tablename__ = "planned_actions"

    id            = Column(Integer, primary_key=True, index=True)
    queue_item_id = Column(Integer, ForeignKey("queue_items.id", ondelete="CASCADE"),
                           nullable=False)

    order       = Column(Integer, default=0)
    # copy_track | drop_track | change_container |
    # flag_manual_review | extract_subtitle | add_faststart
    # (and transcode_track on rows an older version wrote)
    # The full ActionType literal in decision.py — scanner._queue_file writes
    # every action the decision produced, so any type added there lands here.
    action_type = Column(String, nullable=False)
    description = Column(String, nullable=False)   # human-readable
    track_type  = Column(String)                   # audio | subtitle | video | cover | None
    stream_index = Column(Integer)
    # ISO 639-2/B code this track's language was rewritten to, if the
    # language-fix feature touched it (e.g. "eng"). NULL for actions that
    # didn't involve a language rewrite. Used to let the Plex backlog drain
    # verify whether Plex's own maintenance has already picked up the
    # change before falling back to an explicit Analyze call.
    target_language = Column(String, nullable=True)

    queue_item = relationship("QueueItem", back_populates="planned_actions")


# ---------------------------------------------------------------------------
# AppSetting
# ---------------------------------------------------------------------------
class AppSetting(Base):
    __tablename__ = "app_settings"

    key        = Column(String, primary_key=True)
    value      = Column(Text,   nullable=False)   # JSON-encoded
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------------------
# Ac3ForgeJob  —  on-demand "add AC3 5.1 alongside AAC 5.1" per-file jobs
# ---------------------------------------------------------------------------
class Ac3ForgeJob(Base):
    __tablename__ = "ac3_forge_jobs"

    id      = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("media_files.id", ondelete="CASCADE"),
                     nullable=False)

    # pending | processing | success | failed | cancelled
    # undo_pending | undone | undo_failed
    status  = Column(String, default="pending", nullable=False, index=True)

    # True while this row represents an undo operation
    is_undo = Column(Boolean, default=False)

    # Stream metadata recorded when an add is queued, and replaced from a
    # fresh probe when it starts (forge.load_forge_job_data).
    # aac_stream_index  → global ffprobe index of the AAC 5.1 track
    # audio_track_count → number of audio tracks BEFORE adding AC3
    #   The AC3 is appended as output audio stream [audio_track_count].
    #   Undo does not find the track by it: later jobs can shift the track,
    #   so undo locates it from a fresh probe (forge.resolve_forge_ac3_for_undo).
    aac_stream_index  = Column(Integer)
    audio_track_count = Column(Integer)

    # True when the probe after a successful add found the forge marker
    # (forge.FORGE_AC3_HANDLER_NAME) on the new AC3. Undo then identifies
    # the track by the marker alone. False for adds from before the marker
    # existed, for containers that do not keep it (AVI, MPEG-TS and ASF
    # drop it), and when that probe failed: those fall back to the
    # last-audio-track rule. See forge.resolve_forge_ac3_for_undo.
    ac3_marked = Column(Boolean, default=False)

    progress       = Column(Float,  default=0.0)
    current_action = Column(String)
    error_message  = Column(Text)

    original_size = Column(BigInteger)
    output_size   = Column(BigInteger)

    created_at   = Column(DateTime, default=utcnow)
    started_at   = Column(DateTime)
    completed_at = Column(DateTime)

    media_file = relationship("MediaFile", backref="forge_jobs")


class PlexAnalyzeBacklog(Base):
    """
    Queue of files awaiting an explicit Plex Analyze call.

    Reprocessed files (RE-PROCESS, retry, or a normal rescan that replaced
    a file already known to Plex) need an explicit Analyze to force Plex
    to re-read stream metadata — a plain refresh doesn't do this for paths
    Plex already has indexed. Rather than firing these immediately and
    potentially bursting hundreds of calls at once (each of which also
    requires fetching the full library section listing to find the right
    item), they're queued here and drained slowly by the background
    scheduler, only during the configured time window.

    Entries are deleted once attempted — this is best-effort, matching the
    rest of the Plex integration's philosophy: a failure here never affects
    the Remuxarr job's own recorded success.
    """
    __tablename__ = "plex_analyze_backlog"

    id      = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("media_files.id", ondelete="CASCADE"),
                     nullable=False)

    # Set only when this reprocess involved a language-tag fix (copied from
    # the job's PlannedAction rows at queue-time). NULL for any other kind
    # of reprocess (track removal, container change, etc.) — in that case
    # there's no cheap way to verify Plex already caught up, so the drain
    # loop skips the verification check and goes straight to Analyze,
    # exactly as before this feature existed.
    #
    # When set, the drain loop checks Plex's own metadata for this file
    # before firing an explicit Analyze — if Plex's own scheduled
    # maintenance has already picked up the change (confirmed to happen
    # for most files, just not reliably every time), the Analyze call is
    # skipped entirely as unnecessary.
    #
    # No longer written: rows from before expected_audio_languages carry
    # it, and the drain analyzes those without a check (see below).
    expected_language = Column(String, nullable=True)

    # What replaced it: every audio track's language in the file the job
    # wrote, in stream order, as JSON (["eng", "und"]). Set only when the
    # job changed an AUDIO track's language. The single expected_language
    # passed if ANY audio stream in Plex had it, so a file that already had
    # an English track skipped the Analyze while the track the job retagged
    # still showed the old tag; and it was taken from the first action with
    # a target language, which could be a subtitle's. Plex now has to show
    # this exact list for the Analyze to be skipped.
    expected_audio_languages = Column(Text, nullable=True)

    created_at = Column(DateTime, default=utcnow)

    media_file = relationship("MediaFile", backref="plex_backlog_entries")


class NotificationState(Base):
    """
    Singleton row (id is always 1) tracking the consecutive-failure
    circuit breaker for email notifications.

    consecutive_failures increments on every real job failure and resets
    to 0 on every success (or successful dry-run preview). Once it reaches
    the configured threshold, breaker_tripped is set and stays set — no
    further individual failure emails are sent, only the one combined
    "notifications paused" email — until a success resets it.

    Persisted in the database (not held in memory) specifically so a
    container restart mid-flood doesn't accidentally clear the breaker and
    let a fresh batch of emails through.
    """
    __tablename__ = "notification_state"

    id                   = Column(Integer, primary_key=True)
    consecutive_failures = Column(Integer, default=0)
    breaker_tripped       = Column(Boolean, default=False)


class WebhookIntake(Base):
    """
    A file a Sonarr or Radarr webhook asked for that has not been queued yet.

    The webhook is answered at once and the file queued after a debounce
    (WEBHOOK_DEBOUNCE_SECONDS), held until then by an in-memory timer. This
    row is that timer's record on disk: written before the webhook is
    answered, deleted once the queue attempt has run, and replayed on the
    next start if the container stopped in between. See
    app/api/routes/webhooks.py.

    One row per path. A second event for the same file replaces the row, so
    the newest IDs win and the row id changes; each timer deletes only the
    row it was armed with. There is no file_id: the file may have no record
    until it is queued.

    AUTOINCREMENT is what makes "the row id changes" true. Without it SQLite
    hands out one more than the largest id currently in the table, so
    replacing the only row gives the new one the old one's id, and the first
    timer's late delete removes the second event's row.
    """
    __tablename__ = "webhook_intake"
    __table_args__ = {"sqlite_autoincrement": True}

    id               = Column(Integer, primary_key=True)
    path             = Column(String, nullable=False, unique=True)
    sonarr_series_id = Column(Integer, nullable=True)
    radarr_movie_id  = Column(Integer, nullable=True)
    # The webhook's original language, kept with its IDs so a replay after a
    # restart still hands it on (MediaFile.original_language).
    original_language = Column(String, nullable=True)
    received_at      = Column(DateTime, default=utcnow)


class AudioLanguageFlag(Base):
    """
    One row per audio track that needs a person to look at its language,
    of two kinds told apart by `origin` (below): a kept track with a DEFINED
    language outside Keep Audio Languages, in a file with no audio in a kept
    language — e.g. an English sitcom whose only audio track is mistagged
    "dut", or a Danish tag on an American show; or an UNDEFINED track that
    Fix Undefined Audio Language Tags left for a person, whatever else the
    file holds.

    Unlike the existing manual_review QueueItem status, a flagged file
    here is NOT held back from processing — it's fully processed and
    playable (using whatever audio survived the normal keep/drop and
    safety-net logic) the whole time it sits flagged. The flag is purely
    informational, surfaced in the Audio Language Review section, until
    the user either relabels the track (via MediaFile.audio_language_overrides)
    or confirms it's already correct (via MediaFile.audio_language_ignored
    for a defined tag, und_audio_threshold_acknowledged for an undefined one)
    — either action removes this row.

    One row per TRACK (unique on file_id and stream_index), like
    SubtitleLanguageFlag. Re-detecting the same track on a later scan
    updates its row in place rather than adding another.

    It was one row per file while only one audio track per file was ever
    flagged. A file with several undefined tracks often holds different
    languages in them, so flagging them needs a row per track that the user
    can answer on its own.
    """
    __tablename__ = "audio_language_flags"

    __table_args__ = (
        UniqueConstraint("file_id", "stream_index",
                         name="uq_audio_language_flags_file_stream"),
    )

    id      = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("media_files.id", ondelete="CASCADE"),
                     nullable=False, index=True)

    # Which audio track this refers to — needed so the "apply" action
    # knows exactly which stream to write the corrected language to; the
    # detected language alone isn't enough to reliably re-identify the
    # track later (a file could have multiple tracks sharing a language).
    stream_index = Column(Integer, nullable=False)

    # The language code currently on that track at the moment it was
    # flagged (e.g. "dut") — shown to the user so they can tell at a
    # glance what's actually on the file without opening it.
    #
    # Indexed because the review UI both filters and groups by it: the
    # language dropdown needs a DISTINCT ... GROUP BY over this column on
    # every page load to build its options.
    detected_language = Column(String, index=True)

    # Where the flag came from, because each origin is confirmed through its
    # own switch on MediaFile:
    #   "mismatch"  — decision.audio_language_mismatch: a defined language
    #                 that is not a preferred one. Suppressed by
    #                 audio_language_ignored.
    #   "undefined" — decision.undefined_audio_flags: an untagged track the
    #                 fix pass left for a person. Suppressed by
    #                 und_audio_threshold_acknowledged.
    #
    # Untagged tracks were "mismatch" under Always Ask, and "threshold" when
    # the retired Undefined Audio Track Threshold flagged them; a startup
    # step renames both (session._rename_undefined_audio_flags).
    #
    # The server default is what the table rebuild relies on: it copies only
    # the columns the old shape had, and every row from before this column
    # came from audio_language_mismatch.
    origin = Column(String, nullable=False, server_default="mismatch")

    created_at = Column(DateTime, default=utcnow)

    media_file = relationship("MediaFile", backref="audio_language_flag")


class SubtitleLanguageFlag(Base):
    """
    Subtitle-track counterpart to AudioLanguageFlag — one row per kept
    subtitle track flagged for language review (unique on file_id and
    stream_index, below), surfaced in the Subtitle Language Review section.

    Unlike AudioLanguageFlag (which also flags a DEFINED but wrong
    language), this table's rows always originate from an UNDEFINED ("und")
    tag: a track Fix Undefined Subtitle Language Tags left for a person
    rather than guessing. That is every untagged subtitle under
    "always_ask", and under "always_fix" every one in a file with more than
    one (a file's only untagged subtitle is tagged Primary Language
    instead). Same resolution mechanism either way though:
    the user picks the correct language (persisted on
    MediaFile.subtitle_language_overrides) or confirms it's fine to leave
    undefined (via MediaFile.subtitle_language_ignored) — either action
    removes this row.

    Same non-blocking behavior as AudioLanguageFlag too — a flagged file is
    fully processed and playable the entire time it sits flagged, this is
    purely informational bookkeeping, never something that holds up
    processing the way the general manual_review queue does.
    """
    __tablename__ = "subtitle_language_flags"

    # UNIQUE on (file_id, stream_index), not on file_id alone.
    #
    # One row per file meant a file with several undefined subtitle tracks
    # could only ever offer one of them for review, while extraction wrote
    # a separate .srt for every one — so the rest kept "und" in their
    # filenames with no way to correct them. The audio table has since
    # moved to the same shape.
    __table_args__ = (
        UniqueConstraint("file_id", "stream_index",
                         name="uq_subtitle_language_flags_file_stream"),
    )

    id      = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("media_files.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    # The track's position in the file, or a negative number once a job has
    # extracted it: the row stays while its sidecar does (extracted_path
    # below), but no position in the file is its any more, and keeping the
    # old one made it claim whichever track moved there. Unique per file,
    # never shown (the review page names such a row by its sidecar), and
    # assigned by scanner.rekey_language_flags. A row written before that
    # existed may still hold its old position.
    stream_index = Column(Integer, nullable=False)
    detected_language = Column(String, index=True)

    # Where this track was extracted to, when it was.
    #
    # Recorded rather than derived, because by review time it cannot be
    # derived: extraction removes the subtitle from the mux, so the Track
    # rows refreshed after the job no longer describe it and the forced /
    # SDH / dub suffixes that shaped the filename are gone with them.
    # Reconstructing the name from the stream index alone would rename the
    # wrong file on any release that used those suffixes.
    #
    # NULL when the subtitle stayed embedded — there is no external file
    # to rename, and correcting the tag is enough on its own.
    extracted_path = Column(String)

    created_at = Column(DateTime, default=utcnow)

    media_file = relationship("MediaFile", backref="subtitle_language_flag")


class RenamedSidecar(Base):
    """
    A subtitle file Remuxarr renamed when its video's path changed, waiting
    for its original name to be put back. sidecar_names.py says why the
    rename is made.

    Recorded because nothing else can tell these apart afterwards: a
    Movie.eng.srt Remuxarr renamed and one the user or Bazarr wrote look
    the same on disk.

    from_video_path is the video's path before the change, the one the
    original name can still be linked to in Sonarr or Radarr; video_path is
    where the video went. size and mtime are the renamed file's, which a
    rename keeps, so a file replaced or edited since is told apart.
    """
    __tablename__ = "renamed_sidecars"

    id              = Column(Integer, primary_key=True, index=True)
    file_id         = Column(Integer, ForeignKey("media_files.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    original_path   = Column(String, nullable=False)
    renamed_path    = Column(String, nullable=False)
    from_video_path = Column(String, nullable=False)
    video_path      = Column(String, nullable=False)
    size            = Column(BigInteger)
    mtime           = Column(Float)
    renamed_at      = Column(DateTime, default=utcnow)


class RevertPoint(Base):
    """
    One row per processed file that can still be reverted to its original
    tracks — the database half of the recycle bin.

    The disk half is `sidecar_path`: a Matroska file holding only the
    streams the job actually destroyed (dropped audio/subtitles; a point
    from an older version can also hold the original of a track its
    audio retry re-encoded). Video is never stored, because it is never
    re-encoded — that asymmetry is the whole reason this is affordable.

    Why the manifest exists as well as the sidecar
    ----------------------------------------------
    The worker re-probes and REPLACES this file's Track rows once a job
    succeeds, so the pre-processing layout is not recoverable from the
    database by the time anyone wants to revert. `manifest` is therefore
    self-contained JSON describing the original: stream order, codecs,
    dispositions (default/forced), titles, and — critically — the
    ORIGINAL language tags. A language re-tag destroys metadata without
    touching a single byte of payload, so those tracks need no sidecar
    entry at all, but reverting them still needs to know what the tag
    used to say.

    Attachments are recorded here too. probe.extract_tracks() filters to
    video/audio/subtitle, so an attachment has never appeared in the
    tracks table and cannot be discovered from it — the manifest is built
    from a fresh ffprobe, not from Track rows.

    Staleness
    ---------
    processed_size/processed_mtime fingerprint the file as this job LEFT
    it. If Sonarr upgrades the episode afterwards the sidecar no longer
    describes what is on disk, and revert must refuse rather than mux the
    old tracks into a different release. Deliberately not the same fields
    as MediaFile.size/mtime, which are reset to the -1/-1.0 dismissal
    sentinels by several routes and so cannot be trusted for this.

    processed_digest samples the same file's content
    (revert_fingerprint.content_digest), and decides when only the mtime
    moved, as Radarr and Sonarr move it to a release date when they scan.
    NULL on a point made before it existed, until settle_fingerprint gives
    it one.

    Lifecycle
    ---------
    Rows are removed by the retention sweep (age or size cap), by an
    explicit empty-the-bin action, or by a successful revert consuming
    them. Every one of those paths must unlink `sidecar_path` as well — an
    orphaned sidecar is invisible to the scanner (its extension is
    deliberately outside MEDIA_EXTENSIONS) and would sit on the volume
    forever.

    _delete_media_file_and_related is the exception: it detaches rather
    than deletes, and deliberately keeps the sidecar. See file_id.
    """
    __tablename__ = "revert_points"

    id      = Column(Integer, primary_key=True, index=True)
    # NULLABLE, unlike every other table referencing media_files.
    #
    # A revert point outlives the row it was attached to. The scanner
    # deletes a MediaFile row whenever its path is gone from disk, and it
    # cannot tell a deletion from a RENAME — Sonarr changing a naming
    # scheme moves an entire library in one pass. Cascading the delete
    # here would destroy the stored tracks for files that still exist,
    # which is the opposite of what a recycle bin is for.
    #
    # So the point is detached instead: file_id goes NULL, the sidecar
    # stays, and it can be matched back to a file by hand. Retention still
    # bounds it, so a detached point is not an unbounded leak.
    #
    # SET NULL, not CASCADE, and the difference is not academic even
    # though SQLite does not enforce foreign keys today. CASCADE declares
    # the exact behaviour the paragraph above exists to prevent, so the
    # safety of this design would currently rest on a pragma nobody set —
    # and the pragma listener that would set it is a few lines away in
    # session.py. Turning enforcement on is an obvious future hardening
    # step, and it would silently destroy every revert point for every
    # renamed file. SET NULL is what the code already does by hand.
    file_id = Column(Integer, ForeignKey("media_files.id", ondelete="SET NULL"),
                     nullable=True, index=True)

    # When the point lost its file, and NULL while it still has one. Both
    # a flag and a record: the UI needs to explain why a point is unmatched
    # and how long it has been that way.
    detached_at = Column(DateTime, index=True)

    # Absolute path of the sidecar inside RECYCLE_DIR, or NULL for a point
    # that stores no tracks. Such a point can still give something back
    # that the manifest describes, its record above all: a conversion to MP4
    # that drops no track still loses the original's container, its chapter
    # editions, its tags' levels and its tracks' regions. Capture makes one
    # when a job removed no track but changed something a restore puts back
    # (revert_capture.restorable_changes).
    #
    # NULLABLE since it was relaxed (session._relax_revert_point_sidecar_path).
    sidecar_path = Column(String, nullable=True)
    # Stored rather than stat()ed so the size-cap sweep can order and sum
    # candidates in one query instead of touching the filesystem per row.
    sidecar_size = Column(BigInteger, default=0)

    # JSON — the original stream layout. See the class docstring.
    manifest = Column(Text, nullable=False)

    # Where the file lived BEFORE the job, and in what container. Both
    # change on an MKV → MP4 conversion, and revert has to put the file
    # back under its original name.
    original_path      = Column(String, nullable=False)
    original_container = Column(String)

    # Fingerprint of the file as the job left it — see "Staleness" above.
    processed_size  = Column(BigInteger)
    processed_mtime = Column(Float)
    processed_digest = Column(Text)

    created_at = Column(DateTime, default=utcnow, index=True)

    media_file = relationship("MediaFile", backref="revert_points")
