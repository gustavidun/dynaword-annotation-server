import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from fastapi import FastAPI
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from pathlib import Path

from src.config import HF_REPO_IDS, INTERVAL_MINUTES
from src.hf_api import get_unannotated_datasets, create_pr
from src.annotate import annotate_dataset
from src.db import get_pending_webhooks, send_heartbeat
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

@app.get("/fetch_webhooks")
async def fetch_webhooks():
    """Fetch pending webhooks from D1 and run any commands found."""
    webhooks = get_pending_webhooks()
    print(f"Fetched {len(webhooks)} webhooks from Cloudflare D1.")
    if webhooks:
        parse_and_run_commands(webhooks)
    return {"status": "Ran commands."}



