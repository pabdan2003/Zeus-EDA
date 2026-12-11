use serde::{Deserialize, Serialize};

type Point = [f64; 2];

fn sub(a: Point, b: Point) -> Point {
    [a[0] - b[0], a[1] - b[1]]
}
fn add(a: Point, b: Point) -> Point {
    [a[0] + b[0], a[1] + b[1]]
}
fn scale(a: Point, k: f64) -> Point {
    [a[0] * k, a[1] * k]
}
fn norm(a: Point) -> f64 {
    a[0].hypot(a[1])
}
fn dot(a: Point, b: Point) -> f64 {
    a[0] * b[0] + a[1] * b[1]
}

fn simplify(path: &mut Vec<Point>) {
    path.dedup_by(|a, b| norm(sub(*a, *b)) < 1e-8);
    let mut i = 1;
    while i + 1 < path.len() {
        let a = sub(path[i], path[i - 1]);
        let b = sub(path[i + 1], path[i]);
        if (a[0] * b[1] - a[1] * b[0]).abs() < 1e-9 && dot(a, b) >= 0.0 {
            path.remove(i);
        } else {
            i += 1;
        }
    }
}

fn dogleg(a: Point, b: Point, reverse: bool) -> Vec<Point> {
    let [dx, dy] = sub(b, a);
    let n = dx.abs().min(dy.abs());
    let diagonal = [n.copysign(dx), n.copysign(dy)];
    let corner = if reverse {
        sub(b, diagonal)
    } else {
        add(a, diagonal)
    };
    let mut points = vec![a, corner, b];
    simplify(&mut points);
    points
}

#[derive(Deserialize)]
struct BgaEscape {
    pad: Point,
    bounds: [f64; 4],
    pitch: Point,
    margin: f64,
    #[serde(default)]
    in_pad: bool,
}

#[derive(Serialize)]
struct Escape {
    entry: Vec<Point>,
    exit: Vec<Point>,
}

pub fn bga(bytes: &[u8]) -> Option<String> {
    let BgaEscape {
        pad,
        bounds: [left, top, right, bottom],
        pitch: [px, py],
        margin,
        in_pad,
    } = serde_json::from_slice(bytes).ok()?;
    if px <= 0.0 || py <= 0.0 || margin <= 0.0 || left >= right || top >= bottom {
        return None;
    }
    let mut plans = Vec::new();
    let dogbone = [
        [-px / 2.0, -py / 2.0],
        [px / 2.0, -py / 2.0],
        [-px / 2.0, py / 2.0],
        [px / 2.0, py / 2.0],
        [0.0, -py / 2.0],
        [0.0, py / 2.0],
        [-px / 2.0, 0.0],
        [px / 2.0, 0.0],
    ];
    let origins: &[[f64; 2]] = if in_pad { &[[0.0, 0.0]] } else { &dogbone };
    for &via_delta in origins {
        let via = add(pad, via_delta);
        let entry = dogleg(pad, via, false);
        for shift in [0.0, -0.5, 0.5, -1.0, 1.0, -1.5, 1.5] {
            for tip in [
                [left - margin, via[1] + shift * py],
                [right + margin, via[1] + shift * py],
                [via[0] + shift * px, top - margin],
                [via[0] + shift * px, bottom + margin],
            ] {
                for reverse in [false, true] {
                    let exit = dogleg(via, tip, reverse);
                    if exit.len() > 1 {
                        plans.push(Escape {
                            entry: entry.clone(),
                            exit,
                        });
                    }
                    if shift == 0.0 {
                        break;
                    }
                }
            }
        }
    }
    plans.sort_by(|a, b| {
        fn distance(path: &[Point]) -> f64 {
            path.windows(2).map(|p| norm(sub(p[0], p[1]))).sum()
        }
        (distance(&a.entry) + distance(&a.exit))
            .total_cmp(&(distance(&b.entry) + distance(&b.exit)))
    });
    serde_json::to_string(&plans).ok()
}

#[derive(Deserialize)]
struct Shove {
    path: Vec<Point>,
    route: Vec<Point>,
    step: f64,
    budget: f64,
}

fn perpendicular_side(path: &[Point], route: &[Point]) -> Point {
    let mid = scale(add(path[0], *path.last().unwrap()), 0.5);
    let mut nearest = (f64::INFINITY, [0.0; 2]);
    for p in route.windows(2) {
        let ray = sub(p[1], p[0]);
        let mag = dot(ray, ray);
        if mag < 1e-12 {
            continue;
        }
        let pos = add(
            p[0],
            scale(ray, (dot(sub(mid, p[0]), ray) / mag).clamp(0.0, 1.0)),
        );
        let delta = sub(mid, pos);
        let d = norm(delta);
        if d < nearest.0 {
            nearest = (d, if d < 1e-9 { [-ray[1], ray[0]] } else { delta });
        }
    }
    nearest.1
}

#[derive(Serialize)]
struct Displacement {
    delta: Point,
    path: Vec<Point>,
}

pub fn shove(bytes: &[u8]) -> Option<String> {
    let Shove {
        path,
        route,
        step,
        budget,
    } = serde_json::from_slice(bytes).ok()?;
    if path.is_empty() || route.len() < 2 || step <= 0.0 || budget < step || budget > 25.0 {
        return None;
    }
    let away = perpendicular_side(&path, &route);
    let mut directions: Vec<_> = (0..8)
        .map(|i| {
            let (s, c) = (f64::from(i) * std::f64::consts::FRAC_PI_4).sin_cos();
            [c, s]
        })
        .collect();
    directions.sort_by(|a, b| dot(*b, away).total_cmp(&dot(*a, away)));
    let mut candidates = Vec::new();
    let steps = (budget / step).floor().min(32.0) as usize;
    let start = path[0];
    let end = *path.last()?;
    for i in 1..=steps {
        for &dir in &directions {
            let delta = scale(dir, step * i as f64);
            if path.len() == 1 {
                candidates.push(Displacement {
                    delta,
                    path: vec![add(start, delta)],
                });
                continue;
            }
            let mut shifted: Vec<_> = path.iter().map(|&p| add(p, delta)).collect();
            // Move the middle of the trace and reserve a lead-in at both fixed ends.
            let a = sub(path[1], start);
            let b = sub(path[path.len() - 2], end);
            if norm(a) < 1e-8 || norm(b) < 1e-8 {
                continue;
            }
            let lead = norm(delta) * 1.1;
            shifted[0] = add(shifted[0], scale(a, (lead / norm(a)).min(0.29)));
            let last = shifted.len() - 1;
            shifted[last] = add(shifted[last], scale(b, (lead / norm(b)).min(0.29)));
            for reverse in [false, true] {
                let mut result = dogleg(start, shifted[0], reverse);
                result.extend_from_slice(&shifted[1..]);
                result.extend(dogleg(shifted[last], end, !reverse).into_iter().skip(1));
                simplify(&mut result);
                candidates.push(Displacement {
                    delta,
                    path: result,
                });
            }
        }
    }
    serde_json::to_string(&candidates).ok()
}

#[derive(Deserialize)]
struct MoveEnd {
    path: Vec<Point>,
    start: Option<Point>,
    end: Option<Point>,
}

pub fn move_end(bytes: &[u8]) -> Option<String> {
    let MoveEnd { path, start, end } = serde_json::from_slice(bytes).ok()?;
    if path.len() < 2 {
        return None;
    }
    let mut result = Vec::new();
    for reverse in [false, true] {
        let mut route = Vec::new();
        let mut middle = path.as_slice();
        if let Some(p) = start {
            route.extend(
                dogleg(p, path[1], reverse)
                    .into_iter()
                    .take_while(|&q| q != path[1]),
            );
            middle = &middle[1..];
        }
        if let Some(p) = end {
            middle = &middle[..middle.len() - 1];
            route.extend_from_slice(middle);
            let tail = if path.len() == 2 && start.is_some() {
                dogleg(start?, p, reverse)
            } else {
                dogleg(path[path.len() - 2], p, !reverse)
            };
            if path.len() == 2 && start.is_some() {
                route = tail;
            } else {
                route.extend(tail.into_iter().skip(1));
            }
        } else {
            route.extend_from_slice(middle);
        }
        simplify(&mut route);
        if route.len() >= 2 {
            result.push(route);
        }
    }
    serde_json::to_string(&result).ok()
}
