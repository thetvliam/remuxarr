import { useState, useEffect, useRef, useMemo } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { Btn } from "../atoms/Btn";
import { EmptyState } from "../atoms/EmptyState";
import { usePaginatedFetch } from "../../hooks/usePaginatedFetch";

/* ═══════════════════════════════════════════════════════════════════════════
 * LANGUAGE REVIEW SECTION
 *
 * Drives both the audio and subtitle review lists. They were separate files
 * that had drifted to 97% identical code — every mechanic below (debounce,
 * server-side filtering, facet retention, the zero-count option fallback,
 * selection clearing, the infinite-scroll sentinel, both bulk handlers and
 * the entire render tree) existed twice, differing only in an endpoint, an
 * accent colour, a glyph and four strings.
 *
 * The old header argued the mirroring was deliberate because the two flag
 * independent things. That is true of the DATA and stays true: each mount
 * has its own endpoint, its own refresh key, its own selection and its own
 * paginated list, and nothing is shared at runtime. It was never an argument
 * for duplicating the markup, and the cost had started to show — the error
 * handling for a failed bulk action had to be written twice, and the
 * rationale for facet retention was spelled out in one copy and left
 * unexplained in the other.
 *
 * Everything that genuinely differs between the two is a prop.
 ═══════════════════════════════════════════════════════════════════════════ */
export const LanguageReviewSection = ({
    api,
    onRefresh,
    invalidateHistory,
    reviewRefreshKey = 0,
    toast,
    // ── per-flavour configuration ──────────────────────────────────────────
    endpoint,     // "/api/audio-language-review/" — also the base for the
    // apply and ignore actions
    accent,       // palette colour the whole section is tinted with
    glyph,        // single character beside the heading
    heading,      // "AUDIO LANGUAGE REVIEW"
    blurb,        // explanatory paragraph under the heading
    filterTitle,  // tooltip on the language dropdown
    emptyMessage, // shown when nothing is flagged at all
    trackNoun,    // "audio language" / "subtitle language", used in error toasts
}) => {
    const { palette, type, space, radius, surface } = useTheme();
    const [search,          setSearch]          = useState("");
    const [debouncedSearch, setDebouncedSearch] = useState("");
    const [language,        setLanguage]        = useState("");
    const [selected,        setSelected]        = useState(new Set());
    const [targetLang,      setTargetLang]      = useState("eng");
    const [refreshKey,      setRefreshKey]      = useState(0);
    const [busy,            setBusy]            = useState(false);

    const scrollRef   = useRef(null);
    const sentinelRef = useRef(null);

    useEffect(() => {
        const t = setTimeout(() => setDebouncedSearch(search), 300);
        return () => clearTimeout(t);
    }, [search]);

    // 100 (vs the shared hook's default of 50) deliberately — the primary
    // workflow here is "search a show name, select all matching episodes."
    // A long-running show can have 200+ episodes; a bigger page means the
    // common case fits in a single fetch, so "select all currently loaded"
    // behaves the same as "select every matching result" without needing
    // separate server-side select-all-by-search logic.
    //
    // The language filter goes to the server for the same reason the search
    // does: the list is paginated, so filtering the loaded page would report
    // fewer matches than exist and the bulk actions below would then act on
    // a subset the user believes is the whole set.
    // Two independent refresh signals, combined into one value because the
    // shared hook takes a single key. `refreshKey` is local, bumped after
    // this section's own Apply/Ignore. `reviewRefreshKey` comes from the
    // WebSocket layer and fires when a scan, a webhook-queued file or a
    // finished job may have written new flag rows — without it, a scan could
    // surface twenty new mismatches while this list kept showing whatever it
    // fetched on mount, until the page was navigated away from and back.
    const combinedKey = `${reviewRefreshKey}:${refreshKey}`;

    const { items: fetched, total, loading, hasMore, loadMore, raw } = usePaginatedFetch(
        api, endpoint, combinedKey, debouncedSearch, 100,
        { language },
    );

    /* The rows as loaded, each flag once.
     *
     * The list can move between two page loads — a scan flagging files that
     * sort earlier shifts everything back — so the next page can open on
     * rows already shown. The hook appends them as they come. Grouping by
     * file kept the FILE from appearing twice, but the repeated row still
     * went into its file's group again: the same track shown twice, two
     * elements under one React key, and SELECT ALL LOADED counting it twice.
     *
     * The first copy is kept, as the Review page keeps the card already on
     * screen. The hook still advances by what the server sent, so dropping a
     * repeat here does not move where the next page starts. Everything
     * below reads this list, including the reads that would not care — the
     * selection goes through Sets — so no one has to know which do. */
    const items = useMemo(() => {
        const seen = new Set();
        return fetched.filter(row => !seen.has(row.id) && seen.add(row.id));
    }, [fetched]);

    // The server sends language counts with every page. Hold the last set
    // rather than reading them straight off the response: the response is
    // null while a fetch is in flight, which would empty the dropdown on
    // every keystroke and every filter change — including the change that
    // is currently being made, so the control would lose its own options
    // mid-interaction.
    /* Held rather than read straight off the response, for the same reason
     * the facets below are: `raw` is null while a fetch is in flight, so the
     * badge would drop back to the bare number on every keystroke — including
     * the keystroke that made the second figure worth showing. */
    const [flaggedTotal, setFlaggedTotal] = useState(0);
    useEffect(() => {
        if (typeof raw?.total_unfiltered === "number") setFlaggedTotal(raw.total_unfiltered);
    }, [raw]);

    /* Both figures while something is narrowing the list, rather than
     * swapping one number for another in the same place.
     *
     * The badge read `total`, which is the FILTERED figure — pagination needs
     * it that way and the select-all row's "n of m" is built from it. So
     * typing a show name took the badge from the size of the backlog to the
     * size of the match, and the backlog number was then nowhere on the page.
     * The nav tab's count does not give it either: it adds this backlog to
     * the other two sections'.
     *
     * No need to ask which filters are active. total_unfiltered is the same
     * query with the filters taken off, so it can only exceed `total` when
     * one of them is doing something. */
    /* The same shape the endpoint enforces, checked here so the feedback is
     * specific instead of a 400 arriving as "Failed to set subtitle language
     * on 1 file", which says nothing about why.
     *
     * Deliberately duplicated rather than derived: there is no shared
     * vocabulary between the Python and the JS, and a check that only exists
     * on the client is not a check at all. The endpoint is authoritative — if
     * the rule there changes, this has to change with it. Both spell out two
     * or three ASCII letters, which covers every ISO 639-1 and 639-2 code
     * while excluding what has no business in a filename. */
    const trimmedLang = targetLang.trim().toLowerCase();
    const langValid   = /^[a-z]{2,3}$/.test(trimmedLang);
    // Empty is the starting state, not a mistake worth scolding.
    const langWrong   = trimmedLang.length > 0 && !langValid;

    const badgeLabel = total < flaggedTotal ? `${total} of ${flaggedTotal}` : `${total}`;

    const [facets, setFacets] = useState([]);
    useEffect(() => {
        if (raw?.languages) setFacets(raw.languages);
    }, [raw]);

        // A selected language that the current search has no files for would
        // otherwise vanish from the options, and a <select> whose value is not
        // among its options renders blank — leaving the filter applied with the
        // control showing no sign of it. Keep it listed at zero so the state is
        // always visible and always clearable.
        const languageOptions = language && !facets.some(f => f.language === language)
        ? [...facets, { language, count: 0 }]
        : facets;

        /* The ticks go when the user changes what the list is of: a new
         * search or language filter, or this section's own Set Language or
         * Confirm Correct (the local refreshKey), whose tracks have just been
         * answered.
         *
         * Not on reviewRefreshKey. It is bumped whenever a job finishes, a
         * file is queued or a scan ends, so on a busy queue every finished
         * job unticked whatever the user was in the middle of choosing. The
         * review cards above dropped their staged answers the same way until
         * ReviewPage kept them; these lists keep their ticks for the same
         * reason.
         *
         * A tick whose track has left the list is kept but does nothing: the
         * buttons count, and send, only ticked tracks still listed (listedIds
         * below), so nothing is sent for a track no longer on screen. One
         * whose track is merely not loaded again yet comes back ticked when
         * it is. */
        useEffect(() => {
            setSelected(new Set());
        }, [debouncedSearch, language, refreshKey]);

        useEffect(() => {
            const sentinel = sentinelRef.current;
            const scroll   = scrollRef.current;
            if (!sentinel || !scroll || !hasMore) return;
            const observer = new IntersectionObserver(
                ([entry]) => { if (entry.isIntersecting) loadMore(); },
                                                      { root: scroll, threshold: 0 },
            );
            observer.observe(sentinel);
            return () => observer.disconnect();
        }, [hasMore, loading, loadMore]);

        const toggleOne = (fileId) => {
            setSelected(prev => {
                const next = new Set(prev);
                if (next.has(fileId)) next.delete(fileId);
                else next.add(fileId);
                return next;
            });
        };

        const allLoadedSelected = items.length > 0 && items.every(i => selected.has(i.id));
        const toggleAll = () => {
            setSelected(allLoadedSelected ? new Set() : new Set(items.map(i => i.id)));
        };

        /* Rows are grouped by file, one row per flagged TRACK.
         *
         * A file can have several undefined subtitle tracks, and each is
         * extracted to its own .srt carrying the language in its filename,
         * so each needs its own answer. Selection is therefore per flag —
         * the id — while Ignore stays per file, because "stop asking me
         * about this one" is a decision about the file rather than a track.
         *
         * The backend orders by (filename, stream_index), so a file's rows
         * normally arrive together — but the grouping below does not rely
         * on that, for the reason given at the Map. */
        const groups = [];
        const byFileId = new Map();
        for (const item of items) {
            /* Keyed on file_id, not on "is this row next to the last one".
             *
             * The backend does order by (filename, stream_index), so rows
             * for a file normally do arrive together — and appending a
             * page preserves that, because the next page continues where
             * the last one stopped. What breaks it is the list changing
             * underneath the offset: a scan flagging files that sort
             * earlier shifts everything back, so loadMore() returns rows
             * already rendered above, and a file that was complete appears
             * a second time.
             *
             * Adjacency grouping then emits two groups with the same
             * file_id, React sees a duplicate key, and it reconciles the
             * two as one element — the second group's checkbox state lands
             * on the first, so ticking a track can select a different one.
             * A Map cannot produce that: the row joins the group it
             * belongs to wherever it turns up. It does nothing about a row
             * that turns up twice, which would join its group twice; that
             * is what de-duplicating `items` above is for. */
            const existing = byFileId.get(item.file_id);
            if (existing) {
                existing.tracks.push(item);
            } else {
                const group = { file_id: item.file_id, filename: item.filename,
                    path: item.path, tracks: [item] };
                    byFileId.set(item.file_id, group);
                    groups.push(group);
            }
        }

        /* The files behind the selected tracks, derived once and used by both
         * the IGNORE button's count and the request it sends.
         *
         * They were computed separately, and the label used selected.size —
         * the number of TRACKS. Three und subtitles on one release, which is
         * the ordinary case for forced/dub/SDH, offered IGNORE (3) and then
         * said "Ignoring 1 file". Both numbers were right about their own
         * unit and the pair was unreadable.
         *
         * SET LANGUAGE counts tracks instead, listedIds below. Applying really
         * is per-track and that button sends the flag ids themselves, so the
         * two buttons count different things on purpose. */
        const selectedFileIds = useMemo(
            () => Array.from(new Set(
                items.filter(i => selected.has(i.id)).map(i => i.file_id))),
            [items, selected],
        );

        /* The ticked tracks still listed: what SET LANGUAGE counts and sends.
         * The selection outlives a refresh from outside (see the effect that
         * clears it), so it can hold a track answered elsewhere or resolved
         * by a finished job since it was ticked. selectedFileIds above reads
         * the list the same way. */
        const listedIds = useMemo(
            () => items.filter(i => selected.has(i.id)).map(i => i.id),
            [items, selected],
        );

        const applyLanguage = async () => {
            if (listedIds.length === 0) return;
            const lang = targetLang.trim().toLowerCase();
            if (!lang) return;
            setBusy(true);
            try {
                // Both branches matter. Without them a 500, a 422 or a dropped
                // connection produced exactly the success path: the list refreshed,
                // the selection cleared, and the user was left believing every
                // selected file had been re-tagged.
                const r = await fetch(`${api}${endpoint}apply`, {
                    method:  "POST",
                    headers: { "Content-Type": "application/json" },
                    body:    JSON.stringify({ flag_ids: listedIds, target_language: lang }),
                });
                if (!r.ok) {
                    toast?.(`Failed to set ${trackNoun} on ${listedIds.length} file${listedIds.length === 1 ? "" : "s"}`, "error");
                    return;
                }
                // Confirmed, not just refreshed. Failure was reported and success
                // was not, so the only signal either way was the list emptying —
                // which is also what a no-op looks like.
                //
                // The count comes from the RESPONSE, not from listedIds.length.
                // The endpoint applies per file and returns {applied, errors[]}
                // — a file can be missing from disk, have no flag row, or be
                // mid-job. Reporting the number SENT meant selecting 50
                // episodes with 12 rejected still said all 50 were re-tagged,
                // and the rejections surfaced nowhere at all.
                const data     = await r.json().catch(() => ({}));
                const applied  = typeof data.applied === "number" ? data.applied : listedIds.length;
                const problems = Array.isArray(data.errors) ? data.errors : [];
                // Files whose job was running. The choice is saved and applied
                // once the job finishes, so these are neither applied now nor
                // a failure: they used to arrive among the errors and turn
                // into a red "not updated" toast.
                const deferred = Array.isArray(data.deferred) ? data.deferred.length : 0;
                // Absent means a real run. That is the safe default of the
                // two: it reports what happened rather than promising nothing
                // was touched, and a wrong promise of safety is the worse
                // error to make.
                const preview  = data.dry_run === true;

                if (applied > 0) {
                    /* Dry run gets its own wording and the preview tone,
                     * which exists for exactly this and is deliberately its
                     * own colour.
                     *
                     * The endpoint does not rename the sidecar or clear the
                     * flag rows in this mode, so the row just answered is
                     * still in the list when the refresh lands. "Set subtitle
                     * language to ENG on 1 file" beside a row that has not
                     * moved reads as a failure, and it is not one: the choice
                     * is recorded and applies the moment the mode is off. */
                    toast?.(
                        preview
                        ? `Dry run — no files changed. ${lang.toUpperCase()} saved for ` +
                          `${applied} file${applied === 1 ? "" : "s"}, applied once ⟦Dry Run Mode⟧ is off`
                        : `Set ${trackNoun} to ${lang.toUpperCase()} on ${applied} file${applied === 1 ? "" : "s"}`,
                        preview ? "preview" : "success",
                    );
                }
                // Extracted subtitles the answer removed, because their
                // language is not kept. Said separately from the line above:
                // that one counts files answered, and this answer deleted a
                // file beside the video, which a rename never did.
                const removed = Array.isArray(data.removed) ? data.removed.length : 0;
                if (removed > 0) {
                    toast?.(
                        `Removed ${removed} subtitle file${removed === 1 ? "" : "s"} ` +
                        `answered in a language ⟦Keep Subtitle Languages⟧ does not keep`,
                        "neutral",
                    );
                }
                if (deferred > 0) {
                    toast?.(
                        `${lang.toUpperCase()} saved for ${deferred} file${deferred === 1 ? "" : "s"} ` +
                        `being processed — applied once ${deferred === 1 ? "its job finishes" : "their jobs finish"}`,
                        "neutral",
                    );
                }
                if (applied === 0 && !deferred && !problems.length) {
                    /* The other toasts are gated — on applied being
                     * non-zero, on deferred files, on there being errors — so
                     * a response of applied 0 with neither deferred files nor
                     * errors satisfied none and the click said nothing at all.
                     * That is indistinguishable from a click that never
                     * registered, and it is a real answer with a specific
                     * meaning: every flag id sent had already gone, so the
                     * endpoint skipped them all. Usually another tab, another
                     * device, or a scan that resolved them in between. The
                     * rows disappear on the refresh either way, which without
                     * a word reads as the action having half-worked. */
                    toast?.("Nothing to update — those tracks had already been answered",
                            "neutral");
                }
                if (problems.length) {
                    // The details go to the console; the toast just makes
                    // sure the count is not silently absorbed.
                    console.warn("Language apply — files not updated now:", problems);
                    toast?.(
                        `${problems.length} file${problems.length === 1 ? " was" : "s were"} not updated — ` +
                        `see the browser console for details`,
                        applied > 0 ? "neutral" : "error",
                    );
                }
                setRefreshKey(k => k + 1);
                // This section's own refreshKey above only re-queries ITS OWN
                // flagged-items list — it has no way to tell the main dashboard's
                // queue view, or the History panel's tabs, that anything changed.
                // Applying a correction deletes the file's existing QueueItem and
                // creates a fresh pending one — onRefresh (fetchAll) picks that up
                // for the queue; invalidateHistory covers History, since the
                // file was most likely sitting in the Success tab already (having
                // been processed once before, just with the wrong language tag).
                onRefresh?.();
                invalidateHistory?.(null);
            } catch (err) {
                console.error("Language review: resolve request failed", err);
                // A rejected fetch (offline, DNS, connection reset) never reaches the
                // !r.ok check above, and without this escapes as an unhandled promise
                // rejection while the UI shows nothing at all.
                toast?.("Could not reach the server", "error");
            } finally {
                setBusy(false);
            }
        };

        const ignoreSelected = async () => {
            if (selectedFileIds.length === 0) return;
            setBusy(true);
            try {
                /* The same list the IGNORE button counts, so the label and the
                 * request cannot describe different things.
                 *
                 * Ignore is a per-file decision, so the selected TRACKS are
                 * reduced to the files they belong to. Sending flag ids here
                 * would silence one track and leave the rest of the file
                 * still asking.
                 *
                 * Computed once and reused for both the body and the check
                 * below. Comparing the response against selected.size measured
                 * flags against files and warned on requests that had fully
                 * succeeded — visibly, in this component's own passing tests. */
                const fileIds = selectedFileIds;
                const r = await fetch(`${api}${endpoint}ignore`, {
                    method:  "POST",
                    headers: { "Content-Type": "application/json" },
                    body:    JSON.stringify({ file_ids: fileIds }),
                });
                if (!r.ok) {
                    toast?.("Failed to ignore the selected files", "error");
                    return;
                }
                // Same reasoning as applyLanguage: the endpoint skips files it
                // cannot find and returns the number it actually acted on, so
                // reporting selected.size overstated it.
                const data    = await r.json().catch(() => ({}));
                const ignored = typeof data.ignored === "number" ? data.ignored : fileIds.length;
                // Absent means a real run, the same safe default applyLanguage
                // takes: report what happened rather than promise nothing was.
                const preview = data.dry_run === true;

                /* One message was doing the work of four, and was wrong in
                 * three of them. "Ignoring 0 files — they won't be flagged
                 * again" fired unchanged for a dry run that marked nothing, a
                 * selection where not one file could be found, and a partial
                 * result whose shortfall only ever reached a console.warn. */
                if (preview) {
                    toast?.(
                        `Dry run — nothing was marked. ${fileIds.length} ` +
                        `file${fileIds.length === 1 ? "" : "s"} would stop being flagged`,
                        "preview",
                    );
                } else if (ignored === 0) {
                    // The endpoint marks every file it finds, so zero back
                    // means not one id resolved — the files are gone from the
                    // library, not merely un-flagged.
                    toast?.("Nothing to ignore — those files are no longer in the library",
                            "neutral");
                } else if (ignored < fileIds.length) {
                    console.warn(
                        `Language ignore: sent ${fileIds.length} file(s), backend ignored ${ignored}`,
                    );
                    toast?.(
                        `Ignoring ${ignored} of ${fileIds.length} files — ` +
                        `the rest are no longer in the library`,
                        "neutral",
                    );
                } else {
                    toast?.(`Ignoring ${ignored} file${ignored === 1 ? "" : "s"} — they won't be flagged again`, "neutral");
                }
                /* Only the local refreshKey, unlike applyLanguage which also calls
                 * onRefresh() and bumps the History key. That asymmetry is
                 * deliberate: applying a correction deletes the file's QueueItem
                 * and creates a new one, which the dashboard queue and History
                 * tabs both need to know about. Ignoring writes a boolean on
                 * the file and deletes its flag rows — no override, and no
                 * queue item changes hands, so there is nothing for those
                 * views to re-read. */
                setRefreshKey(k => k + 1);
            } catch (err) {
                console.error("Language review: ignore request failed", err);
                // A rejected fetch (offline, DNS, connection reset) never reaches the
                // !r.ok check above, and without this escapes as an unhandled promise
                // rejection while the UI shows nothing at all.
                toast?.("Could not reach the server", "error");
            } finally {
                setBusy(false);
            }
        };

        return (
            <div style={{ marginTop: space.xxxl }}>
            {/* Section header — visually distinct from the manual-review list above */}
            <div style={{
                display: "flex",
                alignItems: "center",
                gap: space.md,
                marginBottom: space.sm,
                paddingTop: space.huge,
                borderTop: `1px solid ${palette.border}`,
            }}>
            <span style={{ color: accent, fontSize: type.size.xxl }}>{glyph}</span>
            <span style={{ color: palette.dim, fontSize: type.size.xs, letterSpacing: type.tracking.max, fontWeight: type.weight.bold }}>
            {heading}
            </span>
            <span style={{
                padding: `0 ${space.xs}px`,
                background: alpha(accent, ALPHA.mild),
                border: `1px solid ${alpha(accent, ALPHA.strong)}`,
                borderRadius: radius.sm,
                color: accent,
                fontSize: type.size.xs,
            }}>
            {badgeLabel}
            </span>
            </div>
            <p style={{ color: palette.muted, fontSize: type.size.md, margin: `0 0 ${space.xl}px`, lineHeight: type.leading.relaxed }}>
            {blurb}
            </p>

            {/* Search + bulk action bar */}
            <div style={{
                display: "flex",
                gap: space.sm,
                alignItems: "center",
                flexWrap: "wrap",
                marginBottom: space.md,
            }}>
            <input
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder="Search by filename…"
            style={{
                flex: "1 1 200px",
                padding: `${space.xs}px ${space.md}px`,
                background: palette.bg,
                border: `1px solid ${search ? alpha(accent, ALPHA.half) : palette.border}`,
                borderRadius: radius.sm,
                color: palette.text,
                fontFamily: type.family,
                fontSize: type.size.md,
            }}
            />
            {/* Language filter. A dropdown rather than a text box because the
                * useful question here is "which wrong tags do I actually have?" —
                * the user usually cannot guess that, and a free-text field would
                * mostly return nothing. The counts make the bulk-fixable ones
                * obvious at a glance. */}
                <select
                value={language}
                onChange={e => setLanguage(e.target.value)}
                title={filterTitle}
                style={{
                    padding: `${space.xs}px ${space.sm}px`,
                    background: palette.bg,
                    border: `1px solid ${language ? alpha(accent, ALPHA.half) : palette.border}`,
                borderRadius: radius.sm,
                color: language ? accent : palette.text,
                fontFamily: type.family,
                fontSize: type.size.md,
                cursor: "pointer",
                }}
                >
                <option value="">All languages</option>
                {languageOptions.map(f => (
                    <option key={f.language} value={f.language}>
                    {f.language} ({f.count})
                    </option>
                ))}
                </select>
                <input
                value={targetLang}
                onChange={e => setTargetLang(e.target.value)}
                placeholder="eng"
                title="ISO 639-2/B language code to apply to selected files"
                style={{
                    width: 70,
                    padding: `${space.xs}px ${space.sm}px`,
                    background: palette.bg,
                    border: `1px solid ${palette.border}`,
                    borderRadius: radius.sm,
                    color: palette.text,
                    fontFamily: type.family,
                    fontSize: type.size.md,
                    textTransform: "lowercase",
                }}
                aria-invalid={langWrong}
                />
                {langWrong && (
                    <span style={{ color: palette.red, fontSize: type.size.xs }}>
                    Use a 2- or 3-letter language code
                    </span>
                )}
                {/* The counts name their units. The two buttons deliberately
                  * count different things — see selectedFileIds above, and the
                  * bug it records: IGNORE (3) followed by "Ignoring 1 file".
                  * The numbers were fixed then; the labels still gave the
                  * reader nothing to reconcile them with, so three und
                  * subtitles on one release read as "3" next to "1" with no
                  * explanation on screen. */}
                <Btn
                label={busy ? "WORKING…" : `SET LANGUAGE (${listedIds.length} ${listedIds.length === 1 ? "track" : "tracks"})`}
                color={palette.green}
                bg={alpha(palette.green, ALPHA.low)}
                onClick={applyLanguage}
                disabled={busy || listedIds.length === 0 || !langValid}
                />
                {/* Was IGNORE, which reads as "dismiss" or "not now". It is
                  * neither. It asserts the existing tag is right, deletes
                  * every flag row for the file, and the scanner then refuses
                  * to create new ones for a file already marked — so the file
                  * never comes back and apply_language can never run for it
                  * again. Only Ask again in the file's details window takes
                  * it back, and it takes back every other answer stored for
                  * the file with it; see ignore_flags in _language_review.py,
                  * which blocks this in dry-run mode for that reason.
                  *
                  * A word that sounds temporary should not be the label on a
                  * one-way door. */}
                <Btn
                label={busy ? "WORKING…" : `CONFIRM CORRECT (${selectedFileIds.length} ${selectedFileIds.length === 1 ? "file" : "files"})`}
                color={palette.dim}
                bg="transparent"
                onClick={ignoreSelected}
                disabled={busy || selectedFileIds.length === 0}
                />
                </div>

                {/* Says what each button does before it is pressed.
                  * Confirming is the lasting half of this pair and nothing on
                  * screen said so. */}
                <div style={{
                    color: palette.dim,
                    fontSize: type.size.xs,
                    lineHeight: 1.5,
                    marginTop: space.xs,
                }}>
                <b style={{ color: palette.text }}>SET LANGUAGE</b>
                {" retags the selected tracks. "}
                <b style={{ color: palette.text }}>CONFIRM CORRECT</b>
                {" says the tags on those files are already right, and those files are not flagged for language again. It lasts until a file is replaced by a release with different tracks, or you press Ask again in its details window."}
                </div>

                {items.length === 0 && !loading ? (
                    <EmptyState msg={
                        debouncedSearch && language
                        ? `No files tagged "${language}" match "${debouncedSearch}"`
                        : language
                        ? `No files tagged "${language}"`
                        : debouncedSearch
                        ? `No flagged files match "${debouncedSearch}"`
                        : emptyMessage
                    } />
                ) : (
                    <div ref={scrollRef} style={{ maxHeight: 420, overflowY: "auto", border: `1px solid ${palette.border}`, borderRadius: radius.sm }}>
                    {/* Select-all header row */}
                    {items.length > 0 && (
                        <div style={{
                            display: "flex",
                            alignItems: "center",
                            gap: space.md,
                            padding: `${space.xs}px ${space.lg}px`,
                            background: palette.card,
                            borderBottom: `1px solid ${palette.border}`,
                            position: "sticky",
                            top: 0,
                        }}>
                        <input type="checkbox" checked={allLoadedSelected} onChange={toggleAll} />
                        <span style={{ color: palette.dim, fontSize: type.size.xs, letterSpacing: type.tracking.normal }}>
                        SELECT ALL LOADED ({items.length}{total > items.length ? ` of ${total}` : ""})
                        </span>
                        </div>
                    )}

                    {groups.map(group => (
                        <div key={group.file_id}>
                        {/* The filename sits above its tracks rather than
                            * repeating on each row. With three undefined
                            * subtitles in one file, repeating it three times
                            * buries the only thing that differs between them. */}
                            <div
                            title={group.path}
                            style={{
                                padding: `${space.sm}px ${space.lg}px ${space.hair}px`,
                                color: palette.text,
                                fontSize: type.size.md,
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                                whiteSpace: "nowrap",
                            }}
                            >
                            {group.filename}
                            </div>

                            {group.tracks.map(item => (
                                /* A <label> rather than a div with onClick. The row's only job is
                                 * to toggle the checkbox inside it, and a label does that
                                 * natively: the whole row becomes the click target, the row text
                                 * becomes the checkbox's accessible name, and there is exactly
                                 * one tab stop.
                                 *
                                 * role="button" plus tabIndex would have been worse — a second tab
                                 * stop per row doing the same thing as the checkbox beside it, and
                                 * a name that has to be written by hand and kept in step with the
                                 * text. */
                                <label
                                key={item.id}
                                style={{
                                    display: "flex",
                                    alignItems: "center",
                                    gap: space.md,
                                    padding: `${space.hair}px ${space.lg}px ${space.hair}px ${space.xl}px`,
                                    borderBottom: `1px solid ${palette.border}`,
                                    cursor: "pointer",
                                    background: selected.has(item.id) ? surface.rowSelectedBg : "transparent",
                                }}
                                >
                                <input
                                type="checkbox"
                                checked={selected.has(item.id)}
                                onChange={() => toggleOne(item.id)}
                                />
                                <span style={{
                                    flex: 1,
                                    minWidth: 0,
                                    color: palette.muted,
                                    fontSize: type.size.sm,
                                    overflow: "hidden",
                                    textOverflow: "ellipsis",
                                    whiteSpace: "nowrap",
                                }}>
                                {/* The sidecar's name when there is one, because it
                                    * is what the answer will rename — and because
                                    * "which of these three is the forced one" cannot
                                    * be answered from a stream index. */}
                                    {item.extracted_path
                                        ? item.extracted_path.split("/").pop()
                                        : `Stream ${item.stream_index}`}
                                        </span>
                                        <span style={{
                                            flexShrink: 0,
                                            padding: `${space.hair}px ${space.xs}px`,
                                            background: alpha(palette.yellow, ALPHA.low),
                                                       border: `1px solid ${alpha(palette.yellow, ALPHA.strong)}`,
                                                       borderRadius: radius.sm,
                                                       color: palette.yellow,
                                                       fontSize: type.size.xs,
                                                       letterSpacing: type.tracking.wide,
                                        }}>
                                        {(item.detected_language || "?").toUpperCase()}
                                        </span>
                                        </label>
                            ))}
                            </div>
                    ))}

                    {hasMore && (
                        <div ref={sentinelRef} style={{ padding: `${space.sm}px ${space.lg}px` }}>
                        {loading && <span style={{ color: palette.dim, fontSize: type.size.sm }}>Loading…</span>}
                        </div>
                    )}
                    </div>
                )}
                </div>
        );
};
