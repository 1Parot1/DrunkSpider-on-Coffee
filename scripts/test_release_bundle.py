import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.release_bundle import (
    UNICODE_DATA_DIRECTORY,
    UNICODE_DATA_FILES,
    create_binary_archive,
    extract_binary,
    release_build_environment,
    verify_binary_display_sample,
    verify_binary_version,
)
from scripts.verify_offline import verify_offline


ROOT = Path(__file__).resolve().parent.parent
RUST_BINARY = ROOT / "drunkspider-rust-experiment" / "target" / "debug" / "drunkspider-rust-experiment"
EXPECTED = '[☕ = 0]\n[start]→[chirp("🕷️")]\n                    ↓\n                    [end]\n'


class ReleaseBuildEnvironmentTests(unittest.TestCase):
    def test_build_flags_remap_home_and_preserve_existing_flags(self) -> None:
        with patch.dict("os.environ", {"RUSTFLAGS": "-C debuginfo=0"}, clear=True):
            environment = release_build_environment()

        flags = environment["CARGO_ENCODED_RUSTFLAGS"].split("\x1f")
        self.assertIn("-C", flags)
        self.assertIn("debuginfo=0", flags)
        self.assertIn(f"--remap-path-prefix={Path.home()}=~", flags)

    def test_existing_encoded_flags_are_preserved(self) -> None:
        with patch.dict(
            "os.environ",
            {"CARGO_ENCODED_RUSTFLAGS": "-C\x1fopt-level=1"},
            clear=True,
        ):
            environment = release_build_environment()

        flags = environment["CARGO_ENCODED_RUSTFLAGS"].split("\x1f")
        self.assertIn("-C", flags)
        self.assertIn("opt-level=1", flags)
        self.assertIn(f"--remap-path-prefix={Path.home()}=~", flags)


class VersionConsistencyTests(unittest.TestCase):
    def test_cargo_package_version_matches_release_tag(self) -> None:
        from scripts.release_bundle import verify_cargo_version
        verify_cargo_version("v0.4.0")

    def test_cargo_package_version_rejects_wrong_tag(self) -> None:
        from scripts.release_bundle import verify_cargo_version
        with self.assertRaises(ValueError):
            verify_cargo_version("v9.9.9")


class BinaryVersionTests(unittest.TestCase):
    def test_real_binary_version_matches_release(self) -> None:
        from scripts.release_bundle import verify_binary_version
        if RUST_BINARY.is_file():
            verify_binary_version(RUST_BINARY, "v0.4.0")

    def test_wrong_expected_release_version_is_rejected(self) -> None:
        from scripts.release_bundle import verify_binary_version
        if RUST_BINARY.is_file():
            with self.assertRaises(ValueError):
                verify_binary_version(RUST_BINARY, "v9.9.9")


class VerificationReportTests(unittest.TestCase):
    def test_failure_status_is_appended_to_report(self) -> None:
        from scripts.release_bundle import ROOT, append_verification_failure, append_verification_status
        with unittest.mock.patch("scripts.release_bundle.ROOT", Path(tempfile.gettempdir())):
            report = append_verification_failure("v0.2.0", ValueError("bad archive"))
            text = report.read_text(encoding="utf-8")
            self.assertIn("status: failed", text)
            self.assertIn("failure: ValueError: bad archive", text)
            self.assertIn("completed-at:", text)

            report = append_verification_status("v0.2.0", "passed")
            text = report.read_text(encoding="utf-8")
            self.assertIn("status: passed", text)
            self.assertNotIn("status: failed", text)
            self.assertNotIn("failure:", text)
            report.unlink(missing_ok=True)

    def test_report_contains_version_target_and_environment(self) -> None:
        from scripts.release_bundle import write_verification_report
        with tempfile.TemporaryDirectory() as temporary:
            report = write_verification_report(
                "v0.2.0",
                "x86_64-unknown-linux-gnu",
                "python3",
                Path(temporary) / "verification.txt",
                unicode_status="passed (check/run; 8 required files)",
                timeout_status="failure test passed",
            )
            text = report.read_text(encoding="utf-8")
            self.assertIn("DrunkSpider verification report", text)
            self.assertIn("version: v0.2.0", text)
            self.assertIn("target: x86_64-unknown-linux-gnu", text)
            self.assertIn("platform:", text)
            self.assertIn("network-namespace-probe-timeout-test: covered (5 seconds; TimeoutExpired => failure)", text)
            self.assertIn("unicode-display-sample-status: passed", text)
            self.assertIn("unicode-display-sample: passed (check/run; 8 required files)", text)
            self.assertIn("network-namespace-probe-timeout-status: failure test passed", text)

    def test_report_redacts_unicode_data_paths(self) -> None:
        from scripts.release_bundle import ROOT, write_verification_report
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data_root = root / UNICODE_DATA_DIRECTORY
            data_root.mkdir(parents=True)
            for filename in UNICODE_DATA_FILES:
                (data_root / filename).write_text("", encoding="utf-8")

            with patch("scripts.release_bundle.ROOT", root), patch.dict(
                "os.environ", {"DRUNKSPIDER_UNICODE_DATA": ""}
            ):
                report = write_verification_report(
                    "v0.4.0",
                    "x86_64-unknown-linux-gnu",
                    "python3",
                    root / "verification.txt",
                )
                text = report.read_text(encoding="utf-8")

        self.assertIn("unicode-data: bundled unicode-data/18.0.0", text)
        self.assertIn(
            "unicode-display-sample: configured (bundled unicode-data/18.0.0); 8 required files",
            text,
        )
        self.assertNotIn(temporary, text)


class VerificationEnvironmentTests(unittest.TestCase):
    def test_environment_info_contains_required_labels(self) -> None:
        from scripts.release_bundle import verification_environment_info
        info = verification_environment_info("python3", "x86_64-unknown-linux-gnu")
        for key in ("platform", "python", "rustc", "cargo", "target", "architecture", "unicode-data"):
            self.assertIn(key, info)
            self.assertTrue(info[key])

    def test_environment_info_redacts_custom_unicode_data_path(self) -> None:
        from scripts.release_bundle import verification_environment_info
        private_path = "/private/host/unicode-data"
        with patch.dict("os.environ", {"DRUNKSPIDER_UNICODE_DATA": private_path}):
            info = verification_environment_info("python3", "x86_64-unknown-linux-gnu")
        self.assertEqual(info["unicode-data"], "custom path configured (redacted)")
        self.assertNotIn(private_path, repr(info))


class BinaryDisplaySampleTests(unittest.TestCase):
    @unittest.skipUnless(RUST_BINARY.is_file(), "Rust debug binary not built")
    def test_accepts_exact_sample_and_display_check_run_from_bundled_data(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "drunkspider"
            shutil.copyfile(RUST_BINARY, executable)
            executable.chmod(0o755)
            (root / "display-spider.dso").write_text(EXPECTED, encoding="utf-8")
            shutil.copytree(
                ROOT / UNICODE_DATA_DIRECTORY,
                root / UNICODE_DATA_DIRECTORY,
            )
            verify_binary_display_sample(executable, root)

    def test_rejects_wrong_sample_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "drunkspider"
            if RUST_BINARY.is_file():
                shutil.copyfile(RUST_BINARY, executable)
                executable.chmod(0o755)
            (root / "display-spider.dso").write_text("wrong", encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_binary_display_sample(executable, root)


class BinaryArchiveUnicodeDataTests(unittest.TestCase):
    def test_archive_contains_all_bundled_unicode_files_and_license(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "LICENSE").write_bytes((ROOT / "LICENSE").read_bytes())
            sample = root / "drunkspider-prototype" / "examples" / "display-spider.dso"
            sample.parent.mkdir(parents=True)
            sample.write_text(EXPECTED, encoding="utf-8")
            shutil.copytree(ROOT / UNICODE_DATA_DIRECTORY, root / UNICODE_DATA_DIRECTORY)
            binary = root / "drunkspider"
            binary.write_bytes(b"test executable")
            binary.chmod(0o755)

            with patch("scripts.release_bundle.ROOT", root), patch(
                "scripts.release_bundle.glibc_symbol_floor",
                return_value="2.34",
            ):
                archive_path = create_binary_archive("v0.2.0", "test-target", binary)

            destination = root / "extracted"
            executable = extract_binary(
                archive_path,
                destination,
                archive_path.name.removesuffix(".tar.gz"),
            )
            data_root = executable.parent / UNICODE_DATA_DIRECTORY
            self.assertEqual((data_root / "LICENSE.txt").read_bytes(), (ROOT / UNICODE_DATA_DIRECTORY / "LICENSE.txt").read_bytes())
            self.assertTrue(all((data_root / filename).is_file() for filename in UNICODE_DATA_FILES))

    @unittest.skipUnless(RUST_BINARY.is_file(), "Rust debug binary not built")
    def test_created_archive_runs_from_another_directory_and_through_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "release-root"
            root.mkdir()
            (root / "LICENSE").write_bytes((ROOT / "LICENSE").read_bytes())
            sample = root / "drunkspider-prototype" / "examples" / "display-spider.dso"
            sample.parent.mkdir(parents=True)
            sample.write_text(EXPECTED, encoding="utf-8")
            shutil.copytree(
                ROOT / UNICODE_DATA_DIRECTORY,
                root / UNICODE_DATA_DIRECTORY,
            )

            with patch("scripts.release_bundle.ROOT", root), patch(
                "scripts.release_bundle.glibc_symbol_floor",
                return_value="2.34",
            ):
                archive_path = create_binary_archive(
                    "v0.4.0", "test-target", RUST_BINARY
                )

            executable = extract_binary(
                archive_path,
                Path(temporary) / "extracted",
                archive_path.name.removesuffix(".tar.gz"),
            )
            verify_binary_version(executable, "v0.4.0")
            verify_offline(
                ROOT / "drunkspider-prototype" / "drunkspider.py",
                executable,
                ROOT / "compat-tests" / "materials" / "hello.dso",
                display_source=ROOT
                / "drunkspider-prototype"
                / "examples"
                / "display-spider.dso",
            )


if __name__ == "__main__":
    unittest.main()
