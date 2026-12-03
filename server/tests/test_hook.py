# -*- coding: utf-8 -*-
"""hook：事件白名单分发。只有 PermissionRequest 这一条路径可以写 stdout。"""

import json
import os
import subprocess
import sys
import threading
import time

import pytest

from claude_notify import hook, progress, remote
from conftest import write_config

ENTRY = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "claude_notify_hook.py"
)


def test_registered_events_match_the_dispatch_table():
    """install.sh 登记的每个事件都有处理函数，分发表里的每个事件也都被登记。"""
    import merge_hooks

    registered = set(merge_hooks.ASYNC_HOOKS) | set(merge_hooks.SYNC_HOOKS)
    dispatched = {"PreCompact", "Stop", "Notification", "PermissionRequest"} | set(
        hook.PROGRESS_EVENTS
    )
    assert registered == dispatched


QUIET_EVENTS = [
    {"hook_event_name": "PreCompact", "session_id": "s1"},
    {"hook_event_name": "Stop", "session_id": "s1", "message": "done"},
    {"hook_event_name": "Notification", "notification_type": "idle_prompt"},
    {"hook_event_name": "UserPromptSubmit", "prompt": "hi"},
    {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {}},
    {"hook_event_name": "SubagentStart", "agent_id": "a1", "agent_type": "Explore"},
    {"hook_event_name": "SubagentStop", "agent_id": "a1", "agent_type": "Explore"},
    {"hook_event_name": "TaskCreated", "task_id": "1", "task_subject": "x"},
    {"hook_event_name": "TaskCompleted", "task_id": "1", "task_subject": "x"},
    {"hook_event_name": "PostToolBatch"},
    {"hook_event_name": ""},
    {},
]
QUIET_IDS = [d.get("hook_event_name") or "none" for d in QUIET_EVENTS]


@pytest.mark.parametrize("data", QUIET_EVENTS, ids=QUIET_IDS)
def test_only_the_permission_request_path_writes_stdout(fake_ntfy, cfg, run, data):
    assert run(dict(data, cwd="/x/proj", session_id=data.get("session_id", "s1"))) == ""


# ---------------------------------------------------------------- 现有行为
def test_stop_publishes_the_completion_notification(fake_ntfy, cfg, run):
    run(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "cwd": "/x/proj",
            "message": "done",
        }
    )
    (payload,) = fake_ntfy.payloads("t-main")
    assert payload["title"] == "Claude 任务完成"
    assert payload["tags"] == ["✅", "stop"] and payload["priority"] == 3
    assert payload["message"] == "[proj] done"


def test_compact_stop_is_suppressed(fake_ntfy, cfg, run, home):
    run({"hook_event_name": "PreCompact", "session_id": "s1", "cwd": "/x/proj"})
    run({"hook_event_name": "Stop", "session_id": "s1", "cwd": "/x/proj"})
    assert fake_ntfy.posts == []
    notes = [
        line.split("note=")[1].strip()
        for line in (home / "events.log").read_text(encoding="utf-8").splitlines()
    ]
    assert notes == ["precompact_marker", "suppressed=compact"]


def test_compact_stop_leaves_the_turn_counters_alone(fake_ntfy, cfg, run):
    base = {"session_id": "s1", "cwd": "/x/proj"}
    run(dict(base, hook_event_name="UserPromptSubmit"))
    run(dict(base, hook_event_name="PostToolUse", tool_name="Bash", tool_input={}))
    run(dict(base, hook_event_name="PreCompact"))
    run(dict(base, hook_event_name="Stop"))
    assert progress.read_state("s1")["tool_calls"] == 1
    assert progress.read_state("s1").get("turn_ended_at", 0) == 0


def test_unknown_event_is_logged_but_not_published(fake_ntfy, cfg, run, home):
    run({"hook_event_name": "PostToolBatch", "cwd": "/x/proj"})
    assert fake_ntfy.posts == []
    assert "note=unhandled" in (home / "events.log").read_text(encoding="utf-8")


def test_malformed_stdin_is_ignored(fake_ntfy, cfg, run):
    assert run(raw="not json") == "" and run(raw="") == "" and run(raw="[1, 2]") == ""
    assert fake_ntfy.posts == []


# ---------------------------------------------------------------- 进度
def test_progress_events_update_state_without_publishing(fake_ntfy, cfg, run, home):
    base = {"session_id": "s1", "cwd": "/x/proj"}
    run(dict(base, hook_event_name="UserPromptSubmit"))
    run(
        dict(
            base,
            hook_event_name="PostToolUse",
            tool_name="Edit",
            tool_input={"file_path": "/x/a.py"},
        )
    )
    run(dict(base, hook_event_name="SubagentStart"))
    assert fake_ntfy.posts == []
    assert (home / "presence").exists()
    assert progress.read_state("s1")["tool_calls"] == 1


def test_stop_appends_a_summary_line_by_default(fake_ntfy, cfg, run):
    base = {"session_id": "s1", "cwd": "/x/proj", "message": "done"}
    run(dict(base, hook_event_name="UserPromptSubmit"))
    for _ in range(2):
        run(dict(base, hook_event_name="PostToolUse", tool_name="Bash", tool_input={}))
    run(dict(base, hook_event_name="Stop"))
    first, summary = fake_ntfy.payloads("t-main")[0]["message"].split("\n")
    assert first == "[proj] done"
    assert summary.startswith("⏱ ") and "工具调用 2" in summary


def test_stop_summary_can_be_switched_off(fake_ntfy, home, run):
    write_config(home, url=fake_ntfy.url, progress={"summary_in_stop": False})
    base = {"session_id": "s1", "cwd": "/x/proj", "message": "done"}
    run(dict(base, hook_event_name="UserPromptSubmit"))
    run(dict(base, hook_event_name="PostToolUse", tool_name="Bash", tool_input={}))
    run(dict(base, hook_event_name="Stop"))
    assert fake_ntfy.payloads("t-main")[0]["message"] == "[proj] done"


def test_stop_without_tool_calls_has_no_summary(fake_ntfy, cfg, run):
    base = {"session_id": "s1", "cwd": "/x/proj", "message": "done"}
    run(dict(base, hook_event_name="UserPromptSubmit"))
    run(dict(base, hook_event_name="Stop"))
    assert fake_ntfy.payloads("t-main")[0]["message"] == "[proj] done"


# ---------------------------------------------------------------- 远程授权
def test_permission_request_decision_is_written_to_stdout(
    fake_ntfy, cfg, run, monkeypatch
):
    monkeypatch.setattr(remote, "POLL_INTERVAL", 0.02)
    monkeypatch.setattr(remote, "new_request_id", lambda: "id7777")
    fake_ntfy.reply_later("t-main-reply", "allow id7777", 0.1)
    out = run(
        {
            "hook_event_name": "PermissionRequest",
            "session_id": "s1",
            "cwd": "/x/proj",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        }
    )
    assert json.loads(out)["hookSpecificOutput"]["decision"] == {"behavior": "allow"}


def test_permission_prompt_notification_is_muted_right_after_a_remote_timeout(
    fake_ntfy, cfg, run
):
    progress.note_remote_timeout("s1", now=time.time())
    muted = {
        "hook_event_name": "Notification",
        "notification_type": "permission_prompt",
        "cwd": "/x/proj",
    }
    run(dict(muted, session_id="s1"))
    assert fake_ntfy.posts == []
    run(dict(muted, session_id="s2"))
    assert fake_ntfy.payloads("t-main")[0]["tags"] == ["🚨", "permission"]


# ---------------------------------------------------------------- 失败安全
def test_internal_errors_never_break_the_hook(fake_ntfy, cfg, run, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(hook.remote, "handle_permission_request", boom)
    assert (
        run(
            {
                "hook_event_name": "PermissionRequest",
                "session_id": "s1",
                "cwd": "/x/proj",
                "tool_name": "Bash",
                "tool_input": {},
            }
        )
        == ""
    )
    monkeypatch.setattr(hook.ntfy, "publish", boom)
    assert run({"hook_event_name": "Stop", "session_id": "s1", "cwd": "/x/proj"}) == ""
    monkeypatch.setattr(hook.progress, "summary_line", boom)
    assert run({"hook_event_name": "Stop", "session_id": "s1", "cwd": "/x/proj"}) == ""


# ---------------------------------------------------------------- 真实入口脚本
def run_entry(stdin, home):
    env = dict(os.environ, CLAUDE_NTFY_HOME=str(home))
    return subprocess.run(
        [sys.executable, ENTRY],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def test_entry_script_behaves_as_a_hook(fake_ntfy, home):
    write_config(home, url=fake_ntfy.url)
    payload = json.dumps(
        {"hook_event_name": "Stop", "cwd": "/x/proj", "message": "done"}
    )
    done = run_entry(payload + "\n", home)
    assert done.returncode == 0 and done.stdout == ""
    assert fake_ntfy.payloads("t-main")[0]["message"] == "[proj] done"
    broken = run_entry("{not json", home)
    assert broken.returncode == 0 and broken.stdout == ""


def test_entry_script_prints_a_remote_decision(fake_ntfy, home):
    write_config(home, url=fake_ntfy.url, remote={"wait_seconds": 20})
    payload = json.dumps(
        {
            "hook_event_name": "PermissionRequest",
            "session_id": "s1",
            "cwd": "/x/proj",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        }
    )
    result = {}

    def target():
        result["proc"] = run_entry(payload, home)

    worker = threading.Thread(target=target)
    worker.start()
    deadline = time.time() + 20
    req_id = None
    while time.time() < deadline and req_id is None:
        requests = fake_ntfy.payloads("t-main")
        if requests:
            req_id = json.loads(requests[0]["actions"][0]["body"])["message"].split(
                " ", 1
            )[1]
        else:
            time.sleep(0.2)
    assert req_id, "entry script never published the request"
    fake_ntfy.add_message("t-main-reply", message="allow %s" % req_id)
    worker.join(30)
    assert not worker.is_alive()
    decision = json.loads(result["proc"].stdout)["hookSpecificOutput"]["decision"]
    assert decision == {"behavior": "allow"} and result["proc"].returncode == 0
