"""
Tests for meeting series: which recurring meeting a note belongs to is read
off the recording's name, exactly, and never guessed.
"""

import pytest

from processors.common.meeting_series import SERIES_KEY, add_series, series_for_filename


@pytest.mark.parametrize("filename", [
    "2026-11-30-executive-team.md",
    "2026-11-30-Executive Team.md",
    "2026-11-30-executive_team.md",
    "2026-11-30-executive-team-2.md",   # second recording of the day
    "executive-team.md",
])
def test_named_after_the_series(filename):
    assert series_for_filename(filename) == "executive-team"


@pytest.mark.parametrize("filename", [
    "2026-11-30-executive-team-debrief.md",
    "2026-11-30-pre-executive-team.md",
    "2026-11-30-executive.md",
    "2026-11-30-julian-issa.md",
])
def test_anything_else_is_not(filename):
    assert series_for_filename(filename) is None


def test_added_to_frontmatter_only_when_named():
    named, other = {}, {}
    add_series(named, "2026-11-30-executive-team.md")
    add_series(other, "2026-11-30-julian-issa.md")
    assert named == {SERIES_KEY: "executive-team"}
    assert other == {}


def test_a_value_already_set_is_kept():
    frontmatter = {SERIES_KEY: None}
    add_series(frontmatter, "2026-11-30-executive-team.md")
    assert frontmatter == {SERIES_KEY: None}
