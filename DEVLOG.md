# NoteFlow Developer Log

A running log of technical discoveries, design decisions, and implementation notes.

---

## 2026-12-21: Todoist Stages Switched Off

### Problem
The NoteFlow Inbox listed meeting notes failing at `todoist_synced` with
"N of M tasks failed to sync".

### Cause
Todoist caps a project at 300 open tasks. The PauseAI project reached it (305 open,
303 of them created by NoteFlow and never completed), so every new task filed there
came back `403 MAX_ITEMS_LIMIT_REACHED`. The first refusal was on 10 December.

A failed push leaves the stage unmarked, so the note was retried on every scheduler
cycle, about every 30 seconds. Each retry cost one AI call and re-ran the whole note,
including the tasks that had worked: an item matched to an existing task had another
"Restated in ..." paragraph appended to that task's description every time. By the
time the stages were switched off on 21 December there had been over 12,000 failed
runs, and the two worst-hit tasks had each been rewritten more than 5,000 times. A
note only stopped retrying when the model happened to call all of its items duplicates.

### Fix
Todoist is no longer in use, so the stages are off rather than repaired:
`TODOIST_STAGES_ENABLED = False` in `main.py` keeps `TodoistSyncProcessor`,
`TodoProcessor` and `IdeaTaskProcessor` from being instantiated or scheduled. The
code and its tests stay.

### Notes
- Dictated todo memos (`category: todo`, quick capture `T`) now stop at the
  transcript. They went to the Obsidian "Todo Directory" before Todoist.
- Notes are not marked with the three stage names while the switch is off. Turning
  it back on would sync everything dated since each stage's `START_DATE`, so move
  those forward first.
- If the stages come back, a permanent refusal (4xx) should not be retried every
  cycle, and a retry should not re-append to tasks it already updated.

### Files Changed
- `main.py`
- `tests/test_main_stage_switches.py`
- `README.md`
- `quickcapture/actions/record_todo.py`

---

## 2026-12-07: Speaker Labels Split By Entity Linking

### Problem
The 7 December executive team transcript had every speaker label doubled:
`[[Nathaniel Cooke]] Cooke:`. The Notion push flattens the link, so the page the
team reads said "Nathaniel Cooke Cooke:".

### Cause
Speaker identification writes the label as plain text ("Nathaniel Cooke:") and
nothing linked it on purpose. It became `[[Nathaniel Cooke]]:` only as a side
effect of entity resolution replacing detected names, and only when the detector
happened to report the attendee's full name. When it reported just "Nathaniel",
the first word of the label was replaced and the surname was left behind. Whether
a transcript came out right was therefore down to the detection model's output
that day: 190 of about 1,700 transcripts since December 2025 have split labels.
Notes titled with a qualifier fared worse ("[[Lizzie Francis (Comms Team)]]
(Comms Team):"), since a detected name never includes the qualifier.

### Fix
`EntityResolver._link_speaker_labels` links the labels from `final_speaker_mapping`
before detected names are replaced. The replacement skips existing links, so the
label is then left alone. A speaker entered with an alias keeps it
(`[[Nora Castell|Nora]]:`).

`scripts/repair_speaker_labels.py` repairs transcripts written before the fix. It
only touches a label that links to one of the note's confirmed speakers and is
followed by the end of that speaker's name. Dry run by default.

### Files Changed
- `processors/notes/entity_resolver.py`
- `scripts/repair_speaker_labels.py`
- `tests/test_entity_resolver.py`

---

## 2026-11-30: A Step Of Its Own For The Executive Team Meeting

### Problem
The executive team keeps one running Notion page, with an entry per meeting that
Nathaniel sets up beforehand (date heading, agenda, each person's name over a
placeholder bullet). The AI notes were being pasted into it by hand. This is the
first pipeline step that exists for one kind of meeting only, and the first that
writes into a document other people are editing.

### Decisions
- **`meeting_series` in the frontmatter, set from the recording's name.** Not from
  the content: a 1:1 mistaken for the executive meeting would be published to the
  executive team. The whole title has to match, so "executive-team-debrief" is not it.
- **One processor per bespoke destination, no recipe framework.** With one example,
  what generalises is the plumbing: finding a dated section, inserting blocks at a
  position, name to Notion account. That lives in `NotionClient` and `NotionPeople`.
  The processor holds only its prompt and its layout. A second series is the time
  to look for a base class.
- **It runs after the transcript push**, which gives it the link and makes the
  existing `notion_push` tick the consent for both.
- **Its own prompt, from the transcript and the entry's agenda.** The vault summary
  is written with People notes and the monthly index as context. That is private
  material and must not shape something the team reads.
- **Additive, with a marker.** The page has no notion of "mine": blocks can't be
  tagged. So the stage never edits a block, only inserts after what is there and
  deletes placeholders, and the *Transcript:* line (inserted last) says the entry
  is done. A failed run deletes what it inserted.

### Key Learnings
1. **No inserting at the top of a page.** `notion-client` 2.7.0 pins API version
   2025-09-03, where `blocks.children.append` only takes `after`. A missing entry
   therefore can't be created above the others, so the stage stops and asks for
   the heading instead. That is also the safer behaviour.
2. **People note titles leak.** Wikilinks without an alias flatten to the note's
   title, qualifier included ("Lizzie Francis (Comms Team)", and less neutral ones),
   and speaker labels carry the same titles. Pushed transcripts had been going out
   that way. `extract_transcript` now writes linked people and speaker labels
   through `display_name`, which drops trailing brackets, so both the transcript
   push and the write-up get clean names.
3. **Auto-linked names come out doubled** when a first name was linked and the
   surname stayed behind ("Shon Pan Pan"). The prompt says so and asks for each
   name once.
4. **`NotionPeople` is shared** between the two stages by passing the uploader's
   instance, so the 45-second guest scan runs once per 15 minutes, not once each.

### Files Changed
- `processors/notes/executive_meeting_notes.py` - the stage
- `prompts/executive_meeting_notes.md` - its prompt
- `processors/common/meeting_series.py`, `config/user_config.py` - series from filename
- `processors/common/notion_people.py` - people lookup, moved out of the uploader; `find` added
- `integrations/notion_integration.py` - `iter_children`, `insert_after`, `delete_block`
- `processors/notes/transcript_classifier.py`, `main.py`, `config/paths.py` - wiring

---

## 2026-11-23: Entity Resolution After A Month Of Real Answers

### Problem
Six transcripts were waiting at entity resolution with 23 questions between them. The
question was whether the October design (below) could ask less, and where it was wrong.

### How the October design did
Since 2026-10-27 `resolved_entities` keeps what was suggested and how sure the resolver
was, so the forms the user filled in are a direct test. Over 37 meetings and 837 entities:

- 679 (81%) were auto-accepted and 2 of those were changed, both "Anthropic" linked to
  an article note that the history had 74 times.
- 158 were shown for review (4.3 per meeting) and 51 of those were changed.

Of the 51 corrections, 12 were on organisations that the tracked list now drops. The
list has been live since the service restart on 11-11, and all 12 are from meetings of
11-10 or earlier, so that cause is already gone. Five were "Lizzie":
her note was renamed in Obsidian, which rewrites the links in the transcripts but not
`entity_registry.json`, so the old name kept being suggested. The rest were first names,
garbled names and people new to the vault.

### What changed
- **Entities known outside the registry are candidates**: notes in the vault's `People`
  folder, tracked organisations never linked before, and the meeting's attendees. Before,
  a speaker at their first meeting was not a candidate, and when the AI picked them for a
  garbled spelling the answer counted as a *new* entity, which caps its confidence near
  0.73. `ensure_candidate` now counts any known entity the AI picks as an existing one.
- **The prompt says which candidates have a note**, and that a note-less candidate whose
  name resembles one with a note is usually an earlier placeholder for the same person.
  It also lists a spelling's latest answers when its history is split, and says that
  attendees' names get garbled too.
- **Registry version 2** keeps each spelling's latest answers (`recent`). A version 1
  file is upgraded on load by reading past notes. If the old code saves the file again
  it drops `recent`, and the next load restores it.
- **Weights refitted** on the replay described next.

### Measuring it
`scripts/entity_resolution_eval.py` now caches only the AI's answers and works out the
evidence again on each run, so a feature can be tried with `--fit-only` for free. It also
rewinds the vault (a note exists only if created before the day of the meeting), limits
organisations to the tracked list as production does, withholds `Entity Descriptions.md`
from meetings held before it was written, and replays every meeting since 10-27 plus a
random sample of earlier ones.

To separate real change from run-to-run variation, the resolver on `main` was replayed
on 82 of the same meetings (1,676 mentions):

| | main | this change |
|---|---|---|
| answers matching the user's | 90.3% | 90.8% |
| shown for review | 410 | 348 |
| auto-accepted but different from the user's answer | 12 | 12 |

The accuracy difference is not significant (23 answers only the old one got right, 32
only the new one, p = 0.28). The 15% drop in review entries at the same number of misses
is mostly the refit: the October weights were fitted with all 546 organisations in play,
and for people and tracked organisations they were under-confident between 0.90 and 0.95,
where answers turned out 97% right. On the 37 meetings since 10-27 the drop is 135 to 95.
On the six waiting transcripts it is 23 to 19: the garbled spellings of two first-time
speakers now clear the threshold, the rest is real doubt.

### What did not work
- Four extra inputs to the confidence model: the share of a spelling's latest answers
  that agree, whether the entity has a note, whether another spelling in the meeting got
  the same answer, and whether a new note is a full name. Out of fold, none changed how
  many answers clear 0.95 or how many of those are wrong. They were removed. The third
  even came out negative: a garbled name resolved to someone prominent in the meeting
  is no safer than any other.
- Listing the latest answers did not make the AI surer about recurring first names (mean
  stated probability 0.883 before, 0.887 after). It stays because it is how a correction
  reaches the next meeting's prompt, but there is no measured gain.
- A mechanism to follow renamed notes was not built: of 779 People notes only one (Lizzie)
  has an old name still in the registry.

### Caveats
- The replay cannot reproduce a stale registry: it rebuilds the registry from transcripts
  whose links Obsidian has already rewritten. The Lizzie fix was checked on the live
  registry instead (three runs, all chose the renamed note).
- "Different from the user's answer" overstates errors. Of the 7 on recent meetings, 4
  are Lizzie rows where the history holds the old name.
- Products the history typed as people (ChatGPT, Claude Code, Twitch, Bluesky) bypass
  the tracked list, which only filters organisations, and are still auto-linked.

---

## 2026-10-27: Entity Resolution Gets Calibrated Confidence

### Problem
Every meeting's entity form listed every detected name (about 25), so validating them
took a long time and mistakes still slipped through. The suggestions came from one AI call
reading `Entity Reference.md`, which keeps only the *first* link ever chosen for each
spelling. Once a spelling was mapped wrongly, the mistake was offered again in every later
meeting.

### What changed
- **Entity registry** (`entity_registry.py`, stored as `KnowledgeBot/entity_registry.json`
  in the vault): for every entity, how often each spelling resolved to it, which spellings
  were left unlinked, who it appears with, how many meetings it appeared in, and a
  one-line description. It is built from past `resolved_entities` on first use and updated
  after every resolution.
- **Two AI calls.** Detection only lists mentions. A resolution call then gets each mention
  with its candidates and their profiles, and picks an existing note, a new one or none,
  with a stated probability.
- **Calibrated confidence** (`entity_confidence.py`): the AI's stated probability is not
  calibrated on its own (stated 0.55 was right 37% of the time, stated 0.95 right 99.6%).
  A logistic model combines it with the registry evidence. Answers at or above
  `AUTO_ACCEPT_THRESHOLD` (0.95) are applied without asking. The form lists the rest,
  least certain first, with a context snippet and alternatives.
- `resolved_entities` now keeps `suggested_link` and `confidence`, so calibration can be
  checked against what the user actually changed.

### Measuring it without a log of past suggestions
Past AI suggestions were overwritten by the user's answers, but the answers and the raw
AssemblyAI text both survive. `scripts/entity_resolution_eval.py` replays meetings in date
order, with the registry knowing only earlier meetings, and compares against the user's
answers. On 100 meetings (2,495 mentions, about $4): the auto-accept tier covered 68% of
entities with 0.8% disagreeing, and the median form shrank from 25 entries to 6. The
history itself contains mistakes, so "disagreeing" overstates real errors. The script
also writes `Entity Resolution Audit.md` to the vault, listing past answers the AI
confidently disputes. Its cache and audit hold meeting content and stay in the vault.

### Entity descriptions
For candidates with similar names (two people called Ben, a national chapter and the
global organisation), the resolver also gets a one-line description from
`KnowledgeBot/Entity Descriptions.md`, a table the user can edit.
`scripts/prefill_entity_descriptions.py` prefilled it from the vault notes of the 173
entities most involved in ambiguities. A replay of 50 recent meetings, with descriptions
built only from log entries before them, barely moved the numbers (ambiguous first names
80% to 81% agreement). Reading the disagreements explained it: the AI now picked the
person the context points to, and the *history* was wrong. Those wrong resolutions had
also been written into the wrong person's People note by the interaction logger, and from
there into that person's prefilled description. One such row was corrected by hand. A
mis-resolution therefore spreads beyond the transcript, which makes clearing the audit
list more valuable than it looks.

### Organisations limited to a tracked list
Since May, detection only reported organisations that were already known. But "known"
meant every organisation ever linked: 546 of them, most from before May (media, apps,
companies). With the new prompt the AI reported most of them, and since the history
linked them consistently, they were auto-accepted. Organisations are now limited to
`KnowledgeBot/Tracked Organisations.md`, a list of links the user edits (PauseAI family,
partners, funders). Any other organisation is dropped: not linked, not in the form, and
not recorded in the registry.

### Not reaching zero mistakes
Speech recognition garbles names, and some names are ambiguous ("Ben" maps to six people
in the history). New names spelled from outside knowledge cannot be guessed from the
transcript. The achievable goal is triage: auto-accept what is near-certain and put the
user's attention on the rest.

---

## 2026-08-27: launchd Was Throttling The Microphone Capture

### Problem
Voice memos recorded through the quick-capture agent came back from AssemblyAI as "no
spoken audio", repeatedly, over two days. Live dictation produced nothing either. The same
code run from a shell worked perfectly.

### Investigation
Almost every measurement pointed the wrong way, and several plausible theories died:

- The recordings looked *fine*. Level was normal (-40 dB mean, peaks to -0.5 dB), and they
  showed more speech-like modulation than a memo that had transcribed cleanly.
- The microphone was healthy: a tone played through the speakers was captured, and
  synthesised speech played into the room recorded and transcribed back verbatim through
  the very same `Recorder`.
- Not BlackHole: `:default` and `:1` (the built-in mic) measure identically, and BlackHole
  is digital silence.
- Not input gain, not the mic being busy with a call, not the streaming model.

The user's own observation — "it just isn't picking up any sound", and OBS records fine —
was correct all along, and worth more than any of the theories above.

What finally exposed it was comparing each file's **container duration against the audio
actually inside it**:

| recording | container | real audio | |
|---|---|---|---|
| three failures | 16-23s | 5-7s | **30-33%** |
| one that worked | 13.0s | 11.4s | 88% |

Packet timestamps confirmed the shape: 241 packets where ~770 were due, spaced 53-85ms
apart instead of 21ms, evenly from the first second. Systematic under-delivery, not a burst
of CPU starvation. Speech chopped to a third is unintelligible, which is exactly what
AssemblyAI was reporting — and why the level meter looked reassuring, since the fragments
that did arrive had normal peaks.

Then it reproduced deterministically. The same 25-second recording:

- from a shell: **88.3%** complete
- from a launchd job: **20.9%** complete

### Solution
`ProcessType: Interactive` in the agent's plist. A launchd job without that key is
scheduled as background work, and ffmpeg's avfoundation capture drops frames wholesale
under that policy. With it, the same recording is 90% complete with no gap above 50ms, and
speech played during a launchd-context recording transcribes correctly end to end.

### Key Design Decisions
- **The plist, not the code.** The capture command was never wrong; the scheduling policy
  it inherited was. Fixing it anywhere else would have been a workaround.
- **`-thread_queue_size 4096` was tested and dropped.** The standard remedy for capture
  drops moved the ratio from 78.6% to 79.0% — nothing. An unproven change is not worth
  carrying.

### Key Learnings
- **Container duration is not audio duration.** Everything cheap — level, spectrum,
  modulation, a live meter — rated the broken recordings at or above a working one. The
  ratio of decoded samples to container length separated them instantly, and is the first
  thing to measure when audio "looks fine" but will not transcribe.
- **A launchd agent is not a shell.** Anything latency-sensitive spawned from a LaunchAgent
  inherits background scheduling unless `ProcessType` says otherwise. Testing capture code
  from a terminal proves nothing about how it behaves as an agent.
- **The user's description beat the instrumentation.** Three separate hypotheses of mine
  were disproved by measurement; the report "it isn't picking up sound" was accurate from
  the first message.

### Files Modified
- `com.maximefournes.noteflow.quickcapture.plist` - `ProcessType: Interactive`

### Verification
- 25s recording under launchd: 20.9% before, 90% after, no gap above 50ms.
- End to end in the launchd context: speech played during the recording transcribed
  correctly.
- The three damaged recordings were unrecoverable — boosting by 25dB and reconstructing on
  a 3x sample-rate theory both yielded nothing, because the missing frames are simply
  absent.

---

## 2026-08-27: The Pipeline Was Saturated By Deciding It Had Nothing To Do

### Problem
Everything felt slow. The service was running normally, but pegged at ~92% of a core
continuously, and a new memo took minutes to move.

### Investigation
`ps` reported 88% CPU, which is a lifetime average and easy to dismiss; a 30-second delta
of cumulative CPU time confirmed it live at 92%. Almost all of it was *user* time (247 of
260 minutes), so Python computation rather than waiting on Google Drive.

`sample` was no help — every thread appeared parked in `__psynch_cvwait` — and py-spy
needs root on macOS. Correlating 3-second CPU deltas against the log was more useful: the
load was flat near 100% regardless of what any processor was logging, so nothing specific
was to blame. Something continuous was.

The arithmetic found it. Thirteen processors take `PATHS.transcriptions` as their input
directory, and `NoteProcessor._should_process` decides eligibility by parsing a note's
frontmatter. Measured on the real vault: **3.0ms per note, 1471 notes, thirteen
processors, every 30 seconds** — about 60s of CPU demanded per 30s cycle. The service could
never keep up, so it ran permanently behind, and real work queued behind scans that almost
always concluded there was nothing to do.

Nothing had broken. This is linear in vault size times processor count, and the vault had
simply grown into it.

### Solution
Cache the parse in `processors/common/frontmatter.py`, keyed on the file's identity:
`(path, mtime_ns, size)`. Notes rarely change between cycles, so one parse per
modification replaces thirteen parses every thirty seconds.

### Key Design Decisions
- **Reads return a deep copy.** Callers routinely mutate what they get back — the
  classifier assigns `category` and appends to `tags` and `processing_stages` — so handing
  out the cached object would let one processor corrupt what every other one sees. Copying
  a small dict costs microseconds against a 3ms parse.
- **Failed parses are never cached.** An unreadable note must keep surfacing its error
  every cycle, exactly as before.
- **mtime_ns, not mtime.** Verified nanosecond resolution on the Google Drive mount, so a
  same-size rewrite cannot masquerade as the cached version. `set_frontmatter_in_file`
  invalidates explicitly anyway, rather than depending on that.
- **A size cap that clears rather than grows**, so a pathological caller cannot turn this
  into an unbounded leak.

### Key Learnings
- **`ps %CPU` is a lifetime average.** It reads like an instantaneous measurement and is
  not one; a delta of cumulative CPU time over a fixed window is the honest number.
- **Saturation can have no hot spot.** Both profiling attempts pointed nowhere, because the
  cost was spread evenly across thirteen identical scans. Counting the work from the
  scheduler's structure beat trying to catch it in a profiler.
- **The expensive part of doing nothing.** Every processor paid full price to discover that
  1471 finished notes were still finished.

### Files Modified
- `processors/common/frontmatter.py` - the cache, invalidation, and stats

### Files Created
- `tests/test_frontmatter_cache.py` - 10 tests, weighted to staleness and shared mutation

### Verification
- Simulated 13-processor cycle on the real vault: 60.0s before, 5.3s cold, **0.8s warm**.
- In production after restart: **92% of a core to 6%**. Inbox generation went from 11.4s
  per run to 0.0s warm.
- 240 tests pass. A note edited between reads is still picked up, including when the edit
  leaves the file exactly the same length.

---

## 2026-08-26: A Memo That Retried For Three And A Half Hours

### Problem
A todo recorded at 11:04 never arrived. The audio was delivered to Incoming correctly and
sat there, re-queued every few minutes until 14:41, logging only:

    Error processing 2026-08-26-Todo 11-04-03 #todo.m4a: 'NoneType' object is not iterable

### Investigation
The recording was fine — 22.85s, max -19.6 dB, marginally *louder* than a memo that had
transcribed successfully the day before. So the audio was not the suspect it looked like.

Running the file through the pipeline's own AssemblyAI config gave the real answer:

    status: error
    error:  language_detection cannot be performed on files with no spoken audio.

AssemblyAI reports a failed job as a *completed call* carrying an error status, with
`utterances` left as None. `transcript.utterances` was iterated without checking either,
so the TypeError fired before the actual reason could be read.

Forcing a language extracted only "à l'intérieur." / "To finish." from 23 seconds, and
band analysis showed energy spread flat (-43.9 dB below 200 Hz against -44.3 dB across the
speech band) rather than concentrated where speech lives. The recording caught room noise,
not the user. He had recorded a meeting minutes earlier, so the microphone was most likely
still tied up by the call.

### Solution
Check the transcript before using it, and separate a failure retrying cannot fix from a
transient one. Permanent failures park the file in `Audio/Failed` and record the API's own
message in the error registry, so it surfaces in the NoteFlow Inbox. Transient failures
keep the existing backoff and retry.

### Key Design Decisions
- **Two failure classes, not one.** A network blip should retry; "no spoken audio" never
  will. Treating them identically is what turned one bad memo into 40 identical log lines.
- **Park the file rather than delete or leave it.** Leaving it re-queues forever; deleting
  destroys audio the user may want. `Audio/Failed` sits beside Incoming and Processed, so
  a fixed file can just be dragged back.
- **Report through the error registry**, which already feeds the inbox. Audio-stage
  failures were invisible there because the registry is keyed by note and no note exists
  yet at that point — the path works fine, it had simply never been used this early.

### Key Learnings
- **A quiet recording and a speechless one are not distinguishable by level.** The dud
  averaged -39.6 dB and the memo that worked -41.0 dB. A spectral check was worse than
  useless: the dud showed *more* speech-band energy than the good one (+0.8 dB against
  -2.4 dB relative to its own low band). A local "was anything said?" guard was dropped
  for want of a metric that separates the two.
- **An error status can arrive on a successful call.** Anything reading `.utterances`,
  `.text` or `.words` should check `status` first.
- **Invisible retries are worse than a loud failure.** The pipeline behaved exactly as
  designed and the user simply never found out; three and a half hours of retries produced
  no signal anyone would see.

### Files Modified
- `processors/audio/transcriber.py` - `PermanentTranscriptionError`, status and utterance
  checks, `Audio/Failed`, error registry reporting

### Verification
- Against the file that was stuck: reason logged, file parked, error in the inbox, and a
  second pass does not re-queue it.
- A healthy memo transcribes unchanged, with tags and title intact.
- Confirmed in production after restarting the service: Incoming cleared, the file moved
  to `Audio/Failed`, and the inbox now names it with AssemblyAI's own message.

---

## 2026-08-25: Live Dictation to the Clipboard

### Problem
Wanted a third capture action: speak, watch the text appear, edit it, paste it
somewhere. Not a pipeline capture at all — a dictation tool that happens to live in the
same panel.

### Investigation
The installed SDK (0.48.3) exposes both the legacy realtime API (`RealtimeTranscriber`)
and Universal-Streaming under `assemblyai.streaming.v3`. The v3 API is the current one, so
that is what this uses.

Tested by streaming an existing memo through the API at real-time pace rather than by
talking at it — the same recording that had just gone through the pipeline. Text arrived
1.3s in and the turns assembled into exactly the right sentence, which validated auth,
protocol and latency before any UI existed.

### Solution
`quickcapture/livetranscript.py` plus a `transcript` panel state with an `NSTextView`.
ffmpeg produces 16 kHz mono PCM on stdout, a worker thread feeds it to the streaming
client, and turn events are folded into a running transcript that the panel renders live.

`⏎` stops and copies; the box then becomes editable, and `esc` re-copies (edits included)
before closing, so the clipboard always matches what was last on screen.

### Key Design Decisions
- **Turn events are revisions, not appends.** Each carries a `turn_order`, and successive
  events restate that turn as it is refined. `TranscriptBuffer` therefore keeps the latest
  text *per turn* and joins in order. A formatted revision is never replaced by an
  unformatted one, which can arrive late and undo the punctuation.
- **Read-only while listening, editable after.** Appending into a box the user is editing
  would fight their caret. The transition is the one point where the panel is rebuilt.
- **The key monitor must get out of the way.** The panel swallows all keystrokes while it
  is up, which would have made the text box untypable. It now passes everything except
  Escape through once the transcript is editable — `⌘C` included.
- **No auto-dismiss for this state.** Every other panel state closes when it loses focus;
  this one must not, or clicking away discards text the user may have edited.
- **ffmpeg again, rather than a second audio dependency.** Raw PCM on stdout is all the
  streaming client wants, and ffmpeg is already required for recording.

### Key Learnings
- **A fake ffmpeg is a clean seam for testing audio code.** Passing a wrapper script as
  the `ffmpeg` path — one that ignores the avfoundation arguments and streams a file with
  `-re` instead — exercised the entire pipeline end to end with real speech, with no
  test-only branches in the production path.
- **The SDK logs `Unsupported event type: SpeechStarted` once per utterance**
  (`assemblyai.streaming.v3.client`, a `logger.warning`). Silenced at that logger, or it
  would bury the real lines in a long dictation.

### Files Created
- `quickcapture/livetranscript.py` - streaming client, `TranscriptBuffer`
- `quickcapture/actions/live_transcript.py` - the `D` action

### Files Modified
- `quickcapture/panel.py` - transcript state, variable panel width, `wants_raw_keys`
- `quickcapture/app.py` - dictation flow, clipboard, key routing
- `quickcapture/actions/__init__.py` - `start_live_transcript` on the context protocol
- `tests/test_quickcapture.py` - 6 buffer tests
- `README.md`

### Verification
- 33 tests pass in the module's suite.
- End to end against a real recording: text from 1.3s, final transcript exact.
- Clipboard and text-view round-trips asserted; both transcript states rendered and
  reviewed.

---

## 2026-08-25: Quick Capture — a Hotkey Panel as a Pipeline Entry Point

### Problem
Dictating a todo meant recording it in some other app, finding the file, renaming it and
moving it into `Audio/Incoming`. Enough friction that the todo memo path went largely
unused despite the whole downstream pipeline already working.

### Investigation
The entry point turned out to already exist. Two properties of the pipeline make a capture
tool almost trivial:

1. `#tags` in a filename are extracted into `source_tags`
   (`processors/audio/transcriber.py`) and the classifier forces the category from them
   (`processors/notes/transcript_classifier.py`), so a memo can skip AI classification.
2. The scheduler polls every 30s, so pickup latency is irrelevant next to the AssemblyAI
   round trip.

So nothing in the pipeline needed changing — only something to put a correctly named file
in the folder. Two approaches were tried and abandoned first:

- **A shell script bound to a hotkey.** Worked from a terminal, but macOS Shortcuts (the
  only hotkey mechanism available without installing anything) runs "Run Shell Script" in a
  sandbox with no microphone access, and with `$USER` unset.
- **Shortcuts' own Record Audio action.** Viable — the action exists on macOS and outputs
  M4A — but the panel is a popup you must click Stop in, and Shortcuts cannot be authored
  programmatically, so the whole setup would have been manual and unversioned.

### Solution
`quickcapture/`, a separate process in this repo. A global hotkey (⌃⌥Space) shows a panel
listing capture actions; each runs from its shown key or a click. Recording writes an M4A
into `Audio/Incoming` named so the tag forces the category.

Verified end to end: hotkey → speech → transcript with `category: todo` (forced, not
guessed) → Todoist, in about two minutes, and the Todoist stage correctly recognised the
task as a restatement of an existing one rather than duplicating it.

### Key Design Decisions
- **Carbon `RegisterEventHotKey`, not `NSEvent` global monitors.** NSEvent monitors — and
  everything built on them, `pynput` included — need Accessibility permission, which never
  prompts usably for a launchd-started process. `RegisterEventHotKey` needs no permission
  at all; it is what the OS uses for its own shortcuts. Called through `ctypes`.
- **Its own process, not part of `main.py`.** A Cocoa run loop wants the main thread and
  the service is asyncio. Coupling is one file written into `Audio/Incoming`, so a UI fault
  cannot take processing down.
- **Actions auto-discovered from `quickcapture/actions/`.** Adding a capability is one
  file; the panel derives its rows, key hints and click handlers from the registry.
- **ffmpeg records from `:default`**, which follows the system input device, so headsets
  work with no configuration. Naming a device would have been actively wrong here: device
  index 0 on this machine is BlackHole, a loopback that records silence.
- **Memos land as a dotfile and are then renamed.** The transcriber skips dotfiles, so it
  cannot pick up a half-copied file — and this is a cross-filesystem copy into Google
  Drive, so the write is not atomic.
- **Several ways out of every panel state**, after a prototype left an unclosable
  borderless window on screen (see below): the hotkey toggles, Escape cancels, rows are
  clickable, and losing focus dismisses the menu.
- **A flock single-instance guard.** Two instances both register the hotkey and only one
  receives the keypress, which is indistinguishable from the app being broken.

### Key Learnings
- **`NSApp.stop_()` does nothing until the run loop handles an *event*, and a firing
  `NSTimer` is not one.** The app hung instead of quitting — and because the SIGTERM
  handler routed through the same path, the process also survived `pkill`, holding the
  global hotkey. Fixed by posting an application-defined event after `stop_()`, plus a
  hard-exit fallback so no future wedge can produce an unkillable process.
- **`pgrep -f "python -m quickcapture"` matches nothing**: the process is
  `.../Python.app/Contents/MacOS/Python`, capital P. This produced a false all-clear that
  hid three lingering instances and delayed finding the bug above. Case-sensitive process
  checks are a trap when the interpreter is a framework build.
- **A borderless `NSPanel` cannot become key window** unless `canBecomeKeyWindow` is
  overridden, and `addLocalMonitorForEventsMatchingMask` only delivers while the app is
  active — which together are exactly how a panel ends up on screen ignoring Escape.
- **The hyphen after the date in a filename is load-bearing.** `2026-08-25 16-52-01 #todo`
  silently loses its tag and gets AI-classified; `2026-08-25-Todo 16-52-01 #todo` does not.
  `tests/test_quickcapture.py` mirrors the transcriber's parsing so a change here fails
  loudly.
- **TCC and the window server both work for a launchd agent.** Tested before committing to
  the setup: a launchd-spawned process captured room audio at −70.5 dB (against −91 dB for
  digital silence, the tell for a silently denied microphone) and drew its panel.

### Files Created
- `quickcapture/hotkey.py` - Carbon hotkey wrapper, combo parsing and display formatting
- `quickcapture/recorder.py` - ffmpeg capture, the filename contract, delivery to Incoming
- `quickcapture/panel.py` - the popup and its menu/recording/message states
- `quickcapture/app.py` - hotkey, panel and recorder wiring; lifecycle
- `quickcapture/actions/{record_todo,record_idea}.py` - the two shipped actions
- `com.maximefournes.noteflow.quickcapture.plist` - launchd agent
- `tests/test_quickcapture.py` - 27 tests

### Files Modified
- `requirements.txt` - `pyobjc-framework-Cocoa`, macOS only
- `README.md`

### Files Deleted
- `scripts/record_memo.sh` - the abandoned shell-script approach

### Verification
- 224 tests pass (27 new).
- Idle cost measured over a 60s window: ~10ms CPU per minute, ~28-37MB resident, flat.
- Lifecycle: clean exit, SIGTERM honoured, `KeepAlive` restart confirmed by `kill -9`,
  duplicate instance refused.

---

## 2026-08-01: Extracting Commitments from Idea Notes

### Problem
Todos were being extracted from meetings and `todo` memos, but not from `idea` notes. The
question was whether they should be — the classifier defines `idea` as "a monologue about
new ideas, projects, or creative thoughts", explicitly the *non*-actionable category, and
there are 148 of them against 30 todo memos.

### Investigation
Rather than reason about it, the existing memo extractor was run over the 8 most recent
idea notes with no writes, to see what would actually land:

| note | proposed |
|------|----------|
| Peaceful AI Safety Advocacy | 0 |
| Shaping the AI Safety Movement | 0 |
| Strength Without Breaking | 0 |
| Le temple du progrès | 0 |
| The Russian Doll Reality | 0 |
| Pause AI Article Brainstorming | 2 (1 a duplicate of an open task) |
| driving | 1 |
| **matilda-rui** | **4** (1 a duplicate) |

The prediction going in — that idea notes would flood the inflow — was **wrong**. Five of
eight produced nothing; the extractor stays quiet on reflective notes.

The case for the stage rests on `2026-04-20-matilda-rui.md`, which is classified `idea`
but is plainly a working session: review Ben's Germany application, work on the UK funding
application, review Matilda's SFF application, discuss rebranding. Real commitments that
were going nowhere. The classifier calls anything monologue-shaped an `idea`, so 1:1s and
thinking-aloud working sessions land there next to philosophy — and only the philosophy is
genuinely task-free.

### Solution
`IdeaTaskProcessor`, a third `TodoistTaskSync` subclass, on `category: idea`.

The prompt differs from the memo one in two ways that matter:

1. **An empty result is framed as the normal outcome**, with an explicit bar for what
   counts: a decision to do a specific concrete thing. Reasoning through whether to do
   something is not deciding to do it; content being drafted inside the note is the note's
   subject, not a todo.
2. **Filing biases hard to the Inbox.** A rambling note is much weaker evidence of where a
   task belongs than a meeting or a dictated todo, so `project` defaults to null and is
   only chosen for concrete professional work that unambiguously belongs to one. This was
   the user's call: "most of them should land in the inbox, but some of them will
   correspond to pause ai work and projects".

### Key Design Decisions
- **A new stage name means the gate is the only thing holding back 148 notes.** Unlike the
  todo memos, which kept `todos_extracted` and were therefore already all marked done,
  `idea_tasks_synced` is new. `START_DATE = 2026-07-31` is load-bearing here, not just
  belt-and-braces.
- **Its own provenance label**, `from-idea-note`, so the lowest-confidence source can be
  reviewed and bulk-cleaned separately from the other two.
- **A larger transcript cap** (20000 vs 8000 chars): idea notes ramble, and one recent
  note runs to 25 KB.
- **Hangs off `speakers_identified`**, not `ideas_extracted`, so it does not couple to
  IdeaProcessor. The note body does not change after speaker identification.

### Key Learnings
- **Test the hypothesis against the real pipeline before designing around it.** The
  volume argument against this stage was intuitive, plausible, and wrong. Eight AI calls
  settled what no amount of reading the classifier prompt would have.
- **A classifier boundary is not a semantic one.** "Idea" here means "monologue", not
  "not actionable" — which is exactly why the actionable content in those notes was
  invisible.

### Files Created
- `processors/notes/idea_tasks.py` - `IdeaTaskProcessor`
- `prompts/idea_todoist_tasks.md` - high-bar extraction, Inbox-biased filing
- `tests/test_idea_tasks.py` - 12 tests

### Files Modified
- `config/user_config.py` - `TODOIST_LABEL_FROM_IDEA_NOTE`, added to the provenance list
- `main.py` - registered the processor
- `README.md`

---

## 2026-07-31: Todoist Sync for Meeting Action Items and Todo Memos

### Problem
Two kinds of commitment were being captured but never reaching the list actually worked
from:

1. **Meeting action items** lived only in the `## Action Items` section of a summary, in
   the transcript and the monthly index. Acting on them meant re-reading meeting notes.
2. **Dictated todo memos** (`category: todo`) were appended to an Obsidian
   `Todo Directory.md` note that was never opened.

A survey of July 2026 showed the scale and the main hazard: 49 Maxime-owned action items
across 22 meetings, but with heavy restatement. "Brief the national chapter leads on the
Pause AI US situation" appeared in 4 separate meetings (07-16, 07-20, and both 07-22
meetings); "Send the resignation letter to Holly Elmore" in 3; "Send Gabriel Alfour
recommendations of aligned advocacy organisations" in 3. A naive sync would have created
several copies of each single commitment.

### Solution

**Source of truth: the validated summary, not the raw transcript.** The action items are
read from the summary callout that `MeetingSummaryGenerator` writes after the user checks
"Finished" in its Obsidian form. That form is already a human review gate — the user can
edit or delete items before validating — so the Todoist write needs no second
confirmation.

**Pre-fetched account state instead of tool-calling.** One HTTP round fetches projects,
sections, labels and open tasks, all injected into the prompt. `ai_core` supports tools,
but the catalogs are small and static, so a prefetch is cheaper, deterministic, and has
no loop failure modes. It also supplies duplicate detection for free.

**One AI call per note** decides ownership (meetings only), wording, description, due
date, urgency, project, section, labels, and whether each item duplicates an open task.

**Shared base class.** `todoist_base.TodoistTaskSync` holds everything both stages need;
subclasses supply only `should_process()` and a `_source_material()` hook returning the
text to triage plus its prompt fields.

### Key Design Decisions

- **Restatements update, they don't duplicate.** When the model marks `duplicate_of`, the
  existing open task is updated — due date refreshed, a "Restated in ..." note and
  Obsidian link appended to the description rather than replacing it (the description may
  have been hand-edited). This is the single most important behaviour given the
  restatement rate above.
- **`source_line` as an anti-hallucination check.** Every returned task must quote its
  source verbatim — a bullet line for a summary, a phrase from the body for a memo — or it
  is dropped and logged. A task the model invented cannot quote input that never existed.
- **Whitelist everything the model names.** Labels must already exist; projects and
  sections must exist, and a section must belong to the chosen project. Anything
  unresolved falls back to the Inbox rather than being filed at a guess — misfiling is
  worse than leaving a task to triage.
- **The AI picks the project, not config.** Projects and sections come from whatever is in
  the account at that moment, so a project added later is picked up with no code change.
  This was confirmed live: a "Pause IA (France)" project created mid-session was chosen
  correctly on the next run.
- **Deadlines anchor to the note's date, not today.** "by next week" in a 2026-07-27
  meeting means the Friday after that meeting. A resulting past date is pulled forward to
  today with the original kept in the description — an item that lands already overdue
  reads as a data error rather than as work.
- **Provenance labels stamp origin, not mentions.** `from-meeting` / `from-voice-memo` are
  applied on creation only. A task restated later keeps its original provenance, which
  also keeps the label honest on the user's own manual tasks that the sync merely updates.
  Named after the artifact rather than the medium, since meeting transcripts are dictated
  audio too — "from-audio-note" would not have distinguished them.
- **`START_DATE` gates eligibility.** 416 transcripts already carried
  `meeting_summarized`; without the gate the new stage would have fired on all of them.
  `force_todoist_sync` in `source_tags` overrides it.
- **The todo stage kept its old `todos_extracted` stage name.** All 29 existing memos
  already carried it, so switching the destination backfilled nothing.
- **Partial failures record what succeeded, then raise.** The stage is not marked done, so
  it retries; duplicate detection stops the retry from re-creating what already landed.

### Key Learnings

- **Survey the real data before designing.** The restatement rate was invisible from the
  code and was the thing that most shaped the design. Reading two weeks of actual
  summaries was worth more than any amount of reasoning about the schema.
- **The live account contradicts assumptions.** Todoist's "Getting Started 👋" onboarding
  project was being offered as a filing destination and its 16 tutorial tasks were
  drowning the duplicate-detection context; hence `TODOIST_IGNORED_PROJECTS`.
- **A label whose meaning depends on a human must be unusable by the AI.** The user had
  added a `human-approved` label to mark reviewed tasks. Nothing stopped the model
  applying it, which would have made the entire review step meaningless. Hence
  `TODOIST_RESERVED_LABELS`.
- **Per-stage exclusion lists leak.** Filtering only *this* stage's provenance label from
  the offered list let the meeting stage apply `from-voice-memo`. Reserved labels have to
  be a global set.
- **The Todoist API v1 spec is fetchable even when the docs page isn't.** The rendered
  reference is JS-heavy and unreadable to a fetcher, but
  `https://developer.todoist.com/openapi.json` gives exact request/response shapes.

### Files Created
- `integrations/todoist_integration.py` - API v1 client (cursor pagination, retries on
  429/5xx only)
- `processors/notes/todoist_base.py` - `TodoistTaskSync`, shared by both stages
- `processors/notes/todoist_sync.py` - `TodoistSyncProcessor`, meeting action items
- `prompts/meeting_todoist_tasks.md` - triage prompt, includes ownership rules
- `prompts/transcript_todoist_tasks.md` - memo prompt, includes splitting rules
- `tests/test_todoist_sync.py`, extended `tests/test_todo.py` - 49 tests

### Files Modified
- `processors/notes/todo.py` - rewritten to push to Todoist instead of `Todo Directory.md`
- `config/user_config.py` - label and ignored-project settings
- `config/secrets.py`, `.env.example` - `TODOIST_API_TOKEN`
- `config/paths.py` - noted `todo_directory` is now historical
- `main.py` - registered `TodoistSyncProcessor`, dropped `TodoProcessor`'s `directory_file`
- `.gitignore` - widened `.env` to `.env.*` (backups hold live secrets too)
- `README.md`

### Files Deleted
- `prompts/extract_todos.md` - dead with the code that used it

### Verification
Backfilled 10 meetings from 2026-07-24 against the live account: **10 tasks created, 4
existing tasks updated** rather than duplicated — including four of the user's own
manually-written tasks ("Find orgs for Gabe", "Chase Rob Wiblin", "Produce impact report
for Gabe", "Sort out legal things for CRM"). One task created early in the run was matched
and updated by a later meeting in the same run. Date clamping fired on the two 2026-07-27
deadlines.

The memo stage then fired unattended in production on `2026-07-31-Matildas July Payment`,
splitting it into the personal expense and the PauseAI salary as two separate tasks.

### Open Question
When a meeting restates a commitment with an *earlier* deadline than one the user set by
hand, the meeting currently wins ("Chase Rob Wiblin" moved 2026-08-07 → 2026-08-03). The
user confirmed this is desired; the alternative is to only ever extend a deadline.

---

## 2026-07-31: Test Runs Polluting the Service Log

### Problem
`logs/noteflow.log` is a single shared file, and `setup_logger()` attaches a
`RotatingFileHandler` to it at import time. Running the test suite therefore appended to
the same log the live service writes to. Fixture data then read as real activity — fake
Todoist ids like `new-1` and `task-42` interleaved with genuine task ids — which made the
log actively misleading when debugging the Todoist work.

### Root Cause
Handlers are built once, lazily, by `_get_shared_handlers()`, and the file handler was
unconditional. `LOG_FILE` is resolved relative to `config/logging_config.py`, so a run
from a git worktree writes to *that* worktree's `logs/`, which is also why out-of-band
script runs seemed to log nowhere.

### Solution
The file handler is skipped when `NOTEFLOW_LOG_TO_FILE=0`. `tests/conftest.py` sets it at
module top level, before any import can reach `logging_config` — a fixture would run too
late, since the handlers are already built by then. With no file handler, the existing
stdout fallback takes over, and pytest captures it.

### Key Learnings
- **Lazily-built module state constrains where you can configure it.** The env var had to
  be set at conftest import time, not in a fixture.
- **Silence is not proof.** The first attempt appeared to work only because the merge had
  not yet run; verifying meant comparing line counts across a full suite run.

### Files Created
- `tests/test_logging_config.py` - asserts the suite itself has no file handler attached,
  so this cannot silently regress

### Files Modified
- `config/logging_config.py` - `LOG_TO_FILE_ENV_VAR` gate
- `tests/conftest.py` - sets the var before other imports
- `README.md`

### Verification
A full suite run took the worktree log from 568 lines to 568 lines, and the service log on
`main` from 81724 to 81724.

---

## 2026-01-19: Email Digest Error Handling Fixes

### Problem
Email digest processor had two critical issues:
1. **Broken pipe errors** from Gmail API were caught but not re-raised, causing silent failures that appeared as "no emails found"
2. **State marked as completed** even when email fetching failed, because the error path fell through to the "no emails" case which updated state

Example error logs:
```
ERROR - Error fetching emails with query 'after:1768608107 in:inbox': [Errno 32] Broken pipe
ERROR - Error fetching emails with query 'after:1768608107 in:sent': [Errno 32] Broken pipe
```

The processor would then update state and skip the day's emails permanently.

### Root Cause
**Issue 1**: In `GmailUtils.get_emails_since()`, exceptions were caught and logged but not re-raised:
```python
except Exception as e:
    logger.error(...)
    # No raise! Execution continues, returns []
```

**Issue 2**: With silent failures returning `[]`, the calling code interpreted this as "successfully fetched 0 emails" and updated state.

**Issue 3**: Broken pipe errors occur when the Gmail API connection becomes stale between runs (credential refresh issues, network timeouts).

### Solution

**1. Added retry logic with connection reset** (`gmail_utils.py`):
- New `_handle_broken_pipe()` method detects broken pipe errors and resets `self.service = None`
- `get_emails_since()` wraps API calls in retry loop (max 2 attempts)
- On broken pipe, gets fresh service connection and retries
- All exceptions now properly re-raised after logging

**2. Fixed error propagation** (`email_digest.py`):
- Added clarifying comments showing state only updates in success paths
- With re-raised exceptions, failed fetches now trigger exception handler where state is NOT updated
- Failed runs will retry on next scheduled execution

### Key Learnings
- **Silent error handling is dangerous**: Always re-raise after logging unless you have a specific recovery strategy
- **Distinguish "no results" from "failure to fetch"**: Empty results can be valid, but shouldn't be returned on errors
- **Persistent connections need refresh logic**: Long-lived API service objects can become stale

### Files Modified
- `integrations/gmail_utils.py` - Added `_handle_broken_pipe()`, retry logic, error re-raising
- `processors/notes/email_digest.py` - Added clarifying comments about state update logic

### Verification
All 17 existing tests passed:
```
tests/test_email_digest.py::TestGmailUtils::* - 7/7 passed
tests/test_email_digest.py::TestEmailDigestProcessor::* - 6/6 passed  
tests/test_email_digest.py::TestEmailDigestProcessorAsync::* - 4/4 passed
```

---

## 2026-01-13: Entity Resolution Bug Fixes

### Problem
Entity resolution for email digests failed silently overnight:
1. **Wrong AI model**: Hardcoded `opus4.5` instead of using `tiny_ai_model` (`gemini3.0flash`) from base class
2. **Silent failure on JSON parse errors**: When AI response was truncated, code returned empty list instead of raising an error, causing stage to be marked complete with 0 entities

### Root Cause
Large email digest (33 emails, 25 threads) caused AI to generate 86+ entities, hitting token limits. The JSON response was truncated mid-string (`"[[EU` instead of `"[[EU AI Act]]"`), causing parse failure.

### Solution
1. Removed custom `self.entity_model = AI("opus4.5")` - now uses inherited `self.tiny_ai_model` from base class
2. Fixed duplicate `super().__init__()` call
3. Changed `return []` to `raise EntityResolutionError(...)` on JSON parse failure

### Key Learning
- Always use centralized AI model config (`services_config.py`) via base class, never hardcode model names in processors
- The old DEVLOG entry mentioning Opus for entity resolution was outdated - Flash models work fine for this use case

### Files Modified
- `processors/notes/entity_resolver.py` - Model fix, error handling fix

---

## 2026-01-12: Discord Notification Consolidation

### Problem
Multiple processors (`SpeakerIdentifier`, `EntityResolver`, `MeetingSummaryGenerator`) each sent individual Discord notifications when creating validation forms. This caused notification spam when multiple processors triggered for the same file, and scattered Discord logic across the codebase.

### Solution
Consolidated all Discord notifications into `InboxGenerator`:
- Removed `discord_io` parameter from all three processors
- `InboxGenerator` now tracks pending items across runs using in-memory state
- Sends **one consolidated notification** when new pending items are detected
- Batches multiple files into a single message (up to 5 shown, rest summarized)

### Key Design Decisions
- **State tracking in memory**: Uses `_known_pending_items` dict to compare current vs previous scan
- **No persistent state file**: State resets on service restart (acceptable tradeoff for simplicity)
- **Error notifications removed**: The inbox markdown file already shows ⚠️ status for errors

### Notification Format
Single file:
```
📝 **NoteFlow: Action Required**
File: `meeting.md`
Pending: Speaker ID
```

Multiple files:
```
📝 **NoteFlow: 3 files need your attention**
• `file1.md` — Speaker ID
• `file2.md` — Entity Resolution ⚠️
• `file3.md` — Meeting Summary
```

### Files Modified
- `processors/notes/speaker_identifier.py` - Removed Discord logic
- `processors/notes/entity_resolver.py` - Removed Discord logic
- `processors/notes/meeting_summary_generator.py` - Removed Discord logic
- `processors/notes/inbox_generator.py` - Added Discord notification with state tracking
- `main.py` - Updated processor instantiations
- `tests/test_*.py` - Updated fixtures for new API

---

## 2025-12-31: Email Interaction Logging & Digest Fixes

### Features Added

**1. Email Interaction Logging**
Extended `InteractionLogger` to handle email digests:
- Uses `email_participant` and `email_mention` categories
- Batched AI calls (2 total per digest): one for participants, one for mentions
- Prompts emphasize NEW messages only (not quoted thread history)
- Uses `tiny_ai_model` for cost efficiency

**2. Quote Stripping in Email Digests**
Added `_strip_quoted_content()` to `EmailDigestProcessor`:
- Detects `On X wrote:` patterns and cuts content after
- Removes `>` quoted lines
- Dramatically reduces digest file sizes (2-email thread: 2800→~200 lines)

**3. Day Completion Logic**
Fixed critical bug where same-day emails were lost:
- **Problem**: If NoteFlow ran in morning, afternoon emails dated same day were skipped (file existed)
- **Solution**: Only process completed days - today's emails deferred to next run
- Log: `"Deferring X emails from today (YYYY-MM-DD) to next run"`

### Bug Fixes

**1. Async AI Calls Blocking Event Loop**
- Wrapped all AI calls with `asyncio.to_thread()` to prevent Discord heartbeat timeouts
- Fixed 4 occurrences of `response` vs `response_text` variable naming after refactor

**2. JSON Template Escaping**
- Escaped `{}` in prompt files to `{{}}` for Python `.format()` compatibility

### Files Created
- `prompts/email_participant_log_batch.md` - Batch prompt for correspondents
- `prompts/email_mention_log.md` - Batch prompt for mentioned people

### Files Modified
- `processors/notes/interaction_logger.py` - Email support, async AI calls
- `processors/notes/email_digest.py` - Quote stripping, day completion logic
- `main.py` - Added email InteractionLogger instance

---


## 2025-12-28: Email Summary Generator & Entity Resolution for Emails

### Problem
Email digests were being created but had no structured summaries or monthly index like meetings. Entity resolution also only worked for meeting transcripts, not email digests.

### Solution

**1. EmailSummaryGenerator Processor**
New processor that auto-generates summaries (no user validation form) and maintains monthly index:
- AI-powered summarization proportional to email volume
- Extracts participants (From/To wikilinks) and mentioned entities
- Creates monthly index files (`YYYY-MM Email Index.md`)
- Uses H2 headings only (no H1) for cleaner integration

**2. EntityResolver for Emails**
Extended EntityResolver to process email digests:
- Added `category: 'email'` acceptance in `should_process()`
- Set instance-level `required_stage = "email_digest_created"` (vs class default `speaker_identified`)
- EmailDigestProcessor now adds `email_digest_created` to processing_stages
- Base class now checks instance attributes before class attributes for `required_stage`

**3. InboxGenerator Multi-Directory Support**
Extended to scan multiple directories:
- New `scan_dirs` parameter (list of paths)
- Now scans both Transcriptions and Email Digests for pending forms

### Key Learnings

**1. Instance vs Class Attributes for Flexibility**
- Changed base class to check `getattr(self, 'required_stage', None)` before `self.__class__.required_stage`
- Enables per-instance configuration without subclassing

**2. Index Parsing with Mixed H1 Headers**
- Original regex `^# ` split on ALL H1 headers, breaking when AI generated `# Email Digest` in summaries
- Fixed: Split only on date-pattern headers `^# (\d{4}-\d{2}-\d{2})\s*-\s*`
- Captures groups allow cleaner parsing of date and title

**3. Scheduler Job ID Conflicts**
- Two EntityResolver instances had same `stage_name`, causing `ConflictingIdError`
- Solution: Use dict key (e.g., `_entity_resolver_emails`) for underscore-prefixed processors

### Files Created
- `processors/notes/email_summary_generator.py` - Main processor (396 lines)
- `prompts/email_summary.md` - AI prompt with H2-only instruction
- `tests/test_email_summary_generator.py` - 17 unit tests

### Files Modified
- `processors/notes/entity_resolver.py` - Accept email category
- `processors/notes/email_digest.py` - Add `email_digest_created` stage
- `processors/notes/inbox_generator.py` - Multi-directory support
- `processors/notes/base.py` - Instance attribute check for required_stage
- `main.py` - Add EmailSummaryGenerator, configure email EntityResolver
- `tests/test_email_digest.py` - Update for tuple returns

---

## 2025-12-28: Email Digest Processor

### Problem
Need to capture important daily emails for later processing (entity resolution, interaction logging) without flooding digests with marketing/automated content.

### Solution
New `EmailDigestProcessor` that:
1. Fetches all emails (sent + received) since last run via Gmail API
2. Pre-filters: skips Gmail categories (Promotions, Social, Updates, Forums) + automated email detection
3. AI scores remaining emails 1-10 for importance, includes only ≥5
4. Creates daily digest files with embedded thread context (last 10 messages)

### Key Design Decisions
- **Self-contained files**: Each daily digest embeds thread context (vs. separate thread index) for simpler downstream processing
- **State-based scheduling**: Uses interval scheduler but skips if already run today, handles multi-day catchup
- **Reuses OAuth**: Leverages existing `token.pickle` from Google Docs integration
- **Two-stage filtering**: Pre-filter (fast, rule-based) + AI scoring (accurate, expensive)

### Files Created
- `integrations/gmail_utils.py` - Gmail API wrapper
- `processors/notes/email_digest.py` - Main processor
- `prompts/email_importance.md` - AI importance scoring prompt
- `tests/test_email_digest.py` - 17 unit tests

---

## 2025-12-27: Meeting Summary Generator

### Problem
After meetings are transcribed, speakers identified, and entities resolved, there was no automated way to generate and validate structured summaries or maintain a searchable index.

### Solution
New `MeetingSummaryGenerator` processor with 3-stage workflow:
1. **AI Generation**: Uses tiny model with rich context (transcript + frontmatter, monthly index, attendee People notes)
2. **User Validation**: Obsidian inline form for review/editing
3. **Processing**: Appends validated summary to dated monthly index (e.g., `2025-12 Meetings.md`)

### Key Design Decisions
- **Fallback for sparse indexes**: When current month has <100 lines, also includes previous month's content
- **Dated index files**: `YYYY-MM Meetings.md` format instead of single perpetual file
- **No checkbox in action items**: Action items use `@[[Person]] Task` format (not for ticking)
- **Summary stays in note body**: Uses callout format like EntityResolver, not frontmatter

### Pipeline Impact
- Runs after EntityResolver, before InteractionLogger
- Updated InteractionLogger's `required_stage` to chain properly

### Files Created
- `prompts/meeting_summary_ai.md` - Rich context prompt
- `processors/notes/meeting_summary_generator.py` - Multi-substage processor
- `tests/test_meeting_summary_generator.py` - 11 unit tests

---


## 2025-12-27: Mention Logging Enhancement

### Problem
InteractionLogger only logged people who participated in meetings (speakers). People who were *mentioned* in discussions got no record.

### Solution
Extended InteractionLogger to also log mentions:
- New `category: mention` vs existing `category: meeting`
- **Batch processing**: Single AI call for all mentions (returns JSON), not per-person
- Captures both "why mentioned" and "information learned about this person"
- Sources mentions from `resolved_entities` (Entity Resolution output)
- Filters out speakers to avoid duplicate logs

### Key Learnings
- Entity Resolution data (`resolved_entities`) can be reused for downstream features
- Separating `logged_interactions` and `logged_mentions` in frontmatter allows independent progress tracking
- Batch JSON prompts are far more efficient than per-item calls

### Files Changed
- `prompts/mention_log.md` - New lightweight prompt
- `processors/notes/interaction_logger.py` - Added mention processing loop

---

## 2025-12-27: Entity Resolution Implementation

### Problem
Needed to detect and resolve named entities (people, organizations) in transcripts to Obsidian wikilinks.

### Key Learnings

**1. Gemini 3.0 Flash "Thought Tokens"**
- Gemini 3 Flash uses hidden "thought tokens" for internal reasoning that count toward output limits
- Even short JSON outputs can hit `MAX_TOKENS` if the model is "thinking" heavily
- Solution: Either use a very high `max_tokens` (65k) or switch to a model without this behavior (e.g., Opus)

**2. Safe Text Replacement for Wikilinks**
- Naive iterative `re.sub` can corrupt already-replaced text (e.g., "Irina" inside `[[Irina Tavera]]`)
- Solution: Single-pass regex with callback:
  ```python
  # Pattern matches existing wikilinks (to skip) OR target terms (to replace)
  pattern = r"(\[\[.*?\]\])|(\b(?:Term1|Term2)\b)"
  
  def replace_callback(match):
      if match.group(1):  # Existing wikilink - skip
          return match.group(0)
      return replacements.get(match.group(2), match.group(0))
  ```
- Also sort replacement keys by length (descending) to handle substrings correctly

**3. Multi-Stage Processor Pattern**
- For human-in-the-loop workflows, use frontmatter flags (e.g., `entity_resolution_pending: true`)
- Raise `ResultsNotReadyError` after form creation to prevent base class from marking stage complete
- On next run, check the flag and process user input if "Finished" checkbox is checked

**4. AI Model Selection**
- Flash models: Fast, cheap, good for simple extraction
- Opus/Claude: Better reasoning, more reliable JSON, worth the cost for complex tasks
- Final choice for entity resolution: `opus4.5`

### Files Created
- `processors/notes/entity_resolver.py` - Main processor
- `prompts/detect_entities.md` - AI prompt for entity detection
- `tests/test_entity_resolver.py` - Unit tests

---

## Template for New Entries

```markdown
## YYYY-MM-DD: Feature/Fix Title

### Problem
Brief description of what needed to be solved.

### Key Learnings
1. **Topic**: What was learned
2. **Topic**: What was learned

### Files Changed
- `path/to/file.py` - Description
```
