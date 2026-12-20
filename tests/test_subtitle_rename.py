"""
Renaming an extracted subtitle when its language is chosen in review.

The gap this closes: an extracted subtitle has been taken OUT of the mux,
so applying a language override has no track left to re-extract under the
corrected name. The reprocess the review triggers cannot reach the file.
It keeps "und" in its filename permanently — and the filename is what
Plex reads, so the correction the user made has no effect at all on the
thing they were correcting.

Why the path is stored rather than derived: by review time the track is
gone from the file, and with it the forced / SDH / dub flags that shaped
the name. Show.und.forced.srt cannot be reconstructed from a stream index.
Guessing would rename a different subtitle.

The rename is deliberately conservative. It replaces one component of the
name and refuses in every case where it cannot be sure:

  * no recorded path, or the file is no longer there
  * the name does not contain the language it was extracted under
  * the target name is already taken — quite possibly by a subtitle the
    user downloaded for exactly this language

and it never raises, because the language override is committed before it
runs. A sidecar that will not rename is a wrong filename; failing the
request would leave the user unsure whether their answer was recorded.

Verified by mutation, 14 applied, 14 killed:

  • Rename skipped entirely                        → killed
  • Suffixes dropped (Show.und.forced → Show.eng)  → killed
  • First matching component replaced, not the
    language one                                    → killed
  • Existing target overwritten                     → killed
  • Missing source treated as renameable            → killed
  • Recorded path ignored, name derived instead     → killed
  • flag.extracted_path not updated after renaming  → killed
  • OSError propagated instead of logged            → killed
  • Rename attempted for an embedded track          → killed
  • A rescan blanking the recorded path             → killed
  • Revert points never updated after a rename      → killed
  • Every created-file entry rewritten, not the
    renamed one                                      → killed
  • The fingerprint rewritten along with the path   → killed
  • The updated manifest not written back           → killed

The language component's lookup moved into _language_component when
Subtitle Language Review began removing a sidecar answered in a language
that is not kept, as the removal reads the same component to find a forced
suffix after it. "First matching component replaced, not the language one"
was re-aimed there and run against the full suite before the move and
after: killed by test_only_the_language_component_is_touched both times.

Dropping the file_id filter is equivalent and recorded rather than
tested: the path match already prevents another file's records being
touched, and extracted subtitle paths derive from the media filename so
two files cannot record the same one. The filter is there to avoid
JSON-parsing every revert point in the bin on every correction. Verified
by applying it alone (passes) and together with a loosened path match
(fails).

One further mutant, dropping the existence check on the source, is
observably identical: os.rename raises FileNotFoundError and the same
handler catches it. The check earns its place by keeping an ordinary
event quiet — a user deleting an extracted subtitle should not produce a
warning — and that is what the test asserts.

The headline said 9 over these fourteen from the start: ten were listed
under it, and the four for revert points were added without moving it.
All fourteen were run again on the code as it now stands, each against
every test that reaches the lines it changes (found by tracing a full
run), and some had to be aimed anew:

  • Rename skipped entirely: the rename not called, and the sidecar's
    path taken as settled.
  • Existing target overwritten: the check for a taken name removed, so
    every Existing Subtitle Files mode renames over the file. A taken name
    is numbered now, not refused.
  • Rename attempted for an embedded track: the check for no recorded
    path removed, so an embedded track's None reaches os.path.exists.
  • The four for revert points: in revert_capture.repoint_created_file,
    where the update moved.
  • Recorded path ignored, name derived instead: the decision recording a
    path built from the video's name in place of the extraction's. It
    SURVIVED the full suite: test_decision's only case was an untagged
    subtitle with no flags, extracted to Show.und.srt, which is also the
    name derived. test_decision's
    test_a_flagged_subtitles_question_carries_the_name_it_was_extracted_to,
    with a forced and an SDH subtitle, kills it alone.

The two paragraphs above were checked too: dropping the existence check
is killed by test_a_missing_file_is_not_renamed, and dropping the file_id
filter alone still passes every test that reaches it.

The two tests at the end came with apply_language keeping a question whose
sidecar was not renamed, where it used to delete it whatever the rename
did. The helper now returns the unchanged path for a name that already
carries the answer, so None means a refusal and nothing else, and
test_choosing_the_language_it_already_has_is_a_no_op asserts that path
instead of None. The baseline was the suite as it stood (2181 tests) with
that one test updated to the new contract. Six mutants were run against it:

  • the question deleted whatever the rename did,
    as it was                                    → both new tests
  • a refused question kept but not reported     → the sidecar that cannot
                                                   be renamed
  • every question of the file kept once one
    is refused                                   → the one not renamed
  • a name that already carries the answer read
    as a refusal                                 → already killed by the
                                                   updated no-op test
  • questions for tracks still in the file kept
    because they have no sidecar                 → already killed by 25
                                                   tests across five
                                                   modules
  • a path equal to the recorded one read as a
    refusal                                      → already killed by
                                                   test_a_real_apply_still_
                                                   renames_and_clears_the_row,
                                                   as a rename updates the
                                                   recorded path

The last three are recorded rather than claimed. Three further endpoint
tests were drafted (a name without the language, a failed rename, a name
already right) and left out: the endpoint treats every None alike and the
helper tests above already pin each of those Nones, so no mutant was left
for them to catch.

Both were written about a taken name, and were re-aimed at a sidecar whose
name does not hold its language when a taken name stopped refusing: a
rename now follows Existing Subtitle Files, numbering past the name under
Keep both and under Replace, and taking it under Embedded first, with the
file there moved to the next free number. The three mutants above were run
again on that code and are still killed by the re-aimed tests.
test_an_existing_target_is_never_overwritten asserted the refusal and now
asserts the numbered name. Eight mutants, each run against the full suite
(2183 tests) with the three tests that pinned the refusal deselected, and
all eight survived it:

  • the setting ignored, a taken name refused
    as it was                                    → all seven taken-name
                                                   tests
  • Keep both overwriting                        → the four numbering tests
  • Replace overwriting                          → Replace numbers past
  • Embedded first numbering instead             → the three Embedded first
                                                   tests
  • the setting not passed to the rename         → the same three
  • no put-back when the rename fails            → puts the other file back
  • the moved file's revert entry not repointed  → carries the revert entry
  • the two repoints in the other order          → carries the revert entry
"""
import os



class _Flag:
    """Stands in for a SubtitleLanguageFlag row."""

    def __init__(self, extracted_path, detected_language="und", file_id=1):
        self.extracted_path = extracted_path
        self.detected_language = detected_language
        self.stream_index = 2
        self.file_id = file_id


def _rename(flag, lang, db=None):
    from app.api.routes._language_review import _rename_extracted_subtitle

    video = os.path.join(os.path.dirname(flag.extracted_path or ""), "Show.mkv")
    return _rename_extracted_subtitle(flag, lang, video, db)


# ── The ordinary case ────────────────────────────────────────────────────────

def test_the_language_component_is_replaced(tmp_path):
    srt = tmp_path / "Show.und.srt"
    srt.write_text("subtitle text")
    flag = _Flag(str(srt))

    result = _rename(flag, "eng")

    assert result == str(tmp_path / "Show.en.srt")
    assert (tmp_path / "Show.en.srt").exists()
    assert not srt.exists()


def test_suffixes_after_the_language_are_kept(tmp_path):
    """
    Show.und.forced.srt has to become Show.en.forced.srt and go on being
    the forced one. Rebuilding the name from the language alone loses the
    suffix, and Plex then stops treating it as forced — a subtitle that
    silently starts appearing over dialogue it should not.
    """
    srt = tmp_path / "Show.und.forced.srt"
    srt.write_text("forced subtitle")
    flag = _Flag(str(srt))

    result = _rename(flag, "eng")

    assert os.path.basename(result) == "Show.en.forced.srt"


def test_only_the_language_component_is_touched(tmp_path):
    """
    A file whose title happens to contain the language code must not have
    the wrong part rewritten. Replacing the first match turns
    und.Chronicles.und.srt into en.Chronicles.und.srt.
    """
    srt = tmp_path / "und.Chronicles.und.srt"
    srt.write_text("subtitle text")
    flag = _Flag(str(srt))

    result = _rename(flag, "eng")

    assert os.path.basename(result) == "und.Chronicles.en.srt"


def test_the_flag_is_updated_to_the_new_path(tmp_path):
    """
    Otherwise the row still names a file that no longer exists, and a
    second correction has nothing to act on.
    """
    srt = tmp_path / "Show.und.srt"
    srt.write_text("subtitle text")
    flag = _Flag(str(srt))

    _rename(flag, "eng")

    assert flag.extracted_path == str(tmp_path / "Show.en.srt")


# ── One row per track ────────────────────────────────────────────────────────

def _flags_db():
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, MediaFile
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    media = MediaFile(path="/m/Show.mkv", filename="Show.mkv", directory="/m",
                      size=1, mtime=1.0)
    db.add(media)
    db.commit()
    return db, media


def _upsert(db, media, mismatches):
    from types import SimpleNamespace

    from app.core.scanner import _upsert_language_flags

    _upsert_language_flags(db, media, SimpleNamespace(
        audio_language_mismatch=None,
        undefined_audio_flags=[],
        subtitle_language_mismatches=mismatches))
    db.commit()


def test_every_flagged_track_gets_its_own_row():
    """
    Reported from a real library: a file with three undefined subtitles
    showed one in review. Extraction had written three .srt files, so the
    other two kept "und" in their names with nothing offering to correct
    them.
    """
    from app.database.models import SubtitleLanguageFlag

    db, media = _flags_db()
    _upsert(db, media, [
        {"stream_index": 2, "language": "und",
         "extracted_path": "/m/Show.und.forced.srt"},
        {"stream_index": 3, "language": "und",
         "extracted_path": "/m/Show.dubtitle.und.srt"},
        {"stream_index": 4, "language": "und",
         "extracted_path": "/m/Show.und.sdh.srt"},
    ])

    flags = db.query(SubtitleLanguageFlag).order_by(
        SubtitleLanguageFlag.stream_index).all()
    assert [f.stream_index for f in flags] == [2, 3, 4]
    assert [f.extracted_path for f in flags] == [
        "/m/Show.und.forced.srt", "/m/Show.dubtitle.und.srt", "/m/Show.und.sdh.srt"]


def test_rows_are_matched_by_track_not_replaced_wholesale():
    """
    A rescan updates each track's own row. Matching by file alone would
    rewrite one row three times and leave two behind, or delete and
    recreate them and lose the recorded sidecar paths.
    """
    from app.database.models import SubtitleLanguageFlag

    db, media = _flags_db()
    _upsert(db, media, [
        {"stream_index": 2, "language": "und",
         "extracted_path": "/m/Show.und.forced.srt"},
        {"stream_index": 3, "language": "und",
         "extracted_path": "/m/Show.dubtitle.und.srt"},
    ])
    first_ids = {f.stream_index: f.id
                 for f in db.query(SubtitleLanguageFlag).all()}

    _upsert(db, media, [
        {"stream_index": 2, "language": "und"},
        {"stream_index": 3, "language": "und"},
    ])

    flags = {f.stream_index: f for f in db.query(SubtitleLanguageFlag).all()}
    assert {si: f.id for si, f in flags.items()} == first_ids
    assert flags[2].extracted_path == "/m/Show.und.forced.srt"
    assert flags[3].extracted_path == "/m/Show.dubtitle.und.srt"


def test_a_track_that_is_no_longer_flagged_loses_its_row():
    """
    Answering one track's language resolves it, and its row should go
    while the others stay. Clearing all of them would take the remaining
    questions away with the answer.
    """
    from app.database.models import SubtitleLanguageFlag

    db, media = _flags_db()
    _upsert(db, media, [
        {"stream_index": 2, "language": "und"},
        {"stream_index": 3, "language": "und"},
    ])

    _upsert(db, media, [{"stream_index": 3, "language": "und"}])

    assert [f.stream_index for f in db.query(SubtitleLanguageFlag).all()] == [3]


def test_ignoring_a_file_clears_all_of_its_rows():
    """
    Ignore is a per-file decision — "stop asking me about this one" — so
    it has to silence every track, not the first.
    """
    from app.database.models import SubtitleLanguageFlag

    db, media = _flags_db()
    _upsert(db, media, [
        {"stream_index": 2, "language": "und"},
        {"stream_index": 3, "language": "und"},
    ])

    media.subtitle_language_ignored = True
    _upsert(db, media, [
        {"stream_index": 2, "language": "und"},
        {"stream_index": 3, "language": "und"},
    ])

    assert db.query(SubtitleLanguageFlag).count() == 0


# ── Surviving the job that raises it ─────────────────────────────────────────

def test_a_row_survives_the_job_while_its_sidecar_exists(tmp_path):
    """
    The failure that made every other part of this unreachable.

    Extraction removes the track from the mux, so the re-analysis
    _finish_job runs on the OUTPUT sees no subtitle tracks and reports no
    mismatches. Every row was then deleted — the review page emptied
    itself the moment the work finished, and three files named "und" were
    left with nothing offering to correct them.

    "No such track any more" does not mean "no longer a problem" here. It
    means the tag can no longer be fixed in the file and only the filename
    is still correctable, which is when the question matters most.
    """
    from app.database.models import SubtitleLanguageFlag

    srt = tmp_path / "Show.und.forced.srt"
    srt.write_text("extracted")

    db, media = _flags_db()
    _upsert(db, media, [{"stream_index": 2, "language": "und",
                         "extracted_path": str(srt)}])

    # The post-job re-analysis: no subtitle tracks left in the file.
    _upsert(db, media, [])

    assert db.query(SubtitleLanguageFlag).count() == 1


def test_a_row_goes_once_its_sidecar_is_gone(tmp_path):
    """
    The other half. Nothing is left to correct once the file has been
    deleted, so the question should stop being asked rather than sit there
    permanently unanswerable.
    """
    from app.database.models import SubtitleLanguageFlag

    srt = tmp_path / "Show.und.forced.srt"
    srt.write_text("extracted")

    db, media = _flags_db()
    _upsert(db, media, [{"stream_index": 2, "language": "und",
                         "extracted_path": str(srt)}])
    srt.unlink()
    _upsert(db, media, [])

    assert db.query(SubtitleLanguageFlag).count() == 0


def test_an_embedded_track_that_is_resolved_still_loses_its_row(tmp_path):
    """
    A subtitle still in the mux has no sidecar, so the ordinary rule
    applies: no longer flagged means no longer asked. The exception is
    only for tracks that have left the file.
    """
    from app.database.models import SubtitleLanguageFlag

    db, media = _flags_db()
    _upsert(db, media, [{"stream_index": 2, "language": "und"}])
    _upsert(db, media, [])

    assert db.query(SubtitleLanguageFlag).count() == 0


def test_ignoring_a_file_clears_rows_even_with_sidecars(tmp_path):
    """
    Ignore has to win over the survival rule, or a file whose subtitles
    were extracted could never be silenced.
    """
    from app.database.models import SubtitleLanguageFlag

    srt = tmp_path / "Show.und.forced.srt"
    srt.write_text("extracted")

    db, media = _flags_db()
    _upsert(db, media, [{"stream_index": 2, "language": "und",
                         "extracted_path": str(srt)}])

    media.subtitle_language_ignored = True
    _upsert(db, media, [])

    assert db.query(SubtitleLanguageFlag).count() == 0


# ── Keeping the revert point in step ─────────────────────────────────────────

def _revert_point(db, file_id, created_path):
    """A revert point whose job created `created_path`."""
    import json

    from app.database.models import RevertPoint

    point = RevertPoint(
        file_id=file_id, sidecar_path="/recycle/1_1.remuxarr_revert",
        sidecar_size=1, original_path="/m/Show.mkv",
        manifest=json.dumps({
            "version": 2, "streams": [],
            "created_files": [{"path": created_path, "size": 13, "mtime": 1.0}],
        }),
    )
    db.add(point)
    db.commit()
    return point


def test_a_rename_is_followed_into_the_revert_point(tmp_path):
    """
    Reported after the rename shipped. A revert removes the subtitle files
    its job created, matching them by the path recorded at capture — so
    renaming one without telling the revert point means the match fails,
    the revert re-embeds the subtitle, and the sidecar stays. The user
    ends up with it twice, which is the exact duplication that cleanup
    exists to prevent.
    """
    import json

    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, RevertPoint
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()

    srt = tmp_path / "Show.und.srt"
    srt.write_text("subtitle text")
    _revert_point(db, 1, str(srt))

    new_path = _rename(_Flag(str(srt)), "eng", db)
    db.commit()

    manifest = json.loads(db.query(RevertPoint).one().manifest)
    assert [e["path"] for e in manifest["created_files"]] == [new_path]


def test_the_fingerprint_survives_the_rename(tmp_path):
    """
    os.rename preserves size and mtime, so the recorded fingerprint is
    still accurate — and still protects a file the user has edited since.
    Rewriting it here would adopt whatever the file looks like now and
    quietly disarm that check.
    """
    import json

    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, RevertPoint
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()

    srt = tmp_path / "Show.und.srt"
    srt.write_text("subtitle text")
    _revert_point(db, 1, str(srt))

    _rename(_Flag(str(srt)), "eng", db)
    db.commit()

    entry = json.loads(db.query(RevertPoint).one().manifest)["created_files"][0]
    assert entry["size"] == 13
    assert entry["mtime"] == 1.0


def test_only_the_renamed_entry_is_rewritten(tmp_path):
    """
    A job that extracts three subtitles records three created files, and
    review corrects them one at a time. Rewriting every entry to the path
    of whichever was just renamed would collapse all three onto one name —
    so a revert would remove that one and leave the other two behind, with
    the manifest claiming otherwise.
    """
    import json

    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, RevertPoint
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()

    renaming = tmp_path / "Show.und.srt"
    renaming.write_text("subtitle text")
    other = tmp_path / "Show.ger.srt"
    other.write_text("german subtitle")

    point = RevertPoint(
        file_id=1, sidecar_path="/recycle/1_1.remuxarr_revert", sidecar_size=1,
        original_path="/m/Show.mkv",
        manifest=json.dumps({"version": 2, "streams": [], "created_files": [
            {"path": str(renaming), "size": 13, "mtime": 1.0},
            {"path": str(other), "size": 15, "mtime": 2.0},
        ]}))
    db.add(point)
    db.commit()

    new_path = _rename(_Flag(str(renaming)), "eng", db)
    db.commit()

    paths = [e["path"] for e in
             json.loads(db.query(RevertPoint).one().manifest)["created_files"]]
    assert paths == [new_path, str(other)]


def test_another_files_revert_point_is_not_touched(tmp_path):
    """
    Filtered by file_id. Without that, correcting one subtitle rewrites
    the created-file records of every revert point in the bin.
    """
    import json

    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, RevertPoint
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()

    srt = tmp_path / "Show.und.srt"
    srt.write_text("subtitle text")
    _revert_point(db, 1, str(srt))
    other = _revert_point(db, 2, "/m/Other.und.srt")

    _rename(_Flag(str(srt), file_id=1), "eng", db)
    db.commit()

    untouched = json.loads(db.get(RevertPoint, other.id).manifest)
    assert untouched["created_files"][0]["path"] == "/m/Other.und.srt"


# ── Surviving a rescan ───────────────────────────────────────────────────────

def test_a_rescan_does_not_blank_the_recorded_path(tmp_path, monkeypatch):
    """
    The path is recorded once, when the extraction happens. Every rescan
    afterwards produces NO extract action for that track — it is no longer
    in the mux — so a plain assignment would overwrite the one record of
    where the sidecar went with None, and the review would lose the
    ability to rename it.

    This is the ordinary sequence, not an edge case: process the file,
    then let any later scan touch it.
    """
    from types import SimpleNamespace

    from sqlalchemy.orm import sessionmaker

    from app.core.scanner import _upsert_language_flags
    from app.database.models import Base, MediaFile, SubtitleLanguageFlag
    from tests.conftest import memory_engine

    engine = memory_engine()
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()

    media = MediaFile(path="/m/Show.mkv", filename="Show.mkv", directory="/m",
                      size=1, mtime=1.0)
    db.add(media)
    db.commit()

    # The scan that extracted it knows the path.
    _upsert_language_flags(db, media, SimpleNamespace(
        audio_language_mismatch=None,
        undefined_audio_flags=[],
        subtitle_language_mismatches=[{"stream_index": 2, "language": "und",
                                       "extracted_path": "/m/Show.und.srt"}]))
    db.commit()

    # A later scan: the track is gone from the mux, so no path this time.
    _upsert_language_flags(db, media, SimpleNamespace(
        audio_language_mismatch=None,
        undefined_audio_flags=[],
        subtitle_language_mismatches=[{"stream_index": 2, "language": "und"}]))
    db.commit()

    flag = db.query(SubtitleLanguageFlag).one()
    assert flag.extracted_path == "/m/Show.und.srt", (
        "the rescan forgot where the subtitle was extracted to"
    )


# ── Refusing ─────────────────────────────────────────────────────────────────

def test_an_embedded_track_has_nothing_to_rename(tmp_path):
    """
    A subtitle still in the mux has no sidecar; correcting its tag is
    enough on its own, and the reprocess handles that.
    """
    assert _rename(_Flag(None), "eng") is None


def test_a_missing_file_is_not_renamed(tmp_path, caplog):
    """
    Someone deleting an extracted subtitle is an ordinary thing to do, not
    a fault. Without the existence check the rename is attempted anyway,
    fails, and is caught by the same handler — the outcome is identical
    and every deleted sidecar logs a warning about a file the user removed
    on purpose.
    """
    import logging

    with caplog.at_level(logging.WARNING):
        assert _rename(_Flag(str(tmp_path / "gone.und.srt")), "eng") is None

    assert not [r for r in caplog.records if r.levelno >= logging.WARNING], (
        "a deliberately deleted subtitle was reported as a problem"
    )


def test_a_name_without_the_language_is_left_alone(tmp_path):
    """
    If the recorded name does not carry the language it was extracted
    under, this is not the file we think it is — or the naming scheme has
    changed underneath us. Either way, guessing which component to rewrite
    would rename it wrongly.
    """
    srt = tmp_path / "Show.srt"
    srt.write_text("subtitle text")

    assert _rename(_Flag(str(srt)), "eng") is None
    assert srt.exists()


def test_an_existing_target_is_never_overwritten(tmp_path):
    """
    Something is already called Show.en.srt — quite possibly a subtitle
    the user downloaded for exactly this language. Renaming over it would
    destroy a file nobody asked to replace, to fix a filename. The sidecar
    takes the next free number instead, as an extracted one does under Keep
    both, the default of Existing Subtitle Files. This used to refuse, and
    the sidecar kept "und".
    """
    srt = tmp_path / "Show.und.srt"
    srt.write_text("extracted")
    theirs = tmp_path / "Show.en.srt"
    theirs.write_text("downloaded by Bazarr")

    numbered = tmp_path / "Show.2.en.srt"
    assert _rename(_Flag(str(srt)), "eng") == str(numbered)
    assert numbered.read_text() == "extracted"
    assert not srt.exists()
    assert theirs.read_text() == "downloaded by Bazarr"


def test_a_sidecar_left_behind_by_a_renamed_video_keeps_its_own_name(tmp_path):
    """
    The video was renamed and this subtitle was not, so nothing says where
    its own name ends. Numbered by the video's name, the letters after it
    were cut off at the wrong place, and the file took the video's name.
    """
    from app.api.routes._language_review import _rename_extracted_subtitle

    srt = tmp_path / "Old Title.und.srt"
    srt.write_text("extracted")
    (tmp_path / "Old Title.en.srt").write_text("downloaded by Bazarr")

    renamed = _rename_extracted_subtitle(_Flag(str(srt)), "eng",
                                         str(tmp_path / "New.mkv"))

    assert renamed == str(tmp_path / "Old Title.en.2.srt")
    assert sorted(os.listdir(tmp_path)) == ["Old Title.en.2.srt", "Old Title.en.srt"]


def test_choosing_the_language_it_already_has_is_a_no_op(tmp_path):
    """
    Nothing to rename, and nothing wrong either: the name already carries
    the answer, so the path comes back unchanged. This returned None, the
    value every refusal returns, which left the caller unable to tell a
    settled sidecar from one it could not rename.
    """
    srt = tmp_path / "Show.und.srt"
    srt.write_text("subtitle text")

    assert _rename(_Flag(str(srt)), "und") == str(srt)
    assert srt.exists()


def test_a_failed_rename_does_not_raise(tmp_path, monkeypatch):
    """
    The language override is committed before this runs and is the part
    that matters. Raising here would report the whole correction as failed
    and leave the user unsure whether their answer was recorded.
    """
    import app.api.routes._language_review as mod

    srt = tmp_path / "Show.und.srt"
    srt.write_text("subtitle text")

    def boom(*_a, **_k):
        raise OSError("read-only file system")

    monkeypatch.setattr(mod.os, "rename", boom)

    assert _rename(_Flag(str(srt)), "eng") is None
    assert srt.exists()


# ── Dry run ─────────────────────────────────────────────────────────────────
#
# Mutation, 5 applied. These pin the guard rather than showing it was once
# exposed: the guard did not exist before this change, so there was no
# baseline mutant to run. What the baseline showed instead is that the whole
# suite was green while a dry run renamed files on disk.
#
#   • The guard inverted                          → killed
#   • The guard neutralised (if True)              → killed
#   • The rename loop deleted                      → killed
#   • The flag deletion deleted                    → killed
#   • dry_run always reported False                → killed
#
# The middle two are also killed by test_applying_consumes_only_the_flag_it_
# answered in test_language_review_isolation.py, which already covered the
# real-run path; the positive control below is what makes them fail for a
# reason this file states.


def _apply_under(db, flag_ids, dry_run, monkeypatch):
    """apply_language with dry_run_mode forced, and the reprocess stubbed out."""
    import app.api.routes._language_review as lr
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.subtitle_language import apply_language

    monkeypatch.setattr(lr, "get_app_settings",
                        lambda _db: {"dry_run_mode": dry_run})
    monkeypatch.setattr(lr, "_process_file", lambda *a, **k: None)
    return apply_language(
        ApplyRequest(flag_ids=flag_ids, target_language="eng"), db)


def _flagged_with_sidecar(tmp_path):
    """A file whose subtitle has been extracted, plus the row asking about it."""
    from app.database.models import MediaFile, SubtitleLanguageFlag
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base
    from tests.engine_disposal import dispose_after_test

    mkv = tmp_path / "Show.mkv"
    mkv.write_bytes(b"video")
    srt = tmp_path / "Show.und.forced.srt"
    srt.write_text("extracted")

    engine = dispose_after_test(create_engine("sqlite://"))
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    media = MediaFile(path=str(mkv), filename="Show.mkv",
                      directory=str(tmp_path), size=5, mtime=1.0)
    db.add(media)
    db.commit()
    # No Track row, and that is the point: extraction takes the subtitle out
    # of the mux, so by the time this question is answered the file has no
    # such track. The row is kept alive anyway, because the sidecar's name is
    # then the only thing left that can carry the language.
    #
    # A Track row was added here once to get past a guard that refused flags
    # naming no current track. That made the fixture describe a file this
    # flow never sees, and hid the guard turning every extracted subtitle's
    # answer into "1 file was not updated".
    flag = SubtitleLanguageFlag(file_id=media.id, stream_index=2,
                                detected_language="und",
                                extracted_path=str(srt))
    db.add(flag)
    db.commit()
    return db, media, flag, srt


def test_dry_run_does_not_rename_the_sidecar(tmp_path, monkeypatch):
    """
    Dry Run Mode says it does not modify any files, and it ships ON: a new
    install's first scan is meant to be a complete preview before anything
    real is touched. The rename ran before dry_run was consulted at all —
    dry_run reached _process_file and nothing else — so answering a
    subtitle's language renamed a file on disk in the one mode that
    promises not to.
    """
    db, _media, flag, srt = _flagged_with_sidecar(tmp_path)

    _apply_under(db, [flag.id], dry_run=True, monkeypatch=monkeypatch)

    assert srt.exists(), "the sidecar was renamed while Dry Run Mode was on"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "Show.mkv", "Show.und.forced.srt",
    ]


def test_dry_run_keeps_the_question_it_could_not_answer(tmp_path, monkeypatch):
    """
    The other half, and the reason skipping the rename alone is not enough.

    Deleting the row is what makes the question stop being asked. The track
    is out of the mux by then, so a rescan reports no mismatch and nothing
    ever recreates it — the sidecar would keep "und" in its name with no
    remaining way to correct it. Under dry run the row has to survive, or a
    preview silently consumes the thing it was previewing.
    """
    from app.database.models import SubtitleLanguageFlag

    db, _media, flag, _srt = _flagged_with_sidecar(tmp_path)

    _apply_under(db, [flag.id], dry_run=True, monkeypatch=monkeypatch)

    assert db.query(SubtitleLanguageFlag).count() == 1, (
        "the review row was consumed by a dry run that changed nothing"
    )


def _flagged_in_file(tmp_path):
    """
    A flagged subtitle still in the mux, with no sidecar: what an undefined
    subtitle looks like when SRT extraction is off. This is the shape an
    answer can be recorded against, since the track is there to describe.
    """
    from app.database.models import MediaFile, SubtitleLanguageFlag, Track
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base
    from tests.engine_disposal import dispose_after_test

    mkv = tmp_path / "Kept.mkv"
    mkv.write_bytes(b"video")

    engine = dispose_after_test(create_engine("sqlite://"))
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    media = MediaFile(path=str(mkv), filename="Kept.mkv",
                      directory=str(tmp_path), size=5, mtime=1.0)
    db.add(media)
    db.commit()
    db.add(Track(file_id=media.id, stream_index=2, track_type="subtitle",
                 codec="subrip", language="und"))
    flag = SubtitleLanguageFlag(file_id=media.id, stream_index=2,
                                detected_language="und")
    db.add(flag)
    db.commit()
    return db, media, flag


def test_dry_run_still_records_the_choice(tmp_path, monkeypatch):
    """
    The override is a decision, not a file. It is what makes the correction
    land once dry run is turned off, and the endpoint commits it separately
    for exactly that reason — so it stays, and the response says which mode
    it ran in.

    On a track still in the file, which is the answer an override can carry.
    An extracted subtitle has no track left to describe, and its answer is
    the sidecar's name instead — the tests either side of this one.
    """
    from app.core.scanner import (_load_track_answers, _track_to_dict,
                                  resolve_track_answers)
    from app.database.models import Track

    db, media, flag = _flagged_in_file(tmp_path)

    result = _apply_under(db, [flag.id], dry_run=True, monkeypatch=monkeypatch)

    db.refresh(media)
    tracks = [_track_to_dict(t) for t in
              db.query(Track).filter(Track.file_id == media.id).all()]
    assert resolve_track_answers(
        _load_track_answers(media, "subtitle_language_overrides"), tracks
    ) == {2: "eng"}
    assert result["dry_run"] is True


def test_a_real_apply_still_renames_and_clears_the_row(tmp_path, monkeypatch):
    """
    The positive control. Without it, the two tests above would pass against
    an endpoint that had stopped renaming and stopped clearing rows in every
    mode.
    """
    from app.database.models import SubtitleLanguageFlag

    db, _media, flag, _srt = _flagged_with_sidecar(tmp_path)

    result = _apply_under(db, [flag.id], dry_run=False, monkeypatch=monkeypatch)

    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "Show.en.forced.srt", "Show.mkv",
    ]
    assert db.query(SubtitleLanguageFlag).count() == 0
    assert result["dry_run"] is False


def test_answering_an_extracted_subtitle_records_no_override(tmp_path, monkeypatch):
    """
    There is no track left to describe. The answer to an extracted subtitle
    is its sidecar's name, and the column that carries answers is keyed by
    what a track IS — so an entry for one that is gone would match nothing,
    for ever.

    It used to be written under the bare stream number, which the decision
    engine stopped reading when answers moved to descriptors. Writing one
    again would be dead weight that looks like a recorded decision.
    """
    db, media, flag, _srt = _flagged_with_sidecar(tmp_path)

    _apply_under(db, [flag.id], dry_run=False, monkeypatch=monkeypatch)

    db.refresh(media)
    assert media.subtitle_language_overrides in (None, "{}")


def test_a_sidecar_that_is_gone_is_reported_not_answered(tmp_path, monkeypatch):
    """
    A row naming neither a track in the file nor a file on disk describes
    nothing that can be corrected. Counting it as answered would delete the
    question and report a rename that never happened.
    """
    from app.database.models import SubtitleLanguageFlag

    db, _media, flag, srt = _flagged_with_sidecar(tmp_path)
    srt.unlink()

    result = _apply_under(db, [flag.id], dry_run=False, monkeypatch=monkeypatch)

    assert result["applied"] == 0
    assert [e["file_id"] for e in result["errors"]] == [1]
    assert db.query(SubtitleLanguageFlag).count() == 1


# ── A rename that does not happen keeps the question ────────────────────────
#
# The answer to an extracted subtitle is its filename, so a sidecar left
# with its old name has not been answered. apply_language deleted the
# question whatever the rename returned, and reported success. Mutation
# record in the module docstring.

def _apply_lang(db, flag_ids, lang, monkeypatch, srt_mode=None):
    """
    apply_language for real (not dry run), the reprocess stubbed out.
    srt_mode sets Existing Subtitle Files; None leaves it unset, so the
    default applies.
    """
    import app.api.routes._language_review as lr
    from app.api.routes._language_review import ApplyRequest
    from app.api.routes.subtitle_language import apply_language

    cfg = {"dry_run_mode": False}
    if srt_mode is not None:
        cfg["existing_srt_handling"] = srt_mode
    monkeypatch.setattr(lr, "get_app_settings", lambda _db: cfg)
    monkeypatch.setattr(lr, "_process_file", lambda *a, **k: None)
    return apply_language(ApplyRequest(flag_ids=flag_ids, target_language=lang), db)


def _left(db):
    from app.database.models import SubtitleLanguageFlag
    db.expire_all()
    return [f.id for f in db.query(SubtitleLanguageFlag)]


def _without_the_language(db, flag, srt):
    """Rename the sidecar to a name the rename refuses: no language in it."""
    renamed = srt.parent / "Show.forced.srt"
    srt.rename(renamed)
    flag.extracted_path = str(renamed)
    db.commit()
    return renamed


def test_a_sidecar_that_cannot_be_renamed_keeps_its_question_and_says_so(
        tmp_path, monkeypatch):
    """
    The name does not hold the language it was extracted under, so there is
    nothing the rename can safely replace. The question was deleted anyway
    and the sidecar kept its name for good, with a response saying it had
    been applied. This was the review's case of a taken name, until a taken
    name stopped refusing (see the Existing Subtitle Files tests below).
    """
    db, _media, flag, srt = _flagged_with_sidecar(tmp_path)
    renamed = _without_the_language(db, flag, srt)

    result = _apply_lang(db, [flag.id], "eng", monkeypatch)

    assert _left(db) == [flag.id], "the question went although nothing was renamed"
    assert renamed.exists()
    assert [e["file_id"] for e in result["errors"]] == [flag.file_id]
    assert "Show.forced.srt" in result["errors"][0]["error"]


def test_only_the_question_that_was_not_renamed_stays(tmp_path, monkeypatch):
    """
    One file, two questions: an extracted subtitle whose sidecar cannot be
    renamed, and an undefined subtitle still in the file. The second's answer is stored
    against its track and needs no file, so its question goes; read as a
    refusal because it has no sidecar to rename, it would stay for ever.
    """
    from app.core.scanner import (_load_track_answers, _track_to_dict,
                                  resolve_track_answers)
    from app.database.models import SubtitleLanguageFlag, Track

    db, media, extracted, srt = _flagged_with_sidecar(tmp_path)
    _without_the_language(db, extracted, srt)
    db.add(Track(file_id=media.id, stream_index=3, track_type="subtitle",
                 codec="subrip", language="und"))
    embedded = SubtitleLanguageFlag(file_id=media.id, stream_index=3,
                                    detected_language="und")
    db.add(embedded)
    db.commit()

    _apply_lang(db, [extracted.id, embedded.id], "eng", monkeypatch)

    assert _left(db) == [extracted.id]
    db.refresh(media)
    tracks = [_track_to_dict(t) for t in
              db.query(Track).filter(Track.file_id == media.id)]
    assert resolve_track_answers(
        _load_track_answers(media, "subtitle_language_overrides"), tracks) == {3: "eng"}


# ── A taken name follows Existing Subtitle Files ─────────────────────────────
#
# Through apply_language, so the setting is read where the endpoint reads
# it. The sidecar is Show.und.forced.srt and its answer English, so the name
# it wants is Show.en.forced.srt, which holds another file in each test.

def _taken(tmp_path, content="downloaded by Bazarr"):
    theirs = tmp_path / "Show.en.forced.srt"
    theirs.write_text(content)
    return theirs


def test_keep_both_numbers_past_a_taken_name(tmp_path, monkeypatch):
    db, _media, flag, srt = _flagged_with_sidecar(tmp_path)
    theirs = _taken(tmp_path)

    result = _apply_lang(db, [flag.id], "eng", monkeypatch)

    assert (tmp_path / "Show.2.en.forced.srt").read_text() == "extracted"
    assert theirs.read_text() == "downloaded by Bazarr"
    assert not srt.exists()
    assert _left(db) == [] and result["errors"] == []


def test_keep_both_takes_the_first_free_number(tmp_path, monkeypatch):
    db, _media, flag, _srt = _flagged_with_sidecar(tmp_path)
    _taken(tmp_path)
    (tmp_path / "Show.2.en.forced.srt").write_text("an earlier one")

    _apply_lang(db, [flag.id], "eng", monkeypatch, srt_mode="keep_both")

    assert (tmp_path / "Show.3.en.forced.srt").read_text() == "extracted"
    assert (tmp_path / "Show.2.en.forced.srt").read_text() == "an earlier one"


def test_replace_numbers_past_too_rather_than_overwrite(tmp_path, monkeypatch):
    """
    The one place the setting is not followed to the letter. The name can
    belong to another subtitle Remuxarr extracted from the same video, its
    English track say, and replacing it would leave that track's only copy
    outside the video gone. Extraction never meets that case, as it numbers
    its own tracks apart, so Replace was never about it.
    """
    db, _media, flag, _srt = _flagged_with_sidecar(tmp_path)
    theirs = _taken(tmp_path, "the video's own English track")

    _apply_lang(db, [flag.id], "eng", monkeypatch, srt_mode="replace")

    assert theirs.read_text() == "the video's own English track"
    assert (tmp_path / "Show.2.en.forced.srt").read_text() == "extracted"


def test_embedded_first_takes_the_name_and_moves_the_other_file(tmp_path, monkeypatch):
    db, _media, flag, _srt = _flagged_with_sidecar(tmp_path)
    theirs = _taken(tmp_path)

    result = _apply_lang(db, [flag.id], "eng", monkeypatch, srt_mode="embedded_first")

    assert theirs.read_text() == "extracted"
    assert (tmp_path / "Show.2.en.forced.srt").read_text() == "downloaded by Bazarr"
    assert _left(db) == [] and result["errors"] == []


def test_embedded_first_carries_the_moved_files_revert_entry_with_it(tmp_path,
                                                                     monkeypatch):
    """
    The file moved aside is the video's own English track, extracted by the
    same job and recorded in its revert point. Its entry has to follow it to
    .2, and the renamed sidecar's entry has to land on the name. Both are
    found by path, so the order matters: repoint the sidecar's onto the name
    first, and moving the name's entries to .2 takes it along.
    """
    import json

    from app.database.models import RevertPoint

    db, media, flag, srt = _flagged_with_sidecar(tmp_path)
    theirs = _taken(tmp_path, "the video's own English track")
    point = RevertPoint(
        file_id=media.id, sidecar_path="/recycle/1_1.remuxarr_revert",
        sidecar_size=1, original_path="/m/Show.mkv",
        manifest=json.dumps({"version": 2, "streams": [], "created_files": [
            {"path": str(theirs), "size": 1, "mtime": 1.0},
            {"path": str(srt), "size": 2, "mtime": 2.0},
        ]}))
    db.add(point)
    db.commit()

    _apply_lang(db, [flag.id], "eng", monkeypatch, srt_mode="embedded_first")

    db.refresh(point)
    entries = {e["size"]: e["path"] for e in json.loads(point.manifest)["created_files"]}
    assert entries == {1: str(tmp_path / "Show.2.en.forced.srt"),
                       2: str(theirs)}


def test_embedded_first_puts_the_other_file_back_if_the_rename_fails(tmp_path,
                                                                     monkeypatch):
    import app.api.routes._language_review as mod

    db, _media, flag, srt = _flagged_with_sidecar(tmp_path)
    theirs = _taken(tmp_path)
    real_rename = os.rename
    calls = []

    def second_fails(src, dst):
        calls.append((src, dst))
        if len(calls) == 2:
            raise OSError("read-only file system")
        real_rename(src, dst)

    monkeypatch.setattr(mod.os, "rename", second_fails)

    result = _apply_lang(db, [flag.id], "eng", monkeypatch, srt_mode="embedded_first")

    assert len(calls) == 3, "the move aside was not put back"
    assert theirs.read_text() == "downloaded by Bazarr"
    assert srt.read_text() == "extracted"
    assert not (tmp_path / "Show.2.en.forced.srt").exists()
    assert _left(db) == [flag.id] and len(result["errors"]) == 1
