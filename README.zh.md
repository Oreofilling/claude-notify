# Claude Code → Windows 通知小程序

> **语言：** [English](README.md) | 简体中文

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-blue)](#)
[![Python](https://img.shields.io/badge/Python-3.8+-3776AB)](#)
[![Transport](https://img.shields.io/badge/transport-ntfy-3a9fff)](https://ntfy.sh)
[![Release](https://img.shields.io/github/v/release/Oreofilling/claude-notify)](https://github.com/Oreofilling/claude-notify/releases)

远程 Linux 服务器跑 Claude Code，**任务完成 / 等待输入 / 需要授权**时，自动在 Windows 弹原生 Toast。
Windows 无需公网 IP 或端口转发——通知经 **ntfy** 协议由 Windows 主动拉取，天然穿透 NAT。

**手机远程授权**：离开电脑时，授权请求推到手机，点「允许 / 拒绝」即可让任务继续。
**任务进度**：完成通知带一行摘要，长任务期间可推送「进行中」心跳。

```
远程 Linux 服务器                          Windows PC
┌──────────────────────┐                ┌──────────────────────────┐
│ Claude Code          │  POST 事件      │ ClaudeNotify.exe (托盘)  │
│  ├ Stop hook ──┐     │ ──(经 ntfy)──▶ │  ├ ntfy 订阅(后台线程)   │
│  └ Notification ┐    │                │  ├ 原生 Toast(分级声音)  │
│     hook 脚本   └────┤                │  ├ 设置 / 历史 GUI       │
│  (python3 零依赖)    │                │  └ 开机自启              │
└──────────────────────┘                └──────────────────────────┘
```

## 三类时机

| 时机 | 触发 | 通知 | 优先级 |
|------|------|------|--------|
| Claude 响应结束 | `Stop` 钩子 | 「Claude 任务完成」✅ | 普通 |
| Claude 等你输入 | `Notification(idle_prompt)` | 「Claude 等待输入」💬 | 高 |
| Claude 请求工具授权 | `Notification(permission_prompt)` | 「Claude 请求授权」🚨 | 紧急（常驻 + 循环报警，直到你处理）；离开电脑时可改在手机上批准，见「四、手机远程授权」 |

> 隐私：这三类通知的正文只含 **事件类型 + 项目名**（当前目录名），**绝不**包含代码 / 命令 / 文件路径 / 密钥。唯一的例外是「手机远程授权」：为了让你看清再批，授权请求会带一段**截断的命令 / 路径预览**（可关）；任务清单推送里的任务标题默认关闭。

---

## 一、服务器端安装（Linux）

### 默认：用公共 ntfy.sh（零部署）
```bash
# 1. 把 server/ 传到服务器
scp -r server/ user@your-server:~/claude-notify-hooks/

# 2. 登录服务器，安装
ssh user@your-server
cd ~/claude-notify-hooks
chmod +x install.sh
./install.sh
```
`install.sh` 会：
1. 用 `openssl rand -hex 12` 生成一个不可猜的 **topic**（公共 ntfy 下相当于密码）；
2. 写 `~/.config/claude-notify/config.json`（权限 600）；
3. 把钩子**幂等合并**进 `~/.claude/settings.json`：原有的 `Stop` / `Notification` / `PreCompact`，加上远程授权与进度要用的 7 个事件（保留你已有的钩子和配置，重装不重复；`url` / `token` / `project_labels` 等已有配置项也原样保留）。

`claude_notify_hook.py`、`claude_notify/` 目录和 `merge_hooks.py` 必须放在一起（整个 `server/` 拷过去即可）。

安装完会打印 topic，**记下它**，下一步填到 Windows App。想用手机远程授权，再按结尾打印的 `ntfy access` 命令开通回传 topic，然后跑一次 `selftest`。

### 验证服务器端
```bash
# 手动触发一次 Stop 事件
echo '{"hook_event_name":"Stop","cwd":"/home/me/proj"}' \
  | python3 ~/claude-notify-hooks/claude_notify_hook.py

# 设了调试可看到分类日志
CLAUDE_NTFY_DEBUG=1 echo '{"hook_event_name":"Notification","notification_type":"permission_prompt","cwd":"/x"}' \
  | python3 ~/claude-notify-hooks/claude_notify_hook.py
# 预期 stderr: posted | Claude 请求授权 | prio=urgent | [x] ...

# 自检：逐项检查主 topic、回传 topic 是否可用（会往主 topic 发一条自检消息）
python3 ~/claude-notify-hooks/claude_notify_hook.py selftest
```
消息已发到 ntfy。若 Windows / 手机端正订阅该 topic，会秒级收到。

### 卸载
从 `~/.claude/settings.json` 的各事件数组（`Stop` / `Notification` / `PreCompact` / `PermissionRequest` / `UserPromptSubmit` / `PostToolUse` 等）里删掉指向 `claude_notify_hook.py` 的条目即可（重跑 `install.sh` 也会先移除旧的再加新的，可借它「重置」）。

---

## 二、Windows 端安装

### 方式 A：直接用打包好的 exe
拿到 `dist\ClaudeNotify\` 整个文件夹 → 双击 `ClaudeNotify.exe`：
- 首次启动自动弹**设置框**，填入服务器端打印的 topic（服务器地址默认 `https://ntfy.sh`，token 留空）→ 保存；
- 系统托盘出现蓝色「C」图标，开始订阅；
- 点托盘菜单「**发送测试通知**」可立即验证 Toast 是否正常（无需服务器参与）。

### 方式 B：自己打包
```bat
cd claude-notify-windows
pip install -r requirements.txt pyinstaller
build\build.bat
:: 产物：dist\ClaudeNotify\ClaudeNotify.exe
```
详见 `windows\build\README.md`。

### 托盘菜单
- 发送测试通知 / 历史记录 / 设置…
- 暂停全部通知（勾选）/ 开机自启（勾选，写注册表 `HKCU\…\Run`）
- 退出

### 图标状态
- 🔵 蓝「C」：已连接
- 🟠 橙「C」：有新通知未查看
- 🔴 红「!」：连接断开，指数退避重连中

---

## 三、后续拓展到 iPhone（一行配置）

ntfy 是标准协议，iPhone 装官方 **ntfy** App（App Store 免费）：
1. 打开 App → 添加订阅 → 输入**同一个 topic**；
2. （若服务器端设了 token）在 App 设置里填 token；
3. 完事。Claude 的事件会同时弹到 Windows 和 iPhone。

> iPhone 端无需任何代码改动——它就是 ntfy 的另一个订阅者。Windows 小程序和 iPhone 各自独立，互不影响。

---

## 四、手机远程授权（可选）

离开电脑时，Claude 请求工具授权不必卡在终端：请求推到手机，点一下按钮即可继续。

```
Claude 要用 Bash ─▶ PermissionRequest 钩子（同步，最多等 600 秒）
                     │ 判定你不在电脑前 → 推送紧急通知，带 3 个按钮
                     │ 轮询 <topic>-reply，等自己这条请求的答复
                     ▼
   ✅ 允许 → 工具继续执行        ❌ 拒绝 → Claude 收到理由，换方案或向你说明
   💻 在终端处理 → 终端立刻弹窗   超时 / 故障 → 终端照常弹窗（绝不自动放行）
```

### 前置条件
- Claude Code 支持 `PermissionRequest` 钩子（在 2.1.334 上实测通过）。
- 手机上的 ntfy App：iOS 与 Android 都支持通知里的 `http` 按钮。
- ntfy 上给你的用户开通回传 topic 的读写（`install.sh` 结尾会打印命令）。

### 开通步骤
1. 跑 `./install.sh`（升级也用它），然后开通回传 topic：
   ```bash
   docker exec ntfy ntfy access <用户> <topic>-reply read-write
   ```
   公共 ntfy.sh：在账号页把 `<topic>-reply` 设为保留 topic，并给你的 token 读写权限。
2. ntfy 在反代 / 隧道后面、而 `url` 写的是本机地址时，在 `config.json` 里加 `"public_url": "https://手机可达的地址/"`——按钮的请求是由手机发出的。
3. 自检：`python3 claude_notify_hook.py selftest`
4. 端到端：`python3 claude_notify_hook.py remote-test`，在手机上点按钮，终端会打印收到的答复。
5. **重开 Claude Code 会话**：钩子只在会话启动时加载（已运行的会话可执行 `/hooks` 审阅）。

### 行为
- **默认 `auto`**：任一会话 5 分钟内提交过提示词，就认为你在电脑前，授权请求照旧只在终端出现，**零延迟、与从前一致**。否则先交给手机，最多等 5 分钟（`remote.wait_seconds`）。
- `mode always`：所有授权请求都先给手机；`mode off`：关闭。`python3 claude_notify_hook.py mode auto|always|off`
- plan 模式下，**批准计划（`ExitPlanMode`）同样可以在手机上完成**；批准后会话进入手动模式。
- 手机上批准后，终端里这次调用显示「Allowed by PermissionRequest hook」，Windows 端收到一条「已远程允许」。
- 等手机答复期间终端只显示「Thinking…」。按 `Esc` 会取消这次调用（钩子随之被杀，手机上晚点的「允许」不再生效）。人在电脑前却被判为离开时：按 `Esc`，回一句话，之后的授权请求就恢复终端弹窗。

### 已知限制
- `AskUserQuestion` 需要你选一个答案，允许 / 拒绝回答不了，所以始终留在终端。
- iOS 不支持服务端撤回通知：请求超时转回终端后，手机上那条带按钮的旧通知还在，点了不会再生效；会有一条「授权请求已超时」提示说明已转回终端。
- Windows 端的循环报警仍需手动点掉（Windows 小程序未改动）。

### 安全
- 每次请求一个一次性 `req_id`，只接受**本次等待期间、ID 完全匹配**的回传；过期或别的会话的回传一律忽略。
- 手机上做不了「始终允许」：钩子从不返回 `updatedPermissions`。
- 任何故障（ntfy 挂了、超时、内部出错）都回落到终端弹窗，**绝不会自动放行**。
- 按钮要向 ntfy 鉴权，所以**每条授权请求的通知里都带有 ntfy token**。它与各订阅设备本地保存的是同一个，信任域不变；但不要把主 topic 分享给不受信任的设备或账号。要最小权限，可以单独建一个只能写回传 topic 的用户，把它的 token 填进 `config.json` 的 `"reply_token"`，通知里就不会再出现主 token：
  ```bash
  docker exec ntfy ntfy user add claude-notify-reply
  docker exec ntfy ntfy access claude-notify-reply <topic>-reply write-only
  docker exec ntfy ntfy token add --label=claude-notify-reply claude-notify-reply
  ```
- 预览是为了让你看清再批。不想要就设 `"remote": {"preview": false}`，通知里只出现工具名。

---

## 五、任务进度（可选）

| 能力 | 默认 | 效果 |
|------|------|------|
| 完成摘要 | 开 | 原有的「任务完成」通知多一行：`⏱ 14 分钟 · 工具调用 41 · 改动文件 4 · 子代理 3/3 · 任务 7/7` |
| 进行中心跳 | 关 | 长任务期间每 15 分钟一条：`⏳ 进行中 23 分钟 · 工具调用 61 · 最近: Edit` |
| 任务清单事件 | 关 | `📋 新任务 #7 写测试`、`📋 完成 #7 写测试（5/7）`（含任务标题） |

心跳与任务清单事件只发到独立 topic `<topic>-progress`：Windows 端不订阅它，零影响。开启步骤：

```bash
# 1. 开通进度 topic（install.sh 结尾有打印）
docker exec ntfy ntfy access <用户> <topic>-progress read-write
```
```json
// 2. ~/.config/claude-notify/config.json
"progress": {"enabled": true, "heartbeat_minutes": 15, "summary_in_stop": true, "notify_tasks": false}
```
3. 在手机 ntfy App 里多订阅 `<topic>-progress`（可对这个 topic 单独静音）。

只统计数量与时长：不读对话内容，不存文件路径（只存路径哈希用于去重）。

### 配置项一览

| 键 | 默认 | 说明 |
|----|------|------|
| `public_url` | 空 | 手机可达的 ntfy 地址；留空等于 `url` |
| `reply_token` | 空 | 按钮里带的 token；留空等于 `token` |
| `remote.mode` | `auto` | `auto` / `always` / `off` |
| `remote.wait_seconds` | `300` | 等手机答复的秒数，上限 570 |
| `remote.away_after_seconds` | `300` | auto 模式：多久没提交提示词算「离开」 |
| `remote.preview` / `remote.preview_chars` | `true` / `200` | 授权请求里的截断预览 |
| `progress.enabled` / `progress.heartbeat_minutes` | `false` / `15` | 「进行中」心跳 |
| `progress.summary_in_stop` | `true` | 完成通知追加摘要行 |
| `progress.notify_tasks` | `false` | 推送任务清单事件 |

---

## 六、想完全私有？自托管 ntfy（两端代码零改动）

公共 `ntfy.sh` 开箱即用，但消息过境第三方。要全程不出内网：

```bash
# 服务器上跑单文件 ntfy（Docker 示例）
docker run -d --name ntfy --restart=unless-stopped \
  -p 8090:80 -v /var/lib/ntfy:/var/lib/ntfy \
  binwiederhier/ntfy serve

# 加 HTTPS（nginx/caddy 反代 + 鉴权），略
```
然后：
1. 服务器端：编辑 `~/.config/claude-notify/config.json` 的 `url` 改成 `https://your-host:8090`（可加 access token）；
2. Windows 端：设置框里把「服务器地址」改成同一个自托管地址；
3. 用手机远程授权、且 `url` 写的是本机地址（如 `http://127.0.0.1:8090`）时：再加一行 `"public_url": "https://手机可达的地址/"`。授权按钮的请求由手机发出，必须走手机到得了的地址。

**钩子脚本和 Windows 代码都不用改**——端点 URL 全程可配置。

---

## 七、故障排查

| 现象 | 排查 |
|------|------|
| Windows 收不到通知 | 1) 托盘图标是否蓝色（连接）？红色则看服务器地址/topic 是否对；2) 设了 `CLAUDE_NTFY_DEBUG=1` 看服务器是否 `posted`；3) topic 必须两端完全一致 |
| 服务器报 `no topic configured` | `~/.config/claude-notify/config.json` 没生成或 topic 为空，重跑 `install.sh` |
| Toast 不弹（服务器确认已发） | Win11「专注助手/勿扰」是否开启？或 AppUserModelID 未注册→把 exe 快捷方式放进「开始菜单\程序」；或暂切 `Windows-Toasts` |
| exe 被 SmartScreen 拦 | 未签名所致，点「更多信息」→「仍要运行」；可自签名 |
| 通知把 JSON 当文本显示 | 已修复：服务器脚本 POST 到根路径 `/`（JSON 发布模式），请用仓库最新 `claude_notify_hook.py` |
| `permission_prompt` 没循环报警 | 设置里确认「请求授权循环报警」勾选；专注助手可能压制循环音 |
| 钩子拖慢 Claude | 发通知 / 记进度的钩子都是 `async:true`，不阻塞。只有远程授权在等手机答复时才会占住这一次调用，且仅在你被判定为离开时发生；最坏 570 秒后自动回到终端弹窗 |
| 手机上的授权通知没有按钮 | ntfy App 版本太旧，更新到支持 `http` 按钮的版本 |
| `selftest` 报「回传 topic 不可写」 | 还没执行 `ntfy access … <topic>-reply read-write`；照提示执行后重跑 |
| 在电脑前授权也要等手机 | 5 分钟内没提交过提示词（比如一直在看长任务）。按 `Esc` 后回一句话即可恢复，或 `mode off` |
| 手机点了「允许」但没反应 | 这条请求已超时转回终端（会有一条「已超时」通知），手机上的旧按钮不再生效，请回终端处理 |
| 没收到进度心跳 | 确认 `progress.enabled` 为 true、`<topic>-progress` 已开通并在手机上订阅 |

### 手动核对 ntfy 消息（curl poll）
```bash
TOPIC=你生成的topic
curl -s "https://ntfy.sh/$TOPIC/json?poll=1" | python3 -c "
import sys,json
for l in sys.stdin:
    l=l.strip()
    if not l: continue
    m=json.loads(l)
    if m.get('event')=='message':
        print(m.get('priority'), m.get('title'), '|', m.get('message'))
"
# 期望看到独立的 title/priority/tags 字段（而非整段 JSON 被当文本）
```

---

## 八、项目结构
```
claude-notify/
├── README.md
├── server/                      # Linux 服务器端
│   ├── claude_notify_hook.py    # 钩子入口（薄壳）；带参数时是 mode / selftest / remote-test
│   ├── claude_notify/           # 实现，零依赖（仅标准库）
│   │   ├── hook.py              #   按事件白名单分发
│   │   ├── classify.py          #   事件分类（标题 / tags / 优先级）
│   │   ├── compact.py           #   compact 摘要回合的 Stop 抑制
│   │   ├── remote.py            #   手机远程授权：PermissionRequest → 按钮答复 → 决定
│   │   ├── progress.py          #   任务进度：会话状态、心跳、摘要
│   │   ├── presence.py          #   在席检测（auto 模式）
│   │   ├── ntfy.py              #   ntfy 客户端：发布、按钮、轮询
│   │   ├── config.py / paths.py / log.py
│   │   └── cli.py               #   mode / selftest / remote-test
│   ├── merge_hooks.py           # settings.json 幂等合并
│   ├── pytest.ini               # 在 server/ 下直接 `pytest`
│   ├── tests/                   # pytest（含内存版假 ntfy）
│   └── install.sh               # 生成 topic、写 config、合并 settings.json、打印 ntfy 授权命令
└── windows/                     # Windows 托盘小程序
    ├── main.py                  # 入口，装配 config+subscriber+tray
    ├── requirements.txt         # pystray / Pillow / win11toast / requests
    ├── app/
    │   ├── constants.py         # 优先级、类别、默认配置
    │   ├── config.py            # %APPDATA%\ClaudeNotify\config.json 读写
    │   ├── history.py           # 线程安全环形缓冲
    │   ├── subscriber.py        # ntfy 流式订阅 + 重连 + 心跳看门狗
    │   ├── notifier.py          # win11toast 分级 Toast
    │   ├── tray.py              # pystray 托盘/菜单/图标
    │   ├── settings_dialog.py   # tkinter 设置 GUI
    │   ├── history_dialog.py    # tkinter 历史查看
    │   └── autostart.py         # 注册表开机自启
    └── build/
        ├── ClaudeNotify.spec    # PyInstaller onedir
        ├── build.bat            # 一键打包
        └── README.md
```

## 安全要点
- Topic 用 `openssl rand` 生成（不可猜）；公共 ntfy 下相当于密码，**不要外泄**。
- `config.json` 权限 600；可选 access token 进一步鉴权（自托管时建议开启）。
- 默认通知不含代码/密钥/路径——即使 topic 泄露，泄露的也只是「Claude 在 X 项目完成了/等你输入」。远程授权请求是例外：它带截断的命令 / 路径预览（可关），并且**按钮里带有 ntfy token**——与各订阅设备本地保存的是同一个，但不要把主 topic 分享给不受信任的设备；要最小权限就改用只能写回传 topic 的专用 `reply_token`。
- 远程授权只认本次等待期间、ID 完全匹配的一次性回传；任何故障都回落到终端弹窗，绝不会自动放行。
- `install.sh` 只**合并**你的 `settings.json`，解析失败先备份 `.bak`，绝不覆盖其它配置。
