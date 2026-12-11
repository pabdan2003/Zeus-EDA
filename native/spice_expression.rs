use std::collections::HashMap;
use std::slice;
use std::str;

const MAX_DEPTH: usize = 64;

pub struct Parameters {
    scopes: Vec<Scope>,
}

#[derive(Default)]
struct Scope {
    definitions: HashMap<String, (String, usize)>,
    values: HashMap<String, f64>,
}

#[derive(Clone, Copy)]
pub(crate) enum Error {
    Syntax = 1,
    Unknown = 2,
    Depth = 3,
    NonFinite = 4,
}

struct Parser<'a> {
    input: &'a str,
    cursor: usize,
    parameters: &'a mut Parameters,
    scope: usize,
}

impl Parameters {
    pub(crate) fn new() -> Self {
        Self {
            scopes: vec![Scope::default()],
        }
    }

    pub(crate) fn push(&mut self) -> usize {
        self.scopes.push(Scope::default());
        self.scopes.len() - 1
    }

    pub(crate) fn pop(&mut self) {
        self.scopes.pop();
    }

    pub(crate) fn define(
        &mut self,
        scope: usize,
        name: &str,
        expression: &str,
        evaluation_scope: usize,
    ) {
        self.scopes[scope].definitions.insert(
            name.to_ascii_lowercase(),
            (
                expression.trim().trim_matches('\'').to_string(),
                evaluation_scope,
            ),
        );
        self.scopes[scope].values.clear();
    }

    pub(crate) fn value(&mut self, input: &str, scope: usize) -> Result<f64, Error> {
        self.evaluate(input.trim().trim_matches('\''), scope, 0)
    }

    fn evaluate(&mut self, input: &str, scope: usize, depth: usize) -> Result<f64, Error> {
        let mut parser = Parser {
            input,
            cursor: 0,
            parameters: self,
            scope,
        };
        let result = parser.expression(0, depth)?;
        if parser.peek().is_some() {
            return Err(Error::Syntax);
        }
        result.is_finite().then_some(result).ok_or(Error::NonFinite)
    }

    fn resolve(&mut self, name: &str, scope: usize, depth: usize) -> Result<f64, Error> {
        let key = name.to_ascii_lowercase();
        let owner = (0..=scope)
            .rev()
            .find(|&index| self.scopes[index].definitions.contains_key(&key))
            .ok_or(Error::Unknown)?;
        if let Some(&value) = self.scopes[owner].values.get(&key) {
            return Ok(value);
        }
        let (definition, evaluation_scope) = self.scopes[owner].definitions[&key].clone();
        let value = self.evaluate(&definition, evaluation_scope, depth)?;
        self.scopes[owner].values.insert(key, value);
        Ok(value)
    }
}

impl Parser<'_> {
    fn peek(&mut self) -> Option<u8> {
        let bytes = self.input.as_bytes();
        while bytes.get(self.cursor).is_some_and(u8::is_ascii_whitespace) {
            self.cursor += 1;
        }
        bytes.get(self.cursor).copied()
    }

    fn expression(&mut self, min_power: u8, depth: usize) -> Result<f64, Error> {
        if depth >= MAX_DEPTH {
            return Err(Error::Depth);
        }
        let mut left = match self.peek().ok_or(Error::Syntax)? {
            opening @ (b'(' | b'{') => {
                self.cursor += 1;
                let value = self.expression(0, depth + 1)?;
                let closing = if opening == b'(' { b')' } else { b'}' };
                if self.peek() != Some(closing) {
                    return Err(Error::Syntax);
                }
                self.cursor += 1;
                value
            }
            sign @ (b'+' | b'-') => {
                self.cursor += 1;
                let value = self.expression(5, depth + 1)?;
                if sign == b'-' { -value } else { value }
            }
            token if token.is_ascii_digit() || token == b'.' => self.number()?,
            token if token.is_ascii_alphabetic() || token == b'_' => {
                let start = self.cursor;
                while self
                    .input
                    .as_bytes()
                    .get(self.cursor)
                    .is_some_and(|token| token.is_ascii_alphanumeric() || *token == b'_')
                {
                    self.cursor += 1;
                }
                self.parameters
                    .resolve(&self.input[start..self.cursor], self.scope, depth + 1)?
            }
            _ => return Err(Error::Syntax),
        };

        while let Some(operator) = self.peek() {
            let double_star =
                self.input.as_bytes().get(self.cursor..self.cursor + 2) == Some(b"**");
            let (precedence, right_power) = match operator {
                b'+' | b'-' => (1, 2),
                b'*' if double_star => (5, 5),
                b'*' | b'/' => (3, 4),
                b'^' => (5, 5),
                _ => break,
            };
            if precedence < min_power {
                break;
            }
            self.cursor += 1 + usize::from(double_star);
            let right = self.expression(right_power, depth + 1)?;
            left = match operator {
                b'+' => left + right,
                b'-' => left - right,
                b'*' if !double_star => left * right,
                b'/' => left / right,
                _ => left.powf(right),
            };
            if !left.is_finite() {
                return Err(Error::NonFinite);
            }
        }
        Ok(left)
    }

    fn number(&mut self) -> Result<f64, Error> {
        let start = self.cursor;
        let bytes = self.input.as_bytes();
        while bytes.get(self.cursor).is_some_and(u8::is_ascii_digit) {
            self.cursor += 1;
        }
        if bytes.get(self.cursor) == Some(&b'.') {
            self.cursor += 1;
            while bytes.get(self.cursor).is_some_and(u8::is_ascii_digit) {
                self.cursor += 1;
            }
        }
        if matches!(bytes.get(self.cursor), Some(b'e' | b'E')) {
            let mut end = self.cursor + 1;
            if matches!(bytes.get(end), Some(b'+' | b'-')) {
                end += 1;
            }
            if bytes.get(end).is_some_and(u8::is_ascii_digit) {
                while bytes.get(end).is_some_and(u8::is_ascii_digit) {
                    end += 1;
                }
                self.cursor = end;
            }
        }
        let number: f64 = self.input[start..self.cursor]
            .parse()
            .map_err(|_| Error::Syntax)?;
        let suffix = self.cursor;
        while bytes.get(self.cursor).is_some_and(u8::is_ascii_alphabetic) {
            self.cursor += 1;
        }
        let suffix = self.input[suffix..self.cursor].to_ascii_lowercase();
        let scale = match suffix.as_str() {
            value if value.starts_with("meg") => 1e6,
            value if value.starts_with("mil") => 25.4e-6,
            _ => match suffix.as_bytes().first() {
                Some(b't') => 1e12,
                Some(b'g') => 1e9,
                Some(b'k') => 1e3,
                Some(b'm') => 1e-3,
                Some(b'u') => 1e-6,
                Some(b'n') => 1e-9,
                Some(b'p') => 1e-12,
                Some(b'f') => 1e-15,
                _ => 1.0,
            },
        };
        (number * scale)
            .is_finite()
            .then_some(number * scale)
            .ok_or(Error::NonFinite)
    }
}

unsafe fn utf8<'a>(ptr: *const u8, len: usize) -> Option<&'a str> {
    if ptr.is_null() || len > isize::MAX as usize {
        return None;
    }
    str::from_utf8(unsafe { slice::from_raw_parts(ptr, len) }).ok()
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_spice_params_new_v1() -> *mut Parameters {
    Box::into_raw(Box::new(Parameters::new()))
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_spice_params_define_v1(
    parameters: *mut Parameters,
    name: *const u8,
    name_len: usize,
    expression: *const u8,
    expression_len: usize,
) -> bool {
    let (Some(parameters), Some(name), Some(expression)) = (
        unsafe { parameters.as_mut() },
        unsafe { utf8(name, name_len) },
        unsafe { utf8(expression, expression_len) },
    ) else {
        return false;
    };
    parameters.define(0, name, expression, 0);
    true
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_spice_params_evaluate_v1(
    parameters: *mut Parameters,
    input: *const u8,
    len: usize,
    output: *mut f64,
) -> i32 {
    let (Some(parameters), Some(input), Some(output)) = (
        unsafe { parameters.as_mut() },
        unsafe { utf8(input, len) },
        unsafe { output.as_mut() },
    ) else {
        return Error::Syntax as i32;
    };
    match parameters.value(input, 0) {
        Ok(value) => {
            *output = value;
            0
        }
        Err(error) => error as i32,
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_spice_params_free_v1(parameters: *mut Parameters) {
    if !parameters.is_null() {
        drop(unsafe { Box::from_raw(parameters) });
    }
}

/// Evaluate the DC fields supported by the production diode model.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_spice_diode_model_v1(
    parameters: *mut Parameters,
    input: *const u8,
    len: usize,
    output: *mut f64,
) -> i32 {
    let (Some(parameters), Some(input)) =
        (unsafe { parameters.as_mut() }, unsafe { utf8(input, len) })
    else {
        return Error::Syntax as i32;
    };
    if output.is_null() {
        return Error::Syntax as i32;
    }
    let Ok(fields) = serde_json::from_str::<[String; 3]>(input) else {
        return Error::Syntax as i32;
    };
    let mut values = [0.0; 3];
    for (value, expression) in values.iter_mut().zip(fields) {
        match parameters.value(&expression, 0) {
            Ok(result) => *value = result,
            Err(error) => return error as i32,
        }
    }
    if values[0] <= 0.0 || values[1] <= 0.0 || values[2] < 0.0 {
        return 5;
    }
    unsafe { output.copy_from_nonoverlapping(values.as_ptr(), 3) };
    0
}
