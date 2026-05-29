# Architecture & Design Decisions

This document explains the key design choices behind `comm-ops` and how each piece fits together.

---

## Problem Statement

Instawork's support team receives a high volume of Intercom conversations. Many are:

1. **Duplicates** — the same worker submitting the same issue multiple times (e.g. unpaid shift, login error).
2. **Legal threats** — conversations that mention attorneys, lawsuits, regulatory bodies, or wage theft, which must never be auto-closed and must be escalated.

The original n8n workflow processed each conversation sequentially through an LLM agent, making one API call per ticket. For large date windows this took hours and frequently timed out. The goal of this project is to process **up to 25,000 messages in under 30 minutes**.

---

## Why Replit (Reserved VM)?

| Option | Why rejected / chosen |
|---|---|
| n8n only | Sequential per-ticket LLM calls are the bottleneck — can't parallelise easily |
| AWS Lambda / GCP Cloud Run | More infra overhead; no persistent in-memory state for run registry |
| Airflow | Heavyweight, requires separate scheduler infrastructure |
| **Replit Reserved VM** | Always-on Python process, `asyncio` for parallelism, simple secret management, fast iteration |

A Reserved VM (not Autoscale) is essential because the pipeline runs as a long-lived background `asyncio` task and maintains in-memory state between requests.

---

## Why Local Embeddings?

The enterprise LLM API key is only accessible inside n8n — it cannot be used in Replit directly. OpenAI embeddings would require a separate API key (not available). Instead, `embedder.py` uses a **deterministic n-gram hash vectoriser**:

- Tokenises text into unigrams and bigrams.
- Hashes each token with `blake2b(digest_size=8)` into a 384-dimension bucket.
- Applies log-TF weighting and L2 normalisation.
- Runs in microseconds per document — no network, no cost.

This handles the pre-filtering step. Only the small set of candidate pairs (similarity 0.72–0.89) get an LLM call for final verification.

---

## Why n8n as LLM Proxy?

Since the enterprise LLM key must stay inside n8n, the architecture is inverted:

```
Replit ──POST──► n8n webhook (n8n_llm_proxy_workflow.json)
                     │
                     ▼
              Enterprise LLM node
                     │
                     ▼
Replit ◄──JSON────── n8n response
```

The n8n workflow:
1. Receives a JSON payload with `task`, conversation text, and optional similarity score.
2. Authenticates the request via a shared `N8N_LLM_WEBHOOK_TOKEN`.
3. Formats a structured prompt and calls the enterprise LLM node.
4. Returns strict JSON (`{ is_duplicate, confidence, reason }` or `{ is_legal_threat, confidence, threat_type, reason }`).

This keeps the enterprise LLM key entirely within n8n while allowing Replit to benefit from it for the small subset of cases that need LLM verification.

---

## Duplicate Detection Algorithm

```
for each user_id with ≥ 2 conversations:
    compute pairwise cosine similarity matrix
    for each pair (a, b):
        if similarity ≥ HIGH_THRESHOLD (0.90):
            mark as duplicate immediately
        elif similarity ≥ LOW_THRESHOLD (0.72):
            send to LLM proxy for verification
        else:
            mark as distinct
    apply Union-Find to cluster confirmed pairs
    oldest conversation in each cluster = primary
    remaining = duplicates to close
```

The **Union-Find** (disjoint-set) step correctly handles chains: if A≈B and B≈C but A and C were never directly compared, they end up in the same group.

The LLM verification prompt instructs the model to check for distinct identifying details (shift IDs, dates, locations) that would indicate separate incidents — preventing false-positive grouping of two legitimate separate complaints from the same worker.

---

## Legal Threat Detection Algorithm

```
for each conversation:
    scan normalised_text with LEGAL_PATTERN regex
    if match found:
        score = keyword_weight_sum / len(text)
        if score ≥ HIGH_SCORE_THRESHOLD:
            flag immediately (high confidence)
        else:
            send to LLM proxy to confirm intent
```

The regex catches common patterns:
- Attorney/lawyer references: `\b(attorney|lawyer|legal counsel)\b`
- Lawsuit language: `\b(sue|lawsuit|litigation|file suit)\b`
- Regulatory: `\b(NLRB|BBB|EEOC|labor board|department of labor)\b`
- Wage/threat: `\b(wage theft|unpaid wages|small claims|file a claim)\b`
- Escalation: `\b(news media|press|social media|viral)\b`

The LLM confirms whether the intent is actually threatening (vs. casual mention).

---

## Auto-Close Guardrails

The auto-closer enforces two hard rules:

1. **Confidence gate**: `confidence ≥ AUTO_CLOSE_THRESHOLD` (default 0.90). Below this, the conversation is flagged in the sheet but not closed automatically.
2. **Legal threat block**: Any conversation in a duplicate group that is also flagged as a legal threat causes the **entire group** to be excluded from auto-close, not just the flagged conversation.

These rules are enforced in code in `auto_closer.py`, not just in configuration, so they cannot be accidentally bypassed by threshold tuning.

---

## Session Auth & Google OAuth

The dashboard uses cookie-based sessions (`starlette.middleware.sessions`, signed with `SESSION_SECRET`). The Google OAuth flow:

1. `/auth/google` → redirects to Google with `scope=openid email profile`.
2. Google callback → `/auth/callback?code=...`
3. Replit exchanges the code for a token, fetches the user info.
4. Email is checked: must end in `@instawork.com`. Non-matching emails get an error page.
5. User dict `{email, name, picture}` is stored in the signed session cookie.

By setting the Google OAuth consent screen type to **Internal**, Google also blocks non-Workspace users from even attempting to sign in — providing defence in depth.

---

## Real-Time Log Streaming

`log_bus.py` implements a simple in-memory pub/sub. Each pipeline stage publishes `RunLog` events. The `/api/logs/stream` and `/api/runs/{id}/logs/stream` endpoints consume these as **Server-Sent Events (SSE)** using async generators. The dashboard's Logs page and Run Detail page use a native `EventSource` to stream these into a terminal-style display with pause/resume and level filtering.

---

## Performance Targets

| Operation | Target | Approach |
|---|---|---|
| Fetch 5,000 conversations | ~2 min | 20 concurrent httpx requests, retry on 429 |
| Embed 25,000 messages | < 10 sec | Local hash vectoriser, no I/O |
| Duplicate pre-filter | < 30 sec | NumPy cosine similarity matrix |
| LLM verifications | < 5 min | Only borderline pairs (~5–10% of candidates) |
| Sheet write | < 1 min | Single batchUpdate call per tab |
| **Total** | **< 30 min** | Parallel stages where possible |

---

## Key Configuration (`config.py`)

| Constant | Default | Purpose |
|---|---|---|
| `SIMILARITY_THRESHOLD` | 0.72 | Minimum cosine similarity to consider a pair as candidate duplicates |
| `HIGH_CONFIDENCE_THRESHOLD` | 0.90 | Auto-confirm as duplicate without LLM call |
| `AUTO_CLOSE_THRESHOLD` | 0.90 | Minimum confidence to auto-close in Intercom |
| `LEGAL_SCORE_THRESHOLD` | 0.40 | Minimum keyword score to flag as legal threat |
| `INTERCOM_CONCURRENCY` | 20 | Max parallel Intercom API requests |

---

## Data Flow Summary

```
n8n form submission
       │
       ▼
POST /api/runs  ──►  RunRegistry.create_run()
                           │
                           ▼
                   asyncio.create_task(run_pipeline())
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
          fetch        preprocess    (parallel)
              └────────────┼────────────┘
                           ▼
                         embed
                           ▼
               detect_duplicate_groups
                    │           │
               high conf    borderline
               (local)      ──► n8n LLM proxy
                    └───────────┘
                           ▼
               detect_legal_threats
                    │           │
               high conf    borderline
               (regex)      ──► n8n LLM proxy
                    └───────────┘
                           ▼
                    sheets_writer
                           ▼
                     auto_closer
                           ▼
                    RunRegistry.mark_done()
                    log_bus.publish(events)
                           ▼
               Dashboard SSE / Sheets (results)
```
