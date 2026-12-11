use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};

pub type Line = (String, String);

const MAX_BYTES: usize = 32 * 1024 * 1024;
const MAX_DEPTH: usize = 32;

pub fn read_deck(
    text: &str,
    source: Option<&Path>,
    warnings: &mut Vec<String>,
) -> Result<Vec<Line>, String> {
    let mut reader = Reader {
        stack: Vec::new(),
        bytes_left: MAX_BYTES,
        warnings,
    };
    if text.len() > MAX_BYTES {
        return Err("SPICE input exceeds 32 MiB.".into());
    }
    reader.bytes_left -= text.len();
    if let Some(path) = source {
        reader.stack.push((
            fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf()),
            None,
        ));
    }
    let mut output = Vec::new();
    reader.expand(text, source, true, None, &mut output)?;
    Ok(output)
}

fn statement(line: &str) -> (&str, &str) {
    line.split_once(char::is_whitespace)
        .map_or((line, ""), |(head, body)| (head, body.trim()))
}

fn logical_lines(text: &str, source: Option<&Path>, warnings: &mut Vec<String>) -> Vec<Line> {
    let mut logical: Vec<Line> = Vec::new();
    let mut control = false;
    for (index, raw) in text.trim_start_matches('\u{feff}').lines().enumerate() {
        let mut quote = None;
        let end = raw.char_indices().find_map(|(i, ch)| match (quote, ch) {
            (Some(active), c) if active == c => {
                quote = None;
                None
            }
            (None, '\'' | '"') => {
                quote = Some(ch);
                None
            }
            (None, ';') => Some(i),
            _ => None,
        });
        let line = raw[..end.unwrap_or(raw.len())].trim();
        if line.is_empty() || line.starts_with('*') {
            continue;
        }
        let number = index + 1;
        let location = source.map_or_else(
            || format!("Line {number}"),
            |path| format!("{}:{number}", path.display()),
        );
        let keyword = statement(line).0.to_ascii_lowercase();
        match keyword.as_str() {
            ".control" => {
                control = true;
                continue;
            }
            ".endc" => {
                control = false;
                continue;
            }
            _ if control => continue,
            _ => {}
        }
        if let Some(continuation) = line.strip_prefix('+') {
            if let Some((_, previous)) = logical.last_mut() {
                previous.push(' ');
                previous.push_str(continuation.trim());
            } else {
                warnings.push(format!("{location}: unexpected continuation"));
            }
        } else {
            logical.push((location, line.to_string()));
        }
    }
    logical
}

fn arguments(mut text: &str) -> Result<Vec<&str>, &'static str> {
    let mut fields = Vec::new();
    while !text.is_empty() {
        let (word, rest) = if let Some(quote @ ('\'' | '"')) = text.chars().next() {
            let (word, rest) = text[1..].split_once(quote).ok_or("unclosed library path")?;
            if rest.starts_with(|ch: char| !ch.is_whitespace()) {
                return Err("expected a space after quoted library path");
            }
            (word, rest)
        } else {
            statement(text)
        };
        fields.push(word);
        text = rest.trim_start();
    }
    Ok(fields)
}

struct Reader<'a> {
    stack: Vec<(PathBuf, Option<String>)>,
    bytes_left: usize,
    warnings: &'a mut Vec<String>,
}

impl Reader<'_> {
    fn expand(
        &mut self,
        text: &str,
        path: Option<&Path>,
        root: bool,
        section: Option<&str>,
        output: &mut Vec<Line>,
    ) -> Result<(), String> {
        let lines = logical_lines(text, if root { None } else { path }, self.warnings);
        let mut active_section: Option<String> = None;
        let mut section_seen = false;
        let has_sections = section.is_some()
            || lines
                .iter()
                .any(|(_, line)| statement(line).0.eq_ignore_ascii_case(".endl"));
        for (location, line) in lines {
            let (head, body) = statement(&line);
            let keyword = head.to_ascii_lowercase();
            if has_sections && keyword == ".lib" {
                if active_section.is_none() {
                    if let [name] = arguments(body)
                        .map_err(|reason| format!("{location}: {reason}"))?
                        .as_slice()
                    {
                        let name = name.to_ascii_lowercase();
                        if Some(name.as_str()) == section {
                            if section_seen {
                                return Err(format!("{location}: duplicate .LIB section {name}"));
                            }
                            section_seen = true;
                        }
                        active_section = Some(name);
                        continue;
                    }
                }
            }
            if keyword == ".endl" {
                let name = active_section
                    .take()
                    .ok_or_else(|| format!("{location}: unmatched .ENDL"))?;
                if !body.is_empty() && !body.eq_ignore_ascii_case(&name) {
                    return Err(format!("{location}: .ENDL does not match .LIB {name}"));
                }
                continue;
            }
            if section.is_some() {
                if active_section.as_deref() != section {
                    continue;
                }
            } else if active_section.is_some() {
                continue;
            }
            match keyword.as_str() {
                ".end" => break,
                ".include" | ".inc" | ".lib" => {
                    let fields =
                        arguments(body).map_err(|reason| format!("{location}: {reason}"))?;
                    let (file, selection) = match (keyword.as_str(), fields.as_slice()) {
                        (_, [file]) if !file.is_empty() => (*file, None),
                        (".lib", [file, section]) if !file.is_empty() && !section.is_empty() => {
                            (*file, Some(section.to_ascii_lowercase()))
                        }
                        _ => return Err(format!("{location}: invalid {head} directive")),
                    };
                    self.load(path, file, selection, output)
                        .map_err(|reason| format!("{location}: {reason}"))?;
                }
                _ => output.push((location, line)),
            }
        }
        if let Some(name) = active_section {
            return Err(format!("missing .ENDL for section {name}"));
        }
        if let Some(section) = section.filter(|_| !section_seen) {
            return Err(format!("missing .LIB section {section}"));
        }
        Ok(())
    }

    fn load(
        &mut self,
        from: Option<&Path>,
        filename: &str,
        section: Option<String>,
        output: &mut Vec<Line>,
    ) -> Result<(), String> {
        let directory = from
            .and_then(Path::parent)
            .ok_or("library resolution requires a source file")?;
        let requested = directory.join(filename);
        let path = fs::canonicalize(&requested)
            .map_err(|error| format!("{}: {error}", requested.display()))?;
        let key = (path, section);
        if self.stack.contains(&key) {
            return Err(format!(
                "recursive SPICE library reference to {}",
                key.0.display()
            ));
        }
        if self.stack.len() >= MAX_DEPTH {
            return Err("SPICE library nesting exceeds 32 levels".into());
        }
        let metadata = fs::metadata(&key.0).map_err(|error| error.to_string())?;
        if !metadata.is_file() || metadata.len() > self.bytes_left as u64 {
            return Err(format!(
                "{}: expected a regular SPICE file within the 32 MiB import limit",
                key.0.display()
            ));
        }
        let file = File::open(&key.0).map_err(|error| format!("{}: {error}", key.0.display()))?;
        let mut bytes = Vec::new();
        file.take(self.bytes_left as u64 + 1)
            .read_to_end(&mut bytes)
            .map_err(|error| format!("{}: {error}", key.0.display()))?;
        self.bytes_left = self
            .bytes_left
            .checked_sub(bytes.len())
            .ok_or("SPICE library import exceeds 32 MiB")?;
        let text = String::from_utf8_lossy(&bytes);
        self.stack.push(key.clone());
        let result = self.expand(&text, Some(&key.0), false, key.1.as_deref(), output);
        self.stack.pop();
        result.map_err(|reason| format!("{}: {reason}", key.0.display()))
    }
}
