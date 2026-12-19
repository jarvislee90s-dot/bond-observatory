# Bond Observatory 自定义存储目录与安全迁移任务书（方案 A）

- **日期**：2026-12-18
- **适用分支**：`feat/phase2-macos-round9`
- **选定方案**：方案 A — 原生文件夹选择 + Rust 主导停库校验 SHA-256 + 自动重启生效（保留旧目录防丢数，顺带「打开目录」与「清理 DM 浏览器缓存」）

---

## 一、背景与目标

当前应用将数据固定存放在用户系统盘默认目录（Windows 为 `%APPDATA%\BondObservatory`），随债券逐笔成交（`dm_trades`）与 DM 独立浏览器目录（`dm-chrome-profile`）增长，容易持续占用 C 盘空间。

本任务交付产品级「自定义存储目录 + 安全迁移」能力：
1. 允许用户在「设置 → 本地数据库」中通过系统原生目录选择器指定新的存储目录（如 `E:\BondObservatoryData`）；
2. 由 Tauri Rust 主导在完全停止 Sidecar（释放 Windows 文件句柄、WAL 与执行锁）后进行拷贝与 **SHA-256 逐字节校验**，原子写入目录指针并自动重启生效；
3. 目标目录若已存在 `observatory_v2.sqlite`，明确切换而不静默覆盖；
4. 旧目录完整保留作备份，界面提供「打开目录 / 打开旧目录」与「清理 DM 浏览器缓存」快捷入口。

---

## 二、目录指针与解析优先级

### 1. 指针文件固定位置
无论业务数据迁往何处，指针文件 `storage.json` 始终存放在系统默认应用配置目录：
- **Windows**：`%APPDATA%\BondObservatory\storage.json`
- **macOS**：`~/Library/Application Support/BondObservatory/storage.json`
- **Linux**：`${XDG_DATA_HOME:-~/.local/share}/BondObservatory/storage.json`

### 2. 指针 Schema
```json
{
  "version": 1,
  "data_dir": "E:\\BondObservatoryData",
  "updated_at": "2026-12-18T16:40:00Z",
  "previous_dir": "C:\\Users\\bunny\\AppData\\Roaming\\BondObservatory"
}
```
- `data_dir`：当前生效的绝对目录路径。
- `previous_dir`：最近一次迁移/切换前的目录路径（无则 `null`），供设置页提供「打开旧目录」入口。

### 3. 解析优先级（Rust 与 Python 必须 100% 一致）
1. **环境变量 `BOND_OBS_DATA_DIR`**（最高优先级）：
   - 若已设置且非空，Rust 与 Python 均直接使用该目录；
   - 设置页读取到 `env_locked = true` 时，禁用界面修改路径按钮并明确提示“当前由环境变量 `BOND_OBS_DATA_DIR` 锁定，请先移除环境变量再更改”。
2. **指针文件 `storage.json`**：
   - 若无环境变量且默认目录下存在 `storage.json`，读取其 `data_dir`；
   - 若 `storage.json` 解析失败，或指向的目录不存在/不可读写，**禁止静默回退到默认目录新建空库**，必须返回可读错误提示用户修复或重新选择。
3. **系统默认目录**：以上均未设置时使用默认目录（Windows `%APPDATA%\BondObservatory` 等）。

---

## 三、核心模块与改动清单

### 3.1 Tauri 依赖与权限配置
- `src-tauri/Cargo.toml`：
  - 新增 `tauri-plugin-dialog = "2"`、`serde_json = "1"`、`sha2 = "0.10"`。
- `src-tauri/src/main.rs`：
  - 注册 `.plugin(tauri_plugin_dialog::init())`；
  - 注册新增存储命令：`storage::get_storage_info`、`storage::pick_storage_directory`、`storage::inspect_storage_target`、`storage::execute_storage_change`、`storage::open_storage_dir`。
- `src-tauri/capabilities/default.json`：
  - 补充 `"dialog:allow-open"`（仅目录选择所需最小权限）。

### 3.2 Rust 存储管理与迁移状态机（`src-tauri/src/storage.rs` & `src-tauri/src/sidecar.rs`）

1. **启动注入**：
   - 在 `sidecar::start()` 启动 Python Sidecar 前调用 `storage::resolve_data_dir()`；
   - 当解析路径非默认且未显式传入环境变量时，通过 `.env("BOND_OBS_DATA_DIR", dir)` 注入 Sidecar，保证 Rust 与 Python 使用完全一致的工作目录。

2. **Tauri 命令契约**：
   - `get_storage_info(state: State<SidecarState>) -> Result<StorageInfo, String>`：
     - 返回 `{ data_dir, default_dir, previous_dir, env_locked, db_bytes, profile_bytes }`。
   - `pick_storage_directory(app: AppHandle) -> Result<Option<String>, String>`：
     - 唤起 `app.dialog().file().blocking_pick_folder()` 返回用户选定目录（取消则返回 `None`）。
   - `inspect_storage_target(state: State<SidecarState>, target_dir: String) -> Result<StoragePreflight, String>`（只读预检）：
     - 校验 `env_locked == false`；
     - 调用 Sidecar `GET /api/import/plans/active`，若存在 `status == "RUNNING"` 的在途导入方案则阻断并提示先暂停或等待完成；
     - 规范化路径后校验：**非同目录**、**非当前目录与目标目录互为父子嵌套目录**；
     - 在目标目录创建并删除临时探针文件校验**可写权限**；
     - 校验目标所在磁盘可用空间 `>= 2 * db_bytes + 50 MiB`；
     - 判断目标目录是否已存在 `observatory_v2.sqlite`：
       - 不存在 → `mode = "migrate"`；
       - 存在 → 校验文件头前 16 字节为 `"SQLite format 3\0"`（合法 SQLite），返回 `mode = "switch"`，绝不静默覆盖。
   - `execute_storage_change(app: AppHandle, state: State<SidecarState>, target_dir: String, expected_mode: String) -> Result<(), String>`：
     - 二次校验 `env_locked == false`、无 `RUNNING` 方案且当前 `mode == expected_mode`；
     - 调用 `sidecar::shutdown(&state)`（触发 `/api/shutdown` 执行 `PRAGMA wal_checkpoint(TRUNCATE)` 并等待 Sidecar 进程完全退出，释放所有 Windows 文件句柄与 `.executor.lock`）；
     - 若 `mode == "migrate"`：
       1. 将源库 `observatory_v2.sqlite` 流式复制到目标临时文件 `observatory_v2.sqlite.migrating`；
       2. 分别计算源库与临时文件的 **SHA-256** 摘要并逐字节比对；不一致则删除临时文件并中止；
       3. 一致后原子重命名为 `observatory_v2.sqlite`；
       4. 若源目录存在以下可选文件则一并复制并校验：`dm.key`、`dm_credentials.enc`、`dm_session.enc`、`.observatory-cold-start.json`；
       5. **不复制**运行时瞬态文件（`-wal`、`-shm`、`.executor.lock`）以及体积较大的 `dm-chrome-profile/`（新目录首次 DM 登录时按需新建）。
     - **失败恢复**：若复制或校验任一步失败，清理目标临时文件并重新启动原 Sidecar（恢复 `SidecarState`），向前端返回可读中文错误信息；
     - **原子更新指针**：将新 `storage.json` 写入临时文件 `storage.json.tmp` → `sync_all()` → 原子重命名替换 `storage.json`（保留旧目录路径写入 `previous_dir`）；
     - **自动重启**：调用 `app.restart()` 重启应用切入新目录。
   - `open_storage_dir(which: String) -> Result<(), String>`：
     - 仅接受 `"current"` 或 `"previous"` 两个枚举值（防任意路径注入）；
     - 调用系统文件管理器打开对应目录（Windows `explorer.exe` / macOS `open` / Linux `xdg-open`）。

### 3.3 Python 后端兼容与 DM 浏览器缓存清理（`backend/app/paths.py` & `backend/app/routers/system.py`）
- `backend/app/paths.py`：
  - `get_data_dir()`：在无 `BOND_OBS_DATA_DIR` 时兼容读取系统默认目录下的 `storage.json`（与 Rust 解析逻辑完全一致）；测试中设置了 `BOND_OBS_DATA_DIR` 时仍最高优先且不读取用户 `storage.json`。
- `backend/app/routers/system.py`：
  - `GET /api/settings/status`：补充返回 `dataDir`（当前数据目录）与 `profileBytes`（`dm-chrome-profile` 递归字节数，不存在时为 `0`）。
  - `POST /api/settings/storage/clear-browser-cache`：
    - 校验当前无活跃的 DM 人工验证浏览器窗口（避免删除正在使用的 profile）；
    - 删除 `get_data_dir() / "dm-chrome-profile"` 并重建空目录，返回 `{ "cleared_bytes": <int> }`；
    - **严禁触碰** `dm.key`、`dm_credentials.enc`、`dm_session.enc`、`observatory_v2.sqlite` 等凭据与业务文件。

### 3.4 前端设置页交互（`site/app/src/adapters/localApiAdapter.js` & `site/app/src/pages/SettingsPage.jsx`）
- 在 `localApiAdapter.js` 封装 Tauri `invoke` 桥接（带非 Tauri 环境降级保护）及 `clearBrowserCache: () => request('/api/settings/storage/clear-browser-cache', { method: 'POST' })`。
- 在 `SettingsPage.jsx` 的「本地数据库」卡片中展示：
  - 当前存储目录路径、主库大小（MiB）、DM 浏览器缓存大小（MiB）；
  - 操作按钮行：「打开目录」、「更改存储目录 / 迁移」、「清理 DM 浏览器缓存」（`env_locked` 时禁用迁移按钮并提示）；
  - 迁移流程：点击「更改存储目录 / 迁移」→ 选定目录 → 调用 `inspect_storage_target` → 弹出二次确认卡片/对话框：
    - `migrate` 模式：明确说明“将把当前数据库与 DM 加密凭据复制到目标目录、校验 SHA-256 后自动重启；**原目录将完整保留作备份**”；
    - `switch` 模式：明确说明“目标目录已存在数据库，将直接切换并自动重启；**不会覆盖目标目录或原目录数据**”。
  - 若 `previous_dir` 存在且与当前目录不同，显示温和提示“已保留原目录备份”及「打开旧目录」按钮。

---

## 四、安全边界与不可违反的不变量

1. **绝不静默覆盖**：目标目录存在 `observatory_v2.sqlite` 时只能走 `switch` 切换或中止，禁止覆盖。
2. **绝不自动删旧库**：迁移/切换完成后始终保留 `previous_dir`，由用户核对新库正常后手动清理。
3. **在途任务拦截**：存在 `RUNNING` 导入方案时拒绝迁移。
4. **受限打开目录**：`open_storage_dir` 只允许 `"current" | "previous"`，不接收前端传入的任意路径。
5. **失败自动自愈**：停库后若拷贝或 SHA-256 校验失败，必须自动拉起原 Sidecar，保证应用不卡死且原数据无损。
6. **测试隔离不受影响**：`BOND_OBS_DATA_DIR` 环境变量始终保持最高优先级，pytest 与自动化烟测不会读写真实用户的 `storage.json`。

---

## 五、测试与验收清单

1. **Rust 单元测试**：`cargo test --manifest-path src-tauri/Cargo.toml`
   - 覆盖 `storage.json` 读写与优先级（`BOND_OBS_DATA_DIR > storage.json > 默认`）、同目录/父子嵌套目录拦截、不可写目录拦截、SHA-256 校验、`migrate` vs `switch` 模式判定。
2. **Python 单元测试**：`.\.venv\Scripts\python.exe -m pytest tests/backend/test_storage_config.py -v`
   - 覆盖 `paths.py` 解析优先级、`GET /api/settings/status` 返回 `profileBytes`、`POST /api/settings/storage/clear-browser-cache` 仅清理 `dm-chrome-profile` 而不删凭据和数据库。
3. **前端构建与重编 Sidecar**：
   - `npm --prefix site/app run build:local`
   - `pnpm sidecar:build`
4. **Windows 实机走查**：`pnpm tauri:dev`
   - 从 `C:\Users\...\AppData\Roaming\BondObservatory` 迁往目标盘空目录 → 自动重启 → 核对券数、DM 凭据解密可用、旧目录完好保留、「打开目录 / 打开旧目录」可用、「清理 DM 浏览器缓存」生效；
   - 再次选回旧目录确认触发 `switch` 切换提示且数据无损。
