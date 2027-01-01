# V5 本地 HTTP / 多工具 Agent 轨迹演示

## 边界

本候选版本在独立目录运行。工作台固定绑定 `127.0.0.1:8766`，其内置合成预约服务绑定另一个本机临时端口；状态仅在内存中，运行记录位于候选目录 `workbench-data/v5-workbench.db`。不会调用模型，不访问外网，不接受认证配置，不应把真实写入型或生产服务选作测试目标。OpenAPI JSON 在本地解析，`$ref`、认证、外部主机、重定向、非白名单 HTTP 头和大请求均拒绝。

## 启动与健康检查

在候选目录的 PowerShell 执行：

```powershell
.\start-v5-workbench.ps1
.\check-v5-workbench.ps1
```

启动脚本只设置当前 PowerShell 进程的 `PYTHONPATH`，启动 `127.0.0.1:8766`；不会更改系统策略。若当前 PowerShell 策略阻止脚本，可直接用模块入口启动，无需更改策略：

```powershell
$env:PYTHONPATH = 'src'
python -m agent_test_replay.http_workbench --port 8766 --db workbench-data/v5-workbench.db
```

然后另开终端访问 `http://127.0.0.1:8766/health`。

## 真实合成事故

内置正常与故障目标共用同一 OpenAPI。无模型确定性 Agent 实际调用库存查询、预约创建、按真实 HTTP 503 条件重试和最终库存查询工具。预约重试复用原 tool_call_id；轨迹保存每次工具调用的参数、返回、顺序、事件 ID 与最终业务状态。正常目标返回同一个预约结果；故障目标错误地再次占位并返回 HTTP 201。独立约束检查器观察重试状态码和最终占用数，生成稳定约束指纹。回放使用实际捕获的操作序列，缩减后保留三步因果链。当前证据只证明该合成服务中存在重复副作用，无法区分 Agent 重试策略与目标工具幂等契约的责任，因此根因报告 UNKNOWN。

报告分类将 HTTP 状态违规与业务状态约束分开，并列出触发操作对应的实际 event_id。没有模型输出，所以不对模型/调用顺序错配作判断；任何没有足够轨迹证据的根因均不猜测。

## 可复现包

工作台执行失败后点击“导出可重放 JSON”。包包含版本、目标和场景、预期状态/指纹与命令。独立重跑时，先运行合成服务：

```powershell
$env:PYTHONPATH = 'src'
python -m agent_test_replay.http_cli serve --port 8767
```

另一个终端按导出包中的命令运行，例如：

```powershell
python -m agent_test_replay.http_cli replay replay-<run-id>.json --base-url http://127.0.0.1:8767/faulty
```

只有结果状态和稳定约束指纹都相同时，命令退出码为 0。该基准服务只实现预约示例的合成端点。

## HTTP 适配契约

新增目标须由用户明确选择 loopback 基础 URL，再导入自包含 OpenAPI 3.x JSON 或手工编辑受限的规范。当前适配器支持路径/查询参数、JSON 请求/响应、前序 JSON 字段引用（`$from`）及三类约束：HTTP 状态、JSON 字段等值、JSON 字段跨操作差异。操作字段固定为 endpoint、参数、依赖、tool_call_id 和工具名。当前不支持任意 header、认证、外部服务、异步流、WebSocket、文件上传下载、Schema `$ref`、OpenAPI YAML、OAuth 或跨主机回调。基于安全边界和无凭据设计，不宣称适配所有 OpenAPI。

## 复现与验证

```powershell
$env:PYTHONPATH = 'src'
python -m pytest -q tests/test_http_contract.py tests/test_http_workbench.py
python -m pytest -q
python -m compileall -q src tests
```

实测数字与浏览器截图只记录在 `evidence/v5`，不把基准服务的受控结果推广为任意生产系统收益。V2/V3/V4 与既有真实模型 0/30 结果均保留。

## Public repository evidence

The original local screenshots and internal logs are intentionally not checked in. See [recorded synthetic evidence](../evidence/v5/README.md). Re-run the portable browser utility to create fresh screenshots in an ignored artifacts directory.


## Local write and restart semantics (publication hardening)

The workbench listens only on 127.0.0.1. A request must carry the exact local Host and bound port. A POST must be UTF-8 JSON; browser Origin must equal that Host origin and browser Fetch Metadata must be same-origin. A native local JSON client may omit browser-only headers. Cross-origin or non-JSON requests are not dispatched. The workbench is not an authorization service.

The built-in reservation IDs are reserved; an unchanged built-in registration may be saved, but to edit its configuration use a distinct custom ID beginning with http-. Historical built-in replay/shrink changes only the ephemeral connection URL to the current internal service, not the recorded contract or stored original run. Custom target history keeps its original URL and contract even if the saved registration changes.

Built-in export instructions start the synthetic reservation CLI service and deliberately select its normal/faulty path. For a custom export, start the original controlled service at the recorded loopback URL, save the package using the shown filename, and execute the emitted replay command. The command uses the recorded target and does not silently substitute the reservation demo. The CLI accepts an explicit validated loopback override when deliberately required.
