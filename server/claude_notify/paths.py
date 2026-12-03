# -*- coding: utf-8 -*-
"""所有落盘位置。测试与排障时可用环境变量 CLAUDE_NTFY_HOME 把根目录整体重定向。"""

import os


def home() -> str:
    """配置根目录，默认 ~/.config/claude-notify。"""
    return os.environ.get("CLAUDE_NTFY_HOME") or os.path.expanduser(
        "~/.config/claude-notify"
    )


def config_path() -> str:
    """config.json 的位置；CLAUDE_NTFY_CONFIG 可单独指定。"""
    return os.environ.get("CLAUDE_NTFY_CONFIG") or os.path.join(home(), "config.json")


def event_log() -> str:
    """事件元数据日志（只含事件类型、项目名等，不含消息正文）。"""
    return os.path.join(home(), "events.log")


def presence_path() -> str:
    """在席标记：修改时间即最近一次提交提示词的时间。"""
    return os.path.join(home(), "presence")


def state_dir() -> str:
    """每个会话一份进度状态的目录。"""
    return os.path.join(home(), "state")


def safe_name(value: str) -> str:
    """把会话 id 这类外部字符串变成安全的文件名片段；空值统一为 _global。"""
    name = (value or "").strip().replace("/", "_").replace("\x00", "")
    return name or "_global"
