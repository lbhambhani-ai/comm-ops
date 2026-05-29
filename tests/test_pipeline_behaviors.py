import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from config import TEAM_INBOX_OPTIONS
from main import app
from pipeline.duplicate_detector import detect_duplicate_groups
from pipeline.embedder import Embedder
from pipeline.legal_threat_detector import detect_legal_threats
from pipeline.llm_verifier import LlmVerifier
from pipeline.models import ConversationRecord
from pipeline.registry import RunRegistry


def make_record(
    conversation_id: str,
    user_id: str,
    text: str,
    created_at: int,
    email: str = "pro@example.com",
) -> ConversationRecord:
    return ConversationRecord(
        conversation_id=conversation_id,
        user_id=user_id,
        name="Test User",
        email=email,
        created_at=created_at,
        subject="Support request",
        body=text,
        messages=[text],
        normalized_text=text.lower(),
        embedding=[],
    )


def test_registry_tracks_stage_timings_and_run_counts():
    registry = RunRegistry(max_runs=3)
    run = registry.create_run(
        start_ts=1,
        end_ts=2,
        team_inbox="All Teams - 0",
        submitted_at=datetime(2026, 5, 27, tzinfo=UTC),
    )

    registry.mark_running(run.run_id)
    registry.update_counts(run.run_id, conversations=25, duplicate_groups=2)
    registry.complete_stage(run.run_id, "fetch", 12.5)
    registry.add_log(run.run_id, "info", "fetch complete", {"count": 25})
    registry.mark_done(run.run_id)

    loaded = registry.get_run(run.run_id)
    assert loaded is not None
    assert loaded.status == "done"
    assert loaded.counts["conversations"] == 25
    assert loaded.stage_timings["fetch"] == 12.5
    assert loaded.logs[-1].message == "fetch complete"


def test_duplicate_detector_groups_same_user_same_issue_and_blocks_different_shift():
    records = [
        make_record("c_old", "u1", "Missing pay for shift 123 at Cafe Roma on Monday", 100),
        make_record("c_new", "u1", "I still have not been paid for shift 123 at Cafe Roma", 200),
        make_record("c_other", "u1", "App login is broken and password reset does not work", 300),
        make_record("c_diff_shift", "u1", "Missing pay for shift 999 at Cafe Roma", 400),
    ]
    embeddings = {
        "c_old": [1.0, 0.0, 0.0],
        "c_new": [0.96, 0.04, 0.0],
        "c_other": [0.0, 1.0, 0.0],
        "c_diff_shift": [0.95, 0.05, 0.0],
    }

    result = asyncio.run(detect_duplicate_groups(records, embeddings, llm_verifier=None))

    assert len(result.duplicate_groups) == 1
    group = result.duplicate_groups[0]
    assert group.primary_conversation_id == "c_old"
    assert group.duplicate_ids == ["c_new"]
    assert group.confidence >= 0.9
    assert sorted(result.unique_conversations) == ["c_diff_shift", "c_other"]


def test_legal_threat_detector_flags_explicit_lawsuit_language():
    records = [
        make_record(
            "legal_1",
            "u1",
            "If you do not pay my missing wages today, I will contact my attorney and file a lawsuit.",
            100,
        ),
        make_record("normal_1", "u2", "Can you help me reset my password?", 200),
    ]

    threats = asyncio.run(detect_legal_threats(records, embeddings={}, llm_verifier=None))

    assert [threat.conversation_id for threat in threats] == ["legal_1"]
    assert threats[0].threat_type == "legal_action"
    assert threats[0].confidence >= 0.75
    assert "attorney" in threats[0].excerpt.lower()


def test_dashboard_and_api_require_expected_authentication(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN", "api-secret")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "dash-secret")
    client = TestClient(app, follow_redirects=False)

    # API: rejected without bearer
    assert client.post("/api/runs", json={"start_ts": 1, "end_ts": 2, "team_inbox": "All Teams - 0"}).status_code == 401
    # API: accepted with correct bearer
    assert (
        client.post(
            "/api/runs",
            headers={"Authorization": "Bearer api-secret"},
            json={"start_ts": 1, "end_ts": 2, "team_inbox": "All Teams - 0"},
        ).status_code
        == 202
    )
    # Dashboard: unauthenticated session redirects to /login
    resp = client.get("/")
    assert resp.status_code == 302
    assert "/login" in resp.headers.get("location", "")

    # Dashboard: password login sets session, then dashboard is accessible
    login_resp = client.post("/auth/login", data={"password": "dash-secret"})
    assert login_resp.status_code == 302
    # After login, dashboard returns 200
    assert client.get("/").status_code == 200


def test_team_inbox_options_match_n8n_dropdown():
    assert TEAM_INBOX_OPTIONS[-1].label == "All Teams - 0"
    assert len(TEAM_INBOX_OPTIONS) == 9


def test_local_embedder_clusters_similar_support_text_without_openai_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    records = [
        make_record("pay_1", "u1", "Missing payment for shift 123", 100),
        make_record("pay_2", "u1", "Payment missing for shift 123", 200),
        make_record("app_1", "u1", "Cannot reset my app password", 300),
    ]

    embeddings = asyncio.run(Embedder(dimensions=64).embed_records(records))

    def cosine(left, right):
        numerator = sum(a * b for a, b in zip(left, right, strict=True))
        left_norm = sum(a * a for a in left) ** 0.5
        right_norm = sum(b * b for b in right) ** 0.5
        return numerator / (left_norm * right_norm)

    assert cosine(embeddings["pay_1"], embeddings["pay_2"]) > cosine(embeddings["pay_1"], embeddings["app_1"])


def test_llm_verifier_calls_n8n_proxy_instead_of_openai(monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"is_duplicate": True, "confidence": 0.91, "reason": "same shift"}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, json, headers):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setenv("N8N_LLM_WEBHOOK_URL", "https://example.n8n.cloud/webhook/llm-proxy")
    monkeypatch.setenv("N8N_LLM_WEBHOOK_TOKEN", "proxy-token")
    monkeypatch.setattr("pipeline.llm_verifier.httpx.AsyncClient", lambda timeout: FakeClient())

    verifier = LlmVerifier()
    result = asyncio.run(
        verifier.verify_duplicate(
            make_record("a", "u1", "Missing payment for shift 123", 100),
            make_record("b", "u1", "Still missing payment for shift 123", 200),
            0.82,
        )
    )

    assert result == (True, 0.91, "same shift")
    assert captured["url"] == "https://example.n8n.cloud/webhook/llm-proxy"
    assert captured["json"]["task"] == "duplicate_verification"
    assert captured["headers"]["Authorization"] == "Bearer proxy-token"
