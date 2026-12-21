#!/usr/bin/env python3
"""
NoteFlow - A document processing pipeline for audio transcription and note management.

This service handles:
- Audio/video transcription via AssemblyAI
- Speaker identification with human-in-the-loop confirmation
- Automatic note classification and processing
- Integration with Notion, Coda, and Google Docs
"""

import asyncio
import argparse
import logging
import sys
import io
import os
from config import SLOW_REPEAT_INTERVAL
from config.paths import PATHS
from config.secrets import ASSEMBLY_AI_KEY, DISCORD_BOT_TOKEN
from config.logging_config import set_default_log_level, setup_logger
from typing import Dict, Any
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# Import processor classes
from processors.audio.transcriber import AudioTranscriber
from processors.notes.meditation import MeditationProcessor
from processors.notes.ideas import IdeaProcessor
from processors.notes.idea_tasks import IdeaTaskProcessor
from processors.notes.gdoc import GDocProcessor
from processors.notes.coda import CodaProcessor
from processors.notes.notion import NotionProcessor
from processors.notes.markdownload import MarkdownloadProcessor
from processors.notes.speaker_identifier import SpeakerIdentifier
from processors.notes.meeting_summary_generator import MeetingSummaryGenerator
from processors.notes.transcript_classifier import TranscriptClassifier
from processors.notes.conversation import ConversationProcessor
from processors.notes.diary import DiaryProcessor
from processors.notes.idea_cleanup import IdeaCleanupProcessor
from processors.notes.todo import TodoProcessor
from processors.notes.todoist_sync import TodoistSyncProcessor
from processors.notes.interaction_logger import InteractionLogger
from processors.audio.video_to_audio import VideoToAudioProcessor
from processors.notes.base import NoteProcessor
from processors.notes.notion_uploader import NotionUploadProcessor
from processors.notes.executive_meeting_notes import ExecutiveMeetingNotes
from processors.notes.entity_resolver import EntityResolver
from processors.notes.inbox_generator import InboxGenerator
from processors.notes.email_digest import EmailDigestProcessor
from processors.notes.email_summary_generator import EmailSummaryGenerator

from integrations.discord import DiscordIOCore
from utils.dataless_files import enable_dataless_file_downloads

# Ensure stdout/stderr use UTF-8 on Windows
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    else:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
except Exception:
    pass

logger = setup_logger(__name__)

scheduler = AsyncIOScheduler()

# TEMPORARY: the post-digest email stages (entity resolution, summary
# generation, interaction logging) are switched off. Email digests are still
# fetched and written; they just stop at "email_digest_created". Set this back
# to True to re-enable the rest of the chain -- digests already on disk will be
# picked up from wherever they stopped.
EMAIL_POST_DIGEST_STAGES_ENABLED = False

# The three stages that push tasks to Todoist (meeting action items, dictated
# todo memos, commitments in idea notes) are switched off: Todoist is no longer
# in use. While off, nothing reads or writes Todoist and no AI call is made for
# task extraction; dictated todo memos are still transcribed and classified but
# go no further. Notes are not marked with these stages, so setting this back to
# True would sync every note dated since each stage's START_DATE -- move those
# dates forward first.
TODOIST_STAGES_ENABLED = False
TODOIST_STAGE_CLASSES = (TodoistSyncProcessor, TodoProcessor, IdeaTaskProcessor)


def without_disabled_stages(classes: list) -> list:
    """Drop the note processor classes whose stages are switched off above."""
    if TODOIST_STAGES_ENABLED:
        return classes

    logger.warning(
        "Todoist stages are disabled (TODOIST_STAGES_ENABLED): %s will not run.",
        ", ".join(cls.stage_name for cls in TODOIST_STAGE_CLASSES),
    )
    return [cls for cls in classes if cls not in TODOIST_STAGE_CLASSES]


def instantiate_all_processors(discord_io: DiscordIOCore) -> Dict[str, Any]:
    """Instantiate all processor classes and return a dictionary mapping stage_name to instance."""
    processors = {}
    logger.info("Instantiating processors...")

    # Audio processors
    transcriber = AudioTranscriber(
        input_dir=PATHS.audio_input,
        output_dir=PATHS.transcriptions,
        processed_dir=PATHS.audio_processed,
        api_key=ASSEMBLY_AI_KEY
    )

    video_to_audio_processor = VideoToAudioProcessor(
        input_dir=PATHS.audio_input,
        output_dir=PATHS.audio_input,
        processed_dir=PATHS.audio_processed
    )

    # Note processor classes
    note_processor_classes = [
        MeditationProcessor,
        IdeaProcessor,
        IdeaTaskProcessor,
        GDocProcessor,
        CodaProcessor,
        NotionProcessor,
        MarkdownloadProcessor,
        SpeakerIdentifier,
        MeetingSummaryGenerator,
        TranscriptClassifier,
        ConversationProcessor,
        DiaryProcessor,
        IdeaCleanupProcessor,
        TodoProcessor,
        TodoistSyncProcessor,
        InteractionLogger,
        InteractionLogger,
        NotionUploadProcessor,
        ExecutiveMeetingNotes,
        EntityResolver
    ]

    note_processor_classes = without_disabled_stages(note_processor_classes)

    for cls in note_processor_classes:
        if not issubclass(cls, NoteProcessor):
            continue

        if not cls.stage_name:
            logger.warning(f"Processor class {cls.__name__} missing stage_name attribute.")
            continue

        try:
            if cls is MeditationProcessor:
                instance = cls(input_dir=PATHS.transcriptions, output_dir=PATHS.meditations)
            elif cls is IdeaProcessor:
                instance = cls(input_dir=PATHS.transcriptions, directory_file=PATHS.ideas_directory)
            elif cls is GDocProcessor:
                instance = cls(input_dir=PATHS.gdoc_path)
            elif cls is CodaProcessor:
                instance = cls(input_dir=PATHS.coda_path)
            elif cls is NotionProcessor:
                instance = cls(input_dir=PATHS.notion_path)
            elif cls is MarkdownloadProcessor:
                instance = cls(input_dir=PATHS.markdownload_path, output_dir=PATHS.sources_path, template_path=PATHS.source_template_path)
            elif cls is SpeakerIdentifier:
                instance = cls(input_dir=PATHS.transcriptions)
            elif cls is MeetingSummaryGenerator:
                instance = cls(input_dir=PATHS.transcriptions)
            elif cls is TranscriptClassifier:
                instance = cls(input_dir=PATHS.transcriptions)
            elif cls is ConversationProcessor:
                instance = cls(input_dir=PATHS.conversations)
            elif cls is DiaryProcessor:
                instance = cls(input_dir=PATHS.transcriptions, output_dir=PATHS.diary)
            elif cls is IdeaCleanupProcessor:
                instance = cls(input_dir=PATHS.transcriptions, output_dir=PATHS.ideas)
            elif cls is TodoProcessor:
                instance = cls(input_dir=PATHS.transcriptions)
            elif cls is TodoistSyncProcessor:
                instance = cls(input_dir=PATHS.transcriptions)
            elif cls is IdeaTaskProcessor:
                instance = cls(input_dir=PATHS.transcriptions)
            elif cls is InteractionLogger:
                instance = cls(input_dir=PATHS.transcriptions)
            elif cls is NotionUploadProcessor:
                instance = cls(input_dir=PATHS.transcriptions, database_url=PATHS.meeting_transcripts_notion_database_url)
            elif cls is ExecutiveMeetingNotes:
                # Listed after the transcript push, whose Notion people lookup it shares.
                instance = cls(
                    input_dir=PATHS.transcriptions,
                    page_url=PATHS.executive_meeting_notion_page_url,
                    people=processors[NotionUploadProcessor.stage_name].people,
                )
            elif cls is EntityResolver:
                instance = cls(input_dir=PATHS.transcriptions)

            processors[cls.stage_name] = instance

        except Exception as e:
            logger.error(f"Error instantiating {cls.__name__}: {e}", exc_info=True)

    # Add audio processors
    processors["_transcriber"] = transcriber
    processors["_video_to_audio"] = video_to_audio_processor
    
    # Add inbox generator (scans multiple directories)
    inbox_generator = InboxGenerator(
        scan_dirs=[PATHS.transcriptions, PATHS.email_digests],
        inbox_path=PATHS.inbox_path,
        vault_path=PATHS.vault_path,
        discord_io=discord_io,
        failed_audio_dir=PATHS.audio_failed
    )
    processors["_inbox_generator"] = inbox_generator

    # Add email digest processor
    email_digest_processor = EmailDigestProcessor(
        output_dir=PATHS.email_digests,
        state_file=PATHS.email_state,
        overwrite_existing=False
    )
    processors["_email_digest"] = email_digest_processor

    if EMAIL_POST_DIGEST_STAGES_ENABLED:
        # Add entity resolver for email digests (separate from transcript resolver)
        email_entity_resolver = EntityResolver(
            input_dir=PATHS.email_digests
        )
        email_entity_resolver.required_stage = "email_digest_created"  # Override class default
        processors["_entity_resolver_emails"] = email_entity_resolver

        # Add email summary generator
        email_summary_generator = EmailSummaryGenerator(
            input_dir=PATHS.email_digests,
            index_dir=PATHS.email_digests,
        )
        processors["_email_summary_generator"] = email_summary_generator

        # Add interaction logger for email digests
        email_interaction_logger = InteractionLogger(input_dir=PATHS.email_digests)
        email_interaction_logger.required_stage = "email_summary_generated"  # Override class default
        processors["_interaction_logger_emails"] = email_interaction_logger
    else:
        logger.warning(
            "Post-digest email stages are disabled (EMAIL_POST_DIGEST_STAGES_ENABLED): "
            "entity resolution, summary generation and interaction logging will not run on email digests."
        )

    logger.info(f"Instantiated {len(processors)} processors.")
    return processors


async def main(daily_restart_time: str = None):
    # Recordings arrive as cloud-only Drive placeholders; without this, reading
    # one from under launchd fails with EDEADLK instead of downloading it.
    enable_dataless_file_downloads()

    # Create all required directories
    for path in PATHS:
        if hasattr(path, 'parent') and path.suffix:
            path.parent.mkdir(parents=True, exist_ok=True)
        elif not path.suffix and not path.exists():
            path.mkdir(parents=True, exist_ok=True)
    logger.info("Ensured all necessary directories exist.")

    # Initialize Discord I/O Core
    logger.info("Initializing Discord...")
    discord_io = DiscordIOCore(token=DISCORD_BOT_TOKEN)
    discord_task = asyncio.create_task(discord_io.start_bot())
    logger.info("Discord task created.")

    # Instantiate all processors
    all_processors = instantiate_all_processors(discord_io)

    # Schedule processors
    logger.info("Scheduling processor jobs...")
    interval = SLOW_REPEAT_INTERVAL
    logger.info(f"Using scheduler interval: {interval} seconds")
    scheduled_count = 0
    
    for name, processor in all_processors.items():
        if hasattr(processor, 'process_all') and callable(processor.process_all):
            # Use dict key for special processors (underscore prefix), stage_name for regular ones
            if name.startswith('_'):
                job_id = name
            elif isinstance(processor, NoteProcessor) and processor.stage_name:
                job_id = processor.stage_name
            else:
                job_id = name

            logger.debug(f"Scheduling job: {job_id} with interval {interval}s")
            try:
                scheduler.add_job(processor.process_all, 'interval', seconds=interval, id=job_id, name=job_id, jitter=5)
                scheduled_count += 1
            except Exception as e:
                logger.error(f"Error scheduling job {job_id}: {e}", exc_info=True)
        else:
            logger.warning(f"Processor with key '{name}' has no process_all method, skipping scheduling.")
    
    logger.info(f"Scheduled {scheduled_count} processor jobs.")

    stop_event = asyncio.Event()

    def daily_restart():
        logger.info("Executing scheduled daily restart/shutdown...")
        stop_event.set()

    if daily_restart_time:
        try:
            hour, minute = map(int, daily_restart_time.split(':'))
            scheduler.add_job(daily_restart, 'cron', hour=hour, minute=minute, id='daily_restart', name='Daily Restart')
            logger.info(f"Scheduled daily restart at {daily_restart_time}")
        except ValueError:
            logger.error(f"Invalid format for --daily-restart-time: {daily_restart_time}. Expected HH:MM.")

    try:
        logger.info("Starting scheduler...")
        scheduler.start()
        logger.info("Scheduler started.")

        logger.info("NoteFlow service running...")
        
        # Wait for either the discord client, or the stop signal
        done, pending = await asyncio.wait(
            [discord_task, asyncio.create_task(stop_event.wait())],
            return_when=asyncio.FIRST_COMPLETED
        )
        
        for task in pending:
            task.cancel()
            
    except (KeyboardInterrupt, SystemExit):
        logger.info("Shutdown signal received.")
    except Exception as e:
        logger.error(f"An error occurred in the main gather loop: {e}", exc_info=True)
    finally:
        logger.info("Shutting down scheduler...")
        if scheduler.running:
            scheduler.shutdown()
            logger.info("Scheduler shut down.")
        else:
            logger.info("Scheduler was not running.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='NoteFlow - Document Processing Pipeline')
    parser.add_argument('--log-level',
                        type=str,
                        default='INFO',
                        choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
                        help='Set the default logging level (default: INFO)')
    parser.add_argument('--daily-restart-time',
                        type=str,
                        help='Time to restart the service daily (HH:MM format). If not provided, no daily restart occurs.')
    args = parser.parse_args()

    set_default_log_level(args.log_level)
    logger.info(f"Logging level set to {args.log_level}")


    # Silence APScheduler logs
    logging.getLogger('apscheduler.executors.default').setLevel(logging.ERROR)
    logging.getLogger('apscheduler.scheduler').setLevel(logging.ERROR)

    try:
        logger.info("Starting NoteFlow service...")
        asyncio.run(main(daily_restart_time=args.daily_restart_time))
    except KeyboardInterrupt:
        logger.info("NoteFlow service interrupted by user.")
    except Exception as e:
        logger.critical(f"NoteFlow service exited unexpectedly: {e}", exc_info=True)
    finally:
        logger.info("NoteFlow service stopped.")





