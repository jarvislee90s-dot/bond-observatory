# macOS Wind Excel 插件兼容性与自动化探测任务

> **交付物说明**：请将本目录 `docs/macos-wind-probe/`（包含本说明文档与 `wind_probe_template.xlsx`）整体拷贝至装有正版 Microsoft Excel + Wind 插件的 macOS 机器，交由 macOS 侧 Agent 执行以下 4 项探测，并按文末《探测报告模板》回传结果。

---

## 0. 探测背景与目的

`bond-observatory` 在 Windows 上通过 Excel COM 调用 Wind 插件拉取**银行间日量价**与**历史存量余额**（以及对照静态要素）。为了决定 macOS 版是否支持“自动驱动 Excel 拉取 Wind”，需要验证三件具体的事：

1. **模板直开兼容性**：Windows 侧生成的含 Wind 公式的 `wind_probe_template.xlsx` 在 macOS Excel 打开后，能否直接刷新并算出与 Windows 完全一致的基准值？
2. **公式语法差异**：若直接打开报 `#NAME?`，macOS 版 Wind 插件实际使用的函数名/前缀是什么，换用其原生公式能否算出相同基准值？
3. **程序自动化可行性**：Python（`xlwings` 或 AppleScript）能否在 macOS 上自动打开工作簿、写入公式、等待异步刷新完成并读回数值，是否存在必须人工点击的弹窗或授权阻碍？

---

## 1. 测试基准文件与预期真值（Ground Truth）

测试文件：`wind_probe_template.xlsx`（浅蓝色列为 Windows 端真实在用的 Wind 公式，浅绿色列为 Windows 端已验证的基准真值）。

### Sheet 1：`Daily_Control`（日度行情与存量对照）

| 行 | 债券代码 (`A`) | 交易日 (`B`) | 关键公式与列名 | 预期基准真值（允许误差 `±0.01`） |
|---|---|---|---|---|
| 第 2 行 | `232680045.IB` | `2026-11-02` | `C2`: `=b_anal_net_cnbd(A2,B2,1)` | **`99.7143`** |
| 第 3 行 | `232680045.IB` | `2026-10-30` | `F3`: `=b_dq_volume(A3,B3,10000)` | **`332000`** |
| 第 3 行 | `232680045.IB` | `2026-10-30` | `G3`: `=b_dq_amount(A3,B3,1)` | **`3324050400`** |
| 第 3 行 | `232680045.IB` | `2026-10-30` | `H3`: `=b_dq_avgprice(A3,B3,1)` | **`100.122`** |
| 第 2/3 行 | `232680045.IB` | 同上 | `I2`/`I3`: `=b_info_outstandingbalance(A2,B2)` | 需返回有效正数（请记录具体数值与单位） |

### Sheet 2：`Static_Control`（债券静态要素对照）

| 行 | 债券代码 (`A`) | `b_info_term` (`B`) | `b_info_eobspecialinstrutions` (`C`) | `b_info_execmaturityembedded` (`D`) | `b_info_maturitydate` (`E`) | `b_info_carrydate` (`F`) |
|---|---|---|---|---|---|---|
| 第 2 行 | `232480007.IB` | **`15.0`** | **`10+5`** | **`10.0`** | **`2039-02-05`** | **`2024-02-05`** |
| 第 3 行 | `102682614.IB` | **`3.0`** | **`0.0`** | **`0.0`** | **`2029-07-16`** | **`2026-07-16`** |

---

## 2. 探测执行步骤（请逐项实测并记录原始现象）

### 步骤一：基础环境采集
记录以下信息：
- macOS 版本号与芯片架构（Apple Silicon / Intel）
- Microsoft Excel for Mac 版本号与安装路径
- Wind Excel 插件类型与版本（明确是 **Office 加载项 / Web Add-in**，还是本地 `.xlam` / `.dylib` 插件；Wind 登录状态是否需在 Excel 内单独点击登录）
- 本机 Python 版本，以及是否可安装/运行 `xlwings`

### 步骤二：直接打开 `wind_probe_template.xlsx` 测试（核心兼容测试）
1. 在已登录 Wind 插件的 macOS Excel 中打开 `wind_probe_template.xlsx`（建议先另存为副本，保留原件）。
2. 触发重算（如按 `Cmd + Option + F9` 或点击 Wind 菜单中的“刷新/重算”）。
3. 观察并记录 **Sheet 1 (`C2:I3`)** 和 **Sheet 2 (`B2:F3`)** 每个单元格的最终结果与耗时：
   - 是直接算出数字，还是停留在 `#NAME?`、`#VALUE!`、`#BUSY!`、`Fetching...`、`加载中`、空值？
   - 日期格式（`B2`/`B3`）是否因 Excel 1900/1904 日期系统或格式差异导致偏移？
   - 对比上表**预期基准真值**，逐项标注 `PASS` / `FAIL` 及实际值。

### 步骤三：原生公式语法对照（仅当步骤二出现 `#NAME?` 或函数未识别时执行）
如果 macOS 版 Wind 插件不识别 Windows 端的 `=b_dq_volume(...)` 等直调函数：
1. 在 macOS Excel 的 Wind 公式向导中，查看其注册的函数名（例如是否带有前缀如 `=WIND.b_dq_volume(...)`，或必须使用通用函数如 `=WSD("232680045.IB","volume","2026-10-30","2026-10-30","unit=10000")`、`=WSS(...)`）。
2. 在新建 Sheet 中用 macOS Wind 原生公式查询上述同一组对照债券与日期，记录**实际可用的公式写法**及返回值，并与基准真值比对。

### 步骤四：Python 自动化驱动测试（核心可行性测试）
测试在不手动点鼠标的前提下，Python 能否驱动 macOS Excel 完成一次完整拉取闭环：
1. 使用 `xlwings`（若不可用则用 `osascript` / AppleScript）执行以下动作：
   - 启动或连接 Excel，打开测试工作簿副本；
   - 在空白行通过代码写入 1 条已验证可用的公式（例如查询 `232680045.IB` 在 `2026-10-30` 的 `volume`、`amount`、`avg_price`、`outstandingbalance`）；
   - 轮询读取单元格值，直到非加载态并稳定 3 秒（最长等待 60 秒）；
   - 读取最终数值并保存/关闭临时工作簿。
2. 重点记录：
   - 首次运行是否弹出 macOS 自动化权限弹窗（Automation / AppleEvents）或 Excel 沙盒文件访问弹窗？
   - 如果 Excel 未预先打开，代码冷启动 Excel 后 Wind 插件能否自动加载并完成登录，还是**必须用户预先手动打开 Excel 并点开 Wind 侧边栏**？
   - 批量写入 20 行公式（例如 `232680045.IB` 连续 20 个交易日）的刷新耗时与稳定性（有无卡死、丢数、部分单元格永久 `#BUSY!`）。

---

## 3. 请按以下模板回传探测报告

```markdown
# macOS Wind Excel 插件探测报告

## 1. 环境信息
- macOS 版本 / 架构：
- Excel for Mac 版本：
- Wind 插件形态（Web Add-in / 本地加载项）与版本：
- Python / xlwings 可用性：

## 2. 步骤二：直开 wind_probe_template.xlsx 结果
- 是否直接触发刷新：是 / 否（说明）
- Daily_Control 对比结果：
  - 232680045.IB 2026-11-02 net_price：实际值 = ___（预期 99.7143）→ PASS/FAIL
  - 232680045.IB 2026-10-30 volume_face10000：实际值 = ___（预期 332000）→ PASS/FAIL
  - 232680045.IB 2026-10-30 amount1：实际值 = ___（预期 3324050400）→ PASS/FAIL
  - 232680045.IB 2026-10-30 avg_price1：实际值 = ___（预期 100.122）→ PASS/FAIL
  - 232680045.IB outstandingbalance：实际值 = ___（请注明单位）
- Static_Control 对比结果：
  - 232480007.IB：实际值 = [___]（预期 [15.0, '10+5', 10.0, '2039-02-05', '2024-02-05']）→ PASS/FAIL
  - 102682614.IB：实际值 = [___]（预期 [3.0, 0.0, 0.0, '2029-07-16', '2026-07-16']）→ PASS/FAIL
- 异常现象/截图描述（如 #NAME? / #BUSY! / 日期偏移）：

## 3. 步骤三：macOS 原生公式对照（如步骤二失败）
- 实际可用公式写法：
- 对照真值验证结果：PASS / FAIL

## 4. 步骤四：Python 自动化驱动结果
- 使用方式（xlwings / AppleScript）：
- 能否自动写公式并读回真值：是 / 否
- 冷启动 Excel 时插件是否自动就绪：是 / 否（是否需手动先开 Excel/点登录）
- 权限弹窗与静默运行情况：
- 20 行批量刷新耗时与稳定性：

## 5. 最终结论与建议
- [ ] A. 可稳定自动化：macOS 端可接入 Wind 自动拉取（请附所需前置条件与公式写法）
- [ ] B. 仅适合半自动/模板补数：不建议后台自动化，macOS 端默认走“DM 降级 + 标准模板手动上传”（请说明阻塞原因）
```
