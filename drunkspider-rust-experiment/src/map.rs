use std::borrow::Cow;
use std::collections::{HashMap, HashSet};

use super::{
    Condition, ConditionError, ExitLabel, Expression, FunctionParameter, Instruction,
    assignment_parts, escape_external_content, expression_contains_function_call, is_identifier,
    is_value_builtin_call_syntax, parse_condition, parse_direct_function_call,
    parse_eat_instruction, parse_experimental_expression, parse_function_argument_expression,
    parse_function_call, parse_instruction, parse_instruction_with_source_offset,
};

type Position = (isize, isize);
const IMPLICIT_CONTROL_EXIT: usize = 2;

pub(super) struct BoxNode {
    pub(super) row: isize,
    pub(super) left: isize,
    pub(super) right: isize,
    pub(super) grid_left: isize,
    pub(super) grid_right: isize,
    pub(super) kind: BoxKind,
    pub(super) exits: [Option<usize>; 2],
}

pub(super) enum BoxKind {
    Start,
    End,
    Return(ReturnValue),
    Instruction(Instruction),
    If(Condition),
    While(Condition),
    For {
        variable: String,
        initial: ForValue,
        condition: Condition,
        update: ForValue,
    },
    Each {
        variable: String,
        expression: Expression,
    },
    Break {
        target: Option<usize>,
    },
    Continue {
        target: Option<usize>,
    },
    Eat {
        destination: String,
        shared: bool,
    },
    Label(ExitLabel),
}

#[derive(Debug)]
pub(super) enum ForValue {
    Expression(Expression),
    Condition(Condition),
}

pub(super) enum ReturnValue {
    Void,
    Expression(Expression),
    Condition(Condition),
    FunctionCall(String, Vec<Expression>),
}

pub(super) struct Program {
    pub(super) nodes: Vec<BoxNode>,
    pub(super) start: usize,
    pub(super) caffeine: u32,
    pub(super) source_lines: Vec<String>,
    pub(super) functions: HashMap<String, Function>,
    pub(super) function_order: Vec<String>,
    pub(super) local_names: HashSet<String>,
    pub(super) automatic_local_names: HashSet<String>,
    pub(super) shared_names: HashSet<String>,
}

pub(super) struct Function {
    pub(super) parameters: Vec<FunctionParameter>,
    pub(super) returns: bool,
    pub(super) program: Box<Program>,
}

pub(super) struct Warning {
    pub(super) row: usize,
    pub(super) column: usize,
}

#[derive(Debug)]
pub(super) struct Diagnostic {
    pub(super) row: usize,
    pub(super) column: usize,
    pub(super) message: String,
    pub(super) hint: Cow<'static, str>,
}

#[derive(Debug)]
pub(super) enum MapError {
    Message(String),
    Diagnostics {
        positions: Vec<(usize, usize)>,
        message: &'static str,
    },
    Connections(Vec<Diagnostic>),
}

pub(super) const CYCLE_MESSAGE: &str =
    "non-caffeine-consuming cycle; graph must be acyclic after removing loop true exits";
pub(super) const START_END_MESSAGE: &str =
    "map requires exactly one [start] and at least one [end]";
const DIAGNOSTIC_CODEPOINT_MAX_COUNT: usize = 16;

pub(super) fn format_codepoints(text: &str) -> String {
    let mut visible = text
        .chars()
        .take(DIAGNOSTIC_CODEPOINT_MAX_COUNT)
        .map(|ch| format!("U+{:04X}", ch as u32))
        .collect::<Vec<_>>()
        .join(" ");
    let remaining = text
        .chars()
        .count()
        .saturating_sub(DIAGNOSTIC_CODEPOINT_MAX_COUNT);
    if remaining > 0 {
        visible.push_str(&format!(" ... (+{remaining} more)"));
    }
    visible
}

impl From<&str> for MapError {
    fn from(message: &str) -> Self {
        Self::Message(message.into())
    }
}

impl From<String> for MapError {
    fn from(message: String) -> Self {
        Self::Message(message)
    }
}

fn step((row, column): Position, (dy, dx): Position) -> Position {
    (row + dy, column + dx)
}

fn label_typo_candidate(content: &str) -> Option<&'static str> {
    let mut candidates = ["true", "false"].into_iter().filter(|label| {
        let bytes = label.as_bytes();
        (0..bytes.len() - 1).any(|i| {
            if bytes[i] == bytes[i + 1] {
                return false;
            }
            let mut swapped = bytes.to_vec();
            swapped.swap(i, i + 1);
            swapped == content.as_bytes()
        })
    });
    let first = candidates.next()?;
    if candidates.next().is_none() {
        Some(first)
    } else {
        None
    }
}

fn command_typo_candidate(
    content: &str,
    experimental_functions: bool,
) -> Option<(&'static str, usize)> {
    let leading = content.len() - content.trim_start_matches(' ').len();
    let rest = &content[leading..];
    let bytes = rest.as_bytes();
    if !matches!(bytes.first(), Some(b'a'..=b'z' | b'A'..=b'Z' | b'_')) {
        return None;
    }
    let length = bytes
        .iter()
        .take_while(|byte| byte.is_ascii_alphanumeric() || **byte == b'_')
        .count();
    if length > 6 {
        return None;
    }
    let name = &bytes[..length];
    let mut found = None;
    for candidate in ["chirp", "while", "for", "start", "if", "else", "end", "web"] {
        let target = candidate.as_bytes();
        let transposed = (0..target.len() - 1).any(|i| {
            if target[i] == target[i + 1] {
                return false;
            }
            let mut swapped = target.to_vec();
            swapped.swap(i, i + 1);
            name == swapped
        });
        let edited = (name.len() == target.len()
            && name.iter().zip(target).filter(|(a, b)| a != b).count() == 1)
            || (name.len() + 1 == target.len()
                && (0..target.len())
                    .any(|i| name == [target[..i].as_ref(), &target[i + 1..]].concat()))
            || (name.len() == target.len() + 1
                && (0..name.len())
                    .any(|i| target == [name[..i].as_ref(), &name[i + 1..]].concat()));
        if !transposed && !(matches!(candidate, "chirp" | "while" | "for" | "start") && edited) {
            continue;
        }
        let replaced = format!("{candidate}{}", &rest[length..]);
        let body = replaced.trim_matches(' ');
        let valid = match candidate {
            "start" | "end" => body == candidate,
            "for" => parse_for_header(body, experimental_functions).is_ok(),
            "each" => experimental_functions && parse_each_header(body).is_ok(),
            "if" | "while" => body
                .strip_prefix(candidate)
                .and_then(|tail| tail.trim_start_matches(' ').strip_prefix('('))
                .and_then(|tail| tail.strip_suffix(')'))
                .is_some_and(|condition| {
                    parse_condition(condition, experimental_functions).is_ok()
                }),
            "chirp" | "web" => {
                let valid_instruction = if experimental_functions {
                    parse_instruction_with_source_offset(
                        &format!("[{body}]"),
                        experimental_functions,
                    )
                    .is_ok_and(|(_, remaining)| remaining.is_empty())
                } else {
                    parse_instruction(&format!("[{body}]"))
                        .is_ok_and(|(_, remaining)| remaining.is_empty())
                };
                (candidate != "web" || replaced.starts_with("web "))
                    && (is_supported_instruction_box(body, experimental_functions)
                        || is_chirp_string_box(body))
                    && valid_instruction
            }
            _ => false,
        };
        if valid {
            if found.is_some() {
                return None;
            }
            found = Some((candidate, leading));
        }
    }
    found
}

fn split_for_header(header: &str) -> Option<[&str; 3]> {
    let mut separators = Vec::new();
    let mut depth = 0usize;
    let mut quote = None;
    let mut escaped = false;
    for (index, ch) in header.char_indices() {
        if let Some(delimiter) = quote {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == delimiter {
                quote = None;
            }
            continue;
        }
        match ch {
            '"' | '\'' => quote = Some(ch),
            '(' => depth += 1,
            ')' if depth > 0 => depth -= 1,
            ';' if depth == 0 => separators.push(index),
            _ => {}
        }
    }
    if quote.is_some() || depth != 0 || separators.len() != 2 {
        return None;
    }
    let [first, second] = [separators[0], separators[1]];
    Some([
        header[..first].trim(),
        header[first + 1..second].trim(),
        header[second + 1..].trim(),
    ])
}

fn parse_for_assignment(
    source: &str,
    experimental_functions: bool,
) -> Result<(String, ForValue), String> {
    let synthetic = format!("[{source}]");
    let (instruction, remaining) =
        parse_instruction_with_source_offset(&synthetic, experimental_functions)
            .map_err(|error| error.message)?;
    if !remaining.is_empty() {
        return Err("invalid for assignment".into());
    }
    match instruction {
        Instruction::CallAssign(name, function, arguments, false, false)
            if experimental_functions =>
        {
            Ok((
                name,
                ForValue::Expression(Expression::FunctionCall(function, arguments)),
            ))
        }
        Instruction::Assign(name, expression, false, false)
            if experimental_functions || !expression_contains_function_call(&expression) =>
        {
            Ok((name, ForValue::Expression(expression)))
        }
        Instruction::AssignCondition(name, condition, false, false)
            if experimental_functions
                && (condition_contains_logical_operator(&condition)
                    || matches!(
                        condition,
                        Condition::Compare(_, _) | Condition::CompareWithCalls(_, _)
                    )) =>
        {
            Ok((name, ForValue::Condition(condition)))
        }
        _ => Err("for header requires a plain variable assignment".into()),
    }
}

fn condition_contains_logical_operator(condition: &Condition) -> bool {
    match condition {
        Condition::And(_) | Condition::Or(_) | Condition::Not(_) => true,
        Condition::FunctionCall(_, _)
        | Condition::CompareWithCalls(_, _)
        | Condition::ValuePredicate(_)
        | Condition::Literal(_)
        | Condition::BooleanVariable(_)
        | Condition::Compare(_, _) => false,
    }
}

fn parse_for_header(
    body: &str,
    experimental_functions: bool,
) -> Result<(String, ForValue, Condition, ForValue), String> {
    let tail = body
        .strip_prefix("for")
        .filter(|tail| tail.starts_with(' ') || tail.starts_with('('))
        .ok_or_else(|| "invalid for header".to_owned())?
        .trim_start_matches(' ');
    let header = tail
        .strip_prefix('(')
        .and_then(|tail| tail.strip_suffix(')'))
        .ok_or_else(|| "invalid for header".to_owned())?;
    let [initial, condition, update] = split_for_header(header)
        .ok_or_else(|| "for header requires three semicolon-separated fields".to_owned())?;
    let (variable, initial) = parse_for_assignment(initial, experimental_functions)?;
    if variable.is_empty() || !is_identifier(&variable) {
        return Err("invalid for control variable".into());
    }
    let condition = parse_condition(condition, experimental_functions)
        .map_err(|_| "unsupported for condition".to_owned())?;
    let (update_variable, update) = parse_for_assignment(update, experimental_functions)?;
    if update_variable != variable {
        return Err("for initialization and update must use the same variable".into());
    }
    Ok((variable, initial, condition, update))
}

fn parse_each_header(body: &str) -> Result<(String, Expression), String> {
    let tail = body
        .strip_prefix("each ")
        .ok_or_else(|| "invalid each header".to_owned())?;
    let (variable, expression) = tail
        .split_once(" in ")
        .ok_or_else(|| "each header requires 'in'".to_owned())?;
    let variable = variable.trim_matches(' ');
    if !is_identifier(variable) {
        return Err("invalid each element variable".into());
    }
    let expression = expression.trim_matches(' ');
    if expression.is_empty() {
        return Err("each header requires an expression".into());
    }
    let expression =
        parse_function_argument_expression(expression).map_err(|_| "invalid each expression")?;
    Ok((variable.to_owned(), expression))
}

fn validate_for_scopes(
    boxes: &[BoxNode],
    ordered_exits: &[Vec<(usize, usize)>],
) -> Result<(), MapError> {
    for (loop_index, node) in boxes.iter().enumerate() {
        let variable = match &node.kind {
            BoxKind::For { variable, .. } | BoxKind::Each { variable, .. } => variable,
            _ => continue,
        };
        let mut pending = ordered_exits[loop_index]
            .iter()
            .find_map(|&(exit, target)| (exit == 0).then_some(target))
            .into_iter()
            .collect::<Vec<_>>();
        let mut visited = HashSet::new();
        while let Some(index) = pending.pop() {
            if index == loop_index || !visited.insert(index) {
                continue;
            }
            let conflict = match &boxes[index].kind {
                BoxKind::For {
                    variable: nested, ..
                }
                | BoxKind::Each {
                    variable: nested, ..
                } if nested == variable => Some(format!(
                    "nested for loops cannot reuse control variable: {variable}"
                )),
                BoxKind::Instruction(instruction) => match instruction {
                    Instruction::Assign(name, ..)
                    | Instruction::AssignCondition(name, ..)
                    | Instruction::CallAssign(name, ..)
                        if name == variable =>
                    {
                        Some(format!(
                            "for control variable cannot be assigned in its body: {variable}"
                        ))
                    }
                    _ => None,
                },
                BoxKind::Eat { destination, .. } if destination == variable => Some(format!(
                    "for control variable cannot be assigned in its body: {variable}"
                )),
                _ => None,
            };
            if let Some(message) = conflict {
                return Err(MapError::Connections(vec![Diagnostic {
                    row: boxes[index].row as usize + 2,
                    column: boxes[index].left as usize + 1,
                    message,
                    hint: "Do not assign to the loop variable in its body.".into(),
                }]));
            }
            pending.extend(ordered_exits[index].iter().map(|&(_, target)| target));
        }
    }
    Ok(())
}

#[cfg(test)]
fn horizontal_adjacent(line: &str, arrow: Position, byte: usize, direction: isize) -> Position {
    let bytes = line.as_bytes();
    let spaces = if direction > 0 {
        let arrow_width = line[byte..]
            .chars()
            .next()
            .expect("arrow exists")
            .len_utf8();
        bytes[byte + arrow_width..]
            .iter()
            .take_while(|&&ch| ch == b' ')
            .count()
    } else {
        bytes[..byte]
            .iter()
            .rev()
            .take_while(|&&ch| ch == b' ')
            .count()
    };
    (arrow.0, arrow.1 + direction * (spaces as isize + 1))
}

fn box_at(boxes: &[BoxNode], (row, column): Position) -> Option<usize> {
    // The scanner appends non-overlapping boxes in row and column order.
    let index = boxes
        .partition_point(|node| (node.row, node.grid_left) <= (row, column))
        .checked_sub(1)?;
    let node = &boxes[index];
    (node.row == row && column < node.grid_right).then_some(index)
}

fn reachable_boxes(ordered_exits: &[Vec<(usize, usize)>], start: usize) -> Vec<bool> {
    let mut visited = vec![false; ordered_exits.len()];
    let mut pending = vec![start];
    while let Some(cursor) = pending.pop() {
        if !visited[cursor] {
            visited[cursor] = true;
            pending.extend(ordered_exits[cursor].iter().map(|&(_, target)| target));
        }
    }
    visited
}

fn loop_body_reachability(
    boxes: &[BoxNode],
    exits: &[Vec<(usize, usize)>],
    loop_index: usize,
) -> Vec<bool> {
    let mut visited = vec![false; boxes.len()];
    let mut pending = exits[loop_index]
        .iter()
        .find_map(|&(exit, target)| (exit == 0).then_some(target))
        .into_iter()
        .collect::<Vec<_>>();
    while let Some(index) = pending.pop() {
        if index == loop_index || visited[index] {
            continue;
        }
        visited[index] = true;
        pending.extend(exits[index].iter().map(|&(_, target)| target));
    }
    visited
}

fn resolve_loop_controls(
    boxes: &mut [BoxNode],
    exits: &[Vec<(usize, usize)>],
) -> (Vec<Vec<(usize, usize)>>, Vec<Diagnostic>) {
    let loop_indices = boxes
        .iter()
        .enumerate()
        .filter_map(|(index, node)| {
            matches!(
                node.kind,
                BoxKind::While(_) | BoxKind::For { .. } | BoxKind::Each { .. }
            )
            .then_some(index)
        })
        .collect::<Vec<_>>();
    let body_reachability = loop_indices
        .iter()
        .map(|&index| (index, loop_body_reachability(boxes, exits, index)))
        .collect::<HashMap<_, _>>();
    let mut errors = Vec::new();
    for (index, node) in boxes.iter_mut().enumerate() {
        let is_break = matches!(node.kind, BoxKind::Break { .. });
        let is_continue = matches!(node.kind, BoxKind::Continue { .. });
        if !is_break && !is_continue {
            continue;
        }
        let candidates = loop_indices
            .iter()
            .copied()
            .filter(|loop_index| body_reachability[loop_index][index])
            .collect::<Vec<_>>();
        let target = candidates.iter().copied().max_by_key(|candidate| {
            candidates
                .iter()
                .filter(|&&other| body_reachability[&other][*candidate])
                .count()
        });
        let Some(target) = target else {
            let keyword = if is_break { "break" } else { "continue" };
            errors.push(Diagnostic {
                row: node.row as usize + 2,
                column: node.left as usize + 1,
                message: format!("{keyword} is only valid inside a loop"),
                hint: "".into(),
            });
            continue;
        };
        match &mut node.kind {
            BoxKind::Break {
                target: loop_target,
            }
            | BoxKind::Continue {
                target: loop_target,
            } => *loop_target = Some(target),
            _ => unreachable!("only loop controls are resolved"),
        }
    }
    let mut flow_exits = exits.to_vec();
    for (index, node) in boxes.iter().enumerate() {
        match node.kind {
            BoxKind::Break {
                target: Some(target),
            } => {
                let after_loop = exits[target]
                    .iter()
                    .find_map(|&(exit, destination)| (exit == 1).then_some(destination))
                    .expect("validated loops have a false exit");
                flow_exits[index].push((IMPLICIT_CONTROL_EXIT, after_loop));
            }
            BoxKind::Continue {
                target: Some(target),
            } => flow_exits[index].push((IMPLICIT_CONTROL_EXIT, target)),
            _ => {}
        }
    }
    (flow_exits, errors)
}

fn ports(wire: char) -> Option<[Position; 2]> {
    match wire {
        '─' => Some([(0, -1), (0, 1)]),
        '│' => Some([(-1, 0), (1, 0)]),
        '┌' => Some([(0, 1), (1, 0)]),
        '┐' => Some([(0, -1), (1, 0)]),
        '└' => Some([(0, 1), (-1, 0)]),
        '┘' => Some([(0, -1), (-1, 0)]),
        _ => None,
    }
}

fn map_character_repr(ch: char) -> String {
    match ch {
        '\'' => "\"'\"".into(),
        '\\' => "'\\\\'".into(),
        '"' => "'\"'".into(),
        _ if ch.escape_debug().to_string().starts_with("\\u{") => {
            let code = ch as u32;
            if code <= 0xff {
                format!("'\\x{code:02x}'")
            } else if code <= 0xffff {
                format!("'\\u{code:04x}'")
            } else {
                format!("'\\U{code:08x}'")
            }
        }
        _ => format!("'{ch}'"),
    }
}

pub(super) fn box_end(input: &str) -> Option<usize> {
    let mut chars = input.char_indices();
    if chars.next()?.1 != '[' {
        return None;
    }
    let mut quoted = false;
    let mut depth = 1usize;
    while let Some((index, ch)) = chars.next() {
        if quoted {
            match ch {
                '\\' => {
                    chars.next()?;
                }
                '"' => quoted = false,
                _ => {}
            }
        } else {
            match ch {
                '"' => quoted = true,
                '[' => depth += 1,
                ']' => {
                    depth -= 1;
                    if depth == 0 {
                        return Some(index);
                    }
                }
                _ => {}
            }
        }
    }
    None
}

fn box_error_source_offset(input: &str) -> Option<usize> {
    let mut chars = input.char_indices();
    if chars.next()?.1 != '[' {
        return None;
    }
    let mut depth = 1usize;
    let mut quoted = false;
    let mut quote_start = None;
    let mut nested_start = None;
    while let Some((index, ch)) = chars.next() {
        if quoted {
            match ch {
                '\\' => {
                    chars.next();
                }
                '"' => {
                    quoted = false;
                    quote_start = None;
                }
                _ => {}
            }
        } else {
            match ch {
                '"' => {
                    quoted = true;
                    quote_start = Some(index);
                }
                '[' => {
                    if nested_start.is_none() {
                        nested_start = Some(index);
                    }
                    depth += 1;
                }
                ']' => {
                    depth -= 1;
                    if depth == 0 {
                        return nested_start;
                    }
                }
                _ => {}
            }
        }
    }
    if quoted { quote_start } else { None }
}

fn is_chirp_string_box(body: &str) -> bool {
    let Some(rest) = body
        .trim_matches(' ')
        .strip_prefix("chirp(")
        .and_then(|s| s.trim_start_matches(' ').strip_prefix('"'))
    else {
        return false;
    };
    let mut chars = rest.char_indices();
    while let Some((index, ch)) = chars.next() {
        match ch {
            '\\' => {
                if chars.next().is_none() {
                    return false;
                }
            }
            '"' => {
                return rest[index + 1..].trim_matches(' ') == ")";
            }
            _ => {}
        }
    }
    false
}

fn is_supported_instruction_box(body: &str, experimental_functions: bool) -> bool {
    let body = body.trim_matches(' ');
    if body == "else" {
        return true;
    }
    if matches!(body, "break" | "continue") {
        return true;
    }
    if experimental_functions && parse_eat_instruction(body).ok().flatten().is_some() {
        return true;
    }
    let is_value = |value: &str| {
        let value = value.trim_matches(' ');
        (!value.is_empty() && value.bytes().all(|byte| byte.is_ascii_digit()))
            || is_identifier(value)
    };
    if let Some(value) = body
        .strip_prefix("chirp(")
        .and_then(|value| value.strip_suffix(')'))
    {
        return if experimental_functions {
            parse_condition(value, true).is_ok()
                || parse_function_call(value).is_ok_and(|call| call.is_some())
                || parse_experimental_expression(value).is_ok()
                || parse_function_argument_expression(value).is_ok()
        } else {
            is_value(value)
        };
    }
    if experimental_functions
        && (parse_function_call(body).is_ok_and(|call| call.is_some())
            || is_value_builtin_call_syntax(body))
    {
        return true;
    }
    if experimental_functions
        && let Some((target, value)) = body.split_once('=')
        && parse_experimental_expression(target.trim_matches(' '))
            .is_ok_and(|expression| matches!(expression, super::Expression::Index(..)))
    {
        return parse_experimental_expression(value.trim_matches(' ')).is_ok()
            || parse_function_argument_expression(value.trim_matches(' ')).is_ok();
    }
    let Some((_, expression)) = assignment_parts(body) else {
        return false;
    };
    if experimental_functions {
        return parse_function_call(expression).is_ok_and(|call| call.is_some())
            || parse_condition(expression, true).is_ok()
            || parse_experimental_expression(expression).is_ok()
            || parse_function_argument_expression(expression).is_ok();
    }
    match expression.split_once('+') {
        Some((left, right)) => is_value(left) && is_value(right),
        None => is_value(expression),
    }
}

#[cfg(test)]
mod tests {
    use super::super::Value;
    use super::{
        BoxKind, BoxNode, Expression, ForValue, MapError, box_at, box_end, compile_map,
        horizontal_adjacent, map_character_repr, parse_condition, parse_each_header,
        parse_for_header, reachable_boxes, validate_for_scopes,
    };

    #[test]
    fn parses_for_headers_and_rejects_mismatched_updates() {
        let (variable, initial, condition, update) =
            parse_for_header("for (i = 1; i <= 5; i = i + 1)", false).unwrap();
        assert_eq!(variable, "i");
        assert!(format!("{initial:?}").contains("Integer(\"1\")"));
        assert!(format!("{condition:?}").contains("LessEqual"));
        assert!(format!("{update:?}").contains("Variable(\"i\")"));
        assert!(parse_for_header("for (i = length(\"abc\"); i <= 5; i = i + 1)", true).is_ok());
        let (_, initial, _, update) =
            parse_for_header("for (i = first(); i <= 5; i = next(i))", true).unwrap();
        assert!(
            matches!(initial, ForValue::Expression(Expression::FunctionCall(name, _)) if name == "first")
        );
        assert!(
            matches!(update, ForValue::Expression(Expression::FunctionCall(name, _)) if name == "next")
        );
        let (_, initial, _, _) =
            parse_for_header("for (i = 1 + step(); i < 5; i = i + 1)", true).unwrap();
        assert!(format!("{initial:?}").contains("FunctionCall(\"step\""));
        assert!(parse_for_header("for (i = 1; i < 5; i = next(i) + 1)", true).is_ok());
        assert!(parse_for_header("for (i = first(); i <= 5; i = next(i))", false).is_err());

        for invalid in [
            "for (i = 1; i < 5; j = j + 1)",
            "for (i = 1; i < 5; i + 1)",
            "for (i = 1; i < 5)",
            "for (web i = first(); i < 5; i = next(i))",
            "for (i = first(); i < 5; local i = next(i))",
        ] {
            assert!(parse_for_header(invalid, true).is_err(), "{invalid}");
        }

        assert!(
            parse_for_header(
                "for (flag = (true) || (false); flag; flag = (false) && (flag))",
                true
            )
            .is_ok()
        );
        assert!(
            parse_for_header(
                "for (flag = (true) || (should_continue()); flag; flag = (false) && (flag))",
                true
            )
            .is_ok()
        );
        assert!(
            parse_for_header(
                "for (flag = (false) || (initial_flag()); flag; other = (true) && (update_flag()))",
                true
            )
            .is_err(),
            "logical function-call assignments must still use the same control variable"
        );
        assert!(
            parse_for_header(
                "for (flag = (true) || (false); flag; other = (false) && (flag))",
                true
            )
            .is_err()
        );
        assert!(
            parse_for_header(
                "for (flag = (true) || (false); flag; flag = (false) && (flag))",
                false
            )
            .is_err()
        );
    }

    #[test]
    fn parses_each_headers_and_rejects_invalid_targets() {
        let (variable, expression) = parse_each_header("each item in values").unwrap();
        assert_eq!(variable, "item");
        assert!(format!("{expression:?}").contains("Variable(\"values\")"));
        assert!(
            format!(
                "{:?}",
                parse_each_header("each item in copyList(values)")
                    .unwrap()
                    .1
            )
            .contains("CopyList")
        );
        for invalid in [
            "each in values",
            "each item values",
            "each item in",
            "each 2item in values",
            "each item in )",
        ] {
            assert!(parse_each_header(invalid).is_err(), "{invalid}");
        }
    }

    #[test]
    fn parses_for_branch_exits_and_rejects_body_control_variable_assignment() {
        let valid = [
            "[start]→[for (i = 1; i <= 1; i = i + 1)]─[true]→[end]",
            "        │",
            "        [false]",
            "        ↓",
            "        [end]",
        ];
        let mut warnings = Vec::new();
        if let Err(error) = compile_map(&valid, &mut warnings) {
            panic!("{error:?}");
        }

        let invalid = [
            "[start]→[for (i = 1; i <= 1; i = i + 1)]─[true]→[i = i + 1]→[end]",
            "        │",
            "        [false]",
            "        ↓",
            "        [end]",
        ];
        let mut warnings = Vec::new();
        let error = match compile_map(&invalid, &mut warnings) {
            Ok(_) => panic!("expected for scope validation error"),
            Err(error) => error,
        };
        let MapError::Connections(diagnostics) = error else {
            panic!("expected for scope validation error");
        };
        assert!(
            diagnostics
                .iter()
                .any(|diagnostic| diagnostic.message.contains("for control variable")),
            "{diagnostics:?}"
        );
    }

    #[test]
    fn for_loop_accepts_an_initial_input_and_one_return_input() {
        let for_box = "[for (i = 1; i <= 3; i = i + 1)]";
        let prefix = "[start]→[web count = 0]→";
        let for_column = prefix.chars().count();
        let row = format!("{prefix}{for_box}─[true]→[chirp(i)]→[count = count + 1]┘");
        let return_column = row.chars().position(|ch| ch == '┘').unwrap();
        let top = format!(
            "{}┌{}┐",
            " ".repeat(for_column),
            "─".repeat(return_column - for_column - 1)
        );
        let return_stem = format!(
            "{}↓{}│",
            " ".repeat(for_column),
            " ".repeat(return_column - for_column - 1)
        );
        let rows = [
            top,
            return_stem,
            row,
            format!("{}│", " ".repeat(for_column)),
            format!("{}[false]", " ".repeat(for_column)),
            format!("{}↓", " ".repeat(for_column)),
            format!("{}[end]", " ".repeat(for_column)),
        ];
        let row_refs = rows.iter().map(String::as_str).collect::<Vec<_>>();
        let mut warnings = Vec::new();
        if let Err(error) = compile_map(&row_refs, &mut warnings) {
            panic!("{error:?}");
        }
    }

    #[test]
    fn nested_for_loops_cannot_reuse_the_outer_control_variable() {
        let for_node = |variable: &str| BoxNode {
            row: 0,
            left: 0,
            right: 0,
            grid_left: 0,
            grid_right: 0,
            kind: BoxKind::For {
                variable: variable.into(),
                initial: ForValue::Expression(Expression::Value(Value::Integer("0".into()))),
                condition: parse_condition("true", false).unwrap(),
                update: ForValue::Expression(Expression::Value(Value::Integer("1".into()))),
            },
            exits: [None, None],
        };
        let terminal_node = || BoxNode {
            row: 0,
            left: 0,
            right: 0,
            grid_left: 0,
            grid_right: 0,
            kind: BoxKind::End,
            exits: [None, None],
        };
        let exits = vec![vec![(0, 1), (1, 3)], vec![(0, 2), (1, 3)], vec![], vec![]];
        let same_name = vec![
            for_node("i"),
            for_node("i"),
            terminal_node(),
            terminal_node(),
        ];
        let error = validate_for_scopes(&same_name, &exits).unwrap_err();
        let MapError::Connections(diagnostics) = error else {
            panic!("expected nested for scope validation error");
        };
        assert!(
            diagnostics[0]
                .message
                .contains("nested for loops cannot reuse"),
            "{diagnostics:?}"
        );

        let different_name = vec![
            for_node("i"),
            for_node("j"),
            terminal_node(),
            terminal_node(),
        ];
        assert!(validate_for_scopes(&different_name, &exits).is_ok());

        let nested_each = vec![
            for_node("item"),
            BoxNode {
                row: 0,
                left: 0,
                right: 0,
                grid_left: 0,
                grid_right: 0,
                kind: BoxKind::Each {
                    variable: "item".into(),
                    expression: Expression::Value(Value::Variable("items".into())),
                },
                exits: [None, None],
            },
            terminal_node(),
            terminal_node(),
        ];
        let error = validate_for_scopes(&nested_each, &exits).unwrap_err();
        let MapError::Connections(diagnostics) = error else {
            panic!("expected nested loop scope validation error");
        };
        assert!(
            diagnostics[0]
                .message
                .contains("nested for loops cannot reuse"),
            "{diagnostics:?}"
        );
    }

    #[test]
    fn reachable_boxes_follow_all_edges_and_terminate_on_cycles() {
        let exits = vec![
            vec![(0, 1), (0, 2), (1, 1)],
            vec![(0, 3)],
            vec![(0, 3)],
            vec![(0, 1)],
            vec![(0, 5)],
            vec![],
        ];
        assert_eq!(
            reachable_boxes(&exits, 0),
            vec![true, true, true, true, false, false]
        );
        assert_eq!(
            reachable_boxes(&exits, 4),
            vec![false, false, false, false, true, true]
        );
    }

    #[test]
    fn long_spaces_preserve_unicode_error_positions() {
        let prefix = "[start]→[chirp(\"線🕷\")]";
        let spaces = " ".repeat(100_000);
        for (suffix, message) in [
            ("@", "unsupported map character '@'"),
            ("// note", "comments must be on their own line"),
        ] {
            let row = format!("{prefix}{spaces}{suffix}");
            let mut warnings = Vec::new();
            let Err(MapError::Connections(diagnostics)) = compile_map(&[&row], &mut warnings)
            else {
                panic!("expected a map diagnostic");
            };
            assert_eq!(diagnostics.len(), 1);
            assert_eq!(diagnostics[0].row, 2);
            assert_eq!(
                diagnostics[0].column,
                prefix.chars().count() + spaces.len() + 1
            );
            assert_eq!(diagnostics[0].message, message);
            assert!(warnings.is_empty());
        }
    }

    #[test]
    fn long_connected_wire_is_excluded_from_disconnected_components() {
        let connected = format!("[start]{}→[end]", "─".repeat(20_000));
        let mut warnings = Vec::new();
        assert!(compile_map(&[&connected], &mut warnings).is_ok());
        assert!(warnings.is_empty());

        let mut warnings = Vec::new();
        let Err(MapError::Connections(diagnostics)) =
            compile_map(&[&connected, "─ ──  ┌─┐  │", "      └─┘  │"], &mut warnings)
        else {
            panic!("expected disconnected wire diagnostics");
        };
        assert!(warnings.is_empty());
        assert_eq!(
            diagnostics
                .iter()
                .map(|diagnostic| (
                    diagnostic.row,
                    diagnostic.column,
                    diagnostic.message.as_str()
                ))
                .collect::<Vec<_>>(),
            vec![
                (3, 1, "wire is not part of a connected path"),
                (3, 3, "wire is not part of a connected path"),
                (3, 7, "wire is not part of a connected path"),
                (3, 12, "wire is not part of a connected path"),
            ]
        );
    }

    #[test]
    fn horizontal_adjacent_counts_spaces_from_unicode_arrow_bytes() {
        for (line, byte, column, left, right) in [
            ("→", 0, 0, -1, 1),
            ("  ←  ", 2, 2, -1, 5),
            ("🕷  →  [end]", 6, 3, 0, 6),
            ("[start]  ←  🕷", 9, 9, 6, 12),
            ("x→y", 1, 1, 0, 2),
        ] {
            assert_eq!(horizontal_adjacent(line, (0, column), byte, -1), (0, left));
            assert_eq!(horizontal_adjacent(line, (0, column), byte, 1), (0, right));
        }
    }

    #[test]
    fn box_lookup_handles_rows_edges_gaps_and_empty_maps() {
        let boxes: Vec<_> = [(0, 0, 7), (0, 9, 14), (2, 1, 4)]
            .into_iter()
            .map(|(row, left, right)| BoxNode {
                row,
                left,
                right,
                grid_left: left,
                grid_right: right,
                kind: BoxKind::Start,
                exits: [None, None],
            })
            .collect();
        assert_eq!(box_at(&[], (0, 0)), None);
        for row in -1..=3 {
            for column in -1..=15 {
                let expected = boxes
                    .iter()
                    .position(|node| node.row == row && node.left <= column && column < node.right);
                assert_eq!(
                    box_at(&boxes, (row, column)),
                    expected,
                    "row {row}, column {column}"
                );
            }
        }
    }

    #[test]
    fn box_scanner_respects_quotes_and_brackets() {
        for input in ["[", "[chirp(\"hello)]", "[chirp(\"x\\", "[a = 1"] {
            assert_eq!(box_end(input), None, "{input}");
        }
        for input in [
            "[start]→[end]",
            "[foo[bar]]→[end]",
            "[chirp(\"[x]\")]→[end]",
            r#"[chirp("x\"[y]")]→[end]"#,
            r#"[chirp("x\\")]→[end]"#,
        ] {
            let end = box_end(input).unwrap();
            assert!(input[end..].starts_with("]→"), "{input}");
        }
    }

    #[test]
    fn renders_map_character_representations() {
        for (ch, expected) in [
            ('\'', "\"'\""),
            ('"', "'\"'"),
            ('\\', "'\\\\'"),
            ('🕷', "'🕷'"),
            ('\u{a0}', "'\\xa0'"),
            ('\u{200b}', "'\\u200b'"),
            ('\u{e0001}', "'\\U000e0001'"),
            ('\u{301}', "'\\u0301'"),
        ] {
            assert_eq!(map_character_repr(ch), expected);
        }
    }

    #[test]
    fn formats_bounded_codepoint_lists_without_reordering_or_deduplicating() {
        for count in [15, 16, 17] {
            let points = "\u{301}".repeat(count);
            let expected = ["U+0301"; 16][..count.min(16)].join(" ")
                + if count > 16 { " ... (+1 more)" } else { "" };
            assert_eq!(super::format_codepoints(&points), expected);
        }
        assert_eq!(
            super::format_codepoints("\u{301}\u{1f600}\u{301}"),
            "U+0301 U+1F600 U+0301"
        );
    }
}

#[cfg(test)]
pub(super) fn compile_map(rows: &[&str], warnings: &mut Vec<Warning>) -> Result<Program, MapError> {
    compile_map_with_display_width(rows, warnings, None)
}

pub(super) fn compile_map_with_display_width(
    rows: &[&str],
    warnings: &mut Vec<Warning>,
    display_segments: Option<&super::DisplaySegments<'_>>,
) -> Result<Program, MapError> {
    compile_map_with_mode(rows, warnings, display_segments, false, false)
}

pub(super) fn compile_map_with_experimental_functions(
    rows: &[&str],
    warnings: &mut Vec<Warning>,
    display_segments: Option<&super::DisplaySegments<'_>>,
) -> Result<Program, MapError> {
    compile_map_with_mode(rows, warnings, display_segments, false, true)
}

pub(super) fn compile_function_map(
    rows: &[&str],
    warnings: &mut Vec<Warning>,
    display_segments: Option<&super::DisplaySegments<'_>>,
) -> Result<Program, MapError> {
    compile_map_with_mode(rows, warnings, display_segments, true, true)
}

fn compile_map_with_mode(
    rows: &[&str],
    warnings: &mut Vec<Warning>,
    display_segments: Option<&super::DisplaySegments<'_>>,
    function_map: bool,
    experimental_functions: bool,
) -> Result<Program, MapError> {
    let is_map_line = |line: &&str| {
        !line.trim_matches(' ').is_empty() && !line.trim_start_matches(' ').starts_with("//")
    };
    let first_map_row = rows.iter().position(is_map_line).expect("map is not empty");
    let last_map_row = rows
        .iter()
        .rposition(is_map_line)
        .expect("map is not empty");
    let mut boxes = Vec::new();
    let mut arrows = Vec::new();
    let mut wires = HashMap::new();
    let mut uncertain = HashMap::new();
    let mut source_columns = HashMap::new();
    let mut grid_chars = HashMap::new();
    let mut continuation_cells = HashMap::new();
    let mut width_errors = Vec::new();
    let mut unknown_width_rows = Vec::new();
    let mut unknown_width_rows_isolated = true;
    let mut grid_widths = HashMap::new();

    for (row, line) in rows.iter().enumerate() {
        if line.trim_start_matches(' ').starts_with("//") {
            grid_widths.insert(row as isize, line.chars().count() as isize);
            continue;
        }
        let mut byte = 0;
        let mut column = 0;
        let mut grid_column = 0;
        while byte < line.len() {
            let rest = &line[byte..];
            if rest.starts_with(' ') {
                let spaces = rest.len() - rest.trim_start_matches(' ').len();
                for offset in 0..spaces {
                    source_columns.insert(
                        (row as isize, (grid_column + offset) as isize),
                        (column + offset) as isize,
                    );
                    grid_chars.insert((row as isize, (grid_column + offset) as isize), ' ');
                }
                byte += spaces;
                column += spaces;
                grid_column += spaces;
                continue;
            }
            let ch = rest.chars().next().ok_or("invalid map position")?;
            if ch == '[' {
                let end = box_end(rest).ok_or_else(|| {
                    let column = match box_error_source_offset(rest) {
                        Some(offset) => {
                            line[..byte].chars().count() + rest[..offset].chars().count() + 1
                        }
                        None => line[..byte].chars().count() + 1,
                    };
                    MapError::Connections(vec![Diagnostic {
                        row: row + 2,
                        column,
                        message: "expected an instruction box".into(),
                        hint: "Check matching brackets and string quotes.".into(),
                    }])
                })?;
                let simple = Some((rest[1..end].trim_matches(' '), end));
                let box_error = |message: String| {
                    MapError::Connections(vec![Diagnostic {
                        row: row + 2,
                        column: column + 1,
                        message,
                        hint: "Check the box syntax and the prototype's supported instructions."
                            .into(),
                    }])
                };
                let (kind, after) = match simple {
                    Some(("start", end)) if !function_map => (BoxKind::Start, &rest[end + 1..]),
                    Some(("function start", end)) if function_map => {
                        (BoxKind::Start, &rest[end + 1..])
                    }
                    Some(("end", end)) => (BoxKind::End, &rest[end + 1..]),
                    Some(("true", end)) if &rest[1..end] == "true" => {
                        (BoxKind::Label(ExitLabel::True), &rest[end + 1..])
                    }
                    Some(("false", end)) if &rest[1..end] == "false" => {
                        (BoxKind::Label(ExitLabel::False), &rest[end + 1..])
                    }
                    Some(("input", end)) if experimental_functions && &rest[1..end] == "input" => {
                        (BoxKind::Label(ExitLabel::Input), &rest[end + 1..])
                    }
                    Some(("done", end)) if experimental_functions && &rest[1..end] == "done" => {
                        (BoxKind::Label(ExitLabel::Done), &rest[end + 1..])
                    }
                    Some(("true" | "false", end)) => {
                        let body = &rest[1..end];
                        let offset = if body.starts_with(' ') {
                            1
                        } else {
                            1 + body.trim_end_matches(' ').len()
                        };
                        return Err(MapError::Connections(vec![Diagnostic {
                            row: row + 2,
                            column: column + offset + 1,
                            message: "exit labels cannot contain padding spaces".into(),
                            hint: "Remove the spaces around the exit label.".into(),
                        }]));
                    }
                    Some(("input" | "done", end)) if experimental_functions => {
                        let body = &rest[1..end];
                        let offset = if body.starts_with(' ') {
                            1
                        } else {
                            1 + body.trim_end_matches(' ').len()
                        };
                        return Err(MapError::Connections(vec![Diagnostic {
                            row: row + 2,
                            column: column + offset + 1,
                            message: "exit labels cannot contain padding spaces".into(),
                            hint: "Remove the spaces around the exit label.".into(),
                        }]));
                    }
                    Some((body, end))
                        if body
                            .strip_prefix("for")
                            .is_some_and(|tail| tail.trim_start_matches(' ').starts_with('(')) =>
                    {
                        let (variable, initial, condition, update) =
                            parse_for_header(body, experimental_functions).map_err(|message| {
                                box_error(if message == "unsupported for condition" {
                                    message
                                } else {
                                    format!("unsupported or invalid box [{body}]")
                                })
                            })?;
                        (
                            BoxKind::For {
                                variable,
                                initial,
                                condition,
                                update,
                            },
                            &rest[end + 1..],
                        )
                    }
                    Some((body, end)) if body.starts_with("each") => {
                        if !experimental_functions {
                            return Err(MapError::Connections(vec![Diagnostic {
                                row: row + 2,
                                column: column + 1,
                                message: "each requires --experimental-functions".into(),
                                hint: "Check the box syntax and the prototype's supported instructions."
                                    .into(),
                            }]));
                        }
                        let (variable, expression) =
                            parse_each_header(body).map_err(|message| {
                                box_error(if message == "invalid each expression" {
                                    message
                                } else {
                                    format!("unsupported or invalid box [{body}]")
                                })
                            })?;
                        (
                            BoxKind::Each {
                                variable,
                                expression,
                            },
                            &rest[end + 1..],
                        )
                    }
                    Some((body, end))
                        if body
                            .strip_prefix("else if")
                            .or_else(|| body.strip_prefix("if"))
                            .or_else(|| body.strip_prefix("while"))
                            .is_some_and(|s| s.trim_start_matches(' ').starts_with('(')) =>
                    {
                        let (name, tail) = if let Some(tail) = body.strip_prefix("else if") {
                            ("if", tail)
                        } else if let Some(tail) = body.strip_prefix("if") {
                            ("if", tail)
                        } else {
                            (
                                "while",
                                body.strip_prefix("while")
                                    .expect("branch prefix was checked"),
                            )
                        };
                        let condition = tail
                            .trim_start_matches(' ')
                            .strip_prefix('(')
                            .and_then(|s| s.strip_suffix(')'))
                            .ok_or_else(|| {
                                box_error(format!("unsupported or invalid box [{body}]"))
                            })?;
                        let condition = parse_condition(condition, experimental_functions)
                            .map_err(|error| {
                                box_error(match error {
                                    ConditionError::Syntax => {
                                        format!("unsupported {name} condition")
                                    }
                                    ConditionError::IntegerTooLarge => {
                                        "integer literal exceeds 34 significant digits".into()
                                    }
                                })
                            })?;
                        let kind = if name == "if" {
                            BoxKind::If(condition)
                        } else {
                            BoxKind::While(condition)
                        };
                        (kind, &rest[end + 1..])
                    }
                    Some((body, end))
                        if function_map
                            && body
                                .strip_prefix("return")
                                .is_some_and(|tail| tail.is_empty() || tail.starts_with(' ')) =>
                    {
                        let expression = body
                            .strip_prefix("return")
                            .expect("return prefix was checked")
                            .trim_matches(' ');
                        if expression.is_empty() {
                            (BoxKind::Return(ReturnValue::Void), &rest[end + 1..])
                        } else {
                            let value = if let Ok(Some((name, arguments))) =
                                parse_direct_function_call(expression)
                            {
                                ReturnValue::FunctionCall(name, arguments)
                            } else {
                                match parse_function_argument_expression(expression) {
                                    Ok(expression) => ReturnValue::Expression(expression),
                                    Err(expression_error) => {
                                        match parse_condition(expression, true) {
                                            Ok(condition) => ReturnValue::Condition(condition),
                                            Err(_) => return Err(box_error(expression_error)),
                                        }
                                    }
                                }
                            };
                            (BoxKind::Return(value), &rest[end + 1..])
                        }
                    }
                    _ => {
                        let body = &rest[1..end];
                        if !is_supported_instruction_box(body, experimental_functions)
                            && !is_chirp_string_box(body)
                        {
                            if let Some(candidate) = label_typo_candidate(body) {
                                return Err(MapError::Connections(vec![Diagnostic {
                                    row: row + 2,
                                    column: column + 2,
                                    message: format!("unsupported or invalid box [{body}]"),
                                    hint: format!(
                                        "Guess: this exit label may be a typo for {candidate}."
                                    )
                                    .into(),
                                }]));
                            }
                            if let Some((candidate, offset)) =
                                command_typo_candidate(body, experimental_functions)
                            {
                                return Err(MapError::Connections(vec![Diagnostic {
                                    row: row + 2,
                                    column: column + offset + 2,
                                    message: format!(
                                        "unsupported or invalid box [{}]",
                                        body.trim_matches(' ')
                                    ),
                                    hint: format!(
                                        "Guess: this command may be a typo for {candidate}."
                                    )
                                    .into(),
                                }]));
                            }
                            if let Some(offset) = box_error_source_offset(rest) {
                                return Err(MapError::Connections(vec![Diagnostic {
                                    row: row + 2,
                                    column: line[..byte].chars().count()
                                        + rest[..offset].chars().count()
                                        + 1,
                                    message: "expected an instruction box".into(),
                                    hint: "Check matching brackets and string quotes.".into(),
                                }]));
                            }
                            return Err(box_error(format!(
                                "unsupported or invalid box [{}]",
                                body.trim_matches(' ')
                            )));
                        }
                        let (instruction, after) =
                            parse_instruction_with_source_offset(rest, experimental_functions)
                                .map_err(|error| {
                                    let message = error.message.replacen(
                                        "unsupported string escape: ",
                                        "unsupported escape: ",
                                        1,
                                    );
                                    if let Some(byte_offset) = error.source_byte_offset {
                                        return MapError::Connections(vec![Diagnostic {
                                            row: row + 2,
                                            column: line[..byte].chars().count()
                                                + rest[..byte_offset].chars().count()
                                                + 1,
                                            message,
                                            hint: "Check the box syntax and the prototype's supported instructions.".into(),
                                        }]);
                                    }
                                    box_error(message)
                                })?;
                        let kind = match instruction {
                            Instruction::Eat(destination, shared) => BoxKind::Eat {
                                destination,
                                shared,
                            },
                            Instruction::Break => BoxKind::Break { target: None },
                            Instruction::Continue => BoxKind::Continue { target: None },
                            instruction => BoxKind::Instruction(instruction),
                        };
                        (kind, after)
                    }
                };
                let content = &rest[..rest.len() - after.len()];
                let source_width = content.chars().count();
                let segments = match display_segments {
                    Some(measure) => match measure(content) {
                        Ok(segments) => Some(segments),
                        Err(error) => {
                            let points = error
                                .cluster
                                .as_deref()
                                .map_or_else(|| format_codepoints(content), format_codepoints);
                            width_errors.push(Diagnostic {
                                row: row + 2,
                                column: column + 1,
                                message: format!(
                                    "cannot determine display width for instruction box ({points}): {}",
                                    error.reason
                                ),
                                hint: "Use only clusters supported by the experimental Unicode 18.0 width rules.".into(),
                            });
                            unknown_width_rows.push(row as isize);
                            unknown_width_rows_isolated &=
                                line[..byte].trim_matches(' ').is_empty()
                                    && line[byte + content.len()..].trim_matches(' ').is_empty();
                            break;
                        }
                    },
                    None => None,
                };
                let width = segments.as_ref().map_or(source_width, |segments| {
                    segments
                        .iter()
                        .map(|(_, _, width)| usize::from(*width))
                        .sum()
                });
                if width == 0 {
                    return Err(MapError::Connections(vec![Diagnostic {
                        row: row + 2,
                        column: column + 1,
                        message: "instruction box has no display cells".into(),
                        hint: "".into(),
                    }]));
                }
                for offset in 0..width {
                    source_columns.insert(
                        (row as isize, (grid_column + offset) as isize),
                        column as isize,
                    );
                    grid_chars.insert((row as isize, (grid_column + offset) as isize), '[');
                }
                if let Some(segments) = segments {
                    let mut cell_offset = 0;
                    for (_, _, segment_width) in segments {
                        let segment_width = usize::from(segment_width);
                        if segment_width > 1 {
                            let first = grid_column as isize + cell_offset as isize;
                            let last = first + segment_width as isize - 1;
                            for offset in 1..segment_width {
                                continuation_cells
                                    .insert((row as isize, first + offset as isize), (first, last));
                            }
                        }
                        cell_offset += segment_width;
                    }
                }
                if display_segments.is_none()
                    && let Some(offset) = content.chars().position(|ch| !ch.is_ascii())
                {
                    uncertain
                        .entry(row as isize)
                        .or_insert((grid_column + offset) as isize);
                }
                boxes.push(BoxNode {
                    row: row as isize,
                    left: column as isize,
                    right: (column + source_width) as isize,
                    grid_left: grid_column as isize,
                    grid_right: (grid_column + width) as isize,
                    kind,
                    exits: [None, None],
                });
                byte += content.len();
                column += source_width;
                grid_column += width;
                continue;
            }
            if matches!(ch, '→' | '←' | '↓' | '↑')
                && let Some(measure) = display_segments
                && let Some(selector) = rest[ch.len_utf8()..]
                    .chars()
                    .next()
                    .filter(|selector| matches!(selector, '\u{fe0e}' | '\u{fe0f}'))
            {
                let cluster = format!("{ch}{selector}");
                if let Err(error) = measure(&cluster)
                    && error.reason.starts_with("undefined variation ")
                {
                    let points = format_codepoints(&cluster);
                    return Err(MapError::Connections(vec![Diagnostic {
                        row: row + 2,
                        column: column + 1,
                        message: format!(
                            "road symbols must be standalone grapheme clusters; display column {}; sequence {points}; {}",
                            grid_column + 1,
                            error.reason
                        ),
                        hint: "Use a standalone road symbol without a variation selector.".into(),
                    }]));
                }
            }
            let position = (row as isize, grid_column as isize);
            match ch {
                '→' => arrows.push((position, (0, 1))),
                '←' => arrows.push((position, (0, -1))),
                '↓' => arrows.push((position, (1, 0))),
                '↑' => arrows.push((position, (-1, 0))),
                _ if ports(ch).is_some() => {
                    wires.insert(position, ch);
                }
                _ => {
                    let (message, hint) = if rest.starts_with("//") {
                        (
                            "comments must be on their own line".into(),
                            "Move // and its text to a separate line; comment lines cannot bridge path gaps.",
                        )
                    } else if ch == ']' {
                        (
                            "unexpected closing bracket ']'".into(),
                            "Remove the unmatched closing bracket.",
                        )
                    } else if ch == ')' {
                        (
                            "unexpected closing parenthesis ')'".into(),
                            "Remove the unmatched closing parenthesis.",
                        )
                    } else if ch == '\'' {
                        (
                            "single quotes are not string delimiters".into(),
                            "Use double quotes for string literals.",
                        )
                    } else if ch == '"' {
                        (
                            "string literals must be inside an instruction box".into(),
                            "Move the string literal inside a supported instruction box.",
                        )
                    } else {
                        let mut run_end = ch.len_utf8();
                        for (offset, next_char) in rest.char_indices().skip(1) {
                            if next_char == ' '
                                || matches!(
                                    next_char,
                                    '[' | ']' | ')' | '\'' | '"' | '→' | '←' | '↓' | '↑'
                                )
                                || ports(next_char).is_some()
                                || rest[offset..].starts_with("//")
                            {
                                break;
                            }
                            run_end = offset + next_char.len_utf8();
                        }
                        let run = &rest[..run_end];
                        let message = if run.chars().count() > 1 {
                            let (safe_run, _) = escape_external_content(run);
                            format!("unsupported map text \"{safe_run}\"")
                        } else {
                            format!("unsupported map character {}", map_character_repr(ch))
                        };
                        (
                            message,
                            "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
                        )
                    };
                    return Err(MapError::Connections(vec![Diagnostic {
                        row: row + 2,
                        column: column + 1,
                        message,
                        hint: hint.into(),
                    }]));
                }
            }
            source_columns.insert(position, column as isize);
            grid_chars.insert(position, ch);
            byte += ch.len_utf8();
            column += 1;
            grid_column += 1;
        }
        source_columns.insert((row as isize, grid_column as isize), column as isize);
        grid_widths.insert(row as isize, grid_column as isize);
    }

    if !width_errors.is_empty() {
        let isolated = unknown_width_rows_isolated
            && unknown_width_rows.iter().all(|unknown_row| {
                arrows.iter().all(|(position, _)| {
                    position.0 != unknown_row - 1 && position.0 != unknown_row + 1
                }) && wires
                    .keys()
                    .all(|(row, _)| *row != unknown_row - 1 && *row != unknown_row + 1)
            });
        if !isolated {
            width_errors.sort_by_key(|error: &Diagnostic| (error.row, error.column));
            return Err(MapError::Connections(width_errors));
        }
    }

    let source_column_at = |(row, column): Position| -> isize {
        if display_segments.is_none() {
            column
        } else {
            source_columns
                .get(&(row, column))
                .copied()
                .unwrap_or_else(|| {
                    rows.get(row as usize)
                        .map_or(0, |line| line.chars().count() as isize)
                })
        }
    };
    let check_column = |position: Position| -> Result<(), MapError> {
        let (row, column) = position;
        if uncertain.get(&row).is_some_and(|first| column >= *first) {
            Err(MapError::Connections(vec![Diagnostic {
                row: row as usize + 2,
                column: source_column_at(position) as usize + 1,
                message: "Unicode cell alignment is not supported at this position".into(),
                hint: "Place this connection before non-ASCII box contents, or use ASCII contents. In string literals, use Unicode escapes such as \\u{1F577}."
                    .into(),
            }]))
        } else {
            Ok(())
        }
    };
    let box_at = |position| box_at(&boxes, position);
    let adjacent = |position: Position, direction: Position| -> Result<Position, MapError> {
        if direction.0 == 0 {
            let mut next = step(position, direction);
            while grid_chars.get(&next) == Some(&' ') {
                next = step(next, direction);
            }
            Ok(next)
        } else {
            let next = step(position, direction);
            check_column(next)?;
            Ok(next)
        }
    };
    for node in &boxes {
        if matches!(
            node.kind,
            BoxKind::If(_)
                | BoxKind::While(_)
                | BoxKind::For { .. }
                | BoxKind::Eat { .. }
                | BoxKind::Label(_)
        ) {
            check_column((node.row, node.grid_left))?;
        }
    }
    let mut outgoing = vec![[None, None]; boxes.len()];
    let mut ordered_exits = vec![Vec::new(); boxes.len()];
    let mut incoming = vec![0; boxes.len()];
    let mut used_wires = HashSet::new();
    let mut contacts = HashSet::new();
    let mut used_labels = HashSet::new();
    let mut exit_sides = HashSet::new();
    let path_error = |position: Position, message: String, hint: &'static str| {
        MapError::Connections(vec![Diagnostic {
            row: position.0 as usize + 2,
            column: source_column_at(position) as usize + 1,
            message,
            hint: hint.into(),
        }])
    };
    let mut reject_continuation = |arrow: Position, contact: Position| {
        let Some((left, right)) = continuation_cells.get(&contact) else {
            return Ok(());
        };
        let mut errors = std::mem::take(&mut width_errors);
        errors.push(Diagnostic {
            row: arrow.0 as usize + 2,
            column: source_column_at(arrow) as usize + 1,
            message: format!(
                "path connects to the continuation cell of a multi-cell grapheme \
                 (line {}, display columns {}-{})",
                contact.0 + 2,
                left + 1,
                right + 1
            ),
            hint: "Connect the path at the grapheme's first display cell.".into(),
        });
        errors.sort_by_key(|error| (error.row, error.column));
        Err(MapError::Connections(errors))
    };
    for (arrow, direction) in arrows {
        let mut reverse = (-direction.0, -direction.1);
        let target_position = adjacent(arrow, direction)?;
        let target = if let Some(target) = box_at(target_position) {
            target
        } else {
            let source_position = adjacent(arrow, reverse)?;
            let missing_source =
                box_at(source_position).is_none() && !wires.contains_key(&source_position);
            let message = if missing_source {
                "arrow must point into a box; source is also missing"
            } else {
                "arrow must point into a box"
            };
            return Err(MapError::Connections(vec![Diagnostic {
                row: arrow.0 as usize + 2,
                column: source_column_at(arrow) as usize + 1,
                message: message.into(),
                hint: "Horizontal arrows allow spaces before boxes; vertical arrows need a box on the adjacent row.".into(),
            }]));
        };
        reject_continuation(arrow, target_position)?;
        if matches!(boxes[target].kind, BoxKind::Label(_)) {
            return Err(MapError::Connections(vec![Diagnostic {
                row: arrow.0 as usize + 2,
                column: source_column_at(arrow) as usize + 1,
                message: "arrows must point into executable boxes".into(),
                hint: "".into(),
            }]));
        }
        if !contacts.insert((target, step(target_position, reverse))) {
            return Err("paths share a box connection cell".into());
        }
        let mut position = adjacent(arrow, reverse)?;
        let mut source = box_at(position);
        if direction.0 != 0 {
            check_column(arrow)?;
        }
        if source.is_none() {
            check_column(arrow)?;
            if position != step(arrow, reverse) {
                return Err(MapError::Connections(vec![Diagnostic {
                    row: arrow.0 as usize + 2,
                    column: source_column_at(arrow) as usize + 1,
                    message: "gap between wire and arrow".into(),
                    hint: "The last wire must touch the arrow; spaces are allowed only between horizontal arrows and boxes.".into(),
                }]));
            }
            while source.is_none() {
                check_column(position)?;
                let wire = if let Some(wire) = wires.get(&position) {
                    wire
                } else {
                    let (row, column) = position;
                    let stop = if row >= first_map_row as isize
                        && row <= last_map_row as isize
                        && column >= 0
                        && grid_widths.get(&row).is_some_and(|width| column <= *width)
                    {
                        format!(
                            "Tracing backward stops at line {}, code-point offset {}.",
                            row + 2,
                            source_column_at(position) + 1
                        )
                    } else {
                        "Tracing backward leaves the source map.".into()
                    };
                    return Err(MapError::Connections(vec![Diagnostic {
                        row: arrow.0 as usize + 2,
                        column: source_column_at(arrow) as usize + 1,
                        message: "broken path; expected a wire or source box".into(),
                        hint: format!("{stop} Wires must touch with matching ports, including at the source box; spaces are not wires.").into(),
                    }]));
                };
                if !used_wires.insert(position) {
                    return Err(MapError::Connections(vec![Diagnostic {
                        row: position.0 as usize + 2,
                        column: source_column_at(position) as usize + 1,
                        message: "cyclic or shared wire is not supported".into(),
                        hint: "".into(),
                    }]));
                }
                let [a, b] = ports(*wire).ok_or("invalid wire")?;
                let entry = (-reverse.0, -reverse.1);
                reverse = if entry == a {
                    b
                } else if entry == b {
                    a
                } else {
                    return Err(MapError::Connections(vec![Diagnostic {
                        row: position.0 as usize + 2,
                        column: source_column_at(position) as usize + 1,
                        message: "wire direction does not match path".into(),
                        hint: "Use a corner whose two ports match the incoming and outgoing directions.".into(),
                    }]));
                };
                position = step(position, reverse);
                check_column(position)?;
                source = box_at(position);
            }
        }
        let mut source = source.ok_or("missing source box")?;
        reject_continuation(arrow, position)?;
        let mut exit = 0;
        if let BoxKind::Label(label) = boxes[source].kind {
            if !used_labels.insert(source) {
                return Err(path_error(
                    position,
                    "exit label is shared by multiple paths".into(),
                    "",
                ));
            }
            let node = &boxes[source];
            let label_position = (node.row, node.grid_left);
            if reverse.0 != 0 && position.1 != node.grid_left {
                return Err(path_error(
                    (node.row, node.grid_left),
                    "vertical label paths must align with '['".into(),
                    "",
                ));
            }
            if position != step(arrow, (-direction.0, -direction.1))
                && !used_wires.contains(&step(arrow, (-direction.0, -direction.1)))
            {
                return Err(path_error(
                    arrow,
                    "gap between exit label and arrow".into(),
                    "Remove spaces after the exit label.",
                ));
            }
            let boundary = (
                node.row,
                if reverse.1 <= 0 {
                    node.grid_left
                } else {
                    node.grid_right - 1
                },
            );
            let stem = step(boundary, reverse);
            check_column(stem)?;
            let required = if reverse.0 != 0 { '│' } else { '─' };
            if wires.get(&stem) != Some(&required) || !used_wires.insert(stem) {
                return Err(path_error(
                    label_position,
                    format!("exit label requires one adjacent {required} stem"),
                    "",
                ));
            }
            position = step(stem, reverse);
            check_column(position)?;
            source = box_at(position)
                .filter(|&owner| {
                    matches!(
                        boxes[owner].kind,
                        BoxKind::If(_)
                            | BoxKind::While(_)
                            | BoxKind::For { .. }
                            | BoxKind::Each { .. }
                            | BoxKind::Eat { .. }
                    )
                })
                .ok_or_else(|| {
                    path_error(
                        label_position,
                        match label {
                            ExitLabel::True | ExitLabel::False => {
                                "exit label must belong to a for, each, while, or if box".into()
                            }
                            ExitLabel::Input | ExitLabel::Done => {
                                "exit label must belong to an eat box".into()
                            }
                        },
                        "",
                    )
                })?;
            let compatible = matches!(
                (&boxes[source].kind, label),
                (
                    BoxKind::If(_) | BoxKind::While(_) | BoxKind::For { .. } | BoxKind::Each { .. },
                    ExitLabel::True | ExitLabel::False
                ) | (BoxKind::Eat { .. }, ExitLabel::Input | ExitLabel::Done)
            );
            if !compatible {
                return Err(path_error(
                    label_position,
                    "exit label does not match its branch box".into(),
                    "",
                ));
            }
            if !exit_sides.insert((source, reverse)) {
                let kind = match boxes[source].kind {
                    BoxKind::If(_) => "if",
                    BoxKind::While(_) => "while",
                    BoxKind::For { .. } => "for",
                    BoxKind::Each { .. } => "each",
                    BoxKind::Eat { .. } => "eat",
                    _ => unreachable!("exit labels are attached to branch boxes"),
                };
                return Err(path_error(
                    label_position,
                    format!("{kind} exits must use different sides"),
                    "",
                ));
            }
            exit = label.exit_index();
        } else if matches!(
            boxes[source].kind,
            BoxKind::If(_)
                | BoxKind::While(_)
                | BoxKind::For { .. }
                | BoxKind::Each { .. }
                | BoxKind::Eat { .. }
        ) {
            let node = &boxes[source];
            let (kind, article, labels) = match node.kind {
                BoxKind::If(_) => ("if", "a", "true or false"),
                BoxKind::While(_) => ("while", "a", "true or false"),
                BoxKind::For { .. } => ("for", "a", "true or false"),
                BoxKind::Each { .. } => ("each", "a", "true or false"),
                BoxKind::Eat { .. } => ("eat", "an", "input or done"),
                _ => unreachable!("branch without an exit label"),
            };
            return Err(path_error(
                (node.row, node.grid_left),
                format!("{kind} exit requires {article} {labels} label"),
                "",
            ));
        }
        if !contacts.insert((source, step(position, (-reverse.0, -reverse.1)))) {
            return Err("paths share a box connection cell".into());
        }
        outgoing[source][exit].get_or_insert(target);
        ordered_exits[source].push((exit, target));
        incoming[target] += 1;
    }
    drop(reject_continuation);
    if !width_errors.is_empty() {
        width_errors.sort_by_key(|error: &Diagnostic| (error.row, error.column));
        return Err(MapError::Connections(width_errors));
    }
    let starts: Vec<_> = boxes
        .iter()
        .enumerate()
        .filter_map(|(i, node)| matches!(node.kind, BoxKind::Start).then_some(i))
        .collect();
    let ends = boxes
        .iter()
        .filter(|node| {
            matches!(node.kind, BoxKind::End)
                || (function_map && matches!(node.kind, BoxKind::Return(_)))
        })
        .count();
    if starts.len() != 1 || ends == 0 {
        let positions = if starts.is_empty() {
            let (row, line) = rows
                .iter()
                .enumerate()
                .find(|(_, line)| {
                    !line.trim_matches(' ').is_empty()
                        && !line.trim_start_matches(' ').starts_with("//")
                })
                .expect("nonempty execution map was validated before parsing");
            vec![(row + 2, line.len() - line.trim_start_matches(' ').len() + 1)]
        } else {
            starts
                .iter()
                .map(|&index| {
                    let node = &boxes[index];
                    (node.row as usize + 2, node.left as usize + 1)
                })
                .collect()
        };
        return Err(MapError::Diagnostics {
            positions,
            message: if function_map {
                "function map requires exactly one [function start] and at least one [return] or [end]"
            } else {
                START_END_MESSAGE
            },
        });
    }
    let (flow_exits, mut loop_control_errors) = resolve_loop_controls(&mut boxes, &ordered_exits);
    let visited = reachable_boxes(&flow_exits, starts[0]);
    for (index, node) in boxes.iter().enumerate() {
        if !visited[index] && !matches!(node.kind, BoxKind::Label(_)) {
            warnings.push(Warning {
                row: node.row as usize + 2,
                column: node.left as usize + 1,
            });
        }
    }
    if !loop_control_errors.is_empty() {
        loop_control_errors.sort_by_key(|error| (error.row, error.column));
        return Err(MapError::Connections(loop_control_errors));
    }
    let mut errors = Vec::new();
    let mut unused: HashSet<_> = wires
        .keys()
        .filter(|position| !used_wires.contains(position))
        .copied()
        .collect();
    let mut candidates: Vec<_> = unused.iter().copied().collect();
    candidates.sort_unstable();
    for first in candidates {
        if !unused.remove(&first) {
            continue;
        }
        let mut pending = vec![first];
        while let Some(position) = pending.pop() {
            for port in ports(wires[&position]).expect("wire has ports") {
                let neighbor = step(position, port);
                if unused.contains(&neighbor)
                    && ports(wires[&neighbor])
                        .expect("wire has ports")
                        .contains(&(-port.0, -port.1))
                {
                    unused.remove(&neighbor);
                    pending.push(neighbor);
                }
            }
        }
        errors.push(Diagnostic {
            row: first.0 as usize + 2,
            column: source_column_at(first) as usize + 1,
            message: "wire is not part of a connected path".into(),
            hint:
                "Connect this wire component to a source box and a destination arrow, or remove it."
                    .into(),
        });
    }
    for (index, node) in boxes.iter().enumerate() {
        let mut add_error = |message: String, hint: &'static str| {
            errors.push(Diagnostic {
                row: node.row as usize + 2,
                column: node.left as usize + 1,
                message,
                hint: hint.into(),
            });
        };
        if matches!(node.kind, BoxKind::Label(_)) {
            if !used_labels.contains(&index) {
                add_error("orphan exit label".into(), "");
            }
            continue;
        }
        if matches!(
            node.kind,
            BoxKind::If(_)
                | BoxKind::While(_)
                | BoxKind::For { .. }
                | BoxKind::Each { .. }
                | BoxKind::Eat { .. }
        ) {
            let (kind, labels, maximum) = match node.kind {
                BoxKind::If(_) => ("if", [("true", 0), ("false", 1)], 1),
                BoxKind::While(_) => ("while", [("true", 0), ("false", 1)], 2),
                BoxKind::For { .. } => ("for", [("true", 0), ("false", 1)], 2),
                BoxKind::Each { .. } => ("each", [("true", 0), ("false", 1)], 2),
                BoxKind::Eat { .. } => ("eat", [("input", 0), ("done", 1)], 1),
                _ => unreachable!("branch exit validation"),
            };
            let problems: Vec<_> = labels
                .into_iter()
                .filter_map(|(label, exit)| {
                    let count = ordered_exits[index]
                        .iter()
                        .filter(|&&(actual, _)| actual == exit)
                        .count();
                    match count {
                        0 => Some(format!("{label} exit missing")),
                        1 => None,
                        _ => Some(format!("{label} exit duplicated")),
                    }
                })
                .collect();
            if !problems.is_empty() {
                add_error(problems.join("; "), "");
            }
            if incoming[index] > maximum {
                add_error(
                    format!(
                        "{kind} accepts at most {maximum} input paths; got {}",
                        incoming[index]
                    ),
                    "",
                );
            }
            continue;
        }
        let kind = match &node.kind {
            BoxKind::Start => "start",
            BoxKind::End => "end",
            BoxKind::Return(_) => "return",
            BoxKind::Instruction(Instruction::Assign(..) | Instruction::AssignCondition(..)) => {
                "assign"
            }
            BoxKind::Instruction(Instruction::Evaluate(..)) => "evaluate",
            BoxKind::Instruction(Instruction::Call(..)) => "call",
            BoxKind::Instruction(Instruction::CallAssign(..)) => "call",
            BoxKind::Instruction(Instruction::ChirpCall(..)) => "chirp",
            BoxKind::Instruction(Instruction::ChirpText(..)) => "chirp_string",
            BoxKind::Instruction(Instruction::ChirpValue(..)) => "chirp",
            BoxKind::Instruction(Instruction::ChirpCondition(..)) => "chirp",
            BoxKind::Instruction(Instruction::Else) => "else",
            BoxKind::Instruction(Instruction::Break) => "break",
            BoxKind::Instruction(Instruction::Continue) => "continue",
            BoxKind::Instruction(Instruction::Eat(..)) => {
                unreachable!("input instruction is a branching box")
            }
            BoxKind::Eat { .. } => "eat",
            BoxKind::Break { .. } => "break",
            BoxKind::Continue { .. } => "continue",
            BoxKind::If(_)
            | BoxKind::While(_)
            | BoxKind::For { .. }
            | BoxKind::Each { .. }
            | BoxKind::Label(_) => {
                unreachable!()
            }
        };
        let expected_in = usize::from(!matches!(node.kind, BoxKind::Start));
        let expected_out = usize::from(!matches!(
            node.kind,
            BoxKind::End | BoxKind::Return(_) | BoxKind::Break { .. } | BoxKind::Continue { .. }
        ));
        for (direction, expected, actual) in [
            ("input", expected_in, incoming[index]),
            ("output", expected_out, ordered_exits[index].len()),
        ] {
            if actual != expected && !(direction == "input" && actual == 0 && expected == 1) {
                add_error(
                    format!("[{kind}] requires {expected} {direction} paths; got {actual}"),
                    "Check arrow directions and connections; paths cannot branch or merge here.",
                );
            }
        }
    }
    if !errors.is_empty() {
        errors.sort_by_key(|error| (error.row, error.column));
        return Err(MapError::Connections(errors));
    }
    // Removing caffeine-consuming true exits must leave no cycle.
    let mut finished = vec![false; boxes.len()];
    let mut trail = vec![None; boxes.len()];
    let mut reported = HashSet::new();
    let mut cycles = Vec::new();
    for root in 0..boxes.len() {
        if finished[root] {
            continue;
        }
        let mut path = vec![root];
        let mut stack = vec![(root, 0)];
        trail[root] = Some(0);
        while let Some((cursor, next)) = stack.last_mut() {
            if *next == flow_exits[*cursor].len() {
                let cursor = *cursor;
                stack.pop();
                path.pop();
                trail[cursor] = None;
                finished[cursor] = true;
                continue;
            }
            let (exit, target) = flow_exits[*cursor][*next];
            *next += 1;
            if exit == 0
                && matches!(
                    boxes[*cursor].kind,
                    BoxKind::While(_) | BoxKind::For { .. } | BoxKind::Each { .. }
                )
            {
                continue;
            }
            if let Some(start) = trail[target] {
                let first = *path[start..].iter().min().expect("cycle path is nonempty");
                if reported.insert(first) {
                    cycles.push((
                        boxes[first].row as usize + 2,
                        boxes[first].left as usize + 1,
                    ));
                }
            } else if !finished[target] {
                trail[target] = Some(path.len());
                path.push(target);
                stack.push((target, 0));
            }
        }
    }
    if !cycles.is_empty() {
        return Err(MapError::Diagnostics {
            positions: cycles,
            message: CYCLE_MESSAGE,
        });
    }
    validate_for_scopes(&boxes, &ordered_exits)?;
    for (node, exits) in boxes.iter_mut().zip(outgoing) {
        node.exits = exits;
    }
    Ok(Program {
        nodes: boxes,
        start: starts[0],
        caffeine: 0,
        source_lines: Vec::new(),
        functions: HashMap::new(),
        function_order: Vec::new(),
        local_names: HashSet::new(),
        automatic_local_names: HashSet::new(),
        shared_names: HashSet::new(),
    })
}
