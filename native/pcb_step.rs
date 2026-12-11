use serde::Deserialize;
use std::collections::HashMap;
use std::fmt::Write;

type Point = [f64; 3];

#[derive(Deserialize)]
struct Model {
    name: String,
    vertices: Vec<Point>,
    faces: Vec<[usize; 3]>,
    offset: Point,
    rotation: Point,
    position: [f64; 2],
    angle: f64,
    back: bool,
}

#[derive(Deserialize)]
struct Assembly {
    size: [f64; 2],
    thickness: f64,
    holes: Vec<[f64; 5]>,
    parts: Vec<Model>,
}

struct Step {
    output: String,
    next: usize,
    context: usize,
    product_context: usize,
    definition_context: usize,
    axis: usize,
    coordinates: HashMap<usize, Point>,
    edges: HashMap<(usize, usize), usize>,
    vertices: HashMap<usize, usize>,
}

fn refs(ids: &[usize]) -> String {
    ids.iter()
        .map(|id| format!("#{id}"))
        .collect::<Vec<_>>()
        .join(",")
}

fn quoted(value: &str) -> String {
    let mut result = String::new();
    for ch in value.chars() {
        match ch {
            '\'' => result.push_str("''"),
            '\\' => result.push_str("\\\\"),
            ' '..='~' => result.push(ch),
            ch => write!(result, "\\X4\\{:08X}\\X0\\", ch as u32).unwrap(),
        }
    }
    result
}

impl Step {
    fn new() -> Self {
        let mut step = Self {
            output: "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('NODALAB PCB assembly'),'2;1');\nFILE_NAME('pcb.step','',('NODALAB'),(''),'NODALAB','NODALAB','');\nFILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n".into(),
            next: 1,
            context: 0,
            product_context: 0,
            definition_context: 0,
            axis: 0,
            coordinates: HashMap::new(),
            edges: HashMap::new(),
            vertices: HashMap::new(),
        };
        let application =
            step.add("APPLICATION_CONTEXT('core data for automotive mechanical design processes')");
        step.add(format!("APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{application})"));
        step.product_context = step.add(format!("PRODUCT_CONTEXT('',#{application},'mechanical')"));
        step.definition_context = step.add(format!(
            "PRODUCT_DEFINITION_CONTEXT('part definition',#{application},'design')"
        ));
        let length = step.add("(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))");
        let angle = step.add("(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.))");
        let solid = step.add("(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT())");
        let uncertainty = step.add(format!("UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-7),#{length},'distance_accuracy_value','')"));
        step.context = step.add(format!("(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{uncertainty})) GLOBAL_UNIT_ASSIGNED_CONTEXT((#{length},#{angle},#{solid})) REPRESENTATION_CONTEXT('','mm'))"));
        let origin = step.point([0.0; 3]);
        step.axis = step.add(format!("AXIS2_PLACEMENT_3D('',#{origin},$,$)"));
        step
    }

    fn add(&mut self, row: impl AsRef<str>) -> usize {
        let id = self.next;
        writeln!(self.output, "#{id}={};", row.as_ref()).unwrap();
        self.next += 1;
        id
    }

    fn point(&mut self, p: Point) -> usize {
        let [x, y, z] = p;
        let id = self.add(format!("CARTESIAN_POINT('',({x:.7},{y:.7},{z:.7}))"));
        self.coordinates.insert(id, p);
        id
    }

    fn direction(&mut self, [x, y, z]: Point) -> usize {
        self.add(format!("DIRECTION('',({x:.12},{y:.12},{z:.12}))"))
    }

    fn vertex(&mut self, id: usize) -> usize {
        if let Some(&vertex) = self.vertices.get(&id) {
            return vertex;
        }
        let vertex = self.add(format!("VERTEX_POINT('',#{id})"));
        self.vertices.insert(id, vertex);
        vertex
    }

    fn oriented_edge(&mut self, a: usize, b: usize) -> usize {
        let (low, high) = (a.min(b), a.max(b));
        let edge = if let Some(&edge) = self.edges.get(&(low, high)) {
            edge
        } else {
            let delta = subtract(self.coordinates[&high], self.coordinates[&low]);
            let length = norm(delta);
            let direction = self.direction(delta.map(|value| value / length));
            let vector = self.add(format!("VECTOR('',#{direction},1.0)"));
            let line = self.add(format!("LINE('',#{low},#{vector})"));
            let start = self.vertex(low);
            let end = self.vertex(high);
            let edge = self.add(format!("EDGE_CURVE('',#{start},#{end},#{line},.T.)"));
            self.edges.insert((low, high), edge);
            edge
        };
        let same = if a < b { ".T." } else { ".F." };
        self.add(format!("ORIENTED_EDGE('',*,*,#{edge},{same})"))
    }

    fn bound(&mut self, ring: &[usize], outer: bool) -> usize {
        let edges: Vec<_> = ring
            .iter()
            .zip(ring.iter().cycle().skip(1))
            .map(|(&a, &b)| self.oriented_edge(a, b))
            .collect();
        let ring = self.add(format!("EDGE_LOOP('',({}))", refs(&edges)));
        let kind = if outer {
            "FACE_OUTER_BOUND"
        } else {
            "FACE_BOUND"
        };
        self.add(format!("{kind}('',#{ring},.T.)"))
    }

    fn part(&mut self, name: &str, representation: usize) -> usize {
        let name = quoted(name);
        let product = self.add(format!(
            "PRODUCT('{name}','{name}','',(#{:}))",
            self.product_context
        ));
        self.add(format!(
            "PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,(#{product}))"
        ));
        let formation = self.add(format!("PRODUCT_DEFINITION_FORMATION('','',#{product})"));
        let definition = self.add(format!(
            "PRODUCT_DEFINITION('design','',#{formation},#{})",
            self.definition_context
        ));
        let shape = self.add(format!("PRODUCT_DEFINITION_SHAPE('','',#{definition})"));
        self.add(format!(
            "SHAPE_DEFINITION_REPRESENTATION(#{shape},#{representation})"
        ));
        definition
    }

    fn connect(&mut self, parent: (usize, usize), part: (usize, usize), name: &str) {
        let label = quoted(name);
        let relationship = self.add(format!(
            "NEXT_ASSEMBLY_USAGE_OCCURRENCE('{label}','{label}','',#{},#{},$)",
            parent.0, part.0
        ));
        let placed = self.add(format!(
            "PRODUCT_DEFINITION_SHAPE('Placement','',#{relationship})"
        ));
        let transform = self.add(format!(
            "ITEM_DEFINED_TRANSFORMATION('','',#{0},#{0})",
            self.axis
        ));
        let representations = self.add(format!(
            "(REPRESENTATION_RELATIONSHIP('','',#{},#{}) REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#{transform}) SHAPE_REPRESENTATION_RELATIONSHIP())",
            part.1, parent.1
        ));
        self.add(format!(
            "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#{representations},#{placed})"
        ));
    }

    fn face(&mut self, outer: &[usize], holes: &[Vec<usize>]) -> usize {
        let first = self.coordinates[&outer[0]];
        let u = subtract(self.coordinates[&outer[1]], first);
        let v = subtract(self.coordinates[&outer[2]], first);
        let n = cross(u, v);
        let n = self.direction(n.map(|value| value / norm(n)));
        let u = self.direction(u.map(|value| value / norm(u)));
        let frame = self.add(format!("AXIS2_PLACEMENT_3D('',#{},#{n},#{u})", outer[0]));
        let plane = self.add(format!("PLANE('',#{frame})"));
        let mut bounds = vec![self.bound(outer, true)];
        bounds.extend(holes.iter().map(|hole| self.bound(hole, false)));
        self.add(format!(
            "ADVANCED_FACE('',({}),#{plane},.T.)",
            refs(&bounds)
        ))
    }

    fn extrude(
        &mut self,
        outer: &[[f64; 2]],
        holes: &[Vec<[f64; 2]>],
        bottom: f64,
        top: f64,
    ) -> usize {
        let mut bottom_loops = Vec::new();
        let mut top_loops = Vec::new();
        let mut faces = Vec::new();
        for ring in std::iter::once(outer).chain(holes.iter().map(Vec::as_slice)) {
            let lower: Vec<_> = ring
                .iter()
                .map(|&[x, y]| self.point([x, y, bottom]))
                .collect();
            let upper: Vec<_> = ring.iter().map(|&[x, y]| self.point([x, y, top])).collect();
            for index in 0..ring.len() {
                let next = (index + 1) % ring.len();
                faces.push(self.face(&[lower[index], lower[next], upper[next], upper[index]], &[]));
            }
            bottom_loops.push(lower.into_iter().rev().collect::<Vec<_>>());
            top_loops.push(upper);
        }
        faces.push(self.face(&bottom_loops[0], &bottom_loops[1..]));
        faces.push(self.face(&top_loops[0], &top_loops[1..]));
        self.brep(&faces)
    }

    fn brep(&mut self, faces: &[usize]) -> usize {
        let shell = self.add(format!("CLOSED_SHELL('',({}))", refs(faces)));
        self.add(format!("MANIFOLD_SOLID_BREP('',#{shell})"))
    }

    fn model(&mut self, model: &Model, half: f64) -> Option<Vec<(usize, bool)>> {
        let side = if model.back { -1.0 } else { 1.0 };
        let (sin, cos) = model.angle.to_radians().sin_cos();
        let mut welded = HashMap::new();
        let mut points = Vec::with_capacity(model.vertices.len());
        for &coordinate in &model.vertices {
            let mut p = coordinate;
            for (axis, angle) in model.rotation.iter().enumerate() {
                let (s, c) = angle.to_radians().sin_cos();
                let (i, j) = ((axis + 1) % 3, (axis + 2) % 3);
                (p[i], p[j]) = (p[i] * c - p[j] * s, p[i] * s + p[j] * c);
            }
            for (value, offset) in p.iter_mut().zip(model.offset) {
                *value += offset;
            }
            let x = p[0] * side;
            let y = p[1];
            let world = [
                model.position[0] + x * cos - y * sin,
                model.position[1] - x * sin - y * cos,
                (p[2] + half) * side,
            ];
            if world.iter().any(|v| !v.is_finite() || v.abs() > 10_000.0) {
                return None;
            }
            let key = world.map(|v| (v * 1_000_000.0).round() as i64);
            points.push(*welded.entry(key).or_insert_with(|| self.point(world)));
        }
        let mut triangles = Vec::new();
        for &[a, b, c] in &model.faces {
            // Local PCB models use screen Y. Export in a right-handed CAD frame.
            let triangle = [*points.get(a)?, *points.get(c)?, *points.get(b)?];
            let [a, b, c] = triangle.map(|id| self.coordinates[&id]);
            if norm(cross(subtract(b, a), subtract(c, a))) > 1e-10 {
                triangles.push(triangle);
            }
        }
        let mut adjacent = HashMap::<_, Vec<_>>::new();
        for (i, &[a, b, c]) in triangles.iter().enumerate() {
            for (a, b) in [(a, b), (b, c), (c, a)] {
                adjacent
                    .entry((a.min(b), a.max(b)))
                    .or_default()
                    .push((i, a < b));
            }
        }
        let mut visited = vec![false; triangles.len()];
        let mut solids = Vec::new();
        for index in 0..triangles.len() {
            if visited[index] {
                continue;
            }
            let mut pending = vec![index];
            visited[index] = true;
            let mut faces = Vec::new();
            let mut closed = true;
            while let Some(i) = pending.pop() {
                let [a, b, c] = triangles[i];
                faces.push(self.face(&[a, b, c], &[]));
                for (a, b) in [(a, b), (b, c), (c, a)] {
                    let edges = &adjacent[&(a.min(b), a.max(b))];
                    closed &= edges.len() == 2 && edges[0].1 != edges[1].1;
                    for &(j, _) in edges {
                        if !visited[j] {
                            visited[j] = true;
                            pending.push(j);
                        }
                    }
                }
            }
            // Imported tessellations may contain visible open shells, for example markings.
            let geometry = if closed {
                self.brep(&faces)
            } else {
                let shell = self.add(format!("OPEN_SHELL('',({}))", refs(&faces)));
                self.add(format!("SHELL_BASED_SURFACE_MODEL('',(#{shell}))"))
            };
            solids.push((geometry, closed));
        }
        (!solids.is_empty()).then_some(solids)
    }
}

fn subtract(a: Point, b: Point) -> Point {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}

fn cross(a: Point, b: Point) -> Point {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

fn norm(p: Point) -> f64 {
    p.iter().map(|value| value * value).sum::<f64>().sqrt()
}

pub fn export(bytes: &[u8]) -> Option<String> {
    let board: Assembly = serde_json::from_slice(bytes).ok()?;
    let [w, h] = board.size;
    let half = board.thickness / 2.0;
    if w <= 0.0 || h <= 0.0 || half <= 0.0 {
        return None;
    }
    let mut holes = Vec::new();
    let mut heights = vec![-half, half];
    for &[x, y, diameter, bottom, top] in &board.holes {
        let radius = diameter / 2.0;
        if bottom < -half
            || top > half
            || top <= bottom
            || radius <= 0.0
            || x - radius <= 0.0
            || y - radius <= 0.0
            || x + radius >= w
            || y + radius >= h
        {
            return None;
        }
        if board.holes.iter().any(|other| {
            other != &[x, y, diameter, bottom, top]
                && bottom < other[4]
                && top > other[3]
                && (x - other[0]).hypot(y - other[1]) <= radius + other[2] / 2.0
        }) {
            return None;
        }
        // Keep chord error below 0.005 mm for the exported mechanical hole.
        let segments = (std::f64::consts::PI / (1.0 - (0.005 / radius).min(1.0)).acos())
            .ceil()
            .max(12.0) as usize;
        heights.extend([bottom, top]);
        holes.push((
            bottom,
            top,
            (0..segments)
                .map(|i| {
                    let angle = -std::f64::consts::TAU * i as f64 / segments as f64;
                    [x + radius * angle.cos(), y + radius * angle.sin()]
                })
                .collect::<Vec<_>>(),
        ));
    }
    let mut step = Step::new();
    let axis = step.axis;
    let context = step.context;
    let root_rep = step.add(format!("SHAPE_REPRESENTATION('',(#{axis}),#{context})"));
    let root = (step.part("NODALAB Assembly", root_rep), root_rep);
    heights.sort_by(f64::total_cmp);
    heights.dedup();
    let mut pcb = vec![axis];
    let perimeter = [[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]];
    for pair in heights.windows(2) {
        let (bottom, top) = (pair[0], pair[1]);
        let openings: Vec<_> = holes
            .iter()
            .filter(|(lo, hi, _)| *lo <= bottom && *hi >= top)
            .map(|(_, _, ring)| ring.clone())
            .collect();
        pcb.push(step.extrude(&perimeter, &openings, bottom, top));
    }
    let pcb_rep = step.add(format!(
        "ADVANCED_BREP_SHAPE_REPRESENTATION('',({}),#{context})",
        refs(&pcb)
    ));
    let substrate = step.part("PCB", pcb_rep);
    step.connect(root, (substrate, pcb_rep), "PCB");
    for model in &board.parts {
        let models = step.model(model, half)?;
        let primary = step.add(format!("SHAPE_REPRESENTATION('',(#{axis}),#{context})"));
        for (geometry, closed) in models {
            let kind = if closed {
                "ADVANCED_BREP_SHAPE_REPRESENTATION"
            } else {
                "MANIFOLD_SURFACE_SHAPE_REPRESENTATION"
            };
            let repr = step.add(format!("{kind}('',(#{axis},#{geometry}),#{context})"));
            step.add(format!(
                "SHAPE_REPRESENTATION_RELATIONSHIP('','',#{primary},#{repr})"
            ));
        }
        let component = step.part(&model.name, primary);
        step.connect(root, (component, primary), &model.name);
    }
    step.output.push_str("ENDSEC;\nEND-ISO-10303-21;\n");
    Some(step.output)
}
