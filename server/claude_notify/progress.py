# -*- coding: utf-8 -*-
"""任务进度：按会话累计定量状态，供完成摘要与「进行中」心跳使用。

只记数字与最近一次的工具名；改动过的文件只存路径哈希用于去重，不存路径本身。
所有更新都在文件锁内完成「读-改-写」，并发的异步钩子不会丢计数。
"""

import fcntl
import hashlib
import json
import os
import tempfile
import time
from typing import Any, Callable, Dict, Optional

from . import ntfy, paths, presence
from .classify import build_body
from .config import section
from .log import log

STATE_TTL = 24 * 3600  # 秒：超过即清理
MAX_FILE_HASHES = 200
DEFAULT_HEARTBEAT_MINUTES = 15
PROMPT_MUTE_WINDOW = 60  # 秒：远程超时后，这段时间内的 permission_prompt 通知不再发
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
HEARTBEAT_TITLE = "Claude 进行中"


def _sid(data: Dict[str, Any]) -> str:
    return str(data.get("session_id") or "")


def _state_path(session_id: str) -> str:
    return os.path.join(paths.state_dir(), paths.safe_name(session_id) + ".json")


def _lock_path(session_id: str) -> str:
    return os.path.join(paths.state_dir(), paths.safe_name(session_id) + ".lock")


def new_state(now: float, label: str = "") -> Dict[str, Any]:
    return {
        "label": label or "",
        "turn_started_at": now,
        "turn_ended_at": 0.0,
        "tool_calls": 0,
        "file_hashes": [],
        "last_tool": "",
        "subagents_started": 0,
        "subagents_done": 0,
        "tasks_created": 0,
        "tasks_done": 0,
        "last_heartbeat_at": now,
        "last_remote_timeout_at": 0.0,
    }


def read_state(session_id: str) -> Dict[str, Any]:
    """读某个会话的状态；文件不存在、损坏或不是字典时视为空状态。"""
    try:
        with open(_state_path(session_id), "r", encoding="utf-8") as f:
            state = json.load(f)
        return dict(state) if isinstance(state, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        log("read_state failed: %r" % e)
        return {}


def _write_state(path: str, state: Dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".state-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def update_state(
    session_id: str, mutator: Callable[[Dict[str, Any]], Dict[str, Any]]
) -> Dict[str, Any]:
    """在文件锁内读-改-写某个会话的状态，返回更新后的副本。

    mutator 收到旧状态（可能为空字典），必须返回新字典，不要就地修改。
    """
    os.makedirs(paths.state_dir(), exist_ok=True)
    with open(_lock_path(session_id), "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = dict(mutator(read_state(session_id)))
            _write_state(_state_path(session_id), state)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    return dict(state)


def _with_label(
    state: Dict[str, Any], label: str, changes: Dict[str, Any]
) -> Dict[str, Any]:
    """应用变更；新事件没带项目名时沿用已记下的。"""
    return dict(state, label=label or state.get("label", ""), **changes)


def _now(now: Optional[float]) -> float:
    return time.time() if now is None else now


# ---------------------------------------------------------------- 采集钩子
# 这些处理函数的签名统一为 (data, cfg, label)，分发器才能按事件名直接调用；
# 个别函数用不到 cfg，也保留参数。
def on_prompt(
    data: Dict[str, Any], cfg: Dict[str, Any], label: str, now: Optional[float] = None
) -> None:
    """UserPromptSubmit：新一轮开始，计数清零；同时记下「人在电脑前」。"""
    try:
        stamp = _now(now)
        presence.touch_presence(stamp)
        update_state(_sid(data), lambda _: new_state(stamp, label))
        cleanup_old_states(stamp)
    except Exception as e:
        log("progress.on_prompt failed: %r" % e)


def _file_hash(tool_name: str, tool_input: Any) -> str:
    if tool_name not in FILE_TOOLS or not isinstance(tool_input, dict):
        return ""
    path = str(tool_input.get("file_path") or "").strip()
    if not path:
        return ""
    return hashlib.sha1(os.path.abspath(path).encode("utf-8", "replace")).hexdigest()[
        :16
    ]


def on_tool_use(
    data: Dict[str, Any], cfg: Dict[str, Any], label: str, now: Optional[float] = None
) -> None:
    """PostToolUse：工具调用 +1、记录改动文件；顺手判断是否该发心跳。"""
    try:
        stamp = _now(now)
        tool_name = str(data.get("tool_name") or "")
        file_hash = _file_hash(tool_name, data.get("tool_input"))

        def bump(state: Dict[str, Any]) -> Dict[str, Any]:
            hashes = list(state.get("file_hashes") or [])
            if file_hash and file_hash not in hashes and len(hashes) < MAX_FILE_HASHES:
                hashes.append(file_hash)
            return _with_label(
                state,
                label,
                {
                    # 没见过本轮的 UserPromptSubmit（比如钩子是中途装的）：从现在起算
                    "turn_started_at": float(state.get("turn_started_at") or 0)
                    or stamp,
                    "tool_calls": int(state.get("tool_calls") or 0) + 1,
                    "last_tool": tool_name,
                    "file_hashes": hashes,
                },
            )

        session_id = _sid(data)
        state = update_state(session_id, bump)
        maybe_heartbeat(session_id, cfg, label, state=state, now=stamp)
    except Exception as e:
        log("progress.on_tool_use failed: %r" % e)


def _bump_counter(data: Dict[str, Any], key: str, label: str) -> Dict[str, Any]:
    return update_state(
        _sid(data), lambda s: _with_label(s, label, {key: int(s.get(key) or 0) + 1})
    )


def on_subagent_start(data: Dict[str, Any], cfg: Dict[str, Any], label: str) -> None:
    try:
        _bump_counter(data, "subagents_started", label)
    except Exception as e:
        log("progress.on_subagent_start failed: %r" % e)


def on_subagent_stop(data: Dict[str, Any], cfg: Dict[str, Any], label: str) -> None:
    try:
        _bump_counter(data, "subagents_done", label)
    except Exception as e:
        log("progress.on_subagent_stop failed: %r" % e)


def _notify_task(
    data: Dict[str, Any],
    cfg: Dict[str, Any],
    label: str,
    state: Dict[str, Any],
    done: bool,
) -> None:
    if not section(cfg, "progress").get("notify_tasks"):
        return
    task_id = str(data.get("task_id") or "?").strip()
    subject = " ".join(str(data.get("task_subject") or "").split())[:80]
    if done:
        text = "📋 完成 #%s %s（%d/%d）" % (
            task_id,
            subject,
            int(state.get("tasks_done") or 0),
            int(state.get("tasks_created") or 0),
        )
    else:
        text = "📋 新任务 #%s %s" % (task_id, subject)
    ntfy.publish(
        cfg,
        "Claude 任务清单",
        "📋,progress",
        "low",
        build_body(text, label),
        topic=ntfy.progress_topic(cfg),
    )


def _on_task(data: Dict[str, Any], cfg: Dict[str, Any], label: str, done: bool) -> None:
    try:
        state = _bump_counter(data, "tasks_done" if done else "tasks_created", label)
        _notify_task(data, cfg, label, state, done)
    except Exception as e:
        log("progress.on_task failed: %r" % e)


def on_task_created(data: Dict[str, Any], cfg: Dict[str, Any], label: str) -> None:
    _on_task(data, cfg, label, done=False)


def on_task_completed(data: Dict[str, Any], cfg: Dict[str, Any], label: str) -> None:
    _on_task(data, cfg, label, done=True)


def mark_turn_end(session_id: str, now: Optional[float] = None) -> None:
    """Stop：本轮结束。之后才到的异步 PostToolUse 不该再触发「进行中」心跳。"""
    try:
        if not read_state(session_id):
            return
        stamp = _now(now)
        update_state(session_id, lambda s: dict(s, turn_ended_at=stamp))
    except Exception as e:
        log("progress.mark_turn_end failed: %r" % e)


# ---------------------------------------------------------------- 摘要与心跳
def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%d 秒" % seconds
    if seconds < 3600:
        return "%d 分钟" % (seconds // 60)
    return "%d 小时 %d 分钟" % (seconds // 3600, seconds % 3600 // 60)


def _count(state: Dict[str, Any], key: str) -> int:
    return int(state.get(key) or 0)


def _has_activity(state: Dict[str, Any]) -> bool:
    return any(
        _count(state, key)
        for key in ("tool_calls", "subagents_started", "tasks_created")
    )


def summary_line(session_id: str, now: Optional[float] = None) -> str:
    """完成通知末尾的摘要行；这一轮什么都没做时返回空串。"""
    try:
        state = read_state(session_id)
        if not _has_activity(state):
            return ""
        elapsed = max(0.0, _now(now) - float(state.get("turn_started_at") or 0))
        parts = ["⏱ %s" % format_duration(elapsed)]
        if _count(state, "tool_calls"):
            parts.append("工具调用 %d" % _count(state, "tool_calls"))
        files = len(state.get("file_hashes") or [])
        if files:
            parts.append("改动文件 %d" % files)
        if _count(state, "subagents_started"):
            parts.append(
                "子代理 %d/%d"
                % (_count(state, "subagents_done"), _count(state, "subagents_started"))
            )
        if _count(state, "tasks_created"):
            parts.append(
                "任务 %d/%d"
                % (_count(state, "tasks_done"), _count(state, "tasks_created"))
            )
        return " · ".join(parts)
    except Exception as e:
        log("progress.summary_line failed: %r" % e)
        return ""


def heartbeat_seconds(cfg: Dict[str, Any]) -> int:
    raw = section(cfg, "progress").get("heartbeat_minutes", DEFAULT_HEARTBEAT_MINUTES)
    try:
        return max(1, int(raw)) * 60
    except (TypeError, ValueError):
        return DEFAULT_HEARTBEAT_MINUTES * 60


def maybe_heartbeat(
    session_id: str,
    cfg: Dict[str, Any],
    label: str,
    state: Optional[Dict[str, Any]] = None,
    now: Optional[float] = None,
) -> bool:
    """距上一次心跳满一个间隔就发一条「进行中」；判断与抢占都在锁内，并发只发一条。"""
    if not section(cfg, "progress").get("enabled"):
        return False
    stamp = _now(now)
    current = state if state is not None else read_state(session_id)
    if not _count(current, "tool_calls") or current.get("turn_ended_at"):
        return False
    interval = heartbeat_seconds(cfg)
    claimed = []

    def claim(old: Dict[str, Any]) -> Dict[str, Any]:
        last = max(
            float(old.get("last_heartbeat_at") or 0),
            float(old.get("turn_started_at") or 0),
        )
        if stamp - last < interval:
            return dict(old)
        claimed.append(True)
        return _with_label(old, label, {"last_heartbeat_at": stamp})

    fresh = update_state(session_id, claim)
    if not claimed:
        return False
    elapsed = max(0.0, stamp - float(fresh.get("turn_started_at") or 0))
    parts = [
        "⏳ 进行中 %s" % format_duration(elapsed),
        "工具调用 %d" % _count(fresh, "tool_calls"),
    ]
    files = len(fresh.get("file_hashes") or [])
    if files:
        parts.append("改动文件 %d" % files)
    if fresh.get("last_tool"):
        parts.append("最近: %s" % fresh["last_tool"])
    body = build_body(" · ".join(parts), fresh.get("label") or label)
    return ntfy.publish(
        cfg, HEARTBEAT_TITLE, "⏳,progress", "low", body, topic=ntfy.progress_topic(cfg)
    )


# ---------------------------------------------------------------- 远程超时标记与清理
def note_remote_timeout(session_id: str, now: Optional[float] = None) -> None:
    try:
        stamp = _now(now)
        update_state(session_id, lambda s: dict(s, last_remote_timeout_at=stamp))
    except Exception as e:
        log("progress.note_remote_timeout failed: %r" % e)


def recent_remote_timeout(session_id: str, now: Optional[float] = None) -> bool:
    """最近 PROMPT_MUTE_WINDOW 秒内有没有「远程超时转终端」。状态读不出来时按没有处理。"""
    try:
        last = float(read_state(session_id).get("last_remote_timeout_at") or 0)
    except (TypeError, ValueError) as e:
        log("recent_remote_timeout: bad marker %r" % e)
        return False
    if last <= 0:
        return False
    return _now(now) - last <= PROMPT_MUTE_WINDOW


def cleanup_old_states(now: Optional[float] = None) -> None:
    """清掉超过 STATE_TTL 没更新的状态文件、锁文件，以及写了一半被中断留下的临时文件。"""
    stamp = _now(now)
    try:
        names = os.listdir(paths.state_dir())
    except OSError:
        return
    for name in names:
        if not (name.endswith((".json", ".lock")) or name.startswith(".state-")):
            continue
        path = os.path.join(paths.state_dir(), name)
        try:
            if stamp - os.path.getmtime(path) > STATE_TTL:
                os.remove(path)
        except OSError:
            pass
