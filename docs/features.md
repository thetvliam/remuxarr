# Features in detail

What each feature does, and the setting behind it. The short list is in the [README](../README.md#features).

**On this page:** [Tracks and languages](#tracks-and-languages) · [Subtitles](#subtitles) · [Playback](#playback) · [Downloads, Sonarr, Radarr and Plex](#downloads-sonarr-radarr-and-plex) · [Safe with your files](#safe-with-your-files) · [What is left alone](#what-is-left-alone) · [Day to day](#day-to-day)

## Tracks and languages

These settings are in **Settings → Library & Processing → Audio / Subtitles / Metadata**.

### Languages you keep

Audio and subtitle tracks in any other language are removed, by stream copy: nothing is transcoded to do it.

- **Regions.** `spa` keeps all Spanish, `es-419` only Latin American Spanish. Only a Matroska file can record a region, and a track whose file records none is matched by its language alone.
- **When no audio matches,** an entry with a region keeps its language from anywhere: `en-GB` then keeps American English rather than only a German dub.
- **Never left silent.** Remuxarr never removes a file's last audio track. If every one is in another language, the one marked default stays, or the first if none is. The file is then listed in Audio Language Review, in case its tag is wrong.

Settings: **Keep Audio Languages** and **Keep Subtitle Languages**, both English by default, and **Always Keep Default Audio Track**, on by default.

### Original language audio

Optionally keeps the audio a film or series was made in, as Sonarr or Radarr records it, alongside the languages you keep or instead of them. It needs Sonarr or Radarr connected.

Setting: **Original Language Audio**, off by default.

### Tracks with no language

A track with no language (`und`) is kept, as it may be the only one worth having. You can have it removed from a file that has a language you keep, or only from one that has every language you keep. A commentary or a forced subtitle does not count as a language being there.

Settings: **Remove Undefined Audio** and **Remove Undefined Subtitles**, both off by default.

### Fixing language tags

A track with no language can be given one, be put to you as a question, or be left as it is. Audio and subtitles are set separately, so audio can be tagged automatically while you are asked about subtitles, or the reverse.

- **Always fix** gives a track your Primary Language when it is the file's only untagged one of its kind. Audio is tagged only if the film or series was made in that language, or its original language is not known. Whatever is left is put to you.
- **Always ask** puts every untagged track to you.
- **Always leave** does nothing.

Settings: **Fix Undefined Audio Language Tags** and **Fix Undefined Subtitle Language Tags**, both set to Always leave by default, and **Primary Language**, English by default.

### Language Review

The Review page has two lists, Audio Language Review and Subtitle Language Review. They hold the untagged tracks that were put to you. The audio list also has files with no audio in your languages, as their tag may simply be wrong, which is common with some release groups. The files are already processed and play as they are, so answering is optional.

- Search for a name, then set the right language on every matching track at once, or confirm that the tag is correct.
- Your answers wait beside their tracks until you press **Apply**, which carries out the audio and the subtitle ones together. A whole backlog can be answered first, and a file with several untagged tracks is processed once.
- A track you name in a language you don't keep is then removed, as one tagged that way would be. **Always Keep Forced Subtitles** still keeps a forced one.
- A subtitle already extracted to a file beside the video is deleted when you name it in a language you don't keep. With **Keep Removed Tracks** on, a revert brings the track back inside the video. A file you have changed since its job wrote it is renamed instead.
- If you change what you keep later, the next **Re-check Scanned Files** applies it to tracks you have already named.

## Subtitles

These settings are in **Settings → Library & Processing → Subtitles**.

### Saved as SRT files

Each text subtitle you keep is taken out of the video and saved beside it, as `Movie.en.srt`.

- **A file already there,** from Bazarr say, is not overwritten: the extracted one becomes `Movie.2.en.srt`. You can have it replace the other instead, or take the name and move the other aside.
- **Regions in the name.** Latin American Spanish and Simplified or Traditional Chinese are named as such when the file says so: `Movie.es-419.srt`, `Movie.zh-Hans.srt`, `Movie.zh-Hant.srt`. Other regions are left out, as Jellyfin, Sonarr or Radarr would lose the language.
- **Unless the video's name gets in the way.** If it contains the region's letters, as `Enchanted` holds `hant`, the region is left out as well, because Sonarr and Radarr would misread it.

Settings: **Extract Subtitles to External SRT**, on by default, and **Existing Subtitle Files**.

### Forced subtitles

A forced subtitle is kept whatever its language.

Setting: **Always Keep Forced Subtitles**, on by default.

### Image-based and styled subtitles

Two kinds can't become an SRT without losing something you may want. You are asked about them, unless you choose one answer for all of them in the settings.

- **Image-based ones** (PGS, VobSub, DVB) are pictures, not text. They can stay in the video or be removed.
- **Styled ones that use fonts inside the file** (ASS) would lose their look and their place on the screen. They can stay as they are, which keeps the file Matroska, or be saved as plain SRT.

Styled subtitles in a file with no fonts are saved as SRT like any other, which flattens their styling.

A file with such a question waits on the Review page, and is listed in the queue as well, marked REVIEW. Files with the same tracks in the same folder share one card, so one answer can settle them all.

Settings: **Image-Based Subtitle Handling** and **Embedded Font Handling**, both set to Always ask by default.

## Playback

These settings are in **Settings → Library & Processing → Library**.

### MP4 for direct play

An MKV, AVI, TS, M2TS or FLV file is repackaged as MP4 when the video, the audio and everything else kept already fit, so nothing has to be re-encoded. Otherwise the file stays in its container, and unwanted tracks still go.

[Converting to MP4](mp4-conversion.md) has the details: what fits, what an MP4 keeps and loses, and the files that are never converted.

Settings: **Prefer MP4 Container**, on by default, and **Convert Dolby Vision Files to MP4**, off by default.

### Cover art

The cover image embedded in a video file is removed. Some players transcode a file that has one instead of playing it directly (Plex on Fire TV was reported to), and most media servers fetch their own artwork.

- A cover that another tool turned into a second video track goes too.
- Fonts and other attachments stay, and so does the cover of a file with no video.

Setting: **Remove Cover Art**, on by default. Turn it off if you use embedded covers.

### Fast start

An MP4's index goes at the front of the file, so that a player can start before the whole file has arrived. An MP4 that has it at the end is rewritten for that alone.

Setting: **Add Fast Start to MP4 Files**, on by default.

### AC3 Forge

Older AV receivers need AC3 to get 5.1 sound over an optical cable. AC3 Forge adds an AC3 5.1 track made from a file's AAC 5.1 one, which stays. It works only on files you pick, never automatically, and can be undone. It is the one thing in Remuxarr that encodes.

It is not offered for:

- an AVI, as FFmpeg cannot copy AAC sound from one AVI into another at the right times;
- an FLV, as Remuxarr cannot write one;
- an MP4 or TS with a track FFmpeg cannot write into one, such as closed captions (CEA-608) or a Blu-ray's PGS subtitles;
- an encrypted file;
- a phone's or a camera's own recording.

An MKV made from an AVI, whose B-frames FFmpeg cannot time, is refused when you pick it, with the reason.

Dolby Vision is kept, as in a job. Video labelled `dvhe` comes out labelled `dvh1`, and stays so after an undo, as FFmpeg cannot write `dvhe`.

## Downloads, Sonarr, Radarr and Plex

### Sonarr and Radarr

Remuxarr reacts to imports and upgrades by webhook, and can add that webhook in each for you. It translates paths between how Sonarr and Radarr see your files and how it sees them itself, and can have them rescan a film or series after each job. [Connecting Sonarr and Radarr](sonarr-and-radarr.md) has the steps.

Settings: **Enable Sonarr Integration** and **Enable Radarr Integration**, both off by default, in **Settings → Integrations**.

### Hard links

[Hard links and seeding](../README.md#hard-links-and-seeding) in the README says what processing does to a hard-linked file, and how to have one wait. The finer points:

- On an ordinary Linux disk the held files themselves are watched, so Downloads Folders can stay empty.
- The folders you list there are watched only while something is held, along with the folders inside them. None of your files is read on a timer.
- If a folder cannot be watched, the log says why.
- A link made while a job is already running is not noticed.

Settings: **Hold Hard-Linked Files**, off by default, and **Downloads Folders**, in **Settings → Library & Processing → Library**.

### Files still being copied

A file found while it is still being copied into the library stays in the queue until the copy is over, and the others go ahead. AC3 Forge does not add to such a file.

- One that does not say how long it is, such as a TS or an AVI, is processed once it has been left alone for 30 seconds.
- One whose copy broke off is processed once it has been left alone for 10 minutes.

### Plex

The library sections a job affects are refreshed after it. Remuxarr has to know where Plex sees each of your library paths for that, and skips a path with no mapping.

A separate, opt-in backlog can also check Plex's own metadata, and have Plex analyse the rare files its own maintenance misses. Most installs won't need that one. It has a section of its own, **Settings → Integrations → Plex Analyze Backlog**, which shows once Plex is on and says why.

Settings: **Enable Plex Notifications** and **Enable Analyze Backlog**, both off by default, and **Plex Path Mappings**, in **Settings → Integrations**.

## Safe with your files

### Nothing is re-encoded

Not video, not audio, under any setting. Every track is copied as it is. The one thing that encodes is AC3 Forge, which adds a track and leaves the others alone.

### Dry run

Every planned action across your whole library is shown before anything real is touched. It is on for a fresh install: see [First-time configuration](../README.md#first-time-configuration). AC3 Forge and reverting are not covered: you start those yourself, and they change the file with this on too.

Setting: **Dry Run Mode**, on by default, in **Settings → Worker**.

### Checked before replacing

A processed file is compared with the original before it takes its place. The original is kept, and History says why, when:

- one of the file's own tags would be lost, beyond any you chose to drop;
- what marks its video as Dolby Vision would be lost;
- it lacks a track it should hold;
- part of the original could not be read, as on a failing disk.

AC3 Forge is checked the same way.

### The file's own tags

A blank tag is not counted as lost, and neither is a change to a tag's line breaks alone, as putting tags back with MKVToolNix turns Windows ones into plain ones.

**A file that would become an MP4.** FFmpeg cannot write some tags into one, such as an IMDB ID in a Matroska, or the second of two genres, as it writes one value for a name. They are found before any job runs, and you choose what happens: the file is left as it is, converted without them, or kept in its container with its unwanted tracks still removed.

**A file that is an MP4 already** keeps its own tags byte for byte. Those FFmpeg cannot write, such as an iTunes-tagged MP4's content rating and cast, a second genre or an episode number above 255, are put back once it has written the file, after a job, an AC3 Forge run or a revert.

**An MP4 whose tags cannot be put back** is always left as it is. That is one with:

- tags stored another way (QuickTime metadata keys);
- iTunes's record of the samples to skip in its audio (`iTunSMPB`);
- more than 100,000 bytes of tags.

An MP4 that would lose the date it says it was made is left as it is too.

Setting: **Tags an MP4 Can't Hold**, which leaves the file as it is by default, in **Settings → Library & Processing → Library**.

### What only a Matroska holds

FFmpeg drops some of what a Matroska file can hold when it writes one:

- a language's region (es-419 and es-ES both become plain Spanish);
- chapter editions after the first, nested chapters, and a chapter's names in other languages;
- tags above or below the film's own level, and all but the last of a tag given more than once (two genres);
- the file's own title, where a tag gives another.

When a file holds any of these and the job keeps them, MKVToolNix's mkvmerge writes the file instead. It keeps them, and the date the file says it was made is put back.

**When mkvmerge can't be used.** It would change some files in other ways, such as one with a track tagged `fra`, which it writes as `fre`, or with a subtitle that is not UTF-8. Those stay with FFmpeg, and so does a job where anything in mkvmerge's output is unexpected. MKVToolNix's mkvpropedit then puts all of these back.

**AC3 Forge** always writes with FFmpeg and puts them back the same way, after an add and after an undo. The new AC3 track gets the region of the track it was made from.

**When they can't be put back,** such as without MKVToolNix, the file is written as FFmpeg leaves it. One whose chapters set the order it plays in is left as it was instead.

### Owner and permissions

What a job, a revert or AC3 Forge writes keeps the owner, group and permissions of the file it came from. A subtitle extracted beside a file takes the file's, so a program running as that user, such as Plex or Sonarr, can still change it.

Giving a file to its owner needs root, which the image runs as unless `PUID` and `PGID` are set. Run as another user, through them or `--user`, Remuxarr still keeps the permissions, but a file that belonged to someone else then belongs to that user, and the log says so. [Running as another user](docker.md#running-as-another-user) says how to switch.

### Revert to original

The audio and subtitle tracks a job removed are kept, and so is what it changed of the rest. A processed file can then be put back with the tracks it had, their languages, titles and flags, in its original container. It needs a volume mounted: see [Reverting a processed file](reverting.md), which also has the limits.

Settings: **Keep Removed Tracks**, off by default, **Keep For (Days)**, **Maximum Size (GB)** and **Fail Jobs That Cannot Be Reverted**, off by default, in **Settings → Recycle Bin**.

## What is left alone

### Phone and camera recordings

Remuxarr is for downloaded films and series. A video from a phone or a camera is skipped whatever the settings, with the reason in History, as processing it would cost it what a download does not have, such as an iPhone video's metadata tracks or a phone's device tag.

An MP4, M4V or MOV file counts as a recording when it has:

- a data track of the kind cameras write;
- a GPS location;
- a device tag;
- a camera's file brand, which every QuickTime `.mov` has.

A recording with none of these, such as one an editor or a messaging app has rewritten, looks like any download and is processed like one.

### Trailers and other extras

Trailers, featurettes and other extras named the way Plex or Jellyfin expect are skipped, and so are Plex's optimised versions.

Setting: **Skip Trailers and Extras**, on by default, in **Settings → Library & Processing → Library**.

### Anything you exclude

Your own patterns keep Remuxarr away from any other folder or file. One without a slash matches a name anywhere in your libraries (`Anime`, `*-sample.mkv`), and one with a slash is a path from the library folder (`Movies/4K`). Always Include brings back any file they or the rule for extras catch that you do want processed.

Settings: **Exclude Patterns** and **Always Include**, in **Settings → Library & Processing → Library**.

### Files FFmpeg could not write back

Some files are left as they are because a job would harm them, such as an AVI with a text subtitle inside, or a Blu-ray's TS with PGS subtitles that would stay a TS. [Converting to MP4](mp4-conversion.md#files-left-as-they-are) lists them, and says how to have one processed. History gives the reason for each file.

## Day to day

### Scans

The first time a scan meets a file, it reads its tracks, languages and tags. Later scans compare only its size and date, and read it again when either has changed. There is more under **Settings → Maintenance & Logs**:

- **Scheduled Scans** run at the times you choose.
- **Re-check Scanned Files** applies changed settings to the files already scanned. Without it, a change reaches only files waiting in the queue and any scanned from then on.
- **Force Full Rescan** reads every file again, changed or not.
- **Manual Cleanup** removes the records of files that are gone, as each scan does too by default. **Orphaned Files** removes those of a library path you have since taken out.

Setting: **Media Library Paths**, in **Settings → Library & Processing → Library**.

### The queue

Files are processed as they are queued, one at a time unless you allow more.

- A waiting file can be moved to the top of the queue.
- A waiting file shows the plan it was queued with. When its turn comes, the plan is made again, with your settings as they are then, and the job says what it really does.
- The queue can be paused, and a running job aborted, which pauses the queue as well.
- A failed job can be tried again from History.
- A job still running after two hours is stopped, in case it hangs. You can change that limit.

Settings: **Concurrent Jobs**, **Auto-Start Processing**, on by default, and **Job Timeout (minutes)**, in **Settings → Worker**.

### Email

An email is sent when a job fails. After five failures in a row, or however many you set, one combined warning goes out instead, and the emails stop until a job succeeds. A bad setting then doesn't flood your inbox.

Settings: **Enable Email Notifications**, off by default, and **Consecutive Failure Threshold**, in **Settings → Notifications**.

### The log

The log is shown live in **Settings → Maintenance & Logs**, where it can be searched, filtered to warnings and errors, and downloaded.

### Backup and restore

Both are in **Settings → Backup & Danger Zone**.

- **Your settings** can be saved to a file and loaded again.
- **The whole database** can be saved and loaded as well: settings, scanned files, queue and history. Loading one replaces the database you have once you restart the container. The one it replaces is kept beside it.

Either file holds your API keys, your Plex token and your email password, unless you turn **Include connection secrets** off before you save it.

### Themes

**Settings → Appearance** has light and dark themes. The choice is kept in your browser.
