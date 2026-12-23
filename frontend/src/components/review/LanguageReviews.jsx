import { useEffect, useState } from "react";
import { useTheme, alpha, ALPHA } from "../../theme";
import { Btn } from "../atoms/Btn";
import { AudioLanguageReviewSection } from "./AudioLanguageReviewSection";
import { SubtitleLanguageReviewSection } from "./SubtitleLanguageReviewSection";
import { NO_ANSWERS, toSend, withoutSent } from "./languageAnswers";

/* ═══════════════════════════════════════════════════════════════════════════
 * LANGUAGE REVIEWS
 *
 * The audio and subtitle language lists, and the one Apply for both.
 *
 * Nothing is written while choosing, as with the cards above them. Set
 * Language used to send its answer at once, one language at a time, and the
 * first one queued the file's job: a file with three untagged tracks was
 * rewritten up to three times. The answers wait here until Apply, which
 * sends both lists' in one request, and each file gets one job.
 *
 * They are held here and not in the lists because of that one request: a
 * file can have a question in each list, and two requests would be two jobs.
 * Being outside the lists they also outlive a search, a filter and a
 * refresh, so one show can be answered after another before applying.
 ═══════════════════════════════════════════════════════════════════════════ */
const files = n => `${n} ${n === 1 ? "file" : "files"}`;

/* What Apply did, as [message, tone] pairs, from the server's reply rather
 * than from what was sent: a file can be missing, be mid-job, or have been
 * answered elsewhere. */
const outcome = (data, sentConfirmed) => {
    const applied  = data.applied ?? 0;
    const deferred = (data.deferred || []).length;
    const removed  = (data.removed || []).length;
    const problems = (data.errors || []).length;
    const gone     = data.gone ?? 0;
    const said = [];

    if (data.dry_run) {
        /* The preview tone, and its own words. In this mode the questions
         * stay listed, and "Languages set on 1 file" beside a row that has
         * not moved reads as a failure. The choice is stored and applies
         * once the mode is off; a confirmation is not stored at all. */
        if (applied) {
            said.push([`Dry run — no files changed. Languages saved for ${files(applied)}, `
                + `applied once ⟦Dry Run Mode⟧ is off`, "preview"]);
        }
        if (sentConfirmed) {
            said.push(["Dry run — nothing was confirmed, so those files are still flagged",
                "preview"]);
        }
    } else {
        // No "files" for the second: one confirmed in both lists counts twice.
        const done = [applied && `Languages set on ${files(applied)}`,
                      data.confirmed && `${data.confirmed} confirmed correct`]
            .filter(Boolean);
        if (done.length) said.push([done.join(", "), "success"]);
    }
    // Said on its own: the answer deleted a file beside the video.
    if (removed) {
        said.push([`Removed ${removed} subtitle file${removed === 1 ? "" : "s"} `
            + `answered in a language ⟦Keep Subtitle Languages⟧ does not keep`, "neutral"]);
    }
    if (deferred) {
        said.push([`Languages saved for ${files(deferred)} being processed — applied once `
            + `${deferred === 1 ? "its job finishes" : "their jobs finish"}`, "neutral"]);
    }
    /* Not an error: another tab, another device or a finished job settled the
     * question first. Said because its row leaves the list without anything
     * having been done for it here. */
    if (gone) {
        said.push([`${gone} ${gone === 1 ? "answer was" : "answers were"} no longer needed — `
            + `already answered, or the file has gone`, "neutral"]);
    }
    if (problems) {
        said.push([`${files(problems)} ${problems === 1 ? "was" : "were"} not updated — `
            + `see the browser console for details`, applied ? "neutral" : "error"]);
    }
    return said;
};

export const LanguageReviews = ({ api, toast, reviewRefreshKey, onReviewResolved,
                                  onWaitingChange, languageChoices }) => {
    const { palette, space } = useTheme();
    const [audio, setAudio] = useState(NO_ANSWERS);
    const [subtitle, setSubtitle] = useState(NO_ANSWERS);
    const [applying, setApplying] = useState(false);

    const count = which => Object.keys(audio[which]).length + Object.keys(subtitle[which]).length;
    const languages = count("languages");
    const confirmed = count("confirmed");

    /* For ReviewPage, which asks before the page is left with answers in it.
     * Not while Apply runs: they are on their way, and are carried out whether
     * or not the page is still open. */
    const waiting = languages + confirmed > 0 && !applying;
    useEffect(() => { onWaitingChange?.(waiting); }, [waiting, onWaitingChange]);

    const discard = () => { setAudio(NO_ANSWERS); setSubtitle(NO_ANSWERS); };

    const apply = async () => {
        setApplying(true);
        try {
            const r = await fetch(`${api}/api/language-review/apply`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ audio: toSend(audio), subtitle: toSend(subtitle) }),
            });
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            const data = await r.json();
            if (data.errors?.length) {
                console.warn("Language answers: files not updated now:", data.errors);
            }
            outcome(data, confirmed).forEach(([message, tone]) => toast?.(message, tone));
            setAudio(now => withoutSent(now, audio));
            setSubtitle(now => withoutSent(now, subtitle));
            // Both lists, the cards, the Queue and History are read again.
            onReviewResolved?.();
        } catch (err) {
            // The answers stay, to be sent again.
            console.error("Failed to apply language answers", err);
            toast?.("Could not apply these answers", "error");
        } finally {
            setApplying(false);
        }
    };

    const shared = { api, reviewRefreshKey, languageChoices };
    const label = [languages && `${languages} set`, confirmed && `${confirmed} confirmed`]
        .filter(Boolean).join(", ");

    /* The bar sticks to the bottom of the window only while one of the lists
     * is in it, as it cannot leave this div. The cards' own Apply bar is above
     * the div, so the two are never at the bottom together. */
    return (
        <div>
        <AudioLanguageReviewSection {...shared} answers={audio} setAnswers={setAudio} />
        <SubtitleLanguageReviewSection {...shared} answers={subtitle} setAnswers={setSubtitle} />
        {label && (
            <div style={{
                position: "sticky",
                bottom: 0,
                display: "flex",
                justifyContent: "flex-end",
                gap: space.sm,
                padding: `${space.md}px 0`,
                background: palette.bg,
            }}>
            <Btn label="Discard" color={palette.muted} onClick={discard} disabled={applying} />
            <Btn
            label={applying ? "Applying…" : `Apply: ${label}`}
            color={palette.green}
            bg={alpha(palette.green, ALPHA.low)}
            onClick={apply}
            disabled={applying}
            />
            </div>
        )}
        </div>
    );
};
