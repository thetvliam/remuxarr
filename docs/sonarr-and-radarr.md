# Connecting Sonarr and Radarr

How imports reach Remuxarr as they happen, what to set when the programs see your files at different paths, and what happens to subtitle files. The short version is in the [README](../README.md#connecting-sonarr-and-radarr).

**On this page:** [Add the webhook](#add-the-webhook) · [Add it by hand](#add-it-by-hand) · [Which imports are processed](#which-imports-are-processed) · [Different paths](#different-paths) · [A rescan after each job](#a-rescan-after-each-job) · [Subtitle files and new names](#subtitle-files-and-new-names)

## Add the webhook

Remuxarr can process a file as soon as Sonarr or Radarr imports it, rather than at the next scan. Each needs a webhook for that, and Remuxarr can add it for you:

1. In **Settings → Integrations → Sonarr**, turn on **Enable Sonarr Integration**.
2. Fill in Sonarr's URL and API key, and save.
3. Press **Add Webhook**. It asks for the address where Sonarr finds Remuxarr, and starts with the one you have the page open at, unless that is `localhost`.

Sonarr sends a test to that address, and nothing is added unless the test arrives. Radarr has a button of its own.

## Add it by hand

In Sonarr, go to **Settings → Connect**, add a **Webhook**, and set:

- **URL** - `http://<address>:9191/api/webhooks/sonarr`. Use the host port you mapped if it is not 9191, and an address Sonarr can reach: your server's IP, or the container name if both containers are on the same custom Docker network. Not `localhost`, which inside Sonarr's container is Sonarr itself.
- **Method** - POST, the default. Username and password stay empty.
- **Triggers** - **On File Import**, **On File Upgrade** and **On Rename**. Remuxarr ignores the rest, so they can stay off.

Radarr is the same, with `http://<address>:9191/api/webhooks/radarr` as the URL. The **Test** button should report success.

- **On Rename** is what keeps a renamed file's record, history and revert point with it.
- **On Import Complete** does no harm if you have it on. It repeats files that On File Import has already sent.

## Which imports are processed

- **Before Media Library Paths are set** (**Settings → Library & Processing → Library**), imports are ignored. A webhook added first does nothing until the library is configured.
- **From a folder outside all of them,** an import is still processed. A warning in the container log names the file, so you can add its folder.

## Different paths

Sonarr may report `/data/TV/...` where Remuxarr sees `/media/tv/...`. If so, set the two Container Paths in **Settings → Integrations → Sonarr**:

- `/data/TV` as **Sonarr's Container Path**;
- `/media/tv` as **Remuxarr's Container Path for TV**.

Radarr has the same two, for movies. If the programs use the same paths, leave them empty.

The same two paths are how Remuxarr finds which series or movie a file belongs to when a scan, rather than a webhook, found it.

They show while **Enable Sonarr Integration** is on. Once filled in they stay in view, and webhooks use them whether it is on or not.

## A rescan after each job

**Enable Sonarr Integration** also has Remuxarr ask Sonarr to rescan the series after each job, so that Sonarr picks up a file whose name or extension changed. Radarr's works the same way.

Webhooks are accepted whether it is on or not. If they are all you want, it can be turned off again once yours is there.

## Subtitle files and new names

When a conversion changes a video's name, as from `Movie.mkv` to `Movie.mp4`, Remuxarr renames the subtitle files beside it as well.

### Why

Sonarr and Radarr record each subtitle file beside an episode or movie by its path alone. Their next scan, the one Remuxarr asks for or their own, finds the video's old name gone. Every subtitle still at a name they linked to it then goes to their Recycle Bin, or is deleted if no Recycle Bin is set.

So each subtitle file that was beside the video before the conversion gets the other form of its language code. Sonarr then drops its old record without recycling anything, and links the renamed file to the new video. A revert that changes the extension back does the same.

### The new names

| Before | After |
| --- | --- |
| `Movie.en.srt` | `Movie.eng.srt` |
| `Movie.eng.srt` | `Movie.en.srt` |
| `Movie.de.srt` | `Movie.ger.srt` |
| `Movie.es-419.srt` | `Movie.spa.srt` |

- The three-letter code is the ISO 639-2/B one, which Plex's documentation names.
- A region is left out of the three-letter name, as Jellyfin reads no language from a three-letter code with a region.
- A subtitle the job extracts keeps its name, as Sonarr has never seen it.
- A revert gives a renamed subtitle its own name back, as it restores the file that name belonged to.

### Having the old names put back

Turn on **Restore Renamed Subtitle Files** in **Settings → Maintenance & Logs → Scheduled Scans**. It is off by default. Each scheduled scan then puts the original names back, once two things are true:

- Sonarr or Radarr reports the file at its new name;
- at least half an hour has passed since the rename.

Before their scan, the original name is still the one they hold for the old file. This needs **Enable Sonarr Integration**, or Radarr's, so a file neither of them manages keeps the new names.

### What is not renamed

- A subtitle whose name has no language code, or `und`, or a language with no two-letter code. It keeps its name, and the container log names it.
- A subtitle not named after the video.
- Any other file Sonarr links the same way, such as an `.nfo` or a thumbnail, as players read those names exactly.
