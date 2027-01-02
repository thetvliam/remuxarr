"""
Schema migration on databases that already exist.

create_all() only creates missing TABLES. It never alters existing ones,
so every column added after a table first shipped is invisible on any
install that already has that table — and the failure is quiet and late.
Nothing goes wrong at startup. The first symptom is an OperationalError
from whatever background task happens to touch the column first, which on
a real install was the retention sweep, sixty seconds after boot, in a log
nobody was watching.

revert_points hit this twice at once, and only one half showed:

  • detached_at was added and never migrated. That is what appeared in
    the log — a crashing sweep.
  • file_id had to become nullable, and SQLite cannot ALTER a column's
    nullability. Nothing at all reported this. The first symptom would
    have been an IntegrityError inside cleanup_deleted_files, which runs
    unattended on every scan, on the first file the user renamed.

The second is the reason for test_the_live_schema_matches_the_models
below. A per-column test would have caught the missing detached_at and
sailed straight past the constraint, because a column can be present and
still wrong.

Verified by mutation, 12 applied, 12 killed:

  • detached_at migration removed              → killed
  • file_id rebuild never called               → killed
  • rebuild guard inverted (runs every startup)→ killed
  • rebuild drops rows instead of copying them → killed
  • stale indexes left on the renamed table    → killed
  • scratch table left behind                  → killed
  • font_attachments migration removed         → killed
  • font_attachments migrated with DEFAULT 0   → killed
  • encoding relabel never run                 → killed
  • encoding relabel labelling image reviews   → killed
  • encoding relabel touching rows not in review → killed
  • processed_digest migration removed         → killed

The first initially SURVIVED, and the reason is worth keeping: the
rebuild recreates revert_points from the model, so it adds detached_at
too and the ADD COLUMN is currently unreachable. That makes it dead
code today and load-bearing the day the rebuild is deleted — which is
the intent, once every deployed install has started once.
test_the_column_migration_stands_on_its_own pins it against the shape
the world is in on that day.

Six more for the per-track reason labels, each run against the full
1532-test suite before its test existed, and all six survived:

  • per-track labels never run                 → killed
  • a font review's tracks labelled image      → killed
  • a null-reason review's tracks labelled styled → killed
  • a track labelled whatever its codec        → killed
  • the labels running before the encoding relabel → killed
  • the labels reaching rows not in review     → killed

A seventh is equivalent, checked rather than assumed: labelling a track that
already has a reason. It survives these tests too, because no writer
produces a row where that differs. Every track that already has a reason
either carries the label its review implies, or is a styled track on a
mixed image review, and the codec check skips that one first.

Five more for moving audio flags to one row per track. Each was run against
the full suite before the tests for it existed (1539 tests: the 1540 then,
less the test that pinned the old shape), and all five survived:

  • the audio rebuild never run                → killed
  • its uniqueness left on the file alone      → killed
  • its uniqueness dropped altogether          → killed
  • the rebuild repeated on every startup      → killed
  • the carried-over rows labelled "threshold" → killed

Three for releasing the files the undefined-audio threshold was holding,
each run against the full suite before the tests at the end of this file
existed, and all three survived:

  • the release never run                      → killed
  • it reaching subtitle reviews too           → killed
  • it re-stamping files already stamped       → killed

Three for re-keying the stored answers from stream numbers to descriptors,
each run against the full suite before the tests at the end of this file
existed, and all three survived:

  • the re-keying never run                    → killed
  • answers it could not match kept anyway     → killed
  • writing and logging on every startup       → killed

One for media_files.reevaluate_after_job, run against the full suite first
and surviving it, because the live-schema test creates media_files whole:

  • its ADD COLUMN missing                     → killed

One for a backup imported before the restart, which init_db puts in place
first (session.apply_pending_import), surviving the suite first:

  • the swap made after the migrations         → killed

Four for putting the session module back after a test points the engine at
a database of its own (_point_the_engine_at, PARKED 1), each run against
the full suite before test_the_run_gets_its_own_database_back existed. The
first three were killed there only by file order, through
test_planned_action_cleanup and test_scan_and_cancellation; the fourth
survived. Against this file alone all four are killed by that test:

  • the session globals never handed to monkeypatch  → killed
  • handed over after the reload, not before         → killed
  • only the engine handed over                      → killed
  • the temporary engine left open                   → killed

One for the same helper handing each engine it builds to be disposed when
the test ends (tests/engine_disposal.py). _restore_the_engine closes only
the engine session holds when it is called, so a test that points the
engine again inside a fixture that already had left the fixture's engine
open, and Python 3.13 warns as it is collected. Run against this file,
test_setting_values, test_planned_action_cleanup and test_recording_signs,
the four that use the helper:

  • the engine not handed over      → killed on 3.13, through pytest.ini's
                                      unclosed-database line; 3.12 has no
                                      warning to see, and it survives there

One for revert_points.sidecar_path becoming nullable, so a point can store
no tracks, run against the full suite before its tests existed. It failed
there only test_the_documented_test_counts_are_current, which failed with
no mutant as well while test_revert_no_sidecar.py was new and the counts
not yet updated, so it survived:

  • the sidecar_path rebuild never run → killed
"""
import importlib
import json
import sqlite3

import pytest
from sqlalchemy import create_engine, inspect

from tests.engine_disposal import dispose_after_test


# The revert_points table exactly as it first shipped: file_id NOT NULL,
# no detached_at. Written out rather than generated, because the point is
# to test against what is actually deployed, not against a shape derived
# from the models we are checking.
LEGACY_REVERT_POINTS = """
CREATE TABLE revert_points (
    id INTEGER NOT NULL PRIMARY KEY,
    file_id INTEGER NOT NULL,
    sidecar_path VARCHAR NOT NULL,
    sidecar_size BIGINT,
    manifest TEXT NOT NULL,
    original_path VARCHAR NOT NULL,
    original_container VARCHAR,
    processed_size BIGINT,
    processed_mtime FLOAT,
    created_at DATETIME,
    FOREIGN KEY(file_id) REFERENCES media_files (id) ON DELETE CASCADE
)
"""


@pytest.fixture
def upgraded(tmp_path, monkeypatch):
    """A database carrying the previously-released revert_points table."""

    path = tmp_path / "remuxarr.db"
    conn = sqlite3.connect(path)
    conn.execute(LEGACY_REVERT_POINTS)
    conn.execute("CREATE INDEX ix_revert_points_file_id ON revert_points (file_id)")
    conn.execute(
        "INSERT INTO revert_points "
        "(file_id, sidecar_path, sidecar_size, manifest, original_path) "
        "VALUES (7, '/recycle/7_1.remuxarr_revert', 4096, '{\"version\": 2}', "
        "'/m/Show.mkv')"
    )
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    yield path, session_mod

    _restore_the_engine(session_mod)


def _point_the_engine_at(path, monkeypatch):
    """
    Rebuild session.engine against `path`, without replacing the settings
    OBJECT.

    The obvious version of this reloads app.config, and that quietly
    breaks other test files. Reloading a module rebinds its globals, so
    app.config.settings becomes a NEW object — while every module that did
    `from app.config import settings` still holds the old one. A later
    test patching app.config.settings then patches something app.core.
    recycle has never seen, and its assertions fail for reasons that have
    nothing to do with what it is testing.

    That is order-dependent, so the full suite passed and the breakage
    only appeared when these files ran together in a different order.

    Patching the attribute on the existing object and reloading only
    session — which reads settings.DATABASE_PATH at import to build the
    engine — keeps one settings object alive throughout.

    The reload rebinds session's own globals the same way, so every one of
    them is handed to monkeypatch first, before DATABASE_PATH. monkeypatch
    undoes newest first, so at teardown DATABASE_PATH goes back, then each
    global goes back to the very object it was: the run's engine and
    SessionLocal, and the functions that read them. Teardown used to reload
    session again instead, while DATABASE_PATH still named this test's
    database, so the engine stayed on it for the rest of the run (PARKED 1).
    Everything that looks SessionLocal up when it runs, as every function
    here and the function-level imports in recycle and revert_* do, then
    reached that database. A test that wrongly reached the real SessionLocal
    passed on its tables instead of failing on the run's empty database,
    which is the mistake conftest empties that database to catch.
    """
    import app.config
    import app.database.session as session_mod

    for name, value in list(vars(session_mod).items()):
        if not name.startswith("__"):
            monkeypatch.setattr(session_mod, name, value)
    monkeypatch.setattr(app.config.settings, "DATABASE_PATH", str(path))
    importlib.reload(session_mod)
    # Disposed again when the test ends, because _restore_the_engine closes
    # only the engine session holds when it is called. A test that points
    # the engine a second time, inside a fixture that already had, left the
    # fixture's engine where nothing disposed it.
    dispose_after_test(session_mod.engine)
    return session_mod


def _restore_the_engine(session_mod):
    """
    Close the engine session currently holds, built against this test's
    database. The run's own engine comes back with monkeypatch's teardown
    (_point_the_engine_at), and every engine _point_the_engine_at built is
    disposed when the test ends.
    """
    session_mod.engine.dispose()


def _columns(path):
    conn = sqlite3.connect(path)
    try:
        return {r[1]: {"notnull": r[3]}
                for r in conn.execute("PRAGMA table_info(revert_points)")}
    finally:
        conn.close()


# ── The two failures ─────────────────────────────────────────────────────────

def test_the_run_gets_its_own_database_back(tmp_path):
    """
    After a test points the engine at a database of its own, the session
    module goes back exactly: the run's engine and SessionLocal, the very
    objects, and the functions that read them (PARKED 1). Teardown used to
    reload the module while DATABASE_PATH still named the test's database,
    so the rest of the run used it. The temporary engine is closed.

    The suite caught this only through file order: test_planned_action_
    cleanup shares these helpers, and test_scan_and_cancellation, which
    happens to run next, then seeded one database and read another. This
    catches it in any order.
    """
    import app.config
    import app.database.session as session_mod

    run_database = app.config.settings.DATABASE_PATH
    engine, factory = session_mod.engine, session_mod.SessionLocal
    defaults, reader = session_mod.DEFAULT_APP_SETTINGS, session_mod.get_app_settings
    path = tmp_path / "remuxarr.db"

    with pytest.MonkeyPatch.context() as mp:
        moved = _point_the_engine_at(path, mp)
        moved.init_db()
        temporary = moved.engine
        assert str(temporary.url) == f"sqlite:///{path}"
        assert temporary.pool.checkedin() > 0, "init_db left no connection to close"
        _restore_the_engine(moved)
        assert temporary.pool.checkedin() == 0, "the temporary engine was left open"

    assert app.config.settings.DATABASE_PATH == run_database
    assert str(session_mod.engine.url) == f"sqlite:///{run_database}", (
        "the engine stayed on the test's database")
    assert session_mod.engine is engine
    assert session_mod.SessionLocal is factory
    assert session_mod.DEFAULT_APP_SETTINGS is defaults
    assert session_mod.get_app_settings is reader


def test_the_missing_column_is_added(upgraded):
    """The half that showed: a sweep crashing on every tick."""
    path, _ = upgraded

    assert "detached_at" in _columns(path)


def test_file_id_becomes_nullable(upgraded):
    """
    The half that showed nothing. Detaching sets file_id to NULL, so on an
    upgraded install the first rename would raise inside
    cleanup_deleted_files — unattended, on every scan.
    """
    path, _ = upgraded

    assert _columns(path)["file_id"]["notnull"] == 0


def test_detaching_actually_works_after_migrating(upgraded):
    """
    The column being nullable is the mechanism; this is the behaviour. A
    rebuild that produced the right PRAGMA output and a broken table would
    pass the test above.
    """
    path, session_mod = upgraded
    from app.database.models import RevertPoint

    with session_mod.SessionLocal() as db:
        point = db.query(RevertPoint).one()
        point.file_id = None
        db.commit()

        assert db.query(RevertPoint).one().file_id is None


def test_existing_revert_points_survive_the_rebuild(upgraded):
    """
    The table is recreated, not altered. Losing its contents would empty a
    user's recycle bin on upgrade — the one thing it exists to protect.
    """
    path, session_mod = upgraded
    from app.database.models import RevertPoint

    with session_mod.SessionLocal() as db:
        point = db.query(RevertPoint).one()
        assert point.file_id == 7
        assert point.original_path == "/m/Show.mkv"
        assert point.sidecar_size == 4096
        assert point.detached_at is None


def test_the_rebuild_restores_the_indexes(upgraded):
    """
    Indexes follow a renamed table. Left behind they collide with the ones
    the model creates; dropped and not recreated, the queries that
    motivated them quietly table-scan.
    """
    path, _ = upgraded
    conn = sqlite3.connect(path)
    try:
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='revert_points'")}
    finally:
        conn.close()

    assert "ix_revert_points_file_id" in names
    assert "ix_revert_points_detached_at" in names
    assert not any(n.endswith("_old") for n in names)


def test_the_scratch_table_is_cleaned_up(upgraded):
    path, _ = upgraded
    conn = sqlite3.connect(path)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()

    assert "_revert_points_old" not in tables


@pytest.fixture
def without_empty_points(tmp_path, monkeypatch):
    """
    revert_points as every install has it before a point could store no
    tracks: file_id nullable and detached_at present, sidecar_path still
    NOT NULL. Not the legacy table above, which the file_id rebuild
    recreates from the model and so relaxes sidecar_path along the way:
    that would pass with the sidecar_path rebuild never run.
    """
    path = tmp_path / "before-empty-points.db"
    conn = sqlite3.connect(path)
    conn.execute(LEGACY_REVERT_POINTS.replace("file_id INTEGER NOT NULL", "file_id INTEGER"))
    conn.execute("ALTER TABLE revert_points ADD COLUMN detached_at DATETIME")
    conn.execute(
        "INSERT INTO revert_points "
        "(file_id, sidecar_path, sidecar_size, manifest, original_path) "
        "VALUES (7, '/recycle/7_1.remuxarr_revert', 4096, '{\"version\": 2}', "
        "'/m/Show.mkv')"
    )
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    yield path, session_mod

    _restore_the_engine(session_mod)


def test_sidecar_path_becomes_nullable_and_the_points_stay(without_empty_points):
    path, session_mod = without_empty_points
    from app.database.models import RevertPoint

    assert _columns(path)["sidecar_path"]["notnull"] == 0
    with session_mod.SessionLocal() as db:
        point = db.query(RevertPoint).one()
        assert (point.file_id, point.sidecar_path, point.sidecar_size) == (
            7, "/recycle/7_1.remuxarr_revert", 4096)


def test_a_point_that_stores_no_tracks_can_be_recorded_after_migrating(without_empty_points):
    """The behaviour, not the PRAGMA: a point with no sidecar is written and
    read back."""
    path, session_mod = without_empty_points
    from app.database.models import RevertPoint

    with session_mod.SessionLocal() as db:
        db.add(RevertPoint(file_id=8, sidecar_path=None, manifest="{}",
                           original_path="/m/Other.mkv"))
        db.commit()
        assert db.query(RevertPoint).filter(RevertPoint.sidecar_path.is_(None)).count() == 1


def test_the_column_migration_stands_on_its_own(tmp_path, monkeypatch):
    """
    detached_at must be added by _migrate_schema, not merely as a
    side-effect of the file_id rebuild recreating the table from the
    model.

    The distinction is not academic. The rebuild is a one-off that exists
    only to carry already-deployed installs across the nullability change,
    and it is meant to be deleted once they have all started once. Delete
    it while the ADD COLUMN is only nominally there, and detached_at
    silently stops being migrated.

    So this fixture is a table that has ALREADY been made nullable but
    still lacks the column — the exact shape the world is in the day the
    rebuild is removed.
    """

    path = tmp_path / "half-migrated.db"
    conn = sqlite3.connect(path)
    conn.execute(LEGACY_REVERT_POINTS.replace("file_id INTEGER NOT NULL",
                                              "file_id INTEGER"))
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()
        assert "detached_at" in _columns(path)
    finally:
        _restore_the_engine(session_mod)


def test_the_added_column_gets_its_index_on_every_path(tmp_path, monkeypatch):
    """
    ALTER TABLE ADD COLUMN never brings an index with it.

    An install whose revert_points.file_id was ALREADY nullable skips the
    table rebuild and takes the ADD COLUMN path, so detached_at arrived
    without ix_revert_points_detached_at — and list_detached orders by
    that column. The rebuild path got the index for free, which is exactly
    why this was missed: the path that was tested was the path that
    worked.

    index_migrations exists for this and the new column was not added
    to it.
    """
    path = tmp_path / "half-migrated.db"
    conn = sqlite3.connect(path)
    conn.execute(LEGACY_REVERT_POINTS.replace("file_id INTEGER NOT NULL",
                                              "file_id INTEGER"))
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()

        conn = sqlite3.connect(path)
        try:
            indexes = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' "
                "AND tbl_name='revert_points'")}
        finally:
            conn.close()
    finally:
        _restore_the_engine(session_mod)

    assert "ix_revert_points_detached_at" in indexes, (
        "detached_at was added without its index; list_detached will "
        "table-scan"
    )


# ── One subtitle flag per track ──────────────────────────────────────────────

LEGACY_SUBTITLE_FLAGS = """
CREATE TABLE subtitle_language_flags (
    id INTEGER NOT NULL PRIMARY KEY,
    file_id INTEGER NOT NULL,
    stream_index INTEGER NOT NULL,
    detected_language VARCHAR,
    created_at DATETIME,
    UNIQUE (file_id),
    FOREIGN KEY(file_id) REFERENCES media_files (id) ON DELETE CASCADE
)
"""


@pytest.fixture
def legacy_flags(tmp_path, monkeypatch):
    """A database whose subtitle flags are still one-per-file."""
    path = tmp_path / "remuxarr.db"
    conn = sqlite3.connect(path)
    conn.execute(LEGACY_SUBTITLE_FLAGS)
    conn.execute(
        "INSERT INTO subtitle_language_flags "
        "(file_id, stream_index, detected_language) VALUES (7, 2, 'und')")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()
    yield path
    _restore_the_engine(session_mod)


def test_a_second_track_of_the_same_file_can_be_flagged(legacy_flags):
    """
    The constraint that made the bug structural. One row per file meant a
    file with three undefined subtitles could only ever offer one of them
    for review, while extraction wrote a separate .srt for each — so the
    other two kept "und" in their filenames with no way to correct them.
    """
    conn = sqlite3.connect(legacy_flags)
    try:
        conn.execute(
            "INSERT INTO subtitle_language_flags "
            "(file_id, stream_index, detected_language) VALUES (7, 3, 'und')")
        conn.commit()
        count = conn.execute(
            "SELECT COUNT(*) FROM subtitle_language_flags "
            "WHERE file_id = 7").fetchone()[0]
    finally:
        conn.close()

    assert count == 2


def test_the_same_track_still_cannot_be_flagged_twice(legacy_flags):
    """
    Relaxing the constraint is not removing it. Without uniqueness per
    (file, stream) every rescan would add another row for the same track.
    """
    conn = sqlite3.connect(legacy_flags)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO subtitle_language_flags "
                "(file_id, stream_index) VALUES (7, 2)")
    finally:
        conn.close()


def test_existing_flags_survive_the_rebuild(legacy_flags):
    """
    The table is recreated, not altered. Losing its rows would drop
    everything currently waiting in review.
    """
    conn = sqlite3.connect(legacy_flags)
    try:
        rows = list(conn.execute(
            "SELECT file_id, stream_index, detected_language "
            "FROM subtitle_language_flags"))
    finally:
        conn.close()

    assert rows == [(7, 2, "und")]


def test_the_rebuild_does_not_repeat_on_later_startups(legacy_flags,
                                                       monkeypatch, caplog):
    """
    Rebuilding a table means recreating and re-copying it. Done on every
    startup that is pure waste, and on a large review backlog it is waste
    that grows — and it is invisible, because the result is correct every
    time.
    """
    import logging

    session_mod = _point_the_engine_at(legacy_flags, monkeypatch)
    try:
        with caplog.at_level(logging.INFO):
            session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    assert not [r for r in caplog.records
                if "subtitle language flag" in r.getMessage()], (
        "the table was rebuilt again on a database that was already migrated"
    )


# ── One audio flag per track ─────────────────────────────────────────────────

LEGACY_AUDIO_FLAGS = [
    """
    CREATE TABLE audio_language_flags (
        id INTEGER NOT NULL PRIMARY KEY,
        file_id INTEGER NOT NULL,
        stream_index INTEGER NOT NULL,
        detected_language VARCHAR,
        created_at DATETIME,
        UNIQUE (file_id),
        FOREIGN KEY(file_id) REFERENCES media_files (id) ON DELETE CASCADE
    )
    """,
    # The indexes the old model created, which the rebuild has to clear out
    # of the way before recreating them under the same names.
    "CREATE INDEX ix_audio_language_flags_id ON audio_language_flags (id)",
    "CREATE INDEX ix_audio_language_flags_detected_language "
    "ON audio_language_flags (detected_language)",
]


@pytest.fixture
def legacy_audio_flags(tmp_path, monkeypatch):
    """A database whose audio flags are still one-per-file, with no origin."""
    path = tmp_path / "remuxarr.db"
    conn = sqlite3.connect(path)
    for statement in LEGACY_AUDIO_FLAGS:
        conn.execute(statement)
    conn.execute(
        "INSERT INTO audio_language_flags "
        "(file_id, stream_index, detected_language) VALUES (7, 2, 'dut')")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()
    yield path
    _restore_the_engine(session_mod)


def test_a_second_audio_track_of_the_same_file_can_be_flagged(legacy_audio_flags):
    """
    Replaces a test that pinned the opposite, on the grounds that only one
    representative audio track was ever flagged. A file with several
    undefined audio tracks, often in different languages, needs each one
    answered on its own.
    """
    conn = sqlite3.connect(legacy_audio_flags)
    try:
        conn.execute(
            "INSERT INTO audio_language_flags "
            "(file_id, stream_index, detected_language) VALUES (7, 3, 'und')")
        conn.commit()
        count = conn.execute(
            "SELECT COUNT(*) FROM audio_language_flags "
            "WHERE file_id = 7").fetchone()[0]
    finally:
        conn.close()

    assert count == 2


def test_the_same_audio_track_still_cannot_be_flagged_twice(legacy_audio_flags):
    """Without uniqueness per (file, stream) every rescan would add another row."""
    conn = sqlite3.connect(legacy_audio_flags)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO audio_language_flags "
                "(file_id, stream_index) VALUES (7, 2)")
    finally:
        conn.close()


def test_existing_audio_flags_survive_the_rebuild_as_mismatches(legacy_audio_flags):
    """
    Every row written before the origin column came from
    audio_language_mismatch — the threshold held files instead of flagging
    them — so "mismatch" is the true origin of all of them, and the one that
    keeps them under the switch they were confirmed through.
    """
    conn = sqlite3.connect(legacy_audio_flags)
    try:
        rows = list(conn.execute(
            "SELECT file_id, stream_index, detected_language, origin "
            "FROM audio_language_flags"))
    finally:
        conn.close()

    assert rows == [(7, 2, "dut", "mismatch")]


def test_the_audio_rebuild_does_not_repeat_on_later_startups(legacy_audio_flags,
                                                             monkeypatch, caplog):
    import logging

    session_mod = _point_the_engine_at(legacy_audio_flags, monkeypatch)
    try:
        with caplog.at_level(logging.INFO):
            session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    assert not [r for r in caplog.records
                if "audio language flag" in r.getMessage()], (
        "the table was rebuilt again on a database that was already migrated"
    )


# ── The general check ────────────────────────────────────────────────────────

# revert_points as every install has it before the content digest: written
# out from the model at e160d83, the commit before the column, for the same
# reason LEGACY_REVERT_POINTS is.
REVERT_POINTS_BEFORE_DIGEST = """
CREATE TABLE revert_points (
    id INTEGER NOT NULL,
    file_id INTEGER,
    detached_at DATETIME,
    sidecar_path VARCHAR,
    sidecar_size BIGINT,
    manifest TEXT NOT NULL,
    original_path VARCHAR NOT NULL,
    original_container VARCHAR,
    processed_size BIGINT,
    processed_mtime FLOAT,
    created_at DATETIME,
    PRIMARY KEY (id),
    FOREIGN KEY(file_id) REFERENCES media_files (id) ON DELETE SET NULL
)
"""


def test_the_digest_column_is_added_to_the_table_installs_have(tmp_path, monkeypatch):
    """
    processed_digest, which decides when only a file's date moved
    (revert_fingerprint), is added by _migrate_schema to the table as it
    is today, and the points already there keep everything else. No
    rebuild runs on this table, so nothing else would add the column.
    """
    path = tmp_path / "before-digest.db"
    conn = sqlite3.connect(path)
    conn.execute(REVERT_POINTS_BEFORE_DIGEST)
    conn.execute(
        "INSERT INTO revert_points (file_id, sidecar_path, manifest, original_path, "
        "processed_size, processed_mtime) VALUES (7, NULL, '{\"version\": 2}', "
        "'/m/Film.mkv', 4096, 1792540800.0)")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()
        assert "processed_digest" in _columns(path)
        conn = sqlite3.connect(path)
        try:
            row = conn.execute("SELECT file_id, processed_size, processed_mtime, "
                               "processed_digest FROM revert_points").fetchall()
        finally:
            conn.close()
        assert row == [(7, 4096, 1792540800.0, None)]
    finally:
        _restore_the_engine(session_mod)


def test_the_live_schema_matches_the_models(upgraded):
    """
    The test that generalises, and the one that would have caught the
    silent half.

    Every column of every model must exist on the migrated database AND
    agree on nullability. A per-column existence check finds a forgotten
    ADD COLUMN and sails straight past a constraint that can no longer be
    satisfied — which is exactly how file_id got through.

    If this fails after a model change, the fix is a migration, not a
    change here.
    """
    path, session_mod = upgraded
    from app.database.models import Base

    engine = dispose_after_test(create_engine(f"sqlite:///{path}"))
    inspector = inspect(engine)
    live_tables = set(inspector.get_table_names())

    problems = []
    for table in Base.metadata.tables.values():
        if table.name not in live_tables:
            problems.append(f"{table.name}: table missing entirely")
            continue

        live = {c["name"]: c for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name not in live:
                problems.append(f"{table.name}.{column.name}: missing — "
                                f"needs an ADD COLUMN migration")
                continue
            # Primary keys report nullable inconsistently across SQLite
            # versions and are never NULL either way.
            if column.primary_key:
                continue
            if bool(live[column.name]["nullable"]) != bool(column.nullable):
                problems.append(
                    f"{table.name}.{column.name}: nullable="
                    f"{live[column.name]['nullable']} on disk, "
                    f"{column.nullable} in the model — SQLite cannot ALTER "
                    f"this, it needs a table rebuild"
                )

    assert not problems, "migrated schema does not match the models:\n  " + \
                         "\n  ".join(problems)


def test_a_fresh_database_needs_no_migration(tmp_path, monkeypatch):
    """
    The rebuild must be a no-op when create_all already produced the right
    shape, or it runs on every startup and rewrites the table each time.
    """

    path = tmp_path / "fresh.db"
    session_mod = _point_the_engine_at(path, monkeypatch)

    try:
        session_mod.init_db()
        before = _columns(path)
        session_mod.init_db()   # second startup

        assert _columns(path) == before
        assert before["file_id"]["notnull"] == 0
    finally:
        _restore_the_engine(session_mod)


# ── media_files.font_attachments ─────────────────────────────────────────────

@pytest.fixture
def uncounted(tmp_path, monkeypatch):
    """
    A database whose media_files predates font_attachments, holding one file.

    Built from the model with the one column dropped, rather than written
    out like LEGACY_REVERT_POINTS: the deployed shape is exactly that, and
    two dozen columns typed by hand would drift from it. The live-schema
    test above covers everything else about the table.
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.tables["media_files"].create(engine)
    engine.dispose()

    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE media_files DROP COLUMN font_attachments")
    conn.execute(
        "INSERT INTO media_files (path, filename, directory, size, mtime, status) "
        "VALUES ('/m/Show.mkv', 'Show.mkv', '/m', 1, 1.0, 'processed')"
    )
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    yield path

    _restore_the_engine(session_mod)


def test_existing_files_come_out_uncounted_not_font_free(uncounted):
    """
    Null is what tells the worker a file's fonts were never counted, so it
    counts them at pickup. A migration that filled in 0 would record every
    file already in the library as probed and font-free, and the worker
    would never look — the font gate would stay blind to exactly the files
    that were there before it could see.
    """
    conn = sqlite3.connect(uncounted)
    try:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(media_files)")}
        value = conn.execute(
            "SELECT font_attachments FROM media_files WHERE path = '/m/Show.mkv'"
        ).fetchone()
    finally:
        conn.close()

    assert "font_attachments" in columns
    assert value == (None,)


# ── media_files.reevaluate_after_job ─────────────────────────────────────────

def test_existing_files_gain_the_reevaluate_mark_unset(tmp_path, monkeypatch):
    """
    The live-schema test above cannot see a column missing from media_files:
    its database starts without the table, so create_all makes it whole. A
    file on an install from before the mark must gain it, unset, or every
    scan and every finished job fails reading it.
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.tables["media_files"].create(engine)
    engine.dispose()

    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE media_files DROP COLUMN reevaluate_after_job")
    conn.execute(
        "INSERT INTO media_files (path, filename, directory, size, mtime, status) "
        "VALUES ('/m/Show.mkv', 'Show.mkv', '/m', 1, 1.0, 'processed')"
    )
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    conn = sqlite3.connect(path)
    try:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(media_files)")}
        value = conn.execute(
            "SELECT reevaluate_after_job FROM media_files WHERE path = '/m/Show.mkv'"
        ).fetchone()
    finally:
        conn.close()

    assert "reevaluate_after_job" in columns
    assert not value[0], "a file nobody answered anything for is marked"


# ── plex_analyze_backlog.expected_audio_languages ────────────────────────────

def test_backlog_entries_gain_the_audio_language_list_empty(tmp_path, monkeypatch):
    """
    The live-schema test creates plex_analyze_backlog whole, so it cannot see
    this column missing. An entry from before it must gain it empty, which
    the drain reads as "no check": an Analyze, as the old single language
    check passed too easily to trust.
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.tables["media_files"].create(engine)
    Base.metadata.tables["plex_analyze_backlog"].create(engine)
    engine.dispose()

    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE plex_analyze_backlog DROP COLUMN expected_audio_languages")
    conn.execute("INSERT INTO plex_analyze_backlog (file_id, expected_language) VALUES (1, 'eng')")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT expected_language, expected_audio_languages FROM plex_analyze_backlog"
        ).fetchone()
    finally:
        conn.close()
    assert row == ("eng", None)


# ── A backup imported before the restart ─────────────────────────────────────

def test_an_imported_backup_is_put_in_place_before_it_is_migrated(tmp_path, monkeypatch):
    """
    The import stages the backup and the next start puts it in place
    (session.apply_pending_import). It has to come first in init_db: a backup
    from an older version is then brought up to date like any other database,
    where swapped in after the migrations it would start without the tables
    and columns the code expects.
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE marker (name TEXT)")
    conn.execute("INSERT INTO marker VALUES ('in use')")
    conn.commit()
    conn.close()
    conn = sqlite3.connect(str(path) + ".pending-import")
    conn.execute("CREATE TABLE marker (name TEXT)")
    conn.execute("INSERT INTO marker VALUES ('imported')")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    conn = sqlite3.connect(path)
    try:
        marker = conn.execute("SELECT name FROM marker").fetchone()
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()
    assert marker == ("imported",)
    assert set(Base.metadata.tables) <= tables, "the imported database was not migrated"


# ── Subtitle-encoding reviews written unlabelled ─────────────────────────────

_OLD_REVIEWS = {
    # name: (status, review_reason, flagged codecs or None)
    "encoding":      ("manual_review", None, ["subrip"]),
    "image":         ("manual_review", None, ["hdmv_pgs_subtitle"]),
    "mixed":         ("manual_review", None, ["subrip", "dvd_subtitle"]),
    "threshold":     ("manual_review", None, None),
    "font":          ("manual_review", "font_attachments", ["ass"]),
    "not_in_review": ("pending",       None, ["subrip"]),
}


@pytest.fixture
def old_reviews(tmp_path, monkeypatch):
    """
    One row of every kind an existing install can hold, then a real startup.
    Returns each row's review_reason afterwards, by name.
    """
    from sqlalchemy.orm import Session

    from app.database.models import Base, MediaFile, QueueItem

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    ids = {}
    with Session(engine) as db:
        media = MediaFile(path="/m/Movie.mkv", filename="Movie.mkv",
                          directory="/m", size=1, mtime=1.0)
        db.add(media)
        db.flush()
        for name, (status, reason, codecs) in _OLD_REVIEWS.items():
            item = QueueItem(
                file_id=media.id, status=status, review_reason=reason,
                review_subtitles=(
                    json.dumps([{"stream_index": 2 + n, "codec": c}
                                for n, c in enumerate(codecs)])
                    if codecs is not None else None
                ),
            )
            db.add(item)
            db.flush()
            ids[item.id] = name
        db.commit()
    engine.dispose()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    conn = sqlite3.connect(path)
    try:
        labels = {ids[i]: r for i, r in
                  conn.execute("SELECT id, review_reason FROM queue_items")}
    finally:
        conn.close()

    yield labels

    _restore_the_engine(session_mod)


def test_an_unlabelled_encoding_review_is_labelled_and_nothing_else_is(old_reviews):
    """
    Closes: the relabel never running, and it labelling image reviews.

    The worker wrote these unlabelled, which the image resolver reads as
    its own, so resolving subtitle items in bulk re-queued each one's
    failing extraction. They are told apart by what they flag: an image
    review flags only image-based codecs, an encoding review only text
    codecs. A row flagging any image codec is an image review, and a row
    flagging nothing is the undefined-audio threshold.
    """
    assert old_reviews["encoding"] == "subtitle_encoding"
    assert old_reviews["image"] is None
    assert old_reviews["mixed"] is None
    assert old_reviews["threshold"] is None
    assert old_reviews["font"] == "font_attachments"


def test_the_relabel_leaves_rows_that_are_no_longer_in_review(old_reviews):
    """
    Closes: the relabel reaching past the review tab.

    A pending row can still carry the review_subtitles of a review it has
    left. It is not in any bulk resolver's scope, so there is nothing to
    protect it from, and a label on it would say something untrue.
    """
    assert old_reviews["not_in_review"] is None


# ── Per-track reasons on reviews written before them ─────────────────────────

_UNREASONED_REVIEWS = {
    # name: (status, review_reason, flagged codecs)
    "image":           ("manual_review", "image_subtitles",   ["hdmv_pgs_subtitle"]),
    "font":            ("manual_review", "font_attachments",  ["ass"]),
    "encoding":        ("manual_review", "subtitle_encoding", ["subrip"]),
    "unlabelled":      ("manual_review", None,                ["dvd_subtitle"]),
    "unlabelled_text": ("manual_review", None,                ["subrip"]),
    "mixed":           ("manual_review", None,                ["subrip", "dvd_subtitle"]),
    "not_in_review":   ("pending",       "image_subtitles",   ["hdmv_pgs_subtitle"]),
}


@pytest.fixture
def unreasoned(tmp_path, monkeypatch):
    """
    Reviews written before flagged tracks carried a reason, then a real
    startup. Returns each row's per-track reasons afterwards, by name.
    """
    from sqlalchemy.orm import Session

    from app.database.models import Base, MediaFile, QueueItem

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    ids = {}
    with Session(engine) as db:
        media = MediaFile(path="/m/Show.mkv", filename="Show.mkv",
                          directory="/m", size=1, mtime=1.0)
        db.add(media)
        db.flush()
        for name, (status, reason, codecs) in _UNREASONED_REVIEWS.items():
            item = QueueItem(
                file_id=media.id, status=status, review_reason=reason,
                review_subtitles=json.dumps(
                    [{"stream_index": 2 + n, "codec": c}
                     for n, c in enumerate(codecs)]
                ),
            )
            db.add(item)
            db.flush()
            ids[item.id] = name
        db.commit()
    engine.dispose()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    conn = sqlite3.connect(path)
    try:
        reasons = {
            ids[i]: [entry.get("reason") for entry in json.loads(flagged)]
            for i, flagged in conn.execute(
                "SELECT id, review_subtitles FROM queue_items")
        }
    finally:
        conn.close()

    yield reasons

    _restore_the_engine(session_mod)


def test_each_track_takes_the_reason_its_review_was_raised_for(unreasoned):
    """
    Closes: the labels never running, and a font or null-reason review
    mislabelled.

    Before one review could hold both subtitle gates' tracks, every review
    had one cause, so the item's reason is each track's. A null reason with
    a bitmap track is an image review — QueueItem.review_reason lists where
    those rows come from.
    """
    assert unreasoned["image"] == ["image"]
    assert unreasoned["font"] == ["styled"]
    assert unreasoned["encoding"] == ["encoding"]
    assert unreasoned["unlabelled"] == ["image"]


def test_an_unlabelled_encoding_review_is_named_before_its_tracks(unreasoned):
    """
    Closes: the labels running before the encoding relabel.

    A null reason on a text track is an encoding review, but only the
    encoding relabel says so. Labelling first reads the null as an image
    review, finds no bitmap to label, and the track stays unlabelled.
    """
    assert unreasoned["unlabelled_text"] == ["encoding"]


def test_a_track_its_review_could_not_have_flagged_is_left_unlabelled(unreasoned):
    """
    Closes: a track labelled whatever its codec.

    The image gate never flags a text track, so a null-reason review holding
    one alongside a bitmap is not something the labels can explain. Calling
    the subrip track an image would claim a text track has no text to
    extract.
    """
    assert unreasoned["mixed"] == [None, "image"]


def test_the_labels_leave_rows_that_are_no_longer_in_review(unreasoned):
    """
    Closes: the labels reaching past the review tab, the same boundary the
    encoding relabel keeps.
    """
    assert unreasoned["not_in_review"] == [None]


# ── Files the undefined-audio threshold was holding ──────────────────────────

@pytest.fixture
def held_files(tmp_path, monkeypatch):
    """
    A threshold hold and a subtitle review, then a real startup. Returns each
    file's scan stamp afterwards, by name.
    """
    from sqlalchemy.orm import Session

    from app.database.models import Base, MediaFile, QueueItem

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for name, flagged in (("threshold", None),
                              ("subtitles", '[{"stream_index": 2}]')):
            media = MediaFile(path=f"/m/{name}.mkv", filename=f"{name}.mkv",
                              directory="/m", size=1234, mtime=99.0)
            db.add(media)
            db.flush()
            db.add(QueueItem(file_id=media.id, status="manual_review",
                             review_subtitles=flagged))
        db.commit()
    engine.dispose()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    conn = sqlite3.connect(path)
    try:
        stamps = {
            filename.removesuffix(".mkv"): (size, mtime)
            for filename, size, mtime in conn.execute(
                "SELECT filename, size, mtime FROM media_files")
        }
    finally:
        conn.close()

    yield stamps, path, session_mod

    _restore_the_engine(session_mod)


def test_a_file_held_by_the_threshold_is_stamped_for_a_rescan(held_files):
    """
    Closes: the release never running.

    The threshold no longer holds files, but the ones it held sit in review
    until something re-decides them, and a scan skips them while their size
    and mtime match. Clearing the stamp is what brings them back — and with
    them, their undefined tracks, in Audio Language Review.
    """
    stamps, _, _ = held_files

    assert stamps["threshold"] == (-1, -1.0)


def test_a_subtitle_review_is_left_where_it_is(held_files):
    """
    Closes: the release reaching past the threshold's own holds.

    A subtitle review still holds its file on purpose and has its own way
    out. Stamping it would re-probe every waiting review on the next scan.
    Its flagged tracks are what tell the two apart, the same test Approve
    relies on.
    """
    stamps, _, _ = held_files

    assert stamps["subtitles"] == (1234, 99.0)


def test_a_file_already_stamped_is_not_stamped_again(held_files, monkeypatch, caplog):
    """
    Closes: the release rewriting rows on every startup.

    The hold stays until a scan runs, so this runs again on the next start
    and every start after. Writing and logging each time would report work
    that had already been done, on a line a user reads as something new.
    """
    import logging

    _, path, _ = held_files
    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        with caplog.at_level(logging.INFO):
            session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    assert not [r for r in caplog.records
                if "undefined-audio threshold" in r.getMessage()]


# ── Answers re-keyed from stream numbers to descriptors ──────────────────────

@pytest.fixture
def indexed_answers(tmp_path, monkeypatch):
    """
    A file whose stored answers are still keyed by stream_index, then a real
    startup. Returns the answers afterwards, by column.
    """
    from sqlalchemy.orm import Session

    from app.database.models import Base, MediaFile, Track

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        media = MediaFile(path="/m/Show.mkv", filename="Show.mkv",
                          directory="/m", size=1, mtime=1.0,
                          subtitle_overrides=json.dumps({"2": "keep", "9": "remove"}),
                          audio_language_overrides=json.dumps({"1": "eng"}))
        db.add(media)
        db.flush()
        db.add(Track(file_id=media.id, stream_index=1, track_type="audio",
                     codec="aac", language="und"))
        db.add(Track(file_id=media.id, stream_index=2, track_type="subtitle",
                     codec="ass", language="eng", title="Signs"))
        db.commit()
    engine.dispose()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT subtitle_overrides, audio_language_overrides "
            "FROM media_files").fetchone()
    finally:
        conn.close()

    yield {"subtitle_overrides": json.loads(row[0]),
           "audio_language_overrides": json.loads(row[1])}, path, session_mod

    _restore_the_engine(session_mod)


def test_stored_answers_are_re_keyed_by_descriptor(indexed_answers):
    """
    Closes: the re-keying never running.

    Left as stream numbers, every answer a user has given is read against
    keys nothing matches, so each one is dropped and every file comes back
    to review asking what it already asked.
    """
    from app.core.scanner import descriptors_by_stream

    answers, _, _ = indexed_answers
    keys = descriptors_by_stream([
        {"stream_index": 1, "track_type": "audio", "codec": "aac"},
        {"stream_index": 2, "track_type": "subtitle", "codec": "ass",
         "title": "Signs"},
    ])

    assert answers["subtitle_overrides"] == {keys[2]: "keep"}
    assert answers["audio_language_overrides"] == {keys[1]: "eng"}


def test_an_answer_whose_stream_has_no_track_is_dropped(indexed_answers):
    """
    Closes: keeping answers that could not be matched.

    Stream 9 is not a track of this file, so nothing can be said about what
    that answer was for. Kept under its old key it would sit there forever,
    matching nothing; kept under some other track's key it would answer a
    question nobody asked.
    """
    answers, _, _ = indexed_answers

    assert len(answers["subtitle_overrides"]) == 1


def test_the_re_keying_does_not_repeat_on_later_startups(indexed_answers,
                                                         monkeypatch, caplog):
    """
    Closes: writing and logging on every startup.

    Descriptor keys are not stream numbers, so a second pass finds nothing
    to convert. Reporting work that was not done is a line a user reads as
    something new happening to their library.
    """
    import logging

    _, path, _ = indexed_answers
    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        with caplog.at_level(logging.INFO):
            session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    assert not [r for r in caplog.records
                if "track answer" in r.getMessage()]


# ── original_language ────────────────────────────────────────────────────────

@pytest.fixture
def untold(tmp_path, monkeypatch):
    """
    media_files and webhook_intake as they were before original_language,
    one row in each, built from the models with the column dropped as
    uncounted does above.
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    for table in ("media_files", "webhook_intake"):
        Base.metadata.tables[table].create(engine)
    engine.dispose()

    conn = sqlite3.connect(path)
    for table in ("media_files", "webhook_intake"):
        conn.execute(f"ALTER TABLE {table} DROP COLUMN original_language")
    conn.execute(
        "INSERT INTO media_files (path, filename, directory, size, mtime, status) "
        "VALUES ('/m/Show.mkv', 'Show.mkv', '/m', 1, 1.0, 'processed')"
    )
    conn.execute("INSERT INTO webhook_intake (path, sonarr_series_id) VALUES ('/m/Show.mkv', 7)")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    yield path

    _restore_the_engine(session_mod)


def test_both_tables_gain_original_language_and_their_rows_know_none(untold):
    """
    Null is "not told", which is the truth about every file and pending
    import already there. A webhook or a re-check fills it in; until then
    the setting that reads it treats the file as it always did.
    """
    conn = sqlite3.connect(untold)
    try:
        values = {table: conn.execute(f"SELECT original_language FROM {table}").fetchall()
                  for table in ("media_files", "webhook_intake")}
    finally:
        conn.close()

    assert values == {"media_files": [(None,)], "webhook_intake": [(None,)]}


# Verified by mutation, 2 applied 2 killed, both surviving the full
# 2203-test suite first. Each upgrade step pointed at another column name:
# webhook_intake's fails the assertion above; media_files' fails start-up
# itself, as a later step of init_db reads the column and finds it missing,
# so an existing install would not have started.


# ── ac3_forge_jobs.ac3_marked ────────────────────────────────────────────────

@pytest.fixture
def unmarked(tmp_path, monkeypatch):
    """
    ac3_forge_jobs as it was before ac3_marked, with one finished add, built
    from the models with the column dropped as untold does above.
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    for table in ("media_files", "ac3_forge_jobs"):
        Base.metadata.tables[table].create(engine)
    engine.dispose()

    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE ac3_forge_jobs DROP COLUMN ac3_marked")
    conn.execute(
        "INSERT INTO media_files (id, path, filename, directory, size, mtime, status) "
        "VALUES (1, '/m/Show.mkv', 'Show.mkv', '/m', 1, 1.0, 'processed')"
    )
    conn.execute("INSERT INTO ac3_forge_jobs (file_id, status, is_undo) VALUES (1, 'success', 0)")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    session_mod.init_db()

    yield path

    _restore_the_engine(session_mod)


def test_existing_forge_jobs_gain_ac3_marked_unset(unmarked):
    """
    Every add already there ran before the marker existed, so its AC3
    carries none, and its undo must keep the last-track rule. Marked, it
    would find no marker and take the AC3 for already removed.
    """
    conn = sqlite3.connect(unmarked)
    try:
        values = conn.execute("SELECT ac3_marked FROM ac3_forge_jobs").fetchall()
    finally:
        conn.close()

    assert values == [(0,)]


# Verified by mutation, 1 applied 1 killed, surviving the full 2250-test suite
# first: the ADD COLUMN removed. Nothing else in the suite noticed it.


# ── Retired settings ─────────────────────────────────────────────────────────

def test_a_retired_settings_stored_value_is_removed_at_startup(tmp_path, monkeypatch):
    """
    keep_undefined_subtitles went when untagged subtitles came to be kept
    in every mode, the two Apply To settings when Always Fix came to tag
    only a file's one untagged track, and und_audio_threshold when Fix and
    Ask came to send several untagged tracks to review themselves. Their
    rows stayed with nothing reading them, and an export carries every
    stored row on into the next backup. Any other setting is left as it was.
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    conn = sqlite3.connect(path)
    for key in ("keep_undefined_subtitles", "undefined_language_mode",
                "undefined_language_mode_audio", "und_audio_threshold"):
        conn.execute("INSERT INTO app_settings (key, value) VALUES (?, '\"x\"')", (key,))
    conn.execute("INSERT INTO app_settings (key, value) VALUES ('keep_forced_subtitles', 'false')")
    conn.commit()
    conn.close()

    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)

    conn = sqlite3.connect(path)
    try:
        rows = dict(conn.execute(
            "SELECT key, value FROM app_settings WHERE key IN "
            "('keep_undefined_subtitles', 'undefined_language_mode', "
            "'undefined_language_mode_audio', 'und_audio_threshold', "
            "'keep_forced_subtitles')").fetchall())
    finally:
        conn.close()
    assert rows == {"keep_forced_subtitles": "false"}


# Verified by mutation, 2 applied 2 killed, each surviving the full suite
# first: the deletion not called at startup, and the two Apply To keys left
# out of RETIRED_SETTINGS. und_audio_threshold left out of it was a third,
# killed here too; see the section below for the suite it survived.


# ── The undefined-audio origin and confirmation ──────────────────────────────
#
# The Undefined Audio Track Threshold went, and with it the origin "threshold"
# on its flags. Every flag on an untagged audio track is "undefined" now,
# answered on und_audio_threshold_acknowledged. Two startup steps bring an
# existing install across: the old rows are renamed, and a Confirm correct
# Always Ask's untagged-track flags recorded on audio_language_ignored is
# copied to the new switch, once.
#
# Verified by mutation, 7 applied 7 killed, each surviving the 2268-test
# suite of the time first:
#
#   • the rename never run                → the origin test
#   • the rename leaving "threshold" rows → the origin test
#   • the copy never run                  → the carried-once test
#   • the copy run after the row is
#     deleted, so never                   → the carried-once test
#   • the copy run on every start         → the carried-once test
#   • the copy reaching files with no
#     untagged audio                      → the carried-once test
#   • und_audio_threshold left out of
#     RETIRED_SETTINGS                    → the retired-settings test above,
#                                           and the carried-once test
#
# The rename taking tagged mismatch flags too was already killed, by
# test_existing_audio_flags_survive_the_rebuild_as_mismatches, and is not
# claimed here.

def _undefined_audio_db(tmp_path, *, threshold_row=True):
    """
    A database as an install left it before the threshold went: three
    files, each with an audio track, and flags of both old origins.

      1  untagged track, Confirm correct on the mismatch switch
      2  English track, Confirm correct on the mismatch switch
      3  untagged track, never confirmed
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    conn = sqlite3.connect(path)
    for file_id, language, ignored in ((1, "und", 1), (2, "eng", 1), (3, "und", 0)):
        conn.execute(
            "INSERT INTO media_files (id, path, filename, directory, size, mtime, "
            "status, audio_language_ignored, und_audio_threshold_acknowledged) "
            "VALUES (?, ?, 'F.mkv', '/m', 1, 1.0, 'processed', ?, 0)",
            (file_id, f"/m/{file_id}/F.mkv", ignored))
        conn.execute(
            "INSERT INTO tracks (file_id, stream_index, track_type, language) "
            "VALUES (?, 1, 'audio', ?)", (file_id, language))
    conn.executemany(
        "INSERT INTO audio_language_flags (file_id, stream_index, detected_language, origin) "
        "VALUES (3, ?, ?, ?)",
        [(1, "und", "threshold"), (2, "und", "mismatch"), (3, "dut", "mismatch")])
    if threshold_row:
        conn.execute("INSERT INTO app_settings (key, value) VALUES ('und_audio_threshold', '2')")
    conn.commit()
    conn.close()
    return path


def _start(path, monkeypatch):
    session_mod = _point_the_engine_at(path, monkeypatch)
    try:
        session_mod.init_db()
    finally:
        _restore_the_engine(session_mod)


def _query(path, sql, *args):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _acknowledged(path):
    return dict(_query(path, "SELECT id, und_audio_threshold_acknowledged FROM media_files"))


def test_untagged_track_flags_get_the_undefined_origin(tmp_path, monkeypatch):
    """
    The origin decides which switch Confirm correct writes. A "threshold"
    row would raise when answered (no switch is paired with it any more),
    and an untagged-track "mismatch" row would be answered on the
    language-mismatch switch. A mismatch on a tagged track is a mismatch
    still, and keeps its origin.
    """
    path = _undefined_audio_db(tmp_path)

    _start(path, monkeypatch)

    assert _query(path, "SELECT stream_index, origin FROM audio_language_flags "
                        "ORDER BY stream_index") == [
        (1, "undefined"), (2, "undefined"), (3, "mismatch")]


def test_an_old_confirm_correct_is_carried_to_the_untagged_audio_once(tmp_path, monkeypatch):
    """
    File 1's untagged track was confirmed under Always Ask, on the mismatch
    switch, and is not asked about again: its answer is copied across. File
    2 has no untagged audio, so its answer was about a language and stays
    where it is; file 3 was never confirmed.

    Once, because the step runs only while the threshold's row is stored,
    and that row is deleted on the same start. A second start after Clear
    acknowledged must leave the cleared file cleared, or Clear would undo
    itself at the next restart.
    """
    path = _undefined_audio_db(tmp_path)

    _start(path, monkeypatch)

    assert _acknowledged(path) == {1: 1, 2: 0, 3: 0}
    assert _query(path, "SELECT key FROM app_settings WHERE key = 'und_audio_threshold'") == []

    conn = sqlite3.connect(path)
    conn.execute("UPDATE media_files SET und_audio_threshold_acknowledged = 0 WHERE id = 1")
    conn.commit()
    conn.close()

    _start(path, monkeypatch)

    assert _acknowledged(path) == {1: 0, 2: 0, 3: 0}


def test_a_database_without_the_threshold_copies_nothing(tmp_path, monkeypatch):
    """
    An install that never had the setting, or has been through the step
    already, has no row, and the step does nothing.
    """
    path = _undefined_audio_db(tmp_path, threshold_row=False)

    _start(path, monkeypatch)

    assert _acknowledged(path) == {1: 0, 2: 0, 3: 0}


# ── The swap record ──────────────────────────────────────────────────────────
#
# Verified by mutation: the column's ADD COLUMN left out survived the whole
# 2322-test suite, the general check above included, whose database holds
# only the legacy revert_points table and so gets every other table, with
# today's columns, from create_all. Killed by the test below.

def test_queue_items_gain_the_swap_record(tmp_path, monkeypatch):
    """
    A database from before the swap record: the queue_items table without
    the column, and a job in it. Recovery reads the column at every start,
    so without the upgrade step the first start after updating failed.
    """
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE queue_items DROP COLUMN swap_record")
    conn.execute("INSERT INTO media_files (id, path, filename, directory, size, mtime, status) "
                 "VALUES (1, '/m/F.mkv', 'F.mkv', '/m', 1, 1.0, 'queued')")
    conn.execute("INSERT INTO queue_items (file_id, status) VALUES (1, 'pending')")
    conn.commit()
    conn.close()

    _start(path, monkeypatch)

    columns = [row[1] for row in _query(path, "PRAGMA table_info(queue_items)")]
    assert "swap_record" in columns
    assert _query(path, "SELECT status, swap_record FROM queue_items") == [("pending", None)]


# ── Jobs held for their hard links ───────────────────────────────────────────

def test_queue_items_gain_the_held_mark_unset(tmp_path, monkeypatch):
    """A job waiting when the app is updated goes on waiting its turn. The
    worker's claim reads the column, so without the step nothing would run.
    Recorded in test_hard_linked_files.py."""
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE queue_items DROP COLUMN held_for_links")
    conn.execute("INSERT INTO media_files (id, path, filename, directory, size, mtime, status) "
                 "VALUES (1, '/m/F.mkv', 'F.mkv', '/m', 1, 1.0, 'queued')")
    conn.execute("INSERT INTO queue_items (file_id, status) VALUES (1, 'pending')")
    conn.commit()
    conn.close()

    _start(path, monkeypatch)

    assert _query(path, "SELECT status, held_for_links FROM queue_items") == [("pending", 0)]


# ── The setting profile a plan was made with ─────────────────────────────────

def test_queue_items_gain_the_profile_name_empty(tmp_path, monkeypatch):
    """A plan from before the update was made without profiles, so its entry says
    nothing of them, and not that it went by the main settings. Recorded in
    test_setting_profiles.py."""
    from app.database.models import Base

    path = tmp_path / "remuxarr.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE queue_items DROP COLUMN profile_name")
    conn.execute("INSERT INTO media_files (id, path, filename, directory, size, mtime, status) "
                 "VALUES (1, '/m/F.mkv', 'F.mkv', '/m', 1, 1.0, 'queued')")
    conn.execute("INSERT INTO queue_items (file_id, status) VALUES (1, 'pending')")
    conn.commit()
    conn.close()

    _start(path, monkeypatch)

    assert _query(path, "SELECT status, profile_name FROM queue_items") == [("pending", None)]
