from __future__ import annotations

import asyncio

from pipeline.intercom_client import IntercomClient


async def fetch_full_conversations(start_ts: int, end_ts: int, team_inbox: str) -> list[dict]:
    async with IntercomClient() as client:
        summaries = await client.search_conversations(start_ts, end_ts, team_inbox)
        conversation_ids = [str(item.get("id") or item.get("conversation_id")) for item in summaries]
        conversation_ids = [conversation_id for conversation_id in conversation_ids if conversation_id]
        return await asyncio.gather(*(client.get_conversation(conversation_id) for conversation_id in conversation_ids))
