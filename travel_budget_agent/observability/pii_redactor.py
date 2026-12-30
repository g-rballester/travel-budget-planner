"""Active PII scrubbing pipeline powered by Google Cloud DLP with local regex fallback.

All structured logs, OpenTelemetry span attributes, and long-term memory records
pass through ``PiiRedactor`` prior to emission or persistence so sensitive data
(emails, phone numbers, credit cards, passport numbers, SSNs, API keys) is never
stored in plaintext.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Ordered deterministic scrubbing patterns (highest specificity first).
_LOCAL_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "API_KEY",
        re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[A-Za-z0-9]{16,})\b"),
    ),
    (
        "CREDIT_CARD_NUMBER",
        re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
    ),
    (
        "US_SOCIAL_SECURITY_NUMBER",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    ),
    (
        "EMAIL_ADDRESS",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    ),
    (
        "PASSPORT",
        re.compile(r"(?i)\b(?:passport(?:\s*(?:no|num|number|#|:))?\s*[:#]?\s*)([A-Z0-9]{6,12})\b"),
    ),
    (
        "PHONE_NUMBER",
        re.compile(r"(?<!\w)(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}\b"),
    ),
)

CLOUD_DLP_INFO_TYPES: tuple[str, ...] = (
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "CREDIT_CARD_NUMBER",
    "PASSPORT",
    "US_SOCIAL_SECURITY_NUMBER",
    "IBAN_CODE",
)


@dataclass(frozen=True)
class RedactionResult:
    """Outcome of redacting a text string."""

    redacted_text: str
    redaction_count: int
    detected_types: list[str] = field(default_factory=list)
    backend: str = "local_regex"


def _passes_luhn(raw_digits: str) -> bool:
    """Verify candidate payment card sequences using the Luhn checksum."""
    digits = [int(ch) for ch in raw_digits if ch.isdigit()]
    if not (13 <= len(digits) <= 19):
        return False
    checksum = 0
    parity = len(digits) % 2
    for idx, digit in enumerate(digits):
        if idx % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


class PiiRedactor:
    """Scrubs sensitive PII via Google Cloud Sensitive Data Protection (DLP) or local rules."""

    def __init__(
        self,
        *,
        gcp_project_id: str | None = None,
        enable_cloud_dlp: bool = False,
        dlp_client: Any | None = None,
    ) -> None:
        self.gcp_project_id = gcp_project_id
        self.enable_cloud_dlp = enable_cloud_dlp
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any | None:
        if self._dlp_client is not None:
            return self._dlp_client
        if not (self.enable_cloud_dlp and self.gcp_project_id):
            return None
        try:
            from google.cloud import dlp_v2

            self._dlp_client = dlp_v2.DlpServiceClient()
            return self._dlp_client
        except Exception:
            return None

    def _redact_via_cloud_dlp(self, text: str) -> RedactionResult | None:
        """Invoke Google Cloud DLP ``deidentify_content`` when cloud mode is enabled."""
        client = self._get_dlp_client()
        if client is None or not self.gcp_project_id:
            return None

        parent = f"projects/{self.gcp_project_id}/locations/global"
        inspect_config = {
            "info_types": [{"name": info_type} for info_type in CLOUD_DLP_INFO_TYPES],
        }
        deidentify_config = {
            "info_type_transformations": {
                "transformations": [
                    {
                        "primitive_transformation": {
                            "replace_with_info_type_config": {}
                        }
                    }
                ]
            }
        }
        try:
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            redacted = response.item.value
            summaries = getattr(getattr(response, "overview", None), "transformation_summaries", [])
            detected: list[str] = []
            count = 0
            for summary in summaries:
                info_type_name = getattr(getattr(summary, "info_type", None), "name", None)
                if info_type_name:
                    detected.append(info_type_name)
                for result in getattr(summary, "results", []):
                    count += int(getattr(result, "count", 0))
            if count == 0 and redacted != text:
                count = 1
            return RedactionResult(
                redacted_text=redacted,
                redaction_count=count,
                detected_types=sorted(set(detected)),
                backend="google_cloud_dlp",
            )
        except Exception:
            return None

    def _redact_locally(self, text: str) -> RedactionResult:
        """Apply deterministic local PII redaction as fallback or defense-in-depth."""
        redacted = text
        detected: set[str] = set()
        total_replacements = 0

        for info_type, pattern in _LOCAL_PII_PATTERNS:
            if info_type == "CREDIT_CARD_NUMBER":

                def _replace_card(match: re.Match[str]) -> str:
                    nonlocal total_replacements
                    candidate = match.group(0)
                    if _passes_luhn(candidate):
                        detected.add("CREDIT_CARD_NUMBER")
                        total_replacements += 1
                        return "[REDACTED_CREDIT_CARD_NUMBER]"
                    return candidate

                redacted = pattern.sub(_replace_card, redacted)
            elif info_type == "PASSPORT":

                def _replace_passport(match: re.Match[str]) -> str:
                    nonlocal total_replacements
                    detected.add("PASSPORT")
                    total_replacements += 1
                    prefix = match.group(0)[: match.start(1) - match.start(0)]
                    return f"{prefix}[REDACTED_PASSPORT]"

                redacted = pattern.sub(_replace_passport, redacted)
            else:
                redacted, count = pattern.subn(f"[REDACTED_{info_type}]", redacted)
                if count > 0:
                    detected.add(info_type)
                    total_replacements += count

        return RedactionResult(
            redacted_text=redacted,
            redaction_count=total_replacements,
            detected_types=sorted(detected),
            backend="local_regex",
        )

    def redact_text(self, text: str) -> RedactionResult:
        """Scrub PII from a text string, applying Cloud DLP first if enabled."""
        if not text:
            return RedactionResult(redacted_text=text, redaction_count=0)

        cloud_result = self._redact_via_cloud_dlp(text)
        if cloud_result is not None:
            # Defense-in-depth: also scrub any API tokens not covered by standard DLP types.
            local_pass = self._redact_locally(cloud_result.redacted_text)
            return RedactionResult(
                redacted_text=local_pass.redacted_text,
                redaction_count=cloud_result.redaction_count + local_pass.redaction_count,
                detected_types=sorted(
                    set(cloud_result.detected_types) | set(local_pass.detected_types)
                ),
                backend="google_cloud_dlp",
            )
        return self._redact_locally(text)

    def redact_payload(self, value: Any) -> Any:
        """Recursively redact PII across nested dicts, lists, tuples, and strings."""
        if isinstance(value, str):
            return self.redact_text(value).redacted_text
        if isinstance(value, dict):
            return {str(k): self.redact_payload(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_payload(item) for item in value)
        return value
