# Agent Test Replay · QA Studio

**本机可复现的 Agent/API 回归验证工作台：运行、定位、对照故障，导出可独立核验的证据。**

**本地入口：[http://127.0.0.1:8908/](http://127.0.0.1:8908/) · Windows 30 秒启动（已有依赖时）**

先确认 Python 3.11+ 可用；如尚未安装 `psutil`，手动运行 `python -m pip install -r requirements-delivery.txt`（仅此安装需要软件包来源，程序不会自动联网安装）。解压后双击 **`start.cmd`**，保持窗口开启，在浏览器打开上述 URL。默认两个固定合成目标无需账号、密钥、模型、Policy 数据或 PocketBase 下载。

**三步演示：** 正常运行 → 同条件故障注入 → A/B 对照与独立回执。

<img src="assets/screenshots/desktop-first.png" width="680" alt="实际本机桌面工作台：受控合成目标与执行入口">

```powershell
.\start.cmd                   # 默认 8908
.\health.cmd                  # 只核本目录拥有的真实服务
.\stop.cmd                    # 只发送该服务的停止标记
# 端口占用？三命令统一指定一个空闲端口：
.\start.cmd --port 8910
.\health.cmd --port 8910
.\stop.cmd --port 8910
```

### 3 步体验

1. 选择「订单库存与账本」→「正常幂等」，开始真实测试；独立 QA 应通过。
2. 同目标同参数（容量 8、数量 3）选择「注入重复副作用」，再次运行；独立 QA 应阻断，数量 3→6 等业务结果可见。
3. 在「运行对照」选择正常 A / 故障 B，生成对照并分别保存成对证据与独立核验回执。回执需要通过可信独立渠道另行核对保存；另一工作区可导入两文件、先做零执行预览，再显式运行两条独立验证。

[3 分钟演示脚本](docs/DEMO-3-MIN.md) · [实际桌面对照](assets/screenshots/desktop-compare.png) · [实际手机对照](assets/screenshots/mobile-compare.png) · [手机首屏](assets/screenshots/mobile-first.png)

## 功能和架构

- 固定注册预约/订单两个合成业务目标，真实本地队列、多进程 worker 与租约接管；稳定业务不变量、独立 QA、真实执行证据。
- V5 受限本地 HTTP/OpenAPI 与确定性工具 Agent 记录、重放、依赖感知缩减；不承诺通用任意 Agent 检测。
- 同条件或受控故障对照、可核验 JSON、被选中证据绑定、跨工作区受限正常/故障复现；回执无签名，不从原包自行生成预期锚。
- 已核验固定故障提供 [找同条件正常对照](docs/QA-TRIAGE.md)：从最近历史严格选取最新正常基线，用户核对后生成只读对照；没有相同条件时可明确预填正常参数并保留原故障只读回指，必须用户另点开始，不自动创建任务。
- 可选独立本地真实 Policy 应用与已知 PocketBase 0.22.7→0.22.8 历史回归。默认离线演示不包含或自动启动这些第三方/外置应用。 已验证 PocketBase 历史报告可导出十项完整跨版本证据与独立回执，离线重算已知回归、八个控制与公平请求预算，不重新执行历史版本。

```mermaid
flowchart LR
  U[Browser QA Studio] --> C[Loopback QA Console]
  C --> Q[Durable registered queue]
  Q --> W[Worker and lease recovery]
  W --> T[Fixed local synthetic target]
  T --> V[Independent QA]
  V --> E[Bound local SQLite evidence]
  C --> P[Pair compare and preview]
  E --> P
  P --> X[JSON + independently preserved anchors]
  P --> Q
```

[架构和目录说明](docs/ARCHITECTURE.md) · [完整历史能力与原始入口](docs/archive/README-2ef-original.md) · [V5](docs/V5-local-http-agent-replay.md) · [平台](platform/README.md) · [配对](docs/QA-COMPARE.md) · [复现](docs/QA-REPRODUCE.md)

## 测试验收与复现

已发布业务基线 `2ef01e869a26692d596c359858576a0b35188384` 实测 LF 346 Python（69 V5、218 平台、59 专项）、63 Edge 动作与实际错配零任务。交付仅包装和文档，不改原业务界面、执行器、后端契约、样例或冻结证据。下面是本机复测命令（测试依赖需提前安装）：

```powershell
python -m pip install -r requirements-test.txt -r platform/requirements-test.txt -r requirements-delivery.txt
python -B -m pytest -q tests
python -B -m pytest -q platform/tests
python -B -m pytest -q scripts/test_pocketbase_study.py scripts/test_policy_workbench.py scripts/test_qa_compare.py scripts/test_qa_console.py scripts/test_qa_reproduce.py
# 可选真实浏览器测试（另需 Playwright 和已安装 Edge，先启动独立新工作区）
python -m pip install -r platform/requirements-browser.txt
python -B scripts/delivery_smoke.py --url http://127.0.0.1:8908 --out workbench-data/delivery-smoke --edge <installed-msedge.exe>
```

[验收证据索引、SHA 和命令](docs/EVIDENCE-INDEX.md) · [交付变更与回退](docs/CHANGELOG.md) · [依赖/第三方授权](docs/THIRD-PARTY.md)

## 限制、常见问题

- **为什么政策与 PocketBase 未连接？** 默认 ZIP 不包含外置应用、源码、旧数据库或官方二进制；只演示真正的本地合成业务。可在自有且独立的固定版本工作区按 [Policy 联调](docs/POLICY-INTEGRATION.md)、[PocketBase 已知回归](docs/POCKETBASE-REGRESSION.md) 文档复现。后者是已知历史 issue，不是新发现或安全漏洞利用。
- **打不开网页？** 看 start 窗口是否显示 8908 URL，再运行 health；缺 Python/psutil 会明确拒绝，程序不自动安装。若已占用，请更换空闲端口，不杀原占用进程。不要开放公网。
- **怎么退出和保留记录？** 运行同目录同端口 `stop.cmd`，等待 start 窗口退出。已完成合成历史保存在该解压目录 `workbench-data/delivery/<port>/data`，不在源 ZIP。健康/停止核对拥有者 PID、进程创建时间、脚本及实际监听；不杀未知进程。信任本地控制目录，并非对抗同账户恶意进程的认证。强制终止或重启后，可在确认端口空闲时重新启动；不会自动重跑已接受的历史。
- **能证明生产可靠性吗？** 不能。独立 QA 和哈希锚是受限、未签名的本地证据。真实大规模、Linux、任意在线业务以及任意 Agent 仍未验。输入只用原创合成案例，不提交实际用户数据。历史 Policy 不表示当前资格。
- **回退？** 保留旧解压目录和原 Git 版本，新的交付包装不迁移或重写旧库。需要原版本时在另一个目录检出 `2ef01e8`（保留 LF 原始 fixture 字节），使用其 [原入口文档](docs/archive/README-2ef-original.md)，不要覆盖正在运行的目录。现存业务、旧启动脚本照旧。
