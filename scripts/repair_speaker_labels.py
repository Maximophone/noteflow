"""
Repair speaker labels that entity resolution split in two.

Until December 2026 a speaker's label was linked by the same replacement as
names spoken in the meeting. When only the first name had been detected, the
label "Nora Castell:" came out as "[[Nora Castell]] Castell:" (and a note
titled with a qualifier as "[[Sam Hill (met at EAG)]] (met at EAG):"). The
resolver now links labels itself; this puts right the transcripts written
before that.

A label is only touched when it links to one of the note's confirmed speakers
(final_speaker_mapping) and what trails the link is the end of that speaker's
name. Nothing else in the note changes.

    python scripts/repair_speaker_labels.py 2026-12-07-executive-team.md   # dry run
    python scripts/repair_speaker_labels.py --all                          # dry run, every transcript
    python scripts/repair_speaker_labels.py --all --apply
"""

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.paths import PATHS
from processors.common.frontmatter import parse_frontmatter_from_content, read_text_from_content


def repair_labels(body: str, frontmatter: Dict) -> Tuple[str, int]:
    """`body` with its split speaker labels made whole, and how many were repaired."""
    repaired = 0
    mapping = frontmatter.get("final_speaker_mapping") or {}
    for speaker in mapping.values():
        if not isinstance(speaker, dict):
            continue
        name = str(speaker.get("name") or "").strip()
        link = str(speaker.get("person_id") or "").strip()
        words = name.split()
        if len(words) < 2 or not (link.startswith("[[") and link.endswith("]]")):
            continue
        target = link[2:-2].split("|")[0].split("/")[-1].strip()
        # Longest first: "Francis (Comms Team)" before "(Comms Team)"
        leftovers = "|".join(re.escape(" ".join(words[i:])) for i in range(1, len(words)))
        pattern = re.compile(
            r"^(\[\[(?:[^\]|]*/)?" + re.escape(target) + r"(?:\|[^\]]*)?\]\]) (?:" + leftovers + r")(?=:| \(\[\[)",
            re.MULTILINE,
        )
        body, count = pattern.subn(lambda m: m.group(1), body)
        repaired += count
    return body, repaired


def repair_file(path: Path, apply: bool) -> int:
    content = path.read_text(encoding="utf-8")
    frontmatter = parse_frontmatter_from_content(content)
    if not frontmatter or not frontmatter.get("final_speaker_mapping"):
        return 0
    body = read_text_from_content(content)
    if not content.endswith(body):
        raise ValueError(f"Could not separate the frontmatter from the text in {path.name}")
    new_body, repaired = repair_labels(body, frontmatter)
    if repaired and apply:
        # The frontmatter is written back byte for byte
        path.write_text(content[:len(content) - len(body)] + new_body, encoding="utf-8")
    return repaired


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="*", help="transcript file names (in the transcriptions folder)")
    parser.add_argument("--all", action="store_true", help="every transcript")
    parser.add_argument("--apply", action="store_true", help="write the repairs (default: only report)")
    args = parser.parse_args()
    if bool(args.files) == args.all:
        parser.error("give file names, or --all")

    folder = Path(PATHS.transcriptions)
    paths = sorted(folder.glob("*.md")) if args.all else [folder / name for name in args.files]
    files = labels = 0
    for path in paths:
        try:
            repaired = repair_file(path, args.apply)
        except (OSError, ValueError) as e:
            print(f"SKIPPED {path.name}: {e}")
            continue
        if repaired:
            files, labels = files + 1, labels + repaired
            print(f"{path.name}: {repaired} labels")
    print(f"{'Repaired' if args.apply else 'Would repair'} {labels} labels in {files} files")


if __name__ == "__main__":
    main()
