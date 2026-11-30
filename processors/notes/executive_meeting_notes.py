"""
Writes up the executive team meeting on the team's own Notion page.

That page is one long running document, newest meeting first. Before each
meeting someone adds an entry by hand: a date heading, the agenda, and under
"Actions" each person's name with a placeholder bullet. This stage fills
that entry in, in the layout the page already uses:

    # 30 November 2026            <- a date mention
    ## Agenda                     (theirs; read, never written)
    ## Actions
    @Nathaniel                    <- one short imperative line per action
    - ...
    ## Notes
    - **Topic**                   <- decisions and positions under each
      - ...
    **Transcript:** @page         <- link to the pushed transcript

Only notes carrying `meeting_series: executive-team` are written up, and
only once their transcript is in Notion: the entry links to it, and the
`notion_push` tick that put it there is the go-ahead for this too.

Other people write on this page, so the stage only ever adds:

- It writes into the entry dated like the note. Failing that (a recording
  dropped in a day late), into the latest entry of the six days before that
  is not written up yet. Failing that it stops, and says so in the inbox:
  nothing is put on the page by guesswork.
- What someone typed is left where it is. New lines go after it. The only
  blocks ever removed are placeholder bullets -- exactly "X", or empty.
- If a write fails partway, what this run added is taken back out.
- The transcript line goes in last and marks the entry as written up. An
  entry that has one is never written to again.

The write-up is made from the transcript and the entry alone. The vault's
own meeting summary is deliberately not reused: it is written with People
notes and other meetings as context, which is for the user, not for a page
the whole team reads.
"""

import asyncio
import json
import os
import re
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ai_core.types import Message, MessageContent

from .base import NoteProcessor
from .notion_uploader import (
    MAX_TEXT_RUN,
    URL_KEY as TRANSCRIPT_URL_KEY,
    NotionUploadProcessor,
    _chunks,
    extract_transcript,
    speaker_names,
)
from ..common.frontmatter import (
    parse_frontmatter_from_content,
    read_text_from_content,
    set_frontmatter_in_file,
)
from ..common.meeting_series import SERIES_KEY
from ..common.notion_people import AccessError, NotionPeople, display_name
from config.logging_config import setup_logger
from integrations.notion_integration import page_id_from_url, plain_text_of, rich_text_of
from prompts.prompts import get_prompt

logger = setup_logger(__name__)

SERIES = "executive-team"

# Written back once the entry is filled in.
URL_KEY = "executive_notes_url"

# A recording named a day or two after the meeting still finds its entry.
LATE_RECORDING_DAYS = 6
# How far down the page to look. Entries are newest first, and a year of
# them is thousands of blocks.
MAX_SCAN_BLOCKS = 500
# How deep nested bullets are followed when reading the entry for the prompt.
MAX_READ_DEPTH = 3

NO_ACTIONS_TEXT = "No actions recorded"
TRANSCRIPT_LABEL = "Transcript:"

_LIST_TYPES = {"bulleted_list_item", "numbered_list_item", "to_do"}
_PLACEHOLDERS = {"", "x"}


class EntryNotFound(Exception):
    """The page has no entry this meeting can be written into."""


# ===== Reading the page =====

@dataclass
class Entry:
    """One meeting on the page: its date heading and everything up to the next one."""
    heading: Dict[str, Any]
    date: Optional[str]
    blocks: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class Section:
    """A second-level heading and what is under it."""
    heading: Dict[str, Any]
    blocks: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class Group:
    """A person's name under Actions, and the bullets below it."""
    user_id: str
    paragraph: Dict[str, Any]
    bullets: List[Dict[str, Any]] = field(default_factory=list)


def entry_date(heading: Dict[str, Any]) -> Optional[str]:
    """The day a date heading mentions, as YYYY-MM-DD. Headings typed as text have none."""
    for run in rich_text_of(heading):
        mention = run.get("mention") or {}
        if run.get("type") == "mention" and mention.get("type") == "date":
            start = (mention.get("date") or {}).get("start")
            if start:
                return start[:10]
    return None


def read_entries(blocks: Iterable[Dict[str, Any]], oldest: str,
                 limit: int = MAX_SCAN_BLOCKS) -> List[Entry]:
    """The entries at the top of the page, down to the first one dated before `oldest`.

    An entry cut short by the scan limit is dropped: writing "at the end" of
    half an entry would land in the middle of it.
    """
    entries: List[Entry] = []
    for count, block in enumerate(blocks, start=1):
        if block.get("type") == "heading_1":
            day = entry_date(block)
            if day and day < oldest:
                return entries
            entries.append(Entry(block, day))
        elif entries:
            entries[-1].blocks.append(block)
        if count >= limit:
            return entries[:-1]
    return entries


def is_filled(entry: Entry) -> bool:
    """Whether the entry already links to its transcript, by this stage or by hand."""
    return any(
        block.get("type") == "paragraph"
        and plain_text_of(block).strip().lower().startswith(TRANSCRIPT_LABEL.lower())
        for block in entry.blocks
    )


def choose_entry(entries: List[Entry], meeting_date: str) -> Optional[Entry]:
    """The entry for a meeting: its own date, or else the latest unwritten one just before."""
    for entry in entries:
        if entry.date == meeting_date:
            return entry
    earliest = (date.fromisoformat(meeting_date) - timedelta(days=LATE_RECORDING_DAYS)).isoformat()
    recent = [e for e in entries
              if e.date and earliest <= e.date < meeting_date and not is_filled(e)]
    return max(recent, key=lambda e: e.date) if recent else None


def split_sections(entry: Entry) -> Dict[str, Section]:
    """The entry's Agenda, Actions and Notes sections, whichever of them it has."""
    found: Dict[str, Section] = {}
    current: Optional[Section] = None
    for block in entry.blocks:
        if block.get("type") == "heading_2":
            current = Section(block)
            title = plain_text_of(block).strip().lower()
            for key in ("agenda", "actions", "notes"):
                # "Action Items" and "Notes - AI generated" count; first of each wins.
                if title.startswith(key.rstrip("s")) and key not in found:
                    found[key] = current
        elif current is not None:
            current.blocks.append(block)
    return found


def _is_blank(block: Dict[str, Any]) -> bool:
    return (block.get("type") == "paragraph" and not block.get("has_children")
            and not plain_text_of(block).strip())


def last_block_id(heading: Dict[str, Any], blocks: List[Dict[str, Any]]) -> str:
    """Where new lines go: after the last block with something in it, or under the heading."""
    for block in reversed(blocks):
        if not _is_blank(block):
            return block["id"]
    return heading["id"]


def _name_only_mention(block: Dict[str, Any]) -> Optional[str]:
    """The user a paragraph mentions, if the mention is all the paragraph says.

    "@Nathaniel" opens that person's list. "@Nathaniel to chase this" is a
    sentence somebody wrote, and is left alone.
    """
    if block.get("type") != "paragraph":
        return None
    user_id, rest = None, ""
    for run in rich_text_of(block):
        mention = run.get("mention") or {}
        if run.get("type") == "mention" and mention.get("type") == "user":
            if user_id:
                return None
            user_id = (mention.get("user") or {}).get("id")
        else:
            rest += run.get("plain_text") or ""
    return user_id if user_id and not rest.strip(" :\xa0\n") else None


def _mentioned_name(paragraph: Dict[str, Any]) -> str:
    """The name a mention shows, without its @."""
    for run in rich_text_of(paragraph):
        if run.get("type") == "mention":
            return (run.get("plain_text") or "").lstrip("@").strip()
    return ""


def action_groups(section: Section) -> List[Group]:
    groups: List[Group] = []
    current: Optional[Group] = None
    for block in section.blocks:
        user_id = _name_only_mention(block)
        if user_id:
            current = Group(user_id, block)
            groups.append(current)
        elif block.get("type") in _LIST_TYPES and current is not None:
            current.bullets.append(block)
        elif not _is_blank(block):
            current = None
    return groups


def is_placeholder(block: Dict[str, Any]) -> bool:
    """A bullet left for someone to fill in: empty, or the template's "X"."""
    return (block.get("type") in _LIST_TYPES and not block.get("has_children")
            and plain_text_of(block).strip().lower() in _PLACEHOLDERS)


def render_blocks(blocks: List[Dict[str, Any]],
                  children_of: Callable[[str], List[Dict[str, Any]]], depth: int = 0) -> str:
    """Blocks as plain indented text, for the model to read."""
    lines = []
    for block in blocks:
        if is_placeholder(block):
            continue
        kind = block.get("type", "")
        if kind == "child_page":
            text = (block.get("child_page") or {}).get("title", "")
        else:
            text = plain_text_of(block).strip()
        if kind.startswith("heading_"):
            text = f"## {text}"
        elif kind in _LIST_TYPES:
            text = f"- {text}"
        if text.strip("-# "):
            lines.append("  " * depth + text)
        if block.get("has_children") and kind != "child_page" and depth + 1 < MAX_READ_DEPTH:
            nested = render_blocks(children_of(block["id"]), children_of, depth + 1)
            if nested:
                lines.append(nested)
    return "\n".join(lines)


# ===== The model's answer =====

def parse_write_up(text: str) -> Tuple[List[Tuple[str, List[str]]], List[Tuple[str, List[str]]]]:
    """(actions per owner, points per topic) from the model's JSON. Raises on anything else."""
    text = (text or "").strip()
    if "```" in text:
        text = text.split("```json")[-1] if "```json" in text else text.split("```")[1]
        text = text.split("```")[0]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("The model's write-up is not JSON")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("The model's write-up is not a JSON object")

    def pairs(key: str, name_key: str, items_key: str) -> List[Tuple[str, List[str]]]:
        rows = data.get(key) or []
        if not isinstance(rows, list):
            raise ValueError(f"The model's write-up has no list under '{key}'")
        merged: Dict[str, List[str]] = {}
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get(name_key), str):
                raise ValueError(f"The model's write-up has a malformed entry under '{key}'")
            items = row.get(items_key) or []
            if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
                raise ValueError(f"The model's write-up has a malformed entry under '{key}'")
            items = [_plain(i) for i in items if _plain(i)]
            name = _plain(row[name_key])
            if name and items:
                merged.setdefault(name, []).extend(items)
        return list(merged.items())

    actions = pairs("actions", "owner", "items")
    notes = pairs("notes", "topic", "points")
    if not actions and not notes:
        raise ValueError("The model's write-up is empty")
    return actions, notes


def _plain(text: str) -> str:
    """One line of plain text: the page formats it, not the model."""
    text = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), text)
    text = re.sub(r"^\s*[-*•]\s+", "", text)
    return re.sub(r"\s+", " ", text.replace("**", "")).strip()


def match_attendee(owner: str, attendees: List[str]) -> str:
    """The attendee the model meant by `owner`, or the name as it gave it."""
    lowered = display_name(owner).lower()
    for name in attendees:
        if lowered in (name.lower(), display_name(name).lower()):
            return name
    by_first_name = [n for n in attendees if n.split()[0].lower() == lowered]
    return by_first_name[0] if len(by_first_name) == 1 else owner


# ===== Blocks to write =====

def _text(content: str, bold: bool = False) -> Dict[str, Any]:
    run: Dict[str, Any] = {"type": "text", "text": {"content": content}}
    if bold:
        run["annotations"] = {"bold": True}
    return run


def _runs(content: str, bold: bool = False) -> List[Dict[str, Any]]:
    return [_text(chunk, bold) for chunk in _chunks(content, MAX_TEXT_RUN)]


def _block(kind: str, rich_text: List[Dict[str, Any]], children: Optional[List[Dict]] = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {"rich_text": rich_text}
    if children:
        body["children"] = children
    return {"object": "block", "type": kind, kind: body}


def bullet(content: str, bold: bool = False, children: Optional[List[Dict]] = None) -> Dict[str, Any]:
    return _block("bulleted_list_item", _runs(content, bold), children)


def owner_paragraph(name: str, user_id: Optional[str]) -> Dict[str, Any]:
    """A person's name above their actions: a mention when their account is known."""
    if user_id:
        return _block("paragraph", [{"type": "mention", "mention": {"type": "user", "user": {"id": user_id}}}])
    return _block("paragraph", _runs(display_name(name), bold=True))


def transcript_line(transcript_url: str) -> Dict[str, Any]:
    page_id = page_id_from_url(transcript_url)
    if page_id:
        link = {"type": "mention", "mention": {"type": "page", "page": {"id": page_id}}}
    else:
        link = {"type": "text", "text": {"content": transcript_url, "link": {"url": transcript_url}}}
    return _block("paragraph", [_text(TRANSCRIPT_LABEL, bold=True), _text(" "), link])


class _Writer:
    """Inserts blocks into the page, remembering where each part of the entry now ends.

    Several inserts go "at the end of" something -- a person's list, the
    Actions section, the entry. When one lands there, the end has moved, and
    the next insert has to go after it rather than before.
    """

    def __init__(self, notion, page_id: str, ends: Dict[str, str]):
        self.notion = notion
        self.page_id = page_id
        self.ends = ends
        self.created: List[str] = []

    def insert(self, after_id: str, blocks: List[Dict[str, Any]]) -> str:
        ids = self.notion.insert_after(self.page_id, after_id, blocks)
        if not ids:
            raise RuntimeError("Notion returned no ids for the inserted blocks")
        self.created += ids
        for key, end in self.ends.items():
            if end == after_id:
                self.ends[key] = ids[-1]
        return ids[-1]

    def undo(self) -> None:
        for block_id in reversed(self.created):
            try:
                self.notion.delete_block(block_id)
            except Exception as e:
                logger.error("Could not take block %s back out of the Notion page: %s", block_id, e)


class ExecutiveMeetingNotes(NoteProcessor):
    """Fills in the executive team meeting's entry on its Notion page."""
    stage_name = "executive_notes_pushed"
    required_stage = NotionUploadProcessor.stage_name

    def __init__(self, input_dir: Path, page_url: str, people: NotionPeople):
        super().__init__(input_dir)
        self.page_id = page_id_from_url(page_url)
        if not self.page_id:
            raise ValueError(f"Not a Notion page URL: {page_url}")
        # Shared with the transcript push: same client, same guest scan.
        self.people = people
        self.prompt = get_prompt("executive_meeting_notes")

    @property
    def notion(self):
        return self.people.notion

    def should_process(self, filename: str, frontmatter: Dict) -> bool:
        return frontmatter.get("category") == "meeting" and frontmatter.get(SERIES_KEY) == SERIES

    async def process_file(self, filename: str) -> None:
        file_path = self.input_dir / filename
        content = await self.read_file(filename)
        frontmatter = parse_frontmatter_from_content(content) or {}

        meeting_date = frontmatter.get("date")
        if isinstance(meeting_date, (date, datetime)):
            meeting_date = meeting_date.isoformat()
        if not meeting_date:
            raise ValueError("No 'date' in frontmatter")
        meeting_date = str(meeting_date)[:10]

        transcript_url = frontmatter.get(TRANSCRIPT_URL_KEY)
        if not isinstance(transcript_url, str) or not transcript_url.strip():
            raise ValueError(f"No '{TRANSCRIPT_URL_KEY}' in frontmatter to link to")

        transcript = extract_transcript(read_text_from_content(content))
        if not transcript:
            raise ValueError("No transcript text found in the note")

        # The cheap check first: with no entry to write into, the model is not called.
        entry, entry_text = await asyncio.to_thread(self._load_entry, meeting_date)
        entry_url = f"https://www.notion.so/{self.page_id}#{entry.heading['id'].replace('-', '')}"

        if is_filled(entry):
            logger.info("Entry for %s already links to a transcript; leaving it as it is", filename)
        else:
            try:
                attendees = speaker_names(frontmatter)
            except AccessError:
                attendees = []
            actions, notes = await self._write_up(meeting_date, transcript, entry_text, attendees)
            actions = self._by_attendee(actions, attendees)
            user_ids = await self.people.find([owner for owner, _ in actions])
            logger.info("Writing up %s on the executive team page (%d people with actions, %d topics)",
                        filename, len(actions), len(notes))
            # Blocking requests: off the event loop, which every other stage shares.
            await asyncio.to_thread(self._write, entry, actions, notes, user_ids, transcript_url.strip())

        # Re-read: the note may have been edited while this ran.
        fresh = parse_frontmatter_from_content(await self.read_file(filename)) or frontmatter
        fresh[URL_KEY] = entry_url
        set_frontmatter_in_file(file_path, fresh)
        os.utime(file_path, None)
        logger.info("Executive team entry for %s: %s", filename, entry_url)

    # ----- reading -----

    def _load_entry(self, meeting_date: str) -> Tuple[Entry, str]:
        """The entry to write into, and its current content as text."""
        oldest = (date.fromisoformat(meeting_date) - timedelta(days=LATE_RECORDING_DAYS)).isoformat()
        entries = read_entries(self.notion.iter_children(self.page_id), oldest)
        entry = choose_entry(entries, meeting_date)
        if entry is None:
            raise EntryNotFound(
                f"No entry dated {meeting_date} (or in the {LATE_RECORDING_DAYS} days before, not yet "
                f"written up) on the executive team Notion page. Add a heading with that date and it "
                f"will be filled in."
            )
        text = render_blocks(entry.blocks, lambda block_id: list(self.notion.iter_children(block_id)))
        return entry, text

    # ----- writing up -----

    async def _write_up(self, meeting_date: str, transcript: str, entry_text: str,
                        attendees: List[str]) -> Tuple[List[Tuple[str, List[str]]], List[Tuple[str, List[str]]]]:
        prompt = self.prompt.format(
            date=meeting_date,
            transcript=transcript,
            entry=entry_text or "(nothing yet)",
            attendees=", ".join(display_name(a) for a in attendees) or "(not identified)",
        )
        message = Message(role="user", content=[MessageContent(type="text", text=prompt)])
        response = await asyncio.to_thread(self.ai_model.message, message)
        if response.error:
            raise RuntimeError(f"AI error writing up the meeting: {response.error}")
        return parse_write_up(response.content)

    @staticmethod
    def _by_attendee(actions: List[Tuple[str, List[str]]],
                     attendees: List[str]) -> List[Tuple[str, List[str]]]:
        """The same actions under the attendees' own names, merged where two spellings met."""
        merged: Dict[str, List[str]] = {}
        for owner, items in actions:
            merged.setdefault(match_attendee(owner, attendees), []).extend(items)
        return list(merged.items())

    # ----- writing -----

    def _write(self, entry: Entry, actions: List[Tuple[str, List[str]]],
               notes: List[Tuple[str, List[str]]], user_ids: Dict[str, str], transcript_url: str) -> None:
        sections = split_sections(entry)
        # "top" is right under the date heading: where a section goes when nothing comes before it.
        ends = {"top": entry.heading["id"], "entry": last_block_id(entry.heading, entry.blocks)}
        for key, section in sections.items():
            ends[key] = last_block_id(section.heading, section.blocks)
        writer = _Writer(self.notion, self.page_id, ends)
        try:
            placeholders = self._write_actions(writer, sections, actions, user_ids)
            placeholders += self._write_notes(writer, sections, notes)
            # Last: this line is what says the entry is done.
            writer.insert(ends["entry"], [transcript_line(transcript_url)])
        except Exception:
            logger.error("Writing the executive team entry failed; taking back out what was added")
            writer.undo()
            raise

        # Everything is in. A placeholder that will not go is untidy, not wrong.
        for block in placeholders:
            try:
                self.notion.delete_block(block["id"])
            except Exception as e:
                logger.warning("Could not remove placeholder bullet %s: %s", block["id"], e)

    def _write_actions(self, writer: _Writer, sections: Dict[str, Section],
                       actions: List[Tuple[str, List[str]]], user_ids: Dict[str, str]) -> List[Dict]:
        """Add each person's actions under their name. Returns the placeholder bullets now replaced."""
        ends = writer.ends
        groups = action_groups(sections["actions"]) if "actions" in sections else []
        if not actions and not groups:
            return []
        if "actions" not in sections:
            # Set first, so the insert moves it along with anything else that ended there.
            ends["actions"] = ends.get("agenda") or ends["top"]
            writer.insert(ends["actions"], [_block("heading_2", _runs("Actions"))])

        owner_of = {user_id: owner for owner, user_id in user_ids.items()}
        remaining = dict(actions)
        replaced: List[Dict] = []
        for group in groups:
            waiting = [b for b in group.bullets if is_placeholder(b)]
            owner = owner_of.get(group.user_id) or self._owner_named(group, remaining, user_ids)
            items = remaining.pop(owner, None)
            if items is None:
                # Their name is on the page with nothing under it: say so, rather than leave an "X".
                if not waiting or len(waiting) < len(group.bullets):
                    continue
                items = [NO_ACTIONS_TEXT]
            anchor = group.bullets[-1]["id"] if group.bullets else group.paragraph["id"]
            writer.insert(anchor, [bullet(item) for item in items])
            replaced += waiting

        for owner, items in remaining.items():
            blocks = [owner_paragraph(owner, user_ids.get(owner))] + [bullet(item) for item in items]
            writer.insert(ends["actions"], blocks)
        return replaced

    @staticmethod
    def _owner_named(group: Group, remaining: Dict[str, List[str]], user_ids: Dict[str, str]) -> Optional[str]:
        """The owner a name on the page stands for, when their account could not be looked up.

        Without this, someone with no `notion_email` would get their actions
        under a second copy of their name while the first says there are none.
        """
        shown = _mentioned_name(group.paragraph).lower()
        if not shown:
            return None
        unresolved = [o for o in remaining if o not in user_ids]
        matches = [o for o in unresolved
                   if shown in (display_name(o).lower(), display_name(o).split()[0].lower())]
        return matches[0] if len(matches) == 1 else None

    def _write_notes(self, writer: _Writer, sections: Dict[str, Section],
                     notes: List[Tuple[str, List[str]]]) -> List[Dict]:
        """Add the notes, one bold topic each, after whatever is there. Returns replaced placeholders."""
        if not notes:
            return []
        ends = writer.ends
        if "notes" not in sections:
            ends["notes"] = ends.get("actions") or ends.get("agenda") or ends["top"]
            writer.insert(ends["notes"], [_block("heading_2", _runs("Notes"))])
        blocks = [
            bullet(topic, bold=True, children=[bullet(point) for point in points])
            for topic, points in notes
        ]
        writer.insert(ends["notes"], blocks)
        return [b for b in sections["notes"].blocks if is_placeholder(b)] if "notes" in sections else []

    async def reset(self, filename: str) -> None:
        """Forget the write-up so it runs again.

        The entry on the page has to be cleared by hand first, its transcript
        line included: while that line is there, the entry counts as done.
        """
        file_path = self.input_dir / filename
        if not file_path.exists():
            logger.error(f"File not found during reset: {filename}")
            return
        try:
            frontmatter = parse_frontmatter_from_content(await self.read_file(filename))
            if not frontmatter:
                logger.warning(f"No frontmatter found in {filename}. Cannot reset stage.")
                return
            frontmatter.pop(URL_KEY, None)
            stages = frontmatter.get("processing_stages", [])
            if self.stage_name in stages:
                stages.remove(self.stage_name)
            set_frontmatter_in_file(file_path, frontmatter)
            os.utime(file_path, None)
            logger.info(f"Reset stage '{self.stage_name}' for: {filename}")
        except Exception as e:
            logger.error(f"Error resetting stage '{self.stage_name}' for {filename}: {e}")
            logger.error(traceback.format_exc())

