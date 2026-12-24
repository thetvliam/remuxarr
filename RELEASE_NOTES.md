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

- Language answers on the Review page now wait until you press Apply. SET LANGUAGE and CONFIRM CORRECT used to act at once, one language at a time; now they mark the tracks, and one Apply carries out every answer in both language lists, so a file with several untagged tracks is processed once.
- Leaving the Review page with something you have not applied, a language answer or a choice on a subtitle card, now asks first, as Settings does. Those choices used to be dropped without a word.
- With Prefer MP4 Container on, a Matroska whose chapters set the order it plays in (ordered chapters, as when one file holds two cuts of a film) now stays Matroska. It used to become an MP4, which plays straight through from start to end. A file already converted can be reverted if it has a revert point.

## Fixed

- Setting languages for many files at once no longer stops partway when one of them is settled elsewhere meanwhile, in another tab for instance. The files after it used to be left undone, with an error.
- A job on a Matroska with titles on its chapter editions, as a film holding two named cuts can have, no longer fails saying it would lose tags. It depended on which program had made the file.
- A job or an AC3 Forge add on a Matroska no longer fails over a tag it keeps. Some files mark a tag in a language, such as an English title, as the default one, and Remuxarr took the mark going for the tag going. An AC3 Forge add no longer fails over a comment with Windows line breaks or a blank tag either.
- Scans leave a file alone when its job failed for either reason, so press Retry on it in History. An AC3 Forge add can be queued again.
- Reverting a Matroska that was converted to MP4 no longer leaves a few milliseconds of encoder padding at the start of its audio (23 ms for some AAC). It needs a revert point made from this version on.
- Reverting a file that AC3 Forge has added a track to no longer gives back the wrong audio. An AC3 5.1 track a job had removed, such as one in another language, came back as a copy of the track Forge made, and the stored original was deleted. A revert point where this has already happened is not repaired.
- Matching a renamed file to its entry under Unmatched in the Recycle Bin no longer fails saying the two do not belong together. It did when the job had removed a track of the same kind as one it gave a language, or one that ran longer than the rest. An entry refused for this can be matched now.
- With Prefer MP4 Container on, a Matroska is no longer left alone over tags an MP4 can hold: the comment and encoder MKVToolNix 76 and later writes when it is given an MP4, and a title or comment given in one language. An empty tag no longer holds one back either. A file already left alone for this is picked up by Force Full Rescan in Settings, not by an ordinary scan.
- A Matroska that FFmpeg has to write, as when a track you keep is tagged `fra` or `deu`, no longer loses its regional languages, extra chapter editions and tags in a job.
