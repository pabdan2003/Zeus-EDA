//! IHP SG13G2 verification using the versioned KLayout decks and KPEX.
use crate::eda_jobs::{Report, dir, file, run, write_new};
use serde::Deserialize;
use serde_json::{Value, json};
use std::fs;
use std::io::{BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Deserialize)]
struct Flow {
    pdk: PathBuf,
    revision: String,
    #[serde(default)]
    layout: PathBuf,
    #[serde(default)]
    schematic: PathBuf,
    top: String,
    klayout: Option<PathBuf>,
    pex_lvsdb: Option<PathBuf>,
    kpex: Option<PathBuf>,
    work: PathBuf,
    stage: Stage,
    #[serde(default = "default_drc")]
    drc: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Stage {
    Drc,
    Lvs,
    Pex,
    All,
}

fn default_drc() -> String {
    "full".to_owned()
}

fn klayout_executable(flow: &Flow) -> Result<PathBuf, String> {
    file(
        flow.klayout
            .as_deref()
            .ok_or("KLayout is required for this stage")?,
    )
}

fn with_switch(command: &mut Command, key: &str, value: impl AsRef<str>) {
    command.arg("-rd").arg(format!("{key}={}", value.as_ref()));
}

fn record(work: &Path, name: &str, report: &Report) -> Result<(), String> {
    let data = serde_json::to_vec_pretty(report).map_err(|e| e.to_string())?;
    write_new(&work.join(format!("{name}.json")), &data)
}

fn klayout(
    flow: &Flow,
    deck: &Path,
    name: &str,
    extension: &str,
) -> Result<(Command, PathBuf), String> {
    let report = flow.work.join(format!("{name}.{extension}"));
    let mut command = Command::new(klayout_executable(flow)?);
    command
        .current_dir(&flow.work)
        .args(["-b", "-r"])
        .arg(file(deck)?);
    with_switch(&mut command, "input", flow.layout.to_string_lossy());
    with_switch(&mut command, "topcell", &flow.top);
    with_switch(&mut command, "report", report.to_string_lossy());
    with_switch(
        &mut command,
        "log",
        flow.work.join(format!("{name}.log")).to_string_lossy(),
    );
    with_switch(&mut command, "threads", "2");
    with_switch(
        &mut command,
        "run_mode",
        if flow.drc == "core" { "flat" } else { "deep" },
    );
    Ok((command, report))
}

fn drc_count(path: &Path) -> Result<usize, String> {
    let file = fs::File::open(path).map_err(|e| e.to_string())?;
    if file.metadata().map_err(|e| e.to_string())?.len() > 64 * 1024 * 1024 {
        return Err("DRC report exceeds 64 MiB; open it in KLayout".into());
    }
    let (mut seen, mut inside, mut items) = (false, false, 0);
    for line in BufReader::new(file).lines() {
        match line.map_err(|e| e.to_string())?.trim() {
            "<items>" => {
                seen = true;
                inside = true;
            }
            "<items/>" => seen = true,
            "</items>" => inside = false,
            "<item>" if inside => items += 1,
            _ => {}
        }
    }
    if !seen || inside {
        return Err("Incomplete KLayout DRC marker database".into());
    }
    Ok(items)
}

fn run_drc(flow: &Flow, tech: &Path) -> Result<Value, String> {
    let decks = [
        ("drc-main", "drc/ihp-sg13g2.drc"),
        ("drc-maximum", "drc/rule_decks/sg13g2_maximal.drc"),
        ("drc-density", "drc/rule_decks/density.drc"),
        ("drc-antenna", "drc/rule_decks/antenna.drc"),
    ];
    let length = match flow.drc.as_str() {
        "core" => 1,
        "full" => decks.len(),
        _ => return Err("DRC must be core or full".into()),
    };
    let mut checks = Vec::new();
    for (name, deck) in &decks[..length] {
        let (mut command, path) = klayout(flow, &tech.join(deck), name, "lyrdb")?;
        let report = run(&mut command, 300)?;
        record(&flow.work, name, &report)?;
        let result = if report.success() {
            drc_count(&path)
        } else {
            Err("DRC deck failed".into())
        };
        let count = result.as_ref().ok().copied();
        checks.push(json!({
            "deck": deck, "violations": count, "error": result.err(),
            "status": match count { Some(0) => "clean", Some(_) => "violations", None => "error" },
            "markers": if path.is_file() { Some(path) } else { None },
            "report": report,
        }));
    }
    Ok(json!(checks))
}

fn run_lvs(flow: &Flow, tech: &Path) -> Result<Value, String> {
    let (mut command, path) = klayout(flow, &tech.join("lvs/sg13g2.lvs"), "lvs", "lvsdb")?;
    let extracted = flow.work.join("layout-extracted.spice");
    with_switch(&mut command, "schematic", flow.schematic.to_string_lossy());
    with_switch(&mut command, "target_netlist", extracted.to_string_lossy());
    let report = run(&mut command, 300)?;
    record(&flow.work, "lvs", &report)?;
    let status = if report.success()
        && path.is_file()
        && report.stdout.contains("Congratulations! Netlists match.")
    {
        "match"
    } else if path.is_file() && report.stdout.contains("Netlists don't match") {
        "mismatch"
    } else {
        "error"
    };
    Ok(
        json!({"status": status, "comparison": path.is_file().then_some(path),
              "layout_netlist": extracted.is_file().then_some(extracted), "report": report}),
    )
}

fn run_pex(flow: &Flow) -> Result<Value, String> {
    let kpex = flow
        .kpex
        .as_ref()
        .ok_or("KPEX is required for R/C extraction")?;
    let version = run(Command::new(file(kpex)?).arg("--version"), 15)?;
    if !version.success() {
        return Err(format!("KPEX did not start: {}", version.stderr));
    }
    let mut command = Command::new(file(kpex)?);
    let output = flow.work.join("parasitics.spice");
    command
        .current_dir(&flow.work)
        .args([
            "extract",
            "--pdk",
            "ihp-sg13g2",
            "--2.5D",
            "--mode",
            "RC",
            "--blackbox",
            "n",
        ])
        .arg("--cell")
        .arg(&flow.top);
    if let Some(db) = &flow.pex_lvsdb {
        command.arg("--lvsdb").arg(file(db)?);
    } else {
        let klayout = klayout_executable(flow)?;
        command.env("KPEX_KLAYOUT_EXE", klayout);
        command.arg("--gds").arg(&flow.layout);
    }
    if !flow.schematic.as_os_str().is_empty() {
        command.arg("--schematic").arg(file(&flow.schematic)?);
    }
    let report = run(
        command
            .arg("--out-dir")
            .arg(flow.work.join("kpex"))
            .arg("--out-netlist")
            .arg(&output),
        300,
    )?;
    record(&flow.work, "pex", &report)?;
    let mut counts = [0; 2];
    let mut subckt = false;
    if report.success() && output.is_file() {
        let file = fs::File::open(&output).map_err(|e| e.to_string())?;
        for line in BufReader::new(file.take(64 * 1024 * 1024)).lines() {
            let line = line.map_err(|e| e.to_string())?;
            let mut fields = line.split_ascii_whitespace();
            if let Some(name) = fields.next() {
                if name.eq_ignore_ascii_case(".subckt") {
                    subckt = true;
                }
                if fields.count() >= 3 {
                    match name.as_bytes()[0].to_ascii_uppercase() {
                        b'R' => counts[0] += 1,
                        b'C' => counts[1] += 1,
                        _ => {}
                    }
                }
            }
        }
    }
    Ok(json!({"status": if subckt { "extracted" } else { "error" },
              "netlist": subckt.then_some(output), "kpex": version.stdout.trim(), "resistor_cards": counts[0],
              "capacitor_cards": counts[1], "report": report}))
}

pub(crate) fn run_flow(text: &str) -> Result<Value, String> {
    let flow: Flow = serde_json::from_str(text).map_err(|e| e.to_string())?;
    dir(&flow.work)?;
    dir(&flow.pdk)?;
    let uses_klayout = !matches!(flow.stage, Stage::Pex) || flow.pex_lvsdb.is_none();
    if uses_klayout {
        file(&flow.layout)?;
    }
    if matches!(flow.stage, Stage::Lvs | Stage::All) {
        file(&flow.schematic)?;
    }
    if flow.top.trim().is_empty() || flow.top.chars().any(|ch| ch.is_control()) {
        return Err("Provide the exact top cell name".into());
    }
    if flow.revision.len() != 40 || !flow.revision.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err("Pin the IHP Open PDK with its full Git revision".into());
    }
    let revision = run(
        Command::new("git")
            .arg("-C")
            .arg(&flow.pdk)
            .args(["rev-parse", "HEAD"]),
        10,
    )?;
    if !revision.success() || !revision.stdout.trim().eq_ignore_ascii_case(&flow.revision) {
        return Err(format!(
            "PDK revision mismatch: expected {}, got {}",
            flow.revision,
            revision.stdout.trim()
        ));
    }
    let tech = flow.pdk.join("libs.tech/klayout/tech");
    dir(&tech)?;
    let clean = run(
        Command::new("git").arg("-C").arg(&flow.pdk).args([
            "status",
            "--porcelain",
            "--",
            "libs.tech/klayout",
        ]),
        10,
    )?;
    if !clean.success() || !clean.stdout.trim().is_empty() {
        return Err("The PDK KLayout decks differ from the pinned checkout".into());
    }
    let klayout_version = if uses_klayout {
        let version = run(
            Command::new(klayout_executable(&flow)?).args(["-b", "-v"]),
            15,
        )?;
        if !version.success() {
            let reason = if version.timed_out {
                "timed out"
            } else {
                "failed"
            };
            return Err(format!("KLayout startup {reason}: {}", version.stderr));
        }
        Some(version.stdout.trim().to_owned())
    } else {
        None
    };
    let result = json!({
        "pdk": "IHP SG13G2", "revision": flow.revision, "top": flow.top, "folder": flow.work,
        "klayout": klayout_version,
        "drc": if matches!(flow.stage, Stage::Drc | Stage::All) { run_drc(&flow, &tech)? } else { Value::Null },
        "lvs": if matches!(flow.stage, Stage::Lvs | Stage::All) { run_lvs(&flow, &tech)? } else { Value::Null },
        "pex": if matches!(flow.stage, Stage::Pex | Stage::All) { run_pex(&flow)? } else { Value::Null },
    });
    let data = serde_json::to_vec_pretty(&result).map_err(|error| error.to_string())?;
    write_new(&flow.work.join("flow.json"), &data)?;
    Ok(result)
}
