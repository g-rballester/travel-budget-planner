"""Core ADK multi-agent architecture for TripLedger Travel & Budget Planner.

Orchestration topology:
    trip_ledger_coordinator (LlmAgent, Gemini Flash)
      ├── Tools: retrieve_traveler_preferences, save_traveler_preference
      ├── itinerary_planning_pipeline (SequentialAgent)
      │     ├── 1. travel_research_agent (LlmAgent, Gemini Flash)
      │     │        Tools: search_synthetic_flights, search_synthetic_hotels,
      │     │               search_destination_travel_guides
      │     └── 2. budget_optimizer_agent (LlmAgent, Gemini Pro)
      │              Tools: calculate_trip_budget_breakdown
      └── booking_execution_agent (LlmAgent, Gemini Flash, HITL-guarded)
            Tools: submit_trip_booking_reservation,
                   FunctionTool(cancel_trip_booking_reservation, require_confirmation=True)

Application-level features configured via ADK ``App``:
- ``EventsCompactionConfig`` with ``LlmEventSummarizer`` (sliding-window compaction)
- ``ContextCacheConfig`` (Gemini prefix context caching)
- ``ResumabilityConfig(is_resumable=True)`` (Human-in-the-Loop pause & resume)
- ``plugins``: ``ObservabilityAndTracingPlugin`` + ``GuardrailAndSelfEvalPlugin``
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App, EventsCompactionConfig, ResumabilityConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.models import Gemini
from google.adk.tools.function_tool import FunctionTool

from travel_budget_agent.config import AppSettings, ModelRouter, get_settings
from travel_budget_agent.memory.async_memory_manager import (
    AsyncMemoryManager,
    create_memory_service,
)
from travel_budget_agent.memory.session_store import PersistentTravelStore
from travel_budget_agent.observability.pii_redactor import PiiRedactor
from travel_budget_agent.observability.structured_logger import get_structured_logger
from travel_budget_agent.observability.tracing import configure_tracing
from travel_budget_agent.plugins.guardrail_policy_plugin import GuardrailAndSelfEvalPlugin
from travel_budget_agent.plugins.observability_plugin import ObservabilityAndTracingPlugin
from travel_budget_agent.prompts import (
    BOOKING_AGENT_CONSTITUTION,
    BUDGET_OPTIMIZER_CONSTITUTION,
    COMPACTION_SUMMARY_PROMPT,
    COORDINATOR_CONSTITUTION,
    RESEARCH_AGENT_CONSTITUTION,
)
from travel_budget_agent.tools.booking_tools import (
    cancel_trip_booking_reservation,
    submit_trip_booking_reservation,
)
from travel_budget_agent.tools.budget_tools import (
    calculate_trip_budget_breakdown,
    retrieve_traveler_preferences,
    save_traveler_preference,
)
from travel_budget_agent.tools.research_tools import (
    configure_tool_store,
    search_destination_travel_guides,
    search_synthetic_flights,
    search_synthetic_hotels,
)


@dataclass
class TripLedgerRuntime:
    """Bundled runtime handles for local serving, evaluation, and testing."""

    settings: AppSettings
    router: ModelRouter
    store: PersistentTravelStore
    redactor: PiiRedactor
    memory_manager: AsyncMemoryManager
    root_agent: LlmAgent
    app: App


def build_tripledger_runtime(
    settings: AppSettings | None = None,
    *,
    in_memory_tracing: bool = False,
) -> TripLedgerRuntime:
    """Construct the complete TripLedger ADK multi-agent ``App`` and supporting services."""
    active_settings = settings or get_settings()
    router = ModelRouter(active_settings)

    configure_tracing(
        service_name="tripledger-travel-budget-agent",
        gcp_project_id=active_settings.gcp_project_id,
        enable_cloud_trace=active_settings.enable_cloud_trace,
        in_memory_export=in_memory_tracing,
    )

    redactor = PiiRedactor(
        gcp_project_id=active_settings.gcp_project_id,
        enable_cloud_dlp=active_settings.enable_cloud_dlp,
    )
    logger = get_structured_logger(
        "travel_budget_agent",
        level=active_settings.log_level,
        redactor=redactor,
    )

    store = PersistentTravelStore(
        db_path=active_settings.knowledge_db_path,
        gcp_project_id=active_settings.gcp_project_id,
        vertex_search_data_store_id=active_settings.vertex_search_data_store_id,
    )
    configure_tool_store(store)

    memory_service = create_memory_service(active_settings)
    memory_manager = AsyncMemoryManager(
        store=store,
        redactor=redactor,
        memory_service=memory_service,
        logger=logger,
    )

    # Strategic model routing decisions (Flash for speed, Pro for multi-constraint optimization)
    research_route = router.select_model("fast_research")
    optimizer_route = router.select_model("budget_optimization", multi_constraint=True)
    booking_route = router.select_model("booking_execution")
    coordinator_route = router.select_model("coordinator_routing")
    compaction_route = router.select_model("event_summarization")

    logger.info(
        "Initialized strategic model routing table.",
        extra={
            "event_type": "model_routing_initialized",
            "metadata": {
                "research": research_route.selected_model,
                "optimizer": optimizer_route.selected_model,
                "booking": booking_route.selected_model,
                "coordinator": coordinator_route.selected_model,
                "compaction": compaction_route.selected_model,
            },
        },
    )

    # Sub-agent 1 (Sequential stage 1): Fast catalog & guide researcher (Flash tier)
    travel_research_agent = LlmAgent(
        name="travel_research_agent",
        model=research_route.selected_model,
        description=(
            "Fast research specialist that queries synthetic flights, hotels, and "
            "destination cost guides."
        ),
        instruction=RESEARCH_AGENT_CONSTITUTION,
        tools=[
            search_synthetic_flights,
            search_synthetic_hotels,
            search_destination_travel_guides,
        ],
        output_key="research_findings",
    )

    # Sub-agent 2 (Sequential stage 2): Multi-constraint budget optimizer (Pro tier)
    budget_optimizer_agent = LlmAgent(
        name="budget_optimizer_agent",
        model=optimizer_route.selected_model,
        description=(
            "High-reasoning strategist that synthesizes research findings into an exact, "
            "budget-verified day-by-day itinerary."
        ),
        instruction=BUDGET_OPTIMIZER_CONSTITUTION,
        tools=[calculate_trip_budget_breakdown],
        output_key="optimized_itinerary",
    )

    # Sequential planning workflow combining Flash research -> Pro optimization
    itinerary_planning_pipeline = SequentialAgent(
        name="itinerary_planning_pipeline",
        description=(
            "Two-stage sequential planning pipeline: first researches synthetic flights, "
            "hotels, and guides (Flash), then optimizes a verified budget itinerary (Pro)."
        ),
        sub_agents=[travel_research_agent, budget_optimizer_agent],
    )

    # Sub-agent 3: Human-in-the-Loop guarded booking & cancellation executor
    booking_execution_agent = LlmAgent(
        name="booking_execution_agent",
        model=booking_route.selected_model,
        description=(
            "Executes synthetic trip bookings and cancellations with mandatory "
            "human-in-the-loop approval hooks."
        ),
        instruction=BOOKING_AGENT_CONSTITUTION,
        tools=[
            submit_trip_booking_reservation,
            FunctionTool(func=cancel_trip_booking_reservation, require_confirmation=True),
        ],
    )

    # Root Coordinator Agent
    coordinator = LlmAgent(
        name="trip_ledger_coordinator",
        model=coordinator_route.selected_model,
        description=(
            "Root coordinator for TripLedger Travel & Budget Planner. Manages traveler "
            "preferences and delegates planning and HITL-guarded bookings to specialists."
        ),
        instruction=COORDINATOR_CONSTITUTION,
        tools=[
            retrieve_traveler_preferences,
            save_traveler_preference,
        ],
        sub_agents=[
            itinerary_planning_pipeline,
            booking_execution_agent,
        ],
    )

    # Global ADK Plugins: Distributed Tracing + Intent/Outcome Logs + Security & Self-Eval
    plugins: list[Any] = [
        ObservabilityAndTracingPlugin(
            redactor=redactor,
            logger=logger,
            log_level=active_settings.log_level,
        ),
        GuardrailAndSelfEvalPlugin(
            settings=active_settings,
            redactor=redactor,
            memory_manager=memory_manager,
            logger=logger,
        ),
    ]

    # ADK App binding history compaction, context caching, resumable HITL, and plugins
    adk_app = App(
        name=active_settings.app_name,
        root_agent=coordinator,
        plugins=plugins,
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=active_settings.compaction_interval,
            overlap_size=active_settings.compaction_overlap_size,
            summarizer=LlmEventSummarizer(
                llm=Gemini(model=compaction_route.selected_model),
                prompt_template=COMPACTION_SUMMARY_PROMPT,
            ),
        ),
        context_cache_config=ContextCacheConfig(
            min_tokens=active_settings.context_cache_min_tokens,
            ttl_seconds=active_settings.context_cache_ttl_seconds,
            cache_intervals=5,
        ),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )

    return TripLedgerRuntime(
        settings=active_settings,
        router=router,
        store=store,
        redactor=redactor,
        memory_manager=memory_manager,
        root_agent=coordinator,
        app=adk_app,
    )


# Module-level exports required by `adk web`, `adk eval`, and `adk deploy`.
_RUNTIME = build_tripledger_runtime()
root_agent = _RUNTIME.root_agent
app = _RUNTIME.app
