"""
What reaches the application log, and so the log viewer on the Settings page.

Two lines recorded which container a file was decided and written as. Each
was written at info level, one for every file analysed and one for every
FFmpeg command, and in a scan of the test library (tools/testlib) the two
came to nearly a third of the log. The viewer keeps a fixed number of lines,
so each one pushed out a line that says what was done. They are debug lines
now: the viewer never takes those, and the container log shows them only
with REMUXARR_DEBUG on.

Verified by mutation, 4 applied, 4 killed. The whole suite as it stood passed
with both lines at info, which is how they were, and with both removed:

  • the decision's line back at info
  • the command builder's line back at info
  • the decision's line never written
  • the command builder's line never written
"""
import logging

from app.core.decision import analyze_file
from app.core.ffmpeg import build_ffmpeg_command, determine_output_path
from tests.conftest import make_file_info, make_track


def _levels(caplog, start):
    """The level of each captured line that begins with `start`."""
    return [r.levelname for r in caplog.records if r.getMessage().startswith(start)]


def test_the_container_trace_lines_are_debug_lines(settings, caplog):
    """Still written, for someone tracing a wrong container with
    REMUXARR_DEBUG on, and at no level the viewer takes."""
    path = "/media/x/film.mkv"
    tracks = [
        make_track(stream_index=0, track_type="video", codec="h264"),
        make_track(stream_index=1, track_type="audio", codec="aac",
                   language="eng", is_default=True),
    ]
    with caplog.at_level(logging.DEBUG):
        decision = analyze_file(
            make_file_info(path=path, container="mkv"), tracks, settings)
        build_ffmpeg_command(
            path, determine_output_path(path, decision), decision, tracks)

    assert _levels(caplog, "analyze_file: ") == ["DEBUG"]
    assert _levels(caplog, "build_ffmpeg_command: ") == ["DEBUG"]
