# -*- coding: utf-8 -*-
"""远程授权：把 Claude Code 的 PermissionRequest 交给手机回答。

流程：判断是否走手机 → 推送带三个按钮的紧急通知 → 轮询回传 topic 等答复 →
把 allow / deny 以 JSON 交给钩子写到 stdout。拿不到答复（超时、ntfy 故障、
用户点了「在终端处理」）一律「不干预」，终端照常弹窗。

要点：
  - req_id 一次性，只在本进程等待期间有效；别的会话或过期的回传一律忽略。
  - 不从手机返回 updatedPermissions，手机上不做「始终允许」。
  - 本模块的异常由调用方兜住，绝不阻塞 Claude 的权限流程。
"""

import json
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from . import ntfy, presence, progress
from .classify import build_body
from .config import section
from .log import log, log_event

MODES = ("auto", "always", "off")
SKIP_TOOLS = ("AskUserQuestion",)  # 需要人选一个答案，允许/拒绝回答不了，留给终端
POLL_INTERVAL = 2.0  # 秒
POLL_TIMEOUT = 5.0  # 秒：单次轮询的超时
MAX_POLL_FAILURES = 5  # 轮询连续失败这么多次（ntfy 挂了）就放弃等待
MAX_WAIT_SECONDS = 570  # 钩子注册的超时是 600 秒，留出收尾余量
CURSOR_LEAD = 60  # 秒：轮询游标从请求发起前 60 秒起，容忍时钟偏差
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
PLAN_TOOL = "ExitPlanMode"
PREVIEW_MIN, PREVIEW_DEFAULT, PREVIEW_MAX = 10, 200, 1000
REQUEST_TITLE = "Claude 请求授权 · 可在手机上批准"
TEST_TITLE = "🧪 远程授权测试"
DENY_MESSAGE = "用户在手机上拒绝了这次调用。不要原样重试，先向用户说明或改用其它方案。"
OUTCOMES = {
    "allow": ("已远程允许", "✅,other,remote", "已在手机上允许"),
    "deny": (
        "已远程拒绝",
        "⛔,other,remote",
        "已在手机上拒绝，Claude 会换方案或向你说明",
    ),
    "timeout": ("授权请求已超时", "⌛,other,remote", ""),
    "unreachable": (
        "授权请求未收到答复",
        "⌛,other,remote",
        "发出请求后 ntfy 回传通道失联，已转回终端处理",
    ),
}

# wait_for_reply 的返回值之一：请求已发出，但轮询回传 topic 持续失败（ntfy 中途挂了）。
# 与「超时」（返回空串）区分开，只是为了通知和日志说实话；两种情况都转回终端。
UNREACHABLE = "unreachable"


def new_request_id() -> str:
    return secrets.token_hex(8)


def wait_seconds(cfg: Dict[str, Any]) -> int:
    """等手机答复的秒数，夹在 1..MAX_WAIT_SECONDS。"""
    raw = section(cfg, "remote").get("wait_seconds", 300)
    try:
        return max(1, min(int(raw), MAX_WAIT_SECONDS))
    except (TypeError, ValueError):
        return 300


def should_wait(cfg: Dict[str, Any], tool_name: str) -> Tuple[bool, str]:
    """是否把这次授权请求交给手机。返回 (走手机?, 原因)。"""
    remote_cfg = section(cfg, "remote")
    mode = remote_cfg.get("mode", "auto")
    if mode not in MODES:
        mode = "auto"
    if mode == "off":
        return False, "mode_off"
    if (tool_name or "").strip() in SKIP_TOOLS:
        return False, "skip_tool"
    if mode == "auto" and presence.is_present(cfg):
        return False, "present"
    return True, mode


def _preview_chars(cfg: Dict[str, Any]) -> int:
    raw = section(cfg, "remote").get("preview_chars", PREVIEW_DEFAULT)
    try:
        return max(PREVIEW_MIN, min(int(raw), PREVIEW_MAX))
    except (TypeError, ValueError):
        return PREVIEW_DEFAULT


def _raw_text(tool_name: str, tool_input: Any) -> str:
    """每种工具取最能让人判断的那一个字段。"""
    if not isinstance(tool_input, dict):
        return "" if tool_input is None else str(tool_input)
    if tool_name == "Bash":
        return str(tool_input.get("command") or "")
    if tool_name in FILE_TOOLS or tool_name == "Read":
        return str(tool_input.get("file_path") or "")
    if tool_name == PLAN_TOOL:
        return str(tool_input.get("plan") or "")
    return json.dumps(tool_input, ensure_ascii=False, sort_keys=True)


def describe_tool_call(
    tool_name: str, tool_input: Any, cfg: Dict[str, Any]
) -> Tuple[str, str]:
    """返回 (正文字段名, 截断预览)。preview 关闭或没有内容时预览为空串。"""
    tool_name = tool_name or ""
    if tool_name == "Bash":
        field = "命令"
    elif tool_name in FILE_TOOLS:
        field = "文件"
    elif tool_name == PLAN_TOOL:
        field = "计划"
    elif tool_name == "Read":
        field = "读取"
    else:
        field = "输入"
    if not section(cfg, "remote").get("preview", True):
        return field, ""
    text = " ".join(_raw_text(tool_name, tool_input).split())
    limit = _preview_chars(cfg)
    return field, text[:limit] + "…" if len(text) > limit else text


def request_lines(cfg: Dict[str, Any], data: Dict[str, Any], wait_s: int) -> List[str]:
    tool_name = (data.get("tool_name") or "").strip()
    field, preview = describe_tool_call(tool_name, data.get("tool_input"), cfg)
    lines = ["工具: %s" % tool_name]
    agent_type = " ".join(str(data.get("agent_type") or "").split())
    if agent_type:
        lines.append("子代理: %s" % agent_type)
    if preview:
        lines.append("%s: %s" % (field, preview))
    lines.append("⏱ %d 分钟内点按钮；超时后转回终端" % max(1, wait_s // 60))
    return lines


def send_request(
    cfg: Dict[str, Any],
    data: Dict[str, Any],
    label: str,
    req_id: str,
    wait_s: Optional[int] = None,
    test: bool = False,
) -> bool:
    """推送带三个按钮的紧急通知；返回是否发送成功。

    不给这条通知设缓存时长：它必须留在 ntfy 的服务器缓存里（iPhone 从缓存取消息，
    而且带 cache 字段在 2.27 上反而会让消息不进缓存）。
    """
    seconds = wait_seconds(cfg) if wait_s is None else wait_s
    body = build_body("\n".join(request_lines(cfg, data, seconds)), label)
    return ntfy.publish(
        cfg,
        TEST_TITLE if test else REQUEST_TITLE,
        "\U0001f6a8,permission",
        "urgent",
        body,
        actions=ntfy.reply_actions(cfg, req_id),
    )


def parse_reply(messages: List[Dict[str, Any]], req_id: str) -> str:
    """从一批消息里找属于自己的回传；正文形如「<verb> <req_id>」。"""
    for message in messages:
        if not isinstance(message, dict):
            continue
        verb, _, ident = str(message.get("message") or "").strip().partition(" ")
        if ident.strip() == req_id and verb in ("allow", "deny", "defer"):
            return verb
    return ""


def wait_for_reply(cfg: Dict[str, Any], req_id: str, deadline: float) -> str:
    """轮询回传 topic，直到拿到自己的答复或超过 deadline。

    游标初值取「现在 - CURSOR_LEAD」以容忍时钟偏差，之后只按服务端消息时间推进；
    期间不会漏掉同一秒内后到的消息。ntfy 持续不可达时提前放弃，不干等。
    """
    topic = ntfy.reply_topic(cfg)
    cursor = int(time.time()) - CURSOR_LEAD
    failures = 0
    while time.monotonic() < deadline:
        cursor, messages, ok = ntfy.poll_once(cfg, topic, cursor, POLL_TIMEOUT)
        if ok:
            failures = 0
            decision = parse_reply(messages, req_id)
            if decision:
                return decision
        else:
            failures += 1
            if failures >= MAX_POLL_FAILURES:
                log("reply polling kept failing; stop waiting")
                return UNREACHABLE
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(POLL_INTERVAL, remaining))
    return ""


def decision_json(decision: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """PermissionRequest 钩子写到 stdout 的 JSON。"""
    if decision == "deny":
        verdict: Dict[str, Any] = {"behavior": "deny", "message": DENY_MESSAGE}
    else:
        verdict = {"behavior": "allow"}
        if (data.get("tool_name") or "") == PLAN_TOOL:
            # ExitPlanMode 必须把原输入原样带回，否则不算真正批准了计划
            verdict["updatedInput"] = data.get("tool_input") or {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": verdict,
        }
    }


def send_outcome(
    cfg: Dict[str, Any],
    data: Dict[str, Any],
    label: str,
    outcome: str,
    wait_s: Optional[int] = None,
) -> None:
    """把结果告诉所有订阅端：已允许 / 已拒绝 / 超时转终端。"""
    if outcome not in OUTCOMES:
        return
    title, tags, text = OUTCOMES[outcome]
    if outcome == "timeout":
        seconds = wait_seconds(cfg) if wait_s is None else wait_s
        text = "%d 分钟内未收到手机答复，已转回终端处理" % max(1, seconds // 60)
    tool_name = (data.get("tool_name") or "").strip() or "工具"
    ntfy.publish(
        cfg, title, tags, "default", build_body("%s：%s" % (tool_name, text), label)
    )


def handle_permission_request(
    data: Dict[str, Any], cfg: Dict[str, Any], label: str
) -> Optional[str]:
    """PermissionRequest 钩子的全部流程。

    返回要写到 stdout 的 JSON；返回 None 表示不干预，由终端照常询问。
    """
    tool_name = (data.get("tool_name") or "").strip()
    wait, reason = should_wait(cfg, tool_name)
    if not wait:
        log_event(data, label, note="remote_skipped=%s" % reason)
        return None
    wait_s = wait_seconds(cfg)
    req_id = new_request_id()
    if not send_request(cfg, data, label, req_id, wait_s=wait_s):
        log_event(data, label, note="remote_request_failed")
        return None
    decision = wait_for_reply(cfg, req_id, time.monotonic() + wait_s)
    session_id = data.get("session_id") or ""
    if not decision:
        progress.note_remote_timeout(session_id)
        send_outcome(cfg, data, label, "timeout", wait_s=wait_s)
        log_event(data, label, note="remote_timeout")
        return None
    if decision == UNREACHABLE:
        # 请求发出后 ntfy 中途失联：同样转回终端，但通知和日志里与「超时」分开说
        progress.note_remote_timeout(session_id)
        send_outcome(cfg, data, label, UNREACHABLE, wait_s=wait_s)
        log_event(data, label, note="remote_unreachable")
        return None
    log_event(data, label, note="remote_%s" % decision)
    if decision == "defer":
        return None
    send_outcome(cfg, data, label, decision)
    return json.dumps(decision_json(decision, data), ensure_ascii=False)
