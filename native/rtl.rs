use crate::eda_jobs::{capture, dir, file, reply, request, run, spawn, stop, tail, write_new};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeSet, HashSet};
use std::ffi::c_char;
use std::fmt::Write as _;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

#[derive(Deserialize)]
struct Design {
    sources: Vec<PathBuf>,
    #[serde(default)]
    includes: Vec<PathBuf>,
    top: String,
    #[serde(default)]
    iverilog: PathBuf,
    #[serde(default)]
    vvp: PathBuf,
    work: PathBuf,
}

#[derive(Deserialize)]
struct Testbench {
    #[serde(flatten)]
    design: Design,
    #[serde(default)]
    args: Vec<String>,
    timeout: u64,
    verilator: Option<PathBuf>,
    verilator_coverage: Option<PathBuf>,
    #[serde(default)]
    seeds: Vec<u32>,
}

fn identifier(s: &str) -> bool {
    let mut bytes = s.bytes();
    bytes
        .next()
        .is_some_and(|b| b.is_ascii_alphabetic() || b == b'_')
        && s.len() <= 128
        && bytes.all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'$'))
}

fn compile(
    design: &Design,
    harness: Option<&Path>,
    timeout: u64,
) -> Result<crate::eda_jobs::Report, String> {
    if !identifier(&design.top) || design.sources.is_empty() || design.sources.len() > 256 {
        return Err("Use a valid top module and 1–256 SystemVerilog source files".into());
    }
    let mut compiler = Command::new(file(&design.iverilog)?);
    compiler
        .current_dir(dir(&design.work)?)
        .args([
            "-g2012",
            "-gassertions",
            "-Wportbind",
            "-s",
            if harness.is_some() {
                "nodalab_rtl_host"
            } else {
                &design.top
            },
        ])
        .args(["-o", "simulation.vvp"]);
    for include in &design.includes {
        compiler.arg("-I").arg(dir(include)?);
    }
    for source in &design.sources {
        compiler.arg(file(source)?);
    }
    if let Some(path) = harness {
        compiler.arg(path);
    }
    run(&mut compiler, timeout)
}

pub(crate) fn testbench(text: &str) -> Result<Value, String> {
    let test: Testbench = serde_json::from_str(text).map_err(|e| e.to_string())?;
    let timeout = test.timeout.clamp(1, 600);
    if test.seeds.len() > 32 || test.seeds.contains(&0) {
        return Err("Use up to 32 positive seeds".into());
    }
    let design = &test.design;
    let verilator = test.verilator.is_some();
    if verilator
        && (!identifier(&design.top) || design.sources.is_empty() || design.sources.len() > 256)
    {
        return Err("Use a valid top module and 1–256 SystemVerilog source files".into());
    }
    let compiled = if let Some(exe) = &test.verilator {
        let mut compiler = Command::new(file(exe)?);
        compiler.current_dir(dir(&design.work)?).args([
            "--binary",
            "--timing",
            "--assert",
            "--coverage",
            "--trace-vcd",
            "-j",
            "2",
            "--top-module",
            &design.top,
            "-o",
            "nodalab_tb",
        ]);
        for include in &design.includes {
            compiler.arg(format!("-I{}", dir(include)?.display()));
        }
        for source in &design.sources {
            compiler.arg(file(source)?);
        }
        run(&mut compiler, timeout)?
    } else {
        compile(design, None, timeout)?
    };
    let mut runs = Vec::new();
    let mut traces = Vec::new();
    let mut data = Vec::new();
    let seeds = if test.seeds.is_empty() {
        vec![None]
    } else {
        test.seeds.iter().copied().map(Some).collect()
    };
    if compiled.success() {
        for (index, seed) in seeds.iter().enumerate() {
            let dir = if test.seeds.is_empty() {
                design.work.clone()
            } else {
                design.work.join(format!("run-{}", index + 1))
            };
            if dir != design.work {
                std::fs::create_dir(&dir).map_err(|e| e.to_string())?;
            }
            let mut simulator = if verilator {
                Command::new(file(&design.work.join("obj_dir/nodalab_tb"))?)
            } else {
                let mut command = Command::new(file(&design.vvp)?);
                command.arg("-N").arg(design.work.join("simulation.vvp"));
                command
            };
            simulator.current_dir(&dir).args(&test.args);
            if let Some(seed) = seed {
                if verilator {
                    simulator.arg(format!("+verilator+seed+{seed}"));
                }
                simulator.arg(format!("+seed={seed}"));
            }
            if verilator {
                simulator.arg("+verilator+coverage+file+coverage.dat");
            }
            let report = run(&mut simulator, timeout)?;
            runs.push(json!({"seed": seed, "report": report}));
            for entry in std::fs::read_dir(dir).map_err(|e| e.to_string())?.flatten() {
                let path = entry.path();
                if entry.file_type().is_ok_and(|kind| kind.is_file())
                    && path.extension().is_some_and(|ext| ext == "vcd")
                {
                    traces.push(path);
                } else if path.file_name().is_some_and(|name| name == "coverage.dat")
                    && path.is_file()
                {
                    data.push(path);
                }
            }
        }
    }
    traces.sort();
    let coverage = if let Some(exe) = &test.verilator_coverage {
        let summary = design.work.join("coverage.info");
        if data.is_empty() {
            json!({"inputs": data, "info": null, "report": null})
        } else {
            let report = run(
                Command::new(file(exe)?)
                    .current_dir(&design.work)
                    .arg("--write-info")
                    .arg(&summary)
                    .args(&data),
                timeout,
            )?;
            json!({"inputs": data, "info": summary.is_file().then_some(summary), "report": report})
        }
    } else {
        Value::Null
    };
    let summary = json!({"compile": compiled, "simulation": runs.first().map(|item| &item["report"]),
                       "runs": runs, "traces": traces, "coverage": coverage});
    write_new(
        &design.work.join("testbench.json"),
        summary.to_string().as_bytes(),
    )?;
    Ok(summary)
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Direction {
    Input,
    Output,
}

#[derive(Deserialize)]
struct Port {
    name: String,
    direction: Direction,
    nets: Vec<String>,
}

#[derive(Deserialize)]
struct CoSim {
    #[serde(flatten)]
    design: Design,
    #[serde(default)]
    clock: String,
    #[serde(default)]
    half_period_ns: u32,
    #[serde(default)]
    clocks: Vec<Clock>,
    voltage: f64,
    threshold: f64,
    ports: Vec<Port>,
}

#[derive(Deserialize)]
struct Clock {
    port: String,
    half_period_ps: u64,
    #[serde(default)]
    first_edge_ps: Option<u64>,
}

struct Schedule {
    next: Vec<u64>,
    levels: u32,
    time: u64,
}

impl Schedule {
    fn next_time(&self) -> u64 {
        *self.next.iter().min().unwrap()
    }

    fn advance(&mut self, clocks: &[Clock]) -> Result<(u64, Vec<usize>), String> {
        let time = self.next_time();
        if time >= (1 << 53) {
            return Err("RTL timeline exceeds its supported range".into());
        }
        let mut changed = Vec::new();
        for (index, (next, clock)) in self.next.iter_mut().zip(clocks).enumerate() {
            if *next == time {
                *next += clock.half_period_ps;
                self.levels ^= 1 << index;
                changed.push(index);
            }
        }
        let delay = time - self.time;
        self.time = time;
        Ok((delay, changed))
    }
}

impl CoSim {
    fn validate(&mut self) -> Result<(), String> {
        if self.clocks.is_empty() && !self.clock.is_empty() {
            self.clocks.push(Clock {
                port: self.clock.clone(),
                half_period_ps: u64::from(self.half_period_ns) * 1000,
                first_edge_ps: None,
            });
        }
        if !(1..=32).contains(&self.clocks.len())
            || self.design.top == "nodalab_rtl_host"
            || !self.voltage.is_finite()
            || !self.threshold.is_finite()
            || self.threshold <= 0.0
            || self.threshold >= self.voltage
            || self.ports.is_empty()
            || self.ports.len() > 64
        {
            return Err("Invalid RTL clock, voltage, threshold or port count".into());
        }
        let mut names = HashSet::new();
        for clock in &self.clocks {
            if !identifier(&clock.port)
                || !names.insert(&clock.port)
                || !(1..=1_000_000_000_000).contains(&clock.half_period_ps)
                || !(1..=1_000_000_000_000)
                    .contains(&clock.first_edge_ps.unwrap_or(clock.half_period_ps))
            {
                return Err(format!("Invalid clock port or timing: {}", clock.port));
            }
        }
        let mut driven = BTreeSet::new();
        let mut out = 0;
        for port in &self.ports {
            if !identifier(&port.name)
                || !names.insert(&port.name)
                || !(1..=32).contains(&port.nets.len())
                || port
                    .nets
                    .iter()
                    .any(|net| net.is_empty() || net.len() > 256)
            {
                return Err(format!("Invalid RTL port {}", port.name));
            }
            if matches!(port.direction, Direction::Output) {
                for net in &port.nets {
                    if matches!(net.to_ascii_lowercase().as_str(), "0" | "gnd")
                        || !driven.insert(net)
                    {
                        return Err(format!("RTL output net {net} is ground or is driven twice"));
                    }
                }
                out += 1;
            }
        }
        if out == 0 {
            return Err("Map at least one RTL output".into());
        }
        Ok(())
    }

    fn harness(&self) -> String {
        let mut code = String::from(
            "`timescale 1ps/1ps\nmodule nodalab_rtl_host;\ninteger count, request;\ntime delta;\n",
        );
        let hi = self.clocks.len() - 1;
        writeln!(code, "reg [{hi}:0] clocks = 0, next_clocks;").unwrap();
        let mut bindings: Vec<_> = self
            .clocks
            .iter()
            .enumerate()
            .map(|(i, clock)| format!(".{}(clocks[{i}])", clock.port))
            .collect();
        let mut inputs = vec![
            "request".to_string(),
            "delta".to_string(),
            "next_clocks".to_string(),
        ];
        let mut outputs = Vec::new();
        for (i, port) in self.ports.iter().enumerate() {
            let name = format!("port_{i}");
            let width = port.nets.len();
            let input = matches!(port.direction, Direction::Input);
            writeln!(
                code,
                "{} [{}:0] {name};",
                if input { "reg" } else { "wire" },
                width - 1
            )
            .unwrap();
            bindings.push(format!(".{}({name})", port.name));
            if input {
                inputs.push(name);
            } else {
                outputs.push(name);
            }
        }
        writeln!(
            code,
            "{} dut({});\ninitial begin",
            self.design.top,
            bindings.join(", ")
        )
        .unwrap();
        writeln!(
            code,
            "#1; $display(\"@NODALAB ready\"); $fflush();\nforever begin"
        )
        .unwrap();
        writeln!(
            code,
            "count = $fscanf(32'h80000000, \"%d %d{}\", {});",
            " %b".repeat(inputs.len() - 2),
            inputs.join(", ")
        )
        .unwrap();
        writeln!(code, "if (count != {}) $finish;", inputs.len()).unwrap();
        // Allow NBA assignments on each clock edge to settle before reporting outputs.
        writeln!(code, "#(delta - 1) clocks = next_clocks; #1;").unwrap();
        writeln!(
            code,
            "$display(\"@NODALAB %0d{}\", request, {});\n$fflush();\nend\nend\nendmodule",
            " %b".repeat(outputs.len()),
            outputs.join(", ")
        )
        .unwrap();
        code
    }
}

struct Session {
    config: CoSim,
    child: Child,
    lines: Receiver<String>,
    errors: Arc<Mutex<Vec<u8>>>,
    cycle: u32,
    sequence: u32,
    schedule: Schedule,
    failed: bool,
    terminated: bool,
}

impl Drop for Session {
    fn drop(&mut self) {
        self.terminate();
    }
}

impl Session {
    fn terminate(&mut self) {
        if !self.terminated {
            stop(&mut self.child);
            self.terminated = true;
        }
    }

    fn receive(&mut self) -> Result<String, String> {
        self.lines
            .recv_timeout(Duration::from_secs(2))
            .map_err(|_| {
                self.failed = true;
                self.terminate();
                format!("RTL simulator stopped responding: {}", tail(&self.errors))
            })
    }

    fn start(input: &str) -> Result<Self, String> {
        let mut config: CoSim = serde_json::from_str(input).map_err(|e| e.to_string())?;
        config.validate()?;
        let source = config.design.work.join("nodalab_rtl_host.sv");
        write_new(&source, config.harness().as_bytes())?;
        let result = compile(&config.design, Some(&source), 30)?;
        if !result.success() || result.stderr.contains("expects ") {
            return Err(format!("RTL bridge compilation failed: {}", result.stderr));
        }
        let mut child = spawn(
            Command::new(file(&config.design.vvp)?)
                .current_dir(&config.design.work)
                .args(["-N", "simulation.vvp"])
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped()),
        )?;
        let errors = capture(child.stderr.take().unwrap());
        let mut stream = BufReader::new(child.stdout.take().unwrap());
        let (send, lines) = mpsc::sync_channel(4);
        thread::spawn(move || {
            let mut line = Vec::new();
            // Truncate overlong simulator log lines without accumulating them.
            while let Ok(bytes) = stream.fill_buf() {
                if bytes.is_empty() {
                    break;
                }
                let end = bytes.iter().position(|byte| *byte == b'\n');
                let used = end.map_or(bytes.len(), |i| i + 1);
                if line.len() <= 4096 {
                    line.extend_from_slice(&bytes[..used.min(4097 - line.len())]);
                }
                stream.consume(used);
                if end.is_some() {
                    if line.starts_with(b"@NODALAB ") && line.len() <= 4096 {
                        let _ =
                            send.try_send(String::from_utf8_lossy(&line[9..]).trim().to_owned());
                    }
                    line.clear();
                }
            }
        });
        let schedule = Schedule {
            next: config
                .clocks
                .iter()
                .map(|clock| clock.first_edge_ps.unwrap_or(clock.half_period_ps))
                .collect(),
            levels: 0,
            time: 0,
        };
        let mut session = Self {
            config,
            child,
            lines,
            errors,
            cycle: 0,
            sequence: 0,
            schedule,
            failed: false,
            terminated: false,
        };
        if session.receive()? != "ready" {
            return Err("Unexpected RTL handshake".into());
        }
        Ok(session)
    }

    fn step(&mut self, input: &str, cycle: bool) -> Result<Value, String> {
        let nets = serde_json::from_str(input).map_err(|e| e.to_string())?;
        if !cycle {
            return self.edge(&nets);
        }
        // The original API advances one full period with its inputs held constant.
        if self.config.clocks.len() != 1 {
            return Err("Use edge stepping when several clocks are configured".into());
        }
        self.edge(&nets)?;
        self.edge(&nets)
    }

    fn edge(&mut self, nets: &std::collections::HashMap<String, f64>) -> Result<Value, String> {
        if self.failed {
            return Err("Restart the RTL session".into());
        }
        let next = self
            .sequence
            .checked_add(1)
            .filter(|&n| n <= i32::MAX as u32)
            .ok_or("RTL cycle count overflow")?;
        let (delay, changed) = self.schedule.advance(&self.config.clocks)?;
        let mut line = format!("{next} {delay} {:b}", self.schedule.levels);
        for port in self
            .config
            .ports
            .iter()
            .filter(|port| matches!(port.direction, Direction::Input))
        {
            line.push(' ');
            for net in port.nets.iter().rev() {
                line.push(match nets.get(net) {
                    Some(&volts) if volts >= self.config.threshold => '1',
                    Some(_) => '0',
                    None => 'x',
                });
            }
        }
        line.push('\n');
        if let Err(error) = self
            .child
            .stdin
            .as_mut()
            .unwrap()
            .write_all(line.as_bytes())
        {
            self.failed = true;
            return Err(format!("RTL simulator closed: {error}"));
        }
        let result = self.receive()?;
        let response = result.split_ascii_whitespace().collect::<Vec<_>>();
        let outputs = self
            .config
            .ports
            .iter()
            .filter(|port| matches!(port.direction, Direction::Output));
        if response.first().and_then(|s| s.parse().ok()) != Some(next)
            || response.len() != outputs.clone().count() + 1
        {
            self.failed = true;
            return Err("Unexpected RTL cycle response".into());
        }
        let mut logic = serde_json::Map::new();
        let mut driven = serde_json::Map::new();
        for (port, bits) in outputs.zip(&response[1..]) {
            if bits.len() != port.nets.len() || !bits.bytes().all(|b| b"01xXzZ".contains(&b)) {
                self.failed = true;
                return Err(format!("Invalid RTL output {}", port.name));
            }
            for (net, bit) in port.nets.iter().zip(bits.chars().rev()) {
                logic.insert(net.clone(), json!(bit.to_ascii_uppercase().to_string()));
                if matches!(bit, '0' | '1') {
                    driven.insert(
                        net.clone(),
                        json!(if bit == '1' { self.config.voltage } else { 0.0 }),
                    );
                }
            }
        }
        self.sequence = next;
        if changed.contains(&0) && self.schedule.levels & 1 == 0 {
            self.cycle += 1;
        }
        let changes: Vec<_> = changed
            .iter()
            .map(|&i| {
                json!({
                    "port": self.config.clocks[i].port,
                    "high": self.schedule.levels & (1 << i) != 0,
                })
            })
            .collect();
        let time_ps = self.schedule.time;
        Ok(
            json!({"cycle": self.cycle, "time_ps": time_ps, "seconds": (time_ps + 1) as f64 * 1e-12,
                  "changes": changes, "logic": logic, "drivers": driven}),
        )
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_rtl_open_v1(
    input: *const c_char,
    handle: *mut *mut std::ffi::c_void,
) -> *mut c_char {
    if handle.is_null() {
        return reply(Err("Missing RTL session handle".into()));
    }
    let result = unsafe { request(input) }.and_then(Session::start);
    reply(result.map(|s| {
        unsafe { *handle = Box::into_raw(Box::new(s)).cast() };
        json!(true)
    }))
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_rtl_step_v1(
    handle: *mut std::ffi::c_void,
    input: *const c_char,
) -> *mut c_char {
    let Some(session) = (unsafe { handle.cast::<Session>().as_mut() }) else {
        return reply(Err("RTL session is closed".into()));
    };
    reply(unsafe { request(input) }.and_then(|text| session.step(text, true)))
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_rtl_next_v1(handle: *mut std::ffi::c_void) -> u64 {
    unsafe { handle.cast::<Session>().as_ref() }
        .filter(|s| !s.failed)
        .map_or(0, |s| s.schedule.next_time())
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_rtl_edge_v1(
    handle: *mut std::ffi::c_void,
    input: *const c_char,
) -> *mut c_char {
    let Some(session) = (unsafe { handle.cast::<Session>().as_mut() }) else {
        return reply(Err("RTL session is closed".into()));
    };
    reply(unsafe { request(input) }.and_then(|text| session.step(text, false)))
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_rtl_free_v1(handle: *mut std::ffi::c_void) {
    if !handle.is_null() {
        drop(unsafe { Box::from_raw(handle.cast::<Session>()) });
    }
}
