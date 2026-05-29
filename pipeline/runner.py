from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import TypeVar

from pipeline.auto_closer import auto_close_duplicates
from pipeline.duplicate_detector import detect_duplicate_groups
from pipeline.embedder import Embedder
from pipeline.fetcher import fetch_full_conversations
from pipeline.legal_threat_detector import detect_legal_threats
from pipeline.llm_verifier import LlmVerifier
from pipeline.log_bus import log_bus
from pipeline.models import ConversationRecord
from pipeline.preprocessor import preprocess_conversations
from pipeline.registry import RunRegistry
from pipeline.sheets_writer import SheetsWriter

T = TypeVar("T")


async def run_pipeline(run_id: str, registry: RunRegistry) -> None:
    registry.mark_running(run_id, "starting")
    await _log(registry, run_id, "info", "Pipeline started.")
    try:
        run = registry.get_run(run_id)
        if not run:
            raise RuntimeError(f"Unknown run_id: {run_id}")

        raw_conversations = await _timed(
            registry,
            run_id,
            "fetch",
            lambda: fetch_full_conversations(run.start_ts, run.end_ts, run.team_inbox),
        )
        records = await _timed(registry, run_id, "preprocess", lambda: _async(preprocess_conversations(raw_conversations)))
        registry.update_counts(
            run_id,
            conversations=len(records),
            users=len({record.user_id for record in records}),
        )

        embeddings = await _timed(registry, run_id, "embed", lambda: Embedder().embed_records(records))
        verifier = LlmVerifier()
        duplicate_results = await _timed(
            registry,
            run_id,
            "dedupe",
            lambda: _detect_duplicates_by_user(records, embeddings, verifier),
        )
        legal_threats = await _timed(
            registry,
            run_id,
            "legal",
            lambda: detect_legal_threats(records, embeddings, verifier.verify_legal_threat),
        )
        duplicate_candidates = _duplicate_candidate_rows(records)
        registry.update_counts(
            run_id,
            duplicate_groups=sum(len(result.duplicate_groups) for result in duplicate_results),
            legal_threats=len(legal_threats),
            review_items=sum(
                1
                for result in duplicate_results
                for group in result.duplicate_groups
                if group.confidence < 0.90
            ),
        )

        await _timed(
            registry,
            run_id,
            "write_sheets",
            lambda: _to_thread(
                SheetsWriter().write_results,
                duplicate_candidates,
                duplicate_results,
                legal_threats,
                registry.get_run(run_id),
            ),
        )
        closed_ids = await _timed(registry, run_id, "auto_close", lambda: auto_close_duplicates(duplicate_results, legal_threats))
        registry.update_counts(run_id, duplicates_to_close=len(closed_ids))
        registry.mark_done(run_id)
        await _log(registry, run_id, "info", "Pipeline finished.", {"closed": len(closed_ids)})
    except Exception as exc:  # pragma: no cover - defensive for background task.
        registry.mark_failed(run_id, str(exc))
        await _log(registry, run_id, "error", "Pipeline failed.", {"error": str(exc)})
        if os.getenv("GOOGLE_SA_JSON"):
            try:
                run = registry.get_run(run_id)
                if run:
                    await _to_thread(SheetsWriter().append_execution_history, run)
            except Exception:
                pass


async def _detect_duplicates_by_user(
    records: list[ConversationRecord],
    embeddings: dict[str, list[float]],
    verifier: LlmVerifier,
):
    grouped: dict[str, list[ConversationRecord]] = defaultdict(list)
    for record in records:
        grouped[record.user_id].append(record)
    tasks = [
        detect_duplicate_groups(user_records, embeddings, verifier.verify_duplicate)
        for user_records in grouped.values()
        if len(user_records) > 1
    ]
    return await asyncio.gather(*tasks) if tasks else []


def _duplicate_candidate_rows(records: list[ConversationRecord]) -> list[dict]:
    grouped: dict[str, list[ConversationRecord]] = defaultdict(list)
    for record in records:
        grouped[record.user_id].append(record)
    rows = []
    for user_id, user_records in grouped.items():
        if len(user_records) < 2:
            continue
        first = user_records[0]
        rows.append(
            {
                "user_id": user_id,
                "name": first.name,
                "email": first.email,
                "total_count": len(user_records),
                "conversations": [
                    {"id": record.conversation_id, "created_at": record.created_at}
                    for record in sorted(user_records, key=lambda item: item.created_at)
                ],
            }
        )
    return sorted(rows, key=lambda item: item["total_count"], reverse=True)


async def _timed(
    registry: RunRegistry,
    run_id: str,
    stage: str,
    fn: Callable[[], Awaitable[T]],
) -> T:
    registry.set_stage(run_id, stage)
    await _log(registry, run_id, "info", f"Starting {stage}.")
    started = time.perf_counter()
    result = await fn()
    seconds = time.perf_counter() - started
    registry.complete_stage(run_id, stage, seconds)
    await _log(registry, run_id, "info", f"Completed {stage}.", {"seconds": round(seconds, 3)})
    return result


async def _log(registry: RunRegistry, run_id: str, level: str, message: str, data: dict | None = None) -> None:
    log = registry.add_log(run_id, level, message, data)
    await log_bus.publish(log)


async def _async(value: T) -> T:
    return value


async def _to_thread(fn: Callable[..., T], *args) -> T:
    return await asyncio.to_thread(fn, *args)
