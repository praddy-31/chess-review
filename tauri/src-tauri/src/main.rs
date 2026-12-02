#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{self, File};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::Mutex;
use std::time::Duration;

use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

struct Engine(Mutex<Option<Child>>);

fn home() -> PathBuf {
    let var = if cfg!(windows) { "USERPROFILE" } else { "HOME" };
    PathBuf::from(std::env::var(var).unwrap_or_else(|_| ".".into()))
}

fn data_dir() -> PathBuf {
    let d = if let Ok(d) = std::env::var("CHESS_REVIEW_DATA") {
        PathBuf::from(d)
    } else if cfg!(target_os = "macos") {
        home().join("Library/Application Support/Chess Review")
    } else if cfg!(windows) {
        std::env::var("APPDATA")
            .map(PathBuf::from)
            .unwrap_or_else(|_| home().join("AppData").join("Roaming"))
            .join("Chess Review")
    } else {
        std::env::var("XDG_DATA_HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|_| home().join(".local/share"))
            .join("chess-review")
    };
    let _ = fs::create_dir_all(&d);
    d
}

fn engine_dirs() -> Vec<PathBuf> {
    if cfg!(target_os = "macos") {
        vec!["/opt/homebrew/bin".into(), "/usr/local/bin".into()]
    } else if cfg!(windows) {
        vec![]
    } else {
        vec!["/usr/games".into(), "/usr/local/bin".into()]
    }
}

fn engine_command(app: &AppHandle) -> Result<Command, String> {
    if let Ok(res) = app.path().resource_dir() {
        let exe = res.join("engine").join(format!("chess-engine{}", std::env::consts::EXE_SUFFIX));
        if exe.exists() {
            return Ok(Command::new(exe));
        }
    }
    let src = std::env::var("CHESS_REVIEW_ENGINE_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../engine"));
    let script = src.join("server.py");
    if script.exists() {
        let venv = if cfg!(windows) { src.join(".venv/Scripts/python.exe") } else { src.join(".venv/bin/python3") };
        let mut c = if venv.exists() {
            Command::new(venv)
        } else if cfg!(windows) {
            Command::new("python")
        } else {
            Command::new("python3")
        };
        c.arg(script);
        return Ok(c);
    }
    Err("the engine is missing from the app bundle".into())
}

fn open_log(dir: &Path) -> std::io::Result<File> {
    let log = dir.join("engine.log");
    let _ = fs::rename(&log, dir.join("engine.log.1"));
    File::create(log)
}

fn start_failure(e: RecvTimeoutError) -> &'static str {
    match e {
        RecvTimeoutError::Disconnected => "the engine stopped while starting",
        RecvTimeoutError::Timeout => "the engine did not answer within 30 s",
    }
}

fn query_value(s: &str) -> String {
    s.bytes()
        .map(|b| if b.is_ascii_alphanumeric() { char::from(b).to_string() } else { format!("%{b:02X}") })
        .collect()
}

fn start_engine(app: &AppHandle) -> Result<(Child, u16, String), String> {
    let mut cmd = engine_command(app)?;
    let log = open_log(&data_dir()).map_err(|e| e.to_string())?;
    let mut dirs = engine_dirs();
    if let Some(p) = std::env::var_os("PATH") {
        dirs.extend(std::env::split_paths(&p));
    }
    let path = std::env::join_paths(dirs).map_err(|e| e.to_string())?;
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    let mut child = cmd
        .arg("--parent-pipe")
        .env("PATH", path)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(log))
        .spawn()
        .map_err(|e| format!("could not start the engine: {e}"))?;
    let stdout = child.stdout.take().ok_or("no stdout")?;
    let (tx, rx) = mpsc::channel::<String>();
    std::thread::spawn(move || {
        let mut first = true;
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if first {
                let _ = tx.send(line);
                first = false;
            }
        }
    });
    let line = match rx.recv_timeout(Duration::from_secs(30)) {
        Ok(l) => l,
        Err(e) => {
            let _ = child.kill();
            return Err(start_failure(e).into());
        }
    };
    let parts: Vec<&str> = line.split_whitespace().collect();
    if parts.len() == 3 && parts[0] == "LISTENING" {
        if let Ok(port) = parts[1].parse::<u16>() {
            return Ok((child, port, parts[2].to_string()));
        }
    }
    let _ = child.kill();
    Err(format!("unexpected engine output: {line}"))
}

fn main() {
    let app = tauri::Builder::default()
        .manage(Engine(Mutex::new(None)))
        .setup(|app| {
            let handle = app.handle().clone();
            match start_engine(&handle) {
                Ok((child, port, token)) => {
                    *app.state::<Engine>().0.lock().unwrap() = Some(child);
                    let url = format!("http://127.0.0.1:{port}/#{token}");
                    WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url.parse().unwrap()))
                        .title("Chess Review")
                        .inner_size(1320.0, 900.0)
                        .min_inner_size(900.0, 620.0)
                        .build()?;
                }
                Err(e) => {
                    let q = query_value(&e);
                    WebviewWindowBuilder::new(app, "error", WebviewUrl::App(format!("index.html?err={q}").into()))
                        .title("Chess Review")
                        .inner_size(640.0, 420.0)
                        .build()?;
                }
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building the app");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(mut child) = handle.state::<Engine>().0.lock().unwrap().take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_stopped_engine_is_not_reported_as_a_slow_one() {
        let (tx, rx) = mpsc::channel::<String>();
        let silent = rx.recv_timeout(Duration::from_millis(1)).unwrap_err();
        drop(tx);
        let stopped = rx.recv_timeout(Duration::from_millis(1)).unwrap_err();
        assert_eq!(start_failure(silent), "the engine did not answer within 30 s");
        assert_eq!(start_failure(stopped), "the engine stopped while starting");
    }

    #[test]
    fn the_last_log_survives_one_more_start() {
        let dir = std::env::temp_dir().join(format!("chess-review-log-test-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let read = |name: &str| fs::read_to_string(dir.join(name)).unwrap_or_default();
        for run in ["first", "second", "third"] {
            std::io::Write::write_all(&mut open_log(&dir).unwrap(), run.as_bytes()).unwrap();
        }
        assert_eq!((read("engine.log"), read("engine.log.1")), ("third".into(), "second".into()));
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn accents_reach_the_error_page_as_utf8() {
        assert_eq!(query_value("a b é’"), "a%20b%20%C3%A9%E2%80%99");
    }
}
