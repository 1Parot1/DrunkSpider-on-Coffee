use std::collections::HashMap;
use std::env;
use std::fs;
use std::io::{self, BufRead, Write};
use std::path::Path;
use std::process::ExitCode;

mod map;
mod suggestions;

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

fn compile_with_warnings(
    source: &str,
    warnings: &mut Vec<map::Warning>,
) -> Result<map::Program, CompileError> {
    let source = source.strip_prefix('\u{feff}').unwrap_or(source);
    let source = source.replace("\r\n", "\n");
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
    let map_lines: Vec<_> = lines.collect();
    if map_lines.iter().all(|line| {
        line.trim_matches(' ').is_empty() || line.trim_start_matches(' ').starts_with("//")
    }) {
        return Err(CompileError::Source("missing execution map".into()));
    }
    let mut program = map::compile_map(&map_lines, warnings).map_err(CompileError::Map)?;
    program.caffeine = caffeine;
    program.source_lines = source.split('\n').map(str::to_owned).collect();
    Ok(program)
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
        if significant.len() > 34 {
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

fn parse_instruction(input: &str) -> Result<(Instruction, &str), String> {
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
    SpiderCam,
    SpiderCamStep,
    Strict,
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
        (b"--spidercam", CliOption::SpiderCam),
        (b"--spidercam-step", CliOption::SpiderCamStep),
        (b"--strict-unreachable", CliOption::Strict),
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
    if selected.is_some() && name.len() != bytes.len() {
        return Err(format!(
            "option does not accept a value: {}",
            argument.to_string_lossy()
        ));
    }
    Ok(selected)
}

fn run() -> Result<(), CliError> {
    let arguments: Vec<_> = env::args_os().skip(1).collect();
    let mut options_finished = false;
    let mut command_seen = false;
    for argument in &arguments {
        if !options_finished && argument == "--" {
            options_finished = true;
        } else if !options_finished && resolve_cli_option(argument).is_err() {
            break;
        } else if !options_finished && resolve_cli_option(argument) == Ok(Some(CliOption::Help)) {
            let mut stdout = io::stdout().lock();
            return stdout
                .write_all(
                    b"usage: drunkspider-rust-experiment [OPTIONS] {run|check} FILE\n\
\n\
Commands:\n\
  run                   execute the source map\n\
  check                 validate the source map without executing it\n\
\n\
Options:\n\
  -h, --help            show this help and exit\n\
  --spidercam           show live box states on stderr (run only)\n\
  --spidercam-step      show box states and wait for Enter or q (run only)\n\
  --strict-unreachable  reject unreachable boxes\n\
  --                    treat following arguments as positional values\n",
                )
                .and_then(|_| stdout.flush())
                .map_err(|error| {
                    (
                        1,
                        format!(
                            "help output failed; some output may already have been written: {error}"
                        ),
                    )
                })
                .map_err(Into::into);
        } else if !command_seen && (options_finished || !looks_like_cli_option(argument)) {
            command_seen = true;
            if argument != "run" && argument != "check" {
                break;
            }
        }
    }
    let mut command = None;
    let mut options_finished = false;
    let mut path = None;
    let mut strict = false;
    let mut spidercam = false;
    let mut spidercam_step = false;
    for argument in arguments {
        if !options_finished && argument == "--" {
            options_finished = true;
            continue;
        }
        let option = if options_finished {
            None
        } else {
            resolve_cli_option(&argument).map_err(|message| (2, message))?
        };
        if option == Some(CliOption::Strict) {
            if strict {
                return Err((2, "--strict-unreachable may only be specified once".into()).into());
            }
            strict = true;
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
        } else if !options_finished && looks_like_cli_option(&argument) {
            return Err((
                2,
                format!("unrecognized option: {}", argument.to_string_lossy()),
            )
                .into());
        } else if command.is_none() {
            if argument != "run" && argument != "check" {
                return Err((
                    2,
                    format!(
                        "invalid command {:?}; choose run or check",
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
                "usage: drunkspider-rust-experiment {run|check} FILE [--strict-unreachable]".into(),
            )
                .into());
        }
    }
    let command = command.ok_or((
        2,
        "usage: drunkspider-rust-experiment {run|check} FILE".into(),
    ))?;
    let path = path.ok_or((
        2,
        "usage: drunkspider-rust-experiment {run|check} FILE [--strict-unreachable]".into(),
    ))?;
    if command == "check" && (spidercam || spidercam_step) {
        return Err((
            2,
            "--spidercam and --spidercam-step are only available with run".into(),
        )
            .into());
    }
    let bytes = fs::read(&path).map_err(|error| {
        (
            2,
            format!("cannot read {}: {error}", path.to_string_lossy()),
        )
    })?;
    let source = String::from_utf8(bytes).map_err(|error| {
        (
            2,
            format!(
                "{}: invalid UTF-8 at byte {}",
                Path::new(&path).display(),
                error.utf8_error().valid_up_to() + 1
            ),
        )
    })?;
    let mut warnings = Vec::new();
    let result = compile_with_warnings(&source, &mut warnings);
    let normalized = source
        .strip_prefix('\u{feff}')
        .unwrap_or(&source)
        .replace("\r\n", "\n");
    let source_lines: Vec<_> = normalized.split('\n').collect();
    for warning in &warnings {
        writeln!(
            io::stderr().lock(),
            "{}",
            render_diagnostic(
                Path::new(&path),
                warning.row,
                warning.column,
                source_lines[warning.row - 1],
                "warning",
                "unreachable box: no path from [start]",
                "Connect this box to the execution path, or remove it.",
            )
        )
        .map_err(|error| {
            (
                1,
                format!(
                    "{}: warning output failed; some diagnostics may already have been written: {error}",
                    Path::new(&path).display()
                ),
            )
        })?;
    }
    let program = result.map_err(|error| match error {
        CompileError::Source(message) => {
            (2, format!("{}: {message}", Path::new(&path).display())).into()
        }
        CompileError::Map(map::MapError::Message(message)) => {
            (2, format!("compile error: {message}")).into()
        }
        CompileError::Map(map::MapError::Diagnostics { positions, message }) => {
            let diagnostics = positions.into_iter().map(|(row, column)| {
                render_diagnostic(
                    Path::new(&path),
                    row,
                    column,
                    source_lines[row - 1],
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
                    source_lines[error.row - 1],
                    "error",
                    &error.message,
                    &error.hint,
                )
            });
            report_compile_diagnostics(&mut io::stderr().lock(), diagnostics)
        }
    })?;
    if strict && !warnings.is_empty() {
        let message = if command == "check" {
            "--strict-unreachable rejects unreachable boxes"
        } else {
            "--strict-unreachable prevents execution"
        };
        return Err((
            2,
            format!("{}: error: {message}", Path::new(&path).display()),
        )
            .into());
    }
    if command == "check" {
        return Ok(());
    }
    let mut stdout = io::stdout().lock();
    if spidercam || spidercam_step {
        let mut stdin = io::stdin().lock();
        let mut stderr = io::stderr().lock();
        let mut camera = SpiderCam {
            output: &mut stderr,
            input: &mut stdin,
            step: spidercam_step,
        };
        execute_with_camera(&program, &mut stdout, Some(&mut camera), Path::new(&path))?;
    } else {
        execute_with_camera(&program, &mut stdout, None, Path::new(&path))?;
    }
    Ok(())
}

fn report_compile_diagnostics(
    stderr: &mut impl Write,
    diagnostics: impl IntoIterator<Item = String>,
) -> CliError {
    for diagnostic in diagnostics {
        if writeln!(stderr, "{diagnostic}").is_err() {
            return CliError::Reported(1);
        }
    }
    CliError::Reported(2)
}

#[cfg(test)]
fn execute(program: &map::Program, stdout: &mut impl Write) -> Result<u32, (u8, String)> {
    execute_with_camera(program, stdout, None, Path::new("<source>"))
}

fn runtime_diagnostic(
    program: &map::Program,
    node: &map::BoxNode,
    path: &Path,
    message: &str,
    hint: &str,
) -> (u8, String) {
    let row = node.row as usize + 2;
    let column = node.left as usize + 1;
    let line = &program.source_lines[row - 1];
    (
        1,
        render_diagnostic(path, row, column, line, "error", message, hint),
    )
}

fn render_diagnostic(
    path: &Path,
    row: usize,
    column: usize,
    line: &str,
    severity: &str,
    message: &str,
    hint: &str,
) -> String {
    let position = column
        .checked_sub(1)
        .and_then(|index| line.char_indices().nth(index));
    let (before, character, after) = match position {
        Some((offset, ch)) => (
            &line[..offset],
            &line[offset..offset + ch.len_utf8()],
            &line[offset + ch.len_utf8()..],
        ),
        None => (line, "", ""),
    };
    let mut result = format!(
        "{}:{row}:{column}: {severity}: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {before}>>{character}<<{after}",
        path.display()
    );
    if !hint.is_empty() {
        result.push_str(&format!("\n  hint: {hint}"));
    }
    result
}

fn undefined_diagnostic(
    error: ValueError,
    program: &map::Program,
    node: &map::BoxNode,
    path: &Path,
    variables: &HashMap<String, String>,
) -> (u8, String) {
    match error {
        ValueError::Undefined(name) => {
            let mut hint = format!(
                "Assign {name} before reading it on this execution path, and check its spelling. A later or unreachable assignment does not initialize it."
            );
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
            )
        }
    }
}

struct SpiderCam<'a> {
    output: &'a mut dyn Write,
    input: &'a mut dyn BufRead,
    step: bool,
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
            .map(|name| format!("{name}={}", variables[*name]))
            .collect::<Vec<_>>()
            .join(", ");
        let mut frame = format!(
            "[SpiderCam step={step} {status} line={row} offset={} caffeine={caffeine}]\nvariables: {{{values}}}\n",
            left + 1
        );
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
                marked
            } else {
                line.clone()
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
                    "{}: output failed; some output may already have been written: {error}",
                    path.display()
                ),
            )
        })
}

fn execute_with_camera(
    program: &map::Program,
    stdout: &mut impl Write,
    mut camera: Option<&mut SpiderCam<'_>>,
    path: &Path,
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
                .map_err(|(code, message)| (code, format!("{}: {message}", path.display())))?;
            if camera.step && !matches!(node.kind, map::BoxKind::End) {
                camera
                    .wait()
                    .map_err(|(code, message)| (code, format!("{}: {message}", path.display())))?;
            }
        }
        match &node.kind {
            map::BoxKind::Start => {}
            map::BoxKind::End => break,
            map::BoxKind::If(condition) | map::BoxKind::While(condition) => {
                let selected = evaluate_condition(condition, &variables).map_err(|error| {
                    undefined_diagnostic(error, program, node, path, &variables)
                })?;
                if selected && matches!(node.kind, map::BoxKind::While(_)) {
                    if caffeine == 0 {
                        return Err(runtime_diagnostic(
                            program,
                            node,
                            path,
                            "caffeine exhausted before while body",
                            "Remaining caffeine: 0; this condition is true, but its body has not been entered. Review the loop condition and updates, or increase the initial [☕ = integer] within 0..10000 if more iterations are intended. All loops share the same supply.",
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
                            undefined_diagnostic(error, program, node, path, &variables)
                        })?;
                    variables.insert(name.clone(), resolved);
                }
                Instruction::ChirpText(text) => {
                    write_chirp(stdout, text, path)?;
                }
                Instruction::ChirpValue(value) => {
                    let value = resolve_value(&value, &variables).map_err(|error| {
                        undefined_diagnostic(error, program, node, path, &variables)
                    })?;
                    write_chirp(stdout, value, path)?;
                }
            },
        }
        current = node.exits[0].ok_or((2, "invalid compiled path".into()))?;
    }
    Ok(caffeine)
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(CliError::Message(code, message)) => {
            if writeln!(io::stderr().lock(), "{message}").is_err() {
                ExitCode::from(1)
            } else {
                ExitCode::from(code)
            }
        }
        Err(CliError::Reported(code)) => ExitCode::from(code),
    }
}

#[cfg(test)]
mod tests {
    use super::{
        CliError, Expression, Instruction, Value, add_decimal, map, render_diagnostic,
        report_compile_diagnostics,
    };
    use std::cell::Cell;
    use std::io::{self, Write};
    use std::path::Path;

    #[test]
    fn compile_diagnostics_stream_in_order_and_stop_on_write_failure() {
        struct LimitedWriter {
            bytes: Vec<u8>,
            remaining: usize,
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
                Ok(())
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
        };
        assert!(matches!(
            report_compile_diagnostics(&mut output, diagnostics()),
            CliError::Reported(1)
        ));
        assert_eq!(output.bytes, b"first\nse");
        assert_eq!(produced.get(), 2);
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
                line,
                "error",
                "bad",
                "hint",
            );
            let expected = format!(
                "source.dso:2:{column}: error: bad\n  location: line 2, column {column} (code-point offset, not display cells)\n  2 | {marked}\n  hint: hint"
            );
            assert_eq!(result, expected, "column {column}");
        }
        let empty = render_diagnostic(Path::new("source.dso"), 1, 1, "", "error", "bad", "");
        assert!(empty.ends_with("  1 | >><<"));
        assert!(!empty.contains("hint:"));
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
                            "source.dso: output failed; some output may already have been written: {cause}"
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
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("test.dso"),
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert_eq!(
            error.1,
            "test.dso: SpiderCam output failed; some observation may already have been written: broken observation"
        );
        assert!(output.is_empty());

        let mut observations = Vec::new();
        let mut bad_input = std::io::BufReader::new(std::io::Cursor::new(vec![0xff, b'\n']));
        let mut camera = super::SpiderCam {
            output: &mut observations,
            input: &mut bad_input,
            step: true,
        };
        let error = super::execute_with_camera(
            &program,
            &mut output,
            Some(&mut camera),
            std::path::Path::new("test.dso"),
        )
        .unwrap_err();
        assert_eq!(error.0, 1);
        assert!(
            error
                .1
                .starts_with("test.dso: SpiderCam control I/O failed:")
        );
        assert!(output.is_empty());
    }

    #[test]
    fn spidercam_reports_partial_observation_and_flush_failures() {
        struct FailingObservation {
            bytes: Vec<u8>,
            fail_flush: bool,
        }
        impl std::io::Write for FailingObservation {
            fn write(&mut self, input: &[u8]) -> std::io::Result<usize> {
                if !self.fail_flush && !self.bytes.is_empty() {
                    return Err(std::io::Error::other("write failed"));
                }
                let count = if self.fail_flush { input.len() } else { 5 };
                self.bytes
                    .extend_from_slice(&input[..count.min(input.len())]);
                Ok(count.min(input.len()))
            }
            fn flush(&mut self) -> std::io::Result<()> {
                if self.fail_flush {
                    Err(std::io::Error::other("flush failed"))
                } else {
                    Ok(())
                }
            }
        }
        let program = super::compile("[☕ = 0]\n[start]→[chirp(1)]→[end]").unwrap();
        for fail_flush in [false, true] {
            let mut output = Vec::new();
            let mut observation = FailingObservation {
                bytes: Vec::new(),
                fail_flush,
            };
            let mut input = std::io::Cursor::new(Vec::<u8>::new());
            let mut camera = super::SpiderCam {
                output: &mut observation,
                input: &mut input,
                step: false,
            };
            let error = super::execute_with_camera(
                &program,
                &mut output,
                Some(&mut camera),
                std::path::Path::new("source.dso"),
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
                        "source.dso: SpiderCam output failed; some observation may already have been written: {cause}"
                    )
                )
            );
            assert!(observation.bytes.starts_with(b"[Spid"));
            assert!(output.is_empty());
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
