# Generated test library and explorer

Two tools for finding behaviour nobody planned, outside the test suite:

- `make_test_library.sh` builds a small library of unusual media across
  MKV, MP4, M4V, MOV, AVI, TS, M2TS, WMV, FLV and WebM, with PGS,
  VobSub, DVB, ASS, WebVTT, mov_text and FLV caption subtitles, fonts, cover art,
  chapters, untagged and two-letter language tags, non-UTF-8 subtitles,
  corrupt AAC packets, creation dates (a Matroska's to the microsecond, as
  mkvmerge writes it, and an MP4's), Dolby Vision (Profile 5 and 8.1 in
  Matroska, Profile 5 in MP4), tags FFmpeg cannot write into an MP4 (an IMDB
  and a TMDB ID in a Matroska, a key of its own in an MP4), regional
  languages (en-GB beside en-US, es-419 beside es-ES), two chapter editions
  with a nested chapter and names in two languages, tags at the collection
  level and aimed at a chapter, cover art ahead of a font, a series episode
  with English audio from Britain twice, series tags and chapters named in
  two languages, a Matroska that converts to MP4 with nothing dropped, one
  with a font and no subtitle, a Matroska mkvmerge made of an MP4 with a
  comment, one whose title and comment are in English, one whose German AC3
  is like the track AC3 Forge makes of the English one, an MP4 tagged like an
  iTunes series episode, with two genres and episode 300, a Matroska FFmpeg
  made of an MP4, with that file's brands as tags, four films mkvmerge took
  from an AVI and stored as the AVI did (Xvid with B-frames, the same with its
  sound late, with packed ones, and H.264), a Blu-ray's TS whose PGS and LPCM an
  earlier version left without a label, an encrypted MP4, an audio-only file and
  a zero-byte one.
  Some files are put together with mkvmerge or edited with mkvpropedit, as
  FFmpeg cannot write what they hold, so building the library needs MKVToolNix
  as well. A
  folder layout of copies covers the extras rules, an existing sidecar and an
  output name that is already taken. The comment above each `fNN` function
  says what that file is built to exercise.
- `explore.py` runs a library through Remuxarr's real scan, queue and worker
  under many settings profiles, answers every review the way the profile
  says, reverts every file it can, and reports anything that breaks a rule
  that should hold whatever the settings are.

`tests/sample_library` is a different thing: an ffprobe snapshot of real
files that the suite checks decisions against on every run. Nothing here
replaces it.

## Running it

From the repository root, with the app's Python dependencies installed and
the FFmpeg the Dockerfile pins first on `PATH` (other versions read some of
these files differently):

```
tools/testlib/make_test_library.sh /tmp/testlib
python tools/testlib/explore.py /tmp/testlib -j 2
```

`--list-profiles` prints every profile's settings, `--profile NAME` runs
only that one (repeatable), and `--keep` keeps every profile's processed
copy rather than only those with findings. Results go to
`remuxarr-testlib-runs` in the system temp folder unless `--out` says
otherwise, so a run from the repository root leaves the checkout alone.

Building the library takes seconds; a full run takes far longer, and has
varied severalfold between sandboxes with the same two CPUs. Time a run
where you work, and use `--profile` to run one profile while iterating. It
has not been tried inside the Remuxarr container, and the image does not
include `tools/`.

The exit status is 0 when nothing was found, 1 when something was, and 2
when a profile could not run at all (its `run.log` says why).

## What a run touches

Each profile runs in its own process on its own copy of the library, with
its own database, temp folder and recycle folder under `--out`. The child
process points the app's `DATABASE_PATH`, `TEMP_DIR` and `RECYCLE_DIR` there
before importing it, and stops if any of them is not the scratch copy. Dry
run is turned off in that copy, so the worker really rewrites the copied
files. The library you pass in is only read.

## Profiles

`default` is the app's own defaults. The pairwise profiles, `p01` onwards,
vary the settings below and the runner's three choices, so that every pair
of values of any two of them appears together in at least one profile. All
combinations would be far too many to run; the pairwise set is checked for
full coverage each time it is built. Only pairs are covered, and a pair
need appear in only one profile, so a file converted only under one pair of
values can be converted in very few profiles, one that needs three or more
settings at once in none, and adding a setting can change which. The Dolby
Vision Matroska files (Prefer MP4 Container with Convert Dolby Vision Files
to MP4) and the anime Matroska with fonts have both been such files. Each
profile's `files` in `summary.json` give every file's `output`, so check
there which profiles convert a file before relying on a run to cover it.

`prefer_mp4_container`, `convert_dolby_vision_to_mp4`, `mp4_lost_tag_handling`,
`remove_cover_art`, `add_faststart_to_mp4`,
`fix_undefined_language`, `fix_undefined_language_audio`, `keep_default_audio`,
`keep_forced_subtitles`, `remove_undefined_audio`,
`remove_undefined_subtitles`, `extract_text_subtitles_to_srt`,
`existing_srt_handling`, `image_subtitle_handling`,
`font_attachment_handling`, `keep_audio_languages`,
`keep_subtitle_languages`, `skip_extras`, `revert_enabled`.

The runner's choices, which are not app settings and are kept out of what
each profile writes: `_subtitle_answer` (keep, remove or extract), given to
every flagged track of a subtitle review, falling back to keep where the app
refuses it; and `_language_answer` (ignore, `eng` or `jpn`), given to every
audio and subtitle language question; and `_forge_undo` (yes or no), whether
to undo each AC3 Forge job after it runs. The default profile keeps,
ignores and does not undo.

`r01` is a fixed profile run beside the pairwise ones: Keep Audio
Languages `en-GB`, Keep Subtitle Languages `en-GB` and `es-419`, Matroska
kept, subtitles left in the file and revert on, for check 35. `r02` is the
same converting to MP4, with subtitles extracted, as a kept text subtitle
holds a file in Matroska: an MP4 holds no region, so file 42's two
English tracks from Britain come back plain, and check 7 shows a rescan
keeps both. File 67 has English with no region beside German, so nothing the
list names, and check 7 shows that one job settles it. A regional value added to the varied lists instead would
rebuild every profile.

Each profile is checked against the app's settings schema before it runs,
so a setting or value the app no longer has stops the run instead of being
stored and ignored.

Not covered yet: Original Language
Audio, which needs an original language from Sonarr or Radarr; more than one
job at a time; and the Plex, Sonarr, Radarr and email paths.

## Through a setting profile

`--via-profile` hands each run the same settings another way: in a setting
profile for the library (`app/core/profiles.py`), saved as a person saves one,
with each of them on something else in the main settings, which there keep no
language that any file has. So a place in the app that decides about a file by
the main settings comes out differently. Run it into a folder of its own
(`--out`) and compare `summary.json` with that of a run without it: every
figure, and each file's `status`, `output` and `actions`, have to be the same.
Here "profile" has both meanings at once: a run's set of settings, as everywhere
in this file, and the app's own for a library.

With one of the eight places at a time left on the main settings, `p04`, `p08`
and `p12` showed five: a scan, a job, an answered review, its preview and AC3
Forge. No run reaches the other three: whether Ask Again is offered, and what
a language does to a subtitle that is a file already, given after its job or
during it. `tests/test_setting_profiles.py` has a test for each of the eight.

## The checks

1. Every job ends as success, review or skipped, and nothing logs an
   exception. A scan error is expected only on a file ffprobe cannot read.
   A job refused because its output would lose some of the file's own tags
   is an accepted loss (below), unless one of them is `creation_time`, the
   date the file says it was made: a job writes it back, so losing it is a
   finding. A Matroska dated to the microsecond was refused that way by
   every conversion to MP4 (issue #61). It is a finding too when the job
   wrote an MP4 and the tags an MP4 would lose were known before it ran
   (the file's `mp4_lost_tags` column holds a list, not null): Tags an MP4
   Can't Hold decides about those, so a job should never meet them, and
   the refusal is left to stop only what could not be found out. And it is
   a finding when the file stays Matroska, which can hold any tag. A job
   refused as losing the order its chapters play it in is a finding too.
2. Every output probes, and its video and audio decode without an error.
   Frames timed in the wrong order show here too, as FFmpeg then says that the
   times it is given go back (files 18 and 69).
3. Every input stream is in the output, dropped by a planned action or
   extracted to a sidecar, and the chapters survive. Every stream the job
   kept also holds what it held: kept streams are paired with the output's
   by kind, in order, and a checksum of each one's packets (or an
   attachment's data), taken before any job, is compared. A job copies what
   it keeps, so a kept track with another's content, or a re-encoded one,
   shows here. Video or audio whose packets differ is decoded and compared
   with the library the run was given; the same frames pass, and the stream
   is listed as repackaged (below). Subtitles, covers and attachments must
   match as stored.
4. Every kept audio and subtitle track carries the language the plan gave
   it.
5. Each extraction adds exactly one sidecar, and an existing sidecar's text
   survives somewhere unless Existing Subtitle Files is Replace.
6. Nothing outside a processed file and its sidecars changes.
7. A full rescan queues nothing for a file that was processed or had
   nothing to do. A failed job is left out, since a full scan queues it
   again as its retry; except one that failed because its audio cannot be
   copied, which would only fail again, so a scan holds the file back
   until the file or its plan changes.
8. No temp file is left behind, and the source is gone only when the
   container changed.
26. Every kept video, audio and subtitle track keeps its own tags, its title
    above all (an MP4 track's title is the tag FFmpeg shows as `name`). The
    language is check 4's, and `DURATION` and `ENCODER` are the muxer's own.
    A Matroska track's other tags going in a conversion to MP4, which has no
    place for them, is listed as an accepted loss, not a finding: Remuxarr
    does not refuse a conversion over one. mkvmerge's statistics (a track's
    bitrate, bytes and frames) are not listed: they describe the Matroska
    file it wrote, not the MP4. The same goes after each AC3
    Forge add and its undo, compared with the file before the add and
    leaving out the AC3 the add makes, reported under this number too:
    there every lost tag is a finding, as Forge copies each track into the
    same container. Only this tool checks track tags; the worker checks the
    file's own (see docs/features.md), and check 30 shows that it did.
27. Every kept video stream keeps its Dolby Vision configuration record,
    field for field, and so does the file after an AC3 Forge add, its undo
    and a revert, each reported under this number. The record (an MP4's
    `dvcC`, `dvvC` or `dvwC` box, a Matroska's BlockAdditionMapping) is the
    container's word that a stream is Dolby Vision, beside an MP4's sample
    entry (`dvh1`, `dvhe`). A copy without it keeps every RPU, as the packets
    are the same, and passes checks 3 and 11, while a player can show
    Profile 5 as plain HEVC in the wrong colours (issue #62). The library's
    three Dolby Vision files carry a record and no RPUs (FFmpeg's `dovi_rpu`
    filter writes one from the colour properties), so they test the record
    and nothing about playback.
28. With Convert Dolby Vision Files to MP4 off, which is the default, a file
    whose video has a Dolby Vision record is not converted to MP4, after any
    number of jobs.
29. Every kept video, audio and subtitle track starts where it did against
    the file's first video stream (its first audio stream in a file with
    none), to within 2 ms, kept streams paired as for check 3; and so does
    every stream after a revert, reported under this number too. Video and
    audio start at their first decoded frame, which is what a player shows
    or plays, and subtitles at their first packet. Checks 3 and 11 compare
    what a stream holds, not when it plays, and packet times alone miss two
    cases: the first packets of an AVI's MPEG-4 video with B-frames carry no
    time, and a decoder leaves out an audio track's start-up samples only
    when the container records how many there are. A revert of a Matroska
    that had gone through an MP4 lost that, and played them, 23 ms of the
    library's AAC. A revert that placed an
    AVI by its first timed packet brought the video back 80 ms late with
    every packet the same. No AVI here loses a track, as FFmpeg cannot tag
    an AVI track's language and Remuxarr drops no audio from a file whose
    tracks carry none (tried with a two-track AVI in every profile), so
    that case is covered by `tests/test_revert_timing.py` instead.
30. Every processed file keeps its own tags, as opposed to its streams'
    (check 26): each name, matched ignoring case as a Matroska stores names
    in capitals and an MP4 in lower case, with the same value. An MP4's
    brand (`major_brand`, `minor_version`, `compatible_brands`) and
    `encoder` and `software`, which muxers write for themselves, are left
    out, also where a Matroska holds them as tags of its own (file 58 has
    the brands of the MP4 it was made from), and `creation_time` counts as kept in the same second in an MP4,
    which holds whole seconds. FFmpeg shows a Matroska's tag in a language
    twice, as `TITLE` and `TITLE-eng`, when the file spells out that it is
    the default for that language, which MKVToolNix leaves out of what it
    writes; the first counts as kept where the second is. In an MP4 a tag
    shown with its level (`MOVIE/COMMENT`) or a language counts as kept
    under the plain name, unless the file has another value by that name (the
    show's title is not one, as the MP4 has it as its show: file 62),
    and `MOVIE/ENCODER` is left out as `encoder` is (files 54 and 55). A
    conversion to MP4 under Tags an MP4 Can't Hold's `drop_tags` may lose the tags the worker found an MP4 would lose
    when it took the job, listed as an accepted loss, and no others, never
    `creation_time`. The worker makes the same comparison before a file is
    replaced, and this check is what shows it held. The same goes after
    each AC3 Forge add and its undo, compared with the file before the add
    and reported under this number too, where every lost tag is a finding:
    the worker refuses a Forge run that would lose one (check 20).
31. Every kept track of a Matroska original whose language has a region or
    a script keeps exactly that tag. ffprobe reports only a track's old
    three-letter code, so checks 4 and 26 cannot see this: these read
    `mkvmerge -J`, whose track numbering matched ffprobe's for every
    Matroska file of the library. A track the plan gives a language is left
    to check 4. Losing the region (none, or only the language) is the
    accepted loss below; any other tag in its place is a finding.
32. A Matroska original's chapters survive, as `mkvextract` reads them:
    every edition with its flags, nested chapters, each chapter's names
    with their languages, and the default edition's top-level chapters at
    the same starts under names the original gave them. ffprobe shows one
    edition with one name per chapter, which is all check 3 counts.
33. A Matroska original's tags that checks 26 and 30 cannot see survive:
    tags at a level other than 50 (the collection's at 70, a chapter's at
    30), tags aimed at a chapter, an edition or an attachment, and nested
    tags, compared in any order, as FFmpeg reorders a file's tags (file 37)
    and order means nothing to a player.

    For 31 to 33, measured with FFmpeg n8.1.3: a Matroska file FFmpeg
    writes keeps each track's old code and no BCP 47 one, the first
    edition's top-level chapters with one name each (the last, or the TITLE
    of a tag aimed at that chapter, which it shows as the chapter's name)
    and no chapter language, and no tag at another level. A job whose
    output FFmpeg wrote (check 34 says when that is right) writes all of it
    back with mkvpropedit when it lost any of it but the chapters'
    languages, so those alone are an accepted loss there. A conversion to
    MP4, which holds a flat list of chapters and no tag levels, lists each
    of those losses as an accepted loss. Anything else is a finding: a
    chapter that moved, one shown under a name it never had, a tag or a
    region that appeared, and any other loss in a file that stays Matroska.
    File 52 has titles on its two editions, spelled out as above, which
    mkvmerge drops with the editions' UIDs in a file it did not write, and
    file 53 a track tagged `fra`, which keeps it with FFmpeg. The same checks run after each revert, where every loss is a
    finding: a revert writes the regions, the chapters and the tags back
    with mkvpropedit from its point, unless mkvmerge numbers the original's
    tracks differently from ffprobe, where it writes none. They run too
    after each AC3 Forge add and its undo of a Matroska file, compared with
    the file before the add and leaving out the AC3 the add makes, and
    there too every loss is a finding: Forge writes its output with FFmpeg
    and puts all of these back with mkvpropedit, as a revert does. File 47
    is a Matroska Forge candidate holding each kind.
34. A Matroska output is written by mkvmerge exactly when it should be: when
    it keeps something FFmpeg drops (any of 31 to 33's losses, but a
    chapter's language alone) and nothing stops it. What stops it, as the
    app was measured to need: a WebM; tracks `mkvmerge -J` numbers
    differently from ffprobe; a kept track whose old language code mkvmerge
    reads differently (`en` as `eng`, `undefined` as `und`), as it would
    write its own reading back; and a kept text subtitle that is not UTF-8,
    whose bytes mkvmerge would replace and on which it exits 1, sending the
    job back to FFmpeg. The tool is read from the output's writing
    application. Worked out here rather than taken from
    `app/core/mkvtoolnix.py`, so the check does not take its answer from the
    code it checks.
35. In a profile whose Keep Subtitle Languages holds an entry with a region
    or script (`r01`, `r02`), a subtitle whose language, as `mkvmerge -J`
    reads it, is that entry or a narrower tag under it is kept, and one of
    the same language matching no entry is dropped, unless its language is
    also listed plainly. A subtitle whose file records no BCP 47 language
    for it is kept when an entry is in its language. Forced subtitles (by flag or title), answered ones and
    ones the plan gives a language are left out, since other rules decide
    those.
36. After a revert of a Matroska original, as `mkvmerge -J` reads both, the
    track UIDs, the attachments (UID, name, size and type, in any order),
    the segment's title and its UIDs are the original's. FFmpeg gives every
    track and attachment a new UID, which a tag aimed at one names, and
    makes a film-level TITLE tag the segment's title; the revert sets them
    back (`mkvtoolnix.write_matroska_record`). Unless the tracks are
    numbered unalike, as for 31 to 33.
37. An MP4 made from a Matroska holds, under the MP4's own names, the
    show (TITLE at level 70), season (PART_NUMBER at 60), episode
    (PART_NUMBER at 50, as the track number too, never the season's),
    release date (DATE_RELEASED at 50) and title, the file's own or, without
    one, TITLE at 50, read from the Matroska's file-level tags in no
    language. FFmpeg alone wrote the season's number as the track number,
    took a TITLE tag before the file's own title, and dropped the rest.
    Check 30 counts these as kept under their MP4 names, and looks for every
    other such tag too, as ffprobe shows one of several by a name.
38. A chapter named in several languages, in a file FFmpeg wrote, carries
    the name in the first language Keep Audio then Keep Subtitle Languages
    names that it has, or its first name. FFmpeg alone took the last.
39. After a job that changed a file's path, no subtitle named after it is
    at a name that held one before the job, if that name's language code
    has another form (`sidecar_names.other_form`): Sonarr and Radarr send
    a subtitle still at a name they linked to the old path to their
    Recycle Bin. A name with no code, or `und`, has no other form and is
    left. Its text is check 5's. The same goes after each revert that
    changes the path back, reported under this number too.
40. With Remove Cover Art on, no processed file with video still holds a
    cover; with it off, no job plans to remove one.
41. A Matroska with an edition of ordered chapters (EditionFlagOrdered) is
    never written as an MP4, which plays straight through whatever its
    chapters say. File 51 is one, holding two cuts of a film. Checks 31 to
    33 would list what an MP4 loses of it as an accepted loss, as they do
    for any other chapters.
42. An MP4 that a job leaves an MP4 has its own tags as they were, byte for
    byte and each as often, as read from the file here: ffprobe, which
    check 30 compares by, shows one of two genres, the last byte of an
    episode's number, and nothing of a tag FFmpeg does not know. Left out
    are the covers and the name of the program that wrote the file. The
    same goes after each revert of an MP4, and after each AC3 Forge add and
    its undo. File 57 is one FFmpeg cannot write back.
43. A Blu-ray's PGS subtitles or LPCM sound that a TS holds without a label
    are still in the file after any number of jobs. FFmpeg shows them as data
    of no known kind, which check 3 does not count, as a job keeps no such
    stream. File 72 is one. Told by the track's first packet, here and not by
    the app's own reader.
44. No job writes an encrypted MP4 again, as FFmpeg leaves out what its key
    needs to open it. File 74 is one. Told by the boxes that say how, looked
    for in all of its bytes.

Questions are answered through the app's own route functions, called with
a database session: after the scan, so a file is processed once with its
answers, and again after each queue run until none is left. Then:

16. What the review preview refuses, apply refuses, and for an answer it
    accepts, the preview's outcome (will process, still in review) is what
    apply did.
17. A processed file's job plans what its subtitle answers said: keep is
    neither dropped nor extracted, remove is dropped, extract is extracted;
    and a file whose every question was answered is not still waiting.
18. An applied language is the planned language of its track (an extracted
    subtitle's is the one its file name gets); an ignored one plans none.
19. After a rescan, nothing answered is asked again.

Then every file AC3 Forge lists as a candidate is queued through its own
route function, and the worker runs the Forge jobs:

20. Every add succeeds, and nothing logs an exception. An add refused over
    the file's own tags is an accepted loss, as in check 1, unless one of
    them is `creation_time`, which Forge writes back too, or the file is a
    Matroska. So is one refused because FFmpeg cannot tell when the film's
    frames are shown (file 70), where FFmpeg, asked here, does get them in the
    wrong order. That is read from the file only once it is picked.
21. The file gains exactly one AC3 5.1 track carrying Forge's marker, placed
    after the last audio track, and every other stream is as it was (the
    same comparison as check 11, with every packet checksum equal: an add
    copies the streams it keeps). An MP4 or QuickTime file keeps its major
    brand and minor version; its compatible brands may gain `dby1`, which
    the MP4 muxer lists for any file with an AC3 track.
22. The forged file probes and decodes cleanly.
23. A full rescan queues nothing for a forged file that had nothing left to
    do before the forge.
24. With `_forge_undo`, every add is undone through the route function, and
    the file is back to exactly the streams it had before the add, packet
    checksums included, and an MP4 or QuickTime file to its brand.
25. No Forge temp file is left, no Forge job is still pending, processing
    or waiting to undo, and nothing in the library changed but the forged
    files.

Checks 26, 27, 30 and 31 to 33 above run after each add and each undo too.

Then, in each profile with revert on (pairwise, so every value of every
other setting meets revert on at least once), every revert point is
restored through the app's own `restore_revert_point`, and:

9. A file has a revert point exactly when its job lost a track or an
   attachment (one lost alone is held behind a placeholder track: file 44's
   font, which its MP4 cannot hold), or lost neither and changed something
   a revert puts back: the container, when the app can write the original's
   (FLV it cannot), or a track's language (none and "und" the same), title,
   flags or place. Worked out from the two probes (`restorable_changes`),
   not from the app's own reasons. Such a point stores no tracks; file 43,
   converted to MP4 with nothing dropped, gets one. Faststart alone does
   not count. With revert off, no file has one. Asked of every file a job
   succeeded on, however its last one ended: a question answered after the
   job can add one that ends as skipped, and the point is still due.
10. Every restore succeeds, onto the original name and extension, and a
    converted output goes away.
11. The restored file matches the original stream for stream (type, codec
    and codec tag, language and title tags, disposition flags, attachment
    filename and mimetype, order), and an MP4's fast-start layout and an
    MP4 or QuickTime file's brand match too, as does the file's
    `creation_time`, exactly: a revert writes back the original's, so a
    Matroska's fraction comes back even where the MP4 between held whole
    seconds. So do the file's other own tags, as check 30 compares them,
    exactly, with none added: a conversion under `drop_tags` lost the ones
    an MP4 cannot hold, and the revert is where they come back. The codec tag (an MP4 sample
    entry, an AVI fourcc) and the brand are what tell a QuickTime movie
    from an MP4 of the same streams. Each
    stream also holds what it held: a checksum of its packets, or of an
    attachment's data, is taken before any job and compared. Tags and flags
    are written back from the revert point, so they can all be right while
    a stream carries another's content. Video or audio whose packets differ
    is decoded and compared with the library the run was given; the same
    frames pass, and the stream is listed as repackaged (below). One added
    stream is accepted: a QuickTime chapter track at the end, where the
    original MP4 held its chapters only as a Nero `chpl` atom (file 49).
    It is set aside and the rest compared in place. So is one changed codec
    tag: a Matroska's video that was stored as in an AVI (files 69 and 73)
    comes back with a time for each frame, and so without the AVI's fourcc.
12. The restored file probes and decodes cleanly.
13. The job's other files are back as they were: extracted subtitle files
    gone, everything else byte for byte, and nothing else touched. A
    subtitle a revert renamed (check 39) counts at the name the job
    recorded, when that is the other form of its own.
14. A full rescan plans the restored file exactly as it planned the original,
    but for the stream a cover is named by: a Matroska's comes back after the
    file's other attachments (Accepted losses).
15. The point is spent: no row left, its sidecar gone from the recycle
    folder, and no temp file left behind. No Forge job on the file is
    still marked a success, since the AC3 it added is gone.

A question raised by a job and answered after it starts a second job on
the processed file. Checks 3, 4, 5, 8 and 14, and checks 17 and 18 where
they compare a job's plan with the answers, judge one job against the
original, so they leave such a file out; `summary.json` lists it under
`several_jobs`.

A stream a job or a revert leaves with different packets that decode to the
same frames is repackaged, not changed, and is not a finding: the report and
`summary.json` list it under `repackaged`, with which of the two did it. The
generated library's two MPEG-TS files do this whenever a job converts them
to MP4. Going in, the MP4 muxer stores H.264 with length prefixes where
MPEG-TS has start codes (`ff_nal_parse_units`, from `mov_write_packet`) and
AAC without its ADTS headers (`aac_adtstoasc`, added by
`mov_check_bitstream`; both in `libavformat/movenc.c`). Coming back, a
revert gives the H.264 every NAL unit the same and start codes of other
lengths, which FFmpeg writes going back to MPEG-TS (`count_or_copy` in
`libavcodec/bsf/h264_mp4toannexb.c`). Where the restored file's streams are
not the original's in number or order (a Matroska cover come back as a video
track, or a check 11 finding of its own), positions cannot be compared, and
the check is that what each original stream held is somewhere in the file.

A file the rescan in check 7 queued again is not reverted, since the revert
route refuses a queued file; `summary.json` marks it `revert_skipped`. Each
profile's `run.log` holds the app's own log, and `summary.json` each file's
answers.

Findings are grouped across profiles, so one cause reads as one line with
the profiles it appeared in. `summary.json` holds every profile's settings,
scan counts, findings and per-file outcome.

A finding is a lead, not a verdict. Reproduce it with the real code first,
and turn a real bug into a normal test in `tests/`.

## Accepted losses

Some outcomes are decisions the project has already made: attachments and
cover art do not go into MP4, a conversion onto a name another file already
holds is refused, a revert gives Matroska cover art back after the file's
other attachments (attached again, as a job does; back as a video track it
is a finding, check 11), an existing subtitle file a job replaced or moved stays that way after a
revert, a job goes ahead without a revert point when capture reports one
unavailable and Require Revert Point is off, an answer for a track a
revert brings back from the sidecar is asked again, a job whose audio
cannot be copied fails and leaves the file as it was, since nothing is
re-encoded to get past it, a revert of an MP4
whose chapters were only a Nero `chpl` atom gains a QuickTime chapter track
(check 11 accepts that one track, as FFmpeg writes both forms), a revert of
a film that a Matroska stored as an AVI does gives each frame a time
(check 11), an AC3 Forge add to such a film is refused where FFmpeg cannot
time its frames (check 20), and a job or a Forge
run whose output would lose some of the file's own tags is refused and
leaves the file as it was, except over its creation date, which both write
back. A job finds the tags an MP4 would lose before it runs and does what
Tags an MP4 Can't Hold says, so the refusal is accepted only where they
could not be found out, or where the job kept a container other than MP4
and Matroska (check 1), and a conversion under `drop_tags` that loses tags found that
way, and no others, is listed too (check 30). What an MP4 cannot hold of a
Matroska file (checks 31 to 33) is listed too, as docs/mp4-conversion.md
and docs/reverting.md say. These are listed
under "Accepted losses" with where each decision is recorded, and do not
count as findings. Add to
`KNOWN_LOSSES` in `explore.py` only when the decision is written down
somewhere a reader can check.
