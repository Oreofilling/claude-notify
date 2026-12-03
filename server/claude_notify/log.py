# -*- coding: utf-8 -*-
"""日志：调试信息到 stderr（需 CLAUDE_NTFY_DEBUG），事件元数据到 events.log。

两处都绝不写消息正文、命令、路径或 token，只写事件类型、项目名与长度等元数据。
"""

import os
import sys
import time
from typing import Any, Dict

from . import paths


def log(msg: Any) -> None:
    """调试输出到 stderr（不影响 Claude，进程始终 exit 0）。"""
    if not os.environ.get("CLAUDE_NTFY_DEBUG"):
        return
    try:
        sys.stderr.write("[claude-notify] " + str(msg) + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _clean(value: Any) -> str:
    """把外部来的值压成单行：换行写成字面的 \\n，回车直接去掉，防止伪造日志行。"""
    return str(value).replace("\r", "").replace("\n", "\\n")


def log_event(data: Dict[str, Any], label: str, note: str = "") -> None:
    """只记元数据，用于定位 compact 等误触发。

    events.log 字段：时间 / hook_event_name / notification_type / stop_hook_active /
    label / last_assistant_message 长度与是否为空 / payload 顶层键名 / 可选 note。
    """
    try:
        payload = data if isinstance(data, dict) else {}
        keys = ",".join(sorted(_clean(k) for k in payload.keys())) or "-"
        lam = payload.get("last_assistant_message")
        lam = lam if isinstance(lam, str) else ("" if lam is None else str(lam))
        line = (
            "%s hook=%s ntype=%s stop_active=%s label=%s lam_len=%s lam_empty=%s keys=%s"
            % (
                time.strftime("%Y-%m-%d %H:%M:%S"),
                _clean(payload.get("hook_event_name") or "-"),
                _clean(payload.get("notification_type") or "-"),
                _clean(payload.get("stop_hook_active")),
                _clean(label or "-"),
                len(lam),
                str(not bool(lam.strip())),
                keys,
            )
        )
        if note:
            line += " note=%s" % _clean(note)
        line += "\n"
        os.makedirs(os.path.dirname(paths.event_log()), exist_ok=True)
        with open(paths.event_log(), "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass
