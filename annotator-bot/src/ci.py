from src.commands import command_queue
from src.db import Webhook, mark_webhooks_completed
from src.hf_api import get_discussion_by_ref
from src.config import NAME


def _is_bot_commit(discussion, sha: str) -> bool:
    for event in getattr(discussion, "events", []) or []:
        is_commit = type(event).__name__ == "DiscussionCommit" or getattr(event, "type", None) == "commit"
        if is_commit and getattr(event, "oid", None) == sha:
            return getattr(event, "author", None) == NAME
    return False


def parse_ci_jobs(webhooks: list[Webhook]):
    """Parse CI jobs from webhooks and queue tests for PRs with new commits."""
    for webhook in webhooks:
        if webhook.status == "completed":
            continue

        event = webhook.payload.get("event") or {}
        if event.get("scope") != "repo.content":
            continue

        print("Repo webhook received.")

        repo_name = (webhook.payload.get("repo") or {}).get("name")
        if not repo_name:
            mark_webhooks_completed([webhook.id])
            continue

        updated_refs = webhook.payload.get("updatedRefs") or []
        if isinstance(updated_refs, dict):
            updated_refs = [updated_refs]

        queued_refs: set[str] = set()
        for ref_update in updated_refs:
            ref = ref_update.get("ref", "")
            new_sha = ref_update.get("newSha")
            old_sha = ref_update.get("oldSha")

            if not ref.startswith("refs/pr/") or not new_sha or new_sha == old_sha:
                continue
            if ref in queued_refs:
                continue

            print("Valid refs number.")

            try:
                discussion = get_discussion_by_ref(repo_name, ref)
            except Exception as e:
                print(f"Failed to fetch discussion for {repo_name} {ref}: {e}")
                continue

            if not discussion.is_pull_request or discussion.status not in {"open", "draft"}:
                continue

            if _is_bot_commit(discussion, new_sha):
                continue
            
            print("Valid commit. Adding to queue.")
            queued_refs.add(ref)
            command_queue.put((f"@{NAME} tests", discussion))

        mark_webhooks_completed([webhook.id])