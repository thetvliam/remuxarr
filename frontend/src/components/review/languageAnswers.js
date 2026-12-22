/* ═══════════════════════════════════════════════════════════════════════════
 * LANGUAGE ANSWERS
 *
 * The answers given in one language list and not applied yet, as plain data:
 *
 *   languages  a language for a track, { flag_id, flagged_at, language }
 *   confirmed  "the tags on this file are right", { file_id, file_added_at }
 *
 * each kept as it is sent to POST /api/language-review/apply, under a key.
 * LanguageReviews holds one of these for each list and sends them; the list
 * (LanguageReviewSection) shows them and changes them through the functions
 * here, none of which changes what it is given.
 *
 * A key is the row's id and when the row was made. The id alone is given
 * again once its row is deleted, and answers are held for as long as the
 * reader likes: under the id, an answer for a film that has gone would show
 * on, and be sent for, whichever question had taken its place.
 *
 * Confirming is about a file and answering about a track, so one file can
 * have both. A track with a language of its own keeps it, and the
 * confirmation is about the others.
 ═══════════════════════════════════════════════════════════════════════════ */
export const NO_ANSWERS = { languages: {}, confirmed: {} };

const trackKey = row => `${row.id}@${row.flagged_at}`;
const fileKey  = row => `${row.file_id}@${row.file_added_at}`;

/** A row's answer: { language }, { correct: true }, or null for none. */
export const answerFor = (answers, row) => {
    const own = answers.languages[trackKey(row)];
    if (own) return { language: own.language };
    return answers.confirmed[fileKey(row)] ? { correct: true } : null;
};

/** `listed` is every row on screen, to see which files are left with a track
 *  that has no language of its own. */
export const withLanguage = (answers, rows, language, listed) => {
    const languages = { ...answers.languages };
    for (const row of rows) {
        languages[trackKey(row)] = { flag_id: row.id, flagged_at: row.flagged_at, language };
    }
    /* A confirmation with every track of its file given a language is about
     * nothing. Sent all the same, it would mark the file as never to be
     * asked about again, with no row on screen saying so. */
    const confirmed = { ...answers.confirmed };
    for (const key of new Set(rows.map(fileKey))) {
        if (listed.every(row => fileKey(row) !== key || languages[trackKey(row)])) {
            delete confirmed[key];
        }
    }
    return { languages, confirmed };
};

export const withConfirmed = (answers, rows) => {
    const languages = { ...answers.languages };
    const confirmed = { ...answers.confirmed };
    for (const row of rows) {
        delete languages[trackKey(row)];
        confirmed[fileKey(row)] = { file_id: row.file_id, file_added_at: row.file_added_at };
    }
    return { languages, confirmed };
};

/** Take back what the row shows: its own language, or else its file's
 *  confirmation, which the file's other rows were showing too. */
export const withoutAnswer = (answers, row) => {
    const languages = { ...answers.languages };
    const confirmed = { ...answers.confirmed };
    if (languages[trackKey(row)]) delete languages[trackKey(row)];
    else delete confirmed[fileKey(row)];
    return { languages, confirmed };
};

/** What is left once `sent` has been applied. An answer given or changed
 *  while the request ran is another object than the one sent, and stays. */
export const withoutSent = (answers, sent) => {
    const left = (now, then) => Object.fromEntries(
        Object.entries(now).filter(([key, answer]) => then[key] !== answer));
    return { languages: left(answers.languages, sent.languages),
             confirmed: left(answers.confirmed, sent.confirmed) };
};

export const toSend = answers => ({ languages: Object.values(answers.languages),
                                    confirmed: Object.values(answers.confirmed) });
