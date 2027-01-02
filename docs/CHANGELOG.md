# 交付变更与回退

## 2027-01-03 · 交付包装

仅重新组织 README、指南、图示、验收索引、合成实际截图、新 Windows 启停/健康包装和可选本地浏览器验收脚本。未更改业务/前端功能、原验证契约、原 fixtures、旧启动入口或原运行路径。原 README 保存于 `docs/archive/README-2ef-original.md`，六份无运行依赖的旧预注册计划原字节归档于 `docs/archive/`，当前指南与运行/测试 fixture 保留原路径，不删除原证据。

## Published rollback: 2ef01e869a26692d596c359858576a0b35188384

独立回执交接：明确单独下载三锚回执、可适用/不适用状态、客户端严格回执输入，后端不改；早期跨工作区版本 `6781c03`，配对 `4c30014`，QA Console `7b0c2d9`，PocketBase `b8b38dc`。历史细节见原 README 与各阶段文档。回退请在另一个干净目录检出精确提交；不要覆盖运行中目录或原数据库。Windows git checkout 使用 `core.autocrlf=false` 保留冻结原始 fixture 字节。
