# -*- coding: utf-8 -*-
"""pytest 公共夹具：隔离的配置目录 + 内存版假 ntfy 服务器。

FakeNtfy 只实现本项目用到的两个接口：
  POST /                                ntfy JSON 发布（记录请求体与请求头，返回 id/time）
  GET /<topic>/json?poll=1&since=<unix秒>  回放该 topic 中 time > since 的消息

``since`` 故意按「严格大于」实现，用来验证被测代码的游标不会漏掉同一秒内的消息。
"""

import io
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

TOKEN = "tk-test"
MAIN_TOPIC = "t-main"


class FakeNtfy:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.posts = []  # [(topic, payload, headers)]
        self.messages = {}  # topic -> [message]
        self.now = None  # None = 真实时间；测试可固定为某个 unix 秒
        self.fail_publish = False
        self.denied_topics = set()  # 模拟 ACL 未授权：对这些 topic 返回 403
        self.close_after_next_post = False  # 下一次发布记录完后立刻宕机
        self._seq = 0
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return "http://127.0.0.1:%d" % self._server.server_address[1]

    def _time(self) -> int:
        return int(self.now if self.now is not None else time.time())

    def _make_handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _reply(self, status: int, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if outer.fail_publish:
                    self._reply(503, b"{}")
                    return
                payload = json.loads(raw.decode("utf-8"))
                if payload["topic"] in outer.denied_topics:
                    self._reply(403, b"{}")
                    return
                with outer.lock:
                    outer._seq += 1
                    msg = dict(payload)
                    msg.update(
                        id="id%d" % outer._seq,
                        time=outer._time(),
                        event="message",
                        topic=payload["topic"],
                    )
                    # 与真实 ntfy 2.27 一致：JSON 发布体里只要带了 cache 字段
                    # （哪怕写的是时长），消息就不进缓存，之后按 since 轮询读不到。
                    if "cache" not in payload:
                        outer.messages.setdefault(payload["topic"], []).append(msg)
                    outer.posts.append(
                        (payload["topic"], payload, dict(self.headers.items()))
                    )
                    body = {
                        "id": msg["id"],
                        "time": msg["time"],
                        "event": "message",
                        "topic": msg["topic"],
                    }
                self._reply(200, json.dumps(body).encode("utf-8"))
                if outer.close_after_next_post:
                    self.server.shutdown()  # serve_forever 退出……
                    self.server.server_close()  # ……并关掉监听端口，之后的连接被拒绝

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                parts = [p for p in parsed.path.split("/") if p]
                query = urllib.parse.parse_qs(parsed.query)
                if len(parts) != 2 or parts[1] != "json" or "poll" not in query:
                    self._reply(404, b"{}")
                    return
                if parts[0] in outer.denied_topics:
                    self._reply(403, b"{}")
                    return
                try:
                    since = int(query.get("since", ["0"])[0])
                except ValueError:
                    since = 0
                with outer.lock:
                    msgs = [
                        dict(m)
                        for m in outer.messages.get(parts[0], [])
                        if m["time"] > since
                    ]
                self._reply(
                    200, "".join(json.dumps(m) + "\n" for m in msgs).encode("utf-8")
                )

        return Handler

    # ---- 测试辅助 ----
    def payloads(self, topic: str) -> list:
        """按发布顺序返回发到某个 topic 的请求体。"""
        with self.lock:
            return [dict(p) for (t, p, _) in self.posts if t == topic]

    def last_headers(self) -> dict:
        with self.lock:
            return dict(self.posts[-1][2]) if self.posts else {}

    def add_message(self, topic: str, **fields) -> None:
        """直接往 topic 里放一条消息，相当于手机按钮已经发出了回传。"""
        with self.lock:
            self._seq += 1
            msg = dict(fields)
            msg.update(
                id="id%d" % self._seq, time=self._time(), event="message", topic=topic
            )
            self.messages.setdefault(topic, []).append(msg)

    def reply_later(self, topic: str, message: str, delay: float) -> None:
        """延时注入一条回传，模拟人在手机上点按钮。"""
        threading.Timer(
            delay, self.add_message, args=(topic,), kwargs={"message": message}
        ).start()

    def close(self) -> None:
        """关掉服务器，模拟 ntfy 宕机。"""
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def fake_ntfy():
    server = FakeNtfy()
    yield server
    try:
        server.close()
    except Exception:
        pass


@pytest.fixture
def home(tmp_path, monkeypatch):
    """把所有落盘位置指到临时目录：events.log / compact 标记 / presence / state。"""
    root = tmp_path / "home"
    monkeypatch.setenv("CLAUDE_NTFY_HOME", str(root))
    for var in (
        "CLAUDE_NTFY_URL",
        "CLAUDE_NTFY_TOPIC",
        "CLAUDE_NTFY_TOKEN",
        "CLAUDE_NTFY_CONFIG",
    ):
        monkeypatch.delenv(var, raising=False)
    return root


def write_config(home, **overrides) -> None:
    """在隔离目录里写一份最小 config.json（url 指向假服务器）。"""
    cfg = {"url": overrides.pop("url"), "topic": MAIN_TOPIC, "token": TOKEN}
    cfg.update(overrides)
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps(cfg, ensure_ascii=False), encoding="utf-8"
    )


@pytest.fixture
def cfg(fake_ntfy, home):
    from claude_notify import config

    write_config(home, url=fake_ntfy.url)
    return config.load_config()


@pytest.fixture
def run():
    """以钩子方式处理一条事件，返回写到 stdout 的内容。"""

    def _run(data=None, raw=None) -> str:
        from claude_notify import hook

        out = io.StringIO()
        hook.handle(json.dumps(data) if raw is None else raw, out)
        return out.getvalue()

    return _run
