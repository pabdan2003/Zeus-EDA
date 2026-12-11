use serde::Deserialize;

type Point = [f64; 2];

#[derive(Deserialize)]
struct Pair {
    start: [Point; 2],
    finish: [Point; 2],
    waypoints: Vec<Point>,
    pitch: f64,
}

fn subtract(a: Point, b: Point) -> Point {
    [a[0] - b[0], a[1] - b[1]]
}

fn midpoint(a: Point, b: Point) -> Point {
    [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5]
}

fn length(d: Point) -> f64 {
    d[0].hypot(d[1])
}

fn dot(a: Point, b: Point) -> f64 {
    a[0] * b[0] + a[1] * b[1]
}

fn dedup(points: &mut Vec<Point>) {
    points.dedup_by(|a, b| length(subtract(*a, *b)) <= 1e-8);
}

fn pair_paths(pair: Pair) -> Result<[Vec<Point>; 2], &'static str> {
    let Pair {
        start,
        finish,
        waypoints,
        pitch,
    } = pair;
    let mut line = vec![midpoint(start[0], start[1])];
    line.extend(waypoints);
    line.push(midpoint(finish[0], finish[1]));
    dedup(&mut line);
    if line.len() < 2 {
        return Err("The pair needs two distinct endpoints.");
    }
    let normals: Vec<_> = line
        .windows(2)
        .map(|p| {
            let d = subtract(p[1], p[0]);
            let size = length(d);
            [-d[1] / size, d[0] / size]
        })
        .collect();
    let side = if dot(subtract(start[0], start[1]), normals[0]) > 0.0 {
        1.0
    } else {
        -1.0
    };
    let last = *normals.last().unwrap();
    if dot(subtract(finish[0], finish[1]), last) * side <= 0.0 {
        return Err("The pair crosses at the destination. Approach the pads from the other side.");
    }
    let mut offsets = vec![normals[0]];
    for pair in normals.windows(2) {
        let (before, after) = (pair[0], pair[1]);
        let denominator = 1.0 + dot(before, after);
        if denominator < 0.3 {
            return Err("Use a wider bend for the differential pair.");
        }
        offsets.push([
            (before[0] + after[0]) / denominator,
            (before[1] + after[1]) / denominator,
        ]);
    }
    offsets.push(last);
    Ok([0, 1].map(|index| {
        let distance = side * pitch / 2.0 * if index == 0 { 1.0 } else { -1.0 };
        let mut result = vec![start[index]];
        result.extend(line.iter().zip(&offsets).map(|(point, normal)| {
            [
                point[0] + normal[0] * distance,
                point[1] + normal[1] * distance,
            ]
        }));
        result.push(finish[index]);
        dedup(&mut result);
        result
    }))
}

pub fn route(bytes: &[u8]) -> Option<String> {
    let pair: Pair = serde_json::from_slice(bytes).ok()?;
    if pair.pitch <= 0.0 {
        return None;
    }
    serde_json::to_string(&pair_paths(pair)).ok()
}

pub fn lengths(bytes: &[u8]) -> Option<String> {
    let tracks: Vec<Vec<Point>> = serde_json::from_slice(bytes).ok()?;
    let lengths: Vec<_> = tracks
        .iter()
        .map(|track| {
            track
                .windows(2)
                .map(|points| length(subtract(points[1], points[0])))
                .sum::<f64>()
        })
        .collect();
    if lengths.iter().any(|value| !value.is_finite()) {
        return None;
    }
    serde_json::to_string(&lengths).ok()
}
