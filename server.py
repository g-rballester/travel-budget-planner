"""Dual-mode interactive CLI and HTTP server entrypoint for TripLedger.

Wires ADK ``Runner`` with persistent ``DatabaseSessionService`` (or
``VertexAiSessionService`` on GCP), ``VertexAiMemoryBankService`` / local async
memory consolidation, and interactive Human-in-the-Loop approval resume.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from typing import Any

from fastapi import FastAPI
from google.adk.runners import Runner
from google.genai import types
from pydantic import BaseModel

from travel_budget_agent.agent import build_tripledger_runtime
from travel_budget_agent.memory.async_memory_manager import create_memory_service
from travel_budget_agent.memory.session_store import create_session_service


class ChatRequest(BaseModel):
    """HTTP chat payload for Cloud Run / local API execution."""

    user_id: str = "traveler_demo"
    session_id: str | None = None
    message: str


class ChatResponse(BaseModel):
    """Structured HTTP chat response."""

    session_id: str
    reply: str
    pending_confirmation: dict[str, Any] | None = None


def create_runner() -> tuple[Runner, Any]:
    """Create a persistent dual-mode ADK ``Runner`` backed by SQLite or Google Cloud."""
    runtime = build_tripledger_runtime()
    session_service = create_session_service(runtime.settings)
    memory_service = create_memory_service(runtime.settings)
    runner = Runner(
        app=runtime.app,
        session_service=session_service,
        memory_service=memory_service,
    )
    return runner, runtime


def create_fastapi_app() -> FastAPI:
    """Create a FastAPI service suitable for local testing or Cloud Run deployment."""
    api = FastAPI(title="TripLedger Travel & Budget Planner", version="0.1.0")
    runner, runtime = create_runner()

    @api.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "environment": runtime.settings.environment}

    @api.post("/chat", response_model=ChatResponse)
    async def chat(payload: ChatRequest) -> ChatResponse:
        session_id = payload.session_id or f"sess-{uuid.uuid4().hex[:8]}"
        existing = await runner.session_service.get_session(
            app_name=runtime.settings.app_name,
            user_id=payload.user_id,
            session_id=session_id,
        )
        if existing is None:
            await runner.session_service.create_session(
                app_name=runtime.settings.app_name,
                user_id=payload.user_id,
                session_id=session_id,
            )

        user_content = types.Content(role="user", parts=[types.Part(text=payload.message)])
        reply_chunks: list[str] = []
        pending_confirmation: dict[str, Any] | None = None

        async for event in runner.run_async(
            user_id=payload.user_id,
            session_id=session_id,
            new_message=user_content,
        ):
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if part.text:
                        reply_chunks.append(part.text)
                    fn_call = getattr(part, "function_call", None)
                    if fn_call and fn_call.name == "adk_request_confirmation":
                        pending_confirmation = dict(fn_call.args or {})

        return ChatResponse(
            session_id=session_id,
            reply="\n".join(reply_chunks).strip() or "No response generated.",
            pending_confirmation=pending_confirmation,
        )

    return api


async def run_interactive_cli(user_id: str, session_id: str) -> None:
    """Run an interactive terminal session demonstrating persistent state and HITL."""
    runner, runtime = create_runner()
    existing = await runner.session_service.get_session(
        app_name=runtime.settings.app_name,
        user_id=user_id,
        session_id=session_id,
    )
    if existing is None:
        await runner.session_service.create_session(
            app_name=runtime.settings.app_name,
            user_id=user_id,
            session_id=session_id,
        )

    print(f"TripLedger CLI ready (user={user_id}, session={session_id}). Type 'exit' to quit.")
    while True:
        user_input = input("\nYou> ").strip()
        if not user_input or user_input.lower() in {"exit", "quit"}:
            break
        content = types.Content(role="user", parts=[types.Part(text=user_input)])
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=content,
        ):
            if event.is_final_response() and event.content and event.content.parts:
                text = "\n".join(part.text for part in event.content.parts if part.text)
                if text:
                    print(f"\nTripLedger> {text}")
    await runtime.memory_manager.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run TripLedger locally via CLI or HTTP server.")
    parser.add_argument("--mode", choices=["cli", "http"], default="cli")
    parser.add_argument("--user-id", default="traveler_demo")
    parser.add_argument("--session-id", default="demo_session_01")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    if args.mode == "http":
        import uvicorn

        uvicorn.run(create_fastapi_app(), host="0.0.0.0", port=args.port)
    else:
        asyncio.run(run_interactive_cli(user_id=args.user_id, session_id=args.session_id))
