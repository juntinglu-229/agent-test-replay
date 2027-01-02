# 架构与目录

```mermaid
flowchart TB
 UI[Local web UI] --> HTTP[Loopback qa_console.py]
 HTTP --> REG[Existing registration and durable request binding]
 REG --> Q[Registered queue and process recovery]
 Q --> T[Reservation / order synthetic target]
 T --> QA[Independent business checker]
 QA --> DB[Per-run SQLite and bounded export]
 DB --> C[Strict pair comparator]
 C --> R[Read-only preview / explicit reproduction]
 R --> REG
 C --> B[Paired JSON]
 C --> A[Separate three-anchor receipt]
```

- `scripts/qa_console.*`: 已发布工作台，不在交付中修改。
- `scripts/qa_compare.py`, `scripts/qa_reproduce.py`: 不变的配对、独立验证及明确授权复现。
- `platform/src/agent_reliability_poc/`: 固定任务、租约、幂等、恢复、真实 QA；独立平台及旧入口。
- `src/agent_test_replay/`: 原 V5/V4 记录、重放、缩减和独立约束。
- `samples/`, `platform/fixtures/`: 原创、有限合成输入，保留字节冻结契约。默认 UI 无需载入外部文件。
- `scripts/delivery_launcher.py`, root `start.cmd`, `health.cmd`, `stop.cmd`: 仅 Windows 交付包装；由拥有者控制标记停止，复用真实 `serve` 上下文。
- `assets/screenshots/`: 本次独立合成实际运行截图；无浏览器账户信息或外部素材。
- `docs/`, `docs/archive/`: 当前指南与旧预注册计划归档；未迁移任何运行和测试文件。
- `evidence/`: 原有小型公开合成基线供复现；较大私有原始证据不随 ZIP。
- `workbench-data/`: 运行时生成、忽略，ZIP 不包含。

所有进程和 HTTP 只运行在本机环回。可选 Policy 应用与 PocketBase 历史回归通过已有固定文档自备，不随默认演示启动。
