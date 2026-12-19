<div align="center">

<img src="site/app/src/assets/bond-observatory-icon.svg" width="88" height="88" alt="Bond Observatory Logo" />

# Bond Observatory（信用事件行情图览）

**本地优先的信用债投研桌面终端**

一站式整合信用债 **DM 逐笔成交 / 每日估值**、**Wind 银行间日量价** 与 **中债基准曲线**——从选券采集、行情量价对比、筹码分布复盘，到自选方案保存、中文 Excel 导出与只读 AI MCP 接入，全部在本地 SQLite 中完成。

[![Release](https://img.shields.io/github/v/release/jarvislee90s-dot/bond-observatory)](https://github.com/jarvislee90s-dot/bond-observatory/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/jarvislee90s-dot/bond-observatory/total)](https://github.com/jarvislee90s-dot/bond-observatory/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-blue)](https://github.com/jarvislee90s-dot/bond-observatory/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[核心亮点](#为什么是-bond-observatory) · [功能一览](#功能一览) · [界面预览](#界面预览) · [快速开始](#快速开始) · [AI / MCP 接入](#ai--mcp-只读接入opencode-等) · [更新日志](CHANGELOG.md)

<br />

<img src="docs/images/01-market-and-volume.png" width="880" alt="Bond Observatory 行情比较与量能视图" />

</div>

---

## 为什么是 Bond Observatory

- **开箱即用，免配 Python 环境**——基于 [Tauri v2](https://v2.tauri.app/) + [React 19](https://react.dev/) + 内置 PyInstaller Sidecar 打包为原生 Windows / macOS 安装包；冷启动内置 24 只信用债样本库与 2027 兜底日历，打开即看。
- **口径透明，不糊弄人**——严格区分到期收益率（`YTM`）与行权收益率（`YTE`）、存续余额统一换算为「万元」、银行间 `NO_TRADE`（确认无成交）不误报缺数，数据来源与插值锚点全部可溯源。
- **把复杂组合存成「自选方案」**——选券、基准曲线、观察窗口、行情参数、自定义图例分组与筹码多组配置一键保存快照，附带名称、时间与研究注释，支持置顶、检索与单方案 JSON 分享给同事。
- **人机两用的统一导出**——支持自由多选/单选任意业务表导出 `.xlsx`，自动生成 **中文 Sheet 名 + 第 1 行中文表头 + 第 2 行英文变量名 + 「字段字典」工作表**（含数据源、单位与口径说明），既适合人工复核，也能无损导回或喂给脚本。
- **本地活库直连 AI（零 API Key 门槛）**——内置只读 SQLite MCP Server 与 3 套投研 Skill 模板；在「设置」一键复制配置接入 OpenCode 等外部 Agent，免配 API Key、免装本地 Skill，且内核级只读白名单保护绝不写坏数据。
- **数据完全留在自己硬盘**——支持自定义存储目录（如迁移到 `D:` / `E:` 盘）与 SHA-256 逐字节安全校验迁移，自动保留旧目录备份。

---

## 功能一览

| 模块 | 核心能力 |
| :--- | :--- |
| 📈 **分析看板** | 公共配置选券（支持 5 万券级分页检索与流动性排序）、行情比较（净价 / 收益率 / 中债利差、散点 / 箱线 / 中位数、PCHIP 插值、悬停浮窗与动态参考线）、量能柱状图（换手率 / 成交面额 / 相对放量 + MA5/MA10 浮窗）、同日比较与逐笔明细。 |
| 🧱 **筹码分布** | 单券日均价与分档筹码峰图（VWAP、主峰、90% 成交区间、筹码龄新旧分层、95% 主区间聚焦），以及多券分组独立观察窗口对照。 |
| 📌 **自选方案** | 看板右上角一键「保存快照」（支持覆盖更新 / 另存为、按需勾选子页），独立「自选方案」管理页支持搜索、置顶、一键恢复（含缺失券级联清洗提示）、编辑、复制与单方案 JSON 导入/导出分享。 |
| ⬇️ **数据导入** | 按发行人关键词检索或批量粘贴代码圈定名单，执行前只读风险与耗时预估；支持 `DM + Wind` 完整模式与 `仅 DM` 极速模式、断点续传、风控人工接管（`PAUSED_CAPTCHA`）及 Wind 标准模板补数。 |
| 🗂️ **数据集浏览器** | 6 张债券子表 + 3 张公共参考表分页检视、动态排序与日期过滤；统一「导入 / 导出数据」抽屉（默认推荐 `.xlsx` 双行中英表头 + 字段字典，原生「另存为」与打开文件夹）、`.sqlite` 团队数据包差量合入。 |
| ⚙️ **设置与 AI MCP** | 双皮肤切换（`claude-paper` / `codex-crisp`）、自定义存储目录与 SHA-256 安全迁移、DM 浏览器缓存清理、12 张本地表中文化行数概览、中债曲线直拉、以及 **AI / MCP 只读接入一键复制**。 |

---

## 界面预览

### 1. 行情比较与量能视图
同一时间轴叠加多只债券与中债基准曲线，支持中位数 / 箱线 / 散点切换、PCHIP 插值、自定义图例分组及跟随式悬停浮窗。

<img src="docs/images/01-market-and-volume.png" width="880" alt="行情比较与量能视图" />

### 2. 筹码分布（单券 & 分组对照）
展示成交面额在各价格档位的分布峰形，自动计算 VWAP、主峰与 90% 成交区间，支持按筹码龄分层着色与多分组并排对比。

<img src="docs/images/02-chips-distribution.png" width="880" alt="筹码分布视图" />

### 3. 数据导入与采集预估
通过发行人检索或批量粘贴快速圈定券池，执行前展示动作统计与耗时预估，支持断点续传与无 Wind 优雅降级。

<img src="docs/images/03-data-import.png" width="880" alt="数据导入与采集方案" />

### 4. 本地数据集浏览器与统一导出
逐券查阅 6 张原始工作表与 3 张公共参考表，统一导出带中文表头与字段字典的 Excel，或用 `.sqlite` 数据包在团队间无损流转。

<img src="docs/images/04-dataset-browser.png" width="880" alt="本地数据集浏览器" />

### 5. 账号配置、自定义存储与 AI / MCP 只读接入
一站式管理本地数据库目录迁移、DM / Wind 数据源连接状态，以及一键复制 OpenCode MCP 配置。

<img src="docs/images/05-settings-and-mcp.png" width="880" alt="账号配置与 MCP 只读接入" />

---

## 快速开始

### 方式一：直接下载安装包（推荐）

前往 [Releases 页面](https://github.com/jarvislee90s-dot/bond-observatory/releases/latest) 下载对应平台安装包：

- **Windows (x64)**：`Bond Observatory_*_x64-setup.exe` 或 `.msi`
- **macOS (Apple Silicon)**：`Bond Observatory_*_aarch64.dmg`

安装后直接打开即可浏览内置样本库；如需拉取自己的新债券数据，在「设置」页配置 DM 账号（Windows 下如需银行间日量价，本机需已安装并登录 Wind Excel 插件）。

> 首次打开提示「未签名应用」时：Windows 点击「更多信息 → 仍要运行」；macOS 在「系统设置 → 隐私与安全性」中允许打开。

### 方式二：从源码运行（开发者）

环境要求：Python 3.12、Node.js 22、Rust（1.77+）。

```powershell
# 1. 创建 Python 虚拟环境并安装后端依赖
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 安装前端依赖
npm --prefix site/app ci

# 3. 编译本地 Python Sidecar
npm run sidecar:build

# 4. 启动 Tauri 桌面端开发模式
npm run tauri:dev
```

---

## AI / MCP 只读接入（OpenCode 等）

Bond Observatory 内置了零外部依赖的 **只读 stdio MCP Server**，并自带 3 套投研分析 Skill（`bond_liquidity_review`、`credit_spread_comparison`、`workspace_quick_brief`）。

1. 打开桌面端 **「设置」→「AI / MCP 只读接入（OpenCode 等）」**；
2. 点击 **「一键复制 OpenCode MCP 配置」**；
3. 粘贴到你的 `opencode.json` 的 `mcp` 字段中即可生效——**无需配置额外 API Key，也无需手动拷贝 Skill 文件**。

MCP 提供的 7 个只读/导出工具：
- `list_tables` / `get_schema_dictionary`：查看表结构、中英文字段、单位与口径警告
- `list_saved_workspaces`：直接读取你在软件里保存的「自选方案」
- `run_readonly_sql`：内核级 `?mode=ro` + `set_authorizer` 白名单保护（仅允许 9 张业务表与 `schema_meta`，自动拦截写操作与超长查询）
- `export_query_to_xlsx`：将分析结果直接导出为带双行中英表头的 Excel（禁闭在 `<data_dir>/exports/` 目录内）
- `list_skills` / `get_skill`：按需拉取内置投研分析方法与报告模板

---

## 路线图

- [x] **v0.1.0**：Windows / macOS 原生桌面客户端、DM + Wind 增量采集与模板补数、分析看板与筹码分布、自定义存储安全迁移、统一中文 Excel 导出、自选方案保存与恢复、只读 SQLite MCP 工具层。
- [ ] **后续规划（[#2](https://github.com/jarvislee90s-dot/bond-observatory/issues/2)）**：极简终端 Agent Harness 封装、桌面端内嵌 AI 投研对话台、云端公开只读版与一键同步。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
