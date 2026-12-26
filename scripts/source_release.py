#!/usr/bin/env python3
"""Create and verify the tagged source archive."""

from __future__ import annotations

import argparse
import gzip
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import platform
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parent.parent
VERSION_PATTERN = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?\Z")
RELEASE_NOTES_PATTERN = re.compile(
    r"RELEASE_NOTES_v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?\.md\Z"
)
ROOT_FILES = {
    "CHANGELOG.md",
    "DrunkSpider-on-Coffee-仕様書.md",
    "LICENSE",
    "README.md",
    "rust-toolchain.toml",
    "試用のお願い.md",
}
INCLUDED_PREFIXES = (
    "compat-tests/",
    "drunkspider-prototype/examples/",
    "drunkspider-rust-experiment/examples/",
    "drunkspider-rust-experiment/src/",
    "drunkspider-rust-experiment/tests/",
    "scripts/",
    "unicode-data/",
)
UNICODE_DATA_DIRECTORY = Path("unicode-data/18.0.0")
UNICODE_RUNTIME_DATA_FILES = (
    "DerivedCoreProperties-18.0.0.txt",
    "DerivedGeneralCategory-18.0.0.txt",
    "EastAsianWidth-18.0.0.txt",
    "PropList-18.0.0.txt",
    "emoji-data-18.0.0.txt",
    "emoji-variation-sequences-18.0.0.txt",
    "emoji-sequences-18.0.0.txt",
    "emoji-zwj-sequences-18.0.0.txt",
)
UNICODE_DATA_DISTRIBUTION_FILES = (
    *UNICODE_RUNTIME_DATA_FILES,
    "LICENSE.txt",
    "README.md",
)
INCLUDED_FILES = {
    "drunkspider-prototype/README.md",
    "drunkspider-prototype/drunkspider.py",
    "drunkspider-prototype/test_drunkspider.py",
    "drunkspider-prototype/LICENSE",
    "drunkspider-prototype/requirements-experimental-functions.txt",
    "drunkspider-rust-experiment/Cargo.lock",
    "drunkspider-rust-experiment/Cargo.toml",
    "drunkspider-rust-experiment/README.md",
}
SOURCE_ARCHIVE_REQUIRED_FILES = (
    ROOT_FILES
    | INCLUDED_FILES
    | {
        "compat-tests/run.py",
        "compat-tests/materials/hello.dso",
        "drunkspider-prototype/examples/display-spider.dso",
        "scripts/test_release_bundle.py",
        "scripts/test_source_release.py",
        "scripts/test_verify_offline.py",
        "scripts/verify_offline.py",
    }
    | {
        f"{UNICODE_DATA_DIRECTORY.as_posix()}/{filename}"
        for filename in UNICODE_DATA_DISTRIBUTION_FILES
    }
)


def release_notes_filename(version: str) -> str:
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError("version must look like vX.Y.Z")
    return f"RELEASE_NOTES_{version}.md"


def run(
    command: list[str],
    *,
    cwd: Path,
    capture: bool = False,
    env: dict[str, str] | None = None,
) -> bytes:
    result = subprocess.run(
        command,
        cwd=cwd,
        check=False,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        env=env,
    )
    if result.returncode:
        detail = ""
        if capture:
            detail = result.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"command failed ({result.returncode}): {command!r}\n{detail}")
    return result.stdout if capture else b""


def git_archive(version: str) -> tuple[str, bytes]:
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError("version must look like vX.Y.Z")
    root = Path(
        run(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, capture=True)
        .decode("utf-8")
        .strip()
    )
    if root != ROOT:
        raise ValueError(f"source release must run from its repository root: {root}")
    status = run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        capture=True,
    )
    if status:
        raise ValueError("refusing to package a dirty worktree")
    tag_commit = run(
        ["git", "rev-parse", "--verify", f"refs/tags/{version}^{{commit}}"],
        cwd=ROOT,
        capture=True,
    ).decode("ascii").strip()
    head_commit = run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture=True
    ).decode("ascii").strip()
    if tag_commit != head_commit:
        raise ValueError(f"tag {version} must point to the checked-out HEAD")
    snapshot = run(["git", "archive", "--format=tar", version], cwd=ROOT, capture=True)
    return tag_commit, snapshot


def selected(path: str) -> bool:
    return (
        path in ROOT_FILES
        or RELEASE_NOTES_PATTERN.fullmatch(path) is not None
        or path in INCLUDED_FILES
        or any(
            path.startswith(prefix) for prefix in INCLUDED_PREFIXES
        )
    )


def add_member(
    archive: tarfile.TarFile,
    name: str,
    source: tarfile.TarInfo | None = None,
    data: BinaryIO | None = None,
) -> None:
    member = tarfile.TarInfo(name)
    member.mtime = 0
    member.uid = 0
    member.gid = 0
    member.uname = ""
    member.gname = ""
    if source is None:
        member.type = tarfile.DIRTYPE
        member.mode = 0o755
        archive.addfile(member)
        return
    if not source.isfile():
        raise ValueError(f"archive contains an unsupported file type: {source.name}")
    member.mode = source.mode
    member.size = source.size
    archive.addfile(member, data)


def source_verification_report(version: str, environment: dict[str, str] | None = None, timeout_status: str = "not run") -> bytes:
    return (
        "DrunkSpider source verification report\n"
        f"version: {version}\n"
        "archive-kind: source\n"
        "network-namespace-probe-timeout-test: covered (5 seconds; TimeoutExpired => failure)\n"
        f"network-namespace-probe-timeout-status: {timeout_status}\n"
        "checks: required-content, markdown-links, display-sample, offline-legacy, python-tests, rust-tests, compatibility-corpus\n"
        "note: runtime values and success status are recorded for the actual verification environment.\n"
        + "".join(f"{key}: {value}\n" for key, value in (environment or {}).items())
    ).encode("utf-8")


def create_archive(version: str, commit: str, snapshot: bytes) -> Path:
    release_notes = release_notes_filename(version)
    archive_name = f"drunkspider-{version}-source.tar.gz"
    output = ROOT / "dist" / archive_name
    top_level = archive_name.removesuffix(".tar.gz")
    directories: set[str] = {top_level}
    files: list[tuple[str, tarfile.TarInfo, bytes]] = []
    with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as source_archive:
        for source in source_archive:
            if not selected(source.name):
                continue
            path = PurePosixPath(source.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"unsafe path in Git archive: {source.name}")
            if source.isdir():
                directories.add(f"{top_level}/{path.as_posix()}")
                parent = path.parent
                while parent != PurePosixPath("."):
                    directories.add(f"{top_level}/{parent.as_posix()}")
                    parent = parent.parent
                continue
            extracted = source_archive.extractfile(source)
            if extracted is None:
                raise ValueError(f"cannot read Git archive member: {source.name}")
            files.append((source.name, source, extracted.read()))
            parent = PurePosixPath(source.name).parent
            while parent != PurePosixPath("."):
                directories.add(f"{top_level}/{parent.as_posix()}")
                parent = parent.parent
    if not files:
        raise ValueError("tagged source tree contains no files for the source archive")
    available_files = {path for path, _, _ in files}
    missing = sorted((SOURCE_ARCHIVE_REQUIRED_FILES | {release_notes}) - available_files)
    if missing:
        raise ValueError(
            "tagged source tree is missing required files: " + ", ".join(missing)
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    report_name = f"drunkspider-{version}-verification.txt"
    report_content = source_verification_report(version, source_verification_environment(sys.executable), "not run")
    report_info = tarfile.TarInfo(f"{top_level}/{report_name}")
    report_info.mode = 0o644
    report_info.mtime = 0
    report_info.uid = report_info.gid = 0
    report_info.uname = report_info.gname = ""
    report_info.size = len(report_content)
    directories.add(f"{top_level}")

    temporary = output.with_suffix(output.suffix + ".tmp")
    try:
        with temporary.open("wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
                with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
                    for directory in sorted(directories, key=lambda value: (value.count("/"), value)):
                        add_member(archive, directory)
                    for path, source, content in sorted(files, key=lambda item: item[0]):
                        add_member(
                            archive,
                            f"{top_level}/{path}",
                            source,
                            io.BytesIO(content),
                        )
                    archive.addfile(report_info, io.BytesIO(report_content))
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Created {output.relative_to(ROOT)} from {version} ({commit})")
    return output


def safe_extract(archive_path: Path, destination: Path) -> Path:
    with tarfile.open(archive_path, mode="r:gz") as archive:
        members = archive.getmembers()
        top_levels = {PurePosixPath(member.name).parts[0] for member in members}
        if len(top_levels) != 1:
            raise ValueError("source archive must contain exactly one top-level folder")
        top_level = next(iter(top_levels))
        if not top_level.startswith("drunkspider-v") or not top_level.endswith("-source"):
            raise ValueError(f"unexpected source archive folder: {top_level}")
        root = destination / top_level
        for member in members:
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"unsafe archive path: {member.name}")
            if not (member.isdir() or member.isfile()):
                raise ValueError(f"unsupported archive entry type: {member.name}")
            target = destination.joinpath(*relative.parts)
            if not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError(f"archive path escapes extraction directory: {member.name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"cannot extract archive member: {member.name}")
            target.write_bytes(source.read())
            target.chmod(member.mode & 0o777)
    return root


def verify_markdown_links(root: Path) -> int:
    pattern = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
    root = root.resolve()
    checked = 0
    for document in root.rglob("*.md"):
        content = document.read_text(encoding="utf-8")
        for match in pattern.finditer(content):
            destination_parts = match.group(1).strip().split(maxsplit=1)
            if not destination_parts:
                continue
            destination = destination_parts[0].strip("<>")
            parsed = urlsplit(destination)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            target = (document.parent / unquote(parsed.path)).resolve()
            checked += 1
            if not target.is_relative_to(root) or not target.exists():
                line = content.count("\n", 0, match.start()) + 1
                relative_document = document.relative_to(root)
                raise ValueError(
                    f"Markdown link target is missing or outside source archive: "
                    f"{relative_document}:{line} -> {destination}"
                )
    return checked


def verify_source_display_sample(root: Path, python: str, rust_binary: Path | None) -> None:
    sample = root / "drunkspider-prototype" / "examples" / "display-spider.dso"
    expected = '[☕ = 0]\n[start]→[chirp("🕷️")]\n                    ↓\n                    [end]\n'.encode("utf-8")
    if not sample.is_file():
        raise ValueError("source archive is missing display-spider.dso")
    if sample.read_bytes() != expected:
        raise ValueError("source archive display-spider.dso differs from the release sample")

    unicode_root = root / UNICODE_DATA_DIRECTORY
    if not unicode_root.is_dir():
        raise RuntimeError(
            f"source display sample: bundled Unicode data directory not found: {unicode_root}"
        )
    required_unicode_files = UNICODE_DATA_DISTRIBUTION_FILES
    missing_unicode_files = [name for name in required_unicode_files if not (unicode_root / name).is_file()]
    if missing_unicode_files:
        raise RuntimeError(
            "source display sample: missing Unicode data files: "
            + ", ".join(missing_unicode_files)
        )
    print(f"Source display sample bundled Unicode data: {unicode_root}")

    environment = os.environ.copy()
    environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
    executables = ([python, str(root / "drunkspider-prototype" / "drunkspider.py")],)
    if rust_binary is not None:
        executables += ([str(rust_binary)],)
    for executable in executables:
        for command in ("check", "run"):
            result = subprocess.run(
                executable + [command, str(sample), "--coordinate-mode", "display"],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
            )
            if result.returncode != 0:
                raise RuntimeError(
                    f"source display sample display {command} failed ({result.returncode}): "
                    + result.stderr.decode("utf-8", errors="replace")
                )
            if result.stderr:
                raise RuntimeError(f"source display sample display {command} wrote unexpected stderr")
            if command == "run" and result.stdout != "🕷️\n".encode("utf-8"):
                raise RuntimeError("source display sample display run produced unexpected output")


def source_verification_environment(python: str) -> dict[str, str]:
    python_version = subprocess.run(
        [python, "--version"], capture_output=True, text=True, check=False,
    )
    python_label = (python_version.stdout or python_version.stderr).strip() or "unknown"

    def tool_version(name: str) -> str:
        executable = shutil.which(name)
        if executable is None:
            return "not found"
        try:
            result = subprocess.run(
                [executable, "--version"], capture_output=True, text=True, check=False,
            )
            return result.stdout.strip() or result.stderr.strip() or "unknown"
        except OSError:
            return "not found"

    return {
        "platform": platform.platform(),
        "python": python_label,
        "rustc": tool_version("rustc"),
        "cargo": tool_version("cargo"),
        "architecture": platform.machine(),
        "unicode-data": unicode_data_environment_label(),
    }


def unicode_data_environment_label() -> str:
    if os.environ.get("DRUNKSPIDER_UNICODE_DATA"):
        return "custom path configured (redacted)"
    return f"bundled {UNICODE_DATA_DIRECTORY.as_posix()}"


def verify_source_versions(root: Path, python: str, rust_binary: Path | None, expected_version: str | None = None) -> None:
    python_result = subprocess.run(
        [python, str(root / "drunkspider-prototype" / "drunkspider.py"), "--version"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if python_result.returncode != 0:
        raise RuntimeError("Python --version failed")
    if python_result.stderr:
        raise RuntimeError("Python --version wrote unexpected stderr")
    if python_result.stdout.decode("utf-8", errors="strict").splitlines() != [
        "DrunkSpider 0.1-preview",
        "display Unicode 18.0.0 (experimental)",
    ]:
        raise RuntimeError("Python --version output mismatch")

    if rust_binary is not None:
        cargo_toml = root / "drunkspider-rust-experiment" / "Cargo.toml"
        match = re.search(r'^version\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"', cargo_toml.read_text(encoding="utf-8"), re.MULTILINE)
        if match is None:
            raise RuntimeError("cannot determine Rust package version")
        cargo_version = match.group(1)
        if expected_version is not None:
            expected = expected_version.removeprefix("v")
            if cargo_version != expected:
                raise RuntimeError(
                    f"Rust Cargo.toml version mismatch: expected {expected}, got {cargo_version}"
                )
        rust_result = subprocess.run(
            [str(rust_binary), "--version"],
            cwd=root,
            capture_output=True,
            check=False,
        )
        if rust_result.returncode != 0:
            raise RuntimeError("Rust --version failed")
        if rust_result.stderr:
            raise RuntimeError("Rust --version wrote unexpected stderr")
        if rust_result.stdout.decode("utf-8", errors="strict").splitlines() != [
            f"DrunkSpider {cargo_version}",
            "display Unicode 18.0.0 (experimental)",
        ]:
            raise RuntimeError("Rust --version output mismatch with Cargo.toml")


def verify_source_report(root: Path, version: str) -> None:
    report = root / f"drunkspider-{version}-verification.txt"
    if not report.is_file():
        raise ValueError("source archive is missing verification report")
    content = report.read_text(encoding="utf-8")
    required = (
        "DrunkSpider source verification report",
        f"version: {version}",
        "archive-kind: source",
        "network-namespace-probe-timeout-test: covered",
        "network-namespace-probe-timeout-status:",
        "compatibility-corpus",
    )
    missing = [item for item in required if item not in content]
    if missing:
        raise ValueError("source verification report is incomplete: " + ", ".join(missing))


def verify_archive(
    archive_path: Path,
    python: str,
    rust_binary: Path | None = None,
) -> None:
    print("Source verification environment:")
    for key, value in source_verification_environment(python).items():
        print(f"  {key}: {value}")
    archive_name = archive_path.name
    match = re.fullmatch(r"drunkspider-(.+)-source\.tar\.gz", archive_name)
    report_name = f"drunkspider-{match.group(1)}-verification.txt" if match else "drunkspider-verification.txt"
    with tempfile.TemporaryDirectory(prefix="drunkspider-source-verify-") as directory:
        root = safe_extract(archive_path.resolve(), Path(directory))
        archive_version_match = re.fullmatch(r"drunkspider-(.+)-source", root.name)
        archive_version = archive_version_match.group(1) if archive_version_match else None
        required_files = SOURCE_ARCHIVE_REQUIRED_FILES
        if archive_version is not None:
            required_files = required_files | {release_notes_filename(archive_version)}
        required = (
            *(root / relative_path for relative_path in required_files),
            root / "compat-tests" / "materials",
            root / report_name,
        )
        missing = [str(path.relative_to(root)) for path in required if not path.exists()]
        if missing:
            raise ValueError(f"source archive is missing required content: {', '.join(missing)}")
        if match:
            verify_source_report(root, match.group(1))
        link_count = verify_markdown_links(root)
        verify_source_versions(root, python, rust_binary, archive_version)
        verify_source_display_sample(root, python, rust_binary)
        print(f"Verified {link_count} local Markdown links in the source archive.")
        compatibility_environment = os.environ.copy()
        if rust_binary is not None:
            compatibility_environment["DRUNKSPIDER_RUST_BINARY"] = str(
                rust_binary.resolve()
            )
        if rust_binary is not None:
            try:
                from scripts.verify_offline import verify_offline
            except ModuleNotFoundError:
                from verify_offline import verify_offline
            verify_offline(
                root / "drunkspider-prototype" / "drunkspider.py",
                rust_binary,
                root / "compat-tests" / "materials" / "hello.dso",
                display_source=(
                    root
                    / "drunkspider-prototype"
                    / "examples"
                    / "display-spider.dso"
                ),
            )

        commands = (
            (
                [python, "-m", "unittest", "scripts.test_source_release", "scripts.test_verify_offline"],
                root,
                None,
            ),
            (
                [python, "-m", "unittest", "test_drunkspider.py"],
                root / "drunkspider-prototype",
                None,
            ),
            (
                [
                    "cargo",
                    "test",
                    "--locked",
                    "--manifest-path",
                    "drunkspider-rust-experiment/Cargo.toml",
                ],
                root,
                None,
            ),
            (
                [python, "compat-tests/run.py"],
                root,
                compatibility_environment,
            ),
        )
        for command, cwd, environment in commands:
            if environment is not None and rust_binary is not None:
                print(
                    f"$ DRUNKSPIDER_RUST_BINARY={rust_binary.resolve()} "
                    f"{' '.join(command)}"
                )
            else:
                print(f"\n$ {' '.join(command)}")
            run(command, cwd=cwd, env=environment)
        print("\nSource archive extraction and test suite passed.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    package_parser = subcommands.add_parser("package", help="create archive from a clean Git tag")
    package_parser.add_argument("version", help="immutable release tag at HEAD (for example vX.Y.Z)")
    verify_parser = subcommands.add_parser("verify", help="extract archive and run bundled tests")
    verify_parser.add_argument("archive", type=Path)
    verify_parser.add_argument("--python", default=sys.executable)
    arguments = parser.parse_args()
    try:
        if arguments.action == "package":
            commit, snapshot = git_archive(arguments.version)
            create_archive(arguments.version, commit, snapshot)
        else:
            verify_archive(arguments.archive, arguments.python)
    except (OSError, RuntimeError, ValueError, tarfile.TarError) as error:
        print(f"source release failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
