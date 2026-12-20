use std::collections::HashMap;
use std::env;
use std::fs;
use std::io::{self, BufRead, Write};
#[cfg(unix)]
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

mod map;
mod suggestions;
#[path = "../../scripts/unicode-experiment/src/width_subset.rs"]
mod unicode_width;

const MAX_INTEGER_SIGNIFICANT_DIGITS: usize = 34;
const MAX_FUNCTION_CALL_DEPTH: usize = 256;
type DisplaySegments<'a> = dyn Fn(&str) -> Result<Vec<(usize, usize, u8)>, String> + 'a;

#[derive(Debug, PartialEq, Eq)]
enum Value {
    Integer(String),
    Variable(String),
}

#[derive(Debug, PartialEq, Eq)]
enum Expression {
    Value(Value),
    Add(Value, Value),
}

#[derive(Debug, PartialEq, Eq)]
enum Instruction {
    Assign(String, Expression),
    CallAssign(String, String, Vec<Expression>),
    ChirpText(String),
    ChirpValue(Value),
}

#[derive(Debug)]
enum Condition {
    Literal(bool),
    Compare(Value, Comparison, Value),
}

#[derive(Debug)]
enum Comparison {
    Less,
    LessEqual,
    Greater,
    GreaterEqual,
    Equal,
    NotEqual,
}

#[derive(Debug)]
enum CompileError {
    Source(String),
    Map(map::MapError),
}

#[derive(Debug)]
enum ConditionError {
    Syntax,
    IntegerTooLarge,
}

fn parse_condition(input: &str) -> Result<Condition, ConditionError> {
    let input = input.trim_matches(' ');
    match input {
        "true" => return Ok(Condition::Literal(true)),
        "false" => return Ok(Condition::Literal(false)),
        _ => {}
    }
    let operator_pos = input
        .find(['<', '>', '=', '!'])
        .ok_or(ConditionError::Syntax)?;
    let (left, tail) = input.split_at(operator_pos);
    let (operator, length) = if tail.starts_with("<=") {
        (Comparison::LessEqual, 2)
    } else if tail.starts_with(">=") {
        (Comparison::GreaterEqual, 2)
    } else if tail.starts_with("==") {
        (Comparison::Equal, 2)
    } else if tail.starts_with("!=") {
        (Comparison::NotEqual, 2)
    } else if tail.starts_with('<') {
        (Comparison::Less, 1)
    } else if tail.starts_with('>') {
        (Comparison::Greater, 1)
    } else {
        return Err(ConditionError::Syntax);
    };
    let left = left.trim_matches(' ');
    let right = tail[length..].trim_matches(' ');
    let is_value = |value: &str| {
        (!value.is_empty() && value.bytes().all(|byte| byte.is_ascii_digit()))
            || is_identifier(value)
    };
    if !is_value(left) || !is_value(right) {
        return Err(ConditionError::Syntax);
    }
    Ok(Condition::Compare(
        parse_value(left).map_err(|_| ConditionError::IntegerTooLarge)?,
        operator,
        parse_value(right).map_err(|_| ConditionError::IntegerTooLarge)?,
    ))
}

#[cfg(test)]
fn compile_with_warnings(
    source: &str,
    warnings: &mut Vec<map::Warning>,
) -> Result<map::Program, CompileError> {
    compile_with_display_width(source, warnings, None)
}

fn normalize_source_text(source: &str) -> String {
    let source = source.strip_prefix('\u{feff}').unwrap_or(source);
    source.replace("\r\n", "\n")
}

#[cfg(test)]
fn compile_with_display_width(
    source: &str,
    warnings: &mut Vec<map::Warning>,
    display_segments: Option<&DisplaySegments<'_>>,
) -> Result<map::Program, CompileError> {
    compile_with_options(source, warnings, display_segments, false)
}

fn compile_with_options(
    source: &str,
    warnings: &mut Vec<map::Warning>,
    display_segments: Option<&DisplaySegments<'_>>,
    experimental_functions: bool,
) -> Result<map::Program, CompileError> {
    let source = normalize_source_text(source);
    let source = source.as_str();
    for ch in source.chars() {
        if ch.is_control() && ch != '\n' {
            return Err(CompileError::Source(format!(
                "unsupported control character U+{:04X}",
                ch as u32
            )));
        }
        if matches!(ch, '\u{2028}' | '\u{2029}' | '\u{feff}') {
            return Err(CompileError::Source(format!(
                "prohibited character U+{:04X}",
                ch as u32
            )));
        }
    }

    for (row, line) in source.split('\n').enumerate() {
        let trimmed = line.trim_start_matches(' ');
        let keyword = trimmed.split(' ').next().unwrap_or("");
        if matches!(keyword, "weave" | "publish")
            || (keyword == "function" && !experimental_functions)
        {
            return Err(CompileError::Map(map::MapError::Connections(vec![
                map::Diagnostic {
                    row: row + 1,
                    column: line.len() - trimmed.len() + 1,
                    message: format!("{keyword} declarations are not supported by this CLI"),
                    hint: if keyword == "function" {
                        "User-defined functions require --experimental-functions; only the numeric subset is supported."
                            .into()
                    } else {
                        "Modules and user-defined functions are not implemented; use a single execution map."
                            .into()
                    },
                },
            ])));
        }
    }
    let mut lines = source.split('\n');
    let header = lines
        .next()
        .expect("split always returns at least one line");
    let invalid_header =
        || CompileError::Source("line 1: expected [☕ = integer] declaration".into());
    let amount = header
        .strip_prefix("[☕")
        .and_then(|s| s.trim_start_matches(' ').strip_prefix('='))
        .and_then(|s| s.strip_suffix(']'))
        .map(|s| s.trim_matches(' '))
        .ok_or_else(invalid_header)?;
    if amount.is_empty() || !amount.bytes().all(|c| c.is_ascii_digit()) {
        return Err(invalid_header());
    }
    let significant = amount.trim_start_matches('0');
    if significant.len() > 5 {
        return Err(CompileError::Source(
            "line 1: caffeine must be between 0 and 10000".into(),
        ));
    }
    let caffeine = if significant.is_empty() {
        0
    } else {
        significant
            .parse::<u32>()
            .expect("at most five ASCII digits fit in u32")
    };
    if caffeine > 10_000 {
        return Err(CompileError::Source(
            "line 1: caffeine must be between 0 and 10000".into(),
        ));
    }
    let source_lines: Vec<_> = lines.collect();
    let mut map_lines = Vec::new();
    let mut function_sources: Vec<(String, Vec<String>, Vec<&str>, usize)> = Vec::new();
    let mut current_function: Option<(String, Vec<String>, Vec<&str>, usize)> = None;
    let mut main_started = false;
    let mut main_content_started = false;
    for (index, line) in source_lines.iter().enumerate() {
        let trimmed = line.trim_start_matches(' ');
        if trimmed == "function" || trimmed.starts_with("function ") {
            if !experimental_functions {
                unreachable!("function declarations were rejected above");
            }
            if main_content_started {
                return Err(CompileError::Source(format!(
                    "line {}: function definitions must precede the main execution map",
                    index + 2
                )));
            }
            if let Some(function) = current_function.take() {
                function_sources.push(function);
            }
            let (name, parameters) = parse_function_declaration(line).map_err(|message| {
                CompileError::Source(format!("line {}: {message}", index + 2))
            })?;
            if function_sources.iter().any(|function| function.0 == name)
                || current_function
                    .as_ref()
                    .is_some_and(|function| function.0 == name)
            {
                return Err(CompileError::Source(format!(
                    "line {}: duplicate function definition: {name}",
                    index + 2
                )));
            }
            current_function = Some((name, parameters, Vec::new(), index + 1));
            map_lines.push("");
            continue;
        }
        if !main_started && trimmed.starts_with("[start]") {
            if let Some(function) = current_function.take() {
                function_sources.push(function);
            }
            main_started = true;
            main_content_started = true;
            map_lines.push(*line);
            continue;
        }
        if let Some(function) = current_function.as_mut() {
            function.2.push(*line);
            map_lines.push("");
        } else {
            if !trimmed.is_empty() && !trimmed.starts_with("//") {
                main_content_started = true;
            }
            map_lines.push(*line);
        }
    }
    if let Some(function) = current_function {
        function_sources.push(function);
    }
    if map_lines.iter().all(|line| {
        line.trim_matches(' ').is_empty() || line.trim_start_matches(' ').starts_with("//")
    }) {
        return Err(CompileError::Source("missing execution map".into()));
    }
    let mut program = if experimental_functions {
        map::compile_map_with_experimental_functions(&map_lines, warnings, display_segments)
    } else {
        map::compile_map_with_display_width(&map_lines, warnings, display_segments)
    }
    .map_err(CompileError::Map)?;
    program.caffeine = caffeine;
    program.source_lines = std::iter::once(header)
        .chain(source_lines.iter().copied())
        .map(str::to_owned)
        .collect();
    for (name, parameters, body, row_offset) in function_sources {
        if body.iter().all(|line| {
            line.trim_matches(' ').is_empty() || line.trim_start_matches(' ').starts_with("//")
        }) {
            return Err(CompileError::Source(format!(
                "missing execution map for function {name}"
            )));
        }
        let warning_start = warnings.len();
        let mut function_program = map::compile_function_map(&body, warnings, display_segments)
            .map_err(|error| CompileError::Map(offset_map_error(error, row_offset)))?;
        for warning in &mut warnings[warning_start..] {
            warning.row += row_offset;
        }
        for node in &mut function_program.nodes {
            node.row += row_offset as isize;
        }
        function_program.caffeine = caffeine;
        function_program.source_lines = program.source_lines.clone();
        program.function_order.push(name.clone());
        program.functions.insert(
            name,
            map::Function {
                parameters,
                program: Box::new(function_program),
            },
        );
    }
    validate_function_calls(&program)?;
    Ok(program)
}

fn parse_function_declaration(line: &str) -> Result<(String, Vec<String>), &'static str> {
    let declaration = line.trim_matches(' ');
    let declaration = declaration
        .strip_prefix("function ")
        .ok_or("expected function name(parameters) returns")?;
    let open = declaration
        .find('(')
        .ok_or("expected function name(parameters) returns")?;
    let close = declaration
        .rfind(')')
        .ok_or("expected function name(parameters) returns")?;
    let name = declaration[..open].trim_matches(' ');
    if !is_identifier(name)
        || declaration[close + 1..].trim_matches(' ') != "returns"
        || close < open
    {
        return Err("expected function name(parameters) returns");
    }
    if is_reserved_function_name(name) {
        return Err("invalid or reserved function name");
    }
    let arguments = &declaration[open + 1..close];
    let mut parameters = Vec::new();
    if !arguments.trim_matches(' ').is_empty() {
        for parameter in arguments.split(',') {
            let parameter = parameter.trim_matches(' ');
            if !is_identifier(parameter) {
                return Err("numeric functions require named parameters without defaults");
            }
            if is_reserved_function_name(parameter) {
                return Err("invalid or reserved function or parameter name");
            }
            if parameters.iter().any(|existing| existing == parameter) {
                return Err("duplicate function parameter");
            }
            parameters.push(parameter.to_owned());
        }
    }
    Ok((name.to_owned(), parameters))
}

fn offset_map_error(error: map::MapError, offset: usize) -> map::MapError {
    match error {
        map::MapError::Connections(mut diagnostics) => {
            for diagnostic in &mut diagnostics {
                diagnostic.row += offset;
            }
            map::MapError::Connections(diagnostics)
        }
        map::MapError::Diagnostics {
            mut positions,
            message,
        } => {
            for (row, _) in &mut positions {
                *row += offset;
            }
            map::MapError::Diagnostics { positions, message }
        }
        error => error,
    }
}

fn validate_function_calls(program: &map::Program) -> Result<(), CompileError> {
    let mut maps = vec![program];
    maps.extend(
        program
            .function_order
            .iter()
            .filter_map(|name| program.functions.get(name))
            .map(|function| function.program.as_ref()),
    );
    for execution_map in maps {
        for node in &execution_map.nodes {
            if let map::BoxKind::Instruction(Instruction::CallAssign(_, name, arguments)) =
                &node.kind
            {
                let Some(function) = program.functions.get(name) else {
                    return Err(CompileError::Source(format!(
                        "line {}: undefined function: {name}",
                        node.row as usize + 2
                    )));
                };
                if function.parameters.len() != arguments.len() {
                    return Err(CompileError::Source(format!(
                        "line {}: function {name} expects {} argument(s), got {}",
                        node.row as usize + 2,
                        function.parameters.len(),
                        arguments.len()
                    )));
                }
            }
        }
    }
    Ok(())
}

#[cfg(test)]
fn compile(source: &str) -> Result<map::Program, String> {
    compile_with_warnings(source, &mut Vec::new()).map_err(|error| match error {
        CompileError::Source(message) | CompileError::Map(map::MapError::Message(message)) => {
            message
        }
        CompileError::Map(map::MapError::Diagnostics { message, .. }) => message.into(),
        CompileError::Map(map::MapError::Connections(errors)) => errors
            .into_iter()
            .map(|error| error.message)
            .collect::<Vec<_>>()
            .join("\n"),
    })
}

fn is_identifier(name: &str) -> bool {
    let mut bytes = name.bytes();
    matches!(bytes.next(), Some(b'a'..=b'z' | b'A'..=b'Z' | b'_'))
        && bytes.all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

fn is_reserved_function_name(name: &str) -> bool {
    matches!(
        name,
        "start"
            | "end"
            | "chirp"
            | "while"
            | "if"
            | "web"
            | "function"
            | "return"
            | "weave"
            | "publish"
            | "true"
            | "false"
            | "local"
            | "eat"
            | "input"
            | "done"
            | "coffee"
            | "cf"
            | "home"
            | "fly"
            | "toNumber"
            | "canConvertToNumber"
            | "toString"
            | "trim"
            | "length"
            | "containsText"
            | "startsWith"
            | "endsWith"
            | "findText"
            | "findTextLast"
            | "substring"
            | "replace"
    )
}

fn assignment_parts(body: &str) -> Option<(&str, &str)> {
    let (name, expression) = body.split_once('=')?;
    let name = name.trim_matches(' ');
    let name = name
        .strip_prefix("web ")
        .or_else(|| name.strip_prefix("🕸 "))
        .map_or(name, |rest| rest.trim_start_matches(' '));
    is_identifier(name).then_some((name, expression.trim_matches(' ')))
}

fn parse_value(value: &str) -> Result<Value, String> {
    if !value.is_empty() && value.bytes().all(|b| b.is_ascii_digit()) {
        let significant = value.trim_start_matches('0');
        if significant.len() > MAX_INTEGER_SIGNIFICANT_DIGITS {
            return Err("integer literal exceeds 34 significant digits".into());
        }
        let normalized = if significant.is_empty() {
            "0"
        } else {
            significant
        };
        Ok(Value::Integer(normalized.into()))
    } else if is_identifier(value) {
        Ok(Value::Variable(value.into()))
    } else {
        Err("expected a non-negative integer literal or variable name".into())
    }
}

fn parse_expression(input: &str) -> Result<Expression, String> {
    match input.split_once('+') {
        Some((left, right)) => Ok(Expression::Add(
            parse_value(left.trim_matches(' '))?,
            parse_value(right.trim_matches(' '))?,
        )),
        None => Ok(Expression::Value(parse_value(input.trim_matches(' '))?)),
    }
}

fn parse_function_call(input: &str) -> Result<Option<(String, Vec<Expression>)>, String> {
    let Some(open) = input.find('(') else {
        return Ok(None);
    };
    let name = input[..open].trim_matches(' ');
    if !is_identifier(name) || !input.ends_with(')') {
        return Ok(None);
    }
    let arguments = &input[open + 1..input.len() - 1];
    let mut parsed = Vec::new();
    if !arguments.trim_matches(' ').is_empty() {
        for argument in arguments.split(',') {
            parsed.push(parse_expression(argument.trim_matches(' '))?);
        }
    }
    Ok(Some((name.to_owned(), parsed)))
}

fn parse_instruction(input: &str) -> Result<(Instruction, &str), String> {
    parse_instruction_with_functions(input, false)
}

fn parse_instruction_with_functions(
    input: &str,
    experimental_functions: bool,
) -> Result<(Instruction, &str), String> {
    if let Some(after_open) = input.strip_prefix('[') {
        let body = after_open.trim_start_matches(' ');
        if let Some(args) = body.strip_prefix("chirp(") {
            if let Some(literal) = args.trim_start_matches(' ').strip_prefix('"') {
                let (text, after_string) = parse_string(literal)?;
                let remainder = after_string
                    .trim_start_matches(' ')
                    .strip_prefix(')')
                    .and_then(|s| s.trim_start_matches(' ').strip_prefix(']'))
                    .ok_or("expected closing )] after string")?;
                return Ok((Instruction::ChirpText(text), remainder));
            }
        }
    }
    let inside = input.strip_prefix('[').ok_or("expected instruction box")?;
    let (body, remainder) = inside.split_once(']').ok_or("missing closing ]")?;
    let body = body.trim_matches(' ');
    if let Some(value) = body
        .strip_prefix("chirp(")
        .and_then(|s| s.strip_suffix(')'))
    {
        return Ok((
            Instruction::ChirpValue(parse_value(value.trim_matches(' '))?),
            remainder,
        ));
    }
    let (name, value) = assignment_parts(body).ok_or("unsupported instruction")?;
    if experimental_functions {
        if let Some((function, arguments)) = parse_function_call(value)? {
            return Ok((
                Instruction::CallAssign(name.into(), function, arguments),
                remainder,
            ));
        }
    }
    Ok((
        Instruction::Assign(name.into(), parse_expression(value)?),
        remainder,
    ))
}

fn parse_string(rest: &str) -> Result<(String, &str), String> {
    let mut text = String::new();
    let mut chars = rest.char_indices();
    let after_string = loop {
        match chars.next() {
            Some((index, '"')) => break &rest[index + 1..],
            Some((_, '\\')) => {
                let (_, escaped) = chars.next().ok_or("incomplete string escape")?;
                text.push(match escaped {
                    '"' => '"',
                    '\\' => '\\',
                    'n' => '\n',
                    't' => '\t',
                    'u' => {
                        if chars.next().map(|(_, ch)| ch) != Some('{') {
                            return Err("invalid Unicode escape".into());
                        }
                        let mut scalar = 0u32;
                        let mut digits = 0;
                        loop {
                            match chars.next() {
                                Some((_, '}')) if digits > 0 => break,
                                Some((_, ch)) if ch.is_ascii_hexdigit() && digits < 6 => {
                                    scalar = scalar * 16
                                        + ch.to_digit(16).ok_or("invalid Unicode escape")?;
                                    digits += 1;
                                }
                                _ => return Err("invalid Unicode escape".into()),
                            }
                        }
                        char::from_u32(scalar).ok_or("Unicode escape is not a scalar value")?
                    }
                    _ => return Err(format!("unsupported string escape: \\{escaped}")),
                });
            }
            Some((_, ch)) => text.push(ch),
            None => return Err("unterminated string".into()),
        }
    };
    Ok((text, after_string))
}

#[derive(Debug)]
enum ValueError {
    Undefined(String),
}

fn resolve_value<'a>(
    value: &'a Value,
    variables: &'a HashMap<String, String>,
) -> Result<&'a str, ValueError> {
    match value {
        Value::Integer(number) => Ok(number),
        Value::Variable(name) => variables
            .get(name)
            .map(String::as_str)
            .ok_or_else(|| ValueError::Undefined(name.clone())),
    }
}

fn add_decimal(left: &str, right: &str) -> String {
    let mut left = left.bytes().rev();
    let mut right = right.bytes().rev();
    let mut digits = Vec::new();
    let mut carry = 0u8;
    loop {
        let a = left.next();
        let b = right.next();
        if a.is_none() && b.is_none() && carry == 0 {
            break;
        }
        let sum = a.map_or(0, |digit| digit - b'0') + b.map_or(0, |digit| digit - b'0') + carry;
        digits.push(sum % 10);
        carry = sum / 10;
    }
    digits.reverse();
    if digits.len() > 34 {
        let round_up = digits[34] > 5
            || (digits[34] == 5
                && (digits[35..].iter().any(|&digit| digit != 0) || digits[33] % 2 == 1));
        for digit in &mut digits[34..] {
            *digit = 0;
        }
        if round_up {
            let mut index = 34;
            loop {
                if index == 0 {
                    digits.insert(0, 1);
                    break;
                }
                index -= 1;
                if digits[index] < 9 {
                    digits[index] += 1;
                    break;
                }
                digits[index] = 0;
            }
        }
    }
    digits
        .into_iter()
        .map(|digit| char::from(b'0' + digit))
        .collect()
}

fn evaluate_expression(
    expression: &Expression,
    variables: &HashMap<String, String>,
) -> Result<String, ValueError> {
    match expression {
        Expression::Value(value) => Ok(resolve_value(value, variables)?.to_owned()),
        Expression::Add(left, right) => {
            let left = resolve_value(left, variables)?;
            let right = resolve_value(right, variables)?;
            Ok(add_decimal(left, right))
        }
    }
}

fn evaluate_condition(
    condition: &Condition,
    variables: &HashMap<String, String>,
) -> Result<bool, ValueError> {
    match condition {
        Condition::Literal(value) => Ok(*value),
        Condition::Compare(left, operator, right) => {
            let left = resolve_value(left, variables)?;
            let right = resolve_value(right, variables)?;
            let order = left.len().cmp(&right.len()).then_with(|| left.cmp(right));
            Ok(match operator {
                Comparison::Less => order.is_lt(),
                Comparison::LessEqual => order.is_le(),
                Comparison::Greater => order.is_gt(),
                Comparison::GreaterEqual => order.is_ge(),
                Comparison::Equal => order.is_eq(),
                Comparison::NotEqual => order.is_ne(),
            })
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum CliOption {
    Help,
    Version,
    SpiderCam,
    SpiderCamStep,
    Strict,
    NoSourceContext,
    CoordinateMode,
    ExperimentalFunctions,
}

enum CliError {
    Message(u8, String),
    Reported(u8),
}

impl From<(u8, String)> for CliError {
    fn from((code, message): (u8, String)) -> Self {
        Self::Message(code, message)
    }
}

fn looks_like_cli_option(argument: &std::ffi::OsStr) -> bool {
    let bytes = argument.as_encoded_bytes();
    let numeric_prefix = match bytes.strip_prefix(b"-") {
        Some([digit, ..]) if digit.is_ascii_digit() => true,
        Some([b'.', digit, ..]) if digit.is_ascii_digit() => true,
        _ => false,
    };
    bytes.starts_with(b"-") && bytes != b"-" && !numeric_prefix
}

fn resolve_cli_option(argument: &std::ffi::OsStr) -> Result<Option<CliOption>, String> {
    let bytes = argument.as_encoded_bytes();
    if bytes == b"-h" {
        return Ok(Some(CliOption::Help));
    }
    if !bytes.starts_with(b"--") || bytes == b"--" {
        return Ok(None);
    }
    let name = bytes.split(|&byte| byte == b'=').next().unwrap_or(bytes);
    let options: &[(&[u8], CliOption)] = &[
        (b"--help", CliOption::Help),
        (b"--version", CliOption::Version),
        (b"--spidercam", CliOption::SpiderCam),
        (b"--spidercam-step", CliOption::SpiderCamStep),
        (b"--strict-unreachable", CliOption::Strict),
        (b"--no-source-context", CliOption::NoSourceContext),
        (b"--coordinate-mode", CliOption::CoordinateMode),
        (
            b"--experimental-functions",
            CliOption::ExperimentalFunctions,
        ),
    ];
    let mut matching = options
        .iter()
        .filter(|(candidate, _)| candidate.starts_with(name));
    let first = matching.next();
    let selected = if let Some(exact) = options.iter().find(|(candidate, _)| *candidate == name) {
        Some(exact.1)
    } else if matching.next().is_some() {
        return Err(format!("ambiguous option: {}", argument.to_string_lossy()));
    } else {
        first.map(|(_, option)| *option)
    };
    if selected.is_some()
        && name.len() != bytes.len()
        && selected != Some(CliOption::CoordinateMode)
    {
        return Err(format!(
            "option does not accept a value: {}",
            argument.to_string_lossy()
        ));
    }
    Ok(selected)
}

fn render_map(
    program: &map::Program,
    warnings: &[map::Warning],
    stdout: &mut impl Write,
) -> io::Result<()> {
    render_map_inner(program, warnings, stdout, true)?;
    stdout.flush()
}

fn render_map_inner(
    program: &map::Program,
    warnings: &[map::Warning],
    stdout: &mut impl Write,
    include_source: bool,
) -> io::Result<()> {
    if include_source {
        writeln!(stdout, "Source:")?;
        for (index, line) in program.source_lines.iter().enumerate() {
            writeln!(stdout, "{:>4} | {line}", index + 1)?;
        }
    }
    writeln!(stdout, "Execution boxes (source code-point columns):")?;

    let visible_nodes: Vec<_> = program
        .nodes
        .iter()
        .enumerate()
        .filter_map(|(index, node)| {
            (!matches!(&node.kind, map::BoxKind::Label(_))).then_some(index)
        })
        .collect();
    let mut display_ids = vec![None; program.nodes.len()];
    for (display_index, &node_index) in visible_nodes.iter().enumerate() {
        display_ids[node_index] = Some(display_index + 1);
    }
    let mut incoming = vec![Vec::new(); program.nodes.len()];
    for &source in &visible_nodes {
        for target in program.nodes[source].exits.into_iter().flatten() {
            if display_ids.get(target).and_then(|id| *id).is_some() {
                incoming[target].push(source);
            }
        }
    }

    for (display_index, &node_index) in visible_nodes.iter().enumerate() {
        let node = &program.nodes[node_index];
        let line_number = node.row as usize + 2;
        let line = program
            .source_lines
            .get(line_number - 1)
            .ok_or_else(|| io::Error::other("compiled box points outside source"))?;
        let source_column = node.left as usize;
        let source_width = (node.right - node.left) as usize;
        let box_source: String = line
            .chars()
            .skip(source_column)
            .take(source_width)
            .collect();
        let position = format!("({line_number}:{})", source_column + 1);
        let target_name = |target: usize| {
            display_ids
                .get(target)
                .and_then(|id| *id)
                .map_or_else(|| "(non-executable)".to_string(), |id| format!("#{id}"))
        };

        let sources = incoming[node_index]
            .iter()
            .filter_map(|&source| display_ids[source].map(|id| format!("#{id}")))
            .collect::<Vec<_>>();
        write!(
            stdout,
            "  #{} {box_source} {position} from: {} |",
            display_index + 1,
            if sources.is_empty() {
                if matches!(&node.kind, map::BoxKind::Start) {
                    "(entry)".to_string()
                } else {
                    "(none)".to_string()
                }
            } else {
                sources.join(", ")
            }
        )?;
        if matches!(&node.kind, map::BoxKind::If(_) | map::BoxKind::While(_)) {
            let paths = [("true", node.exits[0]), ("false", node.exits[1])]
                .into_iter()
                .filter_map(|(label, target)| {
                    target.map(|target| format!("{label}: {}", target_name(target)))
                })
                .collect::<Vec<_>>();
            if paths.is_empty() {
                write!(stdout, " next: (exit)")?;
            } else {
                write!(stdout, " next: {}", paths.join(", "))?;
            }
        } else if let Some(target) = node.exits[0] {
            write!(stdout, " next: {}", target_name(target))?;
        } else {
            write!(stdout, " next: (exit)")?;
        }
        if warnings
            .iter()
            .any(|warning| warning.row == line_number && warning.column == source_column + 1)
        {
            write!(stdout, " [unreachable]")?;
        }
        writeln!(stdout)?;
    }
    for name in &program.function_order {
        let function = program
            .functions
            .get(name)
            .expect("function order is valid");
        writeln!(stdout, "Function map: {name}")?;
        render_map_inner(&function.program, warnings, stdout, false)?;
    }
    Ok(())
}

fn unicode_data_directory() -> Result<PathBuf, String> {
    if let Some(directory) = env::var_os("DRUNKSPIDER_UNICODE_DATA") {
        let directory = PathBuf::from(directory);
        if directory.as_os_str().is_empty() {
            return Err(
                "DRUNKSPIDER_UNICODE_DATA must name a non-empty Unicode data directory when set"
                    .into(),
            );
        }
        return Ok(directory);
    }

    let executable = env::current_exe()
        .map_err(|error| format!("cannot locate executable for bundled Unicode data: {error}"))?;
    let executable_directory = executable
        .parent()
        .ok_or("cannot locate executable directory for bundled Unicode data")?;
    let executable_data = executable_directory.join("unicode-data/18.0.0");
    if executable_data.is_dir() {
        return Ok(executable_data);
    }

    let source_root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .ok_or("cannot locate source root for bundled Unicode data")?;
    let source_data = source_root.join("unicode-data/18.0.0");
    if source_data.is_dir() {
        return Ok(source_data);
    }

    Err(format!(
        "bundled Unicode 18.0 data directory not found; checked {} and {}",
        executable_data.display(),
        source_data.display()
    ))
}

fn write_help() -> Result<(), CliError> {
    let mut stdout = io::stdout().lock();
    stdout
        .write_all(
            b"usage: drunkspider-rust-experiment [OPTIONS] {run|check|map} FILE\n\
\n\
Commands:\n\
  run                   execute the source map\n\
  check                 validate the source map without executing it\n\
  map                   preview source and list box connections\n\
\n\
Options:\n\
  -h, --help            show this help and exit\n\
  --version             show release and experimental Unicode versions\n\
  --spidercam           show live box states on stderr (run only)\n\
  --spidercam-step      show box states and wait for Enter or q (run only)\n\
  --strict-unreachable  reject unreachable boxes\n\
  --no-source-context   omit source lines and markers from diagnostics\n\
  --coordinate-mode MODE  legacy (default) or experimental Unicode 18.0.0\n\
                          display cells (limited grapheme support; unsupported\n\
                          clusters are errors)\n\
  --experimental-functions enable experimental numeric user-defined functions\n\
  --                    treat following arguments as positional values\n",
        )
        .and_then(|_| stdout.flush())
        .map_err(|error| {
            (
                1,
                format!("help output failed; some output may already have been written: {error}"),
            )
        })
        .map_err(Into::into)
}

fn run() -> Result<(), CliError> {
    let arguments: Vec<_> = env::args_os().skip(1).collect();
    let version_option_present = arguments
        .iter()
        .take_while(|argument| argument.as_encoded_bytes() != b"--")
        .any(|argument| argument.as_encoded_bytes() == b"--version");
    if version_option_present
        && !(arguments.len() == 1 && arguments[0].as_encoded_bytes() == b"--version")
    {
        return Err((2, "--version must be specified alone".into()).into());
    }
    if arguments.len() == 1 && arguments[0].as_encoded_bytes() == b"--version" {
        let mut stdout = io::stdout().lock();
        return stdout
            .write_all(b"DrunkSpider 0.3.0\ndisplay Unicode 18.0.0 (experimental)\n")
            .and_then(|_| stdout.flush())
            .map_err(|error| {
                (
                    1,
                    format!(
                        "version output failed; some output may already have been written: {error}"
                    ),
                )
            })
            .map_err(Into::into);
    }
    let help_requested = arguments
        .iter()
        .take_while(|argument| argument.as_encoded_bytes() != b"--")
        .any(|argument| matches!(resolve_cli_option(argument), Ok(Some(CliOption::Help))));
    if help_requested {
        return write_help();
    }
    let mut options_finished = false;
    let mut command_seen = false;
    let mut index = 0;
    while index < arguments.len() {
        let argument = &arguments[index];
        if !options_finished && argument == "--" {
            options_finished = true;
            index += 1;
            continue;
        }
        let option = if options_finished {
            None
        } else {
            match resolve_cli_option(argument) {
                Ok(option) => option,
                Err(_) => break,
            }
        };
        if option == Some(CliOption::Help) {
            return write_help();
        }
        if option == Some(CliOption::CoordinateMode) && !argument.as_encoded_bytes().contains(&b'=')
        {
            index += 2;
            continue;
        }
        if !command_seen && (options_finished || !looks_like_cli_option(argument)) {
            command_seen = true;
            if argument != "run" && argument != "check" && argument != "map" {
                break;
            }
        }
        index += 1;
    }
    let mut command = None;
    let mut options_finished = false;
    let mut path = None;
    let mut strict = false;
    let mut spidercam = false;
    let mut spidercam_step = false;
    let mut no_source_context = false;
    let mut coordinate_mode = None;
    let mut experimental_functions = false;
    let mut arguments = arguments.into_iter().peekable();
    while let Some(argument) = arguments.next() {
        if !options_finished && argument == "--" {
            options_finished = true;
            continue;
        }
        let option = if options_finished {
            None
        } else {
            resolve_cli_option(&argument).map_err(|message| (2, message))?
        };
        if option == Some(CliOption::Version) {
            return Err((2, "--version must be specified alone".into()).into());
        }
        if option == Some(CliOption::CoordinateMode) {
            if coordinate_mode.is_some() {
                return Err((2, "--coordinate-mode may only be specified once".into()).into());
            }
            let bytes = argument.as_encoded_bytes();
            let value = if let Some(equal) = bytes.iter().position(|byte| *byte == b'=') {
                bytes[equal + 1..].to_vec()
            } else {
                arguments
                    .next()
                    .ok_or((2, "--coordinate-mode requires a value".into()))?
                    .as_encoded_bytes()
                    .to_vec()
            };
            if value.is_empty() {
                return Err((2, "--coordinate-mode requires a value".into()).into());
            }
            coordinate_mode = Some(match value.as_slice() {
                b"legacy" => false,
                b"display" => true,
                _ => {
                    return Err((
                        2,
                        "invalid coordinate mode; choose legacy or display".into(),
                    )
                        .into());
                }
            });
        } else if option == Some(CliOption::Strict) {
            if strict {
                return Err((2, "--strict-unreachable may only be specified once".into()).into());
            }
            strict = true;
        } else if option == Some(CliOption::NoSourceContext) {
            if no_source_context {
                return Err((2, "--no-source-context may only be specified once".into()).into());
            }
            no_source_context = true;
        } else if option == Some(CliOption::SpiderCam) {
            if spidercam {
                return Err((2, "--spidercam may only be specified once".into()).into());
            }
            spidercam = true;
        } else if option == Some(CliOption::SpiderCamStep) {
            if spidercam_step {
                return Err((2, "--spidercam-step may only be specified once".into()).into());
            }
            spidercam_step = true;
        } else if option == Some(CliOption::ExperimentalFunctions) {
            if experimental_functions {
                return Err((
                    2,
                    "--experimental-functions may only be specified once".into(),
                )
                    .into());
            }
            experimental_functions = true;
        } else if !options_finished && looks_like_cli_option(&argument) {
            return Err((
                2,
                format!("unrecognized option: {}", argument.to_string_lossy()),
            )
                .into());
        } else if command.is_none() {
            if argument != "run" && argument != "check" && argument != "map" {
                return Err((
                    2,
                    format!(
                        "invalid command {:?}; choose run, check, or map",
                        argument.to_string_lossy()
                    ),
                )
                    .into());
            }
            command = Some(argument);
        } else if path.is_none() {
            path = Some(argument);
        } else {
            return Err((
                2,
                "usage: drunkspider-rust-experiment {run|check|map} FILE [--strict-unreachable]"
                    .into(),
            )
                .into());
        }
    }
    let command = command.ok_or((
        2,
        "usage: drunkspider-rust-experiment {run|check|map} FILE".into(),
    ))?;
    let path = path.ok_or((
        2,
        "usage: drunkspider-rust-experiment {run|check|map} FILE [--strict-unreachable]".into(),
    ))?;
    if command != "run" && (spidercam || spidercam_step) {
        return Err((
            2,
            "--spidercam and --spidercam-step are only available with run".into(),
        )
            .into());
    }
    let bytes = fs::read(&path).map_err(|error| {
        (
            2,
            format!(
                "cannot read {}: {}",
                safe_display_path(Path::new(&path)),
                safe_display(&error.to_string())
            ),
        )
    })?;
    let source = String::from_utf8(bytes.clone()).map_err(|error| {
        let utf8_error = error.utf8_error();
        let invalid_index = utf8_error.valid_up_to();
        let prefix = &bytes[..invalid_index];
        let line = prefix.iter().filter(|&&byte| byte == b'\n').count() + 1;
        let last_newline = prefix.iter().rposition(|&byte| byte == b'\n');
        let column = invalid_index - last_newline.map_or(0, |index| index + 1) + 1;
        let invalid = bytes.get(invalid_index).copied().unwrap_or(0);
        (
            2,
            format!(
                "{}: {}",
                safe_display_path(Path::new(&path)),
                safe_display(&format!(
                    "invalid UTF-8 at byte {} (line {}, byte-column {}, 0x{:02X})",
                    invalid_index + 1,
                    line,
                    column,
                    invalid
                ))
            ),
        )
    })?;
    let mut warnings = Vec::new();
    let display_mode = coordinate_mode.unwrap_or(false);
    let width_data = if display_mode {
        let directory = unicode_data_directory().map_err(|error| (2, error))?;
        Some(unicode_width::WidthData::load(&directory).map_err(|error| {
            (
                2,
                format!("cannot load experimental Unicode 18.0 data: {error}"),
            )
        })?)
    } else {
        None
    };
    let measure = |text: &str| {
        width_data
            .as_ref()
            .ok_or_else(|| "display width data is not loaded".to_owned())?
            .display_segments(text)
            .map_err(|error| error.to_string())
    };
    let result = if display_mode {
        compile_with_options(
            &source,
            &mut warnings,
            Some(&measure),
            experimental_functions,
        )
    } else {
        compile_with_options(&source, &mut warnings, None, experimental_functions)
    };
    let normalized = source
        .strip_prefix('\u{feff}')
        .unwrap_or(&source)
        .replace("\r\n", "\n");
    let source_lines: Vec<_> = normalized.split('\n').collect();
    let warning_diagnostics = warnings.iter().map(|warning| {
        render_diagnostic(
            Path::new(&path),
            warning.row,
            warning.column,
            (!no_source_context).then_some(source_lines[warning.row - 1]),
            "warning",
            "unreachable box: no path from [start]",
            "Connect this box to the execution path, or remove it.",
        )
    });
    write_warnings(&mut io::stderr().lock(), warning_diagnostics).map_err(|error| {
        (
            1,
            format!(
                "{}: warning output failed; some diagnostics may already have been written: {error}",
                safe_display_path(Path::new(&path))
            ),
        )
    })?;
    let program = result.map_err(|error| match error {
        CompileError::Source(message) => (
            2,
            format!("{}: {message}", safe_display_path(Path::new(&path))),
        )
            .into(),
        CompileError::Map(map::MapError::Message(message)) => {
            (2, format!("compile error: {message}")).into()
        }
        CompileError::Map(map::MapError::Diagnostics { positions, message }) => {
            let diagnostics = positions.into_iter().map(|(row, column)| {
                render_diagnostic(
                    Path::new(&path),
                    row,
                    column,
                    (!no_source_context).then_some(source_lines[row - 1]),
                    "error",
                    message,
                    "",
                )
            });
            report_compile_diagnostics(&mut io::stderr().lock(), diagnostics)
        }
        CompileError::Map(map::MapError::Connections(errors)) => {
            let diagnostics = errors.into_iter().map(|error| {
                render_diagnostic(
                    Path::new(&path),
                    error.row,
                    error.column,
                    (!no_source_context).then_some(source_lines[error.row - 1]),
                    "error",
                    &error.message,
                    &error.hint,
                )
            });
            report_compile_diagnostics(&mut io::stderr().lock(), diagnostics)
        }
    })?;
    if strict && !warnings.is_empty() {
        let message = if command != "run" {
            "--strict-unreachable rejects unreachable boxes"
        } else {
            "--strict-unreachable prevents execution"
        };
        return Err((
            2,
            format!(
                "{}: error: {}",
                safe_display_path(Path::new(&path)),
                safe_display(message)
            ),
        )
            .into());
    }
    if command == "check" {
        return Ok(());
    }
    if command == "map" {
        return render_map(&program, &warnings, &mut io::stdout().lock())
            .map_err(|error| {
                (
                    1,
                    format!(
                        "map output failed; some output may already have been written: {error}"
                    ),
                )
            })
            .map_err(Into::into);
    }
    if (spidercam || spidercam_step) && !program.functions.is_empty() {
        return Err((
            2,
            "SpiderCam is not yet supported with --experimental-functions".into(),
        )
            .into());
    }
    let mut stdout = io::stdout().lock();
    if spidercam || spidercam_step {
        let mut stdin = io::stdin().lock();
        let mut stderr = io::stderr().lock();
        let mut camera = SpiderCam {
            output: &mut stderr,
            input: &mut stdin,
            step: spidercam_step,
            display_mode_notice_pending: display_mode,
            safe_display_notice_pending: program
                .source_lines
                .iter()
                .any(|line| escape_external_content(line).1),
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| safe_display(line))
                .collect(),
        };
        execute_with_camera(
            &program,
            &mut stdout,
            Some(&mut camera),
            Path::new(&path),
            no_source_context,
        )?;
    } else {
        execute_with_camera(
            &program,
            &mut stdout,
            None,
            Path::new(&path),
            no_source_context,
        )?;
    }
    Ok(())
}

fn write_warnings(
    stderr: &mut impl Write,
    diagnostics: impl IntoIterator<Item = String>,
) -> io::Result<()> {
    for diagnostic in diagnostics {
        writeln!(stderr, "{diagnostic}")?;
        stderr.flush()?;
    }
    Ok(())
}

fn report_compile_diagnostics(
    stderr: &mut impl Write,
    diagnostics: impl IntoIterator<Item = String>,
) -> CliError {
    for diagnostic in diagnostics {
        if writeln!(stderr, "{diagnostic}")
            .and_then(|_| stderr.flush())
            .is_err()
        {
            return CliError::Reported(1);
        }
    }
    CliError::Reported(2)
}

#[cfg(test)]
fn execute(program: &map::Program, stdout: &mut impl Write) -> Result<u32, (u8, String)> {
    execute_with_camera(program, stdout, None, Path::new("<source>"), false)
}

fn runtime_diagnostic(
    program: &map::Program,
    node: &map::BoxNode,
    path: &Path,
    message: &str,
    hint: &str,
    no_source_context: bool,
) -> (u8, String) {
    let row = node.row as usize + 2;
    let column = node.left as usize + 1;
    let line = &program.source_lines[row - 1];
    (
        1,
        render_diagnostic(
            path,
            row,
            column,
            (!no_source_context).then_some(line),
            "error",
            message,
            hint,
        ),
    )
}

const DIAGNOSTIC_SOURCE_LINE_MAX_BYTES: usize = 512;
const BIDI_CONTROL_CODEPOINTS: [u32; 12] = [
    0x061c, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2066, 0x2067, 0x2068, 0x2069,
];

fn needs_visible_escape(ch: char) -> bool {
    let codepoint = ch as u32;
    codepoint <= 0x1f
        || (0x7f..=0x9f).contains(&codepoint)
        || BIDI_CONTROL_CODEPOINTS.contains(&codepoint)
        || matches!(codepoint, 0x200b | 0x2028 | 0x2029 | 0xfeff)
}

fn escape_external_content(value: &str) -> (String, bool) {
    let mut content = String::new();
    let mut escaped = false;
    for ch in value.chars() {
        if needs_visible_escape(ch) {
            content.push_str(&format!("\\u{{{:04X}}}", ch as u32));
            escaped = true;
        } else if ch == '\\' {
            content.push_str("\\\\");
        } else if ch == '"' {
            content.push_str("\\\"");
        } else {
            content.push(ch);
        }
    }
    (content, escaped)
}

fn safe_display(value: &str) -> String {
    let (content, escaped) = escape_external_content(value);
    let label = if escaped { "escaped" } else { "raw" };
    format!("[{label}] \"{content}\"")
}

#[cfg(unix)]
fn safe_display_path(path: &Path) -> String {
    let bytes = path.as_os_str().as_bytes();
    let mut content = String::new();
    let mut escaped = false;
    let mut offset = 0;
    while offset < bytes.len() {
        match std::str::from_utf8(&bytes[offset..]) {
            Ok(value) => {
                let (part, part_escaped) = escape_external_content(value);
                content.push_str(&part);
                escaped |= part_escaped;
                break;
            }
            Err(error) => {
                let valid_length = error.valid_up_to();
                if valid_length > 0 {
                    let valid = std::str::from_utf8(&bytes[offset..offset + valid_length]).unwrap();
                    let (part, _) = escape_external_content(valid);
                    content.push_str(&part);
                }
                let invalid_start = offset + valid_length;
                let invalid_length = error.error_len().unwrap_or(bytes.len() - invalid_start);
                for byte in &bytes[invalid_start..invalid_start + invalid_length] {
                    content.push_str(&format!("\\x{byte:02X}"));
                }
                escaped = true;
                offset = invalid_start + invalid_length;
            }
        }
    }
    let label = if escaped { "escaped" } else { "raw" };
    format!("[{label}] \"{content}\"")
}

#[cfg(not(unix))]
fn safe_display_path(path: &Path) -> String {
    safe_display(&path.to_string_lossy())
}

fn bounded_safe_marked_line(line: &str, column: usize) -> Option<String> {
    let chars: Vec<char> = line.chars().collect();
    let index = if column == 0 { chars.len() } else { column - 1 };
    let at_end = index >= chars.len();
    let char_index = if at_end { chars.len() } else { index };
    let tokens: Vec<_> = chars
        .iter()
        .map(|ch| escape_external_content(&ch.to_string()).0)
        .collect();
    let target = if at_end {
        String::new()
    } else {
        tokens[index].clone()
    };
    let core = format!(">>{target}<<");
    let left = &tokens[..char_index];
    let right_start = char_index + usize::from(!at_end);
    let right = &tokens[right_start..];
    let mut left_sizes = vec![0usize];
    for token in left {
        left_sizes.push(left_sizes.last().copied().unwrap_or(0) + token.len());
    }
    let mut right_sizes = vec![0usize];
    for token in right {
        right_sizes.push(right_sizes.last().copied().unwrap_or(0) + token.len());
    }
    let left_candidates: Vec<_> = (0..=left.len())
        .rev()
        .filter_map(|omitted| {
            let context = left_sizes[left.len()] - left_sizes[omitted];
            (context <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES).then_some((omitted, context))
        })
        .collect();
    let right_candidates: Vec<_> = (0..=right.len())
        .filter_map(|selected| {
            let context = right_sizes[selected];
            (context <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES)
                .then_some((right.len() - selected, context))
        })
        .collect();
    let mut escape_prefix = vec![0usize];
    for ch in &chars {
        escape_prefix.push(
            escape_prefix.last().copied().unwrap_or(0) + usize::from(needs_visible_escape(*ch)),
        );
    }
    let mut best: Option<(usize, usize, &str, &str)> = None;
    let mut best_key: Option<(isize, usize, isize)> = None;
    for (omitted_left, left_context) in left_candidates {
        for (omitted_right, right_context) in &right_candidates {
            let left_truncated = omitted_left > 0;
            let right_truncated = *omitted_right > 0;
            let truncation = if left_truncated && right_truncated {
                " [truncated: left,right]"
            } else if left_truncated {
                " [truncated: left]"
            } else if right_truncated {
                " [truncated: right]"
            } else {
                ""
            };
            let right_end = chars.len() - *omitted_right;
            let has_visible_escape = escape_prefix[right_end] > escape_prefix[omitted_left];
            let label = if has_visible_escape {
                "[escaped]"
            } else {
                "[raw]"
            };
            let size =
                label.len() + 3 + core.len() + left_context + *right_context + truncation.len();
            if size > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES {
                continue;
            }
            let context_total = left_context + *right_context;
            let key = (
                -(context_total as isize),
                left_context.abs_diff(*right_context),
                -(left_context as isize),
            );
            if best_key.is_none_or(|current| key < current) {
                best_key = Some(key);
                best = Some((omitted_left, *omitted_right, truncation, label));
            }
        }
    }
    let (omitted_left, omitted_right, truncation, label) = best?;
    if !truncation.is_empty() && chars.iter().any(|ch| !ch.is_ascii()) {
        return None;
    }
    let right_end = right.len() - omitted_right;
    let mut content = left[omitted_left..].concat();
    content.push_str(&core);
    content.push_str(&right[..right_end].concat());
    content.push_str(truncation);
    Some(format!("{label} \"{content}\""))
}

#[cfg(test)]
fn bounded_marked_line(line: &str, column: usize) -> String {
    let chars: Vec<char> = line.chars().collect();
    let index = if column == 0 { chars.len() } else { column - 1 };
    let (target, char_index) = if index >= chars.len() {
        ("".to_string(), chars.len())
    } else {
        (chars[index].to_string(), index)
    };

    let left = &chars[..char_index];
    let right: Vec<char> = chars[char_index + usize::from(index < chars.len())..].to_vec();
    let core = format!(">>{target}<<");

    let mut left_sizes = vec![0usize];
    for ch in left {
        left_sizes.push(left_sizes.last().copied().unwrap_or(0) + ch.len_utf8());
    }
    let mut right_sizes = vec![0usize];
    for ch in &right {
        right_sizes.push(right_sizes.last().copied().unwrap_or(0) + ch.len_utf8());
    }

    let mut best: Option<(usize, usize, &str)> = None;
    let mut best_key: Option<(isize, usize, isize)> = None;
    for omitted_left in 0..=left.len() {
        let left_context = left_sizes[left.len()] - left_sizes[omitted_left];
        for omitted_right in 0..=right.len() {
            let right_context = right_sizes[right.len() - omitted_right];
            let left_truncated = omitted_left > 0;
            let right_truncated = omitted_right > 0;
            let label = if left_truncated && right_truncated {
                " [truncated: left,right]"
            } else if left_truncated {
                " [truncated: left]"
            } else if right_truncated {
                " [truncated: right]"
            } else {
                ""
            };
            let size = core.len() + left_context + right_context + label.len();
            if size > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES {
                continue;
            }
            let context_total = left_context + right_context;
            let key = (
                -(context_total as isize),
                left_context.abs_diff(right_context),
                -(left_context as isize),
            );
            if best_key.is_none() || key < best_key.unwrap() {
                best_key = Some(key);
                best = Some((omitted_left, right.len() - omitted_right, label));
            }
        }
    }

    let Some((omitted_left, right_selected, label)) = best else {
        return core;
    };
    let left_text: String = left[omitted_left..].iter().collect();
    let right_text: String = right[..right_selected].iter().collect();
    format!("{left_text}{core}{right_text}{label}")
}

fn render_diagnostic(
    path: &Path,
    row: usize,
    column: usize,
    line: Option<&str>,
    severity: &str,
    message: &str,
    hint: &str,
) -> String {
    let mut result = format!(
        "{}:{row}:{column}: {severity}: {}\n  location: line {row}, column {column} (code-point offset, not display cells)",
        safe_display_path(path),
        safe_display(message)
    );
    if let Some(line) = line {
        if let Some(marked) = bounded_safe_marked_line(line, column) {
            result.push_str(&format!("\n  {row} | {marked}"));
        } else {
            result.push_str("\n  source context omitted: cannot safely bound this line");
        }
    }
    if !hint.is_empty() {
        result.push_str(&format!("\n  hint: {}", safe_display(hint)));
    }
    result
}

fn undefined_diagnostic(
    error: ValueError,
    program: &map::Program,
    node: &map::BoxNode,
    path: &Path,
    variables: &HashMap<String, String>,
    no_source_context: bool,
) -> (u8, String) {
    match error {
        ValueError::Undefined(name) => {
            let mut hint = format!(
                "Assign {name} before reading it on this execution path, and check its spelling. A later or unreachable assignment does not initialize it."
            );
            if explicit_shared_self_assignment(program, node, &name) {
                hint.push_str(
                    " This reference requires an initialized shared variable; a function parameter does not initialize it.",
                );
            }
            let candidates = suggestions::close_matches(&name, variables);
            if !candidates.is_empty() {
                hint.push_str(&format!(" Did you mean: {}?", candidates.join(", ")));
            }
            runtime_diagnostic(
                program,
                node,
                path,
                &format!("undefined variable: {name}"),
                &hint,
                no_source_context,
            )
        }
    }
}

fn explicit_shared_self_assignment(
    program: &map::Program,
    node: &map::BoxNode,
    name: &str,
) -> bool {
    let map::BoxKind::Instruction(Instruction::Assign(target, _)) = &node.kind else {
        return false;
    };
    if target != name {
        return false;
    }

    let Ok(left) = usize::try_from(node.left) else {
        return false;
    };
    let Ok(right) = usize::try_from(node.right) else {
        return false;
    };
    let Some(body_len) = right.checked_sub(left + 2) else {
        return false;
    };
    let Ok(row) = usize::try_from(node.row) else {
        return false;
    };
    let Some(source_line_index) = row.checked_add(1) else {
        return false;
    };
    let Some(line) = program.source_lines.get(source_line_index) else {
        return false;
    };
    let body: String = line.chars().skip(left + 1).take(body_len).collect();
    let Some((target, _)) = body.split_once('=') else {
        return false;
    };
    target
        .trim()
        .strip_prefix("web ")
        .or_else(|| target.trim().strip_prefix("🕸 "))
        == Some(name)
}

struct SpiderCam<'a> {
    output: &'a mut dyn Write,
    input: &'a mut dyn BufRead,
    step: bool,
    display_mode_notice_pending: bool,
    safe_display_notice_pending: bool,
    safe_source_lines: Vec<String>,
}

impl SpiderCam<'_> {
    fn frame(
        &mut self,
        program: &map::Program,
        node: &map::BoxNode,
        step: usize,
        caffeine: u32,
        variables: &HashMap<String, String>,
    ) -> Result<(), (u8, String)> {
        let row = node.row as usize + 2;
        let left = node.left as usize;
        let right = node.right as usize;
        let status = if matches!(node.kind, map::BoxKind::End) {
            "finished"
        } else {
            "before"
        };
        let mut names: Vec<_> = variables.keys().collect();
        names.sort();
        let values = names
            .iter()
            .map(|name| format!("{}={}", safe_display(name), safe_display(&variables[*name])))
            .collect::<Vec<_>>()
            .join(", ");
        let mut frame = format!(
            "[SpiderCam step={step} {status} line={row} offset={} caffeine={caffeine}]\n",
            left + 1
        );
        if self.safe_display_notice_pending {
            frame.push_str(
                "[SpiderCam] Note: source characters are escaped for safe display; \
                 program output is unchanged and may contain terminal control characters.\n",
            );
            self.safe_display_notice_pending = false;
        }
        if self.display_mode_notice_pending {
            frame.push_str(
                "[SpiderCam] Note: display coordinates use experimental width data; \
                 terminal rendering may differ and source positions remain code-point based.\n",
            );
            self.display_mode_notice_pending = false;
        }
        frame.push_str(&format!("variables: {{{values}}}\n"));
        for (index, line) in program.source_lines.iter().enumerate() {
            let shown = if index + 1 == row {
                let mut marked = String::new();
                for (column, ch) in line.chars().enumerate() {
                    if column == left {
                        marked.push_str(">>");
                    }
                    marked.push(ch);
                    if column + 1 == right {
                        marked.push_str("<<");
                    }
                }
                safe_display(&marked)
            } else {
                self.safe_source_lines[index].clone()
            };
            frame.push_str(&format!("{:4} | {shown}\n", index + 1));
        }
        frame.push('\n');
        self.output
            .write_all(frame.as_bytes())
            .and_then(|_| self.output.flush())
            .map_err(|error| {
                (
                    1,
                    format!(
                        "SpiderCam output failed; some observation may already have been written: {error}"
                    ),
                )
            })
    }

    fn wait(&mut self) -> Result<(), (u8, String)> {
        loop {
            writeln!(self.output, "[SpiderCam] Enter: next box; q: stop")
                .and_then(|_| self.output.flush())
                .map_err(|error| (1, format!("SpiderCam control I/O failed: {error}")))?;
            let mut command = String::new();
            if self
                .input
                .read_line(&mut command)
                .map_err(|error| (1, format!("SpiderCam control I/O failed: {error}")))?
                == 0
            {
                return Err((130, "SpiderCam interrupted: end of control input".into()));
            }
            match command.trim_end_matches(['\r', '\n']) {
                "" => return Ok(()),
                "q" => return Err((130, "SpiderCam interrupted by user".into())),
                _ => writeln!(
                    self.output,
                    "[SpiderCam] Unknown command; press Enter or type q."
                )
                .and_then(|_| self.output.flush())
                .map_err(|error| (1, format!("SpiderCam control I/O failed: {error}")))?,
            }
        }
    }
}

fn write_chirp(stdout: &mut impl Write, value: &str, path: &Path) -> Result<(), (u8, String)> {
    writeln!(stdout, "{value}")
        .and_then(|_| stdout.flush())
        .map_err(|error| {
            (
                1,
                format!(
                    "{}: output failed; some output may already have been written: {}",
                    safe_display_path(path),
                    safe_display(&error.to_string())
                ),
            )
        })
}

fn execute_with_camera(
    program: &map::Program,
    stdout: &mut impl Write,
    mut camera: Option<&mut SpiderCam<'_>>,
    path: &Path,
    no_source_context: bool,
) -> Result<u32, (u8, String)> {
    let mut variables = HashMap::new();
    let mut current = program.start;
    let mut caffeine = program.caffeine;
    let mut step = 0usize;
    loop {
        let node = &program.nodes[current];
        if let Some(camera) = camera.as_deref_mut() {
            step += 1;
            camera
                .frame(program, node, step, caffeine, &variables)
                .map_err(|(code, message)| {
                    (
                        code,
                        format!("{}: {}", safe_display_path(path), safe_display(&message)),
                    )
                })?;
            if camera.step && !matches!(node.kind, map::BoxKind::End) {
                camera.wait().map_err(|(code, message)| {
                    (
                        code,
                        format!("{}: {}", safe_display_path(path), safe_display(&message)),
                    )
                })?;
            }
        }
        match &node.kind {
            map::BoxKind::Start => {}
            map::BoxKind::End => break,
            map::BoxKind::Return(_) => {
                return Err((
                    2,
                    "return box cannot be used in the main execution map".into(),
                ));
            }
            map::BoxKind::If(condition) | map::BoxKind::While(condition) => {
                let selected = evaluate_condition(condition, &variables).map_err(|error| {
                    undefined_diagnostic(error, program, node, path, &variables, no_source_context)
                })?;
                if selected && matches!(node.kind, map::BoxKind::While(_)) {
                    if caffeine == 0 {
                        return Err(runtime_diagnostic(
                            program,
                            node,
                            path,
                            "caffeine exhausted before while body",
                            "Remaining caffeine: 0; this condition is true, but its body has not been entered. Review the loop condition and updates, or increase the initial [☕ = integer] within 0..10000 if more iterations are intended. All loops share the same supply.",
                            no_source_context,
                        ));
                    }
                    caffeine -= 1;
                }
                current = node.exits[usize::from(!selected)]
                    .ok_or((2, "invalid compiled branch".into()))?;
                continue;
            }
            map::BoxKind::Label(_) => {
                return Err((2, "invalid compiled label".into()));
            }
            map::BoxKind::Instruction(instruction) => match instruction {
                Instruction::Assign(name, expression) => {
                    let resolved =
                        evaluate_expression(&expression, &variables).map_err(|error| {
                            undefined_diagnostic(
                                error,
                                program,
                                node,
                                path,
                                &variables,
                                no_source_context,
                            )
                        })?;
                    variables.insert(name.clone(), resolved);
                }
                Instruction::CallAssign(target, function_name, arguments) => {
                    let arguments = arguments
                        .iter()
                        .map(|expression| {
                            evaluate_expression(expression, &variables).map_err(|error| {
                                undefined_diagnostic(
                                    error,
                                    program,
                                    node,
                                    path,
                                    &variables,
                                    no_source_context,
                                )
                            })
                        })
                        .collect::<Result<Vec<_>, _>>()?;
                    let value = execute_function(
                        program,
                        function_name,
                        &arguments,
                        &variables,
                        &mut caffeine,
                        stdout,
                        path,
                        no_source_context,
                        1,
                    )?;
                    variables.insert(target.clone(), value);
                }
                Instruction::ChirpText(text) => {
                    write_chirp(stdout, text, path)?;
                }
                Instruction::ChirpValue(value) => {
                    let value = resolve_value(&value, &variables).map_err(|error| {
                        undefined_diagnostic(
                            error,
                            program,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    write_chirp(stdout, value, path)?;
                }
            },
        }
        current = node.exits[0].ok_or((2, "invalid compiled path".into()))?;
    }
    Ok(caffeine)
}

fn execute_function(
    program: &map::Program,
    name: &str,
    arguments: &[String],
    globals: &HashMap<String, String>,
    caffeine: &mut u32,
    stdout: &mut impl Write,
    path: &Path,
    no_source_context: bool,
    depth: usize,
) -> Result<String, (u8, String)> {
    let function = program
        .functions
        .get(name)
        .ok_or((2, format!("undefined function: {name}")))?;
    if depth > MAX_FUNCTION_CALL_DEPTH {
        return Err((
            2,
            format!("function call depth exceeds {MAX_FUNCTION_CALL_DEPTH}"),
        ));
    }
    let mut variables = globals.clone();
    for (parameter, value) in function.parameters.iter().zip(arguments) {
        variables.insert(parameter.clone(), value.clone());
    }
    let execution_map = function.program.as_ref();
    let mut current = execution_map.start;
    loop {
        let node = &execution_map.nodes[current];
        match &node.kind {
            map::BoxKind::Start => {}
            map::BoxKind::Return(expression) => {
                return evaluate_expression(expression, &variables).map_err(|error| {
                    undefined_diagnostic(
                        error,
                        execution_map,
                        node,
                        path,
                        &variables,
                        no_source_context,
                    )
                });
            }
            map::BoxKind::End => {
                return Err(runtime_diagnostic(
                    execution_map,
                    node,
                    path,
                    "numeric function reached [end] without returning a value",
                    "",
                    no_source_context,
                ));
            }
            map::BoxKind::If(condition) | map::BoxKind::While(condition) => {
                let selected = evaluate_condition(condition, &variables).map_err(|error| {
                    undefined_diagnostic(
                        error,
                        execution_map,
                        node,
                        path,
                        &variables,
                        no_source_context,
                    )
                })?;
                if selected && matches!(node.kind, map::BoxKind::While(_)) {
                    if *caffeine == 0 {
                        return Err(runtime_diagnostic(
                            execution_map,
                            node,
                            path,
                            "caffeine exhausted before while body",
                            "Remaining caffeine: 0; this condition is true, but its body has not been entered.",
                            no_source_context,
                        ));
                    }
                    *caffeine -= 1;
                }
                current = node.exits[usize::from(!selected)]
                    .ok_or((2, "invalid compiled branch".into()))?;
                continue;
            }
            map::BoxKind::Label(_) => {
                return Err((2, "invalid compiled label".into()));
            }
            map::BoxKind::Instruction(instruction) => match instruction {
                Instruction::Assign(target, expression) => {
                    let value = evaluate_expression(expression, &variables).map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    variables.insert(target.clone(), value);
                }
                Instruction::CallAssign(target, function_name, expressions) => {
                    let arguments = expressions
                        .iter()
                        .map(|expression| {
                            evaluate_expression(expression, &variables).map_err(|error| {
                                undefined_diagnostic(
                                    error,
                                    execution_map,
                                    node,
                                    path,
                                    &variables,
                                    no_source_context,
                                )
                            })
                        })
                        .collect::<Result<Vec<_>, _>>()?;
                    let value = execute_function(
                        program,
                        function_name,
                        &arguments,
                        globals,
                        caffeine,
                        stdout,
                        path,
                        no_source_context,
                        depth + 1,
                    )?;
                    variables.insert(target.clone(), value);
                }
                Instruction::ChirpText(text) => write_chirp(stdout, text, path)?,
                Instruction::ChirpValue(value) => {
                    let value = resolve_value(value, &variables).map_err(|error| {
                        undefined_diagnostic(
                            error,
                            execution_map,
                            node,
                            path,
                            &variables,
                            no_source_context,
                        )
                    })?;
                    write_chirp(stdout, value, path)?;
                }
            },
        }
        current = node.exits[0].ok_or((2, "invalid compiled path".into()))?;
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(CliError::Message(code, message)) => {
            if report_cli_error(&mut io::stderr().lock(), &message).is_err() {
                ExitCode::from(1)
            } else {
                ExitCode::from(code)
            }
        }
        Err(CliError::Reported(code)) => ExitCode::from(code),
    }
}

fn report_cli_error(stderr: &mut impl Write, message: &str) -> io::Result<()> {
    writeln!(stderr, "{message}")?;
    stderr.flush()
}

#[cfg(test)]
mod tests {
    use super::{
        CliError, DIAGNOSTIC_SOURCE_LINE_MAX_BYTES, Expression, Instruction, Value, add_decimal,
        bounded_marked_line, bounded_safe_marked_line, compile_with_warnings, map,
        render_diagnostic, report_compile_diagnostics, safe_display, safe_display_path,
        write_warnings,
    };
    use std::cell::Cell;
    use std::io::{self, Write};
    #[cfg(unix)]
    use std::os::unix::ffi::OsStrExt;
    use std::path::Path;

    fn test_segments(text: &str, wide_character: Option<char>) -> Vec<(usize, usize, u8)> {
        text.char_indices()
            .map(|(start, character)| {
                (
                    start,
                    start + character.len_utf8(),
                    if Some(character) == wide_character {
                        2
                    } else {
                        1
                    },
                )
            })
            .collect()
    }

    #[test]
    fn cli_error_reporting_checks_write_and_flush() {
        struct FailingWriter {
            bytes: Vec<u8>,
            fail_on_flush: bool,
        }

        impl Write for FailingWriter {
            fn write(&mut self, data: &[u8]) -> io::Result<usize> {
                if !self.fail_on_flush {
                    self.bytes.extend_from_slice(&data[..data.len().min(4)]);
                    return Err(io::Error::other("write failed"));
                }
                self.bytes.extend_from_slice(data);
                Ok(data.len())
            }

            fn flush(&mut self) -> io::Result<()> {
                if self.fail_on_flush {
                    Err(io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        for fail_on_flush in [false, true] {
            let mut output = FailingWriter {
                bytes: Vec::new(),
                fail_on_flush,
            };
            let error = super::report_cli_error(&mut output, "failure").unwrap_err();
            assert_eq!(
                error.to_string(),
                if fail_on_flush {
                    "flush failed"
                } else {
                    "write failed"
                }
            );
            assert_eq!(
                output.bytes,
                if fail_on_flush {
                    b"failure\n".as_slice()
                } else {
                    b"fail".as_slice()
                }
            );
        }
    }

    #[test]
    fn warning_output_stops_on_write_or_flush_failure() {
        struct FailOnce {
            bytes: Vec<u8>,
            fail_flush: bool,
        }
        impl Write for FailOnce {
            fn write(&mut self, data: &[u8]) -> io::Result<usize> {
                if !self.fail_flush {
                    let count = data.len().min(3);
                    if !self.bytes.is_empty() {
                        return Err(io::Error::other("write failed"));
                    }
                    self.bytes.extend_from_slice(&data[..count]);
                    return Ok(count);
                }
                self.bytes.extend_from_slice(data);
                Ok(data.len())
            }
            fn flush(&mut self) -> io::Result<()> {
                if self.fail_flush {
                    Err(io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }
        for fail_flush in [false, true] {
            let produced = Cell::new(0);
            let diagnostics = ["first", "second"].into_iter().map(|message| {
                produced.set(produced.get() + 1);
                message.to_owned()
            });
            let mut output = FailOnce {
                bytes: Vec::new(),
                fail_flush,
            };
            let error = write_warnings(&mut output, diagnostics).unwrap_err();
            assert_eq!(
                error.to_string(),
                if fail_flush {
                    "flush failed"
                } else {
                    "write failed"
                }
            );
            assert_eq!(produced.get(), 1);
            assert_eq!(
                output.bytes,
                if fail_flush {
                    b"first\n".as_slice()
                } else {
                    b"fir".as_slice()
                }
            );
        }
    }

    #[test]
    fn missing_final_newline_preserves_execution_and_marks_incomplete_box_at_eof() {
        let valid = "[☕ = 0]\n[start]→[chirp(\"done\")]→[end]";
        let mut outputs = Vec::new();
        for ending in ["", "\n"] {
            let program =
                compile_with_warnings(&format!("{valid}{ending}"), &mut Vec::new()).unwrap();
            let mut output = Vec::new();
            assert_eq!(super::execute(&program, &mut output), Ok(0));
            outputs.push(output);
        }
        assert_eq!(outputs, [b"done\n".to_vec(), b"done\n".to_vec()]);

        let invalid = "[☕ = 0]\n[start]→[";
        for ending in ["", "\n"] {
            let error = match compile_with_warnings(&format!("{invalid}{ending}"), &mut Vec::new())
            {
                Err(error) => error,
                Ok(_) => panic!("incomplete box unexpectedly compiled"),
            };
            let super::CompileError::Map(map::MapError::Connections(diagnostics)) = error else {
                panic!("expected an incomplete-box diagnostic");
            };
            assert_eq!(diagnostics.len(), 1);
            let diagnostic = &diagnostics[0];
            assert_eq!((diagnostic.row, diagnostic.column), (2, 10));
            let rendered = render_diagnostic(
                Path::new("source.dso"),
                diagnostic.row,
                diagnostic.column,
                Some("[start]→["),
                "error",
                &diagnostic.message,
                &diagnostic.hint,
            );
            assert!(
                rendered.contains("  2 | [raw] \"[start]→[>><<\""),
                "{rendered}"
            );
        }
    }

    #[test]
    fn compile_diagnostics_stream_in_order_and_stop_on_write_or_flush_failure() {
        struct LimitedWriter {
            bytes: Vec<u8>,
            remaining: usize,
            fail_flush: bool,
        }

        impl Write for LimitedWriter {
            fn write(&mut self, data: &[u8]) -> io::Result<usize> {
                if self.remaining == 0 {
                    return Err(io::Error::other("write failed"));
                }
                let count = data.len().min(self.remaining);
                self.bytes.extend_from_slice(&data[..count]);
                self.remaining -= count;
                Ok(count)
            }

            fn flush(&mut self) -> io::Result<()> {
                if self.fail_flush {
                    Err(io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        let produced = Cell::new(0);
        let diagnostics = || {
            ["first", "second", "third"].into_iter().map(|message| {
                produced.set(produced.get() + 1);
                message.to_owned()
            })
        };
        let mut output = Vec::new();
        assert!(matches!(
            report_compile_diagnostics(&mut output, diagnostics()),
            CliError::Reported(2)
        ));
        assert_eq!(output, b"first\nsecond\nthird\n");
        assert_eq!(produced.get(), 3);

        produced.set(0);
        let mut output = LimitedWriter {
            bytes: Vec::new(),
            remaining: 8,
            fail_flush: false,
        };
        assert!(matches!(
            report_compile_diagnostics(&mut output, diagnostics()),
            CliError::Reported(1)
        ));
        assert_eq!(output.bytes, b"first\nse");
        assert_eq!(produced.get(), 2);

        produced.set(0);
        let mut output = LimitedWriter {
            bytes: Vec::new(),
            remaining: usize::MAX,
            fail_flush: true,
        };
        assert!(matches!(
            report_compile_diagnostics(&mut output, diagnostics()),
            CliError::Reported(1)
        ));
        assert_eq!(output.bytes, b"first\n");
        assert_eq!(produced.get(), 1);
    }

    #[test]
    fn diagnostic_marks_code_points_and_out_of_range_columns() {
        let line = "a☕e\u{301}🕷z";
        for (column, marked) in [
            (0, "a☕e\u{301}🕷z>><<"),
            (1, ">>a<<☕e\u{301}🕷z"),
            (2, "a>>☕<<e\u{301}🕷z"),
            (3, "a☕>>e<<\u{301}🕷z"),
            (4, "a☕e>>\u{301}<<🕷z"),
            (5, "a☕e\u{301}>>🕷<<z"),
            (6, "a☕e\u{301}🕷>>z<<"),
            (7, "a☕e\u{301}🕷z>><<"),
            (20, "a☕e\u{301}🕷z>><<"),
        ] {
            let result = render_diagnostic(
                Path::new("source.dso"),
                2,
                column,
                Some(line),
                "error",
                "bad",
                "hint",
            );
            let expected = format!(
                "{}:2:{column}: error: {}\n  location: line 2, column {column} (code-point offset, not display cells)\n  2 | {}\n  hint: {}",
                safe_display("source.dso"),
                safe_display("bad"),
                safe_display(marked),
                safe_display("hint")
            );
            assert_eq!(result, expected, "column {column}");
        }
        let empty = render_diagnostic(Path::new("source.dso"), 1, 1, Some(""), "error", "bad", "");
        let balanced = "a".repeat(300) + "x" + &"b".repeat(300);
        assert_eq!(
            bounded_marked_line(&balanced, 301),
            format!(
                "{}>>x<<{} [truncated: left]",
                "a".repeat(189),
                "b".repeat(300)
            ),
        );
        let left_only = "a".repeat(600) + "x";
        assert_eq!(
            bounded_marked_line(&left_only, 601),
            format!("{}>>x<< [truncated: left]", "a".repeat(489)),
        );
        let long = "a".repeat(600);
        let bounded = bounded_safe_marked_line(&long, 301).unwrap();
        assert!(bounded.len() <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert!(bounded.contains(">>a<<"));
        assert!(bounded.contains("[truncated:"));
        let eof_line = format!("[start]{}[", " ".repeat(600));
        let eof_marked = bounded_safe_marked_line(&eof_line, eof_line.chars().count() + 1).unwrap();
        assert_eq!(eof_marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert!(eof_marked.starts_with("[raw] \""));
        assert!(
            eof_marked.ends_with("[>><< [truncated: left]\""),
            "{eof_marked:?}"
        );
        assert!(empty.ends_with(&format!("  1 | {}", safe_display(">><<"))));
        assert!(!empty.contains("hint:"));
    }

    #[test]
    fn diagnostic_omits_overlong_combining_cluster_instead_of_splitting_it() {
        let cluster = format!("a{}", "\u{0301}".repeat(300));
        let rendered = render_diagnostic(
            Path::new("source.dso"),
            1,
            1,
            Some(&cluster),
            "error",
            "bad",
            "",
        );
        assert!(rendered.contains("location: line 1, column 1"));
        assert!(rendered.contains("source context omitted: cannot safely bound this line"));
        assert!(!rendered.contains("\n  1 | "));
    }

    #[test]
    fn safe_marked_line_omits_long_combining_cluster_in_context() {
        let cluster = format!("e{}", "\u{0301}".repeat(300));
        assert_eq!(cluster.len(), 601);
        let left_line = format!("{}{}x", "a".repeat(300), cluster);
        let left_full = format!("[raw] \"{}{}>>x<<\"", "a".repeat(300), cluster);
        assert!(left_full.len() > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert!(bounded_safe_marked_line(&left_line, left_line.chars().count()).is_none());

        let right_line = format!("x{}{}", cluster, "b".repeat(300));
        let right_full = format!("[raw] \">>x<<{}{}\"", cluster, "b".repeat(300));
        assert!(right_full.len() > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert!(bounded_safe_marked_line(&right_line, 1).is_none());
    }

    #[test]
    fn safe_marked_line_escaped_boundaries_are_511_512_and_513_bytes() {
        for (expected_size, padding) in [(511, 496), (512, 497)] {
            let line = format!("{}{}x", "\"", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            assert_eq!(
                marked,
                format!("[raw] \"\\\"{}>>x<<\"", "a".repeat(padding))
            );
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let line = format!("{}\"x", "a".repeat(498));
        let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
        let expected = format!("[raw] \"{}\\\">>x<< [truncated: left]\"", "a".repeat(479));
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_escaped_target_boundaries_are_511_512_and_513_bytes() {
        let marker = ">>\\u{0009}<<";
        for (expected_size, padding) in [(511, 487), (512, 488)] {
            let line = format!("{}\t", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[escaped] \"{}{}\"", "a".repeat(padding), marker);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let line = format!("{}\t", "a".repeat(489));
        let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
        let expected = format!(
            "[escaped] \"{}{} [truncated: left]\"",
            "a".repeat(470),
            marker
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_eof_after_escaped_context_boundaries() {
        for (expected_size, padding) in [(511, 487), (512, 488)] {
            let line = format!("{}\t", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
            let expected = format!("[escaped] \"{}\\u{{0009}}>><<\"", "a".repeat(padding));
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let line = format!("{}\t", "a".repeat(489));
        let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
        let full = format!("[escaped] \"{}\\u{{0009}}>><<\"", "a".repeat(489));
        assert_eq!(full.len(), 513);
        let expected = format!(
            "[escaped] \"{}\\u{{0009}}>><< [truncated: left]\"",
            "a".repeat(470)
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_eof_after_quote_and_backslash_boundaries() {
        let escaped_tail = "\\\"\\\\";
        for (expected_size, padding) in [(511, 495), (512, 496)] {
            let line = format!("{}\"\\", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
            let expected = format!("[raw] \"{}{}>><<\"", "a".repeat(padding), escaped_tail);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let line = format!("{}\"\\", "a".repeat(497));
        let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
        let full = format!("[raw] \"{}{}>><<\"", "a".repeat(497), escaped_tail);
        assert_eq!(full.len(), 513);
        let expected = format!(
            "[raw] \"{}{}>><< [truncated: left]\"",
            "a".repeat(478),
            escaped_tail
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_multibyte_boundaries_never_truncates_unsafely() {
        for (expected_size, padding) in [(511, 495), (512, 496)] {
            let line = format!("{}漢x", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[raw] \"{}漢>>x<<\"", "a".repeat(padding));
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}漢x", "a".repeat(497));
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_combines_multibyte_and_escaped_boundaries() {
        for (expected_size, padding) in [(511, 491), (512, 492)] {
            let line = format!("{}漢\"\\x", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[raw] \"{}漢\\\"\\\\>>x<<\"", "a".repeat(padding));
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}漢\"\\x", "a".repeat(493));
        let full = format!("[raw] \"{}漢\\\"\\\\>>x<<\"", "a".repeat(493));
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_multibyte_with_escaped_tab_boundaries() {
        let marker = ">>\\u{0009}<<";
        for (expected_size, padding) in [(511, 484), (512, 485)] {
            let line = format!("{}漢\t", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[escaped] \"{}漢{}\"", "a".repeat(padding), marker);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}漢\t", "a".repeat(486));
        let full = format!("[escaped] \"{}漢{}\"", "a".repeat(486), marker);
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_combining_cluster_with_escaped_quote_backslash_boundaries() {
        let cluster = "e\u{0301}";
        for (expected_size, padding) in [(511, 491), (512, 492)] {
            let line = format!("{}{}\"\\x", "a".repeat(padding), cluster);
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[raw] \"{}{}\\\"\\\\>>x<<\"", "a".repeat(padding), cluster);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}{}\"\\x", "a".repeat(493), cluster);
        let full = format!("[raw] \"{}{}\\\"\\\\>>x<<\"", "a".repeat(493), cluster);
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_combining_cluster_with_escaped_tab_boundaries() {
        let cluster = "e\u{0301}";
        let marker = ">>\\u{0009}<<";
        for (expected_size, padding) in [(511, 484), (512, 485)] {
            let line = format!("{}{}\t", "a".repeat(padding), cluster);
            let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
            let expected = format!("[escaped] \"{}{}{}\"", "a".repeat(padding), cluster, marker);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}{}\t", "a".repeat(486), cluster);
        let full = format!("[escaped] \"{}{}{}\"", "a".repeat(486), cluster, marker);
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
    }

    #[test]
    fn safe_marked_line_bidi_escape_with_multibyte_boundaries() {
        let controls = [
            ('\u{061c}', "061C"),
            ('\u{200e}', "200E"),
            ('\u{200f}', "200F"),
            ('\u{202a}', "202A"),
            ('\u{202b}', "202B"),
            ('\u{202c}', "202C"),
            ('\u{202d}', "202D"),
            ('\u{202e}', "202E"),
            ('\u{2066}', "2066"),
            ('\u{2067}', "2067"),
            ('\u{2068}', "2068"),
            ('\u{2069}', "2069"),
        ];
        for (control, code) in controls {
            let escaped = format!("\\u{{{code}}}");
            for (expected_size, padding) in [(511, 483), (512, 484)] {
                let line = format!("{}漢{control}x", "a".repeat(padding));
                let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
                let expected = format!("[escaped] \"{}漢{}>>x<<\"", "a".repeat(padding), escaped);
                assert_eq!(marked, expected, "U+{code}");
                assert_eq!(marked.len(), expected_size, "U+{code}");
                assert!(!marked.contains(control), "U+{code}");
                assert!(!marked.contains("[truncated:"), "U+{code}");
            }

            let over_limit = format!("{}漢{control}x", "a".repeat(485));
            let full = format!("[escaped] \"{}漢{}>>x<<\"", "a".repeat(485), escaped);
            assert_eq!(full.len(), 513, "U+{code}");
            assert!(
                bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none(),
                "U+{code}"
            );
        }
    }

    #[test]
    fn safe_marked_line_bidi_target_with_multibyte_boundaries() {
        let controls = [
            ('\u{061c}', "061C"),
            ('\u{200e}', "200E"),
            ('\u{200f}', "200F"),
            ('\u{202a}', "202A"),
            ('\u{202b}', "202B"),
            ('\u{202c}', "202C"),
            ('\u{202d}', "202D"),
            ('\u{202e}', "202E"),
            ('\u{2066}', "2066"),
            ('\u{2067}', "2067"),
            ('\u{2068}', "2068"),
            ('\u{2069}', "2069"),
        ];
        for (control, code) in controls {
            let marker = format!(">>\\u{{{code}}}<<");
            for (expected_size, padding) in [(511, 484), (512, 485)] {
                let line = format!("{}漢{control}", "a".repeat(padding));
                let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
                let expected = format!("[escaped] \"{}漢{}\"", "a".repeat(padding), marker);
                assert_eq!(marked, expected, "U+{code}");
                assert_eq!(marked.len(), expected_size, "U+{code}");
                assert!(!marked.contains(control), "U+{code}");
                assert!(!marked.contains("[truncated:"), "U+{code}");
            }

            let over_limit = format!("{}漢{control}", "a".repeat(486));
            let full = format!("[escaped] \"{}漢{}\"", "a".repeat(486), marker);
            assert_eq!(full.len(), 513, "U+{code}");
            assert!(
                bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none(),
                "U+{code}"
            );
        }
    }

    #[test]
    fn safe_marked_line_line_separator_targets_with_multibyte_boundaries() {
        for (character, escaped) in [('\u{2028}', "\\u{2028}"), ('\u{2029}', "\\u{2029}")] {
            let marker = format!(">>{escaped}<<");
            for (expected_size, padding) in [(511, 484), (512, 485)] {
                let line = format!("{}漢{character}", "a".repeat(padding));
                let marked = bounded_safe_marked_line(&line, line.chars().count()).unwrap();
                let expected = format!("[escaped] \"{}漢{}\"", "a".repeat(padding), marker);
                assert_eq!(marked, expected);
                assert_eq!(marked.len(), expected_size);
                assert!(!marked.contains(character));
                assert!(!marked.contains("[truncated:"));
            }

            let over_limit = format!("{}漢{character}", "a".repeat(486));
            let full = format!("[escaped] \"{}漢{}\"", "a".repeat(486), marker);
            assert_eq!(full.len(), 513);
            assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count()).is_none());
        }
    }

    #[test]
    fn safe_marked_line_eof_multibyte_context_boundaries() {
        for (expected_size, padding) in [(511, 496), (512, 497)] {
            let line = format!("{}漢", "a".repeat(padding));
            let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
            let expected = format!("[raw] \"{}漢>><<\"", "a".repeat(padding));
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(!marked.contains("[truncated:"));
        }

        let over_limit = format!("{}漢", "a".repeat(498));
        let full = format!("[raw] \"{}漢>><<\"", "a".repeat(498));
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count() + 1).is_none());
    }

    #[test]
    fn safe_marked_line_eof_after_combining_sequence_boundaries() {
        let cluster = format!("e{}", "\u{0301}".repeat(30));
        assert_eq!(cluster.len(), 61);
        for (expected_size, padding) in [(511, 438), (512, 439)] {
            let line = format!("{}{}", "a".repeat(padding), cluster);
            let marked = bounded_safe_marked_line(&line, line.chars().count() + 1).unwrap();
            let expected = format!("[raw] \"{}{}>><<\"", "a".repeat(padding), cluster);
            assert_eq!(marked, expected);
            assert_eq!(marked.len(), expected_size);
            assert!(marked.ends_with(&format!("{cluster}>><<\"")));
        }

        let over_limit = format!("{}{}", "a".repeat(440), cluster);
        let full = format!("[raw] \"{}{}>><<\"", "a".repeat(440), cluster);
        assert_eq!(full.len(), 513);
        assert!(bounded_safe_marked_line(&over_limit, over_limit.chars().count() + 1).is_none());
    }

    #[test]
    fn safe_marked_line_combining_cluster_adjacent_to_marker_boundaries() {
        let cluster = format!("e{}", "\u{0301}".repeat(30));
        assert_eq!(cluster.len(), 61);
        for (expected_size, padding) in [(511, 437), (512, 438)] {
            let left_line = format!("{}{}x", "a".repeat(padding), cluster);
            let left_marked =
                bounded_safe_marked_line(&left_line, left_line.chars().count()).unwrap();
            let left_expected = format!("[raw] \"{}{}>>x<<\"", "a".repeat(padding), cluster);
            assert_eq!(left_marked, left_expected);
            assert_eq!(left_marked.len(), expected_size);
            assert!(!left_marked.contains("[truncated:"));

            let right_line = format!("x{}{}", cluster, "b".repeat(padding));
            let right_marked = bounded_safe_marked_line(&right_line, 1).unwrap();
            let right_expected = format!("[raw] \">>x<<{}{}\"", cluster, "b".repeat(padding));
            assert_eq!(right_marked, right_expected);
            assert_eq!(right_marked.len(), expected_size);
            assert!(!right_marked.contains("[truncated:"));
        }

        let over_limit_left = format!("{}{}x", "a".repeat(439), cluster);
        let over_limit_right = format!("x{}{}", cluster, "b".repeat(439));
        let full_left = format!("[raw] \"{}{}>>x<<\"", "a".repeat(439), cluster);
        let full_right = format!("[raw] \">>x<<{}{}\"", cluster, "b".repeat(439));
        assert_eq!(full_left.len(), 513);
        assert_eq!(full_right.len(), 513);
        assert!(
            bounded_safe_marked_line(&over_limit_left, over_limit_left.chars().count()).is_none()
        );
        assert!(bounded_safe_marked_line(&over_limit_right, 1).is_none());
    }

    #[test]
    fn safe_marked_line_label_tracks_only_the_visible_excerpt() {
        let omitted_left_tab = format!("\t{}x{}", "a".repeat(300), "b".repeat(300));
        let raw_excerpt = bounded_safe_marked_line(&omitted_left_tab, 303).unwrap();
        let expected_raw = format!(
            "[raw] \"{}x>>b<<{} [truncated: left]\"",
            "a".repeat(181),
            "b".repeat(299)
        );
        assert_eq!(raw_excerpt, expected_raw);
        assert_eq!(raw_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);

        let visible_tab = format!("{}\t{}", "a".repeat(300), "b".repeat(300));
        let escaped_excerpt = bounded_safe_marked_line(&visible_tab, 303).unwrap();
        let expected_escaped = format!(
            "[escaped] \"{}\\u{{0009}}b>>b<<{} [truncated: left]\"",
            "a".repeat(170),
            "b".repeat(298)
        );
        assert_eq!(escaped_excerpt, expected_escaped);
        assert_eq!(escaped_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);

        let omitted_right_tab = format!("{}x{}\t", "a".repeat(300), "b".repeat(300));
        let raw_excerpt = bounded_safe_marked_line(&omitted_right_tab, 303).unwrap();
        let expected_raw = format!(
            "[raw] \"{}xb>>b<<{} [truncated: right]\"",
            "a".repeat(300),
            "b".repeat(178)
        );
        assert_eq!(raw_excerpt, expected_raw);
        assert_eq!(raw_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_two_sided_truncation_label_and_marker() {
        let omitted_tab = format!("\t{}x{}", "a".repeat(600), "b".repeat(600));
        let raw_excerpt = bounded_safe_marked_line(&omitted_tab, 602).unwrap();
        let expected_raw = format!(
            "[raw] \"{}>>x<<{} [truncated: left,right]\"",
            "a".repeat(238),
            "b".repeat(237)
        );
        assert_eq!(raw_excerpt, expected_raw);
        assert_eq!(raw_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);

        let marked_tab = format!("{}\t{}", "a".repeat(600), "b".repeat(600));
        let escaped_excerpt = bounded_safe_marked_line(&marked_tab, 601).unwrap();
        let expected_escaped = format!(
            "[escaped] \"{}>>\\u{{0009}}<<{} [truncated: left,right]\"",
            "a".repeat(232),
            "b".repeat(232)
        );
        assert_eq!(escaped_excerpt, expected_escaped);
        assert_eq!(escaped_excerpt.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_marked_line_maximizes_context_before_balancing() {
        let line = format!("{}X{}", "a".repeat(300), "b".repeat(300));
        let marked = bounded_safe_marked_line(&line, 301).unwrap();
        let expected = format!(
            "[raw] \"{}>>X<<{} [truncated: left]\"",
            "a".repeat(181),
            "b".repeat(300)
        );
        let balanced = format!(
            "[raw] \"{}>>X<<{} [truncated: left,right]\"",
            "a".repeat(237),
            "b".repeat(237)
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
        assert_eq!(balanced.len(), 511);
        assert!(181 + 300 > 237 + 237);
    }

    #[test]
    fn safe_marked_line_matches_exhaustive_reference_candidates() {
        fn reference(line: &str, column: usize) -> Option<String> {
            let chars: Vec<char> = line.chars().collect();
            let index = if column == 0 {
                chars.len()
            } else {
                (column - 1).min(chars.len())
            };
            let at_end = index == chars.len();
            let left = &chars[..index];
            let target = if at_end { None } else { Some(chars[index]) };
            let right_start = index + usize::from(!at_end);
            let right = &chars[right_start..];
            let escape = |ch: char| match ch {
                '\t' => "\\u{0009}".to_string(),
                '\u{0001}' => "\\u{0001}".to_string(),
                '"' => "\\\"".to_string(),
                '\\' => "\\\\".to_string(),
                _ => ch.to_string(),
            };
            let mut candidates = Vec::new();
            for omitted_left in 0..=left.len() {
                for omitted_right in 0..=right.len() {
                    let left_chars = &left[omitted_left..];
                    let right_chars = &right[..right.len() - omitted_right];
                    let truncated_left = omitted_left > 0;
                    let truncated_right = omitted_right > 0;
                    let suffix = match (truncated_left, truncated_right) {
                        (true, true) => " [truncated: left,right]",
                        (true, false) => " [truncated: left]",
                        (false, true) => " [truncated: right]",
                        (false, false) => "",
                    };
                    let visible_escape = |ch| matches!(ch, '\t' | '\u{0001}');
                    let has_visible_escape = left_chars.iter().any(|&ch| visible_escape(ch))
                        || target.is_some_and(visible_escape)
                        || right_chars.iter().any(|&ch| visible_escape(ch));
                    let label = if has_visible_escape {
                        "[escaped]"
                    } else {
                        "[raw]"
                    };
                    let left_text: String = left_chars.iter().map(|&ch| escape(ch)).collect();
                    let target_text = target.map(escape).unwrap_or_default();
                    let right_text: String = right_chars.iter().map(|&ch| escape(ch)).collect();
                    let rendered =
                        format!("{label} \"{left_text}>>{target_text}<<{right_text}{suffix}\"");
                    if rendered.len() <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES {
                        let left_bytes: usize = left_chars.iter().map(|&ch| escape(ch).len()).sum();
                        let right_bytes: usize =
                            right_chars.iter().map(|&ch| escape(ch).len()).sum();
                        candidates.push((
                            (
                                -((left_bytes + right_bytes) as isize),
                                left_bytes.abs_diff(right_bytes),
                                -(left_bytes as isize),
                            ),
                            rendered,
                        ));
                    }
                }
            }
            candidates
                .into_iter()
                .min_by_key(|candidate| candidate.0)
                .map(|candidate| candidate.1)
        }

        let cases = [
            (
                format!("\t{}\"\\x{}", "a".repeat(268), "b".repeat(270)),
                272,
            ),
            (format!("{}\t{}", "a".repeat(270), "b".repeat(270)), 271),
            (
                format!("{}e\u{0301}\u{0001}{}", "a".repeat(12), "b".repeat(12)),
                13,
            ),
        ];
        for (line, column) in cases {
            assert_eq!(
                bounded_safe_marked_line(&line, column),
                reference(&line, column),
                "column={column}"
            );
        }
    }

    #[test]
    fn safe_marked_line_handles_very_long_ascii_context() {
        let line = format!("{}X{}", "a".repeat(100_000), "b".repeat(100_000));
        let marked = bounded_safe_marked_line(&line, 100_001).unwrap();
        let expected = format!(
            "[raw] \"{}>>X<<{} [truncated: left,right]\"",
            "a".repeat(238),
            "b".repeat(237)
        );
        assert_eq!(marked, expected);
        assert_eq!(marked.len(), DIAGNOSTIC_SOURCE_LINE_MAX_BYTES);
    }

    #[test]
    fn safe_display_escapes_controls_bidi_and_quotes_without_ambiguity() {
        assert_eq!(
            safe_display("literal \\u{001B}"),
            "[raw] \"literal \\\\u{001B}\""
        );
        assert_eq!(safe_display("\u{1b}"), "[escaped] \"\\u{001B}\"");
        assert_eq!(
            safe_display("\"\\\t\u{202e}\u{200b}\u{feff}"),
            "[escaped] \"\\\"\\\\\\u{0009}\\u{202E}\\u{200B}\\u{FEFF}\""
        );
        assert_eq!(
            safe_display("\u{061c}\u{200e}\u{200f}\u{2028}\u{2029}\u{2066}\u{2069}"),
            "[escaped] \"\\u{061C}\\u{200E}\\u{200F}\\u{2028}\\u{2029}\\u{2066}\\u{2069}\""
        );
        let controls: String = (0..=0x1f)
            .chain(std::iter::once(0x7f))
            .chain(0x80..=0x9f)
            .filter_map(char::from_u32)
            .collect();
        let expected: String = controls
            .chars()
            .map(|ch| format!("\\u{{{:04X}}}", ch as u32))
            .collect();
        assert_eq!(safe_display(&controls), format!("[escaped] \"{expected}\""));
    }

    #[cfg(unix)]
    #[test]
    fn safe_display_path_escapes_invalid_utf8_bytes() {
        let path = Path::new(std::ffi::OsStr::from_bytes(b"caf\xc3\xa9-\xff\xe2\x82"));
        assert_eq!(
            safe_display_path(path),
            "[escaped] \"café-\\xFF\\xE2\\x82\""
        );
    }

    #[test]
    fn safe_display_covers_exact_bidi_control_set() {
        let bidi_controls = [
            0x061c, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2066, 0x2067, 0x2068,
            0x2069,
        ];
        let text: String = bidi_controls
            .iter()
            .filter_map(|&codepoint| char::from_u32(codepoint))
            .collect();
        let expected: String = bidi_controls
            .iter()
            .map(|codepoint| format!("\\u{{{codepoint:04X}}}"))
            .collect();
        assert_eq!(safe_display(&text), format!("[escaped] \"{expected}\""));
        assert_eq!(
            safe_display("\u{200c}\u{200d}\u{2065}\u{206a}"),
            "[raw] \"\u{200c}\u{200d}\u{2065}\u{206a}\""
        );
    }

    #[test]
    fn diagnostic_escapes_external_filename_and_hint_controls() {
        let rendered = super::render_diagnostic(
            Path::new("source\u{202e}\u{feff}.dso"),
            1,
            1,
            Some("// \u{200b}"),
            "error",
            "bad",
            "hint\u{2028}\u{2029}\u{feff}",
        );
        assert!(
            rendered
                .contains("[escaped] \"source\\u{202E}\\u{FEFF}.dso\":1:1: error: [raw] \"bad\"")
        );
        assert!(rendered.contains("[escaped] \">>/<</ \\u{200B}\""));
        assert!(rendered.contains("hint: [escaped] \"hint\\u{2028}\\u{2029}\\u{FEFF}\""));
    }

    fn compile(source: &str) -> Result<Vec<Instruction>, String> {
        let program = super::compile(source)?;
        let mut nodes: Vec<_> = program.nodes.into_iter().map(Some).collect();
        let mut current = program.start;
        let mut instructions = Vec::new();
        loop {
            let node = nodes[current].take().ok_or("repeated node")?;
            match node.kind {
                map::BoxKind::Start => {}
                map::BoxKind::End => break,
                map::BoxKind::Instruction(instruction) => instructions.push(instruction),
                _ => return Err("not a linear path".into()),
            }
            current = node.exits[0].ok_or("missing path")?;
        }
        Ok(instructions)
    }

    fn text_outputs(source: &str) -> Vec<String> {
        compile(source)
            .unwrap()
            .into_iter()
            .map(|instruction| match instruction {
                Instruction::ChirpText(text) => text,
                other => panic!("unexpected instruction: {other:?}"),
            })
            .collect()
    }

    #[test]
    fn compiles_existing_fixture() {
        let source = include_str!("../../compat-tests/materials/hello.dso");
        assert_eq!(text_outputs(source), ["Hello, World!"]);
        let vertical = include_str!("../../compat-tests/materials/hello_vertical.dso");
        assert_eq!(text_outputs(vertical), ["Hello, World!"]);
    }

    #[test]
    fn experimental_numeric_functions_run_with_nested_calls() {
        let call_without_flag = "[☕ = 0]\n[start]→[answer = add(20, 22)]→[chirp(answer)]→[end]";
        assert!(super::compile_with_warnings(call_without_flag, &mut Vec::new()).is_err());

        let source = "[☕ = 0]\n\
function twice(value) returns\n\
[function start]→[result = add(value, value)]→[return result]\n\
function add(left, right) returns\n\
[function start]→[return left + right]\n\
[start]→[answer = twice(21)]→[chirp(answer)]→[end]";
        assert!(super::compile_with_warnings(source, &mut Vec::new()).is_err());

        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let mut output = Vec::new();
        assert_eq!(
            super::execute_with_camera(&program, &mut output, None, Path::new("<source>"), false,),
            Ok(0)
        );
        assert_eq!(output, b"42\n");
    }

    #[test]
    fn experimental_numeric_function_recursion_uses_the_python_depth_limit() {
        let source = "[☕ = 0]\n\
function recur(n) returns\n\
[function start]→[value = recur(n)]→[return value]\n\
[start]→[answer = recur(0)]→[end]";
        let program = super::compile_with_options(source, &mut Vec::new(), None, true).unwrap();
        let error = super::execute_with_camera(
            &program,
            &mut Vec::new(),
            None,
            Path::new("<source>"),
            false,
        )
        .unwrap_err();
        assert!(error.1.contains("function call depth exceeds 256"));
    }

    #[test]
    fn experimental_display_coordinates_count_wide_box_cells() {
        let source = format!(
            "[☕ = 0]\n[start]→[chirp(\"漢\")]\n{}↓\n{}[end]",
            " ".repeat(20),
            " ".repeat(20),
        );
        let legacy_error = match super::compile(&source) {
            Err(error) => error,
            Ok(_) => panic!("legacy coordinates unexpectedly accepted the vertical path"),
        };
        assert!(
            legacy_error.contains("Unicode cell alignment"),
            "{legacy_error}"
        );

        let measure = |text: &str| Ok(test_segments(text, Some('漢')));
        let program =
            super::compile_with_display_width(&source, &mut Vec::new(), Some(&measure)).unwrap();
        let mut output = Vec::new();
        super::execute(&program, &mut output).unwrap();
        assert_eq!(output, "漢\n".as_bytes());
    }

    #[test]
    fn unknown_display_width_preserves_codepoints_without_source_context() {
        let source = "[☕ = 0]\n[start]→[chirp(\"🏴\u{e0067}\u{e0062}\")]→[end]";
        let mut warnings = Vec::new();
        let error = super::compile_with_display_width(
            source,
            &mut warnings,
            Some(&|text: &str| {
                if text.contains('🏴') {
                    Err("unsupported cluster".into())
                } else {
                    Ok(test_segments(text, None))
                }
            }),
        )
        .err()
        .expect("expected an unknown display width diagnostic");
        let super::CompileError::Map(super::map::MapError::Connections(diagnostics)) = error else {
            panic!("expected an unknown display width diagnostic");
        };
        assert_eq!(diagnostics.len(), 1);
        let diagnostic = &diagnostics[0];
        let rendered = super::render_diagnostic(
            std::path::Path::new("source.dso"),
            diagnostic.row,
            diagnostic.column,
            None,
            "error",
            &diagnostic.message,
            &diagnostic.hint,
        );
        assert!(rendered.contains(":2:9: error:"), "{rendered}");
        assert!(rendered.contains("U+1F3F4 U+E0067 U+E0062"), "{rendered}");
        assert!(!rendered.contains("  2 | "), "{rendered}");
        assert!(!rendered.contains(">>"), "{rendered}");
        assert!(!rendered.contains("source context omitted"), "{rendered}");
    }

    #[test]
    fn unknown_display_width_codepoint_list_is_bounded_and_ordered() {
        let source = format!(
            "[☕ = 0]\n[start]→[chirp(\"{}\")]→[end]",
            "\u{e000}".repeat(10)
        );
        let mut warnings = Vec::new();
        let error = super::compile_with_display_width(
            &source,
            &mut warnings,
            Some(&|text: &str| {
                if text.contains('\u{e000}') {
                    Err("unsupported cluster".into())
                } else {
                    Ok(test_segments(text, None))
                }
            }),
        )
        .err()
        .expect("expected an unknown display width diagnostic");
        let super::CompileError::Map(super::map::MapError::Connections(diagnostics)) = error else {
            panic!("expected an unknown display width diagnostic");
        };
        assert_eq!(diagnostics.len(), 1);
        assert_eq!(
            diagnostics[0].message,
            format!(
                "cannot determine display width for instruction box \
                 (U+005B U+0063 U+0068 U+0069 U+0072 U+0070 U+0028 U+0022 {} \
                 ... (+5 more)): unsupported cluster",
                ["U+E000"; 8].join(" ")
            )
        );
    }

    #[test]
    fn unknown_display_width_reports_unicode_category_reason() {
        for (character, reason) in [
            ("\u{378}", "unassigned code point U+0378"),
            ("\u{e000}", "private-use code point U+E000"),
            ("\u{fdd0}", "noncharacter U+FDD0"),
            (
                "\u{378}\u{fe0f}",
                "unassigned code point U+0378; undefined variation U+0378 U+FE0F",
            ),
        ] {
            let source = format!("[☕ = 0]\n[start]→[chirp(\"{character}\")]→[end]");
            let mut warnings = Vec::new();
            let error = super::compile_with_display_width(
                &source,
                &mut warnings,
                Some(&|text: &str| {
                    if text.contains(character) {
                        Err(reason.into())
                    } else {
                        Ok(test_segments(text, None))
                    }
                }),
            )
            .err()
            .expect("expected an unknown display width diagnostic");
            let super::CompileError::Map(super::map::MapError::Connections(diagnostics)) = error
            else {
                panic!("expected an unknown display width diagnostic");
            };
            assert_eq!(diagnostics.len(), 1);
            assert_eq!((diagnostics[0].row, diagnostics[0].column), (2, 9));
            assert!(diagnostics[0].message.contains(reason));
            for ch in character.chars() {
                assert!(
                    diagnostics[0]
                        .message
                        .contains(&format!("U+{:04X}", ch as u32))
                );
            }
        }
    }

    #[test]
    fn spidercam_display_mode_notice_is_shown_once() {
        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        let mut output = Vec::new();
        let mut observations = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut camera = super::SpiderCam {
            output: &mut observations,
            input: &mut input,
            step: false,
            display_mode_notice_pending: true,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        assert_eq!(
            super::execute_with_camera(
                &program,
                &mut output,
                Some(&mut camera),
                std::path::Path::new("source.dso"),
                false,
            )
            .unwrap(),
            0
        );
        let transcript = String::from_utf8(observations).unwrap();
        assert_eq!(
            transcript
                .matches("[SpiderCam] Note: display coordinates use experimental width data;")
                .count(),
            1
        );
        assert!(transcript.contains("terminal rendering may differ"));
        assert_eq!(output, b"1\n");
    }

    #[test]
    fn compiles_vertical_with_escapes_and_padding() {
        let source = "\u{feff}[☕ = 0]\r\n// comment\r\n[start]  \r\n↓ \r\n[chirp(\"🕷\\n\\\"\")] \r\n↓\r\n[end]\r\n// end\r\n";
        assert_eq!(text_outputs(source), ["🕷\n\""]);
    }

    #[test]
    fn handles_bom_crlf_comments_and_escapes() {
        let source =
            "\u{feff}[☕ = 00010]\r\n// comment\r\n[start]→[chirp(\"🕷\\n\\t\\\\\\\"\")]→[end]\r\n";
        assert_eq!(text_outputs(source), ["🕷\n\t\\\""]);
    }

    #[test]
    fn handles_unicode_escapes_and_python_spacing() {
        let source = include_str!("../tests/fixtures/unicode_escapes.dso");
        assert_eq!(text_outputs(source), ["🕷 ☕ \u{10ffff}"]);
        assert_eq!(
            text_outputs("[☕  =  0 ]\n[start]→[chirp(\"\\u{0}\\u{D7ff}\\u{E000}\")]→[end]"),
            ["\0\u{d7ff}\u{e000}"]
        );
    }

    #[test]
    fn compiles_multiple_chirps_without_splitting_string_contents() {
        let source = include_str!("../tests/fixtures/multiple_chirps.dso");
        assert_eq!(text_outputs(source), ["first", "→[end]", "", "last"]);
    }

    #[test]
    fn compiles_multiple_vertical_chirps() {
        let source = include_str!("../tests/fixtures/multiple_vertical.dso");
        assert_eq!(text_outputs(source), ["first", "↓[end]", "", "last"]);
    }

    #[test]
    fn compiles_assignments_and_variable_reads() {
        let source = include_str!("../../compat-tests/materials/straight.dso");
        assert_eq!(
            compile(source).unwrap(),
            [
                Instruction::Assign(
                    "count".into(),
                    Expression::Value(Value::Integer("0".into()))
                ),
                Instruction::ChirpValue(Value::Variable("count".into()))
            ]
        );
        let source =
            "[☕ = 0]\n[start]→[web n = 0001234567890123456789012345678901234]→[chirp(n)]→[end]";
        assert_eq!(
            compile(source).unwrap()[0],
            Instruction::Assign(
                "n".into(),
                Expression::Value(Value::Integer("1234567890123456789012345678901234".into()))
            )
        );
    }

    #[test]
    fn compiles_variable_copies_and_numeric_chirps() {
        let source = "[☕ = 0]\n[start]→[web copy = original]→[chirp(00042)]→[end]";
        assert_eq!(
            compile(source).unwrap(),
            [
                Instruction::Assign(
                    "copy".into(),
                    Expression::Value(Value::Variable("original".into()))
                ),
                Instruction::ChirpValue(Value::Integer("42".into()))
            ]
        );
    }

    #[test]
    fn compiles_connected_horizontal_wires() {
        let source = include_str!("../tests/fixtures/horizontal_wires.dso");
        assert_eq!(compile(source).unwrap().len(), 4);
    }

    #[test]
    fn compiles_vertical_wires_between_boxes() {
        let source = include_str!("../tests/fixtures/vertical_wires.dso");
        assert_eq!(compile(source).unwrap().len(), 4);
    }

    #[test]
    fn compiles_vertical_paths_at_different_box_columns() {
        let source = include_str!("../tests/fixtures/vertical_offsets.dso");
        assert_eq!(compile(source).unwrap().len(), 4);
        assert_eq!(
            text_outputs("[☕ = 0]\n[start]\n ↓\n[chirp(\"x\")]\n↓\n[end]"),
            ["x"]
        );
        assert_eq!(
            text_outputs("[☕ = 0]\n[start]\n      ↓\n[chirp(\"線\")]\n       ↓\n    [end]"),
            ["線"]
        );
    }

    #[test]
    fn compiles_horizontal_and_vertical_segments() {
        let source = include_str!("../tests/fixtures/mixed_path.dso");
        assert_eq!(compile(source).unwrap().len(), 4);
    }

    #[test]
    fn compares_large_decimal_values_and_conditions() {
        use super::{evaluate_condition, parse_condition};
        let mut variables = std::collections::HashMap::new();
        variables.insert("n".into(), "10000000000000000000000000000000000".into());
        for (condition, expected) in [
            ("true", true),
            ("false", false),
            ("1 < 2", true),
            ("2 <= 2", true),
            ("3 > 2", true),
            ("3 >= 3", true),
            ("2 == 2", true),
            ("1 != 2", true),
            ("2 < 1", false),
            ("n > 9999999999999999999999999999999999", true),
            ("n == n", true),
        ] {
            assert_eq!(
                evaluate_condition(&parse_condition(condition).unwrap(), &variables).unwrap(),
                expected,
                "{condition}"
            );
        }
        for condition in ["1", "1 < 2 < 3", "true and false", "1 + 1 == 2", "1 ! 2"] {
            assert!(parse_condition(condition).is_err(), "{condition}");
        }
        assert!(evaluate_condition(&parse_condition("missing > 0").unwrap(), &variables).is_err());
    }

    #[test]
    fn typo_suggestions_use_only_initialized_variables() {
        let prefix = "[☕ = 0]\n[start]→[web count = 0]→";
        for expression in [
            "chirp(coutn)",
            "web total = coutn",
            "total = 1 + coutn",
            "total = coutn + 1",
        ] {
            let source = format!("{prefix}[{expression}]→[end]");
            let program = super::compile(&source).unwrap();
            let error = super::execute(&program, &mut Vec::new()).unwrap_err();
            assert!(
                error.1.contains("Did you mean: count?"),
                "{expression}: {error:?}"
            );
        }
        for kind in ["if", "while"] {
            for condition in ["coutn < 3", "1 < coutn"] {
                let source = format!(
                    "{prefix}[{kind} ({condition})]─[true]→[end]\n                        │\n                        [false]\n                        ↓\n                        [end]"
                );
                let program = super::compile(&source).unwrap();
                let error = super::execute(&program, &mut Vec::new()).unwrap_err();
                assert!(
                    error.1.contains("Did you mean: count?"),
                    "{kind} {condition}: {error:?}"
                );
                assert!(!error.1.contains("caffeine exhausted"));
            }
        }
        for source in [
            "[☕ = 0]\n[start]→[chirp(coutn)]→[web count = 0]→[end]",
            "[☕ = 0]\n[start]→[chirp(coutn)]→[end]\n[web count = 0]→[end]",
            "[☕ = 0]\n[start]→[web banana = 0]→[chirp(coutn)]→[end]",
            "[☕ = 0]\n[start]→[web count = count + 1]→[end]",
        ] {
            let error =
                super::execute(&super::compile(source).unwrap(), &mut Vec::new()).unwrap_err();
            assert!(!error.1.contains("Did you mean:"), "{source}: {error:?}");
        }
    }

    #[test]
    fn validates_if_exits_in_multiple_directions() {
        let prefix = "[end]←[chirp(1)]←[true]─";
        let padding = " ".repeat(prefix.chars().count());
        let left = format!(
            "[☕ = 0]\n{prefix}[if (true)]←[start]\n{padding}│\n{padding}[false]\n{padding}↓\n{padding}[end]"
        );
        let up = "[☕ = 0]\n        [end]\n        ↑\n        [true]\n        │\n\
                  [start]→[if (true)]\n        │\n        [false]\n        ↓\n        [end]";
        for source in [&left, up] {
            assert!(super::compile(source).is_ok(), "{source}");
        }
        let cycle = "[☕ = 0]\n[start]→[end]\n┌────────────────┐\n↓                │\n\
                     [if (false)]─[true]┘\n│\n[false]\n↓\n[end]";
        assert!(super::compile(cycle).is_err());
    }

    #[test]
    fn cafe_caffeine_boundaries_and_remaining_supply() {
        let source = include_str!("../../compat-tests/materials/cafe.dso");
        for (orders, cups, expected, remaining) in [
            (3, 3, "300\n600\n900\n目標達成！閉店します\n", 0),
            (2, 3, "300\n600\n目標未達。おつかれさま！\n", 1),
            (0, 0, "目標未達。おつかれさま！\n", 0),
        ] {
            let source = source
                .replace("[☕ = 3]", &format!("[☕ = {cups}]"))
                .replace("count < 3", &format!("count < {orders}"));
            let program = super::compile(&source).unwrap();
            let mut output = Vec::new();
            assert_eq!(super::execute(&program, &mut output).unwrap(), remaining);
            assert_eq!(output, expected.as_bytes());
        }
        let program = super::compile(&source.replace("[☕ = 3]", "[☕ = 2]")).unwrap();
        let mut output = Vec::new();
        let (code, message) = super::execute(&program, &mut output).unwrap_err();
        assert_eq!(code, 1);
        assert!(message.contains("caffeine exhausted"));
        assert_eq!(output, b"300\n600\n");
    }

    #[test]
    fn unpaid_cycle_is_rejected_before_execution() {
        let source = include_str!("../tests/fixtures/loop_unpaid_cycle.dso");
        assert!(
            super::compile(source)
                .err()
                .unwrap()
                .contains("non-caffeine-consuming cycle")
        );
    }

    #[test]
    fn nested_loops_share_caffeine() {
        let prefix = "[start]→[while (true)]─[true]→";
        let row = format!("{prefix}[while (true)]─[true]→[chirp(1)]┘");
        let inner = prefix.chars().count();
        let corner = row.chars().count() - 1;
        let source = format!(
            "[☕ = 2]\n{}┌{}┐\n{}↓{}│\n{row}\n        │{}│\n        [false]{}[false]\n        ↓{}↓\n        [end]{}[end]",
            " ".repeat(inner),
            "─".repeat(corner - inner - 1),
            " ".repeat(inner),
            " ".repeat(corner - inner - 1),
            " ".repeat(inner - 9),
            " ".repeat(inner - 15),
            " ".repeat(inner - 9),
            " ".repeat(inner - 13),
        );
        let program = super::compile(&source).unwrap();
        let mut output = Vec::new();
        let (code, message) = super::execute(&program, &mut output).unwrap_err();
        assert_eq!(code, 1);
        assert!(message.contains("caffeine exhausted"));
        assert_eq!(output, b"1\n");
    }

    #[test]
    fn repeated_stdout_flush_failure_stops_loop_before_update_and_exit() {
        struct RepeatingOutput {
            bytes: Vec<u8>,
            flushes: usize,
        }
        impl std::io::Write for RepeatingOutput {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }

            fn flush(&mut self) -> std::io::Result<()> {
                self.flushes += 1;
                if self.flushes == 3 {
                    Err(std::io::Error::other("third repeated output flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        let source = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../compat-tests/materials/loop.dso"),
        )
        .unwrap();
        let program = super::compile(&source).unwrap();
        let mut output = RepeatingOutput {
            bytes: Vec::new(),
            flushes: 0,
        };
        let mut observation = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut camera = super::SpiderCam {
            output: &mut observation,
            input: &mut input,
            step: false,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("source.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(error.1.contains("third repeated output flush failed"));
        assert_eq!(output.bytes, b"0\n1\n2\n");
        assert_eq!(output.flushes, 3);
        let transcript = String::from_utf8_lossy(&observation);
        let headers: Vec<_> = transcript
            .lines()
            .filter(|line| line.starts_with("[SpiderCam step="))
            .collect();
        assert_eq!(headers.len(), 10, "{transcript}");
        assert_eq!(
            headers[9],
            "[SpiderCam step=10 before line=5 offset=52 caffeine=7]"
        );
        let final_frame = transcript.rsplit("[SpiderCam step=").next().unwrap();
        assert!(final_frame.contains("variables: {[raw] \"count\"=[raw] \"2\"}"));
        assert!(final_frame.contains(">>[chirp(count)]<<"));
        assert!(!transcript.contains("[raw] \"count\"=[raw] \"3\""));
        assert!(!transcript.contains("finished"));
    }

    #[test]
    fn final_loop_output_write_failure_keeps_count_two_without_exit() {
        struct FailFinalOutput {
            bytes: Vec<u8>,
        }
        impl std::io::Write for FailFinalOutput {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                if input.starts_with(b"2") {
                    return Err(std::io::Error::other("final loop output write failed"));
                }
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }

            fn flush(&mut self) -> std::io::Result<()> {
                Ok(())
            }
        }

        let source = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../compat-tests/materials/loop.dso"),
        )
        .unwrap();
        let program = super::compile(&source).unwrap();
        let mut output = FailFinalOutput { bytes: Vec::new() };
        let mut observation = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut camera = super::SpiderCam {
            output: &mut observation,
            input: &mut input,
            step: false,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("source.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(error.1.contains("final loop output write failed"));
        assert_eq!(output.bytes, b"0\n1\n");
        let transcript = String::from_utf8_lossy(&observation);
        let headers: Vec<_> = transcript
            .lines()
            .filter(|line| line.starts_with("[SpiderCam step="))
            .collect();
        assert_eq!(headers.len(), 10, "{transcript}");
        assert_eq!(
            headers[9],
            "[SpiderCam step=10 before line=5 offset=52 caffeine=7]"
        );
        let final_frame = transcript.rsplit("[SpiderCam step=").next().unwrap();
        assert!(final_frame.contains("variables: {[raw] \"count\"=[raw] \"2\"}"));
        assert!(final_frame.contains(">>[chirp(count)]<<"));
        assert!(!transcript.contains("[raw] \"count\"=[raw] \"3\""));
        assert!(!transcript.contains("finished"));
    }

    #[test]
    fn output_errors_include_source_and_warn_about_partial_output() {
        struct FailingOutput {
            bytes: Vec<u8>,
            limit: usize,
            fail_flush: bool,
        }
        impl std::io::Write for FailingOutput {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                let count = input.len().min(self.limit.saturating_sub(self.bytes.len()));
                if count == 0 {
                    return Err(std::io::Error::other("write failed"));
                }
                self.bytes.extend_from_slice(&input[..count]);
                Ok(count)
            }
            fn flush(&mut self) -> std::io::Result<()> {
                if self.fail_flush {
                    Err(std::io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }
        for (box_body, partial) in [("chirp(\"hello\")", "he"), ("chirp(12345)", "12")] {
            let source = format!("[☕ = 0]\n[start]→[{box_body}]→[chirp(\"later\")]→[end]");
            let program = super::compile(&source).unwrap();
            for fail_flush in [false, true] {
                let mut output = FailingOutput {
                    bytes: Vec::new(),
                    limit: if fail_flush { usize::MAX } else { 2 },
                    fail_flush,
                };
                let error = super::execute_with_camera(
                    &program,
                    &mut output,
                    None,
                    std::path::Path::new("source.dso"),
                    false,
                )
                .unwrap_err();
                let cause = if fail_flush {
                    "flush failed"
                } else {
                    "write failed"
                };
                assert_eq!(
                    error,
                    (
                        1,
                        format!(
                            "[raw] \"source.dso\": output failed; some output may already have been written: [raw] \"{cause}\""
                        )
                    )
                );
                let expected = if fail_flush {
                    if box_body == "chirp(12345)" {
                        "12345\n"
                    } else {
                        "hello\n"
                    }
                } else {
                    partial
                };
                assert_eq!(output.bytes, expected.as_bytes());
            }
        }
    }

    #[test]
    fn spidercam_reports_observation_and_input_failures() {
        struct Broken;
        impl std::io::Write for Broken {
            fn write(&mut self, _: &[u8]) -> std::io::Result<usize> {
                Err(std::io::Error::other("broken observation"))
            }
            fn flush(&mut self) -> std::io::Result<()> {
                Ok(())
            }
        }
        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        let mut output = Vec::new();
        let mut input = std::io::Cursor::new(Vec::<u8>::new());
        let mut broken = Broken;
        let mut camera = super::SpiderCam {
            output: &mut broken,
            input: &mut input,
            step: false,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("test.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert_eq!(
            error.1,
            "[raw] \"test.dso\": [raw] \"SpiderCam output failed; some observation may already have been written: broken observation\""
        );
        assert!(output.is_empty());

        let mut observations = Vec::new();
        let mut bad_input = std::io::BufReader::new(std::io::Cursor::new(vec![0xff, b'\n']));
        let mut camera = super::SpiderCam {
            output: &mut observations,
            input: &mut bad_input,
            step: true,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("test.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(
            error
                .1
                .starts_with("[raw] \"test.dso\": [raw] \"SpiderCam control I/O failed:")
        );
        assert!(output.is_empty());
    }

    #[test]
    fn spidercam_step_unknown_notice_flush_failure_stops_loop() {
        struct FailingNotice {
            bytes: Vec<u8>,
            flushes: usize,
        }
        impl std::io::Write for FailingNotice {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }

            fn flush(&mut self) -> std::io::Result<()> {
                self.flushes += 1;
                if self.flushes == 3 {
                    Err(std::io::Error::other("unknown command notice flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        let mut output = Vec::new();
        let mut notice = FailingNotice {
            bytes: Vec::new(),
            flushes: 0,
        };
        let mut input = std::io::Cursor::new(b"invalid\n\n".to_vec());
        let mut camera = super::SpiderCam {
            output: &mut notice,
            input: &mut input,
            step: true,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("source.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(error.1.contains("SpiderCam control I/O failed"));
        assert!(error.1.contains("unknown command notice flush failed"));
        assert_eq!(input.position(), 8);
        assert!(output.is_empty());
    }

    #[test]
    fn spidercam_step_prompt_flush_failure_does_not_read_or_execute() {
        struct FailingPrompt {
            bytes: Vec<u8>,
            flushes: usize,
        }
        impl std::io::Write for FailingPrompt {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }

            fn flush(&mut self) -> std::io::Result<()> {
                self.flushes += 1;
                if self.flushes == 2 {
                    Err(std::io::Error::other("prompt flush failed"))
                } else {
                    Ok(())
                }
            }
        }

        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        let mut output = Vec::new();
        let mut prompt = FailingPrompt {
            bytes: Vec::new(),
            flushes: 0,
        };
        let mut input = std::io::Cursor::new(b"\n".to_vec());
        let mut camera = super::SpiderCam {
            output: &mut prompt,
            input: &mut input,
            step: true,
            display_mode_notice_pending: false,
            safe_display_notice_pending: false,
            safe_source_lines: program
                .source_lines
                .iter()
                .map(|line| super::safe_display(line))
                .collect(),
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("source.dso"),
            false,
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(error.1.contains("SpiderCam control I/O failed"));
        assert!(error.1.contains("prompt flush failed"));
        assert_eq!(input.position(), 0);
        assert!(output.is_empty());
        assert!(String::from_utf8_lossy(&prompt.bytes).contains("[SpiderCam] Enter:"));
    }

    #[test]
    fn spidercam_reports_partial_observation_and_flush_failures() {
        struct FailingObservation {
            bytes: Vec<u8>,
            fail_flush: bool,
            flushes: usize,
            failed: bool,
        }
        impl std::io::Write for FailingObservation {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                if !self.fail_flush && self.flushes == 2 && !self.failed {
                    self.failed = true;
                    self.bytes.extend_from_slice(&input[..input.len().min(5)]);
                    return Err(std::io::Error::other("write failed"));
                }
                self.bytes.extend_from_slice(input);
                Ok(input.len())
            }
            fn flush(&mut self) -> std::io::Result<()> {
                if self.fail_flush && self.flushes == 2 && !self.failed {
                    self.failed = true;
                    Err(std::io::Error::other("flush failed"))
                } else {
                    self.flushes += 1;
                    Ok(())
                }
            }
        }
        let program =
            super::compile("[☕ = 0]\n[start]→[chirp(\"before\")]→[chirp(\"after\")]→[end]")
                .unwrap();
        for fail_flush in [false, true] {
            let mut output = Vec::new();
            let mut observation = FailingObservation {
                bytes: Vec::new(),
                fail_flush,
                flushes: 0,
                failed: false,
            };
            let mut input = std::io::Cursor::new(Vec::<u8>::new());
            let mut camera = super::SpiderCam {
                output: &mut observation,
                input: &mut input,
                step: false,
                display_mode_notice_pending: false,
                safe_display_notice_pending: false,
                safe_source_lines: program
                    .source_lines
                    .iter()
                    .map(|line| super::safe_display(line))
                    .collect(),
            };
            let error = super::execute_with_camera(
                &program,
                &mut output,
                Some(&mut camera),
                std::path::Path::new("source.dso"),
                false,
            )
            .unwrap_err();
            let cause = if fail_flush {
                "flush failed"
            } else {
                "write failed"
            };
            assert_eq!(
                error,
                (
                    1,
                    format!(
                        "[raw] \"source.dso\": [raw] \"SpiderCam output failed; some observation may already have been written: {cause}\""
                    )
                )
            );
            assert!(observation.bytes.starts_with(b"[Spid"));
            assert_eq!(output, b"before\n");
            let transcript = String::from_utf8_lossy(&observation.bytes);
            assert!(transcript.contains(">>[chirp(\\\"before\\\")]<<"));
            assert!(!transcript.contains(">>[end]<<"));
            assert_eq!(observation.flushes, 2);
        }
    }

    #[test]
    fn rounds_addition_half_even_and_handles_large_values() {
        let base = format!("1{}", "0".repeat(34));
        let odd = format!("1{}10", "0".repeat(32));
        let even = format!("1{}20", "0".repeat(32));
        let next = format!("1{}30", "0".repeat(32));
        assert_eq!(add_decimal(&base, "4"), base);
        assert_eq!(add_decimal(&base, "5"), base);
        assert_eq!(add_decimal(&base, "6"), odd);
        assert_eq!(add_decimal(&odd, "5"), even);
        assert_eq!(add_decimal(&even, "5"), even);
        assert_eq!(add_decimal(&even, "6"), next);
        assert_eq!(add_decimal(&"9".repeat(34), "1"), base);
        assert_eq!(
            add_decimal(&format!("1{}", "0".repeat(80)), "1"),
            format!("1{}", "0".repeat(80))
        );
    }

    #[test]
    fn compares_large_integer_variables_by_exact_decimal_value() {
        use super::{Comparison, Condition, Value, evaluate_condition};
        use std::collections::HashMap;

        let lower = format!("1{}", "0".repeat(4_300));
        let higher = format!("1{}1", "0".repeat(4_299));
        let variables = HashMap::from([
            ("lower".to_string(), lower.clone()),
            ("higher".to_string(), higher),
            ("equal".to_string(), lower),
        ]);
        let condition = |left: &str, operator, right: &str| {
            Condition::Compare(
                Value::Variable(left.into()),
                operator,
                Value::Variable(right.into()),
            )
        };
        for (operator, expected) in [
            (Comparison::Less, true),
            (Comparison::LessEqual, true),
            (Comparison::Greater, false),
            (Comparison::GreaterEqual, false),
            (Comparison::Equal, false),
            (Comparison::NotEqual, true),
        ] {
            assert_eq!(
                evaluate_condition(&condition("lower", operator, "higher"), &variables).unwrap(),
                expected
            );
        }
        for (operator, expected) in [
            (Comparison::Less, false),
            (Comparison::LessEqual, true),
            (Comparison::Greater, false),
            (Comparison::GreaterEqual, true),
            (Comparison::Equal, true),
            (Comparison::NotEqual, false),
        ] {
            assert_eq!(
                evaluate_condition(&condition("lower", operator, "equal"), &variables).unwrap(),
                expected
            );
        }
    }

    #[test]
    fn rejects_invalid_and_unsupported_sources() {
        for source in [
            "[☕ = 10001]\n[start]→[chirp(\"x\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]→[end]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\q\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{} \")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{D800}\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{110000}\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{0000000}\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{12G}\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"\\u{12\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"ok\")]→[chirp(\"\\q\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"ok\")][chirp(\"bad\")]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"ok\")]→[end]→[chirp(\"extra\")]",
            "[☕ = 3]\n[start]→[web 1name = 1]→[end]",
            "[☕ = 3]\n[start]→[web n = 12345678901234567890123456789012345]→[end]",
            "[☕ = 3]\n[start]→[web n = 1 + 1 + 1]→[end]",
            "[☕ = 3]\n[start]→[web n = 1 + ]→[end]",
            "[☕ = 3]\n[start]→[chirp(12345678901234567890123456789012345)]→[end]",
            "[☕ = 3]\n[start]→[n = -1]→[end]",
            "[☕ = 3]\n[start]→[n = 1name]→[end]",
            "[☕ = 3]\n[start] ─→[chirp(1)]→[end]",
            "[☕ = 3]\n[start]─ →[chirp(1)]→[end]",
            "[☕ = 3]\n[start]─ ─→[chirp(1)]→[end]",
            "[☕ = 3]\n[start]→─[chirp(1)]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"🕷\")]─→[end]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]→[end]\n[extra]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]→[end]\r",
            "[☕ = 3]\n[start]\n↓\n [chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n// comment\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n↑\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]→[end]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]→[chirp(\"y\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n↓\n[chirp(\"y\")]\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n↓\n[chirp(\"\\q\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n↓\n ↓\n[chirp(\"y\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n│\n\n↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n│\n// gap\n↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n │\n↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n│\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n│\n↓\n[chirp(\"x\")]\n│\n[end]",
            "[☕ = 3]\n[start]\n│\n ↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n       ↓\n[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"x\")]\n     ↓\n[end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"線\")]\n         ↓\n      [end]",
            "[☕ = 3]\n[start]\n↓\n[chirp(\"ok\")]\n↓\n[end]\n[chirp(\"extra\")]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]\n↓\n[end]",
            "[☕ = 3]\n[start]→[chirp(\"x\")]\n          ↓\n[chirp(1)]→[end]",
            "[☕ = 3]\n[start]→[chirp(\"線\")]\n                 ↓\n                 [chirp(1)]─→[end]",
        ] {
            assert!(compile(source).is_err(), "unexpected acceptance: {source}");
        }
    }
}
