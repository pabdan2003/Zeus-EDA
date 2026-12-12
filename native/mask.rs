//! SG13G2 low-voltage mask primitives and single-layer Manhattan routing.
mod nets;
mod psp;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{cmp::Reverse, collections::BinaryHeap};
type Point = [i64; 2];
type Rect = [i64; 4];
#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase")]
enum Job {
    Psp {
        simulation: psp::Simulation,
    },
    Hierarchy {
        top: String,
        cells: std::collections::BTreeMap<String, Vec<String>>,
    },
    Nets {
        nets: std::collections::BTreeMap<String, Vec<[i64; 3]>>,
        blocks: Vec<nets::Block>,
        width: i64,
    },
    Width {
        layer: i64,
        width: i64,
    },
    Pex {
        netlist: String,
    },
    Mos {
        pmos: bool,
        w: i64,
        l: i64,
        n: i64,
        origin: Point,
    },
    Route {
        layer: i64,
        width: i64,
        start: Point,
        end: Point,
        obstacles: Vec<Rect>,
    },
}
pub fn execute(text: &str) -> Result<Value, String> {
    match serde_json::from_str(text).map_err(|e| e.to_string())? {
        Job::Hierarchy { top, cells } => nets::order(top, cells),
        Job::Nets {
            nets,
            blocks,
            width,
        } => nets::connect(nets, blocks, width),
        Job::Psp { simulation } => psp::simulate(simulation),
        Job::Pex { netlist } => pex(&netlist),
        Job::Width { layer, width } => {
            let limit = match layer {
                1 => 150,
                5 => 130,
                8 => 160,
                10 | 30 | 50 | 67 => 200,
                _ => 0,
            };
            Ok(json!({"minimum":limit,"violation":width<limit}))
        }
        Job::Mos {
            pmos,
            w,
            l,
            n,
            origin,
        } => mos(pmos, w, l, n, origin),
        Job::Route {
            layer,
            width,
            start,
            end,
            obstacles,
        } => route(layer, width, start, end, obstacles),
    }
}
fn valid(p: Point) -> bool {
    p.iter().all(|v| i32::try_from(*v).is_ok() && v % 5 == 0)
}
// Dimensions in nm. Alternating source/drain columns are independently accessible.
fn mos(pmos: bool, w: i64, l: i64, n: i64, origin: Point) -> Result<Value, String> {
    if !(400..=100000).contains(&w)
        || !(130..=10000).contains(&l)
        || !(1..=32).contains(&n)
        || w % 5 != 0
        || l % 5 != 0
        || !valid(origin)
    {
        return Err("Invalid MOS dimensions or 5 nm grid".into());
    }
    let [x, y] = origin;
    let mut shapes = vec![];
    let mut rect = |layer: i32, a: i64, b: i64, c: i64, d: i64| {
        shapes.push(
            json!({"layer":[layer,0],"xy":[[x+a,y+b],[x+c,y+b],[x+c,y+d],[x+a,y+d],[x+a,y+b]]}),
        );
    };
    let pitch = l + 600;
    let right = 400 + n * pitch;
    rect(1, 0, 0, right, w);
    if pmos {
        rect(14, -200, -200, right + 200, w + 200);
        rect(31, -1500, -500, right + 500, w + 900);
    }
    // Separate bulk terminal to the left, for an explicit well/substrate bias.
    if !pmos {
        rect(14, -1200, -200, -400, w + 200);
    }
    rect(1, -1000, 0, -600, w);
    rect(8, -940, 0, -660, w);
    let count = 1 + (w - 320) / 360;
    for i in -1..=n {
        let cx = if i < 0 { -800 } else { 200 + i * pitch };
        if i >= 0 {
            rect(8, cx - 140, 0, cx + 140, w);
        }
        for j in 0..count {
            let cy = (w - (count - 1) * 360) / 10 * 5 + 360 * j;
            rect(6, cx - 80, cy - 80, cx + 80, cy + 80);
        }
        if i >= 0 && i < n {
            let g = cx + 300;
            rect(5, g, -200, g + l, w + 450);
            let mid = g + l / 10 * 5;
            rect(6, mid - 80, w + 420, mid + 80, w + 580);
        }
    }
    rect(5, 350, w + 300, right - 350, w + 700);
    rect(8, 350, w + 360, right - 350, w + 640);
    if x + right + 500 > i32::MAX as i64
        || y + w + 900 > i32::MAX as i64
        || x - 1500 < i32::MIN as i64
        || y - 500 < i32::MIN as i64
    {
        return Err("GDSII coordinate overflow".into());
    }
    Ok(json!(shapes))
}
fn route(
    layer: i64,
    width: i64,
    start: Point,
    end: Point,
    obstacles: Vec<Rect>,
) -> Result<Value, String> {
    let (minimum, gap) = match layer {
        8 => (160, 180),
        10 | 30 | 50 | 67 => (200, 210),
        _ => return Err("Select Metal1–Metal5".into()),
    };
    if !(minimum..=100000).contains(&width)
        || width % 10 != 0
        || !valid(start)
        || !valid(end)
        || start == end
    {
        return Err("Check endpoints, minimum width and 5 nm edge grid".into());
    }

    let mut xs = vec![start[0], end[0]];
    let mut ys = vec![start[1], end[1]];
    let mut blocks = vec![];
    for r in obstacles {
        let [a, b, c, d] = r;
        if a > c || b > d || r.iter().any(|&v| i32::try_from(v).is_err()) {
            return Err("Invalid obstacle".into());
        }
        // Include parallel-run spacing for wide conductors. The bounding box
        // overestimates width at bends, deliberately keeping a safe margin.
        let largest = width.max((c - a).min(d - b));
        let clearance = match (layer, largest) {
            (_, 10001..) => 600,
            (8, 301..) => 220,
            (_, 391..) => 240,
            _ => gap,
        };
        let margin = clearance + width / 2;
        let lo = |v: i64| (v - margin).div_euclid(5) * 5;
        let [left, bot, right, top] = [lo(a), lo(b), -lo(-c), -lo(-d)];
        xs.extend([left, right]);
        ys.extend([bot, top]);
        blocks.push([left, bot, right, top]);
    }
    for axis in [&mut xs, &mut ys] {
        axis.sort_unstable();
        axis.dedup();
    }
    let nx = xs.len();
    let size = nx * ys.len();
    if size > 200000 || size * blocks.len() > 6000000 {
        return Err("Route a smaller cell".into());
    }
    let index = |[x, y]: Point| ys.binary_search(&y).unwrap() * nx + xs.binary_search(&x).unwrap();
    let pos = |i: usize| [xs[i % nx], ys[i / nx]];
    let origin = index(start);
    let goal = index(end);
    // Two costs per vertex preserve the incoming axis for bend penalties.
    let mut costs = vec![i64::MAX; size * 2];
    let mut prev = vec![usize::MAX; size * 2];
    let mut queue = BinaryHeap::new();
    for k in [origin * 2, origin * 2 + 1] {
        costs[k] = 0;
        queue.push(Reverse((0, k)));
    }
    while let Some(Reverse((cost, k))) = queue.pop() {
        if costs[k] != cost {
            continue;
        }
        let i = k / 2;
        if i == goal {
            let mut xy = vec![];
            let mut t = k;
            let mut outgoing = k % 2;
            while t != usize::MAX {
                let p = pos(t / 2);
                if !valid(p) {
                    return Err("GDSII coordinate overflow".into());
                }
                if prev[t] == usize::MAX || t == k || t % 2 != outgoing {
                    xy.push(p)
                }
                outgoing = t % 2;
                t = prev[t];
            }
            xy.reverse();
            return Ok(json!({"layer":[layer,0],"width":width,"xy":xy,"cap":0}));
        }
        let [x, y] = pos(i);
        for (axis, j) in [
            (0, i.wrapping_sub(1)),
            (0, i + 1),
            (1, i.wrapping_sub(nx)),
            (1, i + nx),
        ] {
            if j >= size || axis == 0 && j / nx != i / nx {
                continue;
            }
            let [u, v] = pos(j);
            let next = j * 2 + axis;
            let score =
                cost + (x - u).abs() + (y - v).abs() + if axis == k % 2 { 0 } else { width * 3 };
            if score >= costs[next]
                || blocks.iter().any(|&[a, b, c, d]| {
                    x.min(u) < c && x.max(u) > a && y.min(v) < d && y.max(v) > b
                })
            {
                continue;
            }
            costs[next] = score;
            prev[next] = k;
            queue.push(Reverse((score, next)));
        }
    }
    Err("No clear path between endpoints".into())
}

// Flat, single-cell KPEX output only. Never execute SPICE commands from a file.
fn pex(text: &str) -> Result<Value, String> {
    let mut lines: Vec<String> = vec![];
    for line in text
        .lines()
        .map(str::trim)
        .filter(|s| !s.is_empty() && !s.starts_with('*'))
    {
        if let Some(rest) = line.strip_prefix('+') {
            let last = lines.last_mut().ok_or("Missing continuation card")?;
            last.push(' ');
            last.push_str(rest);
        } else {
            lines.push(line.to_ascii_uppercase());
        }
    }
    let mut ports = vec![];
    let mut devices = vec![];
    let mut done = false;
    let mut params = crate::spice_expression::Parameters::new();
    let mut number = |s: &str| {
        params
            .value(s, 0)
            .ok()
            .filter(|v| v.is_finite() && *v > 0.)
            .ok_or_else(|| format!("Invalid KPEX value: {s}"))
    };
    let mut nodes = std::collections::HashSet::new();
    let mut names = std::collections::HashSet::new();
    for line in &mut lines {
        line.make_ascii_uppercase();
        let t: Vec<_> = line.split_whitespace().collect();
        let name = t[0];
        if ports.is_empty() && name == ".SUBCKT" && t.len() >= 4 {
            ports = t[2..].to_vec();
            continue;
        }
        if ports.is_empty() || done {
            return Err("Expected one flat KPEX subcircuit".into());
        }
        if name == ".ENDS" {
            done = true;
            continue;
        }
        if !names.insert(name) {
            return Err(format!("Duplicate card {name}"));
        }
        match name.as_bytes()[0] {
            b'R' | b'C' if t.len() == 4 => {
                nodes.extend(t[1..3].iter().copied());
                devices.push(json!([name, t[1], t[2], number(t[3])?]));
            }
            b'X' if t.len() >= 8 && matches!(t[5], "SG13_LV_NMOS" | "SG13_LV_PMOS") => {
                nodes.extend(t[1..5].iter().copied());
                let mut get = |key: &str| {
                    number(
                        t[6..]
                            .iter()
                            .find_map(|s| s.strip_prefix(key))
                            .unwrap_or(""),
                    )
                };
                let w = get("W=")?;
                let l = get("L=")?;
                if t[6..].iter().any(|p| {
                    !["W=", "L=", "AS=", "AD=", "PS=", "PD="]
                        .iter()
                        .any(|k| p.starts_with(k))
                }) {
                    return Err(format!("Unsupported parameters on {name}"));
                }
                let mut junction = [0.; 4];
                for (i, key) in ["AS=", "AD=", "PS=", "PD="].iter().enumerate() {
                    if let Some(raw) = t[6..].iter().find_map(|s| s.strip_prefix(key)) {
                        junction[i] = if raw.parse::<f64>() == Ok(0.) {
                            0.
                        } else {
                            number(raw)?
                        };
                    }
                }
                devices.push(json!([
                    name,
                    t[1],
                    t[2],
                    t[3],
                    t[4],
                    &t[5][8..],
                    w,
                    l,
                    junction
                ]));
            }
            _ => return Err(format!("Unsupported KPEX card {name}")),
        }
        if nodes.len() > 512 || devices.len() > 4096 {
            return Err("Preview limited to 512 nodes / 4096 devices".into());
        }
    }
    if !done || devices.is_empty() || ports.iter().any(|p| !nodes.contains(p)) {
        return Err("Incomplete KPEX circuit or disconnected port".into());
    }
    Ok(json!({"ports":ports,"devices":devices}))
}
