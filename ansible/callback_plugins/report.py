"""Writes what changed and what failed as JSON, for the runner to return."""
import difflib
import json
import os

from ansible.playbook.handler import Handler
from ansible.plugins.callback import CallbackBase

DOCUMENTATION = """
name: report
type: aggregate
short_description: JSON report of changes and failures
description: Written to the path in PLANTONISTA_REPORT. Does nothing without it.
requirements: [enable in configuration]
"""


def as_text(value):
    return value if isinstance(value, str) else json.dumps(value, indent=2, sort_keys=True)


def render(diff):
    """Leaves out Ansible's headers: they hold temporary paths that differ on every run."""
    lines = []
    for part in diff if isinstance(diff, list) else [diff]:
        before, after = as_text(part.get("before", "")), as_text(part.get("after", ""))
        lines += difflib.unified_diff(before.splitlines(), after.splitlines(), "on the server", "in the repository",
                                      lineterm="")
    return "\n".join(lines)


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "report"
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self):
        super().__init__()
        self.changes, self.failures = [], []

    def v2_runner_on_ok(self, result):
        if result.is_changed() and not isinstance(result._task, Handler):
            diff = render(result._result.get("diff") or [])
            self.changes.append({"host": result._host.name, "task": result._task.name, "diff": diff})

    def v2_runner_on_failed(self, result, ignore_errors=False):
        # A failure inside a block with a rescue is not final: the rescue reports the cause.
        block = result._task._parent
        rescued = getattr(block, "rescue", None) and any(t._uuid == result._task._uuid for t in block.block)
        if ignore_errors or rescued:
            return
        self.failures.append(f"{result._task.name}: {result._result.get('msg', 'failed')}")

    def v2_runner_on_unreachable(self, result):
        self.failures.append(f"{result._host.name} is unreachable")

    def v2_playbook_on_stats(self, stats):
        path = os.environ.get("PLANTONISTA_REPORT")
        if path:
            with open(path, "w", encoding="utf-8") as report:
                json.dump({"changes": self.changes, "failures": self.failures}, report)
