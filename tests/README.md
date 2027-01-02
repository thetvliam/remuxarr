# Remuxarr test suite

5162 tests across 194 test files, plus 1253 frontend tests under
`frontend/src/**/__tests__/`. Line coverage is not the measure used here — see
How these tests are written below.

The file count is the modules `pytest` collects, not the `.py` files under
`tests/`: `conftest.py`, `engine_disposal.py`, `finished_file.py`,
`app_module_names.py` and
`sample_library/parse_ffprobe_dump.py` are fixtures and helpers, contain no
tests, and are not counted. Both readings were in use at once until this was
written down.

An engine a test builds for itself is disposed when the test ends: use
`memory_engine()` from `conftest.py`, or wrap your own in
`dispose_after_test()` from `tests/engine_disposal.py`, whose docstring says
why. From Python 3.13 on, a connection left for the garbage collector fails
the run (`pytest.ini`), and `test_engine_disposal.py` covers the disposal.

Two runs can go side by side, a mutation run beside the suite, say, and so
can the workers of one parallel run: `conftest.py` gives each process a
directory of its own for the database and for `TEMP_DIR`, removed when it ends,
unless `REMUXARR_DATABASE_PATH` or `REMUXARR_TEMP_DIR` is set. A path that is
set is shared by every process, so run serially with either one set. A test
that leaves the revert lock held fails (conftest's guard): in a parallel run
the next test in a worker can come from any module. So does a test that ends
with a revert still running, once the revert has finished: a revert's last act
is to release the lock, which in the next test is that test's lock. So does a
test that leaves an app module different from how it found it: a new name, a
name holding a different object (even an equal one), or a set, dict, list or
deque with different contents. Change module state with
`monkeypatch.setattr` (with `raising=False` for a new name) or
`monkeypatch.setitem`, which undo it when the test ends. Tests that look for
their own processes match on an argument unique to the run.

## What's here

**The decision engine** — `test_decision.py`, `test_subtitle_language_path.py`,
`test_command_and_pure_functions.py`, `test_undefined_audio_fix_keep.py`,
`test_language_answers_keep.py`, `test_remove_undefined_tracks.py`. `analyze_file()` decides what happens to
every file; these take plain dicts in and assert on a plain dataclass out, so
they need no ffmpeg, no database and no real files, and run in about a
second together. Most are tied to a specific incident from this project's development —
see each docstring. `test_language_codes.py` covers language codes in any of
their spellings (en, eng, and deu beside ger): the tables in
`app/core/langcodes.py`, the engine comparing them as one, settings saved in
the one form, and two-letter tags written in full when a file is processed.
`test_track_order.py` checks that the worker at pickup and an answered review
hand the engine a file's stored tracks in stream order, since it reads position.
`test_undefined_audio_fix_keep.py` covers the untagged audio track Always Fix
tags: it is judged by the keep list as the language it will be tagged, and
each test decides a file, applies the plan and decides again, which must find
nothing to do. Judged as untagged, it used to be kept, tagged, and removed by
the next scan.
`test_remove_undefined_tracks.py` covers Remove Undefined Audio and Remove
Undefined Subtitles: when a file has enough of what the user keeps for a track
with no language to go, what does not count (a commentary, a forced subtitle,
one being removed itself), and that it comes before Always Fix and Always Ask.
One test runs a real job and a revert.
`test_language_answers_keep.py` covers Language Review answers in the keep
decision: an answered track is judged as the answered language, by the keep
list like a tagged one, deciding, applying and deciding again as above. Judged by its old tag,
a track answered in a language the keep list does not hold was kept, tagged,
and removed by the next scan.
`test_avi_language_tags.py` scans a real AVI under Always Fix with Prefer MP4
Container off: an AVI keeps no language tag, so none is planned and the file
is not queued. A job used to tag it, the tag was lost, and every full scan
queued the file again.
`test_avi_timestamps.py` converts a real Xvid AVI with B-frames to MP4: an
AVI stores no presentation times, and copied without `-fflags +genpts` its
frames' times came out in storage order, 48 of 144 going backwards.
`test_packed_divx.py` covers an AVI whose video has packed B-frames, as many
DivX 5 and Xvid encoders wrote them: generated times cannot fix those, so
the file is not converted. It checks the encoder's signature is read as
FFmpeg reads it, and that the scan, the worker and the queue routes all
leave such a file an AVI. Its real-file tests need FFmpeg with libxvid.
`test_avi_reordered_frames.py` covers H.264 and HEVC in an AVI, whose times
FFmpeg does not work out at all: with B-frames the file is not converted
either, and without them it is converted with the times it was stored with. A
job used to put the first kind's frames out of order and start the second's
picture a frame late. It covers a WMV the same way, where FFmpeg cannot tell
when a frame is shown whatever the codec.
`test_matroska_stored_as_avi.py` covers a film that mkvmerge put from an AVI
into a Matroska, which stores it as the AVI did. An MP4 made of one had its
frames in the wrong order, and whatever wrote a Matroska of one failed. Films
made with mkvmerge go through a job, its revert, AC3 Forge and its undo, and
each picture comes out at the time a player gives it in the original, also
where the sound starts later than the picture: a job used to hide what came
before the sound. One that FFmpeg cannot time, with packed B-frames or H.264, is
left as it is.
`test_avi_spoiled_audio.py` covers an AVI with AAC, DTS, FLAC or Vorbis sound,
which FFmpeg cannot copy into another AVI at the right times: a job leaves one
that would stay AVI alone, and AC3 Forge offers none. Both used to report
success and spoil the sound. Two of its tests pin what FFmpeg does, and fail
when one that does better is moved to.
`test_avi_text_subtitle.py` covers an AVI with an SRT or SSA file inside, which
no job starts on: FFmpeg can misread the start of one, and a job saved what it
had read. FFmpeg cannot write one back either, so its revert always failed. It
makes such an AVI itself, as FFmpeg cannot, and pins FFmpeg in the same way.
`test_mp4_unwritable_tracks.py` covers an MP4 with a track FFmpeg reads and
cannot write into one, such as the closed captions of a film from iTunes. Every
job on one failed; none starts now while the track is kept, and AC3 Forge
offers no such file.
`test_ts_unwritable_tracks.py` covers the same for a TS, where a Blu-ray's PGS
subtitles and LPCM sound are the usual case. There FFmpeg did not fail, and each
job lost them as a success. It holds the table of what FFmpeg can write against
FFmpeg itself, codec by codec.
`test_unlabelled_tracks.py` covers a TS that an earlier version wrote such
tracks into, where they still are with nothing to say so. It is left as it is,
as the next job took them out. They are told by what their packets hold, in
films FFmpeg wrote and in ones put together packet by packet.
`test_encrypted_files.py` covers a file with an encrypted track, which FFmpeg
copies without what its key needs to open it. A job ruined one as a success, and
AC3 Forge did where only the picture was encrypted; both leave it as it is now. It
pins FFmpeg in that, and that an MP4 says so where ffprobe does not.
`test_lost_tracks.py` covers the count behind both: a finished file that lacks a
track it was made to keep replaces nothing, whatever lost it. A script in
FFmpeg's place takes the track out.
`test_ordered_chapters.py` covers a Matroska whose chapters set the order it
plays in, which an MP4 cannot: it is not converted either. It checks that the
flag is read from the header as mkvextract reads it, wherever a muxer put the
chapters, and the same three places as above. `test_matroska_put_back.py` runs
real jobs on a Matroska of two titled cuts that FFmpeg, or mkvmerge, cannot
write whole: what they drop is put back, and where it cannot be, a file whose
chapters set its order is left as it was. `test_matroska_tag_values.py` covers
what FFmpeg and ffprobe show one of: a tag given more than once, and the file's
own title beside a `TITLE` tag. Real jobs keep them all in a Matroska,
and an MP4 gets the file's own title, with whatever it cannot hold counted as
lost, but not what every program that writes a file writes for itself, such as
the brands of an MP4 that FFmpeg made a Matroska of. `test_mp4_from_matroska.py` covers what else a Matroska written as an MP4
keeps: its show, season, episode, title and date under the MP4's own names, and
one name for a chapter that has several. `test_itunes_tags.py` covers an MP4's own tags as they are in the file,
of which FFmpeg drops or changes some and ffprobe shows some: a job, an AC3
Forge run and a revert put them back byte for byte, or leave the file alone.
`test_regional_keep_lists.py` covers keep list entries with a region or a
script: es-419 keeps Latin American Spanish and drops Spain's, a track
whose file records no region is kept by its language, and so is the audio of a
file with none in the list.
`test_original_language_audio.py` covers keeping the audio a film or series was
made in, from Sonarr or Radarr naming the language to the decision.
`test_subtitles_mp4_cannot_hold.py` covers an FLV's captions, which no MP4 can
hold: the file used to be queued for MP4, and its job failed every time.

**Scanning and the database** — `test_scan_and_cancellation.py`,
`test_scan_stats_and_subtitle_classifier.py`, `test_media_file_deletion.py`,
`test_clear_database.py`, `test_scan_library.py`, `test_scan_routes.py`,
`test_scan_maintenance_routes.py`, `test_settings_persistence.py`,
`test_settings_schema.py`, `test_setting_values.py`, `test_settings_export.py`,
`test_change_log.py`, `test_settings_saved_together.py`,
`test_setting_profiles.py`, `test_unreadable_profiles.py`,
`test_saving_profiles.py`,
`test_backup_restore.py`, `test_exclude_rules.py`, `test_exclude_scan.py`,
`test_cleanup_keeps_unmounted_shares.py`, `test_recheck_scan.py`,
`test_recheck_some_libraries.py`, `test_scan_passes_over.py`,
`test_replaced_file_answers.py`. Real
SQLite, real temp files. `test_media_file_deletion.py` derives the list of tables
referencing `media_files` from the model metadata at runtime rather than
hardcoding it, so adding a table and forgetting to delete from it fails there
by name; `test_clear_database.py` guards the same omission at the other end,
where three tables have been left out of the wipe so far and SQLite's
unenforced foreign keys mean nothing complains. It also covers the wipe being
refused while a job, a forge run, a revert or a scan is running: a job
finishing after one saved its revert point under an id the next scanned file
was given. `test_settings_schema.py` asks
whether a setting is reachable at all — default, accepted key, schema entry and
a UI category that renders its group — after four Recycle Bin settings shipped
with the first two and stayed invisible for a dozen commits. It also checks
that a section the page hides while it is switched off has its switch on the
same page, and keeps what webhooks read then in view.
`test_setting_values.py` covers values of the wrong kind: the settings routes
refuse them, an integer below its minimum included (a negative Job Timeout
stopped every job at once), an import skips and reports them, and a stored
one of the wrong type, which a full backup restore or a hand edit can leave,
is read as the default. It also covers the start converting an old true
or false for `fix_undefined_language` to the three-state value it meant:
read as the default, an old true had become Always Leave.
`test_settings_export.py` covers the settings export: without secrets it
leaves out exactly the four credentials, with them (the default) it writes
them, and the file imports back whole while leaving the target's own
credentials alone.
`test_change_log.py` covers what a person's own changes leave in the log: a
line for each setting changed, by a save, a switch, an import or an abort, and
for Clear Database, Clear Queue and clearing the dry runs, with no value shown
of a setting that should not be posted in public.
`test_settings_saved_together.py` covers several settings in one save or one
import: whatever reads them meanwhile finds all of the new values or none, and
a save the database turns down part-way changes nothing and logs nothing.
`test_setting_profiles.py` covers a library with settings of its own: which
profile a file goes by, and that each of the eight places that decide about a
file follows it. The same film lies in two libraries, of which one has a
profile, with the main settings on something else. One test reads the source
for a place that does not ask for the library's. It also covers the name each
job carries of the profile its plan was made with.
`test_unreadable_profiles.py` covers stored profiles that a hand edit or a
damaged backup has spoiled. Jobs and imports wait rather than go by the main
settings, whatever else would decide a file is refused with the reason, and it
all goes on after a repair. One test reads the source for a route that decides a
file and is not refused.
`test_saving_profiles.py` covers the ways profiles are saved, two routes and an
import of settings: what is refused, and that it then changes nothing, the form
they are kept in, a setting of a later version in one, the way back through an
export, and the line in the log for each change, with none where nothing changed.
`test_recheck_scan.py` covers the re-check scan, which decides files a
routine scan would skip again from their stored tracks, so a settings change
reaches them without running ffprobe on every file as a Force Full Rescan
does. It also pins that both scans notice a file rewritten at the same size,
from its mtime.
`test_recheck_some_libraries.py` covers a re-check of one library or a few. It
goes through the files on record and not through the folders, so a new file waits
for the next scan, and a file that a symlink in another library also leads to is
neither recorded twice nor decided by the wrong library's settings.
`test_scan_passes_over.py` covers what the log says of a folder that two names
lead to: nothing of a library inside another, and a warning where a library's
files go by other settings than its own, with what to do about it.
`test_track_regions.py` covers each track's region, which ffprobe does not
report: read with mkvmerge and stored by a scan, a job, a revert and AC3 Forge.
`test_setting_refs.py` checks that every setting named as a chip in a reason, a
description or a message is one the Settings page shows.
`test_cross_origin.py` covers a page on another site: it can neither read the
settings nor change anything, while Sonarr's and Radarr's webhooks still get in.
`test_replaced_file_answers.py` covers what a file replaced at the same path
does to the answers stored for it: they are forgotten when the file changed on
disk and its tracks differ, and kept through Remuxarr's own jobs, reverts and
forge runs, which store the tracks of the file they wrote.
`test_scan_library.py` covers the walk itself, and mostly one line of it: the
cleanup pass is scoped to the scan paths that are directories right now, so a
scan path that is not there at all keeps every row under it.
`test_cleanup_keeps_unmounted_shares.py` covers the case that line cannot
see: an unmounted share is still there as an empty folder, at the scan path or
below it, and cleanup removed every record under it. It now keeps a missing
file's record when the nearest folder still there on its way up is empty.
`test_scan_routes.py` covers the wiring around that walk: the module-level flag
that allows one scan at a time, whose documented contract is that whoever sets
it either hands ownership to a thread that started or rolls it back themselves.
Break it and every scan, manual and scheduled, is refused until the container
restarts — which is a state the module's own comments record shipping once.
`test_scan_maintenance_routes.py` covers the rest of that module: cleanup,
the orphaned-row endpoints, and the three executor helpers that each open
their own session rather than carry a request-scoped one across a thread
boundary. Three copies of one rule, and the incident behind it is that the
fix was applied to one and missed in another four routes down — so each copy
has its own mutant and its own test.
`test_exclude_rules.py` runs the exclude settings against a real folder tree,
since whether a folder named Extras or Shorts is an extras folder depends on
what is around it: the sitcom Extras and a flat folder of short films are the
two libraries the folder rule is shaped around. `test_exclude_scan.py` follows
a match through a scan, a webhook and the single-file endpoint, including the
records of files a new rule excludes, which go at the next completed scan,
and the endpoint that lists excluded files, which a scan only counts.

**Queue and job lifecycle** — `test_queue_lifecycle.py`, `test_queue_routes.py`,
`test_job_finalisation.py`, `test_history_routes.py`,
`test_manual_review_refresh.py`, `test_startup_recovery.py`,
`test_crash_after_swap.py`,
`test_clean_shutdown.py`, `test_background_tasks.py`,
`test_retry_unreadable_file.py`, `test_retry_probes_first.py`, `test_ask_again.py`,
`test_scan_during_job.py`, `test_encoding_review_rescan.py`,
`test_reads_before_writes.py`.
`test_crash_after_swap.py` stops a real job with a crash after its swap,
part-way through it and before it, then runs startup recovery: a job whose
output was in place used to be failed, and the next scan forgot its answers.
`test_encoding_review_rescan.py` follows an unanswered subtitle-encoding review
through the scans that decide its file again: Re-check queued the extraction
that had failed, and a gate's review replaced the question.
`test_reads_before_writes.py` looks at the database's write lock at each read a
scan, a retry or a language answer makes of a file: the file was recorded, or
its old job deleted, first, so a disk slow to answer kept every other save
waiting until it failed. A job's pickup is covered with them: a language
confirmed or set while the worker read the file was not seen by the job. So is
an answer on the Review page, saved to the review as it stood before the file
was read: with both Apply buttons pressed at once, that failed the request.
`test_scan_during_job.py` runs a Re-check during a real job and over a waiting
one: a review raised mid-job named the tracks as they were before the job, so
an answer landed on another track, and a skip left a waiting job in the queue.
`test_pickup_record_check.py` covers a job picked up with a stored track list
that is out of date: it is decided again from the file.
`test_planned_action_cleanup.py` covers a queue item's plan holding its own
actions only, where a new item could show ones left by an earlier item.
`test_hard_linked_files.py` covers Hold Hard-Linked Files: a job waits while its
file has another link, and what releases it. `test_link_watch.py` covers the
release within seconds of a download being deleted, with real files and links,
and that stopping the app does not wait for the watch.
`test_retry_unreadable_file.py`
retries failed items whose file
ffprobe cannot read, through Retry All and the item's own Retry: both deleted
the failed row and reported nothing wrong. `test_retry_probes_first.py` holds
a retry's probe of the file: both retries probed with the failed row's
delete uncommitted, so every other write in the app waited for ffprobe.
`test_ask_again.py` covers Ask
again, which forgets the answers and confirmations stored for one file and
decides it again, keeps them when the file cannot be read, and decides when
the details window offers it: only when forgetting would change the outcome. Four more follow one job through `worker.py` in
order: `test_worker_loop.py` on the pool that claims it, the three places a
running job is tracked at once, and the pause that holds it while auto-start
is off, `test_job_preflight.py` on the re-decision
against current settings between queueing and execution,
`test_run_job_preflight.py` on the dry-run and disk-space checks made before
FFmpeg is spawned, and `test_post_job_broadcast.py` on the dispatch afterwards.
The last sits directly above `test_post_job_notify.py` under Integrations: that
one pins what each notification loader returns, this one whether the caller
acts on it.

**FFmpeg and staging** — `test_ffmpeg_command.py`,
`test_source_file_preservation.py`, `test_forge_and_staging.py`,
`test_subtitle_extraction_failures.py`, `test_attachment_preservation.py`,
`test_uncopyable_audio.py`, `test_uncopyable_audio_rescan.py`,
`test_subtitle_extraction_routing.py`,
`test_subtitle_cascade_review.py`, `test_staging_progress.py`,
`test_source_changed_mid_job.py`, `test_unfinished_copy.py`,
`test_unreadable_source.py`,
`test_output_name_taken.py`,
`test_existing_subtitle_files.py`, `test_sidecar_renames.py`,
`test_sidecar_restore.py`, `test_timeout_logging.py`,
`test_mp4_track_titles.py`, `test_stream_flags.py`,
`test_quicktime_files.py`, `test_mp4_chapter_track.py`,
`test_timecode_track.py`, `test_data_streams.py`,
`test_recording_signs.py`, `test_creation_date.py`,
`test_forge_creation_date.py`, `test_kept_file_tags.py`,
`test_dolby_vision.py`, `test_ffprobe_path_setting.py`,
`test_temp_dir_choice.py`. Some run a
real subprocess against real temp files; a few need real ffmpeg/ffprobe and
skip when the binaries are absent (CI installs them, so they always run
there).
`test_mkvtoolnix.py` covers which Matroska jobs mkvmerge writes instead of
FFmpeg, and `test_mkvmerge_jobs.py` runs them, with every way back to FFmpeg.
`test_source_changed_mid_job.py` replaces, renames or deletes a file while its
job runs, or as it is picked up: an upgrade Sonarr or Radarr had just imported
was overwritten, deleted, or processed by the old file's plan, and the job was
recorded as a success. Where that ends the read, as on an NFS share, the job was
a failure that blamed the disk.
`test_unfinished_copy.py` covers a film found while it is still being copied
into the library: a pause in the copy was enough for its job to replace it
with the part that was there, as a success. It waits in the queue now, and AC3
Forge refuses it.
`test_unreadable_source.py` covers a film that cannot be read to its end, from a
bad sector or a share that went away: FFmpeg stops there and exits 0, and a job
put the part it had read in the film's place.
`test_attachment_preservation.py` pins the `-map` arguments against the bug
that let every remux, including a pure language re-tag, silently destroy a
file's fonts while reporting success. It also covers Matroska cover art, which
that map never caught: FFmpeg reports it as a video stream, so a job copies it
out and attaches it again, and fails rather than drop it. AC3 Forge does the
same, and maps attachments after the AC3 it encodes: ahead of it, the Matroska
muxer refused every add on an MKV with fonts.
`test_mp4_track_titles.py` covers track titles through a job, an AC3 Forge add
and an undo on an MP4: FFmpeg reads an MP4 title as `name` and writes one only
from `title`, so every title used to be lost.
`test_quicktime_files.py` covers QuickTime movies through a revert and an AC3
Forge undo. No job or Forge add starts on one now that a recording is left as
it is (below), but a revert point or a forged file made before then is still
restored, or undone, as QuickTime. Its helpers make what a released version
left (`_left_by_a_job`, `_left_by_a_forge_add`): the file written with the
QuickTime muxer, as the last release to process one wrote it, or with the MP4
muxer, as the releases before that did, and what the run recorded. The
QuickTime cases in the next three files use them too. A `.mov` normalises
to the `mp4` container, and FFmpeg's MP4 muxer used to write it: the brand
became `isom`, PCM audio's `sowt` sample entry became `ipcm`, and the video
gained an `und` language. A revert or an undo now writes a file whose major
brand is `qt  ` with the QuickTime muxer.
`test_mp4_chapter_track.py` covers an MP4's or QuickTime file's chapter
track through an AC3 Forge add and undo and a revert. FFmpeg shows the track
as a bin_data data stream, and copying it added a junk data track on every
run in an MP4 and made FFmpeg fail in a QuickTime file; it is now left out,
and the muxer writes the chapter track from the chapters.
`test_timecode_track.py` covers an MP4's timecode track, as cameras write
one, through an AC3 Forge add and undo and a revert. FFmpeg's MP4 muxer
cannot copy one, so each failed; it is now left out, and the muxer writes it
again from the video's timecode. A QuickTime file's is still copied, which
keeps its place.
`test_data_streams.py` covers the data streams a camera or phone records:
a job keeps GoPro telemetry, which every job used to drop with no revert
point possible, and a revert gives a QuickTime file's timecode back where
it was. `test_recording_signs.py` covers
a phone's or camera's own recording: an MP4 or QuickTime file with a data
track cameras write, a GPS tag, a device tag or a camera's brand is left as it
is whatever the settings, through the scan, a full rescan and the worker's
pickup, where the signs are read again from the file, raises no Language Review questions, and AC3 Forge neither offers nor
accepts it, though it can still undo an add made before. `real_recordings/probes.json` holds ffprobe's output for 23 real
files, tag values removed, with the signs expected of each written by hand.
`test_creation_date.py` covers the date a file says it was made, through a
job on an MP4 and a Matroska, a conversion to MP4, a job
that also extracts a subtitle, and a revert. FFmpeg copies a file's tags and
then removes that one, so every job used to leave the file undated; for a
phone's or a camera's recording it is the day it was shot.
`test_forge_creation_date.py` covers the same date through an AC3 Forge add
and undo on an MP4 and a Matroska, as Forge builds its own commands.
`test_file_ownership.py` covers a file's owner, group and permissions through
a job, a conversion, both ways of extracting a subtitle, a revert and an AC3
Forge add and undo (issue #65): everything a run wrote belonged to root, with
the mode its umask left. Giving a file to another owner needs root, so CI,
which runs the tests as an ordinary user, checks the mode on real files and
the owner through a recorded `os.chown`.
`test_entrypoint.py` covers the image's entrypoint, which runs the container as
PUID:PGID with UMASK: the database, the recycle bin and the temp directory
given to that user by name and nothing else, then the drop, in the order that
leaves no root group behind; neither set leaving root and every file as they
were; one without the other, or a value that is not a number, stopping the
container. Its unit tests record every call that changes the process, so a run
as root cannot drop the test process itself; one child process runs it for
real everywhere, and one, only as root, drops to 99:100 and gives real files
away.
`test_kept_file_tags.py` covers the check before a job's or a Forge run's
output replaces the file: one that would lose any of the file's own tags is
refused with the file untouched, and a scan does not queue it again while its
plan is the same. A tag whose line breaks alone changed is not lost, and a
blank one is not looked for.
`test_mp4_tag_loss.py` covers finding out, before any job runs, which of a
file's own tags a job writing it as an MP4 would lose (issue #67), held against
what real jobs are refused over, and that the check, which runs FFmpeg, never
runs while a write is held. `test_mp4_tags_shown_twice.py` covers the tags
FFmpeg shows with their level or a language (`MOVIE/COMMENT`, `TITLE-eng`),
which an MP4 holds under the plain name: written there by real jobs, and still
lost where the file has another value by that name. A show's title is not such a
value for an episode's, as the MP4 holds it as its show.
`test_mp4_tag_handling.py` covers Tags an MP4 Can't Hold: each of its three
choices for a Matroska Prefer MP4 Container would convert, a file already MP4
and one that would lose its date left as they are whatever it says, and a
conversion that drops the tags letting exactly those go and being reverted with
them back.
`test_cover_art_removal.py` covers Remove Cover Art (issue #75): which streams
count as covers, a cover alone being enough for a job, real jobs dropping one on
every path that writes it (a kept Matroska through FFmpeg and through mkvmerge,
a conversion, an MP4) with the fonts kept, the revert that gives it back, and a
re-check probing a file scanned before covers were recorded.
`test_cover_tracks.py` covers the same setting for a cover another tool turned
into a video track: what tells one from a real video, and the places that took
every video track to be kept (both commands, the container decision, the Dolby
Vision check, a revert).
`test_dolby_vision.py` covers a Dolby Vision stream through a job, a revert and
an AC3 Forge add and undo (issue #62). A job or a Forge run writing one to an
MP4 asks FFmpeg for its configuration record, which the MP4 muxer otherwise
drops while copying every RPU, and writes Profile 5 as `dvh1` where the
source's tag cannot be kept; a revert writes `dvh1` back into Matroska as
`hvc1`, as FFmpeg refuses `dvh1` there. A run whose output would lose a record
anyway is refused with the file untouched, and a scan queues it again. A
Dolby Vision file keeps its container unless Convert Dolby Vision Files to
MP4 is on, the rest of its plan going ahead, and a Dolby Vision TS that would
stay TS is left as it is, as FFmpeg writes no Dolby Vision into a TS. Its
files carry a record and no RPUs, from FFmpeg's `dovi_rpu` filter; its TS
has the Dolby Vision descriptor put into its PMT after the mux.
`test_stream_flags.py` covers each stream's flags (default, forced,
commentary and the rest) through a job, an AC3 Forge add and an undo. FFmpeg
marks the first of two or more streams of a type default when none is, unless
the command sets a flag itself, so an MKV's first subtitle used to be turned
on. The AC3 a Forge add makes takes its AAC's flags but default, so a file
never gains a second default audio track. A job converting to MP4 keeps which
audio track is the default, as the one the MP4 enables; FFmpeg decides that,
not the job's command, so the test is what shows an FFmpeg upgrade changing
it.
`test_uncopyable_audio.py` covers audio that cannot be stream-copied (corrupt
frames, or packets with no timestamps): the job fails once, in both execution
branches, with a plain explanation, and nothing is re-encoded. It used to be
run again with the audio re-encoded to AAC. One test runs real FFmpeg on a
file with a corrupt AAC packet, so the error the detector reads is FFmpeg's
own. `test_uncopyable_audio_rescan.py` covers the scan side: a full scan or
re-check does not queue such a file again until the file or its plan changes,
and Retry, Ask Again and a webhook still queue it. The last two are the two-pass
and combined-pass halves of one question: which failed extraction is a decision
for a human, and so goes to manual review, rather than a plain failure.
`test_existing_subtitle_files.py` covers extracting a subtitle onto a name
that already holds one: a `.srt` Bazarr downloaded was overwritten, and the
revert point held no copy of it. The Existing Subtitle Files setting now
decides, and the default numbers past the file instead. It also covers a job
that stops short of success after extracting some subtitles: numbering past
its own leftovers gave every failed attempt another `Movie.en.N.srt`, so the
job now removes them.
`test_sidecar_renames.py` covers the subtitles beside a file whose path a
job changes: Sonarr and Radarr recycled every one still at a name they had
linked to the old file, at the rescan Remuxarr asked for after converting
it, so each is renamed to the other form of its language code first, and the
same at a revert that changes the path back. It lists the folder at the
moment the rescan is asked for.
`test_sidecar_restore.py` covers Restore Renamed Subtitle Files, which
puts those names back after a scheduled scan once Sonarr or Radarr reports
the file at its new path: before their scan, the old name is still on
record for the old file and would be recycled.
`test_timeout_logging.py` covers what the container log says when a run
ends. At the job time limit, the remux's log line raised instead and left a
traceback, and the other three left the reason out. Each line also names its
job, whether the run failed or finished, which is how the log viewer finds it
from the job.
`test_application_log.py` covers what reaches the log viewer: the two lines
tracing a file's container are debug lines, which it does not take, each line
has a number of its own, the viewer asks for every line kept, and it knows
every container Remuxarr scans. An API key that is saved is in neither that nor
the container's log, also when the save fails or `REMUXARR_DEBUG` is on.
`test_ffprobe_path_setting.py` runs the tags check, revert capture and
attaching a revert point with `REMUXARR_FFPROBE_PATH` naming an ffprobe and
none on PATH. Those calls ran the ffprobe on PATH instead, so every job
stopped at the tags check and no revert point could be recorded or attached.

**AC3 Forge** — `test_forge_candidates.py`, `test_forge_orchestration.py`,
`test_forge_selection_and_counts.py`, `test_forge_undo_resolution.py`,
`test_forge_keeps_tracks_current.py`, `test_forge_shutdown.py`,
`test_forge_source_changed.py`, `test_forge_unexpected_errors.py`,
`test_forge_undo_identity.py`, `test_forged_ac3_keep.py`.
`test_forge_undo_identity.py` runs a real forge, a job and an undo on a
file that had an AC3 5.1 of its own: once the job had dropped the forged
AC3, undo removed the original's and could leave a file with no audio.
`test_forge_keeps_tracks_current.py` runs a real forge add and undo
with a job waiting for the same file: the stored track list stayed as it was
before the rewrite, so the job left out a just-added AC3, or mapped a removed
one and failed. It also runs an add queued before a job shifted the file's
tracks, which used to copy the wrong track instead of building an AC3, and
an add for a file whose stored container is empty, which was forged as
Matroska whatever the file was.
`test_forge_shutdown.py` stops the real worker loop while a forge run is in
progress. A stop used to leave the run going until the event loop was torn
down, and the next start failed it as a crash, though the file was
untouched.
`test_forge_source_changed.py` replaces or deletes the file while a real
forge add or undo is running, or as it begins, as
`test_source_changed_mid_job.py` does for a job: the run used to swap its
output in regardless, overwriting an upgrade Sonarr had just imported or
writing a deleted file back.
`test_forge_unexpected_errors.py` injects an error where a forge run had no
handling for one. Before the file was touched the job stayed at Processing
until the next start; after the add, the restart failed it and a second add
gave the file two AC3 tracks.
`test_forged_ac3_keep.py` covers a scan of a forged file: the AC3 is kept
whenever a kept audio track has its language. Keep Default Audio and the
last-resort fallback used to keep the AAC and not its copy, so the next scan
removed the track Forge had just added.
`test_forge_matroska_metadata.py` covers what only Matroska holds, through an
add and an undo: regions, chapter editions and tags at other levels, which
FFmpeg drops, are put back.

**Integrations** — `test_webhook_paths.py`, `test_webhook_enable_scope.py`,
`test_rename_tracking.py`, `test_webhook_intake.py`, `test_arr_client.py`,
`test_arr_webhook.py`, `test_arr_notifications.py`,
`test_arr_quality_restore.py`, `test_plex_client.py`, `test_scheduler.py`,
`test_plex_on_import.py`, `test_plex_after_review.py`, `test_email_notify.py`,
`test_post_job_notify.py`.
`test_rename_tracking.py` covers a file Sonarr or Radarr renames keeping its
record, and the sidecars renamed with it being followed: in its review flags,
and in its revert points, where a revert finds the sidecars it takes away.
`test_arr_quality_restore.py` covers putting a file's quality back after a
container change replaces it, and its fixture is the real history of one
movie that this happened to — two deletion records newer than the import
that matters, a grab, and a three-week-old import at the same path the file
returns to. An invented fixture would have agreed with every wrong answer.
`test_arr_connection_check.py` covers the Test buttons beside the Sonarr and
Radarr settings, for a key they reject.
`test_arr_webhook.py` covers the Add Webhook button below them, and that the
log gets neither the address given nor Sonarr's words, which can repeat it. Its
stand-in for Sonarr calls our webhook route back while the button's own request
waits, as the real one does.
`test_arr_client.py` covers only the *arr HTTP client's GET and PUT surface,
the per-verb wiring, and a request of each kind arriving whole through a
redirect: the rules all three verbs share — the base_url rstrip, the API key
header, the timeout, errors propagating — are pinned through `arr_post` next
door, and sharing one request builder means they are pinned once rather than
three times. The last two are the two
halves of a notification: `test_email_notify.py` covers the SMTP send path,
and `test_post_job_notify.py` covers the layer in `worker.py` that decides
whether Sonarr, Radarr or Plex are told anything at all and with which URL
and key. `test_plex_on_import.py` covers the imports that decision never
sees, because no job that changes the file follows them: one that needs no
changes, or one the exclude settings match. Those tell Plex as soon as the
queue attempt has run. `test_plex_after_review.py` covers the same for a
review: a newly found file whose review ends with nothing to change it, by
an answer, a Skip or a Language Review answer, tells Plex once the answer is
saved. Both pin that nothing is sent while dry run is on. The email circuit
breaker's own decision lives in `test_assorted_regressions.py`.

**Live updates** — `test_ws_manager.py`, `test_ws_broadcast_threadsafe.py`. The
WebSocket hub every UI event leaves through: connection bookkeeping, the
fan-out and its pruning of sockets whose tab has gone, the `/ws` endpoint that
registers one, and the hand-off scan and revert use to broadcast from a worker
thread onto the loop that started them. The event list in `ws_manager.py`'s
docstring is read against every payload in `app/`, so an event or a key added
to one and not the other fails.

**Release notes** — `test_release_notes.py`. The endpoint the update dialog
reads and the version hash that decides whether it is shown at all. The failure
it guards is silence: a release that renames someone's settings and says
nothing.

**Language review** — `test_audio_language_review.py`,
`test_subtitle_language_review.py`, `test_language_review_isolation.py`,
`test_subtitle_rename.py`, `test_font_attachment_review.py`,
`test_font_attachment_pipeline.py`, `test_review_reason.py`,
`test_answers_follow_tracks.py`, `test_language_answer_during_job.py`,
`test_subtitle_answer_during_job.py`, `test_review_keeps_language_flags.py`,
`test_undefined_audio_confirmation.py`, `test_answered_sidecar_removal.py`,
`test_language_answers_together.py`.
`test_subtitle_rename.py` covers what the others cannot reach: an
extracted subtitle is no longer in the mux, so a language chosen in review has
to rename the file on disk rather than re-extract the track, and the filename
is what Plex reads. `test_answered_sidecar_removal.py` covers the other
outcome: one answered in a language Keep Subtitle Languages does not keep is
removed, as the track would have been dropped had it been answered before its
job, unless a revert point records it as changed since the job wrote it.
`test_font_attachment_review.py` covers the third review gate: a file carrying
embedded fonts, which only Matroska can hold and which its styled subtitles
reference by name. Extracting the styled tracks flattens ASS to SRT, so text
positioned over a sign in the picture ends up at the bottom of the screen, and
converting to MP4 then drops the fonts; the gate asks only while extraction is
on. It tests the gate alone, on dicts built by hand, and that is how
the gate shipped never firing: the count it keys on was probed and then
dropped by all three callers. `test_font_attachment_pipeline.py` covers the
path from the probe to the gate instead — the scanner, the worker at job
pickup, and the queue endpoints — with only the probe replaced. `test_review_reason.py` covers the field that says WHICH gate
raised a review, after two endpoints were found inferring it from whether a
flagged-subtitle payload existed — an inference both of their docstrings had
warned would break the moment a second subtitle-review trigger appeared.
The font gate is that trigger, and nothing about it fails. The same module
covers the scanner and the worker recording that field, which they did not at
first: every review they raised came out unlabelled, and both bulk endpoints
read an unlabelled review with flagged tracks as an image-subtitle one.
`test_answers_follow_tracks.py` covers what happens to the answers given in
review when Remuxarr rewrites the file. They are keyed by what a track is plus
which one it is among identical tracks, and a job that drops the first of two
identical tracks renumbers the second: at the next full scan the dropped
track's Remove landed on the subtitle the user had kept, and a language answer
moved to the other audio track. A job now carries each answer to the track it
was given for and a revert carries it back. `test_job_finalisation.py` and
`test_revert_multiple_jobs.py` pin the two places that do it.
`test_language_answer_during_job.py` covers a language answered while the
file's job runs. The job had already decided, and when it ended it recorded the
file's new size and mtime, so no delta scan looked again: the question was gone
and only a Full Scan applied the answer. It runs the real worker and scanner,
and does the same with a confirmation taken back by Clear Confirmation.
`test_subtitle_answer_during_job.py` covers the subtitles that job extracts,
for which looking again was not enough: they have left the file, and their
answers were dropped with them. The end of the job renames or removes their
files now, and the tests give the answer at each moment of a real job, the
milliseconds in which it is recorded included.
`test_review_keeps_language_flags.py` covers a file sent to manual review
while it has language questions. The review decision carries no language
findings, so the scan and the review answer leave the questions alone, and
the file is then in two sections of the Review page at once.
`test_undefined_audio_confirmation.py` follows Confirm correct on a file's
untagged audio, and Clear acknowledged, through a real scan each time: the
answer has its own switch, kept apart from the one for a wrong language.
`test_language_answers_together.py` covers the route that takes both lists'
answers in one request: a file gets one job whatever its languages, and an
answer held while its film was deleted does not reach the film that takes over
its ids. A question that goes while the request runs is passed over, and the
files after it are still answered.

**Revert to original** — `test_revert_manifest.py`, `test_revert_capture.py`,
`test_revert_restore.py`, `test_revert_execution.py`,
`test_revert_multiple_jobs.py`, `test_revert_match.py`, `test_revert_routes.py`,
`test_revert_created_files.py`, `test_revert_retagged_capture.py`,
`test_revert_timing.py`, `test_revert_no_sidecar.py`,
`test_revert_start_codes.py`, `test_recycle_bin.py`,
`test_retention_sweep.py`, `test_staging_hook.py`, `test_schema_migration.py`,
`test_deployment_config.py`. The failure this feature has to avoid is not a
crash: it is a revert that succeeds and quietly rebuilds the file wrong.
Several of these therefore run real ffmpeg end to end —
capture from a real file, revert from the result, compare stream by stream —
because the bugs found here (the wrong audio track stored, stream indices off by
one past the first attachment, MP4 metadata residue) all produced valid,
playable files and argv-level assertions saw nothing amiss.
`test_revert_created_files.py` is the same failure one step out from the mux: a
revert re-embeds the subtitles extraction wrote beside the media, so leaving
those files gives every subtitle twice, while deleting every `.srt` next to the
media would take out the ones that predate Remuxarr.
`test_revert_retagged_capture.py` covers capture following each kept track to
where the job put it. Matched by metadata, a kept track the job had just tagged
with a dropped track's language was taken for the dropped one, the sidecar
stored the wrong track, and a revert gave back the kept track's content twice.
It compares every restored stream's packets, since the metadata is right
either way. A track an earlier job stored is not looked for in what a later run
writes: the AC3 a Forge add makes was taken for a dropped one, which
`test_revert_multiple_jobs.py` checks through the real Forge.
`test_revert_match.py` covers matching a point to a file by hand. The file a job
left is known by its fingerprint alone: comparing its tracks or its runtime as
well refused some renamed ones, which `test_revert_multiple_jobs.py` checks with a
real job, rename and revert.
`test_revert_after_date_change.py` covers a file whose date alone has moved, as
Sonarr's and Radarr's Change File Date moves it: its revert point still counts.
`test_revert_cover_art.py` covers a Matroska's cover coming back as the
attachment it was, not as a video track.
`test_revert_point_matroska.py` covers what a revert point records of a Matroska
that ffprobe cannot see, and `test_revert_matroska_record.py` the revert writing
it back: chapters, tags, the IDs tags point at and the title.
`test_revert_encoder_delay.py` takes a Matroska through an MP4 and back, and
compares what is heard: the start-up samples its audio said to skip are marked
again, not played.
`test_revert_start_codes.py` takes H.264 and HEVC from an AVI and a WMV through
an MP4 and back. The MP4 stores them another way, which FFmpeg refuses in an AVI
under the tag H264 and otherwise writes without a word: the revert failed, or
gave back video that was broken or could not be read.
`test_revert_timing.py` compares every restored stream's packet times with
the original's, relative to the video. A restore, and a later job's capture,
read streams from two files of one timeline, and FFmpeg moved each file back
by its own start time: a sidecar holding fonts beside its subtitles starts at
its first subtitle line, so they came back early by that much. A data stream
kept in a TS came back early by its own start, which FFmpeg took for the
start of the second opening of the file that reads it. The packets were right
either way, which is all the other revert tests compared. A track the job
removed that started before every track it kept still came back late by the
difference, and an MP4's removed AAC 21 to 23 ms late, until capture recorded when
each stream's first packet was and the restore placed each file by it. The
tests from before that also run as a point recorded without those times,
which is still restored the old way.
`test_deployment_config.py` also checks the build beyond the recycle volume.
Among other things, CI and the image install the frontend with `npm ci`, from
a lockfile that matches `package.json`: both ran `npm install`, which ignored
the lock, and it fell so far behind that `npm ci` refused it.
It holds the guides to the code too, and `DOCKERHUB.md`, the short version of the
README that Docker Hub shows, to the README: the same sections, names and compose
example, links that work from there, and no more than the 25,000 bytes Docker Hub
takes. The README leaves its detail to the pages in `docs/`. Each has to be linked
from it, every link between the guides has to lead somewhere, and the pages have
to give settings the names and defaults the app does. A setting that decides what
happens to a file has to be in one of the guides, and so do the codecs that fit an
MP4. No paragraph of theirs is over 80 words.

**Sample library** — `test_sample_library.py` runs the real pipeline against a
fixed set of probed media files (`tests/sample_library/`) and compares against
recorded golden decisions.

**Cross-cutting regressions** — `test_assorted_regressions.py`,
`test_robustness_fixes.py`, `test_timestamp_roundtrip.py`,
`test_spa_fallback_security.py`, and `test_health_build_identity.py`. These are
grouped by the incident that prompted them rather than by the module they touch,
so they span several areas each.

**The suite itself** — `test_run_directories.py`, `test_revert_lock_guard.py`,
`test_module_attribute_guard.py`. The first checks that every process a run
starts gets a directory of its own. The other two run pytest on tests that break
one of `conftest.py`'s rules, leaving the revert lock held or an app module
changed, and expect each to fail by name.

## How these tests are written

Coverage percentage is not the measure used here. Several modules in this
project once sat at high coverage while the code underneath was completely
unprotected — one module reported 100% branch coverage on 41% of its lines
because only a single pure helper was exercised, and the hook body it lived
beside had no tests at all.

So the standard is **mutation testing**: a deliberate change is made to the
production code, and the suite must fail. Tests here are added only once a
specific mutation kills them, and the mutations that no other test catches are
recorded in the file docstrings. Where a mutation cannot be killed because it
genuinely changes nothing observable, that is written down as an equivalent
mutant rather than papered over with a test that only appears to guard it.

Two failure modes this has caught, both of which read as coverage:

- A test that re-implemented the logic it was checking inside its own body and
  never called the production function — it passed regardless of what the app
  did.
- Tests asserting only on a spy, never on the resulting DOM or database state,
  so a value could be committed correctly while the user was shown something
  else entirely.

### Lines left untested on purpose

It follows from the above that some lines should stay uncovered, and a
coverage report will keep pointing at them. A line is left alone when no
mutation of it produces a failure a test could meaningfully assert on —
which is a different question from whether the line is important.

The recurring shapes, so the next reader does not re-derive them:

- **One-line reads of module state**, like the worker's paused flag and active
  job count. A test can only restate the implementation, and any mutation is
  either equivalent or absurd.
- **Log-only branches**, where the code catches something, writes a warning and
  carries on — removing the original after a container change, the
  emergency-cleanup handler of last resort. The only assertion available is
  "it did not crash", which the surrounding tests already establish.
- **Guards whose real caller is covered elsewhere.** The worker loop's
  `CancelledError` break is reached through `stop_worker`, which
  `test_clean_shutdown.py` drives; asserting it directly means cancelling a task mid-iteration to check
  that nothing escaped.
- **Short-circuits whose only observable difference is on input nothing
  sends.** `broadcast_json` returns early when no client is connected. With an
  empty connection list the send loop never runs and the prune list is empty
  either way, so removing the return differs only on a payload `json.dumps`
  cannot serialise — and every caller passes a plain dict. A test would pin
  the accident that broadcasting garbage to nobody happens to be silent.

Two things worth keeping straight. This is not a licence to skip anything
awkward to reach — every one of these was checked by asking what a wrong
version would look like, and the answer was "nothing a test can see". And
coverage is still useful as a *finder*: a block sitting at zero is a reliable
signal that nothing exercises it, which is how most of the units above were
picked. It is the target that is wrong, not the tool.

## Running it

From a checkout of the repository, with FFmpeg and MKVToolNix on `PATH`:

```bash
pip install -r requirements.txt -r tests/requirements-test.txt
pytest

cd frontend && npm ci && npm test
```

The tests that run those tools skip without them, though not all do: some fail
instead. Use the versions the `Dockerfile` pins: another FFmpeg can fail tests
too, for the reasons `.github/workflows/ci.yml` gives.

`pytest -n auto` runs the backend suite across one process per CPU, as CI
does, in about half the time on two CPUs. A plain `pytest` stays in one
process, which suits a single file and which `-s` and `--pdb` need, so `-n`
is not in `pytest.ini`.

The suite runs from a checkout only. The image holds the app and its built
frontend, not `tests/`, so there is nothing to run inside a deployed
container.

## Release notes are part of the change, not a step after it

`RELEASE_NOTES.md` in the repo root holds what has changed since the last
merge to `main` that a **user** would notice. The app serves it at
`/api/release-notes/` and shows it once, as a dialog, when the content
changes.

If a change alters what a user sees, add a line **in the same commit**. If
it does not — refactors, tests, lint, internal fixes with no visible
symptom — add nothing. The file's own header comment has the full test for
what qualifies; the short version is that it is written for someone running
the container, not for whoever reviewed the diff.

The same comment has the cycle, and when released entries are cleared. Read it
there before clearing any: it is not repeated here, where a copy of it once
fell out of step.

## Conventions

- No inter-file ordering dependence: any file can be run alone.
- Module-level state (caches, refresh keys, worker globals) is reset by an
  autouse fixture wherever it exists, since a leaked entry can make a broken
  lookup look like it works. The test must still end with the state it
  found, which a reset through monkeypatch gives: conftest's guard fails one
  that does not.
- `pytest.ini` sets `filterwarnings = default`, so new warnings are visible
  rather than swallowed. **A clean run now prints no warnings at all**, which
  is what makes that setting worth having: anything in the summary is new and
  worth reading. Warnings that used to be permanent are gone rather than
  filtered, and `pytest.ini` turns each into an error, so that it cannot come
  back unnoticed; its comments say what each one guards. The first three were
  Pydantic's class-based `Config` (now `SettingsConfigDict`), Starlette's
  `httpx` deprecation (the test requirements install `httpx2`, which is the
  backend it asks for), and an un-awaited `broadcast_json` coroutine that a
  test double in `test_revert_routes.py` was dropping on the floor.
  Suppressing any of them in `pytest.ini` would have been the wrong
  fix: two were real deprecations with a real end date, and the third was a
  mock that did not behave like the function it replaced.
- Frontend tests wait on rendered state rather than on a spy's call count. The
  counter increments when a request is *issued*; the state lands later, and
  waiting on the counter produces a race that passes locally and fails on
  slower CI.
