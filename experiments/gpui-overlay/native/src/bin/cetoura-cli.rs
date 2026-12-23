//! Same wire protocol as app/control.py. No Python or GUI dependency.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::{File, OpenOptions},
    io::{Read, Write},
    os::windows::{
        fs::OpenOptionsExt,
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
        process::CommandExt,
    },
    path::{Path, PathBuf},
    process::{self, Command, Stdio},
    ptr::{null, null_mut},
    thread,
    time::Duration,
};
use windows_sys::Win32::{
    Foundation::*,
    Security::{Cryptography::*, *},
    Storage::FileSystem::*,
    System::{Performance::*, Pipes::*, Threading::*},
};

const VERSION: &str = "cetoura-0.0.10/1";
const HELP:&str="鲸尾本机控制台\ncetoura-cli start | status | load | release | wav FILE | latest | format | quit\nformat 从 UTF-8 标准输入读取。";
type Failure = (i32, &'static str);
type Result<T> = std::result::Result<T, Failure>;
const INVALID: Failure = (2, "invalid input or arguments");
const MISSING: Failure = (3, "instance or file not found");
const BUSY: Failure = (3, "existing or incompatible instance");
const ERROR: Failure = (6, "busy, incompatible endpoint or invalid request");
const TIMEOUT: Failure = (5, "timeout; check status before retrying");

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|x| format!("{x:02x}")).collect()
}

fn identity(pid: u32) -> Result<(String, PathBuf)> {
    unsafe {
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if h.is_null() {
            return Err(ERROR);
        }
        let proc = OwnedHandle::from_raw_handle(h);
        let mut token = null_mut();
        if OpenProcessToken(proc.as_raw_handle(), TOKEN_QUERY, &mut token) == 0 {
            return Err(ERROR);
        }
        let token = OwnedHandle::from_raw_handle(token);
        let info = |kind, buf: &mut [u64], size: u32| -> Result<()> {
            let mut len = 0;
            if GetTokenInformation(
                token.as_raw_handle(),
                kind,
                buf.as_mut_ptr().cast(),
                size,
                &mut len,
            ) == 0
            {
                return Err(ERROR);
            }
            Ok(())
        };
        let mut buf = [0u64; 128];
        info(TokenUser, &mut buf, 1024)?;
        let sid = (*(buf.as_ptr() as *const TOKEN_USER)).User.Sid;
        let mut key =
            std::slice::from_raw_parts(sid as *const u8, GetLengthSid(sid) as usize).to_vec();
        info(TokenStatistics, &mut buf, 1024)?;
        key.extend(buf[1].to_le_bytes()); // AuthenticationId follows TokenId
        for field in [TokenSessionId, TokenElevation] {
            info(field, &mut buf, 4)?;
            key.extend((buf[0] as u32).to_le_bytes());
        }
        let mut path = [0u16; 32768];
        let mut len = path.len() as u32;
        if QueryFullProcessImageNameW(h, 0, path.as_mut_ptr(), &mut len) == 0 {
            return Err(ERROR);
        }
        Ok((
            hex(&key),
            PathBuf::from(String::from_utf16(&path[..len as usize]).map_err(|_| ERROR)?),
        ))
    }
}

fn clock() -> f64 {
    let (mut ticks, mut hz) = (0, 0);
    unsafe {
        QueryPerformanceCounter(&mut ticks);
        QueryPerformanceFrequency(&mut hz);
    }
    ticks as f64 / hz as f64
}

struct Endpoint {
    key: String,
    host: PathBuf,
    name: String,
}
impl Endpoint {
    fn new() -> Result<Self> {
        let (key, exe) = identity(process::id())?;
        let host = exe.with_file_name(option_env!("CETOURA_HOST_NAME").unwrap_or("cetoura.exe"));
        let scope = format!("{}|{}", key, host.to_string_lossy().to_lowercase());
        let name = format!(
            r"\\.\pipe\cetoura-{}",
            &hex(&Sha256::digest(scope.as_bytes()))[..32]
        );
        Ok(Self { key, host, name })
    }
    fn exchange(&self, action: &str, data: &[u8], seconds: u64) -> Result<(i32, String)> {
        let mut pipe = OpenOptions::new()
            .read(true)
            .write(true)
            .security_qos_flags(SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION)
            .open(&self.name)
            .map_err(|e| {
                if e.raw_os_error() == Some(2) {
                    MISSING
                } else {
                    ERROR
                }
            })?;
        let h = pipe.as_raw_handle();
        let mut pid = 0;
        let mut nonce = [0u8; 16];
        unsafe {
            if SetNamedPipeHandleState(h, &PIPE_READMODE_MESSAGE, null(), null()) == 0
                || GetNamedPipeServerProcessId(h, &mut pid) == 0
                || BCryptGenRandom(
                    null_mut(),
                    nonce.as_mut_ptr(),
                    16,
                    BCRYPT_USE_SYSTEM_PREFERRED_RNG,
                ) != 0
            {
                return Err(ERROR);
            }
        }
        let (key, image) = identity(pid)?;
        if key != self.key || !same_path(&image, &self.host) {
            return Err(ERROR);
        }
        let id = hex(&nonce);
        let row = json!({"v":VERSION,"action":action,"id":id,"deadline":clock()+seconds as f64});
        // Exactly one write per message. Never retry a short or uncertain send.
        let send = |f: &mut File, b: &[u8]| {
            if f.write(b).ok() == Some(b.len()) {
                Ok(())
            } else {
                Err(ERROR)
            }
        };
        send(&mut pipe, row.to_string().as_bytes())?;
        if !data.is_empty() {
            send(&mut pipe, data)?;
        }
        let mut buf = vec![0; 1024 * 1024];
        let count = pipe.read(&mut buf).map_err(|_| ERROR)?;
        let (reply, code, value): (String, i32, Value) =
            serde_json::from_slice(&buf[..count]).map_err(|_| ERROR)?;
        if reply != id || !matches!(code, 0 | 2..=6) {
            return Err(ERROR);
        }
        send(&mut pipe, b"+")?;
        Ok((
            code,
            match value {
                Value::String(s) => s,
                v => v.to_string(),
            },
        ))
    }
    fn run(&self, action: &str, data: &[u8], seconds: u64) -> Result<(i32, String)> {
        if action != "start" {
            return self.exchange(action, data, seconds);
        }
        match self.exchange("status", &[], 8) {
            Err(MISSING) => {}
            other => return other,
        }
        let mutex: Vec<u16> = r"Global\cetoura.SingleInstance"
            .encode_utf16()
            .chain([0])
            .collect();
        unsafe {
            let h = OpenMutexW(0x100000, 0, mutex.as_ptr());
            if !h.is_null() {
                CloseHandle(h);
                return Err(BUSY);
            }
            if GetLastError() != ERROR_FILE_NOT_FOUND {
                return Err(BUSY);
            }
        }
        if !self.host.is_file() {
            return Err(MISSING);
        }
        let mut child = Command::new(&self.host)
            .current_dir(self.host.parent().ok_or(ERROR)?)
            .creation_flags(CREATE_NO_WINDOW)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|_| ERROR)?;
        for _ in 0..150 {
            thread::sleep(Duration::from_millis(100));
            if child.try_wait().map_err(|_| ERROR)?.is_some() {
                return Err((3, "startup failed"));
            }
            match self.exchange("status", &[], 8) {
                Err(MISSING) => {}
                other => return other,
            }
        }
        Err(TIMEOUT)
    }
}
fn same_path(a: &Path, b: &Path) -> bool {
    a.to_string_lossy().to_lowercase() == b.to_string_lossy().to_lowercase()
}
fn bounded(input: impl Read, max: u64) -> Result<Vec<u8>> {
    let mut body = vec![];
    input
        .take(max + 1)
        .read_to_end(&mut body)
        .map_err(|_| ERROR)?;
    if body.is_empty() || body.len() as u64 > max {
        return Err(INVALID);
    }
    Ok(body)
}
fn run() -> Result<(i32, String)> {
    let mut args = std::env::args_os().skip(1);
    let action = args
        .next()
        .and_then(|a| a.into_string().ok())
        .ok_or((2, HELP))?;
    let data = match action.as_str() {
        "-h" | "--help" => return Ok((0, HELP.into())),
        "format" => {
            if args.len() != 0 {
                return Err(INVALID);
            }
            bounded(std::io::stdin(), 65536)?
        }
        "wav" => {
            let path = args.next().ok_or(INVALID)?;
            bounded(
                File::open(path).map_err(|e| {
                    if e.kind() == std::io::ErrorKind::NotFound {
                        MISSING
                    } else {
                        ERROR
                    }
                })?,
                40 * 1024 * 1024,
            )?
        }
        "status" | "start" | "quit" | "latest" | "load" | "release" => vec![],
        _ => return Err((2, HELP)),
    };
    if args.next().is_some() {
        return Err(INVALID);
    }
    let seconds = match action.as_str() {
        "load" | "wav" => 120,
        "start" => 24,
        _ => 8,
    };
    let (tx, rx) = std::sync::mpsc::channel();
    thread::spawn(move || {
        let _ = tx.send(Endpoint::new().and_then(|ep| ep.run(&action, &data, seconds)));
    });
    rx.recv_timeout(Duration::from_secs(seconds + 1))
        .map_err(|_| TIMEOUT)?
}
fn main() {
    let (code, result) = run().unwrap_or_else(|(c, v)| (c, v.into()));
    let out = if code == 0 {
        writeln!(std::io::stdout(), "{result}")
    } else {
        writeln!(std::io::stderr(), "{result}")
    };
    process::exit(if out.is_err() { 6 } else { code })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn limits() {
        assert!(bounded(&b"12"[..], 2).is_ok());
        assert!(bounded(&b"123"[..], 2).is_err());
        assert!(!same_path(Path::new("one/a.exe"), Path::new("two/a.exe")));
        assert!(same_path(Path::new("中文 A.exe"), Path::new("中文 a.exe")));
        assert!(identity(process::id()).is_ok());
    }
}
