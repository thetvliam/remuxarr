# Remuxarr — Unraid Deployment Guide

## 1. Add the container

### From Community Apps

1. Open the **Apps** tab, search for **Remuxarr** and install it. The port,
   paths and variables below are filled in from Remuxarr's template.
2. Change the **Movies** and **TV Shows** paths to your own shares.
3. Fill in **TZ** with your IANA time zone, e.g. `Europe/London`. It is empty
   to begin with, which means UTC; step 6 below says what that affects.
4. Leave the rest as it is, or see the notes below on `/recycle` and
   `/downloads`, which are optional. `/recycle` is mapped to begin with and
   `/downloads` is not.
5. Click **Apply**.

### By hand

1. Go to the **Docker** tab.
2. Click **Add Container**.
3. Fill in these fields directly:

   | Field | Value |
   |---|---|
   | Name | `Remuxarr` |
   | Repository | `thetvliam/remuxarr:latest` |
   | Network Type | `Bridge` |

4. Add these path mappings (**Add another Path, Port, Variable, or
   Device**). The last two are optional:

   | Container Path | Host Path |
   |---|---|
   | `/config` | `/mnt/user/appdata/remuxarr/config` |
   | `/media/movies` | your movies share, e.g. `/mnt/user/Media/Movies` |
   | `/media/tv` | your TV share, e.g. `/mnt/user/Media/TV` |
   | `/tmp/remuxarr` | `/tmp/remuxarr-temp` (RAM-backed on Unraid — avoids writing FFmpeg's intermediate output to your array) |
   | `/recycle` | `/mnt/user/appdata/remuxarr/recycle` — optional, see below |
   | `/downloads` | your finished downloads, e.g. `/mnt/user/Media/Downloads` — optional, **Access Mode** `Read Only`, see below |

   `/recycle` is the recycle bin, which makes **revert to original**
   possible: it stores the audio and subtitle tracks a job removed, so a
   file can be put back the way it was. Only the removed tracks are kept,
   never the video, so it is normally a small fraction of each file —
   defaults are a 7 day / 20GB window, both changeable in Settings.

   Mapping it is not enough on its own: turn on **Keep Removed Tracks** in
   **Settings → Recycle Bin** as well, which is off by default. Leave it
   unmapped and the recycle bin stays off and tells you why.
   Do **not** point it anywhere under `/tmp`: that is RAM-backed on Unraid,
   so the whole retention window would disappear on reboot.

   **If you use the CA Appdata Backup plugin**, add `recycle` to its exclusion
   list for this container. It sits under `appdata` so the plugin will take it
   otherwise, and at the default 20GB ceiling that is 20GB of recoverable
   track data in every backup. Nothing is lost by excluding it: the recycle
   bin is a short retention window for undoing a rule you got wrong, not a
   backup, and the files it protects are still in your library.

   `/downloads` is only for **Hold Hard-Linked Files**, which keeps a file
   waiting in the queue while a download it is hard-linked to still seeds.
   With it mapped, and `/downloads` added to **Downloads Folders** in
   **Settings → Library & Processing → Library**, the file is released
   within seconds of the download being deleted. Without it, the next scan
   releases it. Remuxarr only watches the folder.

   Both this path and the one your download client uses have to start with
   `/mnt/user`. A download deleted through `/mnt/cache` or `/mnt/disk1` is
   not reported on the user share, and waits for a scan. Updating Remuxarr
   does not add the mapping to a container you already have: edit it and
   add the path by hand.

5. Add one port mapping:

   | Container Port | Host Port |
   |---|---|
   | `9191` | `9191` (or whichever host port you prefer) |

6. Add one variable:

   | Variable | Value |
   |---|---|
   | `TZ` | your IANA time zone, e.g. `Europe/London` |

   Unraid does not pass a time zone to containers — its own **Settings →
   Date & Time** governs the host, not the container — so without this the
   container runs on UTC. That decides when **scheduled scans** and the
   **Plex analyze window** fire, so an overnight window set to 02:00-06:00
   would run 02:00-06:00 UTC. It does not affect the timestamps you see in
   the app: those are converted by your browser and read correctly either
   way, which is exactly why a wrong time zone here is easy to miss.

   `docker exec Remuxarr date` after starting confirms it took effect.

7. Add three more variables, so Remuxarr runs as Unraid's `nobody:users`
   rather than as root:

   | Variable | Value |
   |---|---|
   | `PUID` | `99` |
   | `PGID` | `100` |
   | `UMASK` | `000` |

   These are the values Unraid's Sonarr and Radarr templates use, so the
   files Remuxarr writes belong to the same user as everything else in your
   library. Set both `PUID` and `PGID`, or neither: leave both out and
   Remuxarr runs as root, and with only one set the container stops and
   its log says which is missing. See
   [Running as nobody:users](#running-as-nobodyusers-puid-and-pgid) below
   for what they change.

8. Click **Apply**. Unraid pulls the image and starts the container — the
   first pull can take a minute or two.

## 2. First-time configuration

This part is identical no matter how you deployed Remuxarr — it all happens
in the web UI, not in Unraid itself.

1. Open `http://<your-unraid-ip>:9191` (or whichever port you set above).
2. Go to **Settings → Library & Processing → Library** and set your scan
   paths — this is empty by
   default, deliberately, so nothing happens until you point it somewhere.
   Use the *container-side* paths: `/media/movies` and `/media/tv` (these
   are what the app itself sees, regardless of what your actual Unraid
   share paths are called).
3. If you keep audio/subtitles in a language other than English, set that
   in **Settings → Library & Processing → Audio** / **→ Subtitles** —
   defaults to English.
4. Trigger a scan. **Dry run is on by default** — this first scan shows you
   exactly what would happen to every file, without touching anything.
5. Review the **Dry Run** tab. Once the planned actions look right, turn
   dry run off in **Settings → Worker** and scan again. Turning it off
   starts nothing by itself: the next scan queues those files for real, and
   they are processed as they are queued.
6. Plex, email notifications and the Sonarr/Radarr rescan are off by
   default. Each has a switch in Settings, and shows the rest of its
   settings once that is on.
7. To have Sonarr and Radarr send each import to Remuxarr as it happens,
   turn each one on under **Settings → Integrations**, save its URL and API
   key, and press **Add Webhook**. To add them by hand instead, add a
   **Webhook** in each, under **Settings → Connect**. The URLs are
   `http://<your-unraid-ip>:9191/api/webhooks/sonarr` and
   `http://<your-unraid-ip>:9191/api/webhooks/radarr` (with the port you
   set above), and the triggers to tick are **On File Import**, **On File
   Upgrade** and **On Rename**. [Connecting Sonarr and
   Radarr](docs/sonarr-and-radarr.md) covers the Container Paths and the rest.

## Updating

Standard Unraid update flow — no manual steps needed. When a new image is
published, Unraid's Docker tab shows an update available for the container
the same way it does for any other app; click it to pull and restart. Your
config and database live in the persistent `/config` volume, untouched by
this process.

## Running as nobody:users (PUID and PGID)

Remuxarr runs as root unless `PUID` and `PGID` are set. With them set, it
starts as root only long enough to give that user the files it keeps for
itself, then runs as that user and group from then on. What it gives, at
every start:

- the `config` folder, and the database files in it (`remuxarr.db` and the
  files named after it);
- the recycle bin folder, if you mapped one, and the revert data in it;
- the temp folder, `/tmp/remuxarr-temp` on the host.

Only those, by name: nothing else in those folders, nothing in your
library, and nothing a symlink points to. The container's log says so on
each start, in a line beginning `Remuxarr entrypoint: running as 99:100`.

`UMASK` sets the permissions of the new files Remuxarr creates outside your
library: with `000`, the revert data and temp files can be read and
written by anyone. It does not change the database, which SQLite creates
writable only by its owner whatever the umask, and it does not change
files in your library, which keep the permissions of the file they came
from either way.

### If your Remuxarr already runs as root

Nothing has to change. A container without `PUID` and `PGID` runs as root,
exactly as before.

To run it as `nobody:users` from now on:

1. On the **Docker** tab, click Remuxarr's icon and choose **Edit**.
2. Add the three variables yourself. Updating the image or the template
   does not add them to a container you set up before they existed.
   Switch on **Advanced View** at the top right first, so you can see
   them once added.
3. Add each one with **Add another Path, Port, Variable, or Device**:
   **Config Type** `Variable`, **Key** `PUID`, **Value** `99`; then
   `PGID` with `100`; then `UMASK` with `000`. The name you give each one
   does not matter; the key does.
4. If **Extra Parameters** contains `--user` (for instance
   `--user 99:100`, a way of running as another user before these
   variables existed), remove it. A container started with `--user`
   never runs as root, so it cannot give itself its files and ignores
   `PUID` and `PGID`: an install that ran as root before then fails to
   start, because its database still belongs to root.
5. Check that `nobody:users` can write to every folder in your library.
   Remuxarr writes a processed file next to the original before swapping
   them, so a job on a file in a folder `nobody:users` cannot write to
   fails, with the original left untouched and the message
   `Failed staging output to destination (originals untouched)`. In the
   Unraid terminal, with your media share in place of `/mnt/user/Media`:

   ```bash
   find /mnt/user/Media -type d ! -uid 99 ! \( -gid 100 -perm -g+w \) ! -perm -o+w
   ```

   It lists the folders that do not belong to `nobody`, are not
   writable by the `users` group and are not writable by everyone. If it
   lists any, give each one to `nobody:users`:

   ```bash
   chown 99:100 "/mnt/user/Media/the folder it listed"
   ```

   Files that belong to root need nothing: in a folder `nobody:users` can
   write to, a job on one works (see below). A library Remuxarr worked
   on before 23 November 2026 will have some, as versions before then
   left every file they wrote belonging to root.
6. Click **Apply**. Unraid recreates the container with the same folders
   and settings.
7. Open the container's log (click the icon, **Logs**) and look for the
   line beginning `Remuxarr entrypoint: running as 99:100`. Then, in
   Remuxarr, check that **Settings → Recycle Bin** does not say the recycle
   bin is unavailable, if you use it, and that the next job runs.

Everything else stays as it was: your settings, queue, history and revert
points are in the same database, and the files in your library are not
touched by the change itself.

What a job does afterwards differs in one way. Remuxarr already gives each
file it writes the owner, group and permissions of the file it came from,
but changing a file's owner needs root. Running as `nobody:users`, a
processed file that belonged to `nobody:users` still does; one that
belonged to root or to anyone else now belongs to `nobody:users`, and the
log has a line saying it could not give the file its old owner. On a
library that Unraid's own apps wrote, files normally belong to
`nobody:users` already.

### Going back to root

Clear both `PUID` and `PGID` (or delete both) and click **Apply**. Root can
read and change everything the `nobody:users` container left behind, so
nothing else is needed. Clearing only one of them stops the container,
with a message in the log saying which one is missing.

## Quick reference

```
Name:       Remuxarr
Image:      thetvliam/remuxarr:latest
Network:    Bridge
Port:       9191  →  9191/tcp   (host port is your choice)

Paths:
  /mnt/user/appdata/remuxarr/config  →  /config          (rw)
  <your movies share>                →  /media/movies    (rw)
  <your TV share>                    →  /media/tv        (rw)
  /tmp/remuxarr-temp                 →  /tmp/remuxarr    (rw)
  /mnt/user/appdata/remuxarr/recycle →  /recycle         (rw, optional)
  <your finished downloads>          →  /downloads       (ro, optional)

Variables:
  TZ = <your IANA zone>              e.g. Europe/London
                                     (empty means UTC, which changes when
                                      scheduled scans run)
  PUID  = 99                         Unraid's nobody
  PGID  = 100                        Unraid's users
  UMASK = 000                        (no PUID or PGID means root)
```
