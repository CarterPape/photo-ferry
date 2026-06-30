"""
Map a photo's capture time to its destination path fragment.

A pure function, no I/O: a capture `datetime`/`date` becomes the relative
`<YYYY>/<MM>/YYYY-MM-DD` fragment that every pump joins onto its target root
(Brisbane or staging). One folder per calendar capture-date is the whole folder
model (see `pape-docs/0003`); `<seq>` is deliberately dropped.
"""

import datetime
from pathlib import PurePosixPath


def date_fragment(capture: datetime.datetime | datetime.date) -> PurePosixPath:
    """
    Return the `<YYYY>/<MM>/YYYY-MM-DD` destination fragment for a capture time.

    The capture time is the camera's **naive local wall-clock** `DateTimeOriginal`;
    we bucket on its calendar date as written, never UTC-shifted. A 9 pm local shot
    belongs to that evening's folder, not the next day's — coercing through UTC is
    exactly the date-rolling bug this routing avoids (see `bird-photo-processor`
    pape-doc `0199`).

    Accepts a `datetime` or a bare `date`; only the date component matters.
    """
    # `datetime` is a subclass of `date`, so narrow to the date first either way.
    day = capture.date() if isinstance(capture, datetime.datetime) else capture
    return PurePosixPath(f"{day:%Y}") / f"{day:%m}" / f"{day:%Y-%m-%d}"
