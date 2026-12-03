# -*- coding: utf-8 -*-
"""钩子入口：按事件白名单分发。

为什么是白名单：本脚本同时挂在 Stop / Notification / PostToolUse 等十来个事件上，
任何「不认识的事件就发一条通知」的兜底都会在每次工具调用时刷屏。
不认识的事件只记一行元数据日志。

只有 PermissionRequest 这一条路径会写 stdout（它的允许 / 拒绝全靠 stdout 上的 JSON）。
任何内部异常都不外抛：不输出、exit 0，Claude 的权限流程照常进行。
"""

import json
import sys
from typing import Any, Dict, Optional, TextIO

from . import compact, config, ntfy, progress, remote
from .classify import build_body, classify, resolve_label
from .log import log, log_event

# 只更新进度状态、不发通知的事件 -> progress 模块里的处理函数名
PROGRESS_EVENTS = {
    "UserPromptSubmit": "on_prompt",
    "PostToolUse": "on_tool_use",
    "SubagentStart": "on_subagent_start",
    "SubagentStop": "on_subagent_stop",
    "TaskCreated": "on_task_created",
    "TaskCompleted": "on_task_completed",
}


def _publish(
    cfg: Dict[str, Any], data: Dict[str, Any], label: str, body: Optional[str] = None
) -> None:
    """按分类结果推送。body 为 None 时用默认文案（加项目名前缀）。"""
    title, tags, priority, text = classify(data)
    body = build_body(text, label) if body is None else body
    log_event(data, label)
    if ntfy.publish(cfg, title, tags, priority, body):
        log("posted | %s | prio=%s | %s" % (title, priority, body))
    else:
        log("publish failed | %s | prio=%s" % (title, priority))


def _on_stop(data: Dict[str, Any], cfg: Dict[str, Any], label: str) -> None:
    session_id = data.get("session_id") or ""
    if compact.consume_compact_stop(session_id):
        log_event(data, label, note="suppressed=compact")
        log("stop suppressed (compact summary) | session=%s" % session_id)
        return
    body = None
    if config.section(cfg, "progress").get("summary_in_stop", True):
        line = progress.summary_line(session_id)
        if line:
            body = build_body(classify(data)[3], label) + "\n" + line
    progress.mark_turn_end(session_id)
    _publish(cfg, data, label, body)


def _on_notification(data: Dict[str, Any], cfg: Dict[str, Any], label: str) -> None:
    session_id = data.get("session_id") or ""
    is_prompt = (data.get("notification_type") or "").strip() == "permission_prompt"
    if is_prompt and progress.recent_remote_timeout(session_id):
        # 刚在手机上超时、转回终端：带按钮的那条请求通知已经在响铃，不再叠一条
        log_event(data, label, note="suppressed=remote_timeout")
        return
    _publish(cfg, data, label)


def _dispatch(
    data: Dict[str, Any], cfg: Dict[str, Any], label: str, out: TextIO
) -> None:
    hook = (data.get("hook_event_name") or "").strip()
    if hook == "PreCompact":
        session_id = data.get("session_id") or ""
        compact.mark_compact(session_id)
        log_event(data, label, note="precompact_marker")
        log("precompact marker set | session=%s" % session_id)
    elif hook == "Stop":
        _on_stop(data, cfg, label)
    elif hook == "Notification":
        _on_notification(data, cfg, label)
    elif hook == "PermissionRequest":
        text = remote.handle_permission_request(data, cfg, label)
        if text:
            out.write(text)  # 全项目唯一一处写 stdout
    elif hook in PROGRESS_EVENTS:
        getattr(progress, PROGRESS_EVENTS[hook])(data, cfg, label)
    else:
        log_event(data, label, note="unhandled")


def handle(raw: str, out: Optional[TextIO] = None) -> None:
    """处理一条钩子输入（Claude Code 从 stdin 给的 JSON 文本）。绝不抛异常。"""
    try:
        data = json.loads(raw) if raw.strip() else {}
    except Exception as e:
        log("stdin parse failed: %r" % e)
        data = {}
    if not isinstance(data, dict):
        data = {}
    try:
        cfg = config.load_config()
        label = resolve_label(data.get("cwd") or "", cfg)
        _dispatch(data, cfg, label, sys.stdout if out is None else out)
    except Exception as e:
        log("hook failed: %r" % e)


def main() -> None:
    """Claude Code 调用的入口：从 stdin 读钩子 JSON，始终以 0 退出。"""
    try:
        raw = sys.stdin.read()
    except Exception as e:
        log("stdin read failed: %r" % e)
        raw = ""
    handle(raw)
