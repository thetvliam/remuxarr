![Remuxarr](https://raw.githubusercontent.com/thetvliam/remuxarr/main/images_and_demo/banner_dark.png)

# Remuxarr

A Dockerized tool for Unraid (and any Docker host) that tidies a Sonarr/Radarr library for better playback - **without ever re-encoding video.** It removes the audio and subtitle tracks you don't want, extracts text subtitles to SRT files beside the video, fixes missing or wrong language tags, and repackages MKV, AVI, TS and FLV files as MP4 for direct play when everything kept already fits, all by lossless stream copy with FFmpeg and MKVToolNix. Every planned change can be previewed, each output is checked before it replaces your file, and with Revert to Original on a processed file can be put back.

This page is the short version. The [README on GitHub](https://github.com/thetvliam/remuxarr#readme) covers everything here in full, the [Unraid guide](https://github.com/thetvliam/remuxarr/blob/main/UNRAID_DEPLOYMENT.md) takes you through an Unraid install, and support is through [GitHub issues](https://github.com/thetvliam/remuxarr/issues).

On this page: [Features](#features) - [Installation](#installation) - [First-time configuration](#first-time-configuration) - [Connecting Sonarr and Radarr](#connecting-sonarr-and-radarr) - [Reverting a processed file](#reverting-a-processed-file)

## Features

- **Language rules** - keep the languages you choose, regional entries such as es-419 or en-GB included, and optionally the original-language audio Sonarr or Radarr records. A track with no language stays, unless you turn on Remove Undefined Audio or Remove Undefined Subtitles, which take it from a file that has a language you keep.
- **Direct play** - MKV, AVI, TS/M2TS and FLV files become MP4 when the video, audio and everything else kept already fit (Prefer MP4 Container, on by default). Otherwise the container stays, and unwanted tracks still go.
- **Subtitles to SRT** - kept text subtitles are extracted beside the video, on by default. An SRT already there, from Bazarr say, is not overwritten by default.
- **Cover art** - the cover image embedded in a video is removed, as some players transcode a file that has one. Turn Remove Cover Art off (it is on by default) if you use embedded covers.
- **Matroska kept whole** - a job that keeps a file Matroska keeps a language's region, chapter editions and tags that FFmpeg would drop.
- **Checked before replacing** - an output that would lose the file's own tags, beyond any you chose to drop, or its Dolby Vision is refused, and the original kept. The same goes when part of the original could not be read, as on a failing disk, or when the output lacks a track it should hold.
- **Leaves things alone** - phone and camera recordings, extras and Plex's optimised versions are skipped, and a processed file keeps its owner and permissions.
- **Waits for a copy to finish** - a file still being copied into the library is left until the copy is over. With Hold Hard-Linked Files on, one hard-linked to a download that is still seeding waits as well.
- **Metadata correction** - fixes missing (`und`) language tags, by itself or by asking you, and Audio Language Review corrects mistagged tracks across the library.
- **Review, not guesswork** - ambiguous files wait for your decision, resolvable in bulk or by a standing policy.
- **Preview and undo** - dry run is on by default, and Revert to Original (off by default, needs a volume) puts a processed file back.
- **AC3 Forge** - adds an AC3 5.1 track for older receivers, made from the AAC 5.1 one, which stays. On files you pick, with an undo. It is the one thing that encodes.
- **Sonarr, Radarr and Plex** - reacts to imports and upgrades by webhook, translates paths between them, and refreshes Plex after each job.
- **Email notifications** - on job failure, with a circuit breaker so a bad setting doesn't flood your inbox.
- **Scheduled scans**, orphaned-file cleanup, abort/pause controls, and a live log viewer, all from the web UI.

[Every feature in detail](https://github.com/thetvliam/remuxarr#features)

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

A Matroska file converted to MP4 keeps its tracks in their order, which audio track is the default, and its show, season, episode, title and release date. It loses what an MP4 cannot hold: fonts, chapter editions after the first, nested chapters, a chapter's names in other languages, and a language's region, so an en-GB track becomes plain English. With Revert to Original on, a revert gives these back.

Some files keep their container even when every track would fit:

- One with Dolby Vision video keeps its container unless Convert Dolby Vision Files to MP4 is on, as whether a player shows Dolby Vision from an MP4 depends on the player.
- One with tags an MP4 cannot hold, such as an IMDB ID, is left as it is by default. **Tags an MP4 Can't Hold** can convert it without them, or keep its container and still remove its unwanted tracks.
- A Matroska whose chapters set the order it plays in stays Matroska, and an AVI or a WMV whose B-frames FFmpeg cannot time correctly for an MP4 keeps its container.

[What a conversion keeps and loses, in full](https://github.com/thetvliam/remuxarr#what-a-conversion-to-mp4-keeps-and-loses)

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

      # Optional: finished downloads. See "Hard links" below.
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
| `/downloads` | Optional, and read-only. Your finished downloads, for [Hold Hard-Linked Files](#first-time-configuration) |
| `/tmp/remuxarr` | Optional. FFmpeg's temp output, which the `tmpfs` lines keep in RAM. A file too large for it is written beside the original instead. Leave the lines out if you'd rather not use RAM |

On SELinux hosts (Fedora, RHEL, some Synology setups), append `:Z` to the `/config` and `/recycle` mounts and `:z` to each media mount. The repository's own [docker-compose.yml](https://github.com/thetvliam/remuxarr/blob/main/docker-compose.yml) has them, with the reasons.

To build the image yourself, see [Building from source](https://github.com/thetvliam/remuxarr#building-from-source).

### Setting your time zone

`TZ` decides **when scheduled work runs**: scheduled scans, and the Plex analyze window. It takes an IANA time zone name, an `Area/City` pair such as `Europe/London` or `America/New_York`, spelled exactly; daylight saving is then automatic. Leave it unset and the container runs on UTC.

The times in the web UI are converted by your browser and look right either way, so check with `docker exec remuxarr date`. [More on time zones, with examples by country](https://github.com/thetvliam/remuxarr#setting-your-time-zone)

### Running as another user (PUID, PGID, UMASK)

Remuxarr runs as root unless `PUID` and `PGID` are set. With them set, it starts as root only long enough to give that user the files it keeps for itself, then runs as that user and group from then on. `UMASK` sets the permissions of the new files Remuxarr creates outside your library.

Set both `PUID` and `PGID` or neither: with only one, the container stops and its log says why. Usually they are the user and group that own your media: `stat -c '%u:%g' /path/to/a/file/in/your/library` shows them by number, and on Unraid they are `99` and `100`. That user has to be able to write to every folder in your library. A job on a file in one it cannot write to fails, with the original left untouched.

**If your Remuxarr already runs as root**, nothing has to change. To switch, follow [the steps in the README](https://github.com/thetvliam/remuxarr#running-as-another-user-puid-pgid-umask) rather than only adding the variables: there are folders to check first, and a `--user` to remove if you started it with one.

## First-time configuration

**Hard links.** Everything Remuxarr writes puts a new file in place of the old one. If your downloads are hard-linked into the library so that a torrent keeps seeding, the link is broken: the seeding copy stays exactly as it was, and the two then take their space twice. To wait for the download instead, turn on **Hold Hard-Linked Files** in **Settings → Library & Processing → Library** (off by default). A file with another hard link then waits in the queue until that link is gone, which the next scan notices. To have it noticed within seconds, map `/downloads` and add it to **Downloads Folders**, just below that setting. [More on hard links](https://github.com/thetvliam/remuxarr#first-time-configuration)

Everything from here happens in the web UI:

1. Go to **Settings → Library & Processing → Library** and set **Media Library Paths** to the container-side paths, such as `/media/movies` and `/media/tv`. It is empty on a fresh install, so nothing happens until you do. Anything Remuxarr should leave alone goes in **Exclude Patterns**, on the same page.
2. If you keep audio/subtitles in a language other than English, set that in **Settings → Library & Processing → Audio / Subtitles** - both default to English.
3. Trigger a scan. **Dry run is on by default** - this first scan shows you exactly what would happen to every file, without touching anything.
4. Review the **Dry Run** tab. Once the planned actions look right, turn dry run off in **Settings → Worker** and scan again: turning it off starts nothing by itself. To try a single file first, turn dry run off, open the file in the Dry Run tab and press **Process Now**.
5. **Auto-start is on by default**, meaning files are processed as soon as that scan queues them. If you'd rather review the queue first, turn this off in **Settings → Worker** before you scan, and press **Resume** when you're ready.
6. Plex, email and the Sonarr/Radarr rescan are all off by default. Each has a switch, under **Settings → Integrations** or, for email, **Settings → Notifications**, and shows the rest of its settings once that is on.

## Connecting Sonarr and Radarr

Remuxarr can process a file as soon as Sonarr or Radarr imports it, rather than at the next scan. Sonarr needs a webhook for that, and Remuxarr can add it for you: under **Settings → Integrations → Sonarr**, turn on **Enable Sonarr Integration**, save Sonarr's URL and API key, then press **Add Webhook**. The address it asks for is where Sonarr finds Remuxarr, and starts as the one you have the page open at, unless that is `localhost`. Sonarr sends a test to it, and nothing is added unless the test arrives. Radarr has a button of its own.

To add it by hand instead, go to **Settings → Connect** in Sonarr, add a **Webhook**, and set:

- **URL** - `http://<address>:9191/api/webhooks/sonarr`. Use the host port you mapped if it is not 9191, and an address Sonarr can reach: your server's IP, or the container name if both containers are on the same custom Docker network. Not `localhost`.
- **Method** - POST, the default. Username and password stay empty.
- **Triggers** - **On File Import**, **On File Upgrade** and **On Rename**. Remuxarr ignores the rest, so they can stay off.

Radarr is the same, with `http://<address>:9191/api/webhooks/radarr` as the URL. The **Test** button should report success. Imports are ignored until **Media Library Paths** are set.

**If Sonarr or Radarr sees your files at different paths** from Remuxarr, set the two Container Paths under **Settings → Integrations → Sonarr** (or Radarr), which show while **Enable Sonarr Integration** is on. Once filled in, webhooks use them whether it is on or not.

**Enable Sonarr Integration** also has Remuxarr ask Sonarr to rescan the series after each job, so Sonarr picks up a file whose name or extension changed. Webhooks are accepted whether it is on or not. Radarr's works the same way.

**Subtitle files when a conversion changes a file's name.** Remuxarr renames the ones beside the video as well (`Movie.en.srt` becomes `Movie.eng.srt`), as Sonarr and Radarr would otherwise remove them at their next scan. [Why, and how to have the old names put back](https://github.com/thetvliam/remuxarr#connecting-sonarr-and-radarr)

## Reverting a processed file

Remuxarr can keep whatever a job removed, so a file can be put back the way it was. It is off by default. To use it, map `/recycle`, then turn on **Keep Removed Tracks** in **Settings → Recycle Bin**: the volume alone does not turn it on.

- **What is kept.** Only the tracks a job actually removed - never the video.
- **What it costs.** Removed tracks are kept for 7 days, and up to 20GB in all, by default. Both limits are in **Settings → Recycle Bin**.
- **Reverting.** Each entry in **Settings → Recycle Bin** puts its file back: every track, in the original order and container, with the original language tags, titles, flags and attachments. The next scan processes it again if the rule that changed it still applies, so change the rule first, or turn on dry run.
- **When it will refuse.** If something else has written to the file since the job, such as Sonarr upgrading the episode, a revert is refused. A file converted from FLV cannot be reverted at all, nor can one that was a TS or M2TS with PGS subtitles or LPCM sound from a Blu-ray.

It exists for the period while you are still working out what your rules should be. Treat it as a convenience rather than a backup, and do not rely on it as your only route back. [How it works, and its limitations](https://github.com/thetvliam/remuxarr#reverting-a-processed-file)

## License

MIT - see [LICENSE](https://github.com/thetvliam/remuxarr/blob/main/LICENSE). To work on the code, see [Development](https://github.com/thetvliam/remuxarr#development) in the README.
