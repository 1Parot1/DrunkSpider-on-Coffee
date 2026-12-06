mod common;

use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

fn fixture(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../compat-tests/materials")
        .join(name)
}

#[test]
fn growth_loop_outputs_integers_beyond_python_runtime_digit_limit() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-growth-output-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("growth.dso");
    for (iterations, digits) in [(0, 1), (1, 1), (1063, 640), (1064, 641)] {
        std::fs::write(&path, common::growing_integer_source(iterations)).unwrap();
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(&path)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(0), "{iterations}");
        assert_eq!(output.stdout.len(), digits + 1, "{iterations}");
        assert!(output.stdout[..digits].iter().all(u8::is_ascii_digit));
        assert_eq!(output.stdout.last(), Some(&b'\n'));
        assert!(output.stderr.is_empty());
        if iterations == 0 {
            assert_eq!(output.stdout, b"1\n");
        } else if iterations == 1 {
            assert_eq!(output.stdout, b"4\n");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn unsupported_map_character_diagnostics_show_position_and_representation() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-map-char-repr-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("invalid.dso");
    let name = path.to_str().unwrap();
    for (character, representation) in common::INVALID_MAP_CHARACTERS
        .iter()
        .copied()
        .chain([('\u{301}', "'\\u0301'")])
    {
        std::fs::write(&path, common::invalid_map_character_source(character)).unwrap();
        let expected = format!(
            "{name}:2:15: error: unsupported map character {representation}\n  location: line 2, column 15 (code-point offset, not display cells)\n  2 | [start]→[end] >>{character}<<\n  hint: Use instruction boxes, arrows, or supported wire characters; text is not skipped.\n"
        );
        for (command, flag) in [
            ("check", None),
            ("check", Some("--strict-unreachable")),
            ("run", None),
            ("run", Some("--strict-unreachable")),
            ("run", Some("--spidercam")),
            ("run", Some("--spidercam-step")),
        ] {
            let mut args = vec![command, name];
            if let Some(flag) = flag {
                args.push(flag);
            }
            let result = with_input(&args, "\n");
            assert_eq!(result.status.code(), Some(2), "{character:?} {args:?}");
            assert!(result.stdout.is_empty(), "{character:?} {args:?}");
            assert_eq!(result.stderr, expected.as_bytes(), "{character:?} {args:?}");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn malformed_utf8_source_reports_first_invalid_byte_before_execution() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-invalid-utf8-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("invalid.dso");
    let name = path.to_str().unwrap();
    for &prefix in common::INVALID_UTF8_PREFIXES {
        for &invalid in common::INVALID_UTF8_SEQUENCES {
            std::fs::write(&path, [prefix, invalid].concat()).unwrap();
            for (command, flag) in [
                ("check", None),
                ("check", Some("--strict-unreachable")),
                ("run", None),
                ("run", Some("--strict-unreachable")),
                ("run", Some("--spidercam")),
                ("run", Some("--spidercam-step")),
            ] {
                let mut args = vec![command, name];
                if let Some(flag) = flag {
                    args.push(flag);
                }
                let output = with_input(&args, "\n");
                let context = format!("prefix={prefix:?} invalid={invalid:?} {args:?}");
                assert_eq!(output.status.code(), Some(2), "{context}");
                assert!(output.stdout.is_empty(), "{context}");
                assert_eq!(
                    output.stderr,
                    format!("{name}: invalid UTF-8 at byte {}\n", prefix.len() + 1).as_bytes(),
                    "{context}"
                );
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn source_errors_match_python_diagnostics() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-source-errors-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    let cases: &[(&[u8], &str)] = &[
        (b"", "line 1: expected [☕ = integer] declaration"),
        (
            "[☕ = -1]\n[start]→[end]".as_bytes(),
            "line 1: expected [☕ = integer] declaration",
        ),
        (
            "[☕ = 1x]\n[start]→[end]".as_bytes(),
            "line 1: expected [☕ = integer] declaration",
        ),
        (
            "[☕ = 10001]\n[start]→[end]".as_bytes(),
            "line 1: caffeine must be between 0 and 10000",
        ),
        (
            "[☕ = 000000100000]\n".as_bytes(),
            "line 1: caffeine must be between 0 and 10000",
        ),
        (
            "[☕ = 0]\n // comment\n \n".as_bytes(),
            "missing execution map",
        ),
        (
            "[☕ = 0]\r[start]→[end]".as_bytes(),
            "unsupported control character U+000D",
        ),
        (
            "[☕ = 0]\n\t".as_bytes(),
            "unsupported control character U+0009",
        ),
        (
            "[☕ = 0]\n\u{0085}".as_bytes(),
            "unsupported control character U+0085",
        ),
        (
            "[☕ = 0]\n\u{2028}".as_bytes(),
            "prohibited character U+2028",
        ),
        (
            "[☕ = 0]\n\u{2029}".as_bytes(),
            "prohibited character U+2029",
        ),
        (
            "[☕ = 0]\n\u{feff}".as_bytes(),
            "prohibited character U+FEFF",
        ),
        (b"\xef\xbb\xbf[bad]\xff", "invalid UTF-8 at byte 9"),
        (b"\xf0\x9f", "invalid UTF-8 at byte 1"),
    ];
    for (source, message) in cases {
        std::fs::write(&path, source).unwrap();
        for command in ["check", "run"] {
            for strict in [false, true] {
                let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
                process.arg(command).arg(&path);
                if strict {
                    process.arg("--strict-unreachable");
                }
                let output = process.output().unwrap();
                assert_eq!(output.status.code(), Some(2), "{message}");
                assert!(output.stdout.is_empty(), "{message}");
                assert_eq!(
                    String::from_utf8(output.stderr).unwrap(),
                    format!("{}: {message}\n", path.display())
                );
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn file_read_errors_report_path_and_cause_without_executing() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-file-errors-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let missing = directory.join("missing source 🕷.dso");
    let source_directory = directory.join("source directory 🕷");
    std::fs::create_dir(&source_directory).unwrap();
    for path in [&missing, &source_directory] {
        let error = std::fs::read(path).unwrap_err();
        let expected = format!("cannot read {}: {error}\n", path.display());
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{command} {flags:?}");
            assert!(output.stdout.is_empty(), "{command} {flags:?}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{command} {flags:?}"
            );
        }
    }
    std::fs::remove_dir(source_directory).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn relative_source_path_is_preserved_in_diagnostics() {
    let directory = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (command, path, status, stdout, diagnostic) in [
        ("check", "./box_unknown.dso", 2, "", ": error:"),
        ("run", "./mixed_missing.dso", 1, "before\n", ": error:"),
        ("check", "./unreachable_unicode.dso", 0, "", ": warning:"),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .current_dir(&directory)
            .args([command, path])
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(status), "{path}");
        assert_eq!(output.stdout, stdout.as_bytes(), "{path}");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.starts_with(&format!("{path}:")), "{stderr}");
        assert!(stderr.contains(diagnostic), "{stderr}");
    }
}

#[test]
fn map_character_and_inline_comment_diagnostics_include_exact_location() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, row, column, marked, message, hint) in [
        (
            "map_inline_comment.dso",
            3,
            28,
            "[start]→[chirp(\"線\")]→[end] >>/<</ note",
            "comments must be on their own line",
            "Move // and its text to a separate line; comment lines cannot bridge path gaps.",
        ),
        (
            "map_unexpected_unicode.dso",
            2,
            28,
            "[start]→[chirp(\"線\")]→[end] >>🕷<<",
            "unsupported map character '🕷'",
            "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
        ),
        (
            "map_unexpected_quote.dso",
            2,
            15,
            "[start]→[end] >>'<<",
            "unsupported map character \"'\"",
            "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
        ),
    ] {
        let path = base.join(name);
        let expected = format!(
            "{}:{row}:{column}: error: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}\n  hint: {hint}\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{name} {command} {flags:?}");
            assert!(output.stdout.is_empty(), "{name}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{name}"
            );
        }
    }
}

#[test]
fn malformed_box_reports_opening_bracket_without_execution() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, column, marked) in [
        (
            "box_unclosed.dso",
            22,
            "[start]→[chirp(\"線\")]→>>[<<chirp(0)→[end]",
        ),
        (
            "box_unclosed_quote.dso",
            9,
            "[start]→>>[<<chirp(\"not closed)]→[end]",
        ),
        ("box_nested.dso", 9, "[start]→>>[<<web x = 1[2]]→[end]"),
    ] {
        let path = base.join(name);
        let expected = format!(
            "{}:2:{column}: error: expected an instruction box\n  location: line 2, column {column} (code-point offset, not display cells)\n  2 | {marked}\n  hint: Check matching brackets and string quotes.\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{name}");
            assert!(output.stdout.is_empty(), "{name}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{name}"
            );
        }
    }
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(base.join("box_quoted_brackets.dso"))
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(0));
    assert_eq!(output.stdout, b"[x] \"[y]\"\n");
    assert!(output.stderr.is_empty());
}

#[test]
fn unknown_instruction_and_padded_label_report_box_syntax() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, row, column, marked, message) in [
        (
            "box_unknown.dso",
            2,
            22,
            "[start]→[chirp(\"線\")]→>>[<<chirpp(1)]→[end]",
            "unsupported or invalid box [chirpp(1)]",
        ),
        (
            "box_padded_label.dso",
            3,
            3,
            "  >>[<< true ]",
            "exit labels cannot contain padding spaces",
        ),
    ] {
        let path = base.join(name);
        let expected = format!(
            "{}:{row}:{column}: error: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}\n  hint: Check the box syntax and the prototype's supported instructions.\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{name}");
            assert!(output.stdout.is_empty(), "{name}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{name}"
            );
        }
    }
}

#[test]
fn malformed_instruction_boxes_report_python_syntax_error() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-invalid-instructions-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    for body in [
        "chirp()",
        "chirp(-1)",
        "chirp(1 + 2)",
        "chirp(\"ok\" extra)",
        r#"chirp("\q" extra)"#,
        "n =",
        "n = 1 +",
        "n = + 1",
        "n = 1 + 2 + 3",
        "n = 1 = 2",
        "1n = 1",
        "web 1n = 2",
        "webn 1 = 2",
        "🕸 = 2",
        "n = \"x\"",
        "chirp (1)",
    ] {
        let line = format!("[start]→[chirp(\"線\")]→[{body}]→[end]");
        std::fs::write(&path, format!("[☕ = 0]\n{line}\n")).unwrap();
        let marked = line.replacen(&format!("[{body}]"), &format!(">>[<<{body}]"), 1);
        let expected = format!(
            "{}:2:22: error: unsupported or invalid box [{body}]\n  location: line 2, column 22 (code-point offset, not display cells)\n  2 | {marked}\n  hint: Check the box syntax and the prototype's supported instructions.\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{body}");
            assert!(output.stdout.is_empty(), "{body}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{body}"
            );
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn web_can_be_used_as_an_assignment_variable() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-web-variable-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    std::fs::write(
        &path,
        "[☕ = 0]\n[start]→[web = 1]→[web  = web + 1]→[web web = web + 1]→[chirp(web)]→[end]\n",
    )
    .unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(&path)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(0));
    assert_eq!(output.stdout, b"3\n");
    assert!(output.stderr.is_empty());
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn oversized_instruction_integers_report_box_location_and_respect_syntax() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-integer-diagnostics-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    let big = "12345678901234567890123456789012345";
    for (body, valid_syntax) in [
        (format!("chirp({big})"), true),
        (format!(" chirp( 00{big} ) "), true),
        (format!("web number = {big}"), true),
        (format!("web = {big}"), true),
        (format!("🕸 web = {big}"), true),
        (format!("🕸 number = 1 + {big}"), true),
        (format!("number = {big} + other"), true),
        (format!("number = {big} + !"), false),
        (format!("number = {big} + 1 + 2"), false),
    ] {
        let line = format!("[start]→[chirp(\"線\")]→[{body}]→[end]");
        std::fs::write(&path, format!("[☕ = 0]\n{line}\n")).unwrap();
        let marked = line.replacen(&format!("[{body}]"), &format!(">>[<<{body}]"), 1);
        let message = if valid_syntax {
            "integer literal exceeds 34 significant digits".to_string()
        } else {
            format!("unsupported or invalid box [{}]", body.trim_matches(' '))
        };
        let expected = format!(
            "{}:2:22: error: {message}\n  location: line 2, column 22 (code-point offset, not display cells)\n  2 | {marked}\n  hint: Check the box syntax and the prototype's supported instructions.\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{body}");
            assert!(output.stdout.is_empty(), "{body}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{body}"
            );
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn duplicate_exits_are_validated_after_all_paths_are_traced() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-duplicate-exits-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    for (source, row, column, marked, message, hint) in [
        (
            "[☕ = 0]\n[start]→[end]\n↓\n[end]\n",
            2,
            1,
            ">>[<<start]→[end]",
            "[start] requires 1 output paths; got 2",
            "Check arrow directions and connections; paths cannot branch or merge here.",
        ),
        (
            "[☕ = 0]\n[start]→[if (true)]─[true]→[end]\n        │\n        [true]\n        ↓\n        [end]\n",
            2,
            9,
            "[start]→>>[<<if (true)]─[true]→[end]",
            "true exit duplicated; false exit missing",
            "",
        ),
        (
            "[☕ = 0]\n[start]→[while (true)]─[true]→[end]\n        │\n        [true]\n        ↓\n        [end]\n",
            2,
            9,
            "[start]→>>[<<while (true)]─[true]→[end]",
            "true exit duplicated; false exit missing",
            "",
        ),
        (
            "[☕ = 0]\n[start]→[if (true)]─[false]→[end]\n        │\n        [false]\n        ↓\n        [end]\n",
            2,
            9,
            "[start]→>>[<<if (true)]─[false]→[end]",
            "true exit missing; false exit duplicated",
            "",
        ),
        (
            "[☕ = 0]\n[chirp(1)]→[end]\n↓\n[end]\n",
            2,
            1,
            ">>[<<chirp(1)]→[end]",
            "map requires exactly one [start] and at least one [end]",
            "",
        ),
    ] {
        std::fs::write(&path, source).unwrap();
        let hint_line = if hint.is_empty() {
            String::new()
        } else {
            format!("\n  hint: {hint}")
        };
        let expected = format!(
            "{}:{row}:{column}: error: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}{hint_line}\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{source}");
            assert!(output.stdout.is_empty(), "{source}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{source}"
            );
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn duplicate_exits_preserve_reachability_warnings_and_other_errors() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-duplicate-exit-warnings-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    std::fs::write(&path, "[☕ = 0]\n[start]→[end]\n↓\n[end]\n[chirp(1)]\n").unwrap();
    let name = path.display();
    let expected = format!(
        "{name}:5:1: warning: unreachable box: no path from [start]\n  location: line 5, column 1 (code-point offset, not display cells)\n  5 | >>[<<chirp(1)]\n  hint: Connect this box to the execution path, or remove it.\n\
         {name}:2:1: error: [start] requires 1 output paths; got 2\n  location: line 2, column 1 (code-point offset, not display cells)\n  2 | >>[<<start]→[end]\n  hint: Check arrow directions and connections; paths cannot branch or merge here.\n\
         {name}:5:1: error: [chirp] requires 1 output paths; got 0\n  location: line 5, column 1 (code-point offset, not display cells)\n  5 | >>[<<chirp(1)]\n  hint: Check arrow directions and connections; paths cannot branch or merge here.\n"
    );
    for (command, flags) in [
        ("check", &[][..]),
        ("check", &["--strict-unreachable"][..]),
        ("run", &[][..]),
        ("run", &["--strict-unreachable"][..]),
        ("run", &["--spidercam"][..]),
        ("run", &["--spidercam-step"][..]),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg(command)
            .arg(&path)
            .args(flags)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(2));
        assert!(output.stdout.is_empty());
        assert_eq!(String::from_utf8(output.stderr).unwrap(), expected);
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn branch_path_errors_report_python_locations_and_hints() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-branch-path-errors-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    let cases = [
        (
            "[☕ = 0]\n>>[<<if (true)]→[end]",
            "if exit requires a true or false label",
            "",
        ),
        (
            "[☕ = 0]\n>>[<<while (true)]→[end]",
            "while exit requires a true or false label",
            "",
        ),
        (
            "[☕ = 0]\n[true] >>→<<[end]",
            "gap between exit label and arrow",
            "Remove spaces after the exit label.",
        ),
        (
            "[☕ = 0]\n>>[<<true]→[end]",
            "exit label requires one adjacent ─ stem",
            "",
        ),
        (
            "[☕ = 0]\n>>[<<true]\n↓\n[end]",
            "exit label requires one adjacent │ stem",
            "",
        ),
        (
            "[☕ = 0]\n[start]─>>[<<true]→[end]",
            "exit label must belong to a while or if box",
            "",
        ),
        (
            "[☕ = 0]\n─>>[<<true]→[end]",
            "exit label must belong to a while or if box",
            "",
        ),
        (
            "[☕ = 0]\n>>[<<true]\n ↓\n [end]",
            "vertical label paths must align with '['",
            "",
        ),
        (
            "[☕ = 0]\n[if (true)]─>>[<<true]→[end]\n            ↓\n            [end]",
            "exit label is shared by multiple paths",
            "",
        ),
        (
            "[☕ = 0]\n[if (true)]\n│     │\n[true]>>[<<false]\n↓     ↓\n[end] [end]",
            "if exits must use different sides",
            "",
        ),
        (
            "[☕ = 0]\n[while (true)]\n│     │\n[true]>>[<<false]\n↓     ↓\n[end] [end]",
            "while exits must use different sides",
            "",
        ),
    ];
    for (marked_source, message, hint) in cases {
        let lines: Vec<_> = marked_source.lines().collect();
        let (line_index, marked) = lines
            .iter()
            .enumerate()
            .find(|(_, line)| line.contains(">>"))
            .unwrap();
        let marker = marked.find(">>").unwrap();
        let column = marked[..marker].chars().count() + 1;
        let row = line_index + 1;
        let source = marked_source.replace(">>", "").replace("<<", "");
        std::fs::write(&path, format!("{source}\n")).unwrap();
        let hint_line = if hint.is_empty() {
            String::new()
        } else {
            format!("\n  hint: {hint}")
        };
        let expected = format!(
            "{}:{row}:{column}: error: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}{hint_line}\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{marked_source}");
            assert!(output.stdout.is_empty(), "{marked_source}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{marked_source}"
            );
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn invalid_branch_conditions_report_box_and_reason() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-conditions-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    for (body, message) in [
        ("if (count)", "unsupported if condition"),
        ("while (x = 1)", "unsupported while condition"),
        ("if ()", "unsupported if condition"),
        ("while (true ==)", "unsupported while condition"),
        ("if (1 <> 2)", "unsupported if condition"),
        (
            "if (12345678901234567890123456789012345 < x)",
            "integer literal exceeds 34 significant digits",
        ),
        (
            "while (x >= 12345678901234567890123456789012345)",
            "integer literal exceeds 34 significant digits",
        ),
        (
            "if (12345678901234567890123456789012345 < !)",
            "unsupported if condition",
        ),
        (
            "while (true) extra",
            "unsupported or invalid box [while (true) extra]",
        ),
    ] {
        let line = format!("[start]→[chirp(\"線\")]→[{body}]→[end]");
        std::fs::write(&path, format!("[☕ = 0]\n{line}\n")).unwrap();
        let marked = line.replacen(&format!("[{body}]"), &format!(">>[<<{body}]"), 1);
        let expected = format!(
            "{}:2:22: error: {message}\n  location: line 2, column 22 (code-point offset, not display cells)\n  2 | {marked}\n  hint: Check the box syntax and the prototype's supported instructions.\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{body}");
            assert!(output.stdout.is_empty(), "{body}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{body}"
            );
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn unicode_alignment_errors_report_exact_position_and_hint() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, row, column, marked) in [
        (
            "unicode_branch_alignment.dso",
            2,
            22,
            "[start]→[chirp(\"線\")]→>>[<<if (true)]→[end]",
        ),
        (
            "unicode_wire_alignment.dso",
            2,
            22,
            "[start]→[chirp(\"線\")]─>>→<<[end]",
        ),
        (
            "unicode_vertical_alignment.dso",
            4,
            14,
            "[chirp(\"漢\")]>><<",
        ),
        (
            "unicode_vertical_missing_target.dso",
            4,
            10,
            "[chirp(\"漢>>\"<<)]",
        ),
    ] {
        let path = base.join(name);
        let expected = format!(
            "{}:{row}:{column}: error: Unicode cell alignment is not supported at this position\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}\n  hint: Place this connection before non-ASCII box contents, or use ASCII contents. In string literals, use Unicode escapes such as \\u{{1F577}}.\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{name}");
            assert!(output.stdout.is_empty(), "{name}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{name}"
            );
        }
    }
}

#[test]
fn arrow_target_errors_point_to_arrow_before_execution() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-arrow-errors-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    let hint = "\n  hint: Horizontal arrows allow spaces before boxes; vertical arrows need a box on the adjacent row.";
    let missing = "arrow must point into a box";
    let both = "arrow must point into a box; source is also missing";
    let label = "arrows must point into executable boxes";
    for (map, row, column, marked, message, suffix) in [
        ("[start]→", 2, 8, "[start]>>→<<", missing, hint),
        ("→", 2, 1, ">>→<<", both, hint),
        ("─→", 2, 2, "─>>→<<", missing, hint),
        ("←[start]", 2, 1, ">>←<<[start]", missing, hint),
        ("←", 2, 1, ">>←<<", both, hint),
        ("[start]\n↓", 3, 1, ">>↓<<", missing, hint),
        ("↓", 2, 1, ">>↓<<", both, hint),
        ("↑\n[start]", 2, 1, ">>↑<<", missing, hint),
        ("↑", 2, 1, ">>↑<<", both, hint),
        ("[start]→[true]", 2, 8, "[start]>>→<<[true]", label, ""),
        (
            "[start]→[chirp(\"線\")]→",
            2,
            21,
            "[start]→[chirp(\"線\")]>>→<<",
            missing,
            hint,
        ),
    ] {
        std::fs::write(&path, format!("[☕ = 0]\n{map}\n")).unwrap();
        let expected = format!(
            "{}:{row}:{column}: error: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}{suffix}\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{map}");
            assert!(output.stdout.is_empty(), "{map}");
            assert_eq!(String::from_utf8(output.stderr).unwrap(), expected, "{map}");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn broken_wire_diagnostics_show_positions_and_tracing_hints() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-wire-errors-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    let broken = "broken path; expected a wire or source box";
    let direction = "wire direction does not match path";
    let broken_hint =
        "Wires must touch with matching ports, including at the source box; spaces are not wires.";
    for (map, row, column, marked, message, hint) in [
        ("[start]─ →[end]", 2, 10, "[start]─ >>→<<[end]",
         "gap between wire and arrow",
         "The last wire must touch the arrow; spaces are allowed only between horizontal arrows and boxes.".to_owned()),
        ("│→[end]", 2, 1, ">>│<<→[end]", direction,
         "Use a corner whose two ports match the incoming and outgoing directions.".to_owned()),
        ("[end]←│", 2, 7, "[end]←>>│<<", direction,
         "Use a corner whose two ports match the incoming and outgoing directions.".to_owned()),
        ("─→[end]", 2, 2, "─>>→<<[end]", broken,
         format!("Tracing backward leaves the source map. {broken_hint}")),
        ("[end]←─", 2, 6, "[end]>>←<<─", broken,
         format!("Tracing backward stops at line 2, code-point offset 8. {broken_hint}")),
        ("[end]\n↑\n\n// trailing comment", 3, 1, ">>↑<<", broken,
         format!("Tracing backward leaves the source map. {broken_hint}")),
        ("[end]\n↑\n│\n// 🕷 comment\n[start]", 3, 1, ">>↑<<", broken,
         format!("Tracing backward stops at line 5, code-point offset 1. {broken_hint}")),
        ("[end]\n↑\n│\n// 🕷 comment", 3, 1, ">>↑<<", broken,
         format!("Tracing backward leaves the source map. {broken_hint}")),
        ("[end]\n↑\n│\n    \n[start]", 3, 1, ">>↑<<", broken,
         format!("Tracing backward stops at line 5, code-point offset 1. {broken_hint}")),
    ] {
        std::fs::write(&path, format!("[☕ = 0]\n{map}\n")).unwrap();
        let expected = format!(
            "{}:{row}:{column}: error: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}\n  hint: {hint}\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]), ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]), ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]), ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command).arg(&path).args(flags).output().unwrap();
            assert_eq!(output.status.code(), Some(2), "{map}");
            assert!(output.stdout.is_empty(), "{map}");
            assert_eq!(String::from_utf8(output.stderr).unwrap(), expected, "{map}");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn large_unicode_comment_preserves_horizontal_and_vertical_paths() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-comment-paths-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    let comment = format!("// {}", "🕷x".repeat(100_000));
    for (map, expected) in [
        ("[start]    →    [chirp(1)] → [end]", "1\n"),
        ("[start]\n↓\n[chirp(\"線\")]\n↓\n[end]", "線\n"),
    ] {
        std::fs::write(&path, format!("[☕ = 0]\n{comment}\n{map}\n")).unwrap();
        for (command, strict) in [
            ("check", false),
            ("check", true),
            ("run", false),
            ("run", true),
        ] {
            let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
            process.arg(command).arg(&path);
            if strict {
                process.arg("--strict-unreachable");
            }
            let output = process.output().unwrap();
            let context = format!("{map:?}, {command}, strict={strict}");
            assert_eq!(output.status.code(), Some(0), "{context}");
            assert_eq!(
                output.stdout,
                if command == "run" { expected } else { "" }.as_bytes(),
                "{context}"
            );
            assert!(output.stderr.is_empty(), "{context}");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn long_horizontal_spaces_and_unicode_work_in_both_directions() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-horizontal-spaces-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    let spaces = " ".repeat(100_000);
    for map in [
        format!("[start]{spaces}→{spaces}[chirp(\"線\")] {spaces}→{spaces}[end]"),
        format!("[end]{spaces}←{spaces}[chirp(\"線\")] {spaces}←{spaces}[start]"),
    ] {
        std::fs::write(&path, format!("[☕ = 0]\n{map}\n")).unwrap();
        for (command, strict) in [
            ("check", false),
            ("check", true),
            ("run", false),
            ("run", true),
        ] {
            let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
            process.arg(command).arg(&path);
            if strict {
                process.arg("--strict-unreachable");
            }
            let output = process.output().unwrap();
            assert_eq!(output.status.code(), Some(0), "{command}, strict={strict}");
            assert_eq!(
                output.stdout,
                if command == "run" { "線\n" } else { "" }.as_bytes()
            );
            assert!(output.stderr.is_empty());
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn invalid_string_escapes_report_box_location_and_reason() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-escape-errors-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("source.dso");
    for (body, message) in [
        (r#"chirp("\q")"#, r"unsupported escape: \q"),
        (r#"chirp("\/")"#, r"unsupported escape: \/"),
        (r#"chirp("\u{}")"#, "invalid Unicode escape"),
        (r#"chirp("\u{1234567}")"#, "invalid Unicode escape"),
        (
            r#"chirp("\u{D800}")"#,
            "Unicode escape is not a scalar value",
        ),
        (
            r#"chirp("\u{110000}")"#,
            "Unicode escape is not a scalar value",
        ),
        (r#" chirp( "\q" ) "#, r"unsupported escape: \q"),
    ] {
        let line = format!("[start]→[chirp(\"線\")]→[{body}]→[end]");
        std::fs::write(&path, format!("[☕ = 0]\n{line}\n")).unwrap();
        let marked = line.replacen(&format!("[{body}]"), &format!(">>[<<{body}]"), 1);
        let expected = format!(
            "{}:2:22: error: {message}\n  location: line 2, column 22 (code-point offset, not display cells)\n  2 | {marked}\n  hint: Check the box syntax and the prototype's supported instructions.\n",
            path.display()
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{body}");
            assert!(output.stdout.is_empty(), "{body}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{body}"
            );
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn runtime_diagnostics_show_source_position_and_hint() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, row, column, message, stdout, hint) in [
        (
            "mixed_missing.dso",
            4,
            9,
            "undefined variable: missing",
            "before\n",
            "Assign missing before reading",
        ),
        (
            "addition_missing.dso",
            3,
            31,
            "undefined variable: missing_left",
            "before\n",
            "Assign missing_left before reading",
        ),
        (
            "if_missing.dso",
            2,
            27,
            "undefined variable: missing",
            "before\n",
            "Assign missing before reading",
        ),
        (
            "missing_unicode.dso",
            2,
            22,
            "undefined variable: missing",
            "🕷\n",
            "Assign missing before reading",
        ),
        (
            "loop_exhausted.dso",
            4,
            25,
            "caffeine exhausted before while body",
            "0\n1\n",
            "Remaining caffeine: 0",
        ),
    ] {
        let path = base.join(name);
        for camera in [false, true] {
            let mut command = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
            command.arg("run").arg(&path);
            if camera {
                command.arg("--spidercam");
            }
            let output = command.output().unwrap();
            assert_eq!(output.status.code(), Some(1), "{name}");
            assert_eq!(output.stdout, stdout.as_bytes(), "{name}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            assert!(
                stderr.contains(&format!(
                    "{}:{row}:{column}: error: {message}",
                    path.display()
                )),
                "{name}: {stderr}"
            );
            assert!(
                stderr.contains(&format!(
                    "location: line {row}, column {column} (code-point offset, not display cells)"
                )),
                "{name}"
            );
            assert!(stderr.contains(">>[<<"), "{name}");
            assert!(stderr.contains(hint), "{name}");
            assert_eq!(stderr.contains("[SpiderCam step="), camera, "{name}");
        }
    }
}

fn with_input(args: &[&str], input: &str) -> std::process::Output {
    with_input_bytes(args, input.as_bytes())
}

fn with_input_bytes(args: &[&str], input: &[u8]) -> std::process::Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    common::write_input(child.stdin.take().unwrap(), input).expect("cannot write CLI input");
    child.wait_with_output().unwrap()
}

#[test]
fn input_writer_handles_child_closing_stdin_but_reports_other_errors() {
    let mut child = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("--help")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let stdin = child.stdin.take().unwrap();
    assert!(child.wait().unwrap().success());
    common::write_input(stdin, b"\n").unwrap();
    let output = child.wait_with_output().unwrap();
    assert!(output.status.success());
    assert!(!output.stdout.is_empty());
    assert!(output.stderr.is_empty());

    struct FailingWriter;
    impl Write for FailingWriter {
        fn write(&mut self, _: &[u8]) -> std::io::Result<usize> {
            Err(std::io::Error::other("test write failure"))
        }

        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }
    let error = common::write_input(FailingWriter, b"\n").unwrap_err();
    assert_eq!(error.kind(), std::io::ErrorKind::Other);
    assert_eq!(error.to_string(), "test write failure");
}

#[test]
fn abbreviated_options_work_and_ambiguous_options_fail() {
    let path = fixture("hello.dso");
    let path = path.to_str().unwrap();
    for (short, full, input) in [
        (
            vec!["--str", "check", path],
            vec!["--strict-unreachable", "check", path],
            "",
        ),
        (
            vec!["run", "--spidercam-s", path],
            vec!["run", "--spidercam-step", path],
            "\n\n",
        ),
        (
            vec!["run", path, "--spidercam"],
            vec!["run", path, "--spidercam"],
            "",
        ),
    ] {
        let expected = with_input(&full, input);
        let actual = with_input(&short, input);
        assert_eq!(expected.status.code(), Some(0), "{full:?}");
        assert_eq!(actual.status.code(), expected.status.code(), "{short:?}");
        assert_eq!(actual.stdout, expected.stdout, "{short:?}");
        assert_eq!(actual.stderr, expected.stderr, "{short:?}");
    }
    let abbreviated_help = with_input(&["--he"], "");
    let full_help = with_input(&["--help"], "");
    assert_eq!(abbreviated_help.status.code(), Some(0));
    assert_eq!(abbreviated_help.stdout, full_help.stdout);
    assert_eq!(abbreviated_help.stderr, full_help.stderr);
    for args in [
        vec!["--spider", "run", path],
        vec!["--s", "--help"],
        vec!["--spidercam-s=bad", "--help"],
        vec!["--he=bad", "--help"],
        vec!["--strict", "--str", "run", path],
    ] {
        let output = with_input(&args, "");
        assert_eq!(output.status.code(), Some(2), "{args:?}");
        assert!(output.stdout.is_empty(), "{args:?}");
        assert!(!output.stderr.is_empty(), "{args:?}");
    }
}

#[test]
fn invalid_command_reports_typo_and_valid_choices() {
    let path = fixture("nonexistent-command-test.dso");
    let path = path.to_str().unwrap();
    for args in [
        vec!["chek"],
        vec!["chek", path],
        vec!["chek", "--help"],
        vec!["--strict-unreachable", "chek", path],
        vec!["--", "chek", path],
    ] {
        let output = with_input(&args, "");
        assert_eq!(output.status.code(), Some(2), "{args:?}");
        assert!(output.stdout.is_empty(), "{args:?}");
        assert_eq!(
            String::from_utf8(output.stderr).unwrap(),
            "invalid command \"chek\"; choose run or check\n",
            "{args:?}"
        );
    }

    let output = with_input(&["--help", "chek"], "");
    assert_eq!(output.status.code(), Some(0));
    assert!(output.stderr.is_empty());
    assert!(String::from_utf8_lossy(&output.stdout).contains("usage:"));
}

#[test]
fn options_before_command_match_existing_option_placements() {
    let path = fixture("hello.dso");
    let path = path.to_str().unwrap();
    for (before, after, input) in [
        (
            vec!["--strict-unreachable", "check", path],
            vec!["check", path, "--strict-unreachable"],
            "",
        ),
        (
            vec!["--spidercam", "run", path],
            vec!["run", path, "--spidercam"],
            "",
        ),
        (
            vec!["--spidercam-step", "run", path],
            vec!["run", path, "--spidercam-step"],
            "\n\n",
        ),
        (
            vec!["--strict-unreachable", "--spidercam", "run", path],
            vec!["run", "--strict-unreachable", "--spidercam", path],
            "",
        ),
        (
            vec!["--strict-unreachable", "--", "run", path],
            vec!["run", path, "--strict-unreachable"],
            "",
        ),
    ] {
        let expected = with_input(&after, input);
        let actual = with_input(&before, input);
        assert_eq!(expected.status.code(), Some(0), "{after:?}");
        assert_eq!(actual.status.code(), expected.status.code(), "{before:?}");
        assert_eq!(actual.stdout, expected.stdout, "{before:?}");
        assert_eq!(actual.stderr, expected.stderr, "{before:?}");
    }

    let unreachable = fixture("unreachable.dso");
    let unreachable = unreachable.to_str().unwrap();
    let expected = with_input(&["run", unreachable, "--strict-unreachable"], "");
    let actual = with_input(&["--strict-unreachable", "run", unreachable], "");
    assert_eq!(expected.status.code(), Some(2));
    assert_eq!(actual.status.code(), expected.status.code());
    assert_eq!(actual.stdout, expected.stdout);
    assert_eq!(actual.stderr, expected.stderr);

    for args in [
        vec!["--spidercam", "check", path],
        vec!["--spidercam", "--spidercam", "run", path],
        vec!["--spidercam", "run", path, "--spidercam"],
        vec![
            "--strict-unreachable",
            "check",
            path,
            "--strict-unreachable",
        ],
        vec!["--unrecognized", "run", path],
        vec!["--strict-unreachable", "run"],
    ] {
        let output = with_input(&args, "");
        assert_eq!(output.status.code(), Some(2), "{args:?}");
        assert!(output.stdout.is_empty(), "{args:?}");
        assert!(!output.stderr.is_empty(), "{args:?}");
    }
}

#[test]
fn cli_help_describes_commands_and_options_without_opening_source() {
    let path = fixture("nonexistent-help-test.dso");
    for args in [
        vec!["--help"],
        vec!["-h"],
        vec!["run", "--help"],
        vec!["check", path.to_str().unwrap(), "-h"],
        vec!["--help", "invalid"],
        vec!["run", "--spidercam", "--spidercam", "--help"],
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .args(&args)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(0), "{args:?}");
        assert!(output.stderr.is_empty(), "{args:?}");
        let help = String::from_utf8(output.stdout).unwrap();
        for expected in [
            "usage:",
            "run",
            "check",
            "FILE",
            "-h",
            "--help",
            "--spidercam",
            "--spidercam-step",
            "--strict-unreachable",
        ] {
            assert!(
                help.contains(expected),
                "{args:?}: missing {expected}: {help}"
            );
        }
        for args in [
            &["invalid", "--help"][..],
            &["run", "--spidercam=bad", "--help"][..],
            &["run", "--strict-unreachable=bad", "-h"][..],
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .args(args)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{args:?}");
            assert!(output.stdout.is_empty(), "{args:?}");
            assert!(!output.stderr.is_empty(), "{args:?}");
        }
    }
}

#[cfg(target_os = "linux")]
#[test]
fn cli_help_output_failure_is_reported() {
    let full = std::fs::OpenOptions::new()
        .write(true)
        .open("/dev/full")
        .unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("--help")
        .stdout(Stdio::from(full))
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(1));
    let stderr = String::from_utf8(output.stderr).unwrap();
    assert!(stderr.starts_with("help output failed; some output may already have been written: "));
    assert!(stderr.contains("No space left on device"));
}

#[test]
fn negative_ascii_numeric_prefixes_are_source_names() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-negative-filenames-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let source = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/if_missing.dso");
    for name in ["-1", "-0.5", "-.5", "-1e2", "-1foo", "-.5foo"] {
        std::fs::copy(&source, directory.join(name)).unwrap();
        for (command, flag) in [
            ("check", None),
            ("check", Some("--strict-unreachable")),
            ("run", None),
            ("run", Some("--strict-unreachable")),
            ("run", Some("--spidercam")),
        ] {
            let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
            process.current_dir(&directory).arg(command).arg(name);
            if let Some(flag) = flag {
                process.arg(flag);
            }
            let output = process.output().unwrap();
            let context = format!("{name}, {command}, {flag:?}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            if command == "check" {
                assert_eq!(output.status.code(), Some(0), "{context}: {stderr}");
                assert!(output.stdout.is_empty(), "{context}");
                assert!(stderr.is_empty(), "{context}: {stderr}");
            } else {
                assert_eq!(output.status.code(), Some(1), "{context}: {stderr}");
                assert_eq!(output.stdout, b"before\n", "{context}");
                assert!(
                    stderr.contains(&format!("{name}:2:27: error: undefined variable: missing")),
                    "{context}: {stderr}"
                );
                assert_eq!(
                    stderr.contains("[SpiderCam step="),
                    flag.is_some_and(|s| s == "--spidercam")
                );
            }
        }
        std::fs::remove_file(directory.join(name)).unwrap();
    }
    for name in ["-source", "-.source", "-..5", "--1"] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .current_dir(&directory)
            .args(["run", name])
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(2), "{name}");
        assert!(output.stdout.is_empty(), "{name}");
        assert!(
            String::from_utf8_lossy(&output.stderr).contains("unrecognized option"),
            "{name}"
        );
    }
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn end_of_options_allows_dash_prefixed_source_names() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-cli-dash-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    for name in ["-source.dso", "--spidercam", "--", "--help", "-h", "--str"] {
        std::fs::copy(fixture("hello.dso"), directory.join(name)).unwrap();
    }
    for (args, expected) in [
        (&["check", "--", "-source.dso"][..], ""),
        (&["run", "--", "-source.dso"][..], "Hello, World!\n"),
        (&["--", "run", "-source.dso"][..], "Hello, World!\n"),
        (
            &["run", "--strict-unreachable", "--", "--spidercam"][..],
            "Hello, World!\n",
        ),
        (&["run", "--", "--"][..], "Hello, World!\n"),
        (&["run", "--", "--help"][..], "Hello, World!\n"),
        (&["run", "--", "-h"][..], "Hello, World!\n"),
        (&["--", "run", "--help"][..], "Hello, World!\n"),
        (&["run", "--", "--str"][..], "Hello, World!\n"),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .current_dir(&directory)
            .args(args)
            .output()
            .unwrap();
        assert_eq!(
            output.status.code(),
            Some(0),
            "{args:?}: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert_eq!(output.stdout, expected.as_bytes(), "{args:?}");
        assert!(output.stderr.is_empty(), "{args:?}");
    }
    for args in [
        &["check", "-source.dso"][..],
        &["run", "--", "-source.dso", "--spidercam"][..],
        &["--", "run", "-source.dso", "--strict-unreachable"][..],
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .current_dir(&directory)
            .args(args)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(2), "{args:?}");
        assert!(output.stdout.is_empty(), "{args:?}");
        assert!(!output.stderr.is_empty(), "{args:?}");
    }
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .current_dir(&directory)
        .args(["run", "--spidercam", "--", "-source.dso"])
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(0));
    assert_eq!(output.stdout, b"Hello, World!\n");
    assert!(String::from_utf8_lossy(&output.stderr).contains("[SpiderCam step=1"));
    std::fs::remove_file(directory.join("-source.dso")).unwrap();
    std::fs::remove_file(directory.join("--spidercam")).unwrap();
    std::fs::remove_file(directory.join("--")).unwrap();
    std::fs::remove_file(directory.join("--help")).unwrap();
    std::fs::remove_file(directory.join("-h")).unwrap();
    std::fs::remove_file(directory.join("--str")).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn lone_dash_is_a_source_filename_not_stdin_or_an_option() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-lone-dash-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    std::fs::copy(fixture("hello.dso"), directory.join("-")).unwrap();
    for (args, stdout) in [
        (&["check", "-"][..], &b""[..]),
        (&["run", "-"][..], &b"Hello, World!\n"[..]),
        (
            &["--strict-unreachable", "run", "-"][..],
            &b"Hello, World!\n"[..],
        ),
        (&["run", "--", "-"][..], &b"Hello, World!\n"[..]),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .current_dir(&directory)
            .args(args)
            .stdin(Stdio::null())
            .output()
            .unwrap();
        assert_eq!(
            output.status.code(),
            Some(0),
            "{args:?}: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert_eq!(output.stdout, stdout, "{args:?}");
        assert!(output.stderr.is_empty(), "{args:?}");
    }
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .current_dir(&directory)
        .args(["-", "--help"])
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    assert!(!output.stderr.is_empty());
    std::fs::remove_file(directory.join("-")).unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .current_dir(&directory)
        .args(["run", "-"])
        .stdin(Stdio::null())
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    assert!(!output.stderr.is_empty());
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn typo_fixture_suggests_initialized_name_in_all_camera_modes() {
    let path = fixture("typo_variable.dso");
    let path = path.to_str().unwrap();
    for (flags, input) in [
        (vec!["run", path], ""),
        (vec!["run", path, "--spidercam"], ""),
        (vec!["run", path, "--spidercam-step"], "\n\n\n"),
    ] {
        let output = with_input(&flags, input);
        assert_eq!(output.status.code(), Some(1));
        assert!(output.stdout.is_empty());
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.contains("undefined variable: coutn"), "{stderr}");
        assert!(stderr.contains("Did you mean: count?"), "{stderr}");
    }
}

#[test]
fn spidercam_cafe_frames_and_step_mode() {
    let path = fixture("cafe.dso");
    let path = path.to_str().unwrap();
    for (flags, input) in [
        (vec!["run", path, "--spidercam"], ""),
        (
            vec!["run", "--spidercam-step", path, "--spidercam"],
            "\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n",
        ),
    ] {
        let output = with_input(&flags, input);
        assert_eq!(output.status.code(), Some(0));
        assert_eq!(
            output.stdout,
            "300\n600\n900\n目標達成！閉店します\n".as_bytes()
        );
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert_eq!(stderr.matches("[SpiderCam step=").count(), 19);
        assert!(stderr.contains("[SpiderCam step=19 finished"));
        assert!(stderr.contains("caffeine=0]"));
        assert!(stderr.contains("variables: {count=3, sales=900}"));
        assert_eq!(
            stderr.matches("Enter: next box").count(),
            if input.is_empty() { 0 } else { 18 }
        );
    }
}

#[test]
fn spidercam_rejects_bad_commands_and_invalid_utf8_input() {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/mixed_missing.dso");
    let name = path.to_str().unwrap();
    for (input, prompts, rejected, stdout, status, message) in [
        (
            &b"Q\n\nq\n"[..],
            3,
            1,
            &b""[..],
            130,
            "SpiderCam interrupted by user",
        ),
        (
            &b"q \n\nq\n"[..],
            3,
            1,
            &b""[..],
            130,
            "SpiderCam interrupted by user",
        ),
        (
            &b"\xc3\xa9\n\nq\n"[..],
            3,
            1,
            &b""[..],
            130,
            "SpiderCam interrupted by user",
        ),
        (
            &b"\r\n\r\nq\r\n"[..],
            3,
            0,
            &b"before\n"[..],
            130,
            "SpiderCam interrupted by user",
        ),
        (
            &b"\r\rq\n"[..],
            2,
            1,
            &b""[..],
            130,
            "SpiderCam interrupted: end of control input",
        ),
        (
            &b"\xff\n"[..],
            1,
            0,
            &b""[..],
            1,
            "SpiderCam control I/O failed: stream did not contain valid UTF-8",
        ),
        (
            &b"\n\n\xff\n"[..],
            3,
            0,
            &b"before\n"[..],
            1,
            "SpiderCam control I/O failed: stream did not contain valid UTF-8",
        ),
        (
            &b"\n\n\xe3\x81"[..],
            3,
            0,
            &b"before\n"[..],
            1,
            "SpiderCam control I/O failed: stream did not contain valid UTF-8",
        ),
    ] {
        let output = with_input_bytes(&["run", name, "--spidercam-step"], input);
        assert_eq!(output.status.code(), Some(status), "{input:?}");
        assert_eq!(output.stdout, stdout, "{input:?}");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert_eq!(
            stderr
                .matches("[SpiderCam] Enter: next box; q: stop\n")
                .count(),
            prompts,
            "{input:?}"
        );
        assert_eq!(
            stderr
                .matches("[SpiderCam] Unknown command; press Enter or type q.\n")
                .count(),
            rejected,
            "{input:?}"
        );
        assert!(
            stderr.ends_with(&format!("{name}: {message}\n")),
            "{input:?}: {stderr}"
        );
        assert!(!stderr.contains("undefined variable"), "{input:?}");
    }
}

#[test]
fn spidercam_step_interruption_and_validation() {
    let path = fixture("hello.dso");
    let path = path.to_str().unwrap();
    for (input, message) in [
        ("", "SpiderCam interrupted: end of control input"),
        ("q\n", "SpiderCam interrupted by user"),
    ] {
        let output = with_input(&["run", path, "--spidercam-step"], input);
        assert_eq!(output.status.code(), Some(130));
        assert!(output.stdout.is_empty());
        assert!(String::from_utf8_lossy(&output.stderr).ends_with(&format!("{path}: {message}\n")));
    }
    let output = with_input(&["run", path, "--spidercam-step"], "bad\n\nq\n");
    assert_eq!(output.status.code(), Some(130));
    assert!(output.stdout.is_empty());
    let stderr = String::from_utf8(output.stderr).unwrap();
    assert_eq!(stderr.matches("[SpiderCam step=").count(), 2);
    assert!(stderr.contains("Unknown command"));
    for args in [
        vec!["check", path, "--spidercam"],
        vec!["run", path, "--spidercam", "--spidercam"],
        vec!["run", path, "--spidercam-step", "--spidercam-step"],
    ] {
        let output = with_input(&args, "");
        assert_eq!(output.status.code(), Some(2));
        assert!(output.stdout.is_empty());
        assert!(!String::from_utf8_lossy(&output.stderr).contains("[SpiderCam step="));
    }
    let unreachable = fixture("unreachable.dso");
    let output = with_input(
        &[
            "run",
            unreachable.to_str().unwrap(),
            "--strict-unreachable",
            "--spidercam-step",
        ],
        "",
    );
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    assert!(!String::from_utf8_lossy(&output.stderr).contains("[SpiderCam step="));
}

#[test]
fn spidercam_step_preserves_output_on_interrupt_and_runtime_error() {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/mixed_missing.dso");
    let path = path.to_str().unwrap();
    let observed = with_input(&["run", path, "--spidercam"], "");
    assert_eq!(observed.status.code(), Some(1));
    assert_eq!(observed.stdout, b"before\n");
    let observed_stderr = String::from_utf8(observed.stderr).unwrap();
    assert!(observed_stderr.contains("undefined variable: missing"));

    for (input, message) in [
        ("\n\nq\n", "SpiderCam interrupted by user"),
        ("\r\n\r\nq\r\n", "SpiderCam interrupted by user"),
        ("\n\n", "SpiderCam interrupted: end of control input"),
    ] {
        let output = with_input(&["run", path, "--spidercam-step"], input);
        assert_eq!(output.status.code(), Some(130), "{input:?}");
        assert_eq!(output.stdout, b"before\n", "{input:?}");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert_eq!(stderr.matches("[SpiderCam step=").count(), 3, "{input:?}");
        assert_eq!(
            stderr
                .matches("[SpiderCam] Enter: next box; q: stop")
                .count(),
            3
        );
        assert!(!stderr.contains("undefined variable: missing"), "{input:?}");
        assert!(
            stderr.ends_with(&format!("{path}: {message}\n")),
            "{input:?}"
        );
    }

    for (input, prompts, unknown) in [
        ("\n\n\n", 3, 0),
        ("\r\n\r\n\r\n", 3, 0),
        ("bad\n\n\n\n", 4, 1),
    ] {
        let output = with_input(&["run", path, "--spidercam-step"], input);
        assert_eq!(output.status.code(), Some(1), "{input:?}");
        assert_eq!(output.stdout, observed.stdout, "{input:?}");
        let stderr = String::from_utf8(output.stderr).unwrap();
        let prompt = "[SpiderCam] Enter: next box; q: stop\n";
        let rejected = "[SpiderCam] Unknown command; press Enter or type q.\n";
        assert_eq!(stderr.matches(prompt).count(), prompts, "{input:?}");
        assert_eq!(stderr.matches(rejected).count(), unknown, "{input:?}");
        assert_eq!(
            stderr.replace(prompt, "").replace(rejected, ""),
            observed_stderr
        );
    }
}

#[cfg(target_os = "linux")]
#[test]
fn failed_stderr_stops_execution_without_panicking() {
    let rust_fixtures = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let cases = [
        ("check", fixture("hello.dso"), &[][..], 0, ""),
        ("run", fixture("hello.dso"), &[][..], 0, "Hello, World!\n"),
        ("run", fixture("unreachable.dso"), &[][..], 1, ""),
        (
            "check",
            fixture("unreachable.dso"),
            &["--strict-unreachable"][..],
            1,
            "",
        ),
        (
            "check",
            rust_fixtures.join("invalid_second_chirp.dso"),
            &[][..],
            1,
            "",
        ),
        (
            "check",
            rust_fixtures.join("corner_wrong_direction.dso"),
            &[][..],
            1,
            "",
        ),
        (
            "check",
            rust_fixtures.join("loop_unpaid_cycle.dso"),
            &[][..],
            1,
            "",
        ),
        (
            "run",
            rust_fixtures.join("undefined_after_output.dso"),
            &[][..],
            1,
            "before\n",
        ),
        ("run", fixture("hello.dso"), &["--spidercam"][..], 1, ""),
        (
            "run",
            fixture("hello.dso"),
            &["--spidercam-step"][..],
            1,
            "",
        ),
    ];
    for (command, path, flags, code, stdout) in cases {
        let full = std::fs::OpenOptions::new()
            .write(true)
            .open("/dev/full")
            .unwrap();
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg(command)
            .arg(&path)
            .args(flags)
            .stderr(Stdio::from(full))
            .output()
            .unwrap();
        assert_eq!(
            output.status.code(),
            Some(code),
            "{command} {} {flags:?}",
            path.display()
        );
        assert_eq!(
            output.stdout,
            stdout.as_bytes(),
            "{command} {} {flags:?}",
            path.display()
        );
    }
}

#[cfg(unix)]
#[test]
fn closed_stderr_socket_stops_execution_without_panicking() {
    let (writer, reader) = std::os::unix::net::UnixStream::pair().unwrap();
    drop(reader);
    let writer: std::os::fd::OwnedFd = writer.into();
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(fixture("unreachable.dso"))
        .stderr(Stdio::from(writer))
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty());
}

#[cfg(target_os = "linux")]
#[test]
fn output_device_error_reports_source_and_partial_output_warning() {
    let path = fixture("hello.dso");
    let full = std::fs::OpenOptions::new()
        .write(true)
        .open("/dev/full")
        .unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(&path)
        .stdout(Stdio::from(full))
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(1));
    let stderr = String::from_utf8(output.stderr).unwrap();
    assert!(
        stderr.starts_with(&format!(
            "{}: output failed; some output may already have been written: ",
            path.display()
        )),
        "{stderr}"
    );
    assert!(stderr.contains("No space left on device"));
}

#[test]
fn hello_runs() {
    for name in [
        "hello.dso",
        "hello_vertical.dso",
        "hello_curved.dso",
        "hello_left.dso",
        "hello_up.dso",
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(fixture(name))
            .output()
            .unwrap();
        assert!(output.status.success(), "{name}");
        assert_eq!(output.stdout, b"Hello, World!\n", "{name}");
        assert!(output.stderr.is_empty(), "{name}");
        let checked = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("check")
            .arg(fixture(name))
            .output()
            .unwrap();
        assert!(checked.status.success(), "{name}");
        assert!(checked.stdout.is_empty(), "{name}");
        assert!(checked.stderr.is_empty(), "{name}");
    }
}

#[test]
fn unicode_on_curved_loop_path_preserves_steps_and_caffeine() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-unicode-loop-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("unicode-loop.dso");
    let name = path.to_str().unwrap();
    for cups in 0..=2 {
        let source = common::unicode_loop_source(cups, false);
        std::fs::write(&path, &source).unwrap();
        let row = source.lines().nth(3).unwrap();
        let column = row.chars().position(|ch| ch == '┘').unwrap() + 1;
        for (command, flag) in [
            ("check", None),
            ("check", Some("--strict-unreachable")),
            ("run", None),
            ("run", Some("--strict-unreachable")),
            ("run", Some("--spidercam")),
            ("run", Some("--spidercam-step")),
        ] {
            let mut args = vec![command, name];
            if let Some(flag) = flag {
                args.push(flag);
            }
            let output = with_input(&args, "\n");
            assert_eq!(output.status.code(), Some(2), "{args:?}");
            assert!(output.stdout.is_empty(), "{args:?}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            assert!(stderr.contains(&format!(
                "{name}:4:{column}: error: Unicode cell alignment is not supported at this position"
            )), "{stderr}");
            assert!(!stderr.contains("[SpiderCam step="));
        }
        std::fs::write(&path, common::unicode_loop_source(cups, true)).unwrap();
        let expected: String = (0..cups)
            .map(|n| format!("🕷e\u{301}👩\u{200d}💻\n{n}\n"))
            .collect();
        let exhausted = cups < 2;
        let run = with_input(&["run", name], "");
        assert_eq!(run.status.code(), Some(if exhausted { 1 } else { 0 }));
        assert_eq!(run.stdout, expected.as_bytes());
        let stderr = String::from_utf8(run.stderr).unwrap();
        if exhausted {
            assert!(stderr.contains("error: caffeine exhausted before while body"));
        } else {
            assert!(stderr.is_empty());
        }
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), run.status.code());
        assert_eq!(camera.stdout, run.stdout);
        let camera_stderr = String::from_utf8(camera.stderr).unwrap();
        assert_eq!(
            camera_stderr.matches("[SpiderCam step=").count(),
            3 + 4 * cups as usize + usize::from(!exhausted)
        );
        assert!(camera_stderr.contains(&format!("variables: {{n={cups}}}")));
        assert!(camera_stderr.contains("caffeine=0]"));
        for (command, flag) in [
            ("check", None),
            ("check", Some("--strict-unreachable")),
            ("run", Some("--strict-unreachable")),
            ("run", Some("--spidercam-step")),
        ] {
            let mut args = vec![command, name];
            if let Some(flag) = flag {
                args.push(flag);
            }
            let output = with_input(&args, &"\n".repeat(20));
            let running = command == "run";
            assert_eq!(
                output.status.code(),
                Some(if running && exhausted { 1 } else { 0 })
            );
            assert_eq!(
                output.stdout,
                if running { expected.as_bytes() } else { b"" }
            );
            let actual_stderr = String::from_utf8(output.stderr).unwrap();
            if flag == Some("--spidercam-step") {
                assert_eq!(
                    actual_stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    camera_stderr
                );
            } else if running {
                assert_eq!(actual_stderr, stderr);
            } else {
                assert!(actual_stderr.is_empty());
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn large_unicode_map_preserves_output_and_error_stages() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-large-unicode-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("large.dso");
    let name = path.to_str().unwrap();
    for &(stage, code, stdout, message) in common::LARGE_UNICODE_CASES {
        let source = common::large_unicode_source(stage);
        std::fs::write(&path, &source).unwrap();
        for (command, strict) in [
            ("check", false),
            ("check", true),
            ("run", false),
            ("run", true),
        ] {
            let mut args = vec![command, name];
            if strict {
                args.push("--strict-unreachable");
            }
            let result = with_input(&args, "");
            let running = command == "run";
            let expected_code = if code == 1 && !running { 0 } else { code };
            assert_eq!(
                result.status.code(),
                Some(expected_code as i32),
                "{stage} {args:?}"
            );
            assert_eq!(
                result.stdout,
                if running { stdout.as_bytes() } else { b"" },
                "{stage} {args:?}"
            );
            let stderr = String::from_utf8(result.stderr).unwrap();
            if expected_code == 0 {
                assert!(stderr.is_empty(), "{stage} {args:?}: {stderr}");
            } else {
                assert!(
                    stderr.contains(message.unwrap()),
                    "{stage} {args:?}: {stderr}"
                );
                let line = source.lines().nth(2).unwrap();
                let offset = line
                    .find(if stage == "missing" {
                        "[chirp(absent)]"
                    } else {
                        "[chirp(1.0)]"
                    })
                    .unwrap();
                let column = line[..offset].chars().count() + 1;
                assert!(
                    stderr.contains(&format!("{name}:3:{column}: error:")),
                    "{stage}"
                );
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn large_linear_map_checks_and_runs() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-large-map-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("large.dso");
    let source = format!(
        "[☕ = 0]\n[start]→{}[chirp(x)]→[end]\n",
        "[x = 42]→".repeat(6_000)
    );
    std::fs::write(&path, source).unwrap();
    for (command, strict) in [
        ("check", false),
        ("check", true),
        ("run", false),
        ("run", true),
    ] {
        let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
        process.arg(command).arg(&path);
        if strict {
            process.arg("--strict-unreachable");
        }
        let output = process.output().unwrap();
        let context = format!("{command}, strict={strict}");
        assert_eq!(output.status.code(), Some(0), "{context}");
        assert_eq!(
            output.stdout,
            if command == "run" { "42\n" } else { "" }.as_bytes(),
            "{context}"
        );
        assert!(output.stderr.is_empty(), "{context}");
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn all_corners_connect_and_broken_paths_fail_before_output() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, code, stdout) in [
        ("corners_left.dso", 0, "1\n"),
        ("corners_up.dso", 0, "1\n"),
        ("corner_bottom_right.dso", 0, "1\n"),
        ("corner_wrong_direction.dso", 2, ""),
        ("corner_broken_after_output.dso", 2, ""),
    ] {
        for command in ["check", "run"] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(base.join(name))
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(code), "{name} {command}");
            let expected = if command == "run" { stdout } else { "" };
            assert_eq!(output.stdout, expected.as_bytes(), "{name} {command}");
            if code == 0 {
                assert!(output.stderr.is_empty(), "{name} {command}");
            } else {
                assert!(
                    String::from_utf8_lossy(&output.stderr)
                        .contains("broken path; expected a wire or source box"),
                    "{name} {command}"
                );
            }
        }
    }
}

#[test]
fn each_corner_connects_in_both_directions_and_rejects_wrong_ports() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-corner-ports-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("corners.dso");
    let cases = [
        ("┌──[start]\n↓\n[end]", '┌', '┘'),
        ("┌──→[end]\n│\n[start]", '┌', '┘'),
        ("[start]──┐\n         ↓\n         [end]", '┐', '└'),
        ("[end]←───┐\n         │\n         [start]", '┐', '└'),
        ("[end]\n↑\n└──[start]", '└', '┐'),
        ("[start]\n│\n└──→[end]", '└', '┐'),
        ("         [end]\n         ↑\n[start]──┘", '┘', '┌'),
        ("         [start]\n         │\n[end]←───┘", '┘', '┌'),
    ];

    for (map, corner, wrong_corner) in cases {
        for broken in [false, true] {
            let map = if broken {
                map.replace(corner, &wrong_corner.to_string())
            } else {
                map.to_owned()
            };
            let source = format!("[☕ = 0]\n{map}\n");
            std::fs::write(&path, &source).unwrap();
            let (row, line) = source
                .lines()
                .enumerate()
                .find(|(_, line)| line.contains(if broken { wrong_corner } else { corner }))
                .unwrap();
            let column = line
                .chars()
                .position(|ch| ch == if broken { wrong_corner } else { corner })
                .unwrap();
            let marked = line.replacen(wrong_corner, &format!(">>{wrong_corner}<<"), 1);
            let row = row + 1;
            let column = column + 1;
            let expected_error = format!(
                "{}:{row}:{column}: error: wire direction does not match path\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}\n  hint: Use a corner whose two ports match the incoming and outgoing directions.\n",
                path.display()
            );
            for (command, flag) in [
                ("check", None),
                ("check", Some("--strict-unreachable")),
                ("run", None),
                ("run", Some("--strict-unreachable")),
                ("run", Some("--spidercam")),
            ] {
                let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
                process.arg(command).arg(&path);
                if let Some(flag) = flag {
                    process.arg(flag);
                }
                let output = process.output().unwrap();
                let context = format!("{map:?}, {command}, {flag:?}");
                assert_eq!(
                    output.status.code(),
                    Some(if broken { 2 } else { 0 }),
                    "{context}"
                );
                assert!(output.stdout.is_empty(), "{context}");
                let stderr = String::from_utf8(output.stderr).unwrap();
                if broken {
                    assert_eq!(stderr, expected_error, "{context}");
                } else if flag == Some("--spidercam") {
                    assert!(stderr.contains("[SpiderCam step=1 before"), "{context}");
                    assert!(stderr.contains("[SpiderCam step=2 finished"), "{context}");
                } else {
                    assert!(stderr.is_empty(), "{context}: {stderr}");
                }
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn check_validates_without_executing() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, code) in [
        ("unicode_escapes.dso", 0),
        ("mixed_missing.dso", 0),
        ("mixed_invalid.dso", 2),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("check")
            .arg(base.join(name))
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(code), "{name}");
        assert!(output.stdout.is_empty(), "{name}");
        if code == 0 {
            assert!(output.stderr.is_empty(), "{name}");
        } else {
            assert!(String::from_utf8_lossy(&output.stderr).contains(r"unsupported escape: \q"));
        }
    }
}

#[test]
fn unreachable_boxes_warn_and_strict_mode_prevents_execution() {
    let path = fixture("unreachable.dso");
    for command in ["check", "run"] {
        for flag_position in [None, Some(true), Some(false)] {
            let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
            process.arg(command);
            if flag_position == Some(true) {
                process.arg("--strict-unreachable");
            }
            process.arg(&path);
            if flag_position == Some(false) {
                process.arg("--strict-unreachable");
            }
            let output = process.output().unwrap();
            let strict = flag_position.is_some();
            assert_eq!(output.status.code(), Some(if strict { 2 } else { 0 }));
            assert_eq!(
                output.stdout,
                if command == "run" && !strict {
                    b"On the path!\n".as_slice()
                } else {
                    b""
                }
            );
            let stderr = String::from_utf8(output.stderr).unwrap();
            assert_eq!(stderr.matches(": warning: unreachable box").count(), 2);
            assert!(stderr.contains(":5:1: warning: unreachable box"));
            assert!(
                stderr
                    .contains("location: line 5, column 1 (code-point offset, not display cells)")
            );
            assert!(stderr.contains("5 | >>[<<chirp(\"Nobody visits me!\")]→[end]"));
            assert!(stderr.contains("hint: Connect this box to the execution path, or remove it."));
            assert_eq!(stderr.contains("--strict-unreachable"), strict);
        }
    }
}

#[test]
fn unreachable_warning_marks_unicode_columns_and_keeps_compile_failure() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("check")
        .arg(base.join("unreachable_unicode.dso"))
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(0));
    let stderr = String::from_utf8(output.stderr).unwrap();
    assert!(stderr.contains(":3:3: warning: unreachable box"));
    assert!(stderr.contains(":3:16: warning: unreachable box"));
    assert!(stderr.contains("3 |   [chirp(\"線\")]→>>[<<end]"));
    assert_eq!(stderr.matches("hint: Connect this box").count(), 2);

    let path = base.join("unreachable_invalid.dso");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(&path)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    let stderr = String::from_utf8(output.stderr).unwrap();
    assert_eq!(
        stderr,
        format!(
            "{}:3:1: warning: unreachable box: no path from [start]\n  location: line 3, column 1 (code-point offset, not display cells)\n  3 | >>[<<chirp(1)]\n  hint: Connect this box to the execution path, or remove it.\n\
             {}:3:1: error: [chirp] requires 1 output paths; got 0\n  location: line 3, column 1 (code-point offset, not display cells)\n  3 | >>[<<chirp(1)]\n  hint: Check arrow directions and connections; paths cannot branch or merge here.\n",
            path.display(),
            path.display()
        )
    );
}

#[test]
fn unreachable_graphs_are_validated_without_executing_them() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, code, count, message) in [
        ("unreachable_while.dso", 0, 3, ""),
        (
            "unreachable_invalid.dso",
            2,
            1,
            "[chirp] requires 1 output paths; got 0",
        ),
        (
            "unreachable_cycle.dso",
            2,
            1,
            "non-caffeine-consuming cycle",
        ),
    ] {
        for strict in [false, true] {
            let mut command = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
            command.arg("run").arg(base.join(name));
            if strict {
                command.arg("--strict-unreachable");
            }
            let output = command.output().unwrap();
            assert_eq!(
                output.status.code(),
                Some(if strict { 2 } else { code }),
                "{name}"
            );
            assert!(output.stdout.is_empty(), "{name}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            assert_eq!(
                stderr.matches(": warning: unreachable box").count(),
                count,
                "{name}"
            );
            if code != 0 {
                assert!(stderr.contains(message), "{name}: {stderr}");
                assert!(!stderr.contains("--strict-unreachable"), "{name}");
            }
        }
    }
}

#[test]
fn unreachable_invalid_fixture_reports_warning_then_error_in_all_modes() {
    let path =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/unreachable_invalid.dso");
    let path = path.to_str().unwrap();
    let expected = format!(
        "{path}:3:1: warning: unreachable box: no path from [start]\n  location: line 3, column 1 (code-point offset, not display cells)\n  3 | >>[<<chirp(1)]\n  hint: Connect this box to the execution path, or remove it.\n\
         {path}:3:1: error: [chirp] requires 1 output paths; got 0\n  location: line 3, column 1 (code-point offset, not display cells)\n  3 | >>[<<chirp(1)]\n  hint: Check arrow directions and connections; paths cannot branch or merge here.\n"
    );
    for (command, flags) in [
        ("check", &[][..]),
        ("check", &["--strict-unreachable"][..]),
        ("run", &[][..]),
        ("run", &["--strict-unreachable"][..]),
        ("run", &["--spidercam"][..]),
        ("run", &["--spidercam-step"][..]),
    ] {
        let mut args = vec![command, path];
        args.extend_from_slice(flags);
        let output = with_input(&args, "");
        assert_eq!(output.status.code(), Some(2), "{args:?}");
        assert!(output.stdout.is_empty(), "{args:?}");
        assert_eq!(
            String::from_utf8(output.stderr).unwrap(),
            expected,
            "{args:?}"
        );
    }
}

#[test]
fn unreachable_fixture_repair_progresses_from_error_to_reachable_output() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-unreachable-repair-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("repair.dso");
    let name = path.to_str().unwrap();
    let original = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/unreachable_invalid.dso"),
    )
    .unwrap();
    assert_eq!(original.matches("[chirp(1)]").count(), 1);
    assert!(original.contains("[start]→[end]\n[chirp(1)]"));
    let disconnected = original.replace("[chirp(1)]", "[chirp(1)]→[end]");
    let reconnected = original.replace("[start]→[end]\n[chirp(1)]", "[start]→[chirp(1)]→[end]");
    let disconnected_warnings = format!(
        "{name}:3:1: warning: unreachable box: no path from [start]\n  location: line 3, column 1 (code-point offset, not display cells)\n  3 | >>[<<chirp(1)]→[end]\n  hint: Connect this box to the execution path, or remove it.\n\
         {name}:3:12: warning: unreachable box: no path from [start]\n  location: line 3, column 12 (code-point offset, not display cells)\n  3 | [chirp(1)]→>>[<<end]\n  hint: Connect this box to the execution path, or remove it.\n"
    );
    let broken_diagnostics = format!(
        "{name}:3:1: warning: unreachable box: no path from [start]\n  location: line 3, column 1 (code-point offset, not display cells)\n  3 | >>[<<chirp(1)]\n  hint: Connect this box to the execution path, or remove it.\n\
         {name}:3:1: error: [chirp] requires 1 output paths; got 0\n  location: line 3, column 1 (code-point offset, not display cells)\n  3 | >>[<<chirp(1)]\n  hint: Check arrow directions and connections; paths cannot branch or merge here.\n"
    );
    for (stage, source, warnings, frames) in [
        ("broken", original, "", 0),
        (
            "disconnected",
            disconnected,
            disconnected_warnings.as_str(),
            2,
        ),
        ("reconnected", reconnected, "", 3),
    ] {
        std::fs::write(&path, source).unwrap();
        let camera = with_input(&["run", name, "--spidercam"], "");
        for (command, flags, input) in [
            ("check", &[][..], ""),
            ("check", &["--strict-unreachable"][..], ""),
            ("run", &[][..], ""),
            ("run", &["--strict-unreachable"][..], ""),
            ("run", &["--spidercam"][..], ""),
            ("run", &["--spidercam-step"][..], "\n\n"),
        ] {
            let mut args = vec![command, name];
            args.extend_from_slice(flags);
            let output = with_input(&args, input);
            let strict = flags.contains(&"--strict-unreachable");
            let is_camera = flags.contains(&"--spidercam") || flags.contains(&"--spidercam-step");
            let status = if stage == "broken" || (stage == "disconnected" && strict) {
                2
            } else {
                0
            };
            assert_eq!(output.status.code(), Some(status), "{stage}: {args:?}");
            let stdout = if stage == "reconnected" && command == "run" {
                "1\n"
            } else {
                ""
            };
            assert_eq!(output.stdout, stdout.as_bytes(), "{stage}: {args:?}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            if stage == "broken" {
                assert_eq!(stderr, broken_diagnostics, "{args:?}");
            } else if strict && stage == "disconnected" {
                let message = if command == "check" {
                    "--strict-unreachable rejects unreachable boxes"
                } else {
                    "--strict-unreachable prevents execution"
                };
                assert_eq!(stderr, format!("{warnings}{name}: error: {message}\n"));
            } else if is_camera {
                assert!(stderr.starts_with(warnings), "{stage}: {args:?}");
                assert_eq!(stderr.matches("[SpiderCam step=").count(), frames);
                let prompt = "[SpiderCam] Enter: next box; q: stop\n";
                assert_eq!(
                    stderr.matches(prompt).count(),
                    if flags.contains(&"--spidercam-step") {
                        frames - 1
                    } else {
                        0
                    }
                );
                assert_eq!(stderr.replace(prompt, "").as_bytes(), camera.stderr);
            } else {
                assert_eq!(stderr, warnings, "{stage}: {args:?}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn connection_errors_precede_unreachable_cycle_during_repair() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-cycle-repair-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("repair.dso");
    let name = path.to_str().unwrap();
    let original = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/unreachable_invalid.dso"),
    )
    .unwrap();
    assert_eq!(original.matches("[chirp(1)]").count(), 1);
    let repaired = original.replace("[chirp(1)]", "[chirp(1)]→[end]");
    let cycle = "┌──────────┐\n↓          │\n[chirp(0)]─┘\n";
    let render = |row: usize,
                  column: usize,
                  marked: &str,
                  severity: &str,
                  message: &str,
                  hint: &str| {
        let mut diagnostic = format!(
            "{name}:{row}:{column}: {severity}: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}\n"
        );
        if !hint.is_empty() {
            diagnostic.push_str(&format!("  hint: {hint}\n"));
        }
        diagnostic
    };
    let warning = "unreachable box: no path from [start]";
    let warning_hint = "Connect this box to the execution path, or remove it.";
    let cycle_warning = render(6, 1, ">>[<<chirp(0)]─┘", "warning", warning, warning_hint);
    let connection_error = render(
        3,
        1,
        ">>[<<chirp(1)]",
        "error",
        "[chirp] requires 1 output paths; got 0",
        "Check arrow directions and connections; paths cannot branch or merge here.",
    );
    let cycle_error = render(
        6,
        1,
        ">>[<<chirp(0)]─┘",
        "error",
        "non-caffeine-consuming cycle; graph must be acyclic after removing while true exits",
        "",
    );
    let first_warnings = format!(
        "{}{cycle_warning}",
        render(3, 1, ">>[<<chirp(1)]", "warning", warning, warning_hint)
    );
    let repaired_warnings = format!(
        "{}{}",
        render(
            3,
            1,
            ">>[<<chirp(1)]→[end]",
            "warning",
            warning,
            warning_hint
        ),
        render(
            3,
            12,
            "[chirp(1)]→>>[<<end]",
            "warning",
            warning,
            warning_hint
        )
    );
    for (stage, source, warnings, error) in [
        (
            "connection",
            format!("{original}{cycle}"),
            first_warnings,
            connection_error,
        ),
        (
            "cycle",
            format!("{repaired}{cycle}"),
            format!("{repaired_warnings}{cycle_warning}"),
            cycle_error,
        ),
        ("no cycle", repaired, repaired_warnings, String::new()),
    ] {
        std::fs::write(&path, source).unwrap();
        let camera = with_input(&["run", name, "--spidercam"], "");
        for (command, flags, input) in [
            ("check", &[][..], ""),
            ("check", &["--strict-unreachable"][..], ""),
            ("run", &[][..], ""),
            ("run", &["--strict-unreachable"][..], ""),
            ("run", &["--spidercam"][..], ""),
            ("run", &["--spidercam-step"][..], "\n"),
        ] {
            let mut args = vec![command, name];
            args.extend_from_slice(flags);
            let output = with_input(&args, input);
            let strict = flags.contains(&"--strict-unreachable");
            let camera_mode = flags.contains(&"--spidercam") || flags.contains(&"--spidercam-step");
            assert_eq!(
                output.status.code(),
                Some(if !error.is_empty() || strict { 2 } else { 0 }),
                "{stage}: {args:?}"
            );
            assert!(output.stdout.is_empty(), "{stage}: {args:?}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            if !error.is_empty() {
                assert_eq!(stderr, format!("{warnings}{error}"), "{stage}: {args:?}");
            } else if strict {
                let message = if command == "check" {
                    "--strict-unreachable rejects unreachable boxes"
                } else {
                    "--strict-unreachable prevents execution"
                };
                assert_eq!(stderr, format!("{warnings}{name}: error: {message}\n"));
            } else if camera_mode {
                let prompt = "[SpiderCam] Enter: next box; q: stop\n";
                assert!(stderr.starts_with(&warnings), "{args:?}");
                assert_eq!(stderr.matches("[SpiderCam step=").count(), 2);
                assert_eq!(
                    stderr.matches(prompt).count(),
                    usize::from(flags.contains(&"--spidercam-step"))
                );
                assert_eq!(stderr.replace(prompt, "").as_bytes(), camera.stderr);
            } else {
                assert_eq!(stderr, warnings, "{stage}: {args:?}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn directional_branch_execution_and_errors_follow_selected_path() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-directional-branch-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("direction.dso");
    let name = path.to_str().unwrap();
    for up in [false, true] {
        for (condition, selected) in [
            ("true", true),
            ("false", false),
            ("n < 2", true),
            ("n > 2", false),
        ] {
            for missing in [false, true] {
                let context = format!("up={up} condition={condition} missing={missing}");
                let (source, row, column) =
                    common::directional_branch_source(up, condition, missing);
                std::fs::write(&path, source).unwrap();
                let error = selected && missing;
                let expected = if error {
                    "9\n"
                } else if selected {
                    "9\n1\n"
                } else {
                    "9\n2\n"
                };
                let run = with_input(&["run", name], "");
                assert_eq!(
                    run.status.code(),
                    Some(if error { 1 } else { 0 }),
                    "{context}"
                );
                assert_eq!(run.stdout, expected.as_bytes(), "{context}");
                let stderr = String::from_utf8(run.stderr.clone()).unwrap();
                if error {
                    assert!(
                        stderr.starts_with(&format!(
                            "{name}:{row}:{column}: error: undefined variable: missing\n"
                        )),
                        "{context}: {stderr}"
                    );
                } else {
                    assert!(stderr.is_empty(), "{context}: {stderr}");
                }
                let camera = with_input(&["run", name, "--spidercam"], "");
                assert_eq!(camera.status.code(), run.status.code(), "{context}");
                assert_eq!(camera.stdout, run.stdout, "{context}");
                let camera_stderr = String::from_utf8(camera.stderr).unwrap();
                if selected {
                    assert!(
                        camera_stderr.contains(&format!(
                            "before line={row} offset={column} caffeine=0]\nvariables: {{n=1}}"
                        )),
                        "{context}"
                    );
                }
                assert_eq!(camera_stderr.contains(" finished "), !error, "{context}");
                assert!(camera_stderr.ends_with(&stderr), "{context}");
                for (command, flags) in [
                    ("check", &[][..]),
                    ("check", &["--strict-unreachable"][..]),
                    ("run", &["--strict-unreachable"][..]),
                    ("run", &["--spidercam-step"][..]),
                ] {
                    let mut args = vec![command, name];
                    args.extend_from_slice(flags);
                    let output = with_input(&args, "\n\n\n\n\n");
                    let check = command == "check";
                    assert_eq!(
                        output.status.code(),
                        Some(if !check && error { 1 } else { 0 }),
                        "{context}: {args:?}"
                    );
                    assert_eq!(
                        output.stdout,
                        if check {
                            b"".as_slice()
                        } else {
                            expected.as_bytes()
                        },
                        "{context}: {args:?}"
                    );
                    let actual = String::from_utf8(output.stderr).unwrap();
                    if flags.contains(&"--spidercam-step") {
                        assert_eq!(
                            actual.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                            camera_stderr,
                            "{context}"
                        );
                    } else if check {
                        assert!(actual.is_empty(), "{context}");
                    } else {
                        assert_eq!(actual, stderr, "{context}");
                    }
                }
            }
        }
        let (source, row, column) = common::directional_branch_source(up, "true", true);
        std::fs::write(&path, source).unwrap();
        for (input, message) in [
            ("\n\n\n\n", "SpiderCam interrupted: end of control input"),
            ("\n\n\n\nq\n", "SpiderCam interrupted by user"),
        ] {
            let output = with_input(&["run", name, "--spidercam-step"], input);
            assert_eq!(output.status.code(), Some(130));
            assert_eq!(output.stdout, b"9\n");
            let stderr = String::from_utf8(output.stderr).unwrap();
            assert!(stderr.contains(&format!("before line={row} offset={column} caffeine=0]")));
            assert!(!stderr.contains("undefined variable"));
            assert!(stderr.ends_with(&format!("{name}: {message}\n")));
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn branch_repair_separates_compile_errors_from_runtime_errors() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-branch-repair-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("repair.dso");
    let name = path.to_str().unwrap();
    for (condition, true_value, false_value, compile_error, runtime_error, stdout) in [
        (true, "missing", "1 + 2", true, false, ""),
        (false, "missing", "1 + 2", true, false, ""),
        (true, "missing", "2", false, true, "before\n"),
        (true, "value", "2", false, false, "before\n7\n"),
        (false, "missing", "2", false, false, "before\n2\n"),
    ] {
        let context = format!("{condition} {true_value} {false_value}");
        let (source, true_column) =
            common::branch_repair_source(condition, true_value, false_value);
        std::fs::write(&path, &source).unwrap();
        let run = with_input(&["run", name], "");
        assert_eq!(
            run.status.code(),
            Some(if compile_error {
                2
            } else if runtime_error {
                1
            } else {
                0
            }),
            "{context}"
        );
        assert_eq!(run.stdout, stdout.as_bytes(), "{context}");
        let stderr = String::from_utf8(run.stderr.clone()).unwrap();
        if compile_error {
            let column = source
                .lines()
                .nth(5)
                .unwrap()
                .chars()
                .take_while(|&ch| ch == ' ')
                .count()
                + 1;
            assert!(
                stderr.starts_with(&format!(
                    "{name}:6:{column}: error: unsupported or invalid box [chirp(1 + 2)]\n"
                )),
                "{context}: {stderr}"
            );
            assert!(!stderr.contains("undefined variable"), "{context}");
        } else if runtime_error {
            assert!(
                stderr.starts_with(&format!(
                    "{name}:2:{true_column}: error: undefined variable: missing\n"
                )),
                "{context}: {stderr}"
            );
        } else {
            assert!(stderr.is_empty(), "{context}: {stderr}");
        }
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), run.status.code(), "{context}");
        assert_eq!(camera.stdout, run.stdout, "{context}");
        let camera_stderr = String::from_utf8(camera.stderr).unwrap();
        assert!(camera_stderr.ends_with(&stderr), "{context}");
        assert_eq!(
            camera_stderr.contains("[SpiderCam step="),
            !compile_error,
            "{context}"
        );
        assert_eq!(
            camera_stderr.contains(" finished "),
            !compile_error && !runtime_error,
            "{context}"
        );
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let mut args = vec![command, name];
            args.extend_from_slice(flags);
            let result = with_input(&args, &"\n".repeat(10));
            let check = command == "check";
            let status = if compile_error {
                2
            } else if !check && runtime_error {
                1
            } else {
                0
            };
            assert_eq!(result.status.code(), Some(status), "{context}: {args:?}");
            assert_eq!(
                result.stdout,
                if check {
                    b"".as_slice()
                } else {
                    stdout.as_bytes()
                },
                "{context}: {args:?}"
            );
            let actual = String::from_utf8(result.stderr).unwrap();
            if flags.contains(&"--spidercam-step") {
                assert_eq!(
                    actual.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    camera_stderr,
                    "{context}"
                );
            } else if check && !compile_error {
                assert!(actual.is_empty(), "{context}: {actual}");
            } else {
                assert_eq!(actual, stderr, "{context}");
            }
        }
    }
    let (source, column) = common::branch_repair_source(true, "missing", "2");
    std::fs::write(&path, source).unwrap();
    for (input, message) in [
        (
            "\n".repeat(4),
            "SpiderCam interrupted: end of control input",
        ),
        (
            format!("{}q\n", "\n".repeat(4)),
            "SpiderCam interrupted by user",
        ),
    ] {
        let output = with_input(&["run", name, "--spidercam-step"], &input);
        assert_eq!(output.status.code(), Some(130));
        assert_eq!(output.stdout, b"before\n");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.contains(&format!(
            "before line=2 offset={column} caffeine=0]\nvariables: {{value=7}}"
        )));
        assert!(!stderr.contains("undefined variable"));
        assert!(stderr.ends_with(&format!("{name}: {message}\n")));
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn unreachable_syntax_errors_precede_warnings_and_execution() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-unreachable-syntax-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("unreachable.dso");
    std::fs::write(
        &path,
        "[☕ = 0]\n[start]→[chirp(\"before\")]→[end]\n[chirp(1)]\n[chirp(1 + 2)]→[end]\n",
    )
    .unwrap();
    let path = path.to_str().unwrap();
    let expected = format!(
        "{path}:4:1: error: unsupported or invalid box [chirp(1 + 2)]\n  location: line 4, column 1 (code-point offset, not display cells)\n  4 | >>[<<chirp(1 + 2)]→[end]\n  hint: Check the box syntax and the prototype's supported instructions.\n"
    );
    for (command, flags) in [
        ("check", &[][..]),
        ("check", &["--strict-unreachable"][..]),
        ("run", &[][..]),
        ("run", &["--strict-unreachable"][..]),
        ("run", &["--spidercam"][..]),
        ("run", &["--spidercam-step"][..]),
    ] {
        let mut args = vec![command, path];
        args.extend_from_slice(flags);
        let output = with_input(&args, "");
        assert_eq!(output.status.code(), Some(2), "{args:?}");
        assert!(output.stdout.is_empty(), "{args:?}");
        assert_eq!(
            String::from_utf8(output.stderr).unwrap(),
            expected,
            "{args:?}"
        );
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn unreachable_undefined_variable_is_not_evaluated() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-unreachable-variable-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("unreachable.dso");
    std::fs::write(
        &path,
        "[☕ = 0]\n[start]→[chirp(\"before\")]→[end]\n[chirp(missing)]→[end]\n",
    )
    .unwrap();
    let name = path.to_str().unwrap();
    let warnings = format!(
        "{name}:3:1: warning: unreachable box: no path from [start]\n  location: line 3, column 1 (code-point offset, not display cells)\n  3 | >>[<<chirp(missing)]→[end]\n  hint: Connect this box to the execution path, or remove it.\n\
         {name}:3:18: warning: unreachable box: no path from [start]\n  location: line 3, column 18 (code-point offset, not display cells)\n  3 | [chirp(missing)]→>>[<<end]\n  hint: Connect this box to the execution path, or remove it.\n"
    );
    for (command, flags, input, status, stdout) in [
        ("check", &[][..], "", 0, ""),
        ("check", &["--strict-unreachable"][..], "", 2, ""),
        ("run", &[][..], "", 0, "before\n"),
        ("run", &["--strict-unreachable"][..], "", 2, ""),
        ("run", &["--spidercam"][..], "", 0, "before\n"),
        ("run", &["--spidercam-step"][..], "\n\n", 0, "before\n"),
    ] {
        let mut args = vec![command, name];
        args.extend_from_slice(flags);
        let output = with_input(&args, input);
        assert_eq!(output.status.code(), Some(status), "{args:?}");
        assert_eq!(output.stdout, stdout.as_bytes(), "{args:?}");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.starts_with(&warnings), "{args:?}: {stderr}");
        assert!(
            !stderr.contains("undefined variable:"),
            "{args:?}: {stderr}"
        );
        if status == 2 {
            let message = if command == "check" {
                "--strict-unreachable rejects unreachable boxes"
            } else {
                "--strict-unreachable prevents execution"
            };
            assert_eq!(stderr, format!("{warnings}{name}: error: {message}\n"));
        } else if flags.is_empty() {
            assert_eq!(stderr, warnings);
        } else {
            assert_eq!(stderr.matches("[SpiderCam step=").count(), 3);
            assert!(stderr.contains("[SpiderCam step=3 finished"));
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn disconnected_wire_components_are_reported_once_in_source_order() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-wire-components-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("wires.dso");
    let line = "─ ──  ┌─┐  │";
    let source = format!("[☕ = 0]\n[start]→[end]\n{line}\n      └─┘  │\n[chirp(1)]→[end]\n");
    std::fs::write(&path, source).unwrap();
    let name = path.display();
    let mut expected = format!(
        "{name}:5:1: warning: unreachable box: no path from [start]\n  location: line 5, column 1 (code-point offset, not display cells)\n  5 | >>[<<chirp(1)]→[end]\n  hint: Connect this box to the execution path, or remove it.\n\
         {name}:5:12: warning: unreachable box: no path from [start]\n  location: line 5, column 12 (code-point offset, not display cells)\n  5 | [chirp(1)]→>>[<<end]\n  hint: Connect this box to the execution path, or remove it.\n"
    );
    for column in [1, 3, 7, 12] {
        let marked: String = line
            .chars()
            .enumerate()
            .map(|(index, ch)| {
                if index + 1 == column {
                    format!(">>{ch}<<")
                } else {
                    ch.to_string()
                }
            })
            .collect();
        expected.push_str(&format!(
            "{name}:3:{column}: error: wire is not part of a connected path\n  location: line 3, column {column} (code-point offset, not display cells)\n  3 | {marked}\n  hint: Connect this wire component to a source box and a destination arrow, or remove it.\n"
        ));
    }
    for (command, flags) in [
        ("check", &[][..]),
        ("check", &["--strict-unreachable"][..]),
        ("run", &[][..]),
        ("run", &["--strict-unreachable"][..]),
        ("run", &["--spidercam"][..]),
        ("run", &["--spidercam-step"][..]),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg(command)
            .arg(&path)
            .args(flags)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(2), "{command} {flags:?}");
        assert!(output.stdout.is_empty(), "{command} {flags:?}");
        assert_eq!(String::from_utf8(output.stderr).unwrap(), expected);
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn connection_diagnostics_include_all_problems_after_warnings() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, warnings, diagnostics) in [
        (
            "connection_errors.dso",
            vec!["3:1", "4:1", "5:1"],
            vec![
                ("2:1", "[start] requires 1 output paths; got 0"),
                ("4:1", "[chirp] requires 1 output paths; got 0"),
                ("5:1", "[assign] requires 1 output paths; got 0"),
                ("6:3", "wire is not part of a connected path"),
                ("7:3", "wire is not part of a connected path"),
                ("8:3", "orphan exit label"),
            ],
        ),
        (
            "connection_merge.dso",
            vec!["2:15"],
            vec![("2:9", "[end] requires 1 input paths; got 2")],
        ),
        (
            "connection_branch.dso",
            vec!["3:1"],
            vec![("2:9", "true exit missing; false exit missing")],
        ),
    ] {
        let path = base.join(name);
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{name}");
            assert!(output.stdout.is_empty(), "{name}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            let heads: Vec<_> = stderr
                .lines()
                .filter(|line| line.starts_with(&path.to_string_lossy().to_string()))
                .collect();
            assert_eq!(
                heads.len(),
                warnings.len() + diagnostics.len(),
                "{name}: {stderr}"
            );
            for (head, position) in heads.iter().zip(warnings.iter()) {
                assert!(
                    head.contains(&format!(":{position}: warning: unreachable box")),
                    "{name}: {head}"
                );
            }
            for (head, (position, message)) in
                heads[warnings.len()..].iter().zip(diagnostics.iter())
            {
                assert!(
                    head.ends_with(&format!(":{position}: error: {message}")),
                    "{name}: {head}"
                );
            }
            assert!(!stderr.contains("--strict-unreachable"), "{name}");
            assert!(!stderr.contains("[SpiderCam step="), "{name}");
        }
    }
}

#[test]
fn unpaid_cycle_diagnostics_report_each_cycle_after_warnings() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let message =
        "non-caffeine-consuming cycle; graph must be acyclic after removing while true exits";
    for (name, warnings, cycles) in [
        ("loop_unpaid_cycle.dso", vec![], vec![(4, 25)]),
        ("unreachable_cycle.dso", vec![(5, 1)], vec![(5, 1)]),
        (
            "unreachable_two_cycles.dso",
            vec![(5, 1), (8, 1)],
            vec![(5, 1), (8, 1)],
        ),
    ] {
        let path = base.join(name);
        let source = std::fs::read_to_string(&path).unwrap();
        let lines: Vec<_> = source.split('\n').collect();
        let diagnostic = |row: usize, column: usize, severity: &str, text: &str, hint: &str| {
            let line: Vec<char> = lines[row - 1].chars().collect();
            let marked = format!(
                "{}>>{}<<{}",
                line[..column - 1].iter().collect::<String>(),
                line[column - 1],
                line[column..].iter().collect::<String>()
            );
            format!(
                "{}:{row}:{column}: {severity}: {text}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}{hint}\n",
                path.display()
            )
        };
        let mut expected = String::new();
        for (row, column) in warnings {
            expected.push_str(&diagnostic(
                row,
                column,
                "warning",
                "unreachable box: no path from [start]",
                "\n  hint: Connect this box to the execution path, or remove it.",
            ));
        }
        for (row, column) in cycles {
            expected.push_str(&diagnostic(row, column, "error", message, ""));
        }
        for command in ["check", "run"] {
            for strict in [false, true] {
                let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
                process.arg(command).arg(&path);
                if strict {
                    process.arg("--strict-unreachable");
                }
                let output = process.output().unwrap();
                assert_eq!(output.status.code(), Some(2), "{name}");
                assert!(output.stdout.is_empty(), "{name}");
                assert_eq!(
                    String::from_utf8(output.stderr).unwrap(),
                    expected,
                    "{name}"
                );
            }
        }
    }
}

#[test]
fn missing_or_duplicate_start_and_missing_end_report_positions() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let message = "map requires exactly one [start] and at least one [end]";
    for (name, marked) in [
        (
            "missing_start.dso",
            vec![(4, 5, "    >>[<<chirp(\"線\")]→[end]")],
        ),
        ("missing_end.dso", vec![(2, 1, ">>[<<start]→[chirp(1)]")]),
        (
            "duplicate_start.dso",
            vec![
                (2, 3, "  >>[<<start]→[end]"),
                (3, 6, "     >>[<<start]→[end]"),
            ],
        ),
        ("missing_start_wire.dso", vec![(2, 4, "   >>─<<")]),
    ] {
        let path = base.join(name);
        let expected = marked.iter().map(|(row, column, line)| {
            format!("{}:{row}:{column}: error: {message}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {line}\n", path.display())
        }).collect::<String>();
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &[][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .args(flags)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(2), "{name} {command} {flags:?}");
            assert!(output.stdout.is_empty(), "{name}");
            assert_eq!(
                String::from_utf8(output.stderr).unwrap(),
                expected,
                "{name}"
            );
        }
    }
}

#[test]
fn strict_unreachable_accepts_reachable_and_rejects_repeated_flags() {
    for name in ["loop.dso", "cafe.dso"] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("check")
            .arg("--strict-unreachable")
            .arg(fixture(name))
            .output()
            .unwrap();
        assert!(output.status.success(), "{name}");
        assert!(
            output.stdout.is_empty() && output.stderr.is_empty(),
            "{name}"
        );
    }
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(fixture("loop.dso"))
        .arg("--strict-unreachable")
        .arg("--strict-unreachable")
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    assert!(String::from_utf8_lossy(&output.stderr).contains("only be specified once"));
}

#[test]
fn if_selects_paths_and_handles_errors() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (path, code, stdout) in [
        (fixture("branch.dso"), 0, "販売できるよ！\n"),
        (base.join("if_false.dso"), 0, "売り切れ！\n"),
        (base.join("if_missing.dso"), 1, "before\n"),
        (base.join("if_invalid.dso"), 2, ""),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(&path)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(code), "{path:?}");
        assert_eq!(output.stdout, stdout.as_bytes(), "{path:?}");
        if code == 0 {
            assert!(output.stderr.is_empty(), "{path:?}");
        } else {
            assert!(!output.stderr.is_empty(), "{path:?}");
        }
        let checked = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("check")
            .arg(&path)
            .output()
            .unwrap();
        assert_eq!(
            checked.status.code(),
            Some(if code == 2 { 2 } else { 0 }),
            "{path:?}"
        );
        assert!(checked.stdout.is_empty(), "{path:?}");
    }
}

#[test]
fn if_missing_fixture_is_checked_before_runtime_and_preserves_output() {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/if_missing.dso");
    let source = std::fs::read_to_string(&path).unwrap();
    let line = source.lines().nth(1).unwrap();
    let marked = line.replacen("[if (", ">>[<<if (", 1);
    let error = format!(
        "{}:2:27: error: undefined variable: missing\n  location: line 2, column 27 (code-point offset, not display cells)\n  2 | {marked}\n  hint: Assign missing before reading it on this execution path, and check its spelling. A later or unreachable assignment does not initialize it.\n",
        path.display()
    );
    for (command, flag, input) in [
        ("check", None, ""),
        ("check", Some("--strict-unreachable"), ""),
        ("run", None, ""),
        ("run", Some("--strict-unreachable"), ""),
        ("run", Some("--spidercam"), ""),
        ("run", Some("--spidercam-step"), "\n\n\n"),
        ("run", Some("--spidercam-step"), "q\n"),
    ] {
        let mut args = vec![command, path.to_str().unwrap()];
        if let Some(flag) = flag {
            args.push(flag);
        }
        let output = with_input(&args, input);
        let context = format!("{command}, {flag:?}, {input:?}");
        let stderr = String::from_utf8(output.stderr).unwrap();
        if command == "check" {
            assert_eq!(output.status.code(), Some(0), "{context}");
            assert!(output.stdout.is_empty(), "{context}");
            assert!(stderr.is_empty(), "{context}");
        } else if input == "q\n" {
            assert_eq!(output.status.code(), Some(130), "{context}");
            assert!(output.stdout.is_empty(), "{context}");
            assert!(
                stderr.contains("SpiderCam interrupted by user"),
                "{context}"
            );
            assert!(!stderr.contains("undefined variable"), "{context}");
        } else {
            assert_eq!(output.status.code(), Some(1), "{context}");
            assert_eq!(output.stdout, b"before\n", "{context}");
            if matches!(flag, Some("--spidercam" | "--spidercam-step")) {
                assert!(stderr.contains("[SpiderCam step=3 before"), "{context}");
                assert!(stderr.ends_with(&error), "{context}: {stderr}");
                assert!(!stderr.contains(" finished line="), "{context}");
            } else {
                assert_eq!(stderr, error, "{context}");
            }
        }
    }
}

#[test]
fn loop_suggestions_use_only_initialized_variables() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-loop-suggestions-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("suggestions.dso");
    let name = path.to_str().unwrap();
    for (cups, limit, threshold, error, candidates) in [
        (0, 0, 0, None, None),
        (0, 2, 0, Some("caffeine exhausted"), None),
        (
            1,
            2,
            0,
            Some("undefined variable: count"),
            Some("count_c, count_b, count_a"),
        ),
        (1, 2, 1, Some("caffeine exhausted"), None),
        (
            2,
            2,
            1,
            Some("undefined variable: count"),
            Some("count_d, count_c, count_b"),
        ),
        (1, 1, 1, None, None),
    ] {
        let context = format!("cups={cups} limit={limit} threshold={threshold}");
        let (source, outer, inner) = common::loop_suggestions_source(cups, limit, threshold);
        std::fs::write(&path, source).unwrap();
        let run = with_input(&["run", name], "");
        assert_eq!(
            run.status.code(),
            Some(if error.is_some() { 1 } else { 0 }),
            "{context}"
        );
        assert_eq!(run.stdout, b"before\n", "{context}");
        let stderr = String::from_utf8(run.stderr.clone()).unwrap();
        if let Some(message) = error {
            let (line, offset) = if candidates.is_some() {
                (8, inner)
            } else {
                (4, outer)
            };
            assert!(
                stderr.starts_with(&format!("{name}:{line}:{offset}: error: {message}")),
                "{context}: {stderr}"
            );
        } else {
            assert!(stderr.is_empty(), "{context}: {stderr}");
        }
        if let Some(candidates) = candidates {
            assert!(
                stderr.contains(&format!("Did you mean: {candidates}?")),
                "{context}: {stderr}"
            );
        } else {
            assert!(!stderr.contains("Did you mean:"), "{context}");
        }
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), run.status.code(), "{context}");
        assert_eq!(camera.stdout, run.stdout, "{context}");
        let camera_stderr = String::from_utf8(camera.stderr).unwrap();
        assert!(camera_stderr.ends_with(&stderr), "{context}");
        assert_eq!(
            camera_stderr.contains(" finished "),
            error.is_none(),
            "{context}"
        );
        if candidates.is_some() {
            let variables = if threshold == 0 {
                "variables: {count_a=0, count_b=0, count_c=0, n=0}"
            } else {
                "variables: {count_a=0, count_b=0, count_c=0, count_d=0, n=1}"
            };
            assert!(
                camera_stderr.contains(&format!(
                    "before line=8 offset={inner} caffeine=0]\n{variables}"
                )),
                "{context}"
            );
        }
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let mut args = vec![command, name];
            args.extend_from_slice(flags);
            let output = with_input(&args, &"\n".repeat(30));
            let check = command == "check";
            assert_eq!(
                output.status.code(),
                Some(if !check && error.is_some() { 1 } else { 0 }),
                "{context}: {args:?}"
            );
            assert_eq!(
                output.stdout,
                if check {
                    b"".as_slice()
                } else {
                    b"before\n".as_slice()
                },
                "{context}: {args:?}"
            );
            let actual = String::from_utf8(output.stderr).unwrap();
            if flags.contains(&"--spidercam-step") {
                assert_eq!(
                    actual.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    camera_stderr,
                    "{context}"
                );
            } else if check {
                assert!(actual.is_empty(), "{context}");
            } else {
                assert_eq!(actual, stderr, "{context}");
            }
        }
    }
    for (cups, threshold, steps) in [(1, 0, 8), (2, 1, 12)] {
        let (source, _, inner) = common::loop_suggestions_source(cups, 2, threshold);
        std::fs::write(&path, source).unwrap();
        for (input, message) in [
            (
                "\n".repeat(steps),
                "SpiderCam interrupted: end of control input",
            ),
            (
                format!("{}q\n", "\n".repeat(steps)),
                "SpiderCam interrupted by user",
            ),
        ] {
            let output = with_input(&["run", name, "--spidercam-step"], &input);
            assert_eq!(output.status.code(), Some(130));
            assert_eq!(output.stdout, b"before\n");
            let stderr = String::from_utf8(output.stderr).unwrap();
            assert!(stderr.contains(&format!("before line=8 offset={inner} caffeine=0]")));
            assert!(!stderr.contains("undefined variable"));
            assert!(stderr.ends_with(&format!("{name}: {message}\n")));
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn nested_if_suggestions_only_use_variables_from_the_executed_path() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-if-path-variables-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("condition.dso");
    let prefix = "[start]→[chirp(\"before\")]→";
    let pad = " ".repeat(prefix.chars().count());
    for (selected, missing, suggestion) in [
        ("true", "coutn", Some("count")),
        ("true", "countr", Some("count")),
        ("false", "coutn", None),
        ("false", "countr", Some("counter")),
    ] {
        let first = format!("{prefix}[if ({selected})]─[true]→[web count = 2]→");
        let second = format!("{pad}[web counter = 2]→");
        let first_pad = " ".repeat(first.chars().count());
        let second_pad = " ".repeat(second.chars().count());
        let first_line = format!("{first}[if ({missing} > 0)]─[true]→[end]");
        let second_line = format!("{second}[if ({missing} > 0)]─[true]→[end]");
        let source = format!(
            "[☕ = 7]\n{first_pad}[end]\n{first_pad}↑\n{first_pad}[false]\n{first_pad}│\n{first_line}\n{pad}│\n{pad}[false]\n{pad}↓\n{second_line}\n{second_pad}│\n{second_pad}[false]\n{second_pad}↓\n{second_pad}[end]\n"
        );
        std::fs::write(&path, source).unwrap();
        let (row, column, line, variable) = if selected == "true" {
            (6, first.chars().count() + 1, &first_line, "count")
        } else {
            (10, second.chars().count() + 1, &second_line, "counter")
        };
        let marked = line.replacen(
            &format!("[if ({missing}"),
            &format!(">>[<<if ({missing}"),
            1,
        );
        let suggestion = suggestion.map_or(String::new(), |name| format!(" Did you mean: {name}?"));
        let error = format!(
            "{}:{row}:{column}: error: undefined variable: {missing}\n  location: line {row}, column {column} (code-point offset, not display cells)\n  {row} | {marked}\n  hint: Assign {missing} before reading it on this execution path, and check its spelling. A later or unreachable assignment does not initialize it.{suggestion}\n",
            path.display()
        );
        for (command, flag, input) in [
            ("check", None, ""),
            ("check", Some("--strict-unreachable"), ""),
            ("run", None, ""),
            ("run", Some("--strict-unreachable"), ""),
            ("run", Some("--spidercam"), ""),
            ("run", Some("--spidercam-step"), "\n\n\n\n\n"),
        ] {
            let mut args = vec![command, path.to_str().unwrap()];
            if let Some(flag) = flag {
                args.push(flag);
            }
            let output = with_input(&args, input);
            let context = format!("{selected}, {missing}, {command}, {flag:?}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            if command == "check" {
                assert_eq!(output.status.code(), Some(0), "{context}");
                assert!(output.stdout.is_empty(), "{context}");
                assert!(stderr.is_empty(), "{context}: {stderr}");
            } else {
                assert_eq!(output.status.code(), Some(1), "{context}");
                assert_eq!(output.stdout, b"before\n", "{context}");
                if matches!(flag, Some("--spidercam" | "--spidercam-step")) {
                    assert!(
                        stderr.contains(&format!(
                            "[SpiderCam step=5 before line={row} offset={column} caffeine=7]\nvariables: {{{variable}=2}}\n"
                        )),
                        "{context}: {stderr}"
                    );
                    assert!(stderr.ends_with(&error), "{context}: {stderr}");
                    assert!(!stderr.contains(" finished line="), "{context}");
                } else {
                    assert_eq!(stderr, error, "{context}");
                }
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn if_conditions_select_one_branch_or_report_first_missing_operand() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-if-conditions-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("condition.dso");
    let cases = [
        ("true", Some(1), None),
        ("false", Some(2), None),
        ("count < 3", Some(1), None),
        ("count < 2", Some(2), None),
        ("count <= 2", Some(1), None),
        ("count <= 1", Some(2), None),
        ("count > 1", Some(1), None),
        ("count > 2", Some(2), None),
        ("count >= 2", Some(1), None),
        ("count >= 3", Some(2), None),
        ("count == 02", Some(1), None),
        ("count == 3", Some(2), None),
        ("count != 3", Some(1), None),
        ("count != 02", Some(2), None),
        ("missing_left > missing_right", None, Some("missing_left")),
        ("count > missing_right", None, Some("missing_right")),
        ("countt > 0", None, Some("countt")),
    ];
    let prefix = "[start]→[web count = 2]→[chirp(\"before\")]→";
    let pad = " ".repeat(prefix.chars().count());
    let column = prefix.chars().count() + 1;
    for (condition, selected, missing) in cases {
        let line = format!("{prefix}[if ({condition})]─[true]→[chirp(1)]→[end]");
        let source =
            format!("[☕ = 0]\n{line}\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[chirp(2)]→[end]\n");
        std::fs::write(&path, source).unwrap();
        let expected_error = missing.map(|name| {
            let suggestion = if name == "countt" {
                " Did you mean: count?"
            } else {
                ""
            };
            let marked = line.replacen("[if (", ">>[<<if (", 1);
            format!(
                "{}:2:{column}: error: undefined variable: {name}\n  location: line 2, column {column} (code-point offset, not display cells)\n  2 | {marked}\n  hint: Assign {name} before reading it on this execution path, and check its spelling. A later or unreachable assignment does not initialize it.{suggestion}\n",
                path.display()
            )
        });
        for (command, flag) in [
            ("check", None),
            ("check", Some("--strict-unreachable")),
            ("run", None),
            ("run", Some("--strict-unreachable")),
            ("run", Some("--spidercam")),
            ("run", Some("--spidercam-step")),
        ] {
            let mut process = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
            process.arg(command).arg(&path);
            if let Some(flag) = flag {
                process.arg(flag);
            }
            if flag == Some("--spidercam-step") {
                process.stdin(Stdio::piped());
            }
            let mut child = process
                .stdout(Stdio::piped())
                .stderr(Stdio::piped())
                .spawn()
                .unwrap();
            if flag == Some("--spidercam-step") {
                child
                    .stdin
                    .take()
                    .unwrap()
                    .write_all(b"\n\n\n\n\n")
                    .unwrap();
            }
            let output = child.wait_with_output().unwrap();
            let context = format!("{condition:?}, {command}, {flag:?}");
            let is_run = command == "run";
            assert_eq!(
                output.status.code(),
                Some(if is_run && missing.is_some() { 1 } else { 0 }),
                "{context}"
            );
            let expected_stdout = if !is_run {
                String::new()
            } else if let Some(branch) = selected {
                format!("before\n{branch}\n")
            } else {
                "before\n".into()
            };
            assert_eq!(output.stdout, expected_stdout.as_bytes(), "{context}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            let camera = matches!(flag, Some("--spidercam" | "--spidercam-step"));
            if camera {
                assert!(stderr.contains("[SpiderCam step=1 before"), "{context}");
                assert_eq!(
                    stderr.contains(" finished line="),
                    missing.is_none(),
                    "{context}"
                );
            }
            if is_run && let Some(error) = &expected_error {
                if camera {
                    assert!(stderr.ends_with(error), "{context}: {stderr}");
                } else {
                    assert_eq!(&stderr, error, "{context}");
                }
            } else if !camera {
                assert!(stderr.is_empty(), "{context}: {stderr}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn string_escapes_preserve_output_and_unicode_box_positions() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-string-output-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("strings.dso");
    let name = path.to_str().unwrap();
    for &(literal, text) in common::STRING_CASES {
        for missing in [false, true] {
            let context = format!("literal={literal:?} missing={missing}");
            let (source, offset) = common::string_case_source(literal, missing);
            std::fs::write(&path, &source).unwrap();
            let expected = format!("{text}\n{}", if missing { "" } else { "終\n" });
            let run = with_input(&["run", name], "");
            assert_eq!(
                run.status.code(),
                Some(if missing { 1 } else { 0 }),
                "{context}"
            );
            assert_eq!(run.stdout, expected.as_bytes(), "{context}");
            let stderr = String::from_utf8(run.stderr.clone()).unwrap();
            if missing {
                assert!(
                    stderr.starts_with(&format!(
                        "{name}:2:{offset}: error: undefined variable: missing\n"
                    )),
                    "{context}: {stderr}"
                );
                let marked = source
                    .lines()
                    .nth(1)
                    .unwrap()
                    .replace("[chirp(missing)]", ">>[<<chirp(missing)]");
                assert!(stderr.contains(&format!("  2 | {marked}\n")), "{context}");
            } else {
                assert!(stderr.is_empty(), "{context}: {stderr}");
            }
            let camera = with_input(&["run", name, "--spidercam"], "");
            assert_eq!(camera.status.code(), run.status.code(), "{context}");
            assert_eq!(camera.stdout, run.stdout, "{context}");
            let camera_stderr = String::from_utf8(camera.stderr).unwrap();
            assert!(
                camera_stderr.contains(&format!("before line=2 offset={offset} caffeine=0]")),
                "{context}"
            );
            assert!(camera_stderr.ends_with(&stderr), "{context}");
            assert_eq!(camera_stderr.contains(" finished "), !missing, "{context}");
            for (command, flags) in [
                ("check", &[][..]),
                ("check", &["--strict-unreachable"][..]),
                ("run", &["--strict-unreachable"][..]),
                ("run", &["--spidercam-step"][..]),
            ] {
                let mut args = vec![command, name];
                args.extend_from_slice(flags);
                let result = with_input(&args, "\n\n\n");
                let check = command == "check";
                assert_eq!(
                    result.status.code(),
                    Some(if !check && missing { 1 } else { 0 }),
                    "{context} {args:?}"
                );
                assert_eq!(
                    result.stdout,
                    if check {
                        b"".as_slice()
                    } else {
                        expected.as_bytes()
                    },
                    "{context} {args:?}"
                );
                let actual = String::from_utf8(result.stderr).unwrap();
                if flags.contains(&"--spidercam-step") {
                    assert_eq!(
                        actual.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                        camera_stderr,
                        "{context}"
                    );
                } else if check {
                    assert!(actual.is_empty(), "{context}");
                } else {
                    assert_eq!(actual, stderr, "{context}");
                }
            }
            for (input, message) in [
                ("\n\n", "SpiderCam interrupted: end of control input"),
                ("\n\nq\n", "SpiderCam interrupted by user"),
            ] {
                let result = with_input(&["run", name, "--spidercam-step"], input);
                assert_eq!(result.status.code(), Some(130), "{context}");
                assert_eq!(result.stdout, format!("{text}\n").as_bytes(), "{context}");
                let actual = String::from_utf8(result.stderr).unwrap();
                assert!(
                    actual.ends_with(&format!("{name}: {message}\n")),
                    "{context}"
                );
                assert!(!actual.contains("undefined variable"), "{context}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn unicode_escapes_run() {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/unicode_escapes.dso");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(path)
        .output()
        .unwrap();
    assert!(output.status.success());
    assert_eq!(output.stdout, "🕷 ☕ \u{10ffff}\n".as_bytes());
    assert!(output.stderr.is_empty());
}

#[test]
fn loop_branch_missing_variable_depends_on_executed_path() {
    let original = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/loop_branch.dso"),
    )
    .unwrap();
    for needle in ["[☕ = 3]", "while (n < 3)", "if (n < 2)", "[chirp(99)]"] {
        assert_eq!(original.matches(needle).count(), 1, "{needle}");
    }
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-loop-branch-missing-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("loop_branch.dso");
    let name = path.to_str().unwrap();
    for (limit, threshold, cups, stdout, error) in [
        (0, 0, 0, "", None),
        (2, 2, 2, "0\n1\n", None),
        (3, 0, 0, "", Some((4, 21, "caffeine exhausted"))),
        (3, 0, 1, "", Some((8, 44, "undefined variable: missing"))),
        (3, 2, 2, "0\n1\n", Some((4, 21, "caffeine exhausted"))),
        (
            3,
            2,
            3,
            "0\n1\n",
            Some((8, 44, "undefined variable: missing")),
        ),
        (3, 3, 3, "0\n1\n2\n", None),
    ] {
        let context = format!("limit={limit} threshold={threshold} cups={cups}");
        let source = original
            .replace("[☕ = 3]", &format!("[☕ = {cups}]"))
            .replace("while (n < 3)", &format!("while (n < {limit})"))
            .replace("if (n < 2)", &format!("if (n < {threshold})"))
            .replace("[chirp(99)]", "[chirp(missing)]");
        std::fs::write(&path, source).unwrap();
        let run = with_input(&["run", name], "");
        assert_eq!(
            run.status.code(),
            Some(if error.is_some() { 1 } else { 0 }),
            "{context}"
        );
        assert_eq!(run.stdout, stdout.as_bytes(), "{context}");
        let stderr = String::from_utf8(run.stderr.clone()).unwrap();
        if let Some((line, column, message)) = error {
            assert!(
                stderr.starts_with(&format!("{name}:{line}:{column}: error: {message}")),
                "{context}: {stderr}"
            );
            assert_eq!(
                stderr.contains("undefined variable"),
                line == 8,
                "{context}"
            );
            assert_eq!(
                stderr.contains("caffeine exhausted"),
                line == 4,
                "{context}"
            );
        } else {
            assert!(stderr.is_empty(), "{context}: {stderr}");
        }
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), run.status.code(), "{context}");
        assert_eq!(camera.stdout, run.stdout, "{context}");
        let camera_stderr = String::from_utf8(camera.stderr).unwrap();
        assert!(camera_stderr.ends_with(&stderr), "{context}");
        assert_eq!(
            camera_stderr.contains(" finished "),
            error.is_none(),
            "{context}"
        );
        if matches!(error, Some((8, _, _))) {
            assert!(
                camera_stderr.contains(&format!(
                    "before line=8 offset=44 caffeine={}]\nvariables: {{n={threshold}}}",
                    cups - threshold - 1
                )),
                "{context}: {camera_stderr}"
            );
        }
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let mut args = vec![command, name];
            args.extend_from_slice(flags);
            let result = with_input(&args, &"\n".repeat(30));
            let check = command == "check";
            assert_eq!(
                result.status.code(),
                Some(if !check && error.is_some() { 1 } else { 0 }),
                "{context}: {args:?}"
            );
            assert_eq!(
                result.stdout,
                if check {
                    b"".as_slice()
                } else {
                    stdout.as_bytes()
                },
                "{context}: {args:?}"
            );
            let actual_stderr = String::from_utf8(result.stderr).unwrap();
            if flags.contains(&"--spidercam-step") {
                assert_eq!(
                    actual_stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    camera_stderr,
                    "{context}"
                );
            } else if check {
                assert!(actual_stderr.is_empty(), "{context}");
            } else {
                assert_eq!(actual_stderr, stderr, "{context}");
            }
        }
    }
    std::fs::write(&path, original.replace("[chirp(99)]", "[chirp(missing)]")).unwrap();
    for (input, message) in [
        (
            "\n".repeat(12),
            "SpiderCam interrupted: end of control input",
        ),
        (
            format!("{}q\n", "\n".repeat(12)),
            "SpiderCam interrupted by user",
        ),
    ] {
        let output = with_input(&["run", name, "--spidercam-step"], &input);
        assert_eq!(output.status.code(), Some(130));
        assert_eq!(output.stdout, b"0\n1\n");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.contains("before line=8 offset=44 caffeine=0]\nvariables: {n=2}"));
        assert!(!stderr.contains("undefined variable"));
        assert!(stderr.ends_with(&format!("{name}: {message}\n")));
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn conditional_inside_loop_tracks_caffeine_and_selected_path() {
    let original = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/loop_branch.dso"),
    )
    .unwrap();
    assert_eq!(original.matches("[☕ = 3]").count(), 1);
    assert_eq!(original.matches("while (n < 3)").count(), 1);
    assert_eq!(original.matches("if (n < 2)").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-loop-branch-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("loop_branch.dso");
    let name = path.to_str().unwrap();
    for limit in 0..=3 {
        for threshold in 0..=3 {
            for cups in 0..=4 {
                let context = format!("limit={limit} threshold={threshold} cups={cups}");
                let source = original
                    .replace("[☕ = 3]", &format!("[☕ = {cups}]"))
                    .replace("while (n < 3)", &format!("while (n < {limit})"))
                    .replace("if (n < 2)", &format!("if (n < {threshold})"));
                std::fs::write(&path, source).unwrap();
                let mut n = 0;
                let mut remaining = cups;
                let mut expected_stdout = String::new();
                let mut frames = Vec::new();
                let exhausted = loop {
                    frames.push((21, n, remaining));
                    if n >= limit {
                        break false;
                    }
                    if remaining == 0 {
                        break true;
                    }
                    remaining -= 1;
                    frames.push((44, n, remaining));
                    if n >= threshold {
                        expected_stdout.push_str("99\n");
                        break false;
                    }
                    expected_stdout.push_str(&format!("{n}\n"));
                    n += 1;
                };
                let run = with_input(&["run", name], "");
                assert_eq!(
                    run.status.code(),
                    Some(if exhausted { 1 } else { 0 }),
                    "{context}"
                );
                assert_eq!(run.stdout, expected_stdout.as_bytes(), "{context}");
                let stderr = String::from_utf8(run.stderr.clone()).unwrap();
                if exhausted {
                    assert!(
                        stderr.starts_with(&format!(
                            "{name}:4:21: error: caffeine exhausted before while body\n"
                        )),
                        "{context}: {stderr}"
                    );
                } else {
                    assert!(stderr.is_empty(), "{context}: {stderr}");
                }
                let camera = with_input(&["run", name, "--spidercam"], "");
                assert_eq!(camera.status.code(), run.status.code(), "{context}");
                assert_eq!(camera.stdout, run.stdout, "{context}");
                let camera_stderr = String::from_utf8(camera.stderr).unwrap();
                let mut lines = camera_stderr.lines();
                let mut actual_frames = Vec::new();
                while let Some(line) = lines.next() {
                    if line.starts_with("[SpiderCam step=")
                        && (line.contains(" before line=4 offset=21 ")
                            || line.contains(" before line=4 offset=44 "))
                    {
                        actual_frames.push((line, lines.next().expect("missing variables line")));
                    }
                }
                assert_eq!(actual_frames.len(), frames.len(), "{context}");
                for ((header, variables), (offset, value, caffeine)) in
                    actual_frames.iter().zip(frames)
                {
                    assert!(
                        header.contains(&format!(
                            "before line=4 offset={offset} caffeine={caffeine}]"
                        )),
                        "{context}: {header}"
                    );
                    assert_eq!(*variables, format!("variables: {{n={value}}}"), "{context}");
                }
                assert!(camera_stderr.ends_with(&stderr), "{context}");
                assert_eq!(
                    camera_stderr.contains(" finished "),
                    !exhausted,
                    "{context}"
                );
                for (command, flags) in [
                    ("check", &[][..]),
                    ("check", &["--strict-unreachable"][..]),
                    ("run", &["--strict-unreachable"][..]),
                    ("run", &["--spidercam-step"][..]),
                ] {
                    let mut args = vec![command, name];
                    args.extend_from_slice(flags);
                    let result = with_input(&args, &"\n".repeat(30));
                    let check = command == "check";
                    assert_eq!(
                        result.status.code(),
                        Some(if !check && exhausted { 1 } else { 0 }),
                        "{context}: {args:?}"
                    );
                    assert_eq!(
                        result.stdout,
                        if check {
                            b"".as_slice()
                        } else {
                            run.stdout.as_slice()
                        },
                        "{context}: {args:?}"
                    );
                    let actual_stderr = String::from_utf8(result.stderr).unwrap();
                    if flags.contains(&"--spidercam-step") {
                        assert_eq!(
                            actual_stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                            camera_stderr,
                            "{context}"
                        );
                    } else if check {
                        assert!(actual_stderr.is_empty(), "{context}");
                    } else {
                        assert_eq!(actual_stderr, stderr, "{context}");
                    }
                }
            }
        }
    }
    std::fs::write(&path, &original).unwrap();
    for (input, message) in [
        (
            "\n".repeat(7),
            "SpiderCam interrupted: end of control input",
        ),
        (
            format!("{}q\n", "\n".repeat(7)),
            "SpiderCam interrupted by user",
        ),
    ] {
        let output = with_input(&["run", name, "--spidercam-step"], &input);
        assert_eq!(output.status.code(), Some(130));
        assert_eq!(output.stdout, b"0\n");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.contains("before line=4 offset=44 caffeine=1]\nvariables: {n=1}"));
        assert!(stderr.ends_with(&format!("{name}: {message}\n")));
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn nested_loops_repeat_outer_body_and_share_caffeine() {
    let original = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/nested_repeat.dso"),
    )
    .unwrap();
    assert_eq!(original.matches("[☕ = 6]").count(), 1);
    assert_eq!(original.matches("i < 2").count(), 1);
    assert_eq!(original.matches("j < 2").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-nested-repeat-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("nested.dso");
    let name = path.to_str().unwrap();
    let cases: &[(u32, u32, u32, &str, Option<u32>, &[(u32, u32)])] = &[
        (2, 2, 0, "", Some(21), &[(21, 0)]),
        (2, 2, 1, "", Some(56), &[(21, 1), (56, 0)]),
        (2, 2, 2, "0\n", Some(56), &[(21, 2), (56, 1), (56, 0)]),
        (
            2,
            2,
            3,
            "0\n1\n",
            Some(21),
            &[(21, 3), (56, 2), (56, 1), (56, 0), (21, 0)],
        ),
        (
            2,
            2,
            4,
            "0\n1\n",
            Some(56),
            &[(21, 4), (56, 3), (56, 2), (56, 1), (21, 1), (56, 0)],
        ),
        (
            2,
            2,
            5,
            "0\n1\n0\n",
            Some(56),
            &[
                (21, 5),
                (56, 4),
                (56, 3),
                (56, 2),
                (21, 2),
                (56, 1),
                (56, 0),
            ],
        ),
        (
            2,
            2,
            6,
            "0\n1\n0\n1\n",
            None,
            &[
                (21, 6),
                (56, 5),
                (56, 4),
                (56, 3),
                (21, 3),
                (56, 2),
                (56, 1),
                (56, 0),
                (21, 0),
            ],
        ),
        (
            2,
            2,
            7,
            "0\n1\n0\n1\n",
            None,
            &[
                (21, 7),
                (56, 6),
                (56, 5),
                (56, 4),
                (21, 4),
                (56, 3),
                (56, 2),
                (56, 1),
                (21, 1),
            ],
        ),
        (0, 2, 0, "", None, &[(21, 0)]),
        (
            2,
            0,
            2,
            "",
            None,
            &[(21, 2), (56, 1), (21, 1), (56, 0), (21, 0)],
        ),
    ];
    for &(outer, inner, cups, expected_stdout, error_offset, expected_frames) in cases {
        let context = format!("outer={outer} inner={inner} cups={cups}");
        let source = original
            .replace("[☕ = 6]", &format!("[☕ = {cups}]"))
            .replace("i < 2", &format!("i < {outer}"))
            .replace("j < 2", &format!("j < {inner}"));
        std::fs::write(&path, source).unwrap();
        let run = with_input(&["run", name], "");
        assert_eq!(
            run.status.code(),
            Some(if error_offset.is_some() { 1 } else { 0 }),
            "{context}"
        );
        assert_eq!(run.stdout, expected_stdout.as_bytes(), "{context}");
        let stderr = String::from_utf8(run.stderr.clone()).unwrap();
        if let Some(offset) = error_offset {
            assert!(
                stderr.starts_with(&format!(
                    "{name}:6:{offset}: error: caffeine exhausted before while body\n"
                )),
                "{context}: {stderr}"
            );
        } else {
            assert!(stderr.is_empty(), "{context}: {stderr}");
        }
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), run.status.code(), "{context}");
        assert_eq!(camera.stdout, run.stdout, "{context}");
        let camera_stderr = String::from_utf8(camera.stderr).unwrap();
        let frames: Vec<_> = camera_stderr
            .lines()
            .filter(|line| {
                line.starts_with("[SpiderCam step=")
                    && (line.contains(" before line=6 offset=21 ")
                        || line.contains(" before line=6 offset=56 "))
            })
            .collect();
        assert_eq!(frames.len(), expected_frames.len(), "{context}");
        for (frame, (offset, remaining)) in frames.iter().zip(expected_frames) {
            assert!(
                frame.contains(&format!(
                    "before line=6 offset={offset} caffeine={remaining}]"
                )),
                "{context}: {frame}"
            );
        }
        assert_eq!(
            camera_stderr.contains(" finished "),
            error_offset.is_none(),
            "{context}"
        );
        assert!(camera_stderr.ends_with(&stderr), "{context}");
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let mut args = vec![command, name];
            args.extend_from_slice(flags);
            let result = with_input(&args, &"\n".repeat(40));
            let check = command == "check";
            assert_eq!(
                result.status.code(),
                Some(if !check && error_offset.is_some() {
                    1
                } else {
                    0
                }),
                "{context} {args:?}"
            );
            assert_eq!(
                result.stdout,
                if check {
                    b"".as_slice()
                } else {
                    run.stdout.as_slice()
                },
                "{context} {args:?}"
            );
            let actual_stderr = String::from_utf8(result.stderr).unwrap();
            if flags.contains(&"--spidercam-step") {
                assert_eq!(
                    actual_stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    camera_stderr,
                    "{context}"
                );
            } else if check {
                assert!(actual_stderr.is_empty(), "{context}");
            } else {
                assert_eq!(actual_stderr, stderr, "{context}");
            }
        }
    }
    std::fs::write(&path, &original).unwrap();
    for (input, message) in [
        (
            "\n".repeat(14),
            "SpiderCam interrupted: end of control input",
        ),
        (
            format!("{}q\n", "\n".repeat(14)),
            "SpiderCam interrupted by user",
        ),
    ] {
        let output = with_input(&["run", name, "--spidercam-step"], &input);
        assert_eq!(output.status.code(), Some(130));
        assert_eq!(output.stdout, b"0\n1\n");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.contains("before line=6 offset=56 caffeine=2]"));
        assert!(stderr.contains("variables: {i=1, j=0}"));
        assert!(stderr.ends_with(&format!("{name}: {message}\n")));
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn nested_loops_share_caffeine_and_preserve_false_exits() {
    let original = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/nested_caffeine.dso"),
    )
    .unwrap();
    assert_eq!(original.matches("[☕ = 0]").count(), 1);
    assert_eq!(original.matches("0 < 1").count(), 1);
    assert_eq!(original.matches("n < 2").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-nested-caffeine-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("nested.dso");
    let name = path.to_str().unwrap();
    for outer in 0..=1 {
        for limit in 0..=2 {
            for cups in 0..=3 {
                let source = original
                    .replace("[☕ = 0]", &format!("[☕ = {cups}]"))
                    .replace("0 < 1", &format!("0 < {outer}"))
                    .replace("n < 2", &format!("n < {limit}"));
                std::fs::write(&path, source).unwrap();
                let inner_iterations = if outer == 1 && cups > 0 {
                    (cups - 1).min(limit)
                } else {
                    0
                };
                let exhausted = outer == 1 && (cups == 0 || cups - 1 < limit);
                let expected_stdout: String = (0..inner_iterations)
                    .map(|value| format!("{value}\n"))
                    .collect();
                let run = with_input(&["run", name], "");
                let context = format!("outer={outer} limit={limit} cups={cups}");
                assert_eq!(
                    run.status.code(),
                    Some(if exhausted { 1 } else { 0 }),
                    "{context}"
                );
                assert_eq!(run.stdout, expected_stdout.as_bytes(), "{context}");
                let stderr = String::from_utf8(run.stderr.clone()).unwrap();
                if exhausted {
                    let offset = if cups == 0 { 21 } else { 44 };
                    assert!(
                        stderr.starts_with(&format!(
                            "{name}:4:{offset}: error: caffeine exhausted before while body\n"
                        )),
                        "{context}: {stderr}"
                    );
                } else {
                    assert!(stderr.is_empty(), "{context}: {stderr}");
                }
                let camera = with_input(&["run", name, "--spidercam"], "");
                assert_eq!(camera.status.code(), run.status.code(), "{context}");
                assert_eq!(camera.stdout, run.stdout, "{context}");
                let camera_stderr = String::from_utf8(camera.stderr).unwrap();
                let frames: Vec<_> = camera_stderr
                    .lines()
                    .filter(|line| {
                        line.starts_with("[SpiderCam step=")
                            && (line.contains(" before line=4 offset=21 ")
                                || line.contains(" before line=4 offset=44 "))
                    })
                    .collect();
                let mut expected_frames = vec![(21, cups)];
                if outer == 1 && cups > 0 {
                    for used in 0..=inner_iterations {
                        expected_frames.push((44, cups - 1 - used));
                    }
                }
                assert_eq!(frames.len(), expected_frames.len(), "{context}");
                for (frame, (offset, remaining)) in frames.iter().zip(expected_frames) {
                    assert!(
                        frame.contains(&format!(
                            "before line=4 offset={offset} caffeine={remaining}]"
                        )),
                        "{context}: {frame}"
                    );
                }
                assert!(camera_stderr.ends_with(&stderr), "{context}");
                assert_eq!(
                    camera_stderr.contains(" finished "),
                    !exhausted,
                    "{context}"
                );
                for (command, flags) in [
                    ("check", &[][..]),
                    ("check", &["--strict-unreachable"][..]),
                    ("run", &["--strict-unreachable"][..]),
                    ("run", &["--spidercam-step"][..]),
                ] {
                    let mut args = vec![command, name];
                    args.extend_from_slice(flags);
                    let result = with_input(&args, &"\n".repeat(20));
                    let check = command == "check";
                    assert_eq!(
                        result.status.code(),
                        Some(if !check && exhausted { 1 } else { 0 }),
                        "{context} {args:?}"
                    );
                    assert_eq!(
                        result.stdout,
                        if check {
                            b"".as_slice()
                        } else {
                            run.stdout.as_slice()
                        },
                        "{context} {args:?}"
                    );
                    let actual_stderr = String::from_utf8(result.stderr).unwrap();
                    if flags.contains(&"--spidercam-step") {
                        assert_eq!(
                            actual_stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                            camera_stderr,
                            "{context}"
                        );
                    } else if check {
                        assert!(actual_stderr.is_empty(), "{context}");
                    } else {
                        assert_eq!(actual_stderr, stderr, "{context}");
                    }
                }
            }
        }
    }
    std::fs::write(&path, original.replace("[☕ = 0]", "[☕ = 3]")).unwrap();
    for (input, message) in [
        ("\n\n\n\n\n", "SpiderCam interrupted: end of control input"),
        ("\n\n\n\n\nq\n", "SpiderCam interrupted by user"),
    ] {
        let output = with_input(&["run", name, "--spidercam-step"], input);
        assert_eq!(output.status.code(), Some(130));
        assert_eq!(output.stdout, b"0\n");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.ends_with(&format!("{name}: {message}\n")));
        assert!(!stderr.contains("caffeine exhausted"));
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn sequential_loops_share_caffeine_across_execution_modes() {
    let original = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/loops_shared.dso"),
    )
    .unwrap();
    assert_eq!(original.matches("[☕ = 0]").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-shared-caffeine-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("loops.dso");
    let name = path.to_str().unwrap();
    for cups in 0..=5 {
        std::fs::write(
            &path,
            original.replace("[☕ = 0]", &format!("[☕ = {cups}]")),
        )
        .unwrap();
        let expected_stdout = match cups {
            0 => "",
            1 => "0\n",
            2 => "0\n1\n99\n",
            3 => "0\n1\n99\n0\n",
            _ => "0\n1\n99\n0\n1\n",
        };
        let run = with_input(&["run", name], "");
        assert_eq!(run.status.code(), Some(if cups < 4 { 1 } else { 0 }));
        assert_eq!(run.stdout, expected_stdout.as_bytes());
        let stderr = String::from_utf8(run.stderr.clone()).unwrap();
        if cups < 4 {
            let (line, offset) = if cups < 2 { (4, 25) } else { (11, 37) };
            assert!(
                stderr.starts_with(&format!(
                    "{name}:{line}:{offset}: error: caffeine exhausted before while body\n"
                )),
                "{stderr}"
            );
        } else {
            assert!(stderr.is_empty());
        }
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), run.status.code());
        assert_eq!(camera.stdout, run.stdout);
        let camera_stderr = String::from_utf8(camera.stderr).unwrap();
        let while_frames: Vec<_> = camera_stderr
            .lines()
            .filter(|line| {
                line.starts_with("[SpiderCam step=")
                    && (line.contains(" before line=4 offset=25 ")
                        || line.contains(" before line=11 offset=37 "))
            })
            .map(str::to_string)
            .collect();
        let mut expected = Vec::new();
        for used in 0..=cups.min(2) {
            expected.push((4, 25, cups - used));
        }
        if cups >= 2 {
            for used in 0..=(cups - 2).min(2) {
                expected.push((11, 37, cups - 2 - used));
            }
        }
        assert_eq!(while_frames.len(), expected.len(), "cups={cups}");
        for (frame, (line, offset, remaining)) in while_frames.iter().zip(expected) {
            assert!(
                frame.contains(&format!(
                    "before line={line} offset={offset} caffeine={remaining}]"
                )),
                "cups={cups}: {frame}"
            );
        }
        assert!(camera_stderr.ends_with(&stderr));
        assert_eq!(camera_stderr.contains(" finished "), cups >= 4);
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let mut args = vec![command, name];
            args.extend_from_slice(flags);
            let output = with_input(&args, &"\n".repeat(40));
            let check = command == "check";
            assert_eq!(
                output.status.code(),
                Some(if !check && cups < 4 { 1 } else { 0 }),
                "cups={cups} {args:?}"
            );
            assert_eq!(
                output.stdout,
                if check {
                    b"".as_slice()
                } else {
                    expected_stdout.as_bytes()
                }
            );
            let actual_stderr = String::from_utf8(output.stderr).unwrap();
            if flags.contains(&"--spidercam-step") {
                assert_eq!(
                    actual_stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    camera_stderr
                );
            } else if check {
                assert!(actual_stderr.is_empty());
            } else {
                assert_eq!(actual_stderr, stderr);
            }
        }
    }
    std::fs::write(&path, original.replace("[☕ = 0]", "[☕ = 3]")).unwrap();
    for (input, message) in [
        (
            "\n\n\n\n\n\n\n\n\n\n\n",
            "SpiderCam interrupted: end of control input",
        ),
        ("\n\n\n\n\n\n\n\n\n\n\nq\n", "SpiderCam interrupted by user"),
    ] {
        let output = with_input(&["run", name, "--spidercam-step"], input);
        assert_eq!(output.status.code(), Some(130));
        assert_eq!(output.stdout, b"0\n1\n99\n");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.contains("before line=11 offset=37 caffeine=1]"));
        assert!(stderr.ends_with(&format!("{name}: {message}\n")));
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn maximum_caffeine_runs_exactly_ten_thousand_iterations() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-maximum-caffeine-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("loop.dso");
    let name = path.to_str().unwrap();
    for limit in [9_999, 10_000, 10_001] {
        std::fs::write(&path, common::maximum_caffeine_loop_source(limit)).unwrap();
        let expected: String = (0..limit.min(10_000))
            .map(|value| format!("{value}\n"))
            .collect();
        let error = if limit > 10_000 {
            format!(
                "{name}:4:25: error: caffeine exhausted before while body\n  location: line 4, column 25 (code-point offset, not display cells)\n  4 | [start]→[web count = 0]→>>[<<while (count < {limit})]─[true]→[chirp(count)]→[count = count + 1]┘\n  hint: Remaining caffeine: 0; this condition is true, but its body has not been entered. Review the loop condition and updates, or increase the initial [☕ = integer] within 0..10000 if more iterations are intended. All loops share the same supply.\n"
            )
        } else {
            String::new()
        };
        for (command, strict) in [
            ("check", false),
            ("check", true),
            ("run", false),
            ("run", true),
        ] {
            let mut args = vec![command, name];
            if strict {
                args.push("--strict-unreachable");
            }
            let output = with_input(&args, "");
            let running = command == "run";
            assert_eq!(
                output.status.code(),
                Some(if running && limit > 10_000 { 1 } else { 0 }),
                "limit={limit} {args:?}"
            );
            assert_eq!(
                output.stdout,
                if running { expected.as_bytes() } else { b"" },
                "limit={limit} {args:?}"
            );
            assert_eq!(
                output.stderr,
                if running { error.as_bytes() } else { b"" },
                "limit={limit} {args:?}"
            );
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn maximum_caffeine_spidercam_shows_final_condition_and_interruption() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-maximum-camera-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("loop.dso");
    let control = directory.join("control.txt");
    std::fs::write(&control, format!("{}q\n", "\n".repeat(30_002))).unwrap();
    let expected_stdout: String = (0..10_000).map(|value| format!("{value}\n")).collect();
    for limit in [10_000, 10_001] {
        std::fs::write(&path, common::maximum_caffeine_loop_source(limit)).unwrap();
        let auto = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(&path)
            .arg("--spidercam")
            .output()
            .unwrap();
        assert_eq!(
            auto.status.code(),
            Some(if limit == 10_000 { 0 } else { 1 })
        );
        assert_eq!(auto.stdout, expected_stdout.as_bytes());
        let stderr = String::from_utf8(auto.stderr).unwrap();
        assert_eq!(
            stderr.matches("[SpiderCam step=").count(),
            if limit == 10_000 { 30_004 } else { 30_003 }
        );
        assert!(stderr.contains("[SpiderCam step=30003 before line=4 offset=25 caffeine=0]"));
        assert!(stderr.contains("variables: {count=10000}"));
        if limit == 10_000 {
            assert!(stderr.contains("[SpiderCam step=30004 finished"));
        } else {
            assert!(stderr.contains("error: caffeine exhausted before while body"));
            assert!(!stderr.contains(" finished "));
        }

        let step = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(&path)
            .arg("--spidercam-step")
            .stdin(std::fs::File::open(&control).unwrap())
            .output()
            .unwrap();
        assert_eq!(step.status.code(), Some(130));
        assert_eq!(step.stdout, expected_stdout.as_bytes());
        let stderr = String::from_utf8(step.stderr).unwrap();
        assert_eq!(stderr.matches("[SpiderCam step=").count(), 30_003);
        assert!(stderr.contains("[SpiderCam step=30003 before line=4 offset=25 caffeine=0]"));
        assert!(stderr.ends_with(&format!(
            "{}: SpiderCam interrupted by user\n",
            path.display()
        )));
        assert!(!stderr.contains("error: caffeine exhausted"));
    }
    std::fs::remove_file(control).unwrap();
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn zero_loop_fixture_preserves_caffeine_boundaries_in_all_modes() {
    let original = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/loop_zero.dso"),
    )
    .unwrap();
    assert_eq!(original.matches("[☕ = 0]").count(), 1);
    assert_eq!(original.matches("count < 0").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-loop-boundaries-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("loop.dso");
    let name = path.to_str().unwrap();
    for cups in 0..=3 {
        for limit in 0..=3 {
            let source = original
                .replace("[☕ = 0]", &format!("[☕ = {cups}]"))
                .replace("count < 0", &format!("count < {limit}"));
            std::fs::write(&path, source).unwrap();
            let run = with_input(&["run", name], "");
            let iterations = cups.min(limit);
            let expected_stdout: String =
                (0..iterations).map(|value| format!("{value}\n")).collect();
            let exhausted = cups < limit;
            assert_eq!(run.status.code(), Some(if exhausted { 1 } else { 0 }));
            assert_eq!(run.stdout, expected_stdout.as_bytes());
            let expected_error = if exhausted {
                format!(
                    "{name}:4:25: error: caffeine exhausted before while body\n  location: line 4, column 25 (code-point offset, not display cells)\n  4 | [start]→[web count = 0]→>>[<<while (count < {limit})]─[true]→[chirp(count)]→[count = count + 1]┘\n  hint: Remaining caffeine: 0; this condition is true, but its body has not been entered. Review the loop condition and updates, or increase the initial [☕ = integer] within 0..10000 if more iterations are intended. All loops share the same supply.\n"
                )
            } else {
                String::new()
            };
            assert_eq!(run.stderr, expected_error.as_bytes());
            let camera = with_input(&["run", name, "--spidercam"], "");
            assert_eq!(camera.status.code(), run.status.code());
            assert_eq!(camera.stdout, run.stdout);
            let camera_stderr = String::from_utf8(camera.stderr).unwrap();
            assert!(camera_stderr.ends_with(&expected_error));
            let frames = 3 + iterations * 3 + usize::from(!exhausted);
            assert_eq!(
                camera_stderr.matches("[SpiderCam step=").count(),
                frames as usize
            );
            assert!(camera_stderr.contains(&format!("caffeine={}]", cups - iterations)));
            if exhausted {
                assert!(!camera_stderr.contains(" finished "));
            } else {
                assert!(camera_stderr.contains(" finished "));
            }
            for (command, flags) in [
                ("check", &[][..]),
                ("check", &["--strict-unreachable"][..]),
                ("run", &["--strict-unreachable"][..]),
                ("run", &["--spidercam-step"][..]),
            ] {
                let mut args = vec![command, name];
                args.extend_from_slice(flags);
                let output = with_input(&args, &"\n".repeat(20));
                let is_check = command == "check";
                assert_eq!(
                    output.status.code(),
                    Some(if !is_check && exhausted { 1 } else { 0 }),
                    "cups={cups} limit={limit} {args:?}"
                );
                assert_eq!(
                    output.stdout,
                    if is_check {
                        b"".as_slice()
                    } else {
                        run.stdout.as_slice()
                    }
                );
                let stderr = String::from_utf8(output.stderr).unwrap();
                if flags.contains(&"--spidercam-step") {
                    let prompt = "[SpiderCam] Enter: next box; q: stop\n";
                    assert_eq!(
                        stderr.matches(prompt).count(),
                        frames as usize - usize::from(!exhausted)
                    );
                    assert_eq!(stderr.replace(prompt, ""), camera_stderr);
                } else if is_check {
                    assert!(stderr.is_empty());
                } else {
                    assert_eq!(stderr, expected_error);
                }
            }
        }
    }
    for cups in 0..=1 {
        let source = original
            .replace("[☕ = 0]", &format!("[☕ = {cups}]"))
            .replace("count < 0", "count < x");
        std::fs::write(&path, source).unwrap();
        for flags in [
            &[][..],
            &["--strict-unreachable"][..],
            &["--spidercam"][..],
            &["--spidercam-step"][..],
        ] {
            let mut args = vec!["run", name];
            args.extend_from_slice(flags);
            let output = with_input(&args, "\n\n\n");
            assert_eq!(output.status.code(), Some(1), "cups={cups} {flags:?}");
            assert!(output.stdout.is_empty());
            let stderr = String::from_utf8(output.stderr).unwrap();
            assert!(stderr.contains("error: undefined variable: x"), "{stderr}");
            assert!(!stderr.contains("caffeine exhausted"), "{stderr}");
        }
    }
    let source = original
        .replace("[☕ = 0]", "[☕ = 1]")
        .replace("count < 0", "count < 2");
    std::fs::write(&path, source).unwrap();
    for (input, message) in [
        ("\n\n\n\n", "SpiderCam interrupted: end of control input"),
        ("\n\n\n\nq\n", "SpiderCam interrupted by user"),
    ] {
        let output = with_input(&["run", name, "--spidercam-step"], input);
        assert_eq!(output.status.code(), Some(130));
        assert_eq!(output.stdout, b"0\n");
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.ends_with(&format!("{name}: {message}\n")));
        assert!(!stderr.contains("caffeine exhausted"), "{stderr}");
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn loops_and_cafe_respect_caffeine() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (path, code, stdout, message) in [
        (fixture("loop.dso"), 0, "0\n1\n2\n", ""),
        (
            fixture("cafe.dso"),
            0,
            "300\n600\n900\n目標達成！閉店します\n",
            "",
        ),
        (
            base.join("loop_exhausted.dso"),
            1,
            "0\n1\n",
            "caffeine exhausted",
        ),
        (base.join("loop_zero.dso"), 0, "", ""),
        (
            base.join("loop_unpaid_cycle.dso"),
            2,
            "",
            "non-caffeine-consuming cycle",
        ),
    ] {
        for command in ["check", "run"] {
            let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(command)
                .arg(&path)
                .output()
                .unwrap();
            let expected_code = if command == "check" && code == 1 {
                0
            } else {
                code
            };
            assert_eq!(
                output.status.code(),
                Some(expected_code),
                "{path:?} {command}"
            );
            assert_eq!(
                output.stdout,
                if command == "run" {
                    stdout.as_bytes()
                } else {
                    b""
                },
                "{path:?} {command}"
            );
            if expected_code == 0 {
                assert!(output.stderr.is_empty(), "{path:?} {command}");
            } else {
                assert!(
                    String::from_utf8_lossy(&output.stderr).contains(message),
                    "{path:?} {command}"
                );
            }
        }
    }
}

#[test]
fn multiple_chirps_run_in_order() {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/multiple_chirps.dso");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(path)
        .output()
        .unwrap();
    assert!(output.status.success());
    assert_eq!(output.stdout, "first\n→[end]\n\nlast\n".as_bytes());
    assert!(output.stderr.is_empty());
}

#[test]
fn multiple_vertical_chirps_run_in_order() {
    let path =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/multiple_vertical.dso");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(path)
        .output()
        .unwrap();
    assert!(output.status.success());
    assert_eq!(output.stdout, "first\n↓[end]\n\nlast\n".as_bytes());
    assert!(output.stderr.is_empty());
}

#[test]
fn mixed_horizontal_and_vertical_path_runs() {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/mixed_path.dso");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(path)
        .output()
        .unwrap();
    assert!(output.status.success());
    assert_eq!(output.stdout, b"42\nok\n");
    assert!(output.stderr.is_empty());
}

#[test]
fn mixed_path_preserves_compile_and_runtime_error_behavior() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, code, stdout, message) in [
        ("mixed_invalid.dso", 2, "", r"unsupported escape: \q"),
        ("mixed_missing.dso", 1, "before\n", "undefined variable"),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(base.join(name))
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(code), "{name}");
        assert_eq!(output.stdout, stdout.as_bytes(), "{name}");
        assert!(
            String::from_utf8_lossy(&output.stderr).contains(message),
            "{name}"
        );
    }
}

#[test]
fn variable_assignments_and_reads() {
    let vertical =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/vertical_variables.dso");
    for (path, expected) in [(fixture("straight.dso"), "0\n"), (vertical, "42\n9\n")] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(path)
            .output()
            .unwrap();
        assert!(output.status.success());
        assert_eq!(output.stdout, expected.as_bytes());
        assert!(output.stderr.is_empty());
    }
}

#[test]
fn variable_copies_and_literals() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, expected) in [
        (
            "copy_values.dso",
            "42\n42\n0\n1234567890123456789012345678901234\n",
        ),
        ("copy_vertical.dso", "42\n7\n"),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(base.join(name))
            .output()
            .unwrap();
        assert!(output.status.success(), "{name}");
        assert_eq!(output.stdout, expected.as_bytes(), "{name}");
        assert!(output.stderr.is_empty(), "{name}");
    }
}

#[test]
fn rounded_loop_updates_control_caffeine_and_termination() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-rounded-loop-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("rounded_loop.dso");
    let name = path.to_str().unwrap();
    let first = "9".repeat(34);
    let base = format!("1{}", "0".repeat(34));
    let limit = format!("1{}10", "0".repeat(32));
    for (increment, required_iterations) in [
        (1, None),
        (5, None),
        (6, Some(2)),
        (10, Some(1)),
        (11, Some(1)),
    ] {
        for cups in 0..=4 {
            let context = format!("increment={increment} cups={cups}");
            let (source, offset) = common::rounded_loop_source(cups, increment);
            std::fs::write(&path, source).unwrap();
            let iterations = required_iterations.map_or(cups, |required| cups.min(required));
            let exhausted = required_iterations.is_none_or(|required| cups < required);
            let expected_stdout: String = (0..iterations)
                .map(|index| format!("{}\n", if index == 0 { &first } else { &base }))
                .collect();
            let run = with_input(&["run", name], "");
            assert_eq!(
                run.status.code(),
                Some(if exhausted { 1 } else { 0 }),
                "{context}"
            );
            assert_eq!(run.stdout, expected_stdout.as_bytes(), "{context}");
            let stderr = String::from_utf8(run.stderr.clone()).unwrap();
            if exhausted {
                assert!(
                    stderr.starts_with(&format!(
                        "{name}:4:{offset}: error: caffeine exhausted before while body\n"
                    )),
                    "{context}: {stderr}"
                );
            } else {
                assert!(stderr.is_empty(), "{context}: {stderr}");
            }
            let camera = with_input(&["run", name, "--spidercam"], "");
            assert_eq!(camera.status.code(), run.status.code(), "{context}");
            assert_eq!(camera.stdout, run.stdout, "{context}");
            let camera_stderr = String::from_utf8(camera.stderr).unwrap();
            let mut lines = camera_stderr.lines();
            let mut frames = Vec::new();
            while let Some(line) = lines.next() {
                if line.starts_with("[SpiderCam step=")
                    && line.contains(&format!(" before line=4 offset={offset} "))
                {
                    frames.push((line, lines.next().expect("missing variables line")));
                }
            }
            assert_eq!(frames.len(), iterations as usize + 1, "{context}");
            for (index, (header, variables)) in frames.iter().enumerate() {
                let count = if index == 0 {
                    &first
                } else if !exhausted && index == iterations as usize {
                    &limit
                } else {
                    &base
                };
                assert!(
                    header.contains(&format!("caffeine={}]", cups - index as u32)),
                    "{context}: {header}"
                );
                assert_eq!(
                    *variables,
                    format!("variables: {{count={count}, limit={limit}}}"),
                    "{context}"
                );
            }
            assert!(camera_stderr.ends_with(&stderr), "{context}");
            assert_eq!(
                camera_stderr.contains(" finished "),
                !exhausted,
                "{context}"
            );
            for (command, flags) in [
                ("check", &[][..]),
                ("check", &["--strict-unreachable"][..]),
                ("run", &["--strict-unreachable"][..]),
                ("run", &["--spidercam-step"][..]),
            ] {
                let mut args = vec![command, name];
                args.extend_from_slice(flags);
                let result = with_input(&args, &"\n".repeat(30));
                let check = command == "check";
                assert_eq!(
                    result.status.code(),
                    Some(if !check && exhausted { 1 } else { 0 }),
                    "{context}: {args:?}"
                );
                assert_eq!(
                    result.stdout,
                    if check {
                        b"".as_slice()
                    } else {
                        expected_stdout.as_bytes()
                    },
                    "{context}: {args:?}"
                );
                let actual_stderr = String::from_utf8(result.stderr).unwrap();
                if flags.contains(&"--spidercam-step") {
                    assert_eq!(
                        actual_stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                        camera_stderr,
                        "{context}"
                    );
                } else if check {
                    assert!(actual_stderr.is_empty(), "{context}");
                } else {
                    assert_eq!(actual_stderr, stderr, "{context}");
                }
            }
        }
    }
    std::fs::write(&path, common::rounded_loop_source(3, 5).0).unwrap();
    for (input, message) in [
        (
            "\n".repeat(5),
            "SpiderCam interrupted: end of control input",
        ),
        (
            format!("{}q\n", "\n".repeat(5)),
            "SpiderCam interrupted by user",
        ),
    ] {
        let output = with_input(&["run", name, "--spidercam-step"], &input);
        assert_eq!(output.status.code(), Some(130));
        assert_eq!(output.stdout, format!("{first}\n").as_bytes());
        let stderr = String::from_utf8(output.stderr).unwrap();
        assert!(stderr.ends_with(&format!("{name}: {message}\n")));
        assert!(!stderr.contains("caffeine exhausted"));
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn large_computed_integers_compare_exactly_after_rounding() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-large-comparison-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("comparison.dso");
    let name = path.to_str().unwrap();
    let iterations = 7143;
    std::fs::write(
        &path,
        common::large_integer_comparison_source(iterations, true, "n < b"),
    )
    .unwrap();
    let result = with_input(&["run", name], "");
    assert_eq!(
        result.status.code(),
        Some(0),
        "iterations={iterations}: {}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert_eq!(result.stdout, b"true\n");
    assert!(result.stderr.is_empty());
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn rounding_across_digit_boundary_drives_branch_selection() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-carry-rounding-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("carry.dso");
    let name = path.to_str().unwrap();
    for &(increment, suffix) in common::CARRY_ROUNDING_CASES {
        std::fs::write(&path, common::carry_rounding_source(increment)).unwrap();
        let (after, expected) = common::carry_rounding_expected(increment, suffix);
        for args in [
            &["check", name][..],
            &["check", name, "--strict-unreachable"][..],
            &["run", name][..],
            &["run", name, "--strict-unreachable"][..],
            &["run", name, "--spidercam"][..],
            &["run", name, "--spidercam-step"][..],
        ] {
            let result = with_input(args, &"\n".repeat(20));
            assert_eq!(result.status.code(), Some(0), "{increment}: {args:?}");
            assert_eq!(
                result.stdout,
                if args[0] == "run" {
                    expected.as_bytes()
                } else {
                    b""
                },
                "{increment}: {args:?}"
            );
            let stderr = String::from_utf8(result.stderr).unwrap();
            if args.contains(&"--spidercam") || args.contains(&"--spidercam-step") {
                assert!(
                    stderr.contains(&format!("variables: {{a={after}, b={}}}", "9".repeat(34))),
                    "{increment}"
                );
                assert!(stderr.contains(" finished "), "{increment}");
            } else {
                assert!(stderr.is_empty(), "{increment}: {stderr}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn rounding_at_36_digits_drives_branch_selection() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-large-rounding-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("rounded.dso");
    let name = path.to_str().unwrap();
    for &(initial, increment, rounded) in common::LARGE_ROUNDING_CASES {
        let context = format!("initial={initial} increment={increment}");
        std::fs::write(&path, common::large_rounding_source(initial, increment)).unwrap();
        let before = format!("16{}{:03}", "0".repeat(31), initial);
        let after = format!("16{}{:03}", "0".repeat(31), rounded);
        let expected = format!(
            "{before}\n{after}\n{}\n",
            if rounded > initial { 1 } else { 2 }
        );
        let run = with_input(&["run", name], "");
        assert_eq!(run.status.code(), Some(0), "{context}");
        assert_eq!(run.stdout, expected.as_bytes(), "{context}");
        assert!(run.stderr.is_empty(), "{context}");
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), Some(0), "{context}");
        assert_eq!(camera.stdout, run.stdout, "{context}");
        let camera_stderr = String::from_utf8(camera.stderr).unwrap();
        assert!(
            camera_stderr.contains(&format!("variables: {{a={after}, b={before}}}")),
            "{context}"
        );
        assert!(camera_stderr.contains(" finished "), "{context}");
        for (command, flags) in [
            ("check", &[][..]),
            ("check", &["--strict-unreachable"][..]),
            ("run", &["--strict-unreachable"][..]),
            ("run", &["--spidercam-step"][..]),
        ] {
            let mut args = vec![command, name];
            args.extend_from_slice(flags);
            let output = with_input(&args, &"\n".repeat(30));
            assert_eq!(output.status.code(), Some(0), "{context} {args:?}");
            assert_eq!(
                output.stdout,
                if command == "check" {
                    b"".as_slice()
                } else {
                    expected.as_bytes()
                },
                "{context} {args:?}"
            );
            let stderr = String::from_utf8(output.stderr).unwrap();
            if flags.contains(&"--spidercam-step") {
                assert_eq!(
                    stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    camera_stderr,
                    "{context}"
                );
            } else {
                assert!(stderr.is_empty(), "{context}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn rounded_large_values_are_copied_and_compared_in_branches() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-rounded-branch-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("rounded.dso");
    let prefix = concat!(
        "[start]→[web a = 9999999999999999999999999999999999]",
        "→[a = a + 1]→[a = a + 5]→[a = a + 15]",
        "→[web b = a]→[a = a + 5]→[a = a + 6]→[chirp(b)]→[chirp(a)]→"
    );
    let pad = " ".repeat(prefix.chars().count());
    for (condition, selected) in [
        ("b < a", 1),
        ("b <= a", 1),
        ("b > a", 2),
        ("b >= a", 2),
        ("b == a", 2),
        ("b != a", 1),
        ("a > b", 1),
        ("b == b", 1),
    ] {
        let source = format!(
            "[☕ = 0]\n{prefix}[if ({condition})]─[true]→[chirp(1)]→[end]\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[chirp(2)]→[end]\n"
        );
        std::fs::write(&path, source).unwrap();
        let expected = format!(
            "10000000000000000000000000000000020\n10000000000000000000000000000000030\n{selected}\n"
        );
        for (command, flag, input) in [
            ("check", None, ""),
            ("check", Some("--strict-unreachable"), ""),
            ("run", None, ""),
            ("run", Some("--strict-unreachable"), ""),
            ("run", Some("--spidercam"), ""),
            ("run", Some("--spidercam-step"), "\n\n\n\n\n\n\n\n\n\n\n\n"),
        ] {
            let mut args = vec![command, path.to_str().unwrap()];
            if let Some(flag) = flag {
                args.push(flag);
            }
            let output = with_input(&args, input);
            let context = format!("{condition}, {command}, {flag:?}");
            assert_eq!(output.status.code(), Some(0), "{context}");
            assert_eq!(
                output.stdout,
                if command == "run" {
                    expected.as_bytes()
                } else {
                    b""
                },
                "{context}"
            );
            let stderr = String::from_utf8(output.stderr).unwrap();
            if matches!(flag, Some("--spidercam" | "--spidercam-step")) {
                assert!(
                    stderr.contains(
                        "variables: {a=10000000000000000000000000000000030, b=10000000000000000000000000000000020}"
                    ),
                    "{context}: {stderr}"
                );
                assert!(stderr.contains(" finished line="), "{context}");
            } else {
                assert!(stderr.is_empty(), "{context}: {stderr}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn addition_runs_and_rounds_half_even() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, expected) in [
        (
            "addition.dso",
            "10000000000000000000000000000000000\n10000000000000000000000000000000000\n10000000000000000000000000000000010\n10000000000000000000000000000000020\n10000000000000000000000000000000020\n10\n",
        ),
        ("addition_vertical.dso", "42\n"),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(base.join(name))
            .output()
            .unwrap();
        assert!(output.status.success(), "{name}");
        assert_eq!(output.stdout, expected.as_bytes(), "{name}");
        assert!(output.stderr.is_empty(), "{name}");
    }
}

#[test]
fn horizontal_wires_connect_and_gaps_are_compile_errors() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, code, stdout) in [
        ("horizontal_wires.dso", 0, "42\n線 →\n"),
        ("broken_horizontal_wire.dso", 2, ""),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(base.join(name))
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(code), "{name}");
        assert_eq!(output.stdout, stdout.as_bytes(), "{name}");
        if code != 0 {
            assert!(String::from_utf8_lossy(&output.stderr).contains("gap between wire and arrow"));
        } else {
            assert!(output.stderr.is_empty());
        }
    }
}

#[test]
fn vertical_wires_connect_and_gaps_are_compile_errors() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, code, stdout) in [
        ("vertical_wires.dso", 0, "42\n線 │\n"),
        ("vertical_offsets.dso", 0, "42\n線\n"),
        ("broken_vertical_wire.dso", 2, ""),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(base.join(name))
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(code), "{name}");
        assert_eq!(output.stdout, stdout.as_bytes(), "{name}");
        if code != 0 {
            assert!(
                String::from_utf8_lossy(&output.stderr)
                    .contains("broken path; expected a wire or source box")
            );
        } else {
            assert!(output.stderr.is_empty());
        }
    }
}

#[test]
fn repeated_addition_rounds_three_discarded_digits_half_even() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-three-digit-rounding-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("rounding.dso");
    let name = path.to_str().unwrap();
    let base = common::three_digit_rounding_value(0);
    for &(increment, first, second) in common::THREE_DIGIT_ROUNDING_CASES {
        std::fs::write(&path, common::three_digit_rounding_source(increment)).unwrap();
        let first = common::three_digit_rounding_value(first);
        let second = common::three_digit_rounding_value(second);
        let expected = format!("{first}\n{second}\n{base}\n");
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), Some(0), "increment={increment}");
        assert_eq!(camera.stdout, expected.as_bytes(), "increment={increment}");
        let stderr = String::from_utf8(camera.stderr).unwrap();
        assert!(stderr.contains(&format!("variables: {{a={first}, b={base}}}")));
        assert!(stderr.contains(&format!("variables: {{a={second}, b={base}}}")));
        assert!(stderr.contains(" finished "));
        for (command, flag) in [
            ("check", None),
            ("check", Some("--strict-unreachable")),
            ("run", None),
            ("run", Some("--strict-unreachable")),
            ("run", Some("--spidercam-step")),
        ] {
            let mut args = vec![command, name];
            if let Some(flag) = flag {
                args.push(flag);
            }
            let result = with_input(&args, &"\n".repeat(20));
            let context = format!("increment={increment} {args:?}");
            assert_eq!(result.status.code(), Some(0), "{context}");
            assert_eq!(
                result.stdout,
                if command == "run" {
                    expected.as_bytes()
                } else {
                    b""
                },
                "{context}"
            );
            let actual_stderr = String::from_utf8(result.stderr).unwrap();
            if flag == Some("--spidercam-step") {
                assert_eq!(
                    actual_stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    stderr,
                    "{context}"
                );
            } else {
                assert!(actual_stderr.is_empty(), "{context}: {actual_stderr}");
            }
        }
        let interrupted = with_input(
            &["run", name, "--spidercam-step"],
            &format!("{}q\n", "\n".repeat(13)),
        );
        assert_eq!(
            interrupted.status.code(),
            Some(130),
            "increment={increment}"
        );
        assert_eq!(interrupted.stdout, format!("{first}\n").as_bytes());
        let interrupted_stderr = String::from_utf8(interrupted.stderr).unwrap();
        assert!(interrupted_stderr.contains("[SpiderCam step=14 before"));
        assert!(interrupted_stderr.contains(&format!("variables: {{a={first}, b={base}}}")));
        assert!(interrupted_stderr.ends_with(&format!("{name}: SpiderCam interrupted by user\n")));
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn copied_variables_remain_independent_across_loop_iterations() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-copy-loop-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("copy-loop.dso");
    let name = path.to_str().unwrap();
    for cups in 0..=3 {
        std::fs::write(&path, common::copy_loop_source(cups)).unwrap();
        let expected = match cups {
            0 => "",
            1 => "1\n10\n0\n",
            _ => "1\n10\n0\n2\n11\n0\n",
        };
        let exhausted = cups < 2;
        let camera = with_input(&["run", name, "--spidercam"], "");
        assert_eq!(camera.status.code(), Some(if exhausted { 1 } else { 0 }));
        assert_eq!(camera.stdout, expected.as_bytes());
        let camera_stderr = String::from_utf8(camera.stderr).unwrap();
        assert_eq!(
            camera_stderr.matches("[SpiderCam step=").count(),
            4 + cups.min(2) as usize * 7 + usize::from(!exhausted)
        );
        if cups >= 1 {
            assert!(camera_stderr.contains("variables: {count=1, old=0, snap=10}"));
        }
        if cups >= 2 {
            assert!(camera_stderr.contains("variables: {count=2, old=0, snap=11}"));
        }
        if exhausted {
            assert!(camera_stderr.contains("error: caffeine exhausted before while body"));
            assert!(!camera_stderr.contains(" finished "));
        } else {
            assert!(camera_stderr.contains(" finished "));
        }
        for (command, flag) in [
            ("check", None),
            ("check", Some("--strict-unreachable")),
            ("run", None),
            ("run", Some("--strict-unreachable")),
            ("run", Some("--spidercam-step")),
        ] {
            let mut args = vec![command, name];
            if let Some(flag) = flag {
                args.push(flag);
            }
            let result = with_input(&args, &"\n".repeat(25));
            let running = command == "run";
            let context = format!("cups={cups} {args:?}");
            assert_eq!(
                result.status.code(),
                Some(if running && exhausted { 1 } else { 0 }),
                "{context}"
            );
            assert_eq!(
                result.stdout,
                if running { expected.as_bytes() } else { b"" },
                "{context}"
            );
            let stderr = String::from_utf8(result.stderr).unwrap();
            if flag == Some("--spidercam-step") {
                assert_eq!(
                    stderr.replace("[SpiderCam] Enter: next box; q: stop\n", ""),
                    camera_stderr,
                    "{context}"
                );
            } else if running && exhausted {
                assert!(
                    stderr.contains("error: caffeine exhausted before while body"),
                    "{context}"
                );
            } else {
                assert!(stderr.is_empty(), "{context}: {stderr}");
            }
        }
        if cups >= 1 {
            let stopped = with_input(
                &["run", name, "--spidercam-step"],
                "\n\n\n\n\n\n\n\n\n\nq\n",
            );
            assert_eq!(stopped.status.code(), Some(130));
            assert_eq!(stopped.stdout, b"1\n10\n0\n");
            let stderr = String::from_utf8(stopped.stderr).unwrap();
            assert!(stderr.contains("[SpiderCam step=11 before"));
            assert!(stderr.contains("variables: {count=1, old=0, snap=10}"));
            assert!(stderr.ends_with(&format!("{name}: SpiderCam interrupted by user\n")));
            assert!(!stderr.contains("caffeine exhausted"));
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn malformed_numeric_literals_are_rejected_before_execution() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-invalid-numeric-literals-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("numeric.dso");
    let name = path.to_str().unwrap();
    for &literal in common::INVALID_NUMERIC_LITERALS {
        for &position in common::INTEGER_POSITIONS {
            let (source, _) = common::integer_case_source(position, literal);
            let (line_index, line) = source
                .lines()
                .enumerate()
                .find(|(_, line)| line.contains(literal))
                .unwrap();
            let literal_index = line.find(literal).unwrap();
            let box_index = line[..literal_index].rfind('[').unwrap();
            let column = line[..box_index].chars().count() + 1;
            let row = line_index + 1;
            std::fs::write(&path, &source).unwrap();
            for (command, flag) in [
                ("check", None),
                ("check", Some("--strict-unreachable")),
                ("run", None),
                ("run", Some("--strict-unreachable")),
                ("run", Some("--spidercam")),
                ("run", Some("--spidercam-step")),
            ] {
                let mut args = vec![command, name];
                if let Some(flag) = flag {
                    args.push(flag);
                }
                let output = with_input(&args, "\n\n\n\n\n\n\n\n");
                let context = format!("{literal:?} {position} {args:?}");
                assert_eq!(output.status.code(), Some(2), "{context}");
                assert!(output.stdout.is_empty(), "{context}");
                let stderr = String::from_utf8(output.stderr).unwrap();
                let message = if position.starts_with("if_") {
                    "error: unsupported if condition"
                } else if position.starts_with("while_") {
                    "error: unsupported while condition"
                } else {
                    "error: unsupported or invalid box"
                };
                assert!(stderr.contains(message), "{context}: {stderr}");
                assert!(
                    stderr.contains(&format!("{name}:{row}:{column}: error:")),
                    "{context}: {stderr}"
                );
                let marked = format!("{}>>[<<{}", &line[..box_index], &line[box_index + 1..]);
                assert!(
                    stderr.contains(&format!("{row} | {marked}\n")),
                    "{context}: {stderr}"
                );
                assert!(!stderr.contains("[SpiderCam step="), "{context}");
                assert!(!stderr.contains("Enter: next box"), "{context}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn integer_literal_significant_digit_boundaries_in_all_positions() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-integer-boundaries-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("integer.dso");
    let name = path.to_str().unwrap();
    for (literal, valid) in common::integer_boundary_literals() {
        for &position in common::INTEGER_POSITIONS {
            let (source, expected) = common::integer_case_source(position, &literal);
            std::fs::write(&path, source).unwrap();
            for (command, flag, input) in [
                ("check", None, ""),
                ("check", Some("--strict-unreachable"), ""),
                ("run", None, ""),
                ("run", Some("--strict-unreachable"), ""),
                ("run", Some("--spidercam"), ""),
                ("run", Some("--spidercam-step"), "\n\n\n\n\n\n\n\n"),
            ] {
                let mut args = vec![command, name];
                if let Some(flag) = flag {
                    args.push(flag);
                }
                let output = with_input(&args, input);
                let context = format!("{position}, {literal}, {args:?}");
                assert_eq!(
                    output.status.code(),
                    Some(if valid { 0 } else { 2 }),
                    "{context}"
                );
                assert_eq!(
                    output.stdout,
                    if valid && command == "run" {
                        expected.as_bytes()
                    } else {
                        b""
                    },
                    "{context}"
                );
                let stderr = String::from_utf8(output.stderr).unwrap();
                if !valid {
                    assert!(
                        stderr.contains("error: integer literal exceeds 34 significant digits"),
                        "{context}: {stderr}"
                    );
                    assert!(!stderr.contains("[SpiderCam step="), "{context}");
                } else if flag.is_none() || flag == Some("--strict-unreachable") {
                    assert!(stderr.is_empty(), "{context}: {stderr}");
                } else {
                    assert!(stderr.contains(" finished "), "{context}: {stderr}");
                }
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn conditional_operand_order_and_zero_caffeine() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-condition-operands-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("condition.dso");
    let name = path.to_str().unwrap();
    for is_while in [false, true] {
        for &(condition, missing, is_true) in common::CONDITION_CASES {
            std::fs::write(&path, common::condition_case_source(is_while, condition)).unwrap();
            let error = missing.is_some() || (is_while && is_true);
            let expected = if missing.is_some() || is_while {
                "7\n"
            } else if is_true {
                "7\n1\n"
            } else {
                "7\n2\n"
            };
            for (command, flag, input) in [
                ("check", None, ""),
                ("check", Some("--strict-unreachable"), ""),
                ("run", None, ""),
                ("run", Some("--strict-unreachable"), ""),
                ("run", Some("--spidercam"), ""),
                ("run", Some("--spidercam-step"), "\n\n\n\n\n\n\n"),
            ] {
                let mut args = vec![command, name];
                if let Some(flag) = flag {
                    args.push(flag);
                }
                let output = with_input(&args, input);
                let running = command == "run";
                let context = format!("while={is_while} condition={condition} {args:?}");
                assert_eq!(
                    output.status.code(),
                    Some(if running && error { 1 } else { 0 }),
                    "{context}"
                );
                assert_eq!(
                    output.stdout,
                    if running { expected.as_bytes() } else { b"" },
                    "{context}"
                );
                let stderr = String::from_utf8(output.stderr).unwrap();
                if running {
                    if let Some(missing) = missing {
                        assert!(
                            stderr.contains(&format!("error: undefined variable: {missing}")),
                            "{context}: {stderr}"
                        );
                        assert!(!stderr.contains("caffeine exhausted"), "{context}");
                        assert!(
                            !stderr.contains("undefined variable: missing_right")
                                || missing == "missing_right",
                            "{context}"
                        );
                    } else if is_while && is_true {
                        assert!(
                            stderr.contains("error: caffeine exhausted before while body"),
                            "{context}: {stderr}"
                        );
                    } else if flag.is_none() || flag == Some("--strict-unreachable") {
                        assert!(stderr.is_empty(), "{context}: {stderr}");
                    }
                    if matches!(flag, Some("--spidercam" | "--spidercam-step")) {
                        assert!(stderr.contains("[SpiderCam step=4 before"), "{context}");
                        assert!(stderr.contains("caffeine=0]"), "{context}");
                        assert!(stderr.contains("variables: {count=0}"), "{context}");
                    }
                } else {
                    assert!(stderr.is_empty(), "{context}: {stderr}");
                }
            }
            let interrupted = with_input(&["run", name, "--spidercam-step"], "\n\n\nq\n");
            assert_eq!(interrupted.status.code(), Some(130), "{condition}");
            assert_eq!(interrupted.stdout, b"7\n", "{condition}");
            let stderr = String::from_utf8(interrupted.stderr).unwrap();
            assert!(stderr.contains("[SpiderCam step=4 before"), "{condition}");
            assert!(stderr.contains("variables: {count=0}"), "{condition}");
            assert!(
                stderr.contains("SpiderCam interrupted by user"),
                "{condition}"
            );
            assert!(!stderr.contains("undefined variable"), "{condition}");
            assert!(!stderr.contains("caffeine exhausted"), "{condition}");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn self_referential_assignments_and_missing_operands() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-self-assignment-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("assignment.dso");
    let name = path.to_str().unwrap();
    for (tail, expected, missing) in common::ASSIGNMENT_CASES {
        std::fs::write(&path, common::assignment_case_source(tail)).unwrap();
        for (command, flag, input) in [
            ("check", None, ""),
            ("check", Some("--strict-unreachable"), ""),
            ("run", None, ""),
            ("run", Some("--strict-unreachable"), ""),
            ("run", Some("--spidercam"), ""),
            (
                "run",
                Some("--spidercam-step"),
                "\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n",
            ),
        ] {
            let mut args = vec![command, name];
            if let Some(flag) = flag {
                args.push(flag);
            }
            let output = with_input(&args, input);
            let running = command == "run";
            assert_eq!(
                output.status.code(),
                Some(if running && missing.is_some() { 1 } else { 0 }),
                "{tail}: {args:?}"
            );
            assert_eq!(
                output.stdout,
                if running { expected.as_bytes() } else { b"" },
                "{tail}: {args:?}"
            );
            let stderr = String::from_utf8(output.stderr).unwrap();
            if running {
                if let Some(missing) = missing {
                    assert!(
                        stderr.contains(&format!("error: undefined variable: {missing}")),
                        "{tail}: {stderr}"
                    );
                    assert!(!stderr.contains("undefined variable: missing_right"));
                } else if flag.is_none() || flag == Some("--strict-unreachable") {
                    assert!(stderr.is_empty(), "{tail}: {stderr}");
                }
                if matches!(flag, Some("--spidercam" | "--spidercam-step")) {
                    assert!(stderr.contains("[SpiderCam step=5 before"), "{tail}");
                    assert!(stderr.contains("variables: {a=6}"), "{tail}");
                }
            } else {
                assert!(stderr.is_empty(), "{tail}: {stderr}");
            }
        }
        let interrupted = with_input(&["run", name, "--spidercam-step"], "\n\n\n\nq\n");
        assert_eq!(interrupted.status.code(), Some(130), "{tail}");
        assert_eq!(interrupted.stdout, b"7\n", "{tail}");
        let stderr = String::from_utf8(interrupted.stderr).unwrap();
        assert!(stderr.contains("[SpiderCam step=5 before"), "{tail}");
        assert!(stderr.contains("variables: {a=6}"), "{tail}");
        assert!(stderr.contains("SpiderCam interrupted by user"), "{tail}");
        assert!(!stderr.contains("undefined variable"), "{tail}");
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn spider_care_example_documents_loop_and_comment_path() {
    let example = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../drunkspider-prototype/examples/spider_care.dso");
    let source = std::fs::read_to_string(example).unwrap();
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-spider-care-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("spider_care.dso");

    std::fs::write(&path, &source).unwrap();
    let completed = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(&path)
        .output()
        .unwrap();
    assert_eq!(completed.status.code(), Some(0));
    assert_eq!(completed.stdout, "0\n1\n2\nおしごと完了！\n".as_bytes());
    assert!(completed.stderr.is_empty());

    let tired = source.replacen("[☕ = 3]", "[☕ = 2]", 1);
    assert_ne!(tired, source);
    std::fs::write(&path, tired).unwrap();
    let exhausted = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(&path)
        .output()
        .unwrap();
    assert_eq!(exhausted.status.code(), Some(1));
    assert_eq!(exhausted.stdout, b"0\n1\n");
    assert!(
        String::from_utf8_lossy(&exhausted.stderr).contains("caffeine exhausted before while body")
    );

    let mut broken = source.lines().map(str::to_owned).collect::<Vec<_>>();
    let wire_row = broken
        .iter()
        .position(|line| line.trim_start().starts_with('↓'))
        .unwrap();
    let offset = broken[wire_row].len() - broken[wire_row].trim_start().len();
    broken.insert(
        wire_row,
        format!("{}// comment across the return path", " ".repeat(offset)),
    );
    std::fs::write(&path, broken.join("\n") + "\n").unwrap();
    for args in [
        &["check"][..],
        &["check", "--strict-unreachable"][..],
        &["run"][..],
        &["run", "--spidercam-step"][..],
    ] {
        let result = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg(args[0])
            .arg(&path)
            .args(&args[1..])
            .output()
            .unwrap();
        assert_eq!(result.status.code(), Some(2), "{args:?}");
        assert!(result.stdout.is_empty(), "{args:?}");
        assert!(
            String::from_utf8_lossy(&result.stderr).contains("error:"),
            "{args:?}"
        );
    }

    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn many_sequential_loops_share_caffeine() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-many-loops-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("loops.dso");
    for cups in [0, 1, 10, 19, 20, 21] {
        std::fs::write(&path, common::many_sequential_loops_source(20, cups)).unwrap();
        let expected: String = (1..=cups.min(20)).map(|n| format!("{n}\n")).collect();
        for args in [
            &["check"][..],
            &["check", "--strict-unreachable"][..],
            &["run"][..],
            &["run", "--strict-unreachable"][..],
        ] {
            let result = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(args[0])
                .arg(&path)
                .args(&args[1..])
                .output()
                .unwrap();
            let running = args[0] == "run";
            let failed = running && cups < 20;
            assert_eq!(
                result.status.code(),
                Some(if failed { 1 } else { 0 }),
                "{cups}: {args:?}"
            );
            assert_eq!(
                result.stdout,
                if running { expected.as_bytes() } else { b"" },
                "{cups}: {args:?}"
            );
            let stderr = String::from_utf8(result.stderr).unwrap();
            if failed {
                assert!(
                    stderr.contains("caffeine exhausted before while body"),
                    "{cups}: {stderr}"
                );
                assert!(
                    stderr.contains(&format!("while (n < {})]", cups + 1)),
                    "{cups}: {stderr}"
                );
            } else {
                assert!(stderr.is_empty(), "{cups}: {stderr}");
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn many_branches_choose_the_expected_exit() {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-many-branches-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("branches.dso");
    for selected in [0, 50, 100] {
        std::fs::write(&path, common::many_branches_source(100, selected)).unwrap();
        for args in [
            &["check"][..],
            &["check", "--strict-unreachable"][..],
            &["run"][..],
            &["run", "--strict-unreachable"][..],
        ] {
            let result = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
                .arg(args[0])
                .arg(&path)
                .args(&args[1..])
                .output()
                .unwrap();
            assert_eq!(result.status.code(), Some(0), "{selected}: {args:?}");
            assert_eq!(
                result.stdout,
                if args[0] == "run" {
                    format!("{selected}\n").into_bytes()
                } else {
                    Vec::new()
                },
                "{selected}: {args:?}"
            );
            assert!(result.stderr.is_empty(), "{selected}: {args:?}");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn addition_reports_first_undefined_operand_after_prior_output() {
    let path =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/addition_missing.dso");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(path)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(output.stdout, b"before\n");
    assert!(String::from_utf8_lossy(&output.stderr).contains("undefined variable: missing_left"));
}

#[test]
fn undefined_copy_and_oversize_literal_fail_at_correct_stage() {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    for (name, code, stdout, message) in [
        (
            "copy_undefined.dso",
            1,
            "before\n",
            "undefined variable: missing",
        ),
        ("oversize_chirp.dso", 2, "", "integer literal exceeds 34"),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(base.join(name))
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(code), "{name}");
        assert_eq!(output.stdout, stdout.as_bytes(), "{name}");
        assert!(
            String::from_utf8_lossy(&output.stderr).contains(message),
            "{name}"
        );
    }
}

#[test]
fn undefined_variable_is_runtime_error_and_preserves_output() {
    let path =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/undefined_after_output.dso");
    for (path, expected) in [(fixture("missing_variable.dso"), ""), (path, "before\n")] {
        let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
            .arg("run")
            .arg(path)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(1));
        assert_eq!(output.stdout, expected.as_bytes());
        assert!(String::from_utf8_lossy(&output.stderr).contains("undefined variable"));
    }
}

#[test]
fn invalid_vertical_path_produces_no_partial_output() {
    let path =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/invalid_vertical.dso");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(path)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    assert!(String::from_utf8_lossy(&output.stderr).contains("arrow must point into a box"));
}

#[test]
fn invalid_later_chirp_produces_no_partial_output() {
    let path =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/invalid_second_chirp.dso");
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(path)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    assert!(String::from_utf8_lossy(&output.stderr).contains(r"unsupported escape: \q"));
}

#[test]
fn missing_arguments_fail() {
    let output = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    assert!(String::from_utf8_lossy(&output.stderr).contains("usage:"));
}
