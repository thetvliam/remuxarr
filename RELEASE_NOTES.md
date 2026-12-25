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

- The language you set for an untagged subtitle while its file is being processed is no longer lost. The subtitle kept `und` in its name and was not asked about again. One this has happened to can be renamed by hand, or its file reverted and processed again.
- Setting a language no longer renames a subtitle file of your own. With Existing Subtitle Files on Replace or Embedded first, it did when the file was at the name the extracted subtitle would have been given, so your `Film.und.srt` became `Film.en.srt`.
- A language you confirm with Confirm Correct just as its file starts being processed is no longer asked about again. An audio language set at that moment no longer has the file processed twice.
- Clear Confirmation on the Review page now also works for a file that is being processed. Its untagged audio tracks did not come back to Audio Language Review until you ran Re-check Scanned Files.
- A file that Sonarr or Radarr replaces just as its job starts no longer gets the changes meant for the old file, which could remove the audio track you keep. The job now stops and the new file is checked by itself; AC3 Forge and a revert stop as well.
- On the Review page, pressing both Apply buttons right after each other no longer fails with an error that leaves files in review. A language set or confirmed at that moment could also be asked about again.
- A film found while it is still being copied into your library now waits in the queue until the copy is finished. If the copy paused for a few seconds, the film was cut short at that point and shown as successful; AC3 Forge did the same.
