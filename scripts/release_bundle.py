#!/usr/bin/env python3
"""Build and verify tagged source and Linux binary release archives."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

try:
    import source_release
except ModuleNotFoundError:
    from scripts import source_release


ROOT = source_release.ROOT
PACKAGE = "drunkspider-rust-experiment"
EXECUTABLE = "drunkspider-rust-experiment"
DEFAULT_TARGET = "x86_64-unknown-linux-gnu"
TARGET_PATTERN = re.compile(r"[a-z0-9_]+-[a-z0-9_]+-[a-z0-9_]+(?:-[a-z0-9_]+)?\Z")
UNICODE_DATA_DIRECTORY = source_release.UNICODE_DATA_DIRECTORY
UNICODE_DATA_FILES = source_release.UNICODE_DATA_DISTRIBUTION_FILES
README_TEXT = """# DrunkSpider on Coffee v{version}

## 対応環境

この実行ファイルは `{target}` 向けです。実際に確認した環境はリリースノートを
参照してください。ELFが参照するglibcシンボルの上限は `{glibc_floor}` です。
これは実行時互換性を実環境で確認した値ではありません。動作確認済みディストリビューションや
実際の起動試験を行っていないglibcバージョンの動作を保証するものではありません。

## 実行方法

アーカイブを展開し、このディレクトリ内で実行します。

```sh
./drunkspider --help
./drunkspider check program.dso
./drunkspider run program.dso
./drunkspider check display-spider.dso --coordinate-mode display
./drunkspider run display-spider.dso --coordinate-mode display
```

`display-spider.dso` は Unicode 18.0.0 の実験的表示幅を確認する小さなサンプルです。
必要な公式UnicodeデータとUnicode Licenseは `unicode-data/18.0.0/` に同梱しています。
実行時のダウンロードは不要です。Rustバイナリは展開後そのまま利用できます。
Python版から使う場合は `graphemeu==0.11.0` を事前にインストールしてください。
`DRUNKSPIDER_UNICODE_DATA` を指定すると、同梱データの代わりに指定先を検証して使います。

インストーラーは不要です。RustやPythonも実行時には必要ありません。
ソース、仕様、ライセンスは同じリリースのsourceアーカイブを参照してください。

通常モードを別ディレクトリで確認する場合は、展開後に次を実行します。

```sh
python3 scripts/verify_offline.py --rust-binary /path/to/drunkspider
```

この手順はローカル依存と `legacy` の `--version`・`check`・`run` を確認します。
外部ネットワークを遮断できたことの証明ではありません。

Copyright (c) 2026 Parot@A. MIT License.
"""


def build_binary(version: str, target: str) -> Path:
    manifest = ROOT / PACKAGE / "Cargo.toml"
    cargo_version = subprocess.run(
        [
            "cargo",
            "metadata",
            "--no-deps",
            "--format-version",
            "1",
            "--manifest-path",
            str(manifest),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    metadata = json.loads(cargo_version.stdout)
    package_version = next(
        package["version"]
        for package in metadata["packages"]
        if package["name"] == PACKAGE
    )
    if package_version != version.removeprefix("v"):
        raise ValueError(
            f"Cargo package version {package_version} does not match tag {version}"
        )
    build_environment = release_build_environment()
    subprocess.run(
        [
            "cargo",
            "build",
            "--release",
            "--locked",
            "--manifest-path",
            str(manifest),
            "--target",
            target,
        ],
        cwd=ROOT,
        check=True,
        env=build_environment,
    )
    target_directory = Path(metadata["target_directory"])
    binary = target_directory / target / "release" / EXECUTABLE
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError(f"release executable is missing or not executable: {binary}")
    return binary


def release_build_environment() -> dict[str, str]:
    environment = os.environ.copy()
    encoded_flags = environment.get("CARGO_ENCODED_RUSTFLAGS")
    if encoded_flags is None:
        rustflags = shlex.split(environment.get("RUSTFLAGS", ""))
    else:
        rustflags = encoded_flags.split("\x1f")

    path_remap = f"--remap-path-prefix={Path.home()}=~"
    if path_remap not in rustflags:
        rustflags.append(path_remap)
    environment["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(rustflags)
    return environment


def glibc_symbol_floor(binary: Path) -> str:
    result = subprocess.run(
        ["readelf", "--version-info", str(binary)],
        check=True,
        capture_output=True,
        text=True,
    )
    versions = {
        tuple(int(part) for part in match.split("."))
        for match in re.findall(r"\bGLIBC_([0-9]+(?:\.[0-9]+)+)\b", result.stdout)
    }
    if not versions:
        raise ValueError("readelf found no GLIBC symbol versions in the GNU/Linux binary")
    return ".".join(str(part) for part in max(versions))


def create_binary_archive(version: str, target: str, binary: Path) -> Path:
    name = f"drunkspider-{version}-{target}.tar.gz"
    output = ROOT / "dist" / name
    output.parent.mkdir(parents=True, exist_ok=True)
    prefix = name.removesuffix(".tar.gz")
    readme = README_TEXT.format(
        version=version,
        target=target,
        glibc_floor=glibc_symbol_floor(binary),
    ).encode("utf-8")
    license_text = (ROOT / "LICENSE").read_bytes()
    temporary = output.with_suffix(output.suffix + ".tmp")
    try:
        with temporary.open("wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
                with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
                    directory = tarfile.TarInfo(prefix)
                    directory.type = tarfile.DIRTYPE
                    directory.mode = 0o755
                    directory.mtime = 0
                    archive.addfile(directory)
                    for filename, content, mode in (
                        ("drunkspider", binary.read_bytes(), 0o755),
                        ("README.md", readme, 0o644),
                        ("LICENSE", license_text, 0o644),
                        ("display-spider.dso", (ROOT / "drunkspider-prototype" / "examples" / "display-spider.dso").read_bytes(), 0o644),
                    ):
                        member = tarfile.TarInfo(f"{prefix}/{filename}")
                        member.mode = mode
                        member.mtime = 0
                        member.uid = member.gid = 0
                        member.uname = member.gname = ""
                        member.size = len(content)
                        archive.addfile(member, io.BytesIO(content))
                    for directory_name in (
                        "unicode-data",
                        "unicode-data/18.0.0",
                    ):
                        member = tarfile.TarInfo(f"{prefix}/{directory_name}")
                        member.type = tarfile.DIRTYPE
                        member.mode = 0o755
                        member.mtime = 0
                        archive.addfile(member)
                    for filename in UNICODE_DATA_FILES:
                        content = (
                            ROOT / UNICODE_DATA_DIRECTORY / filename
                        ).read_bytes()
                        member = tarfile.TarInfo(
                            f"{prefix}/{UNICODE_DATA_DIRECTORY.as_posix()}/{filename}"
                        )
                        member.mode = 0o644
                        member.mtime = 0
                        member.uid = member.gid = 0
                        member.uname = member.gname = ""
                        member.size = len(content)
                        archive.addfile(member, io.BytesIO(content))
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Created {output.relative_to(ROOT)}")
    return output


def write_checksums(paths: list[Path]) -> Path:
    output = ROOT / "dist" / "SHA256SUMS"
    lines = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}"
        for path in sorted(paths, key=lambda item: item.name)
    ]
    output.write_text("\n".join(lines) + "\n", encoding="ascii")
    print(f"Created {output.relative_to(ROOT)}")
    return output


def verify_checksums(directory: Path, expected_names: set[str]) -> None:
    checksum_file = directory / "SHA256SUMS"
    entries: dict[str, str] = {}
    for line in checksum_file.read_text(encoding="ascii").splitlines():
        digest, separator, filename = line.partition("  ")
        if (
            not separator
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or filename in entries
        ):
            raise ValueError(f"invalid SHA256SUMS entry: {line!r}")
        if Path(filename).name != filename:
            raise ValueError(f"unsafe filename in SHA256SUMS: {filename!r}")
        entries[filename] = digest
    if set(entries) != expected_names:
        raise ValueError(
            "SHA256SUMS must list exactly: " + ", ".join(sorted(expected_names))
        )
    for filename, expected_digest in entries.items():
        artifact = directory / filename
        if not artifact.is_file():
            raise ValueError(f"checksum artifact does not exist: {filename}")
        actual = hashlib.sha256(artifact.read_bytes()).hexdigest()
        if actual != expected_digest:
            raise ValueError(f"SHA-256 mismatch: {filename}")


def extract_binary(archive_path: Path, destination: Path, expected_prefix: str) -> Path:
    with tarfile.open(archive_path, mode="r:gz") as archive:
        members = archive.getmembers()
        prefixes = {PurePosixPath(member.name).parts[0] for member in members}
        if prefixes != {expected_prefix}:
            raise ValueError(
                f"binary archive must have exactly the {expected_prefix!r} top-level folder"
            )
        prefix = next(iter(prefixes))
        root = destination / prefix
        expected = {
            f"{prefix}/drunkspider",
            f"{prefix}/README.md",
            f"{prefix}/LICENSE",
            f"{prefix}/display-spider.dso",
            *(
                f"{prefix}/{UNICODE_DATA_DIRECTORY.as_posix()}/{filename}"
                for filename in UNICODE_DATA_FILES
            ),
        }
        names = {member.name for member in members if member.isfile()}
        if names != expected:
            raise ValueError("binary archive contains unexpected or missing files")
        for member in members:
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"unsafe binary archive path: {member.name}")
            if not (member.isdir() or member.isfile()):
                raise ValueError(f"unsupported binary archive entry: {member.name}")
            target = destination.joinpath(*relative.parts)
            if not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError(f"binary archive path escapes destination: {member.name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            content = archive.extractfile(member)
            if content is None:
                raise ValueError(f"cannot extract binary archive entry: {member.name}")
            target.write_bytes(content.read())
            target.chmod(member.mode & 0o777)
    executable = root / "drunkspider"
    if executable.stat().st_mode & 0o111 != 0o111:
        raise ValueError("binary archive did not preserve executable permissions")
    return executable


def verify_binary_display_sample(executable: Path, root: Path) -> None:
    sample = root / "display-spider.dso"
    expected = '[☕ = 0]\n[start]→[chirp("🕷️")]\n                    ↓\n                    [end]\n'.encode("utf-8")
    if not sample.is_file():
        raise ValueError("binary archive is missing display-spider.dso")
    if sample.read_bytes() != expected:
        raise ValueError("display-spider.dso in binary archive differs from the release sample")

    unicode_root = root / UNICODE_DATA_DIRECTORY
    missing = [name for name in UNICODE_DATA_FILES if not (unicode_root / name).is_file()]
    if missing:
        raise ValueError(
            "binary archive is missing bundled Unicode data: " + ", ".join(missing)
        )

    environment = os.environ.copy()
    environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
    for command in ("check", "run"):
        result = subprocess.run(
            [str(executable), command, str(sample), "--coordinate-mode", "display"],
            cwd=root,
            env=environment,
            check=False,
            capture_output=True,
        )
        if result.returncode != 0:
            raise ValueError(
                f"display sample display {command} failed ({result.returncode}): "
                + result.stderr.decode("utf-8", errors="replace")
            )
        if result.stderr:
            raise ValueError(f"display sample display {command} wrote unexpected stderr")
        if command == "run" and result.stdout != "🕷️\n".encode("utf-8"):
            raise ValueError("display sample display run produced unexpected output")


def verification_environment_info(python: str, target: str) -> dict[str, str]:
    import platform
    import sys
    import subprocess

    python_version = subprocess.run(
        [python, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    python_label = (python_version.stdout or python_version.stderr).strip() or "unknown"
    def tool_version(name: str) -> str:
        try:
            result = subprocess.run(
                [name, "--version"],
                capture_output=True,
                text=True,
                check=False,
            )
            return result.stdout.strip() or result.stderr.strip() or "unknown"
        except FileNotFoundError:
            return "not found"

    rust_label = tool_version("rustc")
    cargo_label = tool_version("cargo")
    return {
        "platform": platform.platform(),
        "python": python_label,
        "rustc": rust_label,
        "cargo": cargo_label,
        "target": target,
        "architecture": platform.machine(),
        "unicode-data": source_release.unicode_data_environment_label(),
    }


def write_verification_report(
    version: str,
    target: str,
    python: str,
    output: Path | None = None,
    unicode_status: str | None = None,
    timeout_status: str = "not run",
) -> Path:
    directory = ROOT / "dist"
    directory.mkdir(parents=True, exist_ok=True)
    destination = output or (directory / f"drunkspider-{version}-verification.txt")
    lines = [
        "DrunkSpider verification report",
        f"version: {version}",
        f"target: {target}",
        "network-namespace-probe-timeout-test: covered (5 seconds; TimeoutExpired => failure)",
        f"network-namespace-probe-timeout-status: {timeout_status}",
    ]
    for key, value in verification_environment_info(python, target).items():
        lines.append(f"{key}: {value}")
    unicode_data = os.environ.get("DRUNKSPIDER_UNICODE_DATA")
    if not unicode_data:
        unicode_data = str(ROOT / UNICODE_DATA_DIRECTORY)
    unicode_label = source_release.unicode_data_environment_label()
    if unicode_status:
        status_kind = unicode_status.lower()
        if status_kind.startswith("passed"):
            lines.append(f"unicode-display-sample-status: passed")
        elif status_kind.startswith("failed"):
            lines.append(f"unicode-display-sample-status: failed")
        else:
            lines.append(f"unicode-display-sample-status: {unicode_status}")
        lines.append(f"unicode-display-sample: {unicode_status}")
    else:
        unicode_root = Path(unicode_data).resolve()
        required = (
            "DerivedCoreProperties-18.0.0.txt",
            "DerivedGeneralCategory-18.0.0.txt",
            "EastAsianWidth-18.0.0.txt",
            "PropList-18.0.0.txt",
            "emoji-data-18.0.0.txt",
            "emoji-variation-sequences-18.0.0.txt",
            "emoji-sequences-18.0.0.txt",
            "emoji-zwj-sequences-18.0.0.txt",
        )
        missing = [name for name in required if not (unicode_root / name).is_file()]
        if missing:
            lines.append("unicode-display-sample-status: failed")
            lines.append("unicode-display-sample: missing required files: " + ", ".join(missing))
        else:
            lines.append("unicode-display-sample-status: configured")
            lines.append(f"unicode-display-sample: configured ({unicode_label}); 8 required files")
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return destination


def append_verification_status(
    version: str,
    status: str,
    detail: str | None = None,
) -> Path:
    report = ROOT / "dist" / f"drunkspider-{version}-verification.txt"
    report.parent.mkdir(parents=True, exist_ok=True)
    from datetime import datetime, timezone

    lines = report.read_text(encoding="utf-8").splitlines() if report.exists() else [
        "DrunkSpider verification report",
        f"version: {version}",
    ]
    lines = [
        line
        for line in lines
        if not line.startswith("status:")
        and not line.startswith("failure:")
        and not line.startswith("failure-type:")
        and not line.startswith("completed-at:")
    ]
    lines.append(f"status: {status}")
    if detail:
        lines.append(f"failure: {detail}")
    lines.append(f"completed-at: {datetime.now(timezone.utc).isoformat()}")
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def append_verification_failure(version: str, error: object) -> Path:
    return append_verification_status(
        version,
        "failed",
        f"{type(error).__name__}: {error}",
    )


def verify_binary_version(executable: Path, version: str) -> None:
    expected = version.removeprefix("v")
    result = subprocess.run(
        [str(executable), "--version"],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"binary --version failed ({result.returncode})")
    if result.stderr:
        raise ValueError("binary --version wrote unexpected stderr")
    try:
        text = result.stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("binary --version output is not UTF-8") from error
    lines = text.splitlines()
    if lines[:1] != [f"DrunkSpider {expected}"]:
        raise ValueError(
            f"binary --version version mismatch: expected DrunkSpider {expected}, got {text!r}"
        )
    if lines[1:] != ["display Unicode 18.0.0 (experimental)"]:
        raise ValueError("binary --version display Unicode line mismatch")


def verify_cargo_version(version: str) -> None:
    cargo_toml = ROOT / "drunkspider-rust-experiment" / "Cargo.toml"
    content = cargo_toml.read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"', content, re.MULTILINE)
    if match is None:
        raise ValueError("cannot determine Rust Cargo.toml version")
    expected = version.removeprefix("v")
    if match.group(1) != expected:
        raise ValueError(
            f"Cargo.toml version mismatch: expected {expected}, got {match.group(1)}"
        )


def verify_release(version: str, target: str, python: str) -> None:
    directory = ROOT / "dist"
    report = write_verification_report(version, target, python)
    print(f"Verification report: {report}")
    verify_cargo_version(version)
    print("Verification environment:")
    for key, value in verification_environment_info(python, target).items():
        print(f"  {key}: {value}")
    source = directory / f"drunkspider-{version}-source.tar.gz"
    binary_archive = directory / f"drunkspider-{version}-{target}.tar.gz"
    if not source.is_file() or not binary_archive.is_file():
        raise ValueError("source and binary archives must both exist in dist/")
    verify_checksums(directory, {source.name, binary_archive.name})
    with tempfile.TemporaryDirectory(prefix="drunkspider-binary-verify-") as temporary:
        expected_prefix = binary_archive.name.removesuffix(".tar.gz")
        executable = extract_binary(binary_archive, Path(temporary), expected_prefix)
        verify_binary_version(executable, version)
        verify_binary_display_sample(executable, executable.parent)
        source_release.verify_archive(source, python, executable)
        subprocess.run(
            [str(executable), "--help"],
            cwd=executable.parent,
            check=True,
            stdout=subprocess.DEVNULL,
        )
    report = append_verification_status(version, "passed")
    print(f"Verification report updated: {report}")
    print("Release archives, executable permissions, and checksums verified.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prepare = commands.add_parser("prepare", help="build both tagged release archives")
    prepare.add_argument("version", help="release tag and Cargo version (for example vX.Y.Z)")
    prepare.add_argument("--target", default=DEFAULT_TARGET)
    verify = commands.add_parser("verify", help="verify archives and their SHA-256 sums")
    verify.add_argument("version")
    verify.add_argument("--target", default=DEFAULT_TARGET)
    verify.add_argument("--python", default=sys.executable)
    arguments = parser.parse_args()
    try:
        if arguments.action == "prepare":
            if not TARGET_PATTERN.fullmatch(arguments.target):
                raise ValueError(f"invalid Rust target triple: {arguments.target!r}")
            commit, snapshot = source_release.git_archive(arguments.version)
            binary = build_binary(arguments.version, arguments.target)
            source = source_release.create_archive(arguments.version, commit, snapshot)
            binary_archive = create_binary_archive(
                arguments.version, arguments.target, binary
            )
            write_checksums([source, binary_archive])
        else:
            verify_release(arguments.version, arguments.target, arguments.python)
    except (
        OSError,
        RuntimeError,
        ValueError,
        subprocess.CalledProcessError,
        tarfile.TarError,
    ) as error:
        if arguments.action == "verify":
            failed_report = append_verification_failure(arguments.version, error)
            print(f"Verification failure report: {failed_report}", file=sys.stderr)
        print(f"release bundle failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
