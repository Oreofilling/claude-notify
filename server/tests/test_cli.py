# -*- coding: utf-8 -*-
"""cli：mode / selftest / remote-test。"""

import time

from claude_notify import cli, config, remote
from conftest import write_config


def test_mode_without_argument_prints_current_mode(cfg, capsys):
    assert cli.main(["mode"]) == 0
    assert "auto" in capsys.readouterr().out


def test_mode_with_argument_is_persisted(cfg, capsys):
    assert cli.main(["mode", "always"]) == 0
    assert config.read_config()["remote"]["mode"] == "always"
    assert cli.main(["mode"]) == 0
    assert "always" in capsys.readouterr().out


def test_mode_rejects_unknown_values(cfg, capsys):
    assert cli.main(["mode", "yolo"]) == 2
    assert config.read_config().get("remote", {}).get("mode", "auto") == "auto"


def test_usage_is_printed_for_missing_or_unknown_command(capsys):
    assert cli.main([]) == 2
    assert cli.main(["nope"]) == 2
    assert "selftest" in capsys.readouterr().err


# ---------------------------------------------------------------- selftest
def test_selftest_reports_every_channel_ok(fake_ntfy, cfg, capsys):
    assert cli.main(["selftest"]) == 0
    out = capsys.readouterr().out
    assert "❌" not in out
    assert "主 topic" in out and "回传" in out and "t-main-reply" in out
    assert any(
        m.get("message", "").startswith("selftest-")
        for m in fake_ntfy.messages["t-main-reply"]
    )


def test_selftest_warns_when_buttons_carry_the_main_token(fake_ntfy, cfg, capsys):
    assert cli.main(["selftest"]) == 0
    assert "⚠️" in capsys.readouterr().out


def test_selftest_is_quiet_about_tokens_with_a_dedicated_reply_token(
    fake_ntfy, home, capsys
):
    write_config(home, url=fake_ntfy.url, reply_token="tk_reply")
    assert cli.main(["selftest"]) == 0
    assert "⚠️" not in capsys.readouterr().out


def test_selftest_explains_the_fix_when_the_reply_topic_is_not_writable(
    fake_ntfy, home, capsys
):
    write_config(home, url=fake_ntfy.url)
    fake_ntfy.denied_topics.add("t-main-reply")
    assert cli.main(["selftest"]) == 1
    out = capsys.readouterr().out
    assert "❌" in out and "ntfy access" in out and "t-main-reply" in out


def test_selftest_checks_the_progress_topic_only_when_enabled(fake_ntfy, home, capsys):
    write_config(home, url=fake_ntfy.url, progress={"enabled": True})
    fake_ntfy.denied_topics.add("t-main-progress")
    assert cli.main(["selftest"]) == 1
    assert "t-main-progress" in capsys.readouterr().out


def test_selftest_reports_an_unreachable_server(home, capsys):
    write_config(home, url="http://127.0.0.1:9")
    assert cli.main(["selftest"]) == 1
    assert "❌" in capsys.readouterr().out


# ---------------------------------------------------------------- remote-test
def test_remote_test_waits_for_the_phone_and_reports_allow(
    fake_ntfy, cfg, capsys, monkeypatch
):
    monkeypatch.setattr(remote, "POLL_INTERVAL", 0.02)
    monkeypatch.setattr(remote, "new_request_id", lambda: "id7777")
    fake_ntfy.reply_later("t-main-reply", "allow id7777", 0.1)
    assert cli.main(["remote-test", "5"]) == 0
    assert "允许" in capsys.readouterr().out
    request, confirmation = fake_ntfy.payloads("t-main")
    assert request["title"] == "🧪 远程授权测试"
    assert confirmation["title"] == "已远程允许"


def test_remote_test_times_out(fake_ntfy, cfg, capsys, monkeypatch):
    monkeypatch.setattr(remote, "POLL_INTERVAL", 0.02)
    started = time.monotonic()
    assert cli.main(["remote-test", "1"]) == 1
    assert time.monotonic() - started < 5
    assert "未在" in capsys.readouterr().out


def test_remote_test_reports_a_lost_reply_channel(fake_ntfy, cfg, capsys, monkeypatch):
    monkeypatch.setattr(remote, "POLL_INTERVAL", 0.02)
    monkeypatch.setattr(remote, "MAX_POLL_FAILURES", 2)
    fake_ntfy.close_after_next_post = True
    assert cli.main(["remote-test", "30"]) == 1
    assert "失联" in capsys.readouterr().out


def test_remote_test_rejects_a_bad_duration(cfg):
    assert cli.main(["remote-test", "soon"]) == 2
