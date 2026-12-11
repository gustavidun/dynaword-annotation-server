import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from fastapi import FastAPI
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from pathlib import Path

from src.config import HF_REPO_IDS, INTERVAL_MINUTES

from src.db import Webhook, get_pending_webhooks, mark_webhooks_completed, send_heartbeat
from src.ci import parse_ci_jobs
from src.commands import parse_and_run_commands
from src.repos import init_repos

init_repos()
scheduler = AsyncIOScheduler()

async def heartbeat():
    """Ping the Cloudflare Worker to mark the latest heartbeat as live."""
    await asyncio.to_thread(send_heartbeat, HF_REPO_IDS)

@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler.add_job(
        fetch_webhooks,
        trigger="interval",
        seconds=30,
        id="nth_minute_job",
        replace_existing=True
    )
    scheduler.add_job(
        heartbeat,
        trigger="interval",
        seconds=120,
        id="heartbeat_job",
        replace_existing=True
    )
    scheduler.start()
    await heartbeat()
    print(f"APScheduler started. Watching '{HF_REPO_IDS}' every 30 seconds.")

    yield

    print("Shutting down APScheduler...")
    scheduler.shutdown()


app = FastAPI(
    title="FastAPI Hugging Face Watcher",
    lifespan=lifespan
)

@app.get("/")
async def root():
    return {
        "status": "online",
        "watching_repo": HF_REPO_IDS,
        "interval_minutes": INTERVAL_MINUTES
    }

def handle_webhooks(webhooks: list[Webhook]):
    """Route pending webhooks to their handlers and mark them as completed."""
    pending = [w for w in webhooks if w.status != "completed"]
    if not pending:
        return

    command_webhooks = []
    ci_webhooks = []

    for webhook in pending:
        scope = (webhook.payload.get("event") or {}).get("scope")
        if scope == "discussion.comment":
            command_webhooks.append(webhook)
        elif scope in {"repo.content", "discussion"}:
            ci_webhooks.append(webhook)

    try:
        if command_webhooks:
            parse_and_run_commands(command_webhooks)
        if ci_webhooks:
            parse_ci_jobs(ci_webhooks)
    finally:
        mark_webhooks_completed([w.id for w in pending])

@app.get("/fetch_webhooks")
async def fetch_webhooks():
    """Fetch pending webhooks from D1 and run any commands found."""
    webhooks = get_pending_webhooks()
    print(f"Fetched {len(webhooks)} webhooks from Cloudflare D1.")
    if webhooks:
        handle_webhooks(webhooks)
    return {"status": "Ran commands."}



