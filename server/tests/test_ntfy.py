# -*- coding: utf-8 -*-
"""ntfy 客户端：JSON 发布、回传按钮、轮询游标。"""

import json
import time

from claude_notify import config, ntfy
from conftest import write_config


def test_publish_posts_json_to_root_with_bearer_token(fake_ntfy, cfg):
    ok = ntfy.publish(cfg, "标题", "✅,stop", "default", "正文")
    assert ok is True
    topic, payload, headers = fake_ntfy.posts[0]
    assert topic == "t-main"
    assert payload["title"] == "标题" and payload["message"] == "正文"
    assert payload["tags"] == ["✅", "stop"] and payload["priority"] == 3
    assert headers["Authorization"] == "Bearer tk-test"
    assert headers["Content-Type"] == "application/json; charset=utf-8"


def test_publish_priority_mapping(fake_ntfy, cfg):
    assert ntfy.publish(cfg, "t", "", "urgent", "b") is True
    assert fake_ntfy.posts[0][1]["priority"] == 5
    assert (
        ntfy.prio_num("min"),
        ntfy.prio_num("low"),
        ntfy.prio_num("default"),
        ntfy.prio_num("high"),
        ntfy.prio_num("urgent"),
        ntfy.prio_num("nope"),
    ) == (1, 2, 3, 4, 5, 3)


def test_publish_without_token_sends_no_auth_header(fake_ntfy, home):
    write_config(home, url=fake_ntfy.url, token="")
    assert ntfy.publish(config.load_config(), "t", "", "default", "b") is True
    assert "Authorization" not in fake_ntfy.last_headers()


def test_publish_can_target_another_topic_and_carry_actions(fake_ntfy, cfg):
    actions = [{"action": "view", "label": "x", "url": "https://example.com/"}]
    ok = ntfy.publish(cfg, "t", "", "default", "b", topic="t-other", actions=actions)
    assert ok is True
    topic, payload, _ = fake_ntfy.posts[0]
    assert topic == "t-other" and payload["actions"] == actions


def test_publish_without_topic_is_skipped(fake_ntfy, home):
    write_config(home, url=fake_ntfy.url, topic="")
    assert ntfy.publish(config.load_config(), "t", "", "default", "b") is False
    assert fake_ntfy.posts == []


def test_publish_returns_false_promptly_when_server_is_down(home):
    write_config(home, url="http://127.0.0.1:9")  # discard 端口，本机无人监听
    started = time.monotonic()
    assert ntfy.publish(config.load_config(), "t", "", "default", "b") is False
    assert time.monotonic() - started < 5


def test_reply_actions_build_three_authenticated_http_buttons(fake_ntfy, cfg):
    actions = ntfy.reply_actions(cfg, "abc123")
    assert [a["label"] for a in actions] == ["✅ 允许", "❌ 拒绝", "💻 在终端处理"]
    for action, verb in zip(actions, ("allow", "deny", "defer")):
        assert action["action"] == "http"
        assert action["method"] == "POST"
        assert action["clear"] is True
        assert action["url"] == fake_ntfy.url + "/"
        assert action["headers"]["Authorization"] == "Bearer tk-test"
        body = json.loads(action["body"])
        assert body["topic"] == "t-main-reply"
        assert body["message"] == "%s abc123" % verb


def test_reply_actions_use_public_url_when_set(fake_ntfy, home):
    write_config(home, url=fake_ntfy.url, public_url="https://ntfy.example.com/")
    actions = ntfy.reply_actions(config.load_config(), "x")
    assert actions[0]["url"] == "https://ntfy.example.com/"


def test_reply_topic_and_progress_topic_derive_from_main_topic(cfg):
    assert ntfy.reply_topic(cfg) == "t-main-reply"
    assert ntfy.progress_topic(cfg) == "t-main-progress"


def test_reply_buttons_never_set_the_cache_field(cfg):
    """ntfy 2.27 实测：JSON 发布体里带 cache 字段，消息就不进缓存，轮询读不到。

    回传必须留在缓存里钩子才能读到，所以按钮的请求体里不能出现 cache。
    """
    for action in ntfy.reply_actions(cfg, "abc123"):
        assert "cache" not in json.loads(action["body"])


def test_poll_once_returns_messages_and_advances_cursor_from_server_time(
    fake_ntfy, cfg
):
    fake_ntfy.now = 1000
    fake_ntfy.add_message("t-main-reply", message="deny other")
    fake_ntfy.now = 1002
    fake_ntfy.add_message("t-main-reply", message="allow mine")
    cursor, messages, ok = ntfy.poll_once(cfg, "t-main-reply", 900)
    assert ok is True
    assert [m["message"] for m in messages] == ["deny other", "allow mine"]
    # 游标取服务端时间减 1 秒：同一秒内后到的消息不会被漏掉
    assert cursor == 1001
    cursor, messages, _ = ntfy.poll_once(cfg, "t-main-reply", cursor)
    assert cursor == 1001 and [m["message"] for m in messages] == ["allow mine"]


def test_poll_once_same_second_messages_are_not_skipped(fake_ntfy, cfg):
    fake_ntfy.now = 1000
    fake_ntfy.add_message("t-main-reply", message="allow first")
    cursor, messages, _ = ntfy.poll_once(cfg, "t-main-reply", 900)
    assert len(messages) == 1
    fake_ntfy.add_message("t-main-reply", message="allow second")
    _, messages, _ = ntfy.poll_once(cfg, "t-main-reply", cursor)
    # 第一条被重放无害：调用方按 req_id 过滤
    assert [m["message"] for m in messages] == ["allow first", "allow second"]


def test_poll_once_keeps_cursor_when_nothing_new(fake_ntfy, cfg):
    assert ntfy.poll_once(cfg, "t-main-reply", 500) == (500, [], True)


def test_poll_once_reports_failure_when_server_is_down(fake_ntfy, cfg):
    fake_ntfy.close()
    assert ntfy.poll_once(cfg, "t-main-reply", 5, timeout=2) == (5, [], False)


def test_reply_actions_use_a_dedicated_reply_token_when_set(fake_ntfy, home):
    write_config(home, url=fake_ntfy.url, reply_token="tk_reply")
    actions = ntfy.reply_actions(config.load_config(), "x")
    assert {a["headers"]["Authorization"] for a in actions} == {"Bearer tk_reply"}


def test_reply_actions_fall_back_to_the_main_token(cfg):
    actions = ntfy.reply_actions(cfg, "x")
    assert {a["headers"]["Authorization"] for a in actions} == {"Bearer tk-test"}


def test_publish_as_the_phone_uses_public_url_and_reply_token(fake_ntfy, home):
    write_config(
        home, url=fake_ntfy.url, public_url=fake_ntfy.url, reply_token="tk_reply"
    )
    ok = ntfy.publish(
        config.load_config(), "", "", "min", "probe", topic="t-main-reply", phone=True
    )
    assert ok is True
    assert fake_ntfy.last_headers()["Authorization"] == "Bearer tk_reply"
    # 平时的发布仍然用主 token
    ntfy.publish(config.load_config(), "t", "", "default", "b")
    assert fake_ntfy.last_headers()["Authorization"] == "Bearer tk-test"
