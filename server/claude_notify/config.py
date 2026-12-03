# -*- coding: utf-8 -*-
"""配置读取：~/.config/claude-notify/config.json，缺失字段用默认值深合并补齐。"""

import json
import os
import tempfile
from typing import Any, Dict, Optional

from . import paths
from .log import log

DEFAULT_URL = "https://ntfy.sh"
TIMEOUT = 5  # 秒：单次 ntfy 请求超时，避免拖慢 Claude

# 配置默认值。remote / progress 两段是新增能力，默认值保证「装上即与旧行为一致」：
#   remote.mode=auto     只有判定人不在电脑前时，才把授权请求交给手机
#   progress.enabled     进度心跳默认关闭
DEFAULTS: Dict[str, Any] = {
    "url": DEFAULT_URL,
    "topic": "",
    "token": "",
    # 手机可达的 ntfy 地址（Tailscale Funnel / 反代的 base-url）；留空则等于 url
    "public_url": "",
    # 回传按钮专用的 token（可选）：设为只能写 <topic>-reply 的专用 token，
    # 授权请求的通知里就不会出现主 token；留空则与主 token 相同
    "reply_token": "",
    "remote": {
        "mode": "auto",  # auto | always | off
        "wait_seconds": 300,  # 等手机答复的最长时间（钩子自身上限 600 秒）
        "away_after_seconds": 300,  # auto 模式：多久没提交提示词算「离开」
        "preview": True,  # 通知里显示命令 / 路径的截断预览
        "preview_chars": 200,
    },
    "progress": {
        "enabled": False,  # 是否推送「进行中」心跳
        "topic": "",  # 留空则用 <topic>-progress
        "heartbeat_minutes": 15,
        "summary_in_stop": True,  # 完成通知追加一行摘要
        "notify_tasks": False,  # 推送任务清单的新建 / 完成（含任务标题）
    },
}


def deep_merge(
    base: Dict[str, Any], override: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    """返回新字典：override 覆盖 base，嵌套字典递归合并，两侧均不被修改。"""
    out = dict(base)
    for key, value in (override or {}).items():
        current = out.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            out[key] = deep_merge(current, value)
        else:
            out[key] = value
    return out


def section(cfg: Dict[str, Any], name: str) -> Dict[str, Any]:
    """取配置的某一段；缺失或类型不对时返回空字典，调用方不必层层判空。"""
    value = cfg.get(name) if isinstance(cfg, dict) else None
    return value if isinstance(value, dict) else {}


def _env_config() -> Dict[str, Any]:
    """没有可用配置文件时的回退：全部来自环境变量。"""
    return {
        "url": os.environ.get("CLAUDE_NTFY_URL", DEFAULT_URL),
        "topic": os.environ.get("CLAUDE_NTFY_TOPIC", ""),
        "token": os.environ.get("CLAUDE_NTFY_TOKEN", ""),
    }


def _read_file(path: str) -> Optional[Dict[str, Any]]:
    """只读文件本身，不走环境变量。

    返回 None 表示文件缺失、损坏或不是字典；内容为空对象 {} 时原样返回。
    """
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception as e:
        log("config read failed: %r" % e)
        return None
    return cfg if isinstance(cfg, dict) else None


def read_config(path: Optional[str] = None) -> Dict[str, Any]:
    """读原始配置（不补默认值）；文件缺失或损坏时回退环境变量。"""
    cfg = _read_file(path or paths.config_path())
    return _env_config() if cfg is None else cfg


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """原始配置叠加默认值。用户自己加的键（如 project_labels）原样保留。"""
    return deep_merge(DEFAULTS, read_config(path))


def write_config(cfg: Dict[str, Any], path: Optional[str] = None) -> None:
    """原子写回配置文件，权限保持 600（里面有 token）。"""
    target = path or paths.config_path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".config-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def set_mode(mode: str, path: Optional[str] = None) -> Dict[str, Any]:
    """改 remote.mode 并写回；返回更新后的完整配置。

    只改文件里已有的内容，不把环境变量的值固化进文件。
    """
    target = path or paths.config_path()
    cfg = deep_merge(_read_file(target) or {}, {"remote": {"mode": mode}})
    write_config(cfg, target)
    return deep_merge(DEFAULTS, cfg)


def ensure_installed_config(topic: str, path: Optional[str] = None) -> Dict[str, Any]:
    """安装脚本用：已有值一律保留，只补上缺失或为空的 url / topic / token。

    不走环境变量回退（安装写入的应当是文件里的真实值）。返回写回后的原始配置。
    """
    target = path or paths.config_path()
    cfg = dict(_read_file(target) or {})
    if not str(cfg.get("url") or "").strip():
        cfg["url"] = DEFAULT_URL
    if not str(cfg.get("topic") or "").strip():
        cfg["topic"] = topic
    if not str(cfg.get("token") or "").strip():
        cfg["token"] = ""
    write_config(cfg, target)
    return cfg
