import { useCallback, useEffect, useRef, useState } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { Btn } from "../atoms/Btn";
import { EmptyState } from "../atoms/EmptyState";
import { ReviewCard } from "./ReviewCard";
import { LanguageReviews } from "./LanguageReviews";
import { AcknowledgedSection } from "./AcknowledgedSection";
import { useUnsavedChanges } from "../../hooks/useUnsavedChanges";

/* ═══════════════════════════════════════════════════════════════════════════
 * MANUAL REVIEW PAGE
 *
 * Everything the pipeline stopped on and wants a decision about. Four
 * surfaces, each with its own backing list:
 *
 * 1. The subtitle questions, as cards. One release of one show is twelve
 *    files with the same tracks, so it is one question, asked once and
 *    answered for all of them. Loaded from /api/queue/review/groups, which
 *    pages by card: a page boundary through the middle of a card cannot be
 *    rendered honestly, because the count on it would be of whatever
 *    happened to fit.
 *
 * 2. Nothing is written while choosing. Answers, per-file exceptions and
 *    skips are staged here and sent together by Apply, so a page of
 *    decisions is one request and one summary rather than a toast per file.
 *    Until then every choice is undone by making another.
 *
 * 3. LanguageReviews, below them: AudioLanguageReviewSection and
 *    SubtitleLanguageReviewSection, separately paginated, separately filtered
 *    lists of tracks whose language needs confirming. They fetch their own
 *    data and take reviewRefreshKey to know when to refetch. Answers wait
 *    there too, with an Apply of their own for the two lists.
 *
 * 4. AcknowledgedSection, last and hidden when empty: files whose undefined
 *    audio tracks have been confirmed correct. Unlike 1-3 it lists decisions
 *    already made rather than work waiting, which is why it stays out of the
 *    way when there are none.
 *
 * The outcome line under a card's choices is not worked out here. Keeping a
 * track holds a file as MKV, but so does DTS audio, and a file already in
 * MP4 converts to nothing: checked against the decision engine, the rule
 * "any keep means it stays MKV" was wrong for six of seven files. The server
 * answers that for the staged choices, through /api/queue/review/preview.
 * ═══════════════════════════════════════════════════════════════════════════ */

const PAGE_SIZE = 25;
/* The most cards one request can ask for: list_review_groups caps limit at
 * 200. A reload asks for as many cards as were loaded, up to this. */
const MAX_RELOAD = 200;
const PREVIEW_DEBOUNCE_MS = 250;

/* A card's answer for one file: the card's choices with that file's own
 * exceptions on top, keyed by the stream numbers THAT file has. The slots are
 * shared across the card; the numbers behind them are not, which is why the
 * endpoints take answers per file. */
const answersForFile = (file, answers, fileAnswers) => {
    const own = { ...answers, ...(fileAnswers || {}) };
    const out = {};
    (file.streams || []).forEach((streamIndex, slot) => {
        if (own[slot] !== undefined) out[streamIndex] = own[slot];
    });
    return out;
};

const blank = () => ({ answers: {}, files: {}, skipped: false });

/* Decided: every file has an answer for every track, its own or the card's.
 *
 * It used to need the card's own row complete, so a card answered file by
 * file — each episode set on its own because they differ — showed every
 * choice made and still sent nothing. A file's own answer for one track
 * does not stand in for the rest: a track it has not set itself takes the
 * card's, as answersForFile does when it builds what is sent. */
const isDecided = (group, staged) =>
    !staged?.skipped
    && (group.files || []).every(file => {
        const own = staged?.files?.[file.file_id] || {};
        return (group.tracks || []).every((_t, slot) =>
            (own[slot] ?? staged?.answers?.[slot]) !== undefined);
    });

/* Whether anything has been chosen on a card, decided or not: a skip, or an
 * answer for one track, the card's or a single file's. */
const hasChoices = staged =>
    !!staged && (staged.skipped
        || [staged.answers, ...Object.values(staged.files)]
            .some(answers => Object.keys(answers).length > 0));

/* What a card's outcome line was worked out for, besides its answers: which
 * files, their stream numbers, and each file as last probed. A file replaced
 * at the same path keeps its stream numbers and its card, so size and mtime
 * are what say it is a different file. */
const filesOf = group => JSON.stringify(
    (group.files || []).map(f => [f.file_id, f.streams, f.size, f.mtime]));

/**
 * What Apply would do to this card, from the per-file outcomes the server
 * returned.
 *
 * "Stays MKV, 1 kept" is true and misleading on its own: it reads as cause
 * and effect, when a file whose audio or video MP4 cannot hold would stay
 * MKV however these tracks are answered. Deleting a subtitle there does
 * nothing the line led anyone to expect, so the two cases say different
 * things. Which one applies is the server's to know, not this function's:
 * the engine reports it per file.
 *
 * No reason is given for why a file cannot be MP4. There can be several,
 * more than one can apply at once, and none of them is actionable from this
 * card — what matters is whether answering differently would change the
 * outcome.
 */
const settledLine = (group, staged, previewed) => {
    const total = previewed.length;
    const converting = previewed.filter(
        o => o.target_container === "mp4" && o.current_container !== "mp4").length;
    /* A source already in MP4 converts to nothing; saying it "converts to
     * MP4" would describe work that is not happening. */
    const alreadyMp4 = previewed.filter(o => o.current_container === "mp4").length;
    const staying = previewed.filter(
        o => o.current_container !== "mp4" && o.target_container !== "mp4");
    const stuck = staying.length > 0
        && staying.every(o => o.blocked_beyond_subtitles);

    /* Each of the card's tracks counted once, from what each file will
     * actually be sent: its own answer, or the card's where it has none, as
     * answersForFile builds it. Only the card's row used to count, so a card
     * answered file by file said nothing of its answers, and a track kept on
     * the card but deleted on every file was still called kept, with advice
     * to delete it. A track the files answer differently is counted as such,
     * so the counts never add up to more tracks than the card has. */
    const chosen = (group.tracks || []).map((_t, slot) => new Set(
        (group.files || [])
            .map(f => staged?.files?.[f.file_id]?.[slot] ?? staged?.answers?.[slot])
            .filter(choice => choice !== undefined)));
    const count = choice => chosen.filter(
        set => set.size === 1 && set.has(choice)).length;
    const differs = chosen.filter(set => set.size > 1).length;
    const keeps = chosen.some(set => set.has("keep"));
    const parts = [
        count("keep")    && `${count("keep")} kept`,
        count("extract") && `${count("extract")} to SRT`,
        count("remove")  && `${count("remove")} deleted`,
        differs          && `${differs} ${differs === 1 ? "differs" : "differ"} by file`,
    ].filter(Boolean);
    const tail = parts.length ? `, ${parts.join(", ")}` : "";

    if (alreadyMp4 === total) return `Stays MP4${tail}`;
    if (converting === total) return `Converts to MP4${tail}`;

    if (converting === 0) {
        const held = `Stays MKV${tail}`;
        if (stuck) return `${held} — it stays MKV whatever you choose here`;
        /* Only a kept track can be the thing holding it, so with nothing kept
         * there is no "delete this and it converts" to offer: the file is not
         * converting for a reason this card cannot change. Any file keeping
         * one counts, including where the others delete it. */
        return keeps
            ? `${held} — delete the kept tracks and it converts to MP4`
            : held;
    }

    /* "stay as they are" rather than "stay MKV": the files in one card share
     * their subtitle tracks, not their container, so the ones not converting
     * are not necessarily MKVs. */
    const line = `Converts ${converting} of ${total} to MP4${tail}. `
        + `The other ${total - converting} stay as they are`;
    return stuck ? `${line} whatever you choose here.` : `${line}.`;
};

/* The outcome line, with the files these answers do not settle set apart.
 *
 * A file can still be in review after every flagged track is answered: the
 * preview decides it again under the current settings, and a change since
 * the review was raised (a language added to the keep list, say) can give
 * it a new track to ask about. A decision that holds a file says nothing
 * about its container, so describing one for it would be invented: such a
 * file read "Stays MKV, 2 deleted" when nothing would be deleted or done.
 * Those files are counted and said to need review again, and the line is
 * worked out from the rest, the way refused files are reported. */
const outcomeLine = (group, staged, previewed) => {
    if (!previewed || previewed.length === 0) return null;
    const settled = previewed.filter(o => !o.still_in_review);
    const unsettled = previewed.length - settled.length;
    if (unsettled === 0) return settledLine(group, staged, previewed);
    if (settled.length === 0) {
        return unsettled === 1
            ? "Still needs review after these answers: there is something else to ask about it"
            : `All ${unsettled} still need review after these answers: there is something else to ask about them`;
    }
    return `${unsettled} of ${previewed.length} files still need review after these answers. `
        + `The others: ${settledLine(group, staged, settled)}`;
};

/* The outcome line with the files the preview refused put first.
 *
 * The preview checks each answer the way Apply will, so that a card can say
 * a choice cannot be carried out while it is still being made. The page
 * used to drop that half of the response, so a card with one file refused
 * said "Converts to MP4" about all of them and the refusal surfaced only
 * after Apply.
 *
 * `line` is worked out from the files that were answerable, as it always
 * was; this says how many were not, and why. The first refusal is given
 * with its file's name, because the reasons name stream numbers and those
 * differ from file to file — a reason read against the wrong file points at
 * the wrong track. The rest are counted, not listed: a card of forty files
 * refused for the same cause would otherwise be forty copies of one
 * sentence. */
const withRefusals = (group, line, errors) => {
    if (!errors || errors.length === 0) return line;
    const [first] = errors;
    const file = (group.files || []).find(f => f.file_id === first.file_id);
    const more = errors.length > 1 ? ` (and ${errors.length - 1} more)` : "";
    const reason = `${file ? file.filename : `File ${first.file_id}`}: `
        + `${String(first.error).replace(/\.$/, "")}${more}`;
    if (!line) return `None of these files can be answered as chosen: ${reason}`;
    const total = (group.files || []).length;
    return `${errors.length} of ${total} files can't be answered as chosen: ${reason}. `
        + `The others: ${line}`;
};

export const ReviewPage = ({ api, toast, reviewRefreshKey = 0, onReviewResolved,
                             onDirtyChange }) => {
    const { palette, type, space, radius } = useTheme();

    /* The languages both lists' boxes offer, loaded once for the two. Without
     * them, a three-letter code can still be typed there (LanguageSearch), so
     * a failure is logged and not shown. */
    const [languageChoices, setLanguageChoices] = useState(null);
    useEffect(() => {
        let gone = false;
        (async () => {
            try {
                const r = await fetch(`${api}/api/settings/languages`);
                if (!r.ok) throw new Error(`HTTP ${r.status}`);
                const choices = await r.json();
                if (!Array.isArray(choices?.languages)) throw new Error("not a list of languages");
                if (!gone) setLanguageChoices(choices);
            } catch (err) {
                console.error("Failed to load the language list", err);
            }
        })();
        return () => { gone = true; };
    }, [api]);

    const [groups, setGroups] = useState([]);
    const [totalGroups, setTotalGroups] = useState(0);
    const [totalFiles, setTotalFiles] = useState(0);
    const [loading, setLoading] = useState(false);
    const [staged, setStaged] = useState({});      // card key -> { answers, files, skipped }
    const [outcomes, setOutcomes] = useState({});  // card key -> sentence
    const [applying, setApplying] = useState(false);
    /* card key -> { card, files }: the staged answers and the files the card's
     * last preview was sent for, for as long as that preview still describes
     * the card. It is forgotten when the card changes, when the preview
     * fails, and at Apply; a response whose record is gone is dropped. See
     * the outcome-line effect. */
    const previewed = useRef({});
    /* Where the next page starts, as the SERVER counts it: advanced by the
     * number of cards each response carried, not by how many are on screen.
     *
     * Those two used to be the same number, and are not any more, because a
     * card that arrives twice is now dropped (below). The list can move
     * between two page loads — a card answered in another tab shifts
     * everything after it — so the next page can open on a card already
     * shown. Paging on groups.length after dropping it would ask for the same
     * offset again and again, and the sentinel, still in view, would keep
     * asking. usePaginatedFetch advances the same way for the same reason. */
    const [nextOffset, setNextOffset] = useState(0);

    const sentinelRef = useRef(null);
    const hasMore = nextOffset < totalGroups;

    /* Which list a page load belongs to. Every first-page load starts a new
     * one; a later page belongs to whichever is current when it is asked
     * for. A load that finishes after a newer list has started is dropped —
     * its cards, its offset and its totals.
     *
     * Without this a refresh raced whatever was already in flight. A later
     * page asked for before a refresh landed after it and was appended to
     * the new list, bringing back cards answered in the meantime with the
     * old list's offset and totals. Two refreshes close together (two jobs
     * finishing, or Apply's reload and the refresh that follows it) could
     * finish in the wrong order and leave the older list on screen.
     * usePaginatedFetch does the same, for the same reason. */
    const generation = useRef(0);

    /* nextOffset as of the last page that landed, for loadPage to read
     * without depending on it. */
    const loadedRef = useRef(0);

    const loadPage = useCallback(async (offset) => {
        const mine = offset === 0 ? ++generation.current : generation.current;
        /* A first-page load reloads the list on screen, so it asks for as
         * many cards as were loaded. Asking for one page dropped every card
         * past it each time a job finished or a file was queued — the card
         * being answered included: its staged answers were kept, but it left
         * the page until scrolled back to. */
        const limit = offset === 0
            ? Math.min(MAX_RELOAD, Math.max(PAGE_SIZE, loadedRef.current))
            : PAGE_SIZE;
        setLoading(true);
        try {
            const r = await fetch(
                `${api}/api/queue/review/groups?limit=${limit}&offset=${offset}`);
            const data = await r.json();
            if (generation.current !== mine) return;
            const page = data.groups || [];
            /* A card already on the page is not added again. Its key is its
             * identity now — folder and flagged tracks, not position — so a
             * repeat is the same question, and showing it twice would send
             * its files twice on Apply and put two elements under one React
             * key. */
            setGroups(prev => {
                if (offset === 0) return page;
                const shown = new Set(prev.map(g => g.key));
                return [...prev, ...page.filter(g => !shown.has(g.key))];
            });
            setNextOffset(offset + page.length);
            loadedRef.current = offset + page.length;
            setTotalGroups(data.total_groups || 0);
            setTotalFiles(data.total_files || 0);
        } catch (err) {
            console.error("Failed to load review cards", err);
        } finally {
            /* Not for a load that has been superseded: the newer one is still
             * running, and clearing loading under it lets the sentinel ask
             * for the next page of the old list before the new one arrives. */
            if (generation.current === mine) setLoading(false);
        }
    }, [api]);

    /* Staging survives a refresh. It used to be dropped, on the grounds that
     * the cards might not be the same cards any more — true while a card's
     * key was its position. It is not now: the key is the folder and the
     * flagged tracks, so a card that comes back under the same key is the
     * same question.
     *
     * Dropping it cost more than it protected. reviewRefreshKey is bumped
     * whenever a job finishes or a file is queued, so on a busy queue every
     * finished job erased every choice not yet applied.
     *
     * Nothing is pruned. Apply and the button count only the cards loaded,
     * so an answer whose card is not on the page does nothing: it reattaches
     * if the card comes back on a later page, and goes at the next Apply if
     * not. The stream numbers are worked out at Apply from the card as last
     * loaded, so a file re-probed in between is sent its new ones. A file
     * that has joined the card since the choice takes the card's answer:
     * it has the same tracks in the same folder, which is what the card is.
     *
     * The outcome lines are kept too, for the same reason: a card that comes
     * back with the same files is the same sentence. The effect that works
     * them out drops and recomputes the line of any card whose files did
     * change. */
    useEffect(() => {
        loadPage(0);
    }, [loadPage, reviewRefreshKey]);

    useEffect(() => {
        const sentinel = sentinelRef.current;
        if (!sentinel || !hasMore || loading) return;
        const observer = new IntersectionObserver(
            ([entry]) => { if (entry.isIntersecting) loadPage(nextOffset); },
            { threshold: 0 },
        );
        observer.observe(sentinel);
        return () => observer.disconnect();
    }, [hasMore, loading, nextOffset, loadPage]);

    // ── Staging ───────────────────────────────────────────────────────────────
    const choose = (key, slot, choice) => setStaged(prev => {
        const card = { ...blank(), ...prev[key] };
        return { ...prev, [key]: { ...card, answers: { ...card.answers, [slot]: choice } } };
    });

    const chooseForFile = (key, fileId, slot, choice) => setStaged(prev => {
        const card = { ...blank(), ...prev[key] };
        const own = { ...(card.files[fileId] || {}), [slot]: choice };
        return { ...prev, [key]: { ...card, files: { ...card.files, [fileId]: own } } };
    });

    const revertFileToCard = (key, fileId) => setStaged(prev => {
        const card = { ...blank(), ...prev[key] };
        const files = { ...card.files };
        delete files[fileId];
        return { ...prev, [key]: { ...card, files } };
    });

    const toggleSkip = key => setStaged(prev => {
        const card = { ...blank(), ...prev[key] };
        return { ...prev, [key]: { ...card, skipped: !card.skipped } };
    });

    // ── The outcome line, from the engine ─────────────────────────────────────
    /* Only the cards whose line could have changed are previewed: their
     * answers are not the ones last sent, or their files are not.
     *
     * It used to preview every decided card on every change. Answering one
     * card sent a request for each card already answered, one after
     * another, and each is an engine run per file — and once staging
     * survived a refresh, every finished job did the same.
     *
     * What was sent is recorded when the request goes out, not when this
     * effect runs. Answering a second card inside the debounce runs this
     * again and cancels the first timer, so a record made here would mark
     * the first card as done when nothing had been sent for it.
     *
     * A card whose files changed loses its line at once rather than when the
     * new one arrives. The old one is about files the card no longer has.
     * A card whose answers changed keeps its line until then, as it always
     * has. */
    useEffect(() => {
        const stale = [];
        const due = [];
        for (const g of groups) {
            const last = previewed.current[g.key];
            const filesNow = filesOf(g);
            if (last && last.files !== filesNow) stale.push(g.key);
            if (isDecided(g, staged[g.key])
                && (!last || last.card !== staged[g.key] || last.files !== filesNow)) {
                due.push(g);
            }
        }
        /* A card due for a preview has changed since its last one was sent,
         * so that one is out of date whenever it lands — including in the
         * debounce before the new request goes out. Forgetting it here is
         * what makes the checks below drop it. It is not a record of
         * something sent: the timer below makes that, when it sends. */
        due.forEach(g => { delete previewed.current[g.key]; });
        if (stale.length) {
            setOutcomes(prev => {
                if (!stale.some(key => key in prev)) return prev;
                const next = { ...prev };
                stale.forEach(key => { delete next[key]; });
                return next;
            });
        }
        if (due.length === 0) return;

        const timer = setTimeout(async () => {
            const sent = due.map(group => {
                const record = { card: staged[group.key], files: filesOf(group) };
                previewed.current[group.key] = record;
                return [group, record];
            });
            for (const [group, record] of sent) {
                /* Changed while an earlier card in this batch was waiting on
                 * its response. Whatever this would bring back would be
                 * dropped below, so it is not asked for. */
                if (previewed.current[group.key] !== record) continue;
                const card = record.card;
                const body = {
                    files: group.files.map(f => ({
                        file_id: f.file_id,
                        answers: answersForFile(f, card.answers, card.files[f.file_id]),
                    })),
                };
                try {
                    const r = await fetch(`${api}/api/queue/review/preview`, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(body),
                    });
                    /* A refusal of the whole request, not of some files in
                     * it: the file limit is the one the endpoint raises
                     * itself, and a malformed body or a crash answers the
                     * same way. Its body is an error, and read as a result
                     * it has no outcomes and showed nothing, silently. It is
                     * a failed preview. */
                    if (!r.ok) throw new Error(`Preview answered ${r.status}`);
                    const data = await r.json();
                    /* Used only if the card has not changed since this was
                     * sent. A response can outlive its question: a slow one
                     * for answers since changed would otherwise land after
                     * the one for the answers on screen and replace it. */
                    if (previewed.current[group.key] !== record) continue;
                    setOutcomes(prev => ({
                        ...prev,
                        [group.key]: withRefusals(group,
                            outcomeLine(group, card, data.outcomes), data.errors),
                    }));
                } catch (err) {
                    /* No line rather than a guessed one. A sentence the engine
                     * did not produce is the thing this endpoint exists to stop
                     * being invented. */
                    console.error("Failed to preview review decisions", err);
                    /* The same test as above: a failure for a question since
                     * replaced says nothing about the line now on the card,
                     * and taking that line down would lose a correct one. */
                    if (previewed.current[group.key] !== record) continue;
                    setOutcomes(prev => ({ ...prev, [group.key]: null }));
                    // Forgotten, so the next change or refresh asks again.
                    delete previewed.current[group.key];
                }
            }
        }, PREVIEW_DEBOUNCE_MS);
        return () => clearTimeout(timer);
    }, [api, groups, staged]);

    // ── Apply ─────────────────────────────────────────────────────────────────
    const decidedCards = groups.filter(g => isDecided(g, staged[g.key]));
    const skippedCards = groups.filter(g => staged[g.key]?.skipped);
    const decidedFiles = decidedCards.reduce((n, g) => n + g.files.length, 0);
    const skippedFiles = skippedCards.reduce((n, g) => n + g.files.length, 0);

    /* What leaving the page would lose: choices on the cards shown, and the
     * language lists' answers. Not what a running Apply has taken, as
     * LanguageReviews says of its own. */
    const [languagesWaiting, setLanguagesWaiting] = useState(false);
    const cardsWaiting = !applying && groups.some(g => hasChoices(staged[g.key]));
    useUnsavedChanges(cardsWaiting || languagesWaiting, onDirtyChange);

    const apply = async () => {
        setApplying(true);
        const body = {
            files: decidedCards.flatMap(g => g.files.map(f => ({
                file_id: f.file_id,
                answers: answersForFile(f, staged[g.key].answers,
                                        staged[g.key].files[f.file_id]),
            }))),
            skips: skippedCards.flatMap(g => g.files.map(f => f.file_id)),
        };
        try {
            const r = await fetch(`${api}/api/queue/review/apply`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
            const data = await r.json();
            if (!r.ok) throw new Error("Apply failed");

            /* Counted from what the server reported, not from what was sent: a
             * file whose tracks changed under the page is refused, and calling
             * that applied would report the request rather than the result.
             *
             * But the server reports a skip as an outcome too, with the same
             * fields as an answer, so counting outcomes alone called every
             * skipped file answered — "2 files answered" under a button that
             * had just said "0 decided, 2 skipped". Each outcome is placed by
             * which list its file was sent in: still the server's word for
             * what happened, and the page's own for what was asked. */
            const sentAsSkip = new Set(body.skips);
            const outcomes = data.outcomes || [];
            const skipped  = outcomes.filter(o => sentAsSkip.has(o.file_id)).length;
            const applied  = outcomes.length - skipped;
            const refused  = (data.errors || []).length;
            const files = n => `${n} ${n === 1 ? "file" : "files"}`;
            let summary = applied || !skipped
                ? `${files(applied)} answered`
                : `${files(skipped)} skipped`;
            if (applied && skipped) summary += `, ${skipped} skipped`;
            if (refused) summary += `, ${refused} could not be`;
            toast?.(summary, refused ? "warning" : "success");
            setStaged({});
            setOutcomes({});
            /* Every question on the page has been answered or dropped, so a
             * preview still in flight has nothing left to describe. Without
             * this it would land on a card with no answers — one the server
             * refused, still on the page — and the line shows regardless. */
            previewed.current = {};
            /* Reloaded here, and then again: in the app onReviewResolved
             * bumps reviewRefreshKey, and the refresh effect above loads the
             * first page a second time once this one has finished. The two
             * run one after the other, not together, so nothing is dropped;
             * the second fetches the same list and replaces the first.
             *
             * The bump is not for the cards. It is for the language sections
             * rendered below them, which watch that key (see
             * refreshAfterReviewResolved in useAppData). Leaving the cards'
             * reload to it instead would make answered cards leaving the
             * page depend on App.jsx passing the callback down, and there is
             * no App-level test to notice if it stopped. One extra request
             * per Apply is the price. */
            await loadPage(0);
            onReviewResolved?.();
        } catch (err) {
            console.error("Failed to apply review decisions", err);
            toast?.("Could not apply these decisions", "error");
        } finally {
            setApplying(false);
        }
    };

    const applyLabel = applying
        ? "Applying…"
        : skippedFiles
            ? `Apply: ${decidedFiles} decided, ${skippedFiles} skipped`
            : `Apply: ${decidedFiles} decided`;

    return (
        <div style={{ maxWidth: 860, margin: "0 auto", padding: `${space.max}px ${space.huge}px` }}>

        <div style={{ marginBottom: space.huge }}>
        <div style={{ display: "flex", alignItems: "center", gap: space.md, marginBottom: space.sm }}>
        <span style={{ color: palette.yellow, fontSize: type.size.xxl }}>⚠</span>
        <span style={{ color: palette.dim, fontSize: type.size.xs,
            letterSpacing: type.tracking.max, fontWeight: type.weight.bold }}>
        MANUAL REVIEW
        </span>
        <span style={{
            padding: `0 ${space.xs}px`,
            background: alpha(palette.yellow, ALPHA.mild),
            border: `1px solid ${alpha(palette.yellow, ALPHA.strong)}`,
            borderRadius: radius.sm,
            color: palette.yellow,
            fontSize: type.size.xs,
        }}>
        {totalFiles}
        </span>
        </div>
        <p style={{ color: palette.muted, fontSize: type.size.md, margin: 0,
            lineHeight: type.leading.relaxed }}>
        Subtitle tracks that cannot be converted to external SRT, embedded
        fonts only MKV can hold, and text subtitles FFmpeg could not read.
        Files with the same tracks in the same folder are one card: choose
        once and it applies to all of them. Nothing changes until you press
        Apply.
        </p>
        </div>

        {groups.length === 0 && !loading
            ? <EmptyState msg="No subtitle questions waiting — flagged languages, if any, are listed below." />
            : groups.map(group => (
                <ReviewCard
                key={group.key}
                group={group}
                answers={staged[group.key]?.answers}
                fileAnswers={staged[group.key]?.files}
                skipped={!!staged[group.key]?.skipped}
                outcome={outcomes[group.key]}
                onChoose={(slot, choice) => choose(group.key, slot, choice)}
                onChooseForFile={(fileId, slot, choice) =>
                    chooseForFile(group.key, fileId, slot, choice)}
                onUseGroupChoice={fileId => revertFileToCard(group.key, fileId)}
                onToggleSkip={() => toggleSkip(group.key)}
                />
            ))
        }

        <div ref={sentinelRef} style={{ height: 1 }} />

        {(decidedFiles > 0 || skippedFiles > 0) && (
            <div style={{
                position: "sticky",
                bottom: 0,
                display: "flex",
                justifyContent: "flex-end",
                padding: `${space.md}px 0`,
                background: palette.bg,
            }}>
            <Btn
            label={applyLabel}
            color={palette.green}
            bg={alpha(palette.green, ALPHA.low)}
            onClick={apply}
            disabled={applying}
            />
            </div>
        )}

        <LanguageReviews api={api} toast={toast} reviewRefreshKey={reviewRefreshKey}
        onReviewResolved={onReviewResolved} onWaitingChange={setLanguagesWaiting}
        languageChoices={languageChoices} />
        {/* Last, and hidden when empty. It is a record of past decisions
          * rather than work waiting, so it must not push the two language
          * lists down the page on the libraries that have none. */}
        <AcknowledgedSection api={api} refreshKey={reviewRefreshKey} toast={toast} />
        </div>
    );
};
