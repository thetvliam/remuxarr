![Remuxarr](https://raw.githubusercontent.com/thetvliam/remuxarr/main/images_and_demo/banner_dark.png)

# Remuxarr

[![Docker Pulls](https://img.shields.io/docker/pulls/thetvliam/remuxarr?logo=docker&label=Docker%20Hub%20pulls)](https://hub.docker.com/r/thetvliam/remuxarr)
[![GHCR](https://img.shields.io/badge/ghcr.io-thetvliam%2Fremuxarr-blue?logo=github)](https://github.com/thetvliam/remuxarr/pkgs/container/remuxarr)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

A Dockerized tool for Unraid (and any Docker host) that tidies a Sonarr/Radarr library for better playback - **without ever re-encoding video.** It removes the audio and subtitle tracks you don't want, extracts text subtitles to SRT files beside the video, fixes missing or wrong language tags, and repackages MKV, AVI, TS and FLV files as MP4 for direct play when everything kept already fits, all by lossless stream copy with FFmpeg and MKVToolNix. Every planned change can be previewed, each output is checked before it replaces your file, and with Revert to Original on a processed file can be put back.

**At a glance**

- **Language rules** - keep the languages you choose, regional entries such as es-419 or en-GB included, and optionally the original-language audio Sonarr or Radarr records.
- **Direct play** - MKV, AVI, TS/M2TS and FLV files become MP4 when the video, audio and everything else kept already fit (Prefer MP4 Container, on by default). Otherwise the container stays, and unwanted tracks still go.
- **Subtitles to SRT** - kept text subtitles are extracted beside the video, on by default. An SRT already there, from Bazarr say, is not overwritten by default. Latin American Spanish and Simplified or Traditional Chinese are named as such (`Movie.es-419.srt`, `Movie.zh-Hans.srt`, `Movie.zh-Hant.srt`) when the file says so, unless the video's own name contains that region's letters (`Enchanted` holds `hant`), which makes Sonarr and Radarr misread it. Other regions are left out, as Jellyfin, Sonarr or Radarr would lose the language.
- **Matroska kept whole** - a job that keeps a file Matroska keeps a language's region, chapter editions and tags that FFmpeg would drop.
- **Checked before replacing** - an output that would lose the file's own tags, beyond any you chose to drop, or its Dolby Vision is refused, and the original kept. The same goes when part of the original could not be read, as on a failing disk, or when the output lacks a track it should hold.
- **Leaves things alone** - phone and camera recordings, extras and Plex's optimised versions are skipped, and a processed file keeps its owner and permissions.
- **Review, not guesswork** - ambiguous files wait for your decision, resolvable in bulk or by a standing policy, and Audio Language Review corrects mistagged tracks across the library.
- **Preview and undo** - dry run is on by default, and Revert to Original (off by default, needs a volume) puts a processed file back.
- **AC3 Forge** - adds an AC3 5.1 track for older receivers, made from the AAC 5.1 one, which stays. On files you pick, with an undo. It is the one thing that encodes.
- **Sonarr, Radarr and Plex** - reacts to imports and upgrades by webhook, translates paths between them, and refreshes Plex after each job.

---

## Screenshots

<table>
  <tr>
    <th width="33%">Screenshot</th>
    <th width="67%">Feature</th>
  </tr>
  <tr>
    <td width="33%">
      <a href="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_dashboard.png">
        <img src="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_dashboard.png" width="100%" alt="Dashboard showing a file mid-process with live progress, above the pending queue">
      </a>
    </td>
    <td width="67%">
      <strong>Dashboard</strong><br>
      Everything in flight and everything waiting, in one place. Files arrive
      from a library scan or straight from a Sonarr/Radarr webhook on import,
      and each job shows live progress while it runs. Dry run is on by default,
      so a fresh install shows you exactly what it <em>would</em> do to your
      library before it is allowed to do any of it.
    </td>
  </tr>
  <tr>
    <td width="33%">
      <a href="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_detail_panel.png">
        <img src="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_detail_panel.png" width="100%" alt="Detail panel listing what a job does with each of a file's tracks">
      </a>
    </td>
    <td width="67%">
      <strong>Detail Panel</strong><br>
      The whole plan for a file: each audio and subtitle track, with its codec
      and language, and whether it is copied, dropped or extracted. A change of
      container or a language tag is listed too, and it is all on screen before
      the job runs. A file left alone says why.
    </td>
  </tr>
  <tr>
    <td width="33%">
      <a href="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_review.png">
        <img src="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_review.png" width="100%" alt="Review page asking what to do with styled subtitles in files with embedded fonts">
      </a>
    </td>
    <td width="67%">
      <strong>Review</strong><br>
      Genuinely ambiguous files are held for a person rather than guessed at -
      image-based subtitles (PGS, VobSub) that cannot be converted to SRT, or
      styled subtitles that use fonts embedded in the file. Decide once and
      apply it in bulk, or set a policy so the same case resolves itself from
      then on. Tracks with no language can be asked about here too, without
      holding the file.
    </td>
  </tr>
  <tr>
    <td width="33%">
      <a href="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_forge.png">
        <img src="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_forge.png" width="100%" alt="AC3 Forge listing AAC 5.1 candidate files with convert and undo actions">
      </a>
    </td>
    <td width="67%">
      <strong>AC3 Forge</strong><br>
      The one deliberate exception to never re-encoding. Older AV receivers need
      AC3 to bitstream 5.1 over optical, so Forge finds AAC 5.1 files and adds
      an AC3 track made from the AAC, which stays, on files you pick. It is
      separate from the main pipeline, never automatic, and can be undone.
    </td>
  </tr>
  <tr>
    <td width="33%">
      <a href="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_settings.png">
        <img src="https://raw.githubusercontent.com/thetvliam/remuxarr/refs/heads/main/images_and_demo/Screenshot_settings.png" width="100%" alt="Settings page showing the library paths and what to exclude from them">
      </a>
    </td>
    <td width="67%">
      <strong>Settings</strong><br>
      Which languages to keep, what to do with subtitles, which containers to
      prefer, and how hard to work the machine. Integrations for Sonarr, Radarr
      and Plex live here, as do notifications, scheduled scans, and the recycle
      bin that lets a processed file be put back the way it was.
    </td>
  </tr>
</table>

---

[![Watch the demo video]](https://github.com/user-attachments/assets/14579abe-7f3f-4005-8a11-0a6d3c5ba7f5)

---

## Why this exists

Most media coming out of Sonarr/Radarr carries far more than you actually need - five or six audio languages, subtitle tracks for every region, sometimes a container your TV or Plex client doesn't handle as cleanly as it could. Re-encoding to "fix" this wastes CPU, time, and quality for no benefit, since the video itself was already fine.

Remuxarr only ever touches what's cheap and lossless to touch:

- **Container remuxing** - MKV, AVI, TS or FLV → MP4 when every track it keeps is already MP4-compatible, so no video re-encode is ever needed for this. What a conversion keeps and loses is below the Features list.
- **Track filtering** - drops audio/subtitle tracks outside your kept languages, using stream copy, never transcoding anything to do it.
- **Undefined tracks** - a track with no language (`und`) is kept, as it may be the only one worth having. **Remove Undefined Audio** and **Remove Undefined Subtitles**, both off by default, remove it from a file that has a language you keep, or only from one that has every language you keep (**Settings → Library & Processing → Audio / Subtitles**). A commentary, or a forced subtitle, does not count as a language being there.
- **Cover art** - removes the cover image embedded in a video file, as some players transcode a file that has one instead of playing it directly (Plex on Fire TV was reported to), and most media servers fetch their own artwork. That includes a cover another tool turned into a second video track. Turn Remove Cover Art off (it is on by default) if you use embedded covers. Fonts and other attachments stay, and so does the cover of a file with no video.
- **Original language audio** - optionally keeps the audio a film or series was made in, as Sonarr or Radarr records it, alongside your kept languages or instead of them (**Settings → Library & Processing → Audio**).
- **Metadata correction** - fixes missing (`und`) language tags, and can correct *wrong* ones too (e.g. a track mistagged in a completely different language than what's actually spoken). Audio and subtitles are controlled separately, so you can tag undefined audio automatically while holding undefined subtitles for a decision, or the reverse (**Settings → Library & Processing → Metadata**).

Nothing is ever re-encoded - not video, not audio, under any setting, for any reason. That's not a preference here - it's the entire point of the project. (If you specifically need AAC 5.1 → AC3 for an older AV receiver's bitstream passthrough, that's a deliberate, reviewable, undoable operation in AC3 Forge - never something the main pipeline does automatically to every matching file.)

This application was generated entirely using Claude. I acted as the architect, prompt engineer, and primary tester to solve a specific problem for myself, and wanted to share the functional result with the open-source community!

## Features

- **Automatic library scanning** - full probe on first sight, fast delta (size/mtime) scans afterward.
- **Leaves your own recordings alone** - a video from a phone or a camera is skipped whatever the settings, with the reason in History: Remuxarr is for downloaded films and series, and processing a recording would cost it what a download does not have, such as an iPhone video's metadata tracks or a phone's device tag. An MP4, M4V or MOV file counts as one when it has a data track of the kind cameras write, a GPS location, a device tag or a camera's file brand, which every QuickTime `.mov` has. A recording with none of these, such as one an editor or a messaging app has rewritten, looks like any download and is processed like one.
- **Keeps what only Matroska holds** - a job that keeps a file Matroska writes it with FFmpeg, which drops a language's region (es-419 and es-ES both become plain Spanish), chapter editions after the first, nested chapters, a chapter's names in other languages, tags above or below the film's own level, all but the last of a tag given more than once (two genres), and the file's own title where a tag gives another. When a file holds any of these and the job keeps them, it writes the file with MKVToolNix's mkvmerge instead, which keeps them, and puts back the date the file says it was made. A file mkvmerge would change in other ways, such as one with a track tagged `fra`, which it writes as `fre`, or a subtitle that is not UTF-8, stays with FFmpeg, and anything unexpected in mkvmerge's output sends the job back to FFmpeg; MKVToolNix's mkvpropedit then puts all of these back. AC3 Forge always writes with FFmpeg and puts them back the same way, after an add and after an undo, and gives the new AC3 track the region of the track it was made from. Where they cannot be put back, such as without MKVToolNix, the file is written as FFmpeg leaves it, except one whose chapters set the order it plays in, which is left as it was.
- **Never drops a file's own tags or its Dolby Vision unless told to** - before a processed file replaces the original, its tags are compared with the original's, and so is what marks its video as Dolby Vision: if any would be lost, the original is kept and History names what would have gone. A blank tag is not counted, and neither is a change to a tag's line breaks alone, as putting tags back with MKVToolNix turns Windows ones into plain ones. AC3 Forge is checked the same way. Tags FFmpeg cannot write into an MP4, such as an IMDB ID in a Matroska, or the second of two genres, as it writes one value for a name, are found before any job runs, and **Tags an MP4 Can't Hold** decides what happens to a file Prefer MP4 Container would convert: left as it is (the default), converted without them, or kept in its container with its unwanted tracks still removed. A file already MP4 keeps its own tags byte for byte: those FFmpeg cannot write, such as an iTunes-tagged MP4's content rating and cast, a second genre or an episode number above 255, are put back once it has written the file, after a job, an AC3 Forge run or a revert. One with tags that cannot be put back is always left as it is: tags stored another way (QuickTime metadata keys), iTunes's record of the samples to skip in its audio (`iTunSMPB`), or more than 100,000 bytes of them. So is one that would lose the date it says it was made.
- **Keeps who owns a file** - what a job, a revert or AC3 Forge writes keeps the owner, group and permissions of the file it came from, and a subtitle extracted beside a file takes the file's, so a program running as that user, such as Plex or Sonarr, can still change it. Giving a file to its owner needs root, which the image runs as unless `PUID` and `PGID` are set. Run as another user, through them or `--user`, Remuxarr still keeps the permissions, but a file that belonged to someone else then belongs to that user and the log says so.
- **Leaves extras alone** - trailers, featurettes and other extras named the way Plex or Jellyfin expect, and Plex's optimised versions, are skipped by default, and your own exclude patterns keep Remuxarr away from any other folder or file. Always Include brings back any file either of them catches that you do want processed.
- **Can wait for seeding downloads** - with Hold Hard-Linked Files on, a file that is hard-linked to a download waits in the queue until that link is gone, so it does not take its space twice.
- **Waits for a copy to finish** - a file found while it is still being copied into the library stays in the queue until the copy is over, and the others go ahead. One that does not say how long it is, such as a TS or an AVI, is processed once it has been left alone for 30 seconds, and one whose copy broke off once it has been for 10 minutes. AC3 Forge does not add to such a file.
- **Sonarr / Radarr webhook integration** - reacts to imports and upgrades directly, with automatic path translation between how each *arr sees files and how Remuxarr does. It can add its webhook in each for you.
- **Plex integration** - refreshes affected library sections after every job. A separate, opt-in backlog can additionally verify Plex's own metadata and force an explicit re-analyze on the rare files Plex's own maintenance misses - most installs won't need this turned on, and Settings → Integrations → Plex Analyze Backlog, shown once Plex is on, says why.
- **AC3 Forge** - adds an AC3 5.1 track for older receivers, made from the AAC 5.1 one, which stays. On files you pick, with an undo. Separate from the main pipeline and never automatic; see Screenshots above. It offers no AVI, as FFmpeg cannot copy AAC sound from one AVI into another at the right times, no FLV, as Remuxarr cannot write one, and no MP4 or TS with a track FFmpeg cannot write into one, such as closed captions (CEA-608) or a Blu-ray's PGS subtitles. Dolby Vision is kept, as in a job; video labelled `dvhe` comes out labelled `dvh1`, and stays so after an undo, as FFmpeg cannot write `dvhe`.
- **Manual review, with bulk resolution** - ambiguous files are held for a human decision rather than guessed at, resolvable in bulk or by a standing policy (Settings → Library & Processing → Subtitles); see Screenshots above. While they wait they are listed in the queue as well, marked REVIEW.
- **Audio Language Review** - search-and-bulk-correct tool for tracks that have a *wrong* language tag rather than a missing one (common with some release groups) - confirm it's actually correct, or set the right language on every matching track at once. Your answers wait beside their tracks until you press **Apply**, which carries out the audio and the subtitle ones together, so a whole backlog can be answered first and a file with several untagged tracks is processed once. A track you name in a language Keep Audio Languages doesn't hold is then removed, as a track tagged that way would be, and the next Re-check Scanned Files applies a change to the keep list to tracks you have already named. Subtitle Language Review, for untagged subtitles, does the same with Keep Subtitle Languages, and Keep Forced Subtitles still keeps a forced one. A subtitle already extracted to a file beside the video is deleted when you name it in a language the list doesn't keep. With revert on, a revert brings the track back inside the video, and a file you have changed since its job wrote it is renamed instead.
- **Dry run mode** - see every planned action across your whole library before anything real is touched. **On by default** for a fresh install - see First-time configuration below.
- **Revert to original** - keeps the audio and subtitle tracks a job removed, and what it changed of the rest, so a processed file can be put back with the tracks it had, their languages, titles and flags, in its original container. Off by default and needs a volume mounted; see Reverting a processed file below.
- **Email notifications** - on job failure, with a circuit breaker so a bad setting doesn't flood your inbox.
- **Scheduled scans**, **manual and orphaned-file cleanup**, **abort/pause controls**, and a live log viewer, all from the web UI.

## What a conversion to MP4 keeps and loses

An AVI whose Xvid or DivX video stores its B-frames packed stays AVI, as its frames cannot be timed correctly in an MP4 without altering the video. So does an AVI whose H.264 or HEVC video has B-frames, as an AVI does not record when each frame is shown and FFmpeg cannot work it out for these. A WMV whose video has B-frames stays WMV, as FFmpeg cannot tell from a WMV when each frame is shown. A Matroska whose chapters set the order it plays in (ordered chapters, which let one file hold two cuts of a film, or an episode play an opening kept in a file of its own) stays Matroska, as an MP4 plays straight through whatever its chapters say. A file with Dolby Vision video keeps its container unless Convert Dolby Vision Files to MP4 is on, as whether a player shows Dolby Vision from an MP4 depends on the player. Converted, it keeps what marks it as Dolby Vision, and Profile 5, which has no HDR10 picture to fall back on, is written as `dvh1`, the form Apple asks for. A Dolby Vision TS that would stay TS is left as it is, as FFmpeg cannot write Dolby Vision into a TS. So is an AVI that would stay AVI with AAC, DTS, FLAC or Vorbis sound, as FFmpeg cannot copy these from one AVI into another at the right times. And so is any AVI with a text subtitle (SRT or SSA) inside, as FFmpeg can misread the start of such a film and cannot write one back. To have one processed, run `ffmpeg -i Film.avi Film.srt` in the container to take the subtitle out, and `mkvmerge -o Film.mkv Film.avi` to write the rest as an MKV. An MP4 with a track FFmpeg cannot write into one, such as the closed captions (CEA-608) some films from iTunes have as a track of their own, is left as it is too, unless the track is in a language you do not keep. So is a TS or M2TS that would stay one with PGS subtitles or LPCM sound from a Blu-ray, as FFmpeg cannot write either into a TS. To have one processed, answer Remove for its subtitles in review, or set Image-Based Subtitle Handling to remove them. A Matroska file converted to MP4 keeps its show, season, episode, title and release date as the MP4's own (which FFmpeg alone dropped, writing the season as the track number), and a chapter named in several languages takes the name in the first language you keep. Another tag an MP4 has a place for, such as a comment, is kept too where the Matroska gives it a level, as MKVToolNix does with the comment of an MP4 it is given, or a language, which the MP4 does not record. It keeps which audio track is the default, as the one the MP4 enables, and the tracks stay in their order. VLC starts on that track; Plex ignores the default in a Matroska and an MP4 alike, and usually starts on the first audio track. It loses what an MP4 cannot hold: chapter editions after the first, nested chapters, a chapter's other names, its other tags above or below the film's own level, and fonts; and FFmpeg writes a language into an MP4 without its region or script, so an en-GB track becomes plain English. A keep list entry with a region still keeps that track the next time the MP4 is scanned, as it matches a track whose file records no region by its language. With Revert to Original on, the conversion gets a revert point all the same, and a revert gives these back, fonts included (see Reverting a processed file).

## Installation

Prebuilt images are published to **both** the GitHub Container Registry (GHCR) and Docker Hub - you do not need to clone this repository to run Remuxarr. The two are identical, built from the same commit in the same workflow; use whichever your setup prefers. Unraid's Community Apps and template ecosystem lean toward Docker Hub, so that's the one to use there unless you have a reason not to. Both are for x86-64 (amd64) only; there is no ARM image.

| Branch | Docker Hub | GHCR |
| --- | --- | --- |
| Main (stable) | `thetvliam/remuxarr:latest` | `ghcr.io/thetvliam/remuxarr:latest` |
| Testing (beta) | `thetvliam/remuxarr:testing` | `ghcr.io/thetvliam/remuxarr:testing` |

Every build also publishes an immutable `:<short-commit-sha>` tag (e.g. `:37a7265`) to both registries, so you can pin to an exact build and roll back if a `latest`/`testing` update ever misbehaves. A commit that changes only documentation or tests builds no image, so it has no tag of its own; the latest image is the one built from the last commit that changed what goes into it.

### Unraid

Install **Remuxarr** from the **Apps** tab (Community Apps), which fills in the port, paths and variables for you. See [`UNRAID_DEPLOYMENT.md`](UNRAID_DEPLOYMENT.md) for what to check before you start it, and for adding the container by hand.

### Docker Compose

Create a `docker-compose.yml` anywhere on your Docker host:

```yaml
services:
  remuxarr:
    image: thetvliam/remuxarr:latest   # :testing for the beta branch, or ghcr.io/thetvliam/remuxarr:latest
    container_name: remuxarr
    restart: unless-stopped

    ports:
      - "9191:9191"          # Web UI + API

    volumes:
      # Settings and database. Map this to a host path that survives
      # container updates - everything you configure lives here.
      - /path/to/appdata/remuxarr/config:/config

      # Your media library. Mount it at the same paths Sonarr/Radarr use
      # inside their own containers where you can - it makes the path
      # translation in Settings simpler (often unnecessary entirely).
      - /path/to/your/movies:/media/movies
      - /path/to/your/tv:/media/tv

      # Optional: recycle bin for "revert to original". Stores the audio
      # and subtitle tracks a job removed - never the video - so a file
      # can be put back the way it was. Leave it out and the feature
      # stays off. Must survive restarts, so not under /tmp.
      - /path/to/appdata/remuxarr/recycle:/recycle

      # Optional: your finished downloads, watched so that a file held for
      # a download still seeding is released once that is deleted. See
      # "Hard links" below.
      # - /path/to/your/downloads:/downloads:ro

    environment:
      - TZ=America/New_York   # see "Setting your time zone" below
      # Optional: run as this user and group instead of root, and the
      # umask for the files Remuxarr creates outside your library. Set
      # both PUID and PGID or neither. See "Running as another user" below.
      # - PUID=1000
      # - PGID=1000
      # - UMASK=022

    # Optional: stage FFmpeg's temp output in RAM instead of on the array.
    # Remuxarr checks free space first and falls back to the output file's
    # own directory when a file is too large for it, or when it cannot
    # write there, so this is safe to leave enabled - and safe to delete
    # if you'd rather not use RAM.
    tmpfs:
      - /tmp/remuxarr
```

Then:

1. Change the volume paths (`/path/to/...`) to match your host.
2. Start it:

   ```bash
   docker compose up -d
   ```

3. Open `http://<your-host-ip>:9191`.

### Setting your time zone

`TZ` sets the container's own clock, and that clock is what decides **when scheduled work runs**: the scan times under **Settings → Maintenance & Logs → Scheduled Scans**, and the analyze window under **Settings → Integrations → Plex Analyze Backlog** (02:00-06:00 by default). Leave `TZ` unset and the container runs on UTC, so a window you meant for the small hours lands wherever UTC puts it - 02:00-06:00 UTC is 22:00-02:00 in New York and the middle of the afternoon in Sydney.

The timestamps in the log viewer and in job history do **not** depend on this. Those are stored in UTC and converted by your browser, so they already read correctly in your own zone whether or not `TZ` is set. That is worth knowing because it removes the symptom you would otherwise notice: every clock in the UI looks right, and the only sign anything is wrong is a scan starting at the wrong end of the evening.

It takes an **IANA time zone name**, which is an `Area/City` pair - not a country name, not an abbreviation like `EST`, and not an offset like `GMT+1`. Pick the listed city closest to you *within your own country*; large countries have several, because their regions follow different daylight-saving rules.

| Country | Example values |
| --- | --- |
| United States | `America/New_York`, `America/Chicago`, `America/Denver`, `America/Phoenix` (no DST), `America/Los_Angeles` |
| Canada | `America/Toronto`, `America/Winnipeg`, `America/Edmonton`, `America/Vancouver`, `America/Halifax` |
| United Kingdom | `Europe/London` |
| Ireland | `Europe/Dublin` |
| Germany | `Europe/Berlin` |
| France | `Europe/Paris` |
| Netherlands | `Europe/Amsterdam` |
| Spain | `Europe/Madrid` |
| Australia | `Australia/Sydney`, `Australia/Adelaide`, `Australia/Brisbane` (no DST), `Australia/Perth` |
| New Zealand | `Pacific/Auckland` |
| Japan | `Asia/Tokyo` |
| India | `Asia/Kolkata` |
| Singapore | `Asia/Singapore` |
| Brazil | `America/Sao_Paulo` |
| South Africa | `Africa/Johannesburg` |
| No local time | `Etc/UTC` |

A few things that trip people up:

- **The city is a label, not a location requirement.** `Europe/London` is correct for all of Scotland, Wales, and Northern Ireland too - the city just names the rule set that region follows.
- **Spelling is exact.** Names are case-sensitive and use underscores, so `America/New_York` works and `america/new_york` or `America/New York` do not.
- **Daylight saving is automatic.** That is the whole reason to use a zone name instead of a fixed offset - the clock shifts itself on the right dates.
- **Avoid `Etc/GMT±N` values.** Their signs are inverted from what you would expect (`Etc/GMT+5` is actually UTC−5), so they are an easy way to end up an hour or ten wrong.

To find your own, run `timedatectl list-timezones` on a Linux host (or check Unraid's **Settings → Date & Time**, which already displays it). After starting the container, `docker exec remuxarr date` confirms the setting took effect - and that is the check worth doing, since nothing in the web UI will look wrong if you get it incorrect.

On Unraid, set this in the container's **TZ** variable rather than here; Unraid's own Date & Time page governs the host, not the container, so the two are separate settings. See [`UNRAID_DEPLOYMENT.md`](UNRAID_DEPLOYMENT.md).

### Running as another user (PUID, PGID, UMASK)

Remuxarr runs as root unless `PUID` and `PGID` are set. With them set, it starts as root only long enough to give that user the files it keeps for itself, then runs as that user and group from then on. At every start it gives that user:

- the folder mapped to `/config`, and the database files in it (`remuxarr.db` and the files named after it);
- the folder mapped to `/recycle`, if there is one, and the revert data in it;
- the temp folder, `/tmp/remuxarr`.

Only those, by name: nothing else in those folders, nothing in your library, and nothing a symlink points to. The container's log says so on each start, in a line beginning `Remuxarr entrypoint: running as`. Set both or neither: with only one set, or a value that is not a number, the container stops and its log says why.

`UMASK` sets the permissions of the new files Remuxarr creates outside your library, such as the recycle bin's revert data and its temp files. It does not change the database, which SQLite creates writable only by its owner whatever the umask, or files in your library, which keep the permissions of the file they came from either way. Unset, the umask is left as the container starts with it.

**Which IDs to use.** Usually the user and group that own your media, so that the files Remuxarr writes belong to the same user as the ones Sonarr, Radarr and Plex write. `stat -c '%u:%g' /path/to/a/file/in/your/library` on the host shows them by number; `id <username>` shows a user's. On Unraid they are `99` and `100`; see [`UNRAID_DEPLOYMENT.md`](UNRAID_DEPLOYMENT.md).

**If your Remuxarr already runs as root**, nothing has to change: without `PUID` and `PGID` it runs as root, exactly as before. To switch:

1. Add `PUID` and `PGID` (and `UMASK` if you want one) under `environment:` in your `docker-compose.yml`, as in the example above, or as `-e PUID=1000 -e PGID=1000` to `docker run`.
2. If you started the container with `--user` (`user:` in compose), remove it. A container started that way never runs as root, so it cannot give itself its files and ignores `PUID` and `PGID`; an install that ran as root before then fails to start, because its database still belongs to root.
3. Check that the user can write to every folder in your library. Remuxarr writes a processed file next to the original before swapping them, so a job on a file in a folder that user cannot write to fails, with the original left untouched and the message `Failed staging output to destination (originals untouched)`. On the host, with your IDs and your library's path:

   ```bash
   find /path/to/your/library -type d ! -uid 1000 ! \( -gid 1000 -perm -g+w \) ! -perm -o+w
   ```

   It lists the folders that do not belong to that user, are not writable by that group and are not writable by everyone. Give each one it lists to the user (`chown 1000:1000 "<folder>"`). Files that belong to root need nothing: in a folder the user can write to, a job on one works, as below. A library Remuxarr worked on before 23 November 2026 will have some, as versions before then left every file they wrote belonging to root.
4. Recreate the container: `docker compose up -d`, or remove and re-run it with `docker run`. A restart alone keeps the old environment.
5. Check the log (`docker logs remuxarr`) for the line beginning `Remuxarr entrypoint: running as`, then that **Settings → Recycle Bin** does not say the recycle bin is unavailable, if you use it, and that the next job runs.

Your settings, queue, history and revert points stay as they were, and the change itself touches nothing in your library. What a job does afterwards differs in one way: Remuxarr gives each file it writes the owner, group and permissions of the file it came from, but changing a file's owner needs root. Running as another user, a processed file that already belonged to that user still does; one that belonged to anyone else now belongs to that user, and the log has a line saying it could not give the file its old owner.

**To go back to root**, remove both `PUID` and `PGID` and recreate the container. Root can read and change everything the other user left behind, so nothing else is needed.

> **SELinux hosts (Fedora, RHEL, some Synology setups):** append `:Z` to the `/config` and `/recycle` mounts and `:z` to each media mount - the media ones are shared with your Sonarr/Radarr/Plex containers, so they must use the lowercase shared label. The downloads mount is shared too, and already ends in `:ro`, so it becomes `:ro,z`. The labels are harmless no-ops on non-SELinux hosts like stock Unraid. See this repo's own `docker-compose.yml` for a fully annotated example.

### Building from source

Only needed if you want to modify the code:

```bash
git clone https://github.com/thetvliam/remuxarr.git
cd remuxarr
cp .env.example .env      # required — the bundled compose file reads it
```

Change the two library paths in `docker-compose.yml`, `/path/to/your/movies` and `/path/to/your/tv`, to your own, then build and start it:

```bash
docker compose up -d --build
```

Every value in `.env.example` already matches the app's own built-in default, so an untouched copy is fine; edit it only to override something specific (the file's own comments explain each one). The first build takes a few minutes - it installs dependencies, builds the frontend, and fetches FFmpeg and MKVToolNix. Subsequent starts are fast.

The bundled `docker-compose.yml` builds the image locally rather than pulling it, and is also the fully annotated reference for the SELinux labels and `tmpfs` staging mentioned above.

## First-time configuration

**Hard links.** Everything Remuxarr writes - a job, a revert, AC3 Forge - puts a new file in place of the old one, even when the name stays the same. If your downloads are hard-linked into the library so that a torrent keeps seeding, the link is broken: the seeding copy stays exactly as it was, and the two then take their space twice.

To wait for the download instead, turn on **Hold Hard-Linked Files** in **Settings → Library & Processing → Library** (off by default). A file with another hard link then stays in the queue, marked HELD, and is processed once the other link is gone. It stays held for as long as any other name for the file exists, so two linked copies inside your library, or a backup made with hard links, hold it until one of them goes. A link made while a job is already running is not noticed. AC3 Forge refuses to add a track to such a file until then. Reverting a file or undoing an AC3 Forge run, which you start yourself, still goes ahead and breaks the link.

A scan releases a held file whose other link has gone. To have it released within seconds of the download being deleted instead, map your downloads folder into the Remuxarr container (read-only is enough) and add it to **Downloads Folders**, just below that setting, as a container-side path such as `/downloads`. It is watched only while something is held, along with the folders inside it, and none of your files is read on a timer. On an ordinary Linux disk the held files can be watched directly, and you can leave it empty. On an Unraid user share it is needed, and the download client's container has to reach its downloads through `/mnt/user` too: a deletion made through `/mnt/cache` or `/mnt/disk1`, or on another machine, is not reported and waits for a scan. If the folder cannot be watched, the log says why.

Everything from here happens in the web UI, not in any config file:

1. Go to **Settings → Library & Processing → Library** and set your scan paths - this is empty on a fresh install, deliberately, so nothing happens until you point it at your actual library. Use the container-side paths (e.g. `/media/movies`, `/media/tv`), not your host paths. Trailers and other extras are skipped by default; anything else Remuxarr should leave alone goes in **Exclude Patterns** on the same page, and anything those catch that you do want processed goes in **Always Include**.
2. If you keep audio/subtitles in a language other than English, set that in **Settings → Library & Processing → Audio / Subtitles** - both default to English.
3. Trigger a scan. **Dry run is on by default** - this first scan shows you exactly what would happen to every file, without touching anything.
4. Review the **Dry Run** tab. Once the planned actions look right, turn dry run off in **Settings → Worker** and scan again. Turning it off starts nothing by itself: the previews stay previews, and the next scan queues those files for real. To try a single file first, turn dry run off, open the file in the Dry Run tab and press **Process Now**.
5. **Auto-start is on by default**, meaning files are processed as soon as that scan queues them. If you'd rather review the queue before anything runs, turn this off in **Settings → Worker** first, and press **Resume** when you're ready.
6. Plex, email and the Sonarr/Radarr rescan are all off by default. Each has a switch, under **Settings → Integrations** or, for email, **Settings → Notifications**, and shows the rest of its settings once that is on. To have Sonarr and Radarr send each import straight to Remuxarr, see Connecting Sonarr and Radarr below.

## Connecting Sonarr and Radarr

Remuxarr can process a file as soon as Sonarr or Radarr imports it, rather than at the next scan. Sonarr needs a webhook for that, and Remuxarr can add it for you: under **Settings → Integrations → Sonarr**, turn on **Enable Sonarr Integration**, save Sonarr's URL and API key, then press **Add Webhook**. The address it asks for is where Sonarr finds Remuxarr, and starts as the one you have the page open at, unless that is `localhost`. Sonarr sends a test to it, and nothing is added unless the test arrives. Radarr has a button of its own.

To add it by hand instead, go to **Settings → Connect** in Sonarr, add a **Webhook**, and set:

- **URL** - `http://<address>:9191/api/webhooks/sonarr`. Use the host port you mapped if it is not 9191, and an address Sonarr can reach: your server's IP, or the container name if both containers are on the same custom Docker network. Not `localhost`, which inside Sonarr's container is Sonarr itself.
- **Method** - POST, the default. Username and password stay empty.
- **Triggers** - **On File Import**, **On File Upgrade** and **On Rename**. Remuxarr ignores the rest, so they can stay off. **On Rename** is what keeps a renamed file's record, history and revert point with it. **On Import Complete** does no harm if you have it on: it repeats files On File Import has already sent.

Radarr is the same, with `http://<address>:9191/api/webhooks/radarr` as the URL. The **Test** button should report success.

Imports are ignored until **Media Library Paths** are set (**Settings → Library & Processing → Library**), so a webhook added first does nothing until the library is configured. An import from a folder outside all of them is still processed, with a warning in the container log naming the file, so you can add its folder.

**If Sonarr or Radarr sees your files at different paths** from Remuxarr - Sonarr reports `/data/TV/...` where Remuxarr sees `/media/tv/...`, say - set the two Container Paths under **Settings → Integrations → Sonarr** (or Radarr): `/data/TV` as **Sonarr's Container Path** and `/media/tv` as **Remuxarr's Container Path for TV**. The same two paths are how Remuxarr finds which series or movie a file belongs to when a scan, rather than a webhook, found it. They show while **Enable Sonarr Integration** is on. Once filled in they stay in view, and webhooks use them whether it is on or not.

**Enable Sonarr Integration** also has Remuxarr ask Sonarr to rescan the series after each job, so Sonarr picks up a file whose name or extension changed. Webhooks are accepted whether it is on or not, so if they are all you want, it can be turned off again once yours is there. Radarr's works the same way.

**Subtitle files when a conversion changes a file's name.** Sonarr and Radarr record each subtitle file beside an episode or movie by its path alone. When a conversion changes the video's name (`Movie.mkv` to `Movie.mp4`), their next scan, the one Remuxarr asks for or their own, finds the old name gone and sends every subtitle still at a name they linked to it to their Recycle Bin, or deletes it if no Recycle Bin is set. So at a conversion, and at a revert that changes the extension back, Remuxarr renames each subtitle file that was beside the video before it to the other form of its language code: `Movie.en.srt` becomes `Movie.eng.srt` (`Movie.de.srt` becomes `Movie.ger.srt`, the ISO 639-2/B code Plex's documentation names), and a `Movie.eng.srt` becomes `Movie.en.srt`. A region is left out of the three-letter name, so `Movie.es-419.srt` becomes `Movie.spa.srt`: Jellyfin reads no language from a three-letter code with a region. Sonarr then drops its old record without recycling anything and links the renamed file to the new video. A subtitle the job extracts keeps its name, as Sonarr has never seen it, and a revert gives a renamed subtitle its own name back, as it restores the file that name belonged to. With **Restore Renamed Subtitle Files** on (**Settings → Maintenance & Logs → Scheduled Scans**), each scheduled scan also puts the original names back, once Sonarr or Radarr reports the file at its new name and at least half an hour after the rename; before their scan, the original name is still the one they hold for the old file. It needs the integration above, so a file neither manages keeps the new names. Off by default. Not covered: a subtitle whose name has no language code, or `und`, or a language with no two-letter code, which keeps its name (the container log names it); a subtitle not named after the video; and other files Sonarr links the same way, such as an `.nfo` or a thumbnail, whose names players read exactly.

## Reverting a processed file

Remuxarr can keep whatever a job removed, so a file can be put back the way it
was. It is off by default. To use it, mount the `/recycle` volume (see
Installation above), then turn on **Keep Removed Tracks** in **Settings →
Recycle Bin**.

Nothing it does is destructive on its own - it only ever adds a copy of what a
job removed - but treat a revert point as a convenience rather than a backup,
and do not rely on it as your only route back.

It exists for the period while you are still working out what your language and
subtitle rules should be, which is exactly when a rule turns out to be wrong on
a few hundred files. It is not meant to be a permanent archive, and the
retention limits are set accordingly.

**What is kept.** Only the tracks a job actually removed - never the video. A
job that drops three foreign-language audio tracks and twenty subtitles stores
those and nothing else, so what it costs is a fraction of the file rather than a
second copy. A job that removes nothing stores nothing, but it still gets a
revert point when it changed something the point records: a conversion to
another container, or a language, title or default or forced flag it gave a
track. Reverting it puts the original container and tags back. Moving an MP4's
index to the front for streaming does not count.

**What it costs.** Bounded twice, in **Settings → Recycle Bin**: 7 days and
20GB by default. Both apply - whichever is reached first. Set either to 0 to
disable that limit. **Clear Database** in **Settings → Backup & Danger
Zone** also empties the recycle bin.

**Reverting.** Each entry in **Settings → Recycle Bin** puts back what the file
had: every track back, in the original order, with the original
language tags, titles, default/forced flags and attachments, in the original
container. If the job converted MKV to MP4, reverting converts it back and
restores the original file extension. An AC3 track added with AC3 Forge after
processing is not part of the original, so reverting removes it.

A reverted file goes back to your rules. The next scan looks at it afresh, so
if the rule that changed it still applies, that scan processes it again - and
with scheduled scans on, that can happen overnight. Change the rule first, or
turn on dry-run mode, before reverting. Reverting also forgets every answer you
gave for that file in manual review and Language Review, Confirm Correct
included, so the next scan asks each question again.

**When it will refuse.** A revert point records the file as the job left it. If
something else has written to that file since - Sonarr upgrading the episode is
the usual case - the stored tracks belong to a different release, and muxing
them in would produce a file that plays and is quietly wrong. Those entries stay
listed with the reason shown, so you can discard them, but they will not offer
to revert.

A file whose date is all that changed is still the one the job left. Sonarr and
Radarr set a file's date to its air or release date when they scan it, if
**Change File Date** is on in their Media Management settings, and they scan
when they refresh and after each Remuxarr job if Remuxarr is connected to them.
A revert point checks a sample of the file's content
when only the date differs, so those entries keep working. An entry made before
this check existed gets it once the Recycle Bin has been opened while its
file's date was still the job's; one already refused stays refused.

**If Sonarr or Radarr renames a file** and its Remuxarr webhook has **On
Rename** ticked (see Connecting Sonarr and Radarr), the entry stays with the file: the webhook says which old name
became which new one, so the file keeps its record, and its revert point,
history and review answers with it.

**If anything else renames a file**, Remuxarr loses track of which file the
entry belongs to - a rename looks the same as a deletion from the outside. The
entry moves to **Unmatched** rather than being thrown away, and can be matched
back: a renamed file is identical, so it is identified by its size and its
date, or its content if Sonarr or Radarr has changed its date since (Change
File Date), rather than guessed at. Reverting it then keeps its new name and
folder. A revert will not overwrite another file: if one already has the name
it would write, the entry says so and does not offer to revert.

**Extracted subtitle files** are removed again when you revert, since their
content goes back inside the file - but only the ones that job created, and not
one you have edited since. A `.srt` that was already there (from Bazarr, say),
or that arrives while the job runs, is not overwritten in the first place: the
extracted one is saved under the next free number, such as `Movie.2.en.srt`.
The **Existing Subtitle Files** setting can make extraction replace it instead,
which a revert cannot undo, or give the extracted subtitle the name and move
the existing file to the next free number, where a revert leaves it (with the
other form of its language code, if the revert changes the file's extension:
see Connecting Sonarr and Radarr). Setting
an extracted subtitle's language in Subtitle Language Review renames it by the
same rule, when Keep Subtitle Languages keeps that language, except that a rename never replaces a file: under Replace it takes
the next free number too, because the name can belong to another subtitle
extracted from the same video.

**Limitations worth knowing.** A file converted from FLV cannot be reverted,
as Remuxarr does not write FLV, so the conversion gets no Recycle Bin entry.
Nor does a job that removes closed captions (CEA-608) from an MP4, or PGS
subtitles or LPCM sound from a TS or M2TS, as FFmpeg cannot write them back into
one. With **Fail Jobs That Cannot Be Reverted** on, an FLV that would lose a
track, or one of those files that would lose such a track, fails instead and is
left as it was. Matroska cover art comes back as the attachment it was, but after the
file's other attachments, so a cover that came before a font now follows it;
the order of attachments makes no difference to playback. In an MP4 with a timecode
track, the track comes back as the last one. And an MP4 whose Dolby Vision
video is labelled `dvhe` comes back labelled `dvh1`, the other name for the
same kind of stream, as FFmpeg cannot write `dvhe`. When a Matroska file was
converted to MP4, an MP3 or Opus track that marked padding to leave out at its
end plays it after a revert (9 and 14 ms in the two measured), as the MP4 had
already lost the mark. A revert writes the file with FFmpeg, then writes back with MKVToolNix's
mkvpropedit what FFmpeg changed or dropped of a Matroska file: each track's
region or script (en-GB, es-419), every chapter edition, nested chapters, a
chapter's names in other languages and its language, tags at every level, the
tracks' and attachments' IDs that tags point at, the file's title, and the
start-up samples an audio track says to skip, its encoder delay, which going
through an MP4 loses. That needs a revert point that recorded them. One made by
an earlier release may hold none of it, or all but the encoder delay, and a
player then plays those samples before the first frame: 23 ms of them for
FFmpeg's AAC at 44.1 kHz and 6 ms for its AC-3 and E-AC-3, with the rest of the
track exactly where it was.
A file whose tracks mkvmerge numbers differently from ffprobe gets none of them
back either, as an ID could land on the wrong track. A reverted Matroska file is
written anew, so it is not the original byte for byte, and how it is written
can differ: the program it names as its writer, for one. An MP4 whose chapters
are only Nero's `chpl` atom gains a QuickTime chapter track from a job or an
AC3 Forge run, as FFmpeg writes chapters in both forms and has no option to
leave the track out, and a revert or an undo keeps that track. A phone's or
camera's own recording never gets this far: it is left as it is, and AC3
Forge does not offer it (see Features).

## Development

The backend has a real test suite covering the decision engine (what happens to each file and why), library scanning and deletion cascades, queue and job lifecycle, job finalisation, Sonarr/Radarr webhook path translation and notification, FFmpeg command construction, AC3 Forge, the scheduler and Plex client, settings persistence, backup/restore, startup recovery, revert-to-original (including real-FFmpeg round trips that capture from a file and restore it, comparing stream by stream), and a sample-library regression suite that runs the real pipeline against a fixed set of probed media files:

```bash
pip install -r requirements.txt -r tests/requirements-test.txt
pytest
```

The frontend has its own suite covering the app's central state
hook (routing, toasts, history invalidation), every mutating user action,
paginated and history data fetching, the settings load and save paths,
integer input handling, the shared formatters that decide how a size, a
duration and a UTC timestamp read, the theme serialiser that round-trips a
theme between its source text and the object the app renders from, and the
developer theme editor's preview isolation, control coverage and export, and
the invariants every shipped theme must satisfy:

```bash
cd frontend && npm ci && npm test
```

Both run in CI on every push to `main` or `testing` and on pull requests,
alongside pyflakes and eslint. The backend suite needs FFmpeg and MKVToolNix
on your `PATH`: without them many of its tests skip and some fail. CI installs
the versions the image ships, which the `Dockerfile` names.

See [`tests/README.md`](tests/README.md) for more detail.

## License

MIT - see [`LICENSE`](LICENSE).
