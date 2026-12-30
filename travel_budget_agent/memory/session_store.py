"""Persistent session state, vector knowledge retrieval, and token-window compaction.

Dual-mode persistence architecture:
- **Session state:** Uses ADK ``VertexAiSessionService`` on Vertex AI Agent Engine
  or ADK ``DatabaseSessionService`` (Cloud SQL PostgreSQL in GCP / SQLite locally)
  so conversational history persists cleanly across restarts and turns.
- **Knowledge & preferences:** Persists destination guides (with cosine-similarity
  bag-of-words vector retrieval locally, or Vertex AI Search / Discovery Engine
  in GCP), traveler preferences, synthetic bookings, and consolidated memories in
  a durable SQLite database.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from travel_budget_agent.config import AppSettings
from travel_budget_agent.data.synthetic_catalog import SYNTHETIC_DESTINATION_GUIDES

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _term_vector(text: str) -> dict[str, float]:
    counts = Counter(_tokenize(text))
    norm = math.sqrt(sum(v * v for v in counts.values())) or 1.0
    return {term: count / norm for term, count in counts.items()}


def _cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    shared = set(vec_a) & set(vec_b)
    return sum(vec_a[term] * vec_b[term] for term in shared)


def create_session_service(settings: AppSettings) -> Any:
    """Instantiate the appropriate persistent ADK SessionService for the active runtime.

    - Vertex AI Agent Engine mode (``gcp_project_id`` + ``agent_engine_id``):
      returns ``VertexAiSessionService``.
    - Standard dual-mode (Cloud SQL PostgreSQL or local SQLite):
      returns ``DatabaseSessionService(db_url=settings.session_db_url)``.
    """
    if settings.gcp_project_id and settings.agent_engine_id:
        from google.adk.sessions import VertexAiSessionService

        return VertexAiSessionService(
            project=settings.gcp_project_id,
            location=settings.gcp_location,
            agent_engine_id=settings.agent_engine_id,
        )

    if settings.session_db_url.startswith("sqlite"):
        raw_path = settings.session_db_url.split("///", maxsplit=1)[-1]
        if raw_path and raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)

    from google.adk.sessions import DatabaseSessionService

    return DatabaseSessionService(db_url=settings.session_db_url)


class PersistentTravelStore:
    """Persistent SQLite database + vector index with optional Vertex AI Search backend."""

    def __init__(
        self,
        db_path: str = "./data/trip_ledger_knowledge.db",
        *,
        gcp_project_id: str | None = None,
        vertex_search_data_store_id: str | None = None,
        discovery_client: Any | None = None,
    ) -> None:
        self.db_path = db_path
        self.gcp_project_id = gcp_project_id
        self.vertex_search_data_store_id = vertex_search_data_store_id
        self._discovery_client = discovery_client

        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._seed_guides_if_empty()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS traveler_preferences (
                    traveler_id TEXT NOT NULL,
                    preference_key TEXT NOT NULL,
                    preference_value TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (traveler_id, preference_key)
                );

                CREATE TABLE IF NOT EXISTS destination_guides (
                    doc_id TEXT PRIMARY KEY,
                    destination_code TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    daily_food_estimate_usd REAL NOT NULL,
                    daily_transit_estimate_usd REAL NOT NULL,
                    vector_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS booking_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    traveler_id TEXT NOT NULL,
                    destination_code TEXT NOT NULL,
                    flight_id TEXT NOT NULL,
                    hotel_id TEXT NOT NULL,
                    departure_date TEXT NOT NULL,
                    return_date TEXT NOT NULL,
                    total_amount_usd REAL NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS consolidated_memories (
                    memory_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    traveler_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    memory_summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _seed_guides_if_empty(self) -> None:
        cursor = self._conn.execute("SELECT COUNT(*) FROM destination_guides")
        if cursor.fetchone()[0] > 0:
            return
        with self._conn:
            for guide in SYNTHETIC_DESTINATION_GUIDES:
                corpus_text = (
                    f"{guide['destination_code']} {guide['title']} "
                    f"{guide['summary']} {' '.join(guide['tags'])}"
                )
                vector_json = json.dumps(_term_vector(corpus_text))
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO destination_guides (
                        doc_id, destination_code, title, summary,
                        daily_food_estimate_usd, daily_transit_estimate_usd, vector_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        guide["doc_id"],
                        guide["destination_code"],
                        guide["title"],
                        guide["summary"],
                        guide["daily_food_estimate_usd"],
                        guide["daily_transit_estimate_usd"],
                        vector_json,
                    ),
                )

    def save_preference(
        self, traveler_id: str, preference_key: str, preference_value: str
    ) -> dict[str, str]:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO traveler_preferences (
                    traveler_id, preference_key, preference_value, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(traveler_id, preference_key) DO UPDATE SET
                    preference_value = excluded.preference_value,
                    updated_at = excluded.updated_at
                """,
                (traveler_id, preference_key, preference_value, now),
            )
        return self.get_preferences(traveler_id)

    def get_preferences(self, traveler_id: str) -> dict[str, str]:
        rows = self._conn.execute(
            "SELECT preference_key, preference_value FROM traveler_preferences WHERE traveler_id = ?",
            (traveler_id,),
        ).fetchall()
        return {row["preference_key"]: row["preference_value"] for row in rows}

    def save_reservation(self, record: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO booking_reservations (
                    reservation_id, traveler_id, destination_code, flight_id, hotel_id,
                    departure_date, return_date, total_amount_usd, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["reservation_id"],
                    record["traveler_id"],
                    record["destination_code"],
                    record["flight_id"],
                    record["hotel_id"],
                    record["departure_date"],
                    record["return_date"],
                    record["total_amount_usd"],
                    record["status"],
                    now,
                ),
            )

    def get_reservation(self, reservation_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM booking_reservations WHERE reservation_id = ?",
            (reservation_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def cancel_reservation(self, reservation_id: str) -> dict[str, Any] | None:
        existing = self.get_reservation(reservation_id)
        if existing is None:
            return None
        with self._conn:
            self._conn.execute(
                "UPDATE booking_reservations SET status = 'cancelled' WHERE reservation_id = ?",
                (reservation_id,),
            )
        existing["status"] = "cancelled"
        return existing

    def save_consolidated_memory(
        self, traveler_id: str, session_id: str, memory_summary: str
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO consolidated_memories (
                    traveler_id, session_id, memory_summary, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (traveler_id, session_id, memory_summary, now),
            )
            return int(cursor.lastrowid or 0)

    def list_consolidated_memories(self, traveler_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT memory_id, traveler_id, session_id, memory_summary, created_at
            FROM consolidated_memories
            WHERE traveler_id = ?
            ORDER BY memory_id DESC
            LIMIT ?
            """,
            (traveler_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def _search_vertex_ai(
        self, query: str, destination_code: str | None, top_k: int
    ) -> list[dict[str, Any]] | None:
        """Query Vertex AI Search (Discovery Engine) when configured in GCP."""
        if not (self.gcp_project_id and self.vertex_search_data_store_id):
            return None
        try:
            client = self._discovery_client
            if client is None:
                from google.cloud import discoveryengine_v1

                client = discoveryengine_v1.SearchServiceClient()
                self._discovery_client = client

            serving_config = (
                f"projects/{self.gcp_project_id}/locations/global/collections/default_collection"
                f"/dataStores/{self.vertex_search_data_store_id}/servingConfigs/default_config"
            )
            search_query = f"{destination_code} {query}".strip() if destination_code else query
            response = client.search(
                request={
                    "serving_config": serving_config,
                    "query": search_query,
                    "page_size": top_k,
                }
            )
            snippets: list[dict[str, Any]] = []
            for idx, item in enumerate(response.results):
                struct_data = dict(item.document.struct_data)
                snippets.append(
                    {
                        "doc_id": item.document.id or f"vertex-doc-{idx}",
                        "destination_code": struct_data.get(
                            "destination_code", destination_code or "LIS"
                        ),
                        "title": struct_data.get("title", "Vertex AI Travel Guide"),
                        "summary": struct_data.get("summary", ""),
                        "daily_food_estimate_usd": float(
                            struct_data.get("daily_food_estimate_usd", 50.0)
                        ),
                        "daily_transit_estimate_usd": float(
                            struct_data.get("daily_transit_estimate_usd", 12.0)
                        ),
                        "relevance_score": round(max(0.1, 1.0 - idx * 0.1), 3),
                    }
                )
            return snippets
        except Exception:
            return None

    def search_destination_guides(
        self,
        query: str,
        *,
        destination_code: str | None = None,
        top_k: int = 3,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Search destination guides via Vertex AI Search or persistent SQLite vector index."""
        vertex_hits = self._search_vertex_ai(query, destination_code, top_k)
        if vertex_hits is not None:
            return "vertex_ai_search", vertex_hits

        if destination_code:
            rows = self._conn.execute(
                "SELECT * FROM destination_guides WHERE destination_code = ?",
                (destination_code,),
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM destination_guides").fetchall()

        query_vec = _term_vector(f"{destination_code or ''} {query}")
        scored: list[dict[str, Any]] = []
        for row in rows:
            doc_vec = json.loads(row["vector_json"])
            score = _cosine_similarity(query_vec, doc_vec)
            # Small boost when caller explicitly filters to the matching destination.
            if destination_code and row["destination_code"] == destination_code:
                score = min(1.0, score + 0.25)
            scored.append(
                {
                    "doc_id": row["doc_id"],
                    "destination_code": row["destination_code"],
                    "title": row["title"],
                    "summary": row["summary"],
                    "daily_food_estimate_usd": row["daily_food_estimate_usd"],
                    "daily_transit_estimate_usd": row["daily_transit_estimate_usd"],
                    "relevance_score": round(score, 4),
                }
            )
        scored.sort(key=lambda item: item["relevance_score"], reverse=True)
        return "sqlite_knowledge_store", scored[:top_k]

    def close(self) -> None:
        self._conn.close()


class SlidingWindowCompactor:
    """Deterministic token-budget & sliding-window history compactor.

    Complements ADK's ``EventsCompactionConfig`` (which runs inside ``App`` at
    runtime) by providing a testable, token-aware sliding-window summarizer for
    offline pipelines and regression tests.
    """

    def __init__(self, *, max_tokens: int = 2000, overlap_turns: int = 2) -> None:
        self.max_tokens = max_tokens
        self.overlap_turns = overlap_turns

    @staticmethod
    def estimate_tokens(text: str) -> int:
        return max(1, math.ceil(len(text) / 4))

    def compact_history(self, turns: list[dict[str, str]]) -> dict[str, Any]:
        """Compact older conversation turns when estimated token count exceeds ``max_tokens``."""
        total_tokens = sum(
            self.estimate_tokens(f"{t.get('role', '')}:{t.get('content', '')}") for t in turns
        )
        if total_tokens <= self.max_tokens or len(turns) <= self.overlap_turns:
            return {
                "compacted": False,
                "original_turn_count": len(turns),
                "retained_turns": turns,
                "summary": None,
                "estimated_tokens": total_tokens,
            }

        older_turns = turns[: -self.overlap_turns]
        recent_turns = turns[-self.overlap_turns :]
        summary_lines = [
            f"- {turn.get('role', 'unknown')}: {turn.get('content', '')[:120].strip()}"
            for turn in older_turns
        ]
        summary_text = "Compacted session summary:\n" + "\n".join(summary_lines)
        retained = [{"role": "system", "content": summary_text}, *recent_turns]
        new_tokens = sum(
            self.estimate_tokens(f"{t.get('role', '')}:{t.get('content', '')}") for t in retained
        )
        return {
            "compacted": True,
            "original_turn_count": len(turns),
            "retained_turns": retained,
            "summary": summary_text,
            "estimated_tokens": new_tokens,
        }
