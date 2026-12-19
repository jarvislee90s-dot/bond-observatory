# 更新日志（Changelog）

本项目遵循语义化版本规范，记录每个正式版本的主要功能变更与修复。

## [0.1.0] - 2026-12-20

首个面向 Windows 与 macOS 的原生桌面端正式发布版本（Tauri v2 + React 19 + 内置 Python Sidecar）。

### 新增功能
- **开箱即用桌面端（Windows / macOS）**：内置 PyInstaller 单文件 Sidecar、24 只信用债黄金样本库与 2027 兜底日历，零 Python 环境冷启动即用；全端换装新版品牌 Logo 与双皮肤（`claude-paper` / `codex-crisp`）。
- **分析看板与筹码分布**：
  - 支持公共配置选券（5 万券级按需分页、流动性与多维排序）、行情比较（净价 / 收益率 / 中债利差、散点 / 箱线 / 中位数、PCHIP 插值）、量能分析（换手率 / 成交面额 / 相对放量 + MA5/MA10）与同日比较。
  - 筹码分布新增规整价格轴、VWAP / 主峰 / 90% 成交区间卡片、筹码龄分层着色、95% 主区间聚焦与多券分组对比。
  - 全面补齐行情主图（邻近拾取 + 动态竖向参考线）、量能柱/均线与筹码日成交面额柱状图的自定义悬停浮窗。
- **看板自选方案保存与恢复**：
  - 看板右上角常驻「保存快照」弹窗（覆盖更新 / 另存为、名称、注释、按需勾选子页与未保存改动提示）。
  - 左侧新增独立「自选方案」管理页，支持检索、置顶、一键恢复（含缺失券/曲线级联清洗提示）、编辑、复制及单方案 JSON 导入/导出分享；持久化至 `saved_workspaces.json` 并随存储迁移自动同步。
- **DM + Wind 可控数据采集**：
  - 发行人关键词检索与批量粘贴 5 条去向追溯、执行前风险与耗时预估、`DM + Wind` / `仅 DM` 双模式、断点续传、人工风控接管（`PAUSED_CAPTCHA`）与 Wind 标准模板补数。
  - 完整适配 Windows 实机（DPAPI `ctypes` 安全封装与线程安全初始化、Excel COM 错误码识别、可见登录窗口、多版本 Excel 与 Wind 加载项探测）。
- **自定义存储目录与安全迁移**：
  - 支持 `BOND_OBS_DATA_DIR` > `storage.json` > 默认目录三级解析；Rust 异步主导停库、SHA-256 逐字节校验迁移/切换、自动重启与失败自愈，保留旧目录备份并支持一键清理 DM 浏览器缓存。
- **统一数据导出与团队数据包流转**：
  - 收敛至「导入 / 导出数据」统一抽屉，默认推荐 `.xlsx`，支持自由勾选多张/单张工作表、中文 Sheet 名、第 1 行中文表头 + 第 2 行英文变量名及「字段字典」工作表（可无损回导）；桌面端调用原生「另存为」对话框并支持「打开所在文件夹」。
  - 设置页「本地数据表概览」全面中文化并标注数据源徽章。
- **本地 SQLite 只读工具层与内置 Skill MCP**：
  - 复用 `bond-observatory-sidecar mcp` 子命令提供零外部依赖的 stdio MCP Server，暴露 7 个只读/导出工具（含 `list_saved_workspaces`）及 3 套内置投研 Skill（`bond_liquidity_review`、`credit_spread_comparison`、`workspace_quick_brief`）。
  - 强制 `?mode=ro` + `PRAGMA query_only = ON` + `set_authorizer` 表白名单 + 超时中断 + 导出目录禁闭与公式注入转义；设置页支持一键复制 OpenCode MCP 配置。
- **CI / Release 自动化流水线**：新增 `ci.yml`（前端 + Python + Linux/Windows Rust 矩阵）、`release.yml`（双平台自动打包 Sidecar + Tauri 安装包发布）与 `stale.yml`。
