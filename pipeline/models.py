from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


RunStatus = Literal["queued", "running", "done", "failed"]


class ConversationRecord(BaseModel):
    conversation_id: str
    user_id: str
    name: str | None = None
    email: str | None = None
    created_at: int
    subject: str | None = None
    body: str = ""
    messages: list[str] = Field(default_factory=list)
    normalized_text: str = ""
    embedding: list[float] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class DuplicateGroup(BaseModel):
    primary_conversation_id: str
    duplicate_ids: list[str]
    confidence: float
    reason: str


class DuplicateDetectionResult(BaseModel):
    user_id: str
    analysis_summary: str
    duplicate_groups: list[DuplicateGroup] = Field(default_factory=list)
    unique_conversations: list[str] = Field(default_factory=list)


class LegalThreat(BaseModel):
    conversation_id: str
    user_id: str
    threat_type: str
    severity: Literal["low", "medium", "high"]
    excerpt: str
    confidence: float
    detected_by: list[str] = Field(default_factory=list)


class RunLog(BaseModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    run_id: str
    level: Literal["info", "warn", "error"]
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class RunState(BaseModel):
    run_id: str
    start_ts: int
    end_ts: int
    team_inbox: str
    submitted_at: datetime
    status: RunStatus = "queued"
    current_stage: str | None = None
    stage_timings: dict[str, float] = Field(default_factory=dict)
    counts: dict[str, int] = Field(
        default_factory=lambda: {
            "conversations": 0,
            "users": 0,
            "duplicate_groups": 0,
            "duplicates_to_close": 0,
            "legal_threats": 0,
            "review_items": 0,
        }
    )
    error: str | None = None
    logs: list[RunLog] = Field(default_factory=list)
    completed_at: datetime | None = None
