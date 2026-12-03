# -*- coding: utf-8 -*-
"""claude-notify 服务端钩子包：Claude Code → ntfy 通知桥（零第三方依赖，仅标准库）。

模块一览：
  paths     所有落盘位置（可用环境变量 CLAUDE_NTFY_HOME 整体重定向）
  config    读取 config.json，缺失字段用默认值补齐
  log       调试日志（stderr）与事件元数据（events.log）
  classify  事件分类 → 标题 / tags / 优先级 / 正文
  compact   compact 摘要回合的 Stop 抑制
  ntfy      ntfy 客户端：发布、回传按钮、轮询
  remote    PermissionRequest：把授权请求交给手机回答
  progress  任务进度：会话状态、心跳、摘要
  hook      钩子入口：按事件白名单分发
  cli       命令行子命令：mode / selftest / remote-test
"""
