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

- The lines a job writes to the log now name it, FFmpeg's own error among them. Clicking a job's name in the log viewer, or searching for it, shows what it did from start to finish, dry runs included; before, many of its lines were left out. A line about an AC3 Forge job no longer turns up under the queue job with the same number.
- Subtitles extracted from Latin American Spanish and Simplified or Traditional Chinese tracks now say so in their file name: `Movie.es-419.srt`, `Movie.zh-Hans.srt` and `Movie.zh-Hant.srt`, where they were `Movie.es.srt` and `Movie.zh.srt`. Files already extracted keep their names. An existing `Movie.es.srt` is left beside the new file, even with **Existing Subtitle Files** set to replace.
- **Primary Language**, and the language you set in Audio and Subtitle Language Review, are now picked from a list by name or code, like the two Keep lists, instead of typed as a code.

## Fixed

- The Build line at the bottom of Settings, Maintenance & Logs, has its COPY button when Remuxarr is opened at an address on your network, such as `http://192.168.1.10:9191`. It was only there on `localhost` or over HTTPS.
- A subtitle with a region in its name, such as `Movie.pt-BR.srt`, is now renamed to `Movie.por.srt` when its video is converted from MKV to MP4. It used to become `Movie.por-BR.srt`, which Jellyfin cannot read a language from.
- **Primary Language** now refuses anything that is not a language code. It used to save text such as `english` as typed, and with **Fix Undefined Subtitle Language Tags** on Always fix, an untagged subtitle was then removed instead of tagged. If yours holds something other than a code such as `eng`, change it: one already saved stays until you do.
