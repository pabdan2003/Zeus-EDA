use crate::spice_expression::{Error, Parameters};
use crate::spice_library::{Line, read_deck};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::{ptr, slice};

type Assignments = Vec<(String, String)>;

struct Definition {
    ports: Vec<String>,
    defaults: Assignments,
    body: Vec<Line>,
}

// Keep grouped expressions as single fields, including whitespace inside them.
fn fields(text: &str) -> Vec<&str> {
    let mut groups = Vec::new();
    let mut start = None;
    let mut depth = 0usize;
    let mut quoted = false;
    for (i, ch) in text.char_indices() {
        if ch.is_whitespace() && depth == 0 && !quoted {
            if let Some(begin) = start.take() {
                groups.push(&text[begin..i]);
            }
            continue;
        }
        start.get_or_insert(i);
        match ch {
            '\'' => quoted = !quoted,
            '{' | '(' if !quoted => depth += 1,
            '}' | ')' if !quoted => depth = depth.saturating_sub(1),
            _ => {}
        }
    }
    if let Some(begin) = start {
        groups.push(&text[begin..]);
    }
    groups
}

fn assignment_at(text: &str) -> Option<(&str, &str)> {
    let mut chars = text.char_indices();
    let (_, first) = chars.next()?;
    if !(first.is_ascii_alphabetic() || first == '_') {
        return None;
    }
    let end = chars
        .find(|&(_, c)| !(c.is_ascii_alphanumeric() || c == '_'))
        .map_or(text.len(), |(i, _)| i);
    let tail = text[end..].trim_start().strip_prefix('=')?;
    Some((&text[..end], tail.trim_start()))
}

fn split_assignments(text: &str, commas: bool) -> Result<(&str, Assignments), &'static str> {
    let mut starts = Vec::new();
    let mut depth = 0usize;
    let mut quoted = false;
    let mut boundary = true;
    for (i, c) in text.char_indices() {
        if boundary && depth == 0 && !quoted {
            if let Some((key, expr)) = assignment_at(&text[i..]) {
                starts.push((i, key, text.len() - expr.len()));
            }
        }
        match c {
            '\'' => quoted = !quoted,
            '(' | '{' if !quoted => depth += 1,
            ')' | '}' if !quoted => depth = depth.checked_sub(1).ok_or("unmatched delimiter")?,
            _ => {}
        }
        boundary = c.is_whitespace() || (commas && c == ',');
    }
    if quoted || depth > 0 {
        return Err("unclosed expression");
    }
    let prefix = text[..starts.first().map_or(text.len(), |first| first.0)].trim();
    let mut assignments = Vec::new();
    let mut names = HashSet::new();
    for (index, &(_, key, start)) in starts.iter().enumerate() {
        let end = starts.get(index + 1).map_or(text.len(), |next| next.0);
        let expr = text.get(start..end).ok_or("missing expression")?;
        let expr = expr.trim_end_matches(|ch: char| ch.is_whitespace() || (commas && ch == ','));
        if expr.is_empty() {
            return Err("missing expression");
        }
        let key = key.to_ascii_lowercase();
        if !names.insert(key.clone()) {
            return Err("duplicate parameter assignment");
        }
        assignments.push((key, expr.to_string()));
    }
    Ok((prefix, assignments))
}

fn declarations(text: &str) -> Result<Assignments, &'static str> {
    let (prefix, assignments) = split_assignments(text, false)?;
    if !prefix.is_empty() || assignments.is_empty() {
        return Err("expected parameter assignments");
    }
    Ok(assignments)
}

fn header(text: &str) -> Result<(Vec<&str>, Assignments), &'static str> {
    let (head, params) = split_assignments(text, false)?;
    let mut words: Vec<_> = head.split_whitespace().collect();
    if words
        .last()
        .is_some_and(|p| p.eq_ignore_ascii_case("params:"))
    {
        words.pop();
    }
    if words.is_empty() {
        return Err("missing subcircuit name");
    }
    Ok((words, params))
}

fn head_body(line: &str) -> (&str, &str) {
    line.split_once(char::is_whitespace)
        .map_or((line, ""), |(head, body)| (head, body.trim()))
}

fn numeric(parameters: &mut Parameters, scope: usize, expression: &str) -> Result<String, String> {
    parameters
        .value(expression, scope)
        .map(|value| format!("{value:e}"))
        .map_err(|error| {
            let reason = match error {
                Error::Syntax => "invalid expression",
                Error::Unknown => "undefined parameter",
                Error::Depth => "cyclic or deeply nested expression",
                Error::NonFinite => "non-finite result",
            };
            format!("{reason}: {expression}")
        })
}

fn normalize_model(
    body: &str,
    alias: &str,
    parameters: &mut Parameters,
    scope: usize,
) -> Result<Option<String>, String> {
    let (_, rest) = head_body(body);
    let end = rest
        .find(|ch: char| ch.is_whitespace() || ch == '(')
        .unwrap_or(rest.len());
    let kind = &rest[..end];
    let kind = kind.to_ascii_uppercase();
    let supported = match kind.as_str() {
        "D" => &["is", "n", "rs"][..],
        "NPN" | "PNP" => &[
            "is", "bf", "br", "nf", "nr", "vaf", "kf", "af", "level", "cje", "cjc", "vje", "vjc",
            "mje", "mjc", "fc", "tf",
        ][..],
        "NMOS" | "PMOS" => &[
            "vto", "kp", "lambda", "kf", "af", "tox", "level", "cgso", "cgdo", "cgbo", "cbd", "pb",
            "theta", "vmax", "u0", "mj", "fc",
        ][..],
        _ => return Ok(None),
    };
    let raw = rest[end..].trim();
    let content = if let Some(inner) = raw.strip_prefix('(') {
        inner.strip_suffix(')').ok_or("unclosed device model")?
    } else {
        raw
    };
    let (prefix, mut values) = split_assignments(content, true)?;
    if !prefix.is_empty() {
        return Err("invalid device model parameter list".into());
    }
    for (key, expr) in &mut values {
        if supported.contains(&key.as_str()) {
            *expr = numeric(parameters, scope, expr)?;
            let value: f64 = expr.parse().map_err(|_| "invalid device model value")?;
            match key.as_str() {
                "level"
                    if value != 1.0
                        && !(value == 3.0 && matches!(kind.as_str(), "NMOS" | "PMOS")) =>
                {
                    return Err(format!("unsupported {kind} model level {value}"));
                }
                "is" | "n" | "bf" | "br" | "nf" | "nr" | "kp" | "tox" | "vje" | "vjc" | "pb"
                | "u0"
                    if value <= 0.0 =>
                {
                    return Err(format!("{kind} parameter {key} must be positive"));
                }
                "rs" | "vaf" | "lambda" | "kf" | "af" | "cje" | "cjc" | "tf" | "cgso" | "cgdo"
                | "cgbo" | "cbd" | "theta" | "vmax"
                    if value < 0.0 =>
                {
                    return Err(format!("{kind} parameter {key} must be nonnegative"));
                }
                "mje" | "mjc" | "mj" if !(0.0..=1.0).contains(&value) => {
                    return Err(format!("{kind} parameter {key} must be between 0 and 1"));
                }
                "fc" if !(0.0..1.0).contains(&value) => {
                    return Err(format!(
                        "{kind} parameter fc must be at least 0 and below 1"
                    ));
                }
                _ => {}
            }
        }
    }
    let properties = values
        .iter()
        .map(|(key, expr)| format!("{key}={expr}"))
        .collect::<Vec<_>>()
        .join(" ");
    Ok(Some(format!(".model {alias} {kind}({properties})")))
}

struct Expander<'a> {
    definitions: &'a HashMap<String, Definition>,
    parameters: Parameters,
    prefix: String,
    remaining: usize,
}

impl Expander<'_> {
    fn expand(
        &mut self,
        call: &str,
        parent_scope: usize,
        ancestry: &mut Vec<String>,
        inherited_models: &HashMap<String, Option<(String, String)>>,
        expanded: &mut Vec<Line>,
    ) -> Result<(), String> {
        let (mut nodes, overrides) = header(call)?;
        let name = nodes
            .pop()
            .ok_or("missing subcircuit name")?
            .to_ascii_lowercase();
        if ancestry.contains(&name) || ancestry.len() >= 64 {
            return Err(format!("recursive or deeply nested subcircuit {name}"));
        }
        let definition = self
            .definitions
            .get(&name)
            .ok_or_else(|| format!("unknown subcircuit {name}"))?;
        let Some((instance, nodes)) = nodes.split_first() else {
            return Err("missing subcircuit name".into());
        };
        if nodes.len() != definition.ports.len() {
            return Err(format!(
                "{instance}: {name} needs {} node(s), got {}",
                definition.ports.len(),
                nodes.len()
            ));
        }
        let scope = self.parameters.push();
        ancestry.push(name);
        let result = self.expand_body(
            definition,
            nodes,
            overrides,
            scope,
            parent_scope,
            ancestry,
            inherited_models,
            expanded,
        );
        ancestry.pop();
        self.parameters.pop();
        result.map_err(|error| format!("{instance}: {error}"))
    }

    fn expand_body(
        &mut self,
        definition: &Definition,
        nodes: &[&str],
        overrides: Assignments,
        scope: usize,
        parent_scope: usize,
        ancestry: &mut Vec<String>,
        inherited_models: &HashMap<String, Option<(String, String)>>,
        expanded: &mut Vec<Line>,
    ) -> Result<(), String> {
        let name = ancestry.last().cloned().unwrap_or_default();
        let identifier = format!("{}{}_", self.prefix, self.remaining);
        self.remaining = self
            .remaining
            .checked_sub(definition.body.len() + 1)
            .ok_or("subcircuit expansion limit exceeded")?;
        for (key, expr) in &definition.defaults {
            self.parameters.define(scope, key, expr, scope);
        }
        let mut locals = HashSet::new();
        for (location, line) in &definition.body {
            let (head, body) = head_body(line);
            if head.eq_ignore_ascii_case(".param") {
                let assignments =
                    declarations(body).map_err(|error| format!("{location}: {error}"))?;
                for (key, expr) in assignments {
                    if !locals.insert(key.clone()) {
                        return Err(format!("{location}: duplicate local parameter {key}"));
                    }
                    self.parameters.define(scope, &key, &expr, scope);
                }
            }
        }
        for (key, expr) in overrides {
            if !definition
                .defaults
                .iter()
                .any(|(parameter, _)| parameter == &key)
            {
                return Err(format!(
                    "{name}: unknown parameter in subcircuit overrides: {key}"
                ));
            }
            self.parameters.define(scope, &key, &expr, parent_scope);
        }
        let mut models = inherited_models.clone();
        let mut local_models = HashSet::new();
        for (location, line) in &definition.body {
            let (head, body) = head_body(line);
            if !head.eq_ignore_ascii_case(".model") {
                continue;
            }
            let (label, _) = head_body(body);
            if label.is_empty() || !local_models.insert(label.to_ascii_lowercase()) {
                return Err(format!("{location}: missing or duplicate local model name"));
            }
            let alias = format!("{identifier}M_{}", local_models.len());
            let model = normalize_model(body, &alias, &mut self.parameters, scope)
                .map_err(|error| format!("{location}: {label}: {error}"))?;
            let model_kind = model.as_ref().map(|statement| {
                let kind = statement
                    .split_whitespace()
                    .nth(2)
                    .unwrap_or_default()
                    .split('(')
                    .next()
                    .unwrap_or_default();
                (alias, kind.to_string())
            });
            models.insert(label.to_ascii_lowercase(), model_kind);
            if let Some(model) = model {
                expanded.push((location.clone(), model));
            }
        }

        let mut names: HashMap<_, _> = definition
            .ports
            .iter()
            .cloned()
            .zip(nodes.iter().map(|&node| node.to_string()))
            .collect();
        let mut elements = HashSet::new();
        for (location, line) in &definition.body {
            let (head, body) = head_body(line);
            if head.eq_ignore_ascii_case(".model") || head.eq_ignore_ascii_case(".param") {
                continue;
            }
            let kind = head.as_bytes()[0].to_ascii_uppercase();
            if !elements.insert(head.to_ascii_lowercase()) {
                return Err(format!("{location}: duplicate element {head}"));
            }
            let mut scoped_node = |token: &str| {
                if token == "0" {
                    return token.to_string();
                }
                let index = names.len();
                names
                    .entry(token.to_ascii_lowercase())
                    .or_insert_with(|| format!("{identifier}{index}"))
                    .clone()
            };
            if kind == b'X' {
                let (mut fields, overrides) =
                    header(body).map_err(|error| format!("{location}: {error}"))?;
                let target = fields
                    .pop()
                    .ok_or_else(|| format!("{location}: missing subcircuit name"))?;
                let nodes = fields
                    .into_iter()
                    .map(scoped_node)
                    .collect::<Vec<_>>()
                    .join(" ");
                let arguments = overrides
                    .iter()
                    .map(|(key, expr)| format!("{key}={expr}"))
                    .collect::<Vec<_>>()
                    .join(" ");
                let call = format!("{head} {nodes} {target} {arguments}");
                self.expand(&call, scope, ancestry, &models, expanded)
                    .map_err(|error| format!("{location}: {error}"))?;
                continue;
            }

            if !b"RCLVIDQM".contains(&kind) {
                return Err(format!("{location}: unsupported statement {head}"));
            }
            if matches!(kind, b'Q' | b'M') {
                let (terminals, properties) = split_assignments(body, false)
                    .map_err(|error| format!("{location}: {head}: {error}"))?;
                let mut terminals: Vec<_> = terminals.split_whitespace().collect();
                let model = terminals
                    .pop()
                    .ok_or_else(|| format!("{location}: {head}: missing model"))?;
                if !(kind == b'Q' && terminals.len() == 3 || kind == b'M' && terminals.len() == 4) {
                    return Err(format!(
                        "{location}: {head}: expected three BJT or four MOSFET terminals"
                    ));
                }
                let terminals = terminals
                    .into_iter()
                    .map(scoped_node)
                    .collect::<Vec<_>>()
                    .join(" ");
                let alias = match models.get(&model.to_ascii_lowercase()) {
                    Some(Some((alias, family)))
                        if (kind == b'Q' && matches!(family.as_str(), "NPN" | "PNP"))
                            || (kind == b'M' && matches!(family.as_str(), "NMOS" | "PMOS")) =>
                    {
                        alias.as_str()
                    }
                    Some(_) => {
                        return Err(format!("{location}: unsupported local model type: {model}"));
                    }
                    None => model,
                };
                let properties = properties
                    .into_iter()
                    .map(|(key, expr)| {
                        numeric(&mut self.parameters, scope, &expr)
                            .map(|value| format!("{key}={value}"))
                    })
                    .collect::<Result<Vec<_>, _>>()
                    .map_err(|error| format!("{location}: {head}: {error}"))?;
                expanded.push((
                    location.clone(),
                    format!(
                        "{}{identifier}{head} {terminals} {alias} {}",
                        kind as char,
                        properties.join(" ")
                    )
                    .trim_end()
                    .to_string(),
                ));
                continue;
            }
            let tokens = fields(body);
            let [first, second, rest @ ..] = tokens.as_slice() else {
                return Err(format!("{location}: missing element terminals"));
            };
            let (first, second) = (scoped_node(first), scoped_node(second));
            let value = match (kind, rest) {
                (b'D', [model]) => match models.get(&model.to_ascii_lowercase()) {
                    Some(Some((alias, family))) if family == "D" => Ok(alias.clone()),
                    Some(_) => Err(format!("unsupported local model type: {model}")),
                    None => Ok(model.to_string()),
                },
                (b'V', [ac, amplitude, phase @ ..])
                    if ac.eq_ignore_ascii_case("ac") && phase.len() <= 1 =>
                {
                    ac_value(&mut self.parameters, scope, amplitude, phase)
                }
                (b'V', [dc, bias, ac, amplitude, phase @ ..])
                    if dc.eq_ignore_ascii_case("dc")
                        && ac.eq_ignore_ascii_case("ac")
                        && phase.len() <= 1 =>
                {
                    numeric(&mut self.parameters, scope, bias).and_then(|bias| {
                        ac_value(&mut self.parameters, scope, amplitude, phase)
                            .map(|ac| format!("DC {bias} {ac}"))
                    })
                }
                (b'V' | b'I', [dc, expr]) if dc.eq_ignore_ascii_case("dc") => {
                    numeric(&mut self.parameters, scope, expr)
                }
                (b'R' | b'C' | b'L' | b'V' | b'I', [expr]) => {
                    numeric(&mut self.parameters, scope, expr)
                }
                _ => Err("unsupported element syntax or missing value".into()),
            }
            .map_err(|error| format!("{location}: {head}: {error}"))?;
            expanded.push((
                location.clone(),
                format!(
                    "{}{identifier}{head} {first} {second} {value}",
                    kind as char
                ),
            ));
        }
        Ok(())
    }
}

fn ac_value(
    parameters: &mut Parameters,
    scope: usize,
    amplitude: &str,
    phase: &[&str],
) -> Result<String, String> {
    let amplitude = numeric(parameters, scope, amplitude)?;
    let phase = numeric(parameters, scope, phase.first().copied().unwrap_or("0"))?;
    Ok(format!("AC {amplitude} {phase}"))
}

fn expand(lines: Vec<Line>, warnings: &mut Vec<String>) -> (Vec<Line>, Assignments) {
    let mut definitions = HashMap::new();
    let mut nested_declarations = 0;
    let mut defined_names = HashSet::new();
    let mut open: Option<(String, String, Option<Definition>)> = None;
    let mut deck = Vec::new();
    let existing: HashSet<_> = lines
        .iter()
        .flat_map(|(_, line)| line.split_whitespace().map(str::to_ascii_uppercase))
        .collect();
    let mut prefix = "NODALAB_X_".to_string();
    while existing.iter().any(|word| {
        word.starts_with(&prefix) || word.get(1..).is_some_and(|tail| tail.starts_with(&prefix))
    }) {
        prefix.push('_');
    }
    for (location, line) in lines {
        let (head, body) = head_body(&line);
        match head.to_ascii_lowercase().as_str() {
            ".subckt" => {
                if let Some((_, _, definition)) = open.as_mut() {
                    *definition = None;
                    nested_declarations += 1;
                    warnings.push(format!(
                        "{location}: nested .SUBCKT declarations are unsupported"
                    ));
                    continue;
                }
                let definition = header(body).and_then(|(words, defaults)| {
                    let (name, ports) = words.split_first().ok_or("missing subcircuit name")?;
                    let ports: Vec<_> =
                        ports.iter().map(|port| port.to_ascii_lowercase()).collect();
                    if ports.iter().any(|port| port == "0")
                        || ports.iter().collect::<HashSet<_>>().len() != ports.len()
                    {
                        return Err("invalid or repeated subcircuit ports");
                    }
                    Ok((
                        name.to_ascii_lowercase(),
                        Definition {
                            ports,
                            defaults,
                            body: Vec::new(),
                        },
                    ))
                });
                open = Some(match definition {
                    Ok((name, definition)) => (location, name, Some(definition)),
                    Err(error) => {
                        warnings.push(format!("{location}: {error}"));
                        (location, String::new(), None)
                    }
                });
            }
            ".ends" => {
                if nested_declarations > 0 {
                    nested_declarations -= 1;
                    continue;
                }
                match open.take() {
                    Some((_, name, Some(definition)))
                        if body.is_empty() || body.eq_ignore_ascii_case(&name) =>
                    {
                        if defined_names.insert(name.clone()) {
                            definitions.insert(name, definition);
                        } else {
                            warnings.push(format!("{location}: duplicate subcircuit {name}"));
                            definitions.remove(&name);
                        }
                    }
                    Some((_, _, None)) => {}
                    _ => warnings.push(format!("{location}: unmatched .ENDS")),
                }
            }
            _ => match open.as_mut() {
                Some((_, _, Some(definition))) => definition.body.push((location, line)),
                Some((_, _, None)) => {}
                None => deck.push((location, line)),
            },
        }
    }
    if let Some((location, name, _)) = open {
        warnings.push(format!("{location}: missing .ENDS for {name}"));
    }

    let mut expander = Expander {
        definitions: &definitions,
        parameters: Parameters::new(),
        prefix,
        remaining: 100_000,
    };
    let mut parameters = Vec::new();
    for (location, line) in &deck {
        let (head, body) = head_body(line);
        if head.eq_ignore_ascii_case(".param") {
            match declarations(body) {
                Ok(assignments) => {
                    for (key, expr) in &assignments {
                        expander.parameters.define(0, key, expr, 0);
                    }
                    parameters.extend(assignments);
                }
                Err(error) => {
                    warnings.push(format!("{location}: invalid .PARAM declaration: {error}"))
                }
            }
        }
    }
    let mut output = Vec::new();
    let mut instances = HashSet::new();
    let models = HashMap::new();
    for (location, line) in deck {
        if line.starts_with(['X', 'x']) && line.split_whitespace().count() > 1 {
            let (head, _) = head_body(&line);
            let mut expanded = Vec::new();
            if !instances.insert(head.to_ascii_lowercase()) {
                warnings.push(format!("{location}: duplicate instance {head}"));
                continue;
            }
            match expander.expand(&line, 0, &mut Vec::new(), &models, &mut expanded) {
                Ok(()) => output.extend(expanded),
                Err(reason) => warnings.push(format!("{location}: {reason}")),
            }
        } else {
            let (head, body) = head_body(&line);
            let (label, model) = head_body(body);
            let kind = model
                .split([' ', '\t', '('])
                .next()
                .unwrap_or_default()
                .to_ascii_uppercase();
            if head.eq_ignore_ascii_case(".model")
                && matches!(kind.as_str(), "NPN" | "PNP" | "NMOS" | "PMOS")
            {
                match normalize_model(body, label, &mut expander.parameters, 0) {
                    Ok(Some(model)) => output.push((location, model)),
                    Ok(None) => {}
                    Err(error) => warnings.push(format!("{location}: {label}: {error}")),
                }
            } else {
                output.push((location, line));
            }
        }
    }
    (output, parameters)
}

#[derive(Deserialize)]
struct Import {
    text: String,
    source: Option<PathBuf>,
}

#[derive(Serialize)]
struct Imported {
    lines: Vec<Line>,
    warnings: Vec<String>,
    parameters: Assignments,
    error: Option<String>,
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_spice_import_v1(
    input: *const u8,
    size: usize,
    output_size: *mut usize,
) -> *mut u8 {
    if input.is_null() || output_size.is_null() || size > isize::MAX as usize {
        return ptr::null_mut();
    }
    let Ok(Import { text, source }) =
        serde_json::from_slice(unsafe { slice::from_raw_parts(input, size) })
    else {
        return ptr::null_mut();
    };
    let mut warnings = Vec::new();
    let ((lines, parameters), error) = match read_deck(&text, source.as_deref(), &mut warnings) {
        Ok(lines) => (expand(lines, &mut warnings), None),
        Err(error) => ((Vec::new(), Vec::new()), Some(error)),
    };
    let Ok(result) = serde_json::to_vec(&Imported {
        lines,
        warnings,
        parameters,
        error,
    }) else {
        return ptr::null_mut();
    };
    unsafe { *output_size = result.len() };
    Box::into_raw(result.into_boxed_slice()).cast()
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_spice_import_free_v1(output: *mut u8, size: usize) {
    if !output.is_null() {
        drop(unsafe { Box::from_raw(ptr::slice_from_raw_parts_mut(output, size)) });
    }
}
