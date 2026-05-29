from __future__ import annotations

import re
from html import unescape

from pipeline.models import ConversationRecord

TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")
SIGNATURE_RE = re.compile(r"\b(best regards|thanks|thank you|sent from my)\b.*$", re.I | re.S)


def preprocess_conversations(raw_conversations: list[dict]) -> list[ConversationRecord]:
    records: list[ConversationRecord] = []
    for raw in raw_conversations:
        user = raw.get("user_details") or raw.get("contacts", {}).get("contacts", [{}])[0] or {}
        email = user.get("email")
        if email and email.lower().endswith("@instawork.com"):
            continue

        messages = _extract_user_messages(raw)
        subject = _clean_text(raw.get("source", {}).get("subject") or raw.get("title") or "")
        body = "\n".join([subject, *messages]).strip()
        normalized = normalize_text(body)
        records.append(
            ConversationRecord(
                conversation_id=str(raw.get("conversation_id") or raw.get("id")),
                user_id=str(user.get("user_id") or user.get("id") or raw.get("user_id") or "unknown"),
                name=user.get("name"),
                email=email,
                created_at=int(raw.get("created_at") or raw.get("created_at_ts") or 0),
                subject=subject or None,
                body=body,
                messages=messages,
                normalized_text=normalized,
                raw=raw,
            )
        )
    return records


def normalize_text(text: str) -> str:
    text = _clean_text(text).lower()
    text = re.sub(r"\b(hi|hello|hey|dear support)\b[,!\s]*", " ", text)
    text = SIGNATURE_RE.sub("", text)
    text = re.sub(r"[^\w\s#-]", " ", text)
    return SPACE_RE.sub(" ", text).strip()


def _extract_user_messages(raw: dict) -> list[str]:
    messages: list[str] = []
    source_body = raw.get("source", {}).get("body")
    if source_body:
        messages.append(_clean_text(source_body))

    parts = raw.get("conversation_parts", {}).get("conversation_parts") or []
    for part in parts:
        if part.get("part_type") in {"note", "assignment", "close", "open", "snoozed"}:
            continue
        author = part.get("author") or {}
        if author.get("type") in {"admin", "bot"}:
            continue
        body = _clean_text(part.get("body") or "")
        if body:
            messages.append(body)
    return messages


def _clean_text(value: str) -> str:
    value = unescape(TAG_RE.sub(" ", value or ""))
    return SPACE_RE.sub(" ", value).strip()
