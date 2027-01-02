# 第三方材料与分发边界

## 本 ZIP 实际包含

本仓库已发布自有项目源、测试、原创合成 fixtures、原有小型公开实验记录、文档、新生成的本机合成 UI 截图和交付脚本。未发现仓库自身已有 LICENSE/NOTICE，因此不新增、解释或改变项目许可；公开可访问不等于授予第三方再分发权限。这里不是法律意见。

不打包 Python、Edge、Playwright 浏览器、虚拟环境、pip 依赖、外置 Policy 项目、第三方历史服务二进制或源码、真实业务数据、政策 PDF、原始运行 DB 或日志。依赖由用户独立获取；未审计所有可能的传递依赖分发授权，不把本包称为完整第三方发行版。

| 直接依赖（本机核版本） | 许可与官方源 | 本包范围 |
|---|---|---|
| psutil 7.0.0 | BSD-3-Clause · [官方 LICENSE](https://github.com/giampaolo/psutil/blob/master/LICENSE) | 默认启动/进程归属依赖，仅清单 |
| FastAPI 0.136.3 | MIT · [官方 LICENSE](https://github.com/fastapi/fastapi/blob/master/LICENSE) | 原平台可选运行/测试，仅清单 |
| Uvicorn 0.49.0 | BSD-3-Clause · [官方 LICENSE](https://github.com/Kludex/uvicorn/blob/main/LICENSE.md) | 原平台可选运行/测试，仅清单 |
| pytest 8.3.4 | MIT · [官方 LICENSE](https://github.com/pytest-dev/pytest/blob/main/LICENSE) | 测试，仅清单 |
| httpx 0.28.1 | BSD-3-Clause · [官方 LICENSE](https://github.com/encode/httpx/blob/master/LICENSE.md) | 测试，仅清单 |
| Playwright Python 1.60.0 | Apache-2.0 · [官方 LICENSE](https://github.com/microsoft/playwright-python/blob/main/LICENSE) | 可选浏览器验收，仅清单 |
| Python 3.11+ / 本机 Edge | 用户预安装，适用其原许可和供应商使用条款 | 不分发解释器或浏览器 |

上述许可由已安装 package metadata 与官方许可文件核对。MIT/BSD 分发时通常要求保留许可/版权/免责告知；BSD-3-Clause 另有不背书条件。Apache-2.0 分发时有保留许可、必要声明及修改告知等条件。若将来另行分发依赖，须重新按其版本及完整依赖树审核，此 ZIP 不复制其代码、二进制或许可文本。

## PocketBase 已知回归（可选、自备）

- [官方讨论 #4704](https://github.com/pocketbase/pocketbase/discussions/4704)，[0.22.7 官方发布](https://github.com/pocketbase/pocketbase/releases/tag/v0.22.7)，[0.22.8 官方发布](https://github.com/pocketbase/pocketbase/releases/tag/v0.22.8)。已知历史业务查询回归，不是新发现、安全漏洞或当代部署建议。
- 精确上游源码两提交 `ac76166cb2deb725ab98f92f43a7144127e9e345` 和 `8264ead4debff819275b3625679a6627abafb636` 的官方 [0.22.7 MIT LICENSE](https://github.com/pocketbase/pocketbase/blob/ac76166cb2deb725ab98f92f43a7144127e9e345/LICENSE.md) / [0.22.8 MIT LICENSE](https://github.com/pocketbase/pocketbase/blob/8264ead4debff819275b3625679a6627abafb636/LICENSE.md) 已审核。MIT 复制/分发仍需保留原版权许可告知；本包不分发任何 PocketBase 源/二进制或原始 DB，只保留本项目原创测试 runner、固定 issue/版本/官方 SHA 文档、复现命令。未审核其所有二进制内间接依赖的再分发条款，所以不将下载资产捆绑。
- 用户只有在显式运行既有 `scripts/fetch_pocketbase_assets.py` 时才下载固定官方文件并核验哈希，不自动安装或执行；另按 [现有运行指南](POCKETBASE-REGRESSION.md) 在本机隔离运行。
- Policy 可选固定所有者项目自备独立checkout，仅受限历史合成咨询输入；不分发其内容或资格材料。默认交付不需要外置源或模型。
