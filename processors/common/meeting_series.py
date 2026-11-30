"""
Which recurring meeting a note is an instance of.

Some meetings have a step of their own at the end of the pipeline (the
executive team meeting's notes go to its Notion page). Those steps publish
to places other people read, so which meeting a note belongs to is never
guessed from its content: it is a `meeting_series` property in the note's
frontmatter, put there at classification when the recording was named after
the series, and editable in Obsidian like any other property.
"""

import re
from pathlib import Path
from typing import Dict, Optional

from config.user_config import MEETING_SERIES

SERIES_KEY = "meeting_series"

_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}[-_ ]+")
# A second recording under the same name on the same day gets -2, -3...
_COLLISION_SUFFIX = re.compile(r"-\d+$")


def _slug(title: str) -> str:
    return re.sub(r"[\s_-]+", "-", title.strip().lower()).strip("-")


def series_for_filename(filename: str) -> Optional[str]:
    """The series a transcript named like '2026-11-30-executive-team.md' belongs to.

    The whole title has to be the series name. "executive-team-debrief" is a
    different meeting, and its notes do not belong on the series' page.
    """
    slug = _slug(_DATE_PREFIX.sub("", Path(filename).stem))
    for series, names in MEETING_SERIES.items():
        for name in names:
            name = _slug(name)
            if slug == name or (slug.startswith(name) and _COLLISION_SUFFIX.fullmatch(slug[len(name):])):
                return series
    return None


def add_series(frontmatter: Dict, filename: str) -> None:
    """Record the note's series, if its name gives one. A value already set is left alone."""
    if SERIES_KEY in frontmatter:
        return
    series = series_for_filename(filename)
    if series:
        frontmatter[SERIES_KEY] = series
