"""Run the shared Python/Rust CLI compatibility corpus."""

from __future__ import annotations

import json
import math
import os
import re
import signal
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from typing import Any


ROOT = Path(__file__).resolve().parent
REPOSITORY = ROOT.parent
PYTHON_CLI = REPOSITORY / "drunkspider-prototype" / "drunkspider.py"
RUST_MANIFEST = REPOSITORY / "drunkspider-rust-experiment" / "Cargo.toml"
RUST_BINARY_NAME = "drunkspider-rust-experiment"
DEFAULT_TIMEOUT_SECONDS = 5.0
BUILD_TIMEOUT_SECONDS = 600.0

POSITIONED_DIAGNOSTIC = re.compile(
    r"^.+:(?P<line>[0-9]+):(?P<column>[0-9]+): "
    r"(?P<severity>error|warning): (?P<message>.*)$"
)
SUMMARY_DIAGNOSTIC = re.compile(
    r"^.+: (?P<severity>error|warning): (?P<message>.*)$"
)
DIAGNOSTIC_MARKER = re.compile(r": (?:error|warning): ")

CATEGORY_PATTERNS = (
    ("broken-path", re.compile(r"^broken path(?:;|$)")),
    (
        "unknown-display-width",
        re.compile(r"^cannot determine display width for instruction box"),
    ),
    ("invalid-box", re.compile(r"^unsupported or invalid box(?:\s|$)")),
    ("caffeine-exhausted", re.compile(r"^caffeine exhausted before while body$")),
    (
        "experimental-index-slice-error",
        re.compile(
            r"^(?:string|list) index (?:requires an integer|out of range)$"
            r"|^slice (?:start|end) (?:requires an integer|must be nonnegative)$"
        ),
    ),
    (
        "experimental-input-error",
        re.compile(r"^input failed: input is not valid UTF-8 at byte [0-9]+$"),
    ),
    (
        "experimental-function-depth-error",
        re.compile(r"^function call depth exceeds [0-9]+$"),
    ),
    (
        "experimental-function-error",
        re.compile(
            r"^undefined function: .+$"
            r"|^function .+ expects [0-9]+ arguments; got [0-9]+$"
            r"|^function .+ does not return a value$"
            r"|^function .+ requires a value on every return$"
            r"|^function .+ requires a return without a value$"
            r"|^function .+ requires a return without a value$"
            r"|^missing execution map for function .+$"
            r"|^function definitions must precede the main execution map$"
            r"|^function declarations are not supported by this CLI$"
            r"|^expected function name\(parameters\) with optional returns$"
            r"|^invalid or reserved function or parameter name; expected a supported default expression(?:: .+)?$"
            r"|^duplicate function parameter$"
            r"|^toUpper requires a string$"
            r"|^(?:containsText|startsWith|endsWith|findText|findTextLast) requires two strings$"
            r"|^default value .+ cannot reference current or later parameter:"
            r"|^default parameters must follow required parameters$"
        ),
    ),
    ("undefined-variable", re.compile(r"^undefined variable:")),
    ("unreachable-box", re.compile(r"^unreachable box:")),
    (
        "strict-unreachable",
        re.compile(r"^--strict-unreachable rejects unreachable boxes$"),
    ),
    (
        "cli-invalid-command",
        re.compile(r"^(?:argument command: invalid choice:|invalid command )"),
    ),
    (
        "cli-unrecognized-option",
        re.compile(
            r"^(?:unrecognized arguments:|unrecognized option:|ambiguous option:"
            r"|option does not accept a value:)"
        ),
    ),
)


@dataclass(frozen=True)
class ProcessResult:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool = False


def describe_bytes(value: bytes) -> str:
    return repr(value.decode("utf-8", errors="backslashreplace"))


def legacy_display_view(value: bytes) -> bytes:
    text = value.decode("utf-8", errors="replace")
    output: list[str] = []
    index = 0
    while index < len(text):
        prefix = next(
            (item for item in ('[raw] "', '[escaped] "') if text.startswith(item, index)),
            None,
        )
        if prefix is None:
            output.append(text[index])
            index += 1
            continue
        index += len(prefix)
        while index < len(text):
            char = text[index]
            index += 1
            if char == '"':
                break
            if char != "\\" or index >= len(text):
                output.append(char)
                continue
            if text[index] in {'\\', '"'}:
                output.append(text[index])
                index += 1
                continue
            if text.startswith("u{", index):
                end = text.find("}", index + 2)
                if end >= 0:
                    try:
                        output.append(chr(int(text[index + 2:end], 16)))
                    except (ValueError, OverflowError):
                        output.append("\\")
                    else:
                        index = end + 1
                        continue
            output.append("\\")
    return "".join(output).encode("utf-8")


def case_file(case_dir: Path, relative_path: str) -> Path:
    path = (case_dir / relative_path).resolve()
    if not path.is_relative_to(ROOT.resolve()):
        raise ValueError(f"case data path escapes the compatibility corpus: {relative_path}")
    if not path.is_file():
        raise ValueError(f"case data file does not exist: {path}")
    return path


def load_case(case_json: Path) -> dict[str, Any]:
    with case_json.open(encoding="utf-8") as file:
        case = json.load(file)
    if not isinstance(case, dict):
        raise ValueError(f"case definition must be an object: {case_json}")
    required = {"id", "command", "source", "args", "stdin", "expected"}
    missing = required - case.keys()
    if missing:
        raise ValueError(f"{case_json}: missing fields: {', '.join(sorted(missing))}")
    if not isinstance(case["id"], str) or not case["id"]:
        raise ValueError(f"{case_json}: id must be a non-empty string")
    if not isinstance(case["command"], list) or not case["command"] or not all(
        isinstance(argument, str) for argument in case["command"]
    ):
        raise ValueError(f"{case_json}: command must be a non-empty array of strings")
    if case["source"] is not None and not isinstance(case["source"], str):
        raise ValueError(f"{case_json}: source must be a path or null")
    if case["source"] is not None:
        case_file(case_json.parent.resolve(), case["source"])
    if not isinstance(case["args"], list) or not all(
        isinstance(argument, str) for argument in case["args"]
    ):
        raise ValueError(f"{case_json}: args must be an array of strings")
    if case["stdin"] is not None:
        if not isinstance(case["stdin"], str):
            raise ValueError(f"{case_json}: stdin must be a path or null")
        case_file(case_json.parent.resolve(), case["stdin"])
    timeout = case.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if (
        not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or timeout <= 0
        or not math.isfinite(timeout)
    ):
        raise ValueError(f"{case_json}: timeout_seconds must be a finite positive number")
    if not isinstance(case["expected"], dict):
        raise ValueError(f"{case_json}: expected must be an object")
    expected = case["expected"]
    if (
        not isinstance(expected.get("exit_code"), int)
        or isinstance(expected.get("exit_code"), bool)
    ):
        raise ValueError(f"{case_json}: expected.exit_code must be an integer")
    if expected.get("stdout") is not None and not isinstance(expected["stdout"], str):
        stdout_spec = expected["stdout"]
        if not isinstance(stdout_spec, dict) or stdout_spec.get("mode") != "contains":
            raise ValueError(
                f"{case_json}: expected.stdout must be a path, null, "
                "or a contains-mode object"
            )
        if not isinstance(stdout_spec.get("items"), list) or not all(
            isinstance(item, str) for item in stdout_spec["items"]
        ):
            raise ValueError(f"{case_json}: stdout contains mode requires string items")
    elif isinstance(expected.get("stdout"), str):
        case_file(case_json.parent.resolve(), expected["stdout"])
    if not isinstance(expected.get("stderr"), dict):
        raise ValueError(f"{case_json}: expected.stderr must be an object")
    stderr_spec = expected["stderr"]
    stderr_mode = stderr_spec.get("mode")
    if stderr_mode not in {"empty", "exact", "prefix", "contains", "diagnostics"}:
        raise ValueError(f"{case_json}: unsupported stderr mode {stderr_mode!r}")
    if stderr_mode in {"exact", "prefix"}:
        if not isinstance(stderr_spec.get("file"), str):
            raise ValueError(f"{case_json}: {stderr_mode} stderr mode requires a file")
        case_file(case_json.parent.resolve(), stderr_spec["file"])
    if stderr_mode in {"contains", "prefix"}:
        items = stderr_spec.get("items", [])
        not_contains = stderr_spec.get("not_contains", [])
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError(f"{case_json}: stderr items must be an array of strings")
        if not isinstance(not_contains, list) or not all(
            isinstance(item, str) for item in not_contains
        ):
            raise ValueError(f"{case_json}: stderr not_contains must be an array of strings")
    if stderr_mode == "diagnostics":
        items = stderr_spec.get("items")
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError(f"{case_json}: diagnostics mode requires an array of objects")
        for field in ("contains", "not_contains"):
            values = stderr_spec.get(field, [])
            if not isinstance(values, list) or not all(
                isinstance(item, str) for item in values
            ):
                raise ValueError(
                    f"{case_json}: diagnostics {field} must be an array of strings"
                )
    if "interrupt_on_stderr" in case and (
        not isinstance(case["interrupt_on_stderr"], str)
        or not case["interrupt_on_stderr"]
    ):
        raise ValueError(f"{case_json}: interrupt_on_stderr must be non-empty text")
    if "requires_unicode_data" in case and not isinstance(
        case["requires_unicode_data"], bool
    ):
        raise ValueError(f"{case_json}: requires_unicode_data must be a boolean")
    return case


def rust_binary(environment: dict[str, str]) -> Path:
    packaged_binary = environment.get("DRUNKSPIDER_RUST_BINARY")
    if packaged_binary is not None:
        binary = Path(packaged_binary).expanduser().resolve()
        if not binary.is_file() or (
            os.name != "nt" and not os.access(binary, os.X_OK)
        ):
            raise FileNotFoundError(
                f"DRUNKSPIDER_RUST_BINARY is missing or not executable: {binary}"
            )
        return binary
    cargo_home = Path(environment.get("CARGO_HOME", Path.home() / ".cargo"))
    cargo = shutil.which("cargo") or str(cargo_home / "bin" / "cargo")
    metadata = subprocess.run(
        [
            cargo,
            "metadata",
            "--no-deps",
            "--format-version",
            "1",
            "--manifest-path",
            str(RUST_MANIFEST),
        ],
        capture_output=True,
        timeout=30,
        check=False,
        env=environment,
        cwd=REPOSITORY,
    )
    if metadata.returncode != 0:
        raise RuntimeError(
            "cargo metadata failed:\n"
            + metadata.stderr.decode("utf-8", errors="replace")
        )
    target_directory = json.loads(metadata.stdout)["target_directory"]
    build = subprocess.run(
        [
            cargo,
            "build",
            "--locked",
            "--manifest-path",
            str(RUST_MANIFEST),
        ],
        capture_output=True,
        timeout=BUILD_TIMEOUT_SECONDS,
        check=False,
        env=environment,
        cwd=REPOSITORY,
    )
    if build.stdout:
        sys.stdout.buffer.write(build.stdout)
    if build.stderr:
        sys.stderr.buffer.write(build.stderr)
    if build.returncode != 0:
        raise RuntimeError(f"cargo build failed with exit code {build.returncode}")
    binary = Path(target_directory) / "debug" / RUST_BINARY_NAME
    if os.name == "nt":
        binary = binary.with_suffix(".exe")
    if not binary.is_file():
        raise FileNotFoundError(f"built Rust CLI not found: {binary}")
    return binary


def invoke(
    command: list[str],
    *,
    cwd: Path,
    input_bytes: bytes | None,
    timeout_seconds: float,
    environment: dict[str, str],
    interrupt_on_stderr: str | None = None,
) -> ProcessResult:
    if interrupt_on_stderr is not None:
        if os.name != "posix":
            raise RuntimeError("SIGINT compatibility cases require a POSIX host")
        process = subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
        stdout_buffer = bytearray()
        stderr_buffer = bytearray()
        prompt_seen = Event()
        reader_finished = Event()
        marker = interrupt_on_stderr.encode("utf-8")

        def drain(pipe: Any, destination: bytearray, watch_prompt: bool) -> None:
            try:
                while chunk := pipe.read1(4096):
                    destination.extend(chunk)
                    if watch_prompt and marker in destination:
                        prompt_seen.set()
            finally:
                if watch_prompt:
                    reader_finished.set()

        stdout_reader = Thread(
            target=drain, args=(process.stdout, stdout_buffer, False), daemon=True
        )
        stderr_reader = Thread(
            target=drain, args=(process.stderr, stderr_buffer, True), daemon=True
        )
        stdout_reader.start()
        stderr_reader.start()
        deadline = monotonic() + timeout_seconds
        while (
            not prompt_seen.is_set()
            and not reader_finished.is_set()
            and process.poll() is None
            and monotonic() < deadline
        ):
            prompt_seen.wait(min(0.05, max(0, deadline - monotonic())))

        timed_out = False
        if prompt_seen.is_set():
            try:
                process.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
        elif process.poll() is None:
            timed_out = True
            process.kill()
        try:
            process.wait(timeout=max(0.01, deadline - monotonic()))
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            process.wait()
        stdout_reader.join(timeout=1)
        stderr_reader.join(timeout=1)
        returncode = process.returncode
        if returncode is not None and returncode < 0:
            returncode = 128 + -returncode
        return ProcessResult(
            returncode,
            bytes(stdout_buffer),
            bytes(stderr_buffer),
            timed_out=timed_out,
        )

    try:
        if input_bytes is None:
            result = subprocess.run(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_seconds,
                check=False,
                env=environment,
            )
        else:
            result = subprocess.run(
                command,
                cwd=cwd,
                input=input_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_seconds,
                check=False,
                env=environment,
            )
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout or b""
        stderr = error.stderr or b""
        if isinstance(stdout, str):
            stdout = stdout.encode()
        if isinstance(stderr, str):
            stderr = stderr.encode()
        return ProcessResult(None, stdout, stderr, timed_out=True)
    return ProcessResult(result.returncode, result.stdout, result.stderr)


def diagnostic_kind(message: str) -> str:
    for kind, pattern in CATEGORY_PATTERNS:
        if pattern.search(message):
            return kind
    return "unclassified"


def diagnostics_from(stderr: bytes) -> list[dict[str, int | str]]:
    text = legacy_display_view(stderr).decode("utf-8", errors="replace")
    diagnostics: list[dict[str, int | str]] = []
    for line in text.splitlines():
        match = POSITIONED_DIAGNOSTIC.match(line)
        if match is not None:
            diagnostics.append(
                {
                    "severity": match["severity"],
                    "kind": diagnostic_kind(match["message"]),
                    "line": int(match["line"]),
                    "column": int(match["column"]),
                }
            )
            continue
        summary = SUMMARY_DIAGNOSTIC.match(line)
        if summary is not None:
            diagnostics.append(
                {
                    "severity": summary["severity"],
                    "kind": diagnostic_kind(summary["message"]),
                }
            )
            continue
        if line.startswith("invalid command "):
            diagnostics.append(
                {"severity": "error", "kind": diagnostic_kind(line)}
            )
            continue
        if line.startswith(
            (
                "unrecognized arguments:",
                "unrecognized option:",
                "ambiguous option:",
                "option does not accept a value:",
            )
        ):
            diagnostics.append(
                {"severity": "error", "kind": diagnostic_kind(line)}
            )
            continue
        if DIAGNOSTIC_MARKER.search(line):
            diagnostics.append(
                {"severity": "unparsed", "kind": "unclassified"}
            )
    return diagnostics


def command_for(
    executable: Path,
    case: dict[str, Any],
) -> list[str]:
    arguments = [*case["command"]]
    if case["source"] is not None:
        arguments.append(case["source"])
    arguments.extend(case["args"])
    if executable == PYTHON_CLI:
        return [sys.executable, str(executable), *arguments]
    return [str(executable), *arguments]


def expected_bytes(case_dir: Path, path: str | None) -> bytes:
    if path is None:
        return b""
    if not isinstance(path, str):
        raise ValueError(f"expected output path must be a string or null: {path!r}")
    return case_file(case_dir, path).read_bytes()


def verify_result(
    label: str,
    result: ProcessResult,
    case: dict[str, Any],
    case_dir: Path,
) -> list[str]:
    failures: list[str] = []
    expected = case["expected"]
    if result.timed_out:
        return [f"{label}: timed out after {case.get('timeout_seconds', DEFAULT_TIMEOUT_SECONDS)}s"]

    expected_code = expected.get("exit_code")
    if not isinstance(expected_code, int) or isinstance(expected_code, bool):
        failures.append(f"{label}: expected.exit_code must be an integer")
    elif result.returncode != expected_code:
        failures.append(
            f"{label}: exit code {result.returncode}, expected {expected_code}"
        )

    stdout_spec = expected.get("stdout")
    if isinstance(stdout_spec, dict):
        if stdout_spec["mode"] == "contains":
            missing = [
                item.encode("utf-8")
                for item in stdout_spec["items"]
                if item.encode("utf-8") not in result.stdout
            ]
            if missing:
                failures.append(
                    f"{label}: stdout is missing required content "
                    f"{[describe_bytes(item) for item in missing]}"
                )
    else:
        expected_stdout = expected_bytes(case_dir, stdout_spec)
        if result.stdout != expected_stdout:
            failures.append(
                f"{label}: stdout {describe_bytes(result.stdout)}, "
                f"expected {describe_bytes(expected_stdout)}"
            )

    stderr_spec = expected.get("stderr")
    if not isinstance(stderr_spec, dict):
        failures.append(f"{label}: expected.stderr must be an object")
        return failures
    mode = stderr_spec.get("mode")
    if mode == "empty":
        if result.stderr:
            failures.append(f"{label}: stderr was not empty: {describe_bytes(result.stderr)}")
    elif mode == "exact":
        expected_stderr = expected_bytes(case_dir, stderr_spec.get("file"))
        trailing_newlines = stderr_spec.get("trailing_newlines", 0)
        if (
            not isinstance(trailing_newlines, int)
            or isinstance(trailing_newlines, bool)
            or trailing_newlines < 0
        ):
            failures.append(f"{label}: trailing_newlines must be a non-negative integer")
            return failures
        expected_stderr += b"\n" * trailing_newlines
        actual_stderr = legacy_display_view(result.stderr)
        if actual_stderr != expected_stderr:
            failures.append(
                f"{label}: stderr {describe_bytes(actual_stderr)}, "
                f"expected {describe_bytes(expected_stderr)}"
            )
    elif mode == "prefix":
        expected_stderr = expected_bytes(case_dir, stderr_spec.get("file"))
        actual_stderr = legacy_display_view(result.stderr)
        if not actual_stderr.startswith(expected_stderr):
            failures.append(
                f"{label}: stderr does not start with expected transcript "
                f"{describe_bytes(expected_stderr)}"
            )
        for item in stderr_spec.get("not_contains", []):
            if item.encode("utf-8") in result.stderr:
                failures.append(
                    f"{label}: stderr unexpectedly contains {item!r}"
                )
    elif mode == "contains":
        missing = [
            item
            for item in stderr_spec.get("items", [])
            if item.encode("utf-8") not in legacy_display_view(result.stderr)
        ]
        if missing:
            failures.append(f"{label}: stderr is missing required content {missing!r}")
        unexpected = [
            item
            for item in stderr_spec.get("not_contains", [])
            if item.encode("utf-8") in legacy_display_view(result.stderr)
        ]
        if unexpected:
            failures.append(f"{label}: stderr unexpectedly contains {unexpected!r}")
    elif mode == "diagnostics":
        actual_diagnostics = diagnostics_from(result.stderr)
        expected_diagnostics = stderr_spec.get("items")
        if not isinstance(expected_diagnostics, list):
            failures.append(f"{label}: diagnostics mode requires an items array")
        elif actual_diagnostics != expected_diagnostics:
            failures.append(
                f"{label}: diagnostics {actual_diagnostics!r}, "
                f"expected {expected_diagnostics!r}"
            )
            failures.append(f"{label}: diagnostic text: {describe_bytes(result.stderr)}")
        elif any(item["kind"] == "unclassified" for item in actual_diagnostics):
            failures.append(f"{label}: diagnostic category is not classified")
        if not actual_diagnostics and result.stderr:
            failures.append(
                f"{label}: stderr contained no recognized diagnostics: "
                f"{describe_bytes(result.stderr)}"
            )
        actual_text = legacy_display_view(result.stderr)
        missing = [
            item for item in stderr_spec.get("contains", [])
            if item.encode("utf-8") not in actual_text
        ]
        if missing:
            failures.append(f"{label}: diagnostic text is missing {missing!r}")
        unexpected = [
            item for item in stderr_spec.get("not_contains", [])
            if item.encode("utf-8") in actual_text
        ]
        if unexpected:
            failures.append(f"{label}: diagnostic text unexpectedly contains {unexpected!r}")
    else:
        failures.append(f"{label}: unsupported stderr mode {mode!r}")
    return failures


def run_case(
    case_json: Path,
    python_cli: Path,
    rust_cli: Path,
    environment: dict[str, str],
) -> list[str]:
    case = load_case(case_json)
    case_dir = case_json.parent.resolve()
    input_bytes = (
        None
        if case["stdin"] is None
        else case_file(case_dir, case["stdin"]).read_bytes()
    )
    timeout = float(case.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    python_result = invoke(
        command_for(python_cli, case),
        cwd=case_dir,
        input_bytes=input_bytes,
        timeout_seconds=timeout,
        environment=environment,
        interrupt_on_stderr=case.get("interrupt_on_stderr"),
    )
    rust_result = invoke(
        command_for(rust_cli, case),
        cwd=case_dir,
        input_bytes=input_bytes,
        timeout_seconds=timeout,
        environment=environment,
        interrupt_on_stderr=case.get("interrupt_on_stderr"),
    )
    failures = verify_result("Python", python_result, case, case_dir)
    failures.extend(verify_result("Rust", rust_result, case, case_dir))
    if python_result.timed_out != rust_result.timed_out:
        failures.append("Python/Rust: timeout behavior differs")
    elif not python_result.timed_out:
        if python_result.returncode != rust_result.returncode:
            failures.append("Python/Rust: exit codes differ")
        stdout_spec = case["expected"].get("stdout")
        if not isinstance(stdout_spec, dict) and python_result.stdout != rust_result.stdout:
            failures.append("Python/Rust: stdout differs")

        stderr_spec = case["expected"]["stderr"]
        if (
            stderr_spec["mode"] == "exact"
            and legacy_display_view(python_result.stderr)
            != legacy_display_view(rust_result.stderr)
        ):
            failures.append("Python/Rust: stderr differs")
        elif stderr_spec["mode"] == "prefix":
            expected_prefix = expected_bytes(case_json.parent.resolve(), stderr_spec["file"])
            if (
                not legacy_display_view(python_result.stderr).startswith(expected_prefix)
                or not legacy_display_view(rust_result.stderr).startswith(expected_prefix)
            ):
                failures.append("Python/Rust: SpiderCam transcript prefix differs")
        elif stderr_spec["mode"] == "contains":
            for item in stderr_spec["items"]:
                encoded = item.encode("utf-8")
                if (
                    encoded not in legacy_display_view(python_result.stderr)
                    or encoded not in legacy_display_view(rust_result.stderr)
                ):
                    failures.append(f"Python/Rust: missing shared stderr fragment {item!r}")
        elif stderr_spec["mode"] == "diagnostics":
            if diagnostics_from(python_result.stderr) != diagnostics_from(rust_result.stderr):
                failures.append("Python/Rust: diagnostic classifications or positions differ")
            for item in stderr_spec.get("contains", []):
                encoded = item.encode("utf-8")
                if (
                    encoded not in legacy_display_view(python_result.stderr)
                    or encoded not in legacy_display_view(rust_result.stderr)
                ):
                    failures.append(f"Python/Rust: missing shared diagnostic text {item!r}")
            for item in stderr_spec.get("not_contains", []):
                encoded = item.encode("utf-8")
                if (
                    encoded in legacy_display_view(python_result.stderr)
                    or encoded in legacy_display_view(rust_result.stderr)
                ):
                    failures.append(f"Python/Rust: unexpected shared diagnostic text {item!r}")
    return failures


def validate_curriculum_coverage(case_ids: list[str]) -> None:
    materials = {path.stem for path in (ROOT / "materials").glob("*.dso")}
    expected_ids = {
        f"curriculum-{material}-{command}"
        for material in materials
        for command in ("check", "run")
    }
    actual_ids = {case_id for case_id in case_ids if case_id.startswith("curriculum-")}
    missing = sorted(expected_ids - actual_ids)
    unexpected = sorted(actual_ids - expected_ids)
    if missing or unexpected:
        details = []
        if missing:
            details.append(f"missing curriculum cases: {', '.join(missing)}")
        if unexpected:
            details.append(f"unknown curriculum cases: {', '.join(unexpected)}")
        raise ValueError("; ".join(details))


def main() -> int:
    environment = os.environ.copy()
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["LC_ALL"] = "C.UTF-8"
    try:
        rust_cli = rust_binary(environment)
        case_files = sorted(ROOT.glob("*/case.json"))
        if not case_files:
            raise FileNotFoundError(f"no case definitions found under {ROOT}")
        case_ids = [load_case(case_json)["id"] for case_json in case_files]
        if len(case_ids) != len(set(case_ids)):
            raise ValueError("case ids must be unique")
        validate_curriculum_coverage(case_ids)
        failures: list[str] = []
        passed_cases = 0
        skipped_cases = 0
        bundled_unicode_data = ROOT.parent / "unicode-data" / "18.0.0"
        if not environment.get("DRUNKSPIDER_UNICODE_DATA") and bundled_unicode_data.is_dir():
            environment["DRUNKSPIDER_UNICODE_DATA"] = str(bundled_unicode_data)
        for case_json in case_files:
            case = load_case(case_json)
            if case.get("requires_unicode_data") and not environment.get("DRUNKSPIDER_UNICODE_DATA"):
                print(f"SKIP {case['id']} (bundled Unicode data is missing)")
                skipped_cases += 1
                continue
            case_failures = run_case(case_json, PYTHON_CLI, rust_cli, environment)
            if case_failures:
                failures.extend(f"{case['id']}: {failure}" for failure in case_failures)
                print(f"FAIL {case['id']}")
                for failure in case_failures:
                    print(f"  {failure}")
            else:
                print(f"PASS {case['id']}")
                passed_cases += 1
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"compatibility runner failed: {error}", file=sys.stderr)
        return 2
    if failures:
        print(f"{len(failures)} compatibility check(s) failed", file=sys.stderr)
        return 1
    print(f"{passed_cases} compatibility case(s) passed; {skipped_cases} skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
