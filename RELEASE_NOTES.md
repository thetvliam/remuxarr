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

- **Add Webhook**, a button in **Settings → Integrations** for Sonarr and for Radarr, shown while each is turned on, adds the webhook that sends each import to Remuxarr as it happens. Until now it had to be set up by hand in each. Nothing is added unless a test from Sonarr or Radarr arrives here first, or if a webhook that reaches Remuxarr is already there.
- The log now says when a setting is changed, with the old value and the new one, and when the database, the queue or the dry-run previews are cleared. For API keys, passwords, tokens and the addresses of your servers and mail it says only that they changed.

## Changed

- In **Settings**, Sonarr, Radarr, Plex and email show only their switch while it is off, with a line saying what it is for. Turn one on and the rest of its settings appear, still filled in as you left them. Sonarr's and Radarr's **Container Path** settings stay in view while they are filled in, as webhooks use them whether the switch is on or not.

## Fixed

- An API key or password could end up in the container's log as you saved it, if the save failed or `REMUXARR_DEBUG` was on. With that on, it was in the log viewer too. It is left out now. If you have posted either log anywhere, look through it for yours, and replace any you find.
- With a regional entry such as en-GB in **Keep Audio Languages**, a file whose English did not say it was British, as MKVToolNix writes plain English, could lose that English and keep a German dub. It happened when the dub was the default track, or came first with no default. When none of a file's audio is in the list, such an entry now keeps the audio in its language from anywhere. A Matroska that kept both is put right by **Re-check Scanned Files**. English that was removed comes back only by reverting the file, if its entry is still in the Recycle Bin.
- If Sonarr's or Radarr's address in **Settings → Integrations** redirects, such as from http to https, or leaves out their **URL Base**, they were never told that a job had changed a file, and a converted file stayed listed under its old name. **Test Connection** succeeded all the same. They are told now.
- **AC3 Forge** no longer offers an AVI. FFmpeg cannot copy AAC sound from one AVI into another at the right times, so in players that read files with it, such as mpv, the sound of a file it had added a track to broke up and stopped early, and undoing the add did not help. `mkvmerge -o Film.mkv Film.avi`, run in the container, writes such a file as an MKV with its sound right. A job leaves an AVI alone where it would do the same. An FLV is no longer offered either, as adding to one always failed.
- An AVI with a text subtitle (SRT or SSA) inside is now left as it is. FFmpeg can misread the start of one, so a job could save wrong pictures or sound there, and those cannot be put right. Reverting such a file always failed, and the Recycle Bin now says so. In one that stayed AVI, a job also spoiled AAC sound and left DTS ahead of the picture, which the command above puts right. The README's conversion section says how to have such a file processed.
- An MP4 with closed captions (CEA-608) as a track of their own, as some films from iTunes have, is now left as it is. FFmpeg cannot write such a track into an MP4, so every job on one failed, and so did **AC3 Forge**, which no longer offers it. The same goes for an MP4 with ProRes, H.263 or AMR inside. Captions in a language you do not keep are still removed, which cannot be reverted.
