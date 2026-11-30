"""
How a revert point recognises the file it describes when only its date moved.

A revert point records the file as the job left it: its size and mtime
(models.RevertPoint.processed_size and processed_mtime). A file that no
longer matches is treated as replaced, and its point as describing
something else: revert_restore.revert_blocked_reason refuses the revert,
and revert_capture supersedes the point at the next job.

The mtime alone moves for reasons that change nothing in the file. Radarr
and Sonarr, with Media Management's Change File Date set to anything but
None, set a file's mtime to its release or air date whenever they scan it
and the date differs (Radarr's UpdateMovieFileService and Sonarr's
UpdateEpisodeFileService, on MovieScannedEvent and SeriesScannedEvent). A
scan follows every Remuxarr job on such a file, as Remuxarr asks for one,
and the *arr's own scheduled refresh scans as well. So every revert point
was unusable within seconds of being made, and the next job on the file
superseded it, losing for good the tracks earlier jobs had removed.

So a point also records a digest of the file's content, and when only the
mtime differs, the digest decides. It is a sample, not a hash of the
whole file, because the check runs for every row of the Recycle Bin and a
library's files can be tens of gigabytes: the size, the first and last
MiB, and 16 blocks of 64 KiB spread evenly between them, about 3 MiB read.
The ends hold what an in-place edit rewrites (an MP4's moov, which
Remuxarr writes at the front; a Matroska's tags, cues and seek head), and
the blocks between catch a file replaced by another of the same size. An
edit that keeps the size and touches none of those bytes would pass, as
it passed the mtime check whenever it kept the mtime.

A point made before the digest existed has none, and keeps the mtime rule.
settle_fingerprint gives it one while its size and mtime still match, and
after a digest match moves the recorded mtime to the file's, so the next
check costs two stats again.
"""

import hashlib
import os

_END = 1 << 20            # bytes read from each end
_BLOCK = 64 << 10         # bytes read at each point between them
_BLOCKS = 16


def content_digest(path: str) -> str | None:
    """
    The sampled digest of the file at path, or None when it cannot be read.
    The same bytes always give the same digest; see the module docstring
    for which bytes.
    """
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            sha = hashlib.sha256(str(size).encode())
            offsets = [0, *((size * k) // (_BLOCKS + 1) for k in range(1, _BLOCKS + 1))]
            lengths = [_END, *([_BLOCK] * _BLOCKS)]
            offsets.append(max(size - _END, 0))
            lengths.append(_END)
            for offset, length in zip(offsets, lengths):
                f.seek(offset)
                sha.update(f.read(length))
    except OSError:
        return None
    return sha.hexdigest()


def same_content(point, path: str) -> bool:
    """Whether the point records a digest and the file at path has it."""
    return (point.processed_digest is not None
            and content_digest(path) == point.processed_digest)


def settle_fingerprint(db, point, path: str) -> None:
    """
    Bring a point's fingerprint up to date with the file at path, when the
    file is still the one the job left:

      - a point with no digest whose size and mtime still match gets one,
        so a later change of date alone does not make it unusable;
      - a point whose size matches and whose digest matches, though the
        mtime moved, takes the file's mtime, so the digest is read once.

    Each is a conditional UPDATE on the size and mtime that were checked,
    so a job that rewrote the file and recorded its own fingerprint in the
    meantime is never overwritten, without taking any lock. Commits.
    """
    from app.database.models import RevertPoint

    try:
        stat = os.stat(path)
    except OSError:
        return
    size, mtime = point.processed_size, point.processed_mtime
    if size is None or mtime is None or stat.st_size != size:
        return
    match = db.query(RevertPoint).filter(
        RevertPoint.id == point.id,
        RevertPoint.processed_size == size,
        RevertPoint.processed_mtime == mtime)
    if stat.st_mtime == mtime:
        if point.processed_digest is None:
            digest = content_digest(path)
            if digest is not None:
                match.filter(RevertPoint.processed_digest.is_(None)).update(
                    {RevertPoint.processed_digest: digest}, synchronize_session=False)
                db.commit()
                db.refresh(point)
    elif same_content(point, path):
        match.update({RevertPoint.processed_mtime: stat.st_mtime},
                     synchronize_session=False)
        db.commit()
        db.refresh(point)
