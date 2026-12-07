"""
Tests for EntityResolver functionality.
"""

import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from processors.notes.entity_resolver import EntityResolver



@pytest.fixture
def mock_resolver(mock_ai, tmp_path):
    """Create an EntityResolver with mocked dependencies."""
    input_dir = tmp_path / "transcriptions"
    input_dir.mkdir(parents=True)
    
    # Mock PATHS to avoid real filesystem dependencies
    with patch("processors.notes.entity_resolver.PATHS") as mock_paths:
        mock_paths.vault_path = tmp_path / "vault"
        mock_paths.vault_path.mkdir(parents=True)
        mock_paths.transcriptions = input_dir
        resolver = EntityResolver(input_dir)
        resolver.registry_path = tmp_path / "entity_registry.json"
        resolver.tracked_orgs_path = tmp_path / "Tracked Organisations.md"
        resolver.tracked_orgs_path.write_text("- [[Pause IA]]\n")
        people = tmp_path / "vault" / "People"
        people.mkdir()
        resolver.vault_note_folders = {people: "people"}
        resolver._vault_notes_cache.clear()
        yield resolver

class TestEntityReferenceParsing:
    """Tests for parsing Entity Reference file."""
    
    def test_parses_existing_references(self, mock_resolver):
        """Should correctly parse reference file content."""
        content = """# Entity Resolution Reference

## People Aliases
| Detected Name | Resolved Link |
|---------------|---------------|
| maxime | [[Maxime Fournes]] |
| max | [[Maxime Fournes]] |

## Organisation Aliases
| Detected Name | Resolved Link |
|---------------|---------------|
| pause ai | [[Pause IA]] |

## Other Aliases
| Detected Name | Resolved Link |
|---------------|---------------|
| agi | [[AGI]] |
"""
        # Mock file read
        with patch.object(Path, "exists", return_value=True), \
             patch.object(Path, "read_text", return_value=content):

            result = mock_resolver._parse_entity_reference()

            assert result["people"]["maxime"] == "[[Maxime Fournes]]"
            assert result["people"]["max"] == "[[Maxime Fournes]]"
            assert result["org"]["pause ai"] == "[[Pause IA]]"

            # Only people and org are supported entity types. Any other section
            # is ignored, and its rows must not leak into the preceding section.
            assert set(result) == {"people", "org"}
            assert "agi" not in result["org"]

class TestReferenceMethods:
    """Tests for helper methods related to references."""
    
    def test_update_reference_adds_new(self, mock_resolver):
        """Should add new entities to references."""
        # Mock parsing to return empty
        with patch.object(mock_resolver, "_parse_entity_reference", return_value={"people": {}, "org": {}}), \
             patch.object(Path, "write_text") as mock_write:
            
            new_entities = [
                {"detected_name": "Maxime", "resolved_link": "[[Maxime Fournes]]", "entity_type": "people"},
                {"detected_name": "Pause AI", "resolved_link": "[[Pause IA]]", "entity_type": "org"}
            ]
            
            mock_resolver._update_entity_reference(new_entities)
            
            # Verify write
            mock_write.assert_called_once()
            content = mock_write.call_args[0][0]
            assert "| Maxime | [[Maxime Fournes]] |" in content
            assert "| Pause Ai | [[Pause IA]] |" in content

    def test_update_reference_skips_unsupported_type(self, mock_resolver):
        """Entities with an unsupported type have no section, so they are skipped."""
        with patch.object(mock_resolver, "_parse_entity_reference", return_value={"people": {}, "org": {}}), \
             patch.object(Path, "write_text") as mock_write:

            mock_resolver._update_entity_reference([
                {"detected_name": "AGI", "resolved_link": "[[AGI]]", "entity_type": "other"},
                {"detected_name": "Maxime", "resolved_link": "[[Maxime Fournes]]", "entity_type": "people"},
            ])

            content = mock_write.call_args[0][0]
            assert "[[AGI]]" not in content
            assert "| Maxime | [[Maxime Fournes]] |" in content

class TestSummaryGeneration:
    """Tests for the completion summary."""

    def test_summary_groups_supported_types(self, mock_resolver):
        """Supported types are grouped into their own lines."""
        summary = mock_resolver._generate_summary([
            {"detected_name": "Maxime", "resolved_link": "[[Maxime Fournes]]", "entity_type": "people"},
            {"detected_name": "Pause AI", "resolved_link": "[[Pause IA]]", "entity_type": "org"},
        ])

        assert "**People:** [[Maxime Fournes]]" in summary
        assert "**Org:** [[Pause IA]]" in summary

    def test_summary_tolerates_unsupported_type(self, mock_resolver):
        """An unsupported type is omitted rather than raising KeyError."""
        summary = mock_resolver._generate_summary([
            {"detected_name": "AGI", "resolved_link": "[[AGI]]", "entity_type": "other"},
            {"detected_name": "Maxime", "resolved_link": "[[Maxime Fournes]]", "entity_type": "people"},
        ])

        assert "[[AGI]]" not in summary
        assert "**People:** [[Maxime Fournes]]" in summary

    def test_summary_tolerates_missing_type(self, mock_resolver):
        """A missing entity_type is omitted rather than raising KeyError."""
        summary = mock_resolver._generate_summary([
            {"detected_name": "Maxime", "resolved_link": "[[Maxime Fournes]]"},
        ])

        assert "[[Maxime Fournes]]" not in summary

class TestFormGenerationAndParsing:
    """Tests for form generation and parsing."""
    
    def test_generate_form_creates_correct_markup(self, mock_resolver):
        """Should generate form with correct markers and content."""
        entities = [
            {"detected_name": "Maxime", "suggested_link": "[[Maxime Fournes]]", "entity_type": "people"},
            {"detected_name": "Pause AI", "suggested_link": "[[Pause IA]]", "entity_type": "org"}
        ]
        
        form = mock_resolver._generate_form(entities)
        
        assert mock_resolver.FORM_START in form
        assert mock_resolver.FORM_END in form
        assert "## Maxime" in form
        assert "<!-- input:entity_0_link -->[[Maxime Fournes]]" in form
        assert "<!-- input:entity_0_type -->people" in form
        assert "## Pause AI" in form
        
    def test_parse_form_extracts_data(self, mock_resolver):
        """Should correctly parse form content."""
        content = """<!-- form:entity_resolution:start -->

> [!info] Entity Resolution

## Maxime
**Link:** <!-- input:entity_0_link -->[[Maxime Fournes]]
**Type:** <!-- input:entity_0_type -->people

## Pause AI
**Link:** <!-- input:entity_1_link -->[[Pause IA]]
**Type:** <!-- input:entity_1_type -->org

- [x] Finished <!-- input:finished -->

<!-- form:entity_resolution:end -->"""

        result = mock_resolver._parse_form(content)
        
        assert result["finished"] is True
        assert len(result["entities"]) == 2
        assert result["entities"][0]["link"] == "[[Maxime Fournes]]"
        assert result["entities"][0]["type"] == "people"
        assert result["entities"][1]["link"] == "[[Pause IA]]"
        assert result["entities"][1]["type"] == "org"

    def test_parse_form_handles_unchecked_finished(self, mock_resolver):
        """Should check if finished is false."""
        content = """<!-- form:entity_resolution:start -->
        - [ ] Finished <!-- input:finished -->
        <!-- form:entity_resolution:end -->"""
        
        result = mock_resolver._parse_form(content)
        assert result["finished"] is False

class TestFormRemoval:
    """Tests for removing form sections."""
    
    def test_removes_form_section(self, mock_resolver):
        """Should remove the form section."""
        content = """Before
<!-- form:entity_resolution:start -->
Form content
<!-- form:entity_resolution:end -->
After"""
        
        result = mock_resolver._remove_form_section(content)
        assert result.strip() == "Before\nAfter"


class TestReset:
    """Tests for reset/revert functionality."""
    
    @pytest.mark.asyncio
    async def test_reset_removes_form_and_cleans_frontmatter(self, mock_resolver):
        """Reset should remove form section and clean up frontmatter."""
        # Create a file with entity resolution form
        input_file = mock_resolver.input_dir / "test_meeting.md"
        input_file.write_text("""---
date: '2025-12-27'
category: meeting
processing_stages:
  - transcribed
  - classified
  - speakers_identified
  - entities_resolved
entity_resolution_pending: true
detected_entities:
  - name: John Smith
    type: people
resolved_entities:
  - detected_name: John Smith
    resolved_link: "[[John Smith]]"
    entity_type: people
---
<!-- form:entity_resolution:start -->
Form content here
<!-- form:entity_resolution:end -->

The transcript content here.
""")
        
        await mock_resolver.reset("test_meeting.md")
        
        result = input_file.read_text()
        
        # Form should be removed
        assert "<!-- form:entity_resolution:start -->" not in result
        assert "Form content here" not in result
        
        # Transcript should be preserved
        assert "The transcript content here" in result
        
        # Entity resolution fields should be removed from frontmatter
        assert "entity_resolution_pending" not in result
        assert "detected_entities" not in result
        assert "resolved_entities" not in result
        assert "entities_resolved" not in result



class TestConfidenceTriage:
    """Confident answers are applied without asking; only uncertain ones reach the form."""

    TRANSCRIPT = """---
category: meeting
date: '2026-10-26'
title: Sync
final_speaker_mapping:
  Speaker A:
    name: Maxime Fournes
    person_id: '[[Maxime Fournes]]'
processing_stages:
- speakers_identified
---
Maxime Fournes: I spoke with Nora and Tom about Posia.
"""

    def _setup(self, mock_resolver, answers):
        (mock_resolver.input_dir / "sync.md").write_text(self.TRANSCRIPT)
        mock_resolver._substage1_detect_entities = AsyncMock(return_value=[
            {"detected_name": a["detected_name"], "entity_type": a["entity_type"]} for a in answers
        ])
        mock_resolver._resolve_mentions = AsyncMock(return_value=[dict(a) for a in answers])
        mock_resolver._update_entity_reference = MagicMock()

    @staticmethod
    def answer(name, link, confidence, entity_type="people"):
        return {"detected_name": name, "resolved_link": link, "entity_type": entity_type,
                "confidence": confidence, "llm_probability": confidence,
                "alternatives": ["[[Tom Varga]]"], "description": ""}

    async def test_all_confident_completes_without_form(self, mock_resolver):
        self._setup(mock_resolver, [
            self.answer("Nora", "[[Nora Castell]]", 0.99),
            self.answer("Posia", "[[Pause IA]]", 0.98, "org"),
        ])

        await mock_resolver.process_file("sync.md")

        content = (mock_resolver.input_dir / "sync.md").read_text()
        assert mock_resolver.FORM_START not in content
        assert "all auto-accepted" in content
        assert "with [[Nora Castell]] and Tom about [[Pause IA]]" in content
        assert "suggested_link: '[[Nora Castell]]'" in content
        assert "confidence: 0.99" in content
        # The registry learnt from it
        registry = mock_resolver._load_registry()
        assert registry.evidence("Nora").candidates[0].alias_count == 1

    async def test_uncertain_entities_open_form_least_certain_first(self, mock_resolver):
        from processors.notes.entity_resolver import ResultsNotReadyError
        self._setup(mock_resolver, [
            self.answer("Nora", "[[Nora Castell]]", 0.99),
            self.answer("Tom", "[[Tom Okafor]]", 0.55),
            self.answer("Posia", "[[Pause IA]]", 0.80, "org"),
        ])

        with pytest.raises(ResultsNotReadyError):
            await mock_resolver.process_file("sync.md")

        content = (mock_resolver.input_dir / "sync.md").read_text()
        assert "2 to review, 1 auto-accepted" in content
        assert content.index("## Tom — 55% sure") < content.index("## Posia — 80% sure")
        assert "I spoke with Nora and Tom" in content  # context snippet
        assert "Alternatives: [[Tom Varga]]" in content
        assert "- Nora (99%): <!-- input:entity_2_link -->[[Nora Castell]]" in content
        assert "<!-- input:entity_2_type -->" not in content

    async def test_form_submission_keeps_auto_accepted_type_and_corrections(self, mock_resolver):
        from processors.notes.entity_resolver import ResultsNotReadyError
        self._setup(mock_resolver, [
            self.answer("Nora", "[[Nora Castell]]", 0.99),
            self.answer("Tom", "[[Tom Okafor]]", 0.55),
        ])
        with pytest.raises(ResultsNotReadyError):
            await mock_resolver.process_file("sync.md")

        path = mock_resolver.input_dir / "sync.md"
        content = path.read_text()
        content = content.replace("<!-- input:entity_0_link -->[[Tom Okafor]]", "<!-- input:entity_0_link -->[[Tom Varga]]")
        content = content.replace("- [ ] Finished", "- [x] Finished")
        path.write_text(content)

        await mock_resolver.process_file("sync.md")

        content = path.read_text()
        assert "1 reviewed" in content
        assert "Nora Castell]] and [[Tom Varga]]" in content
        from processors.common.frontmatter import parse_frontmatter_from_content
        resolved = {e["detected_name"]: e for e in parse_frontmatter_from_content(content)["resolved_entities"]}
        assert resolved["Nora"]["entity_type"] == "people"
        assert resolved["Tom"]["suggested_link"] == "[[Tom Okafor]]"
        assert resolved["Tom"]["resolved_link"] == "[[Tom Varga]]"
        assert "entity_resolution_pending" not in content


class TestSpeakerLabels:
    """A speaker's label is linked from the confirmed speakers, whatever was detected."""

    MAPPING = {"final_speaker_mapping": {
        "Speaker A": {"name": "Maxime Fournes", "person_id": "[[Maxime Fournes]]"},
        "Speaker B": {"name": "Lizzie Francis (Comms Team)", "person_id": "[[Lizzie Francis (Comms Team)]]"},
        "Speaker C": {"name": "Nora", "person_id": "[[Nora Castell]]"},
        "Speaker D": {"name": "Speaker D", "person_id": ""},
    }}

    def test_labels_become_links(self, mock_resolver):
        transcript = (
            "Maxime Fournes:\nHello.\n\n"
            "Lizzie Francis (Comms Team):\nHi Maxime Fournes: good to see you.\n\n"
            "Nora:\nNora here.\n\n"
            "Speaker D:\nAnd me."
        )
        assert mock_resolver._link_speaker_labels(transcript, self.MAPPING) == (
            "[[Maxime Fournes]]:\nHello.\n\n"
            "[[Lizzie Francis (Comms Team)]]:\nHi Maxime Fournes: good to see you.\n\n"
            "[[Nora Castell|Nora]]:\nNora here.\n\n"
            "Speaker D:\nAnd me."
        )

    def test_lone_speaker_label_keeps_its_organisation(self, mock_resolver):
        linked = mock_resolver._link_speaker_labels("Maxime Fournes ([[Pause IA]]): Hello.", self.MAPPING)
        assert linked == "[[Maxime Fournes]] ([[Pause IA]]): Hello."

    def test_no_speaker_mapping(self, mock_resolver):
        assert mock_resolver._link_speaker_labels("Maxime Fournes: Hello.", {}) == "Maxime Fournes: Hello."

    async def test_first_name_alone_detected_does_not_split_the_label(self, mock_resolver):
        """Only "Maxime" was detected: the label must not become "[[Maxime Fournes]] Fournes:"."""
        triage = TestConfidenceTriage()
        triage._setup(mock_resolver, [triage.answer("Maxime", "[[Maxime Fournes]]", 0.99)])
        path = mock_resolver.input_dir / "sync.md"
        path.write_text(path.read_text() + "\nMaxime Fournes: Call me Maxime.\n")

        await mock_resolver.process_file("sync.md")

        content = path.read_text()
        assert "[[Maxime Fournes]]: I spoke with Nora" in content
        assert "[[Maxime Fournes]]: Call me [[Maxime Fournes]]." in content
        assert "]] Fournes" not in content


class TestResolveMentions:
    async def test_malformed_json_is_retried(self, mock_resolver):
        from processors.notes.entity_registry import EntityRegistry
        registry = EntityRegistry(mock_resolver.registry_path, "[[Maxime Fournes]]")
        good = '{"resolutions": [{"id": 0, "choice": "NEW", "new_link": "[[Nora Castell]]", "entity_type": "people", "probability": 0.9}]}'
        mock_resolver.ai_model = MagicMock()
        mock_resolver.ai_model.message.side_effect = [
            MagicMock(error=None, content='{"resolutions": [{"id": 0,'),
            MagicMock(error=None, content=good),
        ]
        results = await mock_resolver._resolve_mentions(registry, "Nora said hi.", [], [{"detected_name": "Nora"}])
        assert results[0]["resolved_link"] == "[[Nora Castell]]"
        assert mock_resolver.ai_model.message.call_count == 2


class TestReviewHelpers:
    def test_snippet_skips_earlier_callouts(self, mock_resolver):
        transcript = (
            "<!-- summary:speaker_identification:start -->\n**Speakers:** [[Nora Castell]]\n"
            "<!-- summary:speaker_identification:end -->\nNora Castell: I met Tom at the event."
        )
        assert "Speakers" not in mock_resolver._context_snippet(transcript, "Nora Castell")
        assert "I met Tom" in mock_resolver._context_snippet(transcript, "Nora Castell")

    def test_percent_rounds_down(self, mock_resolver):
        assert mock_resolver._percent(0.949) == 94
        assert mock_resolver._percent(1.0) == 100

    def test_attendee_names(self, mock_resolver):
        attendees = ["[[Nora Castell]]", "[[Maxime Fournes]]"]
        assert mock_resolver._names_attendee("Nora", "[[Nora Castell]]", attendees)
        assert mock_resolver._names_attendee("Nora Castel", "[[People/Nora Castell]]", attendees)
        assert not mock_resolver._names_attendee("Nora", "[[Nora Smith]]", attendees)
        assert not mock_resolver._names_attendee("Blorf", "[[Nora Castell]]", attendees)

    async def test_attendee_answer_is_near_certain(self, mock_resolver):
        from processors.notes.entity_registry import EntityRegistry
        registry = EntityRegistry(mock_resolver.registry_path, "[[Maxime Fournes]]")
        mock_resolver.ai_model = MagicMock()
        mock_resolver.ai_model.message.return_value = MagicMock(error=None, content=(
            '{"resolutions": [{"id": 0, "choice": "NEW", "new_link": "[[Nora Castell]]", '
            '"entity_type": "people", "probability": 0.8}]}'
        ))
        results = await mock_resolver._resolve_mentions(
            registry, "Nora Castell: hello.", ["[[Nora Castell]]"], [{"detected_name": "Nora Castell"}]
        )
        assert results[0]["confidence"] >= mock_resolver.AUTO_ACCEPT_THRESHOLD


class TestUntrackedOrganisations:
    async def test_untracked_org_answers_are_dropped(self, mock_resolver):
        registry = mock_resolver._load_registry()
        mock_resolver.ai_model = MagicMock()
        mock_resolver.ai_model.message.return_value = MagicMock(error=None, content=(
            '{"resolutions": ['
            '{"id": 0, "choice": "NEW", "new_link": "[[Daily Bugle]]", "entity_type": "org", "probability": 0.9},'
            '{"id": 1, "choice": "NEW", "new_link": "[[Pause IA]]", "entity_type": "org", "probability": 0.9},'
            '{"id": 2, "choice": "NEW", "new_link": "[[Nora Castell]]", "entity_type": "people", "probability": 0.9}]}'
        ))
        results = await mock_resolver._resolve_mentions(
            registry, "text", [],
            [{"detected_name": "Bugle"}, {"detected_name": "Posia"}, {"detected_name": "Nora"}],
        )
        assert [r["resolved_link"] for r in results] == ["[[Pause IA]]", "[[Nora Castell]]"]


class TestKnownEntities:
    """People the registry has not met yet, and what the meeting itself shows."""

    @staticmethod
    def _reply(*items):
        import json
        return MagicMock(error=None, content=json.dumps({"resolutions": [
            {"id": i, "choice": choice, "new_link": "", "entity_type": "people", "probability": p}
            for i, (choice, p) in enumerate(items)
        ]}))

    async def test_garbled_attendee_is_an_existing_entity(self, mock_resolver):
        """A first-time attendee has no history, but is not a new entity either."""
        registry = mock_resolver._load_registry()
        mock_resolver.ai_model = MagicMock()
        mock_resolver.ai_model.message.return_value = self._reply(("[[Nora Castell]]", 0.9))
        results = await mock_resolver._resolve_mentions(
            registry, "Please welcome Laura Kessel.", ["[[Nora Castell]]"], [{"detected_name": "Laura Kessel"}]
        )
        assert results[0]["features"]["is_new"] == 0.0
        assert results[0]["features"]["is_attendee"] == 1.0

    async def test_person_with_a_vault_note_is_offered(self, mock_resolver):
        (next(iter(mock_resolver.vault_note_folders)) / "Nora Castell.md").write_text("# Nora")
        registry = mock_resolver._load_registry()
        ev = registry.evidence("Nora")
        assert [c.link for c in ev.candidates] == ["[[Nora Castell]]"]
        assert "has a note, never linked in a meeting" in mock_resolver._format_mentions(registry, ["Nora"], [ev])

    def test_history_shows_latest_answers_when_they_differ(self, mock_resolver):
        registry = mock_resolver._load_registry()
        for i, link in enumerate(["[[Ben Schmidt]]", "[[Ben Schmidt]]", "[[Ben Okafor]]"]):
            registry.record_meeting(f"{i}.md", f"2026-01-0{i + 1}", [
                {"detected_name": "Ben", "resolved_link": link, "entity_type": "people"},
            ])
        text = mock_resolver._format_mentions(registry, ["Ben"], [registry.evidence("Ben")])
        assert "[[Ben Schmidt]] x2, [[Ben Okafor]] x1; latest first: [[Ben Okafor]], [[Ben Schmidt]]" in text

    def test_old_registry_is_upgraded_from_past_notes(self, mock_resolver):
        import json
        (mock_resolver.input_dir / "a.md").write_text(
            "---\ndate: '2026-01-01'\nresolved_entities:\n- detected_name: Ben\n"
            "  resolved_link: '[[Ben Okafor]]'\n  entity_type: people\n---\ntext\n"
        )
        with patch("processors.notes.entity_resolver.PATHS") as mock_paths:
            mock_paths.transcriptions = mock_paths.email_digests = mock_resolver.input_dir
            registry = mock_resolver._build_registry()
            data = {"version": 1, "entities": registry.entities, "rejected": {}, "processed": registry.processed}
            mock_resolver.registry_path.write_text(json.dumps(data))
            upgraded = mock_resolver._load_registry()
        assert upgraded.recent == {"ben": ["ben okafor"]}
        assert json.loads(mock_resolver.registry_path.read_text())["version"] == 2
