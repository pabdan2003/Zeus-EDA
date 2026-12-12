use super::{Grid, positive};
use faer::{
    Mat,
    linalg::solvers::Solve,
    sparse::{SparseColMat, Triplet},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::BTreeMap;

use super::calibration::{KB, Model, Package};
pub(super) fn scale(tc: f64, k: f64) -> Result<f64, String> {
    if !(233.15..=398.15).contains(&k) {
        return Err("Temperature outside SG13G2 TCR data (-40 to 125 C)".into());
    }
    Ok(1. + tc * (k - 300.))
}

#[derive(Deserialize)]
pub(super) struct Capacitor {
    pub(super) a: String,
    pub(super) b: String,
    pub(super) farads: f64,
}

#[derive(Deserialize)]
pub(super) struct Thermal {
    resistance_k_per_w: f64,
    capacitance_j_per_k: f64,
}

#[derive(Deserialize)]
pub(super) struct Electromigration {
    activation_ev: f64,
    current_exponent: f64,
    reference_k: f64,
    reference_a_per_cm2: f64,
    reference_life_hours: f64,
    min_life_hours: Option<f64>,
}

#[derive(Deserialize)]
struct Frame {
    #[serde(default)]
    extra_power_w: f64,
    steps: usize,
    loads_a: BTreeMap<String, f64>,
}

#[derive(Deserialize)]
pub(super) struct Config {
    step_s: f64,
    package: Option<Package>,
    #[serde(default)]
    pub(super) sg13g2_tcr: bool,
    pub(super) ambient_k: f64,
    max_temperature_k: Option<f64>,
    #[serde(default)]
    capacitors: Vec<Capacitor>,
    probes: Vec<String>,
    frames: Vec<Frame>,
}

#[derive(Default)]
struct Metrics {
    peak_density: f64,
    peak_current_a: f64,
    mean_abs_a: f64,
    density_square_seconds: f64,
    local_rise: f64,
    temperature_k: f64,
    peak_k: f64,
    relative_damage_seconds: f64,
}

fn unknown(name: &str) -> String {
    format!("Unknown transient power-grid node {name}")
}

#[allow(clippy::too_many_arguments)]
pub(super) fn run(
    grid: &Grid,
    cfg: &Config,
    extracted_caps: Vec<Capacitor>,
    nodes: &BTreeMap<&str, usize>,
    free: &[Option<usize>],
    mut conductance: Vec<Triplet<usize, usize, f64>>,
    initial_drops: &Mat<f64>,
) -> Result<Value, String> {
    let steps = cfg
        .frames
        .iter()
        .try_fold(0usize, |sum, f| sum.checked_add(f.steps))
        .filter(|&n| n > 0 && n <= 100_000)
        .ok_or("Transient power grid needs between 1 and 100000 time steps")?;
    let duration = cfg.step_s * steps as f64;
    if !positive(cfg.step_s)
        || !positive(duration)
        || !positive(cfg.ambient_k)
        || cfg.max_temperature_k.is_some_and(|limit| !positive(limit))
        || cfg.probes.len().saturating_mul(steps) > 2_000_000
        || grid.segments.len().saturating_mul(steps) > 50_000_000
    {
        return Err("Invalid transient time, temperature or sample count".into());
    }
    let index = |name: &str| {
        nodes
            .get(name)
            .copied()
            .map(|i| free[i])
            .ok_or_else(|| unknown(name))
    };
    let count = initial_drops.nrows();
    let probes = cfg
        .probes
        .iter()
        .map(|name| Ok((name.as_str(), (index(name)?, Vec::with_capacity(steps + 1)))))
        .collect::<Result<BTreeMap<_, _>, String>>()?;

    // Backward Euler uses the same G + C/dt factorization for every sample.
    let mut capacitors = Vec::new();
    for cap in cfg.capacitors.iter().chain(&extracted_caps) {
        let cap_node = |name: &str| if name == "0" { Ok(None) } else { index(name) };
        let a = cap_node(&cap.a)?;
        let b = cap_node(&cap.b)?;
        let stamp = cap.farads / cfg.step_s;
        if cap.a == cap.b || !positive(cap.farads) || !positive(stamp) {
            return Err(format!("Invalid capacitance {} → {}", cap.a, cap.b));
        }
        if a.is_none() && b.is_none() {
            continue;
        }
        capacitors.push((a, b, stamp));
        for (this, other) in [(a, b), (b, a)] {
            if let Some(i) = this {
                conductance.push(Triplet::new(i, i, stamp));
                if let Some(j) = other {
                    conductance.push(Triplet::new(i, j, -stamp));
                }
            }
        }
    }
    let factorize = |stamps: &[Triplet<usize, usize, f64>]| -> Result<_, String> {
        Ok(if count > 0 {
            Some(
                SparseColMat::<usize, f64>::try_new_from_triplets(count, count, stamps)
                    .map_err(|_| "Cannot assemble transient power grid")?
                    .sp_lu()
                    .map_err(|_| "Singular transient power grid")?,
            )
        } else {
            None
        })
    };
    let mut factor = factorize(&conductance)?;
    let mut package = cfg
        .package
        .as_ref()
        .map(|p| p.fit(cfg.step_s))
        .transpose()?;
    let mut junction = cfg.ambient_k;
    let mut junction_trace = vec![junction];
    let mut models = Vec::new();
    let mut tcr = Vec::new();
    let mut resistance = Vec::new();
    let mut metrics = Vec::with_capacity(grid.segments.len());
    let mut branches = Vec::with_capacity(grid.segments.len());
    for s in &grid.segments {
        if s.thermal.as_ref().is_some_and(|t| {
            !positive(t.resistance_k_per_w)
                || !positive(t.capacitance_j_per_k)
                || !positive(t.resistance_k_per_w * t.capacitance_j_per_k)
        }) || s.electromigration.as_ref().is_some_and(|e| {
            s.area_um2.is_none()
                || e.min_life_hours.is_some_and(|v| !positive(v))
                || ![
                    e.activation_ev,
                    e.current_exponent,
                    e.reference_k,
                    e.reference_a_per_cm2,
                    e.reference_life_hours,
                ]
                .into_iter()
                .all(positive)
        }) {
            return Err(format!("Invalid reliability model {} → {}", s.a, s.b));
        }
        let model = match (&s.sg13g2_stress, &s.electromigration) {
            (Some(_), Some(_)) => return Err("Choose one electromigration model".into()),
            (Some(data), None) => Some(
                data.fit(
                    s.sg13g2_limit_a()
                        .ok_or("Stress data require SG13G2 geometry")?,
                )?,
            ),
            (None, Some(e)) => Some(Model {
                activation_ev: e.activation_ev,
                current_exponent: e.current_exponent,
                reference_k: e.reference_k,
                reference_a: e.reference_a_per_cm2 * (s.area_um2.unwrap() * 1e-8),
                reference_life_hours: e.reference_life_hours,
                min_life_hours: e.min_life_hours,
                report: Value::Null,
            }),
            _ => None,
        };
        if model.as_ref().is_some_and(|e| !positive(e.reference_a)) {
            return Err("Invalid reference current".into());
        }
        models.push(model);
        tcr.push(
            s.sg13g2
                .as_ref()
                .filter(|_| cfg.sg13g2_tcr)
                .and_then(|g| g.tcr()),
        );
        resistance.push(s.ohms);
        metrics.push(Metrics {
            temperature_k: cfg.ambient_k,
            peak_k: cfg.ambient_k,
            ..Metrics::default()
        });
        let acceleration = s
            .thermal
            .as_ref()
            .map(|t| -(-cfg.step_s / (t.resistance_k_per_w * t.capacitance_j_per_k)).exp_m1());
        branches.push((s, index(&s.a)?, index(&s.b)?, acceleration));
    }

    let feedback = tcr.iter().any(Option::is_some);
    if cfg.sg13g2_tcr && !feedback {
        return Err("SG13G2 TCR requires identified metal wires".into());
    }
    let base = conductance.len();
    let at = |drops: &Mat<f64>, i: Option<usize>| i.map_or(0.0, |i| drops[(i, 0)]);
    let mut probes = probes;
    for (i, values) in probes.values_mut() {
        values.push(at(initial_drops, *i));
    }
    let mut drops = initial_drops.clone();
    let mut worst = drops.col(0).iter().copied().fold(0.0_f64, f64::max);
    let mut worst_step = 0;
    let mut step = 0;
    for frame in &cfg.frames {
        if frame.extra_power_w < 0. || (frame.extra_power_w != 0. && package.is_none()) {
            return Err("Extra power requires a package and nonnegative watts".into());
        }
        if frame.steps == 0 {
            return Err("Transient frames must contain at least one step".into());
        }
        let mut loads = Mat::zeros(count, 1);
        for (name, &amps) in &frame.loads_a {
            if !amps.is_finite() || amps < 0.0 {
                return Err(format!("Invalid transient current sink {name}"));
            }
            if let Some(i) = index(name)? {
                loads[(i, 0)] = amps;
            }
        }
        for _ in 0..frame.steps {
            step += 1;
            let mut rhs = loads.clone();
            for &(a, b, stamp) in &capacitors {
                let charge_over_step = stamp * (at(&drops, a) - at(&drops, b));
                if let Some(i) = a {
                    rhs[(i, 0)] += charge_over_step;
                }
                if let Some(j) = b {
                    rhs[(j, 0)] -= charge_over_step;
                }
            }
            // Explicit electrothermal coupling: temperatures at the start of each interval.
            if feedback && step > 1 {
                conductance.truncate(base);
                let mut changed = false;
                for (idx, (s, a, b, _)) in branches.iter().enumerate() {
                    if let Some(tc) = tcr[idx] {
                        let r = s.ohms * scale(tc, metrics[idx].temperature_k)?
                            / scale(tc, cfg.ambient_k)?;
                        if !positive(r) || !positive(1. / r) {
                            return Err("Invalid temperature-dependent resistance".into());
                        }
                        changed |= r != resistance[idx];
                        resistance[idx] = r;
                        let delta = 1. / r - 1. / s.ohms;
                        for (this, other) in [(*a, *b), (*b, *a)] {
                            if let Some(i) = this {
                                conductance.push(Triplet::new(i, i, delta));
                                if let Some(j) = other {
                                    conductance.push(Triplet::new(i, j, -delta));
                                }
                            }
                        }
                    }
                }
                if changed {
                    factor = factorize(&conductance)?;
                }
            }
            drops = factor
                .as_ref()
                .map_or_else(|| Mat::zeros(0, 1), |lu| lu.solve(&rhs));
            for &v in drops.col(0).iter() {
                if !v.is_finite() {
                    return Err("Transient power-grid solution overflowed".into());
                }
                if v > worst {
                    worst = v;
                    worst_step = step;
                }
            }
            for (i, values) in probes.values_mut() {
                values.push(at(&drops, *i));
            }
            let amps =
                |i: usize| (at(&drops, branches[i].2) - at(&drops, branches[i].1)) / resistance[i];
            if let Some(p) = &mut package {
                let power = frame.extra_power_w
                    + resistance
                        .iter()
                        .enumerate()
                        .map(|(i, r)| amps(i).powi(2) * r)
                        .sum::<f64>();
                junction = cfg.ambient_k + p.advance(power);
                if !junction.is_finite() {
                    return Err("Package temperature overflow".into());
                }
                junction_trace.push(junction);
            }
            for (i, ((s, _, _, response), m)) in branches.iter().zip(&mut metrics).enumerate() {
                let current = amps(i);
                m.peak_current_a = m.peak_current_a.max(current.abs());
                m.mean_abs_a += (current.abs() - m.mean_abs_a) / step as f64;
                let previous_k = m.temperature_k;
                if let (Some(t), Some(alpha)) = (&s.thermal, response) {
                    let steady = current * current * resistance[i] * t.resistance_k_per_w;
                    m.local_rise += (steady - m.local_rise) * alpha;
                }
                m.temperature_k = junction + m.local_rise;
                if let Some(tc) = tcr[i] {
                    scale(tc, m.temperature_k)?;
                }
                m.peak_k = m.peak_k.max(m.temperature_k);
                if let Some(area) = s.area_um2 {
                    let density = current.abs() / (area * 1e-8);
                    m.peak_density = m.peak_density.max(density);
                    m.density_square_seconds += density * density * cfg.step_s;
                }
                if let Some(e) = &models[i] {
                    if current != 0. {
                        let midpoint_k = (previous_k + m.temperature_k) * 0.5;
                        let activation =
                            (e.activation_ev / KB) * (1. / e.reference_k - 1. / midpoint_k);
                        let rate = (e.current_exponent * (current.abs().ln() - e.reference_a.ln())
                            + activation)
                            .exp();
                        m.relative_damage_seconds += rate * cfg.step_s;
                    }
                }
                if !current.is_finite()
                    || !m.temperature_k.is_finite()
                    || !m.peak_density.is_finite()
                    || !m.density_square_seconds.is_finite()
                    || !m.relative_damage_seconds.is_finite()
                {
                    return Err("Transient reliability metrics overflowed".into());
                }
            }
        }
    }

    let segments: Vec<_> = branches
        .iter()
        .zip(&metrics)
        .enumerate().map(|(i,((s, _, _, _), m))| {
            let thermal = (s.thermal.is_some()||package.is_some()).then(|| {
                json!({
                    "peak_k": m.peak_k, "final_k": m.temperature_k,
                    "exceeds_limit": cfg.max_temperature_k.map(|limit| m.peak_k > limit)
                })
            });
            let electromigration = models[i].as_ref().map(|model| {
                let rate = m.relative_damage_seconds / duration;
                let life = positive(rate).then(|| model.reference_life_hours / rate);
                json!({"fit":model.report,"damage_rate_relative_to_reference": rate,
                "estimated_life_hours_if_waveform_repeats": life.filter(|hours| hours.is_finite()),
                "life_below_limit": model.min_life_hours.map(|limit|
                    life.is_some_and(|hours| hours < limit))})
            });
            let sg13g2 = s.sg13g2_limit_a().map(|limit| json!({
            "limit_a": limit, "mean_abs_a":m.mean_abs_a,"mean_abs_exceeds_at_105_c":m.mean_abs_a>limit, "exceeds_at_105_c": m.peak_current_a > limit,
            "temperature_above_rating": m.peak_k > 378.15,
            "segment_temperature_modelled": s.thermal.is_some()||package.is_some(),
            "tcr_per_k":tcr[i],"rating_years":11,"failure_fraction_bound":0.0001,
            "final_ohms":tcr[i].map(|tc|s.ohms*(1.+tc*(m.temperature_k-300.))/(1.+tc*(cfg.ambient_k-300.)))
        }));
        json!({"a": s.a, "b": s.b, "peak_current_a": m.peak_current_a, "sg13g2": sg13g2, "peak_a_per_cm2": s.area_um2.map(|_| m.peak_density),
            "rms_a_per_cm2": s.area_um2.map(|_| (m.density_square_seconds / duration).sqrt()),
            "peak_density_exceeds_limit": s.max_a_per_cm2.map(|limit| m.peak_density > limit),
            "thermal": thermal, "electromigration": electromigration})
        })
        .collect();
    Ok(
        json!({"package":package.map(|p|json!({"fit":p.report,"junction_k":junction_trace})),"step_s": cfg.step_s, "samples": steps + 1, "ambient_k": cfg.ambient_k,
        "worst_drop_v": worst, "worst_drop_time_s": worst_step as f64 * cfg.step_s,
        "drop_exceeds_limit": grid.max_drop_v.map(|limit| worst > limit),
        "probe_drop_v": probes.into_iter().map(|(name, (_, values))| (name, values)).collect::<BTreeMap<_, _>>(),
        "segments": segments}),
    )
}
