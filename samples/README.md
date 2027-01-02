# 原创离线合成样例

默认 [QA Studio](../README.md) 的两个固定合成目标无需导入文件、模型或密钥。下面是已存在且保持原字节的历史 V4/V5 样例，不包含真实用户数据：

- [正常订单](late_payment_normal.json)、[故障订单](late_payment_fault.json)、[含噪声故障](late_payment_noisy_fault.json)：订单生命周期的固定测试序列。
- [正常文档](document_normal.json)、[故障文档](document_fault.json)、[含噪声故障](document_noisy_fault.json)：合成文档 REST API 场景。
- [预约工具 OpenAPI](reservation-tools-openapi.json)：V5 的受限本机工具接口，详见 [V5 使用指南](../docs/V5-local-http-agent-replay.md)。
- [固定预约正常](../platform/fixtures/replay-reservation-normal.json)、[固定预约故障](../platform/fixtures/replay-reservation-fault.json)、[P1 固定实验计划](../platform/fixtures/p1-plan.json)、[冻结源清单](../platform/fixtures/source-manifest.json)：原平台依赖，不能改换行或移动。

样例中的故障为受控注入。不要将示例中历史临时端口直接当成现有实际服务；按各指南明确使用自有新本机目标。
