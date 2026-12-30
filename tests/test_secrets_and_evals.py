"""Tests for Infrastructure & CI/CD: Secret Manager loading, zero hardcoded keys, and golden evals."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals.run_evals import run_offline_golden_regression
from travel_budget_agent.config import SecretManagerProvider, SecretResolutionError

REPO_ROOT = Path(__file__).resolve().parent.parent

_SECRET_LEAK_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
    re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----"),
    re.compile(r"\bcorp\.google\.com\b"),
)


def test_secret_manager_provider_prefers_gcp_secret_manager_and_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_payload = SimpleNamespace(payload=SimpleNamespace(data=b"resolved-from-sm"))
    fake_client = SimpleNamespace(access_secret_version=lambda request: fake_payload)
    provider = SecretManagerProvider(gcp_project_id="demo-project", client=fake_client)

    val = provider.get_secret("tripledger-google-api-key", env_var="GOOGLE_API_KEY")
    assert val == "resolved-from-sm"

    # Local env fallback when no GCP project is set.
    monkeypatch.setenv("TEST_LOCAL_SECRET_ENV", "local-dev-value")
    local_provider = SecretManagerProvider(gcp_project_id=None)
    assert (
        local_provider.get_secret("missing-secret", env_var="TEST_LOCAL_SECRET_ENV")
        == "local-dev-value"
    )

    with pytest.raises(SecretResolutionError):
        local_provider.get_secret("missing-secret", env_var="UNSET_VAR_XYZ", required=True)


def test_repository_has_no_hardcoded_secrets_or_internal_urls() -> None:
    scan_dirs = [
        REPO_ROOT / "travel_budget_agent",
        REPO_ROOT / "deploy",
        REPO_ROOT / "evals",
        REPO_ROOT / "terraform",
    ]
    for directory in scan_dirs:
        for file_path in directory.rglob("*"):
            if not file_path.is_file() or file_path.suffix in {".pyc", ".db"}:
                continue
            text = file_path.read_text(encoding="utf-8")
            for pattern in _SECRET_LEAK_PATTERNS:
                assert not pattern.search(text), (
                    f"Potential secret or internal reference matched in {file_path}"
                )


def test_offline_golden_dataset_regression_suite_passes() -> None:
    report = run_offline_golden_regression()
    assert report["overall_passed"] is True, f"Golden eval failed: {report}"
    assert report["passed_cases"] == report["total_cases"]
