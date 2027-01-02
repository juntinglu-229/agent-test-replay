# 验收证据索引

## 本次交付可直接查看

| 内容 | 位置 |
|---|---|
| 实际桌面/移动合成工作台 | [桌面首页](../assets/screenshots/desktop-first.png), [桌面对照](../assets/screenshots/desktop-compare.png), [手机首页](../assets/screenshots/mobile-first.png), [手机对照](../assets/screenshots/mobile-compare.png) |
| 合成固定输入 | [`samples/`](../samples/), [`platform/fixtures/`](../platform/fixtures/) |
| 原 V5 冻结实验 | [小型公开合成证据](../evidence/v5/README.md), `python -B evidence/v5/verify_final_evidence.py` |
| 原 V3/V4 基准 | [V3](../evidence/v3/benchmark-v3.md), [V4](../evidence/v4/benchmark-v4.md)；受控合成场景，非生产检测率 |
| 真正上游已知历史回归 | [PocketBase 复现说明](POCKETBASE-REGRESSION.md)，官方资产另下载、SHA 固定，不随 ZIP |
| 独立真实 Policy 联调 | [Policy](POLICY-INTEGRATION.md)，需要独立固定源，自备不随 ZIP |

## 已发布业务基线（非本次包装新增功能）

基线 `2ef01e869a26692d596c359858576a0b35188384` 实测 LF 346 Python (69+218+59), 63 Edge 动作及实际不同成对包+错误独立回执零任务。218 项较大私有原证据 manifest 的 SHA-256 `19a08d73d34c87c411c58bfaae2929796ce55523e8ab50ce62af065a256786e1`，报告 SHA `37da46955ddff1a15a1830593aff17eaaf46c09cc6069589c1c723f11adba690`（原数据不随 ZIP；SHA 不是对外下载地址或签名）。前一阶段另有 59 项 CRLF 专项；本次交付不承诺 Linux、生产规模或任意外部服务。

本次截图来自该基线不变的真实合成运行。可重新生成全部交付演示证据：预先安装 Python/psutil，另需 Playwright 与已安装 Edge；启动新独立实例，然后运行 `python -B scripts/delivery_smoke.py --url http://127.0.0.1:8908 --out workbench-data/delivery-smoke --edge <installed-msedge.exe>`，它只执行两个本机固定合成实例并独立核验成对包。实际运行输出、临时 DB/日志/control 文件一律不随 ZIP。交付 ZIP 的外置验收记录包含压缩包 SHA、解压重验及结果，与源码分开。
