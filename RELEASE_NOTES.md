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

- A track you answer in Audio Language Review now goes by Keep Audio Languages, like a track tagged with that language: answered as a language you don't keep, it is removed (a file still never loses all its audio). Before, every answered track was kept, and nothing could remove it. Answers you have already given count too: Re-check Scanned Files queues a job for each file with an answered track outside your keep list, and, with the Recycle Bin set up, a revert point keeps what it removes. Under Always Fix, answering one of a file's two untagged tracks now has the other tagged with your Primary Language in the same job, rather than left in Review to be asked about. Subtitle Language Review answers still keep their track.
- Where a reason names the setting responsible, the setting's name is now shown as a highlighted chip, so it reads as a setting rather than as part of the sentence: a file left as it is until you turn on Prefer MP4 Container, an untagged track taken as your Primary Language, a file passed over by Exclude Patterns. A dropped track's line names Keep Audio Languages or Keep Subtitle Languages, where it used to say only "not in keep list". The chips show in History, the queue, a file's details and Excluded Files, and in the help text under each setting, the Maintenance cards and Subtitle Language Review, which now names the setting that flags its files by its real name, Fix Undefined Subtitle Language Tags. Audio Language Review's description names its settings the same way, and now says that it lists untagged audio tracks as well as wrongly tagged ones. Reasons recorded before this update keep their plain text; Re-check Scanned Files, under Maintenance & Logs, brings a skipped file's reason up to date.

## Fixed

- Show Excluded Files in Settings turns into Hide Excluded Files once the list is showing, so the list can be put away again; showing it again checks your libraries afresh. Check for Orphaned Files, under Maintenance & Logs, does the same: it reads Hide Orphaned Files once its result is showing.
- Converting a file to MP4 no longer costs it its subtitle files in Sonarr or Radarr. Their next scan sent every subtitle beside the old file to their Recycle Bin, or deleted it with no Recycle Bin set. Remuxarr now renames those files at the conversion to the other form of their language code, `Movie.en.srt` to `Movie.eng.srt`, which Sonarr and Radarr link to the new file instead, and does the same when a revert turns the file back into its original. Subtitles you have already lost are in Sonarr's or Radarr's Recycle Bin, if you have one: copy them back beside the file. README, Connecting Sonarr and Radarr, says what is not covered.

## Added

- Restore Renamed Subtitle Files, under Settings → Maintenance & Logs → Scheduled Scans, off by default: each scheduled scan puts back the names of subtitle files renamed at a conversion or a revert (above), once Sonarr or Radarr has rescanned the file. It needs Sonarr or Radarr connected under Integrations.
