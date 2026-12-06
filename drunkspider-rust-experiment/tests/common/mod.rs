use std::io::{self, Write};

pub fn write_input(mut writer: impl Write, input: &[u8]) -> io::Result<()> {
    match writer.write_all(input) {
        // A child can reject a program or finish before consuming optional input.
        // Its exit status and output are still checked by the calling test.
        Err(error) if error.kind() == io::ErrorKind::BrokenPipe => Ok(()),
        result => result,
    }
}

pub fn growing_integer_source(iterations: u32) -> String {
    let prefix = "[start]→[web n = 1]→[web i = 0]→";
    let row =
        format!("{prefix}[while (i < {iterations})]─[true]→[n = n + n]→[n = n + n]→[i = i + 1]┘");
    let start = prefix.chars().count();
    let width = row.chars().count() - start - 2;
    let pad = " ".repeat(start);
    format!(
        "[☕ = {iterations}]\n{pad}┌{}┐\n{pad}↓{}│\n{row}\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[chirp(n)]→[end]\n",
        "─".repeat(width),
        " ".repeat(width)
    )
}

pub fn large_integer_comparison_source(iterations: u32, double_b: bool, condition: &str) -> String {
    let prefix = "[start]→[web n = 1]→[web i = 0]→";
    let loop_row =
        format!("{prefix}[while (i < {iterations})]─[true]→[n = n + n]→[n = n + n]→[i = i + 1]┘");
    let start = prefix.chars().count();
    let width = loop_row.chars().count() - start - 2;
    let pad = " ".repeat(start);
    let after_loop = "[web a = n]→[web b = n]→";
    let update = if double_b {
        "[b = b + n]→"
    } else {
        "[b = b + 0]→"
    };
    let branch_prefix = format!("{pad}{after_loop}{update}");
    let branch = format!("{branch_prefix}[if ({condition})]─[true]→[chirp(\"true\")]→[end]");
    let branch_column = branch_prefix.chars().count();
    format!(
        "[☕ = {iterations}]\n{pad}┌{}┐\n{pad}↓{}│\n{loop_row}\n{pad}│\n{pad}[false]\n{pad}↓\n{branch}\n{}│\n{}[false]\n{}↓\n{}[chirp(\"false\")]→[end]\n",
        "─".repeat(width),
        " ".repeat(width),
        " ".repeat(branch_column),
        " ".repeat(branch_column),
        " ".repeat(branch_column),
        " ".repeat(branch_column),
    )
}

pub fn many_sequential_loops_source(count: usize, cups: usize) -> String {
    assert!(count > 0);
    let prefix = "[start]→[web n = 0]→";
    let mut column = prefix.chars().count();
    let body = "[while (n < 1)]─[true]→[n = n + 1]┘";
    let width = body.chars().count() - 2;
    let mut source = format!(
        "[☕ = {cups}]\n{}┌{}┐\n{}↓{}│\n{prefix}{body}\n{}│\n",
        " ".repeat(column),
        "─".repeat(width),
        " ".repeat(column),
        " ".repeat(width),
        " ".repeat(column)
    );
    for next in 1..count {
        let next_body = format!("[while (n < {})]─[true]→[n = n + 1]┘", next + 1);
        let next_width = next_body.chars().count() - 2;
        source.push_str(&format!(
            "{}[false]{}┌{}┐\n{}↓{}↓{}│\n{}[chirp(n)]→{next_body}\n",
            " ".repeat(column),
            " ".repeat(4),
            "─".repeat(next_width),
            " ".repeat(column),
            " ".repeat(10),
            " ".repeat(next_width),
            " ".repeat(column)
        ));
        column += "[chirp(n)]→".chars().count();
        source.push_str(&format!("{}│\n", " ".repeat(column)));
    }
    source.push_str(&format!(
        "{}[false]\n{}↓\n{}[chirp(n)]→[end]\n",
        " ".repeat(column),
        " ".repeat(column),
        " ".repeat(column)
    ));
    source
}

pub fn many_branches_source(count: usize, selected: usize) -> String {
    many_branches_source_with_exit(count, selected, None)
}

pub fn many_branches_source_with_exit(
    count: usize,
    selected: usize,
    replacement: Option<(usize, &str)>,
) -> String {
    assert!(selected <= count);
    let mut row = format!("[start]→[web n = {selected}]→");
    let mut columns = Vec::with_capacity(count);
    for index in 0..count {
        columns.push(row.chars().count());
        row.push_str(&format!("[if (n > {index})]─[true]→"));
    }
    row.push_str(&format!("[chirp({count})]→[end]"));
    let mut wires = String::new();
    let mut labels = String::new();
    let mut arrows = String::new();
    let mut exits = String::new();
    for (index, column) in columns.into_iter().enumerate() {
        for line in [&mut wires, &mut labels, &mut arrows, &mut exits] {
            line.push_str(&" ".repeat(column - line.chars().count()));
        }
        wires.push('│');
        labels.push_str("[false]");
        arrows.push('↓');
        if let Some((_, exit)) = replacement.filter(|(target, _)| *target == index) {
            exits.push_str(exit);
        } else {
            exits.push_str(&format!("[chirp({index})]→[end]"));
        }
    }
    format!("[☕ = 0]\n{row}\n{wires}\n{labels}\n{arrows}\n{exits}\n")
}

pub const INVALID_MAP_CHARACTERS: &[(char, &str)] = &[
    ('@', "'@'"),
    ('\'', "\"'\""),
    ('\\', "'\\\\'"),
    ('🕷', "'🕷'"),
    ('\u{00a0}', "'\\xa0'"),
    ('\u{200b}', "'\\u200b'"),
    ('\u{e0001}', "'\\U000e0001'"),
];

pub fn invalid_map_character_source(character: char) -> String {
    format!("[☕ = 0]\n[start]→[end] {character}\n")
}

pub const INVALID_UTF8_SEQUENCES: &[&[u8]] = &[
    b"\x80",
    b"\xc0\xaf",
    b"\xe2\x82",
    b"\xf0\x9f\x95",
    b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80",
    b"\xe2\x28\xa1",
];

pub const INVALID_UTF8_PREFIXES: &[&[u8]] = &[
    b"",
    b"\xef\xbb\xbf",
    "[☕ = 0]\n[start]→[chirp(\"🕷\")]\n// ".as_bytes(),
];

pub const LARGE_UNICODE_CASES: &[(&str, u32, &str, Option<&str>)] = &[
    ("ok", 0, "🕷e\u{301}👩\u{200d}💻\n500\n", None),
    (
        "missing",
        1,
        "🕷e\u{301}👩\u{200d}💻\n500\n",
        Some("undefined variable: absent"),
    ),
    (
        "invalid",
        2,
        "",
        Some("unsupported or invalid box [chirp(1.0)]"),
    ),
];

pub fn large_unicode_source(stage: &str) -> String {
    let tail = match stage {
        "ok" => "[end]",
        "missing" => "[chirp(absent)]→[end]",
        "invalid" => "[chirp(1.0)]→[end]",
        _ => panic!("unknown large-map stage: {stage}"),
    };
    format!(
        "[☕ = 0]\n// 日本語 🕷 e\u{301} 👩\u{200d}💻\n[start]→[chirp(\"🕷e\u{301}👩\u{200d}💻\")]→[web n = 0]→{}[chirp(n)]→{tail}\n",
        "[n = n + 1]→".repeat(500)
    )
}

pub fn unicode_loop_source(cups: u32, escaped: bool) -> String {
    let prefix = "[start]→[web n = 0]→";
    let text = if escaped {
        r"\u{1F577}e\u{301}\u{1F469}\u{200D}\u{1F4BB}"
    } else {
        "🕷e\u{301}👩\u{200d}💻"
    };
    let row = format!("{prefix}[while (n < 2)]─[true]→[chirp(\"{text}\")]→[chirp(n)]→[n = n + 1]┘");
    let start = prefix.chars().count();
    let width = row.chars().count() - start - 2;
    let pad = " ".repeat(start);
    format!(
        "[☕ = {cups}]\n{pad}┌{}┐\n{pad}↓{}│\n{row}\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[end]\n",
        "─".repeat(width),
        " ".repeat(width)
    )
}

pub const THREE_DIGIT_ROUNDING_CASES: &[(u32, u32, u32)] = &[
    (499, 0, 0),
    (500, 0, 0),
    (501, 1000, 2000),
    (1499, 1000, 2000),
    (1500, 2000, 2000),
    (1501, 2000, 2000),
    (2500, 2000, 2000),
    (2501, 3000, 4000),
];

pub fn three_digit_rounding_value(suffix: u32) -> String {
    format!("128{}{:04}", "0".repeat(30), suffix)
}

pub fn three_digit_rounding_source(increment: u32) -> String {
    format!(
        "[☕ = 0]\n[start]→[web a = {}]→[a = a + 1]{}→[web b = a]→[a = a + {increment}]→[chirp(a)]→[a = a + 500]→[chirp(a)]→[chirp(b)]→[end]\n",
        "9".repeat(34),
        "→[a = a + a]".repeat(7)
    )
}

pub fn copy_loop_source(cups: u32) -> String {
    let prefix = "[start]→[web count = 0]→[web old = count]→";
    let row = format!(
        "{prefix}[while (count < 2)]─[true]→[web snap = count]→[count = count + 1]→[snap = snap + 10]→[chirp(count)]→[chirp(snap)]→[chirp(old)]┘"
    );
    let start = prefix.chars().count();
    let width = row.chars().count() - start - 2;
    let pad = " ".repeat(start);
    format!(
        "[☕ = {cups}]\n{pad}┌{}┐\n{pad}↓{}│\n{row}\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[end]\n",
        "─".repeat(width),
        " ".repeat(width)
    )
}

pub const INTEGER_POSITIONS: &[&str] = &[
    "web",
    "reassign",
    "chirp",
    "addition_left",
    "addition_right",
    "if_left",
    "if_right",
    "while_left",
    "while_right",
];

pub const INVALID_NUMERIC_LITERALS: &[&str] =
    &["-1", "+1", "1.0", "1_0", "1e3", "0x10", "１２", "١"];

pub fn integer_boundary_literals() -> [(String, bool); 6] {
    [
        ("0".repeat(100), true),
        ("9".repeat(33), true),
        ("9".repeat(34), true),
        (format!("{}{}", "0".repeat(40), "9".repeat(34)), true),
        ("9".repeat(35), false),
        (format!("{}{}", "0".repeat(40), "9".repeat(35)), false),
    ]
}

pub fn integer_case_source(position: &str, literal: &str) -> (String, String) {
    let value = literal.trim_start_matches('0');
    let value = if value.is_empty() { "0" } else { value };
    let prefix = "[☕ = 0]\n[start]→[chirp(7)]→[web n = 0]→";
    let body = match position {
        "web" => format!("[web result = {literal}]→[chirp(result)]"),
        "reassign" => format!("[n = {literal}]→[chirp(n)]"),
        "chirp" => format!("[chirp({literal})]"),
        "addition_left" => format!("[n = {literal} + n]→[chirp(n)]"),
        "addition_right" => format!("[n = n + {literal}]→[chirp(n)]"),
        "if_left" | "while_left" => {
            return (
                condition_case_source(position.starts_with("while"), &format!("{literal} < count")),
                if position.starts_with("while") {
                    "7\n".into()
                } else {
                    "7\n2\n".into()
                },
            );
        }
        "if_right" | "while_right" => {
            return (
                condition_case_source(position.starts_with("while"), &format!("count > {literal}")),
                if position.starts_with("while") {
                    "7\n".into()
                } else {
                    "7\n2\n".into()
                },
            );
        }
        _ => panic!("unknown integer position: {position}"),
    };
    (format!("{prefix}{body}→[end]\n"), format!("7\n{value}\n"))
}

pub const CONDITION_CASES: &[(&str, Option<&str>, bool)] = &[
    ("missing_left < missing_right", Some("missing_left"), false),
    ("count < missing_right", Some("missing_right"), false),
    ("missing_left < count", Some("missing_left"), false),
    ("count < 0", None, false),
    ("count < 1", None, true),
];

pub fn condition_case_source(is_while: bool, condition: &str) -> String {
    let prefix = "[start]→[chirp(7)]→[web count = 0]→";
    let pad = " ".repeat(prefix.chars().count());
    if is_while {
        let row =
            format!("{prefix}[while ({condition})]─[true]→[chirp(count)]→[count = count + 1]┘");
        let width = row.chars().count() - prefix.chars().count() - 2;
        format!(
            "[☕ = 0]\n{pad}┌{}┐\n{pad}↓{}│\n{row}\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[end]\n",
            "─".repeat(width),
            " ".repeat(width)
        )
    } else {
        format!(
            "[☕ = 0]\n{prefix}[if ({condition})]─[true]→[chirp(1)]→[end]\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[chirp(2)]→[end]\n"
        )
    }
}

pub const ASSIGNMENT_CASES: &[(&str, &str, Option<&str>)] = &[
    (
        "[web a = a + a]→[web b = a]→[a = b + a]→[b = a + b]→[chirp(a)]→[chirp(b)]→[end]",
        "7\n24\n36\n",
        None,
    ),
    ("[x = x]→[end]", "7\n", Some("x")),
    ("[web x = x + 1]→[end]", "7\n", Some("x")),
    (
        "[x = missing_left + missing_right]→[end]",
        "7\n",
        Some("missing_left"),
    ),
    ("[a = a + missing]→[end]", "7\n", Some("missing")),
    ("[a = missing + a]→[end]", "7\n", Some("missing")),
];

pub fn assignment_case_source(tail: &str) -> String {
    format!("[☕ = 0]\n[start]→[chirp(7)]→[web a = 3]→[a = a + a]→{tail}\n")
}

pub fn maximum_caffeine_loop_source(limit: u32) -> String {
    let prefix = "[start]→[web count = 0]→";
    let row =
        format!("{prefix}[while (count < {limit})]─[true]→[chirp(count)]→[count = count + 1]┘");
    let start = prefix.chars().count();
    let end = row.chars().count() - 1;
    let pad = " ".repeat(start);
    format!(
        "[☕ = 10000]\n{pad}┌{}┐\n{pad}↓{}│\n{row}\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[end]\n",
        "─".repeat(end - start - 1),
        " ".repeat(end - start - 1)
    )
}

pub fn directional_branch_source(
    up: bool,
    condition: &str,
    missing: bool,
) -> (String, usize, usize) {
    let value = if missing { "missing" } else { "n" };
    if up {
        let prefix = "[start]→[chirp(9)]→[web n = 1]→";
        let pad = " ".repeat(prefix.chars().count());
        (
            format!(
                "[☕ = 0]\n{pad}[end]\n{pad}↑\n{pad}[chirp({value})]\n{pad}↑\n{pad}[true]\n{pad}│\n{prefix}[if ({condition})]\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[chirp(2)]→[end]\n"
            ),
            4,
            prefix.chars().count() + 1,
        )
    } else {
        let left = format!("[end]←[chirp({value})]←[true]─");
        let pad = " ".repeat(left.chars().count());
        (
            format!(
                "[☕ = 0]\n{left}[if ({condition})]←[web n = 1]←[chirp(9)]←[start]\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[chirp(2)]→[end]\n"
            ),
            2,
            7,
        )
    }
}

pub fn branch_repair_source(
    condition: bool,
    true_value: &str,
    false_value: &str,
) -> (String, usize) {
    let prefix = concat!("[start]→[chirp(\"before\")]→[web value = 7]→",);
    let selected = format!("[if ({condition})]─[true]→");
    let column = prefix.chars().count() + selected.chars().count() + 1;
    let padding = " ".repeat(prefix.chars().count());
    (
        format!(
            "[☕ = 0]\n{prefix}{selected}[chirp({true_value})]→[end]\n{padding}│\n{padding}[false]\n{padding}↓\n{padding}[chirp({false_value})]→[end]\n"
        ),
        column,
    )
}

pub fn loop_suggestions_source(cups: u32, limit: u32, threshold: u32) -> (String, usize, usize) {
    let prefix = concat!(
        "[start]→[chirp(\"before\")]→[web count_a = 0]→",
        "[web count_b = 0]→[web count_c = 0]→[web n = 0]→"
    );
    let conditional = format!("[while (n < {limit})]─[true]→");
    let body = format!("[if (n < {threshold})]─[true]→[web count_d = 0]→[n = n + 1]┘");
    let outer = prefix.chars().count();
    let inner = outer + conditional.chars().count();
    let corner = outer + conditional.chars().count() + body.chars().count() - 1;
    let source = format!(
        "[☕ = {cups}]\n{}┌{}┐\n{}↓{}│\n{prefix}{conditional}{body}\n{}│{}│\n{}[false]{}[false]\n{}↓{}↓\n{}[end]{}[chirp(count)]→[end]\n",
        " ".repeat(outer),
        "─".repeat(corner - outer - 1),
        " ".repeat(outer),
        " ".repeat(corner - outer - 1),
        " ".repeat(outer),
        " ".repeat(inner - outer - 1),
        " ".repeat(outer),
        " ".repeat(inner - outer - 7),
        " ".repeat(outer),
        " ".repeat(inner - outer - 1),
        " ".repeat(outer),
        " ".repeat(inner - outer - 5)
    );
    (source, outer + 1, inner + 1)
}

pub const STRING_CASES: &[(&str, &str)] = &[
    (r#""""#, ""),
    (r#""plain""#, "plain"),
    (r#""a\"b\\c\n\t""#, "a\"b\\c\n\t"),
    (r#""\u{0}""#, "\0"),
    (r#""\u{7F}\u{80}""#, "\u{7f}\u{80}"),
    (r#""\u{D7FF}\u{E000}""#, "\u{d7ff}\u{e000}"),
    (r#""\u{10FFFF}""#, "\u{10ffff}"),
    (r#""\u{1f577}\u{002615}""#, "🕷☕"),
    (r#""日本語🕷☕""#, "日本語🕷☕"),
    (r#""e\u{301}👩‍💻""#, "e\u{301}👩‍💻"),
    (r#""[箱] → │ //""#, "[箱] → │ //"),
];

pub fn string_case_source(literal: &str, missing: bool) -> (String, usize) {
    let prefix = format!("[start]→[chirp({literal})]→");
    let offset = prefix.chars().count() + 1;
    let last = if missing {
        "[chirp(missing)]"
    } else {
        r#"[chirp("終")]"#
    };
    (format!("[☕ = 0]\n{prefix}{last}→[end]\n"), offset)
}

pub const LARGE_ROUNDING_CASES: &[(u32, u32, u32)] = &[
    (0, 49, 0),
    (0, 50, 0),
    (0, 51, 100),
    (0, 149, 100),
    (0, 150, 200),
    (0, 250, 200),
    (0, 251, 300),
    (100, 49, 100),
    (100, 50, 200),
    (100, 149, 200),
    (100, 150, 200),
    (100, 250, 400),
];

pub fn large_rounding_source(initial: u32, increment: u32) -> String {
    let prefix = format!(
        "[start]→[web a = {}]→[a = a + 1]{}→[a = a + {initial}]→[web b = a]→[a = a + {increment}]→[chirp(b)]→[chirp(a)]→",
        "9".repeat(34),
        "→[a = a + a]".repeat(4)
    );
    let padding = " ".repeat(prefix.chars().count());
    format!(
        "[☕ = 0]\n{prefix}[if (b < a)]─[true]→[chirp(1)]→[end]\n{padding}│\n{padding}[false]\n{padding}↓\n{padding}[chirp(2)]→[end]\n"
    )
}

pub const CARRY_ROUNDING_CASES: &[(u32, u32)] =
    &[(0, 0), (1, 0), (5, 0), (6, 0), (7, 10), (15, 10), (16, 20)];

pub fn carry_rounding_source(increment: u32) -> String {
    let prefix = format!(
        "[start]→[web a = {}]→[web b = a]→[a = a + {increment}]→[chirp(b)]→[chirp(a)]→",
        "9".repeat(34)
    );
    let padding = " ".repeat(prefix.chars().count());
    format!(
        "[☕ = 0]\n{prefix}[if (a > b)]─[true]→[chirp(1)]→[end]\n{padding}│\n{padding}[false]\n{padding}↓\n{padding}[chirp(2)]→[end]\n"
    )
}

pub fn carry_rounding_expected(increment: u32, suffix: u32) -> (String, String) {
    let before = "9".repeat(34);
    let after = if increment == 0 {
        before.clone()
    } else {
        format!("1{}{:02}", "0".repeat(32), suffix)
    };
    let output = format!(
        "{before}\n{after}\n{}\n",
        if increment == 0 { 2 } else { 1 }
    );
    (after, output)
}

pub fn rounded_loop_source(cups: u32, increment: u32) -> (String, usize) {
    let prefix = format!(
        "[start]→[web count = {}]→[web limit = count + 11]→",
        "9".repeat(34)
    );
    let row = format!(
        "{prefix}[while (count < limit)]─[true]→[chirp(count)]→[count = count + {increment}]┘"
    );
    let start = prefix.chars().count();
    let corner = row.chars().count() - 1;
    let padding = " ".repeat(start);
    let wire = "─".repeat(corner - start - 1);
    let space = " ".repeat(corner - start - 1);
    (
        format!(
            "[☕ = {cups}]\n{padding}┌{wire}┐\n{padding}↓{space}│\n{row}\n{padding}│\n{padding}[false]\n{padding}↓\n{padding}[end]\n"
        ),
        start + 1,
    )
}
