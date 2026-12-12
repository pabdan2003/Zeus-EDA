//! Static and transient analysis of power grids with ideal supply pads.
mod calibration;
mod transient;
use crate::eda_jobs::{dir, file, write_new};
use crate::spice_expression::Parameters;
use faer::{
    Mat,
    linalg::solvers::Solve,
    sparse::{SparseColMat, Triplet},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, VecDeque},
    path::PathBuf,
};

#[derive(Deserialize)]
struct Segment {
    a: String,
    b: String,
    ohms: f64,
    area_um2: Option<f64>,
    max_a_per_cm2: Option<f64>,
    sg13g2: Option<Sg13g2Geometry>,
    thermal: Option<transient::Thermal>,
    sg13g2_stress: Option<calibration::Stress>,
    electromigration: Option<transient::Electromigration>,
}

#[derive(Deserialize)]
#[serde(tag = "layer")]
enum Sg13g2Geometry {
    Metal1 { width_um: f64 },
    Metal2 { width_um: f64 },
    Metal3 { width_um: f64 },
    Metal4 { width_um: f64 },
    Metal5 { width_um: f64 },
    TopMetal1 { width_um: f64 },
    TopMetal2 { width_um: f64 },
    Contact,
    Via1,
    Via2,
    Via3,
    Via4,
    TopVia1,
    TopVia2,
}

impl Sg13g2Geometry {
    // IHP SG13G2 process specifications, Maximum Current Densities, 11 years at 105 °C.
    fn rating(&self) -> Option<(f64, Option<f64>)> {
        let (width, min_width, threshold, milliamps_per_um, thickness) = match *self {
            Self::Metal1 { width_um } => (width_um, 0.16, 0.36, 1.0, 0.42),
            Self::Metal2 { width_um }
            | Self::Metal3 { width_um }
            | Self::Metal4 { width_um }
            | Self::Metal5 { width_um } => (width_um, 0.2, 0.3, 2.0, 0.49),
            Self::TopMetal1 { width_um } => (width_um, 0.0, 0.0, 15.0, 2.0),
            Self::TopMetal2 { width_um } => (width_um, 0.0, 0.0, 16.0, 3.0),
            Self::Contact => return Some((0.0003, None)),
            Self::Via1 | Self::Via2 | Self::Via3 | Self::Via4 => return Some((0.0004, None)),
            Self::TopVia1 => return Some((0.0014, None)),
            Self::TopVia2 => return Some((0.010, None)),
        };
        let limit = width.max(threshold) * milliamps_per_um * 1e-3;
        let area = width * thickness;
        (positive(width) && width >= min_width && positive(limit) && positive(area * 1e-8))
            .then_some((limit, Some(area)))
    }
}

impl Segment {
    fn sg13g2_limit_a(&self) -> Option<f64> {
        self.sg13g2.as_ref()?.rating().map(|(limit, _)| limit)
    }
}

#[derive(Deserialize)]
struct Grid {
    work: PathBuf,
    supply_v: f64,
    pads: Vec<String>,
    loads_a: BTreeMap<String, f64>,
    #[serde(default)]
    segments: Vec<Segment>,
    extracted_spice: Option<PathBuf>,
    subcircuit: Option<String>,
    max_drop_v: Option<f64>,
    transient: Option<transient::Config>,
}

fn positive(x: f64) -> bool {
    x.is_finite() && x > 0.0
}

fn passive_model(
    path: &PathBuf,
    wanted: &str,
    include_caps: bool,
) -> Result<(Vec<Segment>, Vec<transient::Capacitor>), String> {
    let path = file(path)?;
    if std::fs::metadata(&path).map_err(|e| e.to_string())?.len() > 16 * 1024 * 1024 {
        return Err("Extracted power subcircuit exceeds 16 MiB".into());
    }
    let text = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    let (mut active, mut closed) = (false, false);
    let mut segments = Vec::new();
    let mut capacitors = Vec::new();
    let mut numbers = Parameters::new();
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('*') {
            continue;
        }
        let fields: Vec<_> = line.split_ascii_whitespace().collect();
        if fields[0].eq_ignore_ascii_case(".subckt") {
            if active {
                return Err("Nested subcircuits in extracted power network".into());
            }
            active = fields
                .get(1)
                .is_some_and(|name| name.eq_ignore_ascii_case(wanted));
            if closed && active {
                return Err("Duplicate extracted power subcircuit".into());
            }
        } else if fields[0].eq_ignore_ascii_case(".ends") {
            closed |= active;
            active = false;
        } else if active {
            match fields[0].as_bytes()[0].to_ascii_uppercase() {
                b'C' if !include_caps => {} // DC open circuit.
                b'C' if fields.len() == 4 => {
                    let farads = numbers
                        .value(fields[3], 0)
                        .map_err(|_| format!("Invalid capacitance in {}", fields[0]))?;
                    capacitors.push(transient::Capacitor {
                        a: fields[1].into(),
                        b: fields[2].into(),
                        farads,
                    });
                }
                b'R' if fields.len() == 4 => {
                    let ohms = numbers
                        .value(fields[3], 0)
                        .map_err(|_| format!("Invalid resistance in {}", fields[0]))?;
                    segments.push(Segment {
                        a: fields[1].into(),
                        b: fields[2].into(),
                        ohms,
                        area_um2: None,
                        max_a_per_cm2: None,
                        sg13g2: None,
                        thermal: None,
                        sg13g2_stress: None,
                        electromigration: None,
                    });
                }
                _ => {
                    return Err(format!(
                        "Use a flat passive R/C power subcircuit (found {})",
                        fields[0]
                    ));
                }
            }
        }
    }
    if !closed || active || segments.is_empty() {
        return Err("No complete resistive power subcircuit found".into());
    }
    Ok((segments, capacitors))
}

pub(crate) fn analyze(text: &str) -> Result<Value, String> {
    let mut grid: Grid = serde_json::from_str(text).map_err(|e| e.to_string())?;
    dir(&grid.work)?;
    let mut extracted_caps = Vec::new();
    if let Some(path) = &grid.extracted_spice {
        if !grid.segments.is_empty() {
            return Err("Choose segments or extracted_spice".into());
        }
        (grid.segments, extracted_caps) = passive_model(
            path,
            grid.subcircuit
                .as_deref()
                .ok_or("Name the extracted subcircuit")?,
            grid.transient.is_some(),
        )?;
    }
    if !positive(grid.supply_v)
        || grid.pads.is_empty()
        || grid.loads_a.is_empty()
        || grid.segments.is_empty()
        || grid.max_drop_v.is_some_and(|v| !positive(v))
    {
        return Err("The power grid needs a supply, pads, loads and resistive segments".into());
    }
    for s in &mut grid.segments {
        if let Some(geometry) = &s.sg13g2 {
            let (_, area) = geometry.rating().ok_or_else(|| {
                format!(
                    "SG13G2 geometry outside the published range for {} → {}",
                    s.a, s.b
                )
            })?;
            if let Some(cfg) = &grid.transient {
                if cfg.sg13g2_tcr {
                    if let Some(tc) = geometry.tcr() {
                        s.ohms *= transient::scale(tc, cfg.ambient_k)?;
                    }
                }
            }
            if s.area_um2.is_none() {
                s.area_um2 = area;
            }
        }
    }
    let mut nodes = BTreeMap::<&str, usize>::new();
    for name in grid
        .pads
        .iter()
        .chain(grid.loads_a.keys())
        .chain(grid.segments.iter().flat_map(|s| [&s.a, &s.b]))
    {
        if name.trim().is_empty() {
            return Err("Empty power-grid node name".into());
        }
        let index = nodes.len();
        nodes.entry(name).or_insert(index);
    }
    let mut pad = vec![false; nodes.len()];
    let mut queue = VecDeque::new();
    for name in &grid.pads {
        let index = nodes[name.as_str()];
        if !pad[index] {
            queue.push_back(index);
        }
        pad[index] = true;
    }
    let mut adjacency = vec![Vec::new(); nodes.len()];
    for s in &grid.segments {
        let (a, b) = (nodes[s.a.as_str()], nodes[s.b.as_str()]);
        if a == b
            || !positive(s.ohms)
            || !positive(1.0 / s.ohms)
            || s.area_um2
                .is_some_and(|x| !positive(x) || !positive(x * 1e-8))
            || s.max_a_per_cm2
                .is_some_and(|x| !positive(x) || s.area_um2.is_none())
        {
            return Err(format!("Invalid grid segment {} → {}", s.a, s.b));
        }
        adjacency[a].push(b);
        adjacency[b].push(a);
    }
    let mut reached = pad.clone();
    while let Some(a) = queue.pop_front() {
        for &b in &adjacency[a] {
            if !reached[b] {
                reached[b] = true;
                queue.push_back(b);
            }
        }
    }
    if let Some((name, _)) = nodes.iter().find(|(_, i)| !reached[**i]) {
        return Err(format!(
            "Power grid node {name} is disconnected from the supply"
        ));
    }
    let mut count = 0;
    let free: Vec<_> = pad
        .iter()
        .map(|is_pad| {
            if *is_pad {
                None
            } else {
                let index = count;
                count += 1;
                Some(index)
            }
        })
        .collect();
    let mut rhs = Mat::<f64>::zeros(count, 1);
    for (name, &load) in &grid.loads_a {
        if !load.is_finite() || load < 0.0 {
            return Err(format!("Invalid current sink {name}"));
        }
        if let Some(i) = free[nodes[name.as_str()]] {
            rhs[(i, 0)] = load;
        }
    }
    let mut values = Vec::with_capacity(grid.segments.len() * 4);
    for s in &grid.segments {
        let a = free[nodes[s.a.as_str()]];
        let b = free[nodes[s.b.as_str()]];
        let conductance = 1.0 / s.ohms;
        for (this, other) in [(a, b), (b, a)] {
            if let Some(i) = this {
                values.push(Triplet::new(i, i, conductance));
                if let Some(j) = other {
                    values.push(Triplet::new(i, j, -conductance));
                }
            }
        }
    }
    let drops = if count == 0 {
        rhs
    } else {
        let matrix = SparseColMat::<usize, f64>::try_new_from_triplets(count, count, &values)
            .map_err(|_| "Cannot assemble power-grid conductances")?;
        matrix
            .sp_lu()
            .map_err(|_| "Singular power grid")?
            .solve(&rhs)
    };
    let drop_at = |name: &str| free[nodes[name]].map_or(0.0, |i| drops[(i, 0)]);
    let node_drop: BTreeMap<_, _> = nodes.keys().map(|&name| (name, drop_at(name))).collect();
    let worst = node_drop.values().copied().fold(0.0_f64, f64::max);
    if node_drop.values().any(|v| !v.is_finite() || *v < -1e-9) {
        return Err("Power-grid solution overflowed or is ill-conditioned".into());
    }
    let mut summed_current = vec![0.0; nodes.len()];
    let mut current_scale = vec![0.0; nodes.len()];
    let mut violations = 0;
    let mut process_violations = 0;
    let mut branches = Vec::new();
    for s in &grid.segments {
        let amps = (drop_at(&s.b) - drop_at(&s.a)) / s.ohms;
        let density = s.area_um2.map(|area| amps.abs() / (area * 1e-8));
        if !amps.is_finite() || density.is_some_and(|j| !j.is_finite()) {
            return Err("Power-grid current or density overflowed".into());
        }
        for (node, current) in [(nodes[s.a.as_str()], amps), (nodes[s.b.as_str()], -amps)] {
            summed_current[node] += current;
            current_scale[node] += current.abs();
        }
        let exceeds = density.zip(s.max_a_per_cm2).map(|(j, limit)| j > limit);
        violations += usize::from(exceeds == Some(true));
        let sg13g2 = s.sg13g2_limit_a().map(|limit| {
            let exceeds = amps.abs() > limit;
            process_violations += usize::from(exceeds);
            json!({"limit_a": limit, "exceeds_at_105_c": exceeds})
        });
        branches.push(json!({"a": s.a, "b": s.b, "amps_from_a": amps,
                             "a_per_cm2": density, "exceeds_limit": exceeds, "sg13g2": sg13g2}));
    }
    for (&name, &node) in &nodes {
        if !pad[node] {
            let load = grid.loads_a.get(name).copied().unwrap_or(0.0);
            let error = (load + summed_current[node]).abs();
            if !error.is_finite() || error > 1e-10 + 1e-8 * (load + current_scale[node]) {
                return Err(format!("Power-grid current balance failed at node {name}"));
            }
        }
    }
    let mut result = json!({"supply_v": grid.supply_v, "node_drop_v": node_drop, "worst_drop_v": worst,
        "drop_exceeds_limit": grid.max_drop_v.map(|limit| worst > limit),
        "current_density_violations": violations, "sg13g2_current_violations": process_violations, "segments": branches});
    if let Some(config) = &grid.transient {
        result["transient"] =
            transient::run(&grid, config, extracted_caps, &nodes, &free, values, &drops)?;
    } else if grid
        .segments
        .iter()
        .any(|s| s.thermal.is_some() || s.electromigration.is_some() || s.sg13g2_stress.is_some())
    {
        return Err(
            "Thermal and electromigration models require a transient observation window".into(),
        );
    }
    write_new(
        &grid.work.join("power-grid.json"),
        result.to_string().as_bytes(),
    )?;
    Ok(result)
}
