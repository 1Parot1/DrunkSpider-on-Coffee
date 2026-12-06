#!/usr/bin/env python3
"""Build and verify tagged v0.2 source and Linux binary release archives."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

import source_release


ROOT = source_release.ROOT
PACKAGE = "drunkspider-rust-experiment"
EXECUTABLE = "drunkspider-rust-experiment"
DEFAULT_TARGET = "x86_64-unknown-linux-gnu"
TARGET_PATTERN = re.compile(r"[a-z0-9_]+-[a-z0-9_]+-[a-z0-9_]+(?:-[a-z0-9_]+)?\Z")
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
```

インストーラーは不要です。RustやPythonも実行時には必要ありません。
ソース、仕様、ライセンスは同じリリースのsourceアーカイブを参照してください。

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
    )
    target_directory = Path(metadata["target_directory"])
    binary = target_directory / target / "release" / EXECUTABLE
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError(f"release executable is missing or not executable: {binary}")
    return binary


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
                    ):
                        member = tarfile.TarInfo(f"{prefix}/{filename}")
                        member.mode = mode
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


def verify_release(version: str, target: str, python: str) -> None:
    directory = ROOT / "dist"
    source = directory / f"drunkspider-{version}-source.tar.gz"
    binary_archive = directory / f"drunkspider-{version}-{target}.tar.gz"
    if not source.is_file() or not binary_archive.is_file():
        raise ValueError("source and binary archives must both exist in dist/")
    verify_checksums(directory, {source.name, binary_archive.name})
    with tempfile.TemporaryDirectory(prefix="drunkspider-binary-verify-") as temporary:
        expected_prefix = binary_archive.name.removesuffix(".tar.gz")
        executable = extract_binary(binary_archive, Path(temporary), expected_prefix)
        source_release.verify_archive(source, python, executable)
        subprocess.run(
            [str(executable), "--help"],
            cwd=executable.parent,
            check=True,
            stdout=subprocess.DEVNULL,
        )
    print("Release archives, executable permissions, and checksums verified.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prepare = commands.add_parser("prepare", help="build both tagged release archives")
    prepare.add_argument("version", help="tag and Cargo version, for example v0.2.0")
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
        print(f"release bundle failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
