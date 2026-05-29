from __future__ import annotations

from config import CLOSE_MESSAGE, DUPLICATE_AUTO_CLOSE_THRESHOLD
from pipeline.intercom_client import IntercomClient
from pipeline.models import DuplicateDetectionResult, LegalThreat


async def auto_close_duplicates(
    duplicate_results: list[DuplicateDetectionResult],
    legal_threats: list[LegalThreat],
) -> list[str]:
    blocked_ids = {threat.conversation_id for threat in legal_threats}
    close_ids: list[str] = []
    for result in duplicate_results:
        for group in result.duplicate_groups:
            if group.confidence < DUPLICATE_AUTO_CLOSE_THRESHOLD:
                continue
            close_ids.extend([conversation_id for conversation_id in group.duplicate_ids if conversation_id not in blocked_ids])

    if not close_ids:
        return []

    async with IntercomClient() as client:
        for conversation_id in close_ids:
            await client.close_conversation(conversation_id, CLOSE_MESSAGE)
    return close_ids
