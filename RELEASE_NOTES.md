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

- PUID, PGID and UMASK. Set PUID and PGID to run Remuxarr as that user and group, such as 99 and 100 for Unraid's nobody and users, and UMASK to set the permissions of the new files it creates outside your library, such as the recycle bin's. At every start, before it stops being root, Remuxarr gives that user its database, its recycle bin and its temp folder, so an install that has always run as root carries on working; nothing in your library is changed by this. Leave both unset and nothing changes: Remuxarr runs as root, as before. Setting only one of the two stops the container, with a message in its log saying which is missing. Running as another user has one cost: a processed file whose owner is someone other than that user belongs to that user afterwards, with a line in the log saying so, because only root can give a file to another owner. If you run the container with `--user`, change to PUID and PGID: `--user` still works, but only if the database, recycle bin and temp folder already belong to that user. The Unraid template now offers PUID 99, PGID 100 and UMASK 000, under Advanced View; updating does not add them to a container you set up before, so add them yourself. Before switching, check that the user can write to every folder in your library: a job on a file in a folder it cannot write to fails, leaving the original untouched. Step-by-step instructions for an install that already runs as root, and for going back, are in UNRAID_DEPLOYMENT.md under Running as nobody:users, and in the README under Running as another user.

## Changed

- Web pages on other sites can no longer use Remuxarr through your browser. Before, any page opened by someone on your network could read Remuxarr's settings, including your Sonarr and Radarr API keys and Plex token, and change them, and could pause the worker, clear the database, start a revert, abort a job, upload a backup to be imported or send a made-up Sonarr or Radarr event. Remuxarr now refuses those, and says so in its log. Remuxarr's own pages are unaffected, and so are Sonarr, Radarr and anything that calls Remuxarr from a server or a script. A page on another address that called Remuxarr from your browser, such as a dashboard widget that does so, will stop working.
- A subtitle you name in Subtitle Language Review now goes by Keep Subtitle Languages, as an audio track named in Audio Language Review already does: named in a language the list doesn't hold, one still inside the video is removed by the job your answer queues, and one already extracted to a file beside the video is deleted at once (the Review page says how many it deleted; with revert on, a revert brings the track back, and a file you have changed since its job wrote it is renamed instead). A later change to the list applies at the next Re-check Scanned Files. It used to be kept whatever the list said. Keep Forced Subtitles still keeps a forced subtitle. Under Always Fix, naming one of a file's two untagged subtitles now tags the other with Primary Language in the same job; name both together to choose each yourself.
- The Review page's subtitle cards show a track's region or script beside its language where the file records one, such as spa (es-419) and spa (es-ES), and whether it is forced, so two Spanish subtitles from one release no longer look the same, and files whose subtitles differ only in region are now separate cards. A card already waiting shows it after Re-check Scanned Files, or after Force Full Rescan if one still doesn't.
- A file sent to review because of image-based subtitles or embedded fonts now says which setting asked: Image-Based Subtitle Handling or Embedded Font Handling, set to Always ask. A job or AC3 Forge run that fails because no revert point could be recorded now says that Fail Jobs That Cannot Be Reverted is on.
- The ⚙ button at the right of the header is gone. It opened a box for pointing the page at a different server address until the next reload. The page now always uses the address in your browser's address bar, as it did unless that box was used.

## Fixed

- Removing a job from the queue with its × button now says why when it is refused: the job has started in the meantime, or it is no longer in the queue. It used to say "Failed to remove item" every time.
