"""
Matroska jobs that go through mkvmerge (ffmpeg.plan_mkvmerge, _run_mkvmerge,
_combined_through_mkvmerge), run for real.

A job keeping a file Matroska goes to mkvmerge only when its output would
hold something FFmpeg drops, and only when nothing measured to change under
mkvmerge can reach it (app/core/mkvtoolnix.py says what, and tests it). Here
the whole path runs: the right tool for each file, what comes out, the date
put back as stored, the subtitles of a job that extracts them written by one
FFmpeg pass beside mkvmerge's file, and every way back to FFmpeg: mkvmerge
exiting with a warning (a Latin-1 subtitle, whose bytes it would replace),
a check after the mux failing, packets missing, mkvmerge not starting. A
refusal by the job's own checks is not retried.

Every file here is built with FFmpeg and MKVToolNix; the tests skip without
them. CI installs both, the releases the image ships.

Verified by mutation, 20 applied, 18 killed, 2 retired. Run first against
the suite as it stood before this file, two (the job never planning
mkvmerge, and a refusal by the job's checks retried) survived all 3063
tests: no earlier fixture can reach this path, as FFmpeg writes none of
what mkvmerge is used for. Killed now, each by the test for its behaviour:

  • execute_ffmpeg or execute_ffmpeg_combined never asking for mkvmerge
  • a job converting to MP4 sent to mkvmerge
  • the blockers ignored
  • the date not put back
  • each part of the check after the mux removed: languages, flags, the
    date, regions, track order (one mutant each)
  • exit 1 ending the job instead of going back to FFmpeg
  • a failed check ending the job instead
  • a refusal by the job's own checks retried through FFmpeg
  • an mkvmerge that cannot start ending the job
  • the subtitle pass's temps left behind when it fails
  • mkvmerge's progress lines not read
  • the second run's progress not starting where the first ended
  • the job left out of the line that logs a failed subtitle pass (added
    later, and surviving the suite of its own day first)

Retired: removing the temps after mkvmerge's attempt failed or was thrown
away in an extracting job changed nothing, as the runner removes every
output it was handed; the two calls were deleted.

What mkvmerge leaves out without a word (_packets_missing) came later, with 15
of its own, 15 killed. The eight files with an old test that reaches it,
recorded over one run of the whole suite, were run on each mutant first. Two
were killed there already and are not claimed here: the output counted after
mkvpropedit had it, by test_matroska_put_back.py, and the job failing instead
of going to FFmpeg, by the test here of a failed check. The other 13 survived:
what mkvmerge wrote not counted; a source believed whatever its own count says;
only the first track's own count looked at, or only the first track compared
with what FFmpeg reads; a source that could not be counted passing; one with a
count of its own read all the same; the count without its time limit, or going
on by itself once cut off; each of the three replies that are no count stopping
the job (out of time, no JSON, no tracks); a count with a language after its
name not found; and one that is no number read as one.

That compared the two numbers for a difference, and took ffprobe's for what
FFmpeg reads. A damaged film mkvmerge read more of went to FFmpeg, which left 60
frames out of a ten-minute episode; PCM and an empty track, which it counts
another way, went there for nothing; and a block near the end that neither could
read passed, as both stop there. read_tracks, a loss only where there is less, and PCM by its
bytes came of that, with 17 more, 17 killed. The eleven files with an old test
that reaches them were run on each first, and seven were killed there. The other
ten survived: any difference a loss; PCM compared by its packets, or not at all;
an output without counts stopping the job; FFmpeg's exit code ignored; bytes read
from the tag that counts packets; no time limit in the read itself; every track
read, and not only the kept; the packets keeping their times; and the revert
point's line in the log saying that nothing was replaced.

Rejected: comparing the bytes of every track. mkvmerge wrote about 2,400 more of
HEVC than FFmpeg reads, and 1,440 fewer of one H.264, with nothing lost.

The subtitles written beside mkvmerge's file came too early by where the film
starts, until their pass took nothing off (ffmpeg.KEEP_START). 3 applied, 3
killed. The option left out or turned off survived the 4832 tests of the suite
as it stood, and is killed by the film that starts at 3 s and by one of
test_matroska_stored_as_avi.py's. Put after the file it is an error, which three
tests here caught already.
"""
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys

import pytest

from app.config import settings as app_settings
from app.core import ffmpeg as ff
from app.core import mkvtoolnix as mkv
from app.core.decision import Action, ProcessingDecision
from app.core.subprocess_runner import count_packets, read_tracks
from tests import test_unreadable_source as _unreadable

# A read of a film that fails half way, for FFmpeg alone. Bound by assignment:
# pyflakes reads an imported fixture as unused.
reads = _unreadable.reads

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")
         and shutil.which("mkvmerge") and shutil.which("mkvextract")
         and shutil.which("mkvpropedit")),
    reason="needs FFmpeg and MKVToolNix")

CHAPTERS = """<?xml version="1.0"?>
<Chapters>
 <EditionEntry><EditionFlagDefault>1</EditionFlagDefault>
  <ChapterAtom><ChapterUID>1</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Part one</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay>
   <ChapterDisplay><ChapterString>Partie un</ChapterString><ChapLanguageIETF>fr</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
 <EditionEntry>
  <ChapterAtom><ChapterUID>2</ChapterUID><ChapterTimeStart>00:00:00.000</ChapterTimeStart>
   <ChapterDisplay><ChapterString>Cut</ChapterString><ChapLanguageIETF>en</ChapLanguageIETF></ChapterDisplay></ChapterAtom>
 </EditionEntry>
</Chapters>
"""

# Track layout of every source here: the job drops the German audio (2).
TRACKS = [{"stream_index": 0, "track_type": "video"}, {"stream_index": 1, "track_type": "audio"},
          {"stream_index": 2, "track_type": "audio"}, {"stream_index": 3, "track_type": "subtitle"},
          {"stream_index": 4, "track_type": "subtitle"}, {"stream_index": 5, "track_type": "subtitle"}]


def _run(*cmd):
    subprocess.run([str(c) for c in cmd], check=True, capture_output=True)


def _streams(tmp_path, latin1=False, english="eng", without=None):
    """FFmpeg-made video, two audio tracks and three subtitles: es-419,
    es-ES and English (Latin-1 bytes when asked, and tagged `english`,
    which FFmpeg writes as given). without="v" or "a" leaves the sixth packet
    of the video, or of the first audio track, out."""
    base = tmp_path / "base.mkv"
    subs = []
    for name, text in (("419", "Hola"), ("ES", "Vale"), ("en", "Caf\xe9" if latin1 else "Cafe")):
        path = tmp_path / f"{name}.srt"
        path.write_bytes(f"1\n00:00:00,500 --> 00:00:01,500\n{text}\n\n".encode("latin-1"))
        subs.append(path)
    _run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=160x90:r=24",
         "-f", "lavfi", "-i", "sine=f=440:d=2", "-f", "lavfi", "-i", "sine=f=550:d=2",
         *sum((["-i", s] for s in subs), []),
         "-map", "0", "-map", "1", "-map", "2", "-map", "3", "-map", "4", "-map", "5",
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-c:s", "copy",
         "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=ger",
         "-metadata:s:s:0", "language=spa", "-metadata:s:s:1", "language=spa",
         "-metadata:s:s:2", f"language={english}",
         "-metadata", "creation_time=2026-01-02T03:04:05.250000Z", base)
    if without:
        whole = base.rename(tmp_path / "whole.mkv")
        _run("ffmpeg", "-v", "error", "-i", whole, "-map", "0", "-c", "copy",
             f"-bsf:{without}:0", "noise=amount=0:drop=eq(n\\,5)", base)
    return base


def _regional(path):
    """Give the tracks their regions in place, as a real release has them."""
    _run("mkvpropedit", "-q", path, "--edit", "track:2", "--set", "language-ietf=en-GB",
         "--edit", "track:4", "--set", "language-ietf=es-419",
         "--edit", "track:5", "--set", "language-ietf=es-ES")


def _source(tmp_path, *, latin1=False, date=True, english="eng", without=None, starts=0):
    """A Matroska that gains through mkvmerge: regional languages and two
    chapter editions. With latin1, written so mkvmerge never rewrites the
    English subtitle's bytes before the job does. Every track starts at
    `starts` seconds."""
    base = _streams(tmp_path, latin1, english, without)
    if starts:
        at_0 = base.rename(tmp_path / "at_0.mkv")
        _run("ffmpeg", "-v", "error", "-itsoffset", starts, "-i", at_0, "-map", "0", "-c", "copy", base)
    (tmp_path / "chapters.xml").write_text(CHAPTERS)
    source = tmp_path / "film.mkv"
    if latin1 or english != "eng":
        shutil.copy(base, source)
        _run("mkvpropedit", "-q", source, "--chapters", tmp_path / "chapters.xml")
    else:
        _run("mkvmerge", "-q", *([] if date else ["--no-date"]), "-o", source,
             "--chapters", tmp_path / "chapters.xml", base)
        if date:
            # mkvmerge dates a file to the second it ran, which a job in
            # the same second would match by chance.
            _run("mkvpropedit", "-q", source, "--edit", "info", "--set", "date=2020-01-02T03:04:05Z")
    _regional(source)
    return source


def _decision(*extra):
    drop = Action(action_type="drop_track", description="drop German", track_type="audio",
                  stream_index=2)
    return ProcessingDecision(should_process=True, reason="test", actions=[drop, *extra],
                              target_container="mkv", source_container="mkv")


def _writer(path):
    out = subprocess.run(["mkvmerge", "-J", str(path)], capture_output=True, text=True)
    return json.loads(out.stdout)["container"]["properties"].get("writing_application", "")


def _languages(path):
    return [t.language_ietf for t in mkv.read_matroska(str(path)).tracks]


class Hook:
    """The worker's before_staging, counted; refuses when told to."""
    def __init__(self, refuse=None):
        self.calls, self.refuse = [], refuse

    async def __call__(self, produced):
        self.calls.append(produced)
        return self.refuse


def _execute(source, decision, hook=None, progress=None, job_id=7301):
    return asyncio.run(ff.execute_ffmpeg(
        str(source), str(source), decision, TRACKS, job_id,
        progress_callback=progress, before_staging=hook))


def _temps(job_id):
    return [n for n in os.listdir(app_settings.TEMP_DIR) if n.startswith(f"job_{job_id}")]


# ── The right tool ───────────────────────────────────────────────────────────

def test_a_file_that_gains_goes_through_mkvmerge_and_keeps_what_ffmpeg_drops(tmp_path):
    source = _source(tmp_path)
    made = mkv.read_date_utc(str(source))
    hook = Hook()

    result = _execute(source, _decision(), hook)

    assert result.success, result.error
    assert _writer(source).startswith("mkvmerge")
    # mkvmerge writes a BCP 47 tag beside every old code; the English
    # subtitle's says what its old one does.
    assert _languages(source) == ["und", "en-GB", "es-419", "es-ES", "en"]
    assert len(mkv.read_matroska(str(source)).editions) == 2
    assert mkv.read_date_utc(str(source)) == made
    assert len(hook.calls) == 1


def test_a_file_with_nothing_to_gain_stays_with_ffmpeg(tmp_path):
    source = tmp_path / "plain.mkv"
    shutil.copy(_streams(tmp_path), source)

    result = _execute(source, _decision())

    assert result.success, result.error
    assert _writer(source).startswith("Lavf")


def test_a_source_with_no_date_comes_out_with_none(tmp_path):
    source = _source(tmp_path, date=False)

    assert _execute(source, _decision()).success
    assert _writer(source).startswith("mkvmerge")
    assert mkv.read_date_utc(str(source)) is None


def test_a_language_code_mkvmerge_would_rewrite_keeps_the_file_with_ffmpeg(tmp_path, caplog):
    source = _source(tmp_path, english="en")
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "5", "-show_entries",
                            "stream_tags=language", "-of", "csv=p=0", str(source)],
                           capture_output=True, text=True).stdout.strip()
    assert probe == "en"

    with caplog.at_level(logging.INFO, logger="app.core.ffmpeg"):
        assert _execute(source, _decision()).success

    assert _writer(source).startswith("Lavf")
    assert "though mkvmerge would keep" in caplog.text


# ── A job that extracts subtitles ────────────────────────────────────────────

def test_an_extracting_job_writes_its_sidecars_with_ffmpeg_and_its_file_with_mkvmerge(tmp_path, caplog):
    source = _source(tmp_path)
    srt = tmp_path / "film.en.srt"
    extract = Action(action_type="extract_subtitle", description="extract", track_type="subtitle",
                     stream_index=5, external_path=str(srt))
    seen = []

    with caplog.at_level(logging.INFO, logger="app.core.ffmpeg"):
        result, extracted = asyncio.run(ff.execute_ffmpeg_combined(
            str(source), str(source), _decision(extract), TRACKS, [(5, str(srt))], 7302,
            progress_callback=_run_progress(seen), before_staging=Hook()))

    assert result.success, result.error
    assert extracted[0].success and srt.read_text().strip().endswith("Cafe")
    assert _writer(source).startswith("mkvmerge")
    assert _languages(source) == ["und", "en-GB", "es-419", "es-ES"]
    assert _temps(7302) == []
    # Each line for what was written names the job, for the log viewer. The
    # mutants are recorded in test_timeout_logging.
    size = os.path.getsize(source) / 1024 / 1024
    assert [r.getMessage() for r in caplog.records if " → " in r.getMessage()] == [
        f"Job 7302: mkvmerge success → {source} ({size:.1f} MB)",
        f"Job 7302: subtitle extracted → {srt}"]
    assert seen and max(seen) == ff.subprocess_percent(100.0)
    assert seen == sorted(seen)


def _first_line_at(path):
    """When a kept subtitle's first line comes, in seconds."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "s:0", "-show_entries",
                          "packet=pts_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.split()[0].strip(","))


@pytest.mark.parametrize("starts, latin1, writer, at", [
    (0, False, "mkvmerge", 0.5), (3, False, "mkvmerge", 3.5), (3, True, "Lavf", 0.5),
], ids=["at 0", "at 3 s", "at 3 s, and FFmpeg takes over"])
def test_an_extracted_subtitle_comes_when_its_film_has_it(tmp_path, starts, latin1, writer, at):
    """
    Each subtitle of the source has its line at the same moment, so the one
    extracted has to agree with the ones kept, wherever the film starts:
    mkvmerge leaves it there, and FFmpeg, which does the whole job when
    mkvmerge's is thrown away, moves all of it to 0.
    """
    source = _source(tmp_path, latin1=latin1, starts=starts)
    assert _first_line_at(source) == pytest.approx(starts + 0.5, abs=0.03), "fixture"
    srt = tmp_path / "film.es.srt"
    extract = Action(action_type="extract_subtitle", description="extract", track_type="subtitle",
                     stream_index=3, external_path=str(srt))

    result, _ = asyncio.run(ff.execute_ffmpeg_combined(
        str(source), str(source), _decision(extract), TRACKS, [(3, str(srt))], 7320,
        before_staging=Hook()))

    assert result.success, result.error
    assert _writer(source).startswith(writer)
    assert _first_line_at(source) == pytest.approx(at, abs=0.03)
    minutes, seconds = srt.read_text().split("\n")[1].split(" --> ")[0].replace(",", ".").split(":")[1:]
    assert float(minutes) * 60 + float(seconds) == pytest.approx(_first_line_at(source), abs=0.002)


# ── The ways back to FFmpeg ──────────────────────────────────────────────────

def test_a_latin1_subtitle_falls_back_to_ffmpeg_with_its_bytes_intact(tmp_path, caplog):
    source = _source(tmp_path, latin1=True)
    hook = Hook()

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        result = _execute(source, _decision(), hook, job_id=7303)

    assert result.success, result.error
    assert _writer(source).startswith("Lavf")
    assert "mkvmerge exited 1" in caplog.text and "remuxing with FFmpeg instead" in caplog.text
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-map", "0:4", "-c", "copy",
                          "-f", "data", "-"], capture_output=True).stdout
    assert b"Caf\xe9" in raw
    assert len(hook.calls) == 1
    assert _temps(7303) == []


def test_a_failed_check_after_the_mux_falls_back_to_ffmpeg(tmp_path, monkeypatch, caplog):
    source = _source(tmp_path)

    def cannot(path, value):
        raise mkv.DateUnreadable("simulated")
    monkeypatch.setattr(mkv, "write_date_utc", cannot)
    hook = Hook()

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        result = _execute(source, _decision(), hook, job_id=7304)

    assert result.success, result.error
    assert _writer(source).startswith("Lavf")
    assert "could not be finished: simulated" in caplog.text
    assert len(hook.calls) == 1
    assert _temps(7304) == []


def test_a_mkvmerge_that_cannot_start_falls_back_to_ffmpeg(tmp_path, monkeypatch):
    source = _source(tmp_path)
    real = mkv.build_mkvmerge_command
    monkeypatch.setattr(mkv, "build_mkvmerge_command",
                        lambda *a, **k: [str(tmp_path / "gone" / "mkvmerge"), *real(*a, **k)[1:]])

    result = _execute(source, _decision(), job_id=7305)

    assert result.success, result.error
    assert _writer(source).startswith("Lavf")


def test_a_refusal_by_the_jobs_own_checks_is_not_retried(tmp_path):
    source = _source(tmp_path)
    before = source.read_bytes()
    hook = Hook(refuse="the source changed")

    result = _execute(source, _decision(), hook, job_id=7306)

    assert not result.success and result.error == "the source changed"
    assert len(hook.calls) == 1
    assert source.read_bytes() == before
    assert _temps(7306) == []


# ── What mkvmerge leaves out without a word ──────────────────────────────────

def _packets(path):
    """Each track's packets, by their content."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0", "-c", "copy",
                          "-f", "streamhash", "-hash", "md5", "-"],
                         capture_output=True, text=True, check=True).stdout
    return [line.split(",", 1)[1] for line in out.splitlines()]


def _kept(path):
    """_packets without the German audio, the track the job drops."""
    packets = _packets(path)
    return packets[:2] + packets[3:]


def _loses_a_packet(tmp_path, monkeypatch, track):
    """
    An mkvmerge that leaves one packet of a track out of what it writes, as
    the real one does where a block of the film cannot be read. It is the real
    one, handed the same film with that packet missing.
    """
    other = tmp_path / "without"
    other.mkdir()
    _mkvmerge_reads(tmp_path, monkeypatch, _source(other, without=track))


def _mkvmerge_reads(tmp_path, monkeypatch, short):
    """The real mkvmerge, handed another film than the one it is asked to write."""
    script = tmp_path / "mkvmerge"
    script.write_text(f"""#!{sys.executable}
import os, sys
args = sys.argv[1:]
if "--output" in args:
    args[-1] = {str(short)!r}
os.execv({shutil.which("mkvmerge")!r}, ["mkvmerge", *args])
""")
    script.chmod(0o755)
    monkeypatch.setattr(app_settings, "MKVMERGE_PATH", str(script))


def _uncounted(source):
    """As a film FFmpeg wrote is: without mkvmerge's count of its packets."""
    _run("mkvpropedit", "-q", source, "--delete-track-statistics-tags")
    probe = ff.probe_file(str(source))
    assert [mkv.packet_count(s) for s in probe["streams"]] == [None] * 6


@pytest.mark.parametrize("track, left_out", [
    ("v", "holds 47 packets of track 0, where FFmpeg reads 48"),
    ("a", "packets of track 1, where FFmpeg reads "),
])
@pytest.mark.parametrize("counted", [True, False])
def test_a_packet_left_out_sends_the_job_to_ffmpeg(tmp_path, monkeypatch, caplog, counted,
                                                   track, left_out):
    source = _source(tmp_path)
    if not counted:
        _uncounted(source)
    before = _kept(source)
    _loses_a_packet(tmp_path, monkeypatch, track)
    hook = Hook()

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        result = _execute(source, _decision(), hook, job_id=7307)

    assert result.success, result.error
    assert left_out in caplog.text and "remuxing with FFmpeg instead" in caplog.text
    assert _writer(source).startswith("Lavf")
    assert _packets(source) == before
    assert len(hook.calls) == 1
    assert _temps(7307) == []


def test_a_film_with_its_own_count_is_not_read_again(tmp_path, monkeypatch):
    async def read_again(*args):
        raise AssertionError("the film was read a second time")
    source = _source(tmp_path)
    before = _kept(source)
    monkeypatch.setattr(ff, "read_tracks", read_again)

    assert _execute(source, _decision()).success
    assert _writer(source).startswith("mkvmerge") and _packets(source) == before


@pytest.mark.parametrize("own", ["none", "another film's"])
def test_a_whole_film_without_a_count_of_its_own_stays_with_mkvmerge(tmp_path, own):
    """Its packets are counted. FFmpeg copies the tags of a film it cuts, so
    a count can be another file's."""
    source = _source(tmp_path)
    if own == "none":
        _uncounted(source)
    else:
        probe = ff.probe_file(str(source))
        frames = mkv.packet_count(probe["streams"][0])
        tags = tmp_path / "tags.xml"
        _run("mkvextract", source, "tags", tags)
        text = tags.read_text()
        assert text.count(f"<String>{frames}</String>") == 1
        tags.write_text(text.replace(f"<String>{frames}</String>", "<String>9999</String>"))
        _run("mkvpropedit", "-q", source, "--tags", f"all:{tags}")
        assert mkv.packet_count(ff.probe_file(str(source))["streams"][0]) == 9999
    before = _kept(source)

    assert _execute(source, _decision()).success
    assert _writer(source).startswith("mkvmerge") and _packets(source) == before


def test_a_film_that_cannot_be_counted_goes_to_ffmpeg(tmp_path, monkeypatch, caplog):
    async def nothing(path, tracks, timeout_seconds):
        assert (path, tracks, timeout_seconds) == (str(source), [0, 1, 3, 4, 5], 90)
        return {}, None
    source = _source(tmp_path)
    _uncounted(source)
    monkeypatch.setattr(ff, "read_tracks", nothing)

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        result = asyncio.run(ff.execute_ffmpeg(
            str(source), str(source), _decision(), TRACKS, 7308, timeout_seconds=90))

    assert result.success, result.error
    assert "mkvmerge could not be counted; remuxing with FFmpeg instead" in caplog.text
    assert _writer(source).startswith("Lavf")


def test_nor_does_a_film_mkvmerge_did_not_count_pass(tmp_path, monkeypatch, caplog):
    """It counts every film it writes, unless it is told not to."""
    source = _source(tmp_path)
    _uncounted(source)
    script = tmp_path / "mkvmerge"
    script.write_text(f"#!/bin/sh\ncase \"$*\" in *--output*) "
                      f"set -- --disable-track-statistics-tags \"$@\";; esac\n"
                      f"exec {shutil.which('mkvmerge')} \"$@\"\n")
    script.chmod(0o755)
    monkeypatch.setattr(app_settings, "MKVMERGE_PATH", str(script))

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        assert _execute(source, _decision()).success

    assert "mkvmerge could not be counted; remuxing with FFmpeg instead" in caplog.text
    assert _writer(source).startswith("Lavf")


def test_a_film_ffmpeg_cannot_read_either_is_left_as_it_was(tmp_path, monkeypatch, reads):
    source = _source(tmp_path)
    before = source.read_bytes()
    _loses_a_packet(tmp_path, monkeypatch, "v")
    reads(source)

    result = _execute(source, _decision(), job_id=7309)

    assert not result.success
    assert result.error.startswith("film.mkv could not be read to its end")
    assert source.read_bytes() == before
    assert _temps(7309) == []


def test_nor_where_the_end_cannot_be_read(tmp_path, monkeypatch, caplog, reads):
    """
    With the block in the last seconds of the film both programs stop at the
    same packet, and the counts agree. mkvmerge says nothing, so it is handed
    a film that ends there.
    """
    source = _source(tmp_path)
    _uncounted(source)
    before = source.read_bytes()
    short, copy = tmp_path / "short.mkv", tmp_path / "copy.mkv"
    short.write_bytes(before[:len(before) // 2])
    _run("mkvmerge", "-q", "-o", copy, short)
    reads(source)
    read, _ = asyncio.run(read_tracks(str(source), range(3)))
    assert [read[i].packets for i in range(3)] == [
        mkv.packet_count(s) for s in ff.probe_file(str(copy))["streams"][:3]], "they differ"
    assert 0 < read[0].packets < 48
    _mkvmerge_reads(tmp_path, monkeypatch, short)

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        result = _execute(source, _decision(), job_id=7310)

    assert ("mkvmerge could not be counted: film.mkv could not be read to its end (Input/output "
            "error); remuxing with FFmpeg instead") in caplog.text
    assert not result.success
    assert result.error.startswith("film.mkv could not be read to its end")
    assert source.read_bytes() == before
    assert _temps(7310) == []


def test_a_damaged_film_mkvmerge_reads_more_of_stays_with_it(tmp_path):
    """
    One wrong byte, in the size of a subtitle's block. FFmpeg drops the rest of
    the cluster for it, which is the rest of this film, and mkvmerge goes on.
    """
    source = _source(tmp_path)
    data = bytearray(source.read_bytes())
    data[data.rindex(b"\xa0", 0, data.index(b"Hola")) + 1] = 0
    source.write_bytes(data)
    read, unread = asyncio.run(read_tracks(str(source), [0]))
    assert 0 < read[0].packets < 48 and unread is None, "FFmpeg reads the whole film"

    assert _execute(source, _decision()).success

    assert _writer(source).startswith("mkvmerge")
    assert mkv.packet_count(ff.probe_file(str(source))["streams"][0]) == 48


def _pcm(tmp_path, without=False):
    """A film whose sound FFmpeg wrote as PCM, or that film without a packet of it."""
    whole, film = _source(tmp_path), tmp_path / "pcm" / "film.mkv"
    film.parent.mkdir()
    _run("ffmpeg", "-v", "error", "-i", whole, "-map", "0", "-c", "copy", "-c:a", "pcm_s16le", film)
    if without:
        _run("ffmpeg", "-v", "error", "-y", "-i", film, "-map", "0", "-c", "copy",
             "-bsf:a:0", "noise=amount=0:drop=eq(n\\,5)", whole)
        shutil.move(whole, film)
    _regional(film)
    _uncounted(film)
    return film


def test_pcm_mkvmerge_cuts_anew_is_no_loss(tmp_path):
    source = _pcm(tmp_path)
    read, _ = asyncio.run(read_tracks(str(source), [1]))
    before = _kept(source)

    assert _execute(source, _decision()).success

    assert _writer(source).startswith("mkvmerge")
    sound = ff.probe_file(str(source))["streams"][1]
    assert mkv.packet_count(sound) < read[1].packets, "it was not cut anew"
    assert mkv.byte_count(sound) == read[1].size
    assert _packets(source) == before


def test_pcm_with_a_packet_left_out_is(tmp_path, monkeypatch, caplog):
    source = _pcm(tmp_path)
    before = _kept(source)
    (tmp_path / "other").mkdir()
    _mkvmerge_reads(tmp_path, monkeypatch, _pcm(tmp_path / "other", without=True))

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        assert _execute(source, _decision()).success

    assert "bytes of track 1, where FFmpeg reads " in caplog.text
    assert _writer(source).startswith("Lavf") and _packets(source) == before


def test_a_track_with_nothing_in_it_lacks_nothing(tmp_path):
    """As a forced subtitle of an episode without signs."""
    whole, source = _source(tmp_path), tmp_path / "empty.mkv"
    _run("ffmpeg", "-v", "error", "-i", whole, "-map", "0", "-c", "copy",
         "-bsf:s:2", "noise=amount=0:drop=1", source)
    _regional(source)
    _uncounted(source)
    assert 5 not in asyncio.run(count_packets(str(source))), "it is not empty"

    assert _execute(source, _decision()).success

    assert _writer(source).startswith("mkvmerge")


# ── The two ways to count ────────────────────────────────────────────────────

def test_what_ffmpeg_says_it_read_is_what_is_there(tmp_path):
    """read_tracks goes by lines FFmpeg writes. ffprobe lists every packet."""
    source = _source(tmp_path)
    sizes = {}
    for line in subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "packet=stream_index,size", "-of",
             "csv=p=0", str(source)], capture_output=True, text=True, check=True).stdout.split():
        index, size = line.split(",")[:2]
        sizes.setdefault(int(index), []).append(int(size))

    read, unread = asyncio.run(read_tracks(str(source), [0, 1, 3]))

    assert unread is None
    assert read == {i: (len(sizes[i]), sum(sizes[i])) for i in (0, 1, 3)}
    assert asyncio.run(count_packets(str(source))) == {i: len(s) for i, s in sizes.items()}


@pytest.mark.parametrize("tags, count", [
    ({"title": "x", "NUMBER_OF_FRAMES": "48"}, 48),
    ({"NUMBER_OF_FRAMES-eng": "48"}, 48),
    ({"NUMBER_OF_FRAMES": "many"}, None),
    ({"NUMBER_OF_BYTES": "48"}, None),
    (None, None),
])
def test_the_count_a_track_carries(tags, count):
    assert mkv.packet_count({"tags": tags} if tags else {}) == count


@pytest.mark.parametrize("prints", ["", "{}"])
def test_what_ffprobe_cannot_count_is_no_count(tmp_path, monkeypatch, prints):
    script = tmp_path / "ffprobe"
    script.write_text(f"#!/bin/sh\nprintf '%s' '{prints}'; exit 1\n")
    script.chmod(0o755)
    monkeypatch.setattr(app_settings, "FFPROBE_PATH", str(script))

    assert asyncio.run(count_packets("film.mkv")) == {}


def test_reading_truehd_does_not_fill_the_memory(tmp_path, monkeypatch):
    """Without new times FFmpeg writes 200 lines about this second of sound."""
    film, said = tmp_path / "film.mkv", tmp_path / "said"
    _run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1:sample_rate=48000",
         "-c:a", "truehd", "-strict", "-2", film)
    script = tmp_path / "ffmpeg"
    script.write_text(f"#!/bin/sh\nexec {shutil.which('ffmpeg')} \"$@\" 2> {said}\n")
    script.chmod(0o755)
    monkeypatch.setattr(app_settings, "FFMPEG_PATH", str(script))

    asyncio.run(read_tracks(str(film), [0]))

    assert "packets read" in said.read_text()
    assert len(said.read_text().splitlines()) < 100


def test_a_read_that_failed_is_no_count(tmp_path, monkeypatch):
    """FFmpeg says what it had read by then."""
    script = tmp_path / "ffmpeg"
    script.write_text("#!/bin/sh\necho '  Input stream #0:0 (video): 9 packets read (99 bytes); '"
                      " >&2; exit 1\n")
    script.chmod(0o755)
    monkeypatch.setattr(app_settings, "FFMPEG_PATH", str(script))

    assert asyncio.run(read_tracks("film.mkv", [0])) == ({}, None)


@pytest.mark.parametrize("ending", ["time", "abort"])
@pytest.mark.parametrize("program, count, nothing", [
    ("FFPROBE_PATH", count_packets, {}),
    ("FFMPEG_PATH", lambda path, *time: read_tracks(path, [0], *time), ({}, None)),
])
def test_a_count_cut_off_leaves_nothing_running(tmp_path, monkeypatch, ending, program, count,
                                                nothing):
    """Counting reads the whole film, which can take minutes from a disk."""
    pid = tmp_path / "pid"
    script = tmp_path / "script"
    script.write_text(f"#!/bin/sh\necho $$ > {pid}.new; mv {pid}.new {pid}; exec sleep 60\n")
    script.chmod(0o755)
    monkeypatch.setattr(app_settings, program, str(script))

    async def run():
        if ending == "time":
            assert await asyncio.wait_for(count("film.mkv", 0.5), 30) == nothing
            return
        task = asyncio.create_task(count("film.mkv"))
        while not pid.exists():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(run())

    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)


def _run_progress(seen):
    """Progress from the run itself, not the copy into place after it,
    which reports under its own label."""
    async def progress(p):
        if p.current_action != ff.STAGING_ACTION:
            seen.append(p.percent)
    return progress


def test_mkvmerges_progress_is_reported(tmp_path):
    source = _source(tmp_path)
    seen = []

    assert _execute(source, _decision(), progress=_run_progress(seen)).success
    assert _writer(source).startswith("mkvmerge")
    assert seen and max(seen) == ff.subprocess_percent(100.0)


@pytest.mark.parametrize("start, pct, job", [(0.0, 40.0, 40.0), (50.0, 0.0, 50.0),
                                             (50.0, 40.0, 70.0), (50.0, 100.0, 100.0)])
def test_a_second_run_reports_progress_from_where_the_first_ended(start, pct, job):
    """The subtitle pass of an extracting job is its first half, mkvmerge
    its second."""
    assert ff._from(start, pct) == job


def test_a_conversion_to_mp4_stays_with_ffmpeg(tmp_path):
    """mkvmerge writes only Matroska: a job converting a file that would
    gain must not go to it."""
    source = _source(tmp_path)
    decision = _decision(*(Action(action_type="drop_track", description="drop", track_type="subtitle",
                                  stream_index=i) for i in (3, 4, 5)))
    decision.target_container = "mp4"
    decision.actions.append(Action(action_type="change_container", description="to MP4"))
    # The en-GB audio stays: mkvmerge would keep its region.
    info = mkv.read_matroska(str(source))
    assert mkv.benefits(info, mkv.kept_track_ids(decision, TRACKS), {})
    output = tmp_path / "film.mp4"

    result = asyncio.run(ff.execute_ffmpeg(str(source), str(output), decision, TRACKS, 7307))

    assert result.success, result.error
    assert "mp4" in subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name",
                                    "-of", "csv=p=0", str(output)],
                                   capture_output=True, text=True).stdout


def test_an_extracting_job_that_falls_back_runs_the_combined_pass(tmp_path, caplog):
    """mkvmerge exits 1 over the kept Latin-1 subtitle: the subtitles it was
    to be staged with are thrown away with its file, and the combined run
    does the whole job."""
    source = _source(tmp_path, latin1=True)
    srt = tmp_path / "film.es.srt"
    extract = Action(action_type="extract_subtitle", description="extract", track_type="subtitle",
                     stream_index=3, external_path=str(srt))
    hook = Hook()

    with caplog.at_level(logging.WARNING, logger="app.core.ffmpeg"):
        result, extracted = asyncio.run(ff.execute_ffmpeg_combined(
            str(source), str(source), _decision(extract), TRACKS, [(3, str(srt))], 7308,
            before_staging=hook))

    assert result.success, result.error
    assert extracted[0].success and srt.read_text().strip().endswith("Hola")
    assert _writer(source).startswith("Lavf")
    assert "mkvmerge exited 1" in caplog.text
    assert len(hook.calls) == 1
    assert _temps(7308) == []


def test_a_subtitle_pass_that_fails_ends_the_job_as_a_combined_run_would(tmp_path, caplog):
    """
    The Latin-1 English subtitle is the one extracted here: FFmpeg cannot
    decode it to SRT, so the subtitle pass fails with FFmpeg's own error,
    which the worker turns into a review (_is_subtitle_encoding_failure),
    as it does for a combined run. Nothing is left behind, and the source
    is untouched. The log has that error under the job's number, which is how
    the log viewer finds it from the job.
    """
    from app.core.worker import _is_subtitle_encoding_failure

    source = _source(tmp_path, latin1=True)
    before = source.read_bytes()
    srt = tmp_path / "film.en.srt"
    extract = Action(action_type="extract_subtitle", description="extract", track_type="subtitle",
                     stream_index=5, external_path=str(srt))

    with caplog.at_level(logging.ERROR, logger="app.core.ffmpeg"):
        result, extracted = asyncio.run(ff.execute_ffmpeg_combined(
            str(source), str(source), _decision(extract), TRACKS, [(5, str(srt))], 7310,
            before_staging=Hook()))

    assert not result.success and not extracted[0].success
    assert _is_subtitle_encoding_failure(result.error), result.error
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        f"Job 7310: FFmpeg (subtitles for mkvmerge) failed: {result.error}"]
    assert not srt.exists()
    assert source.read_bytes() == before
    assert _temps(7310) == []


# ── The check after the mux ──────────────────────────────────────────────────
#
# A net behind the blockers: whatever mkvmerge wrote that the plan did not
# expect sends the job to FFmpeg. The blockers keep every case measured from
# reaching it, so it is tested here on its own, with a real mkvmerge output
# and a plan that disagrees with it in one way at a time.

def _plan_and_output(tmp_path):
    source = _source(tmp_path)
    decision = _decision()
    plan = asyncio.run(ff.plan_mkvmerge(str(source), decision, TRACKS, 7309))
    assert plan is not None
    out = tmp_path / "out.mkv"
    _run(*mkv.build_mkvmerge_command(str(source), str(out), decision, TRACKS,
                                     keep_date=plan.date_utc is not None))
    return plan, out


def _with_stream(plan, index, **changes):
    import copy
    probe = copy.deepcopy(plan.probe)
    stream = next(s for s in probe["streams"] if s["index"] == index)
    for key, value in changes.items():
        stream.setdefault(key, {}).update(value)
    return probe


def test_the_check_passes_what_mkvmerge_wrote_as_planned(tmp_path):
    plan, out = _plan_and_output(tmp_path)
    assert ff._finish_mkvmerge_output(plan, str(out)) is None
    assert mkv.read_date_utc(str(out)) == plan.date_utc


def test_the_check_catches_a_language_written_differently(tmp_path):
    from dataclasses import replace
    plan, out = _plan_and_output(tmp_path)
    plan = replace(plan, probe=_with_stream(plan, 5, tags={"language": "en"}))
    assert ff._finish_mkvmerge_output(plan, str(out)) == "writes track 5's language as eng, not en"


@pytest.mark.parametrize("flag", ["default", "forced"])
def test_the_check_catches_a_flag_changed(tmp_path, flag):
    from dataclasses import replace
    plan, out = _plan_and_output(tmp_path)
    was = next(s for s in plan.probe["streams"] if s["index"] == 4)["disposition"][flag]
    plan = replace(plan, probe=_with_stream(plan, 4, disposition={flag: 1 - was}))
    assert ff._finish_mkvmerge_output(plan, str(out)) == f"changes track 4's {flag} flag"


def test_the_check_catches_a_date_that_differs(tmp_path):
    from dataclasses import replace
    plan, out = _plan_and_output(tmp_path)
    plan = replace(plan, date_utc=plan.date_utc + 1_000_000_000)
    problem = ff._finish_mkvmerge_output(plan, str(out))
    assert problem.startswith("is dated ") and ", not " in problem


def test_the_check_catches_a_region_lost(tmp_path):
    from dataclasses import replace
    plan, out = _plan_and_output(tmp_path)
    tracks = tuple(replace(t, language_ietf="en-US") if t.id == 5 else t for t in plan.info.tracks)
    plan = replace(plan, info=replace(plan.info, tracks=tracks))
    assert ff._finish_mkvmerge_output(plan, str(out)) == "loses track 5's language en-US"


def test_the_check_catches_the_tracks_out_of_order(tmp_path):
    from dataclasses import replace
    plan, out = _plan_and_output(tmp_path)
    plan = replace(plan, kept=[0, 3, 1, 4, 5])
    assert ff._finish_mkvmerge_output(plan, str(out)) \
        == "does not hold the tracks the job keeps, in its order"
