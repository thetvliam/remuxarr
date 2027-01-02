"""
Language Answers API
====================
POST /api/language-review/apply — apply answers from both language lists at once

The two lists have an apply and an ignore route each (_language_review.py),
which take one language, or one kind of answer, for one list. Answering a
file's tracks through them takes a request for each language, and the first
request queues the file's job. Measured with the real app: an MKV with one
untagged audio track and two untagged subtitles inside it, answered three
seconds apart, was written three times; its answers sent here, once.
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.profiles_gate import needs_readable_profiles
from app.api.routes import audio_language, subtitle_language
from app.api.routes._language_review import (
    IgnoreRequest, answer_for, apply_answers, checked_language, row_stamp,
)
from app.database.models import MediaFile
from app.database.session import get_db

router = APIRouter(prefix="/api/language-review", tags=["language-review"])


# flagged_at and file_added_at are the list's own, sent back as they came.
# They are required, null included, so that leaving one out is an error and
# not an answer given to whichever row has the id by now (row_stamp).
class LanguageAnswer(BaseModel):
    flag_id: int
    flagged_at: str | None
    language: str


class ConfirmedFile(BaseModel):
    file_id: int
    file_added_at: str | None


class ListAnswers(BaseModel):
    languages: list[LanguageAnswer] = Field(default_factory=list)
    confirmed: list[ConfirmedFile] = Field(default_factory=list)


class AnswersRequest(BaseModel):
    audio: ListAnswers = Field(default_factory=ListAnswers)
    subtitle: ListAnswers = Field(default_factory=ListAnswers)


@router.post("/apply", dependencies=[Depends(needs_readable_profiles)])
def apply_both(body: AnswersRequest, db: Session = Depends(get_db)):
    """
    Apply the answers given in Audio and Subtitle Language Review together.

    `languages` sets a track's language, as each list's own apply does: the
    choice is stored, an extracted subtitle is renamed or removed, and each
    file is processed again once, with every answer given for it. `confirmed`
    says the other tracks of a file are right as they are, as each list's
    ignore does.

    The reply is that of a list's apply, with two counts more: `confirmed`,
    the files marked as correct, and `gone`, the answers and confirmations
    whose question or file is no longer there. Those are not errors, as the
    question has been settled some other way.
    """
    lists = (
        (audio_language.AUDIO_LANGUAGE_REVIEW, body.audio,
         audio_language.ignore_flags),
        (subtitle_language.SUBTITLE_LANGUAGE_REVIEW, body.subtitle,
         subtitle_language.ignore_flags),
    )
    # Every code first, so that a bad one is refused with nothing written.
    checked = [(kind, given_for, checked_language(given_for.language, "language"))
               for kind, given, _ in lists for given_for in given.languages]

    gone = 0
    answers = []
    for kind, given_for, lang in checked:
        answer = answer_for(db, kind, given_for.flag_id, lang)
        if answer is None or answer.flagged_at != given_for.flagged_at:
            gone += 1
            continue
        answers.append(answer)
    results = apply_answers(db, answers)

    # After the answers, which clear the switch a confirmation sets: a file
    # can have one track given a language and its others confirmed.
    #
    # Not for a file reported among the errors. Confirming deletes every
    # question the file has left in that list, and one whose answer could not
    # be carried out is kept to be answered again.
    failed = {error["file_id"] for error in results["errors"]}
    confirmed = 0
    for _, given, ignore_flags in lists:
        file_ids = []
        for asked in given.confirmed:
            media = db.get(MediaFile, asked.file_id)
            if media is None or row_stamp(media) != asked.file_added_at:
                gone += 1
            elif asked.file_id not in failed:
                file_ids.append(asked.file_id)
        confirmed += ignore_flags(IgnoreRequest(file_ids=file_ids), db)["ignored"]
    return {**results, "confirmed": confirmed, "gone": results["gone"] + gone}
