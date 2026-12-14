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

- An AC3 track AC3 Forge added to an MKV carried the statistics MKVToolNix had written for the AAC track it was made from, so tools such as MediaInfo showed the AAC's stream size and frame count for it. New AC3 tracks no longer carry them. One added before keeps them until it is undone and added again.
- A temp folder Remuxarr could not write to made every job, AC3 Forge run and revert fail with "Permission denied", leaving the file untouched. That happened with the container started with `--user` while the temp folder belonged to someone else, or with the temp folder mounted read-only. Remuxarr now writes its temp files beside the media file instead, as it already did when the temp folder was too full, and says why in its log. A temp folder that did not exist and could not be created, such as one under a read-only mount, was worse: Remuxarr did not start at all. It now starts, says so once in its log, and does the same. That works, but writes more to your array: give the temp folder to the user Remuxarr runs as (PUID and PGID do this for you at every start), somewhere it can be created. Jobs that already failed this way need retrying.
- A revert after AC3 Forge could put back the wrong audio. Where an earlier job had dropped an audio track and relabelled a kept one into the dropped track's language, with the same codec and channels, the AC3 Forge run that followed could store the kept track in the revert point in place of the dropped one. A revert then gave back the kept track's audio twice, and the dropped track was lost. AC3 Forge now records the revert point the way a job does. A revert point already recorded this way cannot be repaired: the dropped track is no longer stored.
- AC3 Forge, adding an AC3 track to a Matroska file or undoing one, now keeps what only Matroska holds: each track's region (en-GB used to come back as plain English), chapter editions after the first, nested chapters, a chapter's names in other languages, tags above or below the film's own level, and the file's title. The new AC3 track takes the region of the track it was made from. An undo of an AC3 added before this update cannot give back what that add already lost.
