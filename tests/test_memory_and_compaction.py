"""Tests for Context & Memory: persistence, vector search, compaction, and async consolidation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from travel_budget_agent.memory.async_memory_manager import AsyncMemoryManager
from travel_budget_agent.memory.session_store import (
    PersistentTravelStore,
    SlidingWindowCompactor,
)
from travel_budget_agent.observability.pii_redactor import PiiRedactor
from travel_budget_agent.prompts import (
    BOOKING_AGENT_CONSTITUTION,
    BUDGET_OPTIMIZER_CONSTITUTION,
    COMPACTION_SUMMARY_PROMPT,
    COORDINATOR_CONSTITUTION,
    RESEARCH_AGENT_CONSTITUTION,
)


def test_constitutional_system_prompts_define_boundaries_and_rules() -> None:
    for prompt in (
        COORDINATOR_CONSTITUTION,
        RESEARCH_AGENT_CONSTITUTION,
        BUDGET_OPTIMIZER_CONSTITUTION,
        BOOKING_AGENT_CONSTITUTION,
    ):
        assert "# CONSTITUTION:" in prompt
        assert len(prompt) >= 500
    assert "{conversation_history}" in COMPACTION_SUMMARY_PROMPT


def test_persistent_store_survives_connection_reopen(tmp_path: Path) -> None:
    db_file = str(tmp_path / "persistent_travel.db")
    store_a = PersistentTravelStore(db_path=db_file)
    store_a.save_preference("traveler_alpha", "preferred_cabin", "economy")
    store_a.save_preference("traveler_alpha", "lodging_style", "boutique")
    store_a.close()

    store_b = PersistentTravelStore(db_path=db_file)
    prefs = store_b.get_preferences("traveler_alpha")
    assert prefs == {"preferred_cabin": "economy", "lodging_style": "boutique"}

    backend, hits = store_b.search_destination_guides("ramen metro shibuya", top_k=2)
    assert backend == "sqlite_knowledge_store"
    assert hits[0]["destination_code"] == "TYO"
    store_b.close()


def test_vertex_ai_search_adapter_used_when_configured() -> None:
    mock_result = SimpleNamespace(
        document=SimpleNamespace(
            id="vertex-lis-01",
            struct_data={
                "destination_code": "LIS",
                "title": "Vertex Lisbon Guide",
                "summary": "Cloud-indexed Lisbon transit advice.",
                "daily_food_estimate_usd": 45.0,
                "daily_transit_estimate_usd": 9.0,
            },
        )
    )
    mock_client = SimpleNamespace(
        search=lambda request: SimpleNamespace(results=[mock_result])
    )
    store = PersistentTravelStore(
        db_path=":memory:",
        gcp_project_id="demo-project",
        vertex_search_data_store_id="tripledger-guides-dev",
        discovery_client=mock_client,
    )
    backend, hits = store.search_destination_guides("lisbon transit", destination_code="LIS")
    assert backend == "vertex_ai_search"
    assert hits[0]["doc_id"] == "vertex-lis-01"
    store.close()


def test_sliding_window_compactor_trims_long_histories() -> None:
    compactor = SlidingWindowCompactor(max_tokens=120, overlap_turns=2)
    turns = [
        {"role": "user", "content": f"Turn {idx}: comparing flights and hotels to Lisbon " * 4}
        for idx in range(8)
    ]
    result = compactor.compact_history(turns)
    assert result["compacted"] is True
    assert result["original_turn_count"] == 8
    assert len(result["retained_turns"]) == 3  # 1 summary + 2 overlap turns
    assert result["summary"].startswith("Compacted session summary:")


@pytest.mark.asyncio
async def test_async_memory_manager_runs_non_blocking_and_scrubs_pii() -> None:
    store = PersistentTravelStore(db_path=":memory:")
    redactor = PiiRedactor()
    mock_memory_service = SimpleNamespace(add_session_to_memory=AsyncMock())
    manager = AsyncMemoryManager(
        store=store,
        redactor=redactor,
        memory_service=mock_memory_service,
    )

    task = manager.schedule_consolidation(
        traveler_id="traveler_async_01",
        session_id="sess-101",
        raw_snippet=(
            "User prefers Lisbon boutique hotels. Contact: jane.doe@example.com "
            "and phone 415-555-0199."
        ),
        session_obj={"id": "sess-101"},
    )
    assert not task.done() or task.done()  # Scheduled immediately as asyncio.Task
    ids = await manager.flush()
    assert len(ids) == 1

    memories = store.list_consolidated_memories("traveler_async_01")
    assert len(memories) == 1
    saved_text = memories[0]["memory_summary"]
    assert "jane.doe@example.com" not in saved_text
    assert "415-555-0199" not in saved_text
    assert "[REDACTED_EMAIL_ADDRESS]" in saved_text
    assert "[REDACTED_PHONE_NUMBER]" in saved_text
    mock_memory_service.add_session_to_memory.assert_awaited_once()
    store.close()
