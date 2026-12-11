from datetime import datetime
from traceback import format_exc

from huggingface_hub import Discussion

from src.annotate import annotate_dataset
from src.config import NAME
from src.hf_api import add_comment, get_datasets, get_discussion, update_comment, upload_to_pr
from src.repos import checkout_main, checkout_pr, repo_dirs, run_test, run_update_descriptive_statistics
from src.util import get_dataset_path

CI_COMMENT_PREFIX = "**CI Test Status**"
MAX_SPOILER_CHARS = 60_000


def _format_status(level: str, message: str) -> str:
    ts = datetime.now().strftime("%y-%m-%d %H:%M")
    return f"**{level}** (**{ts}**): {message}"


class StatusComment:
    """Manages a live status comment on a Hugging Face discussion."""

    def __init__(self, discussion: Discussion, initial_message: str, comment_id: str | None = None):
        self.discussion = discussion
        self.message = initial_message
        if comment_id is None:
            self.comment_id = add_comment(discussion, self.message).id
        else:
            self.comment_id = comment_id

    def append(self, level: str, message: str):
        self.message += f"\n \n {_format_status(level, message)}"
        update_comment(self.discussion, self.comment_id, self.message)

    def preview(self, level: str, message: str):
        update_comment(self.discussion, self.comment_id, f"{self.message}\n \n {_format_status(level, message)}")


def _require_pull_request(discussion: Discussion, error_prefix: str) -> bool:
    if not discussion.is_pull_request:
        add_comment(discussion, f"{error_prefix} Discussion is not a pull request.")
        return False
    return True


def _format_spoiler(title: str, content: str) -> str:
    if not content:
        return ""
    if len(content) > MAX_SPOILER_CHARS:
        content = "...(truncated)...\n" + content[-MAX_SPOILER_CHARS:]
    fence = "````" if "```" in content else "```"
    return f"\n\n<details>\n<summary>{title}</summary>\n\n{fence}\n{content}\n{fence}\n\n</details>"


def _run_tests(discussion: Discussion, status: StatusComment, pass_level: str = "INFO") -> bool:
    try:
        passed, output = run_test(discussion.repo_id)
    except Exception as e:
        status.append("ERROR", f"Failed to run tests. Error message: `{e}`.")
        return False

    level = pass_level if passed else "ERROR"
    summary = "Tests passed." if passed else "Tests failed."
    status.append(level, f"{summary}{_format_spoiler('Test results', output)}")
    return passed


def _update_and_upload_stats(
    discussion: Discussion,
    status: StatusComment,
    commit_message: str,
    *,
    error_message: str,
    success_message: str | None = None,
):
    try:
        stats_files = run_update_descriptive_statistics(discussion.repo_id)
        if success_message is None:
            status.append("INFO", "Descriptive statistics updated.")
        upload_to_pr(
            discussion.repo_id,
            local_path=[str(f) for f in stats_files],
            pr_num=discussion.num,
            commit_message=commit_message,
        )
        if success_message is not None:
            status.append("SUCCESS", success_message)
    except Exception as e:
        status.append("ERROR", f"{error_message}: `{e}`")


def ping(discussion: Discussion, *args):
    add_comment(discussion, "The bot is live and responsive.")


def add_annotations(discussion: Discussion, *args):
    if not _require_pull_request(discussion, "Annotation failed."):
        return
    if len(args) == 0:
        add_comment(discussion, "Annotation failed. Missing dataset name.")
        return
    if len(args) > 1:
        add_comment(discussion, "Annotation failed. Too many arguments.")
        return

    dataset_name = args[0]
    try:
        if dataset_name not in get_datasets(discussion.repo_id, f"refs/pr/{discussion.num}"):
            add_comment(discussion, f"Annotation failed. Dataset '{dataset_name}' not found in this PR.")
            return

        status = StatusComment(discussion, _format_status("INFO", f"Starting annotation for `{dataset_name}`..."))

        try:
            checkout_pr(discussion.repo_id, discussion.num)
        except Exception as e:
            status.append("ERROR", f"Failed to checkout PR. Error message: `{e}`.")
            return

        try:
            dest = None
            for progress in annotate_dataset(
                discussion.repo_id,
                get_dataset_path(dataset_name),
                repo_dirs[discussion.repo_id] / "data" / dataset_name,
                revision=f"refs/pr/{discussion.num}",
                dataset_name=dataset_name,
            ):
                status.preview(
                    "INFO",
                    f"Progress: {progress['percent']}% ({progress['completed']}/{progress['total']}) "
                    f"— {progress['docs_per_min']} docs/min, ~{progress['eta_min']} min remaining",
                )
                if "dest" in progress:
                    dest = progress["dest"]

            if dest is None:
                raise RuntimeError("annotate_dataset finished without producing a file.")
            status.append("INFO", "Annotation completed.")
        except Exception as e:
            status.append("ERROR", f"Annotation failed. Error message: `{e}` Traceback: `{format_exc(15)}`")
            return

        try:
            upload_to_pr(
                discussion.repo_id,
                local_path=[str(dest)],
                pr_num=discussion.num,
                commit_message=f"Add annotations for {dataset_name}",
            )
            status.append("SUCCESS", f"Uploaded annotations for `{dataset_name}`.")
        except Exception as e:
            status.append("ERROR", f"Failed to upload annotations. Error message: `{e}`.")
            return

        _update_and_upload_stats(
            discussion,
            status,
            f"Add descriptive statistics for {dataset_name}",
            error_message="Failed to update descriptive statistics. You may need to update them manually. Error",
        )

        if run_ci_tests_task(discussion):
            status.append("INFO", "Tests passed (see CI Test Status).")
        else:
            status.append("ERROR", "Tests failed (see CI Test Status).")
    except Exception as err:
        print(f"Annotation failed: {err}")
        if "status" in locals():
            status.append("ERROR", f"Annotation failed. Error message: `{err}`")


def _find_ci_comment_id(discussion: Discussion) -> str | None:
    for event in getattr(discussion, "events", []) or []:
        is_comment = type(event).__name__ == "DiscussionComment" or getattr(event, "type", None) == "comment"
        if (
            is_comment
            and not getattr(event, "hidden", False)
            and getattr(event, "author", None) == NAME
            and (getattr(event, "content", "") or "").startswith(CI_COMMENT_PREFIX)
        ):
            return event.id
    return None


def _execute_tests_in_discussion(
    discussion: Discussion,
    checkout_fn,
    *,
    initial_message: str,
    comment_id: str | None = None,
    checkout_target: str = "PR",
    pass_level: str = "INFO",
) -> bool:
    status = StatusComment(discussion, initial_message, comment_id=comment_id)

    try:
        checkout_fn()
    except Exception as e:
        status.append("ERROR", f"Failed to checkout {checkout_target}. Error message: `{e}`.")
        return False

    return _run_tests(discussion, status, pass_level=pass_level)


def run_tests_task(
    discussion: Discussion,
    *args,
    initial_message: str | None = None,
    comment_id: str | None = None,
    pass_level: str = "INFO",
) -> bool:
    if not _require_pull_request(discussion, "Test failed."):
        return False

    return _execute_tests_in_discussion(
        discussion,
        lambda: checkout_pr(discussion.repo_id, discussion.num),
        initial_message=initial_message or _format_status("INFO", "Running tests..."),
        comment_id=comment_id,
        checkout_target="PR",
        pass_level=pass_level,
    )


def run_ci_tests_task(discussion: Discussion) -> bool:
    fresh_discussion = get_discussion(discussion.repo_id, discussion.num)
    comment_id = _find_ci_comment_id(fresh_discussion)
    return run_tests_task(
        fresh_discussion,
        initial_message=f"{CI_COMMENT_PREFIX} \n*This comment updates automatically when new commits are pushed*",
        comment_id=comment_id,
        pass_level="STATUS",
    )


def run_ci_main_tests_task(discussion: Discussion) -> bool:
    fresh_discussion = get_discussion(discussion.repo_id, discussion.num)
    comment_id = _find_ci_comment_id(fresh_discussion)
    return _execute_tests_in_discussion(
        fresh_discussion,
        lambda: checkout_main(fresh_discussion.repo_id),
        initial_message=f"{CI_COMMENT_PREFIX} \n*This comment updates automatically when commits are pushed or merged to main*",
        comment_id=comment_id,
        checkout_target="main",
        pass_level="STATUS",
    )


def update_descriptive_statistics_task(discussion: Discussion, *args):
    if not _require_pull_request(discussion, "Failed."):
        return

    status = StatusComment(discussion, _format_status("INFO", "Updating descriptive statistics..."))

    try:
        checkout_pr(discussion.repo_id, discussion.num)
    except Exception as e:
        status.append("ERROR", f"Failed to checkout PR. Error message: `{e}`.")
        return

    _update_and_upload_stats(
        discussion,
        status,
        "Update descriptive statistics",
        error_message="Failed to update descriptive statistics. Error",
        success_message="Descriptive statistics updated and uploaded.",
    )
