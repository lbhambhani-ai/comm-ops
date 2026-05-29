from __future__ import annotations

import asyncio
import json
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from config import SHEET_ID, SHEET_PREVIEW_URL, SHEET_URL, TEAM_INBOX_OPTIONS
from pipeline.log_bus import log_bus
from pipeline.registry import RunRegistry
from pipeline.runner import run_pipeline

BASE_DIR = Path(__file__).parent

app = FastAPI(title="Intercom Duplicate & Legal Analyzer")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SESSION_SECRET", secrets.token_hex(32)),
    max_age=86400 * 7,
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")
registry = RunRegistry()

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/auth/callback")
ALLOWED_DOMAIN = "instawork.com"


class LoginRedirectException(Exception):
    pass


@app.exception_handler(LoginRedirectException)
async def login_redirect(_: Request, __: LoginRedirectException) -> RedirectResponse:
    return RedirectResponse(url="/login", status_code=302)


def require_session_auth(request: Request) -> dict:
    user = request.session.get("user")
    if not user:
        raise LoginRedirectException()
    return user


def require_api_auth(authorization: Annotated[str | None, Header()] = None) -> None:
    expected = os.getenv("AUTH_TOKEN")
    if not expected:
        return
    if not authorization:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid bearer token")


class RunRequest(BaseModel):
    start_ts: int = Field(gt=0)
    end_ts: int = Field(gt=0)
    team_inbox: str
    submitted_at: datetime | None = None


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


# ── Auth routes ────────────────────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str | None = None) -> HTMLResponse:
    if request.session.get("user"):
        return RedirectResponse(url="/")
    return templates.TemplateResponse(
        request,
        "login.html",
        {
            "request": request,
            "google_enabled": bool(GOOGLE_CLIENT_ID),
            "password_enabled": bool(os.getenv("DASHBOARD_PASSWORD")),
            "error": error,
        },
    )


@app.post("/auth/login", response_class=HTMLResponse)
async def password_login(request: Request) -> RedirectResponse:
    form = await request.form()
    password = str(form.get("password", ""))
    expected = os.getenv("DASHBOARD_PASSWORD", "")
    if expected and secrets.compare_digest(password, expected):
        request.session["user"] = {
            "email": "ops@instawork.com",
            "name": "Ops User",
            "picture": "",
        }
        return RedirectResponse(url="/", status_code=302)
    return RedirectResponse(url="/login?error=Invalid+password", status_code=302)


@app.get("/auth/google")
async def auth_google() -> RedirectResponse:
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=400, detail="Google OAuth not configured")
    params = {
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "access_type": "offline",
        "prompt": "select_account",
    }
    return RedirectResponse(url=f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}")


@app.get("/auth/callback")
async def auth_callback(request: Request, code: str | None = None, error: str | None = None) -> RedirectResponse:
    if error or not code:
        return RedirectResponse(url="/login?error=Google+sign-in+was+cancelled", status_code=302)
    async with httpx.AsyncClient(timeout=15.0) as client:
        token_resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            },
        )
        token = token_resp.json()
        access_token = token.get("access_token")
        if not access_token:
            return RedirectResponse(url="/login?error=OAuth+token+exchange+failed", status_code=302)
        user_resp = await client.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        user = user_resp.json()

    email = user.get("email", "")
    if not email.lower().endswith(f"@{ALLOWED_DOMAIN}"):
        return RedirectResponse(
            url=f"/login?error=Access+restricted+to+%40{ALLOWED_DOMAIN}+accounts", status_code=302
        )

    request.session["user"] = {
        "email": email,
        "name": user.get("name", email.split("@")[0]),
        "picture": user.get("picture", ""),
    }
    return RedirectResponse(url="/", status_code=302)


@app.get("/logout")
async def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    return RedirectResponse(url="/login", status_code=302)


# ── API routes (n8n → Replit, Bearer token auth) ──────────────────────────────

@app.post("/api/runs", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(require_api_auth)])
async def create_run(payload: RunRequest) -> dict[str, str]:
    if payload.end_ts < payload.start_ts:
        raise HTTPException(status_code=422, detail="end_ts must be >= start_ts")
    run = registry.create_run(
        start_ts=payload.start_ts,
        end_ts=payload.end_ts,
        team_inbox=payload.team_inbox,
        submitted_at=payload.submitted_at or datetime.now(UTC),
    )
    asyncio.create_task(run_pipeline(run.run_id, registry))
    return {"run_id": run.run_id, "status": run.status}


@app.get("/api/runs")
async def list_runs() -> list[dict]:
    return [run.model_dump(mode="json") for run in registry.list_runs()]


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str) -> dict:
    run = registry.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run.model_dump(mode="json")


@app.get("/api/logs/stream")
async def stream_logs(level: str | None = None) -> StreamingResponse:
    return _log_stream(run_id=None, level=level)


@app.get("/api/runs/{run_id}/logs/stream")
async def stream_run_logs(run_id: str, level: str | None = None) -> StreamingResponse:
    return _log_stream(run_id=run_id, level=level)


def _log_stream(run_id: str | None, level: str | None) -> StreamingResponse:
    async def events():
        async for log in log_bus.stream(run_id=run_id, level=level):
            yield f"data: {json.dumps(log.model_dump(mode='json'))}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


# ── Dashboard routes ───────────────────────────────────────────────────────────

def ctx(request: Request, active: str, user: dict) -> dict:
    return {
        "request": request,
        "active": active,
        "user": user,
        "team_inbox_options": TEAM_INBOX_OPTIONS,
        "runs": registry.list_runs(),
        "sheet_id": SHEET_ID,
        "sheet_url": SHEET_URL,
        "sheet_preview_url": SHEET_PREVIEW_URL,
    }


@app.get("/", response_class=HTMLResponse)
async def trigger_page(request: Request, user: dict = Depends(require_session_auth)) -> HTMLResponse:
    return templates.TemplateResponse(request, "trigger.html", ctx(request, "trigger", user))


@app.get("/runs", response_class=HTMLResponse)
async def runs_page(request: Request, user: dict = Depends(require_session_auth)) -> HTMLResponse:
    return templates.TemplateResponse(request, "runs.html", ctx(request, "runs", user))


@app.get("/runs/{run_id}", response_class=HTMLResponse)
async def run_detail_page(request: Request, run_id: str, user: dict = Depends(require_session_auth)) -> HTMLResponse:
    context = ctx(request, "runs", user)
    context["run"] = registry.get_run(run_id)
    if not context["run"]:
        raise HTTPException(status_code=404, detail="Run not found")
    return templates.TemplateResponse(request, "run_detail.html", context)


@app.get("/logs", response_class=HTMLResponse)
async def logs_page(request: Request, user: dict = Depends(require_session_auth)) -> HTMLResponse:
    return templates.TemplateResponse(request, "logs.html", ctx(request, "logs", user))


@app.get("/sheet", response_class=HTMLResponse)
async def sheet_page(request: Request, user: dict = Depends(require_session_auth)) -> HTMLResponse:
    return templates.TemplateResponse(request, "sheet.html", ctx(request, "sheet", user))
