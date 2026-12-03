# -*- coding: utf-8 -*-
"""config：默认值深合并、环境变量回退、原子写入、安装时的保留式写入。"""

import json
import os
import stat

from claude_notify import config


def test_load_config_deep_merges_defaults_and_keeps_unknown_keys(home):
    config.write_config(
        {"topic": "t", "project_labels": {"/a": "A"}, "remote": {"wait_seconds": 60}},
        str(home / "config.json"),
    )
    cfg = config.load_config()
    assert cfg["topic"] == "t" and cfg["project_labels"] == {"/a": "A"}
    assert cfg["url"] == config.DEFAULT_URL and cfg["token"] == ""
    assert cfg["remote"]["wait_seconds"] == 60 and cfg["remote"]["mode"] == "auto"
    assert cfg["progress"]["enabled"] is False


def test_deep_merge_does_not_mutate_inputs():
    base = {"a": {"x": 1}, "b": 1}
    override = {"a": {"y": 2}, "b": 2}
    out = config.deep_merge(base, override)
    assert out == {"a": {"x": 1, "y": 2}, "b": 2}
    assert base == {"a": {"x": 1}, "b": 1} and override == {"a": {"y": 2}, "b": 2}
    assert config.deep_merge(base, None) == base


def test_section_tolerates_missing_or_wrong_type():
    assert config.section({}, "remote") == {}
    assert config.section({"remote": "oops"}, "remote") == {}
    assert config.section(None, "remote") == {}
    assert config.section({"remote": {"mode": "off"}}, "remote") == {"mode": "off"}


def test_load_config_falls_back_to_env_when_file_is_missing(home, monkeypatch):
    monkeypatch.setenv("CLAUDE_NTFY_URL", "http://ntfy.local")
    monkeypatch.setenv("CLAUDE_NTFY_TOPIC", "env-topic")
    cfg = config.load_config()
    assert (cfg["url"], cfg["topic"], cfg["token"]) == (
        "http://ntfy.local",
        "env-topic",
        "",
    )


def test_load_config_falls_back_to_env_when_file_is_broken(home, monkeypatch):
    home.mkdir()
    (home / "config.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_NTFY_TOPIC", "env-topic")
    assert config.load_config()["topic"] == "env-topic"


def test_write_config_is_atomic_and_private(home):
    target = str(home / "config.json")
    config.write_config({"topic": "t", "token": "secret"}, target)
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
    saved = json.loads(open(target, encoding="utf-8").read())
    assert saved == {"topic": "t", "token": "secret"}
    assert [p.name for p in home.iterdir()] == ["config.json"]


def test_set_mode_roundtrip_preserves_other_keys(home):
    config.write_config(
        {"topic": "t", "project_labels": {"/a": "A"}}, str(home / "config.json")
    )
    cfg = config.set_mode("always")
    assert cfg["remote"]["mode"] == "always" and cfg["project_labels"] == {"/a": "A"}
    assert config.read_config()["remote"] == {"mode": "always"}


def test_ensure_installed_config_keeps_existing_values_and_adds_missing(home):
    target = str(home / "config.json")
    config.write_config(
        {
            "url": "http://127.0.0.1:8090",
            "token": "tk_x",
            "project_labels": {"/a": "A"},
        },
        target,
    )
    cfg = config.ensure_installed_config("topic-new", target)
    # 已有 url / token / 自定义键全部保留，只补上缺失的 topic
    assert cfg["url"] == "http://127.0.0.1:8090" and cfg["token"] == "tk_x"
    assert cfg["topic"] == "topic-new" and cfg["project_labels"] == {"/a": "A"}
    assert config.ensure_installed_config("topic-other", target)["topic"] == "topic-new"
    assert os.stat(target).st_mode & 0o777 == 0o600


def test_ensure_installed_config_creates_file_from_scratch(home):
    cfg = config.ensure_installed_config("fresh-topic")
    assert (cfg["url"], cfg["topic"], cfg["token"]) == (
        config.DEFAULT_URL,
        "fresh-topic",
        "",
    )


def test_ensure_installed_config_replaces_an_emptied_topic(home):
    target = str(home / "config.json")
    config.write_config({"topic": "", "url": "http://127.0.0.1:8090"}, target)
    cfg = config.ensure_installed_config("fresh-topic", target)
    assert cfg["topic"] == "fresh-topic"
    assert cfg["url"] == "http://127.0.0.1:8090"


def test_set_mode_without_a_config_file_does_not_copy_env_values(home, monkeypatch):
    monkeypatch.setenv("CLAUDE_NTFY_TOPIC", "env-topic")
    monkeypatch.setenv("CLAUDE_NTFY_TOKEN", "env-token")
    config.set_mode("off")
    assert config.read_config() == {"remote": {"mode": "off"}}


def test_an_intentionally_empty_config_file_does_not_fall_back_to_env(
    home, monkeypatch
):
    home.mkdir()
    (home / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_NTFY_TOPIC", "env-topic")
    assert config.read_config() == {}
