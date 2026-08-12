"""LLM classifier with deterministic heuristic fallback.

Production pattern: structured output when an API key is present,
never hard-fail the graph if the LLM is down — degrade gracefully.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

import httpx
import structlog

from triage_ai.config import Settings

log = structlog.get_logger(__name__)

Severity = Literal["low", "high"]

HIGH_KEYWORDS = (
    "down",
    "500",
    "outage",
    "data loss",
    "severely",
    "cannot pay",
    "can't pay",
    "p0",
    "critical",
    "unavailable",
)


def heuristic_classify(description: str, metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    desc = description.lower()
    keyword_hit = any(k in desc for k in HIGH_KEYWORDS)
    error_rate = float((metrics or {}).get("error_rate", 0.0))
    high = keyword_hit or error_rate >= 0.15
    severity: Severity = "high" if high else "low"
    reasons: list[str] = []
    if keyword_hit:
        reasons.append("incident language matches high-severity keywords")
    if error_rate >= 0.15:
        reasons.append(f"elevated error_rate={error_rate:.0%}")
    if not reasons:
        reasons.append("no outage signals detected")
    return {
        "severity": severity,
        "confidence": 0.72 if high else 0.65,
        "rationale": "; ".join(reasons),
        "provider": "heuristic",
    }


async def llm_classify(
    settings: Settings,
    *,
    description: str,
    affected_service: str,
    metrics: dict[str, Any] | None,
) -> dict[str, Any]:
    if not settings.llm_enabled or not settings.openai_api_key:
        return heuristic_classify(description, metrics)

    system = (
        "You are an SRE triage classifier. "
        "Respond ONLY with JSON: "
        '{"severity":"low"|"high","confidence":0-1,"rationale":"short"}'
    )
    user = json.dumps(
        {
            "description": description,
            "affected_service": affected_service,
            "metrics": metrics or {},
        }
    )
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{settings.openai_base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.openai_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings.openai_model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            severity = parsed.get("severity", "low")
            if severity not in ("low", "high"):
                severity = "high" if "high" in str(severity).lower() else "low"
            return {
                "severity": severity,
                "confidence": float(parsed.get("confidence", 0.8)),
                "rationale": str(parsed.get("rationale", "")),
                "provider": "llm",
            }
    except Exception as exc:
        log.warning("llm_classify_failed_falling_back", error=str(exc))
        out = heuristic_classify(description, metrics)
        out["rationale"] = f"llm unavailable ({exc}); {out['rationale']}"
        out["provider"] = "heuristic_fallback"
        return out


def sync_classify(
    settings: Settings,
    *,
    description: str,
    affected_service: str,
    metrics: dict[str, Any] | None,
) -> dict[str, Any]:
    """Sync wrapper used inside LangGraph nodes (graph invoke is sync)."""
    if not settings.llm_enabled or not settings.openai_api_key:
        return heuristic_classify(description, metrics)

    # Keep node code sync: run a short blocking HTTP call.
    system = (
        "You are an SRE triage classifier. "
        "Respond ONLY with JSON: "
        '{"severity":"low"|"high","confidence":0-1,"rationale":"short"}'
    )
    user = json.dumps(
        {
            "description": description,
            "affected_service": affected_service,
            "metrics": metrics or {},
        }
    )
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                f"{settings.openai_base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.openai_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings.openai_model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            # tolerate accidental markdown fences
            content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M)
            parsed = json.loads(content)
            severity = parsed.get("severity", "low")
            if severity not in ("low", "high"):
                severity = "high" if "high" in str(severity).lower() else "low"
            return {
                "severity": severity,
                "confidence": float(parsed.get("confidence", 0.8)),
                "rationale": str(parsed.get("rationale", "")),
                "provider": "llm",
            }
    except Exception as exc:
        log.warning("llm_classify_failed_falling_back", error=str(exc))
        out = heuristic_classify(description, metrics)
        out["rationale"] = f"llm unavailable ({exc}); {out['rationale']}"
        out["provider"] = "heuristic_fallback"
        return out
