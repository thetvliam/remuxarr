# Release Notes

<!--
WHAT THIS FILE IS
=================
The pending release notes: what has changed since the last merge to main
that a USER would notice. Remuxarr serves it at /api/release-notes/ and the
UI shows it once, as a dialog, the first time someone loads the app after
the content changes.

It is not a changelog. A changelog accumulates; this file is emptied at the
start of each cycle, and only ever holds what is new since the last release.
Git history is the permanent record.

WHAT GOES IN IT
===============
One line per change a user could notice without reading the source. Written
for someone who runs the container, not for whoever reviewed the diff.

  Yes  a setting changed name, moved, or now defaults differently
  Yes  behaviour changed in a way that alters what ends up in their library
  Yes  a file naming convention changed
  Yes  something they reported is fixed
  Yes  an upgrade will silently reset or migrate part of their config

  No   refactors, renames, type hints, dead code removal
  No   test coverage, mutation testing, CI, lint
  No   internal fixes with no user-visible symptom
  No   anything whose honest description is "you would never know"

If a change needs the user to DO something, or will surprise them on
upgrade, say so plainly and say what to do. That is the whole reason this
is a dialog and not a file nobody opens.

FORMAT
======
`## Heading` starts a section, `- item` is an entry. Headings are free text
— use whatever describes the batch, e.g. Changed / Fixed / Added, or
something more specific. Everything above the first `##` is ignored, which
is why this comment is safe here. Keep entries to a sentence or two;
anything longer belongs in the docs, with a pointer from here.

THE CYCLE
=========
1. Work lands on `testing`. Whoever makes a user-visible change adds a line
   here in the same commit.
2. `testing` merges to `main` WITH those entries intact. Users pull main,
   the content hash changes, and the dialog shows once.
3. ONLY THEN are the released entries removed, on `testing`, in the same
   commit that adds the first entry of the next cycle. A cycle with nothing
   user-visible to add leaves the released entries in place until one
   arrives; main still holds them, so nothing is shown twice.

Step 3 is after step 2 and not part of it. Emptying the file in the merge
itself ships an empty file to main, and the release nobody was told about
is the one that renamed their settings. main keeps the last released set
until the next merge replaces it.

An empty file — no `##` sections — means no dialog. That is the correct
state for a cycle in which nothing user-visible has changed yet.
-->

## Fixed

- When part of a film could not be read, because of a failing disk or a network share that went away for a moment, a job could replace it with only the part before that, delete the original and count as a success. Extracted subtitles, **AC3 Forge** and reverts could be cut short in the same way, and a film that stays Matroska could lose a few frames where MKVToolNix wrote it. The film is now left as it was, and the job fails and says why. Once the disk or the share is all right again, press **Retry** in History, or run **Re-check Scanned Files**. A film that was cut short before this is not found or put right.
- A TS or M2TS from a Blu-ray lost its PGS subtitles and its LPCM sound in any job that left it a TS, and the job counted as a success. FFmpeg cannot write either into a TS, so such a file is now left as it is, by jobs and by **AC3 Forge**, and History says why. Subtitles answered Remove in review still go, and the job then runs. A revert lost them as well, so none is offered for such a file any more, and with **Fail Jobs That Cannot Be Reverted** on, a job that takes them out now fails. Files that already lost them are not found or put right. The tracks of every finished file are counted now as well, and a job, an AC3 Forge run or a revert that lost one fails, with everything left as it was.
- An Xvid or DivX film that MKVToolNix had put from an AVI into an MKV could stutter once a job had made it an MP4. Such an MKV does not record when each frame is shown, and the MP4 had its frames timed in the wrong order. It now gets the right times. Jobs that kept such a film an MKV, **AC3 Forge** and some reverts could fail on one, which was then left as it was. They now work: press **Retry** in History to run a failed job again. Packed B-frames cannot be timed, nor can H.264 with B-frames that is stored the same way, so a film with those is left as it is and History says why. An MP4 that already has its frames in the wrong order is not found, and a revert does not put it right: `docs/mp4-conversion.md` on GitHub has the commands that do.
