#[cfg(target_os = "macos")]
use block2::StackBlock;
#[cfg(target_os = "macos")]
use objc2_app_kit::{NSBitmapImageFileType, NSBitmapImageRep, NSImage};
#[cfg(target_os = "macos")]
use objc2::{msg_send, runtime::AnyObject, MainThreadMarker};
#[cfg(target_os = "macos")]
use objc2_foundation::{NSDictionary, NSError, NSString};
#[cfg(target_os = "macos")]
use objc2_web_kit::{WKContentWorld, WKWebView};
#[cfg(target_os = "macos")]
use tauri::{AppHandle, Manager};

/// Diagnostic self-capture of this app's own WKWebView. It never accesses another window and is
/// only called when the launching user explicitly supplies BOND_OBS_SELF_SCREENSHOT.
#[cfg(target_os = "macos")]
pub fn capture_own_webview(app: &AppHandle, path: String) {
    let Some(window) = app.get_webview_window("main") else { return; };
    let result = window.with_webview(move |platform| unsafe {
        let webview = &*(platform.inner() as *const WKWebView);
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
        let world = WKContentWorld::pageWorld(MainThreadMarker::new().expect("main thread"));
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
