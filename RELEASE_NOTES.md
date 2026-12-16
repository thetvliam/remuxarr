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

## Changed

- The symbols on buttons and labels (pause, play, scan, warnings and the rest) now come with Remuxarr instead of from each device's own fonts, so they should look the same on every device. Most look a little bolder than before.
- Cover images embedded in video files are now removed, as some players transcode a file that has one instead of playing it directly (Plex on Fire TV was reported to). The new Remove Cover Art setting is on by default, for existing installs too: newly scanned files lose their covers from now on, and files scanned before do at the next Force Full Rescan or re-check, which can mean a job for a file that needs nothing else. That includes a cover another tool turned into a second video track. A removed cover can only be put back by a revert, with Keep Removed Tracks on. If you use embedded covers, turn the setting off first.

## Fixed

- With no writable temp folder outside TEMP_DIR, as in a container started read-only with only TEMP_DIR mounted, every file with tags of its own failed its scan, so it was never processed, and a job already queued failed with "Job did not complete cleanly". Remuxarr now writes the small test file it uses to see which tags an MP4 would keep in TEMP_DIR, and where it cannot write one at all it goes on without knowing, as it already did when FFmpeg could not run.
