"""
Replay entity resolution over past meetings and measure how well it does.

The user's finished resolutions (``resolved_entities`` in each transcript) are the
ground truth. Meetings are replayed in date order: before each one, the registry
only knows the meetings that came before it, so nothing leaks from the answers.
The AI is given the same mentions the user resolved and the raw AssemblyAI text,
and its answers are compared with the user's. The vault is rewound too: a note
counts as existing only if it was created before the day of the meeting.

Then fits the confidence model (entity_confidence.WEIGHTS) and reports how well
its probabilities are calibrated, using predictions made out of fold.

    python scripts/entity_resolution_eval.py --sample 90             # replay + fit
    python scripts/entity_resolution_eval.py --fit-only               # refit from cache

The 2026-11-23 run (128 meetings) used about 2M input and 0.15M output tokens.

AI answers are cached in --cache, so a rerun only pays for meetings not yet replayed.
Only the answers are cached: the evidence and the confidence features are worked out
again on every run, so a new feature can be tried with --fit-only at no cost.
The cache holds meeting content, so it lives in the vault, never in this repository.
"""

import argparse
import asyncio
import copy
import datetime
import json
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from config.paths import PATHS
from config.user_config import USER_NAME
from processors.common.frontmatter import parse_frontmatter_from_content
from processors.notes import entity_confidence
from processors.notes.entity_registry import (
    EntityRegistry, entity_key, load_descriptions, load_tracked_orgs, normalize_alias, vault_entity_notes,
)
from processors.notes.entity_resolver import EntityResolver


def load_meetings(transcripts: Path):
    meetings = []
    for path in sorted(transcripts.glob("*.md")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "resolved_entities:" not in text:
            continue
        fm = parse_frontmatter_from_content(text) or {}
        if fm.get("category") != "meeting" or not fm.get("resolved_entities"):
            continue
        mapping = fm.get("final_speaker_mapping") or {}
        attendees = sorted({v["person_id"] for v in mapping.values() if isinstance(v, dict) and v.get("person_id")})
        meetings.append({
            "file": path.name,
            "date": str(fm.get("date", "")),
            "resolved": fm["resolved_entities"],
            "attendees": attendees,
            "mapping": mapping,
            "json": fm.get("json_data"),
        })
    return sorted(meetings, key=lambda m: (m["date"], m["file"]))


def raw_transcript(transcripts: Path, meeting) -> str:
    """The transcript as the resolver would have seen it, before any links."""
    data = json.loads((transcripts / meeting["json"]).read_text(encoding="utf-8"))
    names = {k.replace("Speaker ", ""): v.get("name", k) for k, v in meeting["mapping"].items() if isinstance(v, dict)}
    lines = [f"{names.get(u['speaker'], 'Speaker ' + u['speaker'])}: {u['text']}" for u in data.get("utterances") or []]
    return "\n\n".join(lines) or data.get("text", "")


def truth_of(meeting):
    """detected name -> the user's final link ('' when left unlinked)."""
    return {e["detected_name"]: (e.get("resolved_link") or "") for e in meeting["resolved"] if e.get("detected_name")}


class Vault:
    """What the resolver reads from the vault besides the registry, as of a given day."""

    def __init__(self, resolver: EntityResolver, descriptions: Path, descriptions_since: str = ""):
        self.resolver = resolver
        self.tracked_orgs = load_tracked_orgs(resolver.tracked_orgs_path)
        self.descriptions = load_descriptions(descriptions)
        # The descriptions were written from notes that already held the outcome of
        # earlier meetings, so they would leak the answers for those meetings
        if not descriptions_since and descriptions.exists():
            written = datetime.date.fromtimestamp(descriptions.stat().st_mtime)
            descriptions_since = (written + datetime.timedelta(days=1)).isoformat()
        self.descriptions_since = descriptions_since or "9999"
        self._notes = {}

    def apply(self, registry: EntityRegistry, meeting_date: str) -> EntityRegistry:
        registry.tracked_orgs = self.tracked_orgs
        registry.curated = self.descriptions if meeting_date >= self.descriptions_since else {}
        if meeting_date not in self._notes:
            day = datetime.datetime.fromisoformat(meeting_date[:10]).timestamp()
            self._notes[meeting_date] = vault_entity_notes(self.resolver.vault_note_folders, created_before=day)
        registry.vault_notes = self._notes[meeting_date]
        return registry


def pick_sample(args, meetings, transcripts):
    """Every meeting since --all-since, plus a random --sample of the earlier ones."""
    eligible = [m for m in meetings if m["date"] >= args.since and m["json"] and (transcripts / m["json"]).exists()]
    recent = [m for m in eligible if m["date"] >= args.all_since]
    older = [m for m in eligible if m["date"] < args.all_since]
    random.Random(args.seed).shuffle(older)
    return {m["file"] for m in recent + older[:args.sample]}


def read_cache(path: Path):
    cache = {}
    if path.exists():
        for line in path.read_text().splitlines():
            row = json.loads(line)
            cache[row["file"]] = row
    return cache


async def replay(args, meetings, transcripts, vault):
    """Ask the AI about every sampled meeting not in the cache yet."""
    cache = read_cache(args.cache)
    sample = pick_sample(args, meetings, transcripts)
    todo = [m["file"] for m in meetings if m["file"] in sample and m["file"] not in cache]
    print(f"{len(sample)} sampled meetings, {len(todo)} not cached yet")

    resolver = vault.resolver
    registry = EntityRegistry.rebuild(Path("/dev/null"), f"[[{USER_NAME}]]", [])
    sem = asyncio.Semaphore(args.concurrency)

    async def run(meeting, snapshot):
        async with sem:
            names = list(truth_of(meeting))
            evidences = [snapshot.evidence(n, meeting["attendees"]) for n in names]
            try:
                answers = await resolver._ask_resolutions(
                    snapshot, raw_transcript(transcripts, meeting), meeting["attendees"], names, evidences
                )
            except Exception as e:
                print(f"  failed {meeting['file']}: {e}")
                return
            row = {"file": meeting["file"], "date": meeting["date"], "names": names, "answers": answers}
            with args.cache.open("a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"  done {meeting['file']} ({len(names)} mentions)")

    tasks = []
    for meeting in meetings:
        if meeting["file"] in todo:
            snapshot = vault.apply(copy.deepcopy(registry), meeting["date"])
            tasks.append(asyncio.create_task(run(meeting, snapshot)))
        registry.record_meeting(meeting["file"], meeting["date"], meeting["resolved"], meeting["attendees"])
    if tasks:
        await asyncio.gather(*tasks)


def score(args, meetings, transcripts, vault):
    """Work out the evidence behind every cached answer, as it stood before its meeting."""
    cache = read_cache(args.cache)
    sample = pick_sample(args, meetings, transcripts)
    registry = EntityRegistry.rebuild(Path("/dev/null"), f"[[{USER_NAME}]]", [])
    rows = []
    for meeting in meetings:
        cached = cache.get(meeting["file"])
        if cached and (args.fit_only or meeting["file"] in sample):
            vault.apply(registry, meeting["date"])
            answers = {int(k): v for k, v in cached["answers"].items()}
            mentions = [{"detected_name": n} for n in cached["names"]]
            results = vault.resolver._score_answers(registry, meeting["attendees"], mentions, answers)
            for r in results:
                r["names_attendee"] = vault.resolver._names_attendee(
                    r["detected_name"], r["resolved_link"], meeting["attendees"]
                )
            rows.append({"file": meeting["file"], "date": meeting["date"], "results": results})
        registry.record_meeting(meeting["file"], meeting["date"], meeting["resolved"], meeting["attendees"])
    return rows


def history_baseline(meetings):
    """Accuracy of simply reusing each spelling's most frequent past link."""
    registry = EntityRegistry.rebuild(Path("/dev/null"), f"[[{USER_NAME}]]", [])
    seen = right = 0
    for meeting in meetings:
        for name, link in truth_of(meeting).items():
            alias_ev = registry._index().get(normalize_alias(name))
            if alias_ev:
                top = max(alias_ev.items(), key=lambda kv: kv[1])[0]
                seen += 1
                right += top == entity_key(link)
        registry.record_meeting(meeting["file"], meeting["date"], meeting["resolved"], meeting["attendees"])
    return seen, right


def fit_logistic(X, y, l2=1.0, iters=3000, lr=0.1):
    w = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w))
        grad = X.T @ (p - y) / len(y) + l2 * np.r_[0, w[1:]] / len(y)
        w -= lr * grad
    return w


def report(rows, meetings_by_file, threshold: float, recent_since: str):
    X, y, llm, groups, dates, current, attendee = [], [], [], [], [], [], []
    for row in rows:
        truth = truth_of(meetings_by_file[row["file"]])
        for r in row["results"]:
            gt = truth.get(r["detected_name"])
            if gt is None:
                continue
            X.append(entity_confidence.vector(r["features"]))
            y.append(float(entity_key(r["resolved_link"]) == entity_key(gt)))
            llm.append(r["llm_probability"])
            groups.append(row["file"])
            dates.append(row["date"])
            current.append(r["confidence"])
            attendee.append(r["names_attendee"])
    X, y, llm, current = np.array(X), np.array(y), np.array(llm), np.array(current)
    attendee, groups, dates = np.array(attendee), np.array(groups), np.array(dates)
    print(f"\n{len(y)} mentions from {len(set(groups))} meetings; AI accuracy {y.mean():.3f}")

    # Out-of-fold probabilities, folds split by meeting
    files = sorted(set(groups))
    random.Random(0).shuffle(files)
    fold_of = {f: i % 5 for i, f in enumerate(files)}
    folds = np.array([fold_of[g] for g in groups])
    oof = np.zeros(len(y))
    for k in range(5):
        w = fit_logistic(X[folds != k], y[folds != k])
        oof[folds == k] = 1 / (1 + np.exp(-X[folds == k] @ w))
    # As in the resolver, a close spelling of an attendee's name is near certain
    oof = np.where(attendee, np.maximum(oof, EntityResolver.ATTENDEE_CONFIDENCE), oof)

    for label, p in [
        ("AI stated probability", llm),
        ("weights now in entity_confidence.py (in sample if fitted on these meetings)", current),
        ("refitted model (out of fold)", oof),
    ]:
        brier = np.mean((p - y) ** 2)
        print(f"\n== {label}: Brier {brier:.4f}")
        print("  bin          n   mean p   observed")
        edges = [0, 0.5, 0.7, 0.8, 0.9, 0.95, 0.98, 0.99, 1.0001]
        for lo, hi in zip(edges, edges[1:]):
            m = (p >= lo) & (p < hi)
            if m.sum():
                print(f"  [{lo:.2f},{min(hi,1):.2f})  {m.sum():5d}   {p[m].mean():.3f}    {y[m].mean():.3f}")

    print("\n== Auto-accept threshold (refitted model): share auto-accepted, errors let through")
    for t in [0.8, 0.9, 0.95, 0.97, 0.98, 0.99]:
        m = oof >= t
        errs = int((m & (y == 0)).sum())
        print(f"  >= {t:.2f}: {m.mean():.1%} auto-accepted, {errs} wrong of {m.sum()} ({errs / max(m.sum(), 1):.2%}); "
              f"{(~m).sum()} to review, which hold {int(((~m) & (y == 0)).sum())} of {int((y == 0).sum())} errors")

    print(f"\n== Review forms at {threshold:.2f} (refitted model), per meeting")
    for label, period in [("all sampled meetings", dates >= ""), (f"meetings since {recent_since}", dates >= recent_since)]:
        if not period.any():
            continue
        per_meeting = [int(((groups == f) & (oof < threshold)).sum()) for f in sorted(set(groups[period]))]
        accepted = period & (oof >= threshold)
        print(f"  {label}: {len(per_meeting)} meetings, {int(period.sum())} mentions, "
              f"{sum(per_meeting)} to review (mean {statistics.mean(per_meeting):.1f}, "
              f"median {statistics.median(per_meeting)}, none in {sum(n == 0 for n in per_meeting)}); "
              f"auto-accepted wrong {int((accepted & (y == 0)).sum())} of {int(accepted.sum())}")

    w = fit_logistic(X, y)
    print("\nWEIGHTS = {")
    for name, value in zip(entity_confidence.FEATURES, w):
        print(f'    "{name}": {value:.3f},')
    print("}")
    return oof


def write_audit(rows, meetings_by_file, path: Path, min_probability: float = 0.85):
    """List past answers the AI confidently disagrees with: likely historical mistakes.

    Written to the vault for the user to check, since it quotes meeting content.
    """
    lines = [
        "# Entity Resolution Audit",
        "",
        "Past resolutions that the replayed resolver confidently disagrees with.",
        "Some are the resolver's mistakes, some are mistakes in the history.",
        "Fix the wrong ones in the transcript's `resolved_entities`, then delete",
        "`entity_registry.json` so it is rebuilt from the corrected history.",
        "",
        "| Meeting | Mention | Past answer | Resolver says | AI prob. |",
        "|---|---|---|---|---|",
    ]
    found = 0
    for row in sorted(rows, key=lambda r: r["date"]):
        truth = truth_of(meetings_by_file[row["file"]])
        for r in row["results"]:
            gt = truth.get(r["detected_name"])
            if gt is None or entity_key(r["resolved_link"]) == entity_key(gt):
                continue
            if r["llm_probability"] < min_probability:
                continue
            found += 1
            meeting = f"[[{row['file'][:-3]}]]"
            lines.append(
                f"| {meeting} | {r['detected_name']} | {gt or '(no link)'} | "
                f"{r['resolved_link'] or '(no link)'} | {r['llm_probability']:.2f} |"
            )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{found} confident disagreements written to {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sample", type=int, default=100,
                        help="how many meetings to draw at random from before --all-since")
    parser.add_argument("--since", default="2026-03-01")
    parser.add_argument("--all-since", default="2026-10-27",
                        help="replay every meeting from this date on: since then the transcripts "
                             "record what the resolver suggested, so the user's answers are a fairer test")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--cache", type=Path, default=PATHS.vault_noteflow_path / "entity_eval_answers.jsonl")
    parser.add_argument("--fit-only", action="store_true", help="no AI calls: score and fit every cached meeting")
    parser.add_argument("--descriptions", type=Path, default=PATHS.vault_noteflow_path / "Entity Descriptions.md",
                        help="Entity Descriptions table, given to the resolver only for meetings "
                             "from --descriptions-since on, since it was built from the earlier ones")
    parser.add_argument("--descriptions-since", default="",
                        help="default: the day after the table was last written. For a table prefilled "
                             "with --cutoff, pass that cutoff")
    parser.add_argument("--audit", type=Path, default=PATHS.vault_noteflow_path / "Entity Resolution Audit.md",
                        help="where to list past answers the AI confidently disagrees with")
    args = parser.parse_args()

    transcripts = PATHS.transcriptions
    meetings = load_meetings(transcripts)
    print(f"{len(meetings)} resolved meetings")
    seen, right = history_baseline(meetings)
    print(f"History-only baseline: spelling seen before for {seen} mentions, most frequent link right {right / seen:.3f}")

    vault = Vault(EntityResolver(transcripts), args.descriptions, args.descriptions_since)
    if not args.fit_only:
        asyncio.run(replay(args, meetings, transcripts, vault))
    rows = score(args, meetings, transcripts, vault)
    by_file = {m["file"]: m for m in meetings}
    report(rows, by_file, EntityResolver.AUTO_ACCEPT_THRESHOLD, args.all_since)
    write_audit(rows, by_file, args.audit)


if __name__ == "__main__":
    main()
