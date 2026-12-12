//! Run user-selected EDA tools in an isolated job directory, with bounded diagnostics.
use serde::Serialize;
use serde_json::{Value, json};
use std::ffi::{CStr, CString, c_char};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

#[derive(Serialize)]
pub(crate) struct Report {
    pub(crate) status: Option<i32>,
    pub(crate) timed_out: bool,
    pub(crate) stdout: String,
    pub(crate) stderr: String,
}

impl Report {
    pub(crate) fn success(&self) -> bool {
        self.status == Some(0) && !self.timed_out
    }
}

pub(crate) fn spawn(command: &mut Command) -> Result<Child, String> {
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    command
        .spawn()
        .map_err(|error| format!("{}: {error}", command.get_program().to_string_lossy()))
}

pub(crate) fn stop(child: &mut Child) {
    #[cfg(unix)]
    {
        // SAFETY: spawn put this child and its subprocesses in a group of their own.
        unsafe extern "C" {
            fn kill(pid: i32, sig: i32) -> i32;
        }
        if let Ok(pid) = i32::try_from(child.id()) {
            unsafe {
                kill(-pid, 9);
            }
        }
    }
    let _ = child.kill();
    let _ = child.wait();
}

pub(crate) fn capture(mut stream: impl Read + Send + 'static) -> Arc<Mutex<Vec<u8>>> {
    const LIMIT: usize = 128 * 1024;
    let output = Arc::new(Mutex::new(Vec::<u8>::new()));
    let target = output.clone();
    thread::spawn(move || {
        let mut chunk = [0; 8192];
        while let Ok(size @ 1..) = stream.read(&mut chunk) {
            let mut output = target.lock().unwrap();
            let excess = (output.len() + size).saturating_sub(LIMIT);
            output.drain(..excess);
            output.extend_from_slice(&chunk[..size]);
        }
    });
    output
}

pub(crate) fn tail(buffer: &Mutex<Vec<u8>>) -> String {
    String::from_utf8_lossy(&buffer.lock().unwrap()).into_owned()
}

pub(crate) fn run(command: &mut Command, timeout: u64) -> Result<Report, String> {
    let mut child = spawn(
        command
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped()),
    )?;
    let stdout = capture(child.stdout.take().unwrap());
    let stderr = capture(child.stderr.take().unwrap());
    let start = Instant::now();
    let (status, timed_out) = loop {
        match child.try_wait() {
            Ok(Some(status)) => break (status.code(), false),
            Ok(None) if start.elapsed() < Duration::from_secs(timeout) => {
                thread::sleep(Duration::from_millis(10));
            }
            Ok(None) => {
                stop(&mut child);
                break (None, true);
            }
            Err(error) => {
                stop(&mut child);
                return Err(error.to_string());
            }
        }
    };
    // Readers run independently while the child is active. Join via channel closure in
    // bounded time, as a background process could have inherited a pipe.
    let deadline = Instant::now() + Duration::from_millis(100);
    while (Arc::strong_count(&stdout) > 1 || Arc::strong_count(&stderr) > 1)
        && Instant::now() < deadline
    {
        thread::sleep(Duration::from_millis(1));
    }
    Ok(Report {
        status,
        timed_out,
        stdout: tail(&stdout),
        stderr: tail(&stderr),
    })
}

pub(crate) fn file(value: &Path) -> Result<PathBuf, String> {
    if !value.is_absolute() || !value.is_file() {
        return Err(format!("Expected an existing file: {}", value.display()));
    }
    Ok(value.to_path_buf())
}

pub(crate) fn dir(value: &Path) -> Result<&Path, String> {
    if !value.is_absolute() || !value.is_dir() {
        return Err(format!(
            "Expected an existing directory: {}",
            value.display()
        ));
    }
    Ok(value)
}

pub(crate) unsafe fn request<'a>(input: *const c_char) -> Result<&'a str, String> {
    if input.is_null() {
        return Err("Missing job request".into());
    }
    let bytes = unsafe { CStr::from_ptr(input) };
    if bytes.count_bytes() > 1024 * 1024 {
        return Err("Job request exceeds 1 MiB".into());
    }
    bytes.to_str().map_err(|error| error.to_string())
}

pub(crate) fn reply(result: Result<Value, String>) -> *mut c_char {
    let message = match result {
        Ok(data) => json!({"data": data}),
        Err(error) => json!({"error": error}),
    };
    CString::new(message.to_string()).unwrap().into_raw()
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_eda_reply_free_v1(out: *mut c_char) {
    if !out.is_null() {
        drop(unsafe { CString::from_raw(out) });
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_run_eda_job_v1(kind: u8, input: *const c_char) -> *mut c_char {
    reply(unsafe { request(input) }.and_then(|text| match kind {
        0 => crate::rtl::testbench(text),
        1 => crate::asic::run_flow(text),
        2 => crate::physical_flow::synthesize(text),
        3 => crate::physical_flow::physical(text),
        4 => crate::power_grid::analyze(text),
        5 => crate::mask::execute(text),
        _ => Err("Unknown EDA job".into()),
    }))
}

pub(crate) fn write_new(path: &Path, data: &[u8]) -> Result<(), String> {
    std::fs::File::create_new(path)
        .and_then(|mut output| output.write_all(data))
        .map_err(|error| format!("{}: {error}", path.display()))
}
