"""
From a person's note in People/ to their Notion account.

The only link between the two is an explicit `notion_email` property on the
person's note. No fuzzy matching, no name lookup, no fallback to their
ordinary `email`: an address they use elsewhere is not necessarily the one
their Notion account is under, and several people here have more than one
account.

Members are looked up in the workspace's user list. Guests are not in it --
the API hides them -- so an address not found there is looked for among the
accounts in the people columns, authors and editors of the pages the
integration can see, where a guest's account does appear with its email. A
guest who shows up in none of those cannot be found.

Two callers, with different stakes:

- `resolve` is for granting access. A name that cannot be resolved with
  certainty raises, so nothing is ever shared with a partial list.
- `find` is for @mentioning someone. A name that cannot be resolved is
  simply left out, and the caller writes the name as plain text.
"""

import asyncio
import re
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import yaml

from .frontmatter import parse_frontmatter_from_content
from config.logging_config import setup_logger

logger = setup_logger(__name__)

# On a person's note in People/: the address of their Notion account.
PERSON_EMAIL_KEY = "notion_email"

# How long the scan of every visible page for guest accounts is reused. It
# is slow (thousands of pages), and a blocked note retries every cycle.
GUEST_SCAN_TTL_SECONDS = 15 * 60

_WIKILINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
# One or more bracketed qualifiers at the end of a People note's title.
_QUALIFIER = re.compile(r"(?:\s*\([^()]*\))+\s*$")


class AccessError(Exception):
    """The access list cannot be turned into Notion users with certainty."""


def person_name(entry: str) -> str:
    """'[[People/Irina Tavera|Irina]]' -> 'Irina Tavera'. Bare names pass through."""
    entry = entry.strip()
    match = _WIKILINK.fullmatch(entry)
    if match:
        entry = match.group(1)
    elif "[" in entry or "]" in entry:
        return ""
    return entry.split("/")[-1].strip()


def display_name(name: str) -> str:
    """A People note's title as the person is actually called.

    Notes are sometimes titled with a qualifier to tell two people apart, or
    to remember who someone is: "Sam Hill (met at EAG)". That is the user's
    own filing, and stays out of anything written for other people.
    """
    return _QUALIFIER.sub("", name).strip() or name.strip()


def _index_by_email(users: List[Dict]) -> Dict[str, Dict[str, Dict]]:
    """email (lowercased) -> {user id: user}. Two ids under one email would be ambiguous."""
    index: Dict[str, Dict[str, Dict]] = {}
    for user in users:
        if user.get("email") and user.get("id"):
            index.setdefault(user["email"].strip().lower(), {})[user["id"]] = user
    return index


class NotionPeople:
    """Looks people up in Notion through their People notes.

    One instance is shared by the stages that need it, so the slow guest
    scan is done once for all of them.
    """

    def __init__(self, get_notion: Callable[[], object], people_dir: Path):
        # A getter, not a client: the client is built on first use, so a
        # missing token only fails the notes that actually need Notion.
        self._get_notion = get_notion
        self.people_dir = people_dir
        self._guest_scan: Optional[Tuple[float, List[Dict]]] = None

    @property
    def notion(self):
        return self._get_notion()

    async def resolve(self, required: List[str],
                      optional: List[str]) -> Tuple[List[str], List[str], List[str]]:
        """Notion user ids for these names, for granting access.

        Returns the names resolved, their user ids, and the optional names
        left out. A required name that cannot be resolved raises; an optional
        one (a speaker) is left out only when it has no mapping at all. Every
        problem found is reported at once.
        """
        emails: Dict[str, str] = {}
        left_out, problems = [], []
        for name in required + optional:
            is_optional = name in optional
            email = self._person_email(name, [] if is_optional else problems)
            if email is not None:
                emails[name] = email
            elif is_optional:
                left_out.append(name)

        names, ids, unmatched = await self._match(emails)
        problems += unmatched
        if problems:
            raise AccessError("Not pushed to Notion. " + "; ".join(problems))
        if left_out:
            logger.info("Speakers left out of the Notion share (no notion_email): %s", ", ".join(left_out))
        return names, ids, left_out

    async def find(self, names: List[str]) -> Dict[str, str]:
        """name -> Notion user id, for those that resolve to exactly one account.

        Never raises over a person: the rest are logged and left out.
        """
        emails: Dict[str, str] = {}
        problems: List[str] = []
        for name in names:
            email = self._person_email(name, problems)
            if email is not None:
                emails[name] = email
        if not emails:
            found = {}
        else:
            matched, ids, unmatched = await self._match(emails)
            problems += unmatched
            found = dict(zip(matched, ids))
        if problems:
            logger.info("No Notion account found for: %s", "; ".join(problems))
        return found

    async def _match(self, emails: Dict[str, str]) -> Tuple[List[str], List[str], List[str]]:
        """Names and ids of those whose address is exactly one Notion user, and a problem for each other."""
        directory = _index_by_email(await asyncio.to_thread(self.notion.list_people))
        if not directory:
            raise AccessError(
                "Notion returned no user emails; the integration needs the "
                "'Read user information including email addresses' capability"
            )
        if any(e.lower() not in directory for e in emails.values()):
            for email, users in _index_by_email(await self._guests()).items():
                directory.setdefault(email, {}).update(users)

        names, ids, problems = [], [], []
        for name, email in emails.items():
            matches = list(directory.get(email.lower(), {}))
            if len(matches) != 1:
                hint = (" -- if they are a guest, put them in a people column on any "
                        "page the integration can see, so it can find their account "
                        "(new accounts are picked up within 15 minutes)"
                        if not matches else "")
                problems.append(
                    f"[[{name}]]: {PERSON_EMAIL_KEY} {email} matches "
                    f"{len(matches)} Notion users, expected exactly 1{hint}"
                )
                continue
            if matches[0] not in ids:
                names.append(name)
                ids.append(matches[0])
        return names, ids, problems

    async def _guests(self) -> List[Dict]:
        """Accounts seen in visible pages' people columns, from a recent scan if there is one."""
        if self._guest_scan and time.monotonic() - self._guest_scan[0] < GUEST_SCAN_TTL_SECONDS:
            return self._guest_scan[1]
        logger.info("Scanning visible Notion pages for guest accounts")
        # Off the event loop: it is thousands of pages, and every other stage waits on this loop.
        users = await asyncio.to_thread(self.notion.list_people_seen_in_pages)
        self._guest_scan = (time.monotonic(), users)
        return users

    def _person_email(self, name: str, problems: List[str]) -> Optional[str]:
        person_file = self.people_dir / f"{name}.md"
        if not person_file.is_file():
            problems.append(f"[[{name}]] has no note in {self.people_dir.name}/")
            return None
        try:
            person_fm = parse_frontmatter_from_content(person_file.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as e:
            problems.append(f"[[{name}]]: could not read note ({e})")
            return None
        email = person_fm.get(PERSON_EMAIL_KEY)
        if not isinstance(email, str) or "@" not in email:
            problems.append(f"[[{name}]] has no '{PERSON_EMAIL_KEY}' property")
            return None
        return email.strip()
