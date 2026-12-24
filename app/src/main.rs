//! Formshy's window. The app itself is the program next to it (see engine.py), which
//! serves a private page on this computer and prints the address, once, to us only.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader, Error, Result};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;

use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

struct Engine(Mutex<Option<Child>>);

fn main() {
    tauri::Builder::default()
        .manage(Engine(Mutex::new(None)))
        .setup(|app| {
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
                .title("Formshy")
                .inner_size(1180.0, 820.0)
                .min_inner_size(420.0, 480.0)
                .disable_drag_drop_handler() // Or the page never hears about a dropped PDF.
                .on_navigation(ours)
                .build()?;
            let app = app.handle().clone();
            thread::spawn(move || open(&app, &window));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("the window can't open")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                if let Some(mut engine) = app.state::<Engine>().0.lock().unwrap().take() {
                    drop(engine.stdin.take()); // It ends by itself when this closes.
                    let _ = engine.wait();
                }
            }
        });
}

/// The window shows our own pages and nothing else.
fn ours(url: &Url) -> bool {
    matches!(
        (url.scheme(), url.host_str()),
        ("tauri", _) | ("http" | "https", Some("tauri.localhost")) | ("http", Some("127.0.0.1"))
    )
}

fn open(app: &AppHandle, window: &WebviewWindow) {
    let shown = start(app).and_then(|url| window.navigate(url).map_err(Error::other));
    if let Err(error) = shown {
        eprintln!("{error}");
        let _ = window.eval(
            "document.getElementById('now').textContent = \
             \"Formshy couldn't start. Close it and open it again, or install it again.\"",
        );
    }
}

fn start(app: &AppHandle) -> Result<Url> {
    let folder = app.path().resource_dir().map_err(Error::other)?;
    let program: PathBuf = folder.join("engine").join(format!("engine{}", std::env::consts::EXE_SUFFIX));
    let mut command = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW, or a black window opens too.
    }
    let mut engine = command.stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
    let mut address = String::new();
    let said = engine.stdout.take().map(BufReader::new);
    app.state::<Engine>().0.lock().unwrap().replace(engine);
    said.map(|mut out| out.read_line(&mut address)).transpose()?;
    address.trim().parse().map_err(Error::other)
}
