# -*- coding: utf-8 -*-
"""在席检测：最近是否有人在任一会话里提交过提示词。

UserPromptSubmit 钩子 touch 一个标记文件；auto 模式下标记足够新就视为人在电脑前，
授权请求照旧留在终端、不交给手机。只看文件修改时间，不读任何内容。
"""

import os
import time
from typing import Any, Dict, Optional

from . import paths
from .config import section
from .log import log

DEFAULT_AWAY_AFTER = 300  # 秒


def touch_presence(now: Optional[float] = None) -> None:
    """记下「此刻有人提交了提示词」。"""
    stamp = time.time() if now is None else now
    try:
        path = paths.presence_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8"):
            pass
        os.utime(path, (stamp, stamp))
    except Exception as e:
        log("touch_presence failed: %r" % e)


def last_presence() -> float:
    """最近一次提交提示词的 unix 时间；没有记录返回 0。"""
    try:
        return os.path.getmtime(paths.presence_path())
    except OSError:
        return 0.0


def away_after_seconds(cfg: Dict[str, Any]) -> int:
    raw = section(cfg, "remote").get("away_after_seconds", DEFAULT_AWAY_AFTER)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return DEFAULT_AWAY_AFTER


def is_present(cfg: Dict[str, Any], now: Optional[float] = None) -> bool:
    """标记足够新（<= away_after_seconds）即视为在电脑前。"""
    last = last_presence()
    if last <= 0:
        return False
    current = time.time() if now is None else now
    return current - last <= away_after_seconds(cfg)


def describe(cfg: Dict[str, Any], now: Optional[float] = None) -> str:
    """给 selftest / mode 看的一行说明。"""
    last = last_presence()
    if last <= 0:
        return "尚无记录（装好后第一次提交提示词起生效）"
    gap = max(0.0, (time.time() if now is None else now) - last)
    state = "在电脑前" if gap <= away_after_seconds(cfg) else "已离开"
    return "%s（%.0f 秒前提交过提示词，%.0f 秒内算在席）" % (
        state,
        gap,
        away_after_seconds(cfg),
    )
