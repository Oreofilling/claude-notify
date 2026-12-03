#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Claude Code 钩子入口：Claude Code → ntfy 通知桥（零第三方依赖，仅标准库）。

Claude Code 以 `python3 claude_notify_hook.py`（无参数、stdin 传钩子 JSON）调用；
实现都在同目录的 claude_notify 包里，本文件只保留这个绝对路径作为稳定入口——
settings.json 里登记的就是它。

无参数：按钩子处理 stdin 里的事件，始终以 0 退出，绝不影响 Claude 会话。
带参数：给人用的命令行，见 `--help`：
  mode [auto|always|off]   查看 / 切换远程授权模式
  selftest                 自检：配置、在席状态、主 topic 与回传 topic 是否可用
  remote-test [秒数]       发一条带按钮的测试授权请求，等你在手机上点
"""

import os
import sys

# 经符号链接或从别的工作目录调用时，也能找到同目录的包
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from claude_notify.cli import main as cli_main  # noqa: E402
from claude_notify.hook import main as hook_main  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cli_main(sys.argv[1:]))
    hook_main()
    sys.exit(0)
