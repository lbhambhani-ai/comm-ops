from __future__ import annotations

import os

import httpx
from pydantic import BaseModel

from pipeline.models import ConversationRecord, LegalThreat


class DuplicateVerifierResponse(BaseModel):
    is_duplicate: bool
    confidence: float
    reason: str


class LegalThreatVerifierResponse(BaseModel):
    is_legal_threat: bool
    threat_type: str
    severity: str
    excerpt: str
    confidence: float


class LlmVerifier:
    def __init__(self, webhook_url: str | None = None, token: str | None = None) -> None:
        self.webhook_url = webhook_url or os.getenv("N8N_LLM_WEBHOOK_URL")
        self.token = token or os.getenv("N8N_LLM_WEBHOOK_TOKEN")
        if not self.webhook_url:
            raise RuntimeError("N8N_LLM_WEBHOOK_URL is required because LLM calls run inside n8n")

    async def verify_duplicate(
        self,
        left: ConversationRecord,
        right: ConversationRecord,
        similarity: float,
    ) -> tuple[bool, float, str]:
        data = await self._post(
            {
                "task": "duplicate_verification",
                "similarity": similarity,
                "conversation_a": _conversation_payload(left),
                "conversation_b": _conversation_payload(right),
            }
        )
        result = DuplicateVerifierResponse.model_validate(data)
        return result.is_duplicate, result.confidence, result.reason

    async def verify_legal_threat(self, record: ConversationRecord, detected_by: list[str]) -> LegalThreat | None:
        data = await self._post(
            {
                "task": "legal_threat_confirmation",
                "detected_by": detected_by,
                "conversation": _conversation_payload(record),
            }
        )
        result = LegalThreatVerifierResponse.model_validate(data)
        if not result.is_legal_threat:
            return None
        return LegalThreat(
            conversation_id=record.conversation_id,
            user_id=record.user_id,
            threat_type=result.threat_type,
            severity=result.severity,  # type: ignore[arg-type]
            excerpt=result.excerpt,
            confidence=result.confidence,
            detected_by=["llm", *detected_by],
        )

    async def _post(self, payload: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(self.webhook_url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
        if "output" in data and isinstance(data["output"], dict):
            return data["output"]
        return data


def _conversation_payload(record: ConversationRecord) -> dict:
    return {
        "conversation_id": record.conversation_id,
        "user_id": record.user_id,
        "created_at": record.created_at,
        "subject": record.subject,
        "body": record.body,
        "messages": record.messages,
    }
