# 信用事件行情图览

Bond Observatory 用于回看信用债的成交、估值、换手和价格分布。网页面向日常研究，Excel 保存同一批发布数据，便于复核和继续分析。

[打开正式站](https://bond-observatory.pages.dev/) · [阅读产品说明书](doc/产品说明书.md) · [下载 PDF](doc/行情图览-产品说明书.pdf) · [查看取数规则](skills/bond-observatory-import/SKILL.md)

## 功能一览

| 功能区 | 可以看什么 |
| --- | --- |
| 债券篮 | 按发行人、期限等条件选券，按指定区间的成交活跃度排序。 |
| 行情 | 比较成交、估值和基准利差，查看剩余期限与逐笔明细。 |
| 量能 | 按券或按主体查看成交面额、换手率和相对放量。 |
| 同日比较 | 对照同一天的净价与收益率差，并核对两边的取值。 |
| 筹码分布 | 查看成交面额集中在哪些价格档，支持多券分组对照。 |

![行情比较界面，展示多券走势、主体图例和行情浮窗](doc/assets/02-market.png)

*行情比较可在同一时间轴上查看多只券，并悬浮读出日期、净价和剩余期限。*

![筹码分布界面，展示万科组和华发组各自的成交价格分布](doc/assets/07-chips-groups.png)

*筹码分布可按组对照价格区间。各组的成交面额以相应刻度为准。*

选券、日期设置、指标切换和导出步骤见 [PDF 产品说明书](doc/行情图览-产品说明书.pdf)。

## 当前发布

`data/releases/current-release.txt` 指向本地正式网页包。同一发布目录保存网页分包、覆盖验收、缺口清单和线上发布回执。`output/` 只留最新版全量 Excel。本说明对应发布号 `4a1c7fc6`，包含 1,141 只债券，快照目标截止日为 2026-11-26。单券的目标观察窗口以债券目录为准。

## 目录结构

| 路径 | 用途 |
| --- | --- |
| [doc/](doc/) | 面向使用者的说明书及界面配图 |
| [清单/](清单/) | 取数模板及填充操作 |
| [workflow/](workflow/) | 取数、标准化、覆盖核对和导出 |
| `data/base/`、`data/imports/`、`data/store/` | 冻结基线、按券和区间提交的增量及源证据、SQLite 明细库 |
| [site/](site/) | 展示源码和网页构建入口 |
| `data/releases/` | 当前正式网页、版本指针和验收回执 |
| `.work/`、`evidence/`、`output/` | 暂存与本地候选、验收证据、最新版全量 Excel |
| [skills/](skills/) | 主体选券、取数和发布验收的操作约定 |

### 环境依赖

| 用途 | 本机需要准备的软件 |
| --- | --- |
| 在线查看 | 浏览器，直接打开正式站。 |
| 本地启动或导出 | Windows、Python 3.12 项目环境。预览还需要 Node.js 和 npm，首次启动通过 `npx` 获取固定版本的 Wrangler。 |
| 采集 DM 与 Wind 数据 | Chrome、可用的 DM 账号，以及安装并登录了 Wind 插件的 Microsoft Excel。补采冻结范围外的交易日历时需要 WindPy。 |
| 重新构建或正式发布 | Node.js 和本机 Data App 构建器。正式发布另需已登录且有权限的 Wrangler。 |

公开仓库提供源码、空白取数模板和产品说明书。本地预览已有数据需要可用的正式网页包，重新构建业务数据需要按上述目录放置经过审核的本地数据基线和增量。真实账号、会话、全量数据及原始取数证据由各自工作环境保管。

## 本地启动

双击 [启动图览.cmd](启动图览.cmd)。终端显示 `Ready` 后，按 `B` 或打开 [本地图览](http://127.0.0.1:8788/)。查看时保留终端窗口，退出时按 `Ctrl+C`。脚本使用项目的 Python 环境解析正式发布包，并通过 Node.js 的 `npx` 启动 Wrangler 4.160.1。

预览其他构建时，在项目目录运行 `启动图览.cmd "<候选目录>\pages"`。直接运行 `site/build.py` 生成的构建可用 `启动图览.cmd dist` 打开。

## 取数与导出

取数环境使用 Windows、Python 3.12、Chrome、已登录的 DM 和 Wind Excel。已有 `.venv` 可复用，新环境运行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

本项目自己的 `.env` 保存 DM 和 YY 账号设置，变量名见 [环境变量模板](.env.example)。图览默认从该文件读取 DM 账号，会话留在 `.private/dm/`。采集所需的 DM 和 Wind Python 组件已随 [workflow/vendor/](workflow/vendor/) 保存。需要接入已有 DM 会话时，可显式设置 `DM_HISTORY_ROOT`。Wind 依赖本机已登录的 Excel 插件，超出冻结日历区间时还需本机 WindPy，非默认安装位置可设 `WINDPY_DIR`。YY 账号供独立调研使用。

1. 在[取数模板](清单/代码更新与全套数据模板.xlsx)的「请求清单」第 3 行起填完整市场代码和区间，关闭工作簿后运行 [一键导入.cmd](一键导入.cmd)。空日期沿用模板默认值，全量刷新时显式填写目标日。按发行人增补时先按[优选规则](skills/bond-observatory-import/SKILL.md#按主体增补时如何优选债券)核对范围。
2. 「请求清单」记录本批执行区间，「债券目录」L、M 列记录各券目标观察窗口，N 列记录已核发行方式。每次取数对照目录和请求的最晚日期检查市场日历与基准曲线。完整数据源规则、补位和曲线参数见[取数技能](skills/bond-observatory-import/SKILL.md)。
3. 核对批次「覆盖验收.json」「覆盖缺口.csv」。一键导入以当前正式网页包为底，用同版 Excel 核对目录窗口，将本批已提交的标准数据合入候选包。通过验收后，候选的网页和全量 Excel 一起保存在 `.work/候选发布包/`。入口读取模板里的「请求清单」，本批取数结果另存到暂存目录。详细阶段与字段见[数据模板与填充流程](清单/数据模板与填充流程.md)。

预览、取得同一批候选的全量 Excel：

```powershell
.\一键导入.cmd
.\启动图览.cmd --candidate
.\导出数据.cmd --candidate
```

后两个入口不带参数时仍读取正式版。候选验收失败时保留上一次成功的候选指针。增量取数沿用已发布的网页界面，改动前端源码时使用下方完整构建入口。

双击 [导出数据.cmd](导出数据.cmd) 会核对当前发布快照和 Excel 哈希，然后把全量双语 Excel 和回执复制到 `.work/导出/` 下的本次目录。用 `--full` 可重新生成，或指定候选包；按券导出使用 SQLite：

```powershell
.\导出数据.cmd --full --published "<候选目录>\pages" --output ".work/导出/本批全量.xlsx"
.\导出数据.cmd --code 148438.SZ --start 2025-02-01 --end 2025-02-28
```

按券导出从 SQLite 读取，支持 `--format csv`。全量导出以网页快照为准，单表接近 94 万行时提示容量。

## 构建与发布验收

在项目目录运行：

```powershell
.\.venv\Scripts\python.exe site/build.py --bond-files
.\启动图览.cmd dist
```

构建需要 Node.js 和本机安装的 Data App 构建器，必要时可指定 `NODE`、`DATA_APP_BUILDER`。单券日序列和逐笔明细分别打包，网页按所选债券和功能加载。正式发布前核对 Excel 回执、首页快照和数据分包，浏览器抽查行情、明细和筹码。

旧版静态网页仍使用已退役的 Data App 外壳，其源码不再进入生产前端目录。`site/build.py` 会按以下顺序取源，构建结束后删除临时目录，依赖、构建产物和本地缓存不会混入发布包：

1. `BOND_OBS_LEGACY_APP_SOURCE` 指向的离线源码目录（需含 `index.html`、`package.json`、`package-lock.json`、`protected-runtime.json`、`scripts/verify-protected-runtime.mjs`、`src/data.json`、`src/main.jsx`、`src/theme.css` 与 `src/content/`）；
2. `BOND_OBS_LEGACY_APP_REF` 指定的 Git 提交；
3. 当前历史中最近一个仍含完整旧壳的提交，浅克隆时回退到公开基线提交。

构建还要求本地存在审核过的 `data/base/`。同一输入、同一 Node 与构建器版本应得到逐字节一致的网页与分包；旧流程以固定 gzip 时间戳和内容寻址文件名实现可复现输出。

获授权后，在本项目目录发布已验收的包：

```powershell
npx.cmd --yes wrangler@4.160.1 pages deploy "<本次通过验收的 pages 目录>" --project-name bond-observatory --branch main
```

发布后核对正式域名的首页、快照和样本分包，记录发布编号，再更新本地指针及同快照 Excel。

## 本地桌面版

阶段一提供 FastAPI + SQLite 本地底座与 Tauri v2 桌面壳，冷启动复制内置的 24 券黄金样本，不连接外部采集源。桌面安装包不要求用户另装 Python。

```bash
# 依赖（Python 3.11+，Node.js 22+）
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix site/app install

# 前端单测与双构建，--mode 保证 cmd/PowerShell/POSIX 行为一致
npm --prefix site/app test
npm --prefix site/app run build:local
npm --prefix site/app run build:cloud

# 打包 Sidecar（按宿主 Rust target triple 命名），再构建桌面安装包
.venv/bin/pyinstaller --noconfirm --clean --distpath src-tauri/binaries \
  --workpath .tmp/pyinstaller backend/bond_observatory_sidecar.spec
(cd site/app && npx tauri build)
```

`tauri.conf.json` 的 `beforeBuildCommand` 以仓库根为工作目录执行 `npm --prefix site/app run build:local`，不依赖调用者所在目录。Windows 交叉打包时可设 `TAURI_ENV_TARGET_TRIPLE`，让 Sidecar 文件名与 Tauri 的 `externalBin` 目标三元组一致。开发模式从仓库根运行：

```bash
cargo tauri dev
```

该命令会按 `beforeDevCommand` 在 `127.0.0.1:5173` 启动 Vite 并打开原生窗口。使用 `cargo tauri dev` 时请在自动打开的原生窗口操作。直接用 Safari 打开 Vite URL 缺少 Tauri IPC，可能报 502。独立 Web 联调需要另配隔离后端地址和令牌。

首次启动会从内置黄金样本复制 24 只债券到本机数据目录，无需另装 Python 或导入文件。数据包导入位置为「数据集浏览器」页右上角的「导入 / 导出数据包」抽屉：选择 `.xlsx` 或 `.sqlite` 后点「上传并校验」，确认预览结果再提交。同一数据包重复导入时，已存在的记录按主键跳过，不会重复写入，也不会覆盖本地值。

环境限制：

- 当前工作区已验证前端双构建、前端单测、Rust 单元测试与冻结 Sidecar 健康检查；完整桌面安装包、关窗清理与三次启停由验收人在 macOS 上执行。
- Windows 安装包、任务对象（Job Object）行为、Windows 路径与 Sidecar 命名需在 Windows 主机复验；仓库仅保证该代码路径可通过交叉类型检查。
- 安装包未做开发者签名或公证；macOS 首次打开需按系统提示放行。
- 旧静态发布构建依赖可用的 Git 历史或显式离线源码，并依赖本机安装的 Data App 构建器；CI 缓存需同时保留 `data/base/` 与相应提交。
- 双构建与桌面产物均按当前锁文件安装依赖；升级 Node、Vite 或 PyInstaller 可能改变产物字节，发布前应重新验收。

## 历史兼容

旧工作流 `workflow.import_bond`、`workflow.batch_import` 和旧候选用于复查历史批次。旧单券命令示例：

```powershell
.\.venv\Scripts\python.exe -m workflow.import_bond 102682614.IB --start 2026-10-23 --end 2026-10-30
```

旧流程使用 Wind 估值。当前批次优先使用经核验的 DM 中债独立估值。历史取数和发布材料位于对应的本地工作区。
