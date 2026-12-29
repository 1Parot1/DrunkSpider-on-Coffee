use std::ffi::OsString;
mod common;

use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

const MODES: &[&[&str]] = &[
    &["check"],
    &["check", "--strict-unreachable"],
    &["run"],
    &["run", "--strict-unreachable"],
    &["run", "--spidercam"],
    &["run", "--spidercam-step"],
    &["map"],
];

fn fixture_files(directory: &Path) -> Vec<PathBuf> {
    let mut files: Vec<_> = std::fs::read_dir(directory)
        .unwrap_or_else(|error| panic!("cannot read {}: {error}", directory.display()))
        .map(|entry| entry.expect("cannot read fixture directory entry").path())
        .filter(|path| path.extension().is_some_and(|ext| ext == "dso"))
        .collect();
    files.sort();
    assert!(!files.is_empty(), "no fixtures in {}", directory.display());
    files
}

fn output(mut command: Command, input: Option<&[u8]>) -> Output {
    command
        .stdin(if input.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = command
        .spawn()
        .unwrap_or_else(|error| panic!("cannot start {command:?}: {error}"));
    std::thread::scope(|scope| {
        let writer = input.map(|input| {
            let stdin = child.stdin.take().expect("stdin was piped");
            scope.spawn(move || common::write_input(stdin, input))
        });
        let result = child.wait_with_output().expect("cannot collect CLI output");
        if let Some(writer) = writer {
            writer
                .join()
                .expect("SpiderCam input writer panicked")
                .expect("cannot write SpiderCam input");
        }
        result
    })
}

fn compare(
    python: &OsString,
    prototype: &Path,
    path: &Path,
    args: &[&str],
    input: Option<&[u8]>,
) -> Output {
    let mut python_command = Command::new(python);
    python_command.arg(prototype).arg(args[0]).arg(path);
    python_command.args(&args[1..]);
    let expected = output(python_command, input);

    let mut rust_command = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
    rust_command.arg(args[0]).arg(path);
    rust_command.args(&args[1..]);
    let actual = output(rust_command, input);

    let context = format!("{} {args:?}", path.display());
    assert_eq!(actual.status, expected.status, "{context}: exit status");
    assert_eq!(actual.stdout, expected.stdout, "{context}: stdout");
    assert_eq!(actual.stderr, expected.stderr, "{context}: stderr");
    actual
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_shared_list_operations_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/shared_lists.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        "inserted\n[\"first\", \"changed\", \"b\", 42, \"tail\", \"function\"]\n[\"first\", true, \"b\", 42, \"tail\", \"function\"]\n[-2, 3, 3, 10]\n[10, 3, 3, -2]\n[\"a\", \"b\", \"b\", \"あ\"]\n[\"あ\", \"b\", \"b\", \"a\"]\n[]\n0\n-1\n1\n-1\n-1\n0\n0\n[[\"shared\"]]\n[[\"shared\"], <cycle>]\n"
            .as_bytes()
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_find_last_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/find_last.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(result.stdout, b"2\n-1\n-1\n-1\n1\n1\n");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_contains_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/contains.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        b"true\nfalse\nfalse\ntrue\nfalse\ntrue\ntrue\ntrue\n"
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_pop_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/pop.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        b"b\n[\"a\"]\n[\"n\", \"e\", \"s\", \"t\", \"e\", \"d\"]\n[\"a\"]\ntrue\n[\"a\"]\n"
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_shift_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/shift.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        b"a\n[\"b\"]\nb\n[42]\n42\n[[\"nested\"]]\n[\"nested\"]\n[]\n"
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_remove_value_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/remove_value.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        b"[\"a\", \"b\"]\n[\"a\", \"b\", [\"nested\"]]\n[\"a\", \"b\"]\n[\"a\", \"b\"]\n[\"b\"]\n"
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_reverse_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/reverse.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        b"[\"c\", \"b\", \"a\"]\n[[\"nested\"], \"a\", \"b\", \"c\"]\n[]\n"
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_list_literal_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/list_literals.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        b"[]\n[3, \"coffee\", true, [[2, 3], []], 2, 2, 1]\n[2, 3]\ntrue\n[2, 3]\n3\n[6, 7]\n"
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_slice_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/slices.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        b"[1, 2, 3]\n[0, 1]\n[4, 5]\n[0, 1, 2, 3, 4, 5]\n[]\n[]\n\
          \xe8\x9c\x98\xe8\x9b\x9b\n[[\"shared\", \"inside\"], \"tail\"]\n\
          [[\"shared\", \"inside\"], \"tail\", \"outside\"]\n[3]\n3\n"
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_string_indexing_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/string_indexing.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(result.stdout, "a\n蜘\n蛛\nz\n猫\n".as_bytes());
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_else_if_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let source = root.join("../drunkspider-prototype/examples/else_if.dso");
    let result = compare(&python, &prototype, &source, &["run"], None);
    assert_eq!(result.stdout, b"second\n");

    let result = compare(
        &python,
        &prototype,
        &source,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(result.stdout, b"second\n");

    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-else-if-parity-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let fallback = directory.join("fallback.dso");
    let fallback_source = std::fs::read_to_string(&source)
        .unwrap()
        .replace("[else if (true)]", "[else if (false)]");
    std::fs::write(&fallback, fallback_source).unwrap();
    let normal = compare(&python, &prototype, &fallback, &["run"], None);
    let experimental = compare(
        &python,
        &prototype,
        &fallback,
        &["run", "--experimental-functions"],
        None,
    );
    std::fs::remove_file(&fallback).unwrap();
    std::fs::remove_dir(&directory).unwrap();
    assert_eq!(normal.stdout, b"fallback\n");
    assert_eq!(experimental.stdout, b"fallback\n");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_clear_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/clear.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(result.stdout, b"[]\n[[\"nested\"]]\n[]\n[]\n");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_unshift_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/unshift.dso");
    let result = compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
    assert_eq!(
        result.stdout,
        b"[\"front\", \"a\", \"b\"]\n[42, \"front\", \"a\", \"b\"]\n[true]\n[[\"nested\"], 42, \"front\", \"a\", \"b\"]\n"
    );
}

#[cfg(target_os = "linux")]
#[test]
#[ignore = "optional Linux regression for the documented SIGINT difference; requires Python and kill"]
fn python_and_rust_sigint_during_spidercam_step() {
    use std::io::{BufRead, BufReader, Write};
    use std::os::unix::process::ExitStatusExt;
    use std::process::Child;
    use std::sync::mpsc;
    use std::time::{Duration, Instant};

    struct ChildGuard(Child);
    impl Drop for ChildGuard {
        fn drop(&mut self) {
            if matches!(self.0.try_wait(), Ok(None)) {
                let _ = self.0.kill();
                let _ = self.0.wait();
            }
        }
    }

    fn interrupt(mut command: Command) -> (std::process::ExitStatus, Vec<u8>, Vec<u8>) {
        let mut child = ChildGuard(
            command
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped())
                .spawn()
                .expect("cannot start SpiderCam process"),
        );
        child
            .0
            .stdin
            .as_mut()
            .expect("stdin was piped")
            .write_all(b"\n\n")
            .expect("cannot advance SpiderCam");
        let stderr = child.0.stderr.take().expect("stderr was piped");
        let (ready_tx, ready_rx) = mpsc::channel();
        let reader = std::thread::spawn(move || {
            let mut reader = BufReader::new(stderr);
            let mut all = Vec::new();
            let mut prompts = 0;
            loop {
                let mut line = Vec::new();
                if reader.read_until(b'\n', &mut line)? == 0 {
                    break;
                }
                if line == b"[SpiderCam] Enter: next box; q: stop\n" {
                    prompts += 1;
                    if prompts == 3 {
                        let _ = ready_tx.send(());
                    }
                }
                all.extend_from_slice(&line);
            }
            std::io::Result::Ok(all)
        });
        ready_rx
            .recv_timeout(Duration::from_secs(10))
            .expect("SpiderCam did not reach the third prompt");
        let signal = Command::new("kill")
            .args(["-INT", &child.0.id().to_string()])
            .output()
            .expect("cannot run kill utility");
        assert!(signal.status.success(), "kill failed: {signal:?}");
        let deadline = Instant::now() + Duration::from_secs(10);
        let status = loop {
            if let Some(status) = child.0.try_wait().expect("cannot wait for SpiderCam") {
                break status;
            }
            assert!(
                Instant::now() < deadline,
                "SpiderCam did not stop after SIGINT"
            );
            std::thread::sleep(Duration::from_millis(10));
        };
        let mut stdout = Vec::new();
        std::io::Read::read_to_end(
            &mut child.0.stdout.take().expect("stdout was piped"),
            &mut stdout,
        )
        .expect("cannot read SpiderCam output");
        let stderr = reader
            .join()
            .expect("SpiderCam stderr reader panicked")
            .expect("cannot read SpiderCam stderr");
        (status, stdout, stderr)
    }

    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let fixture = root.join("tests/fixtures/mixed_missing.dso");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let mut python_command = Command::new(python);
    python_command
        .arg(root.join("../drunkspider-prototype/drunkspider.py"))
        .arg("run")
        .arg(&fixture)
        .arg("--spidercam-step");
    let mut rust_command = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
    rust_command
        .arg("run")
        .arg(&fixture)
        .arg("--spidercam-step");
    let (python_status, python_stdout, python_stderr) = interrupt(python_command);
    let (rust_status, rust_stdout, rust_stderr) = interrupt(rust_command);

    assert_eq!(python_status.code(), Some(130));
    assert_eq!(rust_status.signal(), Some(2));
    assert_eq!(python_stdout, b"before\n");
    assert_eq!(rust_stdout, python_stdout);
    assert_eq!(
        python_stderr,
        [
            rust_stderr.as_slice(),
            format!("[raw] \"{}\": interrupted by user\n", fixture.display()).as_bytes()
        ]
        .concat()
    );
    assert!(!String::from_utf8_lossy(&rust_stderr).contains("undefined variable"));
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_spider_care_example_and_comment_gap_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let example = root.join("../drunkspider-prototype/examples/spider_care.dso");
    let original = std::fs::read_to_string(&example).expect("cannot read spider-care example");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-spider-care-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("spider_care.dso");
    let step_input = "\n".repeat(40);

    for source in [
        original.clone(),
        original.replacen("[☕ = 3]", "[☕ = 2]", 1),
    ] {
        std::fs::write(&path, source).unwrap();
        for args in MODES {
            let input = args
                .contains(&"--spidercam-step")
                .then_some(step_input.as_bytes());
            compare(&python, &prototype, &path, args, input);
        }
    }

    let mut broken = original.lines().map(str::to_owned).collect::<Vec<_>>();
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
    for args in MODES {
        let input = args
            .contains(&"--spidercam-step")
            .then_some(step_input.as_bytes());
        let result = compare(&python, &prototype, &path, args, input);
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
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_fixture_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let prototype_fixtures = root
        .join("../compat-tests/materials")
        .canonicalize()
        .expect("cannot resolve Python fixture directory");
    let rust_fixtures = root
        .join("tests/fixtures")
        .canonicalize()
        .expect("cannot resolve Rust fixture directory");

    for path in fixture_files(&prototype_fixtures)
        .into_iter()
        .chain(fixture_files(&rust_fixtures))
    {
        for args in MODES {
            compare(&python, &prototype, &path, args, None);
        }
    }

    for (name, input) in [
        ("hello.dso", &b"\n\n"[..]),
        ("cafe.dso", &b"\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n"[..]),
    ] {
        compare(
            &python,
            &prototype,
            &prototype_fixtures.join(name),
            &["run", "--spidercam-step"],
            Some(input),
        );
    }
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_numeric_function_experiment_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/numeric_functions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_experimental_input_box_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/input_functions.dso");
    let input_file = root.join("examples/input_food.txt");
    let input_file = input_file.to_str().unwrap();
    compare(
        &python,
        &prototype,
        &example,
        &[
            "run",
            "--experimental-functions",
            "--input-file",
            input_file,
        ],
        None,
    );
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        Some(b"third fly"),
    );
    let shared_example = root.join("examples/shared_input_functions.dso");
    compare(
        &python,
        &prototype,
        &shared_example,
        &[
            "run",
            "--experimental-functions",
            "--input-file",
            input_file,
        ],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_shared_function_assignments_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/shared_function_assignments.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_local_function_assignments_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/local_function_assignments.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_automatic_local_scopes_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    for example in [
        "automatic_local_functions.dso",
        "main_assignment_shared_names.dso",
    ] {
        compare(
            &python,
            &prototype,
            &root.join("examples").join(example),
            &["run", "--experimental-functions"],
            None,
        );
    }
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_default_function_arguments_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/default_function_arguments.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_builtin_function_defaults_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/builtin_function_defaults.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_call_defaults_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/function_call_defaults.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_workflow_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/function_workflow.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_nested_function_arguments_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/nested_function_arguments.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_experimental_logical_condition_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/logical_conditions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_experimental_comparison_assignment_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/comparison_assignment.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_boolean_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/boolean_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_boolean_function_conditions_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/boolean_function_conditions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_comparison_conditions_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/function_comparison_conditions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_comparison_return_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/function_comparison_returns.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_comparison_chain_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/function_comparison_chains.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_comparison_expressions_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example =
        root.join("../drunkspider-prototype/examples/function_comparison_expressions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_logical_expressions_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/function_logical_expressions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_predicate_arguments_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/function_predicate_arguments.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_value_expressions_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/function_value_expressions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_void_function_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/void_functions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_string_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/string_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_length_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/length_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_trim_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/trim_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_to_string_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/to_string_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_replace_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/replace_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_case_mapping_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/case_mapping.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_split_join_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/split_join.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_normalize_nfc_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("../drunkspider-prototype/examples/normalize_nfc.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_substring_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/substring_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_text_predicate_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/text_predicate_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_text_search_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/text_predicate_function_values.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_numeric_conversion_function_values_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/numeric_conversion_functions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_function_return_calls_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/function_return_calls.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions"],
        None,
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_spidercam_nested_function_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let example = root.join("examples/spidercam_functions.dso");
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions", "--spidercam"],
        None,
    );

    let controls = "\n".repeat(11);
    compare(
        &python,
        &prototype,
        &example,
        &["run", "--experimental-functions", "--spidercam-step"],
        Some(controls.as_bytes()),
    );
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_unreachable_repair_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let original = std::fs::read_to_string(root.join("tests/fixtures/unreachable_invalid.dso"))
        .expect("cannot read unreachable repair fixture");
    assert_eq!(original.matches("[chirp(1)]").count(), 1);
    assert!(original.contains("[start]→[end]\n[chirp(1)]"));
    let disconnected = original.replace("[chirp(1)]", "[chirp(1)]→[end]");
    let connected = original.replace("[start]→[end]\n[chirp(1)]", "[start]→[chirp(1)]→[end]");
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-repair-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("repair.dso");
    for (stage, source, step_input) in [
        ("invalid", original, None),
        ("disconnected", disconnected, Some(&b"\n"[..])),
        ("connected", connected, Some(&b"\n\n"[..])),
    ] {
        for (bom, crlf, comments) in [
            (false, false, false),
            (true, false, false),
            (false, true, false),
            (true, true, true),
        ] {
            let source = if comments {
                source.replacen('\n', "\n// 🕷 repair\n\n", 1)
            } else {
                source.clone()
            };
            let source = if crlf {
                source.replace('\n', "\r\n")
            } else {
                source
            };
            let source = if bom {
                format!("\u{feff}{source}")
            } else {
                source
            };
            std::fs::write(&path, source)
                .unwrap_or_else(|error| panic!("cannot write {stage} fixture: {error}"));
            for args in MODES {
                compare(&python, &prototype, &path, args, None);
            }
            if let Some(input) = step_input {
                compare(
                    &python,
                    &prototype,
                    &path,
                    &["run", "--spidercam-step"],
                    Some(input),
                );
            }
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_maximum_caffeine_loop_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-maximum-caffeine-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("loop.dso");
    for limit in [9_999, 10_000, 10_001] {
        std::fs::write(&path, common::maximum_caffeine_loop_source(limit))
            .expect("cannot write maximum-caffeine fixture");
        for args in [
            &["check"][..],
            &["check", "--strict-unreachable"][..],
            &["run"][..],
            &["run", "--strict-unreachable"][..],
        ] {
            compare(&python, &prototype, &path, args, None);
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional regression for documented output-encoding difference; requires Python"]
fn python_stdout_encoding_failure_and_utf8_output() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-output-encoding-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("encoding.dso");
    std::fs::write(
        &path,
        "[☕ = 0]\n[start]→[chirp(\"before\")]→[chirp(\"\\u{1F577}\")]→[chirp(\"after\")]→[end]\n",
    )
    .expect("cannot write encoding fixture");
    for encoding in ["ascii:strict", "utf-8:strict"] {
        let mut python_command = Command::new(&python);
        python_command
            .arg(&prototype)
            .arg("run")
            .arg(&path)
            .env("PYTHONIOENCODING", encoding);
        let python_output = output(python_command, None);
        let mut rust_command = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
        rust_command
            .arg("run")
            .arg(&path)
            .env("PYTHONIOENCODING", encoding);
        let rust_output = output(rust_command, None);
        assert_eq!(rust_output.status.code(), Some(0), "{encoding}");
        assert_eq!(rust_output.stdout, "before\n🕷\nafter\n".as_bytes());
        assert!(rust_output.stderr.is_empty());
        if encoding == "ascii:strict" {
            assert_eq!(python_output.status.code(), Some(1));
            assert_eq!(python_output.stdout, b"before\n");
            let stderr = String::from_utf8(python_output.stderr).expect("stderr is not UTF-8");
            assert!(stderr.contains("output failed; some output may already have been written"));
            assert!(!stderr.contains("Traceback"));
        } else {
            assert_eq!(python_output.status, rust_output.status);
            assert_eq!(python_output.stdout, rust_output.stdout);
            assert_eq!(python_output.stderr, rust_output.stderr);
        }
    }
    std::fs::remove_file(&path).expect("cannot remove fixture");
    std::fs::remove_dir(&directory).expect("cannot remove fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_large_computed_integer_comparison_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-large-comparison-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("comparison.dso");
    let iterations = 7143;
    std::fs::write(
        &path,
        common::large_integer_comparison_source(iterations, true, "n < b"),
    )
    .unwrap();
    let result = compare(&python, &prototype, &path, &["run"], None);
    assert_eq!(result.stdout, b"true\n");
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_large_integer_output_respects_runtime_digit_limit() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-large-integer-output-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("growth.dso");
    for (iterations, digits, limit) in [
        (1063, 640, "640"),
        (1064, 641, "640"),
        (7142, 4300, "4300"),
        (7143, 4301, "4300"),
    ] {
        std::fs::write(&path, common::growing_integer_source(iterations))
            .expect("cannot write growth fixture");
        let modes: &[&[&str]] = if limit == "640" {
            &[&[], &["--spidercam"], &["--spidercam-step"]]
        } else {
            &[&[]]
        };
        let step_input = "\n".repeat(iterations as usize * 4 + 5);
        for &flags in modes {
            let mut py_command = Command::new(&python);
            py_command
                .arg(&prototype)
                .arg("run")
                .arg(&path)
                .args(flags)
                .env("PYTHONINTMAXSTRDIGITS", limit);
            let input = flags
                .contains(&"--spidercam-step")
                .then_some(step_input.as_bytes());
            let py = output(py_command, input);
            let mut rust_command = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
            rust_command.arg("run").arg(&path).args(flags);
            let rust = output(rust_command, input);
            let context = format!("iterations={iterations} {flags:?}");
            assert_eq!(rust.status.code(), Some(0), "{context}");
            assert_eq!(rust.stdout.len(), digits + 1, "{context}");
            assert_eq!(rust.stdout.last(), Some(&b'\n'), "{context}");
            assert_eq!(
                py.status,
                rust.status,
                "{context}: {}",
                String::from_utf8_lossy(&py.stderr)
            );
            assert_eq!(py.stdout, rust.stdout, "{context}");
            assert_eq!(py.stderr, rust.stderr, "{context}");
        }
    }
    std::fs::remove_file(&path).expect("cannot remove fixture");
    std::fs::remove_dir(&directory).expect("cannot remove fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_map_character_diagnostic_representations() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-map-char-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("invalid.dso");
    for &(character, representation) in common::INVALID_MAP_CHARACTERS {
        std::fs::write(&path, common::invalid_map_character_source(character))
            .expect("cannot write fixture");
        for args in MODES {
            let actual = compare(&python, &prototype, &path, args, None);
            assert_eq!(actual.status.code(), Some(2), "{character:?} {args:?}");
            assert!(actual.stdout.is_empty(), "{character:?} {args:?}");
            let escaped_representation = representation.replace('\\', "\\\\").replace('"', "\\\"");
            assert!(
                String::from_utf8(actual.stderr).unwrap().contains(&format!(
                    "unsupported map character {escaped_representation}"
                )),
                "{character:?} {args:?}"
            );
        }
    }
    for (character, diagnostic) in [
        (']', "unexpected closing bracket ']'"),
        (')', "unexpected closing parenthesis ')'"),
        ('\'', "single quotes are not string delimiters"),
        ('"', "string literals must be inside an instruction box"),
    ] {
        std::fs::write(&path, common::invalid_map_character_source(character))
            .expect("cannot write delimiter fixture");
        for args in MODES {
            let actual = compare(&python, &prototype, &path, args, None);
            assert_eq!(actual.status.code(), Some(2), "{character:?} {args:?}");
            assert!(actual.stdout.is_empty(), "{character:?} {args:?}");
            assert!(
                String::from_utf8(actual.stderr)
                    .unwrap()
                    .contains(diagnostic),
                "{character:?} {args:?}"
            );
        }
    }
    for content in ["線", "e\u{301}"] {
        for suffix in ["xyz)", "xyz// comment"] {
            std::fs::write(
                &path,
                format!("[☕ = 0]\n[start]→[chirp(\"{content}\")]→[end] {suffix}\n"),
            )
            .expect("cannot write grouped-text fixture");
            for args in MODES {
                let actual = compare(&python, &prototype, &path, args, None);
                assert_eq!(
                    actual.status.code(),
                    Some(2),
                    "{content:?} {suffix} {args:?}"
                );
                assert!(actual.stdout.is_empty(), "{content:?} {suffix} {args:?}");
                assert!(
                    String::from_utf8(actual.stderr)
                        .unwrap()
                        .contains("unsupported map text \\\"xyz\\\""),
                    "{content:?} {suffix} {args:?}"
                );
            }
        }
    }
    std::fs::write(&path, common::invalid_map_character_source('\u{301}'))
        .expect("cannot write fixture");
    for args in MODES {
        let mut py_command = Command::new(&python);
        py_command
            .arg(&prototype)
            .arg(args[0])
            .arg(&path)
            .args(&args[1..]);
        let py = output(py_command, None);
        let mut rust_command = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"));
        rust_command.arg(args[0]).arg(&path).args(&args[1..]);
        let rust = output(rust_command, None);
        assert_eq!(py.status.code(), Some(2), "{args:?}");
        assert_eq!(rust.status, py.status, "{args:?}");
        assert!(py.stdout.is_empty(), "{args:?}");
        assert_eq!(rust.stdout, py.stdout, "{args:?}");
        let py_stderr = String::from_utf8(py.stderr).unwrap();
        let rust_stderr = String::from_utf8(rust.stderr).unwrap();
        assert!(
            py_stderr.contains("unsupported map character '\u{301}'"),
            "{args:?}"
        );
        assert!(
            rust_stderr.contains("unsupported map character '\\\\u0301'"),
            "{args:?}"
        );
        assert_eq!(
            rust_stderr.replace(
                "unsupported map character '\\\\u0301'",
                "unsupported map character '\u{301}'"
            ),
            py_stderr,
            "{args:?}"
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_invalid_utf8_source_byte_position_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-invalid-utf8-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("invalid.dso");
    for &prefix in common::INVALID_UTF8_PREFIXES {
        for &invalid in common::INVALID_UTF8_SEQUENCES {
            std::fs::write(&path, [prefix, invalid].concat()).expect("cannot write invalid source");
            for args in MODES {
                let actual = compare(&python, &prototype, &path, args, None);
                assert_eq!(actual.status.code(), Some(2));
                assert!(actual.stdout.is_empty());
                let stderr = String::from_utf8(actual.stderr.clone()).unwrap();
                assert!(stderr.contains(&format!(
                    "[raw] \"invalid UTF-8 at byte {}",
                    prefix.len() + 1
                )));
                assert!(stderr.contains("line ") && stderr.contains("byte-column "));
            }
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_unicode_curved_loop_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-unicode-loop-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("unicode-loop.dso");
    for cups in 0..=2 {
        for escaped in [false, true] {
            std::fs::write(&path, common::unicode_loop_source(cups, escaped))
                .expect("cannot write Unicode loop");
            for args in MODES {
                let input = args
                    .contains(&"--spidercam-step")
                    .then_some(&b"\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n"[..]);
                compare(&python, &prototype, &path, args, input);
            }
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_many_branches_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-many-branches-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("branches.dso");
    for selected in [0, 50, 100] {
        std::fs::write(&path, common::many_branches_source(100, selected)).unwrap();
        for args in MODES {
            let steps = "\n".repeat(110);
            let input = (args.contains(&"--spidercam-step")).then_some(steps.as_bytes());
            let result = compare(&python, &prototype, &path, args, input);
            assert_eq!(result.status.code(), Some(0), "{selected}: {args:?}");
            if args[0] == "run" {
                assert_eq!(
                    result.stdout,
                    format!("{selected}\n").into_bytes(),
                    "{selected}: {args:?}"
                );
            } else if args[0] != "map" {
                assert!(result.stdout.is_empty(), "{selected}: {args:?}");
            }
        }
        let steps = "\n".repeat(2 + selected.min(50)) + "q\n";
        let result = compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(steps.as_bytes()),
        );
        assert_eq!(result.status.code(), Some(130), "{selected}");
        assert!(result.stdout.is_empty(), "{selected}");
        assert!(!String::from_utf8_lossy(&result.stderr).contains("finished"));
    }
    for (stage, replacement) in [
        ("missing", "[chirp(absent)]→[end]"),
        ("invalid", "[chirp(1.0)]→[end]"),
    ] {
        for selected in [0, 50, 100] {
            let source =
                common::many_branches_source_with_exit(100, selected, Some((50, replacement)));
            std::fs::write(&path, source).unwrap();
            for args in MODES {
                let steps = "\n".repeat(110);
                let input = args
                    .contains(&"--spidercam-step")
                    .then_some(steps.as_bytes());
                let result = compare(&python, &prototype, &path, args, input);
                let running = args[0] == "run";
                let expected_code = if stage == "invalid" {
                    2
                } else if running && selected == 50 {
                    1
                } else {
                    0
                };
                assert_eq!(
                    result.status.code(),
                    Some(expected_code),
                    "{stage} {selected}: {args:?}"
                );
                if args[0] == "map" && expected_code == 0 {
                    assert!(!result.stdout.is_empty(), "{stage} {selected}");
                } else {
                    let expected = if running && expected_code == 0 {
                        format!("{selected}\n")
                    } else {
                        String::new()
                    };
                    assert_eq!(result.stdout, expected.as_bytes(), "{stage} {selected}");
                }
                let stderr = String::from_utf8(result.stderr).unwrap();
                if stage == "invalid" {
                    assert!(stderr.contains("unsupported or invalid box [chirp(1.0)]"));
                } else if expected_code == 1 {
                    assert!(stderr.contains("undefined variable: absent"));
                    assert!(!stderr.contains("finished"));
                }
            }
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_large_unicode_map_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-large-unicode-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("large.dso");
    for &(stage, code, stdout, _) in common::LARGE_UNICODE_CASES {
        std::fs::write(&path, common::large_unicode_source(stage))
            .expect("cannot write large fixture");
        for args in [
            &["check"][..],
            &["check", "--strict-unreachable"][..],
            &["run"][..],
            &["run", "--strict-unreachable"][..],
        ] {
            let actual = compare(&python, &prototype, &path, args, None);
            let running = args[0] == "run";
            assert_eq!(
                actual.status.code(),
                Some(if code == 1 && !running {
                    0
                } else {
                    code as i32
                }),
                "{stage} {args:?}"
            );
            assert_eq!(
                actual.stdout,
                if running { stdout.as_bytes() } else { b"" },
                "{stage} {args:?}"
            );
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[cfg(target_os = "linux")]
#[test]
#[ignore = "optional regression for documented /dev/full output-failure difference; requires Python"]
fn python_and_rust_full_device_reports_output_failure() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let path = root.join("../compat-tests/materials/hello.dso");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let open_full = || {
        Stdio::from(
            std::fs::OpenOptions::new()
                .write(true)
                .open("/dev/full")
                .expect("cannot open /dev/full"),
        )
    };
    let py = Command::new(python)
        .arg(root.join("../drunkspider-prototype/drunkspider.py"))
        .arg("run")
        .arg(&path)
        .stdout(open_full())
        .output()
        .expect("cannot run Python");
    let rust = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(&path)
        .stdout(open_full())
        .output()
        .expect("cannot run Rust");
    assert!(
        !py.status.success(),
        "Python silently accepted failed output"
    );
    assert_eq!(rust.status.code(), Some(1));
    for (name, output) in [("Python", py), ("Rust", rust)] {
        let stderr = String::from_utf8(output.stderr).expect("invalid stderr");
        assert!(
            stderr.contains("output failed; some output may already have been written"),
            "{name}: {stderr}"
        );
    }
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_three_discarded_digits_repeated_rounding_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-three-digit-rounding-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("rounding.dso");
    let full_input = "\n".repeat(20);
    let stop_input = format!("{}q\n", "\n".repeat(13));
    for &(increment, first, second) in common::THREE_DIGIT_ROUNDING_CASES {
        std::fs::write(&path, common::three_digit_rounding_source(increment))
            .expect("cannot write rounding fixture");
        let expected = format!(
            "{}\n{}\n{}\n",
            common::three_digit_rounding_value(first),
            common::three_digit_rounding_value(second),
            common::three_digit_rounding_value(0)
        );
        for args in MODES {
            let input = args
                .contains(&"--spidercam-step")
                .then_some(full_input.as_bytes());
            let actual = compare(&python, &prototype, &path, args, input);
            if args[0] == "run" {
                assert_eq!(actual.stdout, expected.as_bytes(), "{increment} {args:?}");
            }
        }
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(stop_input.as_bytes()),
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_copied_variables_in_loop_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-copy-loop-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("copy-loop.dso");
    for cups in 0..=3 {
        std::fs::write(&path, common::copy_loop_source(cups))
            .expect("cannot write copy-loop fixture");
        for args in MODES {
            let input = args
                .contains(&"--spidercam-step")
                .then_some(&b"\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n"[..]);
            compare(&python, &prototype, &path, args, input);
        }
        if cups >= 1 {
            compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                Some(b"\n\n\n\n\n\n\n\n\n\nq\n"),
            );
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_malformed_numeric_literal_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-invalid-numeric-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("numeric.dso");
    for &literal in common::INVALID_NUMERIC_LITERALS {
        for &position in common::INTEGER_POSITIONS {
            let (source, _) = common::integer_case_source(position, literal);
            std::fs::write(&path, source).expect("cannot write numeric fixture");
            for args in MODES {
                let input = args
                    .contains(&"--spidercam-step")
                    .then_some(&b"\n\n\n\n\n\n\n\n"[..]);
                compare(&python, &prototype, &path, args, input);
            }
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_integer_literal_significant_digit_boundaries_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-integer-boundaries-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("integer.dso");
    for (literal, _) in common::integer_boundary_literals() {
        for &position in common::INTEGER_POSITIONS {
            let (source, _) = common::integer_case_source(position, &literal);
            std::fs::write(&path, source).expect("cannot write integer fixture");
            for args in MODES {
                let input = args
                    .contains(&"--spidercam-step")
                    .then_some(&b"\n\n\n\n\n\n\n\n"[..]);
                compare(&python, &prototype, &path, args, input);
            }
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_conditional_operand_order_and_zero_caffeine_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-condition-operands-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("condition.dso");
    for is_while in [false, true] {
        for &(condition, _, _) in common::CONDITION_CASES {
            std::fs::write(&path, common::condition_case_source(is_while, condition))
                .expect("cannot write condition fixture");
            for args in MODES {
                let input = args
                    .contains(&"--spidercam-step")
                    .then_some(&b"\n\n\n\n\n\n\n"[..]);
                compare(&python, &prototype, &path, args, input);
            }
            compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                Some(b"\n\n\nq\n"),
            );
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_self_referential_assignment_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-self-assignment-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("assignment.dso");
    for (tail, _, _) in common::ASSIGNMENT_CASES {
        std::fs::write(&path, common::assignment_case_source(tail))
            .expect("cannot write assignment fixture");
        for args in MODES {
            let input = args
                .contains(&"--spidercam-step")
                .then_some(&b"\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n"[..]);
            compare(&python, &prototype, &path, args, input);
        }
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(b"\n\n\n\nq\n"),
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_maximum_caffeine_spidercam_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-maximum-camera-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("loop.dso");
    // Two initial boxes and three boxes per iteration precede the final condition.
    let finish_input = "\n".repeat(30_004);
    let stop_input = format!("{}q\n", "\n".repeat(30_002));
    let expected_stdout: String = (0..10_000).map(|value| format!("{value}\n")).collect();
    for limit in [10_000, 10_001] {
        std::fs::write(&path, common::maximum_caffeine_loop_source(limit))
            .expect("cannot write maximum-caffeine fixture");
        let auto = compare(&python, &prototype, &path, &["run", "--spidercam"], None);
        assert_eq!(
            auto.status.code(),
            Some(if limit == 10_000 { 0 } else { 1 })
        );
        assert_eq!(auto.stdout, expected_stdout.as_bytes());
        for (input, interrupted) in [(&finish_input, false), (&stop_input, true)] {
            let step = compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                Some(input.as_bytes()),
            );
            assert_eq!(
                step.status.code(),
                Some(if interrupted {
                    130
                } else if limit == 10_000 {
                    0
                } else {
                    1
                })
            );
            assert_eq!(step.stdout, expected_stdout.as_bytes());
            let stderr = String::from_utf8(step.stderr).expect("SpiderCam output is UTF-8");
            if interrupted {
                assert!(
                    stderr.contains("[SpiderCam step=30003 before line=4 offset=25 caffeine=0]")
                );
                assert!(stderr.ends_with(": [raw] \"SpiderCam interrupted by user\"\n"));
            } else {
                assert_eq!(
                    stderr
                        .replace("[SpiderCam] Enter: next box; q: stop\n", "")
                        .as_bytes(),
                    auto.stderr
                );
            }
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_spidercam_control_input_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let path = root.join("tests/fixtures/mixed_missing.dso");
    for input in [
        &b"Q\n\nq\n"[..],
        &b"q \n\nq\n"[..],
        &b"\xc3\xa9\n\nq\n"[..],
        &b"\r\n\r\nq\r\n"[..],
        &b"\r\rq\n"[..],
        &b"bad\n\nbad\n\nq\n"[..],
    ] {
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(input),
        );
    }
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_and_rust_defer_invalid_spidercam_control_until_needed() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let fixture = root.join("tests/fixtures/mixed_missing.dso");
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-control-input-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let input = directory.join("control.bin");
    std::fs::write(&input, b"\n\n\xff\n").expect("cannot write control input");
    let mut python_command = Command::new(python);
    python_command
        .arg(prototype)
        .args(["run"])
        .arg(&fixture)
        .arg("--spidercam-step")
        .env("PYTHONIOENCODING", "utf-8:strict")
        .stdin(Stdio::from(
            std::fs::File::open(&input).expect("cannot open control input"),
        ));
    let python_result = python_command.output().expect("cannot run Python");
    let rust_result = Command::new(env!("CARGO_BIN_EXE_drunkspider-rust-experiment"))
        .arg("run")
        .arg(&fixture)
        .arg("--spidercam-step")
        .stdin(Stdio::from(
            std::fs::File::open(&input).expect("cannot open control input"),
        ))
        .output()
        .expect("cannot run Rust");
    assert_eq!(python_result.status.code(), Some(1));
    assert_eq!(rust_result.status.code(), Some(1));
    assert_eq!(python_result.stdout, b"before\n");
    assert_eq!(rust_result.stdout, python_result.stdout);
    let python_stderr = String::from_utf8(python_result.stderr).expect("invalid Python stderr");
    let rust_stderr = String::from_utf8(rust_result.stderr).expect("invalid Rust stderr");
    for stderr in [&python_stderr, &rust_stderr] {
        assert!(stderr.contains("SpiderCam control I/O failed:"));
        assert!(!stderr.contains("undefined variable"));
    }
    assert_eq!(
        python_stderr
            .matches("[SpiderCam] Enter: next box; q: stop\n")
            .count(),
        3
    );
    assert_eq!(
        rust_stderr
            .matches("[SpiderCam] Enter: next box; q: stop\n")
            .count(),
        3
    );
    std::fs::remove_file(input).expect("cannot remove control input");
    std::fs::remove_dir(directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_directional_branch_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-directional-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("direction.dso");
    for up in [false, true] {
        for condition in ["true", "false", "n < 2", "n > 2"] {
            for missing in [false, true] {
                let (source, _, _) = common::directional_branch_source(up, condition, missing);
                std::fs::write(&path, source).expect("cannot write branch fixture");
                for args in MODES {
                    compare(
                        &python,
                        &prototype,
                        &path,
                        args,
                        args.contains(&"--spidercam-step")
                            .then_some(&b"\n\n\n\n\n"[..]),
                    );
                }
            }
        }
        let (source, _, _) = common::directional_branch_source(up, "true", true);
        std::fs::write(&path, source).expect("cannot write branch fixture");
        for input in [&b"\n\n\n\n"[..], &b"\n\n\n\nq\n"[..]] {
            compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                Some(input),
            );
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_branch_repair_diagnostics_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-branch-repair-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("repair.dso");
    for (condition, true_value, false_value) in [
        (true, "missing", "1 + 2"),
        (false, "missing", "1 + 2"),
        (true, "missing", "2"),
        (true, "value", "2"),
        (false, "missing", "2"),
    ] {
        let (source, _) = common::branch_repair_source(condition, true_value, false_value);
        std::fs::write(&path, source).expect("cannot write branch fixture");
        for args in MODES {
            compare(
                &python,
                &prototype,
                &path,
                args,
                args.contains(&"--spidercam-step")
                    .then_some(&b"\n\n\n\n\n\n\n\n\n\n"[..]),
            );
        }
    }
    let (source, _) = common::branch_repair_source(true, "missing", "2");
    std::fs::write(&path, source).expect("cannot write branch fixture");
    for input in [&b"\n\n\n\n"[..], &b"\n\n\n\nq\n"[..]] {
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(input),
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_close_match_suggestion_ranking_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-close-matches-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("suggestions.dso");
    let repeated_a = "a".repeat(199);
    let cases = [
        (
            "missing".to_string(),
            vec![
                "mising".to_string(),
                "missng".to_string(),
                "misssing".to_string(),
                "missing_value".to_string(),
                "missing_value2".to_string(),
            ],
            Some(vec![
                "misssing".to_string(),
                "missng".to_string(),
                "mising".to_string(),
            ]),
        ),
        (
            "abcdefghij".to_string(),
            vec![
                "abXcdYefghij".to_string(),
                "abcdefghix".to_string(),
                "abcxefghij".to_string(),
                "xxabcdefghij".to_string(),
            ],
            Some(vec![
                "xxabcdefghij".to_string(),
                "abXcdYefghij".to_string(),
                "abcxefghij".to_string(),
            ]),
        ),
        (
            "ab".to_string(),
            vec!["abc".to_string(), "a_b".to_string(), "acb".to_string()],
            Some(vec![
                "acb".to_string(),
                "abc".to_string(),
                "a_b".to_string(),
            ]),
        ),
        (
            "xaacbcaaaaabaabacbaa".to_string(),
            vec![
                "xaacbcaaaabbaabaabaa".to_string(),
                "xaacbcaaaaabaaaacaaa".to_string(),
            ],
            Some(vec![
                "xaacbcaaaabbaabaabaa".to_string(),
                "xaacbcaaaaabaaaacaaa".to_string(),
            ]),
        ),
        (
            "abcd".to_string(),
            vec!["abcdxy".to_string(), "abcdxyz".to_string()],
            Some(vec!["abcdxy".to_string()]),
        ),
        (
            format!("{repeated_a}x"),
            vec![
                format!("{repeated_a}y"),
                format!("b{repeated_a}"),
                format!("{}xy", "a".repeat(198)),
            ],
            Some(vec![
                format!("{}xy", "a".repeat(198)),
                format!("{repeated_a}y"),
            ]),
        ),
        ("a".to_string(), vec!["abc".to_string()], None),
    ];
    for (missing, candidates, expected) in cases {
        for reverse in [false, true] {
            let mut candidates = candidates.clone();
            if reverse {
                candidates.reverse();
            }
            let declarations = candidates
                .iter()
                .map(|name| format!("[web {name} = 0]→"))
                .collect::<String>();
            std::fs::write(
                &path,
                format!("[☕ = 0]\n[start]→{declarations}[chirp({missing})]→[end]\n"),
            )
            .unwrap();
            let output = compare(&python, &prototype, &path, &["run"], None);
            assert_eq!(
                output.status.code(),
                Some(1),
                "missing={missing} reverse={reverse}"
            );
            assert!(output.stdout.is_empty(), "missing={missing}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            let suggestion = expected.as_ref().map_or_else(
                || String::new(),
                |names| format!(" Did you mean: {}?", names.join(", ")),
            );
            assert!(
                stderr.ends_with(&format!(
                    "A later or unreachable assignment does not initialize it.{suggestion}\"\n"
                )),
                "missing={missing} reverse={reverse}: {stderr}"
            );
        }
    }
    for length in [199, 200, 201, 299, 300] {
        let popular = length / 100 + 1;
        let missing = format!("{}x", "a".repeat(length - 1));
        let candidates = [
            format!("{}y", "a".repeat(length - 1)),
            format!("b{}x", "a".repeat(length - 2)),
            format!("{}xy", "a".repeat(length - 2)),
            format!(
                "{}{}x",
                "a".repeat(popular),
                "b".repeat(length - popular - 1)
            ),
            format!(
                "{}{}x",
                "a".repeat(popular + 1),
                "b".repeat(length - popular - 2)
            ),
        ];
        let expected = [
            candidates[1].as_str(),
            candidates[2].as_str(),
            candidates[0].as_str(),
        ];
        for reverse in [false, true] {
            let mut declarations = candidates.to_vec();
            if reverse {
                declarations.reverse();
            }
            let declarations = declarations
                .iter()
                .map(|name| format!("[web {name} = 0]→"))
                .collect::<String>();
            std::fs::write(
                &path,
                format!("[☕ = 0]\n[start]→{declarations}[chirp({missing})]→[end]\n"),
            )
            .unwrap();
            let output = compare(&python, &prototype, &path, &["run"], None);
            assert_eq!(output.status.code(), Some(1), "length={length}");
            assert!(output.stdout.is_empty(), "length={length}");
            let stderr = String::from_utf8(output.stderr).unwrap();
            assert!(
                stderr.ends_with(&format!(
                    "A later or unreachable assignment does not initialize it. Did you mean: {}, {}, {}?\"\n",
                    expected[0], expected[1], expected[2]
                )),
                "length={length} reverse={reverse}: {stderr}"
            );
            let hint = stderr.split("  hint: ").nth(1).unwrap();
            assert!(!hint.contains(&candidates[3]), "length={length}");
            assert!(!hint.contains(&candidates[4]), "length={length}");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_loop_suggestions_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-loop-suggestions-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("suggestions.dso");
    let input = "\n".repeat(30);
    for cups in 0..=3 {
        for limit in 0..=3 {
            for threshold in 0..=2 {
                std::fs::write(
                    &path,
                    common::loop_suggestions_source(cups, limit, threshold).0,
                )
                .expect("cannot write suggestions fixture");
                for args in MODES {
                    compare(
                        &python,
                        &prototype,
                        &path,
                        args,
                        args.contains(&"--spidercam-step")
                            .then_some(input.as_bytes()),
                    );
                }
            }
        }
    }
    for (cups, threshold, steps) in [(1, 0, 8), (2, 1, 12)] {
        std::fs::write(&path, common::loop_suggestions_source(cups, 2, threshold).0)
            .expect("cannot write suggestions fixture");
        for input in ["\n".repeat(steps), format!("{}q\n", "\n".repeat(steps))] {
            compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                Some(input.as_bytes()),
            );
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_string_escapes_and_unicode_positions_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-strings-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("strings.dso");
    for &(literal, _) in common::STRING_CASES {
        for missing in [false, true] {
            let (source, _) = common::string_case_source(literal, missing);
            std::fs::write(&path, source).expect("cannot write string fixture");
            for args in MODES {
                let input = args.contains(&"--spidercam-step").then_some(&b"\n\n\n"[..]);
                compare(&python, &prototype, &path, args, input);
            }
            for input in [&b"\n\n"[..], &b"\n\nq\n"[..]] {
                compare(
                    &python,
                    &prototype,
                    &path,
                    &["run", "--spidercam-step"],
                    Some(input),
                );
            }
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_rounded_loop_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-rounded-loop-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("rounded_loop.dso");
    let step_input = "\n".repeat(30);
    for increment in [1, 5, 6, 10, 11] {
        for cups in 0..=4 {
            std::fs::write(&path, common::rounded_loop_source(cups, increment).0)
                .expect("cannot write rounded-loop fixture");
            for args in MODES {
                compare(
                    &python,
                    &prototype,
                    &path,
                    args,
                    args.contains(&"--spidercam-step")
                        .then_some(step_input.as_bytes()),
                );
            }
        }
    }
    std::fs::write(&path, common::rounded_loop_source(3, 5).0)
        .expect("cannot write rounded-loop fixture");
    for input in ["\n".repeat(5), format!("{}q\n", "\n".repeat(5))] {
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(input.as_bytes()),
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_rounding_across_digit_boundary_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-carry-rounding-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("carry.dso");
    for &(increment, suffix) in common::CARRY_ROUNDING_CASES {
        std::fs::write(&path, common::carry_rounding_source(increment)).unwrap();
        let (after, expected) = common::carry_rounding_expected(increment, suffix);
        for args in MODES {
            let input = "\n".repeat(20);
            let result = compare(
                &python,
                &prototype,
                &path,
                args,
                args.contains(&"--spidercam-step")
                    .then_some(input.as_bytes()),
            );
            assert_eq!(result.status.code(), Some(0), "{increment}: {args:?}");
            if args[0] == "run" {
                assert_eq!(result.stdout, expected.as_bytes(), "{increment}: {args:?}");
            } else if args[0] != "map" {
                assert!(result.stdout.is_empty(), "{increment}: {args:?}");
            }
        }
        for (input, value) in [("\n\n\nq\n", "9".repeat(34)), ("\n\n\n\nq\n", after)] {
            let result = compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                Some(input.as_bytes()),
            );
            assert_eq!(result.status.code(), Some(130), "{increment}: {input:?}");
            assert!(result.stdout.is_empty(), "{increment}: {input:?}");
            let stderr = String::from_utf8(result.stderr).unwrap();
            assert!(stderr.contains(&format!(
                "variables: {{[raw] \"a\"=[raw] \"{value}\", [raw] \"b\"=[raw] \"{}\"}}",
                "9".repeat(34)
            )));
            assert!(!stderr.contains(" finished "));
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_large_rounding_branch_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-large-rounding-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("rounded.dso");
    let input = "\n".repeat(30);
    for &(initial, increment, _) in common::LARGE_ROUNDING_CASES {
        std::fs::write(&path, common::large_rounding_source(initial, increment))
            .expect("cannot write rounding fixture");
        for args in MODES {
            compare(
                &python,
                &prototype,
                &path,
                args,
                args.contains(&"--spidercam-step")
                    .then_some(input.as_bytes()),
            );
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_loop_branch_missing_variable_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let original = std::fs::read_to_string(root.join("tests/fixtures/loop_branch.dso"))
        .expect("cannot read loop-branch fixture");
    for needle in ["[☕ = 3]", "while (n < 3)", "if (n < 2)", "[chirp(99)]"] {
        assert_eq!(original.matches(needle).count(), 1, "{needle}");
    }
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-loop-missing-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("loop_branch.dso");
    let step_input = "\n".repeat(30);
    for limit in 0..=3 {
        for threshold in 0..=3 {
            for cups in 0..=4 {
                let source = original
                    .replace("[☕ = 3]", &format!("[☕ = {cups}]"))
                    .replace("while (n < 3)", &format!("while (n < {limit})"))
                    .replace("if (n < 2)", &format!("if (n < {threshold})"))
                    .replace("[chirp(99)]", "[chirp(missing)]");
                std::fs::write(&path, source).expect("cannot write loop-branch fixture");
                for args in MODES {
                    let input = args
                        .contains(&"--spidercam-step")
                        .then_some(step_input.as_bytes());
                    compare(&python, &prototype, &path, args, input);
                }
            }
        }
    }
    std::fs::write(&path, original.replace("[chirp(99)]", "[chirp(missing)]"))
        .expect("cannot write loop-branch fixture");
    for input in ["\n".repeat(12), format!("{}q\n", "\n".repeat(12))] {
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(input.as_bytes()),
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_conditional_inside_loop_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let original = std::fs::read_to_string(root.join("tests/fixtures/loop_branch.dso"))
        .expect("cannot read loop-branch fixture");
    assert_eq!(original.matches("[☕ = 3]").count(), 1);
    assert_eq!(original.matches("while (n < 3)").count(), 1);
    assert_eq!(original.matches("if (n < 2)").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-loop-branch-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("loop_branch.dso");
    let step_input = "\n".repeat(30);
    for limit in 0..=3 {
        for threshold in 0..=3 {
            for cups in 0..=4 {
                let source = original
                    .replace("[☕ = 3]", &format!("[☕ = {cups}]"))
                    .replace("while (n < 3)", &format!("while (n < {limit})"))
                    .replace("if (n < 2)", &format!("if (n < {threshold})"));
                std::fs::write(&path, source).expect("cannot write loop-branch fixture");
                for args in MODES {
                    let input = args
                        .contains(&"--spidercam-step")
                        .then_some(step_input.as_bytes());
                    compare(&python, &prototype, &path, args, input);
                }
            }
        }
    }
    std::fs::write(&path, &original).expect("cannot write loop-branch fixture");
    for input in ["\n".repeat(7), format!("{}q\n", "\n".repeat(7))] {
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(input.as_bytes()),
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_repeated_nested_loops_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let original = std::fs::read_to_string(root.join("tests/fixtures/nested_repeat.dso"))
        .expect("cannot read repeated nested-loop fixture");
    assert_eq!(original.matches("[☕ = 6]").count(), 1);
    assert_eq!(original.matches("i < 2").count(), 1);
    assert_eq!(original.matches("j < 2").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-nested-repeat-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("nested.dso");
    let step_input = "\n".repeat(40);
    for outer in 0..=2 {
        for inner in 0..=2 {
            for cups in 0..=7 {
                let source = original
                    .replace("[☕ = 6]", &format!("[☕ = {cups}]"))
                    .replace("i < 2", &format!("i < {outer}"))
                    .replace("j < 2", &format!("j < {inner}"));
                std::fs::write(&path, source).expect("cannot write nested-loop fixture");
                for args in MODES {
                    let input = args
                        .contains(&"--spidercam-step")
                        .then_some(step_input.as_bytes());
                    compare(&python, &prototype, &path, args, input);
                }
            }
        }
    }
    std::fs::write(&path, &original).expect("cannot write nested-loop fixture");
    for input in ["\n".repeat(14), format!("{}q\n", "\n".repeat(14))] {
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(input.as_bytes()),
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_nested_caffeine_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let original = std::fs::read_to_string(root.join("tests/fixtures/nested_caffeine.dso"))
        .expect("cannot read nested-caffeine fixture");
    assert_eq!(original.matches("[☕ = 0]").count(), 1);
    assert_eq!(original.matches("0 < 1").count(), 1);
    assert_eq!(original.matches("n < 2").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-nested-caffeine-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("nested.dso");
    for outer in 0..=1 {
        for limit in 0..=2 {
            for cups in 0..=3 {
                let source = original
                    .replace("[☕ = 0]", &format!("[☕ = {cups}]"))
                    .replace("0 < 1", &format!("0 < {outer}"))
                    .replace("n < 2", &format!("n < {limit}"));
                std::fs::write(&path, source).expect("cannot write nested-loop fixture");
                for args in MODES {
                    let input = args
                        .contains(&"--spidercam-step")
                        .then_some(&b"\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n"[..]);
                    compare(&python, &prototype, &path, args, input);
                }
                compare(
                    &python,
                    &prototype,
                    &path,
                    &["run", "--spidercam-step"],
                    None,
                );
            }
        }
    }
    std::fs::write(&path, original.replace("[☕ = 0]", "[☕ = 3]"))
        .expect("cannot write nested-loop fixture");
    for input in [&b"\n\n\n\n\n"[..], &b"\n\n\n\n\nq\n"[..]] {
        compare(
            &python,
            &prototype,
            &path,
            &["run", "--spidercam-step"],
            Some(input),
        );
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_many_sequential_loops_share_caffeine_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-many-loops-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("loops.dso");
    for cups in [0, 1, 10, 19, 20, 21] {
        std::fs::write(&path, common::many_sequential_loops_source(20, cups)).unwrap();
        let expected: String = (1..=cups.min(20)).map(|n| format!("{n}\n")).collect();
        for args in MODES {
            let steps = "\n".repeat(100);
            let input = args
                .contains(&"--spidercam-step")
                .then_some(steps.as_bytes());
            let result = compare(&python, &prototype, &path, args, input);
            let running = args[0] == "run";
            let failed = running && cups < 20;
            assert_eq!(
                result.status.code(),
                Some(if failed { 1 } else { 0 }),
                "{cups}: {args:?}"
            );
            if running {
                assert_eq!(result.stdout, expected.as_bytes(), "{cups}: {args:?}");
            } else if args[0] != "map" {
                assert!(result.stdout.is_empty(), "{cups}: {args:?}");
            }
            if running && args.contains(&"--spidercam") {
                let stderr = String::from_utf8(result.stderr).unwrap();
                assert_eq!(stderr.contains(" finished "), !failed, "{cups}");
                if !failed {
                    assert!(
                        stderr.lines().any(|line| line.contains(" finished ")
                            && line.contains(&format!("caffeine={}]", cups - 20))),
                        "{cups}"
                    );
                    assert!(
                        stderr.contains("variables: {[raw] \"n\"=[raw] \"20\"}"),
                        "{cups}"
                    );
                }
            }
        }
        if cups < 20 {
            let steps = "\n".repeat(2 + 4 * cups) + "q\n";
            let result = compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                Some(steps.as_bytes()),
            );
            assert_eq!(result.status.code(), Some(130), "{cups}");
            assert_eq!(result.stdout, expected.as_bytes(), "{cups}");
            let stderr = String::from_utf8(result.stderr).unwrap();
            assert!(
                stderr.contains(&format!(">>[while (n < {})]<<", cups + 1)),
                "{cups}"
            );
            assert!(stderr.contains("caffeine=0]"), "{cups}");
            assert!(
                stderr.contains(&format!("variables: {{[raw] \"n\"=[raw] \"{cups}\"}}")),
                "{cups}"
            );
            assert!(!stderr.contains("caffeine exhausted"), "{cups}");
            assert!(!stderr.contains(" finished "), "{cups}");
        }
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_sequential_loops_share_caffeine_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let original = std::fs::read_to_string(root.join("tests/fixtures/loops_shared.dso"))
        .expect("cannot read shared-caffeine fixture");
    assert_eq!(original.matches("[☕ = 0]").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-shared-caffeine-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("loops.dso");
    for cups in 0..=5 {
        std::fs::write(
            &path,
            original.replace("[☕ = 0]", &format!("[☕ = {cups}]")),
        )
        .expect("cannot write loop fixture");
        for args in MODES {
            let input = args
                .contains(&"--spidercam-step")
                .then_some(&b"\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n"[..]);
            compare(&python, &prototype, &path, args, input);
        }
        for input in [
            None,
            Some(&b"\n\n\n\n\n\n\n\n\n\n\n"[..]),
            Some(&b"\n\n\n\n\n\n\n\n\n\n\nq\n"[..]),
        ] {
            compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                input,
            );
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}

#[test]
#[ignore = "optional Python comparison; set DRUNKSPIDER_PYTHON if python3 is not the desired interpreter"]
fn python_loop_caffeine_boundary_parity() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let prototype = root.join("../drunkspider-prototype/drunkspider.py");
    let python = std::env::var_os("DRUNKSPIDER_PYTHON").unwrap_or_else(|| "python3".into());
    let original = std::fs::read_to_string(root.join("tests/fixtures/loop_zero.dso"))
        .expect("cannot read zero-caffeine fixture");
    assert_eq!(original.matches("[☕ = 0]").count(), 1);
    assert_eq!(original.matches("count < 0").count(), 1);
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let directory = std::env::temp_dir().join(format!(
        "drunkspider-parity-caffeine-{}-{unique}",
        std::process::id()
    ));
    std::fs::create_dir(&directory).expect("cannot create parity fixture directory");
    let path = directory.join("loop.dso");
    for cups in 0..=3 {
        for limit in 0..=3 {
            let source = original
                .replace("[☕ = 0]", &format!("[☕ = {cups}]"))
                .replace("count < 0", &format!("count < {limit}"));
            std::fs::write(&path, source).expect("cannot write loop fixture");
            for args in MODES {
                let input = if args.contains(&"--spidercam-step") {
                    Some(&b"\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n"[..])
                } else {
                    None
                };
                compare(&python, &prototype, &path, args, input);
            }
            compare(
                &python,
                &prototype,
                &path,
                &["run", "--spidercam-step"],
                None,
            );
            if cups > 0 && limit > 0 {
                for input in [&b"\n\n\n\n"[..], &b"\n\n\n\nq\n"[..]] {
                    compare(
                        &python,
                        &prototype,
                        &path,
                        &["run", "--spidercam-step"],
                        Some(input),
                    );
                }
            }
        }
    }
    for cups in 0..=1 {
        let source = original
            .replace("[☕ = 0]", &format!("[☕ = {cups}]"))
            .replace("count < 0", "count < x");
        std::fs::write(&path, source).expect("cannot write loop fixture");
        for args in MODES {
            let input = args.contains(&"--spidercam-step").then_some(&b"\n\n\n"[..]);
            compare(&python, &prototype, &path, args, input);
        }
    }
    std::fs::remove_file(&path).expect("cannot remove parity fixture");
    std::fs::remove_dir(&directory).expect("cannot remove parity fixture directory");
}
