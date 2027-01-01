"""
What a language answered in Review does to the file of a subtitle that a job
has extracted.

The track has left the video, so no later job can act on the answer. The
subtitle's own file is all that can: its name is given the language, or it is
removed where the language is not one that the settings of its library keep.

Two callers. An answer given once the job is over does so at once
(_language_review.apply_answers). One given while the job runs cannot: the job
has already named the file, may not have written it yet, and finds it again by
that name, to take it away if the job fails or is reverted. That answer is
stored, and the end of the job carries it out (worker._finish_job, through
answered_meanwhile and settle_answered). It used to be lost: its question had
been deleted, and the end of a job drops the answers of tracks that are no
longer in the file, so the subtitle kept "und" in its name with nothing asking
about it.

In core, as the worker may not import from a route (revert_lock.py).
"""
import logging
import os

from app.core.decision import subtitle_language_kept
from app.core.langcodes import two_letter
from app.core.profiles import settings_for
from app.core.revert_capture import created_file_changed, repoint_created_file
from app.core.scanner import (_load_track_answers, _track_to_dict,
                              resolve_track_answers)
from app.core.sidecar_names import next_free_name, other_code, pending_original
from app.database.models import MediaFile, RenamedSidecar, SubtitleLanguageFlag, Track
from app.database.session import get_app_settings

logger = logging.getLogger(__name__)


def _language_component(parts: list[str], detected: str) -> int | None:
    """
    Where the language sits in an extracted subtitle's name, split on dots
    (Show.und.forced.srt: 1), or None when the name does not carry it. The
    last match, as the language comes after the video's own name, which can
    hold the same letters, and before any suffix the extraction added.

    The name may carry either form of the detected code, so the raw one and
    its mapping are both tried. In practice subtitle flags are always "und"
    (unmapped, identical both ways); an audio-side caller with a real code
    would otherwise silently fail to find it.
    """
    for needle in (detected, two_letter(detected)):
        try:
            return len(parts) - 1 - parts[::-1].index(needle)
        except ValueError:
            continue
    return None


def _remove_if_not_kept(flag, lang: str, cfg: dict, db) -> str:
    """
    Remove a flagged track's extracted subtitle when its answer is a
    language the settings do not keep: "removed", "failed" (logged; the
    question stays), or "rename" for one the caller renames as before.

    A subtitle answered while still in the file goes by Keep Subtitle
    Languages in the job the answer queues (decision.py, "Language Review
    answers"): one answered German, with English kept, is dropped. One
    answered after the job that extracts it had decided is not there for a
    later job to drop, so the answer settles it here, by the same rule
    (decision.subtitle_language_kept). Renamed and kept, as it used to be,
    the same answer left a German sidecar or none depending on whether it
    came before the job or after.

    Renamed instead, not removed:

      • a language the settings keep, a forced subtitle under Keep Forced
        Subtitles included (the name says forced, as the extraction wrote
        it after the language);
      • a name that does not carry the language it was extracted under, so
        is not recognisably the file the question is about; the rename then
        declines and the question stays;
      • a file a revert point records with a different size or modification
        time, edited or replaced since the job wrote it
        (revert_capture.created_file_changed): a revert leaves such a file
        alone, and so does this.

    With revert on, the job's revert point still holds the track, and a
    revert puts it back in the file; its record of the sidecar is left as
    it is, as a revert passes over a created file that has gone. With
    revert off nothing holds it: the answer, given beside the file's name
    on the Review page, is the decision.
    """
    path = flag.extracted_path
    parts = os.path.basename(path).split(".")
    index = _language_component(parts, flag.detected_language or "und")
    if index is None:
        return "rename"
    if subtitle_language_kept(cfg, lang, "forced" in parts[index + 1:-1]):
        return "rename"
    if created_file_changed(db, flag.file_id, path):
        logger.info(
            "Not removing %s, answered %s: it has changed since the job "
            "wrote it, so it is renamed instead", path, lang,
        )
        return "rename"
    try:
        os.remove(path)
    except OSError as exc:
        logger.warning("Could not remove %s: %s", path, exc)
        return "failed"
    logger.info(
        "Removed %s: answered %s in Subtitle Language Review, which Keep "
        "Subtitle Languages does not keep", path, lang,
    )
    return "removed"


def _rename_extracted_subtitle(flag, lang: str, video_path: str, db=None,
                               mode: str = "keep_both") -> str | None:
    """
    Rename a flagged track's extracted .srt to carry the chosen language.

    A name that is already taken is dealt with by Existing Subtitle Files
    (`mode`, existing_srt_handling), the setting extraction uses for the same
    clash, with one exception. Under keep_both the sidecar takes the next
    free number (Show.2.en.srt); under embedded_first it takes the name, and
    the file that held it moves to the next free number. Under replace it is
    numbered too, as under keep_both: a rename never overwrites. The name it
    wants can belong to another subtitle Remuxarr extracted from the same
    video (its English track as Show.en.srt, when the untagged one is
    answered English), and replacing that would leave the track's only copy
    outside the video gone. Extraction never meets that case, because it
    numbers its own tracks apart, so the setting's Replace was never about
    it. This used to refuse every taken name.

    Returns the sidecar's path once its name carries the language: the new
    path after a rename, or the unchanged one when the name already did.
    None means it does not: there is no sidecar, its name does not hold the
    language it was extracted under, the new name is taken, or the rename
    failed. Each of those is logged here. The caller keeps the question
    for a None, because the filename is the only thing left that can carry
    the answer; it used to treat a None like a rename and delete it, so the
    sidecar kept "und" with nothing offering to correct it.

    Only ever acts on the path recorded when the file was extracted. The
    name cannot be reconstructed at this point: extraction removes the
    track from the mux, so the forced / SDH / dub suffixes that shaped the
    filename are gone from the file along with it, and guessing would
    rename someone else's subtitle.

    Never raises. The language override has already been committed and is
    the part that matters; a sidecar that will not rename is a wrong
    filename, not a lost choice, and failing the request would leave the
    user unsure whether their answer was recorded at all.
    """
    old_path = getattr(flag, "extracted_path", None)
    if not old_path or not os.path.exists(old_path):
        return None

    directory, name = os.path.split(old_path)
    # The language sits between the base name and any suffixes the
    # extraction added, so only that one component is replaced — a file
    # named Show.und.forced.srt has to become Show.en.forced.srt and keep
    # being the forced one.
    #
    # Written as the 2-letter ISO 639-1 code, via langcodes.two_letter as
    # _build_srt_path does, NOT the 3-letter code the user picked. Both
    # paths that can fix an extracted subtitle's language have to agree on
    # the filename or the same track ends up named two different ways
    # depending on which one got there — and this function exists solely to
    # make Plex read the correction, so writing the form the other path
    # deliberately avoids defeats its own purpose. "und" is unmapped and
    # passes through, which is how it got into the name to begin with.
    lang_tag = two_letter(lang)

    parts = name.split(".")
    index = _language_component(parts, flag.detected_language or "und")
    if index is None:
        logger.info(
            "Not renaming %s: its name does not carry the language it was "
            "extracted under", old_path,
        )
        return None

    parts[index] = lang_tag
    new_path = os.path.join(directory, ".".join(parts))
    if new_path == old_path:
        return old_path

    # A name another subtitle of this file was renamed away from when the
    # video's path changed, and which waits to be put back, is still the
    # path Sonarr or Radarr hold for the old video until they scan again:
    # a file put there now is recycled at that scan (sidecar_names). This
    # one takes the other form of the code instead and is recorded the same
    # way, so the scheduled restore gives it the two-letter name later.
    held_for = None
    if db is not None:
        held_for = pending_original(db, flag.file_id, new_path)
        swapped = other_code(lang_tag) if held_for is not None else None
        if swapped:
            wanted = new_path
            parts[index] = swapped
            new_path = os.path.join(directory, ".".join(parts))
        else:
            held_for = None

    # (old name, new name) of a file embedded_first moved out of the way.
    moved_aside = None
    if os.path.exists(new_path):
        # Something is already there, quite possibly a subtitle the user
        # downloaded for exactly this language, so it is never overwritten.
        if mode == "embedded_first":
            aside = next_free_name(new_path, video_path)
            try:
                os.rename(new_path, aside)
            except OSError as exc:
                logger.warning(
                    "Not renaming %s: could not move %s aside to %s: %s",
                    old_path, new_path, aside, exc,
                )
                return None
            moved_aside = (new_path, aside)
            logger.info("Moved existing %s to %s", new_path, aside)
        else:
            numbered = next_free_name(new_path, video_path)
            logger.info("%s already exists; using %s", new_path, numbered)
            new_path = numbered

    try:
        os.rename(old_path, new_path)
    except OSError as exc:
        logger.warning(
            "Could not rename %s to %s: %s", old_path, new_path, exc,
        )
        if moved_aside is not None:
            # Put back, so a failed rename leaves the folder as it was found.
            try:
                os.rename(moved_aside[1], moved_aside[0])
            except OSError as back_exc:
                logger.warning("Could not move %s back to %s: %s",
                               moved_aside[1], moved_aside[0], back_exc)
        return None

    # Kept even though both production callers delete this row moments
    # later, so the value is never read back. It is not there for those
    # callers: it keeps the in-memory object agreeing with the filesystem,
    # so a future caller that renames WITHOUT answering the flag does not
    # end up holding a row that points at a path no longer on disk. The
    # cost is one assignment; the cost of it being absent is a bug that
    # only appears once someone adds that caller.
    flag.extracted_path = new_path
    logger.info("Renamed %s → %s", old_path, new_path)
    if held_for is not None:
        stat = os.stat(new_path)
        db.add(RenamedSidecar(
            file_id=flag.file_id, original_path=wanted, renamed_path=new_path,
            from_video_path=held_for.from_video_path,
            video_path=held_for.video_path,
            size=stat.st_size, mtime=stat.st_mtime))

    if db is not None:
        if moved_aside is not None:
            # The file moved aside can be one Remuxarr extracted itself, the
            # video's English track say, with a revert entry of its own that
            # has to follow it. First, because both are found by path: once
            # this sidecar's entry has been repointed onto the name, moving
            # the name's entries to the new number would carry it off too.
            # No question can name that file, as a question's sidecar always
            # carries "und" and the name taken carries the answer.
            repoint_created_file(db, flag.file_id, *moved_aside)
        repoint_created_file(db, flag.file_id, old_path, new_path)
    return new_path


def answered_meanwhile(db, media: MediaFile,
                       asked_about: dict[int, str]) -> dict[int, str]:
    """
    What was answered while a job ran, for the subtitles it extracted:
    {question id: language}. For the end of that job, while the file's Track
    rows are still the ones from before it, which the answers are keyed to.
    Does not commit.

    `asked_about` is {stream_index: file} for the subtitles the job extracted
    while their language was a question. One whose language was known when the
    job decided is not among them, because its file has the right name
    already. That name can hold an "und" all the same, from the film's own
    ("Sturm und Drang"), and a second rename would put the language there.

    An answer deletes its question, so the question is put back here, for
    settle_answered to delete once the file has its language. If that fails,
    or Remuxarr stops first, it is asked again.
    """
    tracks = [_track_to_dict(t) for t in
              db.query(Track).filter(Track.file_id == media.id)]
    answers = resolve_track_answers(
        _load_track_answers(media, "subtitle_language_overrides"), tracks)
    questions = {flag.stream_index: flag for flag in
                 db.query(SubtitleLanguageFlag)
                   .filter(SubtitleLanguageFlag.file_id == media.id)}
    answered = {}
    for stream_index, path in asked_about.items():
        if stream_index not in answers:
            continue
        flag = questions.get(stream_index)
        if flag is None:
            flag = SubtitleLanguageFlag(file_id=media.id, stream_index=stream_index,
                                        detected_language="und", extracted_path=path)
            db.add(flag)
            db.flush()   # for its id
        answered[flag.id] = answers[stream_index]
    return answered


def settle_answered(db, job_id: int, answered: dict[int, str]) -> None:
    """
    Carry out what answered_meanwhile found, once the job is recorded: each
    subtitle's file is renamed or removed, as an answer given now would do it,
    and its question deleted. Where that cannot be done the question stays, and
    the log says why.

    After the job's own commit, so that SQLite's write lock is not held while
    files are renamed, and so that nothing here can fail a job that has
    replaced its file. Never raises.

    Does nothing while Dry Run is on, which a job that is already running does
    not stop for. The questions stay, as they do for an answer given under it.
    """
    try:
        cfg = get_app_settings(db)
        if cfg.get("dry_run_mode", False):
            return
        logger.info("Job %d: a language was given while it ran to %d of the "
                    "subtitles it extracted", job_id, len(answered))
        for flag_id, lang in answered.items():
            flag = db.get(SubtitleLanguageFlag, flag_id)
            if flag is None:
                continue   # its file had gone by the end of the job
            video_path = db.get(MediaFile, flag.file_id).path
            library_cfg = settings_for(cfg, video_path)
            outcome = _remove_if_not_kept(flag, lang, library_cfg, db)
            if outcome == "rename":
                mode = library_cfg.get("existing_srt_handling", "keep_both")
                if _rename_extracted_subtitle(flag, lang, video_path, db, mode):
                    outcome = "renamed"
            if outcome in ("removed", "renamed"):
                db.delete(flag)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Job %d: could not give the subtitles it extracted the "
                         "languages answered while it ran; they are asked about "
                         "again", job_id)
