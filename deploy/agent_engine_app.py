"""Vertex AI Agent Engine deployment entrypoint wrapping the TripLedger ADK App."""

from __future__ import annotations

from vertexai.agent_engines import AdkApp

from travel_budget_agent.agent import app as tripledger_adk_app
from travel_budget_agent.agent import root_agent

# Exported for `adk deploy agent_engine` and Terraform `google_vertex_ai_reasoning_engine`.
agent_engine = AdkApp(
    agent=root_agent,
    enable_tracing=True,
)

__all__ = ["agent_engine", "tripledger_adk_app"]
