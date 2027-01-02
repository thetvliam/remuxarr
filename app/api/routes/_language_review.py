"""
Language Review API — shared implementation
===========================================
Builds the router served at both /api/audio-language-review and
/api/subtitle-language-review, and holds what applies an answer
(apply_answers), which language_answers.py calls for both lists at once.

WHY THIS EXISTS
---------------
audio_language.py and subtitle_language.py were separate modules whose logic
was, measured by AST with docstrings stripped, 100 lines each differing by a
single log message. Everything else that differed was mechanical: which flag
table to query, which MediaFile column to write, and the route prefix.

That is not a cosmetic complaint. The comments in those files record the same
bug being found and fixed twice — the "processing" QueueItem hazard below, and
the arr-ID preservation below that — because a fix applied to one copy had no
effect on the other. The duplication was actively costing correctness.

WHAT IS STILL SEPARATE
----------------------
The two review types are genuinely different things and their documentation
says so: a subtitle flag always originates from an UNDEFINED tag that
fix_undefined_language's "always_ask" mode declined to guess, while an audio
flag has two causes — a DEFINED but non-preferred language, or an undefined
one that the same always_ask mode flagged. (This paragraph used to claim an
audio flag was always the defined case; that stopped being true when
always_ask started flagging audio, and AudioLanguageFlag.detected_language
can hold "und".) That difference lives in LanguageReviewKind, including the
endpoint descriptions, so the OpenAPI schema still explains each one on its
own terms rather than generically.
"""
import json
import logging
import os
import re
from collections import deque
from dataclasses import dataclass
from types import SimpleNamespace
from typing import NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.api.profiles_gate import needs_readable_profiles
from app.core.answered_subtitles import _remove_if_not_kept, _rename_extracted_subtitle
from app.core.scanner import (ANSWER_COLUMNS, CONFIRMATION_COLUMNS, ScanStats,
                              _load_track_answers, _lock_if_unchanged, _process_file,
                              probe_ahead, _track_to_dict, descriptors_by_stream)
from app.core.langcodes import canonical
from app.core.hard_links import job_is_held
from app.core.plex import refresh_in_background
from app.core.profiles import settings_for
from app.core import revert_lock
from app.database.models import MediaFile, QueueItem, Track
from app.database.session import get_app_settings, get_db

logger = logging.getLogger(__name__)


class ApplyRequest(BaseModel):
    # Flags, not files. A file can have several undefined subtitle tracks
    # and each needs its own answer, so a file id can no longer say which
    # one is meant. Audio flags are per track as well.
    flag_ids: list[int]
    target_language: str


class IgnoreRequest(BaseModel):
    file_ids: list[int]


@dataclass(frozen=True)
class LanguageReviewKind:
    """Everything that genuinely differs between the two review types."""

    slug: str                          # "audio" | "subtitle" — used in log lines
    prefix: str                        # route prefix
    tag: str                           # OpenAPI tag
    flag_model: type                   # AudioLanguageFlag | SubtitleLanguageFlag
    overrides_attr: str                # MediaFile column holding the JSON answers
    ignored_attr: str                  # MediaFile boolean column for "confirmed correct"
    list_description: str
    apply_description: str
    ignore_description: str
    # (origin, MediaFile boolean column) pairs, for a flag table whose rows
    # say where they came from. Empty means every flag answers to
    # ignored_attr. A tuple rather than a dict so the frozen dataclass stays
    # hashable. See _switches_for.
    origin_switches: tuple[tuple[str, str], ...] = ()


def _switches_for(kind: LanguageReviewKind, flags) -> set[str]:
    """
    The MediaFile columns that record an answer to these flags.

    Audio flags record where they came from (AudioLanguageFlag.origin), and
    each origin has its own switch: a language mismatch answers to
    audio_language_ignored, an untagged track to
    und_audio_threshold_acknowledged. They are kept apart so that taking
    back one kind of answer — Clear acknowledged, for untagged tracks — cannot
    undo the other on the same file, such as a Japanese track confirmed as
    correctly Japanese.

    With no flags left (the page was open across a rescan that cleared
    them), the answer falls back to ignored_attr, as it did before origins
    existed: there is nothing to say which question the user meant, and the
    file they selected is still honoured.

    An origin missing from the kind's pairs raises KeyError rather than
    being guessed at. Only code writes the column, so a new origin arriving
    without its switch is a bug for the tests to find.
    """
    if not kind.origin_switches or not flags:
        return {kind.ignored_attr}
    by_origin = dict(kind.origin_switches)
    return {by_origin[flag.origin] for flag in flags}


def row_stamp(row) -> str | None:
    """
    When a question or a file's record was created, as the lists send it.

    With its id this names one row for good. The id alone does not: SQLite
    gives the id of a deleted row to the next one when it was the newest, for
    both tables. Measured with the real app: a film was deleted while an
    answer for it was held, the next film added took its file id and its
    question's id, and the answer was stored for that film.
    """
    return row.created_at.isoformat() if row.created_at else None


def checked_language(value: str, field: str) -> str:
    """
    The code an answer is stored and written as, or a 400 naming the field
    it came in. Called for every answer before anything is written, so a
    request with one bad code in it changes nothing.
    """
    lang = value.strip().lower()
    if not lang:
        raise HTTPException(400, f"{field} cannot be empty")
    # The page now picks this from a list (LanguageSelect.jsx), but the
    # box behind it used to be free text, and whatever was typed went
    # straight through: persisted as the override, interpolated into the
    # extracted subtitle's filename, and handed to FFmpeg as
    # -metadata:s:a:N language=... . That filename is what Plex reads, so
    # "english" quietly mislabels the track it was meant to fix. Checked
    # here still, as a code can be typed there and a script can send
    # anything.
    #
    # A shape check rather than a whitelist: a code the tables in
    # langcodes do not know is still a code someone may mean. Two or
    # three ASCII letters covers every valid ISO 639-1 and 639-2 code
    # and excludes everything that has no business in a filename.
    if not re.fullmatch(r"[a-z]{2,3}", lang):
        raise HTTPException(
            400,
            f"{field} must be a 2- or 3-letter language code, not {value!r}",
        )
    # Stored and written as ISO 639-2/B. A two-letter answer was written
    # into the file as given, and MP4 cannot hold one: FFmpeg wrote no
    # language at all, the track stayed undefined, and every Force Full
    # Rescan queued the same correction again.
    return canonical(lang)


class Answer(NamedTuple):
    """A language for one question: which question, of which file, asked when
    (row_stamp), and the code it was given (checked_language)."""

    kind: LanguageReviewKind
    flag_id: int
    file_id: int
    flagged_at: str | None
    language: str


def answer_for(db: Session, kind: LanguageReviewKind, flag_id: int, language: str) -> Answer | None:
    """
    An answer for the question that has this id now, or None when there is
    none. Reads two columns and not the row: apply_answers reads that at its
    file's turn, which can be long after.
    """
    Flag = kind.flag_model
    found = db.query(Flag.file_id, Flag.created_at).filter(Flag.id == flag_id).first()
    if found is None:
        return None
    return Answer(kind, flag_id, found.file_id, row_stamp(found), language)


def _question(db: Session, answer: Answer):
    """
    The row an answer is for, as it is now, or None when it has gone or its id
    has been given to another question.

    Out of the session: every commit makes a session's rows be read again at
    their next use, and one deleted in between raises ObjectDeletedError
    there. What a file's turn does with the row, it does with what it was when
    the turn began.
    """
    Flag = answer.kind.flag_model
    flag = db.query(Flag).filter(Flag.id == answer.flag_id).first()
    if flag is None or row_stamp(flag) != answer.flagged_at:
        return None
    db.expunge(flag)
    return flag


def _has_job(db: Session, file_id: int, *statuses: str) -> bool:
    """Whether the file has a job in one of these states."""
    return (db.query(QueueItem.id)
              .filter(QueueItem.file_id == file_id, QueueItem.status.in_(statuses))
              .first()) is not None


def _slugs(kinds) -> str:
    """Which lists these are, for a log line."""
    return " and ".join(dict.fromkeys(kind.slug for kind in kinds))


def apply_answers(db: Session, answers: list[Answer]) -> dict:
    """
    Store these language answers, settle their questions and queue the files
    again.

    Shared by the apply route of each list and by the one that takes both
    lists' answers together (language_answers.py). Each file is handled once,
    with every answer given for it, whatever the languages and whichever list
    each is from, so it gets one job.
    """
    app_cfg = get_app_settings(db)
    dry_run = app_cfg.get("dry_run_mode", False)
    # Reported back so the caller can say so. Everything below still
    # happens under dry run except the two steps that touch the disk or
    # discard the question, which leaves an apply that looks from the
    # response alone exactly like a real one.
    # "deferred" lists files whose job is running: the choice is saved
    # and applied once the job finishes, so they are neither applied now
    # nor an error. They were reported as errors, and the Review page
    # turned that into a red "not updated" toast.
    results = {"applied": 0, "errors": [], "deferred": [], "dry_run": dry_run}
    # "removed" lists the extracted subtitles an answer removed, as their
    # language is not kept (_remove_if_not_kept), for the Review page to say
    # so: it deletes a file, which a rename never did. Audio has no sidecars,
    # so nothing is ever listed for it.
    results["removed"] = []
    # Questions that went before their file's turn came: settled by another
    # tab, a scan or a finished job. Not errors, as there is nothing left to
    # answer.
    results["gone"] = 0
    # New files this leaves with nothing to change them, or with a job
    # that is held, for Plex once everything is committed. See queue.left_alone_after_review.
    left_alone: list[str] = []

    # Group the flags by file before doing anything.
    #
    # The request is a list of questions, but almost everything below is
    # per-FILE work: one override blob for each list, one queue-item cleanup,
    # one reprocess. Iterating flags directly did all of it once per flag,
    # so three undefined subtitles in one file meant three ffprobes and
    # three queue-item churns to apply one file's worth of correction —
    # each iteration deleting the pending item the previous one had just
    # created. It also made "applied" count flags while the UI's toast
    # says files, reporting "3 files" for one.
    #
    # Audio and subtitle flags of one file go in one group for the same
    # reason: handled apart, the job queued for the first could be running
    # by the time the second came round, and the file was then written twice.
    #
    # Insertion order is preserved so errors still surface in the order
    # the user's selection implied.
    by_file: dict[int, list[Answer]] = {}
    for answer in answers:
        by_file.setdefault(answer.file_id, []).append(answer)

    turns = deque(by_file.items())
    while turns:
        file_id, given = turns.popleft()
        media = db.get(MediaFile, file_id)
        if not media:
            results["errors"].append({"file_id": file_id, "error": "File not found"})
            continue
        # A conversion removes the original before its job is recorded, so a
        # file whose job is running can be missing under the name it is
        # recorded by. Its answers are stored all the same, for the end of
        # that job to carry out.
        if not os.path.exists(media.path) and not _has_job(db, file_id, "processing"):
            results["errors"].append({"file_id": file_id, "error": "File no longer exists on disk"})
            continue

        # Each question as it is now, and not as it was when the request came
        # in. They were all read at the start, and a request over a season
        # takes a while: one settled meanwhile failed the whole request at its
        # file's turn. Measured with the real app, 60 files and another tab
        # confirming one of them: a 500, with 40 done and 19 never reached.
        asked = []
        for answer in given:
            flag = _question(db, answer)
            if flag is None:
                results["gone"] += 1
            else:
                asked.append((answer.kind, flag, answer.language))
        if not asked:
            continue
        flags = [flag for _, flag, _ in asked]

        # Persist the override and commit it on its own, separately from
        # the reprocess attempt below. The user's language CHOICE should
        # stick even if this specific attempt to act on it fails for some
        # unrelated reason (a transient probe error, a genuinely broken
        # file, etc.) — a later retry, or the next scheduled scan, will
        # then pick the override up automatically without the user
        # needing to re-select it.
        # Stored against what each track is, not the stream it sits at
        # today: positions move when the file is processed, and an answer
        # keyed by one would later land on whichever track had taken that
        # number (scanner.descriptors_by_stream).
        #
        # A flag naming a stream the file's tracks no longer have means
        # the file was re-probed under the page: the answer cannot be
        # tied to anything, and the flag itself describes a track that
        # may be gone. The file is reported and left alone, flags and
        # all, rather than half-answered — the same choice the two
        # guards above make.
        descriptors = descriptors_by_stream(
            [_track_to_dict(t) for t in
             db.query(Track).filter(Track.file_id == media.id).all()]
        )
        # A flag naming no current track is two different situations, and
        # only one of them is a problem.
        #
        # An extracted subtitle is the ordinary case: extraction takes the
        # track out of the mux, and the row is kept alive on purpose
        # because the sidecar's name is then the only thing left that can
        # carry the language (scanner._upsert_language_flags says so where
        # it declines to delete these). Answering one renames that file —
        # the whole point of the question — and stores nothing, because
        # there is no track in the file for an answer to describe.
        #
        # A flag with no track and no sidecar is the stale case: the file
        # was re-probed under the page and this row describes something
        # that is not there in any form. That file is reported and left
        # alone, flags and all.
        #
        # A track still in the file can have a file at the path its question
        # records, too. That is where its job is to write the subtitle, so
        # while one is waiting or running the file is not for an answer to
        # touch. It can be one of the user's own, whose name Existing Subtitle
        # Files lets the job take (Replace, Embedded first), or one the job
        # has written already, as a job with nothing to do but extract writes
        # them before the video. The first was renamed to a language nobody
        # had given it. The second is found again by its name, to take it away
        # if the job fails or is reverted, and renamed it stayed beside a
        # video that still held the subtitle.
        #
        # With no such job, the question can be one that was not moved when
        # its track left the file (rekey_language_flags), as after a job whose
        # file could not be probed. Another track has its position by now, and
        # the file is its own.
        in_file, extracted, stale, displaced = [], [], [], []
        for flag in flags:
            sidecar = getattr(flag, "extracted_path", None)
            on_disk = bool(sidecar) and os.path.exists(sidecar)
            if flag.stream_index in descriptors:
                in_file.append(flag)
                if on_disk and not _has_job(db, file_id, "pending", "manual_review",
                                            "processing"):
                    displaced.append(flag)
            elif on_disk:
                extracted.append(flag)
            else:
                stale.append(flag)

        # The end of a job moves a file's questions, tracks and stored answers
        # together, holding SQLite's write lock (worker._finish_job). The lock
        # is taken here as well, so that a job ends before the reading above
        # or after the storing below, and never between the two. After, it
        # reads the answers stored here and carries them out. Before, the
        # record has changed since it was read, and the file's turn starts
        # again: an answer for the tracks from before a job, stored after it,
        # went to another track.
        if not _lock_if_unchanged(db, media):
            db.rollback()   # lets go of the lock
            results["gone"] -= len(given) - len(asked)   # counted again
            turns.appendleft((file_id, given))
            continue

        if stale:
            db.rollback()   # lets go of the lock
            results["errors"].append({
                "file_id": file_id,
                "error": (
                    f"Track {', '.join(str(f.stream_index) for f in stale)} "
                    f"is not in this file any more — it may have been "
                    f"re-probed"
                ),
            })
            continue

        # Under the lock too, as another request can have stored an answer
        # for this file, or confirmed it, since the record was read.
        db.refresh(media, ANSWER_COLUMNS + CONFIRMATION_COLUMNS)
        for kind in dict.fromkeys(kind for kind, _, _ in asked):
            # Each list has a column of answers and switches of its own.
            of_kind = [(flag, lang) for k, flag, lang in asked if k is kind]
            stored = [(flag, lang) for flag, lang in of_kind if flag in in_file]
            if stored:
                existing_overrides = _load_track_answers(media, kind.overrides_attr)
                for flag, lang in stored:
                    existing_overrides[descriptors[flag.stream_index]] = lang
                setattr(media, kind.overrides_attr, json.dumps(existing_overrides))
            # A previous Ignore shouldn't stick once the user has explicitly
            # chosen a language — that's a more specific, more recent decision.
            # Only the switch for the questions answered here: choosing a
            # language for a mismatch says nothing about undefined tracks.
            for attr in _switches_for(kind, [flag for flag, _ in of_kind]):
                setattr(media, attr, False)
        db.commit()

        # Both of the steps below are skipped under dry run, and they
        # have to be skipped together.
        #
        # The rename is the obvious half: Dry Run Mode's own description
        # is "do NOT execute FFmpeg or modify any files", and it ships
        # ON so a new install's first scan is a complete preview. dry_run
        # used to reach _process_file and nothing else, so answering a
        # language renamed a sidecar on disk in the one mode that
        # promises not to.
        #
        # Deleting the rows is the half that is easy to leave behind, and
        # skipping only the rename is worse than doing neither. The row
        # is what keeps the question being asked, and by review time the
        # track has been extracted OUT of the mux — a rescan reports no
        # mismatch, so nothing recreates it. The sidecar would keep "und"
        # in its name permanently with no remaining way to correct it,
        # which is a preview quietly consuming the thing it previewed.
        #
        # The override a few lines up is deliberately NOT gated. It is a
        # decision rather than a file, it is already committed on its
        # own, and it is what makes the correction land once dry run is
        # turned off. Nor is the _process_file call below: populating the
        # queue with planned actions is what dry run is FOR.
        if not dry_run:
            # Rename the extracted sidecars, if these tracks have any.
            #
            # The override alone cannot fix it. An extracted subtitle has
            # been taken OUT of the mux, so the reprocess below has no
            # track left to re-extract under the corrected name — the
            # file keeps "und" in its name permanently, which is what
            # Plex reads. Renaming here is the only point at which the
            # correction can reach it.
            #
            # An extracted track whose sidecar did not end up carrying the
            # language keeps its question: a name without the language in
            # it, or a rename that failed. A taken name no longer refuses;
            # see _rename_extracted_subtitle. Deleted, as it
            # was whatever the rename did, the sidecar kept its old name
            # and the response reported success. The helper logs why; the
            # file is reported among the errors, which the Review page
            # counts. An answer for a track still in the file is stored
            # above and needs no file, so its question goes regardless: the
            # next job reads the answer, or the end of the one running does
            # (answered_subtitles).
            #
            # An extracted subtitle answered in a language the settings
            # of its library do not keep is removed rather than renamed,
            # as the track would have been dropped had it been answered
            # before its job (_remove_if_not_kept). One that cannot be
            # removed keeps its question, as one that cannot be renamed
            # does.
            # Only subtitle flags have sidecars, so audio never gets
            # this far.
            not_renamed, not_removed = {}, []
            library_cfg = settings_for(app_cfg, media.path)
            srt_mode = library_cfg.get("existing_srt_handling", "keep_both")
            for _, flag, lang in asked:
                if flag in extracted:
                    outcome = _remove_if_not_kept(flag, lang, library_cfg, db)
                    if outcome == "removed":
                        results["removed"].append(flag.extracted_path)
                        continue
                    if outcome == "failed":
                        not_removed.append(flag)
                        continue
                elif flag not in displaced:
                    continue
                settled = _rename_extracted_subtitle(flag, lang, media.path, db, srt_mode)
                if flag in extracted and settled is None:
                    not_renamed[flag] = lang

            # The questions have been answered, so stop asking them. Left
            # in place the rows would survive every later scan — rows
            # whose sidecar still exists are deliberately kept now,
            # because the track itself is gone from the file and only the
            # filename is still correctable.
            for kind, flag, _ in asked:
                if flag not in not_renamed and flag not in not_removed:
                    db.query(kind.flag_model).filter(kind.flag_model.id == flag.id).delete()
            db.commit()
            if not_removed:
                names = ", ".join(os.path.basename(f.extracted_path)
                                  for f in not_removed)
                results["errors"].append({
                    "file_id": file_id,
                    "error": (
                        f"{names} could not be removed (see the log for "
                        f"why), so {'it is' if len(not_removed) == 1 else 'they are'} "
                        f"still asked about in Review"
                    ),
                })
            if not_renamed:
                names = ", ".join(os.path.basename(f.extracted_path)
                                  for f in not_renamed)
                results["errors"].append({
                    "file_id": file_id,
                    "error": (
                        f"{names} could not be renamed to carry "
                        f"{' and '.join(dict.fromkeys(not_renamed.values()))} "
                        f"(see the log for why), so "
                        f"{'it is' if len(not_renamed) == 1 else 'they are'} "
                        f"still asked about in Review"
                    ),
                })

        # Read the file now, while nothing is uncommitted, and hand the
        # probe to _process_file. It probed after the delete below was
        # flushed, so this transaction held SQLite's write lock for as
        # long as ffprobe took: up to its 120 s timeout, on a disk
        # spinning up or a share that has gone to sleep. Every other write
        # in the app waited for it, up to the engine's 30 s busy timeout,
        # and then failed. The worker's claim, holding CLAIM_LOCK all the
        # while, logged "Failed to claim next job" and returned None; a
        # job finishing meanwhile had its result replaced by
        # "Finalisation failed: ... database is locked".
        #
        # _process_file uses the probe only while the file is as it was,
        # so a job that changes it in the meantime cannot leave this
        # answer deciding from a stale probe, and reports one that failed
        # as before, without a second probe. A file whose job turns out
        # below to be running is probed for nothing: the job is reading
        # it anyway.
        probed = probe_ahead(media.path)

        # The running-job check, the read of the waiting job and its
        # delete are one check-and-claim, as the worker's claim is, and
        # they take turns with it under CLAIM_LOCK (revert_lock, THREE
        # WRITERS). Without it the worker could claim the job between
        # the check and the delete: the delete then removed the running
        # job's row, the job's result was never recorded, and
        # _process_file queued a replacement the worker could start
        # beside it, two jobs writing one file once max_concurrent_jobs
        # is above 1, the hazard the comment below describes. A claim
        # between the check and the read left nothing to delete, and
        # _process_file then found the job running and marked the file:
        # the answer still landed, but only after a job decided without
        # it, and the reply counted it applied rather than deferred.
        #
        # Held to the flush, not across the probe. Once the delete is
        # flushed this transaction holds SQLite's write lock, and a claim
        # that selects the deleted job meanwhile finds it gone at its
        # UPDATE and looks again (worker._claim_next_locked). The flush
        # can wait for that write lock while holding CLAIM_LOCK, as the
        # claim's own commit can.
        #
        # Taken with nothing uncommitted: the override and the answered
        # questions were committed above. Waiting for CLAIM_LOCK while
        # holding SQLite's write lock would deadlock against a claim
        # holding CLAIM_LOCK and waiting for that write lock, until the
        # busy timeout failed one of them.
        with revert_lock.CLAIM_LOCK:
            # A file whose job is CURRENTLY RUNNING must be skipped, not
            # cleared: deleting a "processing" row does nothing to the
            # worker's already-running FFmpeg process (worker.abort_job
            # exists for that, and isn't called here) — the running job
            # would finish invisibly (its progress/finish updates find no
            # row), while _process_file below immediately creates a fresh
            # pending item the worker can claim WHILE the old FFmpeg is
            # still writing. Both stage to distinct temp names but move
            # onto the SAME final path, so the stale pre-override job can
            # finish last and overwrite the corrected output. An earlier
            # version of this code deleted "processing" rows here and
            # presented that as deliberate and safe — it was neither.
            #
            # Skipping alone loses the answer, though. The override is
            # committed above, but the running job decided before it existed,
            # and when the job ends it records the file's new size and mtime:
            # a delta scan then sees the file as unchanged, and only a Full
            # Scan used to pick the override up. So the file is marked, and
            # looked at again once nothing is running for it: straight after
            # a successful job by the worker, otherwise by the next scan. See
            # MediaFile.reevaluate_after_job.
            if _has_job(db, file_id, "processing"):
                media.reevaluate_after_job = True
                db.commit()
                results["deferred"].append(file_id)
                continue

            # A job that ended since the answers were stored has recorded the
            # file anew, a conversion under another name. _process_file is to
            # look for it there, and to compare it with what its record says
            # now, so the record is read again. One deleted meanwhile leaves
            # the path it had.
            path = media.path
            db.expire(media)
            media = db.get(MediaFile, file_id)
            if media is not None:
                path = media.path

            # Clear any existing WAITING QueueItem(s) so _process_file starts
            # fresh. Filtered to "pending"/"manual_review" only — a file can
            # have several historical QueueItem rows (completed/failed/etc.
            # from past scans) alongside a current active one; an unfiltered,
            # unordered .first() could return a stale terminal row instead of
            # the live one, leaving the actual active item in place.
            # _process_file's own "in_progress" check (scanner.py) would then
            # find that surviving active item and silently skip creating a
            # new one — the language override gets saved to the DB, but the
            # reprocess that's supposed to actually apply it never runs, with
            # no error shown anywhere.
            #
            # Bulk-deletes every matching row rather than just one,
            # defensively. Deliberately does NOT touch completed/failed/
            # cancelled/skipped/dry_run rows (real historical records), and
            # NOT "processing" (live job — handled above).
            # Same reasoning as retry_all_failed for capturing arr IDs before
            # deleting: without this, an active item carrying Sonarr/Radarr
            # linkage (e.g. a webhook-originated pending item) loses that
            # linkage here, and the reprocessed job never fires
            # RescanSeries/RescanMovie on success. There's genuinely at most
            # one matching row in practice (existing "don't double-queue"
            # guards elsewhere), but ordered defensively in case that's ever
            # not true.
            active_items = (
                db.query(QueueItem)
                .filter(
                    QueueItem.file_id == file_id,
                    QueueItem.status.in_(["pending", "manual_review"]),
                )
                .order_by(QueueItem.created_at.desc())
                .all()
            )
            sonarr_series_id = active_items[0].sonarr_series_id if active_items else None
            radarr_movie_id  = active_items[0].radarr_movie_id  if active_items else None
            # Read before the delete. The item _process_file makes in its
            # place cannot say this: the file is no longer new to it. A
            # pending item counts as well as a review: its job was what would
            # have told Plex, and an answer that leaves nothing to do means
            # that job never runs.
            first_seen = any(i.is_new_file for i in active_items)
            for active_item in active_items:
                db.delete(active_item)
            db.flush()

        try:
            stats = ScanStats()
            _process_file(
                db, path, app_cfg,
                force_probe=True,
                dry_run=dry_run,
                stats=stats,
                sonarr_series_id=sonarr_series_id,
                radarr_movie_id=radarr_movie_id,
                probed=probed,
            )
            # _process_file handles its own failures rather than raising:
            # a file it cannot stat or cannot probe is logged, recorded in
            # the ScanStats it was handed, and returned from. Nothing
            # reaches the except below, so incrementing unconditionally
            # reported a clean {"applied": 1, "errors": []} for a file
            # where no queue item was created and nothing happened. The
            # ScanStats was constructed, passed in, and never read — this
            # is the signal that was being discarded.
            #
            # "applied" feeds a toast that says "on N files", so it has to
            # mean files that were really re-evaluated.
            #
            # Exact rather than approximate: both of _process_file's error
            # branches return immediately, and its "unchanged" early
            # returns sit inside `if existing and not force_probe`, which
            # this caller never reaches. So on return the file has either
            # errored or genuinely landed on queued, manual_review or
            # skipped.
            if stats.errors:
                # The file could not be stat'ed or probed, and
                # _process_file returned before writing anything: undo
                # the delete above, so the file keeps its waiting job.
                # Left in place, the next commit made the delete stick:
                # the job was gone, and only a full scan queued the file
                # again, since a delta scan sees it unchanged. Retry keeps
                # a row whose file cannot be read for the same reason
                # (queue._retry_with_reprobe). The answer was committed
                # above and stands. The kept job is decided afresh from
                # the stored answers when the worker picks it up, so it
                # applies the answer if the file can be read by then, and
                # fails if not.
                db.rollback()
                # Deliberately generic. _process_file puts the real reason
                # in the log and returns nothing, so the alternative is
                # changing a contract the whole scan path shares.
                results["errors"].append({
                    "file_id": file_id,
                    "error": "Could not re-read the file — see the log for details",
                })
            else:
                results["applied"] += 1
                # The file was skipped as needing nothing, or its job is
                # held for the file's hard links. Any other job tells
                # Plex itself, and another review is not an ending. Dry
                # run is refresh_in_background's to check.
                if first_seen and (stats.skipped or job_is_held(db, file_id)):
                    left_alone.append(path)
        except Exception as exc:
            # Without this, one bad file (e.g. the ValueError decision.py
            # raises for genuinely unknown container info) kills the whole
            # request with an unhandled 500, silently abandoning every
            # file still selected behind it — defeating the per-file error
            # collection this endpoint is otherwise built around.
            logger.exception("Failed to apply %s language to %s",
                             _slugs(kind for kind, _, _ in asked), path)
            results["errors"].append({"file_id": file_id, "error": str(exc)})
            # Only undoes the delete-old-item step above plus whatever
            # _process_file started before raising — the override commit
            # a few lines up already landed and is unaffected by this.
            db.rollback()

    db.commit()
    refresh_in_background(app_cfg, left_alone,
                          f"{_slugs(a.kind for a in answers)} language answers")
    return results


def build_language_review_router(kind: LanguageReviewKind) -> APIRouter:
    """Construct the review router for one flag type."""
    router = APIRouter(prefix=kind.prefix, tags=[kind.tag])
    Flag = kind.flag_model

    @router.get("/", description=kind.list_description)
    def list_flags(
        search:   str = "",
        language: str = "",
        # Bounded, as history.py, forge.py and logs.py all bound theirs.
        # Unbounded, limit=-1 reached SQLAlchemy's .limit(), which reads a
        # negative as no limit at all, so one request returned every flagged
        # row in the library. The ceiling matters as much as the floor: the
        # page size is the only thing between one request and the whole table.
        limit:    int = Query(default=50, ge=1, le=10000),
        offset:   int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ):
        base = (
            db.query(Flag)
            .join(Flag.media_file)
        )

        # Counted before anything narrows it, so it is the size of the
        # backlog rather than the size of the current match.
        #
        # `total` below is the filtered figure and has to be: pagination
        # depends on it, and the "n of m" on the select-all row is built from
        # it. The section heading's badge was reading the same number, so
        # typing a show name took the badge from 57 to 2 and the overall
        # figure was then nowhere on the page. The nav tab's count does not
        # give it either: it adds this backlog to the other two sections'.
        #
        # The facets cannot stand in for this. They honour `search` on
        # purpose, so the dropdown only offers tags the current search has,
        # and summing them returns the filtered total again.
        total_unfiltered = base.count()

        # icontains(autoescape=True) rather than an ilike f-string
        # pattern — see history.py's list_history for the full reasoning.
        # It matters more here: the facet counts below are built from
        # this same query, and "select all" acts on what the server
        # returned, so an unescaped `_` pulls in files the user never
        # searched for and the next click tags every one of them.
        if search.strip():
            base = base.filter(
                MediaFile.filename.icontains(search.strip(), autoescape=True)
            )

        # Facet counts honour `search` but deliberately ignore `language`.
        # Faceting on the language filter itself would collapse the dropdown to
        # whichever option was selected, leaving no way to switch to another
        # without clearing first.
        language_counts = (
            base.with_entities(
                Flag.detected_language,
                func.count(Flag.id),
            )
            .group_by(Flag.detected_language)
            .order_by(func.count(Flag.id).desc())
            .all()
        )
        languages = [
            {"language": lang or "und", "count": count}
            for lang, count in language_counts
        ]

        query = base
        wanted = language.strip().lower()
        if wanted:
            if wanted == "und":
                # The facets report a null detected_language as "und", so the
                # dropdown offers "und (1)" for it. In SQL a null is not equal
                # to anything, so comparing the column to the string returned
                # nothing while the count beside the option still said 1 —
                # the endpoint advertising a choice it would not honour.
                #
                # Latent, and expected to stay that way: the scanner writes
                # "und" literally for subtitles and `t["language"] or "und"`
                # for audio, so production has no null rows. Closed because
                # the facet and the filter disagreeing about the same row is
                # the kind of thing that only surfaces once something else
                # starts writing nulls.
                query = query.filter(
                    or_(Flag.detected_language == "und",
                        Flag.detected_language.is_(None))
                )
            else:
                query = query.filter(Flag.detected_language == wanted)

        total = query.count()
        flags = (
            query
            # By file first, then by track, so a file's rows arrive
            # together and in a stable order — the page groups them, and
            # they would otherwise be split or reshuffled between loads.
            .order_by(MediaFile.filename.asc(), Flag.stream_index.asc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        items = []
        for flag in flags:
            media = flag.media_file
            if not media:
                # Not dead code, though it reads that way: `base` inner-joins
                # media_file, so an orphan flag that already existed is
                # excluded from total, items and languages alike.
                #
                # What this catches is narrower. `total` is one query, the page
                # is a second, and media_file is NOT eager-loaded by either —
                # it lazy-loads here, on attribute access, a third query. A
                # delete landing in that window leaves the row counted in
                # total and resolving to None right here, and without the
                # guard the next line raises AttributeError on NoneType.
                # Demonstrated: total says 1, the page returns 0.
                #
                # usePaginatedFetch's `newItems.length > 0` guard cites this
                # case by name, and is right to: it is exactly how a page
                # comes back empty while total still counts the row.
                #
                # Deliberately untested, which is why this comment is long.
                # The window needs a delete to land between two queries inside
                # one request, and nothing in the suite can hold it open. A
                # mutant that deletes this guard passes every test. A test was
                # written asserting media_file stays unloaded, and dropped: it
                # built its own query, so making THIS one eager-load left it
                # green. It looked like cover for the premise and was not.
                continue
            items.append({
                "id":                flag.id,
                "file_id":           flag.file_id,
                "filename":          media.filename,
                "path":              media.path,
                "stream_index":      flag.stream_index,
                "detected_language": flag.detected_language,
                # Present when this track was extracted. The UI shows it
                # because it is the thing the answer will rename, and
                # "which of these three is the forced one" is otherwise
                # unanswerable from a stream index.
                "extracted_path":    getattr(flag, "extracted_path", None),
                # Audio only: where the flag came from, "mismatch" or
                # "undefined" (AudioLanguageFlag.origin). Subtitle flags have
                # no such column and report None.
                "origin":            getattr(flag, "origin", None),
                # Sent back with an answer or a Confirm Correct that was held
                # for a while, to say which row it was given for: the ids
                # alone do not (row_stamp).
                "flagged_at":        row_stamp(flag),
                "file_added_at":     row_stamp(media),
            })

        return {"total": total, "total_unfiltered": total_unfiltered,
                "items": items, "languages": languages}

    @router.post("/apply", description=kind.apply_description,
                 dependencies=[Depends(needs_readable_profiles)])
    def apply_language(body: ApplyRequest, db: Session = Depends(get_db)):
        lang = checked_language(body.target_language, "target_language")
        # An id with no question is one already answered, or answered by
        # another client. Not an error worth surfacing: the row is gone
        # because the question it asked has been settled. The same goes for
        # one that goes while this runs.
        answers = [answer for flag_id in body.flag_ids
                   if (answer := answer_for(db, kind, flag_id, lang))]
        results = apply_answers(db, answers)
        del results["gone"]
        if kind.slug != "subtitle":
            del results["removed"]
        return results

    @router.post("/ignore", description=kind.ignore_description)
    def ignore_flags(body: IgnoreRequest, db: Session = Depends(get_db)):
        dry_run = get_app_settings(db).get("dry_run_mode", False)
        if dry_run:
            # Dry Run Mode covers this too, which is not obvious: ignoring
            # writes no files and runs no FFmpeg, so "do NOT modify any files"
            # does not reach it on the wording alone.
            #
            # It reaches it because an ignore cannot be undone on its own.
            # The ignored column is written True here and False in only
            # four other places: inside apply_language; when a scan finds
            # the file replaced by one with different tracks; Ask again; and
            # a revert (the last three through scanner.forget_answers).
            # Ignoring deletes every flag row for the file, while the scanner
            # refuses to create new ones for a file already marked, so the
            # route back through apply_language is closed by the same action
            # that opens the door. A replacement is a new file rather than a
            # way back, and Ask again and a revert take back every other
            # answer stored for the file with it. (The undefined-audio switch has a way back of its
            # own, Clear acknowledged, but this returns before writing
            # either.)
            #
            # A one-way door has no business being reachable in the mode that
            # ships ON and promises nothing will change.
            #
            # Reports 0 rather than a would-be count, so "ignored" keeps one
            # meaning in both modes: files this call marked. dry_run is what
            # explains the zero. Apply differs on purpose — it still creates
            # its queue items, because previewing them is what dry run is FOR,
            # so its count still describes work that happened.
            return {"ignored": 0, "dry_run": True}

        count = 0
        for file_id in body.file_ids:
            media = db.get(MediaFile, file_id)
            if not media:
                continue
            # Every flag for this file, not the first one — see below. Read
            # before marking, because the rows are what say which switch
            # each answer belongs to.
            flags = (
                db.query(Flag)
                .filter(Flag.file_id == file_id)
                .all()
            )
            for attr in _switches_for(kind, flags):
                setattr(media, attr, True)
            # Counted here, with the write, because this is the thing the
            # endpoint does. Marking is unconditional and deliberate: the
            # column is idempotent and is what stops a future scan flagging
            # the file, so a file the user selected is honoured whether or not
            # it still has rows to clear.
            #
            # This reverses an earlier decision, so the reasoning that was
            # here is worth stating rather than deleting. The count used to
            # sit inside the `if flags:` below, on the view that a file with
            # no rows "was not ignored" and counting it reported work that had
            # not happened. But the write above happens regardless, so the
            # endpoint was marking three files and reporting one — a page left
            # open across a rescan answered "Ignoring 0 files" while
            # permanently suppressing every file in the list. Zero is the
            # reading a user acts on: click again, or assume it missed. The
            # two halves disagreed, and the write is the defensible one.
            #
            # Counts FILES, matching the file_ids this endpoint is given.
            # Counting rows would report "ignored 3" for one ignored file and
            # put the caller back in a units mismatch.
            count += 1

            # Every flag for this file, not the first one: all of them are
            # deleted.
            #
            # SubtitleLanguageFlag is UNIQUE(file_id, stream_index), so a
            # file with three undefined subtitles has three rows. Taking
            # .first() cleared one and left the file sitting on the review
            # page it had just been ignored from — and worse, applying a
            # language to one of the survivors sets ignored back to False,
            # silently undoing the ignore. The shared router was written
            # against the audio table, which was one row per file then, and
            # where .first() happened to be complete.
            for flag in flags:
                db.delete(flag)

        db.commit()
        return {"ignored": count, "dry_run": False}

    # Exposed so each module can re-export them under their original names.
    #
    # Before the merge these were module-level functions, and the existing
    # tests call them directly — list_flags(db=db, search=..., limit=...) —
    # rather than going through HTTP. Leaving them as closures would have
    # meant rewriting eighteen tests to accommodate a refactor, which is
    # exactly backwards: those tests are the evidence the merge preserved
    # behaviour, so they must keep running unmodified.
    router.handlers = SimpleNamespace(
        list_flags     = list_flags,
        apply_language = apply_language,
        ignore_flags   = ignore_flags,
    )
    return router
