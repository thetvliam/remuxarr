"""
Whether a finished file holds every track it was made to keep.

FFmpeg can leave a track out of a file, or write it so that nothing reads it
again, and exit 0. A Blu-ray's PGS subtitles and LPCM sound went that way from
every TS a job rewrote, each time counted as a success. That case has a rule of
its own now, which leaves the file alone (ffmpeg.unwritable_tracks). This looks
at the result and not at the cause, so that the next such case is a job that
fails, with the original in place, and not a track that is gone.

It counts. What a track holds is not looked at, nor whether it is the right one.
"""
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from app.core.subprocess_runner import count_packets

# An attachment, a cover or a data stream goes by rules of its own.
KINDS = ("video", "audio", "subtitle")


class Wanted(NamedTuple):
    """A track a finished file should hold: its type, and where it is copied from."""
    kind: str
    path: str
    index: int


def _missing(wanted: Iterable[Wanted], held: Iterable[str], added_audio: int) -> str:
    want = Counter(track.kind for track in wanted)
    want["audio"] += added_audio
    have = Counter(held)
    return ", ".join(
        f"{want[kind] - have[kind]} of {want[kind]} {kind} track{'s' if want[kind] > 1 else ''}"
        for kind in KINDS if have[kind] < want[kind])


async def lost_tracks(wanted: Sequence[Wanted], held: Sequence[str], *, added_audio: int = 0,
                      timeout_seconds: float | None = None) -> str:
    """
    What a finished file lacks of the tracks it should hold, in words such as
    "1 of 2 audio tracks", or "" when they are all there.

    held is the types of the tracks it does hold. added_audio is AC3 Forge's
    own track, which is copied from nowhere: 1 for one it added, -1 for one it
    took out.

    A track with nothing in it is not missed. FFmpeg leaves an audio track that
    has no packets out of an MP4, and nothing is lost with it. Whether one has
    any takes reading its whole file, so they are only counted where something
    is missing. When they cannot be, or not in timeout_seconds, nothing is
    excused.
    """
    if not _missing(wanted, held, added_audio):
        return ""
    packets = {path: await count_packets(path, timeout_seconds)
               for path in {track.path for track in wanted}}
    return _missing([track for track in wanted
                     if not packets[track.path] or packets[track.path].get(track.index)],
                    held, added_audio)
