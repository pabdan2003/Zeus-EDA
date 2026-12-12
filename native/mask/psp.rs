//! Build a closed ngspice deck from typed KPEX elements. No imported directives.
use crate::eda_jobs::{run, write_new};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{collections::HashMap, path::PathBuf, process::Command};
#[derive(Deserialize)]
pub struct Simulation {
    devices: Vec<Device>,
    pins: [String; 4],
    corner: String,
    #[serde(default)]
    seed: u32,
    voltage: f64,
    period: f64,
    temp: f64,
    work: PathBuf,
    ngspice: PathBuf,
    eda: PathBuf,
}
#[derive(Deserialize)]
#[serde(untagged)]
enum Device {
    Passive(String, String, String, f64),
    Mos(
        String,
        String,
        String,
        String,
        String,
        String,
        f64,
        f64,
        [f64; 4],
    ),
}
pub fn simulate(s: Simulation) -> Result<Value, String> {
    if !matches!(
        s.corner.as_str(),
        "tt" | "ss" | "ff" | "fs" | "sf" | "tt_stat"
    ) || (s.corner == "tt_stat" && !(1..=2147483647).contains(&s.seed))
        || !(0.01..=1.5).contains(&s.voltage)
        || !(1e-12..=1e-3).contains(&s.period)
        || !(-40.0..=125.0).contains(&s.temp)
    {
        return Err("Invalid SG13G2 stimulus or corner".into());
    }
    let [input, output, gnd, vdd] = s.pins;
    let mut nodes = HashMap::from([(input, 1), (output, 2), (gnd, 0), (vdd, 3)]);
    if nodes.len() != 4 || nodes.contains_key("") || nodes.get("0").is_some_and(|&n| n != 0) {
        return Err("Select four distinct ports".into());
    }
    let mut id = |node: String| {
        let next = nodes.len();
        *nodes.entry(node).or_insert(next)
    };
    let pdk = s.eda.join("ihp-open-pdk/ihp-sg13g2");
    for args in [
        vec!["rev-parse", "HEAD"],
        vec![
            "status",
            "--porcelain",
            "--",
            "libs.tech/ngspice/models",
            "libs.tech/verilog-a/psp103",
        ],
    ] {
        let r = run(Command::new("git").current_dir(&pdk).args(&args), 10)?;
        if !r.success()
            || r.stdout.trim()
                != if args[0] == "status" {
                    ""
                } else {
                    "e73adb4045731ddec21634146d536380057f6a26"
                }
        {
            return Err("SG13G2 model revision mismatch".into());
        }
    }
    let lib = pdk.join("libs.tech/ngspice/models/cornerMOSlv.lib");
    let osdi = s.eda.join("psp");
    if !lib.is_file()
        || !["psp103", "psp103_nqs"]
            .iter()
            .all(|n| osdi.join(format!("{n}.osdi")).is_file())
    {
        return Err("Missing IHP MOS library or PSP103 OSDI modules".into());
    }
    if s.eda
        .to_string_lossy()
        .contains(['"', '\n', '\r', '$', '`'])
    {
        return Err("Invalid EDA directory".into());
    }
    let mut deck = format!(
        "NODALAB SG13G2 RC\n.lib \"{}\" mos_{}\n.temp {}\n",
        lib.display(),
        s.corner,
        s.temp
    );
    for (i, device) in s.devices.into_iter().enumerate() {
        match device {
            Device::Passive(name, a, b, value) => {
                let k = match name.as_bytes().first() {
                    Some(b'R') => 'R',
                    Some(b'C') => 'C',
                    _ => return Err("Unknown element".into()),
                };
                deck += &format!("{k}{i} {} {} {value:e}\n", id(a), id(b));
            }
            Device::Mos(_name, d, g, src, b, kind, w, l, [sa, da, sp, dp]) => {
                let model = match kind.as_str() {
                    "NMOS" => "sg13_lv_nmos",
                    "PMOS" => "sg13_lv_pmos",
                    _ => return Err("Unknown MOS".into()),
                };
                deck += &format!(
                    "X{i} {} {} {} {} {model} w={w:e} l={l:e} as={sa:e} ad={da:e} ps={sp:e} pd={dp:e} pre_layout=0\n",
                    id(d),
                    id(g),
                    id(src),
                    id(b)
                );
            }
        }
    }
    for file in ["psp103.osdi", "psp103_nqs.osdi"] {
        std::fs::copy(osdi.join(file), s.work.join(file)).map_err(|e| e.to_string())?;
    }
    let v = s.voltage;
    let t = s.period;
    let reset = if s.corner == "tt_stat" {
        format!("setseed {}\nreset\n", s.seed)
    } else {
        String::new()
    };
    deck += &format!(
        "Vbias 3 0 {v}\nVin 1 0 pulse(0 {v} 0 {rise:e} {rise:e} {on:e} {t:e})\n.control\npre_osdi ./psp103.osdi\npre_osdi ./psp103_nqs.osdi\n{reset}tran {step:e} {stop:e}\nset wr_singlescale\nwrdata trace.dat v(1) v(2)\nquit\n.endc\n.end\n",
        rise = t / 100.,
        on = t * 0.49,
        step = t / 500.,
        stop = t * 2.
    );
    write_new(&s.work.join("cell.cir"), deck.as_bytes())?;
    let r = run(
        Command::new(s.ngspice)
            .current_dir(&s.work)
            .args(["-n", "-b", "cell.cir"]),
        45,
    )?;
    let log = format!("{}\n{}", r.stderr, r.stdout);
    if !r.success()
        || ["error", "unknown model", "aborted", "failed to load"]
            .iter()
            .any(|m| log.to_lowercase().contains(m))
    {
        return Err(format!(
            "ngspice: {}",
            log.chars().take(1200).collect::<String>()
        ));
    }
    let mut trace = [vec![], vec![], vec![]];
    let file = s.work.join("trace.dat");
    if file
        .metadata()
        .map_err(|_| "Missing transient output")?
        .len()
        > 4000000
    {
        return Err("Transient too large".into());
    }
    for line in std::fs::read_to_string(file)
        .map_err(|e| e.to_string())?
        .lines()
    {
        let mut fields = line.split_whitespace();
        for values in &mut trace {
            values.push(
                fields
                    .next()
                    .and_then(|v| v.parse::<f64>().ok())
                    .filter(|x| x.is_finite())
                    .ok_or("Invalid transient data")?,
            );
        }
    }
    if trace[0].last().copied().unwrap_or_default() < 1.999 * t {
        return Err("Incomplete transient".into());
    }
    Ok(json!(trace))
}
