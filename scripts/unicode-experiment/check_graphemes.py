"""Compare candidate segmenters with a Unicode GraphemeBreakTest file."""

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path


def parse_case(line: str) -> tuple[str, list[int]] | None:
    tokens = line.partition("#")[0].split()
    if not tokens:
        return None
    if len(tokens) < 3 or len(tokens) % 2 == 0:
        raise ValueError("expected alternating boundary markers and code points")
    if tokens[0] != "÷" or tokens[-1] != "÷":
        raise ValueError("expected break markers at both ends")
    chars = []
    boundaries = [0]
    for index in range(1, len(tokens), 2):
        code = tokens[index]
        if not (4 <= len(code) <= 6 and all(ch in "0123456789ABCDEFabcdef" for ch in code)):
            raise ValueError(f"invalid code point: {code}")
        value = int(code, 16)
        if value > 0x10FFFF or 0xD800 <= value <= 0xDFFF:
            raise ValueError(f"not a Unicode scalar: {code}")
        chars.append(chr(value))
        marker = tokens[index + 1]
        if marker == "÷":
            boundaries.append(len(chars))
        elif marker != "×":
            raise ValueError(f"invalid boundary marker: {marker}")
    return "".join(chars), boundaries


def read_cases(path: Path) -> tuple[list[tuple[int, str, list[int]]], str]:
    data = path.read_bytes()
    cases = []
    for number, line in enumerate(data.decode("utf-8").splitlines(), 1):
        try:
            case = parse_case(line)
        except ValueError as error:
            raise ValueError(f"{path}:{number}: {error}") from error
        if case is not None:
            cases.append((number, *case))
    if not cases:
        raise ValueError(f"{path}: no test cases")
    return cases, hashlib.sha256(data).hexdigest()


def check(cases: list[tuple[int, str, list[int]]], actual: list[list[int]], engine: str) -> int:
    if len(actual) != len(cases):
        raise ValueError(f"{engine}: expected {len(cases)} results, got {len(actual)}")
    failures = 0
    for (line, text, expected), result in zip(cases, actual):
        if result != expected:
            failures += 1
            points = " ".join(f"U+{ord(ch):04X}" for ch in text)
            print(f"{engine}: line {line}: {points}; expected {expected}; actual {result}", file=sys.stderr)
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("test_file", type=Path)
    parser.add_argument("--rust-driver", type=Path, required=True)
    parser.add_argument("--rust-engine", choices=("default", "neo"), default="default")
    args = parser.parse_args()
    try:
        import grapheme
        from importlib.metadata import version

        python_version = version("graphemeu")
        if python_version != "0.11.0":
            raise ValueError(f"expected graphemeu 0.11.0, got {python_version}")
        cases, digest = read_cases(args.test_file)
        python_results = []
        for _, text, _ in cases:
            boundaries = [0]
            clusters = []
            for cluster in grapheme.graphemes(text):
                if not cluster:
                    raise ValueError("Python: segmenter returned an empty cluster")
                clusters.append(cluster)
                boundaries.append(boundaries[-1] + len(cluster))
            if "".join(clusters) != text:
                raise ValueError("Python: segmenter changed the input")
            python_results.append(boundaries)
        input_data = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for _, text, _ in cases)
        driver = str(args.rust_driver.resolve())
        engine_args = ["--neo"] if args.rust_engine == "neo" else []
        driver_version = subprocess.run(
            [driver, "--version", *engine_args], capture_output=True, text=True, encoding="utf-8",
            check=True, timeout=10,
        ).stdout.strip()
        if driver_version != f"icu_segmenter 2.4.0 engine={args.rust_engine}":
            raise ValueError(f"unexpected Rust driver version: {driver_version!r}")
        result = subprocess.run(
            [driver, *engine_args],
            input=input_data, capture_output=True,
            text=True, encoding="utf-8", check=True, timeout=120,
        )
        rust_results = [[int(value) for value in line.split(",")] for line in result.stdout.splitlines()]
        print(f"test file: {args.test_file} sha256={digest}")
        print(f"Python: {sys.version.split()[0]}, graphemeu {python_version}")
        print(f"Rust: {driver_version}, driver={args.rust_driver}")
        python_failures = check(cases, python_results, "Python")
        rust_failures = check(cases, rust_results, "Rust")
        print(f"cases: {len(cases)}, Python mismatches: {python_failures}, Rust mismatches: {rust_failures}")
        return 1 if python_failures or rust_failures else 0
    except (ImportError, OSError, UnicodeError, ValueError, subprocess.SubprocessError) as error:
        print(f"conformance check failed: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr, end="")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
