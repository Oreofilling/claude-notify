# -*- coding: utf-8 -*-
"""merge_hooks：把本钩子幂等合并进 settings.json，不触碰其它钩子。"""

import json
import os

import merge_hooks

HOOK = "/opt/hooks/claude_notify_hook.py"
PY = "/usr/bin/python3"
CMD = "%s %s" % (PY, HOOK)


def foreign_settings():
    return {
        "model": "x",
        "permissions": {"allow": ["Bash(ls)"]},
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash",
                    "hooks": [{"type": "command", "command": "other-a"}],
                }
            ],
            "Stop": [
                {"matcher": "", "hooks": [{"type": "command", "command": "other-b"}]}
            ],
            "PostToolUse": [
                {
                    "matcher": "Write",
                    "hooks": [{"type": "command", "command": "other-c"}],
                }
            ],
        },
    }


def ours(groups):
    """取出某个事件里指向本钩子的条目。"""
    return [h for g in groups for h in g["hooks"] if HOOK in str(h.get("command", ""))]


def test_preserves_foreign_hooks_and_input_is_not_mutated():
    settings = foreign_settings()
    out = merge_hooks.merge_hooks(settings, HOOK, PY)
    assert out["model"] == "x"
    assert out["permissions"] == {"allow": ["Bash(ls)"]}
    assert out["hooks"]["PreToolUse"] == settings["hooks"]["PreToolUse"]
    stop_commands = [h["command"] for g in out["hooks"]["Stop"] for h in g["hooks"]]
    assert stop_commands == ["other-b", CMD]
    assert out["hooks"]["PostToolUse"][0]["hooks"][0]["command"] == "other-c"
    assert len(settings["hooks"]["Stop"]) == 1
    assert "PermissionRequest" not in settings["hooks"]


def test_registers_every_event_the_hook_handles():
    out = merge_hooks.merge_hooks({}, HOOK, PY)
    expected = set(merge_hooks.ASYNC_HOOKS) | set(merge_hooks.SYNC_HOOKS)
    assert set(out["hooks"]) == expected


def test_idempotent_rerun():
    once = merge_hooks.merge_hooks(foreign_settings(), HOOK, PY)
    twice = merge_hooks.merge_hooks(json.loads(json.dumps(once)), HOOK, PY)
    assert once == twice
    for event, groups in twice["hooks"].items():
        if event in merge_hooks.ASYNC_HOOKS or event in merge_hooks.SYNC_HOOKS:
            assert len(ours(groups)) == 1, event


def test_permission_request_group_is_sync_with_timeout_600():
    out = merge_hooks.merge_hooks({}, HOOK, PY)
    (entry,) = ours(out["hooks"]["PermissionRequest"])
    assert "async" not in entry  # async 钩子的输出不参与决策，必须同步
    assert entry["type"] == "command" and entry["timeout"] == 600


def test_progress_hooks_are_async_with_short_timeout():
    out = merge_hooks.merge_hooks({}, HOOK, PY)
    for event in merge_hooks.ASYNC_HOOKS:
        (entry,) = ours(out["hooks"][event])
        assert entry["async"] is True and entry["timeout"] == 10, event


def test_removes_stale_entries_pointing_at_the_hook():
    settings = {
        "hooks": {
            "Stop": [
                {"hooks": [{"type": "command", "command": "python3 %s --old" % HOOK}]},
                {"hooks": [{"type": "command", "command": "other-b"}]},
            ],
            "Notification": [
                {"hooks": [{"type": "command", "command": "python3 %s" % HOOK}]}
            ],
        }
    }
    out = merge_hooks.merge_hooks(settings, HOOK, PY)
    commands = [h["command"] for g in out["hooks"]["Stop"] for h in g["hooks"]]
    assert commands == ["other-b", CMD]
    assert len(out["hooks"]["Notification"]) == 1  # 变空的旧组被丢弃


def test_hooks_section_missing_or_malformed_is_replaced():
    assert "hooks" in merge_hooks.merge_hooks({"model": "x"}, HOOK, PY)
    out = merge_hooks.merge_hooks({"hooks": ["not", "a", "dict"]}, HOOK, PY)
    assert isinstance(out["hooks"], dict) and "Stop" in out["hooks"]


def test_load_settings_backs_up_a_broken_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{broken", encoding="utf-8")
    data, backup = merge_hooks.load_settings(str(path))
    assert data == {} and backup == str(path) + ".bak"
    assert open(backup, encoding="utf-8").read() == "{broken"
    assert not path.exists()


def test_load_settings_returns_existing_dict(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"a": 1}), encoding="utf-8")
    assert merge_hooks.load_settings(str(path)) == ({"a": 1}, None)
    assert merge_hooks.load_settings(str(tmp_path / "missing.json")) == ({}, None)


def test_save_settings_writes_json_and_keeps_file_mode(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{}", encoding="utf-8")
    os.chmod(str(path), 0o600)
    merge_hooks.save_settings({"hooks": {"Stop": []}}, str(path))
    assert json.loads(path.read_text(encoding="utf-8")) == {"hooks": {"Stop": []}}
    assert os.stat(str(path)).st_mode & 0o777 == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]  # 不留临时文件


def test_main_merges_into_the_given_file(tmp_path, capsys):
    path = str(tmp_path / "settings.json")
    assert merge_hooks.main([path, HOOK, PY]) == 0
    data = json.loads(open(path, encoding="utf-8").read())
    assert ours(data["hooks"]["Stop"]) == [
        {"type": "command", "command": CMD, "timeout": 10, "async": True}
    ]
    assert "PermissionRequest" in capsys.readouterr().out


def test_main_rejects_wrong_argument_count(tmp_path):
    assert merge_hooks.main([str(tmp_path / "s.json")]) == 2
    assert not (tmp_path / "s.json").exists()


def test_hook_command_survives_paths_with_spaces():
    hook = "/opt/my hooks/claude_notify_hook.py"
    py = "/usr/bin/my python"
    out = merge_hooks.merge_hooks({}, hook, py)
    (group,) = out["hooks"]["Stop"]
    (entry,) = group["hooks"]
    assert (
        entry["command"] == "'/usr/bin/my python' '/opt/my hooks/claude_notify_hook.py'"
    )
    # 重新合并时仍能认出并替换自己的旧条目
    again = merge_hooks.merge_hooks(out, hook, py)
    assert len(again["hooks"]["Stop"]) == 1
    assert len(again["hooks"]["Stop"][0]["hooks"]) == 1


def test_valid_json_that_is_not_an_object_is_backed_up(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("[1, 2]", encoding="utf-8")
    data, backup = merge_hooks.load_settings(str(path))
    assert data == {} and backup == str(path) + ".bak"
    assert open(backup, encoding="utf-8").read() == "[1, 2]"
