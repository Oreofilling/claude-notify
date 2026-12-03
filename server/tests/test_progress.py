# -*- coding: utf-8 -*-
"""progress：会话进度状态、摘要、心跳、任务清单事件。"""

import json
import os
import threading
import time

from claude_notify import config, presence, progress
from conftest import write_config

START = 1_000_000.0


def event(name, **extra):
    data = {"hook_event_name": name, "session_id": "s1", "cwd": "/x/proj"}
    data.update(extra)
    return data


def tool(tool_name, tool_input=None, now=None, session_id="s1", cfg=None):
    progress.on_tool_use(
        event(
            "PostToolUse",
            tool_name=tool_name,
            tool_input=tool_input or {},
            session_id=session_id,
        ),
        cfg if cfg is not None else {},
        "proj",
        now=now,
    )


# ---------------------------------------------------------------- 状态采集
def test_prompt_resets_state_and_marks_presence(home):
    tool("Bash")
    assert presence.last_presence() == 0
    progress.on_prompt(event("UserPromptSubmit"), {}, "proj")
    state = progress.read_state("s1")
    assert state["tool_calls"] == 0 and state["label"] == "proj"
    assert presence.last_presence() > 0


def test_tool_use_counts_and_dedups_files_without_storing_paths(home):
    progress.on_prompt(event("UserPromptSubmit"), {}, "proj")
    calls = (
        ("Edit", "/x/a.py"),
        ("Write", "/x/b.py"),
        ("Edit", "/x/a.py"),
        ("Edit", "/x/./a.py"),
        ("Bash", None),
    )
    for name, path in calls:
        tool(name, {"file_path": path} if path else {"command": "ls"})
    state = progress.read_state("s1")
    assert state["tool_calls"] == 5
    assert len(state["file_hashes"]) == 2
    assert state["last_tool"] == "Bash"
    assert "a.py" not in json.dumps(state)


def test_tool_use_without_a_known_turn_starts_counting_now(home):
    tool("Read", now=START)
    state = progress.read_state("s1")
    assert state["turn_started_at"] == START and state["tool_calls"] == 1


def test_concurrent_updates_do_not_lose_counts(home):
    progress.on_prompt(event("UserPromptSubmit"), {}, "proj")

    def worker():
        for _ in range(25):
            tool("Read")

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert progress.read_state("s1")["tool_calls"] == 200


def test_subagent_and_task_counters(home):
    progress.on_prompt(event("UserPromptSubmit"), {}, "proj", now=START)
    for _ in range(2):
        progress.on_subagent_start(event("SubagentStart", agent_id="a"), {}, "proj")
    progress.on_subagent_stop(event("SubagentStop", agent_id="a"), {}, "proj")
    for _ in range(3):
        progress.on_task_created(
            event("TaskCreated", task_id="1", task_subject="t"), {}, "proj"
        )
    for _ in range(2):
        progress.on_task_completed(
            event("TaskCompleted", task_id="1", task_subject="t"), {}, "proj"
        )
    assert progress.summary_line("s1", now=START + 14 * 60 + 5) == (
        "⏱ 14 分钟 · 子代理 1/2 · 任务 2/3"
    )


def test_session_id_is_sanitized_in_state_file_names(home):
    progress.on_prompt(event("UserPromptSubmit", session_id="../../etc/evil"), {}, "p")
    names = [n for n in os.listdir(str(home / "state")) if n.endswith(".json")]
    assert names == [".._.._etc_evil.json"]
    assert progress.read_state("../../etc/evil")["label"] == "p"


# ---------------------------------------------------------------- 摘要
def test_summary_line_is_empty_when_nothing_happened(home):
    assert progress.summary_line("s1") == ""
    progress.on_prompt(event("UserPromptSubmit"), {}, "proj", now=START)
    assert progress.summary_line("s1", now=START + 3) == ""


def test_summary_line_formats_duration_and_counts(home):
    progress.on_prompt(event("UserPromptSubmit"), {}, "proj", now=START)
    for name in ("Bash", "Read", "Edit"):
        tool(name, {"file_path": "/x/a"} if name == "Edit" else None)
    assert (
        progress.summary_line("s1", now=START + 30)
        == "⏱ 30 秒 · 工具调用 3 · 改动文件 1"
    )
    assert progress.summary_line("s1", now=START + 2 * 3600 + 5 * 60).startswith(
        "⏱ 2 小时 5 分钟"
    )


def test_format_duration():
    assert progress.format_duration(5) == "5 秒"
    assert progress.format_duration(59) == "59 秒"
    assert progress.format_duration(60) == "1 分钟"
    assert progress.format_duration(14 * 60) == "14 分钟"
    assert progress.format_duration(3 * 3600) == "3 小时 0 分钟"


# ---------------------------------------------------------------- 心跳
def heartbeat_cfg(fake_ntfy, home, **overrides):
    write_config(
        home,
        url=fake_ntfy.url,
        progress=dict({"enabled": True, "heartbeat_minutes": 15}, **overrides),
    )
    return config.load_config()


def test_heartbeat_is_throttled_and_only_goes_to_the_progress_topic(fake_ntfy, home):
    cfg = heartbeat_cfg(fake_ntfy, home)
    progress.on_prompt(event("UserPromptSubmit"), cfg, "proj", now=START)
    tool("Read", now=START + 60, cfg=cfg)
    assert fake_ntfy.payloads("t-main-progress") == []  # 还没到间隔
    tool("Read", now=START + 15 * 60 + 1, cfg=cfg)
    (beat,) = fake_ntfy.payloads("t-main-progress")
    assert beat["title"] == "Claude 进行中"
    assert beat["priority"] == 2 and beat["tags"] == ["⏳", "progress"]
    assert beat["message"] == "[proj] ⏳ 进行中 15 分钟 · 工具调用 2 · 最近: Read"
    tool("Read", now=START + 16 * 60, cfg=cfg)
    assert len(fake_ntfy.payloads("t-main-progress")) == 1  # 间隔内不重复
    assert fake_ntfy.payloads("t-main") == []  # 主 topic 不受影响


def test_heartbeat_is_off_by_default(fake_ntfy, cfg):
    progress.on_prompt(event("UserPromptSubmit"), cfg, "proj", now=START)
    tool("Read", now=START + 3600, cfg=cfg)
    assert fake_ntfy.posts == []


def test_heartbeat_has_exactly_one_winner_under_concurrency(fake_ntfy, home):
    cfg = heartbeat_cfg(fake_ntfy, home)
    progress.on_prompt(event("UserPromptSubmit"), cfg, "proj", now=START)
    threads = [
        threading.Thread(
            target=tool, args=("Read",), kwargs={"now": START + 3600, "cfg": cfg}
        )
        for _ in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(fake_ntfy.payloads("t-main-progress")) == 1


def test_no_heartbeat_after_the_turn_ended(fake_ntfy, home):
    cfg = heartbeat_cfg(fake_ntfy, home)
    progress.on_prompt(event("UserPromptSubmit"), cfg, "proj", now=START)
    progress.mark_turn_end("s1", now=START + 10)
    tool("Read", now=START + 3600, cfg=cfg)  # Stop 之后才到的异步 PostToolUse
    assert fake_ntfy.posts == []


# ---------------------------------------------------------------- 任务清单事件
def test_task_events_go_to_the_progress_topic_only_when_enabled(fake_ntfy, home):
    cfg = heartbeat_cfg(fake_ntfy, home, enabled=False, notify_tasks=True)
    progress.on_task_created(
        event("TaskCreated", task_id="7", task_subject="写测试"), cfg, "proj"
    )
    progress.on_task_completed(
        event("TaskCompleted", task_id="7", task_subject="写测试"), cfg, "proj"
    )
    messages = [m["message"] for m in fake_ntfy.payloads("t-main-progress")]
    assert messages == ["[proj] 📋 新任务 #7 写测试", "[proj] 📋 完成 #7 写测试（1/1）"]
    assert fake_ntfy.payloads("t-main") == []
    assert progress.read_state("s1")["tasks_done"] == 1


def test_task_events_are_counted_but_not_pushed_by_default(fake_ntfy, cfg):
    progress.on_task_created(
        event("TaskCreated", task_id="7", task_subject="写测试"), cfg, "p"
    )
    assert fake_ntfy.posts == []
    assert progress.read_state("s1")["tasks_created"] == 1


# ---------------------------------------------------------------- 远程超时标记与清理
def test_remote_timeout_marker_respects_its_window(home):
    assert progress.recent_remote_timeout("s1") is False
    progress.note_remote_timeout("s1", now=1000.0)
    assert progress.recent_remote_timeout("s1", now=1000 + 59) is True
    assert progress.recent_remote_timeout("s1", now=1000 + 61) is False


def test_corrupt_state_file_is_logged_and_treated_as_empty(home, monkeypatch, capsys):
    (home / "state").mkdir(parents=True)
    (home / "state" / "s1.json").write_text("{broken", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_NTFY_DEBUG", "1")
    assert progress.read_state("s1") == {}
    assert "read_state failed" in capsys.readouterr().err
    assert progress.summary_line("s1") == ""
    assert progress.recent_remote_timeout("s1") is False


def test_corrupt_timeout_marker_never_raises(home):
    progress.on_prompt(event("UserPromptSubmit"), {}, "p")
    corrupt = json.dumps({"last_remote_timeout_at": "oops"})
    (home / "state" / "s1.json").write_text(corrupt, encoding="utf-8")
    assert progress.recent_remote_timeout("s1") is False


def test_leftover_temp_files_are_cleaned_too(home):
    progress.on_prompt(event("UserPromptSubmit", session_id="s1"), {}, "p")
    (home / "state" / ".state-abc123").write_text("", encoding="utf-8")
    stale = time.time() - progress.STATE_TTL - 60
    for path in (home / "state").iterdir():
        os.utime(str(path), (stale, stale))
    progress.on_prompt(event("UserPromptSubmit", session_id="s2"), {}, "p")
    assert ".state-abc123" not in os.listdir(str(home / "state"))


def test_stale_state_files_are_cleaned(home):
    progress.on_prompt(event("UserPromptSubmit", session_id="old"), {}, "p")
    stale = time.time() - progress.STATE_TTL - 60
    for path in (home / "state").iterdir():
        os.utime(str(path), (stale, stale))
    progress.on_prompt(event("UserPromptSubmit", session_id="new"), {}, "p")
    names = os.listdir(str(home / "state"))
    assert "old.json" not in names and "old.lock" not in names
    assert "new.json" in names
