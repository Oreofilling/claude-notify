# -*- coding: utf-8 -*-
"""事件分类：标题 / tags / 优先级 / 正文，以及正文前缀里的项目名。"""

import os
from typing import Any, Dict, Tuple

MARKER_NAME = ".claude-notify"
LABEL_MAX = 40


def classify(data: Dict[str, Any]) -> Tuple[str, str, str, str]:
    """返回 (title, tags, priority, body)。

    tags 同时含 emoji 与类别词（stop/idle/permission/other），
    便于 Windows 端按类别词过滤；emoji 仅美化。
    ntfy priority: default | high | urgent。
    """
    hook = (data.get("hook_event_name") or "").strip()
    ntype = (data.get("notification_type") or "").strip()
    msg = data.get("message") or ""

    if hook == "Stop":
        return (
            "Claude 任务完成",
            "✅,stop",
            "default",
            msg or "已完成响应，等待你的下一步指令。",
        )
    if ntype == "permission_prompt":
        # 任务被卡住直到用户批准，最该提醒 -> 最高优先级
        return (
            "Claude 请求授权",
            "\U0001f6a8,permission",
            "urgent",
            msg or "需要你批准工具权限才能继续，任务已暂停。",
        )
    if ntype == "idle_prompt":
        return (
            "Claude 等待输入",
            "\U0001f4ac,idle",
            "high",
            msg or "Claude 在等你输入下一步。",
        )
    # 兜底：auth_success / elicitation_* / agent_* 等已知或未知类型
    label = ntype or hook or "通知"
    return ("Claude 通知", "\U0001f514,other", "default", msg or ("事件: %s" % label))


def resolve_label(cwd: str, cfg: Dict[str, Any]) -> str:
    """决定正文前缀里的项目名（只读目录/标记文件，绝不读对话内容）。

    优先级：
      1. 项目根 .claude-notify 标记文件（取首个非注释非空行，向上查找）
      2. config.project_labels: {绝对路径: 名字}
      3. 回退：cwd 末段目录名
    """
    # 1. 向上查找 .claude-notify 标记文件
    if cwd:
        d = os.path.abspath(cwd)
        prev = None
        while d and d != prev:
            marker = os.path.join(d, MARKER_NAME)
            try:
                if os.path.isfile(marker):
                    with open(marker, "r", encoding="utf-8") as f:
                        for line in f:
                            s = line.strip()
                            if s and not s.startswith("#"):
                                # 轻清洗：去方括号，避免破坏 [..] 包裹
                                s = s.replace("[", "").replace("]", "")
                                return s[:LABEL_MAX]
            except Exception:
                pass
            prev = d
            d = os.path.dirname(d)
    # 2. config 显式映射（绝对路径 -> 名字）
    labels = cfg.get("project_labels") if isinstance(cfg, dict) else None
    if cwd and isinstance(labels, dict):
        v = (labels.get(cwd) or "").strip()
        if v:
            return v[:LABEL_MAX]
    # 3. 回退：目录名
    return os.path.basename(cwd.rstrip("/")) if cwd else ""


def build_body(base_body: str, label: str) -> str:
    """正文加项目名前缀（label 由 resolve_label 决定）。"""
    return ("[%s] %s" % (label, base_body)) if label else base_body
