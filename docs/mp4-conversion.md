# Converting to MP4

Which files become an MP4, what it keeps and loses, and which files are left as they are. The short version is in the [README](../README.md#what-a-conversion-to-mp4-keeps-and-loses).

**On this page:** [What is converted](#what-is-converted) · [What the MP4 keeps](#what-the-mp4-keeps) · [What it loses](#what-it-loses) · [Files that keep their container](#files-that-keep-their-container) · [Files left as they are](#files-left-as-they-are) · [An MP4 that stutters](#an-mp4-that-stutters) · [An MP4 that has lost its start](#an-mp4-that-has-lost-its-start)

## What is converted

A file becomes an MP4 when everything you keep in it already fits one. Nothing is transcoded to make it fit.

- **Video:** H.264, HEVC, MPEG-4 (such as Xvid and DivX), MPEG-2 or MJPEG.
- **Audio:** AAC, AC3, E-AC3, MP3, ALAC or Opus.
- **Subtitles:** none left inside. Text ones are saved as SRT files first. One that stays in the video, such as a PGS track you keep, keeps the file in its container.

Anything else keeps a file in its container too, such as AV1 video, or DTS, TrueHD or FLAC audio. Tracks you don't want are still removed from it.

Settings: **Prefer MP4 Container**, on by default, and **Convert Dolby Vision Files to MP4**, off by default, in **Settings → Library & Processing → Library**.

## What the MP4 keeps

- **The tracks you keep,** in their order.
- **Which audio track is the default,** as the one the MP4 enables. VLC starts on that track. Plex ignores the default in a Matroska and an MP4 alike, and usually starts on the first audio track.
- **A Matroska's show, season, episode, title and release date,** as the MP4's own. FFmpeg alone drops them, and writes the season as the track number.
- **Any other tag an MP4 has a place for,** such as a comment. That includes one the Matroska gives a level, as MKVToolNix does with the comment of an MP4 it is given, or a language, which the MP4 does not record.
- **Chapters,** as one flat list. A chapter named in several languages takes the name in the first language you keep.
- **What marks the video as Dolby Vision,** if you have such files converted. Profile 5, which has no HDR10 picture to fall back on, is written as `dvh1`, the form Apple asks for.

## What it loses

An MP4 can't hold these parts of a Matroska, or FFmpeg can't write them into one:

- fonts;
- chapter editions after the first, nested chapters, and a chapter's names in other languages;
- tags above or below the film's own level;
- the region or script of a track's language, so an en-GB track becomes plain English.

**An entry with a region still keeps that track.** The next time the MP4 is scanned, en-GB in your list matches it by its language, as it does any track whose file records no region.

**A revert gives all of these back,** fonts included, with **Keep Removed Tracks** on. The conversion gets a revert point even if it removed no track. See [Reverting a processed file](reverting.md).

**Some of a file's own tags don't fit either,** such as an IMDB ID. A file with one is left as it is unless you choose otherwise: see [The file's own tags](features.md#the-files-own-tags).

## Files that keep their container

These stay in their container even when every track would fit an MP4. Tracks you don't want are still removed from them, unless they are among the files in the next section.

- **Dolby Vision video,** unless **Convert Dolby Vision Files to MP4** is on. Whether a player shows Dolby Vision from an MP4 depends on the player.
- **A Matroska whose chapters set the order it plays in.** Ordered chapters let one file hold two cuts of a film, or an episode play an opening kept in a file of its own. An MP4 plays straight through, whatever its chapters say.
- **An AVI with H.264 or HEVC video that has B-frames.** An AVI does not record when each frame is shown, and FFmpeg can't work it out for these.
- **An AVI with Xvid or DivX video that stores its B-frames packed.** Its frames can't be timed correctly in an MP4 without altering the video.
- **A WMV whose video has B-frames.** FFmpeg can't tell from a WMV when each frame is shown.

## Files left as they are

Nothing at all is done to these, as a job would spoil them or lose part of them. Where one would otherwise have run, History says why it did not.

- **An AVI with a text subtitle (SRT or SSA) inside.** FFmpeg can misread the start of such a film, and can't write the subtitle back.
- **An AVI that would stay an AVI, with AAC, DTS, FLAC or Vorbis sound.** FFmpeg can't copy these from one AVI into another at the right times.
- **An MKV made from an AVI, whose B-frames FFmpeg can't time.** MKVToolNix can store a film the way the AVI did, without recording when each frame is shown. FFmpeg works that out for most Xvid and DivX, but not for packed B-frames, nor for H.264 or HEVC.
- **A TS or M2TS that would stay one, with Dolby Vision video, or with PGS subtitles or LPCM sound from a Blu-ray.** FFmpeg can't write any of them into a TS.
- **A TS or M2TS that holds a Blu-ray's PGS subtitles or LPCM sound without a label.** Versions up to v2.2.6 could leave them so when a job wrote the file. They are still inside, but nothing says what they are, so a job would remove them for good. Remuxarr finds them by their contents, and can't label them again. A film that has already lost them is not found.
- **An MP4 with a track FFmpeg can't write into one,** such as the closed captions (CEA-608) some films from iTunes have as a track of their own.
- **An encrypted file,** such as a streaming download that was never decrypted, or a film with iTunes' copy protection. FFmpeg would copy its picture and sound as they are and leave out what its key needs to open them, so it would play nowhere. One encrypted track is enough. Not found is a WMV with Microsoft's protection, or an MKV that does not say which key it needs.
- **An FLV that can't become an MP4.** Remuxarr can't write an FLV.

In a TS or an MP4, a track FFmpeg can't write counts only if you keep it. One in a language you don't keep is removed, and the rest of the file is processed. An encrypted track always counts, and so does a Blu-ray's track without a label: the whole file is left as it is, whatever languages you keep.

Other files are left alone on purpose, such as a phone's own recordings: see [What is left alone](features.md#what-is-left-alone).

### To have one processed

The commands here run in the container, in the film's folder. Check that the new file plays before you delete the old one.

**An AVI with a text subtitle.** The first command takes the subtitle out, and the second writes the rest as an MKV:

```bash
ffmpeg -i Film.avi Film.srt
mkvmerge -o Film.mkv Film.avi
```

**A TS or M2TS with PGS subtitles.** Answer Remove for them in review, or set **Image-Based Subtitle Handling** to remove them. That is not enough for one that keeps LPCM sound as well.

**A TS or M2TS with such tracks and no label on them.** This writes one without them, which is then processed like any other:

```bash
ffmpeg -i Film.ts -map 0 -map -0:d -c copy Fixed.ts
```

**An MKV made from an AVI, with H.264 video.** MKVToolNix can work out when each frame is shown:

```bash
mkvmerge -o Fixed.mkv Film.mkv
```

**An MKV made from an AVI, with packed B-frames.** The first command unpacks them, which changes the video but not the picture, and the second puts it back beside everything else:

```bash
ffmpeg -i Film.mkv -map 0:v -c copy -bsf:v mpeg4_unpack_bframes step.avi
mkvmerge -o Fixed.mkv step.avi -D Film.mkv
```

**An encrypted file.** Decrypt it with its key, and the next scan picks it up. One that an earlier version has already processed cannot be repaired, and a revert does not help.

## An MP4 that stutters

Earlier versions could make an MP4 whose frames are timed in the wrong order from an MKV with Xvid or DivX video that MKVToolNix had made from an AVI. The picture and the sound are all there. In the container, in the film's folder, this makes one that is timed right:

```bash
ffmpeg -i Film.mp4 -map 0:v:0 -c copy -bsf:v mpeg4_unpack_bframes step.avi
ffmpeg -fflags +genpts -i step.avi -i Film.mp4 -map 0:v -map 1:a -map '1:v:1?' -map_metadata 1 -map_chapters 1 -c copy -movflags +faststart Fixed.mp4
```

Check that `Fixed.mp4` plays, then put it in the place of the old one.

## An MP4 that has lost its start

Earlier versions could cut the start off an Xvid, DivX or MPEG-2 film that MKVToolNix had put from an AVI into an MKV, when a job made it an MP4. It could happen where the sound began later than the picture: the MP4 then starts with the first sound, and what came before is not shown. The rest is as it should be.

Remuxarr does not find such an MP4, and a revert brings back only part of what is missing. To have it all, put a new copy of the film in its place: it now keeps its start.

Where such a film stayed an MKV, all of it is there, but its chapters and SRT files can be too early. So can SRT files from other MKVs that start later than 0:00, where MKVToolNix wrote the film. A new copy gets these right too. One case is left: an MKV that starts late and has no sound track can still get its SRT files too early.
