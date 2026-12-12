//! Compare complete, isolated ORFS implementations. Never score a failed route.
use crate::eda_jobs::write_new;
use serde_json::{Value, json};
use std::{fs, path::Path};

fn metrics(base: &Path, run: &Value) -> Option<Value> {
    let load = |file: &str| serde_json::from_slice::<Value>(&fs::read(base.join(file)).ok()?).ok();
    let end = load("6_report.json")?;
    let route = load("5_2_route.json")?;
    let area = end["finish__design__instance__area"].as_f64()?;
    let power = end["finish__power__total"].as_f64()?;
    let setup = end["finish__timing__setup__ws"].as_f64()?;
    let hold = end["finish__timing__hold__ws"].as_f64()?;
    let errors = route["detailedroute__route__drc_errors"].as_u64()?;
    let valid = run["status"] == "routed"
        && area > 0.
        && power > 0.
        && setup >= 0.
        && hold >= 0.
        && errors == 0
        && run["artifacts"]["spef"].is_string()
        && run["artifacts"]["netlist"].is_string();
    Some(
        json!({"area_um2":area,"watts":power,"setup_ns":setup,"hold_ns":hold,"errors":errors,"valid":valid,
 "wire_um":route["detailedroute__route__wirelength"],"vias":route["detailedroute__route__vias"]}),
    )
}
pub fn optimize(mut cfg: Value) -> Result<Value, String> {
    let root = std::path::PathBuf::from(cfg["work"].as_str().ok_or("Missing work")?);
    let mut trials = vec![];
    let mut runs = vec![];
    for mode in ["base", "hierarchy", "area", "spread"] {
        let work = root.join(mode);
        fs::create_dir(&work).map_err(|e| e.to_string())?;
        cfg["work"] = json!(work);
        let result = crate::physical_flow::implementation(&cfg.to_string(), mode)?;
        let logs = work
            .join("logs")
            .join(cfg["platform"].as_str().unwrap())
            .join(cfg["design"].as_str().unwrap())
            .join("base");
        let mut m = metrics(&logs, &result).unwrap_or(json!({"valid":false}));
        m["profile"] = json!(mode);
        trials.push(m);
        runs.push(result);
    }
    // Normalize area and power to the best feasible values. Scale slack by clock period.
    let period = cfg["ppa_period_ns"]
        .as_f64()
        .filter(|v| *v > 0.)
        .ok_or("Set ppa_period_ns")?;
    let min = |key: &str| {
        trials
            .iter()
            .filter(|t| t["valid"] == true)
            .filter_map(|t| t[key].as_f64())
            .fold(f64::INFINITY, f64::min)
    };
    let (a, p) = (min("area_um2"), min("watts"));
    let mut best = None;
    let mut score = f64::INFINITY;
    for (i, t) in trials.iter_mut().enumerate() {
        if t["valid"] != true {
            continue;
        }
        let s = t["area_um2"].as_f64().unwrap() / a + t["watts"].as_f64().unwrap() / p
            - t["setup_ns"].as_f64().unwrap() / period;
        t["score"] = json!(s);
        if s < score {
            best = Some(i);
            score = s;
        }
    }
    let mut result = runs.swap_remove(best.unwrap_or(0));
    if best.is_none() {
        result["status"] = json!("error")
    }
    result["selected"] = best
        .map(|i| trials[i]["profile"].clone())
        .unwrap_or(Value::Null);
    result["trials"] = json!(trials);
    write_new(&root.join("physical.json"), result.to_string().as_bytes())?;
    Ok(result)
}
