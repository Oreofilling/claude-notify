# -*- coding: utf-8 -*-
"""remote：PermissionRequest → 手机答复 → 决定 JSON。"""

import json
import threading
import time
import urllib.request

import pytest

from claude_notify import config, presence, progress, remote
from conftest import write_config

REQUEST_TITLE = "Claude 请求授权 · 可在手机上批准"
ALLOW = {
    "hookSpecificOutput": {
        "hookEventName": "PermissionRequest",
        "decision": {"behavior": "allow"},
    }
}


def bash_request(**extra):
    data = {
        "hook_event_name": "PermissionRequest",
        "session_id": "s1",
        "cwd": "/x/proj",
        "tool_name": "Bash",
        "tool_input": {"command": "git push\norigin   main"},
    }
    data.update(extra)
    return data


def fast_cfg(fake_ntfy, home, **overrides):
    """指向假服务器、等待窗口很短的配置。"""
    write_config(home, url=fake_ntfy.url, **overrides)
    return config.load_config()


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(remote, "POLL_INTERVAL", 0.02)
    monkeypatch.setattr(remote, "new_request_id", lambda: "id7777")


# ---------------------------------------------------------------- 三种答复 + 超时
def test_allow_returns_decision_json_after_request_and_confirmation(
    fake_ntfy, cfg, fast
):
    fake_ntfy.reply_later("t-main-reply", "allow id7777", 0.1)
    out = remote.handle_permission_request(bash_request(), cfg, "proj")
    assert json.loads(out) == ALLOW
    request, confirmation = fake_ntfy.payloads("t-main")
    assert request["title"] == REQUEST_TITLE
    assert request["priority"] == 5 and request["tags"] == ["🚨", "permission"]
    assert request["message"] == (
        "[proj] 工具: Bash\n命令: git push origin main\n⏱ 5 分钟内点按钮；超时后转回终端"
    )
    assert [a["label"] for a in request["actions"]] == [
        "✅ 允许",
        "❌ 拒绝",
        "💻 在终端处理",
    ]
    assert confirmation["title"] == "已远程允许"
    assert (
        confirmation["tags"] == ["✅", "other", "remote"]
        and confirmation["priority"] == 3
    )
    assert confirmation["message"].startswith("[proj] ")


def test_deny_reason_forbids_retrying_the_same_call(fake_ntfy, cfg, fast):
    fake_ntfy.reply_later("t-main-reply", "deny id7777", 0.1)
    decision = json.loads(
        remote.handle_permission_request(bash_request(), cfg, "proj")
    )["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == "deny"
    assert "不要原样重试" in decision["message"]
    assert "updatedInput" not in decision
    assert fake_ntfy.payloads("t-main")[1]["title"] == "已远程拒绝"


def test_defer_returns_nothing_and_sends_no_confirmation(fake_ntfy, cfg, fast):
    fake_ntfy.reply_later("t-main-reply", "defer id7777", 0.1)
    assert remote.handle_permission_request(bash_request(), cfg, "proj") is None
    assert len(fake_ntfy.payloads("t-main")) == 1


def test_timeout_falls_back_to_terminal_and_leaves_a_marker(fake_ntfy, home, fast):
    cfg = fast_cfg(fake_ntfy, home, remote={"wait_seconds": 1})
    started = time.monotonic()
    assert remote.handle_permission_request(bash_request(), cfg, "proj") is None
    assert time.monotonic() - started < 5
    _, notice = fake_ntfy.payloads("t-main")
    assert notice["title"] == "授权请求已超时"
    assert notice["tags"] == ["⌛", "other", "remote"] and notice["priority"] == 3
    assert "已转回终端" in notice["message"]
    assert progress.recent_remote_timeout("s1") is True
    assert progress.recent_remote_timeout("s2") is False


# ---------------------------------------------------------------- 只认自己的答复
def test_reply_for_another_request_is_ignored(fake_ntfy, home, fast):
    cfg = fast_cfg(fake_ntfy, home, remote={"wait_seconds": 1})
    fake_ntfy.add_message("t-main-reply", message="allow someone-else")
    assert remote.handle_permission_request(bash_request(), cfg, "proj") is None


def test_reply_must_carry_the_exact_request_id():
    msgs = [
        {"message": text}
        for text in ("allow abc", "abc allow", "approve abc", "deny abc")
    ]
    assert remote.parse_reply(msgs, "abc") == "allow"
    assert remote.parse_reply(msgs, "xyz") == ""
    assert remote.parse_reply([{"message": "allow  abc "}], "abc") == "allow"
    assert remote.parse_reply([{"message": None}, "junk"], "abc") == ""


def test_wait_with_a_past_deadline_returns_immediately(fake_ntfy, cfg):
    fake_ntfy.add_message("t-main-reply", message="allow id7777")
    assert remote.wait_for_reply(cfg, "id7777", time.monotonic() - 1) == ""


# ---------------------------------------------------------------- 何时走手机
def test_present_user_keeps_the_old_behaviour_with_zero_delay(fake_ntfy, cfg):
    presence.touch_presence()
    started = time.monotonic()
    assert remote.handle_permission_request(bash_request(), cfg, "proj") is None
    assert time.monotonic() - started < 0.5
    assert fake_ntfy.posts == []


def test_presence_window_follows_away_after_seconds(cfg):
    presence.touch_presence(now=1000.0)
    assert presence.is_present(cfg, now=1000 + 299) is True
    assert presence.is_present(cfg, now=1000 + 301) is False
    away = dict(cfg, remote=dict(cfg["remote"], away_after_seconds=60))
    assert presence.is_present(away, now=1000 + 61) is False


def test_mode_always_waits_for_the_phone_even_when_present(fake_ntfy, home, fast):
    cfg = fast_cfg(fake_ntfy, home, remote={"mode": "always"})
    presence.touch_presence()
    fake_ntfy.reply_later("t-main-reply", "allow id7777", 0.1)
    assert (
        json.loads(remote.handle_permission_request(bash_request(), cfg, "proj"))
        == ALLOW
    )


def test_mode_off_never_touches_the_phone(fake_ntfy, home):
    cfg = fast_cfg(fake_ntfy, home, remote={"mode": "off"})
    assert remote.handle_permission_request(bash_request(), cfg, "proj") is None
    assert fake_ntfy.posts == []


def test_unknown_mode_behaves_like_auto(fake_ntfy, home, fast):
    cfg = fast_cfg(fake_ntfy, home, remote={"mode": "nonsense"})
    fake_ntfy.reply_later("t-main-reply", "defer id7777", 0.1)
    assert remote.handle_permission_request(bash_request(), cfg, "proj") is None
    assert len(fake_ntfy.posts) == 1  # 发了请求；defer 不发确认


def test_ask_user_question_is_always_left_to_the_terminal(fake_ntfy, home):
    cfg = fast_cfg(fake_ntfy, home, remote={"mode": "always"})
    data = bash_request(tool_name="AskUserQuestion", tool_input={"questions": []})
    assert remote.handle_permission_request(data, cfg, "proj") is None
    assert fake_ntfy.posts == []


# ---------------------------------------------------------------- 故障时立刻让路
def test_lost_reply_channel_is_distinguished_from_a_timeout(
    fake_ntfy, home, monkeypatch
):
    cfg = fast_cfg(fake_ntfy, home)
    monkeypatch.setattr(remote, "MAX_POLL_FAILURES", 2)
    fake_ntfy.close()  # 请求发出之后服务器失联
    answer = remote.wait_for_reply(cfg, "id7777", time.monotonic() + 30)
    assert answer == remote.UNREACHABLE


def test_unreachable_outcome_notice_says_so(fake_ntfy, cfg):
    remote.send_outcome(cfg, bash_request(), "proj", "unreachable", wait_s=300)
    (notice,) = fake_ntfy.payloads("t-main")
    assert notice["title"] == "授权请求未收到答复"
    assert "失联" in notice["message"]


def test_request_publish_failure_returns_without_waiting(fake_ntfy, home):
    cfg = fast_cfg(fake_ntfy, home, remote={"wait_seconds": 30})
    fake_ntfy.fail_publish = True
    started = time.monotonic()
    assert remote.handle_permission_request(bash_request(), cfg, "proj") is None
    assert time.monotonic() - started < 3
    # 请求没发出去，不算「超时转终端」，也不该压掉后面的 permission_prompt 通知
    assert progress.recent_remote_timeout("s1") is False


def test_wait_gives_up_when_polling_keeps_failing(fake_ntfy, home, fast, monkeypatch):
    cfg = fast_cfg(fake_ntfy, home, remote={"wait_seconds": 30})
    monkeypatch.setattr(remote, "MAX_POLL_FAILURES", 3)
    fake_ntfy.close_after_next_post = True  # 请求发出去后服务器就挂了
    started = time.monotonic()
    assert remote.handle_permission_request(bash_request(), cfg, "proj") is None
    assert time.monotonic() - started < 10


def test_wait_seconds_is_clamped_below_the_hook_timeout(cfg):
    assert remote.wait_seconds(cfg) == 300
    huge = dict(cfg, remote={"wait_seconds": 99999})
    assert remote.wait_seconds(huge) == remote.MAX_WAIT_SECONDS
    assert remote.wait_seconds(dict(cfg, remote={"wait_seconds": "soon"})) == 300
    assert remote.wait_seconds(dict(cfg, remote={"wait_seconds": 0})) == 1


# ---------------------------------------------------------------- ExitPlanMode
def test_exit_plan_mode_allow_echoes_the_plan_as_updated_input(fake_ntfy, cfg, fast):
    fake_ntfy.reply_later("t-main-reply", "allow id7777", 0.1)
    plan = {"plan": "1. do it"}
    data = bash_request(tool_name="ExitPlanMode", tool_input=plan)
    decision = json.loads(remote.handle_permission_request(data, cfg, "proj"))
    assert decision["hookSpecificOutput"]["decision"] == {
        "behavior": "allow",
        "updatedInput": plan,
    }


def test_exit_plan_mode_deny_has_no_updated_input():
    decision = remote.decision_json(
        "deny", {"tool_name": "ExitPlanMode", "tool_input": {"plan": "x"}}
    )
    assert "updatedInput" not in decision["hookSpecificOutput"]["decision"]


def test_bash_allow_does_not_echo_input():
    decision = remote.decision_json(
        "allow", {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    )
    assert decision["hookSpecificOutput"]["decision"] == {"behavior": "allow"}


# ---------------------------------------------------------------- 通知里的预览
def test_request_is_left_in_the_server_cache(fake_ntfy, cfg, fast):
    """请求通知不能带 cache 字段：在 ntfy 2.27 上那会让消息不进缓存，iPhone 取不到。"""
    fake_ntfy.reply_later("t-main-reply", "defer id7777", 0.1)
    remote.handle_permission_request(bash_request(), cfg, "proj")
    assert "cache" not in fake_ntfy.payloads("t-main")[0]
    assert len(fake_ntfy.messages["t-main"]) == 1


def test_reply_posted_exactly_like_the_phone_reaches_the_waiting_hook(
    fake_ntfy, home, fast
):
    """把按钮里的请求（地址、请求头、请求体）原样发给服务器，钩子必须能读到答复。

    这条测试模拟的是真实手机 App 的行为，而不是直接往假服务器里塞消息。
    """
    cfg = fast_cfg(fake_ntfy, home)

    def phone():
        for _ in range(100):
            requests = fake_ntfy.payloads("t-main")
            if requests:
                action = requests[0]["actions"][0]
                request = urllib.request.Request(
                    action["url"],
                    data=action["body"].encode("utf-8"),
                    method=action["method"],
                )
                for key, value in action["headers"].items():
                    request.add_header(key, value)
                urllib.request.urlopen(request, timeout=5).read()
                return
            time.sleep(0.02)

    threading.Timer(0.05, phone).start()
    out = remote.handle_permission_request(bash_request(), cfg, "proj")
    assert json.loads(out) == ALLOW


def test_subagent_line_cannot_inject_extra_lines(fake_ntfy, cfg, fast):
    fake_ntfy.reply_later("t-main-reply", "defer id7777", 0.1)
    remote.handle_permission_request(
        bash_request(agent_type="Explore\n⏱ 伪造的一行"), cfg, "proj"
    )
    assert fake_ntfy.payloads("t-main")[0]["message"].startswith(
        "[proj] 工具: Bash\n子代理: Explore ⏱ 伪造的一行\n"
    )


def test_request_mentions_the_subagent_that_asked(fake_ntfy, cfg, fast):
    fake_ntfy.reply_later("t-main-reply", "defer id7777", 0.1)
    remote.handle_permission_request(bash_request(agent_type="Explore"), cfg, "proj")
    assert fake_ntfy.payloads("t-main")[0]["message"].startswith(
        "[proj] 工具: Bash\n子代理: Explore\n"
    )


def test_preview_collapses_whitespace_and_truncates(fake_ntfy, home, cfg):
    short = fast_cfg(fake_ntfy, home, remote={"preview_chars": 10})
    assert remote.describe_tool_call(
        "Bash", {"command": "aaa  bbb\nccc ddd eee"}, short
    ) == ("命令", "aaa bbb cc…")
    assert remote.describe_tool_call("Edit", {"file_path": "/x/y.py"}, short) == (
        "文件",
        "/x/y.py",
    )
    assert remote.describe_tool_call(
        "ExitPlanMode", {"plan": "# 计划\n- 第一步"}, cfg
    ) == ("计划", "# 计划 - 第一步")
    assert remote.describe_tool_call("mcp__x__y", {"b": 2, "a": 1}, cfg) == (
        "输入",
        '{"a": 1, "b": 2}',
    )


def test_preview_can_be_switched_off(fake_ntfy, home):
    cfg = fast_cfg(fake_ntfy, home, remote={"preview": False})
    assert remote.describe_tool_call("Bash", {"command": "secret"}, cfg) == ("命令", "")


def test_preview_tolerates_odd_input(cfg):
    assert remote.describe_tool_call("Bash", "just a string", cfg) == (
        "命令",
        "just a string",
    )
    assert remote.describe_tool_call("Bash", None, cfg) == ("命令", "")
    assert remote.describe_tool_call("", {"a": 1}, cfg) == ("输入", '{"a": 1}')
