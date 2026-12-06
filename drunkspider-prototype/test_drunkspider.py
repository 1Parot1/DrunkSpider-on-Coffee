import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from drunkspider import (
    CompileError, ExecutionInterrupted, RuntimeError_, compile_source, execute, main,
)


ROOT = Path(__file__).parent
CLI = ROOT / "drunkspider.py"
FIXTURES = ROOT.parent / "compat-tests" / "materials"
EXAMPLE = FIXTURES / "straight.dso"
HELLO = FIXTURES / "hello.dso"
HELLO_VERTICAL = FIXTURES / "hello_vertical.dso"
HELLO_UP = FIXTURES / "hello_up.dso"
HELLO_LEFT = FIXTURES / "hello_left.dso"
HELLO_CURVED = FIXTURES / "hello_curved.dso"
LOOP = FIXTURES / "loop.dso"
SPIDER_CARE = FIXTURES / "spider_care.dso"
BROKEN_PATH = FIXTURES / "broken_path.dso"


class PrototypeTests(unittest.TestCase):
    def test_python_api_renders_large_integers_without_changing_digit_limit(self):
        prefix = "[start]→[web n = 1]→[web i = 0]→"
        row = prefix + (
            "[while (i < 1064)]─[true]→[n = n + n]→[n = n + n]→[i = i + 1]┘"
        )
        pad = " " * len(prefix)
        width = len(row) - len(prefix) - 2
        source = (
            f"[☕ = 1064]\n{pad}┌{'─' * width}┐\n{pad}↓{' ' * width}│\n"
            f"{row}\n{pad}│\n{pad}[false]\n{pad}↓\n{pad}[chirp(n)]→[end]\n"
        )
        script = """
import io
import sys
from drunkspider import compile_source, execute
sys.set_int_max_str_digits(640)
output, observation = io.StringIO(), io.StringIO()
remaining = execute(compile_source(sys.stdin.read()), output, observation=observation)
value = output.getvalue().strip()
assert remaining == 0
assert len(value) == 641 and value.isascii() and value.isdigit()
assert "n=" + value in observation.getvalue()
assert sys.get_int_max_str_digits() == 640
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            input=source, cwd=ROOT, capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_cafe_sales_targets_and_caffeine_boundaries(self):
        source = (FIXTURES / "cafe.dso").read_text(encoding="utf-8")
        for orders, cups, expected, remaining in (
            (3, 3, "300\n600\n900\n目標達成！閉店します\n", 0),
            (2, 3, "300\n600\n目標未達。おつかれさま！\n", 1),
            (0, 0, "目標未達。おつかれさま！\n", 0),
        ):
            with self.subTest(orders=orders, cups=cups):
                code = source.replace("[☕ = 3]", f"[☕ = {cups}]").replace("count < 3", f"count < {orders}")
                program = compile_source(code)
                self.assertEqual(program.execution_map.warnings, ())
                for _ in range(2):
                    output = io.StringIO()
                    self.assertEqual(execute(program, output), remaining)
                    self.assertEqual(output.getvalue(), expected)
        output = io.StringIO()
        with self.assertRaises(RuntimeError_) as caught:
            execute(compile_source(source.replace("[☕ = 3]", "[☕ = 2]")), output)
        self.assertEqual(output.getvalue(), "300\n600\n")
        self.assertEqual((caught.exception.diagnostic.row, caught.exception.diagnostic.offset), (9, 17))

    def test_cafe_cli_check_strict_and_observation(self):
        path = FIXTURES / "cafe.dso"
        for command, flags, controls in (
            ("check", ["--strict-unreachable"], None),
            ("run", ["--strict-unreachable"], None),
            ("run", ["--spidercam"], None),
            ("run", ["--spidercam-step"], "\n" * 18),
        ):
            with self.subTest(command=command, flags=flags):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), *flags],
                    input=controls, capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "" if command == "check" else "300\n600\n900\n目標達成！閉店します\n")
                if flags[0].startswith("--spidercam"):
                    self.assertEqual(result.stderr.count("[SpiderCam step="), 19)
                    self.assertIn("step=19 finished", result.stderr)
                    self.assertIn("caffeine=0]", result.stderr)
                    self.assertIn("count=3", result.stderr)
                    self.assertIn("sales=900", result.stderr)
                    if "--spidercam-step" in flags:
                        self.assertEqual(result.stderr.count("Enter: next box"), 18)
                else:
                    self.assertEqual(result.stderr, "")

    def test_if_conditions_take_only_selected_exit_without_caffeine(self):
        for condition, expected in (
            ("true", "1\n"), ("false", "2\n"), ("1 < 2", "1\n"),
            ("2 <= 2", "1\n"), ("3 > 2", "1\n"), ("3 >= 3", "1\n"),
            ("2 == 2", "1\n"), ("1 != 2", "1\n"), ("2 < 1", "2\n"),
        ):
            source = (
                f"[☕ = 0]\n[start]→[if ({condition})]─[true]→[chirp(1)]→[end]\n"
                "        │\n        [false]\n        ↓\n        [chirp(2)]→[end]"
            )
            with self.subTest(condition=condition):
                program = compile_source(source)
                self.assertEqual(program.execution_map.warnings, ())
                for _ in range(2):
                    output = io.StringIO()
                    self.assertEqual(execute(program, output), 0)
                    self.assertEqual(output.getvalue(), expected)

    def test_if_example_cli_check_strict_and_stepping(self):
        source = (FIXTURES / "branch.dso").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "branch.dso"
            for stock, expected in ((1, "販売できるよ！\n"), (0, "売り切れ！\n")):
                path.write_text(source.replace("web stock = 1", f"web stock = {stock}"), encoding="utf-8")
                for command, flags, controls in (
                    ("check", [], None), ("run", ["--strict-unreachable"], None),
                    ("run", ["--spidercam"], None), ("run", ["--spidercam-step"], "\n" * 4),
                ):
                    with self.subTest(stock=stock, command=command, flags=flags):
                        result = subprocess.run(
                            [sys.executable, str(CLI), command, str(path), *flags],
                            input=controls, capture_output=True, text=True, check=False, timeout=5,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, "" if command == "check" else expected)
                        if flags and flags[0].startswith("--spidercam"):
                            self.assertEqual(result.stderr.count("[SpiderCam step="), 5)
                            self.assertIn("step=5 finished", result.stderr)
                            self.assertEqual(result.stderr.count("caffeine=0]"), 5)
                            self.assertIn(">>[if (stock > 0)]<<", result.stderr)
                            if "--spidercam-step" in flags:
                                self.assertEqual(result.stderr.count("Enter: next box"), 4)
                        else:
                            self.assertEqual(result.stderr, "")

    def test_if_condition_errors_and_unselected_branch(self):
        for condition in ("missing < 3", "1 < missing", "stok > 0"):
            source = (
                f"[☕ = 0]\n[start]→[web stock = 1]→[if ({condition})]─[true]→[end]\n"
                "                        │\n                        [false]\n"
                "                        ↓\n                        [end]"
            )
            with self.subTest(condition=condition), self.assertRaises(RuntimeError_) as caught:
                execute(compile_source(source), io.StringIO())
            self.assertEqual((caught.exception.diagnostic.row, caught.exception.diagnostic.offset), (2, 25))
            if condition == "stok > 0":
                self.assertIn("Did you mean: stock?", caught.exception.diagnostic.hint)
        source = (
            "[☕ = 0]\n[start]→[if (false)]─[true]→[chirp(missing)]→[end]\n"
            "        │\n        [false]\n        ↓\n        [end]"
        )
        self.assertEqual(execute(compile_source(source), io.StringIO()), 0)

    def test_if_rejects_bad_conditions_and_exits(self):
        source = (
            "[☕ = 0]\n[start]→[if (true)]─[true]→[end]\n"
            "        │\n        [false]\n        ↓\n        [end]"
        )
        for condition in ("1", "stock", "1 < 2 < 3", "true and false", "1 + 1 == 2", "9" * 35 + " > 0"):
            with self.subTest(condition=condition), self.assertRaises(CompileError):
                compile_source(source.replace("if (true)", f"if ({condition})"))
        for broken in (
            source.replace("[false]", "[true]"),
            "[☕ = 0]\n[start]→[if (true)]─[true]→[end]",
            "[☕ = 0]\n[start]→[if (true)]→[end]",
            source.replace("─[true]", "─[ true ]"),
            source.replace("─[true]", " [true]"),
        ):
            with self.subTest(source=broken), self.assertRaises(CompileError):
                compile_source(broken)

    def test_if_left_up_and_curved_exits(self):
        prefix = "[end]←[chirp(1)]←[true]─"
        row = "[start]→[if (true)]─[true]┐"
        corner = len(row) - 1
        sources = (
            "\n".join((
                "[☕ = 0]", prefix + "[if (true)]←[start]",
                " " * len(prefix) + "│", " " * len(prefix) + "[false]",
                " " * len(prefix) + "↓", " " * len(prefix) + "[end]",
            )),
            "[☕ = 0]\n        [end]\n        ↑\n        [true]\n        │\n"
            "[start]→[if (true)]\n        │\n        [false]\n        ↓\n        [end]",
            "\n".join((
                "[☕ = 0]", row, "        │" + " " * (corner - 9) + "│",
                "        [false]" + " " * (corner - 15) + "↓",
                "        ↓" + " " * (corner - 9) + "[end]", "        [end]",
            )),
        )
        for source in sources:
            with self.subTest(source=source):
                self.assertEqual(execute(compile_source(source), io.StringIO()), 0)

    def test_if_cannot_bypass_caffeine_cycle_detection(self):
        for label, other in (("true", "false"), ("false", "true")):
            row = f"[if (false)]─[{label}]┘"
            corner = len(row) - 1
            source = "\n".join((
                "[☕ = 0]", "[start]→[end]",
                "┌" + "─" * (corner - 1) + "┐",
                "↓" + " " * (corner - 1) + "│", row, "│", f"[{other}]", "↓", "[end]",
            ))
            with self.subTest(label=label), self.assertRaisesRegex(CompileError, "non-caffeine-consuming cycle"):
                compile_source(source)
        # A return into if would be an unsupported second input even in a paid loop.
        source = (FIXTURES / "loop.dso").read_text(encoding="utf-8")
        with self.assertRaisesRegex(CompileError, "if accepts at most 1 input paths"):
            compile_source(source.replace("while", "if   "))

    def test_if_after_while_shares_values_without_consuming_caffeine(self):
        source = (FIXTURES / "loop.dso").read_text(encoding="utf-8").replace("[☕ = 10]", "[☕ = 3]")
        source = source.rstrip("\n").replace(
            "[end]", "[if (count == 3)]─[true]→[chirp(count)]→[end]",
        ) + "\n                        │\n                        [false]\n                        ↓\n                        [end]"
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source), output), 0)
        self.assertEqual(output.getvalue(), "0\n1\n2\n3\n")

    def test_if_inside_while_allows_only_paid_return_path(self):
        prefix = "[start]→[web count = 0]→"
        branch_prefix = prefix + "[while (count < 3)]─[true]→"
        inner = len(branch_prefix)
        row = branch_prefix + "[if (count < 2)]─[true]→[count = count + 1]┘"
        corner = len(row) - 1
        source = "\n".join((
            "[☕ = 3]",
            " " * len(prefix) + "┌" + "─" * (corner - len(prefix) - 1) + "┐",
            " " * len(prefix) + "↓" + " " * (corner - len(prefix) - 1) + "│",
            row,
            " " * len(prefix) + "│" + " " * (inner - len(prefix) - 1) + "│",
            " " * len(prefix) + "[false]" + " " * (inner - len(prefix) - 7) + "[false]",
            " " * len(prefix) + "↓" + " " * (inner - len(prefix) - 1) + "↓",
            " " * len(prefix) + "[end]" + " " * (inner - len(prefix) - 5) + "[chirp(count)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source), output), 0)
        self.assertEqual(output.getvalue(), "2\n")

    def test_unreachable_if_is_warned_or_rejected_before_execution(self):
        source = (
            "[☕ = 0]\n[start]→[end]\n"
            "[if (missing < 3)]─[true]→[end]\n│\n[false]\n↓\n[end]"
        )
        program = compile_source(source)
        self.assertEqual(len(program.execution_map.warnings), 3)
        self.assertEqual(execute(program, io.StringIO()), 0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unreachable_if.dso"
            path.write_text(source, encoding="utf-8")
            for command in ("run", "check"):
                for flags, status in (([], 0), (["--strict-unreachable"], 2)):
                    with self.subTest(command=command, flags=flags):
                        result = subprocess.run(
                            [sys.executable, str(CLI), command, str(path), *flags],
                            input="", capture_output=True, text=True, check=False, timeout=5,
                        )
                        self.assertEqual((result.returncode, result.stdout), (status, ""))
                        self.assertEqual(result.stderr.count(": warning:"), 3)
                        self.assertIn(f"{path}:3:1: warning:", result.stderr)
                        self.assertNotIn("undefined variable", result.stderr)

    def test_typo_hint_in_each_variable_read_context(self):
        prefix = "[☕ = 0]\n[start]→[web count = 0]→"
        for box in ("chirp(coutn)", "web total = coutn", "total = 1 + coutn", "total = coutn + 1"):
            with self.subTest(box=box):
                output = io.StringIO()
                with self.assertRaises(RuntimeError_) as caught:
                    execute(compile_source(prefix + f"[{box}]→[end]"), output)
                diagnostic = caught.exception.diagnostic
                self.assertIsNotNone(diagnostic)
                self.assertEqual((diagnostic.row, diagnostic.offset), (2, 25))
                self.assertIn("Did you mean: count?", diagnostic.hint)
                self.assertEqual(diagnostic.message, "undefined variable: coutn")
                self.assertEqual(output.getvalue(), "")
        for condition in ("coutn < 3", "1 < coutn"):
            source = (
                prefix + f"[while ({condition})]─[true]→[end]\n"
                "                        │\n                        [false]\n"
                "                        ↓\n                        [end]"
            )
            with self.subTest(condition=condition), self.assertRaises(RuntimeError_) as caught:
                execute(compile_source(source), io.StringIO())
            self.assertIn("Did you mean: count?", caught.exception.diagnostic.hint)
            self.assertNotIn("caffeine exhausted", str(caught.exception))

    def test_typo_hint_only_suggests_initialized_similar_names(self):
        for code in (
            "[start]→[chirp(coutn)]→[web count = 0]→[end]",
            "[start]→[chirp(coutn)]→[end]\n[web count = 0]→[end]",
            "[start]→[web banana = 0]→[chirp(coutn)]→[end]",
            "[start]→[web count = count + 1]→[end]",
            "[start]→[web a = 0]→[chirp(b)]→[end]",
        ):
            with self.subTest(code=code), self.assertRaises(RuntimeError_) as caught:
                execute(compile_source("[☕ = 0]\n" + code), io.StringIO())
            self.assertNotIn("Did you mean:", caught.exception.diagnostic.hint)
            self.assertIn("check its spelling", caught.exception.diagnostic.hint)

    def test_typo_hint_ranking_limit_threshold_and_determinism(self):
        names = ("count_a", "count_b", "count_c", "count_d", "banana")
        for ordered in (names, tuple(reversed(names))):
            source = "[☕ = 0]\n[start]→" + "".join(
                f"[web {name} = 0]→" for name in ordered
            ) + "[chirp(count)]→[end]"
            program = compile_source(source)
            for _ in range(2):
                with self.assertRaises(RuntimeError_) as caught:
                    execute(program, io.StringIO())
                self.assertIn("Did you mean: count_d, count_c, count_b?", caught.exception.diagnostic.hint)
                self.assertNotIn("count_a", caught.exception.diagnostic.hint)
        for defined, missing, suggested in (("abc", "ab", True), ("abc", "a", False)):
            with self.subTest(defined=defined, missing=missing), self.assertRaises(RuntimeError_) as caught:
                execute(compile_source(
                    f"[☕ = 0]\n[start]→[web {defined} = 0]→[chirp({missing})]→[end]"
                ), io.StringIO())
            self.assertEqual("Did you mean:" in caught.exception.diagnostic.hint, suggested)

    def test_typo_example_cli_check_run_observation_and_repair(self):
        path = FIXTURES / "typo_variable.dso"
        for flags, controls in (([], None), (["--spidercam"], None), (["--spidercam-step"], "\n" * 3)):
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(path), *flags],
                    input=controls, capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(f"{path}:5:25: error: undefined variable: coutn", result.stderr)
                self.assertIn(">>[<<chirp(coutn)]", result.stderr)
                self.assertIn("Did you mean: count?", result.stderr)
                self.assertNotIn("finished", result.stderr)
        result = subprocess.run(
            [sys.executable, str(CLI), "check", str(path)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        output = io.StringIO()
        repaired = path.read_text(encoding="utf-8").replace("[chirp(coutn)]", "[chirp(count)]")
        self.assertEqual(execute(compile_source(repaired), output), 10)
        self.assertEqual(output.getvalue(), "0\n")

    def test_check_never_executes_or_reads_control_input(self):
        for path in (SPIDER_CARE, FIXTURES / "missing_variable.dso"):
            with (
                self.subTest(path=path),
                patch("drunkspider.execute") as executor,
                patch("sys.stdin") as controls,
                patch("sys.stdout", new_callable=io.StringIO) as output,
                patch("sys.stderr", new_callable=io.StringIO) as errors,
            ):
                self.assertEqual(main(["check", str(path)]), 0)
                executor.assert_not_called()
                controls.readline.assert_not_called()
                self.assertEqual((output.getvalue(), errors.getvalue()), ("", ""))

    def test_check_cli_compiles_without_runtime_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zero_cups.dso"
            source = LOOP.read_text(encoding="utf-8").replace("[☕ = 10]", "[☕ = 0]")
            path.write_bytes(b"\xef\xbb\xbf" + source.replace("\n", "\r\n").encode("utf-8"))
            for candidate in (path, SPIDER_CARE, HELLO):
                with self.subTest(path=candidate):
                    result = subprocess.run(
                        [sys.executable, str(CLI), "check", str(candidate)],
                        input="", capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_check_reuses_run_compile_and_warning_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            invalid_utf8 = Path(directory) / "invalid.dso"
            invalid_utf8.write_bytes(b"\xef\xbb\xbf\xff")
            for path, code in (
                (BROKEN_PATH, 2),
                (invalid_utf8, 2),
                (Path(directory) / "missing.dso", 2),
                (FIXTURES / "unreachable.dso", 0),
                (FIXTURES / "comments.dso", 0),
            ):
                with self.subTest(path=path):
                    results = [
                        subprocess.run(
                            [sys.executable, str(CLI), command, str(path)],
                            input="", capture_output=True, text=True, check=False, timeout=5,
                        )
                        for command in ("run", "check")
                    ]
                    self.assertEqual(results[1].returncode, code)
                    self.assertEqual(results[1].stdout, "")
                    self.assertTrue(results[1].stderr)
                    self.assertEqual(results[0].stderr, results[1].stderr)

    def test_check_strict_flag_positions_and_rejection(self):
        path = FIXTURES / "unreachable.dso"
        for candidate, code in ((LOOP, 0), (path, 2), (BROKEN_PATH, 2)):
            for arguments in (
                ["--strict-unreachable", str(candidate)],
                [str(candidate), "--strict-unreachable"],
            ):
                with self.subTest(arguments=arguments):
                    result = subprocess.run(
                        [sys.executable, str(CLI), "check", *arguments],
                        input="", capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual((result.returncode, result.stdout), (code, ""))
                    if candidate == path:
                        self.assertEqual(result.stderr.count(": warning:"), 2)
                        self.assertIn("--strict-unreachable rejects unreachable boxes", result.stderr)
                    elif candidate == BROKEN_PATH:
                        self.assertIn("broken path", result.stderr)
                        self.assertNotIn("rejects unreachable boxes", result.stderr)
                    else:
                        self.assertEqual(result.stderr, "")

    def test_check_rejects_observation_and_duplicate_flags(self):
        for flags, message in (
            (["--spidercam"], "only available with run"),
            (["--spidercam-step"], "only available with run"),
            (["--spidercam", "--spidercam-step"], "only available with run"),
            (["--strict-unreachable"] * 2, "only be specified once"),
        ):
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, str(CLI), "check", str(LOOP), *flags],
                    input="", capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn(message, result.stderr)
                self.assertNotIn("[SpiderCam", result.stderr)

    def test_caffeine_exhaustion_has_located_diagnostic(self):
        source = LOOP.read_text(encoding="utf-8")
        for cups, expected in ((0, ""), (2, "0\n1\n")):
            with self.subTest(cups=cups):
                program = compile_source(source.replace("[☕ = 10]", f"[☕ = {cups}]"))
                for _ in range(2):
                    output = io.StringIO()
                    with self.assertRaises(RuntimeError_) as caught:
                        execute(program, output)
                    diagnostic = caught.exception.diagnostic
                    self.assertIsNotNone(diagnostic)
                    self.assertEqual((diagnostic.row, diagnostic.offset), (5, 25))
                    self.assertEqual(diagnostic.message, "caffeine exhausted before while body")
                    self.assertIn("Remaining caffeine: 0", diagnostic.hint)
                    self.assertIn("condition is true", diagnostic.hint)
                    self.assertIn("loop condition", diagnostic.hint)
                    self.assertEqual(output.getvalue(), expected)

    def test_caffeine_cli_marks_box_in_all_observation_modes(self):
        source = SPIDER_CARE.read_text(encoding="utf-8").replace("[☕ = 3]", "[☕ = 2]", 1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tired.dso"
            path.write_bytes(b"\xef\xbb\xbf" + source.replace("\n", "\r\n").encode("utf-8"))
            for flags, controls in (
                ([], None), (["--spidercam"], None), (["--spidercam-step"], "\n" * 9),
            ):
                with self.subTest(flags=flags):
                    result = subprocess.run(
                        [sys.executable, str(CLI), "run", str(path), *flags],
                        input=controls, capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual((result.returncode, result.stdout), (1, "0\n1\n"))
                    self.assertIn(f"{path}:9:25: error: caffeine exhausted before while body", result.stderr)
                    self.assertIn("9 | [start]→[web count = 0]→>>[<<while (count < 3)]", result.stderr)
                    self.assertIn("code-point offset, not display cells", result.stderr)
                    self.assertIn("hint: Remaining caffeine: 0", result.stderr)
                    self.assertNotIn("finished", result.stderr)
                    if flags:
                        self.assertIn("before line=9 offset=25 caffeine=0]", result.stderr)
                        self.assertIn("variables: {count=2}", result.stderr)
                    if "--spidercam-step" in flags:
                        self.assertEqual(result.stderr.count("Enter: next box"), 9)

    def test_undefined_variable_diagnostic_for_each_read_context(self):
        for box in (
            "chirp(missing)", "web count = missing", "count = 1 + missing",
            "count = missing + 1",
        ):
            with self.subTest(box=box):
                source = f"[☕ = 0]\n[start]→[{box}]→[end]"
                output = io.StringIO()
                with self.assertRaises(RuntimeError_) as caught:
                    execute(compile_source(source), output)
                problem = caught.exception.diagnostic
                self.assertIsNotNone(problem)
                self.assertEqual((problem.row, problem.offset), (2, 9))
                self.assertEqual(problem.message, "undefined variable: missing")
                self.assertIn("Assign missing before reading", problem.hint)
                self.assertEqual(output.getvalue(), "")
        for condition in ("missing < 3", "1 < missing"):
            source = (
                f"[☕ = 0]\n[start]→[while ({condition})]─[true]→[end]\n"
                "        │\n        [false]\n        ↓\n        [end]"
            )
            with self.subTest(condition=condition), self.assertRaises(RuntimeError_) as caught:
                execute(compile_source(source), io.StringIO())
            self.assertEqual((caught.exception.diagnostic.row, caught.exception.diagnostic.offset), (2, 9))
            self.assertIn("undefined variable", str(caught.exception))
            self.assertNotIn("caffeine exhausted", str(caught.exception))

    def test_undefined_variable_cli_preserves_output_and_marks_actual_box(self):
        source = '[☕ = 0]\n[start]→[chirp("先に鳴く")]→[chirp(missing)]→[end]'
        offset = source.splitlines()[1].index("[chirp(missing)]") + 1
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.dso"
            path.write_bytes(b"\xef\xbb\xbf" + source.replace("\n", "\r\n").encode("utf-8"))
            for flags, controls in (([], None), (["--spidercam"], None), (["--spidercam-step"], "\n" * 3)):
                with self.subTest(flags=flags):
                    result = subprocess.run(
                        [sys.executable, str(CLI), "run", str(path), *flags],
                        input=controls, capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual((result.returncode, result.stdout), (1, "先に鳴く\n"))
                    self.assertIn(f"{path}:2:{offset}: error: undefined variable: missing", result.stderr)
                    self.assertIn(">>[<<chirp(missing)]", result.stderr)
                    self.assertIn("code-point offset, not display cells", result.stderr)
                    self.assertIn("hint: Assign missing", result.stderr)
                    self.assertNotIn("finished", result.stderr)

    def test_missing_variable_exercise_and_documented_repair(self):
        path = FIXTURES / "missing_variable.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn(f"{path}:5:9: error: undefined variable: count", result.stderr)
        source = path.read_text(encoding="utf-8")
        repaired = source.replace(
            "\n[start]→[chirp(count)]→[end]",
            "\n[start]→[web count = 0]→[chirp(count)]→[end]",
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(repaired), output), 10)
        self.assertEqual(output.getvalue(), "0\n")

    def test_later_or_unreachable_assignment_does_not_initialize_variable(self):
        for code in (
            "[start]→[chirp(count)]→[web count = 1]→[end]",
            "[start]→[chirp(count)]→[end]\n[web count = 1]→[end]",
            "[end]←[web count = count + 1]←[start]",
        ):
            with self.subTest(code=code), self.assertRaises(RuntimeError_) as caught:
                execute(compile_source("[☕ = 0]\n" + code), io.StringIO())
            self.assertIsNotNone(caught.exception.diagnostic)
            self.assertIn("undefined variable: count", str(caught.exception))

    def test_repair_exercise_reports_documented_gap(self):
        source = BROKEN_PATH.read_text(encoding="utf-8")
        with self.assertRaises(CompileError) as caught:
            compile_source(source)
        problem = caught.exception.diagnostics[0]
        self.assertEqual((problem.row, problem.offset), (7, 10))
        self.assertIn("broken path; expected a wire or source box", problem.message)
        self.assertIn("line 5, code-point offset 8", problem.hint)
        for flags in ([], ["--spidercam-step"]):
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(BROKEN_PATH), *flags],
                    input="", capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn(f"{BROKEN_PATH}:7:10: error:", result.stderr)
                self.assertIn(">>↓<<", result.stderr)
                self.assertNotIn("[SpiderCam", result.stderr)

    def test_repair_exercise_documented_fix_and_steps(self):
        source = BROKEN_PATH.read_text(encoding="utf-8")
        repaired = source.replace("[start] ─┐", "[start]──┐", 1)
        self.assertNotEqual(source, repaired)
        program = compile_source(repaired)
        self.assertEqual(program.execution_map.warnings, ())
        output = io.StringIO()
        self.assertEqual(execute(program, output), 10)
        self.assertEqual(output.getvalue(), "道がつながった！\n")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "repaired_path.dso"
            path.write_text(repaired, encoding="utf-8")
            for flags, controls in (
                (["--strict-unreachable"], None),
                (["--spidercam-step"], "\n\n"),
            ):
                with self.subTest(flags=flags):
                    result = subprocess.run(
                        [sys.executable, str(CLI), "run", str(path), *flags],
                        input=controls, capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual((result.returncode, result.stdout), (0, "道がつながった！\n"))
                    if "--spidercam-step" in flags:
                        self.assertEqual(result.stderr.count("Enter: next box"), 2)
                        self.assertIn("step=3 finished line=10 offset=10 caffeine=10]", result.stderr)
                    else:
                        self.assertEqual(result.stderr, "")

    def test_repair_exercise_deleting_gap_does_not_fix_alignment(self):
        source = BROKEN_PATH.read_text(encoding="utf-8")
        with self.assertRaises(CompileError):
            compile_source(source.replace("[start] ─┐", "[start]─┐", 1))

    def test_spider_care_example_finishes_with_empty_cup(self):
        program = compile_source(SPIDER_CARE.read_text(encoding="utf-8"))
        self.assertEqual(program.execution_map.warnings, ())
        output = io.StringIO()
        self.assertEqual(execute(program, output), 0)
        self.assertEqual(output.getvalue(), "0\n1\n2\nおしごと完了！\n")

    def test_spider_care_cli_normal_strict_and_stepping(self):
        for flags, controls in (
            ([], None), (["--strict-unreachable"], None),
            (["--spidercam-step", "--strict-unreachable"], "\n" * 13),
        ):
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(SPIDER_CARE), *flags],
                    input=controls, capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "0\n1\n2\nおしごと完了！\n")
                if "--spidercam-step" in flags:
                    self.assertEqual(result.stderr.count("[SpiderCam step="), 14)
                    self.assertEqual(result.stderr.count("Enter: next box"), 13)
                    self.assertIn("step=14 finished line=15 offset=25 caffeine=0]", result.stderr)
                    self.assertIn("variables: {count=3}", result.stderr)
                    self.assertIn("// 🕷️飼育入門", result.stderr)
                else:
                    self.assertEqual(result.stderr, "")

    def test_spider_care_two_cups_never_prints_completion(self):
        source = SPIDER_CARE.read_text(encoding="utf-8").replace("[☕ = 3]", "[☕ = 2]", 1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tired_spider.dso"
            path.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path)],
                capture_output=True, text=True, check=False, timeout=5,
            )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "0\n1\n")
        self.assertIn("line 9, column 25", result.stderr)
        self.assertIn("error: caffeine exhausted before while body", result.stderr)

    def test_internal_comment_rows_preserve_source_and_warning_positions(self):
        source = (
            '[☕ = 10]\n[start]→[chirp("a//b")]→[end]\n'
            '  // 説明 [unknown] ↑ ─ "unterminated\n'
            '[chirp(missing)]→[end]'
        )
        program = compile_source(source)
        self.assertEqual(
            [(item.row, item.offset) for item in program.execution_map.warnings],
            [(4, 1), (4, 18)],
        )
        output, observation = io.StringIO(), io.StringIO()
        self.assertEqual(execute(program, output, observation=observation), 10)
        self.assertEqual(output.getvalue(), "a//b\n")
        self.assertIn('   3 |   // 説明 [unknown] ↑ ─ "unterminated', observation.getvalue())
        self.assertEqual(observation.getvalue().count("[SpiderCam step="), 3)

    def test_comment_rows_do_not_bridge_vertical_or_curved_paths(self):
        cases = (
            "[start]\n// gap\n↓\n[end]",
            "[start]\n↓\n  // gap\n[end]",
            "[end]\n// gap\n↑\n[start]",
            "[end]\n↑\n // gap\n[start]",
            "[start]─┐\n// gap\n        ↓\n        [end]",
            "[start]─┐\n        │\n// gap\n        ↓\n        [end]",
        )
        for code in cases:
            with self.subTest(code=code), self.assertRaises(CompileError) as caught:
                compile_source("[☕ = 10]\n" + code)
            self.assertNotIn("unsupported map character '/'", str(caught.exception))
            self.assertTrue(any(
                text in str(caught.exception) for text in ("broken path", "arrow must point into a box")
            ))

    def test_inline_comment_reports_first_slash(self):
        for code in (
            "[start]→[end] // note",
            "[start]→// note",
            "[start]─// note",
            '[start]→[chirp("a//b")]→[end]// note',
        ):
            with self.subTest(code=code), self.assertRaises(CompileError) as caught:
                compile_source("[☕ = 10]\n" + code)
            problem = caught.exception.diagnostics[0]
            self.assertEqual((problem.row, problem.offset), (2, code.index("// note") + 1))
            self.assertEqual(problem.message, "comments must be on their own line")
            self.assertIn("separate line", problem.hint)

    def test_comment_prefix_only_allows_ascii_spaces(self):
        for prefix in ("\u00a0", "\u3000"):
            with self.subTest(prefix=prefix), self.assertRaises(CompileError):
                compile_source("[☕ = 10]\n[start]→[end]\n" + prefix + "// note\n[end]")

    def test_comments_example_cli_and_strict_mode(self):
        path = FIXTURES / "comments.dso"
        for flags, status, expected in (
            ([], 0, "On the path!\n"), (["--strict-unreachable"], 2, ""),
        ):
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), *flags],
                capture_output=True, text=True, check=False, timeout=5,
            )
            self.assertEqual((result.returncode, result.stdout), (status, expected))
            self.assertEqual(result.stderr.count(": warning:"), 2)
            self.assertIn(f"{path}:7:1: warning:", result.stderr)

    def test_comment_row_cli_gap_has_no_output_or_step_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gap.dso"
            path.write_text("[☕ = 10]\n[start]\n// gap\n↓\n[end]", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), "--spidercam-step"],
                input="", capture_output=True, text=True, check=False, timeout=5,
            )
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn(f"{path}:4:1: error:", result.stderr)
        self.assertIn("broken path", result.stderr)
        self.assertNotIn("[SpiderCam", result.stderr)

    def test_unreachable_boxes_warn_but_do_not_execute(self):
        source = '[☕ = 10]\n[start]→[chirp(1)]→[end]\n[chirp(missing)]→[end]'
        program = compile_source(source)
        warnings = program.execution_map.warnings
        self.assertEqual([(item.row, item.offset) for item in warnings], [(3, 1), (3, 18)])
        self.assertTrue(all(item.severity == "warning" for item in warnings))
        output, observation = io.StringIO(), io.StringIO()
        self.assertEqual(execute(program, output, observation=observation), 10)
        self.assertEqual(output.getvalue(), "1\n")
        self.assertEqual(observation.getvalue().count("[SpiderCam step="), 3)
        self.assertNotIn(">>[chirp(missing)]<<", observation.getvalue())

    def test_unreachable_cli_normal_and_strict(self):
        path = FIXTURES / "unreachable.dso"
        for flags, expected_code, expected_output in (
            ([], 0, "On the path!\n"),
            (["--strict-unreachable"], 2, ""),
            (["--spidercam-step", "--strict-unreachable"], 2, ""),
        ):
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", *flags, str(path)],
                    input="", capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, expected_code)
                self.assertEqual(result.stdout, expected_output)
                self.assertEqual(result.stderr.count(": warning:"), 2)
                self.assertIn(f"{path}:5:1: warning:", result.stderr)
                self.assertNotIn("[SpiderCam", result.stderr)
                if flags:
                    self.assertIn("--strict-unreachable prevents execution", result.stderr)

    def test_strict_unreachable_allows_reachable_loop_and_flag_positions(self):
        for arguments in (
            ["--strict-unreachable", str(LOOP)], [str(LOOP), "--strict-unreachable"],
        ):
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", *arguments],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "0\n1\n2\n", ""))
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(LOOP), "--strict-unreachable", "--strict-unreachable"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("only be specified once", result.stderr)

    def test_constant_while_both_exits_are_statically_reachable(self):
        for condition in ("true", "false"):
            source = (
                f"[☕ = 1]\n[start]→[while ({condition})]─[true]→[end]\n"
                "        │\n        [false]\n        ↓\n        [end]"
            )
            self.assertEqual(compile_source(source).execution_map.warnings, ())

    def test_unreachable_while_and_labels(self):
        source = (
            "[☕ = 0]\n[start]→[end]\n"
            "[while (true)]─[true]→[end]\n│\n[false]\n↓\n[end]"
        )
        program = compile_source(source)
        self.assertEqual(
            [(item.row, item.offset) for item in program.execution_map.warnings],
            [(3, 1), (3, 23), (7, 1)],
        )
        self.assertEqual(execute(program, io.StringIO()), 0)

    def test_unreachable_malformed_boxes_and_cycles_remain_errors(self):
        for code, message in (
            ("[start]→[end]\n[chirp(1)]", "output paths"),
            ("[start]→[end]\n[unknown]→[end]", "unsupported"),
            ("[start]→[end]\n┌──────────┐\n↓          │\n[chirp(0)]─┘", "non-caffeine-consuming cycle"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(CompileError, message):
                compile_source("[☕ = 0]\n" + code)

    def test_strict_unreachable_does_not_replace_compile_errors(self):
        source = "[☕ = 0]\n[start]→[end]\n[chirp(1)]"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.dso"
            path.write_text(source, encoding="utf-8")
            for flags in ([], ["--strict-unreachable"]):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(path), *flags],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(":3:1: warning: unreachable box", result.stderr)
                self.assertIn("requires 1 output paths; got 0", result.stderr)

    def test_malformed_trace_does_not_invent_reachability_warnings(self):
        with self.assertRaises(CompileError) as caught:
            compile_source("[☕ = 0]\n[start]→[end]\n→[chirp(1)]")
        self.assertEqual(caught.exception.warnings, ())
        self.assertIn("broken path", str(caught.exception))

    def test_warning_on_additional_input_to_while(self):
        source = (
            "[☕ = 0]\n        [chirp(9)]\n        ↓\n"
            "[start]→[while (false)]─[true]→[end]\n"
            "        │\n        [false]\n        ↓\n        [end]"
        )
        program = compile_source(source)
        self.assertEqual([(item.row, item.offset) for item in program.execution_map.warnings], [(2, 9)])
        self.assertEqual(execute(program, io.StringIO()), 0)

    def test_upward_hello_cli_and_stepping(self):
        for flags, controls in (([], None), (["--spidercam-step"], "\n\n")):
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(HELLO_UP), *flags],
                    input=controls, capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout), (0, "Hello, World!\n"))
                if flags:
                    frames = result.stderr.split("[SpiderCam ")[1:]
                    self.assertEqual(len(frames), 3)
                    for frame, row in zip(frames, (7, 5, 3)):
                        self.assertIn(f"line={row} offset=1 caffeine=10]", frame)
                    self.assertIn("finished", frames[-1])
                    self.assertEqual(result.stderr.count("Enter: next box"), 2)
                else:
                    self.assertEqual(result.stderr, "")

    def test_upward_execution_order_and_box_alignment(self):
        source = (
            "[☕ = 10]\n"
            "   [end]\n"
            "    ↑\n"
            '  [chirp(count)]\n'
            "   ↑\n"
            " [web count = 42]\n"
            "  ↑\n"
            "[start]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source), output), 10)
        self.assertEqual(output.getvalue(), "42\n")

    def test_upward_curved_connection(self):
        source = '[☕ = 10]\n[end]\n↑\n│\n└──[start]'
        self.assertEqual(execute(compile_source(source), io.StringIO()), 10)

    def test_upward_while_exit_and_caffeine(self):
        for condition, expected_caffeine in (("true", 0), ("false", 1)):
            with self.subTest(condition=condition):
                source = (
                    "[☕ = 1]\n        [end]\n        ↑\n        [true]\n        │\n"
                    f"[start]→[while ({condition})]─[false]→[end]"
                )
                self.assertEqual(execute(compile_source(source), io.StringIO()), expected_caffeine)

    def test_loop_returning_from_below_with_upward_arrow(self):
        prefix = "[web count = 0]→"
        row = prefix + "[while (count < 3)]─[true]→[count = count + 1]┐"
        column = len(prefix)
        corner = len(row) - 1
        source = "\n".join((
            "[☕ = 3]",
            "[start]" + " " * (column - len("[start]")) + "[end]",
            "│" + " " * (column - 1) + "↑",
            "│" + " " * (column - 1) + "[false]",
            "↓" + " " * (column - 1) + "│",
            row,
            " " * column + "↑" + " " * (corner - column - 1) + "│",
            " " * column + "└" + "─" * (corner - column - 1) + "┘",
        ))
        self.assertEqual(execute(compile_source(source), io.StringIO()), 0)

    def test_upward_invalid_connections(self):
        cases = (
            "[end]\n↑\n\n[start]",
            "[end]\n\n↑\n[start]",
            "[end]\n ↑\n  [start]",
            "[end]\n       ↑\n[start]",
            "[end]\n↑\n └──[start]",
            "[end]\n↑\n┌──[start]",
        )
        for code in cases:
            with self.subTest(code=code), self.assertRaises(CompileError):
                compile_source("[☕ = 10]\n" + code)

    def test_upward_missing_endpoints_diagnostics(self):
        for code, row, message in (
            ("↑\n[start]", 2, "arrow must point into a box"),
            ("[end]\n↑", 3, "broken path"),
            ("↑", 2, "source is also missing"),
        ):
            with self.subTest(code=code), self.assertRaises(CompileError) as caught:
                compile_source("[☕ = 10]\n" + code)
            problem = caught.exception.diagnostics[0]
            self.assertEqual((problem.row, problem.offset), (row, 1))
            self.assertIn(message, problem.message)

    def test_upward_unicode_columns_not_guessed(self):
        for code in (
            '[end]\n         ↑\n[chirp("漢")]\n↑\n[start]',
            '[end]\n↑\n[chirp("漢")]\n         ↑\n        [start]',
        ):
            with self.subTest(code=code), self.assertRaisesRegex(CompileError, "Unicode cell alignment"):
                compile_source("[☕ = 10]\n" + code)

    def test_map_syntax_diagnostics_point_to_box_or_character(self):
        cases = (
            ("[start]→[chirpp(1)]→[end]", 9, "unsupported or invalid box", "[start]→>>[<<chirpp(1)]"),
            (r'[start]→[chirp("bad\q")]→[end]', 9, "unsupported escape", "[start]→>>[<<chirp"),
            ("[start]→[chirp(0)→[end]", 9, "expected an instruction box", "[start]→>>[<<chirp"),
            ("[start]→[end] x", 15, "unsupported map character", "[start]→[end] >>x<<"),
        )
        for code, offset, message, marker in cases:
            with self.subTest(code=code), self.assertRaises(CompileError) as caught:
                compile_source("[☕ = 10]\n" + code)
            problem = caught.exception.diagnostics[0]
            self.assertEqual((problem.row, problem.offset), (2, offset))
            self.assertIn(message, problem.message)
            rendered = problem.render(Path("test.dso"), ["[☕ = 10]", code])
            self.assertIn(f"test.dso:2:{offset}: error:", rendered)
            self.assertIn(marker, rendered)
            self.assertIn("code-point offset, not display cells", rendered)

    def test_arrow_diagnostics_are_anchored_to_arrow(self):
        cases = (
            ("[start]→", 8, "arrow must point into a box"),
            ("→[end]", 1, "broken path"),
            ("←", 1, "source is also missing"),
            ("[start]\n↓", 1, "arrow must point into a box"),
        )
        for code, offset, message in cases:
            with self.subTest(code=code), self.assertRaises(CompileError) as caught:
                compile_source("[☕ = 10]\n" + code)
            problem = caught.exception.diagnostics[0]
            self.assertEqual(problem.row, 3 if "\n" in code else 2)
            self.assertEqual(problem.offset, offset)
            self.assertIn(message, problem.message)

    def test_broken_curve_reports_arrow_and_trace_stop(self):
        source = "[☕ = 10]\n[start] ─┐\n         ↓\n         [end]"
        with self.assertRaises(CompileError) as caught:
            compile_source(source)
        problem = caught.exception.diagnostics[0]
        self.assertEqual((problem.row, problem.offset), (3, 10))
        self.assertIn("broken path", problem.message)
        self.assertIn("line 2, code-point offset 8", problem.hint)
        self.assertIn("spaces are not wires", problem.hint)

    def test_corner_direction_error_marks_corner(self):
        with self.assertRaises(CompileError) as caught:
            compile_source("[☕ = 10]\n[start]─┘\n        ↓\n        [end]")
        problem = caught.exception.diagnostics[0]
        self.assertEqual((problem.row, problem.offset), (2, 9))
        self.assertIn("wire direction", problem.message)
        self.assertIn("ports", problem.hint)

    def test_trace_leaving_map_does_not_report_zero_coordinates(self):
        with self.assertRaises(CompileError) as caught:
            compile_source("[☕ = 10]\n→[end]")
        problem = caught.exception.diagnostics[0]
        self.assertIn("leaves the source map", problem.hint)
        self.assertNotIn("offset 0", problem.hint)

    def test_unused_wires_and_missing_box_connections_are_reported_together(self):
        with self.assertRaises(CompileError) as caught:
            compile_source("[☕ = 10]\n[start] [end]\n──")
        problems = caught.exception.diagnostics
        self.assertEqual([(item.row, item.offset) for item in problems], [(2, 1), (3, 1)])
        self.assertIn("output paths", problems[0].message)
        self.assertIn("wire is not part", problems[1].message)
        self.assertEqual([(item.row, item.offset) for item in caught.exception.warnings], [(2, 9)])

    def test_disconnected_boxes_report_input_output_counts_separately(self):
        with self.assertRaises(CompileError) as caught:
            compile_source("[☕ = 10]\n[start] [end]")
        problems = caught.exception.diagnostics
        self.assertEqual([(item.row, item.offset) for item in problems], [(2, 1)])
        self.assertIn("requires 1 output paths; got 0", problems[0].message)
        self.assertIn("unreachable box", caught.exception.warnings[0].message)

    def test_unused_wire_components_are_grouped_by_matching_ports(self):
        source = "[☕ = 10]\n[start]→[end]\n┌──┐  ──\n│  │\n└──┘\n─│"
        with self.assertRaises(CompileError) as caught:
            compile_source(source)
        problems = caught.exception.diagnostics
        self.assertEqual(
            [(item.row, item.offset) for item in problems], [(3, 1), (3, 7), (6, 1), (6, 2)],
        )
        self.assertTrue(all("wire is not part" in item.message for item in problems))

    def test_diagnostic_offset_does_not_guess_unicode_width(self):
        code = '[start]→[chirp("漢🕷")]→[oops]→[end]'
        with self.assertRaises(CompileError) as caught:
            compile_source("[☕ = 10]\n" + code)
        problem = caught.exception.diagnostics[0]
        self.assertEqual(problem.offset, code.index("[oops]") + 1)
        rendered = problem.render(Path("unicode.dso"), ["[☕ = 10]", code])
        self.assertIn(">>[<<oops]", rendered)
        self.assertIn("not display cells", rendered)

    def test_diagnostics_cli_marks_each_problem_and_never_starts_spidercam(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.dso"
            path.write_bytes(b"\xef\xbb\xbf" + "[☕ = 10]\r\n[start] [end]\r\n".encode("utf-8"))
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), "--spidercam-step"],
                input="", capture_output=True, text=True, check=False, timeout=5,
            )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn(f"{path}:2:1: error:", result.stderr)
        self.assertIn(f"{path}:2:9: warning:", result.stderr)
        self.assertIn(">>[<<start]", result.stderr)
        self.assertIn(">>[<<end]", result.stderr)
        self.assertNotIn("[SpiderCam", result.stderr)

    def test_spidercam_step_waits_before_each_side_effect(self):
        output, observation = io.StringIO(), io.StringIO()
        testcase = self

        class Controls(io.StringIO):
            def readline(self, size=-1):
                reads = self.tell()
                frames = observation.getvalue().split("[SpiderCam ")[1:]
                testcase.assertEqual(len(frames), reads + 1)
                testcase.assertEqual(output.getvalue(), "")
                if reads == 2:
                    testcase.assertIn("variables: {count=1}", frames[-1])
                    testcase.assertIn(">>[chirp(count)]<<", frames[-1])
                return super().readline(size)

        source = "[☕ = 0]\n[start]→[web count = 1]→[chirp(count)]→[end]"
        controls = Controls("\n\n\n")
        self.assertEqual(
            execute(compile_source(source), output, observation=observation, step_input=controls), 0,
        )
        self.assertEqual(controls.tell(), 3)
        self.assertEqual(output.getvalue(), "1\n")
        self.assertIn("finished", observation.getvalue())

    def test_spidercam_step_cli_completes_loop(self):
        for arguments in (
            ["--spidercam-step", str(LOOP)],
            [str(LOOP), "--spidercam-step", "--spidercam"],
        ):
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", *arguments],
                    input="\n" * 12, capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "0\n1\n2\n")
                self.assertEqual(result.stderr.count("Enter: next box"), 12)
                self.assertIn("step=13 finished", result.stderr)

    def test_spidercam_step_quit_and_eof_are_interruptions(self):
        for controls, expected, last_step in (("q\n", "", 1), ("", "", 1), ("\n" * 4, "0\n", 5)):
            with self.subTest(controls=controls):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(LOOP), "--spidercam-step"],
                    input=controls, capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 130)
                self.assertEqual(result.stdout, expected)
                self.assertIn(f"step={last_step} before", result.stderr)
                self.assertIn("interrupted", result.stderr)
                self.assertNotIn("finished", result.stderr)

    def test_spidercam_step_unknown_command_does_not_advance(self):
        output, observation = io.StringIO(), io.StringIO()
        with self.assertRaises(ExecutionInterrupted):
            execute(
                compile_source(HELLO.read_text(encoding="utf-8")), output,
                observation=observation, step_input=io.StringIO("invalid\nq\n"),
            )
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(observation.getvalue().count("[SpiderCam step="), 1)
        self.assertIn("Unknown command", observation.getvalue())

    def test_spidercam_step_control_errors(self):
        class BrokenInput(io.StringIO):
            def readline(self, size=-1):
                raise OSError("controls unavailable")

        with self.assertRaisesRegex(RuntimeError_, "control I/O failed"):
            execute(
                compile_source(HELLO.read_text(encoding="utf-8")), io.StringIO(),
                observation=io.StringIO(), step_input=BrokenInput(),
            )
        with self.assertRaisesRegex(ValueError, "requires an observation stream"):
            execute(
                compile_source(HELLO.read_text(encoding="utf-8")), io.StringIO(),
                step_input=io.StringIO(),
            )

    def test_spidercam_step_ctrl_c_returns_130(self):
        with (
            patch("sys.stdin") as controls,
            patch("sys.stderr", new_callable=io.StringIO) as errors,
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            controls.readline.side_effect = KeyboardInterrupt
            self.assertEqual(main(["run", str(LOOP), "--spidercam-step"]), 130)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("interrupted by user", errors.getvalue())
        self.assertNotIn("finished", errors.getvalue())

    def test_spidercam_step_duplicate_and_bad_source_do_not_wait(self):
        for arguments in (
            [str(LOOP), "--spidercam-step", "--spidercam-step"],
            [str(LOOP.parent / "missing.dso"), "--spidercam-step"],
        ):
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", *arguments],
                    input="", capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("Enter: next box", result.stderr)

    def test_spidercam_step_preserves_caffeine_failure(self):
        source = LOOP.read_text(encoding="utf-8").replace("[☕ = 10]", "[☕ = 0]")
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted"):
            execute(
                compile_source(source), io.StringIO(),
                observation=observation, step_input=io.StringIO("\n" * 3),
            )
        self.assertIn("caffeine=0", observation.getvalue())
        self.assertNotIn("finished", observation.getvalue())

    def test_spidercam_loop_frames_and_output_isolation(self):
        program = compile_source(LOOP.read_text(encoding="utf-8"))
        output, observation = io.StringIO(), io.StringIO()
        self.assertEqual(execute(program, output, observation=observation), 7)
        self.assertEqual(output.getvalue(), "0\n1\n2\n")
        frames = observation.getvalue().split("[SpiderCam ")[1:]
        self.assertEqual(len(frames), 13)
        self.assertTrue(frames[0].startswith("step=1 before line=5 offset=1 caffeine=10]"))
        self.assertIn("variables: {}\n", frames[0])
        self.assertIn(">>[start]<<", frames[0])
        self.assertIn(">>[web count = 0]<<", frames[1])
        conditions = [frame for frame in frames if ">>[while (count < 3)]<<" in frame]
        self.assertEqual(len(conditions), 4)
        for frame, count in zip(conditions, range(4)):
            self.assertIn(f"caffeine={10 - count}]", frame)
            self.assertIn(f"variables: {{count={count}}}", frame)
        self.assertTrue(frames[-1].startswith("step=13 finished line=9 offset=25 caffeine=7]"))
        self.assertIn(">>[end]<<", frames[-1])

    def test_spidercam_cli_flag_positions(self):
        for arguments in (
            ["--spidercam", str(LOOP)], [str(LOOP), "--spidercam"],
        ):
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", *arguments],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "0\n1\n2\n")
                self.assertIn("[SpiderCam step=1 before", result.stderr)
                self.assertIn("step=13 finished", result.stderr)

    def test_spidercam_reports_state_before_caffeine_failure(self):
        source = LOOP.read_text(encoding="utf-8").replace("[☕ = 10]", "[☕ = 2]")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tired.dso"
            path.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), "--spidercam"],
                capture_output=True, text=True, check=False, timeout=5,
            )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "0\n1\n")
        last_frame = result.stderr.split("[SpiderCam ")[-1]
        self.assertIn("before line=5 offset=25 caffeine=0]", last_frame)
        self.assertIn("variables: {count=2}", last_frame)
        self.assertIn("caffeine exhausted", last_frame)
        self.assertNotIn("finished", result.stderr)

    def test_spidercam_invalid_source_has_no_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.dso"
            path.write_text("[☕ = 10]\n[start]→[unknown]→[end]", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), "--spidercam"],
                capture_output=True, text=True, check=False, timeout=5,
            )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("[SpiderCam ", result.stderr)
        self.assertIn("unsupported", result.stderr)

    def test_spidercam_duplicate_flag_is_rejected(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "run", "--spidercam", str(LOOP), "--spidercam"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("[SpiderCam ", result.stderr)
        self.assertIn("only be specified once", result.stderr)

    def test_spidercam_marks_exact_box_with_unicode_contents(self):
        for code, expected in (
            ('[start]→[chirp("こんにちは")]→[end]', "こんにちは\n"),
            ('[end]←[chirp("こんにちは")]←[start]', "こんにちは\n"),
        ):
            with self.subTest(code=code):
                output, observation = io.StringIO(), io.StringIO()
                program = compile_source("[☕ = 0]\n" + code)
                self.assertEqual(execute(program, output, observation=observation), 0)
                frames = observation.getvalue().split("[SpiderCam ")[1:]
                for frame, box in zip(frames, ("[start]", '[chirp("こんにちは")]', "[end]")):
                    self.assertIn(">>" + box + "<<", frame)
                    self.assertEqual(frame.count(">>"), 1)
                self.assertEqual(output.getvalue(), expected)

    def test_spidercam_output_failure_is_not_ignored(self):
        class BrokenOutput(io.StringIO):
            def write(self, text):
                raise OSError("observation unavailable")

        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "SpiderCam output failed"):
            execute(compile_source(HELLO.read_text(encoding="utf-8")), output, observation=BrokenOutput())
        self.assertEqual(output.getvalue(), "")

    def test_spidercam_runtime_error_does_not_claim_success(self):
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable"):
            execute(
                compile_source("[☕ = 0]\n[start]→[chirp(missing)]→[end]"),
                io.StringIO(), observation=observation,
            )
        self.assertIn(">>[chirp(missing)]<<", observation.getvalue())
        self.assertNotIn("finished", observation.getvalue())

    def test_spidercam_encoding_failure_is_runtime_error(self):
        source = '[☕ = 0]\n[start]→[chirp("こんにちは")]→[end]'
        with io.TextIOWrapper(io.BytesIO(), encoding="ascii") as observation:
            with self.assertRaisesRegex(RuntimeError_, "SpiderCam output failed"):
                execute(compile_source(source), io.StringIO(), observation=observation)

    def test_chirp_encoding_failure_preserves_prior_output_and_reports_error(self):
        source = (
            '[☕ = 0]\n[start]→[chirp("before")]→'
            '[chirp("\\u{1F577}")]→[chirp("after")]→[end]'
        )
        program = compile_source(source)
        for stepping in (False, True):
            with self.subTest(stepping=stepping):
                binary = io.BytesIO()
                observation = io.StringIO()
                with io.TextIOWrapper(binary, encoding="ascii", errors="strict") as output:
                    with self.assertRaisesRegex(
                        RuntimeError_, "output failed; some output may already have been written"
                    ) as caught:
                        execute(
                            program, output, observation=observation,
                            step_input=io.StringIO("\n" * 10) if stepping else None,
                        )
                    self.assertIsInstance(caught.exception.__cause__, UnicodeEncodeError)
                    self.assertEqual(binary.getvalue(), b"before\n")
                    self.assertIn('>>[chirp("\\u{1F577}")]<<', observation.getvalue())
                    self.assertNotIn("finished", observation.getvalue())

        binary = io.BytesIO()
        with io.TextIOWrapper(binary, encoding="ascii", errors="strict") as output:
            with self.assertRaisesRegex(ExecutionInterrupted, "interrupted by user"):
                execute(
                    program, output, observation=io.StringIO(),
                    step_input=io.StringIO("\n\nq\n"),
                )
            self.assertEqual(binary.getvalue(), b"before\n")

        class BrokenOutput(io.StringIO):
            def write(self, text):
                raise OSError("output unavailable")

        with self.assertRaisesRegex(RuntimeError_, "output failed") as caught:
            execute(program, BrokenOutput())
        self.assertIsInstance(caught.exception.__cause__, OSError)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "encoding.dso"
            path.write_text(source, encoding="utf-8")
            for encoding, expected_code, expected_stdout in (
                ("ascii:strict", 1, b"before\n"),
                ("utf-8:strict", 0, "before\n🕷\nafter\n".encode()),
            ):
                with self.subTest(encoding=encoding):
                    result = subprocess.run(
                        [sys.executable, str(CLI), "run", str(path)],
                        env={**os.environ, "PYTHONIOENCODING": encoding},
                        capture_output=True, check=False, timeout=5,
                    )
                    self.assertEqual(result.returncode, expected_code, result.stderr)
                    self.assertEqual(result.stdout, expected_stdout)
                    if expected_code:
                        self.assertIn(b"output failed; some output may already have been written", result.stderr)
                        self.assertNotIn(b"Traceback", result.stderr)
                    else:
                        self.assertEqual(result.stderr, b"")

    def test_loop_example_and_caffeine_boundaries(self):
        source = LOOP.read_text(encoding="utf-8")
        for caffeine, initial, expected, remaining in (
            (10, 0, "0\n1\n2\n", 7),
            (10000, 0, "0\n1\n2\n", 9997),
            (3, 0, "0\n1\n2\n", 0),
            (0, 3, "", 0),
        ):
            with self.subTest(caffeine=caffeine, initial=initial):
                code = source.replace("[☕ = 10]", f"[☕ = {caffeine}]")
                code = code.replace("web count = 0", f"web count = {initial}")
                output = io.StringIO()
                self.assertEqual(execute(compile_source(code), output), remaining)
                self.assertEqual(output.getvalue(), expected)

    def test_loop_caffeine_exhaustion_cli(self):
        source = LOOP.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "loop.dso"
            for caffeine, expected in ((2, "0\n1\n"), (0, "")):
                with self.subTest(caffeine=caffeine):
                    path.write_text(
                        source.replace("[☕ = 10]", f"[☕ = {caffeine}]"), encoding="utf-8",
                    )
                    result = subprocess.run(
                        [sys.executable, str(CLI), "run", str(path)],
                        capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, expected)
                    self.assertIn(str(path), result.stderr)
                    self.assertIn("caffeine exhausted", result.stderr)
                    self.assertIn("line 5, column 25", result.stderr)

    def test_loop_example_cli(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(LOOP)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "0\n1\n2\n", ""))

    def test_execution_resets_variables_and_caffeine(self):
        program = compile_source(LOOP.read_text(encoding="utf-8"))
        for _ in range(2):
            output = io.StringIO()
            self.assertEqual(execute(program, output), 7)
            self.assertEqual(output.getvalue(), "0\n1\n2\n")
        self.assertEqual(program.caffeine, 10)

    def test_while_without_return_path(self):
        for condition, caffeine, expected, remaining in (
            ("true", 1, "1\n", 0), ("false", 0, "", 0),
        ):
            source = (
                f"[☕ = {caffeine}]\n"
                f"[start]→[while ({condition})]─[true]→[chirp(1)]→[end]\n"
                "        │\n"
                "        [false]\n"
                "        ↓\n"
                "        [end]"
            )
            output = io.StringIO()
            self.assertEqual(execute(compile_source(source), output), remaining)
            self.assertEqual(output.getvalue(), expected)

    def test_numeric_comparison_operators(self):
        for condition, expected in (
            ("1 < 2", "1\n"), ("2 <= 2", "1\n"), ("3 > 2", "1\n"),
            ("3 >= 3", "1\n"), ("2 == 2", "1\n"), ("1 != 2", "1\n"),
            ("2 < 1", ""), ("2 != 2", ""),
        ):
            with self.subTest(condition=condition):
                source = (
                    f"[☕ = 1]\n[start]→[while ({condition})]─[true]→[chirp(1)]→[end]\n"
                    "        │\n        [false]\n        ↓\n        [end]"
                )
                output = io.StringIO()
                self.assertEqual(execute(compile_source(source), output), 0 if expected else 1)
                self.assertEqual(output.getvalue(), expected)

    def test_condition_error_precedes_caffeine_check(self):
        source = (
            "[☕ = 0]\n[start]→[while (missing < 3)]─[true]→[end]\n"
            "        │\n        [false]\n        ↓\n        [end]"
        )
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: missing"):
            execute(compile_source(source), io.StringIO())

    def test_left_facing_while_exit(self):
        prefix = "[end]←[chirp(1)]←[true]─"
        source = "\n".join((
            "[☕ = 1]",
            prefix + "[while (true)]←[start]",
            " " * len(prefix) + "│",
            " " * len(prefix) + "[false]",
            " " * len(prefix) + "↓",
            " " * len(prefix) + "[end]",
        ))
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source), output), 0)
        self.assertEqual(output.getvalue(), "1\n")

    def test_curved_while_exit(self):
        row = "[start]→[while (true)]─[true]┐"
        corner = len(row) - 1
        source = "\n".join((
            "[☕ = 1]", row,
            "        │" + " " * (corner - 9) + "│",
            "        [false]" + " " * (corner - 15) + "↓",
            "        ↓" + " " * (corner - 9) + "[end]",
            "        [end]",
        ))
        self.assertEqual(execute(compile_source(source), io.StringIO()), 0)

    def test_upward_while_exit_uses_label_left_column(self):
        source = (
            "[☕ = 1]\n        ┌→[end]\n        [true]\n        │\n"
            "[start]→[while (true)]\n        │\n        [false]\n"
            "        ↓\n        [end]"
        )
        self.assertEqual(execute(compile_source(source), io.StringIO()), 0)

    def test_nested_whiles_share_caffeine(self):
        prefix = "[start]→[while (true)]─[true]→"
        row = prefix + "[while (true)]─[true]→[chirp(1)]┘"
        inner = len(prefix)
        corner = len(row) - 1
        source = "\n".join((
            "[☕ = 2]",
            " " * inner + "┌" + "─" * (corner - inner - 1) + "┐",
            " " * inner + "↓" + " " * (corner - inner - 1) + "│",
            row,
            "        │" + " " * (inner - 9) + "│",
            "        [false]" + " " * (inner - 15) + "[false]",
            "        ↓" + " " * (inner - 9) + "↓",
            "        [end]" + " " * (inner - 13) + "[end]",
        ))
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, f"line 4, column {inner + 1}: caffeine") as caught:
            execute(compile_source(source), output)
        diagnostic = caught.exception.diagnostic
        self.assertIsNotNone(diagnostic)
        self.assertEqual((diagnostic.row, diagnostic.offset), (4, inner + 1))
        self.assertEqual(output.getvalue(), "1\n")

    def test_reassignment_and_addition(self):
        source = "[☕ = 0]\n[start]→[count = 1]→[count = count + 2]→[chirp(count)]→[end]"
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source), output), 0)
        self.assertEqual(output.getvalue(), "3\n")

    def test_addition_rounds_to_34_significant_digits(self):
        source = (
            "[☕ = 0]\n[start]→[web count = " + "9" * 34 +
            "]→[count = count + 2]→[chirp(count)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "1" + "0" * 34 + "\n")

    def test_unsupported_loop_expressions_are_compile_errors(self):
        for instruction in (
            "while (1)", "while (count)", "while (1 < 2 && 2 < 3)",
            "while (1 < )", "count = count + 1 + 1", "count = 1 * 2",
        ):
            with self.subTest(instruction=instruction), self.assertRaises(CompileError):
                compile_source(f"[☕ = 1]\n[start]→[{instruction}]→[end]")

    def test_invalid_loop_labels(self):
        source = LOOP.read_text(encoding="utf-8")
        for code in (
            source.replace("[false]", "[true]"),
            source.replace("[false]", "[ false ]"),
            source.replace("─[true]→", "─[true] →"),
            source.replace("─[true]→", "→"),
            source.replace("[false]", "[chirp(1)]"),
        ):
            with self.subTest(code=code), self.assertRaises(CompileError):
                compile_source(code)

    def test_duplicate_labels_report_both_problems(self):
        source = LOOP.read_text(encoding="utf-8").replace("[false]", "[true]")
        with self.assertRaises(CompileError) as caught:
            compile_source(source)
        self.assertIn("line 5, column 25", str(caught.exception))
        self.assertIn("true exit duplicated", str(caught.exception))
        self.assertIn("false exit missing", str(caught.exception))

    def test_three_while_inputs_are_rejected(self):
        source = (
            "[☕ = 0]\n"
            "        [chirp(9)]    [chirp(8)]\n"
            "        ↓             ↓\n"
            "[start]→[while (false)]─[true]→[end]\n"
            "        │\n        [false]\n        ↓\n        [end]"
        )
        with self.assertRaisesRegex(CompileError, "while accepts at most 2 input paths; got 3"):
            compile_source(source)

    def test_bad_loop_never_produces_partial_output(self):
        source = LOOP.read_text(encoding="utf-8").replace("[false]", "[true]")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid_loop.dso"
            path.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path)],
                capture_output=True, text=True, check=False, timeout=5,
            )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("true exit duplicated", result.stderr)

    def test_false_exit_cycle_is_rejected(self):
        source = LOOP.read_text(encoding="utf-8")
        code = source.replace("─[true]→", "─[false]→").replace(
            "                        [false]", "                        [true]",
        )
        lines = code.splitlines()
        lines[2] = lines[2][:-1] + "─┐"
        lines[3] = lines[3][:-1] + " │"
        code = "\n".join(lines)
        with self.assertRaisesRegex(CompileError, "non-caffeine-consuming cycle"):
            compile_source(code)

    def test_example_program(self):
        program = compile_source(EXAMPLE.read_text(encoding="utf-8"))
        output = io.StringIO()
        self.assertEqual(execute(program, output), 10)
        self.assertEqual(output.getvalue(), "0\n")
        self.assertEqual(program.caffeine, 10)

    def test_cli_example(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(EXAMPLE)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "0\n", ""))

    def test_hello_world_cli(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(HELLO)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "Hello, World!\n", ""))

    def test_vertical_hello_world_cli(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(HELLO_VERTICAL)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "Hello, World!\n", ""))

    def test_left_hello_world_cli(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(HELLO_LEFT)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "Hello, World!\n", ""))

    def test_left_path_runs_from_right_to_left(self):
        source = '[☕ = 10]\n[end]←[chirp(count)] ← [web count = 42]   ←   [start]'
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "42\n")

    def test_left_arrows_inside_strings_are_not_connections(self):
        source = '[☕ = 10]\n[end] ← [chirp("← →")] ← [start]'
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "← →\n")

    def test_invalid_horizontal_directions_are_rejected(self):
        cases = (
            '[start] ← [end]',
            '[end] ← [chirp(0)] → [start]',
            '[end] ← [chirp(0)] ←',
            '← [end] ← [start]',
            '[end] ← [start] ← [start]',
        )
        for case in cases:
            with self.subTest(case=case), self.assertRaises(CompileError):
                compile_source("[☕ = 10]\n" + case)

    def test_invalid_left_path_cli_never_executes(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.dso"
            source.write_text(
                '[☕ = 10]\n[end] ← [chirp("must not print")] → [start]\n',
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(source)],
                capture_output=True, text=True, check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr)

    def test_curved_hello_world_cli(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(HELLO_CURVED)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "Hello, World!\n", ""))

    def test_curves_follow_connections_not_reading_order(self):
        middle = "[web count = 42]────────────┐"
        column = len(middle) - 1
        bottom = "[end]←[chirp(count)]←"
        source = "\n".join((
            "[☕ = 10]",
            "┌──[start]",
            "│",
            "↓",
            middle,
            " " * column + "│",
            bottom + "─" * (column - len(bottom)) + "┘",
        ))
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "42\n")

    def test_upward_wire_segment(self):
        source = (
            "[☕ = 10]\n"
            "┌→[end]\n"
            "│\n"
            "└─[start]\n"
        )
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "")

    def test_curve_symbols_inside_strings_are_not_paths(self):
        source = '[☕ = 10]\n[start]→[chirp("─│┌┐└┘↓")]→[end]'
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "─│┌┐└┘↓\n")

    def test_invalid_curves_never_execute(self):
        valid = HELLO_CURVED.read_text(encoding="utf-8")
        cases = (
            valid.replace("[start]──┐", "[start] ─┐"),
            valid.replace("[start]──┐", "[start]──┌"),
            valid.replace("         │", "          │", 1),
            valid.replace("         │\n", "\n", 1),
            valid.replace("         │\n", "// gap\n", 1),
            valid.replace("└──→", "└─ →"),
            valid.replace("└──→", "└──←"),
            valid.replace("└──→ [end]", "└──→"),
            valid + "\n─\n",
            valid.replace('[chirp("Hello, World!")]', '[chirp("Hello, World!")]→[end]'),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.dso"
            for source in cases:
                with self.subTest(source=source):
                    path.write_text(source, encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, str(CLI), "run", str(path)],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertTrue(result.stderr)

    def test_curved_unicode_columns_are_not_guessed(self):
        source = '[☕ = 10]\n[start]→[chirp("漢")]─┐\n                   ↓\n                   [end]'
        with self.assertRaisesRegex(CompileError, "Unicode cell alignment") as caught:
            compile_source(source)
        self.assertIn(
            r"In string literals, use Unicode escapes such as \u{1F577}.",
            caught.exception.diagnostics[0].hint,
        )

    def test_graph_rejects_merges_branches_and_disconnected_cycles(self):
        cases = (
            '[start]→[chirp(0)]→[end]\n         ↓\n         [chirp(1)]',
            '[start]→[chirp(0)]→[end]\n         ↓\n         [chirp(1)]→[end]',
            '[start]→[end]\n[chirp(1)]',
            '[start]──→[end]\n  │',
            '[start]──→──[end]',
        )
        for code in cases:
            with self.subTest(code=code), self.assertRaises(CompileError):
                compile_source("[☕ = 10]\n" + code)

    def test_disconnected_box_cycle_is_rejected(self):
        bottom = "[chirp(0)]──────┘"
        column = len(bottom) - 1
        source = "\n".join((
            "[☕ = 10]",
            "[start]→[end]",
            "┌" + "─" * (column - 1) + "┐",
            "↓" + " " * (column - 1) + "│",
            bottom,
        ))
        with self.assertRaisesRegex(CompileError, "acyclic"):
            compile_source(source)

    def test_vertical_arrow_inside_both_boxes(self):
        source = '[☕ = 10]\n [start]\n   ↓\n  [chirp("こんにちは")]\n    ↓\n   [end]\n'
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "こんにちは\n")

    def test_vertical_invalid_paths_fail_before_execution(self):
        cases = (
            '[start]\n↓\n\n[chirp("x")]\n↓\n[end]',
            '[start]\n↓\n// gap\n[chirp("x")]\n↓\n[end]',
            '[start]\n       ↓\n[chirp("x")]\n↓\n[end]',
            '[start]\n↓\n [chirp("x")]\n ↓\n [end]',
            '[start]\n↑\n[end]',
            '[start]\n↓\n[chirp("x")]\n↓\n[end]\n↓\n[end]',
        )
        for case in cases:
            with self.subTest(case=case), self.assertRaises(CompileError):
                compile_source("[☕ = 10]\n" + case)

    def test_vertical_unicode_alignment_is_not_guessed(self):
        source = '[☕ = 10]\n[start]\n  ↓\n[chirp("漢")]\n         ↓\n        [end]'
        with self.assertRaisesRegex(CompileError, "Unicode cell alignment"):
            compile_source(source)

    def test_string_literals(self):
        cases = (
            ('"こんにちは、世界！"', "こんにちは、世界！\n"),
            ('"a//b"', "a//b\n"),
            ('"a]b[c"', "a]b[c\n"),
            (r'"a\"]b"', 'a"]b\n'),
            (r'"\\\n\t\u{1F577}"', "\\\n\t🕷\n"),
            ('" a "', " a \n"),
            ('""', "\n"),
        )
        for literal, expected in cases:
            with self.subTest(literal=literal):
                program = compile_source(f"[☕ = 10]\n[start]→[chirp({literal})]→[end]")
                output = io.StringIO()
                execute(program, output)
                self.assertEqual(output.getvalue(), expected)

    def test_bad_string_is_rejected_before_execution(self):
        for literal in (r'"\q"', r'"\u{}"', r'"\u{D800}"', r'"\u{110000}"', '"unclosed'):
            with self.subTest(literal=literal), self.assertRaises(CompileError):
                compile_source(f"[☕ = 1]\n[start]→[chirp(0)]→[chirp({literal})]→[end]")

    def test_web_comments_and_variable_reference(self):
        program = compile_source(
            "[☕ = 10]\n// map\n[start]→[web count = 123]→[chirp(count)]→[end]\n"
        )
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "123\n")

    def test_invalid_source_fails_before_output(self):
        for code in (
            "[start] → [chirp(0)] → [chirpp(1)] → [end]",
            "[start] → [chirp(0)] → [end] xyz",
            "[start] → [chirp(0)] → [end] → [end]",
            "[start] → [chirp(0)] → [end] // comment",
        ):
            with self.subTest(code=code), self.assertRaises(CompileError):
                compile_source("[☕ = 10]\n" + code)

    def test_missing_variable_is_runtime_error(self):
        program = compile_source("[☕ = 0]\n[start]→[chirp(missing)]→[end]")
        with self.assertRaisesRegex(RuntimeError_, "undefined variable"):
            execute(program, io.StringIO())

    def test_config_range_and_literal_precision(self):
        for config in ("[☕ = 10001]", "[☕ = -1]", "[☕ = 0.5]"):
            with self.subTest(config=config), self.assertRaises(CompileError):
                compile_source(config + "\n[start]→[end]")
        with self.assertRaises(CompileError):
            compile_source("[☕ = 1]\n[start]→[chirp(" + "1" * 35 + ")]→[end]")

    def test_cli_rejects_bad_utf8_with_original_byte_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.dso"
            source.write_bytes(b"\xef\xbb\xbf\xff")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(source)],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("byte 4", result.stderr)

    def test_bom_is_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "bom.dso"
            source.write_bytes(b"\xef\xbb\xbf" + EXAMPLE.read_bytes())
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(source)],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual((result.returncode, result.stdout), (0, "0\n"))

    def test_control_characters_and_non_lf_line_separators_are_rejected(self):
        for character in ("\r", "\t", "\u0085", "\u2028", "\u2029", "\ufeff"):
            with self.subTest(character=character), self.assertRaises(CompileError):
                compile_source("[☕ = 1]\n// x" + character + "y\n[start]→[end]")

    def test_crlf_is_accepted(self):
        program = compile_source("[☕ = 1]\r\n[start]→[end]\r\n")
        self.assertEqual(program.caffeine, 1)


if __name__ == "__main__":
    unittest.main()
