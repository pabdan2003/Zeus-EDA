use super::{Grid, positive};
use faer::{
    Mat,
    linalg::solvers::Solve,
    sparse::{SparseColMat, Triplet},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::BTreeMap;

const BOLTZMANN_EV_PER_K: f64 = 8.617_333_262e-5;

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
    steps: usize,
    loads_a: BTreeMap<String, f64>,
}

#[derive(Deserialize)]
pub(super) struct Config {
    step_s: f64,
    ambient_k: f64,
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
    density_square_seconds: f64,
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
    let factor = if count > 0 {
        Some(
            SparseColMat::<usize, f64>::try_new_from_triplets(count, count, &conductance)
                .map_err(|_| "Cannot assemble transient power grid")?
                .sp_lu()
                .map_err(|_| "Singular transient power grid")?,
        )
    } else {
        None
    };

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
            for ((s, a, b, response), m) in branches.iter().zip(&mut metrics) {
                let current = (at(&drops, *b) - at(&drops, *a)) / s.ohms;
                m.peak_current_a = m.peak_current_a.max(current.abs());
                let previous_k = m.temperature_k;
                if let (Some(t), Some(alpha)) = (&s.thermal, response) {
                    let steady_k =
                        cfg.ambient_k + (current * current * s.ohms) * t.resistance_k_per_w;
                    m.temperature_k += (steady_k - m.temperature_k) * alpha;
                    m.peak_k = m.peak_k.max(m.temperature_k);
                }
                if let Some(area) = s.area_um2 {
                    let density = current.abs() / (area * 1e-8);
                    m.peak_density = m.peak_density.max(density);
                    m.density_square_seconds += density * density * cfg.step_s;
                    if let Some(e) = &s.electromigration {
                        // Absolute current gives a conservative estimate for reversing waveforms.
                        let midpoint_k = (previous_k + m.temperature_k) * 0.5;
                        let activation = (e.activation_ev / BOLTZMANN_EV_PER_K)
                            * (1.0 / e.reference_k - 1.0 / midpoint_k);
                        let rate = if density == 0.0 {
                            0.0
                        } else {
                            (e.current_exponent * (density / e.reference_a_per_cm2).ln()
                                + activation)
                                .exp()
                        };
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
        .map(|((s, _, _, _), m)| {
            let thermal = s.thermal.as_ref().map(|_| {
                json!({
                    "peak_k": m.peak_k, "final_k": m.temperature_k,
                    "exceeds_limit": cfg.max_temperature_k.map(|limit| m.peak_k > limit)
                })
            });
            let electromigration = s.electromigration.as_ref().map(|model| {
                let rate = m.relative_damage_seconds / duration;
                let life = positive(rate).then(|| model.reference_life_hours / rate);
                json!({"damage_rate_relative_to_reference": rate,
                "estimated_life_hours_if_waveform_repeats": life.filter(|hours| hours.is_finite()),
                "life_below_limit": model.min_life_hours.map(|limit|
                    life.is_some_and(|hours| hours < limit))})
            });
            let sg13g2 = s.sg13g2_limit_a().map(|limit| json!({
            "limit_a": limit, "exceeds_at_105_c": m.peak_current_a > limit,
            "temperature_above_rating": m.peak_k > 378.15,
            "segment_temperature_modelled": s.thermal.is_some()
        }));
        json!({"a": s.a, "b": s.b, "peak_current_a": m.peak_current_a, "sg13g2": sg13g2, "peak_a_per_cm2": s.area_um2.map(|_| m.peak_density),
            "rms_a_per_cm2": s.area_um2.map(|_| (m.density_square_seconds / duration).sqrt()),
            "peak_density_exceeds_limit": s.max_a_per_cm2.map(|limit| m.peak_density > limit),
            "thermal": thermal, "electromigration": electromigration})
        })
        .collect();
    Ok(
        json!({"step_s": cfg.step_s, "samples": steps + 1, "ambient_k": cfg.ambient_k,
        "worst_drop_v": worst, "worst_drop_time_s": worst_step as f64 * cfg.step_s,
        "drop_exceeds_limit": grid.max_drop_v.map(|limit| worst > limit),
        "probe_drop_v": probes.into_iter().map(|(name, (_, values))| (name, values)).collect::<BTreeMap<_, _>>(),
        "segments": segments}),
    )
}
