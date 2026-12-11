use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

type Point = [f64; 2];
const PREFIX: &str = "nodalab/steps/pcb";

#[derive(Deserialize)]
struct Feature {
    contours: Vec<Vec<Point>>,
    width: f64,
    #[serde(default)]
    drill: bool,
    #[serde(default)]
    filled_capped: bool,
    #[serde(default)]
    in_pad: bool,
    flash: Option<Flash>,
    tag: Option<String>,
}

#[derive(Deserialize)]
struct Flash {
    shape: String,
    width: f64,
    height: f64,
    angle: f64,
}

impl Flash {
    fn symbol(&self) -> String {
        let (w, h) = (self.width * 1000.0, self.height * 1000.0);
        match self.shape.as_str() {
            "circle" => format!("r{w:.3}"),
            "oval" => format!("oval{w:.3}x{h:.3}"),
            _ => format!("rect{w:.3}x{h:.3}"),
        }
    }
}

#[derive(Deserialize)]
struct Pin {
    number: String,
    absolute: Point,
    local: Point,
    width: f64,
    height: f64,
    drill: f64,
    net: usize,
    shape: String,
    plated: bool,
    side: String,
}

#[derive(Deserialize)]
struct Component {
    reference: String,
    package: String,
    value: String,
    position: Point,
    angle: f64,
    back: bool,
    width: f64,
    height: f64,
    pins: Vec<Pin>,
}

#[derive(Deserialize)]
struct Job {
    size: Point,
    nets: Vec<String>,
    stack: Vec<crate::pcb_stack::StackLayer>,
    layers: BTreeMap<String, Vec<Feature>>,
    #[serde(default)]
    drill_spans: BTreeMap<String, [usize; 2]>,
    #[serde(default)]
    laser_drill_layers: BTreeSet<String>,
    #[serde(default)]
    laser_entries: BTreeMap<String, usize>,
    components: Vec<Component>,
    subnets: BTreeMap<String, usize>,
}

#[derive(Clone, Copy)]
struct Layer<'a> {
    name: &'a str,
    kind: &'static str,
}

const LAYERS: [Layer<'static>; 13] = [
    Layer {
        name: "comp_+_top",
        kind: "COMPONENT",
    },
    Layer {
        name: "f.silk",
        kind: "SILK_SCREEN",
    },
    Layer {
        name: "f.paste",
        kind: "SOLDER_PASTE",
    },
    Layer {
        name: "f.mask",
        kind: "SOLDER_MASK",
    },
    Layer {
        name: "top",
        kind: "SIGNAL",
    },
    Layer {
        name: "dielectric",
        kind: "DIELECTRIC",
    },
    Layer {
        name: "bottom",
        kind: "SIGNAL",
    },
    Layer {
        name: "b.mask",
        kind: "SOLDER_MASK",
    },
    Layer {
        name: "b.paste",
        kind: "SOLDER_PASTE",
    },
    Layer {
        name: "b.silk",
        kind: "SILK_SCREEN",
    },
    Layer {
        name: "comp_+_bot",
        kind: "COMPONENT",
    },
    Layer {
        name: "plated",
        kind: "DRILL",
    },
    Layer {
        name: "non_plated",
        kind: "DRILL",
    },
];

fn token(value: &str) -> String {
    let mut output = String::new();
    for byte in value.bytes() {
        if byte.is_ascii_graphic() && !matches!(byte, b';' | b'%' | b'\'' | b'"') {
            output.push(char::from(byte));
        } else {
            write!(output, "%{byte:02X}").unwrap();
        }
    }
    if output.is_empty() {
        output.push('_');
    }
    output
}

fn surface(contours: &[Vec<Point>], output: &mut String) -> Option<()> {
    output.push_str("S P 0\n");
    for (index, contour) in contours.iter().enumerate() {
        let &[x, y] = contour.first()?;
        if contour.len() < 3 {
            return None;
        }
        writeln!(
            output,
            "OB {x:.6} {y:.6} {}",
            if index == 0 { "I" } else { "H" }
        )
        .unwrap();
        for &[x, y] in contour.iter().skip(1) {
            writeln!(output, "OS {x:.6} {y:.6}").unwrap();
        }
        if contour.first() != contour.last() {
            writeln!(output, "OS {x:.6} {y:.6}").unwrap();
        }
        output.push_str("OE\n");
    }
    output.push_str("SE\n");
    Some(())
}

type References = BTreeMap<String, Vec<(char, usize, usize)>>;

fn feature_file(
    features: &[Feature],
    layer_index: usize,
    references: &mut References,
) -> Option<String> {
    let round_symbol = |width: f64| format!("r{:.3}", width * 1000.0);
    let symbols = features
        .iter()
        .filter_map(|feature| {
            if let Some(flash) = &feature.flash {
                Some(flash.symbol())
            } else if feature.width > 0.0 {
                Some(round_symbol(feature.width))
            } else {
                None
            }
        })
        .collect::<BTreeSet<_>>()
        .into_iter()
        .zip(0..)
        .collect::<BTreeMap<_, _>>();
    let tools = features
        .iter()
        .filter(|feature| feature.drill)
        .map(|feature| (feature.width * 1_000_000.0).round() as i64)
        .collect::<BTreeSet<_>>()
        .into_iter()
        .zip(1..)
        .collect::<BTreeMap<_, _>>();
    let mut body = String::new();
    let mut count = 0;
    for feature in features {
        let start = count;
        if let Some(flash) = &feature.flash {
            let symbol = symbols.get(&flash.symbol())?;
            let &[x, y] = feature.contours.first()?.first()?;
            let angle = flash.angle.rem_euclid(360.0);
            writeln!(body, "P {x:.6} {y:.6} {symbol} P 0 8 {angle:.6}").unwrap();
            count += 1;
        } else if feature.width == 0.0 {
            surface(&feature.contours, &mut body)?;
            count += 1;
        } else {
            let symbol = symbols.get(&round_symbol(feature.width))?;
            for contour in &feature.contours {
                if feature.drill {
                    let &[x, y] = contour.first()?;
                    let tool = tools.get(&((feature.width * 1_000_000.0).round() as i64))?;
                    let treatment = match (feature.filled_capped, feature.in_pad) {
                        (true, true) => ",1=0,2=0,3",
                        (true, false) => ",1=0,2=0",
                        (false, true) => return None,
                        _ => "",
                    };
                    writeln!(
                        body,
                        "P {x:.6} {y:.6} {symbol} P 0 8 0.0 ;0={tool}{treatment}"
                    )
                    .unwrap();
                    count += 1;
                } else {
                    for segment in contour
                        .windows(2)
                        .filter(|segment| segment[0] != segment[1])
                    {
                        let [x0, y0] = segment[0];
                        let [x1, y1] = segment[1];
                        writeln!(body, "L {x0:.6} {y0:.6} {x1:.6} {y1:.6} {symbol} P 0").unwrap();
                        count += 1;
                    }
                }
            }
        }
        if let Some(tag) = &feature.tag {
            let kind = if feature.drill { 'H' } else { 'C' };
            references
                .entry(tag.clone())
                .or_default()
                .extend((start..count).map(|number| (kind, layer_index, number)));
        }
    }
    let mut output = format!("UNITS=MM\nF {count}\n");
    for (name, id) in symbols {
        writeln!(output, "${id} {name} M").unwrap();
    }
    if features.iter().any(|feature| feature.drill) {
        output.push_str("@0 .drill\n");
        if features.iter().any(|feature| feature.filled_capped) {
            output
                .push_str("@1 .ipc_via_type_top\n@2 .ipc_via_type_bottom\n@3 .via_in_pad\n&0 7\n");
        }
    }
    output.push_str(&body);
    Some(output)
}

fn drill_tools(features: &[Feature], plated: bool, laser: bool) -> String {
    let mut result = String::from("UNITS=MM\n");
    let widths = features
        .iter()
        .map(|f| (f.width * 1_000_000.0).round() as i64)
        .collect::<BTreeSet<_>>();
    for (index, width) in widths.into_iter().enumerate() {
        let kind = if laser {
            "VIA"
        } else if plated {
            "PLATED"
        } else {
            "NON_PLATED"
        };
        let process = if laser { "LASER" } else { "STANDARD" };
        let size = width as f64 / 1000.0;
        writeln!(result, "TOOLS {{\nNUM={}\nTYPE={kind}\nTYPE2={process}\nMIN_TOL=0\nMAX_TOL=0\nFINISH_SIZE={size:.3}\nDRILL_SIZE={size:.3}\n}}",
                 index + 1).unwrap();
    }
    result
}

fn net_data(
    job: &Job,
    references: &References,
    layers: &[Layer<'_>],
) -> Option<(String, [String; 2], String)> {
    let mut eda = String::from("HDR NODALAB\nUNITS=MM\n");
    writeln!(
        eda,
        "LYR {}",
        layers
            .iter()
            .map(|layer| layer.name)
            .collect::<Vec<_>>()
            .join(" ")
    )
    .unwrap();
    let mut components = ["UNITS=MM\n".to_owned(), "UNITS=MM\n".to_owned()];
    let mut cad = String::from("H optimize n staggered n\nUNITS=MM\n");
    let mut pin_links = vec![Vec::new(); job.nets.len()];
    let mut subnets = vec![Vec::new(); job.nets.len()];
    for (tag, &net) in &job.subnets {
        subnets.get_mut(net)?.push(tag);
    }
    let mut side_counts = [0, 0];
    let mut packages = String::new();
    for (index, item) in job.components.iter().enumerate() {
        let side = usize::from(item.back);
        let side_name = if item.back { "B" } else { "T" };
        let mirror = if item.back { "M" } else { "N" };
        let [x, y] = item.position;
        let (w, h) = (item.width, item.height);
        let angle = item.angle.rem_euclid(360.0);
        let side_index = side_counts[side];
        side_counts[side] += 1;
        let package = token(&item.package);
        writeln!(
            components[side],
            "# CMP {side_index}\nCMP {index} {x:.6} {y:.6} {angle:.6} {mirror} {} {package}",
            token(&item.reference)
        )
        .unwrap();
        if !item.value.is_empty() {
            writeln!(components[side], "PRP Value '{}'", token(&item.value)).unwrap();
        }
        writeln!(
            packages,
            "# PKG {index}\nPKG {package} 0 {:.6} {:.6} {:.6} {:.6}\nRC {:.6} {:.6} {w:.6} {h:.6}",
            -w / 2.0,
            -h / 2.0,
            w / 2.0,
            h / 2.0,
            -w / 2.0,
            -h / 2.0
        )
        .unwrap();
        for (pin_id, pin) in item.pins.iter().enumerate() {
            let tag = format!("p:{index}:{pin_id}");
            let [px, py] = pin.absolute;
            let [lx, ly] = pin.local;
            let (w, h) = (pin.width, pin.height);
            let number = token(&pin.number);
            let kind = if pin.drill > 0.0 { "T" } else { "S" };
            let attach = if pin.drill > 0.0 { "T" } else { "S" };
            let net_pins = pin_links.get_mut(pin.net)?;
            let subnet = net_pins.len();
            net_pins.push((format!("SNT TOP {side_name} {side_index} {pin_id}"), tag));
            writeln!(
                components[side],
                "TOP {pin_id} {px:.6} {py:.6} {angle:.6} {mirror} {} {subnet} {number}",
                pin.net
            )
            .unwrap();
            writeln!(
                packages,
                "PIN {number} {kind} {lx:.6} {ly:.6} 0 {} {attach}",
                if pin.plated { "E" } else { "N" }
            )
            .unwrap();
            if pin.shape == "circle" && (w - h).abs() < 1e-8 {
                writeln!(packages, "CR {lx:.6} {ly:.6} {:.6}", w / 2.0).unwrap();
            } else {
                writeln!(
                    packages,
                    "RC {:.6} {:.6} {w:.6} {h:.6}",
                    lx - w / 2.0,
                    ly - h / 2.0
                )
                .unwrap();
            }
        }
    }
    let write_fids = |out: &mut String, tag: &str| {
        if let Some(ids) = references.get(tag) {
            for &(kind, layer, feature) in ids {
                writeln!(out, "FID {kind} {layer} {feature}").unwrap();
            }
        }
    };
    for (net, name) in job.nets.iter().enumerate() {
        let name = if net == 0 {
            "$NONE$".to_owned()
        } else {
            token(name)
        };
        writeln!(eda, "# NET {net}\nNET {name}").unwrap();
        writeln!(cad, "${net} {name}").unwrap();
        for (title, tag) in &pin_links[net] {
            writeln!(eda, "{title}").unwrap();
            write_fids(&mut eda, tag);
        }
        for tag in &subnets[net] {
            let header = if tag.starts_with("v:") {
                "SNT VIA"
            } else if tag.starts_with("z:") {
                "SNT PLN S E 0"
            } else {
                "SNT TRC"
            };
            writeln!(eda, "{header}").unwrap();
            write_fids(&mut eda, tag);
        }
    }
    for item in &job.components {
        for pin in &item.pins {
            let [x, y] = pin.absolute;
            if !pin.plated {
                writeln!(cad, "-1 {:.6} {x:.6} {y:.6} B e e", pin.drill / 2.0).unwrap();
            } else {
                let radius = if pin.drill > 0.0 {
                    pin.drill / 2.0
                } else {
                    0.002
                };
                writeln!(
                    cad,
                    "{} {radius:.6} {x:.6} {y:.6} {} e e",
                    pin.net, pin.side
                )
                .unwrap();
            }
        }
    }
    eda.push_str(&packages);
    Some((eda, components, cad))
}

pub fn odb_json(input: &[u8]) -> Option<String> {
    let job: Job = serde_json::from_slice(input).ok()?;
    let [w, h] = job.size;
    if w <= 0.0 || h <= 0.0 || job.nets.is_empty() {
        return None;
    }
    let mut files = BTreeMap::new();
    files.insert("nodalab/misc/info".to_owned(),
        "PRODUCT_MODEL_NAME=nodalab\nJOB_NAME=nodalab\nUNITS=MM\nODB_VERSION_MAJOR=8\nODB_VERSION_MINOR=1\nODB_SOURCE=NODALAB\n".to_owned());
    files.insert(
        format!("{PREFIX}/stephdr"),
        "UNITS=MM\nX_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n".to_owned(),
    );
    let mut profile = String::from("UNITS=MM\nF 1\n");
    surface(
        &[vec![[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]]],
        &mut profile,
    )?;
    files.insert(format!("{PREFIX}/profile"), profile);
    let mut matrix = String::from("STEP {\nCOL=1\nNAME=PCB\n}\n");
    let thickness = crate::pcb_stack::validate(&job.stack)?;
    let stack_names: Vec<_> = (0..job.stack.len())
        .map(|index| match index {
            0 => "top".to_owned(),
            last if last == job.stack.len() - 1 => "bottom".to_owned(),
            _ if job.stack.len() == 3 => "dielectric".to_owned(),
            i if i % 2 == 0 => format!("inner{}", i / 2),
            i => format!("dielectric{}", i / 2 + 1),
        })
        .collect();
    let physical: Vec<Layer<'_>> = stack_names
        .iter()
        .enumerate()
        .map(|(index, name)| Layer {
            name,
            kind: if index % 2 == 0 {
                "SIGNAL"
            } else {
                "DIELECTRIC"
            },
        })
        .collect();
    let layers: Vec<_> = LAYERS[..4]
        .iter()
        .chain(&physical)
        .chain(&LAYERS[7..])
        .copied()
        .chain(job.drill_spans.keys().map(|name| Layer {
            name,
            kind: "DRILL",
        }))
        .collect();
    files.insert(
        "nodalab/matrix/stackup.xml".to_owned(),
        stackup_xml(&job.stack, &physical, thickness),
    );
    let mut references = BTreeMap::new();
    for (index, layer) in layers.iter().enumerate() {
        let start = if layer.kind == "DRILL" {
            let last_copper = job.stack.len().div_ceil(2);
            let [first, last] = job
                .drill_spans
                .get(layer.name)
                .copied()
                .unwrap_or([1, last_copper]);
            let laser = job.laser_drill_layers.contains(layer.name);
            let prefix = if laser { "laser" } else { "drill" };
            let entry = job.laser_entries.get(layer.name).copied();
            if first < 1 || first >= last || last > last_copper {
                return None;
            }
            let mut expected = format!("{prefix}_l{first}_l{last}");
            if let Some(entry) = entry {
                if !laser || ![first, last].contains(&entry) {
                    return None;
                }
                write!(expected, "_e{entry}").unwrap();
            }
            if job.drill_spans.contains_key(layer.name) && layer.name != expected {
                return None;
            }
            let (start, end) = if entry == Some(last) {
                (last, first)
            } else {
                (first, last)
            };
            let first = &stack_names[2 * (start - 1)];
            let last = &stack_names[2 * (end - 1)];
            format!(
                "START_NAME={}\nEND_NAME={}\n",
                first.to_ascii_uppercase(),
                last.to_ascii_uppercase()
            )
        } else {
            String::new()
        };
        writeln!(
            matrix,
            "LAYER {{\nROW={}\nCONTEXT=BOARD\nTYPE={}\nNAME={}\nPOLARITY=POSITIVE\n{start}}}",
            index + 1,
            layer.kind,
            layer.name.to_ascii_uppercase()
        )
        .unwrap();
        let features = job
            .layers
            .get(layer.name)
            .map(Vec::as_slice)
            .unwrap_or_default();
        let root = format!("{PREFIX}/layers/{}", layer.name);
        files.insert(
            format!("{root}/features"),
            feature_file(features, index, &mut references)?,
        );
        if layer.kind == "DRILL" {
            files.insert(
                format!("{root}/tools"),
                drill_tools(
                    features,
                    layer.name != "non_plated",
                    job.laser_drill_layers.contains(layer.name),
                ),
            );
        }
    }
    let (eda, [front, back], cad) = net_data(&job, &references, &layers)?;
    files.insert("nodalab/matrix/matrix".to_owned(), matrix);
    files.insert(format!("{PREFIX}/eda/data"), eda);
    files.insert(format!("{PREFIX}/netlists/cadnet/netlist"), cad);
    files.insert(format!("{PREFIX}/layers/comp_+_top/components"), front);
    files.insert(format!("{PREFIX}/layers/comp_+_bot/components"), back);
    files.insert("nodalab/symbols/".to_owned(), String::new());
    serde_json::to_string(&files).ok()
}

fn stackup_xml(
    stack: &[crate::pcb_stack::StackLayer],
    layers: &[Layer<'_>],
    thickness: f64,
) -> String {
    let mut xml = String::from(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<StackupFile Version="8.1" DefaultUnits="MM">
<EdaData CompanyName="NODALAB">
<Specs><Spec SpecName="BoardMaterials">"#,
    );
    for (index, item) in stack.iter().enumerate() {
        write!(xml, r#"<Material MaterialName="M{index}">"#).unwrap();
        if let Some(er) = item.relative_permittivity {
            write!(xml, r#"<Dielectric DielectricType="UNDEFINED"><Properties PropertyName="Nominal"><Property DielectricConstant_Dk="{er}"/></Properties></Dielectric>"#).unwrap();
        }
        writeln!(
            xml,
            r#"<Default_Thickness Thickness="{:.9}" Units="MM"/></Material>"#,
            item.thickness
        )
        .unwrap();
    }
    writeln!(
        xml,
        r#"</Spec></Specs>
<Stackup StackupName="PCB" StackupThickness="{thickness:.9}" Units="MM">
<Group GroupName="PCB" GroupThickness="{thickness:.9}" Units="MM">"#
    )
    .unwrap();
    for (index, (layer, item)) in layers.iter().zip(stack).enumerate() {
        let material = item
            .material
            .replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;")
            .replace('"', "&quot;");
        writeln!(
            xml,
            r#"<Layer LayerName="{}" LayerType="{}" Description="{material}">
<SpecRef MaterialSpecName="BoardMaterials"><Material MaterialName="M{index}"/></SpecRef></Layer>"#,
            layer.name.to_ascii_uppercase(),
            layer.kind
        )
        .unwrap();
    }
    xml.push_str("</Group></Stackup></EdaData></StackupFile>\n");
    xml
}
