# Reverting a processed file

How a file is put back the way it was, what that costs, and where it falls short. The short version is in the [README](../README.md#reverting-a-processed-file).

**On this page:** [Turn it on](#turn-it-on) · [What is kept](#what-is-kept) · [Revert a file](#revert-a-file) · [When it refuses](#when-it-refuses) · [Renamed files](#renamed-files) · [Extracted subtitle files](#extracted-subtitle-files) · [What can't be reverted](#what-cant-be-reverted) · [What comes back differently](#what-comes-back-differently)

## Turn it on

It is off by default. Mount the `/recycle` volume, as in the [compose example](../README.md#docker-compose), then turn on **Keep Removed Tracks** in **Settings → Recycle Bin**. The volume alone does not turn it on.

It is for the time when you are still working out what your language and subtitle rules should be, which is exactly when a rule turns out to be wrong on a few hundred files. It is not meant as a permanent archive, and its limits are set accordingly.

Treat a revert point as a convenience rather than a backup. Nothing it does is destructive on its own, as it only ever adds a copy of what a job removed, but do not rely on it as your only route back.

## What is kept

Only the tracks a job removed, never the video. A job that drops three foreign-language audio tracks and twenty subtitles stores those and nothing else. That costs a fraction of the file, not a second copy.

A job that removes nothing stores nothing. It still gets a revert point when it changed something that reverting can undo:

- a conversion to another container;
- a language, a title, or a default or forced flag it gave a track.

Moving an MP4's index to the front for streaming does not count.

**For how long.** Tracks are kept for 7 days, and up to 20GB in all, by default. Both limits apply, whichever is reached first, and 0 turns one off. **Clear Database** in **Settings → Backup & Danger Zone** empties the recycle bin too.

Settings: **Keep Removed Tracks**, off by default, **Keep For (Days)** and **Maximum Size (GB)**, in **Settings → Recycle Bin**.

## Revert a file

Each entry in **Settings → Recycle Bin** puts its file back as it was, with:

- every track, in the original order;
- the original language tags, titles, default and forced flags, and attachments;
- the original container and file extension, if the job converted it.

An AC3 track added with AC3 Forge after processing is not part of the original, so reverting removes it.

**The file goes back to your rules.** The next scan looks at it afresh. If the rule that changed it still applies, that scan processes it again, and with scheduled scans on that can happen overnight. Change the rule first, or turn on dry run, before you revert.

**Your answers for it are forgotten.** That is every answer you gave in manual review and Language Review, Confirm Correct included, so the next scan asks each question again.

## When it refuses

A revert point records the file as the job left it. If something else has written to the file since, such as Sonarr upgrading the episode, the stored tracks belong to a different release. Putting them in would give a file that plays and is quietly wrong. Such an entry stays listed with the reason, so you can discard it, but does not offer to revert.

**Another file has the name.** A revert will not overwrite one. If a file already has the name it would write, the entry says so and does not offer to revert.

**A new date alone is no reason.** Sonarr and Radarr set a file's date to its air or release date when they scan it, if **Change File Date** is on in their Media Management settings. They scan at a refresh, and after each Remuxarr job if it is connected to them. When only the date differs, a sample of the file's content is checked, so those entries keep working.

An entry from before this check existed gets it once the Recycle Bin has been opened while the file's date was still the job's. One already refused stays refused.

## Renamed files

**By Sonarr or Radarr.** If the webhook has **On Rename** ticked ([how to add it](sonarr-and-radarr.md)), the entry stays with the file. The webhook says which old name became which new one, so the file keeps its record, revert point, history and review answers.

**By anything else.** From the outside a rename looks the same as a deletion, so Remuxarr loses track of which file the entry belongs to. The entry is not thrown away: it moves to **Unmatched**, and can be matched back.

A renamed file is identical, so it is found by its size and date rather than guessed at. If Sonarr or Radarr has changed its date since, it is found by its content. Reverting it then keeps its new name and folder.

## Extracted subtitle files

The subtitle files a job made are removed when you revert, since their content goes back inside the video. One you have edited since is left alone, and so is any file the job did not make.

**A file that was already there,** from Bazarr say, or that arrives while the job runs, is not overwritten in the first place. The extracted one is saved under the next free number, such as `Movie.2.en.srt`. **Existing Subtitle Files** can change that:

- **Replace** has the extracted one overwrite it, which a revert cannot undo.
- **Embedded first** gives the extracted one the name, and moves the existing file to the next free number. A revert leaves it there. If the revert changes the video's extension, it gets the other form of its language code: [why](sonarr-and-radarr.md#subtitle-files-and-new-names).

**Setting its language** in Subtitle Language Review renames an extracted subtitle by the same rule, if you keep that language. Such a rename never replaces a file. Under Replace it takes the next free number too, as the name can belong to another subtitle from the same video.

## What can't be reverted

These get no Recycle Bin entry:

- **A file converted from FLV,** as Remuxarr does not write FLV.
- **A job that removes closed captions (CEA-608) from an MP4,** as FFmpeg cannot write them back into one.
- **A job that removes PGS subtitles or LPCM sound from a TS or M2TS,** for the same reason.

With **Fail Jobs That Cannot Be Reverted** on, an FLV that would lose a track fails instead and is left as it was. So does one of the other two.

Setting: **Fail Jobs That Cannot Be Reverted**, off by default, in **Settings → Recycle Bin**.

## What comes back differently

A reverted file is written anew, so it is not the original byte for byte. How it is written can differ, such as the program it names as its writer.

### In an MP4

- A timecode track comes back as the last one.
- Dolby Vision video labelled `dvhe` comes back labelled `dvh1`, the other name for the same kind of stream, as FFmpeg cannot write `dvhe`.
- One whose chapters are only Nero's `chpl` atom has gained a QuickTime chapter track. FFmpeg writes chapters in both forms, and has no option to leave the track out, so a job or an AC3 Forge run adds it. A revert or an undo keeps it.

### In a Matroska

- Cover art comes back as the attachment it was, but after the file's other attachments. A cover that came before a font now follows it, which makes no difference to playback.
- If the file was converted to MP4, an MP3 or Opus track that marked padding to leave out at its end now plays it, as the MP4 had already lost the mark. It was 9 and 14 ms in the two measured.
- An Xvid or DivX film that MKVToolNix had put there from an AVI now records when each frame is shown, which it did not. The video itself is the same.

### What MKVToolNix puts back

A revert writes the file with FFmpeg, which changes or drops some of what a Matroska holds. MKVToolNix's mkvpropedit then writes it back:

- each track's region or script (en-GB, es-419);
- every chapter edition, nested chapters, and a chapter's language and its names in other languages;
- tags at every level, and the tracks' and attachments' IDs that tags point at;
- the file's title;
- the start-up samples an audio track says to skip (its encoder delay), which going through an MP4 loses.

**An older revert point may not have recorded them.** One made by an earlier release may hold none of these, or all but the encoder delay. A player then plays the start-up samples before the first frame: 23 ms of them for FFmpeg's AAC at 44.1 kHz, and 6 ms for its AC-3 and E-AC-3. The rest of the track is exactly where it was.

**Nor are they put back** in a file whose tracks mkvmerge numbers differently from ffprobe, as an ID could land on the wrong track.
