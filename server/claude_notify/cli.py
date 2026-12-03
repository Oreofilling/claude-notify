# -*- coding: utf-8 -*-
"""给人用的命令行子命令（入口脚本带参数时进入这里）。"""

import os
import secrets
import sys
import time
import urllib.parse
from typing import List

from . import config, ntfy, paths, presence, remote
from .classify import resolve_label

USAGE = """用法: claude_notify_hook.py <命令>
  mode [auto|always|off]   查看 / 切换远程授权模式
  selftest                 自检：配置、在席状态、主 topic 与回传 topic 是否可用
  remote-test [秒数]       发一条带按钮的测试授权请求，等你在手机上点"""

MODE_HINTS = {
    "auto": "判定你不在电脑前时，授权请求才交给手机",
    "always": "所有授权请求都先交给手机，等你答复或超时",
    "off": "关闭远程授权，授权请求只在终端出现",
}
TEST_COMMAND = "echo 'claude-notify 远程授权测试，不会真的执行'"
RESULT_HINTS = {
    "allow": "✅ 收到「允许」。真实场景下这一步会让 Claude 继续执行。",
    "deny": "⛔ 收到「拒绝」。真实场景下 Claude 会收到理由并换方案或向你说明。",
    "defer": "💻 收到「在终端处理」。真实场景下授权弹窗会立刻回到终端。",
    remote.UNREACHABLE: (
        "❌ 回传通道失联：发出请求后 ntfy 不再可达。" "真实场景下授权请求会转回终端。"
    ),
}


def _mask(url: str) -> str:
    """去掉地址里可能内嵌的用户名密码，再打印。"""
    parts = urllib.parse.urlsplit(url)
    if not parts.netloc or "@" not in parts.netloc:
        return url
    host = parts.netloc.split("@", 1)[1]
    return urllib.parse.urlunsplit(
        (parts.scheme, host, parts.path, parts.query, parts.fragment)
    )


def _check(ok: bool, good: str, bad: str) -> bool:
    print(("✅ " if ok else "❌ ") + (good if ok else bad))
    return ok


def _grant_hint(topic: str) -> str:
    return "ntfy access <ntfy用户> %s read-write" % topic


def cmd_mode(args: List[str]) -> int:
    cfg = config.load_config()
    if not args:
        mode = config.section(cfg, "remote").get("mode", "auto")
        print("远程授权模式: %s（%s）" % (mode, MODE_HINTS.get(mode, "按 auto 处理")))
        print("在席状态: %s" % presence.describe(cfg))
        return 0
    if args[0] not in remote.MODES:
        sys.stderr.write("模式只能是 auto / always / off\n")
        return 2
    config.set_mode(args[0])
    print("已切换为 %s（%s）" % (args[0], MODE_HINTS[args[0]]))
    return 0


def _print_summary(cfg: dict, topic: str, reply: str) -> None:
    """打印当前配置概览。token 只说明来源，不打印内容。"""
    has_public = bool((cfg.get("public_url") or "").strip())
    has_reply_token = bool((cfg.get("reply_token") or "").strip())
    print("配置文件  : %s" % paths.config_path())
    print("服务器    : %s" % _mask(ntfy.server_url(cfg)))
    print(
        "手机可达  : %s%s"
        % (
            _mask(ntfy.public_url(cfg)),
            "" if has_public else "（未单独配置 public_url）",
        )
    )
    print("主 topic  : %s" % (topic or "（未配置）"))
    print("回传 topic: %s" % reply)
    print("回传 token: %s" % ("专用 token" if has_reply_token else "与主 token 相同"))
    print("远程授权  : %s" % config.section(cfg, "remote").get("mode", "auto"))
    print("在席状态  : %s" % presence.describe(cfg))


def _check_reply_topic(cfg: dict, reply: str) -> bool:
    """按手机按钮的同一条路径往回传 topic 写一条，再用钩子的路径读回来。"""
    probe = "selftest-%s" % secrets.token_hex(4)
    written = ntfy.publish(
        cfg,
        "",
        "",
        "min",
        probe,
        topic=reply,
        phone=True,
        extra={"tags": ["reply", "selftest"]},
    )
    if not _check(
        written,
        "回传 topic 可写（走的是手机按钮的同一条路径）",
        "回传 topic 不可写：" + _grant_hint(reply),
    ):
        return False
    _, messages, readable = ntfy.poll_once(cfg, reply, int(time.time()) - 3600)
    seen = readable and any(m.get("message") == probe for m in messages)
    return _check(
        seen,
        "回传 topic 可读（钩子靠它等手机答复）",
        "回传 topic 不可读：" + _grant_hint(reply),
    )


def _check_progress_topic(cfg: dict) -> bool:
    sent = ntfy.publish(
        cfg,
        "Claude Notify 自检",
        "⏳,progress",
        "low",
        "进度通道正常。",
        topic=ntfy.progress_topic(cfg),
    )
    return _check(
        sent,
        "进度 topic 可发布",
        "进度 topic 不可写：" + _grant_hint(ntfy.progress_topic(cfg)),
    )


def cmd_selftest(args: List[str]) -> int:
    """逐项验证：主 topic 能发；回传 topic 手机按钮那条路径能写、钩子能读。"""
    cfg = config.load_config()
    topic = (cfg.get("topic") or "").strip()
    reply = ntfy.reply_topic(cfg)
    _print_summary(cfg, topic, reply)
    if not topic:
        _check(False, "", "还没有配置 topic，先运行 install.sh")
        return 1
    if not (cfg.get("reply_token") or "").strip():
        print(
            "⚠️  按钮里带的是主 token（完整用户权限）：能读到主 topic 的设备就都能批准授权。"
        )
        print("    建议按 README「安全」一节配置只能写回传 topic 的专用 reply_token。")
    ok = _check(
        ntfy.publish(
            cfg,
            "Claude Notify 自检",
            "🔔,other",
            "default",
            "这是一条自检消息，可以忽略。",
        ),
        "主 topic 可发布",
        "主 topic 发布失败：检查服务器地址与 token",
    )
    if not _check_reply_topic(cfg, reply):
        return 1
    if config.section(cfg, "progress").get("enabled") and not _check_progress_topic(
        cfg
    ):
        return 1
    print(
        "全部通过。手机上应已收到自检消息。"
        if ok
        else "主 topic 仍有问题，其余通道正常。"
    )
    return 0 if ok else 1


def cmd_remote_test(args: List[str]) -> int:
    seconds = 120
    if args:
        try:
            seconds = int(args[0])
        except ValueError:
            sys.stderr.write("秒数必须是整数\n")
            return 2
    seconds = max(1, min(seconds, remote.MAX_WAIT_SECONDS))
    cfg = config.load_config()
    label = resolve_label(os.getcwd(), cfg) or "测试"
    data = {"tool_name": "Bash", "tool_input": {"command": TEST_COMMAND}}
    req_id = remote.new_request_id()
    if not remote.send_request(cfg, data, label, req_id, wait_s=seconds, test=True):
        print("❌ 测试请求发送失败，先运行 selftest 排查。")
        return 1
    print("已发送测试授权请求，请在 %d 秒内于手机上点一个按钮……" % seconds)
    decision = remote.wait_for_reply(cfg, req_id, time.monotonic() + seconds)
    print(RESULT_HINTS.get(decision, "⌛ 未在 %d 秒内收到答复。" % seconds))
    if decision in ("allow", "deny"):
        remote.send_outcome(cfg, data, label, decision)
    # 只有真的收到手机按钮才算成功；超时（空串）和回传通道失联都算失败
    return 0 if decision in ("allow", "deny", "defer") else 1


COMMANDS = {
    "mode": cmd_mode,
    "selftest": cmd_selftest,
    "remote-test": cmd_remote_test,
}


def main(argv: List[str]) -> int:
    if not argv:
        sys.stderr.write(USAGE)
        return 2
    if argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    if argv[0] not in COMMANDS:
        sys.stderr.write("未知命令: %s\n%s" % (argv[0], USAGE))
        return 2
    return COMMANDS[argv[0]](argv[1:])
