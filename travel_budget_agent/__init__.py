"""TripLedger Travel & Budget Planner ADK package.

Lazily exposes ``root_agent``, ``app``, and ``build_tripledger_runtime`` for
discovery by ``adk web``, ``adk run``, ``adk eval``, and ``adk deploy`` without
triggering runtime initialization side effects when importing helper submodules.
"""

from __future__ import annotations

from typing import Any

__all__ = ["app", "build_tripledger_runtime", "root_agent"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from travel_budget_agent import agent as _agent_module

        return getattr(_agent_module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
