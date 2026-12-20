#!/usr/bin/env python3
"""Verify legacy and bundled display check/run without runtime network access."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def network_namespace_wrapper() -> list[str] | None:
    unshare = shutil.which("unshare")
    if unshare is None:
        return None
    try:
        probe = subprocess.run(
            [unshare, "--net", "--map-root-user", "--", "/bin/true"],
            capture_output=True,
            check=False,
            timeout=5,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("network namespace isolation is unavailable; unshare probe timed out") from error
    except OSError as error:
        raise RuntimeError(f"network namespace isolation is unavailable; cannot run unshare: {error}") from error
    if probe.returncode == 0:
        return [unshare, "--net", "--map-root-user", "--"]
    detail = probe.stderr.decode("utf-8", errors="replace").strip() if isinstance(probe.stderr, bytes) else (probe.stderr or "").strip()
    message = "network namespace isolation is unavailable; unshare probe was rejected"
    if detail:
        message += f": {detail}"
    raise RuntimeError(message)


def run(command: list[str], *, cwd: Path, expected_stdout: str | None = None, network_wrapper: list[str] | None = None) -> None:
    environment = os.environ.copy()
    environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
    environment["PYTHONNOUSERSITE"] = "1"
    executed = (network_wrapper + command) if network_wrapper is not None else command
    result = subprocess.run(
        executed,
        cwd=cwd,
        env=environment,
        input="",
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"offline command failed ({result.returncode}): {' '.join(command)}\n"
            f"{result.stderr}"
        )
    if expected_stdout is not None and result.stdout != expected_stdout:
        raise RuntimeError(
            f"unexpected stdout: {' '.join(command)}\n"
            f"expected {expected_stdout!r}, got {result.stdout!r}"
        )
    if result.stderr:
        raise RuntimeError(
            f"unexpected stderr: {' '.join(command)}\n{result.stderr}"
        )


def resolve_rust_binary(path: Path | None) -> Path:
    if path is not None:
        binary = path.resolve()
        if binary.is_file():
            return binary
        raise ValueError(f"Rust binary not found: {binary}")
    candidates = (
        ROOT / "drunkspider-rust-experiment" / "target" / "release" / "drunkspider-rust-experiment",
        ROOT / "drunkspider-rust-experiment" / "target" / "debug" / "drunkspider-rust-experiment",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise ValueError("Rust binary not found; pass --rust-binary")


def verify_offline(
    python_cli: Path,
    rust_binary: Path,
    source: Path,
    network_isolated: bool = False,
    display_source: Path | None = None,
) -> None:
    python_cli = python_cli.resolve()
    rust_binary = rust_binary.resolve()
    source = source.resolve()
    required_paths = [python_cli, rust_binary, source]
    if display_source is not None:
        display_source = display_source.resolve()
        required_paths.append(display_source)
    for path in required_paths:
        if not path.is_file():
            raise ValueError(f"required offline verification file not found: {path}")

    with tempfile.TemporaryDirectory(prefix="drunkspider-offline-") as directory:
        cwd = Path(directory)
        local_source = cwd / "hello.dso"
        shutil.copyfile(source, local_source)
        local_display_source = None
        if display_source is not None:
            local_display_source = cwd / "display-spider.dso"
            shutil.copyfile(display_source, local_display_source)

        link_directory = cwd / "cli-links"
        link_directory.mkdir()
        python_link = link_directory / "drunkspider.py"
        python_link.symlink_to(python_cli)
        rust_link = link_directory / "drunkspider"
        rust_link.symlink_to(rust_binary)

        python = sys.executable
        if not python:
            raise ValueError("Python interpreter path is unavailable")

        network_wrapper = network_namespace_wrapper() if network_isolated else None
        if network_isolated:
            if network_wrapper is None:
                raise RuntimeError("network namespace isolation is unavailable; unshare was not found")
            print("Network namespace isolation: unshare net namespace probe passed.")

        for executable in (
            [python, str(python_cli)],
            [python, str(python_link)],
            [str(rust_binary)],
            [str(rust_link)],
        ):
            run(executable + ["--version"], cwd=cwd, network_wrapper=network_wrapper)
            run(executable + ["check", str(local_source)], cwd=cwd, network_wrapper=network_wrapper)
            run(executable + ["run", str(local_source)], cwd=cwd, expected_stdout="Hello, World!\n", network_wrapper=network_wrapper)
            if local_display_source is not None:
                run(
                    executable
                    + ["check", str(local_display_source), "--coordinate-mode", "display"],
                    cwd=cwd,
                    network_wrapper=network_wrapper,
                )
                run(
                    executable
                    + ["run", str(local_display_source), "--coordinate-mode", "display"],
                    cwd=cwd,
                    expected_stdout="🕷️\n",
                    network_wrapper=network_wrapper,
                )

    print(
        "Offline check passed: --version, legacy check/run"
        + (", and bundled display check/run" if display_source is not None else "")
        + " from an isolated copy and through CLI symlinks."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-cli", type=Path, default=ROOT / "drunkspider-prototype" / "drunkspider.py")
    parser.add_argument("--rust-binary", type=Path)
    parser.add_argument("--source", type=Path, default=ROOT / "compat-tests" / "materials" / "hello.dso")
    parser.add_argument("--display-source", type=Path, help="also verify this display-mode sample")
    parser.add_argument("--network-isolated", action="store_true", help="run verification commands inside an isolated network namespace")
    arguments = parser.parse_args()

    try:
        rust_binary = resolve_rust_binary(arguments.rust_binary)
        verify_offline(
            arguments.python_cli,
            rust_binary,
            arguments.source,
            arguments.network_isolated,
            arguments.display_source,
        )
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        print(f"offline verification failed: {error}", file=__import__("sys").stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
