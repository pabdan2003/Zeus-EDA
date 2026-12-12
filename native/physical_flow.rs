use crate::eda_jobs::{dir, file, run, write_new};
use serde::Deserialize;
use serde_json::{Value, json};
use std::fmt::Write as _;
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Deserialize)]
struct Synthesis {
    sources: Vec<PathBuf>,
    top: String,
    liberty: PathBuf,
    yosys: PathBuf,
    work: PathBuf,
}

fn simple(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 128
        && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

fn quote(path: &Path) -> Result<String, String> {
    let path = path.to_str().ok_or("Yosys requires UTF-8 paths")?;
    if path.contains(['\n', '\r', '"', '\\']) {
        return Err("Unsupported character in Yosys path".into());
    }
    Ok(format!("\"{path}\""))
}

pub(crate) fn synthesize(text: &str) -> Result<Value, String> {
    let config: Synthesis = serde_json::from_str(text).map_err(|e| e.to_string())?;
    dir(&config.work)?;
    if !simple(&config.top)
        || config.top.as_bytes()[0].is_ascii_digit()
        || config.sources.is_empty()
        || config.sources.len() > 256
    {
        return Err("Use a valid synthesis module and 1–256 source files".into());
    }
    let liberty = quote(&file(&config.liberty)?)?;
    let mut script = String::new();
    for source in &config.sources {
        writeln!(script, "read_verilog -sv {}", quote(&file(source)?)?).unwrap();
    }
    writeln!(
        script,
        "hierarchy -check -top {}\nsynth -top {} -noabc",
        config.top, config.top
    )
    .unwrap();
    writeln!(
        script,
        "dfflibmap -liberty {liberty}\nabc -liberty {liberty}"
    )
    .unwrap();
    writeln!(
        script,
        "clean\nread_liberty -lib -ignore_miss_func -ignore_miss_dir {liberty}\ncheck -assert"
    )
    .unwrap();
    writeln!(script, "tee -o mapped-stat.json stat -json -liberty {liberty}\nwrite_verilog -noattr -blackboxes mapped-library.v\nwrite_verilog -noattr mapped.v").unwrap();
    let script_path = config.work.join("synth.ys");
    write_new(&script_path, script.as_bytes())?;
    let report = run(
        Command::new(file(&config.yosys)?)
            .current_dir(&config.work)
            .args(["-Q", "-T", "-s"])
            .arg(&script_path),
        300,
    )?;
    let netlist = config.work.join("mapped.v");
    let stats = config.work.join("mapped-stat.json");
    let ok = report.success() && netlist.is_file() && stats.is_file();
    let result = json!({"status": if ok { "mapped" } else { "error" }, "report": report,
        "netlist": ok.then_some(netlist), "statistics": ok.then_some(stats), "top": config.top});
    write_new(
        &config.work.join("synthesis.json"),
        result.to_string().as_bytes(),
    )?;
    Ok(result)
}

#[derive(Deserialize)]
struct Physical {
    orfs: PathBuf,
    revision: String,
    design_config: PathBuf,
    platform: String,
    design: String,
    make: PathBuf,
    work: PathBuf,
    #[serde(default = "default_timeout")]
    timeout: u64,
}

fn default_timeout() -> u64 {
    1200
}

pub(crate) fn physical(text: &str) -> Result<Value, String> {
    let cfg: Value = serde_json::from_str(text).map_err(|e| e.to_string())?;
    if let Some(period) = cfg.get("ppa_period_ns") {
        if !period.as_f64().is_some_and(|p| p > 0.) {
            return Err("Invalid PPA period".into());
        }
        return crate::ppa::optimize(cfg);
    }
    implementation(text, "base")
}

pub(crate) fn implementation(text: &str, mode: &str) -> Result<Value, String> {
    let flow: Physical = serde_json::from_str(text).map_err(|e| e.to_string())?;
    dir(&flow.work)?;
    let flow_dir = flow.orfs.join("flow");
    file(&flow_dir.join("Makefile"))?;
    let config = file(&flow.design_config)?;
    if !simple(&flow.design)
        || !flow.platform.split('-').all(simple)
        || flow.revision.len() != 40
        || !flow.revision.bytes().all(|b| b.is_ascii_hexdigit())
    {
        return Err("Provide an ORFS Git revision, platform and DESIGN_NICKNAME".into());
    }
    let rev = run(
        Command::new("git")
            .arg("-C")
            .arg(&flow.orfs)
            .args(["rev-parse", "HEAD"]),
        15,
    )?;
    if !rev.success() || !rev.stdout.trim().eq_ignore_ascii_case(&flow.revision) {
        return Err(format!(
            "ORFS revision mismatch: expected {}, found {}",
            flow.revision,
            rev.stdout.trim()
        ));
    }
    let report = run(
        Command::new(file(&flow.make)?)
            .current_dir(flow_dir)
            .arg(format!("DESIGN_CONFIG={}", config.display()))
            .arg(format!("WORK_HOME={}", flow.work.display()))
            .args(match mode {
                "hierarchy" => &[
                    "SYNTH_HIERARCHICAL=1",
                    "SYNTH_MINIMUM_KEEP_SIZE=1",
                    "GPL_ROUTABILITY_DRIVEN=1",
                ][..],
                "area" => &[
                    "ABC_AREA=1",
                    "PLACE_DENSITY=0.50",
                    "GPL_ROUTABILITY_DRIVEN=1",
                ],
                "spread" => &[
                    "PLACE_DENSITY=0.35",
                    "GPL_ROUTABILITY_DRIVEN=1",
                    "GPL_TIMING_DRIVEN=1",
                    "HOLD_SLACK_MARGIN=0.05",
                ],
                _ => &[],
            })
            .args(["FLOW_VARIANT=base", "finish"]),
        flow.timeout.clamp(1, 7200),
    )?;
    let suffix = Path::new(&flow.platform).join(&flow.design).join("base");
    let products = flow.work.join("results").join(&suffix);
    let mut artifacts = serde_json::Map::new();
    for (key, name) in [
        ("gds", "6_final.gds"),
        ("def", "6_final.def"),
        ("netlist", "6_final.v"),
        ("spef", "6_final.spef"),
    ] {
        let path = products.join(name);
        if std::fs::metadata(&path).is_ok_and(|meta| meta.is_file() && meta.len() > 0) {
            artifacts.insert(key.into(), json!(path));
        }
    }
    let metrics = flow.work.join("logs").join(suffix).join("6_report.json");
    if metrics.is_file() {
        artifacts.insert("metrics".into(), json!(metrics));
    }
    let complete =
        report.success() && artifacts.contains_key("gds") && artifacts.contains_key("def");
    let result = json!({"status": if complete { "routed" } else { "error" }, "report": report,
        "artifacts": artifacts, "revision": flow.revision, "platform": flow.platform, "design": flow.design});
    write_new(
        &flow.work.join("physical.json"),
        result.to_string().as_bytes(),
    )?;
    Ok(result)
}
