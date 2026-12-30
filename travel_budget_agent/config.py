"""Application configuration, Secret Manager integration, and strategic model routing.

All credentials and sensitive connection strings are resolved through
``SecretManagerProvider`` (Google Cloud Secret Manager in cloud environments,
with environment-variable fallback strictly for local development). No API keys
or passwords are ever hardcoded in source code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Literal

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


TaskComplexity = Literal[
    "coordinator_routing",
    "fast_research",
    "event_summarization",
    "self_evaluation",
    "budget_optimization",
    "booking_execution",
]


@dataclass(frozen=True)
class ModelRoutingDecision:
    """Explicit record explaining why a particular Gemini model was selected."""

    task_type: TaskComplexity
    selected_model: str
    tier: Literal["flash", "pro"]
    rationale: str


class SecretResolutionError(RuntimeError):
    """Raised when a required secret cannot be loaded from Secret Manager or env."""


class SecretManagerProvider:
    """Secure secret loader backed by Google Cloud Secret Manager with local env fallback.

    Resolution order:
    1. In-memory cache (avoids redundant Secret Manager RPCs).
    2. Google Cloud Secret Manager (``projects/{project}/secrets/{id}/versions/{version}``)
       when ``gcp_project_id`` is configured and the Secret Manager client is available.
    3. Local environment variable fallback (for local development and CI tests only).
    """

    def __init__(
        self,
        gcp_project_id: str | None = None,
        client: Any | None = None,
    ) -> None:
        self.gcp_project_id = gcp_project_id or os.getenv("GCP_PROJECT_ID") or None
        self._client = client
        self._cache: dict[str, str] = {}

    def _get_client(self) -> Any | None:
        if self._client is not None:
            return self._client
        if not self.gcp_project_id:
            return None
        try:
            from google.cloud import secretmanager

            self._client = secretmanager.SecretManagerServiceClient()
            return self._client
        except Exception:
            return None

    def get_secret(
        self,
        secret_id: str,
        *,
        env_var: str | None = None,
        version: str = "latest",
        required: bool = False,
    ) -> str | None:
        """Fetch a secret value securely from Secret Manager or local env fallback.

        Args:
            secret_id: Secret name registered in Google Cloud Secret Manager.
            env_var: Optional environment variable name for local development fallback.
            version: Secret version identifier (defaults to ``"latest"``).
            required: If True, raises ``SecretResolutionError`` when unavailable.

        Returns:
            The resolved secret string, or ``None`` if optional and unavailable.
        """
        cache_key = f"{secret_id}:{version}:{env_var or ''}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        # 1. Prefer Google Cloud Secret Manager whenever GCP_PROJECT_ID is configured.
        client = self._get_client()
        if client is not None and self.gcp_project_id:
            resource_name = (
                f"projects/{self.gcp_project_id}/secrets/{secret_id}/versions/{version}"
            )
            try:
                response = client.access_secret_version(request={"name": resource_name})
                value = response.payload.data.decode("utf-8").strip()
                if value:
                    self._cache[cache_key] = value
                    return value
            except Exception:
                # Fall back to environment variable if running in hybrid/local mode.
                pass

        # 2. Local development / CI environment variable fallback.
        if env_var:
            env_value = os.getenv(env_var, "").strip()
            if env_value:
                self._cache[cache_key] = env_value
                return env_value

        if required:
            raise SecretResolutionError(
                f"Unable to resolve required secret '{secret_id}' from Secret Manager "
                f"(project={self.gcp_project_id!r}) or environment variable '{env_var}'."
            )
        return None


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class AppSettings:
    """Centralized, dual-mode application configuration."""

    app_name: str = "travel_budget_agent"
    environment: str = field(default_factory=lambda: os.getenv("TRIPLEDGER_ENV", "local"))
    gcp_project_id: str | None = field(
        default_factory=lambda: os.getenv("GCP_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT") or None
    )
    gcp_location: str = field(
        default_factory=lambda: os.getenv("GCP_LOCATION") or os.getenv("GOOGLE_CLOUD_LOCATION") or "us-central1"
    )
    agent_engine_id: str | None = field(
        default_factory=lambda: os.getenv("AGENT_ENGINE_ID") or None
    )
    vertex_search_data_store_id: str | None = field(
        default_factory=lambda: os.getenv("VERTEX_SEARCH_DATA_STORE_ID") or None
    )
    model_armor_template_id: str | None = field(
        default_factory=lambda: os.getenv("MODEL_ARMOR_TEMPLATE_ID") or None
    )

    # Secret Manager resource IDs (no plaintext credentials stored here)
    google_api_key_secret_id: str = field(
        default_factory=lambda: os.getenv("GOOGLE_API_KEY_SECRET_ID", "tripledger-google-api-key")
    )
    session_db_url_secret_id: str = field(
        default_factory=lambda: os.getenv("SESSION_DB_URL_SECRET_ID", "tripledger-session-db-url")
    )

    # Persistence defaults (overridable via Secret Manager / env)
    session_db_url: str = field(
        default_factory=lambda: os.getenv(
            "SESSION_DB_URL", "sqlite+aiosqlite:///./data/trip_ledger_sessions.db"
        )
    )
    knowledge_db_path: str = field(
        default_factory=lambda: os.getenv("KNOWLEDGE_DB_PATH", "./data/trip_ledger_knowledge.db")
    )

    # Strategic model routing tiers
    fast_model: str = field(default_factory=lambda: os.getenv("FAST_MODEL", "gemini-2.5-flash"))
    reasoning_model: str = field(
        default_factory=lambda: os.getenv("REASONING_MODEL", "gemini-2.5-pro")
    )

    # HITL and policy guardrails
    hitl_approval_threshold_usd: float = field(
        default_factory=lambda: float(os.getenv("HITL_APPROVAL_THRESHOLD_USD", "250.0"))
    )
    max_single_booking_usd: float = field(
        default_factory=lambda: float(os.getenv("MAX_SINGLE_BOOKING_USD", "15000.0"))
    )

    # Context compaction & caching
    compaction_interval: int = field(
        default_factory=lambda: int(os.getenv("COMPACTION_INTERVAL", "4"))
    )
    compaction_overlap_size: int = field(
        default_factory=lambda: int(os.getenv("COMPACTION_OVERLAP_SIZE", "1"))
    )
    context_cache_min_tokens: int = field(
        default_factory=lambda: int(os.getenv("CONTEXT_CACHE_MIN_TOKENS", "2048"))
    )
    context_cache_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("CONTEXT_CACHE_TTL_SECONDS", "600"))
    )

    # Observability & PII scrubbing
    enable_cloud_dlp: bool = field(default_factory=lambda: _env_bool("ENABLE_CLOUD_DLP", False))
    enable_cloud_trace: bool = field(
        default_factory=lambda: _env_bool("ENABLE_CLOUD_TRACE", False)
    )
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))

    def resolve_secrets(self, provider: SecretManagerProvider | None = None) -> None:
        """Hydrate runtime credentials from Secret Manager without hardcoding secrets."""
        secrets = provider or SecretManagerProvider(gcp_project_id=self.gcp_project_id)

        api_key = secrets.get_secret(
            self.google_api_key_secret_id,
            env_var="GOOGLE_API_KEY",
            required=False,
        )
        if api_key and not os.getenv("GOOGLE_API_KEY"):
            os.environ["GOOGLE_API_KEY"] = api_key

        db_url = secrets.get_secret(
            self.session_db_url_secret_id,
            env_var="SESSION_DB_URL",
            required=False,
        )
        if db_url:
            self.session_db_url = db_url


class ModelRouter:
    """Strategic model router selecting Flash vs. Pro tiers by task complexity.

    - **Flash tier (``gemini-2.5-flash``):** Low-latency routing, catalog search,
      event compaction summarization, lightweight self-evaluation, and booking
      state verification.
    - **Pro tier (``gemini-2.5-pro``):** Multi-constraint itinerary synthesis,
      budget reallocation, and cost-vs-comfort trade-off planning, or any task
      exceeding the high-context complexity threshold.
    """

    PRO_TASKS: frozenset[TaskComplexity] = frozenset({"budget_optimization"})
    COMPLEX_TOKEN_THRESHOLD: int = 12_000

    def __init__(self, settings: AppSettings) -> None:
        self._settings = settings

    def select_model(
        self,
        task_type: TaskComplexity,
        *,
        estimated_tokens: int = 0,
        multi_constraint: bool = False,
    ) -> ModelRoutingDecision:
        """Return the optimal Gemini model and rationale for a given workload."""
        if (
            task_type in self.PRO_TASKS
            or multi_constraint
            or estimated_tokens >= self.COMPLEX_TOKEN_THRESHOLD
        ):
            return ModelRoutingDecision(
                task_type=task_type,
                selected_model=self._settings.reasoning_model,
                tier="pro",
                rationale=(
                    f"Selected Pro tier ({self._settings.reasoning_model}) for high-reasoning "
                    f"task '{task_type}' (estimated_tokens={estimated_tokens}, "
                    f"multi_constraint={multi_constraint})."
                ),
            )
        return ModelRoutingDecision(
            task_type=task_type,
            selected_model=self._settings.fast_model,
            tier="flash",
            rationale=(
                f"Selected Flash tier ({self._settings.fast_model}) for low-latency "
                f"task '{task_type}' (estimated_tokens={estimated_tokens})."
            ),
        )


def get_settings() -> AppSettings:
    """Create and hydrate an ``AppSettings`` instance."""
    settings = AppSettings()
    settings.resolve_secrets()
    return settings
