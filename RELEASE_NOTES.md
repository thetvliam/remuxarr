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

- Some TS and M2TS films that an earlier version processed still hold a Blu-ray's PGS subtitles or LPCM sound, but with no label on them, and the next job removed those for good. Such a film is now left as it is, and `docs/mp4-conversion.md` on GitHub has a command for one you want processed all the same.
- An Xvid, DivX or MPEG-2 film that MKVToolNix had put from an AVI into an MKV could lose its start when a job made it an MP4, if its sound began later than its picture. It now keeps it, and SRT files from nearly all MKVs that start late no longer come too early: `docs/mp4-conversion.md` on GitHub says more, also about films already converted.
- A waiting job or dry run whose plan changed, such as after you changed a setting, kept saying what it was first going to do, even while it ran and, for a dry run, in History. It now says what it really does once it starts; until then it shows the old plan, and what is already in History stays as it is.
- History and AC3 Forge could show wrong sizes for a film that changed while its job waited, because AC3 Forge had run on it first or an upgrade had arrived under the same name. Only the figures were wrong, and those already shown for finished jobs stay as they are.
- A job on an encrypted film, such as a streaming download that was never decrypted, left it unable to play even with its key, and AC3 Forge could do the same. Such a film is now left as it is, and History says why; one that was already processed cannot be repaired.
