"""
Tests for the switches in main.py that keep whole stages from being scheduled.
"""

import main
from processors.notes.idea_tasks import IdeaTaskProcessor
from processors.notes.meeting_summary_generator import MeetingSummaryGenerator
from processors.notes.todo import TodoProcessor
from processors.notes.todoist_sync import TodoistSyncProcessor

TODOIST_CLASSES = [TodoistSyncProcessor, TodoProcessor, IdeaTaskProcessor]


class TestTodoistStagesSwitch:

    def test_todoist_is_switched_off(self):
        """Todoist is no longer in use; turning it back on is a deliberate change."""
        assert main.TODOIST_STAGES_ENABLED is False

    def test_disabled_drops_every_todoist_stage_and_nothing_else(self, monkeypatch):
        monkeypatch.setattr(main, "TODOIST_STAGES_ENABLED", False)
        classes = [MeetingSummaryGenerator, *TODOIST_CLASSES]

        assert main.without_disabled_stages(classes) == [MeetingSummaryGenerator]

    def test_enabled_keeps_every_stage(self, monkeypatch):
        monkeypatch.setattr(main, "TODOIST_STAGES_ENABLED", True)
        classes = [MeetingSummaryGenerator, *TODOIST_CLASSES]

        assert main.without_disabled_stages(classes) == classes
