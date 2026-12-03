# -*- coding: utf-8 -*-
"""log：events.log 只记元数据，且任何字段都不能撑出一行来。"""

from claude_notify import log


def read_log(home):
    return (home / "events.log").read_text(encoding="utf-8").splitlines()


def test_event_line_keeps_the_original_field_order(home):
    log.log_event(
        {
            "hook_event_name": "Stop",
            "notification_type": "x",
            "stop_hook_active": False,
            "last_assistant_message": "done",
        },
        "proj",
        note="n",
    )
    (line,) = read_log(home)
    head, _, tail = line.partition(" hook=")
    assert len(head) == 19  # YYYY-mm-dd HH:MM:SS
    assert tail == (
        "Stop ntype=x stop_active=False label=proj lam_len=4 lam_empty=False "
        "keys=hook_event_name,last_assistant_message,notification_type,stop_hook_active "
        "note=n"
    )


def test_newlines_in_any_field_cannot_forge_log_lines(home):
    log.log_event(
        {
            "hook_event_name": "Stop\nFORGED hook=x",
            "notification_type": "a\r\nb",
            "stop_hook_active": "c\nd",
        },
        "lab\nel",
        note="n\no",
    )
    lines = read_log(home)
    assert len(lines) == 1  # 仍然只有一行
    line = lines[0]
    assert not line.startswith("FORGED") and "\r" not in line
    assert "Stop\\nFORGED hook=x" in line  # 换行以字面 \n 保留，内容不丢
    assert "ntype=a\\nb" in line and "note=n\\no" in line


def test_non_dict_payload_and_none_label_never_raise(home):
    log.log_event("not a dict", "x")  # type: ignore[arg-type]
    log.log_event({"hook_event_name": "Stop"}, None)  # type: ignore[arg-type]
    lines = read_log(home)
    assert len(lines) == 2
    assert "hook=Stop " in lines[1] and "label=-" in lines[1]


def test_debug_log_is_off_unless_requested(home, capsys, monkeypatch):
    monkeypatch.delenv("CLAUDE_NTFY_DEBUG", raising=False)
    log.log("hidden")
    assert capsys.readouterr().err == ""
    monkeypatch.setenv("CLAUDE_NTFY_DEBUG", "1")
    log.log("shown")
    assert capsys.readouterr().err == "[claude-notify] shown\n"
