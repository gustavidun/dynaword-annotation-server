import queue
import threading
from traceback import format_exc

from huggingface_hub import Discussion

from src.config import NAME
from src.db import Webhook
from src.hf_api import add_comment, get_discussion
from src.tasks import (
    add_annotations,
    ping,
    run_tests_task,
    update_descriptive_statistics_task,
)

COMMANDS = {
    "annotate": add_annotations,
    "ping": ping,
    "test": run_tests_task,
    "tests": run_tests_task,
    "update-descriptive-statistics": update_descriptive_statistics_task,
    "update_descriptive_statistics": update_descriptive_statistics_task,
}

command_queue = queue.Queue()
is_busy = False


def worker_thread():
    global is_busy
    while True:
        task, discussion = command_queue.get()
        is_busy = True
        try:
            if callable(task):
                task(discussion)
            else:
                run_command(task, discussion)
        except Exception as e:
            print(f"Error running command: {e}\n{format_exc()}")
        finally:
            is_busy = False
            command_queue.task_done()


threading.Thread(target=worker_thread, daemon=True).start()


def parse_and_run_commands(webhooks: list[Webhook]):
    for webhook in webhooks:
        if webhook.status == "completed":
            continue

        comment = webhook.payload.get("comment", {}).get("content", "")
        words = comment.split()
        if words and words[0] == "@" + NAME:
            discussion = get_discussion(
                webhook.payload["repo"]["name"],
                webhook.payload["discussion"]["num"],
            )
            if is_busy:
                add_comment(discussion, "I am currently busy with another task. Your command has been added to the queue!")
            command_queue.put((comment, discussion))


def run_command(command: str, discussion: Discussion):
    args = command.lower().split()
    if len(args) < 2:
        return
    cmd_name = args[1]
    cmd_args = args[2:]
    if cmd_name in COMMANDS:
        COMMANDS[cmd_name](discussion, *cmd_args)
    else:
        add_comment(discussion, f"Unknown command: `{cmd_name}`")
        print(f"Unknown command: {cmd_name}")
