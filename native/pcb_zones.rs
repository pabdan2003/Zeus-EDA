use clipper2_rust::{
    ClipType, EndType, FillRule, JoinType, Path64, Paths64, Point64, PolyTree64, area,
    boolean_op_tree_64, difference_64, inflate_paths_64, intersect_64, union_subjects_64,
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

type Point = [f64; 2];
const SCALE: f64 = 10_000.0;
const SAFETY_MARGIN: f64 = 0.002;

#[derive(Deserialize)]
struct Zone {
    net: String,
    layer: u16,
    points: Vec<Point>,
    gap: f64,
    spoke_width: f64,
    priority: i32,
    thermal: bool,
    remove_islands: bool,
    keepout: bool,
}

#[derive(Deserialize)]
struct Copper {
    net: String,
    layers: u16,
    contours: Vec<Vec<Point>>,
    thermal: bool,
}

#[derive(Deserialize)]
struct Board {
    outline: [f64; 4],
    edge_clearance: f64,
    clearance: BTreeMap<String, f64>,
    zones: Vec<Zone>,
    copper: Vec<Copper>,
}

#[derive(Serialize)]
struct Island {
    zone: usize,
    contours: Vec<Vec<Point>>,
}

fn coordinate(value: f64) -> Option<i64> {
    (value.is_finite() && value.abs() <= 100_000.0).then_some((value * SCALE).round() as i64)
}

fn path(points: &[Point]) -> Option<Path64> {
    let mut output = points
        .iter()
        .map(|&[x, y]| Some(Point64::new(coordinate(x)?, coordinate(y)?)))
        .collect::<Option<Path64>>()?;
    output.dedup();
    if output.first() == output.last() {
        output.pop();
    }
    Some(output)
}

fn rectangle(x0: i64, y0: i64, x1: i64, y1: i64) -> Path64 {
    vec![
        Point64::new(x0, y0),
        Point64::new(x1, y0),
        Point64::new(x1, y1),
        Point64::new(x0, y1),
    ]
}

fn grow(paths: &Paths64, gap: f64) -> Paths64 {
    inflate_paths_64(
        paths,
        (gap + SAFETY_MARGIN) * SCALE,
        JoinType::Round,
        EndType::Polygon,
        2.0,
        2.0,
    )
}

fn thermal_cuts(pad: &Paths64, gap: f64, width: f64) -> Paths64 {
    let expanded = grow(pad, gap);
    let mut vertices = pad.iter().flatten();
    let Some(first) = vertices.next() else {
        return expanded;
    };
    let (mut x0, mut y0, mut x1, mut y1) = (first.x, first.y, first.x, first.y);
    for vertex in vertices {
        x0 = x0.min(vertex.x);
        y0 = y0.min(vertex.y);
        x1 = x1.max(vertex.x);
        y1 = y1.max(vertex.y);
    }
    let middle_x = (x0 + x1) / 2;
    let middle_y = (y0 + y1) / 2;
    let reach = ((gap + 2.0 * SAFETY_MARGIN) * SCALE).ceil() as i64;
    let half = (width * SCALE / 2.0).round().max(1.0) as i64;
    let spokes = vec![
        rectangle(x0 - reach, middle_y - half, x1 + reach, middle_y + half),
        rectangle(middle_x - half, y0 - reach, middle_x + half, y1 + reach),
    ];
    difference_64(&expanded, &spokes, FillRule::NonZero)
}

fn fill(board: Board) -> Option<Vec<Island>> {
    let [x, y, w, h] = board.outline;
    let inset = board.edge_clearance + SAFETY_MARGIN;
    if !inset.is_finite() || inset < 0.0 || w <= 0.0 || h <= 0.0 {
        return None;
    }
    let mut filled: Vec<(usize, Paths64)> = Vec::new();
    if w <= 2.0 * inset || h <= 2.0 * inset {
        return Some(Vec::new());
    }
    let interior = vec![rectangle(
        coordinate(x + inset)?,
        coordinate(y + inset)?,
        coordinate(x + w - inset)?,
        coordinate(y + h - inset)?,
    )];
    let geometry = board
        .copper
        .iter()
        .map(|item| {
            item.contours
                .iter()
                .map(|ring| path(ring))
                .collect::<Option<Paths64>>()
                .map(|paths| union_subjects_64(&paths, FillRule::EvenOdd))
        })
        .collect::<Option<Vec<_>>>()?;
    let mut order = Vec::new();
    let mut keepouts = Vec::new();
    for (index, zone) in board.zones.iter().enumerate() {
        let polygon = path(&zone.points)?;
        if polygon.len() < 3 || area(&polygon).abs() < SCALE {
            return None;
        }
        if zone.keepout {
            let shape = union_subjects_64(&vec![polygon], FillRule::EvenOdd);
            keepouts.push((zone.layer, shape));
        } else {
            order.push(index);
        }
    }
    order.sort_by_key(|&index| std::cmp::Reverse(board.zones[index].priority));
    let clearance = |net: &str| board.clearance.get(net).copied().unwrap_or_default();
    for index in order {
        let zone = &board.zones[index];
        if zone.gap < 0.0
            || zone.spoke_width <= 0.0
            || !zone.gap.is_finite()
            || !zone.spoke_width.is_finite()
            || !zone.layer.is_power_of_two()
            || zone.net.trim().is_empty()
        {
            return None;
        }
        let boundary = path(&zone.points)?;
        if boundary.len() < 3 || area(&boundary).abs() < SCALE {
            return None;
        }
        let subject = intersect_64(&vec![boundary], &interior, FillRule::NonZero);
        let gap_for = |net: &str| zone.gap.max(clearance(&zone.net)).max(clearance(net));
        let mut holes: Paths64 = keepouts
            .iter()
            .filter(|(layer, _)| zone.layer == *layer)
            .flat_map(|(_, paths)| grow(paths, gap_for("")))
            .collect();
        let mut anchors: Paths64 = Vec::new();
        for (item, paths) in board.copper.iter().zip(&geometry) {
            if item.layers & zone.layer == 0 || paths.is_empty() {
                continue;
            }
            if item.net == zone.net {
                anchors.extend(paths.iter().cloned());
                if zone.thermal && item.thermal {
                    holes.extend(thermal_cuts(paths, gap_for(&item.net), zone.spoke_width));
                }
            } else {
                holes.extend(grow(paths, gap_for(&item.net)));
            }
        }
        for (earlier, paths) in &filled {
            let other = &board.zones[*earlier];
            if zone.layer == other.layer {
                if zone.net == other.net {
                    anchors.extend(paths.iter().cloned());
                } else {
                    holes.extend(grow(paths, gap_for(&other.net).max(other.gap)));
                }
            }
        }
        let mut tree = PolyTree64::new();
        boolean_op_tree_64(
            ClipType::Difference,
            FillRule::NonZero,
            &subject,
            &holes,
            &mut tree,
        );
        for (node_id, node) in tree.nodes.iter().enumerate().skip(1) {
            if tree.is_hole(node_id) {
                continue;
            }
            let mut contours = vec![node.polygon().clone()];
            contours.extend(
                node.children()
                    .iter()
                    .map(|&child| tree.nodes[child].polygon().clone()),
            );
            if !zone.remove_islands
                || !intersect_64(&contours, &anchors, FillRule::NonZero).is_empty()
            {
                filled.push((index, contours));
            }
        }
    }
    Some(
        filled
            .into_iter()
            .map(|(zone, paths)| Island {
                zone,
                contours: paths
                    .into_iter()
                    .map(|ring| {
                        ring.into_iter()
                            .map(|vertex| [vertex.x as f64 / SCALE, vertex.y as f64 / SCALE])
                            .collect()
                    })
                    .collect(),
            })
            .collect(),
    )
}

pub fn fill_json(input: &[u8]) -> Option<String> {
    serde_json::to_string(&fill(serde_json::from_slice(input).ok()?)?).ok()
}
