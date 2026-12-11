from src.commands import command_queue
from src.db import Webhook
from src.hf_api import get_discussion_by_ref, get_or_create_discussion
from src.config import NAME
from src.tasks import run_ci_main_tests_task, run_ci_tests_task

MAIN_CI_DISCUSSION_TITLE = "CI Main Test Status"
MAIN_CI_DISCUSSION_DESCRIPTION = "Automated CI test status for commits and PR merges to `main`."


def _is_bot_commit(discussion, sha: str) -> bool:
    for event in getattr(discussion, "events", []) or []:
        is_commit = type(event).__name__ == "DiscussionCommit" or getattr(event, "type", None) == "commit"
        if is_commit and getattr(event, "oid", None) == sha:
            return getattr(event, "author", None) == NAME
    return False


def _queue_main_ci(repo_name: str, queued_refs: set[tuple[str, str]]):
    if (repo_name, "refs/heads/main") in queued_refs:
        return
    try:
        discussion = get_or_create_discussion(
            repo_name,
            MAIN_CI_DISCUSSION_TITLE,
            description=MAIN_CI_DISCUSSION_DESCRIPTION,
        )
    except Exception as e:
        print(f"Failed to get or create '{MAIN_CI_DISCUSSION_TITLE}' for {repo_name}: {e}")
        return

    print("Valid commit on main. Adding to queue.")
    queued_refs.add((repo_name, "refs/heads/main"))
    command_queue.put((run_ci_main_tests_task, discussion))


def parse_ci_jobs(webhooks: list[Webhook]):
    """Parse CI jobs from webhooks and queue tests for main and PRs with new commits."""
    queued_refs: set[tuple[str, str]] = set()
    for webhook in webhooks:
        if webhook.status == "completed":
            continue

        repo_name = (webhook.payload.get("repo") or {}).get("name")
        if not repo_name:
            continue
        
        # if PR merge
        event = webhook.payload.get("event") or {}
        if event.get("scope") == "discussion":
            disc = webhook.payload.get("discussion") or {}
            base_ref = (disc.get("changes") or {}).get("base")
            if (
                event.get("action") == "update"
                and disc.get("isPullRequest")
                and disc.get("status") == "merged"
                and base_ref == "refs/heads/main"
            ):
                _queue_main_ci(repo_name, queued_refs)
            continue

        print("Repo webhook received.")

        updated_refs = webhook.payload.get("updatedRefs") or []
        if isinstance(updated_refs, dict):
            updated_refs = [updated_refs]

        for ref_update in updated_refs:
            ref = ref_update.get("ref", "")
            new_sha = ref_update.get("newSha")
            old_sha = ref_update.get("oldSha")

            if not new_sha or new_sha == old_sha or (repo_name, ref) in queued_refs:
                continue

            # if commit to main
            if ref == "refs/heads/main":
                _queue_main_ci(repo_name, queued_refs)
                continue

            # skip if not commit to PR
            if not ref.startswith("refs/pr/"):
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
            queued_refs.add((repo_name, ref))
            command_queue.put((run_ci_tests_task, discussion))