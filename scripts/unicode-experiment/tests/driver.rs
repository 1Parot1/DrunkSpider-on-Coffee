use std::io::Write;
use std::process::{Command, Stdio};

const DRIVER: &str = env!("CARGO_BIN_EXE_drunkspider-grapheme-experiment");

#[test]
fn versions_identify_each_engine_and_reject_invalid_arguments() {
    for (args, expected) in [
        (vec!["--version"], "icu_segmenter 2.4.0 engine=default\n"),
        (
            vec!["--version", "--neo"],
            "icu_segmenter 2.4.0 engine=neo\n",
        ),
    ] {
        let output = Command::new(DRIVER).args(args).output().unwrap();
        assert!(output.status.success());
        assert_eq!(output.stdout, expected.as_bytes());
    }
    for args in [vec!["--unknown"], vec!["--neo", "--version"]] {
        let output = Command::new(DRIVER).args(args).output().unwrap();
        assert!(!output.status.success());
        assert!(output.stdout.is_empty());
    }
}

#[test]
fn selected_engine_controls_segmentation() {
    for (args, expected) in [(vec![], "0,1,2\n"), (vec!["--neo"], "0,2\n")] {
        let mut child = Command::new(DRIVER)
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(b"094D 0915\n")
            .unwrap();
        let output = child.wait_with_output().unwrap();
        assert!(output.status.success());
        assert_eq!(output.stdout, expected.as_bytes());
    }
}
