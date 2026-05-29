from __future__ import annotations

import re
from typing import Awaitable, Callable

from config import LEGAL_THREAT_THRESHOLD
from pipeline.models import ConversationRecord, LegalThreat

LlmLegalVerifier = Callable[[ConversationRecord, list[str]], Awaitable[LegalThreat | None]]


LEGAL_PATTERNS: list[tuple[str, str, str, re.Pattern[str]]] = [
    ("legal_action", "high", "lawyer_lawsuit", re.compile(r"\b(attorney|lawyer|lawsuit|sue|suing|class action|legal action|court)\b", re.I)),
    ("agency_report", "high", "agency", re.compile(r"\b(eeoc|dol|osha|nlrb|labor board|labor commissioner|attorney general)\b", re.I)),
    ("wage_claim", "high", "wage_claim", re.compile(r"\b(wage theft|unpaid wages|minimum wage|overtime violation|misclassification)\b", re.I)),
    ("discrimination", "high", "discrimination", re.compile(r"\b(discrimination|harassment|retaliation|hostile work environment|ada|title vii)\b", re.I)),
    ("media_escalation", "medium", "media", re.compile(r"\b(bbb|yelp|news|media|social media|viral)\b", re.I)),
]


async def detect_legal_threats(
    conversations: list[ConversationRecord],
    embeddings: dict[str, list[float]],
    llm_verifier: LlmLegalVerifier | None,
) -> list[LegalThreat]:
    del embeddings  # Reserved for exemplar-similarity detection in the full pipeline.
    threats: list[LegalThreat] = []
    for record in conversations:
        hits = _regex_hits(record.body or record.normalized_text)
        if not hits:
            continue

        if llm_verifier:
            verified = await llm_verifier(record, [hit[2] for hit in hits])
            if verified and verified.confidence >= LEGAL_THREAT_THRESHOLD:
                threats.append(verified)
            continue

        threat_type, severity, detected_by, match_text = hits[0]
        threats.append(
            LegalThreat(
                conversation_id=record.conversation_id,
                user_id=record.user_id,
                threat_type=threat_type,
                severity=severity,
                excerpt=_excerpt(record.body or record.normalized_text, match_text),
                confidence=max(LEGAL_THREAT_THRESHOLD, 0.82),
                detected_by=[detected_by],
            )
        )
    return threats


def _regex_hits(text: str) -> list[tuple[str, str, str, str]]:
    return [
        (threat_type, severity, detected_by, match.group(0))
        for threat_type, severity, detected_by, pattern in LEGAL_PATTERNS
        if (match := pattern.search(text))
    ]


def _excerpt(text: str, match_text: str, radius: int = 90) -> str:
    index = text.lower().find(match_text.lower())
    if index == -1:
        return text[: radius * 2].strip()
    start = max(0, index - radius)
    end = min(len(text), index + len(match_text) + radius)
    return text[start:end].strip()
