from __future__ import annotations

import itertools
import re
from collections import defaultdict
from typing import Awaitable, Callable

import numpy as np

from config import DUPLICATE_REVIEW_THRESHOLD, EMBED_DUPLICATE_FAST_PATH
from pipeline.models import ConversationRecord, DuplicateDetectionResult, DuplicateGroup

LlmDuplicateVerifier = Callable[
    [ConversationRecord, ConversationRecord, float],
    Awaitable[tuple[bool, float, str]],
]


async def detect_duplicate_groups(
    conversations: list[ConversationRecord],
    embeddings: dict[str, list[float]],
    llm_verifier: LlmDuplicateVerifier | None,
) -> DuplicateDetectionResult:
    if not conversations:
        return DuplicateDetectionResult(
            user_id="",
            analysis_summary="No conversations found.",
            unique_conversations=[],
        )

    user_id = conversations[0].user_id
    parent = {record.conversation_id: record.conversation_id for record in conversations}
    reasons: dict[tuple[str, str], tuple[float, str]] = {}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        root_left = find(left)
        root_right = find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    for left, right in itertools.combinations(conversations, 2):
        similarity = _cosine(embeddings.get(left.conversation_id), embeddings.get(right.conversation_id))
        same_reference = _has_conflicting_references(left, right)
        if similarity >= EMBED_DUPLICATE_FAST_PATH and not same_reference:
            union(left.conversation_id, right.conversation_id)
            reasons[(left.conversation_id, right.conversation_id)] = (
                similarity,
                "High semantic similarity and no conflicting shift/job/payment references.",
            )
            continue

        if similarity >= DUPLICATE_REVIEW_THRESHOLD and not same_reference and llm_verifier:
            is_duplicate, confidence, reason = await llm_verifier(left, right, similarity)
            if is_duplicate and confidence >= DUPLICATE_REVIEW_THRESHOLD:
                union(left.conversation_id, right.conversation_id)
                reasons[(left.conversation_id, right.conversation_id)] = (confidence, reason)

    grouped: dict[str, list[ConversationRecord]] = defaultdict(list)
    for record in conversations:
        grouped[find(record.conversation_id)].append(record)

    duplicate_groups: list[DuplicateGroup] = []
    unique_conversations: list[str] = []
    for group_records in grouped.values():
        if len(group_records) == 1:
            unique_conversations.append(group_records[0].conversation_id)
            continue

        ordered = sorted(group_records, key=lambda record: (record.created_at, record.conversation_id))
        primary = ordered[0]
        duplicates = [record.conversation_id for record in ordered[1:]]
        confidence, reason = _best_reason(ordered, reasons)
        duplicate_groups.append(
            DuplicateGroup(
                primary_conversation_id=primary.conversation_id,
                duplicate_ids=duplicates,
                confidence=round(confidence, 3),
                reason=reason,
            )
        )

    duplicate_groups.sort(key=lambda group: group.primary_conversation_id)
    unique_conversations.sort()
    summary = (
        f"Found {len(duplicate_groups)} duplicate group(s) for user {user_id}."
        if duplicate_groups
        else f"No duplicate groups found for user {user_id}."
    )
    return DuplicateDetectionResult(
        user_id=user_id,
        analysis_summary=summary,
        duplicate_groups=duplicate_groups,
        unique_conversations=unique_conversations,
    )


def _cosine(left: list[float] | None, right: list[float] | None) -> float:
    if not left or not right:
        return 0.0
    left_vec = np.array(left, dtype=float)
    right_vec = np.array(right, dtype=float)
    denom = float(np.linalg.norm(left_vec) * np.linalg.norm(right_vec))
    if denom == 0:
        return 0.0
    return float(np.dot(left_vec, right_vec) / denom)


def _best_reason(
    records: list[ConversationRecord],
    reasons: dict[tuple[str, str], tuple[float, str]],
) -> tuple[float, str]:
    best = (0.0, "Grouped by duplicate detection rules.")
    ids = [record.conversation_id for record in records]
    for left, right in itertools.combinations(ids, 2):
        candidate = reasons.get((left, right)) or reasons.get((right, left))
        if candidate and candidate[0] > best[0]:
            best = candidate
    return best


def _has_conflicting_references(left: ConversationRecord, right: ConversationRecord) -> bool:
    left_refs = _extract_references(left.normalized_text or left.body)
    right_refs = _extract_references(right.normalized_text or right.body)
    for key in ("shift", "job", "invoice", "payment"):
        if left_refs[key] and right_refs[key] and left_refs[key].isdisjoint(right_refs[key]):
            return True
    return False


def _extract_references(text: str) -> dict[str, set[str]]:
    normalized = text.lower()
    return {
        "shift": set(re.findall(r"\bshift\s*#?\s*([a-z0-9-]+)", normalized)),
        "job": set(re.findall(r"\bjob\s*#?\s*([a-z0-9-]+)", normalized)),
        "invoice": set(re.findall(r"\binvoice\s*#?\s*([a-z0-9-]+)", normalized)),
        "payment": set(re.findall(r"\bpayment\s*(?:ref(?:erence)?|#)?\s*([a-z0-9-]+)", normalized)),
    }
