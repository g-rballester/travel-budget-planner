"""Asynchronous background memory consolidation manager.

Offloads expensive memory extraction, PII scrubbing, and long-term persistence
to background ``asyncio`` tasks so user-facing agent turns return immediately
without waiting on memory consolidation I/O.

Supports dual-mode long-term storage:
- Google Cloud: ADK ``VertexAiMemoryBankService`` (when ``AGENT_ENGINE_ID`` is set).
- Local/Hybrid: Durable SQLite ``consolidated_memories`` table via
  ``PersistentTravelStore``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from travel_budget_agent.config import AppSettings
from travel_budget_agent.memory.session_store import PersistentTravelStore
from travel_budget_agent.observability.pii_redactor import PiiRedactor


@dataclass(frozen=True)
class MemoryConsolidationJob:
    """Payload queued for background memory extraction and persistence."""

    traveler_id: str
    session_id: str
    raw_snippet: str
    session_obj: Any | None = None


def create_memory_service(settings: AppSettings) -> Any:
    """Instantiate ADK ``VertexAiMemoryBankService`` on GCP or ``InMemoryMemoryService`` locally."""
    if settings.gcp_project_id and settings.agent_engine_id:
        from google.adk.memory import VertexAiMemoryBankService

        return VertexAiMemoryBankService(
            project=settings.gcp_project_id,
            location=settings.gcp_location,
            agent_engine_id=settings.agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService

    return InMemoryMemoryService()


class AsyncMemoryManager:
    """Non-blocking background worker for PII-scrubbed memory consolidation."""

    def __init__(
        self,
        store: PersistentTravelStore,
        redactor: PiiRedactor,
        *,
        memory_service: Any | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._store = store
        self._redactor = redactor
        self._memory_service = memory_service
        self._logger = logger or logging.getLogger("travel_budget_agent.memory")
        self._pending_tasks: set[asyncio.Task[int]] = set()

    def schedule_consolidation(
        self,
        *,
        traveler_id: str,
        session_id: str,
        raw_snippet: str,
        session_obj: Any | None = None,
    ) -> asyncio.Task[int]:
        """Schedule memory consolidation as a non-blocking background ``asyncio.Task``.

        Returns immediately so the agent response stream is never delayed by
        DLP scrubbing, summarization, or remote Vertex AI Memory Bank writes.
        """
        job = MemoryConsolidationJob(
            traveler_id=traveler_id,
            session_id=session_id,
            raw_snippet=raw_snippet,
            session_obj=session_obj,
        )
        task = asyncio.create_task(
            self._consolidate_job(job),
            name=f"memory-consolidate-{session_id}",
        )
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)
        return task

    async def _consolidate_job(self, job: MemoryConsolidationJob) -> int:
        """Scrub PII and persist the distilled memory record off the critical path."""
        redaction = self._redactor.redact_text(job.raw_snippet)
        distilled = " ".join(redaction.redacted_text.split())[:600]

        # Run SQLite write in a worker thread so the asyncio event loop stays responsive.
        memory_id = await asyncio.to_thread(
            self._store.save_consolidated_memory,
            job.traveler_id,
            job.session_id,
            distilled,
        )

        # Mirror into ADK Vertex AI Memory Bank when a cloud session object is present.
        if self._memory_service is not None and job.session_obj is not None:
            add_fn = getattr(self._memory_service, "add_session_to_memory", None)
            if callable(add_fn):
                try:
                    await add_fn(job.session_obj)
                except Exception as exc:
                    self._logger.warning(
                        "Remote memory bank sync failed; local SQLite record retained.",
                        extra={
                            "event_type": "memory_sync_warning",
                            "session_id": job.session_id,
                            "metadata": {"error": str(exc)},
                        },
                    )

        self._logger.info(
            "Background memory consolidation completed.",
            extra={
                "event_type": "async_memory_consolidated",
                "session_id": job.session_id,
                "metadata": {
                    "memory_id": memory_id,
                    "traveler_id": job.traveler_id,
                    "pii_redactions": redaction.redaction_count,
                    "redactor_backend": redaction.backend,
                },
            },
        )
        return memory_id

    async def flush(self) -> list[int]:
        """Await all in-flight background memory consolidation tasks (used in tests/shutdown)."""
        if not self._pending_tasks:
            return []
        tasks = list(self._pending_tasks)
        results = await asyncio.gather(*tasks, return_exceptions=False)
        return list(results)
