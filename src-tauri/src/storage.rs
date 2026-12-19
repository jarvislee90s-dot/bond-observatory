use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Component, Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager, State};
use tauri_plugin_dialog::DialogExt;

use crate::sidecar::{self, SidecarState};

pub const APP_DIR_NAME: &str = "BondObservatory";
pub const POINTER_FILENAME: &str = "storage.json";
pub const DB_FILENAME: &str = "observatory_v2.sqlite";
pub const PROFILE_DIRNAME: &str = "dm-chrome-profile";
pub const OPTIONAL_SYNC_FILES: &[&str] = &[
    "dm.key",
    "dm_credentials.enc",
    "dm_session.enc",
    ".observatory-cold-start.json",
    "saved_workspaces.json",
];
const SQLITE_HEADER: &[u8; 16] = b"SQLite format 3\0";
const MIN_FREE_MARGIN_BYTES: u64 = 50 * 1024 * 1024;
const COPY_CHUNK_SIZE: usize = 64 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct StoragePointer {
    pub version: u32,
    pub data_dir: String,
    pub updated_at: String,
    pub previous_dir: Option<String>,
}

#[derive(Debug, Clone)]
pub struct ResolvedStorage {
    pub data_dir: PathBuf,
    pub default_dir: PathBuf,
    pub previous_dir: Option<PathBuf>,
    pub env_locked: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StorageInfo {
    pub data_dir: String,
    pub default_dir: String,
    pub previous_dir: Option<String>,
    pub env_locked: bool,
    pub db_bytes: u64,
    pub profile_bytes: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StoragePreflight {
    pub target_dir: String,
    pub mode: String,
    pub db_bytes: u64,
    pub free_bytes: u64,
    pub required_bytes: u64,
}

pub fn default_data_dir() -> Result<PathBuf, String> {
    #[cfg(windows)]
    {
        let base = std::env::var_os("APPDATA")
            .map(PathBuf::from)
            .or_else(|| std::env::var_os("USERPROFILE").map(|p| PathBuf::from(p).join("AppData").join("Roaming")))
            .ok_or_else(|| "无法确定 Windows APPDATA 目录".to_string())?;
        return Ok(base.join(APP_DIR_NAME));
    }
    #[cfg(target_os = "macos")]
    {
        let home = std::env::var_os("HOME")
            .map(PathBuf::from)
            .ok_or_else(|| "无法确定用户 HOME 目录".to_string())?;
        return Ok(home.join("Library").join("Application Support").join(APP_DIR_NAME));
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        let base = std::env::var_os("XDG_DATA_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".local").join("share")))
            .ok_or_else(|| "无法确定 XDG_DATA_HOME 或 HOME 目录".to_string())?;
        return Ok(base.join(APP_DIR_NAME));
    }
}

pub fn pointer_path_for(default_dir: &Path) -> PathBuf {
    default_dir.join(POINTER_FILENAME)
}

pub fn read_pointer(pointer_path: &Path) -> Result<StoragePointer, String> {
    let raw = fs::read_to_string(pointer_path)
        .map_err(|err| format!("无法读取存储目录配置文件 {}: {err}", pointer_path.display()))?;
    let pointer: StoragePointer = serde_json::from_str(&raw)
        .map_err(|err| format!("存储目录配置文件解析失败 {}: {err}。请修复或移除该文件后重新选择。", pointer_path.display()))?;
    if pointer.data_dir.trim().is_empty() {
        return Err(format!("存储目录配置文件缺少有效的 data_dir: {}", pointer_path.display()));
    }
    Ok(pointer)
}

pub fn resolve_data_dir_with(
    env_override: Option<&str>,
    default_dir: PathBuf,
) -> Result<ResolvedStorage, String> {
    let pointer_path = pointer_path_for(&default_dir);
    let pointer_prev = if pointer_path.exists() {
        read_pointer(&pointer_path).ok().and_then(|p| p.previous_dir).map(PathBuf::from)
    } else {
        None
    };

    if let Some(raw) = env_override.map(str::trim).filter(|s| !s.is_empty()) {
        return Ok(ResolvedStorage {
            data_dir: PathBuf::from(raw),
            default_dir,
            previous_dir: pointer_prev,
            env_locked: true,
        });
    }

    if pointer_path.exists() {
        let pointer = read_pointer(&pointer_path)?;
        let target = PathBuf::from(pointer.data_dir.trim());
        if !target.exists() || !target.is_dir() {
            return Err(format!(
                "配置的存储目录不存在或不可访问: {}。请检查磁盘连接或重新选择存储目录。",
                target.display()
            ));
        }
        return Ok(ResolvedStorage {
            data_dir: target,
            default_dir,
            previous_dir: pointer.previous_dir.map(PathBuf::from),
            env_locked: false,
        });
    }

    Ok(ResolvedStorage {
        data_dir: default_dir.clone(),
        default_dir,
        previous_dir: None,
        env_locked: false,
    })
}

pub fn resolve_data_dir() -> Result<ResolvedStorage, String> {
    let default_dir = default_data_dir()?;
    let env_override = std::env::var("BOND_OBS_DATA_DIR").ok();
    resolve_data_dir_with(env_override.as_deref(), default_dir)
}

fn dir_size_bytes(dir: &Path) -> u64 {
    let Ok(entries) = fs::read_dir(dir) else {
        return 0;
    };
    let mut total = 0_u64;
    for entry in entries.flatten() {
        let Ok(meta) = fs::symlink_metadata(entry.path()) else {
            continue;
        };
        if meta.file_type().is_symlink() {
            continue;
        }
        if meta.is_file() {
            total = total.saturating_add(meta.len());
        } else if meta.is_dir() {
            total = total.saturating_add(dir_size_bytes(&entry.path()));
        }
    }
    total
}

fn strip_windows_verbatim(path: PathBuf) -> PathBuf {
    #[cfg(windows)]
    {
        let s = path.to_string_lossy();
        if let Some(rest) = s.strip_prefix(r"\\?\UNC\") {
            return PathBuf::from(format!(r"\\{rest}"));
        }
        if let Some(rest) = s.strip_prefix(r"\\?\") {
            return PathBuf::from(rest);
        }
    }
    path
}

pub fn normalize_for_compare(path: &Path) -> PathBuf {
    let resolved = if path.exists() {
        fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf())
    } else {
        let mut remainder: Vec<std::ffi::OsString> = Vec::new();
        let mut cursor = path;
        while !cursor.exists() {
            if let Some(name) = cursor.file_name() {
                remainder.push(name.to_os_string());
            }
            match cursor.parent() {
                Some(parent) => cursor = parent,
                None => break,
            }
        }
        let mut base = fs::canonicalize(cursor).unwrap_or_else(|_| cursor.to_path_buf());
        for part in remainder.into_iter().rev() {
            base.push(part);
        }
        base
    };
    let clean = strip_windows_verbatim(resolved);
    let mut normalized = PathBuf::new();
    for comp in clean.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                normalized.pop();
            }
            other => {
                #[cfg(windows)]
                {
                    normalized.push(other.as_os_str().to_string_lossy().to_lowercase());
                }
                #[cfg(not(windows))]
                {
                    normalized.push(other.as_os_str());
                }
            }
        }
    }
    normalized
}

pub fn validate_target_path(current_dir: &Path, target_dir: &Path) -> Result<(), String> {
    if target_dir.as_os_str().is_empty() {
        return Err("请选择有效的目标目录".to_string());
    }
    if target_dir.exists() && !target_dir.is_dir() {
        return Err(format!("目标路径不是目录: {}", target_dir.display()));
    }
    let cur = normalize_for_compare(current_dir);
    let tgt = normalize_for_compare(target_dir);
    if cur == tgt {
        return Err("目标目录与当前存储目录相同，无需迁移".to_string());
    }
    if tgt.starts_with(&cur) || cur.starts_with(&tgt) {
        return Err("目标目录与当前存储目录存在父子嵌套关系，请选择相互独立的目录".to_string());
    }
    Ok(())
}

pub fn check_writable_dir(target_dir: &Path) -> Result<(), String> {
    if !target_dir.exists() {
        return Err(format!("目标目录不存在: {}", target_dir.display()));
    }
    if !target_dir.is_dir() {
        return Err(format!("目标路径不是目录: {}", target_dir.display()));
    }
    let probe = target_dir.join(format!(".bond-obs-write-probe-{}", std::process::id()));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&probe)
        .map_err(|err| format!("目标目录不可写 ({}): {err}", target_dir.display()))?;
    let write_res = file.write_all(b"ok");
    drop(file);
    let _ = fs::remove_file(&probe);
    write_res.map_err(|err| format!("目标目录写入探测失败 ({}): {err}", target_dir.display()))
}

pub fn available_disk_bytes(target_dir: &Path) -> Result<u64, String> {
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStrExt;
        use windows_sys::Win32::Storage::FileSystem::GetDiskFreeSpaceExW;

        let mut wide: Vec<u16> = target_dir.as_os_str().encode_wide().collect();
        wide.push(0);
        let mut free_available: u64 = 0;
        let ok = unsafe {
            GetDiskFreeSpaceExW(
                wide.as_ptr(),
                &mut free_available,
                std::ptr::null_mut(),
                std::ptr::null_mut(),
            )
        };
        if ok == 0 {
            return Err(format!("无法读取目标磁盘可用空间: {}", target_dir.display()));
        }
        return Ok(free_available);
    }
    #[cfg(not(windows))]
    {
        let output = std::process::Command::new("df")
            .arg("-k")
            .arg(target_dir)
            .output()
            .map_err(|err| format!("无法查询磁盘可用空间: {err}"))?;
        if !output.status.success() {
            return Err(format!("查询磁盘可用空间失败: {}", target_dir.display()));
        }
        let stdout = String::from_utf8_lossy(&output.stdout);
        let last_line = stdout
            .lines()
            .rev()
            .find(|line| !line.trim().is_empty())
            .ok_or_else(|| "无法解析 df 输出".to_string())?;
        let kb: u64 = last_line
            .split_whitespace()
            .nth(3)
            .and_then(|v| v.parse::<u64>().ok())
            .ok_or_else(|| "无法解析磁盘可用空间数值".to_string())?;
        return Ok(kb.saturating_mul(1024));
    }
}

pub fn detect_target_mode(target_dir: &Path) -> Result<String, String> {
    let db_path = target_dir.join(DB_FILENAME);
    if !db_path.exists() {
        return Ok("migrate".to_string());
    }
    let mut file = File::open(&db_path)
        .map_err(|err| format!("目标目录已存在 {} 但无法读取: {err}", db_path.display()))?;
    let mut header = [0_u8; 16];
    file.read_exact(&mut header)
        .map_err(|_| format!("目标目录已存在 {}，但文件头无效（非合法 SQLite 数据库）", db_path.display()))?;
    if &header != SQLITE_HEADER {
        return Err(format!(
            "目标目录已存在 {}，但不是有效的 SQLite 数据库文件，已拒绝切换",
            db_path.display()
        ));
    }
    Ok("switch".to_string())
}

fn ensure_no_active_import_plan(state: &SidecarState) -> Result<(), String> {
    let payload = sidecar::local_get_json(state, "/api/import/plans/active")?;
    if payload.is_null() {
        return Ok(());
    }
    let status = payload
        .get("status")
        .and_then(|v| v.as_str())
        .or_else(|| payload.get("plan").and_then(|p| p.get("status")).and_then(|v| v.as_str()));
    if status == Some("RUNNING") {
        return Err("当前有正在运行的导入任务（RUNNING），请先暂停或等待完成后再迁移存储目录".to_string());
    }
    Ok(())
}

pub fn sha256_file(path: &Path) -> Result<[u8; 32], String> {
    let mut file = File::open(path)
        .map_err(|err| format!("无法打开文件以计算校验值 {}: {err}", path.display()))?;
    let mut hasher = Sha256::new();
    let mut buf = vec![0_u8; COPY_CHUNK_SIZE];
    loop {
        let n = file
            .read(&mut buf)
            .map_err(|err| format!("读取文件失败 {}: {err}", path.display()))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(hasher.finalize().into())
}

pub fn copy_and_verify_sha256(src: &Path, final_dst: &Path, temp_dst: &Path) -> Result<(), String> {
    let mut reader = File::open(src)
        .map_err(|err| format!("无法打开源文件 {}: {err}", src.display()))?;
    let mut writer = File::create(temp_dst)
        .map_err(|err| format!("无法创建目标临时文件 {}: {err}", temp_dst.display()))?;

    let mut src_hasher = Sha256::new();
    let mut buf = vec![0_u8; COPY_CHUNK_SIZE];
    let copy_res: Result<(), String> = (|| {
        loop {
            let n = reader
                .read(&mut buf)
                .map_err(|err| format!("读取源文件失败 {}: {err}", src.display()))?;
            if n == 0 {
                break;
            }
            src_hasher.update(&buf[..n]);
            writer
                .write_all(&buf[..n])
                .map_err(|err| format!("写入目标临时文件失败 {}: {err}", temp_dst.display()))?;
        }
        writer
            .sync_all()
            .map_err(|err| format!("落盘刷新失败 {}: {err}", temp_dst.display()))?;
        Ok(())
    })();

    if let Err(err) = copy_res {
        drop(writer);
        let _ = fs::remove_file(temp_dst);
        return Err(err);
    }
    drop(writer);

    let expected_digest: [u8; 32] = src_hasher.finalize().into();
    let actual_digest = match sha256_file(temp_dst) {
        Ok(d) => d,
        Err(err) => {
            let _ = fs::remove_file(temp_dst);
            return Err(err);
        }
    };

    if expected_digest != actual_digest {
        let _ = fs::remove_file(temp_dst);
        return Err(format!(
            "SHA-256 逐字节校验失败（{} -> {}），已中止并清理临时文件",
            src.display(),
            final_dst.display()
        ));
    }

    if let Err(err) = fs::rename(temp_dst, final_dst) {
        let _ = fs::remove_file(temp_dst);
        return Err(format!("重命名目标文件失败 {}: {err}", final_dst.display()));
    }
    Ok(())
}

fn current_utc_iso8601() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    let days = secs.div_euclid(86_400);
    let sod = secs.rem_euclid(86_400);
    let hour = sod / 3_600;
    let minute = (sod % 3_600) / 60;
    let second = sod % 60;

    // Howard Hinnant civil_from_days algorithm (UTC).
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = mp + if mp < 10 { 3 } else { -9 };
    let year = y + if m <= 2 { 1 } else { 0 };

    format!("{year:04}-{m:02}-{d:02}T{hour:02}:{minute:02}:{second:02}Z")
}

pub fn write_pointer_atomic(default_dir: &Path, new_data_dir: &Path, previous_dir: &Path) -> Result<(), String> {
    fs::create_dir_all(default_dir)
        .map_err(|err| format!("无法创建配置目录 {}: {err}", default_dir.display()))?;
    let pointer = StoragePointer {
        version: 1,
        data_dir: new_data_dir.to_string_lossy().to_string(),
        updated_at: current_utc_iso8601(),
        previous_dir: Some(previous_dir.to_string_lossy().to_string()),
    };
    let json = serde_json::to_string_pretty(&pointer)
        .map_err(|err| format!("序列化目录指针失败: {err}"))?;
    let pointer_path = pointer_path_for(default_dir);
    let tmp_path = default_dir.join("storage.json.tmp");
    let mut file = File::create(&tmp_path)
        .map_err(|err| format!("无法写入临时指针文件 {}: {err}", tmp_path.display()))?;
    file.write_all(json.as_bytes())
        .and_then(|_| file.sync_all())
        .map_err(|err| {
            let _ = fs::remove_file(&tmp_path);
            format!("落盘临时指针文件失败 {}: {err}", tmp_path.display())
        })?;
    drop(file);
    fs::rename(&tmp_path, &pointer_path).map_err(|err| {
        let _ = fs::remove_file(&tmp_path);
        format!("原子更新目录指针失败 {}: {err}", pointer_path.display())
    })
}

pub fn migrate_files(source_dir: &Path, target_dir: &Path) -> Result<(), String> {
    let src_db = source_dir.join(DB_FILENAME);
    if !src_db.exists() {
        return Err(format!("源数据库文件不存在: {}", src_db.display()));
    }
    let dst_db = target_dir.join(DB_FILENAME);
    let tmp_db = target_dir.join(format!("{DB_FILENAME}.migrating"));
    copy_and_verify_sha256(&src_db, &dst_db, &tmp_db)?;

    for name in OPTIONAL_SYNC_FILES {
        let src_opt = source_dir.join(name);
        if src_opt.is_file() {
            let dst_opt = target_dir.join(name);
            let tmp_opt = target_dir.join(format!("{name}.migrating"));
            if let Err(err) = copy_and_verify_sha256(&src_opt, &dst_opt, &tmp_opt) {
                return Err(err);
            }
        }
    }
    Ok(())
}

#[tauri::command]
pub fn get_storage_info(_state: State<'_, SidecarState>) -> Result<StorageInfo, String> {
    let resolved = resolve_data_dir()?;
    let db_bytes = fs::metadata(resolved.data_dir.join(DB_FILENAME))
        .map(|m| m.len())
        .unwrap_or(0);
    let profile_bytes = dir_size_bytes(&resolved.data_dir.join(PROFILE_DIRNAME));
    Ok(StorageInfo {
        data_dir: resolved.data_dir.to_string_lossy().to_string(),
        default_dir: resolved.default_dir.to_string_lossy().to_string(),
        previous_dir: resolved.previous_dir.map(|p| p.to_string_lossy().to_string()),
        env_locked: resolved.env_locked,
        db_bytes,
        profile_bytes,
    })
}

#[tauri::command]
pub async fn pick_storage_directory(app: AppHandle) -> Result<Option<String>, String> {
    let (tx, rx) = std::sync::mpsc::sync_channel::<Option<String>>(1);
    app.dialog().file().pick_folder(move |picked| {
        let _ = tx.send(picked.map(|p| p.to_string()));
    });
    tauri::async_runtime::spawn_blocking(move || rx.recv().unwrap_or(None))
        .await
        .map_err(|err| format!("等待目录选择结果失败: {err}"))
}

#[tauri::command]
pub async fn inspect_storage_target(
    app: AppHandle,
    target_dir: String,
) -> Result<StoragePreflight, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<SidecarState>();
        let resolved = resolve_data_dir()?;
        if resolved.env_locked {
            return Err("当前由环境变量 BOND_OBS_DATA_DIR 锁定，请先移除环境变量再更改存储目录".to_string());
        }
        ensure_no_active_import_plan(&state)?;

        let target = PathBuf::from(target_dir.trim());
        validate_target_path(&resolved.data_dir, &target)?;
        check_writable_dir(&target)?;

        let db_bytes = fs::metadata(resolved.data_dir.join(DB_FILENAME))
            .map(|m| m.len())
            .unwrap_or(0);
        let mode = detect_target_mode(&target)?;
        let required_bytes = if mode == "migrate" {
            db_bytes.saturating_mul(2).saturating_add(MIN_FREE_MARGIN_BYTES)
        } else {
            MIN_FREE_MARGIN_BYTES
        };
        let free_bytes = available_disk_bytes(&target)?;
        if free_bytes < required_bytes {
            let free_mib = free_bytes as f64 / (1024.0 * 1024.0);
            let req_mib = required_bytes as f64 / (1024.0 * 1024.0);
            return Err(format!(
                "目标磁盘可用空间不足：当前可用 {free_mib:.1} MiB，至少需要 {req_mib:.1} MiB"
            ));
        }

        Ok(StoragePreflight {
            target_dir: target.to_string_lossy().to_string(),
            mode,
            db_bytes,
            free_bytes,
            required_bytes,
        })
    })
    .await
    .map_err(|err| format!("检查目标目录任务异常: {err}"))?
}

#[tauri::command]
pub async fn execute_storage_change(
    app: AppHandle,
    target_dir: String,
    expected_mode: String,
) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<SidecarState>();
        let resolved = resolve_data_dir()?;
        if resolved.env_locked {
            return Err("当前由环境变量 BOND_OBS_DATA_DIR 锁定，请先移除环境变量再更改存储目录".to_string());
        }
        ensure_no_active_import_plan(&state)?;

        let target = PathBuf::from(target_dir.trim());
        validate_target_path(&resolved.data_dir, &target)?;
        check_writable_dir(&target)?;
        let current_mode = detect_target_mode(&target)?;
        if current_mode != expected_mode {
            return Err(format!(
                "目标目录状态已变化（预期 {expected_mode}，实际 {current_mode}），请重新检查后再确认"
            ));
        }

        sidecar::shutdown(&state);

        let outcome: Result<(), String> = (|| {
            if current_mode == "migrate" {
                migrate_files(&resolved.data_dir, &target)?;
            }
            write_pointer_atomic(&resolved.default_dir, &target, &resolved.data_dir)?;
            Ok(())
        })();

        if let Err(err) = outcome {
            if let Err(recovery_err) = sidecar::restart(&app, &state) {
                return Err(format!("{err}；且尝试恢复原服务失败: {recovery_err}"));
            }
            return Err(err);
        }

        app.restart();
    })
    .await
    .map_err(|err| format!("执行存储目录迁移任务异常: {err}"))?
}

#[tauri::command]
pub fn open_storage_dir(which: String) -> Result<(), String> {
    let resolved = resolve_data_dir()?;
    let target = match which.as_str() {
        "current" => resolved.data_dir,
        "previous" => resolved
            .previous_dir
            .ok_or_else(|| "暂无可打开的旧存储目录记录".to_string())?,
        _ => return Err("仅支持打开 current 或 previous 目录".to_string()),
    };
    if !target.exists() || !target.is_dir() {
        return Err(format!("目录不存在或不可访问: {}", target.display()));
    }

    #[cfg(windows)]
    let status = std::process::Command::new("explorer.exe")
        .arg(&target)
        .spawn()
        .map_err(|err| format!("无法打开资源管理器: {err}"))?;
    #[cfg(target_os = "macos")]
    let status = std::process::Command::new("open")
        .arg(&target)
        .spawn()
        .map_err(|err| format!("无法打开 Finder: {err}"))?;
    #[cfg(all(unix, not(target_os = "macos")))]
    let status = std::process::Command::new("xdg-open")
        .arg(&target)
        .spawn()
        .map_err(|err| format!("无法打开文件管理器: {err}"))?;
    let _ = status;
    Ok(())
}

#[tauri::command]
pub async fn save_export_file(
    app: AppHandle,
    default_name: String,
    data: Vec<u8>,
) -> Result<Option<String>, String> {
    let (tx, rx) = std::sync::mpsc::sync_channel::<Option<PathBuf>>(1);
    let mut builder = app.dialog().file().set_file_name(&default_name);
    if let Some(ext) = Path::new(&default_name)
        .extension()
        .and_then(|value| value.to_str())
    {
        builder = builder.add_filter(ext.to_ascii_uppercase(), &[ext]);
    }
    builder.save_file(move |selected| {
        let path = selected.and_then(|file| file.into_path().ok());
        let _ = tx.send(path);
    });
    let chosen = tauri::async_runtime::spawn_blocking(move || {
        rx.recv()
            .map_err(|err| format!("等待保存路径失败: {err}"))
    })
    .await
    .map_err(|err| format!("等待保存对话框任务异常: {err}"))??;

    let Some(path) = chosen else {
        return Ok(None);
    };
    let path_for_write = path.clone();
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(parent) = path_for_write.parent() {
            fs::create_dir_all(parent)
                .map_err(|err| format!("创建目标目录失败: {err}"))?;
        }
        fs::write(&path_for_write, data)
            .map_err(|err| format!("写入导出文件失败: {err}"))
    })
    .await
    .map_err(|err| format!("写入导出文件任务异常: {err}"))??;

    Ok(Some(path.to_string_lossy().to_string()))
}

#[tauri::command]
pub fn reveal_file_in_folder(path: String) -> Result<(), String> {
    let target = PathBuf::from(path.trim());
    if !target.exists() {
        return Err(format!("文件不存在或已被移动: {}", target.display()));
    }
    #[cfg(windows)]
    let status = std::process::Command::new("explorer.exe")
        .arg(format!("/select,{}", target.display()))
        .spawn()
        .map_err(|err| format!("无法打开资源管理器: {err}"))?;
    #[cfg(target_os = "macos")]
    let status = std::process::Command::new("open")
        .arg("-R")
        .arg(&target)
        .spawn()
        .map_err(|err| format!("无法打开 Finder: {err}"))?;
    #[cfg(all(unix, not(target_os = "macos")))]
    let status = {
        let dir = target.parent().unwrap_or(&target);
        std::process::Command::new("xdg-open")
            .arg(dir)
            .spawn()
            .map_err(|err| format!("无法打开文件管理器: {err}"))?
    };
    let _ = status;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("bond_obs_storage_test_{label}_{}_{nanos}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn pointer_priority_and_corrupt_refusal() {
        let root = make_temp_dir("priority");
        let default_dir = root.join("default");
        let pointer_dir = root.join("pointer_dir");
        let env_dir = root.join("env_dir");
        fs::create_dir_all(&default_dir).unwrap();
        fs::create_dir_all(&pointer_dir).unwrap();

        // Default when neither env nor pointer exists
        let res_default = resolve_data_dir_with(None, default_dir.clone()).unwrap();
        assert_eq!(res_default.data_dir, default_dir);
        assert!(!res_default.env_locked);

        // Write pointer -> resolves to pointer_dir
        write_pointer_atomic(&default_dir, &pointer_dir, &default_dir).unwrap();
        let res_pointer = resolve_data_dir_with(None, default_dir.clone()).unwrap();
        assert_eq!(res_pointer.data_dir, pointer_dir);
        assert_eq!(res_pointer.previous_dir, Some(default_dir.clone()));

        // Env overrides pointer
        let res_env = resolve_data_dir_with(Some(env_dir.to_str().unwrap()), default_dir.clone()).unwrap();
        assert_eq!(res_env.data_dir, env_dir);
        assert!(res_env.env_locked);

        // Corrupt storage.json must error rather than falling back to default
        fs::write(pointer_path_for(&default_dir), "{bad json").unwrap();
        let err = resolve_data_dir_with(None, default_dir.clone()).unwrap_err();
        assert!(err.contains("解析失败"));

        // Missing pointer target must error rather than falling back
        let missing = root.join("missing_target");
        fs::create_dir_all(&missing).unwrap();
        write_pointer_atomic(&default_dir, &missing, &default_dir).unwrap();
        fs::remove_dir_all(&missing).unwrap();
        let err_missing = resolve_data_dir_with(None, default_dir.clone()).unwrap_err();
        assert!(err_missing.contains("不存在"));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn path_nesting_and_writable_checks() {
        let root = make_temp_dir("nesting");
        let cur = root.join("current");
        let child = cur.join("nested");
        let sibling = root.join("sibling");
        fs::create_dir_all(&child).unwrap();
        fs::create_dir_all(&sibling).unwrap();

        assert!(validate_target_path(&cur, &cur).is_err());
        assert!(validate_target_path(&cur, &child).is_err());
        assert!(validate_target_path(&child, &cur).is_err());
        assert!(validate_target_path(&cur, &sibling).is_ok());

        check_writable_dir(&sibling).unwrap();
        let file_not_dir = root.join("not_a_dir.txt");
        fs::write(&file_not_dir, b"hi").unwrap();
        assert!(check_writable_dir(&file_not_dir).is_err());
        assert!(check_writable_dir(&root.join("nonexistent")).is_err());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn mode_detection_and_sha256_migration() {
        let root = make_temp_dir("migrate");
        let src = root.join("src");
        let dst = root.join("dst");
        fs::create_dir_all(&src).unwrap();
        fs::create_dir_all(&dst).unwrap();

        assert_eq!(detect_target_mode(&dst).unwrap(), "migrate");

        // Prepare source DB + optional files + transient files that must NOT be copied
        let mut db_bytes = SQLITE_HEADER.to_vec();
        db_bytes.extend_from_slice(&[42_u8; 4096]);
        fs::write(src.join(DB_FILENAME), &db_bytes).unwrap();
        fs::write(src.join("dm.key"), b"key-bytes").unwrap();
        fs::write(src.join("dm_credentials.enc"), b"cred-bytes").unwrap();
        fs::write(src.join("saved_workspaces.json"), b"{\"workspaces\":[]}").unwrap();
        fs::write(src.join("observatory_v2.sqlite-wal"), b"wal-bytes").unwrap();
        fs::write(src.join(".executor.lock"), b"lock").unwrap();
        fs::create_dir_all(src.join(PROFILE_DIRNAME)).unwrap();
        fs::write(src.join(PROFILE_DIRNAME).join("cache"), b"chrome").unwrap();

        migrate_files(&src, &dst).unwrap();

        assert_eq!(sha256_file(&src.join(DB_FILENAME)).unwrap(), sha256_file(&dst.join(DB_FILENAME)).unwrap());
        assert_eq!(fs::read(dst.join("dm.key")).unwrap(), b"key-bytes");
        assert_eq!(fs::read(dst.join("dm_credentials.enc")).unwrap(), b"cred-bytes");
        assert_eq!(fs::read(dst.join("saved_workspaces.json")).unwrap(), b"{\"workspaces\":[]}");
        assert!(!dst.join("observatory_v2.sqlite-wal").exists());
        assert!(!dst.join(".executor.lock").exists());
        assert!(!dst.join(PROFILE_DIRNAME).exists());

        // Existing valid SQLite triggers switch mode
        assert_eq!(detect_target_mode(&dst).unwrap(), "switch");

        // Invalid header fails switch check
        let bad_dst = root.join("bad_dst");
        fs::create_dir_all(&bad_dst).unwrap();
        fs::write(bad_dst.join(DB_FILENAME), b"not sqlite data at all").unwrap();
        assert!(detect_target_mode(&bad_dst).is_err());

        let _ = fs::remove_dir_all(&root);
    }
}
