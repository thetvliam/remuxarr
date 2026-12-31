![Remuxarr](https://raw.githubusercontent.com/thetvliam/remuxarr/main/images_and_demo/banner_dark.png)

# Remuxarr

A Dockerized tool for Unraid (and any Docker host) that tidies a Sonarr/Radarr library for better playback - **without ever re-encoding video.**

It removes the audio and subtitle tracks you don't want, saves text subtitles as SRT files beside the video, fixes missing or wrong language tags, and repackages MKV, AVI, TS and FLV files as MP4 for direct play when everything kept already fits. All of it is lossless stream copy, with FFmpeg and MKVToolNix.

Every planned change can be previewed, each new file is checked before it replaces yours, and a processed file can be put back if you turn that on.

**On this page:** [Features](#features) · [What it doesn't do](#what-it-doesnt-do) · [Screenshots](#screenshots) · [MP4 conversion](#what-a-conversion-to-mp4-keeps-and-loses) · [Installation](#installation) · [First-time configuration](#first-time-configuration) · [Hard links and seeding](#hard-links-and-seeding) · [Sonarr and Radarr](#connecting-sonarr-and-radarr) · [Reverting](#reverting-a-processed-file)

**In detail:** [Features](https://github.com/thetvliam/remuxarr/blob/main/docs/features.md) · [MP4 conversion](https://github.com/thetvliam/remuxarr/blob/main/docs/mp4-conversion.md) · [Sonarr and Radarr](https://github.com/thetvliam/remuxarr/blob/main/docs/sonarr-and-radarr.md) · [Reverting](https://github.com/thetvliam/remuxarr/blob/main/docs/reverting.md) · [Docker settings](https://github.com/thetvliam/remuxarr/blob/main/docs/docker.md) · [Unraid guide](https://github.com/thetvliam/remuxarr/blob/main/UNRAID_DEPLOYMENT.md) · [README on GitHub](https://github.com/thetvliam/remuxarr#readme)

**Help and bug reports:** [GitHub issues](https://github.com/thetvliam/remuxarr/issues)

## Features

This is the short list. [Features in detail](https://github.com/thetvliam/remuxarr/blob/main/docs/features.md) says how each one works and names its settings.

### Tracks and languages

- **Keep the languages you choose** - audio and subtitle tracks in any other language are removed. A region can be part of it, such as es-419 or en-GB.
- **Original language audio** - optionally keep the audio a film or series was made in, as Sonarr or Radarr records it.
- **Fix language tags** - have missing ones filled in or put to you as a question, and correct wrong ones in bulk.
- **Tracks with no language** stay, unless you have them removed from files that have a language you keep.

### Subtitles

- **Saved as SRT** - text subtitles you keep become SRT files beside the video. One already there, from Bazarr say, is not overwritten.
- **Forced subtitles** are kept in every language.
- **Image-based subtitles**, and styled ones that use fonts inside the file, can't become an SRT without losing something. You decide, file by file or with a rule.

### Playback

- **MP4 for direct play** - MKV, AVI, TS and FLV files become MP4 when everything kept already fits. [What that keeps and loses](#what-a-conversion-to-mp4-keeps-and-loses)
- **Fast start** - an MP4's index goes at the front, so it can start playing before the whole file has arrived.
- **Cover art** embedded in the video is removed, as some players transcode a file that has it.
- **AC3 Forge** adds an AC3 5.1 track for older receivers, on files you pick, with an undo. It is the one thing that encodes.

### Downloads, Sonarr, Radarr and Plex

- **Sonarr and Radarr** - files are processed as they are imported. One button adds the webhook for you.
- **Hard links and seeding** - a file hard-linked to a download can wait until that download is gone, so it doesn't take its space twice. [How it works](#hard-links-and-seeding)
- **Unfinished copies** wait until the copy is over.
- **Plex** can be refreshed after each job.

### Safe with your files

- **Dry run** is on by default, so the first scan only shows you what would happen.
- **Checked before replacing** - a new file that lacks a track, one of the file's own tags or its Dolby Vision is refused, and the original stays.
- **Never left silent** - a file always keeps at least one audio track, whatever its language.
- **Revert** can put a processed file back. It is off by default. [How it works](#reverting-a-processed-file)
- **Left alone** - phone and camera recordings, trailers and other extras, and anything you exclude.
- **Owner and permissions** are kept, [with one exception](https://github.com/thetvliam/remuxarr/blob/main/docs/features.md#owner-and-permissions).

### Day to day

- Scheduled scans, several jobs at once, pause and abort, and a live log.
- Email when a job fails.
- Backup and restore of your settings, or of the whole database.
- A choice of light and dark themes.

### What it doesn't do

- **Transcode a file to make it fit.** One with DTS audio, say, stays in its container, and only the tracks you don't want go.
- **Turn image-based subtitles into text.** PGS and VobSub can be kept or removed.
- **Replace a backup.** Revert keeps removed tracks for 7 days unless you change that, and some files can't be reverted.
- **Ask for a login.** Anyone who can open the web page can use it, so keep it on your own network.
- **Tell Jellyfin or Emby about changes.** Plex is the only media server it refreshes.
- **Run on ARM.** The image is for x86-64 only.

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
      Everything in flight and everything waiting, in one place, with live
      progress while a job runs.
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
      The whole plan for a file, on screen before the job runs: each audio and
      subtitle track, and whether it is copied, dropped or extracted.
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
      Genuinely ambiguous files are held for a person rather than guessed at.
      Decide once and apply it in bulk, or set a policy.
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
      Finds AAC 5.1 files and adds an AC3 track to the ones you pick, for older
      receivers. Never automatic, and it can be undone.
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
      prefer, and how hard to work the machine.
    </td>
  </tr>
</table>

There is a [demo video](https://github.com/thetvliam/remuxarr#screenshots) too, below the screenshots in the README on GitHub.

## Why this exists

Most media coming out of Sonarr/Radarr carries far more than you actually need - five or six audio languages, subtitle tracks for every region, sometimes a container your TV or Plex client doesn't handle as cleanly as it could. Re-encoding to "fix" this wastes CPU, time, and quality for no benefit, since the video itself was already fine. Remuxarr only ever touches what's cheap and lossless to touch.

Nothing is ever re-encoded - not video, not audio, under any setting, for any reason. The one thing that encodes is AC3 Forge, which makes an AC3 track for an older receiver: on files you pick, and never automatically.

This application was generated entirely using Claude. I acted as the architect, prompt engineer, and primary tester to solve a specific problem for myself, and wanted to share the functional result with the open-source community!

## What a conversion to MP4 keeps and loses

An MP4 made from a Matroska keeps the tracks in their order, which audio track is the default, and its show, season, episode, title and release date. It loses what an MP4 cannot hold: fonts, chapter editions after the first, nested chapters, a chapter's names in other languages, and a language's region, so an en-GB track becomes plain English. With **Keep Removed Tracks** on, a revert gives these back.

Some files keep their container even when every track would fit:

- **Dolby Vision video,** unless **Convert Dolby Vision Files to MP4** is on, as whether a player shows Dolby Vision from an MP4 depends on the player.
- **A Matroska whose chapters set the order it plays in,** and an AVI or a WMV whose B-frames FFmpeg cannot time correctly for an MP4.
- **A file with tags an MP4 cannot hold,** such as an IMDB ID. It is left as it is by default. **Tags an MP4 Can't Hold** can convert it without them, or keep its container and still remove its unwanted tracks.

A few are left as they are altogether, such as an AVI with a text subtitle inside. [Converting to MP4](https://github.com/thetvliam/remuxarr/blob/main/docs/mp4-conversion.md) lists them all, with what fits an MP4 and how to have such a file processed.

## Installation

The image is for x86-64 (amd64) only; there is no ARM image.

| Tag | What it is |
| --- | --- |
| `latest` | Main (stable) |
| `testing` | Testing (beta) |
| `<short-commit-sha>` | One exact build, such as `37a7265`. It never changes, so you can pin to it, or roll back to it if an update misbehaves |

The same images are on the GitHub Container Registry, as `ghcr.io/thetvliam/remuxarr`.

### Unraid

Install **Remuxarr** from the **Apps** tab (Community Apps), which fills in the port, paths and variables for you. The [Unraid guide](https://github.com/thetvliam/remuxarr/blob/main/UNRAID_DEPLOYMENT.md) says what to check before you start it, and how to add the container by hand.

### Docker Compose

Create a `docker-compose.yml` anywhere on your Docker host:

```yaml
services:
  remuxarr:
    image: thetvliam/remuxarr:latest
    container_name: remuxarr
    restart: unless-stopped

    ports:
      - "9191:9191"          # Web UI + API

    volumes:
      # Settings and database, on a path that survives updates.
      - /path/to/appdata/remuxarr/config:/config

      # Your library, at the paths Sonarr and Radarr use if you can.
      - /path/to/your/movies:/media/movies
      - /path/to/your/tv:/media/tv

      # Optional: recycle bin. See "Reverting a processed file" below.
      - /path/to/appdata/remuxarr/recycle:/recycle

      # Optional: finished downloads. See "Hard links and seeding".
      # - /path/to/your/downloads:/downloads:ro

    environment:
      - TZ=America/New_York   # your own zone, see below
      # Optional: run as this user and group instead of root,
      # see below. Set both PUID and PGID or neither.
      # - PUID=1000
      # - PGID=1000
      # - UMASK=022

    # Optional: FFmpeg's temp output in RAM.
    tmpfs:
      - /tmp/remuxarr
```

Change the volume paths (`/path/to/...`) to match your host, start it with `docker compose up -d`, and open `http://<your-host-ip>:9191`.

| Container path | What it is for |
| --- | --- |
| `/config` | Settings and database: everything you configure lives here |
| `/media/movies`, `/media/tv` | Your library. The same paths Sonarr and Radarr use inside their own containers make the path translation in Settings simpler, and often unnecessary |
| `/recycle` | Optional. The tracks a job removed, for [reverting a processed file](#reverting-a-processed-file). Must survive restarts, so not under `/tmp` |
| `/downloads` | Optional, and read-only. Your finished downloads, for [Hold Hard-Linked Files](#hard-links-and-seeding) |
| `/tmp/remuxarr` | Optional. FFmpeg's temp output, which the `tmpfs` lines keep in RAM. A file too large for it is written beside the original instead. Leave the lines out if you'd rather not use RAM |

On SELinux hosts (Fedora, RHEL, some Synology setups), append `:Z` to the `/config` and `/recycle` mounts and `:z` to each media mount. [More on the labels](https://github.com/thetvliam/remuxarr/blob/main/docs/docker.md#selinux)

To build the image yourself, see [Building from source](https://github.com/thetvliam/remuxarr#building-from-source).

### Setting your time zone

`TZ` decides **when scheduled work runs**: scheduled scans, and the Plex analyze window. It takes an IANA time zone name, an `Area/City` pair such as `Europe/London` or `America/New_York`, spelled exactly; daylight saving is then automatic. Leave it unset and the container runs on UTC.

The times in the web UI are converted by your browser and look right either way, so check with `docker exec remuxarr date`. [More on time zones, with examples by country](https://github.com/thetvliam/remuxarr/blob/main/docs/docker.md#time-zone)

### Running as another user (PUID, PGID, UMASK)

Remuxarr runs as root unless `PUID` and `PGID` are set. With them set, it starts as root only long enough to give that user the files it keeps for itself, then runs as that user and group from then on. `UMASK` sets the permissions of the new files Remuxarr creates outside your library.

Set both `PUID` and `PGID` or neither: with only one, the container stops and its log says why. Usually they are the user and group that own your media: `stat -c '%u:%g' /path/to/a/file/in/your/library` shows them by number, and on Unraid they are `99` and `100`.

That user has to be able to write to every folder in your library. A job on a file in one it cannot write to fails, with the original left untouched.

**If your Remuxarr already runs as root**, nothing has to change. To switch, follow [the steps](https://github.com/thetvliam/remuxarr/blob/main/docs/docker.md#switching-from-root) rather than only adding the variables: there are folders to check first, and a `--user` to remove if you started it with one.

## First-time configuration

Everything from here happens in the web UI:

1. Go to **Settings → Library & Processing → Library** and set **Media Library Paths** to the container-side paths, such as `/media/movies` and `/media/tv`. It is empty on a fresh install, so nothing happens until you do. Anything Remuxarr should leave alone goes in **Exclude Patterns**, on the same page.
2. If you keep audio/subtitles in a language other than English, set that in **Settings → Library & Processing → Audio / Subtitles** - both default to English.
3. Trigger a scan. **Dry run is on by default** - this first scan shows you exactly what would happen to every file, without touching anything.
4. Review the **Dry Run** tab. Once the planned actions look right, turn dry run off in **Settings → Worker** and scan again: turning it off starts nothing by itself. To try a single file first, turn dry run off, open the file in the Dry Run tab and press **Process Now**.
5. **Auto-start is on by default**, meaning files are processed as soon as that scan queues them. If you'd rather review the queue first, turn this off in **Settings → Worker** before you scan, and press **Resume** when you're ready.
6. Plex, email and the Sonarr/Radarr rescan are all off by default. Each has a switch, under **Settings → Integrations** or, for email, **Settings → Notifications**, and shows the rest of its settings once that is on.

## Hard links and seeding

Everything Remuxarr writes is a new file, even under the same name. If your downloads are hard-linked into the library so that a torrent keeps seeding, processing a file breaks its link: the seeding copy stays exactly as it was, and the two then take their space twice.

**To wait for the download instead,** turn on **Hold Hard-Linked Files** in **Settings → Library & Processing → Library** (off by default). A file with another hard link then stays in the queue, marked HELD, and is processed once the other link is gone.

**When it is released.** On an ordinary Linux disk, within seconds of the download being deleted. Anywhere else, at the next scan.

**On an Unraid user share** it can be released within seconds too. Map your downloads folder into the container (read-only is enough), and add it to **Downloads Folders**, just below that setting, as a container-side path such as `/downloads`. Both containers have to reach the downloads through `/mnt/user`: a deletion made through `/mnt/cache` or `/mnt/disk1`, or on another machine, still waits for a scan.

**Good to know**

- Any other name for the file holds it, such as a second copy linked inside your library, or a backup made with hard links.
- AC3 Forge refuses such a file until the link is gone. A revert or an AC3 Forge undo, which you start yourself, goes ahead and breaks the link.

[The finer points](https://github.com/thetvliam/remuxarr/blob/main/docs/features.md#hard-links) are on the features page.

## Connecting Sonarr and Radarr

Remuxarr can process a file as soon as Sonarr or Radarr imports it, rather than at the next scan. Each needs a webhook for that, and Remuxarr can add it for you:

1. In **Settings → Integrations → Sonarr**, turn on **Enable Sonarr Integration**.
2. Fill in Sonarr's URL and API key, and save.
3. Press **Add Webhook**. It asks for the address where Sonarr finds Remuxarr, and starts with the one you have the page open at, unless that is `localhost`.

Sonarr sends a test to that address, and nothing is added unless the test arrives. Radarr has a button of its own.

**To add it by hand instead,** go to **Settings → Connect** in Sonarr, add a **Webhook**, and set:

- **URL** - `http://<address>:9191/api/webhooks/sonarr`. Use the host port you mapped if it is not 9191, and an address Sonarr can reach: your server's IP, or the container name if both containers are on the same custom Docker network. Not `localhost`.
- **Method** - POST, the default. Username and password stay empty.
- **Triggers** - **On File Import**, **On File Upgrade** and **On Rename**. Remuxarr ignores the rest, so they can stay off.

Radarr is the same, with `http://<address>:9191/api/webhooks/radarr` as the URL. The **Test** button should report success. Imports are ignored until **Media Library Paths** are set.

**Good to know**

- **If Sonarr or Radarr sees your files at different paths** from Remuxarr, set the two Container Paths in **Settings → Integrations → Sonarr** (or Radarr). [How they work](https://github.com/thetvliam/remuxarr/blob/main/docs/sonarr-and-radarr.md#different-paths)
- **Enable Sonarr Integration** also has Remuxarr ask Sonarr to rescan the series after each job, so that Sonarr picks up a file whose name or extension changed. Webhooks are accepted whether it is on or not. Radarr's works the same way.
- **When a conversion changes a video's name,** Remuxarr renames the subtitle files beside it as well, such as `Movie.en.srt` to `Movie.eng.srt`. Sonarr and Radarr would otherwise remove them at their next scan. [Why, and how to have the old names put back](https://github.com/thetvliam/remuxarr/blob/main/docs/sonarr-and-radarr.md#subtitle-files-and-new-names)

## Reverting a processed file

Remuxarr can keep whatever a job removed, so a file can be put back the way it was. It is off by default. To use it, map `/recycle`, as in the [compose example](#docker-compose), then turn on **Keep Removed Tracks** in **Settings → Recycle Bin**: the volume alone does not turn it on.

- **What is kept.** Only the tracks a job removed, never the video.
- **What it costs.** Removed tracks are kept for 7 days, and up to 20GB in all, by default. Both limits are in **Settings → Recycle Bin**.
- **Reverting.** Each entry in **Settings → Recycle Bin** puts its file back: every track, in the original order and container, with the original language tags, titles, flags and attachments. The next scan processes it again if the rule that changed it still applies, so change the rule first, or turn on dry run.
- **When it refuses.** If something else has written to the file since the job, such as Sonarr upgrading the episode, a revert is refused.
- **What can't be reverted.** A file converted from FLV, and a job that takes closed captions out of an MP4, or a Blu-ray's PGS subtitles or LPCM sound out of a TS.

It is for the time when you are still working out what your rules should be. Treat it as a convenience rather than a backup, and do not rely on it as your only route back. [How it works, and what comes back differently](https://github.com/thetvliam/remuxarr/blob/main/docs/reverting.md)

## License

MIT - see [LICENSE](https://github.com/thetvliam/remuxarr/blob/main/LICENSE). To work on the code, see [Development](https://github.com/thetvliam/remuxarr#development) in the README.
