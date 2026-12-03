# -*- coding: utf-8 -*-
"""compact 抑制：compact 摘要回合结束时的 Stop 不弹窗。

PreCompact 钩子写一条「最近发生过 compact」的标记；随后若 Stop 落在窗口内，
即判定为 compact 摘要回合（无真实答案），跳过弹窗。
仅按会话 id 写标记文件，绝不读对话内容；标记一次性消费 + 过期自动清理。
"""

import os
import time

from . import paths
from .log import log

COMPACT_SUPPRESS_WINDOW = 180  # 秒
STALE_MARKER_AGE = 3600  # 秒：超过即顺手清理
MARKER_PREFIX = "compact-"
MARKER_SUFFIX = ".marker"


def _marker_path(session_id: str) -> str:
    return os.path.join(
        paths.home(), MARKER_PREFIX + paths.safe_name(session_id) + MARKER_SUFFIX
    )


def mark_compact(session_id: str) -> None:
    """PreCompact 触发：写一条时间戳标记，供随后的 Stop 判定是否为 compact 摘要回合。"""
    try:
        os.makedirs(paths.home(), exist_ok=True)
        with open(_marker_path(session_id), "w", encoding="utf-8") as f:
            f.write("%.3f" % time.time())
    except Exception as e:
        log("mark_compact failed: %r" % e)


def _sweep_stale(now: float) -> None:
    """清理超过 STALE_MARKER_AGE 的标记，避免堆积。"""
    try:
        for name in os.listdir(paths.home()):
            if not (name.startswith(MARKER_PREFIX) and name.endswith(MARKER_SUFFIX)):
                continue
            p = os.path.join(paths.home(), name)
            try:
                if now - os.path.getmtime(p) > STALE_MARKER_AGE:
                    os.remove(p)
            except Exception:
                pass
    except Exception:
        pass


def consume_compact_stop(session_id: str) -> bool:
    """Stop 触发：若本会话近期(<=COMPACT_SUPPRESS_WINDOW)有 PreCompact 标记，
    视为 compact 摘要回合 -> 返回 True（应跳过弹窗），并删除标记（一次性消费）。

    判定只依赖标记文件的 mtime 与 session_id，绝不读 transcript / 消息正文。
    """
    now = time.time()
    _sweep_stale(now)
    path = _marker_path(session_id)
    try:
        if not os.path.isfile(path):
            return False
        fresh = (now - os.path.getmtime(path)) <= COMPACT_SUPPRESS_WINDOW
        os.remove(path)  # 一次性消费（命中或过期都删，避免重复抑制）
        return fresh
    except Exception as e:
        log("consume_compact_stop failed: %r" % e)
        return False
