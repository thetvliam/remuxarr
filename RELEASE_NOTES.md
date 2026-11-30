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

- Matroska files keep what FFmpeg drops: a job that keeps a file Matroska now writes it with MKVToolNix's mkvmerge when the file has regional languages (such as es-419 beside es-ES, which FFmpeg turned into two plain Spanish tracks), chapter editions, nested chapters, chapters named in several languages, or tags above or below the film's own level. Every other file is written by FFmpeg as before, and so is one mkvmerge would change in other ways, such as a subtitle that is not UTF-8. The image now includes MKVToolNix, which makes it roughly 80 MB larger. A revert still writes the file with FFmpeg, then writes back with MKVToolNix what FFmpeg changed (see Fixed).
- Keep Audio Languages and Keep Subtitle Languages take regional entries: es-419 keeps Latin American Spanish and drops Spain's, en-GB keeps British English, while a plain code (spa, eng) keeps every region as before. A file that records no region for a track, such as an MP4 or a Matroska written without them, has that track kept by its language, as it does not say where it is from. Regions are read from Matroska files, after a rescan.
- A Matroska converted to MP4 keeps its show, season, episode, title and release date, written as the MP4's own, and a chapter named in several languages takes the name in the first language you keep rather than the last. A file whose only tags an MP4 could not hold were these is now converted rather than left as it was. The Prefer MP4 Container setting lists what an MP4 still cannot hold.
- A job that removes no track now gets a revert point when it changed something a revert puts back: a file converted to another container, such as an MKV or an AVI made an MP4, or a track given a language. Reverting it gives the original back, in its own container with its own languages, titles and flags, and a Matroska's chapters and tags as well. Before, such a job stored nothing and could not be reverted. The point stores no tracks, so it takes no room on the recycle volume, and the Recycle Bin lists it as "no tracks stored". A Matroska made an MP4 that loses only its fonts gets a point too, which keeps the fonts, where before it got none. A file converted from FLV still cannot be reverted.

## Fixed

- A revert of an AVI that had been converted to MP4 gave its video back labelled mp4v instead of its own codec tag, such as XVID, which some players choose their decoder by. It now gets its own tag back; this needs a revert point made from this version on.
- A revert gave a Matroska file back with one edition of chapters, flattened, with one name each and no language, without its tags above or below the film's own level, with a film-level TITLE tag made the file's title, and with new IDs for every track and attachment, which tags aimed at them point by. It now writes all of these back as they were, with MKVToolNix, from what the revert point recorded; this needs a revert point made from this version on.
- A revert gave Matroska cover art back as a still-image video track, which a player could list as a second video, instead of the attachment it was. It now comes back as an attachment again, with the same name, type and image; a cover that came before another attachment comes back after it.
- A Matroska series episode converted to MP4 had its season number written as the MP4's track number.
- An entry such as pt-BR in Keep Audio or Subtitle Languages matched nothing, so every Portuguese track was dropped without a word. It now keeps Brazilian Portuguese, and an entry that is not a language code is refused with a message instead of saved.
- An FLV with captions was queued to become an MP4 under Prefer MP4 Container, and its job failed every time, as an MP4 cannot take those captions. Such a file is now left as it is, like any file keeping a subtitle an MP4 cannot hold.
- On a file Sonarr or Radarr manages with Change File Date on, a revert point stopped working minutes after the job, as their scan moved the file's date: the revert was refused as "modified since it was processed", and the next job on the file replaced the point, losing for good the tracks earlier jobs had removed. A revert point now checks the file's content when only its date has changed. Entries already refused stay refused, and can be discarded in Settings → Recycle Bin. The same goes for matching an Unmatched entry back to its file: a file renamed outside Sonarr or Radarr's On Rename after its date moved is now found as the same file, where before it was offered only as a guess to confirm. An older entry gains this only if the Recycle Bin was opened while the entry still had its file and the file's date was still the job's.
- A file whose job failed because its audio cannot be copied, or because the job would have lost the file's own tags, was queued again to fail again after Sonarr or Radarr changed its date with Change File Date, adding another failed entry to History. A scan now leaves it alone until the file's size or what Remuxarr would do with it changes, as it already did while the date stayed put. Retry in History still queues it.
