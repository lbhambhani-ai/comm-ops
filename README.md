# Intercom Duplicate & Legal Analyzer — `comm-ops`

> Internal Instawork Ops tool. Detects duplicate Intercom support tickets and legal-threat escalations at scale, writes structured results to Google Sheets, and auto-closes verified duplicates — all in under 30 minutes for up to 25,000 messages.

---

## Table of Contents

1. [Why This Exists](#why-this-exists)
2. [What It Does](#what-it-does)
3. [Architecture Overview](#architecture-overview)
4. [Project Structure](#project-structure)
5. [How the Pipeline Works](#how-the-pipeline-works)
6. [Dashboard](#dashboard)
7. [Local Development](#local-development)
8. [Replit Deployment](#replit-deployment)
9. [n8n Workflows](#n8n-workflows)
10. [Google OAuth Setup](#google-oauth-setup)
11. [Google Sheets Setup](#google-sheets-setup)
12. [Environment Variables](#environment-variables)
13. [API Reference](#api-reference)
14. [Running Tests](#running-tests)

---

## Why This Exists

The original n8n workflow processed each Intercom conversation sequentially through an LLM agent — one API call per ticket. For large date windows (thousands of conversations), this could take hours and frequently timed out. The enterprise LLM API key is only accessible inside n8n, ruling out a direct move to a standard cloud service.

**This project solves that by:**

- Moving all orchestration and heavy I/O to a Python FastAPI service hosted on Replit (always-on Reserved VM), using `asyncio` for parallel Intercom fetches.
- Running fast, local deterministic embeddings (n-gram hashing, no OpenAI required) for pre-filtering duplicate candidates — only borderline pairs get an LLM call.
- Proxying the small number of required LLM calls back through an n8n webhook so the enterprise key stays inside n8n.
- Target: **< 30 minutes for up to 25,000 messages**.

---

## What It Does

| Feature | Detail |
|---|---|
| **Duplicate detection** | Groups conversations from the same user that describe the same underlying issue using cosine similarity of local text embeddings, then union-find clustering |
| **Distinct-issue guard** | Before classifying a pair as duplicate the LLM verifier checks if they are actually different issues (e.g. two separate missing-pay shifts) |
| **Confidence scoring** | Every duplicate group and legal threat carries a `0.0–1.0` confidence score |
| **Legal-threat detection** | Regex keyword scan + LLM confirmation for phrases like "attorney", "lawsuit", "NLRB", "BBB", "wage theft" |
| **Auto-close** | Automatically closes duplicate conversations in Intercom when confidence ≥ 0.90; legal threats always block auto-close |
| **Internal user skip** | Conversations from `@instawork.com` addresses are excluded before any analysis |
| **Google Sheets output** | Results written in batch to four tabs: `Duplicate Groups`, `Legal Threats`, `All Conversations`, `Run Log` |
| **Dashboard** | Web UI with real-time log streaming, run history, sheet embed, and Google OAuth login |

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│                           n8n Cloud                         │
│                                                             │
│  Form Submission ──► Trigger Workflow ──► POST /api/runs    │
│                                                             │
│  LLM Proxy Webhook ◄── Replit (borderline cases only) ──►  │
│  (enterprise LLM key lives here)                            │
└─────────────────────────────────────────────────────────────┘
          │                        ▲
          ▼                        │
┌─────────────────────────────────────────────────────────────┐
│                    Replit Reserved VM                       │
│                                                             │
│  FastAPI (main.py)                                          │
│    │                                                        │
│    ├── Pipeline Runner (asyncio, background task)           │
│    │     ├── Intercom Fetcher  (parallel, rate-limited)     │
│    │     ├── Preprocessor      (clean, normalize, filter)   │
│    │     ├── Embedder          (local n-gram hashing)       │
│    │     ├── Duplicate Detector (cosine sim + union-find)   │
│    │     ├── Legal Threat Detector (regex + LLM confirm)   │
│    │     ├── Sheets Writer     (gspread batchUpdate)        │
│    │     └── Auto Closer       (Intercom API)               │
│    │                                                        │
│    └── Dashboard (Jinja2 + Tailwind + Alpine.js)            │
│          ├── /          New Run trigger form                 │
│          ├── /runs      Run history table                    │
│          ├── /logs      Live SSE log stream                  │
│          └── /sheet     Embedded Google Sheet               │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
                    Google Sheets (results)
                    Intercom API (read + close)
```

---

## Project Structure

```
comm-ops/
├── main.py                      # FastAPI app, routes, Google OAuth, session auth
├── config.py                    # Thresholds, team inbox map, sheet IDs, env config
├── requirements.txt
├── README.md
├── ARCHITECTURE.md              # Deeper design notes
│
├── pipeline/
│   ├── models.py                # Pydantic data models
│   ├── registry.py              # In-memory run state + history
│   ├── runner.py                # Orchestrates all pipeline stages
│   ├── fetcher.py               # Parallel Intercom conversation fetch
│   ├── intercom_client.py       # Async Intercom HTTP client (rate limits, retries)
│   ├── preprocessor.py          # Text cleaning, user message extraction
│   ├── embedder.py              # Local n-gram hash embedder (no OpenAI)
│   ├── duplicate_detector.py    # Cosine similarity + union-find clustering
│   ├── legal_threat_detector.py # Regex keywords + LLM confirmation
│   ├── llm_verifier.py          # Sends verification requests to n8n LLM proxy
│   ├── sheets_writer.py         # gspread batch writes to Google Sheets
│   ├── auto_closer.py           # Intercom auto-close with legal-threat guard
│   └── log_bus.py               # In-memory SSE pub/sub for live log streaming
│
├── templates/
│   ├── base.html                # Sidebar layout, glassmorphism, animated bg
│   ├── login.html               # Google OAuth + password fallback login page
│   ├── trigger.html             # New run form
│   ├── runs.html                # Run history table
│   ├── run_detail.html          # Single run stats + live log tail
│   ├── logs.html                # Global live log terminal
│   └── sheet.html               # Embedded Google Sheet iframe
│
├── static/
│   ├── app.css                  # Glassmorphism, gradient animations, status pills
│   └── favicon.svg
│
├── prompts/
│   ├── duplicate_verifier.md    # System prompt for LLM duplicate check
│   └── legal_threat_confirmer.md # System prompt for LLM legal-threat check
│
├── tests/
│   └── test_pipeline_behaviors.py
│
├── n8n_llm_proxy_workflow.json  # Import into n8n — LLM proxy endpoint
├── replit_n8n_workflow.json     # Import into n8n — form trigger → Replit
├── orignal.json                 # Original n8n workflow (reference only)
├── .replit
└── replit.nix
```

---

## How the Pipeline Works

### Stage 1 — Fetch
`fetcher.py` pulls conversation summaries from the Intercom List Conversations endpoint for the requested date range and team inbox. It then fetches full conversation threads in parallel (up to 20 concurrent requests, with exponential-backoff retries on 429s). Internal `@instawork.com` users are dropped immediately.

### Stage 2 — Preprocess
`preprocessor.py` strips HTML, normalises whitespace, lowercases, and extracts only the customer-authored messages from each thread (bot messages and agent notes are excluded).

### Stage 3 — Embed
`embedder.py` tokenises each conversation's text into unigrams and bigrams, hashes each token with `blake2b` into a 384-dimension vector bucket, and applies log-TF weighting. The result is L2-normalised. **No network call, no API key required.**

### Stage 4 — Detect Duplicates
`duplicate_detector.py`:
1. Groups conversations by `user_id`.
2. For each user with ≥ 2 conversations, computes pairwise cosine similarity.
3. Pairs above `SIMILARITY_THRESHOLD` (default 0.72) are candidate duplicates.
4. Candidate pairs where confidence is 0.72–0.89 are sent to the n8n LLM proxy for a second opinion.
5. Union-Find clusters confirmed duplicate pairs into groups; the oldest conversation becomes the `primary`.

### Stage 5 — Detect Legal Threats
`legal_threat_detector.py`:
1. Scans each conversation's normalised text with a curated regex pattern (attorney, lawsuit, NLRB, BBB, wage theft, small claims, etc.).
2. Matches above a raw-score threshold are sent to the LLM proxy to confirm intent (a customer mentioning "my attorney friend" is different from "I will sue").

### Stage 6 — Write to Sheets
`sheets_writer.py` authenticates with a Google service account and uses `batchUpdate` to write four tabs atomically: `Duplicate Groups`, `Legal Threats`, `All Conversations`, `Run Log`.

### Stage 7 — Auto-Close
`auto_closer.py` calls the Intercom API to close each duplicate conversation that:
- Has confidence ≥ `AUTO_CLOSE_THRESHOLD` (default 0.90), **and**
- Is **not** flagged as a legal threat.

---

## Dashboard

The operator dashboard is served at `/` by the same FastAPI process. It requires login (Google OAuth or password fallback).

| Page | URL | Purpose |
|---|---|---|
| New Run | `/` | Trigger a manual analysis (date range + team inbox) |
| Run History | `/runs` | Table of all runs with status, counts, links |
| Run Detail | `/runs/{id}` | Stats, stage timings bar chart, live log tail |
| Live Logs | `/logs` | Real-time SSE log stream, filterable by level |
| Sheet | `/sheet` | Embedded Google Sheet preview |

**Auth:** Session cookie signed with `SESSION_SECRET`. Google OAuth enforces `@instawork.com` domain at the Google consent screen level (set the OAuth consent screen to **Internal**) and again in the callback handler. Signing out hits `/logout`.

---

## Local Development

```bash
# 1. Clone
git clone https://github.com/lbhambhani-ai/comm-ops.git
cd comm-ops

# 2. Create virtualenv and install
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 3. Set minimum env vars and run
DASHBOARD_PASSWORD=admin \
AUTH_TOKEN=local-dev-token \
SESSION_SECRET=any-random-string \
SHEET_ID=your-sheet-id \
.venv/bin/uvicorn main:app --reload --port 8000
```

Open [http://localhost:8000](http://localhost:8000) and log in with password `admin`.

---

## Replit Deployment

1. Create a new Replit project and connect this GitHub repo.
2. Choose **Reserved VM** deployment (not Autoscale) — the pipeline runs as a background async task that may take 15–20 minutes.
3. Set all [Environment Variables](#environment-variables) in the **Secrets** tab.
4. The `.replit` run command is `uvicorn main:app --host 0.0.0.0 --port 8000`.

---

## n8n Workflows

### 1. Trigger Workflow (`replit_n8n_workflow.json`)

Import into n8n. This replaces the original form-processing workflow.

Flow: `On Form Submission → Set Payload → HTTP POST /api/runs → Log run_id to Sheet`

Required n8n env var: `REPLIT_RUN_TOKEN` (same value as `AUTH_TOKEN` in Replit Secrets).

The HTTP request node sends:
```json
{
  "start_ts": 1700000000,
  "end_ts":   1700086400,
  "team_inbox": "Workers - 123",
  "submitted_at": "2026-05-27T10:00:00Z"
}
```
with header `Authorization: Bearer {{$env.REPLIT_RUN_TOKEN}}`.

### 2. LLM Proxy Workflow (`n8n_llm_proxy_workflow.json`)

Import into n8n. This gives Replit access to your enterprise LLM without exposing the key outside n8n.

Flow: `Webhook → Auth Check → LLM Node → Respond`

Replit sends one of two task types:

**Duplicate verification:**
```json
{
  "task": "duplicate_verification",
  "conversation_a": { "id": "...", "text": "..." },
  "conversation_b": { "id": "...", "text": "..." },
  "similarity_score": 0.81
}
```

**Legal threat confirmation:**
```json
{
  "task": "legal_threat_confirmation",
  "conversation_id": "...",
  "text": "...",
  "matched_keywords": ["attorney", "lawsuit"]
}
```

Expected response from n8n:
```json
{ "is_duplicate": true,  "confidence": 0.93, "reason": "Same shift ID, same missing-pay complaint" }
{ "is_legal_threat": true, "confidence": 0.88, "threat_type": "legal_action", "reason": "..." }
```

Set `N8N_LLM_WEBHOOK_TOKEN` as an n8n environment variable and in Replit Secrets so both sides share the same secret.

---

## Google OAuth Setup

1. Go to [console.cloud.google.com](https://console.cloud.google.com) → create a project.
2. **APIs & Services → Library** → enable **People API**.
3. **APIs & Services → OAuth consent screen** → set type to **Internal** (restricts to your Google Workspace org — only `@instawork.com` can even attempt sign-in).
4. **Credentials → Create OAuth 2.0 Client ID** → Web application.
   - Authorised redirect URIs:
     - `http://localhost:8000/auth/callback` (local dev)
     - `https://your-app.replit.app/auth/callback` (production)
5. Copy **Client ID** and **Client Secret** → add to Replit Secrets.

The callback handler additionally checks that the authenticated email ends in `@instawork.com` before setting the session cookie — double protection.

---

## Google Sheets Setup

1. Create a new Google Sheet (or use the existing one).
2. Copy the Sheet ID from the URL: `https://docs.google.com/spreadsheets/d/<SHEET_ID>/edit`
3. Add the service account as **Editor** on the sheet:
   `iam-admin-asana@asana-493604.iam.gserviceaccount.com`
4. Set `SHEET_ID` in Replit Secrets.
5. Set `GOOGLE_SA_JSON` to the full JSON content of the service account key file.

The pipeline creates / overwrites four tabs: `Duplicate Groups`, `Legal Threats`, `All Conversations`, `Run Log`.

---

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `INTERCOM_API_KEY` | Yes | Intercom API bearer token |
| `GOOGLE_SA_JSON` | Yes | Full JSON of Google service account key |
| `SHEET_ID` | Yes | Google Sheet ID for output |
| `AUTH_TOKEN` | Yes | Bearer token for `POST /api/runs` (n8n uses this) |
| `SESSION_SECRET` | Yes | Long random string for signing session cookies |
| `N8N_LLM_WEBHOOK_URL` | Yes | Full URL of the n8n LLM proxy webhook |
| `N8N_LLM_WEBHOOK_TOKEN` | Yes | Shared secret checked by the n8n LLM proxy |
| `INTERCOM_ADMIN_ID` | Yes | Intercom admin ID used when posting auto-close replies |
| `DASHBOARD_PASSWORD` | Recommended | Password for fallback login (no Google OAuth needed locally) |
| `GOOGLE_CLIENT_ID` | OAuth | Google OAuth 2.0 client ID |
| `GOOGLE_CLIENT_SECRET` | OAuth | Google OAuth 2.0 client secret |
| `GOOGLE_REDIRECT_URI` | OAuth | Full callback URL, e.g. `https://your-app.replit.app/auth/callback` |

Generate `SESSION_SECRET`:
```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

---

## API Reference

All API endpoints use Bearer token auth (`Authorization: Bearer <AUTH_TOKEN>`).

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/runs` | Queue a new pipeline run |
| `GET` | `/api/runs` | List all runs (JSON) |
| `GET` | `/api/runs/{run_id}` | Get a single run (JSON) |
| `GET` | `/api/logs/stream` | SSE stream of all log events |
| `GET` | `/api/runs/{run_id}/logs/stream` | SSE stream for a single run |
| `GET` | `/healthz` | Health check (no auth) |

**POST /api/runs body:**
```json
{
  "start_ts": 1700000000,
  "end_ts":   1700086400,
  "team_inbox": "Workers - 123",
  "submitted_at": "2026-05-27T10:00:00Z"
}
```

**Response:**
```json
{ "run_id": "abc123...", "status": "queued" }
```

---

## Running Tests

```bash
.venv/bin/python -m pytest tests/ -v
```

Tests cover:
- `RunRegistry` stage timing and counts
- Duplicate detector: same-issue grouping vs distinct-issue separation
- Legal threat detector: explicit lawsuit language detection
- Dashboard auth: unauthenticated redirects to `/login`, password login sets session
- API auth: bearer token enforcement
- Local embedder: similar texts score closer than dissimilar texts (no OpenAI key needed)
- LLM verifier: confirms requests go to n8n proxy webhook (not OpenAI) with correct payload shape
