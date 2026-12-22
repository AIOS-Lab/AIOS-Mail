use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::Mutex;
use tauri::image::Image;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State, WindowEvent};
use uuid::Uuid;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

struct CoreProcess {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

impl CoreProcess {
    fn spawn() -> Result<Self, String> {
        let python = std::env::var("AIOS_MAIL_PYTHON").unwrap_or_else(|_| "python".to_string());
        let worker = resolve_worker_path();
        if !worker.is_file() {
            return Err(error_json("core_unavailable"));
        }

        let mut cmd = Command::new(python);
        cmd.arg("-B")
            .arg(&worker)
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());

        if let Some(parent) = worker.parent() {
            cmd.current_dir(parent);
        }

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd.spawn().map_err(|_| error_json("core_unavailable"))?;
        let stdin = child.stdin.take().ok_or_else(|| error_json("core_unavailable"))?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| error_json("core_unavailable"))?;

        Ok(Self {
            child,
            stdin,
            stdout: BufReader::new(stdout),
        })
    }

    fn shutdown(mut self) {
        drop(self.stdin);
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

pub struct CoreBridge {
    process: Mutex<Option<CoreProcess>>,
}

impl Default for CoreBridge {
    fn default() -> Self {
        Self {
            process: Mutex::new(None),
        }
    }
}

impl CoreBridge {
    fn call(&self, op: &str, args: Value) -> Result<Value, String> {
        let request_id = Uuid::new_v4().to_string();
        let payload = json!({
            "request_id": request_id,
            "op": op,
            "args": args,
        });
        let line = serde_json::to_string(&payload).map_err(|_| error_json("invalid_request"))?;

        let mut guard = self
            .process
            .lock()
            .map_err(|_| error_json("core_unavailable"))?;

        if guard.is_none() {
            *guard = Some(CoreProcess::spawn()?);
        }

        let proc = guard.as_mut().ok_or_else(|| error_json("core_unavailable"))?;
        if proc.stdin.write_all(line.as_bytes()).is_err()
            || proc.stdin.write_all(b"\n").is_err()
            || proc.stdin.flush().is_err()
        {
            if let Some(old) = guard.take() {
                old.shutdown();
            }
            return Err(error_json("core_unavailable"));
        }

        loop {
            let mut resp_line = String::new();
            match proc.stdout.read_line(&mut resp_line) {
                Ok(0) | Err(_) => {
                    if let Some(old) = guard.take() {
                        old.shutdown();
                    }
                    return Err(error_json("core_unavailable"));
                }
                Ok(_) => {
                    let trimmed = resp_line.trim();
                    if trimmed.is_empty() {
                        continue;
                    }
                    let parsed: Value =
                        serde_json::from_str(trimmed).map_err(|_| error_json("invalid_response"))?;
                    if parsed.get("request_id").and_then(Value::as_str) == Some(request_id.as_str())
                    {
                        return Ok(parsed);
                    }
                }
            }
        }
    }

    fn shutdown(&self) {
        if let Ok(mut guard) = self.process.lock() {
            if let Some(proc) = guard.take() {
                proc.shutdown();
            }
        }
    }
}

fn resolve_worker_path() -> PathBuf {
    if let Ok(custom) = std::env::var("AIOS_MAIL_CORE_WORKER") {
        let p = PathBuf::from(custom);
        if p.is_file() {
            return p;
        }
    }

    let manifest_candidate = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("core")
        .join("core_worker.py");
    if manifest_candidate.is_file() {
        return manifest_candidate;
    }

    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let bundled = dir.join("core").join("core_worker.py");
            if bundled.is_file() {
                return bundled;
            }
        }
    }

    manifest_candidate
}

fn error_json(code: &str) -> String {
    json!({
        "ok": false,
        "error": { "code": code }
    })
    .to_string()
}

#[tauri::command]
fn core_call(
    state: State<'_, CoreBridge>,
    op: String,
    args: Option<Value>,
) -> Result<Value, String> {
    if op.trim().is_empty() {
        return Err(error_json("invalid_command"));
    }
    state.call(op.trim(), args.unwrap_or_else(|| json!({})))
}

#[tauri::command]
fn pick_save_path(default_filename: String) -> Result<Option<String>, String> {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let script = concat!(
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; ",
            "Add-Type -AssemblyName System.Windows.Forms; ",
            "$d = New-Object System.Windows.Forms.SaveFileDialog; ",
            "$d.FileName = $env:AIOS_SAVE_FILENAME; ",
            "$dl = Join-Path $env:USERPROFILE 'Downloads'; ",
            "if (Test-Path $dl) { $d.InitialDirectory = $dl }; ",
            "$d.OverwritePrompt = $true; ",
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { ",
            "[Console]::Out.Write($d.FileName) }"
        );
        let output = Command::new("powershell")
            .args(["-NoProfile", "-STA", "-Command", script])
            .env("AIOS_SAVE_FILENAME", default_filename)
            .creation_flags(CREATE_NO_WINDOW)
            .output()
            .map_err(|e| format!("save_dialog_failed: {e}"))?;
        if !output.status.success() {
            return Err("save_dialog_failed".to_string());
        }
        let path = String::from_utf8_lossy(&output.stdout).trim().to_string();
        if path.is_empty() {
            Ok(None)
        } else {
            Ok(Some(path))
        }
    }
    #[cfg(not(windows))]
    {
        let _ = default_filename;
        Ok(None)
    }
}

#[tauri::command]
fn pick_open_files() -> Result<Vec<String>, String> {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let script = concat!(
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; ",
            "Add-Type -AssemblyName System.Windows.Forms; ",
            "$d = New-Object System.Windows.Forms.OpenFileDialog; ",
            "$d.Multiselect = $true; ",
            "$d.Title = '选择附件'; ",
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { ",
            "foreach ($f in $d.FileNames) { [Console]::Out.WriteLine($f) } }"
        );
        let output = Command::new("powershell")
            .args(["-NoProfile", "-STA", "-Command", script])
            .creation_flags(CREATE_NO_WINDOW)
            .output()
            .map_err(|e| format!("open_dialog_failed: {e}"))?;
        if !output.status.success() {
            return Err("open_dialog_failed".to_string());
        }
        let text = String::from_utf8_lossy(&output.stdout);
        let files: Vec<String> = text
            .lines()
            .map(|l| l.trim().to_string())
            .filter(|l| !l.is_empty())
            .collect();
        Ok(files)
    }
    #[cfg(not(windows))]
    {
        Ok(Vec::new())
    }
}

fn show_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .manage(CoreBridge::default())
        .invoke_handler(tauri::generate_handler![core_call, pick_save_path, pick_open_files])
        .setup(|app| {
            let open = MenuItem::with_id(app, "open", "打开主窗口", true, None::<&str>)?;
            let sync = MenuItem::with_id(app, "sync", "立即同步全部邮箱", true, None::<&str>)?;
            let sep1 = PredefinedMenuItem::separator(app)?;
            let inbox = MenuItem::with_id(app, "inbox", "收件箱", true, None::<&str>)?;
            let compose = MenuItem::with_id(app, "compose", "撰写 / 起草回复", true, None::<&str>)?;
            let command = MenuItem::with_id(app, "command", "命令面板 (Ctrl+K)", true, None::<&str>)?;
            let settings = MenuItem::with_id(app, "settings", "打开设置", true, None::<&str>)?;
            let sep2 = PredefinedMenuItem::separator(app)?;
            let mute = CheckMenuItem::with_id(app, "mute", "静音提醒", true, false, None::<&str>)?;
            let sep3 = PredefinedMenuItem::separator(app)?;
            let quit = MenuItem::with_id(app, "quit", "退出 AIOS-Mail", true, None::<&str>)?;

            let menu = Menu::with_items(
                app,
                &[
                    &open, &sync, &sep1, &inbox, &compose, &command, &settings, &sep2, &mute,
                    &sep3, &quit,
                ],
            )?;

            let tray_icon = Image::from_bytes(include_bytes!("../icons/tray.png"))?;
            let mute_item = mute.clone();

            let _ = TrayIconBuilder::new()
                .icon(tray_icon)
                .tooltip("AIOS-Mail · 桌面邮箱")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        show_main_window(tray.app_handle());
                    }
                })
                .on_menu_event(move |app, event| match event.id().as_ref() {
                    "open" => {
                        show_main_window(app);
                    }
                    "sync" => {
                        let _ = app.emit("tray://action", "sync");
                    }
                    "inbox" => {
                        show_main_window(app);
                        let _ = app.emit("tray://action", "inbox");
                    }
                    "compose" => {
                        show_main_window(app);
                        let _ = app.emit("tray://action", "compose");
                    }
                    "command" => {
                        show_main_window(app);
                        let _ = app.emit("tray://action", "command");
                    }
                    "settings" => {
                        show_main_window(app);
                        let _ = app.emit("tray://action", "settings");
                    }
                    "mute" => {
                        let checked = mute_item.is_checked().unwrap_or(false);
                        let _ = mute_item.set_checked(!checked);
                        let _ = app.emit("tray://action", "toggle_mute");
                    }
                    "quit" => {
                        app.state::<CoreBridge>().shutdown();
                        app.exit(0);
                    }
                    _ => {}
                })
                .build(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building AIOS-Mail desktop application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            app_handle.state::<CoreBridge>().shutdown();
        }
    });
}
