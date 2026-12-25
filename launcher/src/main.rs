//! Starts Lumira Studio from wherever this file sits, such as a USB stick.
//!
//! The app and a private Python are packed inside this program. They are unpacked into the
//! Lumira folder the first time, and nothing is ever written anywhere else on the computer.
#![cfg_attr(windows, windows_subsystem = "windows")]

use std::error::Error;
use std::fs::{self, File, TryLockError};
use std::io;
use std::path::{Component, Path, PathBuf};
use std::process::{Command, Stdio};

const APP: &[u8] = include_bytes!("../payload/app.tar.gz");
const PYTHON: &[u8] = include_bytes!("../payload/python.tar.gz");
const APP_VERSION: &str = include_str!("../payload/app.version");
/// SHA-256 of the Python archive. engine_setup.py writes the same stamp.
const PYTHON_STAMP: &str = include_str!("../payload/python.sha256");

#[cfg(windows)]
const PLATFORM: &str = "windows-x64";
#[cfg(target_os = "macos")]
const PLATFORM: &str = "macos-arm64";
#[cfg(target_os = "linux")]
const PLATFORM: &str = "linux-x64";

#[cfg(windows)]
const PYTHON_EXE: &str = "python.exe";
#[cfg(not(windows))]
const PYTHON_EXE: &str = "bin/python3.13";

type Res<T> = Result<T, Box<dyn Error>>;

fn main() {
    if let Err(err) = run() {
        // Automated tests have nobody to click a message away.
        if std::env::args().any(|a| a == "--no-open") {
            eprintln!("{err}");
        } else {
            show_error(&err.to_string());
        }
        std::process::exit(1);
    }
}

fn run() -> Res<()> {
    let me = own_path()?;
    if me.components().any(|c| c.as_os_str() == "AppTranslocation") {
        return Err("macOS opened Lumira from a temporary place. Use Finder to move Lumira to your USB stick or \
                    another folder, then open it from there."
            .into());
    }
    let root = lumira_root(&me)?;
    // Windows programs stop at 260 characters, and the engine's own folders need most of that.
    if cfg!(windows) && root.to_string_lossy().encode_utf16().count() > 70 {
        return Err(format!("This folder's path is too long for Windows:\n{}\n\nMove Lumira closer to the top of the drive, for example D:\\Lumira.", root.display()).into());
    }
    fs::create_dir_all(root.join("logs"))
        .map_err(|e| format!("Lumira cannot write to {}.\n{e}", root.display()))?;

    // Held until we exit, so a second double-click does not unpack over the first.
    // Drives that cannot lock files just go without.
    let lock = File::create(root.join("logs").join(format!("{PLATFORM}.lock")))?;
    if let Err(TryLockError::WouldBlock) = lock.try_lock() {
        return show_running(&root);
    }

    unpack_app(&root)?;
    let python = unpack_python(&root)?;
    start(&root, &me, &python)
}

/// The file the user opened: the AppImage or the .app, not the program inside it.
fn own_path() -> Res<PathBuf> {
    if let Some(image) = std::env::var_os("APPIMAGE").filter(|_| std::env::var_os("APPDIR").is_some()) {
        return Ok(image.into());
    }
    let exe = std::env::current_exe()?;
    let bundle = exe.ancestors().find(|p| p.extension().is_some_and(|e| e == "app"));
    Ok(bundle.unwrap_or(&exe).to_path_buf())
}

/// The folder we sit in if it is Lumira's own, otherwise a "Lumira" folder next to us.
/// This way the Windows, Linux and macOS files can sit side by side and share one folder.
fn lumira_root(me: &Path) -> Res<PathBuf> {
    if let Some(root) = std::env::var_os("LUMIRA_ROOT").filter(|r| !r.is_empty()) {
        return Ok(root.into());
    }
    let here = me.parent().ok_or("Lumira could not find its own folder.")?;
    let is_root = here.join("app/web_server.py").exists() || here.file_name().is_some_and(|n| n == "Lumira");
    Ok(if is_root { here.to_path_buf() } else { here.join("Lumira") })
}

fn version(text: &str) -> Vec<u32> {
    text.trim().split('.').map(|n| n.parse().unwrap_or(0)).collect()
}

/// Unpacks our copy of the app unless the folder already has this version or a newer one.
fn unpack_app(root: &Path) -> Res<()> {
    let have = fs::read_to_string(root.join("app/VERSION")).unwrap_or_default();
    // A Git checkout is somebody's work in progress; leave it alone.
    if root.join(".git").exists() || version(&have) >= version(APP_VERSION) {
        return Ok(());
    }
    unpack(APP, &root.join("app"))?;
    // Written last, so an interrupted copy is done again next time.
    fs::write(root.join("app/VERSION"), APP_VERSION)?;
    Ok(())
}

fn unpack_python(root: &Path) -> Res<PathBuf> {
    let base = root.join("engine").join(PLATFORM);
    let dir = base.join("python");
    let exe = dir.join(PYTHON_EXE);
    let stamp = dir.join(".lumira-python");
    let newer_app = version(&fs::read_to_string(root.join("app/VERSION")).unwrap_or_default()) > version(APP_VERSION);
    // An old launcher must not throw away what a newer one put on the drive.
    if exe.exists() && (newer_app || fs::read_to_string(&stamp).is_ok_and(|s| s.trim() == PYTHON_STAMP.trim())) {
        return Ok(exe);
    }
    let fresh = base.join("python.new");
    remove_dir(&fresh)?;
    unpack(PYTHON, &fresh)?;
    fs::write(fresh.join(".lumira-python"), PYTHON_STAMP.trim())?;
    // The packages live inside the Python folder, so they have to be installed again too.
    let _ = fs::remove_file(base.join("engine.json"));
    remove_dir(&dir)?;
    fs::rename(&fresh, &dir)?;
    Ok(exe)
}

/// Lumira already runs from this folder, perhaps without a window. Ask it to show one.
fn show_running(root: &Path) -> Res<()> {
    let python = root.join("engine").join(PLATFORM).join("python").join(PYTHON_EXE);
    let mut cmd = Command::new(python);
    cmd.arg("-s").arg(root.join("app").join("web_server.py")).arg("--show").env("LUMIRA_ROOT", root);
    hide_console(&mut cmd);
    match cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status() {
        Ok(status) if status.success() => Ok(()),
        _ => Err("Lumira is already starting from this folder. Give it a moment.".into()),
    }
}

/// Keeps Windows from flashing a black window for the programs we start.
fn hide_console(_cmd: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        _cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
}

fn remove_dir(dir: &Path) -> io::Result<()> {
    match fs::remove_dir_all(dir) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

/// Unpacks regular files only. exFAT has no links, and the payload does not need any.
fn unpack(data: &[u8], dest: &Path) -> Res<()> {
    let failed = |e: io::Error| format!("Lumira could not unpack itself into {}.\n{e}", dest.display());
    let mut archive = tar::Archive::new(flate2::read::GzDecoder::new(data));
    for entry in archive.entries()? {
        let mut entry = entry?;
        let path = entry.path()?.into_owned();
        if !entry.header().entry_type().is_file() || !path.components().all(|c| matches!(c, Component::Normal(_))) {
            continue;
        }
        let target = dest.join(path);
        fs::create_dir_all(target.parent().unwrap_or(dest)).map_err(failed)?;
        let mut out = File::create(&target).map_err(failed)?;
        io::copy(&mut entry, &mut out).map_err(failed)?;
        #[cfg(unix)]
        if entry.header().mode()? & 0o111 != 0 {
            use std::os::unix::fs::PermissionsExt;
            // exFAT has no permissions to set and marks everything as runnable already.
            let _ = fs::set_permissions(&target, fs::Permissions::from_mode(0o755));
        }
    }
    Ok(())
}

fn start(root: &Path, me: &Path, python: &Path) -> Res<()> {
    let log_path = root.join("logs").join("lumira.log");
    let log = File::create(&log_path)?;
    let tmp = root.join("cache").join("tmp");
    fs::create_dir_all(&tmp)?;

    let mut cmd = Command::new(python);
    cmd.arg("-s").arg(root.join("app").join("web_server.py")).arg("--launched").args(std::env::args_os().skip(1));
    // Any Python set up on this computer must not leak in.
    for name in ["PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "VIRTUAL_ENV", "CONDA_PREFIX"] {
        cmd.env_remove(name);
    }
    // This computer's own settings: where its Hugging Face models are, and its temp folder for the browser.
    for (host, name) in [
        ("LUMIRA_HOST_HF_HOME", "HF_HOME"),
        ("LUMIRA_HOST_HF_HUB_CACHE", "HF_HUB_CACHE"),
        ("LUMIRA_HOST_TMPDIR", "TMPDIR"),
        ("LUMIRA_HOST_TEMP", "TEMP"),
        ("LUMIRA_HOST_TMP", "TMP"),
    ] {
        if let Some(value) = std::env::var_os(name) {
            cmd.env(host, value);
        }
    }
    cmd.env("LUMIRA_ROOT", root)
        .env("LUMIRA_LAUNCHER", me)
        .env("PYTHONUTF8", "1")
        .env("PYTHONUNBUFFERED", "1")
        .env("TMPDIR", &tmp)
        .env("TEMP", &tmp)
        .env("TMP", &tmp)
        // The drive must not stay in use because of us.
        .current_dir(root)
        .stdin(Stdio::piped())
        .stdout(log.try_clone()?)
        .stderr(log);
    hide_console(&mut cmd);
    let mut child = cmd.spawn().map_err(|e| {
        format!("Lumira's Python did not start from {}.\n{e}\n\nIf this is a USB stick, it may be mounted so that programs cannot run from it.", python.display())
    })?;
    // Kept open on purpose: the app quits when this end closes, even if we are killed.
    let stdin = child.stdin.take();
    let status = child.wait()?;
    drop(stdin);
    if status.success() {
        return Ok(());
    }
    let text = fs::read(&log_path).map(|b| String::from_utf8_lossy(&b).into_owned()).unwrap_or_default();
    let lines: Vec<&str> = text.lines().collect();
    let tail = lines[lines.len().saturating_sub(6)..].join("\n");
    Err(format!("Lumira stopped unexpectedly.\n\n{tail}\n\nThe full log is {}", log_path.display()).into())
}

#[cfg(windows)]
fn show_error(text: &str) {
    #[link(name = "user32")]
    unsafe extern "system" {
        fn MessageBoxW(hwnd: *mut core::ffi::c_void, text: *const u16, caption: *const u16, kind: u32) -> i32;
    }
    let wide = |s: &str| s.encode_utf16().chain(Some(0)).collect::<Vec<u16>>();
    // SAFETY: both strings end in a zero and outlive the call.
    unsafe { MessageBoxW(std::ptr::null_mut(), wide(text).as_ptr(), wide("Lumira Studio").as_ptr(), 0x10) };
}

#[cfg(target_os = "macos")]
fn show_error(text: &str) {
    eprintln!("{text}");
    let script = "on run a\ndisplay alert \"Lumira Studio\" message (item 1 of a) as critical\nend run";
    let _ = Command::new("/usr/bin/osascript").args(["-e", script, text]).output();
}

#[cfg(target_os = "linux")]
fn show_error(text: &str) {
    eprintln!("{text}");
    if std::env::var_os("DISPLAY").is_none() && std::env::var_os("WAYLAND_DISPLAY").is_none() {
        return;
    }
    let tries: [(&str, &[&str]); 3] = [
        ("zenity", &["--error", "--no-markup", "--title=Lumira Studio", "--text"]),
        ("kdialog", &["--title", "Lumira Studio", "--error"]),
        ("xmessage", &["-center"]),
    ];
    for (tool, args) in tries {
        if Command::new(tool).args(args).arg(text).stderr(Stdio::null()).status().is_ok() {
            return;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn versions_compare_by_number() {
        assert!(version("1.10.0") > version("1.9.3"));
        assert!(version("") < version("1.0.0\n"));
        assert_eq!(version("1.0.0\r\n"), version("1.0.0"));
    }

    #[test]
    fn root_is_shared_between_launchers() {
        let dir = std::env::temp_dir().join(format!("lumira-test-{}", std::process::id()));
        fs::create_dir_all(dir.join("Lumira")).unwrap();
        assert_eq!(lumira_root(&dir.join("Lumira.AppImage")).unwrap(), dir.join("Lumira"));
        assert_eq!(lumira_root(&dir.join("Lumira/Lumira")).unwrap(), dir.join("Lumira"));
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn payload_unpacks_and_skips_nothing_needed() {
        let dir = std::env::temp_dir().join(format!("lumira-unpack-{}", std::process::id()));
        unpack(APP, &dir).unwrap();
        assert!(dir.join("web_server.py").exists() && dir.join("web/index.html").exists());
        fs::remove_dir_all(dir).unwrap();
    }
}
