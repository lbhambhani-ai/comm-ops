from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from config import INTERCOM_CONCURRENCY, TEAM_INBOX_BY_LABEL


class IntercomClient:
    def __init__(self, api_key: str | None = None, concurrency: int = INTERCOM_CONCURRENCY) -> None:
        self.api_key = api_key or os.getenv("INTERCOM_API_KEY")
        if not self.api_key:
            raise RuntimeError("INTERCOM_API_KEY is required")
        self._semaphore = asyncio.Semaphore(concurrency)
        self._client = httpx.AsyncClient(
            base_url="https://api.intercom.io",
            timeout=httpx.Timeout(30.0),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Intercom-Version": "2.11",
            },
        )

    async def __aenter__(self) -> "IntercomClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def search_conversations(self, start_ts: int, end_ts: int, team_inbox: str) -> list[dict[str, Any]]:
        conversations: list[dict[str, Any]] = []
        starting_after: str | None = None
        while True:
            payload = _search_payload(start_ts, end_ts, team_inbox, starting_after)
            data = await self._post("/conversations/search", payload)
            conversations.extend(data.get("conversations", []))
            pages = data.get("pages") or {}
            starting_after = pages.get("next", {}).get("starting_after")
            if not starting_after:
                return conversations

    async def get_conversation(self, conversation_id: str) -> dict[str, Any]:
        return await self._get(f"/conversations/{conversation_id}")

    async def close_conversation(self, conversation_id: str, message: str) -> dict[str, Any]:
        payload = {
            "type": "admin",
            "admin_id": os.getenv("INTERCOM_ADMIN_ID"),
            "message_type": "close",
            "body": message,
        }
        return await self._post(f"/conversations/{conversation_id}/reply", payload)

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError, RuntimeError)),
        wait=wait_exponential(multiplier=1, min=1, max=30),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    async def _get(self, path: str) -> dict[str, Any]:
        async with self._semaphore:
            response = await self._client.get(path)
            await _maybe_wait_rate_limit(response)
            response.raise_for_status()
            return response.json()

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError, RuntimeError)),
        wait=wait_exponential(multiplier=1, min=1, max=30),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    async def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._semaphore:
            response = await self._client.post(path, json=payload)
            await _maybe_wait_rate_limit(response)
            response.raise_for_status()
            return response.json()


def _search_payload(start_ts: int, end_ts: int, team_inbox: str, starting_after: str | None) -> dict[str, Any]:
    inbox_id = TEAM_INBOX_BY_LABEL.get(team_inbox, None)
    inbox_value = inbox_id.inbox_id if inbox_id else team_inbox.split("-")[-1].strip()
    filters: list[dict[str, Any]] = [
        {"field": "created_at", "operator": ">", "value": start_ts},
        {"field": "created_at", "operator": "<", "value": end_ts},
        {"field": "state", "operator": "=", "value": "open"},
    ]
    if inbox_value != "0":
        filters.append({"field": "team_assignee_id", "operator": "=", "value": inbox_value})

    payload: dict[str, Any] = {
        "query": {"operator": "AND", "value": filters},
        "pagination": {"per_page": 150},
    }
    if starting_after:
        payload["pagination"]["starting_after"] = starting_after
    return payload


async def _maybe_wait_rate_limit(response: httpx.Response) -> None:
    if response.status_code != 429:
        return
    retry_after = response.headers.get("Retry-After")
    if retry_after and retry_after.isdigit():
        await asyncio.sleep(int(retry_after))
    raise RuntimeError("Intercom rate limit hit")
