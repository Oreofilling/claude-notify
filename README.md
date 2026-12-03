# Claude Code → Windows Notifier

> **Languages:** English | [简体中文](README.zh.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-blue)](#)
[![Python](https://img.shields.io/badge/Python-3.8+-3776AB)](#)
[![Transport](https://img.shields.io/badge/transport-ntfy-3a9fff)](https://ntfy.sh)
[![Release](https://img.shields.io/github/v/release/Oreofilling/claude-notify)](https://github.com/Oreofilling/claude-notify/releases)

Get native Windows toast notifications whenever Claude Code running on a **remote Linux server** finishes a task, waits for input, or requests a tool permission. Your Windows PC needs no public IP or port forwarding — notifications are pulled by Windows over the **ntfy** protocol, so they traverse NAT naturally.

**Approve from your phone:** when you are away from the desk, a permission request is pushed to your phone — tap *Allow* / *Deny* and the task continues.
**Task progress:** the completion notification carries a one-line summary, and long tasks can push a "still running" heartbeat.

```
Remote Linux server                         Windows PC
┌──────────────────────┐                ┌──────────────────────────┐
│ Claude Code          │  POST events    │ ClaudeNotify.exe (tray)  │
│  ├ Stop hook ──┐     │ ──(via ntfy)──▶ │  ├ ntfy subscriber (bg)  │
│  └ Notification ┐    │                 │  ├ native toast (leveled)│
│     hook script └────┤                 │  ├ settings / history UI │
│  (python3, zero-dep) │                 │  └ autostart             │
└──────────────────────┘                 └──────────────────────────┘
```

## Three trigger moments

| Moment | Trigger | Notification | Priority |
|--------|---------|--------------|----------|
| Claude finished responding | `Stop` hook | "Claude task complete" ✅ | Normal |
| Claude is waiting for input | `Notification(idle_prompt)` | "Claude awaits input" 💬 | High |
| Claude requests tool permission | `Notification(permission_prompt)` | "Claude requests permission" 🚨 | Urgent (persistent + looping alarm until you act); away from the desk it can be approved on the phone, see [section 4](#4-approve-permissions-from-your-phone-optional) |

> **Privacy:** those three notifications contain **only the event type + project name** (the current directory name). They **never** include code, commands, file paths, or secrets. The one exception is remote approval: so that you can see what you approve, a permission request carries a **truncated command / path preview** (can be switched off); task titles in the progress feed are off by default.

---

## 1. Server-side install (Linux)

### Default: use public ntfy.sh (zero deployment)
```bash
# 1. Copy server/ to your server
scp -r server/ user@your-server:~/claude-notify-hooks/

# 2. SSH in and install
ssh user@your-server
cd ~/claude-notify-hooks
chmod +x install.sh
./install.sh
```
`install.sh` will:
1. Generate an unguessable **topic** with `openssl rand -hex 12` (acts as a password on public ntfy);
2. Write `~/.config/claude-notify/config.json` (chmod 600);
3. **Idempotently merge** the hooks into `~/.claude/settings.json`: the existing `Stop` / `Notification` / `PreCompact`, plus the 7 events used by remote approval and progress (preserving your existing hooks and config; reinstalling won't duplicate, and existing settings such as `url` / `token` / `project_labels` are kept).

`claude_notify_hook.py`, the `claude_notify/` directory and `merge_hooks.py` must stay together (copying the whole `server/` directory is enough).

It prints the topic at the end — **write it down**, you'll paste it into the Windows app next. For phone approval, also run the `ntfy access` command it prints and then `selftest`.

### Verify the server side
```bash
# Trigger a Stop event manually
echo '{"hook_event_name":"Stop","cwd":"/home/me/proj"}' \
  | python3 ~/claude-notify-hooks/claude_notify_hook.py

# With debug enabled you can see classification output
CLAUDE_NTFY_DEBUG=1 echo '{"hook_event_name":"Notification","notification_type":"permission_prompt","cwd":"/x"}' \
  | python3 ~/claude-notify-hooks/claude_notify_hook.py
# Expected stderr: posted | Claude requests permission | prio=urgent | [x] ...

# Self-check: verifies the main topic and the reply topic step by step (sends one test message)
python3 ~/claude-notify-hooks/claude_notify_hook.py selftest
```
The message is now published to ntfy. If a Windows / phone client is subscribed to that topic, it arrives within seconds.

### Uninstall
Remove the entries pointing to `claude_notify_hook.py` from the per-event arrays in `~/.claude/settings.json` (`Stop` / `Notification` / `PreCompact` / `PermissionRequest` / `UserPromptSubmit` / `PostToolUse`, …). (Re-running `install.sh` also removes the old entries before re-adding, so you can use it to "reset".)

---

## 2. Windows-side install

### Option A: use the prebuilt exe
Grab the entire `dist\ClaudeNotify\` folder → double-click `ClaudeNotify.exe`:
- On first launch a **settings dialog** appears; paste the topic printed by the server (server URL defaults to `https://ntfy.sh`, token left empty) → save;
- A blue "C" icon appears in the system tray and starts subscribing;
- Tray menu **"Send test notification"** verifies the toast pipeline instantly (no server needed).

### Option B: build it yourself
```bat
cd claude-notify-windows
pip install -r requirements.txt pyinstaller
build\build.bat
:: Output: dist\ClaudeNotify\ClaudeNotify.exe
```
See `windows\build\README.md` for details.

### Tray menu
- Send test notification / History / Settings…
- Pause all notifications (checkbox) / Start with Windows (checkbox, writes registry `HKCU\…\Run`)
- Quit

### Icon states
- 🔵 blue "C": connected
- 🟠 orange "C": unread notifications
- 🔴 red "!": disconnected, reconnecting with exponential backoff

---

## 3. Extend to iPhone later (one config line)

ntfy is a standard protocol. Install the official **ntfy** app on iPhone (free on the App Store):
1. Open the app → add a subscription → enter the **same topic**;
2. (If the server uses a token) fill in the token in the app settings;
3. Done. Claude's events now pop on both Windows and iPhone.

> No code change is needed for iPhone — it is simply another ntfy subscriber. The Windows app and iPhone are independent and don't affect each other.

---

## 4. Approve permissions from your phone (optional)

When Claude Code asks for tool permission while you are away from the desk, the request is pushed to your phone with three buttons instead of stalling in the terminal.

```
Claude wants Bash ─▶ PermissionRequest hook (sync, waits up to 600 s)
                      │ you look away -> urgent notification with 3 buttons
                      │ poll <topic>-reply for this request's answer
                      ▼
   ✅ Allow -> the tool runs           ❌ Deny -> Claude gets the reason and changes approach
   💻 Handle in terminal -> the terminal prompt appears at once
   no answer -> the terminal prompt appears as before (never auto-approved)
```

### Requirements
- Claude Code with the `PermissionRequest` hook (tested on 2.1.334).
- The ntfy app on your phone; both iOS and Android render `http` buttons.
- Read-write access for your ntfy user on the reply topic (`install.sh` prints the command).

### Set-up
1. Run `./install.sh` (also the upgrade path), then grant the reply topic:
   ```bash
   docker exec ntfy ntfy access <user> <topic>-reply read-write
   ```
   On public ntfy.sh: reserve `<topic>-reply` and give your token read-write access to it.
2. If ntfy sits behind a reverse proxy / tunnel while `url` in `config.json` is a local address, add `"public_url": "https://<phone-reachable-host>/"` — the buttons are tapped on the phone, so their request starts there.
3. Self-check: `python3 claude_notify_hook.py selftest`
4. End-to-end: `python3 claude_notify_hook.py remote-test`, then tap a button on the phone; the terminal prints what it received.
5. **Start a new Claude Code session** — hooks load at session start (in a running session, review them with `/hooks`).

### Behaviour
- **Default `auto`**: if any session submitted a prompt in the last 5 minutes you are considered at the desk, and permission requests stay in the terminal exactly as before — zero delay. Otherwise the request goes to the phone first and waits up to 5 minutes (`remote.wait_seconds`).
- `mode always` sends every request to the phone first; `mode off` disables it: `python3 claude_notify_hook.py mode auto|always|off`
- In plan mode, approving the plan (`ExitPlanMode`) works from the phone too; the session then continues in manual mode.
- After a phone approval the terminal shows "Allowed by PermissionRequest hook", and Windows gets a short "allowed remotely" notification.
- While the hook waits, the terminal only shows "Thinking…". `Esc` cancels the tool call (the hook is killed, so a late tap on the phone does nothing). At the desk but treated as away? Press `Esc`, send any message — the next request goes straight to the terminal.

### Known limits
- `AskUserQuestion` needs a chosen answer, which allow / deny cannot give, so it always stays in the terminal.
- iOS cannot retract a delivered notification: after a request times out and falls back to the terminal, the old notification with buttons is still on the phone; tapping it does nothing, and a "request timed out" notice says it moved to the terminal.
- The looping alarm on Windows still has to be dismissed by hand (the Windows app is unchanged).

### Security
- Each request carries a one-time `req_id`; only a reply with exactly that id, arriving while the hook is still waiting, is honoured.
- The phone can never say "always allow": the hook never returns `updatedPermissions`.
- Any failure (ntfy down, timeout, internal error) falls back to the terminal prompt — **nothing is ever auto-approved**.
- The buttons must authenticate to ntfy, so **every approval request carries the ntfy token** in its action headers. It is the same token every subscriber already holds, so the trust domain does not change — but do not share the main topic with untrusted devices or accounts. For least privilege, create a second ntfy user that can only write to `<topic>-reply`, put its token in `"reply_token"` in `config.json`, and the main token no longer appears in any notification:
  ```bash
  docker exec ntfy ntfy user add claude-notify-reply
  docker exec ntfy ntfy access claude-notify-reply <topic>-reply write-only
  docker exec ntfy ntfy token add --label=claude-notify-reply claude-notify-reply
  ```
- The preview exists so you can see what you approve; `"remote": {"preview": false}` leaves only the tool name.

---

## 5. Task progress (optional)

| Feature | Default | Effect |
|---------|---------|--------|
| Completion summary | on | the existing "task complete" notification gains one line: `⏱ 14 分钟 · 工具调用 41 · 改动文件 4 · 子代理 3/3 · 任务 7/7` |
| Heartbeat | off | during long tasks, every 15 minutes: `⏳ 进行中 23 分钟 · 工具调用 61 · 最近: Edit` |
| Task-list events | off | `📋 新任务 #7 写测试`, `📋 完成 #7 写测试（5/7）` (includes task titles) |

Heartbeats and task-list events only go to the separate topic `<topic>-progress`: Windows is not subscribed to it and is not affected. To enable:

```bash
# 1. Grant the progress topic (install.sh prints this command)
docker exec ntfy ntfy access <user> <topic>-progress read-write
```
```json
// 2. ~/.config/claude-notify/config.json
"progress": {"enabled": true, "heartbeat_minutes": 15, "summary_in_stop": true, "notify_tasks": false}
```
3. Subscribe to `<topic>-progress` in the phone app (it can be silenced separately).

Only counts and durations are collected: no conversation content and no file paths (only path hashes used for de-duplication).

### Configuration reference

| Key | Default | Meaning |
|-----|---------|---------|
| `public_url` | empty | ntfy address the phone can reach; empty = `url` |
| `reply_token` | empty | token embedded in the phone buttons; empty = `token` |
| `remote.mode` | `auto` | `auto` / `always` / `off` |
| `remote.wait_seconds` | `300` | seconds to wait for the phone, max 570 |
| `remote.away_after_seconds` | `300` | `auto`: no prompt for this long = away |
| `remote.preview` / `remote.preview_chars` | `true` / `200` | truncated command / path preview in the request |
| `progress.enabled` / `progress.heartbeat_minutes` | `false` / `15` | "still running" heartbeat |
| `progress.summary_in_stop` | `true` | append a summary line to the completion notification |
| `progress.notify_tasks` | `false` | push task-list events (with titles) |

---

## 6. Want it fully private? Self-host ntfy (no code change on either side)

Public `ntfy.sh` works out of the box, but messages transit a third party. To keep everything inside your network:

```bash
# Run the single-binary ntfy on the server (Docker example)
docker run -d --name ntfy --restart=unless-stopped \
  -p 8090:80 -v /var/lib/ntfy:/var/lib/ntfy \
  binwiederhier/ntfy serve

# Add HTTPS (nginx/caddy reverse proxy + auth), omitted here
```
Then:
1. Server side: edit `url` in `~/.config/claude-notify/config.json` to `https://your-host:8090` (optionally add an access token);
2. Windows side: set "Server URL" in the settings dialog to the same self-hosted address;
3. For phone approval, when `url` is a local address (e.g. `http://127.0.0.1:8090`): also add `"public_url": "https://<phone-reachable-host>/"`. The approval buttons send their request from the phone, so it must use an address the phone can reach.

**The hook script and Windows code don't change at all** — the endpoint URL is fully configurable.

---

## 7. Troubleshooting

| Symptom | Check |
|---------|-------|
| No notifications on Windows | 1) Is the tray icon blue (connected)? If red, verify server URL/topic; 2) Set `CLAUDE_NTFY_DEBUG=1` to confirm the server printed `posted`; 3) The topic must be identical on both ends |
| Server reports `no topic configured` | `~/.config/claude-notify/config.json` is missing or topic is empty — re-run `install.sh` |
| Toasts don't appear (server confirmed sent) | Is Windows 11 Focus Assist / Do Not Disturb on? Or AppUserModelID not registered → put a shortcut to the exe in Start Menu\Programs; or temporarily switch to `Windows-Toasts` |
| exe blocked by SmartScreen | It's unsigned — click "More info" → "Run anyway"; you can self-sign |
| Notification shows the JSON as text | Already fixed: the server script POSTs to the root `/` (JSON publish mode) — use the latest `claude_notify_hook.py` from this repo |
| `permission_prompt` has no looping alarm | Confirm "Permission request looping alarm" is checked in settings; Focus Assist may suppress the loop |
| Hook slows down Claude | The notification and progress hooks are `async:true` and never block. Only a remote approval waits (for that one tool call), and only when you are judged away; after 570 s at most it falls back to the terminal prompt |
| Approval notification on the phone has no buttons | The ntfy app is too old — update to a version that supports `http` buttons |
| `selftest` says the reply topic is not writable | The `ntfy access … <topic>-reply read-write` grant is missing; run what it suggests and retry |
| At the desk, yet the request goes to the phone | No prompt was submitted for 5 minutes (e.g. you were watching a long task). Press `Esc` and send a message to restore, or use `mode off` |
| Tapped "Allow" on the phone but nothing happened | That request already timed out and moved to the terminal (a "timed out" notice was sent); the old buttons no longer act — handle it in the terminal |
| No progress heartbeats | Check `progress.enabled` is true and `<topic>-progress` is granted and subscribed on the phone |

### Manually inspect ntfy messages (curl poll)
```bash
TOPIC=your-generated-topic
curl -s "https://ntfy.sh/$TOPIC/json?poll=1" | python3 -c "
import sys,json
for l in sys.stdin:
    l=l.strip()
    if not l: continue
    m=json.loads(l)
    if m.get('event')=='message':
        print(m.get('priority'), m.get('title'), '|', m.get('message'))
"
# Expect separate title/priority/tags fields (not the whole JSON shown as text)
```

---

## 8. Project structure
```
claude-notify/
├── README.md
├── server/                      # Linux server side
│   ├── claude_notify_hook.py    # hook entry (thin shim); with arguments: mode / selftest / remote-test
│   ├── claude_notify/           # implementation, zero dependencies (stdlib only)
│   │   ├── hook.py              #   dispatch by event allowlist
│   │   ├── classify.py          #   event classification (title / tags / priority)
│   │   ├── compact.py           #   Stop suppression for compact-summary turns
│   │   ├── remote.py            #   phone approval: PermissionRequest -> button reply -> decision
│   │   ├── progress.py          #   task progress: session state, heartbeat, summary
│   │   ├── presence.py          #   at-the-desk detection (auto mode)
│   │   ├── ntfy.py              #   ntfy client: publish, buttons, polling
│   │   ├── config.py / paths.py / log.py
│   │   └── cli.py               #   mode / selftest / remote-test
│   ├── merge_hooks.py           # idempotent settings.json merge
│   ├── pytest.ini               # run `pytest` inside server/
│   ├── tests/                   # pytest (with an in-memory fake ntfy)
│   └── install.sh               # generate topic, write config, merge settings.json, print ntfy grant commands
└── windows/                     # Windows tray app
    ├── main.py                  # entry; wires config+subscriber+tray
    ├── requirements.txt         # pystray / Pillow / win11toast / requests
    ├── app/
    │   ├── constants.py         # priorities, categories, default config
    │   ├── config.py            # read/write %APPDATA%\ClaudeNotify\config.json
    │   ├── history.py           # thread-safe ring buffer
    │   ├── subscriber.py        # ntfy streaming subscribe + reconnect + heartbeat watchdog
    │   ├── notifier.py          # win11toast leveled toast
    │   ├── tray.py              # pystray tray / menu / icon states
    │   ├── settings_dialog.py   # tkinter settings GUI
    │   ├── history_dialog.py    # tkinter history view
    │   └── autostart.py         # registry autostart
    └── build/
        ├── ClaudeNotify.spec    # PyInstaller onedir
        ├── build.bat            # one-click build
        └── README.md
```

## Security notes
- The topic is generated with `openssl rand` (unguessable); on public ntfy it acts as a password — **don't leak it**.
- `config.json` is chmod 600; an optional access token adds authentication (recommended for self-hosting).
- By default notifications contain no code/secrets/paths — even if the topic leaks, only "Claude finished / awaits input on project X" is exposed. Remote approval is the exception: its request carries a truncated command / path preview (can be switched off), and **its buttons carry the ntfy token** — the same one every subscriber already holds, but do not share the main topic with untrusted devices; for least privilege use a dedicated `reply_token` that can only write to the reply topic.
- Remote approval only honours a one-time reply with an exactly matching id while the hook is still waiting; every failure falls back to the terminal prompt and nothing is ever auto-approved.
- `install.sh` only **merges** into your `settings.json`; on parse failure it backs up to `.bak` first and never overwrites other config.
