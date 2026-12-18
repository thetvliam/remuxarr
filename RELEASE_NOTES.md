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

- **Hold Hard-Linked Files**, in Settings, Library. Processing a file that is hard-linked to a download still seeding breaks the link, and the two copies then take their space twice. With this on, such a file stays in the queue, marked HELD, and is processed once the other link is gone. A scan finds that out; to have it noticed within seconds, map your downloads folder into the container and add it to **Downloads Folders**. On Unraid a container you already have does not gain that path by itself: edit it and add the path by hand. AC3 Forge will not add a track to it until then either. It is off unless you turn it on.

## Changed

- The log, in Settings and in `docker logs`, no longer has the two debugging lines Remuxarr wrote for every file it looked at and every FFmpeg command it built. The log viewer shows a set number of lines, so it now goes back further. `REMUXARR_DEBUG=true` still writes them to `docker logs`.
- The log viewer is easier to read. On a phone, the time, level and source are above the message instead of squeezing it into a narrow column. Each day has a heading, anything after a message's first line (an FFmpeg command, the details of an error) folds away behind a button, a file's name stands out from its folder, and the time and source are no longer faint.
- The log viewer can be searched, and clicking a job's name in it shows that job's lines. COPY and DOWNLOAD take the lines listed, dated, ready for a bug report. The level buttons show how many lines each has, LIVE says whether the log is following and up to date, and CLEAR asks for a second click. FULL SCREEN gives the log the whole window, with a filter by source, the text size and line wrapping; Esc or Back leaves it, where you were reading. The INFO button is gone, as it showed the same lines as ALL.

## Fixed

- The log viewer no longer slides the text up under you while you are scrolled up reading: the line you are on stays where it is as new ones arrive, and text you have selected stays selected. It also shows all 500 lines Remuxarr keeps, where it showed the last 200.
