use serde::Serialize;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager, State};
use tauri_plugin_shell::process::CommandChild;
use tauri_plugin_shell::ShellExt;

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BackendConfig {
    pub base_url: String,
    pub token: String,
}

pub struct SidecarState {
    port: u16,
    token: String,
    child: Mutex<Option<CommandChild>>,
    closing: AtomicBool,
}

pub fn allocate_free_port() -> u16 {
    TcpListener::bind(("127.0.0.1", 0))
        .expect("bind loopback ephemeral port")
        .local_addr()
        .expect("read loopback port")
        .port()
}

pub fn generate_local_token() -> String {
    let mut bytes = [0_u8; 32];
    getrandom::fill(&mut bytes).expect("operating-system CSPRNG");
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn local_request(port: u16, method: &str, path: &str, token: &str) -> bool {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(150)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(300)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(300)));
    let request = format!(
        "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: tauri://localhost\r\nX-Local-Token: {token}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut response = String::new();
    let _ = stream.read_to_string(&mut response);
    response.starts_with("HTTP/1.1 200") || response.starts_with("HTTP/1.0 200")
}

#[cfg(windows)]
fn bind_kill_on_parent_exit(pid: u32) {
    use std::mem::{size_of, zeroed};
    use windows_sys::Win32::Foundation::CloseHandle;
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, SetInformationJobObject,
        JobObjectExtendedLimitInformation, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE};

    // SAFETY: every handle below is owned by this function. The job handle is
    // deliberately leaked for the lifetime of the desktop process: Windows
    // closes it when the process exits and then terminates every assigned
    // sidecar process, including PyInstaller's extraction child.
    unsafe {
        let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            eprintln!("Could not create the sidecar kill-on-close job object");
            return;
        }
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const _,
            size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        ) == 0
        {
            eprintln!("Could not configure the sidecar kill-on-close job object");
            CloseHandle(job);
            return;
        }
        let process = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid);
        if process.is_null() {
            eprintln!("Could not open the sidecar process to assign its job object");
            CloseHandle(job);
            return;
        }
        let assigned = AssignProcessToJobObject(job, process);
        CloseHandle(process);
        if assigned == 0 {
            // The plugin's own process-group job still terminates the sidecar on
            // explicit shutdown; the Python parent-PID watchdog covers crashes.
            eprintln!("Could not assign the sidecar to the kill-on-close job object");
            CloseHandle(job);
            return;
        }
        // The job handle intentionally stays open for the parent's lifetime:
        // HANDLE has no Drop, so leaving this scope neither closes it nor kills
        // the assigned sidecar. Windows closes it when the desktop process exits.
    }
}

#[cfg(not(windows))]
fn bind_kill_on_parent_exit(_pid: u32) {}

pub fn start(app: &AppHandle) -> Result<SidecarState, Box<dyn std::error::Error>> {
    let port = allocate_free_port();
    let token = generate_local_token();
    let command = app.shell()
        .sidecar("bond-observatory-sidecar")?
        .env("BOND_OBS_PORT", port.to_string())
        .env("BOND_OBS_TOKEN", &token)
        .env("BOND_OBS_PARENT_PID", std::process::id().to_string())
        .kill_on_drop(true)
        // POSIX: dedicated process group so one kill reaps PyInstaller's child too.
        // Windows: starts the sidecar suspended and puts it in a plugin-owned job
        // object before it can spawn children, then resumes it.
        .set_process_group(true);
    let (mut events, child) = command.spawn()?;
    // Extra kill-on-close job: the plugin job terminates on explicit shutdown,
    // this one also covers an abrupt desktop exit (crash or forced kill).
    bind_kill_on_parent_exit(child.pid());
    tauri::async_runtime::spawn(async move { while events.recv().await.is_some() {} });
    Ok(SidecarState { port, token, child: Mutex::new(Some(child)), closing: AtomicBool::new(false) })
}

pub fn show_when_healthy(app: AppHandle) {
    std::thread::spawn(move || {
        let state = app.state::<SidecarState>();
        let (port, token) = (state.port, state.token.clone());
        let deadline = Instant::now() + Duration::from_secs(15);
        while Instant::now() < deadline {
            if local_request(port, "GET", "/api/health", &token)
                && local_request(port, "GET", "/api/observatory/meta", &token) {
                if let Some(window) = app.get_webview_window("main") { let _ = window.show(); }
                // Reviewer diagnostics only: a release build never executes an externally
                // supplied script, and only a debug macOS build runs the screenshot hook.
                #[cfg(all(target_os = "macos", debug_assertions))]
                if let Ok(path) = std::env::var("BOND_OBS_SELF_SCREENSHOT") {
                    let app_handle = app.clone();
                    std::thread::spawn(move || {
                        std::thread::sleep(Duration::from_secs(2));
                        let script = std::env::var("BOND_OBS_SNAPSHOT_SCRIPT").ok();
                        crate::snapshot::capture_own_webview(&app_handle, path, script);
                    });
                }
                return;
            }
            std::thread::sleep(Duration::from_millis(150));
        }
        if let Some(window) = app.get_webview_window("main") {
            let _ = window.set_title("Bond Observatory — 本地服务启动失败");
            let _ = window.show();
        }
    });
}

#[tauri::command]
pub fn get_backend_config(state: State<'_, SidecarState>) -> BackendConfig {
    BackendConfig { base_url: format!("http://127.0.0.1:{}", state.port), token: state.token.clone() }
}

pub fn shutdown(state: &SidecarState) {
    if state.closing.swap(true, Ordering::SeqCst) { return; }
    let _ = local_request(state.port, "POST", "/api/shutdown", &state.token);
    let deadline = Instant::now() + Duration::from_secs(2);
    while Instant::now() < deadline {
        if !local_request(state.port, "GET", "/api/health", &state.token) { break; }
        std::thread::sleep(Duration::from_millis(50));
    }
    // Always reap the child. PyInstaller may have a second extraction process even after the
    // HTTP listener has closed, so returning early on a failed health probe would leak it.
    if let Ok(mut slot) = state.child.lock() {
        if let Some(child) = slot.take() { let _ = child.kill(); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rust_port_allocation_and_token_entropy() {
        let port = allocate_free_port();
        assert!(port > 1024);
        assert!(TcpListener::bind(("127.0.0.1", port)).is_ok());
        let first = generate_local_token();
        let second = generate_local_token();
        assert_eq!(first.len(), 64);
        assert!(first.bytes().all(|value| value.is_ascii_hexdigit() && !value.is_ascii_uppercase()));
        assert_ne!(first, second);
    }
}
