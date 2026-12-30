# Docker settings

The time zone, running as another user, and SELinux, in full. The short versions are in the [README](../README.md#docker-compose), with the compose example they belong to. For Unraid, see the [Unraid guide](../UNRAID_DEPLOYMENT.md).

**On this page:** [Time zone](#time-zone) · [Running as another user](#running-as-another-user) · [SELinux](#selinux)

## Time zone

`TZ` sets the container's own clock, and that clock decides when scheduled work runs:

- the scan times in **Settings → Maintenance & Logs → Scheduled Scans**;
- the analyze window in **Settings → Integrations → Plex Analyze Backlog**, 02:00-06:00 by default.

Leave `TZ` unset and the container runs on UTC, so a window you meant for the small hours lands wherever UTC puts it. 02:00-06:00 UTC is 22:00-02:00 in New York in summer, and the afternoon in Sydney.

### Check that it worked

After starting the container, run `docker exec remuxarr date`. Nothing in the web UI will look wrong if `TZ` is.

The times in the log viewer and in job history are stored in UTC and converted by your browser, so they read correctly in your own zone either way. The only sign of a wrong `TZ` is a scan starting at the wrong end of the evening.

### What to set it to

An IANA time zone name, which is an `Area/City` pair. It is not a country name, an abbreviation like `EST`, or an offset like `GMT+1`. Pick the listed city closest to you within your own country. Large countries have several, because their regions follow different daylight-saving rules.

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

- **The city is only a label.** `Europe/London` is right for all of Scotland, Wales and Northern Ireland too, as the city names the rules that region follows.
- **Spelling is exact.** Names are case-sensitive and use underscores, so `America/New_York` works, and `america/new_york` or `America/New York` do not.
- **Daylight saving is automatic.** That is the whole reason to use a name instead of a fixed offset: the clock shifts itself on the right dates.
- **Avoid `Etc/GMT±N` values.** Their signs are the other way round from what you would expect: `Etc/GMT+5` is UTC−5.

To find your own, run `timedatectl list-timezones` on a Linux host.

**On Unraid,** set the container's **TZ** variable. Unraid's own **Settings → Date & Time** shows your zone, but governs the host and not the container.

## Running as another user

Remuxarr runs as root unless `PUID` and `PGID` are set. With them set, it starts as root only long enough to give that user the files it keeps for itself, then runs as that user and group from then on.

Set both or neither. With only one set, or a value that is not a number, the container stops and its log says why.

### Which IDs to use

Usually the user and group that own your media, so that the files Remuxarr writes belong to the same user as the ones Sonarr, Radarr and Plex write.

On the host, `stat -c '%u:%g' /path/to/a/file/in/your/library` shows them by number, and `id <username>` shows a user's. On Unraid they are `99` and `100`: see the [Unraid guide](../UNRAID_DEPLOYMENT.md#running-as-nobodyusers-puid-and-pgid).

### What it gives that user

At every start:

- the folder mapped to `/config`, and the database files in it (`remuxarr.db` and the files named after it);
- the folder mapped to `/recycle`, if there is one, and the revert data in it;
- the temp folder, `/tmp/remuxarr`.

Only those, by name: nothing else in those folders, nothing in your library, and nothing a symlink points to. The container's log says so on each start, in a line beginning `Remuxarr entrypoint: running as`.

### UMASK

`UMASK` sets the permissions of the new files Remuxarr creates outside your library, such as the recycle bin's revert data and its temp files. Unset, the umask is left as the container starts with it.

It changes neither the database, which SQLite creates writable only by its owner whatever the umask, nor files in your library, which keep the permissions of the file they came from.

### Switching from root

If your Remuxarr already runs as root, nothing has to change. Without `PUID` and `PGID` it runs as root, exactly as before. To switch:

1. Add `PUID` and `PGID`, and `UMASK` if you want one, under `environment:` in your `docker-compose.yml`, as in the [README's example](../README.md#docker-compose), or as `-e PUID=1000 -e PGID=1000` to `docker run`.
2. If you started the container with `--user` (`user:` in compose), remove it. A container started that way never runs as root, so it cannot give itself its files, and ignores `PUID` and `PGID`. An install that ran as root before then fails to start, because its database still belongs to root.
3. Check that the user can write to every folder in your library, as below.
4. Recreate the container: `docker compose up -d`, or remove and re-run it with `docker run`. A restart alone keeps the old environment.
5. Check the log (`docker logs remuxarr`) for the line beginning `Remuxarr entrypoint: running as`. Then check that **Settings → Recycle Bin** does not say the recycle bin is unavailable, if you use it, and that the next job runs.

Your settings, queue, history and revert points stay as they were, and the change itself touches nothing in your library.

### Folders that user can't write to

Remuxarr writes a processed file next to the original before swapping them. A job on a file in a folder that user cannot write to therefore fails, with the original left untouched and the message `Failed staging output to destination (originals untouched)`.

To find such folders, run this on the host, with your IDs and your library's path:

```bash
find /path/to/your/library -type d ! -uid 1000 ! \( -gid 1000 -perm -g+w \) ! -perm -o+w
```

It lists the folders that do not belong to that user, are not writable by that group and are not writable by everyone. Give each one it lists to the user: `chown 1000:1000 "<folder>"`.

Files that belong to root need nothing: in a folder the user can write to, a job on one works. A library Remuxarr worked on before 23 November 2026 will have some, as versions before then left every file they wrote belonging to root.

### Who owns a processed file

Remuxarr gives each file it writes the owner, group and permissions of the file it came from, but changing a file's owner needs root. Running as another user:

- a processed file that already belonged to that user still does;
- one that belonged to anyone else now belongs to that user, and the log has a line saying it could not give the file its old owner.

### Going back to root

Remove both `PUID` and `PGID` and recreate the container. Root can read and change everything the other user left behind, so nothing else is needed.

## SELinux

On SELinux hosts (Fedora, RHEL, some Synology setups), append `:Z` to the `/config` and `/recycle` mounts and `:z` to each media mount.

- The media mounts are shared with your Sonarr, Radarr and Plex containers, so they must have the lowercase, shared label.
- The downloads mount is shared too, and already ends in `:ro`, so it becomes `:ro,z`.

The labels do nothing on hosts without SELinux, such as stock Unraid. The repository's own [docker-compose.yml](../docker-compose.yml) has them on every mount.
