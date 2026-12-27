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

## Added

- **Remove Undefined Audio** and **Remove Undefined Subtitles**, in **Settings → Library & Processing**, remove the tracks with no language from a file that has a language you keep, or only from one that has every language you keep. Both are off to begin with. After turning one on, press **Re-check Scanned Files** for the files already in your library.

## Fixed

- An FLV whose conversion to MP4 removed a track got a Recycle Bin entry that could never be reverted, and later jobs on the same file could not be reverted either. It gets no entry now, and later jobs get their own. An entry already in your Recycle Bin says why it cannot be used, and the next job that changes the file's tracks replaces it. With **Fail Jobs That Cannot Be Reverted** on, such an FLV is now left as it was.
- An AVI with H.264 or HEVC video was converted to MP4 with its frames at the wrong times: out of order where the video has B-frames, as most does, and one frame late against the sound where it has none. An AVI with B-frames now stays AVI, and the others are converted correctly. A WMV whose video has B-frames came out of order as well, where its sound let it be converted, and now stays WMV. An MP4 already made from one of these is not corrected by itself. If it is still in your Recycle Bin, revert it, and the next scan deals with the original as above.
- Reverting an AVI or a WMV with H.264 or HEVC video failed, or was reported as done and gave back a file whose video was damaged or could not be played. The video now comes back as it was, for an entry already in your Recycle Bin too. A revert that fails now leaves its reason in the log.
- With **Prefer MP4 Container** on, a Matroska series episode or a film in a collection could be left alone over a title the MP4 can hold, when the title was both the file's own and a tag beside the show's or collection's title, or a tag in a language. Such a file is converted now, title included. One already left alone is picked up by **Force Full Rescan** in Settings, not by an ordinary scan.
