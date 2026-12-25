"""
Telling a file that is still being copied into the library from a finished one.

A scan can find a film while it is being copied to its final name. Sonarr and
Radarr copy that way when they can neither hard link nor rename, as between
two disks (their DiskTransferService), and so does a copy made by hand. A file
that has its tracks at the start is then probed and queued like any other.

A job checks that its file has not changed before it replaces it, which is not
enough here. If the copy pauses for longer than the job takes, nothing has
changed: the job put its shorter output in place, the rest of the copy went to
a file that no longer had a name, and the job was a success. Without a pause
the job was cancelled and queued again until the copy ended, 20 times in 40 s
for one film.

So the worker passes over a job while its file is still being copied
(worker._claim_next), and AC3 Forge refuses to add a track to one
(forge.add_refusal). A revert compares the file with the one the job left, and
a Forge undo looks for the AC3 that Forge added, so neither asks.
"""
import os
import time

from app.core.mkvtoolnix import _EBML_HEADER, _SEGMENT, DateUnreadable, _element

# How long after the last write a file that is plainly not all there is still
# waited for. One whose copy died is cut short for good, and is then processed
# as it is.
GIVE_UP_AFTER = 600
# How long a file whose length cannot be told from its header, a TS or an AVI
# for one, has to be left alone before it is taken to be finished.
QUIET_FOR = 30

_MP4_STARTS = (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide")
_TAIL = 4096


def _stated_end(f, size: int) -> int | None:
    """
    Where the file ends by its own header, or None when that does not say:
    another container, or a Matroska or MP4 file written as a live stream.
    """
    start = f.read(4096)
    if start[4:8] not in _MP4_STARTS:
        try:
            header, at, length, _ = _element(start, 0)
            segment, at, length, unknown = _element(start, at + length)
        except DateUnreadable:
            return None
        if header != _EBML_HEADER or segment != _SEGMENT or unknown:
            return None
        return at + length

    # An MP4 is a row of boxes, each starting with its size. A file made of
    # fragments can have thousands, and is not followed to its end.
    at = 0
    for _ in range(1000):
        if at + 8 > size:
            return at
        f.seek(at)
        box = f.read(16)
        length = int.from_bytes(box[:4], "big")
        if length == 1:
            length = int.from_bytes(box[8:16], "big")
        if length < 8:                  # 0 is "up to the end of the file"
            return None
        at += length
    return None


def still_being_copied(path: str) -> bool:
    """
    Whether the file looks like a copy that has not finished.

    It does when it was written to within GIVE_UP_AFTER and is shorter than
    its header says, or ends in nothing but zeros: Windows Explorer gives a
    file its full size first and fills it in after. Without a length in the
    header, it does when it was written to within QUIET_FOR.

    A date in the future counts the same way as one in the past, so that a
    wrong one cannot keep a file waiting for good. A file that cannot be read
    is not held up: pickup says what is wrong with it.
    """
    try:
        # Before the file is opened: a copy that goes on in between is then
        # taken for unfinished once more, not for complete.
        stat = os.stat(path)
        age = abs(time.time() - stat.st_mtime)
        if age > GIVE_UP_AFTER:
            return False
        with open(path, "rb") as f:
            end = _stated_end(f, stat.st_size)
            f.seek(max(0, stat.st_size - _TAIL))
            tail = f.read(_TAIL)
    except OSError:
        return False
    if not any(tail):
        return True
    return age < QUIET_FOR if end is None else end > stat.st_size
