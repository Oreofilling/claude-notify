#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 claude-notify 的钩子幂等合并进 Claude Code 的 settings.json。

从 install.sh 的内联脚本迁出，便于测试。只增删指向本钩子的条目，绝不触碰用户
其它钩子与配置；重复执行不会产生重复条目。

用法：merge_hooks.py <settings.json 路径> <钩子脚本绝对路径> <python3 路径>
"""

import json
import os
import shlex
import stat
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

# 同步钩子：Claude Code 要读到它的输出，所以不能 async。
# PermissionRequest 的允许 / 拒绝全靠 stdout 上的 JSON，注册成 async 会让决定被直接丢弃。
SYNC_HOOKS = {"PermissionRequest": 600}
# 异步钩子：只做副作用（发通知、更新进度状态），不阻塞 Claude。
ASYNC_HOOKS = (
    "Stop",
    "Notification",
    "PreCompact",
    "UserPromptSubmit",
    "PostToolUse",
    "SubagentStart",
    "SubagentStop",
    "TaskCreated",
    "TaskCompleted",
)
ASYNC_TIMEOUT = 10


def group_for(event: str, hook_path: str, py_path: str) -> Dict[str, Any]:
    """某个事件下本钩子的注册组。command 用绝对路径，Claude 在任意工作目录都能找到。"""
    # 路径里可能有空格等字符：加引号，免得被 shell 拆成多个词
    cmd = "%s %s" % (shlex.quote(py_path), shlex.quote(hook_path))
    if event in SYNC_HOOKS:
        return {
            "hooks": [{"type": "command", "command": cmd, "timeout": SYNC_HOOKS[event]}]
        }
    return {
        "hooks": [
            {"type": "command", "command": cmd, "timeout": ASYNC_TIMEOUT, "async": True}
        ]
    }


def strip_ours(groups: Any, hook_path: str) -> List[Any]:
    """删除所有指向本钩子的 command，保留用户其它钩子；丢掉变空的 matcher 组。"""
    if not isinstance(groups, list):
        return []
    cleaned = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            cleaned.append(group)
            continue
        keep = [
            h
            for h in group["hooks"]
            if not (isinstance(h, dict) and hook_path in str(h.get("command", "")))
        ]
        if keep:
            cleaned.append(dict(group, hooks=keep))
    return cleaned


def merge_hooks(
    settings: Dict[str, Any], hook_path: str, py_path: str
) -> Dict[str, Any]:
    """返回合并后的新 settings，入参不被修改。"""
    hooks = settings.get("hooks")
    merged = dict(settings)
    out_hooks: Dict[str, Any] = dict(hooks) if isinstance(hooks, dict) else {}
    for event in list(ASYNC_HOOKS) + list(SYNC_HOOKS):
        out_hooks[event] = strip_ours(out_hooks.get(event), hook_path) + [
            group_for(event, hook_path, py_path)
        ]
    merged["hooks"] = out_hooks
    return merged


def load_settings(path: str) -> Tuple[Dict[str, Any], Optional[str]]:
    """读取已有 settings.json。

    返回 (配置, 备份路径)：文件不存在或是字典时备份路径为 None；
    解析失败、或内容合法但不是字典（如 `[1, 2]`）时，先原样备份为 .bak 再从空配置开始，
    这样接下来的写入不会无痕迹地覆盖用户的东西。
    """
    if not os.path.exists(path):
        return {}, None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = None
    if isinstance(data, dict):
        return data, None
    backup = path + ".bak"
    try:
        os.replace(path, backup)
    except Exception:
        return {}, None
    return {}, backup


def save_settings(settings: Dict[str, Any], path: str) -> None:
    """原子写入并沿用原文件权限（新建时 644，与 Claude Code 自己写 settings.json 一致）。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    mode = stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else 0o644
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".settings-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def main(argv: List[str]) -> int:
    if len(argv) != 3:
        sys.stderr.write("用法: merge_hooks.py <settings.json> <hook.py> <python3>\n")
        return 2
    settings_path, hook_path, py_path = argv
    data, backup = load_settings(settings_path)
    if backup:
        print("⚠️  settings.json 不是可用的 JSON 对象，已备份为 %s" % backup)
    save_settings(merge_hooks(data, hook_path, py_path), settings_path)
    print(
        "🔧 已合并钩子到 %s：%s"
        % (settings_path, ", ".join(list(ASYNC_HOOKS) + list(SYNC_HOOKS)))
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
