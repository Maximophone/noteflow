# NoteFlow

A document processing pipeline for audio transcription and note management.

## Features

### Audio Processing
- **Video to Audio Extraction** - Extracts audio from video files using FFmpeg
- **Audio Transcription** - Transcribes audio files using AssemblyAI with speaker diarization
- **Title Generation** - AI-generated titles for transcripts based on content
- **Quick Capture** - A global hotkey (⌃⌥Space) pops up a panel to dictate a todo or an idea straight into the pipeline, no files to move by hand
- **Live Dictation** - The same panel can transcribe as you speak and put the text on the clipboard, editable before you paste it

### Note Processing Pipeline
- **Transcript Classification** - Automatically categorizes transcripts (meeting, diary, idea, meditation, todo)
- **Speaker Identification** - AI-assisted speaker identification with inline Obsidian validation forms
- **Entity Resolution** - AI detection and resolution of named entities (people, orgs) to Obsidian wikilinks, with calibrated confidence so only uncertain ones need review
- **Interaction Logging** - Generates meeting notes for participants and brief context logs for mentioned people
- **Todoist Sync** (currently switched off) - Turns meeting action items, dictated todo memos and commitments buried in idea notes into Todoist tasks, with AI-chosen project, section, due date, urgency and labels

### Note Processors
| Processor | Description |
|-----------|-------------|
| `TranscriptClassifier` | Classifies transcripts into categories |
| `SpeakerIdentifier` | Identifies speakers using AI + inline Obsidian validation |
| `EntityResolver` | Resolves named entities to wikilinks using AI + inline Obsidian validation |
| `MeditationProcessor` | Processes meditation transcripts |
| `DiaryProcessor` | Formats diary entries |
| `IdeaProcessor` | Extracts and logs ideas to a directory |
| `IdeaCleanupProcessor` | Cleans up idea notes |
| `IdeaTaskProcessor` | Pulls commitments out of idea notes into Todoist (biased to the Inbox) |
| `TodoProcessor` | Turns dictated todo memos into Todoist tasks |
| `MeetingSummaryGenerator` | Generates meeting summaries with user validation and monthly index |
| `TodoistSyncProcessor` | Pushes the user's meeting action items to Todoist (AI picks project, section, due date, urgency, labels) |
| `InteractionLogger` | Logs interactions per person |
| `EmailDigestProcessor` | Fetches daily important emails from Gmail with AI filtering |
| `EmailSummaryGenerator` | Generates AI summaries for email digests and maintains monthly index |
| `InboxGenerator` | Generates inbox showing files awaiting user input (multi-directory) |
| `NotionUploadProcessor` | Pushes a meeting's raw transcript to Notion, on request, shared only with the people the note names |
| `ExecutiveMeetingNotes` | Writes the executive team meeting up on its Notion page: actions per person, notes per topic, link to the transcript |

### External Content Processors
| Processor | Description |
|-----------|-------------|
| `GDocProcessor` | Syncs with Google Docs |
| `NotionProcessor` | Syncs with Notion pages |
| `CodaProcessor` | Syncs with Coda pages |
| `MarkdownloadProcessor` | Processes MarkDownload browser extension outputs |

## Installation

### Prerequisites
- Python 3.10+ (3.11+ recommended)
- FFmpeg (for video/audio processing, and for recording in Quick Capture)
- macOS, for Quick Capture only — it uses Cocoa and Carbon via PyObjC. The
  processing pipeline itself is platform-independent.

### Setup

1. Clone the repository:
```bash
git clone <repository-url>
cd noteflow
```

2. Create a virtual environment:
```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

4. Install local packages:
```bash
pip install -e /path/to/ai_engine              # ai_core package
pip install -e /path/to/notion_md_converter    # notion_markdown_converter package
```

5. Configure environment variables:
```bash
cp .env.example .env
# Edit .env with your API keys
```

### Required Environment Variables

```
ASSEMBLY_AI_KEY=your_assemblyai_key
DISCORD_BOT_TOKEN=your_discord_bot_token
GOOGLE_API_KEY=your_google_gemini_key
ANTHROPIC_API_KEY=your_anthropic_key
OPENAI_API_KEY=your_openai_key
CODA_API_KEY=your_coda_key
NOTION_TOKEN=your_notion_integration_token
TODOIST_API_TOKEN=your_todoist_token
```

### Optional Environment Variables

```
NOTEFLOW_PATH=...              # audio folders (default: Google Drive/KnowledgeBot)
OBSIDIAN_VAULT_PATH=...        # vault location
NOTEFLOW_LOG_TO_FILE=0         # log to stdout only, for tests and one-off scripts
NOTEFLOW_CAPTURE_MIC=":default"  # quick capture input; ":default" follows the system device
NOTEFLOW_FFMPEG=...            # ffmpeg path, if not on PATH
```

### Todoist Sync

> **Currently switched off.** `TODOIST_STAGES_ENABLED = False` in `main.py` keeps all
> three stages below from being scheduled, so nothing is sent to Todoist. Dictated todo
> memos are still transcribed and classified, then stop there. Before turning it back
> on, move each stage's `START_DATE` forward, or every note since then is synced.

Three stages push tasks to Todoist, sharing all their machinery via
`processors/notes/todoist_base.py`:

| Stage | Source | Ownership | Provenance label |
|-------|--------|-----------|------------------|
| `todoist_synced` (`TodoistSyncProcessor`) | `## Action Items` from a validated meeting summary | AI decides which items the user owns | `from-meeting` |
| `todos_extracted` (`TodoProcessor`) | The body of a `category: todo` voice memo | All of them — the user dictated it | `from-voice-memo` |
| `idea_tasks_synced` (`IdeaTaskProcessor`) | The body of a `category: idea` monologue | All of them — but most notes yield none | `from-idea-note` |

Idea notes are the loosest source: they are thinking out loud, and most contain no tasks
at all, so that prompt sets a high bar and treats an empty result as the normal outcome.
It exists because the classifier files anything monologue-shaped as an `idea`, so working
sessions land there alongside pure reflection. Because a rambling note is weak evidence of
where a task belongs, that stage biases hard toward the Inbox — it only picks a project
for concrete professional work that clearly belongs to one.

Adding a further source (email, say) means a new subclass with its own prompt, plus a
`from-email` constant added to `TODOIST_PROVENANCE_LABELS` in `config/user_config.py`.

For meetings, the action items come from the meeting summary, which is approved
automatically, so nothing in this path waits for the user.

- One AI call per note decides wording, due date, urgency, project, section
  and labels, using the live Todoist project/section/label lists and open tasks as context.
- Every task returned by the AI must quote its source verbatim — a summary bullet, or a
  phrase from the note body — or it is discarded. This keeps invented tasks out of Todoist.
- A commitment restated in a later note **updates the existing open task** (refreshed due
  date, appended note and link) instead of creating a duplicate. Both recurring meeting
  action items and re-dictated memos hit this often.
- The project and section are chosen from whatever exists in the account at the time, so
  projects added later need no config change. Anything that doesn't clearly fit a project —
  including personal matters — goes to the Inbox rather than being filed at a guess.
- Labels are whitelist-only: the AI can only apply labels that already exist, and never
  a reserved one — the `ai-generated` marker, any provenance label, or anything in
  `TODOIST_RESERVED_LABELS` (`human-approved` by default, since a review marker the AI
  could stamp would mean nothing).
- Each stage stamps a **provenance label** recording where the task came from:
  `from-meeting`, `from-voice-memo` or `from-idea-note`, created automatically if absent.
  It goes on at creation only — a task restated in a later note keeps its original
  provenance.
- Projects listed in `TODOIST_IGNORED_PROJECTS` are never filed into, and their tasks are
  left out of duplicate detection (Todoist's onboarding project is there by default).
- Every task carries the `TODOIST_AI_LABEL` marker label, so AI-created tasks can be
  filtered and cleaned up in bulk.
- Deadlines resolve against the note's own date, not today; a resulting past date is pulled
  forward to today, with the original kept in the description.
- Each stage's `START_DATE` gates eligibility; older notes are skipped unless tagged
  `force_todoist_sync`.
- Without `TODOIST_API_TOKEN` all three stages are inert (log a warning, process nothing).

### Pushing a Transcript to Notion

A meeting's raw transcript (not its summary) can be pushed to the **Meeting
Transcripts** database in the PauseAI Global Notion. Nothing is pushed unless the
note asks for it, in its frontmatter:

```yaml
---
notion_push: true        # a checkbox in Obsidian's property editor
notion_access:           # who besides you can open it
  - "[[Irina Tavera]]"
---
```

Access in that database is per row: whoever is in the *Participants (Can View
and Edit)* column can open the page. Getting that column wrong is the one thing
this stage must not do, so it fails closed:

- You are always on the list. Everyone else must be named in `notion_access`;
  being a speaker in the meeting grants nothing. An empty or missing list shares
  with you only.
- To share with everyone who spoke, write `notion_access: speakers` (or add
  `speakers` as one entry next to names). Speakers without a `notion_email`, such
  as outside guests, are left out rather than blocking the push, and are listed
  under `notion_not_shared_with`. This is the only way speaking grants access.
- Each name goes through its People note, which must carry a `notion_email`
  property — the address of that person's Notion account. There is no fuzzy
  matching and no fallback to their ordinary `email`. That property is the whole
  Obsidian→Notion mapping, and your own note needs it too.
- Guests work too, but the API hides them from its user list. When an address
  isn't a member's, the stage scans the people columns, authors and editors of
  every page the integration can see (cached for 15 minutes), where guest
  accounts appear with their email. A guest who shows up in none of those can't
  be found; put them in a people column once and they can be.
- If any name you listed has no note, no `notion_email`, or an address that doesn't match
  exactly one Notion user, nothing is created and the reason shows in the NoteFlow
  Inbox.
- The participant list is set when the page is created and read back right
  after; if Notion holds anything else, the page goes to the trash.

People are written in the pushed transcript as they are called, without the
bracketed qualifier their People note's title may carry: `[[Sam Hill (met at
EAG)]]` and a `Sam Hill (met at EAG):` speaker label both become `Sam Hill`.

Once pushed, the note gets `notion_transcript_url` and `notion_shared_with` (the
list actually shared with). Changing `notion_access` afterwards does nothing —
edit the column in Notion. The stage waits for `entities_resolved`, so ticking
the box early is fine.

The database must be shared with the `Noteflow` integration (the
`NOTION_TOKEN`), and that integration needs the *Read user information including
email addresses* capability.

### Meetings With a Step of Their Own

Some recurring meetings end with a step no other meeting has. Which meeting a
note is an instance of is a `meeting_series` property in its frontmatter. The
classifier sets it when the recording was named after the series
(`2026-11-30-executive-team.m4a` gives `meeting_series: executive-team`; the
names are in `MEETING_SERIES`, `config/user_config.py`), and it can be typed or
removed by hand in Obsidian. It is never guessed from what was said: these steps
publish to places other people read.

**Executive team meeting.** Once the transcript is in Notion, the meeting is
written up in its entry on the *Executive Team Meeting* page, in the layout that
page already uses: each person's actions under their name, notes by topic, and a
link to the transcript.

- It only runs after `notion_transcript_pushed`, so the `notion_push` tick is
  the go-ahead for both. No tick, no write-up.
- The entry has to exist: a heading with the meeting's date, as added before
  each meeting with the agenda. A recording named a day or two late goes to the
  latest entry of the six days before that is not written up yet. With no entry
  to write into, nothing is written and the inbox says so.
- It only adds. What people typed stays where it is and new lines go after it;
  the only things removed are placeholder bullets (exactly `X`, or empty). A
  name left with nothing but placeholders gets "No actions recorded".
- People are @mentioned through their `notion_email`, as for the transcript
  push. Someone without one is named in bold instead; nothing is blocked.
- The *Transcript:* line goes in last and marks the entry as done. An entry that
  has one, added by this stage or by hand, is never written to again.
- If a write fails partway, what was added in that run is taken back out.
- The write-up is made from the transcript and the entry's agenda only, not from
  the vault's own meeting summary, which is written with People notes and other
  meetings as context.

The note gets `executive_notes_url`. The page itself (not the *Private Meetings*
database around it) must be shared with the `Noteflow` integration.

## Usage

### Running the Service

```bash
python main.py
```

With custom log level:
```bash
python main.py --log-level DEBUG
```

### Quick Capture (macOS)

A separate little app that turns a keypress into a voice memo the pipeline
already knows how to handle. It normally runs as a launchd agent (see below);
to run it in a terminal instead:

```bash
python -m quickcapture
```

Press **⌃⌥Space** and a panel appears: `T` records a todo, `I` records an idea,
`D` dictates to the clipboard, `esc` cancels. The rows are clickable too. While
recording, `⏎` saves and `esc` discards; pressing ⌃⌥Space again also saves. The
memo lands in `Audio/Incoming` named so the transcriber picks it up and the
classifier is forced to the right category, and from there it is the normal
pipeline — transcription, then Todoist (while the
Todoist stages are off, a recorded todo stops at the transcript).

#### Dictate to clipboard (`D`)

The odd one out: it does not touch the pipeline. Audio streams to AssemblyAI's
Universal-Streaming API and the text appears in the panel as you speak. `⏎`
stops and copies it to the clipboard; the box then becomes editable, so you can
fix a name before pasting. `esc` copies whatever is in the box — edits included
— and closes, so the clipboard always matches what you last saw.

The panel deliberately stays put if you click away mid-dictation or while
editing, since closing it would throw the text away. Streaming is billed per
minute of connected session, so the session opens when you start and closes the
moment you stop.

Useful flags: `--hotkey cmd+shift+space` to rebind, `--incoming DIR` to point at
a scratch folder while testing, `--quit-after SECONDS` as a safety valve.

It runs as its own process on purpose: a Cocoa event loop wants the main
thread, and this way a GUI problem can never take the processing service down.
It talks to the pipeline only by writing a file into `Audio/Incoming`.

Adding another capture action is one file in `quickcapture/actions/` — subclass
`Action`, decorate it with `@register`, and the panel picks up the row, the key
hint and the click handler by itself.

#### Running it continuously

A launchd agent keeps it alive across logins and restarts it if it ever dies:

```bash
cp com.maximefournes.noteflow.quickcapture.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.maximefournes.noteflow.quickcapture.plist
```

Stop any manually started copy first — only one instance can own the hotkey, and
a second one exits immediately rather than fighting over it.

```bash
# Is it running?
launchctl print gui/$(id -u)/com.maximefournes.noteflow.quickcapture | grep -E "state|pid"

# Restart after changing the code
launchctl kickstart -k gui/$(id -u)/com.maximefournes.noteflow.quickcapture

# Its own log (separate from noteflow.log)
tail -f logs/quickcapture.log

# Turn it off
launchctl bootout gui/$(id -u)/com.maximefournes.noteflow.quickcapture
```

Idle cost is negligible: roughly 10ms of CPU per minute and ~37MB resident,
waking once a second to check for signals. It only does real work — an ffmpeg
process, one file write — while you are actually recording.

#### Microphone permission

The first recording triggers a microphone prompt. Because the recorder shells
out to ffmpeg, macOS attributes the request to the Python binary, so grant it
once while running from a terminal. If recordings come back empty, check
System Settings › Privacy & Security › Microphone.

### Running as a Background Service (macOS)

NoteFlow can run automatically in the background using macOS launchd. A plist file is included in the repository.

#### Installation

1. Copy the plist to LaunchAgents:
```bash
cp com.maximefournes.noteflow.plist ~/Library/LaunchAgents/
```

2. Load the service:
```bash
launchctl load ~/Library/LaunchAgents/com.maximefournes.noteflow.plist
```

The service will now start automatically on login and restart if it crashes.

#### Managing the Service

```bash
# Check if running (shows PID if active)
launchctl list | grep noteflow

# Stop the service
launchctl unload ~/Library/LaunchAgents/com.maximefournes.noteflow.plist

# Start the service
launchctl load ~/Library/LaunchAgents/com.maximefournes.noteflow.plist

# Restart the service (after code changes)
launchctl unload ~/Library/LaunchAgents/com.maximefournes.noteflow.plist && launchctl load ~/Library/LaunchAgents/com.maximefournes.noteflow.plist
```

#### Viewing Logs

All output (stdout and stderr) is written to `logs/noteflow.log`, rotated by Python at
50 MB with 5 backups (launchd does not rotate what it redirects):
```bash
# Follow logs in real-time
tail -f logs/noteflow.log

# View last 50 lines
tail -50 logs/noteflow.log
```

There is only one log file, so anything run alongside the service would interleave with
it. Set `NOTEFLOW_LOG_TO_FILE=0` to log to stdout only — the test suite sets this for
itself, and it is worth setting for one-off scripts:
```bash
NOTEFLOW_LOG_TO_FILE=0 python some_script.py
```

### Directory Structure

The service expects the following directory structure (configurable via environment variables):

```
NoteFlow/                    # NOTEFLOW_PATH
  Audio/
    Incoming/                # Audio files to process
    Processed/               # Processed audio files
    
Obsidian/                    # OBSIDIAN_VAULT_PATH
  NoteFlow/
    Transcriptions/          # Generated transcripts
    Meditations/             # Meditation notes
    Ideas/                   # Idea notes
  gdoc/                      # Google Doc synced notes
  coda/                      # Coda synced notes
  notion/                    # Notion synced notes
  Meetings/                  # Meeting notes
  Diary/                     # Diary entries
  People/                    # People notes (for interaction logging)
  KnowledgeBot/
    Email Digests/           # Daily email digests from Gmail
```

## Architecture

### Processing Pipeline

0. **Capture** (optional): the file lands in `Audio/Incoming` — dropped there by
   hand, or recorded by [Quick Capture](#quick-capture-macos). The name carries
   the intent: `#tag` in the filename forces the category in step 3, skipping
   AI classification
1. **Video → Audio**: VideoToAudioProcessor extracts audio from video files
2. **Audio → Transcript**: AudioTranscriber creates markdown transcripts
3. **Classification**: TranscriptClassifier categorizes the transcript
4. **Speaker ID**: SpeakerIdentifier identifies speakers (AI detection + inline Obsidian form for human validation)
5. **Entity Resolution**: EntityResolver detects/resolves entities. Each answer gets a calibrated confidence; confident ones are applied automatically and an inline Obsidian form asks only about the uncertain ones (see `scripts/entity_resolution_eval.py` to measure and recalibrate). Candidates come from past resolutions, from the notes in the vault's `People` folder and from the meeting's attendees. Those with similar names are told apart using `KnowledgeBot/Entity Descriptions.md` in the vault, an editable table prefilled by `scripts/prefill_entity_descriptions.py`. Only organisations listed in `KnowledgeBot/Tracked Organisations.md` are detected and linked
6. **Processing**: Category-specific processors handle the rest
7. **Task Sync**: For meetings, MeetingSummaryGenerator produces a summary (approved automatically), then TodoistSyncProcessor pushes the user's action items to Todoist. For `todo` memos, TodoProcessor pushes them directly (see [Todoist Sync](#todoist-sync))

### Email Processing Pipeline

1. **Email Fetch**: EmailDigestProcessor fetches emails from Gmail API
2. **Pre-filter**: Removes promotional categories and automated emails
3. **AI Scoring**: Scores emails 1-10 for importance, keeps ≥5
4. **Digest Creation**: Creates daily digest files with `email_digest_created` stage
5. **Entity Resolution**: EntityResolver processes email digests (same as transcripts)
6. **Summary Generation**: EmailSummaryGenerator creates AI summaries and updates monthly index

### Obsidian Form System

The `processors/common/obsidian_form.py` module provides a reusable text-based form system for Obsidian:
- Validates user input (e.g., wikilink format)
- Shows error callouts for invalid data  
- Unchecks completion checkbox on validation errors
- Sends Discord notifications for user feedback

### Scheduler

All processors run on an interval schedule (default 30 seconds) using APScheduler. Each processor's `process_all()` method scans its input directory and processes eligible files.

### Frontmatter-Based Pipeline

Files track their processing state via YAML frontmatter:
```yaml
---
processing_stages:
  - transcribed
  - classified
  - speakers_identified
  - entities_resolved
  - meeting_summarized
  - todoist_synced
category: meeting
# Written by the Todoist stages, for traceability and reset
todoist_tasks:
  - id: '1234567890'
    content: Review the draft and send feedback
    action: created
---
```

A stage runs only once per file: the base class skips any file whose
`processing_stages` already lists it. Several stages also honour a
`force_todoist_sync` / `force_meeting_summary` entry in `source_tags` to override
their eligibility rules.

### Stopping a Note

A note can opt out of the pipeline from its own frontmatter:

```yaml
---
# Nothing else runs on this note, and it drops off the NoteFlow Inbox
processing_stopped: true
---
```

Use it when a note is sitting on a form you have decided not to fill in. The
pipeline halts wherever it happens to be, and the note leaves the inbox — no
row under "Awaiting Input", no Discord reminder, no recorded errors.

Nothing in the note is rewritten, so this is fully reversible: delete the
property and the pipeline picks up exactly where it left off, form and all.
In Obsidian the property shows up as a checkbox in the sidebar, so it is a
click rather than a hand-edited line. (`abandoned: true` does the same thing
and is still honoured, for notes that already carry it.)

To block individual stages while letting the rest of the pipeline run, name
them instead:

```yaml
---
# Summarise this meeting as usual, but keep it out of the interaction log
skip_stages:
  - interactions_logged
---
```

The names are the `processing_stages` entries: `transcribed`, `classified`,
`speakers_identified`, `entities_resolved`, `meeting_summarized`,
`interactions_logged`, `todoist_synced`, `notion_transcript_pushed`,
`executive_notes_pushed`,
`email_summary_generated`, and so on. A note held at an unfilled form still
shows in the inbox — `skip_stages` only narrows what runs, it does not stop
the note.

## License

[Your license here]





