import { useState, useEffect, useRef, useMemo } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { Btn } from "../atoms/Btn";
import { EmptyState } from "../atoms/EmptyState";
import { LanguageSelect } from "../settings/LanguageSelect";
import { indexChoices } from "../settings/languageKeep";
import { usePaginatedFetch } from "../../hooks/usePaginatedFetch";
import { answerFor, withConfirmed, withLanguage, withoutAnswer } from "./languageAnswers";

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
 * It lists, and it marks: Set Language and Confirm Correct put an answer on
 * the ticked rows and send nothing. What they mark is held by the parent,
 * LanguageReviews, which has the one Apply for both lists.
 *
 * The old header argued the mirroring was deliberate because the two flag
 * independent things. That is true of the DATA and stays true: each mount
 * has its own endpoint, its own selection, its own answers and its own
 * paginated list. It was never an argument for duplicating the markup, and
 * the cost had started to show — the error handling for a failed bulk action
 * had to be written twice, and the rationale for facet retention was spelled
 * out in one copy and left unexplained in the other.
 *
 * Everything that genuinely differs between the two is a prop.
 ═══════════════════════════════════════════════════════════════════════════ */
export const LanguageReviewSection = ({
    api,
    reviewRefreshKey = 0,
    languageChoices = null,   // for the language box; null until they load
    answers,      // given here and not applied yet (languageAnswers.js)
    setAnswers,   // a state setter: takes a function of the answers so far
    // ── per-flavour configuration ──────────────────────────────────────────
    endpoint,     // "/api/audio-language-review/"
    accent,       // palette colour the whole section is tinted with
    glyph,        // single character beside the heading
    heading,      // "AUDIO LANGUAGE REVIEW"
    blurb,        // explanatory paragraph under the heading
    filterTitle,  // tooltip on the language dropdown
    emptyMessage, // shown when nothing is flagged at all
    trackNoun,    // "audio language" / "subtitle language", names the box
}) => {
    const { palette, type, space, radius, surface } = useTheme();
    const [search,          setSearch]          = useState("");
    const [debouncedSearch, setDebouncedSearch] = useState("");
    const [language,        setLanguage]        = useState("");
    const [selected,        setSelected]        = useState(new Set());
    const [targetLang,      setTargetLang]      = useState("eng");
    // The box holds text that names no one language: nothing to set yet.
    const [langUnclear,     setLangUnclear]     = useState(false);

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
    //
    // reviewRefreshKey comes from the WebSocket layer and fires when a scan, a
    // webhook-queued file or a finished job may have written new flag rows, and
    // after Apply — without it, a scan could surface twenty new mismatches
    // while this list kept showing whatever it fetched on mount, until the
    // page was navigated away from and back.
    const { items: fetched, total, loading, hasMore, loadMore, raw } = usePaginatedFetch(
        api, endpoint, reviewRefreshKey, debouncedSearch, 100,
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

        /* The ticks go when the user changes what the list is of, with a new
         * search or language filter, and once they have been used (markTicked
         * below).
         *
         * Not on reviewRefreshKey. It is bumped whenever a job finishes, a
         * file is queued or a scan ends, so on a busy queue every finished
         * job unticked whatever the user was in the middle of choosing. The
         * review cards above dropped their staged answers the same way until
         * ReviewPage kept them; these lists keep their ticks for the same
         * reason.
         *
         * A tick whose track has left the list is kept but does nothing: the
         * buttons count, and mark, only ticked tracks still listed (ticked
         * below). One whose track is merely not loaded again yet comes back
         * ticked when it is. */
        useEffect(() => {
            setSelected(new Set());
        }, [debouncedSearch, language]);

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

        /* Select all takes the rows with no answer yet. An answered row used to
         * leave the list, so "the odd ones first, then select all the rest"
         * worked; now that it stays until Apply, all of them would put one
         * language over every answer given. A row can still be ticked by
         * itself to change its answer. */
        const unanswered = items.filter(i => !answerFor(answers, i));
        const allSelected = unanswered.length > 0 && unanswered.every(i => selected.has(i.id));
        const toggleAll = () => {
            setSelected(allSelected ? new Set() : new Set(unanswered.map(i => i.id)));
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

        /* The ticked tracks still listed: what both buttons mark. The selection
         * outlives a refresh from outside (see the effect that clears it), so
         * it can hold a track answered elsewhere or resolved by a finished job
         * since it was ticked. */
        const ticked = items.filter(i => selected.has(i.id));

        /* CONFIRM CORRECT counts files and SET LANGUAGE counts tracks, because
         * that is what each is about. The first counted tracks as well once:
         * three und subtitles on one release, which is the ordinary case for
         * forced/dub/SDH, offered IGNORE (3) and then said "Ignoring 1 file". */
        const tickedFiles = new Set(ticked.map(i => i.file_id)).size;

        const markTicked = change => {
            setAnswers(change);
            setSelected(new Set());
        };
        const applyLanguage = () =>
            markTicked(now => withLanguage(now, ticked, targetLang, items));
        const confirmTicked = () => markTicked(now => withConfirmed(now, ticked));

        const languageIndex = useMemo(() => indexChoices(languageChoices), [languageChoices]);
        /* "→ French" or "✓ Correct", or null. */
        const answerText = row => {
            const answer = answerFor(answers, row);
            if (!answer) return null;
            if (answer.correct) return "✓ Correct";
            return `→ ${languageIndex.byCode.get(answer.language)?.name ?? answer.language}`;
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
                {/* Narrow enough that on a phone it and SET LANGUAGE share a
                  * row where the theme's type allows it (Midnight and Dawn, at
                  * 390px). */}
                <LanguageSelect
                label={`Set ${trackNoun} to`}
                value={targetLang}
                onChange={setTargetLang}
                onUnclear={setLangUnclear}
                choices={languageChoices}
                width={160}
                />
                {/* The counts name their units. The two buttons deliberately
                  * count different things — see tickedFiles above, and the
                  * bug it records: IGNORE (3) followed by "Ignoring 1 file".
                  * The numbers were fixed then; the labels still gave the
                  * reader nothing to reconcile them with, so three und
                  * subtitles on one release read as "3" next to "1" with no
                  * explanation on screen. */}
                <Btn
                label={`SET LANGUAGE (${ticked.length} ${ticked.length === 1 ? "track" : "tracks"})`}
                color={palette.green}
                bg={alpha(palette.green, ALPHA.low)}
                onClick={applyLanguage}
                disabled={ticked.length === 0 || langUnclear}
                />
                {/* Was IGNORE, which reads as "dismiss" or "not now". It is
                  * neither. It asserts the existing tag is right, deletes
                  * every flag row for the file, and the scanner then refuses
                  * to create new ones for a file already marked — so the file
                  * never comes back and no language can be given for it
                  * again. Only Ask again in the file's details window takes
                  * it back, and it takes back every other answer stored for
                  * the file with it; see ignore_flags in _language_review.py,
                  * which blocks this in dry-run mode for that reason.
                  *
                  * A word that sounds temporary should not be the label on a
                  * one-way door. */}
                <Btn
                label={`CONFIRM CORRECT (${tickedFiles} ${tickedFiles === 1 ? "file" : "files"})`}
                color={palette.dim}
                bg="transparent"
                onClick={confirmTicked}
                disabled={ticked.length === 0}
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
                {" gives the selected tracks the language in the box. "}
                <b style={{ color: palette.text }}>CONFIRM CORRECT</b>
                {" says the tags on those files are already right, and those files are not flagged for language again. It lasts until a file is replaced by a release with different tracks, or you press Ask again in its details window. Both only mark your answers: nothing changes until you press Apply, which takes the answers from both language lists."}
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
                        <input type="checkbox" checked={allSelected} onChange={toggleAll}
                        disabled={unanswered.length === 0} />
                        <span style={{ color: palette.dim, fontSize: type.size.xs, letterSpacing: type.tracking.normal }}>
                        {unanswered.length === items.length
                            ? `SELECT ALL LOADED (${items.length}${total > items.length ? ` of ${total}` : ""})`
                            : `SELECT ALL UNANSWERED (${unanswered.length} of ${items.length} loaded)`}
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

                            {group.tracks.map(item => {
                                /* The sidecar's name when there is one, because it
                                 * is what the answer will rename — and because
                                 * "which of these three is the forced one" cannot
                                 * be answered from a stream index. */
                                const track = item.extracted_path
                                    ? item.extracted_path.split("/").pop()
                                    : `Stream ${item.stream_index}`;
                                const answer = answerText(item);
                                return (
                                <div
                                key={item.id}
                                style={{
                                    display: "flex",
                                    alignItems: "stretch",
                                    borderBottom: `1px solid ${palette.border}`,
                                    background: selected.has(item.id) ? surface.rowSelectedBg : "transparent",
                                }}
                                >
                                {/* A <label> rather than a div with onClick. Its only job is
                                  * to toggle the checkbox inside it, and a label does that
                                  * natively: the whole row becomes the click target, the row text
                                  * becomes the checkbox's accessible name, and there is exactly
                                  * one tab stop.
                                  *
                                  * role="button" plus tabIndex would have been worse — a second tab
                                  * stop per row doing the same thing as the checkbox beside it, and
                                  * a name that has to be written by hand and kept in step with the
                                  * text. The × is outside it: a label holds one control. */}
                                <label
                                style={{
                                    flex: 1,
                                    minWidth: 0,
                                    display: "flex",
                                    alignItems: "center",
                                    columnGap: space.md,
                                    padding: `${space.hair}px ${space.lg}px ${space.hair}px ${space.xl}px`,
                                    cursor: "pointer",
                                    /* On a phone the answer goes under the track's name
                                     * instead of squeezing it: beside it, the name was
                                     * left 15 to 136px, and the end of a sidecar's name
                                     * is what tells two of them apart. A row with no
                                     * answer stays on one line. */
                                    flexWrap: answer ? "wrap" : "nowrap",
                                }}
                                >
                                <input
                                type="checkbox"
                                checked={selected.has(item.id)}
                                onChange={() => toggleOne(item.id)}
                                />
                                <span style={{
                                    flex: answer ? "1 1 150px" : 1,
                                    minWidth: 0,
                                    color: palette.muted,
                                    fontSize: type.size.sm,
                                    overflow: "hidden",
                                    textOverflow: "ellipsis",
                                    whiteSpace: "nowrap",
                                }}>
                                {track}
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
                                {answer && (
                                    <span style={{
                                        marginLeft: "auto",
                                        color: palette.green,
                                        fontSize: type.size.sm,
                                        fontWeight: type.weight.bold,
                                    }}>
                                    {answer}
                                    </span>
                                )}
                                </label>
                                {answer && (
                                    <button
                                    onClick={() => setAnswers(now => withoutAnswer(now, item))}
                                    aria-label={`Take back the answer for ${track}`}
                                    title="Take this answer back"
                                    style={{
                                        flexShrink: 0,
                                        width: 32,
                                        padding: 0,
                                        background: "transparent",
                                        border: "none",
                                        color: palette.muted,
                                        fontFamily: type.family,
                                        fontSize: type.size.lg,
                                        cursor: "pointer",
                                    }}
                                    >
                                    ×
                                    </button>
                                )}
                                </div>
                                );
                            })}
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
