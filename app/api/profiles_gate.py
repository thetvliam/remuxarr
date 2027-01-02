"""
Refusing what would decide a file while the saved profiles cannot be read.

For every route that has files decided: a scan, a retry, an answer in Review or
its preview, and AC3 Forge. It answers before the route has read or changed
anything, with the reason (core/profiles.profiles_problem).

None of them could decide a file without it, as profile_for() raises. But by
then part of the work is done, and the reply may not say why. Retry All reads
every failed file and gives the same error for each, and an answered language is
stored before the request ends in an error without a reason.

400 and not 409, which the page reads as a scan that is already running.
"""
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.profiles import profiles_problem
from app.database.session import get_app_settings, get_db


def needs_readable_profiles(db: Session = Depends(get_db)) -> None:
    """In a route's `dependencies`."""
    problem = profiles_problem(get_app_settings(db))
    if problem:
        raise HTTPException(400, problem)
