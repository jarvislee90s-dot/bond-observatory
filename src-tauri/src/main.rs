#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod sidecar;
#[cfg(all(target_os = "macos", debug_assertions))]
mod snapshot;

use sidecar::SidecarState;
use tauri::{Manager, RunEvent, WindowEvent};

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .setup(|app| {
            let state = sidecar::start(app.handle()).map_err(|error| error.to_string())?;
            app.manage(state);
            sidecar::show_when_healthy(app.handle().clone());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![sidecar::get_backend_config])
        .on_window_event(|window, event| {
            if matches!(event, WindowEvent::CloseRequested { .. }) {
                sidecar::shutdown(&window.state::<SidecarState>());
            }
        })
        .build(tauri::generate_context!())
        .expect("build Bond Observatory desktop application");
    app.run(|handle, event| {
        if matches!(event, RunEvent::ExitRequested { .. }) {
            sidecar::shutdown(&handle.state::<SidecarState>());
        }
    });
}
