use std::borrow::Cow;
use std::collections::{HashMap, HashSet};

use super::{
    Condition, ConditionError, Expression, Instruction, assignment_parts, is_identifier,
    parse_condition, parse_expression, parse_function_call, parse_instruction,
    parse_instruction_with_functions,
};

type Position = (isize, isize);

pub(super) struct BoxNode {
    pub(super) row: isize,
    pub(super) left: isize,
    pub(super) right: isize,
    pub(super) grid_left: isize,
    pub(super) grid_right: isize,
    pub(super) kind: BoxKind,
    pub(super) exits: [Option<usize>; 2],
}

fn has_explicit_shared_target(body: &str) -> bool {
    body.split_once('=').is_some_and(|(target, _)| {
        let target = target.trim_matches(' ');
        target.starts_with("web ") || target.starts_with("🕸 ")
    })
}

pub(super) enum BoxKind {
    Start,
    End,
    Return(Expression),
    Instruction(Instruction),
    If(Condition),
    While(Condition),
    Label(bool),
}

pub(super) struct Program {
    pub(super) nodes: Vec<BoxNode>,
    pub(super) start: usize,
    pub(super) caffeine: u32,
    pub(super) source_lines: Vec<String>,
    pub(super) functions: HashMap<String, Function>,
    pub(super) function_order: Vec<String>,
}

pub(super) struct Function {
    pub(super) parameters: Vec<String>,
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
    "non-caffeine-consuming cycle; graph must be acyclic after removing while true exits";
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

fn command_typo_candidate(content: &str) -> Option<(&'static str, usize)> {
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
    for candidate in ["chirp", "while", "start", "if", "end", "web"] {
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
        if !transposed && !(matches!(candidate, "chirp" | "while" | "start") && edited) {
            continue;
        }
        let replaced = format!("{candidate}{}", &rest[length..]);
        let body = replaced.trim_matches(' ');
        let valid = match candidate {
            "start" | "end" => body == candidate,
            "if" | "while" => body
                .strip_prefix(candidate)
                .and_then(|tail| tail.trim_start_matches(' ').strip_prefix('('))
                .and_then(|tail| tail.strip_suffix(')'))
                .is_some_and(|condition| parse_condition(condition).is_ok()),
            "chirp" | "web" => {
                (candidate != "web" || replaced.starts_with("web "))
                    && (is_numeric_instruction_box(body, false) || is_chirp_string_box(body))
                    && parse_instruction(&format!("[{body}]"))
                        .is_ok_and(|(_, remaining)| remaining.is_empty())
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

fn box_end(input: &str) -> Option<usize> {
    let mut chars = input.char_indices();
    if chars.next()?.1 != '[' {
        return None;
    }
    let mut quoted = false;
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
                '[' => return None,
                ']' => return Some(index),
                _ => {}
            }
        }
    }
    None
}

fn box_is_incomplete_at_line_end(input: &str) -> bool {
    let mut depth = 0usize;
    let mut quoted = false;
    let mut escaped = false;
    for ch in input.chars() {
        if quoted {
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                quoted = false;
            }
        } else if ch == '"' {
            quoted = true;
        } else if ch == '[' {
            depth += 1;
        } else if ch == ']' {
            depth = depth.saturating_sub(1);
            if depth == 0 {
                return false;
            }
        }
    }
    depth > 0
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

fn is_numeric_instruction_box(body: &str, experimental_functions: bool) -> bool {
    let body = body.trim_matches(' ');
    let is_value = |value: &str| {
        let value = value.trim_matches(' ');
        (!value.is_empty() && value.bytes().all(|byte| byte.is_ascii_digit()))
            || is_identifier(value)
    };
    if let Some(value) = body
        .strip_prefix("chirp(")
        .and_then(|value| value.strip_suffix(')'))
    {
        return is_value(value);
    }
    let Some((_, expression)) = assignment_parts(body) else {
        return false;
    };
    if experimental_functions && parse_function_call(expression).is_ok_and(|call| call.is_some()) {
        return true;
    }
    match expression.split_once('+') {
        Some((left, right)) => is_value(left) && is_value(right),
        None => is_value(expression),
    }
}

#[cfg(test)]
mod tests {
    use super::{
        BoxKind, BoxNode, MapError, box_at, box_end, compile_map, horizontal_adjacent,
        map_character_repr, reachable_boxes,
    };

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
        for input in [
            "[",
            "[foo[bar]]",
            "[chirp(\"hello)]",
            "[chirp(\"x\\",
            "[a = 1",
        ] {
            assert_eq!(box_end(input), None, "{input}");
        }
        for input in [
            "[start]→[end]",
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
                    MapError::Connections(vec![Diagnostic {
                        row: row + 2,
                        column: if box_is_incomplete_at_line_end(rest) {
                            line.chars().count() + 1
                        } else {
                            column + 1
                        },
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
                        (BoxKind::Label(true), &rest[end + 1..])
                    }
                    Some(("false", end)) if &rest[1..end] == "false" => {
                        (BoxKind::Label(false), &rest[end + 1..])
                    }
                    Some(("true" | "false", _)) => {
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
                            .strip_prefix("if")
                            .or_else(|| body.strip_prefix("while"))
                            .is_some_and(|s| s.trim_start_matches(' ').starts_with('(')) =>
                    {
                        let (name, tail) = if let Some(tail) = body.strip_prefix("if") {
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
                        let condition = parse_condition(condition).map_err(|error| {
                            box_error(match error {
                                ConditionError::Syntax => format!("unsupported {name} condition"),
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
                            return Err(box_error(
                                "numeric functions require a return value".into(),
                            ));
                        }
                        let expression = parse_expression(expression).map_err(box_error)?;
                        (BoxKind::Return(expression), &rest[end + 1..])
                    }
                    _ => {
                        let body = &rest[1..end];
                        if function_map && has_explicit_shared_target(body) {
                            return Err(box_error(
                                "explicit shared-variable assignments are not supported by this function subset"
                                    .into(),
                            ));
                        }
                        if !is_numeric_instruction_box(body, experimental_functions)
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
                            if let Some((candidate, offset)) = command_typo_candidate(body) {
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
                            return Err(box_error(format!(
                                "unsupported or invalid box [{}]",
                                body.trim_matches(' ')
                            )));
                        }
                        let (instruction, after) =
                            parse_instruction_with_functions(rest, experimental_functions)
                                .map_err(|error| {
                                    box_error(error.replacen(
                                        "unsupported string escape: ",
                                        "unsupported escape: ",
                                        1,
                                    ))
                                })?;
                        (BoxKind::Instruction(instruction), after)
                    }
                };
                let content = &rest[..rest.len() - after.len()];
                let source_width = content.chars().count();
                let segments = match display_segments {
                    Some(measure) => match measure(content) {
                        Ok(segments) => Some(segments),
                        Err(error) => {
                            let points = format_codepoints(content);
                            width_errors.push(Diagnostic {
                                row: row + 2,
                                column: column + 1,
                                message: format!(
                                    "cannot determine display width for instruction box ({points}): {error}"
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
                if let Err(reason) = measure(&cluster)
                    && reason.starts_with("undefined variation ")
                {
                    let points = format_codepoints(&cluster);
                    return Err(MapError::Connections(vec![Diagnostic {
                        row: row + 2,
                        column: column + 1,
                        message: format!(
                            "road symbols must be standalone grapheme clusters; display column {}; sequence {points}; {reason}",
                            grid_column + 1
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
                    } else {
                        (
                            format!("unsupported map character {}", map_character_repr(ch)),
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
            BoxKind::If(_) | BoxKind::While(_) | BoxKind::Label(_)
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
                .filter(|&owner| matches!(boxes[owner].kind, BoxKind::If(_) | BoxKind::While(_)))
                .ok_or_else(|| {
                    path_error(
                        label_position,
                        "exit label must belong to a while or if box".into(),
                        "",
                    )
                })?;
            if !exit_sides.insert((source, reverse)) {
                let kind = if matches!(boxes[source].kind, BoxKind::If(_)) {
                    "if"
                } else {
                    "while"
                };
                return Err(path_error(
                    label_position,
                    format!("{kind} exits must use different sides"),
                    "",
                ));
            }
            exit = usize::from(!label);
        } else if matches!(boxes[source].kind, BoxKind::If(_) | BoxKind::While(_)) {
            let node = &boxes[source];
            let kind = if matches!(node.kind, BoxKind::If(_)) {
                "if"
            } else {
                "while"
            };
            return Err(path_error(
                (node.row, node.grid_left),
                format!("{kind} exit requires a true or false label"),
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
                "function map requires exactly one [function start] and at least one [return expression]"
            } else {
                START_END_MESSAGE
            },
        });
    }
    if function_map && boxes.iter().any(|node| matches!(node.kind, BoxKind::End)) {
        return Err(MapError::Message(
            "numeric functions must return a value instead of using [end]".into(),
        ));
    }
    let visited = reachable_boxes(&ordered_exits, starts[0]);
    for (index, node) in boxes.iter().enumerate() {
        if !visited[index] && !matches!(node.kind, BoxKind::Label(_)) {
            warnings.push(Warning {
                row: node.row as usize + 2,
                column: node.left as usize + 1,
            });
        }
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
        if matches!(node.kind, BoxKind::If(_) | BoxKind::While(_)) {
            let problems: Vec<_> = ["true", "false"]
                .into_iter()
                .enumerate()
                .filter_map(|(exit, label)| {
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
            let (kind, maximum) = if matches!(node.kind, BoxKind::While(_)) {
                ("while", 2)
            } else {
                ("if", 1)
            };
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
            BoxKind::Instruction(Instruction::Assign(..)) => "assign",
            BoxKind::Instruction(Instruction::CallAssign(..)) => "call",
            BoxKind::Instruction(Instruction::ChirpText(..)) => "chirp_string",
            BoxKind::Instruction(Instruction::ChirpValue(..)) => "chirp",
            BoxKind::If(_) | BoxKind::While(_) | BoxKind::Label(_) => unreachable!(),
        };
        let expected_in = usize::from(!matches!(node.kind, BoxKind::Start));
        let expected_out = usize::from(!matches!(node.kind, BoxKind::End | BoxKind::Return(_)));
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
            if *next == ordered_exits[*cursor].len() {
                let cursor = *cursor;
                stack.pop();
                path.pop();
                trail[cursor] = None;
                finished[cursor] = true;
                continue;
            }
            let (exit, target) = ordered_exits[*cursor][*next];
            *next += 1;
            if exit == 0 && matches!(boxes[*cursor].kind, BoxKind::While(_)) {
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
    })
}
