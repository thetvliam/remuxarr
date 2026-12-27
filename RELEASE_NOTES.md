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

- An MP4 with an iTunes content rating or cast, such as sickbeard_mp4_automator writes, is no longer left alone but processed like any other, with all its tags kept. To have the ones already skipped looked at again, press **Re-check Scanned Files**. With **Remove Cover Art** on, as it is by default, their covers are removed too.

## Fixed

- **Process Now** on a dry run preview no longer just makes another preview while **Dry Run Mode** is on. The button is greyed out and says to turn Dry Run Mode off first.
- A job that keeps a file as MKV no longer loses a tag that is there more than once, such as a second genre, or replaces the file's own title with a title tag that says something else.
- An MKV converted to MP4 now keeps its own title, where a title tag that says something else, such as the show's name, used to replace it. A tag the MP4 would lose because it is there more than once, such as a second genre, now counts for **Tags an MP4 Can't Hold**, so by default such a file is left as it is.
- An MP4 no longer loses tags when a job, AC3 Forge or a revert writes it again. The second of two genres or artists went, and so did tags such as the tempo, and an episode number above 255 became another one.
