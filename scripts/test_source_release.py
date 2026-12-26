import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import source_release
from scripts.source_release import (
    INCLUDED_FILES,
    ROOT_FILES,
    SOURCE_ARCHIVE_REQUIRED_FILES,
    UNICODE_DATA_DISTRIBUTION_FILES,
    create_archive,
    release_notes_filename,
)
from scripts.source_release import source_verification_environment, source_verification_report, verify_markdown_links, verify_source_display_sample, verify_source_report, verify_source_versions


class SourceArchiveUnicodeDataTests(unittest.TestCase):
    def test_archive_contains_required_release_content_and_unicode_data(self) -> None:
        file_paths = sorted(
            ROOT_FILES
            | INCLUDED_FILES
            | {
                release_notes_filename("v0.3.0"),
                "RELEASE_NOTES_v0.2.0.md",
            }
            | {
                "scripts/test_release_bundle.py",
                "scripts/test_source_release.py",
                "scripts/test_verify_offline.py",
                "scripts/verify_offline.py",
                "compat-tests/run.py",
                "compat-tests/materials/hello.dso",
                "drunkspider-prototype/examples/display-spider.dso",
                "drunkspider-rust-experiment/examples/for_loop.dso",
            }
            | {
                f"unicode-data/18.0.0/{filename}"
                for filename in UNICODE_DATA_DISTRIBUTION_FILES
            }
        )
        snapshot_buffer = io.BytesIO()
        with tarfile.open(fileobj=snapshot_buffer, mode="w") as snapshot_archive:
            for path in file_paths:
                content = path.encode("utf-8")
                member = tarfile.TarInfo(path)
                member.size = len(content)
                snapshot_archive.addfile(member, io.BytesIO(content))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(source_release, "ROOT", root), patch.object(
                source_release,
                "source_verification_environment",
                return_value={"python": "test"},
            ):
                output = create_archive("v0.3.0", "test-commit", snapshot_buffer.getvalue())

            expected_members = {
                f"drunkspider-v0.3.0-source/unicode-data/18.0.0/{filename}"
                for filename in UNICODE_DATA_DISTRIBUTION_FILES
            }
            expected_members.update(
                {
                    "drunkspider-v0.3.0-source/RELEASE_NOTES_v0.3.0.md",
                    "drunkspider-v0.3.0-source/scripts/test_release_bundle.py",
                    "drunkspider-v0.3.0-source/scripts/verify_offline.py",
                    "drunkspider-v0.3.0-source/drunkspider-prototype/examples/display-spider.dso",
                    "drunkspider-v0.3.0-source/drunkspider-prototype/requirements-experimental-functions.txt",
                    "drunkspider-v0.3.0-source/drunkspider-rust-experiment/examples/for_loop.dso",
                    "drunkspider-v0.3.0-source/drunkspider-v0.3.0-verification.txt",
                }
            )
            with tarfile.open(output, mode="r:gz") as archive:
                members = {member.name for member in archive.getmembers()}
                self.assertTrue(expected_members.issubset(members))
                self.assertIn("drunkspider-v0.3.0-source/RELEASE_NOTES_v0.2.0.md", members)
                for name in expected_members:
                    extracted = archive.extractfile(name)
                    self.assertIsNotNone(extracted)
                    assert extracted is not None
                    with extracted:
                        content = extracted.read()
                    relative_path = name.removeprefix("drunkspider-v0.3.0-source/")
                    if name.endswith("-verification.txt"):
                        self.assertIn(b"archive-kind: source", content)
                    elif name.startswith("drunkspider-v0.2.0-source/unicode-data/"):
                        self.assertEqual(content, relative_path.encode("utf-8"))

    def test_archive_rejects_missing_required_asset_before_creating_output(self) -> None:
        missing_asset = "drunkspider-prototype/examples/display-spider.dso"
        file_paths = sorted(
            (SOURCE_ARCHIVE_REQUIRED_FILES | {release_notes_filename("v0.3.0")})
            - {missing_asset}
        )
        snapshot_buffer = io.BytesIO()
        with tarfile.open(fileobj=snapshot_buffer, mode="w:") as snapshot_archive:
            for path in file_paths:
                content = path.encode("utf-8")
                member = tarfile.TarInfo(path)
                member.size = len(content)
                snapshot_archive.addfile(member, io.BytesIO(content))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(source_release, "ROOT", root):
                with self.assertRaisesRegex(ValueError, missing_asset):
                    create_archive("v0.3.0", "test-commit", snapshot_buffer.getvalue())

            self.assertFalse((root / "dist").exists())


class SourceVerificationEnvironmentTests(unittest.TestCase):
    def test_environment_info_contains_required_labels(self) -> None:
        info = source_verification_environment("python3")
        for key in ("platform", "python", "rustc", "cargo", "architecture", "unicode-data"):
            self.assertIn(key, info)
            self.assertTrue(info[key])

    def test_environment_info_redacts_custom_unicode_data_path(self) -> None:
        private_path = "/private/host/unicode-data"
        with patch.dict("os.environ", {"DRUNKSPIDER_UNICODE_DATA": private_path}):
            info = source_verification_environment("python3")
        self.assertEqual(info["unicode-data"], "custom path configured (redacted)")
        self.assertNotIn(private_path, repr(info))


class VerifySourceVersionTests(unittest.TestCase):
    def test_python_and_rust_version_match(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            python_dir = root / "drunkspider-prototype"
            rust_dir = root / "drunkspider-rust-experiment"
            python_dir.mkdir()
            rust_dir.mkdir()
            python_cli = python_dir / "drunkspider.py"
            python_cli.write_text("print('DrunkSpider 0.1-preview' + chr(10) + 'display Unicode 18.0.0 (experimental)')\n", encoding="utf-8")
            (rust_dir / "Cargo.toml").write_text('[package]\nname="drunkspider-rust-experiment"\nversion="0.2.0"\n', encoding="utf-8")
            rust = rust_dir / "drunkspider"
            rust.write_text("#!/bin/sh\necho 'DrunkSpider 0.2.0'\necho 'display Unicode 18.0.0 (experimental)'\n", encoding="utf-8")
            rust.chmod(0o755)
            verify_source_versions(root, "python3", rust)


    def test_python_version_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            python_dir = root / "drunkspider-prototype"
            python_dir.mkdir()
            python_cli = python_dir / "drunkspider.py"
            python_cli.write_text("print('DrunkSpider wrong' + chr(10) + 'display Unicode 18.0.0 (experimental)')\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Python --version output mismatch"):
                verify_source_versions(root, "python3", None)

    def test_cargo_version_mismatch_is_rejected_for_archive_tag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            python_dir = root / "drunkspider-prototype"
            rust_dir = root / "drunkspider-rust-experiment"
            python_dir.mkdir()
            rust_dir.mkdir()
            python_cli = python_dir / "drunkspider.py"
            python_cli.write_text("print('DrunkSpider 0.1-preview' + chr(10) + 'display Unicode 18.0.0 (experimental)')\n", encoding="utf-8")
            (rust_dir / "Cargo.toml").write_text('[package]\nname="drunkspider-rust-experiment"\nversion="9.9.9"\n', encoding="utf-8")
            rust = rust_dir / "drunkspider"
            rust.write_text("#!/bin/sh\necho 'DrunkSpider 9.9.9'\necho 'display Unicode 18.0.0 (experimental)'\n", encoding="utf-8")
            rust.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "Cargo.toml version mismatch"):
                verify_source_versions(root, "python3", rust, "v0.2.0")

class SourceVerificationReportTests(unittest.TestCase):
    def test_report_contains_version_and_checklist(self) -> None:
        report = source_verification_report("v0.2.0").decode("utf-8")
        self.assertIn("DrunkSpider source verification report", report)
        self.assertIn("version: v0.2.0", report)
        self.assertIn("compatibility-corpus", report)
        self.assertIn("network-namespace-probe-timeout-test: covered", report)
        report_with_environment = source_verification_report(
            "v0.2.0", {"platform": "test-platform", "python": "test-python"}, "failure test passed"
        ).decode("utf-8")
        self.assertIn("platform: test-platform", report_with_environment)
        self.assertIn("python: test-python", report_with_environment)
        self.assertIn("network-namespace-probe-timeout-status: failure test passed", report_with_environment)

    def test_source_report_is_required_and_complete(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "drunkspider-v0.2.0-verification.txt").write_text(
                source_verification_report("v0.2.0").decode("utf-8"),
                encoding="utf-8",
            )
            verify_source_report(root, "v0.2.0")
            (root / "drunkspider-v0.2.0-verification.txt").write_text(
                source_verification_report("v0.2.0").decode("utf-8").replace(
                    "network-namespace-probe-timeout-status:", "network-namespace-probe-timeout-state:", 1
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "source verification report is incomplete"):
                verify_source_report(root, "v0.2.0")
            (root / "drunkspider-v0.2.0-verification.txt").write_text("incomplete", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "source verification report is incomplete"):
                verify_source_report(root, "v0.2.0")


class VerifySourceDisplaySampleTests(unittest.TestCase):
    def test_rejects_wrong_release_sample_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sample = root / "drunkspider-prototype" / "examples" / "display-spider.dso"
            sample.parent.mkdir(parents=True)
            sample.write_text("wrong", encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_source_display_sample(root, "python3", None)


class VerifySourceUnicodeDataTests(unittest.TestCase):
    def test_missing_bundled_unicode_data_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sample = root / "drunkspider-prototype" / "examples" / "display-spider.dso"
            sample.parent.mkdir(parents=True)
            sample.write_text('[☕ = 0]\n[start]→[chirp("🕷️")]\n                    ↓\n                    [end]\n', encoding="utf-8")
            with self.assertRaisesRegex(
                RuntimeError,
                "bundled Unicode data directory not found",
            ):
                verify_source_display_sample(root, "python3", None)


class VerifyMarkdownLinksTests(unittest.TestCase):
    def test_accepts_existing_local_external_and_anchor_links(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text(
                "[local](guide.md)\n"
                "[external](https://example.invalid/guide)\n"
                "[section](#usage)\n",
                encoding="utf-8",
            )
            (root / "guide.md").write_text("# Guide\n", encoding="utf-8")

            self.assertEqual(verify_markdown_links(root), 1)

    def test_rejects_missing_local_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text(
                "[missing](missing.md)\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, r"README\.md:1 -> missing\.md"):
                verify_markdown_links(root)

    def test_rejects_target_outside_archive_even_if_it_exists(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "archive"
            root.mkdir()
            (base / "outside.md").write_text("# Outside\n", encoding="utf-8")
            (root / "README.md").write_text(
                "[outside](../outside.md)\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "outside source archive"):
                verify_markdown_links(root)


if __name__ == "__main__":
    unittest.main()
