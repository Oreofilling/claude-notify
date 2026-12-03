# -*- coding: utf-8 -*-
"""classify 的回归测试：锁住拆包前 claude_notify_hook.py 的分类行为。"""

from claude_notify.classify import build_body, classify, resolve_label


def test_stop_uses_message_or_default_text():
    assert classify({"hook_event_name": "Stop", "message": "做完了"}) == (
        "Claude 任务完成",
        "✅,stop",
        "default",
        "做完了",
    )
    assert (
        classify({"hook_event_name": "Stop"})[3] == "已完成响应，等待你的下一步指令。"
    )


def test_permission_prompt_is_urgent():
    assert classify(
        {"hook_event_name": "Notification", "notification_type": "permission_prompt"}
    ) == ("Claude 请求授权", "\U0001f6a8,permission", "urgent", "需要你批准工具权限才能继续，任务已暂停。")


def test_idle_prompt_is_high():
    assert classify(
        {"hook_event_name": "Notification", "notification_type": "idle_prompt"}
    ) == ("Claude 等待输入", "\U0001f4ac,idle", "high", "Claude 在等你输入下一步。")


def test_unknown_notification_type_falls_back_to_other():
    assert classify(
        {"hook_event_name": "Notification", "notification_type": "auth_success"}
    ) == ("Claude 通知", "\U0001f514,other", "default", "事件: auth_success")
    assert (
        classify({"hook_event_name": "Notification", "message": "自定义"})[3]
        == "自定义"
    )


def test_fallback_label_uses_hook_name_or_plain_notice():
    assert classify({})[3] == "事件: 通知"
    assert classify({"hook_event_name": "SomethingElse", "notification_type": " "})[
        3
    ] == ("事件: SomethingElse")


def test_whitespace_around_event_name_is_ignored():
    assert classify({"hook_event_name": " Stop ", "message": "x"})[1] == "✅,stop"


def test_build_body_prefixes_label():
    assert build_body("正文", "proj") == "[proj] 正文"
    assert build_body("正文", "") == "正文"


def test_resolve_label_prefers_marker_file_in_parent_directories(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / ".claude-notify").write_text(
        "# 注释\n\nmy-proj\n", encoding="utf-8"
    )
    assert resolve_label(str(tmp_path / "a" / "b"), {}) == "my-proj"


def test_resolve_label_cleans_and_truncates_marker(tmp_path):
    (tmp_path / ".claude-notify").write_text(
        "[前端] " + "名" * 60 + "\n", encoding="utf-8"
    )
    label = resolve_label(str(tmp_path), {})
    assert label.startswith("前端 ") and "[" not in label and "]" not in label
    assert len(label) == 40


def test_resolve_label_uses_project_labels_mapping_then_basename(tmp_path):
    assert (
        resolve_label("/x/y/proj", {"project_labels": {"/x/y/proj": "别名"}}) == "别名"
    )
    assert resolve_label("/x/y/proj", {"project_labels": {"/other": "别名"}}) == "proj"
    assert resolve_label("/x/y/proj/", {}) == "proj"
    assert resolve_label("", {}) == ""
    assert resolve_label("/x/y/proj", {"project_labels": "not-a-dict"}) == "proj"
