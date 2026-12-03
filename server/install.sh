#!/usr/bin/env bash
# Claude Code -> ntfy 通知桥：服务器端安装脚本
#
# 做四件事：
#   1. 生成不可猜的 ntfy topic（openssl rand，公共 ntfy 下相当于密码），可复用已有
#   2. 写 config.json（chmod 600）：只补缺失的 url / topic / token，已有配置项一律保留
#   3. 把钩子幂等合并进 ~/.claude/settings.json（不破坏已有配置；实现在 merge_hooks.py）
#   4. 打印手机远程授权所需的一次性 ntfy 授权命令，以及自检命令
#
# 安全：config.json 含 token，权限 600；settings.json 合并用标准库 json 解析，
#       解析失败先备份 .bak 再继续；绝不删除用户其它配置。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="$SCRIPT_DIR/claude_notify_hook.py"
PACKAGE="$SCRIPT_DIR/claude_notify"
MERGE="$SCRIPT_DIR/merge_hooks.py"
# 与钩子保持一致：CLAUDE_NTFY_HOME 可把配置目录整体挪走（排障 / 沙箱测试用）
CONFIG_DIR="${CLAUDE_NTFY_HOME:-$HOME/.config/claude-notify}"
CONFIG="$CONFIG_DIR/config.json"
SETTINGS="$HOME/.claude/settings.json"

# 读出 config.json 里某个键，损坏或缺失时回退到给定值
cfg_value() { # $1=键名 $2=默认值
  python3 -c "import json,sys
try: print(json.load(open(sys.argv[1])).get(sys.argv[2]) or sys.argv[3])
except Exception: print(sys.argv[3])
" "$CONFIG" "$1" "$2" 2>/dev/null || true
}

# ---------- 前置检查 ----------
need() { command -v "$1" >/dev/null 2>&1 || { echo "❌ 缺少依赖：$1" >&2; exit 1; }; }
need openssl
need python3
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' \
  || { echo "❌ 需要 Python 3.8 或更高版本" >&2; exit 1; }
for f in "$HOOK" "$PACKAGE/__init__.py" "$MERGE"; do
  [[ -f "$f" ]] || { echo "❌ 缺少文件：$f（claude_notify_hook.py、claude_notify/、merge_hooks.py 必须放在同一目录）" >&2; exit 1; }
done

# ---------- 1. topic（复用优先）----------
TOPIC="$(cfg_value topic "")"
if [[ -n "$TOPIC" ]]; then
  echo "♻️  复用已有 topic：$TOPIC"
else
  TOPIC="claude-$(openssl rand -hex 12)"
  echo "🔑 生成新 topic：$TOPIC"
fi

# ---------- 2. 写 config.json（600，保留式合并）----------
mkdir -p "$CONFIG_DIR"
# 安装是人在电脑前执行的：顺手记一笔「在席」，避免装完后的第一次授权请求被当成「人已离开」
touch "$CONFIG_DIR/presence"
PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}" python3 -c "
import sys
from claude_notify import config
config.ensure_installed_config(sys.argv[1], sys.argv[2])
" "$TOPIC" "$CONFIG"
chmod 600 "$CONFIG"
echo "📝 已写 $CONFIG（权限 600；已有配置项全部保留）"

# ---------- 3. 合并 hooks 到 settings.json（幂等）----------
PY="$(command -v python3)"
mkdir -p "$HOME/.claude"
python3 "$MERGE" "$SETTINGS" "$HOOK" "$PY"

# ---------- 4. 收尾信息 ----------
NTFY_URL="$(cfg_value url https://ntfy.sh)"
if [[ "$(cfg_value token "")" ]]; then HAS_TOKEN=yes; else HAS_TOKEN=no; fi

# 尽力探测对本 topic 有权限的 ntfy 用户名，只为打印出可直接执行的授权命令；
# 探测不到就留占位符。只读操作，不改 ntfy 的任何配置。
NTFY_CMD="docker exec <ntfy容器> ntfy access <ntfy用户>"
if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx ntfy; then
  # `|| true`：docker exec 失败不能让整个安装脚本在这里退出（set -e + pipefail）。
  # `u != "*"`：绝不能把匿名用户写进即将打印的授权命令。
  NTFY_USER="$(docker exec ntfy ntfy access 2>/dev/null \
    | awk -v t="$TOPIC" '/^user /{u=$2} /access to topic/ && $NF == t && u != "*" {print u; exit}' \
    | tr -d '()' || true)"
  if [[ -n "$NTFY_USER" ]]; then
    NTFY_CMD="docker exec ntfy ntfy access $NTFY_USER"
  fi
fi

echo
echo "═══════════════════════════════════════════════════════════════════"
echo "  ✅ 安装完成"
echo
echo "  Windows App 的设置里填："
echo "    服务器地址 : $NTFY_URL"
echo "    Topic      : $TOPIC"
if [[ "$HAS_TOKEN" == yes ]]; then
  echo "    Token      : config.json 里的 token"
else
  echo "    Token      : （公共 ntfy.sh 留空即可）"
fi
echo
echo "  ① 手机远程授权（可选）：开通回传 topic 的读写，然后自检"
echo "       $NTFY_CMD $TOPIC-reply read-write"
echo "       python3 $HOOK selftest        # 逐项检查主 topic / 回传 topic"
echo "       python3 $HOOK remote-test     # 手机上点按钮，终端打印收到的答复"
echo "     更安全的做法（推荐）：授权通知的按钮里带有 ntfy token。在上面第一步的基础上，"
echo "     再单独建一个只能写回传 topic 的用户，把它的 token 填进 config.json 的 \"reply_token\"，"
echo "     通知里就不会再出现你的主 token："
echo "       docker exec ntfy ntfy user add claude-notify-reply"
echo "       docker exec ntfy ntfy access claude-notify-reply $TOPIC-reply write-only"
echo "       docker exec ntfy ntfy token add --label=claude-notify-reply claude-notify-reply"
echo "     想看进度推送：再开通进度 topic，并在手机 ntfy App 里多订阅它"
echo "       $NTFY_CMD $TOPIC-progress read-write"
echo "       （config.json 里设 progress.enabled=true；notify_tasks=true 可再推任务清单）"
echo
if [[ "$NTFY_URL" =~ ^http://(127\.0\.0\.1|localhost)(:|/) ]]; then
  echo "  ⚠️  ntfy 地址是本机地址，手机访问不到。授权按钮的请求是由手机发出的，"
  echo "     请在 $CONFIG 里加一行手机可达的地址，例如："
  echo '       "public_url": "https://你的-ntfy-域名/"'
  echo
fi
echo "  新钩子只对新开的 Claude Code 会话生效；已在运行的会话请执行 /hooks 审阅或重启。"
echo "  远程授权默认 auto 模式：5 分钟内提交过提示词就视为你在电脑前，授权请求照旧只在终端出现。"
echo "  切换：python3 $HOOK mode auto|always|off"
echo
echo "  测试服务器端是否打通："
echo "    echo '{\"hook_event_name\":\"Stop\",\"cwd\":\"/tmp\"}' | python3 $HOOK"
echo "  （随后 Windows / 手机应收到「Claude 任务完成」通知）"
echo "═══════════════════════════════════════════════════════════════════"
