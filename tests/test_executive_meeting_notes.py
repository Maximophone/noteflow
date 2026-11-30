"""
Tests for ExecutiveMeetingNotes: writing the executive team meeting up on a
Notion page other people also write on. What matters most is what it leaves
alone.
"""

import json

import pytest

from processors.common.frontmatter import read_frontmatter_from_file
from processors.common.notion_people import NotionPeople, display_name
from processors.notes.executive_meeting_notes import (
    EntryNotFound,
    ExecutiveMeetingNotes,
    choose_entry,
    parse_write_up,
    read_entries,
)

PAGE_ID = "a" * 32
PAGE_URL = f"https://www.notion.so/Executive-Team-Meeting-{PAGE_ID}"
TRANSCRIPT_ID = "b" * 32
TRANSCRIPT_URL = f"https://app.notion.com/p/2026-11-30-executive-team-{TRANSCRIPT_ID}"

NAT, MAX, IRINA = "user-nat", "user-max", "user-irina"
NAMES = {NAT: "Nathaniel", MAX: "Maxime Fournes", IRINA: "Irina Tavera"}


# ===== A page made of blocks =====

def _run(text, bold=False):
    return {"type": "text", "plain_text": text, "text": {"content": text},
            "annotations": {"bold": bold}}


def h1(day):
    return {"type": "heading_1", "heading_1": {"rich_text": [
        {"type": "mention", "plain_text": day, "mention": {"type": "date", "date": {"start": day}}}]}}


def h1_text(text):
    return {"type": "heading_1", "heading_1": {"rich_text": [_run(text)]}}


def h2(text):
    return {"type": "heading_2", "heading_2": {"rich_text": [_run(text)]}}


def who(user_id):
    return {"type": "paragraph", "paragraph": {"rich_text": [
        {"type": "mention", "plain_text": "@" + NAMES[user_id],
         "mention": {"type": "user", "user": {"id": user_id}}},
        _run(" "),
    ]}}


def li(text, children=None):
    return {"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": [_run(text)]},
            "_children": children or []}


def p(text=""):
    return {"type": "paragraph", "paragraph": {"rich_text": [_run(text)] if text else []}}


class FakeNotion:
    """A Notion page held in memory, plus the workspace's users."""

    def __init__(self, blocks):
        self.children = {}
        self.counter = 0
        self.children[PAGE_ID] = [self._store(b) for b in blocks]
        self.inserts = 0
        self.fail_on_insert = None
        self.users = [
            {"id": NAT, "name": "Nathaniel", "email": "nathaniel@example.org"},
            {"id": MAX, "name": "Maxime Fournes", "email": "maxime@example.org"},
            {"id": IRINA, "name": "Irina Tavera", "email": "irina@example.org"},
        ]

    def _store(self, block):
        """A block as the API would return it: with an id, and its children kept apart."""
        self.counter += 1
        kind = block["type"]
        body = dict(block[kind])
        nested = body.pop("children", None) or block.get("_children") or []
        runs = []
        for run in body.get("rich_text", []):
            run = dict(run)
            if "plain_text" not in run:
                mention = run.get("mention") or {}
                if run["type"] == "text":
                    run["plain_text"] = run["text"]["content"]
                elif mention.get("type") == "user":
                    run["plain_text"] = "@" + NAMES.get(mention["user"]["id"], "someone")
                else:
                    run["plain_text"] = f"page:{mention['page']['id']}"
            runs.append(run)
        body["rich_text"] = runs
        stored = {"id": f"blk-{self.counter}", "type": kind, kind: body, "has_children": bool(nested)}
        self.children[stored["id"]] = [self._store(c) for c in nested]
        return stored

    # the NotionClient surface the stage uses
    def iter_children(self, block_id):
        yield from list(self.children.get(block_id, []))

    def insert_after(self, parent_id, after_id, blocks):
        self.inserts += 1
        if self.fail_on_insert == self.inserts:
            raise RuntimeError("Notion is down")
        siblings = self.children[parent_id]
        at = next(i for i, b in enumerate(siblings) if b["id"] == after_id) + 1
        stored = [self._store(b) for b in blocks]
        siblings[at:at] = stored
        return [b["id"] for b in stored]

    def delete_block(self, block_id):
        for siblings in self.children.values():
            siblings[:] = [b for b in siblings if b["id"] != block_id]

    def list_people(self):
        return list(self.users)

    def list_people_seen_in_pages(self):
        return []

    # for assertions
    def outline(self, block_id=PAGE_ID, depth=0):
        """The page as indented lines, bold marked with asterisks."""
        lines = []
        for block in self.children[block_id]:
            kind = block["type"]
            text = "".join(
                f"**{r['plain_text']}**" if (r.get("annotations") or {}).get("bold") else r["plain_text"]
                for r in block[kind]["rich_text"]
            ).rstrip()
            prefix = {"heading_1": "# ", "heading_2": "## ", "bulleted_list_item": "- "}.get(kind, "")
            lines.append("  " * depth + prefix + text)
            lines += self.outline(block["id"], depth + 1)
        return lines


def todays_page():
    """The page as it stands after a meeting: agenda in, placeholders waiting, one note typed."""
    return [
        h1("2026-11-30"),
        h2("Agenda"),
        li("Hiring", [li("Lizzie interviews")]),
        li("Vatican"),
        h2("Actions"),
        who(NAT), li("X"),
        who(MAX), li("X"),
        who(IRINA), li("X"),
        h2("Notes"),
        li("Typed during the meeting"),
        p(),
        h1("2026-11-23"),
        h2("Actions"),
        who(NAT), li("Last week's action"),
        p("Transcript: last week"),
    ]


WRITE_UP = {
    "actions": [
        {"owner": "Nathaniel Cooke", "items": ["Write the hiring specs (tomorrow)", "Meet Joseph"]},
        {"owner": "Irina Tavera", "items": ["Share the grant criteria"]},
    ],
    "notes": [
        {"topic": "Hiring", "points": ["Development lead goes to the best candidate", "Not settled"]},
        {"topic": "Vatican", "points": ["Maxime to follow up as capacity allows"]},
    ],
}

NOTE = """---
category: meeting
date: {date}
meeting_series: executive-team
final_speaker_mapping:
  Speaker A:
    name: Maxime Fournes
    person_id: '[[Maxime Fournes]]'
  Speaker B:
    name: Nathaniel Cooke
    person_id: '[[Nathaniel Cooke]]'
  Speaker C:
    name: Irina Tavera
    person_id: '[[Irina Tavera]]'
notion_transcript_url: {url}
processing_stages:
- transcribed
- classified
- speakers_identified
- entities_resolved
- notion_transcript_pushed
---
<!-- summary:meeting_summary:start -->

## Summary
PRIVATE-SUMMARY written with the vault's own context.

<!-- summary:meeting_summary:end -->
Maxime Fournes:
Let's talk about hiring with [[Lizzie Francis (Comms Team)]].

Nathaniel Cooke:
I will write the specs tomorrow.
"""


def write_person(people_dir, name, notion_email=None):
    lines = ["---", f"name: {name}"]
    if notion_email:
        lines.append(f"notion_email: {notion_email}")
    lines += ["---", ""]
    (people_dir / f"{name}.md").write_text("\n".join(lines), encoding="utf-8")


@pytest.fixture
def setup(mock_ai, tmp_path):
    transcripts = tmp_path / "Transcriptions"
    people_dir = tmp_path / "People"
    transcripts.mkdir()
    people_dir.mkdir()
    write_person(people_dir, "Maxime Fournes", "maxime@example.org")
    write_person(people_dir, "Nathaniel Cooke", "nathaniel@example.org")
    write_person(people_dir, "Irina Tavera", "irina@example.org")
    mock_ai.add_response("executive team meeting", json.dumps(WRITE_UP))

    def build(blocks=None, write_up=None, date="2026-11-30", name=None):
        if write_up is not None:
            mock_ai.add_response("executive team meeting", json.dumps(write_up))
        notion = FakeNotion(todays_page() if blocks is None else blocks)
        proc = ExecutiveMeetingNotes(transcripts, PAGE_URL, NotionPeople(lambda: notion, people_dir))
        name = name or f"{date}-executive-team.md"
        (transcripts / name).write_text(NOTE.format(date=date, url=TRANSCRIPT_URL), encoding="utf-8")
        return proc, notion, name

    build.ai = mock_ai
    build.people_dir = people_dir
    return build


class TestWhichNotes:
    def test_only_the_series(self, setup):
        proc, _, name = setup()
        assert proc._should_process(name)
        path = proc.input_dir / name
        path.write_text(path.read_text().replace("meeting_series: executive-team\n", ""))
        assert not proc._should_process(name)

    def test_waits_for_the_transcript_push(self, setup):
        proc, _, name = setup()
        path = proc.input_dir / name
        path.write_text(path.read_text().replace("- notion_transcript_pushed\n", ""))
        assert not proc._should_process(name)


class TestFillingTheEntry:
    @pytest.mark.asyncio
    async def test_fills_the_entry_in_the_pages_layout(self, setup):
        proc, notion, name = setup()
        await proc.process_file(name)
        assert notion.outline() == [
            "# 2026-11-30",
            "## Agenda",
            "- Hiring",
            "  - Lizzie interviews",
            "- Vatican",
            "## Actions",
            "@Nathaniel",
            "- Write the hiring specs (tomorrow)",
            "- Meet Joseph",
            "@Maxime Fournes",
            "- No actions recorded",
            "@Irina Tavera",
            "- Share the grant criteria",
            "## Notes",
            "- Typed during the meeting",
            "- **Hiring**",
            "  - Development lead goes to the best candidate",
            "  - Not settled",
            "- **Vatican**",
            "  - Maxime to follow up as capacity allows",
            f"**Transcript:** page:{TRANSCRIPT_ID}",
            "",
            "# 2026-11-23",
            "## Actions",
            "@Nathaniel",
            "- Last week's action",
            "Transcript: last week",
        ]

    @pytest.mark.asyncio
    async def test_records_where_it_went(self, setup):
        proc, notion, name = setup()
        heading = notion.children[PAGE_ID][0]["id"]
        await proc.process_file(name)
        fm = read_frontmatter_from_file(proc.input_dir / name)
        assert fm["executive_notes_url"] == f"https://www.notion.so/{PAGE_ID}#{heading.replace('-', '')}"

    @pytest.mark.asyncio
    async def test_what_people_typed_stays_and_new_lines_go_after(self, setup):
        proc, notion, name = setup(blocks=[
            h1("2026-11-30"),
            h2("Actions"),
            who(NAT), li("Typed by Nathaniel"), li("X"),
            who(MAX), li("Typed by Maxime"),
        ])
        await proc.process_file(name)
        assert notion.outline()[:8] == [
            "# 2026-11-30",
            "## Actions",
            "@Nathaniel",
            "- Typed by Nathaniel",
            "- Write the hiring specs (tomorrow)",
            "- Meet Joseph",
            "@Maxime Fournes",
            "- Typed by Maxime",  # nothing for him, and his list is his own: untouched
        ]

    @pytest.mark.asyncio
    async def test_someone_not_on_the_page_gets_their_own_list(self, setup):
        write_up = {"actions": [{"owner": "Irina Tavera", "items": ["Share the criteria"]},
                                {"owner": "Sam Hill (met at EAG)", "items": ["Send the deck"]}],
                    "notes": []}
        proc, notion, name = setup(blocks=[h1("2026-11-30"), h2("Actions"), who(NAT), li("X"), h2("Notes")],
                                   write_up=write_up)
        await proc.process_file(name)
        assert notion.outline() == [
            "# 2026-11-30",
            "## Actions",
            "@Nathaniel",
            "- No actions recorded",
            "@Irina Tavera",        # has an account: mentioned
            "- Share the criteria",
            "**Sam Hill**",         # has none: named, without the note's private qualifier
            "- Send the deck",
            "## Notes",
            f"**Transcript:** page:{TRANSCRIPT_ID}",  # at the end of the entry, wherever that is
        ]

    @pytest.mark.asyncio
    async def test_name_on_the_page_is_matched_when_the_account_is_unknown(self, setup):
        # Nathaniel's note has lost its notion_email: his name on the page still is him.
        write_person(setup.people_dir, "Nathaniel Cooke")
        proc, notion, name = setup(blocks=[h1("2026-11-30"), h2("Actions"), who(NAT), li("X")])
        await proc.process_file(name)
        assert notion.outline()[2:5] == ["@Nathaniel", "- Write the hiring specs (tomorrow)", "- Meet Joseph"]
        assert "**Nathaniel Cooke**" not in notion.outline()

    @pytest.mark.asyncio
    async def test_missing_sections_are_added_in_order(self, setup):
        proc, notion, name = setup(blocks=[h1("2026-11-30"), h2("Agenda"), li("Hiring"), h1("2026-11-23")])
        await proc.process_file(name)
        outline = notion.outline()
        assert outline[:4] == ["# 2026-11-30", "## Agenda", "- Hiring", "## Actions"]
        assert outline.index("## Actions") < outline.index("## Notes") < outline.index(
            f"**Transcript:** page:{TRANSCRIPT_ID}") < outline.index("# 2026-11-23")

    @pytest.mark.asyncio
    async def test_a_sentence_mentioning_someone_is_not_their_list(self, setup):
        sentence = who(NAT)
        sentence["paragraph"]["rich_text"].append(_run("to chase the YubiKey"))
        proc, notion, name = setup(blocks=[h1("2026-11-30"), h2("Actions"), sentence, li("X")])
        await proc.process_file(name)
        outline = notion.outline()
        assert outline[2:4] == ["@Nathaniel to chase the YubiKey", "- X"]
        assert "- Write the hiring specs (tomorrow)" in outline


class TestWhichEntry:
    @pytest.mark.asyncio
    async def test_late_recording_goes_to_the_entry_just_before(self, setup):
        proc, notion, name = setup(date="2026-12-01")
        await proc.process_file(name)
        outline = notion.outline()
        assert outline.index("- Meet Joseph") < outline.index("# 2026-11-23")

    @pytest.mark.asyncio
    async def test_never_into_an_entry_already_written_up(self, setup):
        proc, notion, name = setup(date="2026-11-24")
        before = notion.outline()
        with pytest.raises(EntryNotFound):
            await proc.process_file(name)
        assert notion.outline() == before
        assert setup.ai.call_log == []  # no entry, no model call

    @pytest.mark.asyncio
    async def test_no_entry_writes_nothing(self, setup):
        proc, notion, name = setup(blocks=[h1_text("13 July 2026"), h2("Actions"), who(NAT), li("X")])
        before = notion.outline()
        with pytest.raises(EntryNotFound, match="2026-11-30"):
            await proc.process_file(name)
        assert notion.outline() == before

    @pytest.mark.asyncio
    async def test_entry_done_by_hand_is_left_alone(self, setup):
        blocks = todays_page()
        blocks.insert(11, p("Transcript: pasted by hand"))
        proc, notion, name = setup(blocks=blocks)
        before = notion.outline()
        await proc.process_file(name)
        assert notion.outline() == before
        assert setup.ai.call_log == []
        assert "executive_notes_url" in read_frontmatter_from_file(proc.input_dir / name)

    def test_scan_stops_at_the_first_older_entry(self):
        blocks = [{"id": str(i), **b} for i, b in enumerate(
            [h1("2026-12-07"), p("next week"), h1("2026-11-30"), p("this week"), h1("2026-11-16"), p("old")])]
        entries = read_entries(iter(blocks), oldest="2026-11-24")
        assert [e.date for e in entries] == ["2026-12-07", "2026-11-30"]
        assert choose_entry(entries, "2026-11-30").date == "2026-11-30"

    def test_entry_cut_short_by_the_scan_limit_is_dropped(self):
        blocks = [{"id": str(i), **b} for i, b in enumerate([h1("2026-11-30"), p("a"), p("b"), p("c")])]
        assert read_entries(iter(blocks), oldest="2026-11-24", limit=3) == []


class TestFailure:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("failing_insert", [1, 2, 3, 4])
    async def test_a_failed_write_is_taken_back_out(self, setup, failing_insert):
        proc, notion, name = setup()
        before = notion.outline()
        notion.fail_on_insert = failing_insert
        with pytest.raises(RuntimeError, match="Notion is down"):
            await proc.process_file(name)
        assert notion.outline() == before  # placeholders included
        assert "executive_notes_url" not in read_frontmatter_from_file(proc.input_dir / name)

    @pytest.mark.asyncio
    async def test_unusable_write_up_writes_nothing(self, setup):
        proc, notion, name = setup(write_up={"actions": "none", "notes": []})
        before = notion.outline()
        with pytest.raises(ValueError):
            await proc.process_file(name)
        assert notion.outline() == before


class TestWhatTheModelSees:
    @pytest.mark.asyncio
    async def test_transcript_and_entry_only(self, setup):
        proc, _, name = setup()
        await proc.process_file(name)
        prompt = setup.ai.call_log[0]
        assert "I will write the specs tomorrow." in prompt
        assert "Lizzie interviews" in prompt           # the agenda, nested bullets included
        assert "Typed during the meeting" in prompt
        assert "PRIVATE-SUMMARY" not in prompt         # the vault's own summary stays in the vault
        assert "Comms Team" not in prompt              # and so do People notes' qualifiers
        assert "Maxime Fournes, Nathaniel Cooke, Irina Tavera" in prompt

    def test_qualifiers(self):
        assert display_name("Sam Hill (met at EAG)") == "Sam Hill"
        assert display_name("Sam Hill (PauseAI) (London)") == "Sam Hill"
        assert display_name("Irina Tavera") == "Irina Tavera"


class TestParseWriteUp:
    def test_reads_fenced_json_and_merges_repeated_owners(self):
        text = "```json\n" + json.dumps({
            "actions": [{"owner": "A", "items": ["- one"]}, {"owner": "A", "items": ["**two**", " "]}],
            "notes": [{"topic": "T", "points": ["[[Sam Hill|Sam]] agreed"]}],
        }) + "\n```"
        assert parse_write_up(text) == ([("A", ["one", "two"])], [("T", ["Sam agreed"])])

    @pytest.mark.parametrize("bad", [
        "no json here",
        "[]",
        '{"actions": [], "notes": []}',
        '{"actions": [{"owner": 3, "items": []}]}',
        '{"notes": [{"topic": "T", "points": "one long string"}]}',
    ])
    def test_rejects_anything_else(self, bad):
        with pytest.raises(ValueError):
            parse_write_up(bad)
