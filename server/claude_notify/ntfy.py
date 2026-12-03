# -*- coding: utf-8 -*-
"""ntfy 客户端：JSON 发布、回传按钮、轮询。只用标准库 urllib。

约定：
  - 钩子自己发请求用 url（服务器本机地址，如 http://127.0.0.1:8090）。
  - 通知里的按钮由手机执行，必须用 public_url（手机可达的 HTTPS 地址）。
  - 任何请求失败都不抛异常，由调用方决定如何降级。
"""

import json
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from .config import DEFAULT_URL, TIMEOUT, section
from .log import log

_PRIO = {"min": 1, "low": 2, "default": 3, "high": 4, "urgent": 5}
REPLY_SUFFIX = "-reply"
PROGRESS_SUFFIX = "-progress"
# 发布体里不要带 cache 字段。实测 ntfy 2.27：JSON 发布只要带了 cache（哪怕写的是时长），
# 消息就不进缓存，之后按 since 轮询读不到。回传和授权请求都必须留在缓存里：
# 钩子靠轮询读回传，iPhone 也是从缓存里取消息。
REPLY_VERBS = (("✅ 允许", "allow"), ("❌ 拒绝", "deny"), ("💻 在终端处理", "defer"))


def prio_num(priority: str) -> int:
    """ntfy 数值优先级（JSON 发布接口用数字 1-5），未知值按 default。"""
    return _PRIO.get(priority, 3)


def _bearer(token: Optional[str]) -> Dict[str, str]:
    token = (token or "").strip()
    return {"Authorization": "Bearer " + token} if token else {}


def _auth_headers(cfg: Dict[str, Any]) -> Dict[str, str]:
    return _bearer(cfg.get("token"))


def reply_token(cfg: Dict[str, Any]) -> str:
    """回传按钮使用的 token。

    可把 reply_token 设成「只能写回传 topic」的专用 token，这样授权请求的通知里
    不会出现主 token；留空则与主 token 相同（单用户时足够）。
    """
    return (cfg.get("reply_token") or "").strip() or (cfg.get("token") or "").strip()


def reply_topic(cfg: Dict[str, Any]) -> str:
    """手机按钮回传用的 topic；手机和 Windows 都不订阅它。"""
    return (cfg.get("topic") or "").strip() + REPLY_SUFFIX


def progress_topic(cfg: Dict[str, Any]) -> str:
    """进度推送用的 topic；可由 progress.topic 覆盖。"""
    custom = (section(cfg, "progress").get("topic") or "").strip()
    return custom or (cfg.get("topic") or "").strip() + PROGRESS_SUFFIX


def server_url(cfg: Dict[str, Any]) -> str:
    """钩子自己访问 ntfy 用的根地址（通常是服务器本机地址）。"""
    return (cfg.get("url") or DEFAULT_URL).strip().rstrip("/")


def public_url(cfg: Dict[str, Any]) -> str:
    """手机可达的 ntfy 根地址（不带末尾斜杠）；未配置时退回 server_url。"""
    custom = (cfg.get("public_url") or "").strip().rstrip("/")
    return custom or server_url(cfg)


def _request(
    cfg: Dict[str, Any],
    url: str,
    payload: Optional[Dict[str, Any]],
    method: str,
    timeout: float,
    token: Optional[str] = None,
) -> Tuple[bool, bytes]:
    """发一次请求；成功返回 (True, 响应体)，失败只记日志并返回 (False, b"")。

    token 为 None 时用配置里的主 token。
    """
    headers = _auth_headers(cfg) if token is None else _bearer(token)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, method=method)
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, resp.read()
    except Exception as e:
        log("ntfy request failed: %r" % e)
        return False, b""


def publish(
    cfg: Dict[str, Any],
    title: str,
    tags: str,
    priority: str,
    body: str,
    actions: Optional[List[Dict[str, Any]]] = None,
    topic: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
    phone: bool = False,
) -> bool:
    """用 ntfy JSON 发布接口 POST 到服务器根路径。

    用 JSON 而非 header 方式：标题/正文/标签含 UTF-8，header 方式会 latin-1 报错。
    POST 到根路径、topic 放在 body（POST /<topic> 会把 body 当纯文本）。
    默认走本机地址、用主 token；phone=True 时完全按手机按钮的方式发送
    （走 public_url、用回传 token），供自检使用。
    """
    name = (topic or cfg.get("topic") or "").strip()
    if not name:
        log("no topic configured; skip")
        return False
    payload: Dict[str, Any] = {
        "topic": name,
        "title": title,
        "message": body,
        "tags": [t for t in (tags or "").split(",") if t],
        "priority": prio_num(priority),
    }
    if actions:
        payload["actions"] = list(actions)
    if extra:
        payload.update(extra)
    base = public_url(cfg) if phone else server_url(cfg)
    token = reply_token(cfg) if phone else None
    ok, _ = _request(cfg, base + "/", payload, "POST", TIMEOUT, token)
    return ok


def http_action(
    label: str, url: str, body: str, headers: Dict[str, str]
) -> Dict[str, Any]:
    """一个 ntfy http 按钮：点击即发 POST；请求成功后清除这条通知。"""
    return {
        "action": "http",
        "label": label,
        "url": url,
        "method": "POST",
        "headers": dict(headers),
        "body": body,
        "clear": True,
    }


def reply_actions(cfg: Dict[str, Any], req_id: str) -> List[Dict[str, Any]]:
    """三个回传按钮。ntfy App 不会自动附带凭据，所以回传 token 显式放在 headers 里。"""
    headers = {"Content-Type": "application/json; charset=utf-8"}
    headers.update(_bearer(reply_token(cfg)))
    endpoint = public_url(cfg) + "/"
    actions = []
    for label, verb in REPLY_VERBS:
        body = {
            "topic": reply_topic(cfg),
            "message": "%s %s" % (verb, req_id),
            "priority": 1,
            "tags": ["reply", verb],
        }
        actions.append(
            http_action(label, endpoint, json.dumps(body, ensure_ascii=False), headers)
        )
    return actions


def poll_once(
    cfg: Dict[str, Any], topic: str, since: int, timeout: float = TIMEOUT
) -> Tuple[int, List[Dict[str, Any]], bool]:
    """读一次 topic 缓存，返回 (新游标, 消息列表, 是否成功)。

    游标只用服务端给的消息时间推进（最大时间减 1 秒），不依赖本机时钟；
    减 1 秒是为了不漏掉同一秒内后到的消息，重放的旧消息由调用方按 req_id 过滤。
    """
    query = urllib.parse.urlencode({"poll": "1", "since": int(since)})
    url = "%s/%s/json?%s" % (server_url(cfg), urllib.parse.quote(topic, safe=""), query)
    ok, raw = _request(cfg, url, None, "GET", timeout)
    if not ok:
        return since, [], False
    messages = []
    for line in raw.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict) and item.get("event") == "message":
            messages.append(item)
    cursor = since
    times = [int(m.get("time") or 0) for m in messages]
    if times:
        cursor = max(since, max(times) - 1)
    return cursor, messages, True
