#[cfg(all(target_os = "macos", debug_assertions))]
use block2::StackBlock;
#[cfg(all(target_os = "macos", debug_assertions))]
use objc2_app_kit::{NSBitmapImageFileType, NSBitmapImageRep, NSImage};
#[cfg(all(target_os = "macos", debug_assertions))]
use objc2::{msg_send, runtime::AnyObject, MainThreadMarker};
#[cfg(all(target_os = "macos", debug_assertions))]
use objc2_foundation::{NSDictionary, NSError, NSString};
#[cfg(all(target_os = "macos", debug_assertions))]
use objc2_web_kit::{WKContentWorld, WKWebView};
#[cfg(all(target_os = "macos", debug_assertions))]
use tauri::{AppHandle, Manager};

/// Diagnostic self-capture of this app's own WKWebView. It never accesses another window and is
/// only called when the launching user explicitly supplies BOND_OBS_SELF_SCREENSHOT.
///
/// `script` is optional: when a reviewer supplies BOND_OBS_SNAPSHOT_SCRIPT, it runs in the page
/// world first, then the capture waits briefly so the requested native-window state has actually
/// rendered. Both steps are reviewer-only diagnostics and never part of product behaviour.
#[cfg(all(target_os = "macos", debug_assertions))]
pub fn capture_own_webview(app: &AppHandle, path: String, script: Option<String>) {
    let Some(window) = app.get_webview_window("main") else { return; };
    if let Some(script) = script {
        let dispatch = window.with_webview(move |platform| unsafe {
            let webview = &*(platform.inner() as *const WKWebView);
            let world = WKContentWorld::pageWorld(MainThreadMarker::new().expect("main thread"));
            let block = StackBlock::new(|result: *mut AnyObject, error: *mut NSError| {
                if !error.is_null() {
                    let description: *mut NSString = msg_send![error, localizedDescription];
                    eprintln!("WEBVIEW_SNAPSHOT_SCRIPT_ERROR={}", &*description);
                } else if !result.is_null() {
                    let description: *mut NSString = msg_send![result, description];
                    println!("WEBVIEW_SNAPSHOT_SCRIPT={}", &*description);
                }
            });
            webview.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler(&NSString::from_str(&script), None, None, &world, Some(&block));
        });
        if let Err(error) = dispatch {
            eprintln!("Self webview script dispatch failed: {error}");
        }
        // Give the scripted navigation a moment to paint before the capture runs.
        std::thread::sleep(std::time::Duration::from_secs(5));
    }
    let result = window.with_webview(move |platform| unsafe {
        let webview = &*(platform.inner() as *const WKWebView);
        let world = WKContentWorld::pageWorld(MainThreadMarker::new().expect("main thread"));
        let diagnostic = NSString::from_str(r#"return (async()=>{const out={origin:location.origin,hasTauri:!!window.__TAURI__};try{const c=await __TAURI__.core.invoke('get_backend_config');out.config={baseUrl:c.baseUrl,base_url:c.base_url,tokenLength:(c.token||'').length};const r=await fetch(c.baseUrl+'/api/observatory/meta',{headers:{'X-Local-Token':c.token}});out.fetchStatus=r.status;out.fetchText=(await r.text()).slice(0,120)}catch(e){out.error=String(e);out.stack=e.stack}return JSON.stringify(out)})()"#);
        let diagnostic_block = StackBlock::new(|result: *mut AnyObject, error: *mut NSError| {
            if !error.is_null() {
                let description: *mut NSString = msg_send![error, localizedDescription];
                println!("WEBVIEW_DIAGNOSTIC_ERROR={}", &*description);
            } else if !result.is_null() {
                let description: *mut NSString = msg_send![result, description];
                println!("WEBVIEW_DIAGNOSTIC={}", &*description);
            }
        });
        webview.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler(&diagnostic, None, None, &world, Some(&diagnostic_block));
        let block = StackBlock::new(move |image: *mut NSImage, error: *mut NSError| {
            if !error.is_null() || image.is_null() {
                eprintln!("Self webview snapshot failed: image={image:p}, error={error:p}");
                return;
            }
            let Some(tiff) = (*image).TIFFRepresentation() else { return; };
            let Some(bitmap) = NSBitmapImageRep::imageRepWithData(&tiff) else { return; };
            let properties = NSDictionary::new();
            let Some(data) = bitmap.representationUsingType_properties(NSBitmapImageFileType::PNG, &properties) else { return; };
            let output = NSString::from_str(&path);
            if !data.writeToFile_atomically(&output, true) {
                eprintln!("Could not write self webview snapshot");
            }
        });
        webview.takeSnapshotWithConfiguration_completionHandler(None, &block);
    });
    if let Err(error) = result {
        eprintln!("Self webview capture dispatch failed: {error}");
    }
}
