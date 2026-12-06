#!/usr/bin/env python3
"""Create and verify the tagged source archive."""

from __future__ import annotations

import argparse
import gzip
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parent.parent
VERSION_PATTERN = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?\Z")
ROOT_FILES = {
    "CHANGELOG.md",
    "DrunkSpider-on-Coffee-仕様書.md",
    "LICENSE",
    "README.md",
    "RELEASE_NOTES_v0.2.0.md",
    "rust-toolchain.toml",
    "試用のお願い.md",
}
INCLUDED_PREFIXES = (
    "compat-tests/",
    "drunkspider-prototype/examples/",
    "drunkspider-rust-experiment/src/",
    "drunkspider-rust-experiment/tests/",
    "scripts/",
)
INCLUDED_FILES = {
    "drunkspider-prototype/README.md",
    "drunkspider-prototype/drunkspider.py",
    "drunkspider-prototype/test_drunkspider.py",
    "drunkspider-prototype/LICENSE",
    "drunkspider-rust-experiment/Cargo.lock",
    "drunkspider-rust-experiment/Cargo.toml",
    "drunkspider-rust-experiment/README.md",
}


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
        raise ValueError("version must look like v0.2.0")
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
    return path in ROOT_FILES or path in INCLUDED_FILES or any(
        path.startswith(prefix) for prefix in INCLUDED_PREFIXES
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


def create_archive(version: str, commit: str, snapshot: bytes) -> Path:
    archive_name = f"drunkspider-{version}-source.tar.gz"
    output = ROOT / "dist" / archive_name
    output.parent.mkdir(parents=True, exist_ok=True)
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
    for required in ROOT_FILES | INCLUDED_FILES:
        if not any(path == required for path, _, _ in files):
            raise ValueError(f"tagged source tree is missing required file: {required}")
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


def verify_archive(
    archive_path: Path,
    python: str,
    rust_binary: Path | None = None,
) -> None:
    with tempfile.TemporaryDirectory(prefix="drunkspider-source-verify-") as directory:
        root = safe_extract(archive_path.resolve(), Path(directory))
        required = (
            root / "README.md",
            root / "CHANGELOG.md",
            root / "rust-toolchain.toml",
            root / "compat-tests" / "run.py",
            root / "compat-tests" / "materials",
            root / "drunkspider-rust-experiment" / "Cargo.lock",
            root / "drunkspider-rust-experiment" / "Cargo.toml",
            root / "drunkspider-prototype" / "drunkspider.py",
            root / "drunkspider-prototype" / "test_drunkspider.py",
            root / "drunkspider-prototype" / "LICENSE",
            root / "scripts" / "test_source_release.py",
            root / "RELEASE_NOTES_v0.2.0.md",
            root / "DrunkSpider-on-Coffee-仕様書.md",
            root / "LICENSE",
        )
        missing = [str(path.relative_to(root)) for path in required if not path.exists()]
        if missing:
            raise ValueError(f"source archive is missing required content: {', '.join(missing)}")
        link_count = verify_markdown_links(root)
        print(f"Verified {link_count} local Markdown links in the source archive.")
        compatibility_environment = os.environ.copy()
        if rust_binary is not None:
            compatibility_environment["DRUNKSPIDER_RUST_BINARY"] = str(
                rust_binary.resolve()
            )
        commands = (
            (
                [python, "-m", "unittest", "scripts.test_source_release"],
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
    package_parser.add_argument("version", help="immutable tag at HEAD, for example v0.2.0")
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
