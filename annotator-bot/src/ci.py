from src.commands import command_queue
from src.db import Webhook
from src.hf_api import get_discussion_by_ref
from src.config import NAME
from src.tasks import run_ci_tests_task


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

        print("Repo webhook received.")

        repo_name = (webhook.payload.get("repo") or {}).get("name")
        if not repo_name:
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
            command_queue.put((run_ci_tests_task, discussion))