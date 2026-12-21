#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    fs,
    io::{BufRead, BufReader},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::Duration,
};

use tauri::{path::BaseDirectory, Manager, RunEvent, Runtime};

const SIDECAR_DIR: &str = "sidecar/bumblehive-server";
#[cfg(windows)]
const SIDECAR_EXECUTABLE: &str = "bumblehive-server.exe";
#[cfg(not(windows))]
const SIDECAR_EXECUTABLE: &str = "bumblehive-server";

struct SidecarProcess {
    child: Mutex<Option<Child>>,
    directory: PathBuf,
}

impl SidecarProcess {
    fn stop(&self) {
        let mut child = self
            .child
            .lock()
            .expect("sidecar process lock is poisoned")
            .take();
        if let Some(child) = child.as_mut() {
            terminate(child);
        }
    }
}

fn resolve_sidecar<R: Runtime>(app: &tauri::App<R>) -> Result<PathBuf, Box<dyn std::error::Error>> {
    #[cfg(debug_assertions)]
    {
        let development_path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join(SIDECAR_DIR)
            .join(SIDECAR_EXECUTABLE);
        if development_path.is_file() {
            return Ok(development_path);
        }
    }

    Ok(app.path().resolve(
        format!("{SIDECAR_DIR}/{SIDECAR_EXECUTABLE}"),
        BaseDirectory::Resource,
    )?)
}

fn spawn_sidecar(executable: &Path, directory: &Path) -> std::io::Result<Child> {
    let mut child = Command::new(executable)
        .arg("--desktop")
        .arg(directory)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;

    if let Some(stdout) = child.stdout.take() {
        thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                println!("[bumblehive-server] {line}");
            }
        });
    }
    if let Some(stderr) = child.stderr.take() {
        thread::spawn(move || {
            for line in BufReader::new(stderr).lines().map_while(Result::ok) {
                eprintln!("[bumblehive-server] {line}");
            }
        });
    }
    Ok(child)
}

fn terminate(child: &mut Child) {
    #[cfg(unix)]
    unsafe {
        libc::kill(child.id() as i32, libc::SIGTERM);
    }
    #[cfg(windows)]
    let _ = child.kill();

    for _ in 0..20 {
        if child.try_wait().ok().flatten().is_some() {
            return;
        }
        thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
}

#[tauri::command]
fn server_credentials(
    state: tauri::State<'_, SidecarProcess>,
) -> Result<serde_json::Value, String> {
    let child = state.child.lock().map_err(|_| "桌面服务已停止")?;
    let pid = child.as_ref().ok_or("桌面服务已停止")?.id();
    let bytes = fs::read(state.directory.join("session.json")).map_err(|_| {
        fs::read_to_string(state.directory.join("error"))
            .unwrap_or_else(|_| "正在启动桌面服务".into())
    })?;
    let session: serde_json::Value = serde_json::from_slice(&bytes).map_err(|e| e.to_string())?;
    if session["pid"] != pid {
        return Err("桌面服务已被其他进程占用".into());
    }
    Ok(session)
}

fn show_main(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

#[cfg(windows)]
fn install_tray(app: &tauri::App) -> tauri::Result<()> {
    use tauri::menu::{Menu, MenuItem};
    use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};

    let open = MenuItem::with_id(app, "open", "打开 BumbleHive", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "退出 BumbleHive", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &quit])?;
    TrayIconBuilder::new()
        .icon(app.default_window_icon().expect("missing app icon").clone())
        .tooltip("BumbleHive")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => show_main(app),
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![server_credentials])
        .on_window_event(|window, event| {
            #[cfg(any(target_os = "macos", windows))]
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" && window.hide().is_ok() {
                    api.prevent_close();
                }
            }
        })
        .setup(|app| {
            #[cfg(windows)]
            install_tray(app)?;
            let directory = app.path().app_data_dir()?.join("service");
            let _ = fs::remove_file(directory.join("error"));
            let child = spawn_sidecar(&resolve_sidecar(app)?, &directory)?;
            app.manage(SidecarProcess {
                child: Mutex::new(Some(child)),
                directory,
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("failed to build BumbleHive desktop application");

    app.run(|app_handle, event| match event {
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => show_main(app_handle),
        RunEvent::Exit => app_handle.state::<SidecarProcess>().stop(),
        _ => {}
    });
}
