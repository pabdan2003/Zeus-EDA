//! Small-cell, multi-terminal routing. Coordinates and costs in nm.
use super::{Rect, valid};
use serde::Deserialize;
use serde_json::{Value, json};
use std::cmp::Reverse;
use std::collections::{BTreeMap, BinaryHeap, HashMap, HashSet};
const METAL: [i64; 5] = [8, 10, 30, 50, 67];
const VIA: [i64; 4] = [19, 29, 49, 66];
type Pin = [i64; 3]; // x,y,metal index
#[derive(Deserialize, Clone)]
pub struct Block {
    layer: i64,
    rect: Rect,
    net: Option<String>,
}
impl Block {
    fn hits(&self, x: i64, y: i64, u: i64, v: i64, pad: i64) -> bool {
        let [a, b, c, d] = self.rect;
        x.min(u) < c + pad && x.max(u) > a - pad && y.min(v) < d + pad && y.max(v) > b - pad
    }
}
fn emit(out: &mut Vec<Value>, blocks: &mut Vec<Block>, net: &str, layer: i64, rect: Rect) {
    let [a, b, c, d] = rect;
    blocks.push(Block {
        layer,
        rect,
        net: Some(net.to_string()),
    });
    out.push(json!({"layer":[layer,0],"xy":[[a,b],[c,b],[c,d],[a,d],[a,b]]}));
}
fn segment(out: &mut Vec<Value>, blocks: &mut Vec<Block>, net: &str, p: Pin, q: Pin, r: i64) {
    let [x, y, z] = p;
    let [u, v, w] = q;
    if z == w {
        emit(
            out,
            blocks,
            net,
            METAL[z as usize],
            [x.min(u) - r, y.min(v) - r, x.max(u) + r, y.max(v) + r],
        );
    } else {
        for i in [z, w] {
            emit(
                out,
                blocks,
                net,
                METAL[i as usize],
                [x - 180, y - 180, x + 180, y + 180],
            );
        }
        emit(
            out,
            blocks,
            net,
            VIA[z.min(w) as usize],
            [x - 95, y - 95, x + 95, y + 95],
        );
    }
}
struct Grid<'a> {
    xs: Vec<i64>,
    ys: Vec<i64>,
    net: &'a str,
    r: i64,
}
impl Grid<'_> {
    fn path(
        &self,
        tree: &HashSet<Pin>,
        targets: &HashSet<Pin>,
        blocks: &[Block],
        budget: &mut usize,
    ) -> Result<Vec<Pin>, String> {
        // Multi-source Dijkstra. Include incoming axis so a straight continuation costs less.
        let mut queue = BinaryHeap::new();
        let mut dist = HashMap::new();
        let mut prev = HashMap::new();
        for &p in tree {
            queue.push(Reverse((0i64, p, 3usize)));
            dist.insert((p, 3), 0);
        }
        while let Some(Reverse((cost, p, axis))) = queue.pop() {
            if dist.get(&(p, axis)) != Some(&cost) {
                continue;
            }
            if targets.contains(&p) {
                let mut path = vec![p];
                let mut at = (p, axis);
                while let Some(&prior) = prev.get(&at) {
                    at = prior;
                    path.push(at.0);
                }
                path.reverse();
                return Ok(path);
            }
            *budget = budget
                .checked_sub(blocks.len() + 1)
                .ok_or("Routing budget exceeded")?;
            for dir in 0..3 {
                for delta in [-1, 1] {
                    let mut next = p;
                    if dir == 2 {
                        next[2] += delta;
                        if !(0..5).contains(&next[2]) {
                            continue;
                        }
                    } else {
                        let a = if dir == 0 { &self.xs } else { &self.ys };
                        let k = a.binary_search(&p[dir]).unwrap() as i64 + delta;
                        let Some(&value) = a.get(k as usize) else {
                            continue;
                        };
                        next[dir] = value;
                    }
                    let score = cost
                        + if dir == 2 {
                            3000
                        } else {
                            (next[dir] - p[dir]).abs()
                                + if axis < 2 && axis != dir { 500 } else { 0 }
                        };
                    if dist.get(&(next, dir)).is_some_and(|&c| c <= score) {
                        continue;
                    }
                    let [x, y, z] = p;
                    let [u, v, w] = next;
                    if blocks.iter().any(|b| {
                        if dir == 2 && b.layer == VIA[z.min(w) as usize] {
                            return b.hits(x, y, u, v, 315);
                        }
                        if b.net.as_deref() == Some(self.net)
                            || !(b.layer == METAL[z as usize] || b.layer == METAL[w as usize])
                        {
                            return false;
                        }
                        let [a, h, c, d] = b.rect;
                        let pad = if dir == 2 { 180 } else { self.r };
                        b.hits(
                            x,
                            y,
                            u,
                            v,
                            pad + if (c - a).min(d - h) > 10000 { 600 } else { 240 },
                        )
                    }) {
                        continue;
                    }
                    dist.insert((next, dir), score);
                    prev.insert((next, dir), (p, axis));
                    queue.push(Reverse((score, next, dir)));
                }
            }
        }
        Err(format!("No clear route: {}", self.net))
    }
}
pub fn connect(
    nets: BTreeMap<String, Vec<Pin>>,
    blocks: Vec<Block>,
    width: i64,
) -> Result<Value, String> {
    if !(200..=2000).contains(&width) || width % 10 != 0 || nets.is_empty() {
        return Err("Select 0.20–2 µm width in 10 nm steps and label terminals".into());
    }
    let mut budget = 50000000usize;
    let mut pending: Vec<_> = nets.into_iter().collect();
    let mut tried = HashSet::new();
    loop {
        match attempt(&pending, blocks.clone(), width, &mut budget) {
            Ok(mut result) => {
                result["retries"] = json!(tried.len());
                return Ok(result);
            }
            Err(e) => {
                let Some(name) = e.strip_prefix("No clear route: ") else {
                    return Err(e);
                };
                let Some(i) = pending.iter().position(|(n, _)| n == name) else {
                    return Err(e);
                };
                if i == 0 || tried.len() >= 4 || !tried.insert(name.to_owned()) {
                    return Err(e);
                }
                pending[..=i].rotate_right(1);
            }
        }
    }
}
fn attempt(
    nets: &[(String, Vec<Pin>)],
    mut blocks: Vec<Block>,
    width: i64,
    budget: &mut usize,
) -> Result<Value, String> {
    let mut out = vec![];
    let r = width / 2;
    let mut vias = 0;
    let mut count = 0;
    let good = |v: i64| (-2147470000..=2147470000).contains(&v);
    if blocks.iter().any(|b| !b.rect.iter().copied().all(good)) {
        return Err("GDSII range".into());
    }
    for (name, pins) in nets {
        let mut targets = HashSet::new();
        let mut xs = vec![];
        let mut ys = vec![];
        for &[x, y, layer] in pins {
            if !valid([x, y]) || !good(x) || !good(y) {
                return Err("Use 5 nm grid".into());
            }
            let z = METAL
                .iter()
                .position(|&m| m == layer)
                .ok_or("Metal1–5 only")?;
            if !blocks
                .iter()
                .any(|b| b.net.as_ref() == Some(name) && b.layer == layer && b.hits(x, y, x, y, 0))
            {
                return Err(format!("Unattached port {name}"));
            }
            targets.insert([x, y, z as i64]);
            xs.push(x);
            ys.push(y);
        }
        if targets.len() < 2 {
            continue;
        }
        count += 1;
        let first = *targets.iter().min().unwrap();
        targets.remove(&first);
        let mut tree = HashSet::from([first]);
        for block in &blocks {
            let [a, b, c, d] = block.rect;
            let margin = r.max(180) + if (c - a).min(d - b) > 10000 { 620 } else { 260 };
            xs.extend([
                a.div_euclid(5) * 5 - margin,
                c.div_euclid(5) * 5 + margin + 5,
            ]);
            ys.extend([
                b.div_euclid(5) * 5 - margin,
                d.div_euclid(5) * 5 + margin + 5,
            ]);
        }
        for axis in [&mut xs, &mut ys] {
            axis.sort_unstable();
            axis.dedup();
        }
        let grid = Grid {
            xs,
            ys,
            net: &name,
            r,
        };
        while !targets.is_empty() {
            let path = grid.path(&tree, &targets, &blocks, budget)?;
            let mut from = path[0];
            for i in 1..path.len() {
                let to = path[i];
                tree.insert(to);
                targets.remove(&to);
                if to[2] != from[2] {
                    vias += 1;
                } else if i + 1 < path.len()
                    && path[i + 1][2] == to[2]
                    && (from[0] == to[0]) == (to[0] == path[i + 1][0])
                {
                    continue;
                }
                segment(&mut out, &mut blocks, &name, from, to, r);
                from = to;
            }
        }
    }
    if count == 0 {
        return Err("Label two or more terminals with the same net name".into());
    }
    Ok(json!({"shapes":out,"nets":count,"vias":vias}))
}

pub fn order(top: String, cells: BTreeMap<String, Vec<String>>) -> Result<Value, String> {
    fn visit<'a>(
        name: &'a str,
        cells: &'a BTreeMap<String, Vec<String>>,
        active: &mut HashSet<&'a str>,
        done: &mut HashSet<&'a str>,
        out: &mut Vec<&'a str>,
    ) -> Result<(), String> {
        if done.contains(name) {
            return Ok(());
        }
        if active.len() >= 64 || !active.insert(name) {
            return Err(format!("Invalid hierarchy: {name}"));
        }
        for child in cells
            .get(name)
            .ok_or_else(|| format!("Missing cell: {name}"))?
        {
            visit(child, cells, active, done, out)?;
        }
        active.remove(name);
        done.insert(name);
        out.push(name);
        Ok(())
    }
    let mut out = vec![];
    visit(
        &top,
        &cells,
        &mut HashSet::new(),
        &mut HashSet::new(),
        &mut out,
    )?;
    Ok(json!({"order":out}))
}
